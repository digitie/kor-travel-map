"""``test_consistency_reports`` — ADR-033 F1~F8 정합성 검사 (testcontainers).

``run_consistency_checks``를 실 PostGIS(migrated_session, alembic head)에서 돌려
F1(orphan source entity)/F2(detail 누락)/F3(CRS drift) 검출 + ``ops.
feature_consistency_reports`` 영속화를 검증한다. F3는 STORED generated column이라
정상 데이터에서 위반 0건이어야 함을 확인한다. F5는 provider sync last_success SLA,
F6는 같은 요일 영업시간 period에서 open.time > close.time인 경우만 잡는다. F7은
dedup queue baseline 대비 현재 ``core.scoring`` 점수 회귀를 WARN으로 관측한다. F8은
``feature_files`` metadata와 객체 저장소 스냅샷 불일치를 WARN으로 관측한다.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from hashlib import md5
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from sqlalchemy import text

from kortravelmap.infra.consistency import FileObjectRef, run_consistency_checks
from kortravelmap.infra.models import (
    FeatureRow,
    SourceEntityHeadRow,
    SourceEntityRow,
    SourceRecordRow,
)
from tests.integration._subtype_seed import seed_feature_subtype

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))
_FETCHED = datetime(2026, 5, 29, 12, 0, tzinfo=_KST)


def _fixture_feature_uuid(label: str) -> str:
    """fixture 표찰(``f6-violation`` 류)을 결정적 uuid로 옮긴다 (T-VN-39).

    재키(alembic 309) 뒤 ``feature.features.feature_id``는 uuid다. 이 파일이 쓰던
    표찰은 uuid 표기가 아니라 identity 열에 애초에 들어갈 수 없고, ADR-098에서
    정본 키는 **서버가 발급하는 랜덤 UUIDv7**이라 값이 뜻을 담지도 않는다. 표찰이
    지니던 "어느 fixture인가"는 각 테스트의 지역 변수 이름이 이미 들고 있으므로
    여기서 필요한 것은 표찰마다 유일하고 재현 가능한 uuid 하나뿐이다.

    ``uuid5``로 접는 이유는 실패 메시지의 uuid를 표찰로 되짚기 위해서다 — 같은
    표찰이면 항상 같은 값이고, ``test_public_features_view``/
    ``test_alias_map_collation_glibc``가 이미 같은 방식을 쓴다. version/variant
    니블만 v7로 다시 찍어 재키 뒤 실제로 흐르는 값과 **모양까지** 같게 둔다.
    """
    raw = bytearray(uuid5(NAMESPACE_URL, label).bytes)
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


def _ordered_feature_pair(label_a: str, label_b: str) -> tuple[str, str]:
    """``ck_dedup_pair_order``(``feature_id_a < feature_id_b``)를 만족하는 쌍.

    종전 표찰은 사전순이 곧 의도한 순서였지만(``f7-a`` < ``f7-b``) uuid로 접히면
    그 순서가 더는 보장되지 않는다. 큐가 요구하는 정규화를 여기서 한 번만 하고,
    sample id를 되짚는 검사도 같은 함수로 순서를 얻어 seed와 어긋나지 않게 한다.
    """
    left = _fixture_feature_uuid(label_a)
    right = _fixture_feature_uuid(label_b)
    return (left, right) if left < right else (right, left)


def _clean_place(feature_id: str) -> FeatureRow:
    """좌표 있는 정상 place **core** 행 (subtype은 ``_add_clean_place``가 채운다)."""
    from geoalchemy2 import WKTElement

    return FeatureRow(
        feature_id=feature_id,
        kind="place",
        name="정상 장소",
        category="EAT.RESTAURANT",
        coord=WKTElement("POINT(126.9784 37.5665)", srid=4326),
    )


async def _add_clean_place(session: AsyncSession, feature_id: str) -> FeatureRow:
    """어떤 케이스에도 걸리지 않는 정상 place — core + subtype 둘 다 (T-VN-35).

    subtype 행이 없으면 F2("subtype 결측")가 잡는다. 대조군은 그 축에서도
    깨끗해야 한다.
    """
    row = _clean_place(feature_id)
    session.add(row)
    await session.flush()
    await seed_feature_subtype(session, feature_id=feature_id, kind="place")
    return row


async def _dataset_id(
    session: AsyncSession, *, provider: str, dataset_key: str
) -> int:
    """catalog에 pair를 확보하고 canonical ``provider_dataset_id``를 돌려준다.

    T-VN-33 이후 source entity/record는 자연키 사본을 갖지 않는다 — provider와
    dataset_key는 ``provider_sync.provider_datasets``에만 산다.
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


def _payload_hash(seed: str) -> str:
    """``ck_source_records_payload_hash_canonical`` = ``^[0-9a-f]{1,64}$``."""
    return md5(seed.encode("utf-8"), usedforsecurity=False).hexdigest()


async def _seed_orphan_source_entity(
    session: AsyncSession,
    *,
    entity_key: str,
    provider: str,
    dataset_key: str,
    entity_type: str,
    entity_id: str,
) -> None:
    """source_link가 없는 entity — F1이 잡아야 하는 위반."""
    session.add(
        SourceEntityRow(
            source_entity_key=entity_key,
            provider_dataset_id=await _dataset_id(
                session, provider=provider, dataset_key=dataset_key
            ),
            source_entity_type=entity_type,
            source_entity_id=entity_id,
            first_seen_at=_FETCHED,
            last_seen_at=_FETCHED,
        )
    )
    await session.flush()


async def _seed_source_entity_record(
    session: AsyncSession,
    *,
    entity_key: str,
    record_key: str,
    provider: str,
    dataset_key: str,
    entity_type: str,
    entity_id: str,
    raw_payload_seed: str,
) -> None:
    session.add(
        SourceEntityRow(
            source_entity_key=entity_key,
            provider_dataset_id=await _dataset_id(
                session, provider=provider, dataset_key=dataset_key
            ),
            source_entity_type=entity_type,
            source_entity_id=entity_id,
            first_seen_at=_FETCHED,
            last_seen_at=_FETCHED,
        )
    )
    await session.flush()
    session.add(
        SourceRecordRow(
            source_record_key=record_key,
            source_entity_key=entity_key,
            raw_data={},
            raw_payload_hash=_payload_hash(raw_payload_seed),
            fetched_at=_FETCHED,
        )
    )
    await session.flush()
    # 현재 record 포인터는 head가 소유한다(lineage_key는 트리거가 채운다).
    session.add(
        SourceEntityHeadRow(
            source_entity_key=entity_key,
            current_source_record_key=record_key,
            observed_at=_FETCHED,
        )
    )
    await session.flush()


