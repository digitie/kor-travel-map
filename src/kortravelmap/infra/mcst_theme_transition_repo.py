"""``kortravelmap.infra.mcst_theme_transition_repo`` — 기존 MCST Feature 전환 실행기(ADR-121 R4).

설계 정본은 ``docs/architecture/place-theme-attributes.md`` §8이다. 계획(``core.theme_attach.
plan_existing_features``)의 ``attach``·``collapse``는 master/생존자로 **병합**하고, ``retire``(반려
업종, D2)는 **퇴역**시킨다. Feature마다 같은 transaction에서:

1. 계획의 신선도를 다시 본다 — 퇴역 대상이 active이고 ``row_revision``이 계획과 같아야 하며,
   병합 대상(master/생존자)은 active·published·valid여야 한다. 아니면 그 Feature는 건너뛴다
   (``stale_*``). 병합 전제가 깨지면(다른 kind 등) ``conflict``로 건너뛴다 — 둘 다 아무것도
   쓰지 않는다.
2. 되돌림 근거(``before_state``: 양쪽 link·상태·curation item·관광사진·퇴역 전 override)를 남긴다.
3. 병합은 :func:`~kortravelmap.infra.merge_repo.apply_feature_merge`(link 이동·MCST primary 강등·
   curation item·관광사진 이동·퇴역·lifecycle override·병합 이력), 퇴역은
   ``feature.transition_admin_feature_state(..., 'retire')``(lifecycle override 포함).
4. 장부 ``ops.mcst_theme_transition_items``에 한 줄, 그리고
   ``feature.record_mcst_theme_transition_event``로 PinVi M05 사건(``rebind``/``detach``) 한 건.

batch 하나가 transaction 하나이고 domain command 하나다. 같은 계획의 같은 batch는 두 번 돌지
않는다(``(plan_sha256, batch_size, batch_index)`` UNIQUE, 이미 있으면 건너뜀). Feature 하나가 DB
오류로 실패하면(``error``) 그 Feature는 savepoint로 되감기고, CLI가 그 batch 전체를 되감고 멈춘다.

**제외**(``exclusions``): 계획기가 ``(dataset_key, action)`` 쌍을 제외하면 그 쌍의 계획 행은
``items``가 아니라 ``excluded_items``에 남는다 — 실행기는 손대지 않는다(효과는 ``keep``과 같다).
제외 쌍과 제외된 행은 ``plan_sha256``에 들어가고, 계획 파일을 읽을 때 일관성을 다시 본다.

이 모듈은 commit하지 않는다 — 호출자가 commit(실행) 또는 rollback(리허설)한다.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

from kortravelcommon.pg_errors import original_sqlstate
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kortravelmap.infra.domain_command_repo import (
    canonical_domain_command_fingerprint,
    create_domain_command_claim,
    create_domain_command_record,
    lock_domain_command,
)
from kortravelmap.infra.feature_repo import lock_feature_curation_write
from kortravelmap.infra.merge_repo import (
    MergeConflictError,
    MergeError,
    apply_feature_merge,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "TRANSITION_ACTOR",
    "TRANSITION_OPERATION",
    "TransitionBatchResult",
    "TransitionExclusion",
    "TransitionItemOutcome",
    "TransitionPlan",
    "TransitionPlanItem",
    "build_transition_plan",
    "check_plan_exclusions",
    "execute_transition_batch",
    "list_transition_pairs",
    "load_transition_plan",
]

TransitionAction = Literal["retire", "attach", "collapse"]
TransitionExclusion = tuple[str, str]
"""``(dataset_key, action)`` — 계획기가 전환하지 않기로 한 쌍(정밀도 게이트 미달 등)."""
OutcomeStatus = Literal[
    "done",
    "stale_feature",
    "stale_revision",
    "stale_target",
    "conflict",
    "already_done",
    "error",
]

TRANSITION_ACTOR: Final[str] = "system:mcst-theme-transition"
TRANSITION_OPERATION: Final[str] = "system.mcst-theme-transition.batch.v1"
_TRANSITION_ACTIONS: Final[frozenset[str]] = frozenset({"retire", "attach", "collapse"})
_RETIRE_REASON: Final[str] = "mcst-pet-business"
#: 수동/provider 중복 판정 사건이 provider link를 증거로 붙잡는 FK. 이 FK가 거절한 병합은
#: 사건을 먼저 판정해야 하는 것이라 오류가 아니라 ``conflict``다.
_DEDUP_CASE_LINK_FK: Final[str] = "fk_manual_provider_dedup_cases_provider_link"
_IDEMPOTENCY_NAMESPACE: Final[uuid.UUID] = uuid.UUID("5b0f2c2e-1a21-4c1e-9b7e-2e4a1d0c7a21")


@dataclass(frozen=True, slots=True)
class TransitionPlanItem:
    feature_id: str
    dataset_key: str
    action: TransitionAction
    target_feature_id: str | None
    row_revision: int


@dataclass(frozen=True, slots=True)
class TransitionPlan:
    rule_version: str
    plan_sha256: str
    items: tuple[TransitionPlanItem, ...]
    exclusions: tuple[TransitionExclusion, ...] = ()
    """제외한 ``(dataset_key, action)`` 쌍(정렬). 실행기는 이 쌍의 행을 돌리지 않는다."""
    excluded_items: tuple[TransitionPlanItem, ...] = ()
    """제외로 빠진 계획 행 — 기록용(전환하지 않는다, 효과는 ``keep``과 같다)."""

    def as_json(self) -> dict[str, Any]:
        return {
            "rule_version": self.rule_version,
            "plan_sha256": self.plan_sha256,
            "exclusions": _exclusions_json(self.exclusions),
            "items": [asdict(item) for item in self.items],
            "excluded_items": [asdict(item) for item in self.excluded_items],
        }


def _exclusions_json(exclusions: Iterable[TransitionExclusion]) -> list[dict[str, str]]:
    return [{"dataset_key": dataset_key, "action": action} for dataset_key, action in exclusions]


def _plan_sha256(
    rule_version: str,
    items: Sequence[TransitionPlanItem],
    exclusions: Sequence[TransitionExclusion],
    excluded_items: Sequence[TransitionPlanItem],
) -> str:
    # 제외 쌍과 제외된 행도 sha에 든다 — 승인한 sha가 "무엇을 하지 않는지"까지 고정한다.
    canonical = json.dumps(
        {
            "rule_version": rule_version,
            "exclusions": _exclusions_json(exclusions),
            "items": [asdict(item) for item in items],
            "excluded_items": [asdict(item) for item in excluded_items],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _plan_order(item: TransitionPlanItem) -> tuple[str, str, str]:
    return (item.action, item.dataset_key, item.feature_id)


def _check_exclusion_pairs(exclusions: Sequence[TransitionExclusion]) -> None:
    if list(exclusions) != sorted(set(exclusions)):
        raise ValueError("계획의 exclusions가 정렬·중복 없는 모양이 아니다")
    for dataset_key, action in exclusions:
        if action not in _TRANSITION_ACTIONS:
            raise ValueError(f"제외할 수 없는 action: {dataset_key}:{action}")


def _check_plan_shape(
    items: Sequence[TransitionPlanItem],
    exclusions: Sequence[TransitionExclusion],
    excluded_items: Sequence[TransitionPlanItem],
) -> None:
    """행·제외가 서로 맞는지 본다 — 손으로 고친 계획·어긋난 계획을 거른다."""

    _check_exclusion_pairs(exclusions)
    excluded = frozenset(exclusions)
    for item in (*items, *excluded_items):
        if item.action not in _TRANSITION_ACTIONS:
            raise ValueError(f"알 수 없는 전환 action: {item.action!r}")
        if (item.action == "retire") != (item.target_feature_id is None):
            raise ValueError(f"retire만 대상이 없다: {item.feature_id}")
        if item.row_revision < 1:
            raise ValueError(f"계획에 row_revision이 없다: {item.feature_id}")
    for item in items:
        if (item.dataset_key, item.action) in excluded:
            raise ValueError(
                f"제외한 쌍의 행이 실행 목록에 있다: {item.dataset_key}:{item.action} "
                f"{item.feature_id}"
            )
    for item in excluded_items:
        if (item.dataset_key, item.action) not in excluded:
            raise ValueError(
                f"제외 목록에 없는 쌍의 행이 제외돼 있다: {item.dataset_key}:{item.action} "
                f"{item.feature_id}"
            )
    feature_ids = [item.feature_id for item in (*items, *excluded_items)]
    if len(feature_ids) != len(set(feature_ids)):
        raise ValueError("같은 Feature가 계획에 두 번 있다")
    # 남는 전환이 제외된 Feature로 병합하면 안 된다 — 계획기 규칙상 생기지 않지만(collapse 대상은
    # keep 생존자, attach 대상은 비MCST master) 계약으로 막는다.
    held = frozenset(item.feature_id for item in excluded_items)
    for item in items:
        if item.target_feature_id is not None and item.target_feature_id in held:
            raise ValueError(
                f"남는 전환이 제외된 Feature를 대상으로 한다: {item.feature_id} → "
                f"{item.target_feature_id}"
            )


def build_transition_plan(
    entries: Iterable[Any],
    *,
    revisions: Mapping[str, int],
    rule_version: str,
    exclusions: Iterable[TransitionExclusion] = (),
) -> TransitionPlan:
    """계획 행(``PlanEntry``)에서 실행 계획을 만든다. ``keep``·``ambiguous``는 빠진다.

    ``exclusions``의 ``(dataset_key, action)``에 맞는 행은 ``excluded_items``로 간다(전환 안 함).
    순서는 결정적이다(action, dataset, feature_id) — 같은 입력이면 같은 ``plan_sha256``.
    """

    excluded_pairs = tuple(sorted(set(exclusions)))
    _check_exclusion_pairs(excluded_pairs)
    excluded = frozenset(excluded_pairs)
    planned = sorted(
        (
            TransitionPlanItem(
                feature_id=str(entry.feature_id),
                dataset_key=str(entry.dataset_key),
                action=entry.action,
                target_feature_id=(
                    None if entry.target_feature_id is None else str(entry.target_feature_id)
                ),
                row_revision=int(revisions[str(entry.feature_id)]),
            )
            for entry in entries
            if entry.action in _TRANSITION_ACTIONS
        ),
        key=_plan_order,
    )
    items = tuple(item for item in planned if (item.dataset_key, item.action) not in excluded)
    held = tuple(item for item in planned if (item.dataset_key, item.action) in excluded)
    _check_plan_shape(items, excluded_pairs, held)
    return TransitionPlan(
        rule_version=rule_version,
        plan_sha256=_plan_sha256(rule_version, items, excluded_pairs, held),
        items=items,
        exclusions=excluded_pairs,
        excluded_items=held,
    )


def check_plan_exclusions(plan: TransitionPlan, expected: Iterable[TransitionExclusion]) -> None:
    """실행자가 말한 제외(``--exclude``)가 계획에 기록된 제외와 **정확히** 같은지 본다.

    제외 없는 계획은 제외 없이, 제외 있는 계획은 같은 제외를 다시 말해야 돈다 — sha만 붙여
    넣다가 다른 범위의 계획을 실행하는 일을 막는다.
    """

    stated = tuple(sorted(set(expected)))
    if stated != plan.exclusions:
        raise ValueError(
            "계획의 제외와 --exclude가 다르다: 계획 "
            f"{[':'.join(pair) for pair in plan.exclusions]} / 인자 "
            f"{[':'.join(pair) for pair in stated]}"
        )


def load_transition_plan(payload: Mapping[str, Any]) -> TransitionPlan:
    """계획 파일을 읽고 ``plan_sha256``을 다시 계산해 대조한다(손으로 고친 계획을 거른다)."""

    rule_version = str(payload["rule_version"])
    if "exclusions" not in payload or "excluded_items" not in payload:
        # 제외 기록이 없는 옛 형식 — sha 정의가 바뀌었으니 계획을 새로 뽑는다.
        raise ValueError("계획 파일에 exclusions·excluded_items가 없다(옛 형식) — 새로 뽑을 것")
    items = tuple(_load_item(raw) for raw in payload["items"])
    excluded_items = tuple(_load_item(raw) for raw in payload["excluded_items"])
    exclusions = tuple(
        (str(raw["dataset_key"]), str(raw["action"])) for raw in payload["exclusions"]
    )
    _check_plan_shape(items, exclusions, excluded_items)
    expected = _plan_sha256(rule_version, items, exclusions, excluded_items)
    if expected != str(payload["plan_sha256"]):
        raise ValueError("계획 파일의 plan_sha256이 내용과 다르다")
    return TransitionPlan(
        rule_version=rule_version,
        plan_sha256=expected,
        items=items,
        exclusions=exclusions,
        excluded_items=excluded_items,
    )


def _load_item(raw: Mapping[str, Any]) -> TransitionPlanItem:
    return TransitionPlanItem(
        feature_id=str(raw["feature_id"]),
        dataset_key=str(raw["dataset_key"]),
        action=raw["action"],
        target_feature_id=(
            None if raw["target_feature_id"] is None else str(raw["target_feature_id"])
        ),
        row_revision=int(raw["row_revision"]),
    )


@dataclass(frozen=True, slots=True)
class TransitionItemOutcome:
    feature_id: str
    action: str
    status: OutcomeStatus
    detail: str | None = None
    event_id: str | None = None


@dataclass(frozen=True)
class TransitionBatchResult:
    batch_index: int
    skipped_batch: bool
    outcomes: tuple[TransitionItemOutcome, ...] = field(default_factory=tuple)

    def counts(self) -> dict[str, int]:
        return dict(Counter(f"{item.action}:{item.status}" for item in self.outcomes))


_BATCH_EXISTS_SQL = text(
    """
