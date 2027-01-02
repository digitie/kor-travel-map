"""관광안내소·온천·향토문화유산·공중화장실과 공연·전시 일정의 변환(지어낸 행)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

from kortravelmap.dto import Address, Coordinate, FeatureQualityState
from kortravelmap.providers.culture_events import culture_events_to_bundles
from kortravelmap.providers.tourism_places import (
    DesignatedHeritages,
    select_tourism_place_rows,
    tourism_places_to_bundles,
)

NOW = datetime(2027, 1, 2, tzinfo=UTC)


async def _reverse(coord: Coordinate) -> Address:
    return Address(bjd_code="4711010100", sido_code="47", sigungu_code="47110")


async def _bundles(key: str, *rows: dict[str, Any], **kwargs: Any) -> list[Any]:
    selection = select_tourism_place_rows(key, rows)
    return await tourism_places_to_bundles(
        key, selection.rows, fetched_at=NOW, reverse_geocoder=_reverse, **kwargs
    )


def _heritage(**values: str) -> dict[str, str]:
    return {
        "RELICS_NM": "가상 효자각",
        "RELICS_KND": "유형유산",
        "RELICS_SE": "효자각",
        "APPN_NO": "향토유적 제1호",
        "RDNMADR": "경상북도 가상시 가상로 1",
        "LNMADR": "",
        "LATITUDE": "36.1",
        "LONGITUDE": "129.1",
        "OWNER_NM": "홍길동",
        "INSTITUTION_NM": "홍길동",
        "PHONE_NUMBER": "010-1234-5678",
        "INSTT_CODE": "5050000",
        **values,
    }


async def test_local_heritage_keeps_no_personal_names() -> None:
    [bundle] = await _bundles("datagokr_local_heritages", _heritage())
    assert "홍길동" not in bundle.model_dump_json()
    assert "010-1234" not in bundle.model_dump_json()
    assert bundle.feature.detail.place_kind == "local_heritage"


def test_local_heritage_skips_what_is_intangible_movable_or_designated_elsewhere() -> None:
    selection = select_tourism_place_rows(
        "datagokr_local_heritages",
        [
            _heritage(),
            _heritage(RELICS_NM="가상 농악", RELICS_KND="무형유산", RELICS_SE="농악"),
            _heritage(RELICS_NM="가상 문집", RELICS_SE="고문서"),
            _heritage(RELICS_NM="가상 석탑", APPN_NO="보물 제1호"),
            _heritage(RELICS_NM="가상 고택", APPN_NO="경상북도 유형문화재 제3호"),
            # 시군이 정한 "향토 사적지"는 국가유산청에 없다.
            _heritage(RELICS_NM="가상 사적지", RELICS_SE="향토사적지"),
        ],
    )
    assert [row.name for row, _ in selection.rows] == ["가상 효자각", "가상 사적지"]
    assert selection.excluded_kinds == {
        "무형유산": 1,
        "옮길 수 있는 유물": 1,
        "나라나 시도가 지정": 2,
    }


def _designated(
    name: str,
    sigungu: str,
    number: int,
    link: str = "",
    at: tuple[float, float] = (0, 0),
    region: str = "경북",
) -> Any:
    return SimpleNamespace(
        region=region,
        longitude=at[0],
        latitude=at[1],
        name_ko=name,
        sigungu=sigungu,
        key=SimpleNamespace(ccba_asno=f"{number:06d}0000000"),
        model_extra={"ccbaCpno": link},
    )


def test_local_heritage_skips_what_the_heritage_service_already_lists() -> None:
    designated = DesignatedHeritages(
        [
            _designated("가상 가상성", "가상시", 118),
            _designated("가상 하늘리 은행나무", "가상시", 76),
            _designated("다른 이름", "먼군", 5, link="1333701180000"),
        ]
    )
    rows = [
        _heritage(),
        _heritage(RELICS_NM="가상성", APPN_NO="5"),
        _heritage(RELICS_NM="은행나무", APPN_NO="제76호"),
        _heritage(
            RELICS_NM="링크 걸린 곳", PIC_INFO="https://example.invalid/?ccbaCpno=1333701180000"
        ),
        # 이름만 같고 시군구가 다르다.
        _heritage(RELICS_NM="가상성", APPN_NO="5", RDNMADR="경상북도 먼군 먼로 1"),
        # 번호만 같다.
        _heritage(RELICS_NM="효열비", APPN_NO="제76호"),
    ]
    selection = select_tourism_place_rows("datagokr_local_heritages", rows, designated=designated)
    assert [(row.name, row.road) for row, _ in selection.rows] == [
        ("가상 효자각", "경상북도 가상시 가상로 1"),
        ("가상성", "경상북도 먼군 먼로 1"),
        ("효열비", "경상북도 가상시 가상로 1"),
    ]
    assert selection.excluded_kinds == {"국가유산청 목록에 있는 지정 유산": 3}


def test_common_names_far_apart_are_different_places() -> None:
    """재실 이름은 한 시군구에서도 겹친다. 하나뿐인 이름은 점이 멀어도 같은 곳이다."""
    designated = DesignatedHeritages(
        [
            _designated("가상 영모각", "가상시", 1, at=(129.3, 36.1)),
            _designated("먼 영모각", "먼군", 2, at=(128.0, 36.0)),
            _designated("모름 영모각", "모름군", 3),
            _designated("가상 하늘산성", "가상시", 4, at=(129.3, 36.1)),
        ]
    )
    rows = [
        _heritage(RELICS_NM="영모각", APPN_NO="", LNMADR="경상북도 가상시 산리 1"),
        _heritage(RELICS_NM="영모각", APPN_NO="", LONGITUDE="129.301"),
        _heritage(RELICS_NM="영모각", APPN_NO="", RDNMADR="경상북도 모름군 모름로 1"),
        _heritage(RELICS_NM="하늘산성", APPN_NO=""),
    ]
    selection = select_tourism_place_rows("datagokr_local_heritages", rows, designated=designated)
    assert [(row.name, row.legal) for row, _ in selection.rows] == [
        ("영모각", "경상북도 가상시 산리 1")
    ]


def test_districts_of_one_name_in_two_provinces_are_different() -> None:
    """강원 고성군과 경남 고성군, 여러 시도의 중구."""
    designated = DesignatedHeritages(
        [
            _designated("가상 은행나무", "고성군", 7, region="강원"),
            _designated("가상정", "중구", 8, region="대구"),
        ]
    )
    rows = [
        _heritage(RELICS_NM="은행나무", APPN_NO="7", RDNMADR="강원특별자치도 고성군 가로 1"),
        _heritage(RELICS_NM="은행나무", APPN_NO="7", RDNMADR="경상남도 고성군 가로 1"),
        _heritage(RELICS_NM="가상정", APPN_NO="", RDNMADR="대구광역시 중구 가로 1"),
        _heritage(RELICS_NM="가상정", APPN_NO="", RDNMADR="부산광역시 중구 가로 1"),
    ]
    selection = select_tourism_place_rows("datagokr_local_heritages", rows, designated=designated)
    assert [row.road for row, _ in selection.rows] == [
        "경상남도 고성군 가로 1",
        "부산광역시 중구 가로 1",
    ]


def test_movable_relics_are_skipped_but_sites_named_after_relics_stay() -> None:
    rows = [
        _heritage(RELICS_NM=name, RELICS_SE=section)
        for name, section in (
            ("가상 일기", "일기류"),
            ("가상 유물 일괄", "보물급"),
            ("가상 불상 및 복장유물", "불상"),
            ("가상 삼층석탑 및 유물 일괄", "절터"),
            ("가상 선사유적지", "유물포함층"),
            ("가상 태봉", "유물"),
        )
    ]
    selection = select_tourism_place_rows("datagokr_local_heritages", rows)
    assert [row.name for row, _ in selection.rows] == [
        "가상 삼층석탑 및 유물 일괄",
        "가상 선사유적지",
        "가상 태봉",
    ]


def test_a_point_shared_by_different_addresses_is_marked_coarse() -> None:
    rows = [
        _heritage(RELICS_NM=f"가상 비석 {n}", RDNMADR=f"경상북도 가상시 가상로 {n}")
        for n in range(3)
    ]
    shared = select_tourism_place_rows("datagokr_local_heritages", rows)
    assert {row.coord_precision_digits for row, _ in shared.rows} == {3}
    # 같은 주소에 모인 것은 한 자리에 있는 것이다.
    same = select_tourism_place_rows(
        "datagokr_local_heritages", [_heritage(RELICS_NM=f"가상 비석 {n}") for n in range(3)]
    )
    assert {row.coord_precision_digits for row, _ in same.rows} == {None}


async def test_information_center_name_hours_and_languages() -> None:
    [bundle] = await _bundles(
        "datagokr_tourist_information_centers",
        {
            "TRSMIC_NM": "관광 안내소",
            "SIGNGU_NM": "가상군",
            "LATITUDE": "36.1",
            "LONGITUDE": "129.1",
            "RDNMADR": "경상북도 가상군 가상로 1",
            "ENG_GUIDANCE_YN": "Y",
            "JP_GUIDANCE_YN": "N",
            "SUMMER_OPER_OPEN_HHMM": "09:00",
            "SUMMER_OPER_CLOSE_HHMM": "18:00",
            "GUIDANCE_PHONE_NUMBER": "010-1234-5678",
        },
    )
    assert bundle.feature.name == "가상군 관광 안내소"
    info = bundle.feature.detail.facility_info
    assert info["languages"] == ["영어"]
    assert info["summer_hours"] == "09:00~18:00"
    assert "winter_hours" not in info
    assert not bundle.feature.detail.phones
    assert "010-1234" not in bundle.model_dump_json()


async def test_hot_spring_keeps_its_declared_values() -> None:
    [bundle] = await _bundles(
        "datagokr_hot_springs",
        {
            "HTSP_NM": "가상온천",
            "HTSP_TP": "42.5",
            "HTSP_IGRD_NM": "유황",
            "LAT": "36.1",
            "LOT": "129.1",
            "LCTN_LOTNO_ADDR": "경상북도 가상시 가상동 1",
        },
    )
    assert bundle.feature.detail.facility_info["temperature_celsius"] == "42.5"
    assert bundle.feature.category == "04010100"


def test_hot_spring_zones_are_not_facilities() -> None:
    rows = [
        {"HTSP_NM": name, "LCTN_LOTNO_ADDR": "경상북도 가상시 가상동 1"}
        for name in ("가상온천", "가상 보호지구", "가상온천보호구역", "가상온천지구", "가상(해제)")
    ]
    selection = select_tourism_place_rows("datagokr_hot_springs", rows)
    assert [row.name for row, _ in selection.rows] == ["가상온천"]


def _restroom(**values: str) -> dict[str, str]:
    return {
        "관리번호": "2027-1",
        "화장실명": "가상공원",
        "구분명": "공중화장실",
        "개방시간": "정시",
        "개방시간상세": "09:00~18:00",
        "소재지도로명주소": "경상북도 가상시 가상로 1",
        "화장실소유구분명": "공공기관-지방자치단체",
        "관리기관명": "가상시청",
        "전화번호": "054-000-1111",
        "여성용-장애인용대변기수": "2",
        "남성용-장애인용대변기수": "1",
        "데이터갱신시점": "2027-01-01",
        "개방자치단체코드": "5050000",
        **values,
    }


async def test_restroom_is_located_by_address_and_stays_hidden_when_not_found() -> None:
    async def found(address: Address) -> Coordinate:
        return Coordinate(lon="129.1", lat="36.1")

    async def missing(address: Address) -> None:
        return None

    [bundle] = await _bundles("mois_public_restrooms", _restroom(), address_geocoder=found)
    assert bundle.feature.name == "가상공원 화장실"
    assert bundle.feature.coord is not None
    info = bundle.feature.detail.facility_info
    assert info["accessible_toilets"] == 3
    assert info["location_source"] == "address"
    assert "데이터갱신시점" not in bundle.source_record.raw_data
    [unfound] = await _bundles("mois_public_restrooms", _restroom(), address_geocoder=missing)
    assert unfound.feature.coord is None


async def test_private_restroom_hides_its_manager_and_closed_ones_are_skipped() -> None:
    [bundle] = await _bundles(
        "mois_public_restrooms",
        _restroom(화장실소유구분명="민간", 관리기관명="홍길동"),
        _restroom(관리번호="2027-2", 개방시간상세="미개방"),
        _restroom(관리번호="2027-3", 구분명="이동화장실"),
    )
    assert "홍길동" not in bundle.model_dump_json()
    assert not bundle.feature.detail.phones


def test_restroom_without_any_count_is_unknown_rather_than_zero() -> None:
    zero = {"여성용-장애인용대변기수": "0", "남성용-장애인용대변기수": "0"}
    selection = select_tourism_place_rows("mois_public_restrooms", [_restroom(**zero)])
    assert not [name for name in selection.rows[0][0].info if name.endswith("_toilets")]


def test_closed_restrooms_are_skipped_but_scheduled_closing_is_not() -> None:
    def kept(**values: str) -> bool:
        return bool(select_tourism_place_rows("mois_public_restrooms", [_restroom(**values)]).rows)

    for hours in ("미개방", "임시폐쇄", "이용중단(23.10.31~)", "공사중", "현재 미개방"):
        assert not kept(개방시간상세=hours), hours
    for name in ("가상공원(폐쇄)", "가상공원 (공사중)", "가상주차장(철거완료)"):
        assert not kept(화장실명=name), name
    assert not kept(개방시간="미개방")
    for hours in ("동절기 폐쇄", "09:00~18:00, 주말 미개방", "상시(12~2월 폐쇄)", "월요일 미개방"):
        assert kept(개방시간상세=hours), hours
    assert kept(화장실명="가상전력공사 중부지사")


def test_company_named_restrooms_are_real_places() -> None:
    selection = select_tourism_place_rows(
        "mois_public_restrooms", [_restroom(화장실명="㈜가상에너지 가상주유소 화장실")]
    )
    assert len(selection.rows) == 1


def _event(**values: Any) -> Any:
    return SimpleNamespace(
        **{
            "seq": "1",
            "title": "가상 전시",
            "start_date": date(2027, 1, 1),
            "end_date": date(2027, 2, 1),
            "place": "가상미술관",
            "realm": "미술",
            "area": "경북",
            "sigungu": "가상시",
            "longitude": 129.1,
            "latitude": 36.1,
            "raw": {"seq": "1", "thumbnail": "http://example.invalid/a.jpg"},
            **values,
        }
    )


async def test_culture_event_has_period_and_place_but_no_image() -> None:
    [bundle] = await culture_events_to_bundles(
        [_event()], fetched_at=NOW, reverse_geocoder=_reverse
    )
    detail = bundle.feature.detail
    assert (detail.starts_on, detail.ends_on, detail.venue_name) == (
        date(2027, 1, 1),
        date(2027, 2, 1),
        "가상미술관",
    )
    assert bundle.feature.quality_state != FeatureQualityState.QUARANTINED
    assert "example.invalid" not in bundle.model_dump_json()