async def test_f1_detected_and_report_persisted(
    migrated_session: AsyncSession,
) -> None:
    # 정상 feature (대조군)
    await _add_clean_place(migrated_session, _fixture_feature_uuid("clean-1"))

    # F2 후보 — subtype 행이 없는 place feature (T-VN-35 이후의 "detail 결측").
    migrated_session.add(
        FeatureRow(
            feature_id=_fixture_feature_uuid("f2-violation"),
            kind="place",
            name="detail 없는 장소",
            category="EAT.RESTAURANT",
        )
    )

    # F1 위반 — source_links 없는 orphan source entity
    await _seed_orphan_source_entity(
        migrated_session,
        entity_key="orphan-se-1",
        provider="datagokr",
        dataset_key="cultural_festivals",
        entity_type="festival",
        entity_id="ORPHAN-1",
    )

    report = await run_consistency_checks(
        migrated_session, batch_id="11111111-1111-1111-1111-111111111111"
    )

    by_code = {c.code: c for c in report.cases}
    assert by_code["F1"].count >= 1
    assert "orphan-se-1" in by_code["F1"].sample_ids
    # F3는 generated column이라 정상 데이터에서 위반 없음.
    assert by_code["F3"].count == 0
    assert report.severity_max == "ERROR"

    # 리포트가 ops 테이블에 영속화됐는지 (같은 transaction 내).
    persisted = (
        await migrated_session.execute(
            text(
                "SELECT severity_max, summary FROM ops.feature_consistency_reports "
                "WHERE batch_id = :bid"
            ),
            {"bid": "11111111-1111-1111-1111-111111111111"},
        )
    ).one()
    assert persisted.severity_max == "ERROR"
    assert persisted.summary["by_code"]["F1"] >= 1


async def test_f2_detects_feature_without_subtype_row(
    migrated_session: AsyncSession,
) -> None:
    """detail-bearing kind인데 subtype 행이 없는 feature를 F2가 잡아야 한다."""
    violation_feature_id = _fixture_feature_uuid("f2-violation-only")
    migrated_session.add(
        FeatureRow(
            feature_id=violation_feature_id,
            kind="place",
            name="subtype 없는 장소",
            category="EAT.RESTAURANT",
        )
    )
    await migrated_session.flush()

    report = await run_consistency_checks(migrated_session, persist=False)

    by_code = {c.code: c for c in report.cases}
    assert by_code["F2"].count >= 1
    assert violation_feature_id in by_code["F2"].sample_ids


async def test_clean_data_reports_ok(migrated_session: AsyncSession) -> None:
    # 정상 feature + 그에 연결된 source_record (orphan 아님)
    clean_feature_id = _fixture_feature_uuid("clean-2")
    await _add_clean_place(migrated_session, clean_feature_id)
    await _seed_source_entity_record(
        migrated_session,
        entity_key="linked-se-1",
        record_key="linked-sr-1",
        provider="datagokr",
        dataset_key="cultural_festivals",
        entity_type="festival",
        entity_id="LINKED-1",
        raw_payload_seed="cafef00d",
    )
    await migrated_session.flush()
    await migrated_session.execute(
        text(
            "INSERT INTO provider_sync.source_links "
            "(feature_id, source_entity_key, source_role, match_method, "
            " confidence) "
            "VALUES (CAST(:feature_id AS uuid),'linked-se-1','primary','exact',100)"
        ),
        {"feature_id": clean_feature_id},
    )
    await migrated_session.flush()

    report = await run_consistency_checks(migrated_session, persist=False)

    assert report.severity_max == "OK"
    assert report.summary["total_violations"] == 0
    assert all(c.ok for c in report.cases)

    # persist=False면 행 없음.
    cnt = (
        await migrated_session.execute(text("SELECT count(*) FROM ops.feature_consistency_reports"))
    ).scalar_one()
    assert cnt == 0


# ── F4: dedup 백로그 baseline WARN (ADR-033 §2.3, Sprint 4b) ──────────────


async def _seed_pending_dedup(session: AsyncSession, n: int) -> None:
    """dedup 대상 feature(primary source 보유) + pending dedup_review_queue n쌍 적재.

    F4는 두 Feature가 모두 dedup 대상인 쌍만 센다(2026-11-30, refresh 쓰기 직전 재확인과 같은
    술어) — primary source가 없는 Feature는 refresh가 후보로 읽지 않으므로 seed가 갖춰 둔다.
    """
    await _seed_feature_with_primary_source(
        session, feature_id=_fixture_feature_uuid("f4-a"), provider="f4-provider"
    )
    for i in range(n):
        await _seed_feature_with_primary_source(
            session, feature_id=_fixture_feature_uuid(f"f4-x{i}"), provider="f4-provider"
        )
    await session.flush()
    for i in range(n):
        pair_a, pair_b = _ordered_feature_pair("f4-a", f"f4-x{i}")
        await session.execute(
            text(
                "INSERT INTO ops.dedup_review_queue "
                "(feature_id_a, feature_id_b, total_score, name_score, "
                " spatial_score, category_score, status) "
                "VALUES (CAST(:fa AS uuid), CAST(:fb AS uuid), "
                " 70, 70, 70, 70, 'pending')"
            ),
            {"fa": pair_a, "fb": pair_b},
        )
    await session.flush()


async def test_f4_ok_below_threshold(migrated_session: AsyncSession) -> None:
    await _seed_pending_dedup(migrated_session, 3)
    report = await run_consistency_checks(
        migrated_session, persist=False, dedup_pending_threshold=10
    )
    by_code = {c.code: c for c in report.cases}
    assert "F4" in by_code
    assert by_code["F4"].count == 0  # 3 ≤ 10 → OK
    assert by_code["F4"].metadata["pending_count"] == 3
    assert by_code["F4"].ok is True
    assert report.severity_max == "OK"


async def test_f4_warn_over_threshold(migrated_session: AsyncSession) -> None:
    await _seed_pending_dedup(migrated_session, 5)
    report = await run_consistency_checks(
        migrated_session, persist=False, dedup_pending_threshold=2
    )
    by_code = {c.code: c for c in report.cases}
    f4 = by_code["F4"]
    assert f4.severity == "WARN"
    assert f4.count == 1  # 5 > 2 → 임계 초과 이벤트 1건
    assert f4.metadata == {
        "pending_count": 5,
        "pending_all_count": 5,
        "below_threshold_count": 0,
        "threshold": 2,
        "over_threshold": True,
    }
    assert len(f4.sample_ids) == 5  # pending review_id 샘플
    # 다른 위반(F1~F3) 없으면 severity_max는 WARN.
    assert report.severity_max == "WARN"
    assert report.summary["by_severity"]["WARN"] == 1
    assert report.summary["case_metadata"]["F4"]["pending_count"] == 5


