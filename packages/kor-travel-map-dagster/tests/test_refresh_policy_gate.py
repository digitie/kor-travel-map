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
from kortravelmap.dagster.heritage_extended import feature_place_krheritage_extended_heritages
from kortravelmap.dagster.mcst_features import MCST_FEATURE_ASSETS
from kortravelmap.dagster.refresh_policy_gate import (
    POLICY_SKIPPED_RUN_TAG,
    disabled_datasets,
    policy_skipped,
    run_operation_groups,
    skip_run,
)
from kortravelmap.dagster.resources import PROVIDER_RECORD_RESOURCE_DEFINITIONS
from kortravelmap.dagster.tourism_places import TOURISM_FEATURE_ASSETS

_MUSEUMS = "feature_place_standard_museums"
_FILE_DATA = "feature_place_datagokr_file_data"
#: 공공데이터 파일 asset 하나를 자료별 job이 나눠 쓴다. 책방이 asset의 기본값이다.
_BOOKSTORES_KEY = "datagokr_seoul_bookstores"
_MUSLIM_KEY = "datagokr_gyeonggi_muslim_friendly_restaurants"
_JEJU_KEY = "datagokr_jeju_local_restaurants"
_BOOKSTORES, _MUSLIM, _JEJU = (
    f"feature_place_{key}" for key in (_BOOKSTORES_KEY, _MUSLIM_KEY, _JEJU_KEY)
)
_OPERATION_TAG = "kor_travel_map.operation_key"
_ASSETS = {key for item in FEATURE_OPERATION_HANDLERS.values() for key in item.asset_keys}

_STATES = {
    f"{_MUSEUMS}_job": {"datagokr_museums": False},
    f"{_BOOKSTORES}_job": {_BOOKSTORES_KEY: False},
    f"{_MUSLIM}_job": {_MUSLIM_KEY: False},
    f"{_JEJU}_job": {_JEJU_KEY: True},
}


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
    groups = run_operation_groups(run, run.tags.get(_OPERATION_TAG))
    return disabled_datasets(run, _STATES, groups=groups, declared=declared)


def _file_config(dataset_key: str, records: str | None = None) -> dict[str, Any]:
    """``records``를 주면 이름과 레코드가 서로 다른 자료를 고른다."""
    return {
        "resources": {
            "datagokr_file_data_dataset_key": {"config": {"dataset_key": dataset_key}},
            "datagokr_file_data_records": {
                "config": {"dataset_key": dataset_key if records is None else records}
            },
        }
    }


@pytest.mark.parametrize(
    "run",
    [
        _run(job_name=f"{_MUSEUMS}_job", tags={_OPERATION_TAG: f"{_MUSEUMS}_job"}),
        _run(job_name=f"{_MUSEUMS}_job"),
        _run(asset_selection={AssetKey(_MUSEUMS)}),
    ],
    ids=["job", "tag 없는 job", "asset"],
)
def test_every_way_to_start_a_disabled_dataset_is_stopped(run: Any) -> None:
    assert _disabled(run) == ("datagokr_museums",)


def test_a_shared_asset_is_judged_by_the_dataset_it_will_load() -> None:
    selected = {"asset_selection": {AssetKey(_FILE_DATA)}}
    assert _disabled(_run(**selected, run_config=_file_config(_JEJU_KEY))) == ()
    assert _disabled(_run(**selected, run_config=_file_config(_MUSLIM_KEY))) == (_MUSLIM_KEY,)
    # run_config가 없으면 resource가 읽는 기본값이다. 선언이 달라도 실제로 읽을 자료를 본다.
    assert _disabled(_run(**selected)) == (_BOOKSTORES_KEY,)
    assert _disabled(_run(**selected), (_JEJU_KEY,)) == (_BOOKSTORES_KEY,)
    assert _disabled(_run(**selected, run_config=_file_config(_JEJU_KEY)), (_MUSLIM_KEY,)) == ()


