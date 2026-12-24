"""동작 기록의 계정 범위 — 관리자는 모든 계정의 것을, 운영자는 자기 것만 본다(ADR-140)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import pytest_asyncio
from kortravelmap.api import dagster_http
from kortravelmap.api import db as api_db
from kortravelmap.api.admin_roles import ADMIN_ROLES_HEADER
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import (
    ADMIN_ACTOR_HEADER,
    ADMIN_PROXY_SECRET_HEADER,
    OPS_SCOPE_HEADER,
    OPS_TOKEN_HEADER,
    OTHER_ACCOUNT,
)
from kortravelmap.api.settings import ApiSettings
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from tests.integration.test_feature_update_active_repo import (
    _create_isolated_migrated_engine,
    _drop_isolated_database,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_SECRET = "integration-admin-proxy-secret-0123456789"
_TARGET = f"own-records-{uuid.uuid4().hex}"
_REQUEST_ID = str(uuid.uuid4())
_ACTION = """
INSERT INTO ops.ops_action (actor, action_id, action, target_kind, target_id, tier,
    request_fingerprint, state, result, http_status, attempt, request_id, created_at)
VALUES (:actor, CAST(:id AS uuid), 'failure.ack', 'failure', :target, 0, 'fp', 'done',
    CAST(:result AS text), CASE WHEN :result = 'unknown' THEN 202 ELSE 200 END, 1, :rid,
    now() - make_interval(mins => :age))
"""
_REQUEST = """
INSERT INTO ops.ops_request_log (request_log_id, request_id, at, method, route, status,
    duration_ms, actor)
