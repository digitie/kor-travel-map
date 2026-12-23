"""외부 서비스 키의 저장·사용·삭제를 실제 DB와 runtime 역할로 확인한다. 값은 모두 시험용이다."""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from kortravelcommon.secrets import SecretCipher, SecretDecryptError
from kortravelmap.api import db as api_db
from kortravelmap.api.admin_roles import ADMIN_ROLES_HEADER
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import ADMIN_ACTOR_HEADER, ADMIN_PROXY_SECRET_HEADER
from kortravelmap.api.settings import ApiSettings
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from kortravelmap.infra import provider_credentials as credentials
from kortravelmap.settings import CREDENTIAL_KEY_ENV, KorTravelMapSettings

pytestmark = pytest.mark.integration

_NAME = "data_go_kr_service_key"
_ENV = "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY"
_FIRST = "first-test-value-1111"
_SECOND = "second-test-value-2222"
_ENV_VALUE = "env-test-value-0000"
_PATH = "/v1/admin/settings"
_PROXY_SECRET = "proxy-secret"


@pytest.fixture
async def client(
    api_runtime_engine: AsyncEngine,
    migrated_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setattr(api_db, "_get_engine", lambda: api_runtime_engine)
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, SecretCipher.generate_key())
    monkeypatch.setenv(_ENV, _ENV_VALUE)
    monkeypatch.setenv(
        "KOR_TRAVEL_MAP_PG_DSN", api_runtime_engine.url.render_as_string(hide_password=False)
    )
    credentials.credential_cache.clear()
    app = create_app(
        ApiSettings(
            admin_proxy_secret=SecretStr(_PROXY_SECRET),
            public_api_key_required=False,
            vworld_api_key=None,
        )
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test", headers=_headers("admin")
        ) as http:
            yield http
    finally:
        credentials.credential_cache.clear()
        async with migrated_engine.begin() as connection:
            await connection.execute(text("DELETE FROM ops.provider_credentials"))
            await connection.execute(text("DELETE FROM ops.provider_credential_events"))


def _headers(role: str) -> dict[str, str]:
    return {
        ADMIN_ACTOR_HEADER: "tester",
        ADMIN_PROXY_SECRET_HEADER: _PROXY_SECRET,
        ADMIN_ROLES_HEADER: role,
    }


async def _save(client: httpx.AsyncClient, value: str) -> httpx.Response:
    return await client.patch(_PATH, json={"provider_credentials": {_NAME: value}})


