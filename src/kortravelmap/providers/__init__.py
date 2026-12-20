"""``kortravelmap.providers`` — provider별 raw → DTO 변환 모듈.

각 provider 라이브러리(``python-*-api``)의 typed model을 본 라이브러리의
``FeatureBundle``로 정규화하며, 저장된 typed 입력의 내부 적용 경계를 제공한다. wrapper/adapter/
gateway 신규 생성 금지 (ADR-006).

**변환 모듈 인벤토리.** 아래 표와 그 뒤 「표에 없는 모듈」 두 줄이 ``providers/``
디렉터리의 모든 ``*.py``(``__init__`` 제외)를 덮는다 — 이 불변식은
``tests/lint/test_providers_docstring_inventory.py``가 강제한다.

| 모듈 | provider 라이브러리 | 비고 |
|------|--------------------|------|
| ``datagokr_file_data`` | python-datagokr-api | data.go.kr fileData curated |
| ``khoa`` | python-khoa-api | 해수욕장 place |
| ``knps`` | python-knps-api | 국립공원 file dataset |
| ``kor_travel_concierge`` | kor-travel-concierge | YouTube 장소 후보 |
| ``kor_travel_transport`` | kor-travel-transport | transport export 계약·파서(ADR-106) |
| ``kor_travel_transport_state`` | kor-travel-transport | export → Valkey 상태 값(ADR-114) |
| ``kor_travel_weather`` | kor-travel-weather | Map용 export(W1~W5) 계약·파서(ADR-114 2단계) |
| ``kor_travel_weather_state`` | kor-travel-weather | export → Valkey 상태 값(ADR-114 2단계) |
| ``krairport`` | kor-travel-transport | 공항 메타데이터 |
| ``krex`` | kor-travel-transport | 휴게소·휴게소 유가·고속도로 돌발 |
| ``krforest`` | python-krforest-api | 휴양림·수목원·등산로·둘레길 |
| ``krforest_safety`` | python-krforest-api | 산사태 예보 notice |
| ``krheritage`` | python-krheritage-api | 국가유산 place/area/event |
| ``mcst`` | python-mcst-api | 문체부 파일데이터 CSV |
| ``mois`` | python-mois-api | 인허가 LOCALDATA lifecycle |
| ``opinet`` | kor-travel-transport | 주유소·유가 |
| ``rest_area_food`` | kor-travel-transport | 휴게소 KREX 코드 연결·메뉴 요약·주유소 짝(ADR-127) |
| ``rest_area_state_ids`` | kor-travel-transport | 휴게소 Valkey 상태 id(ADR-136) |
| ``fuel_station_state_ids`` | kor-travel-transport | 주유소 Valkey 상태 id |
| ``standard_data`` | data.go.kr 표준데이터 | 표준데이터 5종 |
| ``travel_content`` | krmount·knps·krforest·datagokr·Transport | 숲길·관광 장소·졸음쉼터 |
| ``tourapi_durunubi`` | python-visitkorea-api | TourAPI 두루누비 걷기·자전거 코스 route(ADR-130) |
| ``tourapi_gocamping`` | python-visitkorea-api | TourAPI 고캠핑 캠핑장 place(ADR-130) |
| ``tourapi_photo_gallery`` | python-visitkorea-api | 관광사진 보조 이미지(ADR-130) |
| ``transport_reference_places`` | kor-travel-transport | 철도역·여객선 항구 place(ADR-120) |
| ``visitkorea`` | python-visitkorea-api | TourAPI 축제·행사 event(유일한 축제 원천) |
| ``visitkorea_attractions`` | python-visitkorea-api | TourAPI 관광지 place(#1459) |
| ``wikipedia`` | Wikipedia-API(PyPI) + Wikidata | 위키백과 보조 안내 장소↔문서 매칭(ADR-131) |

**표에 없는 모듈** — 변환 모듈이 아니라서 위 표에 넣지 않는다:

- ``feature_operation_registry`` — DB operation key → Dagster handler 결박 registry (T-VN-33)
- ``knps_name_translations`` — ``knps``가 쓰는 이름 대역표
- ``_route_course`` — ``krforest``·``knps``가 함께 쓰는 등산 코스 bundle 조립(ADR-128)
- ``_source_models`` — 위 변환 모듈들의 ``Protocol``이 어느 provider 실모델과 결박되는지
  선언하는 표. ``tests/lint/test_provider_protocol_conformance.py``가 이 선언과
  ``_provider_surface.json``(핀된 SHA의 provider 표면)을 대조한다.

ADR-034의 9단계 **계획 순서**와 krforest dataset의 정본은
``docs/architecture/provider-contract.md``다. C05A route와 C05D 산사태 notice 변환은
이 namespace에서 구현한다. weather kind 변환(KMA·AirKorea·휴게소 기상·산악기상·
산불위험)은 ADR-105로 제거했다 — 날씨 정본은 kor-travel-weather다.

ADR 참조
--------
- ADR-006 — provider wrapper/adapter 금지 (public client 직접 사용)
- ADR-024 — canonical provider name (``python-mois-api``, ``python-knps-api``,
  등)
- ADR-034 — 구현 9단계 순서
"""

