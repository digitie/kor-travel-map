"""``kortravelmap.infra.valkey_state`` — Valkey 세대 교체 상태 저장소 (ADR-114).

transport(이후 weather)의 **현재 상태**를 Valkey(Redis 호환)에 데이터셋별 **세대** 단위로 담는다.
쓰는 쪽은 Map Dagster run 프로세스, 읽는 쪽은 Map API 프로세스다 — 같은 저장소를 보는 두 프로세스.
키 설계·교체 순서·거부 기준의 정본은 ADR-114 "구현 설계 — 1단계" D2~D5이고, 이 모듈은 그 구현이다.

- 세대 키는 쓰고 나면 바꾸지 않는다. 바꾸는 것은 ``{ds}:current`` 포인터이고, 그것은 Lua 스크립트
  하나(:data:`_FLIP_SCRIPT`)가 compare-and-set과 개수 검사를 한 뒤에만 바꾼다. 읽는 쪽은 포인터를
  한 번 읽고 그 세대의 키만 읽으므로 옛 세대와 새 세대가 섞여 보이는 순간이 없다.
- **세대가 있다는 표지는 ``meta`` 하나다.** 0건·좌표 없는 세대에는 ``items``·``geo`` 키가 없다.
- 쓰는 동안의 새 키는 build TTL을 단다 — 적재가 죽으면 아무도 가리키지 않는 키가 저절로 사라진다
  (Valkey는 ``noeviction``이라 스스로 치워야 한다). 교체 때 새 키의 TTL을 지우고 옛 세대 키에
  grace TTL을 건다. grace 동안 진행 중인 페이지 순회는 옛 세대로 끝난다.
- **세대 키는 Lua 스크립트 하나(:data:`_WRITE_GENERATION_SCRIPT`)로만 쓴다** — 쓰기와 build TTL이
  함께 적용되거나 둘 다 적용되지 않고, 그 세대가 이미 ``current``면(늦게 도착한 쓰기) 아무것도
  하지 않는다. 2026-12-04 운영 실측: 끊긴 pipeline이 ``HSET items``·``ZADD ids``만 남기고 뒤의
  ``EXPIRE``를 잃어 만료 없는 고아 세대 8개(16키, 약 7 MB)가 남아 있었다. 이미 남은 고아는
  적재 잠금을 잡을 때마다 :meth:`ValkeyStateStore.retire_orphan_generations`가 grace TTL로 거둔다.
- 원천이 비정상적으로 작은 집합을 주면 교체하지 않는다(:func:`evaluate_shrink_guard`) — 2026-10-23
  KREX 빈 응답이 돌발 106건을 한 번에 닫은 사고가 출처다.
- 값은 이미 직렬화된 문자열(JSON)이다. 이 모듈은 값의 모양을 모른다(``dto.transport_state``가
  안다).

교체 쓰기(세대 묶음·meta·포인터 교체·잠금 해제)의 일시 실패(연결·timeout)는 그 자리에서
작업마다 :data:`DEFAULT_WRITE_RETRIES`번(1·2·4초), 교체마다
:data:`WRITE_RETRY_BUDGET_SECONDS` 안에서 다시 한다. 응답만 잃은 포인터 교체는
compare-and-set이 이 세대를 돌려주면 성공으로 본다(2026-11-07 n150 디스크 대기).

Valkey 오류는 :class:`StateStoreUnavailable`(연결·timeout — 재시도 가능)과
:class:`StateStoreOutOfMemory`(``noeviction`` 쓰기 거부 — 재시도로 안 풀림)로 올린다. 읽는 쪽은 둘
다 503이다. 메시지에 URL·비밀번호를 싣지 않는다.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import logging
import math
import random
import re
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Final, TypeVar, cast

from kortravelcommon.backoff import exponential_delay
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import DataError, OutOfMemoryError, RedisError, ResponseError

from kortravelmap.settings import KorTravelMapSettings

__all__ = [
    "DEFAULT_BUILD_TTL_SECONDS",
    "DEFAULT_RETIRE_GRACE_SECONDS",
    "GEO_LAT_LIMIT",
    "DatasetRead",
    "RECENT_COUNTS_WINDOW",
    "STATE_KEY_NAMESPACE",
    "STATE_KEY_PREFIX",
    "STATE_SCHEMA_VERSIONS",
    "GenerationMeta",
    "JoinCounts",
    "ShrinkGuard",
    "StateGenerationExpired",
    "StateItem",
    "StateNotLoaded",
    "StateStoreError",
    "StateStoreNotConfigured",
    "StateStoreOutOfMemory",
    "StateStoreUnavailable",
    "StateSwapConflict",
    "StateSwapRefused",
    "SwapResult",
    "ValkeyStateStore",
    "effective_shrink_floor",
    "evaluate_shrink_guard",
    "make_valkey_client",
    "state_key",
    "state_key_prefix",
    "state_schema_version",
]

_LOGGER = logging.getLogger(__name__)

STATE_KEY_NAMESPACE: Final[str] = "ktm:state"
"""모든 버전의 상태 키가 공유하는 이름공간. 다른 버전
정리(:meth:`ValkeyStateStore.retire_other_versions`)의 범위."""

STATE_KEY_PREFIX: Final[str] = f"{STATE_KEY_NAMESPACE}:v1"
"""기본 값 스키마 버전(``v1``)의 키 접두사. 버전은 **데이터셋마다** 정한다 —
:data:`STATE_SCHEMA_VERSIONS`에 없는 데이터셋이 이 버전이다(ADR-114 D2, 2026-12-02 개정)."""

STATE_SCHEMA_VERSIONS: Final[Mapping[str, int]] = MappingProxyType(
    {
        # ADR-136(2026-12-02): RestAreaState.fuel_link 추가, RestAreaFuelPriceState.match_key →
        # std_rest_code·route_code. 배포·되돌리기는 docs/etl/rest-area-fuel-link.md §4.
        "transport.rest_areas": 2,
        "transport.rest_area_fuel_prices": 2,
    }
)
"""값 모양이 바뀐 데이터셋의 값 스키마 버전. 값 모양이 바뀐 데이터셋**만** 올린다 — 전역으로 올리면
모든 데이터셋(weather 포함)이 다시 채워질 때까지 비어 보인다. 버전은 내리지 않는다."""


def state_schema_version(dataset: str) -> int:
    """데이터셋의 값 스키마 버전(기본 1)."""
    return STATE_SCHEMA_VERSIONS.get(dataset, 1)


def state_key_prefix(dataset: str) -> str:
    """데이터셋의 키 접두사 ``ktm:state:v{N}``."""
    return f"{STATE_KEY_NAMESPACE}:v{state_schema_version(dataset)}"

DEFAULT_BUILD_TTL_SECONDS: Final[int] = 7_200
"""쓰는 중인 세대 키와 적재 잠금의 TTL. 적재 하나가 이보다 오래 걸리면 교체가 거부된다."""

ORPHAN_SWEEP_TIMEOUT_SECONDS: Final[float] = 30.0
"""적재 잠금 직후 고아 정리의 상한. 데이터셋 키는 수십 개라 보통 1초 안이다."""

DEFAULT_RETIRE_GRACE_SECONDS: Final[int] = 900
"""교체로 물러난 세대 키가 더 살아 있는 시간 — 진행 중인 읽기·페이지 순회가 끝날 시간."""

RECENT_COUNTS_WINDOW: Final[int] = 6
"""거부 기준으로 쓰는 최근 교체 개수(ADR-114 D4)."""

_WRITE_BATCH: Final[int] = 500
"""pipeline 하나에 싣는 엔티티 수."""

DEFAULT_WRITE_RETRIES: Final[int] = 3
"""교체 쓰기 하나(세대 묶음·meta·포인터 교체·잠금 해제)가 일시 실패(연결·timeout)했을 때
그 자리에서 다시 하는 횟수. step 재시도는 원천을 처음부터 다시 받으므로 디스크 대기 같은
짧은 정지는 여기서 넘긴다(2026-11-07 n150)."""

DEFAULT_WRITE_RETRY_BASE_DELAY_SECONDS: Final[float] = 1.0
"""재시도 대기의 기준. 1·2·4초로 늘어난다(:data:`WRITE_RETRY_MAX_DELAY_SECONDS` 상한)."""

WRITE_RETRY_MAX_DELAY_SECONDS: Final[float] = 8.0
"""재시도 대기 한 번의 상한."""

WRITE_RETRY_BUDGET_SECONDS: Final[float] = 30.0
"""교체 하나(또는 잠금 해제 하나)가 재시도에 쓸 수 있는 시간 — 실패한 시도의 시간과 대기의
합. 묶음마다 횟수가 새로 시작해도 교체 전체가 run 상한(``dagster/max_runtime``)을 넘겨
끌려가지 않게 한다. 다 쓰면 마지막 실패를 올리고 step 재시도에 넘긴다."""


@dataclass
class _RetryBudget:
    """교체 하나의 재시도 예산(:data:`WRITE_RETRY_BUDGET_SECONDS`)."""

    seconds_left: float = WRITE_RETRY_BUDGET_SECONDS

_retry_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
"""재시도 대기(테스트가 바꾼다)."""

GEO_LAT_LIMIT: Final[float] = 85.05112878
"""Valkey GEO가 받는 위도 절댓값 상한. 넘는 좌표는 GEO에 넣지 않는다(값에는 남는다)."""

_GEN_KEY_NAMES: Final[tuple[str, ...]] = ("meta", "items", "ids", "geo", "lookup", "members")
"""세대 키. ``members``는 예보 멤버십 장부(ADR-122) — 다른 데이터셋에는 없다
(0건 세대의 빈 키처럼)."""

_GENERATION_RE: Final[re.Pattern[str]] = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}")
"""세대 id 모양(``YYYYMMDDTHHMMSSZ-{난수 8 hex}``, :meth:`ValkeyStateStore.swap`이 만든다)."""


_T = TypeVar("_T")


async def _resolve(value: Awaitable[_T] | _T) -> _T:
    """redis-py 일부 명령은 sync·async 겸용 타입(``Awaitable[T] | T``)으로 선언돼 있다.

    async client에서는 언제나 awaitable이지만 타입이 그것을 말하지 않아 ``await``를 거부한다.
    """
    if inspect.isawaitable(value):
        return cast("_T", await value)
    return value


# -- 오류 ----------------------------------------------------------------------


class StateStoreError(RuntimeError):
    """상태 저장소 실패의 공통 부모. ``failure_kind``·``retryable``은 provider 예외와 같은
    규약이다."""

    failure_kind: str = "state_store_error"
    retryable: bool = False


class StateStoreUnavailable(StateStoreError):
    """Valkey에 닿지 못했거나(연결·timeout·인증) 저장소 상태가 규약과 다르다."""

    failure_kind = "state_store_unavailable"
    retryable = True


class StateStoreNotConfigured(StateStoreUnavailable):
    """``KOR_TRAVEL_MAP_VALKEY_URL``이 없다. 설정을 넣어야 풀린다."""

    failure_kind = "state_store_not_configured"
    retryable = False


class StateStoreOutOfMemory(StateStoreUnavailable):
    """Valkey가 ``maxmemory``에 닿아 쓰기를 거부했다(``noeviction``). 기다려서는 풀리지 않는다."""

    failure_kind = "state_store_oom"
    retryable = False


class StateSwapRefused(StateStoreError):
    """새 집합이 비었거나 최근 세대보다 비정상적으로 작아 교체하지 않았다(ADR-114 D4)."""

    failure_kind = "state_swap_refused"

    def __init__(
        self,
        message: str,
        *,
        baseline: int | None,
        new_count: int,
        effective_floor: int | None = None,
        served_valid_count: int | None = None,
    ) -> None:
        super().__init__(message)
        self.baseline = baseline
        """최근 교체 창의 최대값(첫 적재면 ``None``)."""
        self.new_count = new_count
        self.effective_floor = effective_floor
        """실제로 비교한 하한(:func:`effective_shrink_floor`)."""
        self.served_valid_count = served_valid_count


class StateSwapConflict(StateStoreError):
    """교체 직전 검사가 어긋났다 — 포인터가 바뀌었거나(동시 교체) 새 세대 키가 빠졌다.

    포인터는 그대로이고 쓰던 키는 지운다(실패하면 build TTL로 사라진다). 다음 적재가 다시 한다.
    """

    failure_kind = "state_swap_conflict"


class StateNotLoaded(LookupError):
    """이 데이터셋은 아직 한 번도 교체되지 않았다(포인터가 없다)."""


class StateGenerationExpired(LookupError):
    """요청한 세대가 없다(교체 뒤 grace가 지났거나 받지 않는 세대다). 처음부터 다시 읽어야 한다."""


# -- 순수 판정 -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ShrinkGuard:
    """비정상 집합 거부 기준(ADR-114 D4)."""

    min_ratio: float
    """기준(최근 최대) 대비 새 집합이 넘어야 하는 비율."""
    baseline_min: int
    """기준이 이 값 이상일 때만 비율을 본다 — 작은 집합의 자연 변동을 막지 않는다."""
    min_count: int = 0
    """절대 하한. 첫 적재·볼륨 유실 뒤에도 적용된다. 0이면 없음."""
    allow_empty_below_baseline: bool = False
    """기준이 ``baseline_min`` 미만이면 0건도 받는다(돌발처럼 0건이 정상일 수 있는 집합)."""

    def __post_init__(self) -> None:
        if not 0.0 < self.min_ratio <= 1.0:
            raise ValueError("min_ratio는 (0, 1] 범위여야 한다.")
        if self.baseline_min < 1 or self.min_count < 0:
            raise ValueError("baseline_min은 1 이상, min_count는 0 이상이어야 한다.")


def effective_shrink_floor(
    recent_counts: Sequence[int], guard: ShrinkGuard, served_valid_count: int | None = None
) -> int:
    """0건이 아닌 새 집합이 넘어야 하는 개수(이 값 미만이면 거부).

    기본은 ``max(절대 하한, ceil(최근 최대 × 비율))``이다(최근 최대가 ``baseline_min`` 이상일 때만
    비율을 본다). ``served_valid_count``는 지금 서비스 세대에서 **아직 유효한** 항목 수다(예보: 미래
    시각이 남은 위치). 있으면 비율 기준을 그 수까지만 요구한다 — **지금 서비스하는 것보다 나빠지지
    않는 집합은 거부하지 않는다.** 다 만료된 세대(0)를 지키려고 새 집합을 거부하면 지키는 것이 없다
    (2026-12-09→12-12 예보 59시간 만료 사고).

    - 서비스 세대의 유효 항목이 비율 기준 이상이면 기준은 그대로다 — 깨진 상류의 작은 집합은 여전히
      거부한다.
    - 비율 기준 아래로 받아들인 집합은 지금 서비스 중인 유효 항목 이상이므로 전량을 나눠 받아
      106 → 27 → 7 → 0처럼 줄일 수 없다(줄어드는 것은 시각 경과뿐이다).
    - 절대 하한은 언제나 건다. ``None``이면 예전 그대로다(유효 수를 모르거나 따지지 않는 데이터셋).
    """
    recent_max = max(recent_counts, default=0)
    floor = guard.min_count
    if recent_max >= guard.baseline_min:
        ratio_floor = math.ceil(recent_max * guard.min_ratio)
        if served_valid_count is not None:
            ratio_floor = min(ratio_floor, max(0, served_valid_count))
        floor = max(floor, ratio_floor)
    return floor


def evaluate_shrink_guard(
    recent_counts: Sequence[int],
    new_count: int,
    guard: ShrinkGuard,
    *,
    allow_shrink: bool = False,
    served_valid_count: int | None = None,
) -> str | None:
    """교체를 거부할 이유를 돌려준다. 받아들이면 ``None``.

    ``recent_counts``는 최근 교체된 세대들의 개수다(비면 첫 적재). 기준은 그 **최대값**이다 — 직전
    하나와만 비교하면 106 → 27 → 7 → 0처럼 나눠 줄어드는 것을 막지 못한다. ``served_valid_count``가
    있으면 비율 기준을 지금 서비스 중인 유효 항목 수까지만 요구한다(:func:`effective_shrink_floor`).
    0건 판정(``allow_empty_below_baseline``)은 언제나 최근 최대 그대로로 본다. 절대 하한
    (``min_count``)은 언제나 건다. ``allow_shrink``(운영자 run config)는 모든 거부를 넘긴다.
    """
    if new_count < 0:
        raise ValueError("new_count는 음수일 수 없다.")
    if allow_shrink:
        return None
    if new_count < guard.min_count:
        return f"새 집합 {new_count}건이 절대 하한 {guard.min_count}건 미만이다."
    recent_max = max(recent_counts, default=0)
    if new_count == 0:
        if guard.allow_empty_below_baseline and recent_max < guard.baseline_min:
            return None
        return f"새 집합이 0건이다(최근 최대 {recent_max}건)."
    floor = effective_shrink_floor(recent_counts, guard, served_valid_count)
    if new_count < floor:
        served = (
            ""
            if served_valid_count is None
            else f", 서비스 세대 유효 {served_valid_count}건"
        )
        return (
            f"새 집합 {new_count}건이 기준 {floor}건 미만이다(최근 최대 {recent_max}건의 "
            f"{guard.min_ratio:.0%}{served})."
        )
    return None


# -- 모양 ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StateItem:
    """세대에 넣을 엔티티 하나."""

    id: str
    value: str
    coord: tuple[float, float] | None = None
    """``(lon, lat)``. 있고 GEO 범위 안이면 GEO 인덱스에 넣는다."""
    lookup_keys: tuple[str, ...] = ()
    """보조 키(예: 휴게소 유가 매칭 키) → ``id``. 같은 보조 키는 먼저 온 엔티티가 갖는다."""


@dataclass(frozen=True, slots=True)
class JoinCounts:
    """다른 데이터셋과 잇는 비율(ADR-136, 휴게소 유가 ↔ 휴게소). 세대 meta에 함께 적는다.

    ``total``개 중 ``matched``개가 이어졌고 ``ambiguous``개는 후보가 있으나 잇지 않았다. 나머지는
    잇지 못한 것이다. ``min_rate``는 적재 때의 경보 하한(설정)이다 — 읽는 쪽이 같은 기준으로
    판정하게 세대에 함께 둔다.
    """

    total: int
    matched: int
    ambiguous: int
    min_rate: float
    measured_at: datetime
    basis_generation: str | None = None
    """잴 때 쓴 상대 데이터셋 세대(휴게소 세대). 같은 세대로 다시 잰 하한 미만은 경보를 되풀이하지
    않는다."""

    @property
    def unmatched(self) -> int:
        return max(0, self.total - self.matched - self.ambiguous)

    @property
    def rate(self) -> float:
        return self.matched / self.total if self.total else 0.0

    @property
    def below_min(self) -> bool:
        return self.matched == 0 or self.rate < self.min_rate

    def meta_fields(self) -> dict[str, str]:
        return {
            "join_total": str(self.total),
            "join_matched": str(self.matched),
            "join_ambiguous": str(self.ambiguous),
            "join_min_rate": repr(float(self.min_rate)),
            "join_measured_at": _iso(self.measured_at),
            "join_basis_generation": self.basis_generation or "",
        }


@dataclass(frozen=True, slots=True)
class GenerationMeta:
    """세대 하나의 신선도·크기(ADR-114 D5)."""

    dataset: str
    generation: str
    count: int
    geo_count: int
    lookup_count: int
    duplicates: int
    source_collected_at: datetime | None
    loaded_at: datetime
    run_id: str | None
    guard_override: bool
    source_status: str | None = None
    """원천이 알린 집합 상태(weather ``ok``·``stale``, ADR-114 2단계 W4). 1단계 세대와 원천이
    알리지 않는 데이터셋은 ``None``."""
    source_etag: str | None = None
    """원천 첫 페이지의 ETag(weather, ADR-114 W3). 다음 적재가 ``If-None-Match``로 보낸다."""
    checked_at: datetime | None = None
    """원천이 304(바뀌지 않음)로 답해 교체 없이 다시 확인한 마지막 시각(ADR-114 W3)."""
    sync_mode: str | None = None
    """이 세대를 만든 방식 — ``full``(원천 전량)·``delta``(직전 세대 + 원천 증분, ADR-122).
    증분을 쓰지 않는 데이터셋과 옛 세대는 ``None``."""
    sync_cursor: datetime | None = None
    """이 세대까지 반영한 원천 증분 cursor(weather W3 ``next_since``). 다음 적재의 ``since``다 —
    세대와 같은 meta에 있어 포인터 교체와 함께만 전진한다(ADR-122)."""
    full_synced_at: datetime | None = None
    """이 세대가 이어 온 마지막 **전량** 적재의 시작 시각. 주기 재동기화의 기준(ADR-122)."""
    row_duplicates: int | None = None
    """원천 집합에서 같은 위치 안 같은 묶음이 두 번 와 버린 행 수(weather 예보). 0이 아니면 증분이
    전량의 "첫 행" 선택을 재현할 수 없다(ADR-122)."""
    member_count: int | None = None
    """멤버십 장부(``members`` 키) 크기. 장부 이전 코드가 쓴 세대는 ``None``(ADR-122)."""
    membership_verified: bool | None = None
    """장부 digest가 원천 ``membership_digest``와 같았는가. ``False``면 원천 manifest에 Map이 볼 수
    없는 행(미래 시각이 없는 묶음)이 있어 검증할 수 없는 사슬이다. 원천이 digest를 주지 않으면
    ``None``(ADR-122)."""
    clock_epoch: str | None = None
    """원천 publication clock epoch(weather ``meta.clock_epoch``). 바뀌면 cursor를 믿지 않는다."""
    join: JoinCounts | None = None
    """다른 데이터셋과 잇는 비율(휴게소 유가, ADR-136). 재지 않는 데이터셋·옛 세대는 ``None``."""


@dataclass(frozen=True, slots=True)
class DatasetRead:
    """:meth:`ValkeyStateStore.read_many`의 데이터셋 하나 결과."""

    dataset: str
    status: str
    """``ok``·``not_loaded``·``unavailable``."""
    meta: GenerationMeta | None
    values: list[bytes | None]
    """요청한 id 순서. 없는 id는 ``None``."""


@dataclass(frozen=True, slots=True)
class SwapResult:
    meta: GenerationMeta
    previous_generation: str | None
    baseline: int | None
    """최근 교체 창의 최대값. 첫 적재면 ``None``."""
    effective_floor: int | None = None
    """거부 검사에 실제로 쓴 하한(:func:`effective_shrink_floor`)."""


def state_key(dataset: str, *parts: str) -> str:
    """``ktm:state:v{N}:{dataset}:{parts...}``(N = 데이터셋 버전).

    비었거나 ``:``가 든 성분은 받지 않는다.
    """
    if not dataset or ":" in dataset or any(not part or ":" in part for part in parts):
        raise ValueError(f"상태 키 성분이 비었거나 ':'를 포함한다: {dataset!r} {parts!r}")
    return ":".join((state_key_prefix(dataset), dataset, *parts))


def _key_version(key: str) -> int | None:
    """``ktm:state:v{N}:…``의 N. 형식이 다르면 ``None``(건드리지 않는다)."""
    head = f"{STATE_KEY_NAMESPACE}:v"
    if not key.startswith(head):
        return None
    digits = key[len(head) :].split(":", 1)[0]
    return int(digits) if digits.isdigit() else None


def _flat_pairs(pairs: Iterable[tuple[Any, Any]]) -> list[Any]:
    """``[(a, b), …]`` → ``[a, b, …]``(HSET 필드·값, ZADD 점수·멤버)."""
    return [part for pair in pairs for part in pair]


def _glob_escape(text: str) -> str:
    """SCAN ``MATCH`` glob의 특수 문자(``*?[]\\``)를 글자 그대로로."""
    return "".join(f"\\{ch}" if ch in "*?[]\\" else ch for ch in text)


def _gen_keys(dataset: str, generation: str) -> dict[str, str]:
    return {name: state_key(dataset, generation, name) for name in _GEN_KEY_NAMES}


def _geo_ok(coord: tuple[float, float]) -> bool:
    lon, lat = coord
    return (
        math.isfinite(lon)
        and math.isfinite(lat)
        and -180.0 <= lon <= 180.0
        and -GEO_LAT_LIMIT <= lat <= GEO_LAT_LIMIT
    )


def _iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("상태 메타 시각에는 timezone이 있어야 한다.")
    return value.astimezone(UTC).isoformat()


def _text(value: Any) -> str:
    # 깨진 바이트도 예외 없이 문자열로 — 없는 세대 이름이 되어 정상 경로(409·503)로 떨어진다.
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)


def _parse_join(fields: Mapping[str, str]) -> JoinCounts | None:
    total = fields.get("join_total") or ""
    if not total:
        return None
    measured = datetime.fromisoformat(fields["join_measured_at"])
    if measured.utcoffset() is None:
        raise ValueError("timezone이 없는 시각")
    return JoinCounts(
        total=int(total),
        matched=int(fields["join_matched"]),
        ambiguous=int(fields["join_ambiguous"]),
        min_rate=float(fields["join_min_rate"]),
        measured_at=measured,
        basis_generation=fields.get("join_basis_generation") or None,
    )


def _parse_meta(dataset: str, generation: str, raw: dict[Any, Any]) -> GenerationMeta:
    fields = {_text(key): _text(value) for key, value in raw.items()}
    try:
        source = fields.get("source_collected_at") or ""
        run_id = fields.get("run_id") or ""
        loaded_at = datetime.fromisoformat(fields["loaded_at"])
        source_at = datetime.fromisoformat(source) if source else None
        checked = fields.get("checked_at") or ""
        checked_at = datetime.fromisoformat(checked) if checked else None
        cursor = fields.get("sync_cursor") or ""
        sync_cursor = datetime.fromisoformat(cursor) if cursor else None
        full = fields.get("full_synced_at") or ""
        full_synced_at = datetime.fromisoformat(full) if full else None
        row_dups = fields.get("row_duplicates") or ""
        member_count = fields.get("member_count") or ""
        verified = fields.get("membership_verified") or ""
        join = _parse_join(fields)
        if any(
            value is not None and value.utcoffset() is None
            for value in (loaded_at, source_at, checked_at, sync_cursor, full_synced_at)
        ):
            raise ValueError("timezone이 없는 시각")
        return GenerationMeta(
            dataset=dataset,
            generation=generation,
            count=int(fields["count"]),
            geo_count=int(fields["geo_count"]),
            lookup_count=int(fields["lookup_count"]),
            duplicates=int(fields.get("duplicates", "0")),
            source_collected_at=source_at,
            loaded_at=loaded_at,
            run_id=run_id or None,
            guard_override=fields.get("guard_override") == "1",
            source_status=fields.get("source_status") or None,
            source_etag=fields.get("source_etag") or None,
            checked_at=checked_at,
            sync_mode=fields.get("sync_mode") or None,
            sync_cursor=sync_cursor,
            full_synced_at=full_synced_at,
            row_duplicates=int(row_dups) if row_dups else None,
            member_count=int(member_count) if member_count else None,
            membership_verified={"1": True, "0": False}.get(verified),
            clock_epoch=fields.get("clock_epoch") or None,
            join=join,
        )
    except (KeyError, ValueError) as exc:
        raise StateStoreUnavailable(
            f"상태 메타가 깨졌다: {dataset}/{generation} ({type(exc).__name__})"
        ) from exc


# KEYS[1]=current KEYS[2]=previous KEYS[3]=recent_counts
# KEYS[4..9]=새 세대 meta·items·ids·geo·lookup·members, KEYS[10..]=물러날 직전 세대 키.
# ARGV[1]=기대하는 지금 세대(''=없음) ARGV[2]=새 세대 ARGV[3]=grace 초 ARGV[4]=recent 창 크기
# ARGV[5]='1'이면 recent_counts를 비우고 새 개수 하나로 시작한다
#   (운영자 allow_shrink — 한 번이면 충분해야 한다).
# ARGV[6]='0'이면 recent_counts를 건드리지 않는다(거부 기준을 적용하지 않은 증분 교체, ADR-122 —
#   거부 기준 창은 원천 전량의 개수만 담는다).
# 반환: {1, 직전} 교체됨 · {0, 지금 포인터} 포인터가 바뀌었다 ·
#   {-1, 어긋난 키 이름} 새 세대 검사 실패.
_FLIP_SCRIPT: Final[str] = """
local current = redis.call('GET', KEYS[1])
if not current then current = '' end
if current ~= ARGV[1] then return {0, current} end
if redis.call('EXISTS', KEYS[4]) == 0 then return {-1, 'meta'} end
local count = tonumber(redis.call('HGET', KEYS[4], 'count'))
local geo = tonumber(redis.call('HGET', KEYS[4], 'geo_count'))
local lookup = tonumber(redis.call('HGET', KEYS[4], 'lookup_count'))
if count == nil or geo == nil or lookup == nil then return {-1, 'meta'} end
if redis.call('HLEN', KEYS[5]) ~= count then return {-1, 'items'} end
if redis.call('ZCARD', KEYS[6]) ~= count then return {-1, 'ids'} end
if redis.call('ZCARD', KEYS[7]) ~= geo then return {-1, 'geo'} end
if redis.call('HLEN', KEYS[8]) ~= lookup then return {-1, 'lookup'} end
local members = tonumber(redis.call('HGET', KEYS[4], 'member_count')) or 0
if redis.call('HLEN', KEYS[9]) ~= members then return {-1, 'members'} end
for i = 4, 9 do redis.call('PERSIST', KEYS[i]) end
redis.call('SET', KEYS[1], ARGV[2])
if current ~= '' then redis.call('SET', KEYS[2], current) else redis.call('DEL', KEYS[2]) end
if ARGV[6] ~= '0' then
  if ARGV[5] == '1' then redis.call('DEL', KEYS[3]) end
  redis.call('LPUSH', KEYS[3], count)
  redis.call('LTRIM', KEYS[3], 0, tonumber(ARGV[4]) - 1)
