"""run 종료 기록·실패 서명·경보 전달(설계 §6.1 산출·§8) — 브리지 콜백과 동작이 쓰는 저장 규칙.

이 모듈은 브리지 leader의 **fenced transaction 안**에서 도는 함수(:func:`record_run_finished`)와
commit 뒤 경보 전송(:class:`AlertDispatcher`)을 둔다. 저장 표는 alembic 476이다.

서명(§8). common ``failure_components``·``classify_signature``를 그대로 쓴다. 앱 frame 접두는
``kortravelmap``이다. 구성 요소의 원천은 :mod:`kortravelmap.api.ops_dagster` 확장 문서가 관찰한 실패
이벤트(step 실패 우선)와 run tag ``dagster/failure_reason``이다.

- ``infra:<reason>`` — worker·launch 장애(``START_TIMEOUT``·``UNEXPECTED_TERMINATION``·
  ``RUN_WORKER_RESTART``). job과 무관하게 한 서명으로 묶는다.
- ``CANCELED:max_runtime:<job>`` — Dagster run monitoring이 ``max_runtime``을 넘긴 run을 취소 중으로
  바꾼 뒤 ``FAILURE``로 닫는다(Dagster 1.13 ``run_monitoring``: "Exceeded maximum runtime"). 그
  표지를 이벤트에서 보면 이 서명이다(기본으로 보이고 경보도 간다).
- ``CANCELED:manual:<job>`` — ``CANCELED`` run(사람·동작이 취소). 기록만 하고 경보는 없다.
- 그 밖 ``v1:<sha256 12자>``. ``sqlstate``·``upstream``은 아직 원천이 없어 ""다
  (Map 호출 로그 P1 뒤).

경보 규칙(§8). :func:`decide_alert`가 순수 함수로 정한다.

- 새 서명 → 보낸다. ``resolved``(같은 job의 뒤 성공) 뒤 재발 → 다시 연다·보낸다. 음소거가 끝난 뒤
  재발 → 다시 연다·보낸다. 위 셋은 같은 서명 1시간에 1회로 묶는다(묶인 재발은 전달 행 없이 횟수만).
- ``acked``·음소거 중·``open`` 재발 → 보내지 않고 횟수만 센다.
- ``infra``는 job과 무관해 성공으로 ``resolved``가 되지 않으므로, 열린 채 재발하면 24시간에 한 번만
  다시 알린다(경보 등급을 낮춘 형태).
- ``canceled_manual``은 보내지 않는다.

전달(§6.1). 경보 대상이면 같은 fenced transaction에서 ``ops_alert_delivery``에 ``pending``을 넣는다
(비밀 없는 배포는 ``disabled``). commit 뒤 :class:`AlertDispatcher`가 행을 **선점**(attempts+1,
``next_attempt_at`` 전진)하고 보낸 뒤 ``sent``/``failed``로 바꾼다. leader sweeper가 5분 넘은
``pending``과 ``next_attempt_at``이 온 ``failed``를 지수 backoff(5분→최대 1시간)로 다시 보내고
5회째 실패면 멈춘다. 전송과 상태 갱신 사이에 죽으면 한 번 더 갈 수 있다(at-least-once).

원장 이벤트 ``failure.signature``의 ``data``에는 식별자·상태·분류 코드만 둔다(자유 텍스트 없음,
§10).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal

import httpx
from kortravelcommon.http import bounded_request
from kortravelcommon.ops.events import emit_event
from kortravelcommon.ops.models import to_kst_iso
from kortravelcommon.ops.redaction import redact_text
from kortravelcommon.ops.signature import (
    TRANSIENT_RUN_REASONS,
    classify_signature,
    failure_components,
)
from sqlalchemy import text

if TYPE_CHECKING:
    from kortravelcommon.ops.dagster_bridge import BridgeRun
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

    from kortravelmap.api.ops_dagster import RunObservation

__all__ = [
    "ALERT_CHANNEL",
    "APP_FRAME_PREFIXES",
    "MAX_DELIVERY_ATTEMPTS",
    "AlertDecision",
    "AlertDispatcher",
    "DeliveryKey",
    "SignatureDecision",
    "SignatureState",
    "TelegramAlerter",
    "classify_run_failure",
    "decide_alert",
    "delivery_backoff",
    "emit_signature_event",
    "record_run_finished",
    "sample_message",
    "trigger_of",
]

logger = logging.getLogger("kortravelmap.api.ops_failures")

LEDGER_SCHEMA: Final[str] = "ops"
APP_FRAME_PREFIXES: Final[tuple[str, ...]] = ("kortravelmap",)
ALERT_CHANNEL: Final[str] = "telegram"
MAX_DELIVERY_ATTEMPTS: Final[int] = 5
PENDING_TTL: Final[timedelta] = timedelta(minutes=5)
COALESCE_WINDOW: Final[timedelta] = timedelta(hours=1)
INFRA_REMINDER: Final[timedelta] = timedelta(hours=24)
_SAMPLE_CHARS: Final[int] = 300
_FAILURE_REASON_TAG: Final[str] = "dagster/failure_reason"

SignatureKind = Literal["v1", "infra", "canceled_max_runtime", "canceled_manual"]
#: 같은 job의 뒤 성공이 해소하는 서명 종류(infra는 job과 무관, manual 취소는 실패가 아니다).
RESOLVABLE_KINDS: Final[frozenset[str]] = frozenset({"v1", "canceled_max_runtime"})
SignatureStateName = Literal["open", "acked", "muted", "resolved"]


# 순수 규칙 ------------------------------------------------------------------
def trigger_of(tags: Mapping[str, str]) -> tuple[str, str | None]:
    """run tag → ``(trigger_kind, trigger_name)`` (``ops_run_summary`` CHECK 어휘)."""
    if tags.get("dagster/schedule_name"):
        return "schedule", tags["dagster/schedule_name"]
    if tags.get("dagster/sensor_name"):
        return "sensor", tags["dagster/sensor_name"]
    if tags.get("kortravel/action_id"):
        return "action", tags["kortravel/action_id"]
    if tags.get("dagster/backfill"):
        return "backfill", tags["dagster/backfill"]
    if tags.get("dagster/parent_run_id") or tags.get("kortravel/operator-source-run"):
        return "reexecution", tags.get("dagster/parent_run_id") or tags.get(
            "kortravel/operator-source-run"
        )
    return "manual", None


def sample_message(message: str | None) -> str | None:
    """가린 한 줄·300자(§4.5). 저장·경보 본문 모두 이 값만 쓴다."""
    if not message:
        return None
    line = next((part.strip() for part in message.splitlines() if part.strip()), "")
    if not line:
        return None
    return redact_text(line)[:_SAMPLE_CHARS]


@dataclass(frozen=True)
class SignatureDecision:
    signature: str
    kind: SignatureKind
    components: dict[str, str]
    sample_message: str | None


def classify_run_failure(
    run: BridgeRun, observation: RunObservation | None
) -> SignatureDecision:
    """끝난 ``FAILURE``·``CANCELED`` run → 서명 하나(infra → CANCELED → v1 순서)."""
    tags = observation.tags if observation is not None else {}
    failure = observation.failure if observation is not None else None
    if run.status == "CANCELED":
        reason = "CANCELED"
    else:
        reason = tags.get(_FAILURE_REASON_TAG) or (
            "STEP_FAILURE" if observation is not None and observation.step_failure else "UNKNOWN"
        )
    components = failure_components(
        code_location=run.location,
        job_name=run.job_name,
        failure_reason=reason,
        step_key=failure.step_key if failure is not None else None,
        error=failure.error if failure is not None else None,
        app_prefixes=APP_FRAME_PREFIXES,
    )
    max_runtime = observation is not None and observation.max_runtime_exceeded
    canceled = run.status == "CANCELED" or max_runtime
    signature = classify_signature(components, canceled=canceled, by_max_runtime=max_runtime)
    kind: SignatureKind
    if reason in TRANSIENT_RUN_REASONS:
        kind = "infra"
    elif canceled:
        kind = "canceled_max_runtime" if max_runtime else "canceled_manual"
    else:
        kind = "v1"
    message = None
    if failure is not None:
        error = failure.error or {}
        message = str(error.get("message") or failure.message or "") or None
    payload = {k: str(v) for k, v in asdict(components).items()}
    payload["job_key"] = run.job_key
    return SignatureDecision(signature, kind, payload, sample_message(message))


@dataclass(frozen=True)
class SignatureState:
    state: SignatureStateName
    mute_until: datetime | None
    last_alert_at: datetime | None


@dataclass(frozen=True)
class AlertDecision:
    state: SignatureStateName
    alert: bool
    mute_until: datetime | None
    reason: str


def decide_alert(
    prev: SignatureState | None,
    *,
    kind: SignatureKind,
    now: datetime,
    coalesce: timedelta = COALESCE_WINDOW,
    infra_reminder: timedelta = INFRA_REMINDER,
    superseded: bool = False,
) -> AlertDecision:
    """서명 상태 기계(§8). 발생 한 건이 다음 상태와 경보 여부를 정한다.

    ``superseded``: 같은 job이 이 실패 **뒤에** 이미 성공했다(브리지가 한 주기의 종료 run을
    최신부터 처리하므로 뒤 성공이 먼저 기록될 수 있다). 발생은 세지만 이미 해소된 실패이므로
    다시 열거나 알리지 않는다.
    """
    if superseded and kind in RESOLVABLE_KINDS:
        if prev is None:
            return AlertDecision("resolved", False, None, "superseded_by_success")
        return AlertDecision(prev.state, False, prev.mute_until, "superseded_by_success")
    if kind == "canceled_manual":
        if prev is None:
            return AlertDecision("open", False, None, "manual_cancel")
        return AlertDecision(prev.state, False, prev.mute_until, "manual_cancel")
    if prev is None:
        return AlertDecision("open", True, None, "new")
    recent = prev.last_alert_at is not None and now - prev.last_alert_at < coalesce
    if prev.state == "muted":
        if prev.mute_until is not None and prev.mute_until > now:
            return AlertDecision("muted", False, prev.mute_until, "muted")
        return AlertDecision("open", not recent, None, "mute_expired")
    if prev.state == "acked":
        return AlertDecision("acked", False, None, "acked")
    if prev.state == "resolved":
        return AlertDecision("open", not recent, None, "recurrence_after_resolved")
    if kind == "infra" and (
        prev.last_alert_at is None or now - prev.last_alert_at >= infra_reminder
    ):
        return AlertDecision("open", True, None, "infra_reminder")
    return AlertDecision("open", False, None, "open_recurrence")


def delivery_backoff(attempts: int) -> timedelta:
    """attempts번째 시도 뒤 다음 시도까지: 5분·10분·20분·40분·60분(상한)."""
    return min(timedelta(minutes=5) * (1 << max(0, attempts - 1)), timedelta(hours=1))


# 저장 ----------------------------------------------------------------------
@dataclass(frozen=True)
class DeliveryKey:
    signature: str
    run_id: str
    channel: str = ALERT_CHANNEL


def _ts(seconds: float | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, UTC)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else to_kst_iso(value)


_UPSERT_SUMMARY_SQL: Final = text(
    """
