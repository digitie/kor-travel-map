"""471: ADR-133 개정 — 범주 안에서 정한 원천을 대표로 먼저 고른다(해수욕장 = 해양수산부).

Revision ID: 471_category_rep_priority
Revises: 470_writer_drain_restore_origin

왜 필요한가. ADR-133의 대표 원천은 "살아 있는 primary 중 가장 먼저 붙은 것"이다. 해수욕장은
해양수산부(``python-khoa-api``/``khoa_beaches`` — 해수욕장법 지정 목록·제원)와 TourAPI(소개·
이미지·이용 안내)가 같은 장소를 따로 싣는데, 병합하면 먼저 붙은 쪽이 base를 쓴다. TourAPI가
먼저면 Feature가 ``place_kind=tourapi_attraction``이 되고 해양수산부 제원(폭·길이·비상연락처)은
보조 관측으로만 남는다 — 공개 해수욕장 view가 그 Feature를 잃는다. 그래서 해수욕장 쌍 병합을
보류했다(``docs/runbooks/beach-merge-hold.md``, ``T-BEACH-MERGE-OWNERSHIP``). 소유자 결정
(2026-12-04): 해수욕장 범주에서는 어느 원천이 먼저 붙었든 해양수산부가 대표다 — 해수욕장
전용 분기가 아니라 대표 규칙의 일반 장치(범주별 원천 우선순위)로 둔다.

무엇을 하는가.

1. 표 ``feature.representative_source_priorities(category, provider_dataset_id, priority, scope,
   reason)`` — "범주 ``category``에서는 이 dataset의 primary를 대표로 먼저 고른다". ``priority``가
   클수록 먼저(없으면 0). 쓰기는 migration뿐이다(런타임 권한 SELECT — 규칙을 바꾸면 대표 재계산과
   재투영이 함께 돌아야 하므로 이 표만 바꾸는 경로를 두지 않는다). ``scope``가 그 범주를 어디서
   읽는지 정한다:

   - ``dataset`` — 그 dataset이 **그 범주만** 싣는 원천이다(지정 목록 기관). 그 원천이 primary로
     붙은 Feature는 원천의 판단으로 그 범주이므로 Feature의 현재 범주와 무관하게 우선한다. 첫 행
     ``01050100``(해수욕장) × ``khoa_beaches``가 이것이다 — Feature 범주로만 판정하면 TourAPI가
     먼저 붙어 범주를 해안·섬(``01020300``)으로 쓴 병합 master에서 우선순위가 걸리지 않고,
     해양수산부가 대표가 될 기회가 없다(적대 리뷰 2인 2026-12-04). 변환기가 늘 그 범주를 쓰는지는
     ``tests/unit/test_category_representative_priority.py``가 대조한다.
   - ``feature_category`` — 여러 범주를 싣는 원천(인허가 등)을 위한 것이다. Feature의 현재
     ``category``가 그 범주일 때만 우선한다. 첫 행은 없다(장치만 둔다).
2. 규칙 view ``feature.feature_primary_source_rule``의 정렬 키에 그 우선순위를 더한다 — "살아
   있음"(462) **다음**, "가장 먼저 붙음" **앞**. 철회됐거나 dataset이 비활성인 원천은 우선순위가
   있어도 대표가 되지 않는다(462의 병합 master 보호와 같은 판정). ``feature_category`` 행의 범주는
   한 행 조회(PK)로 읽는 상관 부분 질의이고, 우선순위 표와 dataset이 맞은 행에서만 평가한다 —
   우선순위 표에 없는 dataset의 연결(거의 전부)은 Feature 행을 읽지 않는다.
3. ``feature_category`` 행을 위해 Feature 범주가 바뀌면 대표를 다시 계산한다 — ``feature.features``
   행 trigger(``AFTER UPDATE OF category``, ``WHEN`` 값 변화). 그 Feature의 primary가 둘 이상이고
   그중 하나의 dataset이 옛·새 범주의 ``feature_category`` 행에 있을 때만
   ``refresh_feature_primary_sources``를 부른다(첫 행이 ``dataset``이라 지금은 대상이 없다). 대표가
   바뀌면 462의 trigger가 재투영 대기열에 넣는다(P writer가 비운다). 순환하지 않으려면
   ``feature_category`` 행의 범주는 그 원천이 싣는 범주로만 둔다(대표가 되면 범주가 유지된다).
   운영자 단건 편집(P 없음)이 범주를 바꿔 대표가 바뀌면 재투영은 다음 P writer가 한다.
4. 배포 정리: 우선순위 dataset의 primary가 붙은 다중 primary Feature(``feature_category`` 행은
   범주도 맞는 것)의 대표를 다시 계산하고(바뀌면 462 trigger가 대기열에 넣는다) drain으로 다시
   투영한다(항목마다 실패 격리).
   prod 2026-12-04 읽기 전용 실측: 해양수산부가 붙은 다중 primary Feature는 1건이고 그 대표는 이미
   해양수산부다(먼저 붙음) — 정리 결과는 바뀐 대표 0, 재투영 0이 기대값이다.

잠금·순서(실제로 잡는 것).

0. P(``ops.lock_scoped_feature_write_protocol(true)`` — 배타 advisory)를 **맨 먼저** 잡는다. 적재·
   병합·은퇴(P writer)는 commit까지 기다린다. writer와 같은 순서(P → 표·행)라 교착이 없다.
1. 표 생성 — FK가 ``provider_sync.provider_datasets``에 ``SHARE ROW EXCLUSIVE``(읽기는 막지 않고
   dataset 행 쓰기·autovacuum과 충돌; dataset 행 쓰기는 운영자의 드문 조작). 규칙 view 교체는
   view에 ``ACCESS EXCLUSIVE`` — 그 view를 읽는 연결 trigger와 F10이 commit까지 기다린다.
2. trigger 함수 생성(잠금 없음), ``feature.features``에 trigger 생성 — 그 표에
   ``SHARE ROW EXCLUSIVE``. 이때부터 commit까지 P 없이 오는 단건 Feature 쓰기(관리자 편집)도
   기다린다(``lock_timeout`` 안이면 이어서 진행, 넘으면 그쪽이 503 ``LOCK_TIMEOUT``으로 재시도).
   trigger를 정리 **앞**에 만들어 따라잡기가 필요 없다(정리 동안 범주 변화는 trigger가 잡는다).
3. 정리 — 대표 재계산은 ``feature_primary_sources`` 행 잠금, 재투영은 Feature 행 잠금. 대상은
   우선순위 범주(해수욕장)의 다중 primary Feature뿐이다(prod 1건).

``lock_timeout``은 5초(462와 같은 근거 — 1초는 ``deadlock_timeout``의 autovacuum 취소와 같은 시각에
끝나 일반 autovacuum 하나에도 실패할 수 있다). ``statement_timeout``은 기존 값과 상한(120초) 중
작은 값. 색인은 만들지 않는다(표는 행 몇 개 — PK로 충분하고, 범주 조회는 ``features`` PK다).

배포 전제는 **full writer drain**(ADR-133 배포 절과 같다)이고 운영 migration은 Manager의 Map
migration one-shot이 소유한다. ``consistency_dedup_refresh`` 창(05:45 KST 시작)을 피한다. 마지막
문장은 ``SET ROLE ktm_feature_schema_owner``다. forward-only(``400`` single root — 저장소 규칙):
되돌릴 일이 생기면 forward revision이 우선순위 행을 지우고(대표 재계산·재투영과 함께) trigger를
걷는다. 우선순위 행이 없으면 규칙은 462와 같은 결과다.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import text

from alembic import op

revision: str = "471_category_rep_priority"
down_revision: str | Sequence[str] | None = "470_writer_drain_restore_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LOG = logging.getLogger("alembic.runtime.migration")

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"
_STATE_OWNER: Final[str] = "ktm_feature_state_procedure_owner"
_RUNTIME: Final[str] = "ktm_feature_runtime"

#: 해수욕장 범주(자연명소 > 해수욕장)와 해양수산부 해수욕장정보 dataset — 소유자 결정 2026-12-04.
BEACH_CATEGORY: Final[str] = "01050100"
MOF_BEACH_DATASET_KEY: Final[str] = "khoa_beaches"
MOF_BEACH_PRIORITY: Final[int] = 100
MOF_BEACH_REASON: Final[str] = (
    "해수욕장법 지정 해수욕장 공식 목록·제원(해양수산부) — 해수욕장 범주의 대표 원천"
    "(T-BEACH-MERGE-OWNERSHIP 소유자 결정 2026-12-04)"
)

_CREATE_TABLE_SQL: Final[str] = """
CREATE TABLE feature.representative_source_priorities (
    category text NOT NULL,
    provider_dataset_id bigint NOT NULL,
    priority smallint NOT NULL,
    scope text NOT NULL,
    reason text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pk_representative_source_priorities PRIMARY KEY (category, provider_dataset_id),
    CONSTRAINT ck_representative_source_priorities_shape CHECK (
        category ~ '^[0-9]{8}$'
        AND priority > 0
        AND scope IN ('dataset', 'feature_category')
        AND btrim(reason) <> ''
    ),
    CONSTRAINT fk_representative_source_priorities_dataset
        FOREIGN KEY (provider_dataset_id)
        REFERENCES provider_sync.provider_datasets (provider_dataset_id)
)
"""

_TABLE_GRANTS_SQL: Final[tuple[str, ...]] = (
    "REVOKE ALL ON TABLE feature.representative_source_priorities FROM PUBLIC",
    # 관리자·정합성 읽기용. 규칙 view는 소유자 권한으로 읽으므로 이 권한에 기대지 않는다.
    "GRANT SELECT ON TABLE feature.representative_source_priorities TO " + _RUNTIME,
)

#: 첫 우선순위 행. dataset은 baseline seed에 있다(``alembic/baseline/seed.sql``) — 없으면 실패한다
#: (결정이 조용히 빠지지 않게; 아래 ``upgrade``가 1행을 확인한다).
_SEED_SQL: Final[str] = """
INSERT INTO feature.representative_source_priorities
    (category, provider_dataset_id, priority, scope, reason)
