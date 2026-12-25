"""공용 운영 화면 동등성(parity) — Map 동작·읽기 router의 공용 계약 대응.

- 대상별 감사 이력 ``GET /v1/ops/actions``·운영자 확정 ``POST /v1/ops/actions/{id}/resolve``
- 새 동작(cron override·갱신 요청·데이터셋)의 저장 전 판정
- 작업 단위·데이터셋 투영(:mod:`kortravelmap.api.ops_parity`)과 ``/v1/ops/work-items`` reader

저장소는 in-memory 대역(:mod:`_ops_fakes`)이다. 실제 ``ops_action`` 운영자 확정 열·trigger는
480 migration 통합 시험이 본다.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

import anyio
import httpx
import pytest
from _ops_fakes import FakeActionStore
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kortravelcommon.ops.action_params import validate_action_params
from kortravelcommon.ops.models import OpsEnvelope, OpsWorkItemList

from kortravelmap.api import ops_parity, ops_work_actions
from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.ops_actions import ActionPrincipal, OpsActionService
from kortravelmap.api.ops_dagster import MapDagsterGraphQL
from kortravelmap.api.routers import ops_pipeline
from kortravelmap.api.routers.ops_actions import get_ops_action_service
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

ADMIN = ActionPrincipal(actor="admin", can_operate=True, can_destructive=True)
REQUEST_ID = "5f0c1a2b-0000-4000-8000-0000000000aa"
WIDE = "7|*|dataset_wide"
MEMBERSHIPS = [
    (7, "kto/attractions", "dataset_wide", "attractions_refresh"),
    (7, "kto/attractions", "external_system:pinvi", "attractions_targeted"),
    (9, "mois/licenses", "dataset_wide", "mois_license_incremental_update"),
]


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, FakeActionStore]:
    settings = ApiSettings(admin_proxy_secret=None, admin_destructive_enabled=True)
    app = create_app(settings)
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(500)))
    store = FakeActionStore()
    service = OpsActionService(
        store=cast("Any", store),
        engine=cast("Any", None),
        graphql=MapDagsterGraphQL(http, "http://dagster.test/graphql", location="loc",
                                  repository="repo"),
        settings=settings,
        http_client=http,
    )

    async def _no_session() -> Any:
        yield None

    async def _spec(_engine: Any) -> list[Any]:
        return ops_parity.request_create_params(MEMBERSHIPS)

    monkeypatch.setattr(ops_work_actions, "load_request_create_spec", _spec)
    app.dependency_overrides[get_ops_action_service] = lambda: service
    app.dependency_overrides[get_session] = _no_session
    return TestClient(app), store


def _post(client: TestClient, body: dict[str, Any]) -> httpx.Response:
    return client.post(
        "/v1/ops/actions", json=body, headers={"Idempotency-Key": str(uuid.uuid4())}
    )


async def _unknown(store: FakeActionStore, action: str, kind: str, target: str) -> str:
    key = str(uuid.uuid4())
    begun = await store.begin(
        actor="local-dev", action_id=key,
        body={"action": action, "target": {"kind": kind, "id": target}, "reason": "확인 필요함"},
        tier=2,
    )
    assert begun.kind == "new"
    store._unknown(("local-dev", key))
    return key


@pytest.mark.parametrize(
    ("expired", "shown"), [(False, ("in_progress", None)), (True, ("done", "unknown"))]
)
def test_history_shows_an_action_past_its_lease_as_unknown(
    harness: tuple[TestClient, FakeActionStore], expired: bool, shown: tuple[str, str | None]
) -> None:
    """결과를 적지 못하고 끊긴 동작이 이력에 계속 "처리 중"으로 남지 않는다."""
    client, store = harness
    target = "5f0c1a2b-0000-4000-8000-000000000001"

    async def begin() -> None:
        await store.begin(
            actor="local-dev", action_id=str(uuid.uuid4()),
            body={"action": "run.cancel", "target": {"kind": "run", "id": target}}, tier=2,
        )

    anyio.run(begin)
    [(key, record)] = store.rows.items()
    store.rows[key] = replace(record, lease_expired=expired)
    history = client.get("/v1/ops/actions", params={"target_kind": "run", "target_id": target})
    [row] = history.json()["data"]["items"]
    assert (row["state"], row["result"]) == shown
    # Map의 actor는 해시가 아니라 계정 이름이라 이름을 따로 저장하지 않는다.
    assert (row["actor"], row["actor_name"]) == ("local-dev", None)


def test_history_and_operator_resolution(harness: tuple[TestClient, FakeActionStore]) -> None:
    client, store = harness
    key = anyio.run(_unknown, store, "run.cancel", "run", "5f0c1a2b-0000-4000-8000-000000000001")
    history = client.get(
        "/v1/ops/actions",
        params={"target_kind": "run", "target_id": "5f0c1a2b-0000-4000-8000-000000000001"},
    )
    assert history.status_code == 200, history.text
    [row] = history.json()["data"]["items"]
    assert (row["action_id"], row["result"]) == (key, "unknown")
    assert history.json()["meta"]["page"]["next_cursor"] is None
    # 질의 검사·위조 cursor.
    assert client.get("/v1/ops/actions", params={"target_kind": "run"}).status_code == 422
    tampered = client.get(
        "/v1/ops/actions",
        params={"target_kind": "run", "target_id": "x", "cursor": "abc.def"},
    )
    assert tampered.json()["code"] == "CURSOR_TAMPERED"

    short = client.post(f"/v1/ops/actions/{key}/resolve",
                        json={"resolution": "applied", "reason": "짧"})
    assert short.status_code == 422
    assert short.json()["code"] == "REASON_REQUIRED"
    resolved = client.post(
        f"/v1/ops/actions/{key}/resolve",
        json={"resolution": "not_applied", "reason": "Dagster에서 run이 그대로 돌고 있음"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["data"]["result"] == "blocked"
    assert resolved.json()["data"]["reason_code"] == "OPERATOR_CONFIRMED_NOT_APPLIED"
    again = client.post(
        f"/v1/ops/actions/{key}/resolve",
        json={"resolution": "applied", "reason": "다시 확정 시도함"},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "ACTION_NOT_UNKNOWN"
    status = client.get(f"/v1/ops/actions/{key}").json()["data"]
    assert status["resolved_by"] == "operator"
    assert status["resolution_actor"] == "local-dev"
    missing = client.post(
        f"/v1/ops/actions/{uuid.uuid4()}/resolve",
        json={"resolution": "applied", "reason": "없는 동작 확정"},
    )
    assert missing.status_code == 404


def test_resolve_refuses_schedule_claim_still_running(
    harness: tuple[TestClient, FakeActionStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    """claim이 안전 확인 시각 전이면 확정하지 않는다 — 기록은 결과 미상 그대로다."""
    client, store = harness
    key = anyio.run(_unknown, store, "schedule.stop", "schedule", "daily")
    until = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)

    async def _pending(self: Any, _key: str, _session: Any) -> Any:
        return until

    monkeypatch.setattr(OpsActionService, "_pending_schedule_claim", _pending)
    refused = client.post(
        f"/v1/ops/actions/{key}/resolve",
        json={"resolution": "not_applied", "reason": "Dagster에서 STOPPED 아님 확인"},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "CLAIM_NOT_RESOLVABLE"

    async def _unavailable(self: Any, _key: str, _session: Any) -> Any:
        return "unavailable"

    monkeypatch.setattr(OpsActionService, "_pending_schedule_claim", _unavailable)
    down = client.post(
        f"/v1/ops/actions/{key}/resolve",
        json={"resolution": "not_applied", "reason": "Dagster에서 STOPPED 아님 확인"},
    )
    assert down.status_code == 503
    assert down.json()["code"] == "CLAIM_STATE_UNAVAILABLE"

    # 두 번 모두 기록을 확정하지 않았다 — claim이 풀린 뒤에는 같은 동작을 확정할 수 있다.
    async def _clear(self: Any, _key: str, _session: Any) -> Any:
        return None

    monkeypatch.setattr(OpsActionService, "_pending_schedule_claim", _clear)
    monkeypatch.setattr(OpsActionService, "_resolve_schedule_claim", _noop_release)
    resolved = client.post(
        f"/v1/ops/actions/{key}/resolve",
        json={"resolution": "not_applied", "reason": "Dagster에서 STOPPED 아님 확인"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["data"]["result"] == "blocked"


async def _noop_release(*_args: Any, **_kwargs: Any) -> None:
    return None


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"action": "x.map.dataset_preview", "target": {"kind": "dataset", "id": WIDE},
          "params": {"max_items": 5}}, "DRY_RUN_REQUIRED"),
        ({"action": "x.map.dataset_preview", "target": {"kind": "dataset", "id": WIDE},
          "params": {"max_items": 500}, "dry_run": True}, "PARAM_OUT_OF_RANGE"),
        ({"action": "dataset.policy_update", "target": {"kind": "dataset", "id": "bad"},
          "reason": "정책 변경 필요", "params": {"expected_revision": None, "values": {}}},
         "TARGET_INVALID"),
        ({"action": "dataset.policy_update", "target": {"kind": "dataset", "id": WIDE},
          "reason": "정책 변경 필요", "params": {"expected_revision": "01", "values": {}}},
         "BAD_PARAMS"),
        ({"action": "dataset.refresh", "target": {"kind": "dataset", "id": WIDE},
          "params": {"x": 1}}, "BAD_PARAMS"),
        ({"action": "request.cancel", "target": {"kind": "import_job", "id": "nope"},
          "reason": "취소가 필요함"}, "TARGET_INVALID"),
        ({"action": "request.dispatch", "target": {"kind": "import_job", "id": REQUEST_ID}},
         "TARGET_KIND_INVALID"),
        ({"action": "request.create", "target": {"kind": "work_item", "id": "update_request"},
          "params": {"scope_type": "provider_dataset", "provider_dataset_id": "7",
                     "sync_scope": "dataset_wide", "operation_key": "attractions_targeted",
                     "run_mode": "now", "priority": 50}}, "PARAM_INVALID_OPTION"),
        ({"action": "request.create", "target": {"kind": "work_item", "id": "update_request"},
          "params": {"scope_type": "bbox", "min_lon": 1, "min_lat": 1, "max_lon": 2,
                     "max_lat": 2, "run_mode": "now", "priority": 50, "sync_scope": "x"}},
         "BAD_PARAMS"),
        ({"action": "request.create", "target": {"kind": "work_item", "id": "x"},
          "params": {}}, "TARGET_INVALID"),
    ],
)
def test_new_actions_reject_before_storing(
    harness: tuple[TestClient, FakeActionStore], body: dict[str, Any], code: str
) -> None:
    client, store = harness
    response = _post(client, body)
    assert response.status_code in (404, 422), response.text
    assert response.json()["code"] == code
    assert not store.rows


def test_request_create_spec_cascades_catalog_choices() -> None:
    spec = ops_parity.request_create_params(MEMBERSHIPS)
    good = {
        "scope_type": "provider_dataset", "provider_dataset_id": "7",
        "sync_scope": "external_system:pinvi", "operation_key": "attractions_targeted",
        "run_mode": "queued", "priority": 50,
    }
    assert validate_action_params(spec, good) is None
    assert validate_action_params(spec, {**good, "operation_key": "attractions_refresh"}) == (
        "PARAM_INVALID_OPTION"
    )
    assert validate_action_params(spec, {**good, "priority": 1001}) == "PARAM_OUT_OF_RANGE"
    radius = {
        "scope_type": "center_radius", "center_lon": 127.0, "center_lat": 37.5,
        "radius_km": 3, "run_mode": "now", "priority": 10,
    }
    assert validate_action_params(spec, radius) is None
    assert ops_parity.request_create_scope(radius) == {
        "type": "center_radius", "center": {"lon": 127.0, "lat": 37.5}, "radius_km": 3,
    }
    assert validate_action_params(spec, {**radius, "min_lon": 1.0}) == "BAD_PARAMS"


def test_dataset_key_round_trip_and_freshness() -> None:
    key = ops_parity.dataset_key(7, "external_system:pinvi|x", None)
    assert ops_parity.parse_dataset_key(key) == (7, "external_system:pinvi|x", None)
    assert ops_parity.parse_dataset_key("7|op|dataset_wide") == (7, "dataset_wide", "op")
    for bad in ("0|op|x", "a|op|x", "7|op|", "7"):
        with pytest.raises(ValueError, match="dataset_key"):
            ops_parity.parse_dataset_key(bad)
    now = datetime.now(UTC)
    assert ops_parity.freshness_state(
        "overdue", consecutive_failures=0, last_success_at=now, last_failure_at=None
    ) == "stale"
    assert ops_parity.freshness_state(
        "fresh", consecutive_failures=2, last_success_at=None, last_failure_at=now
    ) == "failing"
    assert ops_parity.freshness_state(
        "never_run", consecutive_failures=0, last_success_at=None, last_failure_at=None
    ) == "never_run"
    assert ops_parity.freshness_state(
        "disabled", consecutive_failures=3, last_success_at=None, last_failure_at=now
    ) == "disabled"


def _root(**overrides: Any) -> ops_pipeline.PipelineExecutionRootRecord:
    now = datetime.now(UTC)
    job_id = UUID("5f0c1a2b-0000-4000-8000-0000000000bb")
    base: dict[str, Any] = {
        "kind": "update_request",
        "id": UUID(REQUEST_ID),
        "status": "queued",
        "created_at": now,
        "provider_datasets": [{
            "provider_dataset_id": 7, "provider": "kto", "dataset_key": "attractions",
            "sync_scope": "dataset_wide", "operation_key": "attractions_refresh",
            "operation_member_id": job_id, "status": "queued",
        }],
        "progress": 40, "current_stage": "load", "scope_type": "provider_dataset",
        "priority": 50, "run_mode": "queued", "operator": "admin", "error_message": None,
        "started_at": None, "finished_at": None, "dagster_run_id": None,
        "dagster_run_status": None, "trigger_kind": "update_request", "operation_key": None,
        "requested_job_id": job_id, "linked_job_count": 1,
        "projected_job": {
            "id": job_id, "job_kind": "feature_update_request", "status": "queued",
            "progress": 40, "current_stage": "load", "error_message": None, "created_at": now,
            "started_at": None, "finished_at": None, "dagster_run_id": None,
            "dagster_run_status": None, "trigger_kind": None, "operation_key": None,
            "load_batch_id": None, "parent_job_id": None, "depth": 0,
            "detail_url": "/x",
        },
        "cancellation": None,
        "detail_url": "/x",
    }
    base.update(overrides)
    return ops_pipeline.PipelineExecutionRootRecord.model_validate(base)


def test_work_item_projection_and_actions() -> None:
    item = ops_parity.work_item_from_root(_root(), ADMIN)
    assert (item.kind, item.item_id, item.status) == ("update_request", REQUEST_ID, "queued")
    assert item.progress is not None
    assert item.progress.ratio == 0.4
    assert {d.key: d.value for d in item.dimensions}["operation"] == "attractions_refresh"
    assert {a.action: a.disabled_reason for a in item.allowed_actions} == {
        "request.cancel": None, "request.dispatch": None,
    }
    # 다른 계정이 요청한 작업도 상태는 보이고 이름만 빠진다.
    roles = frozenset({"viewer", "operator"})
    for actor, shown in (("second", None), ("admin", "admin")):
        operator = ActionPrincipal(actor, True, True, roles=roles)
        seen = ops_parity.work_item_from_root(_root(), operator)
        assert (seen.actor, seen.status) == (shown, item.status)
    done = ops_parity.work_item_from_root(_root(status="done"), ADMIN)
    assert {a.action: a.disabled_reason for a in done.allowed_actions} == {
        "request.cancel": "NOT_RUNNING", "request.dispatch": "NOT_QUEUED",
    }
    reader = ActionPrincipal(actor="ops", can_operate=False, can_destructive=False)
    assert ops_parity.work_item_from_root(_root(), reader).allowed_actions == []


def test_work_items_reader(
    harness: tuple[TestClient, FakeActionStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _store = harness
    calls: list[dict[str, Any]] = []

    async def fake_list(**kwargs: Any) -> ops_pipeline.PipelineExecutionsListResponse:
        calls.append(kwargs)
        return ops_pipeline.PipelineExecutionsListResponse.model_validate({
            "data": {"items": [_root().model_dump(mode="json")], "canonical_url": "/x"},
            "meta": {"duration_ms": 1, "page": {"page_size": 1, "next_cursor": "c2"}},
        })

    async def _snapshot() -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(ops_pipeline, "list_executions", fake_list)
    app = cast(FastAPI, client.app)
    app.dependency_overrides[get_read_snapshot_session] = _snapshot
    response = client.get(
        "/v1/ops/work-items",
        params={"kind": "update_request", "dataset_key": "7|attractions_refresh|dataset_wide",
                "page_size": 1},
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    reply = OpsEnvelope[OpsWorkItemList].model_validate_json(response.content)
    assert reply.data.items[0].item_id == REQUEST_ID
    assert reply.meta.page is not None
    assert reply.meta.page.next_cursor == "c2"
    assert calls[0]["provider_dataset_id"] == 7
    assert calls[0]["operation_key"] == "attractions_refresh"
    assert client.get("/v1/ops/work-items", params={"status": "canceling"}).status_code == 422
    assert client.get("/v1/ops/work-items", params={"foo": "1"}).status_code == 422
