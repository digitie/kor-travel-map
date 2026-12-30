"""수집 목록이 Dagster 정의와 맞고, 저장한 주기와 갱신 정책이 일정에 실리는지 본다."""

from __future__ import annotations

import os
import subprocess
import sys
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from dagster import (
    DagsterInstance,
    DefaultScheduleStatus,
    Definitions,
    ScheduleDefinition,
    build_schedule_context,
    job,
)
from dagster._core.remote_representation.external import RemoteRepository, RemoteSchedule
from dagster._core.remote_representation.external_data import RepositorySnap
from dagster._core.remote_representation.handle import RepositoryHandle
from kortravelcommon.collection_spec import INTERNAL, check_collections, locked_reason
from kortravelcommon.dagster_schedule_settings import load_schedule_settings
from kortravelcommon.schedule_settings import ScheduleSetting
from kortravelmap.core.dagster_collections import CATALOG, DEFAULT_SCHEDULE_CRONS

from kortravelmap.dagster import collection_settings
from kortravelmap.dagster.collection_settings import SCHEDULE_SETTINGS, SCHEDULE_TARGETS
from kortravelmap.dagster.definitions import defs

pytestmark = pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)

_PLACE = "feature_place_standard_museums_monthly_schedule"
_PLACE_JOB = "feature_place_standard_museums_job"
_CLEANUP = "cache_target_snapshot_gc_hourly_schedule"
_SECRET = "collection-settings-secret-sentinel"
_REPO = Path(__file__).resolve().parents[3]


def _saved(cron: str) -> ScheduleSetting:
    now = datetime.now(UTC)
    return ScheduleSetting(_PLACE, cron, DEFAULT_SCHEDULE_CRONS[_PLACE], 3, None, None, None,
                           now, "admin", "시험")


def test_catalogue_describes_exactly_the_defined_schedules() -> None:
    assert check_collections(CATALOG) == []
    defined = {schedule.name: schedule for schedule in defs.schedules}
    assert defined.keys() == DEFAULT_SCHEDULE_CRONS.keys() == SCHEDULE_TARGETS.keys()
    for name, schedule in defined.items():
        assert schedule.cron_schedule == DEFAULT_SCHEDULE_CRONS[name], name
        assert SCHEDULE_TARGETS[name][0] == schedule.job_name, name
        assert schedule.metadata["kortravel/default_cron"].value == DEFAULT_SCHEDULE_CRONS[name]


def test_december_schedule_changes_match_the_approved_korean_times() -> None:
    # 2026-12-23 승인표. API와 Dagster가 같은 상수를 잘못 바꿔도 발견한다.
    # 국가유산 행사는 기존 저장 상태를 잇기 위해 이름만 monthly로 유지한다.
    approved = {
        "mois_localdata_source_sync_weekly_schedule": "10 22 * * 0",
        "feature_place_mois_licenses_monthly_schedule": "20 10 18 * *",
        "feature_place_krheritage_items_monthly_schedule": "25 2 7 * *",
        "feature_event_krheritage_events_monthly_schedule": "5 4 * * 3",
        "feature_place_mcst_culture_monthly_schedule": "25 2 8 * *",
        "feature_place_standard_museums_monthly_schedule": "10 3 4 * *",
        "feature_place_standard_tourist_attractions_monthly_schedule": "25 3 4 * *",
        "feature_place_standard_traditional_markets_monthly_schedule": "10 3 5 * *",
        "feature_place_standard_parking_lots_monthly_schedule": "10 3 6 * *",
        "feature_place_standard_special_streets_monthly_schedule": "10 3 9 * *",
        "feature_place_datagokr_seoul_bookstores_monthly_schedule": "20 3 9 * *",
        "feature_place_khoa_beaches_monthly_schedule": "30 3 9 * *",
    }
    defined = {schedule.name: schedule for schedule in defs.schedules}
    for name, cron in approved.items():
        assert DEFAULT_SCHEDULE_CRONS[name] == cron, name
        assert defined[name].cron_schedule == cron, name
        assert defined[name].execution_timezone == "Asia/Seoul", name
    # 산사태 예보는 Forest가 수집한다. Map에 같은 수집을 다시 등록하지 않는다.
    assert not any("landslide" in name for name in defined)


def test_cleanup_and_ordered_schedules_cannot_be_changed() -> None:
    locked = {spec.schedule for spec in CATALOG.specs if locked_reason(spec) is not None}
    assert locked == {spec.schedule for spec in CATALOG.specs if spec.kind == INTERNAL} | {
        "feature_place_mois_licenses_monthly_schedule",
        "mois_localdata_source_sync_weekly_schedule",
    }
    for spec in CATALOG.specs:
        assert not (spec.schedule in locked and spec.edit.editable), spec.schedule


