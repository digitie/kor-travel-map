"""Map 실행 단위·데이터셋을 공용 운영 계약(parity §3.2·§3.3)으로 옮기는 투영과 매개변수 명세.

공용 화면(``WorkItemList``·``WorkItemDetail``·``DatasetFreshness``·``DatasetDetail``·
``PolicyEditor``)은
``OpsWorkItem``·``OpsDatasetItem``·``OpsPolicyDocument`` 모양만 안다. 이 모듈은 Map 고유 기록
(파이프라인 root·import job·갱신 요청·provider×dataset×sync_scope×operation 행·갱신 정책)을 그
모양으로 옮기고, 입력이 필요한 동작의 매개변수 명세(``OpsActionParam``)를 낸다. 값과 판정은 Map
서비스가 그대로 정본이다 — 여기서는 모양만 바꾼다.

식별자.

- 작업 단위: ``(kind, item_id)`` = ``("import_job" | "update_request", <uuid>)``.
  행 동작의 대상도 같은 모양이다(``request.cancel``·``request.dispatch``).
- 데이터셋 행: :func:`dataset_key` =
  ``"<provider_dataset_id>|<operation_key 또는 *>|<sync_scope>"``.
  sync_scope가 마지막이라 ``external_system:<이름>``처럼 구분자를 담아도 풀 수 있다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any, Final, Literal
from uuid import UUID

from kortravelcommon.dagster_diagnostics import run_phase
from kortravelcommon.ops import models as ops
from kortravelcommon.ops.redaction import redact_text

from kortravelmap.api.auth import hide_requesters, shown_actor
from kortravelmap.api.ops_actions import ActionPrincipal
from kortravelmap.api.ops_actions import allowed_action as _allowed

__all__ = [
    "POLICY_FIELDS",
    "PREVIEW_PARAMS",
    "REQUEST_CREATE_TARGET",
    "WORK_ITEM_KINDS",
    "dataset_key",
    "parse_dataset_key",
    "parse_work_item_target",
    "policy_document",
    "request_create_params",
]

WORK_ITEM_KINDS: Final[tuple[str, ...]] = ("import_job", "update_request")
#: ``request.create``의 대상 재정의(범주 — 아직 id가 없다).
REQUEST_CREATE_TARGET: Final[ops.OpsActionTarget] = ops.OpsActionTarget(
    kind="work_item", id="update_request"
)
_KEY_SEPARATOR: Final[str] = "|"
_NO_OPERATION: Final[str] = "*"
_TERMINAL: Final[frozenset[str]] = frozenset({"done", "failed", "cancelled"})


# 식별자 ---------------------------------------------------------------------
def dataset_key(provider_dataset_id: int, sync_scope: str, operation_key: str | None) -> str:
    return _KEY_SEPARATOR.join(
        (str(provider_dataset_id), operation_key or _NO_OPERATION, sync_scope)
    )


def parse_dataset_key(key: str) -> tuple[int, str, str | None]:
    """:func:`dataset_key`의 역. 형식이 틀리면 ``ValueError``."""
    parts = key.split(_KEY_SEPARATOR, 2)
    if len(parts) != 3 or not parts[0].isascii() or not parts[0].isdigit() or not parts[2]:
        raise ValueError("dataset_key 형식이 아닙니다.")
    provider_dataset_id = int(parts[0])
    if provider_dataset_id < 1 or not parts[1]:
        raise ValueError("dataset_key 형식이 아닙니다.")
    return provider_dataset_id, parts[2], None if parts[1] == _NO_OPERATION else parts[1]


def parse_work_item_target(kind: str, item_id: str) -> tuple[str, str]:
    """작업 단위 대상 → ``(kind, 정규 uuid)``. 틀리면 ``ValueError``."""
    if kind not in WORK_ITEM_KINDS:
        raise ValueError("작업 kind가 아닙니다.")
    return kind, str(UUID(item_id))


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _short(value: str | None, limit: int = 300) -> str | None:
    if not value:
        return None
    return redact_text(value)[:limit]


# 작업 단위 ---------------------------------------------------------------------
def work_item_status(status: str, cancellation_status: str | None) -> ops.WorkItemStatus:
    """Map OperationState(+진행 중 취소) → 공용 작업 상태."""
    if status not in _TERMINAL and cancellation_status in ("in_progress", "retryable"):
        return "canceling"
    if status in ("queued", "running", "done", "failed", "cancelled"):
        return status  # type: ignore[return-value]
    return "failed"


def _cancellation(summary: Any | None) -> ops.OpsCancellation | None:
    """``PipelineCancellationSummaryRecord``·``...DetailRecord`` → 공용 취소 모양."""
    if summary is None:
        return None
    state_map: dict[str, Literal["requested", "in_progress", "done", "failed"]] = {
        "in_progress": "in_progress",
        "retryable": "failed",
        "completed": "done",
        "failed": "failed",
    }
    members = getattr(summary, "members", None) or []
    runs = getattr(summary, "dagster_runs", None) or []
    error = getattr(summary, "error", None)
    return ops.OpsCancellation(
        state=state_map.get(str(summary.status), "failed"),
        reason=_short(summary.reason, 500),
        unresolved=int(summary.unresolved_member_count),
        retryable=bool(summary.retryable),
        error=(
            ops.OpsWorkItemError(
                code=_error_code(getattr(error, "code", None)),
                message=_short(getattr(error, "message", None)),
            )
            if error is not None
            else None
        ),
        warnings=[_short(w) or "" for w in (getattr(summary, "warnings", None) or [])],
        failed_members=[
            str(m.job_id) for m in members if getattr(m, "result", None) == "cancel_failed"
        ],
        failed_runs=[
            str(r.dagster_run_id)
            for r in runs
            if getattr(r, "dagster_run_id", None) and getattr(r, "result", None) == "cancel_failed"
        ],
    )


def _error_code(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    code = "".join(ch if ch.isalnum() else "_" for ch in value.upper()).strip("_")[:64]
    return code if code and code[0].isalpha() else None


def _dimensions(datasets: Sequence[Any]) -> list[ops.OpsDimension]:
    if not datasets:
        return []
    first = datasets[0]
    dims = [
        ops.OpsDimension(key="provider", label="provider", value=first.provider),
        ops.OpsDimension(key="dataset", label="dataset", value=first.dataset_key),
        ops.OpsDimension(key="sync_scope", label="범위", value=first.sync_scope),
        ops.OpsDimension(key="operation", label="operation", value=first.operation_key),
    ]
    if len(datasets) > 1:
        dims.append(
            ops.OpsDimension(key="datasets", label="데이터셋 수", value=str(len(datasets)))
        )
    return dims


def _run(run_id: str | None, status: str | None) -> ops.OpsWorkItemRun | None:
    if not run_id:
        return None
    return ops.OpsWorkItemRun(
        run_id=run_id,
        status=status if run_phase(status) != "unknown" else None,
    )


def work_item_actions(
    kind: str, status: ops.WorkItemStatus, principal: ActionPrincipal
) -> list[ops.OpsAllowedAction]:
    """작업 행 동작 — 취소(tier 2)·대기 요청 즉시 실행(tier 1)."""
    terminal = status in ("done", "failed", "cancelled")
    items = _allowed(
        "request.cancel",
        principal,
        "ALREADY_TERMINAL" if terminal else "CANCEL_IN_PROGRESS" if status == "canceling" else None,
    )
    if kind == "update_request":
        items += _allowed(
            "request.dispatch", principal, None if status == "queued" else "NOT_QUEUED"
        )
    return items


def work_item_from_root(row: Any, principal: ActionPrincipal) -> ops.OpsWorkItem:
    """파이프라인 root(``PipelineExecutionRootRecord``) → ``OpsWorkItem``."""
    cancellation = _cancellation(row.cancellation)
    status = work_item_status(
        str(row.status), str(row.cancellation.status) if row.cancellation else None
    )
    label = (
        f"갱신 요청 · {row.scope_type}" if row.kind == "update_request" and row.scope_type
        else row.projected_job.job_kind if row.kind == "import_job"
        else "갱신 요청"
    )
    summary = None
    if row.linked_job_count > 1:
        summary = f"연결 작업 {row.linked_job_count}건"
    return ops.OpsWorkItem(
        kind=row.kind,
        item_id=str(row.id),
        label=label,
        status=status,
        created_at=_aware(row.created_at),
        started_at=_aware(row.started_at),
        finished_at=_aware(row.finished_at),
        actor=shown_actor(principal, row.operator),
        priority=row.priority,
        progress=(
            ops.OpsProgress(
                ratio=max(0.0, min(1.0, row.progress / 100)) if row.progress is not None else None,
                stage=row.current_stage,
            )
            if row.progress is not None or row.current_stage
            else None
        ),
        dimensions=_dimensions(row.provider_datasets),
        summary=summary,
        run=_run(row.dagster_run_id, row.dagster_run_status),
        parent=None,
        error=(
            ops.OpsWorkItemError(code=None, message=_short(row.error_message))
            if row.error_message
            else None
        ),
        cancellation=cancellation,
        allowed_actions=work_item_actions(row.kind, status, principal),
    )


def run_event(event: Any) -> ops.OpsRunEvent:
    """``PipelineJobEventRecord``·``OpsDatasetEventRecord`` → 공용 이벤트 행."""
    level = str(event.level).upper()
    if level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        level = "INFO"
    return ops.OpsRunEvent(
        log_id=str(event.event_id),
        at=_aware(event.occurred_at),
        level=level,
        step_key=event.stage,
        event=event.code or "event",
        message=_short(event.message, 2048),
    )


def work_item_detail(
    data: Any, principal: ActionPrincipal
) -> ops.OpsWorkItemDetail:
    """``PipelineExecutionDetailData`` → ``OpsWorkItemDetail``(상세 kind의 요약 + 연결 + 이벤트)."""
    data = hide_requesters(data, principal)  # payload에 요청 원문이 들어간다.
    execution, root = data.execution, data.root
    item = work_item_from_root(root, principal)
    if (execution.kind, str(execution.id)) != (root.kind, str(root.id)):
        # import job 구성원 상세 — 요약은 그 job, 동작은 root(취소는 계층 전체)에 건다.
        status = work_item_status(
            str(execution.status), str(root.cancellation.status) if root.cancellation else None
        )
        item = item.model_copy(update={
            "kind": execution.kind,
            "item_id": str(execution.id),
            "label": execution.job_kind or execution.operation_key or execution.kind,
            "status": status,
            "created_at": _aware(execution.created_at),
            "started_at": _aware(execution.started_at),
            "finished_at": _aware(execution.finished_at),
            "progress": (
                ops.OpsProgress(
                    ratio=max(0.0, min(1.0, execution.progress / 100))
                    if execution.progress is not None else None,
                    stage=execution.current_stage,
                )
                if execution.progress is not None or execution.current_stage
                else None
            ),
            "dimensions": _dimensions(execution.provider_datasets),
            "run": _run(execution.dagster_run_id, execution.dagster_run_status),
            "parent": ops.OpsWorkItemRef(
                kind=root.kind, item_id=str(root.id), status=item.status
            ),
            "error": (
                ops.OpsWorkItemError(code=None, message=_short(execution.error_message))
                if execution.error_message else None
            ),
            "allowed_actions": work_item_actions(execution.kind, status, principal)
            if execution.kind == "update_request" else [],
        })
    if data.cancellation is not None:
        item = item.model_copy(update={"cancellation": _cancellation(data.cancellation)})
    item = item.model_copy(update={
        "actor": shown_actor(principal, execution.operator) or item.actor,
        "priority": execution.priority if execution.priority is not None else item.priority,
    })
    members = [
        ops.OpsWorkItemMember(
            key=str(member.operation_member_id),
            label=f"{member.provider}/{member.dataset_key} · {member.sync_scope} · "
            f"{member.operation_key}",
            status=str(member.status),
            run_id=None,
            error=None,
        )
        for member in execution.provider_datasets
    ]
    if data.cancellation is not None:
        for member in data.cancellation.members:
            if member.result == "cancel_failed":
                members.append(
                    ops.OpsWorkItemMember(
                        key=f"cancel:{member.job_id}",
                        label=f"취소 실패 구성원 {member.job_id}",
                        status="cancel_failed",
                        run_id=member.dagster_run_id,
                        error=ops.OpsWorkItemError(
                            code="CANCEL_FAILED", message=None
                        ),
                    )
                )
    related: list[ops.OpsWorkItemRelation] = []
    if (execution.kind, str(execution.id)) != (root.kind, str(root.id)):
        related.append(ops.OpsWorkItemRelation(
            relation="parent", kind=root.kind, id=str(root.id), label=item.label
        ))
    if root.projected_job is not None and str(root.projected_job.id) != str(execution.id):
        related.append(ops.OpsWorkItemRelation(
            relation="projected", kind="import_job", id=str(root.projected_job.id),
            label=root.projected_job.job_kind,
        ))
    job = data.import_job
    if job is not None:
        if job.parent_job_id is not None:
            related.append(ops.OpsWorkItemRelation(
                relation="parent", kind="import_job", id=str(job.parent_job_id), label=None
            ))
        if job.load_batch_id is not None:
            related.append(ops.OpsWorkItemRelation(
                relation="batch", kind="load_batch", id=str(job.load_batch_id), label=None
            ))
        if execution.kind == "update_request":
            related.append(ops.OpsWorkItemRelation(
                relation="child", kind="import_job", id=str(job.job_id), label=job.kind
            ))
    if execution.kind == "import_job" and data.update_request is not None:
        related.append(ops.OpsWorkItemRelation(
            relation="request", kind="update_request",
            id=str(data.update_request.request_id), label=None,
        ))
    run_id = execution.dagster_run_id or (job.dagster_run_id if job is not None else None)
    if run_id:
        related.append(ops.OpsWorkItemRelation(relation="run", kind="run", id=run_id, label=None))
    payload: dict[str, Any] = {}
    if data.update_request is not None:
        payload["update_request"] = data.update_request.model_dump(mode="json")
    if job is not None:
        payload["import_job"] = job.model_dump(mode="json")
    return ops.OpsWorkItemDetail(
        item=item,
        members=members,
        related=related,
        payload=_redact_json(payload) if payload else None,
        events=[run_event(event) for event in data.events],
        events_next_cursor=data.events_next_cursor,
    )


def _redact_json(value: Any) -> Any:
    """요청·job payload의 문자열 값을 가린다(키는 그대로)."""
    if isinstance(value, dict):
        return {key: _redact_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_json(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def work_item_from_dataset_execution(execution: Any) -> ops.OpsWorkItem:
    """데이터셋 상세의 실행(``OpsDatasetExecution``) → 동작 없는 ``OpsWorkItem``."""
    status = work_item_status(
        str(execution.status),
        str(execution.cancellation.status) if execution.cancellation else None,
    )
    return ops.OpsWorkItem(
        kind=execution.kind,
        item_id=str(execution.id),
        label=execution.projected_job.job_kind if execution.projected_job else execution.kind,
        status=status,
        created_at=_aware(execution.created_at),
        started_at=_aware(execution.started_at),
        finished_at=_aware(execution.finished_at),
        dimensions=_dimensions(execution.provider_datasets),
        run=_run(execution.dagster_run_id, execution.dagster_run_status),
        error=(
            ops.OpsWorkItemError(code=None, message=_short(execution.error_message))
            if execution.error_message else None
        ),
        cancellation=_cancellation(execution.cancellation),
    )


def _work_item_ref(execution: Any | None) -> ops.OpsWorkItemRef | None:
    if execution is None:
        return None
    status = work_item_status(
        str(execution.status),
        str(execution.cancellation.status) if execution.cancellation else None,
    )
    return ops.OpsWorkItemRef(kind=execution.kind, item_id=str(execution.id), status=status)


# 데이터셋 ---------------------------------------------------------------------
def freshness_state(
    state: str, *, consecutive_failures: int, last_success_at: datetime | None,
    last_failure_at: datetime | None,
) -> ops.FreshnessState:
    """Map freshness(never_run·fresh·overdue·disabled·unknown) → 공용 상태.

    마지막 시도가 실패이고 연속 실패가 있으면 ``failing``이다(신선도와 별개로 운영자가 먼저 볼
    상태). ``overdue``는 SLA를 넘긴 것이라 ``stale``이다."""
    if state in ("never_run", "disabled"):
        return state  # type: ignore[return-value]
    failing = consecutive_failures > 0 and last_failure_at is not None and (
        last_success_at is None or last_failure_at >= last_success_at
    )
    if failing:
        return "failing"
    if state == "overdue":
        return "stale"
    if state == "fresh":
        return "fresh"
    return "unknown"


def refresh_disabled_reason(
    *,
    catalog_state: str,
    mutable: bool,
    catalog: Any | None,
    refresh_policy: Any | None,
    sync_scope: str,
    operation_key: str | None,
    active_execution: Any | None,
) -> str | None:
    """"지금 갱신"이 막힌 사유 코드(옛 화면 ``refreshDisabledReason``과 같은 순서·판정)."""
    if catalog_state == "orphan":
        return "ORPHAN_DATASET"
    if not mutable:
        return "NOT_MUTABLE"
    if refresh_policy is not None and refresh_policy.enabled is False:
        return "POLICY_DISABLED"
    if refresh_policy is not None and refresh_policy.targeted_policy == "disabled":
        return "TARGETED_POLICY_DISABLED"
    if catalog is None:
        return "NO_CATALOG"
    capability = catalog.scope_refresh
    if not catalog.is_refreshable:
        return "NOT_REFRESHABLE"
    if capability.effect == "none":
        return "NO_REFRESH_SCOPE"
    if operation_key is None:
        return "NO_OPERATION"
    if sync_scope != capability.default_sync_scope and sync_scope not in (
        capability.allowed_sync_scopes
    ):
        if capability.effect == "dataset_wide":
            return "NON_DEFAULT_SCOPE"
        if sync_scope.startswith("external_system:"):
            return "INACTIVE_EXTERNAL_SCOPE"
        return "SCOPE_NOT_ALLOWED"
    if active_execution is not None:
        return "ACTIVE_EXECUTION"
    return None


def _policy(refresh_policy: Any | None, sla_seconds: int | None) -> ops.OpsDatasetPolicy:
    if refresh_policy is None:
        return ops.OpsDatasetPolicy(
            revision=0,
            expected_interval_ms=None,
            sla_ms=sla_seconds * 1000 if sla_seconds is not None else None,
            enabled=None,
            summary="정책 없음",
        )
    interval = refresh_policy.optimal_interval_seconds or refresh_policy.system_interval_seconds
    return ops.OpsDatasetPolicy(
        revision=int(refresh_policy.revision),
        expected_interval_ms=interval * 1000 if interval else None,
        sla_ms=sla_seconds * 1000 if sla_seconds is not None else None,
        enabled=bool(refresh_policy.enabled),
        summary=f"targeted={refresh_policy.targeted_policy} · 동시 {refresh_policy.max_concurrent}",
    )


def dataset_item(
    *,
    provider_dataset_id: int,
    provider: str,
    dataset: str,
    sync_scope: str,
    operation_key: str | None,
    catalog_state: str,
    mutable: bool,
    catalog: Any | None,
    refresh_policy: Any | None,
    freshness: Any,
    consecutive_failures: int,
    last_success_at: datetime | None,
    last_failure_at: datetime | None,
    eligible_after: datetime | None,
    schedule: Any,
    latest_execution: Any | None,
    active_execution: Any | None,
    issues: Any,
    principal: ActionPrincipal,
    now: datetime | None = None,
) -> ops.OpsDatasetItem:
    current = now or datetime.now(UTC)
    success, failure, after = _aware(last_success_at), _aware(last_failure_at), _aware(
        eligible_after
    )
    attempts = [value for value in (success, failure) if value is not None]
    refresh_reason = refresh_disabled_reason(
        catalog_state=catalog_state, mutable=mutable, catalog=catalog,
        refresh_policy=refresh_policy, sync_scope=sync_scope, operation_key=operation_key,
        active_execution=active_execution,
    )
    preview_reason = (
        None if catalog is not None and catalog.preview.supported else "PREVIEW_NOT_SUPPORTED"
    )
    policy_reason = (
        "ORPHAN_DATASET" if catalog_state == "orphan" else None if mutable else "NOT_MUTABLE"
    )
    actions = [
        *_allowed("dataset.refresh", principal, refresh_reason),
        *[
            item.model_copy(update={"dry_run": True})
            for item in _allowed(
                "dataset.refresh", principal,
                refresh_reason if refresh_reason != "ACTIVE_EXECUTION" else None,
            )
        ],
        *[
            item.model_copy(update={"dry_run": True, "params": list(PREVIEW_PARAMS)})
            for item in _allowed("x.map.dataset_preview", principal, preview_reason)
        ],
        *_allowed("dataset.policy_update", principal, policy_reason),
    ]
    label = catalog.label if catalog is not None else f"{provider}/{dataset}"
    return ops.OpsDatasetItem(
        dataset_key=dataset_key(provider_dataset_id, sync_scope, operation_key),
        label=label,
        state=freshness_state(
            str(freshness.state), consecutive_failures=consecutive_failures,
            last_success_at=success, last_failure_at=failure,
        ),
        flags=ops.OpsDatasetFlags(
            quarantined=False,
            cooldown=after is not None and after > current,
            quota_exhausted=False,
        ),
        policy=_policy(refresh_policy, freshness.sla_seconds),
        actual=ops.OpsDatasetActual(
            last_success_at=success,
            last_attempt_at=max(attempts) if attempts else None,
            observed_interval_p50_ms=None,
        ),
        consecutive_failures=max(0, consecutive_failures),
        cooldown_until=after if after is not None and after > current else None,
        quota=None,
        completeness=None,
        allowed_actions=actions,
        dimensions=[
            ops.OpsDimension(key="provider", label="provider", value=provider),
            ops.OpsDimension(key="dataset", label="dataset", value=dataset),
            ops.OpsDimension(key="sync_scope", label="범위", value=sync_scope),
            ops.OpsDimension(key="operation", label="operation", value=operation_key),
        ],
        next_run_at=_aware(schedule.next_scheduled_at),
        schedule_names=list(schedule.schedule_names),
        issues=ops.OpsDatasetIssues(
            open_count=issues.open_count, severity_counts=dict(issues.severity_counts)
        ),
        active_work_item=_work_item_ref(active_execution),
        latest_work_item=_work_item_ref(latest_execution),
    )


def dataset_item_from_row(row: Any, principal: ActionPrincipal) -> ops.OpsDatasetItem:
    """``OpsDatasetGridRow`` → ``OpsDatasetItem``."""
    return dataset_item(
        provider_dataset_id=row.provider_dataset_id,
        provider=row.provider,
        dataset=row.dataset_key,
        sync_scope=row.sync_scope,
        operation_key=row.operation_key,
        catalog_state=row.catalog_state,
        mutable=row.mutable,
        catalog=row.catalog,
        refresh_policy=row.refresh_policy,
        freshness=row.freshness,
        consecutive_failures=row.consecutive_failures,
        last_success_at=row.last_success_at,
        last_failure_at=row.last_failure_at,
        eligible_after=row.eligible_after,
        schedule=row.schedule,
        latest_execution=row.latest_execution,
        active_execution=row.active_execution,
        issues=row.dataset_issues,
        principal=principal,
    )


def dataset_detail(
    data: Any, *, sync_scope: str, operation_key: str | None, principal: ActionPrincipal
) -> ops.OpsDatasetDetail:
    """``OpsDatasetDetailData`` → ``OpsDatasetDetail``. 행 요약은 고른 범위(scope 상태)로 만든다."""
    scopes = list(data.scopes)
    current = next(
        (
            scope for scope in scopes
            if scope.sync_scope == sync_scope
            and (operation_key is None or scope.operation_key == operation_key)
        ),
        None,
    )
    if current is None:
        raise LookupError("범위 없음")
    item = dataset_item(
        provider_dataset_id=data.provider_dataset_id,
        provider=data.provider,
        dataset=data.dataset_key,
        sync_scope=sync_scope,
        operation_key=operation_key,
        catalog_state=data.catalog_state,
        mutable=data.mutable,
        catalog=data.catalog,
        refresh_policy=data.refresh_policy,
        freshness=current.freshness,
        consecutive_failures=current.consecutive_failures,
        last_success_at=current.last_success_at,
        last_failure_at=current.last_failure_at,
        eligible_after=current.eligible_after,
        schedule=data.schedule,
        latest_execution=data.latest_execution,
        active_execution=data.active_execution,
        issues=data.dataset_issues,
        principal=principal,
    )
    return ops.OpsDatasetDetail(
        item=item,
        scopes=[
            ops.OpsDatasetScope(
                key=dataset_key(data.provider_dataset_id, scope.sync_scope, scope.operation_key),
                label=f"{scope.sync_scope} · {scope.operation_key or '전체 operation'}",
                state=freshness_state(
                    str(scope.freshness.state),
                    consecutive_failures=scope.consecutive_failures,
                    last_success_at=_aware(scope.last_success_at),
                    last_failure_at=_aware(scope.last_failure_at),
                ),
                last_success_at=_aware(scope.last_success_at),
                last_failure_at=_aware(scope.last_failure_at),
                consecutive_failures=max(0, scope.consecutive_failures),
                eligible_after=_aware(scope.eligible_after),
                cursor=_redact_json(dict(scope.cursor)) if scope.cursor else None,
            )
            for scope in scopes
        ],
        recent_work_items=[
            work_item_from_dataset_execution(execution) for execution in data.run_history.items
        ],
        recent_events=[run_event(event) for event in data.event_history.items],
        policy_document=policy_document(
            data.refresh_policy,
            editable=data.catalog_state != "orphan" and data.mutable,
            disabled_reason=(
                "ORPHAN_DATASET" if data.catalog_state == "orphan"
                else None if data.mutable else "NOT_MUTABLE"
            ),
            default_source_kind=getattr(data.catalog, "source_kind", None),
        ),
    )


# 매개변수 명세 -------------------------------------------------------------------
PREVIEW_PARAMS: Final[tuple[ops.OpsActionParam, ...]] = (
    ops.OpsActionParam(
        name="max_items", label="최대 항목 수", kind="integer", min=1, max=100, default=20,
        help="fixture 변환 결과에서 돌려줄 최대 항목 수(외부 호출 없음).",
    ),
)

_INTERVAL_HELP = "초 단위. 비우면 정책 값 없음."
POLICY_FIELDS: Final[tuple[ops.OpsActionParam, ...]] = (
    ops.OpsActionParam(
        name="source_kind", label="원천 종류", kind="select", required=True,
        options=[ops.OpsActionParamOption(value=v, label=v)
                 for v in ("openapi", "filedata", "manual", "system")],
        help="정책을 만든 뒤에는 바꿀 수 없다(SOURCE_KIND_IMMUTABLE).",
    ),
    ops.OpsActionParam(
        name="targeted_policy", label="대상 지정 갱신", kind="select", required=True,
        default="follow_system",
        options=[
            ops.OpsActionParamOption(value="follow_system", label="시스템 따름"),
            ops.OpsActionParamOption(value="allow_targeted", label="허용"),
            ops.OpsActionParamOption(value="disabled", label="막음"),
        ],
    ),
    ops.OpsActionParam(name="enabled", label="활성", kind="boolean", default=True),
    ops.OpsActionParam(name="system_interval_seconds", label="시스템 주기(초)", kind="integer",
                       min=1, help=_INTERVAL_HELP),
    ops.OpsActionParam(name="optimal_interval_seconds", label="최적 주기(초)", kind="integer",
                       min=1, help=_INTERVAL_HELP),
    ops.OpsActionParam(name="min_interval_seconds", label="최소 주기(초)", kind="integer",
                       min=1, help="선언한 호출 한도보다 낮출 수 없다."),
    ops.OpsActionParam(name="stale_after_minutes", label="SLA(분)", kind="integer", min=1,
                       help="마지막 성공 뒤 이 시간이 지나면 stale. 비우면 신선도 판정 불가."),
    ops.OpsActionParam(name="max_requests_per_minute", label="분당 최대 호출", kind="integer",
                       min=1),
    ops.OpsActionParam(name="max_requests_per_hour", label="시간당 최대 호출", kind="integer",
                       min=1),
    ops.OpsActionParam(name="max_requests_per_day", label="일당 최대 호출", kind="integer",
                       min=1),
    ops.OpsActionParam(name="max_concurrent", label="동시 실행", kind="integer", min=1,
                       required=True, default=1),
    ops.OpsActionParam(name="burst_size", label="burst", kind="integer", min=1),
)
_POLICY_VALUE_FIELDS: Final[tuple[str, ...]] = tuple(field.name for field in POLICY_FIELDS)


def policy_document(
    refresh_policy: Any | None,
    *,
    editable: bool,
    disabled_reason: str | None,
    default_source_kind: str | None = None,
) -> ops.OpsPolicyDocument:
    """갱신 정책 → 편집 문서(필드 명세 + 값 + revision). 정책이 없으면 revision None(생성)."""
    values: dict[str, Any] = {name: None for name in _POLICY_VALUE_FIELDS}
    if refresh_policy is not None:
        for name in _POLICY_VALUE_FIELDS:
            values[name] = getattr(refresh_policy, name)
    else:
        values.update(
            source_kind=default_source_kind if default_source_kind in (
                "openapi", "filedata", "manual", "system"
            ) else None,
            targeted_policy="follow_system",
            enabled=True,
            max_concurrent=1,
        )
    return ops.OpsPolicyDocument(
        revision=str(refresh_policy.revision) if refresh_policy is not None else None,
        fields=list(POLICY_FIELDS),
        values=values,
        editable=editable,
        disabled_reason=disabled_reason,
        updated_at=_aware(refresh_policy.updated_at) if refresh_policy is not None else None,
    )


_SCOPE_TYPES: Final[tuple[tuple[str, str], ...]] = (
    ("provider_dataset", "데이터셋 범위"),
    ("feature_ids", "feature id 목록"),
    ("center_radius", "중심·반경"),
    ("sigungu_by_radius", "반경 안 시군구"),
    ("bbox", "경계 상자"),
    ("cache_target_keys", "캐시 대상 키 목록"),
)


def _when(**kwargs: Iterable[str]) -> dict[str, list[str]]:
    return {key: list(values) for key, values in kwargs.items()}


def request_create_params(
    memberships: Sequence[tuple[int, str, str, str]],
) -> list[ops.OpsActionParam]:
    """``request.create`` 매개변수 명세(scope 6종 + 실행 방식·우선순위).

    ``memberships``는 갱신 가능한
    ``(provider_dataset_id, 표시 이름, sync_scope, operation_key)``이고 dataset → sync_scope →
    operation 연쇄 선택지(``options[].when``)가 된다."""
    from kortravelmap.api.feature_update_schema import (
        MAX_RADIUS_KM,
        MAX_SCOPE_FEATURE_IDS,
        MAX_SCOPE_TARGET_KEYS,
    )

    datasets: dict[int, str] = {}
    scopes: dict[tuple[int, str], None] = {}
    operations: dict[tuple[int, str, str], None] = {}
    for provider_dataset_id, label, sync_scope, operation_key in memberships:
        datasets.setdefault(provider_dataset_id, label)
        scopes[(provider_dataset_id, sync_scope)] = None
        operations[(provider_dataset_id, sync_scope, operation_key)] = None
    radius = ("center_radius", "sigungu_by_radius")
    lon = {"min": -180.0, "max": 180.0}
    lat = {"min": -90.0, "max": 90.0}
    return [
        ops.OpsActionParam(
            name="scope_type", label="범위 유형", kind="select", required=True,
            default="provider_dataset",
            options=[ops.OpsActionParamOption(value=v, label=label) for v, label in _SCOPE_TYPES],
        ),
        ops.OpsActionParam(
            name="provider_dataset_id", label="데이터셋", kind="select", required=True,
            when=_when(scope_type=["provider_dataset"]),
            options=[
                ops.OpsActionParamOption(value=str(pid), label=f"{label} ({pid})")
                for pid, label in sorted(datasets.items())
            ],
        ),
        ops.OpsActionParam(
            name="sync_scope", label="갱신 범위", kind="select", required=True,
            when=_when(scope_type=["provider_dataset"]),
            options=[
                ops.OpsActionParamOption(
                    value=scope, label=scope, when=_when(provider_dataset_id=[str(pid)])
                )
                for pid, scope in scopes
            ],
        ),
        ops.OpsActionParam(
            name="operation_key", label="operation", kind="select", required=True,
            when=_when(scope_type=["provider_dataset"]),
            options=[
                ops.OpsActionParamOption(
                    value=operation, label=operation,
                    when=_when(provider_dataset_id=[str(pid)], sync_scope=[scope]),
                )
                for pid, scope, operation in operations
            ],
        ),
        ops.OpsActionParam(
            name="feature_ids", label="feature id(줄바꿈·쉼표)", kind="list", required=True,
            max_items=MAX_SCOPE_FEATURE_IDS, max_length=256,
            when=_when(scope_type=["feature_ids"]),
        ),
        ops.OpsActionParam(name="center_lon", label="중심 경도", kind="number", required=True,
                           when=_when(scope_type=radius), **lon),
        ops.OpsActionParam(name="center_lat", label="중심 위도", kind="number", required=True,
                           when=_when(scope_type=radius), **lat),
        ops.OpsActionParam(name="radius_km", label="반경(km)", kind="number", required=True,
                           min=0.001, max=MAX_RADIUS_KM, when=_when(scope_type=radius)),
        ops.OpsActionParam(name="min_lon", label="min_lon", kind="number", required=True,
                           when=_when(scope_type=["bbox"]), **lon),
        ops.OpsActionParam(name="min_lat", label="min_lat", kind="number", required=True,
                           when=_when(scope_type=["bbox"]), **lat),
        ops.OpsActionParam(name="max_lon", label="max_lon", kind="number", required=True,
                           when=_when(scope_type=["bbox"]), **lon),
        ops.OpsActionParam(name="max_lat", label="max_lat", kind="number", required=True,
                           when=_when(scope_type=["bbox"]), **lat),
        ops.OpsActionParam(
            name="external_system", label="external_system", kind="text", required=True,
            max_length=112, when=_when(scope_type=["cache_target_keys"]),
        ),
        ops.OpsActionParam(
            name="target_keys", label="target key(줄바꿈·쉼표)", kind="list", required=True,
            max_items=MAX_SCOPE_TARGET_KEYS, max_length=512,
            when=_when(scope_type=["cache_target_keys"]),
        ),
        ops.OpsActionParam(
            name="cache_radius_km", label="반경(km, 선택)", kind="number", min=0.001,
            max=MAX_RADIUS_KM, when=_when(scope_type=["cache_target_keys"]),
        ),
        ops.OpsActionParam(
            name="run_mode", label="실행 방식", kind="select", required=True, default="queued",
            options=[
                ops.OpsActionParamOption(value="queued", label="대기열"),
                ops.OpsActionParamOption(value="now", label="즉시"),
            ],
        ),
        ops.OpsActionParam(name="priority", label="우선순위", kind="integer", required=True,
                           min=0, max=1000, default=50),
    ]


def request_create_scope(params: dict[str, Any]) -> dict[str, Any]:
    """명세를 지난 ``request.create`` params → ``FeatureUpdateRequestCreateRequest.scope`` 본문."""
    kind = params["scope_type"]
    if kind == "provider_dataset":
        return {
            "type": kind,
            "provider_dataset_id": int(params["provider_dataset_id"]),
            "sync_scope": params["sync_scope"],
            "operation_key": params["operation_key"],
        }
    if kind == "feature_ids":
        return {"type": kind, "feature_ids": [item.strip() for item in params["feature_ids"]]}
    if kind in ("center_radius", "sigungu_by_radius"):
        return {
            "type": kind,
            "center": {"lon": params["center_lon"], "lat": params["center_lat"]},
            "radius_km": params["radius_km"],
        }
    if kind == "bbox":
        return {
            "type": kind,
            **{name: params[name] for name in ("min_lon", "min_lat", "max_lon", "max_lat")},
        }
    scope: dict[str, Any] = {
        "type": "cache_target_keys",
        "external_system": params["external_system"],
        "target_keys": list(params["target_keys"]),
    }
    if params.get("cache_radius_km") is not None:
        scope["radius_km"] = params["cache_radius_km"]
    return scope
