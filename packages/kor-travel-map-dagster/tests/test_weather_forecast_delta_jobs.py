"""ADR-122 — weather 예보 적재의 증분(``since``)·전량 재동기화 선택(Valkey 없이).

병합 자체의 정확성(증분 = 전량)은 ``tests/unit/test_weather_forecast_delta.py``가, 실제 Valkey의
교체 원자성(기준 세대 CAS·거부 기준 생략)은 ``tests/integration/test_valkey_weather_state.py``가
본다. 여기서는 job이 언제 무엇을 요청하고 어떤 cursor·세대로 교체하는지를 본다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import pytest
from kortravelmap.dto.weather_state import WeatherForecastGroupState, WeatherForecastState
from kortravelmap.infra.valkey_state import (
    GenerationMeta,
    StateItem,
    SwapResult,
    ValkeyStateStore,
)
from kortravelmap.providers.kor_travel_weather import WeatherExportContractError
from kortravelmap.providers.kor_travel_weather_state import (
    DATASET_FORECAST_EXTERNAL,
    DATASET_FORECAST_SHORT,
    DATASET_FORECAST_ULTRA_SHORT,
    forecast_membership_digest,
    weather_location_feature_id,
)
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

import kortravelmap.dagster.weather_state as weather_state
from kortravelmap.dagster.weather_state import (
    WEATHER_STATE_SPECS,
    WeatherStateJobSpec,
    fetch_weather_forecasts,
    forecast_sync_plan,
    load_weather_state,
    weather_lock_ttl_seconds,
)

TOKEN = "w" * 40
NOW = datetime.now(UTC).replace(microsecond=0)
W0 = NOW - timedelta(hours=3)
"""직전 적재가 받은 publication watermark(``next_since``)."""
W1 = NOW - timedelta(minutes=5)
"""이번 응답의 watermark."""


def _settings(**overrides: Any) -> KorTravelMapSettings:
    values: dict[str, Any] = {
        "kor_travel_weather_base_url": "http://127.0.0.1:14201/",
        "kor_travel_weather_service_token": SecretStr(TOKEN),
        "kor_travel_weather_page_size": 2,
    }
    values.update(overrides)
    return KorTravelMapSettings(**values)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(weather_state, "_WEATHER_RETRY_BASE_DELAY_SECONDS", 0.0)

    async def _record(_delay: float) -> None:
        return None

    monkeypatch.setattr(weather_state, "_page_retry_sleep", _record)


_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _install(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(recording), **kwargs)

    monkeypatch.setattr(weather_state.httpx, "AsyncClient", factory)
    return seen


def _page(items: list[dict[str, Any]], **meta: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "generated_at": NOW.isoformat(),
        "source_collected_at": (NOW - timedelta(minutes=10)).isoformat(),
        "source_status": "ok",
        "item_count": len(items),
        "snapshot_id": "snap-1",
        "next_cursor": None,
        "has_more": False,
        "next_since": W1.isoformat(),
    }
    values.update(meta)
    return {"items": items, "meta": values}


def _group(location_id: str, provider: str, published_at: datetime) -> dict[str, Any]:
    return {
        "location_id": location_id,
        "provider": provider,
        "forecast_style": "short",
        "known_at": published_at.isoformat(),
        "published_at": published_at.isoformat(),
        "target_at": [(NOW + timedelta(hours=6)).isoformat()],
        "metrics": {"TMP": [11.0]},
    }


def _stored(location_id: str, provider: str, published_at: datetime) -> StateItem:
    state = WeatherForecastState(
        feature_id=weather_location_feature_id(location_id),
        location_id=location_id,
        forecast_style="short",
        groups=[
            WeatherForecastGroupState(
                provider=provider,
                known_at=published_at,
                published_at=published_at,
                target_at=[NOW + timedelta(hours=9)],
                metrics={"TMP": [3.0]},
            )
        ],
    )
    return StateItem(id=state.feature_id, value=state.model_dump_json())


def _current(**overrides: Any) -> GenerationMeta:
    values: dict[str, Any] = {
        "dataset": "weather.forecast_short",
        "generation": "g-base",
        "count": 1,
        "geo_count": 0,
        "lookup_count": 0,
        "duplicates": 0,
        "source_collected_at": W0,
        "loaded_at": W0,
        "run_id": None,
        "guard_override": False,
        "source_status": "ok",
        "sync_mode": "full",
        "sync_cursor": W0,
        "full_synced_at": NOW - timedelta(hours=2),
        "row_duplicates": 0,
        "member_count": 1,
        "membership_verified": None,
        "clock_epoch": None,
    }
    values.update(overrides)
    return GenerationMeta(**values)


class _Store:
    def __init__(
        self,
        current: GenerationMeta | None,
        items: list[StateItem],
        members: dict[tuple[str, str], datetime] | None = None,
    ) -> None:
        self.current = current
        self.items = {item.id: item.value.encode() for item in items}
        if members is None:
            members = {}
            for item in items:
                try:
                    state = WeatherForecastState.model_validate_json(item.value)
                except ValueError:
                    continue
                for group in state.groups:
                    members[(state.location_id, group.provider)] = group.published_at
        self.members = members
        self.swapped: list[dict[str, Any]] = []
        self.read_generations: list[str] = []
        self.recent: list[int] = []
        self.refused_at: datetime | None = None
        self.marked: list[tuple[datetime, int]] = []
        self.swap_error: Exception | None = None

    async def current_meta(self, dataset: str) -> GenerationMeta:
        from kortravelmap.infra.valkey_state import StateNotLoaded

        if self.current is None:
            raise StateNotLoaded(dataset)
        return self.current

    async def generation_members(
        self, _dataset: str, _generation: str
    ) -> dict[tuple[str, str], datetime]:
        return dict(self.members)

    async def generation_items(self, _dataset: str, generation: str) -> dict[str, bytes]:
        self.read_generations.append(generation)
        return dict(self.items)

    @asynccontextmanager
    async def load_lock(self, _dataset: str, *, ttl_seconds: int) -> AsyncIterator[bool]:
        yield True

    @asynccontextmanager
    async def shared_lease(self, *_args: Any, **_kwargs: Any) -> AsyncIterator[bool]:
        yield True

    async def touch_checked(self, *_args: Any) -> bool:
        return True

    async def full_refused_at(self, _dataset: str) -> datetime | None:
        return self.refused_at

    async def mark_full_refused(self, _dataset: str, at: datetime, ttl_seconds: int) -> None:
        self.marked.append((at, ttl_seconds))
        self.refused_at = at

    async def recent_counts(self, _dataset: str) -> list[int]:
        return list(self.recent)

    async def swap(self, dataset: str, items: list[StateItem], **kwargs: Any) -> SwapResult:
        self.swapped.append({"dataset": dataset, "items": items, **kwargs})
        if self.swap_error is not None:
            raise self.swap_error
        meta = GenerationMeta(
            dataset=dataset,
            generation="g-new",
            count=len(items),
            geo_count=0,
            lookup_count=0,
            duplicates=0,
            source_collected_at=kwargs["source_collected_at"],
            loaded_at=kwargs["loaded_at"],
            run_id=kwargs["run_id"],
            guard_override=kwargs["allow_shrink"],
            source_status=kwargs["source_status"],
        )
        return SwapResult(meta=meta, previous_generation="g-base", baseline=None)

    async def retire_other_versions(self, _dataset: str) -> int:
        return 0


def _spec(dataset: Any = DATASET_FORECAST_SHORT) -> WeatherStateJobSpec:
    return next(spec for spec in WEATHER_STATE_SPECS if spec.dataset is dataset)


async def _run(
    store: _Store, *, settings: KorTravelMapSettings | None = None, **kwargs: Any
) -> dict[str, Any]:
    return await load_weather_state(
        _spec(),
        settings=settings or _settings(),
        run_id="run-d",
        allow_shrink=kwargs.pop("allow_shrink", False),
        store=cast(ValkeyStateStore, store),
        **kwargs,
    )


# -- 계획 -------------------------------------------------------------------------------


def test_plan_takes_a_delta_only_from_a_fresh_full_chain() -> None:
    def plan(current: GenerationMeta | None, **kwargs: Any) -> tuple[datetime | None, str]:
        result = forecast_sync_plan(
            current,
            now=NOW,
            full_resync_hours=kwargs.pop("hours", 24.0),
            allow_shrink=kwargs.pop("allow_shrink", False),
            full_resync=kwargs.pop("full_resync", False),
        )
        return result.since, result.reason

    assert plan(_current()) == (W0, "delta")
    assert plan(None) == (None, "not_loaded")
    assert plan(_current(sync_cursor=None)) == (None, "no_cursor")
    assert plan(_current(full_synced_at=None)) == (None, "no_cursor")
    assert plan(_current(row_duplicates=None)) == (None, "no_cursor")  # 옛 코드가 쓴 세대
    assert plan(_current(row_duplicates=2)) == (None, "base_row_duplicates")
    assert plan(_current(), hours=0) == (None, "delta_disabled")
    assert plan(_current(), allow_shrink=True) == (None, "allow_shrink")
    assert plan(_current(), full_resync=True) == (None, "requested")
    # 24시간 주기 — 같은 cron tick이 하루 뒤 다시 오면(몇 초 이르더라도) 전량이다.
    due = _current(full_synced_at=NOW - timedelta(hours=24) + timedelta(seconds=40))
    assert plan(due) == (None, "periodic")
    assert plan(_current(full_synced_at=NOW - timedelta(hours=23))) == (W0, "delta")
    # 미래의 전량 시각(시계 이상)은 믿지 않는다.
    assert plan(_current(full_synced_at=NOW + timedelta(hours=1))) == (None, "periodic")


# -- 적재 --------------------------------------------------------------------------------


async def test_first_load_is_a_full_pull_that_records_the_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _install(
        monkeypatch, lambda _r: httpx.Response(200, json=_page([_group("a", "p", W0)]))
    )
    store = _Store(None, [])
    metadata = await _run(store)
    assert "since" not in seen[0].url.params
    (swap,) = store.swapped
    assert swap["apply_guard"] is True
    assert swap["require_base"] is None
    assert swap["sync_mode"] == "full"
    assert swap["sync_cursor"] == W1
    assert swap["row_duplicates"] == 0
    assert NOW - timedelta(minutes=5) < swap["full_synced_at"] <= datetime.now(UTC)
    assert metadata["sync_mode"] == "full"
    assert metadata["resync_reason"] == "not_loaded"
    assert metadata["next_since"] == W1.isoformat()


async def test_delta_asks_since_and_merges_into_the_generation_it_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    later = W0 + timedelta(minutes=30)
    seen = _install(
        monkeypatch,
        lambda _r: httpx.Response(200, json=_page([_group("b", "p", later)])),
    )
    base = _current()
    store = _Store(base, [_stored("a", "p", W0 - timedelta(hours=1))])
    metadata = await _run(store)
    assert len(seen) == 1
    assert datetime.fromisoformat(seen[0].url.params["since"]) == W0
    assert "if-none-match" not in seen[0].headers
    assert store.read_generations == ["g-base"]
    (swap,) = store.swapped
    assert swap["apply_guard"] is False  # 80% 거부 기준은 전량에만
    assert swap["require_base"] == "g-base"  # 읽은 세대가 아직 current일 때만 교체
    assert swap["sync_mode"] == "delta"
    assert swap["sync_cursor"] == W1
    assert swap["full_synced_at"] == base.full_synced_at  # 전량 시각은 이어진다
    assert swap["source_etag"] is None
    ids = sorted(item.id for item in swap["items"])
    assert ids == sorted([weather_location_feature_id("a"), weather_location_feature_id("b")])
    assert metadata["sync_mode"] == "delta"
    assert metadata["since"] == W0.isoformat()
    assert metadata["delta_rows"] == 1
    assert metadata["delta_added"] == 1
    assert metadata["carried"] == 1


async def test_empty_delta_still_advances_the_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_page([])))
    store = _Store(_current(), [_stored("a", "p", W0 - timedelta(hours=1))])
    metadata = await _run(store)
    (swap,) = store.swapped
    assert swap["sync_cursor"] == W1
    assert len(swap["items"]) == 1
    assert metadata["delta_rows"] == 0


async def test_periodic_resync_is_a_guarded_full_pull(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(
        monkeypatch, lambda _r: httpx.Response(200, json=_page([_group("a", "p", W0)]))
    )
    store = _Store(
        _current(full_synced_at=NOW - timedelta(hours=25)), [_stored("a", "p", W0)]
    )
    metadata = await _run(store)
    assert "since" not in seen[0].url.params
    # 증분 병합은 하지 않는다 — 서비스 세대는 유효 위치 수(거부 기준 보정)를 재려고 한 번만 읽는다.
    assert store.read_generations == ["g-base"]
    (swap,) = store.swapped
    assert swap["apply_guard"] is True
    assert swap["sync_mode"] == "full"
    assert swap["served_valid_count"] == 1  # 위치 a의 미래 시각이 남았다
    assert metadata["resync_reason"] == "periodic"


def _since_then_full(
    delta: Callable[[httpx.Request], httpx.Response],
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        if "since" in request.url.params:
            return delta(request)
        return httpx.Response(200, json=_page([_group("a", "p", W1)]))

    return handler


@pytest.mark.parametrize(
    ("delta", "reason"),
    [
        # weather가 Map의 cursor를 모른다(DB 복원 등) — "아직 발급되지 않은 watermark" 422.
        (lambda _r: httpx.Response(422, json={"code": "EXPORT_CURSOR_INVALID"}), "cursor_rejected"),
        (
            lambda _r: httpx.Response(
                200, json=_page([], next_since=(W0 - timedelta(seconds=1)).isoformat())
            ),
            "cursor_regressed",
        ),
        (lambda _r: httpx.Response(200, json=_page([], next_since=None)), "no_next_since"),
        (
            lambda _r: httpx.Response(200, json=_page([_group("b", "p", W0)])),
            "delta_not_after_since",
        ),
        (
            lambda _r: httpx.Response(
                200, json=_page([_group("b", "p", W1), _group("b", "p", W1)])
            ),
            "delta_duplicates",
        ),
    ],
)
async def test_untrustworthy_delta_falls_back_to_a_full_pull_in_the_same_run(
    monkeypatch: pytest.MonkeyPatch,
    delta: Callable[[httpx.Request], httpx.Response],
    reason: str,
) -> None:
    seen = _install(monkeypatch, _since_then_full(delta))
    store = _Store(_current(), [_stored("a", "p", W0 - timedelta(hours=1))])
    metadata = await _run(store)
    assert ["since" in r.url.params for r in seen] == [True, False]
    (swap,) = store.swapped
    assert swap["sync_mode"] == "full"
    assert swap["apply_guard"] is True
    assert metadata["resync_reason"] == reason


async def test_base_generation_that_does_not_match_its_meta_forces_a_full_pull(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _install(monkeypatch, _since_then_full(lambda _r: httpx.Response(200, json=_page([]))))
    store = _Store(_current(count=2), [_stored("a", "p", W0)])  # meta 2건, 세대 1건
    metadata = await _run(store)
    assert len(seen) == 2
    assert metadata["resync_reason"] == "base_count_mismatch"


async def test_unreadable_base_value_forces_a_full_pull(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _since_then_full(lambda _r: httpx.Response(200, json=_page([]))))
    store = _Store(_current(), [StateItem(id="x", value="{not json")])
    metadata = await _run(store)
    assert metadata["resync_reason"] == "base_unreadable"


async def test_zero_resync_hours_turns_deltas_off(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(
        monkeypatch, lambda _r: httpx.Response(200, json=_page([_group("a", "p", W0)]))
    )
    store = _Store(_current(), [_stored("a", "p", W0)])
    metadata = await _run(store, settings=_settings(weather_forecast_full_resync_hours=0))
    assert "since" not in seen[0].url.params
    assert metadata["resync_reason"] == "delta_disabled"


async def test_full_resync_run_config_forces_a_full_pull(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(
        monkeypatch, lambda _r: httpx.Response(200, json=_page([_group("a", "p", W0)]))
    )
    store = _Store(_current(), [_stored("a", "p", W0)])
    metadata = await _run(store, full_resync=True)
    assert "since" not in seen[0].url.params
    assert metadata["resync_reason"] == "requested"


async def test_pages_that_disagree_on_next_since_are_a_contract_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = {
        None: _page([_group("a", "p", W1)], has_more=True, next_cursor="c2"),
        "c2": _page([_group("b", "p", W1)], next_since=NOW.isoformat()),
    }
    _install(monkeypatch, lambda r: httpx.Response(200, json=pages[r.url.params.get("cursor")]))
    with pytest.raises(WeatherExportContractError, match="next_since"):
        await fetch_weather_forecasts(_settings(), "short", since=W0)


async def test_delta_request_carries_since_on_every_page(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {
        None: _page([_group("a", "p", W1)], has_more=True, next_cursor="c2"),
        "c2": _page([_group("b", "p", W1)]),
    }
    seen = _install(
        monkeypatch, lambda r: httpx.Response(200, json=pages[r.url.params.get("cursor")])
    )
    fetch = await fetch_weather_forecasts(_settings(), "short", since=W0)
    assert [datetime.fromisoformat(r.url.params["since"]) for r in seen] == [W0, W0]
    assert fetch.next_since == W1


def test_forecast_locks_expire_before_their_next_tick() -> None:
    # 전량 재동기화(odroid eMMC cold 단기 약 1,174초·외부 약 674초)가 run 상한 안에 들게 단기·외부
    # 상한을 올렸다. lock TTL(상한 + 취소 유예)은 다음 발화 전에 풀려야 한다.
    intervals = {
        DATASET_FORECAST_SHORT: 3 * 3_600,
        DATASET_FORECAST_EXTERNAL: 3 * 3_600,
        DATASET_FORECAST_ULTRA_SHORT: 3_600,
    }
    for dataset, interval in intervals.items():
        spec = _spec(dataset)
        assert weather_lock_ttl_seconds(spec) < interval
    assert _spec(DATASET_FORECAST_SHORT).max_runtime_seconds >= 3_000
    assert _spec(DATASET_FORECAST_EXTERNAL).max_runtime_seconds >= 2_400


async def test_delta_503_keeps_the_generation_and_cursor_and_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # weather는 새 since의 직전 snapshot이 없어 503이다. 전량이었다면 직전 전량 snapshot(이미 병합한
    # 것 이하)을 받았을 것이라 바꿀 것이 없다 — run은 실패하지 않는다(리뷰 M1).
    def unavailable(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503, json={"code": "EXPORT_NOT_READY"}, headers={"retry-after": "999"}
        )

    seen = _install(monkeypatch, unavailable)
    store = _Store(_current(), [_stored("a", "p", W0)])
    metadata = await _run(store)
    assert all("since" in r.url.params for r in seen)
    assert store.swapped == []
    assert metadata["unchanged"] == "delta_unavailable"
    assert metadata["generation"] == "g-base"


async def test_full_after_a_refused_delta_sends_no_etag(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(
        monkeypatch,
        _since_then_full(lambda _r: httpx.Response(422, json={"code": "EXPORT_CURSOR_INVALID"})),
    )
    store = _Store(_current(source_etag='W/"old"'), [_stored("a", "p", W0)])
    await _run(store)
    assert "if-none-match" not in seen[1].headers
    assert store.swapped[0]["sync_mode"] == "full"

# -- ADR-122 개정: weather membership digest·clock epoch ---------------------------------

EPOCH = "pg:" + "a" * 32
OTHER_EPOCH = "pg:" + "b" * 32


def _digest_of(*rows: tuple[str, str, datetime]) -> str:
    return forecast_membership_digest({(loc, prov): at for loc, prov, at in rows})


async def test_full_records_membership_verification_and_epoch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    digest = _digest_of(("a", "p", W0))
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_page(
        [_group("a", "p", W0)], membership_digest=digest, clock_epoch=EPOCH,
    )))
    store = _Store(None, [])
    metadata = await _run(store)
    (swap,) = store.swapped
    assert swap["members"] == {("a", "p"): W0}
    assert swap["membership_verified"] is True
    assert swap["clock_epoch"] == EPOCH
    assert metadata["membership_verified"] == "1"


async def test_full_with_unseen_manifest_rows_is_unverifiable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # omitted_expired를 내지 않는 weather가 미래 시각이 없는 (b, p)를 뺐다(stale 페이지)
    # — 재현할 수 없다.
    digest = _digest_of(("a", "p", W0), ("b", "p", W0))
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_page(
        [_group("a", "p", W0)], membership_digest=digest, source_status="stale",
    )))
    store = _Store(None, [])
    await _run(store)
    assert store.swapped[0]["membership_verified"] is False


@pytest.mark.parametrize(
    "meta",
    [
        {"source_status": "ok"},  # 뺀 행이 없는데 다르다
        {"source_status": "stale", "omitted_expired": []},  # 뺀 행을 알렸는데도 다르다
    ],
)
async def test_full_mismatch_that_cannot_be_omissions_stays_unknown(
    monkeypatch: pytest.MonkeyPatch, meta: dict[str, Any]
) -> None:
    # 정의·계약 어긋남을 "검증 불가"로 두면 검사가 조용히 꺼진다 — 모름(None)으로 둔다(리뷰 M1).
    digest = _digest_of(("a", "p", W0), ("b", "p", W0))
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_page(
        [_group("a", "p", W0)], membership_digest=digest, **meta,
    )))
    store = _Store(None, [])
    await _run(store)
    assert store.swapped[0]["membership_verified"] is None


async def test_unknown_digest_or_epoch_format_is_treated_as_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_page(
        [_group("a", "p", W0)], membership_digest="blake3:zz", clock_epoch="mysql:1",
    )))
    store = _Store(None, [])
    await _run(store)
    (swap,) = store.swapped
    assert swap["membership_verified"] is None
    assert swap["clock_epoch"] is None


async def test_delta_whose_membership_matches_is_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    later = W0 + timedelta(minutes=30)
    old = W0 - timedelta(hours=1)
    digest = _digest_of(("a", "p", old), ("b", "p", later))
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_page(
        [_group("b", "p", later)], membership_digest=digest, clock_epoch=EPOCH,
    )))
    store = _Store(
        _current(membership_verified=True, clock_epoch=EPOCH), [_stored("a", "p", old)]
    )
    metadata = await _run(store)
    (swap,) = store.swapped
    assert swap["sync_mode"] == "delta"
    assert swap["membership_verified"] is True
    assert swap["members"] == {("a", "p"): old, ("b", "p"): later}
    assert metadata["membership_verified"] == "1"


def _delta_then_full(
    delta_meta: dict[str, Any],
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        if "since" in request.url.params:
            return httpx.Response(200, json=_page([], **delta_meta))
        return httpx.Response(200, json=_page([_group("a", "p", W1)], **delta_meta))

    return handler


async def test_membership_mismatch_on_a_verified_chain_is_a_full_resync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # weather manifest에서 (a, p)가 빠졌다(만료·비활성화) — 증분에는 흔적이 없다.
    gone = _digest_of(("z", "p", W1))
    seen = _install(monkeypatch, _delta_then_full({"membership_digest": gone}))
    store = _Store(_current(membership_verified=True), [_stored("a", "p", W0)])
    metadata = await _run(store)
    assert ["since" in r.url.params for r in seen] == [True, False]
    assert metadata["resync_reason"] == "membership_mismatch"
    assert store.swapped[0]["sync_mode"] == "full"


async def test_membership_mismatch_on_an_unknown_chain_is_a_full_resync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _install(monkeypatch, _delta_then_full({"membership_digest": _digest_of()}))
    store = _Store(_current(membership_verified=None), [_stored("a", "p", W0)])
    metadata = await _run(store)
    assert len(seen) == 2
    assert metadata["resync_reason"] == "membership_mismatch"


async def test_unverifiable_chain_keeps_taking_deltas(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(monkeypatch, _delta_then_full({"membership_digest": _digest_of()}))
    store = _Store(_current(membership_verified=False), [_stored("a", "p", W0)])
    metadata = await _run(store)
    assert len(seen) == 1
    assert metadata["sync_mode"] == "delta"
    assert store.swapped[0]["membership_verified"] is False


@pytest.mark.parametrize("stored", [OTHER_EPOCH, None])
async def test_changed_or_unknown_clock_epoch_is_a_full_resync(
    monkeypatch: pytest.MonkeyPatch, stored: str | None
) -> None:
    seen = _install(monkeypatch, _delta_then_full({"clock_epoch": EPOCH}))
    store = _Store(_current(clock_epoch=stored), [_stored("a", "p", W0)])
    metadata = await _run(store)
    assert len(seen) == 2
    assert metadata["resync_reason"] == "clock_epoch_changed"
    assert store.swapped[0]["clock_epoch"] == EPOCH


async def test_absent_membership_fields_keep_the_previous_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_page([])))
    store = _Store(_current(clock_epoch=EPOCH, membership_verified=True), [_stored("a", "p", W0)])
    metadata = await _run(store)
    (swap,) = store.swapped
    assert swap["sync_mode"] == "delta"
    assert swap["membership_verified"] is None
    assert swap["clock_epoch"] == EPOCH  # 응답에 없으면 저장된 epoch를 잇는다
    assert metadata["membership_verified"] == ""


async def test_base_members_that_do_not_match_meta_force_a_full_pull(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, _delta_then_full({}))
    store = _Store(_current(member_count=3), [_stored("a", "p", W0)])
    metadata = await _run(store)
    assert metadata["resync_reason"] == "base_count_mismatch"


def test_plan_needs_a_membership_ledger() -> None:
    plan = forecast_sync_plan(
        _current(member_count=None), now=NOW, full_resync_hours=24.0,
        allow_shrink=False, full_resync=False,
    )
    assert (plan.since, plan.reason) == (None, "no_cursor")


def _member(location_id: str, provider: str, at: datetime) -> dict[str, Any]:
    return {"location_id": location_id, "provider": provider, "published_at": at.isoformat()}


async def test_full_counts_omitted_expired_as_value_less_members(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    digest = _digest_of(("a", "p", W0), ("b", "p", W0))
    pages = {
        None: _page([_group("a", "p", W0)], has_more=True, next_cursor="c2",
                    membership_digest=digest, omitted_expired=[]),
        "c2": _page([], membership_digest=digest, omitted_expired=[_member("b", "p", W0)]),
    }
    _install(monkeypatch, lambda r: httpx.Response(200, json=pages[r.url.params.get("cursor")]))
    store = _Store(None, [])
    await _run(store)
    (swap,) = store.swapped
    assert swap["members"] == {("a", "p"): W0, ("b", "p"): W0}
    assert swap["membership_verified"] is True
    assert len(swap["items"]) == 1


async def test_delta_omitted_expired_drops_the_stale_group(monkeypatch: pytest.MonkeyPatch) -> None:
    later = W0 + timedelta(minutes=30)
    digest = _digest_of(("a", "p", later))
    _install(monkeypatch, lambda _r: httpx.Response(200, json=_page(
        [], membership_digest=digest, omitted_expired=[_member("a", "p", later)],
    )))
    store = _Store(_current(membership_verified=True), [_stored("a", "p", W0 - timedelta(hours=1))])
    metadata = await _run(store)
    (swap,) = store.swapped
    assert swap["sync_mode"] == "delta"
    assert swap["items"] == []
    assert swap["members"] == {("a", "p"): later}
    assert swap["membership_verified"] is True
    assert metadata["expired_groups"] == 1


async def test_pages_that_disagree_on_omitted_expired_presence_are_a_contract_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = {
        None: _page([_group("a", "p", W1)], has_more=True, next_cursor="c2", omitted_expired=[]),
        "c2": _page([_group("b", "p", W1)]),
    }
    _install(monkeypatch, lambda r: httpx.Response(200, json=pages[r.url.params.get("cursor")]))
    with pytest.raises(WeatherExportContractError, match="omitted_expired"):
        await fetch_weather_forecasts(_settings(), "short", since=W0)

async def test_forecast_pages_use_the_forecast_page_size(monkeypatch: pytest.MonkeyPatch) -> None:
    # 2026-11-11 운영: 단기 전량은 위치 약 1,450곳이 limit 2,000 페이지 하나에 들어, 그 요청 하나가
    # odroid eMMC에서 artifact 전부(약 1,174초)를 읽다가 read timeout(300초)에 끊겼다. 예보는 작은
    # 페이지로 나눠 요청마다 timeout 안에 들게 한다.
    seen = _install(monkeypatch, lambda _r: httpx.Response(200, json=_page([])))
    await fetch_weather_forecasts(
        _settings(kor_travel_weather_page_size=2_000), "short", since=W0
    )
    await fetch_weather_forecasts(
        _settings(kor_travel_weather_forecast_page_size=50), "short"
    )
    assert seen[0].url.params["limit"] == "200"
    assert seen[1].url.params["limit"] == "50"


def test_ultra_short_ceiling_fits_a_contended_delta() -> None:
    # 2026-11-11 운영: 초단기 증분이 weather 경합(artifact turnstile) 아래 580초,
    # 한 번은 600초 상한에서 잘렸다(506901ae). 매시 발화 간격 안에서 lock TTL이 풀리는 한 늘린다.
    spec = _spec(DATASET_FORECAST_ULTRA_SHORT)
    assert spec.max_runtime_seconds >= 1_800
    assert weather_lock_ttl_seconds(spec) < 3_600

# -- 만료된 서비스 세대와 거부된 전량 (2026-12-09→12-12 사고) -------------------------------
#
# 운영: 24시간 주기 전량이 거부되면 full_synced_at이 전진하지 않아 매 tick이 다시 전량 → 거부였고
# 증분도 멈췄다. 그동안 옛 세대(예보 시각이 다 지난)를 59시간 서비스했다. weather export는 24시간
# 넘게 묵은 위치를 빼므로 weather가 느린 동안 전량은 정상적으로 줄어든다.

SHORT_GUARD = DATASET_FORECAST_SHORT.guard
HISTORY = 600
"""사고 전 전량 크기(시험용). 단기 거부 기준 65% → 390곳, 절대 하한 250곳."""


def test_plan_backs_off_only_the_periodic_full_after_a_refusal() -> None:
    def plan(current: GenerationMeta, refused_at: datetime | None) -> tuple[datetime | None, str]:
        # _current()의 loaded_at은 W0(3시간 전)이다.
        result = forecast_sync_plan(
            current,
            now=NOW,
            full_resync_hours=24.0,
            allow_shrink=False,
            full_resync=False,
            full_refused_at=refused_at,
        )
        return result.since, result.reason

    due = _current(full_synced_at=NOW - timedelta(hours=59))
    assert plan(due, None) == (None, "periodic")
    # 방금 거부됐다 — 전량은 1시간 미루고 증분 사슬을 잇는다.
    assert plan(due, NOW - timedelta(minutes=5)) == (W0, "full_backoff")
    retry = weather_state.FULL_REFUSED_RETRY
    after_delta = replace(due, loaded_at=NOW - timedelta(minutes=10))
    # 재시도 간격이 지났고 그 사이 증분이 교체했다 — 다시 전량을 해 본다(같은 tick이 몇 초 일러도).
    assert plan(after_delta, NOW - retry) == (None, "periodic")
    assert plan(after_delta, NOW - retry + timedelta(seconds=30)) == (None, "periodic")
    assert plan(after_delta, NOW - timedelta(minutes=30)) == (W0, "full_backoff")
    # 간격은 지났지만 거부 뒤 증분 교체가 아직 없다(발화 간격 3시간) — 증분을 먼저 한다.
    assert plan(due, NOW - timedelta(hours=3)) == (W0, "full_backoff")
    # 증분이 계속 교체하지 못해도 최대 유예(6시간) 뒤에는 전량을 해 본다.
    assert plan(due, NOW - weather_state.FULL_REFUSED_MAX_DEFER) == (None, "periodic")
    # 미래의 거부 시각(시계 이상)은 믿지 않는다.
    assert plan(due, NOW + timedelta(hours=2)) == (None, "periodic")
    # 주기 전이면 표지와 상관없이 증분이다.
    assert plan(_current(), NOW - timedelta(minutes=5)) == (W0, "delta")
    # 증분을 쓸 수 없는 이유(cursor 없음·운영자 요청)는 미루지 않는다.
    assert plan(_current(sync_cursor=None), NOW) == (None, "no_cursor")
    requested = forecast_sync_plan(
        due, now=NOW, full_resync_hours=24.0, allow_shrink=False, full_resync=True,
        full_refused_at=NOW,
    )
    assert requested.reason == "requested"


def test_guard_never_takes_a_full_worse_than_the_valid_served_set() -> None:
    from kortravelmap.infra.valkey_state import effective_shrink_floor, evaluate_shrink_guard

    recent = [HISTORY] * 6
    # 서비스 세대의 유효 위치가 기준(390) 이상이면 기준 그대로 — 깨진 상류의 작은 집합은 거부한다.
    assert effective_shrink_floor(recent, SHORT_GUARD, HISTORY) == 390
    assert evaluate_shrink_guard(recent, 300, SHORT_GUARD, served_valid_count=HISTORY) is not None
    assert evaluate_shrink_guard(recent, 390, SHORT_GUARD, served_valid_count=HISTORY) is None
    # 유효 위치가 300곳뿐이면 300곳 이상은 받는다(지금보다 나빠지지 않는다), 하한 250곳은 남는다.
    assert effective_shrink_floor(recent, SHORT_GUARD, 300) == 300
    assert evaluate_shrink_guard(recent, 300, SHORT_GUARD, served_valid_count=300) is None
    assert evaluate_shrink_guard(recent, 299, SHORT_GUARD, served_valid_count=300) is not None
    # 다 만료(0곳): 절대 하한만 — 0건·하한 미만은 여전히 거부한다.
    assert effective_shrink_floor(recent, SHORT_GUARD, 0) == 250
    assert evaluate_shrink_guard(recent, 260, SHORT_GUARD, served_valid_count=0) is None
    assert evaluate_shrink_guard(recent, 0, SHORT_GUARD, served_valid_count=0) is not None
    # 모르면(None) 예전 그대로다.
    assert evaluate_shrink_guard(recent, 300, SHORT_GUARD) is not None


def test_review_p1_cases_are_refused() -> None:
    """적대 리뷰 2026-12-12 P1: max_age를 넘었지만 위치가 유효한 세대 뒤의 빈 외부 전량·작은 단기
    전량은 거부한다(n150 실측 `recent_counts`)."""
    from kortravelmap.infra.valkey_state import evaluate_shrink_guard

    external = [385, 314, 362, 369, 377, 386]
    ext_guard = DATASET_FORECAST_EXTERNAL.guard
    assert evaluate_shrink_guard(external, 0, ext_guard, served_valid_count=385) is not None
    assert evaluate_shrink_guard(external, 0, ext_guard, served_valid_count=40) is not None
    assert evaluate_shrink_guard(external, 0, ext_guard, served_valid_count=0) is not None
    short = [924, 955, 982, 1126, 1353, 1140]
    assert evaluate_shrink_guard(short, 260, SHORT_GUARD, served_valid_count=1013) is not None
    # 증분이 지난 시각을 떼어 600곳(모두 유효)만 서비스 중이면 그보다 큰 전량 800곳은 받는다.
    assert evaluate_shrink_guard(short, 800, SHORT_GUARD, served_valid_count=600) is None


def _stored_at(
    location_id: str, published_at: datetime, target_at: datetime, style: str = "short"
) -> StateItem:
    state = WeatherForecastState(
        feature_id=weather_location_feature_id(location_id),
        location_id=location_id,
        forecast_style=style,
        groups=[
            WeatherForecastGroupState(
                provider="kma",
                known_at=published_at,
                published_at=published_at,
                target_at=[target_at],
                metrics={"TMP": [3.0]},
            )
        ],
    )
    return StateItem(id=state.feature_id, value=state.model_dump_json())


def _groups(
    count: int, published_at: datetime, prefix: str = "loc", style: str = "short"
) -> list[dict[str, Any]]:
    return [
        {**_group(f"{prefix}{index:04d}", "kma", published_at), "forecast_style": style}
        for index in range(count)
    ]


def _weather(
    full: list[dict[str, Any]], delta: list[dict[str, Any]] | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    """전량·증분을 200곳씩 페이지로 낸다(예보 페이지 상한)."""

    def handler(request: httpx.Request) -> httpx.Response:
        rows = delta if "since" in request.url.params else full
        assert rows is not None, "이 시험은 증분을 요청하지 않아야 한다"
        start = int(request.url.params.get("cursor") or 0)
        chunk = rows[start : start + 200]
        more = start + 200 < len(rows)
        return httpx.Response(
            200,
            json=_page(chunk, has_more=more, next_cursor=str(start + 200) if more else None),
        )

    return handler


class _GuardedStore(_Store):
    """거부 기준(D4)을 실제 함수로 판정하고 교체하면 지금 세대를 바꾸는 가짜 저장소."""

    def __init__(
        self, current: GenerationMeta, items: list[StateItem], recent: list[int]
    ) -> None:
        super().__init__(current, items)
        self.recent = list(recent)

    async def swap(self, dataset: str, items: list[StateItem], **kwargs: Any) -> SwapResult:
        from kortravelmap.infra.valkey_state import (
            StateSwapRefused,
            effective_shrink_floor,
            evaluate_shrink_guard,
        )

        self.swapped.append({"dataset": dataset, "items": items, **kwargs})
        served = kwargs.get("served_valid_count")
        floor = effective_shrink_floor(self.recent, kwargs["guard"], served)
        if kwargs["apply_guard"]:
            reason = evaluate_shrink_guard(
                self.recent, len(items), kwargs["guard"],
                allow_shrink=kwargs["allow_shrink"], served_valid_count=served,
            )
            if reason is not None:
                raise StateSwapRefused(
                    reason, baseline=max(self.recent), new_count=len(items),
                    effective_floor=floor, served_valid_count=served,
                )
            self.recent = [len(items), *self.recent][:6]
        assert self.current is not None
        self.current = replace(
            self.current,
            generation=f"g-{len(self.swapped)}",
            count=len(items),
            loaded_at=kwargs["loaded_at"],
            sync_mode=kwargs["sync_mode"],
            sync_cursor=kwargs["sync_cursor"],
            full_synced_at=kwargs["full_synced_at"],
            member_count=len(kwargs["members"] or {}),
        )
        self.items = {item.id: item.value.encode() for item in items}
        self.members = dict(kwargs["members"] or {})
        return SwapResult(
            meta=self.current,
            previous_generation="g-prev",
            baseline=max(self.recent),
            effective_floor=floor,
        )


def _served(
    *,
    age: timedelta,
    valid: int,
    expired: int,
    full_age: timedelta | None = None,
    recent: list[int] | None = None,
    style: str = "short",
    valid_for: timedelta = timedelta(hours=6),
) -> _GuardedStore:
    """나이 ``age``의 서비스 세대 — 미래 시각이 남은 위치 ``valid``곳 + 다 지난 위치 ``expired``곳.

    사슬의 마지막 전량은 ``full_age`` 전이다(기본 ``age``와 25시간 중 긴 쪽 — 주기 전량 차례).
    """
    loaded = NOW - age
    full_at = NOW - (full_age if full_age is not None else max(age, timedelta(hours=25)))
    items = [
        _stored_at(f"loc{i:04d}", loaded, NOW + valid_for, style) for i in range(valid)
    ]
    items += [
        _stored_at(f"old{i:04d}", loaded, NOW - timedelta(hours=1), style)
        for i in range(expired)
    ]
    current = _current(
        count=len(items),
        loaded_at=loaded,
        source_collected_at=loaded,
        sync_cursor=W0,
        full_synced_at=full_at,
        member_count=len(items),
    )
    return _GuardedStore(current, items, recent if recent is not None else [HISTORY] * 6)


async def _short(
    store: _Store, dataset: Any = DATASET_FORECAST_SHORT, **kwargs: Any
) -> dict[str, Any]:
    return await load_weather_state(
        _spec(dataset),
        settings=_settings(kor_travel_weather_page_size=2_000),
        run_id="run-d",
        allow_shrink=kwargs.pop("allow_shrink", False),
        store=cast(ValkeyStateStore, store),
        **kwargs,
    )


async def test_slowdown_full_is_refused_while_the_served_set_is_still_valid_and_deltas_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """12-09 오후: weather가 느려져 전량이 300곳으로 줄었다. 서비스 세대(증분이 1시간 전에 교체,
    시각이 남음)는 아직 유효하니 거부한다(보호 의도 유지). 다음 tick은 전량을 되풀이하지 않고 증분을
    잇는다."""
    _install(monkeypatch, _weather(_groups(300, W1), delta=_groups(40, W1, prefix="new")))
    store = _served(age=timedelta(hours=1), valid=HISTORY, expired=0)

    refused = await _short(store)
    assert refused["skipped"] == "refused"
    assert refused["effective_floor"] == 390
    assert refused["served_valid_count_at_refusal"] == HISTORY
    assert refused["served_forecast_expired"] is False
    assert len(store.marked) == 1  # 전량 재시도는 1시간 뒤(그 사이 증분 하나 이상)
    assert store.marked[0][1] == int(weather_state.FULL_REFUSED_MAX_DEFER.total_seconds())
    assert refused["full_retry_not_before"]

    flowed = await _short(store)
    assert flowed["sync_mode"] == "delta"
    assert flowed["sync_plan"] == "full_backoff"
    assert flowed["count"] == HISTORY + 40
    assert flowed["served_forecast_coverage_low"] is False
    assert flowed["stale_alert"] is False
    # 증분은 전량 시각을 전진시키지 않는다 — 1시간 뒤 전량을 다시 해 본다.
    assert store.current is not None
    assert store.current.full_synced_at == NOW - timedelta(hours=25)


async def test_stale_but_valid_short_set_keeps_the_floor_and_alerts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """적대 리뷰 P1: max_age(단기 12시간)를 넘겨 교체되지 않았지만 위치는 3일 유효한 세대(1013곳)
    뒤의 260곳 전량은 거부한다. 묵은 세대라는 것은 경보로만 드러낸다."""
    short = [924, 955, 982, 1126, 1353, 1140]
    _install(monkeypatch, _weather(_groups(260, W1)))
    store = _served(
        age=timedelta(hours=12, minutes=30), valid=1013, expired=0, recent=short,
        valid_for=timedelta(days=2),
    )
    refused = await _short(store)
    assert refused["skipped"] == "refused"
    assert refused["effective_floor"] == 880  # ceil(1353 × 65%), 유효 1013곳 이상
    assert store.swapped[0]["served_valid_count"] == 1013
    assert refused["served_forecast_expired"] is True  # max_age 초과 — 경보
    assert refused["stale_alert"] is True


async def test_empty_external_full_after_a_stale_but_valid_set_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """적대 리뷰 P1: 12.5시간 끊긴 뒤(위치는 5일 유효) 빈 외부 전량은 거부한다 — 외부도 절대 하한
    200곳이 있다."""
    external = [385, 314, 362, 369, 377, 386]
    _install(monkeypatch, _weather([]))
    store = _served(
        age=timedelta(hours=12, minutes=30), valid=385, expired=0, recent=external,
        style="external", valid_for=timedelta(days=4),
    )
    refused = await _short(store, DATASET_FORECAST_EXTERNAL)
    assert refused["skipped"] == "refused"
    assert refused["new_count"] == 0
    assert store.current is not None
    assert store.current.generation == "g-base"


async def test_expired_served_set_accepts_a_shrunk_full_and_flags_low_coverage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """12-11: 서비스 세대는 59시간 묵어 다 만료됐다. 전량 300곳(옛 기준 390곳 미만, 하한 250곳
    이상)을 받아들인다 — 만료된 세대를 지키는 것보다 낫다. 평소보다 적다는 것은 metadata로 남기되
    절대 하한 위라 run을 빨갛게 하지 않는다."""
    _install(monkeypatch, _weather(_groups(300, W1)))
    store = _served(age=timedelta(hours=59), valid=0, expired=HISTORY)

    metadata = await _short(store)
    assert metadata["sync_mode"] == "full"
    assert metadata["count"] == 300
    (swap,) = store.swapped
    assert swap["served_valid_count"] == 0
    assert metadata["effective_floor"] == 250
    assert metadata["replaced_served_expired"] is True
    assert metadata["served_forecast_expired"] is False  # 새 세대는 유효하다
    assert metadata["served_forecast_coverage_low"] is True  # 300 < 600 × 65%
    assert metadata["stale_alert"] is False
    assert "served_alert_reason" not in metadata
    weather_state.raise_if_stale(metadata)


@pytest.mark.parametrize(("offered", "accepted"), [(200, False), (299, False), (320, True)])
async def test_partly_expired_served_set_requires_no_worse_than_its_valid_part(
    monkeypatch: pytest.MonkeyPatch, offered: int, accepted: bool
) -> None:
    """서비스 세대 600곳 중 300곳만 유효 — 300곳 이상이면 받는다(옛 기준 390곳 미만이라도). 하한
    250곳·유효 300곳 미만은 거부한다."""
    _install(monkeypatch, _weather(_groups(offered, W1)))
    store = _served(age=timedelta(hours=6), valid=300, expired=300)
    metadata = await _short(store)
    assert ("skipped" not in metadata) is accepted
    assert metadata["effective_floor"] == 300


async def test_unreadable_or_mismatched_served_set_does_not_lower_the_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """읽은 값 수가 meta와 다르면(교체 뒤 grace가 지난 세대 등) 유효 수를 모른다 — 기준 그대로."""
    _install(monkeypatch, _weather(_groups(300, W1)))
    store = _served(age=timedelta(hours=59), valid=0, expired=HISTORY)
    assert store.current is not None
    store.current = replace(store.current, count=HISTORY + 5)
    refused = await _short(store)
    assert refused["skipped"] == "refused"
    assert store.swapped[0]["served_valid_count"] is None
    assert refused["effective_floor"] == 390


async def test_operator_allow_shrink_run_is_not_marked_red(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """운영자가 allow_shrink로 받아들인 작은 세대(하한 아래)는 metadata만 남기고 빨갛게 하지
    않는다."""
    _install(monkeypatch, _weather(_groups(100, W1)))
    store = _served(age=timedelta(hours=1), valid=HISTORY, expired=0)
    metadata = await _short(store, allow_shrink=True)
    assert metadata["count"] == 100
    assert store.swapped[0]["allow_shrink"] is True
    assert metadata["served_valid_count"] == 100
    assert metadata["stale_alert"] is False
    assert "served_alert_reason" not in metadata


async def test_zero_upstream_is_refused_and_serving_an_expired_set_is_an_alert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """12-11 밤: weather가 0곳을 낸다. 0건은 여전히 거부하고, 만료된 세대를 서비스하는 중이라고
    분명히 알린다(metadata·run 실패 문구)."""
    _install(monkeypatch, _weather([], delta=[]))
    store = _served(age=timedelta(hours=59), valid=0, expired=HISTORY)

    refused = await _short(store)
    assert refused["skipped"] == "refused"
    assert refused["new_count"] == 0
    assert refused["served_forecast_expired"] is True
    assert refused["served_valid_count"] == 0
    assert refused["served_count"] == HISTORY
    assert refused["stale_alert"] is True
    assert refused["served_alert_reason"] == "served_forecast_expired"
    with pytest.raises(weather_state.Failure, match="서비스 예보 세대가 만료됐다"):
        weather_state.raise_if_stale(refused)

    # 다음 tick은 증분 — 빈 증분이 지난 시각을 떼어 만료된 위치를 서비스하지 않는다(빈 세대).
    emptied = await _short(store)
    assert emptied["sync_plan"] == "full_backoff"
    assert emptied["count"] == 0
    assert emptied["expired_groups"] == HISTORY
    assert emptied["served_forecast_coverage_low"] is True
    assert emptied["stale_alert"] is True
    assert emptied["served_alert_reason"] == "served_forecast_below_min"
    with pytest.raises(weather_state.Failure, match="절대 하한 아래"):
        weather_state.raise_if_stale(emptied)


async def test_recovery_full_after_the_backoff_restores_the_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """12-12: weather가 회복했다. 거부 뒤 증분이 이어 온 세대(30분 전 교체, 남은 위치 100곳 — 하한
    아래)에서 재시도 간격 뒤 전량이 평소 크기로 받아들여지고 경고가 풀린다."""
    _install(monkeypatch, _weather(_groups(HISTORY, W1)))
    store = _served(
        age=timedelta(minutes=30), valid=100, expired=0, full_age=timedelta(hours=59)
    )
    store.refused_at = NOW - weather_state.FULL_REFUSED_RETRY - timedelta(minutes=1)

    metadata = await _short(store)
    assert metadata["sync_mode"] == "full"
    assert metadata["resync_reason"] == "periodic"
    assert metadata["count"] == HISTORY
    assert metadata["served_forecast_coverage_low"] is False
    assert metadata["stale_alert"] is False
    assert store.current is not None
    assert store.current.full_synced_at is not None
    assert store.current.full_synced_at > NOW - timedelta(minutes=5)
    # 그 뒤로는 평소 증분이다.
    _install(monkeypatch, _weather(_groups(HISTORY, W1), delta=[]))
    assert (await _short(store))["sync_plan"] == "delta"


def test_coverage_low_uses_the_guard_ceiling_and_window_degradation_is_counted() -> None:
    """후속(#1652 리뷰 P2): coverage_low는 거부 판정과 같은 ceil, 축소 전량이 창에 남은 동안
    표지."""
    from kortravelmap.infra.valkey_state import effective_shrink_floor

    def health(valid: int, recent: list[int]) -> weather_state.ForecastServedHealth:
        return weather_state.ForecastServedHealth(
            count=valid, valid=valid, age_seconds=0.0, max_age_seconds=3600.0,
            recent_max=max(recent), recent_counts=tuple(recent),
        )

    recent = [601] * 6
    floor = effective_shrink_floor(recent, SHORT_GUARD)
    assert floor == 391  # ceil(601 × 65%)
    assert health(floor, recent).coverage_low(SHORT_GUARD) is False
    assert health(floor - 1, recent).coverage_low(SHORT_GUARD) is True
    # 축소 전량(300)이 창에 남아 있는 동안은 표지가 남는다.
    degraded = [300, 300, HISTORY, HISTORY, HISTORY, HISTORY]
    assert health(300, degraded).recent_below_ratio(SHORT_GUARD) == 2
    assert health(300, degraded).metadata(SHORT_GUARD)["recent_fulls_below_ratio"] == 2
    # 큰 전량이 창에서 다 밀려나면 축소된 크기가 새 기준이다 — 그 뒤는 절대 하한만 지킨다.
    assert health(300, [300] * 6).recent_below_ratio(SHORT_GUARD) == 0


async def test_accepted_shrunk_full_leaves_a_window_degradation_signal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, _weather(_groups(300, W1)))
    store = _served(age=timedelta(hours=59), valid=0, expired=HISTORY)
    metadata = await _short(store)
    assert metadata["count"] == 300
    assert metadata["recent_fulls_below_ratio"] == 1  # [300, 600 × 5]
