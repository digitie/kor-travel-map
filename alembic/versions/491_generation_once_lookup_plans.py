"""테마 후보 완결은 후보를 한 번만 계산하고, 적재 트리거는 표마다 기본 키로 읽는다.

Revision ID: 491_generation_once_lookup_plans
Revises: 490_place_reference_ownership

1. ``feature.materialize_theme_candidate_generation``이 ``current_theme_candidate_snapshot``을
   원천과 장소의 쌍마다 한 번만 부른다(T-THEME-GENERATION-ONCE). 해시와 빠진 수를 계산하고
   후보를 쓰거나 재호출을 대조할 때 같은 결과를 쓴다. 잠금의 순서와 종류는 그대로다.
   임시 표는 쓰지 않는다. 호출자가 먼저 만든 임시 표를 SECURITY DEFINER 본문이 읽을 수 있어서다.
2. 원천 행마다 도는 세 함수가 표를 합쳐 읽지 않는다(T-TRIGGER-LOOKUP-PLANS). 통계가 "0행"인 표에 큰
   묶음을 넣을 때 조건과 상관없는 색인을 훑는 계획이 남지 않는다. ``notice_lineage_key``는 문장을
   나누려고 plpgsql로 바꾼다. 돌려주는 값, 오류 코드, 데이터셋 행의 ``FOR SHARE``는 그대로다.

표와 색인, 행은 바꾸지 않는다. 함수의 이름과 인자, 소유자, 권한, 설정도 그대로라 옛 앱이
이 revision을 적용한 DB에서도 그대로 돈다.

되돌리기. ``alembic downgrade 490_place_reference_ownership``이 네 루틴을 490으로 되돌린다.
receipt head CHECK는 491을 허용한 채로 둔다.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import text

from alembic import op

revision: str = "491_generation_once_lookup_plans"
down_revision: str | Sequence[str] | None = "490_place_reference_ownership"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final = "ktm_feature_schema_owner"
_CURATION_OWNER: Final = "ktm_curation_command_owner"

GENERATION_SIGNATURE: Final = (
    "feature.materialize_theme_candidate_generation(uuid,text,uuid,uuid,bigint,text,jsonb)"
)
ENTITY_SIGNATURE: Final = "provider_sync.assert_active_source_entity_dataset(text)"
RECORD_SIGNATURE: Final = "provider_sync.assert_active_source_record_dataset(text)"
LINEAGE_SIGNATURE: Final = "provider_sync.notice_lineage_key(provider_sync.source_entity_heads)"

_GENERATION_OLD_1: Final = """\
  v_expected record;
"""
_GENERATION_NEW_1: Final = """\
  v_expected record;
  -- 491: 이 규칙의 현재 후보. 한 번만 계산하고 아래의 모든 단계가 같은 값을 쓴다.
  -- 여섯 배열의 같은 자리가 원천과 장소의 한 쌍이다.
  v_now_entity_keys text[];
  v_now_feature_ids uuid[];
  -- 잠근 규칙의 본문과 해시, 개정 번호는 후보마다 복사하지 않는다.
  v_now_record_keys text[];
  v_now_record_hashes text[];
  v_now_input_hashes text[];
  v_now_evidence jsonb[];
