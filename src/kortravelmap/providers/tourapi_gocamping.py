"""TourAPI 고캠핑(``GoCamping/basedList``) 캠핑장 → place Feature(ADR-130 결정 10~12).

원천은 한국관광공사 "고캠핑 정보 조회서비스_GW"(공공데이터포털 15101933)다. Map은
``python-visitkorea-api``의 ``TourApiHubClient.call("gocamping", "basedList", …)``이 내는 **원문 행
dict**(값은 모두 문자열 — 2026-11-29 실호출)를 그대로 받는다(ADR-006, 무장애·반려동물 서비스와 같은
방식). 행 전체가 ``raw_data``다 — 변환기가 읽는 필드는 전부 원문 그대로 남는다.

- 자연키 = ``contentId``. 좌표 = ``mapX``(경도)·``mapY``(위도) WGS84.
- 운영 상태(``manageSttus``)가 ``운영``·``휴장``인 행을 싣는다(결정 10, 2026-11-30 리뷰 개정).
  휴장은 "잠시 문을 닫았다"이지 "없어졌다"가 아니다 — 은퇴시키면 다시 열 때 다른 Feature
  상태가 되고(검색·큐레이션 참조가 끊긴다) 휴장기간 안내도 사라진다. 그래서 영업 상태 칸
  (``facility_info.manage_status`` 원문)과 방문 안내 휴무 줄("현재 휴장")로 남긴다. 그 밖(폐업·
  빈 값·모르는 값)은 싣지 않으므로 이미 실린 행은 snapshot 부재로 은퇴한다.
- 분류는 ``induty``(업종 원문, 쉼표 목록)로 ``0306`` 캠핑장 계열 안에서 고른다(아래
  :func:`gocamping_category`). 업종이 섞이면 공통 상위(캠핑장 ``03060000``)다.
- 방문 안내(``visitor_info``, ``source="gocamping"``)는 원문 칸을 이름표만 붙여 싣는다(요약·재작성
  없음). **이미지는 싣지 않는다** — 응답·포털 어디에도 이미지 이용 조건이 없다(ADR-126 결정 4,
  ADR-130 결정 11 fail-closed). ``firstImageUrl``은 ``raw_data``에만 남는다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from pydantic import ValidationError

from kortravelmap.category import PlaceCategoryCode, mapbox_maki_icon_or_none
from kortravelmap.core.address import (
    extract_sido_code,
    extract_sigungu_code,
    normalize_korean_text,
    normalize_phone_number,
)
from kortravelmap.core.ids import make_feature_id, make_payload_hash, make_source_record_key
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.core.visitor_text import clean_text, http_url
from kortravelmap.dto import (
    VISITOR_INFO_KEY,
    Address,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    PlaceDetail,
    PlaceVisitorInfo,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.geocoding import ReverseGeocoder, cached_reverse_geocoder

__all__ = [
    "DATASET_KEY_TOURAPI_GOCAMPING",
    "GOCAMPING_ATTRIBUTION",
    "GOCAMPING_ENTITY_TYPE",
    "GOCAMPING_MARKER_COLOR",
    "GOCAMPING_PLACE_KIND",
    "gocamping_category",
    "gocamping_sites_to_bundles",
    "gocamping_visitor_info",
]

_PROVIDER_NAME: Final[str] = "python-visitkorea-api"
DATASET_KEY_TOURAPI_GOCAMPING: Final[str] = "tourapi_gocamping"
"""dataset 카탈로그 키(migration ``tourapi_gocamping_dataset`` revision과 같은 값)."""
GOCAMPING_ENTITY_TYPE: Final[str] = "gocamping_site"
GOCAMPING_PLACE_KIND: Final[str] = "campground"
#: KNPS 야영장(``knps_campgrounds``)과 같은 색 — 같은 캠핑장 범주다.
GOCAMPING_MARKER_COLOR: Final[str] = "P-06"
GOCAMPING_ATTRIBUTION: Final[str] = "한국관광공사 고캠핑"
_DEFAULT_ICON: Final[str] = "campsite"
#: 싣는 운영 상태(원문 그대로). 그 밖(폐업·빈 값·모르는 값)은 싣지 않는다 — 부재 은퇴.
_OPERATING: Final[str] = "운영"
_TEMPORARILY_CLOSED: Final[str] = "휴장"
_LOADED_STATUSES: Final[frozenset[str]] = frozenset({_OPERATING, _TEMPORARILY_CLOSED})

_P = PlaceCategoryCode
_CATEGORY_BY_INDUTY: Final[dict[str, PlaceCategoryCode]] = {
    "일반야영장": _P.LODGING_CAMPGROUND,
    "자동차야영장": _P.LODGING_CAMPGROUND_AUTO,
    "글램핑": _P.LODGING_CAMPGROUND_GLAMPING,
    "카라반": _P.LODGING_CAMPGROUND_CARAVAN_RENTAL,
}
_GLAMPING_CARAVAN: Final[frozenset[PlaceCategoryCode]] = frozenset(
    {_P.LODGING_CAMPGROUND_GLAMPING, _P.LODGING_CAMPGROUND_CARAVAN_RENTAL}
)

#: 사이트 수 칸 → 이름표(원문 업종 이름과 같다). 0·빈 값은 쓰지 않는다.
_SITE_COUNTS: Final[tuple[tuple[str, str], ...]] = (
    ("gnrlSiteCo", "일반야영장"),
    ("autoSiteCo", "자동차야영장"),
    ("glampSiteCo", "글램핑"),
    ("caravSiteCo", "카라반"),
    ("indvdlCaravSiteCo", "개인 카라반"),
)
_ROAD_RE: Final = re.compile(r"\S+(?:로|길)\s+\d")
"""도로명 꼴 ``…로 12``/``…길 3-1``(공백 필수 — 지번 ``종로1가 1``을 거른다)."""


def _text(row: Mapping[str, Any], key: str) -> str | None:
    return clean_text(row.get(key))


def gocamping_category(induty: object) -> str:
    """업종 원문(``일반야영장,카라반,글램핑``) → 분류 코드(캠핑장 ``0306`` 계열).

    - 업종 하나면 그 코드(일반야영장 → 캠핑장, 자동차야영장 → 오토캠핑장, 글램핑, 카라반 대여).
    - 글램핑·카라반만 섞이면 글램핑·카라반(``03060200``).
    - 그 밖의 조합·모르는 업종·빈 값은 캠핑장(``03060000``) — 더 좁게 단정하지 않는다.
    """
    names = [part.strip() for part in str(induty or "").split(",") if part.strip()]
    codes = {_CATEGORY_BY_INDUTY.get(name) for name in names}
    if not codes or None in codes:
        return _P.LODGING_CAMPGROUND.value
    known = {code for code in codes if code is not None}
    if len(known) == 1:
        return next(iter(known)).value
    if known <= _GLAMPING_CARAVAN:
        return _P.LODGING_CAMPGROUND_GLAMPING_CARAVAN.value
    return _P.LODGING_CAMPGROUND.value


def _joined(*parts: str | None, sep: str = " · ") -> str | None:
    kept = [part for part in parts if part]
    return sep.join(kept) if kept else None


def _labelled(label: str, value: str | None) -> str | None:
    return f"{label}: {value}" if value else None


def _site_counts(row: Mapping[str, Any]) -> str | None:
    parts: list[str] = []
    for key, label in _SITE_COUNTS:
        raw = str(row.get(key) or "").strip()
        if raw.isdigit() and int(raw) > 0:
            parts.append(f"{label} {int(raw)}면")
    return " · ".join(parts) if parts else None


def _rest_period(row: Mapping[str, Any]) -> str | None:
    begin = _text(row, "hvofBgnde")
    end = _text(row, "hvofEnddle")
    closed = str(row.get("manageSttus") or "").strip() == _TEMPORARILY_CLOSED
    period = f"휴장기간 {begin or ''} ~ {end or ''}".strip() if begin or end else None
    # 원천 운영 상태가 휴장이면 휴무 줄 맨 앞에 적는다(은퇴 대신 — 결정 10 개정).
    return _joined("현재 휴장" if closed else None, period)


def _modified_day(value: object) -> date | None:
    """``modifiedtime``(``2022-08-01 23:17:22``) → 날짜. 모양이 다르면 ``None``."""
    text = str(value or "").strip()
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def gocamping_visitor_info(row: Mapping[str, Any]) -> PlaceVisitorInfo | None:
    """고캠핑 원문 행 → 방문 안내(없으면 ``None``). 태그·공백만 정리하고 이름표만 붙인다.

    이미지는 담지 않는다(이용 조건 미확인 — fail-closed).
    """
    reservation_url = http_url(row.get("resveUrl"))
    info = PlaceVisitorInfo(
        source="gocamping",
        attribution=GOCAMPING_ATTRIBUTION,
        reference_date=_modified_day(row.get("modifiedtime")),
        description=_text(row, "intro") or _text(row, "lineIntro"),
        usage_hours=_joined(
            _labelled("운영기간", _text(row, "operPdCl")),
            _labelled("운영일", _text(row, "operDeCl")),
        ),
        rest_days=_rest_period(row),
        facilities=_joined(
            _labelled("부대시설", _text(row, "sbrsCl")),
            _labelled("부대시설 기타", _text(row, "sbrsEtc")),
            _labelled("주변 이용 가능 시설", _text(row, "posblFcltyCl")),
        ),
        capacity=_site_counts(row),
        reservation=_joined(_text(row, "resveCl"), reservation_url),
        inquiry=_text(row, "tel"),
        transport=_text(row, "direction"),
        pet_note=_labelled("애완동물 출입", _text(row, "animalCmgCl")),
        accommodation_available=True,
    )
    return None if info.is_empty() else info


def _coordinate(row: Mapping[str, Any]) -> Coordinate | None:
    try:
        lon = Decimal(str(row.get("mapX") or "").strip())
        lat = Decimal(str(row.get("mapY") or "").strip())
    except InvalidOperation:
        return None
    if not lon or not lat:
        return None
    try:
        return Coordinate(lon=lon, lat=lat)
    except ValidationError:
        return None


def _split_address(addr1: object) -> tuple[str | None, str | None]:
    """``addr1`` → (도로명, 지번). 고캠핑은 한 칸에 둘 중 하나를 준다."""
    text = normalize_korean_text(str(addr1) if addr1 is not None else None)
    if text is None:
        return None, None
    return (text, None) if _ROAD_RE.search(text) else (None, text)


def _zipcode(value: object) -> str | None:
    text = str(value or "").strip()
    return text if len(text) == 5 and text.isdigit() else None


async def _site_to_bundle(
    row: Mapping[str, Any],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
) -> FeatureBundle | None:
    content_id = str(row.get("contentId") or "").strip()
    name = normalize_korean_text(str(row.get("facltNm") or "") or None)
    if not content_id or name is None:
        return None
    manage_status = str(row.get("manageSttus") or "").strip()
    if manage_status not in _LOADED_STATUSES:
        return None
    raw_data: dict[str, Any] = dict(row)
    coord = _coordinate(row)
    road_text, legal_text = _split_address(row.get("addr1"))

    geo: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        geo = await reverse_geocoder(coord)
    bjd_code = geo.bjd_code if geo is not None else None
    sigungu_code = (geo.sigungu_code if geo is not None else None) or extract_sigungu_code(
        bjd_code
    )
    sido_code = (
        (geo.sido_code if geo is not None else None)
        or extract_sido_code(bjd_code)
        or (sigungu_code[:2] if sigungu_code else None)
    )
    address = Address(
        road=road_text or (geo.road if geo is not None else None),
        legal=legal_text or (geo.legal if geo is not None else None),
        admin=geo.admin if geo is not None else None,
        bjd_code=bjd_code,
        admin_dong_code=geo.admin_dong_code if geo is not None else None,
        sigungu_code=sigungu_code,
        sido_code=sido_code,
        road_name_code=geo.road_name_code if geo is not None else None,
        zipcode=(geo.zipcode if geo is not None else None) or _zipcode(row.get("zipcode")),
        sido_name=geo.sido_name if geo is not None else None,
        sigungu_name=geo.sigungu_name if geo is not None else None,
    )

    category = gocamping_category(row.get("induty"))
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=_PROVIDER_NAME,
        dataset_key=DATASET_KEY_TOURAPI_GOCAMPING,
        source_entity_type=GOCAMPING_ENTITY_TYPE,
        source_entity_id=content_id,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=bjd_code,
        kind=FeatureKind.PLACE.value,
        category=category,
        source_type=f"{_PROVIDER_NAME}:{DATASET_KEY_TOURAPI_GOCAMPING}",
        source_natural_key=content_id,
    )
    phone = normalize_phone_number(str(row.get("tel") or "") or None)
    facility_info: dict[str, Any] = {
        "gocamping_content_id": content_id,
        # 영업 상태(원문 ``운영``·``휴장``) — 휴장은 은퇴가 아니다(결정 10 개정).
        "manage_status": manage_status,
        "induty": _text(row, "induty"),
        "location_class": _text(row, "lctCl"),
        "address_detail": normalize_korean_text(str(row.get("addr2") or "") or None),
        "homepage_url": http_url(row.get("homepage")),
        "reservation_url": http_url(row.get("resveUrl")),
        "attribution": GOCAMPING_ATTRIBUTION,
        "modified_time": _text(row, "modifiedtime"),
        VISITOR_INFO_KEY: gocamping_visitor_info(row),
    }
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=content_id,
        kind=FeatureKind.PLACE,
        name=name,
        coord=coord,
        address=address,
        category=category,
        marker_icon=mapbox_maki_icon_or_none(category) or _DEFAULT_ICON,
        marker_color=GOCAMPING_MARKER_COLOR,
        detail=PlaceDetail(
            feature_id=feature_id,
            place_kind=GOCAMPING_PLACE_KIND,
            phones=[phone] if phone else [],
            facility_info={k: v for k, v in facility_info.items() if v is not None},
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(_PROVIDER_NAME),
        dataset_key=DATASET_KEY_TOURAPI_GOCAMPING,
        source_entity_type=GOCAMPING_ENTITY_TYPE,
        source_entity_id=content_id,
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


async def gocamping_sites_to_bundles(
    rows: Iterable[Mapping[str, Any]],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """고캠핑 원문 행 → place ``FeatureBundle``(자연키 ``contentId``, 운영 중인 곳만).

    역지오코딩으로 법정동 코드를 채운다. 같은 ``contentId``가 두 번 오면(페이지 경계에서 목록이
    밀린 경우) payload hash가 작은 쪽 하나만 남긴다(결정적).
    """
    geocoder = cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    chosen: dict[str, FeatureBundle] = {}
    order: list[str] = []
    for row in rows:
        bundle = await _site_to_bundle(row, fetched_at=fetched_at, reverse_geocoder=geocoder)
        if bundle is None:
            continue
        key = bundle.source_record.source_entity_id
        kept = chosen.get(key)
        if kept is None:
            order.append(key)
            chosen[key] = bundle
        elif bundle.source_record.raw_payload_hash < kept.source_record.raw_payload_hash:
            chosen[key] = bundle
    return [chosen[key] for key in order]
