"""writer-drain restore 실측용 Dagster 정의 — ``test_writer_drain_restore_dagster``만 쓴다.

job은 실행하지 않는다(daemon 없음). instigator 상태 저장소(schedule storage)만 쓴다.
"""

from __future__ import annotations

from dagster import (
    DefaultScheduleStatus,
    DefaultSensorStatus,
    Definitions,
    RunRequest,
    ScheduleDefinition,
    SensorEvaluationContext,
    job,
    op,
    sensor,
)


@op
def _noop() -> None:
    return None


@job
def drain_probe_job() -> None:
    _noop()


def _schedule(name: str, default: DefaultScheduleStatus) -> ScheduleDefinition:
    return ScheduleDefinition(
        name=name, job=drain_probe_job, cron_schedule="0 4 * * *", default_status=default
    )


def _sensor(name: str, default: DefaultSensorStatus):  # type: ignore[no-untyped-def]
    @sensor(name=name, job=drain_probe_job, default_status=default, minimum_interval_seconds=3600)
    def _evaluate(context: SensorEvaluationContext):  # type: ignore[no-untyped-def]
        yield RunRequest(run_key=context.cursor or "first")

    return _evaluate


defs = Definitions(
    jobs=[drain_probe_job],
    schedules=[
        # 코드 기본 RUNNING, 저장 상태 없음.
        _schedule("drain_code_default_schedule", DefaultScheduleStatus.RUNNING),
        # 코드 기본 STOPPED를 사람이 켰다(저장된 RUNNING).
        _schedule("drain_explicit_schedule", DefaultScheduleStatus.STOPPED),
        # 코드 기본 RUNNING을 사람이 껐다(저장된 STOPPED) — drain 전부터 멈춰 있다.
        _schedule("drain_stopped_schedule", DefaultScheduleStatus.RUNNING),
    ],
    sensors=[
        # 코드 기본 RUNNING, daemon tick이 남긴 ``DECLARED_IN_CODE`` 행과 cursor.
        _sensor("drain_code_default_sensor", DefaultSensorStatus.RUNNING),
        # 코드 기본 STOPPED를 사람이 켰다(저장된 RUNNING) + cursor.
        _sensor("drain_explicit_sensor", DefaultSensorStatus.STOPPED),
        # 코드 기본 STOPPED, 한 번도 켠 적 없다 — drain 전부터 멈춰 있다.
        _sensor("drain_stopped_sensor", DefaultSensorStatus.STOPPED),
    ],
)
