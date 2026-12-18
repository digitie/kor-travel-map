"""운영 동작 운영자 확정·대상별 감사 이력 — common ``store_patch_sql``(parity §3.1)을 얼려 적용한다.

Revision ID: 480_ops_action_resolution
Revises: 479_place_ai_research

왜 필요한가. 공용 운영 콘솔 화면 동등성(kor-travel-common
``docs/architecture/ops-console-parity.md`` §3.1·§4 Map 1)은 ``ops_action``에 두 가지를 더한다.

- **운영자 확정**: 결과 미상(``unknown``) 동작을 운영자가 대상 상태를 보고 "반영됨/미반영"으로
  확정한다(``POST {ops}/actions/{id}/resolve``). 감사 행에 ``resolved_by = 'operator'``·
  ``resolution_actor``·``resolution_reason``(가림)을 남긴다. 옛 Map schedule claim 해소
  (``ops.dagster_schedule_claim_resolutions``)를 공용 감사 행이 대신한다.
- **대상별 감사 이력**: ``GET {ops}/actions?target_kind=&target_id=``의 색인
  ``ops_action_target_idx (target_kind, target_id, created_at DESC, id DESC)``.

``ActionStore``가 새 열을 읽으므로 **API를 올리기 전에** 이 migration이 돌아야 한다(api-entrypoint가
``alembic upgrade head``를 먼저 한다).

무엇을 하는가.

1. ``_480_common_store_patch.sql`` — 고정한 common의 ``store_patch_sql(cfg)``를 475와 같은
   ``LedgerConfig``로 생성한 결과를 **그대로** 얼린 사본
   (``tests/unit/test_ops_event_ledger_ddl.py``가 생성기 출력과 바이트 비교한다).
   475 사이드카는 배포된 뒤라 고치지 않는다(475 docstring "사이드카 판" 절의 규칙).
   patch는 멱등이다(``ADD COLUMN IF NOT EXISTS``·제약 DROP 뒤 ADD·
   ``CREATE INDEX IF NOT EXISTS``·``CREATE OR REPLACE``·GRANT).
   - ``resolved_by`` CHECK를 ``('requery', 'operator')``로 넓힌다(475의 열 CHECK 이름
     ``ops_action_resolved_by_check``를 지우고 같은 이름으로 다시 만든다).
   - 감사 보호 trigger 함수를 운영자 확정 열까지 지키는 정의로 바꾼다.
   - runtime 역할의 열 UPDATE 권한에 ``resolution_actor``·``resolution_reason``을 더한다(ACL
     조정기 ``OPS_ACTION_RUNTIME_UPDATE_COLUMNS``도 같은 목록).
2. receipt head CHECK에 480을 더한다.

잠금·시간. ``ops.ops_action``에 ``ACCESS EXCLUSIVE``(ALTER TABLE)와 색인 생성의 ``SHARE`` 잠금을
commit까지 잡는다. 운영 동작 표라 행 수가 작고 쓰기는 운영자 버튼뿐이다. ``lock_timeout`` 5초,
문장 상한 30초.

되돌리기. forward-only.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "480_ops_action_resolution"
down_revision: str | Sequence[str] | None = "479_place_ai_research"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: common 생성기 출력의 문장 구분자(475와 같다).
COMMON_STATEMENT_SEPARATOR: Final[str] = "-- ktm:statement"

#: 475와 같은 원장 설정(시험이 이 값으로 생성기를 다시 돌린다).
LEDGER_NAMESPACE_KEY: Final[int] = 1263816012
LEDGER_RUNTIME_ROLES: Final[tuple[str, ...]] = ("ktm_feature_runtime",)
LEDGER_MAINTENANCE_ROLES: Final[tuple[str, ...]] = ("ktm_feature_service",)

COMMON_STORE_PATCH_SIDECAR: Final[Path] = Path(__file__).with_name("_480_common_store_patch.sql")


def common_store_patch_statements() -> tuple[str, ...]:
    """얼린 common ``store_patch_sql`` 문장들(생성기 출력 순서 그대로)."""
    raw = COMMON_STORE_PATCH_SIDECAR.read_text(encoding="utf-8")
    parts = raw.split("\n" + COMMON_STATEMENT_SEPARATOR + "\n")
    head = COMMON_STATEMENT_SEPARATOR + "\n"
    if not parts or not parts[0].startswith(head):
        raise RuntimeError("480 common store patch sidecar must start with the statement separator")
    parts[0] = parts[0][len(head) :]
    parts[-1] = parts[-1].rstrip("\n")
    return tuple(parts)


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
        '480_ops_action_resolution'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *common_store_patch_statements(),
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """운영자 확정 열·대상 색인·감사 보호 함수·권한을 맞추고 허용 이력에 480을 더한다."""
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
    for name, cap in (
        ("lock_timeout", _LOCK_TIMEOUT_MS),
        ("statement_timeout", _STATEMENT_TIMEOUT_CAP_MS),
    ):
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
    """되돌리지 않는다 — 운영자 확정 감사 행을 지우지 않는다."""
    raise RuntimeError("480_ops_action_resolution is forward-only")
