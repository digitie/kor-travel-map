"""어떤 Map schedule이 코드 기본값으로 도는가 — 그 결정의 단일 정본.

Dagster ``default_status``는 인스턴스에 저장된 상태(instigator 행)가 **없을 때만** 쓰인다.
UI·API에서 ``start``/``stop``을 한 번이라도 하면 그 행이 코드 기본값을 덮고 배포를 넘어
살아남는다. 2026-12-04까지 Map은 schedule을 전부 ``STOPPED``로 만들고 prod에서 켠 상태(저장된
RUNNING 행)를 정본으로 삼았다 — 그래서 ``reset``(저장 행 삭제 → 코드 기본값)으로 되돌리는
회전·freeze는 prod schedule 48개를 꺼 버렸다.

이제 **코드가 정본이다.** prod에서 의도해서 돌리는 schedule은 이 목록에 이름을 두어 기본
``RUNNING``으로 만든다. 목록 밖의 schedule은 기본 ``STOPPED``다 — 새 schedule이 배포만으로 돌지
않게 하는 장치는 그대로다 (첫 적재 확인·``start`` 뒤 **다음** 배포에서 이 목록에 넣는다 —
같은 배포에 섞으면 code-server 로드 즉시, 회전 drain 중에도 돈다. ``scripts/n150/README.md``).
저장된 행은 drift다: 운영자가 일부러 바꾼 예외(override)만 남기고, 회전은 ``reset``으로 코드
기본값에 수렴한다(``scripts/n150/dagster-freeze.py`` unfreeze).

목록은 2026-12-04 n150 Map location 읽기 전용 감사(Dagster GraphQL)에서 코드 기본 STOPPED·저장
RUNNING이던 schedule 48개 전부와 기존 기본 RUNNING인 consistency/dedup refresh다. 48개 모두 의도
근거가 있었다 (feature 적재 = 2026-11 운영자 활성·2026-11-24 소유자 결정 6개, 수집 실패 감사
2026-11-23 §1.1 "정상"; Valkey 상태 = ADR-114 D7/W8 "운영 enable 전까지 STOPPED"의 enable 완료;
maintenance = 각 정의의 "운영 enable 전까지 STOPPED"의 enable 완료). 대조는
``tests/test_schedule_defaults.py``.

**여기 없는 것**: sensor(기본값은 각 정의가 갖는다 — MOIS continuation sensor는 캠페인 동안만 켜는
기본 STOPPED), prod에서 아직 켜지 않은
schedule(도시공원·농촌체험마을·고캠핑·두루누비·위키백과·사진 갤러리 — 첫 적재 확인 대기),
``DISABLED_FEATURE_LOAD_SCHEDULES``(정의 자체가 없다).

**비운영 스택 gate**: ``KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES``가 ``stopped``이면 목록과 상관없이
모든 schedule의 코드 기본값이 STOPPED다. 개발 스택(``scripts/run-admin-stack.sh``)은 이것을 기본으로
켠다 — 새 dev 인스턴스(저장 행 없음)의 daemon이 49개를 바로 돌려 공유 data.go.kr·TourAPI 키의
일일 할당량을 태우지 않게 한다. 값이 없거나 ``code``이면 위 목록대로다(prod·CI). 다른 값은 로드를
실패시킨다 — 오타가 조용히 prod를 멈추거나 dev를 돌리지 않게. gate는 **코드 기본값만** 바꾼다:
그 환경에서 UI·API로 ``start``한 저장 행은 그대로 돈다. prod code-server에는 이 변수를 두지 않는다.
"""

from __future__ import annotations

import os
from typing import Final

from dagster import DefaultScheduleStatus

__all__ = [
    "DEFAULT_SCHEDULES_ENV",
    "RUNNING_BY_DEFAULT_SCHEDULES",
    "default_schedule_status",
]

DEFAULT_SCHEDULES_ENV: Final = "KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES"
"""``code``(기본, 목록대로) 또는 ``stopped``(비운영 스택 — 전부 기본 STOPPED)."""

