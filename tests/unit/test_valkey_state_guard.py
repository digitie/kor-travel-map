"""ADR-114 D4 비정상 집합 거부 판정과 상태 키 규칙 — 실제 Valkey 없이 검사한다."""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import Mock

import pytest

from kortravelmap.infra.valkey_state import (
    STATE_KEY_PREFIX,
    ShrinkGuard,
    StateStoreNotConfigured,
    ValkeyStateStore,
    effective_shrink_floor,
    evaluate_shrink_guard,
    make_valkey_client,
    state_key,
    state_schema_version,
)
from kortravelmap.providers.kor_travel_transport_state import (
    DATASET_FUEL_STATIONS,
    DATASET_HIGHWAY_INCIDENTS,
    TRANSPORT_STATE_DATASETS,
)
from kortravelmap.settings import KorTravelMapSettings

pytestmark = pytest.mark.unit

INCIDENTS = DATASET_HIGHWAY_INCIDENTS.guard
FUEL = DATASET_FUEL_STATIONS.guard


def test_krex_empty_response_is_refused() -> None:
    """2026-10-23 사고: 활성 돌발 106건 뒤 빈 응답 — 교체하지 않는다."""
    reason = evaluate_shrink_guard([106], 0, INCIDENTS)
    assert reason is not None
    assert "0건" in reason


def test_gradual_decline_is_measured_against_the_recent_maximum() -> None:
    """106 → 27 → 7: 직전(27)과만 비교하면 7은 통과한다. 최근 최대(106)와 비교해 거부한다."""
    assert evaluate_shrink_guard([106], 27, INCIDENTS) is None
    assert evaluate_shrink_guard([27, 106], 7, INCIDENTS) is not None
    # 대조: 직전 하나만 보면 받아들였을 값이다(7 ≥ ceil(27×0.25)=7).
    assert evaluate_shrink_guard([27], 7, INCIDENTS) is None


def test_ratio_boundary_is_the_ceiling() -> None:
    guard = ShrinkGuard(min_ratio=0.25, baseline_min=20)
    # ceil(106 × 0.25) = 27 — 27은 통과, 26은 거부.
    assert evaluate_shrink_guard([106], 27, guard) is None
    assert evaluate_shrink_guard([106], 26, guard) is not None


def test_small_baseline_skips_the_ratio_and_allows_empty_only_when_declared() -> None:
    assert evaluate_shrink_guard([19], 1, INCIDENTS) is None
    # transport #265(ADR-013 2026-11-24 개정)부터 돌발 0건은 503이다 — 200 + 0건은 기준과 상관없이
    # 거부한다(절대 하한 1건).
    assert evaluate_shrink_guard([19], 0, INCIDENTS) is not None
    assert evaluate_shrink_guard([20], 0, INCIDENTS) is not None
    declared = ShrinkGuard(min_ratio=0.5, baseline_min=20, allow_empty_below_baseline=True)
    assert evaluate_shrink_guard([19], 0, declared) is None
    no_empty = ShrinkGuard(min_ratio=0.5, baseline_min=20)
    assert evaluate_shrink_guard([3], 0, no_empty) is not None


def test_first_load_obeys_the_absolute_floor() -> None:
    assert evaluate_shrink_guard([], 9_999, FUEL) is not None
    assert evaluate_shrink_guard([], 10_000, FUEL) is None
    assert evaluate_shrink_guard([], 0, INCIDENTS) is not None
    assert evaluate_shrink_guard([], 1, INCIDENTS) is None


def test_absolute_floor_applies_even_when_ratio_would_pass() -> None:
    assert evaluate_shrink_guard([10_100], 9_500, FUEL) is not None


def test_allow_shrink_overrides_every_refusal() -> None:
    assert evaluate_shrink_guard([106], 0, INCIDENTS, allow_shrink=True) is None
    assert evaluate_shrink_guard([], 0, FUEL, allow_shrink=True) is None


def test_growth_is_always_accepted() -> None:
    assert evaluate_shrink_guard([11_000], 12_000, FUEL) is None


def test_guard_rejects_nonsense_configuration() -> None:
    with pytest.raises(ValueError, match="min_ratio"):
        ShrinkGuard(min_ratio=0.0, baseline_min=1)
    with pytest.raises(ValueError, match="baseline_min"):
        ShrinkGuard(min_ratio=0.5, baseline_min=0)
    with pytest.raises(ValueError, match="음수"):
        evaluate_shrink_guard([], -1, FUEL)


def test_every_dataset_refuses_the_empty_response_after_a_large_set() -> None:
    """데이터셋 정의가 바뀌어도 '큰 집합 뒤 0건'은 모두 거부해야 한다."""
    for dataset in TRANSPORT_STATE_DATASETS:
        big = max(dataset.guard.baseline_min, dataset.guard.min_count) * 2
        assert evaluate_shrink_guard([big], 0, dataset.guard) is not None, dataset.name


def test_state_keys_are_namespaced_and_reject_separator_injection() -> None:
    assert state_key("transport.fuel_stations", "current") == (
        f"{STATE_KEY_PREFIX}:transport.fuel_stations:current"
    )
    for bad in ("", "a:b"):
        with pytest.raises(ValueError, match="성분"):
            state_key(bad, "current")
        with pytest.raises(ValueError, match="성분"):
            state_key("transport.airports", bad)


