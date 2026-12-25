"""ADR-121 R4 전환 실행기 — 실 PostGIS에서 attach·collapse·retire와 M05 사건.

``migrated_session``(테스트 끝에 rollback) 안에서 실행기를 **API runtime 로그인**으로 돌린다 —
사건 writer는 ``session_user = ktm_feature_service``와 admin executor membership을 요구한다.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.cli.mcst_theme_plan import _dedup_case_provider_ids
from kortravelmap.core.theme_attach import PlanEntry
from kortravelmap.infra import feature_repo
from kortravelmap.infra.mcst_theme_transition_repo import (
    TransitionBatchResult,
    TransitionPlan,
    build_transition_plan,
    execute_transition_batch,
    load_transition_plan,
)
from tests.integration.conftest import as_api_runtime
from tests.integration.test_theme_attach_load import (
    _feature_of_entity,
    _master_bundle,
    _master_id,
    _mcst_bundles,
    _offset,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration


async def _mcst_feature(session: AsyncSession, slug: str, name: str, east_m: float) -> str:
    [bundle] = await _mcst_bundles(slug, (name, _offset(east_m)))
    await feature_repo.load_bundles(session, [bundle])
    [(feature_id, _role)] = await _feature_of_entity(
        session, str(bundle.feature.provider_natural_key), f"mcst_{slug}"
    )
    return feature_id


async def _revision(session: AsyncSession, feature_id: str) -> int:
    return int(
        (
            await session.execute(
                text("SELECT row_revision FROM feature.features WHERE feature_id = :id"),
                {"id": feature_id},
            )
        ).scalar_one()
    )


async def _state(session: AsyncSession, feature_id: str) -> tuple[str, str]:
    row = (
        await session.execute(
            text(
                "SELECT lifecycle_state, publication_state FROM feature.features "
                "WHERE feature_id = :id"
            ),
            {"id": feature_id},
        )
    ).one()
    return str(row[0]), str(row[1])


async def _plan(session: AsyncSession, entries: list[PlanEntry]) -> TransitionPlan:
    revisions = {entry.feature_id: await _revision(session, entry.feature_id) for entry in entries}
    plan = build_transition_plan(entries, revisions=revisions, rule_version="theme-attach-v1")
    # 계획 파일 왕복이 같은 계획을 돌려준다(sha 검증 포함).
    assert load_transition_plan(plan.as_json()) == plan
    return plan


async def _run(
    session: AsyncSession, plan: TransitionPlan, *, batch_size: int = 500
) -> TransitionBatchResult:
    async with session.begin_nested(), as_api_runtime(session):
        return await execute_transition_batch(
            session, plan=plan, batch_size=batch_size, batch_index=0, items=plan.items
        )


async def _events_for(session: AsyncSession, feature_id: str) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            text(
                "SELECT action, origin_kind, CAST(case_id AS text) AS case_id, "
                "CAST(resolution_id AS text) AS resolution_id, "
                "CAST(replacement_feature_id AS text) AS replacement, event_payload, "
                "event_sha256, manual_case_ref, mcst_item_ref "
                "FROM ops.feature_reference_reconciliation_events "
                "WHERE old_feature_id = CAST(:id AS uuid)"
            ),
            {"id": feature_id},
        )
    ).mappings().all()
    return [dict(row) for row in rows]


async def test_attach_collapse_and_retire_emit_m05_events(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    await feature_repo.load_bundles(
        session, [_master_bundle("전환테스트박물관", _offset(7000), "tr-master-1")]
    )
    master = await _master_id(session, "tr-master-1")
    attach = await _mcst_feature(session, "barrier_free_places_csv", "전환테스트박물관", 7005)
    survivor = await _mcst_feature(session, "independent_bookstores_csv", "전환테스트책방", 7400)
    collapse = await _mcst_feature(
        session, "family_infant_culture_facilities_csv", "전환테스트책방", 7402
    )
    retire = await _mcst_feature(
        session, "pet_friendly_culture_facilities_csv", "전환테스트동물병원", 7800
    )
    # 패자를 가리키는 열린 dedup 검토 행은 전환과 함께 닫힌다.
    await session.execute(
        text(
            "INSERT INTO ops.dedup_review_queue (feature_id_a, feature_id_b, total_score, "
            "name_score, spatial_score, category_score) VALUES ("
            "LEAST(CAST(:a AS uuid), CAST(:b AS uuid)), GREATEST(CAST(:a AS uuid), "
            "CAST(:b AS uuid)), 90, 90, 90, 90)"
        ),
        {"a": collapse, "b": survivor},
    )
    plan = await _plan(
        session,
        [
            PlanEntry(attach, "mcst_barrier_free_places_csv", "attach", master, {}),
            PlanEntry(
                collapse, "mcst_family_infant_culture_facilities_csv", "collapse", survivor, {}
            ),
            PlanEntry(retire, "mcst_pet_friendly_culture_facilities_csv", "retire", None, {}),
        ],
    )

    result = await _run(session, plan)

    assert result.counts() == {"attach:done": 1, "collapse:done": 1, "retire:done": 1}
    for loser in (attach, collapse, retire):
        assert await _state(session, loser) == ("retired", "suppressed")
    assert await _state(session, master) == ("active", "published")
    assert await _state(session, survivor) == ("active", "published")
    # 병합된 MCST link는 master에 enrichment로 붙는다(master의 primary는 그대로).
    roles = sorted(
        str(role)
        for (role,) in (
            await session.execute(
                text(
                    "SELECT source_role FROM provider_sync.source_links "
                    "WHERE feature_id = CAST(:id AS uuid)"
                ),
                {"id": master},
            )
        ).all()
    )
    assert roles == ["enrichment", "primary"]

    [attach_event] = await _events_for(session, attach)
    [collapse_event] = await _events_for(session, collapse)
    [retire_event] = await _events_for(session, retire)
    assert (attach_event["action"], attach_event["replacement"]) == ("rebind", master)
    assert (collapse_event["action"], collapse_event["replacement"]) == ("rebind", survivor)
    assert (retire_event["action"], retire_event["replacement"]) == ("detach", None)
    for event in (attach_event, collapse_event, retire_event):
        assert event["origin_kind"] == "mcst_theme_transition"
        assert event["manual_case_ref"] is None
        assert event["mcst_item_ref"] is not None
        payload = event["event_payload"]
        # PinVi 소비 모델이 요구하는 키 그대로 — case/resolution은 batch/item이다.
        assert set(payload) == {
            "payload_schema_version", "event_id", "event_sequence", "occurred_at", "case_id",
            "resolution_id", "action", "old_feature", "replacement_feature",
            "manual_retire_transition_id", "manual_retire_row_revision_after_transition",
            "command_id",
        }
        assert payload["case_id"] == event["case_id"]
        assert payload["resolution_id"] == event["resolution_id"]
        assert payload["manual_retire_row_revision_after_transition"] >= 2
    # sha는 jsonb 본문 렌더링의 sha256이다(M05와 같은 규칙).
    rendered = (
        await session.execute(
            text(
                "SELECT event_payload::text FROM ops.feature_reference_reconciliation_events "
                "WHERE old_feature_id = CAST(:id AS uuid)"
            ),
            {"id": retire},
        )
    ).scalar_one()
    assert hashlib.sha256(rendered.encode("utf-8")).hexdigest() == retire_event["event_sha256"]

    # 장부에 되돌림 근거가 남는다.
    before = (
        await session.execute(
            text(
                "SELECT before_state FROM ops.mcst_theme_transition_items "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": attach},
        )
    ).scalar_one()
    assert before["lifecycle_state"] == "active"
    assert [link["source_role"] for link in before["links"]] == ["primary"]
    assert [link["source_role"] for link in before["target_links"]] == ["primary"]

    # 단독 퇴역은 lifecycle override를 남긴다 — provider 재적재가 되살리지 않는다.
    override = (
        await session.execute(
            text(
                "SELECT override_value FROM ops.feature_overrides "
                "WHERE feature_id = CAST(:id AS uuid) AND field_path = 'lifecycle_state' "
                "AND status = 'active'"
            ),
            {"id": retire},
        )
    ).scalar_one()
    assert override == "retired"

    review_status = (
        await session.execute(
            text(
                "SELECT status FROM ops.dedup_review_queue "
                "WHERE CAST(:id AS uuid) IN (feature_id_a, feature_id_b)"
            ),
            {"id": collapse},
        )
    ).scalar_one()
    assert review_status == "ignored"

    # 같은 계획의 같은 batch는 다시 돌지 않는다.
    again = await _run(session, plan)
    assert again.skipped_batch
    # 다른 batch 크기로 다시 돌리면 batch는 새로 잡히지만 Feature는 하나도 다시 바뀌지 않는다.
    resized = await _run(session, plan, batch_size=1)
    assert not resized.skipped_batch
    assert resized.counts() == {
        "attach:already_done": 1,
        "collapse:already_done": 1,
        "retire:already_done": 1,
    }
    assert len(await _events_for(session, attach)) == 1


async def test_stale_plan_rows_are_skipped_without_changes(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    await feature_repo.load_bundles(
        session, [_master_bundle("낡은계획테스트관", _offset(9000), "tr-master-stale")]
    )
    master = await _master_id(session, "tr-master-stale")
    loser = await _mcst_feature(session, "barrier_free_places_csv", "낡은계획테스트관", 9004)
    revisions = {loser: await _revision(session, loser) + 7}  # 계획 뒤에 바뀐 것처럼
    plan = build_transition_plan(
        [PlanEntry(loser, "mcst_barrier_free_places_csv", "attach", master, {})],
        revisions=revisions,
        rule_version="theme-attach-v1",
    )

    result = await _run(session, plan)

    assert result.counts() == {"attach:stale_revision": 1}
    assert await _state(session, loser) == ("active", "published")
    assert await _events_for(session, loser) == []


async def test_retired_target_is_skipped(migrated_session: AsyncSession) -> None:
    session = migrated_session
    gone = await _mcst_feature(session, "pet_friendly_culture_facilities_csv", "사라질곳", 9600)
    loser = await _mcst_feature(session, "barrier_free_places_csv", "사라질곳", 9603)
    first = await _plan(
        session, [PlanEntry(gone, "mcst_pet_friendly_culture_facilities_csv", "retire", None, {})]
    )
    assert (await _run(session, first)).counts() == {"retire:done": 1}
    second = await _plan(
        session, [PlanEntry(loser, "mcst_barrier_free_places_csv", "collapse", gone, {})]
    )

    result = await _run(session, second)

    assert result.counts() == {"collapse:stale_target": 1}
    assert await _state(session, loser) == ("active", "published")
    assert await _events_for(session, loser) == []


async def test_merge_into_retired_master_is_refused(migrated_session: AsyncSession) -> None:
    from kortravelmap.infra.merge_repo import MergeConflictError, apply_feature_merge

    session = migrated_session
    gone = await _mcst_feature(session, "pet_friendly_culture_facilities_csv", "퇴역마스터", 9900)
    loser = await _mcst_feature(session, "barrier_free_places_csv", "퇴역마스터", 9903)
    first = await _plan(
        session, [PlanEntry(gone, "mcst_pet_friendly_culture_facilities_csv", "retire", None, {})]
    )
    assert (await _run(session, first)).counts() == {"retire:done": 1}

    with pytest.raises(MergeConflictError, match="active"):
        async with session.begin_nested():
            await apply_feature_merge(session, master_id=gone, loser_id=loser)
    assert await _state(session, loser) == ("active", "published")


async def test_excluded_pair_is_left_untouched(migrated_session: AsyncSession) -> None:
    """``--exclude barrier_free_places:collapse`` — 그 쌍의 Feature는 그대로, 나머지는 전환."""

    session = migrated_session
    await feature_repo.load_bundles(
        session, [_master_bundle("제외테스트박물관", _offset(11000), "tr-master-excl")]
    )
    master = await _master_id(session, "tr-master-excl")
    attach = await _mcst_feature(session, "barrier_free_places_csv", "제외테스트박물관", 11005)
    survivor = await _mcst_feature(session, "independent_bookstores_csv", "제외테스트책방", 11400)
    held = await _mcst_feature(session, "barrier_free_places_csv", "제외테스트책방", 11402)
    entries = [
        PlanEntry(attach, "mcst_barrier_free_places_csv", "attach", master, {}),
        PlanEntry(held, "mcst_barrier_free_places_csv", "collapse", survivor, {}),
    ]
    revisions = {entry.feature_id: await _revision(session, entry.feature_id) for entry in entries}
    held_revision = revisions[held]
    plan = build_transition_plan(
        entries,
        revisions=revisions,
        rule_version="theme-attach-v1",
        exclusions=(("mcst_barrier_free_places_csv", "collapse"),),
    )
    assert load_transition_plan(plan.as_json()) == plan
    assert [item.feature_id for item in plan.excluded_items] == [held]

    result = await _run(session, plan)

    assert result.counts() == {"attach:done": 1}
    assert await _state(session, attach) == ("retired", "suppressed")
    assert await _state(session, held) == ("active", "published")
    assert await _revision(session, held) == held_revision
    assert await _events_for(session, held) == []
    ledger = (
        await session.execute(
            text(
                "SELECT count(*) FROM ops.mcst_theme_transition_items "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": held},
        )
    ).scalar_one()
    assert ledger == 0
    # 제외 행을 억지로 넘기면 아무것도 쓰지 않고 거부한다.
    with pytest.raises(ValueError, match="제외한 행"):
        async with session.begin_nested(), as_api_runtime(session):
            await execute_transition_batch(
                session, plan=plan, batch_size=1, batch_index=0, items=plan.excluded_items
            )
    assert await _state(session, held) == ("active", "published")


async def test_merge_moves_gallery_images_and_closes_marked_pairs(
    migrated_session: AsyncSession,
) -> None:
    """관광사진은 대상으로 옮기고(겹치면 한 장만), 중복 표시한 쌍도 닫고 이전 값을 남긴다."""

    session = migrated_session
    await feature_repo.load_bundles(
        session, [_master_bundle("사진테스트박물관", _offset(12000), "tr-master-photo")]
    )
    master = await _master_id(session, "tr-master-photo")
    loser = await _mcst_feature(session, "barrier_free_places_csv", "사진테스트박물관", 12005)
    other = await _mcst_feature(session, "independent_bookstores_csv", "사진테스트책방", 12400)
    for feature_id, content_id, position in (
        (master, "photo-a", 0),
        (loser, "photo-a", 0),
        (loser, "photo-b", 1),
        (loser, "photo-c", 2),
    ):
        await session.execute(
            text(
                "INSERT INTO feature.place_gallery_images (feature_id, gallery_content_id, "
                "position, image_url, title, match_rule, match_evidence) VALUES "
                "(CAST(:f AS uuid), :c, :p, 'https://example.invalid/' || :c, :c, 'test', '{}')"
            ),
            {"f": feature_id, "c": content_id, "p": position},
        )
    await session.execute(
        text(
            "INSERT INTO ops.dedup_review_queue (feature_id_a, feature_id_b, total_score, "
            "name_score, spatial_score, category_score, status, reviewed_by, reviewed_at, "
            "decision_reason) VALUES (LEAST(CAST(:a AS uuid), CAST(:b AS uuid)), "
            "GREATEST(CAST(:a AS uuid), CAST(:b AS uuid)), 90, 90, 90, 90, 'accepted', "
            "'reviewer', now(), '같은 곳')"
        ),
        {"a": loser, "b": other},
    )
    plan = await _plan(
        session, [PlanEntry(loser, "mcst_barrier_free_places_csv", "attach", master, {})]
    )

    assert (await _run(session, plan)).counts() == {"attach:done": 1}

    photos = (
        await session.execute(
            text(
                "SELECT CAST(feature_id AS text), gallery_content_id "
                "FROM feature.place_gallery_images "
                "WHERE feature_id IN (CAST(:a AS uuid), CAST(:b AS uuid)) "
                "ORDER BY position, gallery_content_id"
            ),
            {"a": master, "b": loser},
        )
    ).all()
    assert [tuple(row) for row in photos] == [
        (master, "photo-a"), (master, "photo-b"), (master, "photo-c"),
    ]
    status = (
        await session.execute(
            text(
                "SELECT status FROM ops.dedup_review_queue "
                "WHERE CAST(:id AS uuid) IN (feature_id_a, feature_id_b)"
            ),
            {"id": loser},
        )
    ).scalar_one()
    assert status == "ignored"
    before, evidence = (
        await session.execute(
            text(
                "SELECT before_state, evidence FROM ops.mcst_theme_transition_items "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": loser},
        )
    ).one()
    assert [row["gallery_content_id"] for row in before["gallery_images"]] == [
        "photo-a", "photo-b", "photo-c",
    ]
    assert [row["gallery_content_id"] for row in before["target_gallery_images"]] == ["photo-a"]
    assert (evidence["gallery_images_moved"], evidence["gallery_images_dropped"]) == (2, 1)
    [closed] = evidence["closed_reviews"]
    assert (closed["status"], closed["reviewed_by"], closed["decision_reason"]) == (
        "accepted", "reviewer", "같은 곳",
    )


async def _entity_key(session: AsyncSession, feature_id: str) -> str:
    return str(
        await session.scalar(
            text(
                "SELECT source_entity_key FROM provider_sync.source_links "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": feature_id},
        )
    )


async def _hold_link(session: AsyncSession, feature_id: str, entity: str) -> None:
    """수동/provider 중복 판정 사건이 이 link를 붙잡게 한다."""

    # 사건의 다른 부모는 이 시험과 상관없어 FK를 잠시 끄고 심는다.
    await session.execute(text("SET LOCAL session_replication_role = replica"))
    await session.execute(
        text(
            """
