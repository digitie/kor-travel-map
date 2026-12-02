"""``kortravelmap.providers.rest_area_state_ids`` — Map 휴게소 상태(Valkey) id.

ADR-114·ADR-136. PG 휴게소 place(``krex``)와 Valkey 휴게소 상태(``kor_travel_transport_state``)가
같은 함수로 상태 id를 얻도록 한 곳에 둔다 — PG place는 이 값을 ``transport_ref.state_feature_id``로
실어 소비자가 지오 검색 없이 상태 상세로 가게 한다. 이 모듈은 Feature를 만들지 않는다(상태 id는 PG
Feature identity가 아니다 — ``tests/lint/test_provider_features_carry_their_natural_key.py`` 면제).
"""

from __future__ import annotations

from typing import Final

from kortravelmap.core.ids import make_feature_id
from kortravelmap.dto import FeatureKind
from kortravelmap.providers.kor_travel_transport import (
    DATASET_KEY_REST_AREAS,
    KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
)

__all__ = ["REST_AREA_CATEGORY", "rest_area_state_feature_id"]

REST_AREA_CATEGORY: Final[str] = "06040101"
"""`PlaceCategoryCode.TRANSPORT_REST_AREA_HIGHWAY_EX` — 고속도로 휴게소."""


def rest_area_state_feature_id(natural_key: str) -> str:
    """Map 휴게소 **상태**(Valkey) id — ``make_feature_id(bjd_code=None, …, natural_key)``.

    PG 휴게소 place의 ``feature_id``(UUID, ADR-068)와 다른 네임스페이스다(ADR-114 D1 — 상태 id는
    행정 블록이 실려도 바뀌지 않게 ``bjd_code=None``).
    """
    return make_feature_id(
        bjd_code=None,
        kind=FeatureKind.PLACE.value,
        category=REST_AREA_CATEGORY,
        source_type=f"{KOR_TRAVEL_TRANSPORT_PROVIDER_NAME}:{DATASET_KEY_REST_AREAS}",
        source_natural_key=natural_key,
    )