async def test_f4_warn_does_not_block_errors(migrated_session: AsyncSession) -> None:
    # F4 WARN + F1 ERROR 공존 → severity_max는 ERROR(F4가 ERROR를 가리지 않음).
    await _seed_pending_dedup(migrated_session, 3)
    await _seed_orphan_source_entity(
        migrated_session,
        entity_key="f4-orphan",
        provider="datagokr",
        dataset_key="d",
        entity_type="t",
        entity_id="o1",
    )
    report = await run_consistency_checks(
        migrated_session, persist=False, dedup_pending_threshold=1
    )
    by_code = {c.code: c for c in report.cases}
    assert by_code["F4"].severity == "WARN"
    assert by_code["F4"].count == 1
    assert by_code["F4"].metadata["pending_count"] == 3
    assert by_code["F1"].count >= 1
    assert report.severity_max == "ERROR"


async def test_f4_counts_only_pairs_of_dedup_eligible_features(
    migrated_session: AsyncSession,
) -> None:
    """은퇴한 Feature가 든 pending 쌍은 백로그가 아니다 — 전체 수와 문턱 미달 수는 metadata에 둔다.

    2026-11-30 prod: pending 9,115행 중 1,537행이 비활성 Feature를 가리켰다. refresh는 그 쌍을
    다시 보지 않으므로(쓰기 직전 재확인 술어) 보고도 같은 술어로 센다.
    """
    await _seed_pending_dedup(migrated_session, 3)
    retired = _fixture_feature_uuid("f4-x0")
    await migrated_session.execute(
        text(
            "UPDATE feature.features SET lifecycle_state = 'retired', "
            "publication_state = 'suppressed' WHERE feature_id = CAST(:fid AS uuid)"
        ),
        {"fid": retired},
    )
    # 남은 두 쌍 중 하나는 지난 재채점이 문턱 미달로 표시했다.
    below_a, below_b = _ordered_feature_pair("f4-a", "f4-x1")
    await migrated_session.execute(
        text(
            "UPDATE ops.dedup_review_queue SET eligibility = 'below_threshold', "
            "scored_at = now() WHERE feature_id_a = CAST(:fa AS uuid) "
            "AND feature_id_b = CAST(:fb AS uuid)"
        ),
        {"fa": below_a, "fb": below_b},
    )
    await migrated_session.flush()

    report = await run_consistency_checks(
        migrated_session, persist=False, dedup_pending_threshold=1
    )

    f4 = {c.code: c for c in report.cases}["F4"]
    assert f4.metadata == {
        "pending_count": 2,
        "pending_all_count": 3,
        "below_threshold_count": 1,
        "threshold": 1,
        "over_threshold": True,
    }
    retired_review = (
        await migrated_session.execute(
            text(
                "SELECT review_id::text FROM ops.dedup_review_queue "
                "WHERE CAST(:fid AS uuid) IN (feature_id_a, feature_id_b)"
            ),
            {"fid": retired},
        )
    ).scalar_one()
    assert len(f4.sample_ids) == 2
    assert retired_review not in f4.sample_ids


# ── F1: 연결로 보는 계보 (2026-11-30 정의 개정) ──────────────────────────────


async def _set_dataset_active(
    session: AsyncSession, *, provider: str, dataset_key: str, active: bool
) -> None:
    await session.execute(
        text(
            "UPDATE provider_sync.provider_datasets SET is_active = :active "
            "WHERE provider = :provider AND dataset_key = :dataset_key"
        ),
        {"active": active, "provider": provider, "dataset_key": dataset_key},
    )
    await session.flush()


async def test_f1_skips_inactive_dataset_price_and_enrichment_lineage(
    migrated_session: AsyncSession,
) -> None:
    """설계상 source link가 아닌 계보 셋은 고아가 아니다 — 진짜 고아만 ERROR로 남는다.

    prod 2026-11-30 F1 343건 = 비활성 축제 보강 dataset 340건(보강 검토 후보, alembic 449가
    이력으로 둠) + 가격 응답 3건(가격 값 행이 계보). 전부 오탐이라 batch 게이트가 늘 막혀 있었다.
    """
    # 1) 비활성 dataset의 entity — 쓰는 동안은 활성이어야 한다(dataset 활성 쓰기 trigger).
    await _seed_orphan_source_entity(
        migrated_session,
        entity_key="f1-inactive-dataset",
        provider="f1-retired-provider",
        dataset_key="f1_retired_dataset",
        entity_type="festival_enrichment",
        entity_id="INACTIVE-1",
    )
    await _set_dataset_active(
        migrated_session,
        provider="f1-retired-provider",
        dataset_key="f1_retired_dataset",
        active=False,
    )

    # 2) 가격 값 계보 — 값 행의 source_entity_key가 가리킨다(source link는 없다).
    price_feature = _fixture_feature_uuid("f1-price-target")
    await _add_clean_place(migrated_session, price_feature)
    await _seed_source_entity_record(
        migrated_session,
        entity_key="f1-price-response",
        record_key="f1-price-record",
        provider="f1-price-provider",
        dataset_key="f1_fuel_prices",
        entity_type="price_response",
        entity_id="PRICE-1",
        raw_payload_seed="f1price",
    )
    await migrated_session.execute(
        text(
            """
            INSERT INTO feature.feature_price_values (
                price_value_key, feature_id, provider_dataset_id, price_domain,
                product_key, observed_at, known_at, value_number,
                source_entity_key, source_record_key
            )
            SELECT 'f1-price-value-1', CAST(:feature_id AS uuid), se.provider_dataset_id,
                   'fuel', 'gasoline', :fetched, :fetched, 1700,
                   se.source_entity_key, 'f1-price-record'
            FROM provider_sync.source_entities AS se
            WHERE se.source_entity_key = 'f1-price-response'
            """
        ),
        {"feature_id": price_feature, "fetched": _FETCHED},
    )

    # 3) 보강 검토 큐가 쥔 entity — 보강 link는 accept 때만 생긴다(상태 무관하게 연결로 본다).
    enrichment_target = _fixture_feature_uuid("f1-enrichment-target")
    await _add_clean_place(migrated_session, enrichment_target)
    await _seed_source_entity_record(
        migrated_session,
        entity_key="f1-enrichment-candidate",
        record_key="f1-enrichment-record",
        provider="f1-enrichment-provider",
        dataset_key="f1_festival_enrichment",
        entity_type="festival_enrichment",
        entity_id="ENRICH-1",
        raw_payload_seed="f1enrich",
    )
    await migrated_session.execute(
        text(
            """
            INSERT INTO ops.enrichment_review_queue (
                target_feature_id, source_name, target_name, name_score, status,
                source_entity_key, source_record_key
            ) VALUES (
                CAST(:target AS uuid), '보강 축제', '정상 장소', 72, 'ignored',
                'f1-enrichment-candidate', 'f1-enrichment-record'
            )
            """
        ),
        {"target": enrichment_target},
    )

    # 4) 진짜 고아 — 활성 dataset인데 어디에도 닿지 않는다.
    await _seed_orphan_source_entity(
        migrated_session,
        entity_key="f1-real-orphan",
        provider="f1-live-provider",
        dataset_key="f1_live_dataset",
        entity_type="place",
        entity_id="ORPHAN-REAL",
    )
    await migrated_session.flush()

    report = await run_consistency_checks(migrated_session, persist=False)

    f1 = {c.code: c for c in report.cases}["F1"]
    assert f1.sample_ids == ["f1-real-orphan"]
    assert f1.count == 1
    assert report.severity_max == "ERROR"

    # 진짜 고아가 없어지면 F1은 OK다 — 세 계보만 남은 상태가 batch 게이트를 막지 않는다.
    await migrated_session.execute(
        text(
            "DELETE FROM provider_sync.source_entities "
            "WHERE source_entity_key = 'f1-real-orphan'"
        )
    )
    await migrated_session.flush()
    report = await run_consistency_checks(migrated_session, persist=False)
    assert {c.code: c for c in report.cases}["F1"].count == 0


