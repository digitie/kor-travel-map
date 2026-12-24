"""계정별 권한: 운영자가 쓸 수 있는 것, 작업 기록에 남는 이름, 관리자 헤더가 틀린 요청(ADR-140)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from kortravelmap.infra import file_registry
from pydantic import SecretStr

from kortravelmap.api import auth, domain_command_service
from kortravelmap.api.admin_roles import ADMIN_ROLES_HEADER, OPERATOR, required_route_role
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import ADMIN_ACTOR_HEADER, ADMIN_PROXY_SECRET_HEADER
from kortravelmap.api.db import get_session
from kortravelmap.api.route_policy import RoutePolicy, build_route_policy_matrix
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

PROXY_SECRET = "unit-proxy-secret"
SERVICE_TOKEN = "unit-service-token-0123456789abcdef"
OPS_TOKEN = "unit-ops-read-token-0123456789abcdef"

#: 운영자도 쓰는 쓰기 API. 새 쓰기 API를 만들면 여기에 더할지 관리자 전용으로 둘지 정한다.
OPERATOR_WRITES = {
    "PATCH /v1/admin/ai-research/{feature_id}",
    "POST /v1/admin/ai-research/{feature_id}/refresh",
    "POST /v1/admin/backups",
    "POST /v1/admin/curated-source-rules",
    "PATCH /v1/admin/curated-source-rules/{rule_id}",
    "POST /v1/admin/curated-sources",
    "PATCH /v1/admin/curated-sources/{source_id}",
    "POST /v1/admin/curated-themes",
    "PATCH /v1/admin/curated-themes/{theme_id}",
    "POST /v1/admin/curations",
    "POST /v1/admin/curations/import-plans/{import_plan_id}/commit",
    "POST /v1/admin/curations/imports/preview",
    "POST /v1/admin/curations/quarantine/{collection_id}/reclassify",
    "PATCH /v1/admin/curations/{collection_id}",
    "POST /v1/admin/curations/{collection_id}/items",
    "POST /v1/admin/curations/{collection_id}/items/manual-feature",
    "PATCH /v1/admin/curations/{collection_id}/items/{curation_item_id}",
    # 중복 검토의 병합은 본문을 보고 관리자만 받는다(아래 features 경로도 같다).
    "PATCH /v1/admin/dedup-reviews/{review_id}",
    "PATCH /v1/admin/enrichment-reviews/{review_id}",
    "POST /v1/admin/feature-commands/reconcile",
    "POST /v1/admin/feature-requests/{request_id}/approve",
    "POST /v1/admin/feature-requests/{request_id}/reject",
    "POST /v1/admin/features",
    "PATCH /v1/admin/features/dedup-reviews/{review_id}",
    "PATCH /v1/admin/features/enrichment-reviews/{review_id}",
    "PATCH /v1/admin/features/{feature_id}",
    "POST /v1/admin/features/{feature_id}/field-overrides",
    "POST /v1/admin/features/{feature_id}/field-overrides/revoke",
    # 종료(retire)는 본문을 보고 관리자만 받는다.
    "PATCH /v1/admin/features/{feature_id}/state",
    "POST /v1/admin/features/{feature_id}/state/reactivate",
    "POST /v1/admin/files/rescan",
    "PATCH /v1/admin/issues/{issue_id}",
    # 병합과 수동본 폐기는 본문을 보고 관리자만 받는다.
    "POST /v1/admin/manual-provider-dedup-cases/{case_id}/decisions",
    "POST /v1/admin/offline-uploads",
    "POST /v1/admin/offline-uploads/{upload_id}/load",
    "POST /v1/admin/offline-uploads/{upload_id}/validate",
    "PUT /v1/admin/poi-cache-targets/{external_system}/{target_key}",
    "POST /v1/admin/theme-feature-candidates/{candidate_id}/promote",
    "POST /v1/admin/theme-feature-candidates/{candidate_id}/reject",
    # 강제 종료 같은 위험한 동작은 동작 표가 관리자만 받는다.
    "POST /v1/ops/actions",
    "POST /v1/ops/actions/{action_id}/recover",
    "POST /v1/ops/actions/{action_id}/resolve",
    "PUT /v1/ops/datasets/refresh-policy",
    "POST /v1/ops/datasets/{provider_dataset_id:int}/preview",
    "POST /v1/ops/geo-releases/detect",
    "POST /v1/ops/geo-releases/{plan_id}/items/{position}/skip",
    "POST /v1/ops/geo-releases/{plan_id}/replan",
    "POST /v1/ops/pipeline/executions/import_job/{execution_id}/cancel",
    "POST /v1/ops/pipeline/executions/update_request/{execution_id}/cancel",
    "POST /v1/ops/pipeline/requests",
    "POST /v1/ops/pipeline/requests/preview",
    "POST /v1/ops/pipeline/requests/{request_id}/run-now",
    "POST /v1/ops/pipeline/schedules/{schedule_name}/claims/{command_id}/resolve",
    "POST /v1/ops/pipeline/schedules/{schedule_name}/commands",
}


class _FakeSession:
    def begin(self) -> _FakeSession:
        return self

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _app(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "admin_destructive_enabled": True,
        "admin_feature_create_token_sha256": None,
        "admin_proxy_secret": SecretStr(PROXY_SECRET),
        "ops_cancel_token": SecretStr("unit-ops-cancel-token-0123456789abcd"),
        "ops_fixture_token": SecretStr("unit-ops-fixture-token-0123456789abc"),
        "ops_read_token": SecretStr(OPS_TOKEN),
        "public_api_key_required": True,
        "service_token": SecretStr(SERVICE_TOKEN),
        "vworld_api_key": None,
    }
    values.update(overrides)
    app = create_app(ApiSettings(_env_file=None, **values))
    app.dependency_overrides[get_session] = _FakeSession
    return app


def _headers(actor: str, roles: str) -> dict[str, str]:
    return {
        ADMIN_ACTOR_HEADER: actor,
        ADMIN_PROXY_SECRET_HEADER: PROXY_SECRET,
        ADMIN_ROLES_HEADER: roles,
    }


def _writes() -> list[tuple[str, str]]:
    return [
        (method, entry.path)
        for entry in build_route_policy_matrix(_app())
        if entry.policy is RoutePolicy.OPERATOR
        for method in sorted(set(entry.methods) - {"GET", "HEAD", "OPTIONS"})
    ]


def test_operator_writes_are_listed() -> None:
    allowed = {
        f"{method} {path}"
        for method, path in _writes()
        if required_route_role(method, path) == OPERATOR
    }
    assert allowed == OPERATOR_WRITES


def test_operator_is_refused_by_every_admin_write() -> None:
    client = TestClient(_app(), client=("127.0.0.1", 50000))
    refused = [
        (method, path)
        for method, path in _writes()
        if required_route_role(method, path) == "admin"
    ]
    assert refused
    for method, path in refused:
        url = path.replace("{", "").replace("}", "").replace("file_id", "1")
        response = client.request(method, url, headers=_headers("second", "operator"))
        assert response.status_code == 403, (method, path)
        assert response.json()["code"] == "ADMIN_ROLE_FORBIDDEN", (method, path)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PATCH", "/v1/admin/features/1/state", {"action": "retire", "reason_code": "x"}),
        ("PATCH", "/v1/admin/dedup-reviews/1", {"decision": "merged"}),
        ("PATCH", "/v1/admin/features/dedup-reviews/1", {"decision": "merged"}),
        ("POST", "/v1/admin/manual-provider-dedup-cases/1/decisions", {"decision": "merged"}),
        (
            "POST",
            "/v1/admin/manual-provider-dedup-cases/1/decisions",
            {"decision": "manual_retired"},
        ),
    ],
)
def test_operator_cannot_retire_a_feature_through_the_body(
    method: str, path: str, body: dict[str, str]
) -> None:
    client = TestClient(_app(), client=("127.0.0.1", 50000))
    response = client.request(method, path, json=body, headers=_headers("second", "operator"))
    assert response.status_code == 403
    assert response.json()["code"] == "ADMIN_ROLE_FORBIDDEN"
    # 같은 요청을 관리자가 보내면 역할 검사는 지난다(빠진 값이나 헤더로 다르게 끝난다).
    response = client.request(method, path, json=body, headers=_headers("first", "admin,operator"))
    assert response.json().get("code") != "ADMIN_ROLE_FORBIDDEN"


def test_each_account_name_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    async def begin(*_args: Any, **kwargs: Any) -> Any:
        return domain_command_service.DomainCommandHandle(
            command_id=1,
            actor=kwargs["actor"],
            operation="admin.managed-file.purge",
            idempotency_key=kwargs["idempotency_key"],
            request_fingerprint="a" * 64,
        )

    commands = AsyncMock(side_effect=begin)
    deleted = AsyncMock()
    monkeypatch.setattr(domain_command_service, "begin_domain_command", commands)
    monkeypatch.setattr(domain_command_service, "complete_domain_command", AsyncMock())
    monkeypatch.setattr(file_registry, "mark_deleted", deleted)
    monkeypatch.setattr(
        file_registry,
        "get_managed_file",
        # 두 번째 조회(응답용)까지 가지 않게 지운 뒤에는 오류를 낸다. 기록은 그 전에 끝난다.
        AsyncMock(
            side_effect=[
                row
                for _ in range(2)
                for row in (
                    SimpleNamespace(
                        storage_backend="s3", status="orphan", orphan_reason="zombie_object"
                    ),
                    RuntimeError("응답은 보지 않는다"),
                )
            ]
        ),
    )
    client = TestClient(_app(), client=("127.0.0.1", 50000), raise_server_exceptions=False)
    for number, actor in enumerate(("first", "second")):
        key = f"95000000-0000-4000-8000-00000000000{number}"
        client.post(
            "/v1/admin/files/1/purge",
            headers={**_headers(actor, "admin,operator"), "Idempotency-Key": key},
        )
    names = ["first", "second"]
    assert [call.kwargs["actor"] for call in commands.await_args_list] == names
    assert [call.kwargs["actor"] for call in deleted.await_args_list] == names


def _request(app: Any, headers: dict[str, str]) -> Any:
    from starlette.requests import Request

    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/v1/ops/runs",
            "query_string": b"",
            "headers": [(key.lower().encode(), value.encode()) for key, value in headers.items()],
            "client": ("127.0.0.1", 50000),
            "app": app,
            "state": {},
        }
    )


def test_refused_requests_keep_the_account_name() -> None:
    app = _app()
    for require in (auth.require_ops_operator, auth.require_admin_frontend):
        request = _request(app, _headers("second", "unknown"))
        with pytest.raises(HTTPException) as refused:
            require(request, request.headers[ADMIN_PROXY_SECRET_HEADER])
        assert refused.value.status_code == 403
        assert request.state.actor == "second"


@pytest.mark.parametrize(
    "extra",
    [
        {ADMIN_ACTOR_HEADER: "first"},
        {ADMIN_ROLES_HEADER: "admin"},
        {ADMIN_PROXY_SECRET_HEADER: "wrong"},
        {ADMIN_ACTOR_HEADER: "first", ADMIN_PROXY_SECRET_HEADER: "wrong"},
    ],
)
async def test_incomplete_admin_headers_are_refused(extra: dict[str, str]) -> None:
    app = _app()
    service = {auth.SERVICE_TOKEN_HEADER: SERVICE_TOKEN}
    ops = {auth.OPS_TOKEN_HEADER: OPS_TOKEN}

    # 서버끼리의 정상 호출은 관리자 헤더 없이 자기 키만 보낸다.
    await auth.require_public_api_key(_request(app, service))
    assert auth.require_ops_operator(_request(app, ops), scope="ops:read").actor

    with pytest.raises(HTTPException) as public:
        await auth.require_public_api_key(_request(app, service | extra))
    assert public.value.status_code == 403
    with pytest.raises(HTTPException) as operator:
        auth.require_ops_operator(_request(app, ops | extra), scope="ops:read")
    assert operator.value.status_code == 403
