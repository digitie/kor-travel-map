"""공용 운영 콘솔 로그·타임라인·호출 표면 단위 시험(common ``ops-console.md`` §4.8·§9·§10.1).

repo 함수는 monkeypatch로 바꾸고 라우터의 계약만 본다 — request_id 서버 필터, q 전달, cursor 서명
(위조·다른 질의 재사용 → 422 ``CURSOR_TAMPERED``), scope, 타임라인 병합(가짜 peer), deprecated 별칭.
SQL은 ``tests/integration/test_ops_telemetry_records.py``가 PostGIS에서 잰다.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from kortravelmap.infra.ops_log_repo import (
    OpsActionRow,
    OpsCallRow,
    OpsLogRow,
    OpsRequestRow,
    OutboundAggregateRow,
    TimelineRows,
)
from pydantic import SecretStr

from kortravelmap.api.admin_roles import ADMIN_ROLES_HEADER
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import (
    ADMIN_ACTOR_HEADER,
    ADMIN_PROXY_SECRET_HEADER,
    OPS_ACTOR,
    OPS_SCOPE_HEADER,
    OPS_TOKEN_HEADER,
)
from kortravelmap.api.db import get_session
from kortravelmap.api.routers import ops_logs as router_mod
from kortravelmap.api.settings import ApiSettings

_NOW = datetime(2026, 12, 12, 3, 0, tzinfo=UTC)
_PROXY_SECRET = "proxy-secret-000000000000000000000000000000"
_READ = "read-token-00000000000000000000000000000000"
_CANCEL = "cancel-token-000000000000000000000000000000"
_FIXTURE = "fixture-token-00000000000000000000000000000"
_LOGS = "logs-token-00000000000000000000000000000000"
_RID = "5f0c2a1e-8b7d-4c3a-9e2f-1a2b3c4d5e6f"


def _settings(**overrides: Any) -> ApiSettings:
    values: dict[str, Any] = {
        "admin_feature_create_token_sha256": None,
        "admin_proxy_secret": None,
        "ops_cancel_token": None,
        "ops_fixture_token": None,
        "ops_read_token": None,
        "ops_logs_token": None,
        "public_api_key_required": False,
        "service_token": None,
        "vworld_api_key": None,
        "cursor_signing_secret": None,
        "ops_cursor_secret": None,
        "ops_timeline_peers": [],
    }
    values.update(overrides)
    return ApiSettings(**values)


class _FakeSession:
    async def connection(self, *, execution_options: dict[str, str]) -> object:
        assert execution_options == {"isolation_level": "REPEATABLE READ"}
        return self


def _client(settings: ApiSettings | None = None) -> TestClient:
    app = create_app(settings or _settings())

    async def _fake_session() -> AsyncIterator[_FakeSession]:
        yield _FakeSession()

    app.dependency_overrides[get_session] = _fake_session
    return TestClient(app, client=("127.0.0.1", 50000))


def _secured_client() -> TestClient:
    return _client(
        _settings(
            admin_proxy_secret=SecretStr(_PROXY_SECRET),
            ops_read_token=SecretStr(_READ),
            ops_cancel_token=SecretStr(_CANCEL),
            ops_fixture_token=SecretStr(_FIXTURE),
            ops_logs_token=SecretStr(_LOGS),
        )
    )


def _bff() -> dict[str, str]:
    return {ADMIN_PROXY_SECRET_HEADER: _PROXY_SECRET, ADMIN_ACTOR_HEADER: "admin"}


def _service(token: str, scope: str) -> dict[str, str]:
    return {OPS_TOKEN_HEADER: token, OPS_SCOPE_HEADER: scope}


def _log_row(key: str = "l_" + "a" * 32, *, at: datetime = _NOW) -> OpsLogRow:
    return OpsLogRow(
        log_id=key,
        source="system",
        level="ERROR",
        at=at,
        logger="kortravelmap.providers.kma",
        event="provider.fetch_failed",
        message="fetch failed https://x.example/a?serviceKey=abcdef",
        request_id=_RID,
        run_id=None,
        actor=None,
        detail={"token": "leak", "count": 3},
    )


def _call_row(target: str = "kor-travel-geo", **over: Any) -> OpsCallRow:
    base: dict[str, Any] = {
        "call_id": "c_" + "b" * 32,
        "direction": "outbound",
        "request_id": _RID,
        "run_id": None,
        "step_key": None,
        "target": target,
        "operation": "v2/reverse",
        "method": "POST",
        "url": "http://geo:12501/v2/reverse",
        "status": 200,
        "result_code": None,
        "duration_ms": 41,
        "bytes_in": 120,
        "attempt": 1,
        "error_class": None,
        "started_at": _NOW + timedelta(milliseconds=5),
        "ended_at": _NOW + timedelta(milliseconds=46),
    }
    base.update(over)
    return OpsCallRow(**base)


def _patch_logs(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[OpsLogRow],
    has_more: bool,
    *,
    assert_live_order: bool = False,
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    phases: list[str] = []

    async def _position(_conn: object, schema: str) -> tuple[str, str]:
        assert schema == "ops"
        phases.append("position")
        return "7", "3da03a0b-5aae-4575-a040-07fdc3bcf028"

    async def _list(_session: object, **kwargs: Any) -> tuple[list[OpsLogRow], bool]:
        if assert_live_order:
            assert phases == ["position"]
        calls.append(kwargs)
        return rows, has_more

    monkeypatch.setattr(router_mod, "read_live_position", _position)
    monkeypatch.setattr(router_mod, "list_ops_logs", _list)
    return calls


@pytest.mark.unit
def test_routes_are_mounted_and_old_paths_are_deprecated_aliases() -> None:
    spec = _client().get("/openapi.json").json()
    for path in (
        "/v1/ops/logs",
        "/v1/ops/timeline/{request_id}",
        "/v1/ops/calls/outbound",
        "/v1/ops/calls/inbound",
        "/v1/ops/calls/{call_id}",
    ):
        assert path in spec["paths"], path
    assert spec["paths"]["/v1/ops/system-logs"]["get"]["deprecated"] is True
    assert spec["paths"]["/v1/ops/api-call-logs"]["get"]["deprecated"] is True


@pytest.mark.unit
def test_logs_request_id_is_a_server_side_filter_and_q_is_passed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch_logs(monkeypatch, [_log_row()], has_more=False, assert_live_order=True)
    response = _client().get(
        "/v1/ops/logs",
        params={"request_id": _RID, "q": "fetch_failed", "min_level": "WARNING"},
    )
    assert response.status_code == 200, response.text
    assert calls[0]["request_id"] == _RID
    assert calls[0]["q"] == "fetch_failed"
    assert calls[0]["min_level"] == "WARNING"
    assert calls[0]["source"] == "system"
    body = response.json()
    item = body["data"]["items"][0]
    # 응답 직렬화 직전에 한 번 더 가린다(설계 §10) — 저장 전 가림을 놓친 값도 나가지 않는다.
    assert "abcdef" not in item["message"]
    assert item["detail"]["token"] == "[REDACTED]"
    assert item["app"] == "map"
    assert item["at"].endswith("+09:00")
    assert body["meta"]["request_id"] == response.headers["x-request-id"]
    assert body["meta"]["page"] == {"page_size": 50, "next_cursor": None, "total": None}
    assert body["meta"]["generated_at"].endswith("+09:00")
    assert body["meta"]["live_cursor"] == "7"
    assert body["meta"]["ledger_id"] == "3da03a0b-5aae-4575-a040-07fdc3bcf028"


@pytest.mark.unit
def test_logs_cursor_round_trip_and_tamper_and_reuse(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_logs(monkeypatch, [_log_row()], has_more=True)
    client = _client()
    first = client.get("/v1/ops/logs", params={"q": "x"})
    cursor = first.json()["meta"]["page"]["next_cursor"]
    assert cursor
    second = client.get("/v1/ops/logs", params={"q": "x", "cursor": cursor})
    assert second.status_code == 200
    assert calls[-1]["after"] == (_NOW, "l_" + "a" * 32)

    payload, _, sig = cursor.partition(".")
    first_char = "B" if sig[0] == "A" else "A"
    tampered_cursor = f"{payload}.{first_char}{sig[1:]}"
    tampered = client.get("/v1/ops/logs", params={"q": "x", "cursor": tampered_cursor})
    assert tampered.status_code == 422
    assert tampered.headers["content-type"].startswith("application/problem+json")
    assert tampered.json()["code"] == "CURSOR_TAMPERED"
    # 다른 질의(필터)에 같은 cursor를 쓰면 지문이 달라 거절된다.
    reused = client.get("/v1/ops/logs", params={"q": "y", "cursor": cursor})
    assert reused.status_code == 422
    assert reused.json()["code"] == "CURSOR_TAMPERED"
    garbage = client.get("/v1/ops/logs", params={"cursor": "not-a-cursor"})
    assert garbage.json()["code"] == "CURSOR_TAMPERED"


@pytest.mark.unit
def test_cursor_derived_from_cursor_signing_secret_survives_a_new_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_logs(monkeypatch, [_log_row()], has_more=True)
    secret = SecretStr("cursor-signing-secret-0000000000000000000000")
    cursor = (
        _client(_settings(cursor_signing_secret=secret))
        .get("/v1/ops/logs")
        .json()["meta"]["page"]["next_cursor"]
    )
    # 다른 프로세스(새 app)도 같은 파생 키로 검증한다 — 별도 env 없이 다중 worker에서 쓸 수 있다.
    again = _client(_settings(cursor_signing_secret=secret)).get(
        "/v1/ops/logs", params={"cursor": cursor}
    )
    assert again.status_code == 200, again.text
    other = _client(
        _settings(cursor_signing_secret=SecretStr("another-secret-000000000000000000000000000"))
    ).get("/v1/ops/logs", params={"cursor": cursor})
    assert other.json()["code"] == "CURSOR_TAMPERED"


@pytest.mark.unit
def test_logs_include_total_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_logs(monkeypatch, [], has_more=False)
    counted: list[dict[str, Any]] = []

    async def _count(_session: object, **kwargs: Any) -> int:
        counted.append(kwargs)
        return 17

    monkeypatch.setattr(router_mod, "count_ops_logs", _count)
    client = _client()
    assert client.get("/v1/ops/logs").json()["meta"]["page"]["total"] is None
    assert counted == []
    assert client.get("/v1/ops/logs", params={"include_total": "true"}).json()["meta"]["page"][
        "total"
    ] == 17


@pytest.mark.unit
def test_logs_run_source_is_not_available_yet() -> None:
    response = _client().get("/v1/ops/logs", params={"source": "run"})
    assert response.status_code == 501
    assert response.json()["code"] == "LOG_SOURCE_UNAVAILABLE"


@pytest.mark.unit
def test_scopes_bind_logs_token_to_log_paths_and_read_token_to_aggregates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_logs(monkeypatch, [], has_more=False)

    async def _agg(_session: object, **_kwargs: Any) -> list[OutboundAggregateRow]:
        return []

    monkeypatch.setattr(router_mod, "outbound_call_aggregates", _agg)
    client = _secured_client()
    assert client.get("/v1/ops/logs", headers=_service(_LOGS, "ops:logs")).status_code == 200
    denied = client.get("/v1/ops/logs", headers=_service(_READ, "ops:read"))
    assert denied.status_code == 403
    assert denied.json()["code"] == "OPS_SCOPE_FORBIDDEN"
    assert (
        client.get("/v1/ops/calls/outbound", headers=_service(_READ, "ops:read")).status_code
        == 200
    )
    # ops:logs token은 로그 경로 밖(집계·다른 ops 표면)을 읽지 못한다(경로 결박).
    assert (
        client.get("/v1/ops/calls/outbound", headers=_service(_LOGS, "ops:logs")).status_code
        == 403
    )
    assert client.get("/v1/ops/metrics", headers=_service(_LOGS, "ops:logs")).status_code == 403
    # 관리자 세션은 둘 다 갖는다.
    assert client.get("/v1/ops/logs", headers=_bff()).status_code == 200
    assert client.get("/v1/ops/calls/outbound", headers=_bff()).status_code == 200


@pytest.mark.unit
def test_outbound_aggregates_use_common_window_and_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _agg(_session: object, *, hours: int, until: datetime) -> list[OutboundAggregateRow]:
        assert hours == 6
        assert until.tzinfo is not None
        return [
            OutboundAggregateRow(
                target="kor-travel-geo",
                calls=40,
                errors=4,
                client_errors=1,
                p95_ms=812.5,
                last_call_at=_NOW,
                last_error_at=_NOW,
                last_error_status=None,
                last_error_class="httpx.ReadTimeout",
                last_error_operation="v2/reverse",
            )
        ]

    monkeypatch.setattr(router_mod, "outbound_call_aggregates", _agg)
    data = _client().get("/v1/ops/calls/outbound", params={"window_hours": 6}).json()["data"]
    assert (
        datetime.fromisoformat(data["window_to"]) - datetime.fromisoformat(data["window_from"])
    ).total_seconds() == 6 * 3600
    assert datetime.fromisoformat(data["targets"][0]["last_call_at"]) == _NOW
    assert data["targets"] == [
        {
            "target": "kor-travel-geo",
            "calls": 40,
            "errors": 4,
            "p95_ms": 812,
            "last_call_at": data["targets"][0]["last_call_at"],
            "quota": None,
            "quota_exhausted": False,
        }
    ]


@pytest.mark.unit
def test_call_detail_found_and_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _get(_session: object, call_id: str) -> OpsCallRow | None:
        return _call_row() if call_id == "c_" + "b" * 32 else None

    monkeypatch.setattr(router_mod, "get_call", _get)
    client = _client()
    found = client.get("/v1/ops/calls/c_" + "b" * 32)
    assert found.status_code == 200
    assert found.json()["data"]["target"] == "kor-travel-geo"
    missing = client.get("/v1/ops/calls/c_" + "c" * 32)
    assert missing.status_code == 404
    assert missing.json()["code"] == "CALL_NOT_FOUND"
    assert client.get("/v1/ops/calls/not-an-id").status_code == 422


def _timeline_rows(target: str = "kor-travel-geo") -> TimelineRows:
    return TimelineRows(
        requests=[
            OpsRequestRow(
                request_log_id="r_" + "d" * 32,
                request_id=_RID,
                at=_NOW,
                method="POST",
                route="/v1/admin/issues/{issue_id}/geocode",
                status=200,
                duration_ms=60,
                actor="admin",
                client=None,
                bytes_out=10,
                error_code=None,
            )
        ],
        calls=[_call_row(target)],
        logs=[_log_row(at=_NOW + timedelta(milliseconds=50))],
        actions=[
            OpsActionRow(
                id=7,
                action_id="9f9f9f9f-0000-4000-8000-000000000000",
                action="failure.ack",
                target_kind="failure",
                target_id="sig1",
                actor="admin",
                state="done",
                result="blocked",
                reason_code="FORBIDDEN",
                request_id=_RID,
                created_at=_NOW + timedelta(milliseconds=70),
            )
        ],
    )


def _peer_settings(**overrides: Any) -> ApiSettings:
    peer = {
        "app": "geo",
        "targets": ["kor-travel-geo"],
        "ops_base_url": "http://geo.internal:12501/v1/ops",
        "token_header": "X-Kor-Travel-Geo-Ops-Token",
        "token": "geo-ops-logs-token-0000000000000000000",
        "extra_headers": {"X-Kor-Travel-Geo-Ops-Scope": "ops:logs"},
    }
    return _settings(ops_timeline_peers=[peer], **overrides)


def _install_fake_peer(
    monkeypatch: pytest.MonkeyPatch, handler: Any
) -> list[httpx.Request]:
    """타임라인 peer 호출만 가짜 transport로 — 라우터가 쓰는 client 생성 지점을 감싼다."""
    seen: list[httpx.Request] = []
    real = router_mod.outbound_async_client

    def _recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        response: httpx.Response = handler(request)
        return response

    def _factory(**kwargs: Any) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(_recording), **kwargs)

    monkeypatch.setattr(router_mod, "outbound_async_client", _factory)
    return seen


@pytest.mark.unit
def test_timeline_merges_local_records_and_a_called_peer(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _rows(_session: object, request_id: str, *, actor: str | None) -> TimelineRows:
        assert (request_id, actor) == (_RID, None)
        return _timeline_rows()

    monkeypatch.setattr(router_mod, "timeline_rows", _rows)
    peer_item = {
        "at": (_NOW + timedelta(milliseconds=20)).isoformat(),
        "app": "spoofed",
        "kind": "request",
        "ref": "r_peer",
        "summary": "POST /v2/reverse → 200 Bearer abc.def",
        "level": "INFO",
    }
    seen = _install_fake_peer(
        monkeypatch,
        lambda _request: httpx.Response(200, json={"data": {"items": [peer_item]}, "meta": {}}),
    )
    response = _client(_peer_settings()).get(f"/v1/ops/timeline/{_RID}")
    assert response.status_code == 200, response.text
    body = response.json()
    kinds = [(item["app"], item["kind"]) for item in body["data"]["items"]]
    assert kinds == [
        ("map", "request"),
        ("map", "call"),
        ("geo", "request"),
        ("map", "log"),
        ("map", "action"),
    ]
    assert body["data"]["items"][0]["ref"] == _RID
    peer = body["data"]["items"][2]
    assert peer["ref"] == _RID
    assert peer["app"] == "geo"  # 설정이 정한 앱 이름 — peer 응답의 app은 믿지 않는다
    assert "abc.def" not in peer["summary"]
    assert {source["name"]: source["status"] for source in body["meta"]["sources"]} == {
        "map": "ok",
        "geo": "ok",
    }
    request = seen[0]
    assert str(request.url) == f"http://geo.internal:12501/v1/ops/timeline/{_RID}?local_only=true"
    assert request.headers["X-Kor-Travel-Geo-Ops-Token"] == "geo-ops-logs-token-0000000000000000000"
    assert request.headers["X-Kor-Travel-Geo-Ops-Scope"] == "ops:logs"
    assert request.headers["X-Request-ID"] == response.headers["x-request-id"]


@pytest.mark.unit
def test_timeline_local_only_and_uncalled_peer_do_not_call_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _rows(_session: object, request_id: str, *, actor: str | None) -> TimelineRows:
        return _timeline_rows(target="dagster")

    monkeypatch.setattr(router_mod, "timeline_rows", _rows)
    seen = _install_fake_peer(monkeypatch, lambda _request: httpx.Response(500))
    client = _client(_peer_settings())
    # 이 요청은 geo를 부르지 않았다 — 설정에 있어도 부르지 않는다.
    body = client.get(f"/v1/ops/timeline/{_RID}").json()
    assert [source["name"] for source in body["meta"]["sources"]] == ["map"]
    # local_only=true는 깊이 1의 끝 — 다른 앱을 부르지 않는다.
    monkeypatch.setattr(router_mod, "timeline_rows", lambda *_a, **_k: _async(_timeline_rows()))
    body = client.get(f"/v1/ops/timeline/{_RID}", params={"local_only": "true"}).json()
    assert [source["name"] for source in body["meta"]["sources"]] == ["map"]
    assert seen == []


async def _async(value: Any) -> Any:
    return value


@pytest.mark.unit
@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (lambda _r: httpx.Response(503), "UPSTREAM_STATUS"),
        (lambda _r: httpx.Response(200, content=b"not json"), "BAD_RESPONSE"),
        (
            lambda _r: httpx.Response(200, json={"data": {"request_id": "other", "items": []}}),
            "BAD_RESPONSE",
        ),
        (lambda r: (_ for _ in ()).throw(httpx.ConnectTimeout("t", request=r)), "TIMEOUT"),
        (lambda r: (_ for _ in ()).throw(httpx.ConnectError("x", request=r)), "UNREACHABLE"),
    ],
)
def test_timeline_peer_failure_is_a_source_status_not_an_error(
    monkeypatch: pytest.MonkeyPatch, handler: Any, reason: str
) -> None:
    monkeypatch.setattr(router_mod, "timeline_rows", lambda *_a, **_k: _async(_timeline_rows()))
    _install_fake_peer(monkeypatch, handler)
    response = _client(_peer_settings()).get(f"/v1/ops/timeline/{_RID}")
    assert response.status_code == 200
    sources = {source["name"]: source for source in response.json()["meta"]["sources"]}
    assert sources["geo"]["status"] == "unavailable"
    assert sources["geo"]["reason"] == reason
    assert len(response.json()["data"]["items"]) == 4


@pytest.mark.unit
def test_inbound_list_passes_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    async def _list(_session: object, **kwargs: Any) -> tuple[list[OpsRequestRow], bool]:
        calls.append(kwargs)
        return _timeline_rows().requests, False

    monkeypatch.setattr(router_mod, "list_inbound_requests", _list)
    body = _client().get(
        "/v1/ops/calls/inbound", params={"method": "post", "min_status": 400, "route": "issues"}
    ).json()
    assert calls[0]["method"] == "post"
    assert calls[0]["min_status"] == 400
    assert calls[0]["route"] == "issues"
    assert body["data"]["items"][0]["route"] == "/v1/admin/issues/{issue_id}/geocode"
    response = _secured_client().get(
        "/v1/ops/calls/inbound", headers=_service(_READ, "ops:read")
    )
    assert response.status_code == 200
    assert response.json()["data"]["items"][0]["actor"] is None


@pytest.mark.unit
def test_deprecated_system_logs_alias_keeps_the_old_shape_and_filters_request_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch_logs(monkeypatch, [_log_row()], has_more=False)
    client = _secured_client()
    for scope in ("ops:read", "ops:logs"):
        denied = client.get("/v1/ops/system-logs", headers=_service(_READ, scope))
        assert denied.status_code == 403
    assert not calls
    response = client.get(
        "/v1/ops/system-logs",
        params={"level": "error", "source": "providers.kma", "request_id": _RID},
        headers={**_service(_LOGS, "ops:logs"), "X-Request-ID": _RID},
    )
    assert response.status_code == 200, response.text
    assert calls[0]["exact_level"] == "ERROR"
    assert calls[0]["loggers"] == ["providers.kma", "kortravelmap.providers.kma"]
    assert calls[0]["request_id"] == _RID
    body = response.json()
    item = body["data"]["items"][0]
    assert item["level"] == "error"
    assert item["source"] == "providers.kma"
    assert item["created_at"]
    assert "actor" not in item
    assert item["detail"]["token"] == "[REDACTED]"
    assert "abcdef" not in item["message"]
    # PinVi가 보낸 요청 ID(ops token = 믿는 peer)를 그대로 쓴다 — PinVi의 meta provenance 검사.
    assert body["meta"]["request_id"] == _RID


@pytest.mark.unit
def test_deprecated_api_call_logs_alias_reads_request_log(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _list(_session: object, **kwargs: Any) -> tuple[list[OpsRequestRow], bool]:
        assert kwargs["route"] == "issues"
        return _timeline_rows().requests, False

    monkeypatch.setattr(router_mod, "list_inbound_requests", _list)
    item = _client().get("/v1/ops/api-call-logs", params={"path": "issues"}).json()["data"][
        "items"
    ][0]
    assert item["path"] == "/v1/admin/issues/{issue_id}/geocode"
    assert item["status_code"] == 200
    assert json.dumps(item)


def test_resources_bff_only_and_internal_dagster(monkeypatch: pytest.MonkeyPatch) -> None:
    from kortravelcommon.ops import resource_snapshot

    requests: list[str] = []

    async def fail_db(_engine: object) -> None:
        raise RuntimeError("private-db")

    async def upstream(_transport: object, request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(503, text="private-details")

    monkeypatch.setattr(resource_snapshot, "read_database", fail_db)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", upstream)
    monkeypatch.setenv("KT_OPS_PROMETHEUS_URL", "http://metrics.test")
    settings = _settings(
        admin_proxy_secret=SecretStr(_PROXY_SECRET),
        ops_read_token=SecretStr(_READ),
        ops_cancel_token=SecretStr(_CANCEL),
        ops_fixture_token=SecretStr(_FIXTURE),
        ops_logs_token=SecretStr(_LOGS),
        dagster_url="http://public.test",
        dagster_internal_graphql_url="http://internal.test/graphql",
        dagster_allowed_hosts=["public.test", "internal.test"],
    )
    assert "metrics.test" not in repr(settings)
    assert "ops_prometheus_url" not in settings.model_dump()
    client = _client(settings)
    path = "/v1/ops/resources"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=_service(_READ, "ops:read")).status_code == 403
    assert client.get(path + "?query=injected", headers=_bff()).status_code == 422
    assert not requests
    response = client.get(path, headers=_bff())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "private-" not in response.text
    assert ".test" not in response.text
    assert {s["name"] for s in response.json()["meta"]["sources"]} == {
        "dagster",
        "prometheus",
        "postgres",
    }
    assert "http://internal.test/graphql" in requests
    assert any(url.startswith("http://metrics.test/") for url in requests)
    assert len(requests) == 2


def test_registered_capabilities_follow_principal_without_ws(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock, MagicMock

    from kortravelmap.api.routers import ops_live

    connection = MagicMock()
    connection.execution_options = AsyncMock(return_value=connection)
    engine = MagicMock()
    engine.connect.return_value.__aenter__.return_value = connection
    monkeypatch.setattr("kortravelmap.api.db._get_engine", lambda: engine)
    monkeypatch.setattr(ops_live, "read_live_position", AsyncMock(return_value=("1", _RID)))
    client = _secured_client()
    path = "/v1/ops/capabilities"
    service = client.get(path, headers=_service(_READ, "ops:read"))
    admin = client.get(path, headers=_bff())
    assert service.status_code == admin.status_code == 200
    read = service.json()["data"]
    full = admin.json()["data"]
    assert read["capabilities"] == [
        "live", "dagster", "failures", "overview", "datasets", "calls", "work_items",
    ]
    assert full["capabilities"] == [
        "live", "dagster", "failures", "resources", "overview", "datasets", "calls", "logs",
        "work_items",
    ]
    assert not read["actions"]
    assert "dagster.run" in read["topics"]
    restricted = {"log.tail", "dagster.run_log"}
    assert restricted.isdisjoint(read["topics"])
    assert restricted.issubset(full["topics"])
    assert "action" not in full["topics"]
    assert full["actions"]
    for endpoint in (path, "/v1/ops/live/events"):
        assert client.get(endpoint, headers=_service(_LOGS, "ops:logs")).status_code == 403
        assert client.get(endpoint, headers=_service(_CANCEL, "ops:cancel")).status_code == 403


def test_audit_log_is_not_part_of_read_or_cancel_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    calls = _patch_logs(
        monkeypatch, [replace(_log_row(), source="audit", actor="admin")], has_more=False
    )
    client = _secured_client()
    path = "/v1/ops/logs?source=audit"
    for headers in (_service(_READ, "ops:read"), _service(_CANCEL, "ops:cancel")):
        assert client.get(path, headers=headers).status_code == 403
    assert not calls
    # 관리자는 모든 계정의 동작 기록을 읽는다. 서비스 토큰은 자기 것만이라 받을 행이 없다.
    for headers, owner in ((_bff(), None), (_service(_LOGS, "ops:logs"), OPS_ACTOR)):
        assert client.get(path, headers=headers).status_code == 200
        assert (calls[-1]["source"], calls[-1]["actor"]) == ("audit", owner)


def test_operator_log_rows_hide_other_account_names(monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    row = replace(_log_row(), actor="admin", detail={"requested_by": "admin", "status": "x"})
    _patch_logs(monkeypatch, [row], has_more=False)
    client = _secured_client()
    for headers, shown in (
        (_bff(), "admin"),
        ({**_bff(), ADMIN_ACTOR_HEADER: "second", ADMIN_ROLES_HEADER: "operator"}, None),
    ):
        for path in ("/v1/ops/logs", "/v1/ops/system-logs"):
            item = client.get(path, headers=headers).json()["data"]["items"][0]
            assert item["detail"] == {"requested_by": shown, "status": "x"}
            assert item.get("actor") == (shown if path.endswith("/logs") else None)
