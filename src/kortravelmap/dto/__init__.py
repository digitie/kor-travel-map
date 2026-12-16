"""``kortravelmap.dto`` — Pydantic v2 입력/출력 DTO.

본 모듈은 ``Feature`` + 5개 detail kind (place/event/notice/route/area)와
부수 모델 (Coordinate/Address/OpeningHours/...)을 노출한다.

**Sprint 1 (PR#19~26) 시점**: Feature + 5 detail + Coordinate + Address + URLs
+ OpeningHours + enums + NOTICE_TYPES 14건 (ADR-027) + AreaDetail.area_kind
hazard_zone (ADR-027) + SourceRecord/SourceLink/FeatureBundle. **Sprint 2 PR에서
추가 예정**:
- ``WeatherValue`` (kind=weather 시계열, ADR-010)
- ``PriceValue`` (kind=price 시계열)
- ``FeatureFile`` / ``FeatureFileSource``
- ``ProviderSyncState`` / ``ImportJob``

ADR 참조
--------
- ADR-001 — 의존 방향 ``category → dto → core → infra → providers → client → cli``
- ADR-018 — ``Feature.detail`` 자유 dict 금지
- ADR-019 — KST aware datetime만 허용
- ADR-027 — ``NOTICE_TYPES`` 14건 (``access_restriction``/``fire_alert``),
  ``AreaDetail.area_kind`` Literal에 ``hazard_zone``
- ADR-028 amendment — KNPS ``protected_area`` / ``facility_road`` 표준값
"""

from __future__ import annotations

from ._enums import (
    FeatureKind,
    FeatureLifecycleState,
    FeaturePublicationState,
    FeatureQualityState,
    ForecastStyle,
    PriceDomain,
    SourceRole,
    TimelineBucket,
    WeatherDomain,
)
from ._time import KST, check_aware_datetime, kst_now
from .address import Address
from .admin_evidence import AdminClaimKind, AdminEvidence, EvidenceGrade
from .area import AREA_KINDS, AreaDetail
from .bundle import FeatureBundle
from .coordinate import Coordinate
from .event import EventDetail
from .feature import Feature
from .file import FeatureFileSource, FileRole, FileType
from .notice import (
    NOTICE_TYPE_ACCESS_RESTRICTION,
    NOTICE_TYPE_COASTAL_ISOLATION,
    NOTICE_TYPE_EARTHQUAKE,
    NOTICE_TYPE_FIRE_ALERT,
    NOTICE_TYPE_HEAT_WAVE,
    NOTICE_TYPE_HEAVY_RAIN,
    NOTICE_TYPE_HEAVY_SNOW,
    NOTICE_TYPE_LANDSLIDE,
    NOTICE_TYPE_ROAD_CLOSURE,
    NOTICE_TYPE_ROADWORK,
    NOTICE_TYPE_SAFETY,
    NOTICE_TYPE_TRAFFIC,
    NOTICE_TYPE_TRAFFIC_ACCIDENT,
    NOTICE_TYPE_WEATHER_ALERT,
    NOTICE_TYPES,
    NoticeDetail,
    normalize_notice_type,
)
from .opening_hours import (
    FeatureOpeningHours,
    OpeningHours,
    OpeningPeriod,
    OpeningTime,
    SpecialOpeningDay,
    opening_status,
)
from .place import PlaceDetail
from .price import PriceValue
from .route import (
    ROUTE_TYPE_ACCESSIBLE_WALK,
    ROUTE_TYPE_CYCLING,
    ROUTE_TYPE_CYCLING_COURSE,
    ROUTE_TYPE_DRIVE_COURSE,
    ROUTE_TYPE_FACILITY_ROAD,
    ROUTE_TYPE_FOREST_TRAIL,
    ROUTE_TYPE_HIKING_COURSE,
    ROUTE_TYPE_HIKING_TRAIL,
    ROUTE_TYPE_ROUTE,
    ROUTE_TYPE_TOURISM_ROAD,
    ROUTE_TYPE_TREKKING,
    ROUTE_TYPE_WALKING_COURSE,
    ROUTE_TYPES,
    RouteDetail,
    normalize_route_type,
)
from .source import SourceLink, SourceRecord
from .transport_ref import (
    TRANSPORT_REF_KEY,
    AirportTransportRef,
    FerryPortTransportRef,
    FuelStationTransportRef,
    PlaceTransportRef,
    RailStationLineRef,
    RailStationTransportRef,
    RestAreaTransportRef,
    optional_ref_text,
)
from .urls import FeatureUrls, RawDataRef
from .visitor_info import (
    VISITOR_INFO_KEY,
    AccessibilityGroup,
    AccessibilityNote,
    BeachProfile,
    ContentLicense,
    FeeAudience,
    PlaceFee,
    PlaceImage,
    PlaceVisitorInfo,
    UnverifiedPlaceImage,
    VisitorInfoFreshness,
    VisitorInfoSection,
    VisitorInfoSource,
    VisitorInfoTextField,
    kogl_license,
)
from .visitor_supplement import (
    CC_BY_SA_4_0_URL,
    KO_WIKIPEDIA_URL_PATTERN,
    WIKIPEDIA_EXCERPT_NOTE,
    PlaceVisitorSupplement,
    ProviderVisitorSupplement,
    TextContentLicense,
    TextLicenseKind,
    VisitorSupplementTextField,
    WikipediaVisitorSupplement,
    cc_by_sa_4_0_license,
    wikipedia_attribution,
)
from .weather import WeatherValue

