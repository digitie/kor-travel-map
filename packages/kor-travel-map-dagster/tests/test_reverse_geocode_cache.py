"""주소 조회 캐시 — 키, 저장하는 답과 하지 않는 답, 오류가 나도 geo로 답하는지."""

from __future__ import annotations

import contextlib
import json
from decimal import Decimal
from typing import Any

import httpx
import pytest
from dagster import Failure
from kortravelmap.core.exceptions import GeoRequestError
from kortravelmap.dto import Address, Coordinate
from kortravelmap.dto.geo_dataset import DatasetRef, GeoApplied
from kortravelmap.geocoding import (
    GeoCallStats,
    KorTravelGeoRestClient,
    ObservedReverseGeocoder,
    PrefetchingReverseGeocoder,
    ReverseGeocodeOptions,
    fetch_current_dataset,
    kor_travel_geo_reverse_geocoder,
)
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr
from redis.exceptions import ConnectionError as RedisConnectionError

from kortravelmap.dagster import etl, resources
from kortravelmap.dagster.reverse_geocode_cache import (
    ValkeyReverseGeocodeCache,
    reverse_geocode_cache_key,
)

VERSION = "dv1-" + "a" * 32
DATA = "dd1-" + "b" * 32
OTHER = "dd1-" + "c" * 32
POINT = Coordinate(lon=Decimal("126.9240001"), lat=Decimal("37.526"))
OPTIONS = ReverseGeocodeOptions(region_fallback_radius_km=0.1)


