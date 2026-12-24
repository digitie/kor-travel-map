"""Map 도메인 운영 동작 처리기 — 갱신 요청·실행 취소·즉시 실행·데이터셋 갱신·정책·미리보기.

parity §3.1의 공용 동작 이름(``request.create``·``request.cancel``·``request.dispatch``·
``dataset.refresh``·``dataset.policy_update``)과 Map 확장 동작 ``x.map.dataset_preview``를 종전 Map
서비스로 실행한다. 쓰기 경로는 :class:`~kortravelmap.api.ops_actions.OpsActionService` 하나(멱등 키·
tier·감사·``unknown`` 복구)이고, 이 모듈은 처리기 몸체와 **저장 전** 매개변수 재검사
(:func:`param_error`)만 갖는다. 서비스 판정이 정본이다 — 화면의 비활성 이유는 편의다.

- ``request.create``(tier 1, 대상 ``work_item``/``update_request``): scope 6종 명세
  (:func:`kortravelmap.api.ops_parity.request_create_params`). dry-run은 비영속 계획(옛
  ``POST /requests/preview``). MOIS 데이터셋 범위면 선행 source sync를 서버가 다시 확인한다
  (``SOURCE_NOT_READY``). 같은 scope 활성 요청을 다시 쓰면 ``unchanged`` + ``effect.work_item``.
  Dagster 제출 키는 ``Idempotency-Key`` = ``action_id``(같은 키 재전송은 같은 요청을 돌려준다).
- ``request.cancel``(tier 2, 대상 작업 행): 계층형 취소(옛 ``POST /executions/{kind}/{id}/cancel``).
- ``request.dispatch``(tier 1, 대상 ``update_request``): 대기 요청 즉시 실행(옛 ``run-now``).
- ``dataset.refresh``(tier 1, dry-run 지원): 그 행의 provider_dataset 범위로 ``run_mode=now`` 요청을
  만든다(옛 데이터셋 화면 "지금 갱신"). dry-run은 계획만.
- ``dataset.policy_update``(tier 2): params ``expected_revision``·``values``(정책 문서 전체).
  revision 충돌 ``REVISION_CONFLICT``·소진 ``REVISION_EXHAUSTED``는 ``blocked``.
- ``x.map.dataset_preview``(tier 0, dry-run만): fixture ETL 변환 미리보기(외부 호출 없음).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from kortravelcommon.ops.action_params import validate_action_params
from kortravelcommon.ops.models import OpsActionRequest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api import ops_parity
from kortravelmap.api.ops_actions import (
    ActionContext,
    ActionSpec,
    HandlerResult,
    OpsActionService,
)

if TYPE_CHECKING:
    from kortravelmap.api.pipeline_cancellation_schema import PipelineCancellationDetailRecord
    from kortravelmap.api.provider_catalog import ProviderDatasetCatalogEntry

__all__ = [
    "dataset_policy_update",
    "dataset_preview",
    "dataset_refresh",
    "param_error",
    "request_cancel",
    "request_create",
    "request_dispatch",
]

logger = logging.getLogger("kortravelmap.api.ops_work_actions")

_STATUS_URL_PREFIX: Final[str] = "/v1/ops/pipeline/executions/update_request"
_DATASET_REFRESH_PRIORITY: Final[int] = 75


def _accepted(spec: ActionSpec, effect: dict[str, Any] | None = None) -> HandlerResult:
    return HandlerResult("accepted", 202 if spec.asynchronous else 200, effect)


def _blocked(code: str, effect: dict[str, Any] | None = None) -> HandlerResult:
    return HandlerResult("blocked", 409, effect, code)


def _rejected(code: str, status: int = 422) -> HandlerResult:
    return HandlerResult("rejected", status, None, code)


def _code(exc: Exception, fallback: str) -> str:
    raw = getattr(exc, "code", None)
    if isinstance(raw, str) and raw:
        code = "".join(ch if ch.isalnum() else "_" for ch in raw.upper()).strip("_")[:64]
        if code and code[0].isalpha():
            return code
    return fallback


@asynccontextmanager
async def _session(ctx: ActionContext | None, engine: Any) -> AsyncIterator[AsyncSession]:
    """요청 세션이 있으면 그것을, 없으면(recover) engine에서 새로 연다."""
    if ctx is not None and ctx.session is not None:
        yield ctx.session
        return
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session


# 명세 ----------------------------------------------------------------------
def _refreshable_memberships(
    entries: list[ProviderDatasetCatalogEntry],
) -> list[tuple[int, str, str, str]]:
    rows: list[tuple[int, str, str, str]] = []
    for entry in entries:
        if not entry.is_active or not entry.is_refreshable:
            continue
        allowed_scopes = set(entry.refresh_scopes)
        for operation in entry.enabled_refresh_operations:
            for scope in operation.sync_scopes:
                if scope in allowed_scopes:
                    rows.append((
                        entry.provider_dataset_id,
                        f"{entry.provider}/{entry.dataset_key}",
                        scope,
                        operation.operation_key,
                    ))
    return sorted(set(rows))


async def request_create_spec(session: AsyncSession) -> list[Any]:
    """현재 카탈로그로 만든 ``request.create`` 매개변수 명세."""
    from kortravelmap.api.provider_catalog import list_provider_dataset_catalog

    entries = list(await list_provider_dataset_catalog(session, active_only=True))
    return ops_parity.request_create_params(_refreshable_memberships(entries))


async def load_request_create_spec(engine: Any) -> list[Any]:
    """새 세션으로 :func:`request_create_spec`(저장 전 재검사·명세 응답이 쓴다)."""
    async with AsyncSession(engine, expire_on_commit=False) as session:
        return await request_create_spec(session)


def _create_body(params: dict[str, Any], reason: str | None) -> dict[str, Any]:
    return {
        "scope": ops_parity.request_create_scope(params),
        "run_mode": params["run_mode"],
        "priority": params["priority"],
        **({"reason": reason} if reason else {}),
    }


async def param_error(service: OpsActionService, req: OpsActionRequest) -> str | None:
    """DB 상태에 달린 매개변수·대상 검사(저장 전). 거절 코드 또는 None."""
    from kortravelmap.api.feature_update_schema import FeatureUpdateRequestCreateRequest

    action = req.action
    if action == "request.create":
        if (req.target.kind, req.target.id) != ("work_item", "update_request"):
            return "TARGET_INVALID"
        spec = await load_request_create_spec(service.engine)
        error = validate_action_params(spec, req.params)
        if error:
            return error
        try:
            FeatureUpdateRequestCreateRequest.model_validate(_create_body(req.params, req.reason))
        except (ValidationError, KeyError, TypeError, ValueError):
            return "BAD_PARAMS"
        return None
    if action in ("request.cancel", "request.dispatch"):
        try:
            ops_parity.parse_work_item_target(req.target.kind, req.target.id)
        except ValueError:
            return "TARGET_INVALID"
        return "BAD_PARAMS" if req.params else None
    try:
        ops_parity.parse_dataset_key(req.target.id)
    except ValueError:
        return "TARGET_INVALID"
    if action == "dataset.refresh":
        return "BAD_PARAMS" if req.params else None
    if action == "x.map.dataset_preview":
        return validate_action_params(ops_parity.PREVIEW_PARAMS, req.params)
    if action == "dataset.policy_update":
        if set(req.params) != {"expected_revision", "values"}:
            return "BAD_PARAMS"
        revision, values = req.params["expected_revision"], req.params["values"]
        if revision is not None and (
            not isinstance(revision, str) or not revision.isascii() or not revision.isdigit()
            or revision.startswith("0")
        ):
            return "BAD_PARAMS"
        if not isinstance(values, dict):
            return "BAD_PARAMS"
        # 문서는 보이는 필드 전체다 — 비운 선택 필드는 null로 온다(명세 검사는 빈 값으로 본다).
        return validate_action_params(
            ops_parity.POLICY_FIELDS, {k: v for k, v in values.items() if v is not None}
        )
    return None


# 갱신 요청 -------------------------------------------------------------------
_MOIS_HINT: Final[str] = "mois"


async def _mois_gate(
    ctx: ActionContext, session: AsyncSession, scope: dict[str, Any]
) -> str | None:
    """MOIS 데이터셋 범위면 선행 source sync를 다시 확인한다(화면 경고는 편의)."""
    if scope.get("type") != "provider_dataset":
        return None
    from kortravelmap.api.mois_source_precheck import (
        MoisSourceSyncPrecheckError,
        fetch_mois_source_sync_precheck,
    )
    from kortravelmap.api.provider_catalog import list_provider_dataset_catalog

    entry = next(
        (
            item for item in await list_provider_dataset_catalog(session)
            if item.provider_dataset_id == scope["provider_dataset_id"]
        ),
        None,
    )
    if entry is None or _MOIS_HINT not in entry.provider.lower():
        return None
    try:
        precheck = await fetch_mois_source_sync_precheck(
            settings=ctx.settings, client=ctx.http_client
        )
    except MoisSourceSyncPrecheckError:
        return "SOURCE_PRECHECK_UNAVAILABLE"
    return None if precheck.ready else "SOURCE_NOT_READY"


def _request_effect(record: Any, *, reused: bool) -> dict[str, Any]:
    request_id = str(record.request_id)
    return {
        "work_item_id": f"update_request:{request_id}",
        "work_item": {"kind": "update_request", "item_id": request_id},
        "request_id": request_id,
        "job_id": str(record.job_id),
        "status": record.status,
        "reused_active_request": reused,
    }


async def _create(
    ctx: ActionContext, spec: ActionSpec, body: dict[str, Any], *, dry_run: bool
) -> HandlerResult:
    from kortravelmap.settings import KorTravelMapSettings

    from kortravelmap.api import feature_update_service
    from kortravelmap.api.feature_update_schema import (
        FeatureUpdateRequestCreateRequest,
        FeatureUpdateRequestPreviewRequest,
    )

    async with _session(ctx, ctx.engine) as session:
        gate = await _mois_gate(ctx, session, body["scope"])
        if gate is not None:
            return _blocked(gate, {"scope": body["scope"]})
        if session.in_transaction():
            await session.rollback()
        try:
            if dry_run:
                preview_body = {key: value for key, value in body.items() if key != "reason"}
                preview = await feature_update_service.preview_feature_update_request(
                    FeatureUpdateRequestPreviewRequest.model_validate(preview_body),
                    session,
                    settings=KorTravelMapSettings(),
                )
                plan = preview.data.model_dump(mode="json")
                return HandlerResult("accepted", 200, {"dry_run": True, "plan": plan})

            async def _guard(memberships: frozenset[tuple[int, str]]) -> None:
                del memberships

            created = await feature_update_service.create_feature_update_request(
                FeatureUpdateRequestCreateRequest.model_validate(body),
                session,
                idempotency_key=UUID(ctx.action_id),
                operator=ctx.access.actor,
                status_url_prefix=_STATUS_URL_PREFIX,
                settings=KorTravelMapSettings(),
                resolved_plan_guard=_guard,
            )
        except feature_update_service.FeatureUpdateActiveScopeConflict as exc:
            existing = getattr(exc, "request_id", None)
            return _blocked(_code(exc, "ACTIVE_SCOPE_CONFLICT"), {
                "work_item_id": f"update_request:{existing}" if existing else None,
                "work_item": (
                    {"kind": "update_request", "item_id": str(existing)} if existing else None
                ),
            })
        except feature_update_service.FeatureUpdateValidationError:
            return _rejected("BAD_PARAMS")
        except feature_update_service.FeatureUpdateServiceError as exc:
            return _blocked(_code(exc, "REQUEST_CREATE_FAILED"))
    reused = created.idempotent_replay or created.reused_active_request
    effect = _request_effect(created.data, reused=created.reused_active_request)
    return HandlerResult("unchanged", 200, effect) if reused else _accepted(spec, effect)


async def request_create(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    return await _create(ctx, spec, _create_body(req.params, req.reason), dry_run=req.dry_run)


def _cancellation_effect(record: PipelineCancellationDetailRecord) -> dict[str, Any]:
    """동작 기록에 남길 취소 결과. 먼저 취소한 다른 계정의 이름은 넣지 않는다."""
    return record.model_dump(mode="json", exclude={"requested_by"})


async def request_cancel(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    from kortravelmap.api import pipeline_cancellation_service

    kind, execution_id = ops_parity.parse_work_item_target(req.target.kind, req.target.id)
    try:
        record = await pipeline_cancellation_service.cancel_pipeline_execution(
            engine=ctx.engine,
            settings=ctx.settings,
            http_client=ctx.http_client,
            kind=kind,
            execution_id=execution_id,
            requested_by=ctx.access.actor,
            reason=req.reason,
        )
    except pipeline_cancellation_service.PipelineExecutionNotFound:
        return _rejected("WORK_ITEM_NOT_FOUND", 404)
    except pipeline_cancellation_service.PipelineCancellationServiceError as exc:
        detail = getattr(exc, "detail", None)
        effect = {"cancellation": _cancellation_effect(detail)} if detail is not None else None
        return _blocked(_code(exc, "CANCEL_FAILED"), effect)
    effect = {
        "work_item": {"kind": kind, "item_id": execution_id},
        "cancellation": _cancellation_effect(record),
    }
    if record.members and all(m.result == "already_terminal" for m in record.members):
        return _blocked("NOT_RUNNING", effect)  # 취소보다 먼저 끝나 취소한 것이 없다
    if record.status in ("completed", "in_progress"):
        return _accepted(spec, effect)
    return _blocked("CANCEL_RETRYABLE" if record.status == "retryable" else "CANCEL_FAILED", effect)


async def request_dispatch(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    from kortravelmap.api import feature_update_service

    _, request_id = ops_parity.parse_work_item_target(req.target.kind, req.target.id)
    async with _session(ctx, ctx.engine) as session:
        if session.in_transaction():
            await session.rollback()
        try:
            async with session.begin():
                row = await feature_update_service.run_feature_update_request_now(
                    session, request_id=request_id
                )
        except feature_update_service.FeatureUpdateRequestNotFound:
            return _rejected("WORK_ITEM_NOT_FOUND", 404)
        except feature_update_service.FeatureUpdateServiceError as exc:
            return _blocked(_code(exc, "REQUEST_NOT_DISPATCHABLE"))
    effect = {
        "work_item": {"kind": "update_request", "item_id": request_id},
        "status": row.status,
        "dispatch_requested_at": (
            row.dispatch_requested_at.isoformat() if row.dispatch_requested_at else None
        ),
    }
    return _accepted(spec, effect)


# 데이터셋 ---------------------------------------------------------------------
async def dataset_refresh(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    """그 행 범위의 ``run_mode=now`` 갱신 요청. 비활성 이유를 서버가 다시 판정한다."""
    from kortravelmap.api.ops_dataset_service import DatasetNotFoundError, load_dataset_detail

    provider_dataset_id, sync_scope, operation_key = ops_parity.parse_dataset_key(req.target.id)
    async with _session(ctx, ctx.engine) as session:
        try:
            detail = await load_dataset_detail(
                session,
                settings=ctx.settings,
                dagster_client=ctx.http_client,
                provider_dataset_id=provider_dataset_id,
                sync_scope=sync_scope,
                operation_key=operation_key,
            )
        except (DatasetNotFoundError, ValueError):
            return _rejected("DATASET_NOT_FOUND", 404)
        if session.in_transaction():
            await session.rollback()
    reason = ops_parity.refresh_disabled_reason(
        catalog_state=detail.catalog_state,
        mutable=detail.mutable,
        catalog=detail.catalog,
        refresh_policy=detail.refresh_policy,
        sync_scope=sync_scope,
        operation_key=operation_key,
        active_execution=None if req.dry_run else detail.active_execution,
    )
    if reason is not None:
        effect: dict[str, Any] = {"dataset_key": req.target.id}
        if reason == "ACTIVE_EXECUTION" and detail.active_execution is not None:
            active = detail.active_execution
            effect["work_item"] = {"kind": active.kind, "item_id": str(active.id)}
            effect["work_item_id"] = f"{active.kind}:{active.id}"
        return _blocked(reason, effect)
    assert operation_key is not None
    body = {
        "scope": {
            "type": "provider_dataset",
            "provider_dataset_id": provider_dataset_id,
            "sync_scope": sync_scope,
            "operation_key": operation_key,
        },
        "run_mode": "now",
        "priority": _DATASET_REFRESH_PRIORITY,
        "reason": req.reason or "dataset refresh from ops/datasets",
    }
    return await _create(ctx, spec, body, dry_run=req.dry_run)


async def dataset_policy_update(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    from kortravelmap.api.ops_dataset_service import (
        DatasetMutationDisabledError,
        DatasetNotFoundError,
        InactiveDatasetMutationDisabledError,
        ProviderRefreshPolicyRevisionConflict,
        ProviderRefreshPolicyRevisionExhausted,
        ProviderRefreshPolicySourceKindImmutable,
        upsert_dataset_refresh_policy,
    )
    from kortravelmap.api.provider_refresh_schema import (
        ProviderRefreshPolicyUpsertRequest,
        provider_refresh_policy_record,
    )

    provider_dataset_id, _, _ = ops_parity.parse_dataset_key(req.target.id)
    values = {k: v for k, v in dict(req.params["values"]).items() if v is not None}
    try:
        body = ProviderRefreshPolicyUpsertRequest.model_validate({
            **values,
            "expected_revision": req.params["expected_revision"],
            "config_source": "db",
        })
    except ValidationError:
        return _rejected("BAD_PARAMS")
    async with _session(ctx, ctx.engine) as session:
        if session.in_transaction():
            await session.rollback()
        try:
            policy = await upsert_dataset_refresh_policy(
                session, provider_dataset_id=provider_dataset_id, body=body
            )
        except DatasetNotFoundError:
            return _rejected("DATASET_NOT_FOUND", 404)
        except InactiveDatasetMutationDisabledError:
            return _blocked("INACTIVE_DATASET_MUTATION_DISABLED")
        except DatasetMutationDisabledError:
            return _blocked("ORPHAN_MUTATION_DISABLED")
        except ProviderRefreshPolicyRevisionConflict as exc:
            current = (
                provider_refresh_policy_record(exc.current).revision
                if exc.current is not None else None
            )
            return _blocked("REVISION_CONFLICT", {"current_revision": current})
        except ProviderRefreshPolicyRevisionExhausted:
            return _blocked("REVISION_EXHAUSTED")
        except ProviderRefreshPolicySourceKindImmutable:
            return _blocked("SOURCE_KIND_IMMUTABLE")
        except ValueError:
            return _rejected("BAD_PARAMS")
    record = provider_refresh_policy_record(policy)
    return _accepted(spec, {
        "dataset_key": req.target.id,
        "revision": record.revision,
        "provider_dataset_id": provider_dataset_id,
    })


async def dataset_preview(
    ctx: ActionContext, spec: ActionSpec, req: OpsActionRequest
) -> HandlerResult:
    """fixture ETL 변환 미리보기(옛 ``POST /ops/datasets/{id}/preview``와 같은 판정)."""
    from kortravelmap.core.sync_scope import DATASET_WIDE_SYNC_SCOPE

    from kortravelmap.api.ops_dataset_preview import (
        PREVIEW_TIMEOUT_SECONDS,
        run_dataset_fixture_preview,
    )
    from kortravelmap.api.provider_catalog import list_provider_dataset_catalog

    provider_dataset_id, sync_scope, operation_key = ops_parity.parse_dataset_key(req.target.id)
    max_items = int(req.params.get("max_items", 20))
    async with _session(ctx, ctx.engine) as session:
        entry = next(
            (
                item for item in await list_provider_dataset_catalog(session)
                if item.provider_dataset_id == provider_dataset_id
            ),
            None,
        )
        if session.in_transaction():
            await session.rollback()
    if entry is None:
        return _rejected("DATASET_NOT_FOUND", 404)
    if sync_scope not in (entry.refresh_scopes or (DATASET_WIDE_SYNC_SCOPE,)):
        return _rejected("DATASET_NOT_FOUND", 404)
    if operation_key is not None and not any(
        operation.operation_key == operation_key and sync_scope in operation.sync_scopes
        for operation in entry.enabled_refresh_operations
    ):
        return _rejected("DATASET_NOT_FOUND", 404)
    if not entry.has_fixture_preview:
        return _blocked("PREVIEW_NOT_SUPPORTED")
    try:
        result = await run_dataset_fixture_preview(
            entry.provider, entry.dataset_key, max_items=max_items
        )
    except KeyError:
        return _blocked("PREVIEW_REGISTRY_MISMATCH")
    except TimeoutError:
        return _blocked("PREVIEW_TIMEOUT")
    except (TypeError, ValueError):
        return _rejected("BAD_PARAMS")
    return HandlerResult("accepted", 200, {
        "dry_run": True,
        "preview": {
            "provider": result.provider,
            "dataset_key": result.dataset,
            "source": "fixture",
            "variant": result.variant,
            "description": result.description,
            "items": list(result.items),
            "total_items": result.total_items,
            "returned_items": len(result.items),
            "truncated": result.truncated,
            "budget": {
                "max_items": result.max_items,
                "timeout_seconds": PREVIEW_TIMEOUT_SECONDS,
                "external_call_budget": 0,
            },
        },
    })
