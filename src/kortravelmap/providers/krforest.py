"""``kortravelmap.providers.krforest`` — 산림청 휴양림/수목원 → FeatureBundle.

본 모듈은 ``python-krforest-api``(``import krforest``)의 typed model을 본 라이브러리의
``FeatureBundle``(place)로 정규화한다. provider client + model은 별도 라이브러리가
제공(ADR-006 wrapper 금지: 본 모듈은 변환 순수 함수, client 호출은 호출자가 직접).

지원 dataset (ADR-034 8단계 — MOIS-sibling):

- ``krforest_recreation_forests`` (place) — ``recreation_forests_to_bundles``,
  provider ``python-datagokr-api`` ``recreation_forest.iter_file_pages()``(전국휴양림표준데이터
  15013111 포털 공개 파일, 서비스키 없음). 종전 krforest Open API 경로가 운영 키 403이라
  옮겼다(2026-12-02). dataset key·provider 신원은 ``python-krforest-api`` 그대로다.
- ``krforest_arboretums`` (place) — ``arboretums_to_bundles``,
  provider ``travel.recreation_forest_arboretums()`` (SHP file).

- 휴양림(recreation forest) → category ``LODGING_RECREATION_FOREST``(03030000),
  place_kind ``recreation_forest``. MOIS ``condo_resorts``/``tourist_accommodations``와
  dedup sibling(ADR-034).
- 수목원/식물원(arboretum) → category ``TOURISM_BOTANICAL``(01030000), place_kind
  ``arboretum``. MOIS ``botanical_gardens``와 dedup sibling.

provider 좌표는 WGS84 ``float``(``latitude``/``longitude``)이며, 본 라이브러리는
WGS84만 받는다(ADR-012). ``Coordinate``는 ``Decimal``이므로 ``Decimal(str(x))``로 변환
한다. ``standard_data`` 패턴과 동일하게 변환 함수는 **async**(feature_id가 bjd_code에
의존, ADR-009)이고 좌표 reverse / 주소 geocode로 행정코드를 보강한다.

ADR 참조
--------
- ADR-006 / ADR-009 / ADR-012 / ADR-016 / ADR-019 / ADR-024 / ADR-034
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Protocol, runtime_checkable

from shapely.geometry import shape as shape_geometry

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
from kortravelmap.core.geometry import (
    ROUTE_GEOMETRY_TYPES,
    GeometryError,
    normalize_geometry,
)
from kortravelmap.core.ids import (
    make_feature_id,
    make_payload_hash,
    make_source_record_key,
)
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.core.route_course import (
    CourseSegmentGeometry,
    assemble_course,
    connected_segment_groups,
)
from kortravelmap.core.scoring import haversine_meters
from kortravelmap.core.venue_match import current_sido_name
from kortravelmap.core.visitor_text import clean_text
from kortravelmap.dto import (
    VISITOR_INFO_KEY,
    Address,
    AdminClaimKind,
    AdminEvidence,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    PlaceDetail,
    PlaceVisitorInfo,
    RouteDetail,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.dto.route import ROUTE_TYPE_HIKING_TRAIL, ROUTE_TYPE_TREKKING
from kortravelmap.geocoding import (
    AddressResolver,
    ReverseGeocoder,
    cached_address_resolver,
    cached_reverse_geocoder,
)
from kortravelmap.providers._route_course import (
    CourseAggregate,
    build_course_bundle,
    sorted_unique_texts,
)

__all__ = [
    "ForestSpatialItem",
    "ForestTrailItem",
    "RecreationForestItem",
    "RecreationForestSelection",
    "arboretums_to_bundles",
    "dulle_trails_to_bundles",
    "forest_trails_to_bundles",
    "mountain_trail_courses_to_bundles",
    "mountain_trail_segment_source_ids",
    "mountain_trails_to_bundles",
    "recreation_forest_natural_key",
    "recreation_forests_to_bundles",
    "select_recreation_forest_rows",
    "split_recreation_forest_status",
    # 상수
    "ARBORETUM_CATEGORY",
    "DATASET_KEY_ARBORETUMS",
    "DATASET_KEY_DULLE_TRAILS",
    "DATASET_KEY_MOUNTAIN_TRAILS",
    "MOUNTAIN_TRAIL_COURSE_ENTITY_TYPE",
    "MOUNTAIN_TRAIL_SEGMENT_ENTITY_TYPE",
    "DATASET_KEY_RECREATION_FORESTS",
    "FOREST_ROUTE_CATEGORY",
    "FOREST_ROUTE_MARKER_COLOR",
    "KRFOREST_MARKER_COLOR",
    "KRFOREST_PROVIDER_NAME",
    "RECREATION_FOREST_CATEGORY",
    "RECREATION_FOREST_ENTITY_TYPE",
    "RECREATION_FOREST_PROVINCE_REFILER_CODE",
    "RECREATION_FOREST_REFILE_MAX_DISTANCE_M",
]


# -- 상수 -----------------------------------------------------------------

KRFOREST_PROVIDER_NAME: Final[str] = "python-krforest-api"
"""canonical provider name (ADR-024 ``CANONICAL_PROVIDER_NAMES``)."""

DATASET_KEY_RECREATION_FORESTS: Final[str] = "krforest_recreation_forests"
DATASET_KEY_ARBORETUMS: Final[str] = "krforest_arboretums"
DATASET_KEY_MOUNTAIN_TRAILS: Final[str] = "krforest_mountain_trails"
DATASET_KEY_DULLE_TRAILS: Final[str] = "krforest_dulle_trails"

RECREATION_FOREST_ENTITY_TYPE: Final[str] = "recreation_forest"
_RECREATION_FOREST_ENTITY_TYPE: Final[str] = RECREATION_FOREST_ENTITY_TYPE
_ARBORETUM_ENTITY_TYPE: Final[str] = "arboretum"
MOUNTAIN_TRAIL_SEGMENT_ENTITY_TYPE: Final[str] = "mountain_trail_segment"
MOUNTAIN_TRAIL_COURSE_ENTITY_TYPE: Final[str] = "mountain_trail_course"
"""구간을 이어 만든 등산 코스의 source entity type (ADR-128)."""
_MOUNTAIN_TRAIL_ENTITY_TYPE: Final[str] = MOUNTAIN_TRAIL_SEGMENT_ENTITY_TYPE
_DULLE_TRAIL_ENTITY_TYPE: Final[str] = "dulle_trail_segment"

RECREATION_FOREST_CATEGORY: Final[str] = PlaceCategoryCode.LODGING_RECREATION_FOREST.value
"""``Feature.category`` — 휴양림 03030000."""

ARBORETUM_CATEGORY: Final[str] = PlaceCategoryCode.TOURISM_BOTANICAL.value
"""``Feature.category`` — 수목원·식물원 01030000."""

FOREST_ROUTE_CATEGORY: Final[str] = PlaceCategoryCode.TOURISM_ACTIVITY_TREKKING.value
"""등산로·둘레길 route의 보조 category 01080500."""

RECREATION_FOREST_PLACE_KIND: Final[str] = "recreation_forest"
ARBORETUM_PLACE_KIND: Final[str] = "arboretum"

KRFOREST_MARKER_COLOR: Final[str] = "P-05"
"""산림 계열 marker color (녹색 계열 팔레트, ADR-029 P-01~P-16 범위)."""

FOREST_ROUTE_MARKER_COLOR: Final[str] = "P-06"
"""등산로·둘레길 route marker color."""

_DEFAULT_MARKER_ICON: Final[str] = "park"
"""category maki 매핑이 없을 때의 fallback Maki icon."""


def _maki_for(category: str) -> str:
    """category → Maki icon. 미매핑이면 fallback(``park``)."""
    return mapbox_maki_icon_or_none(category) or _DEFAULT_MARKER_ICON


# -- 입력 Protocol --------------------------------------------------------


@runtime_checkable
class RecreationForestItem(Protocol):
    """전국휴양림표준데이터(15013111) 공개 파일 1행 입력 shape (``PublicRecreationForest``).

    ``python-datagokr-api``의 ``DataGoKrClient.recreation_forest.iter_file_pages()`` 결과
    model이 본 Protocol을 만족한다(필드명 동일 — 원천 컬럼 소문자). 좌표는 WGS84 ``float``.

    종전에는 ``python-krforest-api``의 Open API 경로(``tn_pubr_public_rcrfrst_api``,
    ``StandardRecreationForest``)였다. 그 API가 운영 키로 403이 되어(2026-12-02) 서비스키 없는
    포털 공개 파일로 옮겼다. dataset key·provider 신원(``python-krforest-api``)은 레지스트리
    신원이자 ``feature_id`` 입력이라 그대로 둔다.
    """

    rcrfrst_nm: str | None
    """휴양림명 (``Feature.name``, 자연키)."""

    ctprvn_nm: str | None
    """시도명 (자연키)."""

    rcrfrst_type: str | None
    """휴양림구분(국유림·공유림·사유림) — ``facility_info.forest_type``에 보존."""

    rdnmadr: str | None
    """소재지도로명주소 (``Feature.address.road``). 이 dataset에는 지번주소가 없다."""

    telephone_number: str | None
    """휴양림전화번호 (``PlaceDetail.phones``)."""

    homepage_url: str | None
    """홈페이지 (``PlaceDetail.facility_info``)."""

    latitude: float | None
    """위도 (WGS84)."""

    longitude: float | None
    """경도 (WGS84)."""

    instt_code: str | None
    """제공기관코드 — **휴양림 식별자가 아니다**(2026-12-02 실측 186행에 고유 120개, 한 코드가
    최대 25행). 자연키로 쓰지 않고 ``raw_data.institution_code``에만 남긴다."""

    # -- 방문 안내(ADR-126 — ``facility_info.visitor_info``) --
    aceptnc_co: int | None
    """수용인원수."""
    admfee: str | None
    """입장료 원문."""
    stayng_posbl_yn: str | None
    """숙박가능여부 원문(``Y``/``N``)."""
    main_fclty_nm: str | None
    """주요시설명 원문."""
    reference_date: date | None
    """데이터기준일자."""

    raw: Any
    """provider 원천 dict (``SourceRecord.raw_data``의 ``provider_raw``로 보존)."""


@runtime_checkable
class ForestSpatialItem(Protocol):
    """수목원/식물원 등 산림 공간 point 1건 입력 shape (``ForestSpatialPoint``).

    ``python-krforest-api``의 ``travel.recreation_forest_arboretums()``(SHP) 결과
    model이 본 Protocol을 만족한다.
    """

    name: str | None
    """명칭 (``Feature.name``)."""

    category: str | None
    """provider 분류(``facility_info``에 보존)."""

    address: str | None
    """주소 (``Feature.address.road``)."""

    phone_number: str | None
    homepage_url: str | None
    latitude: float | None
    longitude: float | None

    region_code: str | None
    """행정구역 코드(자연키 파생 보조)."""

    region_name: str | None
    """행정구역명(자연키 파생 보조)."""

    raw: Any


@runtime_checkable
class ForestTrailItem(Protocol):
    """산림청 SHP/GeoJSON/GPX route 1건 입력 shape.

    `python-krforest-api`의 `ForestSpatialFeature`가 이 Protocol을 만족한다.
    공간 파일 파싱·좌표계 변환은 provider 책임이며, map은 WGS84 GeoJSON과
    source natural key를 그대로 받아 `FeatureBundle`로 정규화한다.
    """

    name: str | None
    source_file: str | None
    layer_name: str | None
    geometry_type: str | None
    geometry: Mapping[str, Any] | None
    bbox: tuple[float, float, float, float] | None
    raw: Any


# -- 헬퍼 -----------------------------------------------------------------


def _coord_of(lat: float | None, lon: float | None) -> Coordinate | None:
    """WGS84 ``float`` 좌표 → ``Coordinate``(Decimal). 한 쪽이라도 None이면 None."""
    if lat is None or lon is None:
        return None
    return Coordinate(lon=Decimal(str(lon)), lat=Decimal(str(lat)))


def _derived_key(name: str | None, *parts: str | None) -> str:
    """안정 식별자가 없을 때 name + 보조 part로 자연키 파생(ADR-009 ``::``).

    ``|``는 ADR-009 예약 문자이므로 ``::``를 separator로 쓴다(krex와 동일).
    """
    chunks = [normalize_korean_text(name) or (name or "")]
    chunks.extend((part or "") for part in parts)
    return "::".join(chunks)


_CLAIM_KIND_BY_LENGTH: Final[dict[int, AdminClaimKind]] = {
    10: "bjd",
    8: "emd",
    5: "sigungu",
    2: "sido",
}


def _claim_from_region_code(value: str | None) -> tuple[str, AdminClaimKind] | None:
    """provider payload의 ``region_code``를 ``AdminEvidence`` claim 축으로 바꾼다.

    원천 `python-krforest-api`는 ``_REGION_CODE_KEYS``(``region_code``/``EMD_CD``/
    ``EMNDN_CD``/``STD_SGGCD``/``법정동코드``)를 **우선순위만으로** 읽고 길이·숫자 검증을
    전혀 하지 않는다(`parser.py`의 ``str(value).strip()``). 즉 DBF가 수치 필드면
    ``"4173025000.0"`` 같은 값도 올 수 있고, 자릿수 체계도 데이터셋마다 다를 수 있다.

    `AdminEvidence`의 필드 validator는 그런 값에 **ValueError를 던지므로**, 여기서
    거르지 않으면 asset 전체가 죽는다. 지원 길이(10/8/5/2)와 숫자만 통과시키고 나머지는
    조용히 ``None``으로 떨어뜨린다 — 무장은 관측을 늘리는 일이지 적재를 막는 일이 아니다.

    실측(2026-08-03 prod): arboretum 205건 전량이 8자리 숫자 = ``emd``다.
    """
    if value is None:
        return None
    text = value.strip()
    if not text.isdigit():
        return None
    kind = _CLAIM_KIND_BY_LENGTH.get(len(text))
    if kind is None:
        return None
    return text, kind


async def _resolve_address(
    *,
    coord: Coordinate | None,
    road_text: str | None,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
) -> tuple[Address, Address | None, bool]:
    """좌표 reverse + 주소 geocode로 행정코드를 보강한 ``Address``를 만든다.

    반환: ``(address, reverse_geo, reverse_attempted)``.

    ``reverse_geo``를 **따로** 돌려주는 이유는 `AdminEvidence`의 obs 축이 오직 좌표
    reverse 결과여야 하기 때문이다. 아래 ``geo``는 `address_resolver`(provider 주소
    문자열의 정지오코딩)로도 채워지므로, 그대로 obs로 쓰면 claim_text와 출처가 같아져
    **자기 자신과 비교**하게 된다(`mois.py`가 같은 이유로 분리한다).
    """
    geo: Address | None = None
    reverse_geo: Address | None = None
    reverse_attempted = False
    if coord is not None and reverse_geocoder is not None:
        reverse_attempted = True
        geo = await reverse_geocoder(coord)
        reverse_geo = geo
    if (geo is None or geo.bjd_code is None) and address_resolver is not None:
        resolved = await address_resolver(Address(road=road_text))
        if resolved is not None and resolved.bjd_code is not None:
            geo = resolved
    bjd_code = geo.bjd_code if geo is not None else None
    sigungu_code = (
        (geo.sigungu_code if geo is not None else None)
        or extract_sigungu_code(bjd_code)
    )
    sido_code = (
        (geo.sido_code if geo is not None else None) or extract_sido_code(bjd_code)
    )
    address = Address(
        road=road_text,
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
    return address, reverse_geo, reverse_attempted


def _build_place_bundle(
    *,
    name: str,
    natural_key: str,
    dataset_key: str,
    source_entity_type: str,
    category: str,
    place_kind: str,
    coord: Coordinate | None,
    address: Address,
    phone: str | None,
    facility_info: dict[str, Any],
    raw_data: dict[str, Any],
    raw_address: str | None,
    fetched_at: datetime,
    admin_evidence: AdminEvidence | None = None,
) -> FeatureBundle:
    """공통 place ``FeatureBundle`` 조립(휴양림/수목원 공용).

    ``admin_evidence``는 수목원(arboretums)에서만 채워진다 — 휴양림 payload에는 행정코드
    필드 자체가 없다(원천 ``PublicRecreationForest``의 유일한 코드는 제공기관코드다).
    """
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=KRFOREST_PROVIDER_NAME,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=address.bjd_code,
        kind=FeatureKind.PLACE.value,
        category=category,
        source_type=f"{KRFOREST_PROVIDER_NAME}:{dataset_key}",
        source_natural_key=natural_key,
    )
    normalized_name = normalize_korean_text(name) or name
    phones = [normalize_phone_number(phone)] if normalize_phone_number(phone) else []
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=FeatureKind.PLACE,
        name=normalized_name,
        coord=coord,
        address=address,
        category=category,
        marker_icon=_maki_for(category),
        marker_color=KRFOREST_MARKER_COLOR,
        detail=PlaceDetail(
            feature_id=feature_id,
            place_kind=place_kind,
            phones=phones,
            facility_info={k: v for k, v in facility_info.items() if v is not None},
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(KRFOREST_PROVIDER_NAME),
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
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
        admin_evidence=admin_evidence,
    )


# -- route 변환 -----------------------------------------------------------

_FOREST_ROUTE_SPECS: Final[dict[str, tuple[str, str]]] = {
    DATASET_KEY_MOUNTAIN_TRAILS: (
        ROUTE_TYPE_HIKING_TRAIL,
        _MOUNTAIN_TRAIL_ENTITY_TYPE,
    ),
    DATASET_KEY_DULLE_TRAILS: (ROUTE_TYPE_TREKKING, _DULLE_TRAIL_ENTITY_TYPE),
}


def _forest_route_spec(dataset_key: str) -> tuple[str, str]:
    try:
        return _FOREST_ROUTE_SPECS[dataset_key]
    except KeyError as exc:
        raise KeyError(
            f"krforest route dataset_key가 아님: {dataset_key!r}. "
            f"지원: {sorted(_FOREST_ROUTE_SPECS)}"
        ) from exc


def _forest_route_source_id(
    item: ForestTrailItem,
    *,
    name: str,
    canonical_wkt: str,
) -> str:
    """provider source_id를 우선하고, 구 provider에는 deterministic fallback을 쓴다."""

    # C05A adds `source_id` to the provider model.  The fallback keeps this
    # converter safe while older pins are still used by local preview jobs.
    source_id = getattr(item, "source_id", None)
    if isinstance(source_id, str):
        normalized_source_id = normalize_korean_text(source_id)
        if normalized_source_id is not None:
            return normalized_source_id

    source_file = item.source_file or "unknown-file"
    layer_name = item.layer_name or "unknown-layer"
    geometry_hash = make_payload_hash(
        {"name": name, "source_file": source_file, "layer_name": layer_name, "wkt": canonical_wkt}
    )
    return _derived_key(name, source_file, layer_name, geometry_hash)


def _forest_route_geometry(
    item: ForestTrailItem,
) -> tuple[str, Coordinate, str] | None:
    """provider GeoJSON geometry를 canonical WKT·centroid·type으로 변환한다."""

    geometry = item.geometry
    if not isinstance(geometry, Mapping):
        return None
    try:
        source_geometry = shape_geometry(dict(geometry))
        canonical_wkt, centroid = normalize_geometry(
            source_geometry.wkt,
            allowed_types=ROUTE_GEOMETRY_TYPES,
        )
    except (AttributeError, GeometryError, KeyError, TypeError, ValueError):
        return None
    return canonical_wkt, centroid, source_geometry.geom_type


async def _forest_route_to_bundle(
    item: ForestTrailItem,
    *,
    dataset_key: str,
    route_type: str,
    source_entity_type: str,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
) -> FeatureBundle | None:
    name = normalize_korean_text(item.name)
    if name is None:
        return None

    geometry_result = _forest_route_geometry(item)
    if geometry_result is None:
        return None
    canonical_wkt, coord, geometry_type = geometry_result
    source_id = _forest_route_source_id(item, name=name, canonical_wkt=canonical_wkt)
    address = await reverse_geocoder(coord) if reverse_geocoder is not None else None
    spatial_payload = {
        "source_file": item.source_file,
        "layer_name": item.layer_name,
        "source_id": source_id,
        "geometry_type": geometry_type,
        "geometry_wkt": canonical_wkt,
        "bbox": list(item.bbox) if item.bbox is not None else None,
    }
    raw_data = dict(item.raw) if isinstance(item.raw, Mapping) else {}
    # provider raw에는 geometry가 별도 model field로 있으므로 payload hash에도
    # geometry snapshot을 포함해 선형 geometry 변경을 새 source record로 남긴다.
    raw_data["_kortravelmap_spatial"] = spatial_payload
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=KRFOREST_PROVIDER_NAME,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        source_entity_id=source_id,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        # route identity is provider source-native.  Reverse-geocoder output may
        # change when the route centroid or geocoder version changes, so it must
        # remain display metadata rather than split the same source entity.
        bjd_code=None,
        kind=FeatureKind.ROUTE.value,
        category=FOREST_ROUTE_CATEGORY,
        source_type=f"{KRFOREST_PROVIDER_NAME}:{dataset_key}",
        source_natural_key=source_id,
    )
    # 산림청 등산로 DBF의 거리·상하행 시간·난이도(``PMNTN_*``)는 원천에 있는데도 예전
    # 변환이 버렸다(ADR-128). 구간 route에도 같은 정규 열로 싣는다.
    fields = (
        _mountain_trail_source_fields(raw_data)
        if dataset_key == DATASET_KEY_MOUNTAIN_TRAILS
        else None
    )
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=source_id,
        kind=FeatureKind.ROUTE,
        name=name,
        coord=coord,
        address=address or Address(),
        geom=canonical_wkt,
        category=FOREST_ROUTE_CATEGORY,
        marker_icon=_maki_for(FOREST_ROUTE_CATEGORY),
        marker_color=FOREST_ROUTE_MARKER_COLOR,
        detail=RouteDetail(
            feature_id=feature_id,
            route_type=route_type,
            geometry_source="krforest",
            geometry_status="provided",
            total_distance_meters=(
                Decimal(str(round(fields.distance_m, 1)))
                if fields is not None and fields.distance_m
                else None
            ),
            expected_duration_minutes=(
                fields.ascent_minutes
                if fields is not None and fields.ascent_minutes
                else None
            ),
            difficulty=fields.difficulty if fields is not None else None,
            payload={
                "dataset_key": dataset_key,
                "source_file": item.source_file,
                "layer_name": item.layer_name,
                "source_id": source_id,
                "geometry_type": geometry_type,
                "availability_status_source": "not_available",
                **(
                    {"descent_minutes": fields.descent_minutes}
                    if fields is not None and fields.descent_minutes is not None
                    else {}
                ),
                **(
                    {"duration_basis": "source"}
                    if fields is not None and fields.ascent_minutes
                    else {}
                ),
            },
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(KRFOREST_PROVIDER_NAME),
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        source_entity_id=source_id,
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


async def forest_trails_to_bundles(
    items: Iterable[ForestTrailItem],
    *,
    dataset_key: str,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """산림청 route 공간 피처를 `FeatureBundle`로 정규화한다.

    LineString/MultiLineString만 route로 승격하며 이름 없음·빈/불량 geometry·중복
    source natural key는 결과에서 제외한다. forest.go.kr 파일은 폐쇄·통행 가능
    상태의 실시간 source가 아니므로 운영 상태를 추정하지 않는다.
    """

    route_type, source_entity_type = _forest_route_spec(dataset_key)
    geocoder = (
        cached_reverse_geocoder(reverse_geocoder)
        if reverse_geocoder is not None
        else None
    )
    bundles: list[FeatureBundle] = []
    seen_source_ids: set[str] = set()
    for item in items:
        bundle = await _forest_route_to_bundle(
            item,
            dataset_key=dataset_key,
            route_type=route_type,
            source_entity_type=source_entity_type,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
        )
        if bundle is None:
            continue
        source_id = bundle.source_record.source_entity_id
        if source_id in seen_source_ids:
            continue
        seen_source_ids.add(source_id)
        bundles.append(bundle)
    return bundles


async def mountain_trails_to_bundles(
    items: Iterable[ForestTrailItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """산림청 등산로(`PBD0000041`) route를 변환한다."""

    return await forest_trails_to_bundles(
        items,
        dataset_key=DATASET_KEY_MOUNTAIN_TRAILS,
        fetched_at=fetched_at,
        reverse_geocoder=reverse_geocoder,
    )


def mountain_trail_segment_source_ids(items: Iterable[ForestTrailItem]) -> frozenset[str]:
    """원천 snapshot에 있는 등산로 구간 entity id 전부 — 코스에 묶였든 아니든(ADR-128).

    예전 구간 route 변환(:func:`_forest_route_to_bundle`)이 쓰던 id와 같다: provider ``source_id``가
    있으면 그것, 없으면 이름·geometry의 결정적 fallback. id를 정할 수 없는 행(provider id가 없고
    이름이나 geometry도 없는 행)은 예전에도 Feature가 되지 않았으므로 빠져도 된다. 이 집합 밖의
    구간 Feature는 원천에서 사라진 것이라 코스 적재가 부재 은퇴한다(T-HIKE-COURSE-FOLLOWUP d).
    """
    ids: set[str] = set()
    for item in items:
        provider_id = getattr(item, "source_id", None)
        if isinstance(provider_id, str):
            normalized = normalize_korean_text(provider_id)
            if normalized is not None:
                ids.add(normalized)
                continue
        name = normalize_korean_text(item.name)
        geometry_result = _forest_route_geometry(item) if name is not None else None
        if name is None or geometry_result is None:
            continue
        ids.add(_forest_route_source_id(item, name=name, canonical_wkt=geometry_result[0]))
    return frozenset(ids)


async def dulle_trails_to_bundles(
    items: Iterable[ForestTrailItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """산림청 둘레길(`PBD0000031`) route를 변환한다."""

    return await forest_trails_to_bundles(
        items,
        dataset_key=DATASET_KEY_DULLE_TRAILS,
        fetched_at=fetched_at,
        reverse_geocoder=reverse_geocoder,
    )


# -- 등산 코스 (ADR-128) -------------------------------------------------

_FOREST_DIFFICULTY: Final[dict[str, str]] = {
    "쉬움": "easy",
    "중간": "moderate",
    "어려움": "hard",
}
"""산림청 ``PMNTN_DFFL`` → ``RouteDetail.difficulty``. 원천 실측 값은 이 셋뿐이다
(2026-11 prod 57,047구간: 쉬움 56,107 / 중간 844 / 어려움 21 / 빈 값 75)."""

_DIFFICULTY_RANK: Final[dict[str, int]] = {"easy": 0, "moderate": 1, "hard": 2}


def _raw_number(raw: Mapping[str, Any], key: str) -> float | None:
    """DBF 수치 필드를 float로 읽는다. 문자열("57020.0")·빈 값·음수는 걸러낸다."""
    value = raw.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _raw_minutes(raw: Mapping[str, Any], key: str) -> int | None:
    number = _raw_number(raw, key)
    return None if number is None else round(number)


def _raw_label(raw: Mapping[str, Any], key: str) -> str | None:
    value = raw.get(key)
    return None if value is None else normalize_korean_text(str(value))


@dataclass(frozen=True, slots=True)
class _MountainTrailSourceFields:
    """산림청 등산로 DBF 한 행에서 읽은 원천 속성(``PMNTN_*``)."""

    distance_m: float | None
    """``PMNTN_LT``(km) × 1000. geometry 길이와 중앙 비율 1.000으로 일치한다(실측)."""
    ascent_minutes: int | None
    """``PMNTN_UPPL`` — 상행 소요시간(분). 중앙 17.8분/km."""
    descent_minutes: int | None
    """``PMNTN_GODN`` — 하행 소요시간(분)."""
    difficulty: str | None


def _mountain_trail_source_fields(raw: Mapping[str, Any]) -> _MountainTrailSourceFields:
    length_km = _raw_number(raw, "PMNTN_LT")
    label = _raw_label(raw, "PMNTN_DFFL")
    return _MountainTrailSourceFields(
        distance_m=None if length_km is None else length_km * 1000.0,
        ascent_minutes=_raw_minutes(raw, "PMNTN_UPPL"),
        descent_minutes=_raw_minutes(raw, "PMNTN_GODN"),
        difficulty=_FOREST_DIFFICULTY.get(label) if label is not None else None,
    )


@dataclass(frozen=True, slots=True)
class _MountainTrailSegment:
    source_id: str
    serial: int
    mountain_code: str
    mountain_name: str
    segment_name: str | None
    wkt: str
    bbox_center: tuple[float, float]
    fields: _MountainTrailSourceFields
    raw: dict[str, Any]


def _mountain_trail_segments(items: Iterable[ForestTrailItem]) -> list[_MountainTrailSegment]:
    """산림청 등산로 item을 코스 조립 입력으로 푼다. 산 코드·geometry 없는 행은 버린다."""
    segments: list[_MountainTrailSegment] = []
    seen: set[str] = set()
    for item in items:
        raw = dict(item.raw) if isinstance(item.raw, Mapping) else {}
        mountain_code = _raw_label(raw, "MNTN_CODE")
        mountain_name = _raw_label(raw, "MNTN_NM")
        name = normalize_korean_text(item.name)
        if mountain_code is None or (mountain_name is None and name is None):
            continue
        geometry_result = _forest_route_geometry(item)
        if geometry_result is None:
            continue
        canonical_wkt, _centroid, _geometry_type = geometry_result
        source_id = _forest_route_source_id(
            item, name=name or mountain_name or mountain_code, canonical_wkt=canonical_wkt
        )
        if source_id in seen:
            continue
        seen.add(source_id)
        serial_value = _raw_number(raw, "PMNTN_SN")
        min_x, min_y, max_x, max_y = shape_geometry(dict(item.geometry or {})).bounds
        segments.append(
            _MountainTrailSegment(
                source_id=source_id,
                serial=int(serial_value) if serial_value is not None else 0,
                mountain_code=mountain_code,
                mountain_name=mountain_name or name or mountain_code,
                segment_name=_raw_label(raw, "PMNTN_NM"),
                wkt=canonical_wkt,
                bbox_center=((min_x + max_x) / 2, (min_y + max_y) / 2),
                fields=_mountain_trail_source_fields(raw),
                raw={"source_id": source_id, **raw},
            )
        )
    return segments


def _hardest(difficulties: Sequence[str | None]) -> str | None:
    known = [value for value in difficulties if value is not None]
    if not known:
        return None
    return max(known, key=lambda value: _DIFFICULTY_RANK[value])


def _group_by_mountain(
    segments: Sequence[_MountainTrailSegment],
) -> dict[str, list[_MountainTrailSegment]]:
    grouped: dict[str, list[_MountainTrailSegment]] = defaultdict(list)
    for segment in segments:
        grouped[segment.mountain_code].append(segment)
    return grouped


def _most_common_name(names: Sequence[str]) -> str:
    """산 코드 하나의 표기가 갈릴 때 최빈 표기(같으면 사전순 앞) — 행 순서와 무관하다."""
    counts: dict[str, int] = {}
    for name in names:
        counts[name] = counts.get(name, 0) + 1
    return min(counts, key=lambda name: (-counts[name], name))


def _mountain_course_aggregate(
    *,
    natural_key: str,
    name: str,
    mountain_name: str,
    members: Sequence[_MountainTrailSegment],
    excluded: frozenset[str],
    start_rule: str,
) -> CourseAggregate:
    included = [segment for segment in members if segment.source_id not in excluded]
    distances = [segment.fields.distance_m for segment in included]
    ascents = [segment.fields.ascent_minutes for segment in included]
    descents = [segment.fields.descent_minutes for segment in included]
    breakdown: dict[str, float] = {"easy": 0.0, "moderate": 0.0, "hard": 0.0, "unknown": 0.0}
    for segment in included:
        breakdown[segment.fields.difficulty or "unknown"] += segment.fields.distance_m or 0.0
    known_distances = [value for value in distances if value is not None]
    first = members[0]
    return CourseAggregate(
        natural_key=natural_key,
        name=name,
        segment_source_ids=tuple(segment.source_id for segment in members),
        segment_raws=tuple(segment.raw for segment in members),
        source_distance_m=sum(known_distances) if known_distances else None,
        # 상행 시간이 코스 소요시간이다 — 원천은 구간마다 오르막 방향 시간을 적는다.
        # 하나라도 비면 합이 틀리므로 거리 기반 추정으로 내려간다.
        source_duration_minutes=(
            sum(value for value in ascents if value is not None)
            if included and all(value is not None for value in ascents)
            else None
        ),
        difficulty=_hardest([segment.fields.difficulty for segment in included]),
        payload={
            "mountain_code": first.mountain_code,
            "mountain_name": mountain_name,
            "segment_name": first.segment_name,
            "start_rule": start_rule,
            "duration_method": "sum_of_ascent_minutes",
            "descent_minutes": (
                sum(value for value in descents if value is not None)
                if included and all(value is not None for value in descents)
                else None
            ),
            "difficulty_basis": "hardest_segment",
            "difficulty_breakdown_m": {key: round(value, 1) for key, value in breakdown.items()},
            "surfaces": sorted_unique_texts(
                [_raw_label(segment.raw, "PMNTN_MTRQ") for segment in included]
            ),
            "risks": sorted_unique_texts(
                [_raw_label(segment.raw, "PMNTN_RISK") for segment in included]
            ),
            "main_points": sorted_unique_texts(
                [_raw_label(segment.raw, "PMNTN_MAIN") for segment in included]
            ),
            "data_reference_date": max(
                (value for segment in members if (value := _raw_label(segment.raw, "DATA_STDR_"))),
                default=None,
            ),
        },
    )


async def mountain_trail_courses_to_bundles(
    items: Iterable[ForestTrailItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """산림청 등산로(``PBD0000041``) 구간을 등산 코스 route로 묶는다(ADR-128).

    코스 = 같은 산(``MNTN_CODE``)·같은 노선명(``PMNTN_NM``, 없으면 이름 없는 묶음)의 구간 중
    약 10 m 안에서 서로 닿는 연결 성분. 출발점은 산 전체 구간망의 중심(정상부 대용점)에서
    가장 먼 말단이다(들머리 추정 — 원천에 시종점·고도가 없다). 거리·상행시간·난이도는
    원천 ``PMNTN_LT``/``PMNTN_UPPL``/``PMNTN_DFFL``을 합산·집계한다.
    """
    geocoder = (
        cached_reverse_geocoder(reverse_geocoder) if reverse_geocoder is not None else None
    )
    segments = _mountain_trail_segments(items)
    groups: dict[tuple[str, str | None], list[_MountainTrailSegment]] = defaultdict(list)
    mountain_points: dict[str, list[tuple[float, float]]] = defaultdict(list)
    # 입력 행 순서와 무관하게 같은 결과가 나오도록 원천 순번 순으로 다룬다.
    for segment in sorted(segments, key=lambda item: (item.serial, item.source_id)):
        groups[(segment.mountain_code, segment.segment_name)].append(segment)
        mountain_points[segment.mountain_code].append(segment.bbox_center)
    mountain_names = {
        code: _most_common_name([segment.mountain_name for segment in members])
        for code, members in _group_by_mountain(segments).items()
    }
    bundles: list[FeatureBundle] = []
    seen_keys: set[str] = set()
    for group_key in sorted(groups, key=lambda key: (key[0], key[1] or "")):
        mountain_code, segment_name = group_key
        members = groups[group_key]
        points = mountain_points[mountain_code]
        centroid = (
            math.fsum(point[0] for point in points) / len(points),
            math.fsum(point[1] for point in points) / len(points),
        )
        by_id = {segment.source_id: segment for segment in members}
        components = connected_segment_groups(
            [
                CourseSegmentGeometry(
                    segment_id=segment.source_id,
                    order_key=(segment.serial, segment.source_id),
                    wkt=segment.wkt,
                    source_length_m=segment.fields.distance_m,
                )
                for segment in members
            ]
        )
        mountain_name = mountain_names[mountain_code]
        base_name = (
            f"{mountain_name} {segment_name}"
            if segment_name is not None and segment_name != mountain_name
            else f"{mountain_name} 등산로"
        )
        for ordinal, component in enumerate(components, start=1):
            course = assemble_course(component, start_far_from=centroid)
            if course is None:
                continue
            component_members = [by_id[geometry.segment_id] for geometry in component]
            natural_key = (
                f"course::{mountain_code}::{segment_name or '-'}::{component_members[0].serial}"
            )
            if natural_key in seen_keys:
                natural_key = f"{natural_key}::{component_members[0].source_id}"
            seen_keys.add(natural_key)
            aggregate = _mountain_course_aggregate(
                natural_key=natural_key,
                name=base_name if len(components) == 1 else f"{base_name} {ordinal}",
                mountain_name=mountain_name,
                members=component_members,
                excluded=frozenset(course.excluded_segment_ids),
                start_rule="far_from_mountain_network_centroid",
            )
            bundles.append(
                await build_course_bundle(
                    provider=KRFOREST_PROVIDER_NAME,
                    dataset_key=DATASET_KEY_MOUNTAIN_TRAILS,
                    source_entity_type=MOUNTAIN_TRAIL_COURSE_ENTITY_TYPE,
                    category=FOREST_ROUTE_CATEGORY,
                    marker_icon=_maki_for(FOREST_ROUTE_CATEGORY),
                    marker_color=FOREST_ROUTE_MARKER_COLOR,
                    geometry_source="krforest",
                    course=course,
                    aggregate=aggregate,
                    fetched_at=fetched_at,
                    reverse_geocoder=geocoder,
                )
            )
    return bundles


# -- 단일 변환 ------------------------------------------------------------


_FOREST_ATTRIBUTION: Final[str] = "공공데이터포털 전국휴양림표준데이터"


def _forest_visitor_raw(item: RecreationForestItem) -> dict[str, str]:
    """방문 안내 원문 → ``raw_data`` 키(종전 krforest 이름 그대로 — 저장 형태를 바꾸지 않는다).

    값 없는 키는 두지 않는다 — 이 기능 전 원본과 payload hash가 같게(ADR-126).
    """
    values = {
        "capacity": str(item.aceptnc_co) if item.aceptnc_co is not None else None,
        "entrance_fee": item.admfee,
        "accommodation_available": item.stayng_posbl_yn,
        "main_facilities": item.main_fclty_nm,
        "reference_date": (
            item.reference_date.isoformat() if item.reference_date is not None else None
        ),
    }
    return {key: value for key, value in values.items() if value is not None}


def _yes_no(value: str | None) -> bool | None:
    text = (value or "").strip().upper()
    if text in {"Y", "YES", "가능", "O"}:
        return True
    if text in {"N", "NO", "불가", "불가능", "X"}:
        return False
    return None


#: 입장료가 없다는 뜻의 원천 표기(2026-12-02 실측 ``무료`` 84·``0`` 5·``없음`` 5·``무`` 2·
#: ``0원`` 1).
#: 화면에는 하나(``무료``)로 보인다 — 원문은 ``raw_data.entrance_fee``에 그대로 남는다.
_FREE_FEE_TEXTS: Final[frozenset[str]] = frozenset({"0", "0원", "무료", "없음", "무"})
_FREE_FEE_LABEL: Final[str] = "무료"


def _forest_fee_text(value: str | None) -> str | None:
    text = clean_text(value)
    if text is not None and text.replace(" ", "") in _FREE_FEE_TEXTS:
        return _FREE_FEE_LABEL
    return text


def _forest_visitor_info(item: RecreationForestItem) -> PlaceVisitorInfo:
    """휴양림 표준데이터 1행 → 방문 안내(원문 그대로, 무료 표기만 하나로)."""
    return PlaceVisitorInfo(
        source="krforest_recreation_forest",
        attribution=_FOREST_ATTRIBUTION,
        reference_date=item.reference_date,
        fee_text=_forest_fee_text(item.admfee),
        facilities=clean_text(item.main_fclty_nm),
        capacity=str(item.aceptnc_co) if item.aceptnc_co is not None else None,
        accommodation_available=_yes_no(item.stayng_posbl_yn),
    )


async def _recreation_forest_to_bundle(
    item: RecreationForestItem,
    natural_key: str,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
) -> FeatureBundle:
    # 운영 상태 표기("(휴장)"·"(임시 미운영)")는 이름에서 떼어
    # facility_info.operating_status로 둔다.
    base_name, operating_status = split_recreation_forest_status(item.rcrfrst_nm)
    name = base_name or ""
    coord = _coord_of(item.latitude, item.longitude)
    road_text = normalize_korean_text(item.rdnmadr)
    address, _reverse_geo, _reverse_attempted = await _resolve_address(
        coord=coord,
        road_text=road_text,
        reverse_geocoder=reverse_geocoder,
        address_resolver=address_resolver,
    )
    # 자연키(``natural_key``)는 :func:`recreation_forest_natural_key` — 운영 상태를 뗀 이름 ::
    # 지금의 공식 시도 이름. 제공기관코드(``instt_code``)는 휴양림 여러 곳이 공유하므로 키로 쓰지
    # 않는다(쓰면 서로 다른 휴양림이 한 feature로 합쳐진다).
    # raw_data 키 이름은 종전(krforest ``StandardRecreationForest``) 그대로 둔다 — 저장된
    # source record와 같은 모양이라 값이 같으면 payload hash도 같다.
    raw_data: dict[str, Any] = {
        "name": item.rcrfrst_nm,
        "sido_name": item.ctprvn_nm,
        "forest_type": item.rcrfrst_type,
        "address": item.rdnmadr,
        "phone_number": item.telephone_number,
        "homepage_url": item.homepage_url,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "institution_code": item.instt_code,
        **_forest_visitor_raw(item),
    }
    facility_info: dict[str, Any] = {
        "forest_type": normalize_korean_text(item.rcrfrst_type),
        "homepage_url": item.homepage_url,
        # 휴장·임시 미운영 — 원천이 이름 끝에 적은 상태(없으면 키째 빠진다). 소비자는 이 값이
        # 있으면 운영 중으로 보이지 않게 한다.
        "operating_status": operating_status,
        VISITOR_INFO_KEY: _forest_visitor_info(item),
    }
    return _build_place_bundle(
        name=name,
        natural_key=natural_key,
        dataset_key=DATASET_KEY_RECREATION_FORESTS,
        source_entity_type=_RECREATION_FOREST_ENTITY_TYPE,
        category=RECREATION_FOREST_CATEGORY,
        place_kind=RECREATION_FOREST_PLACE_KIND,
        coord=coord,
        address=address,
        phone=item.telephone_number,
        facility_info=facility_info,
        raw_data=raw_data,
        raw_address=item.rdnmadr,
        fetched_at=fetched_at,
    )


async def _arboretum_to_bundle(
    item: ForestSpatialItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
    address_resolver: AddressResolver | None,
) -> FeatureBundle:
    name = item.name or ""
    coord = _coord_of(item.latitude, item.longitude)
    road_text = normalize_korean_text(item.address)
    address, reverse_geo, reverse_attempted = await _resolve_address(
        coord=coord,
        road_text=road_text,
        reverse_geocoder=reverse_geocoder,
        address_resolver=address_resolver,
    )
    # T-VN-H30C: MOIS와 달리 위 reverse는 payload 코드 유무와 무관하게 호출되므로
    # obs(좌표 reverse)와 claim(payload region_code)이 **동시에** 성립한다 → grade="dual".
    # 즉 MOIS에서 구조적으로 불가능했던 staleness 대조가 여기서는 실제로 발화한다.
    claim = _claim_from_region_code(item.region_code)
    admin_evidence = AdminEvidence(
        # obs 축은 **좌표 reverse** 결과만이다. `address`는 address_resolver(주소 문자열
        # 정지오코딩)로도 채워질 수 있어 그대로 쓰면 claim_text와 출처가 같아진다.
        obs_code=reverse_geo.bjd_code if reverse_geo is not None else None,
        reverse_attempted=reverse_attempted,
        claim_code=claim[0] if claim is not None else None,
        claim_kind=claim[1] if claim is not None else None,
        claim_text=item.address or None,
    )
    natural_key = _derived_key(name, item.region_code or item.region_name)
    raw_data: dict[str, Any] = {
        "name": item.name,
        "category": item.category,
        "address": item.address,
        "phone_number": item.phone_number,
        "homepage_url": item.homepage_url,
        "latitude": str(item.latitude) if item.latitude is not None else None,
        "longitude": str(item.longitude) if item.longitude is not None else None,
        "region_code": item.region_code,
        "region_name": item.region_name,
    }
    facility_info: dict[str, Any] = {
        "provider_category": normalize_korean_text(item.category),
        "homepage_url": item.homepage_url,
        "region_name": normalize_korean_text(item.region_name),
    }
    return _build_place_bundle(
        name=name,
        natural_key=natural_key,
        dataset_key=DATASET_KEY_ARBORETUMS,
        source_entity_type=_ARBORETUM_ENTITY_TYPE,
        category=ARBORETUM_CATEGORY,
        place_kind=ARBORETUM_PLACE_KIND,
        coord=coord,
        address=address,
        phone=item.phone_number,
        facility_info=facility_info,
        raw_data=raw_data,
        raw_address=item.address,
        fetched_at=fetched_at,
        admin_evidence=admin_evidence,
    )


# -- 휴양림 snapshot 행 선택 ---------------------------------------------

RECREATION_FOREST_PROVINCE_REFILER_CODE: Final[str] = "6480000"
"""경상남도 도청 제공기관코드. 시군이 이미 올린 휴양림을 ``이름(시군)``으로 다시 올린다(2026-12-02
실측 25행 — 그중 15행이 시군 행과 10 m 안의 같은 시설)."""

RECREATION_FOREST_REFILE_MAX_DISTANCE_M: Final[float] = 50.0
"""도청 재등록 행을 시군 행과 같은 시설로 보는 최대 거리."""

#: 이름 끝의 운영 상태 표기 — 이름에서 떼어 ``facility_info.operating_status``로 옮긴다. 상태가
#: 바뀌어도(재개장) 자연키가 흔들리지 않게 키는 뗀 이름으로 만든다.
_STATUS_SUFFIX: Final[re.Pattern[str]] = re.compile(
    r"\s*[(（]\s*(휴장|임시\s*휴장|임시\s*미운영|미운영|운영\s*중단|휴업|휴관|폐장)\s*[)）]\s*$"
)
_PAREN_TEXT: Final[re.Pattern[str]] = re.compile(r"[(（]([^)）]*)[)）]")
_NAME_NOISE: Final[re.Pattern[str]] = re.compile(r"[\s()（）]")
_MIN_ALIAS_CHARS: Final[int] = 4


def split_recreation_forest_status(name: str | None) -> tuple[str | None, str | None]:
    """``"간월자연휴양림(임시 미운영)"`` → ``("간월자연휴양림", "임시 미운영")``.

    운영 상태 표기가 없으면 상태는 None이다. 이름은 :func:`normalize_korean_text`를 거친다.
    """
    text = normalize_korean_text(name)
    if text is None:
        return None, None
    match = _STATUS_SUFFIX.search(text)
    if match is None:
        return text, None
    status = " ".join(match.group(1).split())
    return text[: match.start()].strip() or None, status


def recreation_forest_natural_key(name: str | None, sido_name: str | None) -> str:
    """휴양림 자연키 ``휴양림명::시도명`` — 운영 상태 표기를 뗀 이름과 지금의 공식 시도 이름.

    원천은 옛·새 시도 이름(``강원도``/``강원특별자치도``, ``전라남도``/``전남광주통합특별시``)을
    섞어 싣는다. 같은 휴양림이 시도 표기만 다르게 두 행으로 오면(``백운산자연휴양림``) 한
    feature여야 하므로 :func:`~kortravelmap.core.venue_match.current_sido_name`으로 맞춘다.
    """
    base, _status = split_recreation_forest_status(name)
    return _derived_key(base, current_sido_name(sido_name))


def _name_aliases(name: str) -> set[str]:
    """비교용 이름 별칭 — 괄호를 뗀 이름과 괄호 안 이름(``산삼휴양밸리(대봉캠핑랜드)``)."""
    base = _NAME_NOISE.sub("", _PAREN_TEXT.sub("", name))
    aliases = {base} | {_NAME_NOISE.sub("", inner) for inner in _PAREN_TEXT.findall(name)}
    return {alias for alias in aliases if len(alias) >= _MIN_ALIAS_CHARS}


def _same_facility_name(a: str, b: str) -> bool:
    """도청 재등록 이름과 시군 이름이 같은 시설을 가리키는가 — 별칭이 같거나 한쪽이 다른 쪽을
    품는다(``갈모봉자연휴양림(고성)`` ~ ``고성갈모봉 자연휴양림``)."""
    left, right = _name_aliases(a), _name_aliases(b)
    return any(x == y or x in y or y in x for x in left for y in right)


def _canonical_raw(item: RecreationForestItem) -> str:
    return json.dumps(getattr(item, "raw", None), sort_keys=True, ensure_ascii=False, default=str)


def _is_province_refile(item: RecreationForestItem) -> bool:
    return (item.instt_code or "").strip() == RECREATION_FOREST_PROVINCE_REFILER_CODE


@dataclass(frozen=True, slots=True)
class RecreationForestSelection:
    """휴양림 snapshot에서 변환할 행과 거른 행.

    ``rows``는 ``(행, 자연키)``를 입력 순서로 둔다. ``dropped_keys``는 걸러진 행이 키를 만들었다면
    가졌을 키다 — 직전 적재의 그 키가 이번에 없는 것은 원천 결손이 아니다(은퇴 가드가 쓴다).
    """

    rows: tuple[tuple[RecreationForestItem, str], ...]
    province_refiles: tuple[str, ...] = ()
    duplicate_key_rows: int = 0
    unnamed_rows: int = 0
    dropped_keys: frozenset[str] = field(default_factory=frozenset)

    def explains_absent(self, previous_key: str, present_keys: Collection[str]) -> bool:
        """직전 활성 키가 이번 snapshot에 없는 이유를 이 선택이 설명하는가.

        - 거른 행의 키(도청 재등록·같은 키의 진 행)이거나,
        - 옛 키 규칙(옛 시도 이름·운영 상태 표기)으로 만든 키인데 지금 규칙으로 바꾼 키가 있다.
        """
        if previous_key in self.dropped_keys:
            return True
        name, separator, sido = previous_key.rpartition("::")
        if not separator:
            return False
        canonical = recreation_forest_natural_key(name, sido)
        return canonical != previous_key and canonical in present_keys

    def as_metadata(self) -> dict[str, object]:
        return {
            "recreation_forest_rows_selected": len(self.rows),
            "recreation_forest_province_refiles_dropped": len(self.province_refiles),
            "recreation_forest_province_refile_names": list(self.province_refiles[:30]),
            "recreation_forest_duplicate_key_rows": self.duplicate_key_rows,
            "recreation_forest_unnamed_rows": self.unnamed_rows,
        }


def _forest_rank(item: RecreationForestItem) -> tuple[bool, int, str]:
    """같은 키 행 정렬 — 도청 재등록은 맨 뒤, 기준일이 늦은 행 먼저, 같으면 원문 JSON 작은 쪽."""
    reference = item.reference_date.toordinal() if item.reference_date is not None else 0
    return (_is_province_refile(item), -reference, _canonical_raw(item))


def select_recreation_forest_rows(
    items: Iterable[RecreationForestItem],
) -> RecreationForestSelection:
    """휴양림 snapshot → 변환할 ``(행, 자연키)``와 거른 행(2026-12-02 리뷰 결정).

    1. 이름 없는 행은 뺀다.
    2. 경상남도 도청(:data:`RECREATION_FOREST_PROVINCE_REFILER_CODE`) 재등록 행은 다른 기관 행이
       :data:`RECREATION_FOREST_REFILE_MAX_DISTANCE_M` 안에 있고 이름이 같은 시설을 가리키면
       뺀다(:func:`_same_facility_name`). 좌표가 없으면 빼지 않는다.
    3. 같은 자연키(:func:`recreation_forest_natural_key`) 행은 하나만 남긴다 — :func:`_forest_rank`.

    결과는 입력 순서다 — 파일 순서와 무관하게 같은 행·같은 키다. 같은 주소·좌표라도 이름이
    다른 시설(``방화동자연휴양림``/``방화동가족휴가촌`` — 숲속의집과 오토캠핑장)은 둘 다 남는다.
    """
    listed = list(items)
    others: list[tuple[RecreationForestItem, Coordinate, str]] = []
    for item in listed:
        coord = _coord_of(item.latitude, item.longitude)
        base, _status = split_recreation_forest_status(item.rcrfrst_nm)
        if not _is_province_refile(item) and coord is not None and base is not None:
            others.append((item, coord, base))

    refiles: list[str] = []
    dropped: set[str] = set()
    unnamed = 0
    groups: dict[str, list[tuple[int, RecreationForestItem]]] = {}
    for index, item in enumerate(listed):
        base, _status = split_recreation_forest_status(item.rcrfrst_nm)
        if base is None:
            unnamed += 1
            continue
        key = recreation_forest_natural_key(item.rcrfrst_nm, item.ctprvn_nm)
        coord = _coord_of(item.latitude, item.longitude)
        if _is_province_refile(item) and coord is not None and any(
            haversine_meters(coord, other_coord) <= RECREATION_FOREST_REFILE_MAX_DISTANCE_M
            and _same_facility_name(base, other_name)
            for _other, other_coord, other_name in others
        ):
            refiles.append(base)
            dropped.add(key)
            continue
        groups.setdefault(key, []).append((index, item))

    chosen: list[tuple[int, RecreationForestItem, str]] = []
    duplicates = 0
    for key, members in groups.items():
        index, item = min(members, key=lambda pair: _forest_rank(pair[1]))
        duplicates += len(members) - 1
        chosen.append((index, item, key))
    chosen.sort(key=lambda entry: entry[0])
    rows = tuple((item, key) for _index, item, key in chosen)
    # 같은 키의 진 행은 키가 이번에도 있으므로 dropped_keys에 넣지 않는다.
    dropped -= {key for _item, key in rows}
    return RecreationForestSelection(
        rows=rows,
        province_refiles=tuple(refiles),
        duplicate_key_rows=duplicates,
        unnamed_rows=unnamed,
        dropped_keys=frozenset(dropped),
    )


# -- 공개 API -----------------------------------------------------------


async def recreation_forests_to_bundles(
    items: Iterable[RecreationForestItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
) -> list[FeatureBundle]:
    """전국자연휴양림표준데이터 items → ``list[FeatureBundle]`` (place, ADR-034 8단계).

    각 bundle은 휴양림 place Feature(category 03030000) + SourceRecord + PRIMARY
    SourceLink. ``feature_id``/``source_record_key``는 결정적(ADR-009). 원천에 휴양림 고유
    번호가 없어 자연키는 :func:`recreation_forest_natural_key`(운영 상태를 뗀 이름 :: 지금의 공식
    시도 이름)다. 변환 전에 :func:`select_recreation_forest_rows`로 도청 재등록·같은 키 행을
    거른다(asset도 같은 선택을 metadata로 남긴다 — 같은 입력이면 같은 결과).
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
    selection = select_recreation_forest_rows(items)
    return [
        await _recreation_forest_to_bundle(
            item,
            natural_key,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
            address_resolver=resolver,
        )
        for item, natural_key in selection.rows
    ]


async def arboretums_to_bundles(
    items: Iterable[ForestSpatialItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
) -> list[FeatureBundle]:
    """수목원/식물원 산림 point items → ``list[FeatureBundle]`` (place, category 01030000).

    provider SHP dataset(``recreation_forest_arboretums``)의 point record를 place
    Feature로 정규화한다. 안정 식별자가 없어 ``name::region`` 파생키를 쓴다.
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
    return [
        await _arboretum_to_bundle(
            item,
            fetched_at=fetched_at,
            reverse_geocoder=geocoder,
            address_resolver=resolver,
        )
        for item in items
    ]
