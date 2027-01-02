"""장소 보조 자료 — 붙이는 규칙과 원천별 변환. 행은 모두 지어낸 값이다."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from kortravelmap.core.place_supplement import (
    SupplementCandidate,
    SupplementItem,
    address_keys,
    heritage_key,
    match_heritage,
    match_supplement,
    regions_in_text,
    summarize_matches,
)
from kortravelmap.core.place_supplement_catalog import (
    HERITAGE_IDENTITY,
    SUPPLEMENT_DATASETS,
    TOURAPI_IDENTITY,
)
from kortravelmap.providers import krheritage, visitkorea_attractions
from kortravelmap.providers.place_supplements import (
    barrier_free_hotel_items,
    barrier_free_items,
    city_tour_items,
    concentration_items,
    encyclopedia_items,
    good_price_store_items,
    heritage_boundary_items,
    palace_building_items,
    spot100_items,
)
from kortravelmap.settings import KorTravelMapSettings

pytestmark = pytest.mark.unit


def _place(
    feature_id: str,
    name: str,
    road: str | None,
    *,
    lon: float | None = 127.0,
    lat: float | None = 37.0,
    category: str = "01000000",
) -> SupplementCandidate:
    return SupplementCandidate(
        feature_id, name, category, {"road": road} if road else None, lon, lat
    )


def _item(**values: Any) -> SupplementItem:
    return SupplementItem(
        **{"source_key": "k", "title": "이름", "payload": {}, "names": ("이름",), **values}
    )


def test_identity_sources_match_the_loaders() -> None:
    assert HERITAGE_IDENTITY == (krheritage.PROVIDER_NAME, krheritage.DATASET_KEY_HERITAGE)
    assert TOURAPI_IDENTITY == (
        "python-visitkorea-api",
        visitkorea_attractions.DATASET_KEY_VISITKOREA_ATTRACTIONS,
    )


def test_catalog_names_real_settings() -> None:
    fields = KorTravelMapSettings.model_fields
    for dataset in SUPPLEMENT_DATASETS.values():
        for name in (dataset.credential, dataset.enabled_setting):
            assert name is None or name in fields
        if dataset.is_forecast:
            assert dataset.notice is not None
            assert "예측" in dataset.notice
    assert SUPPLEMENT_DATASETS["visitkorea_spot100"].enabled_setting == "spot100_enabled"
    assert fields["spot100_enabled"].default is False


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("서울특별시 노원구 가나로 13 (다라동) 지하 1층", {("가나로", "13")}),
        ("제주특별자치도 서귀포시 가나서로 96번길 17-2", {("가나서로96번길", "17-2")}),
        ("전북 전주시 덕진구 가나3길 6", {("가나3길", "6")}),
        ("충청북도 진천군 가나면 다라리 산1-7", {("다라리", "산1-7")}),
        ("서울 종로구 종로1가 24", {("종로1가", "24")}),
        ("서울특별시 중구 세종대로", set()),
    ],
)
def test_address_keys(text: str, expected: set[tuple[str, str]]) -> None:
    assert {(key.place, key.number) for key in address_keys(text)} == expected


def test_address_proof_needs_the_same_building() -> None:
    item = _item(
        addresses=("서울특별시 노원구 가나로 13 1층",), sido="서울특별시", sigungu="노원구"
    )
    same = _place("a", "이름", "서울특별시 노원구 가나로 13")
    other = _place("b", "이름", "서울특별시 노원구 가나로 15")
    far = _place("c", "이름", "서울특별시 중구 가나로 13")
    match = match_supplement(item, by_source_id=(), by_name=[same, other, far], proofs=("address",))
    assert (match.state, match.feature_ids) == ("attached", ("a",))
    match = match_supplement(item, by_source_id=(), by_name=[other, far], proofs=("address",))
    assert (match.state, match.reason) == ("unattached", "address_mismatch")


def test_region_proof_refuses_scattered_places_and_keeps_duplicates() -> None:
    item = _item(sido="경상북도", sigungu="경주시")
    near = [
        _place("a", "이름", "경상북도 경주시 가로 1"),
        _place("b", "이름", "경상북도 경주시 나로 1", lat=37.001),
    ]
    match = match_supplement(item, by_source_id=(), by_name=near, proofs=("region",))
    assert match.feature_ids == ("a", "b")
    far = [near[0], _place("b", "이름", "경상북도 경주시 나로 1", lat=37.1)]
    match = match_supplement(item, by_source_id=(), by_name=far, proofs=("region",))
    assert (match.state, match.feature_ids) == ("ambiguous", ())
    no_coord = [near[0], _place("b", "이름", "경상북도 경주시 나로 1", lon=None, lat=None)]
    match = match_supplement(item, by_source_id=(), by_name=no_coord, proofs=("region",))
    assert match.state == "ambiguous"


def test_unknown_region_and_generic_names_are_not_attached() -> None:
    place = [_place("a", "이름", "경상북도 경주시 가로 1")]
    match = match_supplement(_item(), by_source_id=(), by_name=place, proofs=("region",))
    assert (match.state, match.reason) == ("unattached", "no_region")
    generic = _item(names=("관광안내소",), sido="경상북도", sigungu="경주시")
    match = match_supplement(generic, by_source_id=(), by_name=place, proofs=("region",))
    assert match.reason == "generic_name"
    counts = summarize_matches([match, match])
    assert counts["unattached"] == 2
    assert counts["unattached_generic_name"] == 2


def test_region_text_ignores_kings_and_refuses_two_provinces() -> None:
    assert regions_in_text("조선 세종 때 경상북도 안동시 가나면에 세운 집.") == ("경북", "안동")
    assert regions_in_text("전남광주통합특별시[구 전라남도] 신안군 가나면의 섬.") == (
        "전남",
        "신안",
    )
    assert regions_in_text("제주특별자치도 중앙에 있는 산.") == ("제주", None)
    assert regions_in_text("강원특별자치도 가군과 경상북도 나군 사이의 산.") == (None, None)
    assert regions_in_text("신라 때의 절.") == (None, None)


def test_heritage_numbers_in_three_shapes_are_one_key() -> None:
    catalog = heritage_key("13-0001170000000-11")
    assert heritage_key("13000117000000011") == catalog
    assert heritage_key("1331101170000") == catalog
    sub_number = heritage_key("16-0002010000100-50")
    linked = heritage_key("1663902010100")
    assert sub_number is not None
    assert linked is not None
    assert (linked.kdcd, linked.asno, linked.family) == (
        sub_number.kdcd,
        sub_number.asno,
        sub_number.family,
    )
    assert heritage_key("x") is None
    assert heritage_key(None) is None


def test_local_heritage_needs_the_same_province_or_name() -> None:
    seoul = _place("s", "가나사", None)
    jeju = _place("j", "다라사", None)
    index = {
        ("21", "0000010000000"): [
            (heritage_key("21-0000010000000-11"), seoul),
            (heritage_key("21-0000010000000-50"), jeju),
        ]
    }
    old_jeju = heritage_key("21-0000010000000-39")
    assert match_heritage(old_jeju, "다른 이름", index) == [jeju]  # type: ignore[arg-type]
    moved = heritage_key("21-0000010000000-25")
    assert match_heritage(moved, "가나사", index) == [seoul]  # type: ignore[arg-type]
    assert match_heritage(moved, "없는 이름", index) == []  # type: ignore[arg-type]


def test_boundaries_collect_parts_per_zone() -> None:
    square = [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]]
    row = SimpleNamespace(
        properties={
            "유산코드": "13000117000000011",
            "layer": "국가지정유산보호구역",
            "국가유산명": "가나궁",
            "종목명": "사적",
        },
        geometry=SimpleNamespace(type="MultiPolygon", coordinates=[square]),
    )
    (item,) = heritage_boundary_items([row, row])
    assert item.source_key == "13000117000000011:국가지정유산보호구역"
    assert item.payload["is_buffer"] is True
    assert item.geometry is not None
    assert len(item.geometry["coordinates"]) == 2


def test_palace_buildings_point_at_their_palace() -> None:
    row = SimpleNamespace(
        serial_number=1,
        detail_code=1,
        palace_number=1,
        palace_name="경복궁",
        name="가나문",
        explanation="지어낸 해설",
        image_url=None,
    )
    (item,) = palace_building_items([row])
    assert (item.names, item.sido, item.sigungu) == (("경복궁",), "서울특별시", "종로구")
    with pytest.raises(ValueError, match="모르는 궁궐"):
        palace_building_items([SimpleNamespace(**{**vars(row), "palace_name": "다른궁"})])


def test_public_file_rows() -> None:
    row = {
        "시도": "서울특별시",
        "시군": "노원구",
        "업종": "한식",
        "업소명": "가나식당",
        "주소": "서울특별시 노원구 가나로 1",
        "메뉴1": "국수",
        "가격1": "4,000 ",
        "메뉴2": "",
        "가격2": "",
    }
    (store,) = good_price_store_items([row, row])
    assert store.payload == {
        "business_type": "한식",
        "menus": [{"name": "국수", "price_krw": 4000}],
    }
    (hotel,) = barrier_free_hotel_items(
        [
            {
                "숙박명": "가나호텔",
                "주소": "부산광역시 서구 가나로 1",
                "수정일": "2026-10-07",
                "전화번호": "051-000-0000",
                "무장애정보": "승강기: 있음",
            }
        ]
    )
    assert hotel.reference_date == date(2026, 10, 7)
    assert (hotel.sido, hotel.sigungu) == ("부산광역시", "서구")


def test_city_tours_use_the_first_stop_and_hide_stopped_courses() -> None:
    base = {
        "CITY_TOUR_COURSE": "가나코스",
        "BRDNG_PLACE_NM": "가나역/다라터미널",
        "CTPRVN_NM": "경기도",
        "SIGNGU_NM": "가나시",
        "OPER_HHMM": "매주 토",
        "REFERENCE_DATE": "2026-07-29",
        "HOMEPAGE_URL": "www.example.invalid",
    }
    running, stopped = city_tour_items(
        [base, {**base, "CITY_TOUR_COURSE": "멈춘 코스", "OPER_HHMM": "잠정중단"}]
    )
    assert running.names == ("가나역",)
    assert running.is_ready
    assert not stopped.is_ready
    assert running.source_url is None


def test_barrier_free_keeps_previous_details_and_drops_unlicensed_images() -> None:
    rows = [
        {"contentid": "1", "title": "가", "modifiedtime": "20261001000000"},
        {"contentid": "2", "title": "나", "modifiedtime": "20261001000000"},
        {"contentid": "3", "title": "다", "modifiedtime": "20261001000000"},
    ]
    detail = {
        "parking": "1",
        "parkingCount": "2면",
        "elevator": "0",
        "stroller": "",
        "room": "1",
    }
    images = [
        {"originimgurl": "https://example.invalid/a.jpg", "cpyrhtDivCd": "Type1"},
        {"originimgurl": "https://example.invalid/b.jpg", "cpyrhtDivCd": ""},
    ]
    previous = {"2": {"facilities": [{"code": "parking"}], "source_modified": "20261001000000"}}
    first, second, third = barrier_free_items(rows, {"1": detail}, {"1": images}, previous)
    facilities = {value["code"]: value for value in first.payload["facilities"]}
    assert facilities["parking"] == {
        "code": "parking",
        "label": "장애인 주차",
        "available": True,
        "details": {"Count": "2면"},
    }
    assert facilities["elevator"]["available"] is False
    assert "stroller" not in facilities
    assert [image["url"] for image in first.payload["images"]] == ["https://example.invalid/a.jpg"]
    assert second.payload == previous["2"]
    assert second.is_ready
    assert not third.is_ready
    assert third.payload == {}


def test_concentration_groups_thirty_days_with_the_first_day_as_reference() -> None:
    rows = [
        {
            "baseYmd": day,
            "areaCd": "51",
            "areaNm": "강원특별자치도",
            "signguCd": "51130",
            "signguNm": "원주시",
            "tAtsNm": "가나관광지",
            "cnctrRate": rate,
        }
        for day, rate in (("20270103", "77.49"), ("20270102", "71.89"))
    ]
    (item,) = concentration_items(rows)
    assert item.reference_date == date(2027, 1, 2)
    assert item.payload["forecast"] == [
        {"date": "2027-01-02", "rate": 71.89},
        {"date": "2027-01-03", "rate": 77.49},
    ]


def test_spot100_keeps_only_names_topics_and_coordinates() -> None:
    place = SimpleNamespace(
        place_id=7,
        name="가나바위",
        region="강원",
        topics=("지어낸 주제",),
        latitude=37.0,
        longitude=128.0,
        content_id=None,
        coordinate_source="unverified",
    )
    (item,) = spot100_items([place])
    assert item.source_id is None
    assert set(item.payload) == {
        "selected",
        "region",
        "topics",
        "longitude",
        "latitude",
        "coordinate_source",
    }


def _article(**values: Any) -> SimpleNamespace:
    return SimpleNamespace(
        **{
            "eid": "E1",
            "url": "https://encykorea.aks.ac.kr/Article/E1",
            "headword": "가나 다라사",
            "field": "종교",
            "primary_type": "유적/건물",
            "era": "고대",
            "definition": "경상북도 가나시 마바동에 있는 절.",
            "summary": "지어낸 요약",
            "body": "옮기지 않는 본문",
            "writer_info": "집필자",
            "last_modified_time": "2026-09-18T11:05:44.07",
            "article_aliases": [SimpleNamespace(word="다라사(多羅寺)")],
            "article_attributes": [],
            **values,
        }
    )


def test_encyclopedia_strips_only_its_own_region_and_never_keeps_the_body() -> None:
    (item,) = encyclopedia_items([_article()])
    assert item.names == ("가나 다라사", "다라사", "다라사(多羅寺)")
    assert (item.sido, item.sigungu) == ("경북", "가나")
    assert item.payload["citation"] == "가나 다라사, 『한국민족문화대백과사전』"
    assert "body" not in item.payload
    assert "옮기지 않는 본문" not in str(item.payload)
    (other,) = encyclopedia_items([_article(definition="전라남도 사아군에 있는 절.")])
    assert "다라사" not in other.names
    assert encyclopedia_items([_article(primary_type="작품/불상")]) == []


def test_encyclopedia_uses_the_heritage_link_number_when_present() -> None:
    attribute = SimpleNamespace(attr_name="연계번호", attr_value="1331101170000")
    (item,) = encyclopedia_items(
        [_article(primary_type="작품/불상", article_attributes=[attribute])]
    )
    assert item.source_id == "13-0001170000000-11"
    assert item.names == ()
