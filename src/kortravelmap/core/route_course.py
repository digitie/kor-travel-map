"""``kortravelmap.core.route_course`` — 경로 길이 계산과 원천 거리 대조 (순수 함수).

두루누비 코스(ADR-130)가 쓴다. 원천 구간을 등산 코스로 잇는 계산(ADR-128)은 숲·산 자료와 함께
kor-travel-forest로 옮겼다.
"""

from __future__ import annotations

from typing import Final

from pyproj import Geod
from shapely.geometry.base import BaseGeometry

__all__ = [
    "geodesic_length_m",
    "geometry_contradicts_source",
]

_GEOD: Final[Geod] = Geod(ellps="WGS84")

GEOMETRY_SOURCE_LENGTH_RATIO_MAX: Final[float] = 3.0
GEOMETRY_SOURCE_LENGTH_SLACK_M: Final[float] = 500.0


def geometry_contradicts_source(geometry_length_m: float, source_length_m: float | None) -> bool:
    """경로 geometry 길이가 원천 거리와 모순되는가.

    여러 경로의 점이 한 선으로 이어진 원천 결함을 걸러 낸다. 원천 거리의 3배와 +500 m를 **모두**
    넘을 때만 모순으로 본다 — 짧은 경로의 반올림·디지타이징 오차는 통과한다.
    """
    if source_length_m is None or source_length_m <= 0:
        return False
    return geometry_length_m > max(
        GEOMETRY_SOURCE_LENGTH_RATIO_MAX * source_length_m,
        source_length_m + GEOMETRY_SOURCE_LENGTH_SLACK_M,
    )


def geodesic_length_m(geom: BaseGeometry) -> float:
    """선 geometry의 WGS84 측지 길이(m)."""
    return float(_GEOD.geometry_length(geom))
