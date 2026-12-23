"""관리 화면에서 바꾸는 외부 서비스 키의 이름과 연결. 값은 모두 시험용이다.

저장과 읽기의 규칙은 공용 계약 시험이 실제 DB로 본다(``tests/integration/test_provider_credentials.py``).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kortravelcommon.provider_keys import ProviderKeys, ProviderKeyUnavailable
from kortravelcommon.secrets import SecretCipher
from pydantic import SecretStr, ValidationError
from sqlalchemy.exc import OperationalError

from kortravelmap.infra import provider_credentials as credentials
from kortravelmap.settings import CREDENTIAL_KEY_ENV, KorTravelMapSettings

pytestmark = pytest.mark.unit

_DATA = "data_go_kr_service_key"
_SEOUL = "seoul_open_data_api_key"
_DSN = SecretStr("postgresql+asyncpg://user:secret@db.invalid/map")


@pytest.fixture(autouse=True)
def _empty_store() -> Iterator[None]:
    credentials.reset_provider_keys()
    yield
    credentials.reset_provider_keys()


def _settings(**overrides: object) -> KorTravelMapSettings:
    values: dict[str, object] = {
        "pg_dsn": _DSN,
        "credential_encryption_key": None,
        _DATA: SecretStr("env-value"),
        _SEOUL: None,
    }
    values.update(overrides)
    return KorTravelMapSettings(_env_file=None, **values)


def _value(settings: KorTravelMapSettings, name: str) -> str | None:
    secret = credentials.effective_credential(settings, name)
    return secret.get_secret_value() if secret is not None else None


def _reads(monkeypatch: pytest.MonkeyPatch, result: object) -> list[ProviderKeys]:
    calls: list[ProviderKeys] = []

    def read(keys: ProviderKeys) -> Any:
        calls.append(keys)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(ProviderKeys, "_read", read)
    return calls


def test_dagster_uses_the_environment_when_nothing_is_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _reads(monkeypatch, {})
    settings = _settings()
    assert _value(settings, _DATA) == "env-value"
    assert _value(settings, _SEOUL) is None
    # 저장소는 프로세스에 하나이고 호출마다 DB를 읽지 않는다.
    assert len(calls) == 1
    assert calls[0].engine.url.drivername == "postgresql+psycopg"
    # 수집 프로세스는 자기가 쓰는 키만 읽는다.
    assert {key.name for key in calls[0].keys} == {_DATA, _SEOUL}
    with pytest.raises(KeyError):
        credentials.effective_credential(settings, "place_research_api_key")


def test_unread_store_never_falls_back_to_the_environment(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _reads(monkeypatch, OperationalError("SELECT", {}, Exception("user:secret@db.invalid")))
    with pytest.raises(ProviderKeyUnavailable) as caught:
        credentials.effective_credential(_settings(), _DATA)
    assert "secret@db" not in f"{caught.value} {caught.value.__cause__} {caplog.text}"


def test_without_a_database_only_the_environment_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _reads(monkeypatch, {})
    assert _value(_settings(pg_dsn=None), _DATA) == "env-value"
    assert calls == []


def test_encryption_key_setting() -> None:
    assert CREDENTIAL_KEY_ENV == "KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY"
    first, second = SecretCipher.generate_key(), SecretCipher.generate_key()
    settings = _settings(credential_encryption_key=SecretStr(f"{first},{second}"))
    assert first not in repr(settings)
    with pytest.raises(ValidationError) as caught:
        _settings(credential_encryption_key=SecretStr("not-a-valid-key"))
    assert CREDENTIAL_KEY_ENV in str(caught.value)
    assert "not-a-valid-key" not in str(caught.value)


def test_empty_encryption_key_starts_without_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, "")
    assert KorTravelMapSettings(_env_file=None).credential_encryption_key is None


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
