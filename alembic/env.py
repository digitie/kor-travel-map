"""Alembic env.py — async-compatible, SecretStr DSN injection (ADR-007).

DSN은 `KorTravelMapSettings.pg_dsn` (`KOR_TRAVEL_MAP_PG_DSN` env var)에서 읽는다.
asyncpg driver로 정규화 후 `AsyncEngine`을 만들어 마이그레이션 실행.

``infra/models.py``의 ``metadata``를 ``target_metadata``로 사용 — autogenerate
지원 (현 PR#28부터). search_path는 ``public, x_extension`` (ADR-008).

사용:
    KOR_TRAVEL_MAP_PG_DSN=postgresql://... alembic upgrade head
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig
from typing import TYPE_CHECKING

from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context
from kortravelmap.infra.alembic_exclusions import (
    UNCOMPARED_INDEXES as _UNCOMPARED_INDEXES,
)
from kortravelmap.infra.alembic_exclusions import (
    UNMAPPED_APP_TABLES as _UNMAPPED_APP_TABLES,
)
from kortravelmap.infra.db import normalize_async_dsn
from kortravelmap.infra.models import metadata

if TYPE_CHECKING:
    pass

# Alembic Config — alembic.ini.
config = context.config

# Logging setup.
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# DSN 결정 우선순위:
#   1. 호출자가 ``Config.set_main_option('sqlalchemy.url', ...)``로 주입한 값
#      (예: 테스트 ``alembic.command.upgrade`` 직접 호출 시)
#   2. ``KOR_TRAVEL_MAP_PG_DSN`` env var (`KorTravelMapSettings.pg_dsn`)
# alembic.ini의 ``placeholder`` URL은 환경 미설정 fallback이며 항상 override.
_existing_url = config.get_main_option("sqlalchemy.url")
if not _existing_url or "placeholder" in _existing_url:
    from kortravelmap.settings import KorTravelMapSettings  # lazy import

    _settings = KorTravelMapSettings()
    _existing_url = normalize_async_dsn(_settings.pg_dsn.get_secret_value())
    config.set_main_option("sqlalchemy.url", _existing_url)
else:
    _existing_url = normalize_async_dsn(_existing_url)
    config.set_main_option("sqlalchemy.url", _existing_url)

# autogenerate 대상 metadata.
target_metadata = metadata

_USE_SCHEMA_OWNER_ROLE_ENV = "KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE"
_BASELINE_REVISION = "400"
# 이전 이미지로 되돌릴 때 내릴 수 있는 목적지. 483 위에는 자기가 만든 표와 색인을 지우거나,
# 자기가 바꾼 값을 기록대로 되돌리거나(486), 끈 등록을 다시 켜거나(487), 루틴 본문과 별칭을
# 되돌리는(490, 491) revision만 둔다.
_DOWNGRADE_TARGETS = frozenset(
    {
        "483_cluster_notice_points",
        "484_provider_credentials",
        "485_forest_overlap_pause",
        "486_mois_authority_identity",
        "487_retire_forest_datasets",
        "488_common_admin_tables",
        "489_public_api_key_limits",
        "490_place_reference_ownership",
        "491_generation_once_lookup_plans",
        "492_pinvi_enrichment",
    }
)


def _refuse_downgrade() -> None:
    """`alembic downgrade`를 해석 전에 거부한다. 목적지가 `_DOWNGRADE_TARGETS`일 때만 허용한다.

    목적지는 이름으로 적는다. `-1`처럼 지금 위치에 따라 달라지는 표기와 `base`는 거부한다.

    revision 자신의 ``downgrade()``도 거부하지만, 그건 Alembic이 대상 revision을
    해석한 **뒤**다. 여기서 먼저 서면 "무엇으로 내려갈지"를 따지기 전에 끝난다.

    예전에는 이 자리에 `0236 → 300` one-shot handoff(capability 파일·stamp
    콜백·destination facet 봉인)가 함께 있었다. 그 이관은 끝났고 `0236` lineage는
    retired archive이므로 다리를 놓을 출발점 자체가 없다.
    """

    migration_fn = context.get_context().opts.get("fn")
    if getattr(migration_fn, "__name__", None) == "downgrade":
        target = context.get_revision_argument()
        if target in _DOWNGRADE_TARGETS:
            # 493이 만든 것은 표 하나다. 492까지는 언제나 내릴 수 있다.
            if target == "492_pinvi_enrichment":
                return
            # 492 재승격은 493 영수증을 허용하지 않는 CHECK를 복원한다(아래 둘도 같은 까닭).
            if context.is_offline_mode() or context.get_bind().scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM ops.application_schema_operation_receipts "
                    "WHERE destination_head = '493_place_supplements')"
                )
            ):
                raise RuntimeError("493 영수증이 있거나 확인할 수 없어 492 아래로 내릴 수 없습니다")
            # 490 재승격은 491 영수증을 허용하지 않는 CHECK를 복원한다.
            # 490으로 한 번 내린 뒤에도 영수증은 남으므로 현재 revision만 보면 안 된다.
            if target == "491_generation_once_lookup_plans":
                return
            if context.is_offline_mode() or context.get_bind().scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM ops.application_schema_operation_receipts "
                    "WHERE destination_head = '492_pinvi_enrichment')"
                )
            ):
                raise RuntimeError("492 영수증이 있거나 확인할 수 없어 491 아래로 내릴 수 없습니다")
            if target != "490_place_reference_ownership" and (
                context.is_offline_mode()
                or context.get_bind().scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM ops.application_schema_operation_receipts "
                        "WHERE destination_head = '491_generation_once_lookup_plans')"
                    )
                )
            ):
                raise RuntimeError(
                    "491 영수증이 있거나 확인할 수 없어 490 아래로 내릴 수 없습니다"
                )
            return
        raise RuntimeError(
            f"{_BASELINE_REVISION}_schema_baseline is forward-only; application "
            "schema downgrade is unsupported"
        )


# ``alembic check`` 정합 필터 (ADR-075 D-12-2, T-VN-19).
# ``include_schemas=True`` + ``compare_type`` 은 app schema 밖 객체와 아직 ORM
# 모델이 없는 app table까지 비교해 clean DB check 를 실패시킨다. 아래 3개 명시
# 목록만 비교에서 제외한다(blanket ignore 아님 — 이름을 전부 나열).
#
# 1) PostGIS/extension 소유 객체: ``spatial_ref_sys`` 는 x_extension 확장이
#    소유하며 app 스키마가 관리하지 않는다(search_path 때문에 schema=None 으로도
#    반사돼 이름으로 건다). shared DB의 infra owner가 설치한 ``postgis_topology``는
#    extension namespace와 무관하게 전용 ``topology`` schema에 객체를 만든다.
#    ``alembic_version`` 은 alembic 이 자동 제외한다.
_POSTGIS_TABLE_NAMES = frozenset({"spatial_ref_sys"})
_POSTGIS_OWNED_TABLES = frozenset(
    {
        ("topology", "layer"),
        ("topology", "topology"),
    }
)

_MAPPED_POSTGIS_OWNED_TABLES = sorted(
    f"{table.schema}.{table.name}"
    for table in target_metadata.tables.values()
    if (table.schema, table.name) in _POSTGIS_OWNED_TABLES
)
if _MAPPED_POSTGIS_OWNED_TABLES:
    raise RuntimeError(
        "application metadata maps PostGIS-owned tables: "
        + ", ".join(_MAPPED_POSTGIS_OWNED_TABLES)
    )

# 2) ORM 모델이 아직 없는 app-owned table (raw-SQL migration 으로만 생성).
#    weather/price 는 T-VN-17/38 이, ops-live/log/key 계열은 별도 wave 가 모델을
#    도입할 때 공용 ledger에서 제거한다. 그때까지 명시 제외한다.

# 모델을 추가한 뒤 위 제외 목록을 지우지 않으면 새 metadata drift를 영구히
# 숨길 수 있다. Alembic이 시작될 때 즉시 실패시켜 exclusion의 수명을 제한한다.
_STALE_UNMAPPED_APP_TABLES = _UNMAPPED_APP_TABLES.intersection(
    (table.schema, table.name) for table in target_metadata.tables.values()
)
if _STALE_UNMAPPED_APP_TABLES:
    stale_names = ", ".join(
        f"{schema}.{table}" for schema, table in sorted(_STALE_UNMAPPED_APP_TABLES)
    )
    msg = (
        "alembic unmapped-table exclusions now have SQLAlchemy mappings; "
        f"remove the stale exclusions: {stale_names}"
    )
    raise RuntimeError(msg)

# 3) alembic autogenerate 가 round-trip 하지 못하는 partial/expression index.
#    WHERE 절·JSONB expression 의 reflected 표현을 metadata 표현과 byte-identical 로
#    맞추지 못한다. 이름으로 제외하되, 삭제·정의 변경 미탐지 공백은
#    ``test_alembic_uncompared_indexes_keep_exact_semantics``가 UNIQUE 여부·키 순서·
#    predicate까지 PostgreSQL catalog로 고정해 메운다.


def _object_schema(object_: object) -> str | None:
    schema = getattr(object_, "schema", None)
    if isinstance(schema, str):
        return schema
    table = getattr(object_, "table", None)
    table_schema = getattr(table, "schema", None)
    return table_schema if isinstance(table_schema, str) else None


def _include_object(
    object_: object,
    name: str | None,
    type_: str,
    reflected: bool,  # noqa: FBT001 — alembic callback signature.
    compare_to: object | None,
) -> bool:
    """비-app 객체와 미모델 app table/expression index 를 비교에서 제외한다."""

    schema = _object_schema(object_) or _object_schema(compare_to)
    if type_ == "table":
        return (
            name not in _POSTGIS_TABLE_NAMES
            and not (reflected and (schema, name) in _POSTGIS_OWNED_TABLES)
            and (schema, name) not in _UNMAPPED_APP_TABLES
        )
    if type_ == "index":
        return (schema, name) not in _UNCOMPARED_INDEXES
    return True


def run_migrations_offline() -> None:
    """offline mode — SQL 출력만 (실 DB connect 안 함)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
    )
    _refuse_downgrade()
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    # ⚠️ configure() 호출 시점에 connection이 트랜잭션 밖이어야 한다.
    # Alembic 1.18은 configure() 시 connection.in_transaction()을 보고
    # ``_in_external_transaction`` 을 판정하는데, True면 begin_transaction()이
    # nullcontext로 단락되어 **commit을 하지 않는다** (migration.py L156-161,
    # L416-417). 즉 search_path SET 등 어떤 execute()도 configure() 이전에
    # 하면 SQLAlchemy 2.0 autobegin으로 트랜잭션이 열려 → migration이 적용은
    # 되지만 connection close 시 rollback → 빈 DB. (Alembic ≤1.17에선 무증상.)
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        # 비교 시 server_default / type / nullable / ... 변경 모두 감지.
        compare_type=True,
        compare_server_default=True,
        # 비-app·미모델 객체 제외 (ADR-075 D-12-2, T-VN-19 alembic check gate).
        include_object=_include_object,
    )
    with context.begin_transaction():
        use_schema_owner_role = os.environ.get(_USE_SCHEMA_OWNER_ROLE_ENV, "false")
        if use_schema_owner_role not in {"true", "false"}:
            raise RuntimeError(
                f"{_USE_SCHEMA_OWNER_ROLE_ENV} must be exactly true or false"
            )
        if use_schema_owner_role == "true":
            # Bootstrap가 `ktm_feature_service`에게 이 NOLOGIN group으로의 SET
            # 권한만 부여한다. Alembic의 concurrent-index autocommit block은
            # transaction-local role을 reset하므로 dedicated migration connection
            # 수명 동안의 session role을 쓴다. connection close 시 reset되며 runtime은
            # 이 group membership을 절대 얻지 않는다.
            connection.execute(text("SET ROLE ktm_feature_schema_owner"))
        _refuse_downgrade()
        # ADR-008 — search_path를 Alembic이 소유한 트랜잭션 **안에서** 설정.
        # 0002의 ``coord_5179`` STORED 생성 컬럼이 ``x_extension`` 의 PostGIS
        # ``ST_Transform`` 을 참조하므로 DDL 실행 전 search_path 필요.
        connection.execute(text("SET search_path = public, x_extension"))
        context.run_migrations()


async def run_async_migrations() -> None:
    """async mode — `AsyncEngine`으로 마이그레이션 실행.

    ``config.get_section``은 alembic.ini 원본 section을 반환하므로 위에서
    ``set_main_option``으로 갱신한 sqlalchemy.url이 빠질 수 있다. 명시적으로
    section dict에 박아 보장.
    """
    section = dict(config.get_section(config.config_ini_section, {}) or {})
    section["sqlalchemy.url"] = config.get_main_option("sqlalchemy.url")
    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    """online mode — 실 DB connect (async)."""
    existing_connection = config.attributes.get("connection")
    if existing_connection is not None:
        if not isinstance(existing_connection, Connection):
            raise RuntimeError("Alembic external connection must be a SQLAlchemy Connection")
        # 호출자가 연 outer transaction과 같은 connection을 쓴다. 새 AsyncEngine으로
        # 바꾸면 migration이 호출자의 transaction 밖에서 commit되어, 호출자가 rollback해도
        # 스키마가 남는다. 통합 fixture가 이 경로로 돈다.
        do_run_migrations(existing_connection)
        return
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