SELECT batch_id FROM ops.mcst_theme_transition_batches
 WHERE plan_sha256 = :plan_sha256 AND batch_size = :batch_size AND batch_index = :batch_index
"""
)

_INSERT_BATCH_SQL = text(
    """
INSERT INTO ops.mcst_theme_transition_batches (
    command_id, plan_sha256, rule_version, batch_size, batch_index
) VALUES (:command_id, :plan_sha256, :rule_version, :batch_size, :batch_index)
RETURNING CAST(batch_id AS text)
"""
)

#: 패자와 대상을 한 문장에서 ``feature_id`` 순으로 잠근다 — ``apply_feature_merge``·manual M05와
#: 같은 순서다.
_LOCK_FEATURES_SQL = text(
    """
SELECT CAST(feature_id AS text) AS feature_id, lifecycle_state, publication_state,
       quality_state, row_revision
  FROM feature.features
 WHERE feature_id = CAST(:feature_id AS uuid)
    OR feature_id = CAST(:target_feature_id AS uuid)
 ORDER BY feature_id
 FOR UPDATE
"""
)

_ALREADY_TRANSITIONED_SQL = text(
    """
SELECT 1 FROM ops.mcst_theme_transition_items WHERE feature_id = CAST(:feature_id AS uuid)
"""
)

_BEFORE_STATE_SQL = text(
    """
