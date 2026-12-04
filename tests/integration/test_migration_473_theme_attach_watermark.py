"""alembic 473(테마 붙임 apply 워터마크)를 판정이 있는 DB에 적용한다(T-F1-APPLY-WATERMARK).

472까지 올린 DB에 판정 있는 dataset 하나와 판정 없는 dataset 하나를 만든다. 473은 판정 있는
dataset에 판정의 최신 ``decided_at``을 워터마크로 옮기고(배포 직후 F1이 바뀌지 않는다), 판정 없는
dataset에는 행을 만들지 않는다(경계 없음 = 종전 ``-infinity``).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import pytest
from alembic.config import Config

from alembic import command
from kortravelmap.infra.db import normalize_async_dsn
from tests.integration._application_300_bootstrap import (
    alembic_schema_owner_role,
    bootstrapped_application_300_migrator_dsn,
)

pytestmark = pytest.mark.integration

_ROOT: Final = Path(__file__).resolve().parents[2]
_BEFORE: Final = "472_dedup_proximity_rule"
_AFTER: Final = "473_theme_attach_watermark"


def _with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{database}"))


async def _connect(url: str) -> Any:
    import asyncpg

    parts = urlsplit(url)
    return await asyncpg.connect(
        user=parts.username,
        password=parts.password,
        host=parts.hostname,
        port=parts.port,
        database=(parts.path or "/postgres").lstrip("/"),
    )


async def _admin_execute(url: str, statement: str) -> None:
    connection = await _connect(url)
    try:
        await connection.execute(statement)
    finally:
        await connection.close()


@pytest.fixture
async def db_at_472(pg_container: object) -> AsyncIterator[tuple[Config, str]]:
    """fresh DB를 배포 경로로 **472까지만** 올린다. (Config, superuser DSN)."""
    raw_dsn = pg_container.get_connection_url()  # type: ignore[attr-defined]
    database = f"tawm_{uuid4().hex}"
    await _admin_execute(raw_dsn, f'CREATE DATABASE "{database}"')
    superuser_dsn = _with_database(raw_dsn, database)
    config = Config(str(_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_ROOT / "alembic"))
    try:
        config.set_main_option(
            "sqlalchemy.url",
            await bootstrapped_application_300_migrator_dsn(normalize_async_dsn(superuser_dsn)),
        )
        with alembic_schema_owner_role():
            await asyncio.to_thread(command.upgrade, config, _BEFORE)
        yield config, superuser_dsn
    finally:
        await _admin_execute(raw_dsn, f'DROP DATABASE "{database}" WITH (FORCE)')


async def _dataset(connection: Any, key: str) -> int:
    return int(
        await connection.fetchval(
            "INSERT INTO provider_sync.provider_datasets "
            "(provider,dataset_key,display_name,source_kind) "
            "VALUES('map473-migration',$1,'473 migration','manual') "
            "RETURNING provider_dataset_id",
            key,
        )
    )


async def test_473_backfills_the_latest_decision_time_per_dataset(
    db_at_472: tuple[Config, str],
) -> None:
    config, superuser_dsn = db_at_472
    connection = await _connect(superuser_dsn)
    try:
        decided = await _dataset(connection, f"tawm-decided-{uuid4().hex[:8]}")
        undecided = await _dataset(connection, f"tawm-none-{uuid4().hex[:8]}")
        older = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
        latest = older + timedelta(hours=5)
        for natural_key, state, at in (("A", "ambiguous", older), ("B", "unresolved", latest)):
            await connection.execute(
                "INSERT INTO provider_sync.theme_attach_decisions (provider_dataset_id,"
                "natural_key,state,target_feature_id,rule_version,decided_at) "
                "VALUES($1,$2,$3,NULL,'test',$4)",
                decided,
                natural_key,
                state,
                at,
            )

        with alembic_schema_owner_role():
            await asyncio.to_thread(command.upgrade, config, _AFTER)

        assert (
            await connection.fetchval("SELECT version_num FROM public.alembic_version")
        ) == _AFTER
        rows = {
            int(row["provider_dataset_id"]): row["last_applied_at"]
            for row in await connection.fetch(
                "SELECT provider_dataset_id, last_applied_at "
                "FROM provider_sync.theme_attach_watermarks "
                "WHERE provider_dataset_id = ANY($1::bigint[])",
                [decided, undecided],
            )
        }
        assert rows == {decided: latest}
    finally:
        await connection.close()
