"""462: ADR-133 — 다중 원천 Feature의 base field는 대표 원천만 쓴다.

Revision ID: 462_representative_base_writes
Revises: 461_source_entity_withdrawal

왜 필요한가. ``feature.apply_provider_feature_field_patch``는 base ledger
(``feature_base_field_values``)를 field_path마다 "마지막 쓰기 승리"로 갱신했다. 대표 원천(ADR-125
``feature_primary_sources``)도 master 여부도 보지 않았다. primary 원천이 둘 이상인 Feature에서 두
원천이 모두 같은 Feature로 관측을 보내면 이름·좌표·주소·``place_kind``·``facility_info``(그 안의
``visitor_info``)·``urls``가 적재 순서에 따라 뒤집힌다. 460은 override↔원천의 ``visitor_info``
소유만 정했고 원천↔원천은 다루지 않았다.

무엇을 하는가.

1. 표 ``feature.feature_secondary_source_fields`` — Feature × 대표가 **아닌** 원천의 마지막 field
   관측(``field_values``·``geometry_wkt`` — provider patch payload 그대로, field 단위 병합). FK는
   그 연결(``source_links`` PK)에 ``ON DELETE CASCADE ON UPDATE CASCADE`` — 연결이 사라지면 같이
   지워지고, 병합이 연결을 master로 옮기면 관측도 따라간다. 보조 원천의 ``visitor_info``는 여기
   ``field_values -> 'place.facility_info' -> 'visitor_info'``로 남는다(ADR-133 결정 3).
2. ``apply_provider_feature_field_patch``(본문 SHA-256 고정, 바늘 둘): source evidence·Feature 행
   잠금·revision 확인 뒤 **대표 원천이 따로 있으면** 관측을 1의 표에 병합하고 base·effective는
   건드리지 않고 끝낸다(``o_applied_field_count = 0``, revision 그대로). 대표 원천(또는 대표가 없는
   Feature)이면 종전대로 쓰되, 먼저 base를 가진 다른 연결 원천의 값을 1의 표로 옮겨 둔다(밀려나는
   원천의 관측을 잃지 않는다).
3. 대표 원천 규칙(``feature_primary_source_rule``)에 철회를 더한다 — **철회되지 않은** primary를
   먼저, 그 안에서 종전처럼 가장 먼저 붙은 것. ``source_entities.withdrawn_at``의 유무가 바뀌면
   (461 철회·재관측 해제) 행 trigger가 그 원천의 primary Feature들을 다시 계산한다.
4. 대표가 바뀌면(병합·분리·연결 삭제·철회) 행 trigger가 그 Feature를 재투영 대기열
   ``feature.feature_base_reprojection_queue``에 넣고, P를 쥔 writer(적재·병합·은퇴)가 같은
   transaction 끝에서 ``feature.drain_feature_base_reprojection``으로 비운다 — 새 대표의 관측(1의
   표, 없으면 그 원천이 base를 쓴 다른 같은 kind Feature — 병합 뒤 claim이 남은 loser)으로
   base·effective를 다시 투영한다. 그 관측의 record가 지금 head와 같고 dataset이 활성일 때만 —
   아니면 새 대표의 다음 관측이 base를 쓴다. trigger에서 바로 하지 않는 것은 provider patch가
   protocol gate P를 맨 먼저 잡아야 하기 때문이다(대표를 바꾸는 쓰기는 이미 행 잠금 뒤다).
5. 배포 시점 정리: primary가 둘 이상인 Feature의 비대표 원천에 대해 1의 표를 base ledger에서
   채우고(그 원천의 base 행이 가장 많은 같은 kind Feature에서), 철회 원천이 대표였던 Feature는 3의
   규칙으로 다시 계산하고, base에 대표가 아닌 원천 값이 섞인 Feature는 4로 다시 투영한다(대표의
   관측은 같은 규칙으로 찾는다).
6. (Python) 적재가 claim Feature에 쓴 관측을 그 원천이 primary로 붙은 다른 Feature에도 보낸다 —
   병합은 연결만 옮기고 claim은 loser에 남으므로 병합된 원천의 관측이 master에 닿지 않았다.

잠금·시간. 표·함수·procedure 교체는 뜨거운 표 잠금이 없다. trigger 생성은
``source_entities``·``feature_primary_sources``에 ``SHARE ROW EXCLUSIVE``(``lock_timeout`` 5초 —
진행 중인 적재가 있으면 통째로 되돌아간다, 다시 돌린다). 채우기는 다중 primary Feature(prod 817)와
base가 섞인 Feature(prod 1)만 본다. ``statement_timeout``은 기존 값과 상한 중 작은 값.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다. forward-only.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import text

from alembic import op

revision: str = "462_representative_base_writes"
down_revision: str | Sequence[str] | None = "461_source_entity_withdrawal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"
_STATE_OWNER: Final[str] = "ktm_feature_state_procedure_owner"

_CREATE_TABLE_SQL: Final[str] = """
CREATE TABLE feature.feature_secondary_source_fields (
    feature_id uuid NOT NULL,
    source_entity_key text NOT NULL,
    provider_dataset_id bigint NOT NULL,
    source_record_key text NOT NULL,
    source_raw_payload_hash text NOT NULL,
    field_values jsonb NOT NULL,
    geometry_wkt jsonb NOT NULL,
    observed_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pk_feature_secondary_source_fields PRIMARY KEY (feature_id, source_entity_key),
    CONSTRAINT ck_feature_secondary_source_fields_shape CHECK (
        jsonb_typeof(field_values) = 'object'
        AND jsonb_typeof(geometry_wkt) = 'object'
        AND btrim(source_raw_payload_hash) <> ''
    ),
    CONSTRAINT fk_feature_secondary_source_fields_link
        FOREIGN KEY (feature_id, source_entity_key)
        REFERENCES provider_sync.source_links (feature_id, source_entity_key)
        ON DELETE CASCADE ON UPDATE CASCADE
)
"""

_TABLE_GRANTS_SQL: Final[tuple[str, ...]] = (
    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE feature.feature_secondary_source_fields "
    "TO " + _STATE_OWNER,
    # 대표 원천 판정(2)·재투영(4)이 읽는다.
    "GRANT SELECT ON TABLE feature.feature_primary_sources TO " + _STATE_OWNER,
    "GRANT SELECT, UPDATE, DELETE ON TABLE feature.feature_base_reprojection_queue TO "
    + _STATE_OWNER,
)

#: 대표 원천 규칙(ADR-125 결정 1 + ADR-133 결정 4). 열은 459와 같다 — ``CREATE OR REPLACE``.
_RULE_VIEW_SQL: Final[str] = """
CREATE OR REPLACE VIEW feature.feature_primary_source_rule AS
SELECT DISTINCT ON (sl.feature_id)
    sl.feature_id,
    sl.source_entity_key,
    se.provider_dataset_id,
    pd.provider