from __future__ import annotations

from kortravelmap.providers.datagokr_file_data import (
    DATAGOKR_FILEDATA_BOOK_MARKER_COLOR,
    DATAGOKR_FILEDATA_DATASETS,
    DATAGOKR_FILEDATA_FOOD_MARKER_COLOR,
    DATAGOKR_FILEDATA_PROVIDER_NAME,
    DataGoKrFileDataDatasetSpec,
    DataGoKrFileDataRecord,
    file_data_rows_to_bundles,
)
from kortravelmap.providers.khoa import (
    BEACH_CATEGORY,
    BEACH_MARKER_COLOR,
    DATASET_KEY_BEACHES,
    KHOA_PROVIDER_NAME,
    OceanBeachInfoItem,
    beaches_to_bundles,
)
from kortravelmap.providers.knps import (
    KNPS_GEOMETRY_DATASETS,
    KNPS_PLACE_DATASETS,
    KnpsGeometryRecord,
    KnpsPointRecord,
    knps_geometry_records_to_bundles,
    knps_point_records_to_bundles,
    knps_trail_courses_to_bundles,
    resolve_cultural_resource_category,
)
from kortravelmap.providers.knps import (
    PROVIDER_NAME as KNPS_PROVIDER_NAME,
)
from kortravelmap.providers.kor_travel_concierge import (
    DATASET_KEY_YOUTUBE_PLACE_CANDIDATES,
    KOR_TRAVEL_CONCIERGE_MARKER_COLOR,
    KOR_TRAVEL_CONCIERGE_PROVIDER_NAME,
    KOR_TRAVEL_CONCIERGE_YOUTUBE_CATEGORY_FALLBACK,
    KorTravelConciergeFeatureItem,
    kor_travel_concierge_items_to_bundles,
)
from kortravelmap.providers.kor_travel_transport import (
    DATASET_KEY_AIRPORTS,
    DATASET_KEY_FUEL_PRICES,
    DATASET_KEY_FUEL_STATIONS,
    DATASET_KEY_HIGHWAY_INCIDENTS,
    DATASET_KEY_REST_AREA_FUEL_PRICES,
    DATASET_KEY_REST_AREAS,
    KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
    TransportExportContractError,
)
from kortravelmap.providers.krairport import (
    AIRPORT_CATEGORY,
    AIRPORT_MARKER_COLOR,
    AirportMetadataItem,
    airports_to_bundles,
)
from kortravelmap.providers.krex import (
    REST_AREA_CATEGORY,
    REST_AREA_MARKER_COLOR,
    REST_AREA_MARKER_ICON,
    TRAFFIC_NOTICE_CATEGORY,
    TRAFFIC_NOTICE_MARKER_COLOR,
    TRAFFIC_NOTICE_MARKER_ICON,
    KrexRestAreaItem,
    KrexTrafficNoticeItem,
    rest_areas_to_bundles,
    traffic_notices_to_bundles,
)
from kortravelmap.providers.krforest import (
    ARBORETUM_CATEGORY,
    DATASET_KEY_ARBORETUMS,
    DATASET_KEY_DULLE_TRAILS,
    DATASET_KEY_MOUNTAIN_TRAILS,
    DATASET_KEY_RECREATION_FORESTS,
    FOREST_ROUTE_CATEGORY,
    FOREST_ROUTE_MARKER_COLOR,
    KRFOREST_MARKER_COLOR,
    KRFOREST_PROVIDER_NAME,
    RECREATION_FOREST_CATEGORY,
    ForestSpatialItem,
    ForestTrailItem,
    RecreationForestItem,
    arboretums_to_bundles,
    dulle_trails_to_bundles,
    forest_trails_to_bundles,
    mountain_trail_courses_to_bundles,
    mountain_trails_to_bundles,
    recreation_forests_to_bundles,
)
from kortravelmap.providers.krforest_safety import (
    LANDSLIDE_FORECAST_DATASET_KEY,
    LANDSLIDE_FORECAST_MARKER_COLOR,
    LANDSLIDE_FORECAST_MARKER_ICON,
    LANDSLIDE_FORECAST_SOURCE_ENTITY_TYPE,
    LandslideForecastIssueItem,
    landslide_active_lineage_keys,
    landslide_forecast_issues_to_bundles,
)
from kortravelmap.providers.krheritage import (
    DATASET_KEY_EVENT as KRHERITAGE_DATASET_KEY_EVENT,
)
from kortravelmap.providers.krheritage import (
    DATASET_KEY_HERITAGE as KRHERITAGE_DATASET_KEY_HERITAGE,
)
from kortravelmap.providers.krheritage import (
    HERITAGE_MARKER_COLOR,
    KrHeritageEvent,
    KrHeritageItem,
    KrHeritageItemKey,
    classify_heritage_kind,
    heritage_events_to_bundles,
    heritage_items_to_bundles,
    resolve_heritage_category,
)
from kortravelmap.providers.krheritage import (
    PROVIDER_NAME as KRHERITAGE_PROVIDER_NAME,
)
from kortravelmap.providers.mcst import (
    MCST_EXCLUDED_FILE_DATASETS,
    MCST_FILE_DATASETS,
    MCST_MARKER_COLOR,
    MCST_PROVIDER_NAME,
    McstDatasetSpec,
    file_rows_to_bundles,
    parse_kcisa_coordinates,
)
from kortravelmap.providers.mois import (
    DATASET_KEY_BULK as MOIS_DATASET_KEY_BULK,
)
from kortravelmap.providers.mois import (
    DATASET_KEY_CLOSED as MOIS_DATASET_KEY_CLOSED,
)
from kortravelmap.providers.mois import (
    DATASET_KEY_DETAIL as MOIS_DATASET_KEY_DETAIL,
)
from kortravelmap.providers.mois import (
    DATASET_KEY_HISTORY as MOIS_DATASET_KEY_HISTORY,
)
from kortravelmap.providers.mois import (
    EXCLUDED_SERVICE_SLUGS,
    MOIS_MARKER_COLOR,
    PROMOTED_CATEGORY_BY_SLUG,
    PROMOTED_PLACE_KIND_BY_SLUG,
    PROMOTED_SERVICE_SLUGS,
    MoisLicensePlaceRecord,
    license_record_to_bundle,
    license_records_to_bundles,
    resolve_license_category,
    resolve_license_place_kind,
)
from kortravelmap.providers.mois import (
    PROVIDER_NAME as MOIS_PROVIDER_NAME,
)
from kortravelmap.providers.opinet import (
    OPINET_PRODUCT_KEY_MAP,
    OPINET_PRODUCT_NAME_KO,
    OPINET_STATION_CATEGORY,
    OPINET_STATION_MARKER_COLOR,
    OPINET_STATION_MARKER_ICON,
    OpinetStationItem,
    OpinetStationWithPrices,
    station_prices_to_features_and_values,
    stations_to_bundles,
)
from kortravelmap.providers.standard_data import (
    CITY_PARK_CATEGORY,
    CITY_PARK_MARKER_COLOR,
    DATASET_KEY_CITY_PARKS,
    DATASET_KEY_MUSEUMS,
    DATASET_KEY_PARKING_LOTS,
    DATASET_KEY_RURAL_EXPERIENCE_VILLAGES,
    DATASET_KEY_SPECIAL_STREETS,
    DATASET_KEY_TOURIST_ATTRACTIONS,
    DATASET_KEY_TRADITIONAL_MARKETS,
    MUSEUM_CATEGORY,
    MUSEUM_MARKER_COLOR,
    PARKING_CATEGORY,
    PARKING_MARKER_COLOR,
    RURAL_EXPERIENCE_VILLAGE_CATEGORY,
    RURAL_EXPERIENCE_VILLAGE_MARKER_COLOR,
    SPECIAL_STREET_CATEGORY,
    SPECIAL_STREET_MARKER_COLOR,
    STANDARD_DATA_PROVIDER_NAME,
    TOURIST_ATTRACTION_CATEGORY,
    TOURIST_MARKER_COLOR,
    TRADITIONAL_MARKET_CATEGORY,
    TRADITIONAL_MARKET_MARKER_COLOR,
    PublicCityParkItem,
    PublicMuseumArtItem,
    PublicParkingLotItem,
    PublicRuralExperienceVillageItem,
    PublicSpecialStreetItem,
    PublicTouristAttractionItem,
    PublicTraditionalMarketItem,
    city_parks_to_bundles,
    museums_to_bundles,
    parking_lots_to_bundles,
    rural_experience_villages_to_bundles,
    special_streets_to_bundles,
    tourist_attractions_to_bundles,
    traditional_markets_to_bundles,
)
from kortravelmap.providers.tourapi_gocamping import (
    DATASET_KEY_TOURAPI_GOCAMPING,
    gocamping_sites_to_bundles,
)
from kortravelmap.providers.visitkorea import (
    DATASET_KEY_VISITKOREA_FESTIVALS,
    FESTIVAL_CATEGORY,
    FESTIVAL_MARKER_COLOR,
    FESTIVAL_MARKER_ICON,
    VISITKOREA_PROVIDER_NAME,
    VisitKoreaFestivalItem,
    festival_window_start,
    tourapi_festivals_to_bundles,
)
from kortravelmap.providers.visitkorea_attractions import (
    DATASET_KEY_VISITKOREA_ATTRACTIONS,
    VisitKoreaAttractionItem,
    attraction_category,
    tourapi_attractions_to_bundles,
)

