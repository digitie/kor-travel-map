"""공용 Dagster 화면의 Map 인증·저장소 격리·동작 정책. 외부 요청은 전부 대체한다."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import dagster_graphql.schema
import graphql
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kortravelcommon.ops.models import OpsEnvelope, OpsRunDetail, OpsScheduleList

from kortravelmap.api.auth import OPS_ACTOR, OpsOperatorContext, require_ops_operator
from kortravelmap.api.routers import ops_dagster_reads as reads
from kortravelmap.api.routers import ops_pipeline
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit
RUN = "12345678-1234-1234-1234-123456789012"
DETAIL = f"/v1/ops/dagster/runs/{RUN}"
BOARD = "/v1/ops/dagster/schedules"
SCOPE = {"repositoryName": "repo", "repositoryLocationName": "map"}


def test_read_documents() -> None:
    schema = dagster_graphql.schema.create_schema().graphql_schema
    for query in (reads._RUN, reads._SCHEDULES):
        document = graphql.parse(query)
        assert graphql.validate(schema, document) == []
        operation = graphql.get_operation_ast(document)
        assert operation is not None
        assert operation.operation == graphql.OperationType.QUERY


@pytest.fixture
def data() -> dict[str, Any]:
    state = {
        **SCOPE,
        "status": "RUNNING",
        "ticks": [{"timestamp": 100, "status": "SUCCESS", "runIds": [RUN]}],
    }
    return {
        "runOrError": {
            "__typename": "Run",
            "runId": RUN,
            "jobName": "sync",
            "status": "STARTED",
            "repositoryOrigin": dict(SCOPE),
            "canTerminate": True,
            "mode": "default",
            "solidSelection": None,
            "stepKeysToExecute": None,
            "assetSelectionCount": 0,
            "assetCheckSelectionCount": 0,
            "startTime": 100,
            "updateTime": 120,
            "tags": [
                {"key": "kor_travel_map.operation_key", "value": "private-value"},
                {"key": "dagster/schedule_name", "value": "daily"},
            ],
            "stepStats": [
                {
                    "stepKey": "collect",
                    "status": "SUCCESS",
                    "startTime": 105,
                    "endTime": 109,
                    "attempts": [{"startTime": 105, "endTime": 109}],
                }
            ],
        },
        "repositoryOrError": {
            "__typename": "Repository",
            "name": "repo",
            "location": {"name": "map"},
            "schedules": [
                {
                    "name": "daily",
                    "defaultStatus": "STOPPED",
                    "pipelineName": "sync",
                    "executionTimezone": "Asia/Seoul",
                    "cronSchedule": "0 1 * * *",
                    "canReset": True,
                    "scheduleState": {**state, "nextTick": {"timestamp": 200}},
                }
            ],
            "sensors": [
                {
                    "name": "geo",
                    "targets": [],
                    "defaultStatus": "RUNNING",
                    "canReset": False,
                    "minIntervalSeconds": 30,
                    "sensorState": dict(state),
                }
            ],
        },
    }


@pytest.fixture
def client(data: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    now = 120.0
    monkeypatch.setattr(reads, "time", lambda: now)
    monkeypatch.setattr(reads.dagster_graphql, "time", lambda: now)
    app = FastAPI()
    app.state.settings = ApiSettings(
        _env_file=None,
        admin_destructive_enabled=True,
        dagster_repository_name="repo",
        dagster_repository_location_name="map",
        dagster_url="http://dagster.example:12702",
        dagster_allowed_hosts=["dagster.example"],
    )
    app.include_router(ops_pipeline.router, prefix="/v1")
    app.dependency_overrides[require_ops_operator] = lambda: OpsOperatorContext(
        "admin", frozenset({"ops:read"})
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://dagster.example:12702/graphql"
        body = json.loads(request.content)
        if body["query"] == reads._RUN:
            assert body["variables"] == {"runId": RUN}
        else:
            assert body["query"] == reads._SCHEDULES
            assert body["variables"] == {
                "repositorySelector": SCOPE,
                "scheduleTicksAfter": now - reads.dagster_graphql.SCHEDULE_TICK_WINDOW_SECONDS,
                "sensorTicksAfter": now - reads.dagster_graphql.SENSOR_TICK_WINDOW_SECONDS,
            }
        return httpx.Response(200, json={"data": data})

    app.state.ops_dagster_client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    overrides: dict[str, str] = {}

    async def load_overrides() -> dict[str, str]:
        return overrides

    app.state.ops_schedule_overrides = overrides
    app.state.ops_schedule_overrides_loader = load_overrides
    refresh_states: dict[str, dict[str, bool]] = {}

    async def load_refresh_states() -> dict[str, dict[str, bool]]:
        return refresh_states

    app.state.ops_refresh_states = refresh_states
    app.state.ops_refresh_states_loader = load_refresh_states
    with TestClient(app) as test:
        yield test
        assert test.portal
        test.portal.call(app.state.ops_dagster_client.aclose)


def test_run_policy_and_projection(client: TestClient, data: dict[str, Any]) -> None:
    result = client.get(DETAIL)
    assert result.status_code == 200
    assert "private-value" not in result.text
    reply = OpsEnvelope[OpsRunDetail].model_validate_json(result.content)
    assert reply.meta.generated_at
    assert reply.data.run.run_id == RUN
    assert reply.data.run.job_key == "map:sync"
    assert result.headers["cache-control"] == "no-store"
    assert reply.data.run.trigger is not None
    assert reply.data.run.trigger.name == "daily"
    assert reply.data.steps[0].attempts[0].status == "SUCCEEDED"
    actions = {a.action: a for a in reply.data.allowed_actions}
    assert actions["run.cancel"].disabled_reason == "PIPELINE_CANCEL_REQUIRED"
    assert actions["run.force_terminate"].tier == 3
    assert actions["run.force_terminate"].confirm_phrase == RUN[:8]
    assert isinstance(client.app, FastAPI)
    client.app.state.settings.admin_destructive_enabled = False
    data["runOrError"]["status"] = "FAILURE"
    data["runOrError"]["stepStats"][0]["status"] = "FAILURE"
    failed = client.get(DETAIL).json()["data"]
    assert failed["failure"]["chain"][1]["step_key"] == "collect"
    [retry] = failed["allowed_actions"]
    assert retry["action"] == "run.reexecute"
    assert retry["disabled_reason"] == "APP_STATE"


def test_schedule_and_sensor_actions(client: TestClient, data: dict[str, Any]) -> None:
    reply = OpsEnvelope[OpsScheduleList].model_validate_json(client.get(BOARD).content)
    assert reply.meta.generated_at
    daily, geo = reply.data.items
    assert (daily.kind, daily.job_key, daily.cron) == ("schedule", "map:sync", "0 1 * * *")
    assert daily.last_tick is not None
    assert daily.last_tick.run_id == RUN
    assert daily.next_tick_at is not None
    assert daily.next_tick_at.timestamp() == 200
    assert daily.flags.override
    assert {a.action: a.disabled_reason for a in daily.allowed_actions} == {
        "schedule.start": "ALREADY_RUNNING",
        "schedule.stop": None,
        "schedule.reset": None,
        "schedule.set_cron": None,
        "schedule.clear_cron": "NO_CRON_OVERRIDE",
        "job.launch": None,
    }
    [set_cron] = [a for a in daily.allowed_actions if a.action == "schedule.set_cron"]
    assert set_cron.params is not None
    assert set_cron.params[0].kind == "cron"
    assert set_cron.params[0].default == "0 1 * * *"
    assert (daily.default_cron, daily.override_cron, daily.override_effective) == (
        "0 1 * * *", None, None,
    )
    assert (geo.kind, geo.code_location, geo.repository, geo.job_key) == (
        "sensor",
        "map",
        "repo",
        None,
    )
    assert geo.next_tick_at is not None
    assert geo.next_tick_at.timestamp() == 130
    assert {a.action for a in geo.allowed_actions} == {"sensor.start", "sensor.stop"}
    schedules = data["repositoryOrError"]["schedules"]
    schedules.append(schedules[0])
    first, second, sensor = client.get(BOARD).json()["data"]["items"]
    assert not first["allowed_actions"]
    assert not second["allowed_actions"]
    assert sensor["allowed_actions"]


def test_schedule_of_a_paused_dataset_offers_no_start_or_run(
    client: TestClient, data: dict[str, Any]
) -> None:
    assert isinstance(client.app, FastAPI)
    schedule = data["repositoryOrError"]["schedules"][0]
    schedule["scheduleState"]["status"] = "STOPPED"
    schedule["tags"] = [
        {"key": "kor_travel_map.execution_scopes", "value": '[{"dataset_key": "paused"}]'}
    ]
    states = client.app.state.ops_refresh_states
    states["sync"] = {"paused": False, "running": True}

    def blocked() -> tuple[set[str], str]:
        reply = OpsEnvelope[OpsScheduleList].model_validate_json(client.get(BOARD).content)
        item = reply.data.items[0]
        return {
            a.action for a in item.allowed_actions if a.disabled_reason == "POLICY_DISABLED"
        }, item.note or ""

    actions, note = blocked()
    assert actions == {"schedule.start", "job.launch"}
    assert "갱신 정책이 꺼진 자료라" in note
    states["sync"]["paused"] = True
    actions, note = blocked()
    assert not actions
    assert "갱신 정책" not in note


@pytest.mark.parametrize(
    ("status", "ticks"),
    [
        ("STOPPED", [{"timestamp": 100, "status": "SUCCESS"}]),
        ("RUNNING", []),
        ("RUNNING", [{"timestamp": 89, "status": "SUCCESS"}]),
    ],
)
def test_sensor_without_upcoming_tick(
    client: TestClient, data: dict[str, Any], status: str, ticks: list[dict[str, Any]]
) -> None:
    state = data["repositoryOrError"]["sensors"][0]["sensorState"]
    state.update(status=status, ticks=ticks)
    reply = OpsEnvelope[OpsScheduleList].model_validate_json(client.get(BOARD).content)
    assert reply.data.items[1].next_tick_at is None


@pytest.mark.parametrize("path", [DETAIL, BOARD])
def test_read_scope_only(client: TestClient, path: str) -> None:
    assert isinstance(client.app, FastAPI)
    overrides = client.app.dependency_overrides
    overrides[require_ops_operator] = lambda: OpsOperatorContext(OPS_ACTOR, frozenset({"ops:read"}))
    payload = client.get(path, headers={"X-Actor": "admin"}).json()["data"]
    for row in payload.get("items", [payload]):
        assert row["allowed_actions"] == []
    overrides[require_ops_operator] = lambda: OpsOperatorContext(OPS_ACTOR, frozenset({"ops:logs"}))
    assert client.get(path).status_code == 403
    overrides.clear()
    client.app.state.settings = ApiSettings(_env_file=None, admin_proxy_secret="test-only")
    assert client.get(path, headers={"X-Actor": "admin"}).status_code == 401


def test_foreign_or_malformed(client: TestClient, data: dict[str, Any]) -> None:
    run = data["runOrError"]
    run["repositoryOrigin"]["repositoryName"] = "private-value"
    assert client.get(DETAIL).status_code == 404
    run["repositoryOrigin"] = SCOPE
    run["runId"] = "other"
    assert client.get(DETAIL).status_code == 404
    run["runId"] = RUN
    run["tags"] = None
    assert client.get(DETAIL).status_code == 503
    repo = data["repositoryOrError"]
    repo["sensors"][0]["sensorState"]["repositoryLocationName"] = "other"
    assert client.get(BOARD).status_code == 503
    repo["location"]["name"] = "private-value"
    error = client.get(BOARD)
    assert error.status_code == 503
    assert "private-value" not in error.text
    assert client.get("/v1/ops/dagster/runs/bad%20id").status_code == 422
    assert client.get("/v1/ops/dagster/run-details/" + RUN).status_code == 404


def test_schedule_cron_override_projection(client: TestClient) -> None:
    """parity G5 — 저장된 override·실제 반영 여부·해제 가능, 저장소 불통이면 판정 불가."""
    assert isinstance(client.app, FastAPI)
    client.app.state.ops_schedule_overrides["daily"] = "*/30 * * * *"
    reply = OpsEnvelope[OpsScheduleList].model_validate_json(client.get(BOARD).content)
    daily = reply.data.items[0]
    assert (daily.override_cron, daily.override_effective) == ("*/30 * * * *", False)
    actions = {a.action: a for a in daily.allowed_actions}
    assert actions["schedule.clear_cron"].disabled_reason is None
    assert actions["schedule.set_cron"].params is not None
    assert actions["schedule.set_cron"].params[0].default == "*/30 * * * *"
    assert reply.meta.sources is not None
    assert {s.name: s.status for s in reply.meta.sources}["map_db"] == "ok"

    async def broken() -> dict[str, str]:
        raise RuntimeError("db down")

    client.app.state.ops_schedule_overrides_loader = broken
    reply = OpsEnvelope[OpsScheduleList].model_validate_json(client.get(BOARD).content)
    daily = reply.data.items[0]
    assert daily.override_effective is None
    actions = {a.action: a.disabled_reason for a in daily.allowed_actions}
    assert actions["schedule.set_cron"] == "OVERRIDE_STORE_UNAVAILABLE"
    assert reply.meta.sources is not None
    assert {s.name: s.status for s in reply.meta.sources}["map_db"] == "unavailable"


def test_schedule_with_seasonal_crons_reads_as_one_line(
    client: TestClient, data: dict[str, Any]
) -> None:
    """cron이 여럿인 schedule — 한 줄로 보이고, 그 글은 cron 입력란의 기본값이 되지 않는다."""
    name = "feature_notice_krforest_landslide_forecast_issues_six_daily_schedule"
    row = data["repositoryOrError"]["schedules"][0]
    row["name"] = name
    row["cronSchedule"] = "['20 * * 5-10 *', '20 1,5,9,13,17,21 * 1-4,11,12 *']"
    text = "20 * * 5-10 * / 20 1,5,9,13,17,21 * 1-4,11,12 *"

    item = OpsEnvelope[OpsScheduleList].model_validate_json(client.get(BOARD).content).data.items[0]
    assert (item.cron, item.default_cron) == (text, text)
    assert item.note is not None
    assert "5~10월은 매시 20분" in item.note
    set_cron = {a.action: a for a in item.allowed_actions}["schedule.set_cron"]
    assert set_cron.params is not None
    assert set_cron.params[0].default is None


def test_step_projection_preserves_attempts_and_rejects_unknown() -> None:
    row = {"stepKey": "load", "status": "IN_PROGRESS", "attempts": [{}, {}]}
    step = reads._step(row)
    assert step.status == "RUNNING"
    assert [attempt.status for attempt in step.attempts] == ["FAILED", "RUNNING"]
    assert reads._step({**row, "status": None}).status == "PENDING"
    with pytest.raises(KeyError):
        reads._step({**row, "status": "NEW"})
