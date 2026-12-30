"""전용 쓰기 권한, 입력 경계와 수신 판 계약."""

import hashlib
import json
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from kortravelmap.infra import pinvi_enrichment_repo
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.app import create_app
from kortravelmap.api.auth import SERVICE_TOKEN_HEADER
from kortravelmap.api.db import get_session
from kortravelmap.api.routers.pinvi_enrichment import PinviEnrichment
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


def test_public_enrichment_from_pinvi() -> None:
    url = "https://example.org/store?q=1&q=&q=3"
    source = {"id": "s", "title": "본점", "url": url}
    hours = {
        "timezone": "Asia/Seoul",
        "partial": False,
        "periods": [{"open": {"day": 5, "time": "2000"}, "close": {"day": 6, "time": "0200"}}],
    }
    data: dict[str, Any] = {
        "checked_at": "2026-12-29T12:00:00+09:00",
        "sources": [source],
        "visit": {"source_ids": ["s"], "opening_hours": hours},
        "reservations": [{"source_ids": ["s"], "status": "required", "target": "단체", "url": url}],
    }
    payload = {"revision": 9007199254740991, "category_code": None, "data": data}
    assert PinviEnrichment.model_validate(payload).model_dump(exclude_unset=True) == payload
    other = {"id": "b", "title": "예약", "url": "https://example.org/booking"}
    for bad in [
        {"visit": {"source_ids": ["s"], "opening_hours": {**hours, "partial": "false"}}},
        {
            "visit": {
                "source_ids": ["s"],
                "opening_hours": {k: v for k, v in hours.items() if k != "partial"},
            }
        },
        {"reservations": [{**data["reservations"][0], "notes": "개인 메모"}]},
        {
            "menus": [
                {"source_ids": ["s"], "id": "m", "name": "차", "featured": True, "photo_ids": []}
            ]
        },
        {
            "sources": [source, other],
            "reservations": [{**data["reservations"][0], "url": other["url"]}],
        },
    ]:
        with pytest.raises(ValidationError):
            PinviEnrichment.model_validate({**payload, "data": {**data, **bad}})


def test_publication_utf8_limit() -> None:
    source = {"id": "s", "title": "안내", "url": "https://example.org/"}
    reviews: list[dict[str, Any]] = [{"text": "한" * 1500, "source_ids": ["s"]} for _ in range(57)]
    reviews.append({"text": "", "source_ids": ["s"]})
    payload = {
        "revision": 1,
        "category_code": None,
        "data": {"sources": [source], "reviews": reviews},
    }
    remaining = 262144 - len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    )
    reviews[-1]["text"] = "한" * (remaining // 3) + "x" * (remaining % 3)
    accepted = PinviEnrichment.model_validate(payload)
    assert len(accepted.model_dump_json(exclude_unset=True).encode()) == 262144
    reviews[-1]["text"] += "x"
    with pytest.raises(ValidationError, match="256 KiB"):
        PinviEnrichment.model_validate(payload)
