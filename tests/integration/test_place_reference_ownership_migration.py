"""alembic 490: 두 루틴과 별칭을 바꾸고, 되돌리면 489의 글자 그대로다."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Final

import pytest
from alembic.config import Config

from alembic import command
from kortravelmap.infra.feature_repo import search_alias_key
from tests.integration._application_300_bootstrap import alembic_schema_owner_role
from tests.integration._rev490 import module
from tests.integration._revision_db import database_at_revision

pytestmark = pytest.mark.integration

_BEFORE: Final = "489_public_api_key_limits"
_AFTER: Final = "490_place_reference_ownership"
_ALIASES = "SELECT alias, canonical_name, note FROM feature.feature_search_aliases ORDER BY alias"


@pytest.fixture
async def db_at_489(pg_container: object) -> AsyncIterator[tuple[Config, Any, str]]:
    def upgrade(config: Config) -> None:
        command.upgrade(config, _BEFORE)

    async with database_at_revision(pg_container, upgrade) as opened:
        yield opened


async def _move(config: Config, target: str) -> None:
    run = command.upgrade if target == _AFTER else command.downgrade
    with alembic_schema_owner_role():
        await asyncio.to_thread(run, config, target)


async def _routines(connection: Any) -> list[tuple[Any, ...]]:
    return [
        tuple(row)
        for row in await connection.fetch(
            "SELECT oid::regprocedure::text, prosrc, proowner, proacl::text, proconfig "
            "FROM pg_proc WHERE oid = ANY($1::text[]::regprocedure[]) ORDER BY 1",
            [module().PATCH_SIGNATURE, module().AUTHOR_SIGNATURE],
        )
    ]


async def test_upgrade_and_downgrade_restore_the_exact_previous_state(
    db_at_489: tuple[Config, Any, str],
) -> None:
    config, connection, _dsn = db_at_489
    kept = search_alias_key("울산 십리대숲")
    before = (await _routines(connection), await connection.fetch(_ALIASES))
    assert len(before[0]) == 2

    await _move(config, _AFTER)
    routines = await _routines(connection)
    assert all("transport_ref" in row[1] for row in routines)
    assert [row[2:] for row in routines] == [row[2:] for row in before[0]]
    seeded = {row[0]: row[1] for row in module().SIMNI_BAMBOO_ALIASES}
    assert set(seeded) == {search_alias_key("십리대숲"), kept}
    after = {row["alias"]: row["canonical_name"] for row in await connection.fetch(_ALIASES)}
    assert seeded.items() <= after.items()

    await _move(config, _BEFORE)
    assert (await _routines(connection), await connection.fetch(_ALIASES)) == before

    # 이미 있는 별칭은 덮지 않고, 되돌릴 때 지우지도 않는다.
    await connection.execute(
        "INSERT INTO feature.feature_search_aliases (alias, canonical_name, note) "
        "VALUES ($1, '운영자가 정한 이름', '운영')",
        kept,
    )
    mine = await connection.fetch(_ALIASES)
    await _move(config, _AFTER)
    await _move(config, _BEFORE)
    assert await connection.fetch(_ALIASES) == mine
