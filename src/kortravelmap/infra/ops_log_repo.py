"""``kortravelmap.infra.ops_log_repo`` — 운영 저장 레코드(common ops console §9.2) 쓰기·조회.

475가 만든 common 표 넷을 다룬다.

- ``ops.ops_log`` — system 로그. 대부분은 API의 common ``OpsLogHandler``(WARNING 이상, 손실 허용
  배치)가 쓴다. 이 모듈의 :func:`record_ops_log`는 **도메인 변경과 같은 transaction**에 남아야 하는
  운영 로그 (취소 감사·feature operation 불변식·reconcile 멈춤 알림)를 쓴다 — 옛 ``ops.system_log``
  writer(``record_system_log``)의 후속이다. 같은 transaction에서 원장 ``log.tail`` 이벤트를
  낸다(§6.2).
- ``ops.ops_request_log``·``ops.ops_call_log``·``ops.ops_action`` — 읽기만(쓰기는 common 미들웨어·
  호출 로그 sink·동작 처리기).

가림(§10): 저장 전에 common ``kortravelcommon.ops.redaction``으로 message·detail을 가린다. common은
API·Dagster 패키지의 의존이고 이 core 패키지의 의존이 아니다 — 이 함수를 부르는
프로세스(API·Dagster)에만 있다. 그래서 import는 호출 시점에 하고, 없으면 **쓰지 않고
실패한다**(가리지 않은 원문을 저장하지 않는다). ``geocoding``의 httpx와 같은 "호출 프로세스가 주는
런타임 의존" 관례다.

cursor 서명(S3)은 API 층(common ``CursorCodec``)이 한다. 여기서는 keyset 값 ``(at, id)``만 받는다.
SQL은 raw text다(ADR-004). commit은 호출자 책임.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import text

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "LOG_LEVELS",
    "LogLevel",
    "LogSource",
    "OpsActionRow",
    "OpsCallRow",
    "OpsLogRow",
    "OpsRequestRow",
    "OutboundAggregateRow",
    "TimelineRows",
    "count_ops_logs",
    "get_call",
    "levels_at_or_above",
    "list_inbound_requests",
    "list_ops_logs",
    "outbound_call_aggregates",
    "record_ops_log",
    "timeline_rows",
]

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogSource = Literal["system", "request", "audit"]

#: 다섯 단계(설계 §2.2) — 낮은 것부터.
LOG_LEVELS: Final[tuple[LogLevel, ...]] = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_EVENT_PATTERN: Final = re.compile(r"\A[a-z0-9_.]{1,64}\Z")
_LOGGER_PATTERN: Final = re.compile(r"\A[A-Za-z0-9_.:-]{1,200}\Z")
_MAX_MESSAGE_BYTES: Final[int] = 2048
_MAX_PAGE_SIZE: Final[int] = 200
#: 타임라인 원천 하나당 최대 행 수 — 요청 하나의 기록은 보통 수십 행이다.
TIMELINE_SOURCE_LIMIT: Final[int] = 500
#: 느린 요청(설계 §9.2 표본 기준과 같다)은 상태가 2xx여도 WARNING으로 보인다.
_SLOW_REQUEST_MS: Final[int] = 1000


def levels_at_or_above(min_level: LogLevel | None) -> list[str] | None:
    """``min_level`` 이상인 수준 목록(없으면 ``None`` — 거르지 않음)."""
    if min_level is None:
        return None
    return list(LOG_LEVELS[LOG_LEVELS.index(min_level) :])


def _like(q: str | None) -> str | None:
    """``ILIKE … ESCAPE '\\'``용 부분 문자열 — ``%``·``_``·``\\``는 글자 그대로 찾는다."""
    if q is None or q == "":
        return None
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _limit(page_size: int) -> int:
    return max(1, min(int(page_size), _MAX_PAGE_SIZE))


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if value else {}


def _cut_utf8(value: str, limit: int = _MAX_MESSAGE_BYTES) -> str:
    raw = value.encode("utf-8")
    if len(raw) <= limit:
        return value
    return raw[:limit].decode("utf-8", errors="ignore")


# --- 쓰기 ---------------------------------------------------------------------

_INSERT_OPS_LOG_SQL: Final[str] = """
INSERT INTO ops.ops_log (
    log_id, at, level, logger, event, message, request_id, run_id, actor, detail
) VALUES (
    :log_id, :at, :level, :logger, :event, :message,
    :request_id, :run_id, :actor, CAST(:detail AS jsonb)
)
"""

_EMIT_LOG_TAIL_SQL: Final[str] = (
    "SELECT ops.emit_event('log.tail', :key, 'log.line', CAST(:data AS jsonb))"
)


def _redactors() -> tuple[Any, Any]:
    """common 가림 함수 둘. 없으면 ``RuntimeError`` — 원문을 저장하지 않는다."""
    try:
        from kortravelcommon.ops.redaction import redact_text, redact_value
    except ImportError as exc:  # pragma: no cover - API·Dagster 이미지에는 언제나 있다
        raise RuntimeError(
            "record_ops_log requires kor-travel-common[ops] (redaction) in this process"
        ) from exc
    return redact_text, redact_value


def _context_correlation() -> tuple[str | None, str | None]:
    """common 상관 키 contextvar(요청 ID·run ID). common이 없으면 둘 다 ``None``."""
    try:
        from kortravelcommon.ops.context import request_id_var, run_id_var
    except ImportError:  # pragma: no cover
        return None, None
    return request_id_var.get(), run_id_var.get()


async def record_ops_log(
    session: AsyncSession,
    *,
    level: LogLevel,
    logger: str,
    event: str,
    message: str,
    detail: Mapping[str, Any] | None = None,
    request_id: str | None = None,
    run_id: str | None = None,
    actor: str | None = None,
) -> str:
    """운영 로그 한 행 + 원장 ``log.tail`` 이벤트를 **호출자의 transaction**에 쓴다. ``log_id``를
    돌려준다.

    transaction이 되돌려지면 행과 이벤트가 함께 사라진다(되돌려진 사건을 로그가 주장하지 않는다).
    ``request_id``·``run_id``를 주지 않으면 common contextvar(요청 미들웨어·Dagster 자원이 설정)에서
    읽는다. message·detail은 저장 전에 가리고 message는 2 KiB로 자른다(설계 §10).
    """
    if level not in LOG_LEVELS:
        raise ValueError(f"level must be one of {list(LOG_LEVELS)}")
    if _EVENT_PATTERN.fullmatch(event) is None:
        raise ValueError("event must match ^[a-z0-9_.]{1,64}$")
    if _LOGGER_PATTERN.fullmatch(logger) is None:
        raise ValueError("logger must be a dotted identifier of at most 200 characters")
    redact_text, redact_value = _redactors()
    context_request_id, context_run_id = _context_correlation()
    log_id = "l_" + uuid.uuid4().hex
    now = datetime.now(UTC)
    now = now.replace(microsecond=now.microsecond // 1000 * 1000)
    at = now.isoformat(timespec="milliseconds")
    safe_message = _cut_utf8(redact_text(message))
    safe_detail = redact_value(dict(detail) if detail else {})
    row = {
        "log_id": log_id,
        "at": now,
        "level": level,
        "logger": logger,
        "event": event,
        "message": safe_message,
        "request_id": request_id if request_id is not None else context_request_id,
        "run_id": run_id if run_id is not None else context_run_id,
        "actor": actor[:200] if actor else None,
        "detail": json.dumps(safe_detail, ensure_ascii=False, separators=(",", ":"), default=str),
    }
    await session.execute(text(_INSERT_OPS_LOG_SQL), row)
    tail = {
        "log_id": log_id,
        "source": "system",
        "level": level,
        "at": at,
        "logger": logger,
        "event": event,
        "message": safe_message,
        "request_id": row["request_id"],
        "run_id": row["run_id"],
    }
    await session.execute(
        text(_EMIT_LOG_TAIL_SQL),
        {"key": log_id, "data": json.dumps(tail, ensure_ascii=False, separators=(",", ":"))},
    )
    return log_id


# --- 조회: 로그 ----------------------------------------------------------------


@dataclass(frozen=True)
class OpsLogRow:
    """``GET /v1/ops/logs`` 한 줄(원천 셋을 같은 모양으로 — 설계 §4.8)."""

    log_id: str
    source: LogSource
    level: str
    at: datetime
    logger: str
    event: str | None
    message: str
    request_id: str | None
    run_id: str | None
    actor: str | None
    detail: dict[str, Any]


_SYSTEM_SELECT: Final[str] = """
SELECT log_id, level, at, logger, event, message, request_id, run_id, actor, detail
FROM ops.ops_log
WHERE (CAST(:levels AS text[]) IS NULL OR level = ANY(CAST(:levels AS text[])))
  AND (CAST(:loggers AS text[]) IS NULL OR logger = ANY(CAST(:loggers AS text[])))
  AND (CAST(:q_like AS text) IS NULL
       OR message ILIKE CAST(:q_like AS text) ESCAPE '\\'
       OR event ILIKE CAST(:q_like AS text) ESCAPE '\\'
       OR logger ILIKE CAST(:q_like AS text) ESCAPE '\\')
  AND (CAST(:request_id AS text) IS NULL OR request_id = CAST(:request_id AS text))
  AND (CAST(:run_id AS text) IS NULL OR run_id = CAST(:run_id AS text))
