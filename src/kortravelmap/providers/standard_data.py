"""``kortravelmap.providers.standard_data`` — data.go.kr 표준데이터 → FeatureBundle.

본 모듈은 공공데이터포털 ``data.go.kr-standard`` 표준데이터를 본 라이브러리의
``FeatureBundle``로 정규화한다. provider client + typed model은 별도
``python-datagokr-api`` 라이브러리가 제공 (ADR-006 wrapper 금지 정신: 본
모듈은 변환만, client 호출은 호출자가 직접).

지원 dataset (Sprint 2부터 점진 추가):

| dataset_key | Feature.kind | 함수 | Sprint |
|-------------|-------------|------|--------|
| ``datagokr_tourism_points`` | ``place`` | ``tourism_points_to_bundles`` | 5 |
| ``standard_special_streets`` | ``place`` | ``special_streets_to_bundles`` | T-223b |
| ``datagokr_traditional_markets`` | ``place`` | ``traditional_markets_to_bundles`` | #1459 |
| ``datagokr_city_parks`` | ``place`` | ``city_parks_to_bundles`` | ADR-132 |
| ``datagokr_rural_experience_villages`` | ``place`` | ``…villages_to_bundles`` | ADR-132 |

ADR 참조
--------
- ADR-006 — provider wrapper 금지 (public client 직접 사용)
- ADR-009 — ``make_feature_id`` / ``make_source_record_key`` / ``make_payload_hash``
- ADR-019 — 모든 datetime aware (KST, ``Asia/Seoul``)
- ADR-024 — canonical provider name ``data.go.kr-standard``
- 전국문화축제표준데이터(구 ADR-042 축제 1차 source)는 2026-11-10 소유자 결정으로 쓰지 않는다 —
  축제는 TourAPI(``providers.visitkorea``)가 유일한 원천이다(``docs/etl/event-feature-etl.md``).

설계 메모
--------
``python-datagokr-api``의 typed model은 본 라이브러리가 import해서 인스턴스로
받지 않는다 (ADR-006 — public client 직접 사용, 본 모듈은 변환 순수 함수).
대신 본 모듈은 dataset마다 ``Protocol``로 입력 shape만 정의한다.
``python-datagokr-api``는 자기 dataclass/Pydantic 모델이 본 Protocol을 만족
하도록 필드 이름을 맞추거나, 호출자가 가벼운 dict→model adapter를 자기
영역에서 만든다.

``reverse_geocoder``는 좌표 → ``Address``(법정동코드 등) async 역지오코더이고,
``address_resolver``는 주소 문자열 → 행정코드 보강 geocoder다. feature_id가
bjd_code에 의존하므로(ADR-009) 변환 함수는 **async**이고 feature_id 계산 전에
``await``한다. 좌표 reverse가 없거나 실패해도 주소가 있으면 kor-travel-geo
``/v2/geocode`` structured ``legal_dong_code``로 보강한다.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Protocol, runtime_checkable

from kortravelcommon.opening_hours import OpeningHours, from_day_groups
from pydantic import ValidationError

from kortravelmap.category import (
    PlaceCategoryCode,
    mapbox_maki_icon_or_none,
)
from kortravelmap.core.address import (
    extract_sido_code,
    extract_sigungu_code,
    normalize_korean_text,
    normalize_phone_number,
)
from kortravelmap.core.ids import (
    make_feature_id,
    make_payload_hash,
    make_source_record_key,
)
from kortravelmap.core.parking_match import ParkingFacts
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.core.scoring import haversine_meters
from kortravelmap.core.venue_match import sido_family
from kortravelmap.core.visitor_text import clean_text, http_url
from kortravelmap.dto import (
    VISITOR_INFO_KEY,
    Address,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    FeatureUrls,
    PlaceDetail,
    PlaceFee,
    PlaceVisitorInfo,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.geocoding import (
    AddressGeocoder,
    AddressResolver,
    ReverseGeocoder,
    cached_address_resolver,
    cached_reverse_geocoder,
    geocode_missing_coordinate,
)

__all__ = [
    "PublicCityParkItem",
    "PublicMuseumArtItem",
    "PublicParkingLotItem",
    "PublicRuralExperienceVillageItem",
    "PublicSpecialStreetItem",
    "PublicTouristAttractionItem",
    "PublicTraditionalMarketItem",
    "StandardRowSelection",
    "city_park_kind_excluded",
    "city_park_natural_key",
    "city_parks_to_bundles",
    "museums_to_bundles",
    "parking_facts",
    "parking_item_facts",
    "parking_lots_to_bundles",
    "rural_experience_village_natural_key",
    "rural_experience_villages_to_bundles",
    "select_city_park_rows",
    "select_rural_experience_village_rows",
    "standard_test_row_reason",
    "special_streets_to_bundles",
    "tourist_attractions_to_bundles",
    "traditional_market_natural_key",
    "traditional_markets_to_bundles",
    # 상수 (호출자가 source_role/marker 등 변경하고 싶을 때 참조)
    "DATASET_KEY_MUSEUMS",
    "MUSEUM_CATEGORY",
    "MUSEUM_MARKER_COLOR",
    "STANDARD_DATA_PROVIDER_NAME",
    "DATASET_KEY_TOURIST_ATTRACTIONS",
    "TOURIST_ATTRACTION_CATEGORY",
    "TOURIST_MARKER_COLOR",
    "DATASET_KEY_PARKING_LOTS",
    "PARKING_CATEGORY",
    "PARKING_MARKER_COLOR",
    "DATASET_KEY_SPECIAL_STREETS",
    "SPECIAL_STREET_CATEGORY",
    "SPECIAL_STREET_MARKER_COLOR",
    "DATASET_KEY_TRADITIONAL_MARKETS",
    "TRADITIONAL_MARKET_CATEGORY",
    "TRADITIONAL_MARKET_MARKER_COLOR",
    "DATASET_KEY_CITY_PARKS",
    "CITY_PARK_CATEGORY",
    "CITY_PARK_ENTITY_TYPE",
    "CITY_PARK_EXCLUDED_KINDS",
    "CITY_PARK_MARKER_COLOR",
    "DATASET_KEY_RURAL_EXPERIENCE_VILLAGES",
    "AMBIGUOUS_SIGUNGU_NAMES",
    "RURAL_EXPERIENCE_VILLAGE_CATEGORY",
    "RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE",
    "RURAL_EXPERIENCE_VILLAGE_MARKER_COLOR",
    "SHARED_COORDINATE_MIN_ROWS",
]


# -- 상수 -----------------------------------------------------------------

_PROVIDER_NAME: Final[str] = "data.go.kr-standard"
"""canonical provider name (``ADR-024`` ``CANONICAL_PROVIDER_NAMES``)."""

STANDARD_DATA_PROVIDER_NAME: Final[str] = _PROVIDER_NAME
"""``data.go.kr-standard`` canonical provider name 공개 alias(asset/fetcher 참조용)."""

DATASET_KEY_MUSEUMS: Final[str] = "datagokr_museums"
"""``source_records.dataset_key`` — 전국박물관미술관표준데이터(ADR-034 9단계)."""

_MUSEUM_ENTITY_TYPE: Final[str] = "museum_art_gallery"
"""provider 내 entity 종류 — ``source_records.source_entity_type``."""

MUSEUM_CATEGORY: Final[str] = PlaceCategoryCode.TOURISM_CULTURAL_FACILITY.value
"""``Feature.category`` 기본값 — 문화시설 01040000. fclty_type으로 박물관(01040100)/
미술관(01040200) sub-code로 정밀화한다."""

MUSEUM_PLACE_KIND: Final[str] = "museum"
"""``PlaceDetail.place_kind``."""

MUSEUM_MARKER_COLOR: Final[str] = "P-09"
"""박물관/미술관 marker color (ADR-029 P-01~P-16 범위)."""

_DEFAULT_MUSEUM_ICON: Final[str] = "museum"
"""category maki 매핑이 없을 때 fallback Maki icon."""


# -- 공용 변환 helper -----------------------------------------------------


def _coordinate_or_none(longitude: float | None, latitude: float | None) -> Coordinate | None:
    """좌표 쌍 → ``Coordinate``. 결측이거나 검증 실패면 좌표 미상(None) 격리.

    표준데이터 live에는 한국 경계 밖 오타 좌표가 실존한다(T-212e 실측 —
    주차장 row `lat=26.128492`, run `bc740f74`). 좌표 한 쌍의 오타가 dataset
    전체 적재를 차단하지 않도록 #386(축제 날짜 역전)과 같은 격리 패턴을
    적용한다 — 좌표만 버리고 row는 주소 단서로 적재(원본은 raw_data 보존).
    """

    if longitude is None or latitude is None:
        return None
    try:
        return Coordinate(lon=Decimal(str(longitude)), lat=Decimal(str(latitude)))
    except ValidationError:
        return None


# -- 박물관/미술관 (place, ADR-034 9단계) ---------------------------------


@runtime_checkable
class PublicMuseumArtItem(Protocol):
    """전국박물관미술관표준데이터 1 row 입력 shape (``PublicMuseumArtGallery``).

    ``python-datagokr-api``의 ``museum_art.iter_all()`` 결과 model이 본 Protocol을
    만족한다(필드명 동일). 좌표는 WGS84 ``float``.
    """

    fclty_nm: str | None
    """시설명(박물관/미술관명) — ``Feature.name``."""

    fclty_type: str | None
    """시설 구분(박물관/미술관) — category sub-code 분기 + ``facility_info``."""

    rdnmadr: str | None
    """도로명주소 — ``Feature.address.road``."""

    lnmadr: str | None
    """지번주소 — ``Feature.address.legal``."""

    latitude: float | None
    longitude: float | None

    oper_phone_number: str | None
    """운영기관 전화번호 — ``PlaceDetail.phones``."""

    homepage_url: str | None

    instt_code: str | None
    """제공기관코드 — 안정 식별자(``source_entity_id``). 없으면 name::road 파생."""

    # -- 방문 안내(ADR-126 — ``facility_info.visitor_info``) --
    fclty_info: str | None
    """시설 정보(편의시설 등) 원문."""
    weekday_oper_open_hhmm: str | None
    weekday_oper_colse_hhmm: str | None
    """평일 운영 종료 시각(원천 철자 ``colse`` 그대로)."""
    holiday_oper_open_hhmm: str | None
    holiday_close_open_hhmm: str | None
    """공휴일 운영 종료 시각(원천 이름 그대로)."""
    rstde_info: str | None
    """휴관 정보 원문."""
    adult_chrge: int | None
    yngbgs_chrge: int | None
    child_chrge: int | None
    etc_chrge_info: str | None
    fclty_intrcn: str | None
    """시설 소개 원문."""
    trnsport_info: str | None
    """교통 안내 원문."""
    reference_date: date | None

    raw: Any
    """provider 원천 dict."""


#: ADR-126 때 raw에 더한 키 — 값이 없으면 raw에서 뺀다(옛 원본 replay hash 유지).
_MUSEUM_VISITOR_RAW_KEYS: Final[tuple[str, ...]] = (
    "fclty_info",
    "weekday_oper_open_hhmm",
    "weekday_oper_colse_hhmm",
    "holiday_oper_open_hhmm",
    "holiday_close_open_hhmm",
    "rstde_info",
    "adult_chrge",
    "yngbgs_chrge",
    "child_chrge",
    "etc_chrge_info",
    "fclty_intrcn",
    "trnsport_info",
    "reference_date",
)
_MUSEUM_ATTRIBUTION: Final[str] = "공공데이터포털 전국박물관미술관정보표준데이터"
_HHMM_RE: Final = re.compile(r"^([01]?\d|2[0-3]):?([0-5]\d)$|^(24):?(00)$")


def _hhmm(value: str | None) -> str | None:
    """``0900``/``09:00``/``9:00`` → ``09:00``(형식이 다르면 ``None`` — 지어내지 않는다)."""
    match = _HHMM_RE.match((value or "").strip())
    if match is None:
        return None
    hour, minute = (match.group(1), match.group(2)) if match.group(1) else ("24", "00")
    return f"{int(hour):02d}:{minute}"


def _hours_range(label: str, start: str | None, end: str | None) -> str | None:
    opened, closed = _hhmm(start), _hhmm(end)
    if opened is None or closed is None or opened == closed:
        return None  # "00:00~00:00" 같은 자리표시는 시각이 아니다
    return f"{label} {opened}~{closed}"


def _standard_hours(raw: Mapping[str, Any]) -> OpeningHours | None:
    """공공데이터의 철자와 시각 원문을 보존한다. 공휴일을 일요일로 대체하지 않는다."""
    note = clean_text(raw.get("oper_day") or raw.get("rstde_info"))
    hours = from_day_groups(
        weekday_open=raw.get("weekday_oper_open_hhmm"),
        weekday_close=raw.get("weekday_oper_colse_hhmm"),
        saturday_open=raw.get("sat_oper_oper_open_hhmm"),
        saturday_close=raw.get("sat_oper_close_hhmm"),
        holiday_open=raw.get("holiday_oper_open_hhmm"),
        holiday_close=raw.get("holiday_close_open_hhmm"),
        source_text=note,
    )
    if hours.day_groups and any(v and v.strip() for v in hours.day_groups.model_dump().values()):
        return hours
    return OpeningHours(source_text=note, partial=True) if note else None


def _museum_visitor_info(
    *,
    reference_date: date | None,
    intro: str | None,
    weekday_open: str | None,
    weekday_close: str | None,
    holiday_open: str | None,
    holiday_close: str | None,
    rest_days: str | None,
    adult_fee: int | None,
    youth_fee: int | None,
    child_fee: int | None,
    fee_text: str | None,
    transport: str | None,
    facilities: str | None,
) -> PlaceVisitorInfo:
    """박물관 표준데이터 1행의 방문 안내(원문 그대로, 시각만 ``HH:MM``로 맞춘다).

    평일·공휴일 묶음은 ``business_hours.day_groups``에 따로 보존하고 안내문도 유지한다.
    요금 0은 무료다(값 없음은 ``None``이라 담지 않는다). 인자는 record 속성으로만 받는다.
    replay lint가 변환기의
    record 사용을 속성 접근으로만 본다.
    """
    hours = [
        text
        for text in (
            _hours_range("평일", weekday_open, weekday_close),
            _hours_range("공휴일", holiday_open, holiday_close),
        )
        if text is not None
    ]
    fees = [
        PlaceFee(audience=audience, amount_krw=amount)
        for audience, amount in (("adult", adult_fee), ("youth", youth_fee), ("child", child_fee))
        if isinstance(amount, int) and 0 <= amount <= 10_000_000
    ]
    if fees and all(fee.amount_krw == 0 for fee in fees) and clean_text(fee_text):
        # 금액 칸이 전부 0인데 요금 원문이 따로 있으면 0은 "무료"가 아니라 "숫자 칸 미기재"일 수
        # 있다(표준데이터에 흔하다) — 숫자는 버리고 원문만 보인다.
        fees = []
    return PlaceVisitorInfo(
        source="datagokr_museum",
        attribution=_MUSEUM_ATTRIBUTION,
        reference_date=reference_date,
        description=clean_text(intro),
        usage_hours=" · ".join(hours) or None,
        rest_days=clean_text(rest_days),
        fee_text=clean_text(fee_text),
        fees=fees,
        transport=clean_text(transport),
        facilities=clean_text(facilities),
    )


def _resolve_museum_category(fclty_type: str | None) -> str:
    """``fclty_type``으로 박물관(01040100)/미술관(01040200) 분기. 미상이면 01040000."""
    text = normalize_korean_text(fclty_type) or ""
    if "미술" in text:
        return PlaceCategoryCode.TOURISM_CULTURAL_FACILITY_ART.value
    if "박물" in text:
        return PlaceCategoryCode.TOURISM_CULTURAL_FACILITY_MUSEUM.value
    return MUSEUM_CATEGORY


async def _museum_to_bundle(
    item: PublicMuseumArtItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
) -> FeatureBundle:
    """박물관/미술관 1 row → place ``FeatureBundle``."""
    name = item.fclty_nm or ""
    coord = _coordinate_or_none(item.longitude, item.latitude)

    road_text = normalize_korean_text(item.rdnmadr)
    legal_text = normalize_korean_text(item.lnmadr)

    geo: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        geo = await reverse_geocoder(coord)
    if (geo is None or geo.bjd_code is None) and address_resolver is not None:
        resolved = await address_resolver(Address(road=road_text, legal=legal_text))
        if resolved is not None and resolved.bjd_code is not None:
            geo = resolved
    bjd_code = geo.bjd_code if geo is not None else None
    sigungu_code = (geo.sigungu_code if geo is not None else None) or extract_sigungu_code(bjd_code)
    sido_code = (geo.sido_code if geo is not None else None) or extract_sido_code(bjd_code)
    address = Address(
        road=road_text,
        legal=legal_text,
        admin=geo.admin if geo is not None else None,
        bjd_code=bjd_code,
        admin_dong_code=geo.admin_dong_code if geo is not None else None,
        sigungu_code=sigungu_code,
        sido_code=sido_code,
        road_name_code=geo.road_name_code if geo is not None else None,
        zipcode=geo.zipcode if geo is not None else None,
        sido_name=geo.sido_name if geo is not None else None,
        sigungu_name=geo.sigungu_name if geo is not None else None,
    )

    # ``instt_code``는 제공 기관(지자체) 코드라 시설마다 다르지 않다 — 공개 파일에 박물관 1,070행
    # 215개·관광지 897행 164개. Open API는 이 값을 싣지 않아(provider alias 없음) prod 키는 전부
    # ``이름::도로명``이다. 공개 파일은 싣는다 — identity로 쓰면 지자체마다 한 Feature로 합쳐진다.
    natural_key = "::".join([normalize_korean_text(name) or name, road_text or ""])
    category = _resolve_museum_category(item.fclty_type)
    raw_data: dict[str, Any] = {
        "fclty_nm": item.fclty_nm,
        "fclty_type": item.fclty_type,
        "rdnmadr": item.rdnmadr,
        "lnmadr": item.lnmadr,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "oper_phone_number": item.oper_phone_number,
        "homepage_url": item.homepage_url,
        "instt_code": item.instt_code,
        # 방문 안내(ADR-126) — 모델 필드 이름 그대로(replay가 되살린다).
        "fclty_info": item.fclty_info,
        "weekday_oper_open_hhmm": item.weekday_oper_open_hhmm,
        "weekday_oper_colse_hhmm": item.weekday_oper_colse_hhmm,
        "holiday_oper_open_hhmm": item.holiday_oper_open_hhmm,
        "holiday_close_open_hhmm": item.holiday_close_open_hhmm,
        "rstde_info": item.rstde_info,
        "adult_chrge": item.adult_chrge,
        "yngbgs_chrge": item.yngbgs_chrge,
        "child_chrge": item.child_chrge,
        "etc_chrge_info": item.etc_chrge_info,
        "fclty_intrcn": item.fclty_intrcn,
        "trnsport_info": item.trnsport_info,
        "reference_date": (
            item.reference_date.isoformat() if item.reference_date is not None else None
        ),
    }
    # 값 없는 방문 안내 키는 raw에 두지 않는다 — 이 키가 생기기 전 저장된 원본을 replay해도 같은
    # payload hash가 나와야 한다(``ReplayPayloadDrift`` 방지, ADR-126).
    for key in _MUSEUM_VISITOR_RAW_KEYS:
        if raw_data[key] is None:
            del raw_data[key]
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=_PROVIDER_NAME,
        dataset_key=DATASET_KEY_MUSEUMS,
        source_entity_type=_MUSEUM_ENTITY_TYPE,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=bjd_code,
        kind=FeatureKind.PLACE.value,
        category=category,
        source_type=f"{_PROVIDER_NAME}:{DATASET_KEY_MUSEUMS}",
        source_natural_key=natural_key,
    )
    phone = normalize_phone_number(item.oper_phone_number)
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=FeatureKind.PLACE,
        name=normalize_korean_text(name) or name,
        coord=coord,
        address=address,
        category=category,
        marker_icon=mapbox_maki_icon_or_none(category) or _DEFAULT_MUSEUM_ICON,
        marker_color=MUSEUM_MARKER_COLOR,
        detail=PlaceDetail(
            feature_id=feature_id,
            place_kind=MUSEUM_PLACE_KIND,
            business_hours=_standard_hours(raw_data),
            phones=[phone] if phone else [],
            facility_info={
                k: v
                for k, v in {
                    "fclty_type": normalize_korean_text(item.fclty_type),
                    "homepage_url": item.homepage_url,
                    VISITOR_INFO_KEY: _museum_visitor_info(
                        reference_date=item.reference_date,
                        intro=item.fclty_intrcn,
                        weekday_open=item.weekday_oper_open_hhmm,
                        weekday_close=item.weekday_oper_colse_hhmm,
                        holiday_open=item.holiday_oper_open_hhmm,
                        holiday_close=item.holiday_close_open_hhmm,
                        rest_days=item.rstde_info,
                        adult_fee=item.adult_chrge,
                        youth_fee=item.yngbgs_chrge,
                        child_fee=item.child_chrge,
                        fee_text=item.etc_chrge_info,
                        transport=item.trnsport_info,
                        facilities=item.fclty_info,
                    ),
                }.items()
                if v is not None
            },
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(_PROVIDER_NAME),
        dataset_key=DATASET_KEY_MUSEUMS,
        source_entity_type=_MUSEUM_ENTITY_TYPE,
        source_entity_id=natural_key,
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
    return FeatureBundle(
        feature=feature,
        source_record=source_record,
        source_link=source_link,
    )


async def museums_to_bundles(
    items: Iterable[PublicMuseumArtItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
) -> list[FeatureBundle]:
    """전국박물관미술관표준데이터 items → ``list[FeatureBundle]`` (place, ADR-034 9단계).

    각 bundle은 박물관/미술관 place Feature(category 0104xxxx) + SourceRecord + PRIMARY
    SourceLink. 키는 ``name::road`` 파생키(ADR-009 ``::``) — ``instt_code``는 기관 코드라
    쓰지 않는다.
    """
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    resolver = cached_address_resolver(address_resolver) if address_resolver is not None else None
    return [
        await _museum_to_bundle(
            item,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
            address_resolver=resolver,
        )
        for item in items
    ]


# -- 관광지/주차장 공용 place 조립 helper (ADR-034 보조 dataset) -----------


async def _standard_place_to_bundle(
    *,
    provider_name: str = _PROVIDER_NAME,
    name: str,
    natural_key: str,
    dataset_key: str,
    entity_type: str,
    category: str,
    place_kind: str,
    road_text: str | None,
    legal_text: str | None,
    latitude: float | None,
    longitude: float | None,
    phone_raw: str | None,
    facility_info: dict[str, Any],
    raw_data: dict[str, Any],
    default_icon: str,
    marker_color: str,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
    address_geocoder: AddressGeocoder | None = None,
    fallback_coord: Coordinate | None = None,
    coord_precision_digits: int | None = None,
    urls: FeatureUrls | None = None,
    business_hours: OpeningHours | None = None,
) -> FeatureBundle:
    """data.go.kr 표준데이터 place 1건 → ``FeatureBundle`` 공용 조립(관광지/주차장).

    ``fallback_coord``는 원천 좌표가 없거나 무효일 때만 쓰는 좌표다(전통시장의 주소
    정지오코딩 결과). 원천 좌표가 유효하면 무시한다. 그래도 좌표가 없으면 ``address_geocoder``로
    주소 좌표를 찾는다(#1459 §4). ``coord_precision_digits``는 좌표가 대표점일 때만 준다(도시공원·
    체험마을 — 기본 6). ``urls``는 원천 홈페이지(http(s)만).
    """
    coord = await geocode_missing_coordinate(
        _coordinate_or_none(longitude, latitude) or fallback_coord,
        Address(road=road_text, legal=legal_text),
        address_geocoder,
    )

    geo: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        geo = await reverse_geocoder(coord)
    if (geo is None or geo.bjd_code is None) and address_resolver is not None:
        resolved = await address_resolver(Address(road=road_text, legal=legal_text))
        if resolved is not None and resolved.bjd_code is not None:
            geo = resolved
    bjd_code = geo.bjd_code if geo is not None else None
    sigungu_code = (geo.sigungu_code if geo is not None else None) or extract_sigungu_code(bjd_code)
    sido_code = (geo.sido_code if geo is not None else None) or extract_sido_code(bjd_code)
    address = Address(
        road=road_text,
        legal=legal_text,
        admin=geo.admin if geo is not None else None,
        bjd_code=bjd_code,
        admin_dong_code=geo.admin_dong_code if geo is not None else None,
        sigungu_code=sigungu_code,
        sido_code=sido_code,
        road_name_code=geo.road_name_code if geo is not None else None,
        zipcode=geo.zipcode if geo is not None else None,
        sido_name=geo.sido_name if geo is not None else None,
        sigungu_name=geo.sigungu_name if geo is not None else None,
    )

    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=provider_name,
        dataset_key=dataset_key,
        source_entity_type=entity_type,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=bjd_code,
        kind=FeatureKind.PLACE.value,
        category=category,
        source_type=f"{provider_name}:{dataset_key}",
        source_natural_key=natural_key,
    )
    phone = normalize_phone_number(phone_raw)
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=FeatureKind.PLACE,
        name=normalize_korean_text(name) or name,
        coord=coord,
        coord_precision_digits=coord_precision_digits if coord is not None else None,
        address=address,
        category=category,
        marker_icon=mapbox_maki_icon_or_none(category) or default_icon,
        marker_color=marker_color,
        urls=urls or FeatureUrls(),
        detail=PlaceDetail(
            feature_id=feature_id,
            place_kind=place_kind,
            business_hours=business_hours,
            phones=[phone] if phone else [],
            facility_info={k: v for k, v in facility_info.items() if v is not None},
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(provider_name),
        dataset_key=dataset_key,
        source_entity_type=entity_type,
        source_entity_id=natural_key,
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


# -- 관광지 (place, ADR-034 보조) -----------------------------------------

DATASET_KEY_TOURIST_ATTRACTIONS: Final[str] = "datagokr_tourist_attractions"
"""``source_records.dataset_key`` — 전국관광지표준데이터."""

_TOURIST_ENTITY_TYPE: Final[str] = "tourist_attraction"
TOURIST_ATTRACTION_CATEGORY: Final[str] = PlaceCategoryCode.TOURISM.value
"""``Feature.category`` — 관광 01000000(일반 관광지). 세부는 trrsrt_se(facility_info)."""
TOURIST_PLACE_KIND: Final[str] = "tourist_attraction"
TOURIST_MARKER_COLOR: Final[str] = "P-02"
_DEFAULT_TOURIST_ICON: Final[str] = "attraction"


@runtime_checkable
class PublicTouristAttractionItem(Protocol):
    """전국관광지표준데이터 1 row 입력 shape (``PublicTouristAttraction``)."""

    trrsrt_nm: str | None
    trrsrt_se: str | None
    rdnmadr: str | None
    lnmadr: str | None
    latitude: float | None
    longitude: float | None
    phone_number: str | None
    instt_code: str | None
    # -- 지정 관광지 속성(ADR-132 — ``facility_info``) --
    ar: float | None
    """면적(㎡)."""
    cnvnnc_fclty: str | None
    """공공편익시설정보."""
    stayng_info: str | None
    """숙박시설정보."""
    mvm_amsmt_fclty: str | None
    """운동및오락시설정보."""
    recrt_cltur_fclty: str | None
    """휴양및문화시설정보."""
    hospitality_fclty: str | None
    """접객시설정보."""
    sport_fclty: str | None
    """지원시설정보(원천 컬럼 이름이 ``SPORT_FCLTY``다)."""
    appn_date: date | None
    """지정일자."""
    aceptnc_co: int | None
    """수용인원수."""
    prkplce_co: int | None
    """주차가능수."""
    trrsrt_intrcn: str | None
    """관광지소개."""
    institution_nm: str | None
    """관리기관명."""
    reference_date: date | None
    raw: Any


#: ADR-132 때 관광지 raw에 더한 키 — 값이 없으면 raw에서 뺀다(옛 원본 replay hash 유지).
_TOURIST_EXTRA_RAW_KEYS: Final[tuple[str, ...]] = (
    "ar",
    "cnvnnc_fclty",
    "stayng_info",
    "mvm_amsmt_fclty",
    "recrt_cltur_fclty",
    "hospitality_fclty",
    "sport_fclty",
    "appn_date",
    "aceptnc_co",
    "prkplce_co",
    "trrsrt_intrcn",
    "institution_nm",
    "reference_date",
)

#: 지자체가 "값 없음" 대신 적는 자리표시(관광지 897행 중 ``Y`` 12·``N`` 12·``해당없음``·``없음``).
_PLACEHOLDER_TEXTS: Final[frozenset[str]] = frozenset(
    {"Y", "N", "y", "n", "-", "없음", "해당없음", "해당 없음", "미해당", "0"}
)


def _meaningful_text(value: str | None) -> str | None:
    """원문 그대로 — 단 자리표시(``Y``·``N``·``없음`` …)는 값이 없는 것으로 본다."""
    text = normalize_korean_text(value)
    if text is None or text in _PLACEHOLDER_TEXTS:
        return None
    return text


def _iso_date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


async def _tourist_to_bundle(
    item: PublicTouristAttractionItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
) -> FeatureBundle:
    name = item.trrsrt_nm or ""
    road_text = normalize_korean_text(item.rdnmadr)
    legal_text = normalize_korean_text(item.lnmadr)
    # ``instt_code``는 제공 기관(지자체) 코드라 시설마다 다르지 않다 — 공개 파일에 박물관 1,070행
    # 215개·관광지 897행 164개. Open API는 이 값을 싣지 않아(provider alias 없음) prod 키는 전부
    # ``이름::도로명``이다. 공개 파일은 싣는다 — identity로 쓰면 지자체마다 한 Feature로 합쳐진다.
    natural_key = "::".join([normalize_korean_text(name) or name, road_text or ""])
    raw_data: dict[str, Any] = {
        "trrsrt_nm": item.trrsrt_nm,
        "trrsrt_se": item.trrsrt_se,
        "rdnmadr": item.rdnmadr,
        "lnmadr": item.lnmadr,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "phone_number": item.phone_number,
        "instt_code": item.instt_code,
        # 지정 관광지 속성(ADR-132) — 모델 필드 이름 그대로(replay가 되살린다).
        "ar": item.ar,
        "cnvnnc_fclty": item.cnvnnc_fclty,
        "stayng_info": item.stayng_info,
        "mvm_amsmt_fclty": item.mvm_amsmt_fclty,
        "recrt_cltur_fclty": item.recrt_cltur_fclty,
        "hospitality_fclty": item.hospitality_fclty,
        "sport_fclty": item.sport_fclty,
        "appn_date": _iso_date(item.appn_date),
        "aceptnc_co": item.aceptnc_co,
        "prkplce_co": item.prkplce_co,
        "trrsrt_intrcn": item.trrsrt_intrcn,
        "institution_nm": item.institution_nm,
        "reference_date": _iso_date(item.reference_date),
    }
    # 값 없는 새 키는 raw에 두지 않는다 — 이 키가 생기기 전 저장된 원본을 replay해도 같은 payload
    # hash가 나와야 한다(``ReplayPayloadDrift`` 방지, 박물관 ADR-126과 같은 규칙).
    for key in _TOURIST_EXTRA_RAW_KEYS:
        if raw_data[key] is None:
            del raw_data[key]
    return await _standard_place_to_bundle(
        name=name,
        natural_key=natural_key,
        dataset_key=DATASET_KEY_TOURIST_ATTRACTIONS,
        entity_type=_TOURIST_ENTITY_TYPE,
        category=TOURIST_ATTRACTION_CATEGORY,
        place_kind=TOURIST_PLACE_KIND,
        road_text=road_text,
        legal_text=legal_text,
        latitude=item.latitude,
        longitude=item.longitude,
        phone_raw=item.phone_number,
        facility_info={
            "trrsrt_se": normalize_korean_text(item.trrsrt_se),
            "trrsrt_intrcn": _meaningful_text(item.trrsrt_intrcn),
            # 0·음수는 "모름"(지자체가 빈칸 대신 0을 적는다 — 원문은 raw).
            "ar": _positive_or_none(item.ar),
            "aceptnc_co": _positive_or_none(item.aceptnc_co),
            "prkplce_co": _positive_or_none(item.prkplce_co),
            "appn_date": _iso_date(item.appn_date),
            "cnvnnc_fclty": _meaningful_text(item.cnvnnc_fclty),
            "stayng_info": _meaningful_text(item.stayng_info),
            "mvm_amsmt_fclty": _meaningful_text(item.mvm_amsmt_fclty),
            "recrt_cltur_fclty": _meaningful_text(item.recrt_cltur_fclty),
            "hospitality_fclty": _meaningful_text(item.hospitality_fclty),
            "sport_fclty": _meaningful_text(item.sport_fclty),
            "institution_nm": normalize_korean_text(item.institution_nm),
            "reference_date": _iso_date(item.reference_date),
        },
        raw_data=raw_data,
        default_icon=_DEFAULT_TOURIST_ICON,
        marker_color=TOURIST_MARKER_COLOR,
        fetched_at=fetched_at,
        reverse_geocoder=reverse_geocoder,
        address_resolver=address_resolver,
    )


async def tourist_attractions_to_bundles(
    items: Iterable[PublicTouristAttractionItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
) -> list[FeatureBundle]:
    """전국관광지표준데이터 items → ``list[FeatureBundle]`` (place, ADR-034 보조).

    각 bundle은 관광지 place Feature(category 01000000) + SourceRecord + PRIMARY
    SourceLink. 키는 ``name::road`` 파생키(ADR-009 ``::``) — ``instt_code``는 기관 코드라
    쓰지 않는다.
    """
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    resolver = cached_address_resolver(address_resolver) if address_resolver is not None else None
    return [
        await _tourist_to_bundle(
            item,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
            address_resolver=resolver,
        )
        for item in items
    ]


# -- 주차장 (place, ADR-034 보조) -----------------------------------------

DATASET_KEY_PARKING_LOTS: Final[str] = "datagokr_parking_lots"
"""``source_records.dataset_key`` — 전국주차장표준데이터."""

_PARKING_ENTITY_TYPE: Final[str] = "parking_lot"
PARKING_CATEGORY: Final[str] = PlaceCategoryCode.TRANSPORT_PARKING.value
"""``Feature.category`` — 주차장 06010000."""
PARKING_PLACE_KIND: Final[str] = "parking"
PARKING_MARKER_COLOR: Final[str] = "P-13"
_DEFAULT_PARKING_ICON: Final[str] = "parking"


# 새 필드가 없던 원본의 재생 해시를 보존한다.
_PARKING_HOURS_RAW_KEYS: Final = (
    "oper_day",
    "weekday_oper_open_hhmm",
    "weekday_oper_colse_hhmm",
    "sat_oper_oper_open_hhmm",
    "sat_oper_close_hhmm",
    "holiday_oper_open_hhmm",
    "holiday_close_open_hhmm",
)


@runtime_checkable
class PublicParkingLotItem(Protocol):
    """전국주차장표준데이터 1 row 입력 shape (``PublicParkingLot``)."""

    prkplce_no: str | None
    prkplce_nm: str | None
    prkplce_se: str | None
    rdnmadr: str | None
    lnmadr: str | None
    prkcmprt: int | None
    parkingchrge_info: str | None
    oper_day: str | None
    weekday_oper_open_hhmm: str | None
    weekday_oper_colse_hhmm: str | None
    sat_oper_oper_open_hhmm: str | None
    sat_oper_close_hhmm: str | None
    holiday_oper_open_hhmm: str | None
    holiday_close_open_hhmm: str | None
    latitude: float | None
    longitude: float | None
    phone_number: str | None
    instt_code: str | None
    raw: Any


def parking_facts(raw_data: Mapping[str, Any]) -> ParkingFacts:
    """저장된 ``raw_data``에서 대조에 쓰는 값을 만든다."""
    return ParkingFacts.of(
        institution=raw_data.get("instt_code"),
        number=raw_data.get("prkplce_no"),
        name=raw_data.get("prkplce_nm"),
        addresses=(raw_data.get("rdnmadr"), raw_data.get("lnmadr")),
        coord=_coordinate_or_none(raw_data.get("longitude"), raw_data.get("latitude")),
    )


def parking_item_facts(item: PublicParkingLotItem) -> ParkingFacts:
    """파일의 한 행에서 대조에 쓰는 값을 만든다."""
    return ParkingFacts.of(
        institution=item.instt_code,
        number=item.prkplce_no,
        name=item.prkplce_nm,
        addresses=(item.rdnmadr, item.lnmadr),
        coord=_coordinate_or_none(item.longitude, item.latitude),
        content=json.dumps(item.raw, sort_keys=True, ensure_ascii=False, default=str),
    )


async def _parking_to_bundle(
    item: PublicParkingLotItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
    address_geocoder: AddressGeocoder | None = None,
    entity_id: str | None = None,
) -> FeatureBundle:
    name = item.prkplce_nm or ""
    road_text = normalize_korean_text(item.rdnmadr)
    legal_text = normalize_korean_text(item.lnmadr)
    # 번호가 없을 때 ``instt_code``(제공 기관 코드)로 대신하지 않는다 — 시설마다 다르지 않다.
    natural_key = entity_id or item.prkplce_no or "::".join(
        [normalize_korean_text(name) or name, road_text or ""]
    )
    raw_data: dict[str, Any] = {
        "prkplce_no": item.prkplce_no,
        "prkplce_nm": item.prkplce_nm,
        "prkplce_se": item.prkplce_se,
        "rdnmadr": item.rdnmadr,
        "lnmadr": item.lnmadr,
        "prkcmprt": item.prkcmprt,
        "parkingchrge_info": item.parkingchrge_info,
        "oper_day": item.oper_day,
        "weekday_oper_open_hhmm": item.weekday_oper_open_hhmm,
        "weekday_oper_colse_hhmm": item.weekday_oper_colse_hhmm,
        "sat_oper_oper_open_hhmm": item.sat_oper_oper_open_hhmm,
        "sat_oper_close_hhmm": item.sat_oper_close_hhmm,
        "holiday_oper_open_hhmm": item.holiday_oper_open_hhmm,
        "holiday_close_open_hhmm": item.holiday_close_open_hhmm,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "phone_number": item.phone_number,
        "instt_code": item.instt_code,
    }
    for key in _PARKING_HOURS_RAW_KEYS:
        if raw_data[key] is None:
            del raw_data[key]
    return await _standard_place_to_bundle(
        name=name,
        natural_key=natural_key,
        dataset_key=DATASET_KEY_PARKING_LOTS,
        entity_type=_PARKING_ENTITY_TYPE,
        category=PARKING_CATEGORY,
        place_kind=PARKING_PLACE_KIND,
        business_hours=_standard_hours(raw_data),
        road_text=road_text,
        legal_text=legal_text,
        latitude=item.latitude,
        longitude=item.longitude,
        phone_raw=item.phone_number,
        facility_info={
            "prkplce_se": normalize_korean_text(item.prkplce_se),
            "prkcmprt": item.prkcmprt,
            "parkingchrge_info": normalize_korean_text(item.parkingchrge_info),
        },
        raw_data=raw_data,
        default_icon=_DEFAULT_PARKING_ICON,
        marker_color=PARKING_MARKER_COLOR,
        fetched_at=fetched_at,
        reverse_geocoder=reverse_geocoder,
        address_resolver=address_resolver,
        address_geocoder=address_geocoder,
    )


async def parking_lots_to_bundles(
    items: Iterable[PublicParkingLotItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
    address_geocoder: AddressGeocoder | None = None,
    entity_ids: Sequence[str] | None = None,
) -> list[FeatureBundle]:
    """전국주차장표준데이터 items → ``list[FeatureBundle]`` (place, category 06010000).

    ``entity_ids``는 ``items``와 같은 순서의 식별값이다. 관리번호는 기관끼리 겹치고
    다시 매겨지기도 해서 적재는 ``core.parking_match.match_parking_lots``가 정한 값을 준다. 없으면
    ``prkplce_no``(그것도 없으면 ``name::road``)를 쓴다 — 저장된 장소를 모르는 미리보기용이다.
    원천 좌표가 없는 row는 ``address_geocoder``로 주소 좌표를 찾는다(#1459 §4 — 운영 735건).
    """
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    resolver = cached_address_resolver(address_resolver) if address_resolver is not None else None
    rows = list(items)
    pairs = zip(rows, [None] * len(rows) if entity_ids is None else entity_ids, strict=True)
    return [
        await _parking_to_bundle(
            item,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
            address_resolver=resolver,
            address_geocoder=address_geocoder,
            entity_id=entity_id,
        )
        for item, entity_id in pairs
    ]


# -- 지역특화거리 (place anchor, T-223b curated source) --------------------

DATASET_KEY_SPECIAL_STREETS: Final[str] = "standard_special_streets"
"""``source_records.dataset_key`` — 전국지역특화거리표준데이터."""

_SPECIAL_STREET_ENTITY_TYPE: Final[str] = "special_street"
SPECIAL_STREET_CATEGORY: Final[str] = PlaceCategoryCode.TOURISM.value
"""``Feature.category`` — 개별 점포가 아닌 테마 구역 anchor이므로 관광 parent."""
SPECIAL_STREET_PLACE_KIND: Final[str] = "theme_area_anchor"
SPECIAL_STREET_MARKER_COLOR: Final[str] = "P-14"
_DEFAULT_SPECIAL_STREET_ICON: Final[str] = "marker"


@runtime_checkable
class PublicSpecialStreetItem(Protocol):
    """전국지역특화거리표준데이터 1 row 입력 shape (``PublicSpecialStreet``)."""

    stret_nm: str | None
    stret_intrcn: str | None
    rdnmadr: str | None
    lnmadr: str | None
    latitude: float | None
    longitude: float | None
    stret_lt: float | None
    stor_number: int | None
    appn_year: int | None
    phone_number: str | None
    institution_nm: str | None
    reference_date: date | None
    instt_code: str | None
    instt_nm: str | None
    raw: Any


async def _special_street_to_bundle(
    item: PublicSpecialStreetItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
    address_geocoder: AddressGeocoder | None = None,
) -> FeatureBundle:
    name = item.stret_nm or ""
    road_text = normalize_korean_text(item.rdnmadr)
    legal_text = normalize_korean_text(item.lnmadr)
    normalized_name = normalize_korean_text(name) or name
    natural_key = "::".join([normalized_name, road_text or legal_text or ""])
    raw_data: dict[str, Any] = {
        "stret_nm": item.stret_nm,
        "stret_intrcn": item.stret_intrcn,
        "rdnmadr": item.rdnmadr,
        "lnmadr": item.lnmadr,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "stret_lt": item.stret_lt,
        "stor_number": item.stor_number,
        "appn_year": item.appn_year,
        "phone_number": item.phone_number,
        "institution_nm": item.institution_nm,
        "reference_date": item.reference_date.isoformat()
        if item.reference_date is not None
        else None,
        "instt_code": item.instt_code,
        "instt_nm": item.instt_nm,
    }
    return await _standard_place_to_bundle(
        name=normalized_name,
        natural_key=natural_key,
        dataset_key=DATASET_KEY_SPECIAL_STREETS,
        entity_type=_SPECIAL_STREET_ENTITY_TYPE,
        category=SPECIAL_STREET_CATEGORY,
        place_kind=SPECIAL_STREET_PLACE_KIND,
        road_text=road_text,
        legal_text=legal_text,
        latitude=item.latitude,
        longitude=item.longitude,
        phone_raw=item.phone_number,
        facility_info={
            "stret_intrcn": normalize_korean_text(item.stret_intrcn),
            "stret_lt": item.stret_lt,
            "stor_number": item.stor_number,
            "appn_year": item.appn_year,
            "institution_nm": normalize_korean_text(item.institution_nm),
            "instt_code": item.instt_code,
            "instt_nm": normalize_korean_text(item.instt_nm),
            "reference_date": raw_data["reference_date"],
        },
        raw_data=raw_data,
        default_icon=_DEFAULT_SPECIAL_STREET_ICON,
        marker_color=SPECIAL_STREET_MARKER_COLOR,
        fetched_at=fetched_at,
        reverse_geocoder=reverse_geocoder,
        address_resolver=address_resolver,
        address_geocoder=address_geocoder,
    )


async def special_streets_to_bundles(
    items: Iterable[PublicSpecialStreetItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
    address_geocoder: AddressGeocoder | None = None,
) -> list[FeatureBundle]:
    """전국지역특화거리표준데이터 items → place anchor ``FeatureBundle``.

    특화거리는 개별 POI가 아니라 거리/구역 메타 source다. T-223b에서는 geometry가
    없는 원천 좌표를 ``theme_area_anchor`` place로 보존하고, 후속 curated overlay가
    kor-travel-map 복사 시 ``curation_relation='theme_area_anchor'``로 해석한다.
    원천 좌표가 없는 row는 ``address_geocoder``로 주소 좌표를 찾는다(공개 파일 274행 중
    28행, 2026-11-09).
    """
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    resolver = cached_address_resolver(address_resolver) if address_resolver is not None else None
    bundles: list[FeatureBundle] = []
    for item in items:
        name = normalize_korean_text(item.stret_nm)
        road_text = normalize_korean_text(item.rdnmadr)
        legal_text = normalize_korean_text(item.lnmadr)
        coord = _coordinate_or_none(item.longitude, item.latitude)
        if name is None or (coord is None and road_text is None and legal_text is None):
            continue
        bundles.append(
            await _special_street_to_bundle(
                item,
                fetched_at=fetched_at,
                reverse_geocoder=geocoder,
                address_resolver=resolver,
                address_geocoder=address_geocoder,
            )
        )
    # 같은 자연키가 둘이면 적재가 뒤 행으로 조용히 덮는다 — payload hash가 가장 작은 행 하나만
    # 남겨 페이지 순서와 무관하게 결정적으로 고른다(전통시장과 같은 규칙, 적대 리뷰 A2).
    chosen: dict[str, FeatureBundle] = {}
    for bundle in bundles:
        key = bundle.source_record.source_entity_id
        kept = chosen.get(key)
        digest = bundle.source_record.raw_payload_hash
        if kept is None or digest < kept.source_record.raw_payload_hash:
            chosen[key] = bundle
    return [b for b in bundles if chosen[b.source_record.source_entity_id] is b]


# -- 전통시장 (place, 전국전통시장표준데이터 15012894) ------------------------

DATASET_KEY_TRADITIONAL_MARKETS: Final[str] = "datagokr_traditional_markets"
"""``source_records.dataset_key`` — 전국전통시장표준데이터."""

_TRADITIONAL_MARKET_ENTITY_TYPE: Final[str] = "traditional_market"
TRADITIONAL_MARKET_CATEGORY: Final[str] = PlaceCategoryCode.CONVENIENCE_TRADITIONAL_MARKET.value
"""``Feature.category`` — 편의 > 전통시장 05070000 (``docs/architecture/category.md`` §12)."""
TRADITIONAL_MARKET_PLACE_KIND: Final[str] = "traditional_market"
TRADITIONAL_MARKET_MARKER_COLOR: Final[str] = "P-04"
_DEFAULT_TRADITIONAL_MARKET_ICON: Final[str] = "shop"


@runtime_checkable
class PublicTraditionalMarketItem(Protocol):
    """전국전통시장표준데이터 1 row 입력 shape (``PublicTraditionalMarket``)."""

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
    raw: Any


def _compact(text: str | None) -> str:
    return "".join((text or "").split())


def _market_region(road_text: str | None, legal_text: str | None) -> str:
    """주소 앞 두 토큰(시도·시군구) — 번지·도로명 정정에 흔들리지 않는 지역 단서."""
    tokens = (road_text or legal_text or "").split()
    return "".join(tokens[:2])


def traditional_market_natural_key(
    name: str,
    road_text: str | None,
    legal_text: str | None,
    *,
    coord: Coordinate | None = None,
    full_address: bool = False,
) -> str:
    """전통시장 자연키 — 기본 ``시장명::시도시군구``(주소 앞 두 토큰, 공백 제거).

    원천에 안정 관리번호가 없다. ``instt_code``는 제공 지자체 코드라 같은 시군구의 시장
    여러 곳이 공유하고, 시장명은 전국에 겹친다("중앙시장"). 도로명·번지 정정, 괄호 동명
    추가, 비어 있던 도로명 채움 같은 연간 갱신의 흔한 편집이 키를 바꾸지 않도록 지역까지만
    쓴다(적대 리뷰 A MED). 같은 snapshot에서 시장명·지역이 겹치는 행만
    ``full_address=True``로 ``::공백 없는 전체 주소``를 붙인다. 주소가 없으면 좌표(소수 4자리)를
    지역 대신 쓴다.
    """
    region = _market_region(road_text, legal_text)
    if not region and coord is not None:
        region = f"{coord.lat:.4f},{coord.lon:.4f}"
    parts = [name, region]
    if full_address:
        parts.append(_compact(road_text or legal_text))
    return "::".join(parts)


async def _traditional_market_to_bundle(
    item: PublicTraditionalMarketItem,
    *,
    name: str,
    natural_key: str,
    road_text: str | None,
    legal_text: str | None,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
    address_geocoder: AddressGeocoder | None,
) -> FeatureBundle:
    source_coord = _coordinate_or_none(item.longitude, item.latitude)
    # 원천 좌표가 없을 때만 주소로 찾는다 — 공용 규칙(번지 낱말 있는 주소만, 도로명→지번).
    fallback_coord = (
        await geocode_missing_coordinate(
            None, Address(road=road_text, legal=legal_text), address_geocoder
        )
        if source_coord is None
        else None
    )
    reference_date = item.reference_date.isoformat() if item.reference_date is not None else None
    raw_data: dict[str, Any] = {
        "mrkt_nm": item.mrkt_nm,
        "mrkt_type": item.mrkt_type,
        "rdnmadr": item.rdnmadr,
        "lnmadr": item.lnmadr,
        "mrkt_estbl_cycle": item.mrkt_estbl_cycle,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "stor_number": item.stor_number,
        "trtmnt_prdlst": item.trtmnt_prdlst,
        "use_gcct": item.use_gcct,
        "homepage_url": item.homepage_url,
        "pblic_toilet_yn": item.pblic_toilet_yn,
        "prkplce_yn": item.prkplce_yn,
        "estbl_year": item.estbl_year,
        "phone_number": item.phone_number,
        "reference_date": reference_date,
        "instt_code": item.instt_code,
    }
    return await _standard_place_to_bundle(
        name=name,
        natural_key=natural_key,
        dataset_key=DATASET_KEY_TRADITIONAL_MARKETS,
        entity_type=_TRADITIONAL_MARKET_ENTITY_TYPE,
        category=TRADITIONAL_MARKET_CATEGORY,
        place_kind=TRADITIONAL_MARKET_PLACE_KIND,
        road_text=road_text,
        legal_text=legal_text,
        latitude=item.latitude,
        longitude=item.longitude,
        phone_raw=item.phone_number,
        facility_info={
            "mrkt_type": normalize_korean_text(item.mrkt_type),
            "mrkt_estbl_cycle": normalize_korean_text(item.mrkt_estbl_cycle),
            "stor_number": item.stor_number,
            "trtmnt_prdlst": normalize_korean_text(item.trtmnt_prdlst),
            "use_gcct": normalize_korean_text(item.use_gcct),
            "homepage_url": item.homepage_url,
            "pblic_toilet_yn": item.pblic_toilet_yn,
            "prkplce_yn": item.prkplce_yn,
            "estbl_year": item.estbl_year,
            "reference_date": reference_date,
            "coord_source": "geocode" if fallback_coord is not None else None,
        },
        raw_data=raw_data,
        default_icon=_DEFAULT_TRADITIONAL_MARKET_ICON,
        marker_color=TRADITIONAL_MARKET_MARKER_COLOR,
        fetched_at=fetched_at,
        reverse_geocoder=reverse_geocoder,
        address_resolver=address_resolver,
        fallback_coord=fallback_coord,
    )


async def traditional_markets_to_bundles(
    items: Iterable[PublicTraditionalMarketItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
    address_geocoder: AddressGeocoder | None = None,
) -> list[FeatureBundle]:
    """전국전통시장표준데이터 items → 전통시장 place ``FeatureBundle`` (category 05070000).

    - 좌표는 원천 위경도를 쓴다. 원천 좌표가 없거나 무효이고 ``address_geocoder``가
      있으면 도로명 → 지번 순으로 정지오코딩한 좌표를 쓴다(``facility_info.coord_source
      ='geocode'``). 그 좌표도 역지오코딩해 행정코드를 채운다.
    - 시장명이 없거나, 좌표·도로명·지번이 모두 없는 행은 건너뛴다.
    - 자연키(:func:`traditional_market_natural_key`)는 **이 호출에 넘긴 행 전체**를 보고
      정한다 — 호출자는 snapshot 전량을 한 번에 넘긴다(asset이 그렇게 한다). 시장명·지역이
      겹치는 행끼리만 전체 주소를 붙이고, 그래도 같은 키는 원천 payload hash가 가장 작은
      행 하나만 남긴다(페이지 순서와 무관하게 결정적이다).
    """
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    resolver = cached_address_resolver(address_resolver) if address_resolver is not None else None
    rows: list[
        tuple[PublicTraditionalMarketItem, str, str | None, str | None, Coordinate | None]
    ] = []
    for item in items:
        name = normalize_korean_text(item.mrkt_nm)
        road_text = normalize_korean_text(item.rdnmadr)
        legal_text = normalize_korean_text(item.lnmadr)
        coord = _coordinate_or_none(item.longitude, item.latitude)
        if name is None or (coord is None and road_text is None and legal_text is None):
            continue
        rows.append((item, name, road_text, legal_text, coord))

    base_counts: dict[str, int] = {}
    for _, name, road_text, legal_text, coord in rows:
        base = traditional_market_natural_key(name, road_text, legal_text, coord=coord)
        base_counts[base] = base_counts.get(base, 0) + 1

    built: list[FeatureBundle] = []
    for item, name, road_text, legal_text, coord in rows:
        base = traditional_market_natural_key(name, road_text, legal_text, coord=coord)
        key = (
            traditional_market_natural_key(
                name, road_text, legal_text, coord=coord, full_address=True
            )
            if base_counts[base] > 1
            else base
        )
        built.append(
            await _traditional_market_to_bundle(
                item,
                name=name,
                natural_key=key,
                road_text=road_text,
                legal_text=legal_text,
                fetched_at=fetched_at,
                reverse_geocoder=geocoder,
                address_resolver=resolver,
                address_geocoder=address_geocoder,
            )
        )

    chosen: dict[str, FeatureBundle] = {}
    for bundle in built:
        key = bundle.source_record.source_entity_id
        kept = chosen.get(key)
        digest = bundle.source_record.raw_payload_hash
        if kept is None or digest < kept.source_record.raw_payload_hash:
            chosen[key] = bundle
    return [b for b in built if chosen[b.source_record.source_entity_id] is b]


# -- 공원·체험마을 공용 — 시험 행·좌표 대표점·선택 결과 (ADR-132 리뷰 반영) -------------

_TEST_MARKER_RE: Final = re.compile(
    r"테스트|샘플|시험\s*데이터|(?<![a-z])(?:test|sample|dummy)(?![a-z])", re.IGNORECASE
)
"""시험 행 표지 — 이름·프로그램·시설 원문 어디든. 2026-11-30 체험마을 파일의 "미디어코어시스템즈"
행(체험프로그램 ``체험프로그램+테스트``, 서울 종로구로 등록된 화성시 업체 주소)이 실측 예다."""
_COMPANY_NAME_RE: Final = re.compile(
    r"(?:주식회사|\(주\)|㈜)|(?:시스템즈|시스템|솔루션|소프트웨어|소프트|테크놀로지)$"
)
"""업체명 모양 — 법인 표기는 이름 어디든, 업종 접미사는 이름 끝. 공원·마을 이름에는 없다(2026-11-30
실측: 도시공원 18,376행·체험마을 1,261행 중 걸리는 것은 위 1행뿐)."""


def standard_test_row_reason(name: str | None, *texts: str | None) -> str | None:
    """표준데이터 한 행이 시험·업체 등록 행인가 → 사유(아니면 ``None``).

    지자체·기관이 시스템 점검용으로 넣은 행이 공개 파일에 섞여 온다. 규칙으로 거르고 거른 수는
    asset metadata(``standard_test_rows_filtered``)에 남긴다 — 행 이름을 하드코딩하지 않는다.
    """
    compact_name = _compact(normalize_korean_text(name))
    if _COMPANY_NAME_RE.search(compact_name):
        return "company_name"
    for text in (name, *texts):
        if text and _TEST_MARKER_RE.search(text):
            return "test_marker"
    return None


SHARED_COORDINATE_MIN_ROWS: Final = 3
"""원천 좌표 하나를 이만큼(서로 다른 자연키) 나눠 쓰면 그 좌표는 장소 좌표가 아니라 대표점이다.

2026-11-30 실측(적재 대상 도시공원 6,009행): 좌표 하나에 3행 이상 몰린 곳 40곳·142행 —
기장군 정관읍 공원 다섯(지번 674·726·756·758·771)이 한 점, 평택 청북지구 근린공원
다섯(지번 1096~1173)이 한 점처럼 지번이 다른 공원이 택지개발 지구 대표점을 함께 쓴다.
2행(236쌍)은 같은 공원을 두 기관이 싣거나 한 필지의 공원 둘이라 대표점으로 보지 않는다."""
SHARED_COORDINATE_PRECISION_DIGITS: Final = 3
"""대표점을 주소로도 못 바꿀 때 남기는 좌표 정밀도(소수 3자리 ≈ 100 m) —
``Feature.coord_precision_digits``."""


def _coord_key(coord: Coordinate | None) -> tuple[Decimal, Decimal] | None:
    return None if coord is None else (coord.lon, coord.lat)


@dataclass(frozen=True)
class StandardRowSelection[ItemT]:
    """표준데이터 snapshot에서 변환할 행과 거른 사유별 수.

    ``rows``는 ``(행, 자연키)``를 입력 순서로 둔다. asset은 수를 metadata로 남기고 가드(좌표 결측
    비율)에 쓴다 — 변환 함수도 같은 선택을 다시 돌린다(같은 입력이면 같은 결과).
    """

    rows: tuple[tuple[ItemT, str], ...]
    excluded_kinds: Mapping[str, int] = field(default_factory=dict)
    test_rows: int = 0
    test_row_names: tuple[str, ...] = ()
    unlocatable: int = 0
    duplicates: int = 0
    split_keys: int = 0
    missing_coordinates: int = 0
    shared_coordinates: frozenset[tuple[Decimal, Decimal]] = frozenset()
    shared_coordinate_rows: int = 0

    def as_metadata(self) -> dict[str, object]:
        return {
            "standard_rows_selected": len(self.rows),
            "standard_rows_excluded_by_kind": dict(sorted(self.excluded_kinds.items())),
            "standard_rows_excluded_total": sum(self.excluded_kinds.values()),
            "standard_test_rows_filtered": self.test_rows,
            "standard_test_row_names": list(self.test_row_names[:10]),
            "standard_rows_unlocatable": self.unlocatable,
            "standard_rows_duplicate_key": self.duplicates,
            "standard_keys_split_far_apart": self.split_keys,
            "standard_rows_missing_coordinate": self.missing_coordinates,
            "standard_rows_shared_coordinate": self.shared_coordinate_rows,
        }


def _shared_coordinates(
    rows: Iterable[tuple[Coordinate | None, str]],
) -> frozenset[tuple[Decimal, Decimal]]:
    """서로 다른 자연키 :data:`SHARED_COORDINATE_MIN_ROWS`개 이상이 나눠 쓰는 원천 좌표."""
    keys: dict[tuple[Decimal, Decimal], set[str]] = {}
    for coord, natural_key in rows:
        point = _coord_key(coord)
        if point is not None:
            keys.setdefault(point, set()).add(natural_key)
    return frozenset(
        point for point, members in keys.items() if len(members) >= SHARED_COORDINATE_MIN_ROWS
    )


async def _standard_row_coordinate(
    *,
    source_coord: Coordinate | None,
    shared: frozenset[tuple[Decimal, Decimal]],
    road_text: str | None,
    legal_text: str | None,
    address_geocoder: AddressGeocoder | None,
) -> tuple[Coordinate | None, str | None, int | None]:
    """원천 좌표 → (쓸 좌표, ``coord_source``, ``coord_precision_digits``).

    - 원천 좌표가 없거나 무효 → 주소 정지오코딩(``geocode``). 못 찾으면 좌표 없음(주소로 적재).
    - 원천 좌표가 대표점(:func:`_shared_coordinates`) → 주소 정지오코딩(``geocode_shared_source``).
      못 찾으면 원천 좌표를 두되 정밀도를 3자리로 낮춘다(``shared_source``) — 지어낸 좌표를 내지
      않고, 대표점이라는 사실을 정밀도로 드러낸다.
    - 그 밖 → 원천 좌표 그대로(``coord_source`` 없음, 정밀도 기본 6).
    """
    address = Address(road=road_text, legal=legal_text)
    if source_coord is None:
        found = await geocode_missing_coordinate(None, address, address_geocoder)
        return found, ("geocode" if found is not None else None), None
    if _coord_key(source_coord) in shared:
        found = await geocode_missing_coordinate(None, address, address_geocoder)
        if found is not None:
            return found, "geocode_shared_source", None
        return source_coord, "shared_source", SHARED_COORDINATE_PRECISION_DIGITS
    return source_coord, None, None


def _positive_or_none(value: float | int | None) -> float | int | None:
    """원천 수량(면적·수용인원·주차면수) — 0·음수는 "모름"이다(0명 수용·0㎡ 공원은 없다).

    2026-11-30 실측: 적재 대상 도시공원 면적 0이 6행. 원문은 raw에 그대로 남는다.
    """
    if value is None or isinstance(value, bool):
        return None
    return value if value > 0 else None


def _homepage_urls(value: str | None) -> FeatureUrls:
    """홈페이지 원문 → ``Feature.urls`` — http(s) URL만(``www.…`` 같은 scheme 없는 표기는 버린다).

    2026-11-30 실측: 체험마을 홈페이지 126행 중 scheme 없는 것 2행(``www.가경주체험마을.com``)."""
    url = http_url(value)
    if url is None:
        return FeatureUrls()
    try:
        return FeatureUrls.model_validate({"homepage": url})
    except ValidationError:
        return FeatureUrls()


# -- 도시공원 (place, 전국도시공원정보표준데이터 15012890, ADR-132) ---------------

DATASET_KEY_CITY_PARKS: Final[str] = "datagokr_city_parks"
"""``source_records.dataset_key`` — 전국도시공원정보표준데이터."""

_CITY_PARK_ENTITY_TYPE: Final[str] = "city_park"
CITY_PARK_ENTITY_TYPE: Final[str] = _CITY_PARK_ENTITY_TYPE
"""``source_records.source_entity_type`` — 은퇴 적재가 쓴다."""
CITY_PARK_CATEGORY: Final[str] = PlaceCategoryCode.TOURISM_NATURE_PARK.value
"""``Feature.category`` — 공원·광장 01050200. 세부 공원구분(근린·문화·수변 …)은
``facility_info.park_se``."""
CITY_PARK_PLACE_KIND: Final[str] = "city_park"
CITY_PARK_MARKER_COLOR: Final[str] = "P-05"
_DEFAULT_CITY_PARK_ICON: Final[str] = "park"
CITY_PARK_EXCLUDED_KINDS: Final[frozenset[str]] = frozenset({"어린이공원", "소공원", "묘지공원"})
"""적재하지 않는 공원구분(``PARK_SE``, 공백 제거 비교) — 소유자 결정 2026-11-30(ADR-132 개정).

어린이공원(9,271)·소공원(3,057)은 생활권 소규모 공원이라 관광 지도의 공원(01050200) 밀도만 키우고,
묘지공원(39)은 관광 대상이 아니다. 그 밖(근린·문화·수변·체육·역사·도시농업·가로·``기타``와
``기타(…)``·복합 표기 ``문화공원수변공원``)은 싣는다 — 「도시공원 및 녹지 등에 관한 법률」 제15조의
주제공원·조례 공원이 ``기타``로 온다. 2026-11-30 공개 파일 18,376행 중 6,009행이 남는다."""
CITY_PARK_SPLIT_DISTANCE_M: Final = 500.0
"""같은 자연키의 행이 이보다 멀면 다른 공원이다 — 키를 주소로 가른다(2026-11-30 전체 행에서 6키:
성남 ``41135-00006::탑골공원`` 근린 ↔ 어린이 1.4 km 등. 적재 대상만 보면 0키)."""


@runtime_checkable
class PublicCityParkItem(Protocol):
    """전국도시공원정보표준데이터 1 row 입력 shape (``PublicCityPark``)."""

    manage_no: str | None
    """관리번호(``시군구코드-순번``) — 유일하지 않다(:func:`city_park_natural_key`)."""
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
    """제공기관명(공개 파일 ``INSTT_NM``)."""
    raw: Any


_KEY_TEXT_RE: Final = re.compile(r"[^0-9A-Za-z가-힣]")


def _key_text(value: str | None) -> str:
    """자연키 조각 — NFKC 뒤 한글·영숫자만(공백·구두점·괄호 기호를 뗀다).

    "랜드마크시티 3호 근린공원"·"공원-112"·"(산단)1호"처럼 기관마다 띄어쓰기·구두점만 다른 표기가
    키를 가르지 않게 한다. 글자·숫자가 다르면 다른 키다.
    """
    return _KEY_TEXT_RE.sub("", unicodedata.normalize("NFKC", value or ""))


def city_park_natural_key(
    manage_no: str | None,
    name: str,
    road_text: str | None,
    legal_text: str | None,
    *,
    coord: Coordinate | None = None,
) -> str:
    """도시공원 자연키 — ``관리번호::공원명``(공원명은 :func:`_key_text`).

    관리번호만으로는 같은 공원이 아니다(2026-11-30 적재 대상 6,009행 실측 비교):

    - ``관리번호`` 단독: 서로 500 m 넘게 떨어진 공원이 한 키로 묶이는 키 75개
      (인천시설공단 ↔ 서구·연수구 ``28185-00010``~, 부산 동구 ``26170-00001`` …).
    - ``제공기관코드::관리번호``: 그래도 11개가 묶이고(한 기관이 번호를 여러 공원에 쓴다),
      같은 공원을 옛·새 기관(광주광역시 ↔ 전남광주통합특별시)이 함께 싣는 234쌍이 두
      Feature로 갈린다.
    - ``관리번호::공원명``(이것): 잘못 묶이는 키 0, 갈리는 쌍 2(이름 표기가 다른 같은 공원).

    그래서 이름을 키에 남기되 표기(띄어쓰기·구두점) 차이에는 흔들리지 않게 했다. 공원 이름이 바뀌면
    은퇴·재생성된다(ADR-132 위험 4) — 대량 개명은 은퇴 가드(부재 10%)가 멈춘다. 번호가 없으면
    ``공원명::지번(없으면 도로명)``, 주소도 없으면 좌표(소수 4자리).
    """
    key_name = _key_text(name)
    if manage_no and manage_no.strip():
        return "::".join([manage_no.strip(), key_name])
    address = _compact(legal_text or road_text)
    if not address and coord is not None:
        address = f"{coord.lat:.4f},{coord.lon:.4f}"
    return "::".join([key_name, address])


def city_park_kind_excluded(park_se: str | None) -> bool:
    """이 공원구분은 적재하지 않는가(:data:`CITY_PARK_EXCLUDED_KINDS`)."""
    return _compact(park_se) in CITY_PARK_EXCLUDED_KINDS


def _city_park_rank(item: PublicCityParkItem) -> tuple[str, str]:
    """(데이터기준일자 ISO, 원문 정렬 JSON) — 기준일은 클수록, 원문은 작을수록 남는다."""
    reference = _iso_date(item.reference_date) or ""
    digest = json.dumps(item.raw, sort_keys=True, ensure_ascii=False, default=str)
    return reference, digest


def _pick_city_park(
    members: list[tuple[int, PublicCityParkItem]],
) -> tuple[int, PublicCityParkItem]:
    """같은 키 행 중 하나 — 기준일이 가장 늦은 행(현재 관리기관의 최신 등록분), 같으면 원문 정렬
    JSON이 가장 작은 행. 파일 순서와 무관하다."""
    best = members[0]
    best_rank = _city_park_rank(best[1])
    for pair in members[1:]:
        rank = _city_park_rank(pair[1])
        if rank[0] > best_rank[0] or (rank[0] == best_rank[0] and rank[1] < best_rank[1]):
            best, best_rank = pair, rank
    return best


def _far_apart_groups(
    members: list[tuple[int, PublicCityParkItem]],
) -> list[list[tuple[int, PublicCityParkItem]]]:
    """같은 키 행을 거리(단일 연결, :data:`CITY_PARK_SPLIT_DISTANCE_M`)로 묶는다.

    좌표가 없는 행은 첫 묶음에 붙는다 — 좌표만이 "다른 공원"의 근거다. 묶음 순서는 원문이 정한다.
    행 순서로 정하면 파일의 줄이 바뀔 때 좌표 없는 행이 다른 공원으로 옮겨 간다.
    """
    groups: list[list[tuple[int, PublicCityParkItem, Coordinate]]] = []
    coordless: list[tuple[int, PublicCityParkItem]] = []
    for index, item in members:
        coord = _coordinate_or_none(item.longitude, item.latitude)
        if coord is None:
            coordless.append((index, item))
            continue
        near = [
            group
            for group in groups
            if any(
                haversine_meters(coord, other) <= CITY_PARK_SPLIT_DISTANCE_M
                for _i, _item, other in group
            )
        ]
        merged: list[tuple[int, PublicCityParkItem, Coordinate]] = [(index, item, coord)]
        for group in near:
            merged.extend(group)
            groups.remove(group)
        groups.append(merged)
    result = [[(index, item) for index, item, _coord in group] for group in groups]
    if not result:
        return [coordless]
    result.sort(key=lambda group: min(_city_park_rank(item)[1] for _index, item in group))
    result[0].extend(coordless)
    return result


def _split_park_suffixes(
    parts: list[list[tuple[int, PublicCityParkItem]]],
    picked: list[tuple[int, PublicCityParkItem]],
) -> list[str]:
    """갈라진 묶음마다 키 뒤에 붙일 말. 지번(없으면 도로명)이 겹치거나 없으면 좌표를 쓴다.

    행 번호나 처리 순서를 쓰지 않는다. 겹치면 어느 쪽이 먼저인지 고르지 않고 모두 좌표로 바꾼다.
    갈라진 묶음에는 좌표가 있는 행이 하나 이상 있다.
    """
    addresses = [
        _compact(normalize_korean_text(item.lnmadr) or normalize_korean_text(item.rdnmadr))
        for _index, item in picked
    ]
    suffixes: list[str] = []
    for part, address in zip(parts, addresses, strict=True):
        if address and addresses.count(address) == 1:
            suffixes.append(address)
            continue
        lat, lon = min(
            (coord.lat, coord.lon)
            for _index, item in part
            if (coord := _coordinate_or_none(item.longitude, item.latitude)) is not None
        )
        suffixes.append(f"{lat:.4f},{lon:.4f}")
    return suffixes


def select_city_park_rows(
    items: Iterable[PublicCityParkItem],
) -> StandardRowSelection[PublicCityParkItem]:
    """도시공원 snapshot → 변환할 ``(행, 자연키)``와 거른 수(ADR-132 리뷰 반영).

    순서: 시험 행(:func:`standard_test_row_reason`) → 제외 공원구분
    (:data:`CITY_PARK_EXCLUDED_KINDS`) → 이름·위치 없는 행 → 같은 키 묶음. 같은 키 행이
    :data:`CITY_PARK_SPLIT_DISTANCE_M`보다 멀면 다른 공원이라 키 뒤에 ``::공백 없는 지번
    (없으면 도로명·좌표)``을 붙여 가르고, 가까우면 한 행만 남긴다(:func:`_pick_city_park`).
    결과는 입력 순서다 — 파일 순서와 무관하게 같은 행·같은 키다.
    """
    excluded: dict[str, int] = {}
    test_names: list[str] = []
    unlocatable = 0
    groups: dict[str, list[tuple[int, PublicCityParkItem]]] = {}
    for index, item in enumerate(items):
        if standard_test_row_reason(
            item.park_nm, item.mvm_fclty, item.amsmt_fclty, item.cnvnnc_fclty,
            item.cltr_fclty, item.etc_fclty,
        ):
            test_names.append(normalize_korean_text(item.park_nm) or "")
            continue
        if city_park_kind_excluded(item.park_se):
            kind = _compact(item.park_se)
            excluded[kind] = excluded.get(kind, 0) + 1
            continue
        name = normalize_korean_text(item.park_nm)
        road_text = normalize_korean_text(item.rdnmadr)
        legal_text = normalize_korean_text(item.lnmadr)
        coord = _coordinate_or_none(item.longitude, item.latitude)
        if name is None or (coord is None and road_text is None and legal_text is None):
            unlocatable += 1
            continue
        key = city_park_natural_key(item.manage_no, name, road_text, legal_text, coord=coord)
        groups.setdefault(key, []).append((index, item))

    chosen: list[tuple[int, PublicCityParkItem, str]] = []
    duplicates = 0
    split_keys = 0
    for key, members in groups.items():
        parts = _far_apart_groups(members) if len(members) > 1 else [members]
        if len(parts) > 1:
            split_keys += 1
        duplicates += len(members) - len(parts)
        picked = [_pick_city_park(part) for part in parts]
        if len(parts) == 1:
            chosen.append((*picked[0], key))
            continue
        suffixes = _split_park_suffixes(parts, picked)
        chosen.extend(
            (index, item, f"{key}::{suffix}")
            for (index, item), suffix in zip(picked, suffixes, strict=True)
        )
    chosen.sort(key=lambda entry: entry[0])
    rows = tuple((item, key) for _index, item, key in chosen)
    coords = [(_coordinate_or_none(item.longitude, item.latitude), key) for item, key in rows]
    shared = _shared_coordinates(coords)
    return StandardRowSelection(
        rows=rows,
        excluded_kinds=excluded,
        test_rows=len(test_names),
        test_row_names=tuple(test_names),
        unlocatable=unlocatable,
        duplicates=duplicates,
        split_keys=split_keys,
        missing_coordinates=sum(1 for coord, _key in coords if coord is None),
        shared_coordinates=shared,
        shared_coordinate_rows=sum(1 for coord, _key in coords if _coord_key(coord) in shared),
    )


async def _city_park_to_bundle(
    item: PublicCityParkItem,
    *,
    natural_key: str,
    shared: frozenset[tuple[Decimal, Decimal]],
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
    address_geocoder: AddressGeocoder | None = None,
) -> FeatureBundle:
    name = normalize_korean_text(item.park_nm) or ""
    road_text = normalize_korean_text(item.rdnmadr)
    legal_text = normalize_korean_text(item.lnmadr)
    coord, coord_source, precision = await _standard_row_coordinate(
        source_coord=_coordinate_or_none(item.longitude, item.latitude),
        shared=shared,
        road_text=road_text,
        legal_text=legal_text,
        address_geocoder=address_geocoder,
    )
    raw_data: dict[str, Any] = {
        "manage_no": item.manage_no,
        "park_nm": item.park_nm,
        "park_se": item.park_se,
        "rdnmadr": item.rdnmadr,
        "lnmadr": item.lnmadr,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "park_ar": item.park_ar,
        "mvm_fclty": item.mvm_fclty,
        "amsmt_fclty": item.amsmt_fclty,
        "cnvnnc_fclty": item.cnvnnc_fclty,
        "cltr_fclty": item.cltr_fclty,
        "etc_fclty": item.etc_fclty,
        "appn_ntfc_date": _iso_date(item.appn_ntfc_date),
        "institution_nm": item.institution_nm,
        "phone_number": item.phone_number,
        "reference_date": _iso_date(item.reference_date),
        "instt_code": item.instt_code,
        "instt_nm": item.instt_nm,
    }
    return await _standard_place_to_bundle(
        name=name,
        natural_key=natural_key,
        dataset_key=DATASET_KEY_CITY_PARKS,
        entity_type=_CITY_PARK_ENTITY_TYPE,
        category=CITY_PARK_CATEGORY,
        place_kind=CITY_PARK_PLACE_KIND,
        road_text=road_text,
        legal_text=legal_text,
        # 좌표는 위에서 정했다(대표점·결측 보정) — 공용 조립은 그 좌표를 그대로 쓴다.
        latitude=None,
        longitude=None,
        phone_raw=item.phone_number,
        facility_info={
            "manage_no": item.manage_no,
            "park_se": normalize_korean_text(item.park_se),
            "park_ar": _positive_or_none(item.park_ar),
            "mvm_fclty": _meaningful_text(item.mvm_fclty),
            "amsmt_fclty": _meaningful_text(item.amsmt_fclty),
            "cnvnnc_fclty": _meaningful_text(item.cnvnnc_fclty),
            "cltr_fclty": _meaningful_text(item.cltr_fclty),
            "etc_fclty": _meaningful_text(item.etc_fclty),
            "appn_ntfc_date": raw_data["appn_ntfc_date"],
            "institution_nm": normalize_korean_text(item.institution_nm),
            "reference_date": raw_data["reference_date"],
            "coord_source": coord_source,
        },
        raw_data=raw_data,
        default_icon=_DEFAULT_CITY_PARK_ICON,
        marker_color=CITY_PARK_MARKER_COLOR,
        fetched_at=fetched_at,
        reverse_geocoder=reverse_geocoder,
        address_resolver=address_resolver,
        fallback_coord=coord,
        coord_precision_digits=precision,
    )


async def city_parks_to_bundles(
    items: Iterable[PublicCityParkItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
    address_geocoder: AddressGeocoder | None = None,
) -> list[FeatureBundle]:
    """전국도시공원정보표준데이터 items → 공원 place ``FeatureBundle`` (category 01050200).

    - 행 선택·자연키는 :func:`select_city_park_rows` — 시험 행·제외 공원구분(어린이·소·묘지)·
      이름이나 위치가 없는 행을 거르고, 같은 키는 한 행(멀면 키를 가른다). **이 호출에 넘긴 행
      전체**를 본다 — asset은 snapshot 전량을 한 번에 넘긴다.
    - 원천 좌표가 없거나 대표점(:data:`SHARED_COORDINATE_MIN_ROWS`)이면 ``address_geocoder``로
      도로명 → 지번 순 정지오코딩(``facility_info.coord_source``), 대표점을 못 바꾸면 정밀도 3자리.
    """
    selection = select_city_park_rows(items)
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    resolver = cached_address_resolver(address_resolver) if address_resolver is not None else None
    return [
        await _city_park_to_bundle(
            item,
            natural_key=key,
            shared=selection.shared_coordinates,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
            address_resolver=resolver,
            address_geocoder=address_geocoder,
        )
        for item, key in selection.rows
    ]


# -- 농어촌체험휴양마을 (place, 전국농어촌체험휴양마을표준데이터 15013113, ADR-132) ----

DATASET_KEY_RURAL_EXPERIENCE_VILLAGES: Final[str] = "datagokr_rural_experience_villages"
"""``source_records.dataset_key`` — 전국농어촌체험휴양마을표준데이터."""

_RURAL_VILLAGE_ENTITY_TYPE: Final[str] = "rural_experience_village"
RURAL_EXPERIENCE_VILLAGE_ENTITY_TYPE: Final[str] = _RURAL_VILLAGE_ENTITY_TYPE
"""``source_records.source_entity_type`` — 은퇴 적재가 쓴다."""
RURAL_EXPERIENCE_VILLAGE_CATEGORY: Final[str] = (
    PlaceCategoryCode.TOURISM_ACTIVITY_RURAL_EXPERIENCE_VILLAGE.value
)
"""``Feature.category`` — 관광 > 액티비티 > 농어촌체험마을 01080600."""
RURAL_EXPERIENCE_VILLAGE_PLACE_KIND: Final[str] = "rural_experience_village"
RURAL_EXPERIENCE_VILLAGE_MARKER_COLOR: Final[str] = "P-15"
_DEFAULT_RURAL_VILLAGE_ICON: Final[str] = "village"
AMBIGUOUS_SIGUNGU_NAMES: Final[frozenset[str]] = frozenset(
    {"중구", "동구", "서구", "남구", "북구", "강서구", "고성군"}
)
"""두 시도 이상에 있는 시군구 이름 — 체험마을 자연키에 **늘** 시도 계열을 붙인다(행 존재와 무관).

중구(서울·부산·대구·인천·대전·울산)·동구(부산·대구·인천·광주·대전·울산)·서구(부산·대구·광주·대전)·
남구(부산·대구·광주·울산)·북구(부산·대구·광주·울산)·강서구(서울·부산)·고성군(강원·경남). 2026-11-30
체험마을 파일에서 실제로 겹친 것은 고성군·중구·동구·북구다."""
_SIGUNGU_PLACEHOLDERS: Final[frozenset[str]] = frozenset({"없음", "해당없음", "-", "미정"})
"""시군구 칸의 "값 없음" 표기 — 세종특별자치시 3행이 ``없음``이다(2026-11-30)."""


@runtime_checkable
class PublicRuralExperienceVillageItem(Protocol):
    """전국농어촌체험휴양마을표준데이터 1 row 입력 shape (``PublicRuralExperienceVillage``).

    ``rprsntv_nm``(대표자명)은 개인 이름이라 읽지 않는다 — Feature·원천 raw 어디에도 싣지 않고,
    Dagster fetcher가 record를 넘기기 전에 모델 필드와 원문 ``raw``에서 지운다.
    """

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
    """제공기관명(공개 파일 ``INSTT_NM`` — 한국농어촌공사·한국어촌어항공단)."""
    raw: Any


def rural_experience_village_natural_key(
    name: str,
    signgu_name: str | None,
    road_text: str | None,
    legal_text: str | None,
    *,
    sido_name: str | None = None,
) -> str:
    """체험마을 자연키 — ``마을명::시군구명``, 시군구명이 여러 시도에 있으면 ``::시도 계열``.

    원천에 관리번호가 없다(``instt_code``는 한국농어촌공사·한국어촌어항공단 둘뿐). 키는 **그 행만**
    보고 정한다 — 같은 snapshot의 다른 행이 생기거나 사라져도 바뀌지 않는다(리뷰 지적: 겹칠 때만
    시도를 붙이던 규칙은 다른 행의 존재로 키가 바뀌었다).

    - 시군구명이 :data:`AMBIGUOUS_SIGUNGU_NAMES`면 시도 **계열**
      (:func:`~kortravelmap.core.venue_match.sido_family` — ``전라남도``·``광주광역시``·
      ``전남광주통합특별시`` → ``전남``)을 붙인다. 행정구역 통합으로 시도 이름이 바뀌어도
      계열은 같다.
    - 시군구명이 없거나 ``없음``이면 세종처럼 시군구가 없는 시도는 계열(``세종``), 그 밖은
      주소 앞 두 토큰을 쓴다.
    """
    signgu = _compact(signgu_name)
    if signgu in _SIGUNGU_PLACEHOLDERS:
        signgu = ""
    family = _compact(sido_family(sido_name)) if sido_name else ""
    if not signgu:
        region = family if family == "세종" else (_market_region(road_text, legal_text) or family)
        return "::".join([_compact(name), region])
    parts = [_compact(name), signgu]
    if signgu in AMBIGUOUS_SIGUNGU_NAMES and family:
        parts.append(family)
    return "::".join(parts)


_VILLAGE_RANK_FIELDS: Final[tuple[str, ...]] = (
    "exprn_vilage_nm", "ctprvn_nm", "signgu_nm", "exprn_se", "exprn_cn", "hold_fclty",
    "exprn_ar", "exprn_pic_url", "rdnmadr", "lnmadr", "phone_number", "appn_date",
    "homepage_url", "institution_nm", "latitude", "longitude", "reference_date",
    "instt_code", "instt_nm",
)
"""같은 키 중복 행을 고르는 기준 필드 — Map이 싣는 값만(대표자명은 보지 않는다)."""


def _village_rank(item: PublicRuralExperienceVillageItem) -> str:
    """같은 키 행 중 남길 행의 정렬 키 — 실는 필드의 정렬 JSON(작은 것이 남는다, 파일 순서 무관)."""
    values = {name: getattr(item, name, None) for name in _VILLAGE_RANK_FIELDS}
    return json.dumps(values, sort_keys=True, ensure_ascii=False, default=str)


def select_rural_experience_village_rows(
    items: Iterable[PublicRuralExperienceVillageItem],
) -> StandardRowSelection[PublicRuralExperienceVillageItem]:
    """체험마을 snapshot → 변환할 ``(행, 자연키)``와 거른 수.

    시험 행(:func:`standard_test_row_reason`)과 이름·위치 없는 행을 거른다. 같은 키 행(같은 마을을
    두 번 실은 행)은 싣는 필드의 정렬 JSON이 가장 작은 행 하나 — 파일 순서와 무관하다.
    """
    test_names: list[str] = []
    unlocatable = 0
    chosen: dict[str, tuple[int, PublicRuralExperienceVillageItem, str]] = {}
    duplicates = 0
    for index, item in enumerate(items):
        if standard_test_row_reason(
            item.exprn_vilage_nm, item.exprn_se, item.exprn_cn, item.hold_fclty
        ):
            test_names.append(normalize_korean_text(item.exprn_vilage_nm) or "")
            continue
        name = normalize_korean_text(item.exprn_vilage_nm)
        road_text = normalize_korean_text(item.rdnmadr)
        legal_text = normalize_korean_text(item.lnmadr)
        coord = _coordinate_or_none(item.longitude, item.latitude)
        if name is None or (coord is None and road_text is None and legal_text is None):
            unlocatable += 1
            continue
        key = rural_experience_village_natural_key(
            name, item.signgu_nm, road_text, legal_text, sido_name=item.ctprvn_nm
        )
        digest = _village_rank(item)
        kept = chosen.get(key)
        if kept is not None:
            duplicates += 1
            if kept[2] <= digest:
                continue
        chosen[key] = (index, item, digest)
    ordered = sorted(
        ((index, item, key) for key, (index, item, _digest) in chosen.items()),
        key=lambda entry: entry[0],
    )
    rows = tuple((item, key) for _index, item, key in ordered)
    coords = [(_coordinate_or_none(item.longitude, item.latitude), key) for item, key in rows]
    shared = _shared_coordinates(coords)
    return StandardRowSelection(
        rows=rows,
        test_rows=len(test_names),
        test_row_names=tuple(test_names),
        unlocatable=unlocatable,
        duplicates=duplicates,
        missing_coordinates=sum(1 for coord, _key in coords if coord is None),
        shared_coordinates=shared,
        shared_coordinate_rows=sum(1 for coord, _key in coords if _coord_key(coord) in shared),
    )


async def _rural_village_to_bundle(
    item: PublicRuralExperienceVillageItem,
    *,
    natural_key: str,
    shared: frozenset[tuple[Decimal, Decimal]],
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
    address_geocoder: AddressGeocoder | None,
) -> FeatureBundle:
    name = normalize_korean_text(item.exprn_vilage_nm) or ""
    road_text = normalize_korean_text(item.rdnmadr)
    legal_text = normalize_korean_text(item.lnmadr)
    coord, coord_source, precision = await _standard_row_coordinate(
        source_coord=_coordinate_or_none(item.longitude, item.latitude),
        shared=shared,
        road_text=road_text,
        legal_text=legal_text,
        address_geocoder=address_geocoder,
    )
    supplemental = (item.raw or {}).get("village_sources", {})
    # 원천 raw(Map이 싣는 필드만, 모델 필드 이름 그대로 — replay가 되살린다).
    # 대표자명(``rprsntv_nm``)은 키조차 두지 않는다.
    raw_data: dict[str, Any] = {
        "raw": {"village_sources": supplemental} if supplemental else {},
        "exprn_vilage_nm": item.exprn_vilage_nm,
        "ctprvn_nm": item.ctprvn_nm,
        "signgu_nm": item.signgu_nm,
        "exprn_se": item.exprn_se,
        "exprn_cn": item.exprn_cn,
        "hold_fclty": item.hold_fclty,
        "exprn_ar": item.exprn_ar,
        "exprn_pic_url": item.exprn_pic_url,
        "rdnmadr": item.rdnmadr,
        "lnmadr": item.lnmadr,
        "phone_number": item.phone_number,
        "appn_date": _iso_date(item.appn_date),
        "homepage_url": item.homepage_url,
        "institution_nm": item.institution_nm,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "reference_date": _iso_date(item.reference_date),
        "instt_code": item.instt_code,
        "instt_nm": item.instt_nm,
    }
    return await _standard_place_to_bundle(
        name=name,
        natural_key=natural_key,
        dataset_key=DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
        entity_type=_RURAL_VILLAGE_ENTITY_TYPE,
        category=RURAL_EXPERIENCE_VILLAGE_CATEGORY,
        place_kind=RURAL_EXPERIENCE_VILLAGE_PLACE_KIND,
        road_text=road_text,
        legal_text=legal_text,
        latitude=None,
        longitude=None,
        phone_raw=item.phone_number,
        facility_info={
            **supplemental,
            "exprn_se": _meaningful_text(item.exprn_se),
            "exprn_cn": _meaningful_text(item.exprn_cn),
            "hold_fclty": _meaningful_text(item.hold_fclty),
            "exprn_ar": _positive_or_none(item.exprn_ar),
            "appn_date": raw_data["appn_date"],
            "institution_nm": normalize_korean_text(item.institution_nm),
            "reference_date": raw_data["reference_date"],
            "coord_source": coord_source,
        },
        raw_data=raw_data,
        default_icon=_DEFAULT_RURAL_VILLAGE_ICON,
        marker_color=RURAL_EXPERIENCE_VILLAGE_MARKER_COLOR,
        fetched_at=fetched_at,
        reverse_geocoder=reverse_geocoder,
        address_resolver=address_resolver,
        fallback_coord=coord,
        coord_precision_digits=precision,
        urls=_homepage_urls(item.homepage_url),
    )


async def rural_experience_villages_to_bundles(
    items: Iterable[PublicRuralExperienceVillageItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
    address_geocoder: AddressGeocoder | None = None,
) -> list[FeatureBundle]:
    """전국농어촌체험휴양마을표준데이터 items → 체험마을 place ``FeatureBundle`` (01080600).

    - 행 선택·자연키는 :func:`select_rural_experience_village_rows`(시험 행·위치 없는 행을
      거르고 같은 키는 한 행). 자연키는 행마다 정해진다
      (:func:`rural_experience_village_natural_key`).
    - 홈페이지는 http(s)만 ``Feature.urls.homepage``로(``facility_info`` 평면 키가 아니다).
    - 좌표 결측·대표점은 도시공원과 같은 규칙(:func:`_standard_row_coordinate`).
    """
    selection = select_rural_experience_village_rows(items)
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    resolver = cached_address_resolver(address_resolver) if address_resolver is not None else None
    return [
        await _rural_village_to_bundle(
            item,
            natural_key=key,
            shared=selection.shared_coordinates,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
            address_resolver=resolver,
            address_geocoder=address_geocoder,
        )
        for item, key in selection.rows
    ]
