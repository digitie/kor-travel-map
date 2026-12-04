"""fence 줄에서 시간이 다 된 적재가 쓰기만 다시 열어 성공한다(T-LOAD-LOCK-WAIT 3안, 실제 PostgreSQL).

한 번의 무장 대기보다 오래 fence를 쥐는 holder(prod: 등산로 대량 은퇴 run 약 33분, ADR-128)
뒤에서, 종전 적재는 그 대기 끝에 55P03으로 run이 실패했다. 이제 예산 안에서는 rollback된
transaction을 닫고 새로 열어 holder가 놓은 뒤 잡는다.

시간을 줄여 잰다: 단건 대기 2초, holder 8초. 엔진 ``lock_timeout``은 1초(무장은 늘리기만 하므로
엔진 값이 단건 대기보다 짧아야 무장이 실제로 걸린다).

- 예산 30초: holder가 쥔 동안 여러 번 55P03을 맞고도 holder가 놓은 뒤 성공한다.
- 예산 0(종전 동작): 단건 대기 2초에 55P03으로 끝난다 — 같은 실행에서 전제가 성립함을 보인다.

세션 공유 DB(``dagster_runtime_engine``)를 쓰지만 행을 쓰지 않는다(빈 enrichment 적재도 fence를
잡는다 — advisory lock만).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

import pytest
from sqlalchemy.exc import DBAPIError

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.infra.db import make_async_engine, make_async_session_factory
from kortravelmap.infra.feature_repo import lock_feature_curation_write
from kortravelmap.infra.sqlstate import LOCK_NOT_AVAILABLE, sqlstate_of
from kortravelmap.settings import KorTravelMapSettings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

_HOLD_SECONDS = 8.0
_SHORT_ENGINE_SETTINGS = {"statement_timeout": "600000", "lock_timeout": "1000"}


@pytest.fixture
async def short_lock_engines(
    dagster_runtime_engine: AsyncEngine,
) -> AsyncIterator[list[AsyncEngine]]:
    dsn = dagster_runtime_engine.url.render_as_string(hide_password=False)
    engines = [
        make_async_engine(
            dsn, pool_size=1, max_overflow=0, server_settings=_SHORT_ENGINE_SETTINGS
        )
        for _ in range(2)
    ]
    try:
        yield engines
    finally:
        for engine in engines:
            await engine.dispose()


def _client(engine: AsyncEngine, *, total_seconds: int) -> AsyncKorTravelMapClient:
    settings = KorTravelMapSettings(
        feature_load_curation_lock_wait_seconds=2,
        feature_load_curation_lock_wait_total_seconds=total_seconds,
    )
    return AsyncKorTravelMapClient(engine, settings=settings)


async def test_a_load_behind_a_long_holder_reopens_and_succeeds(
    dagster_runtime_engine: AsyncEngine,
    short_lock_engines: list[AsyncEngine],
    caplog: pytest.LogCaptureFixture,
) -> None:
    reopening_engine, single_engine = short_lock_engines
    holding = asyncio.Event()
    released_at: list[float] = []

    async def _hold() -> None:
        async with make_async_session_factory(dagster_runtime_engine)() as session, session.begin():
            await lock_feature_curation_write(session)
            holding.set()
            await asyncio.sleep(_HOLD_SECONDS)
        released_at.append(time.monotonic())

    async def _timed(client: AsyncKorTravelMapClient) -> tuple[float, float, BaseException | None]:
        began = time.monotonic()
        try:
            await client.load_enrichment_links([])
        except DBAPIError as exc:
            return began, time.monotonic(), exc
        return began, time.monotonic(), None

    hold_task = asyncio.create_task(_hold())
    try:
        await asyncio.wait_for(holding.wait(), timeout=30)
        with caplog.at_level(logging.WARNING, logger="kortravelmap.client"):
            reopened, single = await asyncio.gather(
                _timed(_client(reopening_engine, total_seconds=30)),
                _timed(_client(single_engine, total_seconds=0)),
            )
        await hold_task
    finally:
        if not hold_task.done():
            hold_task.cancel()
        await asyncio.gather(hold_task, return_exceptions=True)

    began, ended, error = reopened
    assert error is None, f"다시 연 적재가 실패했다: {error!r}"
    # holder가 놓은 뒤에야 끝났다 — 단건 대기(2초)를 여러 번 넘겨 기다렸다.
    assert ended >= released_at[0]
    assert ended - began > 2 * 2.0
    reopen_logs = [r for r in caplog.records if "다시 연다" in r.getMessage()]
    assert reopen_logs, "다시 열기 로그가 없다 — 한 번의 대기로 잡았다면 전제가 틀렸다"

    began, ended, error = single
    assert error is not None
    assert sqlstate_of(error) == LOCK_NOT_AVAILABLE
    assert 1.5 < ended - began < 6.0
