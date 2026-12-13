"""weather 현재·예보·세 구간 요약을 Valkey에 세대 단위로 교체하는 job (ADR-114 2단계).

데이터셋마다 job 하나·schedule 하나다(여섯). op는 kor-travel-weather의 Map용 export(W1·W2·W3)를
끝까지 받고, ``providers.kor_travel_weather_state``로 위치 단위 값을 만들고,
``infra.valkey_state.ValkeyStateStore.swap``으로 새 세대를 쓴 뒤 포인터를 원자적으로 바꾼다. 교체
순서·거부 기준·잠금은 1단계(``transport_state``)와 같은 store가 맡는다 — ADR-114 "구현 설계 — 1단계"
D3·D4와 "2단계" W3·W4가 정본이다.

- **PG를 읽지도 쓰지도 않는다.** Map의 weather feature 적재는 ADR-105가 지웠고 그대로다 — 이 job은
  ``kor_travel_map_client``를 요구하지 않고 weather 값을 PG에 쓰는 core 경로를 부르지 않는다.
- geo를 부르지 않는다. 법정동 코드는 weather W1 값을 그대로 쓴다(결정 6).
- schedule은 **기본 RUNNING**이다(``schedule_defaults``, 2026-12-04 — weather W1~W5 배포와 Map
  code-server의 weather 주소·토큰이 prod에서 갖춰졌다). 갖추지 않은 환경에서는 stop한다. 첫 교체
  전에는 REST가 503이다.
- 503은 먼저 **그 페이지만** 같은 cursor로 유한 재시도한다(``Retry-After``를 따르고, 대기와 가장 긴
  요청이 run 상한 안에 들 때만, 한 순회 대기 합 180초·run 재시도 예산 안에서, 간격은 ±20% 흔든다).
  weather의 ``EXPORT_TEMPORARILY_UNAVAILABLE``(읽기 경합)과, 그 구분이 없던 이전 weather의
  ``EXPORT_NOT_READY``가 대상이다. 처음부터 다시 읽는 step 재시도는 하지 않는다 — 2026-11-23 감사
  때 current는 23페이지를 다 받은 뒤 경합 503이 나면 step 재시도가 1페이지부터 다시 읽다 run 상한
  480초에 걸렸다(상한 초과 97건).
- 실패 분류(2026-11-24 개정, ``upstream_signal``이 정본): 503·410 재시도 소진·HTTP 재시도를 다 쓴
  5xx·무응답·읽기 자리를 못 잡음·run 상한 안에 순회를 끝낼 수 없음 같은 **상류 미준비**는 step
  재시도 없이 이번 tick을 건너뛴다(세대 유지). 200 + ``stale``은 그대로 교체한다. 교체 거부도 세대를
  지키고 건너뛴다. 어느 결과든 서비스 세대의 원천 나이가 데이터셋 stale 기준(``max_age``)을 넘으면
  run은 재시도 없이 실패한다. 401·404·계약 위반·JSON 아님·동시 교체·Valkey OOM·미설정은 step 재시도
  없이 실패한다. Valkey 연결 실패만 step을 다시 돈다(op가 직접 요청 — ``RetryPolicy``를 쓰지
  않는다).
- **원천 읽기는 weather 전체에서 한 번에 하나다**(Valkey 공용 자리 :data:`WEATHER_EXPORT_LEASE`).
  일곱 데이터셋이 같은 odroid export를 읽어 겹치면 읽기 경합 503이 났다 — 발화 시각도 벌렸다
  (``WEATHER_STATE_SPECS`` 위 주석).
- 다른 적재가 같은 데이터셋을 잡고 있으면(잠금) 이번 run은 아무것도 하지 않고 성공으로 끝난다.
- **예보(W3)는 증분이다(ADR-122).** 지금 세대 meta의 cursor(직전 ``next_since``)로 ``since``를
  보내 바뀐 묶음만 받고, 지금 세대에 병합한 새 세대를 같은 CAS 교체로 올린다(그 세대가 아직
  current일 때만). cursor가 없거나·전량 주기가 됐거나·운영자가 요청했거나·증분을 믿을 수 없으면
  (422·cursor 역행·계약 위반·기준 세대 불일치) 같은 run에서 전량을 받는다. 거부 기준(D4)은 전량에만
  건다.
"""

# ``from __future__ import annotations``를 쓰지 않는다 — Dagster가 op의 ``context`` 주석을
# 실제 타입으로 검사한다(transport_state.py와 같다).
import asyncio
import contextlib
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Final, TypeVar

import httpx
from kortravelcommon.dagster_runtime import single_process_job
from kortravelmap.dto.weather_state import WeatherForecastState
from kortravelmap.infra.outbound_http import WEATHER_CALL_TARGET, outbound_async_client
from kortravelmap.infra.valkey_state import (
    GenerationMeta,
    ShrinkGuard,
    StateItem,
    StateNotLoaded,
    StateStoreError,
    StateSwapRefused,
    ValkeyStateStore,
    make_valkey_client,
)
from kortravelmap.providers.kor_travel_weather import (
    EXPORT_PATH_CURRENT,
    EXPORT_PATH_DAILY_SUMMARIES,
    EXPORT_PATH_FORECASTS,
    EXPORT_PATH_LOCATIONS,
    WeatherExportContractError,
    WeatherExportCurrentValue,
    WeatherExportDailySummary,
    WeatherExportFailure,
    WeatherExportForecastGroup,
    WeatherExportLocation,
    WeatherExportMalformed,
    WeatherExportMissing,
    WeatherExportNotReady,
    WeatherExportPage,
    WeatherExportSnapshotExpired,
    WeatherExportUnauthorized,
    parse_current_page,
    parse_daily_summary_page,
    parse_forecast_page,
    parse_location_page,
)
from kortravelmap.providers.kor_travel_weather_state import (
    DATASET_CURRENT,
    DATASET_FORECAST_EXTERNAL,
    DATASET_FORECAST_MID,
    DATASET_FORECAST_SHORT,
    DATASET_FORECAST_ULTRA_SHORT,
    DATASET_LOCATIONS,
    CurrentGrouper,
    DailySummaryGrouper,
    ForecastDeltaRefused,
    ForecastGrouper,
    ForecastMerge,
    WeatherStateDataset,
    earliest_or_none,
    forecast_membership_digest,
    location_state_items,
    merge_forecast_delta,
)
from kortravelmap.settings import KorTravelMapSettings
from pydantic import BaseModel, ValidationError

from dagster import (
    MAX_RUNTIME_SECONDS_TAG,
    Failure,
    Field,
    JobDefinition,
    OpExecutionContext,
    ScheduleDefinition,
    op,
)

from . import upstream_retry
from .run_priority import run_priority_tags
from .schedule_defaults import default_schedule_status
from .schedule_overrides import cron_for_schedule
from .schedules import KST_TIMEZONE
from .upstream_requests import (
    UPSTREAM_REQUESTS_METADATA_KEY,
    counting_upstream_requests,
    note_upstream_request,
    observed_upstream_requests,
)
from .upstream_retry import sharing_run_retry_budget
from .upstream_signal import (
    AGE_BASIS_LOADED,
    UPSTREAM_NOT_READY,
    UPSTREAM_OK,
    UPSTREAM_STALE,
    jittered,
    raise_if_stale,
    refused,
    report_upstream_signal,
    retry_state_store_outage,
    run_deadline,
    upstream_not_ready_kind,
    upstream_signal,
)

__all__ = [
    "WEATHER_STATE_JOBS",
    "WEATHER_STATE_JOB_TAGS",
    "WEATHER_STATE_SCHEDULES",
    "WEATHER_STATE_SPECS",
    "ForecastServedHealth",
    "ForecastSyncPlan",
    "WeatherCollected",
    "WeatherExportNotConfigured",
    "WeatherFetch",
    "WeatherStateJobSpec",
    "fetch_weather_current",
    "fetch_weather_daily_summaries",
    "fetch_weather_forecasts",
    "fetch_weather_locations",
    "forecast_served_health",
    "forecast_sync_plan",
    "load_weather_state",
    "weather_http_timeout",
    "weather_lock_ttl_seconds",
]

_LOGGER = logging.getLogger(__name__)

WEATHER_STATE_JOB_TAGS: Final[dict[str, str]] = {
    "kor_travel_map.job_scope": "state",
    "kor_travel_map.job_kind": "weather_state",
    "kor_travel_map.timezone": KST_TIMEZONE,
}
"""상태 적재 job 공통 tag. feature operation이 아니므로 ``operation_key``를 달지 않는다."""


# -- weather export HTTP ----------------------------------------------------------


class WeatherExportNotConfigured(WeatherExportFailure):
    """weather 주소·토큰이 없다. 설정을 넣어야 풀린다."""

    failure_kind = "weather_not_configured"


def _weather_connection(settings: KorTravelMapSettings) -> tuple[str, dict[str, str]]:
    """base URL과 인증 header. 빈 문자열도 미설정으로 본다(compose ``${X:-}``)."""
    base_url = (settings.kor_travel_weather_base_url or "").strip()
    token = settings.kor_travel_weather_service_token
    secret = token.get_secret_value().strip() if token is not None else ""
    if not base_url:
        raise WeatherExportNotConfigured(
            "weather 상태 적재에는 KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_BASE_URL이 필요하다."
        )
    if not secret:
        raise WeatherExportNotConfigured(
            "weather 상태 적재에는 KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_SERVICE_TOKEN"
            "(weather KOR_TRAVEL_WEATHER_ADMIN_TOKEN과 같은 값)이 필요하다."
        )
    return base_url.rstrip("/"), {settings.kor_travel_weather_auth_header: secret}


def weather_http_timeout(settings: KorTravelMapSettings) -> httpx.Timeout:
    """weather client의 ``httpx.Timeout`` — read는 넉넉히(페이지 최대 4 MiB), 연결 수립은 짧게.

    weather는 다른 호스트(odroid)에 있어 꺼지면 무응답이다(ADR-110 결정 3과 같은 이유).
    ``tests/lint/test_geo_transport_clients_use_timeout_factory.py``가 생성 지점마다 강제한다.
    """
    return httpx.Timeout(
        settings.kor_travel_weather_timeout_seconds,
        connect=settings.kor_travel_weather_connect_timeout_seconds,
    )


_WEATHER_MAX_PAGES: Final[int] = 2_000
"""페이지 루프 상한. 넘으면 cursor 계약이 깨진 것이다(같은 cursor 반복은 즉시 잡는다)."""

_WEATHER_RETRY_BASE_DELAY_SECONDS: float = upstream_retry.PROVIDER_BOUNDARY_BASE_DELAY_SECONDS
"""HTTP 층 재시도 간격 기준(테스트가 0으로 바꾼다)."""

_WEATHER_PAGE_ATTEMPTS: Final[int] = 7
"""503 한 페이지의 시도 상한(첫 요청 포함). 실패한 페이지만 같은 cursor로 다시 묻는다.

종전 4회(대기 5·10·20초)로는 weather 읽기 경합이 35초를 넘으면 페이지를 포기했고, 그 뒤 step
재시도가 1페이지부터 다시 읽었다. cursor는 snapshot이 살아 있는 동안 유효하므로 같은 페이지를 더
기다리는 편이 싸다 — 상한은 시도 수가 아니라 :class:`_PageClock`(대기 합·run deadline)이 정한다."""

