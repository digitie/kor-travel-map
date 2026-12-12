"""job마다 executor가 ``kortravelcommon.dagster_runtime.executor_for``와 같은지 본다(2026-12-12).

공용 instance는 ``DefaultRunLauncher``라 run마다 code server가 run worker 프로세스를 새로 띄워 code
location 전체를 다시 import한다. ``multiprocess_executor``는 여기에 step마다 자식 프로세스를 하나 더
띄워 같은 import를 반복한다. 그래서:

- 재시도 대기(``RetryPolicy(delay=...)``)가 없는 job은 ``SINGLE_PROCESS_EXECUTOR``(in-process — run
  하나 = 프로세스 하나)다. 상태 job은 Valkey 재시도를 op 안에서 기다린다
  (``upstream_signal.retry_state_store_outage``).
- 재시도 대기가 있는 job(적재 asset·maintenance·MOIS·파일 스캔)은 ``RETRY_WAIT_EXECUTOR``다 —
  in-process executor는 그 대기 동안 종료 요청을 보지 않는다.

새 job이 대기 없는 재시도로 바뀌거나 대기 있는 op를 얻으면 여기서 빨갛다.
"""

from __future__ import annotations

import pytest
from dagster import JobDefinition
from kortravelcommon.dagster_runtime import (
    RETRY_WAIT_EXECUTOR,
    SINGLE_PROCESS_EXECUTOR,
    executor_for,
)

from kortravelmap.dagster.definitions import defs

pytestmark = pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)


def _jobs() -> list[JobDefinition]:
    return list(defs.get_repository_def().get_all_jobs())


def test_every_job_uses_the_executor_its_retry_policies_call_for() -> None:
    mismatched = {
        job.name: job.executor_def.name
        for job in _jobs()
        if job.executor_def.name != executor_for(*job.graph.iterate_op_defs()).name
    }
    assert mismatched == {}


def test_frequent_jobs_run_in_a_single_process() -> None:
    names = {job.name: job.executor_def.name for job in _jobs()}
    frequent = [
        name
        for name in names
        if name.startswith(("transport_state_", "weather_state_"))
        or name
        in {
            "feature_operation_completion",
            "feature_update_request_worker",
            "map_run_heartbeat",
        }
    ]
    assert len(frequent) >= 15
    assert {names[name] for name in frequent} == {SINGLE_PROCESS_EXECUTOR.name}


def test_retry_wait_jobs_keep_the_interruptible_executor() -> None:
    names = {job.name: job.executor_def.name for job in _jobs()}
    for name in (
        "feature_place_visitkorea_tourist_attractions_job",
        "consistency_dedup_refresh",
        "cache_target_snapshot_gc",
        "managed_file_scan",
    ):
        assert names[name] == RETRY_WAIT_EXECUTOR.name
