"""기관마다 겹치는 인허가 관리번호에 기관 코드를 더해 식별값을 옮긴다. 장소 번호는 그대로 둔다.

Revision ID: 486_mois_authority_identity
Revises: 485_forest_overlap_pause

왜 필요한가. 인허가 35개 업종은 관리번호가 기관(개방자치단체) 안에서만 고유하다. 식별값이
``{업종}::{관리번호}``라서 다른 기관의 장소가 하나로 합쳐졌다. 새 식별값은
``{업종}::{기관 코드}::{관리번호}``다. 나머지 업종은 관리번호가 전국에서 고유해 그대로 둔다.

무엇을 하는가.

1. ``provider_sync.source_identity_moves``(옛 값 → 새 값 기록)와 이 표를 쓰는 함수
   ``provider_sync.move_source_entity_identities``를 만든다. 번호와 이름이 같지만 다른 업체라고
   사람이 확인한 짝을 남길 ``provider_sync.source_identity_distinctions``도 만든다.
2. 이미 적재된 35개 업종의 원천 항목마다 **지금 행에 저장된 기관 코드**를 읽어 새 식별값으로 옮긴다.
   이름이나 주소로 추정하지 않는다. ``feature_id``, 장소의 값과 상태, 사람이 고친 값, payload hash는
   바뀌지 않으므로 다음 적재가 이 행을 다시 변환하지 않는다. 원천 행의 ``source_record_key``도 옛
   식별값으로 만든 것을 그대로 쓴다. 적재는 새로 계산한 key가 아니라 저장된 key를 따라간다.
3. 열려 있는 주소 검증 표식의 식별값과 중복 방지 키를 함께 옮긴다. 다음 적재가 새 식별값으로 그 표식을
   찾아 닫을 수 있다. 표식 안의 원천 행 key는 옛 값이라, 역지오코딩 불가 표식이 있던 행은 한 번 다시
   조회한다.

추가 전용 이력(``feature_state_transitions``, 추천 세대 관측과 전이)은 옛 key를 그대로 둔다. 그때의
사실을 적은 것이고 외래 키가 없다.

막는 것. 아래 가운데 하나라도 있으면 아무것도 바꾸지 않고 멈춘다: 대기 중이거나 도는 인허가 작업, 기관
코드가 없는 대상 행, 이미 있는 새 식별값, 원천 항목 없이 남은 대상 식별값.

잠금. 원천 표와 그 값을 쓰는 표에 ``SHARE ROW EXCLUSIVE``를 잡는다. 옮기는 동안만 쓰는 색인 셋을 지울
때부터 commit까지는 가격, 사람이 고친 값, 수동 장소 중복 표의 읽기도 잠깐 기다린다. 운영 migration은 앱을
멈춘 뒤 돌린다.

되돌리기. ``alembic downgrade 485_forest_overlap_pause``가 기록 표를 거꾸로 따라가 옛 값으로 돌리고 표와
함수를 지운다. 고친 버전으로 새 장소를 적재한 뒤에도 이 장소들의 번호는 유지된 채 돌아간다. 다만 새로
생긴 장소(덮여서 빠졌던 다른 기관의 장소)는 새 형식의 식별값으로 남고, 옛 코드는 그것을 갱신하지 못한다.
옛 코드로 인허가를 다시 적재하면 옛 결함이 그대로 되살아나므로 적재를 멈춘 채로 둔다. 절차는
``docs/runbooks/mois-authority-identity.md``에 있다. receipt head CHECK는 486을 허용한 채로 둔다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "486_mois_authority_identity"
down_revision: str | Sequence[str] | None = "485_forest_overlap_pause"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

#: 기관 코드를 넣는 업종. ``providers.mois.AUTHORITY_KEYED_SERVICE_SLUGS``와 같고, 시험이 견준다.
_SLUGS: Final[tuple[str, ...]] = (
    "amusement_facilities_other",
    "auto_campgrounds",
    "city_tour_businesses",
    "comprehensive_amusement_facilities",
    "comprehensive_resorts",
    "comprehensive_sports_facilities",
    "foreigner_city_homestays",
    "foreigners_entertainment_restaurants",
    "general_amusement_facilities",
    "general_campgrounds",
    "golf_courses",
    "hanok_experience",
    "horse_riding",
    "ice_rinks",
    "international_convention_facilities",
    "international_convention_planners",
    "movie_theaters",
    "museums_and_art_galleries",
    "performance_halls",
    "registered_sports_facilities",
    "ski_resorts",
    "sledding",
    "special_resorts",
    "swimming_pools",
    "tourism_businesses",
    "tourist_accommodations",
    "tourist_cruises",
    "tourist_entertainment_restaurants",
    "tourist_pensions",
    "tourist_performance_halls",
    "tourist_railways",
    "tourist_restaurants",
    "tourist_theater_entertainment",
    "traditional_temples",
    "yacht_marinas",
)

_CREATE_DISTINCTIONS_SQL: Final[str] = """
CREATE TABLE provider_sync.source_identity_distinctions (
    provider_dataset_id bigint NOT NULL,
    source_entity_type text NOT NULL,
    source_entity_id text NOT NULL,
    other_source_entity_id text NOT NULL,
    decided_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_source_identity_distinctions PRIMARY KEY (
        provider_dataset_id, source_entity_type, source_entity_id, other_source_entity_id),
    CONSTRAINT fk_source_identity_distinctions_dataset FOREIGN KEY (provider_dataset_id)
        REFERENCES provider_sync.provider_datasets (provider_dataset_id) ON DELETE RESTRICT,
    CONSTRAINT ck_source_identity_distinctions_different
        CHECK (source_entity_id <> other_source_entity_id)
)
"""

_CREATE_TABLE_SQL: Final[str] = """
CREATE TABLE provider_sync.source_identity_moves (
    move_id bigint GENERATED ALWAYS AS IDENTITY,
    batch_id uuid NOT NULL,
    provider_dataset_id bigint NOT NULL,
    source_entity_type text NOT NULL,
    old_source_entity_id text NOT NULL,
    new_source_entity_id text NOT NULL,
    old_source_entity_key text NOT NULL,
    new_source_entity_key text NOT NULL,
    reason text NOT NULL,
    moved_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_source_identity_moves PRIMARY KEY (move_id),
    CONSTRAINT uq_source_identity_moves_batch_old UNIQUE (batch_id, old_source_entity_key),
    CONSTRAINT fk_source_identity_moves_dataset FOREIGN KEY (provider_dataset_id)
        REFERENCES provider_sync.provider_datasets (provider_dataset_id) ON DELETE RESTRICT,
    CONSTRAINT ck_source_identity_moves_changed
        CHECK (old_source_entity_id <> new_source_entity_id),
    CONSTRAINT ck_source_identity_moves_reason
        CHECK (reason IN ('add_authority', 'authority_changed'))
)
"""

#: (표, trigger). 식별값을 못 바꾸게 막거나, 옮기는 도중의 상태를 보고 거부하거나, 장소마다 다시
#: 계산하게 하는 것만 잠시 끈다. 외래 키와 head 완결성 검사는 켜 둔 채로 통과해야 한다.
_PAUSED_TRIGGERS: Final[tuple[tuple[str, str], ...]] = (
    ("provider_sync.source_entities", "trg_source_entities_identity_and_seen_at"),
    ("provider_sync.source_records", "trg_source_records_immutable"),
    ("provider_sync.source_entity_heads", "trg_source_entity_heads_active_dataset_write"),
    ("provider_sync.source_links", "trg_source_links_active_dataset_write"),
    ("provider_sync.source_links", "trg_source_links_primary_source_update"),
    ("feature.feature_primary_sources", "trg_feature_primary_sources_queue_reprojection"),
    ("feature.feature_base_field_values", "trg_feature_base_field_values_validate"),
    ("feature.theme_feature_candidates", "trg_theme_feature_candidates_merge_target"),
    ("ops.enrichment_review_queue", "trg_enrichment_review_queue_active_dataset_write"),
    ("ops.feature_overrides", "trg_feature_overrides_validate"),
    ("ops.manual_provider_dedup_cases", "trg_manual_provider_dedup_cases_append_only"),
)


#: 복제 역할에서도 도는 trigger. 다시 켤 때 그 방식을 지킨다.
_ALWAYS_TRIGGERS: Final[frozenset[str]] = frozenset(
    {"trg_source_links_primary_source_update", "trg_feature_primary_sources_queue_reprojection"}
)


def _switch(action: str) -> str:
    return "\n".join(
        f"    ALTER TABLE {table} "
        f"{'ENABLE ALWAYS' if action == 'ENABLE' and trigger in _ALWAYS_TRIGGERS else action}"
        f" TRIGGER {trigger};"
        for table, trigger in _PAUSED_TRIGGERS
    )


#: 원천 key 색인이 없는 자식 표. 외래 키 검사가 옮기는 행마다 표 전체를 읽지 않게 옮기는 동안만 색인을 둔다.
_UNINDEXED_TABLES: Final[tuple[str, ...]] = (
    "feature.feature_price_values",
    "ops.feature_overrides",
    "ops.manual_provider_dedup_cases",
)
_CREATE_INDEXES: Final[str] = "\n".join(
    f"    CREATE INDEX tmp_{table.split('.')[1]}_identity_move ON {table} (source_entity_key);"
    for table in _UNINDEXED_TABLES
)
_DROP_INDEXES: Final[str] = "\n".join(
    f"    DROP INDEX {table.split('.')[0]}.tmp_{table.split('.')[1]}_identity_move;"
    for table in _UNINDEXED_TABLES
)


_CREATE_FUNCTION_SQL: Final[str] = (
    """
