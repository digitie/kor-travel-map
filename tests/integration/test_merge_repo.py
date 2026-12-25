"""``test_merge_repo`` — dedup 수동 병합 1차 함수 (ADR-016, Sprint 4a).

``merge_from_review``/``apply_feature_merge``가 실 PostGIS에서:
① loser source_link를 master로 재지정(+ 충돌 link drop)
② loser curation item을 master로 재지정(+ 동일 item 충돌 drop)
③ loser feature soft-delete ④ ``feature_merge_history`` 기록
⑤ ``dedup_review_queue`` ``merged`` 전이 하는지 검증.

T-VN-39 재키(alembic 309) 뒤 ``feature.features.feature_id``와 그것을 참조하는
``source_links`` · ``curation_items`` · ``dedup_review_queue`` · ``feature_merge_history``
· ``feature_overrides``가 전부 **uuid**다. 그래서 이 모듈의 두 Feature는 고정
UUIDv7 상수로 심고, raw SQL은 그 값을 리터럴로 박지 않고 :data:`_FEATURE_IDS`를
bind parameter로 받는다 — 값이 두 벌이 되면 한쪽만 고치는 드리프트가 생긴다.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.infra import merge_repo as _merge_repo
from kortravelmap.infra.admin_feature_repo import merge_dedup_review, set_dedup_review_decision
from kortravelmap.infra.curation_repo import (
    ResolvedCurationImportRow,
    add_curation_item,
    import_curation_rows,
    update_curation_item,
)
from kortravelmap.infra.mcst_theme_transition_repo import _RETIRE_SQL
from kortravelmap.infra.merge_repo import (
    MergeConflictError,
    MergeNotFoundError,
)
from kortravelmap.infra.models import (
    DedupReviewQueueRow,
    FeatureRow,
    SourceEntityHeadRow,
    SourceEntityRow,
    SourceLinkRow,
    SourceRecordRow,
)
from tests.integration.conftest import as_api_runtime

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


# ── 모든 merge 호출은 실제 API runtime role로 ────────────────────────────────
#
# 0222가 merge procedure에 0214와 같은 executor 게이트를 넣었다(admin executor만). 컨테이너
# superuser는 그 게이트에 걸리고, 애초에 superuser는 ACL을 안 봐서 fence 회귀를 못 잡는다
# (그래서 PR #994의 P1이 CI 초록·prod 빨강이었다). 그래서 이 모듈의 merge 호출 21곳은 전부
# `as_api_runtime`으로 감싼다. savepoint 안에서 감싸므로 merge가 예외를 내도(테스트가 기대하는
# MergeError 등) LOCAL authorization이 함께 되돌아가 뒤따르는 superuser 검증 SQL이 깨지지 않는다.


async def merge_from_review(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
    async with session.begin_nested(), as_api_runtime(session):
        return await _merge_repo.merge_from_review(session, *args, **kwargs)


async def apply_feature_merge(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
    async with session.begin_nested(), as_api_runtime(session):
        return await _merge_repo.apply_feature_merge(session, *args, **kwargs)

_CAT = "01070100"
_FETCHED = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

#: 병합 쌍의 정본 키. ``ops.dedup_review_queue``의 canonical 제약이
#: ``feature_id_a < feature_id_b``를 **uuid 비교**로 강제하므로 loser가 작아야
#: 한다(종전 ``'f_loser' < 'f_master'``가 문자열로 성립했던 것과 같은 순서다).
#: master 선정은 이 순서가 아니라 좌표 보유 여부가 정한다(ADR-016 1순위).
_F_LOSER = "00000000-0000-7000-8000-0000000c0001"
_F_MASTER = "00000000-0000-7000-8000-0000000c0002"
_F_THEME_REUSE = "00000000-0000-7000-8000-0000000c0003"

#: raw SQL이 위 세 값을 받는 bind parameter 묶음. ``text()``는 쓰지 않는 key를
#: 무시하므로 문장마다 골라 담을 필요 없이 그대로 넘길 수 있다.
_FEATURE_IDS = {
    "master_id": _F_MASTER,
    "loser_id": _F_LOSER,
    "theme_reuse_id": _F_THEME_REUSE,
}


def _feature(feature_id: str, *, with_coord: bool) -> FeatureRow:
    from geoalchemy2 import WKTElement

    return FeatureRow(
        feature_id=feature_id,
        kind="place",
        name="불국사",
        category=_CAT,
        coord=WKTElement("POINT(129.3320 35.7900)", srid=4326) if with_coord else None,
    )


def _source_entity(key: str, provider_dataset_id: int) -> SourceEntityRow:
    return SourceEntityRow(
        source_entity_key=key,
        provider_dataset_id=provider_dataset_id,
        source_entity_type="t",
        source_entity_id=key,
        first_seen_at=_FETCHED,
        last_seen_at=_FETCHED,
    )


def _source_record(key: str, *, source_entity_key: str) -> SourceRecordRow:
    return SourceRecordRow(
        source_record_key=key,
        source_entity_key=source_entity_key,
        raw_payload_hash=key.encode("utf-8").hex(),
        raw_data={},
        fetched_at=_FETCHED,
        imported_at=_FETCHED,
    )


def _link(feature_id: str, entity_key: str, *, primary: bool = True) -> SourceLinkRow:
    return SourceLinkRow(
        feature_id=feature_id,
        source_entity_key=entity_key,
        source_role="primary" if primary else "enrichment",
        match_method="natural_key",
        confidence=100,
    )


async def _seed_provider_dataset(
    session: AsyncSession, *, provider: str, dataset_key: str
) -> int:
    return int(
        (
            await session.execute(
                text(
                    """
                    INSERT INTO provider_sync.provider_datasets (
                        provider, dataset_key, display_name, source_kind
                    ) VALUES (
                        :provider, :dataset_key, :display_name, 'manual'
                    )
                    ON CONFLICT (provider, dataset_key) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        is_active = true
                    RETURNING provider_dataset_id
                    """
                ),
                {
                    "provider": provider,
                    "dataset_key": dataset_key,
                    "display_name": f"{provider}/{dataset_key}",
                },
            )
        ).scalar_one()
    )


async def _seed_curated_source(
    session: AsyncSession,
    *,
    provider_dataset_id: int,
    source_name: str,
) -> None:
    """T-VN-40 import가 요구하는 retained source catalog를 준비한다."""

    await session.execute(
        text(
            """
            INSERT INTO feature.curated_sources (
                provider_dataset_id, source_name, source_kind,
                update_cycle, provider_status, metadata
            ) VALUES (
                :provider_dataset_id, :source_name, 'manual',
                'unknown', 'manual_only', '{}'::jsonb
            )
            ON CONFLICT (provider_dataset_id) DO NOTHING
            """
        ),
        {
            "provider_dataset_id": provider_dataset_id,
            "source_name": source_name,
        },
    )


async def _seed_pair(engine: AsyncEngine) -> str:
    """master(좌표 O) + loser(좌표 X) + source_links(충돌 SR 포함) + 큐 1행 적재.

    반환: 생성된 ``review_id``. SE1은 양쪽 모두 링크(충돌), SE2는 loser 전용.
    """
    async with AsyncSession(engine) as session, session.begin():
        session.add(_feature(_F_MASTER, with_coord=True))
        session.add(_feature(_F_LOSER, with_coord=False))
        mois_dataset_id = await _seed_provider_dataset(
            session, provider="merge-test-mois", dataset_key="d"
        )
        visitkorea_dataset_id = await _seed_provider_dataset(
            session, provider="merge-test-visitkorea", dataset_key="d"
        )
        entity_1 = _source_entity("SE1", mois_dataset_id)
        entity_2 = _source_entity("SE2", visitkorea_dataset_id)
        session.add(entity_1)
        session.add(entity_2)
        await session.flush()
        session.add(_source_record("SR1", source_entity_key="SE1"))
        session.add(_source_record("SR2", source_entity_key="SE2"))
        await session.flush()
        session.add_all(
            (
                SourceEntityHeadRow(
                    source_entity_key="SE1",
                    current_source_record_key="SR1",
                    observed_at=_FETCHED,
                ),
                SourceEntityHeadRow(
                    source_entity_key="SE2",
                    current_source_record_key="SR2",
                    observed_at=_FETCHED,
                ),
            )
        )
        await session.flush()
        session.add(_link(_F_MASTER, "SE1"))
        session.add(_link(_F_LOSER, "SE1", primary=False))  # 충돌 — master 보유
        session.add(_link(_F_LOSER, "SE2"))  # loser 전용 — 이동 대상
        await session.execute(
            text(
                """
                WITH theme AS (
                    INSERT INTO feature.curated_themes (
                        theme_slug, theme_name, theme_group
                    ) VALUES ('merge-test', '병합 테스트', 'test')
                    RETURNING theme_id
                ), collection AS (
                    INSERT INTO feature.curation_collections (
                        collection_key, theme_id, title
                    )
                    SELECT 'merge-test:2026', theme_id, '병합 테스트 2026'
                    FROM theme
                    RETURNING collection_id
                )
                INSERT INTO feature.curation_items (
                    collection_id, feature_id, external_item_id,
                    external_component_id, place_name, status
                )
                SELECT
                    collection_id, CAST(:master_id AS uuid), 'shared', 'component-01',
                    '마스터 장소', 'included'
                FROM collection
                UNION ALL
                SELECT
                    collection_id, CAST(:loser_id AS uuid), 'shared', 'component-02',
                    '병합 대상 장소', 'included'
                FROM collection
                UNION ALL
                SELECT
                    collection_id, CAST(:loser_id AS uuid), 'loser-only', 'primary',
                    '병합 대상 장소', 'included'
                FROM collection
                """
            ),
            _FEATURE_IDS,
        )
        row = DedupReviewQueueRow(
            feature_id_a=_F_LOSER,
            feature_id_b=_F_MASTER,
            total_score=90,
            name_score=95,
            spatial_score=88,
            category_score=80,
        )
        session.add(row)
        await session.flush()
        return str(row.review_id)


async def _purge_curation_test_provenance(
    session: AsyncSession,
    *,
    theme_slugs: tuple[str, ...],
) -> None:
    """DB owner인 테스트 teardown만 immutable trigger를 끄고 leaf-first 정리한다."""

    item_ids = [
        str(row[0])
        for row in (
            await session.execute(
                text(
                    """
                    SELECT item.curation_item_id::text
                    FROM feature.curation_items AS item
                    JOIN feature.curation_collections AS collection
                      ON collection.collection_id = item.collection_id
                    JOIN feature.curated_themes AS theme
                      ON theme.theme_id = collection.theme_id
                    WHERE theme.theme_slug = ANY(CAST(:theme_slugs AS text[]))
                    """
                ),
                {"theme_slugs": list(theme_slugs)},
            )
        ).all()
    ]
    if not item_ids:
        return
    immutable_tables = (
        "curation_import_batches",
        "curation_import_rows",
        "curation_link_decisions",
    )
    for table_name in immutable_tables:
        await session.execute(
            text(
                f"ALTER TABLE feature.{table_name} "
                f"DISABLE TRIGGER trg_{table_name}_append_only"
            )
        )
    await session.execute(
        text(
            """
            UPDATE feature.curation_items
            SET current_import_row_id = NULL,
                accepted_link_decision_id = NULL
            WHERE curation_item_id = ANY(CAST(:item_ids AS uuid[]))
            """
        ),
        {"item_ids": item_ids},
    )
    while True:
        deleted = (
            await session.execute(
                text(
                    """
                    DELETE FROM feature.curation_link_decisions AS decision
                    WHERE decision.curation_item_id =
                          ANY(CAST(:item_ids AS uuid[]))
                      AND NOT EXISTS (
                          SELECT 1
                          FROM feature.curation_link_decisions AS child
                          WHERE child.supersedes_decision_id =
                                decision.decision_id
                      )
                    RETURNING decision.decision_id
                    """
                ),
                {"item_ids": item_ids},
            )
        ).all()
        if not deleted:
            break
    await session.execute(
        text(
            """
            DELETE FROM feature.curation_import_rows
            WHERE curation_item_id = ANY(CAST(:item_ids AS uuid[]))
            """
        ),
        {"item_ids": item_ids},
    )
    await session.execute(
        text(
            """
            DELETE FROM feature.curation_import_batches AS batch
            WHERE NOT EXISTS (
                SELECT 1
                FROM feature.curation_import_rows AS import_row
                WHERE import_row.import_batch_id = batch.import_batch_id
            )
            """
        )
    )
    for table_name in reversed(immutable_tables):
        await session.execute(
            text(
                f"ALTER TABLE feature.{table_name} "
                f"ENABLE TRIGGER trg_{table_name}_append_only"
            )
        )


async def _links_of(engine: AsyncEngine, feature_id: str) -> set[str]:
    async with AsyncSession(engine) as session:
        result = await session.execute(
            select(SourceLinkRow.source_entity_key).where(SourceLinkRow.feature_id == feature_id)
        )
        return {r[0] for r in result}


async def _feature_axes(engine: AsyncEngine, feature_id: str) -> tuple[str, str, str]:
    """Feature의 (lifecycle, publication, quality) 3축을 읽는다.

    0097이 ``status``/``deleted_at``을 물리 삭제했다. 이 헬퍼가 돌려주던
    ``(status, deleted_at IS NOT NULL)`` 쌍은 두 축으로 갈라졌다 —
    ``deleted_at IS NULL``이 ``lifecycle_state='active'``이고, ``status='active'``는
    세 축이 모두 공개값인 상태다. 병합이 어느 축을 건드렸는지 구분해서 봐야 하므로
    쌍이 아니라 축 3개를 그대로 돌려준다.
    """

    async with AsyncSession(engine) as session:
        row = (
            await session.execute(
                select(
                    FeatureRow.lifecycle_state,
                    FeatureRow.publication_state,
                    FeatureRow.quality_state,
                ).where(FeatureRow.feature_id == feature_id)
            )
        ).one()
        return (row[0], row[1], row[2])


async def _is_on_public_surface(engine: AsyncEngine, feature_id: str) -> bool:
    """``feature.public_features``에 그 Feature가 실재하는지.

    "공개 표면에 보인다"의 정본 술어는 0097이 만든 이 view다. 테스트가 축 3개를
    손으로 조합해 공개 여부를 흉내 내면 view 정의가 바뀔 때 조용히 갈라지므로,
    공개 여부는 view 실재로만 단언한다.
    """

    async with AsyncSession(engine) as session:
        return bool(
            (
                await session.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM feature.public_features "
                        "WHERE feature_id = :feature_id)"
                    ),
                    {"feature_id": feature_id},
                )
            ).scalar_one()
        )




async def _wait_for_application_lock(
    observer: AsyncSession,
    *,
    application_name: str,
) -> None:
    for _ in range(50):
        await observer.execute(text("SELECT pg_stat_clear_snapshot()"))
        waiting = (
            await observer.execute(
                text(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM pg_stat_activity "
                    "WHERE application_name = :application_name "
                    "AND wait_event_type = 'Lock'"
                    ")"
                ),
                {"application_name": application_name},
            )
        ).scalar_one()
        if waiting:
            return
        await asyncio.sleep(0.02)
    pytest.fail(f"{application_name} did not wait on a lock")


async def _merge_from_review_with_short_lock_timeout(session: AsyncSession, review_id: str) -> None:
    await session.execute(text("SET LOCAL lock_timeout = '100ms'"))
    await merge_from_review(session, review_id)


@pytest.fixture
async def seeded(pg_container: object, migrated_engine: AsyncEngine) -> object:
    """병합 대상 1쌍 적재 + teardown TRUNCATE. 반환: review_id."""
    review_id = await _seed_pair(migrated_engine)
    yield review_id
    async with AsyncSession(migrated_engine) as session, session.begin():
        await _purge_curation_test_provenance(
            session,
            theme_slugs=(
                "merge-test",
                "legacy-merge-conflict",
                "legacy-merge-loser-only",
                "legacy-merge-conflict-renamed",
                "legacy-merge-loser-only-renamed",
            ),
        )
        for statement in (
            "DELETE FROM ops.feature_merge_history "
            "WHERE master_feature_id IN (:master_id, :loser_id) "
            "OR loser_feature_id IN (:master_id, :loser_id)",
            "DELETE FROM ops.dedup_review_queue "
            "WHERE feature_id_a IN (:master_id, :loser_id) "
            "OR feature_id_b IN (:master_id, :loser_id)",
            "DELETE FROM feature.curation_collections "
            "WHERE theme_id IN ("
            "SELECT theme_id FROM feature.curated_themes "
            "WHERE theme_slug IN ("
            "'merge-test','legacy-merge-conflict','legacy-merge-loser-only'"
            ",'legacy-merge-conflict-renamed'"
            ",'legacy-merge-loser-only-renamed'"
            "))",
            "DELETE FROM feature.curated_themes "
            "WHERE theme_slug IN ("
            "'merge-test','legacy-merge-conflict','legacy-merge-loser-only'"
            ",'legacy-merge-conflict-renamed'"
            ",'legacy-merge-loser-only-renamed'"
            ")",
            "DELETE FROM feature.curated_sources "
            "WHERE provider_dataset_id IN ("
            "SELECT provider_dataset_id FROM provider_sync.provider_datasets "
            "WHERE provider IN ('merge-test-mois', 'merge-test-visitkorea', "
            "'merge-test-provider'))",
            "DELETE FROM provider_sync.source_links "
            "WHERE feature_id IN (:master_id, :loser_id)",
            "DELETE FROM provider_sync.source_entity_heads "
            "WHERE source_entity_key IN ('SE1', 'SE2')",
            "DELETE FROM provider_sync.source_records "
            "WHERE source_record_key IN ('SR1', 'SR2')",
            "DELETE FROM provider_sync.source_entities "
            "WHERE source_entity_key IN ('SE1', 'SE2')",
            "DELETE FROM feature.features "
            "WHERE feature_id IN (:master_id, :loser_id, :theme_reuse_id)",
            "DELETE FROM provider_sync.provider_datasets "
            "WHERE provider IN ('merge-test-mois', 'merge-test-visitkorea', "
            "'merge-test-provider')",
        ):
            await session.execute(text(statement), _FEATURE_IDS)


async def test_merge_from_review_full_flow(seeded: str, migrated_engine: AsyncEngine) -> None:
    review_id = seeded
    async with AsyncSession(migrated_engine) as session, session.begin():
        outcome = await merge_from_review(session, review_id, merged_by="op-1", reason="dup")

    # 좌표 보유 master 선정 (ADR-016 1순위).
    # ``MergeOutcome``의 두 필드는 **바깥 계약이라 여전히 ``str``**이다 — 재키가 바꾼
    # 것은 값의 출처(legacy ``f_*`` → canonical uuid)뿐이고 표기는 text로 남는다.
    # ``merge_repo``가 그 계약을 SQL projection의 ``CAST(feature_id AS text)``로 지킨다.
    # 여기서 ``str(...)``로 감싸면 드라이버가 준 ``uuid.UUID``가 새 들어와도 통과해
    # 계약이 깨진 것을 못 본다 — 그래서 받은 값을 그대로 비교한다.
    assert outcome.master_feature_id == _F_MASTER
    assert outcome.loser_feature_id == _F_LOSER
    # SE2 이동(1), 충돌 SE1 drop(1).
    assert outcome.source_links_moved == 1
    assert outcome.source_links_dropped == 1
    assert outcome.queue_updated is True

    # master는 SE1+SE2 보유, loser는 링크 없음.
    assert await _links_of(migrated_engine, _F_MASTER) == {"SE1", "SE2"}
    assert await _links_of(migrated_engine, _F_LOSER) == set()
    async with AsyncSession(migrated_engine) as session:
        items = (
            await session.execute(
                text(
                    """
                    SELECT feature_id::text, external_item_id
                    FROM feature.curation_items
                    WHERE collection_id = (
                        SELECT collection_id
                        FROM feature.curation_collections
                        WHERE collection_key = 'merge-test:2026'
                    )
                      AND archived_at IS NULL
                    ORDER BY external_item_id
                    """
                )
            )
        ).all()
    assert items == [
        (_F_MASTER, "loser-only"),
        (_F_MASTER, "shared"),
    ]

    async with AsyncSession(migrated_engine) as session:
        loser_memberships = (
            await session.execute(
                text(
                    "SELECT count(*) FROM feature.curation_items "
                    "WHERE feature_id = :loser_id"
                ),
                _FEATURE_IDS,
            )
        ).scalar_one()
    assert loser_memberships == 0
    # loser는 T-VN-34 typed lifecycle transition으로 retire/suppress된다.
    async with AsyncSession(migrated_engine) as session:
        loser_axes = (
            await session.execute(
                text(
                    """
                    SELECT lifecycle_state, publication_state, quality_state
                    FROM feature.features WHERE feature_id = :loser_id
                    """
                ),
                _FEATURE_IDS,
            )
        ).one()
    assert tuple(loser_axes) == ("retired", "suppressed", "valid")
    # master는 transition writer가 건드리지 않는다. legacy `status='active'`가
    # 뜻하던 상태는 3축에서 (active, published, valid)이고, 그 셋이 곧 공개 projection
    # 술어이므로 "축이 그대로다"와 "공개 표면에 그대로 있다"를 함께 못 박는다.
    assert await _feature_axes(migrated_engine, _F_MASTER) == (
        "active",
        "published",
        "valid",
    )
    assert await _is_on_public_surface(migrated_engine, _F_MASTER) is True
    # loser는 반대로 공개 표면에서 사라져야 한다(legacy `deleted_at IS NOT NULL`).
    assert await _is_on_public_surface(migrated_engine, _F_LOSER) is False

    # feature_merge_history 1행 + 큐 merged.
    async with AsyncSession(migrated_engine) as session:
        hist = (
            await session.execute(
                text(
                    "SELECT master_feature_id::text, loser_feature_id::text, "
                    "score, merged_by, review_id FROM ops.feature_merge_history"
                )
            )
        ).one()
        assert hist[0] == _F_MASTER
        assert hist[1] == _F_LOSER
        assert float(hist[2]) == 90.0
        assert hist[3] == "op-1"
        assert str(hist[4]) == review_id
        qstatus = (
            await session.execute(
                text("SELECT status, reviewed_by FROM ops.dedup_review_queue WHERE review_id = :k"),
                {"k": review_id},
            )
        ).one()
        assert qstatus[0] == "merged"
        assert qstatus[1] == "op-1"
        override = (
            await session.execute(
                text(
                    """
                    SELECT override_value, prevent_provider_reactivation, reason, created_by
                    FROM ops.feature_overrides
                    WHERE feature_id = :loser_id
                      AND field_path = 'lifecycle_state'
                      AND status = 'active'
                    """
                ),
                _FEATURE_IDS,
            )
        ).one()
        assert override[0] == "retired"
        assert override[1] is True
        assert override[2] == "dup"
        assert override[3] == "op-1"


async def test_merge_keeps_legacy_and_provenance_less_links_fail_closed(
    seeded: str,
    migrated_engine: AsyncEngine,
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        state = (
            await session.execute(
                text(
                    """
                    SELECT
                        collection_id::text,
                        curation_item_id::text
                    FROM feature.curation_items
                    WHERE feature_id = :loser_id
                      AND external_item_id = 'loser-only'
                    """
                ),
                _FEATURE_IDS,
            )
        ).one()
        legacy_decision_id = str(
            (
                await session.execute(
                    text(
                        """
                        INSERT INTO feature.curation_link_decisions (
                            curation_item_id,
                            feature_id,
                            decision_kind,
                            match_basis,
                            resolver_version,
                            evidence,
                            actor
                        ) VALUES (
                            CAST(:item_id AS uuid),
                            :loser_id,
                            'accepted',
                            'legacy_unattributed',
                            'pre-0072-unknown',
                            '{"fixture":"legacy"}'::jsonb,
                            'migration:0072'
                        )
                        RETURNING decision_id::text
                        """
                    ),
                    {"item_id": state.curation_item_id, **_FEATURE_IDS},
                )
            ).scalar_one()
        )
        await session.execute(
            text(
                """
                UPDATE feature.curation_items
                SET accepted_link_decision_id =
                        CAST(:decision_id AS uuid)
                WHERE curation_item_id = CAST(:item_id AS uuid)
                """
            ),
            {
                "decision_id": legacy_decision_id,
                "item_id": state.curation_item_id,
            },
        )
        provenance_less_item_id = str(
            (
                await session.execute(
                    text(
                        """
                        INSERT INTO feature.curation_items (
                            collection_id,
                            feature_id,
                            external_item_id,
                            external_component_id,
                            place_name,
                            status
                        ) VALUES (
                            CAST(:collection_id AS uuid),
                            :loser_id,
                            'provenance-less',
                            'primary',
                            '근거 없는 병합 대상',
                            'included'
                        )
                        RETURNING curation_item_id::text
                        """
                    ),
                    {"collection_id": state.collection_id, **_FEATURE_IDS},
                )
            ).scalar_one()
        )
        await merge_from_review(
            session,
            seeded,
            merged_by="fail-close-merge",
            reason="unsafe links stay private",
        )

    async with AsyncSession(migrated_engine) as session:
        moved = (
            await session.execute(
                text(
                    """
                    SELECT
                        external_item_id,
                        feature_id::text,
                        accepted_link_decision_id::text
                    FROM feature.curation_items
                    WHERE curation_item_id IN (
                        CAST(:legacy_item_id AS uuid),
                        CAST(:provenance_less_item_id AS uuid)
                    )
                    ORDER BY external_item_id
                    """
                ),
                {
                    "legacy_item_id": state.curation_item_id,
                    "provenance_less_item_id": provenance_less_item_id,
                },
            )
        ).all()
        public_gate_count = (
            await session.execute(
                text(
                    """
                    SELECT count(*)
                    FROM feature.curation_items AS item
                    JOIN feature.curation_link_decisions AS decision
                      ON decision.decision_id =
                         item.accepted_link_decision_id
                     AND decision.curation_item_id =
                         item.curation_item_id
                     AND decision.feature_id = item.feature_id
                    WHERE item.curation_item_id IN (
                        CAST(:legacy_item_id AS uuid),
                        CAST(:provenance_less_item_id AS uuid)
                    )
                      AND decision.decision_kind = 'accepted'
                      AND decision.match_basis <> 'legacy_unattributed'
                    """
                ),
                {
                    "legacy_item_id": state.curation_item_id,
                    "provenance_less_item_id": provenance_less_item_id,
                },
            )
        ).scalar_one()
        revocations = (
            await session.execute(
                text(
                    """
                    SELECT
                        curation_item_id::text,
                        decision_kind,
                        match_basis,
                        evidence->>'trusted_acceptance'
                    FROM feature.curation_link_decisions
                    WHERE curation_item_id IN (
                        CAST(:legacy_item_id AS uuid),
                        CAST(:provenance_less_item_id AS uuid)
                    )
                      AND resolver_version = 'feature-merge-v1'
                    ORDER BY curation_item_id
                    """
                ),
                {
                    "legacy_item_id": state.curation_item_id,
                    "provenance_less_item_id": provenance_less_item_id,
                },
            )
        ).all()
    assert moved == [
        ("loser-only", _F_MASTER, None),
        ("provenance-less", _F_MASTER, None),
    ]
    assert public_gate_count == 0
    assert len(revocations) == 2
    assert all(row[1:] == ("revoked", "forward_recovery", "false") for row in revocations)


async def test_duplicate_merge_appends_survivor_owned_current_import_row(
    seeded: str,
    migrated_engine: AsyncEngine,
) -> None:
    provider = "merge-test-provider"
    dataset_key = "duplicate-provenance"
    async with AsyncSession(migrated_engine) as session, session.begin():
        provider_dataset_id = await _seed_provider_dataset(
            session, provider=provider, dataset_key=dataset_key
        )
        await _seed_curated_source(
            session,
            provider_dataset_id=provider_dataset_id,
            source_name="병합 테스트 출처",
        )
    common = {
        "collection_key": "merge-test:2026",
        "theme_slug": "merge-test",
        "theme_name": "병합 테스트",
        "theme_group": "test",
        "title": "병합 테스트 2026",
        "edition_key": "2026",
        "provider_dataset_id": provider_dataset_id,
        "source_name": "병합 테스트 출처",
        "source_url": None,
        "source_item_key": "shared",
        "address_hint": None,
        "sort_order": 1,
        "item_title": None,
        "item_summary": None,
    }
    rows = (
        ResolvedCurationImportRow(
            row_number=2,
            source_component_key="component-01",
            feature_id=_F_MASTER,
            place_name="이전 master source",
            metadata={"provider_revision": "master-old"},
            provenance={"fixture": "master-import"},
            **common,
        ),
        ResolvedCurationImportRow(
            row_number=3,
            source_component_key="component-02",
            feature_id=_F_LOSER,
            place_name="최신 loser source",
            metadata={"provider_revision": "loser-new"},
            provenance={"fixture": "loser-import"},
            **common,
        ),
    )
    async with AsyncSession(migrated_engine) as session, session.begin():
        await import_curation_rows(
            session,
            rows=rows,
            actor="duplicate-importer",
            source_content_sha256="c" * 64,
            batch_kind="csv_upload",
        )
        before = {
            str(row["feature_id"]): dict(row)
            for row in (
                (
                    await session.execute(
                        text(
                            """
                            SELECT
                                feature_id,
                                curation_item_id::text,
                                current_import_row_id::text,
                                accepted_link_decision_id::text
                            FROM feature.curation_items
                            WHERE external_item_id = 'shared'
                              AND source_present
                            """
                        )
                    )
                )
                .mappings()
                .all()
            )
        }
        await session.execute(
            text(
                """
                UPDATE feature.curation_items
                SET source_updated_at = source_updated_at + interval '1 hour'
                WHERE curation_item_id =
                      CAST(:loser_item_id AS uuid)
                """
            ),
            {"loser_item_id": before[_F_LOSER]["curation_item_id"]},
        )
        await merge_from_review(
            session,
            seeded,
            merged_by="duplicate-merge-operator",
            reason="loser provider row is newer",
        )

    async with AsyncSession(migrated_engine) as session:
        survivor = (
            (
                await session.execute(
                    text(
                        """
                        SELECT
                            item.curation_item_id::text,
                            item.place_name,
                            item.metadata,
                            item.current_import_row_id::text,
                            import_row.curation_item_id::text AS row_owner,
                            import_row.row_payload->>'place_name' AS row_place_name,
                            import_row.row_payload->'metadata' AS row_metadata,
                            import_row.row_payload->>'provider' AS row_provider,
                            import_row.row_payload->>'dataset_key' AS row_dataset_key,
                            import_row.provenance,
                            batch.batch_kind,
                            batch.row_count,
                            batch.actor,
                            decision.import_row_id::text AS decision_import_row_id,
                            decision.match_basis,
                            decision.resolver_version,
                            decision.supersedes_decision_id::text
                        FROM feature.curation_items AS item
                        JOIN feature.curation_import_rows AS import_row
                          ON import_row.import_row_id =
                             item.current_import_row_id
                        JOIN feature.curation_import_batches AS batch
                          ON batch.import_batch_id =
                             import_row.import_batch_id
                        JOIN feature.curation_link_decisions AS decision
                          ON decision.decision_id =
                             item.accepted_link_decision_id
                        WHERE item.curation_item_id =
                              CAST(:survivor_item_id AS uuid)
                        """
                    ),
                    {"survivor_item_id": before[_F_MASTER]["curation_item_id"]},
                )
            )
            .mappings()
            .one()
        )
    assert survivor["place_name"] == "최신 loser source"
    assert survivor["metadata"] == {"provider_revision": "loser-new"}
    assert survivor["current_import_row_id"] not in {
        before[_F_MASTER]["current_import_row_id"],
        before[_F_LOSER]["current_import_row_id"],
    }
    assert survivor["row_owner"] == before[_F_MASTER]["curation_item_id"]
    assert survivor["row_place_name"] == survivor["place_name"]
    assert survivor["row_metadata"] == survivor["metadata"]
    assert survivor["row_provider"] == provider
    assert survivor["row_dataset_key"] == dataset_key
    assert survivor["provenance"]["provider_winner_import_row_id"] == (
        before[_F_LOSER]["current_import_row_id"]
    )
    assert survivor["batch_kind"] == "forward_recovery"
    assert survivor["row_count"] == 1
    assert survivor["actor"] == "duplicate-merge-operator"
    assert survivor["decision_import_row_id"] == survivor["current_import_row_id"]
    assert survivor["match_basis"] == "forward_recovery"
    assert survivor["resolver_version"] == "feature-merge-v2"
    assert survivor["supersedes_decision_id"] == (
        before[_F_MASTER]["accepted_link_decision_id"]
    )


async def test_duplicate_merge_reconciles_active_and_historical_components(
    seeded: str,
    migrated_engine: AsyncEngine,
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        provider_dataset_id = await _seed_provider_dataset(
            session,
            provider="merge-test-provider",
            dataset_key="duplicate-multi-component",
        )
        await _seed_curated_source(
            session,
            provider_dataset_id=provider_dataset_id,
            source_name="병합 테스트 출처",
        )
    common = {
        "collection_key": "merge-test:2026",
        "theme_slug": "merge-test",
        "theme_name": "병합 테스트",
        "theme_group": "test",
        "title": "병합 테스트 2026",
        "edition_key": "2026",
        "provider_dataset_id": provider_dataset_id,
        "source_name": "병합 테스트 출처",
        "source_url": None,
        "source_item_key": "shared",
        "address_hint": None,
        "sort_order": 1,
        "item_title": None,
        "item_summary": None,
    }
    first_rows = (
        ResolvedCurationImportRow(
            row_number=2,
            source_component_key="component-01",
            feature_id=_F_MASTER,
            place_name="master current",
            metadata={"revision": "master-first"},
            provenance={"fixture": "master-first"},
            **common,
        ),
        ResolvedCurationImportRow(
            row_number=3,
            source_component_key="component-02",
            feature_id=_F_LOSER,
            place_name="loser historical",
            metadata={"revision": "loser-history"},
            provenance={"fixture": "loser-history"},
            **common,
        ),
    )
    second_rows = (
        ResolvedCurationImportRow(
            row_number=2,
            source_component_key="component-01",
            feature_id=_F_MASTER,
            place_name="master current",
            metadata={"revision": "master-second"},
            provenance={"fixture": "master-second"},
            **common,
        ),
        ResolvedCurationImportRow(
            row_number=3,
            source_component_key="component-03",
            feature_id=_F_LOSER,
            place_name="loser active winner",
            metadata={"revision": "loser-active"},
            provenance={"fixture": "loser-active"},
            **common,
        ),
    )

    async with AsyncSession(migrated_engine) as session, session.begin():
        await import_curation_rows(
            session,
            rows=first_rows,
            actor="multi-component-first",
            source_content_sha256="d" * 64,
            batch_kind="csv_upload",
        )
        await import_curation_rows(
            session,
            rows=second_rows,
            actor="multi-component-second",
            source_content_sha256="e" * 64,
            batch_kind="csv_upload",
        )
        await session.execute(
            text(
                """
                UPDATE feature.curation_items
                SET source_updated_at =
                    source_updated_at + interval '1 hour'
                WHERE feature_id = :loser_id
                  AND external_item_id = 'shared'
                  AND source_present
                """
            ),
            _FEATURE_IDS,
        )
        before = {
            str(row["external_component_id"]): dict(row)
            for row in (
                (
                    await session.execute(
                        text(
                            """
                            SELECT
                                external_component_id,
                                curation_item_id::text,
                                source_present,
                                current_import_row_id::text
                            FROM feature.curation_items
                            WHERE external_item_id = 'shared'
                            ORDER BY external_component_id
                            """
                        )
                    )
                )
                .mappings()
                .all()
            )
        }

        await merge_from_review(
            session,
            seeded,
            merged_by="multi-component-merge",
            reason="canonical group reconciliation",
        )

    async with AsyncSession(migrated_engine) as session:
        rows = (
            (
                await session.execute(
                    text(
                        """
                        SELECT
                            item.external_component_id,
                            item.feature_id::text,
                            item.source_present,
                            item.archived_at IS NOT NULL AS archived,
                            item.place_name,
                            item.metadata,
                            item.current_import_row_id::text,
                            import_row.curation_item_id::text AS row_owner,
                            import_row.provenance
                        FROM feature.curation_items AS item
                        LEFT JOIN feature.curation_import_rows AS import_row
                          ON import_row.import_row_id =
                             item.current_import_row_id
                         AND import_row.curation_item_id =
                             item.curation_item_id
                        WHERE item.external_item_id = 'shared'
                        ORDER BY item.external_component_id
                        """
                    )
                )
            )
            .mappings()
            .all()
        )
        active_count = (
            await session.execute(
                text(
                    """
                    SELECT count(*)
                    FROM feature.curation_items
                    WHERE external_item_id = 'shared'
                      AND feature_id = :master_id
                      AND source_present
                      AND archived_at IS NULL
                    """
                ),
                _FEATURE_IDS,
            )
        ).scalar_one()

    by_component = {
        str(row["external_component_id"]): dict(row) for row in rows
    }
    survivor = by_component["component-01"]
    historical = by_component["component-02"]
    archived_current = by_component["component-03"]

    assert active_count == 1
    assert all(row["feature_id"] == _F_MASTER for row in rows)
    assert survivor["source_present"] is True
    assert survivor["archived"] is False
    assert survivor["place_name"] == "loser active winner"
    assert survivor["metadata"] == {"revision": "loser-active"}
    assert survivor["row_owner"] == before["component-01"]["curation_item_id"]
    assert survivor["current_import_row_id"] not in {
        before["component-01"]["current_import_row_id"],
        before["component-03"]["current_import_row_id"],
    }
    assert survivor["provenance"]["provider_winner_import_row_id"] == (
        before["component-03"]["current_import_row_id"]
    )

    assert historical["source_present"] is False
    assert historical["archived"] is True
    assert historical["current_import_row_id"] == (
        before["component-02"]["current_import_row_id"]
    )
    assert historical["row_owner"] == before["component-02"]["curation_item_id"]
    assert historical["provenance"] == {"fixture": "loser-history"}

    assert archived_current["source_present"] is False
    assert archived_current["archived"] is True
    assert archived_current["current_import_row_id"] == (
        before["component-03"]["current_import_row_id"]
    )
    assert archived_current["row_owner"] == (
        before["component-03"]["curation_item_id"]
    )
    assert archived_current["provenance"] == {"fixture": "loser-active"}












@pytest.mark.parametrize(
    ("master_present", "loser_present", "expected_place"),
    [
        (False, True, "loser provider"),
        (True, False, "master provider"),
        (True, True, "loser provider"),
    ],
)
async def test_merge_reconciles_source_presence_and_latest_operator_override(
    seeded: str,
    migrated_engine: AsyncEngine,
    master_present: bool,
    loser_present: bool,
    expected_place: str,
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        await session.execute(
            text(
                """
                UPDATE feature.curation_items
                SET source_present = :master_present,
                    place_name = 'master provider',
                    status = 'included',
                    curation_relation = 'nearby_option',
                    reuse_policy = 'manual_review',
                    updated_by = 'master-provider-refresh',
                    source_updated_at = now() - interval '2 hours',
                    operator_updated_by = 'master-operator',
                    operator_updated_at = now() - interval '2 hours',
                    updated_at = now()
                WHERE feature_id = :master_id
                  AND external_item_id = 'shared'
                """
            ),
            {"master_present": master_present, **_FEATURE_IDS},
        )
        await session.execute(
            text(
                """
                UPDATE feature.curation_items
                SET source_present = :loser_present,
                    place_name = 'loser provider',
                    status = 'rejected',
                    curation_relation = 'primary_stop',
                    reuse_policy = 'blocked',
                    updated_by = 'loser-provider-refresh',
                    source_updated_at = now() - interval '1 hour',
                    operator_updated_by = 'latest-operator',
                    operator_updated_at = now() - interval '1 hour',
                    updated_at = now() - interval '3 hours'
                WHERE feature_id = :loser_id
                  AND external_item_id = 'shared'
                """
            ),
            {"loser_present": loser_present, **_FEATURE_IDS},
        )
        await merge_from_review(session, seeded, merged_by="merge-operator")

    async with AsyncSession(migrated_engine) as session:
        survivor = (
            await session.execute(
                text(
                    """
                    SELECT
                        feature_id::text, source_present, place_name, status,
                        curation_relation, reuse_policy, operator_updated_by
                    FROM feature.curation_items
                    WHERE feature_id = :master_id
                      AND external_item_id = 'shared'
                      AND source_present
                      AND archived_at IS NULL
                    """
                ),
                _FEATURE_IDS,
            )
        ).one()
    assert survivor == (
        _F_MASTER,
        True,
        expected_place,
        "rejected",
        "primary_stop",
        "blocked",
        "latest-operator",
    )



async def test_merge_tombstone_wins_over_visible_duplicate(
    seeded: str,
    migrated_engine: AsyncEngine,
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        await session.execute(
            text(
                """
                UPDATE feature.curation_items
                SET status = 'included',
                    curation_relation = 'food_stop',
                    reuse_policy = 'allowed',
                    updated_by = 'newer-visible-operator',
                    operator_updated_by = 'newer-visible-operator',
                    operator_updated_at = now() + interval '2 hours',
                    updated_at = now()
                WHERE feature_id = :master_id
                  AND external_item_id = 'shared'
                """
            ),
            _FEATURE_IDS,
        )
        await session.execute(
            text(
                """
                UPDATE feature.curation_items
                SET status = 'archived',
                    curation_relation = 'primary_stop',
                    reuse_policy = 'blocked',
                    archived_at = now(),
                    updated_by = 'archive-operator',
                    operator_updated_by = 'archive-operator',
                    operator_updated_at = now(),
                    updated_at = now()
                WHERE feature_id = :loser_id
                  AND external_item_id = 'shared'
                """
            ),
            _FEATURE_IDS,
        )
        await merge_from_review(session, seeded, merged_by="merge-operator")

    async with AsyncSession(migrated_engine) as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT feature_id::text, status, archived_at IS NOT NULL,
                           curation_relation, reuse_policy,
                           operator_updated_by
                        FROM feature.curation_items
                        WHERE external_item_id = 'shared'
                        ORDER BY feature_id NULLS LAST
                    """
                )
            )
        ).all()
    assert rows == [
        (
            _F_MASTER,
            "archived",
            True,
            "primary_stop",
            "blocked",
            "archive-operator",
        ),
        (
            _F_MASTER,
            "archived",
            True,
            "primary_stop",
            "blocked",
            "archive-operator",
        ),
    ]




