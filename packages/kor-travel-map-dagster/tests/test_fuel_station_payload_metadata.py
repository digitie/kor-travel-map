"""주유소 place 적재 metadata — payload가 바뀐 주유소 수 / 전체."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from kortravelmap.infra.feature_repo import FeatureLoadResult

from kortravelmap.dagster.assets import fuel_station_payload_change_metadata
from kortravelmap.dagster.schedules import FEATURE_LOAD_SCHEDULE_SPECS


def _result(load: FeatureLoadResult) -> Any:
    return SimpleNamespace(load=load)


def test_changed_payloads_over_total() -> None:
    metadata = fuel_station_payload_change_metadata(
        _result(FeatureLoadResult(bundles_total=11_800, source_records_inserted=389))
    )
    assert metadata == {
        "fuel_station_payload_total": 11_800,
        "fuel_station_payload_changed": 389,
        "fuel_station_payload_changed_ratio": 0.033,
    }


def test_an_empty_load_has_a_zero_ratio() -> None:
    metadata = fuel_station_payload_change_metadata(_result(FeatureLoadResult()))
    assert metadata["fuel_station_payload_changed_ratio"] == 0.0


def test_fuel_station_place_loads_daily_outside_the_morning_window() -> None:
    """매일 00:35 KST — 02:15~06:15 월·주간 적재 띠와 05:45~07:00 창 밖."""
    [spec] = [
        spec
        for spec in FEATURE_LOAD_SCHEDULE_SPECS
        if spec.job_name == "feature_place_transport_fuel_stations_job"
    ]
    assert spec.cron_schedule == "35 0 * * *"
