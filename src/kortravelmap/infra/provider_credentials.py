"""관리 화면에서 바꾸는 외부 서비스 API 키(``ops.provider_credentials``)의 이름과 연결.

저장, 읽기, 암호화 키 교체의 규칙은 :mod:`kortravelcommon.provider_keys`가 갖는다. 여기에는 Map이
정하는 것만 둔다. 어떤 키를 바꿀 수 있는지, 어느 프로세스가 쓰는지, 변경 기록을 어디에 남기는지다.

- 저장한 값이 있으면 그 값, 없으면 환경 설정(``KorTravelMapSettings``)의 값을 쓴다.
- 저장한 값을 읽을 수 없으면 환경 설정의 값으로 대신하지 않는다. 그 키를 쓰는 작업만 실패한다.

운영 절차는 ``docs/runbooks/provider-credentials.md``에 있다. 암호화 키를 바꾸는 명령은
``python -m kortravelmap.infra.provider_credentials``다(``status``, ``rotate``, ``clear``).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Final, Literal

from kortravelcommon.provider_keys import (
    AsyncProviderKeys,
    ProviderKey,
    ProviderKeyChange,
    ProviderKeys,
)
from kortravelcommon.secrets import SecretCipher
from pydantic import SecretStr
from sqlalchemy import create_engine, insert

from kortravelmap.infra.models import ProviderCredentialEventRow, provider_credentials
from kortravelmap.settings import CREDENTIAL_KEY_ENV

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

    from kortravelmap.settings import KorTravelMapSettings

__all__ = [
    "PROVIDER_CREDENTIALS",
    "PROVIDER_CREDENTIAL_NAMES",
    "ProviderCredential",
    "api_provider_keys",
    "effective_credential",
    "reset_provider_keys",
]


@dataclass(frozen=True, slots=True)
class ProviderCredential:
    """관리 화면에서 바꿀 수 있는 키 하나. ``name``은 ``KorTravelMapSettings``의 필드 이름이다."""

    name: str
    label: str
    #: 이 키를 쓰는 프로세스. Dagster만 쓰는 키의 환경 설정은 API 프로세스에서 보이지 않는다.
    consumer: Literal["api", "dagster"]

    @property
    def env_var(self) -> str:
        return f"KOR_TRAVEL_MAP_{self.name.upper()}"


#: 허용 목록. 순서는 화면 순서다. 여기 없는 이름은 저장하지도 읽지도 않는다.
PROVIDER_CREDENTIALS: Final[tuple[ProviderCredential, ...]] = (
    ProviderCredential("data_go_kr_service_key", "공공데이터포털 서비스 키", "dagster"),
    ProviderCredential("seoul_open_data_api_key", "서울 열린데이터광장 인증키", "dagster"),
    ProviderCredential("place_research_api_key", "장소 조사용 OpenAI API 키", "api"),
)
PROVIDER_CREDENTIAL_NAMES: Final[frozenset[str]] = frozenset(
    item.name for item in PROVIDER_CREDENTIALS
)
#: 수집 프로세스는 자기가 쓰는 키만 읽는다.
_DAGSTER_KEYS: Final = tuple(item for item in PROVIDER_CREDENTIALS if item.consumer == "dagster")

_Environment = tuple[SecretStr | None, ...]


def _environment(
    settings: KorTravelMapSettings, items: tuple[ProviderCredential, ...]
) -> _Environment:
    return tuple(getattr(settings, item.name) for item in items)


def _cipher(key: SecretStr | None) -> SecretCipher | None:
    return SecretCipher.from_value(
        key.get_secret_value() if key is not None else None,
        required=False,
        env_name=CREDENTIAL_KEY_ENV,
    )


async def _record(connection: AsyncConnection, changes: tuple[ProviderKeyChange, ...]) -> None:
    """누가 언제 어느 키를 바꿨는지만 남긴다. 저장과 같은 transaction이다."""
    await connection.execute(
        insert(ProviderCredentialEventRow),
        [
            {"name": change.name, "action": change.action, "actor": change.actor}
            for change in changes
        ],
    )


# 설정이 달라지면 새 저장소를 만든다. 프로세스는 한 벌만 쓴다.
@lru_cache(maxsize=1)
def _api_keys(
    engine: AsyncEngine, cipher_key: SecretStr | None, environment: _Environment
) -> AsyncProviderKeys:
    by_name = {
        item.name: value for item, value in zip(PROVIDER_CREDENTIALS, environment, strict=True)
    }
    return AsyncProviderKeys(
        engine,
        provider_credentials,
        [
            ProviderKey(item.name, item.label, item.env_var, env_visible=item.consumer == "api")
            for item in PROVIDER_CREDENTIALS
        ],
        environment=by_name.__getitem__,
        cipher=_cipher(cipher_key),
        key_env=CREDENTIAL_KEY_ENV,
        audit=_record,
    )


@lru_cache(maxsize=1)
def _dagster_keys(
    dsn: SecretStr, cipher_key: SecretStr | None, environment: _Environment
) -> ProviderKeys:
    by_name = {
        item.name: value for item, value in zip(_DAGSTER_KEYS, environment, strict=True)
    }
    return ProviderKeys(
        create_engine(
            _psycopg_url(dsn.get_secret_value()),
            pool_size=1,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 5},
            hide_parameters=True,
        ),
        provider_credentials,
        [ProviderKey(item.name, item.label, item.env_var) for item in _DAGSTER_KEYS],
        environment=by_name.__getitem__,
        cipher=_cipher(cipher_key),
        key_env=CREDENTIAL_KEY_ENV,
        # 수집 프로세스는 키를 바꾸지 않는다.
        audit=None,
    )


def _psycopg_url(dsn: str) -> str:
    for prefix in ("postgresql+asyncpg://", "postgresql://"):
        if dsn.startswith(prefix):
            return f"postgresql+psycopg://{dsn[len(prefix) :]}"
    return dsn


def api_provider_keys(engine: AsyncEngine, settings: KorTravelMapSettings) -> AsyncProviderKeys:
    """API 프로세스의 저장소. 관리 화면에 보이려고 모든 키를 읽는다."""
    return _api_keys(
        engine, settings.credential_encryption_key, _environment(settings, PROVIDER_CREDENTIALS)
    )


def effective_credential(settings: KorTravelMapSettings, name: str) -> SecretStr | None:
    """Dagster가 외부 호출 직전에 쓸 키. 저장한 값이 환경 설정의 값보다 우선한다.

    저장한 값을 읽을 수 없으면 ``ProviderKeyUnavailable``이다.
    """
    if name not in {item.name for item in _DAGSTER_KEYS}:
        raise KeyError(name)
    if settings.pg_dsn is None:
        # DB를 쓰지 않는 실행이다. 저장한 값이 있을 수 없다.
        configured: SecretStr | None = getattr(settings, name)
        return configured
    value = _dagster_keys(
        settings.pg_dsn,
        settings.credential_encryption_key,
        _environment(settings, _DAGSTER_KEYS),
    ).get(name)
    return SecretStr(value) if value is not None else None


def reset_provider_keys() -> None:
    """읽어 둔 값을 버린다(시험용)."""
    _api_keys.cache_clear()
    _dagster_keys.cache_clear()


def _main() -> int:
    from kortravelcommon.provider_keys.cli import main

    from kortravelmap.infra.db import make_async_engine
    from kortravelmap.settings import KorTravelMapSettings

    settings = KorTravelMapSettings()
    if settings.pg_dsn is None:
        raise SystemExit("KOR_TRAVEL_MAP_PG_DSN이 필요하다.")
    return main(api_provider_keys(make_async_engine(settings.pg_dsn), settings))


if __name__ == "__main__":
    raise SystemExit(_main())
