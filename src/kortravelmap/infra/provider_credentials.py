"""관리 화면에서 저장한 외부 서비스 API 키(``ops.provider_credentials``)의 저장과 읽기.

규칙(kor-travel-common admin-console AC-16):

- 실제로 쓰는 키는 저장한 값이 있으면 그 값, 없으면 환경 설정(``KorTravelMapSettings``)의 값이다.
- DB에는 암호문만 둔다. 암호화 key는 ``KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY``다. key가 없으면
  저장을 거절하고, 삭제와 상태 조회는 그대로 된다.
- 저장한 값을 읽을 수 없으면(key 없음, 다른 key) 환경 설정의 값으로 대신하지 않는다. 화면에는
  읽을 수 없다고 보이고, 그 키를 쓰는 작업은 실패한다.
- 값을 바꾸면 다른 프로세스는 ``REFRESH_TTL_SECONDS`` 안에 새 값을 읽는다. 호출마다 DB를 읽지는
  않는다. DB를 읽지 못하면 마지막으로 읽은 값을 쓰고, 한 번도 읽지 못했으면
  :class:`ProviderCredentialsUnavailable`이다.
- 값과 암호문은 응답, 로그, 오류, 변경 기록에 싣지 않는다.

암호화 key를 바꾸는 순서는 ``docs/runbooks/provider-credentials.md``에 있다. 저장한 값을 다시
암호화하는 명령은 ``python -m kortravelmap.infra.provider_credentials rotate``다.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from time import monotonic
from typing import TYPE_CHECKING, Final, Literal

import psycopg
from kortravelcommon.secrets import (
    SECRET_DECRYPT_FAILED,
    SECRET_KEY_MISSING,
    SecretCipher,
    SecretDecryptError,
    SecretKeyMissing,
)
from kortravelcommon.settings import SecretStatus
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from kortravelmap.settings import CREDENTIAL_KEY_ENV

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from kortravelmap.settings import KorTravelMapSettings

__all__ = [
    "CREDENTIAL_KEY_ENV",
    "PROVIDER_CREDENTIALS",
    "PROVIDER_CREDENTIAL_NAMES",
    "REFRESH_TTL_SECONDS",
    "CredentialSnapshot",
    "InvalidProviderCredentialUpdate",
    "ProviderCredential",
    "ProviderCredentialCache",
    "ProviderCredentialStatus",
    "ProviderCredentialUnreadable",
    "ProviderCredentialWriteError",
    "ProviderCredentialsUnavailable",
    "credential_cache",
    "credential_cipher",
    "effective_credential",
    "normalize_provider_credential_update",
    "provider_credential_statuses",
    "rotate_provider_credentials",
    "update_provider_credentials",
]

_LOG = logging.getLogger(__name__)

#: 같은 프로세스에서 저장한 값을 다시 읽는 간격(초).
REFRESH_TTL_SECONDS: Final[float] = 30.0
#: 저장할 수 있는 값. 공백과 제어 문자가 없는 ASCII 8~1024자다.
_VALUE: Final = re.compile(r"[!-~]{8,1024}")
#: 동기 읽기(Dagster)의 연결·실행 상한.
_SYNC_CONNECT_TIMEOUT_SECONDS: Final = 5
_SYNC_STATEMENT_TIMEOUT_MS: Final = 5_000

CredentialSource = Literal["db", "env", "none"]
CredentialConsumer = Literal["api", "dagster"]
_UnreadableCode = Literal["SECRET_KEY_MISSING", "SECRET_DECRYPT_FAILED"]


@dataclass(frozen=True, slots=True)
class ProviderCredential:
    """관리 화면에서 바꿀 수 있는 키 하나. ``name``은 ``KorTravelMapSettings``의 필드 이름이다."""

    name: str
    label: str
    #: 이 키를 쓰는 프로세스. Dagster만 쓰는 키의 환경 설정은 API 프로세스에서 보이지 않는다.
    consumer: CredentialConsumer

    @property
    def env_var(self) -> str:
        return f"KOR_TRAVEL_MAP_{self.name.upper()}"


#: 허용 목록. 순서는 화면 순서다. 여기 없는 이름은 저장하지도 읽지도 않는다.
PROVIDER_CREDENTIALS: Final[tuple[ProviderCredential, ...]] = (
    ProviderCredential("data_go_kr_service_key", "공공데이터포털 서비스 키", "dagster"),
    ProviderCredential("seoul_open_data_api_key", "서울 열린데이터광장 인증키", "dagster"),
    ProviderCredential("place_research_api_key", "장소 조사용 OpenAI API 키", "api"),
)
_LABELS: Final[Mapping[str, str]] = {item.name: item.label for item in PROVIDER_CREDENTIALS}
PROVIDER_CREDENTIAL_NAMES: Final[frozenset[str]] = frozenset(_LABELS)


class ProviderCredentialsUnavailable(RuntimeError):
    """저장한 키를 한 번도 읽지 못했다. 환경 설정의 키로 대신하지 않는다."""

    def __init__(self) -> None:
        super().__init__("저장된 외부 서비스 키를 읽지 못했다. 환경 설정의 키로 대신하지 않는다.")


class ProviderCredentialUnreadable(RuntimeError):
    """저장한 키를 지금 암호화 key로 읽을 수 없다."""

    def __init__(self, name: str, code: str) -> None:
        self.name = name
        self.code = code
        super().__init__(
            f"저장된 외부 서비스 키 {name}를 읽을 수 없다({code}). 암호화 key를 확인하거나 "
            "관리 화면에서 저장한 값을 삭제하고 다시 저장한다."
        )

    def __reduce__(self) -> tuple[type[ProviderCredentialUnreadable], tuple[str, str]]:
        return (type(self), (self.name, self.code))


class InvalidProviderCredentialUpdate(ValueError):
    """허용하지 않는 이름, 형식이 틀린 값, 같은 키의 저장과 삭제를 함께 요청했다."""


@dataclass(frozen=True, slots=True)
class CredentialSnapshot:
    """한 번 읽은 저장값. 평문은 ``repr``에 나오지 않는다."""

    values: Mapping[str, str] = field(default_factory=dict, repr=False)
    unreadable: Mapping[str, str] = field(default_factory=dict)

    def resolve(self, settings: KorTravelMapSettings, name: str) -> SecretStr | None:
        """저장값, 없으면 환경 설정의 값. 저장값을 읽을 수 없으면 예외다."""
        code = self.unreadable.get(name)
        if code is not None:
            raise ProviderCredentialUnreadable(name, code)
        value = self.values.get(name)
        if value is not None:
            return SecretStr(value)
        configured: SecretStr | None = getattr(settings, name)
        return configured


def credential_cipher(settings: KorTravelMapSettings) -> SecretCipher | None:
    """설정의 암호화 key로 만든 cipher. key가 없으면 ``None``이다."""
    secret = settings.credential_encryption_key
    return SecretCipher.from_value(
        secret.get_secret_value() if secret is not None else None,
        required=False,
        env_name=CREDENTIAL_KEY_ENV,
    )


def _open(token: str, cipher: SecretCipher | None) -> tuple[str | None, _UnreadableCode | None]:
    """(평문, 읽지 못한 사유) 중 하나만 채운다."""
    if cipher is None:
        return None, SECRET_KEY_MISSING
    try:
        return cipher.decrypt(token), None
    except SecretDecryptError:
        return None, SECRET_DECRYPT_FAILED


def _names(consumer: CredentialConsumer) -> frozenset[str]:
    return frozenset(item.name for item in PROVIDER_CREDENTIALS if item.consumer == consumer)


def _snapshot(
    rows: Iterable[tuple[str, str]], cipher: SecretCipher | None, consumer: CredentialConsumer
) -> CredentialSnapshot:
    """이 프로세스가 쓰는 키만 푼다."""
    names = _names(consumer)
    values: dict[str, str] = {}
    unreadable: dict[str, str] = {}
    for name, token in rows:
        if name not in names:
            continue
        value, code = _open(token, cipher)
        if value:
            values[name] = value
        else:
            unreadable[name] = code or SECRET_DECRYPT_FAILED
    return CredentialSnapshot(values, unreadable)


_SELECT_SQL: Final = "SELECT name, ciphertext FROM ops.provider_credentials"


def _libpq_dsn(dsn: str) -> str:
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        if dsn.startswith(prefix):
            return f"postgresql://{dsn[len(prefix) :]}"
    return dsn


def _read_rows_sync(dsn: str) -> list[tuple[str, str]]:
    with psycopg.connect(
        _libpq_dsn(dsn),
        connect_timeout=_SYNC_CONNECT_TIMEOUT_SECONDS,
        options=f"-c statement_timeout={_SYNC_STATEMENT_TIMEOUT_MS}",
    ) as connection:
        rows = connection.execute(_SELECT_SQL).fetchall()
    return [(str(name), str(token)) for name, token in rows]


class ProviderCredentialCache:
    """프로세스마다 하나 두는 저장값 사본.

    ``source``(DB 주소, 암호화 key, 쓰는 프로세스)가 바뀌면 다시 읽는다. 읽기 실패는 마지막 값을
    쓰고, 한 번도 읽지 못했으면 :class:`ProviderCredentialsUnavailable`이다.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._source: int | None = None
        self._snapshot: CredentialSnapshot | None = None
        self._checked_at = 0.0
        self._generation = 0

    def invalidate(self) -> None:
        """다음에 쓸 때 다시 읽는다. 마지막 값은 읽기에 실패할 때를 위해 남긴다."""
        with self._lock:
            self._checked_at = 0.0
            self._generation += 1

    def clear(self) -> None:
        """마지막 값까지 버린다."""
        with self._lock:
            self._source = None
            self._snapshot = None
            self._checked_at = 0.0
            self._generation += 1

    def _fresh(self, source: int) -> CredentialSnapshot | None:
        if (
            self._snapshot is not None
            and self._source == source
            and self._checked_at
            and monotonic() - self._checked_at < REFRESH_TTL_SECONDS
        ):
            return self._snapshot
        return None

    def _store(
        self, source: int, snapshot: CredentialSnapshot, generation: int
    ) -> CredentialSnapshot:
        with self._lock:
            previous = self._snapshot if self._source == source else None
            if previous is None or previous.unreadable != snapshot.unreadable:
                for name, code in sorted(snapshot.unreadable.items()):
                    _LOG.warning("provider_credential_unreadable name=%s code=%s", name, code)
            self._source = source
            self._snapshot = snapshot
            # 읽는 사이에 무효화됐으면 저장 전의 값일 수 있으므로 다음에 다시 읽는다.
            self._checked_at = monotonic() if generation == self._generation else 0.0
        return snapshot

    def _failed(self, source: int, error: Exception) -> CredentialSnapshot:
        # 예외 원문에는 접속 정보가 있을 수 있어 종류만 남긴다.
        _LOG.warning("provider_credential_refresh_failed error=%s", type(error).__name__)
        with self._lock:
            if self._snapshot is None or self._source != source:
                raise ProviderCredentialsUnavailable from None
            self._checked_at = monotonic()
            return self._snapshot

    def load_sync(self, settings: KorTravelMapSettings) -> CredentialSnapshot:
        """Dagster용. Dagster가 쓰는 키만 푼다. DB 주소가 없으면 저장값이 없는 것으로 본다."""
        dsn = settings.pg_dsn
        if dsn is None:
            return CredentialSnapshot()
        source = _source_id(settings, "dagster")
        cached = self._fresh(source)
        if cached is not None:
            return cached
        generation = self._generation
        try:
            rows = _read_rows_sync(dsn.get_secret_value())
        except (OSError, psycopg.Error) as exc:
            return self._failed(source, exc)
        snapshot = _snapshot(rows, credential_cipher(settings), "dagster")
        return self._store(source, snapshot, generation)

    async def load(
        self, sessions: async_sessionmaker[AsyncSession], settings: KorTravelMapSettings
    ) -> CredentialSnapshot:
        """API 프로세스용. API가 쓰는 키만 푼다."""
        source = _source_id(settings, "api")
        cached = self._fresh(source)
        if cached is not None:
            return cached
        generation = self._generation
        try:
            async with sessions() as session:
                rows = [
                    (str(name), str(token))
                    for name, token in (await session.execute(text(_SELECT_SQL))).all()
                ]
        except Exception as exc:
            return self._failed(source, exc)
        snapshot = _snapshot(rows, credential_cipher(settings), "api")
        return self._store(source, snapshot, generation)


