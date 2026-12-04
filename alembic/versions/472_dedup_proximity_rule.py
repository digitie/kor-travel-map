"""dedup 진입 규칙에 ``score_or_proximity``를 더한다 — ``ops.dedup_review_queue`` CHECK.

Revision ID: 472_dedup_proximity_rule
Revises: 471_category_rep_priority

왜 필요한가(ADR-129 결정 4 후속, ``T-BEACH-MERGE-OWNERSHIP`` 넷째 항목). 해양수산부 해수욕장과
TourAPI 해수욕장은 같은 장소를 다른 이름으로 싣는다 — "경포해수욕장" ↔ "경포해변"은 이름 점수로
검토 큐 문턱(0.65)에 못 미친다(prod 2026-11-29 "원천명+해변" 짝 57건). 소유자 결정(2026-12-04): 이
짝은 이름에 기대지 않는 범주·반경 규칙으로 **검토 큐에 올린다**(자동 병합 없음). 새 진입 규칙
``score_or_proximity``(``core.dedup``)는 refresh upsert가 행에 남긴다 — 그래서 468의
``ck_dedup_review_queue_ck_dedup_admission_rule``이 그 값을 받아야 한다. 이 규칙의 근접 반경은 규칙
이름에 묶인 상수(``core.dedup.PROXIMITY_RADIUS_M``)이고 행의 ``max_distance_m``은 점수 규칙과 같은
선택 탐색 반경이다 — 그래서 ``score``와 같은 갈래(반경 NULL 또는 양수)에 둔다.

무엇을 하는가. CHECK를 같은 이름으로 다시 만든다 — ``score`` 갈래에 ``score_or_proximity``를 더할 뿐
다른 갈래는 468과 같다. 새 조건은 옛 조건을 넓힌 것이라 기존 행은 모두 만족한다. ``DROP``·``ADD``는
한 문장이고 ``ACCESS EXCLUSIVE``를 commit까지 쥔다. ``ADD``가 표를 한 번 훑는다(약 1만 행 — 1초 안).
``NOT VALID`` + ``VALIDATE``로 나누지 않는다 — 한 transaction 안에서는 앞 문장의
``ACCESS EXCLUSIVE``가
commit까지 남아 ``VALIDATE``의 약한 잠금이 이득이 없다. receipt head CHECK에 472를 더한다.

잠금·시간. ``lock_timeout`` 5초(468과 같은 근거 — 1초는 ``deadlock_timeout``의 autovacuum 취소와
같은 시각에 끝나 일반 autovacuum 하나에도 실패할 수 있다), 문장 상한 30초. 배포는
``consistency_dedup_refresh`` 창(05:45 KST 시작, p95 약 54분)을 피한다 — 정합성 보고 transaction이
이 표의 AccessShareLock을 쥐어 ``ACCESS EXCLUSIVE``가 기다린다.

번호. 468 위에서 작성했고, main의 469(#1616)·470(#1621)·471(#1617, ``471_category_rep_priority``)
뒤로 472로 재번호했다(receipt 목록·migration graph·forward-only 목록·head-schema).

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다 — RESET
ROLE 금지). forward-only — 되돌릴 일이 생기면 forward revision이 CHECK를 좁힌다(그 전에
``score_or_proximity`` 행을 다른 규칙으로 옮겨야 한다)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "472_dedup_proximity_rule"
down_revision: str | Sequence[str] | None = "471_category_rep_priority"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: 468의 진입 규칙 CHECK에서 ``score`` 갈래(반경 선택)에 ``score_or_proximity``만 더한 것.
_REPLACE_ADMISSION_RULE_SQL: Final[str] = """
ALTER TABLE ops.dedup_review_queue
    DROP CONSTRAINT ck_dedup_review_queue_ck_dedup_admission_rule,
    ADD CONSTRAINT ck_dedup_review_queue_ck_dedup_admission_rule CHECK (
        (match_rule IS NULL AND max_distance_m IS NULL AND include_auto_merge IS NULL)
        OR (match_rule = 'route_overlap' AND max_distance_m IS NULL
            AND include_auto_merge IS NULL)
        OR (match_rule IN ('score','score_or_proximity') AND include_auto_merge IS NOT NULL
            AND (max_distance_m IS NULL OR max_distance_m > 0))
        OR (match_rule IN ('same_name','score_or_same_name')
            AND include_auto_merge IS NOT NULL AND max_distance_m > 0)
    )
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
        '468_dedup_review_rescore',
        '469_drop_features_updated_keyset',
        '470_writer_drain_restore_origin',
        '471_category_rep_priority',
        '472_dedup_proximity_rule'
    ))
"""

#: 실행 순서대로의 upgrade 문장. 창은 소유자 롤로 열고 같은 롤로 끝난다(468과 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _REPLACE_ADMISSION_RULE_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """진입 규칙 CHECK에 ``score_or_proximity``를 더하고 receipt head CHECK에 472를 더한다."""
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
    """되돌리지 않는다 — CHECK는 forward revision으로만 좁힌다."""
    raise RuntimeError(
        "472_dedup_proximity_rule is forward-only: CHECK는 forward revision으로만 좁힌다."
    )
