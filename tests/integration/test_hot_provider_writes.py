"""provider 적재 쓰기 증폭 축소(alembic 474, T-MDB-WAL).

고정하는 것:

- 474의 색인 두 개는 바뀌는 열이 빠진 정의이고 세 표에 fillfactor가 있다.
- 같은 record·같은 값의 patch는 base·Feature 행을 다시 쓰지 않는다(행 ``ctid`` 그대로 — 한
  transaction 안이라 ``xmin``으로는 못 본다).
- raw만 바뀐 record(값 동일)는 base 출처만 옮긴다 — ``base_revision``·Feature revision·
  ``updated_at`` 그대로, 출처는 새 head record(검증 trigger의 "current record" 규칙 그대로).
- 값이 바뀐 field만 새 ``base_revision``(= 새 Feature revision)을 받는다.
- 같은 원본 재적재는 dataset당 한 문장으로 끝나고(per-row 문장 없음) 관측 시각은 앞으로 간다.
  같은 chunk의 바뀐 bundle은 평소 경로로 간다.
- 같은 스탬프는 다시 쓰지 않는다(반환 0).

세션은 테스트마다 롤백된다(``migrated_session``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.dto import Address, Coordinate
from kortravelmap.dto.geo_dataset import DatasetRef, GeoApplied, GeoLoadContext
from kortravelmap.infra import feature_identity
from kortravelmap.infra.feature_geocode_stamp_repo import get_stamp, upsert_stamps
from kortravelmap.infra.feature_repo import load_bundles
from kortravelmap.providers.visitkorea_attractions import tourapi_attractions_to_bundles
from tests.integration.perf_gate import count_sql_statements

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_FETCHED = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _Item:
    content_id: str
    title: str
    content_type_id: str | None = "12"
    addr1: str | None = "부산광역시 중구 용두산길 37-30"
    addr2: str | None = None
    zipcode: str | None = None
    tel: str | None = "051-000-0000"
    first_image: str | None = None
    first_image2: str | None = None
    map_x: float | None = 129.0324096
    map_y: float | None = 35.1011207
    lcls_systm1: str | None = "VE"
    lcls_systm2: str | None = "VE01"
    lcls_systm3: str | None = "VE010200"
    l_dong_regn_cd: str | None = "26"
    l_dong_signgu_cd: str | None = "110"
    created_time: datetime | None = None
    modified_time: datetime | None = datetime(2026, 3, 2, 1, 0, tzinfo=UTC)
    copyright_division_code: str | None = "Type1"
    overview: str | None = "용두산 공원의 전망탑."
    homepage: str | None = None


async def _reverse(coord: Coordinate) -> Address:
    del coord
    return Address(bjd_code="2611010100", sigungu_code="26110", sido_code="26")


async def _load(
    session: AsyncSession,
    items: list[_Item],
    fetched: datetime,
    *,
    geo: GeoLoadContext | None = None,
) -> Any:
    bundles = await tourapi_attractions_to_bundles(
        items, fetched_at=fetched, reverse_geocoder=_reverse
    )
    result = await load_bundles(session, bundles, geo=geo)
    await session.flush()
    return result, bundles


async def _feature_id(session: AsyncSession, legacy: str) -> str:
    identity = await feature_identity.resolve_feature_identity(session, legacy)
    assert identity is not None
    return identity.feature_id


async def _feature_row(session: AsyncSession, feature_id: str) -> dict[str, Any]:
    row = (
        (
            await session.execute(
                text(
                    "SELECT ctid::text AS ctid, row_revision, updated_at, name "
                    "FROM feature.features WHERE feature_id = CAST(:id AS uuid)"
                ),
                {"id": feature_id},
            )
        )
        .mappings()
        .one()
    )
    return dict(row)


async def _base_rows(session: AsyncSession, feature_id: str) -> dict[str, dict[str, Any]]:
    rows = (
        (
            await session.execute(
                text(
                    "SELECT field_path, ctid::text AS ctid, source_record_key, base_revision, "
                    "value_json FROM feature.feature_base_field_values "
                    "WHERE feature_id = CAST(:id AS uuid)"
                ),
                {"id": feature_id},
            )
        )
        .mappings()
        .all()
    )
    return {str(row["field_path"]): dict(row) for row in rows}


async def _head(session: AsyncSession, entity_id: str) -> dict[str, Any]:
    row = (
        (
            await session.execute(
                text(
                    "SELECT head.current_source_record_key, head.observed_at, entity.last_seen_at "
                    "FROM provider_sync.source_entities AS entity "
                    "JOIN provider_sync.source_entity_heads AS head USING (source_entity_key) "
                    "WHERE entity.source_entity_id = :id"
                ),
                {"id": entity_id},
            )
        )
        .mappings()
        .one()
    )
    return dict(row)


async def test_rebuilt_indexes_and_fillfactor(migrated_session: AsyncSession) -> None:
    rows = (
        (
            await migrated_session.execute(
                text(
                    "SELECT indexrelid::regclass::text AS name, pg_get_indexdef(indexrelid) AS def "
                    "FROM pg_index WHERE indexrelid IN ("
                    "'feature.idx_feature_base_field_values_source'::regclass, "
                    "'provider_sync.idx_source_entity_heads_lineage'::regclass)"
                )
            )
        )
        .mappings()
        .all()
    )
    defs = {str(row["name"]).split(".")[-1]: str(row["def"]) for row in rows}
    assert defs["idx_feature_base_field_values_source"].endswith(
        "USING btree (provider_dataset_id, source_entity_key)"
    )
    assert defs["idx_source_entity_heads_lineage"].endswith("USING btree (lineage_key)")
    options = dict(
        (
            await migrated_session.execute(
                text(
                    "SELECT c.oid::regclass::text, c.reloptions::text FROM pg_class AS c "
                    "WHERE c.oid IN ('feature.feature_base_field_values'::regclass, "
                    "'provider_sync.source_entity_heads'::regclass, "
                    "'provider_sync.source_entities'::regclass)"
                )
            )
        ).all()
    )
    assert options == {
        "feature.feature_base_field_values": "{fillfactor=85}",
        "provider_sync.source_entity_heads": "{fillfactor=80}",
        "provider_sync.source_entities": "{fillfactor=80}",
    }


async def test_raw_only_record_moves_base_provenance_without_rewriting_the_feature(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    item = _Item("9001001", "부산타워")
    _, bundles = await _load(session, [item], _FETCHED)
    feature_id = await _feature_id(session, bundles[0].feature.feature_id)
    feature_before = await _feature_row(session, feature_id)
    base_before = await _base_rows(session, feature_id)
    assert base_before

    # raw 전용 필드만 바뀐 record — 값은 그대로다.
    raw_only = replace(item, created_time=datetime(2025, 1, 1, tzinfo=UTC))
    result, changed = await _load(session, [raw_only], _FETCHED + timedelta(hours=1))
    assert changed[0].source_record.raw_payload_hash != bundles[0].source_record.raw_payload_hash
    assert result.source_records_inserted == 1
    assert result.features_updated == 0  # Feature는 그대로다 — 갱신으로 세지 않는다.
    head = await _head(session, item.content_id)
    feature_after = await _feature_row(session, feature_id)
    base_after = await _base_rows(session, feature_id)

    assert head["current_source_record_key"] == changed[0].source_record.source_record_key
    assert feature_after == feature_before
    assert base_after.keys() == base_before.keys()
    for path, row in base_after.items():
        assert row["source_record_key"] == head["current_source_record_key"], path
        assert row["base_revision"] == base_before[path]["base_revision"], path
        assert row["value_json"] == base_before[path]["value_json"], path


async def test_value_change_bumps_only_changed_fields(migrated_session: AsyncSession) -> None:
    session = migrated_session
    item = _Item("9001002", "광안대교")
    _, bundles = await _load(session, [item], _FETCHED)
    feature_id = await _feature_id(session, bundles[0].feature.feature_id)
    feature_before = await _feature_row(session, feature_id)
    base_before = await _base_rows(session, feature_id)

    await _load(session, [replace(item, title="광안대교 야경")], _FETCHED + timedelta(hours=1))
    feature_after = await _feature_row(session, feature_id)
    base_after = await _base_rows(session, feature_id)

    assert feature_after["name"] == "광안대교 야경"
    assert feature_after["row_revision"] == feature_before["row_revision"] + 1
    assert base_after["core.name"]["base_revision"] == feature_after["row_revision"]
    unchanged = [
        path
        for path, row in base_after.items()
        if row["value_json"] == base_before[path]["value_json"]
    ]
    assert unchanged
    for path in unchanged:
        assert base_after[path]["base_revision"] == base_before[path]["base_revision"], path


async def test_same_record_patch_writes_nothing(migrated_session: AsyncSession) -> None:
    session = migrated_session
    item = _Item("9001003", "용두산공원")
    _, bundles = await _load(session, [item], _FETCHED)
    feature_id = await _feature_id(session, bundles[0].feature.feature_id)
    revision = (await _feature_row(session, feature_id))["row_revision"]
    head = await _head(session, item.content_id)
    values = (
        await session.execute(
            text(
                "SELECT jsonb_object_agg(field_path, value_json) "
                "FILTER (WHERE value_geometry IS NULL), "
                "jsonb_object_agg(field_path, to_jsonb(x_extension.ST_AsText(value_geometry))) "
                "FILTER (WHERE value_geometry IS NOT NULL), max(provider_dataset_id) "
                "FROM feature.feature_base_field_values WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": feature_id},
        )
    ).one()
    entity_key = (
        await session.execute(
            text(
                "SELECT source_entity_key FROM provider_sync.source_entities "
                "WHERE source_entity_id = :id"
            ),
            {"id": item.content_id},
        )
    ).scalar_one()
    feature_before = await _feature_row(session, feature_id)
    base_before = await _base_rows(session, feature_id)
    row = (
        (
            await session.execute(
                text(
                    "CALL feature.apply_provider_feature_field_patch(CAST(:id AS uuid), "
                    ":dataset, :entity, :record, :revision, CAST(:values AS jsonb), "
                    "CAST(:geometry AS jsonb), NULL, NULL, NULL)"
                ),
                {
                    "id": feature_id,
                    "dataset": values[2],
                    "entity": entity_key,
                    "record": head["current_source_record_key"],
                    "revision": revision,
                    "values": json.dumps(values[0]),
                    "geometry": json.dumps(values[1] or {}),
                },
            )
        )
        .mappings()
        .one()
    )
    assert row["o_row_revision"] == revision
    assert row["o_applied_field_count"] > 0  # 보조 관측으로 간 것(0)과 구별된다.
    assert await _feature_row(session, feature_id) == feature_before
    assert await _base_rows(session, feature_id) == base_before


async def test_unchanged_reload_is_one_statement_per_dataset(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    items = [_Item(f"90020{i:02d}", f"재관측 관광지 {i}") for i in range(12)]
    await _load(session, items, _FETCHED)
    before = await _head(session, items[0].content_id)

    bind = session.bind
    with count_sql_statements(bind) as statements:
        result, _ = await _load(session, items, _FETCHED + timedelta(hours=2))
    assert result.bundles_total == len(items)
    assert result.source_links_updated == len(items)
    assert result.features_updated == 0
    assert result.source_records_inserted == 0
    # per-row 문장이 없다 — 12개 bundle이 상수 개 문장으로 끝난다.
    assert not [s for s in statements if "INSERT INTO provider_sync.source_records" in s]
    assert len(statements) < 12
    after = await _head(session, items[0].content_id)
    assert after["current_source_record_key"] == before["current_source_record_key"]
    assert after["observed_at"] > before["observed_at"]
    assert after["last_seen_at"] > before["last_seen_at"]

    # 같은 chunk에 바뀐 bundle이 섞이면 그 bundle만 평소 경로로 간다.
    mixed = [replace(items[0], title="이름이 바뀐 관광지"), *items[1:]]
    result, _ = await _load(session, mixed, _FETCHED + timedelta(hours=3))
    assert result.bundles_total == len(items)
    assert result.source_records_inserted == 1
    assert result.features_updated == 1


async def test_same_stamp_is_not_rewritten(migrated_session: AsyncSession) -> None:
    session = migrated_session
    item = _Item("9003001", "스탬프 관광지")
    _, bundles = await _load(session, [item], _FETCHED)
    feature_id = await _feature_id(session, bundles[0].feature.feature_id)
    ref = DatasetRef(version_token="dv1-" + "a" * 32, data_token="dd1-" + "1" * 32)
    assert await upsert_stamps(session, current=ref, outcomes={feature_id: "called"}) == 1
    assert await upsert_stamps(session, current=ref, outcomes={feature_id: "called"}) == 0
    assert await upsert_stamps(session, current=ref, outcomes={feature_id: "geocoded"}) == 1


async def test_old_token_not_called_stamp_goes_through_the_row_path(
    migrated_session: AsyncSession,
) -> None:
    """옛 토큰의 ``not_called`` 스탬프는 한 문장 재관측을 타지 않는다(#1645 리뷰).

    평소 경로는 같은 원본에도 스탬프를 현재 토큰·outcome(좌표가 있어 ``called``)으로 다시 쓴다.
    한 문장 재관측이 그 스탬프를 "그대로"로 받으면 Feature가 영영 다시 지오코딩되지 않는다.
    """
    session = migrated_session
    item = _Item("9003101", "옛 스탬프 관광지")
    _, bundles = await _load(session, [item], _FETCHED)
    feature_id = await _feature_id(session, bundles[0].feature.feature_id)
    version = "dv1-" + "a" * 32
    old = DatasetRef(version_token=version, data_token="dd1-" + "0" * 32)
    current_token = "dd1-" + "1" * 32
    current = DatasetRef(version_token=version, data_token=current_token)
    assert await upsert_stamps(session, current=old, outcomes={feature_id: "not_called"}) == 1

    geo = GeoLoadContext(
        geo_applied=GeoApplied(reverse=True, geocode=False),
        current_dataset=current,
        observed_data_tokens=frozenset({current_token}),
    )
    bind = session.bind
    with count_sql_statements(bind) as statements:
        await _load(session, [item], _FETCHED + timedelta(hours=1), geo=geo)
    # 평소 경로를 탔다 — per-row source record upsert가 돈다.
    assert [s for s in statements if "INSERT INTO provider_sync.source_records" in s]
    stamp = await get_stamp(session, feature_id)
    assert stamp is not None
    assert (stamp.geo_data_token, stamp.reverse_outcome) == (current_token, "called")

    # 이제 현재 토큰이다 — 다음 같은 원본 재관측은 한 문장으로 끝난다.
    with count_sql_statements(bind) as statements:
        await _load(session, [item], _FETCHED + timedelta(hours=2), geo=geo)
    assert not [s for s in statements if "INSERT INTO provider_sync.source_records" in s]
