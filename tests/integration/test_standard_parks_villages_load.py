"""도시공원·체험마을 표준데이터 적재 — 실제 DB(ADR-132 리뷰 반영).

asset과 같은 순서로 돈다: 변환(행 선택) → 은퇴 가드(:func:`guard_snapshot_retirement`, DB의 직전
활성 원본을 읽는다) → ``load_authoritative_feature_snapshot(retire_absent_from_snapshot=True)``.

- 체험마을 은퇴 가드: 한 제공기관이 통째로 빠지거나 부재가 10%를 넘으면 **아무것도 쓰지 않고**
  멈춘다. 그 안이면 빠진 마을만 은퇴한다.
- 도시공원: 어린이·소·묘지공원과 시험 행은 싣지 않는다. 부재·제외 공원구분으로 바뀐 공원은 은퇴한다.
- 자연키 안정성: 시군구명이 여러 시도에 있는 마을의 키는 다른 행이 생겨도 바뀌지 않는다.
- 대표자명(``RPRSNTV_NM``)은 DB 어디에도 없다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Final

import pytest
from dagster import Failure
from kortravelmap.dagster.provider_fetchers import without_representative_name
from kortravelmap.dagster.standard_snapshot_guards import guard_snapshot_retirement
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.dto import Address, Coordinate
from kortravelmap.infra.db import make_async_engine
from kortravelmap.providers.standard_data import (
    CITY_PARK_ENTITY_TYPE,
    DATASET_KEY_CITY_PARKS,
    DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
    RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
    STANDARD_DATA_PROVIDER_NAME,
    city_parks_to_bundles,
    rural_experience_villages_to_bundles,
    select_city_park_rows,
    select_rural_experience_village_rows,
)
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._db_cleanup import truncate_committed_test_rows

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kortravelmap.dto import FeatureBundle

pytestmark = pytest.mark.integration

_FETCHED: Final = datetime(2026, 11, 30, tzinfo=UTC)
_SERVER_SETTINGS: Final = {"statement_timeout": "600000", "lock_timeout": "30000"}
_TRUNCATE_SQL: Final = (
    "TRUNCATE feature.features, "
    "provider_sync.source_entities, provider_sync.source_entity_heads, "
    "provider_sync.source_records, "
    "provider_sync.source_links RESTART IDENTITY CASCADE"
)
_FARM: Final = "B552149"
"""한국농어촌공사."""
_FISHING: Final = "B553968"
"""한국어촌어항공단."""


async def _reverse(coord: Coordinate) -> Address | None:
    """좌표와 무관한 결정적 답(경북 문경시 동로면)."""
    del coord
    return Address(
        legal="경상북도 문경시 동로면 노은리",
        bjd_code="4728033022",
        sigungu_code="47280",
        sido_code="47",
        sido_name="경상북도",
        sigungu_name="문경시",
    )


@dataclass(frozen=True)
class _Village:
    exprn_vilage_nm: str | None
    ctprvn_nm: str | None = "경상북도"
    signgu_nm: str | None = "문경시"
    exprn_se: str | None = "만들기체험"
    exprn_cn: str | None = "도예수강"
    hold_fclty: str | None = None
    exprn_ar: float | None = None
    exprn_pic_url: str | None = None
    rdnmadr: str | None = "경상북도 문경시 동로면 노은1길 26"
    lnmadr: str | None = None
    phone_number: str | None = None
    appn_date: date | None = None
    homepage_url: str | None = None
    institution_nm: str | None = None
    latitude: float | None = 36.7698
    longitude: float | None = 128.3167
    reference_date: date | None = None
    instt_code: str | None = _FARM
    instt_nm: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    rprsntv_nm: str | None = None


@dataclass(frozen=True)
class _Park:
    park_nm: str | None
    manage_no: str | None = None
    park_se: str | None = "근린공원"
    rdnmadr: str | None = None
    lnmadr: str | None = "경상북도 문경시 점촌동 1"
    latitude: float | None = 36.59
    longitude: float | None = 128.19
    park_ar: float | None = 1000.0
    mvm_fclty: str | None = None
    amsmt_fclty: str | None = None
    cnvnnc_fclty: str | None = None
    cltr_fclty: str | None = None
    etc_fclty: str | None = None
    appn_ntfc_date: date | None = None
    institution_nm: str | None = None
    phone_number: str | None = None
    reference_date: date | None = None
    instt_code: str | None = "5050000"
    instt_nm: str | None = "경상북도 문경시"
    raw: dict[str, Any] = field(default_factory=dict)


def _villages(institution: str, count: int) -> list[_Village]:
    return [
        _Village(
            exprn_vilage_nm=f"마을{institution[-3:]}-{index}",
            instt_code=institution,
            latitude=36.70 + index / 1000,
        )
        for index in range(count)
    ]


def _parks(count: int) -> list[_Park]:
    return [
        _Park(
            park_nm=f"공원{index}",
            manage_no=f"47280-{index:05d}",
            lnmadr=f"경상북도 문경시 점촌동 {index + 1}",
            latitude=36.59 + index / 1000,
        )
        for index in range(count)
    ]


@pytest.fixture
async def client(
    dagster_runtime_engine: AsyncEngine, migrated_engine: AsyncEngine
) -> AsyncIterator[AsyncKorTravelMapClient]:
    dsn = dagster_runtime_engine.url.render_as_string(hide_password=False)
    engine = make_async_engine(dsn, pool_size=1, max_overflow=0, server_settings=_SERVER_SETTINGS)
    try:
        yield AsyncKorTravelMapClient(
            engine, settings=KorTravelMapSettings(feature_load_curation_lock_wait_seconds=120)
        )
    finally:
        await engine.dispose()
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, _TRUNCATE_SQL)


async def _load(
    client: AsyncKorTravelMapClient,
    bundles: Sequence[FeatureBundle],
    *,
    dataset_key: str,
    entity_type: str,
    max_absent_ratio: float = 0.10,
) -> int:
    """asset 순서 그대로 — 가드 → 한 transaction 적재·부재 은퇴. 반환은 은퇴 수."""
    await guard_snapshot_retirement(
        client,
        provider=STANDARD_DATA_PROVIDER_NAME,
        dataset_key=dataset_key,
        bundles=bundles,
        max_absent_ratio=max_absent_ratio,
        label=dataset_key,
        env_name="KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO",
    )
    _result, retired = await client.load_authoritative_feature_snapshot(
        list(bundles),
        provider=STANDARD_DATA_PROVIDER_NAME,
        dataset_key=dataset_key,
        source_entity_type=entity_type,
        retire_absent_from_snapshot=True,
    )
    return retired


async def _village_bundles(rows: Sequence[_Village]) -> list[FeatureBundle]:
    return await rural_experience_villages_to_bundles(
        rows, fetched_at=_FETCHED, reverse_geocoder=_reverse
    )


async def _park_bundles(rows: Sequence[_Park]) -> list[FeatureBundle]:
    return await city_parks_to_bundles(rows, fetched_at=_FETCHED, reverse_geocoder=_reverse)


_STATE_SQL: Final = """
SELECT se.source_entity_id, f.lifecycle_state
  FROM provider_sync.source_entities AS se
  JOIN provider_sync.provider_datasets AS d ON d.provider_dataset_id = se.provider_dataset_id
  JOIN provider_sync.source_links AS sl
    ON sl.source_entity_key = se.source_entity_key AND sl.source_role = 'primary'
  JOIN feature.features AS f ON f.feature_id = sl.feature_id
 WHERE d.provider = :provider AND d.dataset_key = :dataset_key
