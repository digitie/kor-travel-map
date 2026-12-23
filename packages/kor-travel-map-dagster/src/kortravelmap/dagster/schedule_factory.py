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

**멈춘 QUEUED 상한**: 합치기는 dequeue되지 않는 QUEUED run 하나가 이후 tick을 영원히 막을 수 있다
(run monitoring은 STARTING·STARTED만 회수한다). 그래서 cron 최소 간격의 세 배(하한 30분)보다 오래
QUEUED인 run만 남았으면 공용 ``queued_stale_after_seconds`` 규칙대로 한 번 더 띄운다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from itertools import islice, pairwise
from typing import Any, Final

from kortravelcommon.dagster_schedules import schedule_factory

from dagster import DefaultScheduleStatus, ScheduleDefinition
from dagster._utils.schedules import cron_string_iterator

from .run_scope import MAP_CODE_LOCATION_NAME
from .schedule_defaults import default_schedule_status
from .schedule_overrides import cron_for_schedule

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

_CRON_PROBE_START: Final[float] = 1_800_000_000.0
"""cron 간격 측정 시작 시각(고정 — 로드마다 같은 값)."""

_CRON_PROBE_FIRES: Final[int] = 64


def queued_stale_after_seconds(cron_schedule: str | Sequence[str]) -> float:
    """cron 최소 발화 간격의 ``QUEUED_STALE_PERIODS``배, 하한 ``QUEUED_STALE_FLOOR_SECONDS``.

    cron이 여럿이면 그중 가장 잦은 것으로 잰다.

    측정은 code location 로드 시점이다. 운영 UI가 저장한 override가 범위 검사만 통과하고 실제로는
    발화하지 않는 cron(예: ``0 0 31 4 *``)이면 측정이 실패한다 — 그 schedule 하나 때문에 location
    전체가 로드되지 않게 하한으로 물러난다(Dagster는 그런 cron도 정의로 받고 발화하지 않을 뿐이다).
    """
    try:
        shortest = min(
            (later - earlier).total_seconds()
            for cron in ([cron_schedule] if isinstance(cron_schedule, str) else cron_schedule)
            for earlier, later in pairwise(
                islice(
                    cron_string_iterator(
                        start_timestamp=_CRON_PROBE_START,
                        cron_string=cron,
                        execution_timezone=KST_TIMEZONE,
                    ),
                    _CRON_PROBE_FIRES,
                )
            )
        )
    except Exception:  # noqa: BLE001 — 측정 실패가 location 로드를 막지 않게(위 docstring)
        _LOGGER.warning(
            "cron 간격을 잴 수 없어 멈춘 QUEUED 상한을 하한으로 둡니다: %r", cron_schedule
        )
        return QUEUED_STALE_FLOOR_SECONDS
    return max(QUEUED_STALE_PERIODS * shortest, QUEUED_STALE_FLOOR_SECONDS)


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
    default_cron: str | Sequence[str],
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
        name=name,
        job=job,
        cron_schedule=cron_schedule,
        queued_stale_after_seconds=queued_stale_after_seconds(cron_schedule),
        **kwargs,
    )
