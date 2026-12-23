"""run-scoped geo 입력 — `kor_travel_geo_dataset` resource와 적재 메타(ADR-109, T-GR-02)."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from dagster import build_init_resource_context
from kortravelmap.dto.geo_dataset import DatasetRef, GeoApplied
from kortravelmap.geocoding import (
    GeoCallStats,
    KorTravelGeoRestClient,
    kor_travel_geo_reverse_geocoder,
)
from pydantic import SecretStr

from kortravelmap.dagster import assets, resources
from kortravelmap.dagster.etl import geo_run_metadata

VERSION = "dv1-" + "a" * 32
DATA = "dd1-" + "b" * 32
OTHER = "dd1-" + "c" * 32
CURRENT = DatasetRef(version_token=VERSION, data_token=DATA)
_REVERSE = GeoApplied(reverse=True, geocode=False)
_NONE = GeoApplied(reverse=False, geocode=False)


class _ListLog:
    """``context.log`` 대역 — 받은 경고를 모은다."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def warning(self, message: str, *args: object) -> None:
        self.warnings.append(message % args if args else message)


def test_unwired_path_emits_no_geo_metadata() -> None:
    log = _ListLog()
    assert geo_run_metadata(None, CURRENT, GeoCallStats(), log=log) == {}  # type: ignore[arg-type]


def test_matching_tokens_record_signal_and_token() -> None:
    stats = GeoCallStats()
    stats.observe_dataset(CURRENT)
    log = _ListLog()
    metadata = geo_run_metadata(_REVERSE, CURRENT, stats, log=log)  # type: ignore[arg-type]
    assert metadata == {
        "geo_applied_reverse": True,
        "geo_applied_geocode": False,
        "geo_data_token": DATA,
        "geo_dataset_mismatch": False,
    }
    assert log.warnings == []


def test_answers_dropped_for_another_sido_are_reported() -> None:
    stats = GeoCallStats()
    stats.record("geocode", failed=False)
    stats.sido_conflicts += 1
    metadata = geo_run_metadata(_REVERSE, CURRENT, stats, log=_ListLog())  # type: ignore[arg-type]
    assert metadata["geo_sido_conflicts"] == 1


def test_observed_other_token_is_mismatch_with_one_warning() -> None:
    stats = GeoCallStats()
    stats.observe_dataset(CURRENT)
    stats.observe_dataset(DatasetRef(version_token=VERSION, data_token=OTHER))
    log = _ListLog()
    metadata = geo_run_metadata(_REVERSE, CURRENT, stats, log=log)  # type: ignore[arg-type]
    assert metadata["geo_dataset_mismatch"] is True
    assert len(log.warnings) == 1


def test_no_current_token_is_never_mismatch() -> None:
    stats = GeoCallStats()
    stats.observe_dataset(DatasetRef(version_token=VERSION, data_token=OTHER))
    metadata = geo_run_metadata(_REVERSE, None, stats, log=_ListLog())  # type: ignore[arg-type]
    assert metadata["geo_dataset_mismatch"] is False
    assert metadata["geo_data_token"] == "none"


def _dataset_handler(seen: list[str]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "status": "OK",
                "available": True,
                "current": {"version_token": VERSION, "data_token": DATA},
            },
        )

    return handler


