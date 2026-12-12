"""운영 이벤트 원장(common ops console P1) — 458 topic revision을 원장 이벤트로 바꾸고 퇴역한다.

Revision ID: 475_ops_event_ledger
Revises: 474_hot_provider_writes

왜 필요한가. 공용 운영 콘솔(kor-travel-common ``docs/architecture/ops-console.md`` §5.7, ADR-022)은
앱 DB마다 transactional outbox 원장 ``ops.ops_event``를 두고, 도메인 쓰기와 **같은 transaction**에서
``ops.emit_event``를 불러 commit 순서 ``seq``로 이벤트를 남긴다. ``WS /v1/ops/live``는 연결마다 2초
DB polling을 하던 방식(Map 현행) 대신 프로세스당 tailer 하나가 원장을 읽어 구독자에게 나눠 준다(재개
``since``·lease·backpressure). 458의 topic revision 행(``ops.ops_live_topic_revisions``)은 그
원장이 대체한다 — 같은 사실을 두 곳에 두지 않는다.

무엇을 하는가.

1. **원장·저장 표(common DDL 그대로)**: ``_475_common_ledger_ddl.sql``은 고정한 common
   (``kor-travel-common`` 060ee84, py 0.1.0.dev8)의 ``ledger_upgrade_sql`` + ``store_upgrade_sql``을
   아래 ``LedgerConfig``로 **생성한 결과를 그대로** 얼린
   사본이다(``tests/unit/test_ops_event_ledger_ddl.py``가 생성기 출력과 바이트 비교한다 —
   migration이 실행 시점의 common 판에 따라 달라지지 않게 한다).

   - ``namespace_key = 1263816012``(0x4B544D4C, ASCII ``KTML`` — kor-travel-map ledger). Map이 쓰는
     두 정수 advisory 키는 ``(1369104691, 115)``(scoped feature write protocol) 하나뿐이라 겹치지
     않는다. 원장 반영 잠금은 ``(1263816012, 1)``, Dagster 브리지 leader는 ``(1263816012, 2)``(PR2).
   - runtime 역할 = ``ktm_feature_runtime``: ``emit_event`` EXECUTE,
     ``ops_event``·``ops_event_watermark`` 읽기, ``ops_live_ticket_claim`` 읽기·쓰기·삭제, 브리지
     상태 표, 저장 표(``ops_action`` 상태 열 갱신, 로그 세 표 쓰기·읽기). ``ops_event_seq`` USAGE·
     pending·txmark 직접 쓰기 권한은 없다.
   - 정비 역할 = ``ktm_feature_service``(LOGIN). Map에는 runtime과 다른 정비 LOGIN이 없다 —
     ADR-100이 세 LOGIN을 하나로 합쳤고 API·Dagster가 모두 ``ktm_feature_service``로 붙는다. 그래서
     정비 권한(보존 삭제 함수 EXECUTE, 저장 표 DELETE)은 runtime NOLOGIN 역할이 아니라 그 LOGIN에
     직접 준다. **DB 수준의 runtime/정비 분리는 Map 구조상 성립하지 않는다**(같은 LOGIN이 둘 다
     가진다) — 이름을 갈라 두어 ACL 조정기 인벤토리가 둘을 구분하고, 뒤에 정비 LOGIN을 나누면 이
     GRANT만 옮기면 되게 한다. ``ops_action`` 감사 보호 trigger도 같은 이유로 Map에서는 강제력이
     약하다(LOGIN이 schema owner의 member다).
2. **458 퇴역**: topic revision 표·표식 표·deferred 적용 trigger·함수와 종전 ticket claim 표
   (``ops.ops_live_ticket_claims`` — common ``ops.ops_live_ticket_claim``이 대체)를 지운다. 원본 표
   일곱의 statement trigger(``trg_*_ops_live_revision``)는 지우고 ``trg_*_ops_live_event``로 다시
   만든다 — 이제 ``ops.emit_ops_live_topic_event('<topic>')``가 원장 이벤트 ``x.map.<topic>``을
   낸다.
3. **한 transaction·topic당 이벤트 하나**: 긴 적재 transaction은 statement trigger를 수천 번 부른다.
   그래서 ``ops.emit_ops_live_event_once``가 transaction-local GUC ``ktm_live.h<md5(topic, key)>``에
   ``<txid>:<md5(data)>``를 적고, 같은 값이면 ``emit_event``를 부르지 않는다. GUC는 subtransaction을
   안다 — savepoint를 되돌리면 그 안에서 낸 pending 행과 GUC 표식이 함께 사라지므로 바깥에서 다시
   내고, 풀면 둘 다 남는다. data가 달라지면(예: 같은 transaction 안의 상태 전이) 다시 낸다 — 마지막
   상태로 거르는 구독 필터가 이벤트를 놓치지 않는다. 이벤트는 commit 때 원장에 반영되므로 수신자는
   언제나 commit된 최종 상태를 다시 읽는다(무효화 신호).
4. **도메인 topic(한 사실 한 생산 지점)**: 연결별 snapshot polling이 만들던 topic에 row trigger를
   둔다. data는 식별자·상태·분류 코드뿐이다(자유 텍스트 없음, 설계 §10).

   - ``x.map.import_job``(key ``job_id``) — ``ops.import_jobs`` INSERT·DELETE, 그리고 의미 있는 열이
     바뀐 UPDATE만(heartbeat만 바뀐 갱신은 내지 않는다). data ``{job_id, job_kind, status,
     dagster_run_id, root_id, parent_job_id, request_id}``. ``dagster_run_id``는 실열 우선·payload
     폴백(종전 live SQL과 같은 규칙), ``request_id``는 update-request job의 짝
     요청(``uq_feature_update_requests_job_id``). 종전 ``dagster_runs``·``dagster_run:<id>`` topic은
     import job 연결에서만 파생됐으므로 이 topic이 그것을 대신한다(Dagster 자체 run 변화는 PR2
     브리지 ``dagster.run``).
   - ``x.map.import_job_event``(key ``job_id``) — ``ops.import_job_events`` INSERT·UPDATE. 보존
     삭제는 내지 않는다(화면 갱신 대상이 아니고 행 수가 크다).
   - ``x.map.feature_update_request``(key ``request_id``) — ``ops.feature_update_requests``
     INSERT·UPDATE.
   - ``x.map.offline_upload``(key ``upload_id``) — ``ops.offline_uploads`` INSERT·UPDATE·DELETE.
   - ``x.map.poi_cache_target``(key ``target_id``) — trigger가 아니라 POI target PUT/DELETE 처리기가
     같은 transaction에서 직접 낸다(ADR-065 receipt 재설계 — ``dedupe_key =
     poi-target:<id>:<lock_version>``).

   trigger 함수는 모두 schema owner 소유 ``SECURITY DEFINER``(``search_path`` 고정)다. 원본 표를
   쓰는 역할이 무엇이든(runtime·procedure owner·migration) ``emit_event`` 권한과 무관하게 같은
   이벤트를 낸다.
5. receipt head CHECK에 475를 더한다.

원장 잠금 순서(교착). 원장 반영은 두 번 미루는 deferred trigger라 transaction의 마지막 잠금이다.
458의 한 번 미루는 적용 trigger와 ``SET CONSTRAINTS … IMMEDIATE`` receipt 경로가 함께 사라지므로
Map에 원장 잠금 앞뒤를 엇갈리게 잡는 경로가 없다. 앱 코드의 전체 제약 즉시화(SET CONSTRAINTS +
ALL)는 ``tests/lint/test_no_set_constraints_all.py`` 가 막는다.

잠금·시간. 원본 표 일곱의 trigger 교체와 도메인 표 넷의 trigger 추가는 각 표에 ``SHARE ROW
EXCLUSIVE``를 commit까지 잡는다(쓰기와 충돌, 읽기는 돈다). 운영 migration은 writer drain 뒤
돈다(474와 같은 절차). ``lock_timeout`` 5초, 문장 상한 30초.

되돌리기. forward-only. 475 뒤의 옛 이미지는 458
표(``ops_live_topic_revisions``·``ops_live_ticket_claims``)를 읽으려다 실패한다 — 되돌릴 일이 생기면
forward revision이 필요한 것을 다시 만든다.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "475_ops_event_ledger"
down_revision: str | Sequence[str] | None = "474_hot_provider_writes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: common 생성기 출력의 문장 구분자(사이드카는 이 줄로 시작하고 문장 사이마다 이 줄을 둔다).
COMMON_LEDGER_STATEMENT_SEPARATOR: Final[str] = "-- ktm:statement"

#: 원장 namespace(두 정수 advisory 키의 첫 정수) — ASCII ``KTML``.
LEDGER_NAMESPACE_KEY: Final[int] = 1263816012
LEDGER_RUNTIME_ROLES: Final[tuple[str, ...]] = ("ktm_feature_runtime",)
LEDGER_MAINTENANCE_ROLES: Final[tuple[str, ...]] = ("ktm_feature_service",)

COMMON_LEDGER_SIDECAR: Final[Path] = Path(__file__).with_name("_475_common_ledger_ddl.sql")


def common_ledger_statements() -> tuple[str, ...]:
    """얼린 common 원장·저장 DDL 문장들(생성기 출력 순서 그대로)."""
    raw = COMMON_LEDGER_SIDECAR.read_text(encoding="utf-8")
    parts = raw.split("\n" + COMMON_LEDGER_STATEMENT_SEPARATOR + "\n")
    head = COMMON_LEDGER_STATEMENT_SEPARATOR + "\n"
    if not parts or not parts[0].startswith(head):
        raise RuntimeError("475 common ledger sidecar must start with the statement separator")
    parts[0] = parts[0][len(head) :]
    parts[-1] = parts[-1].rstrip("\n")
    return tuple(parts)


_COMMON_LEDGER_DDL: Final[tuple[str, ...]] = common_ledger_statements()

#: 458 topic → 그 topic을 바꾸는 원본 표와 trigger 사건(458과 같다).
TOPIC_SOURCE_TRIGGERS: Final[tuple[tuple[str, str, str, str], ...]] = (
    # (topic, schema.table, 옛 trigger 접두, 사건)
    (
        "dagster_schedules",
        "ops.dagster_schedule_audit_events",
        "trg_dagster_schedule_audit",
        "INSERT",
    ),
    (
        "dagster_schedules",
        "ops.dagster_schedule_claim_resolutions",
        "trg_dagster_schedule_claim_resolution",
        "INSERT",
    ),
    (
        "dagster_schedules",
        "ops.dagster_schedule_overrides",
        "trg_dagster_schedule_overrides",
        "INSERT OR DELETE OR UPDATE OR TRUNCATE",
    ),
    (
        "dataset_projection",
        "ops.data_integrity_violations",
        "trg_data_integrity_violations",
        "INSERT OR DELETE OR UPDATE OR TRUNCATE",
    ),
    (
        "dataset_projection",
        "ops.poi_cache_targets",
        "trg_poi_cache_targets",
        "INSERT OR DELETE OR UPDATE OR TRUNCATE",
    ),
    (
        "provider_sync",
        "ops.provider_refresh_policies",
        "trg_provider_refresh_policies",
        "INSERT OR DELETE OR UPDATE OR TRUNCATE",
    ),
    (
        "provider_sync",
        "provider_sync.provider_sync_state",
        "trg_provider_sync_state",
        "INSERT OR DELETE OR UPDATE OR TRUNCATE",
    ),
)

_DEFINER: Final[str] = "SECURITY DEFINER SET search_path = pg_catalog, pg_temp"

#: 한 transaction·(topic, key)·data당 이벤트 하나. 바깥 trigger 함수(SECURITY DEFINER)만 부른다.
_EMIT_ONCE_SQL: Final[str] = """
CREATE FUNCTION ops.emit_ops_live_event_once(
  p_topic text, p_key text, p_kind text, p_data jsonb
) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $fn$
DECLARE
  -- GUC 이름의 각 부분은 영문자로 시작해야 한다: 'ktm_live.h' || md5.
  v_guc text := 'ktm_live.h' || pg_catalog.md5(p_topic || pg_catalog.chr(31) || p_key);
  v_mark text := pg_catalog.pg_current_xact_id()::text || ':'
                 || pg_catalog.md5(p_data::text);
