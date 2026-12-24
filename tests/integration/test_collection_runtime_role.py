"""수집 asset을 운영과 같은 적재 계정으로 끝까지 돌린다.

다른 적재 시험은 대부분 관리자 접속이라, 적재 역할에 닫힌 열을 읽어도 통과한다. 여기서는 asset이
읽고 쓰는 모든 SQL이 ``ktm_feature_service`` 로그인으로 나간다. 확인용 조회만 관리자로 한다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import MISSING, fields, replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final

import pytest
from kortravelcommon.collection_load import LoadSample, save_samples
from kortravelcommon.schedule_settings import read_settings
from kortravelmap.dagster import assets
from kortravelmap.dagster.mois_chunked_load import resolve_mois_load_plan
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
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._db_cleanup import truncate_committed_test_rows
from tests.integration._tourapi_festival import festival_item
from tests.integration.test_coordinate_backfill_load import _heritage, _placed_and_unplaced
from tests.integration.test_dagster_feature_etl import (
    _TRUNCATE_SQL,
    _HeritageEvent,
    _MoisRecord,
    _no_tourapi_details,
    _run_asset,
)
from tests.integration.test_parking_match_load import _Lot

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

_NORTH: Final = "기타 전국평남 강서군 수산면 운남리 252"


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
    kinds: dict[str, Any] = {
        "content_type_id": "12",
        "lcls_systm1": "NA",
        "lcls_systm2": "NA01",
        "lcls_systm3": "NA010100",
        "starts_on": None,
        "ends_on": None,
    }
    rows = [festival_item(f"ROLE-A{i}", f"역할시험 관광지{i}", **kinds) for i in range(3)]
    for listed in (rows, [replace(rows[0], tel="02-000-0000"), rows[1]]):
        await _run_asset(
            assets.run_feature_place_visitkorea_tourist_attractions,
            role_client,
            visitkorea_tourist_attractions=listed,
        )
    stored = await _stored(migrated_engine)
    assert [stored[f"역할시험 관광지{i}"][0] for i in range(3)] == ["active", "active", "retired"]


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