def _item(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    items = response.json()["data"]["provider_credentials"]
    return next(item for item in items if item["name"] == _NAME)


def _used() -> str | None:
    """Dagster 작업이 외부 호출 직전에 읽는 값."""
    secret = credentials.effective_credential(KorTravelMapSettings(_env_file=None), _NAME)
    return secret.get_secret_value() if secret is not None else None


async def test_save_use_replace_and_clear(
    client: httpx.AsyncClient, migrated_engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    before = _item(await client.get(_PATH))
    assert (before["source"], before["status"]["configured"]) == ("env", True)
    assert _used() == _ENV_VALUE

    bodies = []
    for value in (_FIRST, _SECOND):
        response = await _save(client, value)
        bodies.append(response.text)
        saved = _item(response)
        assert saved["source"] == "db"
        assert saved["status"] == {"configured": True, "hint": value[-4:], "error": None}
        assert saved["updated_by"] == "tester"
        assert _used() == value
        async with migrated_engine.connect() as connection:
            row = (
                await connection.execute(
                    text("SELECT ciphertext, hint FROM ops.provider_credentials")
                )
            ).one()
        assert value not in row.ciphertext

    # 빈 값은 지금 값을 둔다.
    assert _item(await _save(client, " "))["source"] == "db"
    assert _used() == _SECOND

    response = await client.patch(_PATH, json={"clear_provider_credentials": [_NAME]})
    bodies.append(response.text)
    assert _item(response)["source"] == "env"
    assert _used() == _ENV_VALUE
    async with migrated_engine.connect() as connection:
        events = (
            await connection.execute(
                text(
                    "SELECT name, action, actor FROM ops.provider_credential_events "
                    "ORDER BY occurred_at"
                )
            )
        ).all()
    assert [tuple(event) for event in events] == [
        (_NAME, "set", "tester"),
        (_NAME, "set", "tester"),
        (_NAME, "clear", "tester"),
    ]
    exposed = " ".join([*bodies, caplog.text])
    for value in (_FIRST, _SECOND, _ENV_VALUE, row.ciphertext):
        assert value not in exposed


async def test_missing_or_wrong_encryption_key(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await _save(client, _FIRST)).status_code == 200
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, "")
    denied = await _save(client, _SECOND)
    assert denied.status_code == 503
    assert denied.json()["code"] == "SECRET_KEY_MISSING"
    assert _SECOND not in denied.text
    status = await client.get(_PATH)
    assert status.json()["data"]["writable"] is False
    assert _item(status)["status"] == {
        "configured": True,
        "hint": _FIRST[-4:],
        "error": "SECRET_KEY_MISSING",
    }

    monkeypatch.setenv(CREDENTIAL_KEY_ENV, SecretCipher.generate_key())
    assert _item(await client.get(_PATH))["status"]["error"] == "SECRET_DECRYPT_FAILED"
    with pytest.raises(credentials.ProviderCredentialUnreadable):
        _used()
    # 삭제하고 다시 저장하면 이어서 쓸 수 있다.
    cleared = await client.patch(_PATH, json={"clear_provider_credentials": [_NAME]})
    assert _item(cleared)["source"] == "env"
    assert (await _save(client, _SECOND)).status_code == 200
    assert _used() == _SECOND


async def test_only_admin_can_write_and_bad_input_is_not_echoed(
    client: httpx.AsyncClient, migrated_engine: AsyncEngine
) -> None:
    body = {"provider_credentials": {_NAME: _FIRST}}
    for role in ("viewer", "operator"):
        assert (await client.patch(_PATH, json=body, headers=_headers(role))).status_code == 403
        assert (await client.get(_PATH, headers=_headers(role))).status_code == 200
    anonymous = {ADMIN_PROXY_SECRET_HEADER: "wrong"}
    assert (await client.patch(_PATH, json=body, headers=anonymous)).status_code in {401, 403}
    for bad in (
        {"provider_credentials": {_NAME: f"{_FIRST} {_SECOND}"}},
        {"provider_credentials": {_FIRST: _SECOND}},
        {"provider_credentials": {_FIRST: {"value": _SECOND}}},
        {"provider_credentials": [_FIRST]},
        {"clear_provider_credentials": [_FIRST]},
        {_FIRST: _SECOND},
    ):
        response = await client.patch(_PATH, json=bad)
        assert response.status_code == 422, response.text
        assert _FIRST not in response.text
        assert _SECOND not in response.text
    async with migrated_engine.connect() as connection:
        count = await connection.scalar(text("SELECT count(*) FROM ops.provider_credentials"))
    assert count == 0


async def test_crossed_updates_do_not_deadlock(
    api_runtime_engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    """저장과 삭제가 서로 엇갈린 두 요청도 같은 순서로 잠근다."""
    other = "seoul_open_data_api_key"
    body = {"provider_credentials": {_NAME: _FIRST, other: _FIRST}}
    assert (await client.patch(_PATH, json=body)).status_code == 200
    for _ in range(10):
        responses = await asyncio.gather(
            client.patch(
                _PATH,
                json={
                    "provider_credentials": {_NAME: _SECOND},
                    "clear_provider_credentials": [other],
                },
            ),
            client.patch(
                _PATH,
                json={
                    "provider_credentials": {other: _SECOND},
                    "clear_provider_credentials": [_NAME],
                },
            ),
        )
        assert [response.status_code for response in responses] == [200, 200]


async def test_write_failure_hides_the_ciphertext(
    client: httpx.AsyncClient, migrated_engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    """PostgreSQL은 제약을 어긴 행 전체를 오류 문구에 적는다. 로그와 응답에는 종류만 남는다."""
    async with migrated_engine.begin() as connection:
        await connection.execute(
            text(
                "ALTER TABLE ops.provider_credentials "
                "ADD CONSTRAINT ck_test_reject CHECK (name = 'none') NOT VALID"
            )
        )
    try:
        with pytest.raises(credentials.ProviderCredentialWriteError) as caught:
            await _save(client, _FIRST)
        exposed = "".join(traceback.format_exception(caught.value)) + caplog.text
        assert "sqlstate=23514" in exposed
        for secret in (_FIRST, "gAAAA", "Failing row"):
            assert secret not in exposed
    finally:
        async with migrated_engine.begin() as connection:
            await connection.execute(
                text("ALTER TABLE ops.provider_credentials DROP CONSTRAINT ck_test_reject")
            )


async def test_lock_timeout_asks_to_retry(
    api_runtime_engine: AsyncEngine, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await _save(client, _FIRST)).status_code == 200
    impatient = create_async_engine(
        api_runtime_engine.url, connect_args={"server_settings": {"lock_timeout": "200ms"}}
    )
    monkeypatch.setattr(api_db, "_get_engine", lambda: impatient)
    try:
        async with AsyncSession(api_runtime_engine) as holder:
            await holder.execute(text("SELECT 1 FROM ops.provider_credentials FOR UPDATE"))
            response = await _save(client, _SECOND)
    finally:
        await impatient.dispose()
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "LOCK_TIMEOUT"
    assert response.headers["Retry-After"] == "5"
    assert _used() == _FIRST


async def test_rotate_reseals_with_the_first_key(
    api_runtime_engine: AsyncEngine, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = KorTravelMapSettings(_env_file=None).credential_encryption_key
    assert old is not None
    assert (await _save(client, _FIRST)).status_code == 200
    new = SecretCipher.generate_key()
    sessions = async_sessionmaker(api_runtime_engine)
    with pytest.raises(SecretDecryptError):
        async with sessions.begin() as session:
            await credentials.rotate_provider_credentials(
                session, SecretCipher([new]), actor="test"
            )
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, f"{new},{old.get_secret_value()}")
    assert await credentials._rotate_main() == 1
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, new)
    assert _used() == _FIRST


async def test_api_process_reads_the_stored_key(
    api_runtime_engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    sessions = async_sessionmaker(api_runtime_engine)
    settings = KorTravelMapSettings(_env_file=None, place_research_api_key=None)
    name = "place_research_api_key"
    snapshot = await credentials.credential_cache.load(sessions, settings)
    assert snapshot.resolve(settings, name) is None
    response = await client.patch(_PATH, json={"provider_credentials": {name: _FIRST}})
    assert response.status_code == 200, response.text
    secret = (await credentials.credential_cache.load(sessions, settings)).resolve(settings, name)
    assert secret is not None
    assert secret.get_secret_value() == _FIRST


async def test_runtime_role_cannot_rewrite_the_change_log(
    api_runtime_engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    assert (await _save(client, _FIRST)).status_code == 200
    for statement in (
        "UPDATE ops.provider_credential_events SET actor = 'other'",
        "DELETE FROM ops.provider_credential_events",
    ):
        async with AsyncSession(api_runtime_engine) as session:
            with pytest.raises(DBAPIError, match="permission denied"):
                await session.execute(text(statement))
