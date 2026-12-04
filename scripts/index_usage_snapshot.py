#!/usr/bin/env python3
"""``feature`` schema 색인·표 사용 통계 스냅샷 — 읽기 성능 계획 T-READ-07.

색인 정리는 "두 스냅샷 사이에 탐색이 없었다"로 정한다. 이 스크립트가 그 스냅샷 하나를 JSON으로
stdout에 낸다. **읽기 전용이다** — READ ONLY transaction 안에서 통계 view와 catalog만 SELECT하고
ROLLBACK으로 끝낸다(표 본문을 읽지 않는다).

- 색인: ``pg_stat_user_indexes``(``idx_scan``·``idx_tup_read``·``idx_tup_fetch``·
  ``last_idx_scan``), ``pg_statio_user_indexes``, ``pg_relation_size``, ``pg_index``
  (unique·primary), ``pg_get_indexdef``.
- 표: ``pg_stat_user_tables``(``n_tup_upd``·``n_tup_hot_upd``·``n_tup_newpage_upd``·autovacuum),
  ``pg_statio_user_tables``, heap·색인 크기, ``reloptions``(fillfactor·autovacuum),
  all-visible page.
- 창의 유효성: ``pg_postmaster_start_time()``·``pg_stat_database.stats_reset``. PostgreSQL 15+는
  깨끗한 종료에서 누적 통계를 보존하므로 기동 시각이 바뀌어도 counter가 줄지 않았으면(그리고
  ``last_idx_scan``이 기동 전 시각을 지니면) 창은 이어진다. 줄었거나 ``stats_reset``이 바뀌었으면
  창을 버리고 다시 시작한다.

비밀값을 다루지 않는다. DSN은 실행 환경의 ``KOR_TRAVEL_MAP_PG_DSN``에서 읽고 출력하지 않는다 —
운영에서는 Map API 컨테이너 안에서 그 컨테이너의 DSN으로 돈다(``scripts/n150/adjudicate.sh``와
같은 방법)::

    docker exec -i kor-travel-map-api-latest python -I -B - < scripts/index_usage_snapshot.py \\
        > tread07-snap-$(date -u +%Y%m%dT%H%MZ).json

두 스냅샷의 비교 기록은 ``docs/reports/2026-12-04-read07-second-snapshot.md``에 있다.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
from typing import Any

import asyncpg

SCHEMA = "feature"

_META_SQL = """
SELECT now() AS db_now,
       pg_postmaster_start_time() AS postmaster_start,
       version() AS version,
       (SELECT stats_reset FROM pg_stat_database
         WHERE datname = current_database()) AS stats_reset,
       (SELECT array_agg(extname ORDER BY extname) FROM pg_extension) AS extensions,
       pg_database_size(current_database()) AS db_bytes
"""

_INDEXES_SQL = """
SELECT s.schemaname, s.relname, s.indexrelname,
       s.idx_scan, s.idx_tup_read, s.idx_tup_fetch, s.last_idx_scan,
       pg_relation_size(s.indexrelid) AS bytes,
       i.indisunique, i.indisprimary,
       pg_get_indexdef(s.indexrelid) AS indexdef,
       io.idx_blks_read, io.idx_blks_hit
  FROM pg_stat_user_indexes AS s
  JOIN pg_index AS i ON i.indexrelid = s.indexrelid
  JOIN pg_statio_user_indexes AS io ON io.indexrelid = s.indexrelid
 WHERE s.schemaname = $1
 ORDER BY s.relname, s.indexrelname
"""

_TABLES_SQL = """
SELECT t.schemaname, t.relname, t.seq_scan, t.idx_scan,
       t.n_tup_ins, t.n_tup_upd, t.n_tup_hot_upd, t.n_tup_newpage_upd, t.n_tup_del,
       t.n_live_tup, t.n_dead_tup,
       t.last_autovacuum, t.last_autoanalyze, t.last_vacuum, t.last_analyze,
       t.autovacuum_count, t.autoanalyze_count, t.vacuum_count,
       pg_relation_size(t.relid) AS heap_bytes,
       pg_indexes_size(t.relid) AS index_bytes,
       c.reloptions, c.relpages, c.relallvisible,
       io.heap_blks_read, io.heap_blks_hit, io.idx_blks_read, io.idx_blks_hit
  FROM pg_stat_user_tables AS t
  JOIN pg_class AS c ON c.oid = t.relid
  JOIN pg_statio_user_tables AS io ON io.relid = t.relid
 WHERE t.schemaname = $1
 ORDER BY t.relname
"""


def _plain(value: Any) -> Any:
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    return value


def _row(record: asyncpg.Record) -> dict[str, Any]:
    return {key: _plain(value) for key, value in dict(record).items()}


def _dsn() -> str:
    scheme, sep, rest = os.environ["KOR_TRAVEL_MAP_PG_DSN"].partition("://")
    if scheme == "postgresql+asyncpg":
        scheme = "postgresql"
    return scheme + sep + rest


async def snapshot(dsn: str, schema: str = SCHEMA) -> dict[str, Any]:
    """읽기 전용 transaction 하나로 스냅샷을 만든다."""
    connection = await asyncpg.connect(dsn)
    try:
        transaction = connection.transaction(readonly=True)
        await transaction.start()
        try:
            meta = await connection.fetchrow(_META_SQL)
            indexes = await connection.fetch(_INDEXES_SQL, schema)
            tables = await connection.fetch(_TABLES_SQL, schema)
        finally:
            await transaction.rollback()
    finally:
        await connection.close()
    assert meta is not None
    taken_at = datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z")
    return {
        "taken_at": taken_at,
        **_row(meta),
        "indexes": [_row(record) for record in indexes],
        "tables": [_row(record) for record in tables],
    }


def main() -> None:
    print(json.dumps(asyncio.run(snapshot(_dsn())), ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
