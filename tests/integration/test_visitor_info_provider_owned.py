"""460: ``facility_info.visitor_info``는 원천 소유다 — override가 덮거나 굳히지 않는다(ADR-126).

실제 owned PG에서 두 루틴을 부른다(synthetic source — provider SDK 증거가 아니다).

- ``place.facility_info`` override가 있어도 provider patch는 ``visitor_info`` 키만 원천 값으로
  바꾼다
  (원천이 키를 빼면 지운다). 나머지 키는 운영자 값 그대로다.
- override 작성은 운영자 값의 ``visitor_info``를 버리고 현재 값을 둔다(DB 방어선 — Python 경계는
  그런 입력을 먼저 422로 거부한다).
- override 철회는 원천 base 값 전체로 돌아간다(기존 계약 그대로).
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.infra.admin_feature_repo import (
    author_admin_feature_field_overrides,
    revoke_admin_feature_field_overrides,
)
from tests.integration._owned_pg import (
    scalar_container as scalar_container,
)
from tests.integration._owned_pg import (
    scalar_engines as scalar_engines,
)
from tests.integration.test_provider_base_update_first import _gate, _patch, _revision, _seed
from tests.integration.test_tvn36_override_lineage_spine import _open_domain_command

pytestmark = pytest.mark.integration

_ACTOR = "admin:460-test"
_V1 = {"source": "tourapi", "attribution": "한국관광공사", "usage_hours": "09:00~18:00"}
_V2 = {"source": "tourapi", "attribution": "한국관광공사", "usage_hours": "10:00~17:00"}


async def _facility(session: AsyncSession, seed: dict[str, object]) -> object:
    return await session.scalar(
        text(
            "SELECT facility_info FROM feature.feature_places "
            "WHERE feature_id=CAST(:feature AS uuid)"
        ),
        seed,
    )


async def _author(session: AsyncSession, seed: dict[str, object], facility: object) -> None:
    command = await _open_domain_command(
        session, actor=_ACTOR, operation="admin.feature.override.author"
    )
    await author_admin_feature_field_overrides(
        session,
        str(seed["feature"]),
        expected_row_revision=await _revision(session, seed),
        reason_code="operator_correction",
        operator=_ACTOR,
        command_id=command,
        values={"place.facility_info": facility},
        geometry_wkt={},
    )


async def test_override_neither_freezes_nor_overwrites_visitor_info(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, {"place.facility_info": {"note": "원천1", "visitor_info": _V1}})
        # 운영자가 facility_info를 고친다(방문 안내 없이) — 현재 방문 안내는 그대로 남는다.
        await _author(session, seed, {"note": "운영자"})
        assert await _facility(session, seed) == {"note": "운영자", "visitor_info": _V1}

    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        # 원천이 바뀌면 override가 있어도 방문 안내만 원천 값으로 바뀐다(굳지 않는다).
        await _patch(session, seed, {"place.facility_info": {"note": "원천2", "visitor_info": _V2}})
        assert await _facility(session, seed) == {"note": "운영자", "visitor_info": _V2}
        # 원천이 방문 안내를 빼면 지운다.
        await _patch(session, seed, {"place.facility_info": {"note": "원천3"}})
        assert await _facility(session, seed) == {"note": "운영자"}

    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, {"place.facility_info": {"note": "원천4", "visitor_info": _V1}})
        # Python 경계를 우회해 DB에 방문 안내를 보내도 운영자 값은 버려지고 현재 값이 남는다.
        await _author(session, seed, {"note": "운영자2", "visitor_info": _V2})
        assert await _facility(session, seed) == {"note": "운영자2", "visitor_info": _V1}
        stored = await session.scalar(
            text(
                "SELECT value_json FROM feature.feature_base_field_values "
                "WHERE feature_id=CAST(:feature AS uuid) AND field_path='place.facility_info'"
            ),
            seed,
        )
        assert stored == {"note": "원천4", "visitor_info": _V1}

    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        command = await _open_domain_command(
            session, actor=_ACTOR, operation="admin.feature.override.revoke"
        )
        await revoke_admin_feature_field_overrides(
            session,
            str(seed["feature"]),
            expected_row_revision=await _revision(session, seed),
            reason_code="operator_correction",
            operator=_ACTOR,
            command_id=command,
            field_paths=["place.facility_info"],
        )
        assert await _facility(session, seed) == {"note": "원천4", "visitor_info": _V1}


async def test_patch_without_override_still_writes_whole_column(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, {"place.facility_info": {"note": "원천", "visitor_info": _V1}})
        assert await _facility(session, seed) == {"note": "원천", "visitor_info": _V1}
        await _patch(session, seed, {"place.facility_info": {}})
        assert json.dumps(await _facility(session, seed)) == "{}"
