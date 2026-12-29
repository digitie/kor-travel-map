"""전용 쓰기 권한, 입력 경계와 수신 판 계약."""

import hashlib
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from kortravelmap.infra import pinvi_enrichment_repo
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.app import create_app
from kortravelmap.api.auth import SERVICE_TOKEN_HEADER
from kortravelmap.api.db import get_session
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit


def test_pinvi_enrichment_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    first, second, other = (str(uuid4()) for _ in range(3))
    name = "KOR_TRAVEL_MAP_API_PINVI_ENRICHMENT_TOKEN_SHA256"
    for key, token in [
        (name, first),
        (name + "_NEXT", second),
        ("KOR_TRAVEL_MAP_API_PINVI_AI_RESEARCH_TOKEN_SHA256", other),
    ]:
        monkeypatch.setenv(key, hashlib.sha256(token.encode()).hexdigest())
    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    app.dependency_overrides[get_session] = lambda: AsyncSession()
    client = TestClient(app)
    fid = uuid4()
    url = f"/v1/service/features/{fid}/pinvi-enrichment"
    headers = {SERVICE_TOKEN_HEADER: first}
    source = {"id": "s", "title": "안내", "url": "https://example.org/"}
    data = {
        "visit": {"parking": "무료", "source_ids": ["s"]},
        "sources": [source],
        "checked_at": "2026-12-29T00:00:00Z",
    }
    payload = {"revision": 2, "category_code": "01040103", "data": data}
    save = AsyncMock(return_value=3)
    monkeypatch.setattr(pinvi_enrichment_repo, "put", save)
    assert client.put(url, json=payload).status_code == 401
    assert client.put(url, headers={SERVICE_TOKEN_HEADER: other}, json=payload).status_code == 403
    assert (
        client.put(url, headers=[(SERVICE_TOKEN_HEADER, first)] * 2, json=payload).status_code
        == 401
    )
    for bad in [
        {"revision": True},
        {"revision": 0},
        {"category_code": "99999999"},
        {"data": None},
        {"trip_id": "x"},
        {"data": {"photos": []}},
        {"data": {"visit": {"parking": "무료"}}},
        {"data": {**data, "sources": []}},
        {"data": {**data, "sources": [source, source]}},
        {"data": {**data, "tips": [{"text": "안내", "source_ids": ["s", "missing"]}]}},
        {
            "data": {
                **data,
                "homepage": {
                    "title": "공식",
                    "operator": "운영사",
                    "scope": "branch",
                    "url": "https://example.org/other",
                    "source_ids": ["s"],
                },
            }
        },
        {"data": {"visit": {"user_note": "금지"}}},
        {
            "data": {
                "sources": [{"id": "s", "title": "출처", "url": "https://example.org/?token=x"}]
            }
        },
    ]:
        assert client.put(url, headers=headers, json={**payload, **bad}).status_code == 422
    save.assert_not_awaited()
    for token in [first, second]:
        result = client.put(url, headers={SERVICE_TOKEN_HEADER: token}, json=payload)
        assert result.status_code == 200
        assert result.json() == {"data": {"feature_id": str(fid), "revision": 3}}
    assert save.await_args.args[1:4] == (fid, 2, "01040103")
    assert save.await_args.args[4]["visit"] == data["visit"]
    for empty in ({}, {"sources": []}, {"visit": {"source_ids": []}, "confidence": 3}):
        assert client.put(url, headers=headers, json={**payload, "data": empty}).status_code == 200
    save.return_value = None
    assert client.put(url, headers=headers, json=payload).status_code == 404
    save.return_value = 4
    assert (
        client.put(
            url, headers=headers, json={"revision": 4, "category_code": None, "data": None}
        ).status_code
        == 200
    )
    assert save.await_args.args[1:] == (fid, 4, None, None)
