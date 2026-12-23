"""forest로 옮기는 숲·산 자료의 수집을 멈추고, 역 키로 역을 찾는 색인을 만든다.

Revision ID: 485_forest_overlap_pause
Revises: 484_provider_credentials

수집 정지. 소유자 결정(2026-12-23): forest 이관이 끝날 때까지 forest와 겹치는 자료를 Map이 수집하지
않는다. 자료 12개의 갱신 정책(``ops.provider_refresh_policies.enabled``)을 끈다.

- 정책 행이 없으면 꺼진 행을 만든다. ``targeted_policy``는 ``allow_targeted``로 둔다. 행이 없을 때의
  동작과 같아서, 나중에 ``enabled``만 켜면 원래대로 돌아간다.
- 행이 있으면 ``enabled``만 바꾸고 다른 값은 그대로 둔다. 이미 꺼진 행은 건드리지 않으므로 운영 화면에서
  먼저 꺼 두었어도 결과가 같다.
- 산사태 예보(``krforest_landslide_forecast_issues``)와 국립공원 문화자원
  (``knps_cultural_resources``)은 계속 수집한다.
- 장소는 지우거나 숨기지 않는다. 정책은 수집만 정한다.

역 키 색인. ``GET /v1/features/rail-stations``가 역 전체를 읽는 대신 키로 바로 찾는다. 노선이 있는
장소만 담는 부분 색인이라 작다. ``CREATE INDEX``는 ``feature_places``에 ``SHARE``를 잡는다. 읽기는 막지
않고 쓰기만 commit까지 기다린다. 운영 migration은 앱을 멈춘 뒤 돌린다.

되돌리기. ``alembic downgrade 483_cluster_notice_points``가 이 revision과 484를 함께 내린다. 색인만
지우고 **정책은 다시 켜지 않는다.** 이관이 끝나면 이 자료를 Map에서 지울 예정이라, 이전 이미지로 돌아가도
수집은 멈춰 있어야 한다. 다시 수집하려면 운영 화면에서 자료마다 정책을 켠다.
receipt head CHECK는 485를 허용한 채로 둔다(484와 같은 까닭).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "485_forest_overlap_pause"
down_revision: str | Sequence[str] | None = "484_provider_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: 비활성 자료는 정책 trigger가 쓰기를 거부하므로 건너뛴다. 어차피 수집하지 않는다.
_PAUSE_SQL: Final[str] = """
INSERT INTO ops.provider_refresh_policies AS policy (
    provider_dataset_id, source_kind, targeted_policy, enabled
)
SELECT dataset.provider_dataset_id, dataset.source_kind, 'allow_targeted', false
  FROM provider_sync.provider_datasets AS dataset
 WHERE dataset.is_active
   AND (dataset.provider, dataset.dataset_key) IN (
        ('python-knps-api', 'knps_campgrounds'),
        ('python-knps-api', 'knps_geosites'),
        ('python-knps-api', 'knps_protected_areas'),
        ('python-knps-api', 'knps_restrooms'),
        ('python-knps-api', 'knps_shelters'),
        ('python-knps-api', 'knps_trails'),
        ('python-knps-api', 'knps_visitor_centers'),
        ('python-krforest-api', 'krforest_arboretums'),
        ('python-krforest-api', 'krforest_dulle_trails'),
        ('python-krforest-api', 'krforest_mountain_trails'),
        ('python-krforest-api', 'krforest_recreation_forests'),
        ('python-krforest-api', 'krforest_welfare')
   )
ON CONFLICT (provider_dataset_id) DO UPDATE
   SET enabled = false,
       revision = policy.revision + 1,
       updated_at = now()
 WHERE policy.enabled
"""

#: 식과 술어는 ``feature_repo._RAIL_STATIONS_BY_IDENTITY_KEY_SQL``과 같아야 한다.
_INDEX_SQL: Final[str] = """
CREATE INDEX idx_feature_places_transport_lines ON feature.feature_places
    USING gin ((facility_info #> '{transport_ref,lines}'::text[]) jsonb_path_ops)
    WHERE (facility_info #> '{transport_ref,lines}'::text[]) IS NOT NULL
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
        '483_cluster_notice_points',
        '484_provider_credentials',
        '485_forest_overlap_pause'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _PAUSE_SQL,
    _INDEX_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

_DOWNGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    "DROP INDEX feature.idx_feature_places_transport_lines",
    "SET ROLE " + _SCHEMA_OWNER,
)


def _run(statements: tuple[str, ...]) -> None:
    """잠금과 실행 시간의 상한을 두고 실행한 뒤 설정을 되돌린다."""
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
    for name, cap in (("lock_timeout", 5000), ("statement_timeout", 120000)):
        prior = int(settings[name])
        bind.execute(
            text("SELECT set_config(:name,:value,true)"),
            {"name": name, "value": str(min(prior, cap) if prior else cap)},
        )
    for statement in statements:
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def upgrade() -> None:
    """정책 12개를 끄고 색인을 만든 뒤 receipt head CHECK에 485를 더한다."""
    _run(_UPGRADE_STATEMENTS)


def downgrade() -> None:
    """색인만 지운다. 정책은 꺼진 채로 둔다."""
    _run(_DOWNGRADE_STATEMENTS)
