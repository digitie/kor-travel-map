"""공식 명단을 같은 적재 트랜잭션에서 collection membership으로 넣는다."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.core.snapshot_shrink import (
    DEFAULT_SNAPSHOT_SHRINK_GUARD,
    SnapshotShrinkGuard,
    SnapshotShrinkRefused,
)
from kortravelmap.dto import FeatureBundle

# 산은 공식 100대 명산 디렉터리로만 식별한다. 대표 코스는 봉우리로 바꾸지 않는다.
# 수집 역할은 컬렉션을 조회만 한다. 공개 스냅샷은 항목 revision을 포함한 item_set_hash로 갱신된다.
# 갱신은 원천 기록 키(제공자 소유 필드)만 같은 원천 개체의 현재 기록으로 옮긴다. 운영자가 고친 값,
# 상태, 연결 결정은 그대로 둔다. 키를 옮기지 않으면 원천의 한 칸만 바뀌어도 공개 조건에서 빠져
# 돌아오지 않는다. 운영자가 제외·거절한 항목과 원천과 다른 Feature를 가리키는 항목은
# 건드리지 않는다.
_INSERT = text("""
WITH added AS (
    INSERT INTO feature.curation_items
        (collection_id, feature_id, external_item_id, external_component_id,
         place_name, address_hint, status, curation_relation, source_record_key,
         item_title, accepted_link_decision_id)
    SELECT c.collection_id, link.feature_id, :external_id, 'primary',
           :name, :address, 'included', 'primary_stop', rec.source_record_key,
           :name, CASE WHEN link.feature_id IS NOT NULL THEN gen_random_uuid() END
    FROM feature.curation_collections c
    LEFT JOIN provider_sync.source_records rec ON rec.source_record_key=:source_key
    LEFT JOIN provider_sync.source_links link ON link.source_entity_key=rec.source_entity_key
        AND link.source_role='primary'
    WHERE c.collection_key=:collection AND c.archived_at IS NULL
    ON CONFLICT (collection_id,external_item_id,external_component_id) DO NOTHING
    RETURNING curation_item_id,feature_id,source_record_key,
              accepted_link_decision_id,external_item_id
), decisions AS (
    INSERT INTO feature.curation_link_decisions (
        decision_id,curation_item_id,feature_id,decision_kind,match_basis,
        resolver_version,evidence,actor
    )
    SELECT accepted_link_decision_id,curation_item_id,feature_id,'accepted','source_rule',
           'official-travel-v1',jsonb_build_object('source_record_key',source_record_key,
           'external_item_id',external_item_id),'system:travel-content'
    FROM added WHERE feature_id IS NOT NULL
)
UPDATE feature.curation_items i
SET source_record_key=rec.source_record_key, source_updated_at=clock_timestamp(),
    updated_at=clock_timestamp(), row_revision=i.row_revision+1
FROM feature.curation_collections c, provider_sync.source_records rec,
     provider_sync.source_records prior, provider_sync.source_entity_heads head
WHERE c.collection_key=:collection AND c.archived_at IS NULL
  AND i.collection_id=c.collection_id AND i.archived_at IS NULL AND i.status='included'
  AND rec.source_record_key=:source_key AND prior.source_record_key=i.source_record_key
  AND rec.source_entity_key=prior.source_entity_key
  AND head.current_source_record_key=rec.source_record_key
  AND head.source_entity_key=rec.source_entity_key
  AND rec.source_record_key<>prior.source_record_key
  AND EXISTS (SELECT 1 FROM provider_sync.source_links link
              WHERE link.source_entity_key=rec.source_entity_key
                AND link.feature_id=i.feature_id)
