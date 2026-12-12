"""feature update request 큐를 Dagster run으로 연결하는 sensor/job."""

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, Final, TypeVar, cast

from kortravelcommon.dagster import RecoveryPolicy
from kortravelcommon.dagster_runtime import single_process_job
from kortravelmap.infra.failure_summary import FailureSummary, summarize_failure
from kortravelmap.infra.feature_update_executor import (
    FeatureUpdateTerminalizationFailed,
    FeatureUpdateTransientFailure,
)
from kortravelmap.infra.feature_update_repo import FEATURE_UPDATE_MAX_RETRIES, FeatureUpdateLockBusy
from kortravelmap.infra.transaction_limits import transaction_deadline

from dagster import (
    DefaultSensorStatus,
    Failure,
    OpExecutionContext,
    ResourceParam,
    RunFailureSensorContext,
    RunRequest,
    SensorEvaluationContext,
    SkipReason,
    op,
    run_failure_sensor,
    sensor,
)

from .run_failure_detail import failure_detail_text, run_failure_detail
from .run_priority import run_priority_tags
from .upstream_retry import sharing_run_retry_budget

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient
    from kortravelmap.infra.feature_update_executor import (
        FeatureUpdateExecutionResult,
        ProviderDatasetRefreshRunner,
    )
    from kortravelmap.infra.feature_update_repo import FeatureUpdateRequest
    from kortravelmap.infra.scope_repo import SigunguByRadiusResolver

FEATURE_UPDATE_SENSOR_INTERVAL_SECONDS: Final[int] = 120
"""ADR-045 D-6 feature update queue polling interval.

2026-12-12 15초 → 120초. 큐는 관리자·API 갱신 요청을 기다린다 — n150 24시간 5,055 tick이 전부
"queued 없음"이었다(요청 0건). 공유 ``dagster_shared.job_ticks``의 tick 기록·정리(purge가 그
instance의 가장 비싼 문장)가 이 sensor 몫만 하루 5,760 → 720 tick으로 준다. 대가는 요청이 worker
run이 되기까지 최대 2분이다 — 갱신 하나가 provider 수집으로 수 분이라 상대 지연은 작다. 한 tick
상한(:data:`FEATURE_UPDATE_SENSOR_MAX_RUN_REQUESTS` 10건)으로 시간당 300건까지 낸다."""

FEATURE_UPDATE_FAILURE_SENSOR_INTERVAL_SECONDS: Final[int] = 120
"""worker run 실패 sensor 최소 간격(2026-12-12, 기본 30초 → 120초).

실패 run 하나를 한 tick에 반영하므로(아래 sensor 설명) 시간당 30건까지 닫는다 — worker 실패는 하루
몇 건이다. 요청이 ``running``으로 남는 시간이 최대 2분 늘어난다."""

FEATURE_UPDATE_SENSOR_MAX_RUN_REQUESTS: Final[int] = 10
"""sensor tick 1회에 요청할 feature update worker run 상한."""

_FAILURE_SENSOR_DB_BUDGET_SECONDS: Final[float] = 20.0
"""failure sensor가 실패 run 하나를 Map DB에 반영하는 마감(초) — 상태 전이와 후처리 전부.

ADR-112의 run-status sensor 예산(20초)과 같다. 공용 code server의 sensor thread
(``num_workers: 4``)를 모든 tenant가 나눠 쓰므로 오래 붙들지 않는다. 이 마감에서 transaction마다
서버 쪽 상한(``lock_timeout`` 5초 이하·``statement_timeout`` 남은 시간 − 3초)이 걸린다(#1551
리뷰)."""

_CLIENT_TIMEOUT_GRACE_SECONDS: Final[float] = 3.0
"""client 쪽 ``asyncio.timeout`` = 마감 + 3초. 서버 쪽 상한 뒤를 받치는 보조 장치다(ADR-112)."""

FEATURE_UPDATE_REQUEST_GENERATION_TAG: Final[str] = (
    "kor_travel_map.feature_update_request_generation"
)
FEATURE_UPDATE_REQUEST_ID_TAG: Final[str] = "kor_travel_map.feature_update_request_id"
FEATURE_UPDATE_RUN_MODE_TAG: Final[str] = "kor_travel_map.feature_update_run_mode"
FEATURE_UPDATE_SCOPE_TYPE_TAG: Final[str] = "kor_travel_map.feature_update_scope_type"

