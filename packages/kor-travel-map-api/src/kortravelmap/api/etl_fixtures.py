"""``kortravelmap.api.etl_fixtures`` — ETL preview용 fixture sample.

본 모듈은 canonical ``POST /ops/datasets/{provider_dataset_id}/preview``가 사용하는
fixture를 모은다. 실 provider client 없이 본 lib ``providers/*`` 변환 함수의
동작을 확인할 수 있다.

설계 메모
--------
- fixture는 dataclass로 정의 — provider Protocol을 만족하는 가벼운 typed
  model.
- registry는 `(provider, dataset_key)` 튜플 → `(variant, build_fixture,
  convert)` 매핑. 신규 변환 함수가 들어오면 본 registry에 1행 추가.
- 제품 API의 preview는 fixture-only이며 외부 provider 호출 budget은 0이다.
- weather kind dataset(KMA·AirKorea·휴게소 기상·산악기상·산불위험)과 KMA 특보 notice
  fixture는 ADR-105로 제거했다. 산사태·교통 notice fixture는 남는다.

ADR 참조
--------
- ADR-064 — 데이터셋 상태·fixture preview는 ``/ops/datasets``로 수렴.
- ADR-006 — provider wrapper 금지. 본 모듈은 본 lib 변환 함수만 호출.
- ADR-019 — KST aware datetime.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Final

from kortravelmap.providers.khoa import beaches_to_bundles
from kortravelmap.providers.kor_travel_transport import (
    DATASET_KEY_AIRPORTS,
    DATASET_KEY_FERRY_PORTS,
    DATASET_KEY_FUEL_STATIONS,
    DATASET_KEY_RAIL_STATIONS,
    DATASET_KEY_REST_AREAS,
    KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
    parse_ferry_port,
    parse_fuel_station,
    parse_rail_station,
    parse_rest_area,
)
from kortravelmap.providers.krairport import airports_to_bundles
from kortravelmap.providers.krex import (
    rest_areas_to_bundles,
)
from kortravelmap.providers.krforest import (
    arboretums_to_bundles,
    dulle_trails_to_bundles,
    mountain_trail_courses_to_bundles,
    recreation_forests_to_bundles,
)
from kortravelmap.providers.krforest_safety import (
    landslide_forecast_issues_to_bundles,
)
from kortravelmap.providers.mcst import (
    file_rows_to_bundles,
)
from kortravelmap.providers.opinet import (
    stations_to_bundles,
)
from kortravelmap.providers.standard_data import (
    city_parks_to_bundles,
    museums_to_bundles,
    parking_lots_to_bundles,
    rural_experience_villages_to_bundles,
    tourist_attractions_to_bundles,
    traditional_markets_to_bundles,
)
from kortravelmap.providers.tourapi_durunubi import (
    DurunubiCourseRecord,
    durunubi_courses_to_bundles,
)
from kortravelmap.providers.tourapi_gocamping import gocamping_sites_to_bundles
from kortravelmap.providers.transport_reference_places import (
    ferry_ports_to_bundles,
    rail_stations_to_bundles,
)
from kortravelmap.providers.visitkorea import tourapi_festivals_to_bundles
from kortravelmap.providers.visitkorea_attractions import tourapi_attractions_to_bundles

__all__ = [
    "EtlFixtureEntry",
    "FIXTURE_REGISTRY",
    "run_fixture_preview",
]


KST = timezone(timedelta(hours=9))


def _now() -> datetime:
    """fixture 적재 시점 — 본 lib 호출자가 보통 `kst_now()` 전달, 본 모듈은
    deterministic용 fixed timestamp."""
    return datetime(2026, 5, 28, 4, 30, tzinfo=KST)


# ── TourAPI 축제 fixture (유일한 축제 원천, 2026-11-10) ─────────────────


@dataclass(frozen=True)
class _TourApiFestival:
    """`VisitKoreaFestivalItem` Protocol 준수 (provider `TourItem`)."""

    content_id: str | None
    content_type_id: str | None
    title: str | None
    addr1: str | None
    addr2: str | None
    zipcode: str | None
    tel: str | None
    first_image: str | None
    first_image2: str | None
    map_x: float | None
    map_y: float | None
    lcls_systm1: str | None
    lcls_systm2: str | None
    lcls_systm3: str | None
    l_dong_regn_cd: str | None
    l_dong_signgu_cd: str | None
    created_time: datetime | None
    modified_time: datetime | None
    copyright_division_code: str | None
    event_start_date: str | None
    event_end_date: str | None
    overview: str | None
    homepage: str | None


def _tourapi_festival_fixture() -> Sequence[_TourApiFestival]:
    return [
        _TourApiFestival(
            content_id="588175",
            content_type_id="15",
            title="포항국제불빛축제",
            addr1="경상북도 포항시 북구 두호동 685-1",
            addr2="영일대해수욕장 일원",
            zipcode=None,
            tel="054-270-5114",
            first_image=None,
            first_image2=None,
            map_x=129.3655,
            map_y=36.0567,
            lcls_systm1="EV",
            lcls_systm2="EV01",
            lcls_systm3="EV010200",
            l_dong_regn_cd="47",
            l_dong_signgu_cd="113",
            created_time=None,
            modified_time=datetime(2026, 10, 30, 11, 2, tzinfo=KST),
            copyright_division_code="Type3",
            event_start_date="20261119",
            event_end_date="20261121",
            overview="포항의 밤바다를 수놓는 불빛축제 (fixture demo).",
            homepage=None,
        ),
    ]


async def _convert_tourapi_festivals(items: Sequence[Any]) -> list[Any]:
    bundles = await tourapi_festivals_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


# ── kor-travel-transport 주유소·휴게소 fixture (ADR-106) ─────────────────
#
# 유가·돌발 preview는 ADR-114 결정 7(migration 419)로 그 dataset과 함께 퇴역했다.
#
# 아래 fixture는 transport export JSON 모양 그대로이고 실 파서(``kor_travel_transport``)를
# 지난다 — preview가 실제 계약과 갈라지지 않게 한다.


def _transport_fuel_station_json(
    uni_id: str,
    name: str,
    brand: str,
    address: str,
    lon: float,
    lat: float,
    prices: dict[str, int | None],
) -> dict[str, Any]:
    observed = "2026-05-28T03:00:00Z"
    return {
        "natural_key": uni_id,
        "source": "opinet_browser",
        "name": name,
        "brand_code": brand,
        "brand_name": None,
        "phone": "02-1234-5678",
        "address": address,
        "longitude": lon,
        "latitude": lat,
        "is_self": True,
        "is_24h": False,
        "has_carwash": True,
        "has_maintenance": False,
        "has_cvs": False,
        "first_seen_at": observed,
        "last_seen_at": observed,
        "prices": [
            {"product_code": code, "price": price, "provider_updated_at": observed,
             "observed_at": observed, "collected_at": observed}
            for code, price in prices.items()
        ],
        "raw": {"UNI_ID": uni_id, "OS_NM": name},
    }


def _transport_fuel_stations_fixture() -> Sequence[Any]:
    return [
        parse_fuel_station(_transport_fuel_station_json(
            "A0000001", "SK주유소 강남점", "SKE", "서울특별시 강남구 테헤란로 100",
            127.0376, 37.4979, {"B027": 1820, "D047": 1650, "K015": None},
        )),
        parse_fuel_station(_transport_fuel_station_json(
            "A0000002", "GS칼텍스 부산점", "GSC", "부산광역시 해운대구 해운대로 200",
            129.1604, 35.1587, {"B027": 1790, "C004": 1100},
        )),
    ]


async def _convert_transport_fuel_stations(items: Sequence[Any]) -> list[Any]:
    bundles = await stations_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


def _transport_rest_areas_fixture() -> Sequence[Any]:
    return [
        parse_rest_area({
            "natural_key": "서산휴게소::서해안고속도로::부산방향", "source": "krex_rest_area",
            "name": "서산휴게소", "route_name": "서해안고속도로", "direction": "부산방향",
            "latitude": 36.78, "longitude": 126.65, "phone_number": "041-1234-5678",
            "has_gas_station": True, "has_lpg_station": False, "has_ev_charger": True,
            "raw": {"restAreaNm": "서산휴게소"},
        }),
        parse_rest_area({
            "natural_key": "경주휴게소::경부고속도로::서울방향", "source": "krex_rest_area",
            "name": "경주휴게소", "route_name": "경부고속도로", "direction": "서울방향",
            "latitude": 35.84, "longitude": 129.22, "phone_number": "054-7491234",
            "raw": {"restAreaNm": "경주휴게소"},
        }),
    ]


async def _convert_transport_rest_areas(items: Sequence[Any]) -> list[Any]:
    bundles = await rest_areas_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


def _transport_rail_stations_fixture() -> Sequence[Any]:
    # 서울역 두 노선 행은 한 Feature로 묶인다(ADR-120) — preview에서 묶음 규칙이 보인다.
    return [
        parse_rail_station({
            "natural_key": "서울교통공사|1호선|133|서울역", "source": "kric_file",
            "name": "서울역", "operator_name": "서울교통공사", "line_name": "1호선",
            "station_number": "133", "latitude": 37.5546, "longitude": 126.9706,
            "operator_code": None, "line_code": None, "station_code": None,
            "code_station_name": None, "code_collected_at": None, "code_active": False,
            "mapping_method": None, "mapping_revision": "r1", "admin": None,
        }),
        parse_rail_station({
            "natural_key": "한국철도공사|경의중앙선|P313|서울역", "source": "kric_file",
            "name": "서울역", "operator_name": "한국철도공사", "line_name": "경의중앙선",
            "station_number": "P313", "latitude": 37.5572, "longitude": 126.9696,
            "operator_code": None, "line_code": None, "station_code": None,
            "code_station_name": None, "code_collected_at": None, "code_active": False,
            "mapping_method": None, "mapping_revision": "r1", "admin": None,
        }),
    ]


async def _convert_transport_rail_stations(items: Sequence[Any]) -> list[Any]:
    bundles = await rail_stations_to_bundles(list(items), fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


def _transport_ferry_ports_fixture() -> Sequence[Any]:
    return [
        parse_ferry_port({
            "natural_key": "datagokr_maritime:INC", "source": "datagokr_maritime",
            "port_id": "INC", "name": "인천항", "latitude": 37.4517, "longitude": 126.5996,
            "location_source": "komsa", "location_point_count": 1,
            "manual_location_revision": None, "admin": None,
        }),
    ]


async def _convert_transport_ferry_ports(items: Sequence[Any]) -> list[Any]:
    bundles = await ferry_ports_to_bundles(list(items), fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _RecreationForest:
    """`RecreationForestItem` Protocol 준수 (provider datagokr `PublicRecreationForest` 정합)."""

    rcrfrst_nm: str | None
    ctprvn_nm: str | None
    rcrfrst_type: str | None
    rdnmadr: str | None
    telephone_number: str | None
    homepage_url: str | None
    latitude: float | None
    longitude: float | None
    instt_code: str | None
    aceptnc_co: int | None = None
    admfee: str | None = None
    stayng_posbl_yn: str | None = None
    main_fclty_nm: str | None = None
    reference_date: date | None = None
    raw: Any = None


def _krforest_recreation_forests_fixture() -> Sequence[_RecreationForest]:
    return [
        _RecreationForest(
            rcrfrst_nm="유명산자연휴양림",
            ctprvn_nm="경기도",
            rcrfrst_type="국유림",
            rdnmadr="경기도 가평군 설악면 유명산길 79-53",
            telephone_number="031-589-5487",
            homepage_url="https://www.foresttrip.go.kr",
            latitude=37.6042,
            longitude=127.4831,
            instt_code="1400000",
        ),
        _RecreationForest(
            rcrfrst_nm="대관령자연휴양림",
            ctprvn_nm="강원특별자치도",
            rcrfrst_type="국유림",
            rdnmadr="강원특별자치도 강릉시 성산면 대관령옛길 999",
            telephone_number="033-641-9990",
            homepage_url=None,
            latitude=37.6810,
            longitude=128.7510,
            instt_code="1400000",
        ),
    ]


async def _convert_krforest_recreation_forests(items: Sequence[Any]) -> list[Any]:
    bundles = await recreation_forests_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _Arboretum:
    """`ForestSpatialItem` Protocol 준수 (provider `ForestSpatialPoint` 정합)."""

    name: str | None
    category: str | None
    address: str | None
    phone_number: str | None
    homepage_url: str | None
    latitude: float | None
    longitude: float | None
    region_code: str | None
    region_name: str | None
    raw: Any = None


def _krforest_arboretums_fixture() -> Sequence[_Arboretum]:
    return [
        _Arboretum(
            name="국립세종수목원",
            category="국립수목원",
            address="세종특별자치시 수목원로 136",
            phone_number="044-251-0001",
            homepage_url="https://www.sjna.or.kr",
            latitude=36.4978,
            longitude=127.2895,
            region_code="36110",
            region_name="세종특별자치시",
        ),
    ]


async def _convert_krforest_arboretums(items: Sequence[Any]) -> list[Any]:
    bundles = await arboretums_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _ForestTrail:
    """`ForestTrailItem` Protocol 준수 (C05A 공간 feature fixture)."""

    name: str | None
    source_id: str | None
    source_file: str | None
    layer_name: str | None
    geometry_type: str | None
    geometry: dict[str, Any] | None
    bbox: tuple[float, float, float, float] | None
    raw: Any = None


def _krforest_mountain_trails_fixture() -> Sequence[_ForestTrail]:
    return [
        _ForestTrail(
            name="북악산 등산로 1구간",
            source_id="mountain/111100101.zip/PMNTN.shp:keys:segment-1",
            source_file="mountain/111100101.zip/PMNTN.shp",
            layer_name="PMNTN",
            geometry_type="LineString",
            geometry={
                "type": "LineString",
                "coordinates": [[126.981, 37.592], [126.989, 37.598]],
            },
            bbox=(126.981, 37.592, 126.989, 37.598),
            raw={
                "MNTN_CODE": "111100101",
                "MNTN_NM": "북악산",
                "PMNTN_NM": "부암동구간",
                "PMNTN_SN": 1,
                "PMNTN_LT": 0.96,
                "PMNTN_UPPL": 17,
                "PMNTN_GODN": 12,
                "PMNTN_DFFL": "쉬움",
            },
        ),
        _ForestTrail(
            name="북악산 등산로 2구간",
            source_id="mountain/111100101.zip/PMNTN.shp:keys:segment-2",
            source_file="mountain/111100101.zip/PMNTN.shp",
            layer_name="PMNTN",
            geometry_type="LineString",
            geometry={
                "type": "LineString",
                "coordinates": [[126.989, 37.598], [126.997, 37.601]],
            },
            bbox=(126.989, 37.598, 126.997, 37.601),
            raw={
                "MNTN_CODE": "111100101",
                "MNTN_NM": "북악산",
                "PMNTN_NM": "부암동구간",
                "PMNTN_SN": 2,
                "PMNTN_LT": 0.78,
                "PMNTN_UPPL": 15,
                "PMNTN_GODN": 10,
                "PMNTN_DFFL": "중간",
            },
        ),
        _ForestTrail(
            name="빈 geometry는 제외",
            source_id="mountain/bad.shp:keys:empty",
            source_file="mountain/bad.shp",
            layer_name="bad",
            geometry_type="Point",
            geometry={"type": "Point", "coordinates": [126.99, 37.6]},
            bbox=(126.99, 37.6, 126.99, 37.6),
            raw={"MNTN_CODE": "999900001", "MNTN_NM": "잘못된 행", "PMNTN_SN": 3},
        ),
    ]


def _krforest_dulle_trails_fixture() -> Sequence[_ForestTrail]:
    return [
        _ForestTrail(
            name="지리산둘레길 1구간",
            source_id="dulle/dule.shp:keys:dulle-1",
            source_file="dulle/dule.shp",
            layer_name="dule",
            geometry_type="MultiLineString",
            geometry={
                "type": "MultiLineString",
                "coordinates":[
                    [[127.7, 35.3], [127.71, 35.31]],
                    [[127.71, 35.31], [127.72, 35.32]],
                ],
            },
            bbox=(127.7, 35.3, 127.72, 35.32),
            raw={"Name": "지리산둘레길 1구간", "ID": "dulle-1"},
        ),
        _ForestTrail(
            name="지리산둘레길 2구간",
            source_id="dulle/dule.shp:keys:dulle-2",
            source_file="dulle/dule.shp",
            layer_name="dule",
            geometry_type="LineString",
            geometry={
                "type": "LineString",
                "coordinates": [[127.72, 35.32], [127.73, 35.33]],
            },
            bbox=(127.72, 35.32, 127.73, 35.33),
            raw={"Name": "지리산둘레길 2구간", "ID": "dulle-2"},
        ),
    ]


async def _convert_krforest_mountain_trails(items: Sequence[Any]) -> list[Any]:
    # 운영 자산과 같은 변환 — 구간이 아니라 등산 코스를 싣는다(ADR-128).
    bundles = await mountain_trail_courses_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


async def _convert_krforest_dulle_trails(items: Sequence[Any]) -> list[Any]:
    bundles = await dulle_trails_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


def _tourapi_durunubi_fixture() -> Sequence[DurunubiCourseRecord]:
    """두루누비 코스 2건(걷기 비순환·자전거 순환) — 매뉴얼 필드 이름, 값은 문자열(ADR-130)."""
    return [
        DurunubiCourseRecord(
            course={
                "routeIdx": "T_ROUTE_MNG0000000001",
                "crsIdx": "T_CRS_MNG0000005116",
                "crsKorNm": "남파랑길 1코스",
                "crsDstnc": "2",
                "crsTotlRqrmHour": "40",
                "crsLevel": "2",
                "crsCycle": "비순환형",
                "brdDiv": "DNWW",
                "sigun": "부산 남구",
                "gpxpath": "https://www.durunubi.kr/fixture/T_CRS_MNG0000005116.gpx",
            },
            route={"routeIdx": "T_ROUTE_MNG0000000001", "themeNm": "남파랑길", "brdDiv": "DNWW"},
            gpx_segments=(((129.1240, 35.1009), (129.1300, 35.1050), (129.1400, 35.1100)),),
        ),
        DurunubiCourseRecord(
            course={
                "routeIdx": "T_ROUTE_MNG0000000006",
                "crsIdx": "T_CRS_MNG0000005461",
                "crsKorNm": "밀양강 자전거길",
                "crsDstnc": "3",
                "crsTotlRqrmHour": "15",
                "crsLevel": "1",
                "crsCycle": "순환형",
                "brdDiv": "DNBW",
                "sigun": "경남 밀양시",
                "gpxpath": "https://www.durunubi.kr/fixture/T_CRS_MNG0000005461.gpx",
            },
            route=None,
            gpx_segments=(
                (
                    (128.7400, 35.4900),
                    (128.7500, 35.4950),
                    (128.7450, 35.5000),
                    (128.7400, 35.4900),
                ),
            ),
        ),
    ]


async def _convert_tourapi_durunubi(items: Sequence[Any]) -> list[Any]:
    bundles = await durunubi_courses_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _LandslideIssue:
    """`LandslideForecastIssueItem` Protocol 준수 (C05D lifecycle fixture)."""

    issue_kind_code: str | None
    issue_kind_name: str | None
    issuing_institution: str | None
    status: str | None
    issued_at: datetime | None
    raw: Any = None


def _krforest_landslide_issues_fixture() -> Sequence[_LandslideIssue]:
    issued_at = _now()
    return [
        _LandslideIssue(
            issue_kind_code="1",
            issue_kind_name="산사태주의보",
            issuing_institution="강원특별자치도",
            status="발령",
            issued_at=issued_at,
            raw={"kind": "1", "status": "발령"},
        ),
        _LandslideIssue(
            issue_kind_code="1",
            issue_kind_name="산사태주의보",
            issuing_institution="강원특별자치도",
            status="해제",
            issued_at=issued_at,
            raw={"kind": "1", "status": "해제"},
        ),
    ]


async def _convert_krforest_landslide_issues(items: Sequence[Any]) -> list[Any]:
    bundles = landslide_forecast_issues_to_bundles(items, fetched_at=_now())
    return [bundle.model_dump(mode="json") for bundle in bundles]


@dataclass(frozen=True)
class _Museum:
    """`PublicMuseumArtItem` Protocol 준수 (provider `PublicMuseumArtGallery` 정합)."""

    fclty_nm: str | None
    fclty_type: str | None
    rdnmadr: str | None
    lnmadr: str | None
    latitude: float | None
    longitude: float | None
    oper_phone_number: str | None
    homepage_url: str | None
    instt_code: str | None
    fclty_info: str | None = None
    weekday_oper_open_hhmm: str | None = None
    weekday_oper_colse_hhmm: str | None = None
    holiday_oper_open_hhmm: str | None = None
    holiday_close_open_hhmm: str | None = None
    rstde_info: str | None = None
    adult_chrge: int | None = None
    yngbgs_chrge: int | None = None
    child_chrge: int | None = None
    etc_chrge_info: str | None = None
    fclty_intrcn: str | None = None
    trnsport_info: str | None = None
    reference_date: date | None = None
    raw: Any = None


def _museums_fixture() -> Sequence[_Museum]:
    return [
        _Museum(
            fclty_nm="국립중앙박물관",
            fclty_type="박물관",
            rdnmadr="서울특별시 용산구 서빙고로 137",
            lnmadr="서울특별시 용산구 용산동6가 168-6",
            latitude=37.5240,
            longitude=126.9803,
            oper_phone_number="02-2077-9000",
            homepage_url="https://www.museum.go.kr",
            instt_code="MUS-0001",
        ),
        _Museum(
            fclty_nm="국립현대미술관 서울",
            fclty_type="미술관",
            rdnmadr="서울특별시 종로구 삼청로 30",
            lnmadr=None,
            latitude=37.5790,
            longitude=126.9800,
            oper_phone_number="02-3701-9500",
            homepage_url="https://www.mmca.go.kr",
            instt_code="MUS-0002",
        ),
    ]


async def _convert_museums(items: Sequence[Any]) -> list[Any]:
    bundles = await museums_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _Tourist:
    """`PublicTouristAttractionItem` Protocol 준수 (provider `PublicTouristAttraction`)."""

    trrsrt_nm: str | None
    trrsrt_se: str | None
    rdnmadr: str | None
    lnmadr: str | None
    latitude: float | None
    longitude: float | None
    phone_number: str | None
    instt_code: str | None
    raw: Any = None
    # 지정 관광지 속성(ADR-132) — 없으면 None.
    ar: float | None = None
    cnvnnc_fclty: str | None = None
    stayng_info: str | None = None
    mvm_amsmt_fclty: str | None = None
    recrt_cltur_fclty: str | None = None
    hospitality_fclty: str | None = None
    sport_fclty: str | None = None
    appn_date: date | None = None
    aceptnc_co: int | None = None
    prkplce_co: int | None = None
    trrsrt_intrcn: str | None = None
    institution_nm: str | None = None
    reference_date: date | None = None


def _tourist_fixture() -> Sequence[_Tourist]:
    return [
        _Tourist(
            trrsrt_nm="에버랜드",
            trrsrt_se="테마파크",
            rdnmadr="경기도 용인시 처인구 포곡읍 에버랜드로 199",
            lnmadr=None,
            latitude=37.2940,
            longitude=127.2020,
            phone_number="031-320-5000",
            instt_code="TR-0001",
        ),
    ]


async def _convert_tourist(items: Sequence[Any]) -> list[Any]:
    bundles = await tourist_attractions_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _CityPark:
    """`PublicCityParkItem` Protocol 준수 (provider `PublicCityPark`)."""

    manage_no: str | None
    park_nm: str | None
    park_se: str | None
    rdnmadr: str | None
    lnmadr: str | None
    latitude: float | None
    longitude: float | None
    park_ar: float | None
    mvm_fclty: str | None
    amsmt_fclty: str | None
    cnvnnc_fclty: str | None
    cltr_fclty: str | None
    etc_fclty: str | None
    appn_ntfc_date: date | None
    institution_nm: str | None
    phone_number: str | None
    reference_date: date | None
    instt_code: str | None
    instt_nm: str | None
    raw: Any = None


def _city_park_fixture() -> Sequence[_CityPark]:
    return [
        _CityPark(
            manage_no="11170-00001",
            park_nm="효창공원",
            park_se="근린공원",
            rdnmadr="서울특별시 용산구 효창원로 177-18",
            lnmadr="서울특별시 용산구 효창동 255",
            latitude=37.544278,
            longitude=126.959255,
            park_ar=171277.0,
            mvm_fclty="배드민턴장+체력단련시설",
            amsmt_fclty="조합놀이대+그네",
            cnvnnc_fclty="화장실+음수대",
            cltr_fclty="백범기념관",
            etc_fclty=None,
            appn_ntfc_date=date(1940, 3, 12),
            institution_nm="서울특별시 용산구청",
            phone_number="02-2199-7594",
            reference_date=date(2026, 9, 22),
            instt_code="3020000",
            instt_nm="서울특별시 용산구",
        ),
    ]


async def _convert_city_parks(items: Sequence[Any]) -> list[Any]:
    bundles = await city_parks_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _RuralVillage:
    """`PublicRuralExperienceVillageItem` Protocol 준수(provider 모델과 같은 필드)."""

    exprn_vilage_nm: str | None
    ctprvn_nm: str | None
    signgu_nm: str | None
    exprn_se: str | None
    exprn_cn: str | None
    hold_fclty: str | None
    exprn_ar: float | None
    exprn_pic_url: str | None
    rdnmadr: str | None
    lnmadr: str | None
    phone_number: str | None
    appn_date: date | None
    homepage_url: str | None
    institution_nm: str | None
    latitude: float | None
    longitude: float | None
    reference_date: date | None
    instt_code: str | None
    instt_nm: str | None
    raw: Any = None


def _rural_village_fixture() -> Sequence[_RuralVillage]:
    return [
        _RuralVillage(
            exprn_vilage_nm="문경오미자권역마을",
            ctprvn_nm="경상북도",
            signgu_nm="문경시",
            exprn_se="만들기체험+기타(영농체험+먹거리체험)",
            exprn_cn="오미자청만들기+오미자따기+도예체험",
            hold_fclty=None,
            exprn_ar=None,
            exprn_pic_url=None,
            rdnmadr="경상북도 문경시 동로면 노은1길 26",
            lnmadr=None,
            phone_number=None,
            appn_date=date(2017, 10, 24),
            homepage_url=None,
            institution_nm="경상북도 문경시청",
            latitude=36.76980968,
            longitude=128.3167245,
            reference_date=date(2026, 9, 22),
            instt_code="B552149",
            instt_nm="한국농어촌공사",
        ),
    ]


async def _convert_rural_villages(items: Sequence[Any]) -> list[Any]:
    bundles = await rural_experience_villages_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _Parking:
    """`PublicParkingLotItem` Protocol 준수 (provider `PublicParkingLot`)."""

    prkplce_no: str | None
    prkplce_nm: str | None
    prkplce_se: str | None
    rdnmadr: str | None
    lnmadr: str | None
    prkcmprt: int | None
    parkingchrge_info: str | None
    latitude: float | None
    longitude: float | None
    phone_number: str | None
    instt_code: str | None
    oper_day: str | None = None
    weekday_oper_open_hhmm: str | None = None
    weekday_oper_colse_hhmm: str | None = None
    sat_oper_oper_open_hhmm: str | None = None
    sat_oper_close_hhmm: str | None = None
    holiday_oper_open_hhmm: str | None = None
    holiday_close_open_hhmm: str | None = None
    raw: Any = None


def _parking_fixture() -> Sequence[_Parking]:
    return [
        _Parking(
            prkplce_no="PK-0001",
            prkplce_nm="시청 공영주차장",
            prkplce_se="공영",
            rdnmadr="서울특별시 중구 세종대로 110",
            lnmadr=None,
            prkcmprt=120,
            parkingchrge_info="유료",
            latitude=37.5663,
            longitude=126.9779,
            phone_number="02-120",
            instt_code="PK-INSTT",
        ),
    ]


async def _convert_parking(items: Sequence[Any]) -> list[Any]:
    bundles = await parking_lots_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _TraditionalMarket:
    """`PublicTraditionalMarketItem` Protocol 준수 (provider `PublicTraditionalMarket`)."""

    mrkt_nm: str | None
    mrkt_type: str | None
    rdnmadr: str | None
    lnmadr: str | None
    mrkt_estbl_cycle: str | None
    latitude: float | None
    longitude: float | None
    stor_number: int | None
    trtmnt_prdlst: str | None
    use_gcct: str | None
    homepage_url: str | None
    pblic_toilet_yn: str | None
    prkplce_yn: str | None
    estbl_year: int | None
    phone_number: str | None
    reference_date: date | None
    instt_code: str | None
    raw: Any = None


def _traditional_market_fixture() -> Sequence[_TraditionalMarket]:
    return [
        _TraditionalMarket(
            mrkt_nm="망원시장",
            mrkt_type="상설장",
            rdnmadr="서울특별시 마포구 망원로8길 7",
            lnmadr="서울특별시 마포구 망원동 486-37",
            mrkt_estbl_cycle="매일",
            latitude=37.55715742,
            longitude=126.9059507,
            stor_number=82,
            trtmnt_prdlst="농산물+축산물+가공식품+가정용품+음식점",
            use_gcct=None,
            homepage_url=None,
            pblic_toilet_yn="Y",
            prkplce_yn="Y",
            estbl_year=2006,
            phone_number="02-335-3591",
            reference_date=date(2025, 11, 10),
            instt_code=None,
        ),
    ]


async def _convert_traditional_markets(items: Sequence[Any]) -> list[Any]:
    bundles = await traditional_markets_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _TourApiAttraction:
    """`VisitKoreaAttractionItem` Protocol 준수 (provider `TourItem`)."""

    content_id: str | None
    content_type_id: str | None
    title: str | None
    addr1: str | None
    addr2: str | None
    zipcode: str | None
    tel: str | None
    first_image: str | None
    first_image2: str | None
    map_x: float | None
    map_y: float | None
    lcls_systm1: str | None
    lcls_systm2: str | None
    lcls_systm3: str | None
    l_dong_regn_cd: str | None
    l_dong_signgu_cd: str | None
    created_time: datetime | None
    modified_time: datetime | None
    copyright_division_code: str | None
    overview: str | None
    homepage: str | None


def _tourapi_attraction_fixture() -> Sequence[_TourApiAttraction]:
    return [
        _TourApiAttraction(
            content_id="1277679",
            content_type_id="12",
            title="부산타워",
            addr1="부산광역시 중구 용두산길 37-30",
            addr2=None,
            zipcode="48946",
            tel=None,
            first_image="http://tong.visitkorea.or.kr/cms/resource/00/0000000_image2_1.jpg",
            first_image2="http://tong.visitkorea.or.kr/cms/resource/00/0000000_image3_1.jpg",
            map_x=129.0324,
            map_y=35.1011,
            lcls_systm1="VE",
            lcls_systm2="VE01",
            lcls_systm3="VE010200",
            l_dong_regn_cd="26",
            l_dong_signgu_cd="110",
            created_time=datetime(2011, 1, 5, 9, 0, tzinfo=KST),
            modified_time=datetime(2026, 3, 2, 10, 0, tzinfo=KST),
            copyright_division_code="Type1",
            overview="부산 원도심 용두산공원에 있는 120m 높이의 전망대이다.",
            homepage='<a href="https://www.visitbusan.net">https://www.visitbusan.net</a>',
        ),
    ]


async def _convert_tourapi_attractions(items: Sequence[Any]) -> list[Any]:
    bundles = await tourapi_attractions_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


def _gocamping_fixture() -> Sequence[dict[str, str]]:
    """고캠핑 ``basedList`` 원문 행(값은 문자열 — 2026-11-29 실호출 모양, 매뉴얼 표본 값)."""
    return [
        {
            "contentId": "4",
            "facltNm": "(주)디노담양힐링파크 지점",
            "lineIntro": "담양 힐링파크에서 일상 속 쌓인 스트레스를 풀어보자",
            "intro": "담양군 봉산면 기곡리에 위치한 힐링파크 담양점은 물놀이시설이 잘 갖추어졌다.",
            "manageSttus": "운영",
            "induty": "일반야영장,카라반,글램핑",
            "lctCl": "호수",
            "doNm": "전라남도",
            "sigunguNm": "담양군",
            "zipcode": "57371",
            "addr1": "전남 담양군 봉산면 탄금길 9-26",
            "addr2": "",
            "mapX": "126.9609528",
            "mapY": "35.2714369",
            "tel": "061-383-5155",
            "homepage": "https://healingpark.modoo.at/",
            "resveUrl": "https://healingpark.modoo.at/",
            "resveCl": "전화",
            "gnrlSiteCo": "2",
            "autoSiteCo": "0",
            "glampSiteCo": "22",
            "caravSiteCo": "2",
            "indvdlCaravSiteCo": "0",
            "operPdCl": "봄,여름,가을,겨울",
            "operDeCl": "평일+주말",
            "sbrsCl": "전기,무선인터넷,장작판매",
            "posblFcltyCl": "운동장,강/물놀이,농어촌체험시설",
            "animalCmgCl": "불가능",
            "firstImageUrl": "https://gocamping.or.kr/upload/camp/4/thumb/thumb_720_4548.jpg",
            "createdtime": "2022-08-01 23:17:22",
            "modifiedtime": "2022-08-01 23:17:22",
        },
    ]


async def _convert_gocamping(items: Sequence[Any]) -> list[Any]:
    bundles = await gocamping_sites_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _Beach:
    """`OceanBeachInfoItem` Protocol 준수 (provider `OceanBeachInfo`)."""

    name: str
    sido_name: str
    gugun_name: str | None
    latitude: float | None
    longitude: float | None
    beach_kind: str | None
    image_url: str | None
    beach_width_m: float | None = None
    beach_length_m: float | None = None
    link_url: str | None = None
    link_name: str | None = None
    emergency_contact: str | None = None
    raw: Any = None


def _beach_fixture() -> Sequence[_Beach]:
    return [
        _Beach(
            name="해운대해수욕장",
            sido_name="부산광역시",
            gugun_name="해운대구",
            latitude=35.1587,
            longitude=129.1604,
            beach_kind="해수욕장",
            image_url="https://example.com/haeundae.jpg",
        ),
    ]


async def _convert_beaches(items: Sequence[Any]) -> list[Any]:
    bundles = await beaches_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


@dataclass(frozen=True)
class _AirportCoordinate:
    """provider `Coordinate`(`.lat`/`.lon` float) 중첩 객체 흉내."""

    lat: float
    lon: float


@dataclass(frozen=True)
class _Airport:
    """`AirportMetadataItem` Protocol 준수 (transport ``airports`` export item 모양)."""

    code: str
    name_korean: str | None
    name_english: str
    icao_code: str | None
    municipality: str | None
    coordinate: Any


def _airport_fixture() -> Sequence[_Airport]:
    return [
        _Airport(
            code="ICN",
            name_korean="인천국제공항",
            name_english="Incheon International Airport",
            icao_code="RKSI",
            municipality="인천광역시",
            coordinate=_AirportCoordinate(lat=37.4602, lon=126.4407),
        ),
    ]


async def _convert_airports(items: Sequence[Any]) -> list[Any]:
    bundles = await airports_to_bundles(items, fetched_at=_now())
    return [b.model_dump(mode="json") for b in bundles]


# MCST 파일데이터 CSV row fixture — 방언별 대표 1개씩 (T-220 재배선, #395).
# 컬럼/값 모양은 2026-06-12 live CSV 실측 샘플 기반.


def _mcst_kcisa_common_fixture() -> Sequence[dict[str, Any]]:
    """KCISA 공통 방언 A 대표(world_restaurants_csv) — N/E 접두 COORDINATES."""
    return [
        {
            "TITLE": "데모 세계음식점",
            "ISSUEDDATE": "2022-11-30",
            "CATEGORY1": "음식점/유흥시설",
            "CATEGORY2": "남미음식",
            "CATEGORY3": "",
            "INFORMATION": "무료주차 불가|발렛주차 불가",
            "TEL": "0507-0000-0000",
            "OPERATINGTIME": "월-금 11시-21시30분",
            "ADDRESS": "(17982)경기도 평택시 팽성읍 안정순환로222번길 92",
            "COORDINATES": "N36.960756, E127.043367",
            "RNUM": "1",
        },
    ]


async def _convert_mcst_kcisa_common(items: Sequence[Any]) -> list[Any]:
    bundles = await file_rows_to_bundles(
        items, slug="world_restaurants_csv", fetched_at=_now()
    )
    return [b.model_dump(mode="json") for b in bundles]


def _mcst_cntc_resrce_fixture() -> Sequence[dict[str, Any]]:
    """CNTC_RESRCE 방언 대표(independent_bookstores_csv) — 평문 lat-lon."""
    return [
        {
            "CNTC_RESRCE_ID": "B553457-04-012",
            "CNTC_RESRCE_NO": "1",
            "TITLE": "데모 독립서점",
            "ISSUED_DATE": "2024-10-23",
            "SUBJECT_KEYWORD": "독립서점 , 일반",
            "DESCRIPTION": "평일개점마감시간 : 11:00~21:00",
            "SUB_DESCRIPTION": "큐레이션 서점",
            "ADDRESS": "(41946) 대구광역시 중구 달구벌대로447길 72-1",
            "CONTACT_POINT": "0530000000",
            "COORDINATES": "35.86561079 , 128.6083915",
            "RNUM": "1",
        },
    ]


async def _convert_mcst_cntc_resrce(items: Sequence[Any]) -> list[Any]:
    bundles = await file_rows_to_bundles(
        items, slug="independent_bookstores_csv", fetched_at=_now()
    )
    return [b.model_dump(mode="json") for b in bundles]


def _mcst_split_coord_fixture() -> Sequence[dict[str, Any]]:
    """분리좌표 방언 대표(children_bookstores_csv) — FCLTY_LA/FCLTY_LO."""
    return [
        {
            "RNUM": "1",
            "ESNTL_ID": "KCCBSPO22N000000085",
            "FCLTY_NM": "데모 아동서점",
            "LCLAS_NM": "아동서점",
            "MLSFC_NM": "아동서적",
            "ZIP_NO": "14061",
            "FCLTY_ROAD_NM_ADDR": "경기 안양시 동안구 흥안대로 460 1층",
            "FCLTY_LA": "37.39513617",
            "FCLTY_LO": "126.9760656",
            "TEL_NO": "0310000000",
            "RSTDE_GUID_CN": "일요일휴무",
        },
    ]


async def _convert_mcst_split_coord(items: Sequence[Any]) -> list[Any]:
    bundles = await file_rows_to_bundles(
        items, slug="children_bookstores_csv", fetched_at=_now()
    )
    return [b.model_dump(mode="json") for b in bundles]


# ── Registry ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class EtlFixtureEntry:
    """(provider, dataset) → (variant + fixture builder + converter) 한 row."""

    provider: str
    dataset: str
    variant: str  # "FeatureBundle" / "PriceValue"
    description: str
    build_fixture: Callable[[], Sequence[Any]]
    convert: Callable[[Sequence[Any]], Awaitable[list[Any]]]


FIXTURE_REGISTRY: Final[tuple[EtlFixtureEntry, ...]] = (
    EtlFixtureEntry(
        provider=KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
        dataset=DATASET_KEY_FUEL_STATIONS,
        variant="FeatureBundle",
        description="주유소 place Feature (transport export, ADR-106).",
        build_fixture=_transport_fuel_stations_fixture,
        convert=_convert_transport_fuel_stations,
    ),
    EtlFixtureEntry(
        provider=KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
        dataset=DATASET_KEY_REST_AREAS,
        variant="FeatureBundle",
        description="고속도로 휴게소 place Feature (transport export, ADR-106).",
        build_fixture=_transport_rest_areas_fixture,
        convert=_convert_transport_rest_areas,
    ),
    EtlFixtureEntry(
        provider=KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
        dataset=DATASET_KEY_RAIL_STATIONS,
        variant="FeatureBundle",
        description="도시·광역철도 역 place Feature (transport 기준정보 export, ADR-120).",
        build_fixture=_transport_rail_stations_fixture,
        convert=_convert_transport_rail_stations,
    ),
    EtlFixtureEntry(
        provider=KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
        dataset=DATASET_KEY_FERRY_PORTS,
        variant="FeatureBundle",
        description="여객선 항구 place Feature (transport 기준정보 export, ADR-120).",
        build_fixture=_transport_ferry_ports_fixture,
        convert=_convert_transport_ferry_ports,
    ),
    EtlFixtureEntry(
        provider="python-krforest-api",
        dataset="krforest_recreation_forests",
        variant="FeatureBundle",
        description="자연휴양림 표준데이터 → place Feature (ADR-034 8단계). T-RV-53.",
        build_fixture=_krforest_recreation_forests_fixture,
        convert=_convert_krforest_recreation_forests,
    ),
    EtlFixtureEntry(
        provider="python-krforest-api",
        dataset="krforest_arboretums",
        variant="FeatureBundle",
        description="수목원/식물원(SHP) → place Feature (ADR-034 8단계). T-RV-53.",
        build_fixture=_krforest_arboretums_fixture,
        convert=_convert_krforest_arboretums,
    ),
    EtlFixtureEntry(
        provider="python-krforest-api",
        dataset="krforest_mountain_trails",
        variant="FeatureBundle",
        description="산림청 PBD0000041 등산로 SHP → route Feature(C05A).",
        build_fixture=_krforest_mountain_trails_fixture,
        convert=_convert_krforest_mountain_trails,
    ),
    EtlFixtureEntry(
        provider="python-krforest-api",
        dataset="krforest_dulle_trails",
        variant="FeatureBundle",
        description="산림청 PBD0000031 둘레길 SHP → route Feature(C05A).",
        build_fixture=_krforest_dulle_trails_fixture,
        convert=_convert_krforest_dulle_trails,
    ),
    EtlFixtureEntry(
        provider="python-visitkorea-api",
        dataset="tourapi_durunubi_courses",
        variant="FeatureBundle",
        description="두루누비 걷기·자전거 코스(courseList + GPX) → route Feature (ADR-130).",
        build_fixture=_tourapi_durunubi_fixture,
        convert=_convert_tourapi_durunubi,
    ),
    EtlFixtureEntry(
        provider="python-krforest-api",
        dataset="krforest_landslide_forecast_issues",
        variant="FeatureBundle",
        description="산림청 15074798 산사태 예보발령·해제 → notice Feature(C05D).",
        build_fixture=_krforest_landslide_issues_fixture,
        convert=_convert_krforest_landslide_issues,
    ),
    EtlFixtureEntry(
        provider="data.go.kr-standard",
        dataset="datagokr_museums",
        variant="FeatureBundle",
        description="전국박물관미술관표준데이터 → place Feature (ADR-034 9단계). T-RV-54.",
        build_fixture=_museums_fixture,
        convert=_convert_museums,
    ),
    EtlFixtureEntry(
        provider="data.go.kr-standard",
        dataset="datagokr_tourist_attractions",
        variant="FeatureBundle",
        description="전국관광지표준데이터 → place Feature (ADR-034 보조). T-RV-55.",
        build_fixture=_tourist_fixture,
        convert=_convert_tourist,
    ),
    EtlFixtureEntry(
        provider="data.go.kr-standard",
        dataset="datagokr_parking_lots",
        variant="FeatureBundle",
        description="전국주차장표준데이터 → place Feature (ADR-034 보조). T-RV-55.",
        build_fixture=_parking_fixture,
        convert=_convert_parking,
    ),
    EtlFixtureEntry(
        provider="data.go.kr-standard",
        dataset="datagokr_traditional_markets",
        variant="FeatureBundle",
        description="전국전통시장표준데이터 → 전통시장 place Feature (#1459).",
        build_fixture=_traditional_market_fixture,
        convert=_convert_traditional_markets,
    ),
    EtlFixtureEntry(
        provider="data.go.kr-standard",
        dataset="datagokr_city_parks",
        variant="FeatureBundle",
        description="전국도시공원정보표준데이터 → 공원 place Feature (ADR-132).",
        build_fixture=_city_park_fixture,
        convert=_convert_city_parks,
    ),
    EtlFixtureEntry(
        provider="data.go.kr-standard",
        dataset="datagokr_rural_experience_villages",
        variant="FeatureBundle",
        description="전국농어촌체험휴양마을표준데이터 → 체험마을 place Feature (ADR-132).",
        build_fixture=_rural_village_fixture,
        convert=_convert_rural_villages,
    ),
    EtlFixtureEntry(
        provider="python-visitkorea-api",
        dataset="visitkorea_tourist_attractions",
        variant="FeatureBundle",
        description="TourAPI 관광지·문화시설·레포츠(12·14·28) → place Feature (#1459).",
        build_fixture=_tourapi_attraction_fixture,
        convert=_convert_tourapi_attractions,
    ),
    EtlFixtureEntry(
        provider="python-visitkorea-api",
        dataset="tourapi_gocamping",
        variant="FeatureBundle",
        description="TourAPI 고캠핑 캠핑장 → place Feature (ADR-130, 이미지 없음).",
        build_fixture=_gocamping_fixture,
        convert=_convert_gocamping,
    ),
    EtlFixtureEntry(
        provider="python-visitkorea-api",
        dataset="visitkorea_festivals",
        variant="FeatureBundle",
        description="TourAPI 축제·공연·행사(15) → event Feature (유일한 축제 원천, 2026-11-10).",
        build_fixture=_tourapi_festival_fixture,
        convert=_convert_tourapi_festivals,
    ),
    EtlFixtureEntry(
        provider="python-khoa-api",
        dataset="khoa_beaches",
        variant="FeatureBundle",
        description="해양수산부 해수욕장정보 → place Feature (ADR-034 보조). T-RV-55.",
        build_fixture=_beach_fixture,
        convert=_convert_beaches,
    ),
    EtlFixtureEntry(
        provider=KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
        dataset=DATASET_KEY_AIRPORTS,
        variant="FeatureBundle",
        description="국내 운영 공항 → place Feature (transport export, ADR-106).",
        build_fixture=_airport_fixture,
        convert=_convert_airports,
    ),
    EtlFixtureEntry(
        provider="python-mcst-api",
        dataset="mcst_world_restaurants_csv",
        variant="FeatureBundle",
        description=(
            "MCST 파일데이터 KCISA 공통 방언 A(8 dataset 공용 변환 대표) → "
            "place Feature. #395."
        ),
        build_fixture=_mcst_kcisa_common_fixture,
        convert=_convert_mcst_kcisa_common,
    ),
    EtlFixtureEntry(
        provider="python-mcst-api",
        dataset="mcst_independent_bookstores_csv",
        variant="FeatureBundle",
        description=(
            "MCST 파일데이터 CNTC_RESRCE 방언(서점 2 dataset 공용 변환 대표) → "
            "place Feature. #395."
        ),
        build_fixture=_mcst_cntc_resrce_fixture,
        convert=_convert_mcst_cntc_resrce,
    ),
    EtlFixtureEntry(
        provider="python-mcst-api",
        dataset="mcst_children_bookstores_csv",
        variant="FeatureBundle",
        description=(
            "MCST 파일데이터 분리좌표 방언(FCLTY_LA/LO) → place Feature. #395."
        ),
        build_fixture=_mcst_split_coord_fixture,
        convert=_convert_mcst_split_coord,
    ),
)


def _find_entry(provider: str, dataset: str) -> EtlFixtureEntry | None:
    for entry in FIXTURE_REGISTRY:
        if entry.provider == provider and entry.dataset == dataset:
            return entry
    return None


async def run_fixture_preview(provider: str, dataset: str) -> dict[str, Any]:
    """`(provider, dataset)`의 fixture를 변환 함수에 넘기고 결과를 dict로.

    Returns
    -------
    dict
        ``{"provider", "dataset", "source", "variant", "count", "items"}``.

    Raises
    ------
    KeyError
        registry에 없는 (provider, dataset) 조합.
    """
    entry = _find_entry(provider, dataset)
    if entry is None:
        raise KeyError(
            f"등록되지 않은 (provider, dataset): ({provider!r}, {dataset!r}). "
            f"등록된 목록: {[(e.provider, e.dataset) for e in FIXTURE_REGISTRY]!r}"
        )
    fixture = entry.build_fixture()
    items = await entry.convert(fixture)
    return {
        "provider": entry.provider,
        "dataset": entry.dataset,
        "source": "fixture",
        "variant": entry.variant,
        "description": entry.description,
        "count": len(items),
        "items": items,
    }