SELECT CAST(:category AS text), d.provider_dataset_id, CAST(:priority AS smallint),
       'dataset', CAST(:reason AS text)
  FROM provider_sync.provider_datasets AS d
 WHERE d.dataset_key = CAST(:dataset_key AS text)
ON CONFLICT (category, provider_dataset_id) DO NOTHING
"""

#: 대표 원천 규칙(ADR-125 결정 1 + ADR-133 결정 4 + 이 revision). 열은 459와 같다 —
#: ``CREATE OR REPLACE``. 정렬: 살아 있음 → 범주 우선순위(큰 것 먼저) → 가장 먼저 붙음 → 키.
#: ``dataset`` 행은 dataset만으로, ``feature_category`` 행은 Feature의 현재 범주까지 맞아야 걸린다.
#: 범주 부분 질의는 우선순위 표와 dataset이 맞은 행에서만 평가된다(join 조건의 값싼 등식이 먼저).
_RULE_VIEW_SQL: Final[str] = """
CREATE OR REPLACE VIEW feature.feature_primary_source_rule AS
SELECT DISTINCT ON (sl.feature_id)
    sl.feature_id,
    sl.source_entity_key,
    se.provider_dataset_id,
    pd.provider
FROM provider_sync.source_links AS sl
JOIN provider_sync.source_entities AS se
  ON se.source_entity_key = sl.source_entity_key