def _source_id(settings: KorTravelMapSettings, consumer: CredentialConsumer) -> int:
    dsn = settings.pg_dsn
    key = settings.credential_encryption_key
    return hash(
        (
            dsn.get_secret_value() if dsn is not None else None,
            key.get_secret_value() if key is not None else None,
            consumer,
        )
    )


#: 이 프로세스의 저장값 사본.
credential_cache: Final = ProviderCredentialCache()


def effective_credential(settings: KorTravelMapSettings, name: str) -> SecretStr | None:
    """Dagster가 외부 호출 직전에 쓸 키. 저장값이 환경 설정의 값보다 우선한다."""
    if name not in _names("dagster"):
        raise KeyError(name)
    return credential_cache.load_sync(settings).resolve(settings, name)


# ── 관리 화면 ──────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ProviderCredentialStatus:
    """키 하나의 상태. 값과 암호문은 담지 않는다."""

    credential: ProviderCredential
    source: CredentialSource
    status: SecretStatus
    updated_at: datetime | None = None
    updated_by: str | None = None


async def provider_credential_statuses(
    session: AsyncSession, settings: KorTravelMapSettings
) -> list[ProviderCredentialStatus]:
    """DB를 바로 읽어 키마다 출처와 상태를 만든다. 저장값을 읽을 수 있는지도 확인한다."""
    cipher = credential_cipher(settings)
    rows = {
        str(row.name): row
        for row in (
            await session.execute(
                text(
                    "SELECT name, ciphertext, hint, updated_at, updated_by "
                    "FROM ops.provider_credentials"
                )
            )
        ).all()
    }
    result: list[ProviderCredentialStatus] = []
    for credential in PROVIDER_CREDENTIALS:
        row = rows.get(credential.name)
        if row is not None:
            _value, code = _open(row.ciphertext, cipher)
            status = (
                SecretStatus.unreadable(code, hint=row.hint)
                if code is not None
                else SecretStatus(True, row.hint)
            )
            result.append(
                ProviderCredentialStatus(
                    credential, "db", status, row.updated_at, row.updated_by
                )
            )
            continue
        configured: SecretStr | None = getattr(settings, credential.name)
        plain = configured.get_secret_value().strip() if configured is not None else ""
        result.append(
            ProviderCredentialStatus(credential, "env", SecretStatus.from_value(plain))
            if plain
            else ProviderCredentialStatus(credential, "none", SecretStatus(False))
        )
    return result


