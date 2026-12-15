"""Map 운영 화면의 읽기 전용 Dagster 투영. 명령 판정은 실행기와 공유한다."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from time import perf_counter, time
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from kortravelcommon.dagster_run_scope import matches_run
from kortravelcommon.ops import models as ops

from kortravelmap.api import dagster_graphql, ops_actions
from kortravelmap.api.auth import OpsOperatorContext, require_ops_scope
from kortravelmap.api.dagster_http import settings_from_request
from kortravelmap.api.ops_failures import trigger_of
from kortravelmap.api.response import request_id
from kortravelmap.api.routers.ops_actions import action_principal, ops_dagster_client

router = APIRouter(prefix="/dagster", tags=["ops-pipeline"])
_Read = Annotated[OpsOperatorContext, Depends(require_ops_scope("ops:read"))]

# 로그 본문·오류 원문·실행 설정을 조회하지 않는다. 실행 판정 필드는 KtOpsRunForAction과 같다.
_RUN = """
query MapOpsRunDetail($runId: ID!) {
  runOrError(runId: $runId) {
    __typename
    ... on Run {
      runId jobName status canTerminate mode solidSelection stepKeysToExecute
      assetSelectionCount assetCheckSelectionCount
      repositoryOrigin { repositoryLocationName repositoryName }
      creationTime startTime endTime updateTime parentRunId rootRunId
      tags { key value }
      stepStats { stepKey status startTime endTime attempts { startTime endTime } }
    }
  }
}
"""

_SCHEDULES = """
query MapOpsSchedules(
  $repositorySelector: RepositorySelector!, $scheduleTicksAfter: Float!, $sensorTicksAfter: Float!
) {
  repositoryOrError(repositorySelector: $repositorySelector) {
    __typename
    ... on Repository {
      name location { name }
      schedules {
        name pipelineName defaultStatus cronSchedule executionTimezone canReset
        scheduleState {
          ...MapOpsState
          nextTick { timestamp }
          ticks(limit: 1, afterTimestamp: $scheduleTicksAfter) { status timestamp runIds }
        }
      }
      sensors {
        name defaultStatus canReset minIntervalSeconds targets { pipelineName }
        sensorState {
          ...MapOpsState
          ticks(limit: 1, afterTimestamp: $sensorTicksAfter) { status timestamp runIds }
        }
      }
    }
  }
}
fragment MapOpsState on InstigationState {
  status repositoryName repositoryLocationName
}
"""


def _error(code: str = "DAGSTER_QUERY_FAILED", status: int = 502) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": "Dagster 조회에 실패했습니다."})


async def _read(
    request: Request,
    run_id: str | None = None,
) -> tuple[dagster_graphql.DagsterUrls, dict[str, Any], ops.OpsMeta]:
    started = perf_counter()
    try:
        urls = dagster_graphql.dagster_urls(settings_from_request(request))
        payload = await dagster_graphql.post_graphql(
            client=ops_dagster_client(request),
            graphql_url=urls.graphql_url,
            variables={"runId": run_id}
            if run_id is not None
            else {
                "repositorySelector": urls.repository_selector(),
                **dagster_graphql.tick_window_variables(),
            },
            query=_RUN if run_id is not None else _SCHEDULES,
        )
    except httpx.RequestError as exc:
        raise _error("DAGSTER_UNAVAILABLE", 503) from exc
    except (httpx.HTTPStatusError, ValueError) as exc:
        raise _error() from exc
    data = payload.get("data")
    if payload.get("errors") or not isinstance(data, dict):
        raise _error()
    now = datetime.now(UTC)
    meta = ops.OpsMeta(
        request_id=request_id(request),
        duration_ms=int((perf_counter() - started) * 1000),
        generated_at=now,
        sources=[ops.OpsSourceStatus(name="dagster", status="ok", checked_at=now)],
    )
    return urls, data, meta


def _instant(value: float | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value is not None else None


def _step(row: dict[str, Any]) -> ops.OpsStep:
    statuses: dict[str | None, ops.StepStatus] = {
        None: "PENDING",
        "SUCCESS": "SUCCEEDED",
        "FAILURE": "FAILED",
        "SKIPPED": "SKIPPED",
        "IN_PROGRESS": "RUNNING",
    }
    status = statuses[row["status"]]
    attempts = row["attempts"]
    return ops.OpsStep(
        step_key=row["stepKey"],
        status=status,
        started_at=_instant(row.get("startTime")),
        ended_at=_instant(row.get("endTime")),
        attempts=[
            ops.OpsStepAttempt(
                n=n,
                started_at=_instant(attempt.get("startTime")),
                ended_at=_instant(attempt.get("endTime")),
                status=status if n == len(attempts) else "FAILED",
            )
            for n, attempt in enumerate(attempts, 1)
        ],
    )


@router.get("/run-details/{run_id}")
async def get_ops_run(
    request: Request,
    response: Response,
    context: _Read,
    run_id: Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-]{1,128}$")],
) -> ops.OpsEnvelope[ops.OpsRunDetail]:
    urls, data, meta = await _read(request, run_id)
    row = dagster_graphql.as_dict(data.get("runOrError"))
    if row.get("__typename") not in ("Run", "RunNotFoundError"):
        raise _error()
    if row.get("__typename") != "Run" or not matches_run(
        row, location=urls.repository_location_name, repository=urls.repository_name,
        expected_run_id=run_id,
    ):
        raise _error("DAGSTER_RUN_NOT_FOUND", 404)
    try:
        if (
            not isinstance(row.get("tags"), list)
            or not isinstance(row.get("jobName"), str)
            or not row["jobName"]
            or any(
                not isinstance(tag, dict) or not isinstance(tag.get("key"), str)
                for tag in row["tags"]
            )
        ):
            raise _error()
        facts = ops_actions.RunFacts.from_run(row)
        started, ended = _instant(row.get("startTime")), _instant(row.get("endTime"))
        elapsed = (ended or meta.generated_at or datetime.now(UTC)) - started if started else None
        kind, name = trigger_of(facts.tags)
        limit = facts.tags.get("dagster/max_runtime", "")
        run = ops.OpsRun(
            run_id=run_id,
            job_key=f"{urls.repository_location_name}:{row['jobName']}",
            status=row["status"],
            created_at=_instant(row.get("creationTime")),
            started_at=started,
            ended_at=ended,
            elapsed_ms=max(0, int(elapsed.total_seconds() * 1000)) if elapsed is not None else None,
            max_runtime_ms=int(limit) * 1000
            if limit.isascii() and limit.isdigit() and len(limit) <= 9
            else None,
            trigger=ops.OpsRunTrigger(
                kind=kind, name=name if kind in {"schedule", "sensor"} else None
            ),
            parent_run_id=row.get("parentRunId"),
            root_run_id=row.get("rootRunId"),
            attempt=None,
            tags={},
            process=None,
            src_ver=str(row["updateTime"]),
        )
        steps = [_step(step) for step in row["stepStats"]]
        failure = None
        if run.status == "FAILURE":
            # 오류 원문 대신 공개 분류와 실패한 단계만 노출한다.
            failed = [step for step in steps if step.status == "FAILED"]
            reason = facts.tags.get("dagster/failure_reason")
            if reason not in (
                "STEP_FAILURE",
                "RUN_EXCEPTION",
                "START_TIMEOUT",
                "UNEXPECTED_TERMINATION",
                "RUN_WORKER_RESTART",
                "JOB_INITIALIZATION_FAILURE",
            ):
                reason = "STEP_FAILURE" if failed else "UNKNOWN"
            failure = ops.OpsRunFailure(
                reason=reason,
                chain=[ops.OpsFailureChainRun(level="run", code=reason, at=ended)],
            )
            if len(failed) == 1:
                step = failed[0]
                failure.chain.append(
                    ops.OpsFailureChainStep(
                        level="step",
                        step_key=step.step_key,
                        attempt=len(step.attempts) or None,
                        at=step.ended_at,
                    )
                )
        detail = ops.OpsRunDetail(
            run=run,
            steps=steps,
            stall=None,
            failure=failure,
            signature=None,
            same_signature_count_30d=None,
            event_cursor=None,
            allowed_actions=ops_actions.run_allowed_actions(
                facts=facts, principal=action_principal(request, context)
            ),
        )
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError) as exc:
        raise _error() from exc
    response.headers["Cache-Control"] = "no-store"
    return ops.OpsEnvelope(data=detail, meta=meta)


def _schedule(
    urls: dagster_graphql.DagsterUrls,
    principal: ops_actions.ActionPrincipal,
    kind: Literal["schedule", "sensor"],
    row: dict[str, Any],
) -> ops.OpsScheduleItem:
    state = row[f"{kind}State"]
    if (
        not row["name"]
        or state["repositoryName"] != urls.repository_name
        or state["repositoryLocationName"] != urls.repository_location_name
    ):
        raise _error()
    status, default = state["status"], row["defaultStatus"]
    if kind == "schedule":
        job = row.get("pipelineName")
        allowed = ops_actions.schedule_allowed_actions(
            status=status,
            default_status=default,
            principal=principal,
        )
        if not job:
            allowed = [item for item in allowed if item.action != "job.launch"]
    else:
        targets = row.get("targets") or []
        job = targets[0]["pipelineName"] if len(targets) == 1 else None
        allowed = ops_actions.sensor_allowed_actions(status=status, principal=principal)
    last = None
    if state["ticks"]:
        tick = state["ticks"][0]
        runs = tick.get("runIds")
        last = ops.OpsTickSummary(
            status=tick["status"],
            at=_instant(tick["timestamp"]),
            run_id=runs[0] if runs else None,
            error_code=None,
        )
    next_tick_at = None
    if kind == "schedule":
        if next_tick := state.get("nextTick"):
            next_tick_at = _instant(next_tick["timestamp"])
    elif status == "RUNNING" and state["ticks"]:
        # Dagster 1.13의 sensor nextTick은 창 없이 get_ticks를 다시 호출한다.
        # 같은 계산을 이미 조회한 마지막 tick에 적용하고 지난 시각은 노출하지 않는다.
        next_timestamp = state["ticks"][0]["timestamp"] + row["minIntervalSeconds"]
        if next_timestamp >= time():
            next_tick_at = _instant(next_timestamp)
    return ops.OpsScheduleItem(
        name=row["name"],
        kind=kind,
        status=status,
        default_status=default,
        repository=urls.repository_name,
        code_location=urls.repository_location_name,
        job_key=f"{urls.repository_location_name}:{job}" if job else None,
        cron=row.get("cronSchedule"),
        timezone=row.get("executionTimezone"),
        flags=ops.OpsScheduleFlags(override=row["canReset"], overdue=False),
        holds=[],
        last_tick=last,
        next_tick_at=next_tick_at,
        src_ver=f"{status}:{last.at.isoformat() if last and last.at else ''}",
        allowed_actions=allowed,
    )


@router.get("/schedules")
async def get_ops_schedules(
    request: Request,
    response: Response,
    context: _Read,
) -> ops.OpsEnvelope[ops.OpsScheduleList]:
    urls, data, meta = await _read(request)
    repo = dagster_graphql.as_dict(data.get("repositoryOrError"))
    if (
        repo.get("__typename") != "Repository"
        or repo.get("name") != urls.repository_name
        or dagster_graphql.as_dict(repo.get("location")).get("name")
        != urls.repository_location_name
    ):
        raise _error()
    principal = action_principal(request, context)
    try:
        items = [_schedule(urls, principal, "schedule", row) for row in repo["schedules"]]
        items.extend(_schedule(urls, principal, "sensor", row) for row in repo["sensors"])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError) as exc:
        raise _error() from exc
    # 명령 대상은 종류와 이름뿐이다. 중복이면 어느 행에도 동작을 제시하지 않는다.
    counts = Counter((item.kind, item.name) for item in items)
    for item in items:
        if counts[item.kind, item.name] != 1:
            item.allowed_actions.clear()
    response.headers["Cache-Control"] = "no-store"
    return ops.OpsEnvelope(data=ops.OpsScheduleList(items=items), meta=meta)
