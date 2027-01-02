"""``kortravelmap.providers.krheritage`` — 국가유산청 → place/area/event 변환.

`python-krheritage-api`(국가유산청 Open API) typed model을 본 라이브러리 ``Feature``
계약으로 정규화한다 (ADR-034 provider ⑥, 8단계). ADR-006 — provider client/model을
직접 쓰고 본 모듈은 **순수 async 변환 함수**만 둔다.

입력 계약 (ADR-006, knps/datagokr 패턴 동일): 본 모듈은 krheritage를 import하지
않고 **structural Protocol**(`KrHeritageItem`/`KrHeritageEvent`)로 입력 shape만
의존한다. ``KrHeritageItem``은 provider 실모델 ``krheritage.models.
HeritageDetail``(#380, ADR-044 재정렬 — 복합키는 ``key`` 중첩, 명칭은
``name_ko``, 지정일은 ``designated_at`` 문자열)을 **필드명 그대로** 만족한다.

kind 판정 (``docs/etl/krheritage-feature-etl.md §4``)
------------------------------------------------
``Feature.kind='area'``는 실제 Polygon/MultiPolygon 경계 geometry가 있을 때만 만든다.
provider ``HeritageDetail``에는 경계 필드가 없으므로 현재 사적/명승도 좌표만 있으면
``place``로 적재한다. 향후 GIS 보강(``geom_wkt``/GeoJSON ``geometry``)이 함께 들어오면
그때 ``area``로 승격하고 ``Feature.geom`` + ``AreaDetail.area_square_meters``를 채운다.

feature_id는 bjd_code 의존(ADR-009)이라 변환 함수는 async이고 reverse_geocoder 또는
address_resolver가 주입되면 feature_id 계산 전에 await해 ``Address``(bjd_code)를
채운다.

ADR 참조
--------
- ADR-002 — 순수 async 변환 함수
- ADR-006 — provider 직접 사용 (wrapper class 금지), 구조 Protocol 입력
- ADR-009 — ``make_feature_id`` 결정적 생성 (bjd_code 의존)
- ADR-012 — ``Coordinate``는 WGS84; area 대표 좌표 = geometry centroid
- ADR-034 — provider 구현 순서 (krheritage는 8단계)
- ADR-044 — 데이터 정합성·GIS 파싱 1차 책임은 provider 라이브러리
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Protocol, runtime_checkable

from shapely.geometry import shape as shapely_shape

from kortravelmap.category import PlaceCategoryCode, get_category, is_known_category_code
from kortravelmap.core.address import normalize_korean_text, normalize_phone_number
from kortravelmap.core.events import has_required_event_details
from kortravelmap.core.geometry import (
    AREA_GEOMETRY_TYPES,
    GeometryError,
    geometry_area_square_meters,
    normalize_geometry,
)
from kortravelmap.core.ids import (
    make_feature_id,
    make_payload_hash,
    make_source_record_key,
)
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.core.venue_match import (
    VenueMatch,
    VenueResolver,
    sido_family,
    sigungu_root,
    split_venue_names,
)
from kortravelmap.dto import (
    VISITOR_INFO_KEY,
    Address,
    AreaDetail,
    Coordinate,
    EventDetail,
    Feature,
    FeatureBundle,
    FeatureFileSource,
    FeatureKind,
    FeatureQualityState,
    PlaceDetail,
    PlaceVisitorInfo,
    SourceLink,
    SourceRecord,
    SourceRole,
    UnverifiedPlaceImage,
)
from kortravelmap.dto.provider_field_presence import ProviderFieldPresence
from kortravelmap.geocoding import (
    AddressGeocoder,
    AddressResolver,
    ReverseGeocoder,
    cached_address_resolver,
    cached_reverse_geocoder,
    geocode_missing_coordinate,
)

__all__ = [
    "KrHeritageItem",
    "KrHeritageItemKey",
    "KrHeritageEvent",
    "heritage_items_to_bundles",
    "heritage_events_to_bundles",
    "heritage_event_program_key",
    "is_legacy_heritage_event_key",
    "cached_venue_resolver",
    "HERITAGE_EVENT_PROGRAM_KEY_PREFIX",
    "classify_heritage_kind",
    "resolve_heritage_category",
    "is_cancelled_heritage",
    "is_visitable_heritage",
    "PROVIDER_NAME",
    "DATASET_KEY_HERITAGE",
    "DATASET_KEY_EVENT",
    "EVENT_SOURCE_ENTITY_TYPE",
    "DATASET_KEY_EXTENDED_HERITAGE",
    "DESIGNATED_HERITAGE_KINDS",
    "EXTENDED_HERITAGE_KINDS",
    "HERITAGE_CLASSIFIED_KINDS",
    "HERITAGE_MARKER_COLOR",
    "HERITAGE_NAME_NORMALIZER_REVISION",
    "HERITAGE_SOURCE_ENTITY_TYPE",
]


PROVIDER_NAME: Final[str] = "python-krheritage-api"
"""canonical provider name (ADR-024)."""

DATASET_KEY_HERITAGE: Final[str] = "krheritage_heritage_features"
DATASET_KEY_EXTENDED_HERITAGE: Final[str] = "krheritage_extended_heritages"
"""민속·등록·시도 지정 종목. 먼저 받던 종목과 job·은퇴 범위·실패가 섞이지 않게 나눈다."""
DATASET_KEY_EVENT: Final[str] = "krheritage_event_list"

_HERITAGE_ENTITY_TYPE: Final[str] = "heritage"
HERITAGE_SOURCE_ENTITY_TYPE: Final[str] = _HERITAGE_ENTITY_TYPE
_EVENT_ENTITY_TYPE: Final[str] = "heritage_event"
EVENT_SOURCE_ENTITY_TYPE: Final[str] = _EVENT_ENTITY_TYPE
"""행사 ``SourceRecord.source_entity_type`` — 적재 asset의 retire 범위 지정에 쓴다."""

HERITAGE_NAME_NORMALIZER_REVISION: Final[str] = "krheritage-name-v1"
_HERITAGE_NAME_PRESENCE: Final[ProviderFieldPresence] = ProviderFieldPresence(
    normalizer_revision=HERITAGE_NAME_NORMALIZER_REVISION,
    supplied_fields=frozenset({"core.name"}),
)

HERITAGE_MARKER_COLOR: Final[str] = "P-07"
"""국가유산 marker color (보라/자홍 계열, docs §4-pre)."""

_EVENT_MARKER_ICON: Final[str] = "star"

# category 코드 → maki override (docs/etl/krheritage-feature-etl.md §4-pre).
_HERITAGE_MAKI: Final[dict[str, str]] = {
    "01070100": "religious-buddhist",  # 전통사찰
    "01070200": "castle",  # 궁궐·왕릉
    "01070300": "monument",  # 사적·기념물
    "01070400": "village",  # 한옥·민속마을
    "01070000": "monument",  # 미분류 유산
}

# 유산 대분류 category fallback.
_HERITAGE_CATEGORY: Final[str] = "01070000"  # TOURISM_HERITAGE
_NATURAL_LANDSCAPE_CATEGORY: Final[str] = "01020000"  # 자연경관
_WATERFALL_CAVE_CATEGORY: Final[str] = "01020400"  # 폭포·동굴

# 종목코드(ccbaKdcd)는 국가유산청 목록 응답의 ccmaName으로 확인했다(2027-01-02).
_KDCD_HISTORIC_SITE: Final[str] = "13"  # 사적
_KDCD_SCENIC_SITE: Final[str] = "15"  # 명승
_KDCD_NATURAL_MONUMENT: Final[str] = "16"  # 천연기념물
_KDCD_LOCAL_NATURAL: Final[str] = "55"  # 시도자연유산
# 자연유산법의 자연유산은 명승과 천연기념물, 시도자연유산이다.
_KDCD_NATURAL_HERITAGE: Final[frozenset[str]] = frozenset(
    {_KDCD_SCENIC_SITE, _KDCD_NATURAL_MONUMENT, _KDCD_LOCAL_NATURAL}
)
# 이름으로 폭포·동굴을 가린 뒤 자연경관 대분류로 보내는 종목.
_KDCD_NATURAL_LANDSCAPE: Final[frozenset[str]] = frozenset(
    {_KDCD_NATURAL_MONUMENT, _KDCD_LOCAL_NATURAL}
)
EXTENDED_HERITAGE_KINDS: Final[Mapping[str, str]] = {
    _KDCD_LOCAL_NATURAL: "시도자연유산",
    "18": "국가민속문화유산",
    "24": "시도민속문화유산",
    "79": "국가등록유산",
    "23": "시도기념물",
    "31": "문화유산자료",
    "21": "시도유형문화유산",
}
"""따로 된 자료(:data:`DATASET_KEY_EXTENDED_HERITAGE`)로 받는 종목과 이름.