FROM provider_sync.source_links AS sl
JOIN provider_sync.source_entities AS se
  ON se.source_entity_key = sl.source_entity_key
JOIN provider_sync.provider_datasets AS pd
  ON pd.provider_dataset_id = se.provider_dataset_id
WHERE sl.source_role = 'primary'
ORDER BY sl.feature_id, (se.withdrawn_at IS NOT NULL), sl.created_at,
         sl.source_entity_key COLLATE "C"
"""

#: 한 원천이 한 Feature의 base ledger에 남긴 값을 provider patch payload 모양으로 되돌린다
#: (``revoke_feature_field_overrides``의 재구성과 같은 식). 값 행이 없으면 모두 NULL.
_BASE_SNAPSHOT_FUNCTION_SQL: Final[str] = """
CREATE FUNCTION feature.provider_base_fields_of_source(
    p_feature_id uuid, p_source_entity_key text,
    OUT o_field_values jsonb, OUT o_geometry_wkt jsonb, OUT o_provider_dataset_id bigint,
    OUT o_source_record_key text, OUT o_source_raw_payload_hash text,
    OUT o_observed_at timestamp with time zone
)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
SELECT COALESCE(jsonb_object_agg(base.field_path, base.value_json)
                FILTER (WHERE registry.value_kind <> 'geometry'), '{}'::jsonb),
       COALESCE(jsonb_object_agg(
                base.field_path,
                CASE WHEN base.value_json = 'null'::jsonb THEN 'null'::jsonb
                     ELSE to_jsonb(x_extension.st_astext(base.value_geometry)) END
            ) FILTER (WHERE registry.value_kind = 'geometry'), '{}'::jsonb),
       (array_agg(base.provider_dataset_id ORDER BY base.observed_at DESC, base.field_path))[1],
       (array_agg(base.source_record_key ORDER BY base.observed_at DESC, base.field_path))[1],
       (array_agg(base.source_raw_payload_hash ORDER BY base.observed_at DESC, base.field_path))[1],
       max(base.observed_at)
FROM feature.feature_base_field_values AS base
JOIN ops.feature_override_field_paths AS registry USING (field_path)
WHERE base.feature_id = p_feature_id
  AND base.source_entity_key = p_source_entity_key