def _patch_geo_http(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    real = httpx.AsyncClient

    def client_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL", "http://geo.test")
    monkeypatch.setenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY", "k" * 16)
    monkeypatch.setattr(httpx, "AsyncClient", client_factory)


def test_resource_without_base_url_reads_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL", raising=False)
    handle = resources.kor_travel_geo_dataset_resource.resource_fn(build_init_resource_context())
    assert asyncio.run(handle.current()) is None


def test_resource_reads_lazily_and_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    _patch_geo_http(monkeypatch, _dataset_handler(seen))
    handle = resources.kor_travel_geo_dataset_resource.resource_fn(build_init_resource_context())
    assert seen == []  # 초기화에서는 읽지 않는다

    async def twice() -> tuple[object, object]:
        return await asyncio.gather(handle.current(), handle.current())

    first, second = asyncio.run(twice())
    assert first == second == CURRENT
    assert seen == ["/v2/dataset/version"]


def test_auth_misconfiguration_is_named_in_the_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _patch_geo_http(monkeypatch, _dataset_handler([]))
    monkeypatch.setenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY", "")
    handle = resources.kor_travel_geo_dataset_resource.resource_fn(build_init_resource_context())
    with caplog.at_level(logging.WARNING, logger="kortravelmap.dagster.resources"):
        assert asyncio.run(handle.current()) is None
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(messages) == 1
    assert "API key" in messages[0]
    assert "base URL" not in messages[0]


class _Handle:
    def __init__(self, value: DatasetRef | None) -> None:
        self.value = value
        self.calls = 0

    async def current(self) -> DatasetRef | None:
        self.calls += 1
        return self.value


def _context(**resource_values: object) -> Any:
    return SimpleNamespace(resources=SimpleNamespace(**resource_values), log=_ListLog())


def test_geo_run_inputs_uses_the_real_reverse_geocoder_stats() -> None:
    """실제 역지오코더의 ``stats``가 wrapper까지 간다(속성 이름이 바뀌면 빨강)."""

    stats = GeoCallStats()
    http = httpx.AsyncClient(base_url="http://geo.test")
    client = KorTravelGeoRestClient(http, api_key=SecretStr("k" * 16), stats=stats)
    handle = _Handle(CURRENT)
    context = _context(
        reverse_geocoder=kor_travel_geo_reverse_geocoder(client),
        kor_travel_geo_dataset=handle,
    )
    try:
        inputs = asyncio.run(assets._geo_run_inputs(context, _REVERSE))
    finally:
        asyncio.run(http.aclose())
    assert inputs["geo_stats"] is stats
    assert inputs["current_dataset"] == CURRENT
    assert handle.calls == 1


def test_geo_run_inputs_skips_the_fetch_without_geo() -> None:
    handle = _Handle(CURRENT)
    inputs = asyncio.run(assets._geo_run_inputs(_context(kor_travel_geo_dataset=handle), _NONE))
    assert handle.calls == 0
    assert inputs["current_dataset"] is None
    assert inputs["geo_stats"] is None


def test_geo_run_inputs_warns_when_the_resource_is_not_wired() -> None:
    context = _context(reverse_geocoder=None)
    inputs = asyncio.run(assets._geo_run_inputs(context, _REVERSE))
    assert inputs["current_dataset"] is None
    assert len(context.log.warnings) == 1
    assert "배선" in context.log.warnings[0]


# -- T-GR-03: 토큰 선행·run 빈 답 가드·log 비접촉 ------------------------------------


def test_reverse_geocoder_reads_the_token_before_the_first_geocode() -> None:
    """현재 토큰은 **첫 지오코딩 전에** 읽힌다(#1327 최종 리뷰 — 전환 run의 새 토큰 봉인 방지)."""

    order: list[str] = []

    class _Inner:
        stats = GeoCallStats()

        async def __call__(self, coord: object) -> None:
            order.append("geocode")

        async def observe(self, coord: object) -> object:
            order.append("geocode")
            return None

    class _OrderedHandle:
        async def current(self) -> DatasetRef | None:
            order.append("token")
            return CURRENT

    context = _context(reverse_geocoder=_Inner(), kor_travel_geo_dataset=_OrderedHandle())
    geocoder = assets._reverse_geocoder(context)
    assert geocoder is not None

    async def run() -> None:
        await geocoder(object())  # type: ignore[arg-type]
        await geocoder.observe(object())  # type: ignore[union-attr]

    asyncio.run(run())
    assert order[0] == "token"
    assert order.count("token") == 1
    assert getattr(geocoder, "stats", None) is _Inner.stats


def test_reverse_geocoder_is_unwrapped_without_the_dataset_resource() -> None:
    inner = object()
    assert assets._reverse_geocoder(_context(reverse_geocoder=inner)) is inner


def _stats(*, calls: int, empty: int) -> GeoCallStats:
    from kortravelmap.geocoding import REVERSE_RESULT_EMPTY_KEY

    stats = GeoCallStats()
    stats.calls["reverse"] = calls
    stats.empty[REVERSE_RESULT_EMPTY_KEY] = empty
    return stats


def test_run_empty_answer_guard_fails_over_the_threshold() -> None:
    from dagster import Failure

    from kortravelmap.dagster.etl import _raise_if_empty_answers_exceeded

    # 좌표 있는 50건 중 빈 답 3건(6% > 5%) — 실패.
    with pytest.raises(Failure):
        _raise_if_empty_answers_exceeded(_REVERSE, _stats(calls=50, empty=3), dataset_key="d")
    # 2건(4%)·표본 미달(49건 중 49건)은 통과.
    _raise_if_empty_answers_exceeded(_REVERSE, _stats(calls=50, empty=2), dataset_key="d")
    _raise_if_empty_answers_exceeded(_REVERSE, _stats(calls=49, empty=49), dataset_key="d")
    # geo를 쓰지 않은 run·계수를 넘기지 않은 경로(MOIS)는 판정하지 않는다.
    _raise_if_empty_answers_exceeded(_NONE, _stats(calls=50, empty=50), dataset_key="d")
    _raise_if_empty_answers_exceeded(_REVERSE, None, dataset_key="d")


def test_endpoint_empties_filled_by_fallback_do_not_trip_the_guard() -> None:
    """산악 centroid처럼 reverse가 비고 region fallback이 채운 행은 행 단위 빈 답이 아니다."""
    from kortravelmap.dagster.etl import _raise_if_empty_answers_exceeded

    stats = _stats(calls=60, empty=0)
    stats.empty["reverse"] = 60  # endpoint 키는 전량 빈 답이지만 최종 결과는 채워졌다
    _raise_if_empty_answers_exceeded(_REVERSE, stats, dataset_key="d")


async def test_load_wrapper_never_touches_context_log_without_geo_applied() -> None:
    """``geo_applied``가 None이면 wrapper는 ``context.log``를 읽지 않는다(#1327 리뷰 nit)."""
    from kortravelmap.infra.feature_repo import FeatureLoadResult

    from kortravelmap.dagster.etl import load_feature_bundles_for_dagster

    class _NoLogContext:
        @property
        def log(self) -> object:
            raise AssertionError("context.log를 읽었다")

        def add_output_metadata(self, metadata: object) -> None:
            return None

    async def _load_all(bundles: object, geo: object) -> FeatureLoadResult:
        assert geo is None
        return FeatureLoadResult()

    class _FindingClient:
        async def record_address_validation_findings(
            self, *args: object, **kwargs: object
        ) -> object:
            from kortravelmap.client import IntegrityFindingSyncResult

            return IntegrityFindingSyncResult(observed_count=0, unique_count=0, upserted_count=0)

    await load_feature_bundles_for_dagster(
        context=_NoLogContext(),  # type: ignore[arg-type]
        client=_FindingClient(),  # type: ignore[arg-type]
        bundles=[],
        provider="p",
        dataset_key="d",
        strict_address="off",
        load_all=_load_all,
        enforce_loss_guard=False,
    )


# -- #1459 §4: 원천 좌표 결측 정지오코딩 ----------------------------------------------------


class _GeocodeOnlyClient:
    """``KorTravelGeoRestClient``의 ``geocode``만 흉내(지번만 찾는다)."""

    _stats = None

    def __init__(self, order: list[str]) -> None:
        self.order = order

    async def geocode(self, query: str, *, type_: str = "road", fallback: str = "none") -> Any:
        self.order.append(f"geocode:{type_}")
        if type_ == "road":
            return SimpleNamespace(status="NOT_FOUND", candidates=())
        point = SimpleNamespace(lon=128.7, lat=37.6)
        candidate = SimpleNamespace(confidence=0.9, point=point, address=None, region=None)
        return SimpleNamespace(status="OK", candidates=(candidate,))


def test_address_geocoder_wraps_the_real_resource_type_token_first_and_cached() -> None:
    """prod resource가 내는 형(``kor_travel_geo_reverse_geocoder``)에서 fallback이 켜진다.

    resource 형에 ``geocode_address``가 없으면 asset의 fallback은 조용히 꺼진다 — 그 형으로
    결박한다.
    """
    from kortravelmap.dto import Address

    order: list[str] = []

    class _OrderedHandle:
        async def current(self) -> DatasetRef | None:
            order.append("token")
            return CURRENT

    client: Any = _GeocodeOnlyClient(order)
    context = _context(
        reverse_geocoder=kor_travel_geo_reverse_geocoder(client),
        kor_travel_geo_dataset=_OrderedHandle(),
    )
    geocode = assets._address_geocoder(context)
    assert geocode is not None
    address = Address(
        road="강원특별자치도 평창군 대관령면 대관령로 135-9",
        legal="강원특별자치도 평창군 대관령면 횡계리 661",
    )

    async def run() -> tuple[Any, Any]:
        return await geocode(address), await geocode(address)

    first, second = asyncio.run(run())
    assert first is not None
    assert first == second
    assert order[0] == "token"
    # 같은 주소는 run 동안 한 번만 묻는다(도로명 → 지번).
    assert [step for step in order if step.startswith("geocode")] == [
        "geocode:road",
        "geocode:parcel",
    ]


def test_address_geocoder_is_none_without_forward_geocoding() -> None:
    assert assets._address_geocoder(_context(reverse_geocoder=object())) is None
    assert assets._address_geocoder(_context()) is None
