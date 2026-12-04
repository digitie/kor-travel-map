"""MCST 테마 붙임 apply 워터마크 표 — F1 면제 경계를 판정 행에서 떼어 낸다(T-F1-APPLY-WATERMARK).

Revision ID: 473_theme_attach_watermark
Revises: 472_dedup_proximity_rule

왜 필요한가(#1620 적대 리뷰, 정확성). F1(고아 source entity)은 MCST 테마 붙임(ADR-121)
apply가 link를 약속하지 않은 entity를 면제한다. 그 면제 경계는 지금 "그 dataset 판정 행의 최신
``decided_at``"이다 — 판정 행에 얹혀 있어 판정을 지우는 모든 경로(빈 snapshot override·운영자
정리)가 경계를 함께 지우고, 그 dataset의 옛 ambiguous·unresolved·부재 entity가 F1 ERROR로 돌아와
batch 게이트를 막는다. #1620은 손실 가드로 그 경로를 막았을 뿐이다.

무엇을 하는가.

- ``provider_sync.theme_attach_watermarks``(dataset당 한 행): ``last_applied_at`` — 마지막으로
  **commit된** apply가 그 dataset에서 본 entity 관측 시각의 상한. apply가 같은 transaction에서
  갱신한다(``infra.theme_attach_repo``). 값은 ``source_entities.last_seen_at``과 같은 시계(적재 관측
  시각 = 앱 시계)다 — apply 시점 그 dataset entity 전체의 최대 ``last_seen_at``(entity가 없으면
  ``now()``). 판정 행과 따로 있어 판정이 지워져도 남는다. FK는 dataset 삭제에 따라 지운다(CASCADE).
- backfill: 판정이 있는 dataset마다 판정의 최신 ``decided_at``을 그대로 옮긴다 — 배포 직후 F1 결과가
  종전과 같다(경계가 같은 값).
- receipt head CHECK에 473을 더한다.

F1 SQL(``infra.consistency``)은 이 표를 경계로 읽는다 — 코드와 같이 배포한다. 옛 코드가 이 revision
위에서 돌아도 표를 읽지 않을 뿐 결과는 같다(backfill).

잠금·시간. 새 표를 만들고(FK가 ``provider_datasets``에 ``SHARE ROW EXCLUSIVE``를 잠깐 잡는다 — 작은
catalog 표) 판정 표를 한 번 집계한다(prod 수천 행). receipt 표 CHECK 교체는 ``ACCESS EXCLUSIVE``다.
``lock_timeout`` 5초(472와 같은 근거), 문장 상한 30초.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다 — RESET
ROLE 금지). forward-only — 되돌릴 일이 생기면 forward revision이 표를 지운다(F1은 그 전에 판정
경계로 되돌린다)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "473_theme_attach_watermark"
down_revision: str | Sequence[str] | None = "472_dedup_proximity_rule"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_CREATE_WATERMARKS_SQL: Final[str] = """
CREATE TABLE provider_sync.theme_attach_watermarks (
    provider_dataset_id bigint NOT NULL,
    last_applied_at timestamp with time zone NOT NULL,
    CONSTRAINT pk_theme_attach_watermarks PRIMARY KEY (provider_dataset_id),
    CONSTRAINT fk_theme_attach_watermarks_provider_datasets
        FOREIGN KEY (provider_dataset_id)
        REFERENCES provider_sync.provider_datasets (provider_dataset_id) ON DELETE CASCADE
)
"""

#: 종전 경계(판정의 최신 ``decided_at``)를 그대로 옮긴다 — 배포 직후 F1이 바뀌지 않는다.
_BACKFILL_SQL: Final[str] = """
INSERT INTO provider_sync.theme_attach_watermarks (provider_dataset_id, last_applied_at)
SELECT provider_dataset_id, max(decided_at)
  FROM provider_sync.theme_attach_decisions
 GROUP BY provider_dataset_id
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
        '473_theme_attach_watermark'
    ))
"""


#: 실행 순서대로의 upgrade 문장. 창은 소유자 롤로 열고 같은 롤로 끝난다(472와 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _CREATE_WATERMARKS_SQL,
    "ALTER TABLE provider_sync.theme_attach_watermarks OWNER TO " + _SCHEMA_OWNER,
    _BACKFILL_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """워터마크 표를 만들어 판정의 최신 ``decided_at``으로 채우고 receipt head CHECK에 473을
    더한다."""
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
    """되돌리지 않는다 — 표는 forward revision으로만 지운다."""
    raise RuntimeError(
        "473_theme_attach_watermark is forward-only: 표는 forward revision으로만 지운다."
    )
