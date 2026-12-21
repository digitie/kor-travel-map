"""공식 명단을 같은 적재 트랜잭션에서 collection membership으로 넣는다."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.dto import FeatureBundle

# 산은 공식 100대 명산 디렉터리로만 식별한다. 대표 코스는 봉우리로 바꾸지 않는다.
# 운영자가 연결하거나 제외한 item을 다시 쓰지 않는다.
# 수집 역할은 컬렉션을 조회만 한다. 공개 스냅샷은 항목 revision을 포함한 item_set_hash로 갱신된다.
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
SET source_record_key=rec.source_record_key, source_updated_at=now(),
    updated_at=now(), row_revision=i.row_revision+1
FROM feature.curation_collections c, provider_sync.source_records rec,
     provider_sync.source_records prior, provider_sync.source_entity_heads head,
     feature.curation_link_decisions decision
WHERE c.collection_key=:collection AND c.archived_at IS NULL
  AND i.collection_id=c.collection_id AND i.external_item_id=:external_id
  AND i.external_component_id='primary' AND i.archived_at IS NULL
  AND i.status='included' AND i.operator_updated_at IS NULL
  AND decision.decision_id=i.accepted_link_decision_id
  AND decision.resolver_version='official-travel-v1'
  AND rec.source_record_key=:source_key AND prior.source_record_key=i.source_record_key
  AND rec.source_entity_key=prior.source_entity_key
  AND head.current_source_record_key=rec.source_record_key
  AND head.source_entity_key=rec.source_entity_key
  AND rec.source_record_key<>prior.source_record_key
""")


async def advance_edited_membership(
    session: AsyncSession, dataset: str, previous_key: str, current_key: str
) -> None:
    """원천 전환으로 편집 항목이 숨겨지거나 다시 보일 때만 버전을 올린다.

    공개 조건은 항목에 고정된 키와 원천의 현재 키가 같아야 한다. 운영자가
    편집한 내용, 연결 결정과 고정 키는 그대로 두고 이전 키로의 복귀도 처리한다.
    """
    await session.execute(
        text("""
        UPDATE feature.curation_items AS i
        SET row_revision = i.row_revision + 1
        FROM feature.curation_collections AS c
        WHERE c.collection_key = :collection AND i.collection_id = c.collection_id
          AND i.source_record_key IN (:previous_key, :current_key)
          AND i.operator_updated_at IS NOT NULL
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
                address=bundle.feature.address.road,
                source_key=src.source_record_key,
            )
    if rows:
        await session.execute(_INSERT, list(rows.values()))


async def reconcile_brewery_memberships(session: AsyncSession, entity_ids: set[str]) -> None:
    """전체 명단 적재 후 시스템이 연결한 항목만 숨기거나 복원한다."""
    if not entity_ids:
        return
    await session.execute(
        text("""
        UPDATE feature.curation_items i
        SET source_present = NOT i.source_present, source_updated_at = now(),
            updated_at = now(), row_revision = i.row_revision + 1
        FROM feature.curation_collections c, feature.curation_link_decisions d
        WHERE c.collection_key = 'visiting-breweries' AND c.archived_at IS NULL
          AND i.collection_id = c.collection_id AND i.archived_at IS NULL
          AND i.external_component_id = 'primary' AND i.external_item_id LIKE '15048756:%'
          AND i.status = 'included' AND i.operator_updated_at IS NULL
          AND d.decision_id = i.accepted_link_decision_id
          AND d.actor = 'system:travel-content' AND d.resolver_version = 'official-travel-v1'
          AND i.source_present <> (i.external_item_id = ANY(CAST(:ids AS text[])))
        """),
        {"ids": [f"15048756:{key}" for key in entity_ids]},
    )