def normalize_provider_credential_update(
    values: Mapping[str, str | None], clear: Iterable[str]
) -> tuple[dict[str, str], list[str]]:
    """저장할 값과 삭제할 이름을 확인해 돌려준다. 빈 값은 "그대로 둔다"는 뜻이다.

    잘못 붙여 넣은 비밀값이 응답에 되돌아가지 않도록 모르는 이름은 오류 문구에 싣지 않는다.
    """
    clear_names = sorted(set(clear))
    if (set(values) | set(clear_names)) - PROVIDER_CREDENTIAL_NAMES:
        raise InvalidProviderCredentialUpdate("지원하지 않는 키 이름이 있습니다.")
    writes: dict[str, str] = {}
    for name, raw in values.items():
        value = (raw or "").strip()
        if not value:
            continue
        if not _VALUE.fullmatch(value):
            raise InvalidProviderCredentialUpdate(
                f"{_LABELS[name]}: 공백 없는 영문·숫자·기호 8~1024자로 입력하세요."
            )
        writes[name] = value
    if set(writes) & set(clear_names):
        raise InvalidProviderCredentialUpdate("같은 키를 저장하면서 삭제할 수 없습니다.")
    return writes, clear_names


class ProviderCredentialWriteError(RuntimeError):
    """저장한 키를 쓰지 못했다. DB 오류의 종류만 담는다."""

    def __init__(self, error: str, sqlstate: str | None) -> None:
        self.sqlstate = sqlstate
        super().__init__(f"외부 서비스 키를 DB에 쓰지 못했다({error}, sqlstate={sqlstate}).")