CREATE FUNCTION provider_sync.move_source_entity_identities(
    p_provider_dataset_id bigint,
    p_source_entity_type text,
    p_old_ids text[],
    p_new_ids text[],
    p_reason text
) RETURNS integer
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog'
    AS $$
DECLARE
    v_batch uuid := gen_random_uuid();
    v_count integer := cardinality(p_old_ids);
    v_moved integer;
    v_prefix text;
BEGIN
    IF v_count IS DISTINCT FROM cardinality(p_new_ids) THEN
        RAISE EXCEPTION 'identity move needs one new id per old id' USING ERRCODE = '22023';
    END IF;
    IF v_count IS NULL OR v_count = 0 THEN
        RETURN 0;
    END IF;
    SELECT provider || '|' || dataset_key || '|' || p_source_entity_type || '|'
      INTO STRICT v_prefix
      FROM provider_sync.provider_datasets
     WHERE provider_dataset_id = p_provider_dataset_id;

    -- 먼저 쓰기를 막아, 아래 확인과 이동 사이에 새 행이 끼어들지 못하게 한다.
"""
    + _switch("DISABLE")
    + "\n"
    + _CREATE_INDEXES
    + """
    LOCK TABLE provider_sync.provider_feature_identities IN SHARE ROW EXCLUSIVE MODE;

    INSERT INTO provider_sync.source_identity_moves (
        batch_id, provider_dataset_id, source_entity_type, old_source_entity_id,
        new_source_entity_id, old_source_entity_key, new_source_entity_key, reason
    )
    SELECT v_batch, p_provider_dataset_id, p_source_entity_type, pair.old_id, pair.new_id,
           entity.source_entity_key,
           'se_' || encode(sha256(convert_to(v_prefix || pair.new_id, 'UTF8')), 'hex'), p_reason
      FROM unnest(p_old_ids, p_new_ids) AS pair(old_id, new_id)
      JOIN provider_sync.source_entities AS entity
        ON entity.provider_dataset_id = p_provider_dataset_id
       AND entity.source_entity_type = p_source_entity_type
       AND entity.source_entity_id = pair.old_id;
    GET DIAGNOSTICS v_moved = ROW_COUNT;
    IF v_moved <> v_count THEN
        RAISE EXCEPTION '% of % source identities do not exist', v_count - v_moved, v_count
            USING ERRCODE = '23503', CONSTRAINT = 'ck_source_identity_moves_source';
    END IF;
    IF EXISTS (
        SELECT 1 FROM unnest(p_new_ids) AS target(new_id) GROUP BY new_id HAVING count(*) > 1
    ) OR EXISTS (
        SELECT 1
          FROM unnest(p_new_ids) AS target(new_id)
          JOIN provider_sync.source_entities AS entity
            ON entity.provider_dataset_id = p_provider_dataset_id
           AND entity.source_entity_type = p_source_entity_type
           AND entity.source_entity_id = target.new_id
    ) OR EXISTS (
        SELECT 1
          FROM unnest(p_new_ids) AS target(new_id)
          JOIN provider_sync.provider_feature_identities AS claim
            ON claim.provider_dataset_id = p_provider_dataset_id
           AND claim.natural_key = target.new_id
    ) THEN
        RAISE EXCEPTION 'target source identity is already in use'
            USING ERRCODE = '23505', CONSTRAINT = 'ck_source_identity_moves_target';
    END IF;
    ANALYZE provider_sync.source_identity_moves;

    -- 외래 키는 문장이 끝날 때 검사하므로 부모와 자식을 한 문장에서 함께 옮긴다.
    WITH moved AS MATERIALIZED (
        SELECT old_source_entity_key AS old_key, new_source_entity_key AS new_key,
               old_source_entity_id AS old_id, new_source_entity_id AS new_id
          FROM provider_sync.source_identity_moves WHERE batch_id = v_batch
    ), entities AS (
        UPDATE provider_sync.source_entities AS t
           SET source_entity_key = moved.new_key, source_entity_id = moved.new_id
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), records AS (
        UPDATE provider_sync.source_records AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), heads AS (
        UPDATE provider_sync.source_entity_heads AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), links AS (
        UPDATE provider_sync.source_links AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), claims AS (
        UPDATE provider_sync.provider_feature_identities AS t SET natural_key = moved.new_id
          FROM moved
         WHERE t.provider_dataset_id = p_provider_dataset_id AND t.natural_key = moved.old_id
    ), primary_sources AS (
        UPDATE feature.feature_primary_sources AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), base_values AS (
        UPDATE feature.feature_base_field_values AS t SET source_entity_key = moved.new_key
          FROM moved
         WHERE t.provider_dataset_id = p_provider_dataset_id
           AND t.source_entity_key = moved.old_key
    ), shadows AS (
        UPDATE feature.provider_field_shadow_candidates AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), candidates AS (
        UPDATE feature.theme_feature_candidates AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), reviews AS (
        UPDATE ops.enrichment_review_queue AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), overrides AS (
        UPDATE ops.feature_overrides AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    ), manual_cases AS (
        UPDATE ops.manual_provider_dedup_cases AS t SET source_entity_key = moved.new_key
          FROM moved WHERE t.source_entity_key = moved.old_key
    )
    UPDATE ops.data_integrity_violations AS t
       SET payload = t.payload || jsonb_build_object(
               'source_entity_id', moved.new_id,
               'dedupe_key', 'av2_' || encode(sha256(convert_to(
                   v_prefix || moved.new_id || '|' || t.violation_type, 'UTF8')), 'hex'))
      FROM moved
     WHERE t.provider_dataset_id = p_provider_dataset_id
       AND t.status IN ('open', 'acknowledged')
       AND t.payload ->> 'dedupe_key' = 'av2_' || encode(sha256(convert_to(
               v_prefix || moved.old_id || '|' || t.violation_type, 'UTF8')), 'hex');

    -- 계보 key는 trigger가 새 원천 항목을 읽어 다시 계산한다.
    UPDATE provider_sync.source_entity_heads AS head
       SET lineage_key = moved.new_source_entity_id
      FROM provider_sync.source_identity_moves AS moved
     WHERE moved.batch_id = v_batch AND head.source_entity_key = moved.new_source_entity_key;

    -- 미뤄 둔 head 완결성 검사를 지금 끝내야 trigger를 다시 켤 수 있다.
    SET CONSTRAINTS provider_sync.trg_source_records_head_completeness,
        provider_sync.trg_source_entity_heads_completeness IMMEDIATE;
    SET CONSTRAINTS provider_sync.trg_source_records_head_completeness,
        provider_sync.trg_source_entity_heads_completeness DEFERRED;
