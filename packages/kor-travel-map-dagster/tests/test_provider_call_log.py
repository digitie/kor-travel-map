"""provider 라이브러리 호출이 운영 콘솔 호출 로그에 남는다(common ``ops.calllog``, 설계 §9.4).

provider 라이브러리(python-*-api)는 httpx client를 스스로 만든다. Map은 그 public client의
``http_transport=``에 호출 로그 transport(:func:`outbound_provider_transport`)를 넘긴다. 여기서는
**실제 라이브러리 + 실제 Dagster 래퍼(``AsyncCallLogTransport``)**로 fetcher를 돌리고 네트워크 층만
가짜로 바꾼다 — ``httpx.AsyncHTTPTransport``를 요청마다 예외를 내는 transport로 갈아 끼운다.
예외는 httpx 예외가 아니고 ``retryable``도 없어서 라이브러리·Map 경계 어느 쪽도 재시도하지 않는다.

확인하는 것:

- 호출마다 ``ops_call_log`` 기록 하나가 sink에 들어간다(``target``은 라이브러리 이름).
- 기록의 ``url``에는 서비스키 값이 없다(common ``ops.redaction``이 query를 가린다).
- Map이 만든 transport는 fetcher가 끝나면 모두 닫힌다(라이브러리는 빌린 transport를 닫지 않는다).
- 래퍼가 없으면(CLI·다른 단위 시험) 라이브러리에 ``http_transport=None`` — 종전 기본 client다.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx
import pytest
from kortravelcommon.ops.calllog import AsyncCallLogTransport
from kortravelcommon.ops.context import run_id_var, step_key_var
from kortravelmap.infra import outbound_http
from kortravelmap.providers.mois import PROMOTED_SERVICE_SLUGS
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import mois_source_sync, provider_fetchers
from kortravelmap.dagster.mois_source_sync import sync_mois_source_db

_SERVICE_KEY = "provider-calllog-secret-key-0123456789"


class _Boom(Exception):
    """가짜 네트워크 실패 — httpx 예외가 아니라 라이브러리 재시도에 걸리지 않는다."""


class _ListSink:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def submit(self, record: dict[str, Any]) -> None:
        self.records.append(record)


class _FailingNetwork(httpx.AsyncBaseTransport):
    """``AsyncHTTPTransport(retries=0)`` 자리에 들어가는 가짜 — 요청을 기록하고 실패한다."""

    instances: list[_FailingNetwork] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.requests: list[httpx.Request] = []
        self.closed = False
        _FailingNetwork.instances.append(self)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        raise _Boom("network disabled in tests")

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def sink(monkeypatch: pytest.MonkeyPatch) -> Iterator[_ListSink]:
    """실제 Dagster 래퍼 모양(``AsyncCallLogTransport``)을 주입하고 네트워크를 가짜로 바꾼다."""
    sink = _ListSink()
    _FailingNetwork.instances = []
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", _FailingNetwork)

    def wrap(
        transport: httpx.AsyncBaseTransport,
        target: str,
        operation_of: outbound_http.OperationOf | None,
    ) -> httpx.AsyncBaseTransport:
        return AsyncCallLogTransport(
            transport, target=target, sink=sink, operation_of=operation_of
        )

    previous = outbound_http._wrapper  # noqa: SLF001 - 시험 뒤 원래 래퍼로 되돌린다
    outbound_http.install_outbound_transport_wrapper(wrap)
    yield sink
    outbound_http.install_outbound_transport_wrapper(previous)


def _settings(tmp_path: Any = None) -> KorTravelMapSettings:
    kwargs: dict[str, Any] = {"data_go_kr_service_key": SecretStr(_SERVICE_KEY)}
    if tmp_path is not None:
        kwargs["mois_source_db_path"] = str(tmp_path / "mois.sqlite")
    return KorTravelMapSettings(**kwargs)


async def _drain(stream: AsyncIterator[Any]) -> None:
    async def consume() -> None:
        async for _ in stream:
            pass

    # 실패를 격리하는 fetcher(업종·slug 단위)도, 전파하는 fetcher도 있다 — 기록만 본다.
    with contextlib.suppress(Exception):
        await asyncio.wait_for(consume(), timeout=30)


def _assert_logged(sink: _ListSink, target: str, *, keyed: bool = False) -> None:
    mine = [r for r in sink.records if r["target"] == target]
    assert mine, f"{target} 호출이 호출 로그에 없다: {sink.records!r}"
    for record in mine:
        assert record["direction"] == "outbound"
        assert record["error_class"].endswith("_Boom")
        assert record["status"] is None
        assert _SERVICE_KEY not in record["url"]
        assert record["operation"] is None or _SERVICE_KEY not in record["operation"]
    # 서비스키를 실은 요청마다 기록의 url은 그 자리를 가린 것이어야 한다(가렸다는 양성 증거 —
    # 키가 없는 요청만 보고 "키가 없다"를 단언하면 가림이 깨져도 초록이다).
    requests = [r for t in _FailingNetwork.instances for r in t.requests]
    keyed_requests = [r for r in requests if _SERVICE_KEY in str(r.url)]
    redacted = [r for r in mine if "servicekey=[redacted]" in r["url"].lower()]
    assert len(redacted) == len(keyed_requests)
    if keyed:
        assert keyed_requests, f"{target}: 서비스키를 실은 요청이 없다 — 시험이 가림을 못 본다"
    # Map이 만든 transport는 모두 AsyncHTTPTransport(retries=0)였고, 모두 닫혔다.
    assert _FailingNetwork.instances
    assert all(t.kwargs == {"retries": 0} for t in _FailingNetwork.instances)
    assert all(t.closed for t in _FailingNetwork.instances)
    # 가짜 네트워크가 받은 요청 수 == 기록 수(호출 하나 = 기록 하나).
    sent = sum(len(t.requests) for t in _FailingNetwork.instances)
    assert sent == len(sink.records)


#: 첫 요청부터 서비스키를 query에 싣는 대표 — 가림을 양성으로 확인한다(나머지는 공개 파일·
#: keyless 경로가 먼저라 첫 요청에 키가 없다).
_KEYED_TARGETS = frozenset({"khoa", "visitkorea"})

_FETCHERS: list[tuple[str, str, Callable[[KorTravelMapSettings], AsyncIterator[Any]]]] = [
    ("datagokr", "datagokr", provider_fetchers.fetch_standard_museums),
    ("datagokr", "datagokr", provider_fetchers.fetch_krforest_recreation_forests),
    ("khoa", "khoa", provider_fetchers.fetch_khoa_beaches),
    ("knps", "knps", provider_fetchers.fetch_knps_point_records),
    ("krforest", "krforest", provider_fetchers.fetch_krforest_arboretums),
    ("krheritage", "krheritage", provider_fetchers.fetch_krheritage_events),
    ("mcst", "mcst", lambda s: provider_fetchers.fetch_mcst_culture_records(s)),
    ("visitkorea", "visitkorea", provider_fetchers.fetch_visitkorea_festivals),
]


@pytest.mark.parametrize(
    ("module", "target", "fetch"),
    _FETCHERS,
    ids=[f"{target}-{i}" for i, (_, target, _) in enumerate(_FETCHERS)],
)
async def test_provider_library_calls_land_in_the_call_log(
    sink: _ListSink,
    module: str,
    target: str,
    fetch: Callable[[KorTravelMapSettings], AsyncIterator[Any]],
) -> None:
    pytest.importorskip(module)

    await _drain(fetch(_settings()))

    _assert_logged(sink, target, keyed=target in _KEYED_TARGETS)


async def test_durunubi_gpx_calls_share_one_logged_transport(
    sink: _ListSink, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GPX는 코스마다 라이브러리가 client를 새로 만든다 — 모두 Map의 transport 하나를 빌린다."""
    visitkorea = pytest.importorskip("visitkorea")

    async def _list(_hub: Any, op: str, _key: str, _before: Any) -> list[dict[str, Any]]:
        if op == "courseList":
            return [
                {
                    "crsIdx": f"T_CRS_{i}",
                    "routeIdx": "T_ROUTE_1",
                    "gpxpath": f"https://www.durunubi.kr/gpx/{i}.gpx",
                }
                for i in range(3)
            ]
        return [{"routeIdx": "T_ROUTE_1"}]

    monkeypatch.setattr(provider_fetchers, "_durunubi_list", _list)
    assert visitkorea.fetch_durunubi_gpx is not None

    await _drain(provider_fetchers.fetch_tourapi_durunubi_courses(_settings()))

    gpx = [r for r in sink.records if "durunubi.kr" in r["url"]]
    assert len(gpx) == 3
    assert {r["target"] for r in gpx} == {"visitkorea"}
    # hub transport 하나 + GPX transport 하나 — GPX 3건이 transport 하나를 빌렸다.
    assert len(_FailingNetwork.instances) == 2
    assert all(t.closed for t in _FailingNetwork.instances)