async def _seed_import_race_collection(
    engine: AsyncEngine,
) -> tuple[ResolvedCurationImportRow, str, str, str]:
    suffix = uuid4().hex
    collection_key = f"merge-import-race:{suffix}"
    theme_slug = f"merge-import-race-{suffix}"
    provider = f"merge-import-race-{suffix}"
    async with engine.begin() as connection:
        await connection.execute(
            text(
                """
                WITH dataset AS (
                    INSERT INTO provider_sync.provider_datasets (
                        provider, dataset_key, display_name, source_kind
                    ) VALUES (:provider, 'race', 'merge/import race', 'manual')
                    RETURNING provider_dataset_id
                ), theme AS (
                    INSERT INTO feature.curated_themes (
                        theme_slug, theme_name, theme_group
                    ) VALUES (:theme_slug, 'merge/import race', 'test')
                    RETURNING theme_id
                ), source AS (
                    INSERT INTO feature.curated_sources (
                        provider_dataset_id, source_name, source_kind,
                        update_cycle, provider_status, metadata
                    )
                    SELECT provider_dataset_id, 'merge/import race',
                           'manual', 'unknown', 'manual_only', '{}'::jsonb
                    FROM dataset
                    RETURNING source_id
                )
                INSERT INTO feature.curation_collections (
                    collection_key, theme_id, source_id, title, edition_key
                )
                SELECT :collection_key, theme_id, source_id, 'race', '2026'
                FROM theme CROSS JOIN source
                """
            ),
            {
                "theme_slug": theme_slug,
                "provider": provider,
                "collection_key": collection_key,
            },
        )
        provider_dataset_id = int(
            (
                await connection.execute(
                    text(
                        "SELECT provider_dataset_id "
                        "FROM provider_sync.provider_datasets "
                        "WHERE provider = :provider AND dataset_key = 'race'"
                    ),
                    {"provider": provider},
                )
            ).scalar_one()
        )
    row = ResolvedCurationImportRow(
        row_number=2,
        collection_key=collection_key,
        theme_slug=theme_slug,
        theme_name="merge/import race",
        theme_group="test",
        title="race",
        edition_key="2026",
        provider_dataset_id=provider_dataset_id,
        source_name="merge/import race",
        source_url=None,
        source_item_key="loser-item",
        feature_id=_F_LOSER,
        place_name="병합 loser",
        address_hint=None,
        sort_order=1,
        item_title=None,
        item_summary=None,
        metadata={},
    )
    return row, collection_key, theme_slug, provider


