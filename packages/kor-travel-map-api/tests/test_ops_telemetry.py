"""운영 텔레메트리 배선 단위 시험 — 요청 ID 신뢰(설계 §9.1)·요청 로그 표본(§9.2)·problem+json.

DB 없이 본다. 요청 로그 싱크는 ``submit``을 가로채고, 호출 로그 래퍼는 가짜 transport로 잰다.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from kortravelcommon.ops.calllog import QueueCallSink
from kortravelmap.infra import outbound_http
from pydantic import SecretStr

from kortravelmap.api import ops_telemetry as telemetry_module
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import (
    ADMIN_ACTOR_HEADER,
    ADMIN_PROXY_SECRET_HEADER,
    OPS_SCOPE_HEADER,
    OPS_TOKEN_HEADER,
    SERVICE_TOKEN_HEADER,
)
from kortravelmap.api.db import get_session
from kortravelmap.api.ops_telemetry import OpsTelemetry
from kortravelmap.api.settings import ApiSettings

_PROXY_SECRET = "proxy-secret-000000000000000000000000000000"
_READ = "read-token-00000000000000000000000000000000"
_CANCEL = "cancel-token-000000000000000000000000000000"
_FIXTURE = "fixture-token-00000000000000000000000000000"
_SERVICE = "service-token-0000000000000000000000000000000"
_INCOMING = "0190f1c2-7c1a-7d3e-9a4b-2f1c0e5d8a77"
_UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def _settings(**overrides: Any) -> ApiSettings:
    values: dict[str, Any] = {
        "admin_feature_create_token_sha256": None,
        "admin_proxy_secret": SecretStr(_PROXY_SECRET),
        "ops_read_token": SecretStr(_READ),
        "ops_cancel_token": SecretStr(_CANCEL),
        "ops_fixture_token": SecretStr(_FIXTURE),
        "ops_logs_token": None,
        "ops_telemetry_enabled": True,
        "public_api_key_required": False,
        "service_token": SecretStr(_SERVICE),
        "vworld_api_key": None,
        "cursor_signing_secret": None,
    }
    values.update(overrides)
    return ApiSettings(**values)


class _FakeSession:
    pass


def _client(settings: ApiSettings) -> TestClient:
    app = create_app(settings)

    async def _fake_session() -> AsyncIterator[_FakeSession]:
        yield _FakeSession()

    app.dependency_overrides[get_session] = _fake_session
    return TestClient(app, client=("127.0.0.1", 50000))


@pytest.mark.unit
def test_browser_supplied_request_id_is_replaced_by_a_server_issued_one() -> None:
    client = _client(_settings())
    response = client.get("/health", headers={"X-Request-ID": _INCOMING})
    issued = response.headers["x-request-id"]
    assert issued != _INCOMING
    assert _UUID4.match(issued)


@pytest.mark.unit
@pytest.mark.parametrize(
    "headers",
    [
        {ADMIN_PROXY_SECRET_HEADER: _PROXY_SECRET, ADMIN_ACTOR_HEADER: "admin"},
        {OPS_TOKEN_HEADER: _READ, OPS_SCOPE_HEADER: "ops:read"},
        {SERVICE_TOKEN_HEADER: _SERVICE},
    ],
    ids=["admin-bff", "ops-token", "service-token"],
)
def test_trusted_peers_keep_their_request_id(headers: dict[str, str]) -> None:
    client = _client(_settings())
    response = client.get("/health", headers={**headers, "X-Request-ID": _INCOMING})
    assert response.headers["x-request-id"] == _INCOMING


@pytest.mark.unit
def test_wrong_secret_or_malformed_id_is_not_trusted() -> None:
    client = _client(_settings())
    wrong = client.get(
        "/health",
        headers={
            ADMIN_PROXY_SECRET_HEADER: "x" * 40,
            ADMIN_ACTOR_HEADER: "admin",
            "X-Request-ID": _INCOMING,
        },
    )
    assert wrong.headers["x-request-id"] != _INCOMING
    malformed = client.get(
        "/health", headers={SERVICE_TOKEN_HEADER: _SERVICE, "X-Request-ID": "not a uuid"}
    )
    assert malformed.headers["x-request-id"] != "not a uuid"


@pytest.mark.unit
def test_problem_json_request_id_matches_the_header() -> None:
    client = _client(_settings())
    response = client.get("/v1/ops/logs", headers={"X-Request-ID": _INCOMING})
    # 브라우저 직접 요청 — 인증 실패지만 problem+json의 request_id는 서버 발급 header와 같다.
    assert response.status_code in {401, 403}
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["request_id"] == response.headers["x-request-id"]
    assert response.json()["request_id"] != _INCOMING


def _capture_request_log(client: TestClient) -> list[dict[str, Any]]:
    telemetry = client.app.state.ops_telemetry  # type: ignore[attr-defined]
    records: list[dict[str, Any]] = []
    telemetry.request_sink.submit = records.append
    return records


@pytest.mark.unit
def test_request_log_samples_reads_but_keeps_errors_and_writes() -> None:
    client = _client(_settings(ops_request_log_sample_rate=0.0))
    records = _capture_request_log(client)
    client.get("/health")  # 성공 읽기 — 표본 0%면 남지 않는다
    assert records == []
    client.get("/v1/ops/logs")  # 오류(401) — 언제나 남는다
    client.post("/v1/ops/logs")  # 쓰기(405) — 언제나 남는다
    assert [(r["method"], r["status"]) for r in records] == [("GET", 401), ("POST", 405)]
    first = records[0]
    assert first["route"] == "/v1/ops/logs"
    assert first["request_id"] == first["request_id"].strip()
    assert first["request_id"] != "-"
    assert first["client"]
    assert len(first["client"]) == 32
    assert "127.0.0.1" not in str(first)


@pytest.mark.unit
def test_request_log_records_the_problem_code() -> None:
    client = _client(_settings(ops_request_log_sample_rate=0.0))
    records = _capture_request_log(client)
    client.get("/v1/ops/logs", headers={OPS_TOKEN_HEADER: _READ})
    assert records[-1]["error_code"] == "OPS_SCOPE_REQUIRED"


@pytest.mark.unit
def test_telemetry_disabled_skips_the_request_log_but_keeps_request_ids() -> None:
    client = _client(_settings(ops_telemetry_enabled=False))
    records = _capture_request_log(client)
    response = client.get("/v1/ops/logs")
    assert records == []
    assert response.headers["x-request-id"]


@pytest.mark.unit
def test_lifespan_wires_log_handler_and_call_wrapper_then_unwires() -> None:
    settings = _settings()
    telemetry = OpsTelemetry(settings)
    written: list[list[dict[str, Any]]] = []

    async def _writer(records: list[dict[str, Any]]) -> None:
        written.append(records)

    telemetry._log_writer = _writer  # noqa: SLF001 - DB 대신 기록을 받는다
    telemetry.call_sink._writer = _writer  # noqa: SLF001

    async def _scenario() -> None:
        await telemetry.start()
        try:
            assert telemetry.log_handler in logging.getLogger().handlers
            logging.getLogger("kortravelmap.test").warning(
                "upstream failed token=abc123 https://h/x?serviceKey=zzz", extra={"event": "x.y"}
            )
            seen: list[httpx.Request] = []

            def _handler(request: httpx.Request) -> httpx.Response:
                seen.append(request)
                return httpx.Response(200, headers={"content-length": "2"}, content=b"{}")

            async with outbound_http.outbound_async_client(
                target="kor-travel-geo", transport=httpx.MockTransport(_handler)
            ) as http:
                await http.get("http://geo/v2/reverse?key=secretkeyvalue")
            await asyncio.sleep(0.6)
        finally:
            await telemetry.stop()

    asyncio.run(_scenario())
    assert telemetry.log_handler not in logging.getLogger().handlers
    flat = [record for batch in written for record in batch]
    log = next(r for r in flat if r.get("log_id"))
    assert log["level"] == "WARNING"
    assert log["event"] == "x.y"
    assert "abc123" not in log["message"]
    assert "zzz" not in log["message"]
    call = next(r for r in flat if r.get("call_id"))
    assert call["target"] == "kor-travel-geo"
    assert call["operation"] == "v2/reverse"
    assert "secretkeyvalue" not in call["url"]
    assert call["status"] == 200
    # stop 뒤에는 래퍼가 빠져 새 client가 기록하지 않는다.
    assert outbound_http.wrap_outbound_transport(
        httpx.MockTransport(lambda r: httpx.Response(200)), target="x"
    ).__class__ is httpx.MockTransport


@pytest.mark.unit
async def test_shutdown_is_bounded_when_telemetry_cannot_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(telemetry_module, "_SHUTDOWN_TIMEOUT_SECONDS", 0.02)
    started = asyncio.Event()

    async def blocked_writer(_records: list[dict[str, Any]]) -> None:
        started.set()
        await asyncio.Event().wait()

    telemetry = OpsTelemetry(_settings())
    telemetry.request_sink = QueueCallSink(blocked_writer, batch=1)
    await telemetry.start()
    telemetry.request_sink.submit({"route": "/v1/ops/logs"})
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
    finally:
        await asyncio.wait_for(telemetry.stop(), timeout=1)