INSERT INTO ops.manual_provider_dedup_cases (manual_feature_id, manual_creation_command_id,
    manual_feature_row_revision, provider_feature_id, provider_feature_row_revision,
    provider_dataset_id, source_entity_key, source_record_key, source_record_raw_payload_hash,
    source_head_observed_at, manual_feature_snapshot, provider_feature_snapshot, scorer_id,
    scorer_input_sha256, name_score, spatial_score, category_score, total_score,
    distance_meters, evidence_fingerprint, detector_causation, decision_fingerprint)
SELECT x_extension.gen_random_uuid(), 1, 1, sl.feature_id, 1, se.provider_dataset_id,
       sl.source_entity_key, 'record', 'a', now(), '{}', '{}', 'manual-provider-v1',
       repeat('a', 64), 1, 1, 1, 1, 0, repeat('a', 64), '{}', repeat('a', 64)
  FROM provider_sync.source_links AS sl
  JOIN provider_sync.source_entities AS se USING (source_entity_key)
 WHERE sl.feature_id = CAST(:feature_id AS uuid) AND sl.source_entity_key = :entity
"""
        ),
        {"feature_id": feature_id, "entity": entity},
    )
    await session.execute(text("SET LOCAL session_replication_role = origin"))


async def test_link_held_by_dedup_case_is_skipped_and_batch_continues(
    migrated_session: AsyncSession,
) -> None:
    """중복 판정 사건이 붙잡은 link는 그 행만 ``conflict``로 남고 나머지 행은 끝까지 간다."""

    session = migrated_session
    await feature_repo.load_bundles(
        session,
        [
            _master_bundle("사건테스트박물관", _offset(14000), "tr-master-case-a"),
            _master_bundle("사건테스트미술관", _offset(15000), "tr-master-case-b"),
        ],
    )
    held_target = await _master_id(session, "tr-master-case-a")
    free_target = await _master_id(session, "tr-master-case-b")
    held = await _mcst_feature(session, "barrier_free_places_csv", "사건테스트박물관", 14005)
    free = await _mcst_feature(session, "independent_bookstores_csv", "사건테스트미술관", 15005)
    await _hold_link(session, held, await _entity_key(session, held))
    # 계획기는 실행 로그인으로만 사건을 읽는다 — 다른 로그인이면 "확인 안 함"이다.
    assert await _dedup_case_provider_ids(session) is None
    async with as_api_runtime(session):
        assert await _dedup_case_provider_ids(session) == {held}
    plan = await _plan(
        session,
        [
            PlanEntry(held, "mcst_barrier_free_places_csv", "attach", held_target, {}),
            PlanEntry(free, "mcst_independent_bookstores_csv", "attach", free_target, {}),
        ],
    )

    result = await _run(session, plan)

    assert result.counts() == {"attach:conflict": 1, "attach:done": 1}
    [skipped] = [outcome for outcome in result.outcomes if outcome.status == "conflict"]
    assert (skipped.feature_id, skipped.detail) == (held, "manual_provider_dedup_case")
    assert await _state(session, held) == ("active", "published")
    assert (await _state(session, free))[0] == "retired"
    assert await _events_for(session, held) == []


async def test_plan_file_tampering_is_rejected() -> None:
    plan = build_transition_plan(
        [PlanEntry("00000000-0000-7000-8000-000000000001", "d", "retire", None, {})],
        revisions={"00000000-0000-7000-8000-000000000001": 3},
        rule_version="theme-attach-v1",
    )
    payload = plan.as_json()
    payload["items"][0]["row_revision"] = 4
    with pytest.raises(ValueError, match="plan_sha256"):
        load_transition_plan(payload)
