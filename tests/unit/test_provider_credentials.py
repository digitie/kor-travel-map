"""관리 화면에서 저장한 외부 서비스 키를 읽는 규칙. 값은 모두 시험용이다."""

from __future__ import annotations

import logging
import pickle
import re
from pathlib import Path

import psycopg
import pytest
from kortravelcommon.secrets import (
    SECRET_DECRYPT_FAILED,
    SECRET_KEY_MISSING,
    SecretCipher,
)
from pydantic import SecretStr, ValidationError

from kortravelmap.infra import provider_credentials as credentials
from kortravelmap.settings import CREDENTIAL_KEY_ENV, KorTravelMapSettings

pytestmark = pytest.mark.unit

_DATA = "data_go_kr_service_key"
_SEOUL = "seoul_open_data_api_key"
_STORED = "stored-test-value-0001"
_DSN = SecretStr("postgresql+asyncpg://user:secret@db.invalid/map")
# kor-travel-common admin-console §3: cryptography 50.0.2가 만든 고정 값. 두 key는 같은 32바이트다.
_LEGACY_KEYS = (
    "+//+AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxw=",
    "-__-AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxw=",
)
_LEGACY_SEALED = (
    "gAAAAABlU_EAAAAAAAAAAAAAAAAAAAAAAJ-gndoNssKi0oV0NUH9ayzMxWcU3a8zARZzIOEQ6vcQ"
    "gKcaQJyReJWne6m4ErZUPGmvpfAe-lbVY68siTRk74o="
)
_LEGACY_PLAIN = "시험용-provider-키"


@pytest.fixture(autouse=True)
def _empty_cache() -> object:
    credentials.credential_cache.clear()
    yield
    credentials.credential_cache.clear()


def _settings(**overrides: object) -> KorTravelMapSettings:
    values: dict[str, object] = {
        "pg_dsn": _DSN,
        "credential_encryption_key": None,
        _DATA: SecretStr("env-value"),
        _SEOUL: None,
    }
    values.update(overrides)
    return KorTravelMapSettings(_env_file=None, **values)


def _rows(monkeypatch: pytest.MonkeyPatch, rows: list[tuple[str, str]]) -> list[str]:
    calls: list[str] = []

    def read(dsn: str) -> list[tuple[str, str]]:
        calls.append(dsn)
        return rows

    monkeypatch.setattr(credentials, "_read_rows_sync", read)
    return calls


def _value(settings: KorTravelMapSettings, name: str) -> str | None:
    secret = credentials.effective_credential(settings, name)
    return secret.get_secret_value() if secret is not None else None


def test_stored_value_wins_and_missing_row_uses_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = SecretCipher.generate_key()
    rows = [(_SEOUL, SecretCipher([key]).encrypt(_STORED)), ("unknown_name", "x")]
    calls = _rows(monkeypatch, rows)
    settings = _settings(credential_encryption_key=SecretStr(key))
    assert _value(settings, _SEOUL) == _STORED
    assert _value(settings, _DATA) == "env-value"
    # 호출마다 DB를 읽지 않는다. 바꾼 뒤에는 다시 읽는다.
    assert len(calls) == 1
    rows.clear()
    credentials.credential_cache.invalidate()
    assert _value(settings, _SEOUL) is None
    assert len(calls) == 2


def test_process_opens_only_the_keys_it_uses(monkeypatch: pytest.MonkeyPatch) -> None:
    key = SecretCipher.generate_key()
    token = SecretCipher([key]).encrypt(_STORED)
    _rows(monkeypatch, [(_DATA, token), ("place_research_api_key", token)])
    settings = _settings(credential_encryption_key=SecretStr(key))
    assert set(credentials.credential_cache.load_sync(settings).values) == {_DATA}
    with pytest.raises(KeyError):
        credentials.effective_credential(settings, "place_research_api_key")


def test_new_value_is_read_after_the_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    key = SecretCipher.generate_key()
    now = 1_000.0
    monkeypatch.setattr(credentials, "monotonic", lambda: now)
    rows: list[tuple[str, str]] = []
    _rows(monkeypatch, rows)
    settings = _settings(credential_encryption_key=SecretStr(key))
    assert _value(settings, _DATA) == "env-value"
    rows.append((_DATA, SecretCipher([key]).encrypt(_STORED)))
    now += credentials.REFRESH_TTL_SECONDS - 1
    assert _value(settings, _DATA) == "env-value"
    now += 1
    assert _value(settings, _DATA) == _STORED


