"""Dagster job — 위키백과 보조 안내(ADR-131, 내부 테스트 단계).

공개 place 가운데 관광 소개 원천이 primary인 장소를 한국어 위키백과 문서와 매칭하고, 채택한
문서의 도입부 평문 발췌(CC BY-SA 4.0)를 ``feature.place_wikipedia_matches``에 싣는다. Feature
표는 쓰지 않는다. 한 run은 두 단계다.

1. **판정** — 예산만큼 고른 장소를 판정한다: 위키백과 GeoData ``geosearch``(공개 client
   **Wikipedia-API** ``wikipediaapi.AsyncWikipedia`` 그대로 — ADR-006) → Wikidata ``wbgetentities``
   (라이브러리 범위 밖이라 공개 Action API를 ``httpx``로 직접, 50개씩) → 규칙
   (``kortravelmap.providers.wikipedia``) → 기록(차단 목록·두 번 관측·QID 충돌은 repo가 지킨다).
2. **신선도** — ``matched`` 행 **전부**를 50개씩 묶어 ``prop=info|revisions``(직접 호출)로 최신 판·
   시각·삭제·넘겨주기를 본다. 묵은(설정 시간 이상) 새 판만 ``extracts(exintro)``
   (라이브러리)로 받고, 받은 뒤 판이 그대로인지 한 번 더 확인해 싣는다. 삭제는 요약을 지우고,
   묵은 넘겨주기는 요약을 지우고 재판정을 요청한다. 빈 도입부는 두 번 관측해야 지운다.

**원천 오류는 지우지 않는다.** MediaWiki는 HTTP 200에 ``error`` 본문을 담아 돌려줄 수
있다 — 응답 hook(:func:`raise_on_mediawiki_error`)이 그것을 예외로 바꾼다(라이브러리·직접
호출 모두). ``maxlag``·``ratelimited``·HTTP 429는 ``Retry-After``만큼 그대로 기다린다
(Wikimedia Robot policy — 상한으로 자르지 않는다; 15분을 넘게 기다리라 하면 run을 멈춘다).
5xx·timeout·연결 오류는 지수 대기로 몇 번 다시 묻는다.
그래도 실패하면 그 장소(묶음)만 이번 run에서 건너뛰고 저장값은 그대로 둔다. 연속 실패가
:data:`_MAX_CONSECUTIVE_FAILURES`번이면 원천 장애로 보고 run을 멈춘다.

**원천 형식 변경(schema drift)은 건너뛰지 않고 run을 실패로 끝낸다.** 라이브러리가 읽는
``geosearch``·``extracts`` 응답은 라이브러리 client 전용 응답 hook
(:func:`check_library_response`)이, Map이 읽는 ``wbgetentities``·``prop=info|revisions``는
파서가 "필드 → 원천 키" 표로 확인한다(``kortravelmap.providers.wikipedia`` — 라이브러리는
없는 ``dist``를 거리 0m로 채운다). 어긋난 응답의 내용은 하나도 쓰지 않는다. 범위는
엔드포인트마다 다르다 — 판정 단계(``geosearch``·``wbgetentities``)는 판정만 멈추고,
``extracts``는 도입부 받기만 멈춘다. 둘 다 신선도 확인(삭제·넘겨주기 문서의 요약 정리 —
그것을 하는 유일한 곳)은 계속 돈다. ``prop=info|revisions``가 어긋나면 신선도 확인도 멈춘다. 끝에서
모은 형식 변경 전부를 Dagster ``Failure``로 낸다(엔드포인트·없는 필드·처음 보는 키·공개 식별자 —
제목·QID·feature_id — 를 metadata로, 필드 값은 싣지 않는다).

라이브러리 범위(2026-12-02, Wikipedia-API 0.16.0 재검토): 엔드포인트가
``https://{language}.wikipedia.org/w/api.php``로 고정이라 Wikidata를 부를 수 없고,
``prop=revisions``(판 시각)가 없으며, 모든 질의에 ``redirects=1``을 붙이고(넘겨주기를 알아볼 수
없다) ``info``는 한 번에 제목 하나다. 그래서 두 호출만 직접 부른다 — 설계 문서
``docs/etl/wikipedia-visitor-supplement-etl.md`` §6a.

호출은 직렬이고 호출 사이 최소 간격을 지킨다(1초 넘게 걸린 호출 뒤에는 5초). User-Agent는 설정값
(기본: 일반 클라이언트 이름 + 공개 저장소 URL, 이메일 없음)이다. kill switch
``KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED=false``면 외부 호출 없이 판정 행을 전부 지운다.
"""

import asyncio
import email.utils
import functools
import json
import logging
import math
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, fields
from dataclasses import field as dataclass_field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, TypeVar, cast
from urllib.parse import quote

import httpx
import wikipediaapi
from kortravelcommon.dagster_runtime import single_process_job
from kortravelmap.core.wikipedia_match import WIKIPEDIA_MATCH_RULE_VERSION
from kortravelmap.dto import kst_now
from kortravelmap.infra.outbound_http import outbound_async_client
from kortravelmap.infra.wikipedia_repo import (
    RecordOutcome,
    WikipediaFreshnessUpdate,
    WikipediaMatchedArticle,
    WikipediaMatchWrite,
    WikipediaScopePlace,
)
from kortravelmap.providers.wikipedia import (
    GEOSEARCH_LIMIT,
    GEOSEARCH_RADIUS_M,
    GeoCandidate,
    RevisionStatus,
    WikidataEntity,
    WikimediaSchemaDriftError,
    WikipediaPlace,
    build_wikipedia_supplement,
    check_extracts_payload,
    check_geosearch_payload,
    classify_freshness,
    clean_extract,
    decide_match,
    parse_revision_status,
    parse_wbgetentities,
    place_fingerprint,
    prefilter_titles,
)
from kortravelmap.settings import KorTravelMapSettings