end
for i = 10, #KEYS do redis.call('EXPIRE', KEYS[i], tonumber(ARGV[3])) end
return {1, current}
"""

# KEYS[1]=current KEYS[2]=그 세대 meta. ARGV[1]=세대, ARGV[2..]=필드·값 쌍.
# 포인터가 그 세대일 때만 meta 필드들을 바꾼다(잇는 비율, ADR-136).
_TOUCH_FIELDS_SCRIPT: Final[str] = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if redis.call('EXISTS', KEYS[2]) == 0 then return 0 end
for i = 2, #ARGV, 2 do redis.call('HSET', KEYS[2], ARGV[i], ARGV[i + 1]) end
return 1
"""

# KEYS[1]=current KEYS[2]=그 세대 meta. ARGV[1]=세대 ARGV[2]=checked_at(ISO).
# 포인터가 그 세대일 때만 meta의 checked_at을 바꾼다(그 사이 교체됐으면 아무것도 하지 않는다).
_TOUCH_SCRIPT: Final[str] = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if redis.call('EXISTS', KEYS[2]) == 0 then return 0 end
redis.call('HSET', KEYS[2], 'checked_at', ARGV[2])
return 1
"""

# KEYS[1]=current KEYS[2..]=그 세대 키. ARGV[1]=세대. 포인터가 그 세대일 때만 만료를 지운다.
_PERSIST_IF_CURRENT_SCRIPT: Final[str] = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
for i = 2, #KEYS do redis.call('PERSIST', KEYS[i]) end
return 1
"""

