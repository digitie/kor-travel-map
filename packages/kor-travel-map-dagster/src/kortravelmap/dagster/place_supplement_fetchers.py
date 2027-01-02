"""장소 보조 자료 원천 호출 — ``python-*-api``를 불러 항목으로 바꾼다.

파일이나 목록 하나로 된 자료는 끝까지 받지 못하면 예외로 멈추고, 저장한 행은 그대로 남는다. 장소·
시군구·쪽마다 따로 부르는 자료는 받은 만큼을 :class:`SupplementBatch`로 돌려준다.

- 한 곳의 오류는 일시 오류라도 건너뛰고 센다. 많으면 받은 것을 저장한 뒤 실행을 실패로 끝낸다.
- 하루 몫이 끝났거나 일시 오류가 잇달아 나면 거기서 멈춘다. 다음 실행이 이어 받는다.
- 장소와 시군구는 날짜마다 다른 차례로 받는다. 같은 곳에 늘 막히지 않는다.

요청은 실제로 보낼 때마다 ``_travel_transport``가 센다.
"""

from __future__ import annotations

import importlib
import time
from collections import Counter, defaultdict
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Hashable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import partial
from hashlib import blake2b
from typing import Any, Final, cast
from zoneinfo import ZoneInfo

from kortravelmap.core.place_supplement import SupplementItem, without_past_forecast
from kortravelmap.infra.outbound_http import (
    DATAGOKR_CALL_TARGET,
    ENCKC_CALL_TARGET,
    KRHERITAGE_CALL_TARGET,
    VISITKOREA_CALL_TARGET,
)
from kortravelmap.infra.provider_credentials import effective_credential
from kortravelmap.providers.place_supplements import (
    barrier_free_hotel_items,
    barrier_free_items,
    barrier_free_payload,
    century_store_items,
    city_tour_items,
    concentration_items,
    encyclopedia_items,
    good_price_store_items,
    heritage_boundary_items,
    palace_building_items,
    spot100_items,
)
from kortravelmap.settings import KorTravelMapSettings

from .assets import TourApiDailyBudgetExhausted, _tourapi_auth_failure
from .provider_fetchers import (
    _travel_transport,
    _visitkorea_service_key,
    provider_call_retry_budget,
    provider_call_with_retry,
    tourapi_declared_total_count,
)
from .quota_exhaustion import quota_exhaustion_cause
from .upstream_retry import RetryBudget
from .upstream_transient import is_transient_upstream_failure

__all__ = [
    "BARRIER_FREE_DETAILS_PER_RUN",
    "SupplementBatch",
    "SupplementManySkipped",
    "SupplementSourceIncomplete",
    "fetch_supplement_barrier_free",
    "fetch_supplement_barrier_free_hotels",
    "fetch_supplement_century_stores",
    "fetch_supplement_city_tours",
    "fetch_supplement_concentration",
    "fetch_supplement_encyclopedia",
    "fetch_supplement_good_price_stores",
    "fetch_supplement_heritage_boundaries",
    "fetch_supplement_palace_buildings",
    "fetch_supplement_spot100",
]

_KST: Final = ZoneInfo("Asia/Seoul")
_PAGE_SIZE: Final = 1000
_MAX_PAGES: Final = 60
_ENCYCLOPEDIA_PAGE_SIZE: Final = 100
_ENCYCLOPEDIA_MAX_PAGES: Final = 400
BARRIER_FREE_DETAILS_PER_RUN: Final = 400
"""한 번에 상세와 사진을 받는 장소 수. 나머지는 다음 실행이 이어 받는다."""

BeforeCall = Callable[[], None]


class SupplementSourceIncomplete(RuntimeError):
    """원천 목록을 끝까지 받지 못했다 — 저장한 행을 바꾸지 않는다."""


class SupplementManySkipped(RuntimeError):
    """따로 받는 곳 가운데 실패한 곳이 많다 — 응답 모양이 바뀌었을 수 있다."""