HAVING count(*) > 0
$$
"""

#: 대표 원천이 base를 쓰기 직전 — base를 가진 **다른** 연결 원천의 값을 보조 관측으로 옮긴다.
#: 이미 보조 관측이 있으면 그것이 더 새것이다(그 원천이 대표가 아니게 된 뒤의 관측) — 그 값이
#: 이긴다(``base || 보조``). 연결이 없는 원천(지운 연결의 옛 base 행)은 옮기지 않는다(FK).
_CAPTURE_FUNCTION_SQL: Final[str] = """
CREATE FUNCTION feature.capture_displaced_base_sources(p_feature_id uuid, p_writer text)
    RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
DECLARE
    v_source text;
    v_snapshot record;
    v_count integer := 0;
BEGIN
    FOR v_source IN
        SELECT DISTINCT base.source_entity_key
          FROM feature.feature_base_field_values AS base
         WHERE base.feature_id = p_feature_id
           AND base.source_entity_key <> p_writer
           AND EXISTS (
               SELECT 1 FROM provider_sync.source_links AS link
                WHERE link.feature_id = p_feature_id
                  AND link.source_entity_key = base.source_entity_key
           )
         ORDER BY base.source_entity_key
    LOOP
        SELECT * INTO v_snapshot
          FROM feature.provider_base_fields_of_source(p_feature_id, v_source);
        CONTINUE WHEN v_snapshot.o_provider_dataset_id IS NULL;
        INSERT INTO feature.feature_secondary_source_fields AS secondary (
            feature_id, source_entity_key, provider_dataset_id, source_record_key,
            source_raw_payload_hash, field_values, geometry_wkt, observed_at
        ) VALUES (
            p_feature_id, v_source, v_snapshot.o_provider_dataset_id,
            v_snapshot.o_source_record_key, v_snapshot.o_source_raw_payload_hash,
            v_snapshot.o_field_values, v_snapshot.o_geometry_wkt, v_snapshot.o_observed_at
        ) ON CONFLICT (feature_id, source_entity_key) DO UPDATE
        SET field_values = EXCLUDED.field_values || secondary.field_values,
            geometry_wkt = EXCLUDED.geometry_wkt || secondary.geometry_wkt,
            updated_at = clock_timestamp();
        v_count := v_count + 1;
    END LOOP;
    RETURN v_count;
END;
$$
"""

#: 대표 원천의 관측으로 base·effective를 다시 투영한다. 관측은 ① 이 Feature에 남은 그 원천의 보조
#: 관측, 없으면 ② 그 원천이 base를 쓴 다른 같은 kind Feature(base 행이 가장 많은 것 — 병합 뒤 그
#: 원천의 claim이 가리키는 loser) 순서로 찾는다. 이 Feature의 base가 이미 전부 대표 것이고 ①이
#: 없으면 할 일이 없다. 관측의 record가 지금 head이고 dataset이 활성일 때만 쓴다 — provider patch
#: procedure의 증거 잠금이 같은 조건을 다시 검사한다(먼저 거르는 것은 commit 시점 trigger가 오류로
#: transaction을 죽이지 않게 하려는 것). 대표 경로의 patch가 밀려나는 원천을 보조 관측으로 옮기고,
#: 쓴 field를 대표의 보조 관측에서 걷는다.
_REPROJECT_FUNCTION_SQL: Final[str] = """
CREATE FUNCTION feature.reproject_feature_base_from_representative(p_feature_id uuid)
    RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
DECLARE
    v_representative text;
    v_dataset bigint;
    v_kind text;
    v_revision bigint;
    v_record text;
    v_values jsonb;
    v_geometry jsonb;
    v_donor uuid;
    v_feature_id uuid;
    v_row_revision bigint;
    v_applied integer;
