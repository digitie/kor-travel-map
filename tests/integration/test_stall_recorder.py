"""실패한 시험의 예외에 대기 기록이 실제로 남는지 확인한다."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from tests.integration._stall_recorder import record_stalls

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


async def test_failure_carries_database_waits_and_process_stalls(
    migrated_engine: AsyncEngine,
) -> None:
    with pytest.raises(RuntimeError) as caught:  # noqa: PT012 -- 기록할 상황을 안에서 만든다
        async with record_stalls(migrated_engine):
            async with migrated_engine.connect() as connection:
                await connection.execute(text("SELECT pg_sleep(0.2)"))
            time.sleep(0.1)  # noqa: ASYNC251 -- event loop를 일부러 멈춘다
            async with migrated_engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            raise RuntimeError("시험용 실패")
    (note,) = caught.value.__notes__
    assert "PgSleep" in note
    assert "event loop late" in note
    assert "host " in note
    assert "container " in note


async def test_success_adds_nothing(migrated_engine: AsyncEngine) -> None:
    async with record_stalls(migrated_engine), migrated_engine.connect() as connection:
        assert await connection.scalar(text("SELECT 1")) == 1
