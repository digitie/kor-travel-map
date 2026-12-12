"""``feature_place_mcst_culture_job`` 실패·취소를 운영자에게 보인다(T-MCST-FAILURE-ALERT).

2026-11-02 MCST job 실패가 8일 동안 눈에 띄지 않았다(#1620 운영 리뷰) — 실패는 Dagster run에만
있었다. 이 sensor 둘은 그 job의 실패(``FAILURE``)·취소(``CANCELED``) run마다 ``ops.system_log``에
error 한 행(``source='dagster'``, ``event='dagster.run_failed'``/``'dagster.run_canceled'``)을 남겨
운영 로그 화면(``/ops/logs``)에 보이게 하고, feature update worker·transport 상태 job과 같은 알림
sink(resource ``feature_update_failure_notifier``, 기본 ``None``)로도 보낸다. run 상한
(``max_runtime``) 초과로 죽은 run은 Dagster가 ``FAILURE``로 닫으므로 실패 sensor가 본다.

dataset 부분 실패(:class:`~.mcst_features.McstImportFailure`)는 실패 dataset과 그 원인 코드·예외
타입(JSON metadata ``failed_datasets``)을 ``detail.failed_datasets``에 싣는다. 손실 가드
거부(``ThemeAttachLossGuardError``)는 ``detail.loss_guard_refused``에 dataset을 따로 적고 runbook
조치를 붙인다 — 재시도 없는 실패라 운영자가 보지 않으면 그 dataset은 다음 달까지 적재되지 않는다.

**한 run에 한 번.** 운영 로그 행이 이미 있으면(같은 run 재평가) 알림도 다시 보내지 않는다. 운영 로그
쓰기가 실패하면(DB 장애·쓰기 차단 유지보수 창) 그 행은 **남지 않는다** — ERROR 로그와 알림은 그대로
간다(다음 평가가 다시 쓰지 않는다). 알림 호출은 상한(:data:`_NOTIFY_TIMEOUT_SECONDS`) 안에서 끝낸다.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final, cast

from dagster import (
    DagsterRunStatus,
    DefaultSensorStatus,
    ResourceParam,
    RunFailureSensorContext,
    RunStatusSensorContext,
    SkipReason,
    run_failure_sensor,
    run_status_sensor,
)

from .mcst_features import MCST_FAILED_DATASETS_METADATA_KEY
from .run_failure_detail import (
    failure_detail_text,
    run_failure_detail,
    step_failure_metadata_value,
)
from .schedules import FEATURE_LOAD_JOBS

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient

__all__ = [
    "MCST_FAILURE_SENSORS",
    "MCST_JOB_NAME",
    "mcst_failure_detail",
    "mcst_job_canceled_sensor",
    "mcst_job_failure_sensor",
    "report_mcst_job_failure",
]

MCST_JOB_NAME: Final[str] = "feature_place_mcst_culture_job"

#: 운영 로그 쓰기 상한(초). sensor 평가 한 번이 DB 장애로 오래 멈추지 않게 한다.
_RECORD_TIMEOUT_SECONDS: Final[float] = 30.0
#: 알림 sink 호출 상한(초). sink가 멈춰도 sensor 평가는 끝난다(동기 sink는 thread에서 돈다).
_NOTIFY_TIMEOUT_SECONDS: Final[float] = 15.0

_LOSS_GUARD_REASON: Final[str] = "ThemeAttachLossGuardError"

_LOSS_GUARD_ACTION: Final[str] = (
    "손실 가드 거부 — 원천 파일 행 수를 직전 run과 비교한다. 원천이 진짜로 줄었으면 그 dataset만 "
    "run tag kor_travel_map.allow_theme_attach_loss=<dataset_key>로 다시 실행하고, "
    "통째로 빈 dataset은 먼저 비활성화한다(runbook mcst-theme-transition-r4.md §5)."
)
_DEFAULT_ACTION: Final[str] = "실패 dataset과 원인을 확인하고 job을 다시 실행한다."
_CANCELED_ACTION: Final[str] = (
    "run이 취소됐다 — 완료되지 않은 dataset은 적재되지 않았다. 취소 사유를 확인하고 다시 실행한다."
)


def _mcst_job() -> Any:
    for job in FEATURE_LOAD_JOBS:
        if job.name == MCST_JOB_NAME:
            return job
    raise RuntimeError(f"{MCST_JOB_NAME} job 정의가 없다")


def _failed_datasets(raw: object) -> dict[str, dict[str, Any]]:
    """JSON metadata → {dataset_key: {code, reason, retryable}}. 모양이 다르면 건너뛴다."""
    if not isinstance(raw, Mapping):
        return {}
    failed: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, Mapping):
            failed[key] = {
                "code": str(value.get("code")),
                "reason": str(value.get("reason")),
                "retryable": value.get("retryable") is True,
            }
    return failed


def mcst_failure_detail(failure_event: Any, *, run_status: str = "FAILURE") -> dict[str, Any]:
    """실패·취소 run 이벤트 → 운영 로그 ``detail``(비밀 없는 원인·실패 dataset·조치)."""
    detail: dict[str, Any] = dict(run_failure_detail(failure_event))
    failed = _failed_datasets(
        step_failure_metadata_value(failure_event, MCST_FAILED_DATASETS_METADATA_KEY)
    )
    if failed:
        detail["failed_datasets"] = failed
    refused = sorted(key for key, item in failed.items() if item["reason"] == _LOSS_GUARD_REASON)
    if refused:
        detail["loss_guard_refused"] = refused
    if refused:
        detail["action"] = _LOSS_GUARD_ACTION
    elif run_status == "CANCELED":
        detail["action"] = _CANCELED_ACTION
    else:
        detail["action"] = _DEFAULT_ACTION
    return detail


def _message(run_id: str, detail: Mapping[str, Any], *, run_status: str) -> str:
    verb = "canceled" if run_status == "CANCELED" else "failed"
    head = f"MCST job {verb}: job={MCST_JOB_NAME} run_id={run_id}"
    failed = detail.get("failed_datasets")
    if isinstance(failed, Mapping) and failed:
        head += f" failed_datasets={','.join(sorted(failed))}"
    refused = detail.get("loss_guard_refused")
    if refused:
        head += f" loss_guard_refused={','.join(refused)}"
    body = failure_detail_text({k: v for k, v in detail.items() if isinstance(v, str)})
    return f"{head} — {body}" if body else head


async def _record(
    client: AsyncKorTravelMapClient,
    *,
    run_id: str,
    message: str,
    detail: Mapping[str, Any],
    run_status: str,
) -> bool:
    async with asyncio.timeout(_RECORD_TIMEOUT_SECONDS):
        return await client.record_dagster_run_failure(
            job_name=MCST_JOB_NAME,
            run_id=run_id,
            message=message,
            detail=detail,
            run_status=run_status,
        )


async def _notify(notifier: Any, payload: Mapping[str, object]) -> None:
    """동기 sink는 thread에서, 비동기 sink는 그대로 — 둘 다 상한 안에서 끝낸다."""
    async with asyncio.timeout(_NOTIFY_TIMEOUT_SECONDS):
        result = await asyncio.to_thread(notifier, payload)
        if inspect.isawaitable(result):
            await result


def report_mcst_job_failure(
    context: Any, client: object, notifier: object, *, run_status: str = "FAILURE"
) -> str:
    """MCST job 실패·취소 한 건을 운영 로그·ERROR 로그·알림 sink로 보낸다. 메시지를 돌려준다.

    ``context``는 run 상태 sensor context(``dagster_run``·``failure_event``(실패만)·``log``)다.
    운영 로그 행이 이미 있으면(같은 run 재평가) 알림을 다시 보내지 않는다. 무엇이 실패해도 예외를
    던지지 않는다 — 알림 경로가 sensor를 멈추면 다음 실패도 못 본다.
    """
    run_id = str(context.dagster_run.run_id)
    detail = mcst_failure_detail(getattr(context, "failure_event", None), run_status=run_status)
    message = _message(run_id, detail, run_status=run_status)
    context.log.error(message)
    inserted: bool | None = None
    try:
        inserted = asyncio.run(
            _record(
                cast("AsyncKorTravelMapClient", client),
                run_id=run_id,
                message=message,
                detail=detail,
                run_status=run_status,
            )
        )
    except Exception as exc:  # noqa: BLE001 — 운영 로그 쓰기 실패가 알림을 막지 않는다
        context.log.error(
            "MCST 실패 운영 로그 기록 실패(행이 남지 않는다): run_id=%s error_type=%s",
            run_id,
            type(exc).__name__,
        )
    if inserted is False:
        context.log.info("MCST 실패 운영 로그가 이미 있다 — 알림을 다시 보내지 않는다: %s", run_id)
        return message
    if callable(notifier):
        payload = {
            "request_id": None,
            "run_id": run_id,
            "job_name": MCST_JOB_NAME,
            "message": message,
        }
        try:
            asyncio.run(_notify(notifier, payload))
        except Exception as exc:  # noqa: BLE001 — 알림 실패가 sensor를 멈추지 않게 한다
            context.log.error("MCST 실패 알림 전송 실패: error_type=%s", type(exc).__name__)
    return message


MCST_FAILURE_SENSOR_INTERVAL_SECONDS: Final[int] = 300
"""MCST 실패·취소 sensor 최소 간격(2026-12-12, 기본 30초 → 300초).

