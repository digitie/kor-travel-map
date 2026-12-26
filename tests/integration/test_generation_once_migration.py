"""alembic 491: 네 루틴만 바꾸고, 결과는 490과 같고, 되돌리면 490의 글자 그대로다."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Final

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, create_async_engine

from alembic import command
from kortravelmap.infra.db import normalize_async_dsn
from tests.integration._application_300_bootstrap import alembic_schema_owner_role
from tests.integration._rev491 import module
from tests.integration._revision_db import database_at_revision
from tests.integration.perf_gate import seed_hot_query_features

pytestmark = pytest.mark.integration

_BEFORE: Final = "490_place_reference_ownership"
_AFTER: Final = "491_generation_once_lookup_plans"
_SNAPSHOT_CALL: Final = "feature.current_theme_candidate_snapshot("


@pytest.fixture
async def db_at_490(pg_container: object) -> AsyncIterator[tuple[Config, Any, str]]:
    def upgrade(config: Config) -> None:
        command.upgrade(config, _BEFORE)

    async with database_at_revision(pg_container, upgrade) as opened:
        yield opened


async def _move(config: Config, target: str) -> None:
    run = command.upgrade if target == _AFTER else command.downgrade
    with alembic_schema_owner_role():
        await asyncio.to_thread(run, config, target)


async def _routines(connection: Any) -> dict[str, tuple[Any, ...]]:
    return {
        row[0]: tuple(row)[1:]
        for row in await connection.fetch(
            "SELECT s.signature, pg_get_functiondef(p.oid), p.proowner, p.proacl::text,"
            " p.proconfig, p.prosecdef, p.provolatile::text, p.prosrc"
            " FROM unnest($1::text[]) AS s(signature)"
            " JOIN pg_proc AS p ON p.oid = s.signature::regprocedure",
            list(module()._ROUTINES),
        )
    }


async def test_upgrade_and_downgrade_restore_the_exact_previous_state(
    db_at_490: tuple[Config, Any, str],
) -> None:
    config, connection, _dsn = db_at_490
    schema_acl = "SELECT nspacl::text FROM pg_namespace WHERE nspname = 'feature'"
    before, acl = await _routines(connection), await connection.fetchval(schema_acl)
    assert len(before) == 4

    await _move(config, _AFTER)
    after = await _routines(connection)
    assert {name: row[1:-1] for name, row in after.items()} == {
        name: row[1:-1] for name, row in before.items()
    }
    assert all(after[name][-1] != before[name][-1] for name in before)
    generation = module().GENERATION_SIGNATURE
    assert before[generation][-1].count(_SNAPSHOT_CALL) == 7
    assert after[generation][-1].count(_SNAPSHOT_CALL) == 1
    assert await connection.fetchval(schema_acl) == acl

    await _move(config, _BEFORE)
    assert await _routines(connection) == before
    assert await connection.fetchval(schema_acl) == acl


async def test_receipt_blocks_direct_and_staged_downgrade_below_490(
    db_at_490: tuple[Config, Any, str],
) -> None:
    config, connection, _dsn = db_at_490
    await _move(config, _AFTER)
    await connection.execute(
        """
        INSERT INTO ops.application_schema_operation_receipts (
          operation_id, operation, result_schema, result_sha256, map_candidate_commit,
          map_candidate_image_id, postgres_image_id, writer_fence_receipt_sha256,
          journal_sha256, journal_generation, destination_head, database_name, database_oid,
          database_owner, postgres_system_identifier, result_payload
        ) VALUES (
          gen_random_uuid(), 'application-root-300', 'kor-travel-map.application-fresh-300-root.v2',
          repeat('a',64), repeat('b',40), 'sha256:' || repeat('c',64), 'sha256:' || repeat('d',64),
          repeat('e',64), repeat('f',64), 1, $1, 'test_map', 1,
          'ktm_feature_schema_owner', '1', '{}'
        )
        """,
        _AFTER,
    )
    for current in (_AFTER, _BEFORE):
        if current == _BEFORE:
            await _move(config, _BEFORE)
        with pytest.raises(RuntimeError, match="491 영수증"):
            await _move(config, "489_public_api_key_limits")
        assert await connection.fetchval("SELECT version_num FROM alembic_version") == current
    await _move(config, _AFTER)
    assert await connection.fetchval("SELECT version_num FROM alembic_version") == _AFTER


# --- 490과 491의 결과 비교 -------------------------------------------------------

_RULES_SQL: Final = """
WITH theme AS (
  INSERT INTO feature.curated_themes (
    theme_slug, theme_name, theme_description, theme_group,
    default_curated, visibility, metadata, owner_kind
  ) VALUES ('rev491', '491 비교', '', 'test', false, 'admin_only', '{}'::jsonb, 'operator')
  RETURNING theme_id
), source AS (
  INSERT INTO feature.curated_sources (
    provider_dataset_id, source_name, source_kind, update_cycle, provider_status, metadata
  )
  SELECT provider_dataset_id, '491 비교', 'internal', 'unknown', 'implemented', '{}'::jsonb
  FROM provider_sync.provider_datasets
  WHERE provider = 'python-datagokr-api' AND dataset_key = 'standard_tourist_attractions'
  ON CONFLICT (provider_dataset_id) DO UPDATE SET source_name = excluded.source_name
  RETURNING source_id
)
INSERT INTO feature.curated_source_rules (
  theme_id, source_id, region_scope, default_action, priority, enabled, metadata, owner_kind
)
SELECT theme_id, source_id, '{"sido_code": "11"}'::jsonb, 'candidate', 10, true,
       '{}'::jsonb, 'operator'