BEGIN
    SELECT ps.source_entity_key, ps.provider_dataset_id INTO v_representative, v_dataset
      FROM feature.feature_primary_sources AS ps
     WHERE ps.feature_id = p_feature_id;
    IF v_representative IS NULL THEN
        RETURN false;
    END IF;
    SELECT f.kind, f.row_revision INTO v_kind, v_revision
      FROM feature.features AS f
     WHERE f.feature_id = p_feature_id;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    SELECT secondary.source_record_key, secondary.field_values, secondary.geometry_wkt
      INTO v_record, v_values, v_geometry
      FROM feature.feature_secondary_source_fields AS secondary
     WHERE secondary.feature_id = p_feature_id
       AND secondary.source_entity_key = v_representative;
    IF NOT FOUND THEN
        IF NOT EXISTS (
            SELECT 1 FROM feature.feature_base_field_values AS base
             WHERE base.feature_id = p_feature_id
               AND base.source_entity_key <> v_representative
        ) THEN
            RETURN false;
        END IF;
        SELECT donor.feature_id INTO v_donor
          FROM (
              SELECT base.feature_id, count(*) AS field_count, max(base.observed_at) AS seen
                FROM feature.feature_base_field_values AS base
                JOIN feature.features AS f ON f.feature_id = base.feature_id
               WHERE base.provider_dataset_id = v_dataset
                 AND base.source_entity_key = v_representative
                 AND base.feature_id <> p_feature_id
                 AND f.kind = v_kind
               GROUP BY base.feature_id
          ) AS donor
         ORDER BY donor.field_count DESC, donor.seen DESC, donor.feature_id
         LIMIT 1;
        IF v_donor IS NULL THEN
            RETURN false;
        END IF;
        SELECT snapshot.o_source_record_key, snapshot.o_field_values, snapshot.o_geometry_wkt
          INTO v_record, v_values, v_geometry
          FROM feature.provider_base_fields_of_source(v_donor, v_representative) AS snapshot;
    END IF;
    IF v_record IS NULL
       OR (v_values = '{}'::jsonb AND v_geometry = '{}'::jsonb) THEN
        RETURN false;
    END IF;
    IF NOT EXISTS (
        SELECT 1
          FROM provider_sync.source_entity_heads AS head
          JOIN provider_sync.source_entities AS entity
            ON entity.source_entity_key = head.source_entity_key
          JOIN provider_sync.provider_datasets AS dataset
            ON dataset.provider_dataset_id = entity.provider_dataset_id
         WHERE head.source_entity_key = v_representative
           AND head.current_source_record_key = v_record
           AND dataset.provider_dataset_id = v_dataset
           AND dataset.is_active
    ) THEN
        RETURN false;
    END IF;
    CALL feature.apply_provider_feature_field_patch(
        p_feature_id, v_dataset, v_representative, v_record, v_revision,
        v_values, v_geometry, v_feature_id, v_row_revision, v_applied
    );
    RETURN true;
END;
$$
"""

#: 대표가 바뀐 Feature를 재투영 대기열에 넣는다(행 trigger — 표 쓰기 하나뿐). 재투영 자체는
#: trigger에서 하지 않는다 — provider patch는 protocol gate P를 맨 먼저 잡아야 하는데(ADR-115·117,
#: ``tests/lint/test_feature_write_lock_order.py``) 대표를 바꾸는 쓰기는 이미 행 잠금을 쥔 뒤다. P를
#: 쥔 writer가 끝에서 ``drain_feature_base_reprojection``으로 비운다.
_QUEUE_TABLE_SQL: Final[str] = """
CREATE TABLE feature.feature_base_reprojection_queue (
    feature_id uuid NOT NULL,
    queued_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pk_feature_base_reprojection_queue PRIMARY KEY (feature_id)
)
"""

_QUEUE_TRIGGER_FUNCTION_SQL: Final[str] = """
CREATE FUNCTION feature.queue_feature_base_reprojection() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
BEGIN
    INSERT INTO feature.feature_base_reprojection_queue (feature_id)
    VALUES (NEW.feature_id)
    ON CONFLICT (feature_id) DO NOTHING;
    RETURN NULL;
END;
$$
"""

#: 대기열을 비운다 — P를 먼저 잡고(이미 쥐었으면 재진입), 대기 행을 ``feature_id`` 순서로 잠가
#: 지운 뒤 하나씩 다시 투영한다. 다른 transaction이 잠근 행은 건너뛴다(그쪽이 비운다). 재투영할
#: 수 없던 Feature(대표 관측이 head가 아님 등)도 지운다 — 새 대표의 다음 관측이 base를 쓴다.
_DRAIN_PROCEDURE_SQL: Final[str] = """
CREATE PROCEDURE feature.drain_feature_base_reprojection(
    IN p_limit integer, OUT o_reprojected integer
)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
DECLARE
    v_ids uuid[];
    v_id uuid;
BEGIN
    PERFORM ops.lock_scoped_feature_write_protocol(true);
    o_reprojected := 0;
    IF p_limit IS NULL OR p_limit < 1 THEN
        RAISE EXCEPTION 'reprojection drain limit must be positive' USING ERRCODE = '23514';
    END IF;
    v_ids := ARRAY(
        SELECT queued.feature_id
          FROM feature.feature_base_reprojection_queue AS queued
         ORDER BY queued.feature_id
         LIMIT p_limit
           FOR UPDATE SKIP LOCKED
    );
    IF cardinality(v_ids) = 0 THEN
        RETURN;
    END IF;
    DELETE FROM feature.feature_base_reprojection_queue AS queued
     WHERE queued.feature_id = ANY(v_ids);
    FOREACH v_id IN ARRAY v_ids LOOP
        IF feature.reproject_feature_base_from_representative(v_id) THEN
            o_reprojected := o_reprojected + 1;
        END IF;
    END LOOP;
