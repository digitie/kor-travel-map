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
4. ``GET {ops}/actions/{id}`` — 소유자와 현재 권한을 확인하고 ``unknown``이면 상위를 다시
   조회해 결과가 정해지면 **다시 실행하지 않고** common ``ActionStore.resolve_unknown``으로
   확정한다(``resolved_by = requery``, 시도 수 그대로 — 예: 응답을 잃은 취소인데 run이 이미
   ``CANCELING``). 정해지지 않으면 현재 판정(``observed``)만 준다. ``POST .../recover``도 먼저 같은
   권한으로 재조회를 시도하고, 정해지지 않을 때만 사유·확인 문구를 다시 확인한 뒤
   ``reopen_for_recover``로 새 시도를 열어 같은 처리기를 recover 모드로 다시 부른다. Map 동작은
   모두 재전송이 안전하다(run 상태 재조회·원본 run당 고정 재실행 키·파생 제출 키·schedule claim
   fencing). 저장된 ``params``에 가림 표식이 있으면 ``blocked``(``RECOVERY_NEEDS_OPERATOR``).

동작·tier(common ``DEFAULT_ACTION_TIERS``). run 동작의 가능 여부는 common
``dagster_ops.run_allowed_actions``(dev10)가 정본이고 Map은 앱 상태로만 더 거른다
(:func:`run_action_disabled`):

- ``run.cancel``(2, run, 파괴적) — 정상 취소, Dagster ``terminateRun(SAFE_TERMINATE)``. 대기·실행
  중이고 Dagster가 종료를 허락할 때(아니면 ``NOT_TERMINABLE``). Map 파이프라인 run(feature
  operation·update request tag)은 ``PIPELINE_CANCEL_REQUIRED`` — 정상 취소의 정본은 Map 계층형 취소
  ``POST /v1/ops/pipeline/executions/{kind}/{id}/cancel``이다.
- ``run.force_terminate``(3, run, 파괴적) — ``MARK_AS_CANCELED_IMMEDIATELY``. 끝나지 않은 모든
  run(멈춘 ``CANCELING``·좀비 ``STARTED`` 포함). 문구 = run_id 앞 8자.
- ``run.reexecute``(1, run) — common ``execute_run_action``. 앱 상태 없는 실패 run만(Map tag
  :data:`MAP_APP_STATE_TAGS`·선택 실행이면 ``APP_STATE``). 원본 run당 재실행 1회(이미 있으면
  ``unchanged``).
- ``job.launch``(2, job·schedule) — job은 허용 목록(``KOR_TRAVEL_MAP_API_OPS_LAUNCHABLE_JOBS``)만,
  기본 설정. schedule은 그 schedule의 job을 schedule 설정으로 1회(종전 ``run`` 명령).
- ``schedule.start``·``schedule.stop``(1) —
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
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Literal
from uuid import UUID

from kortravelcommon import dagster_ops
from kortravelcommon.ops import dagster_actions
from kortravelcommon.ops.action_handler import ActionAccess, ActionDecision
from kortravelcommon.ops.action_store import (
    REPLAY_HEADERS,
    ActionRecord,
    ActionStore,
    params_need_operator,
)
from kortravelcommon.ops.actions import (
    IDEMPOTENCY_IN_PROGRESS,
    IDEMPOTENCY_KEY_MISMATCH,
    MIN_REASON_CHARS,
    action_problem,
    action_tiers,
    check_confirmation,
    dagster_submission_key,
    force_terminate_phrase,
    parse_idempotency_key,
    result_http_status,
    run_tags,
)
from kortravelcommon.ops.collection_console import COLLECTION_ACTIONS
from kortravelcommon.ops.dagster_bridge import DagsterUnavailable
from kortravelcommon.ops.failure_actions import (
    FAILURE_TARGETS,
    validate_failure_alias,
)
from kortravelcommon.ops.failure_actions import (
    failure_allowed_actions as common_failure_allowed_actions,
)
from kortravelcommon.ops.models import (
    OpsActionOutcome,
    OpsActionRequest,
    OpsActionTarget,
    OpsAllowedAction,
    to_kst_iso,
)
from kortravelcommon.ops.redaction import redact_text
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api import dagster_schedule_service
from kortravelmap.api.admin_roles import ADMIN, ALL_ROLES, OPERATOR
from kortravelmap.api.auth import OPS_ACTOR, record_owner
from kortravelmap.api.ops_failures import emit_signature_event

if TYPE_CHECKING:
    import httpx
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

    from kortravelmap.api.dagster_schema import DagsterScheduleCommandResponse
    from kortravelmap.api.ops_collections import MapCollections
    from kortravelmap.api.ops_dagster import MapDagsterGraphQL
    from kortravelmap.api.settings import ApiSettings

__all__ = [
    "ACTION_SPECS",
    "MAP_ACTION_TIERS",
    "MAP_DRY_RUN_ACTIONS",
    "MAP_EXTRA_ACTION_TIERS",
    "ActionHttpResult",
    "ActionPrincipal",
    "ActionSpec",
    "HandlerResult",
    "OpsActionRecord",
    "OpsActionStatusRecord",
    "OpsActionService",
    "allowed_action",
    "failure_allowed_actions",
    "job_allowed_actions",
    "run_allowed_actions",
    "schedule_allowed_actions",
    "sensor_allowed_actions",
]

logger = logging.getLogger("kortravelmap.api.ops_actions")

ResultName = Literal["accepted", "unchanged", "blocked", "unknown", "rejected"]

_HANDLER_TIMEOUT_SECONDS: Final[float] = 150.0
_LEASE_RENEW_SECONDS: Final[float] = 20.0
#: 찾기→실행 잠금 대기 상한(초) — 처리기 상한보다 짧다(넘으면 unknown이 아니라 오류 → unknown).
_LAUNCH_LOCK_WAIT_SECONDS: Final[int] = 140
#: 동작 찾기→실행 직렬화 advisory 잠금 namespace(ASCII ``KTMA``; 원장 ``KTML``과 다르다).
ACTION_LOCK_NAMESPACE: Final[int] = 1263816001
MUTE_DEFAULT_HOURS: Final[int] = 24
MEMO_MAX_CHARS: Final[int] = 500
#: common 재실행이 대체 run에 다는 원본 run tag(``execute_run_action``).
OPERATOR_SOURCE_RUN_TAG: Final[str] = "kortravel/operator-source-run"


@dataclass(frozen=True)
class ActionSpec:
    action: str
    tier: int
    target_kinds: frozenset[str]
    destructive: bool = False
    #: 응답이 비동기 효과(202)인가 — accepted의 HTTP 상태.
    asynchronous: bool = False


#: Map 확장 동작(parity §3.1 — ``x.<app>.<name>``). fixture ETL 미리보기는 효과가 없어 tier 0이고
#: dry-run으로만 받는다.
MAP_EXTRA_ACTION_TIERS: Final[Mapping[str, int]] = {"x.map.dataset_preview": 0}
MAP_ACTION_TIERS: Final[Mapping[str, int]] = action_tiers(MAP_EXTRA_ACTION_TIERS)
#: dry-run(효과 없는 계획)을 받는 동작. 미리보기는 tier 0으로 저장한다(common router와 같다).
MAP_DRY_RUN_ACTIONS: Final[frozenset[str]] = frozenset(
    {"request.create", "dataset.refresh", "x.map.dataset_preview"}
)
#: dry-run으로만 받는 동작(실제 실행이 없다).
MAP_DRY_RUN_ONLY_ACTIONS: Final[frozenset[str]] = frozenset({"x.map.dataset_preview"})