_WEATHER_PAGE_RETRY_BASE_DELAY_SECONDS: Final[float] = 5.0
"""503 페이지 재시도 간격 기준(5·10·20·40·60초, ±20%). ``Retry-After``가 더 길면 그것을 따른다."""

_WEATHER_PAGE_RETRY_MAX_DELAY_SECONDS: Final[float] = 60.0
"""한 번 기다리는 상한. ``Retry-After``가 이보다 길면 이 페이지를 다시 묻지 않고 이번 tick을
건너뛴다(상류 미준비 — ``upstream_signal``)."""

_WEATHER_WALK_RETRY_SLEEP_SECONDS: Final[float] = 180.0
"""한 순회(``_read_all_pages``)의 503 페이지 재시도 대기 합 상한. 페이지마다 따로 맞는 재시도가
쌓여 run 상한을 넘기지 않게 한다 — 남은 페이지 수는 미리 알 수 없다. run deadline 검사가 따로
있으므로 이 값은 경합이 수 분 이어지는 날의 상한이다."""

_WEATHER_RUN_TAIL_SECONDS: Final[int] = 60
"""페이지를 다 받은 뒤 Valkey 교체·정리에 남겨 두는 시간. run 상한에서 뺀다."""

_PAGE_RETRY_CODES: Final[frozenset[str | None]] = frozenset(
    {"EXPORT_TEMPORARILY_UNAVAILABLE", "EXPORT_NOT_READY", None}
)
"""페이지 재시도 대상 503 code. ``EXPORT_NOT_READY``는 읽기 경합을 그 이름으로 내던 이전 weather
때문이다(경합 code를 내는 weather가 배포되면 뺀다). ``None``은 code가 없는 503(앞단 프록시)이다.
그 밖의 명시 code(모양이 틀린 것 포함)는 곧바로 실패한다."""

_PROBLEM_CODE: Final[re.Pattern[str]] = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_INVALID_PROBLEM_CODE: Final[str] = "<invalid>"
"""``code``가 있으나 모양이 틀린 503 — 명시 code로 보고 재시도하지 않는다."""

_WEATHER_DEADLINE: Final[ContextVar[float | None]] = ContextVar(
    "kortravelmap_weather_deadline", default=None
)
"""이 적재가 페이지 재시도를 시작해도 되는 마지막 monotonic 시각. 없으면 시도 상한만 건다."""

_page_retry_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
"""503 페이지 재시도 대기(테스트가 기록용으로 바꾼다)."""

_jitter: Callable[[float], float] = jittered
"""재시도 간격 흔들기(테스트가 항등 함수로 바꾼다)."""


@contextlib.contextmanager
def _paging_deadline(deadline: float | None) -> Iterator[None]:
    token = _WEATHER_DEADLINE.set(deadline)
    try:
        yield
    finally:
        _WEATHER_DEADLINE.reset(token)


class _WeatherCursorRejected(WeatherExportContractError):
    """422. 첫 페이지면 질의 계약 위반(terminal)이고, 둘째 페이지 이후면 순회 도중 weather가
    재배포돼 provider 선택·서명이 바뀐 것일 수 있어 처음부터 **한 번** 다시 받는다(ADR-114 W3)."""

    failure_kind = "weather_cursor_rejected"


class _WeatherTransientStatus(WeatherExportFailure):
    """429와 503을 뺀 5xx(500 포함). HTTP 층에서 유한 재시도하고, 소진하면 step 재시도 대상이다."""

    failure_kind = "weather_transient_status"
    retryable = True


class _WeatherUnavailable(WeatherExportNotReady):
    """503. 페이지 재시도가 쓰는 problem ``code``와 ``Retry-After``(초)를 함께 든다."""

    def __init__(self, message: str, *, code: str | None, retry_after: float | None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


def _problem_code(response: httpx.Response) -> str | None:
    """503 problem의 ``code``. JSON 객체가 아니거나 ``code``가 없으면(앞단 프록시) ``None``."""
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return None
    if not isinstance(body, dict) or "code" not in body:
        return None
    code = body["code"]
    if isinstance(code, str) and _PROBLEM_CODE.fullmatch(code):
        return code
    return _INVALID_PROBLEM_CODE


def _retry_after_seconds(value: str | None) -> float | None:
    """``Retry-After``(초 또는 HTTP-date)를 초로. 읽을 수 없으면 ``None``."""
    text = (value or "").strip()
    if text.isascii() and text.isdigit():
        return float(int(text)) if len(text) <= 12 else 1e12  # 아주 길면 그냥 "아주 오래"
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when.tzinfo is None:
        return None
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _raise_weather_status(response: httpx.Response, path: str) -> None:
    status = response.status_code
    if status == 401:
        raise WeatherExportUnauthorized(
            f"kor-travel-weather {path}가 401이다 — 토큰이 weather "
            "KOR_TRAVEL_WEATHER_ADMIN_TOKEN과 다르다."
        )
    if status == 404:
        raise WeatherExportMissing(
            f"kor-travel-weather {path}가 404다 — W1~W5 export가 없는 weather 버전이거나 주소가 "
            "틀렸다."
        )
    if status == 410:
        raise WeatherExportSnapshotExpired(f"kor-travel-weather {path} snapshot이 만료됐다(410).")
    if status == 503:
        code = _problem_code(response)
        reason = (
            "읽기 경합이다(같은 요청을 다시 보내면 된다)"
            if code == "EXPORT_TEMPORARILY_UNAVAILABLE"
            else "완결된 성공 export가 아직 없다(빈 정상 집합이 아니다)"
        )
        raise _WeatherUnavailable(
            f"kor-travel-weather {path}가 503(code={code})이다 — {reason}. 이번 run은 아무것도 "
            "쓰지 않는다.",
            code=code,
            retry_after=_retry_after_seconds(response.headers.get("retry-after")),
        )
    if status == 422:
        raise _WeatherCursorRejected(f"kor-travel-weather {path}가 422다(cursor·질의 계약).")
    if status == 429 or status >= 500:
        raise _WeatherTransientStatus(f"kor-travel-weather {path}가 {status}다.")
    if status == 304:
        return
    if status != 200:
        raise WeatherExportFailure(f"kor-travel-weather {path}가 {status}다.")


class _WeatherWalkOutOfTime(WeatherExportNotReady):
    """남은 run 시간 안에 요청·순회를 끝낼 수 없다 — 상한에 죽기 전에 이번 tick을 건너뛴다."""

    failure_kind = "weather_export_too_slow"


async def _weather_request_once(
    client: httpx.AsyncClient,
    path: str,
    params: Mapping[str, Any],
    headers: Mapping[str, str] | None = None,
) -> httpx.Response:
    """HTTP 요청 정확히 1건 — 시도마다 여기서 센다(재시도도 요청이다).

    run deadline(:data:`_WEATHER_DEADLINE`)이 있으면 요청 전체를 그 시각 안으로 묶는다. httpx read
    timeout은 읽기 한 번의 간격이라 요청 길이를 묶지 못하고, 운영 값(300초)은 current 상한(600초)의
    절반이다 — deadline 직전에 시작한 요청이 run monitor에 죽지 않게 deadline에서 끊고 이번 tick을
    건너뛴다(:class:`_WeatherWalkOutOfTime`). deadline이 이미 지났으면 요청을 시작하지 않는다.
    """
    deadline = _WEATHER_DEADLINE.get()
    if deadline is None:
        note_upstream_request()
        response = await client.get(path, params=dict(params), headers=dict(headers or {}))
    else:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _WeatherWalkOutOfTime(f"{path}: run deadline이 지나 요청을 시작하지 않는다.")
        note_upstream_request()
        bound = asyncio.timeout(remaining)
        try:
            async with bound:
                response = await client.get(
                    path, params=dict(params), headers=dict(headers or {})
                )
        except TimeoutError as exc:
            if not bound.expired():
                raise
            raise _WeatherWalkOutOfTime(
                f"{path}: 요청이 run deadline까지 끝나지 않아 끊었다({remaining:.0f}초)."
            ) from exc
    _raise_weather_status(response, path)
    return response


def _weather_retryable(exc: BaseException) -> bool:
    return isinstance(exc, httpx.TransportError | _WeatherTransientStatus)


def _fits_before_deadline(delay: float) -> bool:
    """``delay``초 기다린 뒤에도 run deadline 전에 요청을 시작할 수 있는가(deadline이 없으면 참)."""
    deadline = _WEATHER_DEADLINE.get()
    return deadline is None or time.monotonic() + delay < deadline


async def _weather_get(
    client: httpx.AsyncClient,
    path: str,
    params: Mapping[str, Any],
    *,
    budget: upstream_retry.RetryBudget,
    headers: Mapping[str, str] | None = None,
) -> httpx.Response:
    """요청 1건(전송 오류·429·5xx는 유한 재시도, 503 제외). 규약은 transport fetcher와 같다.

    재시도는 대기 뒤에도 run deadline 전일 때만 한다 — 그 요청도 deadline에서 끊긴다
    (:func:`_weather_request_once`).
    """
    attempts = upstream_retry.DEFAULT_UPSTREAM_ATTEMPTS
    for attempt in range(1, attempts + 1):
        try:
            return await _weather_request_once(client, path, params, headers)
        except Exception as exc:
            if attempt >= attempts or not _weather_retryable(exc):
                raise
            delay = _jitter(
                min(
                    _WEATHER_RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1)),
                    upstream_retry.DEFAULT_UPSTREAM_MAX_DELAY_SECONDS,
                )
            )
            if not _fits_before_deadline(delay) or not budget.try_consume():
                raise
            _LOGGER.warning(
                "kor-travel-weather %s 재시도 %d/%d (%s)", path, attempt, attempts,
                type(exc).__name__,
            )
            await asyncio.sleep(delay)
    raise AssertionError(f"unreachable: kor-travel-weather {path}")  # pragma: no cover


@dataclass(slots=True)
class _PageClock:
    """한 순회의 503 페이지 재시도 시계.

    ``slowest``는 이 순회에서 가장 오래 걸린 요청이다. 재시도는 대기 + 그만큼의 요청이
    ``deadline``(run 상한 - 꼬리) 안에 들어갈 때만 시작한다. 시작한 요청은 길어져도 deadline에서
    끊긴다(:func:`_weather_request_once`) — read timeout은 요청 길이를 묶지 못한다.
    """

    deadline: float | None
    slowest: float = 0.0
    slept: float = 0.0

    def fits(self, delay: float) -> bool:
        if self.slept + delay > _WEATHER_WALK_RETRY_SLEEP_SECONDS:
            return False
        return self.deadline is None or time.monotonic() + delay + self.slowest <= self.deadline