@dataclass(slots=True)
class SupplementBatch:
    """한 번에 받은 것."""

    items: list[SupplementItem]
    is_complete: bool = True
    """``False``면 목록을 다 받지 못했다. 받은 행만 바꾼다."""
    stopped: str | None = None
    """일찍 멈춘 까닭. 다음 실행이 이어 받는다."""
    skipped: dict[str, str] = field(default_factory=dict)
    """건너뛴 곳 → 까닭."""
    failure: Exception | None = None
    """받은 것을 저장한 뒤 실행을 실패로 끝낼 까닭."""


SKIPPED_MAX: Final = 10
"""한 실행에서 건너뛰어도 되는 곳의 수. 넘으면 받은 것을 저장한 뒤 실패로 끝낸다. 잇달아 넘으면 응답
모양이 바뀐 것으로 보고 더 부르지 않는다."""
OUTAGE_STREAK: Final = 3
"""일시 오류가 이만큼 잇달아 나면 원천 전체의 장애로 보고 멈춘다."""
_FETCH_SECONDS: Final = 2_700
"""받는 데 쓰는 시간. 작업의 상한(1시간)에 걸리면 받은 것도 저장하지 못한다."""


def _daily_order[T](values: Iterable[T], key: Callable[[T], str], today: date | None) -> list[T]:
    """날짜마다 다른 차례. 늘 실패하는 곳이 몰려 있어도 그 뒤가 날마다 막히지 않는다."""
    day = today or datetime.now(_KST).date()
    return sorted(values, key=lambda value: blake2b(f"{day}:{key(value)}".encode()).digest())


class _Progress:
    """여러 곳을 차례로 받으며 건너뛸지, 멈출지 정한다."""

    def __init__(self, *, outage_fails: bool = False) -> None:
        self.received = 0
        self.skipped: dict[str, str] = {}
        self.stopped: str | None = None
        self.failure: Exception | None = None
        self._outage_fails = outage_fails
        self._outages = 0
        self._errors = 0
        self._last_error: Exception | None = None
        self._deadline = time.monotonic() + _FETCH_SECONDS

    def walk[T](self, values: Iterable[T]) -> Iterator[T]:
        """받을 곳을 차례로 준다. 더 받을 곳이 남았는데 멈춰야 하면 까닭을 적고 끝낸다."""
        for value in values:
            if self.stopped is not None or self.failure is not None:
                break
            if self._errors > SKIPPED_MAX:
                self.stopped = "오류가 잇달아 난다"
                break
            if self._outages >= OUTAGE_STREAK:
                self._stop("원천이 잠시 답하지 않는다", self._last_error)
                break
            if time.monotonic() > self._deadline:
                self._stop("받을 시간이 다 됐다")
                break
            yield value
        if self.failure is None and len(self.skipped) > SKIPPED_MAX:
            self.failure = SupplementManySkipped(
                f"{len(self.skipped)}곳을 받지 못했다. 첫 오류: {next(iter(self.skipped.items()))}"
            )

    def _stop(self, reason: str, cause: Exception | None = None) -> None:
        self.stopped = reason
        if self._outage_fails or not self.received:
            self.failure = cause or SupplementSourceIncomplete(reason)

    def succeeded(self) -> None:
        self.received += 1
        self._outages = self._errors = 0

    def failed(self, key: str, exc: Exception) -> None:
        """한 곳의 실패를 적는다. 아무것도 받기 전의 한도 초과와 권한 오류는 그대로 올린다."""
        if isinstance(exc, TourApiDailyBudgetExhausted) or quota_exhaustion_cause(exc) is not None:
            if not self.received:
                raise exc
            self.stopped = "하루 몫을 다 썼다"
            return
        if _tourapi_auth_failure(exc) is not None:
            if not self.received:
                raise exc
            self.failure = exc
            return
        self.skipped[key] = f"{type(exc).__name__}: {exc}"[:200]
        self._last_error = exc
        if is_transient_upstream_failure(exc):
            self._outages += 1
        else:
            self._outages = 0
            self._errors += 1


async def fetch_supplement_heritage_boundaries(
    settings: KorTravelMapSettings,
) -> SupplementBatch:
    HeritageClient = cast(Any, importlib.import_module("krheritage")).HeritageClient

    async with (
        _travel_transport(KRHERITAGE_CALL_TARGET) as logged,
        HeritageClient(http_transport=logged) as client,
    ):
        items, skipped = heritage_boundary_items(await client.gis.boundaries())
    return SupplementBatch(
        items, skipped={reason: f"{count}행" for reason, count in skipped.items()}
    )


