"""``kortravelmap.providers.khoa`` — 해양수산부 해수욕장정보 → FeatureBundle.

``python-khoa-api``(``import khoa``)의 해수욕장정보(``OceanBeachInfo``)를 place
``FeatureBundle``로 정규화한다(ADR-034 보조 dataset). provider client/model은 별도
라이브러리가 제공(ADR-006 — 본 모듈은 변환 순수 함수).

- 해수욕장 → category ``TOURISM_NATURE_BEACH``(01050100, 전용 해수욕장 코드 — DA-D-07),
  place_kind ``beach``. MOIS PROMOTED 슬러그에 해수욕장이 없어 dedup 후보 없음.

provider 모델은 road/jibun 주소 없이 ``sido_name``/``gugun_name`` 행정명 + WGS84
``latitude``/``longitude``만 준다. feature_id가 bjd_code에 의존하므로(ADR-009) 변환은
**async**이고 좌표 reverse로 행정코드를 보강한다(주소 geocode 경로는 도로명이 없어 미사용).

방문 안내(ADR-129): 특징·폭·총연장·관련 사이트·비상연락처를 원문 그대로
``facility_info.visitor_info``(``source="mof_beach"``, 출처 "해양수산부")의 ``beach`` 묶음에
싣는다. 원천 정점명은 "경포"처럼 "해수욕장"을 붙이지 않으므로 표시 이름에만 붙인다 —
자연키(→ feature_id)는 원천 정점명 그대로라 re-key가 없다.

ADR 참조: ADR-006 / ADR-009 / ADR-012 / ADR-019 / ADR-024 / ADR-034 / ADR-126 / ADR-129
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Protocol, runtime_checkable

from kortravelmap.category import (
    PlaceCategoryCode,
    mapbox_maki_icon_or_none,
)
from kortravelmap.core.address import (
    extract_sido_code,
    extract_sigungu_code,
    normalize_korean_text,
)
from kortravelmap.core.ids import (
    make_feature_id,
    make_payload_hash,
    make_source_record_key,
)
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.core.visitor_text import clean_text, http_url
from kortravelmap.dto import (
    VISITOR_INFO_KEY,
    Address,
    BeachProfile,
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
    "OceanBeachInfoItem",
    "beaches_to_bundles",
    "KHOA_PROVIDER_NAME",
    "DATASET_KEY_BEACHES",
    "BEACH_SOURCE_ENTITY_TYPE",
    "BEACH_CATEGORY",
    "BEACH_MARKER_COLOR",
    "BEACH_ATTRIBUTION",
    "BEACH_VISITOR_INFO_SOURCE",
    "BEACH_PROJECTION_VERSION",
    "beach_display_name",
]

KHOA_PROVIDER_NAME: Final[str] = "python-khoa-api"
"""canonical provider name (ADR-024)."""

DATASET_KEY_BEACHES: Final[str] = "khoa_beaches"
BEACH_SOURCE_ENTITY_TYPE: Final[str] = "beach"
"""원천 entity 유형 — snapshot 부재 은퇴(``retire_absent_from_snapshot``)가 이 유형으로 범위를 정한다."""
_BEACH_ENTITY_TYPE: Final[str] = BEACH_SOURCE_ENTITY_TYPE
BEACH_CATEGORY: Final[str] = PlaceCategoryCode.TOURISM_NATURE_BEACH.value
"""``Feature.category`` — 해수욕장(자연명소 > 해수욕장) 01050100.