INSERT INTO ops.ops_run_summary (
  run_id, job_key, job_name, status, trigger_kind, trigger_name, started_at, ended_at,
  duration_ms, signature, recorded_at
) VALUES (
  :run_id, :job_key, :job_name, :status, :trigger_kind, :trigger_name, :started_at, :ended_at,
  :duration_ms, :signature, now()
)
ON CONFLICT (run_id) DO UPDATE SET
  job_key = EXCLUDED.job_key, job_name = EXCLUDED.job_name, status = EXCLUDED.status,
  trigger_kind = EXCLUDED.trigger_kind, trigger_name = EXCLUDED.trigger_name,
  started_at = COALESCE(EXCLUDED.started_at, ops.ops_run_summary.started_at),
  ended_at = COALESCE(EXCLUDED.ended_at, ops.ops_run_summary.ended_at),
  duration_ms = COALESCE(EXCLUDED.duration_ms, ops.ops_run_summary.duration_ms),
  signature = EXCLUDED.signature, recorded_at = now()
"""
)

_SELECT_SIGNATURE_SQL: Final = text(
    "SELECT state, mute_until, last_alert_at FROM ops.ops_failure_signature "
    "WHERE signature = :signature FOR UPDATE"
)

_INSERT_OCCURRENCE_SQL: Final = text(
    "INSERT INTO ops.ops_failure_occurrence (run_id, signature, job_key, at) "
    "VALUES (:run_id, :signature, :job_key, :at) ON CONFLICT (run_id) DO NOTHING RETURNING 1"
)

_INSERT_SIGNATURE_SQL: Final = text(
    """
