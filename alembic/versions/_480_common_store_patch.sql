-- ktm:statement
ALTER TABLE ops.ops_action ADD COLUMN IF NOT EXISTS resolved_by text NULL
-- ktm:statement
ALTER TABLE ops.ops_action ADD COLUMN IF NOT EXISTS resolved_request_id text NULL
-- ktm:statement
ALTER TABLE ops.ops_action ADD COLUMN IF NOT EXISTS resolution_actor text NULL
-- ktm:statement
ALTER TABLE ops.ops_action ADD COLUMN IF NOT EXISTS resolution_reason text NULL
-- ktm:statement
ALTER TABLE ops.ops_action DROP CONSTRAINT IF EXISTS ops_action_resolved_by_check
-- ktm:statement
ALTER TABLE ops.ops_action ADD CONSTRAINT ops_action_resolved_by_check CHECK (resolved_by IN ('requery', 'operator'))
-- ktm:statement
ALTER TABLE ops.ops_action DROP CONSTRAINT IF EXISTS ops_action_operator_resolution
-- ktm:statement
ALTER TABLE ops.ops_action ADD CONSTRAINT ops_action_operator_resolution CHECK ((resolved_by IS NOT DISTINCT FROM 'operator') = (resolution_actor IS NOT NULL) AND (resolution_reason IS NULL OR resolved_by = 'operator'))
-- ktm:statement
CREATE INDEX IF NOT EXISTS ops_action_target_idx ON ops.ops_action (target_kind, target_id, created_at DESC, id DESC)
-- ktm:statement
CREATE OR REPLACE FUNCTION ops.ops_action_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $fn$
BEGIN
  IF TG_OP = 'DELETE' THEN
    -- 첫 시도의 진행 중 거절만(lease 안 — 만료된 시도는 효과가 있었을 수 있다)
    IF OLD.state = 'in_progress' AND OLD.attempt = 1 AND OLD.lease_until >= pg_catalog.now() THEN
      RETURN OLD;
    END IF;
    IF OLD.state = 'done' AND ((pg_catalog.pg_has_role(current_user, 'ktm_feature_service', 'MEMBER')) OR pg_catalog.pg_has_role(
         current_user, (SELECT c.relowner FROM pg_catalog.pg_class c WHERE c.oid = TG_RELID),
         'MEMBER')) THEN
      RETURN OLD;  -- 보존 삭제(purge_older_than)는 정비 역할만
    END IF;
    RAISE EXCEPTION 'ops_action: 완료된 감사 행은 지울 수 없다'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- 확정 표시(재조회·운영자)는 unknown → 확정 전이에서만 붙는다(위조·떼기 금지).
  IF (NEW.resolved_by IS DISTINCT FROM OLD.resolved_by
      OR NEW.resolved_request_id IS DISTINCT FROM OLD.resolved_request_id
      OR NEW.resolution_actor IS DISTINCT FROM OLD.resolution_actor
      OR NEW.resolution_reason IS DISTINCT FROM OLD.resolution_reason)
     AND NOT (OLD.state = 'done' AND OLD.result = 'unknown' AND NEW.state = 'done'
              AND NEW.result IS DISTINCT FROM 'unknown'
              AND NEW.resolved_by IN ('requery', 'operator')) THEN
    RAISE EXCEPTION 'ops_action: 확정 표시는 unknown 확정에서만 바꿀 수 있다'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- 정비 역할(표 소유자 아님)은 purge 전 lease 만료 시도를 unknown(202)으로 확정하는 것만 한다.
  IF (pg_catalog.pg_has_role(current_user, 'ktm_feature_service', 'MEMBER')) AND NOT pg_catalog.pg_has_role(current_user,
       (SELECT c.relowner FROM pg_catalog.pg_class c WHERE c.oid = TG_RELID), 'MEMBER') THEN
    IF OLD.state = 'in_progress' AND OLD.lease_until < pg_catalog.now()
       AND NEW.state = 'done' AND NEW.result = 'unknown' AND NEW.http_status = 202
       AND NEW.attempt = OLD.attempt AND NEW.attempt_token IS NOT DISTINCT FROM OLD.attempt_token
       AND NEW.effect IS NOT DISTINCT FROM OLD.effect
       AND NEW.reason_code IS NOT DISTINCT FROM OLD.reason_code THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'ops_action: 정비 역할은 만료 시도의 unknown 확정만 할 수 있다'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- 같은 시도 안의 전이(renew·완료·lease 만료 확정·같은 시도의 늦은 확정): 시도·토큰 고정
  IF NEW.attempt = OLD.attempt AND NEW.attempt_token IS NOT DISTINCT FROM OLD.attempt_token
     AND ((OLD.state = 'in_progress' AND NEW.state = 'done')
          OR (OLD.state = 'in_progress' AND NEW.state = 'in_progress'
              AND OLD.lease_until >= pg_catalog.now())  -- 만료된 lease는 되살리지 않는다
          OR (OLD.state = 'done' AND OLD.result = 'unknown' AND NEW.state = 'done')) THEN
    RETURN NEW;
  END IF;
  -- recover: unknown → 새 시도(시도 +1, 새 토큰)
  IF OLD.state = 'done' AND OLD.result = 'unknown' AND NEW.state = 'in_progress'
     AND NEW.attempt = OLD.attempt + 1
     AND NEW.attempt_token IS DISTINCT FROM OLD.attempt_token THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'ops_action: 허용되지 않는 상태 전이 % → %', OLD.state, NEW.state
    USING ERRCODE = 'insufficient_privilege';
END
$fn$
-- ktm:statement
GRANT USAGE ON SCHEMA ops TO "ktm_feature_runtime"
-- ktm:statement
GRANT SELECT, INSERT, DELETE ON TABLE ops.ops_action TO "ktm_feature_runtime"
-- ktm:statement
GRANT UPDATE (state, result, http_status, effect, reason_code, lease_until, attempt, attempt_token, recovered_request_id, resolved_by, resolved_request_id, resolution_actor, resolution_reason, updated_at) ON TABLE ops.ops_action TO "ktm_feature_runtime"
-- ktm:statement
GRANT SELECT, INSERT ON TABLE ops.ops_log, ops.ops_request_log, ops.ops_call_log TO "ktm_feature_runtime"
-- ktm:statement
GRANT USAGE ON SCHEMA ops TO "ktm_feature_service"
-- ktm:statement
GRANT SELECT, DELETE ON TABLE ops.ops_action, ops.ops_log, ops.ops_request_log, ops.ops_call_log TO "ktm_feature_service"
-- ktm:statement
GRANT UPDATE (state, result, http_status, lease_until, updated_at) ON TABLE ops.ops_action TO "ktm_feature_service"
