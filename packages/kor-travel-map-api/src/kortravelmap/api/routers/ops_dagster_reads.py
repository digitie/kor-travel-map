"""Map 운영 화면의 읽기 전용 Dagster 투영 — 공용 읽기 router(parity §3.5)의 reader.

경로·envelope·problem+json은 common ``build_ops_read_router``가 맞추고
(``GET {ops}/dagster/runs/{id}``·``GET {ops}/dagster/schedules``, 조립은
:mod:`kortravelmap.api.routers.ops_read`), 이 모듈은 조회 몸체만 갖는다. 명령 판정은
실행기와 공유한다(:mod:`kortravelmap.api.ops_actions`).

스케줄 행은 운영 cron override(parity G5 — ``default_cron``·``override_cron``·
``override_effective``·``note``)와 ``schedule.set_cron``·``schedule.clear_cron``
동작을 싣는다. override 저장소(Map DB)를 못 읽으면 override 칸을 비우고(판정 불가)
``meta.sources``에 ``map_db`` 불통을 남긴다.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter, time
from typing import Annotated, Any, Final, Literal

import httpx
from fastapi import Depends, Request
from kortravelcommon.dagster_diagnostics import step_status
from kortravelcommon.dagster_run_scope import matches_run
from kortravelcommon.ops import models as ops
from kortravelcommon.ops.read_router import OpsReadError, OpsReadQuery, OpsReadResult
from kortravelcommon.ops.redaction import redact_text
from kortravelmap.core.feature_operation import EXECUTION_SCOPES_TAG
from kortravelmap.infra.provider_refresh_policy_repo import list_operation_refresh_states

from kortravelmap.api import dagster_graphql, dagster_schedule_service, ops_actions
from kortravelmap.api.auth import OpsOperatorContext, require_ops_scope
from kortravelmap.api.dagster_http import settings_from_request
from kortravelmap.api.ops_failures import trigger_of
from kortravelmap.api.routers.ops_actions import action_principal, ops_dagster_client

_RUN_ID: Final = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")


@dataclass(frozen=True)
class MapReadPrincipal:
    """공용 읽기 router의 주체 — 인증 결과와 요청(설정·Dagster client·DB)을 함께 쥔다."""

    request: Request
    context: OpsOperatorContext

    @property
    def action(self) -> ops_actions.ActionPrincipal:
        return action_principal(self.request, self.context)


async def read_principal(
    request: Request,
    context: Annotated[OpsOperatorContext, Depends(require_ops_scope("ops:read"))],
) -> MapReadPrincipal:
    """``build_ops_read_router(authenticate=...)`` — ``ops:read`` scope가 있어야 한다."""
    return MapReadPrincipal(request, context)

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
        tags { key value }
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
          ticks(limit: 1, afterTimestamp: $sensorTicksAfter) {
            status timestamp runIds error { message }
          }
        }
      }
    }
  }
}
fragment MapOpsState on InstigationState {
  status repositoryName repositoryLocationName
}
"""


def _error(code: str = "DAGSTER_QUERY_FAILED", status: int = 503) -> OpsReadError:
    """Dagster 응답을 믿을 수 없다(형식·저장소 불일치) — 원문 없이 분류 코드만."""
    return OpsReadError(status, code)


async def _read(
    request: Request,
    run_id: str | None = None,
) -> tuple[dagster_graphql.DagsterUrls, dict[str, Any], ops.OpsMeta]:
    started = perf_counter()
    try:
        settings = settings_from_request(request)
    except Exception as exc:  # noqa: BLE001 — 설정 오류는 원천 불통으로 본다
        raise _error("DAGSTER_UNAVAILABLE") from exc
    try:
        urls = dagster_graphql.dagster_urls(settings)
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
        raise _error("DAGSTER_UNAVAILABLE") from exc
    except (httpx.HTTPStatusError, ValueError) as exc:
        raise _error() from exc
    data = payload.get("data")
    if payload.get("errors") or not isinstance(data, dict):
        raise _error()
    now = datetime.now(UTC)
    meta = ops.OpsMeta(
        request_id="-",
        duration_ms=int((perf_counter() - started) * 1000),
        generated_at=now,
        sources=[ops.OpsSourceStatus(name="dagster", status="ok", checked_at=now)],
    )
    return urls, data, meta


def _instant(value: float | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value is not None else None


def _step(row: dict[str, Any]) -> ops.OpsStep:
    status = step_status(row["status"])
    if status is None:
        raise KeyError(row["status"])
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


async def read_run(query: OpsReadQuery) -> OpsReadResult:
    """``GET {ops}/dagster/runs/{run_id}`` reader(옛 ``/dagster/run-details/{id}``)."""
    principal: MapReadPrincipal = query.principal
    request, context = principal.request, principal.context
    run_id = query.path["run_id"]
    if not _RUN_ID.match(run_id):
        raise OpsReadError(422, "INVALID_QUERY")
    urls, data, meta = await _read(request, run_id)
    row = dagster_graphql.as_dict(data.get("runOrError"))
    if row.get("__typename") not in ("Run", "RunNotFoundError"):
        raise _error()
    if row.get("__typename") != "Run" or not matches_run(
        row, location=urls.repository_location_name, repository=urls.repository_name,
        expected_run_id=run_id,
    ):
        raise OpsReadError(404, "NOT_FOUND")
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
    return OpsReadResult(data=detail, sources=meta.sources, generated_at=meta.generated_at)


def _tick_error(tick: dict[str, Any]) -> str | None:
    """sensor tick 오류의 가린 첫 줄(300자). 원문 stack은 싣지 않는다."""
    error = tick.get("error")
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str) or not message.strip():
        return None
    first = redact_text(message.strip().splitlines()[0])
    return first[:300]


