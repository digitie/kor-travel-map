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
from dagster import DagsterInstance, build_schedule_context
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
