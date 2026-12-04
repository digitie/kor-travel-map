"""주유소 place — 가격만 바뀐 재적재는 Feature·source record를 쓰지 않고 역지오코딩하지 않는다.

prod(2026-12-05)에서 주유소 place 적재는 매번 약 11.8k행 전부를 다시 쓰고 역지오코딩했다. transport
export의 원천 행(``raw``)에 유종별 가격·가격 시각이 들어 있어 payload hash가 매번 달랐기 때문이다.
``providers.opinet.OPINET_STATION_VOLATILE_RAW_KEYS``를 payload에서 빼면 같은 카탈로그는 같은
payload이고, 이미 있는 두 장치(unchanged 경로, ADR-116 geo 재사용)가 돈다. 이 파일은 그 효과를
실제 적재 경로(Dagster와 같은 연결 1개 엔진)에서 본다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from kortravelmap.dagster.geo_reuse import transform_reusing_stored_geo
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.dto import Address, Coordinate
from kortravelmap.dto.geo_dataset import DatasetRef, GeoApplied, GeoLoadContext
from kortravelmap.geocoding import GeoCallStats, ReverseGeocoder
from kortravelmap.infra.db import make_async_engine
from kortravelmap.providers import kor_travel_transport as transport
from kortravelmap.providers.opinet import stations_to_bundles
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._db_cleanup import truncate_committed_test_rows

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kortravelmap.dto import FeatureBundle

pytestmark = pytest.mark.integration

_FETCHED = datetime(2026, 12, 5, tzinfo=UTC)
_TOKEN = "dd1-" + "3" * 32
_REF = DatasetRef(version_token="dv1-" + "b" * 32, data_token=_TOKEN)
_GEO = GeoLoadContext(
    geo_applied=GeoApplied(reverse=True, geocode=False),
    current_dataset=_REF,
    observed_data_tokens=frozenset({_TOKEN}),
)
_DAGSTER_SERVER_SETTINGS = {"statement_timeout": "600000", "lock_timeout": "30000"}
_TRUNCATE_SQL = (
    "TRUNCATE feature.features, "
    "provider_sync.source_entities, provider_sync.source_entity_heads, "
    "provider_sync.source_records, "
    "provider_sync.source_links RESTART IDENTITY CASCADE"
)


class _Reverse:
    """좌표의 함수인 결정적 답. 부른 좌표를 센다."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, coord: Coordinate) -> Address | None:
        self.calls.append((str(coord.lon), str(coord.lat)))
        return Address(
            legal="서울특별시 강남구 역삼동",
            admin="역삼1동",
            bjd_code="1168010100",
            admin_dong_code="1168064000",
            sigungu_code="11680",
            sido_code="11",
            road_name_code="116803122010",
            zipcode="06236",
            sido_name="서울특별시",
            sigungu_name="강남구",
        )


def _station(index: int, *, gasoline: str, at: str, name: str | None = None) -> Any:
    uni_id = f"PAYLOAD-STABLE-{index}"
    station_name = name or f"안정주유소 {index}"
    return transport.parse_fuel_station(
        {
            "natural_key": uni_id,
            "source": "opinet",
            "name": station_name,
            "brand_code": "SKE",
            "brand_name": "SK에너지",
            "phone": "02-1234-5678",
            "address": f"서울특별시 강남구 테헤란로 {100 + index}",
            "longitude": 127.03 + index / 1000,
            "latitude": 37.49,
            "is_self": True,
            "is_24h": False,
            "has_carwash": True,
            "has_maintenance": False,
            "has_cvs": False,
            "first_seen_at": "2026-10-01T00:00:00Z",
            "last_seen_at": f"2026-12-{at[-2:]}T00:00:00Z",
            "prices": [
                {
                    "product_code": "B027",
                    "price": float(gasoline),
                    "provider_updated_at": None,
                    "observed_at": f"2026-12-{at[-2:]}T00:00:00Z",
                    "collected_at": f"2026-12-{at[-2:]}T00:00:00Z",
                }
            ],
            "raw": {
                "UNI_ID": uni_id,
                "OS_NM": station_name,
                "POLL_DIV_CD": "SKE",
                "B027_P": gasoline,
                "B027_DT": at,
                "D047_P": "1550",
                "D047_DT": at,
                "MARKER_P": gasoline,
                "ETC_BIZ_CONTS": f"{at} 세차 할인",
            },
        }
    )


