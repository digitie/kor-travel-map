"""관리자가 넣은 좌표와 법정동코드가 어긋난 Feature를 점검 목록에 올린다.

경계 부근이거나 geo가 늦을 수 있어 저장할 때는 거절하지 않는다. 매일 정비 작업이 최근에 고친
Feature와 이미 목록에 오른 Feature만 geo에 다시 묻고, 맞으면 목록에서 닫는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sqlalchemy import text

from kortravelmap.infra.integrity_violation_repo import (
    create_data_integrity_violation,
    resolve_open_findings_by_key,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "ADMIN_FEATURE_CODE_MISMATCH",
    "AdminFeatureCodeCheck",
    "list_admin_feature_code_checks",
    "record_admin_feature_code_check",
]

ADMIN_FEATURE_CODE_MISMATCH: Final[str] = "admin_feature_code_mismatch"

#: 읍·면·동까지의 자릿수. 리 단위는 관리자가 비워 두는 일이 흔해 견주지 않는다.
_TOWN_DIGITS: Final[int] = 8


@dataclass(frozen=True, slots=True)
class AdminFeatureCodeCheck:
    feature_id: str
    lon: float
    lat: float
    legal_dong_code: str


_LIST_SQL: Final = text(
    """
SELECT feature.feature_id::text AS feature_id,
       x_extension.ST_X(feature.coord) AS lon,
       x_extension.ST_Y(feature.coord) AS lat,
       feature.legal_dong_code
  FROM feature.features AS feature
 WHERE feature.lifecycle_state = 'active'
   AND feature.coord IS NOT NULL
   AND feature.legal_dong_code IS NOT NULL
   AND feature.feature_id IN (
       SELECT override.feature_id
         FROM ops.feature_overrides AS override
        WHERE override.status = 'active'
          AND override.field_path IN ('core.coord', 'core.legal_dong_code')
          AND override.created_at >= now() - make_interval(days => :days)
       UNION
       SELECT finding.feature_id
         FROM ops.data_integrity_violations AS finding
        WHERE finding.violation_type = :violation_type
          AND finding.status = 'open'
   )
 ORDER BY md5(feature.feature_id::text || current_date::text)
 LIMIT :limit
"""
)

_KNOWN_SQL: Final = text(
    """
SELECT 1
  FROM ops.data_integrity_violations AS finding
 WHERE finding.violation_type = :violation_type
   AND finding.feature_id = CAST(:feature_id AS uuid)
   AND finding.status <> 'resolved'
 LIMIT 1
"""
)


async def list_admin_feature_code_checks(
    session: AsyncSession, *, days: int, limit: int
) -> list[AdminFeatureCodeCheck]:
    """최근 ``days``일 안에 좌표나 법정동코드를 고친 Feature와 이미 목록에 오른 Feature.

    ``limit``을 넘으면 날마다 다른 순서로 잘라, 며칠에 걸쳐 모두 본다.
    """
    rows = await session.execute(
        _LIST_SQL,
        {"days": days, "limit": limit, "violation_type": ADMIN_FEATURE_CODE_MISMATCH},
    )
    return [AdminFeatureCodeCheck(**row) for row in rows.mappings()]


async def record_admin_feature_code_check(
    session: AsyncSession, check: AdminFeatureCodeCheck, *, geo_legal_dong_code: str
) -> bool:
    """geo가 준 코드와 견줘 목록에 올리거나 닫는다. 새로 올렸으면 True."""
    matches = check.legal_dong_code[:_TOWN_DIGITS] == geo_legal_dong_code[:_TOWN_DIGITS]
    dedupe_key = f"{ADMIN_FEATURE_CODE_MISMATCH}:{check.feature_id}"
    if matches:
        await resolve_open_findings_by_key(
            session,
            violation_type=ADMIN_FEATURE_CODE_MISMATCH,
            dedupe_keys=[dedupe_key],
            reason="좌표와 법정동코드가 다시 맞는다",
        )
        return False
    known = await session.scalar(
        _KNOWN_SQL,
        {"violation_type": ADMIN_FEATURE_CODE_MISMATCH, "feature_id": check.feature_id},
    )
    if known is not None:
        return False
    await create_data_integrity_violation(
        session,
        violation_type=ADMIN_FEATURE_CODE_MISMATCH,
        severity="warning",
        message="관리자가 넣은 좌표와 법정동코드가 서로 다른 읍·면·동을 가리킵니다.",
        feature_id=check.feature_id,
        payload={
            "dedupe_key": dedupe_key,
            "legal_dong_code": check.legal_dong_code,
            "geo_legal_dong_code": geo_legal_dong_code,
        },
    )
    return True
