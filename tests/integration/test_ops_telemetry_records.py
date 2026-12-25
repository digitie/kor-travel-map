"""운영 텔레메트리 저장·조회·보존 — PostGIS 실측(alembic 477, common ops console §9·§11).

실제 runtime LOGIN(``ktm_feature_service``)으로 common writer 셋과 ``record_ops_log``가 쓰고,
``log.tail``이 같은 transaction에서 원장에 나는지, 조회 함수(요청 ID 서버 필터·q의 event/logger
검색·타임라인·호출 집계)와 common ``purge_older_than`` 보존 삭제를 잰다.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from kortravelcommon.ops.calllog import build_call_record
from kortravelcommon.ops.events import LedgerConfig
from kortravelcommon.ops.log_handler import ops_log_writer
from kortravelcommon.ops.purge import purge_older_than
from kortravelcommon.ops.request_log import request_log_writer
from kortravelcommon.ops.store import call_log_writer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from kortravelmap.infra.log_repo import record_dagster_run_failure
from kortravelmap.infra.ops_log_repo import (
    get_call,
    list_inbound_requests,
    list_ops_logs,
    outbound_call_aggregates,
    record_ops_log,
    timeline_rows,
)

pytestmark = pytest.mark.integration

_CFG = LedgerConfig(namespace_key=1263816012)


async def _event_count(engine: AsyncEngine, key: str) -> int:
    async with engine.connect() as conn:
        return int(
            await conn.scalar(
                text("SELECT count(*) FROM ops.ops_event WHERE topic = 'log.tail' AND key = :k"),
                {"k": key},
            )
            or 0
        )


async def test_477_dropped_the_old_log_tables_and_added_query_indexes(
    migrated_engine: AsyncEngine,
) -> None:
    async with migrated_engine.connect() as conn:
        old = (
            await conn.execute(
                text(
                    "SELECT to_regclass('ops.system_log'), to_regclass('ops.api_call_log'), "
                    "to_regclass('ops.ops_call_log_target_started_idx'), "
                    "to_regclass('ops.ops_log_run_idx')"
                )
            )
        ).one()
    assert old[0] is None
    assert old[1] is None
    assert old[2] is not None
    assert old[3] is not None


async def test_system_log_snapshot_exposes_its_replay_position(
    migrated_engine: AsyncEngine, api_runtime_engine: AsyncEngine
) -> None:
    from httpx import ASGITransport, AsyncClient
    from kortravelmap.api.app import create_app
    from kortravelmap.api.db import get_session
    from kortravelmap.api.settings import ApiSettings

    request_id = str(uuid.uuid4())
    async with AsyncSession(api_runtime_engine) as session, session.begin():
        log_id = await record_ops_log(
            session,
            level="WARNING",
            logger="kortravelmap.test",
            event="ops.snapshot",
            message="snapshot boundary",
            request_id=request_id,
        )

    async with migrated_engine.connect() as conn:
        seq, ledger_id = (
            await conn.execute(
                text(
                    "SELECT e.seq, w.ledger_id::text FROM ops.ops_event e "
                    "CROSS JOIN ops.ops_event_watermark w WHERE e.key = :key AND w.id = 1"
                ),
                {"key": log_id},
            )
        ).one()

    app = create_app(ApiSettings(_env_file=None, ops_routes_enabled=True))

    async def runtime_session() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(api_runtime_engine) as session:
            yield session

    app.dependency_overrides[get_session] = runtime_session
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://test"
    ) as client:
        response = await client.get("/v1/ops/logs", params={"request_id": request_id})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [entry["log_id"] for entry in body["data"]["items"]] == [log_id]
    assert int(body["meta"]["live_cursor"]) >= seq
    assert body["meta"]["ledger_id"] == ledger_id


async def test_common_writers_persist_with_the_runtime_login(
    migrated_engine: AsyncEngine, api_runtime_engine: AsyncEngine
) -> None:
    request_id = str(uuid.uuid4())
    started = time.time()
    call = {
        **build_call_record(
            target="kor-travel-geo",
            method="POST",
            url="http://geo/v2/reverse?key=supersecretvalue",
            started=started,
            ended=started + 0.05,
            status=503,
            operation="v2/reverse",
        ),
        "request_id": request_id,
    }
    await call_log_writer(api_runtime_engine, _CFG)([call])
    await request_log_writer(api_runtime_engine, _CFG)(
        [
            {
                "request_log_id": "r_" + uuid.uuid4().hex,
                "request_id": request_id,
                "at": "2026-12-12T12:00:00.000+09:00",
                "method": "POST",
                "route": "/v1/admin/issues/{issue_id}/geocode",
                "status": 502,
                "duration_ms": 1200,
                "actor": "admin",
                "client": "c" * 32,
                "bytes_out": 99,
                "error_code": "GEO_UNAVAILABLE",
            }
        ]
    )
    log_id = "l_" + uuid.uuid4().hex
    await ops_log_writer(api_runtime_engine, _CFG)(
        [
            {
                "log_id": log_id,
                "at": "2026-12-12T12:00:00.010+09:00",
                "level": "ERROR",
                "logger": "kortravelmap.geocoding",
                "event": "geo.reverse_failed",
                "message": "reverse failed",
                "request_id": request_id,
                "run_id": None,
                "actor": None,
                "detail": {"status": 503},
            }
        ]
    )
    # log.tail은 ops_log INSERT와 같은 transaction에서 원장에 난다(설계 §6.2).
    assert await _event_count(migrated_engine, log_id) == 1

    async with AsyncSession(api_runtime_engine) as session, session.begin():
        stored = await get_call(session, call["call_id"])
        rows = await timeline_rows(session, request_id)
        requests, _ = await list_inbound_requests(session, request_id=request_id)
        aggregates = await outbound_call_aggregates(session, hours=1)
    assert stored is not None
    assert "supersecretvalue" not in stored.url
    assert len(rows.calls) == 1
    assert len(rows.requests) == 1
    assert len(rows.logs) == 1
    assert requests[0].error_code == "GEO_UNAVAILABLE"
    geo = next(row for row in aggregates if row.target == "kor-travel-geo")
    assert geo.errors >= 1
    assert geo.last_error_status == 503


async def test_audit_log_returns_the_matched_request_id(api_runtime_engine: AsyncEngine) -> None:
    original, recovered, target = (str(uuid.uuid4()) for _ in range(3))
    async with AsyncSession(api_runtime_engine) as session:
        row_id = await session.scalar(
            text(
                "INSERT INTO ops.ops_action (actor, action_id, action, target_kind, target_id, "
                "tier, request_fingerprint, state, result, attempt, request_id, "
                "recovered_request_id) "
                "VALUES ('admin', gen_random_uuid(), 'failure.ack', 'failure', :target, "
                "0, 'fp', 'done', 'accepted', 2, :original, :recovered) RETURNING id"
            ),
            {"target": target, "original": original, "recovered": recovered},
        )
        for request_id in (recovered, original, None):
            rows, _ = await list_ops_logs(session, source="audit", request_id=request_id, q=target)
            assert [(row.log_id, row.request_id) for row in rows] == [
                (f"a_{row_id}", request_id or original)
            ]
        unrelated, _ = await list_ops_logs(
            session, source="audit", request_id=str(uuid.uuid4()), q=target
        )
        assert unrelated == []


@pytest.mark.parametrize(
    ("lease", "level", "state", "result"),
    [("- interval '1 minute'", "WARNING", "done", "unknown"),
     ("+ interval '1 hour'", "INFO", "in_progress", None)],
)
async def test_audit_log_shows_an_action_past_its_lease_as_unknown(
    api_runtime_engine: AsyncEngine, lease: str, level: str, state: str, result: str | None
) -> None:
    """끊긴 동작은 로그와 타임라인에서도 동작 이력처럼 결과를 모르는 것으로 보인다."""
    request_id, target = str(uuid.uuid4()), str(uuid.uuid4())
    async with AsyncSession(api_runtime_engine) as session:
        await session.execute(
            text(
                "INSERT INTO ops.ops_action (actor, action_id, action, target_kind, target_id, "
                "tier, request_fingerprint, state, attempt, attempt_token, "
                "request_id, lease_until) "
                "VALUES ('admin', gen_random_uuid(), 'failure.ack', 'failure', :target, "
                f"0, 'fp', 'in_progress', 1, gen_random_uuid(), :request_id, now() {lease})"
            ),
            {"target": target, "request_id": request_id},
        )
        [row], _ = await list_ops_logs(session, source="audit", request_id=request_id)
        assert (row.level, row.detail["state"], row.detail["result"]) == (level, state, result)
        assert row.message.endswith(f"→ {result or state}")
        warned, _ = await list_ops_logs(
            session, source="audit", request_id=request_id, min_level="WARNING"
        )
        assert len(warned) == (level == "WARNING")
        [action] = (await timeline_rows(session, request_id)).actions
        assert (action.state, action.result) == (state, result)


async def test_record_ops_log_is_transactional_and_filters_work(
    migrated_engine: AsyncEngine, api_runtime_engine: AsyncEngine
) -> None:
    request_id = str(uuid.uuid4())
    # 되돌린 transaction의 로그·이벤트는 함께 사라진다.
    async with AsyncSession(api_runtime_engine) as session:
        await session.begin()
        rolled = await record_ops_log(
            session,
            level="ERROR",
            logger="kortravelmap.pipeline_cancellation",
            event="pipeline.cancellation.requested",
            message="must vanish",
            request_id=request_id,
        )
        await session.rollback()
    async with AsyncSession(api_runtime_engine) as session, session.begin():
        kept = await record_ops_log(
            session,
            level="WARNING",
            logger="kortravelmap.pipeline_cancellation",
            event="pipeline.cancellation.requested",
            message="cancel requested password=hunter2",
            detail={"cancellation_id": "c1", "secret": "s"},
            request_id=request_id,
        )
    assert await _event_count(migrated_engine, rolled) == 0
    assert await _event_count(migrated_engine, kept) == 1

    async with AsyncSession(api_runtime_engine) as session, session.begin():
        by_request, _ = await list_ops_logs(session, source="system", request_id=request_id)
        by_event, _ = await list_ops_logs(
            session, source="system", q="cancellation.requested", request_id=request_id
        )
        by_logger, _ = await list_ops_logs(
            session, source="system", q="pipeline_cancellation", request_id=request_id
        )
        too_high, _ = await list_ops_logs(
            session, source="system", min_level="ERROR", request_id=request_id
        )
        raw = (
            await session.execute(
                text("SELECT message, detail FROM ops.ops_log WHERE log_id = :id"), {"id": kept}
            )
        ).one()
    assert [row.log_id for row in by_request] == [kept]
    assert [row.log_id for row in by_event] == [kept]
    assert [row.log_id for row in by_logger] == [kept]
    assert too_high == []
    # 저장 전에 가렸다 — DB에도 원문이 없다(설계 §10).
    assert "hunter2" not in raw.message
    detail = raw.detail if isinstance(raw.detail, dict) else json.loads(raw.detail)
    assert detail["secret"] == "[REDACTED]"
    assert detail["cancellation_id"] == "c1"


async def test_record_dagster_run_failure_writes_ops_log_once_per_run(
    api_runtime_engine: AsyncEngine,
) -> None:
    run_id = str(uuid.uuid4())
    async with AsyncSession(api_runtime_engine) as session, session.begin():
        first = await record_dagster_run_failure(
            session, job_name="mcst_job", run_id=run_id, message="boom"
        )
        second = await record_dagster_run_failure(
            session, job_name="mcst_job", run_id=run_id, message="boom", run_status="CANCELED"
        )
        rows, _ = await list_ops_logs(session, source="system", run_id=run_id)
    assert first is True
    assert second is False
    assert [(row.event, row.logger) for row in rows] == [
        ("dagster.run_failed", "kortravelmap.dagster")
    ]


async def test_purge_older_than_respects_retention(
    migrated_engine: AsyncEngine, api_runtime_engine: AsyncEngine
) -> None:
    old_id = "l_" + uuid.uuid4().hex
    new_id = "l_" + uuid.uuid4().hex
    async with migrated_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO ops.ops_log (log_id, at, level, logger, message) VALUES "
                "(:old, now() - interval '15 days', 'WARNING', 'pytest', 'old'), "
                "(:new, now() - interval '13 days', 'WARNING', 'pytest', 'new')"
            ),
            {"old": old_id, "new": new_id},
        )
    purged = await purge_older_than(
        api_runtime_engine, "ops.ops_log", "at", timedelta(days=14), budget_seconds=30
    )
    assert purged >= 1
    async with migrated_engine.connect() as conn:
        remaining = set(
            await conn.scalars(
                text("SELECT log_id FROM ops.ops_log WHERE log_id = ANY(:ids)"),
                {"ids": [old_id, new_id]},
            )
        )
    assert remaining == {new_id}