BEGIN
  IF pg_catalog.current_setting(v_guc, true) IS NOT DISTINCT FROM v_mark THEN
    RETURN;
  END IF;
  PERFORM ops.emit_event(p_topic, p_key, p_kind, p_data);
  -- transaction-local: savepoint rollback은 위 pending 행과 이 표식을 함께 되돌린다.
  PERFORM pg_catalog.set_config(v_guc, v_mark, true);
END
$fn$
"""

#: 458 원본 statement trigger의 후속 — topic 행 대신 원장 이벤트 ``x.map.<topic>``.
_TOPIC_EVENT_SQL: Final[str] = f"""
CREATE FUNCTION ops.emit_ops_live_topic_event() RETURNS trigger
LANGUAGE plpgsql {_DEFINER} AS $fn$
BEGIN
  IF TG_NARGS <> 1 OR TG_ARGV[0] !~ '^[a-z_]{{1,40}}$' THEN
    RAISE EXCEPTION 'ops live topic trigger requires one topic argument';
  END IF;
  PERFORM ops.emit_ops_live_event_once(
    'x.map.' || TG_ARGV[0], TG_ARGV[0], 'changed', '{{}}'::jsonb);
  RETURN NULL;
END
$fn$
"""

_IMPORT_JOB_EVENT_SQL: Final[str] = f"""
CREATE FUNCTION ops.emit_import_job_live_event() RETURNS trigger
LANGUAGE plpgsql {_DEFINER} AS $fn$
DECLARE
  r ops.import_jobs%ROWTYPE;
  v_request uuid;
