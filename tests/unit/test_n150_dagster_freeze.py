"""`scripts/n150/dagster-freeze.py` — Map location 전체 freeze/unfreeze (감사 §4 #10).

GraphQL은 가짜 webserver(아래 ``_FakeDagster``)가 받는다. instigator 목록은 2026-11-24
n150 Map 구성을 본떠 Weather 퇴역을 반영했다(schedule 43 · sensor 12).
미기동이던 schedule 6개는 소유자 결정으로 켠 뒤의 상태(RUNNING)다. 다른 location
(PinVi·concierge)의 instigator도 같은 webserver에 있어 그것을 건드리지 않는지 본다.
"""

from __future__ import annotations

import hashlib
import http.server
import importlib.util
import json
import sys
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar

import pytest
import yaml

pytestmark = pytest.mark.unit

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "n150" / "dagster-freeze.py"
_MAP = "kortravelmap.dagster.definitions"
_PINVI = "pinvi.etl.definitions"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_ktm_dagster_freeze", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


freeze = _load()

#: 소유자 결정(2026-11-24)으로 켠, 그때까지 한 번도 켜지 않았던 schedule 6개.
_NEWLY_ENABLED = (
    "feature_place_visitkorea_tourist_attractions_daily_schedule",
    "feature_place_standard_special_streets_monthly_schedule",
    "feature_place_standard_traditional_markets_monthly_schedule",
    "feature_place_krheritage_items_monthly_schedule",
    "feature_place_kor_travel_concierge_youtube_monthly_schedule",
)

_RUNNING_SCHEDULES = (
    "cache_target_snapshot_gc_hourly_schedule",
    "consistency_dedup_refresh_daily_schedule",
    "feature_event_krheritage_events_monthly_schedule",
    "feature_event_visitkorea_festivals_daily_schedule",
    "feature_place_datagokr_seoul_bookstores_monthly_schedule",
    "feature_place_khoa_beaches_monthly_schedule",
    "feature_place_knps_points_cultural_resources_monthly_schedule",
    "feature_place_mcst_culture_monthly_schedule",
    "feature_place_mois_licenses_monthly_schedule",
    "feature_place_standard_museums_monthly_schedule",
    "feature_place_standard_parking_lots_monthly_schedule",
    "feature_place_standard_tourist_attractions_monthly_schedule",
    "managed_file_scan_six_hourly_schedule",
    "manual_provider_dedup_detection_daily_schedule",
    "mois_localdata_source_sync_weekly_schedule",
    *_NEWLY_ENABLED,
)

_SENSORS = (
    ("feature_operation_canceled_sensor", "RUN_STATUS", "RUNNING"),
    ("feature_operation_canceling_sensor", "RUN_STATUS", "RUNNING"),
    ("feature_operation_failure_sensor", "RUN_STATUS", "RUNNING"),
    ("feature_operation_queued_sensor", "RUN_STATUS", "RUNNING"),
    ("feature_operation_reconciliation_sensor", "STANDARD", "RUNNING"),
    ("feature_operation_started_sensor", "RUN_STATUS", "RUNNING"),
    ("feature_operation_starting_sensor", "RUN_STATUS", "RUNNING"),
    ("feature_operation_success_sensor", "RUN_STATUS", "RUNNING"),
    ("feature_place_mois_licenses_continuation_sensor", "STANDARD", "STOPPED"),
    ("feature_update_request_failure_sensor", "RUN_STATUS", "RUNNING"),
    ("feature_update_request_queue_sensor", "STANDARD", "RUNNING"),
    ("kor_travel_geo_release_sensor", "STANDARD", "STOPPED"),
)

_RUN_STATUS_SENSORS = {name for name, kind, _ in _SENSORS if kind == "RUN_STATUS"}


#: 코드 기본값이 RUNNING인 것(n150에서는 모두 저장 상태가 있다 — canReset true).
_DEFAULT_RUNNING = {
    "consistency_dedup_refresh_daily_schedule",
    *(name for name, _, status in _SENSORS if status == "RUNNING"),
}