from dagster import (
    MAX_RUNTIME_SECONDS_TAG,
    Failure,
    OpExecutionContext,
    ScheduleDefinition,
    op,
)

from .assets import MAP_POOL_PREFIX
from .run_priority import run_priority_tags
from .schedule_defaults import default_schedule_status
from .schedule_overrides import cron_for_schedule
from .schedules import KST_TIMEZONE
from .upstream_requests import note_upstream_request

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient

__all__ = [
    "PLACE_WIKIPEDIA_JOB_NAME",
    "PLACE_WIKIPEDIA_JOB_TAGS",
    "PLACE_WIKIPEDIA_SCHEDULE_NAME",
    "WIKIPEDIA_JOBS",
    "WIKIPEDIA_POOL",
    "WIKIPEDIA_SCHEDULES",
    "ExtractFollowedRedirect",
    "WikimediaApiError",
    "WikimediaLagError",
    "WikimediaUpstreamError",
    "WikipediaRunResult",
    "check_library_response",
    "fetch_wikidata_entities",
    "fetch_wikipedia_revision_status",
    "place_wikipedia_supplements_job",
    "raise_on_mediawiki_error",
    "refresh_place_wikipedia_supplements_op",
    "run_wikipedia_refresh",
    "select_places",
]

_LOGGER = logging.getLogger(__name__)
_T = TypeVar("_T")

PLACE_WIKIPEDIA_JOB_NAME: Final = "place_wikipedia_supplements"
PLACE_WIKIPEDIA_SCHEDULE_NAME: Final = "place_wikipedia_supplements_monthly_schedule"
PLACE_WIKIPEDIA_JOB_TAGS: Final[dict[str, str]] = {
    "kor_travel_map.job_scope": "enrichment",
    "kor_travel_map.job_kind": PLACE_WIKIPEDIA_JOB_NAME,
    "kor_travel_map.timezone": KST_TIMEZONE,
}
WIKIPEDIA_POOL: Final[str] = f"{MAP_POOL_PREFIX}wikipedia"
"""이 job을 인스턴스 전역에서 하나씩 돌리는 pool(``concurrency.pools.default_limit: 1``) —
Robot policy의 비인증 Action API 동시성 1을 run 사이에서도 지킨다."""
_MAX_RUNTIME_SECONDS: Final = 6 * 3600

WIKIPEDIA_API_URL: Final = "https://ko.wikipedia.org/w/api.php"
WIKIDATA_API_URL: Final = "https://www.wikidata.org/w/api.php"
_BATCH: Final = 50
"""``titles``를 묶는 수 — 비인증 Action API의 한 요청 상한."""
_MAXLAG_SECONDS: Final = 5
_HTTP_TIMEOUT_SECONDS: Final = 30.0
_ATTEMPTS: Final = 4
"""한 호출의 최대 시도(첫 시도 포함)."""
_MAX_CONSECUTIVE_FAILURES: Final = 5
"""장소(신선도 묶음) 단위 연속 실패가 이만큼이면 원천·망 장애로 보고 run을 멈춘다."""
_MAX_HONORED_WAIT_SECONDS: Final = 900.0
"""``Retry-After``가 이보다 길면 그 시간을 기다리며 run 슬롯을 쥐지 않고 run을 멈춘다(더 일찍 다시
묻지 않는다 — Robot policy). 15분은 Robot policy가 5xx 뒤 쉬라고 하는 시간이다."""
_DEFAULT_LAG_WAIT_SECONDS: Final = 5.0
"""``maxlag`` 오류에 ``Retry-After``·``lag``가 없을 때 기다리는 시간(API:Maxlag 권장 5초)."""
_BACKOFF_BASE_SECONDS: Final = 5.0
_SLOW_RESPONSE_SECONDS: Final = 1.0
_SLOW_RESPONSE_PAUSE_SECONDS: Final = 5.0
"""Robot policy — 응답에 1초 넘게 걸린 요청 뒤에는 5초를 쉬고 다음 요청을 보낸다."""
_LAG_CODES: Final = frozenset({"maxlag", "ratelimited"})


class WikimediaUpstreamError(RuntimeError):
    """MediaWiki Action API가 HTTP 200에 담아 돌려준 ``error`` 본문."""

    def __init__(self, code: str, url: str) -> None:
        self.code = code
        self.url = url
        super().__init__(f"MediaWiki error {code}: {url}")


class WikimediaApiError(WikimediaUpstreamError):
    """``maxlag``·``ratelimited`` 밖의 ``error`` 본문 — 다시 묻지 않는다."""


class WikimediaLagError(WikimediaUpstreamError):
    """``maxlag``·``ratelimited`` 오류 본문 — ``wait_seconds``(Retry-After) 뒤 다시 묻는다."""

    def __init__(self, url: str, *, code: str, wait_seconds: float) -> None:
        super().__init__(code, url)
        self.wait_seconds = wait_seconds


class _WikimediaWaitTooLong(RuntimeError):
    """원천이 :data:`_MAX_HONORED_WAIT_SECONDS`보다 오래 기다리라고 했다 — run을 멈춘다."""


def _retry_after_seconds(value: str | None, *, now: datetime | None = None) -> float | None:
    """``Retry-After``(초 또는 HTTP 날짜) → 기다릴 초. 없거나 읽을 수 없으면 ``None``."""
    if value is None:
        return None
    text = value.strip()
    if text.isdigit():
        return float(text)
    try:
        when = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        return None
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


class ExtractFollowedRedirect(RuntimeError):
    """``extracts``가 넘겨주기를 따라갔다(라이브러리가 ``redirects=1``을 강제한다) — 싣지 않는다.

    원 제목(``from_titles``)의 판 상태가 넘겨주기가 아니었다면 형식 변경이다 — 적재 job이
    판 재확인으로
    가른다(받는 사이 넘겨주기가 된 것이면 ``changed_during_fetch``).
    """

    def __init__(self, from_titles: Sequence[str]) -> None:
        self.from_titles = tuple(from_titles)
        super().__init__(f"extracts가 넘겨주기를 따라갔다: {len(self.from_titles)}건")


