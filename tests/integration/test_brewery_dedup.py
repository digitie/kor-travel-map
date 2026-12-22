"""찾아가는 양조장 첫 수집 → 중복 검토 목록 → 합치기 → 다음 수집."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from kortravelmap.dagster.maintenance import (
    DEFAULT_DEDUP_SCOPE_PAIRS,
    _pair_rule,
    _scope_from_config,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.dto import Address, Coordinate, FeatureBundle
from kortravelmap.geocoding import AddressGeocoder
from kortravelmap.providers.standard_data import _standard_place_to_bundle
from kortravelmap.providers.travel_content import place_bundles
from tests.integration._db_cleanup import truncate_committed_test_rows

pytestmark = pytest.mark.integration

_DATASET = "datagokr_visiting_breweries"
_NOW = datetime(2026, 12, 22, tzinfo=UTC)
#: 지오코더가 찾는 주소. 도로명·지번을 구분하지 않거나 옛 시도 이름으로 물으면 없다.
_PLACES = {
    ("road", "전남광주통합특별시 해남군 화산면 해창길 1"): ("126.53787", "34.51757"),
    ("parcel", "경기도 파주시 적성면 객현리 67-1"): ("126.95792", "37.96008"),
    ("road", "충청북도 영동군 심천면 약목2길 23"): ("127.70000", "36.20000"),
    ("road", "경기도 평택시 포승읍 충열길 37"): ("126.86000", "37.00000"),
    ("road", "경상북도 상주시 은척면 봉중2길 16-4"): ("128.05000", "36.50000"),
}


async def _no_answer(_address: Address) -> Coordinate | None:
    return None


async def _locate(address: Address) -> Coordinate | None:
    for kind, query in (("road", address.road), ("parcel", address.legal)):
        found = _PLACES.get((kind, query or ""))
        if found:
            return Coordinate(lon=Decimal(found[0]), lat=Decimal(found[1]))
    return None


async def _breweries(
    fetched_at: datetime, *, beverage: str = "탁주", geocoder: AddressGeocoder = _locate
) -> list[FeatureBundle]:
    rows = [
        SimpleNamespace(
            raw={
                "상호명": name,
                "주소": address,
                "홈페이지": "",
                "주종": beverage,
                "양조장상시방문가능여부": "Y",
                "양조장예약방문가능여부": "N",
                "양조장선정유효기간년도": "2026",
            }
        )
        for name, address in (
            ("해창주조장", "전남 해남군 화산면 해창길 1"),
            ("산머루농원", "경기 파주시 적성면 객현리 67-1"),
            ("시나브로 와이너리(불휘농장)", "충청북도 영동군 심천면 약목2길 23"),
            ("밝은세상영농조합", "경기도 평택시 포승읍 충열길 37"),
            ("은척양조장", "경북 상주시 은척면 봉중2길 16-4"),
        )
    ]
    return await place_bundles(_DATASET, rows, fetched_at=fetched_at, address_geocoder=geocoder)


async def _existing(provider: str, dataset: str, name: str, lon: str, lat: str) -> FeatureBundle:
    village = dataset == "datagokr_rural_experience_villages"
    return await _standard_place_to_bundle(
        provider_name=provider,
        name=name,
        natural_key=name,
        dataset_key=dataset,
        entity_type="place",
        category="01080600" if village else "01000000",
        place_kind="tourist_attraction",
        road_text=None,
        legal_text=None,
        latitude=float(lat),
        longitude=float(lon),
        phone_raw=None,
        facility_info={},
        raw_data={"name": name},
        default_icon="attraction",
        marker_color="P-02",
        fetched_at=_NOW - timedelta(days=1),
        reverse_geocoder=None,
        address_resolver=None,
    )


@pytest.fixture
async def map_client(migrated_engine: AsyncEngine) -> AsyncIterator[AsyncKorTravelMapClient]:
    try:
        yield AsyncKorTravelMapClient(migrated_engine)
    finally:
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(
                session,
                "TRUNCATE feature.features, provider_sync.source_entities, "
                "provider_sync.source_records, provider_sync.source_links, "
                "ops.dedup_review_queue RESTART IDENTITY CASCADE",
            )


async def _collect(client: AsyncKorTravelMapClient, bundles: list[FeatureBundle]) -> None:
    async def batches() -> AsyncIterator[list[FeatureBundle]]:
        yield bundles

    await client.load_feature_bundle_batches(
        batches(), curation_dataset=("python-datagokr-api", _DATASET)
    )


async def _daily_dedup(client: AsyncKorTravelMapClient) -> None:
    """매일 도는 작업의 기본 비교 대상 중 양조장이 든 것을 그대로 돌린다."""
    pairs = [
        pair
        for pair in DEFAULT_DEDUP_SCOPE_PAIRS
        if _DATASET in {pair[side].get("dataset_key") for side in ("left", "right")}  # type: ignore[attr-defined]
    ]
    for pair in pairs:
        _match, options = _pair_rule(pair)
        await client.refresh_dedup_candidates_for_scope_pair(
            _scope_from_config(pair["left"], default_limit=5000),
            _scope_from_config(pair["right"], default_limit=5000),
            **options,
        )


async def _names(engine: AsyncEngine) -> dict[str, str]:
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            text("SELECT feature_id::text AS feature_id, name FROM feature.features")
        )
        return {row.feature_id: row.name for row in rows}


async def _items(engine: AsyncEngine) -> dict[str, dict[str, Any]]:
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            text(
                """
                SELECT i.place_name, i.address_hint, i.status, i.source_present,
                       f.name AS feature_name, f.lifecycle_state, f.coord IS NOT NULL AS located
                  FROM feature.curation_items AS i
                  JOIN feature.curation_collections AS c USING (collection_id)
                  JOIN feature.features AS f ON f.feature_id = i.feature_id
                 WHERE c.collection_key = 'visiting-breweries' AND i.archived_at IS NULL
                """
            )
        )
        return {str(row["place_name"]): dict(row) for row in rows.mappings()}


async def test_first_collection_reaches_the_review_queue_and_merges_into_existing_places(
    migrated_engine: AsyncEngine, map_client: AsyncKorTravelMapClient
) -> None:
    tourapi = ("python-visitkorea-api", "visitkorea_tourist_attractions")
    existing = [
        await _existing(*tourapi, "해창주조장", "126.53800", "34.51770"),
        await _existing(*tourapi, "산머루농원", "126.95800", "37.96020"),
        # 이름이 다르고 39 m쯤 떨어진 같은 곳 — 점수로는 모자라고 근접 규칙이 올린다.
        await _existing(*tourapi, "불휘농장", "127.70040", "36.20015"),
        # 반경 밖의 같은 이름.
        await _existing(*tourapi, "은척양조장", "128.10000", "36.50000"),
        await _existing(
            "data.go.kr-standard",
            "datagokr_rural_experience_villages",
            "밝은세상마을",
            "126.86008",
            "37.00004",
        ),
    ]
    await map_client.load_feature_bundles(existing)
    existing_ids = set(await _names(migrated_engine))
    await _collect(map_client, await _breweries(_NOW))

    first = await _items(migrated_engine)
    assert len(first) == 5
    assert all(item["located"] for item in first.values()), first
    assert first["산머루농원"]["address_hint"] == "경기도 파주시 적성면 객현리 67-1"

    await _daily_dedup(map_client)
    reviews = await map_client.pending_dedup_reviews()
    names = await _names(migrated_engine)
    assert {
        frozenset((names[str(row["feature_id_a"])], names[str(row["feature_id_b"])]))
        for row in reviews
    } == {
        frozenset({"해창주조장"}),
        frozenset({"산머루농원"}),
        frozenset({"시나브로 와이너리(불휘농장)", "불휘농장"}),
        frozenset({"밝은세상영농조합", "밝은세상마을"}),
    }

    # 합치면 먼저 있던 장소가 남고 명단 항목은 그 장소를 가리킨다.
    for row in reviews:
        outcome = await map_client.merge_dedup_review(str(row["review_id"]), merged_by="test")
        assert outcome.master_feature_id in existing_ids

    merged = await _items(migrated_engine)
    assert {name: item["feature_name"] for name, item in merged.items()} == {
        "해창주조장": "해창주조장",
        "산머루농원": "산머루농원",
        "시나브로 와이너리(불휘농장)": "불휘농장",
        "밝은세상영농조합": "밝은세상마을",
        "은척양조장": "은척양조장",
    }

    # 원천이 바뀐 다음 수집도 합친 장소를 되살리거나 새로 만들지 않는다.
    await _collect(map_client, await _breweries(_NOW + timedelta(days=31), beverage="약주"))
    again = await _items(migrated_engine)
    assert again == merged
    assert all(
        item["lifecycle_state"] == "active" and item["source_present"] for item in again.values()
    )
    await _daily_dedup(map_client)
    assert await map_client.pending_dedup_reviews() == []


async def _located(engine: AsyncEngine) -> set[bool]:
    return {bool(item["located"]) for item in (await _items(engine)).values()}


async def _reviewed(client: AsyncKorTravelMapClient) -> int:
    await _daily_dedup(client)
    return len(await client.pending_dedup_reviews())


async def test_unlocated_brewery_is_filled_and_reviewed_when_the_same_source_is_located_later(
    migrated_engine: AsyncEngine, map_client: AsyncKorTravelMapClient
) -> None:
    await map_client.load_feature_bundles(
        [
            await _existing(
                "python-visitkorea-api",
                "visitkorea_tourist_attractions",
                "해창주조장",
                "126.53800",
                "34.51770",
            )
        ]
    )
    await _collect(map_client, await _breweries(_NOW, geocoder=_no_answer))
    assert await _located(migrated_engine) == {False}
    assert await _reviewed(map_client) == 0

    # 원본이 그대로인 다음 수집에서 지오코더가 답하면 채워진다.
    await _collect(map_client, await _breweries(_NOW + timedelta(days=31)))
    assert await _located(migrated_engine) == {True}
    assert await _reviewed(map_client) == 1


async def test_brewery_coordinate_lost_with_a_changed_source_comes_back(
    migrated_engine: AsyncEngine, map_client: AsyncKorTravelMapClient
) -> None:
    await _collect(map_client, await _breweries(_NOW))
    assert await _located(migrated_engine) == {True}

    await _collect(
        map_client,
        await _breweries(_NOW + timedelta(days=31), beverage="약주", geocoder=_no_answer),
    )
    assert await _located(migrated_engine) == {False}

    await _collect(map_client, await _breweries(_NOW + timedelta(days=62), beverage="약주"))
    assert await _located(migrated_engine) == {True}