SELECT jsonb_build_object(
    'lifecycle_state', f.lifecycle_state,
    'publication_state', f.publication_state,
    'quality_state', f.quality_state,
    'row_revision', f.row_revision,
    'links', COALESCE((
        SELECT jsonb_agg(jsonb_build_object(
                   'source_entity_key', sl.source_entity_key,
                   'source_role', sl.source_role,
                   'match_method', sl.match_method,
                   'confidence', sl.confidence)
               ORDER BY sl.source_entity_key)
          FROM provider_sync.source_links AS sl WHERE sl.feature_id = f.feature_id
    ), '[]'::jsonb),
    'curation_items', COALESCE((
        SELECT jsonb_agg(to_jsonb(item) ORDER BY item.curation_item_id)
          FROM feature.curation_items AS item WHERE item.feature_id = f.feature_id
    ), '[]'::jsonb),
    -- 퇴역이 덮어쓰는 lifecycle override(ON CONFLICT DO UPDATE)의 이전 값.
    'prior_overrides', COALESCE((
        SELECT jsonb_agg(to_jsonb(o) ORDER BY o.field_path)
          FROM ops.feature_overrides AS o
         WHERE o.feature_id = f.feature_id AND o.status = 'active'
    ), '[]'::jsonb),
    -- 병합이 대상의 curation item도 고칠 수 있다(중복 병합·provider winner 복구).
    'target_curation_items', COALESCE((
        SELECT jsonb_agg(to_jsonb(ti) ORDER BY ti.curation_item_id)
          FROM feature.curation_items AS ti
         WHERE ti.feature_id = CAST(:target_feature_id AS uuid)
    ), '[]'::jsonb),
    'gallery_images', COALESCE((
        SELECT jsonb_agg(to_jsonb(g) ORDER BY g.gallery_content_id)
          FROM feature.place_gallery_images AS g WHERE g.feature_id = f.feature_id
    ), '[]'::jsonb),
    'target_gallery_images', COALESCE((
        SELECT jsonb_agg(to_jsonb(tg) ORDER BY tg.gallery_content_id)
          FROM feature.place_gallery_images AS tg
         WHERE tg.feature_id = CAST(:target_feature_id AS uuid)
    ), '[]'::jsonb),
    -- 병합 대상의 병합 전 link — 손 되돌림이 무엇이 옮겨 왔는지(역할 강등 포함) 가를 수 있게.
    'target_links', COALESCE((
        SELECT jsonb_agg(jsonb_build_object(
                   'source_entity_key', tl.source_entity_key,
                   'source_role', tl.source_role)
               ORDER BY tl.source_entity_key)
          FROM provider_sync.source_links AS tl
         WHERE tl.feature_id = CAST(:target_feature_id AS uuid)
    ), '[]'::jsonb)
) AS state
  FROM feature.features AS f WHERE f.feature_id = CAST(:feature_id AS uuid)
