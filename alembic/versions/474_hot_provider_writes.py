"""provider 적재의 쓰기 증폭을 줄인다 — HOT을 막던 색인 열·꽉 찬 page·같은 값 재기록(T-MDB-WAL).

Revision ID: 474_hot_provider_writes
Revises: 473_theme_attach_watermark

왜 필요한가(prod n150 읽기 전용 실측, 2026-12-12 — 통계 기점 2026-11-15). ``kor_travel_map``이 공용
instance에서 WAL 75.5 GB/27일(하루 약 2.8 GB — ``pg_stat_statements`` ``toplevel`` 문장만, ``track=all``의
중첩 문장 중복 제외)을 썼다. 가장 큰 기록자는 적재의 per-row 문장이다.

- ``provider_sync.source_entity_heads``: 갱신 230만 건, HOT 0%. 재관측마다 ``observed_at``을 앞으로
  옮기는데 그 열이 ``idx_source_entity_heads_lineage (lineage_key, observed_at DESC,
  current_source_record_key DESC)``에 있어 갱신마다 색인 셋(그중 trigram GIN)에 새 항목이 생긴다.
  head upsert 문장 하나가 WAL 17 GB.
- ``feature.feature_base_field_values``(heap 4.86 GB, 1544만 행): 갱신 376만 건, HOT 137건. 새 record가
  오면 값이 같아도 field마다 ``source_record_key``를 옮기는데 그 열이
  ``idx_feature_base_field_values_source``의 셋째 열이다. fillfactor 100이라 새 판은 대부분 다른 page로
  간다(newpage 304만). ``apply_provider_feature_field_patch`` 한 문장이 WAL 14 GB.
- ``provider_sync.source_entities``: 갱신 238만 건, HOT 15.7%. 바뀌는 열(``last_seen_at``·철회 두 열)은
  색인에 없는데 page에 빈 자리가 없어(newpage 200만) HOT이 안 된다.

무엇을 하는가.

1. ``idx_feature_base_field_values_source``를 ``(provider_dataset_id, source_entity_key)``로 다시 만든다.
   이 색인을 타는 질의(재투영 donor 탐색 ``base.provider_dataset_id = ? AND base.source_entity_key = ?``,
   462 정리)는 셋째 열을 쓰지 않는다. 같은 이름을 쓴다.
2. ``idx_source_entity_heads_lineage``를 ``(lineage_key)``로 다시 만든다. ``lineage_key``는 head마다
   거의 유일하다(prod ``n_distinct`` -0.96) — 계보 경쟁 질의(``other_head.lineage_key = ?``)는 등호로
   찾고, 한 계보 안의 ``observed_at`` 정렬은 몇 행을 정렬할 뿐이다.
3. fillfactor — base 85, head 80, entity 80. 이미 꽉 찬 page는 다음 갱신이 다른 page로 옮기며
   비워지고, vacuum이 옛 판을 걷으면 그 자리가 HOT에 쓰인다(표를 다시 쓰지 않는다 — runbook에 선택
   ``VACUUM (FULL)``).
4. ``apply_provider_feature_field_patch``(본문 SHA-256 고정, 바늘 넷): base 행을 field마다
   - 값·명의(dataset·entity)·record·hash가 모두 같으면 쓰지 않는다.
   - 값과 명의가 같고 record만 새로 왔으면 출처(record·hash·관측 시각)만 옮긴다 — ``base_revision``은
     그 값이 들어온 revision 그대로다(1·3 덕에 HOT).
   - 값이나 명의가 바뀌면 종전처럼 쓴다(``base_revision`` = Feature revision + 1).
   이번 관측이 base 값을 하나도 바꾸지 않았고 새 행도 없으면 effective core·subtype 재물화를 건너뛰고
   revision을 그대로 돌려준다 — 그 값은 이미 effective에 있다(override가 있는 field는 원래 쓰지
   않는다). ``feature.features``는 색인 17개에 ``updated_at``이 색인 열이라 HOT이 안 되고, raw만
   바뀐 record(원천 라이브러리 핀 상향·원천 쪽 수정 시각)마다 Feature 전체가 새 행으로 남았다.
5. ``upsert_provider_geocode_stamps_ex``(본문 SHA-256 고정, 바늘 하나): 토큰 둘·outcome이 같은 스탬프는
   다시 쓰지 않는다(``stamped_at``을 읽는 곳이 없다). 반환값은 새로 쓰거나 바뀐 행 수다.
6. receipt head CHECK에 474를 더한다.

읽기 영향. 1은 donor 탐색과 FK 확인(``source_entities`` 삭제)에 같은 앞 두 열을 준다.
``source_records`` 삭제의 FK 확인(``base.source_record_key = ?``)은 종전에도 앞 열이 아니라 색인을 탈
수 없었다(운영 삭제 경로 없음 — record는 immutable). 2는 계보 등호 탐색 그대로. fillfactor는 표를
최대 15~20% 키운다 — 순차 훑기가 없는 표들이다(PK·위 색인 탐색).

잠금·시간. P(``ops.lock_scoped_feature_write_protocol(true)``)를 맨 먼저 잡는다(writer와 같은 순서).
새 색인은 **임시 이름**(``…_474``)으로 먼저 만든다 — ``CREATE INDEX``는 표에 ``SHARE``를 잡아 쓰기만
막고 읽기(공개 notice 필터·curation 질의의 head 조회, base 읽기)는 그대로 돈다. 옛 색인 ``DROP``과
이름 바꾸기는 procedure 교체 뒤 **맨 끝**에 한다 — ``DROP INDEX``는 표에 ``ACCESS EXCLUSIVE``(읽기도 대기)를
commit까지 쥐므로 그 창을 receipt CHECK 교체와 commit만큼(1초 안)으로 줄인다. ``CONCURRENTLY``는 쓰지
않는다(이 저장소 migration은 한 transaction — 469와 같다).

시간 추정(n150, SATA SSD): base 색인 생성(1544만 행 × ``(bigint, text 67 B)``, ``maintenance_work_mem``
기본)이 1~5분, head 색인(61만 행)은 수 초. 새 색인 크기만큼(약 250~300 MB) 여유가 더 필요하다(2026-12-12
여유 83 GB). 운영 migration은 full writer drain 뒤 Manager one-shot이 돌린다(runbook
``handoff/rot-pair.sh``·``beach-merge-hold.md`` 절차 — 먼저 ``vac()``로 Map DB의 진행 중 vacuum이 0인지 본다:
anti-wraparound vacuum은 ``lock_timeout``에 취소되지 않는다). ``lock_timeout`` 5초(469와 같은 근거), 문장
상한 15분(색인 생성). procedure 교체는 뜨거운 표 잠금이 없다.

마지막 문장은 ``SET ROLE ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다 — RESET
ROLE 금지). forward-only — 되돌릴 일이 생기면 forward revision이 옛 정의로 다시 만든다.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import text

from alembic import op

revision: str = "474_hot_provider_writes"
down_revision: str | Sequence[str] | None = "473_theme_attach_watermark"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"
_STATE_OWNER: Final[str] = "ktm_feature_state_procedure_owner"

#: (색인, 표, 지금 정의의 ``USING`` 뒤, 새 정의의 ``USING`` 뒤).
REBUILT_INDEXES: Final[tuple[tuple[str, str, str, str], ...]] = (
    (
        "feature.idx_feature_base_field_values_source",
        "feature.feature_base_field_values",
        "USING btree (provider_dataset_id, source_entity_key, source_record_key)",
        "USING btree (provider_dataset_id, source_entity_key)",
    ),
    (
        "provider_sync.idx_source_entity_heads_lineage",
        "provider_sync.source_entity_heads",
        "USING btree (lineage_key, observed_at DESC, current_source_record_key DESC)",
        "USING btree (lineage_key)",
    ),
)

#: (표, fillfactor).
FILLFACTORS: Final[tuple[tuple[str, int], ...]] = (
    ("feature.feature_base_field_values", 85),
    ("provider_sync.source_entity_heads", 80),
    ("provider_sync.source_entities", 80),
)

_INDEX_DEF_SQL: Final[str] = """
SELECT i.indrelid::regclass::text AS tbl, i.indpred IS NOT NULL AS partial,
       i.indisvalid AND i.indisready AS ok, pg_catalog.pg_get_indexdef(i.indexrelid) AS def
  FROM pg_catalog.pg_index AS i
 WHERE i.indexrelid = to_regclass(:name)