"""

_REQUEST_LEVEL_SQL: Final[str] = (
    "CASE WHEN status >= 500 THEN 'ERROR' "
    f"WHEN status >= 400 OR duration_ms >= {_SLOW_REQUEST_MS} THEN 'WARNING' ELSE 'INFO' END"
)

_REQUEST_SELECT: Final[str] = f"""
SELECT request_log_id AS log_id, {_REQUEST_LEVEL_SQL} AS level, at,
       'http' AS logger, error_code AS event,
       method || ' ' || route || ' ' || status::text || ' (' || duration_ms::text || 'ms)'
           AS message,
       request_id, NULL::text AS run_id, actor,
       jsonb_build_object('method', method, 'route', route, 'status', status,
                          'duration_ms', duration_ms, 'bytes_out', bytes_out,
                          'client', client) AS detail
FROM ops.ops_request_log
WHERE (CAST(:levels AS text[]) IS NULL OR {_REQUEST_LEVEL_SQL} = ANY(CAST(:levels AS text[])))
  AND (CAST(:q_like AS text) IS NULL
       OR route ILIKE CAST(:q_like AS text) ESCAPE '\\'
       OR error_code ILIKE CAST(:q_like AS text) ESCAPE '\\'
       OR method ILIKE CAST(:q_like AS text) ESCAPE '\\')
  AND (CAST(:request_id AS text) IS NULL OR request_id = CAST(:request_id AS text))
  AND CAST(:run_id AS text) IS NULL
  AND (CAST(:loggers AS text[]) IS NULL OR 'http' = ANY(CAST(:loggers AS text[])))
