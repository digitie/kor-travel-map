"""장소 보조 자료 — 붙이는 규칙과 원천별 변환. 행은 모두 지어낸 값이다."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from kortravelmap.core.place_supplement import (
    HeritageIndex,
    SupplementCandidate,
    SupplementItem,
    address_keys,
    heritage_key,
    match_heritage,
    match_supplement,
    regions_in_text,
    summarize_matches,
    without_past_forecast,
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
    barrier_free_payload,
    century_store_items,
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
    providers: tuple[str, ...] = (),
) -> SupplementCandidate:
    return SupplementCandidate(
        feature_id,
        name,
        category,
        {"road": road} if road else None,
        lon,
        lat,
        frozenset(providers),
    )


def _item(**values: Any) -> SupplementItem:
    return SupplementItem(
        **{"source_key": "k", "title": "이름", "payload": {}, "names": ("이름",), **values}
    )


def test_identity_sources_match_the_loaders() -> None:
    assert HERITAGE_IDENTITY == (
        krheritage.PROVIDER_NAME,
        (krheritage.DATASET_KEY_HERITAGE, krheritage.DATASET_KEY_EXTENDED_HERITAGE),
    )
    assert TOURAPI_IDENTITY == (
        "python-visitkorea-api",
        (visitkorea_attractions.DATASET_KEY_VISITKOREA_ATTRACTIONS,),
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


def test_alias_needs_the_same_district() -> None:
    """한라산의 별칭 영주산은 서귀포에 있는 다른 산의 이름이다."""
    oreum = _place("o", "영주산", "제주특별자치도 서귀포시 표선면 가로 1")
    hallasan = _place("h", "한라산", "제주특별자치도 제주시 나로 1")
    item = _item(names=("한라산",), aliases=("영주산",), sido="제주")
    match = match_supplement(
        item, by_source_id=(), by_name=[hallasan], by_alias=[oreum], proofs=("region",)
    )
    assert match.feature_ids == ("h",)
    match = match_supplement(
        item, by_source_id=(), by_name=(), by_alias=[oreum], proofs=("region",)
    )
    assert (match.state, match.reason) == ("unattached", "alias_without_sigungu")
    inside = _item(names=("큰산",), aliases=("영주산",), sido="제주", sigungu="서귀포")
    match = match_supplement(
        inside, by_source_id=(), by_name=(), by_alias=[oreum], proofs=("region",)
    )
    assert (match.feature_ids, match.reason) == (("o",), "alias")


def test_unknown_district_needs_one_place_in_the_province() -> None:
    item = _item(sido="경상북도")
    one = _place("a", "이름", "경상북도 경주시 가로 1")
    unknown = _place("b", "이름", None)
    match = match_supplement(item, by_source_id=(), by_name=[one], proofs=("region",))
    assert match.feature_ids == ("a",)
    match = match_supplement(item, by_source_id=(), by_name=[one, unknown], proofs=("region",))
    assert (match.state, match.reason) == ("ambiguous", "unknown_region")


def test_a_vanished_temple_is_not_the_one_standing_now() -> None:
    now = _place("n", "가나사", "경상북도 경주시 가로 1")
    site = _place("s", "가나사터", "경상북도 경주시 나로 1")
    item = _item(names=("가나사",), sido="경상북도", sigungu="경주시", is_vanished=True)
    match = match_supplement(item, by_source_id=(), by_name=[now], proofs=("region",))
    assert (match.state, match.reason) == ("unattached", "vanished_site")
    match = match_supplement(item, by_source_id=(), by_name=[now, site], proofs=("region",))
    assert match.feature_ids == ("s",)


def test_a_wide_site_may_have_distant_points() -> None:
    """수원 화성처럼 넓은 유적은 기관마다 대표점이 300m 넘게 떨어진다."""
    item = _item(names=("수원 화성",), sido="경기도", sigungu="수원시")
    road = "경기도 수원시 팔달구 가로 1"

    def site(key: str, lat: float, provider: str, category: str = "01070100") -> Any:
        return _place(key, "수원 화성", road, lat=lat, category=category, providers=(provider,))

    def decide(*places: SupplementCandidate) -> Any:
        return match_supplement(item, by_source_id=(), by_name=places, proofs=("region",))

    assert decide(site("a", 37.28, "가"), site("b", 37.29, "나")).feature_ids == ("a", "b")
    # 한 기관이 둘을 실었으면 다른 곳일 수 있다.
    assert decide(site("a", 37.28, "가"), site("b", 37.29, "가")).state == "ambiguous"
    assert decide(site("a", 37.28, "가"), site("b", 37.35, "나")).state == "ambiguous"
    shop = site("b", 37.29, "나", "02000000")
    assert decide(site("a", 37.28, "가"), shop).state == "ambiguous"


def test_heritage_numbers_in_three_shapes_are_one_key() -> None:
    catalog = heritage_key("13-0001170000000-11")
    assert heritage_key("13000117000000011") == catalog
    assert heritage_key("1331101170000") == catalog
    assert heritage_key("1663902010100") == heritage_key("16-0002010000100-39")
    nowhere = heritage_key("160002170000000ZZ")
    assert nowhere is not None
    assert (nowhere.kdcd, nowhere.asno, nowhere.ctcd) == ("16", "0002170000000", "ZZ")
    # 나머지 종목의 연계번호는 종목을 읽을 수 없다.
    assert heritage_key("4411100010000") is None
    assert heritage_key("x") is None
    assert heritage_key(None) is None


def _heritage_index(*places: tuple[str, str, str], **links: Any) -> HeritageIndex:
    by_number: dict[Any, list[Any]] = {}
    for natural_key, feature_id, name in places:
        key = heritage_key(natural_key)
        assert key is not None
        by_number.setdefault((key.kdcd, key.asno), []).append((key, _place(feature_id, name, None)))
    return HeritageIndex(by_number=by_number, **links)


def _heritage_ids(source_id: str, title: str, index: HeritageIndex) -> list[str]:
    return [place.feature_id for place in match_heritage(source_id, title, index)]


def test_local_heritage_prefers_the_exact_province_code() -> None:
    """광주(24)와 전남(36)은 같은 전남광주통합특별시라도 번호를 따로 매겼다."""
    index = _heritage_index(
        ("21-0000010000000-24", "gwangju", "가나사"), ("21-0000010000000-36", "jeonnam", "다라사")
    )
    assert _heritage_ids("21000001000000024", "가나사", index) == ["gwangju"]
    assert _heritage_ids("21000001000000036", "다라사", index) == ["jeonnam"]
    only_jeonnam = _heritage_index(("21-0000010000000-36", "jeonnam", "다라사"))
    assert _heritage_ids("21000001000000024", "가나사", only_jeonnam) == []
    # 강원은 32와 51이 섞여 있다. 코드가 다르면 이름까지 같아야 한다.
    gangwon = _heritage_index(("21-0000020000000-51", "gangwon", "마바사"))
    assert _heritage_ids("21000002000000032", "마바사", gangwon) == ["gangwon"]
    assert _heritage_ids("21000002000000032", "사아사", gangwon) == []


def test_national_heritage_ignores_the_province_code() -> None:
    index = _heritage_index(("16-0002170000000-32", "goral", "산양"))
    assert _heritage_ids("160002170000000ZZ", "산양", index) == ["goral"]


def test_registered_heritage_uses_the_stored_link_number() -> None:
    place = _place("bridge", "가나철교", None)
    index = HeritageIndex(by_number={}, by_link={"4423700040600": [place]})
    assert _heritage_ids("4423700040600", "가나철교", index) == ["bridge"]
    assert _heritage_ids("4423700040601", "가나철교", index) == []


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
    (item,), skipped = heritage_boundary_items([row, row])
    assert skipped == {}
    assert item.source_key == "13000117000000011:국가지정유산보호구역"
    assert item.payload["is_buffer"] is True
    assert item.geometry is not None
    assert len(item.geometry["coordinates"]) == 2


def _boundary(number: int, **values: Any) -> SimpleNamespace:
    ring = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]
    return SimpleNamespace(
        **{
            "properties": {
                "유산코드": f"13{number:07d}00000011",
                "layer": "국가지정유산",
                "국가유산명": f"가나궁 {number}",
                "종목명": "사적",
            },
            "geometry": SimpleNamespace(type="MultiPolygon", coordinates=[[ring]]),
            **values,
        }
    )


def test_one_bad_boundary_row_does_not_lose_the_rest() -> None:
    rows = [_boundary(number) for number in range(200)]
    bad = _boundary(900, geometry=None)
    unknown = _boundary(901)
    unknown.properties["유산코드"] = "모름"
    items, skipped = heritage_boundary_items([*rows, bad, unknown])
    assert len(items) == 200
    assert sum(skipped.values()) == 2
    with pytest.raises(ValueError, match="경계"):
        heritage_boundary_items([*rows[:10], bad, unknown])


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
    (store,) = good_price_store_items([row, row], reference_date=date(2026, 9, 30))
    assert store.reference_date == date(2026, 9, 30)
    assert store.payload == {
        "business_type": "한식",
        "menus": [{"name": "국수", "price_krw": 4000}],
    }
    for wrong in ("0", "7"):
        (store,) = good_price_store_items([{**row, "가격1": wrong}], reference_date=None)
        assert store.payload["menus"] == [{"name": "국수"}]
    (century,) = century_store_items(
        [{"업체명": "가나상회", "업체주소": "부산광역시 서구 가나로 1", "연락처": ""}],
        reference_date=date(2026, 8, 20),
    )
    assert century.reference_date == date(2026, 8, 20)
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
    conditional = city_tour_items(
        [
            {**base, "CITY_TOUR_COURSE": f"코스 {text}", "OPER_HHMM": text}
            for text in ("매주 토(5인 미만 미운영)", "7~8월 운영중단")
        ]
    )
    assert [item.is_ready for item in conditional] == [True, True]
    (old,) = city_tour_items([{**base, "REFERENCE_DATE": "2020-05-01"}])
    assert old.reference_date == date(2020, 5, 1)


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
    received = {"1": barrier_free_payload(rows[0], detail, images)}
    first, second, third = barrier_free_items(rows, received, previous)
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


def test_barrier_free_refuses_values_it_does_not_know() -> None:
    row = {"contentid": "1", "title": "가", "modifiedtime": ""}
    with pytest.raises(ValueError, match="parking"):
        barrier_free_payload(row, {"parking": "Y"}, [])
    payload = barrier_free_payload(row, {"parking": "1"}, [])
    assert payload["source_modified"] == ""


def test_past_forecast_days_are_hidden() -> None:
    payload = {"forecast": [{"date": "2027-01-02", "rate": 1}, {"date": "2027-01-03", "rate": 2}]}
    left = without_past_forecast(payload, date(2027, 1, 3))
    assert left is not None
    assert [day["date"] for day in left["forecast"]] == ["2027-01-03"]
    assert without_past_forecast(payload, date(2027, 1, 4)) is None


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
    assert item.names == ("가나 다라사", "다라사")
    assert item.aliases == ("다라사(多羅寺)",)
    assert not item.is_vanished
    assert (item.sido, item.sigungu) == ("경북", "가나")
    assert item.payload["citation"] == "가나 다라사, 『한국민족문화대백과사전』"
    assert "body" not in item.payload
    assert "옮기지 않는 본문" not in str(item.payload)
    (other,) = encyclopedia_items([_article(definition="전라남도 사아군에 있는 절.")])
    assert "다라사" not in other.names
    assert encyclopedia_items([_article(primary_type="작품/불상")]) == []
    (gone,) = encyclopedia_items([_article(definition="경상북도 가나시에 있었던 절터.")])
    assert gone.is_vanished


def test_encyclopedia_uses_the_heritage_link_number_when_present() -> None:
    attribute = SimpleNamespace(attr_name="연계번호", attr_value="1331101170000")
    (item,) = encyclopedia_items(
        [_article(primary_type="작품/불상", article_attributes=[attribute])]
    )
    assert item.source_id == "1331101170000"
    assert item.names == ()


def test_a_name_shared_by_two_places_in_the_source_is_ambiguous() -> None:
    place = _place("a", "가나공원", "강원특별자치도 원주시 가로 1")
    item = replace(_item(names=("가나공원",), sido="강원", sigungu="원주"), is_shared_name=True)
    match = match_supplement(item, by_source_id=(), by_name=[place], proofs=("region",))
    assert (match.state, match.reason) == ("ambiguous", "same_name_in_source")