def test_mois_source_sync_calls_land_in_the_call_log(sink: _ListSink, tmp_path: Any) -> None:
    pytest.importorskip("mois")
    slug = sorted(PROMOTED_SERVICE_SLUGS)[:1]
    # 업종 하나가 실패하면 한도(절반)에 닿아 op가 실패한다 — 기록만 본다.
    with contextlib.suppress(Exception):
        sync_mois_source_db(_settings(tmp_path), service_slugs=slug)

    _assert_logged(sink, "mois")


def test_mois_job_binds_call_context(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    settings = _settings(tmp_path)
    slug = sorted(PROMOTED_SERVICE_SLUGS)[0]
    observed: list[tuple[str | None, str | None]] = []

    def sync(*_args: Any, **_kwargs: Any) -> mois_source_sync.MoisSourceSyncSummary:
        observed.append((run_id_var.get(), step_key_var.get()))
        return mois_source_sync.MoisSourceSyncSummary(
            str(settings.mois_source_db_path), (slug,), "full", 1, 1, 1, 0, 0
        )

    monkeypatch.setattr(mois_source_sync, "KorTravelMapSettings", lambda: settings)
    monkeypatch.setattr(mois_source_sync, "sync_mois_source_db", sync)
    result = mois_source_sync.mois_localdata_source_sync_job.execute_in_process(
        run_config={"ops": {"sync_mois_localdata_source_db": {"config": {"service_slugs": [slug]}}}}
    )
    assert result.success
    assert observed == [(result.run_id, "sync_mois_localdata_source_db")]


def test_without_a_wrapper_the_helper_gives_none() -> None:
    """래퍼가 없으면 라이브러리에 ``None`` — 기존 fetcher 시험의 대역들이 생성 인자로 확인한다."""
    previous = outbound_http._wrapper  # noqa: SLF001
    outbound_http.install_outbound_transport_wrapper(None)
    try:
        assert outbound_http.outbound_provider_transport("datagokr") is None
    finally:
        outbound_http.install_outbound_transport_wrapper(previous)
