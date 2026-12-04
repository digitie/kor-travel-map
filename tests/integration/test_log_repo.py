"""``log_repo`` 운영 로그 surface 통합 테스트 (T-212c)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from kortravelmap.infra.log_repo import (
    DAGSTER_RUN_FAILED_EVENT,
    list_api_call_logs,
    list_system_logs,
    record_api_call,
    record_dagster_run_failure,
    record_system_log,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))


async def _set_system_log_created_at(
    session: AsyncSession, *, key: str, created_at: datetime
) -> None:
    await session.execute(
        text(
            """
            UPDATE ops.system_log
            SET created_at = :created_at
            WHERE system_log_id = :key
            """
        ),
        {"key": key, "created_at": created_at},
    )


async def _set_api_call_created_at(
    session: AsyncSession, *, key: str, created_at: datetime
) -> None:
    await session.execute(
        text(
            """
            UPDATE ops.api_call_log
            SET created_at = :created_at
            WHERE api_call_log_id = :key
            """
        ),
        {"key": key, "created_at": created_at},
    )


async def test_record_and_list_system_logs_cursor_and_filters(
    migrated_session: AsyncSession,
) -> None:
    # phase commit을 검증하는 다른 integration test가 의도적으로 남긴 운영 로그와
    # 목록 순서/필터 단언을 분리한다. DELETE는 이 테스트 transaction 종료 시 rollback된다.
    await migrated_session.execute(text("DELETE FROM ops.system_log"))

    old = await record_system_log(
        migrated_session,
        level="info",
        source="offline_upload",
        event="upload_done",
        message="오래된 업로드 완료",
        detail={"count": 1},
        request_id="req-old",
    )
    new = await record_system_log(
        migrated_session,
        level="error",
        source="geocoding",
        event="reverse_fail",
        message="새 역지오코딩 실패",
        detail={"feature_id": "f1"},
    )
    await _set_system_log_created_at(
        migrated_session,
        key=old.system_log_id,
        created_at=datetime(2026, 6, 3, 10, 0, tzinfo=_KST),
    )
    await _set_system_log_created_at(
        migrated_session,
        key=new.system_log_id,
        created_at=datetime(2026, 6, 3, 11, 0, tzinfo=_KST),
    )
    await migrated_session.flush()

    # keyset cursor: page1 = 최신(new), page2 = 오래된(old).
    page1 = await list_system_logs(migrated_session, limit=1)
    assert [row.system_log_id for row in page1.items] == [new.system_log_id]
    assert page1.next_cursor is not None
    assert page1.items[0].detail == {"feature_id": "f1"}

    page2 = await list_system_logs(
        migrated_session, limit=1, cursor=page1.next_cursor
    )
    assert [row.system_log_id for row in page2.items] == [old.system_log_id]

    # level 필터.
    errors = await list_system_logs(migrated_session, level="error")
    assert {row.system_log_id for row in errors.items} == {new.system_log_id}

    # source 필터.
    uploads = await list_system_logs(migrated_session, source="offline_upload")
    assert {row.system_log_id for row in uploads.items} == {old.system_log_id}

    # q: message 부분일치.
    matched = await list_system_logs(migrated_session, q="역지오코딩")
    assert {row.system_log_id for row in matched.items} == {new.system_log_id}


async def test_record_system_log_invalid_level_raises(
    migrated_session: AsyncSession,
) -> None:
    with pytest.raises(ValueError, match="level must be one of"):
        await record_system_log(
            migrated_session,
            level="trace",
            source="admin",
            event="x",
            message="y",
        )


async def test_dagster_run_failure_is_one_error_row_per_run(
    migrated_session: AsyncSession,
) -> None:
    """T-MCST-FAILURE-ALERT — 운영 로그 화면(level·source·q)에 보이고, 같은 run은 한 행이다."""
    detail = {"loss_guard_refused": ["mcst_world_restaurants_csv"]}
    assert await record_dagster_run_failure(
        migrated_session,
        job_name="feature_place_mcst_culture_job",
        run_id="run-alert-1",
        message="MCST job failed: run_id=run-alert-1",
        detail=detail,
    )
    assert not await record_dagster_run_failure(
        migrated_session,
        job_name="feature_place_mcst_culture_job",
        run_id="run-alert-1",
        message="MCST job failed: run_id=run-alert-1 (again)",
    )
    page = await list_system_logs(migrated_session, level="error", source="dagster")
    [row] = [item for item in page.items if item.detail.get("run_id") == "run-alert-1"]
    assert row.event == DAGSTER_RUN_FAILED_EVENT
    assert row.message.startswith(DAGSTER_RUN_FAILED_EVENT)
    assert row.detail["job_name"] == "feature_place_mcst_culture_job"
    assert row.detail["loss_guard_refused"] == ["mcst_world_restaurants_csv"]
    found = await list_system_logs(migrated_session, q=DAGSTER_RUN_FAILED_EVENT)
    assert row.system_log_id in {item.system_log_id for item in found.items}
    assert row.detail["run_status"] == "FAILURE"
    # 취소 run은 다른 event로 — 같은 run이면 실패·취소 어느 쪽이든 한 행이다.
    assert await record_dagster_run_failure(
        migrated_session,
        job_name="feature_place_mcst_culture_job",
        run_id="run-alert-2",
        message="MCST job canceled",
        run_status="CANCELED",
    )
    assert not await record_dagster_run_failure(
        migrated_session,
        job_name="feature_place_mcst_culture_job",
        run_id="run-alert-2",
        message="MCST job failed",
    )
    canceled = await list_system_logs(migrated_session, q="dagster.run_canceled")
    assert [item.detail["run_id"] for item in canceled.items] == ["run-alert-2"]
    with pytest.raises(ValueError, match="run_status"):
        await record_dagster_run_failure(
            migrated_session, job_name="j", run_id="r", message="m", run_status="SUCCESS"
        )


async def test_record_and_list_api_call_logs_cursor_and_min_status(
    migrated_session: AsyncSession,
) -> None:
    ok = await record_api_call(
        migrated_session,
        method="GET",
        path="/ops/metrics",
        status_code=200,
        duration_ms=8,
        request_id="req-ok",
    )
    err = await record_api_call(
        migrated_session,
        method="POST",
        path="/admin/features",
        status_code=500,
        duration_ms=30,
        error_code="INTERNAL_ERROR",
    )
    await _set_api_call_created_at(
        migrated_session,
        key=ok.api_call_log_id,
        created_at=datetime(2026, 6, 3, 10, 0, tzinfo=_KST),
    )
    await _set_api_call_created_at(
        migrated_session,
        key=err.api_call_log_id,
        created_at=datetime(2026, 6, 3, 11, 0, tzinfo=_KST),
    )
    await migrated_session.flush()

    # keyset cursor: page1 = 최신(err), page2 = 오래된(ok).
    page1 = await list_api_call_logs(migrated_session, limit=1)
    assert [row.api_call_log_id for row in page1.items] == [err.api_call_log_id]
    assert page1.next_cursor is not None

    page2 = await list_api_call_logs(
        migrated_session, limit=1, cursor=page1.next_cursor
    )
    assert [row.api_call_log_id for row in page2.items] == [ok.api_call_log_id]

    # min_status 필터: >= 500.
    failures = await list_api_call_logs(migrated_session, min_status=500)
    assert {row.api_call_log_id for row in failures.items} == {err.api_call_log_id}
    assert failures.items[0].error_code == "INTERNAL_ERROR"

    # method + path 필터.
    by_method = await list_api_call_logs(
        migrated_session, method="GET", path="/ops"
    )
    assert {row.api_call_log_id for row in by_method.items} == {ok.api_call_log_id}