FROM theme CROSS JOIN source
RETURNING rule_id::text
"""

#: 완료된 적재 작업 세 개. 두 번째는 자료가 바뀐 뒤, 세 번째는 맞는 장소가 없어진 뒤의 적재다.
_JOBS_SQL: Final = """
DO $jobs$ DECLARE n int; root uuid; job uuid; dataset bigint; BEGIN
  SELECT provider_dataset_id INTO STRICT dataset FROM provider_sync.provider_datasets
  WHERE provider = 'python-datagokr-api' AND dataset_key = 'standard_tourist_attractions';
  FOR n IN 1..3 LOOP
    root := md5('rev491-root-' || n)::uuid; job := md5('rev491-job-' || n)::uuid;
    INSERT INTO ops.import_jobs (job_id, kind, status, progress, started_at, finished_at,
      dagster_run_id, dagster_run_status, trigger_kind, operation_key,
      root_id, root_kind, dataset_membership_mode)
    VALUES (root, 'provider_feature_load_run', 'done', 100, now(), now(),
      'rev491-' || n, 'SUCCESS', 'manual', 'rev491', root, 'import_job', 'root');
    INSERT INTO ops.import_jobs (job_id, kind, status, progress, started_at, finished_at,
      dagster_run_id, parent_job_id, payload, root_id, root_kind, dataset_membership_mode)
    VALUES (job, 'provider_feature_load', 'done', 100, now(), now(), 'rev491-' || n, root,
      '{"authoritative_snapshot_complete": true}'::jsonb, root, 'import_job', 'root');
    INSERT INTO ops.import_job_datasets (
      job_id, provider_dataset_id, sync_scope, operation_key
    ) VALUES (job, dataset, 'dataset_wide', 'rev491');
  END LOOP;
