"""운영 텔레메트리(common ops console P1, Map PR3) — 옛 운영 로그 두 표 퇴역·조회 색인.

Revision ID: 477_ops_telemetry_logs
Revises: 476_ops_failure_signatures

왜 필요한가. 공용 운영 콘솔(kor-travel-common ``docs/architecture/ops-console.md`` §9.2, ADR-023)은
앱마다 같은 모양의 저장 레코드 넷(``ops_log``·``ops_request_log``·``ops_call_log``·``ops_action``)을
둔다 — 475가 common DDL로 만들었다. Map의 옛 ``ops.system_log``(구조화 운영 로그)와
``ops.api_call_log``(opt-in 인바운드 요청 로그)는 같은 사실을 담는다. §9.2는 "같은 사실을 두 곳에
두지 않는다"를 요구하므로 이 PR이 쓰기·읽기를 모두 새 표로 옮기고 옛 표를 지운다.

옛 행을 옮기지 않는 이유(설계 결정).

- ``system_log`` 행은 **가리지 않은(unredacted) 원문**이다. 새 표는 저장 전에 가린다는 불변식(설계
  §10 "저장 전에 가리므로 DB에도 원문이 없다")을 갖는데, migration은 common 가림 규칙(Python
  ``redaction.json``)을 실행하지 않는다 — SQL로 복사하면 그 불변식을 깬다. Map은 서비스 전이고(설계
  우선), 옛 행이 담던 사실은 각자의 정본에 그대로 있다: 취소 감사 → ``ops.pipeline_cancellation*``,
  feature operation 상태 → ``ops.import_jobs``, Dagster run 실패 → Dagster run storage. 잃는 것은
  운영 로그 화면의 최근 이력뿐이다.
- ``api_call_log``는 opt-in(``api_call_log_enabled``, 기본 off)이라 운영에서 비어 있었고, ``path``가
  route template이 아니라 식별자가 섞인 원 경로라 ``ops_request_log.route`` 의미와 다르다.

무엇을 하는가.

1. ``ops.system_log``·``ops.api_call_log``를 지운다(색인·제약 함께). 이 둘을 참조하는
   view·함수·trigger는 없다(``alembic/head-schema.sql`` 전수 확인).
2. 조회 색인 둘 — ``ops_call_log (target, started_at)``(``GET /v1/ops/calls/outbound``의
   target별 창 집계), ``ops_log (run_id) WHERE run_id IS NOT NULL``(``GET /v1/ops/logs?run_id=``).
   두 표 모두 475가 방금 만든 빈 표라 잠금이 짧다.
3. receipt head CHECK에 477을 더한다.

순서(PR2와의 관계). 옛 ``system_log``의 마지막 writer ``record_dagster_run_failure``는 이 PR에서
``ops_log``로 옮겼고, PR2(Dagster 브리지, migration 476)가 그 함수를 지운다. 이 revision은 PR2의 476
**뒤**에 놓인다.

잠금·시간. 두 표 ``DROP``은 ``ACCESS EXCLUSIVE``를 commit까지 쥐지만 이 표를 읽거나 쓰는 코드가 이
판에 없다. ``lock_timeout`` 5초, 문장 상한 30초.

되돌리기. forward-only. 477 뒤의 옛 이미지는 ``ops.system_log`` 쓰기에서 실패한다 — 되돌릴 일이
생기면 forward revision이 필요한 표를 다시 만든다.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "477_ops_telemetry_logs"
down_revision: str | Sequence[str] | None = "476_ops_failure_signatures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: 퇴역하는 옛 운영 로그 표(설계 §9.2 — 같은 사실 두 곳 금지).
RETIRED_TABLES: Final[tuple[str, ...]] = ("ops.system_log", "ops.api_call_log")

#: 새 조회 경로의 색인(475 common 표에 Map이 더한다).
QUERY_INDEXES: Final[tuple[str, ...]] = (
    "CREATE INDEX ops_call_log_target_started_idx ON ops.ops_call_log (target, started_at)",
    "CREATE INDEX ops_log_run_idx ON ops.ops_log (run_id) WHERE run_id IS NOT NULL",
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
        '477_ops_telemetry_logs'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *(f"DROP TABLE {table}" for table in RETIRED_TABLES),
    *QUERY_INDEXES,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """옛 운영 로그 두 표를 지우고 새 조회 색인을 더한다."""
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
    """되돌리지 않는다 — 옛 표가 필요하면 forward revision이 다시 만든다."""
    raise RuntimeError("477_ops_telemetry_logs is forward-only: forward revision으로만 되돌린다.")
