"""TourAPI 고캠핑 → 캠핑장 place 변환(ADR-130 결정 10~12).

fixture는 매뉴얼(고캠핑 활용가이드 v4.1) 표본 값과 2026-11-29 실호출 모양(값은 모두 문자열)이다.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from kortravelmap.dto import Address, Coordinate, PlaceDetail, PlaceVisitorInfo
from kortravelmap.dto.visitor_info import VISITOR_INFO_KEY
from kortravelmap.providers.tourapi_gocamping import (
    DATASET_KEY_TOURAPI_GOCAMPING,
    GOCAMPING_ENTITY_TYPE,
    gocamping_category,
    gocamping_sites_to_bundles,
    gocamping_visitor_info,
)

_FETCHED = datetime(2026, 11, 29, tzinfo=UTC)


def _row(content_id: str = "4", **fields: str) -> dict[str, str]:
    row = {
        "contentId": content_id,
        "facltNm": "(주)디노담양힐링파크 지점",
        "lineIntro": "담양 힐링파크에서 일상 속 쌓인 스트레스를 풀어보자",
        "intro": "담양군 봉산면 기곡리에 위치한 힐링파크 담양점은.. <br>물놀이시설이 있다.",
        "manageSttus": "운영",
        "induty": "일반야영장,카라반,글램핑",
        "lctCl": "호수",
        "zipcode": "57371",
        "addr1": "전남 담양군 봉산면 탄금길 9-26",
        "addr2": "",
        "mapX": "126.9609528",
        "mapY": "35.2714369",
        "tel": "061-383-5155",
        "homepage": "https://healingpark.modoo.at/",
        "resveUrl": "https://healingpark.modoo.at/reserve",
        "resveCl": "전화",
        "gnrlSiteCo": "2",
        "autoSiteCo": "0",
        "glampSiteCo": "22",
        "caravSiteCo": "2",
        "indvdlCaravSiteCo": "0",
        "operPdCl": "봄,여름,가을,겨울",
        "operDeCl": "평일+주말",
        "hvofBgnde": "",
        "hvofEnddle": "",
        "sbrsCl": "전기,무선인터넷,장작판매",
        "sbrsEtc": "",
        "posblFcltyCl": "운동장,강/물놀이",
        "animalCmgCl": "불가능",
        "direction": "",
        "firstImageUrl": "https://gocamping.or.kr/upload/camp/4/thumb/thumb_720_x.jpg",
        "createdtime": "2022-08-01 23:17:22",
        "modifiedtime": "2022-08-02 10:00:00",
    }
    row.update(fields)
    return row


@pytest.mark.parametrize(
    ("induty", "expected"),
    [
        ("일반야영장", "03060000"),
        ("자동차야영장", "03060100"),
        ("글램핑", "03060201"),
        ("카라반", "03060202"),
        ("글램핑,카라반", "03060200"),
        ("카라반, 글램핑", "03060200"),
        ("일반야영장,카라반,글램핑", "03060000"),
        ("자동차야영장,글램핑", "03060000"),
        ("", "03060000"),
        ("자동차야영장,모르는업종", "03060000"),
    ],
)
def test_category_from_induty(induty: str, expected: str) -> None:
    assert gocamping_category(induty) == expected


async def test_operating_site_becomes_a_place_with_raw_row_kept() -> None:
    row = _row()
    (bundle,) = await gocamping_sites_to_bundles([row], fetched_at=_FETCHED)
    feature = bundle.feature
    assert feature.name == "(주)디노담양힐링파크 지점"
    assert feature.category == "03060000"
    assert feature.coord == Coordinate(lon="126.9609528", lat="35.2714369")
    assert feature.address.road == "전남 담양군 봉산면 탄금길 9-26"
    assert feature.address.zipcode == "57371"
    assert bundle.source_record.dataset_key == DATASET_KEY_TOURAPI_GOCAMPING
    assert bundle.source_record.source_entity_type == GOCAMPING_ENTITY_TYPE
    assert bundle.source_record.source_entity_id == "4"
    assert bundle.source_record.raw_data == row  # 원문 행 전체(이미지 URL 포함)가 계보다
    assert bundle.file_sources == []  # 이미지는 싣지 않는다(이용 조건 미확인)
    facility = feature.detail.facility_info  # type: ignore[union-attr]
    assert facility["gocamping_content_id"] == "4"
    assert facility["reservation_url"] == "https://healingpark.modoo.at/reserve"
    assert "image_url" not in facility


async def test_visitor_info_maps_source_text_and_has_no_images() -> None:
    (bundle,) = await gocamping_sites_to_bundles([_row()], fetched_at=_FETCHED)
    info = PlaceVisitorInfo.model_validate(
        bundle.feature.detail.facility_info[VISITOR_INFO_KEY]  # type: ignore[union-attr]
    )
    assert info.source == "gocamping"
    assert info.attribution == "한국관광공사 고캠핑"
    assert info.reference_date == date(2022, 8, 2)
    assert info.description == (
        "담양군 봉산면 기곡리에 위치한 힐링파크 담양점은..\n물놀이시설이 있다."
    )
    assert info.usage_hours == "운영기간: 봄,여름,가을,겨울 · 운영일: 평일+주말"
    assert info.rest_days is None
    assert info.capacity == "일반야영장 2면 · 글램핑 22면 · 카라반 2면"
    assert info.facilities == (
        "부대시설: 전기,무선인터넷,장작판매 · 주변 이용 가능 시설: 운동장,강/물놀이"
    )
    assert info.reservation == "전화 · https://healingpark.modoo.at/reserve"
    assert info.inquiry == "061-383-5155"
    assert info.pet_note == "애완동물 출입: 불가능"
    assert info.accommodation_available is True
    assert info.images == []


def test_visitor_info_falls_back_to_line_intro_and_shows_rest_period() -> None:
    info = gocamping_visitor_info(
        _row(intro="", hvofBgnde="2026-12-01", hvofEnddle="2027-02-28", modifiedtime="?")
    )
    assert info is not None
    assert info.description == "담양 힐링파크에서 일상 속 쌓인 스트레스를 풀어보자"
    assert info.rest_days == "휴장기간 2026-12-01 ~ 2027-02-28"
    assert info.reference_date is None


@pytest.mark.parametrize("status", ["폐업", "", "모르는 상태"])
async def test_closed_or_unknown_sites_are_not_loaded(status: str) -> None:
    assert await gocamping_sites_to_bundles([_row(manageSttus=status)], fetched_at=_FETCHED) == []


async def test_temporarily_closed_site_stays_loaded_with_its_status() -> None:
    # 휴장은 은퇴가 아니다(결정 10 개정) — 영업 상태 칸과 휴무 줄로 남는다.
    (bundle,) = await gocamping_sites_to_bundles(
        [_row(manageSttus="휴장", hvofBgnde="2026-12-01", hvofEnddle="2027-02-28")],
        fetched_at=_FETCHED,
    )
    detail = bundle.feature.detail
    assert isinstance(detail, PlaceDetail)
    assert detail.facility_info["manage_status"] == "휴장"
    info = PlaceVisitorInfo.model_validate(detail.facility_info[VISITOR_INFO_KEY])
    assert info.rest_days == "현재 휴장 · 휴장기간 2026-12-01 ~ 2027-02-28"
    (operating,) = await gocamping_sites_to_bundles([_row()], fetched_at=_FETCHED)
    # 같은 캠핑장이 휴장 ↔ 운영을 오가도 Feature 식별(자연키)은 같다.
    assert operating.feature.provider_natural_key == bundle.feature.provider_natural_key
    assert isinstance(operating.feature.detail, PlaceDetail)
    assert operating.feature.detail.facility_info["manage_status"] == "운영"


async def test_rows_without_id_or_name_are_skipped() -> None:
    rows: list[dict[str, Any]] = [_row(contentId=""), _row(facltNm=" ")]
    assert await gocamping_sites_to_bundles(rows, fetched_at=_FETCHED) == []


async def test_bad_coordinates_load_without_coord() -> None:
    (bundle,) = await gocamping_sites_to_bundles(
        [_row(mapX="", mapY="abc")], fetched_at=_FETCHED
    )
    assert bundle.feature.coord is None


async def test_duplicate_content_id_keeps_one_deterministically() -> None:
    first, second = _row(tel="061-000-0001"), _row(tel="061-000-0002")
    a = await gocamping_sites_to_bundles([first, second], fetched_at=_FETCHED)
    b = await gocamping_sites_to_bundles([second, first], fetched_at=_FETCHED)
    assert len(a) == len(b) == 1
    assert a[0].source_record.raw_payload_hash == b[0].source_record.raw_payload_hash


async def test_reverse_geocoder_fills_legal_dong_and_stable_id() -> None:
    async def _geo(_coord: Coordinate) -> Address:
        return Address(
            bjd_code="4671033027",
            sigungu_code="46710",
            sido_code="46",
            legal="전라남도 담양군 봉산면 기곡리",
        )

    (with_geo,) = await gocamping_sites_to_bundles(
        [_row()], fetched_at=_FETCHED, reverse_geocoder=_geo
    )
    assert with_geo.feature.address.bjd_code == "4671033027"
    assert with_geo.feature.address.sido_code == "46"
    (again,) = await gocamping_sites_to_bundles(
        [_row()], fetched_at=_FETCHED, reverse_geocoder=_geo
    )
    assert again.feature.feature_id == with_geo.feature.feature_id
