"""운영 동작 — tier·역할·매개변수 판정, ``allowed_actions``, ``/v1/ops/actions`` HTTP 대응(결과
5종).

저장소는 in-memory 대역(:mod:`_ops_fakes`), Dagster는 ``httpx.MockTransport``다. 실제 ``ops_action``
의미는 ``tests/integration/test_ops_bridge_actions.py``가 본다.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from _ops_fakes import FakeActionStore
from fastapi.testclient import TestClient
from kortravelcommon.ops.dagster_bridge import DeferBridgeRun
from kortravelcommon.ops.models import OpsActionRequest, OpsActionTarget
from pydantic import SecretStr

from kortravelmap.api.admin_roles import ADMIN_ROLES_HEADER
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import (
    ADMIN_ACTOR_HEADER,
    ADMIN_PROXY_SECRET_HEADER,
    OPS_ACTOR,
    OpsOperatorContext,
    require_ops_operator,
)
from kortravelmap.api.db import get_session
from kortravelmap.api.ops_actions import (
    ACTION_SPECS,
    ActionPrincipal,
    OpsActionService,
    RunFacts,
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
        "schedule.set_cron": 2,
        "schedule.clear_cron": 2,
        "sensor.start": 1,
        "sensor.stop": 1,
        "failure.ack": 0,
        "failure.mute": 2,
        "failure.unmute": 0,
        "request.create": 1,
        "request.cancel": 2,
        "request.dispatch": 1,
        "dataset.refresh": 1,
        "dataset.policy_update": 2,
        "x.map.dataset_preview": 0,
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
    # 관리자만 다른 계정의 동작 기록까지 본다.
    operator = replace(kill, roles=frozenset({"operator"}))
    assert (kill.access.audit_actor, operator.access.audit_actor) == (None, "admin")


@pytest.mark.parametrize(
    ("action", "target", "params", "expected"),
    [
        ("run.cancel", ("run", RUN_ID), {}, None),
        ("run.cancel", ("job", RUN_ID), {}, "TARGET_KIND_INVALID"),
        ("run.cancel", ("run", "not-a-uuid"), {}, "TARGET_INVALID"),
        ("failure.mute", ("failure", "v1:x"), {}, None),
        ("failure.mute", ("failure", "v1:x"), {"hours": True}, "PARAM_INVALID"),
        ("failure.mute", ("failure", "v1:x"), {"hours": None}, "PARAM_INVALID"),
        ("failure.mute", ("failure", "v1:x"), {"hours": 1}, None),
        ("failure.mute", ("failure", "v1:x"), {"hours": 168}, None),
        ("failure.mute", ("failure", "v1:x"), {"hours": 169}, "PARAM_INVALID"),
        ("failure.mute", ("failure", "v1:x"), {"hours": 0}, "PARAM_INVALID"),
        ("failure.mute", ("failure", "v1:x"), {"hours": "24"}, "PARAM_INVALID"),
        ("failure.ack", ("failure_signature", "v1:x"), {}, "TARGET_KIND_INVALID"),
        ("failure.ack", ("failure", "v1:x"), {}, None),
        ("failure.ack", ("failure", "v1:x"), {"memo": None}, None),
        ("failure.ack", ("failure", "v1:x"), {"memo": None, "extra": 0}, "PARAM_INVALID"),
        ("failure.ack", ("failure", "v1:x"), {"memo": "m" * 500}, None),
        ("failure.ack", ("failure", "v1:x"), {"memo": "m" * 501}, "PARAM_INVALID"),
        ("failure.unmute", ("failure", "v1:x"), {"extra": 1}, "PARAM_INVALID"),
        ("job.launch", ("schedule", "hourly"), {}, None),
    ],
)
def test_validate_request(
    action: str, target: tuple[str, str], params: dict[str, Any], expected: str | None
) -> None:
    req = OpsActionRequest(action=action, target=OpsActionTarget(kind=target[0], id=target[1]),
                        params=params)
    original = req.model_dump()
    assert validate_request(ACTION_SPECS[action], req) == expected
    assert req.model_dump() == original


def _facts(
    status: str,
    *,
    can_terminate: bool = True,
    tags: dict[str, str] | None = None,
    full: bool = True,
) -> RunFacts:
    return RunFacts(run_id=RUN_ID, status=status, can_terminate=can_terminate,
                    tags=tags or {}, full_reexecution=full)


def _reasons(facts: RunFacts, principal: ActionPrincipal = ADMIN) -> dict[str, str | None]:
    return {a.action: a.disabled_reason for a in run_allowed_actions(facts=facts,
                                                                     principal=principal)}


def test_run_allowed_actions_follow_common_rules() -> None:
    """common dev10 ``run_allowed_actions`` — 정상 취소(tier 2)는 대기·실행 중이고 종료 가능할 때,
    강제 종료(tier 3, 문구 = run_id 앞 8자)는 끝나지 않은 모든 run, 재실행은 앱 상태 없는 실패
    run."""
    started = run_allowed_actions(facts=_facts("STARTED"), principal=ADMIN)
    assert [(a.action, a.tier) for a in started] == [
        ("run.cancel", 2), ("run.force_terminate", 3), ("run.reexecute", 1),
    ]
    assert started[1].confirm_phrase == RUN_ID[:8]
    assert started[0].confirm_phrase is None
    assert _reasons(_facts("STARTED")) == {
        "run.cancel": None, "run.force_terminate": None, "run.reexecute": "NOT_FAILED",
    }
    # 정상 취소가 멈춘 run(CANCELING)·launcher가 종료를 거절하는 좀비 STARTED도 강제 종료한다.
    assert _reasons(_facts("CANCELING", can_terminate=False)) == {
        "run.cancel": "NOT_TERMINABLE", "run.force_terminate": None, "run.reexecute": "NOT_FAILED",
    }
    zombie = _reasons(_facts("STARTED", can_terminate=False))
    assert (zombie["run.cancel"], zombie["run.force_terminate"]) == ("NOT_TERMINABLE", None)
    assert _reasons(_facts("SUCCESS")) == {
        "run.cancel": "NOT_RUNNING", "run.force_terminate": "NOT_RUNNING",
        "run.reexecute": "NOT_FAILED",
    }
    assert _reasons(_facts("FAILURE"))["run.reexecute"] is None
    # Map 앱 상태: 도메인 기록에 묶인 run·선택 실행 run은 전체 재실행하지 않는다(APP_STATE).
    pipeline = {"kor_travel_map.operation_key": "tourapi_feature_sync"}
    assert _reasons(_facts("FAILURE", tags=pipeline))["run.reexecute"] == "APP_STATE"
    assert _reasons(_facts("FAILURE", full=False))["run.reexecute"] == "APP_STATE"
    # 파이프라인 run의 정상 취소는 Map 계층형 취소가 정본 — 강제 종료는 마지막 수단으로 남는다.
    assert _reasons(_facts("STARTED", tags=pipeline)) == {
        "run.cancel": "PIPELINE_CANCEL_REQUIRED", "run.force_terminate": None,
        "run.reexecute": "NOT_FAILED",
    }
    request = {"kor_travel_map.feature_update_request_id": str(uuid.uuid4())}
    assert _reasons(_facts("QUEUED", tags=request))["run.cancel"] == "PIPELINE_CANCEL_REQUIRED"
    upload = {"kor_travel_map.upload_id": "u1"}
    assert _reasons(_facts("STARTED", tags=upload))["run.cancel"] is None
    assert _reasons(_facts("FAILURE", tags=upload))["run.reexecute"] == "APP_STATE"
    kill = ActionPrincipal(actor="a", can_operate=True, can_destructive=False)
    assert set(_reasons(_facts("STARTED"), kill)) == {"run.reexecute"}
    assert _reasons(_facts("FAILURE"), kill)["run.reexecute"] is None


def test_run_facts_from_graphql_run() -> None:
    """``KtOpsRunForAction`` 응답 → 판정 입력(common ``supports_full_reexecution``과 같은 판정)."""
    run = {
        "runId": RUN_ID, "status": "FAILURE", "canTerminate": False, "jobName": "j",
        "mode": "default", "solidSelection": None, "stepKeysToExecute": None,
        "assetSelectionCount": 0, "assetCheckSelectionCount": 0,
        "tags": [{"key": "dagster/schedule_name", "value": "s"}],
    }
    facts = RunFacts.from_run(run)
    assert (facts.status, facts.can_terminate, facts.full_reexecution) == ("FAILURE", False, True)
    assert facts.tags == {"dagster/schedule_name": "s"}
    assert not facts.has_app_state
    partition = RunFacts.from_run(
        {**run, "tags": [{"key": "dagster/partition", "value": "2026-12-01"}]}
    )
    assert partition.has_app_state  # lineage tag — 전체 재실행이 파티션을 잃는다
    selected = RunFacts.from_run({**run, "assetSelectionCount": 2})
    assert selected.has_app_state
    assert RunFacts.from_run({k: v for k, v in run.items() if k != "mode"}).has_app_state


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
        status="RUNNING", principal=ADMIN)}
    assert sched == {
        "schedule.start": "ALREADY_RUNNING", "schedule.stop": None, "job.launch": None,
    }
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
        self.can_terminate = True
        self.tags: dict[str, str] = {}
        self.calls: list[str] = []
        self.down = False
        self.launches: list[dict[str, Any]] = []
        self.policies: list[str] = []
        self.terminate_typename = "TerminateRunSuccess"

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        name = body.get("operationName")
        self.calls.append(str(name))
        if self.down:
            raise httpx.ConnectError("down")
        if name is None and "query DagsterOperatorRun(" in body["query"]:
            # 첫 조회 뒤 소속 저장소가 달라진 경우. 공용 재실행기가 보내기 직전에 다시 확인한다.
            return httpx.Response(200, json={"data": {"runOrError": {
                "__typename": "Run", "runId": RUN_ID, "status": "FAILURE",
                "repositoryOrigin": {"repositoryLocationName": LOCATION,
                                     "repositoryName": "other"}}}})
        if name == "KtOpsRunForAction":
            return httpx.Response(200, json={"data": {"runOrError": {
                "__typename": "Run", "runId": RUN_ID, "status": self.status,
                "canTerminate": self.can_terminate, "jobName": "j",
                "mode": "default", "solidSelection": None, "stepKeysToExecute": None,
                "assetSelectionCount": 0, "assetCheckSelectionCount": 0,
                "tags": [{"key": k, "value": v} for k, v in self.tags.items()],
                "repositoryOrigin": {"repositoryLocationName": LOCATION,
                                     "repositoryName": REPOSITORY}}}})
        if name == "KtOpsTerminateRun":
            policy = body["variables"]["policy"]
            self.policies.append(policy)
            self.status = "CANCELED" if policy == "MARK_AS_CANCELED_IMMEDIATELY" else "CANCELING"
            return httpx.Response(200, json={"data": {"terminateRun": {
                "__typename": self.terminate_typename, "run": {"runId": RUN_ID,
                                                             "status": self.status}}}})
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


@pytest.fixture
def bff(harness: tuple[TestClient, _Dagster, FakeActionStore]) -> TestClient:
    client, _, _ = harness
    app = cast("Any", client.app)
    app.state.settings = ApiSettings(
        admin_proxy_secret=SecretStr("test-proxy-only"),
        admin_trusted_proxy_cidrs=["127.0.0.0/8"],
        admin_destructive_enabled=True,
    )
    return TestClient(app, client=("127.0.0.1", 50000), headers={
        ADMIN_PROXY_SECRET_HEADER: "test-proxy-only",
        ADMIN_ACTOR_HEADER: "reviewer",
        ADMIN_ROLES_HEADER: "admin",
    })


def test_interrupted_action_keeps_only_the_authenticated_name_in_history(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
    bff: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    untrusted, dagster, store = harness
    key = str(uuid.uuid4())
    cancel = {"action": "run.cancel", "target": {"kind": "run", "id": RUN_ID},
              "reason": "상위 장애 확인 뒤 중단"}
    # 신뢰하지 않는 주소와 잘못된 비밀로는 요청자의 이름도 저장하지 않는다.
    untrusted.headers.update(bff.headers)
    assert _post(untrusted, cancel, key).status_code == 403
    bad = bff.post("/v1/ops/actions", json=cancel, headers={
        "Idempotency-Key": key, ADMIN_PROXY_SECRET_HEADER: "wrong",
    })
    assert bad.status_code == 403
    assert not store.rows

    # 완료 기록이 유실돼도 begin 시점의 이름이 남는다.
    monkeypatch.setattr(store, "complete", AsyncMock(return_value=None))
    dagster.down = True
    assert _post(bff, cancel, key).status_code == 202
    owner = ("reviewer", key)
    record = store.rows[owner]
    assert record.state == "in_progress"
    assert record.effect == {"actor_name": "reviewer"}
    path = f"/v1/ops/actions/{key}"
    assert bff.get(path).json()["data"]["effect"] is None
    store.rows[owner] = replace(record, lease_expired=True)
    store.expired.add(owner)
    params = {"target_kind": "run", "target_id": RUN_ID}
    [row] = bff.get("/v1/ops/actions", params=params).json()["data"]["items"]
    assert (row["actor_name"], row["result"], row["effect"]) == ("reviewer", "unknown", None)
    replay = _post(bff, cancel, key)
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json()["data"]["effect"] is None
    resolved = bff.post(f"{path}/resolve", json={
        "resolution": "applied", "reason": "실제 취소 결과 확인함",
    })
    assert resolved.status_code == 200
    assert resolved.json()["data"]["effect"] is None
    assert store.rows[owner].actor_name == "reviewer"


def test_actor_metadata_does_not_change_replayed_effect(
    harness: tuple[TestClient, _Dagster, FakeActionStore], bff: TestClient,
) -> None:
    _, dagster, store = harness
    key = str(uuid.uuid4())
    cancel = {"action": "run.cancel", "target": {"kind": "run", "id": RUN_ID},
              "reason": "상위 장애 확인 뒤 중단"}
    original = _post(bff, cancel, key)
    assert original.status_code == 202
    effect = original.json()["data"]["effect"]
    assert effect["status"] == "CANCELING"
    assert "actor_name" not in effect
    assert store.rows[("reviewer", key)].actor_name == "reviewer"
    assert _post(bff, cancel, key).json()["data"]["effect"] == effect
    assert bff.get(f"/v1/ops/actions/{key}").json()["data"]["effect"] == effect
    assert dagster.calls.count("KtOpsTerminateRun") == 1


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
    assert store.rows[("local-dev", key)].actor_name is None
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
    assert ok.json()["data"]["effect"]["status"] == "CANCELED"
    # blocked 409(code = 이유 코드 = allowed_actions의 disabled_reason).
    dagster.status = "SUCCESS"
    blocked = _post(client, cancel, str(uuid.uuid4()))
    assert (blocked.status_code, blocked.json()["code"]) == (409, "NOT_RUNNING")
    assert blocked.json()["result"] == "blocked"
    # 좀비 STARTED(launcher가 정상 종료를 거절) — 정상 취소는 NOT_TERMINABLE, 강제 종료는 된다.
    dagster.status, dagster.can_terminate = "STARTED", False
    zombie = _post(client, cancel, str(uuid.uuid4()))
    assert (zombie.status_code, zombie.json()["code"]) == (409, "NOT_TERMINABLE")
    forced = _post(client, {**force, "confirm_text": RUN_ID[:8]}, str(uuid.uuid4()))
    assert (forced.status_code, forced.json()["data"]["result"]) == (200, "accepted")
    assert dagster.policies[-1] == "MARK_AS_CANCELED_IMMEDIATELY"
    # Map 파이프라인 run — 정상 취소는 Map 계층형 취소 경로로(Dagster에 보내지 않는다).
    dagster.status, dagster.can_terminate = "STARTED", True
    dagster.tags = {"kor_travel_map.operation_key": "tourapi_feature_sync"}
    terminates = dagster.calls.count("KtOpsTerminateRun")
    pipeline = _post(client, cancel, str(uuid.uuid4()))
    assert (pipeline.status_code, pipeline.json()["code"]) == (409, "PIPELINE_CANCEL_REQUIRED")
    assert dagster.calls.count("KtOpsTerminateRun") == terminates
    # 앱 상태 run의 재실행은 APP_STATE로 막는다(재실행 run이 Map tag를 잃는다).
    dagster.status = "FAILURE"
    reexecute = _post(client, {"action": "run.reexecute", "target": {"kind": "run", "id": RUN_ID}},
                      str(uuid.uuid4()))
    assert (reexecute.status_code, reexecute.json()["code"]) == (409, "APP_STATE")
    dagster.tags = {}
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
    # 상위는 아직 실행 중(취소가 닿지 않았다) — 재조회로 정해지지 않으니 unknown 그대로다.
    pending = client.get(f"/v1/ops/actions/{key}")
    assert pending.json()["data"]["result"] == "unknown"
    assert pending.json()["data"]["observed"] == {"run_id": RUN_ID, "status": "STARTED"}
    assert pending.json()["data"]["resolved_by"] is None
    # recover가 다시 보낸다.
    recovered = client.post(f"/v1/ops/actions/{key}/recover", json={})
    assert recovered.status_code == 202
    assert recovered.json()["data"]["result"] == "accepted"
    assert _store.rows[("local-dev", key)].attempt == 2
    assert dagster.calls.count("KtOpsTerminateRun") == 1
    again = client.post(f"/v1/ops/actions/{key}/recover", json={})
    assert (again.status_code, again.json()["code"]) == (409, "ACTION_NOT_UNKNOWN")


def test_unknown_is_resolved_by_requery_without_reexecution(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
) -> None:
    """응답을 잃었지만 효과는 난 동작 — "결과 확인"(GET)·recover가 상위를 다시 조회해
    ``resolve_unknown``으로 확정한다(다시 보내지 않는다, 시도 수 그대로, common dev10)."""
    client, dagster, store = harness
    cancel = {"action": "run.cancel", "target": {"kind": "run", "id": RUN_ID},
              "reason": "상위 장애 확인 뒤 중단"}
    key = str(uuid.uuid4())
    dagster.down = True
    assert _post(client, cancel, key).json()["data"]["result"] == "unknown"
    dagster.down = False
    dagster.status = "CANCELING"  # 첫 요청이 닿았다(응답만 잃었다)
    view = client.get(f"/v1/ops/actions/{key}")
    data = view.json()["data"]
    assert (data["result"], data["http_status"], data["resolved_by"]) == ("accepted", 202,
                                                                          "requery")
    assert data["attempt"] == 1
    assert data["effect"] == {"run_id": RUN_ID, "status": "CANCELING"}
    assert dagster.calls.count("KtOpsTerminateRun") == 0
    assert store.resolved == [("local-dev", key)]
    # 확정된 뒤에는 recover를 받지 않고, 재생은 확정 결과를 돌려준다.
    late = client.post(f"/v1/ops/actions/{key}/recover", json={})
    assert (late.status_code, late.json()["code"]) == (409, "ACTION_NOT_UNKNOWN")
    replay = _post(client, cancel, key)
    assert (replay.status_code, replay.json()["data"]["result"]) == (202, "accepted")
    assert replay.headers["Idempotency-Replayed"] == "true"

    # recover도 먼저 재조회한다 — 취소되지 않고 끝난 run은 blocked(NOT_RUNNING)로 확정.
    other = str(uuid.uuid4())
    dagster.status, dagster.down = "STARTED", True
    assert _post(client, cancel, other).json()["data"]["result"] == "unknown"
    dagster.down, dagster.status = False, "SUCCESS"
    finished = client.post(f"/v1/ops/actions/{other}/recover", json={})
    assert (finished.status_code, finished.json()["code"]) == (409, "NOT_RUNNING")
    assert finished.json()["result"] == "blocked"
    record = store.rows[("local-dev", other)]
    assert (record.result, record.attempt, record.resolved_by) == ("blocked", 1, "requery")
    assert dagster.calls.count("KtOpsTerminateRun") == 0

    # 강제 종료는 CANCELED여야 효과다 — CANCELING이면 정해지지 않아 recover가 다시 보낸다.
    force = {"action": "run.force_terminate", "target": {"kind": "run", "id": RUN_ID},
             "reason": "취소 중에서 멈춘 run 정리", "confirm_text": RUN_ID[:8]}
    third = str(uuid.uuid4())
    dagster.status, dagster.down = "CANCELING", True
    assert _post(client, force, third).json()["data"]["result"] == "unknown"
    dagster.down = False
    still = client.get(f"/v1/ops/actions/{third}").json()["data"]
    assert (still["result"], still["observed"]["status"]) == ("unknown", "CANCELING")
    retried = client.post(f"/v1/ops/actions/{third}/recover", json={"confirm_text": RUN_ID[:8]})
    assert (retried.status_code, retried.json()["data"]["result"]) == (200, "accepted")
    assert dagster.policies == ["MARK_AS_CANCELED_IMMEDIATELY"]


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
            req=OpsActionRequest(action="failure.ack",
                              target=OpsActionTarget(kind="failure", id="v1:x")),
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
    ctx = service._context(ADMIN.access, str(uuid.uuid4()), None)  # noqa: SLF001
    req = OpsActionRequest(action="failure.ack", target=OpsActionTarget(kind="failure", id="v1:x"))
    result = await service._run_handler(ctx, ACTION_SPECS["failure.ack"], req, "tok")  # noqa: SLF001
    assert (result.result, result.reason_code) == ("unknown", "LEASE_LOST")
    assert cancelled.is_set()



async def test_request_cancellation_joins_action_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    import kortravelmap.api.ops_actions as actions

    service = OpsActionService(
        store=cast("Any", FakeActionStore()),
        engine=cast("Any", None),
        graphql=cast("Any", None),
        settings=ApiSettings.model_construct(),
        http_client=cast("Any", None),
    )
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def slow(*_args: Any) -> Any:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setitem(cast("dict[str, Any]", actions.HANDLERS), "failure.ack", slow)
    ctx = service._context(ADMIN.access, str(uuid.uuid4()), None)  # noqa: SLF001
    req = OpsActionRequest(action="failure.ack", target=OpsActionTarget(kind="failure", id="v1:x"))
    task = asyncio.create_task(
        service._run_handler(ctx, ACTION_SPECS["failure.ack"], req, "tok")  # noqa: SLF001
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped.is_set()


def test_unconfirmed_termination_is_recoverable(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
) -> None:
    client, dagster, _store = harness
    dagster.terminate_typename = "PythonError"
    response = _post(client, {
        "action": "run.cancel",
        "target": {"kind": "run", "id": RUN_ID},
        "reason": "실행 중인 작업 취소",
    }, str(uuid.uuid4()))
    assert response.status_code == 202
    assert response.json()["data"]["result"] == "unknown"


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


@pytest.mark.parametrize("action", ["run.cancel", "run.force_terminate"])
@pytest.mark.parametrize("outcome", ["unknown", "accepted", "expired"])
def test_revocation_precedes_replay_lookup_and_recovery(
    harness: tuple[TestClient, _Dagster, FakeActionStore], action: str, outcome: str
) -> None:
    from dataclasses import replace

    client, dagster, store = harness
    key = str(uuid.uuid4())
    body = {"action": action, "target": {"kind": "run", "id": RUN_ID},
            "reason": "운영 중단 확인", "confirm_text": RUN_ID[:8]}
    dagster.down = outcome != "accepted"
    assert _post(client, body, key).json()["data"]["result"] == (
        "accepted" if outcome == "accepted" else "unknown"
    )
    row_key = ("local-dev", key)
    if outcome == "expired":
        store.rows[row_key] = replace(store.rows[row_key], state="in_progress", result=None)
        store.expired.add(row_key)
    before = store.rows[row_key]
    dagster.down, dagster.status = False, "CANCELED"
    dagster.calls.clear()
    app = cast("Any", client.app)
    app.state.settings.admin_destructive_enabled = False
    replay = _post(client, body, key)
    assert (replay.status_code, replay.json()["code"]) == (403, "DESTRUCTIVE_DISABLED")
    for response in (
        client.get(f"/v1/ops/actions/{key}"),
        client.post(f"/v1/ops/actions/{key}/recover", json={"confirm_text": RUN_ID[:8]}),
    ):
        assert (response.status_code, response.json()["code"]) == (404, "ACTION_NOT_FOUND")
    assert not dagster.calls
    assert not store.resolved
    assert store.rows[row_key] == before


def test_capabilities_and_lists_follow_current_access(
    harness: tuple[TestClient, _Dagster, FakeActionStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.routers import ops_live

    client, _, _ = harness
    app = cast("Any", client.app)
    raw = MagicMock()
    raw.execution_options = AsyncMock(return_value=MagicMock())
    engine = MagicMock()
    engine.connect.return_value.__aenter__.return_value = raw
    monkeypatch.setattr(app.state.ops_live_hub, "engine", engine)
    monkeypatch.setattr(ops_live, "read_live_position", AsyncMock(return_value=("0", "ledger")))

    def advertised() -> list[str]:
        response = client.get("/v1/ops/capabilities")
        assert response.status_code == 200
        return list(response.json()["data"]["actions"])

    assert advertised() == sorted(ACTION_SPECS)
    app.state.settings.admin_destructive_enabled = False
    assert advertised() == sorted(set(ACTION_SPECS) - {"run.cancel", "run.force_terminate"})
    def current() -> OpsOperatorContext:
        return context

    app.dependency_overrides[require_ops_operator] = current
    for actor, scopes in [(OPS_ACTOR, frozenset({"ops:read"})), ("local-dev", frozenset())]:
        context = OpsOperatorContext(actor=actor, scopes=scopes)
        assert advertised() == []
        principal = ActionPrincipal(actor, True, True, scopes)
        assert not run_allowed_actions(facts=_facts("STARTED"), principal=principal)
        assert not failure_allowed_actions(state="open", mute_until=None, principal=principal)
        assert not schedule_allowed_actions(status="RUNNING", principal=principal)
        assert not sensor_allowed_actions(status="STOPPED", principal=principal)
        assert not job_allowed_actions(
            job_name="feature_sync", settings=app.state.settings, principal=principal,
        )


def test_demotion_hides_same_actor_and_denies_legacy_commands(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
) -> None:
    client, dagster, store = harness
    key = str(uuid.uuid4())
    body = {"action": "run.cancel", "target": {"kind": "run", "id": RUN_ID},
            "reason": "운영 중단 확인"}
    dagster.down = True
    assert _post(client, body, key).status_code == 202
    dagster.calls.clear()
    dagster.down, dagster.status = False, "CANCELED"
    app = cast("Any", client.app)
    app.dependency_overrides[require_ops_operator] = lambda: OpsOperatorContext(actor="local-dev")
    assert _post(client, body, key).status_code == 403
    assert client.get(f"/v1/ops/actions/{key}").status_code == 403
    assert client.post(f"/v1/ops/actions/{key}/recover", json={}).status_code == 403
    response = client.post(
        "/v1/ops/pipeline/schedules/hourly/commands", json={"command": "start"},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 403
    assert len(store.rows) == 1
    assert not store.resolved
    assert not dagster.calls


def test_common_reexecution_rechecks_repository_before_launch(
    harness: tuple[TestClient, _Dagster, FakeActionStore],
) -> None:
    client, dagster, _ = harness
    dagster.status = "FAILURE"
    result = _post(
        client, {"action": "run.reexecute", "target": {"kind": "run", "id": RUN_ID}},
        str(uuid.uuid4()),
    )
    assert (result.status_code, result.json()["code"]) == (404, "RUN_NOT_FOUND")
    assert dagster.calls == ["KtOpsRunForAction", "KtOpsRunsByTag", "None"]
    assert not dagster.launches


@pytest.mark.parametrize("field", ["repositoryName", "repositoryLocationName", "missing", "runId"])
async def test_foreign_runs_do_not_seed_observations_or_actions(field: str) -> None:
    origin = {"repositoryName": REPOSITORY, "repositoryLocationName": LOCATION}
    if field in origin:
        origin[field] = "other"
    run = {
        "__typename": "Run",
        "runId": "other" if field == "runId" else "r",
        "repositoryOrigin": None if field == "missing" else origin,
        "tags": [{"key": "secret", "value": "foreign"}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        name = json.loads(request.content)["operationName"]
        assert name != "KtOpsRunEvents"
        return httpx.Response(200, json={"data": {
            "runsOrError": {"__typename": "Runs", "results": [run]},
            "runOrError": run,
        }})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        graphql = MapDagsterGraphQL(http, "http://d/graphql", location=LOCATION,
                                    repository=REPOSITORY)
        await graphql.execute("KtOpsRunsUpdatedSince", {"filter": {}, "limit": 10})
        if field != "runId":
            assert await graphql.find_runs_by_tag("k", "v") == []
        assert graphql.observation("r") is None
        assert await graphql.run_for_action("r") is None
        with pytest.raises(DeferBridgeRun, match="RUN_SCOPE_UNVERIFIED"):
            await graphql.ensure_observation("r")
        assert graphql.observation("r") is None


@pytest.mark.parametrize("answers", [True, False])
async def test_bridge_start_reads_collections_ahead_without_waiting(
    monkeypatch: pytest.MonkeyPatch, answers: bool
) -> None:
    """미리 읽기가 끝나지 않아도 시작과 종료가 막히지 않는다."""
    import asyncio

    from kortravelmap.api import ops_bridge, ops_collections
    from kortravelmap.api.settings import ApiSettings

    started, finished = asyncio.Event(), asyncio.Event()

    async def warm() -> None:
        started.set()
        if not answers:
            await asyncio.Event().wait()
        finished.set()

    class _Bridge:
        def __init__(self, **_kwargs: object) -> None: ...

        async def run(self, stop: asyncio.Event) -> None:
            await stop.wait()

    collections = MagicMock()
    collections.console.warm = warm
    leader = MagicMock(dispose=AsyncMock())
    monkeypatch.setattr(ops_collections, "build_map_collections", lambda **_kwargs: collections)
    monkeypatch.setattr(ops_bridge, "MapOpsBridge", _Bridge)
    monkeypatch.setattr(ops_bridge, "leader_engine_for", lambda _dsn: leader)
    async with httpx.AsyncClient() as http:
        runtime = await ops_bridge.start_ops_bridge(
            settings=ApiSettings(), engine=MagicMock(), graphql=MagicMock(), client=http, dsn="x"
        )
        assert not started.is_set()
        await asyncio.wait_for(started.wait(), 5)
        await asyncio.wait_for(runtime.close(), 5)
    assert runtime.warm.done()
    assert finished.is_set() is answers
    leader.dispose.assert_awaited_once()


async def test_bridge_rechecks_stored_runs_in_the_configured_repository() -> None:
    from sqlalchemy.pool import NullPool

    from kortravelmap.api.ops_bridge import MapOpsBridge

    origin = {"repositoryName": REPOSITORY, "repositoryLocationName": LOCATION}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["operationName"] == "KtOpsBridgeRunScope"
        assert body["variables"] == {"runId": RUN_ID}
        return httpx.Response(200, json={"data": {"pipelineRunOrError": {
            "__typename": "Run", "runId": RUN_ID, "jobName": "job", "repositoryOrigin": origin,
        }}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        graphql = MapDagsterGraphQL(
            http, "http://d/graphql", location=LOCATION, repository=REPOSITORY
        )
        bridge = MapOpsBridge(
            engine=MagicMock(), leader_engine=MagicMock(pool=MagicMock(spec=NullPool)),
            graphql=graphql, dispatcher=MagicMock(),
        ).bridge
        assert await bridge._owns_stored_run(RUN_ID, f"{LOCATION}:job")
        origin["repositoryName"] = "other"
        assert not await bridge._owns_stored_run(RUN_ID, f"{LOCATION}:job")


@pytest.mark.parametrize(("requested", "event"), [
    (RUN_ID, {"runId": "other"}), (RUN_ID, {}), (RUN_ID, None),
    (None, {"runId": RUN_ID}), (" ", {"runId": " "}),
])
async def test_event_observation_rejects_unverified_run_before_caching(
    requested: str | None, event: object,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"logsForRun": {
            "__typename": "EventConnection", "events": [event], "hasMore": False, "cursor": "1",
        }}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        graphql = MapDagsterGraphQL(
            http, "http://d/graphql", location=LOCATION, repository=REPOSITORY
        )
        with pytest.raises(DeferBridgeRun, match="EVENT_RUN_MISMATCH"):
            await graphql.execute("KtOpsRunEvents", {"runId": requested})
        assert graphql.observation(RUN_ID) is None


@pytest.mark.parametrize("page", [
    {"__typename": "RunNotFoundError"},
    {"events": None},
    {"cursor": None},
    {"hasMore": "false"},
    {"hasMore": True, "cursor": "before"},
])
async def test_invalid_event_page_discards_cached_detail(page: dict[str, Any]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"logsForRun": {
            "__typename": "EventConnection", "events": [], "cursor": "end", "hasMore": False,
            **page,
        }}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        graphql = MapDagsterGraphQL(http, "http://d/graphql", location=LOCATION,
                                    repository=REPOSITORY)
        graphql._slot(RUN_ID).complete = True
        with pytest.raises(DeferBridgeRun):
            await graphql.execute("KtOpsRunEvents", {"runId": RUN_ID, "afterCursor": "before"})
        assert graphql.observation(RUN_ID) is None


async def test_detail_limit_never_marks_partial_history_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("kortravelmap.api.ops_dagster._DETAIL_MAX_PAGES", 1)

    def handler(request: httpx.Request) -> httpx.Response:
        after = json.loads(request.content)["variables"]["afterCursor"]
        if after is None:
            page = {"events": [{"runId": RUN_ID}], "cursor": "next", "hasMore": True}
        else:
            assert after == "next"
            page = {"events": [{"runId": RUN_ID}, {}], "cursor": "end", "hasMore": False}
        return httpx.Response(200, json={"data": {"logsForRun": {
            "__typename": "EventConnection", **page,
        }}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        graphql = MapDagsterGraphQL(http, "http://d/graphql", location=LOCATION,
                                    repository=REPOSITORY)
        graphql._slot(RUN_ID).tags_known = True
        with pytest.raises(DeferBridgeRun, match="EVENT_PAGE_LIMIT"):
            await graphql.ensure_observation(RUN_ID)
        observation = graphql.observation(RUN_ID)
        assert observation is not None
        assert not observation.complete
        assert observation.cursor == "next"
        # 이어 읽는 쪽도 한 행의 소속이 빠지면 이전 관찰까지 버린다.
        with pytest.raises(DeferBridgeRun, match="EVENT_RUN_MISMATCH"):
            await graphql.ensure_observation(RUN_ID)
        assert graphql.observation(RUN_ID) is None