async def fetch_supplement_palace_buildings(settings: KorTravelMapSettings) -> SupplementBatch:
    """궁궐·종묘 다섯 곳의 전각. 한 곳이라도 못 받으면 받은 곳만 바꾸고 실패로 끝낸다."""
    HeritageClient = cast(Any, importlib.import_module("krheritage")).HeritageClient

    buildings: list[Any] = []
    missing: dict[str, Exception] = {}
    budget = provider_call_retry_budget(settings, expected_calls=5)
    async with (
        _travel_transport(KRHERITAGE_CALL_TARGET) as logged,
        HeritageClient(http_transport=logged) as client,
    ):
        for palace_number in range(1, 6):
            label = f"궁궐 {palace_number}번"
            try:
                rows = await provider_call_with_retry(
                    partial(client.palace.buildings, palace_number), label=label, budget=budget
                )
                if not rows:
                    raise SupplementSourceIncomplete(f"{label}의 전각이 0건이다")
            except Exception as exc:  # noqa: BLE001 — 다른 궁궐은 받는다
                missing[label] = exc
                continue
            buildings.extend(rows)
    first = next(iter(missing.values()), None)
    if first is not None and not buildings:
        raise first
    return SupplementBatch(
        palace_building_items(buildings),
        is_complete=not missing,
        skipped={label: f"{type(exc).__name__}: {exc}"[:200] for label, exc in missing.items()},
        failure=first,
    )


async def _file_rows(slug: str) -> tuple[list[Mapping[str, Any]], date | None]:
    """(원문 행, 포털이 밝힌 파일 기준일)."""
    DataGoKrClient = cast(Any, importlib.import_module("datagokr")).DataGoKrClient

    async with (
        _travel_transport(DATAGOKR_CALL_TARGET) as logged,
        DataGoKrClient(http_transport=logged, timeout=60, max_rps=1) as client,
    ):
        records = [row async for row in client.file_data.iter_file_all(slug)]
    return [dict(row.raw) for row in records], records[0].file_reference_date if records else None


async def fetch_supplement_good_price_stores(
    settings: KorTravelMapSettings,
) -> SupplementBatch:
    rows, reference_date = await _file_rows("datagokr_good_price_stores")
    return SupplementBatch(good_price_store_items(rows, reference_date=reference_date))


async def fetch_supplement_century_stores(
    settings: KorTravelMapSettings,
) -> SupplementBatch:
    rows, reference_date = await _file_rows("datagokr_century_stores")
    return SupplementBatch(century_store_items(rows, reference_date=reference_date))


async def fetch_supplement_barrier_free_hotels(
    settings: KorTravelMapSettings,
) -> SupplementBatch:
    rows, _ = await _file_rows("datagokr_barrier_free_hotels")
    return SupplementBatch(barrier_free_hotel_items(rows))


async def fetch_supplement_city_tours(settings: KorTravelMapSettings) -> SupplementBatch:
    DataGoKrClient = cast(Any, importlib.import_module("datagokr")).DataGoKrClient

    async with (
        _travel_transport(DATAGOKR_CALL_TARGET) as logged,
        DataGoKrClient(http_transport=logged, timeout=60, max_rps=1) as client,
    ):
        rows = [
            dict(row.raw) async for row in client.standard_files.iter_all("datagokr_city_tours")
        ]
    return SupplementBatch(city_tour_items(rows))


async def _tour_call(
    call: Callable[[], Awaitable[Any]],
    *,
    label: str,
    budget: RetryBudget,
    before_call: BeforeCall | None,
) -> Any:
    async def _budgeted_call() -> Any:
        if before_call is not None:
            before_call()
        return await call()

    return await provider_call_with_retry(_budgeted_call, label=label, budget=budget)


