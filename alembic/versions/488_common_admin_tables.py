"""외부 서비스 키와 수집 주기의 표를 공용 모양으로 바꾸고 수집 부하 표를 더한다.

Revision ID: 488_common_admin_tables
Revises: 487_retire_forest_datasets

왜 필요한가. Map의 자체 코드 대신 kor-travel-common의 저장소와 화면을 쓴다. 공용 코드는 열 이름과
모양이 정해진 표를 읽는다.

무엇을 하는가.

1. ``ops.provider_credentials``: ``name``을 ``key``로 바꾸고 길이와 CHECK를 공용 선언에 맞춘다.
   **암호문은 건드리지 않는다.** 암호문이 아닌 값이 있으면 새 CHECK에 걸려 아무것도 바뀌지 않는다.
2. ``ops.dagster_schedule_settings``: 관리 화면에서 바꾼 수집 주기를 둔다.
   ``ops.dagster_schedule_overrides``의 cron을 모두 옮기고 옛 표를 지운다. 바꿀 때의 코드 기본값은
   남아 있지 않으므로 ``base_cron``에는 저장된 cron을 넣는다.
3. ``ops.collection_run_load``, ``ops.collection_run_load_watch``: 수집 실행마다 쓴 자원을 둔다.

되돌리기. ``alembic downgrade 487_retire_forest_datasets``가 두 표를 옛 모양으로 되돌린다. 저장한
키와 주기는 그대로 돌아가고 부하 기록만 사라진다. 옛 이미지와 새 이미지는 서로의 표를 읽지 못하므로
함께 띄우지 않는다. receipt head CHECK는 488을 허용한 채로 둔다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "488_common_admin_tables"
down_revision: str | Sequence[str] | None = "487_retire_forest_datasets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_CREDENTIALS_UP: Final[tuple[str, ...]] = (
    "ALTER TABLE ops.provider_credentials RENAME COLUMN name TO key",
    # PostgreSQL 18은 NOT NULL에도 이름을 붙인다.
    """
    ALTER TABLE ops.provider_credentials
        RENAME CONSTRAINT provider_credentials_name_not_null TO provider_credentials_key_not_null
    """,
    """
    ALTER TABLE ops.provider_credentials
        DROP CONSTRAINT ck_provider_credentials_name,
        DROP CONSTRAINT ck_provider_credentials_ciphertext,
        DROP CONSTRAINT ck_provider_credentials_hint,
        ALTER COLUMN key TYPE varchar(64),
        ALTER COLUMN hint TYPE varchar(8),
        ALTER COLUMN updated_at DROP DEFAULT,
        ALTER COLUMN updated_by TYPE varchar(200) USING left(updated_by, 200),
        ADD CONSTRAINT ck_provider_credentials_ciphertext CHECK (ciphertext LIKE 'gAAAAA%')
    """,
)

_CREDENTIALS_DOWN: Final[tuple[str, ...]] = (
    """
    ALTER TABLE ops.provider_credentials
        DROP CONSTRAINT ck_provider_credentials_ciphertext,
        ALTER COLUMN key TYPE text,
        ALTER COLUMN hint TYPE text,
        ALTER COLUMN updated_at SET DEFAULT now(),
        ALTER COLUMN updated_by TYPE text
    """,
    "ALTER TABLE ops.provider_credentials RENAME COLUMN key TO name",
    """
    ALTER TABLE ops.provider_credentials
        RENAME CONSTRAINT provider_credentials_key_not_null TO provider_credentials_name_not_null
    """,
    """
    ALTER TABLE ops.provider_credentials
        ADD CONSTRAINT ck_provider_credentials_name CHECK (name ~ '^[a-z][a-z0-9_]{0,62}$'),
        ADD CONSTRAINT ck_provider_credentials_ciphertext
            CHECK (char_length(ciphertext) BETWEEN 1 AND 8192),
        ADD CONSTRAINT ck_provider_credentials_hint
            CHECK (hint IS NULL OR char_length(hint) BETWEEN 1 AND 4)
    """,
)

#: 화면이 바뀐 것을 바로 알게 하는 trigger(475). 표를 바꿔도 같은 topic을 쓴다.
_LIVE_EVENT_SQL: Final[str] = """
CREATE TRIGGER trg_{table}_ops_live_event
    AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE ON ops.{table}
    FOR EACH STATEMENT EXECUTE FUNCTION ops.emit_ops_live_topic_event('dagster_schedules')
