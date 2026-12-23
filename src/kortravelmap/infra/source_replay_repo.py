"""``source_replay_repo`` — 저장된 원본(raw)을 다시 읽는 replay 읽기 (ADR-109 결정 7, T-GR-08).

geo만 바뀐 릴리스에서 쿼터 민감 dataset을 provider HTTP로 다시 받지 않고, entity head의 current
``source_records.raw_data``를 읽어 같은 record 모델·같은 변환기로 다시 적재한다. 이 모듈은 그
읽기만 갖는다 — record 모델 복원과 적재는 호출자(Dagster records resource·asset)다.

replay가 읽는 집합은 **primary link의 Feature가 ``active``인 entity**뿐이다. ``feature_repo``의
unchanged CTE(``_UNCHANGED_ACTIVE_ENTITIES_CTE``)와 같은 술어다. provider에서 사라져 retired된
entity를 읽으면 적재가 그 Feature를 되살린다 — 그래서 읽지 않는다.

keyset은 ``source_entity_key`` 오름차순이다(``provider_dataset_id`` 안). raw SQL은 이 모듈의
상수다(ADR-004). 읽기 전용이다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "CurrentSourceRecord",
    "count_active_source_entities",
    "DETAIL_PRIORITY_CURATED_BONUS",
    "read_detail_priority_scores",
    "read_current_source_records",
]


@dataclass(frozen=True, slots=True)
class CurrentSourceRecord:
    """entity head가 가리키는 current 원본 한 건.

    ``fetched_at``은 그 payload를 처음 받은 시각(``source_records``, 불변)이고 ``observed_at``은
    head의 마지막 관측 시각이다. replay 적재는 둘을 그대로 되돌려 써서 head를 전진시키지 않는다
    — replay는 provider를 관측하지 않았다.
    """

    source_entity_key: str
    source_entity_type: str
    source_entity_id: str
    raw_data: dict[str, Any]
    raw_payload_hash: str
    fetched_at: datetime
    observed_at: datetime
    withdrawn_at: datetime | None = None
    """원천 철회 시각(461, ADR-133). 철회된 entity가 다른 살아 있는 primary 덕에 남은 병합
    Feature에 붙어 있으면 여기 값이 있다 — 은퇴 가드는 이미 원천에서 빠진 것으로 보고 직전
    활성에 세지 않는다."""


#: primary Feature가 ``active``인 entity — 읽기 SQL과 같은 술어(head 조인만 뺐다).
_ACTIVE_PRIMARY_EXISTS: Final = """
      EXISTS (
          SELECT 1
          FROM provider_sync.source_links AS link
          JOIN feature.features AS feature
            ON feature.feature_id = link.feature_id
          WHERE link.source_entity_key = entity.source_entity_key
            AND link.source_role = 'primary'
            AND feature.lifecycle_state = 'active'
      )
"""

_COUNT_ACTIVE_SOURCE_ENTITIES_SQL: Final = text(
    """
    SELECT count(*)
    FROM provider_sync.source_entities AS entity
    WHERE entity.provider_dataset_id = :provider_dataset_id
      AND"""
    + _ACTIVE_PRIMARY_EXISTS
)

_CURRENT_SOURCE_RECORDS_SQL: Final = """
    SELECT
        entity.source_entity_key,
        entity.source_entity_type,
        entity.source_entity_id,
        record.raw_data,
        record.raw_payload_hash,
        record.fetched_at,
        head.observed_at,
        entity.withdrawn_at
    FROM provider_sync.source_entities AS entity
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = entity.source_entity_key
    JOIN provider_sync.source_records AS record
      ON record.source_record_key = head.current_source_record_key
    WHERE entity.provider_dataset_id = :provider_dataset_id
      AND entity.source_entity_key > :after_source_entity_key
      {active}
    ORDER BY entity.source_entity_key
    LIMIT :limit