VALUES (:id, :rid, now(), 'POST', '/v1/ops/actions', 200, 5, :actor)
"""


def _headers(actor: str, role: str) -> dict[str, str]:
    return {
        ADMIN_PROXY_SECRET_HEADER: _SECRET,
        ADMIN_ACTOR_HEADER: actor,
        ADMIN_ROLES_HEADER: role,
    }


_ADMIN = _headers("first", "admin")
_OPERATOR = _headers("second", "operator")
#: 다른 서비스(PinVi)가 쓰는 키. 관리자가 아니므로 운영자처럼 남의 이름을 받지 못한다.
_SERVICE = {
    scope: {
        OPS_TOKEN_HEADER: f"integration-{scope}-token-0123456789abcdef",
        OPS_SCOPE_HEADER: scope,
    }
    for scope in ("ops:read", "ops:cancel", "ops:fixture", "ops:logs")
}


@asynccontextmanager
async def _connect(database: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    engine = create_async_engine(
        database.url.render_as_string(hide_password=False), poolclass=NullPool
    )
    api_db.set_engine_for_test(engine)
    app = create_app(ApiSettings(
        _env_file=None,
        features_routes_enabled=False,
        admin_routes_enabled=False,
        debug_routes_enabled=False,
        ops_routes_enabled=True,
        api_call_log_enabled=False,
        prometheus_metrics_enabled=False,
        admin_proxy_secret=SecretStr(_SECRET),
        **{
            f"{scope.replace(':', '_')}_token": SecretStr(headers[OPS_TOKEN_HEADER])
            for scope, headers in _SERVICE.items()
        },
    ))
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://map.test"
        ) as http:
            yield http
    finally:
        api_db.reset_engine()
        await engine.dispose()


@pytest_asyncio.fixture
async def client(migrated_engine: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    async with _connect(migrated_engine) as http:
        yield http


async def test_operator_sees_only_own_records(
    client: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    # 최신순으로 두 계정의 동작이 번갈아 있다. 마지막 것은 첫 계정의 결과 미상이다.
    ids = [str(uuid.uuid4()) for _ in range(6)]
    owners = ["first", "second"] * 3
    async with migrated_engine.begin() as conn:
        for age, (action_id, actor) in enumerate(zip(ids, owners, strict=True)):
            await conn.execute(text(_ACTION), {
                "actor": actor, "id": action_id, "target": _TARGET, "rid": _REQUEST_ID,
                "age": age, "result": "unknown" if age == 4 else "accepted",
            })
        for actor in ("first", "second"):
            await conn.execute(text(_REQUEST), {
                "id": f"r_{uuid.uuid4().hex}", "rid": _REQUEST_ID, "actor": actor,
            })

    async def pages(headers: dict[str, str], path: str, **params: str) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        cursor: dict[str, str] = {}
        while True:
            response = await client.get(
                path, params={**params, "page_size": "2", **cursor}, headers=headers
            )
            assert response.status_code == 200, response.text
            found += response.json()["data"]["items"]
            after = response.json()["meta"]["page"].get("next_cursor")
            if after is None:
                return found
            cursor = {"cursor": after}

    target = {"target_kind": "failure", "target_id": _TARGET}
    own = [action_id for action_id, actor in zip(ids, owners, strict=True) if actor == "second"]

    # 대상별 이력
    seen = await pages(_ADMIN, "/v1/ops/actions", **target)
    assert [(row["action_id"], row["actor"]) for row in seen] == list(
        zip(ids, owners, strict=True)
    )
    seen = await pages(_OPERATOR, "/v1/ops/actions", **target)
    assert [(row["action_id"], row["actor"]) for row in seen] == [(key, "second") for key in own]
    first_page = await client.get(
        "/v1/ops/actions", params={**target, "page_size": 1}, headers=_ADMIN
    )
    reused = await client.get(
        "/v1/ops/actions",
        params={
            **target, "page_size": 1, "cursor": first_page.json()["meta"]["page"]["next_cursor"],
        },
        headers=_OPERATOR,
    )
    assert reused.json()["code"] == "CURSOR_TAMPERED"

    # 운영 로그
    audit = {"source": "audit", "request_id": _REQUEST_ID}
    assert [row["actor"] for row in await pages(_ADMIN, "/v1/ops/logs", **audit)] == owners
    rows = await pages(_OPERATOR, "/v1/ops/logs", **audit)
    assert [row["detail"]["action_id"] for row in rows] == own
    for headers, total in ((_ADMIN, 6), (_OPERATOR, 3)):
        counted = await client.get(
            "/v1/ops/logs", params={**audit, "include_total": True}, headers=headers
        )
        assert counted.json()["meta"]["page"]["total"] == total

    # 요청 기록은 행을 두고 남의 이름만 뺀다.
    for path, params in (
        ("/v1/ops/logs", {"source": "request"}),
        ("/v1/ops/calls/inbound", {}),
    ):
        params["request_id"] = _REQUEST_ID
        names = [row["actor"] for row in await pages(_ADMIN, path, **params)]
        assert sorted(names) == ["first", "second"]
        names = [row["actor"] for row in await pages(_OPERATOR, path, **params)]
        assert sorted(names, key=str) == [None, "second"]

    # 타임라인
    for headers, expected in ((_ADMIN, ids), (_OPERATOR, own)):
        timeline = await client.get(f"/v1/ops/timeline/{_REQUEST_ID}", headers=headers)
        items = timeline.json()["data"]["items"]
        assert {row["ref"] for row in items if row["kind"] == "action"} == set(expected)
        assert sum(row["kind"] == "request" for row in items) == 2

    # 서비스 키는 동작 행과 이름을 모두 받지 못한다. 요청 행은 그대로다.
    timeline = await client.get(
        f"/v1/ops/timeline/{_REQUEST_ID}", headers=_SERVICE["ops:logs"]
    )
    kinds = [row["kind"] for row in timeline.json()["data"]["items"]]
    assert kinds == ["request", "request"]
    names = [
        row["actor"]
        for row in await pages(
            _SERVICE["ops:logs"], "/v1/ops/logs", source="request", request_id=_REQUEST_ID
        )
    ]
    assert names == [None, None]

    # 상세와 결과 확정
    detail = await client.get(f"/v1/ops/actions/{own[0]}", headers=_OPERATOR)
    assert detail.status_code == 200, detail.text
    detail = await client.get(f"/v1/ops/actions/{ids[0]}", headers=_OPERATOR)
    assert detail.status_code == 404
    body = {"resolution": "applied", "reason": "대상 상태를 확인했음", "actor": "first"}
    refused = await client.post(
        f"/v1/ops/actions/{ids[4]}/resolve", json=body, headers=_OPERATOR
    )
    assert refused.status_code == 404
    resolved = await client.post(
        f"/v1/ops/actions/{ids[4]}/resolve", json={**body, "actor": "first"},
        headers=_headers("third", "admin"),
    )
    assert resolved.status_code == 200, resolved.text


_MEMBERSHIP = """
SELECT s.provider_dataset_id, s.sync_scope, s.operation_key
FROM provider_sync.provider_dataset_operation_scopes s
JOIN provider_sync.provider_datasets d USING (provider_dataset_id)
JOIN provider_sync.provider_dataset_operations o USING (provider_dataset_id, operation_key)
WHERE d.is_active AND o.is_enabled AND s.sync_scope = 'dataset_wide'
ORDER BY 1, 2, 3 LIMIT 1
"""


async def test_work_items_hide_other_requesters(
    pg_container: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """작업은 누구에게나 보이고, 다른 계정의 이름만 관리자가 아니면 가려진다.

    목록의 요약과 상세는 같은 값이어야 한다. PinVi가 두 값을 견주고 ``requested_by``가 비면
    응답을 거부한다.
    """

    dagster = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(503))
    )
    monkeypatch.setattr(
        dagster_http, "http_client_from_request", lambda _request, _settings: dagster
    )
    # 갱신 요청은 지울 수 없는 행이라 공용 시험 DB에 남기지 않는다.
    dsn, database = await _create_isolated_migrated_engine(pg_container)
    try:
        async with dagster, _connect(database) as client:
            await _check_work_items(client, database)
    finally:
        await database.dispose()
        await _drop_isolated_database(pg_container, dsn)


async def _check_work_items(client: httpx.AsyncClient, database: AsyncEngine) -> None:
    async with database.connect() as conn:
        dataset_id, sync_scope, operation_key = (await conn.execute(text(_MEMBERSHIP))).one()
    base = "/v1/ops/pipeline"
    body = {
        "scope": {
            "type": "provider_dataset", "provider_dataset_id": dataset_id,
            "sync_scope": sync_scope, "operation_key": operation_key,
        },
        "reason": "동작 기록 범위 시험",
    }

    async def call(method: str, path: str, headers: dict[str, str], **kwargs: Any) -> Any:
        response = await client.request(method, path, headers=headers, **kwargs)
        assert response.is_success, response.text
        return response.json()["data"]

    def key() -> dict[str, str]:
        return {"Idempotency-Key": str(uuid.uuid4())}

    created = await call("POST", f"{base}/requests", _ADMIN | key(), json=body)
    request_id, job_id = created["request_id"], created["job_id"]
    assert created["operator"] == "first"
    taken = await client.post(f"{base}/requests", headers=_OPERATOR | key(), json=body)
    assert (taken.status_code, taken.json()["code"]) == (409, "ACTIVE_SCOPE_CONFLICT")
    assert "first" not in taken.text
    started = await call("POST", f"{base}/requests/{request_id}/run-now", _OPERATOR)
    assert started["operator"] == OTHER_ACCOUNT

    cancel = f"{base}/executions/update_request/{request_id}/cancel"
    cancelled = await call("POST", cancel, _ADMIN, json={"reason": "시험 취소"})
    assert (cancelled["status"], cancelled["requested_by"]) == ("completed", "first")
    again = await call("POST", cancel, _OPERATOR, json={"reason": "시험 취소"})
    assert again["requested_by"] == OTHER_ACCOUNT
    relayed = await call(
        "POST", f"{base}/executions/import_job/{job_id}/cancel", _SERVICE["ops:cancel"],
        json={"reason": "시험 취소"},
    )
    assert relayed["requested_by"] == OTHER_ACCOUNT

    for headers, name, shown in (
        (_ADMIN, "first", "first"),
        (_OPERATOR, OTHER_ACCOUNT, None),
        (_SERVICE["ops:read"], OTHER_ACCOUNT, None),
    ):
        listed = await call(
            "GET", f"{base}/executions", headers,
            params={"kind": "update_request", "provider_dataset_id": dataset_id},
        )
        row = next(item for item in listed["items"] if item["id"] == request_id)
        assert (row["operator"], row["cancellation"]["requested_by"]) == (name, name)
        for kind, item_id in (("update_request", request_id), ("import_job", job_id)):
            detail = await call("GET", f"{base}/executions/{kind}/{item_id}", headers)
            assert detail["root"] == row
            assert detail["update_request"]["operator"] == name
            assert detail["cancellation"]["requested_by"] == name
        grid = await call("GET", "/v1/ops/datasets", headers)
        found = [
            item["latest_execution"]["cancellation"]["requested_by"]
            for item in grid["items"]
            if (item.get("latest_execution") or {}).get("id") == request_id
        ]
        assert set(found) == {name}
        works = await call(
            "GET", "/v1/ops/work-items", headers, params={"kind": "update_request"}
        )
        assert [work["actor"] for work in works["items"]] == [shown]
        work = await call("GET", f"/v1/ops/work-items/update_request/{request_id}", headers)
        assert work["item"]["actor"] == shown
        assert work["payload"]["update_request"]["operator"] == name
