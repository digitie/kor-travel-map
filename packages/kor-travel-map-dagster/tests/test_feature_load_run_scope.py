"""run 상한 tag가 적재의 fence 줄 예산을 깎는다(T-LOAD-LOCK-WAIT 3안, ops 리뷰)."""

from __future__ import annotations

import time
from types import SimpleNamespace

from dagster import MAX_RUNTIME_SECONDS_TAG

from kortravelmap.dagster.feature_operation_tracking import (
    FEATURE_LOAD_LOCK_WAIT_RUN_TAIL_SECONDS,
    feature_load_scope_for_run,
)


class _Instance:
    def __init__(self, start_time: float | None) -> None:
        self._start = start_time

    def get_run_record_by_id(self, _run_id: str) -> object:
        return SimpleNamespace(start_time=self._start)


def _context(tags: dict[str, str], *, started_ago: float = 0.0) -> SimpleNamespace:
    return SimpleNamespace(
        run=SimpleNamespace(tags=tags),
        run_id="run-1",
        instance=_Instance(time.time() - started_ago),
        log=object(),
    )


def test_the_run_cap_minus_the_tail_and_elapsed_becomes_the_deadline() -> None:
    context = _context({MAX_RUNTIME_SECONDS_TAG: "3600"}, started_ago=1_000)
    scope = feature_load_scope_for_run(context)
    assert scope.deadline is not None
    remaining = scope.deadline - time.monotonic()
    expected = 3_600 - FEATURE_LOAD_LOCK_WAIT_RUN_TAIL_SECONDS - 1_000
    assert expected - 5 < remaining <= expected
    assert scope.log is context.log


def test_no_run_cap_means_no_deadline() -> None:
    assert feature_load_scope_for_run(_context({})).deadline is None


def test_a_context_without_a_run_means_no_deadline() -> None:
    scope = feature_load_scope_for_run(SimpleNamespace())
    assert scope.deadline is None
    assert scope.log is None
