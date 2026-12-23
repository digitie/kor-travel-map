"""갱신 정책이 꺼진 자료의 run은 시작에서 CANCELED로 끝나고 켜진 자료는 그대로 돈다."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from dagster import (
    AssetKey,
    DagsterInstance,
    DagsterRunStatus,
    Definitions,
    JobDefinition,
    ResourceDefinition,
    RetryPolicy,
    asset,
    define_asset_job,
    execute_job,
    reconstructable,
)
from kortravelcommon.dagster_runtime import RETRY_WAIT_EXECUTOR

from kortravelmap.dagster.feature_operation_sensors import _terminal_error
from kortravelmap.dagster.feature_operation_tracking import (
    _guard_from_context_async,
    feature_operation_guard_resource,
)
from kortravelmap.dagster.refresh_policy_gate import (
    POLICY_SKIPPED_RUN_TAG,
    disabled_datasets,
    policy_skipped,
    run_operation_groups,
)
from kortravelmap.dagster.schedules import (
    FEATURE_LOAD_SCHEDULE_SPECS,
    KNPS_DATASET_SCHEDULE_SPECS,
    _execution_scope_tags,
)

_WELFARE = "feature_place_krforest_welfare"
_POINTS = "feature_place_knps_points"
_FILE_DATA = "feature_place_datagokr_file_data"
_OPERATION_TAG = "kor_travel_map.operation_key"

_STATES = {
    f"{_WELFARE}_job": {"krforest_welfare": False},
    f"{_POINTS}_job": {
        "knps_visitor_centers": False,
        "knps_campgrounds": False,
        "knps_restrooms": False,
        "knps_shelters": False,
        "knps_cultural_resources": True,
    },
}


def _landslide_operation() -> str:
    return next(
        spec.job_name for spec in FEATURE_LOAD_SCHEDULE_SPECS if "landslide" in spec.job_name
    )


def _run(**values: Any) -> Any:
    return SimpleNamespace(
        **{
            "run_id": "run-1",
            "job_name": "__ASSET_JOB",
            "tags": {},
            "run_config": {},
            "asset_selection": None,
            "status": DagsterRunStatus.STARTED,
            **values,
        }
    )


def _disabled(run: Any, declared: tuple[str, ...] = ()) -> tuple[str, ...]:
    states = {**_STATES, _landslide_operation(): {"krforest_landslide_forecast_issues": True}}
    groups = run_operation_groups(run, run.tags.get(_OPERATION_TAG))
    return disabled_datasets(run, states, groups=groups, declared=declared)


def _knps_config(dataset_key: str) -> dict[str, Any]:
    return {"resources": {"knps_point_dataset_key": {"config": {"dataset_key": dataset_key}}}}


@pytest.mark.parametrize(
    "run",
    [
        _run(job_name=f"{_WELFARE}_job", tags={_OPERATION_TAG: f"{_WELFARE}_job"}),
        _run(job_name=f"{_WELFARE}_job"),
        _run(asset_selection={AssetKey(_WELFARE)}),
    ],
    ids=["job", "tag 없는 job", "asset"],
)
def test_every_way_to_start_a_disabled_dataset_is_stopped(run: Any) -> None:
    assert _disabled(run) == ("krforest_welfare",)


def test_landslide_forecast_still_runs() -> None:
    operation = _landslide_operation()
    assert _disabled(_run(job_name=operation, tags={_OPERATION_TAG: operation})) == ()


def test_knps_job_is_judged_by_the_dataset_it_will_load() -> None:
    """KNPS job 하나를 자료마다 나눠 쓴다. 문화자원만 켜져 있다."""
    job = {"job_name": f"{_POINTS}_job", "tags": {_OPERATION_TAG: f"{_POINTS}_job"}}
    cultural, shelters = "knps_cultural_resources", "knps_shelters"
    assert _disabled(_run(**job, run_config=_knps_config(cultural))) == ()
    assert _disabled(_run(**job, run_config=_knps_config(shelters))) == (shelters,)
    # run_config가 없으면 실행 manifest 선언, 그것도 없으면 resource 기본값이다.
    assert _disabled(_run(**job), (cultural,)) == ()
    assert _disabled(_run(**job)) == ("knps_visitor_centers",)
    # job 정의가 물려준 선언보다 실제로 읽을 run_config가 앞선다.
    assert _disabled(_run(**job, run_config=_knps_config(cultural)), (shelters,)) == ()
    selected = {"asset_selection": {AssetKey(_POINTS)}}
    assert _disabled(_run(**selected, run_config=_knps_config(cultural))) == ()
    assert _disabled(_run(**selected)) == ("knps_visitor_centers",)


def test_schedules_left_running_are_stopped_except_cultural_resources() -> None:
    """켜진 채 저장된 schedule이 쏜 run도 같은 자리에서 갈린다."""
    ran = {
        spec.execution_scopes[0].dataset_key
        for spec in (*FEATURE_LOAD_SCHEDULE_SPECS, *KNPS_DATASET_SCHEDULE_SPECS)
        if spec.job_name == f"{_POINTS}_job"
        and not _disabled(
            _run(
                job_name=spec.job_name,
                tags={_OPERATION_TAG: spec.job_name, **_execution_scope_tags(spec)},
                run_config=spec.run_config,
            )
        )
    }
    assert ran == {"knps_cultural_resources"}


def test_a_job_with_several_datasets_stops_only_when_all_are_off() -> None:
    run = _run(job_name="feature_place_mcst_culture_job")
    groups = run_operation_groups(run, None)

    def check(**members: bool) -> tuple[str, ...]:
        states = {"feature_place_mcst_culture_job": members}
        return disabled_datasets(run, states, groups=groups, declared=())

    assert check(a=False, b=True) == ()
    assert check(a=False, b=False) == ("a", "b")


def test_one_disabled_asset_stops_a_mixed_selection() -> None:
    landslide = _landslide_operation().removesuffix("_job")
    selection = {AssetKey(_WELFARE), AssetKey(landslide)}
    assert _disabled(_run(asset_selection=selection)) == ("krforest_welfare",)


def test_shared_asset_looks_at_every_job_that_uses_it() -> None:
    (group,) = run_operation_groups(_run(asset_selection={AssetKey(_FILE_DATA)}), None)
    assert len(group) == 4


def test_runs_that_load_nothing_do_not_read_the_policy() -> None:
    class _NoLookup:
        async def list_operation_refresh_states(self) -> Any:
            raise AssertionError("적재하지 않는 run이 정책을 조회했다")

    run = _run(job_name="feature_update_request_worker")
    context = SimpleNamespace(
        run=run,
        instance=SimpleNamespace(
            get_run_record_by_id=lambda _id: SimpleNamespace(dagster_run=run)
        ),
        resources=SimpleNamespace(kor_travel_map_client=_NoLookup()),
    )
    assert asyncio.run(_guard_from_context_async(context)).operation_key is None


# ---------------------------------------------------------------- 실제 run


class _Client:
    async def list_operation_refresh_states(self) -> dict[str, dict[str, bool]]:
        return _STATES


def _welfare_job() -> JobDefinition:
    """step을 자식 프로세스로 돌리고 재시도하는 운영과 같은 모양의 job."""

    @asset(
        name=_WELFARE,
        required_resource_keys={"feature_operation_guard"},
        retry_policy=RetryPolicy(max_retries=2),
        config_schema={"marker": str},
    )
    def _body(context) -> None:
        Path(context.op_execution_context.op_config["marker"]).write_text("ran", encoding="utf-8")

    return Definitions(
        assets=[_body],
        jobs=[
            define_asset_job(
                f"{_WELFARE}_job", selection=[_body], executor_def=RETRY_WAIT_EXECUTOR
            )
        ],
        resources={
            "kor_travel_map_client": ResourceDefinition.hardcoded_resource(_Client()),
            "feature_operation_guard": feature_operation_guard_resource,
        },
    ).resolve_job_def(f"{_WELFARE}_job")


def test_a_stopped_run_ends_canceled_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """실패 경보는 FAILURE run만 본다. 막힌 run은 CANCELED이고 사유가 run과 원장 오류에 남는다."""
    monkeypatch.syspath_prepend(str(Path(__file__).parent))  # 자식 프로세스가 이 파일을 읽는다
    marker = tmp_path / "marker"
    config = {"ops": {_WELFARE: {"config": {"marker": str(marker)}}}}
    storage = tmp_path / "dagster"
    storage.mkdir()
    with DagsterInstance.local_temp(str(storage)) as instance:
        result = execute_job(
            reconstructable(_welfare_job),
            instance=instance,
            run_config=config,
            tags={_OPERATION_TAG: f"{_WELFARE}_job", "kor_travel_map.trigger_kind": "schedule"},
        )
        run = instance.get_run_by_id(result.run_id)
        assert run is not None
        logs = [entry.message for entry in instance.all_logs(run.run_id)]

    assert run.status == DagsterRunStatus.CANCELED, logs
    assert not marker.exists()
    assert "갱신 정책이 꺼져 건너뜀: krforest_welfare" in logs
    assert policy_skipped(run)
    error = _terminal_error(run)
    assert error is not None
    assert error["failure_reason"] == "refresh_policy_disabled"


def test_a_reexecuted_run_does_not_inherit_the_skip_mark() -> None:
    run = _run(status=DagsterRunStatus.CANCELED, tags={POLICY_SKIPPED_RUN_TAG: "parent-run"})
    assert not policy_skipped(run)
    assert "failure_reason" not in (_terminal_error(run) or {})
