"""공용 코드와 이은 곳을 실제 연결로 본다: Dagster를 기다리는 시간, 접근 로그."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Final

import httpx
import pytest
import uvicorn
from kortravelcommon.ops.dagster_bridge import DagsterUnavailable

from kortravelmap.api.app import create_app
from kortravelmap.api.ops_dagster import MapDagsterGraphQL
from kortravelmap.api.settings import ApiSettings

_BODY: Final[dict[str, Any]] = {"data": {"one": 1, "two": None}, "errors": [{"message": "two"}]}


@asynccontextmanager
async def _slow_dagster(seconds: float) -> AsyncIterator[str]:
    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        await asyncio.sleep(seconds)
        body = json.dumps(_BODY).encode()
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
            b"Content-Length: %d\r\n\r\n%s" % (len(body), body)
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    async with server:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/graphql"


@pytest.mark.unit
async def test_collection_calls_outlast_the_client_timeout_and_keep_the_whole_body() -> None:
    """코드 위치를 다시 읽는 동안 답이 없어도 기다린다. 다른 조회는 전처럼 빨리 끊는다."""
    async with _slow_dagster(0.6) as url, httpx.AsyncClient(timeout=0.2) as client:
        graphql = MapDagsterGraphQL(client, url, location="map", repository="main")
        assert await graphql.common_graphql("query { one two }", {}) == _BODY
        with pytest.raises(DagsterUnavailable):
            await graphql.schedule_targets()


@pytest.mark.unit
async def test_access_log_hides_a_key_sent_in_the_address(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_config=None))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            with caplog.at_level(logging.INFO, logger="uvicorn.access"):
                async with httpx.AsyncClient() as client:
                    address = f"http://127.0.0.1:{port}/health?key=hidden-key-0001&page=2"
                    assert (await client.get(address)).status_code == 200
                    root = f"http://127.0.0.1:{port}/v1/categories"
                    for suffix in (
                        "?key=hidden-key-0002",
                        "?%6bey=hidden-key-0003&key=hidden-key-0004",
                    ):
                        rejected = await client.get(root + suffix)
                        assert rejected.status_code == 503
                        assert "hidden-key-" not in rejected.text
                    slash = await client.get(root + "/?key=hidden-key-0005")
                    assert slash.status_code == 404
                    assert "location" not in slash.headers
        finally:
            server.should_exit = True
            await serving
    lines = [r.getMessage() for r in caplog.records if r.name == "uvicorn.access"]
    assert len(lines) == 4
    assert "/health?" in lines[0]
    assert "page=2" in lines[0]
    assert "hidden-key-" not in caplog.text
