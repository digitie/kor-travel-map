"""ADR-121 전환 되돌리기 — 실 PostGIS에서 전환 전 상태와 한 행씩 비교한다."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.core.theme_attach import PlanEntry
from kortravelmap.infra import feature_repo
from kortravelmap.infra.mcst_theme_transition_repo import list_transition_pairs
from kortravelmap.infra.mcst_theme_transition_undo_repo import (
    UndoBatchResult,
    list_transition_batches,
    undo_transition_batch,
)
from tests.integration.conftest import as_api_runtime
from tests.integration.test_mcst_theme_transition import (
    _entity_key,
    _events_for,
    _hold_link,
    _mcst_feature,
    _plan,
    _run,
    _state,
)
from tests.integration.test_theme_attach_load import _master_bundle, _master_id, _offset

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

#: 되돌리지 않기로 한 열(행 버전·수정 시각·고친 사람)만 뺀다.
_SNAPSHOT_SQL = """
SELECT jsonb_build_object(
    'features', (SELECT jsonb_agg(to_jsonb(f) - 'row_revision' - 'updated_at' ORDER BY f.feature_id)
                   FROM feature.features f WHERE f.feature_id = ANY(CAST(:ids AS uuid[]))),
    'links', (SELECT jsonb_agg(to_jsonb(l) ORDER BY l.feature_id, l.source_entity_key)
                FROM provider_sync.source_links l WHERE l.feature_id = ANY(CAST(:ids AS uuid[]))),
    'photos', (SELECT jsonb_agg(to_jsonb(g) ORDER BY g.feature_id, g.gallery_content_id)
                 FROM feature.place_gallery_images g
                WHERE g.feature_id = ANY(CAST(:ids AS uuid[]))),
    'items', (SELECT jsonb_agg(to_jsonb(i) - 'row_revision' - 'updated_at' - 'updated_by'
                               ORDER BY i.curation_item_id)
                FROM feature.curation_items i WHERE i.feature_id = ANY(CAST(:ids AS uuid[]))),
    'reviews', (SELECT jsonb_agg(to_jsonb(q) ORDER BY q.review_id)
                  FROM ops.dedup_review_queue q
                 WHERE q.feature_id_a = ANY(CAST(:ids AS uuid[]))
                    OR q.feature_id_b = ANY(CAST(:ids AS uuid[]))),
    'overrides', (SELECT jsonb_agg(to_jsonb(o) ORDER BY o.field_path)
                    FROM ops.feature_overrides o
                   WHERE o.feature_id = ANY(CAST(:ids AS uuid[])) AND o.status = 'active')
)
"""


async def _snapshot(session: AsyncSession, *ids: str) -> dict[str, Any]:
    value = await session.scalar(text(_SNAPSHOT_SQL), {"ids": list(ids)})
    assert isinstance(value, dict)
    return value


async def _undo(
    session: AsyncSession, plan_sha256: str, *, feature_ids: list[str] | None = None
) -> list[UndoBatchResult]:
    async with session.begin_nested(), as_api_runtime(session):
        return [
            await undo_transition_batch(session, batch_id=batch_id, feature_ids=feature_ids)
            for batch_id in await list_transition_batches(session, plan_sha256=plan_sha256)
        ]


async def _photo(session: AsyncSession, feature_id: str, content_id: str, position: int) -> None:
    await session.execute(
        text(
            "INSERT INTO feature.place_gallery_images (feature_id, gallery_content_id, "
            "position, image_url, title, match_rule, match_evidence) VALUES "
            "(CAST(:f AS uuid), :c, :p, 'https://example.invalid/' || :c, :c, 'test', '{}')"
        ),
        {"f": feature_id, "c": content_id, "p": position},
    )


async def _curation(session: AsyncSession, *rows: tuple[str, str, str]) -> None:
    """``(feature_id, external_item_id, external_component_id)`` 항목을 한 묶음에 넣는다."""

    collection_id = await session.scalar(
        text(
            """