async def test_merge_first_serializes_import_against_feature_lifecycle(
    seeded: str,
    migrated_engine: AsyncEngine,
) -> None:
    row, collection_key, theme_slug, provider = await _seed_import_race_collection(
        migrated_engine
    )

    async def run_import() -> None:
        async with AsyncSession(migrated_engine) as importer, importer.begin():
            await importer.execute(
                text("SET LOCAL application_name = 'merge-first-import-contender'")
            )
            await import_curation_rows(importer, rows=(row,), actor="import-race")

    async def run_merge() -> None:
        async with AsyncSession(migrated_engine) as merger, merger.begin():
            await merger.execute(
                text("SET LOCAL application_name = 'merge-first-merge-contender'")
            )
            await merge_from_review(
                merger,
                seeded,
                merged_by="merge-import-race",
            )

    import_task: asyncio.Task[None] | None = None
    merge_task: asyncio.Task[None] | None = None
    try:
        async with AsyncSession(migrated_engine) as holder, holder.begin():
            await holder.execute(
                text(
                    "SELECT collection.collection_id "
                    "FROM feature.curation_collections AS collection "
                    "JOIN feature.curation_items AS item "
                    "ON item.collection_id = collection.collection_id "
                    "WHERE item.feature_id = :master_id "
                    "AND item.external_item_id = 'shared' "
                    "FOR UPDATE"
                ),
                _FEATURE_IDS,
            )
            merge_task = asyncio.create_task(run_merge())
            for _ in range(50):
                await holder.execute(text("SELECT pg_stat_clear_snapshot()"))
                waiting = (
                    await holder.execute(
                        text(
                            """
                            SELECT EXISTS (
                                SELECT 1
                                FROM pg_stat_activity
                                WHERE application_name =
                                    'merge-first-merge-contender'
                                  AND wait_event_type = 'Lock'
                            )
                            """
                        )
                    )
                ).scalar_one()
                if waiting:
                    break
                await asyncio.sleep(0.02)
            assert waiting is True
            import_task = asyncio.create_task(run_import())
            for _ in range(50):
                await holder.execute(text("SELECT pg_stat_clear_snapshot()"))
                waiting = (
                    await holder.execute(
                        text(
                            """
                            SELECT EXISTS (
                                SELECT 1
                                FROM pg_stat_activity
                                WHERE application_name =
                                    'merge-first-import-contender'
                                  AND wait_event_type = 'Lock'
                            )
                            """
                        )
                    )
                ).scalar_one()
                if waiting:
                    break
                await asyncio.sleep(0.02)
            assert waiting is True

        assert merge_task is not None
        await asyncio.wait_for(merge_task, timeout=5)
        assert import_task is not None
        with pytest.raises(ValueError, match="lifecycle"):
            await asyncio.wait_for(import_task, timeout=5)
    finally:
        for task in (import_task, merge_task):
            if task is not None and not task.done():
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
        async with AsyncSession(migrated_engine) as cleanup, cleanup.begin():
            await _purge_curation_test_provenance(
                cleanup,
                theme_slugs=(theme_slug,),
            )
            await cleanup.execute(
                text(
                    "DELETE FROM feature.curation_collections "
                    "WHERE collection_key = :collection_key"
                ),
                {"collection_key": collection_key},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM feature.curated_themes "
                    "WHERE theme_slug = :theme_slug"
                ),
                {"theme_slug": theme_slug},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM feature.curated_sources "
                    "WHERE provider_dataset_id IN ("
                    "SELECT provider_dataset_id FROM provider_sync.provider_datasets "
                    "WHERE provider = :provider AND dataset_key = 'race')"
                ),
                {"provider": provider},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM provider_sync.provider_datasets "
                    "WHERE provider = :provider AND dataset_key = 'race'"
                ),
                {"provider": provider},
            )