async def _tour_rows(
    hub: Any,
    service: str,
    operation: str,
    params: Mapping[str, Any],
    *,
    label: str,
    distinct: Callable[[Sequence[Mapping[str, Any]]], int],
    budget: RetryBudget,
    before_call: BeforeCall | None,
) -> list[dict[str, Any]]:
    """목록 하나를 끝까지 받는다. 선언한 수와 받은 수가 다르면 멈춘다.

    여러 쪽이면 ``distinct``가 센 서로 다른 행의 수도 본다. 받는 사이 목록이
    밀리면 한 줄이 두 번 오고 다른 줄이 빠지는데, 행 수만 세면 알 수 없다.
    """
    TourApiNoDataError = cast(Any, importlib.import_module("visitkorea")).TourApiNoDataError

    rows: list[dict[str, Any]] = []
    for page_no in range(1, _MAX_PAGES + 1):
        try:
            page = await _tour_call(
                partial(
                    hub.call,
                    service,
                    operation,
                    dict(params),
                    page_no=page_no,
                    num_of_rows=_PAGE_SIZE,
                ),
                label=f"{label} p{page_no}",
                budget=budget,
                before_call=before_call,
            )
        except TourApiNoDataError:
            if page_no == 1:
                return []
            raise
        declared = tourapi_declared_total_count(
            page, label=label, error=SupplementSourceIncomplete
        )
        rows.extend(dict(row) for row in page.items)
        if len(rows) >= declared or not page.items:
            break
    received = len(rows) if page_no == 1 else distinct(rows)
    if received != declared or len(rows) != declared:
        raise SupplementSourceIncomplete(
            f"{label}: 선언 {declared}건, 받은 행 {len(rows)}건, 서로 다른 행 {received}건"
        )
    return rows


async def _tour_items(
    call: Callable[[], Awaitable[Any]],
    *,
    label: str,
    budget: RetryBudget,
    before_call: BeforeCall | None,
) -> list[Mapping[str, Any]]:
    """한 쪽짜리 응답의 행. "자료 없음"은 빈 목록이다(사진이 없는 곳이 많다)."""
    TourApiNoDataError = cast(Any, importlib.import_module("visitkorea")).TourApiNoDataError

    try:
        page = await _tour_call(call, label=label, budget=budget, before_call=before_call)
    except TourApiNoDataError:
        return []
    return list(page.items)


def _distinct(
    key: Callable[[Mapping[str, Any]], Hashable],
) -> Callable[[Sequence[Mapping[str, Any]]], int]:
    return lambda rows: len({key(row) for row in rows})