_MISSING: Final = object()
_T = TypeVar("_T")


@op(
    name="execute_feature_update_request",
    required_resource_keys={"kor_travel_map_client", "feature_update_runner"},
    config_schema={"request_id": str, "request_generation": int},
)
async def execute_feature_update_request_op(
    context: OpExecutionContext,
) -> dict[str, object]:
    """RunRequest가 지정한 feature update request 1건을 실행한다."""
    request_id = str(context.op_config["request_id"])
    request_generation = _parse_request_generation(context.op_config["request_generation"])
    if request_generation is None:
        raise Failure(description="feature update request generation이 유효하지 않음")
    client = cast(
        "AsyncKorTravelMapClient",
        _resource_object(context, "kor_travel_map_client"),
    )
    runner = cast(
        "ProviderDatasetRefreshRunner",
        _resource_object(context, "feature_update_runner"),
    )
    sigungu_resolver = cast(
        "SigunguByRadiusResolver | None",
        _resource_object(context, "sigungu_by_radius_resolver", default=None),
    )

    try:
        # request 하나는 scope 여러 개를 차례로 돈다. 그 전부가 재시도 예산 하나를 나눠 쓴다
        # (scope별 runner는 이 예산을 그대로 쓴다 — `sharing_run_retry_budget`).
        with sharing_run_retry_budget():
            result = await client.execute_feature_update_request(
                request_id,
                runner=runner,
                dagster_run_id=context.run_id,
                expected_request_generation=request_generation,
                sigungu_resolver=sigungu_resolver,
            )
    except FeatureUpdateLockBusy as exc:
        metadata: dict[str, object] = {
            "request_id": request_id,
            "status": "lock_busy",
            "retry_after_seconds": exc.retry_after_seconds,
            "lock_key": exc.lock_key,
        }
        context.add_output_metadata(metadata)
        return metadata
    except FeatureUpdateTransientFailure as exc:
        # executor가 종결하지 않고 넘긴 일시 DB 실패(lock timeout·serialization·deadlock·연결).
        return await _reschedule_after_transient_failure(
            context, client, request_id, request_generation, exc.summary, stage=exc.stage
        )
    except FeatureUpdateTerminalizationFailed as exc:
        # 결정적 실패를 기록하다 그 기록이 실패했다 — 재발행하지 않고 원 원인으로 새 연결에서
        # 닫는다.
        original, original_stage = exc.summary, exc.stage
        await _with_db_retries(
            lambda: client.fail_update_request_after_failure(
                request_id,
                owner_dagster_run_id=context.run_id,
                expected_request_generation=request_generation,
                failure=original,
                stage=original_stage,
            )
        )
        raise Failure(description=original.describe()) from exc
    except Exception as exc:
        # claim 전(request lock·scope lock 획득, request 조회)에 난 일시 DB 실패도 같은 길로 간다.
        # 다른 실패를 처리하다 난 것(``__context__``)은 재발행하지 않는다 — 진짜 원인이 가려져 있다.
        # 결정적 실패는 종전처럼 run을 실패시킨다 — failure sensor가 request를 닫는다.
        summary = summarize_failure(exc)
        if summary.failure_class != "transient_db" or summary.masked is not None:
            raise
        return await _reschedule_after_transient_failure(
            context, client, request_id, request_generation, summary, stage=None
        )
    if result is None:
        raise Failure(description=f"feature update request 없음: {request_id!r}")

    metadata = _execution_metadata(result)
    context.add_output_metadata(metadata)
    if result.status == "failed":
        raise Failure(
            description=result.error_message or "feature update request 실행 실패",
        )
    return metadata


@single_process_job(
    name="feature_update_request_worker",
    tags={
        **RecoveryPolicy(max_runtime_seconds=21_600).tags(
            project="map", job_name="feature_update_request_worker"
        ),
        **run_priority_tags("feature_update_request_worker"),
    },
)
def feature_update_request_worker_job() -> None:
    """Dagster run 1개가 feature update request 1건을 실행한다."""
    execute_feature_update_request_op()


