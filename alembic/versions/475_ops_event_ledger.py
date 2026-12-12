"""운영 이벤트 원장(common ops console P1) — 458 topic revision을 원장 이벤트로 바꾸고 퇴역한다.

Revision ID: 475_ops_event_ledger
Revises: 474_hot_provider_writes

왜 필요한가. 공용 운영 콘솔(kor-travel-common ``docs/architecture/ops-console.md`` §5.7, ADR-022)은
앱 DB마다 transactional outbox 원장 ``ops.ops_event``를 두고, 도메인 쓰기와 **같은 transaction**에서
``ops.emit_event``를 불러 commit 순서 ``seq``로 이벤트를 남긴다. ``WS /v1/ops/live``는 연결마다 2초
DB polling을 하던 방식(Map 현행) 대신 프로세스당 tailer 하나가 원장을 읽어 구독자에게 나눠 준다(재개
``since``·lease·backpressure). 458의 topic revision 행(``ops.ops_live_topic_revisions``)은 그 원장이
대체한다 — 같은 사실을 두 곳에 두지 않는다.

무엇을 하는가.

1. **원장·저장 표(common DDL 그대로)**: ``_475_common_ledger_ddl.sql``은 고정한 common
   (``kor-travel-common`` f874eaf, py 0.1.0.dev10)의 ``ledger_upgrade_sql`` +
   ``store_upgrade_sql``을 아래 ``LedgerConfig``로 **생성한 결과를 그대로** 얼린
   사본이다(``tests/unit/test_ops_event_ledger_ddl.py``가 생성기 출력과 바이트 비교한다 —
   migration이 실행 시점의 common 판에 따라 달라지지 않게 한다).

   **사이드카 판(dev8 → dev10 재동결, 2026-12-13)**. 처음에는 dev8(060ee84) 출력을
   얼렸다. dev10은 ``ops_action``에 재조회 확정 열(``resolved_by``·
   ``resolved_request_id``)·정비 역할의 만료 시도 확정용 UPDATE 권한·새 감사 보호 함수를
   더했고, dev8·dev9로 이미 만든 스키마에는 배포 **전에** ``store_patch_sql(cfg)``를
   돌리라고 한다. 475는 그때까지 어떤 영속 DB(n150 포함)에도 적용된 적이 없었다
   (CI·testcontainers뿐) — 그래서 dev8 판을 고치는 forward migration(475 + patch 476)을
   두지 않고 사이드카를 dev10 생성기 출력으로 **다시 얼렸다**. dev10
   ``store_upgrade_sql``은 patch가 맞추는 모양을 처음부터 만든다(열은 CREATE TABLE 안,
   감사 함수는 같은 ``CREATE OR REPLACE`` 정의, 권한은 같은 GRANT 문장) — 그래서 475에
   ``store_patch_sql``을 따로 얼리지 않는다. 그 포함 관계는 단위 시험이 문장 수준으로,
   ``tests/integration/test_ops_event_ledger.py``가 PG18에서 "475(+ACL 조정) 뒤
   ``store_patch_sql``을 두 번 돌려도 오류 없이 catalog가 그대로"로 고정한다 — 조정자가
   common 이관 절차대로 patch를 돌려도 아무것도 바뀌지 않는다. 이 재동결은 한 번뿐인
   예외다: 475가 배포된 뒤 common DDL이 바뀌면 사이드카를 고치지 않고 새 forward
   migration에 patch를 얼린다.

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
     직접 준다. **받아들인 절충: DB 수준의 runtime/정비 분리는 Map 구조상 성립하지 않는다** —
     API·Dagster가 같은 LOGIN이라 API 프로세스도 ``ops_event_advance_watermark``·
     ``ops_event_delete_purged``를 부를 수 있고(보존 하한 1시간이 최악을 묶는다) 완료된
     ``ops_action`` 행을 지울 수 있다(감사 보호 trigger의 정비 판정이 항상 참 — LOGIN이 정비 역할
     자신이고 schema owner의 member다). common ``store_upgrade_sql``의 겹침 검사는 **역할 이름**만
     비교하므로(``ktm_feature_runtime`` ≠ ``ktm_feature_service``) 통과한다 — 겹침이 없다는 뜻이
     아니다. 원장 우회(pending·txmark·``ops_event`` 직접 쓰기, sequence)는 여전히 권한으로 막힌다.
     dev10 감사 보호 함수의 "정비 역할은 만료 시도의 unknown 확정만" 제한은 **표 소유자의 member가
     아닌** 정비 역할에만 걸린다 — Map LOGIN은 schema owner의 member라 이 제한도 받지 않는다(API의
     ``ActionStore`` 전이가 막히지 않는 것도 같은 이유). 정비 LOGIN의 ``purge_older_than``(만료 시도
     unknown 확정 → 완료 행 삭제)과 runtime 열 권한(조정기 ``OPS_ACTION_RUNTIME_UPDATE_COLUMNS``)은
     통합 시험이 본다. 정비 LOGIN을 Manager와 나누는 후속은 ``tasks.md`` T-OPS-CONSOLE-MAINT-LOGIN —
     그때 ``LEDGER_MAINTENANCE_ROLES``만 옮긴다.
2. **458 퇴역**: topic revision 표·표식 표·deferred 적용 trigger·함수와 종전 ticket claim 표
   (``ops.ops_live_ticket_claims`` — common ``ops.ops_live_ticket_claim``이 대체)를 지운다. 원본 표
   일곱의 statement trigger(``trg_*_ops_live_revision``)는 지우고 ``trg_*_ops_live_event``로 다시
   만든다 — 이제 ``ops.emit_ops_live_topic_event('<topic>')``가 원장 이벤트 ``x.map.<topic>``을
   낸다.
3. **한 transaction·topic당 이벤트 하나(같은 key·data가 이어지면)**: 긴 적재 transaction은 statement
   trigger를 수천 번 부른다. 그래서 ``ops.emit_ops_live_event_once``가 topic마다 하나인
   transaction-local GUC ``ktm_live.x_map_<topic>``에 ``<txid>:<md5(key, data)>``를 적고, 바로 앞에
   낸 값과 같으면 ``emit_event``를 부르지 않는다. statement topic(key 고정)은 transaction당 하나,
   row topic은 같은 key·data가 이어지는 동안 하나다(job event 수천 행 → 그 job당 하나). GUC 이름
   수는 topic 수로 묶인다(pool된 backend에 key별 이름이 쌓이지 않는다). GUC는 subtransaction을 안다
   — savepoint를 되돌리면 그 안에서 낸 pending 행과 GUC 표식이 함께 사라지므로 바깥에서 다시 내고,
   풀면 둘 다 남는다. data가 달라지면(예: 같은 transaction 안의 상태 전이) 다시 낸다 — 마지막 상태로
   거르는 구독 필터가 이벤트를 놓치지 않는다. 이벤트는 commit 때 원장에 반영되므로 수신자는 언제나
   commit된 최종 상태를 다시 읽는다(무효화 신호).
4. **도메인 topic(한 사실 한 생산 지점)**: 연결별 snapshot polling이 만들던 topic에 row trigger를
   둔다. data는 식별자·상태·분류 코드뿐이다(자유 텍스트 없음, 설계 §10).

   - ``x.map.import_job``(key ``job_id``) — ``ops.import_jobs`` INSERT·DELETE, 그리고 의미 있는 열이
     바뀐 UPDATE만(heartbeat·진행률만 바뀐 갱신은 내지 않는다 — 실행 중 job마다 heartbeat
     transaction당 원장 행이 생기지 않게). run 연결이 바뀌면 옛 ``dagster_run_id``로 한 번 더 낸다
     (``unlinked``). data ``{job_id, job_kind, status, dagster_run_id, root_id, parent_job_id,
     request_id}``. ``dagster_run_id``는 실열 우선·payload 폴백(종전 live SQL과 같은 규칙),
     ``request_id``는 update-request job의 짝 요청(``uq_feature_update_requests_job_id``). 종전
     ``dagster_runs``·``dagster_run:<id>`` topic은 import job 연결에서만 파생됐으므로 이 topic이
     그것을 대신한다(Dagster 자체 run 변화는 PR2 브리지 ``dagster.run``).
   - ``x.map.import_job_event``(key ``job_id``) — ``ops.import_job_events`` INSERT·UPDATE. 보존
     삭제는 내지 않는다(화면 갱신 대상이 아니고 행 수가 크다).
   - ``x.map.feature_update_request``(key ``request_id``) — ``ops.feature_update_requests``
     INSERT·UPDATE. INSERT 때 짝 job의 ``x.map.import_job``도 ``request_id``를 실어 다시 낸다(job이
     요청 행보다 먼저 INSERT돼 그 ``created`` 이벤트에는 ``request_id``가 없다).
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

잠금·시간. 원본 표 일곱의 ``DROP TRIGGER``는 각 표에 **``ACCESS EXCLUSIVE``**(읽기도 막는다)를, 새
trigger의 ``CREATE TRIGGER``(원본 일곱·도메인 넷)는 ``SHARE ROW EXCLUSIVE``(쓰기와 충돌)를
commit까지 잡는다. 그래서 그
표들(``poi_cache_targets``·``provider_sync_state``·``data_integrity_violations`` 포함)의 읽기도 잠금
대기(최대 ``lock_timeout`` 5초)와 migration commit까지 멈출 수 있다 — writer drain 뒤에 돌리고(474와
같은 절차) 그 몇 초의 읽기 정지를 받아들인다. 문장 상한 30초.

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

#: 같은 transaction에서 topic마다 바로 앞에 낸 (key, data)와 같으면 다시 내지 않는다. 바깥
#: trigger 함수(SECURITY DEFINER)만 부른다. GUC 이름은 **topic마다 하나**
#: (`ktm_live.x_map_<topic>`)라 pool된 backend에 쌓이는 custom GUC 이름 수가 topic 수(8)로
#: 묶인다 — key별 이름을 만들지 않는다(적대 리뷰 A-M2).
_EMIT_ONCE_SQL: Final[str] = """
CREATE FUNCTION ops.emit_ops_live_event_once(
  p_topic text, p_key text, p_kind text, p_data jsonb
) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $fn$
DECLARE
  -- GUC 이름의 각 부분은 영문자로 시작해야 한다: x.map.import_job → ktm_live.x_map_import_job.
  v_guc text := 'ktm_live.' || pg_catalog.translate(p_topic, '.', '_');
  v_mark text := pg_catalog.pg_current_xact_id()::text || ':'
                 || pg_catalog.md5(p_key || pg_catalog.chr(31) || p_data::text);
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

