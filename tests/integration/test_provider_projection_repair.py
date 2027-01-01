"""같은 원본의 분류 재투영은 base만 바꾸며 운영자 값과 source 증거를 보존한다."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kortravelmap.client import AddressValidationFinding, AsyncKorTravelMapClient
from kortravelmap.core.ids import make_integrity_finding_key
from kortravelmap.infra import admin_feature_repo, feature_identity, feature_repo
from kortravelmap.infra.db import make_connection_session_factory
from kortravelmap.providers.mcst import file_rows_to_bundles
from tests.integration.conftest import as_api_runtime, as_dagster_runtime
from tests.integration.test_tvn36_override_lineage_spine import _open_domain_command

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

pytestmark = pytest.mark.integration
_FETCHED = datetime(2026, 11, 4, tzinfo=UTC)


async def _mcst_bundle(info: str = "", fetched_at: datetime = _FETCHED):
    [bundle] = await file_rows_to_bundles(
        [{"TITLE": "원천 분류 재투영 호텔", "CATEGORY1": "숙박시설", "CATEGORY2": "호텔",
          "CATEGORY3": "관광호텔", "INFORMATION": info, "ADDRESS": "서울특별시 종로구 세종대로 1",
          "COORDINATES": "N37.5665, E126.9784"}],
        slug="pet_friendly_culture_facilities_csv", fetched_at=fetched_at,
    )
    return bundle


async def _media_bundle():
    [bundle] = await file_rows_to_bundles(
        [{"PLACENAME": "롯데호텔 서울", "FORMAT": "drama", "TYPE": "",
          "MEDIATITLE": "원천 유형 부재 회귀", "ADDRESS": "서울특별시 중구 을지로 30",
          "COORDINATES": "N37.565357, E126.980918"}],
        slug="media_famous_places_csv", fetched_at=_FETCHED,
    )
    return bundle


async def _cafe_bookstore_bundle():
    [bundle] = await file_rows_to_bundles(
        [{"CNTC_RESRCE_ID": "B553457-05-001", "CNTC_RESRCE_NO": "1", "TITLE": "카페 에무",
          "SUBJECT_KEYWORD": "북카페", "ADDRESS": "(03992) 서울특별시 마포구 성미산로 1",
          "CONTACT_POINT": "0200000000", "COORDINATES": "37.5600 , 126.9200", "RNUM": "1"}],
        slug="cafe_bookstores_csv", fetched_at=_FETCHED,
    )
    return bundle


# source_shape: (bundle 생성기, 옛 category, 옛 marker_icon, 기대 category)
_SHAPES = {
    "hotel": (_mcst_bundle, "01040000", "museum", "03010100"),
    # media: 2026-11-10 운영에서 미분류로 내려간 촬영지가 같은 원천 head 재적재로 관광 분류를
    # 되찾는다(손 SQL 없이 복구되는 경로).
    "media": (_media_bundle, "00000000", "attraction", "01000000"),
    # cafe: #1501 이전에 문화시설로 적재된 북카페가 같은 원천 재적재로 카페가 된다.
    "cafe": (_cafe_bookstore_bundle, "01040000", "museum", "02020000"),
}


async def _revision(session: AsyncSession, feature_id: str) -> int:
    return int(await session.scalar(text(
        "SELECT row_revision FROM feature.features WHERE feature_id=CAST(:id AS uuid)"
    ), {"id": feature_id}))


async def _snapshot(session: AsyncSession, feature_id: str):
    return (await session.execute(text("""
        SELECT to_jsonb(f) AS core,
          (SELECT jsonb_agg(to_jsonb(b) ORDER BY field_path)
           FROM feature.feature_base_field_values b WHERE b.feature_id=f.feature_id) AS base,
          (SELECT jsonb_agg(to_jsonb(s) ORDER BY source_entity_key)
           FROM provider_sync.source_links s WHERE s.feature_id=f.feature_id) AS links,
          (SELECT count(*) FROM feature.feature_state_transitions t
           WHERE t.feature_id=f.feature_id) AS states
        FROM feature.features f WHERE feature_id=CAST(:id AS uuid)
    """), {"id": feature_id})).mappings().one()


@pytest.mark.parametrize("override", [False, True])
@pytest.mark.parametrize("source_shape", sorted(_SHAPES))
async def test_same_raw_head_reprojects_once_and_preserves_effective_override(
    migrated_session: AsyncSession, override: bool, source_shape: str,
) -> None:
    make_bundle, old_category, old_icon, expected = _SHAPES[source_shape]
    bundle = await make_bundle()
    old = bundle.model_copy(update={"feature": bundle.feature.model_copy(update={
        "category": old_category, "marker_icon": old_icon,
    })})
    async with as_dagster_runtime(migrated_session):
        await feature_repo.load_bundle(migrated_session, old)
    identity = await feature_identity.resolve_feature_identity(
        migrated_session, bundle.feature.feature_id,
    )
    assert identity is not None
    feature_id = identity.feature_id
    if override:
        async with as_api_runtime(migrated_session):
            command = await _open_domain_command(
                migrated_session, actor="admin:projection-test",
                operation="admin.feature.override.author",
            )
            await admin_feature_repo.author_admin_feature_field_overrides(
                migrated_session, feature_id,
                expected_row_revision=await _revision(migrated_session, feature_id),
                reason_code="operator_category", operator="admin:projection-test",
                command_id=command, values={"core.category": "01070400"}, geometry_wkt={},
            )
    before = await _snapshot(migrated_session, feature_id)
    before_heads = (await migrated_session.execute(text(
        "SELECT to_jsonb(h) FROM provider_sync.source_entity_heads h"
    ))).all()
    async with as_dagster_runtime(migrated_session):
        result = await feature_repo.load_bundle(migrated_session, bundle)
    assert result.features_updated == 1
    after = await _snapshot(migrated_session, feature_id)
    assert after["core"]["category"] == ("01070400" if override else expected)
    assert after["core"]["marker_color"] == before["core"]["marker_color"]
    assert after["core"]["address"] == before["core"]["address"]
    assert after["links"] == before["links"]
    assert after["states"] == before["states"]
    assert (await migrated_session.execute(text(
        "SELECT to_jsonb(h) FROM provider_sync.source_entity_heads h"
    ))).all() == before_heads
    base = {r["field_path"]: r for r in after["base"]}
    assert base["core.category"]["value_json"] == expected
    async with as_dagster_runtime(migrated_session):
        again = await feature_repo.load_bundle(migrated_session, bundle)
    assert again.features_updated == 0
    assert await _snapshot(migrated_session, feature_id) == after
    if override:
        async with as_api_runtime(migrated_session):
            command = await _open_domain_command(
                migrated_session, actor="admin:projection-test",
                operation="admin.feature.override.revoke",
            )
            await admin_feature_repo.revoke_admin_feature_field_overrides(
                migrated_session, feature_id,
                expected_row_revision=await _revision(migrated_session, feature_id),
                reason_code="operator_revoke", operator="admin:projection-test",
                command_id=command, field_paths=["core.category"],
            )
        assert (await _snapshot(migrated_session, feature_id))["core"]["category"] == expected


@pytest.mark.parametrize(
    ("kdcd", "name", "old_category", "old_icon", "old_kind", "expected"),
    [
        ("16", "시험 은행나무", "01070300", "monument", "heritage_site", "01020000"),
        ("15", "시험 소금강", "01020400", "natural", "natural_heritage", "01070300"),
    ],
)
async def test_swapped_heritage_kind_codes_are_repaired_in_place(
    migrated_session: AsyncSession, migrated_engine: AsyncEngine,
    kdcd: str, name: str, old_category: str,
    old_icon: str, old_kind: str, expected: str,
) -> None:
    """명승·천연기념물을 바꿔 읽어 적재한 행이 같은 원본 재수집에서 같은 번호로 고쳐진다."""
    from kortravelmap.providers.krheritage import heritage_items_to_bundles
    from tests.unit.test_providers_krheritage import _item

    item = _item(kdcd=kdcd, name_ko=name, longitude=126.98, latitude=37.57)
    [bundle] = await heritage_items_to_bundles([item], fetched_at=_FETCHED)
    old_address = bundle.feature.feature_id[:-1] + (
        "0" if bundle.feature.feature_id[-1] != "0" else "1"
    )
    old = bundle.model_copy(update={"feature": bundle.feature.model_copy(update={
        "category": old_category, "marker_icon": old_icon,
        "detail": bundle.feature.detail.model_copy(update={"place_kind": old_kind}),
        "feature_id": old_address,
    }), "source_link": bundle.source_link.model_copy(update={"feature_id": old_address})})
    async with as_dagster_runtime(migrated_session):
        await feature_repo.load_bundle(migrated_session, old)
    identity = await feature_identity.resolve_feature_identity(migrated_session, old_address)
    assert identity is not None
    before = await _snapshot(migrated_session, identity.feature_id)

    async with as_dagster_runtime(migrated_session):
        result = await feature_repo.load_bundle(migrated_session, bundle)
    assert result.features_updated == 1
    after = await _snapshot(migrated_session, identity.feature_id)
    assert after["core"]["category"] == expected
    assert after["core"]["marker_icon"] == bundle.feature.marker_icon != old_icon
    assert after["links"] == before["links"]
    assert await migrated_session.scalar(text(
        "SELECT place_kind FROM feature.feature_places WHERE feature_id=CAST(:id AS uuid)"
    ), {"id": identity.feature_id}) == "natural_heritage"

    async with as_dagster_runtime(migrated_session):
        again = await feature_repo.load_bundle(migrated_session, bundle)
    assert again.features_updated == 0
    assert await _snapshot(migrated_session, identity.feature_id) == after

    # 새 분류로 유도한 주소는 alias에 없다. 그래도 주소 점검 기록은 같은 Feature에 이어진다.
    assert bundle.feature.feature_id != old_address
    client = AsyncKorTravelMapClient(migrated_engine)
    client._session_factory = make_connection_session_factory(
        await migrated_session.connection()
    )
    for address in (old_address, bundle.feature.feature_id):
        async with as_dagster_runtime(migrated_session):
            await client.record_address_validation_findings(
                [AddressValidationFinding(
                    dedupe_key=make_integrity_finding_key(
                        provider=bundle.source_record.provider,
                        dataset_key=bundle.source_record.dataset_key,
                        source_entity_type="heritage", source_entity_id=kdcd,
                        violation_type="missing_address",
                    ),
                    violation_type="missing_address", severity="warning", message="주소 없음",
                    source_record_key=bundle.source_record.source_record_key,
                    feature_id=address, linked=True,
                )],
                provider=bundle.source_record.provider,
                dataset_key=bundle.source_record.dataset_key,
            )
        assert await migrated_session.scalar(text(
            "SELECT feature_id::text FROM ops.data_integrity_violations"
            " WHERE source_record_key = :key AND violation_type = 'missing_address'"
        ), {"key": bundle.source_record.source_record_key}) == str(identity.feature_id)


@pytest.mark.parametrize("operator_state", ["none", "quarantined", "venue_override", "retired"])
async def test_existing_event_quality_is_one_way_and_respects_operator_values(
    migrated_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, operator_state: str,
) -> None:
    from datetime import date

    from kortravelmap.dto import FeatureQualityState
    from kortravelmap.providers.krheritage import heritage_events_to_bundles
    from tests.unit.test_providers_krheritage import _Event

    event = _Event(sn="QUALITY-REPROJECTION", title="품질 회귀 행사",
                   starts_on=date(2026, 5, 1), ends_on=date(2026, 5, 3),
                   place="", raw={"sDate": "2026-05-01", "eDate": "2026-05-03", "subDesc": ""})
    [bundle] = await heritage_events_to_bundles([event], fetched_at=_FETCHED)
    old = bundle.model_copy(update={"feature": bundle.feature.model_copy(update={
        "quality_state": FeatureQualityState.VALID, "category": "01070000",
    })})

    async def old_normalizer(*args, **kwargs):
        return False

    # 실제 구버전의 이미 존재하는 valid 행을 구성한다. 이후 호출은 실제 writer다.
    with monkeypatch.context() as setup_patch:
        setup_patch.setattr(feature_repo, "_repair_current_provider_projection", old_normalizer)
        async with as_dagster_runtime(migrated_session):
            await feature_repo.load_bundle(migrated_session, old)
    identity = await feature_identity.resolve_feature_identity(
        migrated_session, bundle.feature.feature_id,
    )
    assert identity is not None
    feature_id = identity.feature_id
    if operator_state in {"quarantined", "retired"}:
        async with as_api_runtime(migrated_session):
            await admin_feature_repo.transition_admin_feature_state(
                migrated_session, feature_id,
                quality_state="quarantined" if operator_state == "quarantined" else None,
                expected_row_revision=await _revision(migrated_session, feature_id),
                reason_code="operator_quality", operator="admin:projection-test",
                action="patch" if operator_state == "quarantined" else "retire",
            )
    if operator_state == "venue_override":
        async with as_api_runtime(migrated_session):
            command = await _open_domain_command(
                migrated_session, actor="admin:projection-test",
                operation="admin.feature.override.author",
            )
            await admin_feature_repo.author_admin_feature_field_overrides(
                migrated_session, feature_id,
                expected_row_revision=await _revision(migrated_session, feature_id),
                reason_code="operator_venue", operator="admin:projection-test",
                command_id=command, values={"event.venue_name": "종묘"}, geometry_wkt={},
            )
    before = await _snapshot(migrated_session, feature_id)
    async with as_dagster_runtime(migrated_session):
        await feature_repo.load_bundle(migrated_session, bundle)
    after = await _snapshot(migrated_session, feature_id)
    expected = "valid" if operator_state in {"venue_override", "retired"} else "quarantined"
    assert after["core"]["quality_state"] == expected
    assert after["core"]["lifecycle_state"] == before["core"]["lifecycle_state"]
    assert after["core"]["publication_state"] == before["core"]["publication_state"]
    assert after["states"] == before["states"] + (operator_state == "none")
    async with as_dagster_runtime(migrated_session):
        again = await feature_repo.load_bundle(migrated_session, bundle)
    assert again.features_updated == 0
    assert await _snapshot(migrated_session, feature_id) == after


async def test_projection_reader_has_only_required_base_columns(
    migrated_session: AsyncSession,
) -> None:
    allowed = {"feature_id", "field_path", "provider_dataset_id", "source_entity_key", "value_json"}
    columns = (await migrated_session.execute(text("""
        SELECT column_name,
               has_column_privilege('ktm_feature_runtime',
                   'feature.feature_base_field_values', column_name, 'SELECT') AS can_read,
               has_column_privilege('ktm_feature_runtime',
                   'feature.feature_base_field_values', column_name, 'UPDATE') AS can_update,
               has_column_privilege('ktm_feature_runtime',
                   'feature.feature_base_field_values', column_name, 'INSERT') AS can_insert
        FROM information_schema.columns
        WHERE table_schema='feature' AND table_name='feature_base_field_values'
    """))).mappings().all()
    assert columns
    assert {row["column_name"] for row in columns if row["can_read"]} == allowed
    assert not any(row["can_update"] or row["can_insert"] for row in columns)
    assert not await migrated_session.scalar(text("""
        SELECT has_table_privilege('ktm_feature_runtime',
                                   'feature.feature_base_field_values', 'SELECT')
    """))


@pytest.mark.parametrize("operator_period_override", [False, True])
async def test_kha_legacy_fallback_end_date_change_updates_the_same_occurrence(
    migrated_session: AsyncSession, operator_period_override: bool,
) -> None:
    """fallback 키(행사명::시작일::장소)가 같으면 종료일만 다를 수 있다 — 연장·정정이다.

    #1444 리뷰: 종전에는 이것을 다른 회차로 보고 예외를 던져 KHA 행사 적재 전체가
    rollback됐고, 재실행도 같은 행에서 영구히 실패했다.
    """
    from dataclasses import replace
    from datetime import date

    from kortravelmap.providers.krheritage import heritage_events_to_bundles
    from tests.unit.test_providers_krheritage import _Event

    first = _Event(sn=None, title="fallback 기간 연장 행사", starts_on=date(2026, 5, 1),
                   ends_on=date(2026, 5, 3), place="종묘",
                   raw={"sDate": "2026-05-01", "eDate": "2026-05-03", "subDesc": "종묘"})
    [a] = await heritage_events_to_bundles([first], fetched_at=_FETCHED)
    second = replace(first, ends_on=date(2026, 5, 4),
                     raw={**first.raw, "eDate": "2026-05-04"})
    [b] = await heritage_events_to_bundles(
        [second], fetched_at=_FETCHED + timedelta(days=1),
    )
    assert a.feature.provider_natural_key == b.feature.provider_natural_key
    async with as_dagster_runtime(migrated_session):
        await feature_repo.load_bundle(migrated_session, a)
    identity = await feature_identity.resolve_feature_identity(
        migrated_session, a.feature.feature_id,
    )
    assert identity is not None
    if operator_period_override:
        async with as_api_runtime(migrated_session):
            command = await _open_domain_command(
                migrated_session, actor="admin:projection-test",
                operation="admin.feature.override.author",
            )
            await admin_feature_repo.author_admin_feature_field_overrides(
                migrated_session, identity.feature_id,
                expected_row_revision=await _revision(migrated_session, identity.feature_id),
                reason_code="period_correction", operator="admin:projection-test",
                command_id=command, values={"event.ends_on": "2026-05-04"}, geometry_wkt={},
            )
    before = await _snapshot(migrated_session, identity.feature_id)
    async with as_dagster_runtime(migrated_session):
        await feature_repo.load_bundle(migrated_session, b)
    after = await _snapshot(migrated_session, identity.feature_id)
    base_ends = {
        row["field_path"]: row["value_json"] for row in after["base"]
    }.get("event.ends_on")
    assert base_ends == "2026-05-04"
    assert after["core"]["quality_state"] == "valid"
    assert after["states"] == before["states"]
    ends_on = await migrated_session.scalar(text(
        "SELECT ends_on FROM feature.feature_events WHERE feature_id=CAST(:id AS uuid)"
    ), {"id": identity.feature_id})
    assert ends_on == date(2026, 5, 4)
    async with as_dagster_runtime(migrated_session):
        again = await feature_repo.load_bundle(migrated_session, b)
    assert again.features_updated == 0


async def test_reprojection_does_not_take_another_primary_sources_base(
    migrated_session: AsyncSession,
) -> None:
    from kortravelmap.dto import SourceLink
    from kortravelmap.providers.mcst import file_rows_to_bundles

    bundle = await _mcst_bundle()
    async with as_dagster_runtime(migrated_session):
        await feature_repo.load_bundle(migrated_session, bundle)
    identity = await feature_identity.resolve_feature_identity(
        migrated_session, bundle.feature.feature_id,
    )
    assert identity is not None
    [other] = await file_rows_to_bundles(
        [{"TITLE": "다른 primary 시설", "CATEGORY1": "음식점/유흥시설", "CATEGORY2": "카페",
          "ADDRESS": "서울특별시 종로구 세종대로 1"}],
        slug="barrier_free_places_csv", fetched_at=_FETCHED,
    )
    async with as_dagster_runtime(migrated_session):
        state = await feature_repo._upsert_source_record_state(
            migrated_session, other.source_record,
        )
        await feature_repo.upsert_source_link(
            migrated_session, SourceLink.model_validate(other.source_link),
            feature_id=identity.feature_id,
        )
        await feature_repo._apply_provider_field_values(
            migrated_session, feature_id=identity.feature_id,
            provider_dataset_id=state.provider_dataset_id,
            source_membership=feature_repo._ProviderSourceMembership(
                source_entity_key=state.source_entity_key,
                source_record_key=state.source_record_key,
            ),
            expected_row_revision=await _revision(migrated_session, identity.feature_id),
            values='{"core.category":"02020000","core.marker_icon":"cafe"}', geometry_wkt="{}",
        )
    before = await _snapshot(migrated_session, identity.feature_id)
    async with as_dagster_runtime(migrated_session):
        result = await feature_repo.load_bundle(migrated_session, bundle)
    assert result.features_updated == 0
    assert await _snapshot(migrated_session, identity.feature_id) == before


async def test_old_artifact_cannot_reproject_current_head(
    migrated_session: AsyncSession,
) -> None:
    old = await _mcst_bundle("이전 원문")
    old = old.model_copy(update={"feature": old.feature.model_copy(update={
        "category": "01040000", "marker_icon": "museum",
    })})
    current = await _mcst_bundle("현재 원문", _FETCHED + timedelta(days=1))
    async with as_dagster_runtime(migrated_session):
        await feature_repo.load_bundle(migrated_session, old)
        await feature_repo.load_bundle(migrated_session, current)
    identity = await feature_identity.resolve_feature_identity(
        migrated_session, current.feature.feature_id,
    )
    assert identity is not None
    before = await _snapshot(migrated_session, identity.feature_id)
    async with as_dagster_runtime(migrated_session):
        result = await feature_repo.load_bundle(migrated_session, old)
    assert result.features_updated == 0
    assert await _snapshot(migrated_session, identity.feature_id) == before


@pytest.mark.parametrize("statement", [
    "SELECT * FROM feature.feature_base_field_values WHERE false",
    "SELECT value_geometry FROM feature.feature_base_field_values WHERE false",
    "UPDATE feature.feature_base_field_values SET value_json='null'::jsonb WHERE false",
    "DELETE FROM feature.feature_base_field_values WHERE false",
])
async def test_projection_reader_cannot_read_other_columns_or_write_directly(
    migrated_session: AsyncSession, statement: str,
) -> None:
    with pytest.raises(DBAPIError) as caught:
        async with migrated_session.begin_nested(), as_dagster_runtime(migrated_session):
            await migrated_session.execute(text(statement))
    assert caught.value.orig.sqlstate == "42501"


async def test_projection_column_acl_reconcile_removes_drift_and_converges(
    dagster_runtime_engine: AsyncEngine,
) -> None:
    from kortravelmap.infra.db import make_async_engine
    from kortravelmap.infra.runtime_privileges import reconcile_runtime_privileges_in_transaction

    setup = make_async_engine(
        dagster_runtime_engine.url.render_as_string(hide_password=False), pool_size=1,
    )
    try:
        async with setup.begin() as connection:
            await connection.execute(text("SET ROLE ktm_feature_schema_owner"))
            await connection.execute(text("""
                GRANT SELECT (source_raw_payload_hash), UPDATE (value_json)
                ON feature.feature_base_field_values TO ktm_feature_runtime
            """))
        for _ in range(2):
            async with setup.begin() as connection:
                await reconcile_runtime_privileges_in_transaction(connection)
                row = (await connection.execute(text("""
                    SELECT
                      has_column_privilege('ktm_feature_runtime',
                        'feature.feature_base_field_values', 'value_json', 'SELECT') AS needed,
                      has_column_privilege('ktm_feature_runtime',
                        'feature.feature_base_field_values', 'source_raw_payload_hash', 'SELECT')
                        AS unwanted,
                      has_column_privilege('ktm_feature_runtime',
                        'feature.feature_base_field_values', 'value_json', 'UPDATE') AS mutation
                """))).one()
                assert tuple(row) == (True, False, False)
    finally:
        await setup.dispose()


@pytest.mark.parametrize("contact_changed", [False, True])
async def test_kha_fallback_venue_override_is_not_a_new_provider_occurrence(
    migrated_session: AsyncSession, contact_changed: bool,
) -> None:
    from dataclasses import replace
    from datetime import date

    from kortravelmap.providers.krheritage import heritage_events_to_bundles
    from tests.unit.test_providers_krheritage import _Event

    event = _Event(sn=None, title="fallback 관리자 보완 행사",
                   starts_on=date(2026, 5, 1), ends_on=date(2026, 5, 3), place="종묘",
                   raw={"sDate": "2026-05-01", "eDate": "2026-05-03", "subDesc": "종묘"})
    [bundle] = await heritage_events_to_bundles([event], fetched_at=_FETCHED)
    async with as_dagster_runtime(migrated_session):
        await feature_repo.load_bundle(migrated_session, bundle)
    identity = await feature_identity.resolve_feature_identity(
        migrated_session, bundle.feature.feature_id,
    )
    assert identity is not None
    async with as_api_runtime(migrated_session):
        command = await _open_domain_command(
            migrated_session, actor="admin:projection-test",
            operation="admin.feature.override.author",
        )
        await admin_feature_repo.author_admin_feature_field_overrides(
            migrated_session, identity.feature_id,
            expected_row_revision=await _revision(migrated_session, identity.feature_id),
            reason_code="venue_clarification", operator="admin:projection-test",
            command_id=command, values={"event.venue_name": "종묘 정문"}, geometry_wkt={},
        )
    before = await _snapshot(migrated_session, identity.feature_id)
    if contact_changed:
        changed = replace(event, tel_name="02-1234-5678",
                          raw={**event.raw, "telName": "02-1234-5678"})
        [bundle] = await heritage_events_to_bundles(
            [changed], fetched_at=_FETCHED + timedelta(days=1),
        )
    async with as_dagster_runtime(migrated_session):
        result = await feature_repo.load_bundle(migrated_session, bundle)
    assert result.features_updated == int(contact_changed)
    row = (await migrated_session.execute(text("""
        SELECT venue_name, tel FROM feature.feature_events WHERE feature_id=CAST(:id AS uuid)
    """), {"id": identity.feature_id})).one()
    assert row[0] == "종묘 정문"
    if contact_changed:
        assert row[1] == "02-1234-5678"
    after = await _snapshot(migrated_session, identity.feature_id)
    assert after["states"] == before["states"]
    if not contact_changed:
        assert after == before
