"""``feature_place_mcst_culture_job`` 실패를 운영자에게 보인다(T-MCST-FAILURE-ALERT).

2026-11-02 MCST job 실패가 8일 동안 눈에 띄지 않았다(#1620 운영 리뷰) — 실패는 Dagster run에만
있었다. 이 sensor는 그 job의 실패 run마다 ``ops.system_log``에 error 한 행
(``source='dagster'``, ``event='dagster.run_failed'``)을 남겨 운영 로그 화면(``/ops/logs``)에
보이게 하고, feature update worker·transport 상태 job과 같은 알림 sink(resource
``feature_update_failure_notifier``, 기본 ``None``)로도 보낸다.

dataset 부분 실패(:class:`~.mcst_features.McstImportFailure`)는 실패 dataset과 그 원인 코드·예외
타입을 ``detail.failed_datasets``에 싣는다. 손실 가드 거부(``ThemeAttachLossGuardError``)는
``detail.loss_guard_refused``에 dataset을 따로 적고 runbook 조치를 붙인다 — 재시도 없는 실패라
운영자가 보지 않으면 그 dataset은 다음 달까지 적재되지 않는다.

운영 로그 쓰기가 실패해도 sensor는 멈추지 않는다 — ERROR 로그와 알림 sink는 그대로 간다. 같은 run을
다시 평가해도 행은 하나다(:func:`~kortravelmap.infra.log_repo.record_dagster_run_failure`).
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Mapping
from typing import TYPE_CHECKING, Any, Final, cast

from dagster import (
    DefaultSensorStatus,
    ResourceParam,
    RunFailureSensorContext,
    SkipReason,
    run_failure_sensor,
)

from .mcst_features import MCST_FAILED_DATASETS_METADATA_KEY
from .run_failure_detail import (
    failure_detail_text,
    run_failure_detail,
    step_failure_metadata_text,
)
from .schedules import FEATURE_LOAD_JOBS

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient

__all__ = [
    "MCST_FAILURE_SENSORS",
    "MCST_JOB_NAME",
    "mcst_failure_detail",
    "mcst_job_failure_sensor",
    "report_mcst_job_failure",
]

MCST_JOB_NAME: Final[str] = "feature_place_mcst_culture_job"

#: 운영 로그 쓰기 상한(초). sensor 평가 한 번이 DB 장애로 오래 멈추지 않게 한다.
_RECORD_TIMEOUT_SECONDS: Final[float] = 30.0

_LOSS_GUARD_REASON: Final[str] = "ThemeAttachLossGuardError"

_LOSS_GUARD_ACTION: Final[str] = (
    "손실 가드 거부 — 원천 파일 행 수를 직전 run과 비교한다. 원천이 진짜로 줄었으면 그 dataset만 "
    "run tag kor_travel_map.allow_theme_attach_loss=<dataset_key>로 다시 실행하고, "
    "통째로 빈 dataset은 먼저 비활성화한다(runbook mcst-theme-transition-r4.md §5)."
)
_DEFAULT_ACTION: Final[str] = "실패 dataset과 원인을 확인하고 job을 다시 실행한다."


def _mcst_job() -> Any:
    for job in FEATURE_LOAD_JOBS:
        if job.name == MCST_JOB_NAME:
            return job
    raise RuntimeError(f"{MCST_JOB_NAME} job 정의가 없다")


def _parse_failed_datasets(raw: str | None) -> list[tuple[str, str]]:
    """``dataset_key=code:reason, …`` → [(dataset_key, ``code:reason``)]. 모양이 다르면 건너뛴다."""
    pairs: list[tuple[str, str]] = []
    for item in (raw or "").split(","):
        key, separator, cause = item.strip().partition("=")
        if separator and key:
            pairs.append((key, cause))
    return pairs


def mcst_failure_detail(failure_event: Any) -> dict[str, Any]:
    """실패 run 이벤트 → 운영 로그 ``detail``(비밀 없는 원인·실패 dataset·조치)."""
    detail: dict[str, Any] = dict(run_failure_detail(failure_event))
    failed = _parse_failed_datasets(
        step_failure_metadata_text(failure_event, MCST_FAILED_DATASETS_METADATA_KEY)
    )
    if failed:
        detail["failed_datasets"] = dict(failed)
    refused = sorted(key for key, cause in failed if cause.endswith(":" + _LOSS_GUARD_REASON))
    if refused:
        detail["loss_guard_refused"] = refused
    detail["action"] = _LOSS_GUARD_ACTION if refused else _DEFAULT_ACTION
    return detail


def _message(run_id: str, detail: Mapping[str, Any]) -> str:
    head = f"MCST job failed: job={MCST_JOB_NAME} run_id={run_id}"
    failed = detail.get("failed_datasets")
    if isinstance(failed, Mapping) and failed:
        head += f" failed_datasets={','.join(sorted(failed))}"
    refused = detail.get("loss_guard_refused")
    if refused:
        head += f" loss_guard_refused={','.join(refused)}"
    body = failure_detail_text({k: v for k, v in detail.items() if isinstance(v, str)})
    return f"{head} — {body}" if body else head


async def _record(
    client: AsyncKorTravelMapClient, *, run_id: str, message: str, detail: Mapping[str, Any]
) -> bool:
    async with asyncio.timeout(_RECORD_TIMEOUT_SECONDS):
        return await client.record_dagster_run_failure(
            job_name=MCST_JOB_NAME, run_id=run_id, message=message, detail=detail
        )


async def _await_value(result: Awaitable[object]) -> object:
    return await result


def report_mcst_job_failure(context: Any, client: object, notifier: object) -> str:
    """MCST job 실패 한 건을 운영 로그·ERROR 로그·알림 sink로 보낸다. 메시지를 돌려준다.

    ``context``는 run 실패 sensor context(``dagster_run``·``failure_event``·``log``)다. 무엇이
    실패해도 예외를 던지지 않는다 — 알림 경로가 sensor를 멈추면 다음 실패도 못 본다.
    """
    run_id = str(context.dagster_run.run_id)
    detail = mcst_failure_detail(getattr(context, "failure_event", None))
    message = _message(run_id, detail)
    context.log.error(message)
    try:
        asyncio.run(
            _record(
                cast("AsyncKorTravelMapClient", client),
                run_id=run_id,
                message=message,
                detail=detail,
            )
        )
    except Exception as exc:  # noqa: BLE001 — 운영 로그 쓰기 실패가 알림을 막지 않는다
        context.log.error(
            "MCST 실패 운영 로그 기록 실패: run_id=%s error_type=%s", run_id, type(exc).__name__
        )
    if callable(notifier):
        payload = {
            "request_id": None,
            "run_id": run_id,
            "job_name": MCST_JOB_NAME,
            "message": message,
        }
        try:
            result = notifier(payload)
            if inspect.isawaitable(result):
                asyncio.run(_await_value(result))
        except Exception as exc:  # noqa: BLE001 — 알림 실패가 sensor를 멈추지 않게 한다
            context.log.error("MCST 실패 알림 전송 실패: error_type=%s", type(exc).__name__)
    return message


@run_failure_sensor(
    name="mcst_job_failure_sensor",
    monitored_jobs=[_mcst_job()],
    default_status=DefaultSensorStatus.RUNNING,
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


MCST_FAILURE_SENSORS: Final = [mcst_job_failure_sensor]
"""MCST job 실패 sensor."""