#: import job 이벤트 data(식별자·상태·분류 코드). trigger 둘이 같은 모양을 쓴다.
_IMPORT_JOB_DATA_SQL: Final[str] = """
CREATE FUNCTION ops.import_job_live_data(r ops.import_jobs, p_request uuid) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $fn$
  SELECT pg_catalog.jsonb_build_object(
    'job_id', r.job_id,
    'job_kind', r.kind,
    'status', r.status,
    'dagster_run_id', COALESCE(
      r.dagster_run_id,
      NULLIF(COALESCE(r.payload ->> 'dagster_run_id', r.payload ->> 'run_id'), '')),
    'root_id', r.root_id,
    'parent_job_id', r.parent_job_id,
    'request_id', p_request)
$fn$
"""

_IMPORT_JOB_EVENT_SQL: Final[str] = f"""
CREATE FUNCTION ops.emit_import_job_live_event() RETURNS trigger
LANGUAGE plpgsql {_DEFINER} AS $fn$
DECLARE
  r ops.import_jobs%ROWTYPE;
  v_request uuid;
  v_kind text := CASE TG_OP WHEN 'INSERT' THEN 'created' WHEN 'DELETE' THEN 'deleted'
                 ELSE 'changed' END;
  v_old_run text;
BEGIN
  IF TG_OP = 'DELETE' THEN
    r := OLD;
  ELSE
    r := NEW;
  END IF;
  IF r.kind = 'c6c_cancel_probe' THEN
    -- C6c cancel-probe fixture는 운영 화면 어디에도 보이지 않는다(옛 live projection과 같은 제외).
    RETURN NULL;
  END IF;
  IF r.kind = 'feature_update_request' THEN
    SELECT request.request_id INTO v_request
      FROM ops.feature_update_requests AS request
     WHERE request.job_id = r.job_id;
  END IF;
  PERFORM ops.emit_ops_live_event_once(
    'x.map.import_job', r.job_id::text, v_kind,
    ops.import_job_live_data(r, v_request));
  IF TG_OP = 'UPDATE' THEN
    -- run 연결이 바뀌면 옛 run을 구독하던 화면(filter dagster_run_id=<옛 run>)도 알아야 한다.
    v_old_run := COALESCE(
      OLD.dagster_run_id,
      NULLIF(COALESCE(OLD.payload ->> 'dagster_run_id', OLD.payload ->> 'run_id'), ''));
    IF v_old_run IS NOT NULL
       AND v_old_run IS DISTINCT FROM (ops.import_job_live_data(r, v_request) ->> 'dagster_run_id')
    THEN
      PERFORM ops.emit_ops_live_event_once(
        'x.map.import_job', r.job_id::text, 'unlinked',
        ops.import_job_live_data(r, v_request)
          || pg_catalog.jsonb_build_object('dagster_run_id', v_old_run));
    END IF;
  END IF;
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
DECLARE
  job ops.import_jobs%ROWTYPE;
BEGIN
  PERFORM ops.emit_ops_live_event_once(
    'x.map.feature_update_request', NEW.request_id::text,
    CASE TG_OP WHEN 'INSERT' THEN 'created' ELSE 'changed' END,
    pg_catalog.jsonb_build_object('request_id', NEW.request_id, 'job_id', NEW.job_id));
  IF TG_OP = 'INSERT' THEN
    -- 짝 job은 이 요청 행보다 먼저 INSERT돼 그 'created' 이벤트에는 request_id가 없다. 요청이 생긴
    -- 시점에 job 이벤트를 request_id와 함께 다시 내 filter request_id=<id> 구독이 놓치지 않게 한다.
    SELECT * INTO job FROM ops.import_jobs WHERE job_id = NEW.job_id;
    IF FOUND THEN
      PERFORM ops.emit_ops_live_event_once(
        'x.map.import_job', job.job_id::text, 'changed',
        ops.import_job_live_data(job, NEW.request_id));
    END IF;
  END IF;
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

#: heartbeat·진행률만 바뀐 갱신(``heartbeat_at``·``progress``)은 이벤트를 내지 않는다 — 실행 중
#: job마다 heartbeat transaction당 원장 행 하나와 commit 꼬리 +3~4 ms가 생기기 때문이다(적대 리뷰
#: A-m6·B-M2). 진행률 막대는 단계·상태 전이와 화면의 REST 재조회 때 갱신된다. 단계·상태·연결
#: 식별자·종료 시각은 낸다.
_IMPORT_JOB_UPDATE_WHEN: Final[str] = (
    "OLD.status IS DISTINCT FROM NEW.status"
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
    "ops.import_job_live_data(ops.import_jobs, uuid)",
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
    _IMPORT_JOB_DATA_SQL,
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
