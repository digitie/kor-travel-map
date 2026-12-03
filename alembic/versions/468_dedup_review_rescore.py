"""dedup 검토 큐의 진입 규칙·점수 기준 시각·적격성·회귀 흔적 — ``ops.dedup_review_queue`` 열.

Revision ID: 468_dedup_review_rescore
Revises: 467_tourapi_durunubi_dataset

2차 배포 체인(463~467) 뒤에 둔다 — receipt head CHECK는 467의 목록에 468을 더한 것이다.

왜 필요한가(2026-11-30 정합성 보고 F7 34건 조사).

- **refresh upsert는 다시 내보낸 쌍만 갱신한다.** 범주가 바뀌어 refresh scope 밖으로 나갔거나
  원천이 고쳐져 점수가 떨어진 쌍은 내보내지지 않고, 그 pending 행은 처음 매긴 점수로 남는다 —
  북카페 쌍이 99.9점으로 남아 F7을 켰고 관리자 목록 맨 위에 있었다.
- 그 행을 **닫지 않는다**(관리자 검토 기록을 지우지 않고, 일시적 데이터 변화로 닫혔다 다시 열리는
  flap을 막는다). 대신 refresh 뒤 현재 데이터로 다시 매긴다. 그러려면 "이 점수를 언제 매겼나",
  "어느 규칙으로 올라왔나"(반경·이름 규칙·자동 병합 밴드 — 적대 리뷰 D2: 규칙 없이 다시 매기면
  반경 밖으로 나간 쌍도 적격이 된다), "그때 그 규칙을 만족했나", "pending 동안 가장 높았던
  점수는"(리뷰 D3·N1 — 재채점이 baseline을 덮으면 회귀 흔적이 사라진다)를 행에 둬야 한다. 표에
  jsonb 열이 없어 열을 더한다.

무엇을 하는가.

- ``scored_at timestamptz`` — 점수(``total_score``·성분)를 현재 데이터로 마지막으로 계산한 시각.
  refresh upsert와 재채점이 쓴다. ``NULL`` = 이 열 도입 전 점수(언제인지 모름). 채우지 않는다 —
  ``created_at``으로 채우면 "그 뒤 갱신된 적 없다"는 거짓이 된다. 배포 뒤 첫 refresh가 pending
  행 전부를 채운다(다시 내보낸 행은 upsert가, 나머지는 재채점이).
- ``eligibility text`` + ``ck_dedup_review_queue_ck_dedup_eligibility`` —
  ``eligible``·``below_threshold``·``auto_merge_band_excluded``·``feature_ineligible``. ``NULL`` =
  판정 안 함(선형 겹침 규칙, 규칙 기록 없는 행이 너그러운 해석을 통과, 열 도입 전). 값의 뜻은
  ``infra.dedup_repo.DedupEligibility``.
- ``match_rule text``·``max_distance_m double precision``·``include_auto_merge boolean`` +
  ``ck_dedup_review_queue_ck_dedup_admission_rule`` — 후보를 올린 refresh 규칙
  (``core.dedup.DedupAdmissionRule``). upsert가 쓰고 재채점이 그대로 다시 적용한다. 기존 행은
  ``decision_reason``으로 **확정할 수 있는 것만** 채운다: ``manual_review:route_overlap=…`` →
  ``route_overlap``. 점 후보는 반경·밴드를 알 수 없어 ``NULL``로 두고(재채점은 너그러운 해석으로
  미달만 가린다), refresh가 다시 내보낼 때 채워진다.
- ``peak_total_score numeric(5,2)``·``peak_scored_at timestamptz`` +
  ``ck_..._ck_dedup_peak_score`` — 그 행이 받은 가장 높은 점수와 그 점수를 처음 쓴 시각.
  upsert·재채점이 ``GREATEST``로만 올린다. "직전 점수"는 0.01 변화에도 덮여 큰 하락의 흔적을
  잃고(리뷰 N1), 하락 문턱으로만 덮으면 여러 날에 걸친 작은 하락의 누적을 놓친다 — 최고점은 둘
  다 남는다. 기존 pending 행은 ``peak_total_score``를 지금 점수로 채우고 ``peak_scored_at``은
  ``NULL``(언제인지 모름)로 둔다.

잠금·시간. 상수 없는 ``ADD COLUMN``은 표를 다시 쓰지 않는다. CHECK 추가는 표를 한 번 훑고, 선형
겹침 backfill은 그 행(prod 약 120)만, 최고점 backfill은 pending 행(prod 약 9천)만 갱신한다(표 약 1만
행 — 1초 안). 잡는 잠금은
``ACCESS EXCLUSIVE``라 ``lock_timeout``은 5초다 — 462와 같은 근거(1초는 ``deadlock_timeout``의
autovacuum 취소와 같은 시각이라 일반 autovacuum 하나에도 실패할 수 있다; 이 표는 매일 약 9천 행
UPDATE로 autovacuum 대상이 잦다). 문장 상한 30초. 배포는 ``consistency_dedup_refresh`` 창(05:45 KST
시작, p95 약 54분)을 피한다 — 정합성 보고 transaction이 이 표의 AccessShareLock을 쥔다. 인덱스는
더하지 않는다: 재채점 선택은 pending 수천 행을 PK keyset으로 훑고, 관리자 목록의 적격성 필터는
``idx_dedup_status_score``로 좁힌 pending 안에서 거른다.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다 —
RESET ROLE 금지). forward-only — 되돌릴 일이 생기면 forward revision이 열을 걷는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "468_dedup_review_rescore"
down_revision: str | Sequence[str] | None = "467_tourapi_durunubi_dataset"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_ADD_COLUMNS_SQL: Final[str] = """
ALTER TABLE ops.dedup_review_queue
    ADD COLUMN scored_at timestamp with time zone,
    ADD COLUMN eligibility text,
    ADD COLUMN match_rule text,
    ADD COLUMN max_distance_m double precision,
    ADD COLUMN include_auto_merge boolean,
    ADD COLUMN peak_total_score numeric(5,2),
    ADD COLUMN peak_scored_at timestamp with time zone,
    ADD CONSTRAINT ck_dedup_review_queue_ck_dedup_eligibility CHECK (
        eligibility IN (
            'eligible','below_threshold','auto_merge_band_excluded','feature_ineligible'
        )
    ),
    ADD CONSTRAINT ck_dedup_review_queue_ck_dedup_admission_rule CHECK (
        (match_rule IS NULL AND max_distance_m IS NULL AND include_auto_merge IS NULL)
        OR (match_rule = 'route_overlap' AND max_distance_m IS NULL
            AND include_auto_merge IS NULL)
        OR (match_rule = 'score' AND include_auto_merge IS NOT NULL
            AND (max_distance_m IS NULL OR max_distance_m > 0))
        OR (match_rule IN ('same_name','score_or_same_name')
            AND include_auto_merge IS NOT NULL AND max_distance_m > 0)
    ),
    ADD CONSTRAINT ck_dedup_review_queue_ck_dedup_peak_score CHECK (
        (peak_total_score IS NULL AND peak_scored_at IS NULL)
        OR (peak_total_score IS NOT NULL
            AND peak_total_score BETWEEN 0 AND 100 AND peak_total_score >= total_score)
    )
