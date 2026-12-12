"""운영 콘솔 Dagster 브리지 산출 표(common ops console P1 PR2) — run 요약·실패 서명·경보 전달.

Revision ID: 476_ops_failure_signatures
Revises: 475_ops_event_ledger

왜 필요한가. 475가 원장·저장 표(common DDL)를 두었고, Dagster 브리지(API lifespan, 설계
``docs/architecture/ops-console.md`` §6.1)가 run 종료마다 남기는 앱 소유 사실은 common DDL에 없다.
이 revision이 그 넷을 둔다 — 모두 브리지 leader가 **epoch fenced transaction 하나**에서 쓴다.

1. ``ops.ops_run_summary`` — run 종료 요약(run당 1행). 카탈로그 ``stats_7d``·``last_runs``(§4.4)의
   원천. trigger는 run tag에서 유도한다(schedule·sensor·action·backfill·reexecution·manual).
   ``max_cpu_pct``·``max_rss_bytes``는 procstat(§7.2)가 붙기 전까지 NULL이다.
2. ``ops.ops_failure_signature`` — 실패 서명(§8). ``kind``가 서명 형식을 가른다:
   ``v1``(구성 요소 해시)·``infra``(worker·launch 장애 ``infra:<reason>``, job 무관)·
   ``canceled_max_runtime``(상한 초과 ``CANCELED:max_runtime:<job>``, 기본으로 보임)·
   ``canceled_manual``(사람이 한 취소, 기본 제외·경보 없음).
   상태 ``open|acked|muted|resolved`` — ``muted``와 ``mute_until``은 함께만 있다(CHECK).
   ``sample_message``는 가린 한 줄(300자)이다.
3. ``ops.ops_failure_occurrence`` — run당 1행(run_id PK).
   ``count_24h``·``same_signature_count_30d``의 원천이다. 묶인 재발(경보 coalescing)도 행을
   남긴다 — 횟수는 언제나 정확하다.
4. ``ops.ops_alert_delivery`` — 경보 전달 기록(§8). PK = (signature, run_id, channel).
   브리지가 서명 갱신과 같은 fenced transaction에서 ``pending``을 넣고, commit 뒤 전송해
   ``sent``·``failed``로 바꾼다. sweeper가 5분 넘은 ``pending``과 ``failed``(``next_attempt_at``
   도래)를 지수 backoff로 다시 보내고 5회째 실패면 ``failed``로 멈춘다(``next_attempt_at`` NULL).
   비밀이 없는 배포는 ``disabled``다.

권한. 네 표 모두 runtime(``ktm_feature_runtime``) SELECT·INSERT·UPDATE·DELETE — 브리지(API)가
쓰고 보존 정비(Dagster ``consistency_dedup_refresh_job``)가 지운다. Map은 runtime/정비 LOGIN이
하나라(475 설명) DELETE를 정비 역할에만 두는 분리가 성립하지 않는다. ACL 조정기 인벤토리
(``runtime_privileges``)에도 같은 권한을 적는다(458의 42501 교훈 — 권한은 같은 migration에서).

``record_dagster_run_failure`` 퇴역. 이 revision부터 Dagster 실패의 정본은 브리지 서명이다.
종전 MCST sensor가 ``ops.system_log``에 남긴 ``dagster.run_failed``·``dagster.run_canceled`` 행을
지운다(같은 사실을 두 곳에 두지 않는다). 행 수는 run당 1행이라 작다.

잠금·시간. 새 표 넷과 ``system_log`` 일부 삭제뿐이다. ``lock_timeout`` 5초, 문장 상한 30초.

되돌리기. forward-only — 표가 필요 없어지면 forward revision이 지운다.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "476_ops_failure_signatures"
down_revision: str | Sequence[str] | None = "475_ops_event_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"
_RUNTIME_ROLE: Final[str] = "ktm_feature_runtime"

#: 이 revision이 만드는 표(권한·ACL 인벤토리·보존 정비가 같은 목록을 본다).
OPS_CONSOLE_TABLES: Final[tuple[str, ...]] = (
    "ops.ops_run_summary",
    "ops.ops_failure_signature",
    "ops.ops_failure_occurrence",
    "ops.ops_alert_delivery",
)

_RUN_SUMMARY_SQL: Final[str] = """
CREATE TABLE ops.ops_run_summary (
  run_id        text        PRIMARY KEY,
  job_key       text        NOT NULL,
  job_name      text        NOT NULL,
  status        text        NOT NULL,
  trigger_kind  text        NOT NULL,
  trigger_name  text        NULL,
  started_at    timestamptz NULL,
  ended_at      timestamptz NULL,
  duration_ms   bigint      NULL,
  max_cpu_pct   double precision NULL,
  max_rss_bytes bigint      NULL,
  signature     text        NULL,
  recorded_at   timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ck_ops_run_summary_status CHECK (status IN ('SUCCESS', 'FAILURE', 'CANCELED')),
  CONSTRAINT ck_ops_run_summary_trigger CHECK (
    trigger_kind IN ('schedule', 'sensor', 'action', 'backfill', 'reexecution', 'manual')),
  CONSTRAINT ck_ops_run_summary_duration CHECK (duration_ms IS NULL OR duration_ms >= 0),
  CONSTRAINT ck_ops_run_summary_rss CHECK (max_rss_bytes IS NULL OR max_rss_bytes >= 0)
)
"""

_FAILURE_SIGNATURE_SQL: Final[str] = """
CREATE TABLE ops.ops_failure_signature (
  signature      text        PRIMARY KEY,
  kind           text        NOT NULL,
  job_key        text        NOT NULL,
  components     jsonb       NOT NULL,
  first_seen_at  timestamptz NOT NULL,
  last_seen_at   timestamptz NOT NULL,
  count_total    bigint      NOT NULL DEFAULT 1,
  last_run_id    text        NOT NULL,
  sample_message text        NULL,
  state          text        NOT NULL DEFAULT 'open',
  ack_by         text        NULL,
  ack_at         timestamptz NULL,
  ack_memo       text        NULL,
  mute_until     timestamptz NULL,
  last_alert_at  timestamptz NULL,
  resolved_at    timestamptz NULL,
  CONSTRAINT ck_ops_failure_signature_kind CHECK (
    kind IN ('v1', 'infra', 'canceled_max_runtime', 'canceled_manual')),
  CONSTRAINT ck_ops_failure_signature_state CHECK (
    state IN ('open', 'acked', 'muted', 'resolved')),
  CONSTRAINT ck_ops_failure_signature_muted CHECK ((state = 'muted') = (mute_until IS NOT NULL)),
  CONSTRAINT ck_ops_failure_signature_count CHECK (count_total >= 1),
  CONSTRAINT ck_ops_failure_signature_seen CHECK (last_seen_at >= first_seen_at),
  CONSTRAINT ck_ops_failure_signature_sample CHECK (
    sample_message IS NULL OR char_length(sample_message) <= 300),
  CONSTRAINT ck_ops_failure_signature_memo CHECK (ack_memo IS NULL OR char_length(ack_memo) <= 500)
)
"""

_FAILURE_OCCURRENCE_SQL: Final[str] = """
CREATE TABLE ops.ops_failure_occurrence (
  run_id    text        PRIMARY KEY,
  signature text        NOT NULL,
  job_key   text        NOT NULL,
  at        timestamptz NOT NULL
)
"""

_ALERT_DELIVERY_SQL: Final[str] = """
CREATE TABLE ops.ops_alert_delivery (
  signature       text        NOT NULL,
  run_id          text        NOT NULL,
  channel         text        NOT NULL,
  status          text        NOT NULL DEFAULT 'pending',
  attempts        integer     NOT NULL DEFAULT 0,
  error_code      text        NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  sent_at         timestamptz NULL,
  next_attempt_at timestamptz NULL,
  CONSTRAINT pk_ops_alert_delivery PRIMARY KEY (signature, run_id, channel),
  CONSTRAINT ck_ops_alert_delivery_channel CHECK (channel IN ('telegram')),
  CONSTRAINT ck_ops_alert_delivery_status CHECK (
    status IN ('pending', 'sent', 'failed', 'suppressed', 'disabled')),
  CONSTRAINT ck_ops_alert_delivery_attempts CHECK (attempts >= 0),
  CONSTRAINT ck_ops_alert_delivery_error CHECK (
    error_code IS NULL OR error_code ~ '^[A-Za-z0-9_.:-]{1,64}$')
)
"""

_INDEXES: Final[tuple[str, ...]] = (
    "CREATE INDEX ix_ops_run_summary_job_started"
    " ON ops.ops_run_summary (job_key, started_at DESC)",
    "CREATE INDEX ix_ops_run_summary_recorded ON ops.ops_run_summary (recorded_at)",
    "CREATE INDEX ix_ops_failure_signature_state_seen"
    " ON ops.ops_failure_signature (state, last_seen_at DESC)",
    "CREATE INDEX ix_ops_failure_signature_job ON ops.ops_failure_signature (job_key)",
    "CREATE INDEX ix_ops_failure_signature_seen ON ops.ops_failure_signature (last_seen_at)",
    "CREATE INDEX ix_ops_failure_occurrence_signature_at"
    " ON ops.ops_failure_occurrence (signature, at DESC)",
    "CREATE INDEX ix_ops_failure_occurrence_at ON ops.ops_failure_occurrence (at)",
    "CREATE INDEX ix_ops_alert_delivery_retry ON ops.ops_alert_delivery (next_attempt_at)"
    " WHERE status IN ('pending', 'failed')",
    "CREATE INDEX ix_ops_alert_delivery_created ON ops.ops_alert_delivery (created_at)",
)

_GRANTS: Final[tuple[str, ...]] = (
    *(f"REVOKE ALL ON TABLE {table} FROM PUBLIC" for table in OPS_CONSOLE_TABLES),
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {', '.join(OPS_CONSOLE_TABLES)}"
    f" TO {_RUNTIME_ROLE}",
)

#: 종전 MCST 실패 sensor(``record_dagster_run_failure``)가 남긴 행 — 브리지 서명이 정본이 됐다.
_RETIRE_DAGSTER_FAILURE_LOG_SQL: Final[str] = (
    "DELETE FROM ops.system_log WHERE source = 'dagster'"
    " AND event IN ('dagster.run_failed', 'dagster.run_canceled')"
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
        '476_ops_failure_signatures'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _RUN_SUMMARY_SQL,
    _FAILURE_SIGNATURE_SQL,
    _FAILURE_OCCURRENCE_SQL,
    _ALERT_DELIVERY_SQL,
    *_INDEXES,
    *_GRANTS,
    _RETIRE_DAGSTER_FAILURE_LOG_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """브리지 산출 표 넷을 만들고 종전 Dagster 실패 운영 로그 행을 지운다."""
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
    """되돌리지 않는다 — 표가 필요 없어지면 forward revision이 지운다."""
    raise RuntimeError(
        "476_ops_failure_signatures is forward-only: forward revision으로만 되돌린다."
    )