END;
$$
"""

#: 철회 유무가 바뀐 원천의 primary Feature들 대표를 다시 계산한다(규칙이 철회를 본다).
_WITHDRAWAL_SYNC_FUNCTION_SQL: Final[str] = """
CREATE FUNCTION feature.sync_feature_primary_source_withdrawal() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
DECLARE
    v_feature_ids uuid[];
BEGIN
    SELECT array_agg(DISTINCT link.feature_id ORDER BY link.feature_id) INTO v_feature_ids
      FROM provider_sync.source_links AS link
     WHERE link.source_entity_key = NEW.source_entity_key
       AND link.source_role = 'primary';
    IF v_feature_ids IS NOT NULL THEN
        PERFORM feature.refresh_feature_primary_sources(v_feature_ids);
    END IF;
    RETURN NULL;
END;
$$
"""

_STATE_OWNED_FUNCTIONS: Final[tuple[str, ...]] = (
    _BASE_SNAPSHOT_FUNCTION_SQL,
    _CAPTURE_FUNCTION_SQL,
    _REPROJECT_FUNCTION_SQL,
    _DRAIN_PROCEDURE_SQL,
)

_REVOKE_STATE_FUNCTION_SQL: Final[tuple[str, ...]] = (
    "REVOKE ALL ON FUNCTION feature.provider_base_fields_of_source(uuid,text) FROM PUBLIC",
    "REVOKE ALL ON FUNCTION feature.capture_displaced_base_sources(uuid,text) FROM PUBLIC",
    "REVOKE ALL ON FUNCTION feature.reproject_feature_base_from_representative(uuid) FROM PUBLIC",
    # 배포 정리(5)가 스키마 소유 롤로 부른다.
    "GRANT EXECUTE ON FUNCTION feature.reproject_feature_base_from_representative(uuid) TO "
    + _SCHEMA_OWNER,
    # 적재·병합·은퇴 writer가 끝에서 부른다(런타임 권한은 ``runtime_privileges``가 조정한다).
    "REVOKE ALL ON PROCEDURE feature.drain_feature_base_reprojection(integer) FROM PUBLIC",
    "GRANT EXECUTE ON FUNCTION feature.provider_base_fields_of_source(uuid,text) TO "
    + _SCHEMA_OWNER,
)

_REVOKE_SCHEMA_FUNCTION_SQL: Final[tuple[str, ...]] = (
    "REVOKE ALL ON FUNCTION feature.queue_feature_base_reprojection() FROM PUBLIC",
    "REVOKE ALL ON FUNCTION feature.sync_feature_primary_source_withdrawal() FROM PUBLIC",
)

# -- apply_provider_feature_field_patch 바늘 -------------------------------------------------

_PATCH_DECLARE_OLD: Final[str] = """    v_preserved_notice_start jsonb;
BEGIN
"""
_PATCH_DECLARE_NEW: Final[str] = """    v_preserved_notice_start jsonb;
    v_representative text;