async def _write(session: AsyncSession, sql: str, params: Mapping[str, str | None]) -> str | None:
    """한 문장을 실행하고 첫 값을 돌려준다.

    DB 오류 원문에는 실패한 행과 SQL 인자(암호문)가 있어 종류만 남긴다. middleware가 예외의
    ``__context__``까지 로그에 적으므로 ``from None``으로는 부족하다. ``except`` 밖에서 새로 던진다.
    """
    try:
        result: str | None = (await session.execute(text(sql), params)).scalar()
        return result
    except DBAPIError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None)
        failure = ProviderCredentialWriteError(type(exc.orig or exc).__name__, sqlstate)
    raise failure


async def _record(session: AsyncSession, name: str, action: str, actor: str | None) -> None:
    await _write(
        session,
        "INSERT INTO ops.provider_credential_events (name, action, actor) "
        "VALUES (:name, :action, :actor) RETURNING name",
        {"name": name, "action": action, "actor": actor},
    )


async def update_provider_credentials(
    session: AsyncSession,
    *,
    cipher: SecretCipher | None,
    writes: Mapping[str, str],
    clear: Iterable[str],
    actor: str | None,
) -> None:
    """검증한 저장과 삭제를 한 transaction으로 쓰고 변경 기록을 남긴다(commit은 호출자가 한다).

    암호화 key가 없으면 저장을 :class:`SecretKeyMissing`으로 거절하고 아무것도 쓰지 않는다. 삭제는
    환경 설정의 값으로 되돌리는 길이라 key가 없어도 된다.
    """
    if writes and cipher is None:
        raise SecretKeyMissing(CREDENTIAL_KEY_ENV)
    # 겹친 요청이 서로를 기다리지 않게 저장과 삭제를 합쳐 이름순으로 잠근다.
    for name in sorted({*writes, *clear}):
        if name not in writes:
            deleted = await _write(
                session,
                "DELETE FROM ops.provider_credentials WHERE name = :name RETURNING name",
                {"name": name},
            )
            if deleted is not None:
                await _record(session, name, "clear", actor)
            continue
        assert cipher is not None
        await _write(
            session,
            "INSERT INTO ops.provider_credentials (name, ciphertext, hint, updated_by) "
            "VALUES (:name, :ciphertext, :hint, :actor) "
            "ON CONFLICT (name) DO UPDATE SET ciphertext = EXCLUDED.ciphertext, "
            "hint = EXCLUDED.hint, updated_at = now(), updated_by = EXCLUDED.updated_by "
            "RETURNING name",
            {
                "name": name,
                "ciphertext": cipher.encrypt(writes[name]),
                "hint": SecretStatus.from_value(writes[name]).hint,
                "actor": actor,
            },
        )
        await _record(session, name, "set", actor)