@pytest.fixture
async def dagster_like_engine(
    dagster_runtime_engine: AsyncEngine,
    migrated_engine: AsyncEngine,
) -> AsyncIterator[AsyncEngine]:
    dsn = dagster_runtime_engine.url.render_as_string(hide_password=False)
    engine = make_async_engine(
        dsn, pool_size=1, max_overflow=0, server_settings=_DAGSTER_SERVER_SETTINGS
    )
    try:
        yield engine
    finally:
        await engine.dispose()
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, _TRUNCATE_SQL)


async def _load_run(
    client: AsyncKorTravelMapClient, stations: Sequence[Any], live: _Reverse
) -> Any:
    """asset의 snapshot 경로 모양 — stream 안에서 재사용 변환, 쓰기는 spool 뒤 한 번."""

    async def transform(geocoder: ReverseGeocoder) -> list[FeatureBundle]:
        return await stations_to_bundles(stations, fetched_at=_FETCHED, reverse_geocoder=geocoder)

    async def lookup(bundles: Sequence[FeatureBundle]) -> Any:
        return await client.read_reusable_geo_columns(bundles, current_data_token=_TOKEN)

    async def batches() -> AsyncIterator[Sequence[FeatureBundle]]:
        yield await transform_reusing_stored_geo(
            transform, live=live, lookup=lookup, stats=GeoCallStats()
        )

    return await client.load_feature_bundle_batches(batches(), geo=_GEO)


async def _snapshot(engine: AsyncEngine) -> dict[str, Any]:
    """주유소별 (row_revision, updated_at) + source record 수."""
    async with AsyncSession(engine) as session, session.begin():
        rows = (
            await session.execute(
                text(
                    "SELECT f.name, f.row_revision, f.updated_at "
                    "FROM feature.features AS f WHERE f.category = '06020000' ORDER BY f.name"
                )
            )
        ).all()
        records = await session.scalar(text("SELECT count(*) FROM provider_sync.source_records"))
    return {
        "features": {row.name: (row.row_revision, row.updated_at) for row in rows},
        "records": records,
    }


async def test_a_price_only_reload_writes_nothing_and_skips_reverse_geocoding(
    dagster_like_engine: AsyncEngine,
) -> None:
    client = AsyncKorTravelMapClient(
        dagster_like_engine,
        settings=KorTravelMapSettings(feature_load_curation_lock_wait_seconds=120),
    )
    first_live = _Reverse()
    first = await _load_run(
        client, [_station(i, gasoline="1700", at="20261201") for i in range(3)], first_live
    )
    assert len(first_live.calls) == 3
    assert first.features_inserted == 3
    before = await _snapshot(dagster_like_engine)
    assert before["records"] == 3

    # 둘째 run: 가격·가격 시각·판촉 문구만 바뀌었다.
    second_live = _Reverse()
    second = await _load_run(
        client, [_station(i, gasoline="1689", at="20261205") for i in range(3)], second_live
    )
    assert second_live.calls == []  # 역지오코딩 없음(ADR-116 재사용)
    assert second.features_inserted == 0
    assert second.features_updated == 0
    assert second.source_records_inserted == 0
    assert await _snapshot(dagster_like_engine) == before  # Feature·source record 그대로

    # 대조: 카탈로그(이름)가 바뀐 주유소 하나만 쓰고 그것만 역지오코딩한다.
    third_live = _Reverse()
    third = await _load_run(
        client,
        [
            _station(0, gasoline="1689", at="20261205", name="새이름주유소 0"),
            *(_station(i, gasoline="1650", at="20261206") for i in range(1, 3)),
        ],
        third_live,
    )
    assert len(third_live.calls) == 1
    assert third.source_records_inserted == 1
    after = await _snapshot(dagster_like_engine)
    assert after["records"] == 4
    for name in ("안정주유소 1", "안정주유소 2"):
        assert after["features"][name] == before["features"][name]