BEGIN
"""

_PATCH_GATE_OLD: Final[str] = """    v_base_revision := v_feature.row_revision + 1;
"""
_PATCH_GATE_NEW: Final[str] = """    v_base_revision := v_feature.row_revision + 1;
    -- 462 ADR-133: base는 대표 원천만 쓴다. 다른 원천의 관측은 원천별 보조 관측으로 둔다.
    SELECT ps.source_entity_key INTO v_representative
      FROM feature.feature_primary_sources AS ps
     WHERE ps.feature_id = p_feature_id;
    IF v_representative IS NOT NULL AND v_representative <> p_source_entity_key THEN
        INSERT INTO feature.feature_secondary_source_fields AS secondary (
            feature_id, source_entity_key, provider_dataset_id, source_record_key,
            source_raw_payload_hash, field_values, geometry_wkt, observed_at
        ) VALUES (
            p_feature_id, p_source_entity_key, p_provider_dataset_id, p_source_record_key,
            v_source_hash, p_values, p_geometry_wkt, clock_timestamp()
        ) ON CONFLICT (feature_id, source_entity_key) DO UPDATE
        SET provider_dataset_id = EXCLUDED.provider_dataset_id,
            source_record_key = EXCLUDED.source_record_key,
            source_raw_payload_hash = EXCLUDED.source_raw_payload_hash,
            field_values = secondary.field_values || EXCLUDED.field_values,
            geometry_wkt = secondary.geometry_wkt || EXCLUDED.geometry_wkt,
            observed_at = EXCLUDED.observed_at,
            updated_at = clock_timestamp();
        o_feature_id := p_feature_id;
        o_row_revision := v_feature.row_revision;
        o_applied_field_count := 0;
        RETURN;
    END IF;
    -- 대표가 쓰기 전에 밀려나는 원천의 base 값을 보조 관측으로 옮기고, 이번에 쓰는 field는
    -- 대표 자신의 보조 관측(대표가 되기 전 값)에서 걷는다 — 재투영이 더 새 값을 덮지 않게.
    PERFORM feature.capture_displaced_base_sources(p_feature_id, p_source_entity_key);
    UPDATE feature.feature_secondary_source_fields AS secondary
       SET field_values = secondary.field_values - ARRAY(SELECT jsonb_object_keys(p_values)),
           geometry_wkt = secondary.geometry_wkt - ARRAY(SELECT jsonb_object_keys(p_geometry_wkt)),
           updated_at = clock_timestamp()
     WHERE secondary.feature_id = p_feature_id
       AND secondary.source_entity_key = p_source_entity_key;
    DELETE FROM feature.feature_secondary_source_fields AS secondary
     WHERE secondary.feature_id = p_feature_id
       AND secondary.source_entity_key = p_source_entity_key
       AND secondary.field_values = '{}'::jsonb
       AND secondary.geometry_wkt = '{}'::jsonb;
"""

#: 461 head 본문(= 426 사이드카 + 460 바늘)의 SHA-256과 바늘(옛, 새). 다르면 멈춘다.
_PATCH_SIGNATURE: Final[str] = (
    "feature.apply_provider_feature_field_patch(uuid,bigint,text,text,bigint,jsonb,jsonb)"
)
_PATCH_BODY_SHA256: Final[str] = (
    "fd0800766006f4e7904c240a0d6dbc3161b28bffd2be68d04c919229904805d8"
)
PATCH_EDITS: Final[tuple[tuple[str, str], ...]] = (
    (_PATCH_DECLARE_OLD, _PATCH_DECLARE_NEW),
    (_PATCH_GATE_OLD, _PATCH_GATE_NEW),
)

_CATALOG_SQL: Final[str] = """SELECT r.rolname AS owner,p.prokind::text AS kind,p.prosecdef,
 l.lanname AS language,p.proconfig AS config,p.proacl::text[] AS acl,
 p.prosrc AS body,pg_get_functiondef(p.oid) AS definition
 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner JOIN pg_language l ON l.oid=p.prolang
 WHERE p.oid=to_regprocedure(:signature)
"""
_PRESERVED: Final[tuple[str, ...]] = ("owner", "kind", "prosecdef", "language", "config", "acl")


def edited_patch_body(body: str) -> str:
    """461 head 본문 → 462 본문. 시험이 같은 바늘을 얹는다(복사하지 않는다)."""
    if hashlib.sha256(body.encode()).hexdigest() != _PATCH_BODY_SHA256:
        raise RuntimeError("461 body changed: " + _PATCH_SIGNATURE)
    for old, new in PATCH_EDITS:
        if body.count(old) != 1:
            raise RuntimeError("462 edit anchor is not unique: " + _PATCH_SIGNATURE)
        body = body.replace(old, new, 1)
    return body


# -- 배포 시점 정리 ---------------------------------------------------------------------------

#: 보조 관측을 채울 (Feature, 원천) — primary가 둘 이상인 Feature의 비대표 원천. 값은 그 원천의
#: base 행이 가장 많은 **같은 kind** Feature(동률이면 최근 관측, 이 Feature 자신도 후보)에서
#: 읽는다 — 병합 뒤 그 원천의 관측이 쌓이는 곳은 보통 그 원천의 claim Feature다(ADR-133 배경
#: 실측). base가 섞인 Feature의 대표 원천 값은 재투영 함수가 같은 규칙으로 찾는다.
_BACKFILL_SQL: Final[str] = """
WITH multi AS (
    SELECT link.feature_id
      FROM provider_sync.source_links AS link
     WHERE link.source_role = 'primary'
     GROUP BY link.feature_id
    HAVING count(*) > 1
), pairs AS (
    SELECT link.feature_id, link.source_entity_key, entity.provider_dataset_id, f.kind
      FROM provider_sync.source_links AS link
      JOIN feature.feature_primary_sources AS ps ON ps.feature_id = link.feature_id
      JOIN provider_sync.source_entities AS entity
        ON entity.source_entity_key = link.source_entity_key
      JOIN feature.features AS f ON f.feature_id = link.feature_id
     WHERE link.source_role = 'primary'
       AND link.source_entity_key <> ps.source_entity_key
       AND link.feature_id IN (SELECT feature_id FROM multi)
), donors AS (
    SELECT DISTINCT ON (pairs.feature_id, pairs.source_entity_key)
           pairs.feature_id, pairs.source_entity_key, base.feature_id AS donor_id
      FROM pairs
      JOIN feature.feature_base_field_values AS base
        ON base.provider_dataset_id = pairs.provider_dataset_id
       AND base.source_entity_key = pairs.source_entity_key
      JOIN feature.features AS donor ON donor.feature_id = base.feature_id
     WHERE donor.kind = pairs.kind
     GROUP BY pairs.feature_id, pairs.source_entity_key, base.feature_id
     ORDER BY pairs.feature_id, pairs.source_entity_key,
              count(*) DESC, max(base.observed_at) DESC, base.feature_id
)
INSERT INTO feature.feature_secondary_source_fields (
    feature_id, source_entity_key, provider_dataset_id, source_record_key,
    source_raw_payload_hash, field_values, geometry_wkt, observed_at
)
SELECT donors.feature_id, donors.source_entity_key, snapshot.o_provider_dataset_id,
       snapshot.o_source_record_key, snapshot.o_source_raw_payload_hash,
       snapshot.o_field_values, snapshot.o_geometry_wkt, snapshot.o_observed_at
  FROM donors
  CROSS JOIN LATERAL feature.provider_base_fields_of_source(
      donors.donor_id, donors.source_entity_key
  ) AS snapshot
 WHERE snapshot.o_provider_dataset_id IS NOT NULL