JOIN provider_sync.provider_datasets AS pd
  ON pd.provider_dataset_id = se.provider_dataset_id
LEFT JOIN feature.representative_source_priorities AS rp
  ON rp.provider_dataset_id = se.provider_dataset_id
 AND (
     rp.scope = 'dataset'
     OR rp.category = (
         SELECT f.category FROM feature.features AS f WHERE f.feature_id = sl.feature_id
     )
 )
WHERE sl.source_role = 'primary'
ORDER BY sl.feature_id, (se.withdrawn_at IS NOT NULL OR NOT pd.is_active),
         COALESCE(rp.priority, 0) DESC, sl.created_at, sl.source_entity_key COLLATE "C"
"""

#: Feature 범주가 바뀌면 — primary가 둘 이상이고 그중 하나의 dataset이 옛·새 범주의
#: ``feature_category`` 우선순위 행에 있을 때만 — 대표를 다시 계산한다. 대표가 바뀌면 462
#: trigger가 재투영 대기열에 넣는다.
_CATEGORY_SYNC_FUNCTION_SQL: Final[str] = """
CREATE FUNCTION feature.sync_feature_primary_source_category() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM provider_sync.source_links AS link
          JOIN provider_sync.source_entities AS entity
            ON entity.source_entity_key = link.source_entity_key
          JOIN feature.representative_source_priorities AS rp
            ON rp.provider_dataset_id = entity.provider_dataset_id
           AND rp.scope = 'feature_category'
           AND rp.category IN (OLD.category, NEW.category)
         WHERE link.feature_id = NEW.feature_id
           AND link.source_role = 'primary'
           AND EXISTS (
               SELECT 1 FROM provider_sync.source_links AS other
                WHERE other.feature_id = link.feature_id
                  AND other.source_role = 'primary'
                  AND other.source_entity_key <> link.source_entity_key
           )
    ) THEN
        PERFORM feature.refresh_feature_primary_sources(ARRAY[NEW.feature_id]);
    END IF;
    RETURN NULL;
