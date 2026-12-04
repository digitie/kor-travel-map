"""보조 원천 방문 안내 읽기 — 공개 ``visitor_info_supplements``의 provider 항목(ADR-133 결정 3).

한 place에 primary 원천이 둘 이상이면 base(``visitor_info`` 포함)는 대표 원천만 쓰고, 다른
원천의 관측은 ``feature.feature_secondary_source_fields``에 원천별로 남는다(alembic 462).
여기서는 그 관측의 ``field_values -> 'place.facility_info' -> 'visitor_info'``를 공개 상세가
별도 항목으로 내도록 읽는다(``T-SECONDARY-VISITOR-INFO``). 원천마다 기관·출처·라이선스가
달라 대표 안내와 한 문서로 합치지 않는다.

싣는 조건(SQL 하나):

- 그 원천이 **지금도** 이 Feature에 primary로 붙어 있다(보조 관측 표의 FK는 연결을 요구하지만
  역할까지 보지는 않는다).
- 원천 entity가 철회되지 않았고(``withdrawn_at IS NULL``) dataset이 활성이다.
- 대표 원천(``feature.feature_primary_sources``)이 아니고 대표와 같은 dataset도 아니다 — 대표의
  안내는 이미 ``visitor_info``이고, 같은 dataset의 다른 행(같은 장소를 두 번 실은 행)은 거의 같은
  소개라 겹친다.
- 그 관측에 방문 안내 객체가 있다.

순서는 ``(dataset_key, source_entity_key)``(결정적). 모델에 맞지 않는 저장값은 그 항목만
빼고 경고한다 — 공개 응답을 500으로 깨지 않는다(쓰기 경로가 정본이다).
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from pydantic import ValidationError
from sqlalchemy import text

from kortravelmap.dto.visitor_info import PlaceVisitorInfo

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "SECONDARY_VISITOR_INFO_LIMIT",
    "SecondaryVisitorInfo",
    "SecondaryVisitorInfoRead",
    "read_secondary_visitor_info",
]

_LOGGER = logging.getLogger(__name__)

#: 공개 ``visitor_info_supplements``의 상한(10)과 같다 — 위키백과 항목과 합쳐 자르는 것은 호출자다.
SECONDARY_VISITOR_INFO_LIMIT: Final[int] = 10

_READ_SQL: Final[str] = """
SELECT secondary.source_entity_key,
       dataset.dataset_key,
       secondary.updated_at,
       secondary.field_values -> 'place.facility_info' -> 'visitor_info' AS visitor_info
FROM feature.feature_secondary_source_fields AS secondary
JOIN provider_sync.source_links AS link
  ON link.feature_id = secondary.feature_id
 AND link.source_entity_key = secondary.source_entity_key
 AND link.source_role = 'primary'
JOIN provider_sync.source_entities AS entity
  ON entity.source_entity_key = secondary.source_entity_key
JOIN provider_sync.provider_datasets AS dataset
  ON dataset.provider_dataset_id = entity.provider_dataset_id
LEFT JOIN feature.feature_primary_sources AS representative
  ON representative.feature_id = secondary.feature_id
WHERE secondary.feature_id = CAST(:feature_id AS uuid)
  AND entity.withdrawn_at IS NULL
  AND dataset.is_active
  AND secondary.source_entity_key IS DISTINCT FROM representative.source_entity_key
  AND entity.provider_dataset_id IS DISTINCT FROM representative.provider_dataset_id
  AND jsonb_typeof(secondary.field_values -> 'place.facility_info' -> 'visitor_info') = 'object'
ORDER BY dataset.dataset_key, secondary.source_entity_key COLLATE "C"
LIMIT :limit
"""


@dataclass(frozen=True, slots=True)
class SecondaryVisitorInfo:
    """보조 원천 방문 안내 1건(검증된 모델)."""

    source_entity_key: str
    dataset_key: str
    visitor_info: PlaceVisitorInfo


@dataclass(frozen=True, slots=True)
class SecondaryVisitorInfoRead:
    """공개 상세가 읽는 보조 안내 목록과 ETag용 digest(목록이 비면 ``None``)."""

    items: tuple[SecondaryVisitorInfo, ...]
    digest: str | None


def _digest(rows: list[tuple[str, datetime]]) -> str | None:
    """읽은 행의 (원천 키, 갱신 시각) digest — 행이 없으면 ``None``(ETag 종전 그대로)."""
    if not rows:
        return None
    marker = "|".join(f"{key}@{updated_at.isoformat()}" for key, updated_at in rows)
    return hashlib.sha256(f"secondary-visitor|{marker}".encode()).hexdigest()[:16]


async def read_secondary_visitor_info(
    session: AsyncSession, feature_id: str
) -> SecondaryVisitorInfoRead:
    """place 1곳의 보조 원천 방문 안내(공개 투영 전 — 유형 미확인 이미지 감춤은 호출자)."""
    rows = (
        await session.execute(
            text(_READ_SQL),
            {"feature_id": feature_id, "limit": SECONDARY_VISITOR_INFO_LIMIT},
        )
    ).mappings().all()
    items: list[SecondaryVisitorInfo] = []
    for row in rows:
        try:
            info = PlaceVisitorInfo.model_validate(row["visitor_info"])
        except ValidationError as exc:
            _LOGGER.warning(
                "보조 원천 visitor_info가 모델에 맞지 않아 뺀다: feature_id=%s source=%s errors=%d",
                feature_id,
                row["dataset_key"],
                exc.error_count(),
            )
            continue
        items.append(
            SecondaryVisitorInfo(
                source_entity_key=str(row["source_entity_key"]),
                dataset_key=str(row["dataset_key"]),
                visitor_info=info,
            )
        )
    digest = _digest([(str(row["source_entity_key"]), row["updated_at"]) for row in rows])
    return SecondaryVisitorInfoRead(items=tuple(items), digest=digest)
