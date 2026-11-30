"""463: ADR-131 — 위키백과 보조 안내의 매칭 판정·요약 표와 관리자 차단 목록.

Revision ID: 463_place_wikipedia_matches
Revises: 462_representative_base_writes

왜 필요한가. 위키백과 소개(CC BY-SA 4.0)를 원천 방문 안내(``facility_info.visitor_info`` — 원천
소유, 460)를 덮지 않는 보조 안내로 싣는다(ADR-131). 위키백과는 Feature를 만드는 원천이 아니므로
Feature 표·``facility_info``·source link에 섞지 않고, Feature 쓰기 문 밖의 파생 표 하나에 **매칭
판정과 요약을 함께** 둔다(``feature_search_prominence``(451)와 같은 모양).

무엇을 하는가.

- ``feature.place_wikipedia_matches``(feature_id PK): 판정(``state``·``reason``·
  ``match_method``·``wikidata_qid``·``article_title``)·판정 입력(``place_name``·
  ``place_fingerprint``·``rule_version``)·감사 근거(``evidence`` jsonb, 64 KiB 상한)·요약
  (``summary`` — typed ``WikipediaVisitorSupplement`` jsonb, 64 KiB 상한, 링크 호스트
  ``ko.wikipedia.org``)·판(``revision_id``·``revision_timestamp``)·시각(``decided_at``·
  ``summary_fetched_at``·``checked_at``)·두 번 관측 규칙의 첫 관측(``demotion_observed_at``·
  ``empty_intro_observed_at``)·재판정 요청(``recheck_requested``). ``matched`` 행의 QID는 부분
  유일 색인으로 한 문서 = 한 장소다. ``ambiguous(qid_taken|qid_conflict)`` 행은 노렸던 QID와
  판정 방법을 남긴다(QID 충돌 판정이 다시 읽는다).
- ``feature.place_wikipedia_blocks``((feature_id, wikidata_qid) PK): 관리자가 막은 매칭. 판정·기록·
  공개 읽기가 모두 이 목록을 지킨다. 넣기는 SQL(``docs/runbooks/wikipedia-supplements.md``).
- 두 표 소유자 ``ktm_feature_schema_owner``. 런타임 권한(판정 표 SELECT·INSERT·UPDATE·DELETE,
  차단 표 SELECT)은 배포 조정기(``infra/runtime_privileges.py``)가 건다. ``feature.features`` FK는
  두지 않는다(451·455와 같다 — purge 증거 포획·Feature 잠금과 엮지 않는다). 사라진 Feature의 판정
  행은 다음 job이 지우고, 공개 읽기는 공개·대상 범위 Feature만 본다.
- receipt head CHECK에 이 revision을 더한다.

번호(임시). #1589(``462_representative_base_writes``, ADR-133) 뒤에 잇는다. 병행 PR #1588(463)이
먼저 머지되면 464로 재번호하고 ``down_revision``을 그 463 revision id로 맞춘다(receipt CHECK 목록도
함께).

채우기. 이 migration은 표만 만든다. Dagster job ``place_wikipedia_supplements``가 채운다(기본
STOPPED schedule — 배포 뒤 수동 실행). 끄면(``KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED=false``) job이 판정
행을 전부 지운다(차단 목록은 남긴다).

잠금. 새 표를 만들 뿐 기존 표를 잠그지 않는다. receipt 표 CHECK 교체만 ``ACCESS EXCLUSIVE``(작은
표)를 잡으므로 ``lock_timeout`` 1초, ``statement_timeout`` 30초로 묶는다. 마지막 문장은
``SET ROLE ktm_feature_schema_owner``다.

forward-only. 되돌릴 일이 생기면 forward revision으로 표를 지운다 — 공개 상세는 보조 안내 없이
돌아간다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "463_place_wikipedia_matches"
down_revision: str | Sequence[str] | None = "462_representative_base_writes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_CREATE_MATCHES_SQL: Final[str] = """
CREATE TABLE feature.place_wikipedia_matches (
    feature_id uuid NOT NULL,
    state text NOT NULL,
    reason text NOT NULL,
    match_method text,
    wikidata_qid text,
    article_title text,
    place_name text NOT NULL,
    place_fingerprint text NOT NULL,
    rule_version text NOT NULL,
    evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    summary jsonb,
    revision_id bigint,
    revision_timestamp timestamp with time zone,
    decided_at timestamp with time zone DEFAULT now() NOT NULL,
    summary_fetched_at timestamp with time zone,
    checked_at timestamp with time zone,
    demotion_observed_at timestamp with time zone,
    empty_intro_observed_at timestamp with time zone,
    recheck_requested boolean DEFAULT false NOT NULL,
    CONSTRAINT pk_place_wikipedia_matches PRIMARY KEY (feature_id),
    CONSTRAINT ck_place_wikipedia_matches_state CHECK (
        state IN ('matched', 'ambiguous', 'unmatched')
    ),
    CONSTRAINT ck_place_wikipedia_matches_reason CHECK (reason ~ '^[a-z][a-z_]{1,47}$'),
    CONSTRAINT ck_place_wikipedia_matches_method CHECK (
        match_method IS NULL OR match_method IN ('identifier', 'exact_name')
    ),
    CONSTRAINT ck_place_wikipedia_matches_qid CHECK (
        wikidata_qid IS NULL OR wikidata_qid ~ '^Q[1-9][0-9]{0,11}$'
    ),
    CONSTRAINT ck_place_wikipedia_matches_matched CHECK (
        state <> 'matched'
        OR (wikidata_qid IS NOT NULL AND article_title IS NOT NULL AND match_method IS NOT NULL)
    ),
    CONSTRAINT ck_place_wikipedia_matches_claim CHECK (
        CASE
            WHEN state = 'matched' THEN true
            WHEN reason IN ('qid_taken', 'qid_conflict') THEN
                state = 'ambiguous' AND wikidata_qid IS NOT NULL AND match_method IS NOT NULL
            ELSE wikidata_qid IS NULL AND article_title IS NULL AND match_method IS NULL
        END
    ),
    CONSTRAINT ck_place_wikipedia_matches_title CHECK (
        article_title IS NULL OR (article_title <> '' AND char_length(article_title) <= 255)
    ),
    CONSTRAINT ck_place_wikipedia_matches_place_name CHECK (
        place_name <> '' AND char_length(place_name) <= 2000
    ),
    CONSTRAINT ck_place_wikipedia_matches_fingerprint CHECK (
        place_fingerprint ~ '^[0-9a-f]{32}$'
    ),
    CONSTRAINT ck_place_wikipedia_matches_rule CHECK (
        rule_version ~ '^wikipedia-match-v[1-9][0-9]{0,3}$'
    ),
    CONSTRAINT ck_place_wikipedia_matches_summary CHECK (
        (summary IS NULL) = (revision_id IS NULL)
        AND (summary IS NULL) = (summary_fetched_at IS NULL)
        AND (summary IS NULL) = (revision_timestamp IS NULL)
        AND (
            summary IS NULL
            OR (
                state = 'matched'
                AND jsonb_typeof(summary) = 'object'
                AND summary ->> 'source' = 'wikipedia'
                AND starts_with(summary ->> 'source_url', 'https://ko.wikipedia.org/')
                AND starts_with(summary ->> 'revision_url', 'https://ko.wikipedia.org/')
            )
        )
    ),
    CONSTRAINT ck_place_wikipedia_matches_summary_size CHECK (
        summary IS NULL OR octet_length(summary::text) <= 65536
    ),
    CONSTRAINT ck_place_wikipedia_matches_revision CHECK (revision_id IS NULL OR revision_id > 0),
    CONSTRAINT ck_place_wikipedia_matches_evidence CHECK (jsonb_typeof(evidence) = 'object'),
    CONSTRAINT ck_place_wikipedia_matches_evidence_size CHECK (
        octet_length(evidence::text) <= 65536
    ),
    CONSTRAINT ck_place_wikipedia_matches_pending CHECK (
        state = 'matched'
        OR (demotion_observed_at IS NULL AND empty_intro_observed_at IS NULL)
    )
)
"""

_CREATE_BLOCKS_SQL: Final[str] = """
CREATE TABLE feature.place_wikipedia_blocks (
    feature_id uuid NOT NULL,
    wikidata_qid text NOT NULL,
    reason text NOT NULL,
    blocked_by text NOT NULL,
    blocked_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pk_place_wikipedia_blocks PRIMARY KEY (feature_id, wikidata_qid),
    CONSTRAINT ck_place_wikipedia_blocks_qid CHECK (wikidata_qid ~ '^Q[1-9][0-9]{0,11}$'),
    CONSTRAINT ck_place_wikipedia_blocks_reason CHECK (
        btrim(reason) <> '' AND char_length(reason) <= 500
    ),
    CONSTRAINT ck_place_wikipedia_blocks_by CHECK (
        btrim(blocked_by) <> '' AND char_length(blocked_by) <= 200
    )
)
"""

_INDEX_SQL: Final[tuple[str, ...]] = (
    "CREATE UNIQUE INDEX uq_place_wikipedia_matches_matched_qid "
    "ON feature.place_wikipedia_matches (wikidata_qid) WHERE state = 'matched'",
    "CREATE INDEX ix_place_wikipedia_matches_claimed_qid "
    "ON feature.place_wikipedia_matches (wikidata_qid) WHERE wikidata_qid IS NOT NULL",
)

_OWNER_SQL: Final[tuple[str, ...]] = (
    "ALTER TABLE feature.place_wikipedia_matches OWNER TO " + _SCHEMA_OWNER,
    "ALTER TABLE feature.place_wikipedia_blocks OWNER TO " + _SCHEMA_OWNER,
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
        '463_place_wikipedia_matches'
    ))
"""


#: 실행 순서대로의 upgrade 문장. 창은 소유자 롤로 열고 같은 롤로 끝난다(451과 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _CREATE_MATCHES_SQL,
    _CREATE_BLOCKS_SQL,
    *_INDEX_SQL,
    *_OWNER_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def upgrade() -> None:
    """위키백과 매칭·차단 표를 만들고 receipt head CHECK에 463을 더한다(채우기는 Dagster job)."""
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
    for name, cap in (("lock_timeout", 1000), ("statement_timeout", 30000)):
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
    """되돌리지 않는다 — 위키백과 매칭 표는 forward revision으로만 걷는다."""
    raise RuntimeError(
        "463_place_wikipedia_matches is forward-only: 위키백과 매칭 표는 forward revision으로만 "
        "걷는다."
    )