async def test_import_first_merge_moves_newly_committed_membership(
    seeded: str,
    migrated_engine: AsyncEngine,
) -> None:
    row, collection_key, theme_slug, provider = await _seed_import_race_collection(
        migrated_engine
    )

    async def run_import() -> None:
        async with AsyncSession(migrated_engine) as importer, importer.begin():
            await importer.execute(
                text("SET LOCAL application_name = 'import-first-import-contender'")
            )
            await import_curation_rows(importer, rows=(row,), actor="import-race")

    async def run_merge() -> None:
        async with AsyncSession(migrated_engine) as merger, merger.begin():
            await merger.execute(
                text("SET LOCAL application_name = 'import-first-merge-contender'")
            )
            await merge_from_review(
                merger,
                seeded,
                merged_by="merge-import-race",
            )

    import_task: asyncio.Task[None] | None = None
    merge_task: asyncio.Task[None] | None = None
    try:
        async with AsyncSession(migrated_engine) as holder, holder.begin():
            await holder.execute(
                text(
                    "SELECT collection_id "
                    "FROM feature.curation_collections "
                    "WHERE collection_key = :collection_key "
                    "FOR UPDATE"
                ),
                {"collection_key": collection_key},
            )
            import_task = asyncio.create_task(run_import())
            for _ in range(50):
                await holder.execute(text("SELECT pg_stat_clear_snapshot()"))
                import_waiting = (
                    await holder.execute(
                        text(
                            """
                            SELECT EXISTS (
                                SELECT 1
                                FROM pg_stat_activity
                                WHERE application_name =
                                    'import-first-import-contender'
                                  AND wait_event_type = 'Lock'
                            )
                            """
                        )
                    )
                ).scalar_one()
                if import_waiting:
                    break
                await asyncio.sleep(0.02)
            assert import_waiting is True

            merge_task = asyncio.create_task(run_merge())
            for _ in range(50):
                await holder.execute(text("SELECT pg_stat_clear_snapshot()"))
                merge_waiting = (
                    await holder.execute(
                        text(
                            """
                            SELECT EXISTS (
                                SELECT 1
                                FROM pg_stat_activity
                                WHERE application_name =
                                    'import-first-merge-contender'
                                  AND wait_event_type = 'Lock'
                            )
                            """
                        )
                    )
                ).scalar_one()
                if merge_waiting:
                    break
                await asyncio.sleep(0.02)
            assert merge_waiting is True

        assert import_task is not None
        await asyncio.wait_for(import_task, timeout=5)
        assert merge_task is not None
        await asyncio.wait_for(merge_task, timeout=5)
        async with AsyncSession(migrated_engine) as session:
            state = (
                await session.execute(
                    text(
                            """
                            SELECT
                                item.feature_id::text,
                                item.source_present,
                                decision.match_basis,
                                decision.resolver_version,
                                decision.actor,
                                decision.evidence->>'loser_feature_id'
                            FROM feature.curation_items AS item
                            JOIN feature.curation_collections AS collection
                              ON collection.collection_id = item.collection_id
                            JOIN feature.curation_link_decisions AS decision
                              ON decision.decision_id =
                                 item.accepted_link_decision_id
                            WHERE collection.collection_key = :collection_key
                              AND item.external_item_id = 'loser-item'
                        """
                    ),
                    {"collection_key": collection_key},
                )
            ).one()
            loser_count = (
                await session.execute(
                    text(
                        "SELECT count(*) FROM feature.curation_items "
                        "WHERE feature_id = :loser_id"
                    ),
                    _FEATURE_IDS,
                )
            ).scalar_one()
        assert state == (
            _F_MASTER,
            True,
            "forward_recovery",
            "feature-merge-v1",
            "merge-import-race",
            _F_LOSER,
        )
        assert loser_count == 0
    finally:
        for task in (import_task, merge_task):
            if task is not None and not task.done():
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
        async with AsyncSession(migrated_engine) as cleanup, cleanup.begin():
            await _purge_curation_test_provenance(
                cleanup,
                theme_slugs=(theme_slug,),
            )
            await cleanup.execute(
                text(
                    "DELETE FROM feature.curation_collections "
                    "WHERE collection_key = :collection_key"
                ),
                {"collection_key": collection_key},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM feature.curated_themes "
                    "WHERE theme_slug = :theme_slug"
                ),
                {"theme_slug": theme_slug},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM feature.curated_sources "
                    "WHERE provider_dataset_id IN ("
                    "SELECT provider_dataset_id FROM provider_sync.provider_datasets "
                    "WHERE provider = :provider AND dataset_key = 'race')"
                ),
                {"provider": provider},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM provider_sync.provider_datasets "
                    "WHERE provider = :provider AND dataset_key = 'race'"
                ),
                {"provider": provider},
            )