INSERT INTO ops.ops_failure_signature (
  signature, kind, job_key, components, first_seen_at, last_seen_at, count_total, last_run_id,
  sample_message, state, mute_until, last_alert_at, resolved_at
) VALUES (
  :signature, :kind, :job_key, CAST(:components AS jsonb), :at, :at, 1, :run_id,
  :sample, :state, :mute_until,
  CASE WHEN CAST(:alert AS boolean) THEN CAST(:now AS timestamptz) ELSE NULL END,
  CASE WHEN CAST(:state AS text) = 'resolved' THEN CAST(:at AS timestamptz) ELSE NULL END
)
"""
)

_UPDATE_SIGNATURE_SQL: Final = text(
    """
UPDATE ops.ops_failure_signature SET
  -- 늦게 처리된 옛 발생은 대표(마지막 run·job·문구)를 뒤로 돌리지 않는다(SET은 옛 행 값을 본다).
  job_key = CASE WHEN CAST(:at AS timestamptz) >= last_seen_at THEN :job_key ELSE job_key END,
  last_seen_at = GREATEST(last_seen_at, :at),
  count_total = count_total + 1,
  last_run_id = CASE WHEN CAST(:at AS timestamptz) >= last_seen_at THEN :run_id
                     ELSE last_run_id END,
  sample_message = CASE WHEN CAST(:at AS timestamptz) >= last_seen_at
                        THEN COALESCE(:sample, sample_message) ELSE sample_message END,
  state = :state,
  mute_until = :mute_until,
  last_alert_at = CASE WHEN CAST(:alert AS boolean) THEN CAST(:now AS timestamptz)
                       ELSE last_alert_at END,
  resolved_at = CASE WHEN CAST(:state AS text) = 'resolved' THEN resolved_at ELSE NULL END