"""

_GENERATION_OLD_2: Final = """\
    'hex'
  )
  INTO STRICT v_expected_candidate_count, o_generation_input_set_hash
  FROM (
    SELECT entity.source_entity_key, snapshot.source_record_key,
           snapshot.source_record_hash, link.feature_id,
           snapshot.candidate_input_hash
"""
_GENERATION_NEW_2: Final = """\
    'hex'
  ),
    COALESCE(array_agg(
      expected.source_entity_key ORDER BY expected.source_entity_key, expected.feature_id
    ), '{}'),
    COALESCE(array_agg(
      expected.feature_id ORDER BY expected.source_entity_key, expected.feature_id
    ), '{}'),
    COALESCE(array_agg(
      expected.source_record_key ORDER BY expected.source_entity_key, expected.feature_id
    ), '{}'),
    COALESCE(array_agg(
      expected.source_record_hash ORDER BY expected.source_entity_key, expected.feature_id
    ), '{}'),
    COALESCE(array_agg(
      expected.candidate_input_hash ORDER BY expected.source_entity_key, expected.feature_id
    ), '{}'),
    COALESCE(array_agg(
      (expected.match_evidence - 'rule_input')
      ORDER BY expected.source_entity_key, expected.feature_id
    ), '{}')
  INTO STRICT v_expected_candidate_count, o_generation_input_set_hash,
    v_now_entity_keys, v_now_feature_ids,
    v_now_record_keys, v_now_record_hashes, v_now_input_hashes, v_now_evidence
  FROM (
    SELECT entity.source_entity_key, link.feature_id, snapshot.*
"""

_GENERATION_OLD_3: Final = """\
          FROM provider_sync.source_entities AS entity
          JOIN provider_sync.source_links AS link
            ON link.source_entity_key = entity.source_entity_key
          CROSS JOIN LATERAL feature.current_theme_candidate_snapshot(
            p_rule_id, entity.source_entity_key, link.feature_id
          ) AS snapshot
          JOIN feature.theme_feature_candidates AS candidate
            ON candidate.rule_id = p_rule_id
           AND candidate.source_entity_key = entity.source_entity_key
           AND candidate.feature_id = link.feature_id
          WHERE entity.provider_dataset_id = v_provider_dataset_id
          EXCEPT
"""
_GENERATION_NEW_3: Final = """\
          FROM unnest(
            v_now_entity_keys, v_now_feature_ids
          ) AS expected(source_entity_key, feature_id)
          JOIN feature.theme_feature_candidates AS candidate
            ON candidate.rule_id = p_rule_id
           AND candidate.source_entity_key = expected.source_entity_key
           AND candidate.feature_id = expected.feature_id
          EXCEPT
"""

_GENERATION_OLD_4: Final = """\
          FROM provider_sync.source_entities AS entity
          JOIN provider_sync.source_links AS link
            ON link.source_entity_key = entity.source_entity_key
          CROSS JOIN LATERAL feature.current_theme_candidate_snapshot(
            p_rule_id, entity.source_entity_key, link.feature_id
          ) AS snapshot
          JOIN feature.theme_feature_candidates AS candidate
            ON candidate.rule_id = p_rule_id
           AND candidate.source_entity_key = entity.source_entity_key
           AND candidate.feature_id = link.feature_id
          WHERE entity.provider_dataset_id = v_provider_dataset_id)
       ) OR EXISTS ("""
_GENERATION_NEW_4: Final = """\
          FROM unnest(
            v_now_entity_keys, v_now_feature_ids
          ) AS expected(source_entity_key, feature_id)
          JOIN feature.theme_feature_candidates AS candidate
            ON candidate.rule_id = p_rule_id
           AND candidate.source_entity_key = expected.source_entity_key
           AND candidate.feature_id = expected.feature_id)
       ) OR EXISTS ("""

_GENERATION_OLD_5: Final = """\
             FROM provider_sync.source_entities AS entity
             JOIN provider_sync.source_links AS link
               ON link.source_entity_key = entity.source_entity_key
             CROSS JOIN LATERAL feature.current_theme_candidate_snapshot(
               p_rule_id, entity.source_entity_key, link.feature_id
             ) AS snapshot
             WHERE entity.provider_dataset_id = v_provider_dataset_id
               AND entity.source_entity_key = candidate.source_entity_key
               AND link.feature_id = candidate.feature_id
           )
       ) THEN
"""
_GENERATION_NEW_5: Final = """\
             FROM unnest(
               v_now_entity_keys, v_now_feature_ids
             ) AS expected(source_entity_key, feature_id)
             WHERE expected.source_entity_key = candidate.source_entity_key
               AND expected.feature_id = candidate.feature_id
           )
       ) THEN
"""

_GENERATION_OLD_6: Final = """\
      FROM provider_sync.source_entities AS entity
      JOIN provider_sync.source_links AS link
        ON link.source_entity_key = entity.source_entity_key
      CROSS JOIN LATERAL feature.current_theme_candidate_snapshot(
        p_rule_id, entity.source_entity_key, link.feature_id
      ) AS snapshot
      WHERE entity.provider_dataset_id = v_provider_dataset_id
        AND entity.source_entity_key = candidate.source_entity_key
        AND link.feature_id = candidate.feature_id
    );

  o_generation_id :="""
_GENERATION_NEW_6: Final = """\
      FROM unnest(
        v_now_entity_keys, v_now_feature_ids
      ) AS expected(source_entity_key, feature_id)
      WHERE expected.source_entity_key = candidate.source_entity_key
        AND expected.feature_id = candidate.feature_id
    );

  o_generation_id :="""

_GENERATION_OLD_7: Final = """\
    SELECT entity.source_entity_key, link.feature_id,
           snapshot.rule_row_revision, snapshot.rule_input_hash,
           snapshot.source_record_key, snapshot.source_record_hash,
           snapshot.candidate_input_hash, snapshot.match_evidence
    FROM provider_sync.source_entities AS entity
    JOIN provider_sync.source_links AS link
      ON link.source_entity_key = entity.source_entity_key
    CROSS JOIN LATERAL feature.current_theme_candidate_snapshot(
      p_rule_id, entity.source_entity_key, link.feature_id
    ) AS snapshot
    WHERE entity.provider_dataset_id = v_provider_dataset_id
    ORDER BY entity.source_entity_key, link.feature_id