async def rotate_provider_credentials(
    session: AsyncSession, cipher: SecretCipher, *, actor: str
) -> int:
    """저장된 값을 모두 첫 번째 암호화 key로 다시 암호화한다(commit은 호출자가 한다).

    한 행이라도 읽지 못하면 :class:`SecretDecryptError`이고 아무것도 바꾸지 않는다.
    """
    rows = (
        await session.execute(
            text("SELECT name, ciphertext FROM ops.provider_credentials ORDER BY name FOR UPDATE")
        )
    ).all()
    rotated = [(str(name), cipher.rotate(str(token))) for name, token in rows]
    for name, token in rotated:
        await _write(
            session,
            "UPDATE ops.provider_credentials SET ciphertext = :token WHERE name = :name "
            "RETURNING name",
            {"name": name, "token": token},
        )
        await _record(session, name, "rotate", actor)
    return len(rotated)


async def _rotate_main() -> int:
    from sqlalchemy.ext.asyncio import AsyncSession as Session

    from kortravelmap.infra.db import make_async_engine
    from kortravelmap.settings import KorTravelMapSettings

    settings = KorTravelMapSettings()
    cipher = credential_cipher(settings)
    if cipher is None:
        raise SecretKeyMissing(CREDENTIAL_KEY_ENV)
    if settings.pg_dsn is None:
        raise SystemExit("KOR_TRAVEL_MAP_PG_DSN이 필요하다.")
    engine = make_async_engine(settings.pg_dsn)
    try:
        async with Session(engine) as session, session.begin():
            return await rotate_provider_credentials(session, cipher, actor="rotate-command")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["rotate"]:
        raise SystemExit("usage: python -m kortravelmap.infra.provider_credentials rotate")
    print(f"rotated={asyncio.run(_rotate_main())}")