def _spec(
    action: str, *kinds: str, destructive: bool = False, asynchronous: bool = False
) -> ActionSpec:
    return ActionSpec(action, MAP_ACTION_TIERS[action], frozenset(kinds), destructive,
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
        _spec("schedule.set_cron", "schedule"),
        _spec("schedule.clear_cron", "schedule"),
        _spec("sensor.start", "sensor"),
        _spec("sensor.stop", "sensor"),
        _spec("failure.ack", "failure"),
        _spec("failure.mute", "failure"),
        _spec("failure.unmute", "failure"),
        # 갱신 요청·실행 단위(parity §3.1·§3.2). 생성 대상은 ``work_item``/``update_request``(범주),
        # 취소·즉시 실행은 작업 행 대상(kind = ``import_job``·``update_request``, id = uuid) — 공용
        # ``WorkItemList``가 행 대상으로 보낸다.
        _spec("request.create", "work_item", asynchronous=True),
        _spec("request.cancel", "import_job", "update_request"),
        _spec("request.dispatch", "update_request"),
        # 데이터셋(parity §3.3). 대상 id는 :func:`kortravelmap.api.ops_parity.dataset_key`.
        _spec("dataset.refresh", "dataset", asynchronous=True),
        _spec("dataset.policy_update", "dataset"),
        _spec("x.map.dataset_preview", "dataset"),
    )
}


# 역할 ----------------------------------------------------------------------
@dataclass(frozen=True)
class ActionPrincipal:
    """동작 역할 판정 입력(설계 §10 "동작 권한" — 앱 역할 정책).

    principal은 둘이다: 관리자 BFF 세션(``roles``의 기준 역할로 판정)과 ``ops:read``·``ops:cancel``
    서비스 토큰(동작 불가). 세션은 ``operator`` 이상이 동작을 하고, tier 3(강제 종료)은 ``admin``만
    한다(공용 AC-12). 파괴적 동작(run 취소·강제 종료)은 배포 kill-switch
    ``admin_destructive_enabled``가 켜진 배포에서만 된다.
    """

    actor: str
    can_operate: bool
    can_destructive: bool
    scopes: frozenset[str] = frozenset({"ops:read"})
    #: 세션의 기준 역할(위계를 펼친 집합).
    roles: frozenset[str] = ALL_ROLES

    def role_allows(self, spec: ActionSpec) -> bool:
        if not self.can_operate or self.actor == OPS_ACTOR or OPERATOR not in self.roles:
            return False
        return spec.tier < ADMIN_ACTION_TIER or ADMIN in self.roles

    @property
    def access(self) -> ActionAccess:
        names = frozenset(
            name for name, spec in ACTION_SPECS.items()
            if self.role_allows(spec) and (self.can_destructive or not spec.destructive)
        )
        return ActionAccess(self.actor, self.scopes, names, tiers=MAP_ACTION_TIERS)


#: 이 tier 이상의 동작(실행 강제 종료)은 관리자 역할 전용이다.
ADMIN_ACTION_TIER: Final[int] = 3


def role_problem(spec: ActionSpec, principal: ActionPrincipal) -> str | None:
    access = principal.access
    if access.permits(spec.action):
        return None
    if not principal.role_allows(spec):
        return "FORBIDDEN"
    if spec.destructive and not principal.can_destructive and access.visible(ACTION_SPECS):
        return "DESTRUCTIVE_DISABLED"
    return "FORBIDDEN"


# allowed_actions -----------------------------------------------------------
def allowed_action(
    action: str,
    principal: ActionPrincipal,
    disabled: str | None,
    *,
    confirm_phrase: str | None = None,
) -> list[OpsAllowedAction]:
    """역할로 거른 ``allowed_actions`` 항목(없으면 빈 목록) — 다른 투영 모듈이 쓴다."""
    return _allowed(action, principal, disabled, confirm_phrase=confirm_phrase)


def _allowed(
    action: str,
    principal: ActionPrincipal,
    disabled: str | None,
    *,
    confirm_phrase: str | None = None,
) -> list[OpsAllowedAction]:
    return [
        item.model_copy(update={
            "confirm_phrase": confirm_phrase, "label_key": f"ops.action.{action}",
        })
        for item in principal.access.allowed(action, disabled)
    ]


#: Map 도메인 기록과 묶인 run의 tag — common ``has_app_state``(설계 §4.9)의 Map 정의다.
#: 이 tag가 있는 run은 ``ops.import_jobs``(feature operation 추적·실행 scope 선언)·feature update
#: request·오프라인 업로드·geo release plan 상태에 묶여 있다. common 전체 재실행은 원본 run의 tag를
#: 옮기지 않으므로(``dagster/code_location``·``kortravel/operator-source-run``만 단다) 재실행 run이
#: Map 추적과 scope 선언 밖에서 돈다 — 그래서 재실행을 막는다(``APP_STATE``).
MAP_APP_STATE_TAGS: Final[frozenset[str]] = frozenset(
    {
        "kor_travel_map.operation_key",
        "kor_travel_map.feature_update_request_id",
        "kor_travel_map.upload_id",
        "kor_travel_map.geo_release_plan_id",
    }
)
#: 그 가운데 정상 취소의 정본이 Map 파이프라인 계층형 취소(``POST /v1/ops/pipeline/executions/
#: {import_job|update_request}/{id}/cancel`` — 구성원 전이·cache target 상태·crash resume)인 run.
#: 이 run의 ``run.cancel``은 ``PIPELINE_CANCEL_REQUIRED``로 막는다. 강제 종료(tier 3)는 그 경로가
#: 다루지 못하는 좀비·멈춘 취소의 마지막 수단이라 막지 않는다 — run이 ``CANCELED``가 되면 feature
#: operation reconcile sensor가 import job을 닫는다.
MAP_PIPELINE_CANCEL_TAGS: Final[frozenset[str]] = frozenset(
    {"kor_travel_map.operation_key", "kor_travel_map.feature_update_request_id"}
)
PIPELINE_CANCEL_REQUIRED: Final[str] = "PIPELINE_CANCEL_REQUIRED"
#: 정상 종료된 run 상태(정상 취소·강제 종료 모두 더 할 일이 없다).
_FINISHED_RUN_STATUSES: Final[frozenset[str]] = frozenset({"SUCCESS", "FAILURE", "CANCELED"})


