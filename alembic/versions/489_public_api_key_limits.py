"""외부에 발급한 공개 API 키에 권한, 만료, 호출 한도, 사용량을 더한다.

Revision ID: 489_public_api_key_limits
Revises: 488_common_admin_tables

왜 필요한가. 키의 저장과 확인을 kor-travel-common의 저장소로 바꾼다. 공용 저장소는 키마다 권한과
만료, 한도를 읽고, 호출 수를 키와 날짜, 경로별로 남긴다. SQL은 공용
``external_keys.store.public_api_key_upgrade_sql``의 결과를 옮겨 적은 것이다.

무엇을 하는가.

1. ``ops.public_api_keys``에 열 다섯 개와 CHECK 두 개를 더한다. 이미 발급한 키는 공개 읽기 권한이고
   만료와 한도가 없어 지금과 똑같이 쓸 수 있다.
2. ``ops.public_api_keys_counters``(마지막 사용과 지금 창의 호출 수)와
   ``ops.public_api_keys_usage``(날짜와 경로별 호출 수)를 만든다.

되돌리기. ``alembic downgrade 488_common_admin_tables``가 표 두 개와 열 다섯 개를 지운다. 만료나 한도,
사이트를 정해 발급한 사용 중인 키가 있으면 멈춘다. 옛 이미지는 그 조건을 모르기 때문이다. receipt
head CHECK는 489를 허용한 채로 둔다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "489_public_api_key_limits"
down_revision: str | Sequence[str] | None = "488_common_admin_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_KEYS_UP: Final[tuple[str, ...]] = (
    """
    ALTER TABLE ops.public_api_keys
      ADD COLUMN scopes text[] NOT NULL DEFAULT ARRAY['public:read'],
      ADD COLUMN expires_at timestamptz,
      ADD COLUMN per_minute integer,
      ADD COLUMN per_day integer,
      ADD COLUMN sites text[],
      ADD CONSTRAINT ck_public_api_keys_scopes CHECK (
        array_to_string(scopes, ',', '') ~ '^public:[a-z0-9:._-]{1,57}(,public:[a-z0-9:._-]{1,57})*$'),
      ADD CONSTRAINT ck_public_api_keys_limits CHECK (per_minute > 0 AND per_day > 0)
    """,
    """
    CREATE TABLE ops.public_api_keys_counters (
      key_id uuid PRIMARY KEY,
      last_used_at timestamptz NOT NULL,
      day date NOT NULL,
      day_count bigint NOT NULL,
      minute timestamptz NOT NULL,
      minute_count integer NOT NULL
    ) WITH (fillfactor = 50)
    """,
    """
    CREATE TABLE ops.public_api_keys_usage (
      key_id uuid NOT NULL,
      day date NOT NULL,
      operation text NOT NULL,
      requests bigint NOT NULL,
      limited bigint NOT NULL,
      PRIMARY KEY (key_id, day, operation)
    ) WITH (fillfactor = 80)
    """,
    """
    CREATE INDEX public_api_keys_usage_day_idx ON ops.public_api_keys_usage (day)
    """,
)

_KEYS_DOWN: Final[tuple[str, ...]] = (
    """
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM ops.public_api_keys WHERE state = 'active' AND (expires_at IS NOT NULL
          OR per_minute IS NOT NULL OR per_day IS NOT NULL OR cardinality(sites) > 0
          OR scopes <> ARRAY['public:read'])) THEN
        RAISE EXCEPTION '제한이 있는 키를 먼저 폐기하세요(만료된 키도)';
      END IF;
    END $$
    """,
    """
    DROP TABLE ops.public_api_keys_usage
    """,
    """
    DROP TABLE ops.public_api_keys_counters
    """,
    """
    ALTER TABLE ops.public_api_keys
      DROP CONSTRAINT ck_public_api_keys_limits, DROP CONSTRAINT ck_public_api_keys_scopes,
      DROP COLUMN sites, DROP COLUMN per_day, DROP COLUMN per_minute,
      DROP COLUMN expires_at, DROP COLUMN scopes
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
        '481_travel_content',
        '482_retire_transport_operations',
        '483_cluster_notice_points',
        '484_provider_credentials',
        '485_forest_overlap_pause',
        '486_mois_authority_identity',
        '487_retire_forest_datasets',
        '488_common_admin_tables',
        '489_public_api_key_limits'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *_KEYS_UP,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

_DOWNGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *_KEYS_DOWN,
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
    """키 표에 조건을 더하고 사용량 표 두 개를 만든다."""
    _run(_UPGRADE_STATEMENTS)


def downgrade() -> None:
    """조건이 걸린 키가 없을 때만 표와 열을 지운다."""
    _run(_DOWNGRADE_STATEMENTS)
