"""Tier-1 성능 gate (매 PR, CI integration job) — performance.md §8.3, ADR-075 D-12-4.

세 검사를 CI에서 상시 수행한다:

1. **planner-default EXPLAIN smoke**: hot public query(bbox/in-bounds·nearby·search·
   detail·batch·category counts·cluster rollup)를 ``enable_seqscan`` 조작 없이 EXPLAIN해
   ``feature.features`` base-table Seq Scan이 없고 기대 index를 쓰는지 검사한다.
   ``enable_seqscan=off`` crutch는 쓰지 않는다(그건 회귀 감시 전용).
2. **query 수 ≠ batch item 수 가드**: service 5-state batch를 item 50개·100개로 호출해
   발생 SQL statement 수가 item 수에 비례하지 않고 일정(1건)함을 검사한다(N+1 회귀 차단).
3. **response-shape 회귀**: hot query 결과 컬럼 집합을 frozen snapshot과 비교해
   우발적 필드 추가/삭제를 잡는다.

hot query를 늘리려면 ``perf_gate.HOT_QUERIES``에 한 줄 추가한다(§8.3 절차).
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.infra import feature_repo
from tests.integration.perf_gate import (
    HOT_QUERIES,
    assert_no_seq_scan_on,
    assert_uses_index,
    count_sql_statements,
    explain_plan,
    indexes_led_by,
    is_key_lookup,
    query_result_columns,
    seed_hot_query_features,
    seeded_feature_id,
    walk_plan,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = [pytest.mark.integration, pytest.mark.perf_gate]


@pytest.mark.parametrize("hot", HOT_QUERIES, ids=lambda h: h.name)
async def test_tier1_hot_query_planner_default_no_seq_scan(
    migrated_session: AsyncSession,
    hot: object,
) -> None:
    """각 hot query가 planner 기본 설정에서 features Seq Scan 없이 index를 탄다."""

    await seed_hot_query_features(
        migrated_session,
        n=hot.seed_n,  # type: ignore[attr-defined]
    )
    plan = await explain_plan(
        migrated_session,
        hot.sql,  # type: ignore[attr-defined]
        hot.params,  # type: ignore[attr-defined]
        planner_default=True,
        pre_statements=hot.pre_statements,  # type: ignore[attr-defined]
    )
    assert_no_seq_scan_on(plan, *hot.no_seq_scan_on)  # type: ignore[attr-defined]
    assert_uses_index(plan, *hot.expected_indexes)  # type: ignore[attr-defined]


async def test_seed_survives_statistics_of_an_emptied_table(
    migrated_engine: AsyncEngine,
    migrated_session: AsyncSession,
) -> None:
    """되돌린 행만 남아 통계가 "0행"이어도 큰 묶음이 문장 한도 안에 들어간다.

    도중의 ANALYZE는 뺀다. 행마다 도는 트리거의 조회가 스스로 기본 키를 써야 한다(491).
    """

    largest = max(hot.seed_n for hot in HOT_QUERIES)
    tables = ("feature.features", "provider_sync.source_entities", "provider_sync.source_records")
    emptied = False
    # autovacuum이 그 사이에 빈 표를 잘라 내면 준비가 어긋난다. 그때만 다시 만든다.
    for _ in range(3):
        async with AsyncSession(migrated_engine) as session, session.begin():
            await seed_hot_query_features(session, n=largest)
            await session.rollback()
        async with migrated_engine.connect() as connection:
            autocommit = await connection.execution_options(isolation_level="AUTOCOMMIT")
            for table in tables:
                await autocommit.execute(text(f"ANALYZE {table}"))
            emptied = bool(
                await autocommit.scalar(
                    text(
                        "SELECT bool_and(reltuples = 0 AND relpages > 0) FROM pg_class"
                        " WHERE oid = ANY(CAST(:tables AS regclass[]))"
                    ),
                    {"tables": list(tables)},
                )
            )
        if emptied:
            break
    assert emptied, "준비한 상태가 아니다"

    await seed_hot_query_features(migrated_session, n=largest, analyze_steps=False)


async def test_tier1_service_batch_query_count_is_constant(
    migrated_engine: AsyncEngine,
    migrated_session: AsyncSession,
) -> None:
    """service 5-state batch의 SQL 수가 item 수에 비례하지 않는다(N+1 가드)."""

    await seed_hot_query_features(migrated_session)
    # T-VN-39 재키 뒤 seed의 정본 키는 uuid다 — 라벨은 대역으로만 남으므로
    # 요청 id도 seed와 같은 generator에서 만든다(``seed_hot_query_features``의
    # 기본 라벨 ``perf:f:``와 짝).
    ids_50 = [seeded_feature_id("perf:f:", i) for i in range(1, 51)]
    ids_100 = [seeded_feature_id("perf:f:", i) for i in range(1, 101)]

    with count_sql_statements(migrated_engine) as stmts_50:
        rows_50 = await feature_repo.get_service_feature_batch_items(
            migrated_session,
            tuple((feature_id, None) for feature_id in ids_50),
        )
    with count_sql_statements(migrated_engine) as stmts_100:
        rows_100 = await feature_repo.get_service_feature_batch_items(
            migrated_session,
            tuple((feature_id, None) for feature_id in ids_100),
        )

    # item 2배에도 query 수가 그대로여야 한다(단일 unnest + set-based classifier).
    assert len(stmts_50) == 1, stmts_50
    assert len(stmts_100) == len(stmts_50), (len(stmts_50), len(stmts_100))
    assert len(rows_50) == 50
    assert len(rows_100) == 100


# hot query 결과 컬럼 frozen snapshot (response-shape 회귀). 값 변경은 의도적
# 계약 변경일 때만 이 dict를 갱신한다.
#
# T-VN-34C(0097) — 공개 detail에서 ``status``/``deleted_at``이 빠진 것은 의도적
# 계약 변경이다. 두 컬럼은 3축으로 이름이 바뀐 게 아니라 **공개 표면에서 사라졌다**:
# 공개 가시성은 이제 ``feature.public_features`` 뷰의 술어(active/published/valid)가
# 전부 결정하므로, 뷰를 통과해 나온 행은 축 값이 이미 그 하나뿐이라 실을 정보가 없다.
# 3축 컬럼을 노출하는 쪽은 비공개(admin/감사) row shape이고, 공개 응답에 되살리면
# 클라이언트가 뷰 밖에서 가시성을 다시 판정할 여지를 만든다. 그래서 자리를 옮기지
# 않고 뺀다.
_FROZEN_SHAPES: dict[str, tuple[str, ...]] = {
    "public detail (PK)": (
        "address",
        "area_square_meters",
        "category",
        "coord_5179_srid",
        "coord_precision_digits",
        "created_at",
        "detail",
        "feature_id",
        # T-VN-32B — UUID 정본 병행 노출(additive, 의도적 계약 변경).
        "feature_uuid",
        "kind",
        "lat",
        "legal_dong_code",
        "lon",
        "marker_color",
        "marker_icon",
        "name",
        "parent_feature_id",
        "raw_refs",
        "row_revision",
        "sibling_group_id",
        "sido_code",
        "sigungu_code",
        "updated_at",
        "urls",
    ),
    "service feature batch 5-state (200)": (
        "address",
        "category",
        "feature_id",
        # T-VN-32B — UUID 정본 병행 노출(additive, 의도적 계약 변경).
        "feature_uuid",
        "kind",
        "lat",
        "lon",
        "marker_color",
        "marker_icon",
        "name",
        "row_revision",
        "state",
    ),
    "category counts (GROUP BY)": ("category", "n"),
}


@pytest.mark.parametrize("query_name", sorted(_FROZEN_SHAPES))
async def test_tier1_hot_response_shape_is_frozen(
    migrated_session: AsyncSession,
    query_name: str,
) -> None:
    """hot query 결과 컬럼이 frozen snapshot과 일치한다(우발적 필드 변경 차단)."""

    await seed_hot_query_features(migrated_session)
    hot = next(h for h in HOT_QUERIES if h.name == query_name)
    columns = await query_result_columns(migrated_session, hot.sql, hot.params)
    assert columns == _FROZEN_SHAPES[query_name], (
        f"{query_name} response shape drifted: {columns} != "
        f"{_FROZEN_SHAPES[query_name]}. 의도적 계약 변경이면 _FROZEN_SHAPES를 갱신."
    )


_BY_KEY = "feature_id = CAST(:feature_id AS uuid)"
_BY_OTHER_KEY = (
    "coord_5179 && ST_MakeEnvelope(0, 0, 1, 1, 5179) "
    "AND CAST(feature_id AS text) = CAST(:feature_id AS text)"
)


@pytest.mark.parametrize(
    ("disabled", "where", "node_type", "expected"),
    [
        (("bitmapscan", "seqscan"), _BY_KEY, "Index Scan", True),
        (("indexscan", "indexonlyscan", "seqscan"), _BY_KEY, "Bitmap Heap Scan", True),
        (("indexscan", "indexonlyscan", "bitmapscan"), _BY_KEY, "Seq Scan", False),
        (("indexscan", "indexonlyscan", "seqscan"), _BY_OTHER_KEY, "Bitmap Heap Scan", False),
    ],
    ids=["index", "bitmap", "seq-scan", "other-key"],
)
async def test_key_lookup_judgement_matches_real_plans(
    migrated_session: AsyncSession,
    disabled: tuple[str, ...],
    where: str,
    node_type: str,
    expected: bool,
) -> None:
    """같은 조회를 실제 PostgreSQL이 여러 방식으로 실행하게 해 ``is_key_lookup``을 확인한다."""

    await seed_hot_query_features(migrated_session)
    plan = await explain_plan(
        migrated_session,
        f"SELECT * FROM feature.features WHERE {where}",
        {"feature_id": str(uuid4())},
        pre_statements=[f"SET LOCAL enable_{name} = off" for name in disabled],
    )
    (scan,) = [node for node in walk_plan(plan) if node.get("Relation Name") == "features"]
    assert scan["Node Type"] == node_type, plan
    keys = await indexes_led_by(migrated_session, "feature_id", "feature.features")
    assert "pk_features" in keys
    assert is_key_lookup(scan, "feature_id", keys) is expected, plan


@pytest.mark.parametrize("disabled", ["bitmapscan", "indexscan"])
async def test_trailing_index_column_is_not_a_key_lookup(
    migrated_session: AsyncSession, disabled: str
) -> None:
    """``feature_id``가 뒤쪽 열인 색인도 ``Index Cond``에 나오지만 키 조회가 아니다."""

    for statement in (
        "CREATE TEMP TABLE key_probe (kind text, feature_id uuid, name text) ON COMMIT DROP",
        "CREATE INDEX key_probe_trailing ON key_probe (kind, feature_id)",
        "INSERT INTO key_probe SELECT (g % 5)::text, gen_random_uuid(), 'x' "
        "FROM generate_series(1, 2000) AS g",
        "ANALYZE key_probe",
        "SET LOCAL enable_seqscan = off",
        f"SET LOCAL enable_{disabled} = off",
    ):
        await migrated_session.execute(text(statement))
    lookup = "SELECT * FROM key_probe WHERE " + _BY_KEY
    plan = await explain_plan(migrated_session, lookup, {"feature_id": str(uuid4())})
    keys = await indexes_led_by(migrated_session, "feature_id", "key_probe")
    assert keys == frozenset()
    (index_scan,) = [node for node in walk_plan(plan) if node.get("Index Name")]
    assert index_scan["Index Name"] == "key_probe_trailing"
    assert "feature_id = " in index_scan["Index Cond"], plan
    assert not is_key_lookup(plan, "feature_id", keys), plan
