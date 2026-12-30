"""alembic 489: 이미 발급한 키는 그대로 쓰이고, 조건을 건 키가 있으면 되돌리지 않는다."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Final

import pytest
from alembic.config import Config
from kortravelcommon.external_keys.runtime import ApiKeyRejected, PublicApiKeys
from kortravelcommon.external_keys.store import (
    hash_public_api_key,
    issue_public_api_key,
    list_public_api_keys,
    revoke_public_api_key,
)
from kortravelmap.api.public_keys import EXTERNAL_READ, PUBLIC_API_KEY_TABLES
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.requests import Request
from starlette.routing import Route

from alembic import command
from kortravelmap.infra.db import normalize_async_dsn
from tests.integration._application_300_bootstrap import alembic_schema_owner_role
from tests.integration._revision_db import database_at_revision

pytestmark = pytest.mark.integration

_BEFORE: Final = "488_common_admin_tables"
_AFTER: Final = "489_public_api_key_limits"
_OLD: Final = "issued-before-the-migration-0001"
_REVOKED: Final = "revoked-before-the-migration-0002"


def _browser_request(value: str, origin: str) -> Request:
    path = "/v1/categories"
    return Request(
        {
            "type": "http",
            "method": "GET",
            "route": Route(path, lambda _: None),
            "path": path,
            "query_string": f"key={value}".encode(),
            "headers": [(b"origin", origin.encode())],
        }
    )


@pytest.fixture
async def db_at_488(pg_container: object) -> AsyncIterator[tuple[Config, Any, str]]:
    def upgrade(config: Config) -> None:
        command.upgrade(config, _BEFORE)

    async with database_at_revision(pg_container, upgrade) as opened:
        yield opened


async def _move(config: Config, target: str) -> None:
    run = command.upgrade if target == _AFTER else command.downgrade
    with alembic_schema_owner_role():
        await asyncio.to_thread(run, config, target)


async def test_issued_keys_keep_working_and_conditions_block_the_way_back(
    db_at_488: tuple[Config, Any, str],
) -> None:
    config, connection, dsn = db_at_488
    await connection.execute(
        "INSERT INTO ops.public_api_keys (key_hash, key_hint, label, created_by) "
        "VALUES ($1, 'aaaaaa', NULL, 'admin')",
        hash_public_api_key(_OLD),
    )
    await connection.execute(
        "INSERT INTO ops.public_api_keys "
        "(key_hash, key_hint, state, revoked_at, revoked_by) "
        "VALUES ($1, 'bbbbbb', 'revoked', now(), 'admin')",
        hash_public_api_key(_REVOKED),
    )
    before = await connection.fetch("SELECT * FROM ops.public_api_keys ORDER BY key_hint")

    await _move(config, _AFTER)
    engine = create_async_engine(normalize_async_dsn(dsn))
    try:
        keys = PublicApiKeys(engine, PUBLIC_API_KEY_TABLES)
        assert await keys.refresh()
        # 헤더로만 받는 것은 지금과 같고, 만료와 한도는 없다.
        assert keys.authenticate(_OLD, operation="/v1/features").scopes == {"public:read"}
        with pytest.raises(ApiKeyRejected) as refused:
            keys.authenticate(_REVOKED)
        assert refused.value.reason == "invalid"
        async with engine.begin() as writer:
            limited = await issue_public_api_key(
                writer, PUBLIC_API_KEY_TABLES, label="한도", created_by="admin",
                per_minute=None, per_day=1,
            )
            origin = "https://maps.example"
            browser = await issue_public_api_key(
                writer, PUBLIC_API_KEY_TABLES, label="지도", created_by="admin",
                per_minute=10, per_day=100, sites=[origin],
            )
        assert await keys.refresh()
        # 이관 전 키(NULL)와 새 서버 키(빈 배열)는 허용 출처에서도 주소로 쓸 수 없다.
        for value in (_OLD, limited.value):
            with pytest.raises(ApiKeyRejected) as denied:
                EXTERNAL_READ.check(_browser_request(value, origin), keys)
            assert denied.value.reason == "query"
        with pytest.raises(ApiKeyRejected) as wrong_site:
            EXTERNAL_READ.check(_browser_request(browser.value, origin + ".invalid"), keys)
        assert wrong_site.value.reason == "site"
        caller = EXTERNAL_READ.check(_browser_request(browser.value, origin), keys)
        assert caller.scopes == {"public:read"}
        keys.authenticate(limited.value)
        with pytest.raises(ApiKeyRejected) as refused:
            keys.authenticate(limited.value)
        assert refused.value.reason == "limit"
        assert await keys.flush()
        async with engine.connect() as reader:
            listed = await list_public_api_keys(reader, PUBLIC_API_KEY_TABLES, limit=10)
        today = {item.key_hint: (item.today_requests, item.today_limited) for item in listed}
        assert today["aaaaaa"] == (1, 0)
        assert today[limited.record.key_hint] == (1, 1)

        with pytest.raises(Exception, match="제한이 있는 키를 먼저 폐기하세요"):
            await _move(config, _BEFORE)
        assert await connection.fetchval("SELECT version_num FROM alembic_version") == _AFTER
        async with engine.begin() as writer:
            assert await revoke_public_api_key(
                writer, PUBLIC_API_KEY_TABLES, limited.record.id, revoked_by="admin"
            )
            assert await revoke_public_api_key(
                writer, PUBLIC_API_KEY_TABLES, browser.record.id, revoked_by="admin"
            )
        assert await keys.refresh()
        with pytest.raises(ApiKeyRejected) as revoked:
            EXTERNAL_READ.check(_browser_request(browser.value, origin), keys)
        assert revoked.value.reason == "invalid"
    finally:
        await engine.dispose()

    await _move(config, _BEFORE)
    after = await connection.fetch(
        "SELECT * FROM ops.public_api_keys WHERE key_hint IN ('aaaaaa', 'bbbbbb') ORDER BY key_hint"
    )
    assert [dict(row) for row in after] == [dict(row) for row in before]
