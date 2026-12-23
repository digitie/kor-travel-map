"""``core.route_course`` — 경로 길이와 원천 거리 대조 (두루누비가 쓴다)."""

from __future__ import annotations

import pytest
from shapely import wkt

from kortravelmap.core.route_course import geodesic_length_m, geometry_contradicts_source

pytestmark = pytest.mark.unit


def test_geometry_contradicts_source_thresholds() -> None:
    assert not geometry_contradicts_source(1200.0, None)
    assert not geometry_contradicts_source(250.0, 50.0)  # 5배지만 +500 m 안
    assert geometry_contradicts_source(2000.0, 100.0)
    assert not geometry_contradicts_source(2900.0, 1000.0)


def test_length_is_measured_on_the_ellipsoid() -> None:
    # 위도 37.5에서 경도 0.03도는 약 2.65 km다(도 단위 길이나 평면 거리가 아니다).
    line = wkt.loads("LINESTRING (127.000 37.5, 127.030 37.5)")
    assert 2600 < geodesic_length_m(line) < 2700
