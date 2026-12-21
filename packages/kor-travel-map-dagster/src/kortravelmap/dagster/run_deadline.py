"""공통 run 상한에서 후처리 시간을 남기는 대기 마감."""

import contextlib
import time

from kortravelcommon.dagster_deadline import remaining_run_seconds, run_start_or_now

from dagster import MAX_RUNTIME_SECONDS_TAG, OpExecutionContext


def run_deadline(context: OpExecutionContext, default_cap_seconds: int, tail_seconds: int) -> float:
    """run 상한(``dagster/max_runtime``)에서 꼬리를 뺀 monotonic 시각.

    run monitor는 step이 아니라 **run** 시작부터 센다 — step 재시도가 이미 쓴 시간도 뺀다
    (``mois_chunked_load._run_clock_start``와 같은 규칙). 상한은 run의 실제 tag(없으면 기본값)다.
    run 시작을 모르면(조회 실패 포함) 지금부터 센다.
    """
    now = time.time()
    cap = default_cap_seconds
    # run 문맥이 없거나(직접 호출) tag가 틀리면 spec 상한을 쓴다.
    with contextlib.suppress(Exception):
        cap = int(context.run.tags.get(MAX_RUNTIME_SECONDS_TAG, cap))
    try:
        record = context.instance.get_run_record_by_id(context.run_id)
    except Exception:  # noqa: BLE001 — 시작 시각을 모르면 지금부터 센다(적재를 막지 않는다)
        record = None
    elapsed = now - run_start_or_now(getattr(record, "start_time", None), now=now)
    return time.monotonic() + remaining_run_seconds(
        cap, elapsed_seconds=elapsed, reserve_seconds=tail_seconds
    )