WITH theme AS (
    INSERT INTO feature.curated_themes (theme_slug, theme_name, theme_group)
    VALUES ('undo-test', '되돌리기 시험', 'test') RETURNING theme_id
)
INSERT INTO feature.curation_collections (collection_key, theme_id, title)
SELECT 'undo-test:2026', theme_id, '되돌리기 시험' FROM theme
RETURNING CAST(collection_id AS text)
"""
        )
    )
    for feature_id, external_id, component in rows:
        await session.execute(
            text(
                "INSERT INTO feature.curation_items (collection_id, feature_id, "
                "external_item_id, external_component_id, place_name, status) VALUES "
                "(CAST(:c AS uuid), CAST(:f AS uuid), :e, :p, '장소 ' || :p, 'included')"
            ),
            {"c": collection_id, "f": feature_id, "e": external_id, "p": component},
        )


async def _review(session: AsyncSession, left: str, right: str, status: str) -> None:
    await session.execute(
        text(
            "INSERT INTO ops.dedup_review_queue (feature_id_a, feature_id_b, total_score, "
            "name_score, spatial_score, category_score, status, reviewed_by, reviewed_at, "
            "decision_reason) VALUES (LEAST(CAST(:a AS uuid), CAST(:b AS uuid)), "
            "GREATEST(CAST(:a AS uuid), CAST(:b AS uuid)), 90, 90, 90, 90, :s, CAST(:by AS text), "
            "CASE WHEN CAST(:by AS text) IS NULL THEN NULL ELSE now() END, NULL)"
        ),
        {
            "a": left,
            "b": right,
            "s": status,
            "by": None if status == "pending" else "reviewer",
        },
    )


async def test_undo_restores_every_row_the_transition_changed(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    await feature_repo.load_bundles(
        session, [_master_bundle("되돌림박물관", _offset(21000), "undo-master")]
    )
    master = await _master_id(session, "undo-master")
    attach = await _mcst_feature(session, "barrier_free_places_csv", "되돌림박물관", 21005)
    second = await _mcst_feature(session, "independent_bookstores_csv", "되돌림박물관", 21006)
    survivor = await _mcst_feature(session, "independent_bookstores_csv", "되돌림책방", 21400)
    collapse = await _mcst_feature(
        session, "family_infant_culture_facilities_csv", "되돌림책방", 21402
    )
    retire = await _mcst_feature(
        session, "pet_friendly_culture_facilities_csv", "되돌림동물병원", 21800
    )
    ids = (master, attach, second, survivor, collapse, retire)
    for feature_id, content_id, position in (
        (master, "p-a", 0), (attach, "p-a", 0), (attach, "p-b", 1),
        (second, "p-b", 0), (second, "p-c", 1),
    ):
        await _photo(session, feature_id, content_id, position)
    await _curation(
        session,
        (master, "shared", "component-01"),
        (attach, "shared", "component-02"),
        (attach, "attach-only", "primary"),
        (second, "second-only", "primary"),
        (collapse, "collapse-only", "primary"),
    )
    await _review(session, attach, survivor, "pending")
    await _review(session, collapse, retire, "accepted")
    before = await _snapshot(session, *ids)
    plan = await _plan(
        session,
        [
            PlanEntry(attach, "mcst_barrier_free_places_csv", "attach", master, {}),
            PlanEntry(second, "mcst_independent_bookstores_csv", "attach", master, {}),
            PlanEntry(
                collapse, "mcst_family_infant_culture_facilities_csv", "collapse", survivor, {}
            ),
            PlanEntry(retire, "mcst_pet_friendly_culture_facilities_csv", "retire", None, {}),
        ],
    )
    assert (await _run(session, plan)).counts() == {
        "attach:done": 2, "collapse:done": 1, "retire:done": 1,
    }
    assert await _snapshot(session, *ids) != before
    assert await list_transition_pairs(session, plan_sha256=plan.plan_sha256) == tuple(
        sorted([(attach, master), (second, master), (collapse, survivor)])
    )

    [result] = await _undo(session, plan.plan_sha256)

    assert result.counts() == {"attach:done": 2, "collapse:done": 1, "retire:done": 1}
    assert await _snapshot(session, *ids) == before
    with pytest.raises(ValueError, match="짝 3개"):
        await list_transition_pairs(session, plan_sha256=plan.plan_sha256)
    # 이미 보낸 PinVi 사건은 남는다.
    assert len(await _events_for(session, attach)) == 1

    [again] = await _undo(session, plan.plan_sha256)
    assert again.counts() == {
        "attach:not_retired": 2, "collapse:not_retired": 1, "retire:not_retired": 1,
    }
    commands = await session.scalar(
        text(
            "SELECT count(*) FROM ops.domain_commands "
            "WHERE operation = 'system.mcst-theme-transition.undo.v1'"
        )
    )
    assert commands == 1


async def test_undo_leaves_what_changed_after_the_transition(
    migrated_session: AsyncSession,
) -> None:
    """나중에 사람이 고친 항목과, 같은 대상에 나중에 합친 장소가 있으면 아무것도 쓰지 않는다."""

    session = migrated_session
    await feature_repo.load_bundles(
        session, [_master_bundle("뒤변경박물관", _offset(23000), "undo-later")]
    )
    master = await _master_id(session, "undo-later")
    first = await _mcst_feature(session, "barrier_free_places_csv", "뒤변경박물관", 23005)
    second = await _mcst_feature(session, "independent_bookstores_csv", "뒤변경박물관", 23006)
    await _curation(session, (first, "first", "primary"), (second, "second", "primary"))
    plan = await _plan(
        session,
        [
            PlanEntry(first, "mcst_barrier_free_places_csv", "attach", master, {}),
            PlanEntry(second, "mcst_independent_bookstores_csv", "attach", master, {}),
        ],
    )
    assert (await _run(session, plan)).counts() == {"attach:done": 2}

    early, late = (
        str(feature_id)
        for (feature_id,) in await session.execute(
            text(
                "SELECT i.feature_id FROM ops.mcst_theme_transition_items AS i "
                "JOIN ops.mcst_theme_transition_batches AS b USING (batch_id) "
                "WHERE b.plan_sha256 = :sha ORDER BY i.transition_id"
            ),
            {"sha": plan.plan_sha256},
        )
    )
    [blocked] = await _undo(session, plan.plan_sha256, feature_ids=[early])
    assert [(o.status, o.detail) for o in blocked.outcomes] == [("later_item", late)]

    await session.execute(
        text(
            "UPDATE feature.curation_items SET item_title = '사람이 고침', updated_by = 'editor', "
            "updated_at = clock_timestamp() WHERE external_item_id = :e"
        ),
        {"e": "second" if late == second else "first"},
    )
    touched = await _snapshot(session, master, first, second)
    [changed] = await _undo(session, plan.plan_sha256, feature_ids=[late])
    assert [(o.status, o.detail) for o in changed.outcomes] == [("changed", "curation_item")]
    assert await _snapshot(session, master, first, second) == touched
    assert await _state(session, late) == ("retired", "suppressed")


async def test_undo_one_feature_only(migrated_session: AsyncSession) -> None:
    session = migrated_session
    await feature_repo.load_bundles(
        session, [_master_bundle("하나만박물관", _offset(25000), "undo-one")]
    )
    master = await _master_id(session, "undo-one")
    one = await _mcst_feature(session, "barrier_free_places_csv", "하나만박물관", 25005)
    other = await _mcst_feature(session, "independent_bookstores_csv", "하나만박물관", 25006)
    plan = await _plan(
        session,
        [
            PlanEntry(one, "mcst_barrier_free_places_csv", "attach", master, {}),
            PlanEntry(other, "mcst_independent_bookstores_csv", "attach", master, {}),
        ],
    )
    await _run(session, plan)

    [result] = await _undo(session, plan.plan_sha256, feature_ids=[one])

    assert result.counts() == {"attach:done": 1}
    assert await _state(session, one) == ("active", "published")
    assert await _state(session, other) == ("retired", "suppressed")


async def test_undo_skips_only_the_feature_held_by_a_later_dedup_case(
    migrated_session: AsyncSession,
) -> None:
    """합친 뒤 생긴 중복 판정 사건은 그 장소만 막는다. 같은 batch의 나머지는 되돌린다."""

    session = migrated_session
    await feature_repo.load_bundles(
        session,
        [
            _master_bundle("붙잡힌박물관", _offset(27000), "undo-held"),
            _master_bundle("안잡힌박물관", _offset(28000), "undo-free"),
        ],
    )
    held_target = await _master_id(session, "undo-held")
    free_target = await _master_id(session, "undo-free")
    held = await _mcst_feature(session, "barrier_free_places_csv", "붙잡힌박물관", 27005)
    free = await _mcst_feature(session, "independent_bookstores_csv", "안잡힌박물관", 28005)
    entity = await _entity_key(session, held)
    plan = await _plan(
        session,
        [
            PlanEntry(held, "mcst_barrier_free_places_csv", "attach", held_target, {}),
            PlanEntry(free, "mcst_independent_bookstores_csv", "attach", free_target, {}),
        ],
    )
    assert (await _run(session, plan)).counts() == {"attach:done": 2}
    await _hold_link(session, held_target, entity)
    before = await _snapshot(session, held_target, held)

    [result] = await _undo(session, plan.plan_sha256)

    assert {(o.feature_id, o.status, o.detail) for o in result.outcomes} == {
        (held, "conflict", "manual_provider_dedup_case"),
        (free, "done", None),
    }
    assert await _snapshot(session, held_target, held) == before
    assert await _state(session, free) == ("active", "published")
