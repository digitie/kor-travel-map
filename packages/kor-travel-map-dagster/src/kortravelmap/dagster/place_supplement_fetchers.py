"""장소 보조 자료 원천 호출 — ``python-*-api``를 불러 항목으로 바꾼다.

어느 함수도 불완전한 목록을 돌려주지 않는다. 끝까지 받지 못하면 예외로 멈추고, 저장한 행은 그대로
남는다. 요청은 실제로 보낼 때마다 ``_travel_transport``가 센다.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any, Final, cast

from kortravelmap.core.place_supplement import SupplementItem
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

from .assets import TourApiDailyBudgetExhausted
from .provider_fetchers import (
    _travel_transport,
    _visitkorea_service_key,
    tourapi_declared_total_count,
)

__all__ = [
    "BARRIER_FREE_DETAILS_PER_RUN",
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

_PAGE_SIZE: Final = 1000
_MAX_PAGES: Final = 60
_ENCYCLOPEDIA_PAGE_SIZE: Final = 100
_ENCYCLOPEDIA_MAX_PAGES: Final = 400
BARRIER_FREE_DETAILS_PER_RUN: Final = 400
"""한 번에 상세와 사진을 받는 장소 수. 나머지는 다음 실행이 이어 받는다."""

BeforeCall = Callable[[], None]


class SupplementSourceIncomplete(RuntimeError):
    """원천 목록을 끝까지 받지 못했다 — 저장한 행을 바꾸지 않는다."""


async def fetch_supplement_heritage_boundaries(
    settings: KorTravelMapSettings,
) -> list[SupplementItem]:
    HeritageClient = cast(Any, importlib.import_module("krheritage")).HeritageClient

    async with (
        _travel_transport(KRHERITAGE_CALL_TARGET) as logged,
        HeritageClient(http_transport=logged) as client,
    ):
        return heritage_boundary_items(await client.gis.boundaries())


async def fetch_supplement_palace_buildings(
    settings: KorTravelMapSettings,
) -> list[SupplementItem]:
    HeritageClient = cast(Any, importlib.import_module("krheritage")).HeritageClient

    buildings: list[Any] = []
    async with (
        _travel_transport(KRHERITAGE_CALL_TARGET) as logged,
        HeritageClient(http_transport=logged) as client,
    ):
        for palace_number in range(1, 6):
            rows = await client.palace.buildings(palace_number)
            if not rows:
                raise SupplementSourceIncomplete(f"궁궐 {palace_number}번의 전각이 0건이다")
            buildings.extend(rows)
    return palace_building_items(buildings)


async def _file_rows(slug: str) -> list[Mapping[str, Any]]:
    DataGoKrClient = cast(Any, importlib.import_module("datagokr")).DataGoKrClient

    async with (
        _travel_transport(DATAGOKR_CALL_TARGET) as logged,
        DataGoKrClient(http_transport=logged, timeout=60, max_rps=1) as client,
    ):
        return [dict(row.raw) async for row in client.file_data.iter_file_all(slug)]


async def fetch_supplement_good_price_stores(
    settings: KorTravelMapSettings,
) -> list[SupplementItem]:
    return good_price_store_items(await _file_rows("datagokr_good_price_stores"))


async def fetch_supplement_century_stores(
    settings: KorTravelMapSettings,
) -> list[SupplementItem]:
    return century_store_items(await _file_rows("datagokr_century_stores"))


async def fetch_supplement_barrier_free_hotels(
    settings: KorTravelMapSettings,
) -> list[SupplementItem]:
    return barrier_free_hotel_items(await _file_rows("datagokr_barrier_free_hotels"))


async def fetch_supplement_city_tours(settings: KorTravelMapSettings) -> list[SupplementItem]:
    DataGoKrClient = cast(Any, importlib.import_module("datagokr")).DataGoKrClient

    async with (
        _travel_transport(DATAGOKR_CALL_TARGET) as logged,
        DataGoKrClient(http_transport=logged, timeout=60, max_rps=1) as client,
    ):
        rows = [
            dict(row.raw) async for row in client.standard_files.iter_all("datagokr_city_tours")
        ]
    return city_tour_items(rows)


async def _tour_rows(
    hub: Any,
    service: str,
    operation: str,
    params: Mapping[str, Any],
    *,
    label: str,
    before_call: BeforeCall | None,
) -> list[dict[str, Any]]:
    """목록 하나를 끝까지 받는다. 선언한 수와 받은 수가 다르면 멈춘다."""
    TourApiNoDataError = cast(Any, importlib.import_module("visitkorea")).TourApiNoDataError

    rows: list[dict[str, Any]] = []
    for page_no in range(1, _MAX_PAGES + 1):
        if before_call is not None:
            before_call()
        try:
            page = await hub.call(
                service, operation, dict(params), page_no=page_no, num_of_rows=_PAGE_SIZE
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
    if len(rows) != declared:
        raise SupplementSourceIncomplete(f"{label}: 선언 {declared}건, 받은 행 {len(rows)}건")
    return rows


async def fetch_supplement_barrier_free(
    settings: KorTravelMapSettings,
    *,
    known_ids: Collection[str],
    previous: Mapping[str, Mapping[str, Any]],
    before_call: BeforeCall | None = None,
) -> list[SupplementItem]:
    """무장애 목록 전량과, Map에 있는 장소 가운데 새로 생기거나 바뀐 곳의 상세·사진.

    하루 몫이나 한 번의 몫을 다 쓰면 거기서 멈추고 받은 만큼만 더한다. 목록은 늘 끝까지 받는다.
    """
    TourApiHubClient = cast(Any, importlib.import_module("visitkorea")).TourApiHubClient

    details: dict[str, Mapping[str, Any]] = {}
    images: dict[str, Sequence[Mapping[str, Any]]] = {}
    async with (
        _travel_transport(VISITKOREA_CALL_TARGET) as logged,
        TourApiHubClient(
            service_key=_visitkorea_service_key(settings, "barrier free"), http_transport=logged
        ) as hub,
    ):
        rows = await _tour_rows(
            hub, "kor", "barrierFreeList2", {}, label="무장애 목록", before_call=before_call
        )
        targets = [
            content_id
            for row in rows
            if (content_id := str(row.get("contentid") or "").strip()) in known_ids
            and previous.get(content_id, {}).get("source_modified")
            != str(row.get("modifiedtime") or "").strip()
        ]
        for content_id in targets[:BARRIER_FREE_DETAILS_PER_RUN]:
            pages = []
            try:
                for operation in ("barrierFreeDetail2", "barrierFreeImage2"):
                    if before_call is not None:
                        before_call()
                    pages.append(
                        await hub.call(
                            "kor", operation, {"contentId": content_id}, num_of_rows=100
                        )
                    )
            except TourApiDailyBudgetExhausted:
                break
            details[content_id] = dict(pages[0].items[0]) if pages[0].items else {}
            images[content_id] = [dict(image) for image in pages[1].items]
    return barrier_free_items(rows, details, images, previous)


async def fetch_supplement_concentration(
    settings: KorTravelMapSettings, *, before_call: BeforeCall | None = None
) -> list[SupplementItem]:
    """시군구마다 앞으로 30일의 집중률 예측을 받는다."""
    TourApiHubClient = cast(Any, importlib.import_module("visitkorea")).TourApiHubClient

    items: list[SupplementItem] = []
    async with (
        _travel_transport(VISITKOREA_CALL_TARGET) as logged,
        TourApiHubClient(
            service_key=_visitkorea_service_key(settings, "concentration"), http_transport=logged
        ) as hub,
    ):
        regions = await _tour_rows(
            hub, "kor", "ldongCode2", {"lDongListYn": "Y"}, label="법정동 코드", before_call=None
        )
        codes = set()
        for region in regions:
            area = str(region.get("lDongRegnCd") or "").strip()
            sigungu = str(region.get("lDongSignguCd") or "").strip()
            if area and sigungu:
                codes.add((area, sigungu if len(sigungu) == 5 else f"{area}{sigungu}"))
        if not codes:
            raise SupplementSourceIncomplete("시군구 코드가 0건이다")
        for area, sigungu in sorted(codes):
            # 시군구마다 바로 묶는다 — 전국 원본 행(수십만)을 한꺼번에 들고 있지 않는다.
            rows = await _tour_rows(
                hub,
                "tats_concentration",
                "tatsCnctrRatedList",
                {"areaCd": area, "signguCd": sigungu},
                label=f"집중률 {sigungu}",
                before_call=before_call,
            )
            items.extend(concentration_items(rows))
    return items


async def fetch_supplement_encyclopedia(settings: KorTravelMapSettings) -> list[SupplementItem]:
    """민족문화대백과 목록 전체. 장소마다 검색하지 않고 한 번에 받아 앱에서 맞춘다."""
    EnckcClient = cast(Any, importlib.import_module("enckc")).EnckcClient

    key = effective_credential(settings, "enckc_api_key")
    if key is None:
        raise ValueError("한국민족문화대백과사전 인증키가 없다")
    articles: dict[str, Any] = {}
    async with (
        _travel_transport(ENCKC_CALL_TARGET) as logged,
        EnckcClient(key.get_secret_value(), timeout=60, max_rps=2, http_transport=logged) as client,
    ):
        for page_no in range(1, _ENCYCLOPEDIA_MAX_PAGES + 1):
            page = await client.articles.list(page=page_no, page_size=_ENCYCLOPEDIA_PAGE_SIZE)
            articles.update((article.eid, article) for article in page.items)
            if page_no >= page.total_page or not page.items:
                break
    if not articles or len(articles) < page.total_count:
        raise SupplementSourceIncomplete(
            f"백과 목록 선언 {page.total_count}건 가운데 {len(articles)}건만 받았다"
        )
    return encyclopedia_items(articles.values())


async def fetch_supplement_spot100(settings: KorTravelMapSettings) -> list[SupplementItem]:
    fetch_spot100_places = cast(Any, importlib.import_module("visitkorea")).fetch_spot100_places

    async with _travel_transport(VISITKOREA_CALL_TARGET) as logged:
        return spot100_items(await fetch_spot100_places(http_transport=logged))