END;
$$
"""

_REVOKE_FUNCTION_SQL: Final[str] = (
    "REVOKE ALL ON FUNCTION feature.sync_feature_primary_source_category() FROM PUBLIC"
)

#: ``features`` 행 trigger. 이름의 ``zz``는 459의 ``trg_features_zz_primary_source``와 같이 다른
#: AFTER trigger 뒤에 돌게 한다(같은 시점 trigger는 이름순).
_TRIGGER_SQL: Final[tuple[str, ...]] = (
    "CREATE TRIGGER trg_features_zz_primary_source_category "
    "AFTER UPDATE OF category ON feature.features "
    "FOR EACH ROW WHEN (OLD.category IS DISTINCT FROM NEW.category) "
    "EXECUTE FUNCTION feature.sync_feature_primary_source_category()",
    "ALTER TABLE feature.features "
    "ENABLE ALWAYS TRIGGER trg_features_zz_primary_source_category",
)

#: 우선순위 dataset의 primary가 붙은 다중 primary Feature(``feature_category`` 행은 범주도 맞는 것).
_CANDIDATES_SQL: Final[str] = """
    SELECT DISTINCT link.feature_id
      FROM feature.representative_source_priorities AS rp
      JOIN provider_sync.source_entities AS entity
        ON entity.provider_dataset_id = rp.provider_dataset_id
      JOIN provider_sync.source_links AS link
        ON link.source_entity_key = entity.source_entity_key
       AND link.source_role = 'primary'
      JOIN feature.features AS f
        ON f.feature_id = link.feature_id
     WHERE (rp.scope = 'dataset' OR f.category = rp.category)
       AND EXISTS (
           SELECT 1 FROM provider_sync.source_links AS other
            WHERE other.feature_id = link.feature_id
              AND other.source_role = 'primary'
              AND other.source_entity_key <> link.source_entity_key
       )
     ORDER BY link.feature_id
"""

_REFRESH_PRIORITY_SQL: Final[str] = (
    f"SELECT feature.refresh_feature_primary_sources(ARRAY({_CANDIDATES_SQL}))"
)

#: 정리 drain이 이 migration이 넣지 않은 대기 행까지 비운다 — 밀린 대기열이 크면 P를 쥔 채 문장
#: 상한에 걸릴 수 있으니 미리 세고 멈춘다(배포 전 대기열을 먼저 본다 — ADR-133 runbook).
_QUEUE_BACKLOG_LIMIT: Final[int] = 1000
_QUEUE_BACKLOG_SQL: Final[str] = """
SELECT count(*) FROM feature.feature_base_reprojection_queue AS queued
 WHERE queued.attempts < 5 OR queued.last_failed_at < clock_timestamp() - interval '1 day'