"""

# -- apply_provider_feature_field_patch 바늘 -------------------------------------------------

_PATCH_DECLARE_OLD: Final[str] = """    v_representative text;
BEGIN
"""
_PATCH_DECLARE_NEW: Final[str] = """    v_representative text;
    v_changed boolean := false;
    v_value_changed boolean;
    v_json jsonb;
    v_geometry x_extension.geometry;
BEGIN
"""

_PATCH_SCALAR_OLD: Final[str] = """        UPDATE feature.feature_base_field_values
        SET provider_dataset_id = p_provider_dataset_id,
            source_entity_key = p_source_entity_key,
            source_record_key = p_source_record_key,
            source_raw_payload_hash = v_source_hash,
            value_json = coalesce(v_value, 'null'::jsonb),
            value_geometry = NULL,
            base_revision = v_base_revision,
            observed_at = clock_timestamp(),
            updated_at = clock_timestamp()
        WHERE feature_id = p_feature_id AND field_path = v_field_path;
        IF NOT FOUND THEN
"""
_PATCH_SCALAR_NEW: Final[str] = """        -- 474: 값·명의·record가 모두 같으면 쓰지 않는다. 값과 명의가 같고 record만 새로 왔으면
        -- 출처만 옮기고 base_revision은 그 값이 들어온 revision 그대로 둔다.
        UPDATE feature.feature_base_field_values AS base
        SET provider_dataset_id = p_provider_dataset_id,
            source_entity_key = p_source_entity_key,
            source_record_key = p_source_record_key,
            source_raw_payload_hash = v_source_hash,
            value_json = coalesce(v_value, 'null'::jsonb),
            value_geometry = NULL,
            base_revision = CASE
                WHEN base.value_json IS DISTINCT FROM coalesce(v_value, 'null'::jsonb)
                  OR base.value_geometry IS NOT NULL
                  OR base.provider_dataset_id <> p_provider_dataset_id
                  OR base.source_entity_key <> p_source_entity_key
                THEN v_base_revision
                ELSE base.base_revision
            END,
            observed_at = clock_timestamp(),
            updated_at = clock_timestamp()
        WHERE base.feature_id = p_feature_id AND base.field_path = v_field_path
          AND (base.value_json IS DISTINCT FROM coalesce(v_value, 'null'::jsonb)
               OR base.value_geometry IS NOT NULL
               OR base.provider_dataset_id <> p_provider_dataset_id
               OR base.source_entity_key <> p_source_entity_key
               OR base.source_record_key <> p_source_record_key
               OR base.source_raw_payload_hash <> v_source_hash)
        RETURNING old.value_json IS DISTINCT FROM new.value_json
               OR old.value_geometry IS NOT NULL
               OR old.provider_dataset_id <> new.provider_dataset_id
               OR old.source_entity_key <> new.source_entity_key
          INTO v_value_changed;
        IF FOUND THEN
            v_changed := v_changed OR v_value_changed;
        ELSIF NOT EXISTS (
            SELECT 1 FROM feature.feature_base_field_values AS base
             WHERE base.feature_id = p_feature_id AND base.field_path = v_field_path
        ) THEN
            v_changed := true;