async def _json_body(response: httpx.Response) -> tuple[bool, object]:
    await response.aread()
    try:
        return True, json.loads(response.content)
    except ValueError:
        return False, None  # JSON이 아니면 호출부가 자기 오류(WikiInvalidJsonError 등)로 다룬다.


async def raise_on_mediawiki_error(response: httpx.Response) -> None:
    """직접 호출 client(Wikidata·판 상태)의 응답 hook — HTTP 200 ``error`` 본문을 예외로 바꾼다.

    ``maxlag``·``ratelimited``는 :class:`WikimediaLagError`(기다릴 초 포함), 그 밖은
    :class:`WikimediaApiError`. 응답 모양은 파서(``parse_wbgetentities``·
    ``parse_revision_status``)가 본다.
    """
    if response.request.url.path != "/w/api.php" or response.status_code != 200:
        return
    parsed, payload = await _json_body(response)
    if parsed:
        _raise_error_body(payload, response)


async def check_library_response(response: httpx.Response) -> None:
    """라이브러리(Wikipedia-API) client 전용 응답 hook — 라이브러리가 읽기 전에 막는다.

    - HTTP 200 ``error`` 본문 → :func:`raise_on_mediawiki_error`와 같은 예외(라이브러리는
      "결과 0건"으로 읽는다 — 원천 지연이 매칭과 요약을 지운다).
    - ``list=geosearch``·``prop=extracts`` 응답 → ``check_geosearch_payload``·
      ``check_extracts_payload``(라이브러리는 없는 키를 ``0``·빈 결과로 채운다).
      ``extracts``가 넘겨주기를 따라갔으면 :class:`ExtractFollowedRedirect`.
    - Map이 라이브러리로 부르는 것은 그 둘뿐이다 — 경로가 ``/w/api.php``가 아니거나 둘 중 어느 것도
      아닌 요청은 라이브러리의 요청 모양이 바뀐 것이다 → 형식 변경(fail-closed; 검사를
      건너뛰지 않는다).
    """
    if response.status_code != 200:
        return  # 라이브러리가 HTTP 오류로 다룬다.
    request = response.request
    if request.url.path != "/w/api.php":
        raise WikimediaSchemaDriftError(
            "library", missing=["/w/api.php"], detail="Wikipedia-API 요청 경로가 바뀌었다"
        )
    params = request.url.params
    if params.get("list") == "geosearch" and "prop" not in params:
        kind = "geosearch"
    elif params.get("prop") == "extracts" and "list" not in params:
        kind = "extracts"
    else:
        raise WikimediaSchemaDriftError(
            "library",
            missing=["list=geosearch|prop=extracts"],
            unseen_keys=params.keys(),
            detail="Wikipedia-API 요청 모양이 geosearch·extracts가 아니다",
        )
    parsed, payload = await _json_body(response)
    if not parsed:
        return  # 라이브러리가 WikiInvalidJsonError로 다룬다.
    _raise_error_body(payload, response)
    if kind == "geosearch":
        check_geosearch_payload(payload)
        return
    followed = check_extracts_payload(payload)
    if followed:
        raise ExtractFollowedRedirect(followed)


def _raise_error_body(payload: object, response: httpx.Response) -> None:
    if not isinstance(payload, dict) or "error" not in payload:
        return
    error = payload["error"]
    code = str(error.get("code") or "unknown") if isinstance(error, dict) else "unknown"
    url = str(response.request.url)
    if code in _LAG_CODES:
        wait = _retry_after_seconds(response.headers.get("Retry-After"))
        if wait is None:
            lag = error.get("lag") if isinstance(error, dict) else None
            wait = (
                max(_DEFAULT_LAG_WAIT_SECONDS, float(lag))
                if isinstance(lag, int | float)
                else _DEFAULT_LAG_WAIT_SECONDS
            )
        raise WikimediaLagError(url, code=code, wait_seconds=wait)
    raise WikimediaApiError(code, url)


def _backoff(attempt: int) -> float:
    """지수 대기(5·10·20초) — 원천이 기다릴 시간을 말하지 않았을 때."""
    return _BACKOFF_BASE_SECONDS * float(2**attempt)


