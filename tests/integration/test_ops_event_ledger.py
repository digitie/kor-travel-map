"""alembic 475 운영 이벤트 원장 — Map 생산 지점·권한·receipt를 실제 PostgreSQL에서 본다.

common 원장 자체(commit 순서 seq·dedupe·삭제 경계)는 kor-travel-common 통합 시험이 맡는다. 여기서는
Map이 정한 것만 본다.

- 458 원본 statement trigger가 **한 transaction·topic당 이벤트 하나**만 낸다(수천 번 불려도).
- savepoint를 되돌리면 그 안에서 낸 이벤트와 GUC 표식이 함께 사라져 바깥에서 다시 낸다.
- 도메인 row trigger(import job·job event)와 heartbeat 갱신 제외.
- runtime LOGIN은 ``emit_event``만 부를 수 있고 원장·pending·sequence를 직접 쓰지 못한다.
- POI target receipt: 쓰기와 같은 transaction의 이벤트 seq를 commit 뒤 읽는다.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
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
