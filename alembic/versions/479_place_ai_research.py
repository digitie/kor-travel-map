"""Pinvi 요청 장소만 조사한다. 원천 장소·사진과 독립된 저장소를 사용한다."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "479_place_ai_research"
down_revision: str | Sequence[str] | None = "478_lotte_hotel_brand_alias"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

# 삭제 뒤 같은 장소를 다시 요청해도 과거 If-Match가 일치하지 않게 한다.
_DDL: Final[tuple[str, ...]] = (
    "CREATE SEQUENCE feature.place_ai_revision",
    """
    CREATE TABLE feature.place_ai_research (
        feature_id uuid PRIMARY KEY REFERENCES feature.features(feature_id) ON DELETE CASCADE,
        revision bigint NOT NULL DEFAULT nextval('feature.place_ai_revision'),
        status text NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'running', 'completed', 'failed')),
        requested_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        completed_at timestamptz,
        available_at timestamptz NOT NULL DEFAULT now(),
        claim_id uuid,
        source_revision bigint,
        attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
        result jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(result) = 'object'),
        error_code text,
        CHECK ((status = 'running') = (claim_id IS NOT NULL))
    )
    """,
    "ALTER SEQUENCE feature.place_ai_revision OWNED BY feature.place_ai_research.revision",
    """CREATE INDEX ix_place_ai_due ON feature.place_ai_research (available_at, feature_id)
        WHERE status IN ('queued','running')""",
    """CREATE INDEX ix_place_ai_recent ON feature.place_ai_research
        (updated_at DESC, feature_id)""",
    """
    CREATE TABLE feature.place_ai_photos (
        feature_id uuid NOT NULL REFERENCES feature.place_ai_research(feature_id) ON DELETE CASCADE,
        photo_id uuid NOT NULL,
        position smallint NOT NULL CHECK (position BETWEEN 0 AND 4),
        source_url text NOT NULL,
        caption text,
        content_type text NOT NULL CHECK (content_type IN ('image/jpeg','image/png','image/webp')),
        content bytea NOT NULL CHECK (octet_length(content) BETWEEN 1 AND 5242880),
        PRIMARY KEY (feature_id, photo_id),
        UNIQUE (feature_id, position),
        -- 수동 장소 삭제 복구 기록은 feature.features를 직접 참조하는 행만 수집한다.
        CONSTRAINT fk_place_ai_photos_feature FOREIGN KEY (feature_id)
            REFERENCES feature.features(feature_id) ON DELETE CASCADE
    )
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
        '479_place_ai_research'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *_DDL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def upgrade() -> None:
    """장소 조사 큐와 사진 저장소를 만들고 허용 이력에 479를 추가한다."""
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
    for name, cap in (("lock_timeout", 1000), ("statement_timeout", 30000)):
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
    """관리자가 편집한 결과와 사진을 보존한다."""
    raise RuntimeError("479_place_ai_research is forward-only")