"""

_PATCH_GEOMETRY_OLD: Final[str] = """        UPDATE feature.feature_base_field_values
        SET provider_dataset_id = p_provider_dataset_id,
            source_entity_key = p_source_entity_key,
            source_record_key = p_source_record_key,
            source_raw_payload_hash = v_source_hash,
            value_json = CASE WHEN v_value = 'null'::jsonb THEN 'null'::jsonb ELSE NULL END,
            value_geometry = CASE WHEN v_value = 'null'::jsonb THEN NULL
                 ELSE CASE v_registry.geometry_type
                      WHEN 'MULTILINESTRING' THEN x_extension.st_multi(x_extension.st_geomfromtext(v_value #>> '{}', 4326))
                      WHEN 'MULTIPOLYGON' THEN x_extension.st_multi(x_extension.st_geomfromtext(v_value #>> '{}', 4326))
                      ELSE x_extension.st_geomfromtext(v_value #>> '{}', 4326)
                 END END,
            base_revision = v_base_revision,
            observed_at = clock_timestamp(),
            updated_at = clock_timestamp()
        WHERE feature_id = p_feature_id AND field_path = v_field_path;
        IF NOT FOUND THEN
"""
_PATCH_GEOMETRY_NEW: Final[str] = """        -- 474: scalar와 같은 규칙. geometry는 EWKB 바이트로 비교한다(좌표·순서·SRID가 같아야 같다).
        v_json := CASE WHEN v_value = 'null'::jsonb THEN 'null'::jsonb ELSE NULL END;
        v_geometry := CASE WHEN v_value = 'null'::jsonb THEN NULL
             ELSE CASE v_registry.geometry_type
                  WHEN 'MULTILINESTRING' THEN x_extension.st_multi(x_extension.st_geomfromtext(v_value #>> '{}', 4326))
                  WHEN 'MULTIPOLYGON' THEN x_extension.st_multi(x_extension.st_geomfromtext(v_value #>> '{}', 4326))
                  ELSE x_extension.st_geomfromtext(v_value #>> '{}', 4326)
             END END;
        UPDATE feature.feature_base_field_values AS base
        SET provider_dataset_id = p_provider_dataset_id,
            source_entity_key = p_source_entity_key,
            source_record_key = p_source_record_key,
            source_raw_payload_hash = v_source_hash,
            value_json = v_json,
            value_geometry = v_geometry,
            base_revision = CASE
                WHEN base.value_json IS DISTINCT FROM v_json
                  OR x_extension.st_asewkb(base.value_geometry)
                     IS DISTINCT FROM x_extension.st_asewkb(v_geometry)
                  OR base.provider_dataset_id <> p_provider_dataset_id
                  OR base.source_entity_key <> p_source_entity_key
                THEN v_base_revision
                ELSE base.base_revision
            END,
            observed_at = clock_timestamp(),
            updated_at = clock_timestamp()
        WHERE base.feature_id = p_feature_id AND base.field_path = v_field_path
          AND (base.value_json IS DISTINCT FROM v_json
               OR x_extension.st_asewkb(base.value_geometry)
                  IS DISTINCT FROM x_extension.st_asewkb(v_geometry)
               OR base.provider_dataset_id <> p_provider_dataset_id
               OR base.source_entity_key <> p_source_entity_key
               OR base.source_record_key <> p_source_record_key
               OR base.source_raw_payload_hash <> v_source_hash)
        RETURNING old.value_json IS DISTINCT FROM new.value_json
               OR x_extension.st_asewkb(old.value_geometry)
                  IS DISTINCT FROM x_extension.st_asewkb(new.value_geometry)
               OR old.provider_dataset_id <> new.provider_dataset_id
               OR old.source_entity_key <> new.source_entity_key
          INTO v_value_changed;
        IF FOUND THEN
            v_changed := v_changed OR v_value_changed;
        ELSIF NOT EXISTS (
            SELECT 1 FROM feature.feature_base_field_values AS base
             WHERE base.feature_id = p_feature_id AND base.field_path = v_field_path
        ) THEN
            v_changed := true;
"""

_PATCH_EFFECTIVE_OLD: Final[str] = """    UPDATE feature.features AS core
    SET name = CASE
"""
_PATCH_EFFECTIVE_NEW: Final[str] = """    -- 474: base 값이 하나도 바뀌지 않았고 새 행도 없으면 effective core·subtype은 이미 그 값이다
    -- (override가 있는 field는 원래 쓰지 않는다). 다시 쓰면 Feature 전체가 새 행으로 남는다.
    IF NOT v_changed THEN
        o_feature_id := p_feature_id;
        o_row_revision := v_feature.row_revision;
        RETURN;
    END IF;
    UPDATE feature.features AS core
    SET name = CASE
"""

PATCH_SIGNATURE: Final[str] = (
    "feature.apply_provider_feature_field_patch(uuid,bigint,text,text,bigint,jsonb,jsonb)"
)
#: 473 head 본문(= 426 사이드카 + 460·462 바늘)의 SHA-256.
_PATCH_BODY_SHA256: Final[str] = (
    "62d21a1352133312050d8084569b37797722b3d9ad255ee4e297f38a416cc289"
)
PATCH_EDITS: Final[tuple[tuple[str, str], ...]] = (
    (_PATCH_DECLARE_OLD, _PATCH_DECLARE_NEW),
    (_PATCH_SCALAR_OLD, _PATCH_SCALAR_NEW),
    (_PATCH_GEOMETRY_OLD, _PATCH_GEOMETRY_NEW),
    (_PATCH_EFFECTIVE_OLD, _PATCH_EFFECTIVE_NEW),
)

# -- upsert_provider_geocode_stamps_ex 바늘 ------------------------------------------------

_STAMPS_OLD: Final[str] = """        geo_data_token=EXCLUDED.geo_data_token,reverse_outcome=EXCLUDED.reverse_outcome,
        stamped_at=EXCLUDED.stamped_at;
"""
_STAMPS_NEW: Final[str] = """        geo_data_token=EXCLUDED.geo_data_token,reverse_outcome=EXCLUDED.reverse_outcome,
        stamped_at=EXCLUDED.stamped_at
    WHERE (stamp.geo_version_token,stamp.geo_data_token,stamp.reverse_outcome)
          IS DISTINCT FROM (EXCLUDED.geo_version_token,EXCLUDED.geo_data_token,EXCLUDED.reverse_outcome);
"""

STAMPS_SIGNATURE: Final[str] = "feature.upsert_provider_geocode_stamps_ex(uuid[],text[],text,text)"
_STAMPS_BODY_SHA256: Final[str] = (
    "46b8533ce01914069165f87597d20d0fbf8329a33042f5bb3d3a4008769b251b"
)
STAMPS_EDITS: Final[tuple[tuple[str, str], ...]] = ((_STAMPS_OLD, _STAMPS_NEW),)

#: (서명, 473 본문 SHA-256, 바늘).
REPLACED_ROUTINES: Final[tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...]] = (
    (PATCH_SIGNATURE, _PATCH_BODY_SHA256, PATCH_EDITS),
    (STAMPS_SIGNATURE, _STAMPS_BODY_SHA256, STAMPS_EDITS),
)

_CATALOG_SQL: Final[str] = """SELECT r.rolname AS owner,p.prokind::text AS kind,p.prosecdef,
 l.lanname AS language,p.proconfig AS config,p.proacl::text[] AS acl,
 p.prosrc AS body,pg_get_functiondef(p.oid) AS definition
 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner JOIN pg_language l ON l.oid=p.prolang
 WHERE p.oid=to_regprocedure(:signature)
"""
_PRESERVED: Final[tuple[str, ...]] = ("owner", "kind", "prosecdef", "language", "config", "acl")


def edited_body(signature: str, body: str) -> str:
    """473 head 본문 → 474 본문. 시험이 같은 바늘을 얹는다(복사하지 않는다)."""
    for routine, digest, edits in REPLACED_ROUTINES:
        if routine != signature:
            continue
        if hashlib.sha256(body.encode()).hexdigest() != digest:
            raise RuntimeError("473 body changed: " + signature)
        for old, new in edits:
            if body.count(old) != 1:
                raise RuntimeError("474 edit anchor is not unique: " + signature)
            body = body.replace(old, new, 1)
        return body
    raise KeyError(signature)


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
        '474_hot_provider_writes'
    ))
"""

#: 마무리 정적 문장. 소유자 롤로 끝난다(alembic_version 갱신 권한, 462와 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

#: 모든 잠금 대기 상한(469와 같은 근거 — 1초는 ``deadlock_timeout``의 autovacuum 취소와 같은 시각).
_LOCK_TIMEOUT_MS: Final[int] = 5000
#: 문장 상한 — base 색인 생성(prod 1544만 행)이 가장 길다.
_STATEMENT_TIMEOUT_CAP_MS: Final[int] = 900000


def _catalog(bind: Any, signature: str) -> Any:
    row = bind.execute(text(_CATALOG_SQL), {"signature": signature}).mappings().one_or_none()
    if row is None:
        raise RuntimeError("474 signature not found: " + signature)
    return row


#: 새 색인을 먼저 만드는 임시 이름의 접미사. 맨 끝에서 옛 색인을 지우고 이 이름을 옛 이름으로 바꾼다.
_BUILD_SUFFIX: Final[str] = "_474"


def _build_indexes(bind: Any) -> None:
    """모양을 확인하고 새 정의를 **임시 이름으로** 만든다 — 표에 ``SHARE``만 잡는다(읽기는 돈다)."""
    for name, table, current, planned in REBUILT_INDEXES:
        row = bind.execute(text(_INDEX_DEF_SQL), {"name": name}).mappings().one_or_none()
        if (
            row is None
            or row["tbl"] != table
            or row["partial"]
            or not row["ok"]
            or not str(row["def"]).endswith(current)
        ):
            shape = None if row is None else row["def"]
            raise RuntimeError(f"474: unexpected shape of {name}: {shape}")
        index = name.split(".")[1]
        bind.execute(text(f"CREATE INDEX {index}{_BUILD_SUFFIX} ON {table} {planned}"))


def _swap_indexes(bind: Any) -> None:
    """옛 색인을 지우고 새 색인을 옛 이름으로 바꾼다 — commit 직전의 짧은 ``ACCESS EXCLUSIVE``."""
    for name, _table, _current, _planned in REBUILT_INDEXES:
        index = name.split(".")[1]
        bind.execute(text(f"DROP INDEX {name}"))
        bind.execute(text(f"ALTER INDEX {name}{_BUILD_SUFFIX} RENAME TO {index}"))


def _replace_routines(bind: Any) -> None:
    granted = not bool(
        bind.scalar(
            text("SELECT has_schema_privilege(:owner,'feature','CREATE')"),
            {"owner": _STATE_OWNER},
        )
    )
    if granted:
        bind.execute(text("GRANT CREATE ON SCHEMA feature TO " + _STATE_OWNER))
    for signature, _digest, _edits in REPLACED_ROUTINES:
        prior = _catalog(bind, signature)
        if (
            prior["owner"] != _STATE_OWNER
            or not prior["prosecdef"]
            or prior["language"] != "plpgsql"
            or prior["definition"].count(prior["body"]) != 1
        ):
            raise RuntimeError("474 owner/security/definition changed: " + signature)
        planned_body = edited_body(signature, str(prior["body"]))
        planned = str(prior["definition"]).replace(str(prior["body"]), planned_body, 1)
        bind.execute(text("SET ROLE " + _STATE_OWNER))
        bind.execute(text(planned))
        bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
        after = _catalog(bind, signature)
        for key in _PRESERVED:
            if prior[key] != after[key]:
                raise RuntimeError(f"474 replacement metadata changed: {signature} {key}")
        if after["body"] != planned_body:
            raise RuntimeError("474 replacement body differs from its plan: " + signature)
    if granted:
        bind.execute(text("REVOKE CREATE ON SCHEMA feature FROM " + _STATE_OWNER))


def upgrade() -> None:
    """HOT을 막던 색인 두 개를 다시 만들고 fillfactor를 두고, 같은 값 재기록을 건너뛰게 한다."""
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

    # P를 맨 먼저 — writer와 같은 순서(P → 표·행). commit까지 P writer가 기다린다.
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    bind.execute(text("SELECT ops.lock_scoped_feature_write_protocol(true)"))
    _build_indexes(bind)
    for table, fillfactor in FILLFACTORS:
        bind.execute(text(f"ALTER TABLE {table} SET (fillfactor = {fillfactor})"))
    _replace_routines(bind)
    # 옛 색인 삭제·이름 바꾸기는 맨 끝이다 — ``ACCESS EXCLUSIVE``(읽기도 대기)가 commit까지 남으므로
    # 그 창을 receipt CHECK 교체와 commit만큼으로 줄인다.
    _swap_indexes(bind)
    for statement in _UPGRADE_STATEMENTS:
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def downgrade() -> None:
    """되돌리지 않는다 — 옛 정의는 forward revision으로만 다시 만든다."""
    raise RuntimeError(
        "474_hot_provider_writes is forward-only: 옛 정의는 forward revision으로만 다시 만든다."
    )
