"""두루누비(TourAPI ``Durunubi``) 걷기·자전거 코스 → route ``FeatureBundle`` (ADR-130 결정 13·14).

원천은 한국관광공사 두루누비 정보 서비스(공공데이터포털 15101974)의 ``courseList``(코스 175건,
2026-11-29)와 ``routeList``(길 — 코스가 속한 "남파랑길" 같은 길 이름·소개)다. 코스마다 GPX
파일(``gpxpath``)이 있고 ``python-visitkorea-api``의 ``fetch_durunubi_gpx``가 받아 점 목록으로
준다(fetcher 몫 — 이 모듈은 받은 점으로 선을 만들 뿐이다).

ADR-128 코스 모델을 그대로 쓴다(코스 하나 = 원천이 정한 코스 = route Feature 하나).

- ``route_type`` = ``walking_course``(``brdDiv=DNWW``)·``cycling_course``(``DNBW``).
- ``geom`` = GPX 점을 그 순서대로 이은 선. GPX 점 순서가 코스 진행 방향이다. 세그먼트(``trkseg``)
  가 여럿이면 끝과 다음 처음이 ``_SEGMENT_JOIN_MAX_M`` 안일 때만 한 선으로 잇고, 그보다 떨어지면
  ``MULTILINESTRING``으로 두고 진행 방향을 주장하지 않는다(공개 출발/도착을 내지 않는다).
- ``coord`` = 출발점(GPX 첫 점). 역지오도 출발점으로 하고, 법정동을 못 얻으면 선 중간점으로 다시
  묻는다(해안 코스 들머리 — 산림청 코스와 같은 규칙).
- 거리 = 선의 WGS84 측지 길이. 원천 ``crsDstnc``(km)는 ``payload.source_distance_m``(검증값)이다.
  선 길이가 원천 거리와 모순되면(ADR-128 결정 6 기준) 그 코스는 싣지 않는다.
- 소요시간 = ``crsTotlRqrmHour``(분, ``duration_basis='source'``). 없으면 비워 둔다 — 걷기 기준
  추정치(18분/km)는 자전거 코스에 맞지 않는다. 거리 대비 분/km가 구분별 타당 범위
  (:data:`_MINUTES_PER_KM_RANGE` — 걷기 5~60, 자전거 1~20) 밖이면 단위 오류로 보고 싣지 않는다
  (``payload.source_duration_rejected``에 원값을 남긴다).
- 난이도 = ``crsLevel`` 1/2/3 → ``easy``/``moderate``/``hard``(매뉴얼이 1:하/2:중/3:상으로
  정의한다). 모양 = ``crsCycle`` 순환형 → ``loop``, 비순환형 → ``path``(원천 값이 없으면 선의
  시종점 거리로 판정하고 ``shape_basis='geometry'``).
- 원문: SourceRecord ``raw_data``에 ``courseList`` 행·``routeList`` 행 원문과 GPX 요약(점 수·
  세그먼트 수·bbox·좌표 sha256)을 남긴다. GPX 본문은 남기지 않는다(코스 175개 × 100 KB 안팎) —
  좌표 hash가 선이 바뀌면 원본 hash를 바꿔 다시 쓰게 한다. 코스 소개·관광 포인트·여행자정보는
  ``raw_data``에만 있다(route ``payload``는 공개 표면에서 벗겨진다 — T-VN-05).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal

from shapely.geometry import LineString, MultiLineString

from kortravelmap.category import PlaceCategoryCode
from kortravelmap.core.ids import make_feature_id, make_payload_hash, make_source_record_key
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.core.route_course import geodesic_length_m, geometry_contradicts_source
from kortravelmap.dto import (
    Address,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    RouteDetail,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.dto.route import (
    COURSE_DIRECTION_SOURCE_GPX,
    ROUTE_TYPE_CYCLING_COURSE,
    ROUTE_TYPE_WALKING_COURSE,
)
from kortravelmap.geocoding import ReverseGeocoder

__all__ = [
    "DATASET_KEY_TOURAPI_DURUNUBI_COURSES",
    "DURUNUBI_COURSE_DIRECTION",
    "DURUNUBI_COURSE_ENTITY_TYPE",
    "DURUNUBI_GEOMETRY_SOURCE",
    "DurunubiCourseRecord",
    "durunubi_courses_to_bundles",
]

DATASET_KEY_TOURAPI_DURUNUBI_COURSES: Final[str] = "tourapi_durunubi_courses"
"""두루누비 코스 dataset(provider ``python-visitkorea-api``)."""

DURUNUBI_COURSE_ENTITY_TYPE: Final[str] = "durunubi_course"
DURUNUBI_GEOMETRY_SOURCE: Final[str] = "tourapi_durunubi_gpx"
_PROVIDER: Final[str] = "python-visitkorea-api"

DURUNUBI_COURSE_DIRECTION: Final[str] = COURSE_DIRECTION_SOURCE_GPX
"""``payload.course_direction`` — 공개 route 요약은 이 표시가 있는 route에만 출발/도착을 낸다."""

_WALKING: Final[str] = "DNWW"
_CYCLING: Final[str] = "DNBW"
_ROUTE_TYPE_BY_DIVISION: Final[dict[str, str]] = {
    _WALKING: ROUTE_TYPE_WALKING_COURSE,
    _CYCLING: ROUTE_TYPE_CYCLING_COURSE,
}
_CATEGORY_BY_DIVISION: Final[dict[str, str]] = {
    _WALKING: PlaceCategoryCode.TOURISM_ACTIVITY_TREKKING.value,
    _CYCLING: PlaceCategoryCode.TOURISM_ACTIVITY.value,
}
_MARKER_ICON_BY_DIVISION: Final[dict[str, str]] = {_WALKING: "park", _CYCLING: "bicycle"}
_MARKER_COLOR: Final[str] = "P-06"
"""산림청 숲길 route와 같은 색(걷기·자전거 길)."""

_DIFFICULTY: Final[dict[str, str]] = {"1": "easy", "2": "moderate", "3": "hard"}
_SHAPE: Final[dict[str, Literal["loop", "path"]]] = {"순환형": "loop", "비순환형": "path"}

#: 소요시간 타당 범위(분/km) — 걷기 3~4 km/h(15~20분/km)·자전거 10~25 km/h(2.4~6분/km)를
#: 넉넉히 감싼다. 밖이면 시간·분 단위 혼동이나 입력 오류다(2026-11-30 리뷰).
_MINUTES_PER_KM_RANGE: Final[dict[str, tuple[float, float]]] = {
    _WALKING: (5.0, 60.0),
    _CYCLING: (1.0, 20.0),
}

_SEGMENT_JOIN_MAX_M: Final[float] = 50.0
"""GPX 세그먼트 사이 틈이 이보다 작으면 한 선으로 잇는다(기록기 끊김)."""
_LOOP_CLOSE_MAX_M: Final[float] = 100.0
"""원천 순환 여부가 없을 때 시종점이 이 안이면 ``loop``로 본다."""

Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class DurunubiCourseRecord:
    """fetcher가 모은 코스 1건 — 목록 원문 행 + 길 원문 행 + GPX 점(``(lon, lat)``).

    ``gpx_failed``면 GPX를 이번에 못 받은 코스다(선이 비어 있다) — 변환은 bundle을 만들지 않고,
    asset은 원천 목록에 있었으므로 부재 은퇴에서 뺀다(기존 코스 유지).
    """

    course: Mapping[str, Any]
    route: Mapping[str, Any] | None
    gpx_segments: tuple[tuple[Point, ...], ...]
    gpx_name: str | None = None
    gpx_failed: bool = False

    @property
    def course_id(self) -> str:
        return _text(self.course.get("crsIdx")) or ""


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _number(value: object) -> float | None:
    text = _text(value)
    if text is None:
        return None
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _distance_m(a: Point, b: Point) -> float:
    return geodesic_length_m(LineString([a, b]))


def _clean_segment(points: Sequence[Point]) -> list[Point]:
    """연속 중복 점을 걷는다."""
    cleaned: list[Point] = []
    for point in points:
        if not cleaned or cleaned[-1] != point:
            cleaned.append(point)
    return cleaned


def _lines(segments: Sequence[Sequence[Point]]) -> list[list[Point]]:
    """세그먼트 → 선 목록. 틈이 작은 이웃 세그먼트는 하나로 잇는다(순서 보존)."""
    lines: list[list[Point]] = []
    for segment in segments:
        points = _clean_segment(segment)
        if not points:
            continue
        if lines and _distance_m(lines[-1][-1], points[0]) <= _SEGMENT_JOIN_MAX_M:
            lines[-1].extend(points[1:] if lines[-1][-1] == points[0] else points)
            continue
        lines.append(points)
    return [line for line in lines if len(line) >= 2]


def _gpx_digest(segments: Sequence[Sequence[Point]]) -> dict[str, Any]:
    points = [point for segment in segments for point in segment]
    rounded = [[round(lon, 7), round(lat, 7)] for lon, lat in points]
    lons = [lon for lon, _ in points]
    lats = [lat for _, lat in points]
    return {
        "point_count": len(points),
        "segment_count": len(segments),
        "bbox": (
            [round(min(lons), 7), round(min(lats), 7), round(max(lons), 7), round(max(lats), 7)]
            if points
            else None
        ),
        "sha256": hashlib.sha256(
            json.dumps(rounded, separators=(",", ":")).encode()
        ).hexdigest(),
    }


def _plausible_duration(minutes: int, *, division: str, distance_m: float) -> bool:
    """원천 소요시간(분)이 거리 대비 구분별 분/km 범위 안인가(거리 0이면 판정하지 않는다)."""
    if distance_m <= 0:
        return True
    low, high = _MINUTES_PER_KM_RANGE[division]
    per_km = minutes / (distance_m / 1000.0)
    return low <= per_km <= high


async def _address(
    start: Point, geometry: LineString | MultiLineString, reverse_geocoder: ReverseGeocoder | None
) -> Address | None:
    if reverse_geocoder is None:
        return None
    address = await reverse_geocoder(
        Coordinate(lon=Decimal(str(start[0])), lat=Decimal(str(start[1])))
    )
    if address is not None and address.bjd_code is not None:
        return address
    main = geometry.geoms[0] if isinstance(geometry, MultiLineString) else geometry
    middle = main.interpolate(0.5, normalized=True)
    fallback = await reverse_geocoder(
        Coordinate(lon=Decimal(str(middle.x)), lat=Decimal(str(middle.y)))
    )
    return fallback if fallback is not None and fallback.bjd_code is not None else address


async def _course_bundle(
    record: DurunubiCourseRecord,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
) -> FeatureBundle | None:
    course_id = record.course_id
    name = _text(record.course.get("crsKorNm"))
    division = _text(record.course.get("brdDiv"))
    if not course_id or not name or division not in _ROUTE_TYPE_BY_DIVISION:
        return None
    lines = _lines(record.gpx_segments)
    if not lines:
        return None
    geometry: LineString | MultiLineString = (
        LineString(lines[0]) if len(lines) == 1 else MultiLineString(lines)
    )
    length_m = geodesic_length_m(geometry)
    source_km = _number(record.course.get("crsDstnc"))
    source_distance_m = source_km * 1000.0 if source_km is not None else None
    if source_distance_m is not None and geometry_contradicts_source(length_m, source_distance_m):
        return None
    start = lines[0][0]
    directed = len(lines) == 1
    source_shape = _SHAPE.get(_text(record.course.get("crsCycle")) or "")
    if source_shape is not None:
        shape: Literal["loop", "path"] = source_shape
        shape_basis = "source"
    else:
        closed = directed and _distance_m(lines[0][0], lines[0][-1]) <= _LOOP_CLOSE_MAX_M
        shape = "loop" if closed else "path"
        shape_basis = "geometry"
    minutes = _number(record.course.get("crsTotlRqrmHour"))
    duration = max(1, round(minutes)) if minutes else None
    duration_rejected = None
    if duration is not None and not _plausible_duration(
        duration, division=division, distance_m=source_distance_m or length_m
    ):
        duration_rejected, duration = duration, None
    level = _text(record.course.get("crsLevel"))
    route_name = _text((record.route or {}).get("themeNm"))
    raw_data: dict[str, Any] = {
        "course": dict(record.course),
        "route": dict(record.route) if record.route is not None else None,
        "gpx": {**_gpx_digest(record.gpx_segments), "name": record.gpx_name},
    }
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=_PROVIDER,
        dataset_key=DATASET_KEY_TOURAPI_DURUNUBI_COURSES,
        source_entity_type=DURUNUBI_COURSE_ENTITY_TYPE,
        source_entity_id=course_id,
        raw_payload_hash=payload_hash,
    )
    category = _CATEGORY_BY_DIVISION[division]
    # route identity는 원천-native다(bjd_code=None) — 역지오 결과와 무관하게 같은 코스는 같은 id.
    feature_id = make_feature_id(
        bjd_code=None,
        kind=FeatureKind.ROUTE.value,
        category=category,
        source_type=f"{_PROVIDER}:{DATASET_KEY_TOURAPI_DURUNUBI_COURSES}",
        source_natural_key=course_id,
    )
    payload: dict[str, Any] = {
        "dataset_key": DATASET_KEY_TOURAPI_DURUNUBI_COURSES,
        "course_key": course_id,
        "course_shape": shape,
        "shape_basis": shape_basis,
        "part_count": len(lines),
        "main_length_m": round(geodesic_length_m(LineString(lines[0])), 1),
        "source_distance_m": (
            round(source_distance_m, 1) if source_distance_m is not None else None
        ),
        "source_level": level,
        "dataset_id": "15101974",
        "route_idx": _text(record.course.get("routeIdx")),
        "route_name": route_name,
        "sigun": _text(record.course.get("sigun")),
        "gpx_point_count": sum(len(line) for line in lines),
        "availability_status_source": "not_available",
    }
    if duration is not None:
        payload["duration_basis"] = "source"
    if duration_rejected is not None:
        payload["source_duration_rejected"] = duration_rejected
    if directed:
        payload["course_direction"] = DURUNUBI_COURSE_DIRECTION
    address = await _address(start, geometry, reverse_geocoder)
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=course_id,
        kind=FeatureKind.ROUTE,
        name=name,
        coord=Coordinate(lon=Decimal(str(start[0])), lat=Decimal(str(start[1]))),
        address=address or Address(),
        geom=geometry.wkt,
        category=category,
        marker_icon=_MARKER_ICON_BY_DIVISION[division],
        marker_color=_MARKER_COLOR,
        detail=RouteDetail(
            feature_id=feature_id,
            route_type=_ROUTE_TYPE_BY_DIVISION[division],
            geometry_source=DURUNUBI_GEOMETRY_SOURCE,
            geometry_status="provided",
            total_distance_meters=Decimal(str(round(length_m, 1))),
            expected_duration_minutes=duration,
            difficulty=_DIFFICULTY.get(level or ""),
            payload=payload,
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(_PROVIDER),
        dataset_key=DATASET_KEY_TOURAPI_DURUNUBI_COURSES,
        source_entity_type=DURUNUBI_COURSE_ENTITY_TYPE,
        source_entity_id=course_id,
        raw_payload_hash=payload_hash,
        raw_data=raw_data,
        fetched_at=fetched_at,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,
        match_method="natural_key",
        confidence=100,
    )
    return FeatureBundle(feature=feature, source_record=source_record, source_link=source_link)


async def durunubi_courses_to_bundles(
    records: Sequence[DurunubiCourseRecord],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """코스 record → route bundle. 이름·구분·선이 없거나 선이 원천 거리와 모순되면 뺀다.

    같은 ``crsIdx``가 두 번 오면 첫 행만 쓴다(fetcher가 이미 고유성을 검사한다). 입력 순서와
    무관하게 ``crsIdx`` 순으로 낸다.
    """
    seen: set[str] = set()
    bundles: list[FeatureBundle] = []
    for record in sorted(records, key=lambda item: item.course_id):
        if record.course_id in seen:
            continue
        seen.add(record.course_id)
        bundle = await _course_bundle(
            record, fetched_at=fetched_at, reverse_geocoder=reverse_geocoder
        )
        if bundle is not None:
            bundles.append(bundle)
    return bundles