async def _weather_get_page(
    client: httpx.AsyncClient,
    path: str,
    params: Mapping[str, Any],
    *,
    budget: upstream_retry.RetryBudget,
    clock: _PageClock,
    headers: Mapping[str, str] | None = None,
) -> httpx.Response:
    """페이지 요청 1건. 503이면 **그 페이지만** 같은 cursor로 유한 재시도한다(순회는 이어 간다)."""
    for attempt in range(1, _WEATHER_PAGE_ATTEMPTS + 1):
        started = time.monotonic()
        try:
            response = await _weather_get(client, path, params, budget=budget, headers=headers)
        except _WeatherUnavailable as exc:
            clock.slowest = max(clock.slowest, time.monotonic() - started)
            backoff = min(
                _jitter(_WEATHER_PAGE_RETRY_BASE_DELAY_SECONDS * 2 ** (attempt - 1)),
                _WEATHER_PAGE_RETRY_MAX_DELAY_SECONDS,
            )
            delay = max(backoff, exc.retry_after or 0.0)
            if (
                attempt >= _WEATHER_PAGE_ATTEMPTS
                or exc.code not in _PAGE_RETRY_CODES
                or delay > _WEATHER_PAGE_RETRY_MAX_DELAY_SECONDS
                or not clock.fits(delay)
                or not budget.try_consume()  # 상관 장애면 run 재시도 예산이 먼저 끊는다
            ):
                raise
            clock.slept += delay
            _LOGGER.warning(
                "kor-travel-weather %s 503(code=%s) — %.0f초 뒤 같은 페이지 재시도 %d/%d",
                path, exc.code, delay, attempt, _WEATHER_PAGE_ATTEMPTS - 1,
            )
            await _page_retry_sleep(delay)
            continue
        clock.slowest = max(clock.slowest, time.monotonic() - started)
        return response
    raise AssertionError(f"unreachable: kor-travel-weather {path}")  # pragma: no cover


def _weather_json(response: httpx.Response, path: str) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise WeatherExportMalformed(
            f"kor-travel-weather {path} 응답이 JSON이 아니다(status={response.status_code}, "
            f"content-type={response.headers.get('content-type', '')!r}, "
            f"bytes={len(response.content)})."
        ) from exc


_ItemT = TypeVar("_ItemT", bound=BaseModel)


@dataclass(frozen=True, slots=True)
class WeatherFetch:
    """export 하나를 끝까지 받은 결과."""

    rows: list[Any]
    source_collected_at: datetime | None
    """페이지들 중 가장 이른 원천 수집 시각. 한 페이지라도 null이면 null(ADR-114 W4)."""
    source_status: str
    """페이지들 중 가장 나쁜 상태(``stale`` > ``ok``)."""
    pages: int
    snapshot_id: str | None
    etag: str | None = None
    """첫 페이지 ETag(다음 적재의 ``If-None-Match``)."""
    not_modified: bool = False
    """첫 페이지가 304였다 — ``rows``는 비었고 지금 세대가 그대로 맞다."""
    next_since: datetime | None = None
    """W3 publication watermark(모든 페이지가 같아야 한다). 다음 증분의 ``since``(ADR-122)."""
    membership_digest: str | None = None
    """W3 manifest 멤버십 digest(모든 페이지가 같아야 한다). 없으면 ``None``(ADR-122)."""
    clock_epoch: str | None = None
    """W3 publication clock epoch(모든 페이지가 같아야 한다). 없으면 ``None``(ADR-122)."""
    omitted_expired: list[Any] | None = None
    """W3 페이지들의 ``omitted_expired``를 이은 것(미래 시각이 없어 항목에서 뺀 멤버). weather가 그
    필드를 내지 않으면 ``None``(ADR-122)."""


async def _read_all_pages(
    settings: KorTravelMapSettings,
    path: str,
    params: Mapping[str, Any],
    parse: Callable[[Any], WeatherExportPage[_ItemT]],
    if_none_match: str | None = None,
) -> WeatherFetch:
    """cursor를 끝까지 따라간다.

    410(snapshot 만료)이나 둘째 페이지 이후의 422(순회 도중 weather 재배포)이면 첫 페이지부터
    **한 번** 다시 받는다. 첫 페이지 422는 질의 계약 위반이라 그대로 실패한다. 503은 그 페이지만
    다시 묻는다(:func:`_weather_get_page`).
    ``if_none_match``가 있으면 첫 페이지에 보내고, 304면 바로 ``not_modified``로 끝낸다.
    """
    base_url, headers = _weather_connection(settings)
    shared = upstream_retry.active_run_retry_budget()
    budget = shared if shared is not None else upstream_retry.RetryBudget()
    clock = _PageClock(_WEATHER_DEADLINE.get())
    async with outbound_async_client(
        target=WEATHER_CALL_TARGET,
        base_url=base_url,
        timeout=weather_http_timeout(settings),
        headers=headers,
    ) as client:
        for restart in range(2):
            try:
                return await _walk_pages(
                    client, path, params, parse, budget=budget, clock=clock,
                    if_none_match=if_none_match,
                )
            except (WeatherExportSnapshotExpired, _MidWalkCursorRejected) as exc:
                if restart:
                    if isinstance(exc, _MidWalkCursorRejected):
                        raise WeatherExportContractError(
                            f"{path}: 처음부터 다시 받아도 순회 도중 422다."
                        ) from exc
                    raise
                _LOGGER.warning(
                    "kor-travel-weather %s %s — 처음부터 다시 받는다.", path, exc.failure_kind
                )
    raise AssertionError("unreachable")  # pragma: no cover


class _MidWalkCursorRejected(WeatherExportFailure):
    """둘째 페이지 이후의 422 — :func:`_read_all_pages`가 한 번 재시작한다."""

    failure_kind = "weather_cursor_rejected_mid_walk"
    retryable = True


async def _walk_pages(
    client: httpx.AsyncClient,
    path: str,
    params: Mapping[str, Any],
    parse: Callable[[Any], WeatherExportPage[_ItemT]],
    *,
    budget: upstream_retry.RetryBudget,
    clock: _PageClock,
    if_none_match: str | None = None,
) -> WeatherFetch:
    rows: list[Any] = []
    collected: list[datetime | None] = []
    statuses: set[str] = set()
    snapshot_id: str | None = None
    next_since: datetime | None = None
    membership: str | None = None
    epoch: str | None = None
    omitted: list[Any] | None = None
    etag: str | None = None
    cursor: str | None = None
    seen_cursors: set[str] = set()
    for page_number in range(1, _WEATHER_MAX_PAGES + 1):
        query = dict(params)
        if cursor is not None:
            query["cursor"] = cursor
        first = page_number == 1
        # 첫 페이지도 본다 — 410·순회 도중 422로 다시 시작할 때는 앞 순회가 잰 가장 느린
        # 요청이 있다.
        if clock.deadline is not None and time.monotonic() + clock.slowest > clock.deadline:
            # run monitor가 죽이면 실패(빨강)로 남고 받은 페이지도 버려진다 — 그 전에 스스로 멈춘다.
            raise _WeatherWalkOutOfTime(
                f"{path}: 페이지 {page_number - 1}까지 받았으나 남은 run 시간 안에 다음 페이지"
                f"(가장 느린 요청 {clock.slowest:.0f}초)를 끝낼 수 없다."
            )
        headers = {"If-None-Match": if_none_match} if first and if_none_match else None
        try:
            response = await _weather_get_page(
                client, path, query, budget=budget, clock=clock, headers=headers
            )
        except _WeatherCursorRejected as exc:
            if first:
                raise
            raise _MidWalkCursorRejected(f"{path}: 페이지 {page_number}에서 422다.") from exc
        if response.status_code == 304:
            if not (first and if_none_match):
                raise WeatherExportContractError(f"{path}: 조건 없는 요청에 304다.")
            return WeatherFetch(
                rows=[], source_collected_at=None, source_status="ok", pages=1,
                snapshot_id=None, etag=if_none_match, not_modified=True,
            )
        if first:
            etag = response.headers.get("etag")
        page = parse(_weather_json(response, path))
        if page_number == 1:
            snapshot_id = page.meta.snapshot_id
            next_since = page.meta.next_since
            membership = page.meta.membership_digest
            epoch = page.meta.clock_epoch
            omitted = None if page.meta.omitted_expired is None else []
        elif page.meta.snapshot_id != snapshot_id:
            raise WeatherExportContractError(
                f"{path}: 페이지 {page_number}의 snapshot_id가 첫 페이지와 다르다."
            )
        elif page.meta.next_since != next_since:
            # watermark는 snapshot manifest 하나의 값이다 — 페이지마다 다르면 cursor를 믿을 수 없다.
            raise WeatherExportContractError(
                f"{path}: 페이지 {page_number}의 next_since가 첫 페이지와 다르다."
            )
        elif (page.meta.membership_digest, page.meta.clock_epoch) != (membership, epoch):
            raise WeatherExportContractError(
                f"{path}: 페이지 {page_number}의 membership_digest·clock_epoch가 "
                "첫 페이지와 다르다."
            )
        if (page.meta.omitted_expired is None) != (omitted is None):
            raise WeatherExportContractError(
                f"{path}: 페이지 {page_number}의 omitted_expired 유무가 첫 페이지와 다르다."
            )
        if omitted is not None and page.meta.omitted_expired is not None:
            omitted.extend(page.meta.omitted_expired)
        rows.extend(page.items)
        collected.append(page.meta.source_collected_at)
        statuses.add(page.meta.source_status)
        if not page.meta.has_more:
            return WeatherFetch(
                rows=rows,
                source_collected_at=earliest_or_none(collected),
                source_status="stale" if "stale" in statuses else "ok",
                pages=page_number,
                snapshot_id=snapshot_id,
                etag=etag,
                next_since=next_since,
                membership_digest=membership,
                clock_epoch=epoch,
                omitted_expired=omitted,
            )
        next_cursor = page.meta.next_cursor
        assert next_cursor is not None  # 파서가 보장한다.
        if next_cursor in seen_cursors or next_cursor == cursor:
            raise WeatherExportContractError(f"{path}: next_cursor가 이미 지난 cursor다(순환).")
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    raise WeatherExportContractError(f"{path}: {_WEATHER_MAX_PAGES}페이지를 넘었다.")


async def fetch_weather_locations(
    settings: KorTravelMapSettings, *, if_none_match: str | None = None
) -> WeatherFetch:
    """W1 위치 roster 전체."""
    return await _read_all_pages(
        settings,
        EXPORT_PATH_LOCATIONS,
        {"limit": settings.kor_travel_weather_page_size},
        parse_location_page,
        if_none_match,
    )


async def fetch_weather_current(
    settings: KorTravelMapSettings, *, if_none_match: str | None = None
) -> WeatherFetch:
    """W2 활성 관측 제공처 전체의 최신 관측."""
    return await _read_all_pages(
        settings,
        EXPORT_PATH_CURRENT,
        {"limit": settings.kor_travel_weather_page_size},
        parse_current_page,
        if_none_match,
    )


async def fetch_weather_forecasts(
    settings: KorTravelMapSettings,
    style: str,
    *,
    if_none_match: str | None = None,
    since: datetime | None = None,
) -> WeatherFetch:
    """W3 한 style의 예보 묶음. ``since``가 없으면 전량, 있으면 그 watermark 뒤에 공개된 승인
    scope의 묶음만이다(ADR-122). 페이지마다 같은 ``since``를 보낸다(cursor가 그 질의에 묶인다)."""
    # 예보는 페이지마다 그 위치들의 artifact를 읽는다 — 작은 페이지로 요청마다 timeout 안에 든다.
    params: dict[str, Any] = {
        "style": style,
        "limit": settings.kor_travel_weather_forecast_page_size,
    }
    if since is not None:
        params["since"] = since.isoformat()
    return await _read_all_pages(
        settings,
        EXPORT_PATH_FORECASTS,
        params,
        lambda payload: parse_forecast_page(payload, style=style),
        if_none_match,
    )


