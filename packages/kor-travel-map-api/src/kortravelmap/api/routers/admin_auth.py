"""``/admin`` 인증 감사 기록, public API key 관리, 현재 관리 세션(``/me``) 라우터.

역할 등급(:mod:`kortravelmap.api.admin_roles`): 키 목록·``/me``는 조회자, 키 발급·폐기와 로그인 기록
열람은 관리자다. 로그인 기록 쓰기는 BFF 인증 경계가 남기므로 조회자 세션도 쓸 수 있다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from kortravelcommon.admin_checks import CheckRegistry, Status
from kortravelcommon.admin_checks import CheckResult as CommonCheckResult
from kortravelcommon.external_keys.api import (
    PublicApiKeyIssue,
    PublicApiKeyIssued,
    PublicApiKeyItem,
    PublicApiKeyUpdate,
    PublicApiKeyUsageItem,
    issued_item,
    key_item,
    usage_items,
)
from kortravelcommon.external_keys.store import (
    KST,
    PublicApiKeyNotEditable,
    issue_public_api_key,
    list_public_api_keys,
    public_api_key_usage,
    revoke_public_api_key,
    update_public_api_key,
)
from kortravelmap.infra.auth_event_repo import (
    AdminAuthEventOutcome,
    AdminAuthEventRow,
    AdminAuthEventType,
    list_admin_auth_events,
    record_admin_auth_event,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.admin_roles import AdminRole, ordered_roles
from kortravelmap.api.auth import AdminProxyContext, require_admin_frontend
from kortravelmap.api.db import get_session
from kortravelmap.api.domain_command_service import (
    commit_domain_command_transaction,
    idempotent_domain_command,
)
from kortravelmap.api.public_keys import PUBLIC_API_KEY_TABLES
from kortravelmap.api.response import Meta, make_meta

__all__ = ["router"]

router = APIRouter(prefix="/admin", tags=["admin-auth"])


class AdminAuthEventCreateRequest(BaseModel):
    """Next.js login/logout API가 남기는 감사 이벤트."""

    model_config = ConfigDict(extra="forbid")

    event_type: AdminAuthEventType
    outcome: AdminAuthEventOutcome
    attempted_username: str | None = Field(default=None, max_length=80)
    # ADR-066 D-2 (T-VN-20): 감사 actor는 인증 principal(context.actor)에서만
    # 파생한다. T-VN-07이 우선순위를 없앴고 이제 body.actor 필드도 제거한다 — 옛
    # caller가 보내면 extra="forbid"로 422다. auth-event는 admin frontend BFF
    # 전용이고 PinVi는 호출하지 않는다.
    reason: str | None = Field(default=None, max_length=120)
    next_path: str | None = Field(default=None, max_length=2048)
    client_ip: str | None = Field(default=None, max_length=128)
    user_agent: str | None = Field(default=None, max_length=512)
    request_id: str | None = Field(default=None, max_length=128)


class AdminAuthEventRecord(BaseModel):
    """``ops.admin_auth_events`` HTTP 표현."""

    model_config = ConfigDict(extra="forbid")

    auth_event_id: str
    event_type: AdminAuthEventType
    outcome: AdminAuthEventOutcome
    attempted_username: str | None = None
    actor: str | None = None
    reason: str | None = None
    next_path: str | None = None
    client_ip: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    created_at: datetime


class AdminAuthEventData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: AdminAuthEventRecord


class AdminAuthEventListData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AdminAuthEventRecord]


class AdminAuthEventResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: AdminAuthEventData
    meta: Meta


class AdminAuthEventListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: AdminAuthEventListData
    meta: Meta


class AdminIdentityData(BaseModel):
    """공용 ``AdminIdentity``가 rail 하단에 보여 줄 현재 actor와 실효 역할(낮은 권한부터)."""

    model_config = ConfigDict(extra="forbid")

    actor: str
    roles: list[AdminRole]


class AdminIdentityResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: AdminIdentityData
    meta: Meta


class PublicApiKeyListData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PublicApiKeyItem]


class PublicApiKeyIssuedResponse(BaseModel):
    """원문은 이 응답에 한 번만 나온다."""

    model_config = ConfigDict(extra="forbid")

    data: PublicApiKeyIssued
    meta: Meta


class PublicApiKeyListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: PublicApiKeyListData
    meta: Meta


class PublicApiKeyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: PublicApiKeyItem
    meta: Meta


class PublicApiKeyUsageData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PublicApiKeyUsageItem]


class PublicApiKeyUsageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: PublicApiKeyUsageData
    meta: Meta


#: 화면이 그리는 날 수(한국 날짜).
_USAGE_DAYS = 30


async def _refresh_public_api_keys(request: Request) -> AsyncIterator[None]:
    """commit이 끝난 뒤, 응답을 보내기 전에 키 목록을 다시 읽는다. 실패한 요청은 지나친다."""

    yield
    keys = getattr(request.app.state, "public_api_keys", None)
    if keys is not None:
        await keys.refresh()


_refresh_after_commit = Depends(_refresh_public_api_keys, scope="function")


def _key_not_found(public_api_key_id: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"active public API key not found: {public_api_key_id}",
    )


def _auth_record(row: AdminAuthEventRow) -> AdminAuthEventRecord:
    return AdminAuthEventRecord(
        auth_event_id=row.auth_event_id,
        event_type=row.event_type,
        outcome=row.outcome,
        attempted_username=row.attempted_username,
        actor=row.actor,
        reason=row.reason,
        next_path=row.next_path,
        client_ip=row.client_ip,
        user_agent=row.user_agent,
        request_id=row.request_id,
        created_at=row.created_at,
    )


@router.post("/auth-events", response_model=AdminAuthEventResponse)
@idempotent_domain_command("admin.auth-event.create")
async def create_admin_auth_event(
    body: AdminAuthEventCreateRequest,
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminAuthEventResponse:
    """Next.js login/logout API가 기록하는 admin 인증 감사 이벤트."""

    started_at = perf_counter()
    # ADR-066 D-2 — 감사 actor는 인증 principal에서만 파생한다. T-VN-07이 body
    # actor 우선 경로를 제거했고 T-VN-20이 body.actor 필드까지 제거해 완결했다.
    item = await record_admin_auth_event(
        session,
        event_type=body.event_type,
        outcome=body.outcome,
        attempted_username=body.attempted_username,
        actor=context.actor,
        reason=body.reason,
        next_path=body.next_path,
        client_ip=body.client_ip,
        user_agent=body.user_agent,
        request_id=body.request_id,
    )
    await commit_domain_command_transaction(session)
    return AdminAuthEventResponse(
        data=AdminAuthEventData(item=_auth_record(item)),
        meta=make_meta(started_at=started_at),
    )


@router.get("/auth-events", response_model=AdminAuthEventListResponse)
async def get_admin_auth_events(
    _context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
    event_type: Annotated[AdminAuthEventType | None, Query()] = None,
    outcome: Annotated[AdminAuthEventOutcome | None, Query()] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 100,
) -> AdminAuthEventListResponse:
    """최근 로그인/로그아웃 감사 이벤트 목록."""

    started_at = perf_counter()
    items = await list_admin_auth_events(
        session,
        event_type=event_type,
        outcome=outcome,
        limit=page_size,
    )
    return AdminAuthEventListResponse(
        data=AdminAuthEventListData(items=[_auth_record(item) for item in items]),
        meta=make_meta(started_at=started_at, page_size=page_size),
    )


@router.get("/public-api-keys", response_model=PublicApiKeyListResponse)
async def get_public_api_keys(
    _context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
    page_size: Annotated[int, Query(ge=1, le=200)] = 100,
) -> PublicApiKeyListResponse:
    """저장된 public API key 목록. 원문 key는 반환하지 않는다."""

    started_at = perf_counter()
    items = await list_public_api_keys(session, PUBLIC_API_KEY_TABLES, limit=page_size)
    return PublicApiKeyListResponse(
        data=PublicApiKeyListData(items=[key_item(item) for item in items]),
        meta=make_meta(started_at=started_at, page_size=page_size),
    )


@router.post(
    "/public-api-keys",
    response_model=PublicApiKeyIssuedResponse,
    dependencies=[_refresh_after_commit],
)
async def post_public_api_key(
    body: PublicApiKeyIssue,
    response: Response,
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PublicApiKeyIssuedResponse:
    """새 public API key를 발급한다. key 원문은 이 응답에서만 노출한다."""

    started_at = perf_counter()
    try:
        issued = await issue_public_api_key(
            session,
            PUBLIC_API_KEY_TABLES,
            label=body.label,
            created_by=context.actor,
            per_minute=body.per_minute,
            per_day=body.per_day,
            scopes=body.scopes,
            expires_at=body.expires_at,
            sites=body.sites,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return PublicApiKeyIssuedResponse(
        data=issued_item(issued), meta=make_meta(started_at=started_at)
    )


@router.patch(
    "/public-api-keys/{public_api_key_id}",
    response_model=PublicApiKeyResponse,
    dependencies=[_refresh_after_commit],
)
@idempotent_domain_command("admin.public-api-key.update")
async def patch_public_api_key(
    public_api_key_id: str,
    body: PublicApiKeyUpdate,
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PublicApiKeyResponse:
    """발급한 key의 한도, 만료일, 허용한 사이트를 바꾼다. 보낸 항목만 바뀐다."""

    del context
    started_at = perf_counter()
    try:
        change = await update_public_api_key(
            session, PUBLIC_API_KEY_TABLES, public_api_key_id, body.changes
        )
    except PublicApiKeyNotEditable as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if change is None:
        raise _key_not_found(public_api_key_id)
    await commit_domain_command_transaction(session)
    return PublicApiKeyResponse(
        data=key_item(change.after), meta=make_meta(started_at=started_at)
    )


@router.post(
    "/public-api-keys/{public_api_key_id}/revoke",
    response_model=PublicApiKeyResponse,
    dependencies=[_refresh_after_commit],
)
@idempotent_domain_command("admin.public-api-key.revoke")
async def post_revoke_public_api_key(
    public_api_key_id: str,
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PublicApiKeyResponse:
    """active public API key를 폐기한다. 만료된 key도 폐기할 수 있다."""

    started_at = perf_counter()
    item = await revoke_public_api_key(
        session, PUBLIC_API_KEY_TABLES, public_api_key_id, revoked_by=context.actor
    )
    if item is None:
        raise _key_not_found(public_api_key_id)
    await commit_domain_command_transaction(session)
    return PublicApiKeyResponse(data=key_item(item), meta=make_meta(started_at=started_at))


@router.get(
    "/public-api-keys/{public_api_key_id}/usage", response_model=PublicApiKeyUsageResponse
)
async def get_public_api_key_usage(
    public_api_key_id: str,
    _context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PublicApiKeyUsageResponse:
    """key 하나의 최근 30일(한국 날짜) 경로별 호출 수."""

    started_at = perf_counter()
    since = datetime.now(UTC).astimezone(KST).date() - timedelta(days=_USAGE_DAYS - 1)
    rows = await public_api_key_usage(
        session, PUBLIC_API_KEY_TABLES, since=since, key_id=public_api_key_id
    )
    return PublicApiKeyUsageResponse(
        data=PublicApiKeyUsageData(items=usage_items(rows)), meta=make_meta(started_at=started_at)
    )


@router.get("/me", response_model=AdminIdentityResponse)
async def get_admin_me(
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
) -> AdminIdentityResponse:
    """현재 관리 세션의 actor와 역할. 역할 판정은 다른 admin route와 같은 가드를 쓴다."""

    started_at = perf_counter()
    return AdminIdentityResponse(
        data=AdminIdentityData(
            actor=context.actor,
            roles=ordered_roles(context.roles),
        ),
        meta=make_meta(started_at=started_at),
    )


# Python 3.11에서 Pydantic은 공용 모듈의 typing.TypedDict를 응답 스키마로 읽지 못한다.
class CheckResult(BaseModel):
    id: str
    status: Status
    elapsed_ms: float


@router.post("/api-checks/{check_id}", response_model=CheckResult)
async def run_admin_check(
    check_id: str,
    _context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CommonCheckResult:
    """서버에서 허용한 읽기 전용 점검만 실행한다."""

    async def database() -> bool:
        return bool(await session.scalar(text("SELECT 1")) == 1)

    try:
        return await CheckRegistry({"database": database}).run(check_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="등록되지 않은 점검입니다.") from None
