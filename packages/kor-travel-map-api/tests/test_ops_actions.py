"""운영 동작 — tier·역할·매개변수 판정, ``allowed_actions``, ``/v1/ops/actions`` HTTP 대응(결과
5종).

저장소는 in-memory 대역(:mod:`_ops_fakes`), Dagster는 ``httpx.MockTransport``다. 실제 ``ops_action``
의미는 ``tests/integration/test_ops_bridge_actions.py``가 본다.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import pytest
from _ops_fakes import FakeActionStore
from fastapi.testclient import TestClient
from kortravelcommon.ops.models import ActionRequest, ActionTarget

from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_session
from kortravelmap.api.ops_actions import (
    ACTION_SPECS,
    ActionPrincipal,
    OpsActionService,
    failure_allowed_actions,
    job_allowed_actions,
    role_problem,
    run_allowed_actions,
    schedule_allowed_actions,
    sensor_allowed_actions,
    validate_request,
)
from kortravelmap.api.ops_dagster import MapDagsterGraphQL
from kortravelmap.api.routers.ops_actions import get_ops_action_service
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

LOCATION = "kortravelmap.dagster.definitions"
REPOSITORY = "__repository__"
RUN_ID = "5f0c1a2b-0000-4000-8000-000000000001"
ADMIN = ActionPrincipal(actor="admin", can_operate=True, can_destructive=True)


def test_action_tiers_follow_common_defaults() -> None:
    assert {name: spec.tier for name, spec in ACTION_SPECS.items()} == {
        "run.cancel": 2,
        "run.force_terminate": 3,
        "run.reexecute": 1,
        "job.launch": 2,
        "schedule.start": 1,
        "schedule.stop": 1,
        "schedule.reset": 2,
        "sensor.start": 1,
        "sensor.stop": 1,
        "failure.ack": 0,
        "failure.mute": 2,
        "failure.unmute": 0,
    }
    assert {n for n, s in ACTION_SPECS.items() if s.destructive} == {
        "run.cancel", "run.force_terminate",
    }


def test_role_problem() -> None:
    service = ActionPrincipal(actor="ops-read", can_operate=False, can_destructive=True)
    kill = ActionPrincipal(actor="admin", can_operate=True, can_destructive=False)
    assert role_problem(ACTION_SPECS["failure.ack"], service) == "FORBIDDEN"
    assert role_problem(ACTION_SPECS["run.cancel"], kill) == "DESTRUCTIVE_DISABLED"
    assert role_problem(ACTION_SPECS["run.reexecute"], kill) is None


@pytest.mark.parametrize(
    ("action", "target", "params", "expected"),
    [
        ("run.cancel", ("run", RUN_ID), {}, None),
        ("run.cancel", ("job", RUN_ID), {}, "TARGET_KIND_INVALID"),
        ("run.cancel", ("run", "not-a-uuid"), {}, "TARGET_INVALID"),
        ("failure.mute", ("failure", "v1:x"), {"hours": 168}, None),
        ("failure.mute", ("failure", "v1:x"), {"hours": 169}, "PARAM_INVALID"),
        ("failure.mute", ("failure", "v1:x"), {"hours": 0}, "PARAM_INVALID"),
        ("failure.mute", ("failure", "v1:x"), {"hours": "24"}, "PARAM_INVALID"),
        ("failure.ack", ("failure", "v1:x"), {"memo": "m" * 500}, None),
        ("failure.ack", ("failure", "v1:x"), {"memo": "m" * 501}, "PARAM_INVALID"),
        ("failure.unmute", ("failure", "v1:x"), {"extra": 1}, "PARAM_INVALID"),
        ("job.launch", ("schedule", "hourly"), {}, None),
    ],
)
def test_validate_request(
    action: str, target: tuple[str, str], params: dict[str, Any], expected: str | None
) -> None:
    req = ActionRequest(action=action, target=ActionTarget(kind=target[0], id=target[1]),
                        params=params)
    assert validate_request(ACTION_SPECS[action], req) == expected


def test_run_allowed_actions() -> None:
    by_status = {
        status: {a.action: a for a in run_allowed_actions(run_id=RUN_ID, status=status,
                                                          principal=ADMIN)}
        for status in ("STARTED", "CANCELING", "FAILURE", "SUCCESS")
    }
    assert by_status["STARTED"]["run.cancel"].disabled_reason is None
    assert by_status["STARTED"]["run.reexecute"].disabled_reason == "RUN_NOT_FINISHED"
    assert by_status["CANCELING"]["run.force_terminate"].disabled_reason is None
    assert by_status["CANCELING"]["run.force_terminate"].confirm_phrase == RUN_ID[:8]
    assert by_status["FAILURE"]["run.reexecute"].disabled_reason is None
    assert by_status["SUCCESS"]["run.reexecute"].disabled_reason == "RUN_NOT_FAILED"
    assert by_status["SUCCESS"]["run.cancel"].disabled_reason == "RUN_NOT_ACTIVE"
    kill = ActionPrincipal(actor="a", can_operate=True, can_destructive=False)
    [cancel, *_] = run_allowed_actions(run_id=RUN_ID, status="STARTED", principal=kill)
    assert cancel.disabled_reason == "DESTRUCTIVE_DISABLED"


def test_failure_schedule_sensor_job_allowed_actions() -> None:
    now = datetime(2026, 12, 12, tzinfo=UTC)
    muted = {a.action: a.disabled_reason for a in failure_allowed_actions(
        state="muted", mute_until=now + timedelta(hours=1), principal=ADMIN, now=now)}
    assert muted == {"failure.ack": None, "failure.mute": None, "failure.unmute": None}
    acked = {a.action: a.disabled_reason for a in failure_allowed_actions(
        state="acked", mute_until=None, principal=ADMIN, now=now)}
    assert acked["failure.ack"] == "ALREADY_ACKED"
    assert acked["failure.unmute"] == "NOT_MUTED"
    sched = {a.action: a.disabled_reason for a in schedule_allowed_actions(
        status="RUNNING", default_status="RUNNING", principal=ADMIN)}
    assert sched["schedule.start"] == "ALREADY_RUNNING"
    assert sched["schedule.reset"] == "NOT_OVERRIDDEN"
    sensors = {a.action: a.disabled_reason for a in sensor_allowed_actions(
        status="STOPPED", principal=ADMIN)}
    assert sensors == {"sensor.start": None, "sensor.stop": "ALREADY_STOPPED"}
    settings = ApiSettings.model_construct(ops_launchable_jobs=["feature_sync"])
    assert job_allowed_actions(job_name="feature_sync", settings=settings,
                               principal=ADMIN)[0].disabled_reason is None
    assert job_allowed_actions(job_name="other", settings=settings,
                               principal=ADMIN)[0].disabled_reason == "JOB_NOT_LAUNCHABLE"


class _Dagster:
    def __init__(self) -> None:
        self.status = "STARTED"
        self.calls: list[str] = []
        self.down = False
        self.launches: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        name = body.get("operationName")
        self.calls.append(str(name))
        if self.down:
            raise httpx.ConnectError("down")
        if name == "KtOpsRunForAction":
            return httpx.Response(200, json={"data": {"runOrError": {
                "__typename": "Run", "runId": RUN_ID, "status": self.status,
                "canTerminate": True, "jobName": "j",
                "repositoryOrigin": {"repositoryLocationName": LOCATION,
                                     "repositoryName": REPOSITORY}}}})
        if name == "KtOpsTerminateRun":
            self.status = "CANCELING"
            return httpx.Response(200, json={"data": {"terminateRun": {
                "__typename": "TerminateRunSuccess", "run": {"runId": RUN_ID,
                                                             "status": "CANCELING"}}}})
        if name == "KtOpsLaunchIdempotentRun":
            return httpx.Response(200, json={"errors": [{
                "message": 'Cannot query field "launchIdempotentRun" on type "Mutation".'}]})
        if name == "KtOpsRunsByTag":
            return httpx.Response(200, json={"data": {"runsOrError": {
                "__typename": "Runs", "results": []}}})
        if name == "KtOpsLaunchRun":
            self.launches.append(body["variables"]["params"])
            return httpx.Response(200, json={"data": {"launchRun": {
                "__typename": "LaunchRunSuccess", "run": {"runId": "new-run"}}}})
        return httpx.Response(200, json={"errors": [{"message": f"unexpected {name}"}]})


@pytest.fixture
def harness() -> tuple[TestClient, _Dagster, FakeActionStore]:
    settings = ApiSettings(
        admin_proxy_secret=None,
        admin_destructive_enabled=True,
        ops_launchable_jobs=["feature_sync"],
    )
    app = create_app(settings)
    dagster = _Dagster()
    http = httpx.AsyncClient(transport=httpx.MockTransport(dagster.handler))
    store = FakeActionStore()
    service = OpsActionService(
        store=cast("Any", store),
        engine=cast("Any", None),
        graphql=MapDagsterGraphQL(http, "http://dagster.test/graphql", location=LOCATION,
                                  repository=REPOSITORY),
        settings=settings,
        http_client=http,
    )

    async def _no_session() -> Any:
        yield None

    app.dependency_overrides[get_ops_action_service] = lambda: service
    app.dependency_overrides[get_session] = _no_session
    return TestClient(app), dagster, store


def _post(client: TestClient, body: dict[str, Any], key: str | None) -> httpx.Response:
    headers = {"Idempotency-Key": key} if key else {}
    return client.post("/v1/ops/actions", json=body, headers=headers)


def test_actions_http_results(harness: tuple[TestClient, _Dagster, FakeActionStore]) -> None:
    client, dagster, store = harness
    cancel = {"action": "run.cancel", "target": {"kind": "run", "id": RUN_ID},
              "reason": "상위 장애 확인 뒤 중단"}
    # Idempotency-Key 없음·잘못된 모양 → 둘 다 422 IDEMPOTENCY_KEY_INVALID(rejected) problem.
    missing = _post(client, cancel, None)
    assert missing.status_code == 422
    assert missing.headers["content-type"].startswith("application/problem+json")
    assert missing.json()["code"] == "IDEMPOTENCY_KEY_INVALID"
    assert missing.json()["result"] == "rejected"
    assert "action_id" in missing.json()
    invalid = _post(client, cancel, "not-a-uuid")
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "IDEMPOTENCY_KEY_INVALID"
    assert invalid.json()["result"] == "rejected"
    assert invalid.json()["detail"]
    key = str(uuid.uuid4())
    # tier 2 사유 부족 → 422, 저장 안 함.
    short = _post(client, {**cancel, "reason": "짧음"}, key)
    assert (short.status_code, short.json()["code"]) == (422, "REASON_REQUIRED")
    assert short.json()["action_id"] == key
    assert store.rows == {}
    # accepted(비동기) 202.
    accepted = _post(client, cancel, key)
    assert accepted.status_code == 202
    assert accepted.json()["data"]["result"] == "accepted"
    assert accepted.json()["data"]["effect"]["status"] == "CANCELING"
    assert "Idempotency-Replayed" not in accepted.headers
    # 재생 — 같은 상태·같은 본문·헤더.
    replay = _post(client, cancel, key)
    assert replay.status_code == 202
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert dagster.calls.count("KtOpsTerminateRun") == 1
    # 같은 키·다른 본문 → 409 mismatch.
    mismatch = _post(client, {**cancel, "reason": "다른 사유로 중단함"}, key)
    assert (mismatch.status_code, mismatch.json()["code"]) == (409, "IDEMPOTENCY_KEY_MISMATCH")
    # 이미 CANCELING → unchanged 200.
    again = _post(client, cancel, str(uuid.uuid4()))
    assert again.status_code == 200
    assert again.json()["data"]["result"] == "unchanged"
    # tier 3 문구.
    force = {"action": "run.force_terminate", "target": {"kind": "run", "id": RUN_ID},
             "reason": "취소 중에서 멈춘 run 정리", "confirm_text": "wrong"}
    wrong = _post(client, force, str(uuid.uuid4()))
    assert (wrong.status_code, wrong.json()["code"]) == (422, "CONFIRM_TEXT_MISMATCH")
    ok = _post(client, {**force, "confirm_text": RUN_ID[:8]}, str(uuid.uuid4()))
    assert ok.status_code == 200
    assert ok.json()["data"]["result"] == "accepted"
    # blocked 409(code = 이유 코드).
    dagster.status = "SUCCESS"
    blocked = _post(client, cancel, str(uuid.uuid4()))
    assert (blocked.status_code, blocked.json()["code"]) == (409, "RUN_NOT_ACTIVE")
    assert blocked.json()["result"] == "blocked"
    # 알 수 없는 동작 → 422.
    unknown_action = _post(client, {"action": "location.reload",
                                    "target": {"kind": "location", "id": LOCATION},
                                    "reason": "다시 읽기 요청"}, str(uuid.uuid4()))
    assert (unknown_action.status_code, unknown_action.json()["code"]) == (422, "ACTION_UNKNOWN")


def test_unknown_then_get_and_recover(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
) -> None:
    client, dagster, _store = harness
    key = str(uuid.uuid4())
    body = {"action": "run.cancel", "target": {"kind": "run", "id": RUN_ID},
            "reason": "상위 장애 확인 뒤 중단"}
    dagster.down = True
    unknown = _post(client, body, key)
    assert unknown.status_code == 202
    assert unknown.json()["data"]["result"] == "unknown"
    assert unknown.json()["data"]["reason_code"] == "DAGSTER_UNAVAILABLE"
    view = client.get(f"/v1/ops/actions/{key}")
    assert view.status_code == 200
    assert view.json()["data"]["observed"] == {"source": "dagster", "status": "unavailable"}
    assert client.get(f"/v1/ops/actions/{uuid.uuid4()}").status_code == 404
    dagster.down = False
    recovered = client.post(f"/v1/ops/actions/{key}/recover", json={})
    assert recovered.status_code == 202
    assert recovered.json()["data"]["result"] == "accepted"
    again = client.post(f"/v1/ops/actions/{key}/recover", json={})
    assert (again.status_code, again.json()["code"]) == (409, "ACTION_NOT_UNKNOWN")


def test_job_launch_tags_and_idempotent_fallback(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
) -> None:
    client, dagster, _store = harness
    key = str(uuid.uuid4())
    body = {"action": "job.launch", "target": {"kind": "job", "id": "feature_sync"},
            "reason": "수동 동기화 한 번 실행"}
    response = client.post("/v1/ops/actions", json=body,
                           headers={"Idempotency-Key": key, "X-Request-ID": "req-1"})
    assert response.status_code == 202
    assert response.json()["data"]["effect"]["run_id"] == "new-run"
    [params] = dagster.launches
    tags = {t["key"]: t["value"] for t in params["executionMetadata"]["tags"]}
    assert tags["kortravel/action_id"] == key
    assert tags["kortravel/actor"] == "local-dev"
    assert tags["dagster/code_location"] == LOCATION
    assert "kortravel/idempotent-request" in tags
    blocked = _post(client, {**body, "target": {"kind": "job", "id": "other_job"}},
                    str(uuid.uuid4()))
    assert (blocked.status_code, blocked.json()["code"]) == (409, "JOB_NOT_LAUNCHABLE")


def test_service_token_cannot_act(harness: tuple[TestClient, _Dagster, FakeActionStore]) -> None:
    client, _dagster, _store = harness
    principal = ActionPrincipal(actor="ops-service", can_operate=False, can_destructive=True)
    service = client.app.dependency_overrides[get_ops_action_service]()  # type: ignore[attr-defined]
    import asyncio

    result = asyncio.run(
        service.submit(
            principal=principal,
            idempotency_key=str(uuid.uuid4()),
            req=ActionRequest(action="failure.ack",
                              target=ActionTarget(kind="failure", id="v1:x")),
            request_id="r",
        )
    )
    assert (result.status_code, result.body["code"]) == (403, "FORBIDDEN")


async def test_run_filter_operations_get_the_repository_scope_tag() -> None:
    """run filter 조회에는 서버가 hidden repository tag를 AND로 더한다(설계 §4.10 scope)."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json={"data": {"runsOrError": {
            "__typename": "Runs", "results": []}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        graphql = MapDagsterGraphQL(http, "http://d/graphql", location=LOCATION,
                                    repository=REPOSITORY)
        await graphql.execute("KtOpsRunsUpdatedSince", {
            "filter": {"updatedAfter": 1.0,
                       "tags": [{"key": "dagster/code_location", "value": LOCATION}]},
            "limit": 10,
        })
        await graphql.find_runs_by_tag("kortravel/action_id", "a")
    for body in seen:
        tags = body["variables"]["filter"]["tags"]
        assert {"key": ".dagster/repository", "value": f"{REPOSITORY}@{LOCATION}"} in tags
        assert {"key": "dagster/code_location", "value": LOCATION} in tags