ORDER BY donors.feature_id, donors.source_entity_key
ON CONFLICT (feature_id, source_entity_key) DO NOTHING
"""

#: 규칙이 철회를 보게 됐다 — 철회된 primary가 있는 Feature의 대표를 다시 계산한다.
_REFRESH_WITHDRAWN_SQL: Final[str] = """
SELECT feature.refresh_feature_primary_sources(ARRAY(
    SELECT DISTINCT link.feature_id
      FROM provider_sync.source_links AS link
      JOIN provider_sync.source_entities AS entity
        ON entity.source_entity_key = link.source_entity_key
     WHERE link.source_role = 'primary'
       AND entity.withdrawn_at IS NOT NULL
     ORDER BY link.feature_id
))
"""

#: base에 대표가 아닌 원천 값이 섞인 Feature를 대표의 저장 관측으로 다시 투영한다.
_REPROJECT_MIXED_SQL: Final[str] = """
SELECT count(*) FILTER (WHERE feature.reproject_feature_base_from_representative(mixed.feature_id))
  FROM (
      SELECT DISTINCT base.feature_id
        FROM feature.feature_base_field_values AS base
        JOIN feature.feature_primary_sources AS ps ON ps.feature_id = base.feature_id
       WHERE ps.source_entity_key IS NOT NULL
         AND base.source_entity_key <> ps.source_entity_key
       ORDER BY base.feature_id
  ) AS mixed
"""

#: trigger — 두 표를 한 번에 잠근다(``source_entities`` → ``feature_primary_sources``: 적재가
#: entity를 먼저 쓰고 그 trigger가 사본 행을 잠그는 순서와 같다).
_TRIGGER_SQL: Final[tuple[str, ...]] = (
    "LOCK TABLE provider_sync.source_entities, feature.feature_primary_sources "
    "IN SHARE ROW EXCLUSIVE MODE",
    "CREATE TRIGGER trg_source_entities_primary_source_withdrawal "
    "AFTER UPDATE OF withdrawn_at ON provider_sync.source_entities "
    "FOR EACH ROW WHEN ((OLD.withdrawn_at IS NULL) IS DISTINCT FROM (NEW.withdrawn_at IS NULL)) "
    "EXECUTE FUNCTION feature.sync_feature_primary_source_withdrawal()",
    "ALTER TABLE provider_sync.source_entities "
    "ENABLE ALWAYS TRIGGER trg_source_entities_primary_source_withdrawal",
    "CREATE TRIGGER trg_feature_primary_sources_queue_reprojection "
    "AFTER UPDATE ON feature.feature_primary_sources FOR EACH ROW "
    "WHEN (OLD.source_entity_key IS NOT NULL AND NEW.source_entity_key IS NOT NULL "
    "AND OLD.source_entity_key <> NEW.source_entity_key) "
    "EXECUTE FUNCTION feature.queue_feature_base_reprojection()",
    "ALTER TABLE feature.feature_primary_sources "
    "ENABLE ALWAYS TRIGGER trg_feature_primary_sources_queue_reprojection",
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
        '462_representative_base_writes'
    ))
"""