async def fetch_weather_daily_summaries(
    settings: KorTravelMapSettings, *, if_none_match: str | None = None
) -> WeatherFetch:
    """W5 최근 ``weather_daily_summary_days``일 세 구간 요약 전체."""
    return await _read_all_pages(
        settings,
        EXPORT_PATH_DAILY_SUMMARIES,
        {
            "days": settings.weather_daily_summary_days,
            "limit": settings.kor_travel_weather_page_size,
        },
        parse_daily_summary_page,
        if_none_match,
    )


# -- 상태 항목 ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WeatherCollected:
    items: list[StateItem]
    row_duplicates: int
    """위치 안에서 같은 관측·묶음·(날짜, 구간)이 두 번 와서 버린 행 수(ADR-114 W1)."""
    fetch: WeatherFetch
    members: dict[tuple[str, str], datetime] | None = None
    """예보 전량의 멤버십 장부(ADR-122). 예보가 아니면 ``None``."""


Collector = Callable[[KorTravelMapSettings, str | None], Awaitable[WeatherCollected]]
"""``(settings, if_none_match)`` → 상태 항목. ``if_none_match``는 지금 세대의 원천 ETag다."""


async def _collect_locations(
    settings: KorTravelMapSettings, if_none_match: str | None
) -> WeatherCollected:
    fetch = await fetch_weather_locations(settings, if_none_match=if_none_match)
    rows: list[WeatherExportLocation] = fetch.rows
    return WeatherCollected(items=location_state_items(rows), row_duplicates=0, fetch=fetch)


async def _collect_current(
    settings: KorTravelMapSettings, if_none_match: str | None
) -> WeatherCollected:
    fetch = await fetch_weather_current(settings, if_none_match=if_none_match)
    grouper = CurrentGrouper()
    row: WeatherExportCurrentValue
    for row in fetch.rows:
        grouper.add(row)
    return WeatherCollected(grouper.items(), grouper.duplicates, fetch)


def _forecast_collector(dataset: WeatherStateDataset) -> Collector:
    style = dataset.style
    assert style is not None

    async def _collect(
        settings: KorTravelMapSettings, if_none_match: str | None
    ) -> WeatherCollected:
        fetch = await fetch_weather_forecasts(settings, style, if_none_match=if_none_match)
        grouper = ForecastGrouper(style=style)
        group: WeatherExportForecastGroup
        for group in fetch.rows:
            grouper.add(group)
        members = grouper.members()
        for member in fetch.omitted_expired or ():
            key = (member.location_id, member.provider)
            if key in members:
                raise WeatherExportContractError(
                    f"{EXPORT_PATH_FORECASTS}?style={style}: {key}가 항목과 "
                    "omitted_expired에 함께 왔다."
                )
            members[key] = member.published_at  # 값 없는 멤버(digest에는 있다)
        return WeatherCollected(grouper.items(), grouper.duplicates, fetch, members=members)

    return _collect


DeltaFetcher = Callable[[KorTravelMapSettings, datetime], Awaitable[WeatherFetch]]
"""``(settings, since)`` → 그 watermark 뒤의 예보 묶음(ADR-122)."""


def _forecast_delta_fetcher(dataset: WeatherStateDataset) -> DeltaFetcher:
    style = dataset.style
    assert style is not None

    async def _fetch(settings: KorTravelMapSettings, since: datetime) -> WeatherFetch:
        return await fetch_weather_forecasts(settings, style, since=since)

    return _fetch


async def _collect_daily_summaries(
    settings: KorTravelMapSettings, if_none_match: str | None
) -> WeatherCollected:
    fetch = await fetch_weather_daily_summaries(settings, if_none_match=if_none_match)
    grouper = DailySummaryGrouper()
    row: WeatherExportDailySummary
    for row in fetch.rows:
        grouper.add(row)
    return WeatherCollected(grouper.items(), grouper.duplicates, fetch)


@dataclass(frozen=True, slots=True)
class WeatherStateJobSpec:
    """데이터셋 하나의 job·schedule 정의."""

    dataset: WeatherStateDataset
    job_name: str
    schedule_name: str
    cron_schedule: str
    max_runtime_seconds: int
    collect: Collector
    description: str
    delta: DeltaFetcher | None = None
    """있으면 ``since`` 증분을 지금 세대에 병합할 수 있다(W3 예보, ADR-122). ``collect``는 전량."""
    stale_alert_after: timedelta = timedelta(hours=2)
    """서비스 세대를 Map이 새로 받지 못한 시간(적재·304 재확인 시각 기준 — ``AGE_BASIS_LOADED``)이
    이를 넘으면 run을 실패시킨다(``upstream_signal.raise_if_stale``, 소유자 결정 2026-11-24 "나이
    기준 혼합"). 원천 수집 시각을 쓰지 않는 이유: weather ``source_collected_at``은 그 데이터셋이
    아니라 함께 묶인 모든 원천 중 가장 늦은 것(하루 두 번 도는 지역 관측망 등)이라 늘 몇 시간
    묵어 있어, 그것으로 판정하면 매 tick 빨강이 된다(적대 리뷰 2026-11-24). 원천 나이는 metadata
    ``served_source_collected_at``으로 남긴다."""
    read_budget_seconds: int = 300
    """원천을 끝까지 읽는 데 쓸 시간. weather export 읽기 자리(:data:`WEATHER_EXPORT_LEASE`)를
    기다리는 것은 run 상한 − 꼬리 − 이 값까지고, 자리를 잡은 뒤에도 이 시간까지만 읽는다(넘으면 그
    tick을 건너뛴다) — 긴 순회가 자리를 run 상한까지 쥐지 않게."""


def _spec(
    dataset: WeatherStateDataset,
    suffix: str,
    cron: str,
    max_runtime_seconds: int,
    collect: Collector,
    description: str,
    *,
    read_budget_seconds: int,
    stale_alert_after: timedelta,
) -> WeatherStateJobSpec:
    return WeatherStateJobSpec(
        dataset=dataset,
        job_name=f"weather_state_{suffix}",
        schedule_name=f"weather_state_{suffix}_schedule",
        cron_schedule=cron,
        max_runtime_seconds=max_runtime_seconds,
        collect=collect,
        description=description,
        delta=_forecast_delta_fetcher(dataset) if dataset.style is not None else None,
        read_budget_seconds=read_budget_seconds,
        stale_alert_after=stale_alert_after,
    )


# 발화 시각(2026-11-24, 수집 실패 감사 §4 #9): weather 상태 job은 같은 odroid export를 읽는다.
# 겹치면 weather가 읽기 경합 503(``EXPORT_TEMPORARILY_UNAVAILABLE``)을 내고 둘 다 느려진다 — 14일
# current 상한 초과 97건 중 79건이 W5(매시 :41, p50 418초·p95 1,176초)와 겹친 :40 회차였고, 11-23
# 21:40에는 current·mid·W5가 함께 돌다 셋 다 경합 503으로 끝났다. 그래서 (1) 시각을 벌리고 (2) 읽기
# 자체를 weather 전체에서 한 번에 하나로 줄 세운다(:data:`WEATHER_EXPORT_LEASE`). 한 시간의 자리:
# W5 :05(보통 :12, 늦어도 :25 전에 끝난다) → current :25·:40(weather 공개 :20·:35 뒤) → 초단기 :48 →
# 단기 :50(02·05…23시)·중기 :50(06·07·18·19시 — 둘은 같은 시에 돌지 않는다) → 외부 :55(3시간마다).
# current가 도는 :25~:31·:40~:46에는 아무것도 발화하지 않는다(W5 :41·단기 :30·중기 :40을 옮겼다 —
# weather 로그로 :41 W5 동시 읽기가 current 페이지 간격을 p50 3~6초에서 9~11초로 늘린 것을 확인).
# 줄을 서도 못 끝낼 만큼 밀리면 그 tick은 건너뛴다.
WEATHER_STATE_SPECS: Final[tuple[WeatherStateJobSpec, ...]] = (
    _spec(
        DATASET_LOCATIONS, "locations", "37 4 * * *", 900, _collect_locations,
        "weather 위치 roster(W1) → Valkey 세대 교체(매일).",
        read_budget_seconds=600,
        stale_alert_after=timedelta(days=2),  # 매일 적재 두 번 놓침
    ),
    # current는 W2 전량(운영 약 2만 7천 행, 23페이지 — weather ``MAX_PAGE_SCOPES=128``이 정한다)을
    # 매번 받는다. 느린 원인은 weather가 페이지마다 전체 scope 상태·승인 선택을 다시 검증하는
    # 것이고(페이지당 SQL 82문장, 2026-11-24 조사), 그 "읽기 경합" 503의 실체는 weather
    # statement_timeout(5초) 초과다. 운영 :25 단독 회차 p50 193초·p95 359초.
    # **600초는 weather 수정 전까지의 임시 상한이다**(480초에서). weather가 페이지 처리를 고치면
    # 480초로 되돌린다. 그보다 길어지는 tick은 상한에 죽지 않고 스스로 건너뛴다(순회 deadline 검사).
    _spec(
        DATASET_CURRENT, "current", "25,40 * * * *", 600, _collect_current,
        "weather 최신 관측·실황(W2) → Valkey 세대 교체(매시 :25·:40 — weather 공개 :20·:35 뒤).",
        read_budget_seconds=420,
        stale_alert_after=timedelta(hours=2),  # 매시 2회 적재를 네 번 놓침
    ),
    _spec(
        DATASET_FORECAST_ULTRA_SHORT, "forecast_ultra_short", "48 * * * *", 1_800,
        _forecast_collector(DATASET_FORECAST_ULTRA_SHORT),
        "weather 초단기예보(W3 ultra_short) → Valkey 세대 교체(매시 :48).",
        read_budget_seconds=900,
        stale_alert_after=timedelta(hours=2),  # 매시 적재 두 번 놓침
    ),
    # 단기·외부 상한은 증분이 아니라 **전량 재동기화**(첫 적재·하루 한 번·증분 거절 뒤)에 맞춘다.
    # odroid eMMC cold 전량은 단기 약 1,174초·외부 약 674초인데, 1,500·1,200초 상한에서 run이
    # 1,514·1,201초에 ReadTimeout으로 죽었다(2026-11-10). 증분 거절 뒤 같은 run의 전량까지 들게
    # 늘리되, lock TTL(상한 + 660초)은 3시간 발화 간격 안이다(ADR-122).
    _spec(
        DATASET_FORECAST_SHORT, "forecast_short", "50 2-23/3 * * *", 3_600,
        _forecast_collector(DATASET_FORECAST_SHORT),
        "weather 단기예보(W3 short) → Valkey 세대 교체(하루 8회, 발표 02·05…23시 뒤 :50).",
        read_budget_seconds=1_800,
        stale_alert_after=timedelta(hours=8),  # 3시간 적재 두 번 놓침 + 여유
    ),
    _spec(
        DATASET_FORECAST_MID, "forecast_mid", "50 6,7,18,19 * * *", 900,
        _forecast_collector(DATASET_FORECAST_MID),
        "weather 중기예보(W3 mid) → Valkey 세대 교체(발표 06·18시 뒤 :50, 한 시간 뒤 한 번 더).",
        read_budget_seconds=600,
        stale_alert_after=timedelta(hours=20),  # 06·18시 회차 둘을 놓치면 다음 06:50에 빨강
    ),
    _spec(
        DATASET_FORECAST_EXTERNAL, "forecast_external", "55 */3 * * *", 2_400,
        _forecast_collector(DATASET_FORECAST_EXTERNAL),
        "weather 외부 provider 예보(W3 external) → Valkey 세대 교체(3시간마다).",
        read_budget_seconds=1_200,
        stale_alert_after=timedelta(hours=8),  # 3시간 적재 두 번 놓침 + 여유
    ),
)