감시 대상 ``feature_place_mcst_culture_job``은 월 1회다 — 실패·취소 알림이 최대 5분 늦어도 된다. 두
sensor가 공유 ``job_ticks``에 남기던 하루 5,760 tick(전부 건너뜀)이 576이 된다."""


@run_failure_sensor(
    name="mcst_job_failure_sensor",
    monitored_jobs=[_mcst_job()],
    default_status=DefaultSensorStatus.RUNNING,
    minimum_interval_seconds=MCST_FAILURE_SENSOR_INTERVAL_SECONDS,
)
def mcst_job_failure_sensor(
    context: RunFailureSensorContext,
    kor_travel_map_client: ResourceParam[object],
    feature_update_failure_notifier: ResourceParam[object],
) -> SkipReason:
    """``feature_place_mcst_culture_job`` 실패 run마다 운영 로그 한 행·알림.

    언제나 ``SkipReason``을 돌려준다(feature update worker 실패 sensor와 같다).
    """
    return SkipReason(
        report_mcst_job_failure(context, kor_travel_map_client, feature_update_failure_notifier)
    )


@run_status_sensor(
    name="mcst_job_canceled_sensor",
    run_status=DagsterRunStatus.CANCELED,
    monitored_jobs=[_mcst_job()],
    default_status=DefaultSensorStatus.RUNNING,
    minimum_interval_seconds=MCST_FAILURE_SENSOR_INTERVAL_SECONDS,
)
def mcst_job_canceled_sensor(
    context: RunStatusSensorContext,
    kor_travel_map_client: ResourceParam[object],
    feature_update_failure_notifier: ResourceParam[object],
) -> SkipReason:
    """``feature_place_mcst_culture_job`` 취소 run도 같은 길(운영 로그 한 행·알림)로 남긴다."""
    return SkipReason(
        report_mcst_job_failure(
            context,
            kor_travel_map_client,
            feature_update_failure_notifier,
            run_status="CANCELED",
        )
    )


MCST_FAILURE_SENSORS: Final = [mcst_job_failure_sensor, mcst_job_canceled_sensor]
"""MCST job 실패·취소 sensor."""