WHERE signature = :signature
"""
)

_INSERT_DELIVERY_SQL: Final = text(
    """
INSERT INTO ops.ops_alert_delivery (
  signature, run_id, channel, status, attempts, created_at, next_attempt_at
) VALUES (
  :signature, :run_id, :channel, :status, 0, now(),
  CASE WHEN CAST(:status AS text) = 'pending' THEN now() + make_interval(secs => :ttl) ELSE NULL END
) ON CONFLICT (signature, run_id, channel) DO NOTHING RETURNING 1
"""
)

#: 맞춤 색인((job_key, status, ended_at))은 두지 않았다 — ``ix_ops_run_summary_job_started``의
#: job_key 앞부분으로 좁히고 90일 보존이라 job당 수백 행이다. 행 수가 늘면 색인을 더한다.
_LATER_SUCCESS_SQL: Final = text(
    "SELECT EXISTS (SELECT 1 FROM ops.ops_run_summary WHERE job_key = :job_key "
    "AND status = 'SUCCESS' AND ended_at > :at)"
)

_RESOLVE_SQL: Final = text(
    """
UPDATE ops.ops_failure_signature SET state = 'resolved', resolved_at = :at
WHERE job_key = :job_key AND kind IN ('v1', 'canceled_max_runtime')
  AND state IN ('open', 'acked') AND last_seen_at <= :at
