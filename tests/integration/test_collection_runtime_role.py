"""수집 asset을 운영과 같은 적재 계정으로 끝까지 돌린다.

다른 적재 시험은 대부분 관리자 접속이라, 적재 역할에 닫힌 열을 읽어도 통과한다. 여기서는 asset이
읽고 쓰는 모든 SQL이 ``ktm_feature_service`` 로그인으로 나간다. 확인용 조회만 관리자로 한다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import MISSING, fields, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final

import pytest
from kortravelcommon.collection_load import LoadSample, save_samples
from kortravelcommon.schedule_settings import read_settings
from kortravelmap.dagster import assets
from kortravelmap.dagster.mois_chunked_load import resolve_mois_load_plan
from kortravelmap.dagster.source_replay import ReplayRecordStream
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.infra.db import make_async_engine, make_sync_engine
from kortravelmap.infra.models import collection_load_table_pair, dagster_schedule_settings
from kortravelmap.infra.provider_refresh_policy_repo import read_operation_refresh_states
from kortravelmap.mois_authority_changes import (
    LicenseRowKey,
    apply_authority_changes,
    find_authority_changes,
    record_distinct_places,
)
from kortravelmap.providers.krheritage import DATASET_KEY_HERITAGE, PROVIDER_NAME
from kortravelmap.providers.visitkorea import VISITKOREA_PROVIDER_NAME
from kortravelmap.providers.visitkorea_attractions import DATASET_KEY_VISITKOREA_ATTRACTIONS
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._db_cleanup import truncate_committed_test_rows
from tests.integration._tourapi_festival import TourApiFestival, festival_item
from tests.integration.test_coordinate_backfill_load import _heritage, _placed_and_unplaced
from tests.integration.test_dagster_feature_etl import (
    _TRUNCATE_SQL,
    _HeritageEvent,
    _KnpsPoint,
    _MoisRecord,
    _no_tourapi_details,
    _run_asset,
)
from tests.integration.test_durunubi_course_load import _record as _course
from tests.integration.test_parking_match_load import _Lot
from tests.integration.test_tourapi_gocamping_load import _site

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

_NORTH: Final = "기타 전국평남 강서군 수산면 운남리 252"
_ATTRACTION: Final[dict[str, Any]] = {
    "content_type_id": "12",
    "lcls_systm1": "NA",
    "lcls_systm2": "NA01",
    "lcls_systm3": "NA010100",
    "starts_on": None,
    "ends_on": None,
}


@pytest.fixture
async def role_engine(
    dagster_runtime_engine: AsyncEngine, migrated_engine: AsyncEngine
) -> AsyncIterator[AsyncEngine]:
    engine = make_async_engine(
        dagster_runtime_engine.url.render_as_string(hide_password=False), pool_size=2
    )
    try:
        async with engine.connect() as connection:
            user = await connection.scalar(text("SELECT session_user"))
        assert user == "ktm_feature_service"
        yield engine
    finally:
        await engine.dispose()
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, _TRUNCATE_SQL)


@pytest.fixture
def role_client(role_engine: AsyncEngine) -> AsyncKorTravelMapClient:
    return AsyncKorTravelMapClient(role_engine)


def _license_plan() -> Any:
    return resolve_mois_load_plan(
        KorTravelMapSettings.model_construct(
            mois_source_db_path=None,
            mois_geocode_concurrency=2,
            mois_load_run_budget_seconds=14_400,
        )
    )


async def _stored(engine: AsyncEngine) -> dict[str, tuple[str, bool, str | None]]:
    """이름 → (상태, 좌표가 있는지, 시군구 코드)."""
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            text(
                "SELECT name, lifecycle_state, coord IS NOT NULL, sigungu_code"
                " FROM feature.features"
            )
        )
        return {str(row[0]): (str(row[1]), bool(row[2]), row[3]) for row in rows}


async def test_heritage_load_withdraws_a_north_korea_point(
    role_client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine
) -> None:
    placed, _ = await _placed_and_unplaced(_NORTH)
    await role_client.load_authoritative_feature_snapshot(
        [placed],
        provider=PROVIDER_NAME,
        dataset_key=DATASET_KEY_HERITAGE,
        source_entity_type="heritage",
    )
    name = placed.feature.name
    assert (await _stored(migrated_engine))[name][1] is True

    north = _heritage(_NORTH)
    south = _heritage("강원특별자치도 평창군 대관령면 횡계리 661")
    south.key = SimpleNamespace(
        ccba_kdcd="13", ccba_asno="0009980000000", ccba_ctcd="32", natural_key="13-998-32"
    )
    south.name_ko, south.longitude, south.latitude = "역할시험 산성", "128.717", "37.677"
    for updated in (1, 0):  # 두 번째 적재는 아무것도 바꾸지 않는다
        result = await _run_asset(
            assets.run_feature_place_krheritage_items,
            role_client,
            krheritage_items=[north, south],
        )
        assert result.load.features_updated == updated
    after = await _stored(migrated_engine)
    # 걷은 행 하나 때문에 함께 온 다른 장소가 빠지지 않는다.
    assert after[name] == ("active", False, None)
    assert after["역할시험 산성"][:2] == ("active", True)


async def test_festival_and_heritage_event_loads(
    role_client: AsyncKorTravelMapClient,
    migrated_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(assets, "fetch_visitkorea_attraction_details", _no_tourapi_details)
    festival = festival_item("ROLE-1", "역할시험 축제", overview="축제")
    dropped = festival_item("ROLE-2", "역할시험 끝난 축제")
    await _run_asset(
        assets.run_feature_event_visitkorea_festivals,
        role_client,
        visitkorea_festivals=[festival, dropped],
    )
    result = await _run_asset(
        assets.run_feature_event_visitkorea_festivals,
        role_client,
        visitkorea_festivals=[replace(festival, overview="바뀐 소개", tel="02-000-0000")],
    )
    assert result.load.features_updated == 1
    event = _HeritageEvent(
        sn="ROLE-EVENT-1",
        title="역할시험 행사",
        place="경주 문화마당",
        address="경상북도 경주시 교동",
    )
    for tel in (None, "054-000-0000"):
        result = await _run_asset(
            assets.run_feature_event_krheritage_events,
            role_client,
            krheritage_events=[replace(event, tel_name=tel, raw={"telName": tel})],
        )
    assert result.load.features_updated == 1
    stored = await _stored(migrated_engine)
    assert stored["역할시험 축제"][0] == "active"
    assert stored["역할시험 끝난 축제"][0] == "retired"
    assert "역할시험 행사" in stored


async def test_attraction_load_retires_a_missing_place(
    role_client: AsyncKorTravelMapClient,
    migrated_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "fetch_visitkorea_attraction_details",
        "fetch_visitkorea_service_members",
        "fetch_visitkorea_detail_ops",
    ):
        monkeypatch.setattr(assets, name, _no_tourapi_details)
    rows = [festival_item(f"ROLE-A{i}", f"역할시험 관광지{i}", **_ATTRACTION) for i in range(3)]
    for listed in (rows, [replace(rows[0], tel="02-000-0000"), rows[1]]):
        await _run_asset(
            assets.run_feature_place_visitkorea_tourist_attractions,
            role_client,
            visitkorea_tourist_attractions=listed,
        )
    stored = await _stored(migrated_engine)
    assert [stored[f"역할시험 관광지{i}"][0] for i in range(3)] == ["active", "active", "retired"]


async def test_attraction_details_are_stored_and_replayed(
    role_client: AsyncKorTravelMapClient,
    migrated_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """받은 상세를 저장하고, 다음 적재와 저장된 원본의 재변환이 그대로 이어 쓴다."""
    asked: list[tuple[str, ...]] = []

    async def overview(_settings: object, ids: Any, **_kwargs: object) -> dict[str, Any]:
        asked.append(tuple(ids))
        return {content_id: ("역할시험 소개", "https://example.test/") for content_id in ids}

    async def members(_settings: object, _service: str) -> frozenset[str]:
        return frozenset({"ROLE-D1"})

    async def operations(_settings: object, plan: Any, **_kwargs: object) -> dict[str, Any]:
        asked.append(tuple(op for op, requests in plan.items() if requests))
        return {
            "intro": {"ROLE-D1": {"infocenter": "02-000-0000"}},
            "images": {"ROLE-D1": []},
            "accessibility": {"ROLE-D1": {"parking": "장애인 주차장 있음"}},
        }

    monkeypatch.setattr(assets, "fetch_visitkorea_attraction_details", overview)
    monkeypatch.setattr(assets, "fetch_visitkorea_service_members", members)
    monkeypatch.setattr(assets, "fetch_visitkorea_detail_ops", operations)
    row = festival_item("ROLE-D1", "역할시험 상세 관광지", **_ATTRACTION)
    replay = ReplayRecordStream(
        role_client,
        provider=VISITKOREA_PROVIDER_NAME,
        dataset_key=DATASET_KEY_VISITKOREA_ATTRACTIONS,
        from_raw=lambda raw: TourApiFestival(
            **{f.name: raw.get(f.name) for f in fields(TourApiFestival)}
        ),
    )
    async with AsyncSession(migrated_engine) as session:
        for source in ([row], [replace(row, tel="02-111-1111")], replay):
            await _run_asset(
                assets.run_feature_place_visitkorea_tourist_attractions,
                role_client,
                visitkorea_tourist_attractions=source,
            )
            raw = await session.scalar(
                text(
                    "SELECT r.raw_data::text FROM provider_sync.source_entity_heads h"
                    " JOIN provider_sync.source_entities e USING (source_entity_key)"
                    " JOIN provider_sync.source_records r"
                    "   ON r.source_record_key = h.current_source_record_key"
                    " WHERE e.source_entity_id = 'ROLE-D1'"
                )
            )
            assert raw is not None
            assert "역할시험 소개" in raw
            assert "장애인 주차장 있음" in raw
            await session.rollback()
    # 첫 적재만 원천에 물었다.
    assert asked == [("ROLE-D1",), ("intro", "images", "accessibility")]


@pytest.mark.parametrize("key", ["datagokr_river_museums", "datagokr_visiting_breweries"])
async def test_travel_content_load_updates_the_official_list(
    role_client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine, key: str
) -> None:
    columns = {
        "datagokr_river_museums": ("문화관명", "전화번호", "운영시간", "주요시설", "구간명"),
        "datagokr_visiting_breweries": (
            "상호명",
            "홈페이지",
            "주종",
            "양조장상시방문가능여부",
            "양조장예약방문가능여부",
            "양조장선정유효기간년도",
        ),
    }[key]

    def row(name: str, *values: str) -> SimpleNamespace:
        raw = dict.fromkeys(columns, "") | dict(zip(columns, (name, *values), strict=False))
        return SimpleNamespace(raw=raw | {"주소": "서울특별시 종로구 세종대로 1"})

    for index, rows in enumerate(
        ([row("역할시험 가"), row("역할시험 나")], [row("역할시험 가", "https://example.test/")])
    ):
        result = await _run_asset(
            getattr(assets, f"run_feature_place_{key}"), role_client, **{key: rows}
        )
        assert (result.load.features_inserted, result.load.features_updated) == (
            (2, 0) if index == 0 else (0, 1)
        )
    assert set(await _stored(migrated_engine)) == {"역할시험 가", "역할시험 나"}


async def test_national_park_cultural_resource_load(
    role_client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine
) -> None:
    point = _KnpsPoint(
        source_id="ROLE-K1",
        name="역할시험 절터",
        longitude=Decimal("126.9876"),
        latitude=Decimal("37.6584"),
        raw={"MNG_NO": "ROLE-K1", "CTGRY_NM": "사찰"},
    )
    moved = replace(
        point, latitude=Decimal("37.6590"), raw={**point.raw, "CTGRY_NM": "사찰", "X": "1"}
    )
    for updated, source in enumerate((point, moved)):
        result = await _run_asset(
            assets.run_feature_place_knps_points, role_client, knps_cultural_resources=[source]
        )
        assert result.load.features_updated == updated
    assert (await _stored(migrated_engine))["역할시험 절터"][:2] == ("active", True)


async def test_durunubi_and_gocamping_loads_retire_a_missing_row(
    role_client: AsyncKorTravelMapClient,
    migrated_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = (((127.02, 37.5), (127.01, 37.5), (127.0, 37.5)),)
    courses = [_course(f"ROLE-C{i}", "DNWW", line) for i in range(2)]
    sites = [_site(f"ROLE-S{i}", name=f"역할시험 캠핑장{i}") for i in range(2)]
    for fetcher, runner, first, second in (
        (
            "fetch_tourapi_durunubi_courses",
            assets.run_feature_route_tourapi_durunubi_courses,
            courses,
            [replace(courses[0], course={**courses[0].course, "crsLevel": "1"})],
        ),
        (
            "fetch_tourapi_gocamping_sites",
            assets.run_feature_place_tourapi_gocamping,
            sites,
            [{**sites[0], "tel": "033-000-0000"}],
        ),
    ):
        for updated, listed in enumerate((first, second)):

            async def fetch(
                _settings: object, *, rows: Any = listed, **_kwargs: object
            ) -> AsyncIterator[Any]:
                for item in rows:
                    yield item

            monkeypatch.setattr(assets, fetcher, fetch)
            result = await _run_asset(runner, role_client)
            assert result.load.features_updated == updated
    stored = {name: state for name, (state, _, _) in (await _stored(migrated_engine)).items()}
    assert stored == {
        "시험 코스 ROLE-C0": "active",
        "시험 코스 ROLE-C1": "retired",
        "역할시험 캠핑장0": "active",
        "역할시험 캠핑장1": "retired",
    }


async def test_parking_load_matches_stored_places(
    role_client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine
) -> None:
    lot = _Lot("1-1", "역할시험 주차장", "A", 37.57, 126.97)
    for lots in ([lot], [replace(lot, prkcmprt=20), _Lot("1-2", "역할시험 새 주차장", "A", 37.58)]):
        await _run_asset(
            assets.run_feature_place_standard_parking_lots, role_client, standard_parking_lots=lots
        )
    stored = await _stored(migrated_engine)
    assert set(stored) == {"역할시험 주차장", "역할시험 새 주차장"}


async def test_license_load_updates_and_closes_a_place(
    role_client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine
) -> None:
    kept = _MoisRecord("general_restaurants", mng_no="ROLE-M1", place_name="역할시험 식당")
    closing = replace(kept, mng_no="ROLE-M2", place_name="역할시험 닫는 식당")
    closed = replace(
        closing, is_open=False, status_code="03", status_name="폐업", telno="02-000-0000"
    )
    for records in ([kept, closing], [replace(kept, telno="02-111-1111"), closed]):
        await _run_asset(
            assets.run_feature_place_mois_licenses,
            role_client,
            mois_license_records=records,
            mois_load_plan=_license_plan(),
        )
    stored = await _stored(migrated_engine)
    assert stored["역할시험 식당"][0] == "active"
    assert stored["역할시험 닫는 식당"][0] != "active"


async def test_license_authority_change_moves_the_same_place(
    role_client: AsyncKorTravelMapClient, role_engine: AsyncEngine, migrated_engine: AsyncEngine
) -> None:
    async def load(*records: _MoisRecord) -> Any:
        return await _run_asset(
            assets.run_feature_place_mois_licenses,
            role_client,
            mois_license_records=list(records),
            mois_load_plan=_license_plan(),
        )

    course = _MoisRecord(
        "golf_courses",
        mng_no="ROLE-G1",
        place_name="역할시험 골프장",
        license_date=date(2001, 2, 3),
    )
    other = replace(course, mng_no="ROLE-G2", place_name="역할시험 다른 골프장")
    await load(course, other)
    moved = replace(course, opn_authority_code="3990000")
    renamed = replace(other, opn_authority_code="3990000")
    async with AsyncSession(role_engine) as session, session.begin():
        found = await find_authority_changes(
            session, [LicenseRowKey.from_record(row) for row in (moved, renamed)]
        )
        pairs = {pair.old_entity_id.rsplit("::", 1)[1]: pair for pair in found.changes}
        assert set(pairs) == {"ROLE-G1", "ROLE-G2"}
        assert await record_distinct_places(session, [pairs["ROLE-G2"]]) == 1
        assert await apply_authority_changes(session, [pairs["ROLE-G1"]]) == 1
    result = await load(moved)
    assert result.load.features_inserted == 0
    assert set(await _stored(migrated_engine)) == {course.place_name, other.place_name}


def test_schedule_reads_and_run_load_records(dagster_runtime_engine: AsyncEngine) -> None:
    """일정과 부하 기록이 쓰는 동기 접속도 같은 계정이다."""
    now = datetime.now(UTC)
    given: dict[str, Any] = {"run_id": "role-run", "job_name": "role-job", "started_at": now}
    given["finished"] = False
    sample = LoadSample(
        **{f.name: given.get(f.name, 0) for f in fields(LoadSample) if f.default is MISSING}
    )
    engine = make_sync_engine(dagster_runtime_engine.url.render_as_string(hide_password=False))
    with engine.connect() as connection:
        read_settings(connection, dagster_schedule_settings)
        assert read_operation_refresh_states(connection)
        for _ in range(2):  # 새로 넣기와 고치기
            save_samples(connection, collection_load_table_pair, [sample])
        connection.rollback()