WEATHER_EXPORT_LEASE: Final[str] = "weather.export_read"
"""weather export 읽기 자리(Valkey, 동시성 1). 여섯 weather 상태 job이 원천을 읽는 동안만 쥔다."""

_WEATHER_EXPORT_LEASE_TTL_SECONDS: Final[float] = 120.0
"""자리 TTL — 쥔 동안 40초마다 늘린다. 프로세스가 죽으면 늦어도 이만큼 뒤에 풀린다."""


_CANCEL_GRACE_SECONDS: Final[int] = 600
"""``docker/dagster.yaml``의 run 취소 유예(``cancel_timeout_seconds``) — transport_state와 같다."""


def weather_lock_ttl_seconds(spec: WeatherStateJobSpec) -> int:
    """적재 잠금 TTL — run 상한 + 취소 유예 + 60초(1단계 D3과 같은 규칙)."""
    return spec.max_runtime_seconds + _CANCEL_GRACE_SECONDS + 60


def _terminal(exc: StateStoreError) -> Failure:
    return Failure(
        description=f"Valkey 상태 적재 실패({exc.failure_kind}) — step 재시도를 끈다: {exc}",
        metadata={
            "failure_kind": exc.failure_kind,
            "state_error": type(exc).__name__,
            "step_retries_suppressed": "true",
        },
        allow_retries=False,
    )


def _raise_terminal_if_weather_unrecoverable(exc: BaseException) -> None:
    """weather 실패 중 기다려도 풀리지 않는 것(401·404·계약·JSON 아님·미설정)이면 재시도를 끈다."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, WeatherExportFailure | WeatherExportContractError):
            if current.retryable:
                return
            raise Failure(
                description=(
                    f"kor-travel-weather 실패({current.failure_kind}) — 기다려도 풀리지 않으므로 "
                    f"step 재시도를 끈다. 원 예외: {type(current).__name__}: {current}"
                ),
                metadata={
                    "failure_kind": current.failure_kind,
                    "provider_error": type(current).__name__,
                    "step_retries_suppressed": "true",
                },
                allow_retries=False,
            ) from current
        current = current.__cause__


async def _current_meta_or_none(store: ValkeyStateStore, dataset: str) -> GenerationMeta | None:
    """지금 세대 meta(원천 ETag·나이용). 없으면 ``None``.

    Valkey에 닿지 못하면 그대로 올린다 — 나이를 모른 채 판정하지 않고 op의 Valkey 재시도로 넘긴다
    (교체도 어차피 못 한다).
    """
    try:
        return await store.current_meta(dataset)
    except StateNotLoaded:
        return None


_FULL_RESYNC_SLACK: Final[timedelta] = timedelta(minutes=15)
"""전량 주기 판정의 여유. 전량 시각은 run 시작 시각이라, 하루 뒤 같은 cron tick이 몇 초 일찍
시작해도 그 tick이 전량이 되게 한다(늦어지는 쪽으로 3시간씩 밀리지 않게)."""


FULL_REFUSED_RETRY: Final[timedelta] = timedelta(hours=1)
"""예보 전량 교체가 거부된 뒤 다음 전량을 다시 시도하기까지의 최소 간격(ADR-122 2026-12-12 개정).

그 사이 주기 전량 대신 증분 사슬을 잇는다. 거부된 전량 뒤 ``full_synced_at``이 전진하지 않아 매
tick이 전량 → 거부를 되풀이하고 증분도 멈춰, 다 만료된 세대를 59시간 서비스했다(2026-12-09→12-12).
간격이 지나도 거부 뒤 증분 교체가 아직 한 번도 없으면 증분을 먼저 한다 — 발화 간격이 이보다 긴
데이터셋(단기·외부 3시간, 중기 12시간)이 매 tick 전량으로 돌아가지 않게.
"""

FULL_REFUSED_MAX_DEFER: Final[timedelta] = timedelta(hours=6)
"""거부 뒤 증분만 하는 최대 시간이자 거부 표지의 TTL. 증분이 계속 503이라 교체가 없어도 이 뒤에는
전량을 다시 해 본다."""


@dataclass(frozen=True, slots=True)
class ForecastSyncPlan:
    """이번 예보 적재의 방식. ``since``가 있으면 증분, 없으면 전량이고 ``reason``이 그 이유다."""

    since: datetime | None
    reason: str


def forecast_sync_plan(
    current: GenerationMeta | None,
    *,
    now: datetime,
    full_resync_hours: float,
    allow_shrink: bool,
    full_resync: bool,
    full_refused_at: datetime | None = None,
    full_retry: timedelta = FULL_REFUSED_RETRY,
    full_max_defer: timedelta = FULL_REFUSED_MAX_DEFER,
) -> ForecastSyncPlan:
    """증분을 쓸 수 있는가(ADR-122). 증분은 **전량에서 시작한 사슬**의 다음 고리일 때만이다.

    ``full_refused_at``은 마지막 전량 교체가 거부된 시각이다(``ValkeyStateStore.full_refused_at``).
    주기 전량 차례라도 그 뒤 ``full_retry``가 지나지 않았거나, 거부 뒤 아직 증분 교체가 없으면
    (``current.loaded_at``이 거부 시각 이전, ``full_max_defer`` 안) 증분 사슬을 잇는다
    (``full_backoff``) — 전량만 미루고 새 증분은 계속 들어오게 한다. 그래서 거부 뒤 전량 시도
    사이에는 언제나 증분이 하나 이상 끼고, **주기** 전량 재시도는 ``full_retry``보다 잦지 않다. 주기
    말고 다른 이유(cursor 없음·운영자 요청 등)의 전량은 미루지 않는다(그때는 증분을 쓸 수 없다).
    ``full_backoff`` 증분을 믿을 수 없어(``_FullResyncNeeded`` — 422·epoch·digest 불일치 등) 같은
    run에서 받는 전량도 미루지 않는다 — 믿을 수 없는 증분을 올리지 않는 것이 먼저다. 그 전량이 다시
    거부되면 표지만 새로 쓰고, 그 원인이 이어지는 동안은 tick마다 전량을 받는다(개정 전과 같다).
    """
    if full_resync_hours <= 0:
        return ForecastSyncPlan(None, "delta_disabled")
    if allow_shrink:
        return ForecastSyncPlan(None, "allow_shrink")
    if full_resync:
        return ForecastSyncPlan(None, "requested")
    if current is None:
        return ForecastSyncPlan(None, "not_loaded")
    if (
        current.sync_cursor is None
        or current.full_synced_at is None
        or current.row_duplicates is None
        or current.member_count is None
    ):
        # 증분·멤버십 장부 이전 코드가 쓴 세대거나 meta가 덜 찼다.
        return ForecastSyncPlan(None, "no_cursor")
    if current.row_duplicates > 0:
        # 전량의 "같은 (위치, provider) 첫 행" 선택을 증분이 재현할 수 없다.
        return ForecastSyncPlan(None, "base_row_duplicates")
    if current.full_synced_at > now + _FULL_RESYNC_SLACK:
        # 미래의 전량 시각은 시계 이상이다 — 믿지 않고 전량으로 다시 시작한다.
        return ForecastSyncPlan(None, "periodic")
    due = current.full_synced_at + timedelta(hours=full_resync_hours) - _FULL_RESYNC_SLACK
    if now >= due:
        if full_refused_at is not None and full_refused_at <= now + _FULL_RESYNC_SLACK:
            # 직전 주기 전량이 거부됐다 — 전량은 full_retry 뒤(그 사이 증분 하나 이상) 다시 한다.
            # 같은 cron tick이 몇 초 일찍 와도 재시도 차례가 되게 여유를 뺀다.
            within_retry = now < full_refused_at + full_retry - _FULL_RESYNC_SLACK
            no_delta_since = (
                current.loaded_at <= full_refused_at and now < full_refused_at + full_max_defer
            )
            if within_retry or no_delta_since:
                return ForecastSyncPlan(current.sync_cursor, "full_backoff")
        return ForecastSyncPlan(None, "periodic")
    return ForecastSyncPlan(current.sync_cursor, "delta")


@dataclass(frozen=True, slots=True)
class ForecastServedHealth:
    """지금 서비스 중인 예보 세대가 아직 얼마나 유효한가(2026-12-12 개정).

    예보 항목(위치)은 미래 ``target_at``이 하나라도 남아 있으면 유효하다 — weather W3가 지금 다시
    낸다면 낼 위치다(``trim_forecast_group``과 같은 기준). 거부 기준에는 유효 위치 **수**만 쓴다
    (``served_valid_count`` — 지금 서비스하는 것보다 나빠지지 않는 전량은 받는다). 세대가 데이터셋
    ``max_age``보다 오래됐는지(``stale``)는 경보에만 쓴다 — 예보 위치는 3~5일 유효하므로 12시간
    끊긴 뒤에도 남은 위치가 기준을 지킨다(적대 리뷰 2026-12-12 P1).
    """

    count: int
    valid: int
    age_seconds: float
    max_age_seconds: float
    recent_max: int
    recent_counts: tuple[int, ...] = ()
    """거부 기준 창(최근 전량 6번의 개수, 최신이 앞)."""

    @property
    def stale(self) -> bool:
        return self.age_seconds > self.max_age_seconds

    @property
    def expired(self) -> bool:
        """서비스 세대가 만료됐다 — ``max_age``를 넘었거나 유효한 항목이 하나도 남지 않았다."""
        return self.stale or (self.count > 0 and self.valid == 0)

    @property
    def valid_ratio(self) -> float:
        """유효 위치 / 세대 개수(metadata용). 빈 세대는 0."""
        return self.valid / self.count if self.count else 0.0

    def coverage_low(self, guard: ShrinkGuard) -> bool:
        """유효 항목이 거부 기준(최근 최대 × 비율·절대 하한)에 못 미친다 — 예보가 비어 간다.

        비율 기준은 거부 판정(``effective_shrink_floor``)과 같은 ``ceil``이다."""
        if self.valid < guard.min_count:
            return True
        if self.recent_max >= guard.baseline_min:
            return self.valid < math.ceil(self.recent_max * guard.min_ratio)
        return False

    def recent_below_ratio(self, guard: ShrinkGuard) -> int:
        """거부 기준 창에서 그 창의 최대 × 비율보다 작게 받아들인 전량의 수.

        서비스 세대 유효 수로 하한을 낮춰 받은 축소 전량(2026-12-12 개정)이 창에 남아 있다는 표지다.
        창(``RECENT_COUNTS_WINDOW`` = 6)에서 큰 전량이 다 밀려나면 축소된 크기가 새 최대가 되어 이
        값은 0이 된다 — 그 뒤로는 비율 기준이 축소된 크기에서 다시 시작하고, 원래 크기를 지키는 것은
        절대 하한(``min_count``)뿐이다(운영 runbook ``weather-forecast-guard.md``).
        """
        if self.recent_max < guard.baseline_min:
            return 0
        floor = math.ceil(self.recent_max * guard.min_ratio)
        return sum(1 for count in self.recent_counts if count < floor)

    def metadata(self, guard: ShrinkGuard) -> dict[str, Any]:
        return {
            "served_count": self.count,
            "served_valid_count": self.valid,
            "served_valid_ratio": round(self.valid_ratio, 4),
            "served_recent_max": self.recent_max,
            "served_forecast_expired": self.expired,
            "served_forecast_coverage_low": self.coverage_low(guard),
            "recent_fulls_below_ratio": self.recent_below_ratio(guard),
        }


def _forecast_item_valid(state: WeatherForecastState, now: datetime) -> bool:
    return any(target > now for group in state.groups for target in group.target_at)


async def forecast_served_health(
    store: ValkeyStateStore,
    dataset: WeatherStateDataset,
    served: GenerationMeta,
    *,
    now: datetime,
    items: Mapping[str, bytes] | None = None,
) -> ForecastServedHealth | None:
    """서비스 세대의 유효 항목 수. 값을 모델로 읽지 못하거나 읽은 값 수가 meta ``count``와 다르면
    ``None``(모른다 — 기준을 낮추지 않는다. 그 사이 교체돼 grace가 지난 세대를 읽으면 비어 보인다).
    ``items``를 넘기면 다시 읽지 않는다."""
    raw = items if items is not None else await store.generation_items(
        dataset.name, served.generation
    )
    if len(raw) != served.count:
        _LOGGER.warning(
            "weather %s 서비스 세대 %s 값 %d건 ≠ meta %d건 — 유효 수를 모른다.",
            dataset.name, served.generation, len(raw), served.count,
        )
        return None
    valid = 0
    try:
        for value in raw.values():
            if _forecast_item_valid(WeatherForecastState.model_validate_json(value), now):
                valid += 1
    except ValidationError:
        _LOGGER.warning(
            "weather %s 서비스 세대 %s 값이 모델과 맞지 않아 유효 수를 모른다.",
            dataset.name, served.generation,
        )
        return None
    recent = await store.recent_counts(dataset.name)
    loaded = max(served.loaded_at, served.checked_at or served.loaded_at)
    return ForecastServedHealth(
        count=len(raw),
        valid=valid,
        age_seconds=max(0.0, (now - loaded).total_seconds()),
        max_age_seconds=dataset.max_age.total_seconds(),
        recent_max=max(recent, default=0),
        recent_counts=tuple(recent),
    )


def _apply_served_health(
    metadata: dict[str, Any],
    spec: "WeatherStateJobSpec",
    health: ForecastServedHealth | None,
    *,
    alert: bool = True,
) -> dict[str, Any]:
    """서비스 예보 세대의 유효성을 metadata에 싣고, 만료·바닥이면 경고 상태로 올린다.

    - 만료된 세대를 서비스 중(``served_forecast_expired``)이거나 유효 위치가 절대 하한
      (``guard.min_count``) 아래면 ``stale_alert``를 켠다 — ``raise_if_stale``이 재시도 없는 run
      실패(빨강)로 드러내고 run tag도 경고가 된다. 원천 나이가 경고 임계 안이어도(증분이 계속
      교체해도) 예보가 비는 것을 놓치지 않게 한다.
    - 거부 기준(최근 최대 × 비율) 아래지만 하한 위면(``served_forecast_coverage_low``) metadata와
      오류 로그만 남긴다 — 평소 회차 크기의 출렁임(운영 단기 924~1,353곳)으로 run을 빨갛게 하지
      않는다.
    - ``alert=False``(운영자 ``allow_shrink`` run이 교체한 새 세대)면 metadata·로그만 남긴다 —
      운영자가 줄어든 집합을 받아들이라고 한 run을 빨갛게 하지 않는다.
    """
    if health is None:
        return metadata
    guard = spec.dataset.guard
    metadata.update(health.metadata(guard))
    generation = metadata.get("served_generation") or metadata.get("generation")
    if health.expired:
        _LOGGER.error(
            "weather %s 서비스 세대 %s가 만료됐다(유효 %d/%d곳, 나이 %.0f초, max_age %.0f초).",
            spec.dataset.name, generation, health.valid, health.count, health.age_seconds,
            health.max_age_seconds,
        )
        if alert:
            metadata["stale_alert"] = True
            metadata["served_alert_reason"] = "served_forecast_expired"
    elif health.valid < guard.min_count:
        _LOGGER.error(
            "weather %s 서비스 예보 유효 위치 %d곳이 절대 하한 %d곳 아래다(세대 %s).",
            spec.dataset.name, health.valid, guard.min_count, generation,
        )
        if alert:
            metadata["stale_alert"] = True
            metadata["served_alert_reason"] = "served_forecast_below_min"
    elif health.coverage_low(guard):
        _LOGGER.error(
            "weather %s 서비스 예보 유효 위치 %d곳이 거부 기준(최근 최대 %d곳 × %.0f%%) 아래다.",
            spec.dataset.name, health.valid, health.recent_max, guard.min_ratio * 100,
        )
    below = health.recent_below_ratio(guard)
    if below:
        # 축소 전량이 거부 기준 창에 남아 있다 — 창에서 큰 전량이 다 밀려나면(전량 6번) 축소된
        # 크기가 새 기준이 된다. run은 빨갛게 하지 않고 매 run 경고로 남긴다(조용히 정상이 되지
        # 않게).
        _LOGGER.warning(
            "weather %s 거부 기준 창(최근 전량 %s)에 최대 %d곳 × %.0f%% 미만 전량이 %d번 있다 — "
            "창이 다 바뀌면 원래 크기는 절대 하한 %d곳만 지킨다.",
            spec.dataset.name, list(health.recent_counts), health.recent_max,
            guard.min_ratio * 100, below, guard.min_count,
        )
    return metadata


class _FullResyncNeeded(Exception):
    """증분을 이번 run에서 믿을 수 없다 — 같은 run에서 전량으로 다시 받는다."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class _DeltaUnavailable(Exception):
    """증분 요청이 503(재시도 소진)이다 — 지금 세대가 weather 전량 fallback 이상이라 그대로 둔다."""


