"""Map Dagster schedule 생성의 단일 경로 — 공용 ``schedule_factory`` 위에 Map 규칙을 얹는다.

모든 Map schedule은 여기서 만든다. 공용 :func:`kortravelcommon.dagster_schedules.schedule_factory`
가 코드 위치(``MAP_CODE_LOCATION_NAME``)·시간대(KST)를 고정하고, 같은 job의 미종료 run이 있으면
tick을 합친다(``kortravelcommon.dagster.coalescing_schedule`` — 공유 plane에서 다른 앱의 동명 job은
run의 code location으로 거른다). Map이 얹는 것은 두 가지다.

- **기본 상태**: ``schedule_defaults.default_schedule_status(name)`` — 코드가 정본이다. 공용
  factory는 기본 상태를 factory 단위로 받으므로 상태별 factory를 하나씩 둔다.
- **cron override**: ``schedule_overrides.cron_for_schedule(name, default_cron)`` — 운영 UI가
  저장한 cron을 code location 로드 시점에 읽는다.

**합치기 예외**: 공용 합치기는 job 이름 단위다. 여러 schedule이 run_config만 바꿔 같은 job을
돌리면(KNPS dataset별 schedule — 같은 job, 2분 간격, GEO_HEAVY pool에서 차례로 돈다) 앞 dataset
run이 대기·실행 중일 때 뒤 dataset tick이 합쳐져 그 달 적재가 빠진다. 그런 schedule만
``coalesce=False``로 합치기 없이 만든다(공용에 dataset 단위 합치기 키가 생기면 옮긴다).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from kortravelcommon.dagster_schedules import schedule_factory

from dagster import DefaultScheduleStatus, ScheduleDefinition

from .run_scope import MAP_CODE_LOCATION_NAME
from .schedule_defaults import default_schedule_status
from .schedule_overrides import cron_for_schedule

__all__ = ["KST_TIMEZONE", "MAP_SCHEDULE_PROJECT", "map_schedule"]

KST_TIMEZONE: Final[str] = "Asia/Seoul"
"""Map schedule 실행 시간대."""

MAP_SCHEDULE_PROJECT: Final[str] = "map"
"""공용 ``PROJECT_TAG`` 값 — ``JobFactory("map", ...)``와 같다."""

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
    default_cron: str,
    coalesce: bool = True,
    **kwargs: Any,
) -> ScheduleDefinition:
    """Map schedule 1개. cron override·코드 기본 상태·KST·합치기를 한 곳에서 정한다.

    ``coalesce=False``는 같은 job을 run_config만 바꿔 여러 schedule이 돌리는 경우에만 쓴다
    (모듈 docstring). ``kwargs``는 ``ScheduleDefinition``에 그대로 간다(tags·run_config·
    description 등).
    """
    cron_schedule = cron_for_schedule(name, default_cron)
    default_status = default_schedule_status(name)
    if not coalesce:
        return ScheduleDefinition(
            name=name,
            job=job,
            cron_schedule=cron_schedule,
            execution_timezone=KST_TIMEZONE,
            default_status=default_status,
            **kwargs,
        )
    return _FACTORIES[default_status](
        name=name, job=job, cron_schedule=cron_schedule, **kwargs
    )