RETURNING signature, kind, job_key, count_total, last_seen_at, last_run_id
"""
)


async def emit_signature_event(
    conn: AsyncConnection,
    *,
    signature: str,
    kind: str,
    event_kind: str,
    job_key: str,
    state: str,
    count_total: int | None = None,
    last_seen_at: datetime | None = None,
    last_run_id: str | None = None,
    delivery_status: str | None = None,
    dedupe_key: str | None = None,
) -> None:
    """``failure.signature`` 원장 이벤트(같은 transaction). 자유 텍스트는 넣지 않는다."""
    data: dict[str, Any] = {
        "signature": signature,
        "kind": kind,
        "state": state,
        "job_key": job_key,
        "count_total": count_total,
        "last_seen_at": _iso(last_seen_at),
        "last_run_id": last_run_id,
    }
    if delivery_status is not None:
        data["delivery"] = {"channel": ALERT_CHANNEL, "status": delivery_status}
    await emit_event(
        conn,
        LEDGER_SCHEMA,
        topic="failure.signature",
        key=signature,
        kind=event_kind,
        data=data,
        dedupe_key=dedupe_key,
    )


@dataclass(frozen=True)
class FinishOutcome:
    signature: str | None
    delivery: DeliveryKey | None


async def record_run_finished(
    conn: AsyncConnection,
    run: BridgeRun,
    observation: RunObservation | None,
    *,
    alerts_enabled: bool,
    now: datetime | None = None,
) -> FinishOutcome:
    """끝난 run 하나 — run 요약, 실패면 서명·발생·경보 pending, 성공이면 해당 job 서명 resolve.

    브리지의 epoch fenced transaction(``conn``) 안에서만 부른다. 같은 run을 두 번 불러도(겹쳐 읽기)
    발생 행이 이미 있으면 서명을 다시 세지 않는다.
    """
    at_now = now or datetime.now(UTC)
    started = _ts(run.start_time)
    # 다음 주기에서 끝난 run(로그가 남아 열린 채였던 run)은 BridgeRun에 시작·끝 시각이 없다 —
    # 마지막 갱신 시각(Dagster updateTime)이 끝 시각에 가장 가깝다.
    ended = _ts(run.end_time) or _ts(run.update_time) or at_now
    duration = (
        max(0, int((ended - started).total_seconds() * 1000)) if started is not None else None
    )
    tags = observation.tags if observation is not None else {}
    trigger_kind, trigger_name = trigger_of(tags)
    decision: SignatureDecision | None = None
    delivery: DeliveryKey | None = None
    if run.status in ("FAILURE", "CANCELED"):
        decision = classify_run_failure(run, observation)
    await conn.execute(
        _UPSERT_SUMMARY_SQL,
        {
            "run_id": run.run_id,
            "job_key": run.job_key,
            "job_name": run.job_name,
            "status": run.status,
            "trigger_kind": trigger_kind,
            "trigger_name": trigger_name,
            "started_at": started,
            "ended_at": ended,
            "duration_ms": duration,
            "signature": decision.signature if decision is not None else None,
        },
    )
    if run.status == "SUCCESS":
        resolved = (await conn.execute(_RESOLVE_SQL, {"job_key": run.job_key, "at": ended})).all()
        for row in resolved:
            await emit_signature_event(
                conn,
                signature=row[0],
                kind=row[1],
                event_kind="signature.resolved",
                job_key=row[2],
                state="resolved",
                count_total=int(row[3]),
                last_seen_at=row[4],
                last_run_id=row[5],
                dedupe_key=f"failure-resolved:{row[0]}:{run.run_id}",
            )
        return FinishOutcome(None, None)
    if decision is None:
        return FinishOutcome(None, None)
    inserted = (
        await conn.execute(
            _INSERT_OCCURRENCE_SQL,
            {"run_id": run.run_id, "signature": decision.signature, "job_key": run.job_key,
             "at": ended},
        )
    ).first()
    if inserted is None:
        return FinishOutcome(decision.signature, None)
    existing = (
        await conn.execute(_SELECT_SIGNATURE_SQL, {"signature": decision.signature})
    ).first()
    prev = (
        SignatureState(existing[0], existing[1], existing[2]) if existing is not None else None
    )
    superseded = False
    if decision.kind in RESOLVABLE_KINDS:
        superseded = bool(
            (
                await conn.execute(_LATER_SUCCESS_SQL, {"job_key": run.job_key, "at": ended})
            ).scalar_one()
        )
    alert = decide_alert(prev, kind=decision.kind, now=at_now, superseded=superseded)
    params = {
        "signature": decision.signature,
        "kind": decision.kind,
        "job_key": run.job_key,
        "components": json.dumps(decision.components, ensure_ascii=False, sort_keys=True),
        "at": ended,
        "now": at_now,
        "run_id": run.run_id,
        "sample": decision.sample_message,
        "state": alert.state,
        "mute_until": alert.mute_until,
        # 실제로 보낼 경보만 coalescing·infra 24시간 기준 시각을 남긴다(꺼진 배포의 disabled는
        # 아님).
        "alert": alert.alert and alerts_enabled,
    }
    if prev is None:
        await conn.execute(_INSERT_SIGNATURE_SQL, params)
    else:
        await conn.execute(_UPDATE_SIGNATURE_SQL, params)
    delivery_status: str | None = None
    if alert.alert:
        delivery_status = "pending" if alerts_enabled else "disabled"
        created = (
            await conn.execute(
                _INSERT_DELIVERY_SQL,
                {
                    "signature": decision.signature,
                    "run_id": run.run_id,
                    "channel": ALERT_CHANNEL,
                    "status": delivery_status,
                    "ttl": PENDING_TTL.total_seconds(),
                },
            )
        ).first()
        if created is not None and delivery_status == "pending":
            delivery = DeliveryKey(decision.signature, run.run_id)
    count = (
        await conn.execute(
            text("SELECT count_total FROM ops.ops_failure_signature WHERE signature = :s"),
            {"s": decision.signature},
        )
    ).scalar_one()
    await emit_signature_event(
        conn,
        signature=decision.signature,
        kind=decision.kind,
        event_kind="signature.created" if prev is None else "signature.recurred",
        job_key=run.job_key,
        state=alert.state,
        count_total=int(count),
        last_seen_at=ended,
        last_run_id=run.run_id,
        delivery_status=delivery_status,
        dedupe_key=f"failure:{run.run_id}",
    )
    return FinishOutcome(decision.signature, delivery)


# 전달 ----------------------------------------------------------------------
class TelegramAlerter:
    """공용 운영 Telegram bot 하나·운영 그룹 하나(설계 §8, 소유자 결정 Q4).

    token·chat id 둘 중 하나라도 없으면 꺼진다(``enabled`` 거짓) — 브리지는 전달 행을 ``disabled``로
    남기고 보내지 않는다. chat id는 **그룹** id(음수)여야 한다 — bot 자신의 id면 Telegram이 403을
    준다.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        bot_token: str | None,
        chat_id: str | None,
        api_base: str = "https://api.telegram.org",
    ) -> None:
        self._client = client
        self._token = bot_token or None
        self._chat_id = chat_id or None
        self._base = api_base.rstrip("/")

    @property
    def enabled(self) -> bool:
        return self._token is not None and self._chat_id is not None

    async def send(self, message: str) -> str | None:
        """보내면 ``None``, 실패면 분류 코드(``HTTP_403``·``ConnectTimeout`` 등 — 비밀 없음)."""
        if not self.enabled:
            return "DISABLED"
        try:
            response = await bounded_request(
                self._client,
                "POST",
                f"{self._base}/bot{self._token}/sendMessage",
                json={
                    "chat_id": self._chat_id,
                    "text": message[:4000],
                    "disable_web_page_preview": True,
                },
                max_response_bytes=64 * 1024,
                total_timeout_seconds=10.0,
            )
        except httpx.HTTPError as exc:
            return type(exc).__name__[:64]
        if response.status_code != 200:
            return f"HTTP_{response.status_code}"
        try:
            body = response.json()
        except ValueError:
            return "BAD_JSON"
        if not isinstance(body, dict) or body.get("ok") is not True:
            return "TELEGRAM_NOT_OK"
        return None