async def test_launch_idempotent_falls_back_when_extension_missing_with_4xx() -> None:
    """확장 없는 webserver가 검증 오류를 4xx로 줘도 호환 경로로 간다(리뷰 m-B5)."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        name = json.loads(request.content).get("operationName")
        calls.append(str(name))
        if name == "KtOpsLaunchIdempotentRun":
            return httpx.Response(400, json={"errors": [{
                "message": 'Cannot query field "launchIdempotentRun" on type "Mutation".'}]})
        if name == "KtOpsRunsByTag":
            return httpx.Response(200, json={"data": {"runsOrError": {
                "__typename": "Runs", "results": []}}})
        return httpx.Response(200, json={"data": {"launchRun": {
            "__typename": "LaunchRunSuccess", "run": {"runId": "r-new"}}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        graphql = MapDagsterGraphQL(http, "http://d/graphql", location=LOCATION,
                                    repository=REPOSITORY)
        assert await graphql.launch_idempotent("req-1", {"selector": {}}) == "r-new"
        assert await graphql.launch_idempotent("req-2", {"selector": {}}) == "r-new"
    # 두 번째부터는 확장을 다시 묻지 않는다.
    assert calls.count("KtOpsLaunchIdempotentRun") == 1


async def test_lease_loss_cancels_the_running_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    """lease 연장이 실패하면 처리기를 취소하고 unknown(LEASE_LOST)이다(리뷰 M6)."""
    import asyncio

    import kortravelmap.api.ops_actions as actions

    store = FakeActionStore()
    service = OpsActionService(
        store=cast("Any", store),
        engine=cast("Any", None),
        graphql=cast("Any", None),
        settings=ApiSettings.model_construct(),
        http_client=cast("Any", None),
    )
    cancelled = asyncio.Event()

    async def slow(*_args: Any) -> Any:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def lost(**_kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(actions, "_LEASE_RENEW_SECONDS", 0.01)
    monkeypatch.setitem(cast("dict[str, Any]", actions.HANDLERS), "failure.ack", slow)
    monkeypatch.setattr(store, "renew", lost)
    ctx = service._context("admin", str(uuid.uuid4()), None)  # noqa: SLF001
    req = ActionRequest(action="failure.ack", target=ActionTarget(kind="failure", id="v1:x"))
    result = await service._run_handler(ctx, ACTION_SPECS["failure.ack"], req, "tok")  # noqa: SLF001
    assert (result.result, result.reason_code) == ("unknown", "LEASE_LOST")
    assert cancelled.is_set()


def test_reason_of_only_redaction_markers_is_rejected(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
) -> None:
    """tier 2 사유는 원문 길이로 보고, 가린 뒤 표식만 남으면 사유가 아니다(리뷰 R1)."""
    client, _dagster, store = harness
    body = {"action": "run.cancel", "target": {"kind": "run", "id": RUN_ID},
            "reason": "user@example.com"}
    response = _post(client, body, str(uuid.uuid4()))
    assert (response.status_code, response.json()["code"]) == (422, "REASON_REQUIRED")
    assert store.rows == {}


def test_idempotency_header_is_required_in_openapi(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
) -> None:
    client, _dagster, _store = harness
    operation = client.app.openapi()["paths"]["/v1/ops/actions"]["post"]  # type: ignore[attr-defined]
    [header] = [p for p in operation["parameters"] if p["name"] == "Idempotency-Key"]
    assert header["required"] is True
    assert header["in"] == "header"
