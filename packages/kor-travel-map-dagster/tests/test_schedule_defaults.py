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
        "feature_event_mcst_culture_events_weekly_schedule",
        "feature_place_mois_public_restrooms_monthly_schedule",
        "feature_place_standard_hot_springs_monthly_schedule",
        "feature_place_standard_local_heritages_monthly_schedule",
        "feature_place_standard_tourist_information_centers_monthly_schedule",
        "feature_place_standard_city_parks_monthly_schedule",
        "feature_place_standard_rural_experience_villages_monthly_schedule",
        "feature_place_tourapi_gocamping_weekly_schedule",
        "feature_route_tourapi_durunubi_courses_monthly_schedule",
        "place_supplement_datagokr_barrier_free_hotels_monthly_schedule",
        "place_supplement_datagokr_century_stores_monthly_schedule",
        "place_supplement_datagokr_city_tours_monthly_schedule",
        "place_supplement_datagokr_good_price_stores_monthly_schedule",
        "place_supplement_enckc_articles_monthly_schedule",
        "place_supplement_krheritage_boundaries_monthly_schedule",
        "place_supplement_krheritage_palace_buildings_monthly_schedule",
        "place_supplement_visitkorea_barrier_free_daily_schedule",
        "place_supplement_visitkorea_concentration_daily_schedule",
        "place_supplement_visitkorea_spot100_monthly_schedule",
        "place_wikipedia_supplements_monthly_schedule",
        "tourapi_photo_gallery_images_weekly_schedule",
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
    """감사된 49개에서 Weather 7개, 교통 11개, 숲·산 11개를 뺐다."""

    assert len(RUNNING_BY_DEFAULT_SCHEDULES) == 20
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


def test_cultural_resources_keep_their_stored_schedule_name() -> None:
    """Dagster에 저장된 켜짐 상태와 cron override가 이 이름에 묶여 있다.

    같은 job의 옛 기본 일정(``feature_place_knps_points_monthly_schedule``)은 꺼진 채 저장돼
    있어, 그 이름을 다시 쓰면 문화자원 수집이 조용히 멈춘다.
    """
    [schedule] = [s for s in defs.schedules if s.job_name == "feature_place_knps_points_job"]
    assert schedule.name == "feature_place_knps_points_cultural_resources_monthly_schedule"
    assert schedule.cron_schedule == "49 3 3 * *"
    assert schedule.default_status == DefaultScheduleStatus.RUNNING


def test_forest_collections_are_gone() -> None:
    """숲·산 자료는 kor-travel-forest가 수집한다."""
    names = {s.name for s in defs.schedules} | {s.job_name for s in defs.schedules}
    assert not {n for n in names if any(k in n for k in ("krforest", "krmount", "geosites"))}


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