@pytest.mark.parametrize(
    ("configured", "code"),
    [(None, SECRET_KEY_MISSING), (SecretCipher.generate_key(), SECRET_DECRYPT_FAILED)],
    ids=["no-key", "other-key"],
)
def test_unreadable_value_never_falls_back_to_the_environment(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    configured: str | None,
    code: str,
) -> None:
    token = SecretCipher([SecretCipher.generate_key()]).encrypt(_STORED)
    _rows(monkeypatch, [(_DATA, token)])
    settings = _settings(
        credential_encryption_key=SecretStr(configured) if configured else None,
        **{_SEOUL: SecretStr("seoul-env")},
    )
    with caplog.at_level(logging.WARNING), pytest.raises(
        credentials.ProviderCredentialUnreadable
    ) as caught:
        credentials.effective_credential(settings, _DATA)
    assert caught.value.code == code
    assert pickle.loads(pickle.dumps(caught.value)).code == code
    # 읽을 수 없는 키만 막는다.
    assert _value(settings, _SEOUL) == "seoul-env"
    exposed = f"{caught.value!s} {caplog.text}"
    assert code in caplog.text
    for secret in (_STORED, token, "env-value"):
        assert secret not in exposed


def test_first_read_failure_stops_and_later_failure_keeps_the_last_value(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    key = SecretCipher.generate_key()
    settings = _settings(credential_encryption_key=SecretStr(key))

    def broken(_dsn: str) -> list[tuple[str, str]]:
        raise psycopg.OperationalError("connection to postgresql://user:secret@db.invalid failed")

    monkeypatch.setattr(credentials, "_read_rows_sync", broken)
    with pytest.raises(credentials.ProviderCredentialsUnavailable) as caught:
        credentials.effective_credential(settings, _DATA)
    _rows(monkeypatch, [(_DATA, SecretCipher([key]).encrypt(_STORED))])
    assert _value(settings, _DATA) == _STORED
    credentials.credential_cache.invalidate()
    monkeypatch.setattr(credentials, "_read_rows_sync", broken)
    assert _value(settings, _DATA) == _STORED
    assert "secret@db" not in f"{caught.value} {caught.value.__cause__} {caplog.text}"


def test_without_a_database_only_the_environment_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _rows(monkeypatch, [])
    assert _value(_settings(pg_dsn=None), _DATA) == "env-value"
    assert calls == []


@pytest.mark.parametrize("key", _LEGACY_KEYS)
def test_value_sealed_by_the_previous_cryptography_is_read(
    monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, key)
    settings = KorTravelMapSettings(_env_file=None, pg_dsn=_DSN)
    _rows(monkeypatch, [(_DATA, _LEGACY_SEALED)])
    assert _value(settings, _DATA) == _LEGACY_PLAIN


def test_encryption_key_setting() -> None:
    assert CREDENTIAL_KEY_ENV == "KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY"
    assert credentials.credential_cipher(_settings()) is None
    first, second = SecretCipher.generate_key(), SecretCipher.generate_key()
    settings = _settings(credential_encryption_key=SecretStr(f"{first},{second}"))
    cipher = credentials.credential_cipher(settings)
    assert cipher is not None
    assert cipher.key_count == 2
    assert first not in repr(settings)
    with pytest.raises(ValidationError) as caught:
        _settings(credential_encryption_key=SecretStr("not-a-valid-key"))
    assert CREDENTIAL_KEY_ENV in str(caught.value)
    assert "not-a-valid-key" not in str(caught.value)


def test_empty_encryption_key_starts_without_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, "")
    assert KorTravelMapSettings(_env_file=None).credential_encryption_key is None


def test_update_is_validated_without_echoing_values() -> None:
    normalize = credentials.normalize_provider_credential_update
    assert normalize({_DATA: f"  {_STORED} ", _SEOUL: " "}, []) == ({_DATA: _STORED}, [])
    assert normalize({}, [_DATA, _DATA]) == ({}, [_DATA])
    for values, clear in (
        ({"pasted-secret-value": "x"}, []),
        ({}, ["pasted-secret-value"]),
        ({_DATA: "pasted-secret-value with space"}, []),
        ({_DATA: "short"}, []),
        ({_DATA: _STORED}, [_DATA]),
    ):
        with pytest.raises(credentials.InvalidProviderCredentialUpdate) as caught:
            normalize(values, clear)
        assert "pasted-secret-value" not in str(caught.value)


def test_snapshot_repr_hides_values() -> None:
    snapshot = credentials.CredentialSnapshot({_DATA: _STORED}, {_SEOUL: SECRET_KEY_MISSING})
    assert _STORED not in repr(snapshot)


def test_every_credential_is_a_setting() -> None:
    for item in credentials.PROVIDER_CREDENTIALS:
        assert item.name in KorTravelMapSettings.model_fields
        assert item.env_var == f"KOR_TRAVEL_MAP_{item.name.upper()}"


def test_dagster_reads_stored_credentials_only_through_the_resolver() -> None:
    """설정 필드를 바로 읽으면 관리 화면에서 저장한 값을 놓친다."""
    root = Path(__file__).resolve().parents[2]
    direct = re.compile(
        r"\.(?:" + "|".join(sorted(credentials.PROVIDER_CREDENTIAL_NAMES)) + r")\b"
    )
    found = [
        f"{path.name}:{number}"
        for path in sorted((root / "packages/kor-travel-map-dagster/src").rglob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if direct.search(line)
    ]
    assert found == []