def test_missing_url_is_not_configured_and_hides_nothing() -> None:
    settings = KorTravelMapSettings.model_construct(valkey_url=None)
    with pytest.raises(StateStoreNotConfigured) as excinfo:
        make_valkey_client(settings)
    assert excinfo.value.retryable is False
    assert excinfo.value.failure_kind == "state_store_not_configured"


def test_client_does_not_retry_and_uses_the_configured_timeouts() -> None:
    from pydantic import SecretStr

    settings = KorTravelMapSettings.model_construct(
        valkey_url=SecretStr("redis://:pw@127.0.0.1:1/0"),
        valkey_connect_timeout_seconds=0.7,
        valkey_socket_timeout_seconds=1.3,
    )
    client = make_valkey_client(settings)
    kwargs = client.connection_pool.connection_kwargs
    assert kwargs["socket_connect_timeout"] == 0.7
    assert kwargs["socket_timeout"] == 1.3
    assert kwargs["password"] == "pw"
    # 연결 층과 client 층 둘 다 재시도가 꺼져 있어야 "곧바로 503"이 된다.
    for retry in (kwargs.get("retry"), client.get_retry()):
        assert retry is not None
        assert retry.get_retries() == 0


def test_malformed_url_is_not_configured_and_does_not_echo_the_password() -> None:
    from pydantic import SecretStr

    settings = KorTravelMapSettings.model_construct(
        valkey_url=SecretStr("redis://:se/cret@127.0.0.1:6379/0"),
        valkey_connect_timeout_seconds=1.0,
        valkey_socket_timeout_seconds=1.0,
    )
    with pytest.raises(StateStoreNotConfigured) as excinfo:
        make_valkey_client(settings)
    assert "cret" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None



def test_schema_versions_are_per_dataset() -> None:
    """ADR-136: 값 모양이 바뀐 휴게소·휴게소 유가만 v2다.

    과거 weather 키와 다른 transport는 v1에 남는다.
    """
    assert state_schema_version("transport.rest_areas") == 2
    assert state_schema_version("transport.rest_area_fuel_prices") == 2
    assert state_key("transport.rest_areas", "current") == (
        "ktm:state:v2:transport.rest_areas:current"
    )
    for dataset in (
        "transport.fuel_stations",
        "transport.rest_area_food",
        "transport.highway_incidents",
        "transport.airports",
        "weather.current",
        "weather.locations",
    ):
        assert state_schema_version(dataset) == 1, dataset
        assert state_key(dataset, "current") == f"{STATE_KEY_PREFIX}:{dataset}:current"
    assert STATE_KEY_PREFIX == "ktm:state:v1"


def test_served_valid_count_caps_only_the_ratio_floor() -> None:
    """2026-12-12: 지금 서비스하는 유효 항목보다 나빠지지 않는 집합은 거부하지 않는다."""
    assert effective_shrink_floor([106, 27], INCIDENTS) == 27  # ceil(106 × 25%)
    assert effective_shrink_floor([106, 27], INCIDENTS, 106) == 27
    assert effective_shrink_floor([106, 27], INCIDENTS, 10) == 10
    assert effective_shrink_floor([106], INCIDENTS, 0) == 1  # 절대 하한은 남는다
    assert effective_shrink_floor([20_000], FUEL, 0) == 10_000
    # 서비스 세대가 신선하면(유효 = 최근 최대) 나눠 줄어드는 집합을 여전히 막는다.
    assert evaluate_shrink_guard([27, 106], 7, INCIDENTS, served_valid_count=106) is not None
    # 다 만료된 세대 뒤에는 비율 기준이 사라지지만 0건은 여전히 거부한다.
    assert evaluate_shrink_guard([106], 7, INCIDENTS, served_valid_count=0) is None
    assert evaluate_shrink_guard([106], 0, INCIDENTS, served_valid_count=0) is not None
    # 서비스 중인 유효 수 이상이면 받는다, 미만이면 거부한다.
    assert evaluate_shrink_guard([106], 20, INCIDENTS, served_valid_count=20) is None
    reason = evaluate_shrink_guard([106], 19, INCIDENTS, served_valid_count=20)
    assert reason is not None
    assert "서비스 세대 유효 20건" in reason
    # 0건 허용은 최근 최대(줄이지 않은 값)로 판정한다.
    declared = ShrinkGuard(min_ratio=0.8, baseline_min=50, allow_empty_below_baseline=True)
    assert evaluate_shrink_guard([385], 0, declared, served_valid_count=0) is not None
    assert evaluate_shrink_guard([40], 0, declared, served_valid_count=40) is None


@pytest.mark.asyncio
async def test_rest_area_join_reads_only_the_requested_transport_generation() -> None:
    """Weather 증분 병합 종료 뒤에도 휴게소 조인·먹거리 검토용 세대 읽기를 보존한다."""
    async def scan(key: str, *, count: int) -> AsyncIterator[tuple[bytes, bytes]]:
        assert key == "ktm:state:v2:transport.rest_areas:g1:items"
        yield b"area-1", b"one"
        yield b"area-2", b"two"

    client = Mock(spec_set=["hscan_iter"])
    client.hscan_iter = scan
    store = ValkeyStateStore(client)
    assert await store.generation_items("transport.rest_areas", "g1") == {
        "area-1": b"one",
        "area-2": b"two",
    }