"""
_GENERATION_NEW_7: Final = """\
    SELECT expected.source_entity_key, expected.feature_id,
           v_rule.row_revision AS rule_row_revision, v_rule_input_hash AS rule_input_hash,
           expected.source_record_key, expected.source_record_hash, expected.candidate_input_hash,
           expected.evidence || jsonb_build_object('rule_input', v_rule_input) AS match_evidence
    FROM unnest(
      v_now_entity_keys, v_now_feature_ids,
      v_now_record_keys, v_now_record_hashes, v_now_input_hashes, v_now_evidence
    ) AS expected(
      source_entity_key, feature_id, source_record_key, source_record_hash,
      candidate_input_hash, evidence
    )
    ORDER BY expected.source_entity_key, expected.feature_id
"""

_GENERATION_OLD_8: Final = """\
        FROM provider_sync.source_entities AS entity
        JOIN provider_sync.source_links AS link
          ON link.source_entity_key = entity.source_entity_key
        CROSS JOIN LATERAL feature.current_theme_candidate_snapshot(
          p_rule_id, entity.source_entity_key, link.feature_id
        ) AS snapshot
        WHERE entity.provider_dataset_id = v_provider_dataset_id
          AND entity.source_entity_key = candidate.source_entity_key
          AND link.feature_id = candidate.feature_id
      )
    ORDER BY candidate.feature_id"""
_GENERATION_NEW_8: Final = """\
        FROM unnest(
          v_now_entity_keys, v_now_feature_ids
        ) AS expected(source_entity_key, feature_id)
        WHERE expected.source_entity_key = candidate.source_entity_key
          AND expected.feature_id = candidate.feature_id
      )
    ORDER BY candidate.feature_id"""

_GENERATION_OLD_9: Final = """\
       SELECT 1
       FROM feature.theme_feature_candidates AS candidate
       WHERE candidate.rule_id = p_rule_id
         AND candidate.disposition = 'active'
         AND candidate.eligibility_present
         AND NOT EXISTS (
           SELECT 1
           FROM feature.theme_candidate_generation_observations AS observation
           WHERE observation.generation_id = o_generation_id
             AND observation.candidate_id = candidate.candidate_id
         )
"""
_GENERATION_NEW_9: Final = """\
       -- 통계가 0행이어도 관측 색인을 후보마다 처음부터 다시 읽지 않는다.
       SELECT candidate.candidate_id
       FROM feature.theme_feature_candidates AS candidate
       WHERE candidate.rule_id = p_rule_id
         AND candidate.disposition = 'active'
         AND candidate.eligibility_present
       EXCEPT
       SELECT observation.candidate_id
       FROM feature.theme_candidate_generation_observations AS observation
       WHERE observation.generation_id = o_generation_id
