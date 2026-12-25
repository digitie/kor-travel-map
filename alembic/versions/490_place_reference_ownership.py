"""교통 조회 키를 원천 소유로 다루고 십리대숲의 다른 이름 두 개를 더한다.

Revision ID: 490_place_reference_ownership
Revises: 489_public_api_key_limits

1. ``facility_info.transport_ref``를 460의 ``visitor_info``와 같게 다룬다(T-TRANSPORT-REF-OWNED).
   운영자가 ``place.facility_info``를 고친 장소도 이 키만은 원천 값을 따르고, 운영자 값에 든 이
   키는 버린다. 두 루틴의 본문만 바꾸고 소유자, 권한, 설정은 그대로다. 이미 굳은 행은 그 원천의
   다음 갱신 패치에서 풀린다.
2. 붙여 쓴 정식 이름을 찾지 못하던 "십리대숲"과 "울산 십리대숲"의 별칭을 더한다
   (T-TRIP-DATA-GAPS). 이미 있는 별칭은 덮지 않는다.

되돌리기. ``alembic downgrade 489_public_api_key_limits``가 루틴 본문을 489의 글자 그대로 돌려놓고
이 revision이 넣은 별칭을 지운다. receipt head CHECK는 490을 허용한 채로 둔다. 옛 앱은 이 revision을
적용한 DB에서도 그대로 돈다. 루틴의 이름과 인자가 같다.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import text

from alembic import op

revision: str = "490_place_reference_ownership"
down_revision: str | Sequence[str] | None = "489_public_api_key_limits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA_OWNER: Final = "ktm_feature_schema_owner"
_STATE_OWNER: Final = "ktm_feature_state_procedure_owner"

#: (정규화한 검색어, 정식 이름, 메모). 검색어는 ``feature_repo.search_alias_key`` 형식이다.
SIMNI_BAMBOO_ALIASES: Final[tuple[tuple[str, str, str], ...]] = (
    ("십리대숲", "태화강 국가정원십리대숲", "490 울산 태화강의 대숲. 정식 이름은 붙여 쓴다"),
    ("울산십리대숲", "태화강 국가정원십리대숲", "490 지역 이름을 앞에 붙인 말"),
)

PATCH_SIGNATURE: Final = (
    "feature.apply_provider_feature_field_patch(uuid,bigint,text,text,bigint,jsonb,jsonb)"
)
AUTHOR_SIGNATURE: Final = (
    "feature.author_feature_field_overrides(uuid,bigint,text,text,bigint,jsonb,jsonb)"
)

_PATCH_OLD: Final = """\
            -- 460 ADR-126: visitor_info는 원천 소유 — override가 있어도 이 키만 원천 값.
            WHEN p_values ? 'place.facility_info'
            THEN (place.facility_info - 'visitor_info')
                 || CASE WHEN (p_values -> 'place.facility_info') ? 'visitor_info'
                         THEN jsonb_build_object(
                             'visitor_info', p_values -> 'place.facility_info' -> 'visitor_info')
                         ELSE '{}'::jsonb END
"""
_PATCH_NEW: Final = """\
            -- 460·490: 원천 소유인 두 키는 override가 있어도 원천 값이다.
            WHEN p_values ? 'place.facility_info'
            THEN (place.facility_info - 'visitor_info' - 'transport_ref')
                 || CASE WHEN (p_values -> 'place.facility_info') ? 'visitor_info'
                         THEN jsonb_build_object(
                             'visitor_info', p_values -> 'place.facility_info' -> 'visitor_info')
                         ELSE '{}'::jsonb END
                 || CASE WHEN (p_values -> 'place.facility_info') ? 'transport_ref'
                         THEN jsonb_build_object(
                             'transport_ref', p_values -> 'place.facility_info' -> 'transport_ref')
                         ELSE '{}'::jsonb END
"""
_AUTHOR_LOOP_OLD: Final = """\
            (p_values -> 'place.facility_info') - 'visitor_info');
"""
_AUTHOR_LOOP_NEW: Final = """\
            (p_values -> 'place.facility_info') - 'visitor_info' - 'transport_ref');
"""
_AUTHOR_OLD: Final = """\
            -- 460 ADR-126: visitor_info는 원천 소유다. 운영자 값에서 떼고 현재 값을 둔다.
            WHEN p_values ? 'place.facility_info'
            THEN ((p_values -> 'place.facility_info') - 'visitor_info')
                 || CASE WHEN place.facility_info ? 'visitor_info'
                         THEN jsonb_build_object(
                             'visitor_info', place.facility_info -> 'visitor_info')
                         ELSE '{}'::jsonb END
"""
_AUTHOR_NEW: Final = """\
            -- 460·490: 원천 소유인 두 키는 운영자 값에서 떼고 현재 값을 둔다.
            WHEN p_values ? 'place.facility_info'
            THEN ((p_values -> 'place.facility_info') - 'visitor_info' - 'transport_ref')
                 || CASE WHEN place.facility_info ? 'visitor_info'
                         THEN jsonb_build_object(
                             'visitor_info', place.facility_info -> 'visitor_info')
                         ELSE '{}'::jsonb END
                 || CASE WHEN place.facility_info ? 'transport_ref'
                         THEN jsonb_build_object(
                             'transport_ref', place.facility_info -> 'transport_ref')
                         ELSE '{}'::jsonb END
