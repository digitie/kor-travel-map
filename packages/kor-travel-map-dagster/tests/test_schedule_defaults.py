"""Map schedule의 코드 기본 상태가 ``schedule_defaults`` 한 곳에서 정해지는지 검사한다.

## 왜

2026-12-04까지 prod에서 도는 schedule 48개는 코드 기본값이 STOPPED였고 저장된 RUNNING 행으로만
돌았다. n150 회전이 ``reset``(저장 행 삭제 → 코드 기본값)으로 되돌리면 48개가 모두 꺼진다. 이제
``RUNNING_BY_DEFAULT_SCHEDULES``가 정본이다. 이 검사는 세 가지를 본다.

- 목록의 이름이 실재하는 schedule이다 — 오타는 "켰다고 적었는데 reset 뒤 꺼지는" 상태를 만든다.
- 모든 schedule의 기본 상태가 목록과 일치한다 — 한 정의가 목록을 거치지 않고 RUNNING을 박으면
  두 번째 정본이 생긴다.
- 아직 prod에서 켜지 않은 schedule(첫 적재 확인 대기)은 목록 밖이다.
"""

from __future__ import annotations

import pytest
from dagster import DefaultScheduleStatus

from kortravelmap.dagster.definitions import defs
from kortravelmap.dagster.schedule_defaults import (
    DEFAULT_SCHEDULES_ENV,
    RUNNING_BY_DEFAULT_SCHEDULES,
    default_schedule_status,
)
from kortravelmap.dagster.schedules import DISABLED_FEATURE_LOAD_SCHEDULES

#: 2026-12-04 n150 감사에서 정의돼 있으나 prod에서 켜지 않은 schedule — 첫 적재·표본 감사 대기.
PENDING_FIRST_LOAD = frozenset(
    {
        "feature_place_standard_city_parks_monthly_schedule",
        "feature_place_standard_rural_experience_villages_monthly_schedule",
        "feature_place_tourapi_gocamping_weekly_schedule",
        "feature_route_tourapi_durunubi_courses_monthly_schedule",
        "place_wikipedia_supplements_monthly_schedule",
        "tourapi_photo_gallery_images_weekly_schedule",
    }
)


#: forest로 옮기는 숲·산 자료의 schedule. 이관이 끝날 때까지 돌리지 않는다.
FOREST_HANDOVER = frozenset(
    {
        "feature_geometry_knps_records_monthly_schedule",
        "feature_geometry_knps_records_protected_areas_monthly_schedule",
        "feature_place_knps_geosites_monthly_schedule",
        "feature_place_knps_points_campgrounds_monthly_schedule",
        "feature_place_knps_points_monthly_schedule",
        "feature_place_knps_points_restrooms_monthly_schedule",
        "feature_place_knps_points_shelters_monthly_schedule",
        "feature_place_krforest_arboretums_monthly_schedule",
        "feature_place_krforest_recreation_forests_monthly_schedule",
        "feature_place_krforest_welfare_monthly_schedule",
        "feature_route_krforest_dulle_trails_monthly_schedule",
        "feature_route_krforest_mountain_trails_monthly_schedule",
    }
)


def test_running_by_default_names_are_real_schedules() -> None:
    registered = {schedule.name for schedule in defs.schedules}
    missing = sorted(RUNNING_BY_DEFAULT_SCHEDULES - registered)
    assert not missing, "기본 RUNNING 목록에 정의가 없는 이름: " + ", ".join(missing)


def test_every_schedule_default_comes_from_the_list() -> None:
    for schedule in defs.schedules:
        assert schedule.default_status == default_schedule_status(schedule.name), schedule.name


def test_prod_audit_counts() -> None:
    """감사된 49개에서 Weather 7개, 교통 11개, 숲·산 10개를 뺐다."""

    assert len(RUNNING_BY_DEFAULT_SCHEDULES) == 21
    running = {
        schedule.name
        for schedule in defs.schedules
        if schedule.default_status == DefaultScheduleStatus.RUNNING
    }
    assert running == RUNNING_BY_DEFAULT_SCHEDULES


def test_pending_and_disabled_schedules_stay_stopped() -> None:
    assert not (PENDING_FIRST_LOAD & RUNNING_BY_DEFAULT_SCHEDULES)
    assert not (DISABLED_FEATURE_LOAD_SCHEDULES & RUNNING_BY_DEFAULT_SCHEDULES)
    by_name = {schedule.name: schedule for schedule in defs.schedules}
    for name in sorted(PENDING_FIRST_LOAD):
        assert by_name[name].default_status == DefaultScheduleStatus.STOPPED, name


def test_forest_handover_schedules_stay_stopped() -> None:
    """Map에 남는 산사태 예보와 국립공원 문화자원만 계속 돈다."""

    by_name = {schedule.name: schedule for schedule in defs.schedules}
    for name in sorted(FOREST_HANDOVER):
        assert by_name[name].default_status == DefaultScheduleStatus.STOPPED, name
    running = {
        name for name in RUNNING_BY_DEFAULT_SCHEDULES if "krforest" in name or "knps" in name
    }
    assert running == {
        "feature_notice_krforest_landslide_forecast_issues_six_daily_schedule",
        "feature_place_knps_points_cultural_resources_monthly_schedule",
    }


def test_helper_defaults_unknown_names_to_stopped() -> None:
    assert default_schedule_status("no_such_schedule") == DefaultScheduleStatus.STOPPED


def test_non_prod_gate_makes_every_default_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """개발 스택 gate — 새 dev 인스턴스가 공유 키 할당량을 태우지 않게 전부 기본 STOPPED."""

    monkeypatch.setenv(DEFAULT_SCHEDULES_ENV, "stopped")
    for name in RUNNING_BY_DEFAULT_SCHEDULES:
        assert default_schedule_status(name) == DefaultScheduleStatus.STOPPED, name
    monkeypatch.setenv(DEFAULT_SCHEDULES_ENV, " Code ")
    for name in RUNNING_BY_DEFAULT_SCHEDULES:
        assert default_schedule_status(name) == DefaultScheduleStatus.RUNNING, name
    monkeypatch.delenv(DEFAULT_SCHEDULES_ENV)
    assert default_schedule_status("consistency_dedup_refresh_daily_schedule") == (
        DefaultScheduleStatus.RUNNING
    )


def test_non_prod_gate_rejects_typos(monkeypatch: pytest.MonkeyPatch) -> None:
    """오타가 조용히 prod를 멈추거나 dev를 돌리지 않게 로드를 실패시킨다."""

    monkeypatch.setenv(DEFAULT_SCHEDULES_ENV, "stoped")
    with pytest.raises(ValueError, match=DEFAULT_SCHEDULES_ENV):
        default_schedule_status("consistency_dedup_refresh_daily_schedule")