def test_saved_cron_is_loaded_only_where_it_may_change() -> None:
    cleanup = _saved("0 0 * * *")
    settings = load_schedule_settings(
        lambda: {_PLACE: _saved("5 2 11 * *"), _CLEANUP: cleanup},
        CATALOG.specs,
        is_code_server=lambda: True,
    )
    assert settings.cron(_PLACE, DEFAULT_SCHEDULE_CRONS[_PLACE]) == "5 2 11 * *"
    assert settings.metadata(_PLACE)["kortravel/cron_revision"] == "3"
    assert settings.cron(_CLEANUP, DEFAULT_SCHEDULE_CRONS[_CLEANUP]) == "15 * * * *"


def _policy(monkeypatch: pytest.MonkeyPatch, states: Any) -> None:
    def read(_connection: object) -> Any:
        if isinstance(states, Exception):
            raise states
        return states

    engine = SimpleNamespace(connect=lambda: nullcontext(object()))
    monkeypatch.setattr(collection_settings, "collection_engine", lambda: engine)
    monkeypatch.setattr(collection_settings, "read_operation_refresh_states", read)
    monkeypatch.setattr(SCHEDULE_SETTINGS, "collection_block", collection_settings._policy_block)


def _runs(name: str) -> int:
    schedule = defs.resolve_schedule_def(name)
    with (
        DagsterInstance.local_temp() as instance,
        build_schedule_context(instance=instance) as context,
    ):
        return len(schedule.evaluate_tick(context).run_requests)


@pytest.mark.parametrize(
    ("states", "place"),
    [
        ({_PLACE_JOB: {"standard_museums": True}}, 1),
        ({_PLACE_JOB: {"standard_museums": False}}, 0),
        (OSError("db down"), 0),
    ],
    ids=["on", "off", "unknown"],
)
def test_policy_stops_the_collection_but_not_the_cleanup(
    monkeypatch: pytest.MonkeyPatch, states: Any, place: int
) -> None:
    _policy(monkeypatch, states)
    assert _runs(_PLACE) == place
    assert _runs(_CLEANUP) == 1


def _loaded(crons: dict[str, str], status: DefaultScheduleStatus) -> dict[str, RemoteSchedule]:
    """이 주기로 코드 위치를 읽었을 때 daemon과 화면이 보는 일정."""

    @job
    def collect() -> None:
        pass

    definitions = Definitions(
        jobs=[collect],
        schedules=[
            ScheduleDefinition(name=name, cron_schedule=cron, job=collect, default_status=status)
            for name, cron in crons.items()
        ],
    )
    repository = RemoteRepository(
        RepositorySnap.from_def(definitions.get_repository_def()),
        RepositoryHandle.for_test(location_name="map", repository_name="__repository__"),
        auto_materialize_use_sensors=True,
    )
    return {schedule.name: schedule for schedule in repository.get_schedules()}


# Dagster가 정의를 직렬화하면서 스스로 읽는 옛 속성이다.
@pytest.mark.filterwarnings(
    "ignore:Property `ScheduleDefinition.environment_vars` is deprecated:DeprecationWarning"
)
@pytest.mark.parametrize("stored", ["RUNNING", "STOPPED"])
def test_stored_status_survives_a_cron_change(stored: str) -> None:
    """꺼 둔 일정은 주기를 바꾸고 정의를 다시 읽어도 꺼져 있고, 켜 둔 일정은 켜져 있다."""
    opposite = (
        DefaultScheduleStatus.STOPPED if stored == "RUNNING" else DefaultScheduleStatus.RUNNING
    )
    before = _loaded(DEFAULT_SCHEDULE_CRONS, opposite)
    after = _loaded(dict.fromkeys(DEFAULT_SCHEDULE_CRONS, "7 5 9 * *"), opposite)
    with DagsterInstance.local_temp() as instance:
        for schedule in before.values():
            if stored == "RUNNING":
                instance.start_schedule(schedule)
            else:
                instance.stop_schedule(
                    schedule.get_remote_origin_id(), schedule.selector_id, schedule
                )
        for name, schedule in after.items():
            assert schedule.cron_schedule == "7 5 9 * *" != before[name].cron_schedule
            kept = instance.get_instigator_state(
                schedule.get_remote_origin_id(), schedule.selector_id
            )
            assert kept is not None, name
            assert schedule.get_current_instigator_state(kept).status.value == stored, name


def test_definitions_load_without_the_database() -> None:
    """code server는 DB가 없어도 뜬다. 접속 정보는 출력에 나오지 않는다."""
    source = [str(_REPO / "packages/kor-travel-map-dagster/src"), str(_REPO / "src")]
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import kortravelcommon.dagster_schedule_settings as s\n"
            "s.load_schedule_settings.__kwdefaults__.update("
            "is_code_server=lambda: True, attempts=1)\n"
            "from kortravelmap.dagster.definitions import defs\n"
            f"print(defs.resolve_schedule_def('{_PLACE}').metadata['kortravel/cron_source'].value)",
        ],
        check=False,
        capture_output=True,
        cwd=_REPO,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join([*source, os.environ.get("PYTHONPATH", "")]),
            "KOR_TRAVEL_MAP_PG_DSN": f"postgresql+asyncpg://u:{_SECRET}@127.0.0.1:1/map",
        },
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("unverified")
    assert _SECRET not in result.stdout + result.stderr