def _schedule(
    urls: dagster_graphql.DagsterUrls,
    principal: ops_actions.ActionPrincipal,
    kind: Literal["schedule", "sensor"],
    row: dict[str, Any],
    overrides: dict[str, str] | None,
    refresh_states: dict[str, dict[str, bool]],
) -> ops.OpsScheduleItem:
    state = row[f"{kind}State"]
    if (
        not row["name"]
        or state["repositoryName"] != urls.repository_name
        or state["repositoryLocationName"] != urls.repository_location_name
    ):
        raise _error()
    status, default = state["status"], row["defaultStatus"]
    cron = dagster_graphql.cron_text(row.get("cronSchedule"))
    default_cron: str | None = None
    override_cron: str | None = None
    override_effective: bool | None = None
    note: str | None = None
    if kind == "schedule":
        default_cron = dagster_graphql.default_cron_for_schedule(row["name"], cron)
        note = dagster_graphql.schedule_note(row["name"], default_cron)
        if overrides is not None:
            override_cron = overrides.get(row["name"])
            override_effective = None if override_cron is None else override_cron == cron
        job = row.get("pipelineName")
        policy_disabled = dagster_schedule_service.schedule_policy_disabled(
            refresh_states,
            job_name=job,
            execution_scopes_tag=dagster_graphql.definition_tag(row, EXECUTION_SCOPES_TAG),
        )
        if policy_disabled:
            # 공용 화면은 막힌 이유를 코드로만 보인다. 행의 안내로 뜻을 함께 보인다.
            policy_note = dagster_schedule_service.POLICY_DISABLED_MESSAGE
            note = f"{policy_note} {note}" if note else policy_note
        allowed = ops_actions.schedule_allowed_actions(
            status=status,
            default_status=default,
            principal=principal,
            override_cron=override_cron,
            current_cron=cron,
            policy_disabled=policy_disabled,
        )
        if overrides is None:
            # override 저장소를 못 읽었다 — 저장·해제 판정을 하지 않는다.
            for item in allowed:
                if item.action in ("schedule.set_cron", "schedule.clear_cron"):
                    item.disabled_reason = "OVERRIDE_STORE_UNAVAILABLE"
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
        message = _tick_error(tick)
        last = ops.OpsTickSummary(
            status=tick["status"],
            at=_instant(tick["timestamp"]),
            run_id=runs[0] if runs else None,
            error_code="TICK_FAILED" if message else None,
            error_message=message,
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
        cron=cron,
        timezone=row.get("executionTimezone"),
        flags=ops.OpsScheduleFlags(override=row["canReset"], overdue=False),
        holds=[],
        last_tick=last,
        next_tick_at=next_tick_at,
        src_ver=f"{status}:{last.at.isoformat() if last and last.at else ''}",
        allowed_actions=allowed,
        default_cron=default_cron,
        override_cron=override_cron,
        override_effective=override_effective,
        note=note,
    )


async def _schedule_overrides(request: Request) -> dict[str, str] | None:
    """운영 cron override(Map DB). 못 읽으면 None — 화면은 override 판정 불가로 그린다."""
    loader = getattr(request.app.state, "ops_schedule_overrides_loader", None)
    try:
        if loader is not None:
            result: dict[str, str] = await loader()
            return result
        from sqlalchemy.ext.asyncio import AsyncSession

        from kortravelmap.api.db import get_engine

        async with AsyncSession(await get_engine()) as session:
            return await dagster_schedule_service.schedule_overrides(session)
    except Exception:  # noqa: BLE001 — 저장소 불통은 판정 불가로만 드러낸다
        return None


async def _refresh_states(request: Request) -> dict[str, dict[str, bool]]:
    """갱신 정책. 못 읽으면 빈 값이다. 막는 판정은 명령을 실행할 때 다시 한다."""
    loader = getattr(request.app.state, "ops_refresh_states_loader", None)
    try:
        if loader is not None:
            result: dict[str, dict[str, bool]] = await loader()
            return result
        from sqlalchemy.ext.asyncio import AsyncSession

        from kortravelmap.api.db import get_engine

        async with AsyncSession(await get_engine()) as session:
            return await list_operation_refresh_states(session)
    except Exception:  # noqa: BLE001 — 저장소 불통은 화면을 막지 않는다
        return {}


async def read_schedules(query: OpsReadQuery) -> OpsReadResult:
    """``GET {ops}/dagster/schedules`` reader."""
    principal_view: MapReadPrincipal = query.principal
    request, context = principal_view.request, principal_view.context
    urls, data, meta = await _read(request)
    overrides = await _schedule_overrides(request)
    refresh_states = await _refresh_states(request)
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
        items = [
            _schedule(urls, principal, "schedule", row, overrides, refresh_states)
            for row in repo["schedules"]
        ]
        items.extend(
            _schedule(urls, principal, "sensor", row, overrides, refresh_states)
            for row in repo["sensors"]
        )
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError) as exc:
        raise _error() from exc
    # 명령 대상은 종류와 이름뿐이다. 중복이면 어느 행에도 동작을 제시하지 않는다.
    counts = Counter((item.kind, item.name) for item in items)
    for item in items:
        if counts[item.kind, item.name] != 1:
            item.allowed_actions.clear()
    now = meta.generated_at or datetime.now(UTC)
    sources = [
        *(meta.sources or []),
        ops.OpsSourceStatus(
            name="map_db",
            status="ok" if overrides is not None else "unavailable",
            checked_at=now,
            reason=None if overrides is not None else "OVERRIDE_STORE_UNAVAILABLE",
        ),
    ]
    return OpsReadResult(
        data=ops.OpsScheduleList(items=items), sources=sources, generated_at=meta.generated_at
    )
