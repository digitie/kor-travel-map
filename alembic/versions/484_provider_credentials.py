"""관리 화면에서 저장한 외부 서비스 API 키와 그 변경 기록을 둘 표를 만든다.

Revision ID: 484_provider_credentials
Revises: 483_cluster_notice_points

- ``ops.provider_credentials``: 키마다 한 행이다. 값은 암호문만 두고, 화면에 보일 끝 네 글자를
  저장할 때 따로 남긴다. 행이 없으면 앱은 환경 설정의 값을 쓴다.
- ``ops.provider_credential_events``: 누가 언제 어느 키를 저장·삭제·재암호화했는지만 남긴다.
  값과 암호문은 싣지 않는다. runtime 역할은 고치거나 지우지 못한다.

기존 표는 receipt head CHECK 말고는 건드리지 않는다. 그 표는 비어 있거나 몇 행뿐이다.

되돌리기. 이 revision은 내릴 수 있다. ``alembic downgrade 483_cluster_notice_points``가 두 표를
지운다. 저장한 키는 함께 사라지고 앱은 환경 설정의 값으로 돌아간다. 표를 지우면 새 코드는 키를 읽지
못하므로 새 앱을 멈춘 뒤 내리고 이전 이미지를 띄운다. receipt head CHECK는 484를 허용한 채로 둔다.
484를 적은 receipt가 있어도 내리기가 막히지 않게 하려는 것이고, 허용 값이 하나 많은 것은 이전
이미지에 영향이 없다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "484_provider_credentials"
down_revision: str | Sequence[str] | None = "483_cluster_notice_points"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_DDL: Final[tuple[str, ...]] = (
    """
    CREATE TABLE ops.provider_credentials (
        name text NOT NULL,
        ciphertext text NOT NULL,
        hint text,
        updated_at timestamptz NOT NULL DEFAULT now(),
        updated_by text,
        CONSTRAINT pk_provider_credentials PRIMARY KEY (name),
        CONSTRAINT ck_provider_credentials_name
            CHECK (name ~ '^[a-z][a-z0-9_]{0,62}$'),
        CONSTRAINT ck_provider_credentials_ciphertext
            CHECK (char_length(ciphertext) BETWEEN 1 AND 8192),
        CONSTRAINT ck_provider_credentials_hint
            CHECK (hint IS NULL OR char_length(hint) BETWEEN 1 AND 4)
    )
    """,
    """
    CREATE TABLE ops.provider_credential_events (
        event_id uuid NOT NULL DEFAULT gen_random_uuid(),
        name text NOT NULL,
        action text NOT NULL,
        actor text,
        occurred_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT pk_provider_credential_events PRIMARY KEY (event_id),
        CONSTRAINT ck_provider_credential_events_action
            CHECK (action IN ('set', 'clear', 'rotate'))
    )
    """,
    """
    CREATE INDEX ix_provider_credential_events_occurred
        ON ops.provider_credential_events (occurred_at DESC)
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
        '484_provider_credentials'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *_DDL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

_DOWNGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    "DROP TABLE ops.provider_credential_events",
    "DROP TABLE ops.provider_credentials",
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
    for name, cap in (("lock_timeout", 5000), ("statement_timeout", 30000)):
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
    """표 둘을 만들고 receipt head CHECK에 484를 더한다."""
    _run(_UPGRADE_STATEMENTS)


def downgrade() -> None:
    """표 둘을 지운다. 저장한 키와 변경 기록도 함께 사라진다."""
    _run(_DOWNGRADE_STATEMENTS)