"""

#: 처리할 시간이 지난 동작. 공용 동작 이력(``action_record_model``)처럼 결과를 모르는 동작으로 보인다.
_ACTION_LOST_SQL: Final[str] = "(state = 'in_progress' AND lease_until < now())"
_ACTION_STATE_SQL: Final[str] = f"CASE WHEN {_ACTION_LOST_SQL} THEN 'done' ELSE state END"
_ACTION_RESULT_SQL: Final[str] = f"CASE WHEN {_ACTION_LOST_SQL} THEN 'unknown' ELSE result END"

_AUDIT_LEVEL_SQL: Final[str] = (
    f"CASE WHEN {_ACTION_RESULT_SQL} IN ('blocked', 'unknown') THEN 'WARNING' ELSE 'INFO' END"
)

_AUDIT_SELECT: Final[str] = f"""
SELECT 'a_' || id::text AS log_id, {_AUDIT_LEVEL_SQL} AS level, created_at AS at,
       'ops.action' AS logger, action AS event,
       action || ' ' || target_kind || ':' || target_id || ' → '
           || COALESCE({_ACTION_RESULT_SQL}, state) || COALESCE(' — ' || reason, '') AS message,
       CASE WHEN recovered_request_id = CAST(:request_id AS text)
            THEN recovered_request_id ELSE request_id END AS request_id,
       NULL::text AS run_id, actor,
       jsonb_build_object('action_id', action_id, 'tier', tier,
                          'state', {_ACTION_STATE_SQL}, 'result', {_ACTION_RESULT_SQL},
                          'reason_code', reason_code,
                          'http_status', http_status, 'dry_run', dry_run,
                          'attempt', attempt) AS detail
