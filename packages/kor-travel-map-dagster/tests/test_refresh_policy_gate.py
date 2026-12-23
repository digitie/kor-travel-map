"""갱신 정책이 꺼진 자료의 run은 적재 전에 CANCELED로 끝나고 켜진 자료는 그대로 돈다."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from dagster import (
    AssetKey,
    DagsterEventType,
    DagsterInstance,
    DagsterRunStatus,
    Definitions,
    Failure,
    JobDefinition,
    ResourceDefinition,
    define_asset_job,
    execute_job,
    in_process_executor,
    reconstructable,
)
from kortravelcommon.dagster_runtime import RETRY_WAIT_EXECUTOR
from kortravelmap.providers.feature_operation_registry import FEATURE_OPERATION_HANDLERS

from kortravelmap.dagster.assets import FEATURE_LOAD_ASSETS, FEATURE_LOAD_RETRY_POLICY
from kortravelmap.dagster.definitions import (
    DEFAULT_RESOURCE_DEFINITIONS,
    REQUIRED_RESOURCE_KEYS,
)
from kortravelmap.dagster.feature_operation_sensors import _terminal_error
from kortravelmap.dagster.feature_operation_tracking import _guard_from_context_async
from kortravelmap.dagster.mcst_features import MCST_FEATURE_ASSETS
from kortravelmap.dagster.refresh_policy_gate import (
    POLICY_SKIPPED_RUN_TAG,
    disabled_datasets,
    policy_skipped,
    run_operation_groups,
    skip_run,
)
from kortravelmap.dagster.resources import PROVIDER_RECORD_RESOURCE_DEFINITIONS
from kortravelmap.dagster.schedules import (
    FEATURE_LOAD_SCHEDULE_SPECS,
    KNPS_DATASET_SCHEDULE_SPECS,
    _execution_scope_tags,
)

_WELFARE = "feature_place_krforest_welfare"
_POINTS = "feature_place_knps_points"
_FILE_DATA = "feature_place_datagokr_file_data"
_OPERATION_TAG = "kor_travel_map.operation_key"
_ASSETS = {key for item in FEATURE_OPERATION_HANDLERS.values() for key in item.asset_keys}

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
            "asset_check_selection": None,
            "status": DagsterRunStatus.STARTED,
            **values,
        }
    )


def _disabled(run: Any, declared: tuple[str, ...] = ()) -> tuple[str, ...]:
    states = {**_STATES, _landslide_operation(): {"krforest_landslide_forecast_issues": True}}
    groups = run_operation_groups(run, run.tags.get(_OPERATION_TAG))
    return disabled_datasets(run, states, groups=groups, declared=declared)


def _knps_config(dataset_key: str, records: str | None = None) -> dict[str, Any]:
    """``records``를 주면 이름과 레코드가 서로 다른 자료를 고른다."""
    return {
        "resources": {
            "knps_point_dataset_key": {"config": {"dataset_key": dataset_key}},
            "knps_point_records": {
                "config": {"dataset_key": dataset_key if records is None else records}
            },
        }
    }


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
    # run_config가 없으면 resource가 읽는 기본값이다. 선언이 달라도 실제로 읽을 자료를 본다.
    assert _disabled(_run(**job)) == ("knps_visitor_centers",)
    assert _disabled(_run(**job), (cultural,)) == ("knps_visitor_centers",)
    assert _disabled(_run(**job, run_config=_knps_config(cultural)), (shelters,)) == ()
    selected = {"asset_selection": {AssetKey(_POINTS)}}
    assert _disabled(_run(**selected, run_config=_knps_config(cultural))) == ()
    assert _disabled(_run(**selected)) == ("knps_visitor_centers",)


@pytest.mark.parametrize("selected", [{}, {"asset_selection": {AssetKey(_POINTS)}}])
def test_a_knps_run_stops_if_either_resource_picks_a_disabled_dataset(
    selected: dict[str, Any],
) -> None:
    """자료 이름과 레코드를 resource 둘이 따로 고른다. 비운 쪽은 기본값(꺼짐)을 읽는다."""
    run = selected or {"job_name": f"{_POINTS}_job"}
    cultural, shelters = "knps_cultural_resources", "knps_shelters"
    for config in (_knps_config(cultural, shelters), _knps_config(shelters, cultural)):
        assert _disabled(_run(**run, run_config=config)) == (shelters,)
    for config in (_knps_config(cultural, ""), _knps_config("", cultural)):
        assert _disabled(_run(**run, run_config=config)) == ("knps_visitor_centers",)
    only_name = _knps_config(cultural)
    del only_name["resources"]["knps_point_records"]
    assert _disabled(_run(**run, run_config=only_name)) == ("knps_visitor_centers",)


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


@pytest.mark.parametrize("nothing", [None, frozenset()])
def test_asset_job_without_a_selection_covers_every_asset(nothing: frozenset[Any] | None) -> None:
    run = _run(asset_selection=nothing)
    assert _disabled(run) == ("knps_visitor_centers", "krforest_welfare")
    assert len(run_operation_groups(run, None)) == len(_ASSETS) == 31
    checks_only = _run(asset_selection=nothing, asset_check_selection={"check"})
    assert run_operation_groups(checks_only, None) == ()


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
    """정책만 읽는다. 적재나 원장에 닿으면 AttributeError로 드러난다."""

    def __init__(self, states: dict[str, dict[str, bool]]) -> None:
        self._states = states

    async def list_operation_refresh_states(self) -> dict[str, dict[str, bool]]:
        return self._states


def _definitions(states: dict[str, dict[str, bool]], names: set[str], **job: Any) -> Definitions:
    """운영 asset과 운영 resource 그대로. client와 지오코더 같은 이웃만 빈 값으로 바꾼다."""
    keep = {"feature_operation_guard", *PROVIDER_RECORD_RESOURCE_DEFINITIONS}
    return Definitions(
        assets=[
            item
            for item in (*FEATURE_LOAD_ASSETS, *MCST_FEATURE_ASSETS)
            if names & {key.to_user_string() for key in item.keys}
        ],
        resources={
            **{key: ResourceDefinition.none_resource() for key in REQUIRED_RESOURCE_KEYS},
            **{key: DEFAULT_RESOURCE_DEFINITIONS[key] for key in keep},
            "kor_travel_map_client": ResourceDefinition.hardcoded_resource(_Client(states)),
        },
        **job,
    )


def _welfare_job() -> JobDefinition:
    """step을 자식 프로세스로 돌리고 재시도하는 운영과 같은 모양의 job."""
    name = f"{_WELFARE}_job"
    job = define_asset_job(name, selection=[_WELFARE], executor_def=RETRY_WAIT_EXECUTOR)
    return _definitions(_STATES, {_WELFARE}, jobs=[job]).resolve_job_def(name)


def test_a_stopped_run_ends_canceled_without_retrying(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """막힌 run은 재시도를 기다리지 않고 CANCELED로 끝난다. 실패 경보는 FAILURE run만 본다."""
    monkeypatch.syspath_prepend(str(Path(__file__).parent))  # 자식 프로세스가 이 파일을 읽는다
    # 재시도가 한 번이라도 일어나면 기다리는 시간으로도 드러나는 운영 값이다.
    assert FEATURE_LOAD_RETRY_POLICY.max_retries == 3
    assert FEATURE_LOAD_RETRY_POLICY.delay == 60
    with DagsterInstance.local_temp(str(tmp_path)) as instance:
        result = execute_job(
            reconstructable(_welfare_job),
            instance=instance,
            tags={_OPERATION_TAG: f"{_WELFARE}_job", "kor_travel_map.trigger_kind": "schedule"},
        )
        run = instance.get_run_by_id(result.run_id)
        assert run is not None
        logs = instance.all_logs(run.run_id)
        stats = instance.get_run_stats(run.run_id)

    messages = [entry.message for entry in logs]
    kinds = [entry.dagster_event.event_type for entry in logs if entry.dagster_event]
    assert run.status == DagsterRunStatus.CANCELED, messages
    assert kinds.count(DagsterEventType.STEP_START) == 1
    assert DagsterEventType.STEP_UP_FOR_RETRY not in kinds
    assert stats.end_time - stats.start_time < 60
    assert "갱신 정책이 꺼져 건너뜀: krforest_welfare" in messages
    assert policy_skipped(run)
    error = _terminal_error(run)
    assert error is not None
    assert error["failure_reason"] == "refresh_policy_disabled"


def test_every_loading_asset_stops_before_it_reads_anything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """적재 asset 전부를 한 번에 실행한다. 하나라도 검사를 거치지 않으면 다른 오류로 끝난다."""
    calls: list[Any] = []

    def _refuse(_self: socket.socket, address: Any) -> None:
        calls.append(address)
        raise OSError("시험에서는 외부로 나가지 않는다")

    monkeypatch.setattr(socket.socket, "connect", _refuse)
    states = {key: {f"{key}-dataset": False} for key in FEATURE_OPERATION_HANDLERS}
    job = _definitions(states, _ASSETS, executor=in_process_executor)
    with DagsterInstance.ephemeral() as instance:
        result = job.resolve_implicit_global_asset_job_def().execute_in_process(
            instance=instance, raise_on_error=False
        )
        run = instance.get_run_by_id(result.run_id)
        kinds = [
            entry.dagster_event.event_type
            for entry in instance.all_logs(result.run_id)
            if entry.dagster_event
        ]

    failures = {
        event.step_key: event.step_failure_data.error for event in result.get_step_failure_events()
    }
    assert set(failures) == _ASSETS
    for name, error in failures.items():
        assert error is not None
        assert "갱신 정책이 꺼져 건너뜀" in error.message, (name, error.message)
    assert calls == []
    assert DagsterEventType.STEP_UP_FOR_RETRY not in kinds
    assert run is not None
    assert run.status == DagsterRunStatus.CANCELED


@pytest.mark.parametrize(
    "status",
    [
        DagsterRunStatus.CANCELED,
        DagsterRunStatus.FAILURE,
        DagsterRunStatus.SUCCESS,
        DagsterRunStatus.CANCELING,
    ],
)
def test_a_closed_run_is_left_as_it_is(status: DagsterRunStatus) -> None:
    """공용 host나 운영자가 먼저 닫은 run을 다시 CANCELING으로 되돌리지 않는다."""
    with DagsterInstance.ephemeral() as instance:
        run = instance.create_run_for_job(_welfare_job(), status=status)
        with pytest.raises(Failure, match="krforest_welfare") as stopped:
            skip_run(instance, run.run_id, ("krforest_welfare",))
        after = instance.get_run_by_id(run.run_id)
    assert stopped.value.allow_retries is False
    assert after is not None
    assert (after.status, dict(after.tags)) == (status, dict(run.tags))


def test_a_reexecuted_run_does_not_inherit_the_skip_mark() -> None:
    run = _run(status=DagsterRunStatus.CANCELED, tags={POLICY_SKIPPED_RUN_TAG: "parent-run"})
    assert not policy_skipped(run)
    assert "failure_reason" not in (_terminal_error(run) or {})
