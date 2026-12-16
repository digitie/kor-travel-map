"""장소 조사 요청과 관리자 인증·조건부 쓰기 경계."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from kortravelmap.infra import place_research_repo as repo
from kortravelmap.infra.feature_identity import FeatureIdentity
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.app import create_app
from kortravelmap.api.auth import (
    ADMIN_ACTOR_HEADER,
    ADMIN_PROXY_SECRET_HEADER,
    SERVICE_TOKEN_HEADER,
)
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.routers import ai_research as api
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit
FID = uuid4()
ADMIN = "/v1/admin/ai-research"
DETAIL = f"{ADMIN}/{FID}"
POST = "/v1/service/features/f_example/ai-research"
TOKEN = "test-only-pinvi-submit-token"
SCOPE = {SERVICE_TOKEN_HEADER: TOKEN}
DIGEST = hashlib.sha256(TOKEN.encode()).hexdigest()
PROXY = "test-only-admin-proxy-" + "a" * 32
HEADERS = {ADMIN_PROXY_SECRET_HEADER: PROXY, ADMIN_ACTOR_HEADER: "operator"}
MATCH = {**HEADERS, "If-Match": '"5"'}
NOW = datetime.now(UTC)
TICKET = {"feature_id": FID, "status": "queued", "revision": 5}
ROW = dict(
    TICKET,
    status="completed",
    name="장소",
    category="01040100",
    result={"closed": False},
    photos=[],
    requested_at=NOW,
    updated_at=NOW,
    completed_at=None,
    error_code=None,
)


def _client(*, configured: bool = True) -> TestClient:
    app = create_app(
        ApiSettings(
            admin_destructive_enabled=True,
            public_api_key_required=False,
            admin_proxy_secret=PROXY if configured else None,
            pinvi_ai_research_token_sha256=DIGEST if configured else None,
            service_token="test-only-separate-map-token",
            vworld_api_key=None,
        )
    )
    app.dependency_overrides[get_session] = lambda: AsyncSession()
    app.dependency_overrides[get_read_snapshot_session] = lambda: AsyncSession()
    return TestClient(app, client=("127.0.0.1", 50000))


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(
        api,
        "resolve_feature_ref_or_error",
        AsyncMock(return_value=FeatureIdentity(feature_id=str(FID), feature_uuid=str(FID))),
    )
    return _client()


def test_submit_requires_distinct_pinvi_scope(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    submit = AsyncMock(return_value=TICKET)
    monkeypatch.setattr(repo, "submit", submit)
    assert client.post(POST).status_code == 401
    assert (
        client.post(
            POST, headers={SERVICE_TOKEN_HEADER: "test-only-separate-map-token"}
        ).status_code
        == 403
    )
    assert client.post(POST, headers=[(SERVICE_TOKEN_HEADER, TOKEN)] * 2).status_code == 401
    assert client.post(POST, headers=SCOPE, json={"trip_id": "forbidden"}).status_code == 422
    assert client.post(POST + "?user=private", headers=SCOPE).status_code == 422
    submit.assert_not_awaited()
    res = client.post(POST, headers=SCOPE)
    assert res.status_code == 202
    assert res.json()["data"] == dict(TICKET, feature_id=str(FID))
    assert submit.await_args is not None
    assert submit.await_args.args[1] == FID
    submit.return_value = None
    assert client.post(POST, headers=SCOPE).status_code == 404
    with pytest.raises(ValidationError):
        ApiSettings(
            pinvi_admin_features_read_token_sha256=DIGEST, pinvi_ai_research_token_sha256=DIGEST
        )


def test_no_local_auth_bypass() -> None:
    local = _client(configured=False)
    assert local.get(ADMIN).status_code == 403
    assert local.post(POST, headers=SCOPE).status_code == 401


def test_authenticated_read_and_patch(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repo, "detail", AsyncMock(return_value=ROW))
    monkeypatch.setattr(repo, "listing", AsyncMock(return_value=([ROW], 1)))
    edit = AsyncMock()
    monkeypatch.setattr(repo, "edit", edit)
    assert client.get(ADMIN, headers=SCOPE).status_code == 403
    assert (
        client.get(ADMIN + "?status=completed&q=장소", headers=HEADERS).json()["data"]["total"] == 1
    )
    assert client.get(DETAIL, headers=HEADERS).headers["ETag"] == '"5"'
    body = {"result": {"description": "편집"}}
    assert client.patch(DETAIL, json=body, headers=HEADERS).status_code == 428
    assert (
        client.patch(DETAIL, json=body, headers={**HEADERS, "If-Match": '"4"'}).status_code == 412
    )
    assert client.patch(DETAIL, json={"result": {"menus": []}}, headers=MATCH).status_code == 422
    edit.assert_not_awaited()
    assert client.patch(DETAIL, json=body, headers=MATCH).status_code == 200
    assert edit.await_args is not None
    result = edit.await_args.args[2]
    assert result.closed is False
    assert result.description == "편집"


def test_refresh_and_delete(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    detail = AsyncMock(return_value=None)
    monkeypatch.setattr(repo, "detail", detail)
    refresh = AsyncMock(return_value=False)
    monkeypatch.setattr(repo, "refresh", refresh)
    monkeypatch.setattr(repo, "remove", AsyncMock())
    assert client.post(DETAIL + "/refresh", headers=MATCH).status_code == 404
    refresh.assert_not_awaited()
    detail.return_value = ROW
    assert client.post(DETAIL + "/refresh", headers=MATCH).status_code == 409
    refresh.return_value = True
    assert client.post(DETAIL + "/refresh", headers=MATCH).status_code == 202
    assert client.delete(DETAIL, headers=HEADERS).status_code == 428
    deleted = client.delete(DETAIL, headers=MATCH)
    assert deleted.status_code == 200
    assert deleted.json()["data"] == {"feature_id": str(FID), "deleted": True}
    assert "meta" in deleted.json()


def test_photo_is_private_and_scoped(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    photo_id = uuid4()
    path = f"{DETAIL}/photos/{photo_id}"
    monkeypatch.setattr(repo, "detail", AsyncMock(return_value=ROW))
    photo = AsyncMock(return_value=(b"photo", "image/jpeg"))
    monkeypatch.setattr(repo, "photo", photo)
    monkeypatch.setattr(repo, "remove_photo", AsyncMock(return_value=False))
    assert client.get(path).status_code == 403
    response = client.get(path, headers=HEADERS)
    assert response.content == b"photo"
    assert "no-store" in response.headers["cache-control"]
    assert photo.await_args is not None
    assert photo.await_args.args[1:] == (FID, photo_id)
    assert client.delete(path, headers=MATCH).status_code == 404


@pytest.mark.parametrize("state", ["queued", "running"])
def test_busy_research_is_read_only(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    detail = AsyncMock(return_value=dict(ROW, status=state))
    monkeypatch.setattr(repo, "detail", detail)
    writes = [AsyncMock() for _ in range(4)]
    for name, fn in zip(("edit", "remove_photo", "remove", "refresh"), writes, strict=True):
        monkeypatch.setattr(repo, name, fn)
    body = {"result": {"description": "편집"}}
    assert client.get(DETAIL, headers=HEADERS).status_code == 200
    detail.reset_mock()
    assert client.patch(DETAIL, json=body, headers=MATCH).status_code == 409
    assert client.delete(f"{DETAIL}/photos/{uuid4()}", headers=MATCH).status_code == 409
    assert client.delete(DETAIL, headers=MATCH).status_code == 409
    assert client.post(DETAIL + "/refresh", headers=MATCH).status_code == 409
    assert detail.await_count == 4
    assert all(call.kwargs == {"lock": True} for call in detail.await_args_list)
    for fn in writes:
        fn.assert_not_awaited()