async def _f1_ids(session: AsyncSession) -> set[str]:
    report = await run_consistency_checks(session, persist=False, sample_limit=50)
    return set({c.code: c for c in report.cases}["F1"].sample_ids)


async def test_f1_exemptions_are_exact(migrated_session: AsyncSession) -> None:
    """면제는 계보를 정확히 짚는다 — 그 계보처럼 보이는 진짜 누수는 여전히 ERROR다(리뷰 D4~D6).

    - 보강 검토 큐: accepted인데 link가 없으면 누수(accept transaction이 link를 만든다).
    - 가격 값: ``price_response``가 아닌 entity를 값 행이 가리켜도 link가 있어야 한다.
    - 비활성 dataset: 다시 활성화하면 그 entity가 F1에 다시 보인다.
    """
    target = _fixture_feature_uuid("f1x-target")
    await _add_clean_place(migrated_session, target)
    for key, status in (("f1x-enrich-pending", "pending"), ("f1x-enrich-accepted", "accepted")):
        await _seed_source_entity_record(
            migrated_session,
            entity_key=key,
            record_key=f"{key}-record",
            provider="f1x-enrichment",
            dataset_key="f1x_enrichment",
            entity_type="festival_enrichment",
            entity_id=key,
            raw_payload_seed=key,
        )
        await migrated_session.execute(
            text(
                "INSERT INTO ops.enrichment_review_queue (target_feature_id, source_name, "
                " target_name, name_score, status, source_entity_key, source_record_key) "
                "VALUES (CAST(:target AS uuid), '축제', '장소', 70, :status, :key, :record)"
            ),
            {"target": target, "status": status, "key": key, "record": f"{key}-record"},
        )
    # 가격 값 행이 가리키지만 price_response가 아닌 entity(장소 원천) — link 누수다.
    await _seed_source_entity_record(
        migrated_session,
        entity_key="f1x-price-place",
        record_key="f1x-price-place-record",
        provider="f1x-price",
        dataset_key="f1x_fuel",
        entity_type="fuel_station",
        entity_id="STATION-1",
        raw_payload_seed="f1xplace",
    )
    await migrated_session.execute(
        text(
            """
            INSERT INTO feature.feature_price_values (
                price_value_key, feature_id, provider_dataset_id, price_domain, product_key,
                observed_at, known_at, value_number, source_entity_key, source_record_key
            )
            SELECT 'f1x-price-value', CAST(:feature_id AS uuid), se.provider_dataset_id,
                   'fuel', 'gasoline', :fetched, :fetched, 1700, se.source_entity_key,
                   'f1x-price-place-record'
            FROM provider_sync.source_entities AS se
            WHERE se.source_entity_key = 'f1x-price-place'
            """
        ),
        {"feature_id": target, "fetched": _FETCHED},
    )
    await _seed_orphan_source_entity(
        migrated_session,
        entity_key="f1x-reactivated",
        provider="f1x-paused",
        dataset_key="f1x_paused",
        entity_type="place",
        entity_id="PAUSED-1",
    )
    await _set_dataset_active(
        migrated_session, provider="f1x-paused", dataset_key="f1x_paused", active=False
    )
    await migrated_session.flush()

    ids = await _f1_ids(migrated_session)
    assert "f1x-enrich-pending" not in ids
    assert "f1x-enrich-accepted" in ids
    assert "f1x-price-place" in ids
    assert "f1x-reactivated" not in ids

    await _set_dataset_active(
        migrated_session, provider="f1x-paused", dataset_key="f1x_paused", active=True
    )
    assert "f1x-reactivated" in await _f1_ids(migrated_session)


