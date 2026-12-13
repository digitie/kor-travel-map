"""provider 라이브러리 호출 기록이 ``ops.ops_call_log``에 실제로 쌓인다 — PostGIS 실측.

provider 라이브러리 public client는 ``http_transport=``로 Map의 호출 로그 transport를 받는다
(:func:`kortravelmap.infra.outbound_http.outbound_provider_transport`). 이 시험은 Dagster 프로세스의
실제 싱크(:class:`ThreadedCallSink`, 동기 psycopg)와 실제 래퍼(common ``AsyncCallLogTransport``)로
provider 모양의 호출(서비스키가 query에 실린 data.go.kr URL)을 보내고, 실제 Dagster LOGIN이
원장에 쓴 행을 읽는다. 라이브러리 자체가 그 transport를 쓰는지는 Dagster 단위 시험
(``test_provider_call_log.py``)이 실제 라이브러리로 확인한다 — integration job에는 provider
라이브러리가 설치되지 않는다.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from kortravelcommon.ops.calllog import AsyncCallLogTransport
from kortravelcommon.ops.context import run_id_var
from kortravelmap.dagster.ops_telemetry import ThreadedCallSink
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kortravelmap.infra import outbound_http

pytestmark = pytest.mark.integration

_SECRET = "provider-calllog-integration-secret"


async def test_provider_call_is_written_to_ops_call_log(
    dagster_runtime_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    dsn = dagster_runtime_engine.url.set(drivername="postgresql").render_as_string(
        hide_password=False
    )
    sink = ThreadedCallSink(dsn, flush_seconds=0.05)

    def network(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b'{"response": {}}', request=request)

    # 실제 네트워크 대신 MockTransport — 감싸는 쪽(래퍼·싱크)은 운영 그대로다.
    monkeypatch.setattr(
        httpx, "AsyncHTTPTransport", lambda **_kw: httpx.MockTransport(network)
    )

    def wrap(
        transport: httpx.AsyncBaseTransport, target: str, operation_of: Any
    ) -> httpx.AsyncBaseTransport:
        return AsyncCallLogTransport(
            transport, target=target, sink=sink, operation_of=operation_of
        )

    run_id = f"run-{uuid.uuid4()}"
    token = run_id_var.set(run_id)
    outbound_http.install_outbound_transport_wrapper(wrap)
    try:
        transport = outbound_http.outbound_provider_transport(
            outbound_http.VISITKOREA_CALL_TARGET
        )
        assert transport is not None
        # provider 라이브러리가 하는 것과 같다 — 자기 client를 만들고 transport만 빌린다.
        async with httpx.AsyncClient(transport=transport) as client:
            response = await client.get(
                "https://apis.data.go.kr/B551011/KorService2/searchFestival2",
                params={"serviceKey": _SECRET, "pageNo": 1},
            )
        assert response.status_code == 200
        await outbound_http.aclose_outbound_transport(transport)
        # 닫으면 스레드를 멈추고 남은 기록을 비운다(프로세스 종료 때 ``atexit``와 같은 길).
        await asyncio.to_thread(sink.close, timeout=10)
    finally:
        outbound_http.install_outbound_transport_wrapper(None)
        run_id_var.reset(token)
        sink.close()

    assert sink.dropped == 0
    assert sink.written == 1
    async with dagster_runtime_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT target, operation, method, url, status, error_class "
                    "FROM ops.ops_call_log WHERE run_id = :run_id"
                ),
                {"run_id": run_id},
            )
        ).one()
    assert row.target == "visitkorea"
    assert row.operation == "{id}/KorService2/searchFestival2"
    assert row.method == "GET"
    assert row.status == 200
    assert row.error_class is None
    assert row.url.startswith("https://apis.data.go.kr/B551011/KorService2/searchFestival2")
    assert _SECRET not in row.url