FROM ops.ops_action
WHERE (CAST(:actor AS text) IS NULL OR actor = CAST(:actor AS text))
  AND (CAST(:levels AS text[]) IS NULL OR {_AUDIT_LEVEL_SQL} = ANY(CAST(:levels AS text[])))
  AND (CAST(:q_like AS text) IS NULL
       OR action ILIKE CAST(:q_like AS text) ESCAPE '\\'
       OR target_id ILIKE CAST(:q_like AS text) ESCAPE '\\'
       OR reason ILIKE CAST(:q_like AS text) ESCAPE '\\')
  AND (CAST(:request_id AS text) IS NULL
       OR request_id = CAST(:request_id AS text)
       OR recovered_request_id = CAST(:request_id AS text))
  AND CAST(:run_id AS text) IS NULL
  AND (CAST(:loggers AS text[]) IS NULL OR 'ops.action' = ANY(CAST(:loggers AS text[])))
"""

#: 원천 → (SELECT, 시각 열, keyset 열). keyset은 ``(시각, id) < (cursor)`` 내림차순.
_LOG_SOURCES: Final[dict[str, tuple[str, str, str]]] = {
    "system": (_SYSTEM_SELECT, "at", "log_id"),
    "request": (_REQUEST_SELECT, "at", "request_log_id"),
    "audit": (_AUDIT_SELECT, "created_at", "'a_' || id::text"),
}


def _log_params(
    *,
    min_level: LogLevel | None,
    exact_level: LogLevel | None,
    loggers: Sequence[str] | None,
    q: str | None,
    request_id: str | None,
    run_id: str | None,
    actor: str | None,
) -> dict[str, Any]:
    return {
        "actor": actor,
        "levels": [exact_level] if exact_level is not None else levels_at_or_above(min_level),
        "loggers": list(loggers) if loggers else None,
        "q_like": _like(q),
        "request_id": request_id,
        "run_id": run_id,
    }


def _row_to_log(source: LogSource, row: Any) -> OpsLogRow:
    return OpsLogRow(
        log_id=str(row.log_id),
        source=source,
        level=str(row.level),
        at=row.at,
        logger=str(row.logger),
        event=row.event,
        message=str(row.message),
        request_id=row.request_id,
        run_id=row.run_id,
        actor=row.actor,
        detail=_json_dict(row.detail),
    )


async def list_ops_logs(
    session: AsyncSession,
    *,
    source: LogSource,
    min_level: LogLevel | None = None,
    q: str | None = None,
    request_id: str | None = None,
    run_id: str | None = None,
    actor: str | None = None,
    after: tuple[datetime, str] | None = None,
    page_size: int = 50,
    exact_level: LogLevel | None = None,
    loggers: Sequence[str] | None = None,
) -> tuple[list[OpsLogRow], bool]:
    """한 원천의 로그를 ``(at DESC, id DESC)``로. ``(행, 다음 페이지 있음)``.

    ``request_id``는 **서버 쪽 등호 필터**다(PinVi가 보낸 요청 ID로 Map 기록을 찾는다). ``q``는
    message와 event·logger(요청 원천은 route·error_code·method, 감사 원천은 action·target·reason)를
    함께 찾는다. ``actor``는 감사 원천만 거른다(없으면 모든 계정).
    """
    select_sql, at_column, key_column = _LOG_SOURCES[source]
    limit = _limit(page_size)
    params = _log_params(
        min_level=min_level,
        exact_level=exact_level,
        loggers=loggers,
        q=q,
        request_id=request_id,
        run_id=run_id,
        actor=actor,
    )
    from kortravelcommon.ops.log_query import read_log_rows

    rows, more = await read_log_rows(
        session, select_sql, params, at_column=at_column, key_column=key_column,
        after=after, page_size=limit,
    )
    return [_row_to_log(source, row) for row in rows], more


async def count_ops_logs(
    session: AsyncSession,
    *,
    source: LogSource,
    min_level: LogLevel | None = None,
    q: str | None = None,
    request_id: str | None = None,
    run_id: str | None = None,
    actor: str | None = None,
) -> int:
    """``include_total=true``일 때만 부른다(cursor와 무관한 전체 건수)."""
    select_sql, _at, _key = _LOG_SOURCES[source]
    params = _log_params(
        min_level=min_level,
        exact_level=None,
        loggers=None,
        q=q,
        request_id=request_id,
        run_id=run_id,
        actor=actor,
    )
    count = await session.scalar(text(f"SELECT count(*) FROM ({select_sql}) AS filtered"), params)
    return int(count or 0)


# --- 조회: 호출·요청 --------------------------------------------------------------


@dataclass(frozen=True)
class OpsCallRow:
    """``ops.ops_call_log`` 한 행(common ``CallRecord`` 모양)."""

    call_id: str
    direction: str
    request_id: str | None
    run_id: str | None
    step_key: str | None
    target: str
    operation: str | None
    method: str
    url: str
    status: int | None
    result_code: str | None
    duration_ms: int
    bytes_in: int | None
    attempt: int
    error_class: str | None
    started_at: datetime
    ended_at: datetime


@dataclass(frozen=True)
class OpsRequestRow:
    """``ops.ops_request_log`` 한 행."""

    request_log_id: str
    request_id: str
    at: datetime
    method: str
    route: str
    status: int
    duration_ms: int
    actor: str | None
    client: str | None
    bytes_out: int | None
    error_code: str | None


@dataclass(frozen=True)
class OpsActionRow:
    """``ops.ops_action`` 한 행(타임라인에 필요한 열만)."""

    id: int
    action_id: str
    action: str
    target_kind: str
    target_id: str
    actor: str
    state: str
    result: str | None
    reason_code: str | None
    request_id: str | None
    created_at: datetime


_CALL_COLUMNS: Final[str] = (
    "call_id, direction, request_id, run_id, step_key, target, operation, method, url, status, "
    "result_code, duration_ms, bytes_in, attempt, error_class, started_at, ended_at"
)
_REQUEST_COLUMNS: Final[str] = (
    "request_log_id, request_id, at, method, route, status, duration_ms, actor, client, "
    "bytes_out, error_code"
)
_ACTION_COLUMNS: Final[str] = (
    "id, action_id::text AS action_id, action, target_kind, target_id, actor, "
    f"{_ACTION_STATE_SQL} AS state, {_ACTION_RESULT_SQL} AS result, "
    "reason_code, request_id, created_at"
)


def _row_to_call(row: Any) -> OpsCallRow:
    return OpsCallRow(
        call_id=str(row.call_id),
        direction=str(row.direction),
        request_id=row.request_id,
        run_id=row.run_id,
        step_key=row.step_key,
        target=str(row.target),
        operation=row.operation,
        method=str(row.method),
        url=str(row.url),
        status=None if row.status is None else int(row.status),
        result_code=row.result_code,
        duration_ms=int(row.duration_ms),
        bytes_in=None if row.bytes_in is None else int(row.bytes_in),
        attempt=int(row.attempt),
        error_class=row.error_class,
        started_at=row.started_at,
        ended_at=row.ended_at,
    )


def _row_to_request(row: Any) -> OpsRequestRow:
    return OpsRequestRow(
        request_log_id=str(row.request_log_id),
        request_id=str(row.request_id),
        at=row.at,
        method=str(row.method),
        route=str(row.route),
        status=int(row.status),
        duration_ms=int(row.duration_ms),
        actor=row.actor,
        client=row.client,
        bytes_out=None if row.bytes_out is None else int(row.bytes_out),
        error_code=row.error_code,
    )


def _row_to_action(row: Any) -> OpsActionRow:
    return OpsActionRow(
        id=int(row.id),
        action_id=str(row.action_id),
        action=str(row.action),
        target_kind=str(row.target_kind),
        target_id=str(row.target_id),
        actor=str(row.actor),
        state=str(row.state),
        result=row.result,
        reason_code=row.reason_code,
        request_id=row.request_id,
        created_at=row.created_at,
    )


async def get_call(session: AsyncSession, call_id: str) -> OpsCallRow | None:
    """호출 한 건(없으면 ``None``)."""
    row = (
        await session.execute(
            text(f"SELECT {_CALL_COLUMNS} FROM ops.ops_call_log WHERE call_id = :call_id"),
            {"call_id": call_id},
        )
    ).one_or_none()
    return None if row is None else _row_to_call(row)


async def list_inbound_requests(
    session: AsyncSession,
    *,
    method: str | None = None,
    route: str | None = None,
    min_status: int | None = None,
    request_id: str | None = None,
    after: tuple[datetime, str] | None = None,
    page_size: int = 50,
) -> tuple[list[OpsRequestRow], bool]:
    """인바운드 요청 기록(표본, 설계 §9.2)을 ``(at DESC, request_log_id DESC)``로."""
    limit = _limit(page_size)
    params: dict[str, Any] = {
        "method": method.upper() if method else None,
        "route_like": _like(route),
        "min_status": min_status,
        "request_id": request_id,
        "limit": limit + 1,
    }
    keyset = ""
    if after is not None:
        keyset = (
            " AND (at, request_log_id) < "
            "(CAST(:after_at AS timestamptz), CAST(:after_key AS text))"
        )
        params["after_at"] = after[0]
        params["after_key"] = after[1]
    sql = f"""