async def test_f1_exempts_theme_attach_lineage_only_where_apply_promised_no_link(
    migrated_session: AsyncSession,
) -> None:
    """MCST 테마 붙임(ADR-121) apply의 link 없는 entity — 판정이 link를 약속하지 않은 것만 면제.

    ``mcst_theme_attach_mode=apply``를 켜면 ambiguous·unresolved와 snapshot 부재 entity가 link 없이
    남는다. 그것이 F1을 다시 켜면 batch 게이트가 또 막힌다(리뷰 D4).
    """
    dataset_id = await _dataset_id(
        migrated_session, provider="python-mcst-api", dataset_key="f1x_mcst_theme"
    )
    for entity_id in ("AMB-1", "UNRES-1", "ABSENT-1", "CREATED-1", "LATER-1"):
        await _seed_orphan_source_entity(
            migrated_session,
            entity_key=f"f1x-theme-{entity_id}",
            provider="python-mcst-api",
            dataset_key="f1x_mcst_theme",
            entity_type="place",
            entity_id=entity_id,
        )
    created_target = _fixture_feature_uuid("f1x-theme-created-target")
    await _add_clean_place(migrated_session, created_target)
    decided_at = _FETCHED + timedelta(hours=1)
    for natural_key, state, target in (
        ("AMB-1", "ambiguous", None),
        ("UNRES-1", "unresolved", None),
        ("CREATED-1", "created", created_target),
    ):
        await migrated_session.execute(
            text(
                "INSERT INTO provider_sync.theme_attach_decisions (provider_dataset_id, "
                " natural_key, state, target_feature_id, rule_version, decided_at) "
                "VALUES (:dataset_id, :natural_key, :state, CAST(:target AS uuid), 'test', "
                " :decided_at)"
            ),
            {
                "dataset_id": dataset_id,
                "natural_key": natural_key,
                "state": state,
                "target": target,
                "decided_at": decided_at,
            },
        )
    # 경계는 판정 행이 아니라 dataset의 apply 워터마크다(T-F1-APPLY-WATERMARK, alembic 473).
    await migrated_session.execute(
        text(
            "INSERT INTO provider_sync.theme_attach_watermarks (provider_dataset_id, "
            " last_applied_at) VALUES (:dataset_id, :decided_at)"
        ),
        {"dataset_id": dataset_id, "decided_at": decided_at},
    )
    # 마지막 apply 워터마크보다 뒤에 관측된 entity(apply를 끈 뒤 현행 적재가 본 행) — 면제 안 함.
    await migrated_session.execute(
        text(
            "UPDATE provider_sync.source_entities SET last_seen_at = :later "
            "WHERE source_entity_key = 'f1x-theme-LATER-1'"
        ),
        {"later": decided_at + timedelta(hours=1)},
    )
    await migrated_session.flush()

    ids = await _f1_ids(migrated_session)
    assert {"f1x-theme-AMB-1", "f1x-theme-UNRES-1", "f1x-theme-ABSENT-1"}.isdisjoint(ids)
    # 판정이 link를 약속했는데(created) link가 없다 — 누수.
    assert "f1x-theme-CREATED-1" in ids
    assert "f1x-theme-LATER-1" in ids

    # 판정을 전부 지워도 워터마크가 남는다 — 판정 없는 entity는 "마지막 snapshot 부재"로 면제되고,
    # 워터마크 뒤 관측은 여전히 보인다.
    await migrated_session.execute(
        text("DELETE FROM provider_sync.theme_attach_decisions WHERE provider_dataset_id = :id"),
        {"id": dataset_id},
    )
    await migrated_session.flush()
    ids = await _f1_ids(migrated_session)
    assert {
        "f1x-theme-AMB-1",
        "f1x-theme-UNRES-1",
        "f1x-theme-ABSENT-1",
        "f1x-theme-CREATED-1",
    }.isdisjoint(ids)
    assert "f1x-theme-LATER-1" in ids


@pytest.mark.parametrize(
    ("label", "update_sql"),
    [
        ("suppressed", "UPDATE feature.features SET publication_state = 'suppressed' {where}"),
        ("quarantined", "UPDATE feature.features SET quality_state = 'quarantined' {where}"),
        ("no-coord", "UPDATE feature.features SET coord = NULL {where}"),
        (
            "no-primary",
            "DELETE FROM provider_sync.source_links "
            "WHERE feature_id = CAST(:fid AS uuid) AND source_role = 'primary'",
        ),
    ],
)
async def test_f4_f7_predicate_excludes_each_eligibility_axis(
    migrated_session: AsyncSession, label: str, update_sql: str
) -> None:
    """dedup 대상 자격의 축(공개·유효·좌표·primary source)마다 F4·F7이 그 쌍을 뺀다(리뷰 D11)."""
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid(f"axis-{label}-a"),
        provider="provider-a",
        name="가나다",
        category="CAT.A",
    )
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid(f"axis-{label}-b"),
        provider="provider-b",
        name="XYZ",
        category="CAT.B",
    )
    pair_a, pair_b = _ordered_feature_pair(f"axis-{label}-a", f"axis-{label}-b")
    await _seed_dedup_review(
        migrated_session, feature_id_a=pair_a, feature_id_b=pair_b, total_score=95.0
    )
    report = await run_consistency_checks(migrated_session, persist=False)
    before = {c.code: c for c in report.cases}
    assert before["F7"].count == 1
    assert before["F4"].metadata["pending_count"] == 1

    await migrated_session.execute(
        text(update_sql.format(where="WHERE feature_id = CAST(:fid AS uuid)")),
        {"fid": _fixture_feature_uuid(f"axis-{label}-b")},
    )
    await migrated_session.flush()

    report = await run_consistency_checks(migrated_session, persist=False)
    after = {c.code: c for c in report.cases}
    assert after["F7"].count == 0
    assert after["F4"].metadata["pending_count"] == 0
    assert after["F4"].metadata["pending_all_count"] == 1


async def test_f4_counts_route_overlap_pairs_without_representative_point(
    migrated_session: AsyncSession,
) -> None:
    """선형 겹침 규칙 행은 대표점 없이도 dedup 대상이다(리뷰 D10)."""
    for label in ("route-a", "route-b"):
        await _seed_feature_with_primary_source(
            migrated_session,
            feature_id=_fixture_feature_uuid(label),
            provider=f"provider-{label}",
            name="천왕봉 등산로",
            category="CAT.R",
        )
    await migrated_session.execute(
        text("UPDATE feature.features SET coord = NULL WHERE feature_id = CAST(:fid AS uuid)"),
        {"fid": _fixture_feature_uuid("route-a")},
    )
    pair_a, pair_b = _ordered_feature_pair("route-a", "route-b")
    review_id = await _seed_dedup_review(
        migrated_session, feature_id_a=pair_a, feature_id_b=pair_b, total_score=70.0
    )
    f4 = {c.code: c for c in (await run_consistency_checks(migrated_session, persist=False)).cases}
    assert f4["F4"].metadata["pending_count"] == 0  # 점 규칙(기록 없음)이면 좌표가 필요하다

    await migrated_session.execute(
        text(
            "UPDATE ops.dedup_review_queue SET match_rule = 'route_overlap' "
            "WHERE review_id = CAST(:rid AS uuid)"
        ),
        {"rid": review_id},
    )
    await migrated_session.flush()
    f4 = {c.code: c for c in (await run_consistency_checks(migrated_session, persist=False)).cases}
    assert f4["F4"].metadata["pending_count"] == 1


