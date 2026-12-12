"""운영 동작 ``POST {ops}/actions``(설계 §4.9) — common ``ActionStore``가 유일한 쓰기 경로다.

한 동작은 언제나 같은 길을 지난다(신규 ``/v1/ops/actions``와 종전 schedule 명령 facade 모두).

1. **입력 판정(저장 전)**: ``Idempotency-Key``(UUID v4/v7) → 동작 등록 여부 → target 종류 →
   **역할**(관리자 BFF만, 파괴적 동작은 ``KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED``) →
   **tier 확인**(common ``check_confirmation`` — 2는 사유 5자, 3은 정확 문구) → 매개변수.
   하나라도 어긋나면 ``rejected``(422·403·404)이고 저장하지 않는다 — 고친 재시도가 같은 키를
   쓸 수 있다.
2. ``ActionStore.begin`` — ``replay``(같은 actor·키·본문: 저장 결과를 같은 HTTP 상태와
   ``Idempotency-Replayed: true``로) · ``in_progress``(409 ``IDEMPOTENCY_IN_PROGRESS``) ·
   ``mismatch``(409 ``IDEMPOTENCY_KEY_MISMATCH``) · ``new``(처리).
3. 처리기 실행(lease heartbeat 20초) → 결과 5종 → ``ActionStore.complete``(결과 저장 +
   원장 ``action`` 이벤트가 한 transaction). Dagster 응답을 못 받으면 ``unknown``(202)이다.
4. ``GET {ops}/actions/{id}`` — 같은 actor의 기록. ``unknown``이면 상위를 다시 조회한 현재
   판정(``observed``)을 함께 준다. ``POST .../recover`` — 역할·tier를 **그 시점에 다시**
   확인한 뒤 ``reopen_for_recover``로 새 시도를 열어 같은 처리기를 recover 모드로 다시 부른다.
   Map 동작은 모두 재전송이 안전하다(run 상태 재조회·원본 run당 고정 재실행 키·파생 제출 키·
   schedule claim fencing). 저장된 ``params``에 가림 표식이 있으면 ``blocked``
   (``RECOVERY_NEEDS_OPERATOR``).

동작·tier(common ``DEFAULT_ACTION_TIERS``):

- ``run.cancel``(2, run, 파괴적) — Dagster ``terminateRun(SAFE_TERMINATE)``.
- ``run.force_terminate``(3, run, 파괴적) — ``CANCELING``에 머문 run만. 문구 = run_id 앞 8자.
- ``run.reexecute``(1, run) — common ``execute_run_action``. 원본 run당 재실행 1회(이미 있으면
  ``unchanged``).
- ``job.launch``(2, job·schedule) — job은 허용 목록(``KOR_TRAVEL_MAP_API_OPS_LAUNCHABLE_JOBS``)만,
  기본 설정. schedule은 그 schedule의 job을 schedule 설정으로 1회(종전 ``run`` 명령).
- ``schedule.start``·``schedule.stop``(1)·``schedule.reset``(2, 운영 상태 → 코드 기본 상태) —
  종전 감사 schedule 서비스(claim fencing) 경유.
- ``sensor.start``·``sensor.stop``(1).
- ``failure.ack``(0, ``params.memo`` 가림·500자)·``failure.mute``(2, ``params.hours`` 기본 24·
  최대 168)·``failure.unmute``(0).

schedule 동작은 ``ops.dagster_schedule_*`` 감사·claim 표를 그대로 쓴다(그 schedule의 동시 변경을
막는 도메인 기록). ``command_id`` = ``action_id``라 두 기록이 한 키로 이어진다. 운영자 동작
감사의 정본은 ``ops_action``이다.

Dagster run에 다는 tag(common ``run_tags``): ``kortravel/action_id``·``kortravel/actor``·
``kortravel/request_id``(``job.launch``). 제출 키는 common ``dagster_submission_key``다.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Literal
from uuid import UUID

from kortravelcommon.dagster_ops import RunAction, RunControlError, execute_run_action
from kortravelcommon.ops.action_store import (
    REPLAY_HEADERS,
    ActionRecord,
    ActionStore,
    params_need_operator,
)
from kortravelcommon.ops.actions import (
    DEFAULT_ACTION_TIERS,
    IDEMPOTENCY_IN_PROGRESS,
    IDEMPOTENCY_KEY_MISMATCH,
    MIN_REASON_CHARS,
    action_problem,
    check_confirmation,
    dagster_submission_key,
    force_terminate_phrase,
    parse_idempotency_key,
    result_http_status,
    run_tags,
)
from kortravelcommon.ops.dagster_bridge import DagsterUnavailable
from kortravelcommon.ops.models import (
    ActionOutcome,
    ActionRequest,
    ActionTarget,
    AllowedAction,
    to_kst_iso,
)
from kortravelcommon.ops.redaction import redact_text
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api import dagster_schedule_service
from kortravelmap.api.ops_failures import emit_signature_event

if TYPE_CHECKING:
    import httpx
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

    from kortravelmap.api.dagster_schema import DagsterScheduleCommandResponse
    from kortravelmap.api.ops_dagster import MapDagsterGraphQL
    from kortravelmap.api.settings import ApiSettings

__all__ = [
    "ACTION_SPECS",
    "ActionHttpResult",
    "ActionPrincipal",
    "ActionSpec",
    "HandlerResult",
    "OpsActionRecord",
    "OpsActionService",
    "failure_allowed_actions",
    "job_allowed_actions",
    "run_allowed_actions",
    "schedule_allowed_actions",
    "sensor_allowed_actions",
]

logger = logging.getLogger("kortravelmap.api.ops_actions")

ResultName = Literal["accepted", "unchanged", "blocked", "unknown", "rejected"]

ACTIVE_RUN_STATUSES: Final[frozenset[str]] = frozenset(
    {"NOT_STARTED", "QUEUED", "STARTING", "STARTED"}
)
_HANDLER_TIMEOUT_SECONDS: Final[float] = 150.0
_LEASE_RENEW_SECONDS: Final[float] = 20.0
#: 찾기→실행 잠금 대기 상한(초) — 처리기 상한보다 짧다(넘으면 unknown이 아니라 오류 → unknown).
_LAUNCH_LOCK_WAIT_SECONDS: Final[int] = 140
#: 동작 찾기→실행 직렬화 advisory 잠금 namespace(ASCII ``KTMA``; 원장 ``KTML``과 다르다).
ACTION_LOCK_NAMESPACE: Final[int] = 1263816001
MUTE_DEFAULT_HOURS: Final[int] = 24
MUTE_MAX_HOURS: Final[int] = 168
MEMO_MAX_CHARS: Final[int] = 500


@dataclass(frozen=True)
class ActionSpec:
    action: str
    tier: int
    target_kinds: frozenset[str]
    destructive: bool = False
    #: 응답이 비동기 효과(202)인가 — accepted의 HTTP 상태.
    asynchronous: bool = False


def _spec(
    action: str, *kinds: str, destructive: bool = False, asynchronous: bool = False
) -> ActionSpec:
    return ActionSpec(action, DEFAULT_ACTION_TIERS[action], frozenset(kinds), destructive,
                      asynchronous)


ACTION_SPECS: Final[Mapping[str, ActionSpec]] = {
    spec.action: spec
    for spec in (
        _spec("run.cancel", "run", destructive=True, asynchronous=True),
        _spec("run.force_terminate", "run", destructive=True),
        _spec("run.reexecute", "run", asynchronous=True),
        _spec("job.launch", "job", "schedule", asynchronous=True),
        _spec("schedule.start", "schedule"),
        _spec("schedule.stop", "schedule"),
        _spec("schedule.reset", "schedule"),
        _spec("sensor.start", "sensor"),
        _spec("sensor.stop", "sensor"),
        _spec("failure.ack", "failure"),
        _spec("failure.mute", "failure"),
        _spec("failure.unmute", "failure"),
    )
}


# 역할 ----------------------------------------------------------------------
@dataclass(frozen=True)
class ActionPrincipal:
    """동작 역할 판정 입력(설계 §10 "동작 권한" — 앱 역할 정책).

    Map의 역할은 둘이다: 관리자 BFF 세션(운영 동작 가능)과 ``ops:read``·``ops:cancel`` 서비스
    토큰(동작 불가). 파괴적 동작(run 취소·강제 종료)은 배포 kill-switch
    ``admin_destructive_enabled``가 켜진 배포에서만 된다.
    """

    actor: str
    can_operate: bool
    can_destructive: bool


def role_problem(spec: ActionSpec, principal: ActionPrincipal) -> str | None:
    if not principal.can_operate:
        return "FORBIDDEN"
    if spec.destructive and not principal.can_destructive:
        return "DESTRUCTIVE_DISABLED"
    return None


# allowed_actions -----------------------------------------------------------
def _allowed(
    action: str,
    principal: ActionPrincipal,
    disabled: str | None,
    *,
    confirm_phrase: str | None = None,
) -> AllowedAction:
    spec = ACTION_SPECS[action]
    reason = role_problem(spec, principal) or disabled
    return AllowedAction(
        action=action,
        tier=spec.tier,
        disabled_reason=reason,
        confirm_phrase=confirm_phrase,
        label_key=f"ops.action.{action}",
    )


def _reexecute_disabled(status: str) -> str | None:
    if status == "FAILURE":
        return None
    if status in ACTIVE_RUN_STATUSES | {"CANCELING"}:
        return "RUN_NOT_FINISHED"
    return "RUN_NOT_FAILED"


def run_allowed_actions(
    *, run_id: str, status: str, principal: ActionPrincipal
) -> list[AllowedAction]:
    """실행 상세(§4.5)의 ``allowed_actions``. 판정은 표시용이며 실행·recover 때 다시 본다."""
    return [
        _allowed(
            "run.cancel",
            principal,
            None if status in ACTIVE_RUN_STATUSES else "RUN_NOT_ACTIVE",
        ),
        _allowed(
            "run.force_terminate",
            principal,
            None if status == "CANCELING" else "NOT_CANCELING",
            confirm_phrase=force_terminate_phrase(run_id),
        ),
        _allowed("run.reexecute", principal, _reexecute_disabled(status)),
    ]


def failure_allowed_actions(
    *,
    state: str,
    mute_until: datetime | None,
    principal: ActionPrincipal,
    now: datetime | None = None,
) -> list[AllowedAction]:
    """실패 서명(§4.6)의 ``allowed_actions``."""
    current = now or datetime.now(UTC)
    muted = state == "muted" and mute_until is not None and mute_until > current
    return [
        _allowed(
            "failure.ack",
            principal,
            "ALREADY_ACKED" if state == "acked"
            else "SIGNATURE_RESOLVED" if state == "resolved" else None,
        ),
        _allowed("failure.mute", principal, None),
        _allowed("failure.unmute", principal, None if muted else "NOT_MUTED"),
    ]


def schedule_allowed_actions(
    *, status: str | None, default_status: str | None, principal: ActionPrincipal
) -> list[AllowedAction]:
    """스케줄(§4.8a)의 ``allowed_actions``."""
    return [
        _allowed("schedule.start", principal,
                 "ALREADY_RUNNING" if status == "RUNNING" else None),
        _allowed("schedule.stop", principal,
                 "ALREADY_STOPPED" if status == "STOPPED" else None),
        _allowed(
            "schedule.reset",
            principal,
            None if status is not None and default_status is not None and status != default_status
            else "NOT_OVERRIDDEN",
        ),
        _allowed("job.launch", principal, None),
    ]


def sensor_allowed_actions(
    *, status: str | None, principal: ActionPrincipal
) -> list[AllowedAction]:
    return [
        _allowed("sensor.start", principal, "ALREADY_RUNNING" if status == "RUNNING" else None),
        _allowed("sensor.stop", principal, "ALREADY_STOPPED" if status == "STOPPED" else None),
    ]


def job_allowed_actions(
    *, job_name: str, settings: ApiSettings, principal: ActionPrincipal
) -> list[AllowedAction]:
    launchable = job_name in settings.ops_launchable_jobs
    return [_allowed("job.launch", principal, None if launchable else "JOB_NOT_LAUNCHABLE")]


# 처리기 --------------------------------------------------------------------
@dataclass(frozen=True)
class HandlerResult:
    result: ResultName
    http_status: int
    effect: dict[str, Any] | None = None
    reason_code: str | None = None


def _accepted(spec: ActionSpec, effect: dict[str, Any] | None = None) -> HandlerResult:
    return HandlerResult("accepted", 202 if spec.asynchronous else 200, effect)


def _unchanged(effect: dict[str, Any] | None = None) -> HandlerResult:
    return HandlerResult("unchanged", 200, effect)


def _blocked(code: str, effect: dict[str, Any] | None = None) -> HandlerResult:
    return HandlerResult("blocked", 409, effect, code)


def _unknown(code: str, effect: dict[str, Any] | None = None) -> HandlerResult:
    return HandlerResult("unknown", 202, effect, code)


def _rejected(code: str, status: int = 422) -> HandlerResult:
    return HandlerResult("rejected", status, None, code)


@dataclass
class ActionContext:
    engine: AsyncEngine
    graphql: MapDagsterGraphQL
    settings: ApiSettings
    http_client: httpx.AsyncClient
    actor: str
    action_id: str
    request_id: str | None
    recover: bool = False
    #: 요청 세션(schedule 감사 서비스가 쓴다). 없으면(recover) 처리기가 engine에서 연다.
    session: AsyncSession | None = None
    #: 찾기→실행을 키별로 직렬화하는 잠금(기본: DB advisory xact 잠금).
    launch_lock: Callable[[str], AbstractAsyncContextManager[None]] = (
        lambda _key: contextlib.nullcontext()
    )


Handler = Callable[[ActionContext, ActionSpec, ActionRequest], Awaitable[HandlerResult]]


async def _run_cancel(ctx: ActionContext, spec: ActionSpec, req: ActionRequest) -> HandlerResult:
    run_id = req.target.id
    run = await ctx.graphql.run_for_action(run_id)
    if run is None:
        return _rejected("RUN_NOT_FOUND", 404)
    status = str(run.get("status"))
    force = req.action == "run.force_terminate"
    if status == "CANCELED" or (not force and status == "CANCELING"):
        return _unchanged({"run_id": run_id, "status": status})
    if force and status != "CANCELING":
        return _blocked("NOT_CANCELING", {"run_id": run_id, "status": status})
    if not force and status not in ACTIVE_RUN_STATUSES:
        return _blocked("RUN_NOT_ACTIVE", {"run_id": run_id, "status": status})
    data = await ctx.graphql.execute(
        "KtOpsTerminateRun",
        {"runId": run_id, "policy": "MARK_AS_CANCELED_IMMEDIATELY" if force else "SAFE_TERMINATE"},
    )
    result = data.get("terminateRun") or {}
    typename = result.get("__typename")
    if typename == "TerminateRunSuccess":
        observed = (result.get("run") or {}).get("status")
        return _accepted(spec, {"run_id": run_id, "status": observed})
    if typename == "RunNotFoundError":
        return _rejected("RUN_NOT_FOUND", 404)
    if typename == "TerminateRunFailure":
        return _blocked("TERMINATE_REFUSED", {"run_id": run_id})
    return _blocked("DAGSTER_REFUSED", {"run_id": run_id, "type": str(typename)})


async def _run_reexecute(
    ctx: ActionContext, spec: ActionSpec, req: ActionRequest
) -> HandlerResult:
    run_id = req.target.id
    run = await ctx.graphql.run_for_action(run_id)
    if run is None:
        return _rejected("RUN_NOT_FOUND", 404)
    status = str(run.get("status"))
    if status != "FAILURE":
        # allowed_actions의 disabled_reason과 같은 코드(설계 §4.9 — blocked code = disabled_reason).
        return _blocked(_reexecute_disabled(status) or "RUN_NOT_FAILED",
                        {"run_id": run_id, "status": status})
    # 원본 run당 재실행 1회(common 고정 키) — 이미 대체 run이 있으면 다른 action_id여도 unchanged
    # (recover면 그 대체 run이 이 동작의 효과이므로 accepted). 찾기와 실행 사이는 원본 run별
    # advisory 잠금으로 직렬화한다(다른 action_id 둘이 동시에 찾고 둘 다 실행하지 않게).
    async with ctx.launch_lock(f"reexecute:{run_id}"):
        existing = await ctx.graphql.find_runs_by_tag("kortravel/operator-source-run", run_id)
        if existing:
            effect = {"run_id": str(existing[0]["runId"]), "source_run_id": run_id}
            return _accepted(spec, effect) if ctx.recover else _unchanged(effect)
        try:
            new_run = await execute_run_action(
                ctx.graphql.run_action_graphql(),
                run_id=UUID(run_id),
                action=RunAction.REEXECUTE,
                location_name=ctx.graphql.location,
                repository_name=ctx.graphql.repository,
            )
        except RunControlError as exc:
            if exc.code == "run_not_found":
                return _rejected("RUN_NOT_FOUND", 404)
            if exc.code == "action_unavailable":
                return _blocked("REEXECUTE_UNAVAILABLE", {"run_id": run_id})
            return _unknown("DAGSTER_UNAVAILABLE", {"run_id": run_id})
    return _accepted(spec, {"run_id": str(new_run), "source_run_id": run_id})


async def _job_launch(ctx: ActionContext, spec: ActionSpec, req: ActionRequest) -> HandlerResult:
    if req.target.kind == "schedule":
        return await _schedule_command(ctx, spec, req, "run")
    job_name = req.target.id
    if job_name not in ctx.settings.ops_launchable_jobs:
        return _blocked("JOB_NOT_LAUNCHABLE", {"job_name": job_name})
    location = ctx.graphql.location
    request_id = dagster_submission_key(location, ctx.actor, ctx.action_id)
    tags = [
        {"key": "dagster/code_location", "value": location},
        *(
            {"key": key, "value": value}
            for key, value in run_tags(
                action_id=ctx.action_id, actor=ctx.actor, request_id=ctx.request_id
            ).items()
        ),
    ]
    params = {
        "selector": {
            "repositoryLocationName": location,
            "repositoryName": ctx.graphql.repository,
            "jobName": job_name,
        },
        "runConfigData": {},
        "executionMetadata": {"tags": tags},
    }
    async with ctx.launch_lock(f"launch:{request_id}"):
        run_id = await ctx.graphql.launch_idempotent(request_id, params)
    if run_id is None:
        return _blocked("JOB_LAUNCH_REFUSED", {"job_name": job_name})
    return _accepted(spec, {"run_id": run_id, "job_name": job_name})


async def _schedule_command(
    ctx: ActionContext,
    spec: ActionSpec,
    req: ActionRequest,
    command: Literal["start", "stop", "reset", "run"],
) -> HandlerResult:
    """종전 감사 schedule 서비스(claim fencing·감사 이벤트) 경유. ``command_id`` = ``action_id``."""
    schedule_name = req.target.id
    settings, client = ctx.settings, ctx.http_client
    async with contextlib.AsyncExitStack() as stack:
        if ctx.session is not None:
            session: AsyncSession = ctx.session
        else:
            session = await stack.enter_async_context(
                AsyncSession(ctx.engine, expire_on_commit=False)
            )

        def operation(
            guard: dagster_schedule_service.ScheduleMutationGuard,
        ) -> Awaitable[DagsterScheduleCommandResponse]:
            if command == "run":
                from kortravelmap.api.dagster_schema import DagsterScheduleCommandRequest

                return dagster_schedule_service.run_schedule_now(
                    settings=settings,
                    client=client,
                    session=session,
                    schedule_name=schedule_name,
                    body=DagsterScheduleCommandRequest(reason=req.reason),
                    actor=ctx.actor,
                    mutation_guard=guard,
                )
            return dagster_schedule_service.mutate_schedule_state(
                settings=settings,
                client=client,
                session=session,
                schedule_name=schedule_name,
                command=command,
                mutation_guard=guard,
            )

        try:
            response = await dagster_schedule_service.execute_audited_schedule_command(
                session,
                schedule_name=schedule_name,
                command=command,
                actor=ctx.actor,
                reason=req.reason,
                request_details={"command": command},
                command_id=UUID(ctx.action_id),
                operation=operation,
            )
        except dagster_schedule_service.DagsterScheduleIdempotencyConflict as exc:
            conflict = {
                "command_id": str(exc.command_id),
                "active_command_id": (
                    str(exc.active_command_id) if exc.active_command_id is not None else None
                ),
                "active_claim_resolvable_at": (
                    exc.active_claim_resolvable_at.isoformat()
                    if exc.active_claim_resolvable_at is not None
                    else None
                ),
                "resolved": exc.resolved,
                "resolution": exc.resolution,
                "message": str(exc),
            }
            if exc.resolved and exc.resolution == "confirmed_applied":
                # 운영자가 claim을 "반영됨"으로 확정했다 — 이 동작의 효과는 일어났다.
                return HandlerResult("accepted", 200, {"schedule_conflict": conflict})
            if ctx.recover and not exc.resolved:
                return _blocked("RECOVERY_NEEDS_OPERATOR", {"schedule_conflict": conflict})
            return _blocked(
                "SCHEDULE_CLAIM_RESOLVED" if exc.resolved else "SCHEDULE_COMMAND_IN_FLIGHT",
                {"schedule_conflict": conflict},
            )
        except dagster_schedule_service.DagsterScheduleUncertainOutcome as exc:
            return _unknown(
                "SCHEDULE_OUTCOME_UNCERTAIN",
                {
                    "schedule_uncertain": {
                        "command_id": str(exc.command_id),
                        "active_command_id": (
                            str(exc.active_command_id)
                            if exc.active_command_id is not None
                            else None
                        ),
                        "message": str(exc),
                    }
                },
            )
        except dagster_schedule_service.DagsterScheduleStorageUnavailable as exc:
            return _blocked("SCHEDULE_STORAGE_UNAVAILABLE", {"message": str(exc)})
    data = response.data
    effect = {"schedule_command": data.model_dump(mode="json")}
    if data.status == "ok":
        if command == "run":
            return HandlerResult("accepted", 202, effect)
        return HandlerResult("accepted", 200, effect)
    if data.outcome_certainty == "uncertain":
        return _unknown("SCHEDULE_OUTCOME_UNCERTAIN", effect)
    return _blocked(
        "DAGSTER_UNAVAILABLE" if data.status == "unavailable" else "SCHEDULE_COMMAND_FAILED",
        effect,
    )


async def _schedule_state(
    ctx: ActionContext, spec: ActionSpec, req: ActionRequest
) -> HandlerResult:
    command = req.action.split(".", 1)[1]
    assert command in ("start", "stop", "reset")
    return await _schedule_command(ctx, spec, req, command)  # type: ignore[arg-type]


async def _sensor_toggle(ctx: ActionContext, spec: ActionSpec, req: ActionRequest) -> HandlerResult:
    name = req.target.id
    data = await ctx.graphql.execute(
        "KtOpsCatalogStates",
        {"repositorySelector": {"repositoryName": ctx.graphql.repository,
                                "repositoryLocationName": ctx.graphql.location}},
    )
    repo = data.get("repositoryOrError") or {}
    if repo.get("__typename") != "Repository":
        raise DagsterUnavailable(str(repo.get("__typename") or "NO_REPOSITORY"))
    entry = next(
        (s for s in repo.get("sensors") or [] if isinstance(s, dict) and s.get("name") == name),
        None,
    )
    if entry is None:
        return _rejected("SENSOR_NOT_FOUND", 404)
    state = entry.get("sensorState") or {}
    status = state.get("status")
    start = req.action == "sensor.start"
    if status == ("RUNNING" if start else "STOPPED"):
        return _unchanged({"sensor": name, "status": status})
    if start:
        result = (
            await ctx.graphql.execute(
                "KtOpsStartSensor",
                {"selector": {"repositoryName": ctx.graphql.repository,
                              "repositoryLocationName": ctx.graphql.location,
                              "sensorName": name}},
            )
        ).get("startSensor") or {}
        ok = result.get("__typename") == "Sensor"
        observed = (result.get("sensorState") or {}).get("status")
    else:
        state_id = str(state.get("id") or "")
        result = (
            await ctx.graphql.execute(
                "KtOpsStopSensor",
                {"id": state_id, "originId": state_id.split("::", 1)[0],
                 "selectorId": str(state.get("selectorId") or "")},
            )
        ).get("stopSensor") or {}
        ok = result.get("__typename") == "StopSensorMutationResult"
        observed = (result.get("instigationState") or {}).get("status")
    if not ok:
        return _blocked("DAGSTER_REFUSED", {"sensor": name, "type": str(result.get("__typename"))})
    return _accepted(spec, {"sensor": name, "status": observed})


_SIGNATURE_ROW_SQL: Final = text(
    "SELECT kind, job_key, state, mute_until, count_total, last_seen_at, last_run_id "
    "FROM ops.ops_failure_signature WHERE signature = :signature FOR UPDATE"
)


async def _failure_event(conn: AsyncConnection, signature: str, event_kind: str) -> None:
    row = (
        await conn.execute(
            text(
                "SELECT kind, job_key, state, count_total, last_seen_at, last_run_id "
                "FROM ops.ops_failure_signature WHERE signature = :signature"
            ),
            {"signature": signature},
        )
    ).one()
    await emit_signature_event(
        conn,
        signature=signature,
        kind=row[0],
        event_kind=event_kind,
        job_key=row[1],
        state=row[2],
        count_total=int(row[3]),
        last_seen_at=row[4],
        last_run_id=row[5],
    )


async def _failure_action(
    ctx: ActionContext, spec: ActionSpec, req: ActionRequest
) -> HandlerResult:
    """ack·mute·unmute — DB만 바꾸고 같은 transaction에서 ``failure.signature``를 낸다."""
    signature = req.target.id
    async with ctx.engine.begin() as conn:
        row = (await conn.execute(_SIGNATURE_ROW_SQL, {"signature": signature})).first()
        if row is None:
            return _rejected("FAILURE_NOT_FOUND", 404)
        state, mute_until = str(row[2]), row[3]
        if req.action == "failure.ack":
            if state == "acked":
                return _unchanged({"signature": signature, "state": state})
            if state == "resolved":
                return _blocked("SIGNATURE_RESOLVED", {"signature": signature, "state": state})
            memo = req.params.get("memo")
            await conn.execute(
                text(
                    "UPDATE ops.ops_failure_signature SET state = 'acked', ack_by = :actor, "
                    "ack_at = now(), ack_memo = :memo, mute_until = NULL "
                    "WHERE signature = :signature"
                ),
                {
                    "actor": ctx.actor,
                    "memo": redact_text(memo)[:MEMO_MAX_CHARS] if isinstance(memo, str) else None,
                    "signature": signature,
                },
            )
            await _failure_event(conn, signature, "signature.acked")
            return _accepted(spec, {"signature": signature, "state": "acked"})
        if req.action == "failure.mute" and ctx.recover and state == "muted":
            # 첫 시도가 이미 음소거했다(완료 기록 전에 죽음) — 다시 늘리지 않는다.
            return _unchanged({"signature": signature, "state": state})
        if req.action == "failure.mute":
            hours = int(req.params.get("hours", MUTE_DEFAULT_HOURS))
            until = (
                await conn.execute(
                    text(
                        "UPDATE ops.ops_failure_signature SET state = 'muted', "
                        "mute_until = now() + make_interval(hours => :hours) "
                        "WHERE signature = :signature RETURNING mute_until"
                    ),
                    {"hours": hours, "signature": signature},
                )
            ).scalar_one()
            await _failure_event(conn, signature, "signature.muted")
            return _accepted(
                spec, {"signature": signature, "state": "muted", "mute_until": to_kst_iso(until)}
            )
        if state != "muted":
            return _unchanged({"signature": signature, "state": state})
        await conn.execute(
            text(
                "UPDATE ops.ops_failure_signature SET state = 'open', mute_until = NULL "
                "WHERE signature = :signature"
            ),
            {"signature": signature},
        )
        await _failure_event(conn, signature, "signature.unmuted")
        _ = mute_until
        return _accepted(spec, {"signature": signature, "state": "open"})


HANDLERS: Final[Mapping[str, Handler]] = {
    "run.cancel": _run_cancel,
    "run.force_terminate": _run_cancel,
    "run.reexecute": _run_reexecute,
    "job.launch": _job_launch,
    "schedule.start": _schedule_state,
    "schedule.stop": _schedule_state,
    "schedule.reset": _schedule_state,
    "sensor.start": _sensor_toggle,
    "sensor.stop": _sensor_toggle,
    "failure.ack": _failure_action,
    "failure.mute": _failure_action,
    "failure.unmute": _failure_action,
}


# 입력 판정 ------------------------------------------------------------------
_REDACTION_MARKER = re.compile(r"\[REDACTED(?::[a-z_]+)?\]")


def _reason_has_text(reason: str | None) -> bool:
    """가린 뒤에도 사람이 쓴 글자가 5자 이상 남는가(가림 표식만 남은 사유는 사유가 아니다)."""
    if reason is None:
        return False
    return len(_REDACTION_MARKER.sub("", reason).strip()) >= MIN_REASON_CHARS



def confirm_phrase_for(spec: ActionSpec, req: ActionRequest) -> str | None:
    return force_terminate_phrase(req.target.id) if spec.tier == 3 else None


def validate_request(spec: ActionSpec, req: ActionRequest) -> str | None:
    """target·매개변수 판정(저장 전). 거절 코드 또는 ``None``."""
    if req.target.kind not in spec.target_kinds:
        return "TARGET_KIND_INVALID"
    if not req.target.id or len(req.target.id) > 200:
        return "TARGET_INVALID"
    if spec.action.startswith("run."):
        try:
            UUID(req.target.id)
        except ValueError:
            return "TARGET_INVALID"
    allowed_params: frozenset[str] = frozenset()
    if spec.action == "failure.ack":
        allowed_params = frozenset({"memo"})
        memo = req.params.get("memo")
        if memo is not None and (not isinstance(memo, str) or len(memo) > MEMO_MAX_CHARS):
            return "PARAM_INVALID"
    elif spec.action == "failure.mute":
        allowed_params = frozenset({"hours"})
        hours = req.params.get("hours", MUTE_DEFAULT_HOURS)
        if type(hours) is not int or not 1 <= hours <= MUTE_MAX_HOURS:
            return "PARAM_INVALID"
    if set(req.params) - allowed_params:
        return "PARAM_INVALID"
    return None


# 서비스 --------------------------------------------------------------------
class OpsActionRecord(BaseModel):
    """``GET {ops}/actions/{action_id}`` 본문 ``data`` — 저장된 동작과 (unknown이면) 현재 판정."""

    model_config = ConfigDict(extra="forbid")

    action_id: str
    action: str
    target: ActionTarget
    tier: int
    state: Literal["in_progress", "done"]
    result: ResultName | None
    http_status: int | None
    reason_code: str | None
    effect: dict[str, Any] | None
    attempt: int
    request_id: str | None
    created_at: datetime
    updated_at: datetime
    observed: dict[str, Any] | None = None


@dataclass
class ActionHttpResult:
    status_code: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)
    result: ResultName | None = None
    reason_code: str | None = None
    effect: dict[str, Any] | None = None
    problem: bool = False


def _meta(request_id: str, started: float) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "generated_at": to_kst_iso(datetime.now(UTC)),
    }


def _problem(
    *,
    result: ResultName | None,
    code: str,
    status: int,
    request_id: str,
    action_id: str | None,
    title: str,
    headers: Mapping[str, str] | None = None,
    effect: dict[str, Any] | None = None,
) -> ActionHttpResult:
    body = action_problem(
        result=result or "rejected",
        code=code,
        status=status,
        title=title,
        request_id=request_id,
        action_id=action_id,
        # 관리자 client의 problem 파서는 detail을 요구한다(분류 코드를 사람이 읽을 문장으로).
        detail=f"{title} ({code})",
    )
    if result is None:
        body["result"] = None
    return ActionHttpResult(status, body, dict(headers or {}), result, code, effect, problem=True)


_TITLES: Final[Mapping[str, str]] = {
    "blocked": "동작을 지금 할 수 없습니다.",
    "rejected": "동작 요청이 거부됐습니다.",
}


class OpsActionService:
    """``ActionStore`` + 처리기. 앱 수명 하나(engine·GraphQL client는 lifespan 소유)."""

    def __init__(
        self,
        *,
        store: ActionStore,
        engine: AsyncEngine,
        graphql: MapDagsterGraphQL,
        settings: ApiSettings,
        http_client: httpx.AsyncClient,
    ) -> None:
        self.store = store
        self.engine = engine
        self.graphql = graphql
        self.settings = settings
        self.http_client = http_client

    def _context(
        self,
        actor: str,
        action_id: str,
        request_id: str | None,
        *,
        recover: bool = False,
        session: AsyncSession | None = None,
    ) -> ActionContext:
        return ActionContext(
            session=session,
            launch_lock=self._launch_lock,
            engine=self.engine,
            graphql=self.graphql,
            settings=self.settings,
            http_client=self.http_client,
            actor=actor,
            action_id=action_id,
            request_id=request_id,
            recover=recover,
        )

    @asynccontextmanager
    async def _launch_lock(self, key: str) -> AsyncIterator[None]:
        """``pg_advisory_xact_lock(ACTION_LOCK_NAMESPACE, hashtext(key))``를 실행 동안 쥔다."""
        if self.engine is None:  # 단위 시험 대역(engine 없음)
            yield
            return
        # pool 연결 하나를 처리기 동안(Dagster 왕복 몇 번) transaction으로 쥔다 — 같은 키의 동시
        # 요청만 기다린다(대개 0). 대기 상한은 처리기 상한(150초) 바로 아래, 그리고 처리기가 죽어
        # 연결이 idle in transaction으로 남으면 서버가 끊는다(공용 Postgres 기본 10분보다 짧게).
        async with self.engine.connect() as conn, conn.begin():
            await conn.execute(text(f"SET LOCAL lock_timeout = '{_LAUNCH_LOCK_WAIT_SECONDS}s'"))
            await conn.execute(
                text(
                    "SET LOCAL idle_in_transaction_session_timeout = "
                    f"'{int(_HANDLER_TIMEOUT_SECONDS) + 30}s'"
                )
            )
            await conn.execute(
                text("SELECT pg_advisory_xact_lock(:ns, hashtext(:key))"),
                {"ns": ACTION_LOCK_NAMESPACE, "key": key},
            )
            yield

    def _outcome(
        self,
        *,
        action_id: str,
        req: ActionRequest,
        result: HandlerResult,
        request_id: str,
        started: float,
        headers: Mapping[str, str] | None = None,
    ) -> ActionHttpResult:
        if result.result in ("blocked", "rejected"):
            return _problem(
                result=result.result,
                code=result.reason_code or "ACTION_BLOCKED",
                status=result.http_status,
                request_id=request_id,
                action_id=action_id,
                title=_TITLES[result.result],
                headers=headers,
                effect=result.effect,
            )
        outcome = ActionOutcome(
            action_id=action_id,
            action=req.action,
            target=req.target,
            result=result.result,
            effect=result.effect,
            reason_code=result.reason_code,
        )
        return ActionHttpResult(
            result.http_status,
            {"data": outcome.model_dump(mode="json"), "meta": _meta(request_id, started)},
            dict(headers or {}),
            result.result,
            result.reason_code,
            result.effect,
        )

    async def _run_handler(
        self, ctx: ActionContext, spec: ActionSpec, req: ActionRequest, token: str
    ) -> HandlerResult:
        """처리기를 lease heartbeat와 상한 안에서 돌린다. 상위 무응답·예상 밖 예외는 ``unknown``.

        lease 연장이 실패하면(토큰이 바뀜 = recover가 새 시도를 열었거나 lease를 잃음, 또는 DB
        오류로 확인 불가) 처리기를 **취소**한다 — recover의 두 번째 처리기와 겹쳐 같은 효과를 두 번
        내지 않게. 그 시도는 ``unknown``(``LEASE_LOST``)이고 complete는 토큰 불일치로 기록되지
        않는다.
        """

        async def heartbeat() -> None:
            while True:
                await asyncio.sleep(_LEASE_RENEW_SECONDS)
                renewed = False
                for attempt in range(2):  # 일시 오류 한 번은 다시 시도한다(lease는 60초)
                    try:
                        renewed = await self.store.renew(
                            actor=ctx.actor, action_id=ctx.action_id, token=token
                        )
                        break
                    except Exception:  # noqa: BLE001 — 두 번 다 실패하면 잃은 것으로 본다
                        logger.warning("동작 lease 연장 실패 action_id=%s attempt=%s",
                                       ctx.action_id, attempt + 1, exc_info=True)
                        if attempt == 0:
                            await asyncio.sleep(1.0)
                if not renewed:
                    return

        async def invoke() -> HandlerResult:
            return await HANDLERS[spec.action](ctx, spec, req)

        handler: asyncio.Task[HandlerResult] = asyncio.create_task(invoke())
        beat = asyncio.create_task(heartbeat())
        try:
            done, _ = await asyncio.wait(
                {handler, beat},
                timeout=_HANDLER_TIMEOUT_SECONDS,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if handler not in done:
                handler.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await handler
                if beat in done:
                    logger.warning("동작 lease를 잃어 처리기를 취소했다 action_id=%s",
                                   ctx.action_id)
                    return _unknown("LEASE_LOST")
                return _unknown("ACTION_TIMEOUT")
            try:
                return handler.result()
            except DagsterUnavailable as exc:
                logger.warning("동작 처리 중 Dagster 무응답 action=%s code=%s", spec.action, exc)
                return _unknown("DAGSTER_UNAVAILABLE")
            except Exception:  # noqa: BLE001 — 효과 여부를 모른다 → unknown(recover로 확정)
                logger.exception("동작 처리기 예외 action=%s", spec.action)
                return _unknown("ACTION_HANDLER_ERROR")
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await beat

    def _precheck(
        self, principal: ActionPrincipal, req: ActionRequest, *, reason: str | None,
        confirm_text: str | None,
    ) -> tuple[ActionSpec | None, int, str | None]:
        spec = ACTION_SPECS.get(req.action)
        if spec is None:
            return None, 422, "ACTION_UNKNOWN"
        role = role_problem(spec, principal)
        if role is not None:
            return spec, 403, role
        invalid = validate_request(spec, req)
        if invalid is not None:
            return spec, (404 if invalid.endswith("NOT_FOUND") else 422), invalid
        confirm = check_confirmation(
            spec.tier,
            reason=reason,
            confirm_text=confirm_text,
            confirm_phrase=confirm_phrase_for(spec, req),
            dry_run=req.dry_run,
            dry_run_supported=False,
        )
        if confirm is not None:
            return spec, 422, confirm
        return spec, 0, None

    async def submit(
        self,
        *,
        principal: ActionPrincipal,
        idempotency_key: str | None,
        req: ActionRequest,
        request_id: str,
        session: AsyncSession | None = None,
    ) -> ActionHttpResult:
        """``session``은 요청 세션(schedule 감사 서비스용, 선택)."""
        started = time.monotonic()
        try:
            action_id = parse_idempotency_key(idempotency_key)
        except ValueError:
            return _problem(result="rejected", code="IDEMPOTENCY_KEY_INVALID", status=422,
                            request_id=request_id, action_id=None, title=_TITLES["rejected"])
        # tier 확인은 **원문** 사유 길이로(가림 표식이 5자를 채우지 않게), 그 뒤에는 한 번 가린 값만
        # 쓴다 — ActionStore·schedule 감사 원장·Dagster run tag(공용 instance에 보인다)·recover
        # 재구성이 모두 같은 값을 본다(설계 §10).
        spec, status, code = self._precheck(
            principal, req, reason=req.reason, confirm_text=req.confirm_text
        )
        if req.reason is not None:
            req = req.model_copy(update={"reason": redact_text(req.reason)})
        if (
            code is None and spec is not None and spec.tier >= 2
            and not _reason_has_text(req.reason)
        ):
            code, status = "REASON_REQUIRED", 422
        if code is not None or spec is None:
            return _problem(result="rejected", code=code or "ACTION_UNKNOWN", status=status or 422,
                            request_id=request_id, action_id=action_id,
                            title=_TITLES["rejected"])
        begin = await self.store.begin(
            actor=principal.actor,
            action_id=action_id,
            body=req.model_dump(mode="json"),
            tier=spec.tier,
            request_id=request_id,
        )
        if begin.kind == "replay":
            assert begin.record is not None
            return self._replay(begin.record, request_id, started)
        if begin.kind == "in_progress":
            return _problem(result=None, code=IDEMPOTENCY_IN_PROGRESS, status=409,
                            request_id=request_id, action_id=action_id,
                            title="같은 동작을 처리하는 중입니다.")
        if begin.kind == "mismatch":
            return _problem(result=None, code=IDEMPOTENCY_KEY_MISMATCH, status=409,
                            request_id=request_id, action_id=action_id,
                            title="같은 Idempotency-Key가 다른 요청에 쓰였습니다.")
        assert begin.token is not None
        ctx = self._context(principal.actor, action_id, request_id, session=session)
        result = await self._run_handler(ctx, spec, req, begin.token)
        await self._complete(principal.actor, action_id, begin.token, result)
        return self._outcome(action_id=action_id, req=req, result=result,
                             request_id=request_id, started=started)

    async def _complete(
        self, actor: str, action_id: str, token: str, result: HandlerResult
    ) -> None:
        try:
            await self.store.complete(
                actor=actor,
                action_id=action_id,
                token=token,
                result=result.result,
                http_status=result.http_status,
                effect=result.effect,
                reason_code=result.reason_code,
            )
        except LookupError:
            # recover가 새 시도를 열었거나 lease 만료 뒤 다른 경로가 확정했다 — 그 시도가 정본이다.
            logger.warning("동작 완료 기록 실패(다른 시도가 열림) action_id=%s", action_id)

    def _replay(self, record: ActionRecord, request_id: str, started: float) -> ActionHttpResult:
        result = HandlerResult(
            record.result or "unknown",  # type: ignore[arg-type]
            record.http_status or result_http_status(record.result or "unknown"),
            record.effect,
            record.reason_code,
        )
        req = ActionRequest(
            action=record.action,
            target=ActionTarget(kind=record.target_kind, id=record.target_id),
        )
        return self._outcome(action_id=record.action_id, req=req, result=result,
                             request_id=request_id, started=started, headers=REPLAY_HEADERS)

    async def get(
        self, *, principal: ActionPrincipal, action_id: str, request_id: str
    ) -> ActionHttpResult:
        started = time.monotonic()
        try:
            key = parse_idempotency_key(action_id)
        except ValueError:
            key = ""
        record = await self.store.get(principal.actor, key) if key else None
        if record is None:
            return _problem(result=None, code="ACTION_NOT_FOUND", status=404,
                            request_id=request_id, action_id=action_id,
                            title="동작을 찾을 수 없습니다.")
        observed = None
        if record.result == "unknown":
            try:
                observed = await self._observe(record)
            except DagsterUnavailable:
                observed = {"source": "dagster", "status": "unavailable"}
        view = OpsActionRecord(
            action_id=record.action_id,
            action=record.action,
            target=ActionTarget(kind=record.target_kind, id=record.target_id),
            tier=record.tier,
            state=record.state,
            result=record.result,
            http_status=record.http_status,
            reason_code=record.reason_code,
            effect=record.effect,
            attempt=record.attempt,
            request_id=record.request_id,
            created_at=record.created_at,
            updated_at=record.updated_at,
            observed=observed,
        )
        return ActionHttpResult(
            200, {"data": view.model_dump(mode="json"), "meta": _meta(request_id, started)}
        )

    async def _observe(self, record: ActionRecord) -> dict[str, Any] | None:
        """``unknown`` 동작의 상위 현재 판정(효과가 실제로 났는가)."""
        if record.action in ("run.cancel", "run.force_terminate"):
            run = await self.graphql.run_for_action(record.target_id)
            return {"run_id": record.target_id, "status": None if run is None else
            run.get("status")}
        if record.action == "run.reexecute":
            runs = await self.graphql.find_runs_by_tag(
                "kortravel/operator-source-run", record.target_id
            )
            return {"run_id": str(runs[0]["runId"]) if runs else None}
        if record.action == "job.launch" and record.target_kind == "job":
            # action_id는 actor 안에서만 유일하다 — actor tag도 함께 맞춘다.
            runs = await self.graphql.find_runs_by_tags(
                {"kortravel/action_id": record.action_id, "kortravel/actor": record.actor}
            )
            return {"run_id": str(runs[0]["runId"]) if runs else None}
        return None

    async def recover(
        self,
        *,
        principal: ActionPrincipal,
        action_id: str,
        request_id: str,
        confirm_text: str | None,
    ) -> ActionHttpResult:
        started = time.monotonic()
        try:
            key = parse_idempotency_key(action_id)
        except ValueError:
            key = ""
        record = await self.store.get(principal.actor, key) if key else None
        if record is None:
            return _problem(result=None, code="ACTION_NOT_FOUND", status=404,
                            request_id=request_id, action_id=action_id,
                            title="동작을 찾을 수 없습니다.")
        if record.result != "unknown":
            return _problem(result=None, code="ACTION_NOT_UNKNOWN", status=409,
                            request_id=request_id, action_id=key,
                            title="결과를 모르는 동작만 복구할 수 있습니다.")
        req = ActionRequest(
            action=record.action,
            target=ActionTarget(kind=record.target_kind, id=record.target_id),
            reason=record.reason,
            confirm_text=confirm_text,
            params=record.params,
            dry_run=record.dry_run,
        )
        # 역할·tier를 그 시점에 다시 본다(설계 §4.9 — recover는 쓰기를 다시 할 수 있다).
        spec, status, code = self._precheck(
            principal, req, reason=record.reason, confirm_text=confirm_text
        )
        if code is None and spec is not None and spec.tier >= 2 and not _reason_has_text(
            record.reason
        ):
            code, status = "REASON_REQUIRED", 422
        if code is not None or spec is None:
            return _problem(result="rejected", code=code or "ACTION_UNKNOWN", status=status or 422,
                            request_id=request_id, action_id=key, title=_TITLES["rejected"])
        token = await self.store.reopen_for_recover(principal.actor, key, request_id=request_id)
        if token is None:
            return _problem(result=None, code=IDEMPOTENCY_IN_PROGRESS, status=409,
                            request_id=request_id, action_id=key,
                            title="같은 동작을 처리하는 중입니다.")
        if params_need_operator(record):
            result = _blocked("RECOVERY_NEEDS_OPERATOR")
        else:
            ctx = self._context(principal.actor, key, request_id, recover=True)
            result = await self._run_handler(ctx, spec, req, token)
        await self._complete(principal.actor, key, token, result)
        return self._outcome(action_id=key, req=req, result=result, request_id=request_id,
                             started=started)
