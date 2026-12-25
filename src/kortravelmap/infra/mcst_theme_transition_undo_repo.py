"""``kortravelmap.infra.mcst_theme_transition_undo_repo`` — MCST 전환을 장부로 되돌린다.

:mod:`~kortravelmap.infra.mcst_theme_transition_repo`가 장부에 남긴 ``before_state``·``evidence``로
퇴역시킨 Feature를 되살리고 link·큐레이션 항목·관광사진·검토 행을 전환 전 값으로 돌린다. 순서는
link → 재활성화(원천 근거를 요구한다) → 공개 상태 → 큐레이션 → 사진 → 검토 행이다.

- 전환 뒤에 다른 변경이 있던 Feature는 ``changed``로 건너뛴다. 아무것도 쓰지 않는다.
- 같은 대상에 나중에 합쳐진 Feature가 큐레이션 항목이나 사진을 함께 옮겼으면 그것을 먼저 되돌려야
  한다(``later_item``). 뒤에서부터 되돌리면 생기지 않는다.
- 전환 뒤에 생긴 수동/provider 중복 판정 사건이 옮긴 link를 붙잡고 있으면 그 Feature만
  ``conflict``로 건너뛴다. 나머지는 끝까지 되돌린다.
- 행 버전·수정 시각과 이력은 되돌리지 않는다. PinVi M05 사건도 지우지 않는다(append-only).
- 장부의 ``feature_id``는 하나뿐이라, 되돌린 Feature는 같은 실행기로 다시 전환할 수 없다.

이 모듈은 commit하지 않는다 — 호출자가 commit(실행) 또는 rollback(리허설)한다.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

from kortravelcommon.pg_errors import original_sqlstate
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kortravelmap.infra.admin_feature_repo import (
    reactivate_admin_feature_state,
    transition_admin_feature_state,
)
from kortravelmap.infra.domain_command_repo import (
    canonical_domain_command_fingerprint,
    create_domain_command_claim,
    create_domain_command_record,
    lock_domain_command,
)
from kortravelmap.infra.feature_repo import lock_feature_curation_write
from kortravelmap.infra.mcst_theme_transition_repo import (
    DEDUP_CASE_LINK_FK,
    TRANSITION_ACTOR,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "UNDO_ACTOR",
    "UNDO_OPERATION",
    "UndoBatchResult",
    "UndoOutcome",
    "list_transition_batches",
    "undo_transition_batch",
]

UNDO_ACTOR: Final[str] = "system:mcst-theme-transition-undo"
UNDO_OPERATION: Final[str] = "system.mcst-theme-transition.undo.v1"
_REASON: Final[str] = "mcst-transition-undo"

UndoStatus = Literal["done", "not_retired", "changed", "later_item", "conflict", "error"]


@dataclass(frozen=True, slots=True)
class UndoOutcome:
    feature_id: str
    action: str
    status: UndoStatus
    detail: str | None = None


@dataclass(frozen=True)
class UndoBatchResult:
    batch_id: str
    outcomes: tuple[UndoOutcome, ...] = field(default_factory=tuple)

    def counts(self) -> dict[str, int]:
        return dict(Counter(f"{item.action}:{item.status}" for item in self.outcomes))


class _Changed(Exception):
    """전환 뒤에 바뀐 것이 있어 이 Feature는 되돌리지 않는다."""


_BATCHES_SQL = text(
    """
SELECT CAST(batch_id AS text) AS batch_id
  FROM ops.mcst_theme_transition_batches
 WHERE plan_sha256 = :plan_sha256
 ORDER BY created_at DESC, batch_index DESC
"""
)

_ITEMS_SQL = text(
    """
SELECT CAST(i.feature_id AS text) AS feature_id, i.action,
       CAST(i.target_feature_id AS text) AS target_feature_id, i.transition_id,
       i.row_revision_after, i.before_state, i.evidence, i.executed_at
  FROM ops.mcst_theme_transition_items AS i
 WHERE i.batch_id = CAST(:batch_id AS uuid)
   AND (NOT :only_some OR i.feature_id = ANY(CAST(:feature_ids AS uuid[])))
 ORDER BY i.transition_id DESC
"""
)

_LOCK_FEATURES_SQL = text(
    """
SELECT CAST(feature_id AS text) AS feature_id, lifecycle_state, row_revision
  FROM feature.features
 WHERE feature_id = CAST(:feature_id AS uuid)
    OR feature_id = CAST(:target_feature_id AS uuid)
 ORDER BY feature_id
   FOR UPDATE
