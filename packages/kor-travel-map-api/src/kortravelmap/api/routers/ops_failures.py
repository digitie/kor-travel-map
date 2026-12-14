"""Map 브리지의 실패 서명·발생·전달 기록을 공용 실패 알림 계약으로 읽는다."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from kortravelcommon.ops.cursor import query_fingerprint
from kortravelcommon.ops.models import (
    AlertState,
    OpsAlertDelivery,
    OpsEnvelope,
    OpsFailureAck,
    OpsFailureList,
    OpsFailureSignature,
    OpsPageMeta,
)
from kortravelcommon.ops.redaction import redact_text
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import OpsOperatorContext, require_ops_scope
from kortravelmap.api.db import get_session
from kortravelmap.api.ops_actions import ActionPrincipal, failure_allowed_actions
from kortravelmap.api.routers.ops_actions import action_principal
from kortravelmap.api.routers.ops_logs import _decode_keyset, _encode_keyset, _ops_meta

router = APIRouter(tags=["ops-failures"])
_read = require_ops_scope("ops:read")
_KIND = "ops.failures"

# 만료된 음소거는 다음 실패가 기록되기 전에도 열림으로 본다. 목록과 상세, 필터가 같은
# 시점의 상태를 사용하고 페이지에 포함된 서명에 대해서만 발생과 전달을 집계한다.
_QUERY = """
WITH signatures AS (
    SELECT signature, kind, job_key, components, first_seen_at, last_seen_at,
           count_total, last_run_id, ack_by, ack_at,
           CASE WHEN :logs THEN sample_message END AS sample_message,
           CASE WHEN :logs THEN ack_memo END AS ack_memo,
           CASE WHEN state = 'muted' AND mute_until <= now() THEN 'open' ELSE state END AS state,
           CASE WHEN mute_until > now() THEN mute_until END AS mute_until
    FROM ops.ops_failure_signature
), page AS (
    SELECT * FROM signatures WHERE {where}
    ORDER BY last_seen_at DESC, signature DESC LIMIT :limit
)
SELECT p.*, o.count_24h, coalesce(o.jobs, ARRAY[p.job_key]) AS job_keys,
       d.channel, d.status, d.sent_at, d.error_code
FROM page p
CROSS JOIN LATERAL (
    SELECT count(*) FILTER (WHERE at >= now() - interval '24 hours') AS count_24h,
           array_agg(DISTINCT job_key ORDER BY job_key) AS jobs
    FROM ops.ops_failure_occurrence WHERE signature = p.signature
) o
LEFT JOIN LATERAL (
    SELECT channel, status, sent_at, error_code
    FROM ops.ops_alert_delivery WHERE signature = p.signature
    ORDER BY created_at DESC, run_id DESC LIMIT 1
) d ON true
ORDER BY p.last_seen_at DESC, p.signature DESC
"""


def _signature(row: RowMapping, principal: ActionPrincipal) -> OpsFailureSignature:
    components = row["components"]
    logs = "ops:logs" in principal.scopes
    ack = None
    if logs and row["ack_by"] and row["ack_at"]:
        ack = OpsFailureAck(
            by=row["ack_by"], at=row["ack_at"],
            memo=redact_text(row["ack_memo"])[:500] if row["ack_memo"] else None,
        )
    delivery = None
    if row["channel"]:
        delivery = OpsAlertDelivery(
            channel=row["channel"], status=row["status"],
            at=row["sent_at"], error_code=row["error_code"],
        )
    return OpsFailureSignature(
        signature=row["signature"], state=row["state"], job_keys=row["job_keys"],
        reason=components.get("failure_reason") or "UNKNOWN",
        step_key=components.get("step_key_normalized") or None,
        error_class=components.get("root_error_class") or None,
        sqlstate=components.get("sqlstate") or None, upstream=components.get("upstream") or None,
        first_seen_at=row["first_seen_at"], last_seen_at=row["last_seen_at"],
        count_24h=row["count_24h"], count_total=row["count_total"],
        last_run_id=row["last_run_id"],
        sample_message=(
            redact_text(row["sample_message"])[:300] if logs and row["sample_message"] else None
        ),
        ack=ack, mute_until=row["mute_until"], delivery=delivery,
        allowed_actions=failure_allowed_actions(
            state=row["state"], mute_until=row["mute_until"], principal=principal,
        ),
    )


async def _read_signatures(
    session: AsyncSession,
    principal: ActionPrincipal,
    *,
    limit: int,
    signature: str | None = None,
    state: AlertState | None = None,
    include_canceled: bool = False,
    after: tuple[datetime, str] | None = None,
) -> list[OpsFailureSignature]:
    clauses = []
    params: dict[str, Any] = {"limit": limit, "logs": "ops:logs" in principal.scopes}
    if signature is not None:
        clauses.append("signature = :signature")
        params["signature"] = signature
    elif not include_canceled:
        clauses.append("kind <> 'canceled_manual'")
    if state is not None:
        clauses.append("state = :state")
        params["state"] = state
    if after is not None:
        clauses.append("(last_seen_at, signature) < (:after_at, :after_signature)")
        params["after_at"], params["after_signature"] = after
    query = text(_QUERY.format(where=" AND ".join(clauses) or "true"))
    rows = (await session.execute(query, params)).mappings().all()
    return [_signature(row, principal) for row in rows]


@router.get("/failures", summary="실패 서명 목록")
async def list_failures(
    request: Request,
    response: Response,
    context: Annotated[OpsOperatorContext, Depends(_read)],
    session: Annotated[AsyncSession, Depends(get_session)],
    state: AlertState | None = None,
    include_canceled: bool = False,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> OpsEnvelope[OpsFailureList]:
    started = time.monotonic()
    response.headers["Cache-Control"] = "no-store"
    fingerprint = query_fingerprint(
        "last_seen_desc", {"state": state, "include_canceled": include_canceled}
    )
    after = _decode_keyset(request, cursor, kind=_KIND, fingerprint=fingerprint)
    items = await _read_signatures(
        session, action_principal(request, context), limit=page_size + 1,
        state=state, include_canceled=include_canceled, after=after,
    )
    next_cursor = None
    if len(items) > page_size:
        items.pop()
        last = items[-1]
        next_cursor = _encode_keyset(
            request, kind=_KIND, fingerprint=fingerprint, at=last.last_seen_at, key=last.signature,
        )
    page = OpsPageMeta(page_size=page_size, next_cursor=next_cursor)
    return OpsEnvelope(
        data=OpsFailureList(items=items), meta=_ops_meta(request, started, page=page)
    )


@router.get("/failures/{signature}", summary="실패 서명 상세")
async def failure_detail(
    request: Request,
    response: Response,
    signature: Annotated[str, Path(max_length=512, pattern=r"^[a-zA-Z0-9_:-][a-zA-Z0-9_.:@-]*$")],
    context: Annotated[OpsOperatorContext, Depends(_read)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OpsEnvelope[OpsFailureSignature]:
    started = time.monotonic()
    response.headers["Cache-Control"] = "no-store"
    items = await _read_signatures(
        session, action_principal(request, context), signature=signature, limit=1,
    )
    if not items:
        raise HTTPException(
            status_code=404,
            detail={"code": "FAILURE_NOT_FOUND", "message": "실패 서명이 없습니다."},
        )
    return OpsEnvelope(data=items[0], meta=_ops_meta(request, started))
