"""장소 보조 자료 표를 만들고 새 장소·행사 자료 여섯 개를 등록한다.

Revision ID: 493_place_supplements
Revises: 492_pinvi_enrichment

다른 기관의 자료를 새 장소로 만들지 않고 이미 있는 장소에 붙인다. 원천이 소유하는 장소 값은 건드리지
않는 별도 표다. 못 붙인 행도 까닭과 함께 남긴다. 붙이는 규칙은 ``core.place_supplement``,
자료 목록은 ``core.place_supplement_catalog``에 있다.

- ``feature_ids``는 같은 곳이 원천마다 따로 실린 장소를 모두 가리킨다. 떨어져 여럿이면
  붙이지 않는다.
- ``feature.features`` 외래 키는 두지 않는다(관광사진 표와 같다). 숨긴 장소의 행은 공개 조회가 보지
  않고 다음 갱신이 바로잡는다.
- 등록하는 자료는 민속·등록·시도 지정 국가유산, 관광안내소, 온천, 향토문화유산, 공중화장실,
  공연·전시 일정이다.
- 채우는 것은 Dagster 작업이고 일정은 모두 꺼진 채로 배포한다.

번호는 머지 순서대로 다시 맞춘다. 맞출 것은 파일 이름, ``revision``, ``down_revision``, 영수증
CHECK 목록이다.

원천에서 다시 받으면 채워지는 값이라 내리면 표를 지운다. 등록한 자료는 이미 실은 장소가 가리킬 수
있어 지우지 않고 끄기만 한다. 다시 올리면 켠다. 영수증 CHECK 목록은 남긴다.
"""

from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "493_place_supplements"
down_revision: str = "492_pinvi_enrichment"
branch_labels = None
depends_on = None

_SCHEMA_OWNER: Final = "ktm_feature_schema_owner"

_CREATE_TABLE_SQL: Final[str] = """
CREATE TABLE feature.place_supplements (
    dataset_key text NOT NULL,
    source_key text NOT NULL,
    title text NOT NULL,
    state text NOT NULL,
    feature_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    match_evidence jsonb NOT NULL,
    payload jsonb NOT NULL,
    reference_date date,
    source_url text,
    is_ready boolean DEFAULT true NOT NULL,
    geom x_extension.geometry(MultiPolygon, 4326),
    refreshed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pk_place_supplements PRIMARY KEY (dataset_key, source_key),
    CONSTRAINT ck_place_supplements_state CHECK (
        state IN ('attached', 'ambiguous', 'unattached')
        AND (state = 'attached') = (cardinality(feature_ids) > 0)
    ),
    CONSTRAINT ck_place_supplements_payload CHECK (
        jsonb_typeof(payload) = 'object' AND jsonb_typeof(match_evidence) = 'object'
    ),
    CONSTRAINT ck_place_supplements_url CHECK (source_url IS NULL OR source_url ~ '^https?://')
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
        '489_public_api_key_limits',
        '490_place_reference_ownership',
        '491_generation_once_lookup_plans',
        '492_pinvi_enrichment',
        '493_place_supplements'
    ))
"""

_DATASETS: Final[tuple[tuple[str, str, str, str, str], ...]] = (
    (
        "python-krheritage-api",
        "krheritage_extended_heritages",
        "국가유산(민속·등록·시도 지정)",
        "openapi",
        "feature_place_krheritage_extended_heritages_job",
    ),
    (
        "data.go.kr-standard",
        "datagokr_tourist_information_centers",
        "전국관광안내소표준데이터",
        "filedata",
        "feature_place_standard_tourist_information_centers_job",
    ),
    (
        "data.go.kr-standard",
        "datagokr_hot_springs",
        "전국온천표준데이터",
        "filedata",
        "feature_place_standard_hot_springs_job",
    ),
    (
        "data.go.kr-standard",
        "datagokr_local_heritages",
        "전국향토문화유적표준데이터",
        "filedata",
        "feature_place_standard_local_heritages_job",
    ),
    (
        "python-mois-api",
        "mois_public_restrooms",
        "공중화장실정보",
        "filedata",
        "feature_place_mois_public_restrooms_job",
    ),
    (
        "python-mcst-api",
        "mcst_culture_events",
        "한눈에보는문화정보 공연·전시",
        "openapi",
        "feature_event_mcst_culture_events_job",
    ),
)