# T-VN-40A: `legacy_create` case를 뺐다. 그 case는 "merge 중 legacy writer가 끼어든다"를
# 시뮬레이션했는데, fence 뒤로 legacy write는 static 층에서 즉시 죽어 **끼어들 수가
# 없다.** 남겨두면 fence 예외를 race 결과로 오독한다. fence 자체는
# `test_curated_repo.py::test_manual_curated_feature_writes_are_fenced`가 검증한다.
@pytest.mark.parametrize("writer_kind", ["add", "feature_link"])
async def test_merge_first_rechecks_all_membership_writer_feature_lifecycles(
    seeded: str,
    migrated_engine: AsyncEngine,
    writer_kind: str,
) -> None:
    suffix = uuid4().hex
    theme_slug = f"merge-writer-race-{suffix}"
    unresolved_item_id: str | None = None
    async with AsyncSession(migrated_engine) as setup, setup.begin():
        collection_id = str(
            (
                await setup.execute(
                    text(
                        "SELECT collection_id::text "
                        "FROM feature.curation_collections "
                        "WHERE collection_key = 'merge-test:2026'"
                    )
                )
            ).scalar_one()
        )
        theme_id = str(
            (
                await setup.execute(
                    text(
                        "INSERT INTO feature.curated_themes ("
                        "theme_slug, theme_name, theme_group"
                        ") VALUES (:theme_slug, 'merge writer race', 'test') "
                        "RETURNING theme_id::text"
                    ),
                    {"theme_slug": theme_slug},
                )
            ).scalar_one()
        )
        if writer_kind == "feature_link":
            unresolved, inserted = await add_curation_item(
                setup,
                collection_id=collection_id,
                feature_id=None,
                external_item_id=f"feature-link-{suffix}",
                place_name="미연결 merge race",
                actor="race-setup",
            )
            assert inserted is True
            unresolved_item_id = unresolved.curation_item_id

    async def run_merge() -> None:
        async with AsyncSession(migrated_engine) as merger, merger.begin():
            await merger.execute(
                text("SET LOCAL application_name = 'membership-writer-merge'")
            )
            await merge_from_review(
                merger,
                seeded,
                merged_by="membership-writer-race",
            )

    async def run_writer() -> None:
        async with AsyncSession(migrated_engine) as writer, writer.begin():
            await writer.execute(
                text("SET LOCAL application_name = 'membership-writer-contender'")
            )
            if writer_kind == "add":
                await add_curation_item(
                    writer,
                    collection_id=collection_id,
                    feature_id=_F_LOSER,
                    external_item_id=f"canonical-add-{suffix}",
                    actor="race-writer",
                )
            elif writer_kind == "feature_link":
                assert unresolved_item_id is not None
                await update_curation_item(
                    writer,
                    collection_id=collection_id,
                    curation_item_id=unresolved_item_id,
                    updates={"feature_id": _F_LOSER},
                    actor="race-writer",
                )
            else:  # pragma: no cover — legacy_create는 parametrize에서 뺐다 (T-VN-40A)
                raise AssertionError(f"unexpected writer_kind {writer_kind!r}")

    merge_task: asyncio.Task[None] | None = None
    writer_task: asyncio.Task[None] | None = None
    try:
        async with AsyncSession(migrated_engine) as holder, holder.begin():
            await holder.execute(
                text(
                    "SELECT collection_id "
                    "FROM feature.curation_collections "
                    "WHERE collection_id = CAST(:collection_id AS uuid) "
                    "FOR UPDATE"
                ),
                {"collection_id": collection_id},
            )
            merge_task = asyncio.create_task(run_merge())
            await _wait_for_application_lock(
                holder,
                application_name="membership-writer-merge",
            )
            writer_task = asyncio.create_task(run_writer())
            await _wait_for_application_lock(
                holder,
                application_name="membership-writer-contender",
            )
            blocked_by_merge = (
                await holder.execute(
                    text(
                        """
                        SELECT EXISTS (
                            SELECT 1
                            FROM pg_stat_activity AS writer
                            JOIN pg_stat_activity AS merger
                              ON merger.pid = ANY(
                                  pg_blocking_pids(writer.pid)
                              )
                            WHERE writer.application_name =
                                  'membership-writer-contender'
                              AND merger.application_name =
                                  'membership-writer-merge'
                        )
                        """
                    )
                )
            ).scalar_one()
            assert blocked_by_merge is True

        assert merge_task is not None
        await asyncio.wait_for(merge_task, timeout=5)
        assert writer_task is not None
        # 단언의 본질은 "merge가 retire한 f_loser에는 어떤 membership writer도
        # 붙지 못한다"이고, 세 writer는 각자 다른 문구로 거절한다. legacy_create만
        # 3축 전환에서 문구가 "active Feature"→"selectable Feature"로 바뀌었는데,
        # 그 가드가 보는 술어가 legacy `status NOT IN ('deleted','hidden')`의 등가물인
        # `lifecycle='active' AND publication <> 'suppressed'`라서 draft·quarantined도
        # 통과시키기 때문이다 — 'active'는 이제 lifecycle 축 이름이라 오해를 부른다.
        # 통짜 OR 대신 writer별 문구를 못 박아, 가드가 서로 뒤바뀌는 것까지 잡는다.
        expected_refusal = {
            "add": "must reference an active Feature",
            "feature_link": "Feature가 없습니다",
        }[writer_kind]
        with pytest.raises(ValueError, match=expected_refusal):
            await asyncio.wait_for(writer_task, timeout=5)
    finally:
        for task in (writer_task, merge_task):
            if task is not None and not task.done():
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
        async with AsyncSession(migrated_engine) as cleanup, cleanup.begin():
            await _purge_curation_test_provenance(
                cleanup,
                theme_slugs=(theme_slug,),
            )
            await cleanup.execute(
                text(
                    "DELETE FROM feature.curation_collections "
                    "WHERE theme_id = CAST(:theme_id AS uuid)"
                ),
                {"theme_id": theme_id},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM feature.curated_themes "
                    "WHERE theme_id = CAST(:theme_id AS uuid)"
                ),
                {"theme_id": theme_id},
            )


