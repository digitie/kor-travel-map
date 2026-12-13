"""Prometheus metrics for the kor-travel-map API/admin package.

Prometheus uses a pull model. The API exposes ``/metrics`` on the same
FastAPI port and the external observability stack scrapes it.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass
from time import perf_counter

from fastapi import Request
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    generate_latest,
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
        started_at = perf_counter()
        method = request.method
        # 진입 시점(라우팅 전)에는 ``scope['route']``가 비어 있어 best-effort 매칭만 가능하다.
        # 이 잠정 path는 요청 중 발생하는 DB 쿼리 라벨(ContextVar)에만 쓰고, HTTP 메트릭의
        # 최종 path 라벨은 call_next 이후(라우팅 완료) ``scope['route']``로 다시 확정한다.
        labels = RequestMetricLabels(
            method=method,
            path=_route_path(request),
            surface=_route_surface(request.url.path),
        )
        token = _set_request_metric_labels(labels)
        in_progress = self.requests_in_progress.labels(
            method=labels.method,
            surface=labels.surface,
        )
        in_progress.inc()
        status_code = 500
        response: Response | None = None
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception as exc:
            # 엔드포인트 예외가 전파될 시점에는 ``scope['route']``가 채워져 있어, 진입 시점의
            # 잠정 path(best-effort) 대신 매칭된 라우트 템플릿으로 다시 확정한다(finally의
            # 성공 메트릭과 동일한 path 해석). 잠정값을 쓰면 __unmatched__로 떨어질 수 있다.
            self.request_exceptions_total.labels(
                method=labels.method,
                path=_route_path(request),
                surface=labels.surface,
                exception_type=type(exc).__name__,
            ).inc()
            raise
        finally:
            duration_seconds = max(0.0, perf_counter() - started_at)
            status = str(status_code)
            # 라우팅 완료 후 ``scope['route']`` 기준으로 path 라벨을 확정한다. 진입 시점의
            # 잠정값은 일부 라우트(예: /health, /v1/categories)에서 __unmatched__로 떨어질 수
            # 있어, 매칭된 실제 라우트 템플릿으로 다시 해석한다(매칭 실패 시 __unmatched__ 유지).
            path = _route_path(request)
            self.requests_total.labels(
                method=labels.method,
                path=path,
                surface=labels.surface,
                status_code=status,
            ).inc()
            self.request_duration_seconds.labels(
                method=labels.method,
                path=path,
                surface=labels.surface,
                status_code=status,
            ).observe(duration_seconds)
            response_size = _response_size_bytes(response)
            if response_size is not None:
                self.response_size_bytes.labels(
                    method=labels.method,
                    path=path,
                    surface=labels.surface,
                    status_code=status,
                ).observe(response_size)
            in_progress.dec()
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

    def _ops_dropped_value(self, sink: str) -> float:
        source = self._ops_dropped_source
        if source is None:
            return 0.0
        return float(source().get(sink, 0))

    def response(self) -> Response:
        """Return the current registry in Prometheus exposition format."""
        return Response(
            content=generate_latest(self.registry),
            media_type=CONTENT_TYPE_LATEST,
        )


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
    # FastAPI 0.139+는 include_router를 지연 해석하며 ``scope['route'].path``에는
    # 상대 템플릿(`/categories`)을 두고, prefix가 반영된 외부 계약 경로는 effective
    # context에 둔다. 라우트 전체 scan 없이 이 최종 템플릿을 우선 사용한다.
    fastapi_scope = request.scope.get("fastapi")
    if isinstance(fastapi_scope, dict):
        effective_route = fastapi_scope.get("effective_route_context")
        effective_path = getattr(effective_route, "path", None)
        if isinstance(effective_path, str) and effective_path:
            return effective_path
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str) and path:
        # starlette 버전/라우팅 경로에 따라 ``route.path``가 mount prefix(root_path)를 제외한
        # 상대 템플릿일 수 있어 같은 라우트가 ``/categories`` vs ``/v1/categories``로 갈린다.
        # root_path를 합쳐 full 템플릿으로 정규화한다(이미 포함됐으면 그대로 둔다).
        root_path = request.scope.get("root_path") or ""
        if root_path and not path.startswith(root_path):
            return f"{root_path}{path}"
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
    if root in {"health", "version"}:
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