def _registration(provider: str, key: str, name: str, source: str, job: str) -> tuple[str, ...]:
    """고정 목록만 등록한다. 다시 올릴 때는 꺼 둔 등록을 켠다."""
    kind = job.split("_")[1]
    where = f"provider = '{provider}' AND dataset_key = '{key}'"
    return (
        f"""INSERT INTO provider_sync.provider_datasets
        (provider, dataset_key, display_name, source_kind, is_active, capabilities)
        VALUES ('{provider}', '{key}', '{name}', '{source}', true,
        '{{"produces": ["{kind}"], "extensions": {{}}, "schema_version": 1}}'::jsonb)
        ON CONFLICT (provider, dataset_key) DO UPDATE SET is_active = true""",
        f"""INSERT INTO provider_sync.provider_dataset_operations
        (provider_dataset_id, operation_key, operation_kind, is_enabled, config)
        SELECT provider_dataset_id, '{job}', 'refresh', true, '{{}}'::jsonb
        FROM provider_sync.provider_datasets WHERE {where}
        ON CONFLICT (provider_dataset_id, operation_key, operation_kind)
        DO UPDATE SET is_enabled = true""",
        f"""INSERT INTO provider_sync.provider_dataset_operation_scopes
        (provider_dataset_id, sync_scope, operation_key, operation_kind)
        SELECT provider_dataset_id, 'dataset_wide', '{job}', 'refresh'
        FROM provider_sync.provider_datasets WHERE {where}
        ON CONFLICT DO NOTHING""",
    )


_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _CREATE_TABLE_SQL,
    "CREATE INDEX ix_place_supplements_features "
    "ON feature.place_supplements USING gin (feature_ids)",
    "CREATE INDEX ix_place_supplements_state "
    "ON feature.place_supplements (dataset_key, state, source_key)",
    *(statement for dataset in _DATASETS for statement in _registration(*dataset)),
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def _run(statements: tuple[str, ...]) -> None:
    """잠금과 실행 시간에 상한을 두고 돌린 뒤 원래 값으로 돌려놓는다."""
    bind = op.get_bind()
    settings = {
        str(name): str(value)
        for name, value in bind.execute(
            text(
                "SELECT name, setting FROM pg_settings "
                "WHERE name IN ('lock_timeout', 'statement_timeout')"
            )
        ).all()
    }
    set_config = text("SELECT set_config(:name, :value, true)")
    for name, cap in (("lock_timeout", 1000), ("statement_timeout", 30000)):
        prior = int(settings[name])
        bind.execute(set_config, {"name": name, "value": str(min(prior, cap) if prior else cap)})
    for statement in statements:
        bind.exec_driver_sql(statement)
    for name, value in settings.items():
        bind.execute(set_config, {"name": name, "value": value})


def upgrade() -> None:
    """새 표와 색인을 만들고 자료를 등록한다."""
    _run(_UPGRADE_STATEMENTS)


def downgrade() -> None:
    """보조 자료 표를 지우고 등록한 자료를 끈다."""
    keys = ", ".join(f"'{key}'" for _, key, *_ in _DATASETS)
    _run(
        (
            "SET ROLE " + _SCHEMA_OWNER,
            "DROP TABLE feature.place_supplements",
            f"""UPDATE provider_sync.provider_dataset_operations AS operation
            SET is_enabled = false FROM provider_sync.provider_datasets AS dataset
            WHERE operation.provider_dataset_id = dataset.provider_dataset_id
              AND dataset.dataset_key IN ({keys})""",
            f"UPDATE provider_sync.provider_datasets SET is_active = false "
            f"WHERE dataset_key IN ({keys})",
        )
    )
