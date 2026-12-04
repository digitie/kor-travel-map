"""writer-drain restore가 instigator를 lease 시작 때 상태 그대로 되돌린다(T-WRITER-DRAIN-RESTORE).

손으로 만든 GraphQL 응답으로는 Dagster가 ``startSensor``·``resetSensor`` 뒤에 무엇을 저장하는지
보이지 않는다. 그래서 실제 Dagster instance(임시 sqlite storage)와 실제 ``dagster-graphql`` 스키마로
writer-drain 서비스의 begin·restore를 돌리고, 상태 저장은 실제 Map DB(API runtime role)에 한다.

instigator 여섯(``_writer_drain_dagster_defs``)마다 begin 전과 restore 뒤의 (실행 여부, 명시 저장
상태 유무 = ``canReset``, sensor cursor)가 같아야 한다(drain 중 옮긴 cursor는 옮긴 값):

- 코드 기본 RUNNING(저장 상태 없음) schedule·sensor — 종전 restore는 ``start*``로 저장된 RUNNING
  행을 남겼다(``canReset`` 참). 이제 ``reset*``으로 ``DECLARED_IN_CODE``에 돌아간다.
- 명시 RUNNING schedule·sensor — ``start*``, 저장 상태 유지.
- drain 전부터 멈춘 schedule(명시 STOPPED)·sensor(코드 기본 STOPPED) — 건드리지 않는다.
- sensor cursor는 drain 동안 바뀌면(늦은 tick·운영자) 그 값을 그대로 둔다 — 되감지 않는다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from kortravelmap.infra.db import make_async_session_factory
from kortravelmap.infra.writer_drain_repo import (
    WriterDrainInstigation,
    WriterDrainInstigationSnapshot,
    get_writer_drain_instigations,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

service = pytest.importorskip("kortravelmap.api.writer_drain_service")
dagster_graphql_module = pytest.importorskip("kortravelmap.api.dagster_graphql")
pytest.importorskip("dagster_graphql")

_DEFS_FILE = Path(__file__).with_name("_writer_drain_dagster_defs.py")
_LOCATION = "writer_drain_restore_probe"
_DAGSTER = dagster_graphql_module.DagsterUrls(
    dagster_url="http://dagster",
    graphql_url="http://dagster/graphql",
    repository_name="__repository__",
    repository_location_name=_LOCATION,
)
_SETTINGS = SimpleNamespace(
    dagster_termination_timeout_seconds=30,
    dagster_termination_poll_interval_seconds=0.1,
)


@pytest.fixture
def dagster_workspace() -> Iterator[Any]:
    from dagster._core.test_utils import instance_for_test
    from dagster._core.workspace.context import WorkspaceProcessContext
    from dagster._core.workspace.load_target import PythonFileTarget

    with (
        instance_for_test() as instance,
        WorkspaceProcessContext(
            instance,
            PythonFileTarget(
                python_file=str(_DEFS_FILE),
                attribute="defs",
                working_directory=str(_DEFS_FILE.parent),
                location_name=_LOCATION,
            ),
        ) as process_context,
    ):
        yield process_context


@pytest.fixture
def in_process_graphql(dagster_workspace: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """writer-drain의 HTTP GraphQL 호출을 같은 프로세스의 Dagster 스키마 실행으로 바꾼다."""

    from dagster_graphql.schema import create_schema

    schema = create_schema()

    async def _post(**kwargs: Any) -> dict[str, object]:
        context = dagster_workspace.create_request_context()
        result = await schema.execute_async(
            kwargs["query"], context_value=context, variable_values=kwargs["variables"]
        )
        payload: dict[str, object] = {"data": result.data}
        if result.errors:
            payload["errors"] = [str(error) for error in result.errors]
        return payload

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _post)


@pytest.fixture
async def drain_session_factory(api_runtime_engine: AsyncEngine) -> AsyncIterator[Any]:
    factory = make_async_session_factory(api_runtime_engine)
    owners: list[UUID] = []
    try:
        yield factory, owners
    finally:
        # 세션 공유 DB에 active lease를 남기면 다른 drain 시험이 다른 owner로 막힌다.
        async with api_runtime_engine.begin() as connection:
            for owner in owners:
                await connection.execute(
                    text(
                        "UPDATE ops.cache_target_writer_drain_leases SET state='restored', "
                        "restored_at=clock_timestamp(), receipt_sha256=repeat('0',64), "
                        "receipt_operation='restore' "
                        "WHERE owner_id=CAST(:owner AS uuid) AND state <> 'restored'"
                    ),
                    {"owner": str(owner)},
                )


async def _observe() -> dict[str, WriterDrainInstigationSnapshot]:
    listed = await service._list_instigations(  # noqa: SLF001
        http_client=None,
        dagster=_DAGSTER,
    )
    return {item.instigation_name: item for item in listed}


def _as_instigation(item: WriterDrainInstigationSnapshot) -> WriterDrainInstigation:
    return WriterDrainInstigation(
        lease_id=UUID(int=0),
        kind=item.kind,
        selector_id=item.selector_id,
        state_id=item.state_id,
        origin_id=item.origin_id,
        instigation_name=item.instigation_name,
        repository_name=item.repository_name,
        repository_location_name=item.repository_location_name,
        was_running=item.was_running,
        pause_result="pending",
        paused_at=None,
        restore_result="not_requested",
        restored_at=None,
    )


async def _mutate(item: WriterDrainInstigationSnapshot, action: str, **kwargs: Any) -> None:
    await service._mutate_instigation(  # noqa: SLF001
        http_client=None,
        dagster=_DAGSTER,
        instigation=_as_instigation(item),
        action=action,
        **kwargs,
    )


_SET_CURSOR = """
mutation SetCursor($selector: SensorSelector!, $cursor: String) {
  setSensorCursor(sensorSelector: $selector, cursor: $cursor) { __typename }
}
"""


async def _set_cursor(name: str, cursor: str) -> None:
    """daemon tick·운영자가 남기는 cursor를 흉내 낸다(writer-drain 문서가 아니다)."""

    data = await service._post(  # noqa: SLF001
        http_client=None,
        dagster=_DAGSTER,
        query=_SET_CURSOR,
        variables={
            "selector": {
                "repositoryName": "__repository__",
                "repositoryLocationName": _LOCATION,
                "sensorName": name,
            },
            "cursor": cursor,
        },
    )
    assert data["setSensorCursor"] == {"__typename": "Sensor"}


async def _arrange_original_states() -> None:
    """운영에서 볼 법한 상태 여섯을 만든다(실제 mutation으로)."""

    states = await _observe()
    await _mutate(states["drain_explicit_schedule"], "start", expect_running=True)
    await _mutate(states["drain_stopped_schedule"], "stop", expect_running=False)
    await _mutate(states["drain_explicit_sensor"], "start", expect_running=True)
    # daemon tick이 남기는 것과 같은 cursor — 코드 기본 sensor는 ``DECLARED_IN_CODE`` 행이 된다.
    await _set_cursor("drain_code_default_sensor", "c-default")
    await _set_cursor("drain_explicit_sensor", "c-explicit")


def _fingerprint(
    states: dict[str, WriterDrainInstigationSnapshot],
) -> dict[str, tuple[bool, bool, str | None]]:
    return {
        name: (item.was_running, item.had_stored_status, item.observed_cursor)
        for name, item in sorted(states.items())
    }


def _request(operation: str, owner: UUID, prior: str | None, lease: str | None) -> Any:
    return service.WriterDrainRequest(
        operation=operation,
        owner_kind="diagnostic",
        owner_id=owner,
        lease_id=UUID(lease) if lease is not None else None,
        prior_receipt_sha256=prior,
    )


@pytest.mark.usefixtures("in_process_graphql")
async def test_restore_returns_every_instigator_to_its_original_state_and_cursor(
    drain_session_factory: Any,
) -> None:
    session_factory, owners = drain_session_factory
    await _arrange_original_states()
    before = _fingerprint(await _observe())
    # 전제: 여섯 가지 원래 상태가 실제로 만들어졌다.
    assert before == {
        "drain_code_default_schedule": (True, False, None),
        "drain_code_default_sensor": (True, False, "c-default"),
        "drain_explicit_schedule": (True, True, None),
        "drain_explicit_sensor": (True, True, "c-explicit"),
        "drain_stopped_schedule": (False, True, None),
        "drain_stopped_sensor": (False, False, None),
    }

    owner = uuid4()
    owners.append(owner)
    begin = await service._execute_begin(  # noqa: SLF001
        session_factory=session_factory,
        http_client=None,
        dagster=_DAGSTER,
        settings=_SETTINGS,
        request=_request("begin", owner, None, None),
    )
    assert begin.contract_version == "ktm-cache-target-writer-drain/v2"
    drained = _fingerprint(await _observe())
    assert all(not running for running, _stored, _cursor in drained.values())
    # pause가 코드 기본 instigator에 저장된 STOPPED 행을 만들었다 — restore가 되돌려야 할 것.
    assert drained["drain_code_default_sensor"][1] is True
    assert drained["drain_code_default_schedule"][1] is True

    # drain 동안 cursor가 옮겨졌다(늦은 tick·운영자) — restore는 되감지 않는다.
    await _set_cursor("drain_explicit_sensor", "moved")

    restore = await service._execute_restore(  # noqa: SLF001
        session_factory=session_factory,
        http_client=None,
        dagster=_DAGSTER,
        request=_request("restore", owner, begin.receipt_sha256, begin.lease_id),
    )
    assert restore.state == "restored"
    assert _fingerprint(await _observe()) == {
        **before,
        "drain_explicit_sensor": (True, True, "moved"),
    }

    async with session_factory() as session:
        rows = await get_writer_drain_instigations(session, lease_id=UUID(begin.lease_id))
    results = {row.instigation_name: (row.restore_result, row.paused_cursor) for row in rows}
    assert results == {
        "drain_code_default_schedule": ("reset", None),
        "drain_code_default_sensor": ("reset", "c-default"),
        "drain_explicit_schedule": ("restored", None),
        "drain_explicit_sensor": ("restored", "c-explicit"),
        "drain_stopped_schedule": ("not_requested", None),
        "drain_stopped_sensor": ("not_requested", None),
    }

    # 같은 restore 요청의 재생은 같은 receipt다(멱등).
    replay = await service._execute_restore(  # noqa: SLF001
        session_factory=session_factory,
        http_client=None,
        dagster=_DAGSTER,
        request=_request("restore", owner, begin.receipt_sha256, begin.lease_id),
    )
    assert replay.receipt_sha256 == restore.receipt_sha256