__all__ = [
    # enums
    "FeatureKind",
    "FeatureLifecycleState",
    "FeaturePublicationState",
    "FeatureQualityState",
    "SourceRole",
    # 기본 모델
    "Coordinate",
    "Address",
    "FeatureUrls",
    "RawDataRef",
    # 영업시간
    "OpeningTime",
    "OpeningPeriod",
    "SpecialOpeningDay",
    "FeatureOpeningHours",
    "OpeningHours",
    "opening_status",
    # detail kinds
    "PlaceDetail",
    # place 방문 안내 (ADR-126)
    "VISITOR_INFO_KEY",
    "AccessibilityGroup",
    "AccessibilityNote",
    "BeachProfile",
    "ContentLicense",
    "FeeAudience",
    "PlaceFee",
    "PlaceImage",
    "PlaceVisitorInfo",
    "VisitorInfoFreshness",
    "VisitorInfoSection",
    "UnverifiedPlaceImage",
    "VisitorInfoSource",
    "VisitorInfoTextField",
    "kogl_license",
    # transport 기준정보 place의 kor-travel-transport 조회 키
    "TRANSPORT_REF_KEY",
    "AirportTransportRef",
    "FerryPortTransportRef",
    "FuelStationTransportRef",
    "PlaceTransportRef",
    "RestAreaTransportRef",
    "RailStationLineRef",
    "RailStationTransportRef",
    "optional_ref_text",
    # 보조 방문 안내 — 위키백과·대표 아닌 provider 원천 (ADR-131·ADR-133)
    "CC_BY_SA_4_0_URL",
    "KO_WIKIPEDIA_URL_PATTERN",
    "WIKIPEDIA_EXCERPT_NOTE",
    "PlaceVisitorSupplement",
    "ProviderVisitorSupplement",
    "TextContentLicense",
    "TextLicenseKind",
    "VisitorSupplementTextField",
    "WikipediaVisitorSupplement",
    "cc_by_sa_4_0_license",
    "wikipedia_attribution",
    "EventDetail",
    "NoticeDetail",
    "RouteDetail",
    "AreaDetail",
    "AREA_KINDS",
    # notice_type 표준 + alias normalize (ADR-027)
    "NOTICE_TYPES",
    "NOTICE_TYPE_TRAFFIC",
    "NOTICE_TYPE_TRAFFIC_ACCIDENT",
    "NOTICE_TYPE_ROAD_CLOSURE",
    "NOTICE_TYPE_ROADWORK",
    "NOTICE_TYPE_WEATHER_ALERT",
    "NOTICE_TYPE_HEAVY_RAIN",
    "NOTICE_TYPE_HEAVY_SNOW",
    "NOTICE_TYPE_HEAT_WAVE",
    "NOTICE_TYPE_SAFETY",
    "NOTICE_TYPE_EARTHQUAKE",
    "NOTICE_TYPE_LANDSLIDE",
    "NOTICE_TYPE_COASTAL_ISOLATION",
    "NOTICE_TYPE_ACCESS_RESTRICTION",
    "NOTICE_TYPE_FIRE_ALERT",
    "normalize_notice_type",
    # route_type 표준 + alias normalize
    "ROUTE_TYPES",
    "ROUTE_TYPE_ROUTE",
    "ROUTE_TYPE_HIKING_COURSE",
    "ROUTE_TYPE_HIKING_TRAIL",
    "ROUTE_TYPE_ACCESSIBLE_WALK",
    "ROUTE_TYPE_TREKKING",
    "ROUTE_TYPE_FOREST_TRAIL",
    "ROUTE_TYPE_TOURISM_ROAD",
    "ROUTE_TYPE_FACILITY_ROAD",
    "ROUTE_TYPE_WALKING_COURSE",
    "ROUTE_TYPE_CYCLING",
    "ROUTE_TYPE_CYCLING_COURSE",
    "ROUTE_TYPE_DRIVE_COURSE",
    "normalize_route_type",
    # Feature 본체
    "Feature",
    # KST aware datetime helper (PR#24, dto가 source of truth)
    "KST",
    "kst_now",
    "check_aware_datetime",
    # source/bundle (PR#26)
    "SourceRecord",
    "SourceLink",
    "AdminClaimKind",
    "AdminEvidence",
    "EvidenceGrade",
    "FeatureBundle",
    # weather (PR#38, ADR-010)
    "WeatherDomain",
    "ForecastStyle",
    "TimelineBucket",
    "WeatherValue",
    # price (PR#42, ADR-013/014)
    "PriceDomain",
    "PriceValue",
    # file sources (미디어, docs/architecture/feature-files-rustfs.md §2.2)
    "FeatureFileSource",
    "FileRole",
    "FileType",
]
