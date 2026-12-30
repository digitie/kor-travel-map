"""접근 키: 외부 키는 공개 읽기만 하고, 서버 키는 정해진 권한만 한다."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from _public_key_fakes import public_api_keys_of, use_public_api_keys
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from kortravelcommon.external_keys.store import (
    PublicApiKeyChange,
    PublicApiKeyNotEditable,
    PublicApiKeyRecord,
    UsageRow,
)
from kortravelcommon.testing.api_callers import MOUNT, assert_external_key_stays_outside
from pydantic import SecretStr, ValidationError
from starlette.requests import Request

from kortravelmap.api import auth, domain_command_service
from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_session
from kortravelmap.api.route_policy import RoutePolicy, build_route_policy_matrix
from kortravelmap.api.routers import admin_auth
from kortravelmap.api.settings import (
    _CACHE_TARGET_SERVICE_ROLE_SCOPES,
    _NEXT_FIELD,
    _ROTATING_DIGESTS,
    _ROTATING_TOKENS,
    ApiSettings,
    inbound_service_keys,
)

pytestmark = pytest.mark.unit

ISSUED = "issued-public-key-0123456789abcdef"
_SCOPED = {
    "pinvi_enrichment_token_sha256": (
        "pinvi:enrichment:write",
        auth.require_pinvi_enrichment_service_principal,
    ),
    "pinvi_ai_research_token_sha256": (
        "pinvi:ai-research:submit",
        auth.require_pinvi_ai_research_service_principal,
    ),
    "pinvi_admin_features_read_token_sha256": (
        "pinvi:admin-features:read",
        auth.require_pinvi_admin_features_read_service_principal,
    ),
    "pinvi_curation_snapshot_token_sha256": (
        "pinvi:curation-snapshot:read",
        auth.require_curation_snapshot_service_principal,
    ),
    "pinvi_curation_cutover_mapping_token_sha256": (
        "pinvi:curation-cutover:read",
        auth.require_curation_cutover_service_principal,
    ),
    "feature_request_token_sha256": (
        "feature-request:submit",
        auth.require_feature_request_service_principal,
    ),
    "feature_reference_reconciliation_read_token_sha256": (
        "feature-reference-reconciliation:read",
        auth.require_feature_reference_reconciliation_read_service_principal,
    ),
    "feature_reference_reconciliation_ack_token_sha256": (
        "feature-reference-reconciliation:ack",
        auth.require_feature_reference_reconciliation_ack_service_principal,
    ),
}
_CACHE_TARGET = "cache_target_service_principals"


def _token(field: str, *, following: bool = False) -> str:
    return f"{'next' if following else 'current'}-0123456789abcdef-{field}"


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _settings(*, rotating: bool = False, **overrides: Any) -> ApiSettings:
    """받을 수 있는 키를 모두 설정한 운영 설정."""

    values: dict[str, Any] = {
        "profile": "production",
        "admin_proxy_secret": "admin-proxy-secret-0123456789abcdef",
        "admin_feature_create_token_sha256": _sha("manual-feature-create"),
        "cursor_signing_secret": "cursor-signing-secret-0123456789abcdef",
        "metrics_token": "metrics-token-0123456789abcdef-0123",
        "public_api_key_required": True,
        "debug_routes_enabled": False,
        "vworld_api_key": None,
        _CACHE_TARGET: [
            {
                "principal_id": f"pinvi-{role}",
                "consumer_id": "pinvi",
                "token_sha256": _sha(_token(_CACHE_TARGET + suffix)),
                "next_token_sha256": (
                    _sha(_token(_CACHE_TARGET + suffix, following=True)) if rotating else None
                ),
                "scopes": sorted(scopes),
                "external_systems": ["pinvi"],
            }
            # 역할 네 개가 모두 있어야 기동한다. 시험에는 consumer의 키를 쓴다.
            for role, scopes in _CACHE_TARGET_SERVICE_ROLE_SCOPES.items()
            for suffix in ["" if role == "consumer" else f"-{role}"]
        ],
    }
    for field in _ROTATING_TOKENS:
        values[field] = _token(field)
    for field in _ROTATING_DIGESTS:
        values[field] = _sha(_token(field))
    if rotating:
        for field in _ROTATING_TOKENS:
            values[field + _NEXT_FIELD] = _token(field, following=True)
        for field in _ROTATING_DIGESTS:
            values[field + _NEXT_FIELD] = _sha(_token(field, following=True))
    values.update(overrides)
    return ApiSettings(_env_file=None, **values)


def _app(settings: ApiSettings) -> FastAPI:
    app = create_app(settings)

    async def _session() -> AsyncIterator[Any]:
        yield object()

    app.dependency_overrides[get_session] = _session
    return app


def _request(app: FastAPI, *headers: tuple[str, str]) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/v1/ops/datasets",
            "query_string": b"",
            "client": ("198.51.100.10", 50000),
            "headers": [(name.lower().encode(), value.encode()) for name, value in headers],
            "app": app,
        }
    )


# ── 외부 키 ──────────────────────────────────────────────────────────────────


def test_external_key_cannot_enter_internal_routes() -> None:
    app = _app(_settings())
    use_public_api_keys(app, ISSUED)
    opened = {RoutePolicy.PUBLIC_KEYED, RoutePolicy.PUBLIC_UNAUTHENTICATED}
    policies = {row.path: row.policy for row in build_route_policy_matrix(app)}
    client = TestClient(app, raise_server_exceptions=False)
    calls = assert_external_key_stays_outside(
        client,
        app,
        ISSUED,
        public=lambda method, path: method != MOUNT and policies.get(path) in opened,
        carriers=[
            auth.PUBLIC_API_KEY_HEADER,
            auth.LEGACY_PUBLIC_API_KEY_HEADER,
            auth.SERVICE_TOKEN_HEADER,
            auth.OPS_TOKEN_HEADER,
            auth.ADMIN_PROXY_SECRET_HEADER,
            auth.ADMIN_FEATURE_CREATE_TOKEN_HEADER,
        ],
        queries=["key", "ticket"],
    )
    internal = [row for row in build_route_policy_matrix(app) if row.policy not in opened]
    assert calls >= len(internal) * 9
    # 대조군: 같은 키로 공개 읽기는 된다.
    ok = client.get("/v1/categories", headers={auth.PUBLIC_API_KEY_HEADER: ISSUED})
    assert ok.status_code == 200, ok.text


@pytest.mark.parametrize(
    ("values", "query", "missing"),
    [
        ([], False, True),
        ([""], False, True),
        (["  "], False, True),
        ([""], True, True),
        (["unknown-key"], False, False),
        (["unknown-key"], True, False),
    ],
)
def test_public_key_preserves_map_unauthorized_problem(
    values: list[str], query: bool, missing: bool
) -> None:
    app = _app(_settings())
    use_public_api_keys(app, ISSUED)
    response = TestClient(app).get(
        "/v1/categories",
        headers=[] if query else [(auth.PUBLIC_API_KEY_HEADER, value) for value in values],
        params={"key": values[0]} if query else {},
    )
    message = (
        "X-KTM-API-Key 헤더 또는 브라우저용 공개 API 키가 필요합니다."
        if missing
        else "Map 공개 API 키가 유효하지 않습니다."
    )
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert "retry-after" not in response.headers
    assert response.json() == {
        "type": "https://kor-travel-map/errors/unauthorized",
        "title": message,
        "status": 401,
        "detail": message,
        "code": "UNAUTHORIZED",
        "request_id": response.headers["x-request-id"],
        "errors": [],
    }


def test_explicit_read_templates_only_even_with_an_issued_browser_key() -> None:
    app = _app(_settings())
    site = "https://maps.example"
    use_public_api_keys(app, ISSUED, sites=[site])
    route = "/v1/features/{feature_id}"
    for method, template, prefix, allowed in (
        ("GET", route, "", True),
        ("HEAD", route, "", True),
        ("POST", route, "", False),
        ("GET", route, "/other", False),
        ("GET", "/v1/features/{feature_id}/private", "", False),
        ("GET", "/v1/service/other", "", False),
    ):
        request = _request(app, ("Origin", site))
        request.scope.update(
            method=method,
            route=APIRoute(template, lambda: None),
            path="/v1/features/12",
            root_path=prefix,
            query_string=f"key={ISSUED}".encode(),
        )
        if allowed:
            asyncio.run(auth.require_public_api_key(request))
        else:
            with pytest.raises(HTTPException) as exc:
                asyncio.run(auth.require_public_api_key(request))
            assert exc.value.status_code == 403


def test_browser_key_requires_its_site_and_never_substitutes_for_internal_auth() -> None:
    app = _app(_settings())
    site = "https://maps.example"
    use_public_api_keys(app, ISSUED, sites=[site], per_minute=3)
    client = TestClient(app)
    path = "/v1/categories"
    query = {"key": ISSUED}
    origin = {"Origin": site}
    for headers in (
        {},
        {"Origin": "null"},
        {"Origin": site + ".invalid", "Referer": site + "/"},
        {"Origin": site + "/view", "Referer": site + "/"},
        {"Origin": site + "?page=1"},
        {"Origin": site + "\\extra"},
        {"Referer": site + "\\extra"},
        {"Referer": site + "/view#fragment"},
        {"Referer": site + "@other.example/page"},
        {"Referer": site + ":8080/map"},
    ):
        denied = client.get(path, params=query, headers=headers)
        assert denied.status_code == 403
        assert denied.json()["code"] == "API_KEY_SITE_FORBIDDEN"
        assert ISSUED not in denied.text
    for internal in (
        auth.ADMIN_ACTOR_HEADER,
        auth.ADMIN_PROXY_SECRET_HEADER,
        auth.OPS_TOKEN_HEADER,
        auth.SERVICE_TOKEN_HEADER,
        "Authorization",
    ):
        assert (
            client.get(path, params=query, headers={**origin, internal: "invalid"}).status_code
            == 403
        )
    assert client.get(path, headers={auth.PUBLIC_API_KEY_HEADER: ISSUED}).status_code == 403
    assert client.get(path, headers={auth.LEGACY_PUBLIC_API_KEY_HEADER: ISSUED}).status_code == 403
    allowed = client.get(path, params=query, headers=origin)
    assert allowed.status_code == 200
    assert allowed.headers["referrer-policy"] == "no-referrer"
    assert "no-store" in allowed.headers["cache-control"]
    assert ISSUED not in allowed.text
    assert (
        client.get(path, params=query, headers={"Referer": site + "/page?id=3"}).status_code == 200
    )
    assert (
        client.get(path, headers={**origin, auth.PUBLIC_API_KEY_HEADER: ISSUED}).status_code == 200
    )
    assert client.get(path, params=query, headers=origin).status_code == 429


def test_both_header_names_accept_server_keys_but_addresses_never_do() -> None:
    app = _app(_settings())
    client = TestClient(app)
    path = "/v1/categories"
    for sites in (None, []):
        use_public_api_keys(app, ISSUED, sites=sites)
        refused = client.get(
            path, params={"key": ISSUED}, headers={"Origin": "https://maps.example"}
        )
        assert refused.status_code == 403
        assert refused.json()["code"] == "API_KEY_QUERY_FORBIDDEN"
        for name in ("X-KTM-API-Key", "X-Kor-Travel-Map-Api-Key"):
            assert client.get(path, headers={name: ISSUED}).status_code == 200


def test_browser_key_mixed_and_repeated_values_fail_before_charging() -> None:
    app = _app(_settings())
    origin = ("Origin", "https://maps.example")
    use_public_api_keys(app, ISSUED, sites=[origin[1]], per_minute=1)
    client = TestClient(app)
    primary = ("X-KTM-API-Key", ISSUED)
    alias = ("X-Kor-Travel-Map-Api-Key", ISSUED)
    path = "/v1/categories"
    for headers, values in (
        ([primary, alias], []),
        ([alias, alias], []),
        ([primary], [""]),
        ([alias], [ISSUED]),
        ([(primary[0], "")], [ISSUED]),
        ([], [ISSUED, ISSUED]),
        ([], ["", ISSUED]),
        ([], [ISSUED + "," + ISSUED]),
    ):
        response = client.get(path, headers=[origin, *headers], params=[("key", v) for v in values])
        assert response.status_code == 401
        assert response.json()["code"] == "API_KEY_INVALID"
        assert ISSUED not in response.text
    denied = client.get(path, headers=[origin, origin], params={"key": ISSUED})
    assert denied.status_code == 403
    assert client.get(path, headers=[origin], params={"key": ISSUED}).status_code == 200


@pytest.mark.parametrize("values", [(ISSUED, ISSUED), (ISSUED, "other"), ("", " ")])
def test_duplicate_public_key_headers_stay_rejected(values: tuple[str, str]) -> None:
    app = _app(_settings())
    use_public_api_keys(app, ISSUED, per_minute=1)
    client = TestClient(app)
    rejected = client.get(
        "/v1/categories",
        headers=[(auth.PUBLIC_API_KEY_HEADER, value) for value in values],
        params={"key": ISSUED},
    )
    assert rejected.status_code == 401
    assert rejected.json()["code"] == "API_KEY_INVALID"
    assert ISSUED not in rejected.text
    # 거절한 요청은 승인 한도를 차감하지 않는다.
    allowed = client.get("/v1/categories", headers={auth.PUBLIC_API_KEY_HEADER: ISSUED})
    assert allowed.status_code == 200


@pytest.mark.parametrize(
    ("conditions", "status", "code", "retry"),
    [
        ({"expires_at": datetime(2020, 1, 1, tzinfo=UTC)}, 401, "API_KEY_EXPIRED", False),
        ({"per_minute": 1}, 429, "RATE_LIMITED", True),
        ({"sites": ["https://example.com"]}, 403, "API_KEY_SITE_FORBIDDEN", False),
    ],
)
def test_key_conditions_answer_in_the_map_error_shape(
    conditions: dict[str, Any], status: int, code: str, retry: bool
) -> None:
    app = _app(_settings())
    use_public_api_keys(app, ISSUED, **conditions)
    client = TestClient(app)
    headers = {auth.PUBLIC_API_KEY_HEADER: ISSUED}
    answers = [client.get("/v1/categories", headers=headers) for _ in range(2)]
    if retry:
        assert answers[0].status_code == 200
    last = answers[-1]
    assert last.status_code == status, last.text
    assert last.headers["content-type"].startswith("application/problem+json")
    assert last.json()["code"] == code
    assert ISSUED not in last.text
    assert ("retry-after" in last.headers) is retry


def test_unread_key_list_is_503_but_server_key_still_reads() -> None:
    client = TestClient(_app(_settings()))
    refused = client.get("/v1/categories", headers={auth.PUBLIC_API_KEY_HEADER: ISSUED})
    assert refused.status_code == 503
    assert refused.json()["code"] == "API_KEY_UNAVAILABLE"
    assert int(refused.headers["retry-after"]) > 0
    served = client.get(
        "/v1/categories", headers={auth.SERVICE_TOKEN_HEADER: _token("service_token")}
    )
    assert served.status_code == 200


def test_server_key_value_is_never_an_external_key() -> None:
    settings = _settings(rotating=True)
    reserved = [
        _token("service_token", following=True),
        _token("ops_read_token"),
        _token("pinvi_ai_research_token_sha256"),
        "metrics-token-0123456789abcdef-0123",
    ]
    keys = public_api_keys_of(*reserved, ISSUED, server_keys=inbound_service_keys(settings))
    assert [keys.recognizes(value) for value in (*reserved, ISSUED)] == [False] * 4 + [True]


# ── 서버 키 ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("following", [False, True], ids=["current", "next"])
@pytest.mark.parametrize("wanted", list(_SCOPED))
async def test_scoped_key_opens_only_its_own_scope(wanted: str, following: bool) -> None:
    app = _app(_settings(rotating=True))
    scope, dependency = _SCOPED[wanted]
    for field in (*_ROTATING_TOKENS, *_ROTATING_DIGESTS, _CACHE_TARGET):
        request = _request(
            app, (auth.SERVICE_TOKEN_HEADER, _token(field, following=following))
        )
        if field == wanted:
            context = await dependency(request)
            assert context.principal_id
            assert request.state.caller.scopes == {scope}
            assert request.state.caller.slot == ("next" if following else "current")
            continue
        with pytest.raises(HTTPException) as refused:
            await dependency(request)
        assert refused.value.status_code == 403, field
        assert refused.value.detail["code"].endswith("_SERVICE_SCOPE_FORBIDDEN")


async def test_scoped_key_refuses_unknown_missing_and_repeated_headers() -> None:
    app = _app(_settings())
    token = _token("pinvi_ai_research_token_sha256")
    for headers, code in (
        ((), "PINVI_AI_RESEARCH_SERVICE_TOKEN_REQUIRED"),
        (((auth.SERVICE_TOKEN_HEADER, "unknown"),), "PINVI_AI_RESEARCH_SERVICE_TOKEN_INVALID"),
        (((auth.SERVICE_TOKEN_HEADER, token),) * 2, "PINVI_AI_RESEARCH_SERVICE_TOKEN_INVALID"),
    ):
        with pytest.raises(HTTPException) as refused:
            await auth.require_pinvi_ai_research_service_principal(_request(app, *headers))
        assert (refused.value.status_code, refused.value.detail["code"]) == (401, code)


@pytest.mark.parametrize("following", [False, True], ids=["current", "next"])
def test_ops_and_cache_target_keys_rotate_without_changing_scope(following: bool) -> None:
    app = _app(_settings(rotating=True))
    client = TestClient(app, raise_server_exceptions=False)
    logs = _token("ops_logs_token", following=following)
    denied = client.get(
        "/v1/ops/datasets",
        headers={auth.OPS_TOKEN_HEADER: logs, auth.OPS_SCOPE_HEADER: "ops:logs"},
    )
    assert (denied.status_code, denied.json()["code"]) == (403, "OPS_SCOPE_FORBIDDEN")
    context = auth.require_ops_operator(
        _request(
            app, (auth.OPS_TOKEN_HEADER, _token("ops_read_token", following=following))
        ),
        scope="ops:read",
    )
    assert (context.actor, context.scopes) == (auth.OPS_ACTOR, frozenset({"ops:read"}))


@pytest.mark.parametrize("following", [False, True], ids=["current", "next"])
async def test_cache_target_binding_follows_the_principal(following: bool) -> None:
    app = _app(_settings(rotating=True))
    context = await auth.require_cache_target_service_principal(
        _request(app, (auth.SERVICE_TOKEN_HEADER, _token(_CACHE_TARGET, following=following)))
    )
    assert (context.principal_id, context.consumer_id) == ("pinvi-consumer", "pinvi")
    assert context.external_systems == {"pinvi"}


def test_metrics_show_key_names_but_never_values() -> None:
    app = _app(_settings(rotating=True))
    use_public_api_keys(app, ISSUED)
    client = TestClient(app)
    client.get(
        "/v1/categories",
        headers={auth.SERVICE_TOKEN_HEADER: _token("service_token", following=True)},
    )
    client.get("/v1/categories", headers={auth.PUBLIC_API_KEY_HEADER: ISSUED})
    body = client.get(
        "/metrics", headers={"Authorization": "Bearer metrics-token-0123456789abcdef-0123"}
    ).text
    assert 'kor_travel_map_service_token_requests_total{key="service",slot="next"} 1' in body
    assert 'kor_travel_map_public_api_key_checks_total{result="accepted"} 1' in body
    assert "kor_travel_map_http_requests_total" in body
    assert "0123456789abcdef" not in body


# ── 설정 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("field", [*_ROTATING_TOKENS, *_ROTATING_DIGESTS])
def test_next_key_is_read_from_its_own_environment_name(
    monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    value = _token(field, following=True)
    if field in _ROTATING_DIGESTS:
        value = _sha(value)
    monkeypatch.setenv(f"KOR_TRAVEL_MAP_API_{field.upper()}_NEXT", value)
    found = getattr(_settings(), field + _NEXT_FIELD)
    assert (found.get_secret_value() if isinstance(found, SecretStr) else found) == value


def test_next_key_needs_a_current_one_and_must_not_belong_to_another_scope() -> None:
    fresh = "fresh-0123456789abcdef-0123456789abcdef"
    with pytest.raises(ValidationError, match="next ops logs token needs a current one"):
        _settings(ops_logs_token=None, ops_logs_token_next=fresh)
    with pytest.raises(ValidationError, match="must be distinct"):
        _settings(service_token_next=_token("ops_read_token"))
    # 교체를 끝내고 다음 키를 비우지 않은 상태는 기동을 막지 않는다.
    same = _settings(service_token_next=_token("service_token"))
    service = next(key for key in inbound_service_keys(same) if key.name == "service")
    assert len(service.sha256) == 1


@pytest.mark.parametrize("value", ["tiny-one", "change-me-change-me-change-me-change-me"])
def test_production_refuses_unusable_server_keys(value: str) -> None:
    with pytest.raises(ValidationError) as refused:
        _settings(service_token_next=value)
    assert "KOR_TRAVEL_MAP_API_SERVICE_TOKEN_NEXT is not usable" in str(refused.value)
    assert value not in str(refused.value)


# ── 관리 API ────────────────────────────────────────────────────────────────


class _CommitSession:
    def begin(self) -> _CommitSession:
        return self

    async def __aenter__(self) -> _CommitSession:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


_ADMIN = {
    auth.ADMIN_ACTOR_HEADER: "admin",
    auth.ADMIN_PROXY_SECRET_HEADER: "admin-proxy-secret-0123456789abcdef",
    "X-Kor-Travel-Map-Roles": "admin",
}


def _record(**changes: Any) -> PublicApiKeyRecord:
    values: dict[str, Any] = {
        "id": "11111111-1111-4111-8111-111111111111",
        "label": "시험",
        "key_hint": "abcdef",
        "state": "active",
        "scopes": ("public:read",),
        "created_at": datetime.now(UTC) - timedelta(days=1),
        "created_by": "admin",
        "expires_at": None,
        "revoked_at": None,
        "revoked_by": None,
        "per_minute": None,
        "per_day": None,
        "sites": None,
    }
    return PublicApiKeyRecord(**{**values, **changes})


@pytest.fixture
def admin(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    async def _begin(*_args: object, **_kwargs: object) -> object:
        return object()

    async def _complete(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(domain_command_service, "begin_domain_command", _begin)
    monkeypatch.setattr(domain_command_service, "complete_domain_command", _complete)
    app = create_app(_settings())

    async def _session() -> AsyncIterator[_CommitSession]:
        yield _CommitSession()

    app.dependency_overrides[get_session] = _session
    return TestClient(app, client=("127.0.0.1", 50000))


def _patch(client: TestClient, body: dict[str, Any]) -> Any:
    return client.patch(
        f"/v1/admin/public-api-keys/{_record().id}",
        json=body,
        headers={**_ADMIN, "Idempotency-Key": "95000000-0000-4000-8000-000000000001"},
    )


def test_update_sends_only_given_fields_and_rereads_keys_after_commit(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []

    async def _update(_session: Any, _tables: Any, key_id: str, changes: Any) -> Any:
        seen.append((key_id, dict(changes)))
        return PublicApiKeyChange(_record(), _record(per_day=None, per_minute=30))

    class _Keys:
        async def refresh(self) -> bool:
            seen.append("refresh")
            return True

    monkeypatch.setattr(admin_auth, "update_public_api_key", _update)
    admin.app.state.public_api_keys = _Keys()  # type: ignore[attr-defined]
    answer = _patch(admin, {"per_minute": 30, "per_day": None})
    assert answer.status_code == 200, answer.text
    assert answer.json()["data"]["per_minute"] == 30
    assert seen == [(_record().id, {"per_minute": 30, "per_day": None}), "refresh"]


@pytest.mark.parametrize(
    ("result", "status"),
    [
        (None, 404),
        (PublicApiKeyNotEditable("폐기한 키는 바꿀 수 없습니다"), 409),
        (ValueError("만료일은 지금보다 뒤여야 합니다"), 422),
    ],
)
def test_update_errors(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch, result: Any, status: int
) -> None:
    async def _update(*_args: Any) -> Any:
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(admin_auth, "update_public_api_key", _update)
    assert _patch(admin, {"per_minute": 30}).status_code == status


def test_usage_reads_thirty_korean_days(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[date] = []

    async def _usage(_session: Any, _tables: Any, *, since: date, key_id: str) -> list[UsageRow]:
        asked.append(since)
        return [UsageRow(key_id, since, "/v1/features", 3, 1)]

    monkeypatch.setattr(admin_auth, "public_api_key_usage", _usage)
    answer = admin.get(f"/v1/admin/public-api-keys/{_record().id}/usage", headers=_ADMIN)
    assert answer.status_code == 200, answer.text
    assert answer.json()["data"]["items"][0]["requests"] == 3
    today = datetime.now(UTC).astimezone(admin_auth.KST).date()
    assert asked == [today - timedelta(days=29)]
