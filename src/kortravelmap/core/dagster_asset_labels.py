"""Dagster asset 한국어 표시명 상수."""

from __future__ import annotations

from typing import Final

DAGSTER_ASSET_KOREAN_LABELS: Final[dict[str, str]] = {
    "feature_place_transport_fuel_stations": "주유소 위치",
    "feature_place_transport_rest_areas": "고속도로 휴게소",
    "feature_place_krheritage_items": "국가유산",
    "feature_event_krheritage_events": "국가유산 행사",
    "feature_place_mois_licenses": "인허가 장소",
    "feature_place_knps_points": "국립공원 지점",
    "feature_geometry_knps_records": "국립공원 경로/구역",
    "feature_place_krforest_recreation_forests": "자연휴양림",
    "feature_place_krforest_arboretums": "수목원",
    "feature_place_krforest_welfare": "산림복지진흥원 소속기관",
    "feature_place_knps_geosites": "국가지질공원 지질명소",
    "feature_place_datagokr_river_museums": "강문화관",
    "feature_place_datagokr_visiting_breweries": "찾아가는 양조장",
    "feature_place_transport_shelters": "졸음쉼터",
    "feature_place_krmount_points": "숲길 POI",
    "feature_route_krmount_courses": "숲길 GPX 코스",
    "feature_route_krforest_mountain_trails": "산림청 등산로",
    "feature_route_krforest_dulle_trails": "산림청 둘레길",
    "feature_route_tourapi_durunubi_courses": "두루누비 걷기·자전거 코스(TourAPI)",
    "feature_notice_krforest_landslide_forecast_issues": "산림청 산사태 예보",
    "feature_place_standard_museums": "박물관/미술관",
    "feature_place_standard_tourist_attractions": "관광지",
    "feature_place_standard_parking_lots": "주차장",
    "feature_place_standard_special_streets": "지역특화거리",
    "feature_place_standard_traditional_markets": "전통시장",
    "feature_place_standard_city_parks": "도시공원",
    "feature_place_standard_rural_experience_villages": "농어촌체험휴양마을",
    "feature_place_visitkorea_tourist_attractions": "관광지·문화·레포츠(TourAPI)",
    "feature_place_tourapi_gocamping": "캠핑장(고캠핑)",
    "feature_place_datagokr_file_data": "공공 파일 장소",
    "feature_place_khoa_beaches": "해수욕장",
    "feature_place_transport_airports": "공항",
    "feature_place_transport_rail_stations": "철도역",
    "feature_place_transport_ferry_ports": "여객선 항구",
    "feature_place_kor_travel_concierge_youtube": "영상 기반 장소 후보",
    "feature_event_visitkorea_festivals": "축제·행사(TourAPI)",
    "feature_place_mcst_culture": "문화시설 파일데이터",
}
"""asset code-level name → 한국어 표시명."""