BEGIN
  IF TG_OP = 'DELETE' THEN
    r := OLD;
  ELSE
    r := NEW;
  END IF;
  IF r.kind = 'feature_update_request' THEN
    SELECT request.request_id INTO v_request
      FROM ops.feature_update_requests AS request
     WHERE request.job_id = r.job_id;
  END IF;
  PERFORM ops.emit_ops_live_event_once(
    'x.map.import_job', r.job_id::text,
    CASE TG_OP WHEN 'INSERT' THEN 'created' WHEN 'DELETE' THEN 'deleted' ELSE 'changed' END,
    pg_catalog.jsonb_build_object(
      'job_id', r.job_id,
      'job_kind', r.kind,
      'status', r.status,
      'dagster_run_id', COALESCE(
        r.dagster_run_id,
        NULLIF(COALESCE(r.payload ->> 'dagster_run_id', r.payload ->> 'run_id'), '')),
      'root_id', r.root_id,
      'parent_job_id', r.parent_job_id,
      'request_id', v_request));
  RETURN NULL;
END
$fn$
"""

_IMPORT_JOB_EVENTS_EVENT_SQL: Final[str] = f"""
CREATE FUNCTION ops.emit_import_job_event_live_event() RETURNS trigger
LANGUAGE plpgsql {_DEFINER} AS $fn$
BEGIN
  PERFORM ops.emit_ops_live_event_once(
    'x.map.import_job_event', NEW.job_id::text,
    CASE TG_OP WHEN 'INSERT' THEN 'appended' ELSE 'changed' END,
    pg_catalog.jsonb_build_object('job_id', NEW.job_id));
  RETURN NULL;