"""
)

#: 같은 대상에 나중에 합쳐졌고 아직 되돌리지 않은 Feature 가운데 큐레이션·사진을 옮긴 것.
_LATER_ITEM_SQL = text(
    """
SELECT CAST(later.feature_id AS text)
  FROM ops.mcst_theme_transition_items AS later
  JOIN feature.features AS f ON f.feature_id = later.feature_id
 WHERE later.target_feature_id = CAST(:target_feature_id AS uuid)
   AND later.transition_id > :transition_id
   AND f.lifecycle_state = 'retired' AND f.row_revision = later.row_revision_after
   AND (later.before_state -> 'curation_items' <> '[]'::jsonb
        OR COALESCE(later.before_state -> 'gallery_images', '[]'::jsonb) <> '[]'::jsonb)
 LIMIT 1
"""
)

_INSERT_LINK_SQL = text(
    """
INSERT INTO provider_sync.source_links (
    feature_id, source_entity_key, source_role, match_method, confidence
) VALUES (CAST(:feature_id AS uuid), :key, :role, :method, :confidence)
"""
)

_MOVE_LINK_SQL = text(
    """
UPDATE provider_sync.source_links
   SET feature_id = CAST(:feature_id AS uuid), source_role = :role,
       match_method = :method, confidence = :confidence
 WHERE feature_id = CAST(:target_feature_id AS uuid) AND source_entity_key = :key
RETURNING source_entity_key
"""
)

_TARGET_ROLE_SQL = text(
    """
UPDATE provider_sync.source_links SET source_role = :role
 WHERE feature_id = CAST(:target_feature_id AS uuid) AND source_entity_key = :key
   AND source_role <> :role
"""
)

_EVIDENCE_SQL = text(
    """
SELECT se.provider_dataset_id, h.current_source_record_key
  FROM provider_sync.source_entities AS se
  JOIN provider_sync.source_entity_heads AS h USING (source_entity_key)
 WHERE se.source_entity_key = :key
"""
)

#: 병합이 바꿀 수 있는 열 전부(``merge_repo``의 중복 정리·이동·provider winner 복구). 전환 뒤에
#: 사람이나 적재가 고친 항목은 갱신하지 않는다 — 갱신한 수가 모자라면 Feature를 건너뛴다.
_RESTORE_CURATION_SQL = text(
    """
UPDATE feature.curation_items AS item
   SET feature_id = o.feature_id, source_record_key = o.source_record_key,
       place_name = o.place_name, address_hint = o.address_hint, status = o.status,
       sort_order = o.sort_order, item_title = o.item_title, item_summary = o.item_summary,
       curation_relation = o.curation_relation, reuse_policy = o.reuse_policy,
       metadata = o.metadata, archived_at = o.archived_at, source_present = o.source_present,
       source_updated_at = o.source_updated_at, operator_updated_by = o.operator_updated_by,
       operator_updated_at = o.operator_updated_at,
       current_import_row_id = o.current_import_row_id,
       accepted_link_decision_id = o.accepted_link_decision_id,
       updated_by = :actor, updated_at = now(), row_revision = item.row_revision + 1
  FROM jsonb_populate_recordset(NULL::feature.curation_items, CAST(:rows AS jsonb)) AS o
 WHERE item.curation_item_id = o.curation_item_id
   AND (item.updated_at <= :executed_at OR item.updated_by = :actor)
RETURNING item.curation_item_id
"""
)

_INSERT_PHOTO_SQL = text(
    """
INSERT INTO feature.place_gallery_images
SELECT * FROM jsonb_populate_record(NULL::feature.place_gallery_images, CAST(:row AS jsonb))
"""
)

_MOVE_PHOTO_SQL = text(
    """
UPDATE feature.place_gallery_images
   SET feature_id = CAST(:feature_id AS uuid), position = :position
 WHERE feature_id = CAST(:target_feature_id AS uuid) AND gallery_content_id = :content_id
RETURNING gallery_content_id
"""
)

_REOPEN_REVIEWS_SQL = text(
    """
UPDATE ops.dedup_review_queue AS q
   SET status = o.status, reviewed_at = o.reviewed_at, reviewed_by = o.reviewed_by,
       decision_reason = o.decision_reason
  FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS o(
      review_id uuid, status text, reviewed_at timestamptz, reviewed_by text,
      decision_reason text
  )
 WHERE q.review_id = o.review_id AND q.status = 'ignored' AND q.reviewed_by = :transition_actor
