"""460: ADR-126 — ``facility_info.visitor_info``는 원천 소유다(override가 덮거나 굳히지 않는다).

Revision ID: 460_visitor_info_provider_owned
Revises: 459_feature_primary_sources

왜 필요한가. 운영자 override의 단위는 ``place.facility_info`` 열 전체다. 관리자 detail 수정은
subtype 열 전부를 override로 남기므로(``_override_payload_for_change``) ``business_hours``만 고쳐도
``facility_info`` override가 생긴다. 그러면
``feature.apply_provider_feature_field_patch``가 ``facility_info``를 통째로 건너뛰어 방문 안내
(``visitor_info`` — 원천 문장 그대로·원천 기관 출처)가 그 시점 값으로 영원히 굳었다(ADR-126 결과의
"부정"에 적어 둔 성질). 방문 안내는 원천 문장이라 운영자가 고칠 값이 아니고, 굳은 사본은 원천
기관 이름을 단 낡은 문장이 된다.

무엇을 하는가 — 두 루틴의 ``facility_info`` 대입 한 곳씩만 바꾼다(본문 SHA-256 고정, 바늘 하나).

- ``apply_provider_feature_field_patch``: ``place.facility_info`` override가 있어도 ``visitor_info``
  키만은 원천 값으로 바꾼다(원천이 키를 빼면 지운다). 나머지 키는 종전대로 운영자 값이다.
- ``author_feature_field_overrides``: 운영자 값에서 ``visitor_info``를 떼고(override 원장
  ``override_value``에도 남기지 않는다) 현재 값을 그대로 둔다. Python 경계
  (``author_admin_feature_field_overrides`` — PATCH·생성·``POST …/field-overrides`` 공통)는
  ``visitor_info``가 든 operator 입력을 먼저 거부한다(422) — DB 쪽은 그 우회까지 막는 방어선이다.
- ``revoke_feature_field_overrides``는 그대로다(원천 base 값 전체로 되돌린다 — 이미 맞다).

데이터는 고치지 않는다. 이미 굳은 행은 그 원천의 다음 갱신 패치에서 풀린다(원천 payload가 같아
패치가 없으면 그대로다 — 운영 확인 질의는 ADR-126 개정 절). forward-only.
"""

from __future__ import annotations

import hashlib
from typing import Any, Final

from sqlalchemy import text

from alembic import op

revision: str = "460_visitor_info_provider_owned"
down_revision: str | None = "459_feature_primary_sources"
branch_labels: str | None = None
depends_on: str | None = None

_SCHEMA_OWNER: Final = "ktm_feature_schema_owner"
_STATE_OWNER: Final = "ktm_feature_state_procedure_owner"

_PATCH_OLD: Final = """            facility_info = CASE
            WHEN p_values ? 'place.facility_info'
             AND NOT feature.has_active_feature_override(p_feature_id, 'place.facility_info')
            THEN p_values -> 'place.facility_info'
            ELSE place.facility_info
        END,"""
_PATCH_NEW: Final = """            facility_info = CASE
            WHEN p_values ? 'place.facility_info'
             AND NOT feature.has_active_feature_override(p_feature_id, 'place.facility_info')
            THEN p_values -> 'place.facility_info'
            -- 460 ADR-126: visitor_info는 원천 소유 — override가 있어도 이 키만 원천 값.
            WHEN p_values ? 'place.facility_info'
            THEN (place.facility_info - 'visitor_info')
                 || CASE WHEN (p_values -> 'place.facility_info') ? 'visitor_info'
                         THEN jsonb_build_object(
                             'visitor_info', p_values -> 'place.facility_info' -> 'visitor_info')
                         ELSE '{}'::jsonb END
            ELSE place.facility_info
        END,"""

_AUTHOR_OLD: Final = """            facility_info = CASE
            WHEN p_values ? 'place.facility_info'
            THEN p_values -> 'place.facility_info'
            ELSE place.facility_info
        END,"""
_AUTHOR_NEW: Final = """            facility_info = CASE
            -- 460 ADR-126: visitor_info는 원천 소유다. 운영자 값에서 떼고 현재 값을 둔다.
            WHEN p_values ? 'place.facility_info'
            THEN ((p_values -> 'place.facility_info') - 'visitor_info')
                 || CASE WHEN place.facility_info ? 'visitor_info'
                         THEN jsonb_build_object(
                             'visitor_info', place.facility_info -> 'visitor_info')
                         ELSE '{}'::jsonb END
            ELSE place.facility_info
        END,"""