def alert_message(row: Mapping[str, Any], *, app: str = "map") -> str:
    """경보 본문. 첫 줄 = ``[<app>] <job> <signature>``(설계 §8, ``KT_OPS_APP``). 전체를 다시
    가린다."""
    job_key = str(row.get("job_key") or "")
    job = job_key.partition(":")[2] or job_key
    components = row.get("components") or {}
    if isinstance(components, str):
        components = json.loads(components)
    marker = " [infra]" if row.get("kind") == "infra" else ""
    lines = [f"[{app}] {job} {row.get('signature')}{marker}"]
    lines.append(f"run {row.get('run_id')} · {components.get('failure_reason') or '-'}")
    detail = " · ".join(
        part
        for part in (
            components.get("step_key_normalized"),
            components.get("root_error_class"),
            components.get("app_frame"),
        )
        if part
    )
    if detail:
        lines.append(detail)
    if row.get("sample_message"):
        lines.append(str(row["sample_message"]))
    lines.append(f"누적 {row.get('count_total')}회")
    return redact_text("\n".join(lines))


_CLAIM_SQL: Final = text(
    """
UPDATE ops.ops_alert_delivery SET
  attempts = attempts + 1,
  next_attempt_at = now() + make_interval(secs => :lease)
WHERE signature = :signature AND run_id = :run_id AND channel = :channel
  AND status IN ('pending', 'failed') AND attempts < :max_attempts
  AND (CAST(:force AS boolean) OR next_attempt_at IS NULL OR next_attempt_at <= now())
RETURNING attempts
"""
)