async def test_membership_writer_first_is_seen_and_moved_by_merge(
    seeded: str,
    migrated_engine: AsyncEngine,
) -> None:
    suffix = uuid4().hex
    external_item_id = f"writer-first-{suffix}"
    merge_task: asyncio.Task[None] | None = None

    async def run_merge() -> None:
        async with AsyncSession(migrated_engine) as merger, merger.begin():
            await merger.execute(
                text("SET LOCAL application_name = 'writer-first-merge'")
            )
            await merge_from_review(
                merger,
                seeded,
                merged_by="writer-first-race",
            )

    async with AsyncSession(migrated_engine) as writer, writer.begin():
        collection_id = str(
            (
                await writer.execute(
                    text(
                        "SELECT collection_id::text "
                        "FROM feature.curation_collections "
                        "WHERE collection_key = 'merge-test:2026'"
                    )
                )
            ).scalar_one()
        )
        await add_curation_item(
            writer,
            collection_id=collection_id,
            feature_id=_F_LOSER,
            external_item_id=external_item_id,
            actor="writer-first",
        )
        merge_task = asyncio.create_task(run_merge())
        await _wait_for_application_lock(
            writer,
            application_name="writer-first-merge",
        )

    assert merge_task is not None
    await asyncio.wait_for(merge_task, timeout=5)
    async with AsyncSession(migrated_engine) as session:
        state = (
            await session.execute(
                text(
                    "SELECT feature_id::text, source_present "
                    "FROM feature.curation_items "
                    "WHERE external_item_id = :external_item_id"
                ),
                {"external_item_id": external_item_id},
            )
        ).one()
    assert state == (_F_MASTER, True)




