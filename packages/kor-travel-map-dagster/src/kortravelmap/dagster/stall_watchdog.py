"""적재 step이 I/O 없이 멈추면 asyncio task 스택을 경고 로그로 남긴다.

**왜 있는가.** 2026-10-23 MCST 적재 run이 3시간 반 동안 이벤트 0건으로 STARTED에 머물렀다.
step 프로세스는 살아 있었지만 ``/proc/<pid>/io``의 ``rchar``가 1분 동안 한 바이트도 늘지
않았고, geo·DB 소켓에는 대기 중인 요청이 없었으며, main thread는 이벤트 루프의 ``select``에서
쉬고 있었다. 즉 **I/O가 아닌 무언가를 영원히 await**하고 있었다. py-spy는 coroutine 스택을
보여 주지 않고, 진행 로그는 ``python_log_level: WARNING`` 아래라 Dagster에 실리지 않는다 —
그래서 어디서 멈췄는지 알 길이 없었다.

이 watchdog은 **진척 신호**가 ``stall_after_seconds`` 동안 그대로면 모든 task의 스택을 WARNING으로
남긴다. 진척 신호는 둘이다: 파일 I/O 바이트(``/proc/self/io``의 ``rchar + wchar``)와
:mod:`kortravelmap.core.activity` 표시(geo 왕복·상류 요청·DB 문장). ``rchar``/``wchar``는 소켓
``recv``/``send``를 세지 않는다 — 처음 판(#1357)은 파일 I/O만 봐서, 2026-10-23 MCST run이 geo를
수만 번 부르는 동안 15분마다 오탐했다(그 run은 2시간 40분에 성공).

경고는 멈춤 한 번에 한 번(진척이 다시 보이면 재무장), 블록 하나에 최대 3번이다 —
조용한 단계(대용량 파일 파싱 등)의 오탐이 뒤의 진짜 멈춤을 가리지 않고, event log를 덤프로 채우지도
않는다. run을 실패시키거나 취소하지 않는다(진단만). ``/proc/self/io``가 없으면 activity 표시만 본다.

감시 자체는 ``kortravelcommon.stall_watchdog``가 소유한다(2026-12-17 공용화 — 원식이 이 모듈과
:mod:`kortravelmap.core.activity`였다). 이 모듈은 경고 머리말(``적재 step``)을 고정하고, import 시점
(step 프로세스마다 code location을 import하는 자리)에 모든 SQLAlchemy Engine 문장을 진척으로
표시하도록 건다(``track_sqlalchemy_statements``). 표시기는 core와 같은 공용 기본 ``activity``다.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Final

from kortravelcommon.stall_watchdog import (
    DEFAULT_STALL_AFTER_SECONDS,
    process_io_bytes,
    track_sqlalchemy_statements,
)
from kortravelcommon.stall_watchdog import stall_watchdog as _common_stall_watchdog

__all__ = ["DEFAULT_STALL_AFTER_SECONDS", "process_io_bytes", "stall_watchdog"]

_LABEL: Final[str] = "적재 step"
_MAX_WARNINGS: Final[int] = 3

# DB 문장도 진척이다(asyncpg 소켓 I/O는 ``rchar``에 안 잡힌다). 모든 Engine(async engine의 sync 쪽
# 포함)에 한 번 건다 — 여러 번 불러도 한 번만 걸린다.
track_sqlalchemy_statements()


def stall_watchdog(
    log: Any,
    *,
    stall_after_seconds: float = DEFAULT_STALL_AFTER_SECONDS,
    poll_seconds: float = 30.0,
    io_bytes: Callable[[], int | None] = process_io_bytes,
    clock: Callable[[], float] = time.monotonic,
) -> AbstractAsyncContextManager[None]:
    """블록이 도는 동안 진척 정지를 감시한다(``async with``).

    ``log``는 ``warning(msg, *args)``를 가진 logger(보통 ``context.log``).
    None이면 공용 모듈 logger.
    """

    return _common_stall_watchdog(
        log,
        stall_after_seconds=stall_after_seconds,
        poll_seconds=poll_seconds,
        max_warnings=_MAX_WARNINGS,
        io_bytes=io_bytes,
        clock=clock,
        label=_LABEL,
    )