"""
)


async def list_transition_batches(session: AsyncSession, *, plan_sha256: str) -> list[str]:
    """이 계획으로 실행한 batch를 나중에 실행한 것부터 돌려준다."""

    rows = await session.execute(_BATCHES_SQL, {"plan_sha256": plan_sha256})
    return [str(batch_id) for (batch_id,) in rows]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


async def _restore_links(
    session: AsyncSession, *, feature_id: str, target_id: str, before: Mapping[str, Any]
) -> None:
    kept_by_target = {link["source_entity_key"] for link in before["target_links"]}
    for link in before["links"]:
        params = {
            "feature_id": feature_id,
            "target_feature_id": target_id,
            "key": link["source_entity_key"],
            "role": link["source_role"],
            "method": link["match_method"],
            "confidence": link["confidence"],
        }
        if link["source_entity_key"] in kept_by_target:
            # 대상에도 같은 link가 있어 병합 때 버린 것이다.
            params.pop("target_feature_id")
            await session.execute(_INSERT_LINK_SQL, params)
        elif (await session.execute(_MOVE_LINK_SQL, params)).first() is None:
            raise _Changed("source_link")
    for link in before["target_links"]:
        await session.execute(
            _TARGET_ROLE_SQL,
            {
                "target_feature_id": target_id,
                "key": link["source_entity_key"],
                "role": link["source_role"],
            },
        )


async def _reactivate(
    session: AsyncSession, *, feature_id: str, row_revision: int, before: Mapping[str, Any]
) -> None:
    primary = next((link for link in before["links"] if link["source_role"] == "primary"), None)
    evidence = (
        None
        if primary is None
        else (
            await session.execute(_EVIDENCE_SQL, {"key": primary["source_entity_key"]})
        ).mappings().one_or_none()
    )
    if primary is None or evidence is None:
        raise _Changed("source_evidence")
    state = await reactivate_admin_feature_state(
        session,
        feature_id,
        expected_row_revision=row_revision,
        reason_code=_REASON,
        operator=UNDO_ACTOR,
        provider_dataset_id=int(evidence["provider_dataset_id"]),
        source_entity_key=str(primary["source_entity_key"]),
        source_record_key=str(evidence["current_source_record_key"]),
    )
    # 재활성화는 언제나 suppressed로 끝난다.
    if (state.publication_state, state.quality_state) != (
        before["publication_state"],
        before["quality_state"],
    ):
        await transition_admin_feature_state(
            session,
            feature_id,
            publication_state=before["publication_state"],
            quality_state=before["quality_state"],
            expected_row_revision=state.row_revision,
            reason_code=_REASON,
            operator=UNDO_ACTOR,
            action="patch",
        )


async def _restore_photos(
    session: AsyncSession, *, feature_id: str, target_id: str, before: Mapping[str, Any]
) -> None:
    kept_by_target = {row["gallery_content_id"] for row in before.get("target_gallery_images", ())}
    for photo in before.get("gallery_images", ()):
        if photo["gallery_content_id"] in kept_by_target:
            await session.execute(_INSERT_PHOTO_SQL, {"row": _json(photo)})
        elif (
            await session.execute(
                _MOVE_PHOTO_SQL,
                {
                    "feature_id": feature_id,
                    "target_feature_id": target_id,
                    "position": photo["position"],
                    "content_id": photo["gallery_content_id"],
                },
            )
        ).first() is None:
            raise _Changed("gallery_image")


async def _undo_one(session: AsyncSession, *, item: Mapping[str, Any]) -> UndoOutcome:
    feature_id, target_id = str(item["feature_id"]), item["target_feature_id"]
    before, evidence = item["before_state"], item["evidence"]
    action = str(item["action"])
    locked = {
        str(row["feature_id"]): row
        for row in (
            await session.execute(
                _LOCK_FEATURES_SQL, {"feature_id": feature_id, "target_feature_id": target_id}
            )
        ).mappings()
    }
    state = locked[feature_id]
    if state["lifecycle_state"] != "retired":
        return UndoOutcome(feature_id, action, "not_retired")
    if int(state["row_revision"]) != int(item["row_revision_after"]):
        return UndoOutcome(feature_id, action, "changed", "row_revision")
    if any(row["field_path"] == "lifecycle_state" for row in before["prior_overrides"]):
        # 재활성화가 이전 값을 알 수 없게 덮는다. 전환 대상은 활성이라 정상이면 없다.
        return UndoOutcome(feature_id, action, "changed", "lifecycle_override")
    curation = [*before["curation_items"], *before["target_curation_items"]]
    if target_id is not None:
        if curation or before.get("gallery_images"):
            later = await session.scalar(
                _LATER_ITEM_SQL,
                {
                    "target_feature_id": target_id,
                    "transition_id": item["transition_id"],
                },
            )
            if later is not None:
                return UndoOutcome(feature_id, action, "later_item", str(later))
        await _restore_links(session, feature_id=feature_id, target_id=target_id, before=before)
    await _reactivate(
        session, feature_id=feature_id, row_revision=int(state["row_revision"]), before=before
    )
    if target_id is not None and curation:
        restored = await session.execute(
            _RESTORE_CURATION_SQL,
            {"rows": _json(curation), "executed_at": item["executed_at"], "actor": UNDO_ACTOR},
        )
        if len(restored.all()) != len(curation):
            raise _Changed("curation_item")
    if target_id is not None:
        await _restore_photos(session, feature_id=feature_id, target_id=target_id, before=before)
    await session.execute(
        _REOPEN_REVIEWS_SQL,
        {
            "rows": _json(evidence.get("closed_reviews", [])),
            "transition_actor": TRANSITION_ACTOR,
        },
    )
    return UndoOutcome(feature_id, action, "done")


async def undo_transition_batch(
    session: AsyncSession,
    *,
    batch_id: str,
    feature_ids: Collection[str] | None = None,
) -> UndoBatchResult:
    """batch 하나를 현재 transaction에서 되돌린다. commit은 호출자 몫이다.

    ``feature_ids``를 주면 그 Feature만 되돌린다. 이미 되돌린 Feature는 ``not_retired``로 건너뛰므로
    다시 돌려도 된다.
    """

    await lock_feature_curation_write(session)
    items = (
        await session.execute(
            _ITEMS_SQL,
            {
                "batch_id": batch_id,
                "only_some": feature_ids is not None,
                "feature_ids": list(feature_ids or ()),
            },
        )
    ).mappings().all()
    outcomes: list[UndoOutcome] = []
    for item in items:
        feature_id, action = str(item["feature_id"]), str(item["action"])
        try:
            async with session.begin_nested():
                outcomes.append(await _undo_one(session, item=dict(item)))
        except _Changed as exc:
            outcomes.append(UndoOutcome(feature_id, action, "changed", str(exc)))
        except (ValueError, DBAPIError) as exc:
            sqlstate = original_sqlstate(exc) if isinstance(exc, DBAPIError) else None
            if sqlstate in {"23001", "23503"} and DEDUP_CASE_LINK_FK in str(exc):
                # runtime은 사건 표를 읽을 권한이 없어 미리 거르지 못한다. savepoint가 이 Feature만
                # 되감았다.
                outcomes.append(
                    UndoOutcome(feature_id, action, "conflict", "manual_provider_dedup_case")
                )
                continue
            detail = f"sqlstate={sqlstate}" if sqlstate else str(exc)[:200]
            outcomes.append(
                UndoOutcome(feature_id, action, "error", f"{type(exc).__name__} {detail}")
            )
    result = UndoBatchResult(batch_id=batch_id, outcomes=tuple(outcomes))
    if any(outcome.status == "done" for outcome in outcomes):
        await _record_command(session, result)
    return result


async def _record_command(session: AsyncSession, result: UndoBatchResult) -> None:
    key = str(uuid.uuid4())
    await lock_domain_command(
        session, actor=UNDO_ACTOR, operation=UNDO_OPERATION, idempotency_key=key
    )
    claim = await create_domain_command_claim(
        session,
        actor=UNDO_ACTOR,
        operation=UNDO_OPERATION,
        idempotency_key=key,
        request_fingerprint=canonical_domain_command_fingerprint(
            {
                "batch_id": result.batch_id,
                "feature_ids": [item.feature_id for item in result.outcomes],
            }
        ),
    )
    await create_domain_command_record(
        session,
        command_id=claim.command_id,
        response_status=200,
        response_body={"batch_id": result.batch_id, "counts": result.counts()},
        response_headers={},
    )
