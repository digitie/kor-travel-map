"""관리자 기준 역할(viewer ⊂ operator ⊂ admin) 가드 — 공용 ADR-024 / AC-10~15.

BFF가 넘긴 ``X-Kor-Travel-Map-Roles``를 ``require_admin_frontend``·``require_ops_operator``가
route 등급과 대조하는지, production에서 헤더가 없거나 틀리면 fail-closed인지, ops 동작이 역할로
좁혀지는지, ``/v1/admin/me``가 actor와 역할을 돌려주는지 확인한다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from kortravelcommon.external_keys.store import IssuedKey, PublicApiKeyRecord
from pydantic import SecretStr

from kortravelmap.api.admin_roles import (
    ADMIN_ROLES_HEADER,
    ADMIN_SESSION_ROLES_ENV,
    ALL_ROLES,
    required_route_role,
    resolve_request_roles,
)
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import (
    ADMIN_ACTOR_HEADER,
    ADMIN_PROXY_SECRET_HEADER,
    require_admin_destructive_enabled,
)
from kortravelmap.api.db import get_session
from kortravelmap.api.ops_actions import ACTION_SPECS, ActionPrincipal, role_problem
from kortravelmap.api.route_policy import RoutePolicyError, assert_route_policy_wiring
from kortravelmap.api.settings import ApiSettings

PROXY_SECRET = "proxy-secret"


def _settings(**overrides: Any) -> ApiSettings:
    values: dict[str, Any] = {
        "admin_feature_create_token_sha256": None,
        "admin_proxy_secret": SecretStr(PROXY_SECRET),
        "ops_cancel_token": None,
        "ops_fixture_token": None,
        "ops_read_token": None,
        "public_api_key_required": False,
        "service_token": None,
        "vworld_api_key": None,
    }
    values.update(overrides)
    return ApiSettings(_env_file=None, **values)


class _FakeSession:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _client(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> TestClient:
    from kortravelmap.api.routers import admin_auth

    now = datetime(2026, 12, 17, tzinfo=UTC)
    row = PublicApiKeyRecord(
        id="pak_1",
        label="시험",
        key_hint="abcdef",
        state="active",
        scopes=("public:read",),
        created_at=now,
        created_by="admin",
        expires_at=None,
        revoked_at=None,
        revoked_by=None,
        per_minute=None,
        per_day=None,
        sites=None,
    )

    async def _list_keys(*_args: object, **_kwargs: object) -> list[PublicApiKeyRecord]:
        return [row]

    async def _create_key(*_args: object, **_kwargs: object) -> IssuedKey:
        return IssuedKey("A" * 32, row)

    async def _list_events(*_args: object, **_kwargs: object) -> list[Any]:
        return []

    monkeypatch.setattr(admin_auth, "list_public_api_keys", _list_keys)
    monkeypatch.setattr(admin_auth, "issue_public_api_key", _create_key)
    monkeypatch.setattr(admin_auth, "list_admin_auth_events", _list_events)

    app = create_app(_settings(**overrides))

    async def _session() -> AsyncIterator[_FakeSession]:
        yield _FakeSession()

    app.dependency_overrides[get_session] = _session
    return TestClient(app, client=("127.0.0.1", 50000))


def _bff(roles: str | None) -> dict[str, str]:
    headers = {ADMIN_ACTOR_HEADER: "admin", ADMIN_PROXY_SECRET_HEADER: PROXY_SECRET}
    if roles is not None:
        headers[ADMIN_ROLES_HEADER] = roles
    return headers


def _request(settings: ApiSettings, headers: dict[str, str]) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=settings)),
        headers=headers,
    )


@pytest.mark.unit
def test_header_and_env_names_follow_common_contract() -> None:
    assert ADMIN_ROLES_HEADER == "X-Kor-Travel-Map-Roles"
    assert ADMIN_SESSION_ROLES_ENV == "KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/v1/admin/features", "viewer"),
        ("HEAD", "/v1/admin/features", "viewer"),
        ("POST", "/v1/admin/features", "operator"),
        ("DELETE", "/v1/admin/files/{file_id}", "operator"),
        ("POST", "/v1/admin/public-api-keys", "admin"),
        ("post", "/v1/admin/public-api-keys/{public_api_key_id}/revoke", "admin"),
        ("PATCH", "/v1/admin/public-api-keys/{public_api_key_id}", "admin"),
        ("GET", "/v1/admin/public-api-keys", "viewer"),
        ("GET", "/v1/admin/public-api-keys/{public_api_key_id}/usage", "viewer"),
        ("GET", "/v1/admin/auth-events", "admin"),
        ("POST", "/v1/admin/auth-events", "viewer"),
        ("GET", "/v1/admin/settings", "viewer"),
        ("PATCH", "/v1/admin/settings", "admin"),
        ("POST", None, "operator"),
    ],
)
def test_required_route_role(method: str, path: str | None, expected: str) -> None:
    assert required_route_role(method, path) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("viewer", {"viewer"}),
        ("Operator", {"viewer", "operator"}),
        ("viewer, admin", {"viewer", "operator", "admin"}),
    ],
)
def test_roles_header_expands_hierarchy(raw: str, expected: set[str]) -> None:
    settings = _settings()
    assert resolve_request_roles(_request(settings, {ADMIN_ROLES_HEADER: raw}), settings) == (
        frozenset(expected)
    )


@pytest.mark.unit
def test_missing_header_is_single_admin_only_outside_production() -> None:
    dev = _settings()
    assert resolve_request_roles(_request(dev, {}), dev) == ALL_ROLES
    production = ApiSettings.model_construct(profile="production")
    with pytest.raises(HTTPException) as exc:
        resolve_request_roles(_request(production, {}), production)
    assert exc.value.status_code == 403


@pytest.mark.unit
@pytest.mark.parametrize("raw", ["root", "viewer,root", "", ",", "x" * 200, "관리자"])
def test_invalid_header_is_rejected_even_in_development(raw: str) -> None:
    settings = _settings()
    with pytest.raises(HTTPException) as exc:
        resolve_request_roles(_request(settings, {ADMIN_ROLES_HEADER: raw}), settings)
    assert exc.value.status_code == 403


@pytest.mark.unit
@pytest.mark.parametrize(
    ("template", "concrete", "expected"),
    [
        ("/admin/auth-events", "/v1/admin/auth-events", "/v1/admin/auth-events"),
        (
            "/admin/public-api-keys/{public_api_key_id}/revoke",
            "/v1/admin/public-api-keys/pak_1/revoke",
            "/v1/admin/public-api-keys/{public_api_key_id}/revoke",
        ),
        ("/v1/admin/me", "/v1/admin/me", "/v1/admin/me"),
        ("/runs/{run_id:path}", "/v1/ops/runs/a/b", "/runs/{run_id:path}"),
    ],
)
def test_route_path_restores_include_prefix(template: str, concrete: str, expected: str) -> None:
    from kortravelmap.api.auth import _route_path

    request = SimpleNamespace(scope={"route": SimpleNamespace(path=template), "path": concrete})
    assert _route_path(request) == expected


@pytest.mark.unit
def test_route_path_ignores_reverse_proxy_root_path() -> None:
    from kortravelmap.api.auth import _route_path

    request = SimpleNamespace(
        scope={
            "route": SimpleNamespace(path="/admin/public-api-keys"),
            "path": "/api/v1/admin/public-api-keys",
            "root_path": "/api",
        }
    )
    assert _route_path(request) == "/v1/admin/public-api-keys"


@pytest.mark.unit
def test_identity_only_proxy_resolution_never_raises_on_roles() -> None:
    # request-id 신뢰 판정(가장 바깥 middleware)·public key 우회는 역할과 무관하다 — 틀린 역할
    # 헤더가 거기서 HTTPException(→ 500)이 되면 안 된다.
    from kortravelmap.api.auth import resolve_admin_proxy_context

    settings = _settings()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=settings)),
        client=SimpleNamespace(host="127.0.0.1"),
        headers={**_bff("nonsense")},
        method="POST",
        scope={"path": "/v1/admin/public-api-keys"},
    )
    context = resolve_admin_proxy_context(request, settings)
    assert context is not None
    assert context.roles == frozenset()
    with pytest.raises(HTTPException):
        resolve_admin_proxy_context(request, settings, authorize_roles=True)


@pytest.mark.unit
def test_admin_me_returns_actor_and_ordered_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch)
    response = client.get("/v1/admin/me", headers=_bff("operator"))
    assert response.status_code == 200
    assert response.json()["data"] == {"actor": "admin", "roles": ["viewer", "operator"]}
    legacy = client.get("/v1/admin/me", headers=_bff(None))
    assert legacy.json()["data"]["roles"] == ["viewer", "operator", "admin"]


@pytest.mark.unit
def test_public_api_key_write_and_auth_event_read_need_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(monkeypatch)
    assert client.get("/v1/admin/public-api-keys", headers=_bff("viewer")).status_code == 200
    issue = {"label": "시험", "per_minute": None, "per_day": None}
    for roles in ("viewer", "operator"):
        denied = client.post("/v1/admin/public-api-keys", json=issue, headers=_bff(roles))
        assert denied.status_code == 403
        edited = client.patch(
            "/v1/admin/public-api-keys/pak_1", json={"per_day": 10}, headers=_bff(roles)
        )
        assert edited.status_code == 403
        assert client.get("/v1/admin/auth-events", headers=_bff(roles)).status_code == 403
    created = client.post("/v1/admin/public-api-keys", json=issue, headers=_bff("admin"))
    assert created.status_code == 200, created.text
    assert created.headers["cache-control"] == "no-store"
    assert client.get("/v1/admin/auth-events", headers=_bff("admin")).status_code == 200


@pytest.mark.unit
def test_viewer_cannot_run_ops_mutation_but_can_read(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch)
    response = client.post("/v1/ops/actions", json={}, headers=_bff("viewer"))
    assert response.status_code == 403
    invalid = client.get("/v1/admin/me", headers=_bff("superuser"))
    assert invalid.status_code == 403


@pytest.mark.unit
def test_destructive_guard_requires_admin_role() -> None:
    settings = _settings(admin_destructive_enabled=True)

    def request(roles: frozenset[str] | None) -> Any:
        state = SimpleNamespace() if roles is None else SimpleNamespace(admin_roles=roles)
        return SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(settings=settings)), state=state
        )

    with pytest.raises(HTTPException) as exc:
        require_admin_destructive_enabled(request(frozenset({"viewer", "operator"})))
    assert exc.value.status_code == 403
    require_admin_destructive_enabled(request(ALL_ROLES))
    # 역할을 판정하지 않은 요청: 개발은 기존 kill-switch만, production은 거부(fail-closed).
    require_admin_destructive_enabled(request(None))
    production = ApiSettings.model_construct(profile="production", admin_destructive_enabled=True)
    unjudged = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=production)), state=SimpleNamespace()
    )
    with pytest.raises(HTTPException) as exc:
        require_admin_destructive_enabled(unjudged)
    assert exc.value.status_code == 403


@pytest.mark.unit
def test_operator_gets_403_on_real_destructive_route(monkeypatch: pytest.MonkeyPatch) -> None:
    # include 의존성(require_admin_frontend)이 route 의존성(파괴적 guard)보다 먼저 역할을 둔다.
    client = _client(monkeypatch, admin_destructive_enabled=True)
    for roles in ("viewer", "operator"):
        response = client.post(
            "/v1/admin/files/1/purge",
            json={},
            headers={**_bff(roles), "Idempotency-Key": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
        )
        assert response.status_code == 403
        assert response.json()["code"] == "ADMIN_ROLE_FORBIDDEN"


@pytest.mark.unit
def test_ops_actions_follow_role_tiers() -> None:
    cancel = ACTION_SPECS["run.cancel"]
    terminate = ACTION_SPECS["run.force_terminate"]
    viewer = ActionPrincipal("admin", True, True, roles=frozenset({"viewer"}))
    operator = ActionPrincipal("admin", True, True, roles=frozenset({"viewer", "operator"}))
    admin = ActionPrincipal("admin", True, True, roles=ALL_ROLES)
    assert not viewer.access.actions
    assert role_problem(cancel, viewer) == "FORBIDDEN"
    assert role_problem(cancel, operator) is None
    assert role_problem(terminate, operator) == "FORBIDDEN"
    assert role_problem(terminate, admin) is None
    killed = ActionPrincipal("admin", True, False, roles=ALL_ROLES)
    assert role_problem(terminate, killed) == "DESTRUCTIVE_DISABLED"


@pytest.mark.unit
def test_stale_role_override_fails_route_policy_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    from kortravelmap.api import route_policy

    app = create_app(_settings())
    monkeypatch.setattr(
        route_policy,
        "ADMIN_ROLE_OVERRIDES",
        {("DELETE", "/v1/admin/public-api-keys"): "admin"},
    )
    with pytest.raises(RoutePolicyError, match="ADMIN_ROLE_OVERRIDES"):
        assert_route_policy_wiring(app)


@pytest.mark.unit
def test_database_check(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch)
    path = "/v1/admin/api-checks/"
    calls = []

    async def scalar(_session: object, statement: object) -> int:
        calls.append(str(statement))
        if len(calls) > 1:
            raise RuntimeError("private connection details")
        return 1

    monkeypatch.setattr(_FakeSession, "scalar", scalar, raising=False)
    assert client.post(path + "database", headers=_bff("operator")).status_code == 403
    assert client.post(path + "Database", headers=_bff("admin")).status_code == 404
    assert not calls
    result = client.post(path + "database", headers=_bff("admin")).json()
    assert calls == ["SELECT 1"]
    failed = client.post(path + "database", headers=_bff("admin")).json()
    assert failed == {"id": "database", "status": "failed", "elapsed_ms": failed["elapsed_ms"]}
    assert result == {"id": "database", "status": "ok", "elapsed_ms": result["elapsed_ms"]}
    assert result["elapsed_ms"] >= 0


@pytest.mark.unit
def test_database_check_response_schema() -> None:
    from kortravelmap.api.routers import admin_auth

    app = FastAPI()
    app.include_router(admin_auth.router)
    spec = app.openapi()
    response = spec["paths"]["/admin/api-checks/{check_id}"]["post"]["responses"]["200"]
    assert response["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/CheckResult"
    }
    schema = spec["components"]["schemas"]["CheckResult"]
    assert schema["required"] == ["id", "status", "elapsed_ms"]
    assert schema["properties"]["status"]["enum"] == ["ok", "failed", "timeout", "unconfigured"]