@sensor(
    name="feature_update_request_queue_sensor",
    job=feature_update_request_worker_job,
    minimum_interval_seconds=FEATURE_UPDATE_SENSOR_INTERVAL_SECONDS,
    default_status=DefaultSensorStatus.RUNNING,
    required_resource_keys={"kor_travel_map_client"},
)
def feature_update_request_queue_sensor(
    context: SensorEvaluationContext,
    kor_travel_map_client: object | None = None,
) -> RunRequest | list[RunRequest] | SkipReason:
    """queued/now request가 있으면 worker run을 batch로 요청한다."""
    client = cast(
        "AsyncKorTravelMapClient",
        kor_travel_map_client
        if kor_travel_map_client is not None
        else _resource_object(context, "kor_travel_map_client"),
    )
    requests = _run_async(client.peek_update_requests(limit=FEATURE_UPDATE_SENSOR_MAX_RUN_REQUESTS))
    if not requests:
        return SkipReason("queued feature update request 없음")

    run_requests = [_run_request_for_request(request) for request in requests]
    return run_requests[0] if len(run_requests) == 1 else run_requests


@run_failure_sensor(
    name="feature_update_request_failure_sensor",
    monitored_jobs=[feature_update_request_worker_job],
    default_status=DefaultSensorStatus.RUNNING,
    minimum_interval_seconds=FEATURE_UPDATE_FAILURE_SENSOR_INTERVAL_SECONDS,
)
def feature_update_request_failure_sensor(
    context: RunFailureSensorContext,
    kor_travel_map_client: ResourceParam[object],
) -> SkipReason:
    """worker run 실패를 request/import job 상태와 운영 알림 sink에 반영한다.

    **언제나 ``SkipReason``을 돌려준다.** Dagster run-status sensor는 반환값이 ``None``이 아니면
    그 run에서 tick을 끝낸다 — 평가 한 번이 실패 run 하나만 반영한다. 그래서 DB 반영 마감
    (:data:`_FAILURE_SENSOR_DB_BUDGET_SECONDS`)이 평가 한 번의 DB 시간 상한이다. 남은 실패 run은
    다음 tick이 cursor 다음부터 집는다.
    """
    request_id = context.dagster_run.tags.get(FEATURE_UPDATE_REQUEST_ID_TAG)
    request_generation = context.dagster_run.tags.get(FEATURE_UPDATE_REQUEST_GENERATION_TAG)
    detail = _failure_detail(context)
    message = _failure_message(context, detail)
    _run_async(
        _handle_failure_side_effects(
            context,
            kor_travel_map_client,
            request_id,
            request_generation,
            message,
            detail,
        )
    )
    context.log.error(message)
    return SkipReason(message)


FEATURE_UPDATE_JOBS: Final = [feature_update_request_worker_job]
"""feature update request queue 실행 job 목록."""

FEATURE_UPDATE_SENSORS: Final = [
    feature_update_request_queue_sensor,
    feature_update_request_failure_sensor,
]
"""feature update request queue 관련 sensor 목록."""


def _run_async(awaitable: Awaitable[_T]) -> _T:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_await_value(awaitable))
    raise RuntimeError("Dagster sensor 평가는 running event loop 밖에서 호출해야 함.")


async def _await_value(awaitable: Awaitable[_T]) -> _T:
    return await awaitable


def _resource_object(
    context: object,
    name: str,
    *,
    default: object = _MISSING,
) -> object:
    resources = cast(Any, context).resources
    if not hasattr(resources, name):
        if default is not _MISSING:
            return default
        raise AttributeError(f"Dagster resource 없음: {name}")
    return getattr(resources, name)


def _run_config_for_request(request: "FeatureUpdateRequest") -> dict[str, object]:
    return {
        "ops": {
            "execute_feature_update_request": {
                "config": {
                    "request_id": request.request_id,
                    "request_generation": _request_generation(request),
                }
            }
        }
    }


def _run_request_for_request(request: "FeatureUpdateRequest") -> RunRequest:
    return RunRequest(
        run_key=_run_key_for_request(request),
        run_config=_run_config_for_request(request),
        tags=_tags_for_request(request),
    )


