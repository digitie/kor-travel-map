"""PinVi 요청 접수와 인증된 관리자용 조사 결과 관리."""

from __future__ import annotations

from datetime import datetime
from time import perf_counter
from typing import Annotated, Any, Generic, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from kortravelmap.infra import place_research_repo as repo
from kortravelmap.place_research.models import ResearchPatch, ResearchResult, Status
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import (
    require_admin_destructive_enabled,
    require_pinvi_ai_research_service_principal,
)
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.feature_ref import resolve_feature_ref_or_error
from kortravelmap.api.http_revision import parse_revision_header, revision_etag
from kortravelmap.api.response import Meta, make_meta


def _configured_admin(request: Request) -> None:
    # 로컬 개발용 무인증 통과를 조사 결과와 사진에는 적용하지 않는다.
    if request.app.state.settings.admin_proxy_secret is None:
        raise HTTPException(403, "관리자 인증 설정이 필요합니다.")


service_router = APIRouter(
    prefix="/service/features",
    tags=["service-ai-research"],
    dependencies=[Depends(require_pinvi_ai_research_service_principal)],
)
admin_router = APIRouter(
    prefix="/admin/ai-research",
    tags=["admin-ai-research"],
    dependencies=[Depends(_configured_admin)],
)
Write = Annotated[AsyncSession, Depends(get_session)]
Read = Annotated[AsyncSession, Depends(get_read_snapshot_session)]
_MATCH = {
    "parameters": [
        {
            "name": "If-Match",
            "in": "header",
            "required": True,
            "schema": {"type": "string", "example": '"42"'},
        }
    ]
}
_DELETE = [Depends(require_admin_destructive_enabled)]


class ResearchTicket(BaseModel):
    feature_id: UUID
    status: Status
    revision: int


class ResearchDeleted(BaseModel):
    feature_id: UUID
    deleted: bool


class ResearchPhoto(BaseModel):
    photo_id: UUID
    source_url: str
    caption: str | None
    content_type: str


class ResearchDetail(ResearchTicket):
    name: str
    category: str
    result: ResearchResult
    photos: list[ResearchPhoto]
    requested_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    error_code: str | None


class ResearchPage(BaseModel):
    items: list[ResearchDetail]
    total: int


T = TypeVar("T")


class ResearchResponse(BaseModel, Generic[T]):
    data: T
    meta: Meta


async def _get(session: AsyncSession, fid: UUID, *, lock: bool = False) -> dict[str, Any]:
    row = await repo.detail(session, fid, lock=lock)
    if row is None:
        raise HTTPException(404, "조사 요청이 없습니다.")
    return row


async def _locked(request: Request, session: AsyncSession, fid: UUID) -> dict[str, Any]:
    expected = parse_revision_header(request, "If-Match", required=True)
    row = await _get(session, fid, lock=True)
    if expected != row["revision"]:
        raise HTTPException(412, "조사 결과가 바뀌었습니다. 다시 조회해 주세요.")
    # 선점·재조사와 같은 행 잠금 안에서 확인한다. 진행 중인 임대를 회수하지 않는다.
    if row["status"] in ("queued", "running"):
        raise HTTPException(409, "대기·실행 중인 조사는 변경할 수 없습니다.")
    return row


async def _response(
    request: Request, response: Response, session: AsyncSession, fid: UUID, start: float
) -> ResearchResponse[ResearchDetail]:
    data = ResearchDetail.model_validate(await _get(session, fid))
    response.headers["ETag"] = revision_etag(data.revision)
    response.headers["Cache-Control"] = "private, no-store"
    return ResearchResponse(data=data, meta=make_meta(request, started_at=start))


@service_router.post("/{feature_id}/ai-research", status_code=202)
async def request_place_research(
    request: Request, feature_id: str, session: Write
) -> ResearchResponse[ResearchTicket]:
    """여행·사용자 정보를 받지 않고 공개 장소별로 한 번만 접수한다."""
    start = perf_counter()
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(422, "요청 본문은 허용하지 않습니다.")
    if request.query_params:
        raise HTTPException(422, "장소 경로 외 입력은 허용하지 않습니다.")
    async with session.begin():
        identity = await resolve_feature_ref_or_error(session, feature_id)
        row = await repo.submit(session, UUID(identity.feature_uuid))
        if row is None:
            raise HTTPException(404, "공개 장소가 없습니다.")
        return ResearchResponse(
            data=ResearchTicket.model_validate(row), meta=make_meta(request, started_at=start)
        )


