"""운영 동작 단위 시험용 in-memory ``ActionStore`` 대역(common 계약의 부분 집합).

실제 저장소 의미(재생·불일치·진행 중·rejected 미저장·lease 만료 → unknown·recover 토큰)는
``tests/integration/test_ops_bridge_actions.py``가 실제 PostgreSQL로 본다. 여기서는 router·facade의
HTTP 대응만 본다.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from kortravelcommon.ops.action_store import ActionBegin, ActionRecord
from kortravelcommon.ops.actions import request_fingerprint


def _effect(
    actor_name: str | None, effect: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """공용 저장소처럼 완료·재조회·운영자 확정 뒤에도 요청자의 이름을 보존한다."""
    if actor_name:
        return {"actor_name": actor_name, **(effect or {})}
    return None if effect is None else dict(effect)


class FakeActionStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], ActionRecord] = {}
        self.tokens: dict[tuple[str, str], str] = {}
        self.expired: set[tuple[str, str]] = set()
        self.resolved: list[tuple[str, str]] = []

    async def begin(
        self,
        *,
        actor: str,
        action_id: str,
        body: Mapping[str, Any],
        tier: int,
        request_id: str | None = None,
        actor_name: str | None = None,
    ) -> ActionBegin:
        key = (actor, action_id)
        fingerprint = request_fingerprint(body)
        existing = self.rows.get(key)
        if existing is None:
            token = str(uuid.uuid4())
            target = body.get("target") or {}
            now = datetime.now(UTC)
            self.rows[key] = ActionRecord(
                actor=actor,
                action_id=action_id,
                action=str(body.get("action")),
                target_kind=str(target.get("kind")),
                target_id=str(target.get("id")),
                tier=tier,
                reason=body.get("reason"),
                request_fingerprint=fingerprint,
                request_id=request_id,
                state="in_progress",
                result=None,
                http_status=None,
                effect=_effect(actor_name),
                reason_code=None,
                lease_until=now,
                created_at=now,
                updated_at=now,
                attempt=1,
                params=dict(body.get("params") or {}),
                dry_run=bool(body.get("dry_run")),
                recovered_request_id=None,
            )
            self.tokens[key] = token
            return ActionBegin("new", None, token)
        if existing.request_fingerprint != fingerprint:
            return ActionBegin("mismatch", existing)
        if existing.state == "in_progress":
            if key not in self.expired:
                return ActionBegin("in_progress", existing)
            existing = self._unknown(key)
        return ActionBegin("replay", existing)

    def _unknown(self, key: tuple[str, str]) -> ActionRecord:
        record = replace(
            self.rows[key], state="done", result="unknown", http_status=202, lease_until=None
        )
        self.rows[key] = record
        return record

    async def renew(self, *, actor: str, action_id: str, token: str) -> bool:
        return self.tokens.get((actor, action_id)) == token

    async def complete(
        self,
        *,
        actor: str,
        action_id: str,
        token: str,
        result: str,
        http_status: int,
        effect: Mapping[str, Any] | None = None,
        reason_code: str | None = None,
    ) -> ActionRecord | None:
        key = (actor, action_id)
        if self.tokens.get(key) != token:
            raise LookupError("token")
        if result == "rejected":
            if self.rows[key].attempt == 1:
                del self.rows[key]
                return None
            self._unknown(key)
            return None
        record = replace(
            self.rows[key],
            state="done",
            result=result,
            http_status=http_status,
            effect=_effect(self.rows[key].actor_name, effect),
            reason_code=reason_code,
            lease_until=None,
        )
        self.rows[key] = record
        return record

    async def get(
        self, actor: str, action_id: str, *, allowed_actions: frozenset[str] | None = None,
    ) -> ActionRecord | None:
        key = (actor, action_id)
        record = self.rows.get(key)
        if record is None or (allowed_actions is not None and record.action not in allowed_actions):
            return None
        if record.state == "in_progress" and key in self.expired:
            return self._unknown(key)
        return record

    async def resolve_unknown(
        self,
        actor: str,
        action_id: str,
        *,
        result: str,
        http_status: int,
        effect: Mapping[str, Any] | None = None,
        reason_code: str | None = None,
        request_id: str | None = None,
    ) -> ActionRecord | None:
        """common과 같은 판정 — ``unknown``(또는 lease 만료 ``in_progress``)만, 시도·토큰 그대로."""
        assert result in ("accepted", "unchanged", "blocked")
        key = (actor, action_id)
        record = self.rows.get(key)
        if record is None:
            return None
        if record.state == "in_progress":
            if key not in self.expired:
                return None
            record = self._unknown(key)
        elif record.result != "unknown":
            return None
        resolved = replace(
            record, result=result, http_status=http_status,
            effect=_effect(record.actor_name, effect), reason_code=reason_code,
            resolved_by="requery", resolved_request_id=request_id,
        )
        self.rows[key] = resolved
        self.resolved.append(key)
        return resolved

    async def reopen_for_recover(
        self, actor: str, action_id: str, *, request_id: str | None = None
    ) -> str | None:
        key = (actor, action_id)
        record = self.rows.get(key)
        if record is None or record.result != "unknown":
            return None
        token = str(uuid.uuid4())
        self.tokens[key] = token
        self.expired.discard(key)
        self.rows[key] = replace(
            record, state="in_progress", result=None, http_status=None,
            effect=_effect(record.actor_name),
            attempt=record.attempt + 1, recovered_request_id=request_id,
        )
        return token

    async def list_for_target(
        self,
        target_kind: str,
        target_id: str,
        *,
        allowed_actions: frozenset[str],
        limit: int = 50,
        before: tuple[str, int] | None = None,
        actor: str | None = None,
    ) -> tuple[list[ActionRecord], tuple[str, int] | None]:
        """대상별 이력 — 최신 순(만든 순서의 역), keyset은 (시각, 삽입 순번)."""
        rows = [
            (index, record) for index, record in enumerate(self.rows.values())
            if record.target_kind == target_kind and record.target_id == target_id
            and record.action in allowed_actions and actor in (None, record.actor)
        ]
        rows.reverse()
        if before is not None:
            rows = [(index, record) for index, record in rows if index < before[1]]
        page = rows[:limit]
        after = (page[-1][1].created_at.isoformat(), page[-1][0]) if len(rows) > limit else None
        return [record for _, record in page], after

    async def resolve_by_operator(
        self,
        actor: str,
        action_id: str,
        *,
        resolver: str,
        resolution: str,
        reason: str,
        targets: Mapping[str, str],
        request_id: str | None = None,
    ) -> tuple[str, ActionRecord | None]:
        key = (actor, action_id)
        record = self.rows.get(key)
        if record is None or targets.get(record.action) != record.target_kind:
            return "not_found", None
        if record.dry_run:
            return "dry_run", record
        if record.state == "in_progress":
            if key not in self.expired:
                return "in_progress", record
            record = self._unknown(key)
        if record.result != "unknown":
            return "not_unknown", record
        applied = resolution == "applied"
        resolved = replace(
            record,
            result="accepted" if applied else "blocked",
            http_status=200 if applied else 409,
            effect=_effect(record.actor_name),
            reason_code=None if applied else "OPERATOR_CONFIRMED_NOT_APPLIED",
            resolved_by="operator",
            resolved_request_id=request_id,
            resolution_actor=resolver,
            resolution_reason=reason,
        )
        self.rows[key] = resolved
        return "resolved", resolved
