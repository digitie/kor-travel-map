"""ADR-114 1단계 — 실제 Valkey(일회용 컨테이너)로 세대 교체·거부·GEO·신선도·REST·적재 job을 잰다.

키 설계·교체 순서의 정본은 ADR-114 "구현 설계 — 1단계" D2~D6이다. 이 파일은 그 규약의 **효과**를
재는 자리다 — 교체 전 읽기는 옛 세대를 본다, 포인터가 움직였거나 새 세대가 덜 써졌으면 교체하지
않는다, 거부된 집합은 포인터를 건드리지 않는다, 옛 세대는 grace 뒤 사라진다.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from kortravelmap.infra.valkey_state import (
    STATE_KEY_NAMESPACE,
    JoinCounts,
    ShrinkGuard,
    StateGenerationExpired,
    StateItem,
    StateNotLoaded,
    StateStoreOutOfMemory,
    StateStoreUnavailable,
    StateSwapConflict,
    StateSwapRefused,
    ValkeyStateStore,
    make_valkey_client,
    state_key,
)
from kortravelmap.providers.kor_travel_transport import (
    TransportFuelPrice,
    TransportFuelStation,
    TransportHighwayIncident,
    TransportRestArea,
    TransportRestAreaFood,
    TransportRestAreaFuelPrice,
)
from kortravelmap.providers.kor_travel_transport_state import (
    DATASET_FUEL_STATIONS,
    DATASET_HIGHWAY_INCIDENTS,
    DATASET_REST_AREA_FUEL_PRICES,
    DATASET_REST_AREAS,
    fuel_station_state,
    highway_incident_state,
    rest_area_fuel_price_lookup_keys,
    rest_area_fuel_price_state,
    rest_area_state,
    rest_area_state_item,
    rest_area_states,
    to_state_item,
)
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._valkey import valkey_container

pytestmark = pytest.mark.integration

LENIENT = ShrinkGuard(min_ratio=0.01, baseline_min=1_000_000)
NOW = datetime(2026, 10, 23, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="session")
def valkey_url() -> Iterator[str]:
    with valkey_container() as url:
        yield url


def _settings(url: str) -> KorTravelMapSettings:
    return KorTravelMapSettings.model_construct(
        valkey_url=SecretStr(url),
        valkey_connect_timeout_seconds=1.0,
        valkey_socket_timeout_seconds=2.0,
    )


@pytest.fixture
async def store(valkey_url: str) -> AsyncIterator[ValkeyStateStore]:
    client = make_valkey_client(_settings(valkey_url))
    await client.flushdb()
    await client.config_set("maxmemory", "64mb")
    active = ValkeyStateStore(
        client, build_ttl_seconds=120, retire_grace_seconds=60, write_retry_base_delay_seconds=0.0
    )
    try:
        yield active
    finally:
        await client.aclose()


def _items(count: int, *, prefix: str = "f_test_", lon: float = 127.0) -> list[StateItem]:
    return [
        StateItem(
            id=f"{prefix}{i:05d}",
            value=json.dumps({"n": i}),
            coord=(lon + i * 0.001, 37.5),
        )
        for i in range(count)
    ]


async def _swap(
    store: ValkeyStateStore,
    dataset: str,
    items: list[StateItem],
    *,
    guard: ShrinkGuard = LENIENT,
    allow_shrink: bool = False,
) -> str:
    result = await store.swap(
        dataset,
        items,
        guard=guard,
        source_collected_at=NOW - timedelta(minutes=5),
        loaded_at=NOW,
        allow_shrink=allow_shrink,
    )
    return result.meta.generation


async def _ttl(store: ValkeyStateStore, key: str) -> int:
    return int(await store.client.ttl(key))


def _wrap_flip(
    store: ValkeyStateStore,
    before: Callable[[], Awaitable[None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = store._flip

    async def _patched(*args: Any, **kwargs: Any) -> None:
        await before()
        await original(*args, **kwargs)

    monkeypatch.setattr(store, "_flip", _patched)


# -- 세대 교체 ------------------------------------------------------------------


async def test_swap_publishes_a_complete_generation(store: ValkeyStateStore) -> None:
    with pytest.raises(StateNotLoaded):
        await store.current_meta("t.basic")
    generation = await _swap(store, "t.basic", _items(3))
    meta = await store.current_meta("t.basic")
    assert meta.generation == generation
    assert (meta.count, meta.geo_count, meta.duplicates) == (3, 3, 0)
    assert meta.source_collected_at == NOW - timedelta(minutes=5)
    ids, more = await store.page_ids("t.basic", generation, after=None, limit=2)
    assert ids == ["f_test_00000", "f_test_00001"]
    assert more is True
    ids, more = await store.page_ids("t.basic", generation, after=ids[-1], limit=2)
    assert (ids, more) == (["f_test_00002"], False)
    values = await store.get_values("t.basic", generation, ["f_test_00001", "missing"])
    assert values == [json.dumps({"n": 1}).encode(), None]
    # 지금 세대는 만료가 없다.
    for name in ("meta", "items", "ids", "geo"):
        assert await _ttl(store, state_key("t.basic", generation, name)) == -1
    assert await _ttl(store, state_key("t.basic", "current")) == -1


async def test_readers_see_the_old_generation_until_the_flip(
    store: ValkeyStateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = await _swap(store, "t.atomic", _items(2))
    written = asyncio.Event()
    release = asyncio.Event()

    async def _pause() -> None:
        written.set()
        await release.wait()

    _wrap_flip(store, _pause, monkeypatch)
    task = asyncio.create_task(_swap(store, "t.atomic", _items(5, prefix="f_new_")))
    await written.wait()
    # 새 세대 키는 다 써졌지만 포인터는 그대로 — 읽는 쪽은 옛 세대 전체만 본다.
    meta = await store.current_meta("t.atomic")
    assert meta.generation == old
    assert meta.count == 2
    assert await store.page_ids("t.atomic", old, after=None, limit=10) == (
        ["f_test_00000", "f_test_00001"],
        False,
    )
    release.set()
    new = await task
    meta = await store.current_meta("t.atomic")
    assert (meta.generation, meta.count) == (new, 5)
    # 옛 세대는 grace TTL을 받고 previous로 남는다.
    assert 0 < await _ttl(store, state_key("t.atomic", old, "items")) <= 60
    assert await store.client.get(state_key("t.atomic", "previous")) == old.encode()


async def test_flip_refuses_when_another_swap_moved_the_pointer(
    store: ValkeyStateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await _swap(store, "t.cas", _items(2))

    async def _race() -> None:
        await store.client.set(state_key("t.cas", "current"), "someone-else")

    _wrap_flip(store, _race, monkeypatch)
    with pytest.raises(StateSwapConflict, match="동시 교체"):
        await _swap(store, "t.cas", _items(3))
    assert await store.client.get(state_key("t.cas", "current")) == b"someone-else"
    # 교체하지 못한 세대는 지웠다(지금 세대가 아님을 확인한 뒤).
    keys = [k async for k in store.client.scan_iter(match=f"{STATE_KEY_NAMESPACE}:*t.cas:2*")]
    assert keys
    assert all(first.encode() in key for key in keys)


async def test_flip_refuses_a_partially_written_generation(
    store: ValkeyStateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = await _swap(store, "t.partial", _items(2))

    async def _lose_one() -> None:
        keys = [k async for k in store.client.scan_iter(match="*t.partial:*:items")]
        newest = max(k for k in keys if old.encode() not in k)
        await store.client.hdel(newest, "f_test_00001")

    _wrap_flip(store, _lose_one, monkeypatch)
    with pytest.raises(StateSwapConflict, match="items"):
        await _swap(store, "t.partial", _items(3))
    assert (await store.current_meta("t.partial")).generation == old


async def test_flip_refuses_an_unwritten_geo_index(
    store: ValkeyStateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """build TTL이 먼저 지난 키(여기서는 geo)를 가리키는 세대로 바꾸지 않는다."""
    old = await _swap(store, "t.geo_lost", _items(2))

    async def _expire_geo() -> None:
        keys = [k async for k in store.client.scan_iter(match="*t.geo_lost:*:geo")]
        await store.client.delete(*[k for k in keys if old.encode() not in k])

    _wrap_flip(store, _expire_geo, monkeypatch)
    with pytest.raises(StateSwapConflict, match="geo"):
        await _swap(store, "t.geo_lost", _items(3))
    assert (await store.current_meta("t.geo_lost")).generation == old


async def test_crashed_build_leaves_only_expiring_keys(
    store: ValkeyStateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _crash(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("적재 프로세스가 교체 직전에 죽었다")

    async def _no_cleanup(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(store, "_flip", _crash)
    monkeypatch.setattr(store, "_discard_unless_current", _no_cleanup)
    with pytest.raises(RuntimeError):
        await _swap(store, "t.crash", _items(3))
    keys = [k async for k in store.client.scan_iter(match="*t.crash:*")]
    assert keys, "쓰던 키가 있어야 한다"
    for key in keys:
        ttl = await _ttl(store, key.decode())
        assert 0 < ttl <= 120, key
    with pytest.raises(StateNotLoaded):
        await store.current_meta("t.crash")


async def test_lost_flip_reply_does_not_delete_the_now_current_generation(
    store: ValkeyStateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """교체 스크립트는 돌았는데 응답만 잃었다(재시도 때마다 또 잃는다).

    정리가 새 지금 세대를 지우면 포인터가 허공을 가리킨다. 포인터가 이미 이 세대이므로 교체는
    성공으로 끝난다 — step 재시도가 같은 집합을 다시 교체하지 않는다.
    """
    original = store._flip

    async def _flip_then_lose_reply(*args: Any, **kwargs: Any) -> None:
        await original(*args, **kwargs)
        raise StateStoreUnavailable("응답을 읽기 전에 연결이 끊겼다")

    monkeypatch.setattr(store, "_flip", _flip_then_lose_reply)
    generation = await _swap(store, "t.lost_reply", _items(3))
    meta = await store.current_meta("t.lost_reply")
    assert meta.generation == generation
    assert meta.count == 3
    assert await store.recent_counts("t.lost_reply") == [3]
    values = await store.get_values("t.lost_reply", meta.generation, ["f_test_00002"])
    assert values == [b'{"n": 2}']


async def test_duplicate_ids_keep_the_first_row(store: ValkeyStateStore) -> None:
    items = [*_items(2), StateItem(id="f_test_00000", value='"late"')]
    generation = await _swap(store, "t.dup", items)
    meta = await store.current_meta("t.dup")
    assert (meta.count, meta.duplicates) == (2, 1)
    assert (await store.get_values("t.dup", generation, ["f_test_00000"]))[0] == b'{"n": 0}'


# -- 비정상 집합 거부(D4) --------------------------------------------------------


async def test_krex_empty_response_does_not_replace_active_incidents(
    store: ValkeyStateStore,
) -> None:
    guard = DATASET_HIGHWAY_INCIDENTS.guard
    first = await _swap(store, "t.incidents", _items(106), guard=guard)
    with pytest.raises(StateSwapRefused) as excinfo:
        await _swap(store, "t.incidents", [], guard=guard)
    assert excinfo.value.failure_kind == "state_swap_refused"
    assert (excinfo.value.baseline, excinfo.value.new_count) == (106, 0)
    assert (await store.current_meta("t.incidents")).generation == first
    # 거부된 시도는 아무 키도 남기지 않는다.
    keys = [k async for k in store.client.scan_iter(match="*t.incidents:*")]
    assert all(first.encode() in k or b":current" in k or b"recent" in k for k in keys)


async def test_an_empty_incident_set_is_refused_even_below_the_baseline(
    store: ValkeyStateStore,
) -> None:
    # transport #265부터 0건 활성 집합은 503이다 — 그래도 200 + 0건이 오면 기준(20건) 미만이어도
    # 거부한다.
    guard = DATASET_HIGHWAY_INCIDENTS.guard
    first = await _swap(store, "t.small", _items(5), guard=guard)
    with pytest.raises(StateSwapRefused):
        await _swap(store, "t.small", [], guard=guard)
    assert (await store.current_meta("t.small")).generation == first


async def test_gradual_decline_is_refused_against_the_recent_maximum(
    store: ValkeyStateStore,
) -> None:
    guard = DATASET_HIGHWAY_INCIDENTS.guard
    await _swap(store, "t.decline", _items(106), guard=guard)
    second = await _swap(store, "t.decline", _items(27), guard=guard)
    with pytest.raises(StateSwapRefused):
        await _swap(store, "t.decline", _items(7), guard=guard)
    assert (await store.current_meta("t.decline")).generation == second
    assert await store.recent_counts("t.decline") == [27, 106]


async def test_operator_override_publishes_an_empty_generation(store: ValkeyStateStore) -> None:
    guard = DATASET_HIGHWAY_INCIDENTS.guard
    await _swap(store, "t.override", _items(40), guard=guard)
    generation = await _swap(store, "t.override", [], guard=guard, allow_shrink=True)
    meta = await store.current_meta("t.override")
    assert (meta.generation, meta.count, meta.guard_override) == (generation, 0, True)
    # 0건 세대: meta만 있고 읽기는 빈 결과다.
    assert await store.page_ids("t.override", generation, after=None, limit=5) == ([], False)
    # 한 번의 override로 충분하다 — 다음 정상 교체가 옛 최대(40)에 다시 막히지 않는다.
    await _swap(store, "t.override", _items(3), guard=guard)
    assert await store.recent_counts("t.override") == [3, 0]
    assert await store.nearby(
        "t.override", generation, lon=127.0, lat=37.5, radius_m=1000, count=5
    ) == []


async def test_corrupt_pointer_is_not_treated_as_a_first_load(store: ValkeyStateStore) -> None:
    await store.client.set(state_key("t.corrupt", "current"), "20260101T000000Z-deadbeef")
    with pytest.raises(StateStoreUnavailable, match="없는 세대"):
        await _swap(store, "t.corrupt", _items(1))


# -- GEO ------------------------------------------------------------------------


async def test_nearby_is_sorted_by_distance_and_bounded_by_radius(
    store: ValkeyStateStore,
) -> None:
    items = [
        StateItem(id="far", value="0", coord=(127.10, 37.5)),
        StateItem(id="near", value="0", coord=(127.001, 37.5)),
        StateItem(id="mid", value="0", coord=(127.02, 37.5)),
        StateItem(id="nogeo", value="0", coord=None),
        StateItem(id="badgeo", value="0", coord=(127.0, 89.9)),
    ]
    generation = await _swap(store, "t.geo", items)
    assert (await store.current_meta("t.geo")).geo_count == 3
    hits = await store.nearby("t.geo", generation, lon=127.0, lat=37.5, radius_m=5_000, count=10)
    assert [h[0] for h in hits] == ["near", "mid"]
    assert hits[0][1] < hits[1][1] < 5_000


async def test_bbox_search_box_covers_all_four_corners(store: ValkeyStateStore) -> None:
    from kortravelmap.api.routers.service_transport import bbox_search_box

    min_lon, min_lat, max_lon, max_lat = 125.0, 33.0, 130.0, 38.6
    eps = 1e-4
    corners = {
        "sw": (min_lon + eps, min_lat + eps),
        "se": (max_lon - eps, min_lat + eps),
        "nw": (min_lon + eps, max_lat - eps),
        "ne": (max_lon - eps, max_lat - eps),
        "center": ((min_lon + max_lon) / 2, (min_lat + max_lat) / 2),
    }
    items = [StateItem(id=name, value="0", coord=coord) for name, coord in corners.items()]
    generation = await _swap(store, "t.box", items)
    center_lon, center_lat, width, height = bbox_search_box(min_lon, min_lat, max_lon, max_lat)
    found = await store.within_box(
        "t.box",
        generation,
        center_lon=center_lon,
        center_lat=center_lat,
        width_m=width,
        height_m=height,
        count=10,
    )
    assert set(found) == set(corners)
    assert found[0] == "center"


# -- 순회·만료 ---------------------------------------------------------------------


async def test_cursor_generation_must_be_current_or_previous(store: ValkeyStateStore) -> None:
    first = await _swap(store, "t.cursor", _items(3))
    assert (await store.readable_meta("t.cursor", first)).generation == first
    second = await _swap(store, "t.cursor", _items(4))
    # 교체 뒤에도 옛 세대(previous)는 grace 동안 읽힌다.
    assert (await store.readable_meta("t.cursor", first)).generation == first
    ids, _ = await store.page_ids("t.cursor", first, after="f_test_00000", limit=10)
    assert ids == ["f_test_00001", "f_test_00002"]
    third = await _swap(store, "t.cursor", _items(5))
    with pytest.raises(StateGenerationExpired):
        await store.readable_meta("t.cursor", first)  # current도 previous도 아니다
    assert (await store.readable_meta("t.cursor", second)).generation == second
    await store.client.delete(state_key("t.cursor", second, "meta"))
    with pytest.raises(StateGenerationExpired):
        await store.readable_meta("t.cursor", second)  # grace가 지나 사라졌다
    with pytest.raises(StateGenerationExpired):
        await store.readable_meta("t.cursor", "bad:gen")
    assert (await store.current_meta("t.cursor")).generation == third


async def test_load_lock_admits_one_loader(store: ValkeyStateStore) -> None:
    async with store.load_lock("t.lock") as first:
        assert first is True
        async with store.load_lock("t.lock") as second:
            assert second is False
    async with store.load_lock("t.lock") as again:
        assert again is True


async def test_other_schema_versions_are_retired(store: ValkeyStateStore) -> None:
    await store.client.set("ktm:state:v0:t.version:current", "old")
    await store.client.set("ktm:state:v0:t.version:20250101T000000Z-aa:items", "old")
    await store.client.set("ktm:state:v0:t.other:current", "old-other")
    # 지금 버전(STATE_KEY_PREFIX)보다 늘 새 버전이 되게 크게 잡는다.
    await store.client.set("ktm:state:v99:t.version:current", "newer")
    await store.client.set("unrelated:key", "keep")
    await _swap(store, "t.version", _items(1))
    assert await store.retire_other_versions("t.version") == 2
    assert 0 < await _ttl(store, "ktm:state:v0:t.version:current") <= 60
    assert 0 < await _ttl(store, "ktm:state:v0:t.version:20250101T000000Z-aa:items") <= 60
    # 다른 데이터셋의 옛 키는 그 데이터셋이 새 버전으로 교체될 때까지 둔다.
    assert await _ttl(store, "ktm:state:v0:t.other:current") == -1
    assert await _ttl(store, "unrelated:key") == -1
    # 더 새 버전은 건드리지 않는다(롤링·롤백 중 서로 만료시키지 않게).
    assert await _ttl(store, "ktm:state:v99:t.version:current") == -1
    assert await _ttl(store, state_key("t.version", "current")) == -1


async def test_a_v2_dataset_retires_only_its_own_v1_keys(store: ValkeyStateStore) -> None:
    """ADR-136: 휴게소가 v2로 교체돼도 weather·다른 transport의 v1 키는 그대로다.

    버전은 데이터셋마다다.
    """
    await store.client.set("ktm:state:v1:transport.rest_areas:current", "old")
    await store.client.set("ktm:state:v1:weather.current:current", "weather-gen")
    await store.client.set("ktm:state:v1:weather.current:weather-gen:meta", "m")
    await store.client.set("ktm:state:v1:transport.fuel_stations:current", "fuel-gen")
    await store.client.set("ktm:state:v1:transport.rest_area_food:current", "food-gen")
    await store.swap(
        DATASET_REST_AREAS.name,
        [StateItem(id="a1", value="{}")],
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=NOW,
    )
    assert await store.retire_other_versions(DATASET_REST_AREAS.name) == 1
    assert 0 < await _ttl(store, "ktm:state:v1:transport.rest_areas:current") <= 60
    for untouched in (
        "ktm:state:v1:weather.current:current",
        "ktm:state:v1:weather.current:weather-gen:meta",
        "ktm:state:v1:transport.fuel_stations:current",
        "ktm:state:v1:transport.rest_area_food:current",
    ):
        assert await _ttl(store, untouched) == -1, untouched
    assert await store.client.get("ktm:state:v2:transport.rest_areas:current") is not None


# -- 실패 분류 ----------------------------------------------------------------------


async def test_out_of_memory_is_terminal_and_keeps_the_pointer(store: ValkeyStateStore) -> None:
    first = await _swap(store, "t.oom", _items(2))
    await store.client.config_set("maxmemory", "1")
    try:
        with pytest.raises(StateStoreOutOfMemory) as excinfo:
            await _swap(store, "t.oom", _items(50))
        assert excinfo.value.retryable is False
    finally:
        await store.client.config_set("maxmemory", "64mb")
    assert (await store.current_meta("t.oom")).generation == first


async def test_unreachable_valkey_fails_fast_as_unavailable() -> None:
    client = make_valkey_client(_settings("redis://:x@127.0.0.1:1/0"))
    down = ValkeyStateStore(client)
    started = time.monotonic()
    try:
        with pytest.raises(StateStoreUnavailable) as excinfo:
            await down.current_meta("transport.airports")
    finally:
        await client.aclose()
    assert time.monotonic() - started < 3.0
    assert excinfo.value.retryable is True
    assert "x@" not in str(excinfo.value)


# -- REST(D6) -----------------------------------------------------------------------


def _incident(i: int, *, lon: float = 127.0, lat: float = 37.5) -> TransportHighwayIncident:
    return TransportHighwayIncident(
        occurred_date="2026.10.23",
        occurred_time=f"09:{i // 60:02d}:{i % 60:02d}",
        incident_type="작업",
        incident_type_code="03",
        direction="하행",
        message=f"작업 {i}",
        point_name=f"지점 {i}",
        route_no="0010",
        route_name="경부선",
        process_status="진행",
        process_status_code="1",
        latitude=lat,
        longitude=lon + i * 0.01,
        congestion_length=None,
        series_no=i,
        raw={"seriesNM": str(i)},
    )


def _station(i: int) -> TransportFuelStation:
    when = NOW - timedelta(hours=1)
    return TransportFuelStation(
        uni_id=f"A{i:07d}",
        name=f"주유소 {i}",
        brand="SKE",
        brand_name="SK에너지",
        address_road=f"서울 어딘가 {i}",
        address_jibun=None,
        lon=127.0 + i * 0.001,
        lat=37.5,
        tel="02-000-0000",
        lpg_yn=None,
        is_self=True,
        is_24h=None,
        has_carwash=None,
        has_maintenance=None,
        has_cvs=None,
        last_seen_at=when,
        prices=(
            TransportFuelPrice(
                product_code="B027",
                price=None if i % 2 else Decimal("1689"),
                provider_updated_at=when,
                observed_at=when,
                collected_at=when,
                raw={},
            ),
        ),
        raw={},
    )


@pytest.fixture
async def api(store: ValkeyStateStore) -> AsyncIterator[httpx.AsyncClient]:
    from kortravelmap.api.app import create_app
    from kortravelmap.api.settings import ApiSettings
    from kortravelmap.api.transport_state_service import get_state_store

    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    app.dependency_overrides[get_state_store] = lambda: store
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://map.test"
    ) as client:
        yield client


async def test_rest_lists_pages_and_finds_nearby_incidents(
    store: ValkeyStateStore, api: httpx.AsyncClient
) -> None:
    states = [highway_incident_state(_incident(i)) for i in range(5)]
    await store.swap(
        DATASET_HIGHWAY_INCIDENTS.name,
        [to_state_item(s) for s in states],
        guard=LENIENT,
        source_collected_at=datetime.now(UTC) - timedelta(minutes=3),
        loaded_at=datetime.now(UTC),
    )
    first = await api.get("/v1/service/transport/highway-incidents", params={"limit": 2})
    assert first.status_code == 200, first.text
    body = first.json()
    assert len(body["data"]["items"]) == 2
    assert body["data"]["freshness"]["stale"] is False
    assert body["data"]["freshness"]["item_count"] == 5
    cursor = body["meta"]["page"]["next_cursor"]
    assert cursor
    seen = [item["feature_id"] for item in body["data"]["items"]]
    while cursor:
        page = await api.get(
            "/v1/service/transport/highway-incidents", params={"limit": 2, "cursor": cursor}
        )
        assert page.status_code == 200, page.text
        seen += [item["feature_id"] for item in page.json()["data"]["items"]]
        cursor = page.json()["meta"]["page"]["next_cursor"]
    assert sorted(seen) == sorted(s.feature_id for s in states)

    near = await api.get(
        "/v1/service/transport/highway-incidents",
        params={"lon": 127.0, "lat": 37.5, "radius_m": 1_500, "limit": 1},
    )
    near_body = near.json()["data"]
    assert [i["feature_id"] for i in near_body["items"]] == [states[0].feature_id]
    assert near_body["items"][0]["distance_m"] == pytest.approx(0.0, abs=1.0)
    assert near_body["truncated"] is True

    box = await api.get(
        "/v1/service/transport/highway-incidents",
        params={"min_lon": 127.005, "min_lat": 37.4, "max_lon": 127.025, "max_lat": 37.6},
    )
    assert {i["feature_id"] for i in box.json()["data"]["items"]} == {
        states[1].feature_id,
        states[2].feature_id,
    }

    detail = await api.get(f"/v1/service/transport/highway-incidents/{states[3].feature_id}")
    assert detail.json()["data"]["item"]["title"] == states[3].title
    missing = await api.get("/v1/service/transport/highway-incidents/f_global_n_0000")
    assert missing.status_code == 404


async def test_rest_cursor_on_an_expired_generation_is_409(
    store: ValkeyStateStore, api: httpx.AsyncClient
) -> None:
    items = [to_state_item(highway_incident_state(_incident(i))) for i in range(3)]

    async def _publish(batch: list[StateItem]) -> None:
        await store.swap(
            DATASET_HIGHWAY_INCIDENTS.name,
            batch,
            guard=LENIENT,
            source_collected_at=None,
            loaded_at=datetime.now(UTC),
        )

    await _publish(items)
    first = await api.get("/v1/service/transport/highway-incidents", params={"limit": 1})
    cursor = first.json()["meta"]["page"]["next_cursor"]
    await _publish(items[:2])
    # 한 번 교체된 뒤에는(previous) 이어서 읽힌다.
    resumed = await api.get(
        "/v1/service/transport/highway-incidents", params={"limit": 1, "cursor": cursor}
    )
    assert resumed.status_code == 200, resumed.text
    await _publish(items[:2])
    gone = await api.get(
        "/v1/service/transport/highway-incidents", params={"limit": 1, "cursor": cursor}
    )
    assert gone.status_code == 409
    assert gone.json()["code"] == "TRANSPORT_STATE_GENERATION_EXPIRED"


async def test_rest_marks_stale_sets_and_reports_not_loaded(
    store: ValkeyStateStore, api: httpx.AsyncClient
) -> None:
    not_loaded = await api.get("/v1/service/transport/airports")
    assert not_loaded.status_code == 503
    assert not_loaded.json()["code"] == "TRANSPORT_STATE_NOT_LOADED"
    await store.swap(
        DATASET_HIGHWAY_INCIDENTS.name,
        [to_state_item(highway_incident_state(_incident(1)))],
        guard=LENIENT,
        source_collected_at=datetime.now(UTC) - timedelta(hours=2),
        loaded_at=datetime.now(UTC),
    )
    stale = await api.get("/v1/service/transport/highway-incidents")
    freshness = stale.json()["data"]["freshness"]
    assert freshness["stale"] is True
    assert freshness["max_age_seconds"] == 1_800
    assert freshness["age_seconds"] >= 7_000
    status_body = (await api.get("/v1/service/transport/status")).json()["data"]
    loaded = {d["dataset"]: d["loaded"] for d in status_body["datasets"]}
    assert loaded[DATASET_HIGHWAY_INCIDENTS.name] is True
    assert loaded[DATASET_FUEL_STATIONS.name] is False


async def test_rest_attaches_rest_area_fuel_prices(
    store: ValkeyStateStore, api: httpx.AsyncClient
) -> None:
    """ADR-136: 휴게소 값의 0615 코드로 유가를 찾는다. 양방향 휴게소는 방향별 주유소가 모두 붙는다.

    운영 2026-12-02 실제 행(행담도 — 서해안선 0150, 목포 방향 주유소만 유가가 있다).
    """
    [area] = rest_area_states(
        [
            TransportRestArea(
                natural_key="행담도::::",
                name="행담도",
                route_name=None,
                direction=None,
                lon=126.8,
                lat=36.9,
                phone_number=None,
                has_gas_station=None,
                has_lpg_station=None,
                has_ev_charger=None,
                raw={},
            )
        ],
        [
            TransportRestAreaFood("000341", "행담도휴게소", "rest_area", "up", "0150", None, ()),
            TransportRestAreaFood(
                "000368", "행담도(서울)주유소", "gas_station", "up", "0150", None, ()
            ),
            TransportRestAreaFood(
                "000369", "행담도(목포)주유소", "gas_station", "down", "0150", None, ()
            ),
        ],
    )
    assert area.fuel_link is not None
    assert area.fuel_link.station_codes == ["000368", "000369"]
    await store.swap(
        DATASET_REST_AREAS.name,
        [to_state_item(area)],
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=datetime.now(UTC),
    )
    no_prices = (await api.get("/v1/service/transport/rest-areas")).json()["data"]
    assert no_prices["items"][0]["fuel_prices"] == []
    assert no_prices["fuel_price_freshness"] is None
    price = rest_area_fuel_price_state(
        TransportRestAreaFuelPrice(
            service_area_code="B00084",
            route_name="서해안선",
            direction="목포",
            oil_company="AD",
            service_area_name="행담도(목포)주유소",
            phone_number=None,
            address=None,
            gasoline_price=1700,
            diesel_price=1600,
            lpg_price=None,
            observed_at=datetime.now(UTC),
            raw={},
            std_rest_code="000369",
            route_code="0150",
        )
    )
    await store.swap(
        DATASET_REST_AREA_FUEL_PRICES.name,
        [to_state_item(price, lookup_keys=rest_area_fuel_price_lookup_keys(price))],
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=datetime.now(UTC),
    )
    body = (await api.get(f"/v1/service/transport/rest-areas/{area.feature_id}")).json()["data"]
    assert [row["gasoline_price"] for row in body["item"]["fuel_prices"]] == [1700]
    assert body["item"]["fuel_prices"][0]["std_rest_code"] == "000369"
    assert body["fuel_price_freshness"]["dataset"] == DATASET_REST_AREA_FUEL_PRICES.name


async def test_join_counts_live_in_the_generation_meta_and_can_be_refreshed(
    store: ValkeyStateStore,
) -> None:
    """ADR-136: 잇는 비율은 세대 meta에 적히고, 교체 없이(touch_join) 다시 적을 수 있다."""
    first = JoinCounts(total=226, matched=222, ambiguous=0, min_rate=0.5, measured_at=NOW)
    result = await store.swap(
        DATASET_REST_AREA_FUEL_PRICES.name,
        [StateItem(id="p1", value="{}")],
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=NOW,
        join=first,
    )
    meta = await store.current_meta(DATASET_REST_AREA_FUEL_PRICES.name)
    assert meta.join == first
    later = JoinCounts(
        total=226, matched=0, ambiguous=3, min_rate=0.5, measured_at=NOW + timedelta(hours=1)
    )
    assert await store.touch_join(
        DATASET_REST_AREA_FUEL_PRICES.name, result.meta.generation, later
    )
    refreshed = await store.current_meta(DATASET_REST_AREA_FUEL_PRICES.name)
    assert refreshed.join == later
    assert refreshed.join is not None
    assert refreshed.join.below_min
    # 다른 세대(교체된 뒤)에는 적지 않는다.
    assert not await store.touch_join(DATASET_REST_AREA_FUEL_PRICES.name, "g-old", first)
    # 재지 않는 데이터셋의 meta에는 join이 없다.
    await store.swap(
        DATASET_REST_AREAS.name,
        [StateItem(id="a1", value="{}")],
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=NOW,
    )
    assert (await store.current_meta(DATASET_REST_AREAS.name)).join is None


async def test_an_old_rest_area_id_resolves_after_the_one_time_key_change(
    store: ValkeyStateStore, api: httpx.AsyncClient
) -> None:
    """ADR-136: 키가 ``이름::::`` → ``이름::노선::방향``으로 바뀐 뒤에도 옛 id로 찾는다."""
    def _area(route: str | None, direction: str | None) -> TransportRestArea:
        key = "::".join(v or "" for v in ("강릉(강릉)", route, direction))
        return TransportRestArea(
            natural_key=key, name="강릉(강릉)", route_name=route, direction=direction,
            lon=128.806648, lat=37.758206, phone_number=None, has_gas_station=None,
            has_lpg_station=None, has_ev_charger=None, raw={},
        )

    before = rest_area_state(_area(None, None))
    after = rest_area_state(_area("영동선", "하행"))
    assert before.feature_id != after.feature_id
    await store.swap(
        DATASET_REST_AREAS.name,
        [rest_area_state_item(after)],
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=datetime.now(UTC),
    )
    old = (await api.get(f"/v1/service/transport/rest-areas/{before.feature_id}"))
    assert old.status_code == 200, old.text
    assert old.json()["data"]["item"]["feature_id"] == after.feature_id
    new = (await api.get(f"/v1/service/transport/rest-areas/{after.feature_id}"))
    assert new.json()["data"]["item"]["natural_key"] == "강릉(강릉)::영동선::하행"


async def test_rest_price_history_falls_back_without_losing_current_prices(
    store: ValkeyStateStore, api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.routers import service_transport
    from kortravelmap.api.transport_state_service import fetch_price_history

    station = fuel_station_state(_station(0))
    await store.swap(
        DATASET_FUEL_STATIONS.name,
        [to_state_item(station)],
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=datetime.now(UTC),
    )
    url = f"/v1/service/transport/fuel-stations/{station.feature_id}/price-history"
    disabled = (await api.get(url)).json()["data"]
    assert disabled["history"] == {
        "status": "unavailable",
        "reason": "disabled",
        "generated_at": None,
        "source_collected_at": None,
        "source_status": None,
        "has_more": False,
        "next_cursor": None,
        "truncated": False,
        "items": [],
    }
    assert disabled["current_prices"][0]["price"] == 1689.0

    requests: list[httpx.Request] = []

    def _transport_404(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(404, json={"detail": "Not Found"})

    enabled = KorTravelMapSettings.model_construct(
        transport_price_history_enabled=True,
        transport_price_history_timeout_seconds=2.0,
        kor_travel_transport_base_url="http://transport.test",
        kor_travel_transport_service_token=SecretStr("t" * 40),
        kor_travel_transport_connect_timeout_seconds=1.0,
    )

    async def _fetch(_settings: Any, station_key: str, **kwargs: Any) -> Any:
        return await fetch_price_history(
            enabled, station_key, transport=httpx.MockTransport(_transport_404), **kwargs
        )

    monkeypatch.setattr(service_transport, "fetch_price_history", _fetch)
    old_transport = (await api.get(url, params={"product_code": "B027"})).json()["data"]
    assert old_transport["history"]["reason"] == "upstream_not_found"
    assert old_transport["current_prices"]
    assert requests[0].url.path == (
        f"/v1/service/exports/fuel-stations/{station.natural_key}/price-history"
    )
    assert requests[0].url.params["product"] == "B027"
    assert "product_code" not in requests[0].url.params
    assert requests[0].headers["X-Kor-Travel-Transport-Service-Token"] == "t" * 40


# -- 묶음 근처(T-READ-04) ---------------------------------------------------------

_NEAR_BATCH = "/v1/service/transport/highway-incidents/near-batch"


async def _swap_incidents(store: ValkeyStateStore, count: int, *, lat: float = 37.5) -> list[str]:
    states = [highway_incident_state(_incident(i, lat=lat)) for i in range(count)]
    await store.swap(
        DATASET_HIGHWAY_INCIDENTS.name,
        [to_state_item(s) for s in states],
        guard=LENIENT,
        source_collected_at=datetime.now(UTC) - timedelta(minutes=3),
        loaded_at=datetime.now(UTC),
        allow_shrink=True,
    )
    return [s.feature_id for s in states]


async def test_near_batch_equals_the_union_of_single_point_queries(
    store: ValkeyStateStore, api: httpx.AsyncClient
) -> None:
    await _swap_incidents(store, 40)
    # 경도 0.01도 ≈ 880 m 간격 줄 위에 겹치는 중심 셋(가운데 둘은 반경이 겹친다)과 먼 중심 하나.
    points = [
        {"lon": 127.053, "lat": 37.5},
        {"lon": 127.0712, "lat": 37.501},
        {"lon": 127.3027, "lat": 37.5},
        {"lon": 130.0, "lat": 37.5},
    ]
    radius = 3_000
    for limit in (1, 5, 12, 500):
        union: dict[str, float] = {}
        for point in points:
            single = await api.get(
                "/v1/service/transport/highway-incidents",
                params={**point, "radius_m": radius, "limit": 500},
            )
            assert single.status_code == 200, single.text
            for item in single.json()["data"]["items"]:
                previous = union.get(item["feature_id"])
                if previous is None or item["distance_m"] < previous:
                    union[item["feature_id"]] = item["distance_m"]
        expected = sorted(union.items(), key=lambda pair: (pair[1], pair[0]))

        batch = await api.post(
            _NEAR_BATCH, json={"points": points, "radius_m": radius, "limit": limit}
        )
        assert batch.status_code == 200, batch.text
        data = batch.json()["data"]
        got = [(i["feature_id"], i["distance_m"]) for i in data["items"]]
        assert [g[0] for g in got] == [e[0] for e in expected[:limit]], limit
        for (_, got_distance), (_, want_distance) in zip(got, expected[:limit], strict=True):
            assert got_distance == pytest.approx(want_distance, abs=0.11)
        assert data["truncated"] is (len(expected) > limit)
        assert data["freshness"]["dataset"] == DATASET_HIGHWAY_INCIDENTS.name


async def test_near_batch_is_three_round_trips_and_reads_at_most_limit_plus_one_values(
    store: ValkeyStateStore, api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _swap_incidents(store, 80)
    client = store.client
    calls: dict[str, int] = {"get": 0, "pipeline": 0, "hmget": 0, "other": 0}
    hmget_sizes: list[int] = []
    original_get, original_pipeline, original_hmget = client.get, client.pipeline, client.hmget

    def _get(*args: Any, **kwargs: Any) -> Any:
        calls["get"] += 1
        return original_get(*args, **kwargs)

    def _pipeline(*args: Any, **kwargs: Any) -> Any:
        calls["pipeline"] += 1
        return original_pipeline(*args, **kwargs)

    def _hmget(name: Any, keys: Any, *args: Any, **kwargs: Any) -> Any:
        calls["hmget"] += 1
        hmget_sizes.append(len(keys))
        return original_hmget(name, keys, *args, **kwargs)

    def _other(*args: Any, **kwargs: Any) -> Any:
        calls["other"] += 1
        raise AssertionError("묶음 근처가 다른 Valkey 명령을 보냈다")

    monkeypatch.setattr(client, "get", _get)
    monkeypatch.setattr(client, "pipeline", _pipeline)
    monkeypatch.setattr(client, "hmget", _hmget)
    for name in ("mget", "hgetall", "geosearch", "zrangebylex"):
        monkeypatch.setattr(client, name, _other)

    limit = 3
    points = [{"lon": 127.0 + i * 0.013, "lat": 37.5} for i in range(60)]
    response = await api.post(
        _NEAR_BATCH, json={"points": points, "radius_m": 5_000, "limit": limit}
    )
    assert response.status_code == 200, response.text
    assert calls == {"get": 1, "pipeline": 1, "hmget": 1, "other": 0}
    assert hmget_sizes == [limit]  # limit+1번째는 truncated 판정에만 쓰고 값은 읽지 않는다
    assert len(response.json()["data"]["items"]) == limit
    assert response.json()["data"]["truncated"] is True


async def test_near_batch_reads_one_generation_across_a_concurrent_swap(
    store: ValkeyStateStore, api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_ids = await _swap_incidents(store, 5)
    old_generation = await store.current_generation(DATASET_HIGHWAY_INCIDENTS.name)
    original = store.current_generation
    swapped = False

    async def _pointer_then_swap(dataset: str) -> str | None:
        nonlocal swapped
        generation = await original(dataset)
        if not swapped:
            swapped = True
            # 포인터를 읽은 바로 뒤에 교체 — 새 세대는 다른 위도라 반경 안에 없다.
            await _swap_incidents(store, 5, lat=36.0)
        return generation

    monkeypatch.setattr(store, "current_generation", _pointer_then_swap)
    response = await api.post(
        _NEAR_BATCH,
        json={"points": [{"lon": 127.0, "lat": 37.5}], "radius_m": 50_000, "limit": 10},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert swapped
    assert data["freshness"]["generation"] == old_generation
    assert {i["feature_id"] for i in data["items"]} == set(old_ids)


async def test_near_batch_not_loaded_is_503(
    store: ValkeyStateStore, api: httpx.AsyncClient
) -> None:
    response = await api.post(
        _NEAR_BATCH, json={"points": [{"lon": 127.0, "lat": 37.5}], "radius_m": 1_000}
    )
    assert response.status_code == 503
    assert response.json()["code"] == "TRANSPORT_STATE_NOT_LOADED"


async def test_rest_valkey_down_is_503_only_for_this_surface() -> None:
    from kortravelmap.api.app import create_app
    from kortravelmap.api.settings import ApiSettings
    from kortravelmap.api.transport_state_service import get_state_store

    client = make_valkey_client(_settings("redis://:x@127.0.0.1:1/0"))
    down = ValkeyStateStore(client)
    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    app.dependency_overrides[get_state_store] = lambda: down
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://map.test"
        ) as http:
            for path in (
                "/v1/service/transport/fuel-stations",
                "/v1/service/transport/status",
                "/v1/service/transport/airports/f_global_p_0000",
            ):
                response = await http.get(path)
                assert response.status_code == 503, path
                assert response.json()["code"] == "TRANSPORT_STATE_UNAVAILABLE"
            batch = await http.post(
                "/v1/service/transport/fuel-stations/near-batch",
                json={"points": [{"lon": 127.0, "lat": 37.5}], "radius_m": 1_000},
            )
            assert batch.status_code == 503
            assert batch.json()["code"] == "TRANSPORT_STATE_UNAVAILABLE"
            assert (await http.get("/health")).status_code == 200
    finally:
        await client.aclose()


# -- Dagster 적재 op ------------------------------------------------------------------


async def test_dagster_loader_swaps_and_refuses_the_empty_incident_set(
    store: ValkeyStateStore,
) -> None:
    from dagster import Failure
    from kortravelmap.dagster.transport_state import (
        TRANSPORT_STATE_SPECS,
        alert_after_seconds,
        load_transport_state,
    )
    from kortravelmap.dagster.upstream_signal import raise_if_stale

    spec = next(s for s in TRANSPORT_STATE_SPECS if s.dataset is DATASET_HIGHWAY_INCIDENTS)
    collected_at = datetime.now(UTC) - timedelta(minutes=4)
    payload: list[list[StateItem]] = [
        [to_state_item(highway_incident_state(_incident(i))) for i in range(30)],
        [],
    ]

    async def _collect(_settings: Any, on_collected_at: Callable[[datetime], None]) -> list[Any]:
        on_collected_at(collected_at)
        return payload.pop(0)

    fake_spec = replace(spec, collect=_collect)
    metadata = await load_transport_state(
        fake_spec,
        settings=KorTravelMapSettings.model_construct(),
        run_id="run-1",
        allow_shrink=False,
        store=store,
    )
    assert metadata["count"] == 30
    assert metadata["source_collected_at"] == collected_at.isoformat()
    assert metadata["upstream_state"] == "ok"
    assert metadata["stale_alert"] is False
    meta = await store.current_meta(DATASET_HIGHWAY_INCIDENTS.name)
    assert meta.run_id == "run-1"
    # 서비스 세대가 신선하면(4분) 거부는 건너뜀 + 경고다 — 세대를 지키고 run은 성공한다
    # (2026-11-24 개정, upstream_signal).
    refused = await load_transport_state(
        fake_spec,
        settings=KorTravelMapSettings.model_construct(),
        run_id="run-2",
        allow_shrink=False,
        store=store,
    )
    assert refused["skipped"] == "refused"
    assert refused["failure_kind"] == "state_swap_refused"
    assert refused["served_generation"] == meta.generation
    assert refused["baseline"] == 30
    assert (await store.current_meta(DATASET_HIGHWAY_INCIDENTS.name)).count == 30

    # 거부가 이어져 서비스 세대가 경고 임계(20분)를 넘었으면 사람이 판단할 차례다 — FAILURE.
    alert_after = timedelta(
        seconds=alert_after_seconds(spec, KorTravelMapSettings.model_construct())
    )
    old_collection = datetime.now(UTC) - alert_after - timedelta(minutes=5)

    async def _old(_settings: Any, on_collected_at: Callable[[datetime], None]) -> list[Any]:
        on_collected_at(old_collection)
        return [to_state_item(highway_incident_state(_incident(i))) for i in range(30)]

    await load_transport_state(
        replace(spec, collect=_old),
        settings=KorTravelMapSettings.model_construct(),
        run_id="run-3",
        allow_shrink=False,
        store=store,
    )
    payload.append([])
    stale = await load_transport_state(
        fake_spec,
        settings=KorTravelMapSettings.model_construct(),
        run_id="run-4",
        allow_shrink=False,
        store=store,
    )
    assert stale["skipped"] == "refused"
    assert stale["stale_alert"] is True
    with pytest.raises(Failure) as excinfo:
        raise_if_stale(stale)  # op가 run을 실패시킨다
    assert excinfo.value.allow_retries is False
    assert str(excinfo.value.metadata["failure_kind"].value) == "state_swap_refused"
    assert (await store.current_meta(DATASET_HIGHWAY_INCIDENTS.name)).count == 30


async def test_dagster_loader_skips_an_unchanged_fuel_collection(
    store: ValkeyStateStore,
) -> None:
    """실 Valkey meta 왕복 뒤에도 첫 페이지 ``last_success_at``과 같은 순간이면 건너뛴다.

    감사 MC-04. transport는 ``...Z``·마이크로초로 내고 Valkey meta는 UTC ``isoformat``으로
    적는다 — 표기가 달라도 같은 순간이면 같아야 한다. 건너뛰면 세대·적재 시각은 그대로다.
    """
    from kortravelmap.dagster.provider_fetchers import TransportExportUnchanged
    from kortravelmap.dagster.transport_state import TRANSPORT_STATE_SPECS, load_transport_state

    spec = next(s for s in TRANSPORT_STATE_SPECS if s.dataset is DATASET_FUEL_STATIONS)
    collected_at = datetime.fromisoformat("2026-11-24T00:00:05.123456Z")
    seeded = await store.swap(
        DATASET_FUEL_STATIONS.name,
        _items(3),
        guard=LENIENT,
        source_collected_at=collected_at,
        loaded_at=datetime.now(UTC) - timedelta(hours=1),
    )
    seen: list[datetime | None] = []

    async def _collect(
        _settings: Any,
        on_collected_at: Callable[[datetime], None],
        /,
        *,
        unchanged_since: datetime | None = None,
    ) -> list[Any]:
        seen.append(unchanged_since)
        # transport 첫 페이지 표기(+09:00 등)가 달라도 같은 순간이다.
        first_page = collected_at.astimezone(timezone(timedelta(hours=9)))
        if unchanged_since is not None and unchanged_since == first_page:
            raise TransportExportUnchanged("/v1/service/exports/fuel-stations", first_page)
        raise AssertionError("같은 순간인데 건너뛰지 않았다")

    metadata = await load_transport_state(
        replace(spec, collect=_collect),
        settings=KorTravelMapSettings.model_construct(),
        run_id="run-skip",
        allow_shrink=False,
        store=store,
    )
    assert seen == [collected_at]
    assert metadata["skipped"] == "unchanged"
    assert metadata["generation"] == seeded.meta.generation
    current = await store.current_meta(DATASET_FUEL_STATIONS.name)
    assert current.generation == seeded.meta.generation
    assert current.loaded_at == seeded.meta.loaded_at


async def test_rest_cursor_whose_generation_vanishes_mid_read_is_409(
    store: ValkeyStateStore, api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``readable_meta`` 뒤·값 읽기 전에 grace가 끝나도 빈 "끝" 페이지가 아니라 409다."""
    items = [to_state_item(highway_incident_state(_incident(i))) for i in range(3)]
    await store.swap(
        DATASET_HIGHWAY_INCIDENTS.name,
        items,
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=datetime.now(UTC),
    )
    first = await api.get("/v1/service/transport/highway-incidents", params={"limit": 1})
    cursor = first.json()["meta"]["page"]["next_cursor"]
    original = store.page_ids

    async def _page_then_expire(dataset: str, generation: str, **kwargs: Any) -> Any:
        page = await original(dataset, generation, **kwargs)
        await store.client.delete(
            *(state_key(dataset, generation, name) for name in ("meta", "items", "ids", "geo"))
        )
        return page

    monkeypatch.setattr(store, "page_ids", _page_then_expire)
    gone = await api.get(
        "/v1/service/transport/highway-incidents", params={"limit": 1, "cursor": cursor}
    )
    assert gone.status_code == 409, gone.text
    assert gone.json()["code"] == "TRANSPORT_STATE_GENERATION_EXPIRED"


