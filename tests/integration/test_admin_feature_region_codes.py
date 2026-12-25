"""관리자가 넣은 행정코드 — 서로 어긋나면 거절하고, 좌표와 어긋나면 점검 목록에 올린다."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.infra.admin_feature_code_check_repo import (
    ADMIN_FEATURE_CODE_MISMATCH,
    list_admin_feature_code_checks,
    record_admin_feature_code_check,
)
from kortravelmap.infra.admin_feature_repo import (
    AdminManualFeatureValidationError,
    FeatureFieldOverrideValidationError,
    author_admin_feature_field_overrides,
    create_admin_feature_with_field_overrides,
    patch_admin_feature_with_field_overrides,
)
from tests.integration._owned_pg import (
    scalar_container as scalar_container,
)
from tests.integration._owned_pg import (
    scalar_engines as scalar_engines,
)
from tests.integration.test_provider_base_update_first import _gate, _revision, _seed
from tests.integration.test_tvn36_override_lineage_spine import _open_domain_command

pytestmark = pytest.mark.integration

_ACTOR = "admin:region-codes"


async def _patch(session: AsyncSession, seed: dict[str, object], **payload: object) -> None:
    command = await _open_domain_command(session, actor=_ACTOR, operation="admin.feature.patch")
    await patch_admin_feature_with_field_overrides(
        session,
        str(seed["feature"]),
        payload=payload,
        expected_row_revision=await _revision(session, seed),
        reason_code="operator_correction",
        operator=_ACTOR,
        command_id=command,
    )


async def test_patch_checks_the_merged_codes(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(
            session, seed, sido_code="11", sigungu_code="11110", legal_dong_code="1111010100"
        )
    for payload in (
        # 저장된 법정동코드와 맞지 않는다. 요청 안에는 코드가 하나뿐이다.
        {"sigungu_code": "26110"},
        {"legal_dong_code": "2611010100"},
        {"sido_code": "26", "sigungu_code": "11110", "legal_dong_code": "1111010100"},
    ):
        async with AsyncSession(runtime) as session:
            await _gate(session)
            with pytest.raises(ValueError, match="앞자리가 다릅니다"):
                await _patch(session, seed, **payload)
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, sigungu_code=None)
        await _patch(
            session, seed, sido_code="26", sigungu_code="26110", legal_dong_code="2611010100"
        )


async def test_field_override_command_checks_the_codes_too(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(
            session, seed, sido_code="11", sigungu_code="11110", legal_dong_code="1111010100"
        )
    for values, error, message in (
        ({"core.sigungu_code": "26110"}, ValueError, "앞자리가 다릅니다"),
        # 숫자로 온 코드는 앞자리를 보지 않고 DB의 형식 검사가 거절한다(API에서는 422).
        ({"core.legal_dong_code": 1111010100}, FeatureFieldOverrideValidationError, None),
    ):
        await _reject_author(runtime, seed, values, error, message)


async def _reject_author(  # type: ignore[no-untyped-def]
    runtime, seed: dict[str, object], values: dict[str, object], error: type, message: str | None
) -> None:
    async with AsyncSession(runtime) as session:
        await _gate(session)
        command = await _open_domain_command(
            session, actor=_ACTOR, operation="admin.feature.field_override.author"
        )
        with pytest.raises(error, match=message):
            await author_admin_feature_field_overrides(
                session,
                str(seed["feature"]),
                expected_row_revision=await _revision(session, seed),
                reason_code="operator_correction",
                operator=_ACTOR,
                command_id=command,
                values=values,
                geometry_wkt={},
            )


async def test_a_place_with_mismatched_codes_can_still_be_renamed(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    async with AsyncSession(admin) as session, session.begin():
        await _gate(session)
        await session.execute(
            text(
                "UPDATE feature.features SET sido_code = '26', legal_dong_code = '1111010100' "
                "WHERE feature_id = CAST(:feature AS uuid)"
            ),
            {"feature": seed["feature"]},
        )
    async with AsyncSession(runtime) as session, session.begin():
        await _gate(session)
        await _patch(session, seed, name="이름만 고친 장소")


async def test_create_rejects_inconsistent_codes_before_any_write(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    _admin, runtime = scalar_engines
    async with AsyncSession(runtime) as session:
        with pytest.raises(AdminManualFeatureValidationError) as rejected:
            await create_admin_feature_with_field_overrides(
                session,
                payload={
                    "kind": "place",
                    "name": "코드가 어긋난 장소",
                    "category": "01000000",
                    "coord": {"lon": 126.98, "lat": 37.57},
                    "marker_icon": "marker",
                    "marker_color": "P-01",
                    "sido_code": "26",
                    "legal_dong_code": "1111010100",
                },
                reason_code="new_place",
                operator=_ACTOR,
                command_id=1,
            )
    assert rejected.value.field == "legal_dong_code"


async def test_coordinate_mismatch_opens_and_closes_one_finding(scalar_engines) -> None:  # type: ignore[no-untyped-def]
    admin, runtime = scalar_engines
    seed = await _seed(admin, "place")
    feature_id = str(seed["feature"])

    async def _checks(session: AsyncSession):  # type: ignore[no-untyped-def]
        found = await list_admin_feature_code_checks(session, days=7, limit=500)
        return [check for check in found if check.feature_id == feature_id]

    async def _statuses(session: AsyncSession) -> list[str]:
        rows = await session.execute(
            text(
                "SELECT status FROM ops.data_integrity_violations "
                "WHERE feature_id = CAST(:id AS uuid) AND violation_type = :type "
                "ORDER BY status"
            ),
            {"id": feature_id, "type": ADMIN_FEATURE_CODE_MISMATCH},
        )
        return list(rows.scalars())

    async with AsyncSession(runtime) as session, session.begin():
        assert await _checks(session) == []  # 원천 값만 있는 장소는 보지 않는다
        await _gate(session)
        await _patch(
            session, seed, coord={"lon": 126.98, "lat": 37.57}, legal_dong_code="1111010100"
        )
        [check] = await _checks(session)
        # 리 자리만 다르면 같은 곳으로 본다.
        same_town = {"geo_legal_dong_code": "1111010199"}
        assert not await record_admin_feature_code_check(session, check, **same_town)
        assert await _statuses(session) == []
        other = {"geo_legal_dong_code": "2611010100"}
        assert await record_admin_feature_code_check(session, check, **other)
        assert not await record_admin_feature_code_check(session, check, **other)
        assert await _statuses(session) == ["open"]
        assert not await record_admin_feature_code_check(session, check, **same_town)
        assert await _statuses(session) == ["resolved"]