"""
)

_MERGE_TRANSITION_SQL = text(
    """
SELECT transition_id, row_revision
  FROM feature.feature_state_transitions
 WHERE feature_id = CAST(:feature_id AS uuid) AND transition_kind = 'merge'
   AND row_revision > :old_row_revision
 ORDER BY transition_id DESC
 LIMIT 1
"""
)

_RETIRE_SQL = text(
    """
CALL feature.transition_admin_feature_state(
    CAST(:feature_id AS uuid), NULL, NULL, NULL, CAST(:expected_row_revision AS bigint),
    CAST(:reason_code AS text), CAST(:principal AS text), 'retire', NULL, NULL, NULL
)
"""
)

_INSERT_ITEM_SQL = text(
    """
INSERT INTO ops.mcst_theme_transition_items (
    batch_id, feature_id, dataset_key, action, target_feature_id, old_row_revision,
    transition_id, row_revision_after, merge_id, before_state, evidence
) VALUES (
    CAST(:batch_id AS uuid), CAST(:feature_id AS uuid), :dataset_key, :action,
    CAST(:target_feature_id AS uuid), :old_row_revision, :transition_id,
    :row_revision_after, CAST(:merge_id AS uuid), CAST(:before_state AS jsonb),
    CAST(:evidence AS jsonb)
)
RETURNING CAST(item_id AS text)
"""
)

#: 퇴역한 Feature를 가리키는 열린 dedup 검토 행은 더 판단할 것이 없다. 남겨 두면 나중의
#: ``merge_from_review``가 퇴역 Feature를 master로 고를 수 있다(R4 적대 리뷰). 중복이라고 표시만 한
#: 쌍(``accepted``)도 더는 병합할 수 없으니 닫는다. 닫기 전 값은 장부 ``evidence``에 남긴다.
_CLOSE_OPEN_REVIEWS_SQL = text(
    """
