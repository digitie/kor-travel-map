"""공용 운영 콘솔 로그·타임라인·호출 표면(kor-travel-common ``ops-console.md`` §4.1·§4.2·§4.8·§9).

- ``GET /v1/ops/logs`` — ``source=system|request|audit|run``. ``request_id``는 **서버 쪽 필터**이고
  ``q``는 message와 event·logger를 함께 찾는다. ``run`` 원천(Dagster run 이벤트)은 Dagster 브리지
  PR이 run 이벤트를 노출하기 전까지 501 ``LOG_SOURCE_UNAVAILABLE``이다.
- ``GET /v1/ops/timeline/{request_id}`` — 이 앱의 기록 넷을 시각순으로 합치고, 호출 로그에 다른
  kor-travel 앱(설정 고정 목록 ``ops_timeline_peers``)으로 간 호출이 있으면 그 앱의 타임라인을
  ``local_only=true``로 부른다(깊이 1, 앱당 2초·전체 4초, ``meta.sources``에 앱별 결과).
- ``GET /v1/ops/calls/outbound`` — 상위 API(target)별 창 집계. quota 원천이 없어 quota 필드는 null.
- ``GET /v1/ops/calls/inbound`` — 인바운드 요청 기록(표본).
- ``GET /v1/ops/calls/{call_id}`` — 호출 한 건(common ``OpsCallRecord``).

응답은 common ``OpsEnvelope``(``{data, meta}``,
``meta.request_id``·``duration_ms``·``generated_at``·``page``)다. 목록 cursor는 common
``CursorCodec``(S3 서명, ``kid`` 교체)이고 위조·다른 질의 재사용은 422 ``CURSOR_TAMPERED``다.
``include_total=true``일 때만 전체 건수를 센다.

scope(설계 §10.1): 로그·타임라인·호출 한 건은 ``ops:logs``, 호출 집계·인바운드 목록은 ``ops:read``.
관리자 세션(BFF)은 둘 다 갖는다. 서비스 token은 token에 결박된 scope 하나뿐이다.

옛 ``/v1/ops/system-logs``·``/v1/ops/api-call-logs``는 PinVi 관리자 화면이 아직 부르므로
**deprecated 얇은 별칭**으로 남긴다(옛 응답 모양, 각각 ``ops:logs``·``ops:read``).
PinVi가 새 경로로 옮기면 지운다.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Final, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from kortravelcommon.http import bounded_request
from kortravelcommon.ops.context import request_id_var
from kortravelcommon.ops.cursor import CursorCodec, CursorTampered, query_fingerprint
from kortravelcommon.ops.events import read_live_position
from kortravelcommon.ops.live import can_read_audit
from kortravelcommon.ops.log_query import merge_timeline
from kortravelcommon.ops.models import (
    Instant,
    OpsCallRecord,
    OpsEnvelope,
    OpsMeta,
    OpsOutboundCallsData,
    OpsOutboundTargetStats,
    OpsPageMeta,
    OpsSourceStatus,
    TimelineKind,
)
from kortravelcommon.ops.models import LogLevel as LevelName
from kortravelcommon.ops.redaction import redact_text, redact_value
from kortravelmap.infra.ops_log_repo import (
    LogLevel,
    OpsActionRow,
    OpsCallRow,
    OpsLogRow,
    OpsRequestRow,
    TimelineRows,
    count_ops_logs,
    get_call,
    list_inbound_requests,
    list_ops_logs,
    outbound_call_aggregates,
    timeline_rows,
)
from kortravelmap.infra.outbound_http import outbound_async_client
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import (
    OpsOperatorContext,
    record_owner,
    require_ops_scope,
    shown_actor,
)
from kortravelmap.api.db import get_session
from kortravelmap.api.ops_bridge import MAP_LEDGER
from kortravelmap.api.ops_telemetry import (
    OPS_CURSOR_DERIVATION_LABEL,
    OPS_CURSOR_DERIVED_KID,
    derived_secret,
)
from kortravelmap.api.response import Meta, make_meta
from kortravelmap.api.response import request_id as response_request_id
from kortravelmap.api.settings import ApiSettings, OpsTimelinePeer

__all__ = [
    "APP_NAME",
    "ApiCallLogRecord",
    "ApiCallLogsResponse",
    "InboundRequestItem",
    "OpsLogItem",
    "SystemLogRecord",
    "SystemLogsResponse",
    "TimelineItem",
    "router",
]

router = APIRouter(prefix="/ops", tags=["ops"])

#: 타임라인 항목·로그의 ``app``(설계 §4.8). 공용 운영 env ``KT_OPS_APP``(Manager가 주입하는 정본
#: 이름)을 따르고 없으면 ``map``.
APP_NAME: Final[str] = os.environ.get("KT_OPS_APP", "").strip() or "map"
_PEER_TIMEOUT_SECONDS: Final[float] = 2.0
_TIMELINE_TOTAL_TIMEOUT_SECONDS: Final[float] = 4.0
_PEER_MAX_RESPONSE_BYTES: Final[int] = 1024 * 1024
_TIMELINE_MAX_ITEMS: Final[int] = 2000
_REQUEST_ID_PATTERN: Final[str] = r"^[A-Za-z0-9_.:-]{1,128}$"
_CALL_ID_PATTERN: Final[str] = r"^c_[0-9a-f]{32}$"

LogSourceParam = Literal["system", "request", "audit", "run"]

_require_logs = require_ops_scope("ops:logs")
_require_read = require_ops_scope("ops:read")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OpsLogItem(_Model):
    """로그 한 줄(설계 §4.8). message·detail은 저장 전과 응답 직전에 가린 값이다."""

    log_id: str
    source: LogSourceParam
    level: LevelName
    at: Instant
    app: str = APP_NAME
    logger: str
    event: str | None = None
    message: str
    request_id: str | None = None
    run_id: str | None = None
    actor: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class OpsLogList(_Model):
    items: list[OpsLogItem]


class TimelineItem(_Model):
    """타임라인 항목 ``{at, app, kind, ref, summary, level}``(설계 §4.8)."""

    at: Instant
    app: str
    kind: TimelineKind
    ref: str
    summary: str
    level: LevelName


class TimelineData(_Model):
    request_id: str
    items: list[TimelineItem]


class InboundRequestItem(_Model):
    """인바운드 요청 기록 한 행(``ops.ops_request_log``). ``client``는 IP의 HMAC이다."""

    request_log_id: str
    request_id: str
    at: Instant
    method: str
    route: str
    status: int
    duration_ms: int
    actor: str | None = None
    client: str | None = None
    bytes_out: int | None = None
    error_code: str | None = None


class InboundRequestList(_Model):
    items: list[InboundRequestItem]


# --- 공통 도구 -------------------------------------------------------------------


def _settings(request: Request) -> ApiSettings:
    return request.app.state.settings  # type: ignore[no-any-return]


def _cursor_codec(request: Request) -> CursorCodec:
    """앱마다 하나. 키 순서: ``ops_cursor_secret``(kid 설정) → ``cursor_signing_secret`` 파생 키
    (kid ``derived-1``) → 프로세스 난수 키(local-dev, 재기동하면 cursor가 422)."""
    codec = getattr(request.app.state, "ops_cursor_codec", None)
    if isinstance(codec, CursorCodec):
        return codec
    settings = _settings(request)
    keys: dict[str, bytes | str] = {}
    if settings.ops_cursor_secret is not None:
        active = settings.ops_cursor_kid
        keys[active] = settings.ops_cursor_secret.get_secret_value()
    else:
        active = OPS_CURSOR_DERIVED_KID
        keys[active] = derived_secret(settings, OPS_CURSOR_DERIVATION_LABEL) or secrets.token_bytes(
            32
        )
    derived = derived_secret(settings, OPS_CURSOR_DERIVATION_LABEL)
    if derived is not None and OPS_CURSOR_DERIVED_KID not in keys:
        # 명시 키로 옮긴 직후에도 파생 키로 서명한 cursor를 한 주기 검증한다.
        keys[OPS_CURSOR_DERIVED_KID] = derived
    if settings.ops_cursor_previous_secret is not None and settings.ops_cursor_previous_kid:
        keys[settings.ops_cursor_previous_kid] = (
            settings.ops_cursor_previous_secret.get_secret_value()
        )
    codec = CursorCodec(keys, active)
    request.app.state.ops_cursor_codec = codec
    return codec


def _cursor_tampered(exc: CursorTampered) -> HTTPException:
    return HTTPException(
        status_code=CursorTampered.status,
        detail={"code": CursorTampered.code, "message": str(exc), "details": {}},
    )


def _decode_keyset(
    request: Request, cursor: str | None, *, kind: str, fingerprint: str
) -> tuple[datetime, str] | None:
    if cursor is None:
        return None
    try:
        key = _cursor_codec(request).decode(cursor, kind=kind, fingerprint=fingerprint)
        if not (isinstance(key, list) and len(key) == 2 and all(isinstance(k, str) for k in key)):
            raise CursorTampered("cursor keyset이 올바르지 않습니다.")
        at = datetime.fromisoformat(key[0])
        if at.tzinfo is None:
            raise CursorTampered("cursor keyset이 올바르지 않습니다.")
    except CursorTampered as exc:
        raise _cursor_tampered(exc) from exc
    except ValueError as exc:
        raise _cursor_tampered(CursorTampered("cursor keyset이 올바르지 않습니다.")) from exc
    return at, key[1]


def _encode_keyset(
    request: Request, *, kind: str, fingerprint: str, at: datetime, key: str
) -> str:
    return _cursor_codec(request).encode(
        kind=kind, fingerprint=fingerprint, key=[at.isoformat(), key]
    )


def _ops_meta(
    request: Request,
    started: float,
    *,
    page: OpsPageMeta | None = None,
    sources: list[OpsSourceStatus] | None = None,
    live_cursor: str | None = None,
    ledger_id: str | None = None,
) -> OpsMeta:
    return OpsMeta(
        request_id=response_request_id(request),
        duration_ms=max(0, int((time.monotonic() - started) * 1000)),
        generated_at=datetime.now(UTC),
        page=page,
        sources=sources,
        live_cursor=live_cursor,
        ledger_id=ledger_id,
    )


def _log_detail(row: OpsLogRow, caller: OpsOperatorContext) -> dict[str, Any]:
    detail: dict[str, Any] = redact_value(row.detail)
    if "requested_by" in detail:  # 작업 취소 기록의 요청 계정
        detail["requested_by"] = shown_actor(caller, detail["requested_by"])
    return detail


def _log_item(row: OpsLogRow, caller: OpsOperatorContext) -> OpsLogItem:
    return OpsLogItem(
        log_id=row.log_id,
        source=row.source,
        level=row.level,
        at=row.at,
        logger=row.logger,
        event=row.event,
        message=redact_text(row.message),
        request_id=row.request_id,
        run_id=row.run_id,
        actor=shown_actor(caller, row.actor),
        detail=_log_detail(row, caller),
    )


# --- GET /ops/logs -------------------------------------------------------------


@router.get(
    "/logs",
    response_model=OpsEnvelope[OpsLogList],
    summary="운영 로그(system·request·audit) — request_id 서버 필터, q는 message·event·logger",
    responses={
        501: {"description": "``source=run``은 Dagster 브리지가 run 이벤트를 노출한 뒤 연다."}
    },
)
async def get_ops_logs(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _principal: Annotated[OpsOperatorContext, Depends(_require_logs)],
    source: Annotated[LogSourceParam, Query(description="로그 원천.")] = "system",
    min_level: Annotated[LevelName | None, Query(description="이 수준 이상만.")] = None,
    q: Annotated[
        str | None,
        Query(max_length=200, description="message·event·logger 부분 문자열(대소문자 무시)."),
    ] = None,
    request_id: Annotated[
        str | None,
        Query(pattern=_REQUEST_ID_PATTERN, description="이 요청 ID의 기록만(서버 쪽 등호 필터)."),
    ] = None,
    run_id: Annotated[
        str | None, Query(pattern=_REQUEST_ID_PATTERN, description="이 Dagster run의 기록만.")
    ] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    include_total: Annotated[
        bool, Query(description="전체 건수를 함께 센다(느릴 수 있다).")
    ] = False,
) -> OpsEnvelope[OpsLogList]:
    """``source``의 로그를 최신순(``at DESC``)으로. 저장 수준은 기본 WARNING 이상(설계 §6.2)."""
    started = time.monotonic()
    if source == "run":
        raise HTTPException(
            status_code=501,
            detail={
                "code": "LOG_SOURCE_UNAVAILABLE",
                "message": (
                    "run 로그 원천은 Dagster 브리지가 run 이벤트를 노출한 뒤에 연다 — "
                    "지금은 Dagster UI의 run 이벤트를 본다."
                ),
                "details": {},
            },
        )
    # 동작 기록은 관리자가 아니면 자기 것만 준다. 다른 원천은 행을 두고 남의 이름만 뺀다.
    owner = record_owner(_principal) if source == "audit" else None
    filters = {
        "source": source,
        "actor": owner,
        "min_level": min_level,
        "q": q,
        "request_id": request_id,
        "run_id": run_id,
    }
    fingerprint = query_fingerprint("at_desc", filters)
    kind = "ops.logs"
    after = _decode_keyset(request, cursor, kind=kind, fingerprint=fingerprint)
    live_cursor = ledger_id = None
    if source == "system" and cursor is None:
        # 로그와 cursor를 같은 snapshot에서 읽는다. 이후의 새 로그는 원장이 전달한다.
        conn = await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        live_cursor, ledger_id = await read_live_position(conn, MAP_LEDGER.schema)
    rows, has_more = await list_ops_logs(
        session,
        source=source,
        min_level=min_level,
        q=q,
        request_id=request_id,
        run_id=run_id,
        actor=owner,
        after=after,
        page_size=page_size,
    )
    total = (
        await count_ops_logs(
            session,
            source=source,
            min_level=min_level,
            q=q,
            request_id=request_id,
            run_id=run_id,
            actor=owner,
        )
        if include_total
        else None
    )
    next_cursor = (
        _encode_keyset(
            request, kind=kind, fingerprint=fingerprint, at=rows[-1].at, key=rows[-1].log_id
        )
        if has_more and rows
        else None
    )
    return OpsEnvelope[OpsLogList](
        data=OpsLogList(items=[_log_item(row, _principal) for row in rows]),
        meta=_ops_meta(
            request,
            started,
            page=OpsPageMeta(page_size=page_size, next_cursor=next_cursor, total=total),
            live_cursor=live_cursor,
            ledger_id=ledger_id,
        ),
    )


# --- GET /ops/timeline/{request_id} -----------------------------------------------


def _status_level(status: int | None, *, error: bool = False) -> LevelName:
    if error or (status is not None and status >= 500):
        return "ERROR"
    if status is not None and status >= 400:
        return "WARNING"
    return "INFO"


def _request_item(row: OpsRequestRow) -> TimelineItem:
    code = f" {row.error_code}" if row.error_code else ""
    return TimelineItem(
        at=row.at,
        app=APP_NAME,
        kind="request",
        ref=row.request_id,
        summary=f"{row.method} {row.route} → {row.status}{code} ({row.duration_ms}ms)",
        level=_status_level(row.status),
    )


def _call_item(row: OpsCallRow) -> TimelineItem:
    operation = f" {row.operation}" if row.operation else ""
    outcome = str(row.status) if row.status is not None else (row.error_class or "error")
    return TimelineItem(
        at=row.started_at,
        app=APP_NAME,
        kind="call",
        ref=row.call_id,
        summary=f"{row.method} {row.target}{operation} → {outcome} ({row.duration_ms}ms)",
        level=_status_level(row.status, error=row.error_class is not None),
    )


def _log_timeline_item(row: OpsLogRow) -> TimelineItem:
    return TimelineItem(
        at=row.at,
        app=APP_NAME,
        kind="log",
        ref=row.log_id,
        summary=redact_text(f"[{row.logger}] {row.message}"),
        level=row.level,
    )


def _action_item(row: OpsActionRow) -> TimelineItem:
    result = row.result or row.state
    return TimelineItem(
        at=row.created_at,
        app=APP_NAME,
        kind="action",
        ref=row.action_id,
        summary=f"{row.action} {row.target_kind}:{row.target_id} → {result}",
        level="WARNING" if row.result in {"blocked", "unknown"} else "INFO",
    )


def _local_items(rows: TimelineRows) -> list[TimelineItem]:
    return [
        *(_request_item(row) for row in rows.requests),
        *(_call_item(row) for row in rows.calls),
        *(_log_timeline_item(row) for row in rows.logs),
        *(_action_item(row) for row in rows.actions),
    ]


def _peers_for(rows: TimelineRows, peers: Sequence[OpsTimelinePeer]) -> list[OpsTimelinePeer]:
    """이 요청의 호출 로그가 닿은 앱만(설정 고정 목록 안에서)."""
    called = {row.target for row in rows.calls}
    return [peer for peer in peers if called.intersection(peer.targets)]


_PEER_ITEMS = TypeAdapter(list[TimelineItem])


async def _peer_timeline(
    peer: OpsTimelinePeer, request_id: str
) -> tuple[list[TimelineItem], OpsSourceStatus]:
    """다른 앱의 ``GET {ops}/timeline/{request_id}?local_only=true`` — 실패는 상태로만 돌려준다."""
    checked = datetime.now(UTC)
    headers = {
        **peer.extra_headers,
        peer.token_header: f"{peer.token_prefix}{peer.token.get_secret_value()}",
        "Accept": "application/json",
    }
    current = request_id_var.get()
    if current:
        headers["X-Request-ID"] = current
    url = f"{peer.ops_base_url}/timeline/{request_id}"
    try:
        async with outbound_async_client(
            target=peer.app,
            operation_of=lambda _request: "timeline",
            timeout=_PEER_TIMEOUT_SECONDS,
        ) as client:
            response = await bounded_request(
                client,
                "GET",
                url,
                params={"local_only": "true"},
                headers=headers,
                max_response_bytes=_PEER_MAX_RESPONSE_BYTES,
                total_timeout_seconds=_PEER_TIMEOUT_SECONDS,
            )
    except httpx.TimeoutException:
        return [], OpsSourceStatus(name=peer.app, status="unavailable", checked_at=checked,
                                reason="TIMEOUT")
    except httpx.HTTPError:
        return [], OpsSourceStatus(name=peer.app, status="unavailable", checked_at=checked,
                                reason="UNREACHABLE")
    if response.status_code != 200:
        return [], OpsSourceStatus(name=peer.app, status="unavailable", checked_at=checked,
                                reason="UPSTREAM_STATUS")
    try:
        payload = response.json()
        data = payload["data"]
        if not isinstance(data, dict) or data.get("request_id", request_id) != request_id:
            raise ValueError("요청 ID가 일치하지 않습니다.")
        items = _PEER_ITEMS.validate_python(data["items"])
    except (ValueError, KeyError, TypeError, ValidationError):
        return [], OpsSourceStatus(name=peer.app, status="unavailable", checked_at=checked,
                                reason="BAD_RESPONSE")
    # 항목의 앱 이름은 설정이 정한다(peer가 다른 앱을 사칭하지 못한다). summary는 한 번 더 가린다.
    return (
        [
            item.model_copy(
                update={
                    "app": peer.app,
                    "summary": redact_text(item.summary),
                    "ref": request_id if item.kind == "request" else item.ref,
                }
            )
            for item in items
        ],
        OpsSourceStatus(name=peer.app, status="ok", checked_at=checked),
    )


async def _merge_peers(
    peers: Sequence[OpsTimelinePeer], request_id: str
) -> tuple[list[TimelineItem], list[OpsSourceStatus]]:
    if not peers:
        return [], []
    tasks = [asyncio.create_task(_peer_timeline(peer, request_id)) for peer in peers]
    done, pending = await asyncio.wait(tasks, timeout=_TIMELINE_TOTAL_TIMEOUT_SECONDS)
    for task in pending:
        task.cancel()
    items: list[TimelineItem] = []
    sources: list[OpsSourceStatus] = []
    for peer, task in zip(peers, tasks, strict=True):
        if task in done and not task.cancelled() and task.exception() is None:
            peer_items, status = task.result()
            items.extend(peer_items)
            sources.append(status)
        else:
            sources.append(
                OpsSourceStatus(
                    name=peer.app,
                    status="unavailable",
                    checked_at=datetime.now(UTC),
                    reason="TIMEOUT" if task in pending else "UNREACHABLE",
                )
            )
    return items, sources


@router.get(
    "/timeline/{request_id}",
    response_model=OpsEnvelope[TimelineData],
    summary="요청 타임라인(앱 간 병합, 깊이 1)",
)
async def get_ops_timeline(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _principal: Annotated[OpsOperatorContext, Depends(_require_logs)],
    request_id: Annotated[str, Path(pattern=_REQUEST_ID_PATTERN)],
    local_only: Annotated[
        bool,
        Query(description="true면 이 앱의 기록만(다른 앱을 부르지 않는다 — 앱 간 병합의 깊이 1)."),
    ] = False,
) -> OpsEnvelope[TimelineData]:
    """``request_id`` 하나에 묶인 요청·호출·로그·동작을 시각순으로. 시계 차이는 보정하지 않는다."""
    started = time.monotonic()
    checked = datetime.now(UTC)
    rows = await timeline_rows(session, request_id, actor=record_owner(_principal))
    items = _local_items(rows)
    sources = [OpsSourceStatus(name=APP_NAME, status="ok", checked_at=checked)]
    if not local_only:
        peer_items, peer_sources = await _merge_peers(
            _peers_for(rows, _settings(request).ops_timeline_peers), request_id
        )
        items.extend(peer_items)
        sources.extend(peer_sources)
    items = merge_timeline(items, limit=_TIMELINE_MAX_ITEMS)
    return OpsEnvelope[TimelineData](
        data=TimelineData(request_id=request_id, items=items),
        meta=_ops_meta(request, started, sources=sources),
    )


# --- GET /ops/calls/* ---------------------------------------------------------


@router.get(
    "/calls/outbound",
    response_model=OpsEnvelope[OpsOutboundCallsData],
    summary="아웃바운드 호출 대상별 집계",
)
async def get_outbound_calls(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _principal: Annotated[OpsOperatorContext, Depends(_require_read)],
    window_hours: Annotated[int, Query(ge=1, le=720, description="집계 창(시간).")] = 24,
) -> OpsEnvelope[OpsOutboundCallsData]:
    started = time.monotonic()
    window_to = datetime.now(UTC)
    rows = await outbound_call_aggregates(session, hours=window_hours, until=window_to)
    targets = [
        OpsOutboundTargetStats(
            target=row.target,
            calls=row.calls,
            errors=row.errors,
            p95_ms=None if row.p95_ms is None else round(row.p95_ms),
            last_call_at=row.last_call_at,
        )
        for row in rows
    ]
    return OpsEnvelope[OpsOutboundCallsData](
        data=OpsOutboundCallsData(
            window_from=window_to - timedelta(hours=window_hours),
            window_to=window_to,
            targets=targets,
        ),
        meta=_ops_meta(request, started),
    )


@router.get(
    "/calls/inbound",
    response_model=OpsEnvelope[InboundRequestList],
    summary="인바운드 요청 기록(표본: 오류·느린 요청·쓰기 전부, 읽기 10%)",
)
async def get_inbound_calls(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _principal: Annotated[OpsOperatorContext, Depends(_require_read)],
    method: Annotated[str | None, Query(pattern=r"^[A-Za-z]{1,10}$")] = None,
    route: Annotated[
        str | None, Query(max_length=200, description="route template 부분 문자열.")
    ] = None,
    min_status: Annotated[int | None, Query(ge=100, le=599)] = None,
    request_id: Annotated[str | None, Query(pattern=_REQUEST_ID_PATTERN)] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
) -> OpsEnvelope[InboundRequestList]:
    """``ops.ops_request_log``를 최신순으로."""
    started = time.monotonic()
    filters = {
        "method": method.upper() if method else None,
        "route": route,
        "min_status": min_status,
        "request_id": request_id,
    }
    fingerprint = query_fingerprint("at_desc", filters)
    kind = "ops.calls.inbound"
    after = _decode_keyset(request, cursor, kind=kind, fingerprint=fingerprint)
    rows, has_more = await list_inbound_requests(
        session,
        method=method,
        route=route,
        min_status=min_status,
        request_id=request_id,
        after=after,
        page_size=page_size,
    )
    next_cursor = (
        _encode_keyset(
            request,
            kind=kind,
            fingerprint=fingerprint,
            at=rows[-1].at,
            key=rows[-1].request_log_id,
        )
        if has_more and rows
        else None
    )
    return OpsEnvelope[InboundRequestList](
        data=InboundRequestList(
            items=[
                InboundRequestItem(
                    request_log_id=row.request_log_id,
                    request_id=row.request_id,
                    at=row.at,
                    method=row.method,
                    route=row.route,
                    status=row.status,
                    duration_ms=row.duration_ms,
                    actor=(
                        shown_actor(_principal, row.actor)
                        if can_read_audit(_principal.scopes) else None
                    ),
                    client=row.client,
                    bytes_out=row.bytes_out,
                    error_code=row.error_code,
                )
                for row in rows
            ]
        ),
        meta=_ops_meta(
            request, started, page=OpsPageMeta(page_size=page_size, next_cursor=next_cursor)
        ),
    )


@router.get(
    "/calls/{call_id}",
    response_model=OpsEnvelope[OpsCallRecord],
    summary="아웃바운드 호출 한 건(가린 URL·상태·시간)",
)
async def get_call_detail(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _principal: Annotated[OpsOperatorContext, Depends(_require_logs)],
    call_id: Annotated[str, Path(pattern=_CALL_ID_PATTERN)],
) -> OpsEnvelope[OpsCallRecord]:
    """호출 로그 한 건. 본문은 저장하지 않는다(설계 §9.4) — URL은 저장 전에 가렸다."""
    started = time.monotonic()
    row = await get_call(session, call_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "CALL_NOT_FOUND", "message": "호출 기록이 없습니다.", "details": {}},
        )
    return OpsEnvelope[OpsCallRecord](
        data=OpsCallRecord(
            call_id=row.call_id,
            direction=row.direction,
            request_id=row.request_id,
            run_id=row.run_id,
            step_key=row.step_key,
            target=row.target,
            operation=row.operation,
            method=row.method,
            url=redact_text(row.url),
            status=row.status,
            result_code=row.result_code,
            duration_ms=row.duration_ms,
            bytes_in=row.bytes_in,
            attempt=row.attempt,
            error_class=row.error_class,
            started_at=row.started_at,
            ended_at=row.ended_at,
        ),
        meta=_ops_meta(request, started),
    )


# --- deprecated 별칭(PinVi 이전 전까지) ---------------------------------------------

LegacyLogLevel = Literal["debug", "info", "warning", "error", "critical"]


class SystemLogRecord(_Model):
    """옛 ``GET /v1/ops/system-logs`` 항목 모양(``ops.ops_log``에서 만든다). ``source`` = logger."""

    log_id: str
    level: str
    source: str
    event: str
    message: str
    detail: dict[str, Any]
    request_id: str | None = None
    created_at: datetime


class SystemLogsListData(_Model):
    items: list[SystemLogRecord]


class SystemLogsResponse(_Model):
    data: SystemLogsListData
    meta: Meta


class ApiCallLogRecord(_Model):
    """옛 ``GET /v1/ops/api-call-logs`` 항목 모양(``ops.ops_request_log``에서 만든다)."""

    log_id: str
    method: str
    path: str
    status_code: int
    duration_ms: int
    request_id: str | None = None
    error_code: str | None = None
    created_at: datetime


class ApiCallLogsListData(_Model):
    items: list[ApiCallLogRecord]


class ApiCallLogsResponse(_Model):
    data: ApiCallLogsListData
    meta: Meta


@router.get(
    "/system-logs",
    response_model=SystemLogsResponse,
    deprecated=True,
    summary="[deprecated] 옛 system log 목록 — `GET /v1/ops/logs?source=system`로 옮긴다",
)
async def get_system_logs(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _principal: Annotated[OpsOperatorContext, Depends(_require_logs)],
    level: Annotated[LegacyLogLevel | None, Query()] = None,
    source: Annotated[str | None, Query(max_length=200)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    request_id: Annotated[str | None, Query(pattern=_REQUEST_ID_PATTERN)] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
) -> SystemLogsResponse:
    """PinVi 관리자 화면 호환 별칭. ``source``는 logger(``kortravelmap.<source>`` 또는 그대로)다."""
    started = time.perf_counter()
    exact: LogLevel | None = level.upper() if level else None  # type: ignore[assignment]
    loggers = [source, f"kortravelmap.{source}"] if source else None
    filters = {"level": exact, "source": source, "q": q, "request_id": request_id}
    fingerprint = query_fingerprint("at_desc", filters)
    kind = "ops.system_logs_alias"
    after = _decode_keyset(request, cursor, kind=kind, fingerprint=fingerprint)
    rows, has_more = await list_ops_logs(
        session,
        source="system",
        exact_level=exact,
        loggers=loggers,
        q=q,
        request_id=request_id,
        after=after,
        page_size=page_size,
    )
    next_cursor = (
        _encode_keyset(
            request, kind=kind, fingerprint=fingerprint, at=rows[-1].at, key=rows[-1].log_id
        )
        if has_more and rows
        else None
    )
    items = [
        SystemLogRecord(
            log_id=row.log_id,
            level=row.level.lower(),
            source=row.logger.removeprefix("kortravelmap."),
            event=row.event or "",
            message=redact_text(row.message),
            detail=_log_detail(row, _principal),
            request_id=row.request_id,
            created_at=row.at,
        )
        for row in rows
    ]
    return SystemLogsResponse(
        data=SystemLogsListData(items=items),
        meta=make_meta(request, started_at=started, page_size=page_size, next_cursor=next_cursor),
    )


@router.get(
    "/api-call-logs",
    response_model=ApiCallLogsResponse,
    deprecated=True,
    summary="[deprecated] 옛 API 호출 로그 — `GET /v1/ops/calls/inbound`로 옮긴다",
)
async def get_api_call_logs(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _principal: Annotated[OpsOperatorContext, Depends(_require_read)],
    method: Annotated[str | None, Query(pattern=r"^[A-Za-z]{1,10}$")] = None,
    min_status: Annotated[int | None, Query(ge=100, le=599)] = None,
    path: Annotated[str | None, Query(max_length=200)] = None,
    request_id: Annotated[str | None, Query(pattern=_REQUEST_ID_PATTERN)] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
) -> ApiCallLogsResponse:
    """PinVi 관리자 화면 호환 별칭. ``path``는 route template 부분 문자열이다."""
    started = time.perf_counter()
    filters = {
        "method": method.upper() if method else None,
        "route": path,
        "min_status": min_status,
        "request_id": request_id,
    }
    fingerprint = query_fingerprint("at_desc", filters)
    kind = "ops.api_call_logs_alias"
    after = _decode_keyset(request, cursor, kind=kind, fingerprint=fingerprint)
    rows, has_more = await list_inbound_requests(
        session,
        method=method,
        route=path,
        min_status=min_status,
        request_id=request_id,
        after=after,
        page_size=page_size,
    )
    next_cursor = (
        _encode_keyset(
            request,
            kind=kind,
            fingerprint=fingerprint,
            at=rows[-1].at,
            key=rows[-1].request_log_id,
        )
        if has_more and rows
        else None
    )
    items = [
        ApiCallLogRecord(
            log_id=row.request_log_id,
            method=row.method,
            path=row.route,
            status_code=row.status,
            duration_ms=row.duration_ms,
            request_id=row.request_id,
            error_code=row.error_code,
            created_at=row.at,
        )
        for row in rows
    ]
    return ApiCallLogsResponse(
        data=ApiCallLogsListData(items=items),
        meta=make_meta(request, started_at=started, page_size=page_size, next_cursor=next_cursor),
    )
