"""휴게소 유가 ↔ 휴게소 연결 비율 관측(ADR-136) — 적재가 비율을 세대 meta·run metadata에 남기고,
하한 미만이면 빨간 run(재시도 없음)으로 끝나는가.

입력은 운영 export(2026-12-02)에서 고른 실제 행(``tests/unit/golden/kor-travel-transport/
rest-area-fuel-link-20261202.json``)이다. Valkey 없이 가짜 저장소로 잰다.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from dagster import Failure
from kortravelmap.infra.valkey_state import (
    GenerationMeta,
    GenerationSweep,
    JoinCounts,
    StateNotLoaded,
    SwapResult,
    ValkeyStateStore,
)
from kortravelmap.providers import kor_travel_transport as transport
from kortravelmap.providers.kor_travel_transport_state import (
    DATASET_REST_AREA_FUEL_PRICES,
    DATASET_REST_AREAS,
    rest_area_fuel_price_lookup_keys,
    rest_area_fuel_price_state,
    rest_area_state_build,
    rest_area_states,
    to_state_item,
)
from kortravelmap.settings import KorTravelMapSettings

from kortravelmap.dagster.definitions import defs
from kortravelmap.dagster.provider_fetchers import TransportExportUnchanged
from kortravelmap.dagster.transport_state import (
    TRANSPORT_STATE_SPECS,
    TransportStateJobSpec,
    load_transport_state,
    raise_if_identity_quarantined,
    raise_if_join_below,
    report_transport_state_failure,
    transport_state_failure_sensor,
)

_FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "tests"
    / "unit"
    / "golden"
    / "kor-travel-transport"
    / "rest-area-fuel-link-20261202.json"
)
_DATA: dict[str, Any] = json.loads(_FIXTURE.read_text(encoding="utf-8"))
_SPEC: TransportStateJobSpec = next(
    spec for spec in TRANSPORT_STATE_SPECS if spec.dataset is DATASET_REST_AREA_FUEL_PRICES
)
_COLLECTED = datetime(2026, 12, 2, 7, 26, tzinfo=UTC)


def _area_values() -> dict[str, str]:
    areas = [transport.parse_rest_area(row) for row in _DATA["rest-areas"]]
    foods = [transport.parse_rest_area_food(row) for row in _DATA["rest-area-food"]]
    return {state.feature_id: state.model_dump_json() for state in rest_area_states(areas, foods)}


def _price_items() -> list[Any]:
    items = []
    for row in _DATA["rest-area-fuel-prices"]:
        value = rest_area_fuel_price_state(transport.parse_rest_area_fuel_price(row))
        items.append(to_state_item(value, lookup_keys=rest_area_fuel_price_lookup_keys(value)))
    return items


def _meta(dataset: str, *, loaded_ago: timedelta = timedelta(hours=1)) -> GenerationMeta:
    loaded = datetime.now(UTC) - loaded_ago
    return GenerationMeta(
        dataset=dataset, generation=f"g-{dataset}", count=1, geo_count=0, lookup_count=0,
        duplicates=0, source_collected_at=loaded, loaded_at=loaded, run_id=None,
        guard_override=False, full_synced_at=loaded,
    )


class _Store:
    def __init__(
        self,
        *,
        areas: dict[str, str] | None,
        served_prices: bool = False,
        served_join: JoinCounts | None = None,
    ) -> None:
        self.metas: dict[str, GenerationMeta] = {}
        self.items: dict[str, dict[str, str]] = {}
        if areas is not None:
            self.metas[DATASET_REST_AREAS.name] = _meta(DATASET_REST_AREAS.name)
            self.items[DATASET_REST_AREAS.name] = areas
        if served_prices:
            self.metas[_SPEC.dataset.name] = replace(
                _meta(_SPEC.dataset.name), join=served_join
            )
            self.items[_SPEC.dataset.name] = {
                item.id: item.value for item in _price_items()
            }
        self.swap_join: JoinCounts | None = None
        self.touched_join: JoinCounts | None = None

    async def current_meta(self, dataset: str) -> GenerationMeta:
        if dataset not in self.metas:
            raise StateNotLoaded(dataset)
        return self.metas[dataset]

    async def generation_items(self, dataset: str, generation: str) -> dict[str, bytes]:
        assert generation == self.metas[dataset].generation
        return {key: value.encode() for key, value in self.items[dataset].items()}

    @asynccontextmanager
    async def load_lock(self, _dataset: str, *, ttl_seconds: int) -> AsyncIterator[bool]:
        yield True

    async def touch_checked(self, dataset: str, generation: str, checked_at: datetime) -> bool:
        return True

    async def touch_join(self, dataset: str, generation: str, join: JoinCounts) -> bool:
        self.touched_join = join
        return True

    async def swap(self, dataset: str, items: list[Any], **kwargs: Any) -> SwapResult:
        self.swap_join = kwargs.get("join")
        meta = replace(
            _meta(dataset, loaded_ago=timedelta()),
            count=len(items),
            source_collected_at=kwargs["source_collected_at"],
            join=self.swap_join,
        )
        return SwapResult(meta=meta, previous_generation=None, baseline=None)

    async def retire_other_versions(self, dataset: str) -> int:
        return 0

    async def sweep_generation_ttls(self, dataset: str) -> GenerationSweep:
        return GenerationSweep(retired_orphans=0, persisted_current=0)


async def _collect_prices(
    _settings: Any, on_collected_at: Callable[[datetime], None], /, **_kwargs: Any
) -> list[Any]:
    on_collected_at(_COLLECTED)
    return _price_items()


async def _collect_unchanged(
    _settings: Any, on_collected_at: Callable[[datetime], None], /, **_kwargs: Any
) -> list[Any]:
    raise TransportExportUnchanged("rest-area-fuel-prices", _COLLECTED)


async def _load(
    store: _Store,
    collect: Callable[..., Any] = _collect_prices,
    settings: KorTravelMapSettings | None = None,
) -> dict[str, Any]:
    return await load_transport_state(
        replace(_SPEC, collect=collect),
        settings=settings or KorTravelMapSettings.model_construct(),
        run_id="run-x",
        allow_shrink=False,
        store=cast(ValkeyStateStore, store),
    )


def test_only_the_rest_area_fuel_price_job_measures_the_join() -> None:
    measured = [
        spec.job_name for spec in TRANSPORT_STATE_SPECS if spec.measures_rest_area_fuel_join
    ]
    assert measured == ["transport_state_rest_area_fuel_prices"]
    defaults = KorTravelMapSettings.model_construct()
    assert defaults.transport_state_rest_area_fuel_join_min_rate == 0.5


async def test_a_swap_records_the_join_in_the_generation_and_the_run() -> None:
    store = _Store(areas=_area_values())
    metadata = await _load(store)
    join = store.swap_join
    assert join is not None
    assert join.total == len(_DATA["rest-area-fuel-prices"])
    # 실제 행 21 중 붙지 않는 6: 휴게소 없는 단독 주유소 성남(구리)·구리남양주(판교), 그리고 이
    # 고정 입력에 휴게소를 넣지 않은 밀양영남루(함양)·성주(양평)·옥천(부산)·옥천(서울).
    assert (join.total, join.matched) == (21, 15)
    assert join.basis_generation == f"g-{DATASET_REST_AREAS.name}"
    assert metadata["join_matched"] == join.matched
    assert metadata["join_unmatched"] == 6
    assert metadata["join_alert"] is False
    raise_if_join_below(metadata)  # 하한 이상이면 아무 일도 없다


async def test_no_rest_area_generation_is_not_measured_and_not_an_alert() -> None:
    """휴게소 세대가 아직 없으면 잴 수 없다 — 매시 유가 job이 하루 종일 빨갛지 않게 한다."""
    store = _Store(areas=None)
    metadata = await _load(store)
    assert metadata["join_measured"] is False
    assert metadata["join_alert"] is False
    assert "join_matched" not in metadata
    assert store.swap_join is None  # 세대 meta에 join이 없다 → API not_measured
    raise_if_join_below(metadata)


async def test_rest_areas_without_links_fail_the_run() -> None:
    """파서·이름이 어긋나 연결이 사라진 날(2026-12-02 이전 운영과 같은 0건)."""
    unlinked = {
        key: json.dumps({**json.loads(value), "fuel_link": None})
        for key, value in _area_values().items()
    }
    metadata = await _load(_Store(areas=unlinked))
    assert (metadata["join_matched"], metadata["join_alert"]) == (0, True)
    with pytest.raises(Failure) as failed:
        raise_if_join_below(metadata)
    assert failed.value.allow_retries is False
    assert "0/" in str(failed.value.description)


async def test_the_threshold_is_a_setting() -> None:
    strict = KorTravelMapSettings.model_construct(transport_state_rest_area_fuel_join_min_rate=0.95)
    metadata = await _load(_Store(areas=_area_values()), settings=strict)
    assert metadata["join_min_rate"] == 0.95
    assert metadata["join_alert"] is True


async def test_an_unchanged_price_set_is_measured_again() -> None:
    """유가가 그대로여도 휴게소 연결은 바뀐다 — 건너뛸 때도 다시 재고 세대 meta에 적는다."""
    store = _Store(areas=_area_values(), served_prices=True)
    metadata = await _load(store, _collect_unchanged)
    assert metadata["skipped"] == "unchanged"
    assert store.touched_join is not None
    assert metadata["join_matched"] == store.touched_join.matched > 0
    assert metadata["join_alert"] is False


def _below(basis: str) -> JoinCounts:
    return JoinCounts(
        total=21, matched=0, ambiguous=0, min_rate=0.5,
        measured_at=datetime.now(UTC) - timedelta(hours=1), basis_generation=basis,
    )


def _unlinked_areas() -> dict[str, str]:
    return {
        key: json.dumps({**json.loads(value), "fuel_link": None})
        for key, value in _area_values().items()
    }


async def test_a_repeated_low_rate_on_the_same_rest_area_generation_is_not_red_again() -> None:
    """0615 재번호처럼 휴게소 세대가 바뀌기 전까지 계속되는 원인은 매시 빨갛지 않다.

    처음 한 번만 경보한다.
    """
    same = f"g-{DATASET_REST_AREAS.name}"
    store = _Store(areas=_unlinked_areas(), served_prices=True, served_join=_below(same))
    metadata = await _load(store, _collect_unchanged)
    assert metadata["join_below_min"] is True
    assert metadata["join_alert"] is False
    assert metadata["join_alert_suppressed"] is True
    raise_if_join_below(metadata)
    # 휴게소 세대가 바뀌었는데도 여전히 낮으면 다시 경보한다.
    moved = _Store(areas=_unlinked_areas(), served_prices=True, served_join=_below("g-old"))
    assert (await _load(moved, _collect_unchanged))["join_alert"] is True


_REST_SPEC: TransportStateJobSpec = next(
    spec for spec in TRANSPORT_STATE_SPECS if spec.dataset is DATASET_REST_AREAS
)


async def test_quarantined_rest_areas_load_the_rest_and_fail_the_run() -> None:
    """정체가 겹친 행은 격리되고(나머지 교체) run은 같은 경보 길(재시도 없는 실패)로 끝난다."""
    areas = [transport.parse_rest_area(row) for row in _DATA["rest-areas"]]
    foods = [transport.parse_rest_area_food(row) for row in _DATA["rest-area-food"]]
    twin = replace(areas[0], phone_number="000-0000-0000")  # 같은 키의 두 번째 행

    async def _collect(
        _settings: Any, on_collected_at: Callable[[datetime], None], /, **kwargs: Any
    ) -> list[Any]:
        on_collected_at(_COLLECTED)
        build = rest_area_state_build([*areas, twin], foods)
        kwargs["report"](build.quality_metadata())
        return [to_state_item(state) for state in build.states]

    store = _Store(areas=None)
    metadata = await load_transport_state(
        replace(_REST_SPEC, collect=_collect),
        settings=KorTravelMapSettings.model_construct(),
        run_id="run-r",
        allow_shrink=True,
        store=cast(ValkeyStateStore, store),
    )
    assert metadata["count"] == len(areas) - 1
    assert metadata["identity_quarantined"] == 2
    assert metadata["identity_alert"] is True
    with pytest.raises(Failure) as failed:
        raise_if_identity_quarantined(metadata)
    assert failed.value.allow_retries is False
    raise_if_identity_quarantined({"identity_alert": False})


def test_the_failure_sensor_watches_every_transport_state_job_and_notifies() -> None:
    monitored = {job.name for job in transport_state_failure_sensor._monitored_jobs}
    assert monitored == {spec.job_name for spec in TRANSPORT_STATE_SPECS}
    assert defs.resolve_sensor_def("failed_transport_state_run_sensor") is not None
    logged: list[Any] = []
    sent: list[Any] = []
    context = SimpleNamespace(
        dagster_run=SimpleNamespace(job_name=_SPEC.job_name, run_id="r-1"),
        failure_event=None,
        log=SimpleNamespace(error=lambda *args: logged.append(args)),
    )
    message = report_transport_state_failure(context, sent.append)
    assert _SPEC.job_name in message
    assert sent == [
        {"request_id": None, "run_id": "r-1", "job_name": _SPEC.job_name, "message": message}
    ]
    assert logged
    # sink가 없으면(기본 None) 로그만 남긴다.
    assert report_transport_state_failure(context, None) == message
