"""Dagster Feature ETL asset → 실제 PostGIS 적재 검증."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from dagster import AssetExecutionContext, Failure, build_asset_context
from kortravelmap.dagster import assets as dagster_assets
from kortravelmap.dagster.assets import (
    run_feature_event_krheritage_events,
    run_feature_event_visitkorea_festivals,
    run_feature_place_knps_points,
    run_feature_place_krheritage_items,
    run_feature_place_mois_licenses,
)
from kortravelmap.dagster.feature_operation_tracking import (
    FeatureOperationExecutionGuard,
)
from kortravelmap.dagster.heritage_extended import (
    run_feature_place_krheritage_extended_heritages,
)
from kortravelmap.dagster.mois_chunked_load import resolve_mois_load_plan
from kortravelmap.dagster.provider_fetchers import (
    KrHeritageKindRecords,
    KrHeritageKindSource,
    KrHeritagePageMissing,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.dto import Address, Coordinate
from kortravelmap.providers.feature_operation_registry import (
    FEATURE_OPERATION_HANDLERS,
)
from kortravelmap.providers.krheritage import EXTENDED_HERITAGE_KINDS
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
    opn_authority_code: str | None = "3000000"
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


class _ReverseGeocoder:
    def without_cache(self) -> _ReverseGeocoder:
        return self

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


async def _feature_and_source_counts(engine: Any) -> tuple[int, int]:
    async with AsyncSession(engine) as session:
        row = (
            await session.execute(
                text(
                    "SELECT (SELECT count(*) FROM feature.features),"
                    " (SELECT count(*) FROM provider_sync.source_records)"
                )
            )
        ).one()
    return int(row[0]), int(row[1])


async def test_dagster_assets_validate_coordinates_and_load_to_postgis(
    map_client: AsyncKorTravelMapClient,
    migrated_engine: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        dagster_assets, "fetch_visitkorea_attraction_details", _no_tourapi_details
    )
    features_before, sources_before = await _feature_and_source_counts(migrated_engine)
    results = [
        await _run_asset(
            run_feature_event_visitkorea_festivals,
            map_client,
            visitkorea_festivals=[
                festival_item("DAGSTER-FESTIVAL-001", "서울 봄꽃 축제", overview="봄꽃 축제.")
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
            knps_cultural_resources=[
                _KnpsPoint(
                    source_id="DAGSTER-KNPS-POINT-001",
                    name="북한산 삼천사지",
                    longitude=Decimal("126.9876"),
                    latitude=Decimal("37.6584"),
                    raw={"MNG_NO": "DAGSTER-KNPS-POINT-001", "CTGRY_NM": "사찰"},
                )
            ],
        ),
    ]

    feature_results = [result for result in results if hasattr(result, "feature_ids")]

    assert len(feature_results) == len(results)
    assert all(result.load.features_inserted == 1 for result in feature_results)
    assert all(not result.address_validation.has_errors for result in feature_results)

    feature_ids = [
        feature_id for result in feature_results for feature_id in result.feature_ids
    ]
    assert len(feature_ids) == 5

    # 조회 키는 적재가 발급한 정본 키다 — asset이 돌려준 ``f_*``는 그 주소다.
    canonical_ids = await _canonical_ids(migrated_engine, feature_ids)
    for feature_id in feature_ids:
        row = await map_client.get_feature(canonical_ids[feature_id])
        assert row is not None
        assert row["coord_5179_srid"] == 5179
        assert row["legal_dong_code"] is not None
        assert row["sigungu_code"] is not None

    # 앞서 돈 파일이 commit해 둔 행이 있을 수 있어 전체 수가 아니라 늘어난 수를 잰다.
    features_after, sources_after = await _feature_and_source_counts(migrated_engine)
    assert features_after - features_before == 5
    assert sources_after - sources_before == 5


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


def _heritage(kind: str, name: str, number: int = 1) -> _HeritageItem:
    return _HeritageItem(
        key=_HeritageKey(ccba_kdcd=kind, ccba_asno=f"{number:06d}0000000", ccba_ctcd="37"),
        name_ko=name,
        category="시험 종목",
        longitude=Decimal("129.349"),
        latitude=Decimal("35.795"),
        location_text="경상북도 경주시 진현동",
    )


async def _heritage_rows(engine: Any) -> dict[str, tuple[Any, ...]]:
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            text(
                "SELECT se.source_entity_id, pd.dataset_key, f.feature_id, f.name, "
                "f.lifecycle_state, f.updated_at, se.withdrawn_at "
                "FROM provider_sync.source_entities AS se "
                "JOIN provider_sync.provider_datasets AS pd USING (provider_dataset_id) "
                "JOIN provider_sync.source_links AS sl USING (source_entity_key) "
                "JOIN feature.features AS f USING (feature_id) "
                "WHERE pd.provider = 'python-krheritage-api'"
            )
        )
        return {str(row[0]): tuple(row[1:]) for row in rows}


async def test_two_heritage_collections_leave_each_other_alone(
    map_client: AsyncKorTravelMapClient, migrated_engine: Any
) -> None:
    """한 종목의 실패가 다른 종목과 국보 쪽 수집을 깨지 않고, 다음 실행은 남은 종목만 받는다."""
    base_key = "13-0000010000000-37"
    await _run_asset(
        run_feature_place_krheritage_items,
        map_client,
        krheritage_items=[_heritage("13", "가상 사적")],
    )
    base = (await _heritage_rows(migrated_engine))[base_key]

    fetched: list[str] = []

    def sources(
        broken: str | None, error: type[Exception] = ValueError
    ) -> list[KrHeritageKindSource]:
        def source(kind: str) -> KrHeritageKindSource:
            async def fetch() -> KrHeritageKindRecords:
                fetched.append(kind)
                if kind == broken:
                    raise error("지어낸 오류")
                return KrHeritageKindRecords((_heritage(kind, f"가상 유산 {kind}"),), (), 0)

            return KrHeritageKindSource(kind, fetch)

        return [source(kind) for kind in EXTENDED_HERITAGE_KINDS]

    with pytest.raises(Failure, match="79"):
        await _run_asset(
            run_feature_place_krheritage_extended_heritages,
            map_client,
            krheritage_extended_kinds=sources("79", TimeoutError),
        )
    assert fetched == list(EXTENDED_HERITAGE_KINDS)
    rows = await _heritage_rows(migrated_engine)
    assert set(rows) == {base_key} | {
        f"{kind}-0000010000000-37" for kind in EXTENDED_HERITAGE_KINDS if kind != "79"
    }
    assert rows[base_key] == base

    fetched.clear()
    await _run_asset(
        run_feature_place_krheritage_extended_heritages,
        map_client,
        krheritage_extended_kinds=sources(None),
    )
    assert fetched == ["79"]
    extended = await _heritage_rows(migrated_engine)
    assert extended.pop(base_key) == base
    assert {row[0] for row in extended.values()} == {"krheritage_extended_heritages"}
    assert len(extended) == len(EXTENDED_HERITAGE_KINDS)

    # 국보 쪽 수집을 다시 돌려도 추가 종목의 장소는 그대로다.
    await _run_asset(
        run_feature_place_krheritage_items,
        map_client,
        krheritage_items=[_heritage("13", "가상 사적 새 이름")],
    )
    after = await _heritage_rows(migrated_engine)
    assert after.pop(base_key)[2] == "가상 사적 새 이름"
    assert after == extended


async def test_cancelled_heritages_are_retired_one_by_one(
    map_client: AsyncKorTravelMapClient, migrated_engine: Any
) -> None:
    """목록이 해제라고 밝힌 장소만 내린다. 한꺼번에 많으면 그 종목은 건드리지 않는다."""
    base_key = "13-0000010000000-37"
    await _run_asset(
        run_feature_place_krheritage_items,
        map_client,
        krheritage_items=[_heritage("13", "가상 사적")],
    )

    def sources(cancelled: set[int], missing: set[int] = frozenset()) -> list[Any]:  # type: ignore[assignment]
        def source(kind: str) -> KrHeritageKindSource:
            async def fetch() -> KrHeritageKindRecords:
                gone = cancelled if kind == "55" else set()
                return KrHeritageKindRecords(
                    tuple(
                        _heritage(kind, f"가상 유산 {kind}-{number}", number)
                        for number in range(1, 13)
                        if number not in gone | missing
                    ),
                    (),
                    0,
                    frozenset({base_key} | {f"{kind}-{n:06d}0000000-37" for n in gone}),
                )

            return KrHeritageKindSource(kind, fetch)

        return [source(kind) for kind in EXTENDED_HERITAGE_KINDS]

    async def load(found: list[Any]) -> dict[str, tuple[Any, ...]]:
        await _run_asset(
            run_feature_place_krheritage_extended_heritages,
            map_client,
            krheritage_extended_kinds=found,
        )
        return await _heritage_rows(migrated_engine)

    def retired(rows: dict[str, tuple[Any, ...]]) -> set[str]:
        return {key for key, row in rows.items() if row[3] != "active"}

    first = await load(sources(set()))
    assert len(first) == 1 + 12 * len(EXTENDED_HERITAGE_KINDS)
    assert retired(first) == set()

    # 3번은 해제되었고, 5번은 말없이 빠졌다.
    second = await load(sources({3}, {5}))
    assert retired(second) == {"55-0000030000000-37"}
    assert second[base_key] == first[base_key]

    # 저장된 열한 곳 가운데 네 곳이 한꺼번에 해제되면 멈춘다. 세 곳까지는 비율과 상관없이 내린다.
    with pytest.raises(Failure, match="55"):
        await load(sources({3, 7, 8, 9, 10}))
    assert retired(await _heritage_rows(migrated_engine)) == {"55-0000030000000-37"}


async def test_first_heritage_collection_changes_nothing_when_a_page_is_missing(
    map_client: AsyncKorTravelMapClient, migrated_engine: Any
) -> None:
    await _run_asset(
        run_feature_place_krheritage_items,
        map_client,
        krheritage_items=[_heritage("13", "가상 사적"), _heritage("13", "다른 사적", 2)],
    )
    before = await _heritage_rows(migrated_engine)
    assert len(before) == 2

    async def cut() -> AsyncIterator[_HeritageItem]:
        yield _heritage("13", "바뀐 이름")
        raise KrHeritagePageMissing("2쪽이 비었다")

    with pytest.raises(KrHeritagePageMissing):
        await _run_asset(run_feature_place_krheritage_items, map_client, krheritage_items=cut())
    assert await _heritage_rows(migrated_engine) == before