"""

#: 489 본문의 SHA-256과 바꿀 곳(옛, 새). 다르면 아무것도 바꾸지 않고 멈춘다.
_ROUTINES: Final[dict[str, tuple[str, tuple[tuple[str, str], ...]]]] = {
    PATCH_SIGNATURE: (
        "10f2dd375bc0c85ff16e85bb74454230013aa13d1e3d166b2f4883b05a980641",
        ((_PATCH_OLD, _PATCH_NEW),),
    ),
    AUTHOR_SIGNATURE: (
        "51df2bd7a8512d0b9ec25b0afbac1c990bf6c80c6281180f87868cf96f985814",
        ((_AUTHOR_LOOP_OLD, _AUTHOR_LOOP_NEW), (_AUTHOR_OLD, _AUTHOR_NEW)),
    ),
}

_CATALOG_SQL: Final = """SELECT r.rolname AS owner,p.prokind::text AS kind,p.prosecdef,
 l.lanname AS language,p.proconfig AS config,p.proacl::text[] AS acl,
 p.prosrc AS body,pg_get_functiondef(p.oid) AS definition
 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner JOIN pg_language l ON l.oid=p.prolang
 WHERE p.oid=to_regprocedure(:signature)
"""
_PRESERVED: Final = ("owner", "kind", "prosecdef", "language", "config", "acl")


def _literal(value: str) -> str:
    # 값은 위 상수뿐이다. 따옴표, 역슬래시, 콜론(``text()`` bind 표식)이면 거부한다.
    if "'" in value or "\\" in value or ":" in value:
        raise ValueError(f"alias seed value is not SQL-literal safe: {value!r}")
    return f"'{value}'"


_ALIAS_ROWS: Final[str] = ",\n".join(
    "    (" + ", ".join(_literal(value) for value in row) + ")" for row in SIMNI_BAMBOO_ALIASES
)
_SEED_ALIASES_SQL: Final[str] = (
    "INSERT INTO feature.feature_search_aliases (alias, canonical_name, note)\nVALUES\n"
    + _ALIAS_ROWS
    + "\nON CONFLICT (alias) DO NOTHING"
)
_REMOVE_ALIASES_SQL: Final[str] = (
    "DELETE FROM feature.feature_search_aliases\n"
    "WHERE (alias, canonical_name, note) IN (\n" + _ALIAS_ROWS + "\n)"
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
        '490_place_reference_ownership'
    ))
"""

_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _SEED_ALIASES_SQL,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)
_DOWNGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _REMOVE_ALIASES_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def edited_body(signature: str, body: str) -> str:
    """489 본문을 490 본문으로 바꾼다."""
    expected_sha, edits = _ROUTINES[signature]
    if hashlib.sha256(body.encode()).hexdigest() != expected_sha:
        raise RuntimeError("489 body changed: " + signature)
    for old, new in edits:
        if body.count(old) != 1:
            raise RuntimeError("490 edit anchor is not unique: " + signature)
        body = body.replace(old, new, 1)
    return body


def _restored_body(signature: str, body: str) -> str:
    """490 본문을 489 본문으로 되돌린다. 489와 한 글자라도 다르면 멈춘다."""
    expected_sha, edits = _ROUTINES[signature]
    for old, new in reversed(edits):
        if body.count(new) != 1:
            raise RuntimeError("490 body changed: " + signature)
        body = body.replace(new, old, 1)
    if hashlib.sha256(body.encode()).hexdigest() != expected_sha:
        raise RuntimeError("490 body changed: " + signature)
    return body


def _catalog(bind: Any, signature: str) -> Any:
    row = bind.execute(text(_CATALOG_SQL), {"signature": signature}).mappings().one_or_none()
    if row is None:
        raise RuntimeError("490 signature not found: " + signature)
    return row


def _replace_routines(bind: Any, *, restore: bool) -> None:
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    planned: list[tuple[str, Any, str]] = []
    for signature in _ROUTINES:
        row = _catalog(bind, signature)
        if (
            row["owner"] != _STATE_OWNER
            or row["kind"] != "p"
            or not row["prosecdef"]
            or row["language"] != "plpgsql"
            or row["definition"].count(row["body"]) != 1
        ):
            raise RuntimeError("490 owner/kind/security/definition changed: " + signature)
        body = str(row["body"])
        changed = _restored_body(signature, body) if restore else edited_body(signature, body)
        planned.append((signature, row, changed))

    granted = not bool(
        bind.scalar(
            text("SELECT has_schema_privilege(:owner,'feature','CREATE')"),
            {"owner": _STATE_OWNER},
        )
    )
    if granted:
        bind.execute(text("GRANT CREATE ON SCHEMA feature TO " + _STATE_OWNER))
    bind.execute(text("SET ROLE " + _STATE_OWNER))
    for _signature, row, changed in planned:
        # 본문의 콜론(``::jsonb``)은 bind가 아니므로 ``text()``를 거치지 않는다.
        bind.exec_driver_sql(row["definition"].replace(row["body"], changed, 1))
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    for signature, prior, changed in planned:
        after = _catalog(bind, signature)
        if any(prior[key] != after[key] for key in _PRESERVED) or after["body"] != changed:
            raise RuntimeError("490 replacement differs from its plan: " + signature)
    if granted:
        bind.execute(text("REVOKE CREATE ON SCHEMA feature FROM " + _STATE_OWNER))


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
    """두 루틴을 바꾸고 별칭 두 개를 더한다."""
    _run(_UPGRADE_STATEMENTS, restore=False)


def downgrade() -> None:
    """루틴 본문을 489로 돌려놓고 이 revision이 넣은 별칭을 지운다."""
    _run(_DOWNGRADE_STATEMENTS, restore=True)