@admin_router.get("")
async def list_place_research(
    request: Request,
    session: Read,
    q: Annotated[str, Query(max_length=200)] = "",
    status: Status | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> ResearchResponse[ResearchPage]:
    start = perf_counter()
    if "\x00" in q:
        raise HTTPException(422, "잘못된 검색어입니다.")
    rows, total = await repo.listing(session, q.strip(), status, limit, offset)
    page = ResearchPage(items=[ResearchDetail.model_validate(row) for row in rows], total=total)
    return ResearchResponse(data=page, meta=make_meta(request, started_at=start))


@admin_router.get("/{feature_id}")
async def get_place_research(
    request: Request, response: Response, feature_id: str, session: Read
) -> ResearchResponse[ResearchDetail]:
    start = perf_counter()
    identity = await resolve_feature_ref_or_error(session, feature_id)
    return await _response(request, response, session, UUID(identity.feature_uuid), start)


@admin_router.patch("/{feature_id}", openapi_extra=_MATCH)
async def edit_place_research(
    request: Request, response: Response, feature_id: str, body: ResearchPatch, session: Write
) -> ResearchResponse[ResearchDetail]:
    start = perf_counter()
    async with session.begin():
        identity = await resolve_feature_ref_or_error(session, feature_id)
        fid = UUID(identity.feature_uuid)
        row = await _locked(request, session, fid)
        try:
            result = ResearchResult.model_validate(
                row["result"] | body.result.model_dump(mode="json", exclude_unset=True)
            )
        except ValidationError as exc:
            raise HTTPException(422, "변경한 결과가 허용 범위를 벗어났습니다.") from exc
        await repo.edit(session, fid, result)
        return await _response(request, response, session, fid, start)


@admin_router.delete("/{feature_id}", status_code=200, openapi_extra=_MATCH, dependencies=_DELETE)
async def delete_place_research(
    request: Request, feature_id: str, session: Write
) -> ResearchResponse[ResearchDeleted]:
    start = perf_counter()
    async with session.begin():
        identity = await resolve_feature_ref_or_error(session, feature_id)
        fid = UUID(identity.feature_uuid)
        await _locked(request, session, fid)
        await repo.remove(session, fid)
    return ResearchResponse(
        data=ResearchDeleted(feature_id=fid, deleted=True),
        meta=make_meta(request, started_at=start),
    )


@admin_router.post("/{feature_id}/refresh", status_code=202, openapi_extra=_MATCH)
async def refresh_place_research(
    request: Request, response: Response, feature_id: str, session: Write
) -> ResearchResponse[ResearchDetail]:
    start = perf_counter()
    async with session.begin():
        identity = await resolve_feature_ref_or_error(session, feature_id)
        fid = UUID(identity.feature_uuid)
        await _locked(request, session, fid)
        if not await repo.refresh(session, fid):
            raise HTTPException(409, "대기·실행 중이거나 공개 장소가 아닙니다.")
        return await _response(request, response, session, fid, start)


@admin_router.get(
    "/{feature_id}/photos/{photo_id}",
    response_class=Response,
    responses={
        200: {
            "content": {
                mime: {"schema": {"type": "string", "format": "binary"}}
                for mime in ("image/jpeg", "image/png", "image/webp")
            }
        }
    },
)
async def get_research_photo(feature_id: str, photo_id: UUID, session: Read) -> Response:
    identity = await resolve_feature_ref_or_error(session, feature_id)
    image = await repo.photo(session, UUID(identity.feature_uuid), photo_id)
    if image is None:
        raise HTTPException(404, "사진이 없습니다.")
    return Response(
        image[0],
        media_type=image[1],
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@admin_router.delete("/{feature_id}/photos/{photo_id}", openapi_extra=_MATCH, dependencies=_DELETE)
async def delete_research_photo(
    request: Request, response: Response, feature_id: str, photo_id: UUID, session: Write
) -> ResearchResponse[ResearchDetail]:
    start = perf_counter()
    async with session.begin():
        identity = await resolve_feature_ref_or_error(session, feature_id)
        fid = UUID(identity.feature_uuid)
        await _locked(request, session, fid)
        if not await repo.remove_photo(session, fid, photo_id):
            raise HTTPException(404, "사진이 없습니다.")
        return await _response(request, response, session, fid, start)
