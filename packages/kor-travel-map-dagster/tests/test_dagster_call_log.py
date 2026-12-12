"""Dagster 호출 로그 싱크·상관 키 단위 시험(common ops console §9.4) — DB 없이."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from kortravelcommon.ops.context import run_id_var, step_key_var
from kortravelmap.infra import outbound_http

from kortravelmap.dagster import ops_telemetry
from kortravelmap.dagster.ops_telemetry import ThreadedCallSink


@pytest.fixture(autouse=True)
def _isolated() -> Iterator[None]:
    outbound_http.install_outbound_transport_wrapper(None)
    ops_telemetry._installed = None  # noqa: SLF001
    yield
    outbound_http.install_outbound_transport_wrapper(None)
    ops_telemetry._installed = None  # noqa: SLF001


def _record(i: int) -> dict[str, Any]:
    return {"call_id": f"c_{i:032x}"}


class _Sink(ThreadedCallSink):
    def __init__(self, fail: int = 0, **kw: Any) -> None:
        super().__init__("postgresql://unused", **kw)
        self.batches: list[list[dict[str, Any]]] = []
        self.fail = fail

    def _write(self, records: list[dict[str, Any]]) -> None:
        if self.fail:
            self.fail -= 1
            raise OSError("db down")
        self.batches.append(list(records))


@pytest.mark.unit
def test_threaded_sink_batches_in_the_background_without_an_event_loop() -> None:
    sink = _Sink(batch=3, flush_seconds=0.05)
    for i in range(7):
        sink.submit(_record(i))
    deadline = time.monotonic() + 2
    while sink.written < 7 and time.monotonic() < deadline:
        time.sleep(0.02)
    sink.close()
    assert sink.written == 7
    assert all(len(batch) <= 3 for batch in sink.batches)


@pytest.mark.unit
def test_threaded_sink_drops_on_overflow_and_after_two_failures() -> None:
    sink = _Sink(fail=2, max_queue=2, flush_seconds=60)
    sink._ensure_thread = lambda: None  # type: ignore[method-assign]  # noqa: SLF001
    for i in range(3):
        sink.submit(_record(i))
    assert sink.dropped == 1  # 큐 상한 초과
    sink.flush()  # 두 번 실패 → 그 배치를 버린다(업무 호출에 올리지 않는다)
    assert sink.dropped == 3
    assert sink.written == 0
    sink.submit(_record(9))
    sink.flush()  # 일시 오류가 지나가면 다시 쓴다
    assert sink.written == 1


@pytest.mark.unit
def test_shutdown_does_not_write_on_the_calling_thread() -> None:
    entered = threading.Event()
    release = threading.Event()
    writers: list[threading.Thread] = []

    class SlowSink(_Sink):
        def _write(self, records: list[dict[str, Any]]) -> None:
            writers.append(threading.current_thread())
            entered.set()
            release.wait(2)

    sink = SlowSink(batch=1)
    try:
        sink.submit(_record(1))
        assert entered.wait(1)
        sink.submit(_record(2))
        sink.close(timeout=0.01)
        assert len(writers) == 1
        assert writers[0] is not threading.current_thread()
    finally:
        release.set()
        if sink._thread is not None:  # noqa: SLF001
            sink._thread.join(1)  # noqa: SLF001
    assert sink.dropped == 1


@pytest.mark.unit
def test_install_is_gated_on_production_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_PG_DSN", "postgresql+asyncpg://u:p@db/x")
    monkeypatch.delenv("KOR_TRAVEL_MAP_DAGSTER_PROFILE", raising=False)
    monkeypatch.delenv(ops_telemetry.CALL_LOG_ENABLED_ENV, raising=False)
    assert ops_telemetry.install_dagster_call_logging() is None
    monkeypatch.setenv("KOR_TRAVEL_MAP_DAGSTER_PROFILE", "production")
    monkeypatch.setenv(ops_telemetry.CALL_LOG_DISABLED_ENV, "true")
    assert ops_telemetry.install_dagster_call_logging() is None
    monkeypatch.delenv(ops_telemetry.CALL_LOG_DISABLED_ENV)
    sink = ops_telemetry.install_dagster_call_logging()
    assert sink is not None
    assert sink._dsn == "postgresql://u:p@db/x"  # noqa: SLF001
    assert outbound_http._wrapper is not None  # noqa: SLF001
    sink._closed = True  # noqa: SLF001 - atexit flush가 DB에 닿지 않게


@pytest.mark.unit
def test_bind_run_context_sets_run_and_step_keys() -> None:
    def _scenario() -> tuple[str | None, str | None]:
        ops_telemetry.bind_run_context(
            SimpleNamespace(run_id="run-1", log=SimpleNamespace(metadata={"step_key": "fetch"}))
        )
        return run_id_var.get(), step_key_var.get()

    import contextvars

    assert contextvars.copy_context().run(_scenario) == ("run-1", "fetch")
    # run 밖(sensor 등)의 context는 상관 키를 남기지 않는다.
    assert contextvars.copy_context().run(
        lambda: (ops_telemetry.bind_run_context(SimpleNamespace(run_id=None)), run_id_var.get())
    ) == (None, None)