받는 순서이기도 하다. 작은 종목이 앞이라 시간 안에 많은 종목을 끝낸다.

책·그림·불상처럼 찾아갈 자리가 없는 것이 많아 상세의 유형분류로 거른다. 먼저 받던 종목은 저장된
장소가 바뀌지 않게 거르지 않는다.
"""
HERITAGE_CLASSIFIED_KINDS: Final[frozenset[str]] = frozenset(EXTENDED_HERITAGE_KINDS)
DESIGNATED_HERITAGE_KINDS: Final = ("11", "12", "13", "15", "16", *EXTENDED_HERITAGE_KINDS)
"""자리가 있는 지정 유산의 종목 전체. 무형유산(17·22 등)은 뺀다."""
# 상세 유형분류 4단계(대·중·소·세)의 원천 필드 이름.
_CLASSIFICATION_FIELDS: Final[tuple[str, ...]] = (
    "gcodeName",
    "bcodeName",
    "mcodeName",
    "scodeName",
)
_MOVABLE_GROUPS: Final[frozenset[str]] = frozenset({"유물", "기록유산"})
# 대분류가 유물·기록유산이어도 바깥에 서 있는 것: 석불, 비석, 석장승.
_OUTDOOR_SUBGROUPS: Final[frozenset[str]] = frozenset({"석조", "금석각류", "민간신앙조각"})
# 국가무형유산 / 시도무형유산 / 이북5도 무형유산
_KDCD_INTANGIBLE: Final[frozenset[str]] = frozenset({"17", "22", "80"})
# GIS 경계가 있으면 area로 만드는 종목.
_KDCD_AREA_CAPABLE: Final[frozenset[str]] = _KDCD_NATURAL_HERITAGE | {_KDCD_HISTORIC_SITE}

# "굴참나무"·"굴거리나무"를 동굴로 읽지 않도록 "굴"은 이름이 끝나는 자리에서만 센다.
_WATERFALL_CAVE_NAME: Final[re.Pattern[str]] = re.compile(r"폭포|동굴|굴(?=$|[\s,()·]|[과와] )")


# -- 입력 Protocol ------------------------------------------------------------


@runtime_checkable
class KrHeritageItemKey(Protocol):
    """국가유산 복합 자연키 shape — provider ``krheritage.models.HeritageKey``.

    cha/khs OpenAPI는 단일 id 대신 종목코드+지정번호+시도코드 3-tuple이
    식별자다. provider가 ``natural_key``(``"11-00010000-11"`` 형태)를 제공한다.
    """

    @property
    def ccba_kdcd(self) -> str:
        """종목코드 (11 국보 / 12 보물 / 13 사적 / 15 명승 / 16 천연기념물 / 17 국가무형…)."""
        ...

    @property
    def ccba_asno(self) -> str:
        """지정번호."""
        ...

    @property
    def ccba_ctcd(self) -> str:
        """시도 코드."""
        ...

    @property
    def natural_key(self) -> str:
        """``ccbaKdcd-ccbaAsno-ccbaCtcd`` 결합 자연키 (provider 제공)."""
        ...


@runtime_checkable
class KrHeritageItem(Protocol):
    """국가유산 1건(place/area)의 입력 shape — provider ``HeritageDetail`` 정합.

    ADR-044 재정렬 (#380): provider 실모델 ``krheritage.models.HeritageDetail``
    (``SearchKindOpenapiDt``, ``HeritageSummary`` 상속)을 필드명 그대로 만족한다.
    종전 Protocol의 top-level ``ccba_*``/``name``/``heritage_type``/
    ``designated_date``/``geom_wkt``/``raw``는 provider에 없던 발명 shape였다.

    ``geom_wkt``(GIS 경계 WKT)는 Protocol에서 제거 — provider model에 해당
    필드가 없다. GIS 경계 보강(`gis_spca`/`gis_3070426`)은 후속 wiring에서
    별도 입력으로 재도입한다.

    provider model에 raw 보존 필드가 없으므로(``HeritageDetail``은 raw 미보유)
    ``SourceRecord.raw_data``는 본 모듈이 Protocol 필드에서 구성한다.

    선택 필드 ``images``(provider ``HeritageDetail.images`` — ``HeritageImage``의
    ``sn``·``image_url``·``image_nuri``·``description``)는 Protocol 멤버가 아니라 ``getattr``로
    읽는다. provider ``details()``는 채우지 않고, 적재(``fetch_krheritage_items``)가 설정이 켜져
    있을 때만 이미지 목록을 받아 붙인다(ADR-126 개정 2026-11-29).
    """

    @property
    def key(self) -> KrHeritageItemKey:
        """복합 자연키 (``HeritageKey`` 중첩)."""
        ...

    @property
    def name_ko(self) -> str:
        """국가유산 국문 명칭 (``ccbaMnm1``). 정규화 후 비면 해당 row skip."""
        ...

    @property
    def category(self) -> str | None:
        """유형 텍스트 (``ccmaName``) — category 분류 보조."""
        ...

    @property
    def region(self) -> str | None:
        """시도명 (``ccbaCtcdNm``) — 소재지 fallback 텍스트."""
        ...

    @property
    def sigungu(self) -> str | None:
        """시군구명 (``ccsiName``) — 소재지 fallback 텍스트."""
        ...

    @property
    def longitude(self) -> Decimal | float | None:
        """경도 (WGS84)."""
        ...

    @property
    def latitude(self) -> Decimal | float | None:
        """위도 (WGS84)."""
        ...

    @property
    def location_text(self) -> str | None:
        """소재지 상세 주소 텍스트 (``ccbaLcad``, detail 전용)."""
        ...

    @property
    def designated_at(self) -> str | None:
        """지정일 문자열 (``ccbaAsdt``, ``YYYYMMDD``) — 방어적 파싱."""
        ...

    @property
    def owner(self) -> str | None:
        """관리자/관리기관 (``ccbaAdmin``).

        provider가 ``HeritageDetail.manager``를 삭제하고 부모
        ``HeritageSummary.owner``(같은 alias ``ccbaAdmin``)로 일원화했다.
        이름만 바뀌었고 값 의미는 같다.
        """
        ...

    @property
    def image_url(self) -> str | None:
        """대표 이미지 URL (``imageUrl``). 있으면 ``file_sources``로 변환."""
        ...

    @property
    def content(self) -> str | None:
        """설명문 (``content`` — provider가 HTML을 걷은 본문). place 방문 안내의 소개문(ADR-126)."""
        ...


@runtime_checkable
class KrHeritageEvent(Protocol):
    """무형유산/행사 1건(event)의 입력 shape (`selectEventListOpenapi`)."""

    @property
    def sn(self) -> str | None:
        """provider event id (자연키). live 일부 row는 빈 값 — title 기반
        fallback 자연키 파생 (#380)."""
        ...

    @property
    def title(self) -> str | None:
        """행사명. ``sn``과 함께 모두 비면 해당 row skip."""
        ...

    @property
    def starts_on(self) -> date | None:
        """행사 시작일."""
        ...

    @property
    def ends_on(self) -> date | None:
        """행사 종료일."""
        ...

    @property
    def place(self) -> str | None:
        """개최 장소."""
        ...

    @property
    def tel_name(self) -> str | None:
        """문의 전화."""
        ...

    @property
    def address(self) -> str | None:
        """장소 주소 텍스트."""
        ...

    @property
    def longitude(self) -> Decimal | float | None:
        """경도 (WGS84). 없을 수 있음."""
        ...

    @property
    def latitude(self) -> Decimal | float | None:
        """위도 (WGS84)."""
        ...

    @property
    def main_image(self) -> str | None:
        """대표 이미지 URL (``mainImage``). 있으면 ``file_sources``로 변환."""
        ...

    @property
    def raw(self) -> dict[str, Any]:
        """원천 row 전체."""
        ...


# -- 분류 helper --------------------------------------------------------------


def _classification(item: object) -> tuple[str, str, str, str]:
    """상세 유형분류 (대, 중, 소, 세). 없는 단계는 빈 문자열."""
    values = [_text_attr(item, name) or "" for name in _CLASSIFICATION_FIELDS]
    return values[0], values[1], values[2], values[3]


def is_cancelled_heritage(item: KrHeritageItem) -> bool:
    """새로 더한 종목에서 지정이 해제된 행인가(``ccbaCncl`` = ``Y``, 목록·상세 공통)."""
    kdcd = (item.key.ccba_kdcd or "").strip()
    return kdcd in HERITAGE_CLASSIFIED_KINDS and _text_attr(item, "ccbaCncl") == "Y"


def is_visitable_heritage(item: KrHeritageItem) -> bool:
    """찾아갈 수 있는 국가유산인가 — 상세의 유형분류로 판단한다.

    새로 더한 종목만 본다. 등록문화유산의 동산과, 대분류가 유물·기록유산인 것은 뺀다. 석불·비석·
    석장승은 대분류가 유물·기록유산이어도 자리에 서 있으므로 원천 좌표가 있으면 남긴다. 분류가
    비어 있으면 거를 근거가 없어 남긴다.
    """
    if (item.key.ccba_kdcd or "").strip() not in HERITAGE_CLASSIFIED_KINDS:
        return True
    group, _middle, minor, _detail = _classification(item)
    if minor.startswith("동산"):
        return False
    if group not in _MOVABLE_GROUPS:
        return True
    outdoors = minor in _OUTDOOR_SUBGROUPS or "마애" in (item.name_ko or "")
    return outdoors and _coord_from(item.longitude, item.latitude) is not None


def _text_attr(item: object, *names: str) -> str | None:
    """optional provider 확장 필드에서 비어 있지 않은 문자열을 읽는다."""
    for name in names:
        value = getattr(item, name, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _geometry_mapping_from(value: object) -> Mapping[str, Any] | None:
    """GeoJSON geometry mapping 또는 provider ``GeoGeometry`` 객체를 mapping으로 정규화."""
    if isinstance(value, Mapping):
        return value
    geom_type = getattr(value, "type", None)
    coordinates = getattr(value, "coordinates", None)
    if isinstance(geom_type, str) and coordinates is not None:
        return {"type": geom_type, "coordinates": coordinates}
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        if isinstance(dumped, Mapping):
            return dumped
    return None


def _geojson_area_wkt(value: object) -> str | None:
    """GeoJSON Polygon/MultiPolygon geometry → WKT. 비면/비면적은 ``None``."""
    geometry = _geometry_mapping_from(value)
    if geometry is None:
        return None
    geom_type = geometry.get("type")
    if geom_type not in AREA_GEOMETRY_TYPES:
        return None
    try:
        wkt = shapely_shape(dict(geometry)).wkt
    except (TypeError, ValueError, AttributeError):
        return None
    return str(wkt)


def _area_geometry_wkt(item: KrHeritageItem) -> str | None:
    """provider가 보강해 준 경계 geometry를 WKT로 읽는다.

    현행 ``HeritageDetail``에는 경계 필드가 없지만, GIS 보강 record가 함께 들어오면
    ``geom_wkt``/``geometry_wkt``/GeoJSON ``geometry`` 중 하나로 전달될 수 있다.
    """
    wkt = _text_attr(item, "geom_wkt", "geometry_wkt", "wkt")
    if wkt is not None:
        return wkt
    geometry = getattr(item, "geometry", None)
    if geometry is not None:
        return _geojson_area_wkt(geometry)
    geojson = getattr(item, "geojson", None)
    if geojson is not None:
        return _geojson_area_wkt(geojson)
    return None


def _normalize_area_wkt(raw_wkt: str | None) -> tuple[str, Coordinate, Decimal] | None:
    """이미 읽어 둔 경계 WKT를 검증하고 (WKT, centroid, 면적)을 반환한다.

    원천 WKT를 호출자가 한 번만 읽도록(``_area_geometry_wkt``) 분리한 변형이다.
    같은 record를 여러 번 변환할 때 GEOS 파싱 중복을 피한다 (#546).
    """
    if raw_wkt is None:
        return None
    try:
        geom_wkt, centroid = normalize_geometry(
            raw_wkt, allowed_types=AREA_GEOMETRY_TYPES
        )
    except GeometryError:
        return None
    return geom_wkt, centroid, geometry_area_square_meters(geom_wkt)


def _normalized_area_geometry(item: KrHeritageItem) -> tuple[str, Coordinate, Decimal] | None:
    """Polygon/MultiPolygon 경계를 검증하고 (WKT, centroid, 면적)을 반환한다."""
    return _normalize_area_wkt(_area_geometry_wkt(item))


def classify_heritage_kind(item: KrHeritageItem) -> FeatureKind:
    """``key.ccba_kdcd`` → FeatureKind (docs/etl/krheritage-feature-etl.md §4).

    사적/명승/천연기념물이어도 Polygon/MultiPolygon 경계가 없으면 ``place``다.
    좌표만 있는 record를 ``area``로 만들면 지도/API에서 면 feature가 point로
    노출되기 때문이다.
    """
    kdcd = (item.key.ccba_kdcd or "").strip()
    if kdcd in _KDCD_AREA_CAPABLE and _normalized_area_geometry(item) is not None:
        return FeatureKind.AREA
    return FeatureKind.PLACE  # 국보/보물/등록/무형/경계 없는 사적·명승·천연기념물


def resolve_heritage_category(item: KrHeritageItem) -> str:
    """유산 유형 → category 코드 (docs/etl/krheritage-feature-etl.md §4-pre).

    자연유산(명승·천연기념물) 가운데 폭포와 동굴은 이름으로 가려 ``01020400``으로 보낸다.
    그 밖의 천연기념물·시도자연유산은 나무·서식지·지질이라 자연경관 대분류다. 새로 더한 종목은
    상세 유형분류의 자연유산·주거건축을 먼저 본다. 나머지는
    명칭(``name_ko``)/유형 텍스트(``category``=ccmaName)의 키워드를 우선 보고,
    없으면 종목코드로 fallback.
    """
    kdcd = (item.key.ccba_kdcd or "").strip()
    if kdcd in _KDCD_NATURAL_HERITAGE and _WATERFALL_CAVE_NAME.search(
        normalize_korean_text(item.name_ko) or ""
    ):
        return _WATERFALL_CAVE_CATEGORY
    if kdcd in _KDCD_NATURAL_LANDSCAPE:
        return _NATURAL_LANDSCAPE_CATEGORY
    if kdcd in HERITAGE_CLASSIFIED_KINDS:
        group, middle, minor, _detail = _classification(item)
        if group == "자연유산":
            return _NATURAL_LANDSCAPE_CATEGORY
        if (middle, minor) == ("주거생활", "주거건축"):
            return "01070400"  # TOURISM_HERITAGE_HANOK_FOLK_VILLAGE
    text = f"{item.name_ko or ''} {item.category or ''}"
    if any(token in text for token in ("사찰", "전통사찰", "사지")):
        return "01070100"  # TOURISM_HERITAGE_TEMPLE
    if any(token in text for token in ("궁궐", "왕릉", "행궁", "태실", "능원")):
        return "01070200"  # TOURISM_HERITAGE_PALACE_ROYAL_TOMB
    if any(token in text for token in ("민속마을", "한옥", "전통마을", "고택")):
        return "01070400"  # TOURISM_HERITAGE_HANOK_FOLK_VILLAGE
    if kdcd in (_KDCD_HISTORIC_SITE, _KDCD_SCENIC_SITE) or any(
        token in text for token in ("사적", "명승", "유적", "기념물")
    ):
        return "01070300"  # TOURISM_HERITAGE_HISTORIC_SITE
    return _HERITAGE_CATEGORY  # TOURISM_HERITAGE (미분류)


def _maki_for(category: str) -> str:
    """category → maki icon (유산 override 우선, 없으면 카탈로그/​fallback)."""
    override = _HERITAGE_MAKI.get(category)
    if override is not None:
        return override
    if is_known_category_code(category):
        return get_category(category).mapbox_maki_icon or "monument"
    return "monument"


def _place_kind(item: KrHeritageItem) -> str:
    kdcd = (item.key.ccba_kdcd or "").strip()
    if kdcd in _KDCD_NATURAL_HERITAGE:
        return "natural_heritage"
    if kdcd in _KDCD_INTANGIBLE:
        return "intangible_heritage_venue"
    return "heritage_site"


def _area_kind(item: KrHeritageItem) -> str:
    return (
        "natural_heritage_area"
        if (item.key.ccba_kdcd or "").strip() in _KDCD_NATURAL_HERITAGE
        else "heritage_area"
    )


def _natural_key(item: KrHeritageItem) -> str:
    """place/area 자연키 = provider ``key.natural_key`` (``ccbaKdcd-ccbaAsno-ccbaCtcd``)."""
    return item.key.natural_key


def _parse_designated_at(value: str | None) -> date | None:
    """``ccbaAsdt``(``YYYYMMDD`` 류) → ``date`` 방어적 파싱 (불량/공백은 None)."""
    digits = "".join(char for char in (value or "") if char.isdigit())
    if len(digits) != 8:
        return None
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None


def _heritage_location_text(item: KrHeritageItem) -> str | None:
    """소재지 텍스트 — ``location_text``(detail) 우선, 없으면 ``region+sigungu``."""
    location = normalize_korean_text(item.location_text)
    if location is not None:
        return location
    parts = [
        part
        for part in (
            normalize_korean_text(item.region),
            normalize_korean_text(item.sigungu),
        )
        if part
    ]
    return " ".join(parts) if parts else None


def _coord_from(
    lon: Decimal | float | None, lat: Decimal | float | None
) -> Coordinate | None:
    """lon/lat → ``Coordinate`` (없거나 한국 경계 밖이면 ``None``)."""
    if lon is None or lat is None:
        return None
    try:
        return Coordinate(lon=Decimal(str(lon)), lat=Decimal(str(lat)))
    except (ValueError, ArithmeticError):
        return None


def _merge_address(geo: Address | None, location_text: str | None) -> Address:
    """reverse geocoding 결과(geo)에 원천 소재지 텍스트를 보강한 ``Address``."""
    loc = normalize_korean_text(location_text)
    if geo is None:
        return Address(legal=loc)
    if geo.legal is None and loc is not None:
        return geo.model_copy(update={"legal": loc})
    return geo


# -- place/area 변환 ----------------------------------------------------------


def _image_file_sources(
    *,
    feature_id: str,
    source_record_key: str,
    dataset_key: str,
    image_url: str | None,
    alt_text: str | None,
) -> list[FeatureFileSource]:
    """대표 이미지 URL → ``[FeatureFileSource]`` (없으면 빈 list).

    국가유산 미디어(이미지)를 load 시 객체 저장소 업로드 대상으로 담는다
    (docs/architecture/feature-files-rustfs.md). 단일 대표 이미지 → role='primary'.
    """
    url = (image_url or "").strip()
    if not url:
        return []
    return [
        FeatureFileSource(
            feature_id=feature_id,
            source_url=url,
            role="primary",
            display_order=0,
            file_type="image",
            alt_text=alt_text,
            provider=normalize_provider_name(PROVIDER_NAME),
            dataset_key=dataset_key,
            source_record_key=source_record_key,
        )
    ]


HERITAGE_ATTRIBUTION: Final[str] = "국가유산청, www.khs.go.kr"
"""국가유산청 저작권정책의 출처 표시 예시 그대로."""


def _heritage_description(content: object) -> str | None:
    """provider가 이미 정리한 설명문(``clean_html_text`` — 태그 제거 후 entity 해제)을 그대로 쓴다.

    다시 태그 정리를 거치면 ``<삼국유사>`` 같은 본문 꺾쇠가 지워진다. 앞뒤 공백만 걷는다 — 상한을
    넘으면 :class:`PlaceVisitorInfo`가 잘라 ``truncated_fields``에 남긴다.
    """
    if not isinstance(content, str):
        return None
    return content.strip() or None


_IMAGE_URL_MAX: Final[int] = 2048
_IMAGE_CODE_MAX: Final[int] = 64
_UNVERIFIED_IMAGES_MAX: Final[int] = 30


def _clean_image_url(value: object) -> str | None:
    """원천 이미지 URL — http(s)·공백 없음·길이 안이면 그대로, 아니면 None(그 이미지만 뺀다)."""
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not 8 <= len(url) <= _IMAGE_URL_MAX or any(ch.isspace() for ch in url):
        return None
    if not url.startswith(("http://", "https://")):  # PlaceImage 계열 URL 패턴과 같게(소문자)
        return None
    return url


def _stripped(value: object) -> str | None:
    """앞뒤 공백만 걷는다. 자르지 않는다 — 상한 처리는 ``PlaceVisitorInfo``가 한 곳에서 한다
    (``truncated_fields``, ADR-126 개정 2026-11-29)."""
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _source_license_code(value: object) -> str | None:
    """``imageNuri`` 원값. 64자를 넘는 값은 코드가 아니라 자르지 않고 비운다(원값은 raw에)."""
    code = _stripped(value)
    return code if code is not None and len(code) <= _IMAGE_CODE_MAX else None


def _source_images(item: KrHeritageItem) -> list[Any]:
    """provider ``HeritageDetail.images``(``HeritageImage`` 목록, 없으면 빈 목록)."""
    images = getattr(item, "images", None)
    return list(images) if isinstance(images, list | tuple) else []


def _heritage_unverified_images(item: KrHeritageItem) -> list[UnverifiedPlaceImage]:
    """대표 이미지(``imageUrl``) + 이미지 목록 → 유형 미확인 이미지(원본 URL 참조, 순서 유지).

    대표 이미지가 있으면 맨 앞이다. 목록에 같은 URL이 있으면 그 행의 이름·``imageNuri``를 쓰고,
    목록에서는 다시 넣지 않는다. 나머지는 목록(응답 문서) 순서다. 모양이 이상한 URL은 그 이미지만
    뺀다 — 장소 하나의 이미지 하나 때문에 적재가 깨지지 않게.
    """
    listed: list[tuple[str, str | None, str | None]] = []
    for image in _source_images(item):
        url = _clean_image_url(getattr(image, "image_url", None))
        if url is None:
            continue
        listed.append(
            (
                url,
                _stripped(getattr(image, "description", None)),
                _source_license_code(getattr(image, "image_nuri", None)),
            )
        )
    ordered: list[tuple[str, str | None, str | None]] = []
    representative = _clean_image_url(getattr(item, "image_url", None))
    if representative is not None:
        match = next((row for row in listed if row[0] == representative), None)
        ordered.append(match or (representative, None, None))
    seen = {row[0] for row in ordered}
    for row in listed:
        if row[0] not in seen:
            seen.add(row[0])
            ordered.append(row)
    return [
        UnverifiedPlaceImage(
            url=url,
            caption=caption,
            attribution=HERITAGE_ATTRIBUTION,
            source_license_code=code,
        )
        for url, caption, code in ordered[:_UNVERIFIED_IMAGES_MAX]
    ]


def _heritage_image_raw(item: KrHeritageItem) -> list[dict[str, Any]]:
    """이미지 목록 원값(감사용, 응답 문서 순서) — provider 필드 이름 그대로."""
    return [
        {
            "sn": getattr(image, "sn", None),
            "image_url": getattr(image, "image_url", None),
            "image_nuri": getattr(image, "image_nuri", None),
            "description": getattr(image, "description", None),
        }
        for image in _source_images(item)
    ]


def _heritage_visitor_info(
    item: KrHeritageItem, *, include_unverified_images: bool
) -> PlaceVisitorInfo:
    """설명문(+ 설정이 켜져 있으면 유형 미확인 이미지) → 방문 안내(원문 그대로).

    국가유산 이미지는 ``images``(공공누리 유형 확인)에 담지 않는다 — 이미지 API의 ``imageNuri``
    값(``A/F``·``B/F``·``C/F``·``D/F``)이 어떤 공공누리 유형인지 국가유산청 문서로 확인하지
    못했다(ADR-126, fail-closed). 소유자 결정(2026-11-29, 내부 테스트 단계 한정)으로
    ``include_unverified_images``가 참일 때만 ``unverified_images``에 원천 코드 원값과 함께 담는다.
    관람시간·관람료는 이 API에 없다.
    """
    return PlaceVisitorInfo(
        source="krheritage",
        attribution=HERITAGE_ATTRIBUTION,
        description=_heritage_description(getattr(item, "content", None)),
        unverified_images=(
            _heritage_unverified_images(item) if include_unverified_images else []
        ),
    )


async def _heritage_item_to_bundle(
    item: KrHeritageItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
    address_geocoder: AddressGeocoder | None = None,
    include_unverified_images: bool = False,
) -> FeatureBundle | None:
    # 명칭 없는 row는 Feature를 만들 수 없어 skip (#374 축제 패턴, #380).
    name = normalize_korean_text(item.name_ko)
    if not name:
        return None

    # 경계 WKT는 record당 한 번만 읽고, normalize 결과(WKT/centroid/면적)도
    # 한 번만 계산해 kind 결정·geom_wkt 보존·AreaDetail에 재사용한다 (#546 —
    # 이전에는 _area_geometry_wkt + normalize_geometry가 record당 ~3회 호출됐다).
    raw_boundary_wkt = _area_geometry_wkt(item)
    area_geometry = _normalize_area_wkt(raw_boundary_wkt)
    kdcd = (item.key.ccba_kdcd or "").strip()
    kind = (
        FeatureKind.AREA
        if kdcd in _KDCD_AREA_CAPABLE and area_geometry is not None
        else FeatureKind.PLACE
    )
    category = resolve_heritage_category(item)
    natural_key = _natural_key(item)
    location_text = _heritage_location_text(item)

    # provider model에 raw 보존 필드가 없어 Protocol 필드에서 구성한다 (#380).
    raw_data: dict[str, Any] = {
        "ccba_kdcd": item.key.ccba_kdcd,
        "ccba_asno": item.key.ccba_asno,
        "ccba_ctcd": item.key.ccba_ctcd,
        "name_ko": item.name_ko,
        "category": item.category,
        "region": item.region,
        "sigungu": item.sigungu,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "location_text": item.location_text,
        "designated_at": item.designated_at,
        "manager": item.owner,
        "image_url": item.image_url,
    }
    content = getattr(item, "content", None)
    if content is not None:  # 없으면 키를 두지 않는다(옛 payload hash 유지)
        raw_data["content"] = content
    # 이미지를 담는 적재(설정 on — fetcher가 장소마다 목록을 받았다)는 받은 목록을 빈 목록까지
    # 기록한다. provider ``HeritageDetail.images`` 기본값도 빈 tuple이라 "받았는데 비었다"와
    # "받지 않았다"를 값으로 가를 수 없다 — 그래서 기록 여부를 설정에 묶는다. 켜고 끈 상태가
    # payload hash에 실려, 대표 이미지만 있는 장소도 켤 때 다시 쓰이고 끌 때 저장값에서
    # 지워진다. 끈 적재는 키가 없다(옛 payload hash).
    if include_unverified_images:
        raw_data["images"] = _heritage_image_raw(item)
    if raw_boundary_wkt is not None:
        raw_data["geom_wkt"] = raw_boundary_wkt
    if kdcd in HERITAGE_CLASSIFIED_KINDS:
        raw_data["classification"] = list(_classification(item))
        # 다른 기관의 글이 이 유산을 가리킬 때 쓰는 번호다. 종목·지정번호로 만들어 낼 수 없다.
        raw_data["link_number"] = (getattr(item, "model_extra", None) or {}).get("ccbaCpno")

    coord: Coordinate | None
    if area_geometry is not None and kind is FeatureKind.AREA:
        geom_wkt, coord, area_square_meters = area_geometry
    else:
        geom_wkt = None
        area_square_meters = None
        # 원천 좌표가 없으면("0.0" 포함) 소재지가 번지까지 있을 때 주소 좌표로 메운다
        # (#1459 §4 — 운영 국가유산 place 1,338건이 좌표 없이 적재됐다).
        # 소재지는 도로명일 수도 지번일 수도 있어 두 형식으로 묻는다.
        coord = await geocode_missing_coordinate(
            _coord_from(item.longitude, item.latitude),
            Address(road=location_text, legal=location_text),
            address_geocoder,
        )

    # bjd_code는 feature_id 전에 채워야 함 (ADR-009).
    geo: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        geo = await reverse_geocoder(coord)
    if (geo is None or geo.bjd_code is None) and address_resolver is not None:
        resolved = await address_resolver(Address(legal=location_text))
        if resolved is not None and resolved.bjd_code is not None:
            geo = resolved
    address = _merge_address(geo, location_text)
    bjd_code = address.bjd_code

    dataset_key = (
        DATASET_KEY_EXTENDED_HERITAGE
        if kdcd in HERITAGE_CLASSIFIED_KINDS
        else DATASET_KEY_HERITAGE
    )
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=PROVIDER_NAME,
        dataset_key=dataset_key,
        source_entity_type=_HERITAGE_ENTITY_TYPE,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=bjd_code,
        kind=kind.value,
        category=category,
        source_type=f"{PROVIDER_NAME}:{dataset_key}",
        source_natural_key=natural_key,
    )

    designated = _parse_designated_at(item.designated_at)
    detail_payload: dict[str, Any] = {
        "heritage_kind_code": (item.key.ccba_kdcd or "").strip(),
        "heritage_type": normalize_korean_text(item.category),
        "designated_date": designated.isoformat() if designated is not None else None,
    }
    detail: PlaceDetail | AreaDetail
    if kind is FeatureKind.AREA:
        detail = AreaDetail(
            feature_id=feature_id,
            area_kind=_area_kind(item),
            boundary_source=_text_attr(item, "boundary_source", "geometry_source")
            or "krheritage_gis",
            area_square_meters=area_square_meters,
            administrative_office=normalize_korean_text(item.owner),
            payload=detail_payload,
        )
    else:
        detail = PlaceDetail(
            feature_id=feature_id,
            place_kind=_place_kind(item),
            facility_info={
                VISITOR_INFO_KEY: _heritage_visitor_info(
                    item, include_unverified_images=include_unverified_images
                )
            },
            payload={**detail_payload, "manager": normalize_korean_text(item.owner)},
        )

    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=kind,
        name=name,
        coord=coord,
        address=address,
        category=category,
        marker_icon=_maki_for(category),
        marker_color=HERITAGE_MARKER_COLOR,
        geom=geom_wkt,
        detail=detail,
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(PROVIDER_NAME),
        dataset_key=dataset_key,
        source_entity_type=_HERITAGE_ENTITY_TYPE,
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
    file_sources = _image_file_sources(
        feature_id=feature_id,
        source_record_key=source_record_key,
        dataset_key=dataset_key,
        image_url=getattr(item, "image_url", None),
        alt_text=name,
    )
    return FeatureBundle(
        feature=feature,
        source_record=source_record,
        source_link=source_link,
        file_sources=file_sources,
        # 검증된 이름만 선언한다. 파생 분류/Geo/DTO 기본값의 존재를 추측하지 않는다.
        provider_field_presence=_HERITAGE_NAME_PRESENCE,
    )


async def heritage_items_to_bundles(
    items: Iterable[KrHeritageItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
    address_geocoder: AddressGeocoder | None = None,
    include_unverified_images: bool = False,
) -> list[FeatureBundle]:
    """국가유산 items → place/area ``FeatureBundle`` 리스트.

    Parameters
    ----------
    items
        ``KrHeritageItem`` Protocol 만족 iterable — provider ``HeritageDetail``
        (``iter_all_details``)이 그대로 만족한다 (ADR-044, #380).
    fetched_at
        provider 호출 시각 (KST aware, ADR-019).
    reverse_geocoder
        좌표 → ``Address`` async 역지오코더 (``kortravelmap.geocoding``). 주입하면
        feature_id 계산 전에 bjd_code를 채워 'global' bucket을 벗어난다 (ADR-009).
        중복 좌표는 ``cached_reverse_geocoder``로 1회만 호출.
    address_resolver
        주소 → ``Address`` async 보강 geocoder. 좌표 reverse 결과에 bjd_code가 없을
        때 소재지 텍스트로 kor-travel-geo ``/v2/geocode``를 호출한다.
    address_geocoder
        주소 → 좌표 async 정지오코더. place row의 원천 좌표가 없고 소재지가 번지까지 있을 때만
        부른다(#1459 §4). 여러 번 부르는 호출자는 ``cached_address_geocoder``로 감싸 넘긴다.
    include_unverified_images
        참이면 대표 이미지(``image_url``)와 이미지 목록(선택 필드 ``images``)을 공공누리 유형
        미확인 이미지로 ``visitor_info.unverified_images``에 담는다(ADR-126 개정 2026-11-29 —
        내부 테스트 단계 한정). 기본 거짓(fail-closed). 적재는 운영 설정
        ``allow_unverified_heritage_images``를 넘긴다. 참이면 ``raw_data["images"]``에 받은 목록을
        (빈 목록까지) 남겨 켜고 끈 상태가 payload hash에 실리고, 거짓이면 키가 없다(옛 hash).
        Map은 호스트를 제한하지 않고 원천 URL을 그대로 낸다 — 표시 호스트 허용은 소비자 몫이다.

    Returns
    -------
    list[FeatureBundle]
        입력 순서 유지. ``key.ccba_kdcd``로 place/area 분기
        (`classify_heritage_kind`). 명칭(``name_ko``)이 정규화 후 빈 row는
        skip — 결과 길이가 입력보다 짧을 수 있다 (#374 패턴).
    """
    geocoder = (
        cached_reverse_geocoder(reverse_geocoder)
        if reverse_geocoder is not None
        else None
    )
    resolver = (
        cached_address_resolver(address_resolver)
        if address_resolver is not None
        else None
    )
    bundles: list[FeatureBundle] = []
    for item in items:
        bundle = await _heritage_item_to_bundle(
            item,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
            address_resolver=resolver,
            address_geocoder=address_geocoder,
            include_unverified_images=include_unverified_images,
        )
        if bundle is not None:
            bundles.append(bundle)
    return bundles


# -- event 변환 ---------------------------------------------------------------


def _event_text(
    event: KrHeritageEvent, attrs: tuple[str, ...], raw_keys: tuple[str, ...]
) -> str | None:
    """event 문자열 필드 — provider 속성을 먼저, 비면 원천 row(``raw``)의 원 철자 키를 본다.

    2026-10-22 prod 첫 적재(5306/5306 ``missing_address``)의 원인은 provider가 실제 응답
    필드명(``seqNo``/``sDate``/``sido``/``gugun`` …)이 아닌 이름을 파싱해 ``sn``·
    ``address``·``starts_on``이 전부 ``None``이었던 것이다. provider 수정 전후 모두에서 같은
    값을 내도록 속성(``getattr`` — 수정 전에는 없다)과 원 payload 키를 함께 본다. 그래야
    provider bump 전후로 자연키가 바뀌지 않는다(바뀌면 같은 행사가 두 feature가 된다).
    """
    for name in attrs:
        value = getattr(event, name, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raw = getattr(event, "raw", None)
    if isinstance(raw, Mapping):
        for key in raw_keys:
            value = raw.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, int):
                return str(value)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _event_sn(event: KrHeritageEvent) -> str | None:
    """provider 행사 번호 — ``sn``, 비면 원 응답의 ``seqNo``."""
    return _event_text(event, ("sn",), ("sn", "seqNo"))


def _parse_event_date(value: object) -> date | None:
    """``YYYYMMDD``/ISO 날짜 → ``date``. provider 수정본의 파싱 규칙과 같다(불가능한 값은 None)."""
    if isinstance(value, date):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        pass
    digits = "".join(ch for ch in value if ch.isdigit())
    if len(digits) != 8:
        return None
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None


def _event_date(event: KrHeritageEvent, attr: str, raw_keys: tuple[str, ...]) -> date | None:
    """행사 날짜 — provider 속성, 비면 원 응답 키(``sDate``/``eDate``)."""
    value = getattr(event, attr, None)
    if isinstance(value, date):
        return value
    raw = getattr(event, "raw", None)
    if isinstance(raw, Mapping):
        for key in raw_keys:
            parsed = _parse_event_date(raw.get(key))
            if parsed is not None:
                return parsed
    return None


def _event_starts_on(event: KrHeritageEvent) -> date | None:
    return _event_date(event, "starts_on", ("sDate", "startDate"))


def _event_ends_on(event: KrHeritageEvent) -> date | None:
    return _event_date(event, "ends_on", ("eDate", "endDate"))


def _event_detail_ends_on(event: KrHeritageEvent) -> date | None:
    """``EventDetail``에 실을 종료일 — 시작일보다 앞서면 비운다.

    상류에 종료일이 시작일보다 앞선 row가 있다(2026-10-22 prod: ``2026-09-28``~``2026-09-08``).
    ``EventDetail``은 이를 거부하므로 그대로 두면 row 하나가 job 전체를 실패시킨다. 어느 쪽이
    틀렸는지 알 수 없어 종료일만 비우고 시작일은 남긴다. 자연키(``occurrence_key``)는 원 값을
    그대로 쓴다 — provider 계약과 같아야 하기 때문이다.
    """
    starts_on = _event_starts_on(event)
    ends_on = _event_ends_on(event)
    if starts_on is not None and ends_on is not None and ends_on < starts_on:
        return None
    return ends_on


def _event_place(event: KrHeritageEvent) -> str | None:
    """개최 장소 — ``place``, 비면 원 응답 ``subDesc``(provider 수정본의 ``place``)."""
    return _event_text(event, ("place",), ("subDesc", "siteName"))


def _event_tel(event: KrHeritageEvent) -> str | None:
    return _event_text(event, ("tel_name",), ("contact", "telName"))


def _event_main_image(event: KrHeritageEvent) -> str | None:
    return _event_text(event, ("main_image",), ("mainImageTemp", "mainImage"))


def _event_address_text(event: KrHeritageEvent) -> str | None:
    """행사 주소 텍스트 — ``address``, 비면 ``sido`` + ``gugun``(시도·시군구명).

    실제 행사 목록 응답에는 상세 주소 필드가 없고 시도/시군구명만 있다. 좌표는 없으므로
    만들지 않는다 — 이 텍스트는 ``Address.legal``(위치 단서)로만 쓰인다.
    """
    address = normalize_korean_text(event.address)
    if address:
        return address
    parts = [
        part
        for part in (
            normalize_korean_text(_event_text(event, ("sido",), ("sido",))),
            normalize_korean_text(_event_text(event, ("gugun",), ("gugun",))),
        )
        if part
    ]
    return " ".join(parts) or None


def _event_title(event: KrHeritageEvent) -> str | None:
    """행사명 — ``title``, 비면 원 응답 ``subTitle``."""
    return normalize_korean_text(_event_text(event, ("title",), ("subTitle", "title")))


def _event_group(event: KrHeritageEvent) -> str | None:
    """주관 단체 — 원 응답 ``groupName``."""
    return normalize_korean_text(_event_text(event, ("group_name",), ("groupName",)))


def _event_region(event: KrHeritageEvent) -> tuple[str | None, str | None]:
    """원 응답의 시도·시군구 이름(``sido``/``gugun``)."""
    return (
        normalize_korean_text(_event_text(event, ("sido",), ("sido",))),
        normalize_korean_text(_event_text(event, ("gugun",), ("gugun",))),
    )


def _event_schedule_text(event: KrHeritageEvent) -> str | None:
    """회차 일정 문구 — 원 응답 ``subDate``("10월 22일 ~ 24일(총3회)/ 10시 ~ 17시")."""
    return normalize_korean_text(_event_text(event, ("schedule_text",), ("subDate",)))


_DERIVED_COORDINATE_SOURCES: Final[frozenset[str]] = frozenset(
    {"venue_feature", "address_geocode"}
)

HERITAGE_EVENT_PROGRAM_KEY_PREFIX: Final[str] = "program::"
"""묶은 행사(프로그램) 자연키 접두. 이 접두가 없는 현재 자연키는 회차별 옛 키다(#1468 D)."""


def _program_key_fields(event: KrHeritageEvent) -> tuple[str, ...] | None:
    """한 행사(프로그램)를 가르는 값 — 행사명·주관 단체·지역·장소.

    원천은 **회차마다 한 행**이고(``sDate``/``eDate``가 회차), 같은 행사가 ``seqNo``를 바꿔 여러
    번 등록되기도 한다(2026-11-10 prod: 5,286행 = 행사 1,316개, 한 행사·한 날짜에 최대 23행).
    그래서 날짜와 ``seqNo``는 키에 넣지 않는다. 행사명이 없으면 ``seqNo``로 가른다 — 이름 없는
    행끼리 장소가 같다고 한 행사로 접지 않는다. 둘 다 없으면 None(skip).
    """
    title = _event_title(event)
    sn = _event_sn(event)
    if not title and not sn:
        return None
    fields: tuple[str, ...] = (
        title or "",
        _event_group(event) or "",
        _event_address_text(event) or "",
        normalize_korean_text(_event_place(event)) or "",
    )
    if not title:
        fields = (*fields, f"sn:{sn}")
    return fields


def heritage_event_program_key(event: KrHeritageEvent) -> str | None:
    """행사 한 행 → 묶은 행사의 결정적 자연키(``program::<sha256 앞 32자>``).

    입력 값(정규화한 행사명·단체·지역·장소)이 같으면 언제나 같은 키다. 이 키가
    ``provider_feature_identities``에 묶여 같은 ``feature_id``(uuid)를 낸다(ADR-098).
    """
    fields = _program_key_fields(event)
    if fields is None:
        return None
    material = "\x1f".join(fields).encode("utf-8")
    return HERITAGE_EVENT_PROGRAM_KEY_PREFIX + hashlib.sha256(material).hexdigest()[:32]


def is_legacy_heritage_event_key(source_entity_id: str) -> bool:
    """회차별 옛 자연키(``seqNo::시작일::종료일`` 또는 ``행사명::시작일::장소``)인가."""
    return not source_entity_id.startswith(HERITAGE_EVENT_PROGRAM_KEY_PREFIX)


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _sn_sort_key(sn: str) -> tuple[int, int, str]:
    return (0, int(sn), sn) if sn.isdecimal() and sn.isascii() else (1, 0, sn)


def _session_sort_key(event: KrHeritageEvent) -> tuple[str, str, tuple[int, int, str], str]:
    starts = _event_starts_on(event)
    ends = _event_ends_on(event)
    return (
        starts.isoformat() if starts is not None else "",
        ends.isoformat() if ends is not None else "",
        _sn_sort_key(_event_sn(event) or ""),
        _canonical_json(dict(getattr(event, "raw", {}) or {})),
    )


def _venue_address_text(piece: str, sido: str | None, gugun: str | None) -> str:
    """장소 조각 → 정지오코딩할 주소 문장. 조각이 이미 시도·시군구로 시작하면 겹쳐 붙이지 않는다."""
    words = piece.split()
    first = words[0] if words else ""
    if first and sido and first in {sido, sido_family(sido)}:
        return piece
    if first and sido and sigungu_root(first) == sigungu_root(gugun):
        return f"{sido} {piece}"
    return " ".join(part for part in (sido, gugun, piece) if part and part != "-")


async def _program_coordinate(
    events: list[KrHeritageEvent],
    *,
    venue: str | None,
    venue_resolver: VenueResolver | None,
    address_geocoder: AddressGeocoder | None,
) -> tuple[Coordinate | None, dict[str, Any]]:
    """행사 좌표 — 원천 좌표, 장소 이름이 가리키는 장소 Feature, 장소 주소 정지오코딩 순.

    두 번째 값은 ``EventDetail.payload``에 남길 출처 표시다.
    """
    for event in events:
        coord = _coord_from(event.longitude, event.latitude)
        if coord is not None:
            return coord, {"coordinate_source": "provider"}
    sido, gugun = _event_region(events[0])
    pieces = split_venue_names(venue)
    if venue_resolver is not None:
        for piece in pieces:
            match = await venue_resolver(piece, sido, gugun)
            if match is not None:
                return match.coord, {
                    "coordinate_source": "venue_feature",
                    "venue_feature_id": match.feature_id,
                    "venue_feature_name": match.matched_name,
                }
    if address_geocoder is not None:
        for piece in pieces:
            text_value = _venue_address_text(piece, sido, gugun)
            coord = await geocode_missing_coordinate(
                None, Address(road=text_value, legal=text_value), address_geocoder
            )
            if coord is not None:
                return coord, {"coordinate_source": "address_geocode"}
    return None, {}


def _session_payload(events: list[KrHeritageEvent]) -> dict[str, Any]:
    """회차·일정 상세 — 회차 기간(중복 제거, 시간순), ``seqNo``들, 일정 문구들."""
    sessions: list[dict[str, str | None]] = []
    seen: set[tuple[str | None, str | None]] = set()
    seq_nos: set[str] = set()
    schedules: set[str] = set()
    for event in events:
        starts = _event_starts_on(event)
        ends = _event_detail_ends_on(event)
        pair = (
            starts.isoformat() if starts is not None else None,
            ends.isoformat() if ends is not None else None,
        )
        if pair not in seen:
            seen.add(pair)
            sessions.append({"starts_on": pair[0], "ends_on": pair[1]})
        sn = _event_sn(event)
        if sn:
            seq_nos.add(sn)
        schedule = _event_schedule_text(event)
        if schedule:
            schedules.add(schedule)
    return {
        "sessions": sessions,
        "seq_nos": sorted(seq_nos, key=_sn_sort_key),
        "schedule_texts": sorted(schedules),
    }


async def _program_to_bundle(
    natural_key: str,
    events: list[KrHeritageEvent],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
    address_geocoder: AddressGeocoder | None,
    venue_resolver: VenueResolver | None,
) -> FeatureBundle:
    events = sorted(events, key=_session_sort_key)
    first = events[0]
    venue = normalize_korean_text(_event_place(first))
    coord, coord_payload = await _program_coordinate(
        events,
        venue=venue,
        venue_resolver=venue_resolver,
        address_geocoder=address_geocoder,
    )
    geo: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        geo = await reverse_geocoder(coord)
    if coord_payload.get("coordinate_source") in _DERIVED_COORDINATE_SOURCES and (
        geo is None or geo.bjd_code is None
    ):
        # 원천이 준 점이 아니라 이름·주소로 빌린 점이다. reverse가 법정동을 확인하지 못하면
        # 버린다 — 확인 못 한 빌린 점 하나가 strict 주소 검증으로 적재 전체를 멈추게 하지
        # 않도록(좌표 없는 행사는 종전처럼 지역 텍스트로 적재된다). 다음 적재가 다시 시도한다.
        coord, coord_payload, geo = None, {}, None
    address_text = _event_address_text(first)
    if (geo is None or geo.bjd_code is None) and address_resolver is not None:
        resolved = await address_resolver(Address(legal=address_text))
        if resolved is not None and resolved.bjd_code is not None:
            geo = resolved
    address = _merge_address(geo, address_text)

    raw_rows: list[dict[str, Any]] = []
    seen_rows: set[str] = set()
    for event in events:
        raw = dict(getattr(event, "raw", {}) or {})
        encoded = _canonical_json(raw)
        if raw and encoded not in seen_rows:
            seen_rows.add(encoded)
            raw_rows.append(raw)
    raw_data: dict[str, Any] = {"sessions": raw_rows}
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=PROVIDER_NAME,
        dataset_key=DATASET_KEY_EVENT,
        source_entity_type=_EVENT_ENTITY_TYPE,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=address.bjd_code,
        kind=FeatureKind.EVENT.value,
        category=_HERITAGE_CATEGORY,
        source_type=f"{PROVIDER_NAME}:{DATASET_KEY_EVENT}",
        source_natural_key=natural_key,
    )

    starts = [s for s in (_event_starts_on(e) for e in events) if s is not None]
    ends = [d for d in (_event_detail_ends_on(e) for e in events) if d is not None]
    starts_on = min(starts) if starts else None
    ends_on = max(ends) if ends else None
    if starts_on is not None and ends_on is not None and ends_on < starts_on:
        ends_on = None  # 시작일 없는 행의 종료일만 남은 경우 — EventDetail은 역순을 거부한다.
    name = _event_title(first) or _event_sn(first) or natural_key
    tel = next((t for t in (normalize_phone_number(_event_tel(e)) for e in events) if t), None)
    payload: dict[str, Any] = {**_session_payload(events), **coord_payload}
    group = _event_group(first)
    if group:
        payload["group_name"] = group
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=FeatureKind.EVENT,
        name=name,
        coord=coord,
        address=address,
        category=PlaceCategoryCode.TOURISM_EVENT.value,
        marker_icon=_EVENT_MARKER_ICON,
        marker_color=HERITAGE_MARKER_COLOR,
        detail=EventDetail(
            feature_id=feature_id,
            event_kind="heritage_event",
            starts_on=starts_on,
            ends_on=ends_on,
            venue_name=venue,
            tel=tel,
            content_id=natural_key,
            payload=payload,
        ),
    )
    if not has_required_event_details(feature.detail):
        feature = feature.model_copy(update={"quality_state": FeatureQualityState.QUARANTINED})
    source_record = SourceRecord(
        provider=normalize_provider_name(PROVIDER_NAME),
        dataset_key=DATASET_KEY_EVENT,
        source_entity_type=_EVENT_ENTITY_TYPE,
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
    file_sources = _image_file_sources(
        feature_id=feature_id,
        source_record_key=source_record_key,
        dataset_key=DATASET_KEY_EVENT,
        image_url=next((u for u in (_event_main_image(e) for e in events) if u), None),
        alt_text=name,
    )
    return FeatureBundle(
        feature=feature,
        source_record=source_record,
        source_link=source_link,
        file_sources=file_sources,
    )


def cached_venue_resolver(resolver: VenueResolver) -> VenueResolver:
    """``VenueResolver``를 ``(조각, 시도, 시군구)``로 메모이즈한다(``None`` 결과 포함).

    적재 변환은 저장값 재사용(ADR-116) 때문에 같은 입력으로 여러 번 돈다 — 변환 **밖에서** 한 번
    감싸 넘기면 pass마다 DB를 다시 읽지 않는다.
    """
    cache: dict[tuple[str, str | None, str | None], VenueMatch | None] = {}

    async def _cached(piece: str, sido: str | None, gugun: str | None) -> VenueMatch | None:
        key = (piece, sido, gugun)
        if key not in cache:
            cache[key] = await resolver(piece, sido, gugun)
        return cache[key]

    return _cached


async def heritage_events_to_bundles(
    events: Iterable[KrHeritageEvent],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
    address_geocoder: AddressGeocoder | None = None,
    venue_resolver: VenueResolver | None = None,
) -> list[FeatureBundle]:
    """국가유산 행사 회차 행들 → 행사(프로그램)마다 event ``FeatureBundle`` 하나(#1468 D).

    원천은 회차마다 한 행이다. 같은 행사명·주관 단체·지역·장소의 행을 하나로 묶고
    (:func:`heritage_event_program_key`), 회차 기간·``seqNo``·일정 문구는
    ``EventDetail.payload``(``sessions``·``seq_nos``·``schedule_texts``)에 남긴다. 행사 기간은
    회차 시작일의 최소~종료일의 최대다. ``SourceRecord.raw_data``는 ``{"sessions": [원 행…]}``
    (같은 행이 여러 달 응답에 다시 와도 한 번).

    좌표는 원천 좌표 → ``venue_resolver``(장소 이름이 같은 시군구의 좌표 있는 장소 Feature,
    :func:`kortravelmap.core.venue_match.match_venue`) → ``address_geocoder``(장소 조각에 번지가
    있을 때만, :func:`~kortravelmap.geocoding.geocode_missing_coordinate`) 순이다. 어디서 왔는지는
    ``payload.coordinate_source``(연결한 장소는 ``venue_feature_id``)에 남는다.

    ``sn``도 행사명도 없는 행은 skip. 출력 순서는 각 행사가 처음 나온 순서다.
    """
    geocoder = (
        cached_reverse_geocoder(reverse_geocoder)
        if reverse_geocoder is not None
        else None
    )
    resolver = (
        cached_address_resolver(address_resolver)
        if address_resolver is not None
        else None
    )
    groups: dict[str, list[KrHeritageEvent]] = {}
    for event in events:
        key = heritage_event_program_key(event)
        if key is None:
            continue
        groups.setdefault(key, []).append(event)
    bundles: list[FeatureBundle] = []
    for key, members in groups.items():
        bundles.append(
            await _program_to_bundle(
                key,
                members,
                fetched_at=fetched_at,
                reverse_geocoder=geocoder,
                address_resolver=resolver,
                address_geocoder=address_geocoder,
                venue_resolver=venue_resolver,
            )
        )
    return bundles
