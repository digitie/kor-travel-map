"""`/v1/ops/live`(common ops.live) 실제 PostgreSQL 왕복 — capabilities·polling 대체·WS 재전송.

- ``GET /v1/ops/capabilities``의 ``meta.live_cursor``는 원장 high-water다.
- ``GET /v1/ops/live/events``는 cursor 뒤에 commit된 Map 원장 이벤트를 돌려준다(filter 적용).
- 허용 목록 밖 ``Origin``은 accept 전에 거절된다.
- 다른 계정의 동작 기록(``action``)은 WS와 polling 어느 쪽으로도 받지 못한다.
- 유효 ticket(`kt1.`)으로 연 WS는 ``kt-ops-live.v1``만 되돌리고, ``since`` 뒤의 이벤트를 받는다.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from kortravelcommon.ops.ticket import issue_ticket
from kortravelmap.api import db as api_db
from kortravelmap.api.admin_roles import ADMIN_ROLES_HEADER
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import ADMIN_ACTOR_HEADER, ADMIN_PROXY_SECRET_HEADER
from kortravelmap.api.routers.ops_live import MAP_LIVE_AUDIENCE
from kortravelmap.api.settings import ApiSettings
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.websockets import WebSocketDisconnect

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_SECRET = "integration-ops-live-ticket-secret-0123456789"
_ORIGIN = "http://admin.test"


def _settings() -> ApiSettings:
    return ApiSettings(
        _env_file=None,
        features_routes_enabled=False,
        admin_routes_enabled=False,
        debug_routes_enabled=False,
        ops_routes_enabled=True,
        api_call_log_enabled=False,
        prometheus_metrics_enabled=False,
        ops_live_ticket_secret=SecretStr(_SECRET),
        ops_live_allowed_origins=[_ORIGIN],
    )


@pytest_asyncio.fixture
async def live_dsn(migrated_engine: AsyncEngine) -> AsyncIterator[str]:
    dsn = migrated_engine.url.render_as_string(hide_password=False)
    # NullPool: TestClient는 자기 event loop에서 돈다 — 연결을 loop 사이에 공유하지 않는다.
    engine = create_async_engine(dsn, poolclass=NullPool)
    api_db.set_engine_for_test(engine)
    try:
        yield dsn
    finally:
        api_db.reset_engine()
        await engine.dispose()


async def _emit(dsn: str, *, key: str, topic: str = "x.map.poi_cache_target") -> None:
    engine = create_async_engine(dsn, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "SELECT ops.emit_event(:topic, :key, 'upserted', "
                    "CAST(:data AS jsonb), NULL, NULL)"
                ),
                {"topic": topic, "key": key, "data": json.dumps({"target_id": key})},
            )
    finally:
        await engine.dispose()


def _subs_param(subs: list[dict[str, Any]]) -> str:
    raw = json.dumps(subs, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


async def test_capabilities_cursor_then_polling_returns_later_events(live_dsn: str) -> None:
    app = create_app(_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://map.test"
    ) as client:
        caps = await client.get("/v1/ops/capabilities")
        assert caps.status_code == 200, caps.text
        meta = caps.json()["meta"]
        cursor = meta["live_cursor"]
        assert cursor.isdigit()
        assert "x.map.poi_cache_target" in caps.json()["data"]["topics"]

        await _emit(live_dsn, key="poll-target")
        await _emit(live_dsn, key="other-target")

        subs = [
            {
                "sub_id": "poi#1",
                "topic": "x.map.poi_cache_target",
                "filter": {"target_id": "poll-target"},
                "since": cursor,
            }
        ]
        polled = await client.get(
            "/v1/ops/live/events", params={"subs": _subs_param(subs), "max_events": "500"}
        )
        assert polled.status_code == 200, polled.text
        data = polled.json()["data"]
        assert data["ledger_id"] == meta["ledger_id"]
        keys = [event["key"] for event in data["events"]]
        assert keys == ["poll-target"]
        assert int(data["delivered_through"]["poi#1"]) > int(cursor)


async def test_websocket_rejects_unlisted_origin_and_resumes_from_since(live_dsn: str) -> None:
    app = create_app(_settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://map.test"
    ) as client:
        cursor = (await client.get("/v1/ops/capabilities")).json()["meta"]["live_cursor"]

    def _flow() -> dict[str, Any]:
        with TestClient(app) as test_client:
            with pytest.raises(WebSocketDisconnect), test_client.websocket_connect(
                "/v1/ops/live",
                headers={"origin": "http://evil.test"},
                subprotocols=["kt-ops-live.v1"],
            ):
                pass
            ticket = issue_ticket(
                _SECRET,
                aud=MAP_LIVE_AUDIENCE,
                sub="integration-admin",
                scopes=["ops:read"],
                origin=_ORIGIN,
            )
            with test_client.websocket_connect(
                "/v1/ops/live",
                headers={"origin": _ORIGIN},
                subprotocols=["kt-ops-live.v1", ticket],
            ) as ws:
                assert ws.accepted_subprotocol == "kt-ops-live.v1"
                hello = ws.receive_json()
                assert hello["type"] == "hello"
                # 연결 전에 commit된 이벤트 — since(cursor) 재전송으로 받아야 한다.
                asyncio.run(_emit(live_dsn, key="ws-target"))
                ws.send_json(
                    {
                        "type": "subscribe",
                        "id": "s1",
                        "subs": [
                            {
                                "sub_id": "poi#1",
                                "topic": "x.map.poi_cache_target",
                                "filter": {"target_id": "ws-target"},
                                "since": cursor,
                            }
                        ],
                    }
                )
                frames: list[dict[str, Any]] = []
                while not any(frame.get("type") == "event" for frame in frames):
                    frames.append(ws.receive_json())
                    assert len(frames) < 20, frames
                return {"hello": hello, "frames": frames}

    result = await asyncio.to_thread(_flow)
    event = next(frame for frame in result["frames"] if frame["type"] == "event")
    assert event["topic"] == "x.map.poi_cache_target"
    assert event["key"] == "ws-target"
    assert event["sub_ids"] == ["poi#1"]
    assert int(event["seq"]) > int(cursor)
    assert "x.map.poi_cache_target" in result["hello"]["topics_allowed"]


async def test_operator_does_not_receive_other_accounts_actions(live_dsn: str) -> None:
    secret = "integration-admin-proxy-secret-0123456789"
    app = create_app(_settings().model_copy(update={"admin_proxy_secret": SecretStr(secret)}))
    headers = {
        ADMIN_PROXY_SECRET_HEADER: secret,
        ADMIN_ACTOR_HEADER: "second",
        ADMIN_ROLES_HEADER: "operator",
    }

    def _sub(topic: str, cursor: str) -> dict[str, Any]:
        return {"sub_id": f"{topic}#1", "topic": topic, "filter": None, "since": cursor}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://map.test", headers=headers
    ) as client:
        caps = await client.get("/v1/ops/capabilities")
        assert caps.status_code == 200, caps.text
        cursor = caps.json()["meta"]["live_cursor"]
        assert "action" not in caps.json()["data"]["topics"]
        await _emit(live_dsn, key="first:action-1", topic="action")
        await _emit(live_dsn, key="visible-target")

        refused = await client.get(
            "/v1/ops/live/events", params={"subs": _subs_param([_sub("action", cursor)])}
        )
        assert refused.status_code >= 400
        assert "first:action-1" not in refused.text
        polled = await client.get(
            "/v1/ops/live/events",
            params={"subs": _subs_param([_sub("x.map.poi_cache_target", cursor)])},
        )
        assert [event["key"] for event in polled.json()["data"]["events"]] == ["visible-target"]

    def _flow() -> list[dict[str, Any]]:
        ticket = issue_ticket(
            _SECRET,
            aud=MAP_LIVE_AUDIENCE,
            sub="second",
            scopes=["ops:read", "ops:logs", "ops:metrics"],
            origin=_ORIGIN,
        )
        with TestClient(app) as test_client, test_client.websocket_connect(
            "/v1/ops/live",
            headers={"origin": _ORIGIN},
            subprotocols=["kt-ops-live.v1", ticket],
        ) as ws:
            frames = [ws.receive_json()]
            for number, topic in enumerate(("action", "x.map.poi_cache_target")):
                ws.send_json(
                    {"type": "subscribe", "id": f"s{number}", "subs": [_sub(topic, cursor)]}
                )
            while not any(frame.get("type") == "event" for frame in frames):
                frames.append(ws.receive_json())
                assert len(frames) < 20, frames
            return frames

    frames = await asyncio.to_thread(_flow)
    errors = [(frame["id"], frame["code"]) for frame in frames if frame["type"] == "error"]
    assert errors == [("s0", "UNKNOWN_TOPIC")]
    assert "first:action-1" not in json.dumps(frames)
