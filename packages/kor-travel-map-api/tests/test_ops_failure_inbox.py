"""운영 실패 목록·상세의 인증, 가림, 커서와 동작 표시를 HTTP 경계에서 확인한다."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from kortravelmap.api.app import create_app
from kortravelmap.api.auth import (
    ADMIN_ACTOR_HEADER,
    ADMIN_PROXY_SECRET_HEADER,
    OPS_SCOPE_HEADER,
    OPS_TOKEN_HEADER,
)
from kortravelmap.api.db import get_session
from kortravelmap.api.routers import ops_live
from kortravelmap.api.settings import ApiSettings

_PATH = "/v1/ops/failures"
_ADMIN = {ADMIN_PROXY_SECRET_HEADER: "admin-test-" + "a" * 32, ADMIN_ACTOR_HEADER: "admin"}
_READ = {OPS_TOKEN_HEADER: "read-test-" + "r" * 32, OPS_SCOPE_HEADER: "ops:read"}
_LOGS = {OPS_TOKEN_HEADER: "logs-test-" + "l" * 32, OPS_SCOPE_HEADER: "ops:logs"}
_ACTIONS = {"failure.ack", "failure.mute", "failure.unmute"}
_NOW = datetime(2026, 12, 12, 3, tzinfo=UTC)


def _row(signature: str) -> dict[str, Any]:
    return {
        "signature": signature, "state": "acked", "job_keys": ["map:a", "map:b"],
        "components": {"failure_reason": "STEP_FAILURE", "step_key_normalized": "fetch",
                       "root_error_class": "TimeoutError"},
        "first_seen_at": _NOW, "last_seen_at": _NOW, "count_24h": 2, "count_total": 3,
        "last_run_id": "run-1", "sample_message": "오류 표본", "ack_by": "admin",
        "ack_at": _NOW, "ack_memo": "확인 메모", "mute_until": None,
        "channel": "telegram", "status": "sent", "sent_at": _NOW, "error_code": None,
    }


@pytest.fixture
def inbox(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, AsyncMock]:
    app = create_app(ApiSettings(
        _env_file=None, ops_routes_enabled=True, public_api_key_required=False,
        admin_proxy_secret=SecretStr(_ADMIN[ADMIN_PROXY_SECRET_HEADER]),
        ops_read_token=SecretStr(_READ[OPS_TOKEN_HEADER]),
        ops_cancel_token=SecretStr("cancel-test-" + "c" * 32),
        ops_fixture_token=SecretStr("fixture-test-" + "f" * 32),
        ops_logs_token=SecretStr(_LOGS[OPS_TOKEN_HEADER]),
    ))
    session = MagicMock()
    session.execute = AsyncMock(return_value=MagicMock())
    app.dependency_overrides[get_session] = lambda: session
    engine = MagicMock()
    conn = MagicMock()
    engine.connect.return_value.__aenter__.return_value = conn
    conn.execution_options = AsyncMock(return_value=conn)
    monkeypatch.setattr(app.state.ops_live_hub, "engine", engine)
    monkeypatch.setattr(ops_live, "read_live_position", AsyncMock(return_value=("9", "ledger")))
    return TestClient(app, client=("127.0.0.1", 50000)), session.execute


def test_capabilities_and_failure_access(inbox: tuple[TestClient, AsyncMock]) -> None:
    client, execute = inbox
    execute.return_value.mappings.return_value.all.return_value = [_row("v1:abc")]
    for path in (_PATH, _PATH + "/v1:abc"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers=_LOGS).status_code == 403
    execute.assert_not_awaited()
    for headers in (_ADMIN, _READ):
        admin = headers == _ADMIN
        data = client.get("/v1/ops/capabilities", headers=headers).json()["data"]
        assert {"live", "dagster", "failures"} <= set(data["capabilities"])
        if admin:
            assert _ACTIONS | {"schedule.start", "sensor.stop", "run.reexecute"} <= set(
                data["actions"]
            )
        else:
            assert data["actions"] == []
        listing = client.get(_PATH, headers=headers)
        detail = client.get(_PATH + "/v1%3Aabc", headers=headers)
        assert listing.status_code == detail.status_code == 200
        assert listing.headers["cache-control"] == detail.headers["cache-control"] == "no-store"
        row = detail.json()["data"]
        assert listing.json()["data"]["items"] == [row]
        assert listing.json()["meta"]["page"]["page_size"] == 50
        assert detail.json()["meta"]["generated_at"]
        assert row["job_keys"] == ["map:a", "map:b"]
        assert row["step_key"] == "fetch"
        assert row["error_class"] == "TimeoutError"
        assert row["delivery"]["status"] == "sent"
        if admin:
            actions = {item["action"]: item for item in row["allowed_actions"]}
            assert actions.keys() == _ACTIONS
            assert actions["failure.ack"]["disabled_reason"] == "ALREADY_ACKED"
            assert actions["failure.mute"]["tier"] == 2
            assert row["sample_message"] == "오류 표본"
            assert row["ack"]["memo"] == "확인 메모"
        else:
            assert row["allowed_actions"] == []
            assert row["sample_message"] is None
            assert row["ack"] is None


def test_failure_cursor_and_missing_signature(inbox: tuple[TestClient, AsyncMock]) -> None:
    client, execute = inbox
    rows = execute.return_value.mappings.return_value.all
    rows.return_value = [_row(f"v1:{n:012x}") for n in range(21, 0, -1)]
    params = {"page_size": "20", "include_canceled": "true", "state": "acked"}
    first = client.get(_PATH, headers=_ADMIN, params=params).json()
    assert len(first["data"]["items"]) == 20
    cursor = first["meta"]["page"]["next_cursor"]
    assert cursor
    params["cursor"] = cursor
    for change in ({"state": "open"}, {"include_canceled": "false"}, {"cursor": cursor + "x"}):
        rejected = client.get(_PATH, headers=_ADMIN, params={**params, **change})
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "CURSOR_TAMPERED"
    execute.assert_awaited_once()
    rows.return_value = [_row("v1:000000000001")]
    last = client.get(_PATH, headers=_ADMIN, params=params).json()
    assert last["meta"]["page"]["next_cursor"] is None
    assert execute.await_args is not None
    assert execute.await_args.args[1]["after_signature"] == "v1:000000000002"
    assert execute.await_args.args[1]["after_at"] == _NOW
    rows.return_value = []
    assert client.get(_PATH + "/v1:absent", headers=_ADMIN).status_code == 404
    assert client.get(_PATH, params={"page_size": 201}, headers=_ADMIN).status_code == 422
