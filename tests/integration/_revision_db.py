"""migration 하나를 올리고 내려 볼 새 DB."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from alembic.config import Config

from kortravelmap.infra.db import normalize_async_dsn
from tests.integration._application_300_bootstrap import (
    alembic_schema_owner_role,
    bootstrapped_application_300_migrator_dsn,
)

_ROOT = Path(__file__).resolve().parents[2]


def _with_database(url: str, database: str) -> str:
    return urlunsplit(urlsplit(url)._replace(path=f"/{database}"))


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


@asynccontextmanager
async def database_at_revision(
    pg_container: object, upgrade: Callable[[Config], None]
) -> AsyncIterator[tuple[Config, Any, str]]:
    """새 DB에 ``upgrade``만 적용한다. (Config, superuser 연결, 그 DSN).

    어느 revision까지 올리는지는 부르는 쪽에 상수로 적는다(squash 경계 검사가 읽는다).
    """
    raw_dsn = pg_container.get_connection_url()  # type: ignore[attr-defined]
    database = f"revision_{uuid4().hex}"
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
            await asyncio.to_thread(upgrade, config)
        connection = await _connect(superuser_dsn)
        try:
            yield config, connection, superuser_dsn
        finally:
            await connection.close()
    finally:
        await _admin_execute(raw_dsn, f'DROP DATABASE "{database}" WITH (FORCE)')
