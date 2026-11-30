"""alembic 462를 **이미 섞인** 다중 원천 Feature가 있는 DB에 적용한다(ADR-133 배포 정리).

461까지 올린 DB에 prod에서 본 모양(2026-11-29 실측 1건 — 해수욕장 원천이 대표인데 base는 나중에 붙은
관광지 원천이 덮어씀)을 만든다. 대표 원천 A의 관측은 A의 claim Feature X에 쌓여 있고, master M의
base는 비대표 원천 B가 마지막으로 쓴 값이다. 462는 B의 관측을 보조 관측으로 채우고 M을 A의 값으로
다시 투영해야 한다.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import pytest
from alembic.config import Config

from alembic import command
from kortravelmap.core.ids import make_payload_hash, make_source_record_key
from kortravelmap.infra import feature_repo
from kortravelmap.infra.db import normalize_async_dsn
from tests.integration._application_300_bootstrap import (
    alembic_schema_owner_role,
    bootstrapped_application_300_migrator_dsn,
)

pytestmark = pytest.mark.integration

_ROOT: Final = Path(__file__).resolve().parents[2]
_BEFORE: Final = "461_source_entity_withdrawal"
_AFTER: Final = "462_representative_base_writes"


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
async def db_at_461(pg_container: object) -> AsyncIterator[tuple[Config, str]]:
    """fresh DB를 배포 경로로 **461까지만** 올린다. (Config, superuser DSN)."""
    raw_dsn = pg_container.get_connection_url()  # type: ignore[attr-defined]
    database = f"repsrc_{uuid4().hex}"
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


async def _source(connection: Any, label: str) -> dict[str, Any]:
    identity = f"mig462-{label}-{uuid4().hex[:12]}"
    dataset = await connection.fetchval(
        "INSERT INTO provider_sync.provider_datasets "
        "(provider,dataset_key,display_name,source_kind) "
        "VALUES('map462-migration',$1,'462 migration','manual') RETURNING provider_dataset_id",
        identity,
    )
    payload_hash = make_payload_hash({"fixture": identity})
    keys = {
        "provider": "map462-migration",
        "dataset_key": identity,
        "source_entity_type": "place",
        "source_entity_id": identity,
    }
    entity = feature_repo._make_source_entity_key(**keys)
    record = make_source_record_key(**keys, raw_payload_hash=payload_hash)
    await connection.execute(
        "INSERT INTO provider_sync.source_entities (source_entity_key,provider_dataset_id,"
        "source_entity_type,source_entity_id,first_seen_at,last_seen_at) "
        "VALUES($1,$2,'place',$3,now(),now())",
        entity,
        dataset,
        identity,
    )
    await connection.execute(
        "INSERT INTO provider_sync.source_records (source_record_key,source_entity_key,raw_data,"
        "raw_payload_hash,fetched_at) VALUES($1,$2,$3::jsonb,$4,now())",
        record,
        entity,
        json.dumps({"fixture": identity}),
        payload_hash,
    )
    await connection.execute(
        "INSERT INTO provider_sync.source_entity_heads (source_entity_key,"
        "current_source_record_key,observed_at) VALUES($1,$2,now())",
        entity,
        record,
    )
    return {"dataset": dataset, "entity": entity, "record": record}


async def _feature(connection: Any) -> str:
    feature_id = str(uuid4())
    await connection.execute(
        "INSERT INTO feature.features (feature_id,kind,name,category,lifecycle_state,"
        "publication_state,quality_state) VALUES($1::uuid,'place','before','01010100',"
        "'active','published','valid')",
        feature_id,
    )
    await connection.execute(
        "INSERT INTO feature.feature_places (feature_id,kind,place_kind) "
        "VALUES($1::uuid,'place','tourism')",
        feature_id,
    )
    return feature_id


async def _link(connection: Any, feature_id: str, source: dict[str, Any], hours: int) -> None:
    await connection.execute(
        "INSERT INTO provider_sync.source_links (feature_id,source_entity_key,source_role,"
        "match_method,confidence,created_at) VALUES($1::uuid,$2,'primary','fixture',100,"
        "timestamptz '2026-10-01 00:00+00' + make_interval(hours => $3))",
        feature_id,
        source["entity"],
        hours,
    )


async def _patch(
    connection: Any, feature_id: str, source: dict[str, Any], values: dict[str, Any]
) -> None:
    revision = await connection.fetchval(
        "SELECT row_revision FROM feature.features WHERE feature_id=$1::uuid", feature_id
    )
    await connection.execute(
        "CALL feature.apply_provider_feature_field_patch($1::uuid,$2,$3,$4,$5,$6::jsonb,"
        "'{}'::jsonb,NULL,NULL,NULL)",
        feature_id,
        source["dataset"],
        source["entity"],
        source["record"],
        revision,
        json.dumps(values, ensure_ascii=False),
    )


async def test_462_reprojects_a_mixed_master_and_keeps_the_secondary(
    db_at_461: tuple[Config, str],
) -> None:
    config, superuser_dsn = db_at_461
    connection = await _connect(superuser_dsn)
    try:
        async with connection.transaction():  # record·head 짝은 한 transaction의 끝에서 검사된다.
            a = await _source(connection, "a")
            b = await _source(connection, "b")
        claim_of_a = await _feature(connection)
        master = await _feature(connection)
        await _link(connection, claim_of_a, a, 0)
        await _link(connection, master, a, 1)
        await _link(connection, master, b, 2)
        a_values = {"core.name": "해수욕장", "place.facility_info": {"visitor_info": {"x": "A"}}}
        b_values = {
            "core.name": "해수욕장(관광지)",
            "place.facility_info": {"visitor_info": {"x": "B"}},
        }
        async with connection.transaction():
            await _patch(connection, claim_of_a, a, a_values)
            # 461: gate가 없어 비대표 B가 master base를 덮는다(prod 결함의 모양).
            await _patch(connection, master, b, b_values)
        assert await connection.fetchval(
            "SELECT name FROM feature.features WHERE feature_id=$1::uuid", master
        ) == "해수욕장(관광지)"

        with alembic_schema_owner_role():
            await asyncio.to_thread(command.upgrade, config, _AFTER)

        assert (
            await connection.fetchval("SELECT version_num FROM public.alembic_version")
        ) == _AFTER
        assert await connection.fetchval(
            "SELECT name FROM feature.features WHERE feature_id=$1::uuid", master
        ) == "해수욕장"
        assert json.loads(
            await connection.fetchval(
                "SELECT facility_info FROM feature.feature_places WHERE feature_id=$1::uuid",
                master,
            )
        ) == {"visitor_info": {"x": "A"}}
        owners = await connection.fetch(
            "SELECT DISTINCT source_entity_key FROM feature.feature_base_field_values "
            "WHERE feature_id=$1::uuid",
            master,
        )
        assert [row["source_entity_key"] for row in owners] == [a["entity"]]
        kept = await connection.fetchrow(
            "SELECT field_values, source_record_key FROM feature.feature_secondary_source_fields "
            "WHERE feature_id=$1::uuid AND source_entity_key=$2",
            master,
            b["entity"],
        )
        assert kept is not None
        assert json.loads(kept["field_values"]) == b_values
        assert kept["source_record_key"] == b["record"]
        # 대표 원천의 claim Feature는 원천 하나라 보조 관측이 없다.
        assert await connection.fetchval(
            "SELECT count(*) FROM feature.feature_secondary_source_fields "
            "WHERE feature_id=$1::uuid",
            claim_of_a,
        ) == 0
        # 정리 drain이 대기열을 비웠다(실패 항목 없음).
        assert await connection.fetchval(
            "SELECT count(*) FROM feature.feature_base_reprojection_queue"
        ) == 0
    finally:
        await connection.close()


async def test_462_leaves_a_mixed_master_without_any_representative_observation(
    db_at_461: tuple[Config, str],
) -> None:
    """prod 2026-11-29 1건의 위상 — 대표 원천의 base를 비대표가 전부 덮었고 다른 Feature에도 없다.

    462는 대표의 관측을 어디서도 찾지 못해 base를 그대로 둔다(NOTICE로 건수만 남긴다). 비대표의
    값은 보조 관측으로 채워 두므로, 대표 원천의 다음 적재가 base를 쓰면 섞임이 풀리고 비대표 값은
    잃지 않는다.
    """
    config, superuser_dsn = db_at_461
    connection = await _connect(superuser_dsn)
    try:
        async with connection.transaction():
            a = await _source(connection, "a")
            b = await _source(connection, "b")
        master = await _feature(connection)
        await _link(connection, master, a, 0)
        await _link(connection, master, b, 1)
        a_values = {"core.name": "해수욕장", "place.facility_info": {"visitor_info": {"x": "A"}}}
        b_values = {
            "core.name": "해수욕장(관광지)",
            "place.facility_info": {"visitor_info": {"x": "B"}},
        }
        async with connection.transaction():
            await _patch(connection, master, a, a_values)
            # 461: gate가 없어 비대표 B가 대표 A의 base 행을 전부 덮는다.
            await _patch(connection, master, b, b_values)

        with alembic_schema_owner_role():
            await asyncio.to_thread(command.upgrade, config, _AFTER)

        # 대표 A의 관측이 어디에도 없다 — base는 B 값 그대로(고치지 못한 1건).
        assert await connection.fetchval(
            "SELECT name FROM feature.features WHERE feature_id=$1::uuid", master
        ) == "해수욕장(관광지)"
        assert await connection.fetchval(
            "SELECT source_entity_key FROM feature.feature_primary_sources "
            "WHERE feature_id=$1::uuid",
            master,
        ) == a["entity"]
        kept = await connection.fetchrow(
            "SELECT field_values FROM feature.feature_secondary_source_fields "
            "WHERE feature_id=$1::uuid AND source_entity_key=$2",
            master,
            b["entity"],
        )
        assert kept is not None
        assert json.loads(kept["field_values"]) == b_values
        # 건너뛴 항목은 대기열에 남기지 않는다(다음 대표 관측이 쓴다).
        assert await connection.fetchval(
            "SELECT count(*) FROM feature.feature_base_reprojection_queue"
        ) == 0

        # 대표 A의 다음 적재(prod: #1583 해수욕장 변환 변경 뒤 첫 run)가 base를 쓴다.
        async with connection.transaction():
            await _patch(connection, master, a, a_values)
        assert await connection.fetchval(
            "SELECT name FROM feature.features WHERE feature_id=$1::uuid", master
        ) == "해수욕장"
        owners = await connection.fetch(
            "SELECT DISTINCT source_entity_key FROM feature.feature_base_field_values "
            "WHERE feature_id=$1::uuid",
            master,
        )
        assert [row["source_entity_key"] for row in owners] == [a["entity"]]
        kept = await connection.fetchrow(
            "SELECT field_values FROM feature.feature_secondary_source_fields "
            "WHERE feature_id=$1::uuid AND source_entity_key=$2",
            master,
            b["entity"],
        )
        assert kept is not None
        assert json.loads(kept["field_values"]) == b_values
    finally:
        await connection.close()
