"""원천 좌표 결측 → 주소 정지오코딩 fallback(#1459 §4).

운영 2026-11-09: 축제 240·주차장 735·국가유산 place 1,338건이 주소(번지까지)를 갖고도 좌표 없이
적재됐다(asset이 reverse만 넘겼다). 그 축제 원천(표준데이터)은 2026-11-10 퇴역했다 — TourAPI
축제는 원천 좌표가 늘 있다(실측 879/879). 행정구역까지인 주소(국가유산 행사 "경상남도 밀양시",
MCST 클래스 "서울특별시 강서구 화곡6동")는 대표점이라 쓰지 않는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from kortravelmap.dto import Address, Coordinate
from kortravelmap.geocoding import (
    GeoCallStats,
    address_has_location_number,
    cached_address_geocoder,
    geocode_missing_coordinate,
    kor_travel_geo_reverse_geocoder,
)
from kortravelmap.providers.krheritage import heritage_items_to_bundles
from kortravelmap.providers.standard_data import parking_lots_to_bundles

pytestmark = pytest.mark.unit

_FETCHED = datetime(2026, 11, 9, 9, 0, tzinfo=timezone(timedelta(hours=9)))
_POINT = Coordinate(lon=Decimal("128.6826"), lat=Decimal("37.6710"))


class _Geocoder:
    def __init__(self, answer: Coordinate | None = _POINT) -> None:
        self.calls: list[Address] = []
        self.answer = answer

    async def __call__(self, address: Address) -> Coordinate | None:
        self.calls.append(address)
        return self.answer


class _Reverse:
    def __init__(self) -> None:
        self.calls: list[Coordinate] = []

    async def __call__(self, coord: Coordinate) -> Address | None:
        self.calls.append(coord)
        return Address(bjd_code="5176025021", sigungu_code="51760", sido_code="51")


@pytest.mark.parametrize(
    ("road", "legal", "expected"),
    [
        ("강원특별자치도 평창군 대관령면 대관령로 135-9", None, True),
        (None, "전남광주통합특별시 신안군 안좌면 소곡리 599-4번지", True),
        (None, "경북 경주시 진현동 15번지 불국사", True),
        ("인천광역시 남동구 아암대로 1454 해오름광장", None, True),
        (None, "경상남도 밀양시", False),
        (None, "서울특별시 강서구 화곡6동", False),
        (None, "서울특별시 중구 을지로3가", False),
        (None, "서울특별시 중구 을지로 3가", False),
        (None, "서울특별시 강서구 화곡 1동", False),
        ("서울특별시 종로구 세종대로23길", None, False),
        ("서울특별시 종로구 사직로 161", None, True),
        (None, "제주특별자치도 서귀포시 안덕면 사계리 산51", True),
        ("서울특별시 중구 세종대로 110 1층", None, True),
        ("(30024)세종특별자치시 조치원읍 새내12길 16", None, True),
        (None, None, False),
        ("", "", False),
    ],
)
def test_address_has_location_number(road: str | None, legal: str | None, expected: bool) -> None:
    assert address_has_location_number(Address(road=road, legal=legal)) is expected


async def test_geocode_missing_coordinate_keeps_source_coordinate() -> None:
    geocoder = _Geocoder()
    source = Coordinate(lon=Decimal("127"), lat=Decimal("37"))
    address = Address(road="서울특별시 종로구 세종대로 1")
    assert await geocode_missing_coordinate(source, address, geocoder) == source
    assert geocoder.calls == []


async def test_geocode_missing_coordinate_skips_coarse_address_and_missing_geocoder() -> None:
    geocoder = _Geocoder()
    coarse = Address(legal="경상남도 밀양시")
    assert await geocode_missing_coordinate(None, coarse, geocoder) is None
    assert geocoder.calls == []
    assert await geocode_missing_coordinate(None, Address(road="세종대로 1"), None) is None


async def test_cached_address_geocoder_remembers_answers_and_misses() -> None:
    inner = _Geocoder(answer=None)
    cached = cached_address_geocoder(inner)
    address = Address(road="서울특별시 종로구 세종대로 1", legal="서울특별시 종로구 세종로 1-1")
    assert await cached(address) is None
    assert await cached(address) is None
    assert len(inner.calls) == 1
    assert await cached(Address()) is None
    assert len(inner.calls) == 1


class _GeoClient:
    """``KorTravelGeoRestClient``의 ``geocode``만 흉내 — 도로명은 못 찾고 지번은 찾는다."""

    _stats = None

    def __init__(self) -> None:
        self.queries: list[tuple[str, str]] = []

    async def geocode(self, query: str, *, type_: str = "road", fallback: str = "none") -> Any:
        self.queries.append((query, type_))
        if type_ == "road":
            return SimpleNamespace(status="NOT_FOUND", candidates=())
        candidate = SimpleNamespace(
            confidence=0.9, point=SimpleNamespace(lon=126.9, lat=37.5), address=None, region=None
        )
        return SimpleNamespace(status="OK", candidates=(candidate,))


async def test_geo_reverse_geocoder_geocodes_address_road_then_parcel() -> None:
    client = _GeoClient()
    geocoder = kor_travel_geo_reverse_geocoder(client)  # type: ignore[arg-type]
    coord = await geocoder.geocode_address(  # type: ignore[attr-defined]
        Address(road="서울 어딘가로 1", legal="서울 어딘가동 1-1")
    )
    assert coord == Coordinate(lon=Decimal("126.9"), lat=Decimal("37.5"))
    assert client.queries == [("서울 어딘가로 1", "road"), ("서울 어딘가동 1-1", "parcel")]


def _parking(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "prkplce_no": "345-2-000145",
        "prkplce_nm": "퍼플교주차장1",
        "prkplce_se": "공영",
        "rdnmadr": None,
        "lnmadr": "전남광주통합특별시 신안군 안좌면 소곡리 599-4번지",
        "prkcmprt": 40,
        "oper_day": None,
        "weekday_oper_open_hhmm": None,
        "weekday_oper_colse_hhmm": None,
        "sat_oper_oper_open_hhmm": None,
        "sat_oper_close_hhmm": None,
        "holiday_oper_open_hhmm": None,
        "holiday_close_open_hhmm": None,
        "parkingchrge_info": "무료",
        "latitude": None,
        "longitude": None,
        "phone_number": None,
        "instt_code": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


async def test_parking_without_coordinate_is_geocoded_from_parcel_address() -> None:
    geocoder = _Geocoder()
    [bundle] = await parking_lots_to_bundles(
        [_parking()], fetched_at=_FETCHED, address_geocoder=geocoder
    )
    assert bundle.feature.coord == _POINT
    assert geocoder.calls[0].legal == "전남광주통합특별시 신안군 안좌면 소곡리 599-4번지"


def _heritage(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "key": SimpleNamespace(
            ccba_kdcd="11", ccba_asno="0000260000000", ccba_ctcd="37", natural_key="11-26-37"
        ),
        "name_ko": "경주 불국사 금동비로자나불좌상",
        "category": "국보",
        "region": "경상북도",
        "sigungu": "경주시",
        "longitude": "0.0",
        "latitude": "0.0",
        "location_text": "경북 경주시 진현동 15번지 불국사",
        "designated_at": "19621220",
        "owner": "불국사",
        "image_url": None,
        "geom_wkt": None,
        "boundary_source": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


async def test_heritage_place_with_zero_coordinate_is_geocoded() -> None:
    geocoder = _Geocoder()
    [bundle] = await heritage_items_to_bundles(
        [_heritage()], fetched_at=_FETCHED, address_geocoder=geocoder
    )
    assert bundle.feature.coord == _POINT
    assert geocoder.calls[0].legal == "경북 경주시 진현동 15번지 불국사"


async def test_heritage_place_with_region_only_location_stays_unplaced() -> None:
    geocoder = _Geocoder()
    [bundle] = await heritage_items_to_bundles(
        [_heritage(location_text="경상남도 밀양시")], fetched_at=_FETCHED, address_geocoder=geocoder
    )
    assert bundle.feature.coord is None
    assert geocoder.calls == []


class _GridOnlyClient(_GeoClient):
    """국가지점번호 격자(0.72) 답만 준다 — 핀으로 쓰지 않는다."""

    async def geocode(self, query: str, *, type_: str = "road", fallback: str = "none") -> Any:
        self.queries.append((query, type_))
        candidate = SimpleNamespace(
            confidence=0.72, point=SimpleNamespace(lon=126.9, lat=37.5), address=None, region=None
        )
        return SimpleNamespace(status="OK", candidates=(candidate,))


async def test_geo_reverse_geocoder_rejects_coarse_geocode_answers() -> None:
    client = _GridOnlyClient()
    geocoder = kor_travel_geo_reverse_geocoder(client)  # type: ignore[arg-type]
    coord = await geocoder.geocode_address(  # type: ignore[attr-defined]
        Address(road="서울 어딘가로 1")
    )
    assert coord is None


async def test_heritage_place_in_north_korea_is_not_geocoded() -> None:
    geocoder, reverse = _Geocoder(), _Reverse()
    [bundle] = await heritage_items_to_bundles(
        [_heritage(region="기타 전국", location_text="기타 전국평남 평양시 경상리 13-1")],
        fetched_at=_FETCHED,
        address_geocoder=geocoder,
        reverse_geocoder=reverse,
    )
    assert bundle.feature.coord is None
    assert bundle.feature.address.bjd_code is None
    assert bundle.feature.address.legal == "기타 전국평남 평양시 경상리 13-1"
    assert geocoder.calls == []
    assert reverse.calls == []


@pytest.mark.parametrize(
    ("answered", "used"), [("경상북도", True), ("서울특별시", False), (None, True)]
)
async def test_geocoded_point_must_be_in_the_sido_of_the_address(
    answered: str | None, used: bool
) -> None:
    stats = GeoCallStats()

    class _Client(_GeoClient):
        _stats = stats

        async def geocode(self, query: str, *, type_: str = "road", fallback: str = "none") -> Any:
            stats.record("geocode", failed=False)
            candidate = SimpleNamespace(
                confidence=1.0,
                point=SimpleNamespace(lon=126.9, lat=37.5),
                address=None,
                region=SimpleNamespace(sido=answered, sig_cd=None, bjd_cd=None),
            )
            return SimpleNamespace(status="OK", candidates=(candidate,))

    geocoder = kor_travel_geo_reverse_geocoder(_Client())  # type: ignore[arg-type]
    coord = await geocoder.geocode_address(  # type: ignore[attr-defined]
        Address(road="경북 경주시 불국로 1", legal="경북 경주시 진현동 15")
    )
    assert (coord is not None) is used
    # 도로명과 지번을 모두 버려도 주소 하나로 센다.
    assert stats.as_metadata()["geo_sido_conflicts"] == (0 if used else 1)
    assert f"시도 다름={0 if used else 1}" in stats.summary()
