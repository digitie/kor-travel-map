"""Dagster 프로세스의 아웃바운드 호출 로그(kor-travel-common ``ops.calllog``, 설계 §9.4).

API(``kortravelmap.api.ops_telemetry``)와 같은 모양의 기록을 ``ops.ops_call_log``에 남긴다. 차이는
싱크다. Dagster op·sensor는 호출마다 새 event loop(``asyncio.run``)에서 돌 수 있어 loop에 묶인
common ``QueueCallSink``(loop 하나의 task)를 쓰면 loop가 닫힐 때 큐가 사라진다. 그래서 여기서는
**loop와 무관한 스레드 싱크** :class:`ThreadedCallSink`를 쓴다 — 같은 손실 허용 규칙(큐 상한
1024·배치 100·0.25초 flush· 일시 오류 1회 재시도, 넘치거나 실패하면 버리고 ``dropped``로 센다)을
daemon 스레드 하나와 동기 psycopg 연결로 지킨다. 업무 호출은 큐에 넣기만 하므로 느려지거나 실패하지
않는다.

- 설치: code location 로드 때 :func:`install_dagster_call_logging` 한 번(code server·run worker 모두
  ``definitions``를 import한다). production profile(이미지 기본) 또는
  ``KOR_TRAVEL_MAP_DAGSTER_CALL_LOG_ENABLED=true``일 때만, DSN이 있을 때만 설치한다.
- 상관 키: run 안에서는 ``run_id``·``step_key``가 상관 키다(§9.1). ``kor_travel_map_client`` 자원이
  초기화될 때 :func:`bind_run_context`가 contextvar에 둔다 — 같은 스레드의 op 실행(그 안의 event
  loop task)이 그 값을 물려받는다. multiprocess executor는 step마다 자원을 초기화하므로
  ``step_key``도 있고, in-process executor는 run 단위라 ``step_key``가 비어 있을 수 있다(최선 노력).
"""

from __future__ import annotations

import atexit
import contextlib
import logging
import os
import threading
from collections import deque
from typing import TYPE_CHECKING, Any, Final

from kortravelcommon import collection_sampler
from kortravelcommon.ops.calllog import AsyncCallLogTransport
from kortravelcommon.ops.context import run_id_var, step_key_var
from kortravelmap.infra.outbound_http import OperationOf, install_outbound_transport_wrapper
from kortravelmap.settings import KorTravelMapSettings

if TYPE_CHECKING:
    import httpx

    from dagster import OpExecutionContext

__all__ = [
    "CALL_LOG_DISABLED_ENV",
    "CALL_LOG_ENABLED_ENV",
    "ThreadedCallSink",
    "bind_run_context",
    "install_dagster_call_logging",
    "mark_run_without_map_client",
]

_LOGGER = logging.getLogger("kortravelcommon.ops.dagster_call_sink")
"""``kortravelcommon.ops`` 아래 이름 — API의 ``OpsLogHandler``가 이 로그를 다시 큐에 넣지 않는다."""

#: 끄는 env(``1``/``true``). 운영 기본은 켜짐.
CALL_LOG_DISABLED_ENV: Final[str] = "KOR_TRAVEL_MAP_DAGSTER_CALL_LOG_DISABLED"
#: production profile(이미지 기본 ``KOR_TRAVEL_MAP_DAGSTER_PROFILE=production``) 밖에서 켜는 env.
#: 단위·통합 시험 프로세스는 profile이 없어 꺼진다 — 시험의 가짜 httpx factory에 transport를 끼우지
#: 않는다.
CALL_LOG_ENABLED_ENV: Final[str] = "KOR_TRAVEL_MAP_DAGSTER_CALL_LOG_ENABLED"
_PROFILE_ENV: Final[str] = "KOR_TRAVEL_MAP_DAGSTER_PROFILE"
_TRUE: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})

_INSERT_SQL: Final[str] = (
    "INSERT INTO ops.ops_call_log (call_id, direction, request_id, run_id, step_key, target, "
    "operation, method, url, status, result_code, duration_ms, bytes_in, attempt, error_class, "
    "started_at, ended_at) VALUES (%(call_id)s, %(direction)s, %(request_id)s, %(run_id)s, "
    "%(step_key)s, %(target)s, %(operation)s, %(method)s, %(url)s, %(status)s, %(result_code)s, "
    "%(duration_ms)s, %(bytes_in)s, %(attempt)s, %(error_class)s, "
    "CAST(%(started_at)s AS timestamptz), CAST(%(ended_at)s AS timestamptz)) "
    "ON CONFLICT (call_id) DO NOTHING"
)
_ASYNC_DSN_PREFIXES: Final[tuple[tuple[str, str], ...]] = (
    ("postgresql+asyncpg://", "postgresql://"),
    ("postgresql+psycopg://", "postgresql://"),
)


def _psycopg_dsn() -> str | None:
    secret = KorTravelMapSettings().pg_dsn
    if secret is None:
        return None
    dsn = secret.get_secret_value()
    for prefix, replacement in _ASYNC_DSN_PREFIXES:
        if dsn.startswith(prefix):
            return f"{replacement}{dsn[len(prefix):]}"
    return dsn