"""
    + _DROP_INDEXES
    + "\n"
    + _switch("ENABLE")
    + """
    RETURN v_moved;
END;
$$
"""
)

_REVOKE_SQL: Final[str] = (
    "REVOKE ALL ON FUNCTION provider_sync.move_source_entity_identities("
    "bigint, text, text[], text[], text) FROM PUBLIC"
)

_PREFLIGHT_JOBS_SQL: Final[str] = """
DO $guard$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM ops.import_jobs AS job
          JOIN ops.import_job_datasets AS member ON member.job_id = job.job_id
          JOIN provider_sync.provider_datasets AS dataset
            ON dataset.provider_dataset_id = member.provider_dataset_id
         WHERE job.status IN ('queued', 'running') AND dataset.provider = 'python-mois-api'
        UNION ALL
        SELECT 1
          FROM ops.feature_update_request_datasets AS member
          JOIN ops.feature_update_requests AS request ON request.request_id = member.request_id
          JOIN ops.import_jobs AS job ON job.job_id = request.job_id
          JOIN provider_sync.provider_datasets AS dataset
            ON dataset.provider_dataset_id = member.provider_dataset_id
         WHERE job.status IN ('queued', 'running') AND dataset.provider = 'python-mois-api'
    ) THEN
        RAISE EXCEPTION '486: unfinished MOIS license job, drain first';
    END IF;
