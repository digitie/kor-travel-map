"""Dagster maintenance job이 호출하는 consistency/dedup client 경로 검증."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from hashlib import md5
from typing import TYPE_CHECKING

import pytest
from geoalchemy2 import WKTElement
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.infra.dedup_refresh_repo import DedupRefreshScope
from kortravelmap.infra.dedup_repo import DedupQueueResult
from kortravelmap.infra.models import (
    FeatureRow,
    SourceEntityHeadRow,
    SourceEntityRow,
    SourceLinkRow,
    SourceRecordRow,
)
from tests.integration._db_cleanup import truncate_committed_test_rows
from tests.integration._feature_ids import feature_uuid

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration._subtype_seed import seed_feature_subtype

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)
_TEMPLE_CAT = "01070100"
_TRUNCATE_SQL = (
    "TRUNCATE feature.features, provider_sync.source_entities, "
    "provider_sync.source_records, "
    "provider_sync.source_links, ops.dedup_review_queue, "
    "ops.feature_consistency_reports RESTART IDENTITY CASCADE"
)


@pytest.fixture
async def map_client(
    migrated_engine: AsyncEngine,
) -> AsyncIterator[AsyncKorTravelMapClient]:
    client = AsyncKorTravelMapClient(migrated_engine)
    try:
        yield client
    finally:
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, _TRUNCATE_SQL)


async def test_consistency_dedup_refresh_client_updates_queue_and_report(
    migrated_engine: AsyncEngine,
    map_client: AsyncKorTravelMapClient,
) -> None:
    await _seed_feature_with_source(
        migrated_engine,
        label="dagster-knps-temple",
        source_record_key="sr-knps-temple",
        provider="knps",
        dataset_key="knps_cultural_resources",
        name="불국사",
    )
    await _seed_feature_with_source(
        migrated_engine,
        label="dagster-heritage-temple",
        source_record_key="sr-heritage-temple",
        provider="krheritage",
        dataset_key="krheritage_heritage_features",
        name="불국사",
    )

    dedup = await map_client.refresh_dedup_candidates_for_scope_pair(
        DedupRefreshScope(
            provider="knps",
            dataset_key="knps_cultural_resources",
            categories=(_TEMPLE_CAT,),
            limit=20,
        ),
        DedupRefreshScope(
            provider="krheritage",
            dataset_key="krheritage_heritage_features",
            categories=(_TEMPLE_CAT,),
            limit=20,
        ),
    )
    report = await map_client.run_consistency_report(
        persist=True,
        sample_limit=5,
        dedup_pending_threshold=0,
    )

    assert len(dedup.candidates) == 1
    assert dedup.queue.inserted == 1
    assert report.severity_max == "WARN", report.cases_json()
    assert report.summary["by_code"]["F4"] == 1

    async with AsyncSession(migrated_engine) as session:
        queue_count = (
            await session.execute(
                text(
                    "SELECT count(*) FROM ops.dedup_review_queue "
                    "WHERE status = 'pending'"
                )
            )
        ).scalar_one()
        report_count = (
            await session.execute(
                text("SELECT count(*) FROM ops.feature_consistency_reports")
            )
        ).scalar_one()

    assert int(queue_count) == 1
    assert int(report_count) == 1


async def test_dedup_refresh_compares_without_holding_a_connection_and_drops_stale(
    migrated_engine: AsyncEngine,
    map_client: AsyncKorTravelMapClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """비교 동안 연결을 쥐지 않고, 그 사이 비활성화된 Feature가 든 후보는 버린다(2026-11-29).

    n150 ``idle_in_transaction_session_timeout=10min`` 아래 비교가 10분을 넘으면 한
    transaction으로 묶인 refresh는 연결이 끊겨 죽었다(2026-11-24~28).
    """
    await _seed_feature_with_source(
        migrated_engine,
        label="stale-knps-temple",
        source_record_key="sr-stale-knps-temple",
        provider="knps",
        dataset_key="knps_cultural_resources",
        name="불국사",
    )
    await _seed_feature_with_source(
        migrated_engine,
        label="stale-heritage-temple",
        source_record_key="sr-stale-heritage-temple",
        provider="krheritage",
        dataset_key="krheritage_heritage_features",
        name="불국사",
    )
    import kortravelmap.client as client_mod

    real_compare = client_mod.find_dedup_candidates
    checked_out_before = migrated_engine.pool.checkedout()  # type: ignore[attr-defined]
    observed: dict[str, int] = {}

    def _compare_then_deactivate(*args: object, **kwargs: object) -> object:
        observed["checked_out"] = migrated_engine.pool.checkedout()  # type: ignore[attr-defined]
        return real_compare(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(client_mod, "find_dedup_candidates", _compare_then_deactivate)

    # 비교와 쓰기 사이를 흉내 낸다 — 적격 조회 직전에 한쪽 Feature를 숨긴다.
    real_eligible = client_mod.list_dedup_eligible_feature_ids

    async def _hide_then_check(session: AsyncSession, feature_ids: list[str]) -> set[str]:
        async with AsyncSession(migrated_engine) as other, other.begin():
            await other.execute(
                text(
                    "UPDATE feature.features SET publication_state = 'suppressed' "
                    "WHERE feature_id = CAST(:fid AS uuid)"
                ),
                {"fid": str(feature_uuid("stale-heritage-temple"))},
            )
        return await real_eligible(session, feature_ids)

    monkeypatch.setattr(client_mod, "list_dedup_eligible_feature_ids", _hide_then_check)

    dedup = await map_client.refresh_dedup_candidates_for_scope_pair(
        DedupRefreshScope(provider="knps", dataset_key="knps_cultural_resources", limit=20),
        DedupRefreshScope(
            provider="krheritage", dataset_key="krheritage_heritage_features", limit=20
        ),
    )

    # 비교하는 동안 이 client는 연결을 하나도 빌려 가지 않았다(transaction 없음).
    assert observed["checked_out"] == checked_out_before
    assert len(dedup.candidates) == 1
    assert dedup.stale_dropped == 1
    assert dedup.queue == DedupQueueResult()
    async with AsyncSession(migrated_engine) as session:
        queue_count = (
            await session.execute(text("SELECT count(*) FROM ops.dedup_review_queue"))
        ).scalar_one()
    assert int(queue_count) == 0


async def _dataset_id(session: AsyncSession, *, provider: str, dataset_key: str) -> int:
    """fixture 전용 catalog 행을 만들고 canonical id를 돌려준다 (T-VN-33).

    dedup refresh scope는 여전히 provider/dataset_key 표시 자연키를 받지만,
    source entity의 identity는 ``provider_dataset_id`` 하나다.
    """

    return int(
        (
            await session.execute(
                text(
                    """
                    INSERT INTO provider_sync.provider_datasets (
                        provider, dataset_key, display_name, source_kind,
                        is_active, capabilities
                    )
                    SELECT :provider, :dataset_key, :provider, 'system', true,
                           jsonb_build_object('schema_version', 1,
                                              'produces', '[]'::jsonb,
                                              'extensions', '{}'::jsonb)
                    ON CONFLICT (provider, dataset_key) DO UPDATE
                        SET display_name = EXCLUDED.display_name
                    RETURNING provider_dataset_id
                    """
                ),
                {"provider": provider, "dataset_key": dataset_key},
            )
        ).scalar_one()
    )


async def _seed_feature_with_source(
    engine: AsyncEngine,
    *,
    label: str,
    source_record_key: str,
    provider: str,
    dataset_key: str,
    name: str,
    category: str = _TEMPLE_CAT,
    coord_wkt: str | None = "POINT(129.3320 35.7900)",
) -> None:
    """읽어서 알아볼 수 있는 ``label``로 feature 1건 + primary source를 심는다.

    T-VN-39 재키(alembic 309) 뒤 ``feature.features.feature_id``는 uuid다. 이 seed는
    provider 적재 경로가 아니라 **직접 INSERT**이므로 정본 축이고, 종전에 라벨을
    그대로 넣던 자리는 ``feature_uuid(label)``이 유도하는 결정적 uuid가 받는다.
    라벨 자체는 source entity의 자연키(``source_entity_id``)로 남아 이 픽스처가
    무엇을 심는지 계속 읽힌다 — 그 열은 재키와 무관한 provider 문자열이다.
    """
    feature_id = feature_uuid(label)
    source_entity_key = f"se-{source_record_key}"
    async with AsyncSession(engine) as session, session.begin():
        dataset_id = await _dataset_id(session, provider=provider, dataset_key=dataset_key)
        session.add(
            FeatureRow(
                feature_id=feature_id,
                kind="place",
                name=name,
                category=category,
                coord=WKTElement(coord_wkt, srid=4326) if coord_wkt is not None else None,
                # T-VN-34C: 이 seed가 원했던 건 "dedup/consistency가 실제로 훑는
                # 공개 표면 위의 feature"였고, 그 자리를 legacy `status='active'`가
                # 대신하고 있었다. 0097이 status를 물리 삭제했으므로 같은 뜻을
                # 3축으로 적는다 — dedup_refresh_repo의 후보 SQL이 요구하는
                # 술어가 정확히 active/published/valid 세 개다(축 하나라도 빠지면
                # draft·suppressed·quarantined 행이 후보로 새어 들어온다).
                lifecycle_state="active",
                publication_state="published",
                quality_state="valid",
                created_at=_NOW,
                updated_at=_NOW,
            )
        )
        session.add(
            SourceEntityRow(
                source_entity_key=source_entity_key,
                provider_dataset_id=dataset_id,
                source_entity_type="place",
                source_entity_id=label,
                first_seen_at=_NOW,
                last_seen_at=_NOW,
            )
        )
        await session.flush()
        # T-VN-35: place는 subtype 행이 정본이다 — 없으면 consistency F2가 잡는다.
        await seed_feature_subtype(session, feature_id=feature_id, kind="place")
        session.add(
            SourceRecordRow(
                source_record_key=source_record_key,
                source_entity_key=source_entity_key,
                # ck_source_records_payload_hash_canonical = ^[0-9a-f]{1,64}$
                raw_payload_hash=md5(source_record_key.encode()).hexdigest(),
                raw_data={"label": label, "name": name},
                fetched_at=_NOW,
                imported_at=_NOW,
            )
        )
        await session.flush()
        session.add(
            SourceEntityHeadRow(
                source_entity_key=source_entity_key,
                current_source_record_key=source_record_key,
                observed_at=_NOW,
            )
        )
        await session.flush()
        session.add(
            SourceLinkRow(
                feature_id=feature_id,
                source_entity_key=source_entity_key,
                source_role="primary",
                match_method="natural_key",
                confidence=100,
                created_at=_NOW,
            )
        )


# ── refresh가 다시 내보내지 않은 pending 행 재채점 (2026-11-30) ──────────────

_BOOKSTORE_CAT = "02020000"
_ATTRACTION_CAT = "01040000"
_CAMP_CAT = "03060000"
_BEACH_CAT = "01050100"
_SEOUL_300M = "POINT(127.0285 37.52670)"
_SEOUL = "POINT(127.0285 37.5240)"
_BUSAN = "POINT(129.0756 35.1796)"
#: 서울 지점에서 북쪽으로 약 438 m(위도 0.00394°) — 달궁2야영장 이동량 규모(리뷰 D2 시나리오).
_SEOUL_438M = "POINT(127.0285 37.52794)"
#: 약 600 m·1,200 m 북쪽.
_SEOUL_600M = "POINT(127.0285 37.52940)"
_SEOUL_1200M = "POINT(127.0285 37.53480)"


async def _seed_review(
    engine: AsyncEngine,
    *,
    label_a: str,
    label_b: str,
    total_score: float,
    decision_reason: str,
    status: str = "pending",
    scored_at_sql: str = "NULL",
    match_rule: str | None = None,
    max_distance_m: float | None = None,
    include_auto_merge: bool | None = None,
) -> str:
    """큐 행 하나를 **낡은 점수**로 직접 심는다(refresh가 다시 내보내지 않은 행 흉내)."""
    left, right = sorted((feature_uuid(label_a), feature_uuid(label_b)))
    async with AsyncSession(engine) as session, session.begin():
        review_id = (
            await session.execute(
                text(
                    "INSERT INTO ops.dedup_review_queue "
                    "(feature_id_a, feature_id_b, total_score, name_score, spatial_score, "
                    " category_score, status, decision_reason, scored_at, match_rule, "
                    " max_distance_m, include_auto_merge) "
                    "VALUES (CAST(:a AS uuid), CAST(:b AS uuid), :score, 100, 99, 100, "
                    f" :status, :reason, {scored_at_sql}, :match_rule, :max_distance_m, "
                    " :include_auto_merge) "
                    "RETURNING review_id::text"
                ),
                {
                    "a": left,
                    "b": right,
                    "score": total_score,
                    "status": status,
                    "reason": decision_reason,
                    "match_rule": match_rule,
                    "max_distance_m": max_distance_m,
                    "include_auto_merge": include_auto_merge,
                },
            )
        ).scalar_one()
    return str(review_id)


async def _queue_rows(engine: AsyncEngine) -> dict[str, dict[str, object]]:
    async with AsyncSession(engine) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT review_id::text AS review_id, status, total_score::float AS total, "
                    "name_score::float AS name, spatial_score::float AS spatial, "
                    "category_score::float AS category, decision_reason, eligibility, scored_at, "
                    "match_rule, max_distance_m, include_auto_merge, "
                    "peak_total_score::float AS peak, peak_scored_at "
                    "FROM ops.dedup_review_queue"
                )
            )
        ).mappings().all()
    return {str(row["review_id"]): dict(row) for row in rows}


async def _database_now(engine: AsyncEngine) -> datetime:
    async with AsyncSession(engine) as session:
        value = (await session.execute(text("SELECT now()"))).scalar_one()
    assert isinstance(value, datetime)
    return value


async def _pair(
    engine: AsyncEngine,
    prefix: str,
    *,
    name_a: str,
    name_b: str | None = None,
    category_a: str = _BOOKSTORE_CAT,
    category_b: str = _BOOKSTORE_CAT,
    coord_a: str | None = _SEOUL,
    coord_b: str | None = _SEOUL,
) -> tuple[str, str]:
    """서로 다른 provider 두 Feature(primary source 포함)를 심고 라벨 둘을 돌려준다."""
    labels = (f"{prefix}-mcst", f"{prefix}-tour")
    for label, provider, name, category, coord in (
        (labels[0], "mcst", name_a, category_a, coord_a),
        (labels[1], "visitkorea", name_b or name_a, category_b, coord_b),
    ):
        await _seed_feature_with_source(
            engine,
            label=label,
            source_record_key=f"sr-{label}",
            provider=provider,
            dataset_key=f"{provider}_rescore",
            name=name,
            category=category,
            coord_wkt=coord,
        )
    return labels


async def _seed_stale_rescore_fixture(engine: AsyncEngine) -> dict[str, str]:
    """다시 내보내지 않은 pending 행 — 진입 규칙마다 하나씩 — 과 건드리면 안 되는 행 둘."""
    rows: dict[str, str] = {}

    # 1. 범주가 바뀐 북카페 쌍(2026-11-30 F7의 주 원인): 이름·좌표 같음, 범주 다름 → 80점,
    #    점수 규칙(반경 없음)에서 적격 — 자동 병합 밴드에서 수동 검토 밴드로 내려온다.
    a, b = await _pair(
        engine, "rs-bookcafe", name_a="최인아책방", category_b=_ATTRACTION_CAT
    )
    rows["bookcafe"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=99.96, decision_reason="auto_merge",
        match_rule="score", include_auto_merge=True,
    )
    # 2. 같은 이름의 먼 서점(거짓 후보 — 다시서점 꼴): 범주까지 달라져 45점 → 규칙 미달.
    a, b = await _pair(
        engine, "rs-far", name_a="다시서점", category_b=_ATTRACTION_CAT, coord_b=_BUSAN
    )
    rows["far"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=65.0, decision_reason="manual_review",
        match_rule="score", include_auto_merge=True,
    )
    # 3. 반경 규칙(300 m) 점수 쌍이 438 m 떨어짐 — 점수는 0.65를 넘지만 반경 밖이라 미달(리뷰 D2).
    a, b = await _pair(
        engine, "rs-radius", name_a="달궁야영장", category_a=_CAMP_CAT, category_b=_CAMP_CAT,
        coord_b=_SEOUL_438M,
    )
    rows["radius"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=95.0, decision_reason="auto_merge",
        match_rule="score_or_same_name", max_distance_m=300.0, include_auto_merge=True,
    )
    # 4. 이름 규칙 행: 반경(1,000 m) 안이면 이름이 같아 적격(점수는 45점), 밖이면 미달.
    a, b = await _pair(
        engine, "rs-name-in", name_a="연의공원", category_b=_ATTRACTION_CAT,
        coord_b=_SEOUL_600M,
    )
    rows["name_in"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=70.0, decision_reason="manual_review",
        match_rule="same_name", max_distance_m=1000.0, include_auto_merge=True,
    )
    a, b = await _pair(
        engine, "rs-name-out", name_a="노들공원", category_b=_ATTRACTION_CAT,
        coord_b=_SEOUL_1200M,
    )
    rows["name_out"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=70.0,
        decision_reason="manual_review:same_name",
        match_rule="same_name", max_distance_m=1000.0, include_auto_merge=True,
    )
    # 4b. 근접 규칙 행(ADR-129 결정 4 후속): 이름이 갈려도(점수 문턱 밑) 같은 범주·근접 반경(600 m
    #     상수) 안이면 적격. 탐색 반경은 없다(점수 규칙처럼 전수 비교).
    a, b = await _pair(
        engine, "rs-proximity", name_a="경포해수욕장", name_b="경포해변",
        category_a=_BEACH_CAT, category_b=_BEACH_CAT, coord_b=_SEOUL_300M,
    )
    rows["proximity"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=60.0,
        decision_reason="manual_review:proximity=300m",
        match_rule="score_or_proximity", include_auto_merge=True,
    )
    # 5. 자동 병합 밴드를 빼는 scope(include_auto_merge=False)인데 지금 자동 병합 밴드 → 미달이
    #    아니라 "자동 병합 점수대"(강한 중복 — 거절로 오도하지 않는다, #1591 N3).
    a, b = await _pair(engine, "rs-band", name_a="책봄")
    rows["band"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=80.0, decision_reason="manual_review",
        match_rule="score", include_auto_merge=False,
    )
    # 6. 한쪽이 은퇴 → dedup 대상 아님.
    a, b = await _pair(engine, "rs-retired", name_a="은퇴할 서점")
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(
            text(
                "UPDATE feature.features SET lifecycle_state = 'retired', "
                "publication_state = 'suppressed' WHERE feature_id = CAST(:fid AS uuid)"
            ),
            {"fid": feature_uuid(b)},
        )
    rows["retired"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=99.0, decision_reason="auto_merge",
        match_rule="score", include_auto_merge=True,
    )
    # 7. 점 규칙인데 한쪽 대표점이 없음 → dedup 대상 아님(점 규칙은 좌표를 요구한다).
    a, b = await _pair(engine, "rs-nocoord", name_a="좌표 없는 서점", coord_b=None)
    rows["no_coord"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=90.0, decision_reason="auto_merge",
        match_rule="score", include_auto_merge=True,
    )
    # 8. 선형 겹침 규칙 — 대표점이 없어도 dedup 대상이고(선 geometry로 올라온다), 판정은 하지
    #    않는다(NULL). upsert도 NULL을 쓰므로 둘이 오가지 않는다(리뷰 D10).
    a, b = await _pair(
        engine, "rs-trail", name_a="천왕봉 등산로", name_b="천왕봉 탐방로", coord_a=None
    )
    rows["route"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=70.0,
        decision_reason="manual_review:route_overlap=0.87", match_rule="route_overlap",
    )
    # 9. 진입 규칙 기록이 없는 행(468 이전): 너그러운 해석에서도 미달이면 미달, 통과하면 미판정.
    a, b = await _pair(
        engine, "rs-legacy-out", name_a="가나다 서점", name_b="XYZ 카페",
        category_b=_ATTRACTION_CAT, coord_b=_BUSAN,
    )
    rows["legacy_out"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=70.0, decision_reason="manual_review"
    )
    a, b = await _pair(engine, "rs-legacy-in", name_a="물레책방", category_b=_ATTRACTION_CAT)
    rows["legacy_in"] = await _seed_review(
        engine, label_a=a, label_b=b, total_score=99.0, decision_reason="auto_merge"
    )
    # 관리자가 이미 판정한 행·경계 뒤에 이미 새로 매긴 행 — 재채점 대상이 아니다.
    rows["rejected"] = await _seed_review(
        engine, label_a="rs-bookcafe-mcst", label_b="rs-far-tour", total_score=88.0,
        decision_reason="manual_review", status="rejected",
        match_rule="score", include_auto_merge=True,
    )
    rows["fresh"] = await _seed_review(
        engine, label_a="rs-far-mcst", label_b="rs-bookcafe-tour", total_score=77.0,
        decision_reason="manual_review", scored_at_sql="now() + interval '1 hour'",
        match_rule="score", include_auto_merge=True,
    )
    return rows


async def test_refresh_then_rescore_reapplies_each_rows_admission_rule(
    migrated_engine: AsyncEngine,
    map_client: AsyncKorTravelMapClient,
) -> None:
    """다시 내보낸 행은 upsert가, 나머지 pending 행은 재채점이 **그 행의 진입 규칙**으로 매긴다.

    닫지 않는다 — 규칙 미달·dedup 대상 아님도 pending으로 남고 ``eligibility``로 구분된다.
    """
    await _seed_feature_with_source(
        migrated_engine,
        label="rescore-knps-temple",
        source_record_key="sr-rescore-knps-temple",
        provider="knps",
        dataset_key="knps_cultural_resources",
        name="불국사",
    )
    await _seed_feature_with_source(
        migrated_engine,
        label="rescore-heritage-temple",
        source_record_key="sr-rescore-heritage-temple",
        provider="krheritage",
        dataset_key="krheritage_heritage_features",
        name="불국사",
    )
    stale = await _seed_stale_rescore_fixture(migrated_engine)
    scored_before = await map_client.current_database_time()

    refresh = await map_client.refresh_dedup_candidates_for_scope_pair(
        DedupRefreshScope(provider="knps", dataset_key="knps_cultural_resources", limit=20),
        DedupRefreshScope(
            provider="krheritage", dataset_key="krheritage_heritage_features", limit=20
        ),
        max_distance_m=500.0,
        match="score_or_same_name",
        include_auto_merge=True,
    )
    assert refresh.queue.inserted == 1
    before = await _queue_rows(migrated_engine)
    (re_emitted_id,) = set(before) - set(stale.values())
    re_emitted = before[re_emitted_id]
    # upsert가 후보를 올린 규칙을 남긴다.
    assert re_emitted["eligibility"] == "eligible"
    assert re_emitted["match_rule"] == "score_or_same_name"
    assert re_emitted["max_distance_m"] == 500.0
    assert re_emitted["include_auto_merge"] is True
    assert isinstance(re_emitted["scored_at"], datetime)
    assert re_emitted["scored_at"] >= scored_before

    result = await map_client.rescore_stale_dedup_reviews(
        scored_before=scored_before, batch_size=3
    )

    # 다시 내보낸 행·판정된 행·경계 뒤에 매긴 행은 빠진다. 3행씩 묶음.
    expected_examined = len(stale) - 2
    assert result.examined == expected_examined
    assert result.updated == expected_examined
    assert result.batches == -(-expected_examined // 3)
    assert dict(result.by_eligibility) == {
        "eligible": 3,  # bookcafe·name_in·proximity
        "below_threshold": 4,  # far·radius·name_out·legacy_out
        "auto_merge_band_excluded": 1,  # band
        "feature_ineligible": 2,  # retired·no_coord
        "unjudged": 2,  # route·legacy_in
    }
    after = await _queue_rows(migrated_engine)
    assert {row["status"] for key, row in after.items() if key != stale["rejected"]} == {
        "pending"
    }

    bookcafe = after[stale["bookcafe"]]
    assert (bookcafe["total"], bookcafe["eligibility"]) == (80.0, "eligible")
    # 자동 병합 밴드에서 수동 검토 밴드로 — 제안은 지금 규칙의 것으로. 규칙 열은 그대로.
    assert bookcafe["decision_reason"] == "manual_review"
    assert (bookcafe["match_rule"], bookcafe["include_auto_merge"]) == ("score", True)
    # 회귀 흔적: pending 동안의 최고점. 심은 행은 최고점 기록 전(468 이전 흉내)이라 시각은 모른다.
    assert (bookcafe["peak"], bookcafe["peak_scored_at"]) == (99.96, None)

    far = after[stale["far"]]
    assert (far["total"], far["eligibility"]) == (45.0, "below_threshold")
    assert far["decision_reason"] == "manual_review"  # 미달이면 제안을 바꾸지 않는다

    radius = after[stale["radius"]]
    assert radius["total"] >= 65.0  # 점수만 보면 수동 검토 밴드
    assert radius["eligibility"] == "below_threshold"  # 그러나 반경 300 m 밖

    name_in = after[stale["name_in"]]
    assert name_in["total"] < 65.0
    assert (name_in["eligibility"], name_in["decision_reason"]) == (
        "eligible",
        "manual_review:same_name",
    )
    assert after[stale["name_out"]]["eligibility"] == "below_threshold"
    proximity = after[stale["proximity"]]
    assert proximity["total"] < 65.0
    assert proximity["eligibility"] == "eligible"
    assert proximity["decision_reason"].startswith("manual_review:proximity=")
    assert proximity["match_rule"] == "score_or_proximity"
    band = after[stale["band"]]
    assert band["total"] >= 85.0
    assert band["eligibility"] == "auto_merge_band_excluded"
    assert band["decision_reason"] == "manual_review"  # 그 규칙의 후보가 아니라 제안은 그대로
    assert after[stale["retired"]]["eligibility"] == "feature_ineligible"
    assert after[stale["no_coord"]]["eligibility"] == "feature_ineligible"

    route = after[stale["route"]]
    assert route["eligibility"] is None
    assert route["decision_reason"] == "manual_review:route_overlap=0.87"
    assert isinstance(route["scored_at"], datetime)

    assert after[stale["legacy_out"]]["eligibility"] == "below_threshold"
    legacy_in = after[stale["legacy_in"]]
    assert legacy_in["eligibility"] is None  # 규칙 기록이 없어 반경·밴드를 확인하지 못한다
    assert legacy_in["match_rule"] is None  # 재채점은 규칙 열을 채우지 않는다
    assert legacy_in["decision_reason"] == "auto_merge"

    for untouched in (stale["rejected"], stale["fresh"]):
        assert after[untouched] == before[untouched]
    assert after[re_emitted_id] == before[re_emitted_id]

    # 10점 이상 하락한 행 전부가 metadata에 남는다(F7이 하루만 보는 회귀의 지속 흔적).
    regressed = {item.review_id: item for item in result.regressions}
    assert {stale["bookcafe"], stale["far"]} <= set(regressed)
    assert regressed[stale["far"]].drop == 20.0
    assert result.dropped >= len(regressed)
    assert stale["name_in"] in regressed  # 70 → 45 — 이름 규칙으로 적격이어도 하락은 하락이다

    # 다시 돌려도 같은 경계로는 더 할 일이 없다(쓴 행은 scored_at이 경계 뒤가 됐다).
    again = await map_client.rescore_stale_dedup_reviews(scored_before=scored_before)
    assert (again.examined, again.batches) == (0, 0)


async def test_rescore_skips_rows_decided_between_read_and_write(
    migrated_engine: AsyncEngine,
    map_client: AsyncKorTravelMapClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """읽기와 쓰기는 다른 transaction이다 — 그 사이 관리자가 판정한 행은 덮어쓰지 않는다."""
    stale = await _seed_stale_rescore_fixture(migrated_engine)
    scored_before = await map_client.current_database_time()
    import kortravelmap.client as client_mod

    real_apply = client_mod.apply_dedup_rescores

    async def _decide_then_apply(
        session: AsyncSession, rescores: object, *, scored_before: datetime
    ) -> set[str]:
        async with AsyncSession(migrated_engine) as other, other.begin():
            await other.execute(
                text(
                    "UPDATE ops.dedup_review_queue SET status = 'accepted', "
                    "reviewed_at = now() WHERE review_id = CAST(:rid AS uuid)"
                ),
                {"rid": stale["bookcafe"]},
            )
        return await real_apply(session, rescores, scored_before=scored_before)  # type: ignore[arg-type]

    monkeypatch.setattr(client_mod, "apply_dedup_rescores", _decide_then_apply)
    before = await _queue_rows(migrated_engine)

    result = await map_client.rescore_stale_dedup_reviews(scored_before=scored_before)

    assert result.updated == result.examined - 1
    decided = (await _queue_rows(migrated_engine))[stale["bookcafe"]]
    assert decided["status"] == "accepted"
    assert decided["total"] == before[stale["bookcafe"]]["total"]
    assert decided["eligibility"] is None
    # 쓰지 않은 행은 회귀 목록에도 없다.
    assert stale["bookcafe"] not in {item.review_id for item in result.regressions}


async def test_rescore_skips_rows_rescored_between_read_and_write(
    migrated_engine: AsyncEngine,
    map_client: AsyncKorTravelMapClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """읽은 뒤 다른 경로가 더 새 점수를 쓰면 ``scored_at`` guard가 덮어쓰기를 막는다."""
    stale = await _seed_stale_rescore_fixture(migrated_engine)
    scored_before = await map_client.current_database_time()
    import kortravelmap.client as client_mod

    real_apply = client_mod.apply_dedup_rescores

    async def _rescore_elsewhere_then_apply(
        session: AsyncSession, rescores: object, *, scored_before: datetime
    ) -> set[str]:
        async with AsyncSession(migrated_engine) as other, other.begin():
            await other.execute(
                text(
                    "UPDATE ops.dedup_review_queue SET total_score = 12.34, "
                    "eligibility = 'eligible', scored_at = now() + interval '1 minute' "
                    "WHERE review_id = CAST(:rid AS uuid)"
                ),
                {"rid": stale["far"]},
            )
        return await real_apply(session, rescores, scored_before=scored_before)  # type: ignore[arg-type]

    monkeypatch.setattr(client_mod, "apply_dedup_rescores", _rescore_elsewhere_then_apply)

    result = await map_client.rescore_stale_dedup_reviews(scored_before=scored_before)

    assert result.updated == result.examined - 1
    newer = (await _queue_rows(migrated_engine))[stale["far"]]
    assert (newer["total"], newer["eligibility"]) == (12.34, "eligible")


async def test_upsert_keeps_rule_history_and_route_overlap_stays_unjudged(
    migrated_engine: AsyncEngine,
    map_client: AsyncKorTravelMapClient,
) -> None:
    """upsert가 진입 규칙·최고점을 남기고 하락을 보고하며, 선형 겹침 행은 늘 NULL이다.

    리뷰 D10·N1.
    """
    from kortravelmap.core.dedup import (
        ROUTE_OVERLAP_RULE,
        DedupAdmissionRule,
        DedupCandidate,
        DedupPoint,
        route_overlap_candidate,
    )
    from kortravelmap.infra.dedup_repo import enqueue_dedup_candidates

    engine = migrated_engine
    a, b = await _pair(engine, "up-hist", name_a="삼일문고")
    fa, fb = feature_uuid(a), feature_uuid(b)

    def candidate(score: float) -> DedupCandidate:
        return DedupCandidate(
            feature_id_a=fa, feature_id_b=fb, name_a="삼일문고", name_b="삼일문고",
            score=score, decision="manual_review", name_score=1.0, spatial_score=1.0,
            category_score=0.0,
        )

    rule = DedupAdmissionRule(match="score", max_distance_m=300.0, include_auto_merge=False)
    peaks: list[tuple[object, object]] = []
    results = []
    # 70 → 90(최고점) → 85(5점 하락 — 문턱 아래) → 70(15점 하락 — 회귀).
    for score in (0.7, 0.9, 0.85, 0.7):
        async with AsyncSession(engine) as session, session.begin():
            results.append(await enqueue_dedup_candidates(session, [candidate(score)], rule=rule))
        (row,) = (await _queue_rows(engine)).values()
        peaks.append((row["peak"], row["peak_scored_at"]))
    assert [peak for peak, _at in peaks] == [70.0, 90.0, 90.0, 90.0]
    # 최고점 시각은 최고점이 오를 때만 바뀐다 — 0.01 변화·하락으로 흔적이 덮이지 않는다(N1).
    first_at, peak_at = peaks[0][1], peaks[1][1]
    assert isinstance(first_at, datetime)
    assert isinstance(peak_at, datetime)
    assert peak_at > first_at
    assert peaks[3][1] == peaks[2][1] == peaks[1][1]
    assert row["total"] == 70.0
    assert (row["match_rule"], row["max_distance_m"], row["include_auto_merge"]) == (
        "score",
        300.0,
        False,
    )
    # refresh upsert 경로의 하락도 회귀로 보고한다 — 10점 이상만(N1).
    assert [r.regressions for r in results[:3]] == [(), (), ()]
    (regression,) = results[3].regressions
    assert (regression.review_id, regression.score_before, regression.score_after) == (
        row["review_id"],
        85.0,
        70.0,
    )
    assert (regression.drop, regression.path) == (15.0, "upsert")

    c, d = await _pair(engine, "up-route", name_a="천왕봉 등산로", name_b="천왕봉 탐방로")
    route = route_overlap_candidate(
        DedupPoint(feature_uuid(c), "천왕봉 등산로", None, _BOOKSTORE_CAT, "place"),
        DedupPoint(feature_uuid(d), "천왕봉 탐방로", None, _BOOKSTORE_CAT, "place"),
        overlap_ratio=0.87,
    )
    async with AsyncSession(engine) as session, session.begin():
        await enqueue_dedup_candidates(session, [route], rule=ROUTE_OVERLAP_RULE)
    route_row = next(
        r for r in (await _queue_rows(engine)).values() if r["match_rule"] == "route_overlap"
    )
    assert route_row["eligibility"] is None
    assert (route_row["max_distance_m"], route_row["include_auto_merge"]) == (None, None)

    later = await map_client.current_database_time()
    result = await map_client.rescore_stale_dedup_reviews(
        scored_before=later + timedelta(seconds=1)
    )
    assert result.examined == 2
    rescored = next(
        r for r in (await _queue_rows(engine)).values() if r["match_rule"] == "route_overlap"
    )
    assert rescored["eligibility"] is None
