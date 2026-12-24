"""짧은 제한 시간을 넘긴 시험에 그 순간의 상태를 남기는 기록기.

시험이 실패하면 예외에 다음을 덧붙인다. 어느 쪽이 멈췄는지 가르는 것이 목적이다.

- PostgreSQL: client backend의 상태와 대기 사건, 그 조회에 걸린 시간
- 시험 프로세스: event loop가 늦게 돈 시간과 Python 쓰레기 수집이 멈춘 시간
- 컴퓨터: 부하 평균과 CPU 대기 비율(Linux)
- PostgreSQL 컨테이너: CPU를 못 받아 기다린 비율. 컴퓨터 전체와 따로 밀릴 수 있다
"""

from __future__ import annotations

import asyncio
import gc
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

import asyncpg

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

_POLL_SECONDS: Final = 0.02
_LOOP_TICK_SECONDS: Final = 0.005
_REPORT_LOOP_LAG_SECONDS: Final = 0.02
_REPORT_GC_SECONDS: Final = 0.005
_ACTIVITY_SQL: Final = """
    SELECT pid, datname, state, wait_event_type, wait_event, left(query, 80) AS query
    FROM pg_catalog.pg_stat_activity
    WHERE pid <> pg_backend_pid() AND (backend_type = 'client backend' OR wait_event_type = 'Lock')
    ORDER BY pid
"""


_CONTAINER_CPU_SQL: Final = """
    SELECT pg_read_file('/sys/fs/cgroup/cpu.pressure', true),
           pg_read_file('/sys/fs/cgroup/cpu.stat', true)
"""


async def _container_cpu(connection: asyncpg.Connection) -> str:
    try:
        row = await connection.fetchrow(_CONTAINER_CPU_SQL, timeout=5)
    except asyncpg.PostgresError as exc:
        return f"unavailable ({type(exc).__name__})"
    values = " ".join(str(value) for value in row if value).split("\n")
    return " | ".join(line for line in values if "some" in line or "throttled" in line)


def _host_load() -> str:
    parts = []
    for path in ("/proc/loadavg", "/proc/pressure/cpu", "/proc/pressure/io"):
        with suppress(OSError):
            parts.append(Path(path).read_text().splitlines()[0])
    return " | ".join(parts) or "unavailable"


class _Recorder:
    def __init__(self, dsn: dict[str, Any]) -> None:
        self._dsn = dsn
        self._started = monotonic()
        self._gc_started: float | None = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self.lines: list[str] = []

    def note(self, line: str) -> None:
        self.lines.append(f"{(monotonic() - self._started) * 1000:8.1f}ms {line}")

    def on_gc(self, phase: str, info: dict[str, int]) -> None:
        if phase == "start":
            self._gc_started = monotonic()
        elif self._gc_started is not None:
            elapsed = monotonic() - self._gc_started
            if elapsed >= _REPORT_GC_SECONDS:
                self.note(f"gc generation={info['generation']} {elapsed * 1000:.1f}ms")

    async def watch_loop(self) -> None:
        while True:
            before = monotonic()
            await asyncio.sleep(_LOOP_TICK_SECONDS)
            lag = monotonic() - before - _LOOP_TICK_SECONDS
            if lag >= _REPORT_LOOP_LAG_SECONDS:
                self.note(f"event loop late {lag * 1000:.1f}ms")

    def run(self) -> None:
        # 시험의 event loop가 멈춰도 계속 보도록 다른 thread와 연결을 쓴다.
        try:
            asyncio.run(self._poll())
        except Exception as exc:
            self.note(f"recorder failed: {type(exc).__name__}: {exc}")
        finally:
            self._ready.set()

    async def _poll(self) -> None:
        connection = await asyncpg.connect(**self._dsn, timeout=5)
        try:
            previous: list[tuple[Any, ...]] | None = None
            self.note(f"host {_host_load()}")
            self.note(f"container {await _container_cpu(connection)}")
            while not self._stop.is_set():
                before = monotonic()
                rows = [tuple(row) for row in await connection.fetch(_ACTIVITY_SQL, timeout=5)]
                elapsed = monotonic() - before
                if rows != previous or elapsed >= _REPORT_LOOP_LAG_SECONDS:
                    self.note(f"activity query={elapsed * 1000:.1f}ms {rows}")
                previous = rows
                self._ready.set()
                await asyncio.sleep(_POLL_SECONDS)
            self.note(f"host {_host_load()}")
            self.note(f"container {await _container_cpu(connection)}")
        finally:
            await connection.close()

    async def wait_ready(self) -> None:
        await asyncio.to_thread(self._ready.wait, 10)

    def stop(self) -> None:
        self._stop.set()


@asynccontextmanager
async def record_stalls(engine: AsyncEngine) -> AsyncIterator[None]:
    """감싼 코드가 실패하면 그동안의 대기 상태와 멈춘 시간을 예외에 덧붙인다."""

    url = engine.url
    recorder = _Recorder(
        {
            "host": url.host,
            "port": url.port,
            "user": url.username,
            "password": url.password,
            "database": url.database,
        }
    )
    thread = threading.Thread(target=recorder.run, name="stall-recorder", daemon=True)
    thread.start()
    await recorder.wait_ready()
    gc.callbacks.append(recorder.on_gc)
    watcher = asyncio.create_task(recorder.watch_loop())
    failure: BaseException | None = None
    try:
        yield
    except BaseException as exc:
        failure = exc
        raise
    finally:
        watcher.cancel()
        gc.callbacks.remove(recorder.on_gc)
        recorder.stop()
        await asyncio.to_thread(thread.join, 10)
        if failure is not None:
            failure.add_note("대기 기록:\n" + "\n".join(recorder.lines))
