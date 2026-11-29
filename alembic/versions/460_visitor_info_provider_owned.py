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
- ``author_feature_field_overrides``: 운영자 값에서 ``visitor_info``를 떼고 현재 값을 그대로 둔다.
  Python 경계(``_override_payload_for_change``)는 ``visitor_info``가 든 operator 입력을 먼저
  거부한다(422) — DB 쪽은 그 우회까지 막는 방어선이다.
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

#: 459 head의 본문 SHA-256. 다르면 아무것도 바꾸지 않고 멈춘다.
_ROUTINES: Final[dict[str, tuple[str, str, str]]] = {
    "feature.apply_provider_feature_field_patch(uuid,bigint,text,text,bigint,jsonb,jsonb)": (
        "771091f276613a690c5d16f4b0b7cacf635941dd50e30e9edabd7516efcc98be",
        _PATCH_OLD,
        _PATCH_NEW,
    ),
    "feature.author_feature_field_overrides(uuid,bigint,text,text,bigint,jsonb,jsonb)": (
        "c37ec5cb0782afe229cbe791e0e53032fb2ebf711341f0b1ae849888bde13e30",
        _AUTHOR_OLD,
        _AUTHOR_NEW,
    ),
}

_CATALOG_SQL: Final = """SELECT r.rolname AS owner,p.prokind::text AS kind,p.prosecdef,
 l.lanname AS language,p.proconfig AS config,p.proacl::text[] AS acl,
 p.prosrc AS body,pg_get_functiondef(p.oid) AS definition
 FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner JOIN pg_language l ON l.oid=p.prolang
 WHERE p.oid=to_regprocedure(:signature)
"""
_PRESERVED: Final = ("owner", "kind", "prosecdef", "language", "config", "acl")


def _edited(signature: str, body: str) -> str:
    expected_sha, old, new = _ROUTINES[signature]
    if hashlib.sha256(body.encode()).hexdigest() != expected_sha:
        raise RuntimeError("459 body changed: " + signature)
    if body.count(old) != 1:
        raise RuntimeError("460 edit anchor is not unique: " + signature)
    return body.replace(old, new, 1)


def _catalog(bind: Any, signature: str) -> Any:
    row = bind.execute(text(_CATALOG_SQL), {"signature": signature}).mappings().one_or_none()
    if row is None:
        raise RuntimeError("460 signature not found: " + signature)
    return row


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(text("SELECT set_config('lock_timeout','5000',true)"))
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


def downgrade() -> None:
    raise RuntimeError("forward-only migration")
