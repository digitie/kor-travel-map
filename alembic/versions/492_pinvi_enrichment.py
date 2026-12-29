"""Pinvi 공개 장소 보강을 원천·관리자 재정의와 분리한다.

491로 내릴 때에는 전송을 중단하고 보강 표를 백업한다. 재승격 뒤 Pinvi에서 재전송한다.
"""

from typing import Final

from alembic import op

revision: str = "492_pinvi_enrichment"
down_revision: str = "491_generation_once_lookup_plans"
branch_labels = None
depends_on = None

_SCHEMA_OWNER: Final = "ktm_feature_schema_owner"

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
        '492_pinvi_enrichment'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

# 491의 공개 조회 정의를 고정한다. 내릴 때도 기존 뷰의 의존성과 권한을 유지한다.
_BASE: Final = """CREATE OR REPLACE VIEW feature.public_features AS
 SELECT core.feature_id,
    (core.feature_id)::text AS feature_uuid,
    core.kind,
    core.name,
    core.category,
    core.coord,
    core.coord_5179,
    core.coord_precision_digits,
    core.address,
    core.legal_dong_code,
    core.road_name_code,
    core.road_address_management_no,
    core.admin_dong_code,
    core.sido_code,
    core.sigungu_code,
    core.urls,
    core.marker_icon,
    core.marker_color,
    core.parent_feature_id,
    core.sibling_group_id,
    core.raw_refs,
    core.created_at,
    core.updated_at,
    core.row_revision,
    COALESCE(route_geom.geom, area.geom) AS geom,
    COALESCE(
        CASE core.kind
            WHEN 'place'::text THEN
            CASE
                WHEN (place.feature_id IS NULL) THEN NULL::jsonb
                ELSE jsonb_build_object('feature_id', core.feature_id, 'place_kind',
                    place.place_kind, 'phones', to_jsonb(place.phones), 'biz_number',
                    place.biz_number, 'license_date', to_jsonb(place.license_date),
                    'business_hours', place.business_hours, 'facility_info', place.facility_info,
                    'reviews_link', place.reviews_link, 'payload', place.payload)
            END
            WHEN 'event'::text THEN
            CASE
                WHEN (event.feature_id IS NULL) THEN NULL::jsonb
                ELSE jsonb_build_object('feature_id', core.feature_id, 'event_kind',
                    event.event_kind, 'starts_on', to_jsonb(event.starts_on), 'ends_on',
                    to_jsonb(event.ends_on), 'timezone', event.timezone, 'opening_hours',
                    event.opening_hours, 'venue_name', event.venue_name, 'tel', event.tel,
                    'content_id', event.content_id, 'content_type_id', event.content_type_id,
                    'area_code', event.area_code, 'sigungu_code', event.sigungu_code, 'payload',
                    event.payload)
            END
            WHEN 'notice'::text THEN
            CASE
                WHEN (notice.feature_id IS NULL) THEN NULL::jsonb
                ELSE jsonb_build_object('feature_id', core.feature_id, 'notice_type',
                    notice.notice_type, 'severity', notice.severity, 'valid_start_time',
                    to_jsonb(to_char((notice.valid_start_time AT TIME ZONE 'Asia/Seoul'::text),
                CASE
                    WHEN (((EXTRACT(microsecond FROM notice.valid_start_time))::bigint %
                        (1000000)::bigint) = 0) THEN 'YYYY-MM-DD"T"HH24:MI:SS"+09:00"'::text
                    ELSE 'YYYY-MM-DD"T"HH24:MI:SS.US"+09:00"'::text
                END)), 'valid_end_time', to_jsonb(to_char((notice.valid_end_time AT TIME ZONE
                    'Asia/Seoul'::text),
                CASE
                    WHEN (((EXTRACT(microsecond FROM notice.valid_end_time))::bigint %
                        (1000000)::bigint) = 0) THEN 'YYYY-MM-DD"T"HH24:MI:SS"+09:00"'::text
                    ELSE 'YYYY-MM-DD"T"HH24:MI:SS.US"+09:00"'::text
                END)), 'source_agency', notice.source_agency, 'officer_name', notice.officer_name,
                    'payload', notice.payload)
            END
            WHEN 'route'::text THEN
            CASE
                WHEN (route.feature_id IS NULL) THEN NULL::jsonb
                ELSE jsonb_build_object('feature_id', core.feature_id, 'route_type',
                    route.route_type, 'geometry_source', route.geometry_source, 'geometry_status',
                    route.geometry_status, 'total_distance_meters',
                    to_jsonb((route.total_distance_meters)::text), 'expected_duration_minutes',
                    route.expected_duration_minutes, 'difficulty', route.difficulty, 'begin_name',
                    route.begin_name, 'begin_address', route.begin_address, 'end_name',
                    route.end_name, 'end_address', route.end_address, 'payload', route.payload)
            END
            WHEN 'area'::text THEN
            CASE
                WHEN (area.feature_id IS NULL) THEN NULL::jsonb
                ELSE jsonb_build_object('feature_id', core.feature_id, 'area_kind',
                    area.area_kind, 'boundary_source', area.boundary_source, 'area_square_meters',
                    to_jsonb((area.area_square_meters)::text), 'regulation_scope',
                    area.regulation_scope, 'administrative_office', area.administrative_office,
                    'description', area.description, 'payload', area.payload)
            END
            ELSE NULL::jsonb
        END, '{}'::jsonb) AS detail
   FROM ((((((feature.features core
     LEFT JOIN feature.feature_places place ON ((place.feature_id = core.feature_id)))
     LEFT JOIN feature.feature_events event ON ((event.feature_id = core.feature_id)))
     LEFT JOIN feature.feature_notices notice ON ((notice.feature_id = core.feature_id)))
     LEFT JOIN feature.feature_routes route ON ((route.feature_id = core.feature_id)))
     LEFT JOIN feature.feature_route_geometries route_geom ON ((route_geom.feature_id =
         core.feature_id)))
     LEFT JOIN feature.feature_areas area ON ((area.feature_id = core.feature_id)))
  WHERE ((core.lifecycle_state = 'active'::text) AND (core.publication_state = 'published'::text)
      AND (core.quality_state = 'valid'::text))
"""