_DELIVERY_CONTEXT_SQL: Final = text(
    """
SELECT s.signature, s.kind, s.job_key, s.components, s.sample_message, s.count_total,
       s.state, s.last_seen_at, s.last_run_id, d.run_id
FROM ops.ops_alert_delivery AS d
JOIN ops.ops_failure_signature AS s ON s.signature = d.signature
WHERE d.signature = :signature AND d.run_id = :run_id AND d.channel = :channel
"""
)

_FINISH_SQL: Final = text(
    """
UPDATE ops.ops_alert_delivery SET
  status = :status, error_code = :error_code,
  sent_at = CASE WHEN CAST(:status AS text) = 'sent' THEN now() ELSE sent_at END,
  next_attempt_at = CASE WHEN CAST(:retry_seconds AS double precision) IS NULL THEN NULL
    ELSE now() + make_interval(secs => CAST(:retry_seconds AS double precision)) END
WHERE signature = :signature AND run_id = :run_id AND channel = :channel
"""
)

_SIGNATURE_NOW_SQL: Final = text(
    "SELECT signature, kind, job_key, state, count_total, last_seen_at, last_run_id "
    "FROM ops.ops_failure_signature WHERE signature = :signature FOR SHARE"
)

_DUE_SQL: Final = text(
    """
SELECT signature, run_id, channel FROM ops.ops_alert_delivery
WHERE status IN ('pending', 'failed') AND attempts < :max_attempts
  AND next_attempt_at IS NOT NULL AND next_attempt_at <= now()
ORDER BY next_attempt_at LIMIT :limit
"""
)