# KEYS[1]=current KEYS[2]=세대 키. ARGV[1]=그 키의 세대 ARGV[2]=grace 초.
# 그 세대가 지금 포인터가 아니고 키에 만료가 없을 때만 grace TTL을 건다(1). 포인터 확인과 만료를
# 한 스크립트에서 하므로 그 사이 교체가 끼어 새 current 세대를 만료시키는 일이 없다.
_RETIRE_ORPHAN_SCRIPT: Final[str] = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return 0 end
if redis.call('TTL', KEYS[2]) ~= -1 then return 0 end
return redis.call('EXPIRE', KEYS[2], tonumber(ARGV[2]))
"""

# 세대 키 쓰기(쓰는 동안의 유일한 경로). KEYS[1]=current KEYS[2..]=쓸 세대 키.
# ARGV[1]=세대 ARGV[2]=build TTL 초. ARGV[3..]=명령 묶음 반복 — 명령(HSET·ZADD·GEOADD),
# 대상 키 번호(KEYS 안), 인자 수 n, 인자 n개.
# - 그 세대가 이미 current면 아무것도 하지 않는다(0): timeout난 앞선 시도가 교체 뒤에 늦게 도착해도
#   서비스 세대에 build TTL을 다시 걸지 못한다(걸리면 2시간 뒤 meta가 사라져 데이터셋이 멈춘다).
# - 아니면 쓰고 쓴 키 전부에 build TTL을 건다(1). 스크립트는 원자적이라 끊긴 연결이 TTL 없는 키를
#   남기지 않는다(종전 pipeline의 고아 — T-STATE-VALKEY-GEN-LEAK).
# - unpack 상한(Lua 스택) 때문에 인자를 900개(2·3의 배수 — HSET·ZADD 쌍, GEOADD 셋)씩 나눠 부른다.
_WRITE_GENERATION_SCRIPT: Final[str] = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return 0 end
local i = 3
while i <= #ARGV do
  local cmd = ARGV[i]
  if cmd ~= 'HSET' and cmd ~= 'ZADD' and cmd ~= 'GEOADD' then
    return redis.error_reply('ERR state write: unsupported command')
  end
  local key = KEYS[tonumber(ARGV[i + 1])]
  local first = i + 3
  local last = first + tonumber(ARGV[i + 2]) - 1
  local s = first
  while s <= last do
    local e = math.min(s + 899, last)
    redis.call(cmd, key, unpack(ARGV, s, e))
    s = e + 1
  end
  i = last + 1
end
for k = 2, #KEYS do redis.call('EXPIRE', KEYS[k], tonumber(ARGV[2])) end
return 1
"""