"""

#: 기존 행 중 진입 규칙을 ``decision_reason``으로 **확정할 수 있는** 것만 채운다 — 선형 겹침 후보는
#: ``core.dedup.route_overlap_candidate``만 이 접두어를 쓰고 반경·밴드 인자가 없다. 점 후보는
#: 반경·밴드를 알 수 없어 NULL로 둔다(refresh가 다시 내보낼 때 채워진다).
_BACKFILL_ROUTE_OVERLAP_RULE_SQL: Final[str] = """
UPDATE ops.dedup_review_queue
   SET match_rule = 'route_overlap'
 WHERE starts_with(decision_reason, 'manual_review:route_overlap=')
"""

#: pending 행의 최고점은 지금 점수에서 시작한다 — 그 전 점수는 남아 있지 않다. 시각은 모른다(NULL).
_BACKFILL_PEAK_SCORE_SQL: Final[str] = """
UPDATE ops.dedup_review_queue
   SET peak_total_score = total_score
 WHERE status = 'pending'
"""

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
        '468_dedup_review_rescore'
    ))
"""

#: 실행 순서대로의 upgrade 문장. 창은 소유자 롤로 열고 같은 롤로 끝난다(456과 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _ADD_COLUMNS_SQL,
    _BACKFILL_ROUTE_OVERLAP_RULE_SQL,
    _BACKFILL_PEAK_SCORE_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """진입 규칙·점수 기준 시각·적격성·회귀 흔적 열을 더하고 receipt head CHECK에 468을 더한다."""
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
    for statement in _UPGRADE_STATEMENTS:
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def downgrade() -> None:
    """되돌리지 않는다 — 열은 forward revision으로만 걷는다."""
    raise RuntimeError(
        "468_dedup_review_rescore is forward-only: 열은 forward revision으로만 걷는다."
    )
