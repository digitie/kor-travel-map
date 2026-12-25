"""``facility_info``의 원천 소유 키는 override가 덮거나 굳히지 않는다(ADR-126, 460·490).

``visitor_info``(460)와 교통 조회 키 ``transport_ref``(490)가 같은 규칙을 따른다.

실제 owned PG에서 두 루틴을 부른다(synthetic source — provider SDK 증거가 아니다).

- ``place.facility_info`` override가 있어도 provider patch는 ``visitor_info`` 키만 원천 값으로
  바꾼다
  (원천이 키를 빼면 지운다). 나머지 키는 운영자 값 그대로다.
- override 작성은 운영자 값의 ``visitor_info``를 버리고 현재 값을 둔다(DB 방어선 — Python 경계는
  그런 입력을 먼저 422로 거부한다).
- override 철회는 원천 base 값 전체로 돌아간다(기존 계약 그대로).
"""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

import httpx
import pytest
from kortravelmap.api import db as api_db
from kortravelmap.api.app import create_app
from kortravelmap.api.http_revision import revision_etag
from kortravelmap.api.settings import ApiSettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.infra import admin_feature_repo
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
_REF1 = {"kind": "airport", "iata_code": "GMP"}
_REF2 = {"kind": "airport", "iata_code": "ICN"}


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


async def _author_bypassing_python(
    session: AsyncSession, seed: dict[str, object], facility: object
) -> None:
    """Python 경계(422)를 건너뛰고 DB procedure를 직접 부른다 — DB 방어선만 본다."""
    command = await _open_domain_command(
        session, actor=_ACTOR, operation="admin.feature.override.author"
    )
    await session.execute(
        text(admin_feature_repo._AUTHOR_ADMIN_FEATURE_FIELD_OVERRIDES_SQL),
        {
            "feature_id": str(seed["feature"]),
            "expected_row_revision": await _revision(session, seed),
            "principal": _ACTOR,
            "reason_code": "operator_correction",
            "command_id": command,
            "values": json.dumps({"place.facility_info": facility}, ensure_ascii=False),
            "geometry_wkt": "{}",
        },
    )


@pytest.mark.parametrize(
    ("key", "v1", "v2"),
    [("visitor_info", _V1, _V2), ("transport_ref", _REF1, _REF2)],
)
async def test_override_neither_freezes_nor_overwrites_provider_keys(  # type: ignore[no-untyped-def]
    scalar_engines, key, v1, v2
) -> None:
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, {"place.facility_info": {"note": "원천1", key: v1}})
        # 운영자가 facility_info를 고친다(방문 안내 없이) — 현재 방문 안내는 그대로 남는다.
        await _author(session, seed, {"note": "운영자"})
        assert await _facility(session, seed) == {"note": "운영자", key: v1}

    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        # 원천이 바뀌면 override가 있어도 방문 안내만 원천 값으로 바뀐다(굳지 않는다).
        await _patch(session, seed, {"place.facility_info": {"note": "원천2", key: v2}})
        assert await _facility(session, seed) == {"note": "운영자", key: v2}
        # 원천이 방문 안내를 빼면 지운다.
        await _patch(session, seed, {"place.facility_info": {"note": "원천3"}})
        assert await _facility(session, seed) == {"note": "운영자"}

    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, {"place.facility_info": {"note": "원천4", key: v1}})
        # Python 경계를 우회해 DB에 방문 안내를 보내도 운영자 값은 버려지고 현재 값이 남는다.
        await _author_bypassing_python(session, seed, {"note": "운영자2", key: v2})
        assert await _facility(session, seed) == {"note": "운영자2", key: v1}
        # override 원장(감사·Overrides 표)에도 운영자가 보낸 그 키가 남지 않는다.
        assert await session.scalar(
            text(
                "SELECT override_value FROM ops.feature_overrides "
                "WHERE feature_id=CAST(:feature AS uuid) AND field_path='place.facility_info' "
                "AND status='active'"
            ),
            seed,
        ) == {"note": "운영자2"}
        stored = await session.scalar(
            text(
                "SELECT value_json FROM feature.feature_base_field_values "
                "WHERE feature_id=CAST(:feature AS uuid) AND field_path='place.facility_info'"
            ),
            seed,
        )
        assert stored == {"note": "원천4", key: v1}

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
        assert await _facility(session, seed) == {"note": "원천4", key: v1}


async def test_patch_without_override_still_writes_whole_column(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, {"place.facility_info": {"note": "원천", "visitor_info": _V1}})
        assert await _facility(session, seed) == {"note": "원천", "visitor_info": _V1}
        await _patch(session, seed, {"place.facility_info": {}})
        assert json.dumps(await _facility(session, seed)) == "{}"


_PROXY = "visitor-460-local-proxy-credential-0000000000000"


@pytest.mark.parametrize("route", ["field-overrides", "patch"])
@pytest.mark.parametrize(("key", "value"), [("visitor_info", _V2), ("transport_ref", _REF2)])
async def test_admin_routes_reject_provider_owned_keys_with_422(  # type: ignore[no-untyped-def]
    scalar_engines, route, key, value
) -> None:
    """공개 관리자 라우트 둘(POST …/field-overrides·PATCH) 모두 422이고 원장·값이 그대로다."""
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, {"place.facility_info": {"note": "원천", "visitor_info": _V1}})
        revision = await _revision(session, seed)
    app = create_app(
        ApiSettings(
            admin_proxy_secret=_PROXY,
            admin_manual_feature_create_enabled=True,
            admin_feature_create_token_sha256=hashlib.sha256(b"visitor-460").hexdigest(),
            public_api_key_required=False,
            vworld_api_key=None,
        )
    )

    async def session_dependency():  # type: ignore[no-untyped-def]
        async with AsyncSession(runtime) as session:
            yield session

    app.dependency_overrides[api_db.get_session] = session_dependency
    headers = {
        "X-Kor-Travel-Map-Admin-Proxy-Secret": _PROXY,
        "X-Kor-Travel-Map-Actor": _ACTOR,
        "Idempotency-Key": str(uuid4()),
        "If-Match": revision_etag(revision),
    }
    facility = {"note": "운영자", key: value}
    url = "/v1/admin/features/" + str(seed["feature"])
    if route == "patch":
        method, body = "PATCH", {"reason": "visitor-460", "detail": {"facility_info": facility}}
    else:
        method = "POST"
        url += "/field-overrides"
        body = {"reason_code": "visitor-460", "values": {"place.facility_info": facility}}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False), base_url="http://test"
    ) as client:
        response = await client.request(method, url, headers=headers, json=body)
    assert response.status_code == 422, response.text
    assert f"facility_info.{key}" in response.text
    async with AsyncSession(admin) as session:
        assert await _facility(session, seed) == {"note": "원천", "visitor_info": _V1}
        assert await session.scalar(
            text(
                "SELECT count(*) FROM ops.feature_overrides "
                "WHERE feature_id=CAST(:feature AS uuid)"
            ),
            seed,
        ) == 0