async def test_merge_locks_curation_collection_before_items(
    seeded: str,
    migrated_engine: AsyncEngine,
) -> None:
    merge_task: asyncio.Task[None] | None = None

    async def run_merge() -> None:
        async with AsyncSession(migrated_engine) as contender, contender.begin():
            await contender.execute(
                text("SET LOCAL application_name = 'merge-lock-order-contender'")
            )
            await apply_feature_merge(
                contender,
                master_id=_F_MASTER,
                loser_id=_F_LOSER,
                review_id=seeded,
                merged_by="lock-test",
            )

    async with AsyncSession(migrated_engine) as holder, holder.begin():
        collection_id = str(
            (
                await holder.execute(
                    text(
                        "SELECT collection_id::text "
                        "FROM feature.curation_items "
                        "WHERE feature_id = :master_id "
                        "AND external_item_id = 'shared'"
                    ),
                    _FEATURE_IDS,
                )
            ).scalar_one()
        )
        await holder.execute(
            text(
                "SELECT collection_id "
                "FROM feature.curation_collections "
                "WHERE collection_id = CAST(:collection_id AS uuid) "
                "FOR UPDATE"
            ),
            {"collection_id": collection_id},
        )
        merge_task = asyncio.create_task(run_merge())
        for _ in range(50):
            await holder.execute(text("SELECT pg_stat_clear_snapshot()"))
            waiting = (
                await holder.execute(
                    text(
                        "SELECT EXISTS ("
                        "SELECT 1 FROM pg_stat_activity "
                        "WHERE application_name = 'merge-lock-order-contender' "
                        "AND wait_event_type = 'Lock'"
                        ")"
                    )
                )
            ).scalar_one()
            if waiting:
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("merge가 collection parent lock에서 대기하지 않았습니다.")

        # parent-first면 contender는 아직 item을 잡지 않았다. 기존 item-first 구현은
        # 여기서 LockNotAvailable이 발생해 역순 잠금을 재현한다.
        await holder.execute(
            text(
                "SELECT curation_item_id "
                "FROM feature.curation_items "
                "WHERE feature_id = :master_id "
                "AND external_item_id = 'shared' "
                "FOR UPDATE NOWAIT"
            ),
            _FEATURE_IDS,
        )

    assert merge_task is not None
    await asyncio.wait_for(merge_task, timeout=5)


