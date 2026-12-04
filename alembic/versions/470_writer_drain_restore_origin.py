"""writer-drain restore가 원래 상태의 출처(코드 기본값/명시 저장)까지 되돌린다.

Revision ID: 470_writer_drain_restore_origin
Revises: 469_drop_features_updated_keyset

대상 표는 ``ops.cache_target_writer_drain_instigations``다.

왜 필요한가(T-WRITER-DRAIN-RESTORE, #1558 뒤 남은 결함).

restore는 pause 때 RUNNING이던 schedule·sensor를 ``startSchedule``/``startSensor``로 켰다.
저장 상태 없이 코드 기본값(``DECLARED_IN_CODE``)으로 돌던 instigator는 pause가 STOPPED 행을
만들고 restore가 그것을 RUNNING 행으로 바꿔, 나중에 코드 기본값을 STOPPED로 바꿔도 계속 돈다.
Dagster의 ``reset*``이 그 행을 ``DECLARED_IN_CODE``로 돌려놓는 정확한 역연산이다(freeze 도구
``scripts/n150/dagster-freeze.py``도 그렇게 한다). 그러려면 lease 시작 때 어느 쪽이었는지
(``canReset``)와 코드 기본값(``defaultStatus``)을 남겨야 한다. pause 직후 sensor cursor는 관측
기록으로만 남긴다 — restore는 되감지 않는다(stop 뒤에도 진행 중이던 tick이 cursor를 쓴다).

무엇을 하는가.

- ``default_running boolean``·``had_stored_status boolean`` + ``ck_..._status_origin`` — 둘 다
  NULL(이 revision 전 lease 행)이거나 둘 다 값이 있고, 저장 상태가 없던 것은 실행 여부가 코드
  기본값과 같다. 기존 행은 채우지 않는다 — 그때 어느 쪽이었는지 남아 있지 않다. restore는 NULL
  행에 종전 ``start*``를 쓴다.
- ``paused_cursor text`` + ``ck_..._paused_cursor`` — schedule은 NULL.
- ``ck_..._results``에 restore 결과 ``reset``을 더한다.
- receipt head CHECK에 470을 더한다.

잠금·시간. 상수 없는 ``ADD COLUMN``은 표를 다시 쓰지 않는다. 표는 lease마다 instigator 수십
행이라 CHECK 검증은 즉시 끝난다. ``ACCESS EXCLUSIVE``라 ``lock_timeout`` 5초·문장 상한
30초(468과 같은 근거).

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다 —
RESET ROLE 금지). forward-only — 되돌릴 일이 생기면 forward revision이 열을 걷는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "470_writer_drain_restore_origin"
down_revision: str | Sequence[str] | None = "469_drop_features_updated_keyset"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_ADD_COLUMNS_SQL: Final[str] = """
ALTER TABLE ops.cache_target_writer_drain_instigations
    ADD COLUMN default_running boolean,
    ADD COLUMN had_stored_status boolean,
    ADD COLUMN paused_cursor text,
    ADD CONSTRAINT ck_cache_target_writer_drain_instigations_status_origin CHECK (
        (default_running IS NULL AND had_stored_status IS NULL)
        OR (default_running IS NOT NULL AND had_stored_status IS NOT NULL
            AND (had_stored_status OR was_running = default_running))
    ),
    ADD CONSTRAINT ck_cache_target_writer_drain_instigations_paused_cursor CHECK (
        kind = 'sensor' OR paused_cursor IS NULL
    ),
    DROP CONSTRAINT ck_cache_target_writer_drain_instigations_results,
    ADD CONSTRAINT ck_cache_target_writer_drain_instigations_results CHECK (
        pause_result IN ('pending', 'paused', 'already_stopped', 'not_required')
        AND restore_result IN ('not_requested', 'restored', 'reset', 'already_running')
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
        '470_writer_drain_restore_origin'
    ))
"""

#: 실행 순서대로의 upgrade 문장. 창은 소유자 롤로 열고 같은 롤로 끝난다(468과 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _ADD_COLUMNS_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """원래 상태의 출처·멈춘 cursor 열, restore 결과 ``reset``, receipt head 470을 더한다."""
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
    """되돌리지 않는다 — 열은 forward revision으로만 걷는다."""
    raise RuntimeError(
        "470_writer_drain_restore_origin is forward-only: 열은 forward revision으로만 걷는다."
    )
