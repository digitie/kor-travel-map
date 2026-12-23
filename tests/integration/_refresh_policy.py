"""갱신 정책 표를 비우는 시험이 migration이 넣은 행을 되살리게 한다."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


@asynccontextmanager
async def refresh_policies_preserved(engine: AsyncEngine) -> AsyncIterator[None]:
    """정책 표를 비우는 시험이 끝나면 migration이 넣은 행을 되살린다.

    행이 없으면 켜진 것으로 본다. 되살리지 않으면 뒤에 도는 파일에서 꺼 둔 자료가 켜져 보인다.
    """
    async with engine.connect() as connection:
        rows = await connection.scalar(
            text(
                "SELECT coalesce(jsonb_agg(to_jsonb(policy)), '[]'::jsonb)::text"
                " FROM ops.provider_refresh_policies AS policy"
            )
        )
    try:
        yield
    finally:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM ops.provider_refresh_policies"))
            await connection.execute(
                text(
                    "INSERT INTO ops.provider_refresh_policies"
                    " SELECT * FROM jsonb_populate_recordset("
                    "NULL::ops.provider_refresh_policies, CAST(:rows AS jsonb))"
                ),
                {"rows": rows},
            )