END
$fn$
"""

_FEATURE_UPDATE_REQUEST_EVENT_SQL: Final[str] = f"""
CREATE FUNCTION ops.emit_feature_update_request_live_event() RETURNS trigger
LANGUAGE plpgsql {_DEFINER} AS $fn$
BEGIN
  PERFORM ops.emit_ops_live_event_once(
    'x.map.feature_update_request', NEW.request_id::text,
    CASE TG_OP WHEN 'INSERT' THEN 'created' ELSE 'changed' END,
    pg_catalog.jsonb_build_object('request_id', NEW.request_id, 'job_id', NEW.job_id));
  RETURN NULL;
END
$fn$
"""

_OFFLINE_UPLOAD_EVENT_SQL: Final[str] = f"""
CREATE FUNCTION ops.emit_offline_upload_live_event() RETURNS trigger
LANGUAGE plpgsql {_DEFINER} AS $fn$
DECLARE
  r ops.offline_uploads%ROWTYPE;
BEGIN
  IF TG_OP = 'DELETE' THEN
    r := OLD;
  ELSE
    r := NEW;
  END IF;
  PERFORM ops.emit_ops_live_event_once(
    'x.map.offline_upload', r.upload_id::text,
    CASE TG_OP WHEN 'INSERT' THEN 'created' WHEN 'DELETE' THEN 'deleted' ELSE 'changed' END,
    pg_catalog.jsonb_build_object(
      'upload_id', r.upload_id,
      'provider_dataset_id', r.provider_dataset_id,
      'status', r.status,
      'validation_job_id', r.validation_job_id,
      'load_job_id', r.load_job_id));
  RETURN NULL;
