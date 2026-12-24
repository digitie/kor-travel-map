"""동작 기록의 계정 범위 — 관리자는 모든 계정의 것을, 운영자는 자기 것만 본다(ADR-140)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from kortravelmap.api import db as api_db
from kortravelmap.api.admin_roles import ADMIN_ROLES_HEADER
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import ADMIN_ACTOR_HEADER, ADMIN_PROXY_SECRET_HEADER
from kortravelmap.api.settings import ApiSettings
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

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


@pytest_asyncio.fixture
async def client(migrated_engine: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    engine = create_async_engine(
        migrated_engine.url.render_as_string(hide_password=False), poolclass=NullPool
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
    ))
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://map.test"
        ) as http:
            yield http
    finally:
        api_db.reset_engine()
        await engine.dispose()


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
