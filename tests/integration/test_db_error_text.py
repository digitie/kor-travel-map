"""DB 오류 문장에는 조회 값이 없다. 오류 문장은 기록과 실패 이력에 그대로 남는다."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


async def test_a_db_error_names_the_query_but_not_its_values(pg_engine: AsyncEngine) -> None:
    async with pg_engine.connect() as connection:
        with pytest.raises(DBAPIError) as caught:
            await connection.execute(
                text("SELECT 1 / (length(:q) - length(:q))"), {"q": "가짜 검색어"}
            )
    message = str(caught.value)
    assert "division by zero" in message
    assert "SELECT 1 /" in message
    assert "가짜 검색어" not in message
