"""공용 운영 콘솔 텔레메트리 배선(kor-travel-common ``ops``, 설계 §9, ADR-023) — API 프로세스.

Map이 정하는 것은 배선뿐이다. 기록의 모양·가림·표본·손실 허용 큐는 common이 정본이다.

- **요청 ID**(§9.1): common ``RequestIdMiddleware``. 수신 ``X-Request-ID``는 믿는 peer(admin BFF·ops
  token·서비스 token — :func:`kortravelmap.api.auth.build_request_id_trust`)에게서 온 것만 쓰고,
  브라우저 직접 요청은 서버가 발급한다. problem+json ``request_id``·``meta.request_id``가 같은 값을
  쓴다.
- **요청 로그**(§9.2): common ``RequestLogMiddleware`` → ``ops.ops_request_log``. 오류·느린
  요청·쓰기는 전부, 나머지 읽기는 ``ops_request_log_sample_rate``.
- **system 로그**(§9.2·§6.2): common ``OpsLogHandler``(기본 WARNING)를 root logger에 단다 →
  ``ops.ops_log`` INSERT와 원장 ``log.tail`` 이벤트가 한 transaction이다.
- **아웃바운드 호출 로그**(§9.4): ``kortravelmap.infra.outbound_http``에 common
  ``AsyncCallLogTransport`` 래퍼를 주입한다 → ``ops.ops_call_log``. Map이 만드는 client는 모두 그
  모듈로 만든다(geo·Dagster GraphQL·transport·다른 앱 타임라인).

세 싱크는 각각 common ``QueueCallSink``(프로세스 메모리 큐 1024·배치 100·0.25초)다. 앱 수명 시작에
:meth:`OpsTelemetry.start`, 끝에 :meth:`OpsTelemetry.stop`. 시작 전·멈춘 뒤의 기록은 ``dropped``로
센다. 버린 수는 Prometheus ``kor_travel_map_ops_records_dropped``(sink 라벨)로 낸다.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final, cast

from kortravelcommon.ops.calllog import AsyncCallLogTransport, QueueCallSink
from kortravelcommon.ops.events import LedgerConfig
from kortravelcommon.ops.log_handler import OpsLogHandler, ops_log_writer
from kortravelcommon.ops.request_id import RequestIdMiddleware
from kortravelcommon.ops.request_log import RequestLogMiddleware, request_log_writer
from kortravelcommon.ops.store import call_log_writer
from kortravelmap.infra.outbound_http import (
    OperationOf,
    install_outbound_transport_wrapper,
)
from pydantic import SecretStr
from starlette.requests import Request

from kortravelmap.api.auth import build_request_id_trust

if TYPE_CHECKING:
    import httpx
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

    from kortravelmap.api.settings import ApiSettings

__all__ = [
    "OPS_CLIENT_KEY_DERIVATION_LABEL",
    "OPS_CURSOR_DERIVATION_LABEL",
    "OPS_CURSOR_DERIVED_KID",
    "MAP_LEDGER_CONFIG",
    "MAP_LEDGER_NAMESPACE_KEY",
    "OpsTelemetry",
    "install_request_id_middleware",
]

#: alembic 475의 원장 namespace(ASCII ``KTML``). writer는 표 이름(``cfg.q``)만 쓴다.
MAP_LEDGER_NAMESPACE_KEY: Final[int] = 1263816012
MAP_LEDGER_CONFIG: Final[LedgerConfig] = LedgerConfig(namespace_key=MAP_LEDGER_NAMESPACE_KEY)

_SHUTDOWN_TIMEOUT_SECONDS: Final[float] = 5.0
_logger = logging.getLogger(__name__)

_LEVELS: Final[dict[str, int]] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


class _LazyEngine:
    """기록 시점에 API engine을 꺼낸다 — ``create_app``은 DSN 없이도 불린다(OpenAPI export·시험)."""

    def begin(self) -> AbstractAsyncContextManager[AsyncConnection]:
        from kortravelmap.api.db import _get_engine

        return _get_engine().begin()


#: ``cursor_signing_secret``에서 용도별 키를 파생할 때의 label(HMAC 메시지 — 용도 분리).
OPS_CURSOR_DERIVATION_LABEL: Final[bytes] = b"kor-travel-map/ops-cursor/v1"
OPS_CLIENT_KEY_DERIVATION_LABEL: Final[bytes] = b"kor-travel-map/ops-request-log-client/v1"
#: 파생 cursor 키의 kid.
OPS_CURSOR_DERIVED_KID: Final[str] = "derived-1"


def derived_secret(settings: ApiSettings, label: bytes) -> bytes | None:
    """``cursor_signing_secret``(production 필수)에서 ``label`` 용도의 32바이트 키를 파생한다.

    HMAC-SHA256(secret, label) — 원 비밀과 다른 용도 키가 같은 값이 되지 않는다. 비밀이 없으면 None.
    """
    secret: object = settings.cursor_signing_secret
    raw = secret.get_secret_value() if isinstance(secret, SecretStr) else secret
    if not isinstance(raw, str) or not raw:
        return None
    return hmac.new(raw.encode("utf-8"), label, hashlib.sha256).digest()


def effective_route_template(scope: Mapping[str, Any]) -> str | None:
    """매칭된 route의 외부 계약 템플릿(``/v1/ops/runs/{run_id}``).

    FastAPI 0.139+는 ``include_router``를 지연 해석해 ``scope["route"].path``에 prefix 없는 상대
    템플릿(``/ops/logs``)을 두고, prefix가 반영된 템플릿은 ``scope["fastapi"]
    ["effective_route_context"]``에 둔다(``prometheus.route_template``과 같은 규칙).
    """
    fastapi_scope = scope.get("fastapi")
    if isinstance(fastapi_scope, dict):
        effective = getattr(fastapi_scope.get("effective_route_context"), "path", None)
        if isinstance(effective, str) and effective:
            return effective
    path = getattr(scope.get("route"), "path", None)
    if isinstance(path, str) and path:
        root_path = scope.get("root_path") or ""
        if root_path and not path.startswith(root_path):
            return f"{root_path}{path}"
        return path
    return None


class MapRequestLogMiddleware(RequestLogMiddleware):
    """common 요청 로그 미들웨어 + FastAPI 지연 include의 prefix 반영 route 템플릿.

    common은 ``scope["route"].path``를 쓰는데 FastAPI 0.139+에서는 그것이 prefix 없는 상대
    템플릿이다. 기록 직전에 외부 계약 템플릿으로 바꾼 얕은 scope 사본을 넘긴다(common 후속:
    effective route 지원).
    """

    def _record(
        self, scope: dict[str, Any], status: int, bytes_out: int, started: float, wall: float
    ) -> None:
        template = effective_route_template(scope)
        if template is not None:
            scope = {**scope, "route": SimpleNamespace(path=template)}
        super()._record(scope, status, bytes_out, started, wall)


def _client_key(settings: ApiSettings) -> bytes:
    secret = settings.ops_request_log_client_secret
    if secret is not None:
        return secret.get_secret_value().encode("utf-8")
    return derived_secret(settings, OPS_CLIENT_KEY_DERIVATION_LABEL) or secrets.token_bytes(32)


class OpsTelemetry:
    """API 프로세스의 텔레메트리 싱크 셋과 log handler. 앱마다 하나."""

    def __init__(self, settings: ApiSettings) -> None:
        self.enabled = settings.ops_telemetry_enabled
        self._settings = settings
        engine = cast("AsyncEngine", _LazyEngine())
        self.request_sink = QueueCallSink(request_log_writer(engine, MAP_LEDGER_CONFIG))
        self.call_sink = QueueCallSink(call_log_writer(engine, MAP_LEDGER_CONFIG))
        self.log_handler = OpsLogHandler(_LEVELS[settings.ops_log_level])
        self._log_writer = ops_log_writer(engine, MAP_LEDGER_CONFIG)
        self._started = False

    def install_request_log_middleware(self, application: FastAPI) -> None:
        """요청 로그 미들웨어를 단다. 요청 ID 미들웨어보다 **먼저**(안쪽에) 단다."""
        if not self.enabled:
            return
        application.add_middleware(
            MapRequestLogMiddleware,
            sink=self.request_sink,
            client_key=_client_key(self._settings),
            sample_rate=self._settings.ops_request_log_sample_rate,
            slow_ms=self._settings.ops_request_log_slow_ms,
        )

    def _wrap_transport(
        self,
        transport: httpx.AsyncBaseTransport,
        target: str,
        operation_of: OperationOf | None,
    ) -> httpx.AsyncBaseTransport:
        return AsyncCallLogTransport(
            transport, target=target, sink=self.call_sink, operation_of=operation_of
        )

    async def start(self) -> None:
        """싱크 task를 띄우고 log handler·호출 로그 래퍼를 단다(앱 수명 시작)."""
        if not self.enabled or self._started:
            return
        self.request_sink.start()
        self.call_sink.start()
        self.log_handler.start(self._log_writer)
        logging.getLogger().addHandler(self.log_handler)
        install_outbound_transport_wrapper(self._wrap_transport)
        self._started = True

    async def stop(self) -> None:
        """래퍼·handler를 떼고 남은 기록을 비운다(앱 수명 끝)."""
        if not self._started:
            return
        self._started = False
        install_outbound_transport_wrapper(None)
        logging.getLogger().removeHandler(self.log_handler)
        try:
            async with asyncio.timeout(_SHUTDOWN_TIMEOUT_SECONDS):
                await asyncio.gather(
                    self.log_handler.stop(), self.call_sink.stop(), self.request_sink.stop()
                )
        except TimeoutError:
            _logger.warning("운영 기록 저장 제한 시간 초과로 API 종료를 계속합니다")

    def dropped(self) -> dict[str, int]:
        """싱크별 버린 기록 수(Prometheus scrape 때 읽는다)."""
        return {
            "log": self.log_handler.dropped,
            "request": self.request_sink.dropped,
            "call": self.call_sink.dropped,
        }


def install_request_id_middleware(application: FastAPI, settings: ApiSettings) -> None:
    """common 요청 ID 미들웨어를 **가장 바깥**에 단다(앱 조립의 마지막 ``add_middleware``)."""
    trusted = build_request_id_trust(settings)

    def trust_incoming(scope: Any) -> bool:
        return trusted(Request(scope))

    application.add_middleware(
        RequestIdMiddleware,
        trust_incoming=trust_incoming,
    )
