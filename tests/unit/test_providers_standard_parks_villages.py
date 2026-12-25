"""``test_providers_standard_parks_villages`` — 도시공원·농어촌체험휴양마을 표준데이터(ADR-132).

입력 행은 공공데이터포털 공개 파일(15012890·15013113, 2026-11-29·30 내려받음)의 실제 행이다.
체험마을 대표자명(개인 이름)은 fixture에 실제 값을 두지 않는다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import permutations
from typing import Any

import pytest

from kortravelmap.category import PlaceCategoryCode
from kortravelmap.dto import Address, Coordinate, FeatureBundle, FeatureKind, SourceRole
from kortravelmap.providers.standard_data import (
    CITY_PARK_CATEGORY,
    CITY_PARK_EXCLUDED_KINDS,
    CITY_PARK_MARKER_COLOR,
    DATASET_KEY_CITY_PARKS,
    DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
    RURAL_EXPERIENCE_VILLAGE_CATEGORY,
    RURAL_EXPERIENCE_VILLAGE_MARKER_COLOR,
    city_park_kind_excluded,
    city_park_natural_key,
    rural_experience_village_natural_key,
    select_city_park_rows,
    select_rural_experience_village_rows,
    standard_test_row_reason,
)
from kortravelmap.providers.standard_data import city_parks_to_bundles as _parks_async
from kortravelmap.providers.standard_data import (
    rural_experience_villages_to_bundles as _villages_async,
)

KST = timezone(timedelta(hours=9))


def city_parks_to_bundles(items: Iterable[Any], **kwargs: Any) -> list[FeatureBundle]:
    return asyncio.run(_parks_async(items, **kwargs))


def villages_to_bundles(items: Iterable[Any], **kwargs: Any) -> list[FeatureBundle]:
    return asyncio.run(_villages_async(items, **kwargs))


def _now() -> datetime:
    return datetime(2026, 11, 29, 9, 0, tzinfo=KST)


def _info(bundle: FeatureBundle) -> dict[str, Any]:
    detail = bundle.feature.detail
    assert detail is not None
    return dict(detail.facility_info)  # type: ignore[union-attr]


@dataclass(frozen=True)
class _Park:
    park_nm: str | None
    manage_no: str | None = None
    park_se: str | None = "근린공원"
    rdnmadr: str | None = None
    lnmadr: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    park_ar: float | None = None
    mvm_fclty: str | None = None
    amsmt_fclty: str | None = None
    cnvnnc_fclty: str | None = None
    cltr_fclty: str | None = None
    etc_fclty: str | None = None
    appn_ntfc_date: date | None = None
    institution_nm: str | None = None
    phone_number: str | None = None
    reference_date: date | None = None
    instt_code: str | None = None
    instt_nm: str | None = None
    raw: Any = field(default_factory=dict)


_HYOCHANG = _Park(
    manage_no="11170-00001",
    park_nm="효창공원",
    park_se="근린공원",
    rdnmadr="서울특별시 용산구 효창원로 177-18",
    lnmadr="서울특별시 용산구 효창동 255",
    latitude=37.544278,
    longitude=126.959255,
    park_ar=171277.0,
    mvm_fclty="배드민턴장+체력단련시설+게이트볼장 등",
    amsmt_fclty="조합놀이대+그네 등",
    cnvnnc_fclty="음수대+벤치+화장실+주차장 등",
    cltr_fclty="백범기념관+탑비",
    etc_fclty="",
    appn_ntfc_date=date(1940, 3, 12),
    institution_nm="서울특별시 용산구청",
    phone_number="02-2199-7594",
    reference_date=date(2026, 9, 22),
    instt_code="3020000",
    instt_nm="서울특별시 용산구",
    raw={"MANAGE_NO": "11170-00001", "PARK_NM": "효창공원", "INSTT_NM": "서울특별시 용산구"},
)
#: 같은 관리번호를 다른 공원에 쓴다(해운대구 ``26350-00001`` 11곳 — 2026-11-29 실측 중 둘).
_HAEUNDAE_A = _Park(
    manage_no="26350-00001",
    park_nm="대천산림문화공원",
    park_se="문화공원",
    lnmadr="부산광역시 해운대구 좌동 1390",
    latitude=35.1813394289,
    longitude=129.1678282851,
    reference_date=date(2025, 11, 15),
    raw={"PARK_NM": "대천산림문화공원"},
)
_HAEUNDAE_B = _Park(
    manage_no="26350-00001",
    park_nm="솔밭공원",
    park_se="근린공원",
    lnmadr="부산광역시 해운대구 우동 598-17",
    latitude=35.1643689,
    longitude=129.1620958,
    reference_date=date(2025, 11, 15),
    raw={"PARK_NM": "솔밭공원"},
)
#: 같은 공원을 두 제공기관이 함께 싣는다(용두산공원 — 중구·부산관광공사).
_YONGDUSAN_GU = _Park(
    manage_no="26110-00001",
    park_nm="용두산공원",
    park_se="근린공원",
    lnmadr="부산광역시 중구 광복동2가 1-2",
    latitude=35.10020856,
    longitude=129.0322778,
    reference_date=date(2026, 10, 22),
    institution_nm="부산광역시 중구",
    raw={"INSTT_NM": "부산광역시 중구", "REFERENCE_DATE": "2026-10-22"},
)
_YONGDUSAN_CORP = replace(
    _YONGDUSAN_GU,
    lnmadr="부산광역시 중구 광복동 2가 1-2",
    reference_date=date(2026, 6, 4),
    institution_nm="부산관광공사",
    raw={"INSTT_NM": "부산관광공사", "REFERENCE_DATE": "2026-06-04"},
)


@pytest.mark.unit
def test_city_park_feature_fields() -> None:
    bundle = city_parks_to_bundles([_HYOCHANG], fetched_at=_now())[0]
    feature = bundle.feature
    assert feature.kind == FeatureKind.PLACE
    assert feature.name == "효창공원"
    assert feature.category == CITY_PARK_CATEGORY == PlaceCategoryCode.TOURISM_NATURE_PARK.value
    assert feature.marker_icon == "park"
    assert feature.marker_color == CITY_PARK_MARKER_COLOR
    assert feature.coord == Coordinate(lon=Decimal("126.959255"), lat=Decimal("37.544278"))
    assert feature.coord_precision_digits == 6
    detail = feature.detail
    assert detail is not None
    assert detail.place_kind == "city_park"  # type: ignore[union-attr]
    info = _info(bundle)
    assert info["park_se"] == "근린공원"
    assert info["park_ar"] == 171277.0
    assert info["cltr_fclty"] == "백범기념관+탑비"
    assert info["appn_ntfc_date"] == "1940-03-12"
    assert "etc_fclty" not in info  # 빈 원문은 싣지 않는다
    assert "coord_source" not in info
    record = bundle.source_record
    assert record.dataset_key == DATASET_KEY_CITY_PARKS
    assert record.source_entity_type == "city_park"
    assert record.source_entity_id == "11170-00001::효창공원"
    assert record.raw_data["instt_nm"] == "서울특별시 용산구"
    assert bundle.source_link.source_role == SourceRole.PRIMARY


@pytest.mark.unit
@pytest.mark.parametrize("kind", ["어린이공원", "소공원", "묘지공원", " 어린이 공원 "])
def test_excluded_park_kinds_are_not_loaded(kind: str) -> None:
    """소유자 결정 2026-11-30 — 어린이·소·묘지공원은 싣지 않는다(공백 표기 차이도 같다)."""
    row = replace(_HYOCHANG, park_se=kind)
    assert city_park_kind_excluded(kind)
    assert city_parks_to_bundles([row], fetched_at=_now()) == []
    selection = select_city_park_rows([row, _HAEUNDAE_A])
    assert [key for _row, key in selection.rows] == ["26350-00001::대천산림문화공원"]
    assert sum(selection.excluded_kinds.values()) == 1
    assert set(selection.excluded_kinds) <= CITY_PARK_EXCLUDED_KINDS


@pytest.mark.unit
@pytest.mark.parametrize(
    "kind",
    ["근린공원", "기타", "기타(녹색쌈지숲)", "가로공원", "문화공원수변공원", "도시농업공원", None],
)
def test_other_park_kinds_are_loaded(kind: str | None) -> None:
    assert not city_park_kind_excluded(kind)
    assert len(city_parks_to_bundles([replace(_HYOCHANG, park_se=kind)], fetched_at=_now())) == 1


@pytest.mark.unit
def test_city_park_key_splits_reused_manage_numbers() -> None:
    bundles = city_parks_to_bundles([_HAEUNDAE_A, _HAEUNDAE_B], fetched_at=_now())
    keys = sorted(b.source_record.source_entity_id for b in bundles)
    assert keys == ["26350-00001::대천산림문화공원", "26350-00001::솔밭공원"]
    assert len({b.feature.feature_id for b in bundles}) == 2


@pytest.mark.unit
def test_city_park_key_ignores_spacing_and_punctuation() -> None:
    """기관마다 띄어쓰기·구두점만 다른 표기는 같은 키다 — 글자·숫자가 다르면 다른 키."""
    assert city_park_natural_key("28185-00010", "랜드마크시티 3호 근린공원", None, None) == (
        city_park_natural_key("28185-00010", "랜드마크시티3호근린공원", None, None)
    )
    assert city_park_natural_key("46710-00112", "공원-112", None, None) == "46710-00112::공원112"
    assert city_park_natural_key("1", "13호(K)", None, None) != city_park_natural_key(
        "1", "13호(J)", None, None
    )


@pytest.mark.unit
@pytest.mark.parametrize("order", [0, 1])
def test_same_park_from_two_institutions_keeps_latest_row(order: int) -> None:
    rows = [_YONGDUSAN_GU, _YONGDUSAN_CORP] if order == 0 else [_YONGDUSAN_CORP, _YONGDUSAN_GU]
    selection = select_city_park_rows(rows)
    assert [row for row, _key in selection.rows] == [_YONGDUSAN_GU]  # 기준일이 늦은 행 — 순서 무관
    assert selection.duplicates == 1
    bundles = city_parks_to_bundles(rows, fetched_at=_now())
    assert len(bundles) == 1
    assert _info(bundles[0])["institution_nm"] == "부산광역시 중구"
    assert bundles[0].source_record.raw_data["reference_date"] == "2026-10-22"


@pytest.mark.unit
def test_same_reference_date_tie_is_order_independent() -> None:
    a = replace(_YONGDUSAN_CORP, reference_date=_YONGDUSAN_GU.reference_date)
    first = select_city_park_rows([_YONGDUSAN_GU, a]).rows
    second = select_city_park_rows([a, _YONGDUSAN_GU]).rows
    assert first == second
    assert len(first) == 1


@pytest.mark.unit
def test_split_keys_do_not_depend_on_row_order() -> None:
    """지번이 겹치거나 없고 좌표 없는 행이 섞여도 줄 순서가 키와 남는 행을 바꾸지 않는다."""

    def park(tag: str, lat: float | None, address: str | None, day: int = 1) -> _Park:
        return _Park(
            manage_no="41135-00006",
            park_nm="탑골공원",
            lnmadr=address,
            latitude=lat,
            longitude=None if lat is None else 127.15,
            reference_date=date(2026, 1, day),
            raw={"tag": tag},
        )

    rows = [
        park("a", 37.40, "분당구 야탑동 195"),
        park("b", 37.42, "분당구 야탑동 195"),
        park("c", 37.44, None),
        park("d", None, "분당구 야탑동 521", day=9),
    ]
    results = [
        {key: item.raw["tag"] for item, key in select_city_park_rows(order).rows}
        for order in permutations(rows)
    ]
    assert all(result == results[0] for result in results)
    prefix = "41135-00006::탑골공원::"
    assert results[0] == {
        # 좌표 없는 "d"는 원문이 가장 앞선 "a"의 묶음에 붙고, 기준일이 늦어 그 행으로 남는다.
        prefix + "분당구야탑동521": "d",
        prefix + "분당구야탑동195": "b",
        prefix + "37.4400,127.1500": "c",
    }


@pytest.mark.unit
@pytest.mark.parametrize("order", [0, 1])
def test_same_key_parks_far_apart_are_split_by_address(order: int) -> None:
    """같은 관리번호·이름인데 500 m보다 멀면 다른 공원이다(2026-11-30 실측: 성남 탑골공원 1.4
    km)."""
    north = _Park(
        manage_no="41135-00006",
        park_nm="탑골공원",
        lnmadr="경기도 성남시 분당구 야탑동 195",
        latitude=37.406570,
        longitude=127.151696,
    )
    south = replace(
        north, lnmadr="경기도 성남시 분당구 야탑동 521", latitude=37.408174, longitude=127.136310
    )
    rows = [north, south] if order == 0 else [south, north]
    selection = select_city_park_rows(rows)
    assert selection.split_keys == 1
    assert sorted(key for _row, key in selection.rows) == [
        "41135-00006::탑골공원::경기도성남시분당구야탑동195",
        "41135-00006::탑골공원::경기도성남시분당구야탑동521",
    ]
    near = replace(north, lnmadr="경기도 성남시 분당구 야탑동 196", latitude=37.40660)
    assert len(select_city_park_rows([north, near]).rows) == 1  # 가까우면 같은 공원(한 행)


@pytest.mark.unit
def test_city_park_key_without_manage_no_uses_address_then_coord() -> None:
    assert (
        city_park_natural_key(None, "희망 공원", None, "서울특별시 중구 회현동 1")
        == "희망공원::서울특별시중구회현동1"
    )
    coord = Coordinate(lon=Decimal("127.0"), lat=Decimal("37.5"))
    assert city_park_natural_key("", "공원", None, None, coord=coord) == "공원::37.5000,127.0000"


@pytest.mark.unit
def test_city_park_invalid_coord_falls_back_to_address_geocode() -> None:
    # 2026-11-29 원천 1행: 경도 137.2(한국 밖 오타).
    row = replace(_HYOCHANG, latitude=36.374204, longitude=137.202661)
    asked: list[Address] = []

    async def _geocode(address: Address) -> Coordinate | None:
        asked.append(address)
        return Coordinate(lon=Decimal("126.96"), lat=Decimal("37.54"))

    bundle = city_parks_to_bundles([row], fetched_at=_now(), address_geocoder=_geocode)[0]
    assert asked
    assert bundle.feature.coord == Coordinate(lon=Decimal("126.96"), lat=Decimal("37.54"))
    assert _info(bundle)["coord_source"] == "geocode"
    # 원천 좌표는 raw에 그대로 남는다.
    assert bundle.source_record.raw_data["longitude"] == "137.202661"


def _gijang(name: str, jibun: str, manage: str) -> _Park:
    """기장군 정관읍 — 지번이 다른 공원 다섯이 한 좌표를 나눠 쓴다(2026-11-30 실측)."""
    return _Park(
        manage_no=manage,
        park_nm=name,
        lnmadr=f"부산광역시 기장군 정관읍 모전리 {jibun}",
        latitude=35.3368852,
        longitude=129.1613769,
    )


_SHARED = [
    _gijang("죽향공원", "756", "26710-00101"),
    _gijang("솔마루공원", "726", "26710-00102"),
    _gijang("솔빛공원", "674", "26710-00103"),
]


@pytest.mark.unit
def test_shared_representative_coordinate_is_geocoded_by_address() -> None:
    asked: list[str | None] = []

    async def _geocode(address: Address) -> Coordinate | None:
        asked.append(address.legal)
        return Coordinate(lon=Decimal("129.16") + Decimal(len(asked)) / 1000, lat=Decimal("35.33"))

    selection = select_city_park_rows(_SHARED)
    assert selection.shared_coordinate_rows == 3
    bundles = city_parks_to_bundles(_SHARED, fetched_at=_now(), address_geocoder=_geocode)
    assert len(asked) == 3
    assert {_info(b)["coord_source"] for b in bundles} == {"geocode_shared_source"}
    assert len({b.feature.coord for b in bundles}) == 3  # 대표점 하나가 아니라 공원마다 주소 좌표
    assert all(b.feature.coord_precision_digits == 6 for b in bundles)


@pytest.mark.unit
def test_shared_coordinate_without_geocode_keeps_point_with_low_precision() -> None:
    bundles = city_parks_to_bundles(_SHARED, fetched_at=_now())
    assert {_info(b)["coord_source"] for b in bundles} == {"shared_source"}
    assert {b.feature.coord_precision_digits for b in bundles} == {3}
    assert {b.feature.coord for b in bundles} == {
        Coordinate(lon=Decimal("129.1613769"), lat=Decimal("35.3368852"))
    }


@pytest.mark.unit
def test_two_rows_sharing_a_point_are_not_a_representative_point() -> None:
    bundles = city_parks_to_bundles(_SHARED[:2], fetched_at=_now())
    assert all("coord_source" not in _info(b) for b in bundles)
    assert {b.feature.coord_precision_digits for b in bundles} == {6}


@pytest.mark.unit
def test_zero_park_area_is_unknown() -> None:
    bundle = city_parks_to_bundles([replace(_HYOCHANG, park_ar=0.0)], fetched_at=_now())[0]
    assert "park_ar" not in _info(bundle)
    assert bundle.source_record.raw_data["park_ar"] == 0.0  # 원문은 raw에 그대로


@pytest.mark.unit
def test_city_park_without_name_or_location_is_skipped() -> None:
    nameless = _Park(park_nm=None, latitude=37.5, longitude=127.0)
    assert city_parks_to_bundles([nameless], fetched_at=_now()) == []
    assert city_parks_to_bundles([_Park(park_nm="빈공원")], fetched_at=_now()) == []


@dataclass(frozen=True)
class _Village:
    exprn_vilage_nm: str | None
    ctprvn_nm: str | None = None
    signgu_nm: str | None = None
    exprn_se: str | None = None
    exprn_cn: str | None = None
    hold_fclty: str | None = None
    exprn_ar: float | None = None
    exprn_pic_url: str | None = None
    rdnmadr: str | None = None
    lnmadr: str | None = None
    phone_number: str | None = None
    appn_date: date | None = None
    homepage_url: str | None = None
    institution_nm: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    reference_date: date | None = None
    instt_code: str | None = None
    instt_nm: str | None = None
    raw: Any = field(default_factory=dict)
    rprsntv_nm: str | None = "개인이름"


_MUNGYEONG = _Village(
    exprn_vilage_nm="문경오미자권역마을",
    ctprvn_nm="경상북도",
    signgu_nm="문경시",
    exprn_se="만들기체험+기타(영농체험+먹거리체험)",
    exprn_cn="도예수강+오미자청만들기+오미자따기",
    rdnmadr="경상북도 문경시 동로면 노은1길 26",
    appn_date=date(2017, 10, 24),
    institution_nm="경상북도 문경시청",
    latitude=36.76980968,
    longitude=128.3167245,
    reference_date=date(2026, 9, 22),
    instt_code="B552149",
    instt_nm="한국농어촌공사",
)
_YANGGU = _Village(
    exprn_vilage_nm="양구마을어촌체험휴양마을",
    ctprvn_nm="전남광주통합특별시",
    signgu_nm="해남군",
    exprn_se="어촌생활체험+만들기체험+자연생태체험",
    exprn_cn="갯벌체험(조개잡이)+어촌체험",
    hold_fclty="갯벌체험장+해수욕장",
    rdnmadr="전남광주통합특별시 해남군 송지면 양구미길 20",
    phone_number="061-533-5088",
    appn_date=date(2013, 8, 13),
    homepage_url="https://cms.seantour.com/JN022/index.do",
    exprn_pic_url="https://www.seantour.kr/vill/x.jpg",
    institution_nm="한국어촌어항공단",
    latitude=34.32146096,
    longitude=126.5806798,
    reference_date=date(2026, 9, 8),
    instt_code="B553968",
    instt_nm="한국어촌어항공단",
)
#: 2026-11-30 공개 파일의 시험 행 — 업체명, 체험프로그램 "+테스트", 서울 종로구로 등록된 화성시
#: 주소.
_TEST_ROW = _Village(
    exprn_vilage_nm="미디어코어시스템즈",
    ctprvn_nm="서울특별시",
    signgu_nm="종로구",
    exprn_se="만들기체험+기타(영농체험+농촌생활체험)",
    exprn_cn="체험프로그램+테스트",
    rdnmadr="경기도 화성시 동탄구 동탄대로23길 93 (영천동)",
    latitude=37.21262653,
    longitude=127.0971601,
    instt_code="B552149",
    instt_nm="한국농어촌공사",
)


@pytest.mark.unit
def test_rural_village_without_raw_metadata() -> None:
    [bundle] = villages_to_bundles([replace(_YANGGU, raw=None)], fetched_at=_now())
    assert bundle.feature.name == _YANGGU.exprn_vilage_nm


@pytest.mark.unit
def test_rural_village_feature_fields() -> None:
    bundle = villages_to_bundles([_YANGGU], fetched_at=_now())[0]
    feature = bundle.feature
    assert feature.name == "양구마을어촌체험휴양마을"
    assert (
        feature.category
        == RURAL_EXPERIENCE_VILLAGE_CATEGORY
        == PlaceCategoryCode.TOURISM_ACTIVITY_RURAL_EXPERIENCE_VILLAGE.value
    )
    assert feature.marker_icon == "village"
    assert feature.marker_color == RURAL_EXPERIENCE_VILLAGE_MARKER_COLOR
    detail = feature.detail
    assert detail is not None
    assert detail.place_kind == "rural_experience_village"  # type: ignore[union-attr]
    info = _info(bundle)
    assert info["exprn_cn"] == "갯벌체험(조개잡이)+어촌체험"
    assert info["hold_fclty"] == "갯벌체험장+해수욕장"
    assert info["appn_date"] == "2013-08-13"
    # 홈페이지는 typed ``urls.homepage``다 — ``facility_info`` 평면 키가 아니다(ADR-129 방식).
    assert "homepage_url" not in info
    assert str(feature.urls.homepage) == "https://cms.seantour.com/JN022/index.do"
    # 사진 URL은 이용조건(공공누리)이 확인되지 않아 Feature에 싣지 않는다 — 원천 raw에만.
    assert "exprn_pic_url" not in info
    record = bundle.source_record
    assert record.dataset_key == DATASET_KEY_RURAL_EXPERIENCE_VILLAGES
    assert record.source_entity_type == "rural_experience_village"
    assert record.source_entity_id == "양구마을어촌체험휴양마을::해남군"
    assert record.raw_data["exprn_pic_url"] == "https://www.seantour.kr/vill/x.jpg"
    assert record.raw_data["instt_nm"] == "한국어촌어항공단"


@pytest.mark.unit
@pytest.mark.parametrize("homepage", ["www.가경주체험마을.com", "없음", "ftp://x.kr/a", ""])
def test_rural_village_non_http_homepage_is_dropped(homepage: str) -> None:
    bundle = villages_to_bundles([replace(_YANGGU, homepage_url=homepage)], fetched_at=_now())[0]
    assert bundle.feature.urls.homepage is None
    assert "homepage_url" not in _info(bundle)
    assert bundle.source_record.raw_data["homepage_url"] == homepage  # 원문은 raw에 그대로


@pytest.mark.unit
def test_rural_village_never_stores_representative_name() -> None:
    bundle = villages_to_bundles(
        [replace(_MUNGYEONG, raw={"RPRSNTV_NM": "개인이름", "EXPRN_VILAGE_NM": "문경"})],
        fetched_at=_now(),
    )[0]
    dumped = bundle.model_dump_json()
    assert "rprsntv" not in dumped.lower()
    assert "개인이름" not in dumped


@pytest.mark.unit
def test_rural_village_key_ignores_sido_rename() -> None:
    # 행정구역 통합으로 시도명이 바뀌어도(전라남도 → 전남광주통합특별시) 같은 Feature다.
    old = replace(_YANGGU, ctprvn_nm="전라남도", rdnmadr="전라남도 해남군 송지면 양구미길 20")
    [a] = villages_to_bundles([old], fetched_at=_now())
    [b] = villages_to_bundles([_YANGGU], fetched_at=_now())
    assert a.source_record.source_entity_id == b.source_record.source_entity_id


@pytest.mark.unit
def test_ambiguous_sigungu_always_carries_sido_family() -> None:
    """두 시도에 있는 시군구명(고성군·중구·북구 …)은 **행 존재와 무관하게** 늘 시도 계열을 붙인다.

    리뷰 지적: 겹칠 때만 시도를 붙이면 다른 시도에 같은 이름 마을이 생기는 순간 기존 마을의 키가
    바뀐다(은퇴·재생성).
    """
    gangwon = replace(
        _MUNGYEONG, exprn_vilage_nm="학동마을", ctprvn_nm="강원특별자치도", signgu_nm="고성군"
    )
    gyeongnam = replace(gangwon, ctprvn_nm="경상남도", latitude=35.0, longitude=128.3)
    [alone] = villages_to_bundles([gangwon], fetched_at=_now())
    both = villages_to_bundles([gangwon, gyeongnam], fetched_at=_now())
    assert alone.source_record.source_entity_id == "학동마을::고성군::강원"
    assert sorted(b.source_record.source_entity_id for b in both) == [
        "학동마을::고성군::강원",
        "학동마을::고성군::경남",
    ]
    assert alone.feature.feature_id in {b.feature.feature_id for b in both}
    # 시도 이름이 바뀌어도(강원도 → 강원특별자치도, 광주광역시 → 전남광주통합특별시) 계열은 같다.
    key = rural_experience_village_natural_key
    assert key("학동 마을", "고성군", None, None, sido_name="강원도") == "학동마을::고성군::강원"
    assert key("a", "북구", None, None, sido_name="광주광역시") == key(
        "a", "북구", None, None, sido_name="전남광주통합특별시"
    )
    assert key("a", "문경시", None, None, sido_name="경상북도") == "a::문경시"


@pytest.mark.unit
def test_sejong_placeholder_sigungu_is_normalized() -> None:
    """세종 3행은 시군구가 ``없음``이다 — 시군구 없는 시도는 계열(``세종``)을 지역으로 쓴다."""
    sejong = replace(
        _MUNGYEONG,
        exprn_vilage_nm="아람달마을",
        ctprvn_nm="세종특별자치시",
        signgu_nm="없음",
        rdnmadr="세종특별자치시 전동면 운주산로 606 (청송리, 동림권역체험관)",
    )
    [bundle] = villages_to_bundles([sejong], fetched_at=_now())
    assert bundle.source_record.source_entity_id == "아람달마을::세종"


@pytest.mark.unit
def test_test_rows_are_filtered_by_rule() -> None:
    assert standard_test_row_reason("미디어코어시스템즈") == "company_name"
    assert standard_test_row_reason("평범한마을", "체험프로그램+테스트") == "test_marker"
    assert standard_test_row_reason("(주)어느회사") == "company_name"
    assert standard_test_row_reason("문경오미자권역마을", "도예수강+오미자따기") is None
    assert standard_test_row_reason("시스템공원앞마을") is None  # 업종 접미사는 이름 끝만
    selection = select_rural_experience_village_rows([_MUNGYEONG, _TEST_ROW])
    assert selection.test_rows == 1
    assert selection.test_row_names == ("미디어코어시스템즈",)
    assert [row for row, _key in selection.rows] == [_MUNGYEONG]
    bundles = villages_to_bundles([_MUNGYEONG, _TEST_ROW], fetched_at=_now())
    names = [b.feature.name for b in bundles]
    assert names == ["문경오미자권역마을"]
    assert select_city_park_rows([replace(_HYOCHANG, park_nm="테스트공원")]).test_rows == 1


@pytest.mark.unit
def test_zero_village_area_is_unknown() -> None:
    bundle = villages_to_bundles([replace(_MUNGYEONG, exprn_ar=0.0)], fetched_at=_now())[0]
    assert "exprn_ar" not in _info(bundle)


@pytest.mark.unit
def test_rural_village_exact_duplicates_keep_one_row() -> None:
    twin = replace(_MUNGYEONG, phone_number="054-000-0000")
    bundles = villages_to_bundles([_MUNGYEONG, twin, _MUNGYEONG], fetched_at=_now())
    assert len(bundles) == 1
    again = villages_to_bundles([twin, _MUNGYEONG], fetched_at=_now())
    assert again[0].source_record.raw_payload_hash == bundles[0].source_record.raw_payload_hash