@dataclass(frozen=True)
class RunFacts:
    """동작 판정에 쓰는 run 사실(``KtOpsRunForAction`` 한 번의 응답)."""

    run_id: str
    status: str
    can_terminate: bool
    tags: Mapping[str, str]
    #: common ``supports_full_reexecution`` — 선택 실행·파티션·lineage run은 전체 재실행
    #: 대상이 아니다.
    full_reexecution: bool

    @classmethod
    def from_run(cls, run: Mapping[str, Any]) -> RunFacts:
        raw_tags = run.get("tags")
        tags: dict[str, str] = {}
        for tag in raw_tags if isinstance(raw_tags, list) else []:
            if isinstance(tag, dict) and isinstance(tag.get("key"), str):
                tags[str(tag["key"])] = str(tag.get("value") or "")
        return cls(
            run_id=str(run.get("runId")),
            status=str(run.get("status")),
            can_terminate=run.get("canTerminate") is True,
            tags=tags,
            full_reexecution=dagster_ops.supports_full_reexecution(dict(run), tags.keys()),
        )

    @property
    def has_app_state(self) -> bool:
        """common ``execute_run_action``과 같은 판정 — 앱 상태 tag 또는 전체 재실행 불가."""
        return not MAP_APP_STATE_TAGS.isdisjoint(self.tags) or not self.full_reexecution

    @property
    def pipeline_cancel_required(self) -> bool:
        return not MAP_PIPELINE_CANCEL_TAGS.isdisjoint(self.tags)


def run_action_disabled(action: str, facts: RunFacts) -> str | None:
    """run 동작 하나의 비활성 사유(역할 제외).

    common ``dagster_ops.run_allowed_actions``가 정본이고 Map은 파이프라인 run의 정상 취소만 더
    막는다.
    """
    entries = dagster_ops.run_allowed_actions(
        facts.status,
        run_id=facts.run_id,
        can_terminate=facts.can_terminate,
        has_app_state=facts.has_app_state,
    )
    entry = next(e for e in entries if e["action"] == action)
    reason = entry.get("disabled_reason")
    if reason is None and action == "run.cancel" and facts.pipeline_cancel_required:
        return PIPELINE_CANCEL_REQUIRED
    return None if reason is None else str(reason)


def run_allowed_actions(*, facts: RunFacts, principal: ActionPrincipal) -> list[OpsAllowedAction]:
    """실행 상세(§4.5)의 ``allowed_actions`` — common ``run_allowed_actions``(정상 취소 tier 2·
    끝나지 않은 run의 강제 종료 tier 3·재실행)를 Map 앱 상태와 역할로 거른다. 판정은 표시용이며
    실행·recover 때 다시 본다."""
    return [
        item
        for name in dagster_ops.OPS_RUN_ACTION_NAMES.values()
        for item in _allowed(
            name,
            principal,
            run_action_disabled(name, facts),
            confirm_phrase=(
                force_terminate_phrase(facts.run_id) if name == "run.force_terminate" else None
            ),
        )
    ]


def failure_allowed_actions(
    *,
    state: str,
    mute_until: datetime | None,
    principal: ActionPrincipal,
    now: datetime | None = None,
) -> list[OpsAllowedAction]:
    """실패 서명(§4.6)의 ``allowed_actions``."""
    current = now or datetime.now(UTC)
    if state == "muted" and (mute_until is None or mute_until <= current):
        state = "open"
    # Map은 확인·해소 뒤에도 음소거할 수 있고 해제 사유는 실제 음소거 여부로 정한다.
    items = common_failure_allowed_actions(principal.access, state)
    for item in items:
        item.label_key = f"ops.action.{item.action}"
        if item.action == "failure.mute":
            item.disabled_reason = None
        elif item.action == "failure.unmute":
            item.disabled_reason = None if state == "muted" else "NOT_MUTED"
        elif state == "resolved":
            item.disabled_reason = "SIGNATURE_RESOLVED"
    return items


def schedule_allowed_actions(
    *,
    status: str | None,
    principal: ActionPrincipal,
    policy_disabled: bool = False,
) -> list[OpsAllowedAction]:
    """스케줄(§4.8a)의 ``allowed_actions``.

    싣는 자료의 갱신 정책이 모두 꺼졌으면(``policy_disabled``) 시작과 실행을 막는다. 저장된 상태를
    지우는 ``schedule.reset``은 두지 않는다. 일부러 꺼 둔 일정이 코드 기본값으로 다시 켜진다.

    주기는 이 행이 아니라 수집 화면에서 바꾼다. 지금 주기와 변경 번호를 함께 보내야 저장된다.
    ``job.launch``는 **schedule 대상**으로 보낸다. 그 스케줄의 실행 설정과 execution scope
    manifest로 한 번 실행한다(공용 ``target`` 재정의로 job에 보내면 schedule 실행 설정을 잃는다).
    """
    refresh_disabled = "POLICY_DISABLED" if policy_disabled else None
    return [
        *_allowed("schedule.start", principal,
                 "ALREADY_RUNNING" if status == "RUNNING" else refresh_disabled),
        *_allowed("schedule.stop", principal,
                 "ALREADY_STOPPED" if status == "STOPPED" else None),
        *_allowed("job.launch", principal, refresh_disabled),
    ]


def sensor_allowed_actions(
    *, status: str | None, principal: ActionPrincipal
) -> list[OpsAllowedAction]:
    return [
        *_allowed("sensor.start", principal, "ALREADY_RUNNING" if status == "RUNNING" else None),
        *_allowed("sensor.stop", principal, "ALREADY_STOPPED" if status == "STOPPED" else None),
    ]


def job_allowed_actions(
    *, job_name: str, settings: ApiSettings, principal: ActionPrincipal
) -> list[OpsAllowedAction]:
    launchable = job_name in settings.ops_launchable_jobs
    return _allowed("job.launch", principal, None if launchable else "JOB_NOT_LAUNCHABLE")


# 처리기 --------------------------------------------------------------------
@dataclass(frozen=True)
class HandlerResult:
    result: ResultName
    http_status: int
    effect: dict[str, Any] | None = None
    reason_code: str | None = None


@dataclass(frozen=True)
class Requery:
    """``unknown`` 동작의 재조회 — 상위의 현재 판정(``observed``)과, 정해졌으면 그 결과."""

    observed: dict[str, Any] | None
    resolution: HandlerResult | None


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


def _decided(spec: ActionSpec, decision: ActionDecision) -> HandlerResult:
    """공용 동작의 판정을 Map 처리 결과로 옮긴다."""
    if decision.result == "rejected":
        return _rejected(decision.code or "ACTION_REJECTED", decision.rejected_status)
    pending = decision.result == "accepted" and (decision.asynchronous or spec.asynchronous)
    status = 202 if pending else result_http_status(decision.result)
    return HandlerResult(decision.result, status, decision.effect, decision.code)


@dataclass
class ActionContext:
    engine: AsyncEngine
    graphql: MapDagsterGraphQL
    settings: ApiSettings
    http_client: httpx.AsyncClient
    access: ActionAccess
    action_id: str
    request_id: str | None
    recover: bool = False
    #: 요청 세션(schedule 감사 서비스가 쓴다). 없으면(recover) 처리기가 engine에서 연다.
    session: AsyncSession | None = None
    #: 찾기→실행을 키별로 직렬화하는 잠금(기본: DB advisory xact 잠금).
    launch_lock: Callable[[str], AbstractAsyncContextManager[None]] = (
        lambda _key: contextlib.nullcontext()
    )
    #: 수집 화면. 없으면 주기를 바꾸지 않는다.
    collections: MapCollections | None = None


Handler = Callable[[ActionContext, ActionSpec, OpsActionRequest], Awaitable[HandlerResult]]