def upgrade() -> None:
    """수동 장소를 제외하고 공개 분류·상세·조회 판에만 보강을 적용한다."""
    bind = op.get_bind()
    bind.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
    for statement in _UPGRADE_STATEMENTS:
        bind.exec_driver_sql(statement)
    bind.exec_driver_sql("""
        CREATE TABLE feature.pinvi_enrichments (
          feature_id uuid PRIMARY KEY REFERENCES feature.features(feature_id) ON DELETE CASCADE,
          revision bigint NOT NULL CHECK (revision BETWEEN 1 AND 9007199254740991),
          category_code text,
          data jsonb CHECK (jsonb_typeof(data) = 'object'),
          CHECK (data IS NOT NULL OR category_code IS NULL)
        )
    """)
    bind.exec_driver_sql("""
        CREATE VIEW feature.pinvi_place_overlay AS
        SELECT e.feature_id, e.revision, e.data,
               CASE WHEN o.feature_id IS NULL THEN e.category_code END AS category_code
        FROM feature.pinvi_enrichments e
        LEFT JOIN ops.feature_overrides o ON o.feature_id = e.feature_id
          AND o.field_path = 'core.category' AND o.status = 'active'
    """)
    # 공개 뷰 전체를 보강 행과 조인하면 거리순 KNN의 LIMIT과 각 원천의
    # 선택적 색인이 무력해진다. 필요한 열만 결과 행의 기본키로 읽는다.
    overlay = (
        " FROM feature.pinvi_place_overlay pv"
        " WHERE pv.feature_id = core.feature_id AND core.kind = 'place')"
    )
    bind.exec_driver_sql(
        _BASE.replace(
            "core.category,",
            "COALESCE((SELECT pv.category_code"
            + overlay
            + ", core.category)::varchar AS category,",
        )
        .replace(
            "core.row_revision,",
            "core.row_revision + COALESCE((SELECT pv.revision" + overlay + ", 0) AS row_revision,",
        )
        .replace(
            " AS detail",
            " || COALESCE((SELECT jsonb_build_object('pinvi_enrichment', pv.data, "
            "'source_category_code', core.category)"
            + overlay[:-1]
            + " AND pv.data IS NOT NULL), '{}'::jsonb) AS detail",
        )
    )
    # 런타임에 생성자 정보가 있는 원장 조회 권한을 열지 않는다.
    bind.exec_driver_sql("""
        CREATE VIEW feature.pinvi_place_targets AS
        SELECT f.feature_id FROM feature.public_features f
        WHERE f.kind = 'place' AND NOT EXISTS (
          SELECT 1 FROM feature.feature_creation_origins origin WHERE origin.feature_id =
              f.feature_id
        )
    """)


def downgrade() -> None:
    """보강만 제거하고 공개 조회를 복구한다. 영수증은 남긴다."""
    bind = op.get_bind()
    bind.exec_driver_sql("DROP VIEW feature.pinvi_place_targets")
    bind.exec_driver_sql(_BASE)
    bind.exec_driver_sql("DROP VIEW feature.pinvi_place_overlay")
    bind.exec_driver_sql("DROP TABLE feature.pinvi_enrichments")