DA-D-07(2026-06-16): 전용 해수욕장 코드 ``TOURISM_NATURE_BEACH``(01050100)로 정렬.
이전 ``TOURISM_NATURAL_LANDSCAPE_COAST_ISLAND``(01020300, 해안/섬 일반)은 오분류였다.
둘 다 maki ``beach``라 마커는 무변, category 값만 정밀화(feature_id에 category가 박혀
재import 시 1회 re-key)."""
BEACH_PLACE_KIND: Final[str] = "beach"
BEACH_MARKER_COLOR: Final[str] = "P-07"
_DEFAULT_BEACH_ICON: Final[str] = "beach"
BEACH_VISITOR_INFO_SOURCE: Final = "mof_beach"
BEACH_ATTRIBUTION: Final[str] = "해양수산부"
"""방문 안내 출처 표시(원천 제공기관 — data.go.kr 15058519, 이용허락범위 제한 없음)."""
_BEACH_NAME_SUFFIX: Final[str] = "해수욕장"
_TRAILING_PAREN_RE: Final = re.compile(r"^(?P<stem>.*?)\s*(?P<paren>\([^()]*\))$")
_BEACH_ENDING_RE: Final = re.compile(r"(해변|비치|beach)$", re.IGNORECASE)
"""이 말로 **끝나는** 이름은 이미 해수욕장 이름이다("망상해변"·"송정비치"·"Haeundae Beach").
"해변가"·"해변공원"처럼 중간에 든 것은 해수욕장 이름이 아니므로 접미사를 붙인다."""
_VISITOR_RAW_KEYS: Final[tuple[str, ...]] = (
    "beach_width_m",
    "beach_length_m",
    "link_url",
    "link_name",
    "emergency_contact",
)
"""ADR-129에서 raw에 더한 키 — 값이 없으면 넣지 않는다."""
BEACH_PROJECTION_VERSION: Final[str] = "mof-beach-v1"
"""Map 변환 판. ``raw_data["map_projection"]``에 실어 **모든 행의 payload hash를 한 번 바꾼다** —
새 필드가 빈 행도 다시 쓰여 표시 이름(접미사)이 반영된다(ADR-129 결정 3). 변환이 같은 원천 값에서
다른 Feature를 내게 바뀌면 판을 올린다 — ``tests/unit/test_providers_khoa.py``의 판별 지문 표가 이를
강제한다(변환 결과가 바뀌었는데 판이 그대로면 실패)."""
_PLACEHOLDER_TEXT: Final[frozenset[str]] = frozenset({"없음", "미상", "해당없음", "해당 없음"})
"""이 원천에서 값이 아닌 자리표시(실측: ``linkAddr`` "없음"). 공용 ``clean_text``는 "없음"을 뜻 있는
값으로 두지만(휴무 "없음") 특징·사이트 이름·비상연락처의 "없음"은 정보가 아니다."""


def beach_display_name(source_name: str) -> str:
    """원천 정점명 → 표시 이름. "경포" → "경포해수욕장".

    규칙(ADR-129 결정 4): "해수욕장"이 이름 어디든 있거나 "해변"·"비치"·"beach"로 **끝나면**
    그대로 둔다. 끝의 괄호(``"송정(구덕포)"``)는 떼어 판정하고 접미사를 괄호 앞에 붙인다
    (``"송정해수욕장(구덕포)"``). 해양수산부 원천은 정점명만 준다(2026-11-29 prod 275건 전부 접미사
    없음). 자연키는 원천 정점명이라 이 함수는 feature_id에 들어가지 않는다.

    시도와 무관하다 — 원천 ``sido_name``("강원" 약칭)은 "해변"/"해수욕장" 구분을 주지
    않고, 강원 현지 표기도 섞여 있어(일괄 개명 고시 없음) 원천 서비스명·법정 지정 명칭
    "해수욕장"을 붙인다(ADR-129 결정 4 근거 절).
    """
    name = normalize_korean_text(source_name) or source_name
    if not name or _BEACH_NAME_SUFFIX in name:
        return name
    match = _TRAILING_PAREN_RE.match(name)
    stem, paren = (match["stem"], match["paren"]) if match and match["stem"] else (name, "")
    if _BEACH_ENDING_RE.search(stem):
        return name
    return f"{stem}{_BEACH_NAME_SUFFIX}{paren}"


def _beach_text(value: object) -> str | None:
    text = clean_text(value)
    return None if text is None or text in _PLACEHOLDER_TEXT else text


def _meters(value: float | None) -> float | None:
    """원천 폭·길이(m). 0·음수·비정상 값은 "모름"이다(지어내지 않는다)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0 or number > 100_000:
        return None
    return number