"""

_ENTITY_OLD: Final = """\

        BEGIN
            PERFORM 1
            FROM provider_sync.source_entities AS entity
            JOIN provider_sync.provider_datasets AS dataset
              ON dataset.provider_dataset_id = entity.provider_dataset_id
            WHERE entity.source_entity_key = entity_key AND dataset.is_active
            FOR SHARE OF dataset;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'inactive provider dataset cannot receive lineage writes'
                    USING ERRCODE = '23514',
                        CONSTRAINT = 'ck_provider_dataset_active_write';
            END IF;
        END;
        """
_ENTITY_NEW: Final = """\

        DECLARE entity_dataset_id bigint;
        BEGIN
            -- 491: 표마다 기본 키로 따로 읽는다. 두 표를 합쳐 읽으면 통계가 "0행"일 때
            -- 조건과 상관없는 색인을 처음부터 끝까지 훑는 계획이 남는다.
            SELECT entity.provider_dataset_id INTO entity_dataset_id
            FROM provider_sync.source_entities AS entity
            WHERE entity.source_entity_key = entity_key;
            PERFORM 1
            FROM provider_sync.provider_datasets AS dataset
            WHERE dataset.provider_dataset_id = entity_dataset_id AND dataset.is_active
            FOR SHARE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'inactive provider dataset cannot receive lineage writes'
                    USING ERRCODE = '23514',
                        CONSTRAINT = 'ck_provider_dataset_active_write';
            END IF;
        END;
        """

_RECORD_OLD: Final = """\

        DECLARE resolved_dataset_id bigint;
        BEGIN
            IF record_key IS NULL THEN RETURN NULL; END IF;
            SELECT entity.provider_dataset_id INTO resolved_dataset_id
            FROM provider_sync.source_records AS record
            JOIN provider_sync.source_entities AS entity
              ON entity.source_entity_key = record.source_entity_key
            WHERE record.source_record_key = record_key;
            IF NOT FOUND THEN RETURN NULL; END IF;
            PERFORM provider_sync.assert_active_provider_dataset(resolved_dataset_id);
            RETURN resolved_dataset_id;
        END;
        """
_RECORD_NEW: Final = """\

        DECLARE
            resolved_entity_key text;
            resolved_dataset_id bigint;
        BEGIN
            IF record_key IS NULL THEN RETURN NULL; END IF;
            -- 491: 표마다 기본 키로 따로 읽는다.
            SELECT record.source_entity_key INTO resolved_entity_key
            FROM provider_sync.source_records AS record
            WHERE record.source_record_key = record_key;
            IF NOT FOUND THEN RETURN NULL; END IF;
            SELECT entity.provider_dataset_id INTO resolved_dataset_id
            FROM provider_sync.source_entities AS entity
            WHERE entity.source_entity_key = resolved_entity_key;
            IF NOT FOUND THEN RETURN NULL; END IF;
            PERFORM provider_sync.assert_active_provider_dataset(resolved_dataset_id);
            RETURN resolved_dataset_id;
        END;
        """

_LINEAGE_OLD: Final = """\

            SELECT CASE
              WHEN dataset.provider = 'kor-travel-transport'
               AND dataset.dataset_key = 'transport_highway_incidents'
               AND entity.source_entity_type = 'traffic_notice'
              THEN COALESCE(
                NULLIF(
                  concat_ws(
                    '::',
                    NULLIF(lower(btrim(record.raw_data->>'occurred_date')), ''),
                    NULLIF(lower(btrim(record.raw_data->>'occurred_time')), ''),
                    NULLIF(lower(btrim(record.raw_data->>'route_no')), ''),
                    NULLIF(lower(btrim(record.raw_data->>'direction')), ''),
                    NULLIF(lower(btrim(record.raw_data->>'point_name')), ''),
                    NULLIF(
                      lower(btrim(record.raw_data->>'incident_type_code')), ''
                    )
                  ),
                  ''
                ),
                entity.source_entity_id
              )
              -- out-of-scope도 값을 갖는다. 읽는 쪽이
              -- COALESCE(head.lineage_key, entity.source_entity_id)로 물러나면
              -- **두 테이블에 걸친 식**이 되어 어떤 단일 인덱스도 받지 못한다.
              ELSE entity.source_entity_id
            END
            FROM provider_sync.source_entities AS entity
            JOIN provider_sync.provider_datasets AS dataset
              ON dataset.provider_dataset_id = entity.provider_dataset_id
            JOIN provider_sync.source_records AS record
              ON record.source_record_key = head.current_source_record_key
            WHERE entity.source_entity_key = head.source_entity_key
        """
_LINEAGE_NEW: Final = """\

        DECLARE
            entity record;
            dataset record;
            payload jsonb;
        BEGIN
            -- 491: 표마다 기본 키로 따로 읽는다. 어느 하나라도 없으면 종전처럼 NULL이다.
            SELECT e.source_entity_id, e.source_entity_type, e.provider_dataset_id INTO entity
            FROM provider_sync.source_entities AS e
            WHERE e.source_entity_key = head.source_entity_key;
            IF NOT FOUND THEN RETURN NULL; END IF;
            SELECT d.provider, d.dataset_key INTO dataset
            FROM provider_sync.provider_datasets AS d
            WHERE d.provider_dataset_id = entity.provider_dataset_id;
            IF NOT FOUND THEN RETURN NULL; END IF;
            SELECT r.raw_data INTO payload
            FROM provider_sync.source_records AS r
            WHERE r.source_record_key = head.current_source_record_key;
            IF NOT FOUND THEN RETURN NULL; END IF;
            RETURN CASE
              WHEN dataset.provider = 'kor-travel-transport'
               AND dataset.dataset_key = 'transport_highway_incidents'
               AND entity.source_entity_type = 'traffic_notice'
              THEN COALESCE(
                NULLIF(
                  concat_ws(
                    '::',
                    NULLIF(lower(btrim(payload->>'occurred_date')), ''),
                    NULLIF(lower(btrim(payload->>'occurred_time')), ''),
                    NULLIF(lower(btrim(payload->>'route_no')), ''),
                    NULLIF(lower(btrim(payload->>'direction')), ''),
                    NULLIF(lower(btrim(payload->>'point_name')), ''),
                    NULLIF(
                      lower(btrim(payload->>'incident_type_code')), ''
                    )
                  ),
                  ''
                ),
                entity.source_entity_id
              )
              -- out-of-scope도 값을 갖는다. 읽는 쪽이
              -- COALESCE(head.lineage_key, entity.source_entity_id)로 물러나면
              -- **두 테이블에 걸친 식**이 되어 어떤 단일 인덱스도 받지 못한다.
              ELSE entity.source_entity_id
            END;
        END;
        """

#: 서명 → (소유자, 490 본문의 SHA-256, 바꿀 곳(옛, 새)). 다르면 아무것도 바꾸지 않고 멈춘다.
_ROUTINES: Final[dict[str, tuple[str, str, tuple[tuple[str, str], ...]]]] = {
    GENERATION_SIGNATURE: (
        _CURATION_OWNER,
        "18f81ef0f13ed787acf7191b9bdd4a0c5ae32f79461d06e788d16dbc5e3da349",
        (
            (_GENERATION_OLD_1, _GENERATION_NEW_1),
            (_GENERATION_OLD_2, _GENERATION_NEW_2),
            (_GENERATION_OLD_3, _GENERATION_NEW_3),
            (_GENERATION_OLD_4, _GENERATION_NEW_4),
            (_GENERATION_OLD_5, _GENERATION_NEW_5),
            (_GENERATION_OLD_6, _GENERATION_NEW_6),
            (_GENERATION_OLD_7, _GENERATION_NEW_7),
            (_GENERATION_OLD_8, _GENERATION_NEW_8),
            (_GENERATION_OLD_9, _GENERATION_NEW_9),
        ),
    ),
    ENTITY_SIGNATURE: (
        _SCHEMA_OWNER,
        "9edd258f07de2f6d4b4205219bddc44531f3ae650e6b3c5a0ff908424eac37dc",
        ((_ENTITY_OLD, _ENTITY_NEW),),
    ),
    RECORD_SIGNATURE: (
        _SCHEMA_OWNER,
        "f90795ca98db178b3a064a90619a21c61c1231b6189e59dfb43bde418b78c0bf",
        ((_RECORD_OLD, _RECORD_NEW),),
    ),
    LINEAGE_SIGNATURE: (
        _SCHEMA_OWNER,
        "e6cae23c79b2122b72e119089d6a8c9c291aaf6011c9988f5746ef55ba21f378",
        ((_LINEAGE_OLD, _LINEAGE_NEW),),
    ),
}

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
        '480_ops_action_resolution',
        '481_travel_content',
        '482_retire_transport_operations',
        '483_cluster_notice_points',
        '484_provider_credentials',
        '485_forest_overlap_pause',
        '486_mois_authority_identity',
        '487_retire_forest_datasets',
        '488_common_admin_tables',
        '489_public_api_key_limits',
        '490_place_reference_ownership',
        '491_generation_once_lookup_plans'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_DOWNGRADE_STATEMENTS: Final[tuple[str, ...]] = ("SET ROLE " + _SCHEMA_OWNER,)

_CATALOG_SQL: Final = """SELECT r.rolname AS owner,p.prokind::text AS kind,p.prosecdef,
 p.provolatile::text AS volatility,l.lanname AS language,p.proconfig AS config,
 p.proacl::text[] AS acl,p.prosrc AS body,pg_get_functiondef(p.oid) AS definition
 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner JOIN pg_language l ON l.oid=p.prolang
 WHERE p.oid=to_regprocedure(:signature)
