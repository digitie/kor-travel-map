"""장소 속성 필터의 종전 SQL(``IN (하위 조회)``) — 결과·계획 비교 시험의 기준."""

from __future__ import annotations

import re

_CURRENT = re.compile(
    # 속성 장소에서 출발하는 문장(``attribute_driven_sql``)의 술어
    r"(?P<driven>\w+\.feature_id)"
    r" = ANY \(CAST\(\(SELECT ids FROM attribute_features\) AS uuid\[\]\)\)"
    # 후보를 훑으며 거르는 술어
    r"|COALESCE\(\(\(SELECT ids FROM attribute_features\)\)\["
    r"width_bucket\((?P<id>\w+\.feature_id), \(SELECT ids FROM attribute_features\)\)\]"
    r" = (?P=id), FALSE\)"
)


def attribute_filter_before(sql: str) -> str:
    """현재 조회의 속성 술어를 종전 술어로 바꾼다. 술어가 없으면 실패한다."""
    before, count = _CURRENT.subn(
        lambda match: f"""{match["driven"] or match["id"]} IN (
      SELECT attr_link.feature_id
      FROM feature.dataset_place_attributes AS attr_map
      JOIN provider_sync.source_entities AS attr_entity
        ON attr_entity.provider_dataset_id = attr_map.provider_dataset_id
       AND attr_entity.source_entity_type = attr_map.source_entity_type
      JOIN provider_sync.source_links AS attr_link
        ON attr_link.source_entity_key = attr_entity.source_entity_key
      WHERE attr_map.attribute_code = ANY(CAST(:attributes AS text[]))
        AND attr_link.source_role IN ('primary', 'enrichment')
      GROUP BY attr_link.feature_id
      HAVING count(DISTINCT attr_map.attribute_code) = (
        SELECT count(DISTINCT wanted_attribute.code)
        FROM unnest(CAST(:attributes AS text[])) AS wanted_attribute(code)
      )
    )""",
        sql,
    )
    if not count:
        raise AssertionError("속성 술어를 찾지 못했다")
    return before
