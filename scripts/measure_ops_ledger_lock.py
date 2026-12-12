#!/usr/bin/env python3
"""운영 이벤트 원장(alembic 475) 잠금 비용 실측 — common ops console 설계 §5.7 P0 측정 항목.

무엇을 재는가.

- 원장 반영 잠금(두 정수 advisory, commit 직전) **보유 시간**·**대기 시간** p50/p99와 이벤트를 내는
  commit의 지연 — 짧은 writer 여럿이 동시에 commit할 때.
- 같은 writer들이 **긴 적재 transaction(REPEATABLE READ·READ COMMITTED)이 열려 있는 동안**
  받는 지연,
  그리고 그 긴 transaction이 statement trigger를 수천 번 부른 뒤 commit할 때의 보유 시간.
- WAL fsync(``pg_stat_io`` wal 행, ``track_wal_io_timing``) — 이벤트 commit 하나당 fsync 수·시간.
- 브리지식 catch-up: 한 transaction에서 dedupe_key가 있는 이벤트 500개 — RC(한 문장 ON CONFLICT)와
  RR(23505 fallback의 행 단위 예외 블록) 경로의 subtransaction 수(``pg_stat_get_backend_subxact``).

어떻게 재는가. 원장 DDL은 고정한 common 생성기(``ledger_upgrade_sql``)를 별도 스키마(기본
``ops_bench``)에 만들고, Map의 transaction당 한 번 emit 함수·topic statement trigger는 alembic 475
본문을 스키마만 바꿔 그대로 쓴다. 원장 잠금 획득 시각은 ``ops_event``의 BEFORE INSERT
statement trigger(반영 함수가 잠금 바로 뒤에 넣는다)가 기록하고, 대기 시작은 writer가
COMMIT 직전에 읽은
``clock_timestamp()``, 해제는 COMMIT 직후 같은 연결의 ``clock_timestamp()``다(왕복 하나만큼
과대 추정).

PostgreSQL 18 superuser DSN이 필요하다(``track_wal_io_timing``을 켠다). 저장소 DB를 쓰지 않는다 —
빈 PG18 컨테이너에 대고 돌린다::

    docker run -d --name ktm-ledger-bench -e POSTGRES_PASSWORD=bench -p 55432:5432 \\
      --memory 512m postgres:18 -c shared_buffers=64MB
    python scripts/measure_ops_ledger_lock.py \\
      --dsn postgresql://postgres:bench@127.0.0.1:55432/postgres --json out.json

결과 해석·기록은 ``docs/reports/ops-ledger-lock-measurement-2026-12-12.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import asyncpg
from kortravelcommon.ops.events import LedgerConfig, ledger_upgrade_sql

_ROOT = Path(__file__).resolve().parents[1]
_MIGRATION = _ROOT / "alembic" / "versions" / "475_ops_event_ledger.py"


def _migration() -> Any:
    spec = importlib.util.spec_from_file_location("_rev475_bench", _MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _pct(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def _summary(values: list[float]) -> dict[str, float]:
    return {
        "n": len(values),
        "p50_ms": round(_pct(values, 0.50), 3),
        "p99_ms": round(_pct(values, 0.99), 3),
        "max_ms": round(max(values), 3) if values else float("nan"),
        "mean_ms": round(statistics.fmean(values), 3) if values else float("nan"),
    }


async def _setup(conn: asyncpg.Connection, schema: str) -> None:
    rev = _migration()
    await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    await conn.execute(f"CREATE SCHEMA {schema}")
    cfg = LedgerConfig(namespace_key=rev.LEDGER_NAMESPACE_KEY + 1, schema=schema)
    for statement in ledger_upgrade_sql(cfg):
        await conn.execute(statement)
    for body in (rev._EMIT_ONCE_SQL, rev._TOPIC_EVENT_SQL):
        await conn.execute(body.replace("ops.", f"{schema}."))
    await conn.execute(
        f"""
        CREATE TABLE {schema}.topic_source (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                                            payload text NOT NULL);
        CREATE TRIGGER trg_topic_source_ops_live_event AFTER INSERT OR UPDATE ON
          {schema}.topic_source FOR EACH STATEMENT
          EXECUTE FUNCTION {schema}.emit_ops_live_topic_event('provider_sync');
        CREATE TABLE {schema}.lock_acquired (txid bigint PRIMARY KEY, at timestamptz NOT NULL);
        CREATE FUNCTION {schema}.record_lock_acquired() RETURNS trigger LANGUAGE plpgsql AS $fn$
        BEGIN
          INSERT INTO {schema}.lock_acquired VALUES (
            pg_current_xact_id()::text::bigint, clock_timestamp()) ON CONFLICT DO NOTHING;
          RETURN NULL;
        END $fn$;
        CREATE TRIGGER trg_ops_event_lock_acquired BEFORE INSERT ON {schema}.ops_event
          FOR EACH STATEMENT EXECUTE FUNCTION {schema}.record_lock_acquired();
        CREATE TABLE {schema}.subxact_probe (txid bigint, subxacts integer, overflowed boolean);
        CREATE FUNCTION {schema}.record_subxacts() RETURNS trigger LANGUAGE plpgsql AS $fn$
        DECLARE v record;
        BEGIN
          -- backend 상태 snapshot은 transaction마다 한 번 찍힌다 — 지워야 지금 값을 본다.
          PERFORM pg_stat_clear_snapshot();
          SELECT * INTO v FROM pg_stat_get_backend_subxact((
            SELECT b FROM pg_stat_get_backend_idset() AS b
            WHERE pg_stat_get_backend_pid(b) = pg_backend_pid()));
          INSERT INTO {schema}.subxact_probe VALUES (
            pg_current_xact_id()::text::bigint, v.subxact_count, v.subxact_overflowed);
          RETURN NULL;
        END $fn$;
        """
    )


async def _set_subxact_probe(conn: asyncpg.Connection, schema: str, *, on: bool) -> None:
    """subtransaction 탐침(행마다 snapshot 지우기·조회·INSERT)은 원장 잠금 **안**에서 돈다.

    보유 시간을 부풀리므로 catch-up 측정 동안만 켠다(적대 리뷰 A-m7).
    """
    await conn.execute(f"DROP TRIGGER IF EXISTS trg_ops_event_subxacts ON {schema}.ops_event")
    if on:
        await conn.execute(
            f"CREATE TRIGGER trg_ops_event_subxacts AFTER INSERT ON {schema}.ops_event "
            f"FOR EACH ROW EXECUTE FUNCTION {schema}.record_subxacts()"
        )


async def _wal_io(conn: asyncpg.Connection) -> dict[str, float]:
    row = await conn.fetchrow(
        "SELECT COALESCE(sum(fsyncs), 0) AS fsyncs, COALESCE(sum(fsync_time), 0) AS fsync_ms "
        "FROM pg_stat_io WHERE object = 'wal'"
    )
    return {"fsyncs": float(row["fsyncs"]), "fsync_ms": float(row["fsync_ms"])}


async def _writer(
    pool: asyncpg.Pool,
    schema: str,
    iterations: int,
    *,
    emit: bool,
    samples: dict[str, list[float]],
    stop: asyncio.Event | None = None,
) -> None:
    for _ in range(iterations):
        if stop is not None and stop.is_set():
            return
        async with pool.acquire() as conn:
            tr = conn.transaction()
            await tr.start()
            txid = await conn.fetchval("SELECT pg_current_xact_id()::text::bigint")
            if emit:
                await conn.execute(f"INSERT INTO {schema}.topic_source (payload) VALUES ('w')")
            else:
                await conn.execute(f"INSERT INTO {schema}.lock_acquired VALUES ($1, now())", txid)
            t0 = await conn.fetchval("SELECT clock_timestamp()")
            started = time.perf_counter()
            await tr.commit()
            samples["commit"].append((time.perf_counter() - started) * 1000)
            t2 = await conn.fetchval("SELECT clock_timestamp()")
            if emit:
                t1 = await conn.fetchval(
                    f"SELECT at FROM {schema}.lock_acquired WHERE txid = $1", txid
                )
                if t1 is not None:
                    samples["wait"].append((t1 - t0).total_seconds() * 1000)
                    samples["hold"].append((t2 - t1).total_seconds() * 1000)


async def _concurrent_writers(
    pool: asyncpg.Pool, schema: str, writers: int, iterations: int, *, emit: bool
) -> dict[str, list[float]]:
    samples: dict[str, list[float]] = {"commit": [], "wait": [], "hold": []}
    await asyncio.gather(
        *(_writer(pool, schema, iterations, emit=emit, samples=samples) for _ in range(writers))
    )
    return samples


async def _long_load(
    dsn: str, schema: str, isolation: str, statements: int, writers: int, iterations: int
) -> dict[str, Any]:
    """긴 적재 transaction이 열린 채 statement trigger를 수천 번 부르는 동안 writer가 commit한다."""
    long_conn = await asyncpg.connect(dsn)
    pool = await asyncpg.create_pool(dsn, min_size=writers, max_size=writers)
    try:
        tr = long_conn.transaction(isolation=isolation)
        await tr.start()
        txid = await long_conn.fetchval("SELECT pg_current_xact_id()::text::bigint")
        started = time.perf_counter()
        for _ in range(statements):
            await long_conn.execute(f"INSERT INTO {schema}.topic_source (payload) VALUES ('l')")
        statement_seconds = time.perf_counter() - started
        pending = await long_conn.fetchval(
            f"SELECT count(*) FROM {schema}.ops_event_pending WHERE txid = $1", txid
        )
        during = await _concurrent_writers(pool, schema, writers, iterations, emit=True)
        t0 = await long_conn.fetchval("SELECT clock_timestamp()")
        commit_started = time.perf_counter()
        await tr.commit()
        commit_ms = (time.perf_counter() - commit_started) * 1000
        t2 = await long_conn.fetchval("SELECT clock_timestamp()")
        t1 = await long_conn.fetchval(
            f"SELECT at FROM {schema}.lock_acquired WHERE txid = $1", txid
        )
        return {
            "isolation": isolation,
            "trigger_statements": statements,
            "statement_phase_s": round(statement_seconds, 2),
            "pending_rows_before_commit": int(pending),
            "writers_during_open": {k: _summary(v) for k, v in during.items()},
            "long_commit_ms": round(commit_ms, 3),
            "long_wait_ms": round((t1 - t0).total_seconds() * 1000, 3) if t1 else None,
            "long_hold_ms": round((t2 - t1).total_seconds() * 1000, 3) if t1 else None,
        }
    finally:
        await pool.close()
        await long_conn.close()


async def _catch_up(dsn: str, schema: str, isolation: str, *, conflicts: int) -> dict[str, Any]:
    """브리지 catch-up: 한 transaction에서 dedupe_key 이벤트 500개."""
    conn = await asyncpg.connect(dsn)
    other = await asyncpg.connect(dsn)
    tag = f"{isolation.replace(' ', '')}-{time.time_ns()}"
    try:
        tr = conn.transaction(isolation=isolation)
        await tr.start()
        txid = await conn.fetchval("SELECT pg_current_xact_id()::text::bigint")
        await conn.fetchval("SELECT 1")  # snapshot 고정(RR)
        if conflicts:
            # 내 snapshot 뒤에 commit된 같은 dedupe_key — RR에서 23505 fallback을 부른다.
            async with other.transaction():
                for i in range(conflicts):
                    await other.execute(
                        f"SELECT {schema}.emit_event('dagster.step', $1, 'k', '{{}}'::jsonb, $1)",
                        f"{tag}:{i}",
                    )
        await conn.executemany(
            f"SELECT {schema}.emit_event('dagster.step', $1, 'k', '{{}}'::jsonb, $1)",
            [(f"{tag}:{i}",) for i in range(500)],
        )
        t0 = await conn.fetchval("SELECT clock_timestamp()")
        started = time.perf_counter()
        await tr.commit()
        commit_ms = (time.perf_counter() - started) * 1000
        t2 = await conn.fetchval("SELECT clock_timestamp()")
        t1 = await conn.fetchval(f"SELECT at FROM {schema}.lock_acquired WHERE txid = $1", txid)
        probe = await conn.fetchrow(
            f"SELECT max(subxacts) AS subxacts, bool_or(overflowed) AS overflowed "
            f"FROM {schema}.subxact_probe WHERE txid = $1",
            txid,
        )
        inserted = await conn.fetchval(
            f"SELECT count(*) FROM {schema}.ops_event WHERE dedupe_key LIKE $1", f"{tag}:%"
        )
        return {
            "isolation": isolation,
            "events": 500,
            "pre_committed_conflicts": conflicts,
            "ledger_rows_for_tag": int(inserted),
            "subxacts_at_insert": probe["subxacts"],
            "subxact_overflowed": probe["overflowed"],
            "commit_ms": round(commit_ms, 3),
            "wait_ms": round((t1 - t0).total_seconds() * 1000, 3) if t1 else None,
            "hold_ms": round((t2 - t1).total_seconds() * 1000, 3) if t1 else None,
        }
    finally:
        await other.close()
        await conn.close()


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--schema", default="ops_bench")
    parser.add_argument("--writers", type=int, default=4)
    parser.add_argument("--iterations", type=int, default=250)
    parser.add_argument("--long-statements", type=int, default=5000)
    parser.add_argument(
        "--rounds",
        type=int,
        default=5,
        help="대조군·이벤트 commit을 번갈아 도는 횟수(순서를 바꿔 가며 — 먼저 도는 쪽의 편향 제거)",
    )
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()

    admin = await asyncpg.connect(args.dsn)
    version = await admin.fetchval("SHOW server_version")
    await admin.execute("ALTER SYSTEM SET track_wal_io_timing = on")
    await admin.execute("SELECT pg_reload_conf()")
    await _setup(admin, args.schema)
    pool = await asyncpg.create_pool(args.dsn, min_size=args.writers, max_size=args.writers)
    result: dict[str, Any] = {"server_version": version, "writers": args.writers}
    control: dict[str, list[float]] = {"commit": [], "wait": [], "hold": []}
    emitting: dict[str, list[float]] = {"commit": [], "wait": [], "hold": []}
    fsyncs = fsync_ms = 0.0
    try:
        for round_index in range(args.rounds):
            order = (False, True) if round_index % 2 == 0 else (True, False)
            for emit in order:
                before = await _wal_io(admin)
                samples = await _concurrent_writers(
                    pool, args.schema, args.writers, args.iterations, emit=emit
                )
                after = await _wal_io(admin)
                target = emitting if emit else control
                for key, values in samples.items():
                    target[key].extend(values)
                if emit:
                    fsyncs += after["fsyncs"] - before["fsyncs"]
                    fsync_ms += after["fsync_ms"] - before["fsync_ms"]
        result["rounds"] = args.rounds
        result["control_no_event_commit"] = _summary(control["commit"])
        commits = len(emitting["commit"])
        result["event_commit"] = {k: _summary(v) for k, v in emitting.items()}
        result["wal_per_event_commit"] = {
            "fsyncs": round(fsyncs / commits, 3),
            "fsync_ms": round(fsync_ms / commits, 4),
        }
    finally:
        await pool.close()
    result["long_load"] = [
        await _long_load(
            args.dsn, args.schema, isolation, args.long_statements, args.writers, args.iterations
        )
        for isolation in ("repeatable_read", "read_committed")
    ]
    await _set_subxact_probe(admin, args.schema, on=True)
    result["catch_up"] = [
        await _catch_up(args.dsn, args.schema, "read_committed", conflicts=0),
        await _catch_up(args.dsn, args.schema, "repeatable_read", conflicts=0),
        await _catch_up(args.dsn, args.schema, "repeatable_read", conflicts=5),
    ]
    await _set_subxact_probe(admin, args.schema, on=False)
    await admin.close()
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