_AUTHOR_LOOP_OLD: Final = """
    FOR v_field_path, v_value IN SELECT key, value FROM jsonb_each(p_values) LOOP
"""
_AUTHOR_LOOP_NEW: Final = """
    -- 460 ADR-126: 운영자 값의 visitor_info는 override 원장(override_value)에도 남기지 않는다.
    IF jsonb_typeof(p_values -> 'place.facility_info') = 'object' THEN
        p_values := jsonb_set(
            p_values, ARRAY['place.facility_info'],
            (p_values -> 'place.facility_info') - 'visitor_info');
    END IF;
    FOR v_field_path, v_value IN SELECT key, value FROM jsonb_each(p_values) LOOP
"""

#: 459 head의 본문 SHA-256과 바늘(옛, 새) 목록. 다르면 아무것도 바꾸지 않고 멈춘다.
_ROUTINES: Final[dict[str, tuple[str, tuple[tuple[str, str], ...]]]] = {
    "feature.apply_provider_feature_field_patch(uuid,bigint,text,text,bigint,jsonb,jsonb)": (
        "771091f276613a690c5d16f4b0b7cacf635941dd50e30e9edabd7516efcc98be",
        ((_PATCH_OLD, _PATCH_NEW),),
    ),
    "feature.author_feature_field_overrides(uuid,bigint,text,text,bigint,jsonb,jsonb)": (
        "c37ec5cb0782afe229cbe791e0e53032fb2ebf711341f0b1ae849888bde13e30",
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

#: receipt head CHECK — graph의 모든 revision을 열거한다(중간 revision으로 설치된 DB 보호).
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
        '460_visitor_info_provider_owned'
    ))
"""

#: 루틴 교체 뒤 실행하는 정적 문장. 소유자 롤로 끝난다(alembic_version 갱신 권한).
_UPGRADE_STATEMENTS: Final[tuple[str, ...]] = (
    "SET ROLE " + _SCHEMA_OWNER,
    _RECEIPT_HEAD_CHECK_SQL,
    "SET ROLE " + _SCHEMA_OWNER,
)


def _edited(signature: str, body: str) -> str:
    expected_sha, edits = _ROUTINES[signature]
    if hashlib.sha256(body.encode()).hexdigest() != expected_sha:
        raise RuntimeError("459 body changed: " + signature)
    for old, new in edits:
        if body.count(old) != 1:
            raise RuntimeError("460 edit anchor is not unique: " + signature)
        body = body.replace(old, new, 1)
    return body


def _catalog(bind: Any, signature: str) -> Any:
    row = bind.execute(text(_CATALOG_SQL), {"signature": signature}).mappings().one_or_none()
    if row is None:
        raise RuntimeError("460 signature not found: " + signature)
    return row


_LOCK_TIMEOUT_CAP_MS: Final = 1000
_STATEMENT_TIMEOUT_CAP_MS: Final = 30000


def upgrade() -> None:
    bind = op.get_bind()
    # 435·458과 같은 관례: 기존 값과 상한 중 작은 값(0 = 무제한이면 상한)으로 줄이고 끝에 되돌린다.
    settings = {
        str(name): str(value)
        for name, value in bind.execute(
            text(
                "SELECT name,setting FROM pg_settings "
                "WHERE name IN ('lock_timeout','statement_timeout')"
            )
        ).all()
    }
    for name, cap in (
        ("lock_timeout", _LOCK_TIMEOUT_CAP_MS),
        ("statement_timeout", _STATEMENT_TIMEOUT_CAP_MS),
    ):
        prior = int(settings[name])
        bind.execute(
            text("SELECT set_config(:name,:value,true)"),
            {"name": name, "value": str(min(prior, cap) if prior else cap)},
        )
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
            raise RuntimeError("460 owner/kind/security/definition changed: " + signature)
        changed = _edited(signature, str(row["body"]))
        planned.append((signature, row, row["definition"].replace(row["body"], changed, 1)))

    granted = not bool(
        bind.scalar(
            text("SELECT has_schema_privilege(:owner,'feature','CREATE')"),
            {"owner": _STATE_OWNER},
        )
    )
    if granted:
        bind.execute(text("GRANT CREATE ON SCHEMA feature TO " + _STATE_OWNER))
    bind.execute(text("SET ROLE " + _STATE_OWNER))
    for _signature, _row, definition in planned:
        bind.execute(text(definition))
    bind.execute(text("SET ROLE " + _SCHEMA_OWNER))
    for signature, prior, _definition in planned:
        after = _catalog(bind, signature)
        for key in _PRESERVED:
            if prior[key] != after[key]:
                raise RuntimeError("460 replacement metadata changed: " + key)
        if after["body"] != _edited(signature, str(prior["body"])):
            raise RuntimeError("460 replacement body differs from its plan: " + signature)
    if granted:
        bind.execute(text("REVOKE CREATE ON SCHEMA feature FROM " + _STATE_OWNER))
    for name, value in settings.items():
        bind.execute(text("SELECT set_config(:name,:value,true)"), {"name": name, "value": value})
    for statement in _UPGRADE_STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise RuntimeError("forward-only migration")