"""


async def _states(engine: AsyncEngine, dataset_key: str) -> dict[str, str]:
    async with AsyncSession(engine) as session:
        rows = (
            await session.execute(
                text(_STATE_SQL),
                {"provider": STANDARD_DATA_PROVIDER_NAME, "dataset_key": dataset_key},
            )
        ).all()
    return {str(row[0]): str(row[1]) for row in rows}


def _active(states: dict[str, str]) -> set[str]:
    return {key for key, state in states.items() if state == "active"}


async def test_village_retirement_guard_refuses_institution_vanish_then_retires_small_absence(
    client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine
) -> None:
    farm = _villages(_FARM, 12)
    fishing = _villages(_FISHING, 6)
    first = await _village_bundles(farm + fishing)
    assert await _load(
        client, first, dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
        entity_type=RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
    ) == 0
    before = await _states(migrated_engine, DATASET_KEY_RURAL_EXPERIENCE_VILLAGES)
    assert len(_active(before)) == 18

    # 한국어촌어항공단 파일이 병합에서 빠졌다 — 6/18(33%)이고 기관이 통째로 없다.
    with pytest.raises(Failure) as raised:
        await _load(
            client, await _village_bundles(farm),
            dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
            entity_type=RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
        )
    assert _FISHING in str(raised.value.description)
    assert raised.value.allow_retries is False
    assert await _states(migrated_engine, DATASET_KEY_RURAL_EXPERIENCE_VILLAGES) == before

    # 부재 비율만 넘는 경우(기관은 남음) — 2/18(11%).
    with pytest.raises(Failure, match="11.1%"):
        await _load(
            client, await _village_bundles(farm[2:] + fishing),
            dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
            entity_type=RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
        )
    assert await _states(migrated_engine, DATASET_KEY_RURAL_EXPERIENCE_VILLAGES) == before

    # 지정 해제 1곳(1/18, 5.6%) — 상한 안이라 그 마을만 은퇴한다.
    retired = await _load(
        client, await _village_bundles(farm[1:] + fishing),
        dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
        entity_type=RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
    )
    after = await _states(migrated_engine, DATASET_KEY_RURAL_EXPERIENCE_VILLAGES)
    assert retired == 1
    assert set(before) - _active(after) == {first[0].source_record.source_entity_id}


async def test_park_filter_test_rows_and_retirement(
    client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine
) -> None:
    parks = _parks(20)
    excluded = [
        _Park(park_nm="한강로어린이공원", manage_no="47280-90001", park_se="어린이공원"),
        _Park(park_nm="솔밭소공원", manage_no="47280-90002", park_se="소 공원"),
        _Park(park_nm="시립묘지공원", manage_no="47280-90003", park_se="묘지공원"),
        _Park(park_nm="테스트공원", manage_no="47280-90004"),
    ]
    selection = select_city_park_rows(parks + excluded)
    assert selection.excluded_kinds == {"어린이공원": 1, "소공원": 1, "묘지공원": 1}
    assert selection.test_rows == 1
    assert await _load(
        client, await _park_bundles(parks + excluded),
        dataset_key=DATASET_KEY_CITY_PARKS, entity_type=CITY_PARK_ENTITY_TYPE,
    ) == 0
    loaded = await _states(migrated_engine, DATASET_KEY_CITY_PARKS)
    assert _active(loaded) == {f"47280-{index:05d}::공원{index}" for index in range(20)}

    # 다음 snapshot: 한 곳은 폐지(부재), 한 곳은 어린이공원으로 재분류 — 2/20(10%)이라 상한 안.
    reclassified = replace(parks[5], park_se="어린이공원")
    retired = await _load(
        client, await _park_bundles([*parks[1:5], reclassified, *parks[6:]]),
        dataset_key=DATASET_KEY_CITY_PARKS, entity_type=CITY_PARK_ENTITY_TYPE,
    )
    after = await _states(migrated_engine, DATASET_KEY_CITY_PARKS)
    assert retired == 2
    assert set(loaded) - _active(after) == {"47280-00000::공원0", "47280-00005::공원5"}


async def test_village_key_is_stable_when_a_same_named_village_appears(
    client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine
) -> None:
    """고성군(강원·경남)처럼 두 시도에 있는 시군구명은 늘 시도 계열을 붙인다 — 경남에 같은 이름
    마을이 생겨도 강원 마을의 키(→ Feature)는 그대로이고 은퇴·재생성되지 않는다."""
    gangwon = _Village(
        exprn_vilage_nm="학동마을", ctprvn_nm="강원특별자치도", signgu_nm="고성군",
        rdnmadr="강원특별자치도 고성군 토성면 학동길 1", latitude=38.25, longitude=128.55,
    )
    others = _villages(_FARM, 10)
    sejong = _Village(
        exprn_vilage_nm="아람달마을", ctprvn_nm="세종특별자치시", signgu_nm="없음",
        rdnmadr="세종특별자치시 전동면 운주산로 606", latitude=36.65, longitude=127.25,
    )
    first = await _village_bundles([gangwon, sejong, *others])
    await _load(
        client, first, dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
        entity_type=RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
    )
    gyeongnam = replace(
        gangwon, ctprvn_nm="경상남도", rdnmadr="경상남도 고성군 하일면 학동길 1",
        latitude=34.95, longitude=128.20,
    )
    retired = await _load(
        client, await _village_bundles([gangwon, gyeongnam, sejong, *others]),
        dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
        entity_type=RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
    )
    states = await _states(migrated_engine, DATASET_KEY_RURAL_EXPERIENCE_VILLAGES)
    assert retired == 0
    assert states["학동마을::고성군::강원"] == "active"
    assert states["학동마을::고성군::경남"] == "active"
    assert states["아람달마을::세종"] == "active"
    assert first[0].source_record.source_entity_id == "학동마을::고성군::강원"


async def test_test_row_and_representative_name_never_reach_the_db(
    client: AsyncKorTravelMapClient, migrated_engine: AsyncEngine
) -> None:
    person = "홍길동"
    named = [
        replace(
            row,
            rprsntv_nm=person,
            raw={"EXPRN_VILAGE_NM": row.exprn_vilage_nm, "RPRSNTV_NM": person},
        )
        for row in _villages(_FARM, 3)
    ]
    test_row = _Village(
        exprn_vilage_nm="미디어코어시스템즈", ctprvn_nm="서울특별시", signgu_nm="종로구",
        exprn_cn="체험프로그램+테스트", rdnmadr="경기도 화성시 동탄구 동탄대로23길 93 (영천동)",
        latitude=37.2126, longitude=127.0972, rprsntv_nm=person,
        raw={"RPRSNTV_NM": person},
    )
    # fetcher 경계에서 지우고(asset 경로), 변환은 raw에 그 키를 두지 않는다.
    rows = [without_representative_name(row) for row in [*named, test_row]]
    assert select_rural_experience_village_rows(rows).test_rows == 1
    await _load(
        client, await _village_bundles(rows),
        dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
        entity_type=RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
    )
    # 지우지 않은 행을 바로 변환해도 같다(변환이 그 필드를 읽지 않는다).
    await _load(
        client, await _village_bundles(named),
        dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
        entity_type=RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE,
    )
    async with AsyncSession(migrated_engine) as session:
        leaked = (
            await session.execute(
                text(
                    """
                    SELECT
                      (SELECT count(*) FROM provider_sync.source_records
                        WHERE raw_data::text ILIKE '%rprsntv%' OR raw_data::text LIKE :person)
                    + (SELECT count(*) FROM feature.features
                        WHERE name LIKE :person OR address::text LIKE :person)
                    + (SELECT count(*) FROM feature.feature_places
                        WHERE facility_info::text LIKE :person)
                    """
                ),
                {"person": f"%{person}%"},
            )
        ).scalar_one()
        test_rows = (
            await session.execute(
                text(
                    "SELECT count(*) FROM provider_sync.source_entities "
                    "WHERE source_entity_id LIKE '미디어코어시스템즈%'"
                )
            )
        ).scalar_one()
    assert leaked == 0
    assert test_rows == 0
    assert set(await _states(migrated_engine, DATASET_KEY_RURAL_EXPERIENCE_VILLAGES)) == {
        f"마을149-{index}::문경시" for index in range(3)
    }