"""

_CURRENT_ACTIVE_RECORDS_SQL: Final = text(
    _CURRENT_SOURCE_RECORDS_SQL.format(active="AND" + _ACTIVE_PRIMARY_EXISTS)
)
_CURRENT_ALL_RECORDS_SQL: Final = text(_CURRENT_SOURCE_RECORDS_SQL.format(active=""))


def _raw_mapping(value: object) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise TypeError(f"source_records.raw_data가 object가 아니다: {type(value).__name__}")
    return value


async def read_current_source_records(
    session: AsyncSession,
    *,
    provider_dataset_id: int,
    after_source_entity_key: str = "",
    limit: int = 1000,
    active_only: bool = True,
) -> list[CurrentSourceRecord]:
    """``provider_dataset_id``의 current 원본을 ``source_entity_key`` 다음부터 ``limit``건 읽는다.

    빈 목록이면 끝이다. 다음 페이지는 마지막 행의 ``source_entity_key``를
    ``after_source_entity_key``로 넘긴다. ``active_only=False``는 내려간 장소의 원본도 읽는다 — 파일의
    행이 이미 있는 장소인지 가릴 때만 쓴다. 빼고 견주면 숨긴 장소가 새 장소로 다시 생긴다.
    """
    if limit <= 0:
        raise ValueError("limit must be positive")
    rows = (
        await session.execute(
            _CURRENT_ACTIVE_RECORDS_SQL if active_only else _CURRENT_ALL_RECORDS_SQL,
            {
                "provider_dataset_id": provider_dataset_id,
                "after_source_entity_key": after_source_entity_key,
                "limit": limit,
            },
        )
    ).mappings().all()
    return [
        CurrentSourceRecord(
            source_entity_key=str(row["source_entity_key"]),
            source_entity_type=str(row["source_entity_type"]),
            source_entity_id=str(row["source_entity_id"]),
            raw_data=_raw_mapping(row["raw_data"]),
            raw_payload_hash=str(row["raw_payload_hash"]),
            fetched_at=row["fetched_at"],
            observed_at=row["observed_at"],
            withdrawn_at=row["withdrawn_at"],
        )
        for row in rows
    ]


async def count_active_source_entities(
    session: AsyncSession, *, provider_dataset_id: int
) -> int:
    """primary Feature가 ``active``인 entity 수 — replay가 읽어야 할 건수(head 유무와 무관).

    replay 읽기가 이보다 적으면(head·record 누락, 읽기 도중 변경) 부분 replay다 — 호출자가
    실패시킨다.
    """
    return int(
        (
            await session.execute(
                _COUNT_ACTIVE_SOURCE_ENTITIES_SQL, {"provider_dataset_id": provider_dataset_id}
            )
        ).scalar_one()
    )


#: 큐레이션 포함은 검색 인지도(0~9)보다 언제나 앞선다.
DETAIL_PRIORITY_CURATED_BONUS: Final = 10

_DETAIL_PRIORITY_SQL: Final = text(
    """
    SELECT
        entity.source_entity_id,
        COALESCE(max(prominence.prominence), 0)
        + CASE WHEN bool_or(item.curation_item_id IS NOT NULL) THEN :curated_bonus ELSE 0 END
            AS score
    FROM provider_sync.source_entities AS entity
    JOIN provider_sync.source_links AS link
      ON link.source_entity_key = entity.source_entity_key
     AND link.source_role = 'primary'
    LEFT JOIN feature.feature_search_prominence AS prominence
      ON prominence.feature_id = link.feature_id
    LEFT JOIN feature.curation_items AS item
      ON item.feature_id = link.feature_id
     AND item.status = 'included'
     AND item.source_present
     AND item.archived_at IS NULL
    WHERE entity.provider_dataset_id = :provider_dataset_id
    GROUP BY entity.source_entity_id
    HAVING COALESCE(max(prominence.prominence), 0) > 0
        OR bool_or(item.curation_item_id IS NOT NULL)
    """
)


async def read_detail_priority_scores(
    session: AsyncSession, *, provider_dataset_id: int
) -> dict[str, int]:
    """dataset entity별 상세 백필 우선 점수(``source_entity_id`` → 점수, 0점은 생략).

    점수 = 검색 인지도(``feature_search_prominence``, 0~9) + 큐레이션 포함 보너스
    (:data:`DETAIL_PRIORITY_CURATED_BONUS`). 큐레이션에 든 장소는 여행 화면에 실제로 오르고,
    인지도는 여러 원천이 따로 싣는 "알려진 곳" 신호다(ADR-126). 읽기 전용이다.
    """
    rows = await session.execute(
        _DETAIL_PRIORITY_SQL,
        {
            "provider_dataset_id": provider_dataset_id,
            "curated_bonus": DETAIL_PRIORITY_CURATED_BONUS,
        },
    )
    return {str(row[0]): int(row[1]) for row in rows}