"""
_PRESERVED: Final = ("owner", "kind", "prosecdef", "volatility", "config", "acl")


def edited_body(signature: str, body: str) -> str:
    """490 본문을 491 본문으로 바꾼다."""
    _owner, expected_sha, edits = _ROUTINES[signature]
    if hashlib.sha256(body.encode()).hexdigest() != expected_sha:
        raise RuntimeError("490 body changed: " + signature)
    for old, new in edits:
        if body.count(old) != 1:
            raise RuntimeError("491 edit anchor is not unique: " + signature)
        body = body.replace(old, new, 1)
    return body


def _restored_body(signature: str, body: str) -> str:
    """491 본문을 490 본문으로 되돌린다. 490과 한 글자라도 다르면 멈춘다."""
    _owner, expected_sha, edits = _ROUTINES[signature]
    for old, new in reversed(edits):
        if body.count(new) != 1:
            raise RuntimeError("491 body changed: " + signature)
        body = body.replace(new, old, 1)
    if hashlib.sha256(body.encode()).hexdigest() != expected_sha:
        raise RuntimeError("491 body changed: " + signature)
    return body


def _language(signature: str, *, after: bool) -> str:
    return "sql" if signature == LINEAGE_SIGNATURE and not after else "plpgsql"


def _catalog(bind: Any, signature: str) -> Any:
    row = bind.execute(text(_CATALOG_SQL), {"signature": signature}).mappings().one_or_none()
    if row is None:
        raise RuntimeError("491 signature not found: " + signature)
    return row


def _changed_definition(signature: str, row: Any, body: str, *, restore: bool) -> str:
    definition = str(row["definition"])
    old_language = f"\n LANGUAGE {_language(signature, after=restore)}\n"
    if definition.count(row["body"]) != 1 or definition.count(old_language) != 1:
        raise RuntimeError("491 definition changed: " + signature)
    new_language = f"\n LANGUAGE {_language(signature, after=not restore)}\n"
    return definition.replace(row["body"], body, 1).replace(old_language, new_language, 1)


def _replace_routines(bind: Any, *, restore: bool) -> None:
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    planned: list[tuple[str, Any, str, str]] = []
    for signature, (owner, _sha, _edits) in _ROUTINES.items():
        row = _catalog(bind, signature)
        is_generation = signature == GENERATION_SIGNATURE
        if (
            row["owner"] != owner
            or row["kind"] != ("p" if is_generation else "f")
            or row["prosecdef"] != is_generation
            or row["language"] != _language(signature, after=restore)
        ):
            raise RuntimeError("491 owner/kind/security/language changed: " + signature)
        body = str(row["body"])
        changed = _restored_body(signature, body) if restore else edited_body(signature, body)
        definition = _changed_definition(signature, row, changed, restore=restore)
        planned.append((signature, row, changed, definition))

    granted = not bool(
        bind.scalar(
            text("SELECT has_schema_privilege(:owner,'feature','CREATE')"),
            {"owner": _CURATION_OWNER},
        )
    )
    if granted:
        bind.execute(text("GRANT CREATE ON SCHEMA feature TO " + _CURATION_OWNER))
    for signature, _row, _changed, definition in planned:
        bind.execute(text("SET ROLE " + _ROUTINES[signature][0]))
        # 본문의 콜론(``::jsonb``)은 bind가 아니므로 ``text()``를 거치지 않는다.
        bind.exec_driver_sql(definition)
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    for signature, prior, changed, _definition in planned:
        after = _catalog(bind, signature)
        if (
            any(prior[key] != after[key] for key in _PRESERVED)
            or after["body"] != changed
            or after["language"] != _language(signature, after=not restore)
        ):
            raise RuntimeError("491 replacement differs from its plan: " + signature)
    if granted:
        bind.execute(text("REVOKE CREATE ON SCHEMA feature FROM " + _CURATION_OWNER))


def _run(statements: tuple[str, ...], *, restore: bool) -> None:
    """잠금과 실행 시간의 상한을 두고 실행한 뒤 설정을 되돌린다."""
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
    for name, cap in (("lock_timeout", 5000), ("statement_timeout", 30000)):
        prior = int(settings[name])
        bind.execute(
            text("SELECT set_config(:name,:value,true)"),
            {"name": name, "value": str(min(prior, cap) if prior else cap)},
        )
    _replace_routines(bind, restore=restore)
    for statement in statements:
        bind.execute(text(statement))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def upgrade() -> None:
    """네 루틴을 바꾸고 receipt가 491을 받게 한다."""
    _run(_UPGRADE_STATEMENTS, restore=False)


def downgrade() -> None:
    """네 루틴을 490의 글자로 돌려놓는다."""
    _run(_DOWNGRADE_STATEMENTS, restore=True)
