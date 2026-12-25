"""Prometheus metrics for the kor-travel-map API/admin package.

Prometheus uses a pull model. The API exposes ``/metrics`` on the same
FastAPI port and the external observability stack scrapes it.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass

from fastapi import Request
from kortravelcommon.prometheus_http import (
    HttpObservation,
    instrument_http,
    metric_method,
    metric_route,
)
from kortravelcommon.web.metrics_response import metrics_response
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
)
from starlette.responses import Response
from starlette.routing import Match

__all__ = [
    "PrometheusMetrics",
    "RequestMetricLabels",
    "current_request_metric_labels",
    "route_template",
]

_HTTP_DURATION_BUCKETS: tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.075,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)
_HTTP_RESPONSE_SIZE_BUCKETS: tuple[float, ...] = (
    100.0,
    1_000.0,
    10_000.0,
    100_000.0,
    1_000_000.0,
    5_000_000.0,
    10_000_000.0,
)
_DB_DURATION_BUCKETS: tuple[float, ...] = (
    0.001,
    0.0025,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
)
#: pool 체크아웃 대기(T-READ-02). 0이 대부분이고 꼬리는 ``pool_timeout``(30초)까지 간다.
_DB_POOL_WAIT_BUCKETS: tuple[float, ...] = (
    0.0005,
    0.001,
    0.005,
    0.01,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.0,
    5.0,
    10.0,
    30.0,
)
_UNMATCHED_ROUTE = "__unmatched__"
_UNKNOWN_ROUTE = "__unknown__"
_UNKNOWN_SURFACE = "unknown"
_REQUEST_LABELS: ContextVar[RequestMetricLabels | None] = ContextVar(
    "kor_travel_map_request_metric_labels",
    default=None,
)


@dataclass(frozen=True, slots=True)
class RequestMetricLabels:
    """Low-cardinality labels shared by HTTP and downstream dependency metrics."""

    method: str
    path: str
    surface: str


def current_request_metric_labels() -> RequestMetricLabels | None:
    """Return current request labels for DB/outbound instrumentation."""
    return _REQUEST_LABELS.get()


class PrometheusMetrics:
    """Small per-app Prometheus registry and HTTP request instrumenter."""

    def __init__(self, *, service_name: str, version: str) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        GCCollector(registry=self.registry)
        PlatformCollector(registry=self.registry)
        ProcessCollector(registry=self.registry)

        self.requests_total = Counter(
            "kor_travel_map_http_requests_total",
            "Total HTTP requests handled by kor-travel-map.",
            ("method", "path", "surface", "status_code"),
            registry=self.registry,
        )
        self.request_duration_seconds = Histogram(
            "kor_travel_map_http_request_duration_seconds",
            "HTTP request duration in seconds.",
            ("method", "path", "surface", "status_code"),
            buckets=_HTTP_DURATION_BUCKETS,
            registry=self.registry,
        )
        self.requests_in_progress = Gauge(
            "kor_travel_map_http_requests_in_progress",
            "HTTP requests currently being handled.",
            ("method", "surface"),
            registry=self.registry,
        )
        self.response_size_bytes = Histogram(
            "kor_travel_map_http_response_size_bytes",
            "HTTP response body size in bytes when Content-Length is known.",
            ("method", "path", "surface", "status_code"),
            buckets=_HTTP_RESPONSE_SIZE_BUCKETS,
            registry=self.registry,
        )
        self.request_exceptions_total = Counter(
            "kor_travel_map_http_request_exceptions_total",
            "Unhandled HTTP request exceptions by route.",
            ("method", "path", "surface", "exception_type"),
            registry=self.registry,
        )
        self.db_queries_total = Counter(
            "kor_travel_map_db_queries_total",
            "SQL queries executed by the kor-travel-map API.",
            ("path", "surface", "operation", "status"),
            registry=self.registry,
        )
        self.db_query_duration_seconds = Histogram(
            "kor_travel_map_db_query_duration_seconds",
            "SQL query duration in seconds for the kor-travel-map API.",
            ("path", "surface", "operation", "status"),
            buckets=_DB_DURATION_BUCKETS,
            registry=self.registry,
        )
        self.db_pool_wait_seconds = Histogram(
            "kor_travel_map_db_pool_wait_seconds",
            "Time spent getting a connection from the API engine pool (wait or connect).",
            buckets=_DB_POOL_WAIT_BUCKETS,
            registry=self.registry,
        )
        self._db_pool_status_source: Callable[[], tuple[int, int] | None] | None = None
        self.db_pool_checked_out = Gauge(
            "kor_travel_map_db_pool_checked_out",
            "API engine pool connections currently checked out (read at scrape).",
            registry=self.registry,
        )
        self.db_pool_checked_out.set_function(lambda: self._db_pool_status_value(0))
        self.db_pool_overflow = Gauge(
            "kor_travel_map_db_pool_overflow",
            "API engine pool overflow (negative while below pool_size; read at scrape).",
            registry=self.registry,
        )
        self.db_pool_overflow.set_function(lambda: self._db_pool_status_value(1))
        self._ops_dropped_source: Callable[[], Mapping[str, int]] | None = None
        self._expositions: tuple[Callable[[], bytes], ...] = ()
        self.ops_records_dropped = Gauge(
            "kor_travel_map_ops_records_dropped",
            "Ops telemetry records dropped by the loss-tolerant sinks since process start "
            "(sink=log|request|call; read at scrape).",
            ("sink",),
            registry=self.registry,
        )
        for sink in ("log", "request", "call"):
            self.ops_records_dropped.labels(sink=sink).set_function(
                functools.partial(self._ops_dropped_value, sink)
            )
        self.app_info = Gauge(
            "kor_travel_map_app_info",
            "kor-travel-map application metadata.",
            ("service", "version"),
            registry=self.registry,
        )
        self.app_info.labels(service=service_name, version=version).set(1)

    async def instrument_request(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Record count, in-flight gauge and latency for one HTTP request."""
        # DB 계측은 라우팅 전의 잠정 템플릿을 사용한다.
        labels = RequestMetricLabels(
            method=metric_method(request.method),
            path=_route_path(request),
            surface=_route_surface(request.url.path),
        )

        def in_progress(method: str, delta: int) -> None:
            self.requests_in_progress.labels(method=method, surface=labels.surface).inc(delta)

        def observe(sample: HttpObservation, response: Response | None) -> None:
            # 성공·예외 모두 라우팅이 끝난 뒤의 외부 템플릿으로 기록한다.
            route = {
                "method": sample.method,
                "path": _route_path(request),
                "surface": labels.surface,
            }
            if sample.exception_type:
                self.request_exceptions_total.labels(
                    **route, exception_type=sample.exception_type
                ).inc()
            result = {**route, "status_code": str(sample.status_code)}
            self.requests_total.labels(**result).inc()
            self.request_duration_seconds.labels(**result).observe(sample.duration_seconds)
            size = _response_size_bytes(response)
            if size is not None:
                self.response_size_bytes.labels(**result).observe(size)

        token = _set_request_metric_labels(labels)
        try:
            return await instrument_http(
                labels.method, lambda: call_next(request), observe, in_progress=in_progress
            )
        finally:
            _reset_request_metric_labels(token)

    def observe_db_query(
        self,
        *,
        statement: str,
        duration_seconds: float,
        status: str,
    ) -> None:
        """Record one SQL execution using current request labels if available."""
        labels = current_request_metric_labels()
        path = labels.path if labels is not None else _UNKNOWN_ROUTE
        surface = labels.surface if labels is not None else _UNKNOWN_SURFACE
        operation = _sql_operation(statement)
        self.db_queries_total.labels(
            path=path,
            surface=surface,
            operation=operation,
            status=status,
        ).inc()
        self.db_query_duration_seconds.labels(
            path=path,
            surface=surface,
            operation=operation,
            status=status,
        ).observe(max(0.0, duration_seconds))

    def observe_db_pool_wait(self, duration_seconds: float) -> None:
        """Record one pool checkout wait (``TimedAsyncQueuePool._do_get``)."""
        self.db_pool_wait_seconds.observe(max(0.0, duration_seconds))

    def bind_db_pool_status(
        self, source: Callable[[], tuple[int, int] | None] | None
    ) -> None:
        """Read ``(checked_out, overflow)`` from ``source`` at scrape time."""
        self._db_pool_status_source = source

    def _db_pool_status_value(self, index: int) -> float:
        source = self._db_pool_status_source
        status = source() if source is not None else None
        if status is None:
            return 0.0
        return float(status[index])

    def bind_ops_telemetry_drops(self, source: Callable[[], Mapping[str, int]] | None) -> None:
        """운영 텔레메트리 싱크별 버린 수를 scrape 때 ``source``에서 읽는다."""
        self._ops_dropped_source = source

    def bind_exposition(self, *sources: Callable[[], bytes]) -> None:
        """공용 모듈이 직접 만드는 노출 텍스트를 registry 뒤에 붙인다."""
        self._expositions = sources

    def _ops_dropped_value(self, sink: str) -> float:
        source = self._ops_dropped_source
        if source is None:
            return 0.0
        return float(source().get(sink, 0))

    def response(self) -> Response:
        """Return the current registry in Prometheus exposition format."""
        response = metrics_response(self.registry)
        body = b"".join([bytes(response.body), *(source() for source in self._expositions)])
        return Response(body, media_type=response.media_type)