@dataclass(frozen=True, slots=True)
class _DeltaReady:
    fetch: WeatherFetch
    merge: ForecastMerge
    since: datetime
    next_since: datetime
    membership_verified: bool | None
    clock_epoch: str | None


async def _prepare_forecast_delta(
    spec: WeatherStateJobSpec,
    store: ValkeyStateStore,
    current: GenerationMeta,
    since: datetime,
    settings: KorTravelMapSettings,
) -> _DeltaReady:
    """증분을 받아 지금 세대에 병합한다(아직 쓰지 않는다).

    믿을 수 없으면 :class:`_FullResyncNeeded`, 503이면 :class:`_DeltaUnavailable`.
    """
    assert spec.delta is not None
    assert spec.dataset.style is not None
    try:
        fetch = await spec.delta(settings, since)
    except WeatherExportNotReady as exc:
        # weather는 얼리지 못하면 같은 선택(since 포함)의 직전 snapshot을 낸다.
        # 새 since에는 그것이 없어 503이다. 전량이었다면 직전 전량 snapshot
        # (이미 병합한 것 이하)을 받았을 것이라 바꿀 것이 없다. 세대·cursor를
        # 그대로 두고 run은 성공한다(다음 tick이 같은 since로 다시 묻는다).
        raise _DeltaUnavailable(str(exc)) from exc
    except _WeatherCursorRejected as exc:
        # 첫 페이지 422 — weather가 이 watermark를 발급한 적이 없거나
        # (DB 복원·재설치) 질의가 틀렸다.
        raise _FullResyncNeeded("cursor_rejected", str(exc)) from exc
    if fetch.next_since is None:
        raise _FullResyncNeeded("no_next_since", "증분 응답에 next_since가 없다.")
    if fetch.next_since < since:
        raise _FullResyncNeeded(
            "cursor_regressed",
            f"next_since {fetch.next_since.isoformat()}가 since {since.isoformat()}보다 이르다.",
        )
    if fetch.clock_epoch is not None and fetch.clock_epoch != current.clock_epoch:
        # weather DB가 복원·재설치·재시작됐다(또는 이 사슬이 epoch를 모른다) — 벽시계 clock이라
        # 복원 뒤 공개가 cursor를 곧바로 넘어서 422로는 드러나지 않는다(ADR-122 원천 계약 7).
        raise _FullResyncNeeded(
            "clock_epoch_changed",
            f"clock_epoch {current.clock_epoch!r} → {fetch.clock_epoch!r}.",
        )
    raw = await store.generation_items(spec.dataset.name, current.generation)
    if len(raw) != current.count:
        # 기준 세대가 meta와 다르다(부분 유실·grace 만료 중 읽기) — 병합하면 빠진 위치가 사라진다.
        raise _FullResyncNeeded(
            "base_count_mismatch",
            f"기준 세대 {current.generation} 값 {len(raw)}건 ≠ meta {current.count}건.",
        )
    try:
        base = [WeatherForecastState.model_validate_json(value) for value in raw.values()]
    except ValidationError as exc:
        raise _FullResyncNeeded("base_unreadable", "기준 세대 값이 모델과 맞지 않는다.") from exc
    base_members = await store.generation_members(spec.dataset.name, current.generation)
    if len(base_members) != current.member_count:
        raise _FullResyncNeeded(
            "base_count_mismatch",
            f"기준 세대 {current.generation} 멤버십 {len(base_members)}건 ≠ meta "
            f"{current.member_count}건.",
        )
    try:
        merge = merge_forecast_delta(
            base,
            fetch.rows,
            style=spec.dataset.style,
            since=since,
            now=datetime.now(UTC),
            base_members=base_members,
            omitted=fetch.omitted_expired or (),
        )
    except ForecastDeltaRefused as exc:
        raise _FullResyncNeeded(exc.reason, str(exc)) from exc
    verified: bool | None = None
    if fetch.membership_digest is not None:
        verified = forecast_membership_digest(merge.members) == fetch.membership_digest
        if not verified and current.membership_verified is not False:
            # 검증된(또는 검증해 본 적 없는) 사슬에서 다르다 — weather manifest에서 빠지거나 바뀐
            # 것을 증분이 놓쳤다(만료·비활성화·provider 퇴역·미래 시각 없는 재공개).
            raise _FullResyncNeeded(
                "membership_mismatch",
                "병합 멤버십 digest가 weather membership_digest와 다르다.",
            )
    return _DeltaReady(
        fetch=fetch,
        merge=merge,
        since=since,
        next_since=fetch.next_since,
        membership_verified=verified,
        clock_epoch=fetch.clock_epoch or current.clock_epoch,
    )


