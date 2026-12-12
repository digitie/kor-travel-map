"""``kortravelmap.infra.log_repo`` — Dagster run 실패 운영 로그(T-MCST-FAILURE-ALERT).

옛 ``ops.system_log``·``ops.api_call_log`` surface(T-212c)는 공용 운영 콘솔 저장 레코드로 옮겨
퇴역했다(alembic 477, common ops console §9.2). 쓰기·조회는
:mod:`kortravelmap.infra.ops_log_repo`가 한다. 이 모듈에 남은 것은 PR2(Dagster 브리지)가 지울
:func:`record_dagster_run_failure` 하나다 — 그 사이에도 옛 표를 쓰지 않게 ``ops.ops_log``로 옮겨 두었다.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text

from kortravelmap.infra.ops_log_repo import record_ops_log

if TYPE_CHECKING:
    from collections.abc import Mapping

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "DAGSTER_RUN_CANCELED_EVENT",
    "DAGSTER_RUN_FAILED_EVENT",
    "DAGSTER_RUN_LOGGER",
    "record_dagster_run_failure",
]

#: Dagster job 실패 운영 로그의 event 이름(``logger='kortravelmap.dagster'``).
DAGSTER_RUN_FAILED_EVENT: Final[str] = "dagster.run_failed"
#: 운영자 취소 등으로 끝난 run(``CANCELED``) — 실패와 같은 길로 남긴다.
DAGSTER_RUN_CANCELED_EVENT: Final[str] = "dagster.run_canceled"
#: 이 운영 로그의 logger 이름.
DAGSTER_RUN_LOGGER: Final[str] = "kortravelmap.dagster"

_DAGSTER_RUN_EVENTS: Final[dict[str, str]] = {
    "FAILURE": DAGSTER_RUN_FAILED_EVENT,
    "CANCELED": DAGSTER_RUN_CANCELED_EVENT,
}

#: 같은 run의 행이 이미 있으면(실패·취소 어느 쪽이든) 남기지 않는다 — sensor tick이 다시 돌아도
#: 한 행이다. ``ops_log``의 ``run_id`` 열(477 부분 색인)로 찾는다.
_DAGSTER_RUN_FAILURE_RECORDED_SQL: Final[str] = """
SELECT EXISTS (
    SELECT 1 FROM ops.ops_log
     WHERE run_id = :run_id
       AND logger = 'kortravelmap.dagster'
       AND event IN ('dagster.run_failed', 'dagster.run_canceled')
)
"""


async def record_dagster_run_failure(
    session: AsyncSession,
    *,
    job_name: str,
    run_id: str,
    message: str,
    detail: Mapping[str, Any] | None = None,
    run_status: str = "FAILURE",
) -> bool:
    """Dagster job run 실패(``FAILURE``)·취소(``CANCELED``)를 ``ops.ops_log`` ERROR 한 행으로.

    run당 한 번이다. 이미 그 run의 행이 있으면 ``False``. message는 event 이름으로 시작한다(운영
    로그 화면의 ``q``가 message·event·logger를 찾는다). commit은 호출자 책임 — 쓰기 차단 유지보수
    창에서는 이 쓰기가 실패하고 호출자는 ERROR 로그만 남긴다.
    """
    if not job_name or not run_id:
        raise ValueError("job_name and run_id are required")
    event = _DAGSTER_RUN_EVENTS.get(run_status)
    if event is None:
        raise ValueError(f"run_status must be one of {sorted(_DAGSTER_RUN_EVENTS)}")
    recorded = (
        await session.execute(text(_DAGSTER_RUN_FAILURE_RECORDED_SQL), {"run_id": run_id})
    ).scalar_one()
    if recorded:
        return False
    await record_ops_log(
        session,
        level="ERROR",
        logger=DAGSTER_RUN_LOGGER,
        event=event,
        message=f"{event}: {message}",
        detail={**(detail or {}), "job_name": job_name, "run_id": run_id, "run_status": run_status},
        run_id=run_id,
    )
    return True