#: 마무리 정적 문장. 소유자 롤로 끝난다(alembic_version 갱신 권한).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

_LOCK_TIMEOUT_MS: Final[int] = 1000
#: trigger 생성(``SHARE ROW EXCLUSIVE``) — 진행 중인 적재를 이만큼만 기다린다.
_TRIGGER_LOCK_TIMEOUT_MS: Final[int] = 5000
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 300000


def _catalog(bind: Any) -> Any:
    row = bind.execute(text(_CATALOG_SQL), {"signature": _PATCH_SIGNATURE}).mappings().one_or_none()
    if row is None:
        raise RuntimeError("462 signature not found: " + _PATCH_SIGNATURE)
    return row


def upgrade() -> None:
    """보조 관측 표·대표 판정 gate·재투영 trigger를 만들고 기존 다중 원천 Feature를 정리한다."""
    bind = op.get_bind()
    # 435·458·460과 같은 관례: 기존 값과 상한 중 작은 값(0 = 무제한이면 상한), 끝에 되돌린다.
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

    # 1. 표·권한·규칙(스키마 소유).
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    bind.execute(text(_CREATE_TABLE_SQL))
    bind.execute(text(_QUEUE_TABLE_SQL))
    for statement in _TABLE_GRANTS_SQL:
        bind.execute(text(statement))
    bind.execute(text(_RULE_VIEW_SQL))

    # 2. procedure 소유자의 함수와 provider patch 교체.
    prior = _catalog(bind)
    if (
        prior["owner"] != _STATE_OWNER
        or prior["kind"] != "p"
        or not prior["prosecdef"]
        or prior["language"] != "plpgsql"
        or prior["definition"].count(prior["body"]) != 1
    ):
        raise RuntimeError("462 owner/kind/security/definition changed: " + _PATCH_SIGNATURE)
    planned_body = edited_patch_body(str(prior["body"]))
    planned = str(prior["definition"]).replace(str(prior["body"]), planned_body, 1)
    granted = not bool(
        bind.scalar(
            text("SELECT has_schema_privilege(:owner,'feature','CREATE')"),
            {"owner": _STATE_OWNER},
        )
    )
    if granted:
        bind.execute(text("GRANT CREATE ON SCHEMA feature TO " + _STATE_OWNER))
    bind.execute(text("SET ROLE " + _STATE_OWNER))
    for statement in _STATE_OWNED_FUNCTIONS:
        bind.execute(text(statement))
    for statement in _REVOKE_STATE_FUNCTION_SQL:
        bind.execute(text(statement))
    bind.execute(text(planned))
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    after = _catalog(bind)
    for key in _PRESERVED:
        if prior[key] != after[key]:
            raise RuntimeError("462 replacement metadata changed: " + key)
    if after["body"] != planned_body:
        raise RuntimeError("462 replacement body differs from its plan: " + _PATCH_SIGNATURE)
    if granted:
        bind.execute(text("REVOKE CREATE ON SCHEMA feature FROM " + _STATE_OWNER))

    # 3. 스키마 소유 trigger 함수.
    bind.execute(text(_QUEUE_TRIGGER_FUNCTION_SQL))
    bind.execute(text(_WITHDRAWAL_SYNC_FUNCTION_SQL))
    for statement in _REVOKE_SCHEMA_FUNCTION_SQL:
        bind.execute(text(statement))

    # 4. 배포 시점 정리 — 보조 관측 채우기 → 철회 반영 → 섞인 base 재투영. trigger를 만들기 전이라
    #    여기서 대표가 바뀌어도 대기열에 쌓이지 않는다(마지막 단계가 직접 한다).
    bind.execute(text(_BACKFILL_SQL))
    bind.execute(text(_REFRESH_WITHDRAWN_SQL))
    bind.execute(text(_REPROJECT_MIXED_SQL))

    # 5. trigger — 이때부터 commit까지 두 표의 쓰기가 기다린다.
    cap("lock_timeout", _TRIGGER_LOCK_TIMEOUT_MS)
    for statement in _TRIGGER_SQL:
        bind.execute(text(statement))
    cap("lock_timeout", _LOCK_TIMEOUT_MS)
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    for statement in _UPGRADE_STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    """되돌리지 않는다 — 표·trigger·procedure는 forward revision으로만 걷는다."""
    raise RuntimeError(
        "462_representative_base_writes is forward-only: forward revision으로만 걷는다."
    )