def _distinct_forecasts(rows: Sequence[Mapping[str, Any]]) -> int:
    """집중률의 서로 다른 행 수(장소×날짜).

    한 시군구에 이름이 같은 관광지가 둘이면 그 이름의 모든 날짜가 두 번 온다. 목록이 밀려 다시 온
    행은 몇 날짜만, 값까지 똑같이 겹친다. 뒤의 것만 다시 온 행으로 센다.
    """
    places: defaultdict[Any, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        places[row.get("signguCd"), row.get("tAtsNm")].append(row)
    repeated = 0
    for members in places.values():
        days = Counter(row.get("baseYmd") for row in members)
        values = {(row.get("baseYmd"), row.get("cnctrRate")) for row in members}
        if min(days.values()) == 1 and len(values) == len(days):
            repeated += len(members) - len(days)
    return len(rows) - repeated


def _content_id(row: Mapping[str, Any]) -> str:
    return str(row.get("contentid") or "").strip()


async def fetch_supplement_barrier_free(
    settings: KorTravelMapSettings,
    *,
    known_ids: Collection[str],
    previous: Mapping[str, Mapping[str, Any]],
    before_call: BeforeCall | None = None,
    today: date | None = None,
) -> SupplementBatch:
    """무장애 목록 전량과, Map에 있는 장소 가운데 새로 생기거나 바뀐 곳의 상세·사진.

    목록은 늘 끝까지 받는다. 상세는 받은 만큼 저장하고 다음 실행이 이어 받는다. 받지 못한 곳은 받은
    것으로 적지 않아 다음에 다시 받는다.
    """
    TourApiHubClient = cast(Any, importlib.import_module("visitkorea")).TourApiHubClient

    received: dict[str, Mapping[str, Any]] = {}
    progress = _Progress()
    budget = provider_call_retry_budget(settings, expected_calls=BARRIER_FREE_DETAILS_PER_RUN * 2)
    async with (
        _travel_transport(VISITKOREA_CALL_TARGET) as logged,
        TourApiHubClient(
            service_key=_visitkorea_service_key(settings, "barrier free"), http_transport=logged
        ) as hub,
    ):
        rows = await _tour_rows(
            hub,
            "kor",
            "barrierFreeList2",
            {},
            label="무장애 목록",
            distinct=_distinct(_content_id),
            budget=budget,
            before_call=before_call,
        )
        # 수정 시각이 빈 행도 한 번 받았으면 빈 글로 남아 있어 다시 받지 않는다.
        targets = [
            row
            for row in rows
            if (content_id := _content_id(row)) in known_ids
            and (
                content_id not in previous
                or str(previous[content_id].get("source_modified") or "")
                != str(row.get("modifiedtime") or "").strip()
            )
        ]
        todays = _daily_order(targets, _content_id, today)[:BARRIER_FREE_DETAILS_PER_RUN]
        for row in progress.walk(todays):
            content_id = _content_id(row)
            try:
                detail, images = [
                    await _tour_items(
                        partial(
                            hub.call, "kor", operation, {"contentId": content_id}, num_of_rows=100
                        ),
                        label=f"{operation} {content_id}",
                        budget=budget,
                        before_call=before_call,
                    )
                    for operation in ("barrierFreeDetail2", "barrierFreeImage2")
                ]
                if not detail:
                    # 목록에 있는 곳의 상세가 비었다. 받은 것으로 적으면 다시 받지 않는다.
                    raise SupplementSourceIncomplete("상세가 비었다")
                received[content_id] = barrier_free_payload(row, detail[0], images)
            except Exception as exc:  # noqa: BLE001 — 까닭에 따라 멈추거나 건너뛴다
                progress.failed(content_id, exc)
            else:
                progress.succeeded()
    empty = [key for key, payload in received.items() if not payload.get("facilities")]
    if len(empty) > max(SKIPPED_MAX, len(received) // 2):
        # 시설 칸 이름이 바뀌었을 수 있다. 받은 것으로 적으면 다시 받지 않게 된다.
        for key in empty:
            del received[key]
        progress.failure = SupplementManySkipped(
            f"상세를 받은 {progress.received}곳 가운데 {len(empty)}곳에 시설 정보가 없다"
        )
    return SupplementBatch(
        barrier_free_items(rows, received, previous),
        stopped=progress.stopped,
        skipped=progress.skipped,
        failure=progress.failure,
    )


async def fetch_supplement_concentration(
    settings: KorTravelMapSettings,
    *,
    previous: Mapping[str, Mapping[str, Any]],
    before_call: BeforeCall | None = None,
    today: date | None = None,
) -> SupplementBatch:
    """시군구마다 앞으로 30일의 집중률 예측을 받는다. 원천 장애로 멈추면 저장한 뒤 실패로 끝낸다.

    예측이 없는 시군구도 있다. 다만 ``previous``에 아직 지나지 않은 예측이 있는데 빈 목록이 오면 못
    받은 것으로 본다.
    """
    TourApiHubClient = cast(Any, importlib.import_module("visitkorea")).TourApiHubClient

    items: list[SupplementItem] = []
    day = today or datetime.now(_KST).date()
    had_forecast = {
        key.partition(":")[0]
        for key, payload in previous.items()
        if without_past_forecast(payload, day) is not None
    }
    progress = _Progress(outage_fails=True)
    budget = provider_call_retry_budget(settings, expected_calls=300)
    async with (
        _travel_transport(VISITKOREA_CALL_TARGET) as logged,
        TourApiHubClient(
            service_key=_visitkorea_service_key(settings, "concentration"), http_transport=logged
        ) as hub,
    ):
        regions = await _tour_rows(
            hub,
            "kor",
            "ldongCode2",
            {"lDongListYn": "Y"},
            label="법정동 코드",
            distinct=_distinct(lambda row: (row.get("lDongRegnCd"), row.get("lDongSignguCd"))),
            budget=budget,
            before_call=None,
        )
        codes = set()
        for region in regions:
            area = str(region.get("lDongRegnCd") or "").strip()
            sigungu = str(region.get("lDongSignguCd") or "").strip()
            if area and sigungu:
                codes.add((area, sigungu if len(sigungu) == 5 else f"{area}{sigungu}"))
        if not codes:
            raise SupplementSourceIncomplete("시군구 코드가 0건이다")
        for area, sigungu in progress.walk(_daily_order(codes, lambda code: code[1], today)):
            # 시군구마다 바로 묶는다 — 전국 원본 행(수십만)을 한꺼번에 들고 있지 않는다.
            try:
                rows = await _tour_rows(
                    hub,
                    "tats_concentration",
                    "tatsCnctrRatedList",
                    {"areaCd": area, "signguCd": sigungu},
                    label=f"집중률 {sigungu}",
                    distinct=_distinct_forecasts,
                    budget=budget,
                    before_call=before_call,
                )
                if not rows and sigungu in had_forecast:
                    raise SupplementSourceIncomplete("예측이 있던 시군구의 목록이 비었다")
                items.extend(concentration_items(rows))
            except Exception as exc:  # noqa: BLE001 — 까닭에 따라 멈추거나 건너뛴다
                progress.failed(sigungu, exc)
            else:
                progress.succeeded()
    if progress.failure is not None and not items:
        raise progress.failure
    return SupplementBatch(
        items,
        is_complete=progress.stopped is None
        and progress.failure is None
        and not progress.skipped,
        stopped=progress.stopped,
        skipped=progress.skipped,
        failure=progress.failure,
    )


async def fetch_supplement_encyclopedia(settings: KorTravelMapSettings) -> SupplementBatch:
    """민족문화대백과 목록 전체. 장소마다 검색하지 않고 한 번에 받아 앱에서 맞춘다.

    답하지 않는 쪽은 건너뛴다. 다 받지 못했으면 받은 항목만 바꾸고 실패로 끝낸다.
    """
    EnckcClient = cast(Any, importlib.import_module("enckc")).EnckcClient

    key = effective_credential(settings, "enckc_api_key")
    if key is None:
        raise ValueError("한국민족문화대백과사전 인증키가 없다")
    articles: dict[str, Any] = {}
    progress = _Progress()
    declared = 0
    last_page: int | None = None
    budget = provider_call_retry_budget(settings, expected_calls=_ENCYCLOPEDIA_MAX_PAGES)
    async with (
        _travel_transport(ENCKC_CALL_TARGET) as logged,
        EnckcClient(key.get_secret_value(), timeout=60, max_rps=2, http_transport=logged) as client,
    ):
        for page_no in progress.walk(range(1, _ENCYCLOPEDIA_MAX_PAGES + 1)):
            if last_page is not None and page_no > last_page:
                break
            try:
                page = await provider_call_with_retry(
                    partial(
                        client.articles.list, page=page_no, page_size=_ENCYCLOPEDIA_PAGE_SIZE
                    ),
                    label=f"백과 목록 p{page_no}",
                    budget=budget,
                )
            except Exception as exc:
                if not articles and not is_transient_upstream_failure(exc):
                    raise
                progress.failed(f"{page_no}쪽", exc)
                continue
            if not page.items:
                # 본문이 빈 응답을 라이브러리는 "총 0건"으로 돌려준다. 끝이 아니라 못 받은 쪽이다.
                progress.failed(f"{page_no}쪽", SupplementSourceIncomplete("쪽이 비었다"))
                continue
            progress.succeeded()
            declared = max(declared, page.total_count)
            last_page = max(last_page or 0, page.total_page)
            articles.update((article.eid, article) for article in page.items)
    failure = progress.failure
    if failure is None and (not articles or len(articles) < declared):
        failure = SupplementSourceIncomplete(
            f"백과 목록 선언 {declared}건 가운데 {len(articles)}건만 받았다"
        )
    if failure is not None and not articles:
        raise failure
    return SupplementBatch(
        encyclopedia_items(articles.values()),
        is_complete=failure is None,
        stopped=progress.stopped,
        skipped=progress.skipped,
        failure=failure,
    )


async def fetch_supplement_spot100(settings: KorTravelMapSettings) -> SupplementBatch:
    fetch_spot100_places = cast(Any, importlib.import_module("visitkorea")).fetch_spot100_places

    async with _travel_transport(VISITKOREA_CALL_TARGET) as logged:
        return SupplementBatch(
            spot100_items(await fetch_spot100_places(http_transport=logged))
        )
