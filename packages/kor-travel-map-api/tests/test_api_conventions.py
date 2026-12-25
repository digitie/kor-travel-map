"""API 규약의 입력 규칙: 시각에는 시간대가 있어야 하고, 헤더는 새 이름과 이전 이름을 함께 받는다."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

import pytest
from fastapi import Depends
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from pydantic import AwareDatetime, TypeAdapter, ValidationError

from kortravelmap.api.app import create_app
from kortravelmap.api.cache_target_stream_schema import (
    CacheTargetSourceDeleteRequest,
    CacheTargetSourceUpsertRequest,
)
from kortravelmap.api.routers.feature_reference_reconciliations import _reconciliation_worker_id
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

_NEW = "X-Kor-Travel-Map-Reconciliation-Worker-Id"
_OLD = "X-Reconciliation-Worker-Id"


def _route_times(path: str) -> dict[str, Any]:
    app = create_app(ApiSettings())
    [route] = [
        route
        for route in iter_route_contexts(app.router.routes)
        if route.path == path and "GET" in (route.methods or ())
    ]
    return {field.name: field.field_info for field in route.dependant.query_params}


@pytest.mark.parametrize(
    ("path", "names"),
    [
        ("/v1/admin/features", ("updated_from", "updated_to")),
        ("/v1/admin/manual-provider-dedup-cases", ("after_created_at",)),
        ("/v1/features/{feature_id}/price/snapshot", ("observed_at", "known_at")),
        ("/v1/ops/pipeline/executions", ("created_from", "created_to")),
    ],
)
def test_query_times_require_an_offset(path: str, names: tuple[str, ...]) -> None:
    fields = _route_times(path)
    for name in names:
        adapter: TypeAdapter[Any] = TypeAdapter(fields[name].annotation)
        assert adapter.validate_python("2026-12-25T09:00:00+09:00") is not None
        with pytest.raises(ValidationError, match="timezone"):
            adapter.validate_python("2026-12-25T09:00:00")


@pytest.mark.parametrize("model", [CacheTargetSourceUpsertRequest, CacheTargetSourceDeleteRequest])
def test_source_event_time_requires_an_offset(model: Any) -> None:
    assert model.model_fields["occurred_at"].annotation is AwareDatetime


def _worker_client() -> TestClient:
    app = create_app(ApiSettings())

    @app.get("/v1/__worker")
    async def _probe(worker_id: Annotated[Any, Depends(_reconciliation_worker_id)]) -> str:
        return str(worker_id)

    return TestClient(app)


def test_worker_id_accepts_either_header_name() -> None:
    client = _worker_client()
    worker = str(uuid4())
    for headers in ({_NEW: worker}, {_OLD: worker}, {_NEW: worker, _OLD: worker}):
        response = client.get("/v1/__worker", headers=headers)
        assert (response.status_code, response.json()) == (200, worker)


def test_worker_id_missing_and_conflicting_headers_answer_alike() -> None:
    client = _worker_client()
    missing = client.get("/v1/__worker")
    conflicting = client.get("/v1/__worker", headers={_NEW: str(uuid4()), _OLD: str(uuid4())})
    assert missing.status_code == conflicting.status_code == 422
    assert missing.json()["errors"] == conflicting.json()["errors"]
    [error] = missing.json()["errors"]
    assert (error["field"], error["type"]) == (f"header.{_NEW}", "missing")


def test_worker_id_headers_are_both_in_the_contract() -> None:
    spec = json.loads(
        (Path(__file__).parents[1] / "openapi.service.json").read_text(encoding="utf-8")
    )
    operation = spec["paths"]["/v1/service/feature-reference-reconciliations"]["get"]
    names = {item["name"]: item["required"] for item in operation["parameters"]}
    assert names[_NEW] is False
    assert names[_OLD] is False
