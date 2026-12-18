"""공용 운영 동작 ``POST /v1/ops/actions``·``GET .../{action_id}``·``POST .../{action_id}/recover``.

규칙은 :mod:`kortravelmap.api.ops_actions`(common ``ActionStore``·결과 5종·tier·역할) 하나다. 이
router는 인증 결과를 동작 역할(:class:`~kortravelmap.api.ops_actions.ActionPrincipal`)로 바꾸고
서비스 결과를 HTTP로 옮길 뿐이다 — 응답 본문은 성공이면 ``OpsEnvelope[OpsActionOutcome]``, 아니면
problem+json (확장 멤버 ``result``·``action_id``)이다. 재생 응답에는 ``Idempotency-Replayed:
true``가 붙는다.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Annotated, Any, Final

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from kortravelcommon.ops.action_store import ActionStore
from kortravelcommon.ops.models import OpsActionOutcome, OpsActionRequest, OpsEnvelope, OpsProblem
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api import dagster_graphql
from kortravelmap.api.auth import OPS_ACTOR, OpsOperatorContext, require_ops_operator
from kortravelmap.api.db import get_session
from kortravelmap.api.ops_actions import (
    ActionHttpResult,
    ActionPrincipal,
    OpsActionRecord,
    OpsActionService,
)
from kortravelmap.api.ops_bridge import MAP_LEDGER
from kortravelmap.api.ops_dagster import MapDagsterGraphQL
from kortravelmap.api.response import request_id as response_request_id
from kortravelmap.api.settings import ApiSettings

__all__ = [
    "OpsActionRecoverRequest",
    "action_principal",
    "get_ops_action_service",
    "ops_dagster_client",
    "router",
]

logger = logging.getLogger("kortravelmap.api.routers.ops_actions")

_FINGERPRINT_INFO: Final[bytes] = b"kor-travel-map:ops-action-fingerprint:v1"
#: ticket 비밀이 없는 개발 배포의 지문 키(본문 지문은 같은 키·다른 본문 판정용 — 비밀 원문이
#: 아니다).
_DEV_FINGERPRINT_KEY: Final[bytes] = hashlib.sha256(_FINGERPRINT_INFO + b":dev").digest()

_PROBLEM = {"model": OpsProblem, "content": {"application/problem+json": {}}}

router = APIRouter(tags=["ops-actions"])


class OpsActionRecoverRequest(BaseModel):
    """``recover`` 본문. tier 3 동작은 정확 문구를 다시 입력한다(그 시점 확인)."""

    model_config = ConfigDict(extra="forbid")

    confirm_text: str | None = Field(default=None, max_length=200)


def _settings(request: Request) -> ApiSettings:
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, ApiSettings) else ApiSettings()


def action_principal(
    request: Request, context: OpsOperatorContext
) -> ActionPrincipal:
    """ops 인증 → 동작 역할. 서비스 토큰(``ops:read``·``ops:cancel``)은 역할이 없어 동작을 하지
    못하고, 관리자 세션은 BFF가 넘긴 기준 역할로 판정한다."""
    settings = _settings(request)
    return ActionPrincipal(
        actor=context.actor,
        can_operate=context.actor != OPS_ACTOR,
        can_destructive=settings.admin_destructive_enabled,
        scopes=context.scopes,
        roles=context.roles,
    )


def fingerprint_key(settings: ApiSettings) -> bytes:
    """``ActionStore`` 본문 지문 HMAC 키 — ops live ticket 비밀에서 파생한다(새 비밀을 늘리지
    않는다)."""
    secret = settings.ops_live_ticket_secret
    if secret is None:
        return _DEV_FINGERPRINT_KEY
    return hmac.new(
        secret.get_secret_value().encode("utf-8"), _FINGERPRINT_INFO, hashlib.sha256
    ).digest()


def ops_dagster_client(request: Request) -> httpx.AsyncClient:
    """프로세스 수명 Dagster client(lifespan이 만들고 닫는다). lifespan 밖(시험)이면 여기서
    만든다."""
    client = getattr(request.app.state, "ops_dagster_client", None)
    if isinstance(client, httpx.AsyncClient) and not client.is_closed:
        return client
    settings = _settings(request)
    client = httpx.AsyncClient(
        timeout=settings.dagster_request_timeout_seconds,
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        follow_redirects=False,
    )
    request.app.state.ops_dagster_client = client
    return client


def build_map_graphql(settings: ApiSettings, client: httpx.AsyncClient) -> MapDagsterGraphQL:
    """Map 코드 위치의 운영 콘솔 GraphQL. URL 설정이 allowlist를 못 지나면 빈 URL(호출마다 불통)."""
    try:
        urls = dagster_graphql.dagster_urls(settings)
        url = urls.graphql_url
    except dagster_graphql.DagsterUrlConfigurationError:
        logger.warning("Dagster URL 설정이 allowlist를 지나지 못했다 — 운영 동작은 불통이다")
        url = "http://dagster-url-invalid.invalid/graphql"
    return MapDagsterGraphQL(
        client,
        url,
        location=settings.dagster_repository_location_name,
        repository=settings.dagster_repository_name,
    )


async def get_ops_action_service(request: Request) -> OpsActionService:
    """앱 수명 하나. 첫 요청에서 만든다(engine은 lazy singleton)."""
    service = getattr(request.app.state, "ops_action_service", None)
    if isinstance(service, OpsActionService):
        return service
    from kortravelmap.api.db import get_engine

    settings = _settings(request)
    engine = await get_engine()
    client = ops_dagster_client(request)
    graphql = getattr(request.app.state, "ops_dagster_graphql", None)
    if not isinstance(graphql, MapDagsterGraphQL):
        graphql = build_map_graphql(settings, client)
        request.app.state.ops_dagster_graphql = graphql
    service = OpsActionService(
        store=ActionStore(engine, MAP_LEDGER, fingerprint_key=fingerprint_key(settings)),
        engine=engine,
        graphql=graphql,
        settings=settings,
        http_client=client,
    )
    request.app.state.ops_action_service = service
    return service


def _response(result: ActionHttpResult) -> JSONResponse:
    return JSONResponse(
        status_code=result.status_code,
        content=result.body,
        headers={"Cache-Control": "no-store", **result.headers},
        media_type="application/problem+json" if result.problem else "application/json",
    )


_IDEMPOTENCY_HEADER_DOC: Final[dict[str, Any]] = {
    "name": "Idempotency-Key",
    "in": "header",
    "required": True,
    "description": "버튼을 누를 때 한 번 만든 UUID v4/v7(= 응답 action_id). 재시도도 같은 값.",
    "schema": {"type": "string", "title": "Idempotency-Key"},
}


@router.post(
    "/actions",
    openapi_extra={"parameters": [_IDEMPOTENCY_HEADER_DOC]},
    response_model=OpsEnvelope[OpsActionOutcome],
    summary="운영 동작 실행(멱등 — Idempotency-Key = action_id)",
    responses={
        202: {
            "model": OpsEnvelope[OpsActionOutcome],
            "description": "accepted(비동기 효과)·unknown",
        },
        403: _PROBLEM,
        404: _PROBLEM,
        409: _PROBLEM,
        422: {**_PROBLEM, "description": "Unprocessable Content"},
    },
)
async def post_ops_action(
    request: Request,
    body: OpsActionRequest,
    context: Annotated[OpsOperatorContext, Depends(require_ops_operator)],
    service: Annotated[OpsActionService, Depends(get_ops_action_service)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """결과 5종: accepted(200·202) · unchanged(200) · blocked(409) · unknown(202) ·
    rejected(422·403·404).

    409는 ``code``로 구별한다 — 동작 이유 코드(blocked) · ``IDEMPOTENCY_IN_PROGRESS`` ·
    ``IDEMPOTENCY_KEY_MISMATCH``. 같은 actor·키·본문의 재시도는 저장 결과를 같은 상태로 재생한다.
    """
    result = await service.submit(
        principal=action_principal(request, context),
        # 헤더는 OpenAPI에서 필수(openapi_extra)지만 FastAPI 검증에 맡기지 않는다 — 없거나 틀리면
        # 일반 422가 아니라 동작 problem(IDEMPOTENCY_KEY_INVALID, result·action_id)이 나가야 한다.
        idempotency_key=request.headers.get("Idempotency-Key"),
        req=body,
        request_id=response_request_id(request),
        session=session,
    )
    return _response(result)


@router.get(
    "/actions/{action_id}",
    response_model=OpsEnvelope[OpsActionRecord],
    summary="운영 동작 상태(같은 actor만) — unknown이면 상위 현재 판정 포함",
    responses={403: _PROBLEM, 404: _PROBLEM, 409: _PROBLEM},
)
async def get_ops_action(
    request: Request,
    action_id: str,
    context: Annotated[OpsOperatorContext, Depends(require_ops_operator)],
    service: Annotated[OpsActionService, Depends(get_ops_action_service)],
) -> Any:
    result = await service.get(
        principal=action_principal(request, context),
        action_id=action_id,
        request_id=response_request_id(request),
    )
    return _response(result)


@router.post(
    "/actions/{action_id}/recover",
    response_model=OpsEnvelope[OpsActionOutcome],
    summary="결과를 모르는(unknown) 동작을 상위 상태로 확정(역할·tier 재확인)",
    responses={
        202: {"model": OpsEnvelope[OpsActionOutcome]},
        403: _PROBLEM,
        404: _PROBLEM,
        409: _PROBLEM,
        422: {**_PROBLEM, "description": "Unprocessable Content"},
    },
)
async def recover_ops_action(
    request: Request,
    action_id: str,
    context: Annotated[OpsOperatorContext, Depends(require_ops_operator)],
    service: Annotated[OpsActionService, Depends(get_ops_action_service)],
    body: OpsActionRecoverRequest | None = None,
) -> Any:
    result = await service.recover(
        principal=action_principal(request, context),
        action_id=action_id,
        request_id=response_request_id(request),
        confirm_text=body.confirm_text if body is not None else None,
    )
    return _response(result)