""")


async def advance_pinned_memberships(
    session: AsyncSession, dataset: str, previous_key: str, current_key: str
) -> None:
    """원천의 현재 기록이 바뀌면 그 원천에 고정된 항목의 버전을 올린다.

    공개 조건은 항목에 고정된 키와 원천의 현재 키가 같아야 한다. 그래서 현재 기록이 바뀌는 순간
    이전 키의 항목은 공개에서 빠지고 새 키의 항목은 다시 보인다. 뒤이은 갱신이 키를 옮기지 못하는
    항목도 버전 없이 사라지면 PinVi가 같은 버전의 다른 내용으로 보고 거절한다. 누가 고쳤는지는
    가리지 않는다.
    """
    await session.execute(
        text("""
        UPDATE feature.curation_items AS i
        SET row_revision = i.row_revision + 1
        FROM feature.curation_collections AS c
        WHERE c.collection_key = :collection AND i.collection_id = c.collection_id
          AND i.source_record_key IN (:previous_key, :current_key)
          AND i.status = 'included' AND i.archived_at IS NULL AND i.source_present
        """),
        {
            "collection": (
                "forest-top-100" if dataset == "krmount_courses" else "visiting-breweries"
            ),
            "previous_key": previous_key,
            "current_key": current_key,
        },
    )


async def seed_travel_items(session: AsyncSession, batch: Sequence[FeatureBundle]) -> None:
    """feature-curation-write 잠금 안에서만 호출한다."""
    # 산마다 첫 코스만 추가된다. 기존 대표 원천이 뒤에 올 수 있어 갱신 후보는
    # 산명이 아닌 원천 식별자로 구분하고 SQL에서 기존 연결과 같은 원천만 갱신한다.
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for bundle in batch:
        src = bundle.source_record
        if src.dataset_key == "krmount_courses":
            name = src.raw_data.get("mountain_name")
            if not name or src.raw_data.get("dataset_id") != "15098177":
                continue
            rows[src.dataset_key, src.source_entity_id] = dict(
                collection="forest-top-100",
                external_id=f"15098177:{name}",
                name=name,
                address=None,
                source_key=src.source_record_key,
            )
        elif src.dataset_key == "datagokr_visiting_breweries":
            rows[src.dataset_key, src.source_entity_id] = dict(
                collection="visiting-breweries",
                external_id=f"15048756:{src.source_entity_id}",
                name=bundle.feature.name,
                address=bundle.feature.address.road or bundle.feature.address.legal,
                source_key=src.source_record_key,
            )
    if rows:
        await session.execute(_INSERT, list(rows.values()))


# 시스템이 연결한 항목 중 이번 명단과 표시 상태가 어긋난 것. ``i``는 호출한 문장이 연다.
_SYSTEM_BREWERY_ITEMS = """
        feature.curation_collections c, feature.curation_link_decisions d
        WHERE c.collection_key = 'visiting-breweries' AND c.archived_at IS NULL
          AND i.collection_id = c.collection_id AND i.archived_at IS NULL
          AND i.external_component_id = 'primary' AND i.external_item_id LIKE '15048756:%'
          AND i.status = 'included' AND i.operator_updated_at IS NULL
          AND d.decision_id = i.accepted_link_decision_id
          AND d.actor = 'system:travel-content' AND d.resolver_version = 'official-travel-v1'
          AND i.source_present <> (i.external_item_id = ANY(CAST(:ids AS text[])))
"""


async def reconcile_brewery_memberships(
    session: AsyncSession,
    entity_ids: set[str],
    *,
    shrink_guard: SnapshotShrinkGuard | None = DEFAULT_SNAPSHOT_SHRINK_GUARD,
) -> None:
    """전체 명단 적재 후 시스템이 연결한 항목만 숨기거나 복원한다.

    형식은 맞지만 잘린 명단이 오면 대부분이 한 번에 숨는다. 이번 명단과 숨길 항목을 더한 수에서
    숨길 항목이 가드 비율을 넘으면
    :class:`~kortravelmap.core.snapshot_shrink.SnapshotShrinkRefused`를 던져 적재째 되감는다.
    양조장은 이름과 주소로 구분하므로 주소 표기만 바뀐 곳도 숨길 항목에 든다.
    ``shrink_guard=None``은 운영자가 원천의 감소를 확인한 실행에서만 쓴다.
    """
    if not entity_ids:
        return
    params = {"ids": [f"15048756:{key}" for key in entity_ids]}
    if shrink_guard is not None:
        hidden = await session.scalar(
            text(
                "SELECT count(*) FROM feature.curation_items i,"
                + _SYSTEM_BREWERY_ITEMS
                + " AND i.source_present"
            ),
            params,
        )
        listed, hiding = len(entity_ids), int(hidden or 0)
        reason = shrink_guard.refusal(previous=listed + hiding, current=listed)
        if reason is not None:
            raise SnapshotShrinkRefused(
                f"이번 명단 {listed}곳, 숨길 항목 {hiding}건(주소 표기가 바뀐 곳 포함). {reason}",
                previous=listed + hiding,
                current=listed,
            )
    await session.execute(
        text(
            """
        UPDATE feature.curation_items i
        SET source_present = NOT i.source_present, source_updated_at = clock_timestamp(),
            updated_at = clock_timestamp(), row_revision = i.row_revision + 1
        FROM """
            + _SYSTEM_BREWERY_ITEMS
        ),
        params,
    )
