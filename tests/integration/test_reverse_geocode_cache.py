"""주소 조회 캐시를 켜고 끈 적재의 결과가 같은지 실제 Valkey와 PostGIS로 확인한다.

geo만 대역이다(``httpx.MockTransport``, 호출마다 5 ms). 조회기, 저장값 재사용, 적재는 Dagster가 쓰는
것과 같다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from kortravelmap.dagster import reverse_geocode_cache
from kortravelmap.dagster.geo_reuse import transform_reusing_stored_geo
from kortravelmap.dagster.reverse_geocode_cache import ValkeyReverseGeocodeCache
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.dto.geo_dataset import DatasetRef, GeoApplied, GeoLoadContext
from kortravelmap.geocoding import (
    GeoCallStats,
    KorTravelGeoRestClient,
    fetch_current_dataset,
    kor_travel_geo_reverse_geocoder,
)
from tests.integration._db_cleanup import truncate_committed_test_rows
from tests.integration._tourapi_festival import festival_bundles, festival_item

if TYPE_CHECKING:
    from kortravelmap.dto import FeatureBundle

pytestmark = pytest.mark.integration

VERSION = "dv1-" + "a" * 32
TOKEN_A = "dd1-" + "1" * 32
TOKEN_B = "dd1-" + "2" * 32
_COUNT = 12
_TRUNCATE = (
    "TRUNCATE feature.features, provider_sync.source_entities, "
    "provider_sync.source_entity_heads, provider_sync.source_records, "
    "provider_sync.source_links RESTART IDENTITY CASCADE"
)


@pytest.fixture(scope="module")
def valkey_url() -> Iterator[str]:
    """``KTM_TEST_VALKEY_URL``이 있으면 그 서버의 DB를, 없으면 컨테이너를 쓴다."""
    given = os.environ.get("KTM_TEST_VALKEY_URL")
    if given:
        yield given
        return
    from redis import Redis
    from redis.exceptions import RedisError
    from testcontainers.core.container import DockerContainer

    container = (
        DockerContainer("valkey/valkey:9.0-alpine")
        .with_command("valkey-server --save '' --maxmemory 64mb --maxmemory-policy volatile-lru")
        .with_exposed_ports(6379)
    )
    with container:
        url = f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"
        deadline = time.monotonic() + 30
        while True:
            try:
                with Redis.from_url(url) as client:
                    client.ping()
                break
            except RedisError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.2)
        yield url


@pytest.fixture
async def clean(migrated_engine: AsyncEngine, valkey_url: str) -> AsyncIterator[AsyncEngine]:
    from redis.asyncio import Redis

    async def wipe() -> None:
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, _TRUNCATE)

    client = Redis.from_url(valkey_url)
    await client.flushdb()
    await client.aclose()
    await wipe()
    try:
        yield migrated_engine
    finally:
        await wipe()


@dataclass
class _Geo:
    """답이 좌표와 자료 버전으로만 정해지는 geo 대역."""

    token: str = TOKEN_A
    calls: list[tuple[float, float]] = field(default_factory=list)

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        dataset = {"version_token": VERSION, "data_token": self.token}
        if request.url.path == "/v2/dataset/version":
            return httpx.Response(
                200, json={"status": "OK", "available": True, "current": dataset}
            )
        assert request.url.path == "/v2/reverse", request.url.path
        await asyncio.sleep(0.005)
        body = json.loads(request.content)
        self.calls.append((body["lon"], body["lat"]))
        number = f"{round(body['lat'] * 1000)}{'' if self.token == TOKEN_A else '-2'}"
        road = f"서울특별시 영등포구 여의대로 {number}"
        candidate = {
            "confidence": 0.9,
            "match_kind": "road",
            "address": {
                "full": road,
                "road_address": road,
                "postal_code": "07237",
                "legal_dong_code": "1156010100",
            },
            "point": {"lon": body["lon"], "lat": body["lat"]},
            "distance_m": 5.0,
            "region": {"sig_cd": "11560", "bjd_cd": "1156010100"},
        }
        return httpx.Response(
            200, json={"status": "OK", "candidates": [candidate], "dataset": dataset}
        )


def _items(*, overview: str = "축제", shift: float = 0.0) -> list[Any]:
    return [
        festival_item(
            f"CACHE-{index}",
            f"캐시 축제 {index}",
            starts_on=date(2026, 10, 1),
            ends_on=date(2026, 10, 9),
            lat=37.5 + index / 1000 + shift,
            overview=overview,
        )
        for index in range(_COUNT)
    ]


@dataclass(frozen=True)
class _Result:
    geo_calls: int
    cache: dict[str, int]
    seconds: float


async def _run(
    engine: AsyncEngine, geo: _Geo, items: Sequence[Any], *, cache_url: str | None
) -> _Result:
    """적재 run 하나. ``cache_url``이 None이면 캐시를 끈 것과 같다."""
    stats = GeoCallStats()
    before = len(geo.calls)
    map_client = AsyncKorTravelMapClient(engine)
    async with httpx.AsyncClient(
        base_url="http://geo.test", transport=httpx.MockTransport(geo)
    ) as http:
        rest = KorTravelGeoRestClient(http, require_auth=False, stats=stats)
        cache = (
            ValkeyReverseGeocodeCache.from_url(
                cache_url,
                current_dataset=lambda: fetch_current_dataset(rest),
                stats=stats,
                logger=logging.getLogger(__name__),
            )
            if cache_url is not None
            else None
        )
        live = kor_travel_geo_reverse_geocoder(rest, region_fallback_radius_km=0.1, cache=cache)

        async def transform(geocoder: Any) -> list[FeatureBundle]:
            return await festival_bundles(
                items, fetched_at=datetime(2026, 12, 22, tzinfo=UTC), reverse_geocoder=geocoder
            )

        async def lookup(bundles: Sequence[FeatureBundle]) -> Any:
            return await map_client.read_reusable_geo_columns(
                bundles, current_data_token=geo.token
            )

        started = time.perf_counter()
        try:
            bundles = await transform_reusing_stored_geo(
                transform, live=live, lookup=lookup, stats=stats, prefetch_concurrency=2
            )

            async def batches() -> AsyncIterator[Sequence[FeatureBundle]]:
                yield bundles

            await map_client.load_feature_bundle_batches(
                batches(),
                geo=GeoLoadContext(
                    geo_applied=GeoApplied(reverse=True, geocode=False),
                    current_dataset=DatasetRef(version_token=VERSION, data_token=geo.token),
                    observed_data_tokens=stats.observed_data_tokens,
                ),
            )
        finally:
            if cache is not None:
                await cache.aclose()
        seconds = time.perf_counter() - started
    return _Result(len(geo.calls) - before, dict(stats.cache), seconds)


async def _state(engine: AsyncEngine) -> list[dict[str, Any]]:
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            text(
                """
                SELECT f.name, f.kind, f.category, f.address, f.legal_dong_code, f.sigungu_code,
                       f.sido_code, f.road_name_code, x_extension.ST_AsText(f.coord) AS coord,
                       f.lifecycle_state, f.quality_state, f.row_revision,
                       stamp.geo_data_token, stamp.reverse_outcome
                  FROM feature.features AS f
                  LEFT JOIN feature.feature_geocode_stamps AS stamp USING (feature_id)
                 ORDER BY f.name
                """
            )
        )
        return [dict(row) for row in rows.mappings()]


async def _wipe(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as session, session.begin():
        await truncate_committed_test_rows(session, _TRUNCATE)


async def _override_road_code(engine: AsyncEngine) -> None:
    """운영자가 첫 축제의 도로명 코드를 고친다."""
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO ops.feature_overrides (feature_id, field_path, override_value, status)"
                " SELECT feature_id, 'core.road_name_code', '\"115603118777\"'::jsonb, 'active'"
                " FROM feature.features WHERE name = '캐시 축제 0'"
            )
        )
        await session.execute(
            text(
                "UPDATE feature.features SET road_name_code = '115603118777'"
                " WHERE name = '캐시 축제 0'"
            )
        )


@pytest.fixture
def patient(monkeypatch: pytest.MonkeyPatch) -> None:
    """바쁜 시험 기계에서 읽기가 150 ms를 넘겨 캐시를 쉬는 일이 없게 한다."""
    monkeypatch.setattr(reverse_geocode_cache, "_CONNECT_TIMEOUT_SECONDS", 5.0)
    monkeypatch.setattr(reverse_geocode_cache, "_READ_TIMEOUT_SECONDS", 5.0)


@pytest.mark.usefixtures("patient")
async def test_loads_are_identical_with_the_cache_on_and_off(
    clean: AsyncEngine, valkey_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """첫 적재, 원문만 바뀐 적재, 좌표가 바뀐 적재, geo 자료가 바뀐 적재를 켜고 끈 채 견준다."""
    outcomes: dict[str, list[_Result]] = {}
    states: dict[str, list[list[dict[str, Any]]]] = {}
    for mode, url in (("off", None), ("on", valkey_url)):
        await _wipe(clean)
        geo = _Geo()
        outcomes[mode], states[mode] = [], []
        steps = [
            (TOKEN_A, _items()),
            (TOKEN_A, _items(overview="바뀐 소개")),
            (TOKEN_A, _items(overview="바뀐 소개", shift=0.0000003)),
            (TOKEN_B, _items(overview="또 바뀐 소개", shift=0.0000003)),
        ]
        for number, (token, items) in enumerate(steps):
            geo.token = token
            outcomes[mode].append(await _run(clean, geo, items, cache_url=url))
            states[mode].append(await _state(clean))
            if number == 0:
                await _override_road_code(clean)

    assert states["on"] == states["off"]
    assert all(len(state) == _COUNT for state in states["on"])
    assert [r.geo_calls for r in outcomes["off"]] == [_COUNT] * 4
    # 원문만 바뀐 적재는 geo를 부르지 않는다. 좌표나 자료가 바뀌면 전부 부른다.
    assert [r.geo_calls for r in outcomes["on"]] == [_COUNT, 0, _COUNT, _COUNT]
    assert outcomes["on"][1].cache == {"hit": _COUNT}
    # 운영자가 고친 값은 캐시가 답한 적재 뒤에도 그대로다.
    for state in states["on"][1:]:
        assert state[0]["road_name_code"] == "115603118777"
    with capsys.disabled():
        for mode, results in outcomes.items():
            print(f"\ncache {mode}: ", [(r.geo_calls, round(r.seconds, 3)) for r in results])


@pytest.mark.usefixtures("patient")
async def test_the_server_keeps_only_expiring_values(clean: AsyncEngine, valkey_url: str) -> None:
    from redis.asyncio import Redis

    await _run(clean, _Geo(), _items(), cache_url=valkey_url)
    client = Redis.from_url(valkey_url)
    try:
        keys = [key async for key in client.scan_iter("*")]
        assert len(keys) == _COUNT
        assert all(key.startswith(f"ktm:revgeo:1:{TOKEN_A}:".encode()) for key in keys)
        assert all([0 < await client.ttl(key) <= 30 * 86400 for key in keys])
        sizes = [await client.memory_usage(key) for key in keys]
        print("값 하나의 메모리(byte):", min(sizes), max(sizes))
        # 모든 값이 깨져도 결과가 같다.
        expected = await _state(clean)
        for key in keys:
            await client.set(key, b"broken")
        await _wipe(clean)
        broken = await _run(clean, _Geo(), _items(), cache_url=valkey_url)
        assert broken.cache == {"corrupt": _COUNT, "miss": _COUNT, "stored": _COUNT}
        assert await _state(clean) == expected
    finally:
        await client.aclose()


@pytest.mark.parametrize("kind", ["refused", "silent"])
async def test_a_dead_or_silent_server_does_not_stop_the_load(
    clean: AsyncEngine, kind: str
) -> None:
    """꺼진 서버와, 연결만 받고 답하지 않는 서버."""
    await _run(clean, _Geo(), _items(), cache_url=None)
    expected = await _state(clean)
    await _wipe(clean)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        if kind == "silent":
            listener.listen(16)
        url = f"redis://127.0.0.1:{listener.getsockname()[1]}/0"
        geo = _Geo()
        result = await _run(clean, geo, _items(), cache_url=url)
    assert await _state(clean) == expected
    assert result.geo_calls == _COUNT
    assert result.cache["error"] >= 1
    assert "stored" not in result.cache
    # 기다린 시간은 동시에 나간 첫 조회 몇 건의 제한 시간뿐이다.
    assert result.seconds < 10
