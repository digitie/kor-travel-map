"""head에서 꺼져 있는 갱신 정책을 시험 동안만 켠다.

485가 forest로 옮기는 자료 12개의 정책을 끈다. 그 자료로 적재 경로를 확인하는 시험은 정책을
켜지 않으면 본문에 닿기 전에 건너뛴다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_SET_SQL = text(
    """
    UPDATE ops.provider_refresh_policies AS policy
       SET enabled = :enabled, revision = policy.revision + 1, updated_at = now()
      FROM provider_sync.provider_datasets AS dataset
     WHERE dataset.provider_dataset_id = policy.provider_dataset_id
       AND dataset.dataset_key = ANY(CAST(:dataset_keys AS text[]))
       AND policy.enabled <> :enabled
    RETURNING dataset.dataset_key
    """
)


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


@asynccontextmanager
async def refresh_policies_enabled(
    engine: AsyncEngine, dataset_keys: Collection[str]
) -> AsyncIterator[None]:
    """꺼진 정책을 켜고 끝나면 되돌린다. 이미 켜진 자료가 있으면 실패한다."""

    async def _set(enabled: bool) -> set[str]:
        async with engine.begin() as connection:
            rows = await connection.scalars(
                _SET_SQL, {"enabled": enabled, "dataset_keys": sorted(dataset_keys)}
            )
            return set(rows)

    assert await _set(True) == set(dataset_keys)
    try:
        yield
    finally:
        await _set(False)
