"""지도 목록과 묶음이 쓰는 좁은 표에 색인 셋을 더하고 자동 분석을 자주 돌린다.

Revision ID: 483_cluster_notice_points
Revises: 482_retire_transport_operations

왜 필요한가.

- ``..._notice_coord_gist``: 455의 좌표 색인은 공지를 뺐다. 그래서 묶음 조회의 공지 갈래는
  ``features``의 좌표 색인과 kind 색인을 화면 크기만큼 읽었다. 운영(2026-12-22)에서 좌표가 있는 공개
  공지는 0건인데 전국 화면마다 67~110 ms를 썼다.
- ``..._page``: 목록은 id 순으로 앞의 2,000건을 낸다. 빽빽한 화면은 이 색인을 앞에서부터 읽다 멈춘다.
  걸러 내는 열(좌표, 종류, 분류)을 담아 표를 읽지 않는다. planner의 추정이 틀려 끝까지 읽어도 비용이
  색인 크기에 묶인다.
- ``..._kind_category``: 넓은 화면에서 행사나 공항처럼 드문 것만 고를 때 쓴다.
- 자동 분석: 455 뒤로 이 표는 기본값(10%)이라 통계가 오래 낡았다. ``features``(453)와 같이 2%로
  낮춘다. ``..._page``는 vacuum이 최근에 돌았어야 표를 읽지 않으므로 vacuum 비율도 함께 낮춘다.

크기와 쓰기. 운영과 같은 61만 행의 시험용 DB에서 각각 8 KB, 43 MB, 3.7 MB다. 장소 1만 건의 분류를
바꾸는 데 6.1초가 6.8초로 늘었다(세 번 중 가장 짧은 값, 이 표가 아니라 ``features`` 쓰기 전체).

잠금. ``CREATE INDEX``는 표에 ``SHARE``를 잡는다. 읽기는 막지 않고 쓰기만 commit까지 기다린다.
``features`` 쓰기의 trigger가 이 표를 고치므로 그동안 Feature 적재도 기다린다. 같은 DB에서 세 색인을
만드는 데 1~3.5초가 걸렸다. 운영에서 자료를 디스크에서 처음 읽으면 몇 초 더 걸릴 수 있다.
``CONCURRENTLY``는 쓰지 않는다(447과 같은 까닭: migration은 한 transaction이다). 잠금은 5초 안에 얻지
못하면 실패하고 아무것도 바뀌지 않는다. 운영 migration은 앱을 멈춘 뒤 돌린다.

되돌리기. 색인은 이전 SQL의 결과나 속도를 해치지 않으므로 남겨 둬도 된다. 없애려면 새 revision에서
``DROP INDEX``를 실행한다(``ACCESS EXCLUSIVE`` 잠금, 0.1초 안쪽). 새 목록 SQL이 도는 동안 지우면
넓은 화면의 목록이 느려진다. 자동 분석 비율은 ``RESET``으로 되돌린다. 이 파일의 downgrade는 없다(forward-only).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "483_cluster_notice_points"
down_revision: str | Sequence[str] | None = "482_retire_transport_operations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: 술어는 ``feature_repo``의 갈래 술어와 같아야 한다.
_INDEX_STATEMENTS: Final[tuple[str, ...]] = (
    "CREATE INDEX idx_feature_cluster_points_notice_coord_gist "
    "ON feature.feature_cluster_points USING gist (coord) "
    "WHERE public AND kind = 'notice' AND coord IS NOT NULL",
    "CREATE INDEX idx_feature_cluster_points_page "
    "ON feature.feature_cluster_points (feature_id) INCLUDE (coord, kind, category) "
    "WHERE public",
    "CREATE INDEX idx_feature_cluster_points_kind_category "
    "ON feature.feature_cluster_points (kind, category) WHERE public",
)

#: ``feature.features``(453)와 같은 값.
_AUTOVACUUM_SQL: Final[str] = (
    "ALTER TABLE feature.feature_cluster_points SET ("
    "autovacuum_vacuum_scale_factor = 0.02, "
    "autovacuum_vacuum_insert_scale_factor = 0.05, "
    "autovacuum_analyze_scale_factor = 0.02)"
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
        '471_category_rep_priority',
        '472_dedup_proximity_rule',
        '473_theme_attach_watermark',
        '474_hot_provider_writes',
        '475_ops_event_ledger',
        '476_ops_failure_signatures',
        '477_ops_telemetry_logs',
        '478_lotte_hotel_brand_alias',
        '479_place_ai_research',
        '480_ops_action_resolution',
        '481_travel_content',
        '482_retire_transport_operations',
        '483_cluster_notice_points'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *_INDEX_STATEMENTS,
    _AUTOVACUUM_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def upgrade() -> None:
    """색인 셋과 자동 분석 비율을 넣고 receipt head CHECK에 483을 더한다."""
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
    for name, cap in (("lock_timeout", 5000), ("statement_timeout", 60000)):
        prior = int(settings[name])
        bind.execute(
            text("SELECT set_config(:name,:value,true)"),
            {"name": name, "value": str(min(prior, cap) if prior else cap)},
        )
    for statement in _UPGRADE_STATEMENTS:
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def downgrade() -> None:
    """색인은 forward revision으로만 걷는다."""
    raise RuntimeError("483_cluster_notice_points is forward-only")