async def test_merge_from_review_unknown_key_raises(
    seeded: str, migrated_engine: AsyncEngine
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        with pytest.raises(MergeNotFoundError, match="review_id 없음"):
            await merge_from_review(session, "00000000-0000-0000-0000-000000000000")


async def test_merge_from_review_already_merged_raises(
    seeded: str, migrated_engine: AsyncEngine
) -> None:
    review_id = seeded
    async with AsyncSession(migrated_engine) as session, session.begin():
        await merge_from_review(session, review_id)
    # 두 번째 시도 — 이미 merged.
    async with AsyncSession(migrated_engine) as session, session.begin():
        with pytest.raises(MergeConflictError, match="이미 검토"):
            await merge_from_review(session, review_id)


@pytest.mark.parametrize("explicit", [False, True], ids=["auto", "explicit"])
@pytest.mark.parametrize("decision", ["accepted", "rejected", "ignored"])
async def test_merge_after_review_decision(
    seeded: str, migrated_engine: AsyncEngine, decision: str, explicit: bool
) -> None:
    """중복 표시(accepted)만 이어서 병합할 수 있고, 거절·무시한 쌍은 닫혀 있다."""
    master = _F_MASTER if explicit else None
    async with AsyncSession(migrated_engine) as session, session.begin():
        assert await set_dedup_review_decision(session, seeded, decision=decision)
    async with AsyncSession(migrated_engine) as session, session.begin():
        if decision == "accepted":
            outcome = await merge_dedup_review(session, seeded, master_feature_id=master)
            assert outcome.queue_updated
            assert outcome.master_feature_id == _F_MASTER
        else:
            with pytest.raises(MergeConflictError, match="이미 검토"):
                await merge_dedup_review(session, seeded, master_feature_id=master)
        status = await session.scalar(
            text("SELECT status FROM ops.dedup_review_queue WHERE review_id = :review_id"),
            {"review_id": seeded},
        )
    assert status == ("merged" if decision == "accepted" else decision)


@pytest.mark.parametrize("explicit", [False, True], ids=["auto", "explicit"])
@pytest.mark.parametrize("retired", [_F_MASTER, _F_LOSER], ids=["master", "loser"])
@pytest.mark.parametrize("status", ["pending", "accepted"])
async def test_merge_rejects_retired_feature(
    seeded: str, migrated_engine: AsyncEngine, status: str, retired: str, explicit: bool
) -> None:
    """둘 중 하나라도 퇴역했으면 병합하지 않고, 쌍과 원천 연결을 그대로 둔다."""
    links_sql = text(
        "SELECT feature_id::text, source_entity_key FROM provider_sync.source_links "
        "WHERE feature_id IN (CAST(:master_id AS uuid), CAST(:loser_id AS uuid)) ORDER BY 1, 2"
    )
    pair = {"master_id": _F_MASTER, "loser_id": _F_LOSER}
    async with AsyncSession(migrated_engine) as session, session.begin():
        if status == "accepted":
            assert await set_dedup_review_decision(session, seeded, decision=status)
        revision = await session.scalar(
            text("SELECT row_revision FROM feature.features WHERE feature_id = CAST(:id AS uuid)"),
            {"id": retired},
        )
        await session.execute(
            _RETIRE_SQL,
            {
                "feature_id": retired,
                "expected_row_revision": revision,
                "reason_code": "merge_test",
                "principal": "test",
            },
        )
        links = (await session.execute(links_sql, pair)).all()
    async with AsyncSession(migrated_engine) as session, session.begin():
        with pytest.raises(MergeConflictError, match="active가 아님"):
            await merge_dedup_review(
                session, seeded, master_feature_id=_F_MASTER if explicit else None
            )
        assert (await session.execute(links_sql, pair)).all() == links
        assert status == await session.scalar(
            text("SELECT status FROM ops.dedup_review_queue WHERE review_id = :review_id"),
            {"review_id": seeded},
        )


async def test_merge_from_review_locks_review_row(
    seeded: str, migrated_engine: AsyncEngine
) -> None:
    review_id = seeded
    async with AsyncSession(migrated_engine) as holder, holder.begin():
        await holder.execute(
            text(
                "SELECT review_id FROM ops.dedup_review_queue "
                "WHERE review_id = :review_id FOR UPDATE"
            ),
            {"review_id": review_id},
        )

        async with AsyncSession(migrated_engine) as contender:
            with pytest.raises(DBAPIError):
                await _merge_from_review_with_short_lock_timeout(contender, review_id)


async def test_apply_feature_merge_distinct_guard(
    seeded: str, migrated_engine: AsyncEngine
) -> None:
    async with AsyncSession(migrated_engine) as session, session.begin():
        with pytest.raises(MergeConflictError, match="master와 loser가 같음"):
            await apply_feature_merge(session, master_id=_F_MASTER, loser_id=_F_MASTER)


async def test_merge_history_count_after_merge(seeded: str, migrated_engine: AsyncEngine) -> None:
    review_id = seeded
    async with AsyncSession(migrated_engine) as session, session.begin():
        await merge_from_review(session, review_id)
    async with AsyncSession(migrated_engine) as session:
        count = (
            await session.execute(
                select(func.count()).select_from(text("ops.feature_merge_history"))
            )
        ).scalar_one()
    assert count == 1


async def test_merge_keeps_non_mcst_moved_primary(
    seeded: str, migrated_engine: AsyncEngine
) -> None:
    """ADR-121 결정 4 — 강등은 MCST 목록만이다. 다른 provider의 primary는 그대로 옮긴다.

    seed: master는 SE1 primary, loser는 SE2(merge-test-visitkorea) primary. MOIS 승자 판정·폐업
    퇴역이 primary link로 "지도에 있는 원천"을 세므로 강등하면 그 판정이 깨진다(적대 리뷰).
    """

    async with AsyncSession(migrated_engine) as session, session.begin():
        await merge_from_review(session, seeded, merged_by="op-1", reason="dup")
    assert await _link_roles(migrated_engine, _F_MASTER) == {"SE1": "primary", "SE2": "primary"}


_F_MCST_LOSER = "00000000-0000-7000-8000-0000000c0011"
_F_MCST_MASTER = "00000000-0000-7000-8000-0000000c0012"
_F_MCST_BARE_MASTER = "00000000-0000-7000-8000-0000000c0013"
_F_MCST_LOSER_2 = "00000000-0000-7000-8000-0000000c0014"


async def _link_roles(engine: AsyncEngine, feature_id: str) -> dict[str, str]:
    async with AsyncSession(engine) as session:
        return {
            str(key): str(role)
            for key, role in (
                await session.execute(
                    select(SourceLinkRow.source_entity_key, SourceLinkRow.source_role).where(
                        SourceLinkRow.feature_id == feature_id
                    )
                )
            ).all()
        }


_MCST_IDS = {
    "a": _F_MCST_LOSER,
    "b": _F_MCST_MASTER,
    "c": _F_MCST_BARE_MASTER,
    "d": _F_MCST_LOSER_2,
}


@pytest.fixture
async def mcst_pair_cleanup(migrated_engine: AsyncEngine) -> object:
    """MCST 강등 시험이 심은 행을 지운다 — DB는 세션 내내 공유된다."""

    yield None
    ids = "(CAST(:a AS uuid), CAST(:b AS uuid), CAST(:c AS uuid), CAST(:d AS uuid))"
    async with AsyncSession(migrated_engine) as session, session.begin():
        for statement in (
            f"DELETE FROM ops.feature_merge_history WHERE master_feature_id IN {ids} "
            f"OR loser_feature_id IN {ids}",
            f"DELETE FROM provider_sync.source_links WHERE feature_id IN {ids}",
            "DELETE FROM provider_sync.source_entity_heads WHERE source_entity_key LIKE 'SE-d_-_'",
            "DELETE FROM provider_sync.source_records WHERE source_record_key LIKE 'SR-d_-_'",
            "DELETE FROM provider_sync.source_entities WHERE source_entity_key LIKE 'SE-d_-_'",
            f"DELETE FROM feature.features WHERE feature_id IN {ids}",
            "DELETE FROM provider_sync.provider_datasets WHERE "
            "(provider = 'merge-test-museum' AND dataset_key = 'd') OR "
            "(provider = 'python-mcst-api' AND dataset_key = 'mcst_merge_test')",
        ):
            await session.execute(text(statement), _MCST_IDS)


async def _seed_mcst_pair(
    engine: AsyncEngine, *, master: str, loser: str, master_has_primary: bool, tag: str
) -> None:
    async with AsyncSession(engine) as session, session.begin():
        session.add(_feature(master, with_coord=True))
        session.add(_feature(loser, with_coord=False))
        other_dataset = await _seed_provider_dataset(
            session, provider="merge-test-museum", dataset_key="d"
        )
        mcst_dataset = await _seed_provider_dataset(
            session, provider="python-mcst-api", dataset_key="mcst_merge_test"
        )
        master_entity, loser_entity = f"SE-{tag}-M", f"SE-{tag}-L"
        session.add(_source_entity(master_entity, other_dataset))
        session.add(_source_entity(loser_entity, mcst_dataset))
        await session.flush()
        session.add(_source_record(f"SR-{tag}-M", source_entity_key=master_entity))
        session.add(_source_record(f"SR-{tag}-L", source_entity_key=loser_entity))
        await session.flush()
        session.add_all(
            (
                SourceEntityHeadRow(
                    source_entity_key=master_entity,
                    current_source_record_key=f"SR-{tag}-M",
                    observed_at=_FETCHED,
                ),
                SourceEntityHeadRow(
                    source_entity_key=loser_entity,
                    current_source_record_key=f"SR-{tag}-L",
                    observed_at=_FETCHED,
                ),
            )
        )
        await session.flush()
        session.add(_link(master, master_entity, primary=master_has_primary))
        session.add(_link(loser, loser_entity))


async def test_merge_demotes_moved_mcst_primary_when_master_has_primary(
    pg_container: object, migrated_engine: AsyncEngine, mcst_pair_cleanup: object
) -> None:
    """ADR-121 결정 4 — master에 primary가 있으면 옮겨 온 MCST primary는 enrichment가 된다."""

    await _seed_mcst_pair(
        migrated_engine,
        master=_F_MCST_MASTER,
        loser=_F_MCST_LOSER,
        master_has_primary=True,
        tag="d1",
    )
    async with AsyncSession(migrated_engine) as session, session.begin():
        await apply_feature_merge(session, master_id=_F_MCST_MASTER, loser_id=_F_MCST_LOSER)
    assert await _link_roles(migrated_engine, _F_MCST_MASTER) == {
        "SE-d1-M": "primary",
        "SE-d1-L": "enrichment",
    }


async def test_merge_keeps_mcst_primary_when_master_has_none(
    pg_container: object, migrated_engine: AsyncEngine, mcst_pair_cleanup: object
) -> None:
    """master에 primary가 없으면 옮겨 온 MCST primary가 master의 유일한 primary로 남는다."""

    await _seed_mcst_pair(
        migrated_engine,
        master=_F_MCST_BARE_MASTER,
        loser=_F_MCST_LOSER_2,
        master_has_primary=False,
        tag="d2",
    )
    async with AsyncSession(migrated_engine) as session, session.begin():
        await apply_feature_merge(
            session, master_id=_F_MCST_BARE_MASTER, loser_id=_F_MCST_LOSER_2
        )
    assert await _link_roles(migrated_engine, _F_MCST_BARE_MASTER) == {
        "SE-d2-M": "enrichment",
        "SE-d2-L": "primary",
    }