"""

#: 정리 drain 한도 — 대상은 우선순위 dataset이 붙은 다중 primary Feature(prod 1건)와 위 상한 안의
#: 대기 행.
_CLEANUP_DRAIN_LIMIT: Final[int] = 100000
_CLEANUP_DRAIN_SQL: Final[str] = (
    f"CALL feature.drain_feature_base_reprojection({_CLEANUP_DRAIN_LIMIT}, NULL, NULL, NULL)"
)

_RECEIPT_HEAD_CHECK_SQL: Final[str] = """
ALTER TABLE ops.application_schema_operation_receipts
    DROP CONSTRAINT ck_application_schema_operation_receipts_head,
    ADD CONSTRAINT ck_application_schema_operation_receipts_head CHECK(destination_head IN (
        '300',
        '301_m03_import_children',
        '302_m03_child_issuance',
        '303_m05_payload_hash_domain',
        '304_m05_detector_manuals',
        '305_m05_relitigation_fence',
        '306_m02_manual_feature_purge',
        '307_m02_truncate_fence',
        '308_t39_provider_identities',
        '309_t39_feature_id_rekey',
        '310_seoul_source_move',
        '311_seal_member_digest',
        '312_route_geometry_sidecar',
        '313_single_service_role',
        '400',
        '401_retire_map_kma_refresh',
        '402_remove_map_weather_data',
        '403_drop_kma_notice_lineage',
        '404_transport_provider_identity',
        '405_mois_freshness_sla',
        '406_feature_write_gate',
        '407_feature_geocode_stamps',
        '408_kor_travel_geo_releases',
        '409_geo_release_item_reasons',
        '410_provider_field_shadow',
        '411_scoped_feature_write_kernel',
        '412_provider_scalar_projection',
        '413_legacy_sql_protocol_entry',
        '414_manual_dedup_protocol',
        '415_state_lifecycle_protocol',
        '416_field_override_protocol',
        '417_protocol_ex_reentry',
        '418_creation_protocol',
        '419_retire_pg_transport_values',
        '420_exclusive_provider_refresh',
        '421_stamp_writer_boundary',
        '422_heritage_evidence_reader',
        '423_exclusive_context_select',
        '424_tracking_protocol_prefix',
        '425_provider_base_update_first',
        '426_provider_patch_protocol',
        '427_transport_airport_reader',
        '428_bounded_curation_capture',
        '429_strict_sh_data_guards',
        '430_provider_snapshot_recovery',
        '431_transport_rest_reader',
        '432_rest_snapshot_atomic',
        '433_snapshot_ready_plan_reset',
        '434_protocol_entry_narrowing',
        '435_retire_sh_snapshot_path',
        '436_feature_search_aliases',
        '437_feature_command_fingerprints',
        '438_transport_reference_places',
        '439_traditional_market_dataset',
        '441_tourapi_attraction_dataset',
        '442_mois_brand_search_aliases',
        '444_trip_search_aliases',
        '446_mcst_place_attributes',
        '447_admin_search_trgm_indexes',
        '448_mcst_theme_transition',
        '449_tourapi_festivals_primary',
        '450_incheon_airport_search_alias',
        '451_feature_search_prominence',
        '452_lotte_hotel_search_alias',
        '453_features_autovacuum',
        '454_route_cluster_markers',
        '455_feature_cluster_points',
        '456_feature_update_retry',
        '457_event_clock_slots',
        '458_live_topic_commit_bump',
        '459_feature_primary_sources',
        '460_visitor_info_provider_owned',
        '461_source_entity_withdrawal',
        '462_representative_base_writes',
        '463_place_wikipedia_matches',
        '464_park_village_datasets',
        '465_place_gallery_images',
        '466_tourapi_gocamping_dataset',
        '467_tourapi_durunubi_dataset',
        '468_dedup_review_rescore',
        '469_drop_features_updated_keyset',
        '470_writer_drain_restore_origin',
        '471_category_rep_priority'
    ))