async def _swap_forecast_delta(
    spec: WeatherStateJobSpec,
    store: ValkeyStateStore,
    current: GenerationMeta,
    ready: _DeltaReady,
    *,
    run_id: str | None,
    upstream: Any,
    plan_reason: str = "delta",
) -> dict[str, Any]:
    """병합한 세대를 **읽은 기준 세대가 아직 current일 때만** 올린다(ADR-122)."""
    result = await store.swap(
        spec.dataset.name,
        ready.merge.items,
        guard=spec.dataset.guard,
        source_collected_at=ready.fetch.source_collected_at,
        loaded_at=datetime.now(UTC),
        run_id=run_id,
        allow_shrink=False,
        source_status=ready.fetch.source_status,
        source_etag=None,
        apply_guard=False,
        require_base=current.generation,
        sync_mode="delta",
        sync_cursor=ready.next_since,
        full_synced_at=current.full_synced_at,
        row_duplicates=0,
        members=ready.merge.members,
        membership_verified=ready.membership_verified,
        clock_epoch=ready.clock_epoch,
    )
    try:
        retired = await store.retire_other_versions(spec.dataset.name)
    except StateStoreError:
        retired = -1
    merge = ready.merge
    _LOGGER.info(
        "weather %s 증분: since=%s next_since=%s 묶음 %d(교체 %d·추가 %d) 이어 옴 %d(잘림 %d) "
        "만료 %d → %d곳",
        spec.dataset.name, ready.since.isoformat(), ready.next_since.isoformat(),
        merge.delta_rows, merge.replaced, merge.added, merge.carried, merge.trimmed,
        merge.expired, result.meta.count,
    )
    metadata: dict[str, Any] = {
        "dataset": spec.dataset.name,
        "sync_mode": "delta",
        "resync_reason": "",
        "sync_plan": plan_reason,
        "generation": result.meta.generation,
        "previous_generation": result.previous_generation or "",
        "count": result.meta.count,
        "since": ready.since.isoformat(),
        "next_since": ready.next_since.isoformat(),
        "full_synced_at": (
            current.full_synced_at.isoformat() if current.full_synced_at is not None else ""
        ),
        "delta_rows": merge.delta_rows,
        "delta_replaced": merge.replaced,
        "delta_added": merge.added,
        "carried": merge.carried,
        "trimmed_groups": merge.trimmed,
        "expired_groups": merge.expired,
        "pages": ready.fetch.pages,
        "source_collected_at": (
            result.meta.source_collected_at.isoformat()
            if result.meta.source_collected_at is not None
            else ""
        ),
        "source_status": ready.fetch.source_status,
        "retired_other_version_keys": retired,
        "membership_verified": _verified_text(ready.membership_verified),
        "member_count": len(merge.members),
        "clock_epoch": ready.clock_epoch or "",
        **_signal_for_source(spec, ready.fetch.source_status, result.meta),
    }
    if upstream is not None:
        metadata[UPSTREAM_REQUESTS_METADATA_KEY] = upstream
    # 병합은 지난 시각을 떼므로 새 세대의 위치는 모두 유효하다 — 남은 것은 "비어 가는가"다(원천이
    # 새 회차를 내지 않으면 증분이 계속 교체해도 위치가 줄어든다).
    return _apply_served_health(
        metadata, spec, await _fresh_set_health(store, spec, result.meta.count)
    )


async def _fresh_set_health(
    store: ValkeyStateStore, spec: "WeatherStateJobSpec", count: int
) -> ForecastServedHealth | None:
    """방금 교체한(지난 시각이 없는) 예보 세대의 유효성. 최근 개수를 못 읽으면 ``None``(최선)."""
    try:
        recent = await store.recent_counts(spec.dataset.name)
    except StateStoreError:
        return None
    return ForecastServedHealth(
        count=count,
        valid=count,
        age_seconds=0.0,
        max_age_seconds=spec.dataset.max_age.total_seconds(),
        recent_max=max(recent, default=0),
        recent_counts=tuple(recent),
    )


def _signal_for_source(
    spec: WeatherStateJobSpec, source_status: str | None, served: GenerationMeta | None
) -> dict[str, Any]:
    """weather가 알린 집합 상태(``ok``·``stale``)를 상류 신호로.

    집합 상태를 알리지 않는 데이터셋(W1 위치 roster — weather가 늘 ``stale``을 싣는다)은 ``ok``로
    본다. 나이는 그때도 적재·재확인 시각으로 잰다.
    """
    reported = source_status if spec.dataset.reports_source_status else None
    state = UPSTREAM_STALE if reported == "stale" else UPSTREAM_OK
    return upstream_signal(
        state,
        served=served,
        alert_after=spec.stale_alert_after,
        now=datetime.now(UTC),
        basis=AGE_BASIS_LOADED,
    )


def _not_ready(
    spec: WeatherStateJobSpec,
    exc: BaseException,
    kind: str,
    served: GenerationMeta | None,
) -> dict[str, Any]:
    """상류 미준비로 이번 tick을 건너뛴 metadata(세대·cursor는 그대로)."""
    _LOGGER.warning(
        "weather %s 상류 미준비(%s) — 이번 tick을 건너뛴다: %s", spec.dataset.name, kind, exc
    )
    skipped: dict[str, Any] = {
        "dataset": spec.dataset.name,
        "skipped": "upstream_not_ready",
        "failure_kind": kind,
        "reason": str(exc)[:500],
        **upstream_signal(
            UPSTREAM_NOT_READY,
            served=served,
            alert_after=spec.stale_alert_after,
            basis=AGE_BASIS_LOADED,
            now=datetime.now(UTC),
            reason=kind,
        ),
    }
    observed = observed_upstream_requests()
    if observed is not None:
        skipped[UPSTREAM_REQUESTS_METADATA_KEY] = observed
    return skipped


def _verified_text(value: bool | None) -> str:
    return "" if value is None else "1" if value else "0"