class _Store:
    """Valkey client 대역. ``error``가 있으면 모든 호출이 실패한다."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.ttls: list[int] = []
        self.error: Exception | None = None
        self.calls = 0

    async def get(self, key: str) -> Any:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.values.get(key)

    async def set(self, key: str, value: str, *, ex: int) -> None:
        self.calls += 1
        if self.error is not None:
            raise self.error
        self.values[key] = value.encode()
        self.ttls.append(ex)


class _Geo:
    """geo REST 대역. ``token``은 지금 자료 버전, ``empty``면 좌표 조회가 빈 답을 낸다."""

    def __init__(self) -> None:
        self.token = DATA
        self.answer_token: str | None = None
        self.empty = False
        self.known: set[tuple[float, float]] = set()
        self.region = False
        self.status = 200
        self.reverse: list[tuple[float, float]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        current = {"version_token": VERSION, "data_token": self.token}
        if request.url.path == "/v2/dataset/version":
            return httpx.Response(200, json={"status": "OK", "available": True, "current": current})
        if request.url.path == "/v2/regions/within-radius":
            regions = {"sido": ("11", "서울특별시"), "sigungu": ("11560", "영등포구")}
            regions["emd"] = ("11560101", "여의도동")
            return httpx.Response(
                200,
                json={
                    "center": {"lon": 127, "lat": 37},
                    "radius_km": 0.1,
                    **{
                        level: [{"code": code, "name": name, "relation": "contains"}]
                        if self.region
                        else []
                        for level, (code, name) in regions.items()
                    },
                },
            )
        assert request.url.path == "/v2/reverse", request.url.path
        body = json.loads(request.content)
        empty = self.empty and (body["lon"], body["lat"]) not in self.known
        self.reverse.append((body["lon"], body["lat"]))
        if self.status != 200:
            return httpx.Response(self.status, json={})
        dataset = {"version_token": VERSION, "data_token": self.answer_token or self.token}
        candidate = {
            "confidence": 0.9,
            "match_kind": "road",
            "address": {
                "full": "서울특별시 영등포구 여의대로 1",
                "road_address": "서울특별시 영등포구 여의대로 1",
                "postal_code": "07237",
                "legal_dong_code": "1156010100",
            },
            "point": {"lon": body["lon"], "lat": body["lat"]},
            "distance_m": 5.0,
            "region": {"sig_cd": "11560", "bjd_cd": "1156010100"},
        }
        return httpx.Response(
            200,
            json={
                "status": "NOT_FOUND" if empty else "OK",
                "candidates": [] if empty else [candidate],
                "dataset": dataset,
            },
        )


class _Run:
    """적재 run 하나 — 저장소는 run을 넘어 남고 계수와 자료 버전은 run마다 새로 읽는다."""

    def __init__(self, geo: _Geo, store: _Store | None) -> None:
        self.stats = GeoCallStats()
        self.http = httpx.AsyncClient(
            base_url="http://geo.test", transport=httpx.MockTransport(geo)
        )
        client = KorTravelGeoRestClient(self.http, require_auth=False, stats=self.stats)
        self.now = 0.0
        cache = (
            ValkeyReverseGeocodeCache(
                store,
                current_dataset=lambda: fetch_current_dataset(client),
                stats=self.stats,
                clock=lambda: self.now,
            )
            if store is not None
            else None
        )
        self.geocoder: ObservedReverseGeocoder = kor_travel_geo_reverse_geocoder(
            client, region_fallback_radius_km=0.1, cache=cache
        )


def test_key_changes_with_every_input_of_the_answer() -> None:
    def key(
        lon: str = "126.924", options: ReverseGeocodeOptions = OPTIONS, token: str = DATA
    ) -> str:
        return reverse_geocode_cache_key(
            Coordinate(lon=Decimal(lon), lat=Decimal("37.526")), options, data_token=token
        )

    keys = {
        key(),
        key("126.9240000001"),  # 반올림하지 않는다
        key(token=OTHER),
        key(options=ReverseGeocodeOptions(region_fallback_radius_km=0.2)),
        key(options=ReverseGeocodeOptions(radius_m=100, region_fallback_radius_km=0.1)),
        key(options=ReverseGeocodeOptions(max_distance_m=100, region_fallback_radius_km=0.1)),
    }
    assert len(keys) == 6
    assert key("126.9240") == key("126.924")  # 같은 수는 표기가 달라도 같다


async def test_second_run_answers_the_same_without_calling_geo() -> None:
    geo, store = _Geo(), _Store()
    first = _Run(geo, store)
    answer = await first.geocoder.observe(POINT)
    assert answer.address is not None
    assert answer.address.bjd_code == "1156010100"
    assert dict(first.stats.cache) == {"miss": 1, "stored": 1}
    assert 23 * 86400 < store.ttls[0] <= 30 * 86400

    second = _Run(geo, store)
    assert await second.geocoder.observe(POINT) == answer
    assert await second.geocoder(POINT) == answer.address
    assert len(geo.reverse) == 1
    assert dict(second.stats.cache) == {"hit": 2}
    assert second.stats.observed_data_tokens == {DATA}
    assert second.stats.as_metadata()["geo_cache_hit"] == 2
    assert "hit=2" in second.stats.summary()
    # 캐시를 쓰지 않는 run과 답이 같다.
    assert await _Run(geo, None).geocoder.observe(POINT) == answer


async def test_a_moved_coordinate_always_asks_geo() -> None:
    geo, store = _Geo(), _Store()
    await _Run(geo, store).geocoder.observe(POINT)
    moved = Coordinate(lon=POINT.lon + Decimal("0.0000001"), lat=POINT.lat)
    await _Run(geo, store).geocoder.observe(moved)
    assert geo.reverse == [(126.9240001, 37.526), (126.9240002, 37.526)]


async def test_a_new_geo_dataset_never_gets_the_old_answer() -> None:
    geo, store = _Geo(), _Store()
    await _Run(geo, store).geocoder.observe(POINT)
    geo.token = OTHER
    run = _Run(geo, store)
    await run.geocoder.observe(POINT)
    assert len(geo.reverse) == 2
    assert run.stats.observed_data_tokens == {OTHER}


async def test_dataset_switch_during_a_run_stops_the_cache() -> None:
    geo, store = _Geo(), _Store()
    await _Run(geo, store).geocoder.observe(POINT)
    run = _Run(geo, store)
    other = Coordinate(lon=Decimal("127"), lat=Decimal("37"))
    geo.answer_token = OTHER  # run이 버전을 읽은 뒤 자료가 바뀌었다
    await run.geocoder.observe(other)
    await run.geocoder.observe(POINT)
    assert run.stats.cache["stored"] == 0
    assert run.stats.cache["bypassed"] == 1
    assert len(geo.reverse) == 3
    assert len(store.values) == 1


@pytest.mark.parametrize("case", ["empty", "region_only", "no_dataset", "failure"])
async def test_incomplete_answers_are_not_stored(case: str) -> None:
    geo, store = _Geo(), _Store()
    geo.empty = case in {"empty", "region_only"}
    geo.region = case == "region_only"
    geo.status = 503 if case == "failure" else 200
    geo.answer_token = "bad" if case == "no_dataset" else None
    run = _Run(geo, store)
    if case == "failure":
        with pytest.raises(Exception, match="503"):
            await run.geocoder.observe(POINT)
    else:
        observation = await run.geocoder.observe(POINT)
        assert (observation.address is None) == (case == "empty")
    assert store.values == {}


@pytest.mark.parametrize(
    "raw",
    [
        b"\xff\xfe",
        b"{",
        b"[]",
        b'{"address":{},"sigungu_names":[]}',
        b'{"address":null,"sigungu_names":[]}',
        b'{"address":{"bjd_code":"1156010100"},"sigungu_names":[]}',
    ],
)
async def test_a_broken_value_is_replaced_from_geo(raw: bytes) -> None:
    geo, store = _Geo(), _Store()
    expected = await _Run(geo, store).geocoder.observe(POINT)
    [key] = store.values
    store.values[key] = raw
    run = _Run(geo, store)
    assert await run.geocoder.observe(POINT) == expected
    assert dict(run.stats.cache) == {"corrupt": 1, "miss": 1, "stored": 1}
    assert await _Run(geo, store).geocoder.observe(POINT) == expected
    assert len(geo.reverse) == 2


@pytest.mark.parametrize(
    "error", [RedisConnectionError("redis://:secret@host"), TimeoutError(), RuntimeError("loop")]
)
async def test_a_failing_server_costs_one_try_per_pause(
    error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    geo, store = _Geo(), _Store()
    store.error = error
    run = _Run(geo, store)
    for index in range(5):
        point = Coordinate(lon=Decimal("127") + index, lat=Decimal("37"))
        assert (await run.geocoder.observe(point)).address is not None
    assert store.calls == 1  # 쉬는 동안에는 찾지 않는다
    assert run.stats.cache == {"error": 1, "bypassed": 4}
    assert "secret" not in caplog.text
    store.error = None
    run.now = 6.0
    await run.geocoder.observe(POINT)
    assert run.stats.cache["stored"] == 1


async def test_unknown_geo_dataset_bypasses_the_cache() -> None:
    geo, store = _Geo(), _Store()

    async def unknown() -> DatasetRef | None:
        return None

    stats = GeoCallStats()
    cache = ValkeyReverseGeocodeCache(store, current_dataset=unknown, stats=stats)
    assert await cache.get(POINT, OPTIONS) is None
    assert dict(stats.cache) == {"bypassed": 1}
    assert store.calls == 0
    assert geo.reverse == []


async def test_mois_health_checks_always_reach_geo() -> None:
    """MOIS는 답이 비는 비율로 장애를 가린다. 캐시를 떼어 낸 조회기는 언제나 geo에 묻는다."""
    geo, store = _Geo(), _Store()
    await _Run(geo, store).geocoder.observe(POINT)
    run = _Run(geo, store)
    direct = run.geocoder.without_cache()  # type: ignore[attr-defined]
    prefetcher = PrefetchingReverseGeocoder(direct, concurrency=1)
    geo.empty = True
    assert not await prefetcher.probe_healthy(POINT)
    assert direct.stats is run.stats
    assert not run.stats.cache


@pytest.mark.parametrize("outage", [True, False])
async def test_empty_answers_behind_the_cache_are_checked_against_a_known_coordinate(
    outage: bool,
) -> None:
    """캐시가 답을 채우면 빈 답 비율이 낮아진다. 답을 아는 좌표로 geo 장애를 따로 가린다."""
    geo, store = _Geo(), _Store()
    await _Run(geo, store).geocoder.observe(POINT)
    run = _Run(geo, store)
    await run.geocoder.observe(POINT)  # 캐시가 답했다
    geo.empty = True
    if not outage:
        geo.known = {(float(POINT.lon), float(POINT.lat))}
    asked = 0
    with pytest.raises(GeoRequestError) if outage else contextlib.nullcontext():
        for index in range(120):
            await run.geocoder.observe(
                Coordinate(lon=Decimal("127") + Decimal(index) / 1000, lat=Decimal("37"))
            )
            asked += 1
    assert asked == (49 if outage else 120)
    checks = geo.reverse.count((float(POINT.lon), float(POINT.lat))) - 1
    assert checks == (1 if outage else 2)


def test_cached_answers_count_in_the_empty_answer_ratio() -> None:
    """캐시가 답한 좌표를 빼면, 매번 다시 묻는 빈 답만 남아 멀쩡한 run이 실패한다."""
    stats = GeoCallStats()
    stats.calls["reverse"] = 60
    stats.empty["reverse_result"] = 55
    applied = GeoApplied(reverse=True, geocode=False)
    with pytest.raises(Failure, match="빈 답"):
        etl._raise_if_empty_answers_exceeded(applied, stats, dataset_key="d", ratio=0.5)
    stats.cache["hit"] = 940
    etl._raise_if_empty_answers_exceeded(applied, stats, dataset_key="d", ratio=0.5)


def test_resource_builds_the_cache_only_when_enabled_with_an_address(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client: Any = object()
    url = SecretStr("redis://:secret@cache.test:6379/0")
    build = resources._reverse_geocode_cache
    assert build(KorTravelMapSettings(cache_valkey_url=url), client, GeoCallStats()) is None
    enabled = KorTravelMapSettings(reverse_geocode_cache_enabled=True, cache_valkey_url=None)
    assert build(enabled, client, GeoCallStats()) is None
    assert "KOR_TRAVEL_MAP_CACHE_VALKEY_URL" in caplog.text
    bad = KorTravelMapSettings(
        reverse_geocode_cache_enabled=True, cache_valkey_url=SecretStr("http://:secret@x")
    )
    assert build(bad, client, GeoCallStats()) is None
    assert "secret" not in caplog.text
    both = KorTravelMapSettings(reverse_geocode_cache_enabled=True, cache_valkey_url=url)
    assert isinstance(build(both, client, GeoCallStats()), ValkeyReverseGeocodeCache)


def test_address_round_trips_through_the_stored_json() -> None:
    """``Address`` 필드가 바뀌면 ``CACHE_FORMAT_VERSION``을 올린다."""
    assert set(Address.model_fields) == {
        "road",
        "legal",
        "admin",
        "bjd_code",
        "admin_dong_code",
        "sigungu_code",
        "sido_code",
        "road_name_code",
        "road_address_management_no",
        "zipcode",
        "sido_name",
        "sigungu_name",
    }