# ── F5: provider last_success SLA WARN (ADR-033 Phase 2) ─────────────────


async def _catalog_operation_scope(
    session: AsyncSession, offset: int
) -> tuple[int, str, str]:
    """catalog에서 활성 (dataset, sync_scope, operation) triple 하나를 고른다.

    T-VN-33 이후 ``provider_sync_state`` PK는
    ``(provider_dataset_id, sync_scope, operation_key)``이고 세 열 전부
    ``provider_dataset_operation_scopes``를 FK로 참조한다 — 임의의 자연키
    문자열로 행을 만들 수 없다. 0089가 seed한 실제 triple을 쓴다.
    """
    row = (
        await session.execute(
            text(
                """
                SELECT scope.provider_dataset_id, scope.sync_scope,
                       scope.operation_key
                FROM provider_sync.provider_dataset_operation_scopes AS scope
                JOIN provider_sync.provider_datasets AS dataset
                  ON dataset.provider_dataset_id = scope.provider_dataset_id
                WHERE dataset.is_active
                ORDER BY scope.provider_dataset_id, scope.sync_scope,
                         scope.operation_key
                OFFSET :offset LIMIT 1
                """
            ),
            {"offset": offset},
        )
    ).one()
    return int(row.provider_dataset_id), str(row.sync_scope), str(row.operation_key)


async def _seed_provider_sync_state(
    session: AsyncSession,
    *,
    provider_dataset_id: int,
    sync_scope: str,
    operation_key: str,
    last_success_at: datetime | None,
    status: str = "active",
) -> str:
    """sync cursor 1건을 적재하고 F5 sample id(``<dataset_id>:<scope>``)를 돌려준다."""
    await session.execute(
        text(
            "INSERT INTO provider_sync.provider_sync_state "
            "(provider_dataset_id, sync_scope, operation_key, status, "
            " last_success_at) "
            "VALUES (:provider_dataset_id, :sync_scope, :operation_key, "
            " :status, :last_success_at)"
        ),
        {
            "provider_dataset_id": provider_dataset_id,
            "sync_scope": sync_scope,
            "operation_key": operation_key,
            "status": status,
            "last_success_at": last_success_at,
        },
    )
    await session.flush()
    return f"{provider_dataset_id}:{sync_scope}:{operation_key}"


async def test_f5_warns_when_provider_last_success_sla_exceeded(
    migrated_session: AsyncSession,
) -> None:
    never_dataset, never_scope, never_operation = await _catalog_operation_scope(
        migrated_session, 0
    )
    stale_dataset, stale_scope, stale_operation = await _catalog_operation_scope(
        migrated_session, 1
    )
    fresh_dataset, fresh_scope, fresh_operation = await _catalog_operation_scope(
        migrated_session, 2
    )
    never_id = await _seed_provider_sync_state(
        migrated_session,
        provider_dataset_id=never_dataset,
        sync_scope=never_scope,
        operation_key=never_operation,
        last_success_at=None,
    )
    stale_id = await _seed_provider_sync_state(
        migrated_session,
        provider_dataset_id=stale_dataset,
        sync_scope=stale_scope,
        operation_key=stale_operation,
        last_success_at=datetime.now(UTC) - timedelta(days=2),
    )
    await _seed_provider_sync_state(
        migrated_session,
        provider_dataset_id=fresh_dataset,
        sync_scope=fresh_scope,
        operation_key=fresh_operation,
        last_success_at=datetime.now(UTC),
    )

    report = await run_consistency_checks(migrated_session, persist=False)

    by_code = {c.code: c for c in report.cases}
    f5 = by_code["F5"]
    assert f5.severity == "WARN"
    assert f5.count == 2
    # sample id는 자연키가 아니라 canonical dataset id + scope다 (T-VN-33).
    assert f5.sample_ids == [never_id, stale_id]
    assert report.severity_max == "WARN"


async def test_f5_uses_policy_interval_and_skips_disabled_policy(
    migrated_session: AsyncSession,
) -> None:
    stale_dataset, stale_scope, stale_operation = await _catalog_operation_scope(
        migrated_session, 0
    )
    disabled_dataset, disabled_scope, disabled_operation = (
        await _catalog_operation_scope(migrated_session, 1)
    )
    # refresh policy PK는 provider_dataset_id 하나다 (T-VN-33).
    await migrated_session.execute(
        text(
            "INSERT INTO ops.provider_refresh_policies "
            "(provider_dataset_id, source_kind, system_interval_seconds, enabled) "
            "VALUES "
            "(:stale_dataset, 'openapi', 3600, true), "
            "(:disabled_dataset, 'openapi', 3600, false)"
        ),
        {"stale_dataset": stale_dataset, "disabled_dataset": disabled_dataset},
    )
    stale_id = await _seed_provider_sync_state(
        migrated_session,
        provider_dataset_id=stale_dataset,
        sync_scope=stale_scope,
        operation_key=stale_operation,
        last_success_at=datetime.now(UTC) - timedelta(hours=2),
    )
    await _seed_provider_sync_state(
        migrated_session,
        provider_dataset_id=disabled_dataset,
        sync_scope=disabled_scope,
        operation_key=disabled_operation,
        last_success_at=datetime.now(UTC) - timedelta(hours=2),
    )

    report = await run_consistency_checks(migrated_session, persist=False)

    by_code = {c.code: c for c in report.cases}
    f5 = by_code["F5"]
    assert f5.count == 1
    assert f5.sample_ids == [stale_id]
    assert report.severity_max == "WARN"


# ── F7: cross-provider dedup score regression WARN (ADR-033 Phase 2) ──────


async def _seed_feature_with_primary_source(
    session: AsyncSession,
    *,
    feature_id: str,
    provider: str,
    dataset_key: str = "f7_dataset",
    name: str | None = None,
    category: str = "EAT.RESTAURANT",
    coord_wkt: str = "POINT(126.9784 37.5665)",
) -> None:
    from geoalchemy2 import WKTElement

    session.add(
        FeatureRow(
            feature_id=feature_id,
            kind="place",
            name=name or f"정상 장소 {feature_id}",
            category=category,
            coord=WKTElement(coord_wkt, srid=4326),
        )
    )
    await session.flush()
    # T-VN-35: place는 subtype 행이 정본이다 — 없으면 F2가 이 대조군을 잡는다.
    await seed_feature_subtype(session, feature_id=feature_id, kind="place")
    source_record_key = f"sr-{feature_id}"
    source_entity_key = f"se-{feature_id}"
    await _seed_source_entity_record(
        session,
        entity_key=source_entity_key,
        record_key=source_record_key,
        provider=provider,
        dataset_key=dataset_key,
        entity_type="place",
        entity_id=feature_id,
        raw_payload_seed=f"hash-{feature_id}",
    )
    await session.flush()
    await session.execute(
        text(
            "INSERT INTO provider_sync.source_links "
            "(feature_id, source_entity_key, source_role, match_method, "
            " confidence) "
            "VALUES (CAST(:feature_id AS uuid), :source_entity_key, "
            " 'primary', 'exact', 100)"
        ),
        {"feature_id": feature_id, "source_entity_key": source_entity_key},
    )
    await session.flush()