__all__ = [
    # standard_data 박물관/미술관 (T-RV-54, ADR-034 9단계 — MOIS-sibling)
    "PublicMuseumArtItem",
    "museums_to_bundles",
    "DATASET_KEY_MUSEUMS",
    "MUSEUM_CATEGORY",
    "MUSEUM_MARKER_COLOR",
    "STANDARD_DATA_PROVIDER_NAME",
    # standard_data 관광지 (T-RV-55, ADR-034 보조)
    "PublicTouristAttractionItem",
    "tourist_attractions_to_bundles",
    "DATASET_KEY_TOURIST_ATTRACTIONS",
    "TOURIST_ATTRACTION_CATEGORY",
    "TOURIST_MARKER_COLOR",
    # standard_data 주차장 (T-RV-55, ADR-034 보조)
    "PublicParkingLotItem",
    "parking_lots_to_bundles",
    "DATASET_KEY_PARKING_LOTS",
    "PARKING_CATEGORY",
    "PARKING_MARKER_COLOR",
    # standard_data 특화거리 (T-223b curated source)
    "PublicSpecialStreetItem",
    "special_streets_to_bundles",
    "DATASET_KEY_SPECIAL_STREETS",
    "SPECIAL_STREET_CATEGORY",
    "SPECIAL_STREET_MARKER_COLOR",
    # standard_data 전통시장 (#1459)
    "PublicTraditionalMarketItem",
    "traditional_markets_to_bundles",
    "DATASET_KEY_TRADITIONAL_MARKETS",
    "TRADITIONAL_MARKET_CATEGORY",
    "TRADITIONAL_MARKET_MARKER_COLOR",
    # standard_data 도시공원·농어촌체험휴양마을 (ADR-132)
    "PublicCityParkItem",
    "city_parks_to_bundles",
    "DATASET_KEY_CITY_PARKS",
    "CITY_PARK_CATEGORY",
    "CITY_PARK_MARKER_COLOR",
    "PublicRuralExperienceVillageItem",
    "rural_experience_villages_to_bundles",
    "DATASET_KEY_RURAL_EXPERIENCE_VILLAGES",
    "RURAL_EXPERIENCE_VILLAGE_CATEGORY",
    "RURAL_EXPERIENCE_VILLAGE_MARKER_COLOR",
    # data.go.kr fileData (T-223b curated source)
    "DataGoKrFileDataRecord",
    "DataGoKrFileDataDatasetSpec",
    "file_data_rows_to_bundles",
    "DATAGOKR_FILEDATA_PROVIDER_NAME",
    "DATAGOKR_FILEDATA_DATASETS",
    "DATAGOKR_FILEDATA_BOOK_MARKER_COLOR",
    "DATAGOKR_FILEDATA_FOOD_MARKER_COLOR",
    # khoa 해수욕장 (T-RV-55, ADR-034 보조)
    "OceanBeachInfoItem",
    "beaches_to_bundles",
    "KHOA_PROVIDER_NAME",
    "DATASET_KEY_BEACHES",
    "BEACH_CATEGORY",
    "BEACH_MARKER_COLOR",
    # kor-travel-transport export 계약 (ADR-106)
    "KOR_TRAVEL_TRANSPORT_PROVIDER_NAME",
    "DATASET_KEY_FUEL_STATIONS",
    "DATASET_KEY_FUEL_PRICES",
    "DATASET_KEY_REST_AREAS",
    "DATASET_KEY_REST_AREA_FUEL_PRICES",
    "DATASET_KEY_HIGHWAY_INCIDENTS",
    "DATASET_KEY_AIRPORTS",
    "TransportExportContractError",
    # 공항 (원천 kor-travel-transport)
    "AirportMetadataItem",
    "airports_to_bundles",
    "AIRPORT_CATEGORY",
    "AIRPORT_MARKER_COLOR",
    # visitkorea 축제·행사 (2026-11-10 — TourAPI contentTypeId 15 → event 1차, 유일한 축제 원천)
    "VisitKoreaFestivalItem",
    "tourapi_festivals_to_bundles",
    "festival_window_start",
    "VISITKOREA_PROVIDER_NAME",
    "DATASET_KEY_VISITKOREA_FESTIVALS",
    "FESTIVAL_CATEGORY",
    "FESTIVAL_MARKER_ICON",
    "FESTIVAL_MARKER_COLOR",
    # visitkorea 관광지·문화시설·레포츠 (#1459 — TourAPI contentTypeId 12·14·28 → place 1차)
    "VisitKoreaAttractionItem",
    "attraction_category",
    "tourapi_attractions_to_bundles",
    "DATASET_KEY_VISITKOREA_ATTRACTIONS",
    "DATASET_KEY_TOURAPI_GOCAMPING",
    "gocamping_sites_to_bundles",
    # krforest (T-RV-53, ADR-034 8단계 — 휴양림/수목원, MOIS-sibling)
    "RecreationForestItem",
    "ForestSpatialItem",
    "ForestTrailItem",
    "recreation_forests_to_bundles",
    "arboretums_to_bundles",
    "forest_trails_to_bundles",
    "mountain_trail_courses_to_bundles",
    "mountain_trails_to_bundles",
    "dulle_trails_to_bundles",
    "DATASET_KEY_RECREATION_FORESTS",
    "DATASET_KEY_ARBORETUMS",
    "DATASET_KEY_MOUNTAIN_TRAILS",
    "DATASET_KEY_DULLE_TRAILS",
    "RECREATION_FOREST_CATEGORY",
    "ARBORETUM_CATEGORY",
    "FOREST_ROUTE_CATEGORY",
    "FOREST_ROUTE_MARKER_COLOR",
    "KRFOREST_MARKER_COLOR",
    "KRFOREST_PROVIDER_NAME",
    # krforest safety (C05D — 산사태 예보 notice; 산악기상·산불위험은 ADR-105로 제거)
    "LandslideForecastIssueItem",
    "landslide_forecast_issues_to_bundles",
    "landslide_active_lineage_keys",
    "LANDSLIDE_FORECAST_DATASET_KEY",
    "LANDSLIDE_FORECAST_SOURCE_ENTITY_TYPE",
    "LANDSLIDE_FORECAST_MARKER_ICON",
    "LANDSLIDE_FORECAST_MARKER_COLOR",
    # opinet 주유소·유가 (원천 kor-travel-transport)
    "OpinetStationItem",
    "OpinetStationWithPrices",
    "station_prices_to_features_and_values",
    "stations_to_bundles",
    "MCST_EXCLUDED_FILE_DATASETS",
    "MCST_FILE_DATASETS",
    "MCST_MARKER_COLOR",
    "MCST_PROVIDER_NAME",
    "McstDatasetSpec",
    "file_rows_to_bundles",
    "parse_kcisa_coordinates",
    "OPINET_PRODUCT_KEY_MAP",
    "OPINET_PRODUCT_NAME_KO",
    "OPINET_STATION_CATEGORY",
    "OPINET_STATION_MARKER_ICON",
    "OPINET_STATION_MARKER_COLOR",
    # krex (PR#45 — Sprint 2 §2.4 multi-kind; 휴게소 기상은 ADR-105로 제거)
    "KrexRestAreaItem",
    "KrexTrafficNoticeItem",
    "rest_areas_to_bundles",
    "traffic_notices_to_bundles",
    "REST_AREA_CATEGORY",
    "TRAFFIC_NOTICE_CATEGORY",
    "REST_AREA_MARKER_ICON",
    "REST_AREA_MARKER_COLOR",
    "TRAFFIC_NOTICE_MARKER_ICON",
    "TRAFFIC_NOTICE_MARKER_COLOR",
    # mois (Sprint 4a — MOIS 인허가 LOCALDATA, ADR-024/034 ⑦)
    "MoisLicensePlaceRecord",
    "license_record_to_bundle",
    "license_records_to_bundles",
    "resolve_license_category",
    "resolve_license_place_kind",
    "PROMOTED_SERVICE_SLUGS",
    "EXCLUDED_SERVICE_SLUGS",
    "PROMOTED_CATEGORY_BY_SLUG",
    "PROMOTED_PLACE_KIND_BY_SLUG",
    "MOIS_PROVIDER_NAME",
    "MOIS_DATASET_KEY_BULK",
    "MOIS_DATASET_KEY_HISTORY",
    "MOIS_DATASET_KEY_CLOSED",
    "MOIS_DATASET_KEY_DETAIL",
    "MOIS_MARKER_COLOR",
    # knps (Sprint 3 — 국립공원공단, ADR-028/034 ⑤)
    "KnpsPointRecord",
    "KnpsGeometryRecord",
    "knps_point_records_to_bundles",
    "knps_geometry_records_to_bundles",
    "knps_trail_courses_to_bundles",
    "resolve_cultural_resource_category",
    "KNPS_PLACE_DATASETS",
    "KNPS_GEOMETRY_DATASETS",
    "KNPS_PROVIDER_NAME",
    # krheritage (Sprint 3 — 국가유산청, ADR-024/034 ⑥)
    "KrHeritageItem",
    "KrHeritageItemKey",
    "KrHeritageEvent",
    "heritage_items_to_bundles",
    "heritage_events_to_bundles",
    "classify_heritage_kind",
    "resolve_heritage_category",
    "KRHERITAGE_PROVIDER_NAME",
    "KRHERITAGE_DATASET_KEY_HERITAGE",
    "KRHERITAGE_DATASET_KEY_EVENT",
    "HERITAGE_MARKER_COLOR",
    # kor-travel-concierge (YouTube 장소 후보 provider)
    "KorTravelConciergeFeatureItem",
    "kor_travel_concierge_items_to_bundles",
    "KOR_TRAVEL_CONCIERGE_PROVIDER_NAME",
    "DATASET_KEY_YOUTUBE_PLACE_CANDIDATES",
    "KOR_TRAVEL_CONCIERGE_YOUTUBE_CATEGORY_FALLBACK",
    "KOR_TRAVEL_CONCIERGE_MARKER_COLOR",
]