END
$guard$
"""

_MOVE_SQL: Final[str] = f"""
DO $move$
DECLARE
    v_slugs constant text[] := ARRAY[{", ".join(f"'{slug}'" for slug in _SLUGS)}];
    v_dataset_id bigint;
    v_old_ids text[];
    v_new_ids text[];
    v_missing bigint;
BEGIN
    -- 원천 표를 읽는 cursor가 열린 채로는 trigger를 끌 수 없어, 대상을 배열로 다 읽은 뒤 옮긴다.
    FOR v_dataset_id IN
        SELECT provider_dataset_id FROM provider_sync.provider_datasets
         WHERE provider = 'python-mois-api' ORDER BY provider_dataset_id
    LOOP
        SELECT array_agg(target.old_id ORDER BY target.old_id),
               array_agg(
                   split_part(target.old_id, '::', 1) || '::' || target.authority || '::'
                   || split_part(target.old_id, '::', 2) ORDER BY target.old_id
               ),
               count(*) FILTER (WHERE target.authority !~ '^[0-9A-Za-z]+$')
          INTO v_old_ids, v_new_ids, v_missing
          FROM (
              SELECT entity.source_entity_id AS old_id,
                     coalesce(btrim(record.raw_data ->> 'opn_authority_code'), '') AS authority
                FROM provider_sync.source_entities AS entity
                LEFT JOIN provider_sync.source_entity_heads AS head
                  ON head.source_entity_key = entity.source_entity_key
                LEFT JOIN provider_sync.source_records AS record
                  ON record.source_record_key = head.current_source_record_key
               WHERE entity.provider_dataset_id = v_dataset_id
                 AND entity.source_entity_type = 'license_place'
                 AND split_part(entity.source_entity_id, '::', 1) = ANY (v_slugs)
                 AND split_part(entity.source_entity_id, '::', 3) = ''
          ) AS target;
        IF v_missing > 0 THEN
            RAISE EXCEPTION '486: % license rows have no authority code', v_missing;
        END IF;
        PERFORM provider_sync.move_source_entity_identities(
            v_dataset_id, 'license_place', v_old_ids, v_new_ids, 'add_authority'
        );
    END LOOP;

    SELECT count(*) INTO v_missing
      FROM provider_sync.provider_feature_identities AS claim
      JOIN provider_sync.provider_datasets AS dataset
        ON dataset.provider_dataset_id = claim.provider_dataset_id
     WHERE dataset.provider = 'python-mois-api'
       AND split_part(claim.natural_key, '::', 1) = ANY (v_slugs)
       AND split_part(claim.natural_key, '::', 3) = '';
    IF v_missing > 0 THEN
        RAISE EXCEPTION '486: % license identities have no source entity', v_missing;
    END IF;
