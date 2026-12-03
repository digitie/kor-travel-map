"""전국도시공원·농어촌체험휴양마을 표준데이터를 provider 카탈로그에 넣는다(ADR-132).

Revision ID: 464_park_village_datasets
Revises: 463_place_wikipedia_matches

왜 필요한가. 공공데이터포털 전국 표준데이터 둘 — 도시공원(15012890, 지자체 지정·고시 공원 1만 8천)과
농어촌체험휴양마을(15013113, 1,261)을 포털 공개 파일(서비스키 불필요)로 받아 place Feature로
싣는다. **실행 가능 집합의 정본은 DB 카탈로그다**(T-VN-33, ADR-088): 코드에 handler만 두면 큐와
``POST /ops/pipeline/requests``가 그 dataset을 모른다. 그래서 dataset·operation·scope 행을 여기서
넣는다(439 전통시장과 같은 모양).

무엇을 하는가(실행 순서 = ``_UPGRADE_STATEMENTS``)
--------------------------------------------------

1. ``data.go.kr-standard`` / ``datagokr_city_parks``·``datagokr_rural_experience_villages`` dataset
   (``standard``, 활성).
2. dataset마다 ``refresh`` operation(= Dagster job 이름)과 fixture ``preview`` operation,
   ``dataset_wide`` operation scope.
3. receipt head CHECK에 이 revision을 더한다.

막는 것(preflight): 같은 dataset이 하나라도 이미 있으면(일부만 적용된 DB) 아무것도 바꾸지 않고
중단한다.

forward-only. downgrade는 두지 않는다(ADR-021).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

# ruff: noqa: E501

revision: str = "464_park_village_datasets"
down_revision: str | Sequence[str] | None = "463_place_wikipedia_matches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: migration은 import 시점 앱 코드에 기대지 않으므로 값을 여기 둔다
#: (``kortravelmap.providers.standard_data.DATASET_KEY_CITY_PARKS``·
#: ``DATASET_KEY_RURAL_EXPERIENCE_VILLAGES``·``feature_operation_registry``와 같은 값).
PROVIDER: Final[str] = "data.go.kr-standard"
DATASETS: Final[tuple[tuple[str, str, str], ...]] = (
    (
        "datagokr_city_parks",
        "전국도시공원정보표준데이터",
        "feature_place_standard_city_parks_job",
    ),
    (
        "datagokr_rural_experience_villages",
        "전국농어촌체험휴양마을표준데이터",
        "feature_place_standard_rural_experience_villages_job",
    ),
)


def _dataset_sql(dataset_key: str) -> str:
    return f"""
SELECT dataset.provider_dataset_id
  FROM provider_sync.provider_datasets AS dataset
 WHERE dataset.provider = '{PROVIDER}' AND dataset.dataset_key = '{dataset_key}'
"""


def _insert_dataset_sql(dataset_key: str, display_name: str) -> str:
    return (
        "INSERT INTO provider_sync.provider_datasets (provider, dataset_key, display_name, source_kind, is_active, capabilities) VALUES "
        f"('{PROVIDER}', '{dataset_key}', '{display_name}', 'standard', true, "
        '\'{"produces": ["place"], "extensions": {}, "schema_version": 1}\'::jsonb)'
    )


def _insert_operations_sql(dataset_key: str, operation_key: str) -> str:
    dataset = _dataset_sql(dataset_key)
    return f"""
INSERT INTO provider_sync.provider_dataset_operations (provider_dataset_id, operation_key, operation_kind, is_enabled, config)
SELECT dataset.provider_dataset_id, '{operation_key}', 'refresh', true, '{{}}'::jsonb
  FROM ({dataset}) AS dataset
UNION ALL
SELECT dataset.provider_dataset_id, '{operation_key}.preview', 'preview', true, '{{"handler": "fixture"}}'::jsonb
  FROM ({dataset}) AS dataset
"""


def _insert_operation_scopes_sql(dataset_key: str, operation_key: str) -> str:
    return f"""
INSERT INTO provider_sync.provider_dataset_operation_scopes (provider_dataset_id, sync_scope, operation_key, operation_kind)
SELECT dataset.provider_dataset_id, 'dataset_wide', '{operation_key}', 'refresh'
  FROM ({_dataset_sql(dataset_key)}) AS dataset
"""


#: receipt head 값 열거 CHECK — graph의 **모든** revision(401과 같은 계약).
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
        '464_park_village_datasets'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *(
        statement
        for dataset_key, display_name, operation_key in DATASETS
        for statement in (
            _insert_dataset_sql(dataset_key, display_name),
            _insert_operations_sql(dataset_key, operation_key),
            _insert_operation_scopes_sql(dataset_key, operation_key),
        )
    ),
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def upgrade() -> None:
    """도시공원·체험마을 dataset·operation·scope를 넣고 receipt head를 허용한다."""
    bind = op.get_bind()
    for dataset_key, _display_name, _operation_key in DATASETS:
        existing = bind.execute(text(_dataset_sql(dataset_key))).first()
        if existing is not None:
            raise RuntimeError(
                f"464_park_village_datasets: {PROVIDER}/{dataset_key}가 이미 있다 "
                f"(provider_dataset_id={existing[0]}) — 일부만 적용된 DB다. 사람이 확인한 뒤 다시 돌린다."
            )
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
    raise RuntimeError("464_park_village_datasets is forward-only")