def _run_key_for_request(request: "FeatureUpdateRequest") -> str:
    return f"feature-update:{request.request_id}:{_request_generation(request)}"


def _request_generation(request: "FeatureUpdateRequest") -> int:
    return request.generation


def _parse_request_generation(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _tags_for_request(request: "FeatureUpdateRequest") -> dict[str, str]:
    return {
        FEATURE_UPDATE_REQUEST_ID_TAG: request.request_id,
        FEATURE_UPDATE_REQUEST_GENERATION_TAG: str(_request_generation(request)),
        FEATURE_UPDATE_RUN_MODE_TAG: request.run_mode,
        FEATURE_UPDATE_SCOPE_TYPE_TAG: request.scope_type,
    }


def _execution_metadata(
    result: "FeatureUpdateExecutionResult",
) -> dict[str, object]:
    return {
        "request_id": result.request.request_id,
        "status": result.status,
        "scope_type": result.request.scope_type,
        "run_mode": result.request.run_mode,
        "refresh_scope_count": len(result.plan.refresh_scopes),
        "skipped_scope_count": len(result.plan.skipped_scopes),
        "result_count": len(result.results),
        "loaded_count": sum(item.loaded_count for item in result.results),
        "provider_dataset_memberships": [
            {
                "provider_dataset_id": scope.provider_dataset_id,
                "sync_scope": scope.sync_scope,
                "operation_key": scope.operation_key,
            }
            for scope in result.plan.refresh_scopes
        ],
        "error_message": result.error_message,
    }


async def _reschedule_after_transient_failure(
    context: OpExecutionContext,
    client: "AsyncKorTravelMapClient",
    request_id: str,
    request_generation: int,
    summary: FailureSummary,
    *,
    stage: str | None,
) -> dict[str, object]:
    """일시 DB 실패를 backoff 재발행으로 바꾼다. 상한을 넘었으면 종결하고 run을 실패시킨다.

    재발행에 성공하면 run은 **성공**으로 끝난다 — 할 일을 미뤘을 뿐 실패가 아니고, 실패 run은
    failure sensor·알림을 부른다. 원인과 다음 발행 시각은 Map DB import job event
    (``FEATURE_UPDATE_RETRY_SCHEDULED``)와 이 op의 output metadata에 남는다.
    """
    max_retries = _max_retries_for_stage(stage)
    failure_metadata: dict[str, str | int | None] = {
        "request_id": request_id,
        "failure_class": summary.failure_class,
        "db_failure": summary.db_failure,
        "stage": stage,
        "error": summary.describe(),
    }
    try:
        outcome = await _with_db_retries(
            lambda: client.reschedule_update_request_after_failure(
                request_id,
                owner_dagster_run_id=context.run_id,
                expected_request_generation=request_generation,
                failure=summary,
                stage=stage,
                max_retries=max_retries,
            )
        )
    except Exception as exc:
        # 재발행 기록 자체가 실패했다(DB가 아직 흔들린다). run을 실패시키되 metadata에 일시 실패임을
        # 남긴다 — failure sensor가 그것을 보고 request를 닫지 않고 재발행한다.
        raise Failure(
            description=f"일시 DB 실패 뒤 재발행 기록도 실패했다: {summary.describe()}",
            metadata={**failure_metadata, "reschedule_error": type(exc).__name__},
        ) from exc
    if outcome is None:
        # 그 사이 상태가 바뀌었다(취소·다른 경로의 종결·lock 경합 requeue로 generation 전진).
        # 단 이 generation이 ``failed``로 끝나 있으면 run도 실패해야 한다 — executor가 결정적
        # 실패를 이미 ``failed``로 닫은 뒤 lock 정리 중 연결이 끊겨 여기 온 경우다. 성공으로
        # 끝내면 실패한 요청의 run이 SUCCESS로 보이고 failure sensor 알림이 사라진다(#1544 리뷰).
        # metadata에 ``failure_class``를 싣지 않는다 — failure sensor는 이미 닫힌 request에
        # 아무것도 하지 않고 알림만 보낸다.
        #
        # 앞선 시도가 상한 소진(``failed``)을 commit하고 그 COMMIT 응답만 잃은 경우도 여기 온다.
        # 이때 맞춰지는 것은 **run 상태뿐**이다 — relay ``failed``·target ``last_failed_at``·소진
        # event는 상태 전이 뒤 후처리가 돌기 전에 예외가 나서 아무도 쓰지 않고, failure sensor도
        # 닫힌 request를 건드리지 않는다. ``FeatureUpdateTerminalizationFailed`` 종결의 COMMIT
        # 응답을 잃은 경우도 같다. 여기서 후처리를 그냥 다시 내지 않는 까닭: executor 자신이
        # 종결한 경우(위, relay를 같은 transaction에 이미 썼다)에 다시 내면 ``error_code``가 다른
        # ``failed`` relay가 하나 더 생긴다. relay 종결 여부를 보고 빠진 후처리만 다시 내는
        # reconciler는 아직 없다(드문 경로 — COMMIT 순간의 연결 단절, #1551 남은 위험).
        current = await _with_db_retries(lambda: client.get_update_request(request_id))
        if (
            current is not None
            and current.generation == request_generation
            and current.status == "failed"
        ):
            raise Failure(
                description=current.error_message or summary.describe(),
                metadata={
                    "request_id": request_id,
                    "status": "failed",
                    "stage": stage,
                    "transient_error_after_terminal": summary.describe(),
                },
            )
        metadata: dict[str, object] = {**failure_metadata, "status": "state_changed"}
        context.log.warning(
            "feature update request 일시 실패 뒤 상태가 이미 바뀌어 재발행하지 않았다: "
            "request_id=%s",
            request_id,
        )
        context.add_output_metadata(metadata)
        return metadata
    if not outcome.rescheduled:
        raise Failure(
            description=outcome.request.error_message or summary.describe(),
            metadata={**failure_metadata, "retry_count": outcome.request.retry_count},
        )
    next_at = outcome.request.next_dispatch_at
    metadata = {
        **failure_metadata,
        "status": "retry_scheduled",
        "retry_count": outcome.request.retry_count,
        "next_dispatch_at": next_at.isoformat() if next_at is not None else None,
    }
    context.log.warning(
        "feature update request 일시 실패 — 재발행 예약: request_id=%s retry=%s next=%s error=%s",
        request_id,
        outcome.request.retry_count,
        metadata["next_dispatch_at"],
        summary.describe(),
    )
    context.add_output_metadata(metadata)
    return metadata


#: 실행이 provider 갱신을 시작한 뒤의 일시 실패는 재발행할 때마다 provider 호출을 처음부터
#: 다시 한다(앞서 commit된 scope도). 쿼터가 좁은 상류(data.go.kr·OpiNet)를 위해 그 재발행 수를
#: 줄인다(적대 리뷰 2026-11-24). claim·scope 해석 단계의 실패는 상류를 부르지 않았다.
#:
#: 상한은 request의 **누적** ``retry_count``에 건다 — launch 실패·claim 전 일시 실패의 재발행도
#: 함께 센다(#1551 결정). 그래서 앞서 재발행이 2회 쌓인 request는 provider 단계의 첫 일시 실패에서
#: 재발행 없이 닫힌다. 단계마다 따로 세려면 열이 하나 더 필요하고(migration), 이미 재발행을
#: 거듭한 요청을 provider 단계에서 더 미루지 않는 편이 상류 쿼터에도 안전하다. 종결 메시지는 상한과
#: 누적을 함께 적는다(``재발행 상한 2회 소진(누적 4회): …``).
_PROVIDER_STAGE_MAX_RETRIES: Final[int] = 2
_DB_CALL_RETRY_DELAYS_SECONDS: Final[tuple[float, ...]] = (2.0, 5.0)


def _max_retries_for_stage(stage: str | None) -> int:
    if stage is not None and (stage.startswith("refreshing:") or stage == "finalize"):
        return min(_PROVIDER_STAGE_MAX_RETRIES, FEATURE_UPDATE_MAX_RETRIES)
    return FEATURE_UPDATE_MAX_RETRIES


async def _with_db_retries(call: Callable[[], Awaitable[_T]]) -> _T:
    """재발행·종결 기록을 일시 DB 실패에 한해 짧게 몇 번 더 시도한다(2·5초 뒤).

    그 기록도 lock 경합이나 연결 회복 중에 실패할 수 있다 — 한 번에 포기하면 request가
    ``running``으로 남고 failure sensor가 원인을 모른 채 닫는다.
    """
    for delay in (*_DB_CALL_RETRY_DELAYS_SECONDS, None):
        try:
            return await call()
        except Exception as exc:
            if delay is None or summarize_failure(exc).failure_class != "transient_db":
                raise
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover


def _failure_detail(context: RunFailureSensorContext) -> dict[str, str]:
    return run_failure_detail(getattr(context, "failure_event", None))


def _failure_message(
    context: RunFailureSensorContext, detail: dict[str, str] | None = None
) -> str:
    """Dagster가 남긴 실패 원인(실패 step·오류 타입·메시지)을 담은 한 줄.

    종전에는 ``run_id``와 ``request_id``만 실었다 — 큐 요청의 ``error_message``가 원인 없이 그 한
    줄로
    남았다(감사 §1.2). 원인은 ``RUN_FAILURE`` 이벤트의 ``first_step_failure_event``에서 storage를
    다시
    읽지 않고 꺼낸다(:mod:`.run_failure_detail`).
    """
    run = context.dagster_run
    request_id = run.tags.get(FEATURE_UPDATE_REQUEST_ID_TAG)
    suffix = f" request_id={request_id}" if request_id else ""
    detail = _failure_detail(context) if detail is None else detail
    head = f"Dagster feature update worker failed: run_id={run.run_id}{suffix}"
    body = failure_detail_text(detail)
    return f"{head} — {body}" if body else head


async def _handle_failure_side_effects(
    context: RunFailureSensorContext,
    kor_travel_map_client: object,
    request_id: str | None,
    request_generation: str | None,
    message: str,
    detail: dict[str, str] | None = None,
) -> None:
    if request_id:
        client = cast("AsyncKorTravelMapClient", kor_travel_map_client)
        try:
            expected_generation = (
                _parse_request_generation(request_generation)
                if request_generation is not None
                else None
            )
            if expected_generation is None:
                raise ValueError("feature update failure run에 request generation tag가 없음")
            # 상태 전이와 후처리 전부를 ADR-112 run-status 예산 안에 묶는다. 마감이 없으면 상태
            # 전이가 Dagster 엔진 기본값(``lock_timeout`` 30초 — 행 두 개면 그 두 배)으로 돈다.
            with transaction_deadline(time.monotonic() + _FAILURE_SENSOR_DB_BUDGET_SECONDS):
                async with asyncio.timeout(
                    _FAILURE_SENSOR_DB_BUDGET_SECONDS + _CLIENT_TIMEOUT_GRACE_SECONDS
                ):
                    await client.fail_update_request(
                        request_id,
                        owner_dagster_run_id=context.dagster_run.run_id,
                        expected_request_generation=expected_generation,
                        error_message=message,
                        failure_payload={"source": "dagster_run_failure", **(detail or {})},
                        # op가 재발행을 기록하지 못하고 죽었을 때도 op와 같은 상한을 쓴다 — provider
                        # 갱신 단계면 2회다. 기본 5회를 쓰면 쿼터가 좁은 상류를 세 번 더 처음부터
                        # 부른다.
                        max_retries=_max_retries_for_stage((detail or {}).get("stage")),
                    )
        except Exception as exc:
            context.log.error(
                "feature update request 실패 상태 반영 실패: request_id=%s error_type=%s error=%s",
                request_id,
                type(exc).__name__,
                exc,
            )
    await _notify_failure(context, request_id=request_id, message=message)


async def _notify_failure(
    context: RunFailureSensorContext,
    *,
    request_id: str | None,
    message: str,
) -> None:
    notifier = _resource_object(context, "feature_update_failure_notifier", default=None)
    if not callable(notifier):
        return
    payload: Mapping[str, str | None] = {
        "request_id": request_id,
        "run_id": context.dagster_run.run_id,
        "job_name": context.dagster_run.job_name,
        "message": message,
    }
    try:
        result = cast(Callable[[Mapping[str, str | None]], object], notifier)(payload)
        if inspect.isawaitable(result):
            await cast(Awaitable[object], result)
    except Exception as exc:
        context.log.error("feature update 실패 알림 전송 실패: %s", exc)