class AlertDispatcher:
    """commit 뒤 경보 전송과 sweeper(leader만 부른다)."""

    def __init__(
        self, engine: AsyncEngine, alerter: TelegramAlerter, *, app: str = "map"
    ) -> None:
        self.engine = engine
        self.alerter = alerter
        self.app = app

    async def deliver(self, key: DeliveryKey, *, force: bool = False) -> str | None:
        """한 전달 행을 선점해 보낸다. 결과 상태(``sent``·``failed``) 또는 선점 실패면 ``None``."""
        keys = {"signature": key.signature, "run_id": key.run_id, "channel": key.channel}
        async with self.engine.begin() as conn:
            claimed = (
                await conn.execute(
                    _CLAIM_SQL,
                    {**keys, "lease": PENDING_TTL.total_seconds(),
                     "max_attempts": MAX_DELIVERY_ATTEMPTS, "force": force},
                )
            ).first()
            if claimed is None:
                return None
            attempts = int(claimed[0])
            context = (await conn.execute(_DELIVERY_CONTEXT_SQL, keys)).mappings().first()
        if context is None:
            return None
        try:
            message = alert_message(dict(context), app=self.app)
        except Exception:  # noqa: BLE001 — 본문을 못 만들어도 선점 행을 pending에 묶지 않는다
            logger.warning("경보 본문 생성 실패 signature=%s", key.signature, exc_info=True)
            error: str | None = "MESSAGE_BUILD_FAILED"
        else:
            error = await self.alerter.send(message)
        if error is None:
            status, retry = "sent", None
        elif attempts >= MAX_DELIVERY_ATTEMPTS:
            status, retry = "failed", None
        else:
            status, retry = "failed", delivery_backoff(attempts).total_seconds()
        async with self.engine.begin() as conn:
            await conn.execute(
                _FINISH_SQL,
                {**keys, "status": status, "error_code": error, "retry_seconds": retry},
            )
            # 이벤트의 상태는 전송 전에 읽은 값이 아니라 이 transaction에서 다시 읽은 값이다
            # (전송 중 ack·mute·resolve가 끼어들 수 있다).
            current = (
                await conn.execute(_SIGNATURE_NOW_SQL, {"signature": key.signature})
            ).mappings().first()
            row = current if current is not None else context
            await emit_signature_event(
                conn,
                signature=str(row["signature"]),
                kind=str(row["kind"]),
                event_kind="signature.delivery",
                job_key=str(row["job_key"]),
                state=str(row["state"]),
                count_total=int(row["count_total"]),
                last_seen_at=row["last_seen_at"],
                last_run_id=str(row["last_run_id"]),
                delivery_status=status,
            )
        if error is not None:
            logger.warning(
                "실패 서명 경보 전송 실패 signature=%s attempts=%s error=%s",
                key.signature, attempts, error,
            )
        return status

    async def deliver_all(self, keys: Sequence[DeliveryKey]) -> None:
        for key in keys:
            try:
                await self.deliver(key, force=True)
            except Exception:  # noqa: BLE001 — 한 건의 실패가 나머지·브리지를 멈추지 않는다
                logger.warning("경보 전송 처리 실패", exc_info=True)

    async def sweep(self, *, limit: int = 20) -> int:
        """기한이 온 ``pending``(5분 TTL)·``failed``를 다시 보낸다. 보낸 시도 수."""
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    _DUE_SQL, {"max_attempts": MAX_DELIVERY_ATTEMPTS, "limit": limit}
                )
            ).all()
        tried = 0
        for row in rows:
            try:
                if await self.deliver(DeliveryKey(row[0], row[1], row[2])) is not None:
                    tried += 1
            except Exception:  # noqa: BLE001
                logger.warning("경보 재전송 처리 실패", exc_info=True)
        return tried