class ThreadedCallSink:
    """event loop와 무관한 손실 허용 배치 싱크(daemon 스레드 + 동기 psycopg)."""

    def __init__(
        self,
        dsn: str,
        *,
        max_queue: int = 1024,
        batch: int = 100,
        flush_seconds: float = 0.25,
        connect_timeout: int = 2,
    ) -> None:
        self._dsn = dsn
        self._max = max_queue
        self._batch = batch
        self._flush = flush_seconds
        self._connect_timeout = connect_timeout
        self._queue: deque[dict[str, Any]] = deque()
        self._wake = threading.Event()
        self._abandon = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._conn: Any = None
        self._closed = False
        self.dropped = 0
        self.written = 0

    def submit(self, record: dict[str, Any]) -> None:
        """어느 스레드·loop에서 불러도 된다. 막지 않고 실패를 호출자에게 올리지 않는다."""
        if self._closed or len(self._queue) >= self._max:
            self.dropped += 1
            return
        self._queue.append(record)
        self._ensure_thread()
        if len(self._queue) >= self._batch:
            self._wake.set()

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="kt-ops-dagster-calllog", daemon=True
                )
                self._thread.start()

    def _run(self) -> None:
        try:
            while True:
                self._wake.wait(self._flush)
                self._wake.clear()
                self.flush()
                if self._closed:
                    return
        finally:
            self.dropped += len(self._queue)
            self._queue.clear()
            if self._conn is not None:
                with contextlib.suppress(Exception):
                    self._conn.close()

    def _connection(self) -> Any:
        import psycopg

        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(
                self._dsn, connect_timeout=self._connect_timeout, autocommit=True
            )
        return self._conn

    def _write(self, records: list[dict[str, Any]]) -> None:
        conn = self._connection()
        try:
            with conn.cursor() as cur:
                cur.executemany(_INSERT_SQL, records)
        except Exception:
            try:
                conn.close()
            finally:
                self._conn = None
            raise

    def flush(self) -> None:
        """큐를 배치 단위로 비운다. 배치가 두 번 실패하면 그 배치를 버린다."""
        while self._queue and not self._abandon.is_set():
            n = min(self._batch, len(self._queue))
            records = [self._queue.popleft() for _ in range(n)]
            for attempt in range(2):
                try:
                    self._write(records)
                    self.written += len(records)
                    break
                except Exception:
                    if attempt == 1:
                        self.dropped += len(records)
                        _LOGGER.warning("호출 기록 %d건을 버림", len(records), exc_info=True)

    def close(self, *, timeout: float = 2.0) -> None:
        """남은 기록을 비우고 멈춘다(프로세스 종료 때 ``atexit``)."""
        self._closed = True
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
            if thread.is_alive():
                self._abandon.set()



_installed: ThreadedCallSink | None = None


def install_dagster_call_logging() -> ThreadedCallSink | None:
    """프로세스당 한 번 — 호출 로그 transport 래퍼를 단다. DSN이 없거나 꺼져 있으면 ``None``."""
    global _installed
    if _installed is not None:
        return _installed
    if os.environ.get(CALL_LOG_DISABLED_ENV, "").strip().lower() in _TRUE:
        return None
    explicitly_enabled = os.environ.get(CALL_LOG_ENABLED_ENV, "").strip().lower() in _TRUE
    production = os.environ.get(_PROFILE_ENV, "").strip().lower() == "production"
    if not (explicitly_enabled or production):
        return None
    try:
        dsn = _psycopg_dsn()
    except Exception:  # noqa: BLE001 - 설정 오류는 정의 로드를 막지 않는다
        return None
    if dsn is None:
        return None
    sink = ThreadedCallSink(dsn)

    def wrap(
        transport: httpx.AsyncBaseTransport, target: str, operation_of: OperationOf | None
    ) -> httpx.AsyncBaseTransport:
        return AsyncCallLogTransport(
            transport, target=target, sink=sink, operation_of=operation_of
        )

    install_outbound_transport_wrapper(wrap)
    atexit.register(sink.close)
    _installed = sink
    return sink


def bind_run_context(context: Any) -> None:
    """Dagster 자원 초기화 context의 ``run_id``·``step_key``를 상관 키 contextvar에 둔다.

    되돌리지 않는다 — 자원 해제는 다른 context에서 돌 수 있어 ``reset``이 실패한다. run worker·step
    프로세스는 run 하나만 돌리므로 값이 다른 run으로 새지 않는다.
    """
    run_id = getattr(context, "run_id", None)
    if isinstance(run_id, str) and run_id:
        run_id_var.set(run_id)
    step_key: object = None
    log = getattr(context, "log", None)
    metadata = getattr(log, "metadata", None)
    if isinstance(metadata, dict):
        step_key = metadata.get("step_key")
    if isinstance(step_key, str) and step_key:
        step_key_var.set(step_key)


def mark_run_without_map_client(context: OpExecutionContext) -> None:
    """Map DB 자원을 초기화하지 않는 단일 단계 작업도 기존 측정기에 알린다."""
    # build_op_context로 직접 부를 때는 실제 실행이 없고 job_name도 읽을 수 없다.
    if context.run_id != "EPHEMERAL":
        collection_sampler.mark_current_run(context.run_id, context.job_name)