SELECT {_REQUEST_COLUMNS} FROM ops.ops_request_log
WHERE (CAST(:method AS text) IS NULL OR method = CAST(:method AS text))
  AND (CAST(:route_like AS text) IS NULL OR route ILIKE CAST(:route_like AS text) ESCAPE '\\')
  AND (CAST(:min_status AS integer) IS NULL OR status >= CAST(:min_status AS integer))
  AND (CAST(:request_id AS text) IS NULL OR request_id = CAST(:request_id AS text)){keyset}
ORDER BY at DESC, request_log_id DESC
LIMIT :limit
"""
    rows = (await session.execute(text(sql), params)).all()
    return [_row_to_request(row) for row in rows[:limit]], len(rows) > limit


@dataclass(frozen=True)
class OutboundAggregateRow:
    """target 하나의 창 집계(``GET /v1/ops/calls/outbound``)."""

    target: str
    calls: int
    errors: int
    client_errors: int
    p95_ms: float | None
    last_call_at: datetime | None
    last_error_at: datetime | None
    last_error_status: int | None
    last_error_class: str | None
    last_error_operation: str | None


#: 오류 = 응답 없는 실패(``error_class``)와 5xx. 4xx는 ``client_errors``로 따로 센다 — 공공 API의
#: 4xx는 호출자 질의 문제라 상위 장애와 섞지 않는다.
_OUTBOUND_AGGREGATE_SQL: Final[str] = """
WITH windowed AS (
    SELECT target, operation, status, error_class, duration_ms, started_at
    FROM ops.ops_call_log
    WHERE direction = 'outbound'
      AND started_at >= COALESCE(CAST(:until AS timestamptz), now())
                        - make_interval(hours => CAST(:hours AS integer))
      AND started_at < COALESCE(CAST(:until AS timestamptz), now())
), totals AS (
    SELECT target,
           count(*) AS calls,
           count(*) FILTER (WHERE error_class IS NOT NULL OR status >= 500) AS errors,
           count(*) FILTER (WHERE error_class IS NULL AND status BETWEEN 400 AND 499)
               AS client_errors,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms,
           max(started_at) AS last_call_at
    FROM windowed
    GROUP BY target
), last_errors AS (
    SELECT DISTINCT ON (target)
           target, started_at AS last_error_at, status AS last_error_status,
           error_class AS last_error_class, operation AS last_error_operation
    FROM windowed
    WHERE error_class IS NOT NULL OR status >= 500
    ORDER BY target, started_at DESC
)
SELECT totals.target, totals.calls, totals.errors, totals.client_errors, totals.p95_ms,
       totals.last_call_at, last_errors.last_error_at, last_errors.last_error_status,
       last_errors.last_error_class, last_errors.last_error_operation
