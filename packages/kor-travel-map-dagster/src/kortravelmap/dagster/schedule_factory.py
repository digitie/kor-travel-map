"""Map Dagster schedule 생성의 단일 경로 — 공용 ``schedule_factory`` 위에 Map 규칙을 얹는다.

모든 Map schedule은 여기서 만든다. 공용 :func:`kortravelcommon.dagster_schedules.schedule_factory`
가 코드 위치(``MAP_CODE_LOCATION_NAME``)·시간대(KST)를 고정하고, 같은 job의 미종료 run이 있으면
tick을 합친다(``kortravelcommon.dagster.coalescing_schedule`` — 공유 plane에서 다른 앱의 동명 job은
run의 code location으로 거른다). Map이 얹는 것은 두 가지다.

- **기본 상태**: ``schedule_defaults.default_schedule_status(name)`` — 코드가 정본이다. 공용
  factory는 기본 상태를 factory 단위로 받으므로 상태별 factory를 하나씩 둔다.
- **주기와 갱신 정책**: ``collection_settings.SCHEDULE_SETTINGS`` — 관리 화면에서 저장한 cron을 code
  location 로드 시점에 읽고, 실행하기 전에 자료의 갱신 정책을 확인한다.

**멈춘 QUEUED 상한**: 합치기는 dequeue되지 않는 QUEUED run 하나가 이후 tick을 영원히 막을 수 있다
(run monitoring은 STARTING·STARTED만 회수한다). 그래서 cron 최소 간격의 세 배(하한 30분)보다 오래
QUEUED인 run만 남았으면 공용 ``queued_stale_after_seconds`` 규칙대로 한 번 더 띄운다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any, Final

from kortravelcommon.cron_period import cron_period
from kortravelcommon.dagster_schedules import schedule_factory
from kortravelmap.core.dagster_collections import DEFAULT_SCHEDULE_CRONS
from kortravelmap.core.feature_operation import EXECUTION_SCOPES_TAG

from dagster import DefaultScheduleStatus, ScheduleDefinition

from .collection_settings import SCHEDULE_SETTINGS, SCHEDULE_TARGETS
from .run_scope import MAP_CODE_LOCATION_NAME
from .schedule_defaults import default_schedule_status

__all__ = [
    "KST_TIMEZONE",
    "MAP_SCHEDULE_PROJECT",
    "QUEUED_STALE_FLOOR_SECONDS",
    "QUEUED_STALE_PERIODS",
    "map_schedule",
    "queued_stale_after_seconds",
]

_LOGGER = logging.getLogger(__name__)

KST_TIMEZONE: Final[str] = "Asia/Seoul"
"""Map schedule 실행 시간대."""

MAP_SCHEDULE_PROJECT: Final[str] = "map"
"""공용 ``PROJECT_TAG`` 값 — ``JobFactory("map", ...)``와 같다."""

QUEUED_STALE_PERIODS: Final[int] = 3
"""QUEUED run을 멈춘 것으로 보는 cron 최소 간격 배수."""

QUEUED_STALE_FLOOR_SECONDS: Final[float] = 1_800.0
"""멈춘 QUEUED 상한의 하한(초) — 짧은 주기 job이 잠깐 줄 선 run을 멈춘 것으로 오인하지 않게."""


def queued_stale_after_seconds(cron_schedule: str) -> float:
    """cron 최소 발화 간격의 ``QUEUED_STALE_PERIODS``배, 하한 ``QUEUED_STALE_FLOOR_SECONDS``."""
    period = cron_period(cron_schedule)
    if period is None:
        # 발화하지 않는 cron 하나가 코드 위치 전체를 막지 않게 하한을 쓴다.
        _LOGGER.warning(
            "cron 간격을 잴 수 없어 멈춘 QUEUED 상한을 하한으로 둡니다: %r", cron_schedule
        )
        return QUEUED_STALE_FLOOR_SECONDS
    return max(QUEUED_STALE_PERIODS * period.min_gap_seconds, QUEUED_STALE_FLOOR_SECONDS)


_FACTORIES: Final[dict[DefaultScheduleStatus, Callable[..., ScheduleDefinition]]] = {
    status: schedule_factory(
        MAP_SCHEDULE_PROJECT,
        MAP_CODE_LOCATION_NAME,
        default_status=status,
        timezone=KST_TIMEZONE,
    )
    for status in DefaultScheduleStatus
}


def map_schedule(
    *,
    name: str,
    job: Any,
    tags: Mapping[str, str],
    **kwargs: Any,
) -> ScheduleDefinition:
    """Map schedule 1개. 주기·코드 기본 상태·KST·합치기·정책 검사를 한 곳에서 정한다.

    기본 주기는 수집 목록(``kortravelmap.core.dagster_collections``)에서 읽는다. 목록에 없는 이름은
    만들 수 없다. ``kwargs``는 ``ScheduleDefinition``에 그대로 간다(run_config·description 등).
    """
    SCHEDULE_TARGETS[name] = (job.name, tags.get(EXECUTION_SCOPES_TAG))
    cron_schedule = SCHEDULE_SETTINGS.cron(name, DEFAULT_SCHEDULE_CRONS[name])
    assert isinstance(cron_schedule, str)  # Map은 일정마다 cron이 하나다.
    return _FACTORIES[default_schedule_status(name)](
        name=name,
        job=job,
        cron_schedule=cron_schedule,
        tags=dict(tags),
        metadata=SCHEDULE_SETTINGS.metadata(name),
        should_execute=SCHEDULE_SETTINGS.should_execute(name),
        queued_stale_after_seconds=queued_stale_after_seconds(cron_schedule),
        **kwargs,
    )