END
$move$
"""

#: 나중 묶음부터 거꾸로 돌린다. 함수가 새 묶음을 적으므로 대상은 먼저 고정한다.
_REVERT_SQL: Final[str] = """
DO $revert$
DECLARE
    v_batch record;
BEGIN
    FOR v_batch IN
        SELECT provider_dataset_id AS dataset_id, source_entity_type AS entity_type, reason,
               array_agg(new_source_entity_id ORDER BY move_id) AS current_ids,
               array_agg(old_source_entity_id ORDER BY move_id) AS former_ids
          FROM provider_sync.source_identity_moves
         GROUP BY batch_id, provider_dataset_id, source_entity_type, reason
         ORDER BY max(move_id) DESC
    LOOP
        PERFORM provider_sync.move_source_entity_identities(
            v_batch.dataset_id, v_batch.entity_type, v_batch.current_ids, v_batch.former_ids,
            v_batch.reason
        );
    END LOOP;
END
$revert$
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
        '486_mois_authority_identity'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _PREFLIGHT_JOBS_SQL,
    _CREATE_TABLE_SQL,
    _CREATE_DISTINCTIONS_SQL,
    _CREATE_FUNCTION_SQL,
    _REVOKE_SQL,
    _MOVE_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)

_DOWNGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _PREFLIGHT_JOBS_SQL,
    _REVERT_SQL,
    "DROP FUNCTION provider_sync.move_source_entity_identities(bigint, text, text[], text[], text)",
    "DROP TABLE provider_sync.source_identity_moves",
    "DROP TABLE provider_sync.source_identity_distinctions",
    "SET ROLE " + _SCHEMA_OWNER,
)


def _run(statements: tuple[str, ...]) -> None:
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
    for name, cap in (("lock_timeout", 5000), ("statement_timeout", 2400000)):
        prior = int(settings[name])
        bind.execute(
            text("SELECT set_config(:name,:value,true)"),
            {"name": name, "value": str(min(prior, cap) if prior else cap)},
        )
    for statement in statements:
        bind.exec_driver_sql(statement)
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))


def upgrade() -> None:
    """옛 값 → 새 값을 기록하며 식별값을 옮기고 receipt head CHECK에 486을 더한다."""
    _run(_UPGRADE_STATEMENTS)


def downgrade() -> None:
    """기록을 거꾸로 따라가 옛 식별값으로 돌리고 표와 함수를 지운다."""
    _run(_DOWNGRADE_STATEMENTS)