@pytest.mark.parametrize(
    "selected", [{"job_name": f"{_JEJU}_job"}, {"asset_selection": {AssetKey(_FILE_DATA)}}]
)
def test_a_run_stops_if_either_resource_picks_a_disabled_dataset(
    selected: dict[str, Any],
) -> None:
    """자료 이름과 레코드를 resource 둘이 따로 고른다. 비운 쪽은 기본값(꺼짐)을 읽는다."""
    on, off = _JEJU_KEY, _MUSLIM_KEY
    for config in (_file_config(on, off), _file_config(off, on)):
        assert _disabled(_run(**selected, run_config=config)) == (off,)
    for config in (_file_config(on, ""), _file_config("", on)):
        assert _disabled(_run(**selected, run_config=config)) == (_BOOKSTORES_KEY,)
    only_name = _file_config(on)
    del only_name["resources"]["datagokr_file_data_records"]
    assert _disabled(_run(**selected, run_config=only_name)) == (_BOOKSTORES_KEY,)


def test_a_job_with_several_datasets_stops_only_when_all_are_off() -> None:
    run = _run(job_name="feature_place_mcst_culture_job")
    groups = run_operation_groups(run, None)

    def check(**members: bool) -> tuple[str, ...]:
        states = {"feature_place_mcst_culture_job": members}
        return disabled_datasets(run, states, groups=groups, declared=())

    assert check(a=False, b=True) == ()
    assert check(a=False, b=False) == ("a", "b")


def test_one_disabled_asset_stops_a_mixed_selection() -> None:
    selection = {AssetKey(_MUSEUMS), AssetKey("feature_place_khoa_beaches")}
    assert _disabled(_run(asset_selection=selection)) == ("datagokr_museums",)


@pytest.mark.parametrize("nothing", [None, frozenset()])
def test_asset_job_without_a_selection_covers_every_asset(nothing: frozenset[Any] | None) -> None:
    run = _run(asset_selection=nothing)
    assert _disabled(run) == ("datagokr_museums", _BOOKSTORES_KEY)
    assert len(run_operation_groups(run, None)) == len(_ASSETS) == 27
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
            for item in (
                *FEATURE_LOAD_ASSETS,
                *MCST_FEATURE_ASSETS,
                *TOURISM_FEATURE_ASSETS,
                feature_place_krheritage_extended_heritages,
            )
            if names & {key.to_user_string() for key in item.keys}
        ],
        resources={
            **{key: ResourceDefinition.none_resource() for key in REQUIRED_RESOURCE_KEYS},
            **{key: DEFAULT_RESOURCE_DEFINITIONS[key] for key in keep},
            "kor_travel_map_client": ResourceDefinition.hardcoded_resource(_Client(states)),
        },
        **job,
    )


def _museums_job() -> JobDefinition:
    """step을 자식 프로세스로 돌리고 재시도하는 운영과 같은 모양의 job."""
    name = f"{_MUSEUMS}_job"
    job = define_asset_job(name, selection=[_MUSEUMS], executor_def=RETRY_WAIT_EXECUTOR)
    return _definitions(_STATES, {_MUSEUMS}, jobs=[job]).resolve_job_def(name)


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
            reconstructable(_museums_job),
            instance=instance,
            tags={_OPERATION_TAG: f"{_MUSEUMS}_job", "kor_travel_map.trigger_kind": "schedule"},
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
    assert "갱신 정책이 꺼져 건너뜀: datagokr_museums" in messages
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
        run = instance.create_run_for_job(_museums_job(), status=status)
        with pytest.raises(Failure, match="datagokr_museums") as stopped:
            skip_run(instance, run.run_id, ("datagokr_museums",))
        after = instance.get_run_by_id(run.run_id)
    assert stopped.value.allow_retries is False
    assert after is not None
    assert (after.status, dict(after.tags)) == (status, dict(run.tags))


def test_a_reexecuted_run_does_not_inherit_the_skip_mark() -> None:
    run = _run(status=DagsterRunStatus.CANCELED, tags={POLICY_SKIPPED_RUN_TAG: "parent-run"})
    assert not policy_skipped(run)
    assert "failure_reason" not in (_terminal_error(run) or {})