async def load_weather_state(
    spec: WeatherStateJobSpec,
    *,
    settings: KorTravelMapSettings,
    run_id: str | None,
    allow_shrink: bool,
    store: ValkeyStateStore | None = None,
    deadline: float | None = None,
    full_resync: bool = False,
) -> dict[str, Any]:
    """한 데이터셋을 받아 Valkey 세대를 교체한다. 반환값은 op metadata다.

    ``store``를 넘기지 않으면 settings로 client를 만들고 끝나면 닫는다. ``deadline``
    (monotonic)을 넘기면 그 뒤로는 503 페이지 재시도를 시작하지 않는다(:func:`_run_deadline`).
    예보(``spec.delta``)는 :func:`forecast_sync_plan`이 증분을 고르면 증분을 병합하고, 그 증분을
    믿을 수 없으면 같은 run에서 전량으로 다시 받는다(ADR-122). ``full_resync``는 운영자 요청이다.
    """
    owned = store is None
    try:
        active = store if store is not None else ValkeyStateStore(make_valkey_client(settings))
    except StateStoreError as exc:
        raise _terminal(exc) from exc
    current: GenerationMeta | None = None
    served_health: ForecastServedHealth | None = None
    forecast = spec.delta is not None

    async def _served(metadata: dict[str, Any]) -> dict[str, Any]:
        """세대를 그대로 두고 끝나는 결과에 서비스 예보 세대의 유효성을 싣는다(최선)."""
        if not forecast or current is None:
            return metadata
        health = served_health
        if health is None:
            try:
                health = await forecast_served_health(
                    active, spec.dataset, current, now=datetime.now(UTC)
                )
            except StateStoreError as exc:
                _LOGGER.warning(
                    "weather %s 서비스 세대 유효성을 읽지 못했다: %r", spec.dataset.name, exc
                )
                return metadata
        return _apply_served_health(metadata, spec, health)

    try:
        async with active.load_lock(
            spec.dataset.name, ttl_seconds=weather_lock_ttl_seconds(spec)
        ) as acquired:
            if not acquired:
                return {"dataset": spec.dataset.name, "skipped": "locked"}
            current = await _current_meta_or_none(active, spec.dataset.name)
            started = datetime.now(UTC)
            plan: ForecastSyncPlan | None = None
            if spec.delta is not None:
                plan = forecast_sync_plan(
                    current,
                    now=started,
                    full_resync_hours=settings.weather_forecast_full_resync_hours,
                    allow_shrink=allow_shrink,
                    full_resync=full_resync,
                    full_refused_at=await active.full_refused_at(spec.dataset.name),
                )
            resync_reason = plan.reason if plan is not None else ""
            # 예보 전량은 If-None-Match를 보내지 않는다 — 304는 cursor·전량 시각을
            # 다시 잡지 못해, 증분을 거절한 뒤의 전량이 304로 끝나면 run마다
            # 거절 → 304가 되풀이된다(ADR-122 리뷰).
            etag = (
                current.source_etag
                if current is not None and not allow_shrink and spec.delta is None
                else None
            )
            lease_wait = (
                0.0
                if deadline is None
                else max(0.0, deadline - time.monotonic() - spec.read_budget_seconds)
            )
            async with active.shared_lease(
                WEATHER_EXPORT_LEASE,
                ttl_seconds=_WEATHER_EXPORT_LEASE_TTL_SECONDS,
                wait_seconds=lease_wait,
            ) as leased:
                if not leased:
                    return await _served(_not_ready(
                        spec,
                        WeatherExportNotReady(
                            f"다른 weather 상태 적재가 export를 읽고 있어 {lease_wait:.0f}초 안에 "
                            "읽기 자리를 잡지 못했다."
                        ),
                        "weather_export_busy",
                        current,
                    ))
                # 자리를 쥔 동안은 읽기 예산까지만 읽는다 — 느린 날 긴 순회가 자리를 run 상한까지
                # 쥐어 짧은 주기 데이터셋(current)을 굶기지 않게(적대 리뷰 2026-11-24).
                read_deadline = time.monotonic() + spec.read_budget_seconds
                if deadline is not None:
                    read_deadline = min(read_deadline, deadline)
                with (
                    counting_upstream_requests(),
                    sharing_run_retry_budget(),
                    _paging_deadline(read_deadline),
                ):
                    ready: _DeltaReady | None = None
                    if plan is not None and plan.since is not None and current is not None:
                        try:
                            ready = await _prepare_forecast_delta(
                                spec, active, current, plan.since, settings
                            )
                        except _DeltaUnavailable as exc:
                            _LOGGER.warning(
                                "weather %s 증분이 503이다 — 세대·cursor를 그대로 둔다: %s",
                                spec.dataset.name, exc,
                            )
                            unavailable: dict[str, Any] = {
                                "dataset": spec.dataset.name,
                                "unchanged": "delta_unavailable",
                                "sync_mode": "delta",
                                "generation": current.generation,
                                "since": plan.since.isoformat(),
                                **upstream_signal(
                                    UPSTREAM_NOT_READY,
                                    served=current,
                                    alert_after=spec.stale_alert_after,
                                    basis=AGE_BASIS_LOADED,
                                    now=datetime.now(UTC),
                                    reason="weather_delta_unavailable",
                                ),
                            }
                            observed = observed_upstream_requests()
                            if observed is not None:
                                unavailable[UPSTREAM_REQUESTS_METADATA_KEY] = observed
                            return await _served(unavailable)
                        except _FullResyncNeeded as exc:
                            resync_reason = exc.reason
                            _LOGGER.warning(
                                "weather %s 증분을 버리고 전량으로 다시 받는다(%s): %s",
                                spec.dataset.name, exc.reason, exc,
                            )
                        except Exception as exc:
                            _raise_terminal_if_weather_unrecoverable(exc)
                            kind = upstream_not_ready_kind(exc)
                            if kind is None:
                                raise
                            return await _served(_not_ready(spec, exc, kind, current))
                    if ready is not None:
                        upstream = observed_upstream_requests()
                        assert current is not None
                        assert plan is not None
                        return await _swap_forecast_delta(
                            spec,
                            active,
                            current,
                            ready,
                            run_id=run_id,
                            upstream=upstream,
                            plan_reason=plan.reason,
                        )
                    try:
                        collected = await spec.collect(settings, etag)
                    except Exception as exc:
                        _raise_terminal_if_weather_unrecoverable(exc)
                        kind = upstream_not_ready_kind(exc)
                        if kind is None:
                            raise
                        return await _served(_not_ready(spec, exc, kind, current))
                    upstream = observed_upstream_requests()
            if collected.fetch.not_modified:
                assert current is not None
                touched = await active.touch_checked(
                    spec.dataset.name, current.generation, datetime.now(UTC)
                )
                unchanged: dict[str, Any] = {
                    "dataset": spec.dataset.name,
                    "unchanged": "not_modified",
                    "generation": current.generation,
                    "checked": touched,
                    **_signal_for_source(
                        spec,
                        current.source_status,
                        replace(current, checked_at=datetime.now(UTC)) if touched else current,
                    ),
                }
                if upstream is not None:
                    unchanged[UPSTREAM_REQUESTS_METADATA_KEY] = upstream
                return unchanged
            # 전량 장부가 weather digest와 다르면 manifest에 Map이 받지 못한 행(미래 시각이 없는
            # 묶음)이 있다 — 이 사슬은 digest로 검증할 수 없다(ADR-122).
            full_verified: bool | None = None
            if forecast and collected.fetch.membership_digest is not None:
                full_verified = (
                    forecast_membership_digest(collected.members or {})
                    == collected.fetch.membership_digest
                )
                # "검증할 수 없다"(False)는 weather가 시간 필터로 뺀 행을 알리지 않고
                # (omitted_expired 없음) 실제로 뺐을 때(stale 페이지)만이다. 그 밖의 불일치는
                # 정의·계약 어긋남이라 False로 두면 검사가 조용히 꺼진다 — 모름(None)으로
                # 두어 다음 증분이 다시 전량을 받게 하고 오류로 남긴다(ADR-122 리뷰 M1).
                if not full_verified and (
                    collected.fetch.omitted_expired is not None
                    or collected.fetch.source_status != "stale"
                ):
                    _LOGGER.error(
                        "weather %s 전량 멤버십 digest가 weather와 다르다(omitted_expired=%s, "
                        "source_status=%s) — 정의·계약 어긋남 의심.",
                        spec.dataset.name,
                        collected.fetch.omitted_expired is not None,
                        collected.fetch.source_status,
                    )
                    full_verified = None
            if forecast and current is not None and not allow_shrink:
                # 비율 기준을 지금 서비스 중인 유효 위치 수까지만 요구한다 — 다 만료된 세대를
                # 지키려고 새 전량을 거부하지 않게(2026-12-09→12-12). 유효 위치가 기준 이상이면
                # 기준 그대로다.
                served_health = await forecast_served_health(
                    active, spec.dataset, current, now=datetime.now(UTC)
                )
            result = await active.swap(
                spec.dataset.name,
                collected.items,
                guard=spec.dataset.guard,
                source_collected_at=collected.fetch.source_collected_at,
                loaded_at=datetime.now(UTC),
                run_id=run_id,
                allow_shrink=allow_shrink,
                source_status=collected.fetch.source_status,
                source_etag=collected.fetch.etag,
                apply_guard=True,  # 전량은 언제나 거부 기준(D4)을 받는다
                require_base=None,
                # 예보 전량은 증분 사슬의 시작이다 — cursor와 전량 시각(run 시작)을
                # 세대와 함께 둔다.
                sync_mode="full" if forecast else None,
                sync_cursor=collected.fetch.next_since if forecast else None,
                full_synced_at=started if forecast else None,
                row_duplicates=collected.row_duplicates if forecast else None,
                members=collected.members,
                membership_verified=full_verified,
                clock_epoch=collected.fetch.clock_epoch,
                served_valid_count=(
                    served_health.valid if served_health is not None else None
                ),
            )
            try:
                retired = await active.retire_other_versions(spec.dataset.name)
            except StateStoreError:
                retired = -1
        metadata: dict[str, Any] = {
            "dataset": spec.dataset.name,
            "generation": result.meta.generation,
            "previous_generation": result.previous_generation or "",
            "count": result.meta.count,
            "geo_count": result.meta.geo_count,
            "duplicates": result.meta.duplicates,
            "row_duplicates": collected.row_duplicates,
            "source_rows": len(collected.fetch.rows),
            "pages": collected.fetch.pages,
            "baseline": result.baseline if result.baseline is not None else -1,
            "effective_floor": (
                result.effective_floor if result.effective_floor is not None else -1
            ),
            "source_collected_at": (
                result.meta.source_collected_at.isoformat()
                if result.meta.source_collected_at is not None
                else ""
            ),
            "source_status": collected.fetch.source_status,
            "guard_override": result.meta.guard_override,
            "retired_other_version_keys": retired,
            **_signal_for_source(spec, collected.fetch.source_status, result.meta),
        }
        if forecast:
            metadata["sync_mode"] = "full"
            metadata["resync_reason"] = resync_reason
            metadata["next_since"] = (
                collected.fetch.next_since.isoformat()
                if collected.fetch.next_since is not None
                else ""
            )
            metadata["full_synced_at"] = started.isoformat()
            metadata["membership_verified"] = _verified_text(full_verified)
            metadata["member_count"] = len(collected.members or {})
            metadata["clock_epoch"] = collected.fetch.clock_epoch or ""
            _LOGGER.info(
                "weather %s 전량(%s): %d곳, next_since=%s",
                spec.dataset.name, resync_reason, result.meta.count, metadata["next_since"],
            )
        if upstream is not None:
            metadata[UPSTREAM_REQUESTS_METADATA_KEY] = upstream
        if forecast:
            if served_health is not None:
                metadata["replaced_served_valid_count"] = served_health.valid
                metadata["replaced_served_expired"] = served_health.expired
            served_health = None  # 아래는 새 세대의 유효성이다
            metadata = _apply_served_health(
                metadata,
                spec,
                await _fresh_set_health(active, spec, result.meta.count),
                alert=not allow_shrink,
            )
        return metadata
    except StateSwapRefused as exc:
        details: dict[str, Any] = {
            "baseline": exc.baseline if exc.baseline is not None else -1,
            "effective_floor": exc.effective_floor if exc.effective_floor is not None else -1,
            "served_valid_count_at_refusal": (
                exc.served_valid_count if exc.served_valid_count is not None else -1
            ),
            "new_count": exc.new_count,
        }
        if forecast:
            # 전량만 미루고 증분 사슬은 잇는다 — 다음 tick의 forecast_sync_plan이 full_backoff로
            # 증분을 고르고, 증분 하나 이상·FULL_REFUSED_RETRY 뒤 전량을 다시 해 본다.
            refused_at = datetime.now(UTC)
            try:
                await active.mark_full_refused(
                    spec.dataset.name,
                    refused_at,
                    int(FULL_REFUSED_MAX_DEFER.total_seconds()),
                )
                details["full_retry_not_before"] = (refused_at + FULL_REFUSED_RETRY).isoformat()
            except StateStoreError as mark_exc:
                _LOGGER.warning(
                    "weather %s 전량 거부 표지를 쓰지 못했다(다음 tick이 다시 전량): %r",
                    spec.dataset.name, mark_exc,
                )
        return await _served(
            refused(
                dataset=spec.dataset.name,
                failure_kind=exc.failure_kind,
                description=str(exc),
                served=current,
                alert_after=spec.stale_alert_after,
                basis=AGE_BASIS_LOADED,
                now=datetime.now(UTC),
                details=details,
            )
        )
    except StateStoreError as exc:
        if exc.retryable:
            raise
        raise _terminal(exc) from exc
    finally:
        if owned:
            await active.client.aclose()


_OP_CONFIG: Final[dict[str, Field]] = {
    "allow_shrink": Field(
        bool,
        default_value=False,
        is_required=False,
        description=(
            "true면 비정상 집합 거부(ADR-114 D4)를 이번 한 번 넘긴다. 원천이 진짜로 줄었을 때만 "
            "쓴다 — 세대 meta에 guard_override=1로 남는다."
        ),
    ),
    "full_resync": Field(
        bool,
        default_value=False,
        is_required=False,
        description=(
            "true면 예보(W3) 증분 대신 이번 한 번 전량을 받는다(ADR-122). 거부 기준은 그대로 건다. "
            "예보가 아닌 데이터셋은 언제나 전량이라 영향이 없다."
        ),
    ),
}


def _run_deadline(context: OpExecutionContext, spec: WeatherStateJobSpec) -> float:
    """run 상한(``dagster/max_runtime``)에서 꼬리를 뺀 monotonic 시각.

    ``upstream_signal.run_deadline``에 맡긴다. run monitor는 step이 아니라 **run** 시작부터
    센다 — step 재시도가 이미 쓴 시간도 뺀다. 상한은 run의 실제 tag(없으면 spec)다. run 시작을
    모르면 지금부터 센다.
    """
    return run_deadline(context, spec.max_runtime_seconds, _WEATHER_RUN_TAIL_SECONDS)


def _build_job(spec: WeatherStateJobSpec) -> JobDefinition:
    # retry_policy를 달지 않는다 — Dagster는 retry policy가 있는 step이 run 상한 초과 취소로
    # 끝나도 재시도를 요청한다(2026-11-23 감사: 14일 100회). Valkey 연결 실패만 op가 직접
    # 재시도를 요청한다(upstream_signal.retry_state_store_outage).
    @op(
        name=f"{spec.job_name}_op",
        config_schema=_OP_CONFIG,
        description=spec.description,
    )
    async def _load_op(context: OpExecutionContext) -> dict[str, Any]:
        deadline = _run_deadline(context, spec)
        try:
            metadata = await load_weather_state(
                spec,
                settings=KorTravelMapSettings(),
                run_id=context.run_id,
                allow_shrink=bool(context.op_config.get("allow_shrink", False)),
                deadline=deadline,
                full_resync=bool(context.op_config.get("full_resync", False)),
            )
        except StateStoreError as exc:
            if exc.retryable:
                await retry_state_store_outage(context, exc, deadline=deadline)
            raise
        if metadata.get("skipped") == "locked":
            context.log.info("%s: 다른 적재가 잠금을 쥐고 있어 건너뛴다.", spec.dataset.name)
        report_upstream_signal(context, metadata)
        raise_if_stale(metadata)
        context.add_output_metadata(metadata)
        return metadata

    tags = {
        **WEATHER_STATE_JOB_TAGS,
        MAX_RUNTIME_SECONDS_TAG: str(spec.max_runtime_seconds),
        **run_priority_tags(spec.job_name),
    }

    # in-process executor — run 하나 = 프로세스 하나(step 자식 프로세스를 띄우지 않는다). 재시도
    # 대기는 op 안에서 한다(upstream_signal.retry_state_store_outage).
    @single_process_job(name=spec.job_name, tags=tags, description=spec.description)
    def _state_job() -> None:
        _load_op()

    return _state_job


WEATHER_STATE_JOBS: Final[tuple[JobDefinition, ...]] = tuple(
    _build_job(spec) for spec in WEATHER_STATE_SPECS
)

WEATHER_STATE_SCHEDULES: Final[tuple[ScheduleDefinition, ...]] = tuple(
    ScheduleDefinition(
        name=spec.schedule_name,
        job=job_definition,
        cron_schedule=cron_for_schedule(spec.schedule_name, spec.cron_schedule),
        execution_timezone=KST_TIMEZONE,
        default_status=default_schedule_status(spec.schedule_name),
        tags={**WEATHER_STATE_JOB_TAGS, MAX_RUNTIME_SECONDS_TAG: str(spec.max_runtime_seconds)},
        description=spec.description,
    )
    for spec, job_definition in zip(WEATHER_STATE_SPECS, WEATHER_STATE_JOBS, strict=True)
)
"""weather 상태 적재 schedule. 기본 RUNNING(``schedule_defaults``), ADR-114 W8 enable 완료."""