async def _seed_dedup_review(
    session: AsyncSession,
    *,
    feature_id_a: str,
    feature_id_b: str,
    total_score: float,
    status: str = "pending",
) -> str:
    """dedup 후보 1건을 적재하고 ``review_id``를 돌려준다.

    두 인자는 ``ck_dedup_pair_order``를 이미 만족하는(작은 쪽이 앞) uuid 쌍이어야
    한다 — 호출자는 :func:`_ordered_feature_pair`로 얻는다.
    """
    row = (
        await session.execute(
            text(
                "INSERT INTO ops.dedup_review_queue "
                "(feature_id_a, feature_id_b, total_score, name_score, "
                " spatial_score, category_score, status) "
                "VALUES (CAST(:feature_id_a AS uuid), "
                " CAST(:feature_id_b AS uuid), :score, :score, "
                " :score, :score, :status) "
                "RETURNING review_id::text"
            ),
            {
                "feature_id_a": feature_id_a,
                "feature_id_b": feature_id_b,
                "score": total_score,
                "status": status,
            },
        )
    ).scalar_one()
    await session.flush()
    return str(row)


async def test_f7_warns_when_current_cross_provider_score_regresses_from_baseline(
    migrated_session: AsyncSession,
) -> None:
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid("f7-a"),
        provider="provider-a",
        name="가나다",
        category="CAT.A",
    )
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid("f7-b"),
        provider="provider-b",
        name="XYZ",
        category="CAT.B",
    )
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid("f7-c"),
        provider="provider-a",
        name="가나다",
        category="CAT.A",
    )
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid("f7-d"),
        provider="provider-a",
        name="XYZ",
        category="CAT.B",
    )
    # cross-provider 쌍(회귀 표본)과 same-provider 쌍(제외 대조군). 큐가 요구하는
    # 순서 정규화는 uuid 기준이라 표찰 사전순과 다를 수 있어 여기서 얻어 둔다 —
    # F7 sample id가 저장된 순서를 그대로 이어 붙이기 때문이다.
    regressed_a, regressed_b = _ordered_feature_pair("f7-a", "f7-b")
    same_provider_a, same_provider_b = _ordered_feature_pair("f7-c", "f7-d")
    regressed_key = await _seed_dedup_review(
        migrated_session,
        feature_id_a=regressed_a,
        feature_id_b=regressed_b,
        total_score=95.0,
    )
    await _seed_dedup_review(
        migrated_session,
        feature_id_a=same_provider_a,
        feature_id_b=same_provider_b,
        total_score=95.0,
    )

    report = await run_consistency_checks(migrated_session, persist=False)

    by_code = {c.code: c for c in report.cases}
    f7 = by_code["F7"]
    assert f7.severity == "WARN"
    assert f7.count == 1
    assert len(f7.sample_ids) == 1
    assert f7.sample_ids[0].startswith(
        f"{regressed_key}:{regressed_a}:{regressed_b}:95.00->"
    )
    assert report.severity_max == "WARN"


async def test_f7_skips_pairs_with_a_non_dedup_eligible_feature(
    migrated_session: AsyncSession,
) -> None:
    """은퇴한 Feature가 든 쌍의 점수 하락은 회귀가 아니다(F4와 같은 술어).

    refresh는 그 쌍을 다시 보지 않는다 — 2026-11-30 prod F7 32건 중 1건이 그 꼴이었다.
    """
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid("f7-retired-a"),
        provider="provider-a",
        name="가나다",
        category="CAT.A",
    )
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid("f7-retired-b"),
        provider="provider-b",
        name="XYZ",
        category="CAT.B",
    )
    pair_a, pair_b = _ordered_feature_pair("f7-retired-a", "f7-retired-b")
    await _seed_dedup_review(
        migrated_session, feature_id_a=pair_a, feature_id_b=pair_b, total_score=95.0
    )
    report = await run_consistency_checks(migrated_session, persist=False)
    assert {c.code: c for c in report.cases}["F7"].count == 1

    await migrated_session.execute(
        text(
            "UPDATE feature.features SET lifecycle_state = 'retired', "
            "publication_state = 'suppressed' WHERE feature_id = CAST(:fid AS uuid)"
        ),
        {"fid": _fixture_feature_uuid("f7-retired-b")},
    )
    await migrated_session.flush()

    report = await run_consistency_checks(migrated_session, persist=False)
    assert {c.code: c for c in report.cases}["F7"].count == 0


async def test_f7_allows_current_score_within_baseline_delta(
    migrated_session: AsyncSession,
) -> None:
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid("f7-e"),
        provider="provider-a",
        name="서울특별시청",
        category="CAT.A",
    )
    await _seed_feature_with_primary_source(
        migrated_session,
        feature_id=_fixture_feature_uuid("f7-f"),
        provider="provider-b",
        name="서울특별시청",
        category="CAT.A",
    )
    stable_a, stable_b = _ordered_feature_pair("f7-e", "f7-f")
    await _seed_dedup_review(
        migrated_session,
        feature_id_a=stable_a,
        feature_id_b=stable_b,
        total_score=95.0,
    )

    report = await run_consistency_checks(migrated_session, persist=False)

    by_code = {c.code: c for c in report.cases}
    assert by_code["F7"].count == 0
    assert report.severity_max == "OK"


# ── F6: opening_hours 모순 ERROR (ADR-033 Phase 2) ───────────────────────


