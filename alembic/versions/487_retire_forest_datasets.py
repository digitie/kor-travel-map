"""kor-travel-forest로 옮긴 숲·산 자료의 등록을 끄고 남은 설정을 지운다.

Revision ID: 487_retire_forest_datasets
Revises: 486_mois_authority_identity

왜 필요한가. 숲·산 자료 18개는 kor-travel-forest가 싣고, 이 버전의 Map 코드에는 싣는 작업이 없다.
등록을 켜 둔 채로 두면 실행할 코드가 없는 작업이 카탈로그와 운영 화면에 남는다. 국립공원 문화자원
(``knps_cultural_resources``)은 계속 Map이 싣는다.

순서. 숲·산 장소와 원천 기록을 먼저 지운 뒤에 돌린다. 아래 가운데 하나라도 있으면 아무것도
바꾸지 않고 멈춘다.

- 대상 자료의 원천 항목이나 장소 식별값
- 대상 자료를 기다리거나 처리하는 작업
- 100대 명산 명단의 항목
- 대상 자료의 주제나 원천을 쓰는 다른 명단

무엇을 하는가.

1. 갱신 정책, 동기화 상태, 주소 검증 표식과 관측 범위, 공지 범위를 지운다. 작업이나 자료를 끈
   뒤에는 trigger가 이 표들의 쓰기를 막으므로 끄기 전에 지운다.
2. 작업과 자료의 등록을 끈다. **행은 지우지 않는다.** 수집 이력(``import_job_datasets``,
   ``feature_update_request_datasets``)이 외래 키로 가리킨다(402와 같은 까닭).
3. 아직 시작하지 않은 geo 재적재 계획에서 대상 자료만 담은 항목을 ``skipped``로 바꾼다. 문화자원
   항목은 자료를 고르는 실행 설정이 없어졌으므로 그 설정만 비운다.
4. 빈 100대 명산 명단과 그 주제, 원천, 규칙을 지운다.

되돌리기. ``alembic downgrade 486_mois_authority_identity``가 등록을 다시 켜고 **갱신 정책은 꺼진
행으로** 만든다. 이전 이미지로 돌아가도 수집은 멈춰 있다. 지운 명단과 동기화 상태는 되살리지
않는다. receipt head CHECK는 487을 허용한 채로 둔다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "487_retire_forest_datasets"
down_revision: str | Sequence[str] | None = "486_mois_authority_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: 산악기상과 산불위험 예보는 402가 이미 껐으므로 넣지 않는다.
_TARGET_DATASETS_SQL: Final[str] = """
SELECT target.provider_dataset_id
  FROM provider_sync.provider_datasets AS target
 WHERE (target.provider, target.dataset_key) IN (
    ('python-knps-api', 'knps_campgrounds'),
    ('python-knps-api', 'knps_geosites'),
    ('python-knps-api', 'knps_hazard_zones'),
    ('python-knps-api', 'knps_linear_facilities'),
    ('python-knps-api', 'knps_park_boundaries'),
    ('python-knps-api', 'knps_protected_areas'),
    ('python-knps-api', 'knps_restrooms'),
    ('python-knps-api', 'knps_shelters'),
    ('python-knps-api', 'knps_trails'),
    ('python-knps-api', 'knps_visitor_centers'),
    ('python-krforest-api', 'krforest_arboretums'),
    ('python-krforest-api', 'krforest_dulle_trails'),
    ('python-krforest-api', 'krforest_landslide_forecast_issues'),
    ('python-krforest-api', 'krforest_mountain_trails'),
    ('python-krforest-api', 'krforest_recreation_forests'),
    ('python-krforest-api', 'krforest_welfare'),
    ('python-krmount-api', 'krmount_points'),
    ('python-krmount-api', 'krmount_courses')
 )
"""

_COLLECTION_KEY: Final[str] = "forest-top-100"

#: 482와 같은 순서로 새 쓰기와 큐 member 선점을 막은 뒤 미완료 작업을 확인한다.
_LOCK_WRITE_PROTOCOL_SQL: Final[str] = "SELECT ops.lock_scoped_feature_write_protocol(true)"
_LOCK_MEMBER_TABLES_SQL: Final[str] = (
    "LOCK TABLE ops.import_job_datasets, ops.feature_update_request_datasets IN SHARE MODE"
)

_PREFLIGHT_SQL: Final[str] = f"""
DO $guard$
BEGIN
    IF EXISTS (SELECT 1 FROM provider_sync.source_entities AS entity
                WHERE entity.provider_dataset_id IN ({_TARGET_DATASETS_SQL}))
       OR EXISTS (SELECT 1 FROM provider_sync.provider_feature_identities AS identity
                   WHERE identity.provider_dataset_id IN ({_TARGET_DATASETS_SQL})) THEN
        RAISE EXCEPTION '487: forest places or source records remain, purge them first';
    END IF;
    IF EXISTS (SELECT 1 FROM ops.import_jobs AS job
                 JOIN ops.import_job_datasets AS member USING (job_id)
                WHERE job.status IN ('queued', 'running')
                  AND member.provider_dataset_id IN ({_TARGET_DATASETS_SQL}))
       OR EXISTS (SELECT 1 FROM ops.feature_update_request_datasets AS member
                    JOIN ops.feature_update_requests AS request USING (request_id)
                    JOIN ops.import_jobs AS job ON job.job_id = request.job_id
                   WHERE job.status IN ('queued', 'running')
                     AND member.provider_dataset_id IN ({_TARGET_DATASETS_SQL})) THEN
        RAISE EXCEPTION '487: unfinished forest job, drain first';
    END IF;
    IF EXISTS (SELECT 1 FROM feature.curation_items AS item
                 JOIN feature.curation_collections AS collection USING (collection_id)
                WHERE collection.collection_key = '{_COLLECTION_KEY}') THEN
        RAISE EXCEPTION '487: {_COLLECTION_KEY} still has items';
    END IF;
    IF EXISTS (SELECT 1 FROM feature.curation_collections AS collection
                 JOIN feature.curated_sources AS source USING (source_id)
                WHERE source.provider_dataset_id IN ({_TARGET_DATASETS_SQL})
                  AND collection.collection_key <> '{_COLLECTION_KEY}')
       OR EXISTS (SELECT 1 FROM feature.curation_collections AS collection
                    JOIN feature.curated_themes AS theme USING (theme_id)
                   WHERE theme.owner_provider_dataset_id IN ({_TARGET_DATASETS_SQL})
                     AND collection.collection_key <> '{_COLLECTION_KEY}') THEN
        RAISE EXCEPTION '487: another collection still uses a forest source or theme';
    END IF;
