"""공용 운영 읽기 router 조립(parity §3.5) — Map reader를 common ``build_ops_read_router``에 꽂는다.

경로(``{ops}`` = ``/v1/ops``)·envelope·``Cache-Control: no-store``·problem+json(``NOT_FOUND``·
``CURSOR_TAMPERED``·``INVALID_QUERY``·``SOURCE_UNAVAILABLE``)은 common이 맞추고 조회 몸체는
Map이 쥔다.

- ``GET {ops}/dagster/runs/{run_id}``·``GET {ops}/dagster/schedules`` — Dagster GraphQL
  (:mod:`kortravelmap.api.routers.ops_dagster_reads`). 옛 ``/dagster/run-details/{id}``는 지웠다.
- ``GET {ops}/work-items``·``/work-items/{kind}/{item_id}``·``.../events`` — 파이프라인 root·import
  job·갱신 요청(:mod:`kortravelmap.api.ops_parity`). 옛 ``/ops/pipeline/executions*``는 PinVi가
  아직 읽으므로 남긴다.
- **데이터셋 신선도는 ``{ops}/freshness/datasets``**(``…/{dataset_key}``). 공용 정본 경로
  ``{ops}/datasets``에는 PinVi가 읽는 옛 Map 그리드(``OpsDatasetsGridResponse``)가 있어 같은 경로에
  두 계약을 둘 수 없다 — PinVi가 공용 계약으로 옮기면 그 경로로 합친다(이관 공백).

``GET {ops}/pipeline/request-actions``는 공용 계약 밖의 Map 보조 경로다 — 작업 목록에 행이 없는
생성 동작(``request.create``)의 ``OpsAllowedAction``(대상 재정의·매개변수 명세)을 내려 준다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from kortravelcommon.ops import models as ops
from kortravelcommon.ops.read_router import (
    OpsReadError,
    OpsReaders,
    OpsReadQuery,
    OpsReadResult,
    build_ops_read_router,
)
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api import ops_parity
from kortravelmap.api.auth import OpsOperatorContext, require_ops_scope
from kortravelmap.api.db import get_read_snapshot_session
from kortravelmap.api.response import request_id
from kortravelmap.api.routers import ops_dagster_reads
from kortravelmap.api.routers.ops_actions import get_ops_action_service
from kortravelmap.api.routers.ops_dagster_reads import MapReadPrincipal

__all__ = [
    "FRESHNESS_PREFIX",
    "MapDbReadPrincipal",
    "build_map_read_routers",
    "db_read_principal",
]

FRESHNESS_PREFIX: Final[str] = "/freshness"
_LIST_FILTERS: Final[frozenset[str]] = frozenset(
    {
        "kind", "status", "provider_dataset_id", "sync_scope", "operation_key",
        "load_batch_id", "parent_job_id", "created_from", "created_to", "dataset_key",
    }
)
_MIN_LEVELS: Final[dict[str, str]] = {
    "DEBUG": "debug", "INFO": "info", "WARNING": "warning", "ERROR": "error",
    "CRITICAL": "critical",
}


@dataclass(frozen=True)
class MapDbReadPrincipal(MapReadPrincipal):
    """Map DB를 읽는 reader의 주체 — 요청당 read-only REPEATABLE READ 세션을 함께 쥔다."""

    session: AsyncSession


async def db_read_principal(
    request: Request,
    context: Annotated[OpsOperatorContext, Depends(require_ops_scope("ops:read"))],
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
) -> MapDbReadPrincipal:
    return MapDbReadPrincipal(request, context, session)


def _single(query: OpsReadQuery, allowed: frozenset[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, items in query.query.items():
        if key not in allowed or len(items) != 1 or not items[0]:
            raise OpsReadError(422, "INVALID_QUERY")
        values[key] = items[0]
    return values


def _http_error(exc: HTTPException) -> OpsReadError:
    detail = str(exc.detail).lower()
    if exc.status_code == 404:
        return OpsReadError(404, "NOT_FOUND")
    if exc.status_code == 422 and "cursor" in detail:
        return OpsReadError(422, "CURSOR_TAMPERED")
    if exc.status_code == 409:
        return OpsReadError(409, "PROJECTION_UNAVAILABLE")
    return OpsReadError(422, "INVALID_QUERY")


def _now() -> datetime:
    return datetime.now(UTC)


# 작업 단위 -----------------------------------------------------------------------
async def read_work_items(query: OpsReadQuery) -> OpsReadResult:
    from kortravelmap.api.routers import ops_pipeline

    principal: MapDbReadPrincipal = query.principal
    filters = _single(query, _LIST_FILTERS)
    try:
        provider_dataset_id = (
            int(filters["provider_dataset_id"]) if "provider_dataset_id" in filters else None
        )
        sync_scope = filters.get("sync_scope")
        operation_key = filters.get("operation_key")
        if "dataset_key" in filters:
            if provider_dataset_id is not None or sync_scope or operation_key:
                raise ValueError("dataset_key와 차원 필터는 함께 쓰지 않는다.")
            provider_dataset_id, sync_scope, operation_key = ops_parity.parse_dataset_key(
                filters["dataset_key"]
            )
        kind = filters.get("kind")
        if kind is not None and kind not in ops_parity.WORK_ITEM_KINDS:
            raise ValueError("kind")
        status = filters.get("status")
        if status is not None and status not in ("queued", "running", "done", "failed",
                                                 "cancelled"):
            raise ValueError("status")
        load_batch_id = UUID(filters["load_batch_id"]) if "load_batch_id" in filters else None
        parent_job_id = UUID(filters["parent_job_id"]) if "parent_job_id" in filters else None
        created_from = (
            datetime.fromisoformat(filters["created_from"]) if "created_from" in filters else None
        )
        created_to = (
            datetime.fromisoformat(filters["created_to"]) if "created_to" in filters else None
        )
    except ValueError as exc:
        raise OpsReadError(422, "INVALID_QUERY") from exc
    try:
        page = await ops_pipeline.list_executions(
            session=principal.session,
            context=principal.context,
            kind=kind,  # type: ignore[arg-type]
            status_filter=status,  # type: ignore[arg-type]
            provider_dataset_id=provider_dataset_id,
            sync_scope=sync_scope,
            operation_key=operation_key,
            load_batch_id=load_batch_id,
            parent_job_id=parent_job_id,
            created_from=created_from,
            created_to=created_to,
            page_size=query.page_size or 50,
            cursor=query.cursor,
        )
    except HTTPException as exc:
        raise _http_error(exc) from exc
    action = principal.action
    return OpsReadResult(
        data=ops.OpsWorkItemList(
            items=[ops_parity.work_item_from_root(row, action) for row in page.data.items]
        ),
        next_cursor=page.meta.page.next_cursor if page.meta.page else None,
    )


def _work_item_path(query: OpsReadQuery) -> tuple[str, str]:
    try:
        return ops_parity.parse_work_item_target(query.path["kind"], query.path["item_id"])
    except ValueError as exc:
        raise OpsReadError(404, "NOT_FOUND") from exc


async def _detail(
    query: OpsReadQuery, *, level: str | None, page_size: int, cursor: str | None
) -> Any:
    from kortravelmap.api.routers import ops_pipeline

    principal: MapDbReadPrincipal = query.principal
    kind, item_id = _work_item_path(query)
    try:
        return await ops_pipeline._load_execution_detail(
            principal.session,
            kind=kind,  # type: ignore[arg-type]
            execution_id=item_id,
            level=level,  # type: ignore[arg-type]
            page_size=page_size,
            cursor=cursor,
        )
    except HTTPException as exc:
        raise _http_error(exc) from exc


async def read_work_item(query: OpsReadQuery) -> OpsReadResult:
    _single(query, frozenset())
    principal: MapDbReadPrincipal = query.principal
    data = await _detail(query, level=None, page_size=50, cursor=None)
    return OpsReadResult(data=ops_parity.work_item_detail(data, principal.action))


async def read_work_item_events(query: OpsReadQuery) -> OpsReadResult:
    filters = _single(query, frozenset({"min_level"}))
    level = None
    if "min_level" in filters:
        # Map 이벤트 원장은 수준 **일치** 필터만 있다 — 공용 min_level을 그 수준 일치로 옮긴다
        # (이관 공백: "그 수준 이상"이 아니다).
        if filters["min_level"] not in _MIN_LEVELS:
            raise OpsReadError(422, "INVALID_QUERY")
        level = _MIN_LEVELS[filters["min_level"]]
    data = await _detail(query, level=level, page_size=query.page_size or 50, cursor=query.cursor)
    return OpsReadResult(
        data=ops.OpsWorkItemEvents(items=[ops_parity.run_event(event) for event in data.events]),
        next_cursor=data.events_next_cursor,
    )


# 데이터셋 -----------------------------------------------------------------------
async def read_datasets(query: OpsReadQuery) -> OpsReadResult:
    from kortravelmap.api.dagster_http import dagster_http_dependencies
    from kortravelmap.api.ops_dataset_service import load_datasets_grid

    _single(query, frozenset())
    principal: MapDbReadPrincipal = query.principal
    settings, client = dagster_http_dependencies(principal.request)
    grid = await load_datasets_grid(principal.session, settings=settings, dagster_client=client)
    action = principal.action
    now = _now()
    return OpsReadResult(
        data=ops.OpsDatasetList(
            items=[ops_parity.dataset_item_from_row(row, action) for row in grid.items]
        ),
        sources=[
            ops.OpsSourceStatus(name="map_db", status="ok", checked_at=now),
            ops.OpsSourceStatus(
                name="dagster",
                status="ok" if grid.schedule_source_status == "ok" else "unavailable",
                checked_at=now,
                reason=(
                    None if grid.schedule_source_status == "ok"
                    else "SCHEDULE_SOURCE_UNAVAILABLE"
                ),
            ),
        ],
    )


async def read_dataset(query: OpsReadQuery) -> OpsReadResult:
    from kortravelmap.api.dagster_http import dagster_http_dependencies
    from kortravelmap.api.ops_dataset_service import DatasetNotFoundError, load_dataset_detail

    _single(query, frozenset())
    principal: MapDbReadPrincipal = query.principal
    try:
        provider_dataset_id, sync_scope, operation_key = ops_parity.parse_dataset_key(
            query.path["dataset_key"]
        )
    except ValueError as exc:
        raise OpsReadError(404, "NOT_FOUND") from exc
    settings, client = dagster_http_dependencies(principal.request)
    try:
        data = await load_dataset_detail(
            principal.session,
            settings=settings,
            dagster_client=client,
            provider_dataset_id=provider_dataset_id,
            sync_scope=sync_scope,
            operation_key=operation_key,
        )
        detail = ops_parity.dataset_detail(
            data, sync_scope=sync_scope, operation_key=operation_key, principal=principal.action
        )
    except (DatasetNotFoundError, LookupError, ValueError) as exc:
        raise OpsReadError(404, "NOT_FOUND") from exc
    now = _now()
    return OpsReadResult(
        data=detail,
        sources=[
            ops.OpsSourceStatus(name="map_db", status="ok", checked_at=now),
            ops.OpsSourceStatus(
                name="dagster",
                status="ok" if data.schedule_source_status == "ok" else "unavailable",
                checked_at=now,
                reason=(
                    None if data.schedule_source_status == "ok"
                    else "SCHEDULE_SOURCE_UNAVAILABLE"
                ),
            ),
        ],
    )


# 조립 ---------------------------------------------------------------------------
class RequestActionList(BaseModel):
    """``GET {ops}/pipeline/request-actions``의 ``data`` — 생성 동작 항목."""

    model_config = ConfigDict(extra="forbid")

    items: list[ops.OpsAllowedAction]


def _request_actions_router() -> APIRouter:
    router = APIRouter(tags=["ops-pipeline"])

    @router.get(
        "/pipeline/request-actions",
        response_model=ops.OpsEnvelope[RequestActionList],
        summary="갱신 요청 생성 동작(대상 재정의·매개변수 명세)",
    )
    async def get_request_actions(
        principal: Annotated[MapReadPrincipal, Depends(ops_dagster_reads.read_principal)],
    ) -> ops.OpsEnvelope[RequestActionList]:
        from kortravelmap.api import ops_work_actions
        from kortravelmap.api.db import get_engine
        from kortravelmap.api.ops_actions import allowed_action

        started = perf_counter()
        spec = await ops_work_actions.load_request_create_spec(await get_engine())
        items = [
            item.model_copy(update={"target": ops_parity.REQUEST_CREATE_TARGET, "params": spec})
            for item in allowed_action("request.create", principal.action, None)
        ]
        items += [
            item.model_copy(update={
                "target": ops_parity.REQUEST_CREATE_TARGET, "params": spec, "dry_run": True,
            })
            for item in allowed_action("request.create", principal.action, None)
        ]
        return ops.OpsEnvelope(
            data=RequestActionList(items=items),
            meta=ops.OpsMeta(
                request_id=request_id(principal.request),
                duration_ms=int((perf_counter() - started) * 1000),
                generated_at=_now(),
            ),
        )

    return router


def _collection_reader(name: str) -> Callable[[OpsReadQuery], Awaitable[OpsReadResult]]:
    """수집 화면은 앱마다 하나라 요청이 올 때 찾는다."""

    async def read(query: OpsReadQuery) -> OpsReadResult:
        principal: MapReadPrincipal = query.principal
        service = await get_ops_action_service(principal.request)
        if service.collections is None:
            raise OpsReadError(503, "COLLECTIONS_UNAVAILABLE")
        result: OpsReadResult = await getattr(service.collections.console, name)(query)
        return result

    return read


def build_map_read_routers() -> APIRouter:
    """``/ops`` 접두 아래에 붙이는 공용 읽기 경로 묶음."""
    router = APIRouter(tags=["ops-read"])
    router.include_router(
        build_ops_read_router(
            OpsReaders(
                run=ops_dagster_reads.read_run,
                schedules=ops_dagster_reads.read_schedules,
                collections=_collection_reader("read_list"),
                collection=_collection_reader("read_detail"),
                collection_timeline=_collection_reader("read_timeline"),
                collection_live=_collection_reader("read_live"),
                collection_preview=_collection_reader("read_preview"),
            ),
            authenticate=ops_dagster_reads.read_principal,
            request_id=request_id,
        )
    )
    router.include_router(
        build_ops_read_router(
            OpsReaders(
                work_items=read_work_items,
                work_item=read_work_item,
                work_item_events=read_work_item_events,
            ),
            authenticate=db_read_principal,
            request_id=request_id,
        )
    )
    router.include_router(
        build_ops_read_router(
            OpsReaders(datasets=read_datasets, dataset=read_dataset),
            authenticate=db_read_principal,
            request_id=request_id,
        ),
        prefix=FRESHNESS_PREFIX,
    )
    router.include_router(_request_actions_router())
    return router