WITH open_reviews AS MATERIALIZED (
    SELECT review_id, status, reviewed_at, reviewed_by, decision_reason
      FROM ops.dedup_review_queue
     WHERE status IN ('pending', 'accepted')
       AND (feature_id_a = CAST(:feature_id AS uuid) OR feature_id_b = CAST(:feature_id AS uuid))
     ORDER BY review_id
       FOR UPDATE
)
UPDATE ops.dedup_review_queue AS q
   SET status = 'ignored', reviewed_at = now(), reviewed_by = :actor,
       decision_reason = 'ADR-121 transition retired ' || CAST(:feature_id AS text)
  FROM open_reviews AS o
 WHERE q.review_id = o.review_id
RETURNING to_jsonb(o) AS before
"""
)

_RECORD_EVENT_SQL = text(
    """
CALL feature.record_mcst_theme_transition_event(CAST(:item_id AS uuid), NULL, NULL)
"""
)


def _batch_idempotency_key(plan_sha256: str, batch_size: int, batch_index: int) -> str:
    return str(
        uuid.uuid5(_IDEMPOTENCY_NAMESPACE, f"{plan_sha256}:{batch_size}:{batch_index}")
    )


async def _transition_one(
    session: AsyncSession,
    *,
    item: TransitionPlanItem,
    batch_id: str,
    rule_version: str,
) -> TransitionItemOutcome:
    # P(protocol EX)는 batch 시작에 이미 쥐었다 — 여기서 다시 부르면 SQL 없이 돌아온다. 행 잠금보다
    # 먼저 부르는 것은 잠금 순서(P → 행)를 이 함수 안에서도 드러내려는 것이다.
    await lock_feature_curation_write(session)
    if (
        await session.execute(_ALREADY_TRANSITIONED_SQL, {"feature_id": item.feature_id})
    ).first() is not None:
        return TransitionItemOutcome(item.feature_id, item.action, "already_done")
    locked = {
        str(row["feature_id"]): row
        for row in (
            await session.execute(
                _LOCK_FEATURES_SQL,
                {"feature_id": item.feature_id, "target_feature_id": item.target_feature_id},
            )
        ).mappings()
    }
    state = locked.get(item.feature_id)
    if state is None or state["lifecycle_state"] != "active":
        return TransitionItemOutcome(item.feature_id, item.action, "stale_feature")
    if int(state["row_revision"]) != item.row_revision:
        return TransitionItemOutcome(
            item.feature_id,
            item.action,
            "stale_revision",
            f"plan {item.row_revision} != current {int(state['row_revision'])}",
        )
    if item.target_feature_id is not None:
        target = locked.get(item.target_feature_id)
        if (
            target is None
            or target["lifecycle_state"] != "active"
            or target["publication_state"] != "published"
            or target["quality_state"] != "valid"
        ):
            return TransitionItemOutcome(item.feature_id, item.action, "stale_target")
    before_state = (
        await session.execute(
            _BEFORE_STATE_SQL,
            {"feature_id": item.feature_id, "target_feature_id": item.target_feature_id},
        )
    ).scalar_one()

    merge_id: str | None = None
    merge_counts: dict[str, int] = {}
    if item.action == "retire":
        retired = (
            await session.execute(
                _RETIRE_SQL,
                {
                    "feature_id": item.feature_id,
                    "expected_row_revision": item.row_revision,
                    "reason_code": _RETIRE_REASON,
                    "principal": TRANSITION_ACTOR,
                },
            )
        ).mappings().one()
        transition_id = int(retired["o_transition_id"])
        row_revision_after = int(retired["o_row_revision"])
    else:
        assert item.target_feature_id is not None
        outcome = await apply_feature_merge(
            session,
            master_id=item.target_feature_id,
            loser_id=item.feature_id,
            merged_by=TRANSITION_ACTOR,
            reason=f"ADR-121 {item.action} ({rule_version})",
        )
        merge_id = outcome.merge_id
        merge_counts = {
            "source_links_moved": outcome.source_links_moved,
            "source_links_dropped": outcome.source_links_dropped,
            "gallery_images_moved": outcome.gallery_images_moved,
            "gallery_images_dropped": outcome.gallery_images_dropped,
        }
        transition = (
            await session.execute(
                _MERGE_TRANSITION_SQL,
                {"feature_id": item.feature_id, "old_row_revision": item.row_revision},
            )
        ).mappings().one()
        transition_id = int(transition["transition_id"])
        row_revision_after = int(transition["row_revision"])

    closed_reviews = sorted(
        (
            dict(before)
            for (before,) in (
                await session.execute(
                    _CLOSE_OPEN_REVIEWS_SQL,
                    {"feature_id": item.feature_id, "actor": TRANSITION_ACTOR},
                )
            ).all()
        ),
        key=lambda before: str(before["review_id"]),
    )
    item_id = str(
        (
            await session.execute(
                _INSERT_ITEM_SQL,
                {
                    "batch_id": batch_id,
                    "feature_id": item.feature_id,
                    "dataset_key": item.dataset_key,
                    "action": item.action,
                    "target_feature_id": item.target_feature_id,
                    "old_row_revision": item.row_revision,
                    "transition_id": transition_id,
                    "row_revision_after": row_revision_after,
                    "merge_id": merge_id,
                    "before_state": json.dumps(before_state, ensure_ascii=False, default=str),
                    "evidence": json.dumps(
                        {
                            "rule_version": rule_version,
                            **merge_counts,
                            "closed_reviews": closed_reviews,
                        }
                    ),
                },
            )
        ).scalar_one()
    )
    event = (
        await session.execute(_RECORD_EVENT_SQL, {"item_id": item_id})
    ).mappings().one()
    return TransitionItemOutcome(
        item.feature_id, item.action, "done", event_id=str(event["o_event_id"])
    )


async def execute_transition_batch(
    session: AsyncSession,
    *,
    plan: TransitionPlan,
    batch_size: int,
    batch_index: int,
    items: Sequence[TransitionPlanItem],
) -> TransitionBatchResult:
    """계획의 한 batch를 현재 transaction에서 실행한다. commit은 호출자 몫이다.

    batch의 정체는 ``(plan_sha256, batch_size, batch_index)``다 — 다른 크기로 다시 돌리면 batch는
    새로 잡히고, 이미 전환된 Feature는 ``already_done``으로 건너뛴다. 계획이 제외한
    ``(dataset_key, action)``의 행이 ``items``에 섞여 오면 아무것도 쓰지 않고 거부한다.
    """

    excluded = frozenset(plan.exclusions)
    for item in items:
        if (item.dataset_key, item.action) in excluded:
            raise ValueError(
                f"계획이 제외한 행은 실행하지 않는다: {item.dataset_key}:{item.action} "
                f"{item.feature_id}"
            )
    await lock_feature_curation_write(session)
    if (
        await session.execute(
            _BATCH_EXISTS_SQL,
            {
                "plan_sha256": plan.plan_sha256,
                "batch_size": batch_size,
                "batch_index": batch_index,
            },
        )
    ).first() is not None:
        return TransitionBatchResult(batch_index=batch_index, skipped_batch=True)

    idempotency_key = _batch_idempotency_key(plan.plan_sha256, batch_size, batch_index)
    await lock_domain_command(
        session,
        actor=TRANSITION_ACTOR,
        operation=TRANSITION_OPERATION,
        idempotency_key=idempotency_key,
    )
    claim = await create_domain_command_claim(
        session,
        actor=TRANSITION_ACTOR,
        operation=TRANSITION_OPERATION,
        idempotency_key=idempotency_key,
        request_fingerprint=canonical_domain_command_fingerprint(
            {
                "plan_sha256": plan.plan_sha256,
                "batch_size": batch_size,
                "batch_index": batch_index,
                "feature_ids": [item.feature_id for item in items],
            }
        ),
    )
    batch_id = str(
        (
            await session.execute(
                _INSERT_BATCH_SQL,
                {
                    "command_id": claim.command_id,
                    "plan_sha256": plan.plan_sha256,
                    "rule_version": plan.rule_version,
                    "batch_size": batch_size,
                    "batch_index": batch_index,
                },
            )
        ).scalar_one()
    )
    outcomes: list[TransitionItemOutcome] = []
    for item in items:
        try:
            async with session.begin_nested():
                outcomes.append(
                    await _transition_one(
                        session, item=item, batch_id=batch_id, rule_version=plan.rule_version
                    )
                )
        except MergeConflictError as exc:
            # 병합 전제가 깨진 것(다른 kind·다른 행사 회차·비활성 master) — 데이터 오류가 아니라
            # 계획이 낡은 것이다. 아무것도 쓰지 않았고 batch는 commit해도 된다.
            outcomes.append(
                TransitionItemOutcome(item.feature_id, item.action, "conflict", str(exc)[:200])
            )
        except (MergeError, DBAPIError) as exc:
            sqlstate = original_sqlstate(exc)
            if (
                isinstance(exc, DBAPIError)
                and sqlstate in {"23001", "23503"}
                and _DEDUP_CASE_LINK_FK in str(exc.orig)
            ):
                # runtime은 사건 표를 읽을 권한이 없어 미리 거르지 못한다. savepoint가 이 행만
                # 되돌렸으므로 batch의 나머지는 그대로 간다.
                outcomes.append(
                    TransitionItemOutcome(
                        item.feature_id, item.action, "conflict", "manual_provider_dedup_case"
                    )
                )
                continue
            outcomes.append(
                TransitionItemOutcome(
                    item.feature_id,
                    item.action,
                    "error",
                    f"{type(exc).__name__} sqlstate={sqlstate}"
                    if sqlstate
                    else type(exc).__name__ + ": " + str(exc)[:200],
                )
            )
    result = TransitionBatchResult(
        batch_index=batch_index, skipped_batch=False, outcomes=tuple(outcomes)
    )
    await create_domain_command_record(
        session,
        command_id=claim.command_id,
        response_status=200,
        response_body={"batch_id": batch_id, "counts": result.counts()},
        response_headers={},
    )
    return result


_PAIRS_SQL = text(
    """