async def test_f6_detects_same_day_opening_hours_conflict(
    migrated_session: AsyncSession,
) -> None:
    violation_feature_id = _fixture_feature_uuid("f6-violation")
    migrated_session.add(
        FeatureRow(
            feature_id=violation_feature_id,
            kind="place",
            name="영업시간 모순 장소",
            category="EAT.RESTAURANT",
        )
    )
    await migrated_session.flush()
    # T-VN-35(ADR-086): 영업시간 정본은 ``feature_places.business_hours``다.
    await seed_feature_subtype(
        migrated_session,
        feature_id=violation_feature_id,
        kind="place",
        detail={"place_kind": "restaurant"},
    )
    # 새 DTO가 거부하는 옛 모순 자료는 DB에서 직접 재현한다.
    await migrated_session.execute(
        text("UPDATE feature.feature_places SET business_hours = CAST(:hours AS jsonb) "
             "WHERE feature_id = CAST(:id AS uuid)"),
        {"id": violation_feature_id, "hours": json.dumps({"periods": [{
            "open": {"day": 1, "time": "1800"}, "close": {"day": 1, "time": "0900"},
        }]})},
    )
    await migrated_session.flush()

    report = await run_consistency_checks(migrated_session, persist=False)

    by_code = {c.code: c for c in report.cases}
    assert by_code["F6"].severity == "ERROR"
    assert by_code["F6"].count >= 1
    assert violation_feature_id in by_code["F6"].sample_ids
    assert report.severity_max == "ERROR"


@pytest.mark.parametrize("always", [False, True])
async def test_f6_allows_normal_247_and_overnight_periods(
    migrated_session: AsyncSession, always: bool,
) -> None:
    clean_feature_id = _fixture_feature_uuid("f6-clean")
    migrated_session.add(
        FeatureRow(
            feature_id=clean_feature_id,
            kind="place",
            name="정상 영업시간 장소",
            category="EAT.RESTAURANT",
        )
    )
    await migrated_session.flush()
    await seed_feature_subtype(
        migrated_session,
        feature_id=clean_feature_id,
        kind="place",
        detail={
            "place_kind": "restaurant",
            "business_hours": {
                "periods": [{"open": {"day": 0, "time": "0000"}, "close": None}] if always else [
                    {
                        "open": {"day": 1, "time": "0900"},
                        "close": {"day": 1, "time": "1800"},
                    },
                    {
                        "open": {"day": 5, "time": "2200"},
                        "close": {"day": 6, "time": "0200"},
                    },
                ],
                "special_days": [
                    {
                        "date": "2026-06-05",
                        "periods": [
                            {
                                "open": {"day": 5, "time": "1000"},
                                "close": {"day": 5, "time": "1200"},
                            }
                        ],
                    }
                ],
            },
        },
    )
    await migrated_session.flush()

    report = await run_consistency_checks(migrated_session, persist=False)

    by_code = {c.code: c for c in report.cases}
    assert by_code["F6"].count == 0
    assert report.severity_max == "OK"


# ── F8: file object orphan WARN (ADR-033 Phase 2) ────────────────────────


async def test_f8_warns_for_feature_file_metadata_and_object_snapshot_mismatch(
    migrated_session: AsyncSession,
) -> None:
    active_feature = await _add_clean_place(
        migrated_session, _fixture_feature_uuid("f8-active")
    )
    retired_feature = await _add_clean_place(
        migrated_session, _fixture_feature_uuid("f8-retired")
    )
    # T-VN-34(ADR-090): F8이 묻는 것은 "이 첨부의 주인이 아직 살아 있는가"이고,
    # 3축에서 그 술어는 ``lifecycle_state <> 'active'``다(0095 backfill이
    # ``deleted_at IS NOT NULL`` → ``retired``로 옮긴 그 축). 그래서 soft delete
    # 시각을 찍는 대신 lifecycle 축을 내린다 — 시각은 F8의 판정에 쓰이지 않는다.
    # ``ck_features_state_tuple``이 "retired면 publication은 반드시 suppressed"를
    # 강제하므로 두 축을 함께 옮겨야 행이 저장된다.
    retired_feature.lifecycle_state = "retired"
    retired_feature.publication_state = "suppressed"
    migrated_session.add(active_feature)
    migrated_session.add(retired_feature)
    await migrated_session.flush()
    await migrated_session.execute(
        text(
            # T-VN-39 재키: 이 fixture 표는 아직 alembic head에 없어 여기서 만든다.
            # ``feature_id``는 F8 SQL이 ``feature.features``와 직접 조인하는 열이라
            # 정본과 같은 uuid여야 한다 — text로 두면 join 자체가 성립하지 않는다.
            "CREATE TABLE IF NOT EXISTS feature.feature_files ("
            "file_id TEXT PRIMARY KEY, "
            "feature_id UUID NOT NULL, "
            "file_type TEXT NOT NULL DEFAULT 'image', "
            "storage_backend TEXT NOT NULL DEFAULT 's3', "
            "bucket TEXT NOT NULL, "
            "object_key TEXT NOT NULL, "
            "role TEXT NOT NULL DEFAULT 'gallery', "
            "display_order INTEGER NOT NULL DEFAULT 0"
            ")"
        )
    )
    await migrated_session.execute(
        text(
            "INSERT INTO feature.feature_files "
            "(file_id, feature_id, file_type, storage_backend, bucket, object_key, role) "
            "VALUES "
            "('f8-missing-object', CAST(:active_feature_id AS uuid), 'image', "
            " 's3', 'kor-travel-map', 'missing-object.jpg', 'gallery'), "
            "('f8-retired-feature', CAST(:retired_feature_id AS uuid), 'image', "
            " 's3', 'kor-travel-map', 'retired-feature.jpg', 'gallery')"
        ),
        {
            "active_feature_id": active_feature.feature_id,
            "retired_feature_id": retired_feature.feature_id,
        },
    )
    await migrated_session.flush()

    report = await run_consistency_checks(
        migrated_session,
        persist=False,
        known_file_objects=[
            # 객체는 저장소에 남아 있지만 주인 feature가 retired다 →
            # ``metadata_without_active_feature`` 한 축만 걸리는 표본.
            FileObjectRef(
                storage_backend="s3",
                bucket="kor-travel-map",
                object_key="retired-feature.jpg",
            ),
            FileObjectRef(
                storage_backend="s3",
                bucket="kor-travel-map",
                object_key="object-without-metadata.jpg",
            ),
        ],
    )

    by_code = {c.code: c for c in report.cases}
    f8 = by_code["F8"]
    assert f8.severity == "WARN"
    assert f8.count == 3
    assert f8.metadata == {
        "metadata_file_issue_count": 2,
        "object_missing_metadata_count": 1,
    }
    assert any(sample.startswith("metadata_missing_object:") for sample in f8.sample_ids)
    assert any(sample.startswith("metadata_without_active_feature:") for sample in f8.sample_ids)
    assert any(sample.startswith("object_missing_metadata:") for sample in f8.sample_ids)
    assert report.severity_max == "WARN"
