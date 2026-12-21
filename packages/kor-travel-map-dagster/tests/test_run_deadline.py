"""작업 대기 상한 및 시작 시각의 대체 규칙."""

import time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from kortravelmap.dagster import run_deadline


def test_run_deadline_counts_from_the_run_start() -> None:
    started = time.time() - 100
    context = SimpleNamespace(
        instance=SimpleNamespace(
            get_run_record_by_id=lambda _id: SimpleNamespace(start_time=started)
        ),
        run_id="run-x",
        run=SimpleNamespace(tags={"dagster/max_runtime": "1000"}),
    )
    remaining = run_deadline.run_deadline(cast(Any, context), 480, 60) - time.monotonic()
    assert 1000 - 165 < remaining < 1000 - 159.99


def test_run_deadline_keeps_fallback_and_expired_deadlines(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = SimpleNamespace(time=lambda: 100.0, monotonic=lambda: 20.0)
    monkeypatch.setattr(run_deadline, "time", clock)

    def unavailable(_run_id: str) -> None:
        raise ConnectionError

    instance = SimpleNamespace(get_run_record_by_id=unavailable)
    context = SimpleNamespace(
        instance=instance, run_id="run-x", run=SimpleNamespace(tags={"dagster/max_runtime": "bad"})
    )
    assert run_deadline.run_deadline(cast(Any, context), 60, 10) == 70.0
    instance.get_run_record_by_id = lambda _: SimpleNamespace(start_time=40.0)
    assert run_deadline.run_deadline(cast(Any, context), 60, 10) == 10.0