_RELEASE_LOCK_SCRIPT: Final[str] = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""

# KEYS[1]=자리 키. ARGV[1]=token ARGV[2]=ms. 내 token일 때만 만료를 늘린다.
_RENEW_LEASE_SCRIPT: Final[str] = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('PEXPIRE', KEYS[1], ARGV[2]) end
return 0
"""

_lease_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
"""공용 읽기 자리 대기(테스트가 바꾼다)."""


# -- client --------------------------------------------------------------------


def make_valkey_client(settings: KorTravelMapSettings) -> Redis:
    """settings로 async client를 만든다. 연결은 첫 명령 때 맺는다(지연).

    URL이 비어 있으면 :class:`StateStoreNotConfigured`. 재시도는 끈다 — redis-py 기본 재시도는
    연결 상한을 몇 배로 늘려 "Valkey가 꺼지면 곧바로 503"을 깬다(ADR-114 D6). 응답은 bytes로
    받는다.
    """
    secret = settings.valkey_url
    url = secret.get_secret_value().strip() if secret is not None else ""
    if not url:
        raise StateStoreNotConfigured(
            "상태 저장소에는 KOR_TRAVEL_MAP_VALKEY_URL이 필요하다(ADR-114)."
        )
    try:
        return Redis.from_url(
            url,
            socket_connect_timeout=settings.valkey_connect_timeout_seconds,
            socket_timeout=settings.valkey_socket_timeout_seconds,
            decode_responses=False,
            retry=Retry(NoBackoff(), 0),
        )
    except ValueError:
        # 파서 메시지에 URL 조각(비밀번호 일부)이 실릴 수 있다 — 원 예외를 잇지 않는다.
        raise StateStoreNotConfigured(
            "KOR_TRAVEL_MAP_VALKEY_URL 형식이 올바르지 않다(redis://:password@host:port/db)."
        ) from None


@asynccontextmanager
async def _unavailable_on_error(what: str) -> AsyncIterator[None]:
    """Valkey 오류를 상태 저장소 오류로 바꾼다. URL·비밀번호는 메시지에 싣지 않는다."""
    try:
        yield
    except ResponseError as exc:
        # redis-py는 "OOM …" 응답을 OutOfMemoryError로 올리며 접두사를 떼어 낸다.
        if isinstance(exc, OutOfMemoryError) or str(exc).startswith("OOM"):
            raise StateStoreOutOfMemory(
                f"Valkey {what} 실패: maxmemory 도달(noeviction 쓰기 거부)"
            ) from exc
        # 그 밖의 응답 오류(WRONGTYPE·NOSCRIPT·인자 오류)는 기다려도 풀리지 않는다.
        raise StateStoreError(f"Valkey {what} 실패: {type(exc).__name__}") from exc
    except DataError as exc:
        # 클라이언트 쪽 입력 오류(인자 모양) — 다시 해도 같다.
        raise StateStoreError(f"Valkey {what} 실패: {type(exc).__name__}") from exc
    except (RedisError, OSError) as exc:
        raise StateStoreUnavailable(f"Valkey {what} 실패: {type(exc).__name__}") from exc


class ValkeyStateStore:
    """세대 단위 상태 저장소. 한 인스턴스를 여러 요청이 같이 써도 된다(client가 pool을 갖는다)."""

    def __init__(
        self,
        client: Redis,
        *,
        build_ttl_seconds: int = DEFAULT_BUILD_TTL_SECONDS,
        retire_grace_seconds: int = DEFAULT_RETIRE_GRACE_SECONDS,
        write_batch: int = _WRITE_BATCH,
        write_retries: int = DEFAULT_WRITE_RETRIES,
        write_retry_base_delay_seconds: float = DEFAULT_WRITE_RETRY_BASE_DELAY_SECONDS,
    ) -> None:
        if build_ttl_seconds < 1 or retire_grace_seconds < 1 or write_batch < 1:
            raise ValueError("TTL·batch는 1 이상이어야 한다.")
        if write_retries < 0 or write_retry_base_delay_seconds < 0:
            raise ValueError("재시도 횟수·대기는 0 이상이어야 한다.")
        self._client = client
        self._build_ttl = build_ttl_seconds
        self._grace = retire_grace_seconds
        self._batch = write_batch
        self._retries = write_retries
        self._retry_base = write_retry_base_delay_seconds

    @property
    def client(self) -> Redis:
        return self._client

    async def ping(self) -> None:
        """연결·인증 확인. 실패하면 :class:`StateStoreUnavailable`."""
        async with _unavailable_on_error("ping"):
            await _resolve(self._client.ping())

    # -- 읽기 ------------------------------------------------------------------

    async def _pointer(self, dataset: str, name: str) -> str | None:
        async with _unavailable_on_error("포인터 읽기"):
            raw = await self._client.get(state_key(dataset, name))
        return _text(raw) if raw else None

    async def current_generation(self, dataset: str) -> str | None:
        return await self._pointer(dataset, "current")

    async def generation_meta(self, dataset: str, generation: str) -> GenerationMeta:
        """세대 메타. 세대가 없으면 :class:`StateGenerationExpired`."""
        async with _unavailable_on_error("메타 읽기"):
            raw = cast(
                "dict[Any, Any]",
                await _resolve(self._client.hgetall(state_key(dataset, generation, "meta"))),
            )
        if not raw:
            raise StateGenerationExpired(f"{dataset} 세대 {generation}가 없다.")
        return _parse_meta(dataset, generation, raw)

    async def current_meta(self, dataset: str) -> GenerationMeta:
        """지금 세대의 메타. 포인터가 없으면 :class:`StateNotLoaded`."""
        generation = await self.current_generation(dataset)
        if generation is None:
            raise StateNotLoaded(f"{dataset}는 아직 적재되지 않았다.")
        try:
            return await self.generation_meta(dataset, generation)
        except StateGenerationExpired as exc:
            # 포인터가 가리키는 세대가 없다 — 교체 규약상 생기지 않는 상태(수동 삭제 등)다.
            raise StateStoreUnavailable(
                f"{dataset} 포인터가 없는 세대 {generation}를 가리킨다."
            ) from exc

    async def readable_meta(self, dataset: str, generation: str) -> GenerationMeta:
        """cursor가 가리키는 세대의 메타. ``current``나 ``previous``가 아닌 세대는 받지
        않는다(D6)."""
        try:
            state_key(dataset, generation)
        except ValueError as exc:
            raise StateGenerationExpired(f"{dataset} 세대 이름이 올바르지 않다.") from exc
        async with _unavailable_on_error("포인터 읽기"):
            # 두 포인터를 한 번에 읽는다 — 사이에 교체가 끼면 멀쩡한 cursor를 거부한다.
            raw = cast(
                "list[bytes | None]",
                await _resolve(
                    self._client.mget(
                        [state_key(dataset, "current"), state_key(dataset, "previous")]
                    )
                ),
            )
        allowed = {_text(value) for value in raw if value}
        if generation not in allowed:
            raise StateGenerationExpired(f"{dataset} 세대 {generation}는 읽을 수 없다.")
        return await self.generation_meta(dataset, generation)

    async def get_values(
        self, dataset: str, generation: str, ids: Sequence[str]
    ) -> list[bytes | None]:
        if not ids:
            return []
        async with _unavailable_on_error("값 읽기"):
            return cast(
                "list[bytes | None]",
                await _resolve(
                    self._client.hmget(state_key(dataset, generation, "items"), list(ids))
                ),
            )

    async def generation_items(self, dataset: str, generation: str) -> dict[str, bytes]:
        """세대의 모든 값(``id`` → 값 bytes). 증분 병합의 기준을 읽는다(ADR-122).

        ``HSCAN``으로 나눠 읽는다(한 응답에 수십 MB를 싣지 않는다). 세대 키는 쓰고 나면 바뀌지
        않으므로 나눠 읽어도 한 세대의 값이다. 읽는 사이 세대가 grace 만료로 사라지면 덜 읽힌
        결과가 나올 수 있어, 호출자는 개수를 ``meta.count``와 맞춰 본다.
        """
        values: dict[str, bytes] = {}
        async with _unavailable_on_error("세대 값 읽기"):
            async for key, value in self._client.hscan_iter(
                state_key(dataset, generation, "items"), count=500
            ):
                values[_text(key)] = value if isinstance(value, bytes) else str(value).encode()
        return values

    async def generation_members(
        self, dataset: str, generation: str
    ) -> dict[tuple[str, str], datetime]:
        """세대의 멤버십 장부(ADR-122). 개수는 호출자가 ``meta.member_count``와 맞춘다."""
        members: dict[tuple[str, str], datetime] = {}
        async with _unavailable_on_error("멤버십 읽기"):
            async for key, value in self._client.hscan_iter(
                state_key(dataset, generation, "members"), count=500
            ):
                try:
                    location_id, provider = json.loads(_text(key))
                    at = datetime.fromisoformat(_text(value))
                except (ValueError, TypeError) as exc:
                    raise StateStoreUnavailable(
                        f"{dataset}/{generation} 멤버십 장부가 깨졌다."
                    ) from exc
                if at.utcoffset() is None:
                    raise StateStoreUnavailable(
                        f"{dataset}/{generation} 멤버십 시각에 timezone이 없다."
                    )
                members[(str(location_id), str(provider))] = at
        return members

    async def page_ids(
        self, dataset: str, generation: str, *, after: str | None, limit: int
    ) -> tuple[list[str], bool]:
        """``id`` 사전순 keyset 페이지. ``after``는 직전 페이지 마지막 id(그 다음부터)."""
        if limit < 1:
            raise ValueError("limit은 1 이상이어야 한다.")
        start = f"({after}" if after else "-"
        async with _unavailable_on_error("목록 읽기"):
            raw = cast(
                "list[bytes]",
                await self._client.zrangebylex(
                    state_key(dataset, generation, "ids"), start, "+", start=0, num=limit + 1
                ),
            )
        ids = [_text(value) for value in raw]
        return ids[:limit], len(ids) > limit

    async def nearby(
        self,
        dataset: str,
        generation: str,
        *,
        lon: float,
        lat: float,
        radius_m: float,
        count: int,
    ) -> list[tuple[str, float]]:
        """``(id, 거리 m)``를 가까운 순으로 최대 ``count``건."""
        async with _unavailable_on_error("근처 검색"):
            raw = cast(
                "list[list[Any]]",
                await self._client.geosearch(
                    state_key(dataset, generation, "geo"),
                    longitude=lon,
                    latitude=lat,
                    radius=radius_m,
                    unit="m",
                    sort="ASC",
                    count=count,
                    withdist=True,
                ),
            )
        return [(_text(member), float(distance)) for member, distance in raw]

    async def nearby_many(
        self,
        dataset: str,
        *,
        points: Sequence[tuple[float, float]],
        radius_m: float,
        count: int,
    ) -> tuple[GenerationMeta, list[tuple[str, float]]]:
        """여러 중심의 근처를 한 세대에서 읽는다 — ``(meta, [(id, 가장 가까운 중심까지 m)])``.

        이 메서드의 왕복은 점 수와 무관하게 두 번이다(T-READ-04): 포인터 ``GET`` 한 번 →
        meta ``HGETALL``과 점마다 ``GEOSEARCH … WITHDIST COUNT count``를 pipeline 하나로.
        같은 id는 가장 가까운 거리만 남기고 ``(거리, id)``순으로 정렬해 ``count``건까지
        준다. 점마다 상위 ``count``건이면 합집합의 상위 ``count``건이 정확하다 — 전체
        상위에 드는 id는 자기에게 가장 가까운 점의 상위 ``count``에도 든다. 값(``HMGET``)은
        호출자가 줄인 id로 한 번 더 읽는다.

        포인터가 없으면 :class:`StateNotLoaded`, 포인터가 없는 세대를 가리키면
        :class:`StateStoreUnavailable`(``current_meta``와 같다).
        """
        if count < 1:
            raise ValueError("count는 1 이상이어야 한다.")
        if not points:
            raise ValueError("points가 비었다.")
        generation = await self.current_generation(dataset)
        if generation is None:
            raise StateNotLoaded(f"{dataset}는 아직 적재되지 않았다.")
        geo_key = state_key(dataset, generation, "geo")
        async with (
            _unavailable_on_error("묶음 근처 검색"),
            self._client.pipeline(transaction=False) as pipe,
        ):
            pipe.hgetall(state_key(dataset, generation, "meta"))
            for lon, lat in points:
                pipe.geosearch(
                    geo_key,
                    longitude=lon,
                    latitude=lat,
                    radius=radius_m,
                    unit="m",
                    sort="ASC",
                    count=count,
                    withdist=True,
                )
            replies = list(await pipe.execute())
        raw_meta = cast("dict[Any, Any]", replies[0])
        if not raw_meta:
            raise StateStoreUnavailable(f"{dataset} 포인터가 없는 세대 {generation}를 가리킨다.")
        meta = _parse_meta(dataset, generation, raw_meta)
        nearest: dict[str, float] = {}
        for reply in replies[1:]:
            for member, distance in cast("list[list[Any]]", reply):
                feature_id = _text(member)
                value = float(distance)
                previous = nearest.get(feature_id)
                if previous is None or value < previous:
                    nearest[feature_id] = value
        ranked = sorted(nearest.items(), key=lambda pair: (pair[1], pair[0]))
        return meta, ranked[:count]

    async def within_box(
        self,
        dataset: str,
        generation: str,
        *,
        center_lon: float,
        center_lat: float,
        width_m: float,
        height_m: float,
        count: int,
    ) -> list[str]:
        """중심 기준 상자 안 ``id``를 중심에서 가까운 순으로 최대 ``count``건."""
        async with _unavailable_on_error("영역 검색"):
            raw = cast(
                "list[bytes]",
                await self._client.geosearch(
                    state_key(dataset, generation, "geo"),
                    longitude=center_lon,
                    latitude=center_lat,
                    width=width_m,
                    height=height_m,
                    unit="m",
                    sort="ASC",
                    count=count,
                ),
            )
        return [_text(member) for member in raw]

    async def lookup(
        self, dataset: str, generation: str, keys: Sequence[str]
    ) -> list[str | None]:
        """보조 키 → ``id``. 없는 키는 ``None``."""
        if not keys:
            return []
        async with _unavailable_on_error("보조 키 읽기"):
            raw = cast(
                "list[bytes | None]",
                await _resolve(
                    self._client.hmget(state_key(dataset, generation, "lookup"), list(keys))
                ),
            )
        return [_text(value) if value is not None else None for value in raw]

    async def touch_checked(self, dataset: str, generation: str, checked_at: datetime) -> bool:
        """원천이 바뀌지 않았다(304)고 확인한 시각을 지금 세대 meta에 적는다(ADR-114 W3).

        세대 값은 그대로다 — meta의 ``checked_at`` 한 필드만 바꾼다. 그 사이 교체됐으면 ``False``.
        """
        async with _unavailable_on_error("확인 시각 쓰기"):
            touched = await _resolve(
                self._client.eval(
                    _TOUCH_SCRIPT,
                    2,
                    state_key(dataset, "current"),
                    state_key(dataset, generation, "meta"),
                    generation,
                    _iso(checked_at),
                )
            )
        return int(touched) == 1

    async def touch_join(self, dataset: str, generation: str, join: JoinCounts) -> bool:
        """지금 세대 meta의 잇는 비율만 다시 적는다(ADR-136). 그 사이 교체됐으면 ``False``.

        세대 값은 그대로다. 바뀌지 않은 유가 집합(교체 건너뜀)에서도 휴게소 연결이 바뀌면 비율이
        바뀌므로 매 실행이 다시 잰다.
        """
        pairs = [part for field in join.meta_fields().items() for part in field]
        async with _unavailable_on_error("잇는 비율 쓰기"):
            touched = await _resolve(
                self._client.eval(
                    _TOUCH_FIELDS_SCRIPT,
                    2,
                    state_key(dataset, "current"),
                    state_key(dataset, generation, "meta"),
                    generation,
                    *pairs,
                )
            )
        return int(touched) == 1

    async def read_many(
        self, requests: Sequence[tuple[str, Sequence[str]]]
    ) -> list[DatasetRead]:
        """여러 데이터셋의 지금 세대에서 id들을 **왕복 두 번**에 읽는다(포인터 → meta·값).

        데이터셋마다 결과가 따로다 — 적재 전이면 ``not_loaded``, 그 데이터셋 키만 깨졌으면
        ``unavailable``. 연결 자체가 실패하면 :class:`StateStoreUnavailable`.
        """
        if not requests:
            return []
        async with _unavailable_on_error("포인터 읽기"):
            pointers = cast(
                "list[bytes | None]",
                await _resolve(
                    self._client.mget([state_key(ds, "current") for ds, _ in requests])
                ),
            )
        generations = [_text(raw) if raw else None for raw in pointers]
        async with (
            _unavailable_on_error("묶음 읽기"),
            self._client.pipeline(transaction=False) as pipe,
        ):
            for (dataset, ids), generation in zip(requests, generations, strict=True):
                if generation is None:
                    continue
                pipe.hgetall(state_key(dataset, generation, "meta"))
                if ids:
                    pipe.hmget(state_key(dataset, generation, "items"), list(ids))
            replies = list(await pipe.execute(raise_on_error=False))
        results: list[DatasetRead] = []
        for (dataset, ids), generation in zip(requests, generations, strict=True):
            if generation is None:
                results.append(DatasetRead(dataset, "not_loaded", None, [None] * len(ids)))
                continue
            raw_meta = replies.pop(0)
            raw_values = replies.pop(0) if ids else []
            if isinstance(raw_meta, Exception) or isinstance(raw_values, Exception) or not raw_meta:
                results.append(DatasetRead(dataset, "unavailable", None, [None] * len(ids)))
                continue
            try:
                meta = _parse_meta(dataset, generation, cast("dict[Any, Any]", raw_meta))
            except StateStoreUnavailable:
                results.append(DatasetRead(dataset, "unavailable", None, [None] * len(ids)))
                continue
            values = cast("list[bytes | None]", raw_values)
            results.append(DatasetRead(dataset, "ok", meta, list(values)))
        return results

    async def recent_counts(self, dataset: str) -> list[int]:
        async with _unavailable_on_error("최근 개수 읽기"):
            raw = cast(
                "list[bytes]",
                await _resolve(self._client.lrange(state_key(dataset, "recent_counts"), 0, -1)),
            )
        try:
            return [int(_text(value)) for value in raw]
        except ValueError as exc:
            raise StateStoreUnavailable(f"{dataset} recent_counts가 깨졌다.") from exc

    async def full_refused_at(self, dataset: str) -> datetime | None:
        """마지막으로 전량 교체가 거부된 시각(:meth:`mark_full_refused`). 없거나 만료됐으면
        ``None``.

        깨진 값은 없는 것으로 본다 — 이 표지는 "전량 재시도를 잠시 미룬다"는 최선의 힌트라 그것
        때문에 적재를 멈추지 않는다.
        """
        async with _unavailable_on_error("전량 거부 표지 읽기"):
            raw = await _resolve(self._client.get(state_key(dataset, "full_refused")))
        if raw is None:
            return None
        try:
            at = datetime.fromisoformat(_text(raw))
        except ValueError:
            return None
        return at if at.utcoffset() is not None else None

    async def mark_full_refused(self, dataset: str, at: datetime, ttl_seconds: int) -> None:
        """전량 교체가 거부됐다고 적는다(TTL). 예보 적재가 주기 전량을 이 시각부터 잠시 미루고
        증분 사슬을 이어 가게 한다(ADR-122 2026-12-12 개정). 세대·포인터와 무관한 키다."""
        if ttl_seconds < 1:
            raise ValueError("ttl_seconds는 1 이상이어야 한다.")
        async with _unavailable_on_error("전량 거부 표지 쓰기"):
            await _resolve(
                self._client.set(state_key(dataset, "full_refused"), _iso(at), ex=ttl_seconds)
            )

    # -- 쓰기 ------------------------------------------------------------------

    async def _retrying(
        self, what: str, attempt: Callable[[], Awaitable[_T]], budget: _RetryBudget
    ) -> _T:
        """``attempt``를 일시 실패(재시도 가능한 :class:`StateStoreUnavailable`)에 한해
        유한 번 다시 한다.

        ``attempt``는 다시 해도 결과가 같아야 한다(같은 값 쓰기, CAS 스크립트). OOM·미설정·응답
        오류는 ``retryable``이 아니므로 바로 올린다. 횟수(작업마다)나 ``budget``(교체마다)을 다 쓰면
        마지막 실패를 그대로 올린다 — 그다음은 step 재시도의 몫이다.
        """
        tries = 0
        while True:
            started = time.monotonic()
            try:
                return await attempt()
            except StateStoreUnavailable as exc:
                if not exc.retryable or tries >= self._retries:
                    raise
                delay = exponential_delay(
                    self._retry_base, tries, cap=WRITE_RETRY_MAX_DELAY_SECONDS
                )
                budget.seconds_left -= time.monotonic() - started + delay
                if budget.seconds_left < 0:
                    raise
                tries += 1
                _LOGGER.warning(
                    "Valkey %s 일시 실패(%s) — %.1f초 뒤 다시 한다(%d/%d).",
                    what,
                    exc,
                    delay,
                    tries,
                    self._retries,
                )
                await _retry_sleep(delay)

    @asynccontextmanager
    async def load_lock(
        self, dataset: str, *, ttl_seconds: int | None = None
    ) -> AsyncIterator[bool]:
        """데이터셋 적재 잠금(D3-1). 이미 잡혀 있으면 ``False``를 내고 아무것도 하지 않는다.

        ``ttl_seconds``는 적재 run의 상한에 맞춘다 — 죽은 run의 잠금이 그 뒤 run들을 오래 막지 않게.
        """
        key = state_key(dataset, "lock")
        token = secrets.token_hex(16)
        ttl = ttl_seconds if ttl_seconds is not None else self._build_ttl
        async with _unavailable_on_error("잠금"):
            acquired = bool(await self._client.set(key, token, nx=True, ex=ttl))
        try:
            if acquired:
                await self._retire_orphans_best_effort(dataset)
            yield acquired
        finally:
            if acquired:

                async def _release() -> None:
                    async with _unavailable_on_error("잠금 해제"):
                        await _resolve(self._client.eval(_RELEASE_LOCK_SCRIPT, 1, key, token))

                try:
                    # 해제는 내 token일 때만 지우는 CAS라 다시 해도 같다. 못 풀면 잠금이
                    # TTL(run 상한 + 취소 유예)까지 남아 step 재시도가 'locked'로 건너뛴다.
                    await self._retrying("잠금 해제", _release, _RetryBudget())
                except StateStoreError:
                    _LOGGER.warning("%s 적재 잠금을 풀지 못했다 — TTL로 풀린다.", dataset)

    async def _retire_orphans_best_effort(self, dataset: str) -> None:
        """잠금을 잡은 직후의 고아 정리(:meth:`retire_orphan_generations`).

        실패·지연은 적재를 막지 않는다.

        교체 **전**에 돈다 — 정리 도중 run이 취소돼도 반영됐는데 기록되지 않은 교체가 생기지
        않는다. 상한(:data:`ORPHAN_SWEEP_TIMEOUT_SECONDS`)을 넘거나 Valkey 오류면 경고만 남기고
        넘어간다 — 다음 run이 다시 한다.
        """
        try:
            await asyncio.wait_for(
                self.retire_orphan_generations(dataset), ORPHAN_SWEEP_TIMEOUT_SECONDS
            )
        except (StateStoreError, TimeoutError) as exc:
            _LOGGER.warning(
                "%s 고아 세대 정리를 하지 못했다(%s) — 다음 run이 다시 한다.",
                dataset,
                type(exc).__name__,
            )

    @asynccontextmanager
    async def shared_lease(
        self,
        name: str,
        *,
        ttl_seconds: float,
        wait_seconds: float,
        poll_seconds: float = 3.0,
    ) -> AsyncIterator[bool]:
        """여러 적재가 나눠 쓰는 자리 하나(동시성 1). ``wait_seconds`` 안에 못 잡으면 ``False``.

        데이터셋 잠금(:meth:`load_lock`)과 달리 **기다린다** — 같은 원천을 읽는 서로 다른
        데이터셋의 적재를 줄 세우는 용도다(weather export 읽기 경합, 2026-11-24). 잡은 동안
        ``ttl_seconds/3``마다 만료를 늘리므로 TTL은 짧게 둔다 — 프로세스가 죽으면 그만큼 뒤에
        풀린다. 갱신이 실패하면(자리를 잃었다) 경고만 남긴다. 읽기는 멱등이라 겹쳐도 데이터가
        틀어지지 않고, 경합이 다시 생길 뿐이다.
        """
        key = state_key(name, "lease")
        token = secrets.token_hex(16)
        ttl_ms = max(1_000, int(ttl_seconds * 1_000))
        give_up = time.monotonic() + max(0.0, wait_seconds)
        while True:
            async with _unavailable_on_error("공용 자리"):
                acquired = bool(await self._client.set(key, token, nx=True, px=ttl_ms))
            remaining = give_up - time.monotonic()
            if acquired or remaining <= 0:
                break
            await _lease_sleep(min(remaining, poll_seconds * random.uniform(0.5, 1.5)))  # noqa: S311
        if not acquired:
            yield False
            return

        async def _renew() -> None:
            while True:
                await asyncio.sleep(ttl_seconds / 3)
                kept: object = None
                try:
                    async with _unavailable_on_error("공용 자리 갱신"):
                        kept = await _resolve(
                            self._client.eval(_RENEW_LEASE_SCRIPT, 1, key, token, ttl_ms)
                        )
                except StateStoreError:
                    pass  # 일시 장애 — 다음 갱신이 다시 본다
                if kept == 0:
                    _LOGGER.warning("공용 자리 %s를 잃었다(만료) — 읽기는 계속한다.", name)
                    return

        renewer = asyncio.create_task(_renew())
        try:
            yield True
        finally:
            renewer.cancel()
            # 갱신 task를 기다리되 그 결과(취소·예외)가 바깥 흐름을 바꾸지 않게 한다 — 바깥 task가
            # 취소 중이어도 해제는 한다(실패하면 TTL로 풀린다).
            await asyncio.wait({renewer})
            if not renewer.cancelled() and renewer.exception() is not None:
                _LOGGER.warning("공용 자리 %s 갱신이 멈췄다: %r", name, renewer.exception())
            try:
                async with _unavailable_on_error("공용 자리 해제"):
                    await _resolve(self._client.eval(_RELEASE_LOCK_SCRIPT, 1, key, token))
            except StateStoreError:
                _LOGGER.warning("공용 자리 %s를 풀지 못했다 — TTL로 풀린다.", name)

    async def swap(
        self,
        dataset: str,
        items: Sequence[StateItem],
        *,
        guard: ShrinkGuard,
        source_collected_at: datetime | None,
        loaded_at: datetime,
        run_id: str | None = None,
        allow_shrink: bool = False,
        source_status: str | None = None,
        source_etag: str | None = None,
        apply_guard: bool = True,
        require_base: str | None = None,
        sync_mode: str | None = None,
        sync_cursor: datetime | None = None,
        full_synced_at: datetime | None = None,
        row_duplicates: int | None = None,
        members: Mapping[tuple[str, str], datetime] | None = None,
        membership_verified: bool | None = None,
        clock_epoch: str | None = None,
        join: JoinCounts | None = None,
        served_valid_count: int | None = None,
    ) -> SwapResult:
        """새 세대를 쓰고 포인터를 원자적으로 바꾼다(ADR-114 D3).

        거부(:class:`StateSwapRefused`)·충돌(:class:`StateSwapConflict`)·Valkey 실패 어느 경우에도
        포인터는 그대로다. 같은 id는 원천 순서의 첫 엔티티만 남기고 나머지 수를
        ``meta.duplicates``에 적는다.

        증분 교체(ADR-122)는 ``require_base``에 병합의 기준으로 읽은 세대를 넘긴다 — 포인터가 그
        세대가 아니면 아무것도 쓰지 않고 :class:`StateSwapConflict`이고, 교체 스크립트의
        compare-and-set도 그 세대와 비교한다. ``apply_guard=False``면 거부 기준(D4)을 보지 않고
        ``recent_counts``에도 개수를 넣지 않는다(거부 기준은 원천 전량에만 건다).
        ``sync_*``·``full_synced_at``·``row_duplicates``·``membership_verified``·
        ``clock_epoch``는 세대 meta에, ``members``(멤버십 장부)는 세대 ``members`` 키에 함께
        적힌다 — cursor·장부는 그 세대와 같은 교체로만 바뀐다. ``served_valid_count``는 지금 서비스
        세대의 유효 항목 수다 — 비율 기준을 그 수까지만 요구한다(:func:`effective_shrink_floor`,
        예보 전량).
        """
        unique: dict[str, StateItem] = {}
        for item in items:
            if not item.id:
                raise ValueError("상태 id가 비었다.")
            unique.setdefault(item.id, item)
        duplicates = len(items) - len(unique)

        previous_generation = await self.current_generation(dataset)
        if previous_generation is not None:
            # 포인터가 있는데 메타가 없으면 저장소가 깨진 것이다 — 첫 적재로 취급하지 않는다.
            await self.current_meta(dataset)
        if require_base is not None and previous_generation != require_base:
            raise StateSwapConflict(
                f"{dataset} 증분의 기준 세대 {require_base!r}가 더 이상 current가 아니다"
                f"(지금 {previous_generation!r})."
            )
        recent = await self.recent_counts(dataset)
        baseline = max(recent) if recent else None
        effective = effective_shrink_floor(recent, guard, served_valid_count)
        if apply_guard:
            reason = evaluate_shrink_guard(
                recent,
                len(unique),
                guard,
                allow_shrink=allow_shrink,
                served_valid_count=served_valid_count,
            )
            if reason is not None:
                raise StateSwapRefused(
                    f"{dataset} 교체 거부: {reason}",
                    baseline=baseline,
                    new_count=len(unique),
                    effective_floor=effective,
                    served_valid_count=served_valid_count,
                )

        generation = f"{loaded_at.astimezone(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"
        keys = _gen_keys(dataset, generation)
        budget = _RetryBudget()
        try:
            geo_count, lookup_count = await self._write_generation(
                dataset, generation, keys, list(unique.values()), budget
            )
            member_fields = {
                json.dumps([location_id, provider], ensure_ascii=False): _iso(at)
                for (location_id, provider), at in (members or {}).items()
            }
            await self._write_members(
                dataset, generation, keys["members"], member_fields, budget
            )
            meta_fields = {
                "count": str(len(unique)),
                "geo_count": str(geo_count),
                "lookup_count": str(lookup_count),
                "duplicates": str(duplicates),
                "source_collected_at": (
                    _iso(source_collected_at) if source_collected_at is not None else ""
                ),
                "loaded_at": _iso(loaded_at),
                "run_id": run_id or "",
                "guard_override": "1" if allow_shrink else "0",
                "source_status": source_status or "",
                "source_etag": source_etag or "",
                "sync_mode": sync_mode or "",
                "sync_cursor": _iso(sync_cursor) if sync_cursor is not None else "",
                "full_synced_at": _iso(full_synced_at) if full_synced_at is not None else "",
                "row_duplicates": str(row_duplicates) if row_duplicates is not None else "",
                "member_count": str(len(member_fields)),
                "membership_verified": (
                    "" if membership_verified is None else "1" if membership_verified else "0"
                ),
                "clock_epoch": clock_epoch or "",
                **(join.meta_fields() if join is not None else {}),
            }

            async def _write_meta() -> None:
                await self._write_script(
                    "메타 쓰기",
                    dataset,
                    generation,
                    [("HSET", keys["meta"], _flat_pairs(meta_fields.items()))],
                )

            async def _flip_once() -> None:
                await self._flip(
                    dataset,
                    keys,
                    previous_generation,
                    generation,
                    reset_recent=allow_shrink,
                    record_count=apply_guard,
                )

            await self._retrying("메타 쓰기", _write_meta, budget)
            try:
                await self._retrying("포인터 교체", _flip_once, budget)
            except StateStoreUnavailable as exc:
                # 모든 시도의 응답을 잃었어도 교체는 반영됐을 수 있다 — 한 번 더 묻고 이 세대면
                # 성공이다(step 재시도가 같은 집합을 다시 교체해 recent_counts에 두 번 쌓지 않게).
                if not exc.retryable or not await self._is_current(dataset, generation):
                    raise
        except BaseException:
            await self._discard_unless_current(dataset, keys, generation)
            raise
        return SwapResult(
            meta=_parse_meta(dataset, generation, cast("dict[Any, Any]", meta_fields)),
            previous_generation=previous_generation,
            baseline=baseline,
            effective_floor=effective,
        )

    async def _flip(
        self,
        dataset: str,
        keys: dict[str, str],
        previous_generation: str | None,
        generation: str,
        *,
        reset_recent: bool = False,
        record_count: bool = True,
    ) -> None:
        retiring = (
            list(_gen_keys(dataset, previous_generation).values())
            if previous_generation is not None
            else []
        )
        flip_keys = [
            state_key(dataset, "current"),
            state_key(dataset, "previous"),
            state_key(dataset, "recent_counts"),
            *(keys[name] for name in _GEN_KEY_NAMES),
            *retiring,
        ]
        async with _unavailable_on_error("포인터 교체"):
            outcome = cast(
                "list[Any]",
                await _resolve(
                    self._client.eval(
                        _FLIP_SCRIPT,
                        len(flip_keys),
                        *flip_keys,
                        previous_generation or "",
                        generation,
                        self._grace,
                        RECENT_COUNTS_WINDOW,
                        "1" if reset_recent else "0",
                        "1" if record_count else "0",
                    )
                ),
            )
        status = int(outcome[0])
        detail = _text(outcome[1]) if len(outcome) > 1 else ""
        if status == 0 and detail == generation:
            # 앞선 시도의 스크립트는 돌았고 응답만 잃었다(재시도). 이 세대 id는 이 적재만 만들므로
            # 포인터가 이 세대라는 것은 그 교체가 이미 반영됐다는 뜻이다 — 다시 반영하지 않는다.
            return
        if status == 0:
            raise StateSwapConflict(
                f"{dataset} 포인터가 교체 직전에 바뀌었다(기대 {previous_generation!r}, "
                f"지금 {detail!r}) — 동시 교체."
            )
        if status != 1:
            raise StateSwapConflict(
                f"{dataset} 새 세대 {detail} 검사가 어긋났다(빠졌거나 개수가 다르다 — build TTL "
                f"{self._build_ttl}초 초과 또는 부분 쓰기)."
            )

    async def _is_current(self, dataset: str, generation: str) -> bool:
        try:
            return await self.current_generation(dataset) == generation
        except StateStoreError:
            return False

    async def _discard_unless_current(
        self, dataset: str, keys: dict[str, str], generation: str
    ) -> None:
        """교체하지 못한 새 세대 키를 지운다(최선).

        교체 스크립트의 응답만 잃은 경우(스크립트는 돌았는데 연결이 끊겼다)에는 그 세대가 이미
        ``current``다 — 그때 지우면 포인터가 없는 세대를 가리킨다. 그래서 ``current``가 이 세대가
        **아님을 확인했을 때만** 지운다. 확인하지 못하면 남겨 둔다: 교체됐다면 TTL이 없어 그대로
        쓰이고, 교체되지 않았다면 build TTL이 치운다.
        """
        try:
            if await self.current_generation(dataset) == generation:
                return
            async with _unavailable_on_error("새 세대 정리"):
                await self._client.unlink(*keys.values())
        except StateStoreError:
            _LOGGER.warning("교체하지 못한 세대 키를 정리하지 못했다 — build TTL로 사라진다.")

    async def _write_generation(
        self,
        dataset: str,
        generation: str,
        keys: dict[str, str],
        items: list[StateItem],
        budget: _RetryBudget,
    ) -> tuple[int, int]:
        geo_count = 0
        lookup_seen: set[str] = set()
        for offset in range(0, len(items), self._batch):
            chunk = items[offset : offset + self._batch]
            geo_values: list[Any] = []
            for item in chunk:
                if item.coord is not None and _geo_ok(item.coord):
                    geo_values.extend((item.coord[0], item.coord[1], item.id))
            geo_count += len(geo_values) // 3
            lookup: dict[str, str] = {}
            for item in chunk:
                for lookup_key in item.lookup_keys:
                    if lookup_key and lookup_key not in lookup_seen:
                        lookup_seen.add(lookup_key)
                        lookup[lookup_key] = item.id
            ops: list[tuple[str, str, list[Any]]] = [
                ("HSET", keys["items"], _flat_pairs((item.id, item.value) for item in chunk)),
                ("ZADD", keys["ids"], _flat_pairs((0, item.id) for item in chunk)),
                ("GEOADD", keys["geo"], geo_values),
                ("HSET", keys["lookup"], _flat_pairs(lookup.items())),
            ]
            await self._retrying(
                "세대 쓰기",
                functools.partial(self._write_script, "세대 쓰기", dataset, generation, ops),
                budget,
            )
        return geo_count, len(lookup_seen)

    async def _write_members(
        self,
        dataset: str,
        generation: str,
        key: str,
        fields: dict[str, str],
        budget: _RetryBudget,
    ) -> None:
        """멤버십 장부를 묶음으로 쓴다(build TTL). 같은 값을 다시 쓰므로 재시도해도 같다."""
        names = list(fields)
        for offset in range(0, len(names), self._batch):
            chunk = [(name, fields[name]) for name in names[offset : offset + self._batch]]
            await self._retrying(
                "멤버십 쓰기",
                functools.partial(
                    self._write_script,
                    "멤버십 쓰기",
                    dataset,
                    generation,
                    [("HSET", key, _flat_pairs(chunk))],
                ),
                budget,
            )

    async def _write_script(
        self,
        what: str,
        dataset: str,
        generation: str,
        ops: Sequence[tuple[str, str, Sequence[Any]]],
    ) -> None:
        """세대 키 쓰기 한 번(:data:`_WRITE_GENERATION_SCRIPT`). 같은 값을 다시 쓰므로 재시도해도
        같다.

        **쓰기와 build TTL이 원자적이다.** 종전 pipeline(``transaction=False``)은 명령을 차례로
        실행하므로 연결이 중간에 끊기면(2026-10~11 n150 디스크 대기 timeout) ``HSET``·``ZADD``만
        실행되고 뒤의 ``EXPIRE``는 사라졌다 — TTL 안전망 밖의 고아가 ``noeviction`` 아래 영구히
        남았다(2026-12-04 운영 실측 8세대). 그리고 **이미 current인 세대에는 쓰지 않는다** —
        timeout난 앞선 시도가 교체 뒤에 늦게 도착해도 서비스 세대에 build TTL을 다시 걸지 못한다.
        """
        current_key = state_key(dataset, "current")
        script_keys: list[str] = [current_key]
        argv: list[Any] = [generation, self._build_ttl]
        for command, key, args in ops:
            if not args:
                continue
            if key not in script_keys:
                script_keys.append(key)
            argv.extend((command, script_keys.index(key) + 1, len(args), *args))
        if len(script_keys) == 1:
            return
        async with _unavailable_on_error(what):
            await _resolve(
                self._client.eval(
                    _WRITE_GENERATION_SCRIPT, len(script_keys), *script_keys, *argv
                )
            )

    async def retire_orphan_generations(self, dataset: str) -> int:
        """이 데이터셋(지금 버전)의 세대 키 가운데 ``current``가 아닌데 만료가 없는 것에 grace TTL을
        건다(최선). 건 개수를 돌려준다.

        정상 경로에서 만료 없는 세대 키는 ``current`` 세대뿐이다 — 쓰는 중인 세대는 build TTL,
        물러난 세대는 grace TTL을 갖는다. 그 밖의 만료 없는 세대 키는 끊긴 pipeline이 남긴 고아다
        (:meth:`_write_script` 참조 — 2026-12-04 운영에 ``transport.fuel_stations`` 8세대). 지우지
        않고 grace TTL을 거는 것은 옛 세대 퇴역과 같은 방식이라서다. 키마다 포인터 확인과 만료를
        한 스크립트(:data:`_RETIRE_ORPHAN_SCRIPT`)에서 하므로 정리 도중 교체가 끼어도 새
        ``current``를 만료시키지 않는다. :meth:`load_lock`이 잠금을 잡을 때마다 부른다 — 교체 없이
        끝나는 run(``skipped=unchanged``·거부·상류 미준비)도 거둔다.
        """
        prefix = f"{state_key_prefix(dataset)}:{dataset}:"
        current_key = state_key(dataset, "current")
        retired = 0
        async with _unavailable_on_error("고아 세대 정리"):
            async for raw in self._client.scan_iter(
                match=f"{_glob_escape(prefix)}*", count=500
            ):
                key = _text(raw)
                if not key.startswith(prefix):
                    continue
                parts = key[len(prefix) :].split(":")
                if (
                    len(parts) != 2
                    or parts[1] not in _GEN_KEY_NAMES
                    or not _GENERATION_RE.fullmatch(parts[0])
                ):
                    continue
                retired += int(
                    await _resolve(
                        self._client.eval(
                            _RETIRE_ORPHAN_SCRIPT, 2, current_key, key, parts[0], self._grace
                        )
                    )
                )
        if retired:
            _LOGGER.warning(
                "%s 만료 없는 고아 세대 키 %d개에 grace TTL을 걸었다.", dataset, retired
            )
        return retired

    async def retire_other_versions(self, dataset: str) -> int:
        """이 데이터셋의 **옛** 스키마 버전 만료 없는 키에 grace TTL을 건다(D2). 건 개수를 돌려준다.

        데이터셋마다 자기 교체가 성공한 뒤에만 자기 옛 키를 거둔다 — 한 데이터셋의 첫 새 버전 교체가
        아직 새 버전으로 적재되지 않은 다른 데이터셋의 옛 키까지 거두면 그 데이터셋이 다음 적재까지
        비어 보인다.

        새 버전의 교체가 성공한 뒤에 부른다 — 옛 버전 ``current``와 교체된 세대는 만료가 없어 이
        정리가 없으면 ``noeviction`` 아래 영구히 남는다.
        """
        own_version = state_schema_version(dataset)
        retired = 0
        async with _unavailable_on_error("옛 버전 정리"):
            pattern = f"{_glob_escape(STATE_KEY_NAMESPACE)}:v*:{_glob_escape(dataset)}:*"
            async for raw in self._client.scan_iter(match=pattern, count=500):
                key = _text(raw)
                version = _key_version(key)
                # glob ``v*``는 ``:``도 넘는다 — 이 데이터셋의 키인지 자리로 다시 본다.
                if version is None or not key.startswith(
                    f"{STATE_KEY_NAMESPACE}:v{version}:{dataset}:"
                ):
                    continue
                # 옛 버전만 거둔다 — 새 버전과 옛 버전이 잠시 함께 돌 때(롤링·롤백) 서로의 키를
                # 번갈아 만료시키지 않게 한다.
                if version is None or version >= own_version:
                    continue
                if int(await self._client.ttl(key)) == -1:
                    await self._client.expire(key, self._grace)
                    retired += 1
        return retired
