"""Private writer-drain command의 stdin/stdout boundary 회귀."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest
from kortravelmap.infra.writer_drain_repo import WriterDrainInstigation, WriterDrainLease

from kortravelmap.api import writer_drain_command as command
from kortravelmap.api import writer_drain_service as service
from kortravelmap.api.dagster_graphql import DagsterUrls

_DAGSTER = DagsterUrls(
    dagster_url="http://dagster",
    graphql_url="http://dagster/graphql",
    repository_name="__repository__",
    repository_location_name="kortravelmap.dagster.definitions",
)


def test_parse_request_requires_exact_private_schema() -> None:
    owner_id = "11111111-1111-4111-8111-111111111111"
    request = command.parse_request(
        json.dumps(
            {
                "contract_version": service.CONTRACT_VERSION,
                "operation": "begin",
                "owner_kind": "diagnostic",
                "owner_id": owner_id,
            }
        ).encode()
    )
    assert request.operation == "begin"
    assert request.lease_id is None
    assert request.prior_receipt_sha256 is None

    with pytest.raises(service.WriterDrainCommandError, match="INVALID_COMMAND"):
        command.parse_request(
            json.dumps(
                {
                    "contract_version": service.CONTRACT_VERSION,
                    "operation": "begin",
                    "owner_kind": "diagnostic",
                    "owner_id": owner_id,
                    "lease_id": owner_id,
                }
            ).encode()
        )


def test_receipt_matches_manager_schema_and_canonical_digest() -> None:
    owner_id = UUID("11111111-1111-4111-8111-111111111111")
    lease_id = UUID("22222222-2222-4222-8222-222222222222")
    lease = WriterDrainLease(
        lease_id=lease_id,
        owner_kind="cutover",
        owner_id=owner_id,
        state="drained",
        snapshot_sha256="a" * 64,
        receipt_sha256=None,
        receipt_operation=None,
        receipt_prior_sha256=None,
        failure_code=None,
        created_at=datetime(2026, 8, 4, tzinfo=UTC),
        updated_at=datetime(2026, 8, 4, tzinfo=UTC),
        restored_at=None,
    )
    receipt = service._receipt(
        operation="begin",
        lease=lease,
        state="drained",
        prior_receipt_sha256=None,
        terminal_cancel_count=2,
    )
    payload = json.loads(receipt.json_bytes())
    assert set(payload) == {
        "contract_version",
        "operation",
        "owner_kind",
        "owner_id",
        "lease_id",
        "state",
        "prior_receipt_sha256",
        "snapshot_sha256",
        "run_count",
        "terminal_cancel_count",
        "receipt_sha256",
    }
    assert payload["run_count"] == 0
    assert payload["terminal_cancel_count"] == 2
    digest_input = {key: value for key, value in payload.items() if key != "receipt_sha256"}
    assert (
        payload["receipt_sha256"]
        == hashlib.sha256(
            json.dumps(
                digest_input,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
    )


def test_command_failure_does_not_echo_stdin(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    secret_like_input = b'{"unexpected":"do-not-echo"}'
    monkeypatch.setattr(command.sys, "argv", ["writer-drain"])

    async def _fail(_raw: bytes) -> bytes:
        raise service.WriterDrainCommandError("INVALID_COMMAND")

    class _Input:
        def read(self, _size: int) -> bytes:
            return secret_like_input

    class _Stdin:
        buffer = _Input()

    monkeypatch.setattr(command.sys, "stdin", _Stdin())
    monkeypatch.setattr(command, "_run", _fail)

    assert command.main() == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "writer-drain: INVALID_COMMAND\n"
    assert "do-not-echo" not in captured.err


@pytest.mark.asyncio
async def test_drain_cancels_a_run_observed_after_grace_period(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """late Dagster enqueue도 같은 lease의 CAS cancel path로 흡수한다."""

    lease = SimpleNamespace(lease_id=UUID("22222222-2222-4222-8222-222222222222"))
    observations = iter(
        (
            (("run-at-grace", "STARTED"),),
            (("late-run", "QUEUED"),),
            (),
        )
    )
    cancelled: list[tuple[tuple[str, str], ...]] = []

    async def observe(**_kwargs: object) -> tuple[tuple[str, str], ...]:
        return next(observations)

    async def cancel(*, runs: tuple[tuple[str, str], ...], **_kwargs: object) -> None:
        cancelled.append(runs)

    async def no_sleep(_seconds: float) -> None:
        return None

    monotonic_values = iter((0.0, 20.0, 20.0, 21.0))
    monkeypatch.setattr(service, "_observe_nonterminal_runs", observe)
    monkeypatch.setattr(service, "_cancel_remaining_runs_once", cancel)
    monkeypatch.setattr(service.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(service, "monotonic", lambda: next(monotonic_values))

    await service._drain_runs(  # noqa: SLF001 - command boundary state machine.
        session_factory=SimpleNamespace(),
        http_client=SimpleNamespace(),
        dagster=_DAGSTER,
        settings=SimpleNamespace(
            dagster_termination_timeout_seconds=30,
            dagster_termination_poll_interval_seconds=0.1,
        ),
        lease=lease,
    )

    assert cancelled == [
        (("run-at-grace", "STARTED"),),
        (("late-run", "QUEUED"),),
    ]


@pytest.mark.asyncio
async def test_writer_drain_collects_schedule_and_sensor_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _graphql(**kwargs: object) -> dict[str, object]:
        # 공유 webserver에서 다른 프로젝트의 schedule/sensor를 멈추지 않는다.
        assert kwargs["variables"] == {"repositorySelector": _DAGSTER.repository_selector()}
        return {
            "data": {
                "repositoryOrError": {
                    "__typename": "Repository",
                    "name": "repo",
                    "location": {"name": "location"},
                    "schedules": [
                        {
                            "name": "schedule-internal-name",
                            "defaultStatus": "RUNNING",
                            "canReset": False,
                            "scheduleState": {
                                "id": "schedule-origin::state",
                                "selectorId": "schedule-selector",
                                "status": "RUNNING",
                            },
                        }
                    ],
                    "sensors": [
                        {
                            "name": "sensor-internal-name",
                            "defaultStatus": "STOPPED",
                            "canReset": True,
                            "sensorState": {
                                "id": "sensor-origin::state",
                                "selectorId": "sensor-selector",
                                "status": "STOPPED",
                                "typeSpecificData": {
                                    "__typename": "SensorData",
                                    "lastCursor": "cursor-7",
                                },
                            },
                        }
                    ],
                }
            }
        }

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    snapshot = await service._list_instigations(  # noqa: SLF001 - private command unit.
        http_client=None,  # type: ignore[arg-type]
        dagster=_DAGSTER,
    )

    assert [(item.kind, item.was_running) for item in snapshot] == [
        ("schedule", True),
        ("sensor", False),
    ]
    assert snapshot[0].origin_id == "schedule-origin"
    assert snapshot[0].pause_result == "pending"
    assert snapshot[1].pause_result == "not_required"
    # 원래 상태의 출처: 코드 기본값으로 도는 schedule, 명시 STOPPED sensor.
    assert (snapshot[0].default_running, snapshot[0].had_stored_status) == (True, False)
    assert (snapshot[1].default_running, snapshot[1].had_stored_status) == (False, True)
    assert snapshot[0].observed_cursor is None
    assert snapshot[1].observed_cursor == "cursor-7"


@pytest.mark.asyncio
async def test_writer_drain_observes_only_this_code_location_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """공유 webserver에서 다른 프로젝트의 진행 중 run을 끊지 않도록 run 조회를 좁힌다."""

    seen: list[object] = []

    async def _graphql(**kwargs: object) -> dict[str, object]:
        seen.append(kwargs["variables"])
        return {
            "data": {
                "repositoryOrError": {"__typename": "Repository"},
                "runsOrError": {
                    "__typename": "Runs",
                    "results": [
                        {"runId": "run-1", "status": "STARTED"},
                        {"runId": "run-2", "status": "STARTING"},
                    ],
                },
            }
        }

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    runs = await service._list_nonterminal_runs(  # noqa: SLF001 - private command unit.
        http_client=None,  # type: ignore[arg-type]
        dagster=_DAGSTER,
    )

    assert runs == (("run-1", "STARTED"), ("run-2", "STARTING"))
    assert seen == [
        {
            "limit": 1_000,
            "repositorySelector": {
                "repositoryName": "__repository__",
                "repositoryLocationName": "kortravelmap.dagster.definitions",
            },
            "runsFilter": {
                # STARTING은 launcher가 프로세스를 띄우는 중인 run이다 — 끝나지 않았다.
                "statuses": [
                    "QUEUED",
                    "NOT_STARTED",
                    "STARTING",
                    "STARTED",
                    "MANAGED",
                    "CANCELING",
                ],
                "tags": [
                    {
                        "key": ".dagster/repository",
                        "value": "__repository__@kortravelmap.dagster.definitions",
                    }
                ],
            },
        }
    ]


@pytest.mark.asyncio
async def test_writer_drain_fails_loudly_when_the_code_location_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """location 이름이 틀리면 tag filter는 0건이다 — 빈 drain으로 통과하지 않는다."""

    async def _graphql(**_kwargs: object) -> dict[str, object]:
        return {
            "data": {
                "repositoryOrError": {
                    "__typename": "RepositoryNotFoundError",
                    "message": "Could not find Repository nope.__repository__",
                },
                "runsOrError": {"__typename": "Runs", "results": []},
            }
        }

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    with pytest.raises(service.WriterDrainCommandError) as excinfo:
        await service._list_nonterminal_runs(  # noqa: SLF001 - private command unit.
            http_client=None,  # type: ignore[arg-type]
            dagster=_DAGSTER,
        )
    assert str(excinfo.value) == "DAGSTER_PROTOCOL"


def _instigation(
    kind: str,
    *,
    had_stored_status: bool | None = True,
    paused_cursor: str | None = None,
    pause_result: str = "pending",
) -> WriterDrainInstigation:
    # Dagster 1.13의 InstigationState.id는 ``<origin id>::<selector id>``(CompoundID)다.
    return WriterDrainInstigation(
        lease_id=UUID("00000000-0000-0000-0000-000000000001"),
        kind=kind,  # type: ignore[arg-type]
        selector_id=f"{kind}-selector",
        state_id=f"{kind}-origin::{kind}-selector",
        origin_id=f"{kind}-origin",
        instigation_name=f"{kind}-name",
        repository_name="__repository__",
        repository_location_name="kortravelmap.dagster.definitions",
        was_running=True,
        pause_result=pause_result,
        paused_at=None,
        restore_result="not_requested",
        restored_at=None,
        default_running=None if had_stored_status is None else True,
        had_stored_status=had_stored_status,
        paused_cursor=paused_cursor,
    )


_SENSOR_DATA = {"__typename": "SensorData", "lastCursor": "c-1"}

# Dagster 1.13 webserver가 실제로 내는 성공 응답 모양(n150 introspection, 2026-11-25).
_MUTATION_RESPONSES: dict[tuple[str, str], tuple[str, dict[str, object], bool]] = {
    ("schedule", "stop"): (
        "stopRunningSchedule",
        {"__typename": "ScheduleStateResult", "scheduleState": {"status": "STOPPED"}},
        False,
    ),
    ("schedule", "start"): (
        "startSchedule",
        {"__typename": "ScheduleStateResult", "scheduleState": {"status": "RUNNING"}},
        True,
    ),
    ("schedule", "reset"): (
        "resetSchedule",
        {"__typename": "ScheduleStateResult", "scheduleState": {"status": "RUNNING"}},
        True,
    ),
    ("sensor", "stop"): (
        "stopSensor",
        {
            "__typename": "StopSensorMutationResult",
            "instigationState": {"status": "STOPPED", "typeSpecificData": _SENSOR_DATA},
        },
        False,
    ),
    ("sensor", "start"): (
        "startSensor",
        {
            "__typename": "Sensor",
            "sensorState": {"status": "RUNNING", "typeSpecificData": _SENSOR_DATA},
        },
        True,
    ),
    ("sensor", "reset"): (
        "resetSensor",
        {
            "__typename": "Sensor",
            "sensorState": {"status": "RUNNING", "typeSpecificData": _SENSOR_DATA},
        },
        True,
    ),
    ("sensor", "set_cursor"): (
        "setSensorCursor",
        {
            "__typename": "Sensor",
            "sensorState": {"status": "STOPPED", "typeSpecificData": _SENSOR_DATA},
        },
        False,
    ),
}


def test_mutation_response_fixtures_cover_every_mutation() -> None:
    assert set(_MUTATION_RESPONSES) == set(service._INSTIGATION_MUTATIONS)  # noqa: SLF001


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "action"), list(_MUTATION_RESPONSES))
async def test_instigation_mutation_accepts_the_dagster_1_13_success_shape(
    monkeypatch: pytest.MonkeyPatch, kind: str, action: str
) -> None:
    field, response, running = _MUTATION_RESPONSES[(kind, action)]
    seen: list[dict[str, object]] = []

    async def _graphql(**kwargs: object) -> dict[str, object]:
        seen.append(kwargs)
        return {"data": {field: response}}

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    mutated = await service._mutate_instigation(  # noqa: SLF001 - private command unit.
        http_client=None,  # type: ignore[arg-type]
        dagster=_DAGSTER,
        instigation=_instigation(kind),
        action=action,  # type: ignore[arg-type]
        expect_running=running,
        cursor="c-1",
    )

    assert mutated.running is running
    assert mutated.cursor == ("c-1" if kind == "sensor" else None)
    assert len(seen) == 1
    query = str(seen[0]["query"])
    assert f"{field}(" in query
    selector = {
        "repositoryName": "__repository__",
        "repositoryLocationName": "kortravelmap.dagster.definitions",
        ("scheduleName" if kind == "schedule" else "sensorName"): f"{kind}-name",
    }
    if action == "stop":
        assert seen[0]["variables"] == {
            "id": f"{kind}-origin::{kind}-selector",
            "originId": f"{kind}-origin",
            "selectorId": f"{kind}-selector",
        }
    elif action == "set_cursor":
        assert seen[0]["variables"] == {"selector": selector, "cursor": "c-1"}
    else:
        assert seen[0]["variables"] == {"selector": selector}
    if kind == "sensor" and action == "stop":
        # 1.13 stopSensor 인자는 jobOriginId·jobSelectorId다.
        assert "jobOriginId: $originId" in query
        assert "jobSelectorId: $selectorId" in query
        assert "sensorOriginId" not in query


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        # 옛 문서가 기대하던 모양 — 1.13에는 SensorState 타입이 없다.
        {"__typename": "SensorState", "status": "STOPPED"},
        {"__typename": "PythonError", "message": "boom"},
        {"__typename": "UnauthorizedError", "message": "no"},
    ],
)
async def test_stop_sensor_rejects_anything_but_stop_sensor_mutation_result(
    monkeypatch: pytest.MonkeyPatch, response: dict[str, object]
) -> None:
    async def _graphql(**_kwargs: object) -> dict[str, object]:
        return {"data": {"stopSensor": response}}

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    with pytest.raises(service.WriterDrainCommandError) as excinfo:
        await service._mutate_instigation(  # noqa: SLF001 - private command unit.
            http_client=None,  # type: ignore[arg-type]
            dagster=_DAGSTER,
            instigation=_instigation("sensor"),
            action="stop",
            expect_running=False,
        )
    assert str(excinfo.value) == "DAGSTER_MUTATION_FAILED"


@pytest.mark.asyncio
async def test_stop_sensor_requires_the_returned_state_to_be_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _graphql(**_kwargs: object) -> dict[str, object]:
        return {
            "data": {
                "stopSensor": {
                    "__typename": "StopSensorMutationResult",
                    "instigationState": {"status": "RUNNING"},
                }
            }
        }

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    with pytest.raises(service.WriterDrainCommandError) as excinfo:
        await service._mutate_instigation(  # noqa: SLF001 - private command unit.
            http_client=None,  # type: ignore[arg-type]
            dagster=_DAGSTER,
            instigation=_instigation("sensor"),
            action="stop",
            expect_running=False,
        )
    assert str(excinfo.value) == "DAGSTER_MUTATION_FAILED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        {"__typename": "SensorState", "status": "RUNNING"},
        {"__typename": "SensorNotFoundError", "message": "missing"},
        {"__typename": "Sensor", "sensorState": {"status": "STOPPED"}},
    ],
)
async def test_start_sensor_rejects_anything_but_a_running_sensor(
    monkeypatch: pytest.MonkeyPatch, response: dict[str, object]
) -> None:
    async def _graphql(**_kwargs: object) -> dict[str, object]:
        return {"data": {"startSensor": response}}

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    with pytest.raises(service.WriterDrainCommandError) as excinfo:
        await service._mutate_instigation(  # noqa: SLF001 - private command unit.
            http_client=None,  # type: ignore[arg-type]
            dagster=_DAGSTER,
            instigation=_instigation("sensor"),
            action="start",
            expect_running=True,
        )
    assert str(excinfo.value) == "DAGSTER_MUTATION_FAILED"


@pytest.mark.asyncio
async def test_stop_sensor_without_instigation_state_is_a_protocol_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 스키마상 instigationState는 nullable이다(1.13 구현은 늘 채우지만).
    async def _graphql(**_kwargs: object) -> dict[str, object]:
        return {
            "data": {
                "stopSensor": {"__typename": "StopSensorMutationResult", "instigationState": None}
            }
        }

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    with pytest.raises(service.WriterDrainCommandError) as excinfo:
        await service._mutate_instigation(  # noqa: SLF001 - private command unit.
            http_client=None,  # type: ignore[arg-type]
            dagster=_DAGSTER,
            instigation=_instigation("sensor"),
            action="stop",
            expect_running=False,
        )
    assert str(excinfo.value) == "DAGSTER_PROTOCOL"


@pytest.mark.asyncio
async def test_a_sensor_cursor_of_an_unknown_shape_is_a_protocol_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """모르는 cursor를 '없음'으로 읽으면 restore가 cursor를 지운다 — 실패해야 한다."""

    async def _graphql(**_kwargs: object) -> dict[str, object]:
        return {
            "data": {
                "stopSensor": {
                    "__typename": "StopSensorMutationResult",
                    "instigationState": {
                        "status": "STOPPED",
                        "typeSpecificData": {"__typename": "ScheduleData"},
                    },
                }
            }
        }

    monkeypatch.setattr(service.dagster_graphql, "post_graphql", _graphql)
    with pytest.raises(service.WriterDrainCommandError) as excinfo:
        await service._mutate_instigation(  # noqa: SLF001 - private command unit.
            http_client=None,  # type: ignore[arg-type]
            dagster=_DAGSTER,
            instigation=_instigation("sensor"),
            action="stop",
            expect_running=False,
        )
    assert str(excinfo.value) == "DAGSTER_PROTOCOL"


# ── restore 결정: 원래 상태의 출처대로 reset*/start*, cursor는 켜기 전에 ───────────────


class _NoopSession:
    async def __aenter__(self) -> _NoopSession:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def begin(self) -> _NoopSession:
        return self


def _observed(
    kind: str, *, running: bool, had_stored_status: bool, cursor: str | None = None
) -> object:
    from kortravelmap.infra.writer_drain_repo import WriterDrainInstigationSnapshot

    return WriterDrainInstigationSnapshot(
        kind=kind,  # type: ignore[arg-type]
        selector_id=f"{kind}-selector",
        state_id=f"{kind}-origin::{kind}-selector",
        origin_id=f"{kind}-origin",
        instigation_name=f"{kind}-name",
        repository_name="__repository__",
        repository_location_name="kortravelmap.dagster.definitions",
        was_running=running,
        pause_result="pending" if running else "not_required",
        restore_result="not_requested",
        default_running=True,
        had_stored_status=had_stored_status,
        observed_cursor=cursor,
    )


async def _run_restore(
    monkeypatch: pytest.MonkeyPatch,
    instigation: WriterDrainInstigation,
    observed: object,
    *,
    cursor_after_restore: str | None,
) -> tuple[list[tuple[str, str | None]], list[str]]:
    calls: list[tuple[str, str | None]] = []
    marks: list[str] = []

    async def verify(**_kwargs: object) -> tuple[WriterDrainInstigation, ...]:
        return (instigation,)

    async def listed(**_kwargs: object) -> tuple[object, ...]:
        return (observed,)

    async def mutate(**kwargs: object) -> object:
        action = str(kwargs["action"])
        calls.append((action, kwargs.get("cursor")))  # type: ignore[arg-type]
        return service._MutatedState(  # noqa: SLF001
            running=bool(kwargs["expect_running"]),
            cursor=cursor_after_restore if action in {"start", "reset"} else None,
        )

    async def mark(_session: object, **kwargs: object) -> bool:
        marks.append(str(kwargs["result"]))
        return True

    monkeypatch.setattr(service, "_verify_snapshot", verify)
    monkeypatch.setattr(service, "_list_instigations", listed)
    monkeypatch.setattr(service, "_mutate_instigation", mutate)
    monkeypatch.setattr(service, "mark_writer_drain_instigation_restored", mark)
    await service._restore_instigations(  # noqa: SLF001
        session_factory=lambda: _NoopSession(),  # type: ignore[arg-type,return-value]
        http_client=None,  # type: ignore[arg-type]
        dagster=_DAGSTER,
        lease=SimpleNamespace(lease_id=UUID(int=1)),  # type: ignore[arg-type]
    )
    return calls, marks


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["schedule", "sensor"])
async def test_restore_resets_what_ran_on_the_code_default(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """저장 상태 없이 돌던 것은 ``reset*`` — ``start*``은 저장된 RUNNING 행을 남긴다."""

    calls, marks = await _run_restore(
        monkeypatch,
        _instigation(kind, had_stored_status=False, pause_result="paused"),
        _observed(kind, running=False, had_stored_status=True),
        cursor_after_restore=None,
    )
    assert calls == [("reset", None)]
    assert marks == ["reset"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["schedule", "sensor"])
async def test_restore_starts_what_had_an_explicit_running_state(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    calls, marks = await _run_restore(
        monkeypatch,
        _instigation(kind, had_stored_status=True, pause_result="paused"),
        _observed(kind, running=False, had_stored_status=True),
        cursor_after_restore=None,
    )
    assert calls == [("start", None)]
    assert marks == ["restored"]


@pytest.mark.asyncio
async def test_restore_puts_the_paused_cursor_back_before_starting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls, marks = await _run_restore(
        monkeypatch,
        _instigation("sensor", had_stored_status=True, paused_cursor="c-9", pause_result="paused"),
        _observed("sensor", running=False, had_stored_status=True, cursor="moved"),
        cursor_after_restore="c-9",
    )
    assert calls == [("set_cursor", "c-9"), ("start", None)]
    assert marks == ["restored"]


@pytest.mark.asyncio
async def test_restore_fails_when_the_restarted_sensor_reports_another_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(service.WriterDrainCommandError) as excinfo:
        await _run_restore(
            monkeypatch,
            _instigation("sensor", paused_cursor="c-9", pause_result="paused"),
            _observed("sensor", running=False, had_stored_status=True, cursor="c-9"),
            cursor_after_restore="other",
        )
    assert str(excinfo.value) == "DAGSTER_RESTORE_MISMATCH"


@pytest.mark.asyncio
async def test_restore_leaves_a_matching_running_instigator_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls, marks = await _run_restore(
        monkeypatch,
        _instigation("sensor", had_stored_status=False, pause_result="paused"),
        _observed("sensor", running=True, had_stored_status=False, cursor="ticked"),
        cursor_after_restore=None,
    )
    assert calls == []
    assert marks == ["already_running"]


@pytest.mark.asyncio
async def test_restore_resets_a_code_default_someone_restarted_explicitly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """돌고는 있지만 저장된 RUNNING 행이 생겼다(옛 restore·수동 start) — 출처까지 되돌린다."""

    calls, marks = await _run_restore(
        monkeypatch,
        _instigation("schedule", had_stored_status=False, pause_result="paused"),
        _observed("schedule", running=True, had_stored_status=True),
        cursor_after_restore=None,
    )
    assert calls == [("reset", None)]
    assert marks == ["reset"]


@pytest.mark.asyncio
async def test_restore_keeps_the_v1_start_for_leases_begun_before_469(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls, marks = await _run_restore(
        monkeypatch,
        _instigation("sensor", had_stored_status=None, pause_result="paused"),
        _observed("sensor", running=False, had_stored_status=True, cursor="x"),
        cursor_after_restore="x",
    )
    assert calls == [("start", None)]
    assert marks == ["restored"]


def test_snapshot_digest_of_a_v1_row_is_unchanged() -> None:
    """469 전 lease 행(출처 ``None``)은 v1 digest 그대로라 restore가 막히지 않는다."""

    legacy = _instigation("sensor", had_stored_status=None)
    rows = [
        {
            "kind": "sensor",
            "selector_id": legacy.selector_id,
            "state_id": legacy.state_id,
            "origin_id": legacy.origin_id,
            "instigation_name": legacy.instigation_name,
            "repository_name": legacy.repository_name,
            "repository_location_name": legacy.repository_location_name,
            "was_running": True,
        }
    ]
    expected = hashlib.sha256(
        json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert service._snapshot_digest((legacy,)) == expected  # noqa: SLF001
    assert service._snapshot_digest((_instigation("sensor"),)) != expected  # noqa: SLF001