def _beach_visitor_info(
    *,
    characteristics: str | None,
    width_m: float | None,
    length_m: float | None,
    related_site_name: str | None,
    related_site_url: str | None,
    emergency_contact: str | None,
) -> PlaceVisitorInfo | None:
    """해수욕장 한 행의 방문 안내(원문 그대로). 담을 것이 없으면 ``None``."""
    url = http_url(related_site_url)
    fields = {
        "characteristics": _beach_text(characteristics),
        "width_m": _meters(width_m),
        "length_m": _meters(length_m),
        # 사이트 이름만 있고 URL이 없으면("없음" 등) 이름도 뜻이 없다 — 연결이 아니다.
        "related_site_name": _beach_text(related_site_name) if url else None,
        "related_site_url": url,
        "emergency_contact": _beach_text(emergency_contact),
    }
    if all(value is None for value in fields.values()):
        return None
    return PlaceVisitorInfo(
        source=BEACH_VISITOR_INFO_SOURCE,
        attribution=BEACH_ATTRIBUTION,
        beach=BeachProfile.model_validate(fields),
    )


@runtime_checkable
class OceanBeachInfoItem(Protocol):
    """해양수산부 해수욕장정보 1 row 입력 shape (``OceanBeachInfo``)."""

    name: str
    """해수욕장명 (``Feature.name``)."""

    sido_name: str
    """시도명 (행정명/자연키 파생)."""

    gugun_name: str | None
    """시군구명 (행정명/자연키 파생)."""

    latitude: float | None
    longitude: float | None

    beach_kind: str | None
    """해변 특징 원문(``beachKnd`` — 예: "모래"). ``facility_info`` + 방문 안내."""

    image_url: str | None
    """대표 이미지 URL (``facility_info``). 이용 조건 미확인이라 방문 안내 이미지가 아니다."""

    beach_width_m: float | None
    """해변 폭(m, ``beachWid`` — 포털 명세 항목 설명 "해변폭(m)")."""

    beach_length_m: float | None
    """해변 총연장(m, ``beachLen`` — 포털 명세 항목 설명 "해변총연장(m)")."""

    link_url: str | None
    """관련 사이트 URL(``linkAddr``)."""

    link_name: str | None
    """관련 사이트 이름(``linkNm``)."""

    emergency_contact: str | None
    """해수욕장 비상연락처(``linkTel``)."""

    raw: Any