RUNNING_BY_DEFAULT_SCHEDULES: Final[frozenset[str]] = frozenset(
    {
        # feature 적재 — 2026-11 prod에서 운영자가 켬
        # (그중 6개는 2026-11-24 소유자 결정, 감사 §4 #11)
        "feature_event_krheritage_events_monthly_schedule",
        "feature_event_visitkorea_festivals_daily_schedule",
        "feature_geometry_knps_records_monthly_schedule",
        "feature_geometry_knps_records_protected_areas_monthly_schedule",
        "feature_notice_krforest_landslide_forecast_issues_six_daily_schedule",
        "feature_place_datagokr_seoul_bookstores_monthly_schedule",
        "feature_place_khoa_beaches_monthly_schedule",
        "feature_place_knps_points_campgrounds_monthly_schedule",
        "feature_place_knps_points_cultural_resources_monthly_schedule",
        "feature_place_knps_points_monthly_schedule",
        "feature_place_knps_points_restrooms_monthly_schedule",
        "feature_place_knps_points_shelters_monthly_schedule",
        "feature_place_kor_travel_concierge_youtube_monthly_schedule",
        "feature_place_krforest_arboretums_monthly_schedule",
        "feature_place_krforest_recreation_forests_monthly_schedule",
        "feature_place_krheritage_items_monthly_schedule",
        "feature_place_mcst_culture_monthly_schedule",
        "feature_place_mois_licenses_monthly_schedule",
        "feature_place_standard_museums_monthly_schedule",
        "feature_place_standard_parking_lots_monthly_schedule",
        "feature_place_standard_special_streets_monthly_schedule",
        "feature_place_standard_tourist_attractions_monthly_schedule",
        "feature_place_standard_traditional_markets_monthly_schedule",
        "feature_place_transport_airports_monthly_schedule",
        "feature_place_transport_ferry_ports_weekly_schedule",
        "feature_place_transport_fuel_stations_weekly_schedule",
        "feature_place_transport_rail_stations_weekly_schedule",
        "feature_place_transport_rest_areas_weekly_schedule",
        "feature_place_visitkorea_tourist_attractions_daily_schedule",
        "feature_route_krforest_dulle_trails_monthly_schedule",
        "feature_route_krforest_mountain_trails_monthly_schedule",
        # Valkey 상태 적재(ADR-114) — PinVi가 읽는 날씨·교통 상태
        "transport_state_airports_schedule",
        "transport_state_fuel_stations_schedule",
        "transport_state_highway_incidents_schedule",
        "transport_state_rest_area_food_schedule",
        "transport_state_rest_area_fuel_prices_schedule",
        "transport_state_rest_areas_schedule",
        "weather_state_current_schedule",
        "weather_state_daily_summaries_schedule",
        "weather_state_forecast_external_schedule",
        "weather_state_forecast_mid_schedule",
        "weather_state_forecast_short_schedule",
        "weather_state_forecast_ultra_short_schedule",
        "weather_state_locations_schedule",
        # maintenance·운영 보조
        "cache_target_snapshot_gc_hourly_schedule",
        "consistency_dedup_refresh_daily_schedule",
        "managed_file_scan_six_hourly_schedule",
        "manual_provider_dedup_detection_daily_schedule",
        "mois_localdata_source_sync_weekly_schedule",
    }
)
"""코드 기본값이 ``RUNNING``인 Map schedule 이름. 여기 없는 schedule은 기본 ``STOPPED``다."""


def default_schedule_status(schedule_name: str) -> DefaultScheduleStatus:
    """``schedule_name``의 코드 기본 상태 — 목록에 있으면 RUNNING, 없으면 STOPPED.

    ``KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES=stopped``(비운영 스택)이면 늘 STOPPED다.
    """

    if _all_stopped():
        return DefaultScheduleStatus.STOPPED
    if schedule_name in RUNNING_BY_DEFAULT_SCHEDULES:
        return DefaultScheduleStatus.RUNNING
    return DefaultScheduleStatus.STOPPED


def _all_stopped() -> bool:
    value = os.environ.get(DEFAULT_SCHEDULES_ENV, "").strip().lower()
    if value in {"", "code"}:
        return False
    if value == "stopped":
        return True
    raise ValueError(f"{DEFAULT_SCHEDULES_ENV} must be 'code' or 'stopped', got {value!r}")
