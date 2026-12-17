"""alembic 475 운영 이벤트 원장 — Map 생산 지점·권한·receipt를 실제 PostgreSQL에서 본다.

common 원장 자체(commit 순서 seq·dedupe·삭제 경계)는 kor-travel-common 통합 시험이 맡는다. 여기서는
Map이 정한 것만 본다.

- 458 원본 statement trigger가 **한 transaction·topic당 이벤트 하나**만 낸다(수천 번 불려도).
- savepoint를 되돌리면 그 안에서 낸 이벤트와 GUC 표식이 함께 사라져 바깥에서 다시 낸다.
- 도메인 row trigger(import job·job event)와 heartbeat 갱신 제외.
- runtime LOGIN은 ``emit_event``만 부를 수 있고 원장·pending·sequence를 직접 쓰지 못한다.
- POI target receipt: 쓰기와 같은 transaction의 이벤트 seq를 commit 뒤 읽는다.
- 고정한 common(py 1.7.0): head(475 + 480 패치, ACL 조정) 뒤 ``store_patch_sql``은 catalog를 바꾸지
  않는다(배포 전 patch가 이미 들어 있다), 단일 LOGIN의 ``ops_action`` 보존 삭제·재조회 확정·운영자
  확정이 감사 보호를 통과한다.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from kortravelcommon.ops.events import LedgerConfig
from kortravelcommon.ops.purge import purge_older_than
from kortravelcommon.ops.store import store_patch_sql
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.infra.poi_cache_target_repo import (
    emit_poi_cache_target_live_event,
    read_poi_cache_target_live_receipt,
    upsert_poi_cache_target,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


async def _high_water(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(
            (await conn.execute(text("SELECT COALESCE(max(seq), 0) FROM ops.ops_event")))
            .scalar_one()
        )


async def _events_after(engine: AsyncEngine, after: int) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT seq, topic, key, kind, data FROM ops.ops_event "
                    "WHERE seq > :after ORDER BY seq"
                ),
                {"after": after},
            )
        ).mappings()
        out = []
        for row in rows:
            data = row["data"]
            out.append({**row, "data": json.loads(data) if isinstance(data, str) else data})
        return out


async def test_statement_trigger_emits_one_event_per_transaction_and_topic(
    migrated_engine: AsyncEngine,
) -> None:
    """긴 transaction이 topic 원본을 여러 번 써도 commit 하나에 이벤트 하나다(458 대체)."""
    before = await _high_water(migrated_engine)
    async with AsyncSession(migrated_engine) as session, session.begin():
        for _ in range(50):
            await session.execute(
                text("UPDATE ops.provider_refresh_policies SET updated_at = updated_at")
            )
            await session.execute(
                text("UPDATE ops.data_integrity_violations SET status = status WHERE false")
            )
        # 아직 commit 전 — 원장에는 아무것도 없다(반영은 commit 직전).
        pending = (
            await session.execute(text("SELECT count(*) FROM ops.ops_event_pending"))
        ).scalar_one()
        assert pending == 2
    events = await _events_after(migrated_engine, before)
    assert [(e["topic"], e["key"], e["kind"]) for e in events] == [
        ("x.map.provider_sync", "provider_sync", "changed"),
        ("x.map.dataset_projection", "dataset_projection", "changed"),
    ]
    async with migrated_engine.connect() as conn:
        leftover = (
            await conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM ops.ops_event_pending)"
                    " + (SELECT count(*) FROM ops.ops_event_txmark)"
                )
            )
        ).scalar_one()
    assert leftover == 0


async def test_savepoint_rollback_reemits_in_the_outer_transaction(
    migrated_engine: AsyncEngine,
) -> None:
    before = await _high_water(migrated_engine)
    async with AsyncSession(migrated_engine) as session, session.begin():
        nested = await session.begin_nested()
        await session.execute(
            text("UPDATE ops.provider_refresh_policies SET updated_at = updated_at")
        )
        await nested.rollback()
        # 되돌린 savepoint의 pending 행과 GUC 표식이 함께 사라졌다 — 다시 낸다.
        await session.execute(
            text("UPDATE ops.provider_refresh_policies SET updated_at = updated_at")
        )
        await session.execute(
            text("UPDATE ops.provider_refresh_policies SET updated_at = updated_at")
        )
    events = await _events_after(migrated_engine, before)
    assert [e["topic"] for e in events] == ["x.map.provider_sync"]


async def test_rolled_back_transaction_emits_nothing(migrated_engine: AsyncEngine) -> None:
    before = await _high_water(migrated_engine)
    async with AsyncSession(migrated_engine) as session:
        await session.begin()
        await session.execute(
            text("UPDATE ops.provider_refresh_policies SET updated_at = updated_at")
        )
        await session.rollback()
    assert await _events_after(migrated_engine, before) == []


async def test_import_job_row_trigger_skips_heartbeat_only_updates(
    migrated_engine: AsyncEngine,
) -> None:
    job_id = str(uuid4())
    before = await _high_water(migrated_engine)
    async with AsyncSession(migrated_engine) as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO ops.import_jobs (job_id, kind, queue_sequence) "
                "VALUES (CAST(:job_id AS uuid), 'ops_live_probe', 1)"
            ),
            {"job_id": job_id},
        )
    after_insert = await _high_water(migrated_engine)
    async with AsyncSession(migrated_engine) as session, session.begin():
        await session.execute(
            text(
                "UPDATE ops.import_jobs SET heartbeat_at = now() "
                "WHERE job_id = CAST(:job_id AS uuid)"
            ),
            {"job_id": job_id},
        )
    assert await _events_after(migrated_engine, after_insert) == []
    async with AsyncSession(migrated_engine) as session, session.begin():
        await session.execute(
            text(
                "UPDATE ops.import_jobs SET status = 'running', started_at = now() "
                "WHERE job_id = CAST(:job_id AS uuid)"
            ),
            {"job_id": job_id},
        )
        await session.execute(
            text(
                "INSERT INTO ops.import_job_events (job_id, level, message) "
                "VALUES (CAST(:job_id AS uuid), 'info', 'a'), "
                "(CAST(:job_id AS uuid), 'info', 'b')"
            ),
            {"job_id": job_id},
        )
    try:
        events = await _events_after(migrated_engine, before)
        job_events = [e for e in events if e["key"] == job_id]
        assert [(e["topic"], e["kind"]) for e in job_events] == [
            ("x.map.import_job", "created"),
            ("x.map.import_job", "changed"),
            ("x.map.import_job_event", "appended"),
        ]
        created, changed, appended = job_events
        assert created["data"]["status"] == "queued"
        assert changed["data"]["status"] == "running"
        assert changed["data"]["job_kind"] == "ops_live_probe"
        assert appended["data"] == {"job_id": job_id}
        # 자유 텍스트(message·error_message)는 원장에 들어가지 않는다(설계 §10).
        assert "message" not in json.dumps([e["data"] for e in job_events])
    finally:
        async with AsyncSession(migrated_engine) as cleanup, cleanup.begin():
            await cleanup.execute(
                text("DELETE FROM ops.import_job_events WHERE job_id = CAST(:j AS uuid)"),
                {"j": job_id},
            )
            await cleanup.execute(
                text("DELETE FROM ops.import_jobs WHERE job_id = CAST(:j AS uuid)"),
                {"j": job_id},
            )


async def test_import_job_progress_only_is_silent_and_run_relink_notifies_old_run(
    migrated_engine: AsyncEngine,
) -> None:
    """진행률만 바뀐 갱신은 이벤트가 없고, run 연결이 바뀌면 옛 run 구독도 이벤트를 받는다."""
    job_id = str(uuid4())
    async with AsyncSession(migrated_engine) as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO ops.import_jobs (job_id, kind, queue_sequence, dagster_run_id) "
                "VALUES (CAST(:job_id AS uuid), 'ops_live_probe', 1, 'run-old')"
            ),
            {"job_id": job_id},
        )
    try:
        before = await _high_water(migrated_engine)
        async with AsyncSession(migrated_engine) as session, session.begin():
            await session.execute(
                text("UPDATE ops.import_jobs SET progress = 40 WHERE job_id = CAST(:j AS uuid)"),
                {"j": job_id},
            )
        assert await _events_after(migrated_engine, before) == []
        async with AsyncSession(migrated_engine) as session, session.begin():
            await session.execute(
                text(
                    "UPDATE ops.import_jobs SET dagster_run_id = 'run-new' "
                    "WHERE job_id = CAST(:j AS uuid)"
                ),
                {"j": job_id},
            )
        events = [e for e in await _events_after(migrated_engine, before) if e["key"] == job_id]
        assert [(e["kind"], e["data"]["dagster_run_id"]) for e in events] == [
            ("changed", "run-new"),
            ("unlinked", "run-old"),
        ]
    finally:
        async with AsyncSession(migrated_engine) as cleanup, cleanup.begin():
            await cleanup.execute(
                text("DELETE FROM ops.import_jobs WHERE job_id = CAST(:j AS uuid)"), {"j": job_id}
            )


async def test_ops_live_guc_names_are_bounded_by_topic(migrated_engine: AsyncEngine) -> None:
    """pool된 backend에 key별 custom GUC 이름이 쌓이지 않는다 — 이름은 topic마다 하나다."""
    job_ids = [str(uuid4()) for _ in range(5)]
    async with migrated_engine.connect() as conn:
        transaction = await conn.begin()
        for job_id in job_ids:
            await conn.execute(
                text(
                    "INSERT INTO ops.import_jobs (job_id, kind, queue_sequence) "
                    "VALUES (CAST(:job_id AS uuid), 'ops_live_probe', 1)"
                ),
                {"job_id": job_id},
            )
        # placeholder GUC는 pg_settings에 보이지 않는다 — 이름으로 직접 읽는다.
        topic_mark = (
            await conn.execute(
                text("SELECT current_setting('ktm_live.x_map_import_job', true)")
            )
        ).scalar_one()
        per_key_mark = (
            await conn.execute(
                text(
                    "SELECT current_setting('ktm_live.h' || md5('x.map.import_job' || chr(31) "
                    "|| :key), true)"
                ),
                {"key": job_ids[0]},
            )
        ).scalar_one()
        await transaction.rollback()
    assert topic_mark is not None
    assert topic_mark.endswith(tuple("0123456789abcdef"))
    assert per_key_mark is None


async def test_runtime_login_can_only_emit_through_the_definer_function(
    api_runtime_engine: AsyncEngine,
) -> None:
    """원장 우회는 문서가 아니라 권한으로 막는다(설계 §5.7 "권한 강제")."""
    denied = (
        "INSERT INTO ops.ops_event (seq, topic, key, kind, data, created_at) "
        "VALUES (1, 't', 'k', 'x', '{}', now())",
        "INSERT INTO ops.ops_event_pending (txid, topic, key, kind, data) "
        "VALUES (1, 't', 'k', 'x', '{}')",
        "SELECT nextval('ops.ops_event_seq')",
        "UPDATE ops.ops_event_watermark SET purged_through = purged_through",
    )
    async with api_runtime_engine.connect() as conn:
        for statement in denied:
            transaction = await conn.begin()
            with pytest.raises(DBAPIError) as raised:
                await conn.execute(text(statement))
            assert "permission denied" in str(raised.value)
            await transaction.rollback()
        transaction = await conn.begin()
        await conn.execute(
            text(
                "SELECT ops.emit_event('x.map.probe', 'k', 'probe', "
                "CAST('{}' AS jsonb), NULL, NULL)"
            )
        )
        cursor = (
            await conn.execute(
                text(
                    "SELECT GREATEST(COALESCE((SELECT max(seq) FROM ops.ops_event), 0), "
                    "(SELECT purged_through FROM ops.ops_event_watermark WHERE id = 1))"
                )
            )
        ).scalar_one()
        assert cursor >= 0
        await transaction.rollback()


async def test_poi_target_receipt_is_the_seq_of_its_own_event(
    migrated_engine: AsyncEngine,
) -> None:
    """ADR-065 개정: receipt = 쓰기와 같은 transaction이 낸 원장 이벤트의 seq."""
    suffix = uuid4().hex
    external_system = f"receipt-{suffix}"
    before = await _high_water(migrated_engine)
    try:
        async with AsyncSession(migrated_engine) as session:
            async with session.begin():
                target = await upsert_poi_cache_target(
                    session,
                    external_system=external_system,
                    target_key="t1",
                    lon=126.978,
                    lat=37.5665,
                    radius_km=1.0,
                )
                dedupe_key = await emit_poi_cache_target_live_event(session, target)
            receipt = await read_poi_cache_target_live_receipt(session, dedupe_key)
        events = await _events_after(migrated_engine, before)
        own = [e for e in events if e["topic"] == "x.map.poi_cache_target"]
        assert len(own) == 1
        assert str(own[0]["seq"]) == receipt.live_seq
        assert own[0]["key"] == target.target_id
        assert own[0]["data"] == {
            "target_id": target.target_id,
            "lock_version": target.lock_version,
            "deleted": False,
        }
        # 같은 쓰기의 statement trigger(dataset_projection)도 같은 commit에서 함께 반영된다.
        assert "x.map.dataset_projection" in {e["topic"] for e in events}
    finally:
        async with AsyncSession(migrated_engine) as cleanup, cleanup.begin():
            await cleanup.execute(
                text("DELETE FROM ops.poi_cache_targets WHERE external_system = :e"),
                {"e": external_system},
            )


def _ledger_config() -> LedgerConfig:
    """475가 쓴 ``LedgerConfig``(역할·namespace는 migration 상수가 정본)."""
    path = (
        Path(__file__).resolve().parents[2] / "alembic" / "versions" / "475_ops_event_ledger.py"
    )
    spec = importlib.util.spec_from_file_location("_rev475_ops_event_ledger_it", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return LedgerConfig(
        namespace_key=module.LEDGER_NAMESPACE_KEY,
        schema="ops",
        runtime_roles=module.LEDGER_RUNTIME_ROLES,
        maintenance_roles=module.LEDGER_MAINTENANCE_ROLES,
    )


#: 저장 표 4개와 감사 보호 함수의 catalog 지문(열·기본값·열 권한·제약·표 권한·trigger·
#: 함수 본문·권한). ACL 항목은 정렬해 비교한다 — 같은 권한의 GRANT 순서는 의미가 없다.
_STORE_CATALOG_SQL = """
SELECT pg_catalog.jsonb_build_object(
  'columns', (
    SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(
             c.relname, a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), a.attnotnull,
             pg_catalog.pg_get_expr(d.adbin, d.adrelid),
             (SELECT pg_catalog.array_agg(i::text ORDER BY i::text) FROM unnest(a.attacl) AS i))
           ORDER BY c.relname, a.attnum)
      FROM pg_catalog.pg_attribute AS a
      JOIN pg_catalog.pg_class AS c ON c.oid = a.attrelid
      LEFT JOIN pg_catalog.pg_attrdef AS d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
     WHERE c.relnamespace = 'ops'::regnamespace
       AND c.relname IN ('ops_action', 'ops_log', 'ops_request_log', 'ops_call_log')
       AND a.attnum > 0 AND NOT a.attisdropped),
  'constraints', (
    SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(
             c.relname, k.conname, k.contype, pg_catalog.pg_get_constraintdef(k.oid))
           ORDER BY c.relname, k.conname)
      FROM pg_catalog.pg_constraint AS k
      JOIN pg_catalog.pg_class AS c ON c.oid = k.conrelid
     WHERE c.relnamespace = 'ops'::regnamespace
       AND c.relname IN ('ops_action', 'ops_log', 'ops_request_log', 'ops_call_log')),
  'tables', (
    SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(
             c.relname, c.relowner::regrole::text,
             (SELECT pg_catalog.array_agg(i::text ORDER BY i::text) FROM unnest(c.relacl) AS i))
           ORDER BY c.relname)
      FROM pg_catalog.pg_class AS c
     WHERE c.relnamespace = 'ops'::regnamespace
       AND c.relname IN ('ops_action', 'ops_log', 'ops_request_log', 'ops_call_log')),
  'triggers', (
    SELECT pg_catalog.jsonb_agg(pg_catalog.pg_get_triggerdef(t.oid) ORDER BY t.tgname)
      FROM pg_catalog.pg_trigger AS t
     WHERE t.tgrelid = 'ops.ops_action'::regclass AND NOT t.tgisinternal),
  'guard', (
    SELECT pg_catalog.jsonb_build_array(
             pg_catalog.md5(p.prosrc), p.proconfig, p.proowner::regrole::text, p.prosecdef,
             (SELECT pg_catalog.array_agg(i::text ORDER BY i::text) FROM unnest(p.proacl) AS i))
      FROM pg_catalog.pg_proc AS p
     WHERE p.oid = 'ops.ops_action_guard()'::regprocedure)
)
"""


async def test_store_patch_after_head_changes_nothing(migrated_engine: AsyncEngine) -> None:
    """common "배포 전 ``store_patch_sql``"이 head(+ACL 조정) 뒤에 아무것도 바꾸지 않는다.

    475 사이드카(dev10 ``store_upgrade_sql``)에 480이 py 1.7.0 ``store_patch_sql``(운영자 확정
    열·CHECK·대상별 색인·새 감사 함수·열 권한)을 얹었으므로 patch가 맞추는 모양을 이미 갖는다. ``migrated_engine``은 api-entrypoint와
    같이 ACL 조정까지 마친 DB다 — 조정기가 runtime 열 권한을 dev10 목록대로 다시 주지
    않으면 patch가 그 열 권한을 되살려 여기서 지문이 달라진다. patch는 migration과 같은
    역할(schema owner)로 두 번 돌린다(멱등).
    """
    patch = store_patch_sql(_ledger_config())
    async with migrated_engine.connect() as conn:
        transaction = await conn.begin()
        try:
            before = (await conn.execute(text(_STORE_CATALOG_SQL))).scalar_one()
            await conn.execute(text("SET LOCAL ROLE ktm_feature_schema_owner"))
            for _ in range(2):
                for statement in patch:
                    await conn.execute(text(statement))
            after = (await conn.execute(text(_STORE_CATALOG_SQL))).scalar_one()
        finally:
            await transaction.rollback()
    assert after == before
    columns = {(entry[0], entry[1]) for entry in before["columns"]}
    assert {
        ("ops_action", "resolved_by"),
        ("ops_action", "resolved_request_id"),
        ("ops_action", "resolution_actor"),
        ("ops_action", "resolution_reason"),
    } <= columns


async def test_single_login_purges_and_resolves_ops_action_through_the_audit_guard(
    api_runtime_engine: AsyncEngine,
) -> None:
    """dev10 감사 보호 + 정비 역할 권한이 ADR-100 단일 LOGIN 구조에서 그대로 돈다.

    - ``purge_older_than``: 보존 기간을 넘기고 lease도 끝난 시도는 unknown(202)으로 확정한 뒤 완료
      행과 함께 지운다. lease 안의 오래된 시도·보존 기간 안의 행은 남긴다.
    - 재조회 확정(``resolve_unknown``의 열 갱신): ACL 조정 뒤에도 runtime 열 권한이 남아 있다.
    """
    actor = f"probe:ops-action-{uuid4().hex[:12]}"
    day = timedelta(days=1)
    rows: dict[str, tuple[str, str | None, int | None, timedelta | None, timedelta]] = {
        # target_id: (state, result, http_status, lease_until - now, now - created_at)
        "done-old": ("done", "accepted", 200, None, 3 * day),
        "expired-old": ("in_progress", None, None, -2 * day, 3 * day),
        "leased-old": ("in_progress", None, None, timedelta(hours=1), 3 * day),
        "unknown-new": ("done", "unknown", 202, None, timedelta(0)),
        "unknown-operator": ("done", "unknown", 202, None, timedelta(0)),
    }
    try:
        async with api_runtime_engine.begin() as conn:
            for target_id, (state, result, status, lease, age) in rows.items():
                await conn.execute(
                    text(
                        "INSERT INTO ops.ops_action (actor, action_id, action, target_kind, "
                        "target_id, tier, request_fingerprint, state, result, http_status, "
                        "lease_until, attempt_token, created_at, updated_at) "
                        "VALUES (:actor, CAST(:action_id AS uuid), 'probe.run', 'probe', "
                        ":target_id, 1, 'fp', :state, :result, :status, "
                        "now() + CAST(:lease AS interval), CAST(:token AS uuid), "
                        "now() - CAST(:age AS interval), now() - CAST(:age AS interval))"
                    ),
                    {
                        "actor": actor,
                        "action_id": str(uuid4()),
                        "target_id": target_id,
                        "state": state,
                        "result": result,
                        "status": status,
                        "lease": lease,
                        "token": str(uuid4()) if state == "in_progress" else None,
                        "age": age,
                    },
                )
        deleted = await purge_older_than(
            api_runtime_engine, "ops.ops_action", "created_at", timedelta(days=1)
        )
        assert deleted >= 2
        async with api_runtime_engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE ops.ops_action SET result = 'accepted', http_status = 200, "
                    "resolved_by = 'requery', resolved_request_id = 'req-probe', "
                    "updated_at = now() WHERE actor = :actor AND target_id = 'unknown-new'"
                ),
                {"actor": actor},
            )
            # py 1.7.0 운영자 확정 — ACL 조정 뒤에도 runtime이 새 열을 고칠 수 있다(480).
            await conn.execute(
                text(
                    "UPDATE ops.ops_action SET result = 'accepted', http_status = 200, "
                    "resolved_by = 'operator', resolution_actor = 'admin', "
                    "resolution_reason = 'probe', updated_at = now() "
                    "WHERE actor = :actor AND target_id = 'unknown-operator'"
                ),
                {"actor": actor},
            )
            remaining = {
                row.target_id: (row.state, row.result, row.resolved_by)
                for row in await conn.execute(
                    text(
                        "SELECT target_id, state, result, resolved_by FROM ops.ops_action "
                        "WHERE actor = :actor"
                    ),
                    {"actor": actor},
                )
            }
        assert remaining == {
            "leased-old": ("in_progress", None, None),
            "unknown-new": ("done", "accepted", "requery"),
            "unknown-operator": ("done", "accepted", "operator"),
        }
    finally:
        async with api_runtime_engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE ops.ops_action SET state = 'done', result = 'unknown', "
                    "http_status = 202, lease_until = NULL, updated_at = now() "
                    "WHERE actor = :actor AND state = 'in_progress'"
                ),
                {"actor": actor},
            )
            await conn.execute(
                text("DELETE FROM ops.ops_action WHERE actor = :actor"), {"actor": actor}
            )