END
$fn$
"""

#: heartbeat만 바뀐 갱신(``heartbeat_at``)은 화면 갱신 대상이 아니다 — 종전 2초 polling이 내던
#: heartbeat 변화 신호를 끊는다. 진행률·단계·상태·연결 식별자·종료 시각은 그대로 낸다.
_IMPORT_JOB_UPDATE_WHEN: Final[str] = (
    "OLD.status IS DISTINCT FROM NEW.status"
    " OR OLD.progress IS DISTINCT FROM NEW.progress"
    " OR OLD.current_stage IS DISTINCT FROM NEW.current_stage"
    " OR OLD.dagster_run_id IS DISTINCT FROM NEW.dagster_run_id"
    " OR OLD.dagster_run_status IS DISTINCT FROM NEW.dagster_run_status"
    " OR OLD.started_at IS DISTINCT FROM NEW.started_at"
    " OR OLD.finished_at IS DISTINCT FROM NEW.finished_at"
    " OR OLD.error_message IS DISTINCT FROM NEW.error_message"
    " OR OLD.cancellation_id IS DISTINCT FROM NEW.cancellation_id"
    " OR OLD.quarantined_at IS DISTINCT FROM NEW.quarantined_at"
    " OR OLD.dispatch_requested_at IS DISTINCT FROM NEW.dispatch_requested_at"
    " OR OLD.load_batch_id IS DISTINCT FROM NEW.load_batch_id"
    " OR OLD.parent_job_id IS DISTINCT FROM NEW.parent_job_id"
    " OR OLD.payload IS DISTINCT FROM NEW.payload"
)

DOMAIN_TRIGGERS: Final[tuple[str, ...]] = (
    "CREATE TRIGGER trg_import_jobs_ops_live_event"
    " AFTER INSERT OR DELETE ON ops.import_jobs"
    " FOR EACH ROW EXECUTE FUNCTION ops.emit_import_job_live_event()",
    "CREATE TRIGGER trg_import_jobs_ops_live_event_update"
    " AFTER UPDATE ON ops.import_jobs"
    f" FOR EACH ROW WHEN ({_IMPORT_JOB_UPDATE_WHEN})"
    " EXECUTE FUNCTION ops.emit_import_job_live_event()",
    "CREATE TRIGGER trg_import_job_events_ops_live_event"
    " AFTER INSERT OR UPDATE ON ops.import_job_events"
    " FOR EACH ROW EXECUTE FUNCTION ops.emit_import_job_event_live_event()",
    "CREATE TRIGGER trg_feature_update_requests_ops_live_event"
    " AFTER INSERT OR UPDATE ON ops.feature_update_requests"
    " FOR EACH ROW EXECUTE FUNCTION ops.emit_feature_update_request_live_event()",
    "CREATE TRIGGER trg_offline_uploads_ops_live_event"
    " AFTER INSERT OR UPDATE OR DELETE ON ops.offline_uploads"
    " FOR EACH ROW EXECUTE FUNCTION ops.emit_offline_upload_live_event()",
)

#: Map이 만든 함수는 runtime이 직접 부르지 못한다 — trigger 안에서만(owner로) 돈다.
_MAP_FUNCTIONS: Final[tuple[str, ...]] = (
    "ops.emit_ops_live_event_once(text, text, text, jsonb)",
    "ops.emit_ops_live_topic_event()",
    "ops.emit_import_job_live_event()",
    "ops.emit_import_job_event_live_event()",
    "ops.emit_feature_update_request_live_event()",
    "ops.emit_offline_upload_live_event()",
)


def _topic_trigger_statements() -> tuple[str, ...]:
    statements: list[str] = []
    for topic, table, prefix, events in TOPIC_SOURCE_TRIGGERS:
        statements.append(f"DROP TRIGGER {prefix}_ops_live_revision ON {table}")
        statements.append(
            f"CREATE TRIGGER {prefix}_ops_live_event AFTER {events} ON {table}"
            f" FOR EACH STATEMENT EXECUTE FUNCTION ops.emit_ops_live_topic_event('{topic}')"
        )
    return tuple(statements)


_RETIRE_458_STATEMENTS: Final[tuple[str, ...]] = (
    "DROP TRIGGER trg_ops_live_topic_pending_apply ON ops.ops_live_topic_pending",
    "DROP FUNCTION ops.apply_ops_live_topic_pending()",
    "DROP FUNCTION ops.bump_ops_live_topic_revision()",
    "DROP TABLE ops.ops_live_topic_pending",
    "DROP TABLE ops.ops_live_topic_revisions",
    "DROP TABLE ops.ops_live_ticket_claims",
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
        '475_ops_event_ledger'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    *_COMMON_LEDGER_DDL,
    _EMIT_ONCE_SQL,
    _TOPIC_EVENT_SQL,
    _IMPORT_JOB_EVENT_SQL,
    _IMPORT_JOB_EVENTS_EVENT_SQL,
    _FEATURE_UPDATE_REQUEST_EVENT_SQL,
    _OFFLINE_UPLOAD_EVENT_SQL,
    *(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC" for signature in _MAP_FUNCTIONS),
    *_topic_trigger_statements(),
    *_RETIRE_458_STATEMENTS,
    *DOMAIN_TRIGGERS,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 30000


def upgrade() -> None:
    """원장·저장 표를 만들고 458 topic revision을 원장 이벤트로 바꾼다."""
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
    """되돌리지 않는다 — 458 표·trigger가 필요하면 forward revision이 다시 만든다."""
    raise RuntimeError(
        "475_ops_event_ledger is forward-only: forward revision으로만 되돌린다."
    )
