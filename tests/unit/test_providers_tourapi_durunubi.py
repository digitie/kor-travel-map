"""두루누비 코스 → route bundle 변환 (ADR-130 결정 13). 값은 매뉴얼 필드 이름·문자열 값."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from shapely import wkt as shapely_wkt

from kortravelmap.dto import Address, Coordinate
from kortravelmap.dto.route import COURSE_DIRECTION_SOURCE_GPX
from kortravelmap.providers.tourapi_durunubi import (
    DATASET_KEY_TOURAPI_DURUNUBI_COURSES,
    DURUNUBI_COURSE_ENTITY_TYPE,
    DurunubiCourseRecord,
    durunubi_courses_to_bundles,
)

pytestmark = pytest.mark.unit

_AT = datetime(2026, 11, 29, 12, 0, tzinfo=timezone(timedelta(hours=9)))

_LINE = ((129.1240, 35.1009), (129.1300, 35.1050), (129.1400, 35.1100))


def _course(**overrides: Any) -> dict[str, Any]:
    row = {
        "routeIdx": "T_ROUTE_MNG0000000001",
        "crsIdx": "T_CRS_MNG0000005116",
        "crsKorNm": "남파랑길 1코스",
        "crsDstnc": "2",
        "crsTotlRqrmHour": "40",
        "crsLevel": "2",
        "crsCycle": "비순환형",
        "crsContents": "코스 설명",
        "crsSummary": "코스 개요",
        "crsTourInfo": "관광 포인트",
        "travelerinfo": "여행자정보",
        "sigun": "부산 남구",
        "brdDiv": "DNWW",
        "gpxpath": "https://www.durunubi.kr/x.gpx",
        "createdtime": "20210409043400",
        "modifiedtime": "20210409043525",
    }
    row.update(overrides)
    return row


def _record(
    segments: tuple[tuple[tuple[float, float], ...], ...] = (_LINE,), **overrides: Any
) -> DurunubiCourseRecord:
    return DurunubiCourseRecord(
        course=_course(**overrides),
        route={"routeIdx": "T_ROUTE_MNG0000000001", "themeNm": "남파랑길", "linemsg": "한 줄"},
        gpx_segments=segments,
        gpx_name="south-coast-1",
    )


async def test_walking_course_bundle_maps_source_fields() -> None:
    (bundle,) = await durunubi_courses_to_bundles([_record()], fetched_at=_AT)
    feature = bundle.feature
    detail = feature.detail
    assert feature.kind.value == "route"
    assert feature.name == "남파랑길 1코스"
    assert feature.category == "01080500"
    assert feature.marker_icon == "park"
    assert detail.route_type == "walking_course"
    assert detail.geometry_status == "provided"
    assert detail.expected_duration_minutes == 40
    assert detail.difficulty == "moderate"
    assert detail.payload["duration_basis"] == "source"
    assert detail.payload["course_shape"] == "path"
    assert detail.payload["shape_basis"] == "source"
    assert detail.payload["course_direction"] == COURSE_DIRECTION_SOURCE_GPX
    assert detail.payload["route_name"] == "남파랑길"
    assert detail.payload["source_distance_m"] == 2000.0
    # 출발점 = GPX 첫 점, 선 = GPX 점 순서 그대로.
    assert feature.coord == Coordinate(lon=Decimal("129.124"), lat=Decimal("35.1009"))
    geometry = shapely_wkt.loads(feature.geom)
    assert geometry.geom_type == "LineString"
    assert list(geometry.coords) == list(_LINE)
    assert detail.total_distance_meters is not None
    assert 1500 < float(detail.total_distance_meters) < 2000
    record = bundle.source_record
    assert record.dataset_key == DATASET_KEY_TOURAPI_DURUNUBI_COURSES
    assert record.source_entity_type == DURUNUBI_COURSE_ENTITY_TYPE
    assert record.source_entity_id == "T_CRS_MNG0000005116"
    # 원문 행 그대로(설명문 포함), GPX는 본문 대신 요약.
    assert record.raw_data["course"]["crsTourInfo"] == "관광 포인트"
    assert record.raw_data["route"]["themeNm"] == "남파랑길"
    assert record.raw_data["gpx"]["point_count"] == 3
    assert len(record.raw_data["gpx"]["sha256"]) == 64


async def test_cycling_loop_and_levels() -> None:
    loop = (*_LINE, _LINE[0])
    (bundle,) = await durunubi_courses_to_bundles(
        [_record((loop,), brdDiv="DNBW", crsCycle="순환형", crsLevel="1")], fetched_at=_AT
    )
    detail = bundle.feature.detail
    assert detail.route_type == "cycling_course"
    assert bundle.feature.category == "01080000"
    assert bundle.feature.marker_icon == "bicycle"
    assert detail.difficulty == "easy"
    assert detail.payload["course_shape"] == "loop"


@pytest.mark.parametrize(("level", "expected"), [("3", "hard"), ("0", None), ("", None)])
async def test_difficulty_scale(level: str, expected: str | None) -> None:
    (bundle,) = await durunubi_courses_to_bundles([_record(crsLevel=level)], fetched_at=_AT)
    assert bundle.feature.detail.difficulty == expected


async def test_missing_duration_is_not_estimated() -> None:
    (bundle,) = await durunubi_courses_to_bundles(
        [_record(crsTotlRqrmHour="")], fetched_at=_AT
    )
    assert bundle.feature.detail.expected_duration_minutes is None
    assert "duration_basis" not in bundle.feature.detail.payload


async def test_shape_falls_back_to_geometry_without_source_cycle() -> None:
    loop = (*_LINE, _LINE[0])
    (bundle,) = await durunubi_courses_to_bundles(
        [_record((loop,), crsCycle="")], fetched_at=_AT
    )
    assert bundle.feature.detail.payload["course_shape"] == "loop"
    assert bundle.feature.detail.payload["shape_basis"] == "geometry"


async def test_close_segments_join_far_segments_do_not_claim_direction() -> None:
    near = ((129.1400, 35.1100), (129.1500, 35.1150))  # 첫 세그먼트 끝과 같은 점에서 이어진다
    (joined,) = await durunubi_courses_to_bundles([_record((_LINE, near))], fetched_at=_AT)
    assert shapely_wkt.loads(joined.feature.geom).geom_type == "LineString"
    assert joined.feature.detail.payload["course_direction"] == COURSE_DIRECTION_SOURCE_GPX

    far = ((129.2000, 35.2000), (129.2100, 35.2050))
    (split,) = await durunubi_courses_to_bundles(
        [_record((_LINE, far), crsDstnc="20")], fetched_at=_AT
    )
    assert shapely_wkt.loads(split.feature.geom).geom_type == "MultiLineString"
    assert "course_direction" not in split.feature.detail.payload
    assert split.feature.detail.payload["part_count"] == 2


async def test_rows_without_name_division_or_line_are_dropped() -> None:
    bundles = await durunubi_courses_to_bundles(
        [
            _record(crsIdx="A", crsKorNm=""),
            _record(crsIdx="B", brdDiv="XXXX"),
            _record(((_LINE[0],),), crsIdx="C"),
            _record(crsIdx="D"),
        ],
        fetched_at=_AT,
    )
    assert [b.source_record.source_entity_id for b in bundles] == ["D"]


async def test_geometry_contradicting_source_distance_is_dropped() -> None:
    # 선은 약 1.7 km인데 원천은 0.1 km — ADR-128 결정 6 가드(3배와 +500 m를 모두 넘음).
    assert await durunubi_courses_to_bundles([_record(crsDstnc="0.1")], fetched_at=_AT) == []


async def test_deterministic_ids_and_hash_follow_geometry() -> None:
    (a,) = await durunubi_courses_to_bundles([_record()], fetched_at=_AT)
    (b,) = await durunubi_courses_to_bundles([_record()], fetched_at=_AT)
    assert a.feature.feature_id == b.feature.feature_id
    assert a.source_record.raw_payload_hash == b.source_record.raw_payload_hash
    moved = ((129.1240, 35.1009), (129.1300, 35.1051), (129.1400, 35.1100))
    (c,) = await durunubi_courses_to_bundles([_record((moved,))], fetched_at=_AT)
    assert c.feature.feature_id == a.feature.feature_id
    assert c.source_record.raw_payload_hash != a.source_record.raw_payload_hash


async def test_reverse_geocode_falls_back_to_midpoint() -> None:
    calls: list[Coordinate] = []

    async def geocoder(coord: Coordinate) -> Address | None:
        calls.append(coord)
        if len(calls) == 1:
            return Address()  # 해안 들머리 — 법정동 없음
        return Address(bjd_code="2629010100", sido_code="26", sigungu_code="26290")

    (bundle,) = await durunubi_courses_to_bundles(
        [_record()], fetched_at=_AT, reverse_geocoder=geocoder
    )
    assert len(calls) == 2
    assert bundle.feature.address.bjd_code == "2629010100"
    # 좌표는 출발점 그대로다.
    assert bundle.feature.coord == Coordinate(lon=Decimal("129.124"), lat=Decimal("35.1009"))


@pytest.mark.parametrize(
    ("minutes", "division"),
    [("2", "DNWW"), ("1440", "DNWW"), ("90", "DNBW")],  # 1·720분/km 걷기, 45분/km 자전거
)
async def test_implausible_source_duration_is_rejected(minutes: str, division: str) -> None:
    (bundle,) = await durunubi_courses_to_bundles(
        [_record(crsTotlRqrmHour=minutes, brdDiv=division)], fetched_at=_AT
    )
    detail = bundle.feature.detail
    assert detail.expected_duration_minutes is None
    assert "duration_basis" not in detail.payload
    assert detail.payload["source_duration_rejected"] == int(minutes)


async def test_plausible_cycling_duration_is_kept() -> None:
    (bundle,) = await durunubi_courses_to_bundles(
        [_record(crsTotlRqrmHour="8", brdDiv="DNBW")], fetched_at=_AT
    )
    assert bundle.feature.detail.expected_duration_minutes == 8  # 4분/km
    assert "source_duration_rejected" not in bundle.feature.detail.payload


async def test_a_course_whose_gpx_failed_yields_no_bundle() -> None:
    failed = DurunubiCourseRecord(course=_course(), route=None, gpx_segments=(), gpx_failed=True)
    assert await durunubi_courses_to_bundles([failed], fetched_at=_AT) == []