async def _beach_to_bundle(
    item: OceanBeachInfoItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
) -> FeatureBundle:
    name = item.name or ""
    coord: Coordinate | None
    if item.latitude is not None and item.longitude is not None:
        coord = Coordinate(lon=Decimal(str(item.longitude)), lat=Decimal(str(item.latitude)))
    else:
        coord = None

    admin_text = (
        " ".join(
            part
            for part in [
                normalize_korean_text(item.sido_name),
                normalize_korean_text(item.gugun_name),
            ]
            if part
        )
        or None
    )

    geo: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        geo = await reverse_geocoder(coord)
    bjd_code = geo.bjd_code if geo is not None else None
    sigungu_code = (
        (geo.sigungu_code if geo is not None else None)
        or extract_sigungu_code(bjd_code)
    )
    sido_code = (
        (geo.sido_code if geo is not None else None) or extract_sido_code(bjd_code)
    )
    address = Address(
        admin=(geo.admin if geo is not None else None) or admin_text,
        bjd_code=bjd_code,
        admin_dong_code=geo.admin_dong_code if geo is not None else None,
        sigungu_code=sigungu_code,
        sido_code=sido_code,
        zipcode=geo.zipcode if geo is not None else None,
        sido_name=(geo.sido_name if geo is not None else None)
        or normalize_korean_text(item.sido_name),
        sigungu_name=(geo.sigungu_name if geo is not None else None)
        or normalize_korean_text(item.gugun_name),
    )

    natural_key = "::".join(
        [
            normalize_korean_text(name) or name,
            normalize_korean_text(item.sido_name) or (item.sido_name or ""),
            normalize_korean_text(item.gugun_name) or (item.gugun_name or ""),
        ]
    )
    raw_data: dict[str, Any] = {
        "name": item.name,
        "sido_name": item.sido_name,
        "gugun_name": item.gugun_name,
        "beach_kind": item.beach_kind,
        "image_url": item.image_url,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        # 방문 안내 원천(ADR-129) — 모델 필드 이름 그대로.
        "beach_width_m": item.beach_width_m,
        "beach_length_m": item.beach_length_m,
        "link_url": item.link_url,
        "link_name": item.link_name,
        "emergency_contact": item.emergency_contact,
        # 변환 판 — 원천 값이 같아도 Map 변환(표시 이름)이 바뀌었으니 모든 행을 한 번 다시 쓴다.
        "map_projection": BEACH_PROJECTION_VERSION,
    }
    # 값 없는 새 원천 키는 raw에 두지 않는다(원천이 주지 않은 값을 null로 지어내지 않는다).
    for key in _VISITOR_RAW_KEYS:
        if raw_data[key] is None:
            del raw_data[key]
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=KHOA_PROVIDER_NAME,
        dataset_key=DATASET_KEY_BEACHES,
        source_entity_type=_BEACH_ENTITY_TYPE,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=bjd_code,
        kind=FeatureKind.PLACE.value,
        category=BEACH_CATEGORY,
        source_type=f"{KHOA_PROVIDER_NAME}:{DATASET_KEY_BEACHES}",
        source_natural_key=natural_key,
    )
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=FeatureKind.PLACE,
        name=beach_display_name(name),
        coord=coord,
        address=address,
        category=BEACH_CATEGORY,
        marker_icon=mapbox_maki_icon_or_none(BEACH_CATEGORY) or _DEFAULT_BEACH_ICON,
        marker_color=BEACH_MARKER_COLOR,
        detail=PlaceDetail(
            feature_id=feature_id,
            place_kind=BEACH_PLACE_KIND,
            facility_info={
                k: v
                for k, v in {
                    "beach_kind": _beach_text(item.beach_kind),
                    "image_url": item.image_url,
                    VISITOR_INFO_KEY: _beach_visitor_info(
                        characteristics=item.beach_kind,
                        width_m=item.beach_width_m,
                        length_m=item.beach_length_m,
                        related_site_name=item.link_name,
                        related_site_url=item.link_url,
                        emergency_contact=item.emergency_contact,
                    ),
                }.items()
                if v is not None
            },
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(KHOA_PROVIDER_NAME),
        dataset_key=DATASET_KEY_BEACHES,
        source_entity_type=_BEACH_ENTITY_TYPE,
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
        feature=feature, source_record=source_record, source_link=source_link
    )


async def beaches_to_bundles(
    items: Iterable[OceanBeachInfoItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """해양수산부 해수욕장정보 items → ``list[FeatureBundle]`` (place, category 01050100).

    provider 모델에 도로명 주소가 없어 좌표 reverse만으로 bjd를 보강한다. 안정 식별자가
    없어 ``name::sido::gugun`` 파생키(ADR-009 ``::``)를 쓴다.
    """
    geocoder = (
        cached_reverse_geocoder(reverse_geocoder)
        if reverse_geocoder is not None
        else None
    )
    return [
        await _beach_to_bundle(item, fetched_at=fetched_at, reverse_geocoder=geocoder)
        for item in items
    ]
