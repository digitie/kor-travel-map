"""관리 목록 네 곳(중복 검토, 정합성 문제·신고, 수집 작업)의 ``sort``/``order``.

칸과 방향마다 (1) 차례가 규칙과 같고 (2) 작은 쪽으로 끝까지 넘긴 결과가 한 번에 읽은 결과와
같은지 본다.
같은 값과 빈 값이 쪽 경계에 오도록 자료를 넣는다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
from geoalchemy2 import WKTElement
from sqlalchemy import text

from kortravelmap.infra.admin_feature_repo import _DEDUP_REVIEW_SORTS, list_dedup_reviews
from kortravelmap.infra.models import FeatureRow
from kortravelmap.infra.ops_repo import (
    _CONSISTENCY_SORTS,
    _INTEGRITY_ISSUE_SORTS,
    list_ops_consistency_reports,
    list_ops_integrity_issues,
)
from kortravelmap.infra.pipeline_repo import _EXECUTION_SORTS, list_pipeline_executions

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_T0 = datetime(2026, 7, 1, 10, 0, 0, 123456, tzinfo=UTC)
_SEVERITY = ("info", "warning", "error", "critical")
_SEVERITY_MAX = ("OK", "WARN", "ERROR")


async def _all_pages(
    read: Callable[..., Awaitable[Any]], *, sort: str, order: str, size: int
) -> list[Any]:
    items: list[Any] = []
    cursor: str | None = None
    for _ in range(100):
        page = await read(sort=sort, order=order, size=size, cursor=cursor)
        assert len(page.items) <= size
        if page.next_cursor is not None:
            # 같은 cursor로 다시 읽어도 같은 쪽이다.
            again = await read(sort=sort, order=order, size=size, cursor=cursor)
            assert again == page
        items.extend(page.items)
        cursor = page.next_cursor
        if cursor is None:
            return items
    raise AssertionError("pagination did not finish")


def _expected(items: list[Any], key: Callable[[Any], Any], id_key: str, order: str) -> list[str]:
    reverse = order == "desc"
    filled = [item for item in items if key(item) is not None]
    empty = [item for item in items if key(item) is None]
    ordered = sorted(
        filled, key=lambda item: (key(item), UUID(getattr(item, id_key))), reverse=reverse
    ) + sorted(empty, key=lambda item: UUID(getattr(item, id_key)), reverse=reverse)
    return [getattr(item, id_key) for item in ordered]


async def _check(
    read: Callable[..., Awaitable[Any]],
    *,
    keys: dict[str, Callable[[Any], Any]],
    columns: Any,
    id_key: str,
    count: int,
) -> None:
    assert set(keys) == set(columns)
    base = list((await read(sort=None, order=None, size=200, cursor=None)).items)
    assert len(base) == count
    for sort, key in keys.items():
        assert len({key(item) for item in base}) < count, f"{sort}: 같은 값이 없다"
        for order in ("asc", "desc"):
            whole = (await read(sort=sort, order=order, size=200, cursor=None)).items
            assert [getattr(item, id_key) for item in whole] == _expected(
                base, key, id_key, order
            ), (sort, order)
            assert await _all_pages(read, sort=sort, order=order, size=2) == list(whole)
        default = await read(sort=sort, order=None, size=200, cursor=None)
        explicit = await read(
            sort=sort, order=columns[sort].default_order, size=200, cursor=None
        )
        assert default == explicit
    first, second = list(keys)[:2]
    cursor = (await read(sort=first, order="asc", size=2, cursor=None)).next_cursor
    assert cursor is not None
    for sort, order in ((second, "asc"), (first, "desc")):
        with pytest.raises(ValueError, match="does not match"):
            await read(sort=sort, order=order, size=2, cursor=cursor)
    with pytest.raises(ValueError, match="cursor"):
        await read(sort=None, order=None, size=2, cursor=cursor)
    default_cursor = (await read(sort=None, order=None, size=2, cursor=None)).next_cursor
    with pytest.raises(ValueError, match="cursor"):
        await read(sort=first, order="asc", size=2, cursor=default_cursor)
    with pytest.raises(ValueError, match="sort must be one of"):
        await read(sort="payload", order="asc", size=2, cursor=None)
    with pytest.raises(ValueError, match="order requires sort"):
        await read(sort=None, order="asc", size=2, cursor=None)


async def test_consistency_reports(migrated_session: AsyncSession) -> None:
    session = migrated_session
    for index in range(9):
        await session.execute(
            text(
                "INSERT INTO ops.feature_consistency_reports "
                "(batch_id, started_at, finished_at, severity_max, cases, summary) VALUES "
                "(gen_random_uuid(), :started, :finished, :severity, "
                " (SELECT COALESCE(jsonb_agg('{}'::jsonb), '[]') FROM generate_series(1, :cases)), "
                " '{}')"
            ),
            {
                "started": _T0 + timedelta(microseconds=index // 2),
                "finished": None if index % 3 == 0 else _T0 + timedelta(minutes=index % 4),
                "severity": _SEVERITY_MAX[index % 3],
                "cases": index % 3,
            },
        )

    async def read(*, sort: Any, order: Any, size: int, cursor: str | None) -> Any:
        return await list_ops_consistency_reports(
            session, limit=size, cursor=cursor, sort=sort, order=order
        )

    await _check(
        read,
        keys={
            "started_at": lambda r: r.started_at,
            "finished_at": lambda r: r.finished_at,
            "severity_max": lambda r: _SEVERITY_MAX.index(r.severity_max),
            "case_count": lambda r: len(r.cases),
        },
        columns=_CONSISTENCY_SORTS,
        id_key="report_id",
        count=9,
    )


async def test_integrity_issues(migrated_session: AsyncSession) -> None:
    session = migrated_session
    for index in range(10):
        await session.execute(
            text(
                "INSERT INTO ops.data_integrity_violations "
                "(violation_type, severity, message, status, detected_at, last_seen_at) "
                "VALUES (:type, :severity, '정렬 검증', :status, :detected, :detected)"
            ),
            {
                # 언어별 정렬에서는 밑줄과 대문자의 자리가 달라진다. 코드값 순이어야 한다.
                "type": ("a_b", "aB", "ab", "a_b")[index % 4],
                "severity": _SEVERITY[index % 4],
                "status": ("open", "acknowledged", "resolved")[index % 3],
                "detected": _T0 + timedelta(microseconds=index // 3),
            },
        )

    async def read(*, sort: Any, order: Any, size: int, cursor: str | None) -> Any:
        return await list_ops_integrity_issues(
            session, status=None, limit=size, cursor=cursor, sort=sort, order=order
        )

    await _check(
        read,
        keys={
            "detected_at": lambda r: r.detected_at,
            "severity": lambda r: _SEVERITY.index(r.severity),
            "status": lambda r: r.status,
            "violation_type": lambda r: r.violation_type,
        },
        columns=_INTEGRITY_ISSUE_SORTS,
        id_key="issue_id",
        count=10,
    )
    page = await list_ops_integrity_issues(session, status="open", limit=2, sort="severity")
    with pytest.raises(ValueError, match="does not match"):
        await list_ops_integrity_issues(
            session, status=None, limit=2, sort="severity", cursor=page.next_cursor
        )


async def test_dedup_reviews(migrated_session: AsyncSession) -> None:
    session = migrated_session
    ids = [str(UUID(int=(0xA0 << 120) + index)) for index in range(8)]
    for index, feature_id in enumerate(ids):
        lon = 127.0 + (index // 2) * 0.01
        session.add(
            FeatureRow(
                feature_id=feature_id,
                kind="place",
                name=("Zoo", "apple", "가람", "zoo")[index % 4],
                category="01070300",
                coord=None if index == 7 else WKTElement(f"POINT({lon} 37.5)", srid=4326),
            )
        )
    await session.flush()
    pairs = [(a, b) for a in range(8) for b in range(a + 1, 8)][:20]
    for index, (a, b) in enumerate(pairs):
        await session.execute(
            text(
                "INSERT INTO ops.dedup_review_queue (feature_id_a, feature_id_b, total_score, "
                "name_score, spatial_score, category_score, status, created_at) VALUES "
                "(CAST(:a AS uuid), CAST(:b AS uuid), :score, 50, 50, 50, :status, :at)"
            ),
            {
                "a": ids[a],
                "b": ids[b],
                "score": 70 + index % 5,
                "status": ("pending", "accepted", "ignored")[index % 3],
                "at": _T0 + timedelta(microseconds=index // 4),
            },
        )

    async def read(*, sort: Any, order: Any, size: int, cursor: str | None) -> Any:
        return await list_dedup_reviews(
            session, statuses=None, page_size=size, cursor=cursor, sort=sort, order=order
        )

    # 이름의 비교 규칙은 DB의 언어 설정이 정한다. 기대 순서도 DB에서 얻는다.
    names = {"zoo", "apple", "가람"}
    rank = {
        name: index
        for index, name in enumerate(
            (
                await session.execute(
                    text("SELECT n FROM unnest(CAST(:n AS text[])) AS t(n) ORDER BY n"),
                    {"n": sorted(names)},
                )
            ).scalars()
        )
    }
    await _check(
        read,
        keys={
            "total_score": lambda r: r.total_score,
            "distance_m": lambda r: r.distance_m,
            "status": lambda r: r.status,
            "feature_a_name": lambda r: rank[r.feature_a.name.lower()],
            "feature_b_name": lambda r: rank[r.feature_b.name.lower()],
            "created_at": lambda r: r.created_at,
        },
        columns=_DEDUP_REVIEW_SORTS,
        id_key="review_id",
        count=20,
    )


async def test_pipeline_executions(migrated_session: AsyncSession) -> None:
    session = migrated_session
    for index in range(10):
        done = index % 3 == 0
        await session.execute(
            text(
                "INSERT INTO ops.import_jobs "
                "(kind, payload, status, progress, current_stage, created_at, started_at, "
                " finished_at) VALUES "
                "('import', '{}', :status, :progress, :stage, :created, :started, :finished)"
            ),
            {
                "status": "done" if done else "queued",
                "progress": 100 if done else index % 2 * 40,
                "stage": (None, "load_b", "loadB")[index % 3],
                "created": _T0 + timedelta(microseconds=index // 3),
                "started": _T0 + timedelta(seconds=1) if done else None,
                "finished": _T0 + timedelta(minutes=index // 6) if done else None,
            },
        )

    async def read(*, sort: Any, order: Any, size: int, cursor: str | None) -> Any:
        return await list_pipeline_executions(
            session, kind="import_job", limit=size, cursor=cursor, sort=sort, order=order
        )

    await _check(
        read,
        keys={
            "created_at": lambda r: r.created_at,
            "finished_at": lambda r: r.finished_at,
            "status": lambda r: r.status,
            "progress": lambda r: r.progress,
            "current_stage": lambda r: r.current_stage,
        },
        columns=_EXECUTION_SORTS,
        id_key="id",
        count=10,
    )