END $jobs$
"""

_CALL_SQL: Final = """
CALL feature.materialize_theme_candidate_generation(
  CAST(:rule_id AS uuid), 'provider_full_snapshot', md5(:job)::uuid,
  NULL, NULL, NULL, '{}'::jsonb, NULL, NULL, NULL, NULL, NULL
)
"""

#: 새 id와 시각만 뺀 나머지 모든 칸을 순서까지 견준다.
_STATE_SQL: Final = {
    "candidates": """
        SELECT (to_jsonb(c) - 'candidate_id' - 'created_at' - 'updated_at')::text
        FROM feature.theme_feature_candidates AS c
        WHERE c.rule_id = CAST(:rule_id AS uuid)
        ORDER BY c.source_entity_key, c.feature_id
    """,
    "transitions": """
        SELECT (to_jsonb(t) - 'transition_id' - 'candidate_id' - 'generation_id'
                - 'occurred_at')::text
        FROM feature.theme_feature_candidate_transitions AS t
        WHERE t.rule_id = CAST(:rule_id AS uuid) ORDER BY t.transition_id
    """,
    "observations": """
        SELECT g.source_job_id::text || (to_jsonb(o) - 'candidate_id' - 'generation_id'
                - 'observed_at')::text
        FROM feature.theme_candidate_generation_observations AS o
        JOIN feature.theme_candidate_generations AS g USING (generation_id)
        WHERE g.rule_id = CAST(:rule_id AS uuid)
        ORDER BY g.source_job_id, o.source_entity_key, o.feature_id
    """,
    "generations": """
        SELECT (to_jsonb(g) - 'generation_id' - 'completed_at')::text
        FROM feature.theme_candidate_generations AS g
        WHERE g.rule_id = CAST(:rule_id AS uuid) ORDER BY g.source_job_id
    """,
}

#: 두 번째 적재에서 새로 고침, 되살림, 빠짐, 새 후보가 모두 나오게 한다.
_CHANGES_SQL: Final = (
    "UPDATE feature.theme_feature_candidates SET eligibility_present = false"
    " WHERE right(source_entity_key, 2) IN ('01', '21')",
    "UPDATE feature.theme_feature_candidates SET candidate_input_hash = repeat('c', 64)"
    " WHERE right(source_entity_key, 2) IN ('31', '41')",
    "UPDATE feature.features SET publication_state = 'suppressed' WHERE feature_id IN ("
    " SELECT feature_id FROM feature.theme_feature_candidates"
    " WHERE right(source_entity_key, 2) IN ('51', '61'))",
    "DELETE FROM feature.theme_candidate_generation_observations WHERE candidate_id IN ("
    " SELECT candidate_id FROM feature.theme_feature_candidates"
    " WHERE right(source_entity_key, 2) = '71')",
    "DELETE FROM feature.theme_feature_candidate_transitions"
    " WHERE right(source_entity_key, 2) = '71'",
    "DELETE FROM feature.theme_feature_candidates WHERE right(source_entity_key, 2) = '71'",
)

#: 세 번째 적재에서는 후보가 0건이라 남은 후보가 모두 빠진다.
_NO_MATCH_SQL: Final = (
    "UPDATE feature.features SET publication_state = 'suppressed' WHERE feature_id IN ("
    " SELECT feature_id FROM feature.theme_feature_candidates)"
)


async def _restore_490(connection: AsyncConnection) -> None:
    rev = module()
    for signature in rev._ROUTINES:
        row = (
            (await connection.execute(text(rev._CATALOG_SQL), {"signature": signature}))
            .mappings()
            .one()
        )
        body = rev._restored_body(signature, str(row["body"]))
        await connection.exec_driver_sql(
            rev._changed_definition(signature, row, body, restore=True)
        )


async def _generate(connection: AsyncConnection, rule_id: str, job: int) -> dict[str, Any]:
    row = (
        (
            await connection.execute(
                text(_CALL_SQL), {"rule_id": rule_id, "job": f"rev491-job-{job}"}
            )
        )
        .mappings()
        .one()
    )
    return {key: value for key, value in row.items() if key != "o_generation_id"}


async def _scenario(connection: AsyncConnection, rule_id: str) -> dict[str, Any]:
    await connection.execute(text("SELECT ops.lock_provider_feature_tracking_protocol(true)"))
    await connection.execute(text("SELECT ops.lock_scoped_feature_write_protocol(true)"))
    calls = [await _generate(connection, rule_id, 1), await _generate(connection, rule_id, 1)]
    await connection.execute(text("SET LOCAL session_replication_role = replica"))
    for statement in _CHANGES_SQL:
        await connection.execute(text(statement))
    await connection.execute(text("SET LOCAL session_replication_role = origin"))
    # 자료가 바뀌었으므로 앞 작업을 다시 부르면 거절해야 한다.
    savepoint = await connection.begin_nested()
    with pytest.raises(DBAPIError) as stale:
        await _generate(connection, rule_id, 1)
    await savepoint.rollback()
    calls.append(await _generate(connection, rule_id, 2))
    await connection.execute(text("SET LOCAL session_replication_role = replica"))
    await connection.execute(text(_NO_MATCH_SQL))
    await connection.execute(text("SET LOCAL session_replication_role = origin"))
    calls += [await _generate(connection, rule_id, 3), await _generate(connection, rule_id, 3)]
    state = {
        name: list((await connection.execute(text(sql), {"rule_id": rule_id})).scalars())
        for name, sql in _STATE_SQL.items()
    }
    kinds = set(
        (
            await connection.execute(
                text(
                    "SELECT transition_kind FROM feature.theme_feature_candidate_transitions"
                    " WHERE rule_id = CAST(:rule_id AS uuid)"
                ),
                {"rule_id": rule_id},
            )
        ).scalars()
    )
    return {
        "calls": calls,
        "stale": (stale.value.orig.sqlstate, str(stale.value.orig).splitlines()[0]),
        "kinds": kinds,
        **state,
    }


async def test_one_snapshot_gives_the_same_candidates_as_four(
    migrated_engine: AsyncEngine,
) -> None:
    """한 번 계산한 결과로 490과 같은 후보, 전이, 관측, 해시를 남긴다."""

    async with migrated_engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(bind=connection) as session:
                await seed_hot_query_features(session, n=1500)
                await session.flush()
            await connection.execute(text("SET LOCAL session_replication_role = replica"))
            rule_id = str(await connection.scalar(text(_RULES_SQL)))
            await connection.execute(text(_JOBS_SQL))
            await connection.execute(text("SET LOCAL session_replication_role = origin"))

            results = {}
            for name in ("490", "491"):
                savepoint = await connection.begin_nested()
                if name == "490":
                    await _restore_490(connection)
                results[name] = await _scenario(connection, rule_id)
                await savepoint.rollback()
        finally:
            await outer.rollback()

    assert results["491"] == results["490"]
    seen = results["491"]
    first, replay, second, empty, empty_replay = seen["calls"]
    assert first["o_observed_candidate_count"] > 100
    assert (first["o_replayed"], replay["o_replayed"], second["o_replayed"]) == (False, True, False)
    assert replay["o_generation_input_set_hash"] == first["o_generation_input_set_hash"]
    assert second["o_eligibility_removed_candidate_count"] > 0
    assert empty["o_observed_candidate_count"] == empty_replay["o_observed_candidate_count"] == 0
    assert empty["o_eligibility_removed_candidate_count"] == second["o_observed_candidate_count"]
    assert (empty["o_replayed"], empty_replay["o_replayed"]) == (False, True)
    assert seen["stale"][0] == "23514"
    # 네 갈래를 모두 지나지 않으면 비교가 비어 있다.
    assert seen["kinds"] == {
        "eligibility_materialize",
        "eligibility_refresh",
        "eligibility_restore",
        "eligibility_remove",
    }


# --- 표마다 따로 읽는 함수 -------------------------------------------------------


async def _lookups(connection: AsyncConnection) -> list[Any]:
    """있는 행, 없는 행, NULL, 꺼진 데이터셋에서 세 함수의 답이나 오류."""

    seen: list[Any] = []
    for sql in (
        "SELECT provider_sync.assert_active_source_entity_dataset('perf:se:000001')::text",
        "SELECT provider_sync.assert_active_source_entity_dataset('없음')::text",
        "SELECT provider_sync.assert_active_source_entity_dataset(NULL)::text",
        "SELECT provider_sync.assert_active_source_record_dataset('perf:sr:000001')::text",
        "SELECT provider_sync.assert_active_source_record_dataset('없음')::text",
        "SELECT provider_sync.assert_active_source_record_dataset(NULL)::text",
        "SELECT string_agg(provider_sync.notice_lineage_key(head), ','"
        " ORDER BY head.source_entity_key) FROM provider_sync.source_entity_heads AS head"
        " WHERE head.source_entity_key LIKE 'perf:se:%'",
        "SELECT provider_sync.notice_lineage_key(jsonb_populate_record(head,"
        " '{\"current_source_record_key\": \"없음\"}')) FROM provider_sync.source_entity_heads"
        " AS head WHERE head.source_entity_key = 'perf:se:000001'",
        "SELECT provider_sync.notice_lineage_key(jsonb_populate_record(head,"
        " '{\"source_entity_key\": \"없음\"}')) FROM provider_sync.source_entity_heads"
        " AS head WHERE head.source_entity_key = 'perf:se:000001'",
    ):
        savepoint = await connection.begin_nested()
        try:
            seen.append(await connection.scalar(text(sql)))
        except DBAPIError as error:
            seen.append((error.orig.sqlstate, str(error.orig).splitlines()[0]))
        await savepoint.rollback()
    return seen


async def test_split_lookups_answer_like_the_joined_ones(migrated_engine: AsyncEngine) -> None:
    async with migrated_engine.connect() as connection:
        outer = await connection.begin()
        try:
            async with AsyncSession(bind=connection) as session:
                await seed_hot_query_features(session, n=40)
                await session.flush()
            # 고속도로 돌발의 계보 규칙을 타는 행을 만든다.
            await connection.execute(text("SET LOCAL session_replication_role = replica"))
            await connection.execute(
                text(
                    "UPDATE provider_sync.source_entities SET"
                    " source_entity_type = 'traffic_notice',"
                    " provider_dataset_id = (SELECT provider_dataset_id"
                    "  FROM provider_sync.provider_datasets WHERE provider = 'kor-travel-transport'"
                    "  AND dataset_key = 'transport_highway_incidents')"
                    " WHERE source_entity_key IN ('perf:se:000002', 'perf:se:000003')"
                )
            )
            await connection.execute(
                text(
                    "UPDATE provider_sync.source_records SET raw_data ="
                    " '{\"occurred_date\": \" 2026-12-01 \", \"route_no\": \"A1\"}'"
                    " WHERE source_record_key = 'perf:sr:000002'"
                )
            )
            await connection.execute(text("SET LOCAL session_replication_role = origin"))
            answers = {}
            for name in ("490", "491"):
                for active in (True, False):
                    savepoint = await connection.begin_nested()
                    if name == "490":
                        await _restore_490(connection)
                    await connection.execute(
                        text("UPDATE provider_sync.provider_datasets SET is_active = :active"),
                        {"active": active},
                    )
                    answers[name, active] = await _lookups(connection)
                    await savepoint.rollback()
        finally:
            await outer.rollback()
    for active in (True, False):
        assert answers["491", active] == answers["490", active]
    working, stopped = answers["491", True], answers["491", False]
    assert working[0] == ""
    assert working[1][0] == stopped[0][0] == stopped[3][0] == "23514"
    assert working[3] is not None
    assert "2026-12-01::a1" in working[6]
    assert working[7] is None
    assert working[8] is None


async def test_generation_blocks_competing_load_and_dataset_deactivation(
    db_at_490: tuple[Config, Any, str],
) -> None:
    config, _, dsn = db_at_490
    await _move(config, _AFTER)
    engine = create_async_engine(normalize_async_dsn(dsn))
    try:
        async with engine.begin() as seed:
            async with AsyncSession(bind=seed) as session:
                await seed_hot_query_features(session, n=40)
                await session.flush()
            await seed.execute(text("SET LOCAL session_replication_role = replica"))
            rule_id = str(await seed.scalar(text(_RULES_SQL)))
            await seed.execute(text(_JOBS_SQL))
        lock = "SELECT ops.lock_provider_feature_tracking_protocol(true)"
        deactivate = (
            "UPDATE provider_sync.provider_datasets SET is_active = false "
            "WHERE provider = 'python-datagokr-api' "
            "AND dataset_key = 'standard_tourist_attractions'"
        )
        async with engine.connect() as holder, engine.connect() as other:
            async with holder.begin():
                await holder.execute(text(lock))
                await holder.execute(text("SELECT ops.lock_scoped_feature_write_protocol(true)"))
                await _generate(holder, rule_id, 1)
                await _assert_lock_timeout(other, lock)
                await _assert_lock_timeout(other, deactivate)
            # 완결 잠금이 없는 상태에서도 조회 자체가 데이터셋 행을 지켜야 한다.
            for lookup in (
                "SELECT provider_sync.assert_active_source_entity_dataset('perf:se:000001')",
                "SELECT provider_sync.assert_active_source_record_dataset('perf:sr:000001')",
            ):
                async with holder.begin():
                    await holder.execute(text(lookup))
                    await _assert_lock_timeout(other, deactivate)
            async with other.begin():
                await other.execute(text("SET LOCAL lock_timeout = '1s'"))
                await other.execute(text(lock))
                result = await other.execute(text(deactivate))
                assert result.rowcount == 1
    finally:
        await engine.dispose()


async def _assert_lock_timeout(connection: AsyncConnection, sql: str) -> None:
    async with connection.begin() as transaction:
        await connection.execute(text("SET LOCAL lock_timeout = '250ms'"))
        with pytest.raises(DBAPIError) as error:
            await connection.execute(text(sql))
        assert error.value.orig.sqlstate == "55P03"
        await transaction.rollback()


async def test_missing_observation_with_equal_counts(migrated_engine: AsyncEngine) -> None:
    """관측 수가 맞아도 후보가 다르거나 다른 세대에만 있으면 거부한다."""
    rev = module()
    fixture = """
        WITH candidates(rule_id, candidate_id, disposition, eligibility_present) AS (
          VALUES (1, 10, 'active', true), (1, 20, 'active', true),
                 (1, 30, 'active', false), (1, 40, 'retired', true), (2, 50, 'active', true)
        ), observations(generation_id, candidate_id) AS (
          VALUES (1, 10), (1, 20), (2, 10), (2, 30)
        )
    """
    async with migrated_engine.connect() as connection:
        for body in (rev._GENERATION_OLD_9, rev._GENERATION_NEW_9):
            query = (
                body.replace("feature.theme_feature_candidates", "candidates")
                .replace("feature.theme_candidate_generation_observations", "observations")
                .replace("p_rule_id", "1")
                .replace("o_generation_id", ":generation")
            )
            check = text(f"{fixture} SELECT EXISTS ({query})")
            assert await connection.scalar(check, {"generation": 1}) is False
            assert await connection.scalar(check, {"generation": 2}) is True
