"""좌표의 주소 조회 결과를 run을 넘어 Valkey에 둔다.

밤마다 도는 적재는 같은 좌표를 거의 그대로 다시 묻는다. 이 캐시는 geo 자료가 같고 좌표와 조회
옵션이 같으면 지난번 답을 다시 준다. 원천 내용이 바뀐 행도 좌표가 그대로면 geo를 부르지 않는다.
설계와 수치는 ``docs/architecture/reverse-geocode-cache.md``에 있다.

지키는 것:

- 캐시는 언제든 비거나 꺼져도 된다. 이 모듈의 오류는 밖으로 나가지 않고, 호출자는 geo를 부른다.
- geo 자료 버전(``data_token``)이 키에 들어 있다. geo가 자료를 바꾸면 옛 답은 나오지 않는다.
- 좌표 조회가 스스로 법정동코드를 낸 답만 저장한다. 실패, 시간 초과, 빈 답, 주변 행정구역으로 채운
  답은 저장하지 않는다.

교통·날씨 상태를 Map Valkey에 두던 옛 용도(ADR-114, 퇴역)와는 관계가 없다.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from typing import TYPE_CHECKING, Any, Final, cast

from kortravelmap.dto import Address
from kortravelmap.geocoding import ReverseGeocodeObservation

if TYPE_CHECKING:
    import logging
    from collections.abc import Awaitable, Callable

    from kortravelmap.dto import Coordinate
    from kortravelmap.dto.geo_dataset import DatasetRef
    from kortravelmap.geocoding import GeoCallStats, ReverseGeocodeOptions

__all__ = ["CACHE_FORMAT_VERSION", "ValkeyReverseGeocodeCache", "reverse_geocode_cache_key"]

#: 저장하는 것은 geo 응답이 아니라 변환한 결과다. 그래서 같은 응답에서 나오는 결과가 바뀌면
#: 올린다. ``Address``의 필드, 아래 JSON의 모양, ``reverse_response_to_address``와 시군구명을 고르는
#: 규칙(신뢰도·거리 판정을 더하는 것 포함)이 모두 해당한다. 옛 값은 읽히지 않고 만료된다.
CACHE_FORMAT_VERSION: Final[int] = 1

#: 저장 기간. geo 자료가 바뀌면 키가 달라지므로 정확성은 기간에 기대지 않는다. geo 코드만 바뀌어
#: 답이 달라지는 경우를 한 달 안에 바로잡고, 더는 쓰지 않는 좌표를 치우는 기간이다.
_TTL_SECONDS: Final[int] = 30 * 24 * 3600
#: 한 번에 저장한 4만 건이 같은 밤에 함께 만료되지 않게 흩는 폭.
_TTL_SPREAD_SECONDS: Final[int] = 7 * 24 * 3600

_CONNECT_TIMEOUT_SECONDS: Final[float] = 0.1
#: geo 한 번(평균 174 ms)보다 오래 기다릴 까닭이 없다.
_READ_TIMEOUT_SECONDS: Final[float] = 0.15
#: 오류가 나면 이 시간 동안 캐시를 찾지 않는다. 꺼진 서버를 좌표마다 기다리지 않게 한다.
#: 서버가 답한 쓰기 거부(메모리 가득 참, 스냅샷 실패)에는 쉬지 않는다. 기다린 시간이 없고, 그
#: 서버도 읽기에는 답한다.
_PAUSE_SECONDS: Final[float] = 5.0
#: 선조회 동시성(기본 8)보다 넉넉하게.
_MAX_CONNECTIONS: Final[int] = 32


def reverse_geocode_cache_key(
    coord: Coordinate, options: ReverseGeocodeOptions, *, data_token: str
) -> str:
    """캐시 키. 좌표는 geo에 보내는 값(double) 그대로 쓰고 반올림하지 않는다.

    반올림하면 자리 아래에서 바뀐 좌표가 옛 답을 받는다. 같은 원천은 밤마다 같은 자릿수를 주므로
    반올림하지 않아도 적중이 줄지 않는다.
    """
    option = ",".join(
        "-" if value is None else repr(float(value))
        for value in (
            options.radius_m,
            options.max_distance_m,
            options.region_fallback_radius_km,
        )
    )
    return (
        f"ktm:revgeo:{CACHE_FORMAT_VERSION}:{data_token}:{option}:"
        f"{float(coord.lon)!r},{float(coord.lat)!r}"
    )


def _encode(observation: ReverseGeocodeObservation) -> str:
    assert observation.address is not None
    return json.dumps(
        {
            "address": observation.address.model_dump(mode="json"),
            "sigungu_names": list(observation.sigungu_names),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _decode(raw: bytes | str) -> ReverseGeocodeObservation:
    """저장값을 되돌린다. 모양이 다르면 예외를 낸다."""
    value: Any = json.loads(raw)
    if not isinstance(value, dict) or set(value) != {"address", "sigungu_names"}:
        raise ValueError("역지오코딩 캐시 값의 모양이 다르다")
    names = value["sigungu_names"]
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ValueError("역지오코딩 캐시 값의 시군구명이 문자열 목록이 아니다")
    if not isinstance(value["address"], dict) or set(value["address"]) != set(
        Address.model_fields
    ):
        raise ValueError("역지오코딩 캐시 값의 주소 필드가 다르다")
    address = Address.model_validate(value["address"])
    if address.bjd_code is None:
        raise ValueError("역지오코딩 캐시 값에 법정동코드가 없다")
    return ReverseGeocodeObservation(address, tuple(names))


class ValkeyReverseGeocodeCache:
    """``ReverseGeocodeCache`` 구현. resource 하나(run의 step 하나)가 만들고 닫는다."""

    def __init__(
        self,
        client: Any,
        *,
        current_dataset: Callable[[], Awaitable[DatasetRef | None]],
        stats: GeoCallStats,
        logger: logging.Logger,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._current_dataset = current_dataset
        self._stats = stats
        # Dagster 화면에 나오는 logger(``managed_python_loggers``)를 호출자가 준다.
        self._logger = logger
        self._clock = clock
        self._lock: asyncio.Lock | None = None
        self._token: str | None = None
        self._token_read = False
        self._paused_until = float("-inf")
        self._warned = False

    @classmethod
    def from_url(
        cls,
        url: str,
        *,
        current_dataset: Callable[[], Awaitable[DatasetRef | None]],
        stats: GeoCallStats,
        logger: logging.Logger,
    ) -> ValkeyReverseGeocodeCache:
        from redis.asyncio import Redis
        from redis.asyncio.retry import Retry
        from redis.backoff import NoBackoff

        client = Redis.from_url(
            url,
            socket_connect_timeout=_CONNECT_TIMEOUT_SECONDS,
            socket_timeout=_READ_TIMEOUT_SECONDS,
            max_connections=_MAX_CONNECTIONS,
            # 다시 보내지 않는다. geo를 부르는 편이 빠르다.
            retry=Retry(NoBackoff(), 0),
        )
        return cls(client, current_dataset=current_dataset, stats=stats, logger=logger)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _data_token(self) -> str | None:
        """이 run이 쓸 geo 자료 버전. 처음 쓰일 때 한 번 읽는다. 모르면 캐시를 쓰지 않는다."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if not self._token_read:
                dataset = await self._current_dataset()
                self._token = dataset.data_token if dataset is not None else None
                self._token_read = True
        return self._token

    def _note_error(self, error: Exception, *, pause: bool) -> None:
        self._stats.cache["error"] += 1
        if pause:
            self._paused_until = self._clock() + _PAUSE_SECONDS
        if not self._warned:
            self._warned = True
            # 예외 문장에는 접속 주소가 들어갈 수 있어 이름만 남긴다.
            self._logger.warning(
                "주소 조회 캐시 오류(%s): 캐시 없이 계속한다. 이후 오류는 계수로만 남긴다.",
                type(error).__name__,
            )

    async def _usable_token(self) -> str | None:
        if self._clock() < self._paused_until:
            return None
        token = await self._data_token()
        # run 도중 geo 자료가 바뀌었으면 그때부터 쓰지 않는다.
        if token is None or any(seen != token for seen in self._stats.observed_data_tokens):
            return None
        return token

    async def get(
        self, coord: Coordinate, options: ReverseGeocodeOptions
    ) -> ReverseGeocodeObservation | None:
        token = await self._usable_token()
        if token is None:
            self._stats.cache["bypassed"] += 1
            return None
        try:
            raw = await self._client.get(
                reverse_geocode_cache_key(coord, options, data_token=token)
            )
        except Exception as error:  # noqa: BLE001 - 캐시 오류는 무엇이든 적재를 막지 않는다
            self._note_error(error, pause=True)
            return None
        if raw is None:
            self._stats.cache["miss"] += 1
            return None
        try:
            observation = _decode(cast("bytes | str", raw))
        except Exception:  # noqa: BLE001 - 깊게 중첩된 값의 RecursionError도 깨진 값이다
            self._stats.cache["corrupt"] += 1
            self._stats.cache["miss"] += 1
            return None
        self._stats.cache["hit"] += 1
        # 저장된 답도 이 자료 버전의 답이다. run의 전환 감지가 함께 본다(ADR-109 결정 2).
        self._stats.observed_data_tokens.add(token)
        return observation

    async def put(
        self,
        coord: Coordinate,
        options: ReverseGeocodeOptions,
        observation: ReverseGeocodeObservation,
        *,
        dataset: DatasetRef | None,
    ) -> None:
        token = await self._usable_token()
        # 그 응답이 밝힌 자료 버전이 키의 버전과 같을 때만 저장한다.
        if (
            token is None
            or dataset is None
            or dataset.data_token != token
            or observation.address is None
            or observation.address.bjd_code is None
        ):
            return
        try:
            await self._client.set(
                reverse_geocode_cache_key(coord, options, data_token=token),
                _encode(observation),
                ex=_TTL_SECONDS - random.randrange(_TTL_SPREAD_SECONDS),  # noqa: S311
            )
        except Exception as error:  # noqa: BLE001 - 캐시 오류는 무엇이든 적재를 막지 않는다
            from redis.exceptions import ResponseError

            self._note_error(error, pause=not isinstance(error, ResponseError))
            return
        self._stats.cache["stored"] += 1