"""

_SCHEDULES_UP: Final[tuple[str, ...]] = (
    """
    CREATE TABLE ops.dagster_schedule_settings (
        schedule_name varchar(200) NOT NULL,
        cron varchar(120),
        base_cron varchar(500) NOT NULL,
        revision integer NOT NULL,
        applied_cron varchar(500),
        applied_revision integer,
        applied_at timestamptz,
        updated_at timestamptz NOT NULL DEFAULT now(),
        updated_by varchar(200) NOT NULL,
        reason varchar(500) NOT NULL,
        CONSTRAINT pk_dagster_schedule_settings PRIMARY KEY (schedule_name),
        CONSTRAINT ck_dagster_schedule_settings_revision CHECK (revision >= 1),
        CONSTRAINT ck_dagster_schedule_settings_applied_revision
            CHECK (applied_revision IS NULL OR applied_revision <= revision),
        CONSTRAINT ck_dagster_schedule_settings_applied_shape
            CHECK ((applied_revision IS NULL) = (applied_at IS NULL)
                   AND (applied_revision IS NULL) = (applied_cron IS NULL))
    )
    """,
    """
    INSERT INTO ops.dagster_schedule_settings (
        schedule_name, cron, base_cron, revision, updated_at, updated_by, reason
    )
    SELECT schedule_name, cron_schedule, cron_schedule, 1, updated_at,
           coalesce(nullif(left(updated_by, 200), ''), 'migration'),
           coalesce(nullif(left(reason, 500), ''), '이전 설정에서 옮김')
      FROM ops.dagster_schedule_overrides
    """,
    "DROP TABLE ops.dagster_schedule_overrides",
    _LIVE_EVENT_SQL.format(table="dagster_schedule_settings"),
)

_SCHEDULES_DOWN: Final[tuple[str, ...]] = (
    """
    CREATE TABLE ops.dagster_schedule_overrides (
        schedule_name text NOT NULL,
        cron_schedule text NOT NULL,
        reason text,
        updated_by text,
        updated_at timestamptz NOT NULL DEFAULT now(),
        metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
        CONSTRAINT pk_dagster_schedule_overrides PRIMARY KEY (schedule_name),
        CONSTRAINT ck_dagster_schedule_overrides_ck_dagster_schedule_overr_886e
            CHECK (btrim(cron_schedule) <> ''),
        CONSTRAINT ck_dagster_schedule_overrides_ck_dagster_schedule_overr_ac19
            CHECK (jsonb_typeof(metadata) = 'object'),
        CONSTRAINT ck_dagster_schedule_overrides_ck_dagster_schedule_overr_c709
            CHECK (btrim(schedule_name) <> '')
    )
    """,
    """
    INSERT INTO ops.dagster_schedule_overrides (
        schedule_name, cron_schedule, reason, updated_by, updated_at
    )
    SELECT schedule_name, cron, reason, updated_by, updated_at
      FROM ops.dagster_schedule_settings
     WHERE cron IS NOT NULL
    """,
    "DROP TABLE ops.dagster_schedule_settings",
    _LIVE_EVENT_SQL.format(table="dagster_schedule_overrides"),
)

_LOADS_UP: Final[tuple[str, ...]] = (
    """
    CREATE TABLE ops.collection_run_load (
        run_id varchar(36) NOT NULL,
        job_name varchar(200) NOT NULL,
        started_at timestamptz NOT NULL,
        sampled_at timestamptz NOT NULL,
        finished boolean NOT NULL,
        samples integer NOT NULL,
        cpu_seconds double precision NOT NULL,
        peak_rss_bytes bigint NOT NULL,
        read_bytes bigint NOT NULL,
        write_bytes bigint NOT NULL,
        db_active_seconds double precision NOT NULL,
        db_lock_seconds double precision NOT NULL,
        db_read_bytes bigint NOT NULL,
        db_wal_bytes bigint NOT NULL,
        now_cpu_cores double precision NOT NULL,
        now_rss_bytes bigint NOT NULL,
        now_read_per_second double precision NOT NULL,
        now_write_per_second double precision NOT NULL,
        now_db_sessions integer NOT NULL,
        now_db_active integer NOT NULL,
        now_db_waiting integer NOT NULL,
        CONSTRAINT pk_collection_run_load PRIMARY KEY (run_id)
    )
    """,
    "CREATE INDEX collection_run_load_job_idx ON ops.collection_run_load (job_name, started_at)",
    "CREATE INDEX collection_run_load_started_idx ON ops.collection_run_load (started_at)",
    """
    CREATE TABLE ops.collection_run_load_watch (
        id smallint NOT NULL,
        until timestamptz NOT NULL,
        CONSTRAINT pk_collection_run_load_watch PRIMARY KEY (id),
        CONSTRAINT ck_collection_run_load_watch_one_row CHECK (id = 1)
    )
    """,
)

_LOADS_DOWN: Final[tuple[str, ...]] = (
    "DROP TABLE ops.collection_run_load_watch",
    "DROP TABLE ops.collection_run_load",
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
        '488_common_admin_tables'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *_CREDENTIALS_UP,
    *_SCHEDULES_UP,
    *_LOADS_UP,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

_DOWNGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *_LOADS_DOWN,
    *_SCHEDULES_DOWN,
    *_CREDENTIALS_DOWN,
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
    """키와 주기의 표를 공용 모양으로 바꾸고 부하 표를 더한다."""
    _run(_UPGRADE_STATEMENTS)


def downgrade() -> None:
    """키와 주기의 표를 옛 모양으로 되돌리고 부하 표를 지운다."""
    _run(_DOWNGRADE_STATEMENTS)
