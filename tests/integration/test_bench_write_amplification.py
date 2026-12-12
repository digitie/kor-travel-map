"""적재 쓰기 증폭 측정 harness(T-MDB-WAL, PR #1645) — 기본 suite에서는 건너뛴다.

``KTM_BENCH_WRITE_AMP=1``일 때만 돈다. 그때 이 모듈은 테스트 PostgreSQL을 prod와 같은 WAL
설정(``full_page_writes=on``·``wal_compression=lz4``·``shared_buffers=1GB``·
``checkpoint_timeout=900``)으로 띄운다(``_disposable_pg.NONDURABLE_COMMAND`` 교체 — 같은 session의
다른 시험도 그 설정을 받으므로 이 파일만 돌린다).

TourAPI 관광지 bundle ``KTM_BENCH_N``개(기본 8000)를 500개 chunk로 적재하고 cycle(첫 적재·같은
원본 재관측·raw만 바뀐 record·20% 이름 변경·vacuum 뒤 반복)마다 ``CHECKPOINT`` 뒤 WAL 바이트·
시간·HOT을 잰 다음, 읽기 질의를 ``EXPLAIN (ANALYZE, BUFFERS)``로 반복한다. 결과 JSON은
``KTM_BENCH_OUT``(기본 ``/tmp/ktm_bench_write_amp.json``).

전/후 비교는 두 worktree(main, 변경 브랜치)에서 **동시에** 돌린다 — 공유 호스트의 시간 잡음을
맞춘다. 읽기는 ``KTM_BENCH_BARRIER``(공유 디렉터리)·``KTM_BENCH_ME``(실행 이름)로 두 실행이 함께
시작한다. 예::

    KTM_BENCH_WRITE_AMP=1 KTM_TEST_PG_TMPFS_SIZE=14g KTM_BENCH_OUT=/tmp/after.json \
        python -m pytest tests/integration/test_bench_write_amplification.py -q -s --timeout=0
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import tests.integration._disposable_pg as _disposable_pg
from kortravelmap.dto import Address, Coordinate
from kortravelmap.infra import feature_repo
from kortravelmap.providers.visitkorea_attractions import tourapi_attractions_to_bundles

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("KTM_BENCH_WRITE_AMP") != "1",
        reason="측정 harness — KTM_BENCH_WRITE_AMP=1일 때만 돈다",
    ),
]

if os.environ.get("KTM_BENCH_WRITE_AMP") == "1":
    _disposable_pg.NONDURABLE_COMMAND = (
        "postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=on"
        " -c wal_compression=lz4 -c max_wal_size=2GB -c checkpoint_timeout=900"
        " -c shared_buffers=1GB"
    )

N = int(os.environ.get("KTM_BENCH_N", "8000"))
CHUNK = 500
OUT = os.environ.get("KTM_BENCH_OUT", "/tmp/ktm_bench_write_amp.json")
T0 = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
TABLES = (
    "feature_base_field_values",
    "source_entity_heads",
    "source_entities",
    "source_links",
    "source_records",
    "features",
    "feature_places",
    "feature_geocode_stamps",
)


@dataclass(frozen=True)
class _Item:
    content_id: str
    title: str
    content_type_id: str | None = "12"
    addr1: str | None = None
    addr2: str | None = None
    zipcode: str | None = None
    tel: str | None = None
    first_image: str | None = None
    first_image2: str | None = None
    map_x: float | None = None
    map_y: float | None = None
    lcls_systm1: str | None = "VE"
    lcls_systm2: str | None = "VE01"
    lcls_systm3: str | None = "VE010200"
    l_dong_regn_cd: str | None = "11"
    l_dong_signgu_cd: str | None = "110"
    created_time: datetime | None = None
    modified_time: datetime | None = datetime(2026, 3, 2, 1, 0, tzinfo=UTC)
    copyright_division_code: str | None = "Type1"
    overview: str | None = None
    homepage: str | None = None


async def _reverse(coord: Coordinate) -> Address:
    del coord
    return Address(bjd_code="1111010100", sigungu_code="11110", sido_code="11")


def _items() -> list[_Item]:
    out = []
    for i in range(N):
        out.append(
            _Item(
                content_id=f"{100000 + i}",
                title=f"벤치 관광지 {i}",
                addr1=f"서울특별시 종로구 세종대로 {i % 300 + 1}",
                tel=f"02-{1000 + i % 9000}-{i % 10000:04d}",
                first_image=f"http://tong.visitkorea.or.kr/img/{i}.jpg",
                map_x=126.90 + (i % 200) * 0.0008,
                map_y=37.45 + (i // 200 % 200) * 0.0008,
                overview=("벤치 관광지 설명 " * (5 + i % 20)) + str(i),
                homepage=f"https://example.invalid/{i}",
            )
        )
    return out


def _wait_barrier(barrier: str, me: str) -> None:
    """두 실행이 읽기 측정을 같이 시작하게 한다(공유 디렉터리에 이름 파일 둘)."""
    Path(barrier, me).touch()
    while len(os.listdir(barrier)) < 2:
        time.sleep(2)


def _superuser_dsn(pg_container: Any) -> str:
    url = make_url(pg_container.get_connection_url()).set(drivername="postgresql")
    return url.render_as_string(False)


def _stats(conn: psycopg.Connection) -> dict[str, Any]:
    conn.execute("SELECT pg_stat_force_next_flush()")
    rows = conn.execute(
        """
        SELECT relname, n_tup_ins, n_tup_upd, n_tup_hot_upd, n_tup_newpage_upd,
               pg_table_size(relid), pg_indexes_size(relid)
          FROM pg_stat_user_tables WHERE relname = ANY(%s)
        """,
        (list(TABLES),),
    ).fetchall()
    return {
        r[0]: {"ins": r[1], "upd": r[2], "hot": r[3], "newpg": r[4], "heap": r[5], "idx": r[6]}
        for r in rows
    }


def _lsn(conn: psycopg.Connection) -> str:
    return conn.execute("SELECT pg_current_wal_lsn()::text").fetchone()[0]


def _wal_diff(conn: psycopg.Connection, a: str, b: str) -> int:
    return int(conn.execute("SELECT pg_wal_lsn_diff(%s::pg_lsn, %s::pg_lsn)", (b, a)).fetchone()[0])


async def _load(
    maker: async_sessionmaker[AsyncSession], items: list[_Item], fetched: datetime
) -> dict[str, int]:
    bundles = await tourapi_attractions_to_bundles(
        items, fetched_at=fetched, reverse_geocoder=_reverse
    )
    totals: dict[str, int] = {}
    for start in range(0, len(bundles), CHUNK):
        async with maker() as session:
            result = await feature_repo.load_bundles(session, bundles[start : start + CHUNK])
            await session.commit()
        for k, v in result.__dict__.items():
            if isinstance(v, int):
                totals[k] = totals.get(k, 0) + v
    return totals


async def test_write_amplification_bench(migrated_engine: Any, pg_container: Any) -> None:
    maker = async_sessionmaker(migrated_engine, expire_on_commit=False)
    su = psycopg.connect(_superuser_dsn(pg_container), autocommit=True)
    items = _items()
    report: dict[str, Any] = {"N": N, "cycles": [], "settings": {}}
    for name in ("full_page_writes", "wal_compression", "shared_buffers", "fsync"):
        report["settings"][name] = su.execute(f"SHOW {name}").fetchone()[0]

    async def cycle(label: str, cyc_items: list[_Item], fetched: datetime) -> None:
        su.execute("CHECKPOINT")
        before = _stats(su)
        lsn0 = _lsn(su)
        t = time.perf_counter()
        totals = await _load(maker, cyc_items, fetched)
        elapsed = time.perf_counter() - t
        lsn1 = _lsn(su)
        await asyncio.sleep(1.2)
        after = _stats(su)
        delta = {
            rel: {
                k: after[rel][k] - before.get(rel, {}).get(k, 0)
                for k in ("ins", "upd", "hot", "newpg")
            }
            for rel in after
        }
        wal = _wal_diff(su, lsn0, lsn1)
        entry = {
            "label": label,
            "bundles": len(cyc_items),
            "seconds": round(elapsed, 2),
            "ms_per_bundle": round(1000 * elapsed / len(cyc_items), 3),
            "wal_bytes": wal,
            "wal_bytes_per_bundle": round(wal / len(cyc_items)),
            "load": totals,
            "tables": delta,
        }
        report["cycles"].append(entry)
        print(
            json.dumps(
                {k: entry[k] for k in ("label", "seconds", "wal_bytes", "wal_bytes_per_bundle")}
            ),
            flush=True,
        )

    await cycle("C0 initial insert", items, T0)
    await cycle("C1 unchanged reload", items, T0 + timedelta(hours=1))
    await cycle("C2 unchanged reload", items, T0 + timedelta(hours=2))
    # payload hash changes but mapped feature values are identical (raw-only field)
    raw_only = [replace(it, created_time=datetime(2025, 1, 1, tzinfo=UTC)) for it in items]
    await cycle("C3 payload-only change", raw_only, T0 + timedelta(hours=3))
    # 20% real value change (title) on top
    changed = [
        replace(it, title=it.title + " (개칭)") if i % 5 == 0 else it
        for i, it in enumerate(raw_only)
    ]
    await cycle("C4 20% value change", changed, T0 + timedelta(hours=4))
    su.execute("VACUUM (ANALYZE)")
    raw_only2 = [replace(it, created_time=datetime(2025, 2, 1, tzinfo=UTC)) for it in changed]
    await cycle("C5 payload-only after vacuum", raw_only2, T0 + timedelta(hours=5))
    await cycle("C6 unchanged reload", raw_only2, T0 + timedelta(hours=6))

    report["final_tables"] = _stats(su)

    # ---- reads ----
    su.execute("VACUUM (ANALYZE)")
    barrier = os.environ.get("KTM_BENCH_BARRIER")
    if barrier:
        await asyncio.to_thread(_wait_barrier, barrier, os.environ["KTM_BENCH_ME"])
    sample = su.execute(
        """
        SELECT b.feature_id::text, b.source_entity_key, b.provider_dataset_id, h.lineage_key
          FROM feature.feature_base_field_values b
          JOIN provider_sync.source_entity_heads h USING (source_entity_key)
         WHERE b.field_path = 'core.name'
         ORDER BY b.feature_id LIMIT 50
        """
    ).fetchall()
    reads = {
        "base_of_source(fn)": (
            "SELECT * FROM feature.provider_base_fields_of_source(%s::uuid, %s)",
            [(r[0], r[1]) for r in sample],
        ),
        "base by dataset+entity": (
            "SELECT feature_id, count(*), max(observed_at) FROM feature.feature_base_field_values "
            "WHERE provider_dataset_id = %s AND source_entity_key = %s GROUP BY 1",
            [(r[2], r[1]) for r in sample],
        ),
        "base by feature (PK)": (
            "SELECT field_path, value_json FROM feature.feature_base_field_values "
            "WHERE feature_id = %s::uuid",
            [(r[0],) for r in sample],
        ),
        "head by lineage": (
            "SELECT source_entity_key, observed_at FROM provider_sync.source_entity_heads "
            "WHERE lineage_key = %s ORDER BY observed_at DESC, current_source_record_key DESC",
            [(r[3],) for r in sample],
        ),
        "public detail": (
            "SELECT feature_id, name, address FROM feature.public_features "
            "WHERE feature_id = %s::uuid",
            [(r[0],) for r in sample],
        ),
        "bbox list": (
            "SELECT feature_id, name FROM feature.public_features "
            "WHERE coord OPERATOR(x_extension.&&) "
            "x_extension.ST_MakeEnvelope(126.95, 37.48, 126.97, 37.50, 4326) "
            "ORDER BY feature_id LIMIT 200",
            [()] * 20,
        ),
        "current source records export": (
            "SELECT e.source_entity_id, r.raw_data FROM provider_sync.source_entities e "
            "JOIN provider_sync.source_entity_heads h USING (source_entity_key) "
            "JOIN provider_sync.source_records r "
            "ON r.source_record_key = h.current_source_record_key "
            "WHERE e.provider_dataset_id = %s",
            [(sample[0][2],)] * 5,
        ),
    }
    report["reads"] = {}
    for name, (sql, params_list) in reads.items():
        times = []
        bufs = []
        plans = set()
        for _ in range(5):
            for params in params_list:
                plan = su.execute(
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params
                ).fetchone()[0][0]
                times.append(plan["Execution Time"])
                p = plan["Plan"]
                plans.add(p["Node Type"] + ":" + str(p.get("Index Name") or p.get("Relation Name")))
                bufs.append(p.get("Shared Hit Blocks", 0) + p.get("Shared Read Blocks", 0))
        times.sort()
        report["reads"][name] = {
            "n": len(times),
            "p50_ms": round(statistics.median(times), 3),
            "p95_ms": round(times[int(0.95 * (len(times) - 1))], 3),
            "avg_buffers": round(sum(bufs) / len(bufs), 1),
            "top": sorted(plans),
        }
    await asyncio.to_thread(
        Path(OUT).write_text, json.dumps(report, ensure_ascii=False, indent=1), "utf-8"
    )
    print(json.dumps(report["reads"], ensure_ascii=False))