SELECT CAST(i.feature_id AS text) AS old_id, CAST(i.target_feature_id AS text) AS new_id,
       old.lifecycle_state = 'retired' AND old.row_revision = i.row_revision_after AS old_ok,
       new.lifecycle_state = 'active' AS new_ok
  FROM ops.mcst_theme_transition_items AS i
  JOIN ops.mcst_theme_transition_batches AS b USING (batch_id)
  JOIN feature.features AS old ON old.feature_id = i.feature_id
  JOIN feature.features AS new ON new.feature_id = i.target_feature_id
 WHERE b.plan_sha256 = :plan_sha256
 ORDER BY CAST(i.feature_id AS text) COLLATE "C"
"""
)


async def list_transition_pairs(
    session: AsyncSession, *, plan_sha256: str
) -> tuple[tuple[str, str], ...]:
    """실행한 계획의 ``(내린 Feature, 남은 Feature)``. 하나라도 그 상태가 아니면 ``ValueError``.

    PinVi가 저장된 참조를 옮길 때 쓴다. 되돌렸거나 대상이 내려간 짝을 조용히 빼면 참조가 엉뚱한
    곳에 남으므로 전부 거부한다.
    """

    rows = (await session.execute(_PAIRS_SQL, {"plan_sha256": plan_sha256})).all()
    if not rows:
        raise ValueError("이 계획으로 합친 장소가 없다")
    stale = [row.old_id for row in rows if not (row.old_ok and row.new_ok)]
    if stale:
        raise ValueError(
            f"내린 장소가 되살아났거나 바뀌었거나 남은 장소가 내려간 짝 {len(stale)}개"
            f"(예: {', '.join(stale[:5])})"
        )
    return tuple((row.old_id, row.new_id) for row in rows)