def _set_request_metric_labels(
    labels: RequestMetricLabels,
) -> Token[RequestMetricLabels | None]:
    return _REQUEST_LABELS.set(labels)


def _reset_request_metric_labels(token: Token[RequestMetricLabels | None]) -> None:
    _REQUEST_LABELS.reset(token)


def route_template(request: Request) -> str:
    """매칭된 route template(``/v1/features/{feature_id}``). 실제 URL·query는 내지 않는다."""
    return _route_path(request)


def _route_path(request: Request) -> str:
    path = metric_route(request.scope, unmatched="", include_root=True)
    if path:
        return path
    for candidate in request.app.routes:
        match, _child_scope = candidate.matches(request.scope)
        if match is Match.FULL:
            candidate_path = getattr(candidate, "path", None)
            if isinstance(candidate_path, str) and candidate_path:
                return candidate_path
    return _UNMATCHED_ROUTE


def _route_surface(raw_path: str) -> str:
    parts = [part for part in raw_path.split("/") if part]
    if parts and parts[0] == "v1":
        parts = parts[1:]
    if not parts:
        return "system"
    root = parts[0]
    if root in {"health", "readyz", "version"}:
        return "system"
    if root == "admin":
        return "admin"
    if root == "ops":
        return "ops"
    if root == "debug":
        return "debug"
    if root in {"categories", "features", "providers", "public"}:
        return "public"
    return "other"


def _response_size_bytes(response: Response | None) -> float | None:
    if response is None:
        return None
    raw_value = response.headers.get("content-length")
    if raw_value is None:
        return None
    try:
        return float(int(raw_value))
    except ValueError:
        return None


def _sql_operation(statement: str) -> str:
    stripped = statement.lstrip()
    if not stripped:
        return "unknown"
    token = stripped.split(None, 1)[0].upper()
    if token in {"DELETE", "INSERT", "SELECT", "UPDATE"}:
        return token.lower()
    if token in {"WITH"}:
        return "with"
    if token in {"CREATE", "ALTER", "DROP", "TRUNCATE"}:
        return "ddl"
    return "other"
