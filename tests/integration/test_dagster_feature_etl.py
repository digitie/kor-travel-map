"""Dagster Feature ETL asset → 실제 PostGIS 적재 검증."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from dagster import AssetExecutionContext, Failure, build_asset_context
from kortravelmap.dagster import assets as dagster_assets
from kortravelmap.dagster.assets import (
    run_feature_event_krheritage_events,
    run_feature_event_visitkorea_festivals,
    run_feature_geometry_knps_records,
    run_feature_place_knps_points,
    run_feature_place_krheritage_items,
    run_feature_place_mois_licenses,
    run_feature_place_transport_fuel_stations,
    run_feature_place_transport_rail_stations,
    run_feature_place_transport_rest_areas,
)
from kortravelmap.dagster.feature_operation_tracking import (
    FeatureOperationExecutionGuard,
)
from kortravelmap.dagster.mois_chunked_load import resolve_mois_load_plan
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.dto import Address, Coordinate
from kortravelmap.infra.db import make_async_engine
from kortravelmap.providers.feature_operation_registry import (
    FEATURE_OPERATION_HANDLERS,
)
from kortravelmap.providers.kor_travel_transport import parse_rail_station
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._db_cleanup import truncate_committed_test_rows
from tests.integration._tourapi_festival import festival_item

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))
_FETCHED = datetime(2026, 6, 2, 12, 0, tzinfo=_KST)
# ``source_entities``를 빼면 안 된다. record만 지우면 entity가 링크 없이 남아
# 정합성 검사 F1(orphan source_entity)이 **다른 테스트에서** 켜진다 — 이 파일은
# commit하므로 남는 행이 세션 전역에 보인다. 실측: 이 목록에 entity가 없어
# `test_consistency_reports` 9건이 단독 실행에선 통과하고 전체 실행에선 실패했다.
# (heads는 record CASCADE로 함께 지워지지만 명시해 의도를 남긴다.)
_TRUNCATE_SQL = (
    "TRUNCATE feature.features, provider_sync.source_entities, "
    "provider_sync.source_entity_heads, provider_sync.source_records, "
    "provider_sync.source_links, provider_sync.provider_sync_state, "
    "provider_sync.notice_lifecycle_scopes, "
    "provider_sync.notice_lineage_states, "
    "ops.dedup_review_queue RESTART IDENTITY CASCADE"
)


async def _no_tourapi_details(
    _settings: object, _content_ids: object, **_kwargs: object
) -> dict[str, Any]:
    """TourAPI 상세(``detailCommon2``) 대역 — 통합 테스트는 원천을 부르지 않는다."""
    return {}


_KST_TZ = timezone(timedelta(hours=9))


@dataclass(frozen=True)
class _Station:
    uni_id: str
    name: str
    brand: object | None
    address_road: str | None
    address_jibun: str | None
    lon: float | None
    lat: float | None
    tel: str | None = None
    lpg_yn: str | bool | None = None


@dataclass(frozen=True)
class _RestArea:
    name: str
    route_name: str | None
    direction: str | None
    lat: float | None
    lon: float | None
    phone_number: str | None


@dataclass(frozen=True)
class _HeritageKey:
    ccba_kdcd: str
    ccba_asno: str
    ccba_ctcd: str

    @property
    def natural_key(self) -> str:
        return f"{self.ccba_kdcd}-{self.ccba_asno}-{self.ccba_ctcd}"


@dataclass(frozen=True)
class _HeritageItem:
    key: _HeritageKey
    name_ko: str
    category: str | None = None
    region: str | None = None
    sigungu: str | None = None
    longitude: Decimal | float | None = None
    latitude: Decimal | float | None = None
    location_text: str | None = None
    designated_at: str | None = None
    owner: str | None = None
    image_url: str | None = None


@dataclass(frozen=True)
class _HeritageEvent:
    sn: str | None
    title: str | None
    starts_on: date | None = None
    ends_on: date | None = None
    place: str | None = None
    tel_name: str | None = None
    address: str | None = None
    longitude: Decimal | float | None = None
    latitude: Decimal | float | None = None
    main_image: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _MoisRecord:
    service_slug: str
    mng_no: str | None = "DAGSTER-MOIS-001"
    is_open: bool | None = True
    place_name: str | None = "덕수궁 전통찻집"
    category: str | None = None
    title: str | None = None
    opn_authority_code: str | None = None
    status_code: str | None = "01"
    status_name: str | None = "영업/정상"
    detail_status_code: str | None = None
    detail_status_name: str | None = None
    license_date: date | None = None
    telno: str | None = None
    road_address: str | None = "서울특별시 종로구 세종대로 1"
    lot_address: str | None = "서울특별시 종로구 세종로 1"
    road_zip: str | None = None
    lot_zip: str | None = None
    legal_dong_code: str | None = None
    road_name_code: str | None = None
    building_management_number: str | None = None
    lon: float | None = 126.9700
    lat: float | None = 37.5700
    source_x: float | None = None
    source_y: float | None = None
    business_type_name: str | None = None
    subtype_name: str | None = None
    multi_use_business_place_yn: str | None = None
    sanitation_business_status_name: str | None = None
    facility_total_scale: str | None = None
    water_supply_facility_type_name: str | None = None
    culture_sports_business_type_name: str | None = None
    sales_method_name: str | None = None
    designation_date: date | None = None
    building_usage_name: str | None = None
    ground_floor_count: int | None = None
    underground_floor_count: int | None = None
    total_floor_count: int | None = None
    facility_area: float | None = None
    total_area: float | None = None
    sickbed_count: int | None = None
    bed_count: int | None = None
    healthcare_worker_count: int | None = None
    hospital_room_count: int | None = None
    medical_institution_type_name: str | None = None
    medical_subject_names: str | None = None


@dataclass(frozen=True)
class _KnpsPoint:
    source_id: str
    name: str
    longitude: Decimal | None
    latitude: Decimal | None
    raw: dict[str, Any]


@dataclass(frozen=True)
class _KnpsGeometry:
    source_id: str
    name: str
    geom_wkt: str
    raw: dict[str, Any]


class _ReverseGeocoder:
    async def __call__(self, coord: Coordinate) -> Address:
        lon = float(coord.lon)
        lat = float(coord.lat)
        if abs(lon - 126.9239) < 0.01 and abs(lat - 37.5263) < 0.01:
            return _address("1156010100", "11560", "11", "서울특별시", "영등포구")
        if abs(lon - 127.0376) < 0.01 and abs(lat - 37.4979) < 0.01:
            return _address("1168010100", "11680", "11", "서울특별시", "강남구")
        if abs(lon - 126.65) < 0.02 and abs(lat - 36.78) < 0.02:
            return _address("4421010100", "44210", "44", "충청남도", "서산시")
        if abs(lon - 129.35) < 0.02 and abs(lat - 35.80) < 0.02:
            return _address("4713010100", "47130", "47", "경상북도", "경주시")
        return _address("1111010100", "11110", "11", "서울특별시", "종로구")


@pytest.fixture
async def map_client(
    migrated_engine: Any,
) -> AsyncIterator[AsyncKorTravelMapClient]:
    client = AsyncKorTravelMapClient(migrated_engine)
    try:
        yield client
    finally:
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, _TRUNCATE_SQL)


async def _canonical_ids(
    engine: Any, legacy_feature_ids: Sequence[str]
) -> dict[str, str]:
    """legacy ``f_*`` → 적재가 발급한 정본 키(uuid text) 매핑.

    T-VN-39 재키(alembic 309) 뒤 ``feature.features.feature_id``는 서버가 발급하는
    UUIDv7이다. asset이 metadata로 돌려주는 ``feature_ids``는 provider 변환기가
    유도한 legacy 주소이고(그 바깥 이름과 값은 재키가 건드리지 않는다), DB 행을
    가리키거나 read 응답과 비교할 때는 ``feature_aliases``에서 한 번 정본 키로
    바꾼다 — 그 등록부가 legacy 문자열에서 정본 키로 가는 유일한 입구다
    (ADR-098 결정 6).
    """
    wanted = list(dict.fromkeys(legacy_feature_ids))
    async with AsyncSession(engine) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT a.alias, CAST(a.feature_id AS text) AS feature_id "
                    "FROM feature.feature_aliases AS a "
                    "WHERE a.alias_kind = 'legacy_feature_id' "
                    "  AND a.alias = ANY(CAST(:aliases AS text[]))"
                ),
                {"aliases": wanted},
            )
        ).all()
    mapping = {str(row.alias): str(row.feature_id) for row in rows}
    missing = [alias for alias in wanted if alias not in mapping]
    assert not missing, (
        f"legacy 주소 {missing!r}가 정본 키로 해석되지 않았다 — provider 적재 "
        "경로가 alias를 남기지 않았거나 Feature가 적재되지 않았다."
    )
    return mapping


async def test_dagster_assets_validate_coordinates_and_load_to_postgis(
    map_client: AsyncKorTravelMapClient,
    migrated_engine: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        dagster_assets, "fetch_visitkorea_attraction_details", _no_tourapi_details
    )
    results = [
        await _run_asset(
            run_feature_event_visitkorea_festivals,
            map_client,
            visitkorea_festivals=[
                festival_item("DAGSTER-FESTIVAL-001", "서울 봄꽃 축제", overview="봄꽃 축제.")
            ],
        ),
        await _run_asset(
            run_feature_place_transport_fuel_stations,
            map_client,
            transport_fuel_stations=[
                _Station(
                    uni_id="DAGSTER-OPINET-001",
                    name="SK주유소 강남점",
                    brand="SKE",
                    address_road="서울특별시 강남구 테헤란로 100",
                    address_jibun=None,
                    lon=127.0376,
                    lat=37.4979,
                    tel="02-1234-5678",
                    lpg_yn="Y",
                )
            ],
        ),
        await _run_asset(
            run_feature_place_transport_rest_areas,
            map_client,
            transport_rest_areas=[
                _RestArea(
                    name="서산휴게소",
                    route_name="서해안고속도로",
                    direction="부산방향",
                    lat=36.7800,
                    lon=126.6500,
                    phone_number="041-1234-5678",
                )
            ],
        ),
        await _run_asset(
            run_feature_place_krheritage_items,
            map_client,
            krheritage_items=[
                _HeritageItem(
                    key=_HeritageKey(
                        ccba_kdcd="11",
                        ccba_asno="DAGSTER001",
                        ccba_ctcd="37",
                    ),
                    name_ko="석굴암 석굴",
                    category="전통사찰",
                    longitude=Decimal("129.349"),
                    latitude=Decimal("35.795"),
                    location_text="경상북도 경주시 진현동",
                    designated_at="19621220",
                    owner="불국사",
                )
            ],
        ),
        await _run_asset(
            run_feature_event_krheritage_events,
            map_client,
            krheritage_events=[
                _HeritageEvent(
                    sn="DAGSTER-HERITAGE-EVENT-001",
                    title="경주 전통문화 행사",
                    starts_on=date(2026, 9, 1),
                    ends_on=date(2026, 9, 2),
                    place="경주 문화마당",
                    address="경상북도 경주시 교동",
                    longitude=Decimal("129.350"),
                    latitude=Decimal("35.796"),
                )
            ],
        ),
        await _run_asset(
            run_feature_place_mois_licenses,
            map_client,
            mois_license_records=[_MoisRecord(service_slug="general_restaurants")],
            # 운영 기본 plan(전 업종 = 월간 schedule 경로) — definitions.py의 mois_load_plan
            # resource가 빈 run_config에서 만드는 것과 같다(ADR-108).
            mois_load_plan=resolve_mois_load_plan(
                KorTravelMapSettings.model_construct(
                    mois_source_db_path=None,
                    mois_geocode_concurrency=2,
                    mois_load_run_budget_seconds=14_400,
                )
            ),
        ),
        await _run_asset(
            run_feature_place_knps_points,
            map_client,
            knps_point_records=[
                _KnpsPoint(
                    source_id="DAGSTER-KNPS-POINT-001",
                    name="북한산 탐방지원센터",
                    longitude=Decimal("126.9876"),
                    latitude=Decimal("37.6584"),
                    raw={"MNG_NO": "DAGSTER-KNPS-POINT-001"},
                )
            ],
            knps_point_dataset_key="knps_visitor_centers",
        ),
        await _run_asset(
            run_feature_geometry_knps_records,
            map_client,
            knps_geometry_records=[
                _KnpsGeometry(
                    source_id="DAGSTER-KNPS-GEOM-001",
                    name="북한산 둘레길",
                    geom_wkt="LINESTRING(126.98 37.65, 126.99 37.66, 127.0 37.67)",
                    raw={"NO": "DAGSTER-KNPS-GEOM-001"},
                )
            ],
            knps_geometry_dataset_key="knps_trails",
        ),
    ]

    feature_results = [result for result in results if hasattr(result, "feature_ids")]

    assert len(feature_results) == len(results)
    assert all(result.load.features_inserted == 1 for result in feature_results)
    assert all(not result.address_validation.has_errors for result in feature_results)

    feature_ids = [
        feature_id for result in feature_results for feature_id in result.feature_ids
    ]
    assert len(feature_ids) == 8

    # 조회 키는 적재가 발급한 정본 키다 — asset이 돌려준 ``f_*``는 그 주소다.
    canonical_ids = await _canonical_ids(migrated_engine, feature_ids)
    for feature_id in feature_ids:
        row = await map_client.get_feature(canonical_ids[feature_id])
        assert row is not None
        assert row["coord_5179_srid"] == 5179
        assert row["legal_dong_code"] is not None
        assert row["sigungu_code"] is not None

    async with AsyncSession(migrated_engine) as session:
        feature_count = await session.scalar(text("SELECT count(*) FROM feature.features"))
        source_count = await session.scalar(
            text("SELECT count(*) FROM provider_sync.source_records")
        )
    # 유가 price·돌발 notice asset은 ADR-114 결정 7(1단계, migration 419)로 퇴역했다 — 그 현재
    # 상태는 Valkey(`transport_state_*`)가 든다(`tests/integration/test_valkey_transport_state.py`).
    assert feature_count == 8
    assert source_count == 8


def _rail_row(natural_key: str, name: str, operator: str, lat: float, lon: float) -> Any:
    parts = natural_key.split("|")
    return parse_rail_station(
        {
            "natural_key": natural_key,
            "source": "kric_file",
            "name": name,
            "operator_name": operator,
            "line_name": parts[1],
            "station_number": parts[2],
            "latitude": lat,
            "longitude": lon,
            "operator_code": None,
            "line_code": None,
            "station_code": None,
            "code_station_name": None,
            "code_collected_at": None,
            "code_active": False,
            "mapping_method": None,
            "mapping_revision": "r1",
            "admin": None,
        }
    )


async def _active_rail_station_names(engine: Any) -> list[tuple[str, str]]:
    async with AsyncSession(engine) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT i.natural_key, f.name "
                    "FROM provider_sync.provider_feature_identities AS i "
                    "JOIN provider_sync.provider_datasets AS d "
                    "  ON d.provider_dataset_id = i.provider_dataset_id "
                    "JOIN feature.features AS f ON f.feature_id = i.feature_id "
                    "WHERE d.dataset_key = 'transport_rail_stations' "
                    "  AND f.lifecycle_state = 'active' ORDER BY 1"
                )
            )
        ).all()
    return [(str(row[0]), str(row[1])) for row in rows]


async def test_rail_stations_keep_their_anchor_and_retire_what_transport_drops(
    map_client: AsyncKorTravelMapClient,
    migrated_engine: Any,
) -> None:
    """ADR-120: 노선이 새로 생겨도 이미 적재된 역 자연키가 남고, transport가 뺀 역은 퇴역한다."""
    seoul_line1 = _rail_row(
        "서울교통공사|1호선|133|서울역", "서울역", "서울교통공사", 37.5546, 126.9706
    )
    jonggak = _rail_row("서울교통공사|1호선|131|종각", "종각", "서울교통공사", 37.5702, 126.9831)
    await _run_asset(
        run_feature_place_transport_rail_stations,
        map_client,
        transport_rail_stations=[seoul_line1, jonggak],
    )
    assert await _active_rail_station_names(migrated_engine) == [
        ("서울교통공사::1호선::131::종각", "종각역"),
        ("서울교통공사::1호선::133::서울역", "서울역"),
    ]
    # 자연키가 더 작은 공항철도 서울역 행이 새로 들어오고 종각이 빠진다.
    airport_line = _rail_row(
        "공항철도|공항철도|A01|서울역", "서울역", "공항철도", 37.5536, 126.9698
    )
    await _run_asset(
        run_feature_place_transport_rail_stations,
        map_client,
        transport_rail_stations=[airport_line, seoul_line1],
    )
    assert await _active_rail_station_names(migrated_engine) == [
        ("서울교통공사::1호선::133::서울역", "서울역"),
    ]


async def _rest_area_states(engine: Any) -> list[tuple[str, str]]:
    async with AsyncSession(engine) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT i.natural_key, f.lifecycle_state "
                    "FROM provider_sync.provider_feature_identities AS i "
                    "JOIN provider_sync.provider_datasets AS d "
                    "  ON d.provider_dataset_id = i.provider_dataset_id "
                    "JOIN feature.features AS f ON f.feature_id = i.feature_id "
                    "WHERE d.dataset_key = 'transport_rest_areas' ORDER BY 1"
                )
            )
        ).all()
    return [(str(row[0]), str(row[1])) for row in rows]


_REST_AREA_PAIRS_SQL = """
WITH dataset AS (
  SELECT provider_dataset_id FROM provider_sync.provider_datasets
   WHERE provider = 'kor-travel-transport' AND dataset_key = 'transport_rest_areas'
), pairs AS (
  SELECT old.feature_id AS old_uuid, new.feature_id AS new_uuid,
         old.natural_key AS old_key, new.natural_key AS new_key
    FROM provider_sync.provider_feature_identities AS old
    JOIN provider_sync.provider_feature_identities AS new
      ON new.provider_dataset_id = old.provider_dataset_id
     AND new.feature_kind = old.feature_kind
     AND new.natural_key <> old.natural_key
     AND regexp_replace(new.natural_key, '::[^:]*::[^:]*$', '')
       = regexp_replace(old.natural_key, '::[^:]*::[^:]*$', '')
   WHERE old.provider_dataset_id = (SELECT provider_dataset_id FROM dataset)
     AND old.feature_kind = 'place'
     AND old.natural_key LIKE '%::::'
     AND new.natural_key NOT LIKE '%::::'
)
"""
_UNAMBIGUOUS = """
SELECT old_uuid, min(new_uuid::text)::uuid AS new_uuid, old_key, min(new_key) AS new_key
  FROM pairs GROUP BY old_uuid, old_key HAVING count(*) = 1
