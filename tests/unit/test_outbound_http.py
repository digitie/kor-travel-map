"""``infra.outbound_http`` 단위 시험 — 호출 로그 래퍼 주입·operation 추출·래퍼 없는 종전 동작."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from kortravelmap.infra import outbound_http


@pytest.fixture(autouse=True)
def _no_wrapper() -> Iterator[None]:
    outbound_http.install_outbound_transport_wrapper(None)
    yield
    outbound_http.install_outbound_transport_wrapper(None)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("url", "operation"),
    [
        ("http://geo/v2/reverse", "v2/reverse"),
        ("http://t/v1/export/fuel-stations/A0012345/prices", "v1/export/fuel-stations/{id}/prices"),
        ("http://x/api/v1/features/123", "api/v1/features/{id}"),
        ("http://x/a/5f0c2a1e-8b7d-4c3a-9e2f-1a2b3c4d5e6f", "a/{id}"),
        ("http://x/place/%EA%B0%80%EB%82%98", "place/{id}"),
        ("http://x/", None),
    ],
)
def test_path_operation_hides_identifiers(url: str, operation: str | None) -> None:
    assert outbound_http.path_operation(httpx.Request("GET", url)) == operation


@pytest.mark.unit
def test_graphql_operation_reads_only_the_operation_name() -> None:
    body = json.dumps({"query": "\n  query RunsQuery($f: X) { runs }", "variables": {"a": 1}})
    request = httpx.Request("POST", "http://dagster/graphql", content=body.encode())
    assert outbound_http.graphql_operation(request) == "RunsQuery"
    anonymous = httpx.Request("POST", "http://dagster/graphql", json={"query": "{ runs }"})
    assert outbound_http.graphql_operation(anonymous) == "graphql"


@pytest.mark.unit
async def test_without_wrapper_the_client_is_built_exactly_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []
    real = httpx.AsyncClient

    def _factory(**kwargs: Any) -> httpx.AsyncClient:
        captured.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _factory)
    limits = httpx.Limits(max_connections=2)
    async with outbound_http.outbound_async_client(target="t", timeout=3, limits=limits):
        pass
    assert captured == [{"timeout": 3, "limits": limits}]


@pytest.mark.unit
async def test_wrapper_wraps_the_transport_with_target_and_operation() -> None:
    wrapped: list[tuple[str, Any]] = []

    def _wrapper(
        transport: httpx.AsyncBaseTransport, target: str, operation_of: Any
    ) -> httpx.AsyncBaseTransport:
        wrapped.append((target, operation_of))
        return transport

    outbound_http.install_outbound_transport_wrapper(_wrapper)
    transport = httpx.MockTransport(lambda _r: httpx.Response(204))
    async with outbound_http.outbound_async_client(
        target=outbound_http.GEO_CALL_TARGET, transport=transport
    ) as client:
        response = await client.get("http://geo/v2/reverse")
    assert response.status_code == 204
    assert wrapped == [("kor-travel-geo", outbound_http.path_operation)]
