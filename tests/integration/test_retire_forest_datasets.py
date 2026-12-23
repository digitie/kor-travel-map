"""alembic 487: forest로 옮긴 숲·산 자료의 등록을 끄고 남은 설정을 지운다."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import pytest
from alembic.config import Config

from alembic import command
from kortravelmap.infra.db import normalize_async_dsn
from tests.integration._application_300_bootstrap import (
    alembic_schema_owner_role,
    bootstrapped_application_300_migrator_dsn,
)

pytestmark = pytest.mark.integration

_ROOT: Final = Path(__file__).resolve().parents[2]
_BEFORE: Final = "486_mois_authority_identity"
_AFTER: Final = "487_retire_forest_datasets"

RETIRED: Final = {
    "knps_campgrounds",
    "knps_geosites",
    "knps_hazard_zones",
    "knps_linear_facilities",
    "knps_park_boundaries",
    "knps_protected_areas",
    "knps_restrooms",
    "knps_shelters",
    "knps_trails",
    "knps_visitor_centers",
    "krforest_arboretums",
    "krforest_dulle_trails",
    "krforest_landslide_forecast_issues",
    "krforest_mountain_trails",
    "krforest_recreation_forests",
    "krforest_welfare",
    "krmount_courses",
    "krmount_points",
}
_POINTS_JOB: Final = "feature_place_knps_points_job"
_FOREST_PROVIDERS: Final = "('python-knps-api', 'python-krforest-api', 'python-krmount-api')"


def _with_database(url: str, database: str) -> str:
    return urlunsplit(urlsplit(url)._replace(path=f"/{database}"))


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
async def db_at_486(pg_container: object) -> AsyncIterator[tuple[Config, Any]]:
    """fresh DB를 486까지만 올린다. (Config, superuser 연결)."""
    raw_dsn = pg_container.get_connection_url()  # type: ignore[attr-defined]
    database = f"forest_retire_{uuid4().hex}"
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
        connection = await _connect(superuser_dsn)
        try:
            yield config, connection
        finally:
            await connection.close()
    finally:
        await _admin_execute(raw_dsn, f'DROP DATABASE "{database}" WITH (FORCE)')


async def _upgrade(config: Config) -> None:
    with alembic_schema_owner_role():
        await asyncio.to_thread(command.upgrade, config, _AFTER)


async def _downgrade(config: Config) -> None:
    with alembic_schema_owner_role():
        await asyncio.to_thread(command.downgrade, config, _BEFORE)


async def _version(connection: Any) -> str:
    return str(await connection.fetchval("SELECT version_num FROM public.alembic_version"))


async def _ids(connection: Any) -> dict[str, int]:
    rows = await connection.fetch(
        "SELECT dataset_key, provider_dataset_id FROM provider_sync.provider_datasets "
        f"WHERE provider IN {_FOREST_PROVIDERS}"
    )
    return {row["dataset_key"]: row["provider_dataset_id"] for row in rows}


async def _registry(connection: Any) -> dict[str, tuple[bool, bool, bool | None]]:
    """자료별 (등록, 켜진 작업 있음, 갱신 정책). 정책 행이 없으면 ``None``."""
    rows = await connection.fetch(
        f"""
        SELECT dataset.dataset_key, dataset.is_active, policy.enabled AS policy,
               EXISTS (SELECT 1 FROM provider_sync.provider_dataset_operations AS operation
                        WHERE operation.provider_dataset_id = dataset.provider_dataset_id
                          AND operation.is_enabled) AS operation
          FROM provider_sync.provider_datasets AS dataset
          LEFT JOIN ops.provider_refresh_policies AS policy USING (provider_dataset_id)
         WHERE dataset.provider IN {_FOREST_PROVIDERS}
        """
    )
    return {row["dataset_key"]: (row["is_active"], row["operation"], row["policy"]) for row in rows}


async def _member(connection: Any, dataset_key: str) -> Any:
    return await connection.fetchrow(
        """
        SELECT scope.provider_dataset_id, scope.sync_scope, scope.operation_key
          FROM provider_sync.provider_dataset_operation_scopes AS scope
          JOIN provider_sync.provider_datasets AS dataset USING (provider_dataset_id)
         WHERE dataset.dataset_key = $1 AND scope.operation_kind = 'refresh'
         LIMIT 1
        """,
        dataset_key,
    )


async def _insert_job(connection: Any, dataset_key: str, *, status: str) -> Any:
    member = await _member(connection, dataset_key)
    async with connection.transaction():
        job_id = await connection.fetchval(
            "INSERT INTO ops.import_jobs (kind, dataset_membership_mode) "
            "VALUES ('487-probe', 'single') RETURNING job_id"
        )
        await connection.execute(
            "INSERT INTO ops.import_job_datasets "
            "(job_id, provider_dataset_id, sync_scope, operation_key) VALUES ($1, $2, $3, $4)",
            job_id,
            *member,
        )
    if status != "queued":
        await connection.execute(
            "UPDATE ops.import_jobs SET status = 'running', started_at = now() WHERE job_id = $1",
            job_id,
        )
        await connection.execute(
            "UPDATE ops.import_jobs SET status = $2, finished_at = now() WHERE job_id = $1",
            job_id,
            status,
        )
    return job_id


async def _insert_leftovers(connection: Any, dataset_id: int, member: Any) -> None:
    """장소를 지운 뒤에도 자료 단위로 남는 행."""
    await connection.execute(
        "INSERT INTO ops.provider_refresh_policies "
        "(provider_dataset_id, source_kind, targeted_policy, enabled) "
        "SELECT provider_dataset_id, source_kind, 'allow_targeted', true "
        "FROM provider_sync.provider_datasets WHERE provider_dataset_id = $1 "
        "ON CONFLICT (provider_dataset_id) DO UPDATE SET enabled = true",
        dataset_id,
    )
    await connection.execute(
        "INSERT INTO provider_sync.provider_sync_state "
        "(provider_dataset_id, sync_scope, operation_key) VALUES ($1, $2, $3)",
        *member,
    )
    await connection.execute(
        "INSERT INTO ops.data_integrity_violations "
        "(provider_dataset_id, violation_type, severity, message) "
        "VALUES ($1, '487_probe', 'info', 'probe')",
        dataset_id,
    )
    scope_id = await connection.fetchval(
        "INSERT INTO ops.integrity_observation_scopes (provider_dataset_id) VALUES ($1) "
        "RETURNING integrity_observation_scope_id",
        dataset_id,
    )
    assert scope_id is not None
    notice_scope = await connection.fetchval(
        "INSERT INTO provider_sync.notice_lifecycle_scopes "
        "(source_entity_type, mode, applied_at, state_fingerprint, provider_dataset_id) "
        "VALUES ('probe', 'snapshot', now(), $1, $2) RETURNING notice_lifecycle_scope_id",
        "0" * 64,
        dataset_id,
    )
    await connection.execute(
        "INSERT INTO provider_sync.notice_lineage_states "
        "(lineage_key, present, changed_at, notice_lifecycle_scope_id) "
        "VALUES ('probe', true, now(), $1)",
        notice_scope,
    )


async def _leftovers(connection: Any, dataset_id: int) -> dict[str, int]:
    return {
        table: await connection.fetchval(
            f"SELECT count(*) FROM {table} WHERE provider_dataset_id = $1", dataset_id
        )
        for table in (
            "provider_sync.provider_sync_state",
            "ops.data_integrity_violations",
            "ops.integrity_observation_scopes",
            "provider_sync.notice_lifecycle_scopes",
            "ops.provider_refresh_policies",
        )
    }


async def _leave_collection_traces(connection: Any) -> dict[str, Any]:
    """수집을 하던 DB처럼 모든 자료에 상태와 실행 기록을 남긴다. 자료별 끝난 작업 번호를 준다."""
    ids = await _ids(connection)
    history = {}
    for dataset_key in (*sorted(RETIRED), "knps_cultural_resources"):
        await _insert_leftovers(
            connection, ids[dataset_key], await _member(connection, dataset_key)
        )
        for status in ("failed", "done"):
            history[dataset_key] = await _insert_job(connection, dataset_key, status=status)
    # 485가 멈춘 자료처럼 정책이 꺼진 행도 섞는다.
    await connection.execute(
        "UPDATE ops.provider_refresh_policies SET enabled = false WHERE provider_dataset_id = $1",
        ids["knps_shelters"],
    )
    return history


async def _member_jobs(connection: Any, history: dict[str, Any]) -> set[tuple[str, Any]]:
    rows = await connection.fetch(
        "SELECT dataset.dataset_key, member.job_id FROM ops.import_job_datasets AS member "
        "JOIN provider_sync.provider_datasets AS dataset USING (provider_dataset_id) "
        "WHERE member.job_id = ANY($1::uuid[])",
        list(history.values()),
    )
    return {(row[0], row[1]) for row in rows}


async def test_only_the_forest_datasets_are_switched_off(db_at_486: tuple[Config, Any]) -> None:
    config, connection = db_at_486
    ids = await _ids(connection)
    assert set(ids) >= RETIRED
    others_before = await connection.fetch(
        "SELECT * FROM provider_sync.provider_datasets AS dataset "
        "WHERE NOT dataset.provider_dataset_id = ANY($1::bigint[]) ORDER BY 1",
        [ids[key] for key in RETIRED],
    )

    cultural = ids["knps_cultural_resources"]
    history = await _leave_collection_traces(connection)
    before = await _registry(connection)
    assert all(before[key][:2] == (True, True) for key in RETIRED if before[key][0])

    plan_id = await connection.fetchval(
        "INSERT INTO ops.kor_travel_geo_releases (geo_data_token, geo_version_token, state) "
        "VALUES ($1, $2, 'running') RETURNING plan_id",
        "dd1-" + "0" * 32,
        "dv1-" + "0" * 32,
    )
    items = (
        (1, _POINTS_JOB, [ids["knps_shelters"]], "pending"),
        (2, _POINTS_JOB, [cultural], "pending"),
        (3, _POINTS_JOB, [ids["knps_restrooms"]], "done"),
    )
    for position, operation, datasets, state in items:
        await connection.execute(
            "INSERT INTO ops.kor_travel_geo_release_items "
            "(plan_id, position, operation_key, provider_dataset_ids, run_config, state) "
            "VALUES ($1, $2, $3, $4, '{\"resources\": {}}'::jsonb, $5)",
            plan_id,
            position,
            operation,
            datasets,
            state,
        )

    await _upgrade(config)
    assert await _version(connection) == _AFTER

    after = await _registry(connection)
    assert {key for key, value in after.items() if value == (False, False, None)} >= RETIRED
    assert after["knps_cultural_resources"] == before["knps_cultural_resources"] == (
        True, True, True,
    )
    assert others_before == await connection.fetch(
        "SELECT * FROM provider_sync.provider_datasets AS dataset "
        "WHERE NOT dataset.provider_dataset_id = ANY($1::bigint[]) ORDER BY 1",
        [ids[key] for key in RETIRED],
    )
    for key in RETIRED:
        assert set((await _leftovers(connection, ids[key])).values()) == {0}, key
    assert set((await _leftovers(connection, cultural)).values()) == {1}
    # 수집 이력은 남는다.
    assert await _member_jobs(connection, history) == set(history.items())

    rows = await connection.fetch(
        "SELECT state, state_reason, run_config IS NULL AS cleared "
        "FROM ops.kor_travel_geo_release_items WHERE plan_id = $1 ORDER BY position",
        plan_id,
    )
    assert [tuple(row) for row in rows] == [
        ("skipped", "disabled", False),
        ("pending", None, True),
        ("done", None, False),
    ]
    assert [
        row[0]
        for row in await connection.fetch(
            "SELECT collection_key FROM feature.curation_collections "
            "WHERE collection_key IN ('forest-top-100', 'visiting-breweries')"
        )
    ] == ["visiting-breweries"]
    assert await connection.fetchval(
        "SELECT count(*) FROM feature.curated_themes WHERE theme_slug = 'forest-top-100'"
    ) == 0


async def test_going_back_leaves_collection_stopped(db_at_486: tuple[Config, Any]) -> None:
    config, connection = db_at_486
    history = await _leave_collection_traces(connection)
    before = await _registry(connection)
    await _upgrade(config)
    await _downgrade(config)
    assert await _version(connection) == _BEFORE
    registry = await _registry(connection)
    assert {key: registry[key] for key in RETIRED} == dict.fromkeys(RETIRED, (True, True, False))
    assert registry["knps_cultural_resources"] == before["knps_cultural_resources"]
    # 되돌린 동안 다시 생긴 상태가 있어도 한 번 더 올릴 수 있다.
    ids = await _ids(connection)
    for dataset_key in ("knps_shelters", "krforest_landslide_forecast_issues"):
        await _insert_leftovers(
            connection, ids[dataset_key], await _member(connection, dataset_key)
        )
    await _upgrade(config)
    registry = await _registry(connection)
    assert {key: registry[key] for key in RETIRED} == dict.fromkeys(RETIRED, (False, False, None))
    assert registry["knps_cultural_resources"] == before["knps_cultural_resources"]
    assert await _member_jobs(connection, history) == set(history.items())


async def _leave_source(connection: Any) -> None:
    await connection.execute(
        "INSERT INTO provider_sync.source_entities (source_entity_key, source_entity_type, "
        "source_entity_id, first_seen_at, last_seen_at, provider_dataset_id) "
        "VALUES ('487-probe', 'place', '487-probe', now(), now(), $1)",
        (await _ids(connection))["knps_shelters"],
    )


async def _leave_job(connection: Any) -> None:
    await _insert_job(connection, "knps_visitor_centers", status="queued")


async def _leave_item(connection: Any) -> None:
    await connection.execute(
        "INSERT INTO feature.curation_items (collection_id, external_item_id, place_name) "
        "SELECT collection_id, '487-probe', 'probe' FROM feature.curation_collections "
        "WHERE collection_key = 'forest-top-100'"
    )


async def _leave_collection(connection: Any) -> None:
    await connection.execute(
        "INSERT INTO feature.curation_collections (collection_key, theme_id, source_id, title) "
        "SELECT '487-probe', theme_id, source_id, 'probe' FROM feature.curation_collections "
        "WHERE collection_key = 'forest-top-100'"
    )


@pytest.mark.parametrize(
    ("leave", "message"),
    [
        (_leave_source, "purge them first"),
        (_leave_job, "drain first"),
        (_leave_item, "still has items"),
        (_leave_collection, "another collection"),
    ],
)
async def test_nothing_changes_while_forest_data_remains(
    db_at_486: tuple[Config, Any], leave: Any, message: str
) -> None:
    config, connection = db_at_486
    before = await _registry(connection)
    await leave(connection)
    with pytest.raises(Exception, match=message):
        await _upgrade(config)
    assert await _version(connection) == _BEFORE
    assert await _registry(connection) == before
    assert await connection.fetchval(
        "SELECT count(*) FROM feature.curation_collections WHERE collection_key = 'forest-top-100'"
    ) == 1
