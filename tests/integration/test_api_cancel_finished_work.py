"""이미 끝난 수집 작업의 취소 — 화면이 "이미 끝난 실행입니다."를 보여 줄 답을 준다.

화면을 연 뒤, 또는 취소를 누른 바로 그때 작업이 끝날 수 있다. API와 수집 모두 운영과 같은 DB
계정으로 돌린다.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from kortravelmap.api import dagster_http
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.infra.feature_operation_repo import (
    ensure_dagster_feature_operation,
    reconcile_dagster_feature_run,
)
from tests.integration._membership_seed import (
    SINGLE_MEMBER_OPERATION,
    memberships_for_operation,
)
from tests.integration.test_api_ops_own_records import _ADMIN, _connect
from tests.integration.test_canonical_provider_operations import _delete_committed_feature_tree

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

_CREATED = datetime(2026, 7, 15, 7, tzinfo=UTC)
_WAITING = """
SELECT count(*) FROM pg_stat_activity
WHERE usename = 'ktm_feature_service' AND wait_event_type = 'Lock' AND pid <> :holder
"""


@pytest.fixture
async def client(
    api_runtime_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    def unexpected(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"끝난 작업을 Dagster에 물었다: {request.content!r}")

    dagster = httpx.AsyncClient(transport=httpx.MockTransport(unexpected))
    monkeypatch.setattr(
        dagster_http, "http_client_from_request", lambda _request, _settings: dagster
    )
    async with dagster, _connect(api_runtime_engine) as http:
        yield http


@asynccontextmanager
async def _queued_run(
    dagster_engine: AsyncEngine, admin_engine: AsyncEngine
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """(작업 번호, 끝내기 인자). 시험이 끝나면 남은 행을 지운다."""
    run_id = f"run-cancel-finished-{uuid.uuid4()}"
    async with AsyncSession(admin_engine) as session:
        memberships = await memberships_for_operation(
            session, operation_key=SINGLE_MEMBER_OPERATION
        )
    common: dict[str, Any] = {
        "dagster_run_id": run_id,
        "trigger_kind": "schedule",
        "selected_memberships": memberships,
        "operation_key": SINGLE_MEMBER_OPERATION,
        "engine_created_at": _CREATED,
        "engine_started_at": None,
    }
    async with AsyncSession(dagster_engine) as session, session.begin():
        queued = await ensure_dagster_feature_operation(
            session, observed_status="QUEUED", **common
        )
    root_id = queued.operation.root_job_id
    finish = {
        **common,
        "terminal_status": "CANCELED",
        "engine_finished_at": _CREATED + timedelta(seconds=1),
        "error": {"kind": "test"},
    }
    try:
        yield root_id, finish
    finally:
        async with AsyncSession(admin_engine) as session:
            cancellation_id = await session.scalar(
                text("SELECT cancellation_id FROM ops.import_jobs WHERE job_id = :id"),
                {"id": uuid.UUID(root_id)},
            )
        await _delete_committed_feature_tree(
            admin_engine,
            root_id=root_id,
            cancellation_id=str(cancellation_id) if cancellation_id else None,
        )


async def _cancel_from_console(client: httpx.AsyncClient, job_id: str) -> httpx.Response:
    return await client.post(
        "/v1/ops/actions",
        headers={**_ADMIN, "Idempotency-Key": str(uuid.uuid4())},
        json={
            "action": "request.cancel",
            "target": {"kind": "import_job", "id": job_id},
            "reason": "끝난 작업 취소 시험",
        },
    )


async def test_cancel_after_the_work_finished(
    client: httpx.AsyncClient, dagster_runtime_engine: AsyncEngine, migrated_engine: AsyncEngine
) -> None:
    async with _queued_run(dagster_runtime_engine, migrated_engine) as (job_id, finish):
        async with AsyncSession(dagster_runtime_engine) as session, session.begin():
            await reconcile_dagster_feature_run(session, **finish)
        for _ in range(2):  # 다시 눌러도 같은 답이다
            response = await _cancel_from_console(client, job_id)
            assert response.status_code == 409, response.text
            assert response.json()["code"] == "NOT_RUNNING"
        response = await client.post(
            f"/v1/ops/pipeline/executions/import_job/{job_id}/cancel",
            headers=_ADMIN,
            json={"reason": "끝난 작업 취소 시험"},
        )
        assert response.status_code == 200, response.text
        record = response.json()["data"]
        assert record["status"] == "completed"
        assert {member["result"] for member in record["members"]} == {"already_terminal"}


async def test_cancel_while_the_work_is_finishing(
    client: httpx.AsyncClient, dagster_runtime_engine: AsyncEngine, migrated_engine: AsyncEngine
) -> None:
    async with _queued_run(dagster_runtime_engine, migrated_engine) as (job_id, finish):
        async with AsyncSession(dagster_runtime_engine) as session, session.begin():
            await reconcile_dagster_feature_run(session, **finish)
            holder = await session.scalar(text("SELECT pg_backend_pid()"))
            pressed = asyncio.create_task(_cancel_from_console(client, job_id))
            async with migrated_engine.connect() as probe, asyncio.timeout(10):
                while not await probe.scalar(text(_WAITING), {"holder": holder}):
                    assert not pressed.done(), pressed.result().text
                    await probe.rollback()
                    await asyncio.sleep(0.05)
        response = await pressed
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "NOT_RUNNING"
        async with AsyncSession(migrated_engine) as session:
            status = await session.scalar(
                text("SELECT status FROM ops.import_jobs WHERE job_id = :id"),
                {"id": uuid.UUID(job_id)},
            )
        assert status == "cancelled"  # 수집이 남긴 결과 그대로다
