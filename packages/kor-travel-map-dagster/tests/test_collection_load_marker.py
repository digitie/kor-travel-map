"""DB 자원을 쓰지 않는 예약 작업도 실제 실행의 부하 측정 대상이다."""

from __future__ import annotations

import pytest
from dagster import Failure, build_op_context
from kortravelcommon import collection_sampler

from kortravelmap.dagster import file_registry_scan, manual_provider_dedup, mois_source_sync
from kortravelmap.dagster.definitions import defs
from kortravelmap.dagster.ops_telemetry import mark_run_without_map_client

_JOBS = {
    "managed_file_scan": file_registry_scan,
    "manual_provider_dedup_detection": manual_provider_dedup,
    "mois_localdata_source_sync": mois_source_sync,
}


def test_scheduled_jobs_without_client_have_marker_coverage() -> None:
    repo = defs.get_repository_def()
    without_client = {
        schedule.job_name
        for schedule in repo.schedule_defs
        if "kor_travel_map_client" not in repo.get_job(schedule.job_name).required_resource_keys
    }
    assert without_client == set(_JOBS)


@pytest.mark.parametrize("job_name", sorted(_JOBS))
def test_marks_run_once_before_work(job_name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """실제 작업을 시작하되 설정을 읽기 전에 멈춘다. 측정 불가도 작업을 막지 않는다."""
    calls: list[tuple[str, str] | str] = []

    def mark(run_id: str, job: str) -> bool:
        calls.append((run_id, job))
        return False

    def stop() -> None:
        calls.append("settings")
        raise Failure("설정 읽기 전 시험 종료", allow_retries=False)

    monkeypatch.setattr(collection_sampler, "mark_current_run", mark)
    monkeypatch.setattr(_JOBS[job_name], "KorTravelMapSettings", stop)
    result = defs.get_repository_def().get_job(job_name).execute_in_process(raise_on_error=False)
    assert not result.success
    assert calls == [(result.run_id, job_name), "settings"]


def test_direct_invocation_does_not_mark_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(run_id: str, job: str) -> bool:
        pytest.fail("직접 호출은 실행 표시를 남기면 안 된다")

    monkeypatch.setattr(collection_sampler, "mark_current_run", unexpected)
    with build_op_context() as context:
        mark_run_without_map_client(context)