"""

#: 마무리 문장 — 상한 창 안에서 돈다(receipt CHECK는 ACCESS EXCLUSIVE — 468과 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 120000


def _cleanup(bind: Any) -> tuple[int, int, int, int]:
    """대표 재계산 → (462 trigger가 넣은) 대기열 drain. (바뀐 대표, 재투영, 건너뜀, 실패) 수."""

    candidates = [str(row[0]) for row in bind.execute(text(_CANDIDATES_SQL)).all()]
    before = {
        str(row[0]): str(row[1])
        for row in bind.execute(
            text(
                "SELECT feature_id, source_entity_key FROM feature.feature_primary_sources "
                "WHERE feature_id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": candidates},
        ).all()
    }
    bind.execute(text(_REFRESH_PRIORITY_SQL))
    after = {
        str(row[0]): str(row[1])
        for row in bind.execute(
            text(
                "SELECT feature_id, source_entity_key FROM feature.feature_primary_sources "
                "WHERE feature_id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": candidates},
        ).all()
    }
    changed = sum(1 for key, value in before.items() if after.get(key) != value)
    bind.execute(text("SET ROLE " + _STATE_OWNER))
    drained = bind.execute(text(_CLEANUP_DRAIN_SQL)).mappings().one()
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    return (
        changed,
        int(drained["o_reprojected"]),
        int(drained["o_skipped"]),
        int(drained["o_failed"]),
    )


def upgrade() -> None:
    """우선순위 표·규칙·범주 trigger를 만들고 우선순위 범주의 병합 Feature 대표를 다시 고른다."""
    bind = op.get_bind()
    settings = {
        str(name): str(value)
        for name, value in bind.execute(
            text(
                "SELECT name,setting FROM pg_settings "
                "WHERE name IN ('lock_timeout','statement_timeout')"
            )
        ).all()
    }

    def cap(name: str, limit: int) -> None:
        prior = int(settings[name])
        bind.execute(
            text("SELECT set_config(:name,:value,true)"),
            {"name": name, "value": str(min(prior, limit) if prior else limit)},
        )

    cap("statement_timeout", _STATEMENT_TIMEOUT_CAP_MS)
    cap("lock_timeout", _LOCK_TIMEOUT_MS)

    # 0. P를 맨 먼저 — writer와 같은 순서(P → 표·행). commit까지 P writer가 기다린다.
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    bind.execute(text("SELECT ops.lock_scoped_feature_write_protocol(true)"))

    # 1. 표·권한·첫 행·규칙 view.
    bind.execute(text(_CREATE_TABLE_SQL))
    for statement in _TABLE_GRANTS_SQL:
        bind.execute(text(statement))
    seeded = bind.execute(
        text(_SEED_SQL),
        {
            "category": BEACH_CATEGORY,
            "priority": MOF_BEACH_PRIORITY,
            "reason": MOF_BEACH_REASON,
            "dataset_key": MOF_BEACH_DATASET_KEY,
        },
    ).rowcount
    if seeded != 1:
        raise RuntimeError(
            f"471: dataset {MOF_BEACH_DATASET_KEY!r}가 provider_datasets에 하나가 아니다"
            f"(넣은 행 {seeded})"
        )
    bind.execute(text(_RULE_VIEW_SQL))

    # 2. 범주 trigger — features에 SHARE ROW EXCLUSIVE(commit까지).
    bind.execute(text(_CATEGORY_SYNC_FUNCTION_SQL))
    bind.execute(text(_REVOKE_FUNCTION_SQL))
    for statement in _TRIGGER_SQL:
        bind.execute(text(statement))

    # 3. 정리 — 대표가 바뀐 Feature는 462 trigger가 대기열에 넣고 drain이 다시 투영한다.
    backlog = int(bind.scalar(text(_QUEUE_BACKLOG_SQL)) or 0)
    if backlog > _QUEUE_BACKLOG_LIMIT:
        raise RuntimeError(
            f"471: 재투영 대기열에 처리할 행이 {backlog}개다(상한 {_QUEUE_BACKLOG_LIMIT}) — "
            "P를 쥔 정리 drain이 문장 상한에 걸릴 수 있다. 대기열을 먼저 비운 뒤 다시 돌린다."
        )
    changed, reprojected, skipped, failed = _cleanup(bind)
    _LOG.info(
        "471 범주 대표 우선순위: 바뀐 대표 %d건, 재투영 %d건, 대표 관측이 없어 건너뜀 %d건, "
        "실패(대기열에 남음) %d건",
        changed,
        reprojected,
        skipped,
        failed,
    )
    if skipped or failed:
        bind.execute(
            text(
                "DO $$BEGIN RAISE NOTICE "
                "'471 ADR-133 범주 우선순위: 대표 관측이 없어 남긴 Feature %, 실패해 대기열에 "
                f"남긴 Feature %', {int(skipped)}, {int(failed)}; END$$"
            )
        )

    for statement in _UPGRADE_STATEMENTS:
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def downgrade() -> None:
    """되돌리지 않는다 — 우선순위 행·trigger는 forward revision으로만 걷는다."""
    raise RuntimeError(
        "471_category_rep_priority is forward-only: "
        "우선순위 행·trigger는 forward revision으로만 걷는다(대표 재계산·재투영과 함께)."
    )
