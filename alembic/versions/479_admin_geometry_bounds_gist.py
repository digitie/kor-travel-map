"""관리자 지도 route/area 후보용 부분 GiST — ``feature_cluster_points.geom_bounds``(MA).

Revision ID: 479_admin_geometry_bounds_gist
Revises: 478_lotte_hotel_brand_alias

왜 필요한가(prod n150 읽기 전용, 2026-12-12 delta 창 1.03 h). ``kor_travel_map`` 실행 시간 1위가
관리자 지도 시도 집계였다 — 179회·1,720 ms/call(최대 25.9 s)·창 실행의 29%. 계획(prod
``EXPLAIN``)은 route geometry 표 전체(179 MB, 7만 2천 행)를 훑으며 행마다 ``ST_Intersects``와
``ST_PointOnSurface( ST_Intersection(geom, bbox))``를 계산했다. subtype 두 표의
GiST(``idx_feature_route_geometries_geom_gist``· ``idx_feature_areas_geom_gist``)는 공개 부분
색인(``WHERE public_ready``)이라 비공개까지 보는 관리자 bbox는 그것을 탈 수 없다. 관리자 지도 기본
kind가 ``notice``여도 같은 일을 다 한 뒤 kind로 버렸다.

무엇을 하는가. ``feature.feature_cluster_points``(455, Feature당 한 행, trigger가 같은
transaction에서 맞춘다)의 정확 범위 사각형 ``geom_bounds``에 **관리자 부분 GiST**를 둔다.

    CREATE INDEX idx_feature_cluster_points_admin_bounds_gist
        ON feature.feature_cluster_points USING gist (geom_bounds)
        WHERE kind IN ('route', 'area')

공개 색인(``idx_feature_cluster_points_bounds_gist``, ``public AND kind IN (…)``)은 그대로 둔다 —
공개 집계는 공개 행(prod route 1만 5천)만 읽어야 하고 그 계획을 바꾸지 않는다. 관리자 읽기
(``admin_feature_repo``)는 이 색인으로 bbox와 범위가 겹치는 route/area만 고르고, 범위가 bbox
안이면 저장된 대표점(``marker_point``)을 쓰며 bbox 변을 가로지르는 몇 건에만 정본 geometry로
교차를 계산한다.

쓰기 영향. 색인 항목은 route/area 행(prod 7만 3천)에만 생긴다. ``feature_cluster_points`` 행이
non-HOT으로 바뀔 때(공개 3축·지역 코드·좌표·geometry 범위 변경) 항목 하나가 더 쓰인다 — 그 행들은
이미 공개 GiST·PK 항목을 함께 쓴다. 크기는 공개 색인(prod 4 MB, 1만 5천 행)의 약 5배로 본다.

잠금·시간. ``CREATE INDEX``는 표에 ``SHARE``를 잡아 쓰기만 막는다(읽기는 그대로). 7만 3천 행
GiST라 n150에서 수 초다. ``CONCURRENTLY``는 쓰지 않는다(이 저장소 migration은 한 transaction —
469와 같다). 운영 migration은 Manager one-shot이 writer drain 뒤에 돌린다. ``lock_timeout``
5초·문장 상한 5분(469와 같은 근거).

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다 —
RESET ROLE 금지). forward-only. """

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "479_admin_geometry_bounds_gist"
down_revision: str | Sequence[str] | None = "478_lotte_hotel_brand_alias"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

INDEX_NAME: Final[str] = "idx_feature_cluster_points_admin_bounds_gist"

_CREATE_INDEX_SQL: Final[str] = (
    f"CREATE INDEX {INDEX_NAME} ON feature.feature_cluster_points "
    "USING gist (geom_bounds) WHERE kind IN ('route', 'area')"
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
        '479_admin_geometry_bounds_gist'
    ))
"""

#: 실행 순서대로의 upgrade 문장. 창은 소유자 롤로 열고 같은 롤로 끝난다(469와 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _CREATE_INDEX_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 300000


def upgrade() -> None:
    """관리자 부분 GiST를 만들고 receipt CHECK에 479을 더한다."""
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

    def cap(name: str, limit: int) -> None:
        prior = int(settings[name])
        bind.execute(
            text("SELECT set_config(:name,:value,true)"),
            {"name": name, "value": str(min(prior, limit) if prior else limit)},
        )

    cap("statement_timeout", _STATEMENT_TIMEOUT_CAP_MS)
    cap("lock_timeout", _LOCK_TIMEOUT_MS)
    for statement in _UPGRADE_STATEMENTS:
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def downgrade() -> None:
    """되돌리지 않는다 — 색인은 forward revision으로만 지운다."""
    raise RuntimeError(
        "479_admin_geometry_bounds_gist is forward-only: 색인은 forward revision으로만 지운다."
    )