async def test_one_broken_dataset_does_not_take_down_status_or_rest_areas(
    store: ValkeyStateStore, api: httpx.AsyncClient
) -> None:
    area = rest_area_state(
        TransportRestArea(
            natural_key="행담도휴게소::서해안고속도로::목포방향",
            name="행담도휴게소",
            route_name="서해안고속도로",
            direction="목포방향",
            lon=126.8,
            lat=36.9,
            phone_number=None,
            has_gas_station=True,
            has_lpg_station=False,
            has_ev_charger=True,
            raw={},
        )
    )
    await store.swap(
        DATASET_REST_AREAS.name,
        [to_state_item(area)],
        guard=LENIENT,
        source_collected_at=None,
        loaded_at=datetime.now(UTC),
    )
    # 휴게소 유가 포인터가 없는 세대를 가리킨다(깨진 데이터셋).
    await store.client.set(
        state_key(DATASET_REST_AREA_FUEL_PRICES.name, "current"), "20260101T000000Z-dead"
    )
    areas = await api.get("/v1/service/transport/rest-areas")
    assert areas.status_code == 200, areas.text
    assert areas.json()["data"]["items"][0]["fuel_prices"] == []
    status_body = (await api.get("/v1/service/transport/status")).json()["data"]
    by_name = {d["dataset"]: d for d in status_body["datasets"]}
    assert by_name[DATASET_REST_AREAS.name]["loaded"] is True
    broken = by_name[DATASET_REST_AREA_FUEL_PRICES.name]
    assert broken["loaded"] is False
    assert broken["error"]

