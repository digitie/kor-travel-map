"""관광사진 장소 이미지 표를 만든다 — ADR-130 관광사진(TourAPI ``PhotoGalleryService1``).

Revision ID: 465_place_gallery_images
Revises: 464_park_village_datasets

왜 필요한가. 한국관광공사 관광사진 갤러리(공공누리 제1유형)로 이미지가 없는 장소를 보강한다. 갤러리
응답에는 TourAPI 장소 ``contentid``와 잇는 필드가 없어 제목·촬영장소 텍스트로 매칭하고(ADR-130
결정 5·6, 모호하면 담지 않음), 매칭 결과를 **Feature 밖 파생 표**에 둔다 —
``visitor_info``는 그
place의 primary 원천 소유라 건드리지 않는다(ADR-126 개정 2). 공개 상세는 이 표의 이미지를
``visitor_info.images`` 뒤에 잇는다(결정 8).

무엇을 하는가.

- ``feature.place_gallery_images(feature_id, gallery_content_id PK, position, image_url, title,
  photographer, photography_month, photography_location, source_modified_at, match_rule,
  match_evidence, refreshed_at)``. 소유자 ``ktm_feature_schema_owner``. 런타임 권한(SELECT·INSERT·
  UPDATE·DELETE)은 배포 조정기(``infra/runtime_privileges.py``
  ``_FEATURE_TABLE_PRIVILEGES``)가 건다.
  ``feature.features`` FK는 두지 않는다(검색 인지도 표와 같다 — Feature 쓰기·삭제 경로와 잠금을
  엮지 않는다. 은퇴한 Feature의 행은 공개 읽기가 보지 않고
  다음 갱신이 지운다).
- receipt head CHECK에 이 revision을 더한다.

번호. 머지 순서대로 main head 뒤에 선다 — 번호는 병행 PR 머지 순서로 바뀔 수 있어 본문·문서는 이 revision을
이름(``place_gallery_images``)으로 부른다. 재번호 때 맞출 것은 파일 이름·``revision``·``down_revision``·
:data:`_PRIOR_RECEIPT_HEADS`뿐이다.

채우기. 이 migration은 표만 만든다. Dagster ``tourapi_photo_gallery_images_job``(주 1회, 기본
STOPPED)이 채운다 — 비어 있으면 공개 응답은 이 revision 전과 같다.

잠금. 새 표를 만들 뿐 기존 표를 잠그지 않는다. receipt 표 CHECK 교체만 ``ACCESS EXCLUSIVE``
(작은 표)를 잡으므로 ``lock_timeout`` 1초, ``statement_timeout`` 30초로 묶는다. 마지막 문장은
``SET ROLE
ktm_feature_schema_owner``다(alembic_version UPDATE가 그 롤로 돈다).

forward-only. 되돌릴 일이 생기면 forward revision으로 표를 지운다 — 공개 응답은 갤러리 없는 모양으로
돌아간다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy import text

from alembic import op

revision: str = "465_place_gallery_images"
down_revision: str | Sequence[str] | None = "464_park_village_datasets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final[str] = "ktm_feature_schema_owner"

_CREATE_GALLERY_SQL: Final[str] = """
CREATE TABLE feature.place_gallery_images (
    feature_id uuid NOT NULL,
    gallery_content_id text NOT NULL,
    position smallint NOT NULL,
    image_url text NOT NULL,
    title text NOT NULL,
    photographer text,
    photography_month text,
    photography_location text,
    source_modified_at timestamp with time zone,
    match_rule text NOT NULL,
    match_evidence jsonb NOT NULL,
    refreshed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pk_place_gallery_images PRIMARY KEY (feature_id, gallery_content_id),
    CONSTRAINT ck_place_gallery_images_position CHECK (position BETWEEN 0 AND 29),
    CONSTRAINT ck_place_gallery_images_url CHECK (image_url ~ '^https?://'),
    CONSTRAINT ck_place_gallery_images_month CHECK (
        photography_month IS NULL OR photography_month ~ '^[0-9]{6}$'
    ),
    CONSTRAINT ck_place_gallery_images_evidence CHECK (jsonb_typeof(match_evidence) = 'object')
)
"""

_OWNER_GALLERY_SQL: Final[str] = (
    "ALTER TABLE feature.place_gallery_images OWNER TO " + _SCHEMA_OWNER
)

#: receipt head CHECK 허용 집합 = 직전 revision(``down_revision``)의 허용 집합 + 이 revision.
#: 재번호(머지 순서 조정) 때는 ``revision``·``down_revision``과 이 직전 집합만 맞춘다 — 마지막 원소는
#: ``revision``에서 따라온다(``tests/lint/test_receipt_head_check_covers_the_graph_head.py``가 graph의
#: 모든 revision을 요구한다).
_PRIOR_RECEIPT_HEADS: Final[tuple[str, ...]] = (
    "300",
    "301_m03_import_children",
    "302_m03_child_issuance",
    "303_m05_payload_hash_domain",
    "304_m05_detector_manuals",
    "305_m05_relitigation_fence",
    "306_m02_manual_feature_purge",
    "307_m02_truncate_fence",
    "308_t39_provider_identities",
    "309_t39_feature_id_rekey",
    "310_seoul_source_move",
    "311_seal_member_digest",
    "312_route_geometry_sidecar",
    "313_single_service_role",
    "400",
    "401_retire_map_kma_refresh",
    "402_remove_map_weather_data",
    "403_drop_kma_notice_lineage",
    "404_transport_provider_identity",
    "405_mois_freshness_sla",
    "406_feature_write_gate",
    "407_feature_geocode_stamps",
    "408_kor_travel_geo_releases",
    "409_geo_release_item_reasons",
    "410_provider_field_shadow",
    "411_scoped_feature_write_kernel",
    "412_provider_scalar_projection",
    "413_legacy_sql_protocol_entry",
    "414_manual_dedup_protocol",
    "415_state_lifecycle_protocol",
    "416_field_override_protocol",
    "417_protocol_ex_reentry",
    "418_creation_protocol",
    "419_retire_pg_transport_values",
    "420_exclusive_provider_refresh",
    "421_stamp_writer_boundary",
    "422_heritage_evidence_reader",
    "423_exclusive_context_select",
    "424_tracking_protocol_prefix",
    "425_provider_base_update_first",
    "426_provider_patch_protocol",
    "427_transport_airport_reader",
    "428_bounded_curation_capture",
    "429_strict_sh_data_guards",
    "430_provider_snapshot_recovery",
    "431_transport_rest_reader",
    "432_rest_snapshot_atomic",
    "433_snapshot_ready_plan_reset",
    "434_protocol_entry_narrowing",
    "435_retire_sh_snapshot_path",
    "436_feature_search_aliases",
    "437_feature_command_fingerprints",
    "438_transport_reference_places",
    "439_traditional_market_dataset",
    "441_tourapi_attraction_dataset",
    "442_mois_brand_search_aliases",
    "444_trip_search_aliases",
    "446_mcst_place_attributes",
    "447_admin_search_trgm_indexes",
    "448_mcst_theme_transition",
    "449_tourapi_festivals_primary",
    "450_incheon_airport_search_alias",
    "451_feature_search_prominence",
    "452_lotte_hotel_search_alias",
    "453_features_autovacuum",
    "454_route_cluster_markers",
    "455_feature_cluster_points",
    "456_feature_update_retry",
    "457_event_clock_slots",
    "458_live_topic_commit_bump",
    "459_feature_primary_sources",
    "460_visitor_info_provider_owned",
    "461_source_entity_withdrawal",
    "462_representative_base_writes",
    "463_place_wikipedia_matches",
    "464_park_village_datasets",
)
_RECEIPT_HEADS: Final[tuple[str, ...]] = (*_PRIOR_RECEIPT_HEADS, revision)

_RECEIPT_HEAD_CHECK_SQL: Final[str] = (
    """
ALTER TABLE ops.application_schema_operation_receipts
    DROP CONSTRAINT ck_application_schema_operation_receipts_head,
    ADD CONSTRAINT ck_application_schema_operation_receipts_head CHECK(destination_head IN (
"""
    + ",\n".join(f"        '{head}'" for head in _RECEIPT_HEADS)
    + """
    ))
"""
)


#: 실행 순서대로의 upgrade 문장. 창은 소유자 롤로 열고 같은 롤로 끝난다(451과 같다).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _CREATE_GALLERY_SQL,
    _OWNER_GALLERY_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def upgrade() -> None:
    """관광사진 장소 이미지 표를 만들고 receipt head CHECK에 이 revision을 더한다(채우기는 Dagster job)."""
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
    """되돌리지 않는다 — 갤러리 표는 forward revision으로만 걷는다."""
    raise RuntimeError(
        f"{revision} is forward-only: 갤러리 표는 forward revision으로만 걷는다."
    )