FROM totals
LEFT JOIN last_errors USING (target)
ORDER BY totals.target
"""


async def outbound_call_aggregates(
    session: AsyncSession, *, hours: int, until: datetime | None = None
) -> list[OutboundAggregateRow]:
    """최근 ``hours`` 시간 아웃바운드 호출의 target별 집계."""
    rows = (
        await session.execute(text(_OUTBOUND_AGGREGATE_SQL), {"hours": int(hours), "until": until})
    ).all()
    return [
        OutboundAggregateRow(
            target=str(row.target),
            calls=int(row.calls),
            errors=int(row.errors),
            client_errors=int(row.client_errors),
            p95_ms=None if row.p95_ms is None else float(row.p95_ms),
            last_call_at=row.last_call_at,
            last_error_at=row.last_error_at,
            last_error_status=None if row.last_error_status is None else int(row.last_error_status),
            last_error_class=row.last_error_class,
            last_error_operation=row.last_error_operation,
        )
        for row in rows
    ]


# --- 조회: 타임라인 ------------------------------------------------------------


@dataclass(frozen=True)
class TimelineRows:
    """요청 ID 하나에 묶인 이 앱의 기록 넷(설계 §9.3 1단계)."""

    requests: Sequence[OpsRequestRow]
    calls: Sequence[OpsCallRow]
    logs: Sequence[OpsLogRow]
    actions: Sequence[OpsActionRow]


async def timeline_rows(
    session: AsyncSession,
    request_id: str,
    *,
    actor: str | None = None,
    limit: int = TIMELINE_SOURCE_LIMIT,
) -> TimelineRows:
    """``request_id``로 네 표를 읽는다(각 표의 ``request_id`` 색인, 원천당 ``limit``행).

    ``actor``를 주면 그 계정의 동작만 읽는다.
    """
    params: dict[str, Any] = {"request_id": request_id, "limit": limit}
    requests = (
        await session.execute(
            text(
                f"SELECT {_REQUEST_COLUMNS} FROM ops.ops_request_log "
                "WHERE request_id = :request_id ORDER BY at LIMIT :limit"
            ),
            params,
        )
    ).all()
    calls = (
        await session.execute(
            text(
                f"SELECT {_CALL_COLUMNS} FROM ops.ops_call_log "
                "WHERE request_id = :request_id ORDER BY started_at LIMIT :limit"
            ),
            params,
        )
    ).all()
    logs = (
        await session.execute(
            text(
                "SELECT log_id, level, at, logger, event, message, request_id, run_id, actor, "
                "detail FROM ops.ops_log WHERE request_id = :request_id ORDER BY at LIMIT :limit"
            ),
            params,
        )
    ).all()
    actions = (
        await session.execute(
            text(
                f"SELECT {_ACTION_COLUMNS} FROM ops.ops_action "
                "WHERE (request_id = :request_id OR recovered_request_id = :request_id) "
                "AND (CAST(:actor AS text) IS NULL OR actor = CAST(:actor AS text)) "
                "ORDER BY created_at LIMIT :limit"
            ),
            {**params, "actor": actor},
        )
    ).all()
    return TimelineRows(
        requests=[_row_to_request(row) for row in requests],
        calls=[_row_to_call(row) for row in calls],
        logs=[_row_to_log("system", row) for row in logs],
        actions=[_row_to_action(row) for row in actions],
    )