"""
_AMBIGUOUS = """
SELECT old_key, array_agg(new_key) AS new_keys FROM pairs GROUP BY old_key HAVING count(*) > 1
"""


async def test_rest_area_key_change_retires_the_old_feature(
    map_client: AsyncKorTravelMapClient,
    migrated_engine: Any,
) -> None:
    """ADR-136: 원천이 노선·방향을 채우면 키가 ``이름::::`` → ``이름::노선::방향``으로 바뀐다.

    옛 휴게소는 퇴역한다. transport 3일 창 동안 한 export에 두 꼴이 함께 와도 옛 행은 새 휴게소로
    대체된다.
    """
    legacy = _RestArea(
        name="강릉(강릉)",
        route_name=None,
        direction=None,
        lat=37.758206,
        lon=128.806648,
        phone_number="033-648-8850",
    )
    await _run_asset(
        run_feature_place_transport_rest_areas, map_client, transport_rest_areas=[legacy]
    )
    assert await _rest_area_states(migrated_engine) == [("강릉(강릉)::::", "active")]
    filled = replace(legacy, route_name="영동선", direction="하행")
    await _run_asset(
        run_feature_place_transport_rest_areas,
        map_client,
        transport_rest_areas=[legacy, filled],  # transport CURRENT_SET_WINDOW 겹침
    )
    assert sorted(await _rest_area_states(migrated_engine)) == [
        ("강릉(강릉)::::", "retired"),
        ("강릉(강릉)::영동선::하행", "active"),
    ]
    # 설계 docs/etl/rest-area-fuel-link.md §5 "UUID 짝 조회"와 같은 질의 — 모호하지 않은 짝 1,
    # 모호 0.
    async with AsyncSession(migrated_engine) as session:
        unambiguous = (await session.execute(text(_REST_AREA_PAIRS_SQL + _UNAMBIGUOUS))).all()
        ambiguous = (await session.execute(text(_REST_AREA_PAIRS_SQL + _AMBIGUOUS))).all()
    assert [(row.old_key, row.new_key) for row in unambiguous] == [
        ("강릉(강릉)::::", "강릉(강릉)::영동선::하행")
    ]
    assert unambiguous[0].old_uuid != unambiguous[0].new_uuid
    assert ambiguous == []


_RUNTIME_PASSWORD = "tvn34-test-only-service-password"


async def _domain_command_row(engine: Any, *, actor: str, operation: str) -> int:
    async with engine.begin() as connection:
        return int(
            await connection.scalar(
                text(
                    "INSERT INTO ops.domain_commands (actor, operation, idempotency_key, "
                    "request_fingerprint) VALUES (:actor, :operation, "
                    "x_extension.gen_random_uuid(), encode(x_extension.digest(convert_to("
                    "x_extension.gen_random_uuid()::text, 'UTF8'), 'sha256'), 'hex')) "
                    "RETURNING command_id"
                ),
                {"actor": actor, "operation": operation},
            )
        )


async def _curation_item_on(engine: Any, runtime: Any, feature_id: str) -> tuple[str, str]:
    """관리자 명령 절차로 테마·컬렉션·항목(sort_order 7)을 만든다 — (collection_id, item_id)."""
    actor = "admin:rest-area-remap-test"
    suffix = feature_id.replace("-", "")[:12]

    async def _call(operation: str, sql: str, params: dict[str, Any]) -> Any:
        command = await _domain_command_row(engine, actor=actor, operation=operation)
        async with runtime.begin() as connection:
            await connection.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            return (
                await connection.execute(
                    text(sql), {**params, "command_id": command, "actor": actor}
                )
            ).mappings().one()

    theme = await _call(
        "admin.curated-theme.create",
        "CALL feature.create_curated_theme_command(:slug, 'Rest areas', '', 'test', "
        "'admin_only', '{}'::jsonb, :command_id, :actor, NULL, NULL)",
        {"slug": f"rest-theme-{suffix}"},
    )
    collection = await _call(
        "admin.curation-collection.create",
        "CALL feature.create_curation_collection_command(:key, CAST(:theme_id AS uuid), NULL, "
        "'Rest areas', '', NULL, 'draft', 'admin_only', '{}'::jsonb, :command_id, :actor, "
        "NULL, NULL)",
        {"key": f"rest-{suffix}", "theme_id": str(theme["o_theme_id"])},
    )
    collection_id = str(collection["o_collection_id"])
    item = await _call(
        "admin.curation-item.create",
        "CALL feature.create_curation_item_command(CAST(:collection_id AS uuid), "
        "CAST(:feature_id AS uuid), NULL, 'rest-1', 'primary', NULL, NULL, 'included', 7, "
        "'휴게 정차', NULL, 'food_stop', 'manual_review', '{\"note\": \"keep\"}'::jsonb, "
        ":command_id, :actor, NULL, NULL, NULL)",
        {"collection_id": collection_id, "feature_id": feature_id},
    )
    return collection_id, str(item["o_curation_item_id"])


async def _rest_area_uuid(engine: Any, natural_key: str) -> str:
    async with AsyncSession(engine) as session:
        return str(
            (
                await session.execute(
                    text(
                        "SELECT i.feature_id::text "
                        "FROM provider_sync.provider_feature_identities i "
                        "JOIN provider_sync.provider_datasets d "
                        "ON d.provider_dataset_id = i.provider_dataset_id "
                        "WHERE d.dataset_key = 'transport_rest_areas' AND i.natural_key = :key"
                    ),
                    {"key": natural_key},
                )
            ).scalar_one()
        )


async def test_rest_area_key_change_remaps_curation_items(
    map_client: AsyncKorTravelMapClient,
    migrated_engine: Any,
) -> None:
    """소유자 결정(2026-12-02): 키 변화 뒤 옛 휴게소를 가리키던 큐레이션 항목을 새 휴게소로 옮긴다.

    dry-run 수 → 적용 → 다시 적용(멱등). 관리자 PATCH와 같은 절차·장부를 쓴다.
    """
    from kortravelmap.api.rest_area_identity_remap import (
        apply_rest_area_curation_remap,
        plan_rest_area_curation_remap,
    )
    from sqlalchemy.ext.asyncio import async_sessionmaker

    legacy = _RestArea(
        name="강릉(강릉)", route_name=None, direction=None,
        lat=37.758206, lon=128.806648, phone_number=None,
    )
    await _run_asset(
        run_feature_place_transport_rest_areas, map_client, transport_rest_areas=[legacy]
    )
    old_uuid = await _rest_area_uuid(migrated_engine, "강릉(강릉)::::")
    runtime = make_async_engine(
        migrated_engine.url.set(
            username="ktm_feature_service", password=_RUNTIME_PASSWORD
        ).render_as_string(hide_password=False),
        pool_size=1,
    )
    try:
        collection_id, item_id = await _curation_item_on(migrated_engine, runtime, old_uuid)
        await _run_asset(
            run_feature_place_transport_rest_areas,
            map_client,
            transport_rest_areas=[legacy, replace(legacy, route_name="영동선", direction="하행")],
        )
        new_uuid = await _rest_area_uuid(migrated_engine, "강릉(강릉)::영동선::하행")
        factory = async_sessionmaker(runtime, expire_on_commit=False)

        async with factory() as session:
            plan = await plan_rest_area_curation_remap(session)
        assert plan.counts() == {
            "found": 1, "remappable": 1, "ambiguous": 0, "unpaired": 0, "already_new": 0
        }
        assert plan.moves[0].new_feature_id == new_uuid
        # dry-run은 쓰지 않았다.
        async with factory() as session:
            assert (await plan_rest_area_curation_remap(session)).counts()["remappable"] == 1

        result = await apply_rest_area_curation_remap(factory, plan)
        assert result.counts() == {"moved": 1, "replayed": 0, "skipped": 0}
        async with AsyncSession(migrated_engine) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT feature_id::text AS feature_id, sort_order, status, "
                        "curation_relation, item_title, metadata FROM feature.curation_items "
                        "WHERE curation_item_id = CAST(:item_id AS uuid)"
                    ),
                    {"item_id": item_id},
                )
            ).mappings().one()
        assert row["feature_id"] == new_uuid
        assert (row["sort_order"], row["status"], row["curation_relation"], row["item_title"]) == (
            7, "included", "food_stop", "휴게 정차"
        )
        assert row["metadata"] == {"note": "keep"}

        # 멱등: 다시 계획하면 옮길 것이 없고, 옛 계획을 다시 적용해도 바뀌지 않는다.
        async with factory() as session:
            assert (await plan_rest_area_curation_remap(session)).counts() == {
                "found": 0, "remappable": 0, "ambiguous": 0, "unpaired": 0, "already_new": 1
            }
        again = await apply_rest_area_curation_remap(factory, plan)
        assert again.counts() == {"moved": 0, "replayed": 1, "skipped": 0}
        assert collection_id
    finally:
        await runtime.dispose()


async def _active_knps_areas(engine: Any) -> list[tuple[str, str, str]]:
    async with AsyncSession(engine) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT pd.dataset_key, a.area_kind, f.name "
                    "FROM feature.features AS f "
                    "JOIN feature.feature_areas AS a USING (feature_id) "
                    "JOIN provider_sync.source_links AS sl ON sl.feature_id = f.feature_id "
                    " AND sl.source_role = 'primary' "
                    "JOIN provider_sync.source_entities AS se "
                    "  ON se.source_entity_key = sl.source_entity_key "
                    "JOIN provider_sync.provider_datasets AS pd "
                    "  ON pd.provider_dataset_id = se.provider_dataset_id "
                    "WHERE f.lifecycle_state = 'active' AND pd.provider = 'python-knps-api' "
                    "ORDER BY 1, 2, 3"
                )
            )
        ).all()
    return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]


_PARK_POLY = "POLYGON((126.95 37.62, 127.02 37.62, 127.02 37.70, 126.95 37.70, 126.95 37.62))"


async def test_knps_area_snapshot_retires_buffer_and_refuses_empty_snapshot(
    map_client: AsyncKorTravelMapClient,
    migrated_engine: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """국립공원 경계 재원천화(2026-11-27): 보호지역 snapshot → 공원경계(버퍼) 빈 snapshot 순서.

    - 보호지역 dataset의 `National Park` 행이 national_park area로 선다.
    - 공원경계(3 km 버퍼)를 돌리면 예전 버퍼 면이 snapshot 부재로 은퇴한다.
    - 싣는 area dataset이 bundle 0건이면 은퇴 전에 실패한다(빈 snapshot 붕괴 방지).
    """
    from kortravelmap.providers import knps as knps_mod

    # 1) 옛 상태: 버퍼 면이 실려 있다(unloaded 이전 spec으로 적재).
    buffer_spec = knps_mod.KNPS_GEOMETRY_DATASETS["knps_park_boundaries"]
    legacy = knps_mod.KnpsGeometryDatasetSpec(
        "knps_park_boundaries",
        feature_kind=buffer_spec.feature_kind,
        detail_kind=buffer_spec.detail_kind,
        allowed_geom_types=buffer_spec.allowed_geom_types,
        category=buffer_spec.category,
        marker_icon=buffer_spec.marker_icon,
        marker_color=buffer_spec.marker_color,
    )
    monkeypatch.setitem(knps_mod.KNPS_GEOMETRY_DATASETS, "knps_park_boundaries", legacy)
    await _run_asset(
        run_feature_geometry_knps_records,
        map_client,
        knps_geometry_records=[
            _KnpsGeometry(
                source_id="L999M001S009",
                name="북한산",
                geom_wkt=_PARK_POLY,
                raw={"NPK_CD": "L999M001S009", "NPK_NM": "북한산"},
            )
        ],
        knps_geometry_dataset_key="knps_park_boundaries",
    )
    monkeypatch.setitem(knps_mod.KNPS_GEOMETRY_DATASETS, "knps_park_boundaries", buffer_spec)

    # 2) 보호지역 snapshot — 국립공원 행 + 도립공원 행.
    await _run_asset(
        run_feature_geometry_knps_records,
        map_client,
        knps_geometry_records=[
            _KnpsGeometry(
                source_id="10932",
                name="북한산",
                geom_wkt=_PARK_POLY,
                raw={"WDPA_PID": "10932.0", "ORIG_NAME": "북한산", "DESIG_ENG": "National Park"},
            ),
            _KnpsGeometry(
                source_id="555571000",
                name="가상 도립공원",
                geom_wkt=_PARK_POLY,
                raw={"WDPA_PID": "555571000.0", "ORIG_NAME": "가상 도립공원",
                     "DESIG_ENG": "Provincial Park", "MARINE": "0"},
            ),
        ],
        knps_geometry_dataset_key="knps_protected_areas",
    )
    assert await _active_knps_areas(migrated_engine) == [
        ("knps_park_boundaries", "national_park", "북한산"),
        ("knps_protected_areas", "national_park", "북한산 국립공원"),
        ("knps_protected_areas", "protected_area", "가상 도립공원"),
    ]

    # 3) 공원경계(버퍼)를 돌리면 원천을 받지 않고 빈 snapshot으로 버퍼 면을 은퇴시킨다.
    await _run_asset(
        run_feature_geometry_knps_records,
        map_client,
        knps_geometry_records=[],
        knps_geometry_dataset_key="knps_park_boundaries",
    )
    assert await _active_knps_areas(migrated_engine) == [
        ("knps_protected_areas", "national_park", "북한산 국립공원"),
        ("knps_protected_areas", "protected_area", "가상 도립공원"),
    ]

    # 4) 싣는 area dataset이 bundle 0건(헤더 변경 등) — 은퇴하지 않고 실패한다.
    with pytest.raises(Failure, match="bundle 0건"):
        await _run_asset(
            run_feature_geometry_knps_records,
            map_client,
            knps_geometry_records=[
                _KnpsGeometry(
                    source_id="10932",
                    name="북한산",
                    geom_wkt=_PARK_POLY,
                    raw={"WDPA_PID": "10932.0", "ORIG_NAME": "북한산", "DESIG": "국립공원"},
                )
            ],
            knps_geometry_dataset_key="knps_protected_areas",
        )
    assert len(await _active_knps_areas(migrated_engine)) == 2


async def _run_asset(
    runner: Callable[[AssetExecutionContext], Awaitable[Any]],
    client: AsyncKorTravelMapClient,
    **resources: object,
) -> Any:
    if "feature_operation_guard" not in resources:
        # asset 이름과 operation key는 registry에서 1:1이다(`run_<asset>` ↔ `<asset>_job`).
        # 등록된 operation일 때만 guard를 넣는다 — 그렇지 않은 helper asset은 그대로 둔다.
        operation_key = f"{runner.__name__.removeprefix('run_')}_job"
        if operation_key in FEATURE_OPERATION_HANDLERS:
            resources["feature_operation_guard"] = await _guard_resource(
                client, operation_key
            )
    context = build_asset_context(
        resources={
            "kor_travel_map_client": client,
            "reverse_geocoder": _ReverseGeocoder(),
            "fetched_at": _FETCHED,
            **resources,
        }
    )
    return await runner(context)


async def _guard_resource(
    client: AsyncKorTravelMapClient,
    operation_key: str,
) -> FeatureOperationExecutionGuard:
    """asset이 sync-state를 쓰려면 feature-operation guard가 있어야 한다.

    프로덕션에서는 ``run_tracked_feature_asset``이 실행 시작 시 이 guard를 넣는다.
    sync state의 정체성이 triple이 된 뒤(ADR-088) provider/dataset label로는 어느
    행인지 결정되지 않으므로, 직접 호출하는 테스트도 실행이 어느 operation인지
    똑같이 선언해야 한다 — 역산 fallback은 두지 않는 것이 계약이다.
    """

    memberships = await client.resolve_feature_operation_memberships(
        operation_key=operation_key,
    )
    return FeatureOperationExecutionGuard(
        client=client,
        instance=None,
        operation_key=operation_key,
        memberships=memberships,
        dagster_run_id="00000000-0000-4000-8000-000000000001",
        trigger_kind="schedule",
    )


def _address(
    bjd_code: str,
    sigungu_code: str,
    sido_code: str,
    sido_name: str,
    sigungu_name: str,
) -> Address:
    return Address(
        legal=f"{sido_name} {sigungu_name}",
        bjd_code=bjd_code,
        sigungu_code=sigungu_code,
        sido_code=sido_code,
        sido_name=sido_name,
        sigungu_name=sigungu_name,
    )
