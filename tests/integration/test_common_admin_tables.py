"""alembic 488: 저장한 키와 수집 주기를 공용 모양의 표로 옮긴다. 값은 모두 시험용이다."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Final

import pytest
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command
from kortravelmap.infra.db import normalize_async_dsn
from kortravelmap.infra.provider_credentials import api_provider_keys, reset_provider_keys
from kortravelmap.settings import KorTravelMapSettings
from tests.integration._application_300_bootstrap import alembic_schema_owner_role
from tests.integration._revision_db import database_at_revision

pytestmark = pytest.mark.integration

_BEFORE: Final = "487_retire_forest_datasets"
_AFTER: Final = "488_common_admin_tables"
_NAME: Final = "data_go_kr_service_key"
# common admin-console §3: 옛 cryptography가 만든 고정 값. 새로 만든 값으로는 호환을 볼 수 없다.
_KEY: Final = "-__-AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxw="
_SEALED: Final = (
    "gAAAAABlU_EAAAAAAAAAAAAAAAAAAAAAAFBegPnI8womqYGWWCN08UKQ-vy7GAYhoIDpAZYmBGN0"
    "7DYEWv0U3KWBA3jvH-g_QQW-xDDn3yZvlVWIYuWUAZU="
)
_PLAIN: Final = "test-provider-key-0001"

_KEYS_SQL: Final = (
    "SELECT name, ciphertext, hint, updated_at, updated_by FROM ops.provider_credentials"
)
_CRONS_SQL: Final = (
    "SELECT schedule_name, cron_schedule, reason, updated_by, updated_at "
    "FROM ops.dagster_schedule_overrides ORDER BY schedule_name"
)


@pytest.fixture
async def db_at_487(pg_container: object) -> AsyncIterator[tuple[Config, Any, str]]:
    def upgrade(config: Config) -> None:
        command.upgrade(config, _BEFORE)

    async with database_at_revision(pg_container, upgrade) as opened:
        yield opened


async def _move(config: Config, target: str) -> None:
    run = command.upgrade if target == _AFTER else command.downgrade
    with alembic_schema_owner_role():
        await asyncio.to_thread(run, config, target)


async def test_stored_key_and_crons_survive_both_ways(
    db_at_487: tuple[Config, Any, str],
) -> None:
    config, connection, dsn = db_at_487
    await connection.execute(
        "INSERT INTO ops.provider_credentials (name, ciphertext, hint, updated_by) "
        "VALUES ($1, $2, '0001', 'admin')",
        _NAME,
        _SEALED,
    )
    await connection.execute(
        "INSERT INTO ops.dagster_schedule_overrides (schedule_name, cron_schedule, updated_by) "
        "VALUES ('a_schedule', '10 3 4 * *', 'admin'), ('b_schedule', '0 5 * * *', NULL)"
    )
    keys, crons = await connection.fetch(_KEYS_SQL), await connection.fetch(_CRONS_SQL)

    await _move(config, _AFTER)
    row = await connection.fetchrow(
        "SELECT key, ciphertext, hint, updated_at, updated_by FROM ops.provider_credentials"
    )
    assert tuple(row) == tuple(keys[0])
    engine = create_async_engine(normalize_async_dsn(dsn))
    try:
        # 환경 설정에는 다른 값을 둔다. 저장한 값을 그대로 읽어야 한다.
        store = api_provider_keys(
            engine,
            KorTravelMapSettings(
                _env_file=None,
                credential_encryption_key=SecretStr(_KEY),
                data_go_kr_service_key=SecretStr("env-test-value-0000"),
            ),
        )
        assert await store.get(_NAME) == _PLAIN
    finally:
        reset_provider_keys()
        await engine.dispose()
    settings = await connection.fetch(
        "SELECT schedule_name, cron, base_cron, revision, applied_revision, updated_by, updated_at "
        "FROM ops.dagster_schedule_settings ORDER BY schedule_name"
    )
    assert [tuple(item) for item in settings] == [
        ("a_schedule", "10 3 4 * *", "10 3 4 * *", 1, None, "admin", crons[0]["updated_at"]),
        ("b_schedule", "0 5 * * *", "0 5 * * *", 1, None, "migration", crons[1]["updated_at"]),
    ]
    # 기본값으로 되돌린 일정은 옛 표로 돌아가지 않는다.
    await connection.execute(
        "UPDATE ops.dagster_schedule_settings SET cron = NULL, revision = 2 "
        "WHERE schedule_name = 'b_schedule'"
    )

    await _move(config, _BEFORE)
    assert await connection.fetch(_KEYS_SQL) == keys
    restored = await connection.fetch(_CRONS_SQL)
    assert [tuple(item)[:2] for item in restored] == [("a_schedule", "10 3 4 * *")]
    assert restored[0]["updated_at"] == crons[0]["updated_at"]


async def test_plain_text_key_stops_the_migration(db_at_487: tuple[Config, Any, str]) -> None:
    config, connection, _dsn = db_at_487
    await connection.execute(
        "INSERT INTO ops.provider_credentials (name, ciphertext) VALUES ($1, 'not-sealed')", _NAME
    )
    with pytest.raises(Exception, match="ck_provider_credentials_ciphertext"):
        await _move(config, _AFTER)
    assert await connection.fetchval("SELECT version_num FROM alembic_version") == _BEFORE
    assert await connection.fetchval("SELECT name FROM ops.provider_credentials") == _NAME
