"""alembic 461을 **데이터가 있는** ``source_entities``에 적용한다(#1575 재리뷰).

460까지 올린 DB에 원천 entity 행을 넣고 461을 적용한다 — 기존 행은 철회 열이 NULL로 남고, 두
CHECK가 ``VALIDATE``까지 끝나며(``convalidated``), 모양이 어긋난 쓰기는 거부된다.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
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
_BEFORE: Final = "460_visitor_info_provider_owned"
_AFTER: Final = "461_source_entity_withdrawal"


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
async def db_at_460(pg_container: object) -> AsyncIterator[tuple[Config, str]]:
    """fresh DB를 배포 경로로 **460까지만** 올린다. (Config, superuser DSN)."""
    raw_dsn = pg_container.get_connection_url()  # type: ignore[attr-defined]
    database = f"withdrawal_{uuid4().hex}"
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


async def test_461_applies_to_populated_source_entities(db_at_460: tuple[Config, str]) -> None:
    config, superuser_dsn = db_at_460
    connection = await _connect(superuser_dsn)
    try:
        dataset_id = int(
            await connection.fetchval(
                "SELECT provider_dataset_id FROM provider_sync.provider_datasets "
                "WHERE is_active ORDER BY provider_dataset_id LIMIT 1"
            )
        )
        await connection.execute(
            """
            INSERT INTO provider_sync.source_entities (
                source_entity_key, provider_dataset_id, source_entity_type, source_entity_id,
                first_seen_at, last_seen_at
            )
            SELECT 'se_mig461_' || n, $1, 'mig461', 'id-' || n, now(), now()
            FROM generate_series(1, 500) AS n
            """,
            dataset_id,
        )

        with alembic_schema_owner_role():
            await asyncio.to_thread(command.upgrade, config, _AFTER)

        assert (
            await connection.fetchval("SELECT version_num FROM public.alembic_version")
        ) == _AFTER
        assert await connection.fetchval(
            "SELECT count(*) FROM provider_sync.source_entities "
            "WHERE source_entity_type = 'mig461' "
            "AND withdrawn_at IS NULL AND withdrawal_reason IS NULL"
        ) == 500
        validated = await connection.fetch(
            "SELECT conname, convalidated FROM pg_constraint "
            "WHERE conrelid = 'provider_sync.source_entities'::regclass "
            "AND conname LIKE 'ck_source_entities_withdrawal_%' ORDER BY conname"
        )
        assert [(row["conname"], row["convalidated"]) for row in validated] == [
            ("ck_source_entities_withdrawal_reason", True),
            ("ck_source_entities_withdrawal_shape", True),
        ]
        # 모양이 어긋난 쓰기(시각만·알 수 없는 사유)는 거부된다.
        with pytest.raises(Exception, match="ck_source_entities_withdrawal_shape"):
            await connection.execute(
                "UPDATE provider_sync.source_entities SET withdrawn_at = now() "
                "WHERE source_entity_key = 'se_mig461_1'"
            )
        with pytest.raises(Exception, match="ck_source_entities_withdrawal_reason"):
            await connection.execute(
                "UPDATE provider_sync.source_entities "
                "SET withdrawn_at = now(), withdrawal_reason = 'nope' "
                "WHERE source_entity_key = 'se_mig461_1'"
            )
        await connection.execute(
            "UPDATE provider_sync.source_entities "
            "SET withdrawn_at = now(), withdrawal_reason = 'provider_tombstone' "
            "WHERE source_entity_key = 'se_mig461_1'"
        )
    finally:
        await connection.close()
