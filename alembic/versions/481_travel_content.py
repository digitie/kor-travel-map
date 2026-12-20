"""관광 파일, 숲길 코스 및 졸음쉼터의 갱신 작업과 공식 선정을 등록한다."""

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "481_travel_content"
down_revision: str | Sequence[str] | None = "480_ops_action_resolution"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_DATASETS = (
    ("python-krforest-api", "krforest_welfare", "산림복지진흥원 소속기관", "filedata", "place"),
    ("python-knps-api", "knps_geosites", "국가지질공원 지질명소", "filedata", "place"),
    ("python-datagokr-api", "datagokr_river_museums", "강문화관", "filedata", "place"),
    ("python-datagokr-api", "datagokr_visiting_breweries", "찾아가는 양조장", "filedata", "place"),
    ("kor-travel-transport", "transport_shelters", "졸음쉼터", "internal", "place"),
    ("python-krmount-api", "krmount_points", "숲길 POI", "openapi", "place"),
    ("python-krmount-api", "krmount_courses", "숲길 GPX 코스", "filedata", "route"),
)
_COLLECTIONS = {
    "krmount_courses": ("forest-top-100", "산림청 100대 명산", "15098177"),
    "datagokr_visiting_breweries": ("visiting-breweries", "찾아가는 양조장", "15048756"),
}


def _registration(provider: str, key: str, name: str, source: str, kind: str) -> tuple[str, ...]:
    # 고정 카탈로그만 사용한다. preview fixture가 없는 작업은 refresh만 등록한다.
    job = f"feature_{kind}_{key}_job"
    where = f"provider='{provider}' AND dataset_key='{key}'"
    statements = (
        f"""INSERT INTO provider_sync.provider_datasets
        (provider,dataset_key,display_name,source_kind,is_active,capabilities)
        VALUES ('{provider}','{key}','{name}','{source}',true,
        '{{"produces": ["{kind}"], "extensions": {{}}, "schema_version": 1}}'::jsonb)""",
        f"""INSERT INTO provider_sync.provider_dataset_operations
        (provider_dataset_id,operation_key,operation_kind,is_enabled,config)
        SELECT provider_dataset_id,'{job}','refresh',true,'{{}}'::jsonb
        FROM provider_sync.provider_datasets WHERE {where}""",
        f"""INSERT INTO provider_sync.provider_dataset_operation_scopes
        (provider_dataset_id,sync_scope,operation_key,operation_kind)
        SELECT provider_dataset_id,'dataset_wide','{job}','refresh'
        FROM provider_sync.provider_datasets WHERE {where}""",
    )
    if key not in _COLLECTIONS:
        return statements
    slug, title, number = _COLLECTIONS[key]
    return (
        *statements,
        f"""
        WITH dataset AS (SELECT provider_dataset_id FROM provider_sync.provider_datasets
                         WHERE {where}),
        theme AS (
          INSERT INTO feature.curated_themes
          (theme_slug,theme_name,theme_group,visibility,owner_kind,owner_provider_dataset_id)
          SELECT '{slug}','{title}','tourism','public','provider_dataset',provider_dataset_id
          FROM dataset RETURNING theme_id),
        src AS (
          INSERT INTO feature.curated_sources
          (provider_dataset_id,source_name,source_kind,source_url,update_cycle)
          SELECT provider_dataset_id,'{title}','filedata',
          'https://www.data.go.kr/data/{number}/fileData.do','monthly'
          FROM dataset RETURNING source_id),
        rule AS (
          INSERT INTO feature.curated_source_rules
          (theme_id,source_id,default_action,owner_kind,owner_provider_dataset_id)
          SELECT theme_id,source_id,'ignore','provider_dataset',provider_dataset_id
          FROM theme CROSS JOIN src CROSS JOIN dataset)
        INSERT INTO feature.curation_collections
        (collection_key,theme_id,source_id,title,status,visibility)
        SELECT '{slug}',theme_id,source_id,'{title}','published','public'
        FROM theme CROSS JOIN src
    """,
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
        '481_travel_content'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *(statement for dataset in _DATASETS for statement in _registration(*dataset)),
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def upgrade() -> None:
    """관광 데이터 등록."""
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
    for name, cap in (("lock_timeout", 5000), ("statement_timeout", 30000)):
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
    """관광 데이터 등록."""
    raise RuntimeError("481_travel_content is forward-only")
