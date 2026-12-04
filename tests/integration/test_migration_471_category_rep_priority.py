"""alembic 471(범주 대표 우선순위)를 **TourAPI가 먼저 붙은 병합 해수욕장**이 있는 DB에 적용한다.

468까지 올린 DB에 그 모양을 만든다: master M에 TourAPI 모양 원천 B(먼저 붙음 — 468 규칙의 대표)와
해양수산부 해수욕장 원천 A(``khoa_beaches``, 나중에 붙음)가 primary다. M의 base는 B의 값이고 A의
관측은 보조 관측(462)에 있다. 471은 해수욕장 범주(``01050100``)에서 A를 대표로 다시 고르고 drain으로
M의 base를 A의 값으로 다시 투영해야 한다. 해양수산부 행은 ``scope='dataset'``이라 TourAPI가 범주를
해안·섬(``01020300``)으로 쓴 master도 같다(적대 리뷰 2026-12-04). 해양수산부가 없는 다중 원천은
그대로다.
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
_BEFORE: Final = "470_writer_drain_restore_origin"
_AFTER: Final = "471_category_rep_priority"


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
async def db_at_468(pg_container: object) -> AsyncIterator[tuple[Config, str]]:
    """fresh DB를 배포 경로로 **468까지만** 올린다. (Config, superuser DSN)."""
    raw_dsn = pg_container.get_connection_url()  # type: ignore[attr-defined]
    database = f"catprio_{uuid4().hex}"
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


async def _source(connection: Any, label: str, *, mof: bool) -> dict[str, Any]:
    """원천 하나(entity·record·head). ``mof``면 baseline의 ``khoa_beaches`` dataset에 둔다."""
    identity = f"mig471-{label}-{uuid4().hex[:12]}"
    if mof:
        provider, dataset_key = "python-khoa-api", "khoa_beaches"
        dataset = await connection.fetchval(
            "SELECT provider_dataset_id FROM provider_sync.provider_datasets "
            "WHERE dataset_key='khoa_beaches'"
        )
    else:
        provider, dataset_key = "map471-migration", identity
        dataset = await connection.fetchval(
            "INSERT INTO provider_sync.provider_datasets "
            "(provider,dataset_key,display_name,source_kind) "
            "VALUES($1,$2,'471 migration','manual') RETURNING provider_dataset_id",
            provider,
            dataset_key,
        )
    payload_hash = make_payload_hash({"fixture": identity})
    keys = {
        "provider": provider,
        "dataset_key": dataset_key,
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


async def _feature(connection: Any, category: str) -> str:
    feature_id = str(uuid4())
    await connection.execute(
        "INSERT INTO feature.features (feature_id,kind,name,category,lifecycle_state,"
        "publication_state,quality_state) VALUES($1::uuid,'place','before',$2,"
        "'active','published','valid')",
        feature_id,
        category,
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


async def _merged_pair(
    connection: Any, category: str, *, mof: bool = True
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """TourAPI 모양 B가 먼저, 해양수산부 A가 나중에 붙은 master. 468 규칙으로 B가 대표·base."""
    async with connection.transaction():  # record·head 짝은 한 transaction의 끝에서 검사된다.
        a = await _source(connection, "mof", mof=mof)
        b = await _source(connection, "tour", mof=False)
    master = await _feature(connection, category)
    await _link(connection, master, b, 0)
    await _link(connection, master, a, 1)
    async with connection.transaction():
        await _patch(connection, master, b, {"core.name": "경포해변", "core.category": category})
        # 468: A는 대표가 아니다 — 관측은 보조 관측으로만 간다(462).
        await _patch(
            connection,
            master,
            a,
            {
                "core.name": "경포해수욕장",
                "core.category": "01050100",
                "place.place_kind": "beach",
            },
        )
    return master, a, b


async def _state(connection: Any, feature_id: str) -> dict[str, Any]:
    row = await connection.fetchrow(
        "SELECT f.name, p.place_kind, ps.source_entity_key AS representative "
        "FROM feature.features f JOIN feature.feature_places p USING (feature_id) "
        "JOIN feature.feature_primary_sources ps USING (feature_id) "
        "WHERE f.feature_id=$1::uuid",
        feature_id,
    )
    owners = await connection.fetch(
        "SELECT DISTINCT source_entity_key FROM feature.feature_base_field_values "
        "WHERE feature_id=$1::uuid",
        feature_id,
    )
    return {**dict(row), "owners": sorted(r["source_entity_key"] for r in owners)}


async def test_471_makes_mof_the_representative_of_a_tourapi_first_beach(
    db_at_468: tuple[Config, str],
) -> None:
    config, superuser_dsn = db_at_468
    connection = await _connect(superuser_dsn)
    try:
        beach, a, b = await _merged_pair(connection, "01050100")
        coast, coast_a, _ = await _merged_pair(connection, "01020300")
        other, _, other_b = await _merged_pair(connection, "01000000", mof=False)
        before = await _state(connection, beach)
        assert before["representative"] == b["entity"]
        assert before["name"] == "경포해변"

        with alembic_schema_owner_role():
            await asyncio.to_thread(command.upgrade, config, _AFTER)

        assert (
            await connection.fetchval("SELECT version_num FROM public.alembic_version")
        ) == _AFTER
        after = await _state(connection, beach)
        # 해수욕장 범주: 해양수산부가 대표, base는 그 보조 관측으로 다시 투영됐다.
        assert after["representative"] == a["entity"]
        assert after["name"] == "경포해수욕장"
        assert after["place_kind"] == "beach"
        assert after["owners"] == [a["entity"]]
        # 밀린 TourAPI 값은 보조 관측으로 옮겨졌다.
        kept = await connection.fetchval(
            "SELECT field_values FROM feature.feature_secondary_source_fields "
            "WHERE feature_id=$1::uuid AND source_entity_key=$2",
            beach,
            b["entity"],
        )
        assert json.loads(kept)["core.name"] == "경포해변"
        # TourAPI가 해안·섬 범주로 쓴 master도 해양수산부가 대표(dataset 범위).
        coast_after = await _state(connection, coast)
        assert coast_after["representative"] == coast_a["entity"]
        assert coast_after["name"] == "경포해수욕장"
        # 해양수산부가 없는 다중 원천은 우선순위가 걸리지 않는다 — 먼저 붙은 원천 그대로.
        untouched = await _state(connection, other)
        assert untouched["representative"] == other_b["entity"]
        assert untouched["name"] == "경포해변"
        # 정리 drain이 대기열을 비웠고, F10(사본 = 규칙)이 0이다.
        assert await connection.fetchval(
            "SELECT count(*) FROM feature.feature_base_reprojection_queue"
        ) == 0
        assert await connection.fetchval(
            "SELECT count(*) FROM feature.feature_primary_sources ps "
            "LEFT JOIN feature.feature_primary_source_rule r USING (feature_id) "
            "WHERE ps.source_entity_key IS DISTINCT FROM r.source_entity_key"
        ) == 0
        assert await connection.fetchval(
            "SELECT count(*) FROM feature.representative_source_priorities"
        ) == 1
    finally:
        await connection.close()