class _FakeDagster:
    """공유 webserver 하나 — Map과 PinVi location의 instigator와 run, sensor tick."""

    def __init__(self) -> None:
        self.state: dict[tuple[str, str, str], dict[str, Any]] = {}
        for name in _RUNNING_SCHEDULES:
            self._add(_MAP, "schedule", name, "RUNNING")
        for name, sensor_type, status in _SENSORS:
            self._add(_MAP, "sensor", name, status, sensor_type)
        # geo release sensor는 n150에서 저장 상태가 없다(canReset false).
        self.state[(_MAP, "sensor", "kor_travel_geo_release_sensor")]["stored"] = False
        self._add(_PINVI, "schedule", "pinvi_weather_retention_horizon_schedule", "RUNNING")
        self._add(_PINVI, "sensor", "pinvi_queue_sensor", "RUNNING", "STANDARD")
        self.runs: list[dict[str, str]] = []
        self.calls: list[str] = []
        #: run 목록 조회 때마다 하나씩 꺼내 Map run 목록을 바꾼다(끝나 가는·새로 뜨는 run).
        self.run_script: list[list[dict[str, str]]] = []
        #: sensor tick 조회마다 하나씩 꺼내는 {sensor 이름: 최신 tick status}. 없으면 SKIPPED.
        #: ``(status, skipReason)``이면 사유를 단 tick, ``None``이면 tick 없음.
        self.tick_script: list[dict[str, str | tuple[str, str] | None]] = []
        self.fail_stop: set[str] = set()
        #: 남은 instigator 조회 수만큼 location이 아직 로드되지 않았다(회전 직후).
        self.not_loaded = 0
        #: 켜면 모든 호출이 전송 층 실패(재시도를 다 쓴 HTTP 500)다.
        self.down = False

    def _add(
        self, location: str, kind: str, name: str, status: str, sensor_type: str | None = None
    ) -> None:
        self.state[(location, kind, name)] = {
            "status": status,
            "origin": f"{location}:{kind}:{name}:origin",
            "selector": f"{location}:{kind}:{name}:selector",
            "sensor_type": sensor_type,
            "default": "RUNNING" if name in _DEFAULT_RUNNING else "STOPPED",
            "stored": True,
            "cron": "15 2 2 * *" if kind == "schedule" else None,
        }

    def status(self, kind: str, name: str, location: str = _MAP) -> str:
        return str(self.state[(location, kind, name)]["status"])

    def entries(self, location: str) -> list[tuple[str, str, dict[str, Any]]]:
        return [(k, n, e) for (loc, k, n), e in self.state.items() if loc == location]

    def _by_origin(self, origin: str, selector: str) -> dict[str, Any]:
        for entry in self.state.values():
            if entry["origin"] == origin and entry["selector"] == selector:
                return entry
        raise AssertionError(f"unknown instigator {origin}")

    def __call__(self, *, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if self.down:
            raise freeze.FreezeError("gave up after 8 attempts: HTTP 500")
        if "KtmFreezeInstigators" in query:
            if self.not_loaded:
                self.not_loaded -= 1
                self.calls.append("not-loaded")
                return {
                    "repositoryOrError": {
                        "__typename": "RepositoryNotFoundError",
                        "message": f"Could not find a repository __repository__ in {_MAP}",
                    }
                }
            return self._instigators(variables)
        if "KtmFreezeSensorTicks" in query:
            return self._ticks(query, variables)
        if "KtmFreezeRuns" in query:
            return self._runs(variables)
        if "KtmFreezeStop" in query:
            return self._stop(query, variables)
        if "KtmFreezeStart" in query or "KtmFreezeReset" in query:
            return self._restore(query, variables)
        raise AssertionError(f"unexpected query {query[:60]}")

    def _instigators(self, variables: dict[str, Any]) -> dict[str, Any]:
        assert variables["s"]["repositoryName"] == "__repository__"
        schedules: list[dict[str, Any]] = []
        sensors: list[dict[str, Any]] = []
        for kind, name, entry in self.entries(variables["s"]["repositoryLocationName"]):
            common = {
                "id": entry["origin"],
                "name": name,
                "defaultStatus": entry["default"],
                "canReset": entry["stored"],
            }
            state = {"selectorId": entry["selector"], "status": entry["status"]}
            if kind == "schedule":
                schedules.append({**common, "cronSchedule": entry["cron"], "scheduleState": state})
            else:
                sensors.append({**common, "sensorType": entry["sensor_type"], "sensorState": state})
        return {
            "repositoryOrError": {
                "__typename": "Repository",
                "schedules": schedules,
                "sensors": sensors,
            }
        }

    def _ticks(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.calls.append("ticks")
        statuses = self.tick_script.pop(0) if self.tick_script else {}
        after = float(variables["after"])
        # 실제 GraphQL처럼 질의가 고른 필드만 싣는다 — 질의에서 skipReason을 빼면 사유가 사라진다.
        selected = {"status", "timestamp", "skipReason"} & set(query.split())
        sensors = []
        for kind, name, _ in self.entries(variables["s"]["repositoryLocationName"]):
            if kind != "sensor":
                continue
            value = statuses.get(name, "SKIPPED")
            status, reason = value if isinstance(value, tuple) else (value, None)
            stamp = after + len(self.calls)  # 조회마다 새 tick
            tick = {"status": status, "timestamp": stamp, "skipReason": reason}
            ticks = [] if status is None else [{k: tick[k] for k in selected}]
            sensors.append({"name": name, "sensorState": {"ticks": ticks}})
        return {"repositoryOrError": {"__typename": "Repository", "sensors": sensors}}

    def _runs(self, variables: dict[str, Any]) -> dict[str, Any]:
        assert variables["repositorySelector"]["repositoryLocationName"] == _MAP
        assert variables["runsFilter"]["tags"] == [
            {"key": ".dagster/repository", "value": f"__repository__@{_MAP}"}
        ], "run 조회는 Map location tag로 좁혀야 한다"
        assert "STARTED" in variables["runsFilter"]["statuses"]
        if self.run_script:
            self.runs = self.run_script.pop(0)
        return {
            "repositoryOrError": {"__typename": "Repository"},
            "runsOrError": {"__typename": "Runs", "results": list(self.runs)},
        }

    def _stop(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        entry = self._by_origin(variables["o"], variables["i"])
        name = entry["origin"].split(":")[2]
        self.calls.append(f"stop:{name}")
        field = "stopRunningSchedule" if "Schedule" in query else "stopSensor"
        if name in self.fail_stop:
            return {field: {"__typename": "PythonError", "message": "boom"}}
        entry["status"] = "STOPPED"
        entry["stored"] = True
        ok = "ScheduleStateResult" if "Schedule" in query else "StopSensorMutationResult"
        return {field: {"__typename": ok}}

    def _restore(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        selector = variables["s"]
        kind = "schedule" if "scheduleName" in selector else "sensor"
        name = selector.get("scheduleName") or selector["sensorName"]
        entry = self.state[(selector["repositoryLocationName"], kind, name)]
        if "KtmFreezeReset" in query:
            self.calls.append(f"reset:{name}")
            entry["status"] = entry["default"]
            entry["stored"] = False
            field = "resetSchedule" if kind == "schedule" else "resetSensor"
        else:
            self.calls.append(f"start:{name}")
            entry["status"] = "RUNNING"
            entry["stored"] = True
            field = "startSchedule" if kind == "schedule" else "startSensor"
        ok = "ScheduleStateResult" if kind == "schedule" else "Sensor"
        return {field: {"__typename": ok}}


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def wall(self) -> float:
        return 1_800_000_000.0 + self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


_NOW = datetime(2026, 11, 25, 1, 30, tzinfo=UTC)
_TARGET = freeze.Target(_MAP, "__repository__")


class _FrozenDatetime(datetime):
    """``freeze.main``이 기본으로 쓰는 벽시계(``datetime.now``)를 ``_NOW``에 묶는다."""

    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return _NOW if tz is None else _NOW.astimezone(tz)


@pytest.fixture(autouse=True)
def _wall_clock_at_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """스냅샷은 ``_NOW``에 찍히는데 ``freeze.main``은 실제 시계로 나이를 잰다.

    그러면 ``--max-age-hours``(48 h)가 지난 날부터 ``main``을 거치는 시험이 나이 거부(3)로
    바뀌어 실패했다(2026-11-27, `_NOW` 뒤 48 h). 시험 안의 시간은 하나여야 한다.
    """
    monkeypatch.setattr(freeze, "datetime", _FrozenDatetime)


def _freeze(
    fake: _FakeDagster,
    path: Path,
    clock: _Clock | None = None,
    now: datetime = _NOW,
    **kwargs: Any,
) -> int:
    clock = clock or _Clock()
    options: dict[str, Any] = {
        "dry_run": False,
        "resume": False,
        "wait_timeout": 600.0,
        "settle": 90.0,
        "poll": 30.0,
    }
    options.update(kwargs)
    return int(
        freeze.cmd_freeze(
            fake,
            _TARGET,
            path,
            clock=clock.monotonic,
            wall=clock.wall,
            sleep=clock.sleep,
            now=lambda: now,
            **options,
        )
    )


def _unfreeze(fake: _FakeDagster, path: Path, **kwargs: Any) -> int:
    options: dict[str, Any] = {"dry_run": False}
    options.update(kwargs)
    return int(freeze.cmd_unfreeze(fake, _TARGET, path, now=lambda: _NOW, **options))


def _map_statuses(fake: _FakeDagster) -> dict[tuple[str, str], str]:
    return {(kind, name): str(e["status"]) for kind, name, e in fake.entries(_MAP)}


def _stops(fake: _FakeDagster) -> list[str]:
    return [call.removeprefix("stop:") for call in fake.calls if call.startswith("stop:")]


def _assert_frozen(fake: _FakeDagster) -> None:
    """Map instigator는 전부 STOPPED다."""

    running = {name for (_, name), status in _map_statuses(fake).items() if status == "RUNNING"}
    assert not running


def _run(job: str = "feature_place_mois_licenses_job") -> dict[str, str]:
    return {"runId": "r1", "status": "STARTED", "jobName": job}


def _active_rows(result: dict[str, Any]) -> list[dict[str, str]]:
    def gql(**kwargs: Any) -> dict[str, Any]:
        assert "MANAGED" in kwargs["variables"]["runsFilter"]["statuses"]
        # 이 값을 모르는 옛 host는 조건에 있으면 조회 전체를 거절한다.
        assert "SUSPENDED" not in kwargs["variables"]["runsFilter"]["statuses"]
        return {
            "repositoryOrError": {"__typename": "Repository"},
            "runsOrError": {"__typename": "Runs", **result},
        }

    return list(freeze.active_runs(gql, _TARGET))


@pytest.mark.parametrize("result", [{}, {"results": None}, {"results": {}}, {"results": [{}]}])
def test_freeze_rejects_incomplete_observation(result: dict[str, Any]) -> None:
    with pytest.raises(freeze.FreezeError):
        _active_rows(result)


def test_freeze_counts_a_run_suspended_while_listing_as_unfinished() -> None:
    row = {**_run(), "status": "SUSPENDED"}
    assert _active_rows({"results": [row]}) == [row]


def test_freeze_rejects_a_finished_run_in_the_unfinished_list() -> None:
    with pytest.raises(freeze.FreezeError, match="run 행"):
        _active_rows({"results": [{**_run(), "status": "SUCCESS"}]})


def test_freeze_checks_raw_limit_including_legacy_runs() -> None:
    rows = [
        {**_run("transport_state_fuel_stations"), "runId": str(i), "status": "MANAGED"}
        for i in range(200)
    ]
    assert len(_active_rows({"results": rows[:-1]})) == 199
    with pytest.raises(freeze.FreezeError, match="상한"):
        _active_rows({"results": rows})


# --------------------------------------------------------------------------- freeze/unfreeze


def test_freeze_stops_every_map_instigator_and_unfreeze_restores_the_exact_snapshot(
    tmp_path: Path,
) -> None:
    fake = _FakeDagster()
    before = _map_statuses(fake)
    snapshot = tmp_path / "freeze.json"

    assert _freeze(fake, snapshot) == 0
    _assert_frozen(fake)
    # 다른 location은 그대로다.
    assert fake.status("schedule", "pinvi_weather_retention_horizon_schedule", _PINVI) == "RUNNING"
    assert fake.status("sensor", "pinvi_queue_sensor", _PINVI) == "RUNNING"

    document = json.loads(snapshot.read_text(encoding="utf-8"))
    assert document["format"] == "ktm-dagster-freeze/v1"
    assert document["location"] == _MAP
    assert document["count"] == len(_RUNNING_SCHEDULES) + len(_SENSORS) == 32
    recorded = {(e["kind"], e["name"]): e["status"] for e in document["instigators"]}
    assert recorded == before

    assert _unfreeze(fake, snapshot) == 0
    assert _map_statuses(fake) == before
    # 의도적으로 STOPPED였던 sensor는 STOPPED로 남는다.
    assert fake.status("sensor", "feature_place_mois_licenses_continuation_sensor") == "STOPPED"
    assert fake.status("sensor", "kor_travel_geo_release_sensor") == "STOPPED"
    assert not any("geo_release" in call for call in fake.calls)
    # 성공한 스냅샷은 옆으로 옮겨져 다음 freeze가 이어 쓰지 않는다(지우지 않는다).
    assert not snapshot.exists()
    assert (tmp_path / "freeze.json.restored-20261125T013000Z").exists()


@pytest.mark.parametrize("name", _NEWLY_ENABLED)
def test_newly_enabled_schedules_are_frozen_and_restored(tmp_path: Path, name: str) -> None:
    fake = _FakeDagster()
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    document = json.loads(snapshot.read_text(encoding="utf-8"))
    entry = next(e for e in document["instigators"] if e["name"] == name)
    assert (entry["kind"], entry["status"]) == ("schedule", "RUNNING")
    assert fake.status("schedule", name) == "STOPPED"
    assert _unfreeze(fake, snapshot) == 0
    assert fake.status("schedule", name) == "RUNNING"


def test_single_file_uses_the_pinned_quiesce_transitions() -> None:
    """호스트에 한 파일만 복사해도 고정한 공용 전환 규칙과 한 바이트도 다르지 않다."""
    start = b"# BEGIN common dagster_quiesce observer transitions"
    end = b"# END common dagster_quiesce observer transitions"

    def block(path: Path) -> bytes:
        data = path.read_bytes()
        assert data.count(start) == data.count(end) == 1
        return data[data.index(start) : data.index(end) + len(end)]

    # CI는 고정한 Common 저장소의 원문도 비교한다. 로컬은 다른 위치의 조회 코드 없이 실행한다.
    expected = "712f34cb23838e2577b76d9556b39aab189283fa8e2a4332472eb30092bf1b57"
    assert hashlib.sha256(block(_SCRIPT)).hexdigest() == expected


def test_unknown_sensor_class_refuses_before_snapshot(tmp_path: Path) -> None:
    fake = _FakeDagster()
    fake.state[_MAP, "sensor", "feature_operation_success_sensor"]["sensor_type"] = None
    snapshot = tmp_path / "freeze.json"
    with pytest.raises(freeze.FreezeError, match="sensorType"):
        _freeze(fake, snapshot)
    assert not snapshot.exists()
    assert not _stops(fake)


@pytest.mark.parametrize("fault", ["run", "launcher", "read", "missing", "empty", "unknown", "id"])
def test_second_stop_confirmation_is_inside_observer_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    fake = _FakeDagster()
    read = freeze.list_instigators
    seen = 0
    launcher = "feature_update_request_queue_sensor"

    def changed(gql: Any, target: Any) -> Any:
        nonlocal seen
        rows = read(gql, target)
        if set(_stops(fake)) >= _RUN_STATUS_SENSORS:
            seen += 1
        if seen != 2:
            return rows
        key = "sensor:" + launcher
        if fault == "run":
            fake.runs = [_run("feature_operation_completion_job")]
        elif fault == "launcher":
            fake.state[_MAP, "sensor", launcher]["status"] = "RUNNING"
            return read(gql, target)
        elif fault == "read":
            raise freeze.FreezeError("lost catalog")
        elif fault == "missing":
            del rows[key]
        elif fault == "empty":
            return {}
        elif fault == "unknown":
            rows[key] = replace(rows[key], status="UNKNOWN")
        else:
            rows[key] = replace(rows[key], selector_id="changed")
        return rows

    monkeypatch.setattr(freeze, "list_instigators", changed)
    snapshot = tmp_path / "freeze.json"
    if fault == "read":
        with pytest.raises(freeze.FreezeError, match="lost catalog"):
            _freeze(fake, snapshot)
    else:
        assert _freeze(fake, snapshot) == 1
    assert seen >= 2
    assert snapshot.exists()
    assert all(fake.status("sensor", name) == "RUNNING" for name in _RUN_STATUS_SENSORS)
    assert fake.status("sensor", launcher) == ("RUNNING" if fault == "launcher" else "STOPPED")


@pytest.mark.parametrize("sensor_type", ["STANDARD", None])
def test_changed_observer_is_not_accepted_as_missing(
    tmp_path: Path, sensor_type: str | None
) -> None:
    fake = _FakeDagster()
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    fake.state[_MAP, "sensor", "feature_operation_success_sensor"]["sensor_type"] = sensor_type
    fake.calls.clear()
    with pytest.raises(freeze.FreezeError):
        _unfreeze(fake, snapshot, accept_missing=True)
    assert snapshot.exists()
    assert not any(call.startswith(("start:", "reset:")) for call in fake.calls)


def test_no_tick_or_success_after_the_shared_deadline(tmp_path: Path) -> None:
    fake = _FakeDagster()
    clock = _Clock()
    assert _freeze(fake, tmp_path / "freeze.json", clock, wait_timeout=100.0) == 1
    assert clock.sleeps == [90.0, 10.0]
    assert not set(_stops(fake)) & _RUN_STATUS_SENSORS


def test_partial_observer_failure_rearms_the_stopped_observers(tmp_path: Path) -> None:
    fake = _FakeDagster()
    fake.fail_stop = {"feature_operation_success_sensor"}
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 1
    assert snapshot.exists()
    assert all(fake.status("sensor", name) == "RUNNING" for name in _RUN_STATUS_SENSORS)
    assert fake.status("sensor", "feature_update_request_queue_sensor") == "STOPPED"
    fake.fail_stop.clear()
    assert _freeze(fake, snapshot, resume=True) == 0
    _assert_frozen(fake)


def test_lost_final_run_read_restores_observers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeDagster()
    read = freeze.active_runs

    def lost(gql: Any, target: Any) -> Any:
        if set(_stops(fake)) >= _RUN_STATUS_SENSORS:
            raise freeze.FreezeError("lost final read")
        return read(gql, target)

    monkeypatch.setattr(freeze, "active_runs", lost)
    snapshot = tmp_path / "freeze.json"
    with pytest.raises(freeze.FreezeError, match="lost final read"):
        _freeze(fake, snapshot)
    assert snapshot.exists()
    assert all(fake.status("sensor", name) == "RUNNING" for name in _RUN_STATUS_SENSORS)


@pytest.mark.parametrize("kind", ["old", "missing_reason", "missing_time", "duplicate"])
def test_incomplete_tick_proof_keeps_observers_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    fake = _FakeDagster()
    read = freeze.latest_sensor_ticks

    def invalid(gql: Any, target: Any, after: float) -> Any:
        ticks = read(gql, target, after)
        tick = ticks["feature_operation_success_sensor"]
        if kind == "old":
            tick["timestamp"] = after - len(fake.calls)
        elif kind == "missing_reason":
            del tick["skipReason"]
        elif kind == "missing_time":
            del tick["timestamp"]
        else:
            tick["timestamp"] = after + 1
        return ticks

    monkeypatch.setattr(freeze, "latest_sensor_ticks", invalid)
    assert _freeze(fake, tmp_path / "freeze.json", wait_timeout=160.0) == 1
    assert not set(_stops(fake)) & _RUN_STATUS_SENSORS


def test_launcher_reenabled_while_waiting_does_not_silence_observers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeDagster()
    read = freeze.latest_sensor_ticks

    def resume(gql: Any, target: Any, after: float) -> Any:
        fake.state[_MAP, "sensor", "feature_update_request_queue_sensor"]["status"] = "RUNNING"
        return read(gql, target, after)

    monkeypatch.setattr(freeze, "latest_sensor_ticks", resume)
    with pytest.raises(freeze.FreezeError, match="launcher"):
        _freeze(fake, tmp_path / "freeze.json")
    assert not set(_stops(fake)) & _RUN_STATUS_SENSORS


@pytest.mark.parametrize("lost", [True, False])
def test_observer_restart_failure_blocks_launchers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lost: bool
) -> None:
    fake = _FakeDagster()
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    restore = freeze.restore

    def broken(gql: Any, target: Any, item: Any, **kwargs: Any) -> Any:
        if item.name == "feature_operation_success_sensor":
            if lost:
                return "reset"
            raise freeze.FreezeError("observer failed")
        return restore(gql, target, item, **kwargs)

    monkeypatch.setattr(freeze, "restore", broken)
    assert _unfreeze(fake, snapshot) == 1
    assert snapshot.exists()
    assert fake.status("sensor", "feature_update_request_queue_sensor") == "STOPPED"
    assert fake.status("schedule", "consistency_dedup_refresh_daily_schedule") == "STOPPED"
    monkeypatch.setattr(freeze, "restore", restore)
    assert _unfreeze(fake, snapshot) == 0


def test_run_status_sensors_stop_last_after_runs_drain_and_ticks_settle(tmp_path: Path) -> None:
    fake = _FakeDagster()
    fake.run_script = [[_run()], [_run()], []]
    fake.tick_script = [{"feature_operation_success_sensor": "SUCCESS"}, {}]
    clock = _Clock()

    assert _freeze(fake, tmp_path / "freeze.json", clock) == 0

    stops = _stops(fake)
    first_observer = min(i for i, name in enumerate(stops) if name in _RUN_STATUS_SENSORS)
    assert set(stops[first_observer:]) == _RUN_STATUS_SENSORS
    assert not set(stops[:first_observer]) & _RUN_STATUS_SENSORS
    assert "feature_update_request_queue_sensor" in stops[:first_observer]
    assert "feature_operation_reconciliation_sensor" in stops[:first_observer]
    # run 대기 poll 둘, settle, 그다음 SKIPPED tick을 두 시각에 볼 때까지 poll — success
    # sensor가 첫 조회에서 SUCCESS라 하나 더 기다린다.
    assert clock.sleeps == [30.0, 30.0, 90.0, 30.0, 30.0]


def test_a_run_launched_by_the_success_sensor_during_settle_is_awaited(tmp_path: Path) -> None:
    """``feature_operation_success_sensor``는 completion job run을 낸다 — 그것도 기다린다."""

    fake = _FakeDagster()
    completion = _run("feature_operation_completion_job")
    # 대기: 0 → settle 뒤: completion run → 대기: 아직 → 0 → settle 뒤: 0.
    fake.run_script = [[], [completion], [completion], [], []]
    clock = _Clock()

    assert _freeze(fake, tmp_path / "freeze.json", clock) == 0
    # settle·두 번째 SKIPPED tick → completion run 대기 → settle·두 번째 SKIPPED tick.
    assert clock.sleeps == [90.0, 30.0, 30.0, 90.0, 30.0]
    _assert_frozen(fake)


def test_lagging_run_status_sensor_keeps_observers_running(tmp_path: Path) -> None:
    fake = _FakeDagster()
    fake.tick_script = [{"feature_operation_failure_sensor": None}] * 50

    assert _freeze(fake, tmp_path / "freeze.json", wait_timeout=200.0) == 1
    for name in _RUN_STATUS_SENSORS:
        assert fake.status("sensor", name) == "RUNNING"


def test_launcher_stop_failure_keeps_run_status_sensors_running(tmp_path: Path) -> None:
    fake = _FakeDagster()
    fake.fail_stop = {"managed_file_scan_six_hourly_schedule"}
    snapshot = tmp_path / "freeze.json"

    assert _freeze(fake, snapshot) == 1
    for name in _RUN_STATUS_SENSORS:
        assert fake.status("sensor", name) == "RUNNING"
    assert not set(_stops(fake)) & _RUN_STATUS_SENSORS

    fake.fail_stop = set()
    assert _freeze(fake, snapshot, resume=True) == 0
    _assert_frozen(fake)


def test_run_appearing_while_observers_stop_restores_them(tmp_path: Path) -> None:
    fake = _FakeDagster()
    # 대기: 0 → settle 뒤: 0 → run-status sensor 정지 직후: 새 run.
    fake.run_script = [[], [], [_run()]]

    assert _freeze(fake, tmp_path / "freeze.json") == 1
    for name in _RUN_STATUS_SENSORS:
        assert fake.status("sensor", name) == "RUNNING"
    assert fake.status("sensor", "feature_update_request_queue_sensor") == "STOPPED"


def test_timeout_keeps_run_status_sensors_running_and_resume_continues(tmp_path: Path) -> None:
    fake = _FakeDagster()
    fake.runs = [_run()]
    snapshot = tmp_path / "freeze.json"

    assert _freeze(fake, snapshot, wait_timeout=60.0) == 1
    for name in _RUN_STATUS_SENSORS:
        assert fake.status("sensor", name) == "RUNNING"
    assert fake.status("sensor", "feature_update_request_queue_sensor") == "STOPPED"
    first = snapshot.read_text(encoding="utf-8")

    fake.runs = []
    assert _freeze(fake, snapshot) == 3, "--resume 없이 기존 스냅샷을 이어 쓰지 않는다"
    assert _freeze(fake, snapshot, resume=True) == 0
    # 이어 하기는 스냅샷을 덮어쓰지 않는다 — 원래 RUNNING이던 것이 그대로 적혀 있다.
    assert snapshot.read_text(encoding="utf-8") == first
    assert _unfreeze(fake, snapshot) == 0
    assert fake.status("schedule", "consistency_dedup_refresh_daily_schedule") == "RUNNING"


def test_resume_refuses_when_a_non_snapshot_instigator_was_turned_on(tmp_path: Path) -> None:
    fake = _FakeDagster()
    fake.runs = [_run()]
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot, wait_timeout=0.0) == 1
    # 창 안에서 누가 STOPPED였던 sensor를 켰다.
    fake.state[(_MAP, "sensor", "kor_travel_geo_release_sensor")]["status"] = "RUNNING"
    fake.calls.clear()

    assert _freeze(fake, snapshot, resume=True) == 3
    assert not _stops(fake)


def test_resume_refuses_a_stale_snapshot(tmp_path: Path) -> None:
    fake = _FakeDagster()
    fake.runs = [_run()]
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot, wait_timeout=0.0) == 1
    fake.calls.clear()
    assert _freeze(fake, snapshot, now=_NOW + timedelta(hours=25), resume=True) == 3
    assert not _stops(fake)


def test_resume_names_recorded_running_launchers_it_stops_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """스냅샷이 RUNNING으로 적은 것이 창 안에서 다시 켜지면 거부 없이 다시 멈추고 이름을 남긴다."""

    fake = _FakeDagster()
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    mcst = fake.state[(_MAP, "schedule", "feature_place_mcst_culture_monthly_schedule")]
    mcst["status"] = "RUNNING"
    capsys.readouterr()

    assert _freeze(fake, snapshot, resume=True) == 0
    out = capsys.readouterr().out
    assert "launcher 1개가 지금 RUNNING" in out
    assert "    schedule:feature_place_mcst_culture_monthly_schedule" in out
    assert mcst["status"] == "STOPPED"


def test_failed_freeze_prints_how_to_roll_back_and_unfreeze_does(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """1로 끝난 freeze를 접는 길 — 같은 스냅샷의 unfreeze가 부분 freeze를 되돌린다."""

    fake = _FakeDagster()
    before = _map_statuses(fake)
    fake.fail_stop = {"managed_file_scan_six_hourly_schedule"}
    snapshot = tmp_path / "freeze.json"

    assert freeze.main(["freeze", "--snapshot", str(snapshot)], gql=fake) == 1
    out = capsys.readouterr().out
    assert f"rollback: 접으려면 unfreeze --snapshot {snapshot}" in out

    assert freeze.main(["unfreeze", "--snapshot", str(snapshot)], gql=fake) == 0
    assert _map_statuses(fake) == before


def test_refused_freeze_changes_nothing_and_offers_no_rollback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """창 안의 회전이 새 파일로 freeze하면 거부(3)된다 — 아무것도 안 바꿨으니 되돌릴 것도 없다."""

    fake = _FakeDagster()
    assert _freeze(fake, tmp_path / "window.json") == 0
    frozen = _map_statuses(fake)
    capsys.readouterr()
    fake.calls.clear()

    rotation = tmp_path / "rotation.json"
    assert freeze.main(["freeze", "--snapshot", str(rotation)], gql=fake) == 3
    out = capsys.readouterr().out
    assert "rollback" not in out
    assert not rotation.exists()
    assert not fake.calls
    assert _map_statuses(fake) == frozen


def test_existing_snapshot_is_refused_before_asking_the_webserver(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """이미 있는 파일(창 스냅샷)로 ``--resume`` 없이 부르면 webserver가 실패해도 3이다.

    파일 검사가 webserver 조회 뒤에 있으면 HTTP 500이 2가 되고, 2의 rollback 안내가 아무것도
    바꾸지 않은 호출에 남의 파일을 unfreeze하라고 적었다(#1552 리뷰).
    """

    fake = _FakeDagster()
    window = tmp_path / "window.json"
    assert _freeze(fake, window) == 0
    capsys.readouterr()
    fake.down = True  # 어떤 GraphQL 호출이든 실패한다 — 3이면 webserver에 묻지 않았다.

    assert freeze.main(["freeze", "--snapshot", str(window)], gql=fake) == 3
    out = capsys.readouterr().out
    assert "REFUSE: 스냅샷이 이미 있다" in out
    assert "rollback" not in out
    assert window.exists()


def test_resumed_snapshot_gets_the_rollback_hint_when_the_webserver_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--resume``으로 이어 받은 파일은 이번 호출의 것이다 — 2로 끝나도 되돌리는 길을 적는다."""

    fake = _FakeDagster()
    fake.runs = [_run()]
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot, wait_timeout=0.0) == 1
    capsys.readouterr()
    fake.down = True

    assert freeze.main(["freeze", "--snapshot", str(snapshot), "--resume"], gql=fake) == 2
    out = capsys.readouterr().out
    assert f"rollback: 접으려면 unfreeze --snapshot {snapshot}" in out


@pytest.mark.parametrize("include", [False, True])
def test_freeze_drains_even_legacy_runs(tmp_path: Path, include: bool) -> None:
    fake = _FakeDagster()
    legacy = "transport_state_rest_area_food_schedule"
    fake._add(_MAP, "schedule", legacy, "RUNNING")
    before = _map_statuses(fake)
    food = _run("transport_state_rest_area_food")
    fake.run_script = [[food], [food], []]
    clock = _Clock()
    snapshot = tmp_path / "rotation.json"

    assert _freeze(fake, snapshot, clock, include_state=include) == 0
    assert "RUNNING" not in _map_statuses(fake).values()
    assert legacy in _stops(fake)
    # 상태 run 대기 poll 둘, settle, 두 번째 SKIPPED tick.
    assert clock.sleeps == [30.0, 30.0, 90.0, 30.0]

    assert _unfreeze(fake, snapshot) == 0
    assert _map_statuses(fake) == before


def test_include_state_on_a_fully_frozen_location_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """창 freeze가 상태 schedule까지 멈췄으면(#1541 판) 회전 freeze도 거부된다 — 끊길 run이 없다."""

    fake = _FakeDagster()
    assert _freeze(fake, tmp_path / "window.json", include_state=True) == 0
    capsys.readouterr()
    fake.calls.clear()

    rotation = tmp_path / "rotation.json"
    assert _freeze(fake, rotation, include_state=True) == 3
    assert "이미 얼어" in capsys.readouterr().out
    assert not rotation.exists()
    assert not fake.calls


def test_unfreeze_waits_for_the_location_to_load_after_a_rotation(tmp_path: Path) -> None:
    """회전 직후 webserver는 location을 다시 싣기 전까지 ``RepositoryNotFoundError``를 낸다.

    전송 층은 5xx·연결 오류만 다시 시도하므로 기다리지 않으면 unfreeze가 곧바로 2로 끝나고 Map
    location이 얼어 있는 채 남는다.
    """

    fake = _FakeDagster()
    before = _map_statuses(fake)
    snapshot = tmp_path / "rotation.json"
    assert _freeze(fake, snapshot) == 0
    fake.not_loaded = 3
    clock = _Clock()

    assert _unfreeze(fake, snapshot, clock=clock.monotonic, sleep=clock.sleep) == 0
    assert clock.sleeps == [10.0, 10.0, 10.0]
    assert _map_statuses(fake) == before


def test_unfreeze_that_cannot_reach_the_location_says_map_is_still_frozen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _FakeDagster()
    snapshot = tmp_path / "rotation.json"
    assert _freeze(fake, snapshot) == 0
    frozen = _map_statuses(fake)
    fake.not_loaded = 1
    capsys.readouterr()

    argv = ["unfreeze", "--snapshot", str(snapshot), "--location-wait", "0"]
    assert freeze.main(argv, gql=fake) == 2
    out = capsys.readouterr().out
    assert "RepositoryNotFoundError" in out
    assert "retry: Map location이 아직 (일부) 얼어 있다" in out
    assert snapshot.exists()
    assert _map_statuses(fake) == frozen

    assert freeze.main(argv, gql=fake) == 0
    assert not snapshot.exists()


def test_unfreeze_missing_after_a_rotation_says_map_is_still_frozen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """회전이 이름을 지우면 1이고 스냅샷이 남는다 — 그동안 다음 freeze는 그 파일로 거부(3)한다."""

    fake = _FakeDagster()
    snapshot = tmp_path / "rotation.json"
    assert _freeze(fake, snapshot) == 0
    del fake.state[(_MAP, "schedule", "feature_place_khoa_beaches_monthly_schedule")]
    capsys.readouterr()

    assert freeze.main(["unfreeze", "--snapshot", str(snapshot)], gql=fake) == 1
    out = capsys.readouterr().out
    assert "retry: Map location이 아직 (일부) 얼어 있다" in out
    assert "--accept-missing" in out
    assert freeze.main(["freeze", "--snapshot", str(snapshot)], gql=fake) == 3


def test_unfreeze_of_a_broken_snapshot_gives_no_retry_hint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = tmp_path / "freeze.json"
    snapshot.write_text("{}", encoding="utf-8")
    assert freeze.main(["unfreeze", "--snapshot", str(snapshot)], gql=_FakeDagster()) == 2
    assert "retry" not in capsys.readouterr().out


def test_resume_without_a_snapshot_is_refused(tmp_path: Path) -> None:
    fake = _FakeDagster()
    assert _freeze(fake, tmp_path / "freeze.json", resume=True) == 3
    assert not _stops(fake)


def test_new_snapshot_of_an_already_frozen_location_is_refused(tmp_path: Path) -> None:
    """다른 경로로 다시 돌리면 얼어 있는 상태를 스냅샷해 unfreeze가 아무것도 켜지 못한다."""

    fake = _FakeDagster()
    assert _freeze(fake, tmp_path / "a" / "freeze.json") == 0
    fake.calls.clear()
    other = tmp_path / "b" / "freeze.json"
    assert _freeze(fake, other) == 3
    assert not other.exists()
    assert not fake.calls


def test_relative_snapshot_path_is_rejected() -> None:
    fake = _FakeDagster()
    assert freeze.main(["freeze", "--snapshot", "freeze.json"], gql=fake) == 2
    assert freeze.main(["unfreeze", "--snapshot", "freeze.json"], gql=fake) == 2
    assert not fake.calls


def test_unfreeze_requires_a_snapshot(tmp_path: Path) -> None:
    fake = _FakeDagster()
    assert freeze.main(["unfreeze", "--snapshot", str(tmp_path / "absent.json")], gql=fake) == 2
    assert not fake.calls


_ONE = [{"kind": "schedule", "name": "x", "status": "RUNNING"}]


@pytest.mark.parametrize(
    "document",
    [
        {"location": _PINVI, "instigators": _ONE, "count": 1},
        {"location": _MAP, "instigators": [], "count": 0},
        {"location": _MAP, "instigators": _ONE, "count": 2},
    ],
    ids=["other-location", "empty", "count-mismatch"],
)
def test_unfreeze_rejects_a_bad_snapshot(tmp_path: Path, document: dict[str, Any]) -> None:
    fake = _FakeDagster()
    snapshot = tmp_path / "freeze.json"
    payload = {
        "format": "ktm-dagster-freeze/v1",
        "repository": "__repository__",
        "taken_at": _NOW.isoformat(),
        **document,
    }
    snapshot.write_text(json.dumps(payload), encoding="utf-8")
    assert freeze.main(["unfreeze", "--snapshot", str(snapshot)], gql=fake) == 2
    assert not fake.calls


def test_unfreeze_reports_missing_names_and_starts_run_status_sensors_first(
    tmp_path: Path,
) -> None:
    fake = _FakeDagster()
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    # 창 안의 배포가 schedule 하나의 이름을 지웠다.
    del fake.state[(_MAP, "schedule", "consistency_dedup_refresh_daily_schedule")]
    fake.calls.clear()

    assert _unfreeze(fake, snapshot) == 1
    restored = [call.split(":", 1)[1] for call in fake.calls]
    observer_positions = [i for i, name in enumerate(restored) if name in _RUN_STATUS_SENSORS]
    assert observer_positions == list(range(len(_RUN_STATUS_SENSORS)))
    assert snapshot.exists(), "불완전한 unfreeze는 스냅샷을 남긴다"

    # 사람이 확인한 뒤 명시적으로 받아들이면 보관하고 끝난다.
    assert _unfreeze(fake, snapshot, accept_missing=True) == 0
    assert not snapshot.exists()


def test_code_default_running_is_reset_and_only_overrides_are_started(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """코드 기본값이 RUNNING이면 저장 상태가 있었어도 reset(코드가 정본), 아니면 start(override)."""

    fake = _FakeDagster()
    queue = fake.state[(_MAP, "sensor", "feature_update_request_queue_sensor")]
    queue["stored"] = False
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    fake.calls.clear()
    capsys.readouterr()

    assert _unfreeze(fake, snapshot) == 0
    assert "reset:feature_update_request_queue_sensor" in fake.calls
    assert queue["status"] == "RUNNING"
    assert queue["stored"] is False
    # 저장 상태가 있던 기본 RUNNING도 reset — 저장 행을 남기지 않는다.
    assert "reset:feature_operation_success_sensor" in fake.calls
    assert fake.state[(_MAP, "sensor", "feature_operation_success_sensor")]["stored"] is False
    # 이 fixture(2026-11-24 n150)의 schedule은 코드 기본 STOPPED라 start — override로 알린다.
    assert "start:feature_place_mois_licenses_monthly_schedule" in fake.calls
    out = capsys.readouterr().out
    assert "override schedule:feature_place_mois_licenses_monthly_schedule" in out


def test_after_default_flip_unfreeze_resets_everything_but_the_campaign_sensor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """2026-12-04 기본값 전환 뒤: 표본의 schedule은 reset으로 RUNNING, 일부러 켠 sensor만 start.

    스냅샷은 전환 전(기본 STOPPED)에 찍고 회전이 새 정의를 실었다 — 지금 정의의 기본값을 본다.
    """

    fake = _FakeDagster()
    continuation = fake.state[(_MAP, "sensor", "feature_place_mois_licenses_continuation_sensor")]
    continuation["status"] = "RUNNING"  # MOIS 캠페인 동안 운영자가 켰다
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot, include_state=True) == 0
    for kind, _, entry in fake.entries(_MAP):
        if kind == "schedule":
            entry["default"] = "RUNNING"  # 회전이 기본 RUNNING 정의를 실었다
    fake.calls.clear()
    capsys.readouterr()

    assert _unfreeze(fake, snapshot) == 0
    started = sorted(call for call in fake.calls if call.startswith("start:"))
    assert started == ["start:feature_place_mois_licenses_continuation_sensor"]
    for kind, name, entry in fake.entries(_MAP):
        if kind == "schedule":
            assert (entry["status"], entry["stored"]) == ("RUNNING", False), name
    assert fake.status("sensor", "kor_travel_geo_release_sensor") == "STOPPED"
    out = capsys.readouterr().out
    overrides = [line for line in out.splitlines() if line.startswith("  override ")]
    assert overrides == [
        "  override sensor:feature_place_mois_licenses_continuation_sensor: now=RUNNING "
        "code_default=STOPPED (이번에 start로 되살림)"
        " — 계속 이 상태여야 하면 코드 기본값으로 옮긴다"
    ]


def test_unfreeze_of_a_schedule_with_a_new_cron_starts_before_reset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """cron이 바뀐 schedule만 start 뒤 reset한다. 멈춰 둔 schedule은 cron이 바뀌어도 그대로다."""

    fake = _FakeDagster()
    moved, held, same = _RUNNING_SCHEDULES[:3]
    fake.state[(_MAP, "schedule", held)]["status"] = "STOPPED"  # 운영자가 멈췄다
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    for name in (moved, held, same):
        fake.state[(_MAP, "schedule", name)]["default"] = "RUNNING"
    for name in (moved, held):
        fake.state[(_MAP, "schedule", name)]["cron"] = "25 2 7 * *"
    fake.calls.clear()
    capsys.readouterr()

    assert _unfreeze(fake, snapshot, dry_run=True) == 0
    assert f"would start+reset (cron이 바뀜) schedule:{moved}" in capsys.readouterr().out
    assert _unfreeze(fake, snapshot) == 0
    touched = [call for call in fake.calls if call.endswith((f":{moved}", f":{held}", f":{same}"))]
    assert touched == [f"start:{moved}", f"reset:{moved}", f"reset:{same}"]
    assert fake.state[(_MAP, "schedule", moved)]["stored"] is False
    assert fake.status("schedule", moved) == "RUNNING"
    assert fake.status("schedule", held) == "STOPPED"


def test_unfreeze_of_a_snapshot_without_crons_resets_as_before(tmp_path: Path) -> None:
    fake = _FakeDagster()
    name = _RUNNING_SCHEDULES[0]
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    document = json.loads(snapshot.read_text(encoding="utf-8"))
    for entry in document["instigators"]:
        del entry["cron"]
    snapshot.write_text(json.dumps(document), encoding="utf-8")
    fake.state[(_MAP, "schedule", name)].update(default="RUNNING", cron="25 2 7 * *")
    fake.calls.clear()

    assert _unfreeze(fake, snapshot) == 0
    assert [call for call in fake.calls if call.endswith(f":{name}")] == [f"reset:{name}"]


def test_status_lists_overrides_against_the_code_default(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = _FakeDagster()
    assert freeze.cmd_status(fake, _TARGET, None) == 0
    out = capsys.readouterr().out
    # 2026-11-24 fixture: 기본 STOPPED·RUNNING schedule 전부가 override(drift)다.
    expected = len(_RUNNING_SCHEDULES) - 1  # consistency_dedup_refresh는 기본 RUNNING
    assert f"overrides (지금 상태 != 코드 기본값)={expected}" in out


def test_default_demoted_running_to_stopped_between_freeze_and_unfreeze(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """drift: 스냅샷은 RUNNING인데 회전이 코드 기본값을 RUNNING→STOPPED로 내렸다.

    - 스냅샷 때 저장 행이 없었다(코드 기본값 덕에 돌았다) → 되살리지 않고 reset — 코드가 내린 결정.
      start로 되살리면 저장된 RUNNING 행이 새 기본값을 영구히 덮는다.
    - 저장 행이 있었다(운영자가 start했다) → start로 되살리고 override로 알린다(예외 보존).
    """

    fake = _FakeDagster()
    dedup = fake.state[(_MAP, "schedule", "consistency_dedup_refresh_daily_schedule")]
    dedup["stored"] = False  # 코드 기본 RUNNING 덕에 돌던 schedule(reset 뒤 정상 상태)
    success = fake.state[(_MAP, "sensor", "feature_operation_success_sensor")]
    assert (dedup["default"], success["default"], success["stored"]) == ("RUNNING",) * 2 + (True,)
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    dedup["default"] = "STOPPED"  # 회전이 기본값을 내린 정의를 실었다
    success["default"] = "STOPPED"
    fake.calls.clear()
    capsys.readouterr()

    assert _unfreeze(fake, snapshot, dry_run=True) == 0
    out = capsys.readouterr().out
    assert "would reset (코드 기본값이 STOPPED로 내려감) schedule:consistency_dedup_refresh" in out
    assert not [call for call in fake.calls if call.startswith(("start:", "reset:"))]

    assert _unfreeze(fake, snapshot) == 0
    assert "reset:consistency_dedup_refresh_daily_schedule" in fake.calls
    assert "start:consistency_dedup_refresh_daily_schedule" not in fake.calls
    assert (dedup["status"], dedup["stored"]) == ("STOPPED", False)
    assert "start:feature_operation_success_sensor" in fake.calls
    assert (success["status"], success["stored"]) == ("RUNNING", True)
    out = capsys.readouterr().out
    assert (
        "override sensor:feature_operation_success_sensor: now=RUNNING code_default=STOPPED"
    ) in out
    assert "override schedule:consistency_dedup_refresh_daily_schedule" not in out


def test_dry_runs_change_nothing(tmp_path: Path) -> None:
    fake = _FakeDagster()
    before = _map_statuses(fake)
    snapshot = tmp_path / "freeze.json"

    assert _freeze(fake, snapshot, dry_run=True) == 0
    assert not snapshot.exists()
    assert _map_statuses(fake) == before
    assert not _stops(fake)

    assert _freeze(fake, snapshot) == 0
    stopped = _map_statuses(fake)
    fake.calls.clear()
    assert _unfreeze(fake, snapshot, dry_run=True) == 0
    assert _map_statuses(fake) == stopped
    assert snapshot.exists()
    assert not fake.calls


def test_status_is_read_only(capsys: pytest.CaptureFixture[str]) -> None:
    fake = _FakeDagster()
    assert freeze.main(["status"], gql=fake) == 0
    out = capsys.readouterr().out
    assert "feature_place_krheritage_items_monthly_schedule" in out
    assert "pinvi" not in out
    assert not fake.calls


def test_default_location_is_the_workspace_location() -> None:
    root = Path(__file__).resolve().parents[2]
    workspace = yaml.safe_load((root / "docker" / "workspace.yaml").read_text(encoding="utf-8"))
    location = workspace["load_from"][0]["grpc_server"]["location_name"]
    assert location == freeze.DEFAULT_LOCATION


# --------------------------------------------------------------------------- HTTP transport


@pytest.mark.parametrize(
    "url",
    [
        "ftp://secret-host.invalid/graphql",
        "http://user:hunter2@secret-host.invalid/graphql",
        "::bad",
    ],
)
def test_bad_endpoint_is_rejected_without_echoing_it(
    url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KTM_DAGSTER_FREEZE_GRAPHQL_URL", url)
    assert freeze.main(["status"]) == 2
    out = capsys.readouterr().out
    assert "secret-host" not in out
    assert "hunter2" not in out


def test_basic_auth_is_not_sent_over_plain_http_to_a_remote_host(tmp_path: Path) -> None:
    auth = tmp_path / "auth"
    auth.write_text("user:pw\n", encoding="utf-8")
    with pytest.raises(freeze.FreezeError, match="https 또는 loopback"):
        freeze.http_transport("http://dagster.example/graphql", auth_file=str(auth))
    freeze.http_transport("https://dagster.example/graphql", auth_file=str(auth))
    freeze.http_transport("http://127.0.0.1:1/graphql", auth_file=str(auth))


def test_basic_auth_file_errors_are_input_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tmp_path / "bad"
    bad.write_text("no-colon\n", encoding="utf-8")
    with pytest.raises(freeze.FreezeError):
        freeze._basic_auth_header(str(bad))
    monkeypatch.setenv("KTM_DAGSTER_FREEZE_BASIC_AUTH_FILE", str(tmp_path / "absent"))
    assert freeze.main(["status"]) == 2


class _Handler(http.server.BaseHTTPRequestHandler):
    replies: ClassVar[list[tuple[int, bytes, dict[str, str]]]] = []
    seen: ClassVar[list[dict[str, str]]] = []

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        self.rfile.read(length)
        type(self).seen.append(dict(self.headers))
        status, body, headers = type(self).replies.pop(0)
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return None


@pytest.fixture
def server() -> Iterator[str]:
    _Handler.replies = []
    _Handler.seen = []
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/graphql"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_transport_retries_5xx_and_non_json_then_succeeds(server: str) -> None:
    _Handler.replies = [
        (500, b"boom", {}),
        (200, b"<html>proxy</html>", {}),
        (200, json.dumps({"data": {"ok": 1}}).encode(), {}),
    ]
    sleeps: list[float] = []
    post = freeze.http_transport(server, sleep=sleeps.append)
    assert post(query="{ ok }", variables={}) == {"ok": 1}
    assert sleeps == [2, 5]


def test_transport_does_not_follow_redirects_with_credentials(server: str, tmp_path: Path) -> None:
    auth = tmp_path / "auth"
    auth.write_text("user:pw\n", encoding="utf-8")
    _Handler.replies = [(307, b"", {"location": "http://elsewhere.invalid/graphql"})]
    post = freeze.http_transport(server, auth_file=str(auth), sleep=lambda _: None)
    with pytest.raises(freeze.FreezeError, match="HTTP 307"):
        post(query="{ ok }", variables={})
    assert len(_Handler.seen) == 1


def test_one_skipped_tick_is_not_enough(tmp_path: Path) -> None:
    """다른 location의 사건만 읽은 tick도 SKIPPED일 수 있다 — 서로 다른 두 시각을 요구한다."""

    fake = _FakeDagster()
    clock = _Clock()
    assert _freeze(fake, tmp_path / "freeze.json", clock) == 0
    assert fake.calls.count("ticks") == 2
    assert clock.sleeps == [90.0, 30.0]


def test_a_skipped_tick_with_a_reason_handled_an_event_and_is_not_caught_up(
    tmp_path: Path,
) -> None:
    """``feature_update_request_failure_sensor``는 실패 사건 하나를 처리할 때마다 SkipReason을 낸다.

    Dagster run-status sensor 감싸개는 사용자 함수가 돌려준 값을 내고 그 tick을 끝낸다 — tick은
    SKIPPED지만 사건 하나를 처리했고, 실패가 몰리면 뒤에 사건이 남아 있다. 처리할 사건이 없던
    tick만 사유가 없거나 Dagster가 정한 문구다(감싸개가 아무것도 내지 않는다).
    """

    fake = _FakeDagster()
    handled = ("SKIPPED", "Dagster feature update worker failed: run_id=r9 request_id=q9")
    fake.tick_script = [{"feature_update_request_failure_sensor": handled}] * 3
    clock = _Clock()

    assert _freeze(fake, tmp_path / "freeze.json", clock) == 0
    # 사유 있는 SKIPPED 세 번은 따라잡음이 아니다 — 그 뒤 사유 없는 tick을 서로 다른 두 시각에 본다.
    assert fake.calls.count("ticks") == 5
    assert clock.sleeps == [90.0, 30.0, 30.0, 30.0, 30.0]


_EMPTY_TICK = "Sensor function returned an empty result"


@pytest.mark.parametrize(
    ("reason", "caught_up"),
    [
        (_EMPTY_TICK, True),
        ("", True),
        (f"{_EMPTY_TICK}: r9", False),
        (f" {_EMPTY_TICK}", False),
    ],
)
def test_only_the_exact_empty_tick_message_counts_as_no_event(
    tmp_path: Path, reason: str, caught_up: bool
) -> None:
    """Dagster 1.13.35는 처리할 사건이 없던 tick에도 정해진 문구를 사유로 넣는다."""

    fake = _FakeDagster()
    sensor = "feature_update_request_failure_sensor"
    fake.tick_script = [{sensor: ("SKIPPED", reason)}] * 2
    clock = _Clock()

    assert _freeze(fake, tmp_path / "freeze.json", clock) == 0
    assert fake.calls.count("ticks") == (2 if caught_up else 4)


@pytest.mark.parametrize("late", [False, True])
def test_resume_verifies_every_original_observer_even_when_idle(tmp_path: Path, late: bool) -> None:
    fake = _FakeDagster()
    path = tmp_path / "freeze.json"
    observer = "feature_operation_success_sensor"
    assert _freeze(fake, path) == 0
    fake.calls.clear()
    fake.run_script = [[], [], [_run()] if late else []]
    assert _freeze(fake, path, resume=True) == int(late)
    assert fake.calls.index(f"reset:{observer}") < fake.calls.index("ticks")
    assert fake.calls.count("ticks") >= 2
    for name in _RUN_STATUS_SENSORS:
        assert fake.status("sensor", name) == ("RUNNING" if late else "STOPPED")
    assert fake.status("sensor", "kor_travel_geo_release_sensor") == "STOPPED"


def test_resume_rejects_missing_or_unconfirmed_observer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeDagster()
    path = tmp_path / "freeze.json"
    assert _freeze(fake, path) == 0
    monkeypatch.setattr(freeze, "restore", lambda *args: "started")
    fake.calls.clear()
    assert _freeze(fake, path, resume=True) == 1
    assert "ticks" not in fake.calls
    del fake.state[_MAP, "sensor", "feature_operation_success_sensor"]
    assert _freeze(fake, path, resume=True) == 3
    assert path.exists()


def test_resume_restores_run_status_sensors_left_off_while_runs_exist(tmp_path: Path) -> None:
    """앞선 시도가 run-status sensor를 멈춘 뒤 run이 생겼으면 이어 하기는 관찰부터 되살린다."""

    fake = _FakeDagster()
    snapshot = tmp_path / "freeze.json"
    fake.runs = [_run()]
    assert _freeze(fake, snapshot, wait_timeout=0.0) == 1
    # 중단으로 run-status sensor 하나가 꺼진 채 남았다.
    success = fake.state[(_MAP, "sensor", "feature_operation_success_sensor")]
    success["status"] = "STOPPED"
    fake.calls.clear()

    assert _freeze(fake, snapshot, resume=True, wait_timeout=0.0) == 1
    assert fake.calls[0] == "reset:feature_operation_success_sensor", "관찰을 먼저 되살린다"
    assert success["status"] == "RUNNING"


def test_unfreeze_refuses_a_stale_snapshot(tmp_path: Path) -> None:
    fake = _FakeDagster()
    snapshot = tmp_path / "freeze.json"
    assert _freeze(fake, snapshot) == 0
    fake.calls.clear()
    later = _NOW + timedelta(hours=49)
    assert freeze.cmd_unfreeze(fake, _TARGET, snapshot, dry_run=False, now=lambda: later) == 3
    assert not [call for call in fake.calls if not call.startswith("ticks")]
    assert snapshot.exists()
    result = freeze.cmd_unfreeze(
        fake, _TARGET, snapshot, dry_run=False, max_age_hours=72.0, now=lambda: later
    )
    assert result == 0


def test_unexpected_response_shape_is_an_error_not_a_traceback() -> None:
    def gql(*, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        return {"repositoryOrError": {"__typename": "Repository", "schedules": [{"name": "x"}]}}

    assert freeze.main(["status"], gql=gql) == 2