async def _run_facts(ctx: ActionContext, run_id: str) -> RunFacts | None:
    run = await ctx.graphql.run_for_action(run_id)
    return None if run is None else RunFacts.from_run(run)


async def _run_cancel(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    """정상 취소(``SAFE_TERMINATE``)·강제 종료(``MARK_AS_CANCELED_IMMEDIATELY``).

    가능 여부는 common ``run_allowed_actions``와 같은 판정이다(:func:`run_action_disabled`) — 정상
    취소는 대기·실행 중이고 Dagster가 종료를 허락할 때, 강제 종료는 끝나지 않은 모든 run(멈춘
    ``CANCELING``·launcher가 거절하는 좀비 ``STARTED`` 포함). 이미 그 상태면 ``unchanged``.
    """
    run_id = req.target.id
    facts = await _run_facts(ctx, run_id)
    if facts is None:
        return _rejected("RUN_NOT_FOUND", 404)
    status = facts.status
    force = req.action == "run.force_terminate"
    if status == "CANCELED" or (not force and status == "CANCELING"):
        return _unchanged({"run_id": run_id, "status": status})
    disabled = run_action_disabled(req.action, facts)
    if disabled is not None:
        effect: dict[str, Any] = {"run_id": run_id, "status": status}
        if disabled == PIPELINE_CANCEL_REQUIRED:
            effect["cancel_via"] = "pipeline_execution"
        return _blocked(disabled, effect)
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
        # 정상 취소를 launcher가 거절했다(좀비 run 등) — 강제 종료가 남은 수단이다.
        return _blocked("NOT_TERMINABLE" if not force else "TERMINATE_REFUSED",
                        {"run_id": run_id})
    if typename == "UnauthorizedError":
        return _blocked("DAGSTER_REFUSED", {"run_id": run_id, "type": typename})
    return _unknown("DAGSTER_TERMINATE_UNCONFIRMED")


async def _run_reexecute(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    run_id = req.target.id
    facts = await _run_facts(ctx, run_id)
    if facts is None:
        return _rejected("RUN_NOT_FOUND", 404)
    disabled = run_action_disabled(req.action, facts)
    if disabled is not None:
        # allowed_actions의 disabled_reason과 같은 코드(설계 §4.9 — blocked code = disabled_reason).
        return _blocked(disabled, {"run_id": run_id, "status": facts.status})
    # 원본 run당 재실행 1회(common 고정 키) — 이미 대체 run이 있으면 다른 action_id여도 unchanged
    # (recover면 그 대체 run이 이 동작의 효과이므로 accepted). 찾기와 실행 사이는 원본 run별
    # advisory 잠금으로 직렬화한다(다른 action_id 둘이 동시에 찾고 둘 다 실행하지 않게).
    async with ctx.launch_lock(f"reexecute:{run_id}"):
        existing = await ctx.graphql.find_runs_by_tag(OPERATOR_SOURCE_RUN_TAG, run_id)
        if existing:
            effect = {"run_id": str(existing[0]["runId"]), "source_run_id": run_id}
            return _accepted(spec, effect) if ctx.recover else _unchanged(effect)
        control = dagster_actions.DagsterActions(
            location=ctx.graphql.location, repository=ctx.graphql.repository,
            app_state_tags=MAP_APP_STATE_TAGS,
        )
        decision = await control.execute(
            ctx.graphql.run_action_graphql(), ctx.access, _dagster_request(req)
        )
        if decision.code == "ACTION_UNAVAILABLE":
            return _blocked("REEXECUTE_UNAVAILABLE", {"run_id": run_id})
        if decision.result == "rejected":
            return _rejected(decision.code or "ACTION_UNKNOWN", decision.rejected_status)
        if decision.result != "accepted" or not decision.effect:
            return _unknown("DAGSTER_UNAVAILABLE", {"run_id": run_id})
    return _accepted(spec, {"run_id": decision.effect["run_id"], "source_run_id": run_id})


async def _job_launch(ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest) -> HandlerResult:
    if req.target.kind == "schedule":
        return await _schedule_command(ctx, spec, req, "run")
    job_name = req.target.id
    if job_name not in ctx.settings.ops_launchable_jobs:
        return _blocked("JOB_NOT_LAUNCHABLE", {"job_name": job_name})
    location = ctx.graphql.location
    request_id = dagster_submission_key(location, ctx.access.actor, ctx.action_id)
    tags = [
        {"key": "dagster/code_location", "value": location},
        *(
            {"key": key, "value": value}
            for key, value in run_tags(
                action_id=ctx.action_id, actor=ctx.access.actor, request_id=ctx.request_id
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
    req: OpsActionRequest,
    command: Literal["start", "stop", "run"],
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
                    actor=ctx.access.actor,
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
                actor=ctx.access.actor,
                reason=req.reason,
                request_details={"command": command},
                command_id=UUID(ctx.action_id),
                operation=operation,
            )
        except dagster_schedule_service.DagsterSchedulePolicyDisabled as exc:
            return _blocked("POLICY_DISABLED", {"message": str(exc)})
        except dagster_schedule_service.DagsterScheduleValidationError:
            # 실행 전 판정(스케줄 없음) — 효과가 없었다.
            return _rejected("SCHEDULE_INVALID")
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
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    command = req.action.split(".", 1)[1]
    assert command in ("start", "stop")
    return await _schedule_command(ctx, spec, req, command)  # type: ignore[arg-type]


async def _collection_cron(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    """``schedule.set_cron``·``schedule.clear_cron``. 검사, 저장, 반영은 공용 수집 화면이 한다."""
    if ctx.collections is None:
        return _blocked("ACTION_UNAVAILABLE")
    return _decided(spec, await ctx.collections.console.execute(ctx.access, req))


def _deferred(name: str) -> Handler:
    """도메인 동작 처리기(:mod:`kortravelmap.api.ops_work_actions`)를 호출 때 불러온다 — 그
    모듈은 갱신 요청·취소·데이터셋 서비스를 import하므로 이 모듈과 순환하지 않게 한다."""

    async def call(ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest) -> HandlerResult:
        from kortravelmap.api import ops_work_actions

        handler: Handler = getattr(ops_work_actions, name)
        return await handler(ctx, spec, req)

    call.__name__ = name
    return call


async def _sensor_toggle(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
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
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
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
                    "actor": ctx.access.actor,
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
    "schedule.set_cron": _collection_cron,
    "schedule.clear_cron": _collection_cron,
    "sensor.start": _sensor_toggle,
    "sensor.stop": _sensor_toggle,
    "failure.ack": _failure_action,
    "failure.mute": _failure_action,
    "failure.unmute": _failure_action,
    "request.create": _deferred("request_create"),
    "request.cancel": _deferred("request_cancel"),
    "request.dispatch": _deferred("request_dispatch"),
    "dataset.refresh": _deferred("dataset_refresh"),
    "dataset.policy_update": _deferred("dataset_policy_update"),
    "x.map.dataset_preview": _deferred("dataset_preview"),
}


# 입력 판정 ------------------------------------------------------------------
_REDACTION_MARKER = re.compile(r"\[REDACTED(?::[a-z_]+)?\]")


def _reason_has_text(reason: str | None) -> bool:
    """가린 뒤에도 사람이 쓴 글자가 5자 이상 남는가(가림 표식만 남은 사유는 사유가 아니다)."""
    if reason is None:
        return False
    return len(_REDACTION_MARKER.sub("", reason).strip()) >= MIN_REASON_CHARS



def confirm_phrase_for(spec: ActionSpec, req: OpsActionRequest) -> str | None:
    return force_terminate_phrase(req.target.id) if spec.tier == 3 else None


def _dagster_request(req: OpsActionRequest) -> OpsActionRequest:
    """기존 Map UUID 입력 형식은 유지하고 공용 제어기에만 정규형을 넘긴다."""
    if req.target.kind != "run":
        return req
    target = req.target.model_copy(update={"id": str(UUID(req.target.id))})
    return req.model_copy(update={"target": target})


#: Map이 자체 처리기로 실행하는 Dagster 동작. common의 ``job.launch``는 대상이 job이지만 Map은
#: 스케줄 행에서 부르므로 대상이 schedule이고 감사 schedule 서비스를 지난다. 그래서 이것은
#: common 검사(대상 종류가 하나로 고정됨)를 거치지 않는다.
_MAP_OWNED_DAGSTER_ACTIONS: Final[frozenset[str]] = frozenset({"job.launch"})


def validate_request(spec: ActionSpec, req: OpsActionRequest) -> str | None:
    """target·매개변수 판정(저장 전). 거절 코드 또는 ``None``."""
    if req.target.kind not in spec.target_kinds:
        return "TARGET_KIND_INVALID"
    if not req.target.id or len(req.target.id) > 200:
        return "TARGET_INVALID"
    if spec.action in MAP_DRY_RUN_ONLY_ACTIONS and not req.dry_run:
        return "DRY_RUN_REQUIRED"
    if spec.action == "job.launch" and req.target.kind == "schedule":
        # Map 스케줄 행의 run-now(그 스케줄의 실행 설정) — common job 실행기 밖의 Map 경로다.
        return "PARAM_INVALID" if req.params else None
    if spec.action in COLLECTION_ACTIONS:
        return None  # 매개변수는 공용 수집 화면이 검사한다(:meth:`OpsActionService._precheck`).
    if spec.action in DOMAIN_PARAM_ACTIONS:
        # 명세가 DB(카탈로그·정책 문서)에 달려 있다 — 서비스가 저장 전에 비동기로 다시 검사한다
        # (:meth:`OpsActionService._check_params`).
        return None
    if (
        spec.action in dagster_actions.DAGSTER_TARGETS
        and spec.action not in _MAP_OWNED_DAGSTER_ACTIONS
    ):
        try:
            error = dagster_actions.validate_dagster_action(_dagster_request(req))
        except ValueError:
            return "TARGET_INVALID"
        if error:
            return "TARGET_INVALID" if error == "BAD_TARGET" else "PARAM_INVALID"
        return None
    if spec.action in FAILURE_TARGETS:
        # 별칭은 검증에만 사용한다. 원장과 지문은 Map 요청 원문을 유지한다.
        error = validate_failure_alias(req, expected_kind="failure")
        return "PARAM_INVALID" if error else None
    return "PARAM_INVALID" if req.params else None


#: 매개변수 명세가 DB 상태(카탈로그·정책)에 달린 동작 — :mod:`kortravelmap.api.ops_work_actions`
#: ``param_error``가 저장 전에 검사한다.
DOMAIN_PARAM_ACTIONS: Final[frozenset[str]] = frozenset(
    {"request.create", "dataset.policy_update", "x.map.dataset_preview", "dataset.refresh",
     "request.cancel", "request.dispatch"}
)


# 서비스 --------------------------------------------------------------------
class OpsActionStatusRecord(BaseModel):
    """``GET {ops}/actions/{action_id}`` 본문 ``data`` — 저장된 동작과 (unknown이면) 현재 판정."""

    model_config = ConfigDict(extra="forbid")

    action_id: str
    action: str
    target: OpsActionTarget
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
    #: ``requery``면 이 결과는 다시 실행하지 않고 상위를 다시 조회해 확정한 것이다(common
    #: ``ActionStore.resolve_unknown``), ``operator``면 운영자가 대상 상태를 보고 확정했다
    #: (``POST .../resolve``). recover로 다시 실행한 결과는 ``None``이다.
    resolved_by: Literal["requery", "operator"] | None = None
    resolution_actor: str | None = None
    resolution_reason: str | None = None
    observed: dict[str, Any] | None = None


#: 옛 이름(시험·재수출). 공용 대상별 이력 ``OpsActionRecord``와 schema 이름이 겹치지 않게 Map
#: 상태 조회 모델은 ``OpsActionStatusRecord``다.
OpsActionRecord = OpsActionStatusRecord


async def _own_history(
    store: ActionStore,
    actor: str,
    target_kind: str,
    target_id: str,
    allowed: frozenset[str],
    limit: int,
    before: tuple[str, int] | None,
) -> tuple[list[ActionRecord], tuple[str, int] | None]:
    """한 계정의 대상별 이력. 공용 ``list_for_target``에는 계정 조건이 없어 여기서 읽는다."""
    columns = ", ".join(item.name for item in fields(ActionRecord))
    params: dict[str, Any] = {
        "actor": actor, "kind": target_kind, "target": target_id,
        "allowed": sorted(allowed), "limit": limit + 1,
    }
    keyset = ""
    if before is not None:
        keyset = " AND (created_at, id) < (CAST(CAST(:at AS text) AS timestamptz), :id)"
        params["at"], params["id"] = before
    async with store.engine.connect() as conn:
        rows = (await conn.execute(text(
            f"SELECT {columns}, id FROM {store.table} WHERE actor = :actor "
            "AND target_kind = :kind AND target_id = :target "
            f"AND action = ANY(CAST(:allowed AS text[])){keyset} "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        ), params)).mappings().all()
    records = []
    for row in rows[:limit]:
        values = {name: value for name, value in row.items() if name != "id"}
        for name in ("effect", "params"):
            if isinstance(values[name], str):
                values[name] = json.loads(values[name])
        records.append(ActionRecord(**{**values, "action_id": str(values["action_id"])}))
    if len(rows) <= limit:
        return records, None
    return records, (records[-1].created_at.isoformat(), rows[limit - 1]["id"])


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
        collections: MapCollections | None = None,
    ) -> None:
        self.store = store
        self.engine = engine
        self.graphql = graphql
        self.settings = settings
        self.http_client = http_client
        self.collections = collections

    def _context(
        self,
        access: ActionAccess,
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
            access=access,
            action_id=action_id,
            request_id=request_id,
            recover=recover,
            collections=self.collections,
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
        req: OpsActionRequest,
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
        outcome = OpsActionOutcome(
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
        self, ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest, token: str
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
                            actor=ctx.access.actor, action_id=ctx.action_id, token=token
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
            handler.cancel()
            beat.cancel()
            await asyncio.gather(handler, beat, return_exceptions=True)

    def _precheck(
        self, principal: ActionPrincipal, req: OpsActionRequest, *, reason: str | None,
        confirm_text: str | None,
    ) -> tuple[ActionSpec | None, int, str | None]:
        spec = ACTION_SPECS.get(req.action)
        if spec is None:
            return None, 422, "ACTION_UNKNOWN"
        role = role_problem(spec, principal)
        if role is not None:
            return spec, 403, role
        invalid = validate_request(spec, req)
        if invalid is None and spec.action in COLLECTION_ACTIONS and self.collections is not None:
            invalid = self.collections.console.validate(req)
        if invalid is not None:
            return spec, (404 if invalid.endswith("NOT_FOUND") else 422), invalid
        confirm = check_confirmation(
            spec.tier,
            reason=reason,
            confirm_text=confirm_text,
            confirm_phrase=confirm_phrase_for(spec, req),
            dry_run=req.dry_run,
            dry_run_supported=spec.action in MAP_DRY_RUN_ACTIONS,
        )
        if confirm is not None:
            return spec, 422, confirm
        return spec, 0, None

    async def _check_params(self, req: OpsActionRequest) -> str | None:
        """DB 상태에 달린 매개변수 명세 검사(저장 전 — 거절은 저장하지 않는다)."""
        if req.action not in DOMAIN_PARAM_ACTIONS:
            return None
        from kortravelmap.api import ops_work_actions

        return await ops_work_actions.param_error(self, req)

    async def submit(
        self,
        *,
        principal: ActionPrincipal,
        idempotency_key: str | None,
        req: OpsActionRequest,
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
            code is None and spec is not None and spec.tier >= 2 and not req.dry_run
            and not _reason_has_text(req.reason)
        ):
            code, status = "REASON_REQUIRED", 422
        if code is None and spec is not None:
            code = await self._check_params(req)
            status = 404 if code is not None and code.endswith("NOT_FOUND") else 422
        if code is not None or spec is None:
            return _problem(result="rejected", code=code or "ACTION_UNKNOWN", status=status or 422,
                            request_id=request_id, action_id=action_id,
                            title=_TITLES["rejected"])
        begin = await self.store.begin(
            actor=principal.actor,
            action_id=action_id,
            body=req.model_dump(mode="json"),
            # 미리보기(dry-run)는 효과가 없어 tier 0으로 남긴다(common router와 같은 규칙).
            tier=0 if req.dry_run else spec.tier,
            request_id=request_id,
        )
        if begin.kind == "replay":
            assert begin.record is not None
            denied = self._record_problem(principal, begin.record, action_id, request_id)
            if denied is not None:
                return denied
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
        ctx = self._context(principal.access, action_id, request_id, session=session)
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
        req = OpsActionRequest(
            action=record.action,
            target=OpsActionTarget(kind=record.target_kind, id=record.target_id),
        )
        return self._outcome(action_id=record.action_id, req=req, result=result,
                             request_id=request_id, started=started, headers=REPLAY_HEADERS)

    @staticmethod
    def _record_problem(
        principal: ActionPrincipal, record: ActionRecord | None, key: str, request_id: str
    ) -> ActionHttpResult | None:
        if record is None or record.actor != principal.actor or record.action_id != key:
            return _problem(result=None, code="ACTION_NOT_FOUND", status=404,
                            request_id=request_id, action_id=key,
                            title="동작을 찾을 수 없습니다.")
        spec = ACTION_SPECS.get(record.action)
        if spec is None or not principal.access.can_read(record):
            code = role_problem(spec, principal) if spec else None
            return _problem(result="rejected", code=code or "FORBIDDEN", status=403,
                            request_id=request_id, action_id=key, title=_TITLES["rejected"])
        expected_tier = 0 if record.dry_run else spec.tier
        if record.target_kind not in spec.target_kinds or record.tier != expected_tier:
            return _problem(result=None, code="RECOVERY_NEEDS_OPERATOR", status=409,
                            request_id=request_id, action_id=key,
                            title="저장된 동작의 종류나 등급이 달라졌습니다.")
        return None

    async def _lookup(
        self, principal: ActionPrincipal, action_id: str, request_id: str
    ) -> ActionRecord | ActionHttpResult:
        allowed = frozenset(principal.access.visible(ACTION_SPECS))
        if not allowed:
            return _problem(result="rejected", code="FORBIDDEN", status=403,
                            request_id=request_id, action_id=action_id, title=_TITLES["rejected"])
        try:
            key = parse_idempotency_key(action_id)
        except ValueError:
            key = ""
        # 행 잠금과 lease 만료 처리 전에 같은 조회에서 현재 권한을 검사한다.
        record = (
            await self.store.get(principal.actor, key, allowed_actions=allowed) if key else None
        )
        denied = self._record_problem(principal, record, key or action_id, request_id)
        if denied is not None:
            return denied
        assert record is not None
        return record

    async def get(
        self, *, principal: ActionPrincipal, action_id: str, request_id: str
    ) -> ActionHttpResult:
        """같은 actor의 동작 기록 — 화면의 "결과 확인"이다.

        ``unknown``이면 상위를 다시 조회해(:meth:`_requery`) 결과가 정해졌으면 다시 실행하지 않고
        ``ActionStore.resolve_unknown``으로 확정한다(``resolved_by = requery``). 정해지지 않으면
        현재 판정(``observed``)만 싣고 ``unknown``으로 둔다 — 그때는 ``recover``가 다시 실행한다.
        """
        started = time.monotonic()
        record = await self._lookup(principal, action_id, request_id)
        if isinstance(record, ActionHttpResult):
            return record
        key = record.action_id
        observed = None
        if record.result == "unknown":
            try:
                requery = await self._requery(record)
            except DagsterUnavailable:
                observed = {"source": "dagster", "status": "unavailable"}
            else:
                observed = requery.observed
                resolved = await self._resolve(record, requery, request_id)
                if resolved is not None:
                    denied = self._record_problem(principal, resolved, key, request_id)
                    if denied is not None:
                        return denied
                    record = resolved
        view = OpsActionStatusRecord(
            action_id=record.action_id,
            action=record.action,
            target=OpsActionTarget(kind=record.target_kind, id=record.target_id),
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
            resolved_by=(
                record.resolved_by if record.resolved_by in ("requery", "operator") else None
            ),
            resolution_actor=record.resolution_actor,
            resolution_reason=record.resolution_reason,
            observed=observed,
        )
        return ActionHttpResult(
            200, {"data": view.model_dump(mode="json"), "meta": _meta(request_id, started)}
        )

    async def _requery(self, record: ActionRecord) -> Requery:
        """``unknown`` 동작의 상위 현재 상태와, 그것으로 결과가 정해지면 그 결과.

        - ``run.cancel``: run이 ``CANCELING``·``CANCELED``면 효과가 났다(accepted 202), 취소되지
          않고 끝났으면(``SUCCESS``·``FAILURE``) 더 할 수 없다(blocked ``NOT_RUNNING``). 아직
          대기·실행 중이면 정해지지 않는다(recover가 다시 보낸다).
        - ``run.force_terminate``: ``CANCELED``면 accepted 200, 취소되지 않고 끝났으면 blocked
          ``NOT_RUNNING``, 아직 끝나지 않았으면(``CANCELING`` 포함) 정해지지 않는다.
        - ``run.reexecute``: 원본 run의 대체 run(``kortravel/operator-source-run``)이 있으면
          accepted.
        - ``job.launch``(job): 이 동작 tag(``kortravel/action_id``·``kortravel/actor``)의 run이
          있으면 accepted.
        - ``schedule.set_cron``·``schedule.clear_cron``: 저장한 주기의 변경 번호로 정한다. 저장되지
          않았으면 다시 보내도 안전하다(번호가 다르면 막힌다).
        - 그 밖(schedule·sensor·failure): 재조회로 정하지 않는다 — schedule은 claim 표가, 나머지는
          다시 보내도 안전한 처리기가 recover에서 정한다.
        """
        spec = ACTION_SPECS.get(record.action)
        if record.action in ("run.cancel", "run.force_terminate"):
            run = await self.graphql.run_for_action(record.target_id)
            status = None if run is None else str(run.get("status"))
            observed: dict[str, Any] = {"run_id": record.target_id, "status": status}
            effect = {"run_id": record.target_id, "status": status}
            canceled = (
                {"CANCELING", "CANCELED"} if record.action == "run.cancel" else {"CANCELED"}
            )
            if status in canceled and spec is not None:
                return Requery(observed, _accepted(spec, effect))
            if status in _FINISHED_RUN_STATUSES:
                return Requery(observed, _blocked("NOT_RUNNING", effect))
            return Requery(observed, None)
        if record.action in COLLECTION_ACTIONS and spec is not None:
            decision = (
                await self.collections.console.observe(record) if self.collections else None
            )
            if decision is None or decision.result == "unknown":
                return Requery(None, None)
            return Requery(decision.effect, _decided(spec, decision))
        if record.action == "run.reexecute":
            runs = await self.graphql.find_runs_by_tag(OPERATOR_SOURCE_RUN_TAG, record.target_id)
            new_run = str(runs[0]["runId"]) if runs else None
            if new_run is not None and spec is not None:
                return Requery(
                    {"run_id": new_run},
                    _accepted(spec, {"run_id": new_run, "source_run_id": record.target_id}),
                )
            return Requery({"run_id": None}, None)
        if record.action == "job.launch" and record.target_kind == "job":
            # action_id는 actor 안에서만 유일하다 — actor tag도 함께 맞춘다.
            runs = await self.graphql.find_runs_by_tags(
                {"kortravel/action_id": record.action_id, "kortravel/actor": record.actor}
            )
            launched = str(runs[0]["runId"]) if runs else None
            if launched is not None and spec is not None:
                return Requery(
                    {"run_id": launched},
                    _accepted(spec, {"run_id": launched, "job_name": record.target_id}),
                )
            return Requery({"run_id": None}, None)
        return Requery(None, None)

    async def _resolve(
        self, record: ActionRecord, requery: Requery, request_id: str
    ) -> ActionRecord | None:
        """재조회로 정해진 결과를 ``unknown`` 확정으로 남긴다(다시 실행하지 않는다).

        다른 요청이 먼저 확정했거나 recover가 새 시도를 열었으면(``None``) 그 기록이 정본이다.
        """
        decided = requery.resolution
        if decided is None:
            return None
        resolved = await self.store.resolve_unknown(
            record.actor,
            record.action_id,
            result=decided.result,
            http_status=decided.http_status,
            effect=decided.effect,
            reason_code=decided.reason_code,
            request_id=request_id,
        )
        if resolved is None:
            # 경합 뒤에도 앞에서 권한을 확인한 동작만 다시 읽는다.
            return await self.store.get(
                record.actor, record.action_id, allowed_actions=frozenset({record.action}),
            )
        return resolved

    async def recover(
        self,
        *,
        principal: ActionPrincipal,
        action_id: str,
        request_id: str,
        confirm_text: str | None,
    ) -> ActionHttpResult:
        """``unknown`` 동작 확정. 먼저 상위를 다시 조회해 결과가 정해지면 다시 실행하지 않고
        ``resolve_unknown``으로 확정한다. 정해지지 않을 때만(다시 보내야 효과를 알 수 있다) 역할·
        tier를 그 시점에 다시 본 뒤 ``reopen_for_recover``로 새 시도를 열어 처리기를 다시 부른다."""
        started = time.monotonic()
        record = await self._lookup(principal, action_id, request_id)
        if isinstance(record, ActionHttpResult):
            return record
        key = record.action_id
        if record.result != "unknown":
            return _problem(result=None, code="ACTION_NOT_UNKNOWN", status=409,
                            request_id=request_id, action_id=key,
                            title="결과를 모르는 동작만 복구할 수 있습니다.")
        req = OpsActionRequest(
            action=record.action,
            target=OpsActionTarget(kind=record.target_kind, id=record.target_id),
            reason=record.reason,
            confirm_text=confirm_text,
            params=record.params,
            dry_run=record.dry_run,
        )
        try:
            requery: Requery | None = await self._requery(record)
        except DagsterUnavailable:
            requery = None  # 재조회도 못 하면 다시 보내 본다(처리기가 같은 판정으로 unknown을 낸다)
        if requery is not None and requery.resolution is not None:
            resolved = await self._resolve(record, requery, request_id)
            if resolved is not None:
                denied = self._record_problem(principal, resolved, key, request_id)
                if denied is not None:
                    return denied
            if resolved is not None and resolved.state == "in_progress":
                return _problem(result=None, code=IDEMPOTENCY_IN_PROGRESS, status=409,
                                request_id=request_id, action_id=key,
                                title="같은 동작을 처리하는 중입니다.")
            if resolved is not None and resolved.result not in (None, "unknown"):
                return self._outcome(
                    action_id=key,
                    req=req,
                    result=HandlerResult(
                        resolved.result,  # type: ignore[arg-type]
                        resolved.http_status or result_http_status(resolved.result),
                        resolved.effect,
                        resolved.reason_code,
                    ),
                    request_id=request_id,
                    started=started,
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
            ctx = self._context(principal.access, key, request_id, recover=True)
            result = await self._run_handler(ctx, spec, req, token)
        await self._complete(principal.actor, key, token, result)
        return self._outcome(action_id=key, req=req, result=result, request_id=request_id,
                             started=started)

    # 대상별 감사 이력·운영자 확정(parity §3.1) ---------------------------------------
    async def history(
        self,
        *,
        principal: ActionPrincipal,
        target_kind: str,
        target_id: str,
        page_size: int,
        before: tuple[str, int] | None,
    ) -> tuple[list[ActionRecord], tuple[str, int] | None] | None:
        """대상 하나의 감사 이력(최신 순). 현재 주체가 실행할 수 있는 그 대상 kind의 동작만.

        동작 권한이 하나도 없으면 ``None``(403). 관리자는 모든 계정의 행을, 운영자는 자기 행만 본다
        (재생·복구는 관리자도 자기 것만)."""
        visible = principal.access.visible(ACTION_SPECS)
        if not visible:
            return None
        allowed = frozenset(
            name for name in visible if target_kind in ACTION_SPECS[name].target_kinds
        )
        owner = record_owner(principal)
        if owner is not None:
            return await _own_history(
                self.store, owner, target_kind, target_id, allowed, page_size, before
            )
        return await self.store.list_for_target(
            target_kind, target_id, allowed_actions=allowed, limit=page_size, before=before
        )

    async def resolve(
        self,
        *,
        principal: ActionPrincipal,
        action_id: str,
        actor: str | None,
        resolution: Literal["applied", "not_applied"],
        reason: str,
        request_id: str,
        session: AsyncSession | None = None,
    ) -> ActionHttpResult:
        """결과 미상(``unknown``)을 운영자가 대상 상태를 보고 확정한다.

        ``applied`` → ``accepted``, ``not_applied`` → ``blocked``
        (``OPERATOR_CONFIRMED_NOT_APPLIED``).
        다른 계정의 동작은 관리자만 확정한다(운영자에게는 그 기록이 없다). 스케줄 동작이면 Map
        schedule claim(그 스케줄의 후속 조작을 막는 도메인 fencing, ``command_id = action_id``)도
        같은 판정으로 해제한다 — 옛 ``POST /schedules/{name}/claims/{id}/resolve``의 대체다.
        """
        started = time.monotonic()
        visible = principal.access.visible(ACTION_SPECS)
        if not visible:
            return _problem(result="rejected", code="FORBIDDEN", status=403,
                            request_id=request_id, action_id=action_id,
                            title=_TITLES["rejected"])
        owner = actor or principal.actor
        try:
            if record_owner(principal) not in (None, owner):
                raise ValueError("다른 계정의 동작")
            key = parse_idempotency_key(action_id)
        except ValueError:
            return _problem(result=None, code="ACTION_NOT_FOUND", status=404,
                            request_id=request_id, action_id=action_id,
                            title="동작을 찾을 수 없습니다.")
        text_reason = redact_text(reason.strip())
        if not _reason_has_text(text_reason):
            return _problem(result="rejected", code="REASON_REQUIRED", status=422,
                            request_id=request_id, action_id=key, title=_TITLES["rejected"])
        # 스케줄 명령의 claim이 아직 안전 확인 시각 전이면 확정하지 않는다. 기록을 먼저
        # 확정하면 실제 명령이 뒤늦게 반영돼도 장부는 "미반영"이고, 풀지 못한 claim이 그
        # 스케줄을 잠근다(command_id = action_id).
        pending = await self._pending_schedule_claim(key, session)
        if pending == "unavailable":
            return _problem(result=None, code="CLAIM_STATE_UNAVAILABLE", status=503,
                            request_id=request_id, action_id=key,
                            title="스케줄 claim 상태를 확인할 수 없습니다.")
        if pending is not None:
            return _problem(result=None, code="CLAIM_NOT_RESOLVABLE", status=409,
                            request_id=request_id, action_id=key,
                            title=(f"아직 실행 중일 수 있어 {pending.isoformat()} 뒤에 "
                                   "확정할 수 있습니다."))
        # common resolve_by_operator는 (동작, 대상 kind) 쌍으로 거른다 — 한 동작이 대상 kind
        # 둘(job.launch: job·schedule)이면 kind마다 한 번 더 부른다.
        record: ActionRecord | None = None
        state: str = "not_found"
        for kinds in _target_kind_rounds(visible):
            state, record = await self.store.resolve_by_operator(
                owner, key, resolver=principal.actor, resolution=resolution,
                reason=text_reason, targets=kinds, request_id=request_id,
            )
            if state != "not_found":
                break
        if record is None or state == "not_found":
            return _problem(result=None, code="ACTION_NOT_FOUND", status=404,
                            request_id=request_id, action_id=key,
                            title="동작을 찾을 수 없습니다.")
        if state == "dry_run":
            return _problem(result=None, code="ACTION_NOT_RESOLVABLE", status=409,
                            request_id=request_id, action_id=key,
                            title="미리보기 동작은 확정하지 않습니다.")
        if state == "in_progress":
            return _problem(result=None, code=IDEMPOTENCY_IN_PROGRESS, status=409,
                            request_id=request_id, action_id=key,
                            title="같은 동작을 처리하는 중입니다.")
        if state == "not_unknown":
            return _problem(result=None, code="ACTION_NOT_UNKNOWN", status=409,
                            request_id=request_id, action_id=key,
                            title="결과를 모르는 동작만 확정할 수 있습니다.")
        if record.target_kind == "schedule":
            await self._resolve_schedule_claim(record, resolution, principal.actor,
                                               text_reason, session)
        outcome = OpsActionOutcome(
            action_id=record.action_id,
            action=record.action,
            target=OpsActionTarget(kind=record.target_kind, id=record.target_id),
            result=record.result or "unknown",
            effect=record.effect,
            reason_code=record.reason_code,
        )
        return ActionHttpResult(
            200, {"data": outcome.model_dump(mode="json"), "meta": _meta(request_id, started)}
        )

    async def _pending_schedule_claim(
        self, key: str, session: AsyncSession | None
    ) -> datetime | Literal["unavailable"] | None:
        """claim이 아직 해소할 수 없으면 해소 가능 시각(저장소 오류면 ``"unavailable"``)."""
        if session is None and self.engine is None:
            return None
        async with contextlib.AsyncExitStack() as stack:
            if session is None:
                session = await stack.enter_async_context(
                    AsyncSession(self.engine, expire_on_commit=False)
                )
            try:
                return await dagster_schedule_service.pending_schedule_claim_resolvable_at(
                    session, command_id=UUID(key)
                )
            except dagster_schedule_service.DagsterScheduleStorageUnavailable:
                return "unavailable"

    async def _resolve_schedule_claim(
        self,
        record: ActionRecord,
        resolution: Literal["applied", "not_applied"],
        resolver: str,
        reason: str,
        session: AsyncSession | None,
    ) -> None:
        """그 동작이 잡은 schedule claim이 남아 있으면 같은 판정으로 푼다(없으면 그대로)."""
        async with contextlib.AsyncExitStack() as stack:
            if session is None:
                session = await stack.enter_async_context(
                    AsyncSession(self.engine, expire_on_commit=False)
                )
            try:
                await dagster_schedule_service.resolve_schedule_active_claim(
                    session,
                    schedule_name=record.target_id,
                    command_id=UUID(record.action_id),
                    resolution=(
                        "confirmed_applied" if resolution == "applied"
                        else "confirmed_not_applied"
                    ),
                    actor=resolver,
                    reason=reason,
                )
            except dagster_schedule_service.DagsterScheduleClaimNotFound:
                # claim이 이미 풀렸다(정상 완료·다른 해소).
                return
            except dagster_schedule_service.DagsterScheduleClaimResolutionConflict as exc:
                # 안전 확인 시각 전 claim은 사전 확인이 막는다. 여기 오는 것은 이미 해소됐거나
                # 결과가 확정된 claim이다.
                logger.warning(
                    "schedule claim 해제 건너뜀 action_id=%s: %s", record.action_id, exc
                )
                return
            except dagster_schedule_service.DagsterScheduleStorageUnavailable:
                logger.warning("schedule claim 해제 실패(저장소) action_id=%s", record.action_id)


def _target_kind_rounds(visible: list[str]) -> list[dict[str, str]]:
    """``resolve_by_operator`` ``targets``(동작 → kind 하나)를 kind가 둘인 동작까지 나눈다."""
    rounds: list[dict[str, str]] = []
    for name in visible:
        for index, kind in enumerate(sorted(ACTION_SPECS[name].target_kinds)):
            while len(rounds) <= index:
                rounds.append({})
            rounds[index][name] = kind
    return rounds