END
$guard$
"""

_DISABLE_OPERATIONS_SQL: Final[str] = f"""
UPDATE provider_sync.provider_dataset_operations AS operation
   SET is_enabled = false
 WHERE operation.provider_dataset_id IN ({_TARGET_DATASETS_SQL})
   AND operation.is_enabled
"""


def _delete_sql(table: str) -> str:
    return (
        f"DELETE FROM {table} AS row "
        f"WHERE row.provider_dataset_id IN ({_TARGET_DATASETS_SQL})"
    )


_SKIP_GEO_ITEMS_SQL: Final[str] = f"""
UPDATE ops.kor_travel_geo_release_items AS item
   SET state = 'skipped', state_reason = 'disabled', updated_at = now()
 WHERE item.state = 'pending'
   AND item.provider_dataset_ids <@ ARRAY({_TARGET_DATASETS_SQL})
"""

_CLEAR_CULTURAL_RUN_CONFIG_SQL: Final[str] = """
UPDATE ops.kor_travel_geo_release_items AS item
   SET run_config = NULL, updated_at = now()
 WHERE item.state = 'pending'
   AND item.operation_key = 'feature_place_knps_points_job'
   AND item.run_config IS NOT NULL
"""

#: 규칙은 주제와 원천이 지워질 때 함께 지우지 않으므로 명단 → 규칙 → 원천 → 주제 순서로 지운다.
_DELETE_COLLECTION_SQL: Final[tuple[str, ...]] = (
    f"DELETE FROM feature.curation_collections WHERE collection_key = '{_COLLECTION_KEY}'",
    f"""
DELETE FROM feature.curated_source_rules AS rule
 WHERE rule.owner_provider_dataset_id IN ({_TARGET_DATASETS_SQL})
""",
    f"""
DELETE FROM feature.curated_sources AS source
 WHERE source.provider_dataset_id IN ({_TARGET_DATASETS_SQL})
""",
    f"""
DELETE FROM feature.curated_themes AS theme
 WHERE theme.owner_provider_dataset_id IN ({_TARGET_DATASETS_SQL})
""",
)

_DEACTIVATE_DATASETS_SQL: Final[str] = f"""
UPDATE provider_sync.provider_datasets AS dataset
   SET is_active = false
 WHERE dataset.provider_dataset_id IN ({_TARGET_DATASETS_SQL})
   AND dataset.is_active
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
        '487_retire_forest_datasets'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _LOCK_WRITE_PROTOCOL_SQL,
    _LOCK_MEMBER_TABLES_SQL,
    _PREFLIGHT_SQL,
    _delete_sql("ops.provider_refresh_policies"),
    _delete_sql("provider_sync.provider_sync_state"),
    _delete_sql("ops.data_integrity_violations"),
    _delete_sql("ops.integrity_observation_scopes"),
    _delete_sql("provider_sync.notice_lifecycle_scopes"),
    _DISABLE_OPERATIONS_SQL,
    _SKIP_GEO_ITEMS_SQL,
    _CLEAR_CULTURAL_RUN_CONFIG_SQL,
    *_DELETE_COLLECTION_SQL,
    _DEACTIVATE_DATASETS_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

_DOWNGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    f"""
UPDATE provider_sync.provider_datasets AS dataset
   SET is_active = true
 WHERE dataset.provider_dataset_id IN ({_TARGET_DATASETS_SQL})
   AND NOT dataset.is_active
""",
    f"""
UPDATE provider_sync.provider_dataset_operations AS operation
   SET is_enabled = true
 WHERE operation.provider_dataset_id IN ({_TARGET_DATASETS_SQL})
   AND NOT operation.is_enabled
""",
    f"""
INSERT INTO ops.provider_refresh_policies (
    provider_dataset_id, source_kind, targeted_policy, enabled
)
SELECT dataset.provider_dataset_id, dataset.source_kind, 'allow_targeted', false
  FROM provider_sync.provider_datasets AS dataset
 WHERE dataset.provider_dataset_id IN ({_TARGET_DATASETS_SQL})
ON CONFLICT (provider_dataset_id) DO NOTHING
""",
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
    """등록과 남은 설정을 정리한 뒤 receipt head CHECK에 487을 더한다."""
    _run(_UPGRADE_STATEMENTS)


def downgrade() -> None:
    """등록을 다시 켜고 갱신 정책은 꺼진 채로 만든다."""
    _run(_DOWNGRADE_STATEMENTS)