class _WikimediaUpstream:
    """직렬 호출의 간격·재시도·대기를 한곳에서 지킨다(라이브러리·직접 호출 공통)."""

    def __init__(
        self,
        interval: float,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval = interval
        self._sleep = sleep
        self._clock = clock
        self._last_end: float | None = None
        self._pause = 0.0
        self.calls = 0
        self.waited_seconds = 0.0

    async def _pace(self) -> None:
        if self._last_end is None:
            return
        remaining = max(self._interval, self._pause) - (self._clock() - self._last_end)
        if remaining > 0:
            await self._sleep(remaining)

    @staticmethod
    def _wait_for(exc: Exception, attempt: int) -> float | None:
        """재시도할 오류면 기다릴 초, 아니면 ``None``."""
        if isinstance(exc, WikimediaLagError):
            return exc.wait_seconds
        if isinstance(exc, wikipediaapi.WikiRateLimitError):
            if exc.retry_after is not None:
                return float(exc.retry_after)
            return _backoff(attempt)
        if isinstance(exc, wikipediaapi.WikiHttpError) and exc.status_code >= 500:
            return _backoff(attempt)
        if isinstance(exc, wikipediaapi.WikiHttpTimeoutError | wikipediaapi.WikiConnectionError):
            return _backoff(attempt)
        return None

    async def wikimedia_call(self, request: Callable[[], Awaitable[_T]]) -> _T:
        """호출 하나 — 간격을 지키고, 재시도할 오류면 원천이 말한 만큼(없으면 지수) 기다린다."""
        for attempt in range(_ATTEMPTS):
            await self._pace()
            note_upstream_request()
            self.calls += 1
            started = self._clock()
            try:
                return await request()
            except Exception as exc:
                wait = self._wait_for(exc, attempt)
                if wait is None or attempt + 1 == _ATTEMPTS:
                    raise
                if wait > _MAX_HONORED_WAIT_SECONDS:
                    raise _WikimediaWaitTooLong(
                        f"Wikimedia가 {wait:.0f}초 기다리라고 했다(상한 "
                        f"{_MAX_HONORED_WAIT_SECONDS:.0f}초) — 더 일찍 묻지 않고 run을 멈춘다"
                    ) from exc
                self.waited_seconds += wait
                await self._sleep(wait)
            finally:
                ended = self._clock()
                self._pause = (
                    _SLOW_RESPONSE_PAUSE_SECONDS
                    if ended - started > _SLOW_RESPONSE_SECONDS
                    else 0.0
                )
                self._last_end = ended
        raise AssertionError("unreachable")  # pragma: no cover


async def _get_json(http: httpx.AsyncClient, url: str, params: dict[str, str]) -> Any:
    """직접 호출 한 번 → JSON. 오류는 라이브러리 예외로 맞춘다(재시도 판단을 한곳에서 하려고)."""
    try:
        response = await http.get(url, params=params)
    except httpx.TimeoutException as exc:
        raise wikipediaapi.WikiHttpTimeoutError(url) from exc
    except httpx.TransportError as exc:
        raise wikipediaapi.WikiConnectionError(url) from exc
    if response.status_code == 429:
        retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
        raise wikipediaapi.WikiRateLimitError(
            url, None if retry_after is None else math.ceil(retry_after)
        )
    if response.status_code != 200:
        raise wikipediaapi.WikiHttpError(response.status_code, url)
    try:
        return response.json()
    except ValueError as exc:
        raise wikipediaapi.WikiInvalidJsonError(url) from exc


async def fetch_wikidata_entities(
    http: httpx.AsyncClient, upstream: _WikimediaUpstream, titles: Sequence[str]
) -> dict[str, WikidataEntity]:
    """한국어 문서 제목들 → Wikidata 항목(``wbgetentities``, ``sites=kowiki``, 50개씩)."""
    result: dict[str, WikidataEntity] = {}
    unique = list(dict.fromkeys(titles))
    for start in range(0, len(unique), _BATCH):
        batch = unique[start : start + _BATCH]
        params = {
            "action": "wbgetentities",
            "sites": "kowiki",
            "titles": "|".join(batch),
            "props": "claims|labels|aliases|sitelinks",
            "languages": "ko",
            "sitefilter": "kowiki",
            "format": "json",
            "maxlag": str(_MAXLAG_SECONDS),
        }
        payload = await upstream.wikimedia_call(
            functools.partial(_get_json, http, WIKIDATA_API_URL, params)
        )
        if not isinstance(payload, dict):
            raise WikimediaSchemaDriftError(
                "wbgetentities", missing=["(object)"], detail="응답이 객체가 아니다"
            )
        result.update(parse_wbgetentities(payload, titles=batch))
    return result


async def fetch_wikipedia_revision_status(
    http: httpx.AsyncClient, upstream: _WikimediaUpstream, titles: Sequence[str]
) -> dict[str, RevisionStatus]:
    """문서 제목들(최대 50) → 최신 판·시각·삭제·넘겨주기(``prop=info|revisions``, 한 번).

    Wikipedia-API는 판 시각을 주지 않고 여러 제목을 한 번에 묻지 못한다 — 그래서 직접 부른다.
    넘겨주기는 따라가지 않는다(``redirects`` 없음) — 넘겨주기 문서 자신의 판 시각으로 묵었는지 본다.
    """
    if not titles:
        return {}
    if len(titles) > _BATCH:
        raise ValueError(f"revision 조회는 한 번에 {_BATCH}건까지다")
    params = {
        "action": "query",
        "prop": "info|revisions",
        "inprop": "url",
        "rvprop": "ids|timestamp",
        "titles": "|".join(titles),
        "format": "json",
        "formatversion": "2",
        "maxlag": str(_MAXLAG_SECONDS),
    }
    payload = await upstream.wikimedia_call(lambda: _get_json(http, WIKIPEDIA_API_URL, params))
    if not isinstance(payload, dict):
        raise WikimediaSchemaDriftError(
            "info|revisions", missing=["(object)"], detail="응답이 객체가 아니다"
        )
    return parse_revision_status(payload, titles)


async def _geo_candidates(
    wiki: wikipediaapi.AsyncWikipedia, upstream: _WikimediaUpstream, place: WikipediaPlace
) -> list[GeoCandidate]:
    if place.lat is None or place.lon is None:
        return []
    lat, lon = place.lat, place.lon
    pages = await upstream.wikimedia_call(
        lambda: wiki.geosearch(
            coord=wikipediaapi.GeoPoint(lat=lat, lon=lon),
            radius=GEOSEARCH_RADIUS_M,
            limit=GEOSEARCH_LIMIT,
        )
    )
    candidates: list[GeoCandidate] = []
    for title, page in pages.items():
        meta = page.geosearch_meta
        if meta is None:
            # 라이브러리 0.16.0은 geosearch 결과마다 거리 메타를 붙인다 — 없으면 라이브러리 변경.
            raise WikimediaSchemaDriftError(
                "geosearch",
                missing=["geosearch_meta"],
                detail="Wikipedia-API가 거리 메타를 주지 않았다",
            )
        candidates.append(
            GeoCandidate(title=str(title), distance_m=float(meta.dist), lat=meta.lat, lon=meta.lon)
        )
    return candidates


async def _article_extract(
    wiki: wikipediaapi.AsyncWikipedia, upstream: _WikimediaUpstream, title: str
) -> str | None:
    """도입부 평문(``exintro``·``explaintext`` — ``ExtractFormat.WIKI``).

    넘겨주기를 따라갔으면 ``None``.

    없는 문서면 라이브러리가 빈 문자열을 준다 — 뒤의 판 재확인이 삭제로 다룬다(빈 도입부로
    싣지 않는다). 라이브러리는 ``redirects=1``을 강제하므로 넘겨주기가 된 문서를 물으면 대상 문서의
    도입부가 온다 — 응답 hook이 :class:`ExtractFollowedRedirect`로 막고, 여기서 ``None``으로
    돌려준다.
    """
    try:
        extract = await upstream.wikimedia_call(
            lambda: wiki.extracts(wiki.page(title), exintro=1)
        )
    except ExtractFollowedRedirect:
        return None
    if not isinstance(extract, str):
        raise WikimediaSchemaDriftError(
            "extracts", missing=["extract"], detail="Wikipedia-API가 문자열을 주지 않았다"
        )
    return extract


def _as_place(place: WikipediaScopePlace) -> WikipediaPlace:
    return WikipediaPlace(
        feature_id=place.feature_id,
        name=place.name,
        lon=place.lon,
        lat=place.lat,
        address_text=place.address_text,
        heritage_key=place.heritage_key,
        has_description=place.has_description,
        blocked_qids=place.blocked_qids,
    )


def _priority(
    place: WikipediaScopePlace, *, now: datetime, unmatched_recheck: timedelta
) -> int | None:
    """판정 우선순위(작을수록 먼저) — 판정할 필요가 없으면 ``None``.

    0 입력 지문(이름·좌표·국가유산 키) 바뀜 — 공개 중인 판정이 남의 것일 수 있다(최우선).
    1 강등 두 번째 관측 대기·재판정 요청(문서 삭제·넘겨주기·QID 놓음).
    2 규칙 판 바뀜. 3 판정한 적 없음. 4 오래된 미매칭·모호(``unmatched_recheck``).
    매칭된 장소는 주기로 재판정하지 않는다 — 문서 쪽 변화는 매 run 신선도 확인이 본다.
    """
    if place.state is None:
        return 3
    if place.place_fingerprint != place_fingerprint(_as_place(place)):
        return 0
    if place.demotion_observed_at is not None or place.recheck_requested:
        return 1
    if place.rule_version != WIKIPEDIA_MATCH_RULE_VERSION:
        return 2
    if place.state != "matched" and (
        place.decided_at is None or place.decided_at <= now - unmatched_recheck
    ):
        return 4
    return None


def select_places(
    places: Sequence[WikipediaScopePlace],
    *,
    budget: int,
    unmatched_recheck_days: int,
    now: datetime,
) -> list[WikipediaScopePlace]:
    """이번 run이 판정할 장소(ADR-131 §3 순서 — :func:`_priority`, 같은 순위면 원천 소개문 없는
    곳 → 오래된 판정 → feature_id)."""
    recheck = timedelta(days=unmatched_recheck_days)
    epoch = datetime.min.replace(tzinfo=now.tzinfo)
    ranked: list[tuple[tuple[int, bool, datetime, str], WikipediaScopePlace]] = []
    for place in places:
        rank = _priority(place, now=now, unmatched_recheck=recheck)
        if rank is not None:
            key = (rank, place.has_description, place.decided_at or epoch, place.feature_id)
            ranked.append((key, place))
    ranked.sort(key=lambda item: item[0])
    return [place for _, place in ranked[:budget]]


@dataclass(slots=True)
class WikipediaRunResult:
    """한 run의 결과 계수."""

    enabled: bool = True
    scope: int = 0
    due: int = 0
    decided: int = 0
    matched: int = 0
    ambiguous: int = 0
    unmatched: int = 0
    blocked: int = 0
    demotion_pending: int = 0
    qid_taken: int = 0
    qid_conflict: int = 0
    took_qid: int = 0
    freshness_checked: int = 0
    summaries_set: int = 0
    summaries_unchanged: int = 0
    summaries_cleared: int = 0
    revisions_unsettled: int = 0
    changed_during_fetch: int = 0
    empty_intro: int = 0
    failed: int = 0
    pruned: int = 0
    purged: int = 0
    requests: int = 0
    waited_seconds: float = 0.0

    def metadata(self) -> dict[str, object]:
        return {item.name: getattr(self, item.name) for item in fields(self)}


class _FailureBudget:
    """장소(묶음) 단위 연속 실패를 센다 — 넘으면 run을 멈춘다."""

    def __init__(
        self, result: WikipediaRunResult, upstream: _WikimediaUpstream, log: Any
    ) -> None:
        self._result = result
        self._upstream = upstream
        self._log = log
        self.consecutive = 0

    def ok(self) -> None:
        self.consecutive = 0

    def fail(self, what: str, exc: Exception) -> None:
        if isinstance(exc, WikimediaSchemaDriftError):
            # 형식 변경은 장소 하나의 일시 실패가 아니다 — 호출부가 _DriftLog로 다뤄야 한다.
            raise exc
        self._result.failed += 1
        self.consecutive += 1
        self._log.warning(
            "위키백과 %s 실패(이번 run 건너뜀, 저장값 유지): error=%s", what, type(exc).__name__
        )
        if self.consecutive >= _MAX_CONSECUTIVE_FAILURES:
            raise Failure(
                description=(
                    f"위키백과/Wikidata 호출이 연속 {self.consecutive}번 실패했다 — 원천·망 "
                    "장애로 보고 멈춘다(저장값은 그대로다)"
                ),
                metadata=cast(Any, self._result.metadata() | {"requests": self._upstream.calls}),
            ) from exc


@dataclass(slots=True)
class _DriftLog:
    """이번 run의 형식 변경 — 엔드포인트마다 멈추는 범위가 다르다(모듈 docstring).

    판정 단계(``geosearch``·``wbgetentities``)는 판정만, ``extracts``는 도입부 받기만 멈춘다.
    신선도 확인
    (삭제·넘겨주기 문서의 요약 정리)은 계속 돈다. ``prop=info|revisions``는 신선도 확인도 멈춘다(그
    예외는 호출부 밖으로 나간다). 끝에서 모은 것 전부를 ``Failure``로 낸다.
    """

    errors: list[WikimediaSchemaDriftError] = dataclass_field(default_factory=list)
    extracts_stopped: bool = False

    def record(self, exc: WikimediaSchemaDriftError, **identifiers: str | None) -> None:
        exc.add_context(**identifiers)
        self.errors.append(exc)

    def failure(self, result: "WikipediaRunResult", requests: int) -> Failure:
        endpoints = list(dict.fromkeys(exc.endpoint for exc in self.errors))
        stopped_freshness = "info|revisions" in endpoints
        description = (
            f"Wikimedia 원천 형식 변경 {len(self.errors)}건({', '.join(endpoints)}) — "
            "어긋난 응답의 "
            "내용은 하나도 쓰지 않았다. 이번 run에서 그 전에 판정·갱신한 장소는 그대로 남는다. "
            + (
                "판 상태(info|revisions)가 어긋나 신선도 확인도 멈췄다. "
                if stopped_freshness
                else "신선도 확인(삭제·넘겨주기 요약 정리)은 끝까지 돌았다. "
            )
            + " | ".join(str(exc) for exc in self.errors)
        )
        metadata = result.metadata() | {
            "requests": requests,
            "schema_drift_count": len(self.errors),
            "schema_drift_endpoint": ", ".join(endpoints),
            "schema_drift_missing": " | ".join(", ".join(e.missing_fields) for e in self.errors),
            "schema_drift_unseen_keys": " | ".join(", ".join(e.unseen_keys) for e in self.errors),
            "schema_drift_identifiers": " | ".join(
                ", ".join(f"{key}={value}" for key, value in e.context.items())
                for e in self.errors
            ),
        }
        return Failure(description=description, metadata=cast(Any, metadata))


_UPSTREAM_ERRORS: Final = (
    wikipediaapi.WikipediaException,
    WikimediaUpstreamError,
    httpx.HTTPError,
    ValueError,
    KeyError,
)
"""장소(묶음) 하나만 건너뛸 오류 — 원천 오류·응답 모양 오류. 저장값은 건드리지 않는다."""


async def run_wikipedia_refresh(
    client: "AsyncKorTravelMapClient",
    settings: KorTravelMapSettings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = kst_now,
    log: Any = _LOGGER,
) -> WikipediaRunResult:
    """한 run — kill switch·정리·판정·신선도(장소·문서마다 짧은 transaction)."""
    result = WikipediaRunResult(enabled=settings.wikipedia_enabled)
    if not settings.wikipedia_enabled:
        result.purged = await client.purge_wikipedia_matches()
        log.info("위키백과 보조 안내 꺼짐 — 판정·요약 %d행을 지웠다(외부 호출 없음)", result.purged)
        return result
    result.pruned = await client.prune_wikipedia_matches()
    places = await client.list_wikipedia_scope_places()
    result.scope = len(places)
    selected = select_places(
        places,
        budget=settings.wikipedia_run_place_budget,
        unmatched_recheck_days=settings.wikipedia_unmatched_recheck_days,
        now=now(),
    )
    result.due = len(selected)
    upstream = _WikimediaUpstream(
        settings.wikipedia_request_interval_seconds, sleep=sleep, clock=clock
    )
    failures = _FailureBudget(result, upstream, log)
    drifts = _DriftLog()
    base_kwargs: dict[str, Any] = {"timeout": _HTTP_TIMEOUT_SECONDS}
    if transport is not None:
        base_kwargs["transport"] = transport
    # 라이브러리 client와 직접 호출 client는 hook이 다르다 — 라이브러리 요청은 모양까지 확인한다
    # (geosearch·extracts 밖이면 형식 변경, fail-closed).
    wiki = wikipediaapi.AsyncWikipedia(
        user_agent=settings.wikipedia_user_agent,
        language="ko",
        extract_format=wikipediaapi.ExtractFormat.WIKI,
        extra_api_params={"maxlag": _MAXLAG_SECONDS},
        max_retries=0,  # 재시도·대기는 _WikimediaUpstream 한곳에서(Retry-After를 그대로 지킨다).
        event_hooks={"response": [check_library_response]},
        **base_kwargs,
    )
    try:
        async with outbound_async_client(
            target="wikipedia",
            headers={"User-Agent": settings.wikipedia_user_agent},
            event_hooks={"response": [raise_on_mediawiki_error]},
            **base_kwargs,
        ) as http:
            for place in selected:
                try:
                    write = await _decide_one(wiki, http, upstream, place)
                    outcome = await client.record_wikipedia_match(write)
                except WikimediaSchemaDriftError as exc:
                    # 판정만 멈춘다 — 신선도 확인(삭제·넘겨주기 정리)은 아래에서 그대로 돈다.
                    drifts.record(exc, feature_id=place.feature_id)
                    break
                except _UPSTREAM_ERRORS as exc:
                    failures.fail(f"판정(feature_id={place.feature_id})", exc)
                    continue
                failures.ok()
                _count_decision(result, write, outcome)
            try:
                await _refresh_freshness(
                    client,
                    wiki,
                    http,
                    upstream,
                    failures,
                    drifts,
                    result,
                    settle=timedelta(hours=settings.wikipedia_revision_settle_hours),
                    now=now,
                )
            except WikimediaSchemaDriftError as exc:
                drifts.record(exc)  # 판 상태가 어긋났다 — 신선도 확인을 멈춘다.
    except _WikimediaWaitTooLong as exc:
        raise Failure(
            description=str(exc),
            metadata=cast(Any, result.metadata() | {"requests": upstream.calls}),
        ) from exc
    finally:
        # Wikipedia-API에는 닫기 API가 없다 — 안쪽 httpx client(비공개 속성 ``_client``)를 닫아
        # 연결을 남기지 않는다. 라이브러리 판을 올릴 때 이 속성을 다시 확인한다(설계 문서 §6a).
        inner = getattr(wiki, "_client", None)
        if isinstance(inner, httpx.AsyncClient):
            await inner.aclose()
        result.requests = upstream.calls
        result.waited_seconds = round(upstream.waited_seconds, 1)
    if drifts.errors:
        raise drifts.failure(result, upstream.calls) from drifts.errors[0]
    return result


async def _decide_one(
    wiki: wikipediaapi.AsyncWikipedia,
    http: httpx.AsyncClient,
    upstream: _WikimediaUpstream,
    place: WikipediaScopePlace,
) -> WikipediaMatchWrite:
    target = _as_place(place)
    geo: list[GeoCandidate] = []
    entities: dict[str, WikidataEntity] = {}
    if target.lon is not None and target.lat is not None:
        geo = await _geo_candidates(wiki, upstream, target)
        titles = prefilter_titles(target, geo)
        if titles:
            entities = await fetch_wikidata_entities(http, upstream, titles)
    decision = decide_match(target, geo, entities)
    return WikipediaMatchWrite(
        feature_id=place.feature_id,
        state=decision.state,
        reason=decision.reason,
        wikidata_qid=decision.qid,
        article_title=decision.title,
        place_name=place.name,
        place_fingerprint=place_fingerprint(target),
        rule_version=WIKIPEDIA_MATCH_RULE_VERSION,
        evidence=decision.evidence,
        match_method=decision.method,
    )


def _count_decision(
    result: WikipediaRunResult, write: WikipediaMatchWrite, outcome: RecordOutcome
) -> None:
    result.decided += 1
    if outcome == "demotion_pending":
        result.demotion_pending += 1
        return
    if outcome == "blocked":
        result.blocked += 1
        result.unmatched += 1
        return
    if outcome == "qid_taken":
        result.qid_taken += 1
        result.ambiguous += 1
        return
    if outcome == "qid_conflict":
        result.qid_conflict += 1
        result.ambiguous += 1
        return
    if outcome == "took_qid":
        result.took_qid += 1
    if write.state == "matched":
        result.matched += 1
    elif write.state == "ambiguous":
        result.ambiguous += 1
    else:
        result.unmatched += 1


def _source_url(status: RevisionStatus, title: str) -> str:
    """문서 URL — 원천이 준 ``fullurl``이 한국어 위키백과 https면 그것, 아니면 제목으로 만든다."""
    if status.url is not None and status.url.startswith("https://ko.wikipedia.org/"):
        return status.url
    return "https://ko.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="")


async def _refresh_freshness(
    client: "AsyncKorTravelMapClient",
    wiki: wikipediaapi.AsyncWikipedia,
    http: httpx.AsyncClient,
    upstream: _WikimediaUpstream,
    failures: _FailureBudget,
    drifts: _DriftLog,
    result: WikipediaRunResult,
    *,
    settle: timedelta,
    now: Callable[[], datetime],
) -> None:
    """``matched`` 행 전부를 50개씩 신선도 확인한다(ADR-131 §5).

    판 상태(``info|revisions``)의 형식 변경은 밖으로 낸다 — 신선도 확인을 멈춘다.
    도입부(``extracts``)의
    형식 변경은 ``drifts``에 남기고 도입부 받기만 멈춘다(삭제·넘겨주기 정리는 계속).
    """
    articles = await client.list_wikipedia_matched_articles()
    for start in range(0, len(articles), _BATCH):
        batch = articles[start : start + _BATCH]
        titles = list(dict.fromkeys(article.article_title for article in batch))
        try:
            statuses = await fetch_wikipedia_revision_status(http, upstream, titles)
        except WikimediaSchemaDriftError as exc:
            exc.add_context(subject=titles[0])
            raise
        except _UPSTREAM_ERRORS as exc:
            failures.fail(f"신선도 확인({len(titles)}건 묶음)", exc)
            continue
        failures.ok()
        to_fetch: list[tuple[WikipediaMatchedArticle, RevisionStatus]] = []
        for article in batch:
            status = statuses[article.article_title]
            result.freshness_checked += 1
            action = classify_freshness(
                status, stored_revision_id=article.revision_id, now=now(), settle=settle
            )
            if action == "unchanged":
                result.summaries_unchanged += 1
                await client.apply_wikipedia_freshness(_update(article, "touch"))
            elif action in ("unsettled", "redirect_unsettled"):
                result.revisions_unsettled += 1
            elif action in ("missing", "redirect"):
                if await client.apply_wikipedia_freshness(
                    _update(article, "clear", reason=action)
                ):
                    result.summaries_cleared += 1
            else:
                to_fetch.append((article, status))
        await _load_settled_summaries(
            client, wiki, http, upstream, failures, drifts, result, to_fetch, now=now
        )


async def _load_settled_summaries(
    client: "AsyncKorTravelMapClient",
    wiki: wikipediaapi.AsyncWikipedia,
    http: httpx.AsyncClient,
    upstream: _WikimediaUpstream,
    failures: _FailureBudget,
    drifts: _DriftLog,
    result: WikipediaRunResult,
    to_fetch: Sequence[tuple[WikipediaMatchedArticle, RevisionStatus]],
    *,
    now: Callable[[], datetime],
) -> None:
    """묵은 새 판의 도입부를 받고, 그사이 판이 그대로인지 한 번 더 확인한 뒤 싣는다.

    도입부가 넘겨주기를 따라갔으면(``None``) 싣지 않는다. 재확인에서도 넘겨주기가 아니라면 판 상태와
    ``extracts``가 어긋난 것이다 → 형식 변경(``extracts`` 범위 — 도입부 받기를 멈춘다).
    """
    if not to_fetch or drifts.extracts_stopped:
        return
    extracts: dict[str, str | None] = {}
    for article, _status in to_fetch:
        if article.article_title in extracts:
            continue
        try:
            extracts[article.article_title] = await _article_extract(
                wiki, upstream, article.article_title
            )
        except WikimediaSchemaDriftError as exc:
            drifts.record(exc, subject=article.article_title, feature_id=article.feature_id)
            drifts.extracts_stopped = True
            break
        except _UPSTREAM_ERRORS as exc:
            failures.fail("도입부 받기", exc)
            continue
        failures.ok()
    fetched = [
        (article, status) for article, status in to_fetch if article.article_title in extracts
    ]
    if not fetched:
        return
    try:
        confirm = await fetch_wikipedia_revision_status(
            http, upstream, list(dict.fromkeys(article.article_title for article, _ in fetched))
        )
    except WikimediaSchemaDriftError as exc:
        exc.add_context(subject=fetched[0][0].article_title)
        raise
    except _UPSTREAM_ERRORS as exc:
        failures.fail("판 재확인", exc)
        return
    failures.ok()
    for article, status in fetched:
        again = confirm[article.article_title]
        if again.missing or again.redirect or again.revision_id != status.revision_id:
            # 받는 사이 판이 바뀌었다(넘겨주기가 된 것 포함) — 이번엔 싣지 않는다(저장된 요약 유지).
            result.changed_during_fetch += 1
            continue
        extract = extracts[article.article_title]
        if extract is None:
            # 판 상태는 두 번 다 "넘겨주기 아님"인데 extracts는 넘겨주기를 따라갔다 — 싣지 않는다.
            drifts.record(
                WikimediaSchemaDriftError(
                    "extracts",
                    missing=["redirect"],
                    detail="판 상태는 넘겨주기가 아닌데 extracts가 넘겨주기를 따라갔다",
                    subject=article.article_title,
                ),
                feature_id=article.feature_id,
            )
            drifts.extracts_stopped = True
            continue
        if status.revision_id is None or status.timestamp is None:
            continue
        retrieved_at = now()
        supplement = build_wikipedia_supplement(
            title=article.article_title,
            qid=article.wikidata_qid,
            revision_id=status.revision_id,
            revision_timestamp=status.timestamp,
            source_url=_source_url(status, article.article_title),
            extract=clean_extract(extract),
            retrieved_at=retrieved_at,
        )
        if supplement is None:
            result.empty_intro += 1
            await client.apply_wikipedia_freshness(_update(article, "empty_intro"))
            continue
        if await client.apply_wikipedia_freshness(
            WikipediaFreshnessUpdate(
                feature_id=article.feature_id,
                wikidata_qid=article.wikidata_qid,
                article_title=article.article_title,
                action="set",
                summary=supplement,
            )
        ):
            result.summaries_set += 1


def _update(
    article: WikipediaMatchedArticle, action: Any, *, reason: str | None = None
) -> WikipediaFreshnessUpdate:
    return WikipediaFreshnessUpdate(
        feature_id=article.feature_id,
        wikidata_qid=article.wikidata_qid,
        article_title=article.article_title,
        action=action,
        reason=reason,
    )


@op(
    name="refresh_place_wikipedia_supplements",
    required_resource_keys={"kor_travel_map_client"},
    pool=WIKIPEDIA_POOL,
)
async def refresh_place_wikipedia_supplements_op(context: OpExecutionContext) -> dict[str, object]:
    """위키백과 보조 안내를 판정·갱신한다(ADR-131). pool이 인스턴스 전역에서 한 run씩 돌린다."""
    client = cast("AsyncKorTravelMapClient", context.resources.kor_travel_map_client)
    result = await run_wikipedia_refresh(client, KorTravelMapSettings(), log=context.log)
    metadata = result.metadata()
    context.add_output_metadata(metadata)
    return metadata


@single_process_job(
    name=PLACE_WIKIPEDIA_JOB_NAME,
    tags={
        **PLACE_WIKIPEDIA_JOB_TAGS,
        MAX_RUNTIME_SECONDS_TAG: str(_MAX_RUNTIME_SECONDS),
        **run_priority_tags(PLACE_WIKIPEDIA_JOB_NAME),
    },
    description=(
        "관광 소개 원천 place를 한국어 위키백과 문서와 매칭하고 도입부 평문 발췌(CC BY-SA 4.0)를 "
        "보조 안내로 싣는다(ADR-131). Feature 표는 쓰지 않는다. KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED="
        "false면 판정 행을 전부 지운다."
    ),
)
def place_wikipedia_supplements_job() -> None:
    """위키백과 보조 안내 job."""
    refresh_place_wikipedia_supplements_op()


WIKIPEDIA_JOBS: Final = (place_wikipedia_supplements_job,)

WIKIPEDIA_SCHEDULES: Final = (
    ScheduleDefinition(
        name=PLACE_WIKIPEDIA_SCHEDULE_NAME,
        job=place_wikipedia_supplements_job,
        cron_schedule=cron_for_schedule(PLACE_WIKIPEDIA_SCHEDULE_NAME, "10 3 6 * *"),
        execution_timezone=KST_TIMEZONE,
        # 기본 STOPPED — 내부 테스트 단계는 소량 수동 실행만 하고, 표본 감사가 끝난 뒤에 켠다
        # (ADR-131 §7).
        default_status=default_schedule_status(PLACE_WIKIPEDIA_SCHEDULE_NAME),
        tags={**PLACE_WIKIPEDIA_JOB_TAGS, MAX_RUNTIME_SECONDS_TAG: str(_MAX_RUNTIME_SECONDS)},
        description="위키백과 보조 안내 월간 판정·신선도 확인(매월 6일 03:10 KST, 기본 STOPPED).",
    ),
)
