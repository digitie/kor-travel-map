"""Provider public client live record fetcher (T-RV-04b).

각 provider별 sync fetch 함수는 ``KorTravelMapSettings``에서 credential을 읽어
provider **public client**(ADR-006 — wrapper 금지, client 직접 사용)를 열고
raw record를 lazily yield한다. 본 모듈은 ``resources.py``의
``build_provider_record_live_resource``가 resource value로 노출하며, Dagster
feature-load asset의 ``_record_batches``가 sync ``Iterable``로 소비한다.

provider 라이브러리(예: ``python-datagokr-api``)는 ADR-044 로컬 체크아웃이며
일부 환경에서 부재할 수 있으므로, 각 fetch 함수는 client를 **함수 내부에서
lazy import**한다 — 본 모듈 import만으로 provider 패키지를 hard-require 하지
않는다.
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import json
import logging
import pathlib
import random
import re
import time
import zlib
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from functools import partial
from typing import TYPE_CHECKING, Any, Final, TypeVar, cast

import httpx
from kortravelcommon.backoff import exponential_delay
from kortravelcommon.page_progress import check_page_progress
from kortravelmap.infra.outbound_http import (
    CONCIERGE_CALL_TARGET,
    DATAGOKR_CALL_TARGET,
    KHOA_CALL_TARGET,
    KNPS_CALL_TARGET,
    KRFOREST_CALL_TARGET,
    KRHERITAGE_CALL_TARGET,
    KRMOUNT_CALL_TARGET,
    MCST_CALL_TARGET,
    TRANSPORT_CALL_TARGET,
    VISITKOREA_CALL_TARGET,
    aclose_outbound_transport,
    outbound_async_client,
    outbound_provider_transport,
)
from kortravelmap.providers.kor_travel_transport import (
    EXPORT_PATH_AIRPORTS,
    EXPORT_PATH_FERRY_PORTS,
    EXPORT_PATH_FUEL_STATIONS,
    EXPORT_PATH_HIGHWAY_INCIDENTS_ACTIVE,
    EXPORT_PATH_RAIL_STATIONS,
    EXPORT_PATH_REST_AREA_FOOD,
    EXPORT_PATH_REST_AREA_FUEL_PRICES,
    EXPORT_PATH_REST_AREAS,
    SERVICE_TOKEN_HEADER,
    TRANSPORT_BUSY_CODES,
    TRANSPORT_CODE_DISABLED,
    TRANSPORT_CODE_SOURCE_INCONSISTENT,
    TRANSPORT_CODE_TOO_LARGE,
    TRANSPORT_SOURCE_NOT_CURRENT_CODES,
    TransportAirport,
    TransportExportBusy,
    TransportExportContractError,
    TransportExportDisabled,
    TransportExportEmpty,
    TransportExportFailure,
    TransportExportHidden,
    TransportExportMalformed,
    TransportExportNotCurrent,
    TransportExportTooLarge,
    TransportFerryPort,
    TransportFuelStation,
    TransportHighwayIncident,
    TransportRailStation,
    TransportRestArea,
    TransportRestAreaFood,
    TransportRestAreaFuelPrice,
    TransportSnapshotExpired,
    TransportSourceInconsistent,
    TransportSourceNotCurrent,
    parse_active_incident_set,
    parse_airports,
    parse_export_page,
    parse_ferry_port,
    parse_fuel_station,
    parse_rail_station,
    parse_reference_page,
    parse_rest_area,
    parse_rest_area_food,
    parse_rest_area_fuel_price,
    require_current_collection,
    require_fresh_incident_set,
)
from kortravelmap.providers.krex import drop_superseded_legacy_rest_areas
from kortravelmap.providers.rest_area_food import with_rest_area_links
from kortravelmap.providers.tourapi_durunubi import DurunubiCourseRecord
from kortravelmap.providers.visitkorea import festival_window_start
from kortravelmap.providers.visitkorea_attractions import (
    TOURAPI_ACCESSIBILITY_FIELDS,
    TOURAPI_INTRO_RAW_KEYS,
    TOURAPI_MAX_IMAGES,
    TOURAPI_PLACE_CONTENT_TYPE_IDS,
    TourApiDetailOp,
    TourApiDetailRequest,
)
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from . import upstream_retry
from .provider_pagination import (
    ProviderPage,
    aiter_paginated_items,
)
from .quota_exhaustion import quota_exhaustion_cause
from .transport_http_metrics import note_transport_response, note_transport_retry
from .upstream_requests import note_upstream_request
from .upstream_transient import (
    is_transient_upstream_failure,
    parse_retry_after,
    upstream_retry_after_seconds,
)

if TYPE_CHECKING:
    from kortravelmap.providers.krex import KrexRestAreaItem
    from kortravelmap.settings import KorTravelMapSettings


_LOGGER = logging.getLogger(__name__)
"""H45 재시도 텔레메트리. ``docker/dagster.yaml``의 ``python_logs``가 이
logger의 WARNING 이상을 Dagster event stream으로 결선한다."""

__all__ = [
    "ProviderCredentialMissing",
    "SeoulBookstoreSnapshotEmpty",
    "provider_call_retry_budget",
    "provider_call_with_retry",
    "fetch_datagokr_file_data_records",
    "KhoaBeachSnapshotIncomplete",
    "fetch_khoa_beaches",
    "fetch_seoul_open_data_bookstores",
    "fetch_knps_geometry_records",
    "fetch_knps_point_records",
    "fetch_krforest_arboretums",
    "fetch_krforest_dulle_trails",
    "fetch_krforest_landslide_forecast_issues",
    "fetch_krforest_mountain_trails",
    "fetch_krforest_recreation_forests",
    "fetch_krheritage_events",
    "fetch_krheritage_items",
    "KRHERITAGE_DETAIL_FAILURE_MAX",
    "KrHeritageDetailOutage",
    "KrHeritageDetailUnavailable",
    "krheritage_detail_failures_mostly_transient",
    "fetch_mcst_culture_records",
    "fetch_mois_license_records",
    "fetch_standard_museums",
    "fetch_standard_parking_lots",
    "fetch_standard_special_streets",
    "fetch_standard_traditional_markets",
    "fetch_standard_city_parks",
    "fetch_standard_rural_experience_villages",
    "without_representative_name",
    "StandardFileSnapshotIncomplete",
    "fetch_standard_tourist_attractions",
    "fetch_kor_travel_concierge_youtube_features",
    "TransportExportUnchanged",
    "fetch_transport_airports",
    "fetch_transport_ferry_ports",
    "fetch_transport_fuel_stations",
    "fetch_transport_highway_incidents",
    "fetch_transport_rail_stations",
    "fetch_transport_rest_area_food",
    "fetch_transport_rest_area_fuel_prices",
    "fetch_transport_rest_areas",
    "fetch_transport_rest_areas_linked",
    "fetch_tourapi_gocamping_sites",
    "TourApiGoCampingSnapshotIncomplete",
    "fetch_visitkorea_festivals",
    "fetch_visitkorea_attraction_details",
    "fetch_visitkorea_detail_ops",
    "fetch_visitkorea_service_members",
    "fetch_visitkorea_tourist_attractions",
    "fetch_tourapi_photo_gallery_rows",
    "TourApiPhotoGalleryIncomplete",
    "fetch_krforest_welfare",
    "fetch_knps_geosites",
    "fetch_datagokr_river_museums",
    "fetch_datagokr_visiting_breweries",
    "fetch_transport_shelters",
    "fetch_krmount_points",
    "fetch_krmount_courses",
    "fetch_tourapi_durunubi_courses",
    "DurunubiSnapshotIncomplete",
    "VisitKoreaAttractionSnapshotIncomplete",
    "VisitKoreaFestivalSnapshotIncomplete",
]


class ProviderCredentialMissing(RuntimeError):
    """provider live fetch에 필요한 credential이 설정되지 않았을 때."""


_T = TypeVar("_T")


def provider_call_retry_budget(
    settings: KorTravelMapSettings,
    *,
    expected_calls: int,
) -> upstream_retry.RetryBudget:
    """이 fetcher(= dataset 하나의 순회)가 쓸 호출 단위 재시도 예산.

    settings의 비율·하한(``provider_upstream_retry_budget_*``)으로 만든 비례 예산이고, 상한은
    :data:`~.upstream_retry.MAX_UPSTREAM_RUN_RETRY_BUDGET`이다. **run 경계가 연 공유 예산은 쓰지
    않는다**(적대 리뷰 2026-11-24): 공유 예산은 기본 8로 열려 있어 넓히면 같은 run의 transport·
    weather 호출까지 상한이 함께 올라가고, 넓히지 않고 나눠 쓰면 운영자가 settings로 재시도를
    끄는(0) 스위치가 먹지 않는다. KHOA가 처음부터 쓰던 방식(fetcher마다 비례 예산)이다 — 큐 run
    하나가 dataset 여러 개를 돌면 dataset마다 하나씩이고, 그 수는 요청의 membership 수로 묶인다.
    """

    return _provider_retry_budget(settings, expected_calls=expected_calls)


def provider_call_with_retry(
    call: Callable[[], Awaitable[_T]],
    *,
    label: str,
    budget: upstream_retry.RetryBudget,
    count_retries: bool = False,
) -> Awaitable[_T]:
    """provider public client 호출 **하나**를 호출 단위 재시도 경계 안에서 await한다.

    호출 지점 정책이지 adapter가 아니다(ADR-006) — client를 감싸지 않고, 이미 부르던
    public 메서드 하나를 그대로 넘긴다. 규약은 :mod:`.upstream_retry`(시도 2회·run 예산)와
    :mod:`.upstream_transient`(5xx·timeout·연결 오류만, 쿼터는 거절, 429는 ``Retry-After``
    존중)다. backoff는 provider 경계 간격
    (:data:`~.upstream_retry.PROVIDER_BOUNDARY_BASE_DELAY_SECONDS`)에 jitter를 건다 — lib
    안의 재시도가 수 초 안에 끝나므로 이 층은 수십 초 뒤의 독립 시행이다.

    ``label``은 로그에 남는다. **인증키를 넣지 마라** — 서울 열린데이터는 키가 URL 경로에 있다.

    ``count_retries=True``는 첫 시도를 다른 곳(페이지네이터 ``aiter_paginated_items``)이 이미 센
    호출 지점용이다 — 재시도마다 ``note_upstream_request``를 하나씩 더한다. 콜러블이 시도마다 스스로
    세는 호출 지점은 ``False``로 둔다(이중 계수 방지).
    """

    attempts = 0

    async def _counted() -> _T:
        nonlocal attempts
        attempts += 1
        if attempts > 1:
            note_upstream_request()
        return await call()

    return upstream_retry.retry_upstream_awaitable(
        _counted if count_retries else call,
        label=label,
        is_retryable=is_transient_upstream_failure,
        base_delay=upstream_retry.PROVIDER_BOUNDARY_BASE_DELAY_SECONDS,
        budget=budget,
        on_retry=_LOGGER.warning,
        jitter=True,
        retry_after=upstream_retry_after_seconds,
    )


async def fetch_kor_travel_concierge_youtube_features(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """kor-travel-concierge YouTube 장소 후보 export를 REST API로 stream한다.

    ``kor_travel_concierge_feature_sync_endpoint`` 기본 ``changes``는 cursor 없이
    시작하면 후보당 1행으로 압축된 export ledger 전체(upsert/reject/tombstone)를
    재생해 full sync와 철회(제거 목록·검수 회수) 전파를 동시에 만족한다.
    ``snapshot``은 active upsert만 반환하는 opt-in(초기 적재 검증용)이다. Cursor는
    opaque string으로 취급하며 응답의 ``next_cursor``를 다음 요청에 그대로 넘긴다.
    """
    base_url = settings.kor_travel_concierge_base_url
    secret = settings.kor_travel_concierge_api_key
    if base_url is None:
        raise ProviderCredentialMissing(
            "kor-travel-concierge YouTube feature live fetch에는 "
            "KOR_TRAVEL_MAP_KOR_TRAVEL_CONCIERGE_BASE_URL이 필요하다."
        )
    if secret is None:
        raise ProviderCredentialMissing(
            "kor-travel-concierge YouTube feature live fetch에는 "
            "KOR_TRAVEL_MAP_KOR_TRAVEL_CONCIERGE_API_KEY "
            "(kor-travel-concierge DB read scope 키)가 필요하다."
        )

    endpoint = settings.kor_travel_concierge_feature_sync_endpoint
    # ADR-053 identity + ADR-050 #1 경로 중립화 — REST path에 downstream 이름을 넣지 않는다.
    path = f"/api/v1/features/{endpoint}"
    cursor = settings.kor_travel_concierge_feature_cursor
    headers = {"X-API-Key": secret.get_secret_value()}
    # export 크기를 미리 모른다 — 하한 예산(8)으로 시작한다. 공유 예산이 이미 더 크면 그대로 쓴다.
    budget = provider_call_retry_budget(settings, expected_calls=0)
    async with outbound_async_client(
        target=CONCIERGE_CALL_TARGET,
        base_url=base_url.rstrip("/"),
        timeout=settings.kor_travel_concierge_timeout_seconds,
        headers=headers,
    ) as client:
        while True:
            params: dict[str, str | int] = {
                "limit": settings.kor_travel_concierge_feature_page_size
            }
            if cursor:
                params["cursor"] = cursor

            async def _get_page(params: dict[str, str | int] = params) -> Any:
                # 페이지 하나 = 같은 cursor로 다시 불러도 같은 응답(cursor는 opaque·불변).
                response = await client.get(path, params=params)
                response.raise_for_status()
                return response.json()

            # 첫 시도는 여기서, 재시도는 `count_retries`가 센다.
            note_upstream_request()
            payload = await provider_call_with_retry(
                _get_page,
                label="kor-travel-concierge feature export page",
                budget=budget,
                count_retries=True,
            )
            if not isinstance(payload, dict):
                raise RuntimeError(
                    "kor-travel-concierge feature export 응답은 JSON object여야 한다."
                )
            items = payload.get("items")
            if not isinstance(items, list):
                raise RuntimeError("kor-travel-concierge feature export 응답에 items list가 없다.")
            for item in items:
                yield item

            has_more = bool(payload.get("has_more"))
            next_cursor = payload.get("next_cursor")
            if not has_more:
                break
            if not isinstance(next_cursor, str) or not next_cursor:
                raise RuntimeError(
                    "kor-travel-concierge feature export has_more=true인데 next_cursor가 없다."
                )
            if next_cursor == cursor:
                raise RuntimeError(
                    "kor-travel-concierge feature export next_cursor가 이전 cursor와 같다."
                )
            cursor = next_cursor

# -- kor-travel-transport export (ADR-106) -----------------------------------------
#
# OpiNet 주유소·유가, KREX 휴게소·휴게소 유가·돌발, 공항은 provider 라이브러리가 아니라
# kor-travel-transport의 ``/v1/service/exports/*``에서 받는다. 이것은 공개 provider client의
# wrapper가 아니라(ADR-006은 그쪽 규칙이다) 같은 플랫폼 내부 서비스의 계약을 읽는 fetcher다 —
# kor-travel-concierge export와 같은 부류. 응답은 ``providers.kor_travel_transport``가 엄격히
# 파싱하고, 계약이 어긋나면 적재 전에 실패한다.


def _transport_connection(settings: KorTravelMapSettings) -> tuple[str, dict[str, str]]:
    """base URL과 인증 header. 빈 문자열도 미설정으로 본다(compose ``${X:-}``)."""
    base_url = (settings.kor_travel_transport_base_url or "").strip()
    token = settings.kor_travel_transport_service_token
    secret = token.get_secret_value().strip() if token is not None else ""
    if not base_url:
        raise ProviderCredentialMissing(
            "kor-travel-transport export에는 "
            "KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_BASE_URL이 필요하다."
        )
    if not secret:
        raise ProviderCredentialMissing(
            "kor-travel-transport export에는 KOR_TRAVEL_MAP_KOR_TRAVEL_TRANSPORT_SERVICE_TOKEN"
            "(transport TRANSPORT_SERVICE_EXPORT_TOKEN과 같은 값)이 필요하다."
        )
    return base_url.rstrip("/"), {SERVICE_TOKEN_HEADER: secret}


def transport_http_timeout(settings: KorTravelMapSettings) -> httpx.Timeout:
    """kor-travel-transport client의 ``httpx.Timeout`` — export fetcher 전부가 쓴다(ADR-110 결정 3).

    첫 위치 인자(``kor_travel_transport_timeout_seconds``)가 read·write·pool을 덮고 연결 수립만
    ``kor_travel_transport_connect_timeout_seconds``로 따로 둔다. transport는 odroid에 있어 꺼지면
    무응답이다 — 분리하지 않으면 시도마다 read 상한(기본 30 s)까지 기다린다.
    ``tests/lint/test_geo_transport_clients_use_timeout_factory.py``가 생성 지점마다 강제한다.
    """
    return httpx.Timeout(
        settings.kor_travel_transport_timeout_seconds,
        connect=settings.kor_travel_transport_connect_timeout_seconds,
    )


_TRANSPORT_MAX_PAGES: Final[int] = 1000
"""페이지 루프 상한. 최대 page size 1000이면 100만 행 — 주유소 약 1.2만·휴게소 수백의 수십 배다.
넘으면 cursor가 순환하거나 계약이 깨진 것이다(같은 cursor 반복은 별도로 즉시 잡는다)."""

_TRANSPORT_TRANSIENT_STATUSES: Final[frozenset[int]] = frozenset({408, 429, 500, 502, 504})
"""HTTP 층에서 곧바로 다시 부를 상태 — transport 재기동·게이트웨이 순간 장애·throttle(429,
``Retry-After``를 따른다). 503은 code로 가른다(:func:`_transport_unavailable`): 경합
(``TRANSPORT_BUSY_CODES``)만 같은 요청을 다시 보내고, 근거 수집이 현재가 아닌 것은 다시 부르지
않는다. code가 없는 503은 종전대로 :class:`TransportExportNotCurrent`(``retryable=True``)다.

**500은 호환용이다.** transport PR #277 전에는 export 경로의 일시 DB 오류(pool timeout·57014 등)가
500이었다 — 그래서 다시 묻는다. #277 뒤 export 경로의 일시 오류는 503 ``TRANSIENT_DB``·
``EXPORT_PREPARE_TIMEOUT``이고 500은 일시 오류가 아니다. **제거 시점**: #277이 n150 transport에
배포되고 한 회전 동안 Map 실패 metadata에 500이 없으면 500을 이 집합에서 뺀다(다시 묻지 않고
step 재시도에
맡긴다)."""

_TRANSPORT_CONTRACT_STATUSES: Final[frozenset[int]] = frozenset({400, 422})
"""몇 번을 다시 불러도 같은 요청 오류 — 질의·cursor 계약 위반
(:class:`_TransportRequestRejected`)."""

_TRANSPORT_RETRY_BASE_DELAY_SECONDS: float = upstream_retry.PROVIDER_BOUNDARY_BASE_DELAY_SECONDS
"""재시도 간격 기준(테스트가 0으로 바꾼다). 다른 내부·provider 경계와 같은 값이다."""

_TRANSPORT_BUSY_ATTEMPTS: Final[int] = 4
"""503 경합(``TransportExportBusy``) 한 요청의 시도 상한(첫 요청 포함) — 같은 cursor로
다시 묻는다."""

_TRANSPORT_BUSY_BASE_DELAY_SECONDS: float = 5.0
"""503 경합 재시도 간격 기준(5·10·20초, 각 ±20%). ``Retry-After``가 더 길면 그것을 따른다."""

_TRANSPORT_BUSY_JITTER_RATIO: Final[float] = 0.2
"""경합 backoff를 ±20% 흔든다 — 같은 순간 경합한 run들이 같은 순간 다시 묻지 않게.
``Retry-After``(transport가 정한 하한)는 흔들지 않는다."""


def _jitter(seconds: float) -> float:
    """``seconds``를 ±:data:`_TRANSPORT_BUSY_JITTER_RATIO` 안에서 흔든다(테스트가 바꾼다)."""
    if seconds <= 0:
        return 0.0
    ratio = _TRANSPORT_BUSY_JITTER_RATIO
    return seconds * random.uniform(1.0 - ratio, 1.0 + ratio)  # noqa: S311 — 보안 난수 아님


_transport_busy_jitter: Callable[[float], float] = _jitter

_TRANSPORT_RETRY_AFTER_CAP_SECONDS: Final[float] = 60.0
"""HTTP 층에서 한 번 기다리는 상한(같으면 기다린다). ``Retry-After``가 이보다 길면 다시 묻지
않고 실패를 올린다 — 503 경합 code면 **재시도 없는 실패**(:class:`TransportExportBusy`
``retryable=False``, ``retry_after_exceeds_cap``), 429 등 code 없는 일시 상태면 종전대로 step
재시도에 맡긴다.

주의: transport ``EXPORT_PREPARE_TIMEOUT``의 기본 ``Retry-After``는 지금 이 상한과 같은 60초다.
transport가 그 값을 60초 위로 올리면 준비 시간 초과 503은 기다림 없이 재시도 없는 실패로 바뀐다
(실패 metadata ``transport_retry_after_seconds``와 경고 log로 드러난다). 그때는 이 상한을 같이
올린다."""

_PROBLEM_CODE: Final[re.Pattern[str]] = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_PROBLEM_DETAIL_CHARS: Final[int] = 300

_transport_retry_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
"""HTTP 층 재시도 대기(테스트가 기록용으로 바꾼다)."""


class _TransportTransientStatus(TransportExportFailure):
    """재시도 대상 상태(408·429·500·502·504). 시도를 다 쓰면 그대로 전파된다.

    ``retryable=True``다 — HTTP 층 시도를 다 써도 step 재시도는 남아야 한다. 부모의 ``False``를
    물려받으면 asset 경계가 짧은 transport 재기동을 terminal로 만들어 하루치 유가를 놓친다.
    """

    failure_kind = "transport_transient_status"
    retryable = True


class _TransportRequestRejected(TransportExportContractError):
    """400·422 — Map이 보낸 질의(``limit``·``cursor``)를 transport가 거절했다. 다시 불러도 같다."""

    failure_kind = "transport_request_rejected"


def _transport_retryable(exc: BaseException) -> bool:
    """연결·timeout 같은 전송 오류와 일시 상태만 재시도한다. 404·계약 위반은 즉시 전파.

    503 경합(:class:`TransportExportBusy`)은 :func:`_transport_retry_delay`가 따로 다룬다.
    """
    return isinstance(exc, httpx.TransportError | _TransportTransientStatus)


def _transport_retry_delay(exc: BaseException, attempt: int) -> float | None:
    """``attempt``번째 시도가 ``exc``로 끝났을 때 같은 요청을 다시 보내기 전 대기(초).

    다시 보내지 않으면 ``None``. 대기는 backoff와 ``Retry-After`` 중 긴 쪽이고, ``Retry-After``가
    :data:`_TRANSPORT_RETRY_AFTER_CAP_SECONDS`를 넘으면 다시 보내지 않는다. 경합 backoff는 ±20%
    흔든다(:data:`_TRANSPORT_BUSY_JITTER_RATIO`).
    """
    if isinstance(exc, TransportExportBusy):
        if attempt >= _TRANSPORT_BUSY_ATTEMPTS:
            return None
        backoff = min(
            _transport_busy_jitter(
                exponential_delay(_TRANSPORT_BUSY_BASE_DELAY_SECONDS, attempt - 1)
            ),
            _TRANSPORT_RETRY_AFTER_CAP_SECONDS,
        )
    elif _transport_retryable(exc):
        if attempt >= upstream_retry.DEFAULT_UPSTREAM_ATTEMPTS:
            return None
        backoff = exponential_delay(
            _TRANSPORT_RETRY_BASE_DELAY_SECONDS, attempt - 1,
            cap=upstream_retry.DEFAULT_UPSTREAM_MAX_DELAY_SECONDS,
        )
    else:
        return None
    hinted = getattr(exc, "retry_after", None)
    if not isinstance(hinted, int | float) or isinstance(hinted, bool):
        return backoff
    if hinted > _TRANSPORT_RETRY_AFTER_CAP_SECONDS:
        return None
    return max(backoff, float(hinted))


def _transport_run_budget() -> upstream_retry.RetryBudget:
    """run 경계가 연 공유 재시도 예산. 경계 밖 단독 호출이면 이 호출만의 예산.

    큐 run 하나는 transport export를 scope 수만큼 부른다. 호출마다 새 예산을 만들면 transport가
    내려가 있을 때 run 하나가 export 수 × 예산만큼 재시도한다(적대 리뷰 후속, 2026-10-04).
    """
    shared = upstream_retry.active_run_retry_budget()
    return shared if shared is not None else upstream_retry.RetryBudget()


def _transport_json(response: httpx.Response, path: str) -> Any:
    """본문을 JSON으로 읽는다. JSON이 아니면 :class:`TransportExportMalformed`.

    ``json.JSONDecodeError``(``ValueError``)를 그대로 올리면 실패가 분류 없이(``failure_kind``
    없음) 기록된다. 원문은 싣지 않는다 — 앞부분 길이와 content-type만 남긴다.
    """
    try:
        return response.json()
    except ValueError as exc:
        content_type = response.headers.get("content-type", "")
        raise TransportExportMalformed(
            f"kor-travel-transport {path} 응답이 JSON이 아니다"
            f"(status={response.status_code}, content-type={content_type!r}, "
            f"bytes={len(response.content)})."
        ) from exc


def _utcnow() -> datetime:
    """돌발 집합 나이 기준 시각(테스트가 고정한다)."""
    return datetime.now(UTC)


def _raise_transport_status(response: httpx.Response, path: str) -> None:
    status = response.status_code
    if status == 404:
        # transport는 토큰·접속 주소가 맞지 않으면 경로 자체를 숨긴다(transport ADR-013).
        # 404만으로는 셋을 가를 수 없다 — 자격증명 부재(설정 누락)는 요청 전에
        # ProviderCredentialMissing으로 난다.
        raise TransportExportHidden(
            f"kor-travel-transport {path}가 404다 — 셋 중 하나다: (1) 토큰이 transport "
            "TRANSPORT_SERVICE_EXPORT_TOKEN과 다르다 (2) 접속 주소가 transport "
            "SERVICE_EXPORT_ALLOWED_CLIENTS_CSV 밖이다(운영은 host network의 127.0.0.1, "
            "standalone은 docker bridge 대역을 열어야 한다) (3) transport가 이 export가 없는 "
            "버전이다."
        )
    if status == 503:
        raise _transport_unavailable(response, path)
    if status == 410:
        # 기준정보 snapshot(15분 TTL)이 페이지를 다 읽기 전에 만료됐다 — 첫 페이지부터 다시
        # 읽어야 한다. 기준정보 fetcher가 한 번 다시 읽고, 그래도 만료면 step 재시도로 넘긴다.
        raise TransportSnapshotExpired(
            f"kor-travel-transport {path}가 410이다 — snapshot이 만료됐다. 이번 run은 아무것도 "
            "적재·삭제하지 않는다."
        )
    if status in _TRANSPORT_CONTRACT_STATUSES:
        code, detail = _transport_problem(response)
        raise _TransportRequestRejected(
            f"kor-travel-transport {path}가 {status}다(code={code}) — 질의·cursor 계약 위반이라 "
            f"다시 불러도 같다. detail: {detail or '-'}"
        )
    if status in _TRANSPORT_TRANSIENT_STATUSES:
        code, detail = _transport_problem(response)
        raise _TransportTransientStatus(
            f"kor-travel-transport {path}가 {status}다(code={code}). detail: {detail or '-'}",
            code=code,
            retry_after=parse_retry_after(response.headers.get("retry-after")),
        )
    response.raise_for_status()


def _transport_problem(response: httpx.Response) -> tuple[str | None, str]:
    """오류 응답 problem+json의 ``code``와 ``detail`` 앞부분. 읽을 수 없으면 ``(None, "")``.

    ``code``가 있으나 모양(UPPER_SNAKE)이 틀리면 ``None``으로 본다 — 모르는 code와 같게 종전
    동작이다.
    아직 읽지 않은 stream 본문(``_bounded_transport_response``)도 ``(None, "")``다.
    """
    try:
        body = response.json()
    except (ValueError, RecursionError, httpx.ResponseNotRead):
        return None, ""
    if not isinstance(body, dict):
        return None, ""
    code = body.get("code")
    detail = body.get("detail")
    return (
        code if isinstance(code, str) and _PROBLEM_CODE.fullmatch(code) else None,
        detail[:_PROBLEM_DETAIL_CHARS] if isinstance(detail, str) else "",
    )


def _transport_unavailable(response: httpx.Response, path: str) -> TransportExportFailure:
    """503을 problem ``code``로 가른다(transport 2026-11-24 계약, 감사 MC-01).

    분류는 code로만 한다. ``Retry-After``는 transport가 dataset·상태마다 계산하는 힌트라 범위를
    가정하지 않고 실패에 그대로 싣는다(대기에 쓰는 것은 경합 code뿐이다).

    - ``EXPORT_SOURCE_NOT_CURRENT``·``EXPORT_NO_HISTORY``·``EXPORT_INCIDENTS_NOT_CURRENT``·
      ``EXPORT_EMPTY_SET`` → :class:`TransportSourceNotCurrent`(HTTP 층에서는 다시 부르지 않는다.
      step 재시도 여부는 job 경계가 정한다 — feature 적재는 step 재시도, Valkey 상태 job은 나이
      기준 혼합).
    - ``EXPORT_BUSY``·``EXPORT_PREPARE_TIMEOUT``·``TRANSIENT_DB`` → :class:`TransportExportBusy`
      (같은 요청을 ``Retry-After``대로 다시 보낸다 — :func:`_transport_get`. ``Retry-After``가
      :data:`_TRANSPORT_RETRY_AFTER_CAP_SECONDS`를 넘으면 다시 보내지 않는다 — 그 뒤는 위와 같이
      job 경계가 정한다).
    - ``EXPORT_DISABLED``·``EXPORT_TOO_LARGE`` → :class:`TransportExportDisabled`·
      :class:`TransportExportTooLarge`(설정·데이터가 바뀌기 전에는 같다 — 재시도 없는 실패).
    - ``EXPORT_SOURCE_INCONSISTENT`` → :class:`TransportSourceInconsistent`(HTTP 층에서는 다시
      묻지 않는다. 상태 job은 다음 tick(producer 권장), feature 적재는 step 재시도 — job 경계가
      정한다).
    - ``EXPORT_QUERY_TIMEOUT``(T4 가격 이력 전용, 11번째 code)은 이 fetcher(T1~T3)에 오지 않는다 —
      오면 모르는 code와 같다. Map API T4 프록시는 일시 장애(``upstream_unavailable``)로 내린다.
    - code 없음·모르는 code(``SERVICE_UNAVAILABLE`` 등 앞으로 붙을 공통 code 포함) → 종전대로
      :class:`TransportExportNotCurrent`(retryable, step 재시도).

    ``Retry-After``는 transport가 계산하는 힌트다(예: ``EXPORT_SOURCE_NOT_CURRENT``는 수집 상태로
    계산한 60~3600초, ``EXPORT_NO_HISTORY``는 5분 주기 집합 300초·그 밖 3600초 — transport가 바꿀 수
    있다). Map은 그 범위를 가정하지 않는다: 대기에 쓰는 것은 경합 code뿐이고 나머지는 metadata에
    싣기만 한다.
    """
    code, detail = _transport_problem(response)
    retry_after = parse_retry_after(response.headers.get("retry-after"))
    tail = f"(code={code}, Retry-After={retry_after}). detail: {detail or '-'}"
    if code in TRANSPORT_SOURCE_NOT_CURRENT_CODES:
        return TransportSourceNotCurrent(
            f"kor-travel-transport {path}가 503이다 — 근거 수집이 현재가 아니다{tail} 이번 run은 "
            "아무것도 적재·삭제·종료하지 않는다. transport 수집이 회복된 뒤 다시 실행한다.",
            code=code,
            retry_after=retry_after,
        )
    if code in TRANSPORT_BUSY_CODES:
        over_cap = retry_after is not None and retry_after > _TRANSPORT_RETRY_AFTER_CAP_SECONDS
        if over_cap:
            _LOGGER.warning(
                "kor-travel-transport %s 503 code=%s Retry-After %.0f초가 HTTP 층 대기 상한 "
                "%.0f초를 넘는다 — 기다리지 않는다(경합 상한 초과, 근거 수집 문제가 아니다)",
                path,
                code,
                retry_after,
                _TRANSPORT_RETRY_AFTER_CAP_SECONDS,
            )
        cap_note = (
            f" Retry-After가 HTTP 층 대기 상한 {_TRANSPORT_RETRY_AFTER_CAP_SECONDS:.0f}초를 넘어 "
            "기다리지 않았다(경합 상한 초과)."
            if over_cap
            else ""
        )
        return TransportExportBusy(
            f"kor-travel-transport {path}가 503이다 — 일시 경합·준비 시간 초과·DB 일시 "
            f"오류다{tail}{cap_note}",
            code=code,
            retry_after=retry_after,
            retry_after_cap=_TRANSPORT_RETRY_AFTER_CAP_SECONDS,
        )
    if code == TRANSPORT_CODE_DISABLED:
        return TransportExportDisabled(
            f"kor-travel-transport {path}가 503이다 — transport가 이 export를 설정으로 껐다"
            f"(``TRANSPORT_MAP_CURRENT_ENABLED``){tail} transport 설정을 바꾸기 전에는 같으므로 "
            "재시도하지 않는다.",
            code=code,
            retry_after=retry_after,
        )
    if code == TRANSPORT_CODE_TOO_LARGE:
        return TransportExportTooLarge(
            f"kor-travel-transport {path}가 503이다 — 집합이 transport export 상한을 넘었다{tail} "
            "데이터나 상한이 바뀌기 전에는 같으므로 재시도하지 않는다.",
            code=code,
            retry_after=retry_after,
        )
    if code == TRANSPORT_CODE_SOURCE_INCONSISTENT:
        return TransportSourceInconsistent(
            f"kor-travel-transport {path}가 503이다 — transport 근거끼리 맞지 않는다{tail} "
            "transport의 다음 수집·준비가 고친다 — step 재시도에 맡긴다. 이번 run은 아무것도 "
            "적재·삭제·종료하지 않는다.",
            code=code,
            retry_after=retry_after,
        )
    return TransportExportNotCurrent(
        f"kor-travel-transport {path}가 503이다 — 근거 수집의 이력이 없거나 실패했거나 "
        "stale이다(transport ADR-013). code가 없는 옛 transport에서는 기준정보 "
        "export(철도역·항구)가 꺼졌을 때도 이 503이다(``TRANSPORT_MAP_CURRENT_ENABLED``)"
        f"{tail} 이번 run은 아무것도 적재·삭제·종료하지 않는다.",
        code=code,
        retry_after=retry_after,
    )


async def _bounded_transport_response(
    client: httpx.AsyncClient,
    path: str,
    params: Mapping[str, Any],
    limit: int,
) -> httpx.Response:
    """새 snapshot만 압축 전/후 본문을 제한한다. decoder의 무제한 decompress/flush는 없다."""
    if type(limit) is not int or not 1 <= limit <= 2 * 1024 * 1024:
        raise ValueError("bounded transport response limit is invalid")
    async with client.stream(
        "GET", path, params=dict(params), headers={"Accept-Encoding": "gzip, identity"}
    ) as response:
        _raise_transport_status(response, path)
        if response.status_code != 200:
            raise TransportExportContractError("rest snapshot requires HTTP200")
        encoding = response.headers.get("content-encoding", "identity").strip().lower()
        if encoding not in {"identity", "gzip"}:
            raise TransportExportContractError("rest snapshot response encoding is unsupported")
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
        body = bytearray()
        encoded_size = 0
        try:
            async for chunk in response.aiter_raw(chunk_size=65536):
                encoded_size += len(chunk)
                if encoded_size > limit:
                    raise TransportExportContractError(
                        "rest snapshot encoded response exceeds its budget"
                    )
                # +1을 읽어 초과를 검출한다. gzip bomb도 상한+1보다 크게 풀지 않는다.
                decoded = decoder.decompress(chunk, limit - len(body) + 1) if decoder else chunk
                if len(body) + len(decoded) > limit:
                    raise TransportExportContractError(
                        "rest snapshot decoded response exceeds its budget"
                    )
                body.extend(decoded)
                if decoder and (decoder.unused_data or decoder.unconsumed_tail):
                    raise TransportExportContractError(
                        "rest snapshot gzip has trailing or excess data"
                    )
            if decoder and not decoder.eof:
                raise TransportExportContractError("rest snapshot gzip is truncated")
        except zlib.error as exc:
            raise TransportExportMalformed("rest snapshot gzip is invalid") from exc
        headers = {
            k: v
            for k, v in response.headers.items()
            if k.lower() not in {"content-encoding", "content-length"}
        }
        return httpx.Response(
            response.status_code, headers=headers, content=bytes(body), request=response.request
        )


async def _transport_request_once(
    client: httpx.AsyncClient,
    path: str,
    params: Mapping[str, Any],
    *,
    response_byte_limit: int | None = None,
) -> httpx.Response:
    """HTTP 요청 정확히 1건 — 시도마다 여기서 센다(재시도도 요청이다).

    걸린 시간과 transport ``Server-Timing``도 여기서 기록한다(:mod:`.transport_http_metrics`).
    """
    note_upstream_request()
    started = time.monotonic()
    if response_byte_limit is not None:
        try:
            bounded = await _bounded_transport_response(client, path, params, response_byte_limit)
        except httpx.TransportError as exc:
            note_transport_response(type(exc).__name__, time.monotonic() - started, None)
            raise
        note_transport_response(
            str(bounded.status_code),
            time.monotonic() - started,
            bounded.headers.get("server-timing"),
        )
        return bounded
    try:
        response = await client.get(path, params=dict(params))
    except httpx.TransportError as exc:
        note_transport_response(type(exc).__name__, time.monotonic() - started, None)
        raise
    note_transport_response(
        str(response.status_code), time.monotonic() - started, response.headers.get("server-timing")
    )
    _raise_transport_status(response, path)
    return response


async def _transport_get(
    client: httpx.AsyncClient,
    path: str,
    params: Mapping[str, Any],
    *,
    budget: upstream_retry.RetryBudget,
    response_byte_limit: int | None = None,
) -> httpx.Response:
    """요청 1건(일시 실패는 같은 요청으로 유한 재시도). 상태 해석까지 끝낸 응답만 돌려준다.

    - 전송 오류·408·429·500·502·504: 시도 상한 ``DEFAULT_UPSTREAM_ATTEMPTS``, 지수 backoff.
    - 503 경합(:class:`TransportExportBusy`): 시도 상한 :data:`_TRANSPORT_BUSY_ATTEMPTS`, 5·10·20초.
    - 대기는 backoff와 ``Retry-After`` 중 긴 쪽, ``Retry-After``가
      :data:`_TRANSPORT_RETRY_AFTER_CAP_SECONDS`를 넘으면 다시 보내지 않는다
      (:func:`_transport_retry_delay`). 재시도마다 run 예산을 하나 쓰고, 실패한 시도의 소요와 대기를
      예산 시간에 더한다(``upstream_retry``와 같다). 예산에 시간 상한(``max_seconds``)이 있으면
      **그 상한을 넘길 대기는 하지 않는다** — 상태 job은 그 상한을 run 상한에서 정한다.

    **같은 요청(같은 cursor)만 다시 보낸다** — 순회를 이어 가는 재시도가 아니다. 다시 받은 페이지도
    transport가 그 요청 시점에 따로 판정한 200이어야 하고, 그 사이 근거 수집이 현재가 아니게 됐으면
    :class:`TransportSourceNotCurrent`로 run 전체가 실패한다(transport ADR-013 결정 3). step
    재시도는 언제나 첫 페이지부터다.

    그 헬퍼에 콜러블을 넘기지 않고 여기서 도는 이유는 계수 게이트
    (``tests/lint/test_every_fetcher_counts_or_declares_why_not.py``)가 호출만 따라가기 때문이다 —
    시도마다 :func:`_transport_request_once`를 직접 불러야 재시도 요청까지 센다고 보인다.
    """
    attempt = 0
    while True:
        attempt += 1
        started = time.monotonic()
        try:
            if response_byte_limit is not None:
                return await _transport_request_once(
                    client, path, params, response_byte_limit=response_byte_limit
                )
            return await _transport_request_once(client, path, params)
        except Exception as exc:
            delay = _transport_retry_delay(exc, attempt)
            if delay is None:
                raise
            spent = max(0.0, time.monotonic() - started) + delay
            if (
                budget.max_seconds is not None
                and budget.spent_seconds + spent > budget.max_seconds
            ):
                _LOGGER.warning(
                    "kor-travel-transport %s 재시도하지 않는다 — %.0f초 대기가 run 재시도 "
                    "시간 상한 "
                    "%.0f초(이미 %.0f초)를 넘긴다",
                    path,
                    delay,
                    budget.max_seconds,
                    budget.spent_seconds,
                )
                raise
            if not budget.try_consume():
                raise
            budget.charge(spent)
            note_transport_retry(delay)
            _LOGGER.warning(
                "kor-travel-transport %s 재시도 %d (%s, code=%s) — %.0f초 뒤 같은 요청",
                path,
                attempt,
                type(exc).__name__,
                getattr(exc, "code", None),
                delay,
            )
            await _transport_retry_sleep(delay)


class TransportExportUnchanged(Exception):  # noqa: N818 — 실패가 아니라 "그만 읽는다"는 신호다
    """첫 페이지의 ``collection.last_success_at``이 호출자가 이미 가진 수집 시각과 같다(감사 MC-04).

    실패가 아니다 — 순회를 멈추라는 신호다. item은 하나도 내지 않았다. 호출자(상태 job)는 교체 없이
    끝낸다.
    """

    def __init__(self, path: str, last_success_at: datetime) -> None:
        super().__init__(
            f"{path}: 근거 수집 last_success_at={last_success_at.isoformat()}가 그대로다."
        )
        self.last_success_at = last_success_at


def _advance_transport_cursor(
    path: str, page_number: int, cursor: str | None, next_cursor: str, earlier: set[str]
) -> str:
    """직전과의 반복과 더 긴 순환을 모두 상한 초과보다 먼저 거부한다."""
    progress = check_page_progress(
        cursor, next_cursor, page_number=page_number, max_pages=_TRANSPORT_MAX_PAGES, has_next=True
    )
    if next_cursor in earlier or progress.repeated:
        raise TransportExportContractError(
            f"{path}: next_cursor {next_cursor!r}가 이미 지난 cursor다(순환)."
        )
    if progress.limit_exceeded:
        raise TransportExportContractError(
            f"{path}: {_TRANSPORT_MAX_PAGES}페이지를 넘었다 — cursor 계약 이상."
        )
    if cursor is not None:
        earlier.add(cursor)
    return next_cursor


async def _iter_transport_export(
    settings: KorTravelMapSettings,
    path: str,
    parse: Callable[[Mapping[str, Any]], Any],
    on_collected_at: Callable[[datetime], None] | None = None,
    unchanged_since: datetime | None = None,
) -> AsyncIterator[Any]:
    """cursor 페이지를 끝까지 읽어 파싱한 item을 낸다.

    각 페이지의 ``collection``이 현재가 아니면(이력 없음·실패·stale) 실패하고, 끝까지 0건이면
    :class:`TransportExportEmpty`로 실패한다 — 이 export들은 완전 snapshot reconcile의 근거라서
    빈·낡은 집합을 받아들이면 멀쩡한 feature가 지워진다. 소비자(``_record_list``)는 전부 모은 뒤에
    적재하므로 뒤 페이지의 실패도 적재 전에 run을 멈춘다.

    ``unchanged_since``를 주면 **첫 페이지**의 ``collection.last_success_at``이 그 값과 같을 때
    item을 내기 전에 :class:`TransportExportUnchanged`로 멈춘다 — 집합은 수집이 성공할 때만
    바뀐다(감사 MC-04). 판단은 첫 페이지 하나로만 한다.
    """
    base_url, headers = _transport_connection(settings)
    budget = _transport_run_budget()
    cursor: str | None = None
    seen_cursors: set[str] = set()
    total = 0
    async with outbound_async_client(
        target=TRANSPORT_CALL_TARGET,
        base_url=base_url,
        timeout=transport_http_timeout(settings),
        headers=headers,
    ) as client:
        for page_number in range(1, _TRANSPORT_MAX_PAGES + 1):
            params: dict[str, Any] = {"limit": settings.kor_travel_transport_page_size}
            if cursor is not None:
                params["cursor"] = cursor
            response = await _transport_get(client, path, params, budget=budget)
            page = parse_export_page(_transport_json(response, path), where=path)
            require_current_collection(page.collection, where=path)
            if (
                cursor is None
                and unchanged_since is not None
                and page.collection.last_success_at == unchanged_since
            ):
                raise TransportExportUnchanged(path, unchanged_since)
            if on_collected_at is not None and page.collection.last_success_at is not None:
                # 페이지마다 원천 수집 시각을 알린다 — Valkey 상태의 신선도(ADR-114 D5).
                on_collected_at(page.collection.last_success_at)
            for item in page.items:
                total += 1
                yield parse(item)
            if not page.has_more:
                break
            assert page.next_cursor is not None  # parse_export_page가 보장한다.
            cursor = _advance_transport_cursor(
                path, page_number, cursor, page.next_cursor, seen_cursors
            )
    if total == 0:
        raise TransportExportEmpty(
            f"kor-travel-transport {path}가 0건이다. 완전 snapshot으로 전량 삭제하지 않고 실패한다."
        )


#: 기준정보 snapshot이 페이지 도중 만료(410)됐을 때 첫 페이지부터 다시 읽는 횟수. transport는
#: 첫 페이지 요청에서 새 snapshot을 연다(15분 TTL) — 한 번 더 읽어도 만료되면 run을 실패시킨다.
_REFERENCE_SNAPSHOT_RESTARTS: Final[int] = 1


async def _read_transport_reference_snapshot(
    client: httpx.AsyncClient,
    settings: KorTravelMapSettings,
    path: str,
    parse: Callable[[Mapping[str, Any]], Any],
    budget: upstream_retry.RetryBudget,
) -> list[Any]:
    """기준정보 snapshot 하나를 첫 페이지부터 끝까지 읽어 파싱한 item 목록을 돌려준다."""
    cursor: str | None = None
    seen_cursors: set[str] = set()
    snapshot_id: str | None = None
    total_count: int | None = None
    items: list[Any] = []
    stale_warned = False
    for page_number in range(1, _TRANSPORT_MAX_PAGES + 1):
        # transport는 cursor에 limit을 결박한다 — 모든 페이지에 같은 limit을 보낸다.
        params: dict[str, Any] = {"limit": settings.kor_travel_transport_reference_page_size}
        if cursor is not None:
            params["cursor"] = cursor
        response = await _transport_get(client, path, params, budget=budget)
        page = parse_reference_page(_transport_json(response, path), where=path)
        if snapshot_id is None:
            snapshot_id, total_count = page.snapshot_id, page.total_count
        elif page.snapshot_id != snapshot_id or page.total_count != total_count:
            raise TransportExportContractError(
                f"{path}: 페이지 도중 snapshot이 바뀌었다"
                f"({snapshot_id!r}→{page.snapshot_id!r}, total_count {total_count}→"
                f"{page.total_count})."
            )
        if page.meta.source_status == "stale" and not stale_warned:
            stale_warned = True
            _LOGGER.warning(
                "kor-travel-transport %s source_status=stale(source_collected_at=%s) — "
                "마지막 완결 성공 집합으로 적재한다",
                path,
                page.meta.source_collected_at.isoformat(),
            )
        items.extend(parse(item) for item in page.items)
        if not page.has_more:
            break
        assert page.next_cursor is not None  # parse_reference_page가 보장한다.
        cursor = _advance_transport_cursor(
            path, page_number, cursor, page.next_cursor, seen_cursors
        )
    if len(items) != total_count:
        raise TransportExportContractError(
            f"{path}: 받은 행({len(items)})이 total_count({total_count})와 다르다 — "
            "완전 snapshot이 아니다."
        )
    if not items:
        raise TransportExportEmpty(
            f"kor-travel-transport {path}가 0건이다. 완전 snapshot으로 전량 삭제하지 않고 실패한다."
        )
    return items


async def _iter_transport_reference_export(
    settings: KorTravelMapSettings,
    path: str,
    parse: Callable[[Mapping[str, Any]], Any],
) -> AsyncIterator[Any]:
    """기준정보 snapshot export(철도역·항구, transport T3)를 끝까지 읽어 파싱한 item을 낸다.

    완전 snapshot reconcile의 근거라서 다음 중 하나라도 어긋나면 적재 전에 실패한다:
    페이지마다 같은 ``snapshot_id``·``total_count``, ``meta.item_count`` = 그 페이지 행 수(파서가
    잰다), 끝에서 행 합계 = ``total_count``, 0건 아님, cursor 순환 없음.
    ``meta.source_status=stale``은 마지막 완결 성공 집합이라 받아들이되 경고를 남긴다(저변동
    기준정보 — ``ReferenceSourceStatus``). snapshot 전체를 다 읽은 **뒤에만** item을 낸다 —
    페이지 도중 snapshot이 만료(410)되면 :data:`_REFERENCE_SNAPSHOT_RESTARTS`번 첫 페이지부터 새
    snapshot을 다시 읽는다(옛 snapshot의 앞 페이지와 섞지 않는다).
    """
    base_url, headers = _transport_connection(settings)
    budget = _transport_run_budget()
    async with outbound_async_client(
        target=TRANSPORT_CALL_TARGET,
        base_url=base_url,
        timeout=transport_http_timeout(settings),
        headers=headers,
    ) as client:
        for attempt in range(_REFERENCE_SNAPSHOT_RESTARTS + 1):
            try:
                items = await _read_transport_reference_snapshot(
                    client, settings, path, parse, budget
                )
                break
            except TransportSnapshotExpired:
                if attempt >= _REFERENCE_SNAPSHOT_RESTARTS:
                    raise
                _LOGGER.warning(
                    "kor-travel-transport %s snapshot 만료(410) — 첫 페이지부터 다시 읽는다", path
                )
    for item in items:
        yield item


async def fetch_transport_rail_stations(
    settings: KorTravelMapSettings,
) -> AsyncIterator[TransportRailStation]:
    """도시·광역철도 역 기준정보(KRIC dataset 1294, 운영기관·노선마다 한 행 — ADR-120)."""
    async for station in _iter_transport_reference_export(
        settings, EXPORT_PATH_RAIL_STATIONS, parse_rail_station
    ):
        yield station


async def fetch_transport_ferry_ports(
    settings: KorTravelMapSettings,
) -> AsyncIterator[TransportFerryPort]:
    """여객선 항구 기준정보(국내선박운항정보 — ADR-120)."""
    async for port in _iter_transport_reference_export(
        settings, EXPORT_PATH_FERRY_PORTS, parse_ferry_port
    ):
        yield port


async def fetch_transport_fuel_stations(
    settings: KorTravelMapSettings,
    *,
    on_collected_at: Callable[[datetime], None] | None = None,
    unchanged_since: datetime | None = None,
) -> AsyncIterator[TransportFuelStation]:
    """오피넷 주유소 + 유종별 최신 가격(transport 전국 수집본).

    ``on_collected_at``은 페이지마다 그 페이지 근거 수집의 ``last_success_at``을 받는다(ADR-114 D5).
    ``unchanged_since``는 :func:`_iter_transport_export`를 본다(첫 페이지에서
    :class:`TransportExportUnchanged`).
    """
    async for station in _iter_transport_export(
        settings, EXPORT_PATH_FUEL_STATIONS, parse_fuel_station, on_collected_at, unchanged_since
    ):
        yield station


async def fetch_transport_rest_areas(
    settings: KorTravelMapSettings,
    *,
    on_collected_at: Callable[[datetime], None] | None = None,
) -> AsyncIterator[TransportRestArea]:
    """고속도로 휴게소 기준정보."""
    async for area in _iter_transport_export(
        settings, EXPORT_PATH_REST_AREAS, parse_rest_area, on_collected_at
    ):
        yield area


async def fetch_transport_rest_area_food(
    settings: KorTravelMapSettings,
    *,
    on_collected_at: Callable[[datetime], None] | None = None,
) -> AsyncIterator[TransportRestAreaFood]:
    """휴게소·주유소 표준 코드(KREX 0615)와 휴게소별 메뉴(KREX 0502) — ADR-127.

    이 export의 현재 집합은 "마지막 성공 수집이 본 행 그대로"다(transport ADR-013 개정 2026-11-27).
    페이지
    사이에 수집이 바뀌면 앞 페이지와 뒤 페이지가 다른 세대가 되므로, 모든 페이지의
    ``last_success_at``이
    같은지 확인하고 다르면 :class:`TransportExportNotCurrent`로 멈춘다(다음 tick이 다시 받는다).
    """
    seen: set[datetime] = set()

    def _seen(value: datetime) -> None:
        seen.add(value)
        if on_collected_at is not None:
            on_collected_at(value)

    items = [
        food
        async for food in _iter_transport_export(
            settings, EXPORT_PATH_REST_AREA_FOOD, parse_rest_area_food, _seen
        )
    ]
    if len(seen) > 1:
        raise TransportExportNotCurrent(
            "rest-area-food: 페이지 사이에 transport 수집 세대가 바뀌었다 — "
            "다음 실행에서 다시 받는다."
        )
    for food in items:
        yield food


async def fetch_transport_rest_areas_linked(
    settings: KorTravelMapSettings,
    *,
    on_collected_at: Callable[[datetime], None] | None = None,
) -> AsyncIterator[TransportRestArea]:
    """휴게소 기준정보에 한국도로공사 표준 코드·노선·상하행을 이어 낸다(ADR-127, PG place 적재용).

    두 export를 끝까지 받은 뒤에만 낸다. 먹거리 export가 503·404면 run이 실패한다 — 연결 없이 적재해
    facility_info의 코드가 사라졌다 돌아오는 출렁임을 만들지 않는다(실패한 run은 아무것도 바꾸지
    않는다).
    """
    areas = [
        area async for area in fetch_transport_rest_areas(settings, on_collected_at=on_collected_at)
    ]
    # ADR-136: transport export는 3일 창 안의 옛 키(이름::::) 행을 새 키 행과 함께 낸다 — 연결 전에
    # 옛 행을 빼야 같은 이름 둘이 0615 코드를 다투지 않는다.
    areas, _superseded = cast(
        "tuple[list[TransportRestArea], list[TransportRestArea]]",
        drop_superseded_legacy_rest_areas(cast("list[KrexRestAreaItem]", areas)),
    )
    foods = [food async for food in fetch_transport_rest_area_food(settings)]
    for area in with_rest_area_links(areas, foods):
        yield area


async def fetch_transport_rest_area_fuel_prices(
    settings: KorTravelMapSettings,
    *,
    on_collected_at: Callable[[datetime], None] | None = None,
    unchanged_since: datetime | None = None,
) -> AsyncIterator[TransportRestAreaFuelPrice]:
    """휴게소 주유소 현재 유가.

    ``unchanged_since``는 :func:`fetch_transport_fuel_stations`와 같다.
    """
    async for price in _iter_transport_export(
        settings,
        EXPORT_PATH_REST_AREA_FUEL_PRICES,
        parse_rest_area_fuel_price,
        on_collected_at,
        unchanged_since,
    ):
        yield price


async def fetch_transport_highway_incidents(
    settings: KorTravelMapSettings,
    *,
    on_collected_at: Callable[[datetime], None] | None = None,
) -> AsyncIterator[TransportHighwayIncident]:
    """마지막 성공 수집의 활성 돌발 **전체**(페이지 없음).

    transport는 수집이 실패했거나 30분 넘게 성공하지 못했으면 503을 낸다. 그때 이 fetcher가
    실패해야 notice reconcile이 오래된 집합으로 사건을 닫지 않는다 — 503을 빈 집합으로
    바꾸면 활성 사건 전체가 해소로 오판된다. Map도 ``collection`` 플래그와 ``collected_at``
    나이(30분)를 다시 잰다(:func:`require_fresh_incident_set`). transport #265(ADR-013
    2026-11-24 개정)부터 0건 활성 집합도 503이다 — 그래도 200 + 빈 목록이 오면 Valkey 상태
    적재는 거부(절대 하한 1건)로 막는다. 빈 목록은 그 검사를 통과한
    뒤에만 "지금 돌발 없음"이라는 사실이다.
    """
    base_url, headers = _transport_connection(settings)
    async with outbound_async_client(
        target=TRANSPORT_CALL_TARGET,
        base_url=base_url,
        timeout=transport_http_timeout(settings),
        headers=headers,
    ) as client:
        response = await _transport_get(
            client,
            EXPORT_PATH_HIGHWAY_INCIDENTS_ACTIVE,
            {},
            budget=_transport_run_budget(),
        )
        active = parse_active_incident_set(
            _transport_json(response, EXPORT_PATH_HIGHWAY_INCIDENTS_ACTIVE)
        )
    require_fresh_incident_set(active, now=_utcnow())
    if on_collected_at is not None:
        on_collected_at(active.collected_at)
    for incident in active.items:
        yield incident


async def fetch_transport_airports(
    settings: KorTravelMapSettings,
) -> AsyncIterator[TransportAirport]:
    """국내 운영 공항 전체(transport의 krairport 번들 메타데이터)."""
    base_url, headers = _transport_connection(settings)
    async with outbound_async_client(
        target=TRANSPORT_CALL_TARGET,
        base_url=base_url,
        timeout=transport_http_timeout(settings),
        headers=headers,
    ) as client:
        response = await _transport_get(
            client, EXPORT_PATH_AIRPORTS, {}, budget=_transport_run_budget()
        )
        airports = parse_airports(_transport_json(response, EXPORT_PATH_AIRPORTS))
    for airport in airports:
        yield airport


#: 국가유산 행사 rolling window. provider ``iter_months`` 기본값과 같은 창이지만
#: **Map이 소유한다** — 요청 수를 셀 수 있어야 쿼터 비율을 말할 수 있다.
_KRHERITAGE_EVENT_MONTHS_BACK: Final[int] = 1
_KRHERITAGE_EVENT_MONTHS_AHEAD: Final[int] = 12


def _krheritage_event_months(anchor: date) -> Iterator[tuple[int, int]]:
    """``anchor`` 기준 rolling window의 ``(year, month)``를 순서대로 낸다.

    지난달 1개 + 이번 달 + 다음 12개월 = 14개. 그 수가 곧 이 fetcher의 요청 수다.
    """

    start = (anchor.year * 12) + (anchor.month - 1) - _KRHERITAGE_EVENT_MONTHS_BACK
    total = _KRHERITAGE_EVENT_MONTHS_BACK + _KRHERITAGE_EVENT_MONTHS_AHEAD + 1
    for offset in range(total):
        zero_based = start + offset
        yield zero_based // 12, (zero_based % 12) + 1


async def fetch_krheritage_events(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """국가유산 행사(event) record를 krheritage public client로 stream한다.

    ``settings.data_go_kr_service_key``에서 service key를 읽어
    ``HeritageClient(api_key=...)``를 열고 rolling window의 달마다
    ``client.event.by_month(...)``를 불러 record(``HeritageEvent``,
    ``KrHeritageEvent`` Protocol 충족)를 lazily yield 한다.
    async generator가 살아 있는 동안 client는 열려 있고, 소비 종료(또는 aclose)시
    ``finally``에서 ``await client.aclose()``로 닫는다.

    **``iter_months()`` 대신 Map이 직접 돈다.** 둘은 같은 창을 돌고 호출 수도
    같지만(:data:`_KRHERITAGE_EVENT_MONTHS_BACK`/``_AHEAD``가 provider 기본값과
    같다), ``iter_months``는 provider **안에서** 달을 돌기 때문에 이 층이 요청
    수를 셀 수 없다. 비어 있는 달도 요청 1건을 쓰므로 record 수로는 역산되지
    않는다 — "한도의 몇 %를 쓰는가"에 대답하려면 창을 Map이 소유해야 한다
    (2026-09-13 적대 리뷰 2차: 종전 면제 사유 "알 수 없다"가 사실과 달랐다).
    """
    secret = settings.data_go_kr_service_key
    if secret is None:
        raise ProviderCredentialMissing(
            "krheritage events live fetch에는 "
            "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY (source DATA_GO_KR_SERVICE_KEY)가 "
            "필요하다."
        )
    api_key = secret.get_secret_value()

    # provider public client는 ADR-044 로컬 체크아웃이며 hard dependency가
    # 아니므로(부재 가능), datagokr와 동일하게 import time이 아닌 호출 시점에
    # ``importlib`` + ``cast(Any, ...)``로 lazy resolve한다.
    krheritage = cast(Any, importlib.import_module("krheritage"))

    provider_transport = outbound_provider_transport(KRHERITAGE_CALL_TARGET)
    client = krheritage.HeritageClient(api_key=api_key, http_transport=provider_transport)
    months = tuple(_krheritage_event_months(date.today()))
    budget = provider_call_retry_budget(settings, expected_calls=len(months))
    try:
        for year, month in months:

            # `by_month`는 달마다 정확히 HTTP 1건이다(provider 소스 확인). 첫 시도는 여기서,
            # 재시도는 `count_retries`가 센다.
            note_upstream_request()
            for record in await provider_call_with_retry(
                partial(client.event.by_month, year=year, month=month),
                label=f"krheritage event.by_month {year}-{month:02d}",
                budget=budget,
                count_retries=True,
            ):
                yield record
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


async def fetch_krheritage_items(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """국가유산 본체(place/area) record를 krheritage public client로 stream한다 (#380).

    ``HeritageClient()``를 **keyless**로 열고 — 국가유산 search/detail은
    khs.go.kr OpenAPI라 service key가 필요 없다(provider transport는
    ``apis.data.go.kr`` URL에만 serviceKey를 주입) — settings
    ``krheritage_kind_codes``(기본 ``"11,12,13,15,16"``: 국보/보물/사적/
    천연기념물/명승)의 종목코드별로 ``client.search.iter_all_details(
    page_size=100, ccba_kdcd=...)``의 record(``HeritageDetail``, krtour
    ``KrHeritageItem`` Protocol 충족)를 lazily yield한다.

    detail이 **1건당 1 HTTP 콜**이므로 run당 상한
    ``krheritage_max_items_per_run``(기본 5000)에서 끊는다
    (``mcst_max_items_per_dataset`` 가드 패턴). async generator, ``finally``에서
    ``await client.aclose()``.
    """
    # provider public client는 ADR-044 로컬 체크아웃이며 hard dependency가
    # 아니므로(부재 가능), datagokr와 동일하게 import time이 아닌 호출 시점에
    # ``importlib`` + ``cast(Any, ...)``로 lazy resolve한다.
    krheritage = cast(Any, importlib.import_module("krheritage"))

    kind_codes = [
        code.strip() for code in settings.krheritage_kind_codes.split(",") if code.strip()
    ]
    max_items = settings.krheritage_max_items_per_run
    with_images = settings.allow_unverified_heritage_images
    provider_transport = outbound_provider_transport(KRHERITAGE_CALL_TARGET)
    client = krheritage.HeritageClient(http_transport=provider_transport)
    # detail이 record당 1건이라 호출 수는 상한(`max_items`)이 지배한다 — 목록 페이지는 그 1%다.
    # 이미지 목록을 받으면(ADR-126 개정 2026-11-29) record당 1건이 더 붙는다.
    budget = provider_call_retry_budget(
        settings, expected_calls=max_items * (2 if with_images else 1)
    )
    seen = 0
    failed: list[KrHeritageDetailUnavailable] = []
    try:
        for kind_code in kind_codes:
            async with aclosing(
                _iter_krheritage_details(
                    client, kind_code=kind_code, budget=budget, with_images=with_images
                )
            ) as details:
                async for record in details:
                    if isinstance(record, KrHeritageDetailUnavailable):
                        failed.append(record)
                        if len(failed) > KRHERITAGE_DETAIL_FAILURE_MAX:
                            # 어떤 run 크기에서도 asset 상한을 넘었다 — 남은 상세(원천 전체
                            # 장애면 수천 건, 건마다 재시도까지)를 부를 이유가 없다.
                            raise KrHeritageDetailOutage(failed, attempted=seen + 1)
                    yield record
                    seen += 1
                    if seen >= max_items:
                        return
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


#: 상세를 받지 못해 이번 run에서 뺄 수 있는 국가유산 수의 절대 상한. asset 상한
#: (``min(50, 2%)``)의 절대값이고, fetcher의 조기 중단(:class:`KrHeritageDetailOutage`)도 쓴다 —
#: 실패가 이 수를 넘으면 어떤 run 크기에서도 asset 상한을 넘으므로 더 부를 이유가 없다.
#:
#: 연속 실패 수로는 멈추지 않는다(리뷰 결정 2026-12-03). 실패는 몰려 난다 — 몇 초짜리 HTTP 200
#: 점검·WAF page나 짧은 망 장애가 수십 건을 연달아 실패시켜도 누적이 상한 안이면 종전처럼 그
#: 장소만 빼고 적재가 성공해야 한다. 연속 문턱을 두면 월 1회 run이 재시도 없이 실패하거나(형식
#: 오류로 분류) step 재시도가 전량을 다시 받는다. 원천 전체 장애는 누적 51번째 실패에서 잡힌다.
KRHERITAGE_DETAIL_FAILURE_MAX: Final = 50


def krheritage_detail_failures_mostly_transient(
    failed: Sequence[KrHeritageDetailUnavailable],
) -> bool:
    """상세 실패의 과반이 재시도를 다 쓴 **일시** 장애(네트워크·5xx)인가.

    참이면 원천 장애라 step 재시도를 남긴다(``allow_retries=True``). 거짓(형식 변경·파싱·검증이
    과반)이면 같은 응답을 다시 받아도 같으므로 재시도 없이 실패한다. asset의 상한 검사와
    fetcher의 조기 중단이 같은 판정을 쓴다.
    """

    transient = sum(1 for record in failed if record.transient)
    return transient * 2 > len(failed)


class KrHeritageDetailOutage(Exception):
    """국가유산 상세가 원천 전체 장애 수준으로 실패해 fetch를 일찍 멈췄다.

    누적 실패가 :data:`KRHERITAGE_DETAIL_FAILURE_MAX`를 넘으면 던진다 — 그때는 어떤 run 크기에서도
    asset 상한을 넘었다. asset이 받아 상한 초과와 같은 분류의 :class:`dagster.Failure`로 바꾼다
    (일시 장애 과반 → 재시도, 그 밖 → 재시도 없음).
    """

    def __init__(
        self,
        failed: Sequence[KrHeritageDetailUnavailable],
        *,
        attempted: int,
    ) -> None:
        self.failed: tuple[KrHeritageDetailUnavailable, ...] = tuple(failed)
        self.attempted = attempted
        super().__init__(
            f"국가유산 상세 {attempted}건 중 {len(self.failed)}건 실패 — 절대 상한"
            f" {KRHERITAGE_DETAIL_FAILURE_MAX}건을 넘어 fetch를 멈춘다"
        )


@dataclass(frozen=True, slots=True)
class KrHeritageDetailUnavailable:
    """상세(``SearchKindOpenapiDt``)를 받지 못한 국가유산 — **적재하지 않는 표식**이다.

    목록 행만으로 싣지 않는다. ``feature_id``에 ``bjd_code``가 들어가는데(``core/ids.py``), 원천
    좌표가 없는 장소(운영 약 1,338건, #1459)는 상세의 소재지(``ccbaLcad``)로 좌표·법정동을 얻는다
    — 목록 행으로 실으면 법정동이 비거나 시군구 수준이 되어 ``feature_id``가 바뀌고, 다음 정상
    run이 다시 되돌린다(PinVi 저장 장소·병합 기록이 끊긴다). 그래서 이번 run에서 그 장소를
    **빼고** 기존 Feature를 손대지 않는다 — 국가유산 적재는 부재 은퇴를 하지 않으므로
    (``retire_geometryless_areas``만) 빠진 장소는 그대로 남고, asset은 그래도 이 표식의
    :attr:`source_entity_id`를 ``retained_source_entity_ids``로 넘겨 부재 은퇴를 켜더라도 은퇴되지
    않게 한다. asset이 이 표식을 걸러 내고 수·종류를 세며, 상한을 넘으면 적재 전에 실패한다.
    """

    ccba_kdcd: str
    ccba_asno: str
    ccba_ctcd: str
    failure_kind: str
    transient: bool

    @property
    def source_entity_id(self) -> str:
        """적재 자연키 — provider ``HeritageKey.natural_key``(``kdcd-asno-ctcd``)와 같은 형식."""

        return f"{self.ccba_kdcd}-{self.ccba_asno}-{self.ccba_ctcd}"


def _is_krheritage_detail_failure(exc: BaseException) -> bool:
    """상세 하나로 가둘 실패인가 — krheritage 오류 계열·모델 검증 실패·소진된 일시 오류만.

    krheritage의 예외(``SchemaDriftError``·``PayloadParseError``·``ApiErrorResponse`` 등)는 모두
    ``krheritage`` 패키지에 정의된다 — 모듈로 가른다(provider 예외 계층을 import하지 않는다).
    ``HeritageDetail.model_validate``의 pydantic ``ValidationError``(복합키 결측 등 그 행의 모양
    문제)도 그 장소 하나의 실패다.
    """

    module = type(exc).__module__.split(".", 1)[0]
    if module == "krheritage" or isinstance(exc, PydanticValidationError):
        return True
    return is_transient_upstream_failure(exc)


#: 국가유산 목록 요청 페이지 크기. provider ``search.list``의 기본값과 같다.
_KRHERITAGE_PAGE_SIZE: Final[int] = 100


async def _iter_krheritage_details(
    client: Any,
    *,
    kind_code: str,
    budget: upstream_retry.RetryBudget | None = None,
    with_images: bool = False,
) -> AsyncGenerator[Any, None]:
    """국가유산 종목코드 하나의 상세(detail) record를 전부 yield한다.

    provider의 ``search.iter_all_details()``를 쓰지 않는다. 그 안의
    ``iter_pages``는 ``if len(result.items) < page_size: return`` 하나로 끝내는데,
    같은 provider가 **복합키 결측 row를 건너뛴다**(PR#6). 둘이 겹치면 만재 페이지
    하나에서 row 하나만 빠져도 목록이 그 자리에서 조용히 끝난다.

    이 위험은 이 저장소가 이미 알고 있었다 — ``pyproject.toml``의 krheritage 핀이
    그 이유로 ``6076b523``에 묶여 있었고, 해제 조건은 "provider 측에서 total 기반
    종료를 복구한 뒤"였다. upstream은 그것을 복구하지 않았다(``8cde3aff`` 확인).
    그래서 **Map 쪽에서 권위를 되찾는다** — ``PaginatedResult.total``을 권위로 쓰는
    :func:`iter_paginated_items` 아래로 옮기면 provider의 종료 조건에 기대지 않게
    되고, 핀을 묶어 둘 이유도 함께 사라진다.

    상세 조회 규율은 provider의 것을 그대로 따른다 — 복합키 3요소가 모두 있어야
    ``details()``를 부를 수 있고, 결측 row는 조용히 버리지 않고 경고를 남긴다.

    목록 페이지와 상세 하나하나가 호출 단위 재시도 경계(:func:`provider_call_with_retry`)를 지난다 —
    상세 4,000건 중 하나의 5xx가 종목 전체를 처음부터 다시 돌게 하지 않는다. ``budget``을
    주지 않으면(시험) 하한 예산을 쓴다.

    ``with_images``가 참이면 상세마다 이미지 목록(``search.images`` — ``SearchImageOpenapi``, 정확히
    HTTP 1건)을 더 받아 ``HeritageDetail.images``에 붙인다(ADR-126 개정 2026-11-29, 설정
    ``allow_unverified_heritage_images``). 이미지 호출도 상세처럼 재시도 경계·계수를 지나지만
    재시도까지 실패하면 **경고를 남기고 그 장소만 이미지 없이** 내보낸다(종목마다 실패 수 요약
    경고). 내부 테스트용 이미지 하나가 설명문·좌표·주소를 포함한 국가유산 적재 전체를
    멈추게 하지 않으려는 선택이다(ADR-126 개정). 그 장소는 이번 적재에서 빈 이미지 목록으로
    기록되고 다음 적재가 다시 받는다.
    """

    call_budget = budget if budget is not None else upstream_retry.RetryBudget()
    image_failures = 0

    async def _page(page_no: int) -> ProviderPage:
        result = await provider_call_with_retry(
            partial(
                client.search.list,
                page_size=_KRHERITAGE_PAGE_SIZE,
                page=page_no,
                ccba_kdcd=kind_code,
            ),
            label=f"krheritage search.list kdcd={kind_code} p{page_no}",
            budget=call_budget,
            count_retries=True,
        )
        return ProviderPage(items=list(result.items), total_count=result.total)

    async for summary in aiter_paginated_items(
        _page,
        num_of_rows=_KRHERITAGE_PAGE_SIZE,
        label=f"krheritage search.list kdcd={kind_code}",
        warn=_LOGGER.warning,
    ):
        key = summary.key
        if not (key.ccba_kdcd and key.ccba_asno and key.ccba_ctcd):
            _LOGGER.warning(
                "krheritage: 복합키가 불완전한 목록 row를 건너뛴다 "
                "(kdcd=%r asno=%r ctcd=%r name=%r)",
                key.ccba_kdcd,
                key.ccba_asno,
                key.ccba_ctcd,
                summary.name_ko,
            )
            continue
        # detail은 record당 정확히 1 HTTP다(이 파일 위쪽 docstring과
        # `krheritage_max_items_per_run`이 같은 사실에 기대고 있다). 목록
        # 페이지만 세면 실린 수가 실제의 ~1%가 된다 - run 하나가 목록 ~45건,
        # detail ~4,000건이다. 첫 시도는 여기서, 재시도는 `count_retries`가 센다.
        note_upstream_request()
        try:
            detail = await provider_call_with_retry(
                partial(client.search.details, key.ccba_kdcd, key.ccba_asno, key.ccba_ctcd),
                label=(
                    f"krheritage search.details {key.ccba_kdcd}/{key.ccba_asno}/{key.ccba_ctcd}"
                ),
                budget=call_budget,
                count_retries=True,
            )
        except Exception as exc:
            # 상세 하나의 실패(형식 변경·HTML 오류 page·재시도를 다 쓴 장애)가 국가유산 적재 전체를
            # 멈추게 하지 않는다. 그 장소는 이번 run에서 싣지 않는다 — 목록 행으로 실으면
            # feature_id가 바뀔 수 있다(:class:`KrHeritageDetailUnavailable`). 실패 수의 상한은
            # asset이 적재 전에 본다. provider 오류가 아닌 것(Map 쪽 결함·환경)은 그대로 올린다.
            if not _is_krheritage_detail_failure(exc):
                raise
            _LOGGER.warning(
                "krheritage: 상세를 받지 못해 이번 run에서 이 장소를 싣지 않는다"
                "(기존 Feature 유지) "
                "(kdcd=%s asno=%s ctcd=%s, %s: %s)",
                key.ccba_kdcd,
                key.ccba_asno,
                key.ccba_ctcd,
                type(exc).__name__,
                exc,
            )
            yield KrHeritageDetailUnavailable(
                ccba_kdcd=str(key.ccba_kdcd),
                ccba_asno=str(key.ccba_asno),
                ccba_ctcd=str(key.ccba_ctcd),
                failure_kind=type(exc).__name__,
                transient=is_transient_upstream_failure(exc),
            )
            continue
        if with_images:
            # `images`도 record당 정확히 1 HTTP다(provider `SearchService.images`).
            note_upstream_request()
            try:
                images = await provider_call_with_retry(
                    partial(client.search.images, key.ccba_kdcd, key.ccba_asno, key.ccba_ctcd),
                    label=(
                        "krheritage search.images "
                        f"{key.ccba_kdcd}/{key.ccba_asno}/{key.ccba_ctcd}"
                    ),
                    budget=call_budget,
                    count_retries=True,
                )
            except Exception as exc:  # 테스트용 이미지가 핵심 적재를 막지 않는다(ADR-126 개정)
                image_failures += 1
                _LOGGER.warning(
                    "krheritage: 이미지 목록을 받지 못해 이 장소는 이미지 없이 적재한다 "
                    "(kdcd=%s asno=%s ctcd=%s, %s: %s)",
                    key.ccba_kdcd,
                    key.ccba_asno,
                    key.ccba_ctcd,
                    type(exc).__name__,
                    exc,
                )
                images = ()
            detail = detail.model_copy(update={"images": tuple(images)})
        yield detail
    if image_failures:
        _LOGGER.warning(
            "krheritage kdcd=%s: 이미지 목록 실패 %d건 — 그 장소들은 이번 적재에서 이미지 없이 "
            "기록됐다(다음 적재가 다시 받는다)",
            kind_code,
            image_failures,
        )



def fetch_mois_license_records(
    settings: KorTravelMapSettings,
    *,
    service_slugs: tuple[str, ...] | None = None,
) -> Iterator[Any]:
    """미리 sync된 MOIS 소스 SQLite DB에서 영업중 인허가 record를 stream한다.

    MOIS 인허가는 live REST가 아니라 별도 sync step(Phase A — LOCALDATA
    download/적재, **본 task scope 밖**)이 채워둔 SQLite 소스 DB를 읽는다.
    본 fetcher(Phase B)는 그 DB를 **읽기만** 한다.

    ``settings.mois_source_db_path``(env ``KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH``)에서
    소스 DB 경로를 읽어, 미설정/파일 부재 시 ``ProviderCredentialMissing``으로
    명확히 실패한다. 경로가 유효하면 sqlite engine + ``Session``을 열고
    ``mois.db.iter_open_place_records(session, service_slugs=...)``의 record
    (``mois.db.PlaceRecord``, krtour ``MoisLicensePlaceRecord`` Protocol 충족)를
    lazily yield한다. scope는 krtour ``PROMOTED_SERVICE_SLUGS``(42 업종)로 좁힌다.
    ``service_slugs``를 주면 그 업종만 읽는다(재개형 적재의 업종 선택, ADR-108) — PROMOTED
    밖의 이름은 조용히 비우지 않고 ``ValueError``로 거부한다. 업종은 적재 순서
    (``providers.mois.MOIS_SLUG_LOAD_ORDER`` — 숙박·관광 먼저, 대량 식음 마지막; settings
    ``mois_load_priority_slugs``가 있으면 그 업종이 맨 앞 — plan과 같은 함수)로 한 번에
    하나씩 연속으로 나오고, 업종 안은 ``mng_no`` 순이다. 숙박 계열(``LICENSE_DEDUP_FAMILY``)·
    호텔 안 시설(``IN_BUILDING_FACILITY_SLUGS``)에서 앞 업종의 같은 시설에 가려진 record는
    ``ShadowedLicenseRecord``로 감싸 낸다(적재기가 철회 대상으로 본다).
    generator가 살아 있는 동안 session은 열려 있고, 소비 종료(또는 close)시
    ``finally``에서 ``session.close()`` + ``engine.dispose()``로 정리한다.
    """
    db_path = settings.mois_source_db_path
    if db_path is None or not pathlib.Path(db_path).is_file():
        raise ProviderCredentialMissing(
            "MOIS 인허가 live fetch에는 미리 sync된 MOIS 소스 SQLite DB가 "
            "필요하다. Phase A sync(LOCALDATA download/적재)를 먼저 실행하고 "
            "DB 경로를 설정하라. (KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH)"
        )

    # provider record 모델/streaming 함수는 ADR-044 로컬 체크아웃이며 hard
    # dependency가 아니므로(부재 가능), datagokr와 동일하게 import time이 아닌
    # 호출 시점에 ``importlib`` + ``cast(Any, ...)``로 lazy resolve한다.
    mois_db = cast(Any, importlib.import_module("mois.db"))
    # PROMOTED_SERVICE_SLUGS는 krtour(본 repo)이므로 top-level import으로 충분.
    from kortravelmap.providers.mois import (
        IN_BUILDING_FACILITY_SLUGS,
        LICENSE_DEDUP_FAMILY,
        PROMOTED_SERVICE_SLUGS,
        LicenseShadowIndex,
        ShadowedLicenseRecord,
        order_service_slugs,
    )

    priority = settings.mois_load_priority_slugs
    if service_slugs is None:
        selected = order_service_slugs(PROMOTED_SERVICE_SLUGS, priority=priority)
    else:
        unknown = sorted(set(service_slugs) - PROMOTED_SERVICE_SLUGS)
        if unknown or not service_slugs:
            raise ValueError(
                f"MOIS 적재 업종 선택이 PROMOTED 업종이 아니다: {unknown or '(빈 선택)'}"
            )
        selected = order_service_slugs(service_slugs, priority=priority)

    # 파일 registry hook (H9) — Phase B가 소스 DB 소비를 시작했음을 기록.
    # consumer가 run당 generator를 한 번 생성하는 경로라 memo 불필요, 내부에서
    # 실패 무해화. 지연 import로 모듈 초기화 순환을 피한다.
    from .file_registry_hooks import record_mois_source_loaded

    record_mois_source_loaded(settings)

    engine = create_engine(f"sqlite:///{db_path}")
    session = Session(engine)
    try:
        # 숙박 계열 중복 색인은 선택과 무관하게 원천 전체 family로 만든다 — 관광숙박업만 고른
        # run도 lodgings의 같은 시설을 알아야 가린다(docs/etl/mois-feature-etl.md §6.3).
        shadow = (
            LicenseShadowIndex.build(
                mois_db.iter_open_place_records(session, service_slugs=LICENSE_DEDUP_FAMILY)
            )
            if set(selected) & {*LICENSE_DEDUP_FAMILY, *IN_BUILDING_FACILITY_SLUGS}
            else None
        )
        # 업종을 적재 순서(MOIS_SLUG_LOAD_ORDER)로 하나씩 읽는다 — provider 질의는 업종을
        # 이름순으로 섞으므로 업종마다 따로 묻는다. 업종 안 순서는 provider의 mng_no 순이다.
        for slug in selected:
            for record in mois_db.iter_open_place_records(session, service_slugs=(slug,)):
                winner = shadow.winner_for(record) if shadow is not None else None
                yield record if winner is None else ShadowedLicenseRecord(record, winner)
    finally:
        session.close()
        engine.dispose()


async def fetch_knps_point_records(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """KNPS point file dataset record를 knps public client로 stream한다.

    ``settings.knps_point_dataset_key``의 keyless file dataset을 받아
    ``client.files.read_place_records(key)``의 typed record(``KnpsPlaceRecord``,
    krtour ``KnpsPointRecord`` Protocol 충족 — provider가 헤더 정규화)를 yield한다.
    krtour 측 best-guess 컬럼 매핑이 아니라 provider(python-knps-api>=0.2)의 typed
    record를 직접 소비한다(ADR-044). 다운로드/파싱은 async이므로 async generator다.
    dataset key가 카탈로그에 없으면 명확히 실패한다(keyless라 credential은 없음).
    """
    dataset_key = settings.knps_point_dataset_key
    knps = cast(Any, importlib.import_module("knps"))
    provider_transport = outbound_provider_transport(KNPS_CALL_TARGET)
    client = knps.KnpsClient(http_transport=provider_transport)
    try:
        note_upstream_request()
        records = await client.files.read_place_records(dataset_key)
        for record in records:
            yield record
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


async def fetch_knps_geometry_records(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """KNPS geometry(route/area) file dataset record를 stream한다.

    ``settings.knps_geometry_dataset_key`` dataset을
    ``client.files.read_geo_records(key)``로 받아 typed record(``KnpsGeoRecord``,
    krtour ``KnpsGeometryRecord`` Protocol 충족, geometry는 WGS84 WKT)를 yield한다.
    SHP polygon dataset은 provider의 ``geo`` extra가 필요할 수 있다.
    """
    dataset_key = settings.knps_geometry_dataset_key
    knps = cast(Any, importlib.import_module("knps"))
    provider_transport = outbound_provider_transport(KNPS_CALL_TARGET)
    client = knps.KnpsClient(http_transport=provider_transport)
    try:
        note_upstream_request()
        records = await client.files.read_geo_records(dataset_key)
        for record in records:
            yield record
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


#: krforest 페이지네이션의 **절대** 상한. ``num_of_rows=1000``이므로 1장 = 1,000행이다.
#: 선언 건수(``total_count``)를 알면 헬퍼가 그 아래에서 상한을 잡는다.
#:
#: **처음 적은 전제가 낡아서 prod를 멈췄다.** 그 자리에 "이 네 dataset은 10장
#: 근처도 아니다 — 휴양림·산악기상·산불위험·산사태 모두 수천 행대"라고 적었는데,
#: 산사태 예보발령은 그 뒤로 자라 2026-09-19 실측에서 **10,562건**을 선언했다.
#: 상한 10장(=10,000행)에 걸려 `ProviderPaginationOverrun`으로 job이 매번
#: 실패했다. 검사기가 제 일을 한 것이지만(조용한 절단 대신 시끄러운 실패),
#: 숫자의 근거가 **그때 한 번 센 값**이었던 것이 문제다.
#:
#: 그래서 숫자를 올리면서 근거를 :data:`_KRFOREST_LARGEST_DECLARED_ROWS`로
#: 꺼내 둔다 — 상한이 그 값의 두 배를 넘는지 검사가 센다. 다음에 어떤 dataset이
#: 이 여유를 먹으면 **prod가 아니라 CI에서** 먼저 말한다.
#:
#: **남은 구조 문제**: 산사태 예보발령은 발령마다 행이 쌓이는 append-only 피드라
#: 계속 자란다. run마다 전 이력을 다시 걷는 지금 형태는 절대 상한을 언젠가 또
#: 먹는다 — 증분 수집(최근 발령분만)으로 바꾸는 것이 옳은 처방이고, 그것은
#: 이 상수와 별건이다.
#:
#: **라이브러리 iterator를 버린 이유는 폭주가 아니라 조용한 절단이다.** 처음 이
#: 자리에 "``max_pages``를 주지 않으면 10,000페이지까지 간다"고 적었는데 **거꾸로**였다
#: (적대 리뷰 지적). ``krforest``의 ``iter_pages``는
#: ``page_ceiling = min(max(ceil(total_count / num_of_rows), 1), 10_000)``이라
#: 10,000은 **추정치의 천장**이지 fallback이 아니다. 그리고 응답에 ``totalCount``가
#: 없으면 ``_http.py``가 ``total_count = len(items)``로 채우므로 추정치가 **1**이 되고,
#: 라이브러리는 1페이지만 읽고 **조용히 ``return``한다**. 10,000에 닿으려면 upstream이
#: 천만 건 이상을 선언해야 한다.
#:
#: 즉 실제 위험은 "쿼터 폭주"가 아니라 **행 누락이 성공으로 보이는 것**이다. 이
#: 저장소의 헬퍼는 짧은 페이지를 마지막 페이지로 읽지 않고, 상한을 넘기면
#: ``ProviderPaginationOverrun``으로 시끄럽게 실패한다.
#:
#: ``max_pages``가 아니라 ``absolute_max_pages``로 넘긴다. 전자는 천장이 아니라
#: **바닥**이라 upstream이 선언한 건수가 그 위로 올려 버린다 — 처음에 그것을
#: ``max_pages``로 줬다가, 선언 건수를 10억으로 둔 테스트가 1,000페이지를 전부 걷는
#: 것을 보고 알았다.
#: 지금까지 **실제로 관측한** krforest 최대 선언 건수.
#:
#: 2026-09-19 산사태 예보발령 10,562건(`ProviderPaginationOverrun` 문구에서 읽음).
#: 나머지 셋(휴양림·산악기상·산불위험)은 이번에 다시 재지 않았다 — 이 값은
#: "우리가 본 것"이지 "상류의 상한"이 아니다.
_KRFOREST_LARGEST_DECLARED_ROWS: Final = 10_562

_KRFOREST_MAX_PAGES: Final = 40


async def _iter_krforest_records(
    endpoint: Callable[..., Awaitable[Any]],
    *,
    label: str,
    num_of_rows: int = 1000,
    budget: upstream_retry.RetryBudget | None = None,
) -> AsyncIterator[Any]:
    """krforest 페이지 API를 **상한이 있는** 저장소 공통 규칙으로 순회한다.

    페이지마다 호출 단위 재시도 경계를 지난다 — ``ForestNoDataError``(``failure_kind="no_data"``)
    는 일시 오류가 아니므로 재시도 없이 그대로 페이지 끝 판정으로 간다.
    """

    krforest = cast(Any, importlib.import_module("krforest"))
    call_budget = budget if budget is not None else upstream_retry.RetryBudget()

    async def _page(page_no: int) -> ProviderPage:
        page = await provider_call_with_retry(
            partial(endpoint, page_no=page_no, num_of_rows=num_of_rows),
            label=f"{label} p{page_no}",
            budget=call_budget,
            count_retries=True,
        )
        return ProviderPage(items=page.items, total_count=page.total_count)

    async for record in aiter_paginated_items(
        _page,
        num_of_rows=num_of_rows,
        label=label,
        absolute_max_pages=_KRFOREST_MAX_PAGES,
        end_of_pages=(krforest.ForestNoDataError,),
        # **첫 페이지 NODATA는 종료가 아니라 실패다.** 이 네 fetcher는 전부
        # authoritative snapshot 적재로 흘러가고, 그중 산악기상·산불위험은
        # `retire_absent_from_snapshot=True`로 적재된다 — 빈 snapshot 하나가 그
        # source의 feature를 **전부 은퇴**시킨다. 종전 라이브러리 iterator는
        # `ForestNoDataError`를 잡지 않아 asset이 시끄럽게 죽었고, 이 헬퍼로
        # 옮기며 `end_of_pages`를 단 것이 그 신호를 삼켰다(2026-09-13 적대 리뷰).
        first_page_end_of_pages_is_failure=True,
        warn=_LOGGER.warning,
    ):
        yield record


async def fetch_krforest_recreation_forests(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """전국휴양림표준데이터(15013111) 공개 파일을 서비스키 없이 stream한다.

    Open API(``tn_pubr_public_rcrfrst_api``, 종전 krforest ``travel.standard_recreation_forests``)는
    Map 운영 키와 krforest 라이브러리 키 **둘 다** 403이다(2026-12-02) — 이 asset은 그 뒤로
    매번 실패했다. 포털 공개 파일은 키 없이 전체 snapshot(실측 186행)을 준다. 행은
    ``python-datagokr-api``의 ``PublicRecreationForest``(``RecreationForestItem`` Protocol 충족)다.

    dataset key(``krforest_recreation_forests``)와 provider 신원(``python-krforest-api``)은
    레지스트리 신원이자 ``feature_id`` 입력이라 그대로 둔다 — 원천 라이브러리만 바뀐다.
    행 선택(경상남도 도청 재등록·같은 키 — ``select_recreation_forest_rows``)은 asset이 snapshot
    전량을 보고 한다. 여기서는 거르지 않고 원문 정렬 순서로만 내준다.
    """
    # 키가 필요 없다 — settings는 재시도 예산(비율·하한)에만 쓴다.
    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(http_transport=provider_transport)
    try:
        records = await _read_datagokr_standard_file(
            settings, client.recreation_forest, label="datagokr recreation_forest file"
        )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    for record in _in_canonical_order(records):
        yield record


async def fetch_krforest_arboretums(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """휴양림 수목원 SHP record를 krforest public client로 stream한다.

    ``ForestClient.travel.recreation_forest_arboretums()``(SHP 다운로드+파싱, WGS84
    point)의 record(``ForestSpatialPoint``, krtour ``ForestSpatialItem`` Protocol
    충족)를 yield한다. SHP 파싱은 provider의 ``geo`` extra가 필요할 수 있다(배포
    환경 의존, 실 fetch 검증은 T-212e). file 다운로드도 data.go.kr key를 쓴다.
    """
    secret = settings.data_go_kr_service_key
    if secret is None:
        raise ProviderCredentialMissing(
            "krforest arboretums live fetch에는 "
            "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY (source DATA_GO_KR_SERVICE_KEY)가 "
            "필요하다."
        )
    api_key = secret.get_secret_value()

    krforest = cast(Any, importlib.import_module("krforest"))
    provider_transport = outbound_provider_transport(KRFOREST_CALL_TARGET)
    client = krforest.ForestClient(api_key=api_key, http_transport=provider_transport)
    try:
        # 호출 1회가 provider 안에서 popup 페이지 + 본문 파일 >=2건을 받는다.
        # 그 배수는 provider 내부라 여기서는 1로 센다 - 그래서 이름이 `_min`이다.
        note_upstream_request()
        records = await client.travel.recreation_forest_arboretums()
        for record in records:
            yield record
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


async def fetch_krforest_mountain_trails(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """산림청 등산로 SHP route feature를 `ForestSpatialFeature`로 stream한다."""

    secret = settings.data_go_kr_service_key
    if secret is None:
        raise ProviderCredentialMissing(
            "krforest mountain trails live fetch에는 "
            "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY (source DATA_GO_KR_SERVICE_KEY)가 "
            "필요하다."
        )
    krforest = cast(Any, importlib.import_module("krforest"))
    provider_transport = outbound_provider_transport(KRFOREST_CALL_TARGET)
    client = krforest.ForestClient(
        api_key=secret.get_secret_value(), http_transport=provider_transport
    )
    try:
        # SHP 다운로드 1회가 provider 안에서 popup 페이지 + 본문 파일 >=2건을
        # 받는다. 그 배수는 provider 내부라 여기서는 1로 센다 - 이름이 `_min`인
        # 이유이고, 위 arboretums와 같은 형태다.
        note_upstream_request()
        records = await client.travel.forest_trail_file_features()
        for record in records:
            yield record
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


async def fetch_krforest_dulle_trails(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """산림청 둘레길 SHP route feature를 `ForestSpatialFeature`로 stream한다."""

    secret = settings.data_go_kr_service_key
    if secret is None:
        raise ProviderCredentialMissing(
            "krforest dulle trails live fetch에는 "
            "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY (source DATA_GO_KR_SERVICE_KEY)가 "
            "필요하다."
        )
    krforest = cast(Any, importlib.import_module("krforest"))
    provider_transport = outbound_provider_transport(KRFOREST_CALL_TARGET)
    client = krforest.ForestClient(
        api_key=secret.get_secret_value(), http_transport=provider_transport
    )
    try:
        # SHP 다운로드 1회가 provider 안에서 popup 페이지 + 본문 파일 >=2건을
        # 받는다. 그 배수는 provider 내부라 여기서는 1로 센다 - 이름이 `_min`인
        # 이유이고, 위 arboretums와 같은 형태다.
        note_upstream_request()
        records = await client.travel.dulle_trail_features()
        for record in records:
            yield record
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


async def fetch_krforest_landslide_forecast_issues(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """산사태 예보발령·해제 typed row를 페이지 단위로 stream한다(C05D)."""

    secret = settings.data_go_kr_service_key
    if secret is None:
        raise ProviderCredentialMissing(
            "krforest landslide forecast live fetch에는 "
            "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY (source DATA_GO_KR_SERVICE_KEY)가 "
            "필요하다."
        )
    krforest = cast(Any, importlib.import_module("krforest"))
    provider_transport = outbound_provider_transport(KRFOREST_CALL_TARGET)
    client = krforest.ForestClient(
        api_key=secret.get_secret_value(), http_transport=provider_transport
    )
    try:
        async for record in _iter_krforest_records(
            client.safety.landslide_forecast_issues,
            label="krforest safety.landslide_forecast_issues",
            budget=provider_call_retry_budget(settings, expected_calls=_KRFOREST_MAX_PAGES),
        ):
            yield record
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


async def fetch_standard_museums(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """전국박물관미술관정보표준데이터(15017323) 공개 파일을 서비스키 없이 stream한다.

    Open API(``tn_pubr_public_museum_artgr_info_api``)는 운영 키가 403
    (``SERVICE_KEY_IS_NOT_REGISTERED_ERROR``, 2026-11-10)이다. 파일 행은 같은
    ``PublicMuseumArtGallery`` 모델이다. 파일 행은 ``INSTT_CODE``(제공 기관 코드)를 싣지만 변환은
    그것을 키로 쓰지 않으므로 자연키는 Open API 때와 같은 ``이름::도로명``이다(2026-11-10 실측
    1,070행, 파일 키 전부가 prod에 있다).
    """
    # 키가 필요 없다 — settings는 재시도 예산(비율·하한)에만 쓴다.
    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(http_transport=provider_transport)
    try:
        records = await _read_datagokr_standard_file(
            settings, client.museum_art, label="datagokr museum_art file"
        )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    for record in _in_canonical_order(records):
        yield record


async def fetch_standard_tourist_attractions(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """전국관광지정보표준데이터(15021141) 공개 파일을 서비스키 없이 stream한다.

    Open API(``tn_pubr_public_trrsrt_api``)는 2026-11-10 운영 키로 아직 ``00``이지만 같은 키가
    다른 표준데이터 오퍼레이션에서 403이 됐다 — 키 상태에 묶이지 않게 공개 파일로 옮긴다.
    자연키는 Open API 때와 같은 ``이름::도로명``이다(실측 897행, 파일 키 전부가 prod에 있다 —
    파일이 싣는 ``INSTT_CODE``는 기관 코드라 키로 쓰지 않는다).
    """
    # 키가 필요 없다 — settings는 재시도 예산(비율·하한)에만 쓴다.
    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(http_transport=provider_transport)
    try:
        records = await _read_datagokr_standard_file(
            settings, client.tourist_attraction, label="datagokr tourist_attraction file"
        )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    for record in _in_canonical_order(records):
        yield record


class StandardFileSnapshotIncomplete(RuntimeError):
    """공개 파일 snapshot이 선언 건수와 다르다 — 은퇴 적재 전에 멈춘다."""



async def _iter_datagokr_standard_file(service: Any, *, label: str) -> AsyncIterator[Any]:
    """표준데이터 **포털 공개 파일**(서비스키 불필요)을 페이지마다 세며 소진한다.

    provider ``iter_file_pages``가 선언 건수 0·5만 건 상한·짧은 페이지·기형 행·전후
    메타데이터 변경을 거부한다. 여기서는 받은 행 수가 선언 ``total_count``와 같은지 한 번 더
    본다 — 전통시장·특화거리는 snapshot에 없는 행을 **은퇴**시키므로 짧은 snapshot을 성공으로
    넘기면 실제 장소가 내려간다(적대 리뷰 A HIGH, #1461). 주차장은 은퇴하지 않지만
    snapshot을 authoritative 완료로 봉인하므로 짧은 snapshot을 완료로 기록하지 않는다.
    요청 수는 페이지마다 센다(헤더 2회 포함 — 페이지 수 + 2).
    """
    seen = 0
    declared = 0
    note_upstream_request()  # 순회 전 header(columList.json)
    async for page in service.iter_file_pages():
        note_upstream_request()
        declared = int(page.total_count)
        for item in page.items:
            seen += 1
            yield item
    note_upstream_request()  # 순회 후 header 재확인
    if seen != declared or seen == 0:
        raise StandardFileSnapshotIncomplete(
            f"{label}: 선언 {declared}건 중 {seen}건을 받았다 — "
            "부분 snapshot을 완료로 적재하지 않는다."
        )


async def _collect_datagokr_standard_file(service: Any, *, label: str) -> list[Any]:
    """공개 파일 하나를 끝까지 받아 리스트로 — 시도마다 페이지·header를 센다."""

    return [record async for record in _iter_datagokr_standard_file(service, label=label)]


#: 표준데이터 공개 파일 하나를 받는 호출 수(헤더 2 + 페이지). 가장 큰 주차장 18,994행이 1,000행
#: 페이지로 19장이다 — 예산 비례 계산의 근거일 뿐 상한이 아니다(상한은 provider의 5만 건).
_DATAGOKR_STANDARD_FILE_EXPECTED_CALLS: Final = 21


async def _read_datagokr_standard_file(
    settings: KorTravelMapSettings, service: Any, *, label: str
) -> list[Any]:
    """공개 파일 snapshot 하나를 **통째로** 받는다 — 일시 오류면 파일 단위로 다시 받는다.

    provider ``iter_file_pages``는 페이지를 provider 안에서 돌고 앞뒤 메타데이터가 같은지까지
    본다. 그 순회를 중간부터 이어 받을 수단이 없으므로 재시도 단위는 파일 하나다(수십 호출).
    한 페이지의 5xx가 asset step 전체를 60초 뒤 처음부터 다시 돌게 하던 것을, 이 파일만 다시
    받는 것으로 줄인다. 선언 건수 불일치(:class:`StandardFileSnapshotIncomplete`)는 일시 오류가
    아니므로 재시도하지 않는다.
    """

    return await provider_call_with_retry(
        partial(_collect_datagokr_standard_file, service, label=label),
        label=label,
        budget=provider_call_retry_budget(
            settings, expected_calls=_DATAGOKR_STANDARD_FILE_EXPECTED_CALLS
        ),
    )


async def fetch_standard_special_streets(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """전국지역특화거리표준데이터(15017322) 공개 파일을 서비스키 없이 stream한다.

    Open API(``tn_pubr_public_area_spcliz_stret_api``)는 운영 키가 활용신청되지 않아 403이었고
    prod 0행이었다. 포털 공개 파일은 키를 받지 않는다(2026-11-09 실측 274행).
    """
    # 키가 필요 없다 — settings는 재시도 예산(비율·하한)에만 쓴다.
    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(http_transport=provider_transport)
    try:
        records = await _read_datagokr_standard_file(
            settings, client.special_street, label="datagokr special_street file"
        )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    for record in records:
        yield record


async def fetch_standard_traditional_markets(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """전국전통시장표준데이터(15012894) 공개 파일을 서비스키 없이 stream한다.

    Open API는 운영 키가 활용신청되지 않아 403이다. 포털 공개 파일은 키를 받지 않는다
    (2026-11-09 실측 1,393행).
    """
    # 키가 필요 없다 — settings는 재시도 예산(비율·하한)에만 쓴다.
    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(http_transport=provider_transport)
    try:
        records = await _read_datagokr_standard_file(
            settings, client.traditional_market, label="datagokr traditional_market file"
        )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    for record in records:
        yield record


async def fetch_standard_city_parks(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """전국도시공원정보표준데이터(15012890) 공개 파일을 서비스키 없이 stream한다(ADR-132).

    Open API(``tn_pubr_public_cty_park_info_api``)는 운영 키가 활용신청되지 않았다 — 포털 공개
    파일은 키를 받지 않는다(2026-11-29 실측 18,376행, 2페이지). 행 선택(제외 공원구분·시험 행·같은
    키 중복)은 변환(:func:`~kortravelmap.providers.standard_data.select_city_park_rows`)이 snapshot
    전체를 보고 한다 — asset이 전량을 한 번에 넘긴다. 순서는 원문 정렬로 고정한다.
    """
    # 키가 필요 없다 — settings는 재시도 예산(비율·하한)에만 쓴다.
    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(http_transport=provider_transport)
    try:
        records = await _read_datagokr_standard_file(
            settings, client.city_park, label="datagokr city_park file"
        )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    for record in _in_canonical_order(records):
        yield record


async def fetch_standard_rural_experience_villages(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """전국농어촌체험휴양마을표준데이터(15013113) 공개 파일을 서비스키 없이 stream한다(ADR-132).

    Open API(``tn_pubr_public_frhl_exprn_vilage_api``)는 운영 키가 활용신청되지 않았다 — 포털
    공개 파일은 키를 받지 않는다(2026-11-29 실측 1,261행). 순서는 원문 정렬로 고정한다.

    **대표자명(``RPRSNTV_NM``, 개인 이름)은 여기서 지운다** — 모델 필드와 원문 ``raw`` 둘 다.
    변환은 그 필드를 읽지 않고 raw에도 싣지 않지만, 이 경계 뒤(정렬 지문·로그·replay·디버그
    덤프)로 개인정보가 흘러가지 않게 받은 자리에서 끊는다(ADR-132 리뷰 반영).
    """
    # 키가 필요 없다 — settings는 재시도 예산(비율·하한)에만 쓴다.
    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(http_transport=provider_transport)
    try:
        records = await _read_datagokr_standard_file(
            settings,
            client.rural_experience_village,
            label="datagokr rural_experience_village file",
        )
        from kortravelmap.providers.travel_content import village_sources

        rural = [x.raw async for x in client.file_data.iter_file_all("datagokr_rural_villages")]
        best = [x.raw async for x in client.file_data.iter_file_all("datagokr_eutteum_villages")]
        records = village_sources(records, rural, best)
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    for record in _in_canonical_order([without_representative_name(r) for r in records]):
        yield record


_REPRESENTATIVE_NAME_FIELD: Final = "rprsntv_nm"
_REPRESENTATIVE_NAME_RAW_KEYS: Final = frozenset({"RPRSNTV_NM", "rprsntvNm", "rprsntv_nm"})


def without_representative_name(record: Any) -> Any:
    """체험마을 record에서 대표자명(개인 이름)을 지운 사본 — 모델 필드는 ``None``, ``raw``는
    키째 뺀다.

    provider 모델(pydantic)은 ``model_copy``로, dataclass(시험 대역)는 ``dataclasses.replace``로
    만든다. 지울 것이 없으면 받은 객체를 그대로 돌려준다.
    """
    raw = getattr(record, "raw", None)
    has_field = getattr(record, _REPRESENTATIVE_NAME_FIELD, None) is not None
    has_raw = isinstance(raw, Mapping) and bool(_REPRESENTATIVE_NAME_RAW_KEYS & set(raw))
    if not (has_field or has_raw):
        return record
    update: dict[str, Any] = {}
    if has_field:
        update[_REPRESENTATIVE_NAME_FIELD] = None
    if has_raw:
        source = cast(Mapping[str, Any], raw)
        update["raw"] = {
            key: value for key, value in source.items() if key not in _REPRESENTATIVE_NAME_RAW_KEYS
        }
    copy = getattr(record, "model_copy", None)
    if callable(copy):
        return copy(update=update)
    return dataclasses.replace(record, **update)


#: 서울 책방 전량 순회의 선언 총계 상한. 2026-09-19 실측 총계(`list_total_count`)
#: 606건의 30배가 넘는다 — 무한 순회·비정상 총계 차단용이지 수집량 조절 손잡이가
#: 아니다. 총계가 이 값을 넘으면 ``seoulgokr.SeoulBookstoreSnapshotError``로 실패한다.
_SEOUL_BOOKSTORE_DECLARED_ROWS: Final = 606
_SEOUL_BOOKSTORE_MAX_ITEMS: Final = 20_000

#: 한 요청의 행 수(포털 상한 1000, 넘기면 ``ERROR-336``). 재시도 예산 비례 기준인
#: 예상 호출 수를 여기서 유도한다.
_SEOUL_OPEN_DATA_PAGE_SIZE: Final = 1_000
_SEOUL_BOOKSTORE_EXPECTED_CALLS: Final = _SEOUL_BOOKSTORE_MAX_ITEMS // _SEOUL_OPEN_DATA_PAGE_SIZE

#: 공용 client의 요청 timeout(초). 라이브러리 기본 10초는 1000행 페이지에 빠듯하다.
_SEOUL_OPEN_DATA_TIMEOUT_SECONDS: Final = 60.0


class SeoulBookstoreSnapshotEmpty(RuntimeError):
    """서울 책방 전량 순회가 0건으로 끝났다 — 정상 종료가 아니라 수집 실패다.

    이 fetcher가 흘리는 행은 ``authoritative_snapshot_complete=True``로 봉인된다.
    조용한 0건은 그 dataset의 sync cursor를 전진시켜 수집 실패를 신선한 성공으로
    위장한다. 저장소 공통 페이지네이터의 ``first_page_end_of_pages_is_failure``와
    같은 규칙이다. 첫 요청이 ``INFO-200``(데이터 없음)이어도 여기로 온다 — 전량이
    사라졌거나 서비스명이 바뀐 것이다.
    """


async def fetch_seoul_open_data_bookstores(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """서울 책방(OA-21062) row를 ``python-seoulgokr-api`` public client로 받는다.

    종전 원천인 data.go.kr odcloud 자동변환 API는 2026-09-18 기준
    **404 ``등록되지 않은 서비스 입니다``**로 사라졌다. 원천을 서울 열린데이터광장
    ``TbSlibBookstoreInfo``로 옮겼고, 그 호출·파싱은 라이브러리가 소유한다(ADR-006 —
    adapter 없이 client 직접 사용). 라이브러리가 지는 것:

    - HTTP 200 안의 오류 코드(``ERROR-*``·``json`` 요청에 XML로 오는 인증 실패
      ``INFO-100``) → ``SeoulUpstreamError``. 조용한 0건이 되지 않는다.
    - 열 누락(schema drift) → ``SeoulBookstoreSchemaError``. ``None``으로 채우지 않는다.
    - 받은 행 수로 페이지 전진, 첫 페이지 ``list_total_count``와 대조(총계 변경·조기
      종료·초과·상한 초과) → ``SeoulBookstoreSnapshotError``.
    - 인증키는 URL **경로**에 실린다. 예외·provenance의 URL은 라이브러리가 지운다.

    Map이 지는 것은 빈 스냅샷 거절(:class:`SeoulBookstoreSnapshotEmpty`)과 호출 경계
    재시도다. 재시도 단위는 전량 순회 하나다 — 라이브러리 순회를 중간부터 이어 받을
    수단이 없고, 전량이 1페이지(606건)라 다시 받아도 싸다.

    행은 라이브러리가 보존한 **원천 행 그대로**(``SeoulBookstore.raw``)를 흘린다.
    자연키(``STORE_SEQ_NO``)·주소·좌표 해석은 종전대로
    :mod:`kortravelmap.providers.datagokr_file_data` dialect가 한다 — feature 신원이
    바뀌지 않는다.
    """
    secret = settings.seoul_open_data_api_key
    if secret is None:
        raise ProviderCredentialMissing(
            "서울 책방 live fetch에는 KOR_TRAVEL_MAP_SEOUL_OPEN_DATA_API_KEY "
            "(source SEOUL_OPEN_DATA_API_KEY)가 필요하다. data.go.kr 키와 **다른 "
            "포털의 키**라 DATA_GO_KR_SERVICE_KEY로는 호출되지 않는다."
        )
    seoulgokr = cast(Any, importlib.import_module("seoulgokr"))
    # 키를 config에 명시로 넘긴다 — 라이브러리 ``from_env``는 data.go.kr 키 별칭까지
    # fallback으로 읽는데, 그 키를 평문 http 경로에 싣지 않기 위해서다.
    # **https가 없다** — 8088 포트는 TLS를 받지 않는다(2026-09-19 실측: curl 35 SSL
    # connect error). 그래서 라이브러리 기본 차단을 여기서 명시로 푼다. 키가 평문으로
    # 나가므로 이 키는 읽기 전용 공개데이터 전용으로만 쓴다.
    config = seoulgokr.SeoulOpenDataConfig(
        api_key=secret,
        allow_insecure_http=True,
        timeout_seconds=_SEOUL_OPEN_DATA_TIMEOUT_SECONDS,
        # 재시도 층을 곱하지 않는다 — lib 내부 1회 x Map 경계 2회 = 경계당 HTTP 4시도
        # (다른 provider client와 같은 규약, `upstream_retry.PROVIDER_CLIENT_INNER_RETRIES`).
        max_retries=upstream_retry.PROVIDER_CLIENT_INNER_RETRIES,
    )
    rows = await provider_call_with_retry(
        partial(_collect_seoul_bookstores, seoulgokr, config),
        # label에 경로를 넣지 않는다 — 인증키가 경로에 있다.
        label="서울 책방 전량(OA-21062)",
        budget=provider_call_retry_budget(
            settings, expected_calls=_SEOUL_BOOKSTORE_EXPECTED_CALLS
        ),
    )
    if not rows:
        raise SeoulBookstoreSnapshotEmpty(
            "서울 책방 전량 순회가 0건이다 — 정상 응답 코드라도 전량이 비었다면 수집 "
            "실패로 본다(빈 스냅샷을 권위로 봉인하면 수집 실패가 신선한 성공으로 보인다)."
        )
    for row in rows:
        yield row


async def _note_seoul_open_data_request(_request: httpx.Request) -> None:
    """httpx request hook — 실제로 나간 시도 하나를 센다."""

    note_upstream_request()


async def _collect_seoul_bookstores(seoulgokr: Any, config: Any) -> list[dict[str, Any]]:
    """전량 순회 한 번 — 완주해야만 행을 돌려준다(중간 실패면 아무것도 흘리지 않는다).

    요청 수는 httpx request hook(:func:`_note_seoul_open_data_request`)이 센다. 라이브러리
    안의 재시도와 실패한 시도까지 실제로 나간 요청 하나하나가 잡힌다(페이지 수로 세면
    재시도와 실패가 빠진다).
    """

    rows: list[dict[str, Any]] = []
    async with (
        # 서울은 인증키를 URL 경로에 싣는다. 요청 수 훅만 사용한다.
        httpx.AsyncClient(
            timeout=_SEOUL_OPEN_DATA_TIMEOUT_SECONDS,
            headers={"User-Agent": config.user_agent},
            event_hooks={"request": [_note_seoul_open_data_request]},
        ) as http_client,
        seoulgokr.SeoulOpenDataClient(config=config, http_client=http_client) as client,
    ):
        async for page in client.iter_bookstore_pages(
            page_size=_SEOUL_OPEN_DATA_PAGE_SIZE, max_items=_SEOUL_BOOKSTORE_MAX_ITEMS
        ):
            rows.extend(dict(item.raw) for item in page.items)
    return rows


#: odcloud를 떠난 dataset → 대체 원천 fetcher.
#:
#: dataset_key와 provider 이름(`python-datagokr-api`)은 **레지스트리 신원**이라
#: 바꾸지 않는다 — provider_dataset row, operation key
#: (`feature_place_datagokr_seoul_bookstores_job`), 봉인된 300 카탈로그가 전부 그
#: 이름을 쥐고 있다. 바뀐 것은 원천뿐이고, 그 사실을 이 표가 한 줄로 말한다.
_FILE_DATA_SOURCE_OVERRIDES: Final[
    dict[str, Callable[[KorTravelMapSettings], AsyncIterator[Any]]]
] = {"datagokr_seoul_bookstores": fetch_seoul_open_data_bookstores}


async def fetch_datagokr_file_data_records(
    settings: KorTravelMapSettings,
    *,
    dataset_key: str,
) -> AsyncIterator[Any]:
    """data.go.kr fileData 자동변환 API raw row를 datagokr public client로 stream한다.

    원천이 사라진 dataset은 ``_FILE_DATA_SOURCE_OVERRIDES``가 다른 fetcher로
    보낸다. 분기를 여기 두는 이유는 호출자가 둘(Dagster resource와 feature-update
    worker)이라 한쪽에만 넣으면 경로마다 원천이 달라지기 때문이다.
    """
    override = _FILE_DATA_SOURCE_OVERRIDES.get(dataset_key)
    if override is not None:
        async for row in override(settings):
            yield row
        return

    secret = settings.data_go_kr_service_key
    if secret is None:
        raise ProviderCredentialMissing(
            "data.go.kr fileData live fetch에는 "
            "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY (source DATA_GO_KR_SERVICE_KEY)가 "
            "필요하다."
        )
    api_key = secret.get_secret_value()

    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(api_key=api_key, http_transport=provider_transport)
    try:
        # `iter_all`은 provider 안에서 페이지를 돌아 이 층이 셀 수 없다.
        # `iter_pages`는 public이고 `iter_all`이 그것을 그대로 감싼 것뿐이라
        # (provider 소스 확인) 바꿔도 같은 record를 같은 순서로 낸다 - 다만
        # 페이지마다 요청 1건을 셀 수 있다.
        #
        # 여기만 요청 **뒤**에 센다(generator가 페이지를 받아 yield한 뒤 본문이
        # 돈다). 마지막 페이지가 실패하면 그 1건이 빠지지만, 분자는 하한이므로
        # 그 방향은 안전하다 - 반대로 앞에서 세면 나가지 않은 요청을 셀 수 있다.
        async for page in client.file_data.iter_pages(dataset_key):
            note_upstream_request()
            for item in page.items:
                yield item
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


_MCST_SAFE_ERROR_CODES = frozenset({
    "FILE_APPROVAL_REDIRECT", "SESSION_REDIRECT_UNSUPPORTED", "SESSION_POST_UNSUPPORTED",
    "FILE_METADATA_INVALID", "DOWNLOAD_CHECK_FAILED", "CAPTCHA_REQUIRED",
    "FILE_NOT_FOUND", "CSV_SCHEMA_MISMATCH", "CSV_INVALID_CONTENT",
    "AMBIGUOUS_CSV",
    # python-mcst-api `5eda5d5`: CSV 열 alias가 통째로 사라짐(`McstSchemaDriftError`).
    "SCHEMA_DRIFT",
})


async def fetch_mcst_culture_records(
    settings: KorTravelMapSettings,
    *,
    slugs: Iterable[str] | None = None,
) -> AsyncIterator[Any]:
    """MCST 파일데이터 등록 dataset CSV row를 mcst public client로 stream한다 (#395).

    파일 다운로드는 **keyless** — ``FileDataClient()``가 카탈로그의 다운로드
    페이지를 스크레이핑해 최신 CSV를 받는다(provider #6/#7, krheritage items /
    knps file dataset과 동일하게 credential guard 없음). ``MCST_FILE_DATASETS``에
    등록된 slug 또는 worker가 명시한 slug를 순회하며 ``client.iter_csv(slug)``의 raw row(dict)를
    ``(slug, row)`` 튜플로 lazily yield한다 — asset이 slug별로 분리
    ``_load``한다(dataset_key 단위 sync state 유지). dataset당
    ``settings.mcst_max_items_per_dataset`` 상한(이상 응답 방어). async
    generator, ``finally``에서 ``await client.aclose()``.
    """
    # slug 메타표는 krtour(본 repo) — 변환과 fetch가 같은 표를 본다.
    from kortravelmap.providers.mcst import (
        MCST_FILE_DATASETS,
        McstSlugAttempt,
        McstSlugFailure,
    )

    selected_slugs = tuple(MCST_FILE_DATASETS) if slugs is None else tuple(slugs)
    unknown = sorted(set(selected_slugs) - set(MCST_FILE_DATASETS))
    if unknown:
        raise KeyError(f"MCST 메타표에 없는 slug: {unknown!r}")
    mcst = cast(Any, importlib.import_module("mcst"))
    provider_transport = outbound_provider_transport(MCST_CALL_TARGET)
    client = mcst.FileDataClient(http_transport=provider_transport)
    max_items = settings.mcst_max_items_per_dataset
    budget = provider_call_retry_budget(settings, expected_calls=len(selected_slugs))
    try:
        for slug in selected_slugs:
            # **시도했다**는 사실을 먼저 알린다 — asset이 이 집합만 적재한다.
            # worker 경로는 slug 하나로 좁혀 부르므로, 이것이 없으면 나머지
            # 12개가 시도한 적도 없이 빈 적재와 sync-success를 받는다.
            yield McstSlugAttempt(slug=slug)

            async def _read_slug(slug: str = slug) -> list[Any]:
                # CSV를 다 받은 뒤에 내보낸다 — 중간에 끊긴 다운로드를 다시 받을 때 앞
                # 행이 두 번 나가지 않게 한다. asset은 어차피 행을 리스트로 모은다
                # (`_record_list`)라 기억 비용은 같다.
                rows: list[Any] = []
                async for row in client.iter_csv(slug):
                    rows.append(row)
                    if len(rows) >= max_items:
                        break
                return rows

            # slug 하나 = 카탈로그 스크레이핑 + CSV 다운로드. lib 안에서 몇 건이
            # 나가는지는 이 층에서 볼 수 없어 시도마다 **1로 센다** — 하한이다. 첫 시도는
            # 여기서, 재시도는 `count_retries`가 센다.
            note_upstream_request()
            try:
                rows = await provider_call_with_retry(
                    _read_slug,
                    label=f"mcst iter_csv {slug}",
                    budget=budget,
                    count_retries=True,
                )
            except Exception as exc:  # noqa: BLE001 — 아래에서 다시 가른다
                # **한 slug의 상류 변화가 13개를 전멸시키지 않게 한다.**
                # 이 stream을 리스트로 걷는 쪽(`_record_list`)은 예외를 그대로
                # 통과시키므로, 여기서 raise하면 앞서 수집해 둔 slug의 행까지
                # 함께 버려지고 뒤의 slug는 수집조차 되지 않는다(2026-09-18
                # prod: 아동서점 원천 이동 하나로 13개 dataset 전멸).
                #
                # **쿼터 소진은 예외다.** 그것은 slug가 아니라 run 전체의
                # 자원이 바닥난 것이라, 남은 slug를 계속 부르면 요청만 더 쓴다.
                # 그대로 올려보내 terminal 처리 경로를 타게 한다.
                if quota_exhaustion_cause(exc) is not None:
                    raise
                # 조용한 skip이 아니다 — asset이 이 표식을 보고 그 dataset의
                # 적재를 건너뛴 뒤 run을 실패로 끝낸다.
                #
                # **재시도 가능 여부는 여기서 판정한다.** 예외 타입을 아는 자리가
                # 여기뿐이다. 원천 이동·스키마 변경은 같은 run 안에서 나아지지
                # 않지만 연결 끊김·타임아웃은 다음 시도에 지나갈 수 있다 — 이
                # 구분이 없으면 asset이 전자의 이유로 붙인 `allow_retries=False`를
                # 일시적 네트워크 실패에도 그대로 적용한다(적대 리뷰 지적).
                yield McstSlugFailure(
                    slug=slug,
                    reason=(
                        str(getattr(exc, "result_code", None))
                        if getattr(exc, "result_code", None) in _MCST_SAFE_ERROR_CODES
                        else type(exc).__name__
                    ),
                    # 호출 단위 재시도와 같은 판정을 쓴다 — 5xx를 다 쓰고 실패한 slug가 여기서
                    # 결정적(allow_retries=False)으로 바뀌면 두 층이 서로 다른 말을 한다.
                    retryable=is_transient_upstream_failure(exc),
                )
                continue
            for row in rows:
                yield (slug, row)
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


#: provider fetcher 하나(dataset 하나의 순회)가 재시도에 쓸 수 있는 시간 상한 — 실패한 시도의
#: 소요와 backoff 대기의 합. 15분이면 provider 경계 backoff(15·30초)로 수십 번은 다시 부르고,
#: lib 안의 재시도가 긴 실패(krheritage 최악 약 165초)도 대여섯 번은 견딘다. 그보다 오래
#: 흔들리는 상류는 step 재시도(60·120·240초 뒤)와 다음 schedule에 맡긴다(적대 리뷰 2026-11-24).
PROVIDER_FETCH_RETRY_MAX_SECONDS: Final[float] = 900.0


def _provider_retry_budget(
    settings: KorTravelMapSettings,
    *,
    expected_calls: int,
) -> upstream_retry.RetryBudget:
    """settings의 비율·하한으로 재시도 예산을 만든다(H45 후속). 시간 상한도 건다."""

    budget = upstream_retry.RetryBudget.proportional(
        expected_calls,
        percent=settings.provider_upstream_retry_budget_percent,
        minimum=settings.provider_upstream_retry_budget_minimum,
    )
    budget.max_seconds = PROVIDER_FETCH_RETRY_MAX_SECONDS
    return budget


class KhoaBeachSnapshotIncomplete(RuntimeError):
    """해양수산부 해수욕장 목록이 완전하지 않다 — 부재 은퇴 적재 전에 멈춘다(T-MOF-BEACH-129 후속).

    시도 하나라도 행을 받았는데 ``totalCount`` 선언이 없거나, 받은 행이 선언보다 적으면 그 시도의
    목록이 잘렸을 수 있다. 그 snapshot으로 은퇴하면 잘린 해수욕장이 내려간다.
    """


async def fetch_khoa_beaches(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """해양수산부 해수욕장정보 record를 khoa public client로 stream한다.

    ``settings.data_go_kr_service_key``로 ``KhoaClient(api_key=...)``를 열고
    시도별(``OCEANS_BEACH_INFO_DEFAULT_SIDO_NAMES``) ``aoceans_beach_info(sido,
    page_no=N)``을 페이지네이션하며 record(``OceanBeachInfo``, krtour
    ``OceanBeachInfoItem`` Protocol 충족)를 yield한다.

    **async generator다.** khoa 6.x(``3314f68``, provider PR#13)가 라이브러리를
    asyncio 전용으로 바꾸면서 ``oceans_beach_info()``·``close()``를 포함한 sync
    진입점을 전부 없앴다. 남은 ``KhoaClient.__getattr__``는 모르는 이름을
    ``AttributeError``로 바꿔 던지므로 옛 호출은 **첫 페이지에서 즉사**한다.

    **완전성(부재 은퇴의 전제).** 적재가 목록에 없는 해수욕장을 은퇴시키므로 시도마다 받은 행 수를
    raw ``totalCount`` 선언과 맞춘다. 행을 받았는데 선언이 없거나, 받은 행이 선언보다 적으면
    :class:`KhoaBeachSnapshotIncomplete`다(공용 페이지네이터는 경고만 낸다). 행도 선언도 없는 시도는
    경고만 한다 — 시도가 통째로 빠지는 일은 적재의 시도 묶음 가드가 직전 활성과 비교해 잡는다.

    부수 이득이 하나 있다. 핀 상태의 sync 진입점은 내부적으로 ``run_async()``를
    거쳐 호출마다 ``ThreadPoolExecutor`` + 새 ``asyncio.run()``을 띄우면서도
    rate limiter와 httpx 세션은 인스턴스 1회 생성분을 공유했다 — loop-bound 객체를
    throwaway 루프들 사이에서 교차 사용하는 구조였다. async 전환이 그것을 없앤다.
    """
    secret = settings.data_go_kr_service_key
    if secret is None:
        raise ProviderCredentialMissing(
            "khoa beaches live fetch에는 "
            "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY (source DATA_GO_KR_SERVICE_KEY)가 "
            "필요하다."
        )
    api_key = secret.get_secret_value()

    khoa = cast(Any, importlib.import_module("khoa"))
    provider_transport = outbound_provider_transport(KHOA_CALL_TARGET)
    client = khoa.KhoaClient(
        api_key=api_key,
        timeout=settings.provider_http_timeout_seconds,
        retries=upstream_retry.PROVIDER_CLIENT_INNER_RETRIES,
        http_transport=provider_transport,
    )
    sido_names = tuple(khoa.OCEANS_BEACH_INFO_DEFAULT_SIDO_NAMES)
    budget = provider_call_retry_budget(settings, expected_calls=len(sido_names))
    num_of_rows = 100
    try:
        for sido in sido_names:
            declared: list[int] = []
            received = 0

            async def _declared_page(
                page_no: int, sido: str = sido, declared: list[int] = declared
            ) -> ProviderPage:
                page = await _page(page_no, sido)
                if page.total_count is not None:
                    declared.append(page.total_count)
                return page

            def _page(page_no: int, sido: str = sido) -> Awaitable[ProviderPage]:
                # `retry_upstream_awaitable`(`provider_call_with_retry`)이 이 콜러블을
                # **await**한다.
                # 동기 판(`retry_upstream_async`)에 넘기면 코루틴 객체가 그대로
                # 반환돼 재시도가 예외를 한 번도 보지 못한다.
                return provider_call_with_retry(
                    partial(
                        _khoa_beach_page,
                        client,
                        sido,
                        page_no=page_no,
                        num_of_rows=num_of_rows,
                    ),
                    label=f"khoa oceans_beach_info {sido} p{page_no}",
                    budget=budget,
                    count_retries=True,
                )

            async for record in aiter_paginated_items(
                _declared_page,
                num_of_rows=num_of_rows,
                label=f"khoa oceans_beach_info {sido}",
                absolute_max_pages=_KHOA_BEACH_MAX_PAGES,
                warn=_LOGGER.warning,
            ):
                received += 1
                yield record
            _ensure_khoa_sido_complete(sido, declared=declared, received=received)
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


def _ensure_khoa_sido_complete(sido: str, *, declared: Sequence[int], received: int) -> None:
    """시도 하나의 순회가 선언 건수만큼 받았는지 — 아니면 :class:`KhoaBeachSnapshotIncomplete`."""
    if not declared:
        if received:
            raise KhoaBeachSnapshotIncomplete(
                f"khoa oceans_beach_info {sido}: {received}행을 받았지만 totalCount 선언이 없다 — "
                "완전성을 말할 수 없어 부재 은퇴 적재를 멈춘다."
            )
        _LOGGER.warning(
            "khoa oceans_beach_info %s: 행도 totalCount 선언도 없다(시도 묶음 가드가 본다).", sido
        )
        return
    if len(set(declared)) > 1:
        raise KhoaBeachSnapshotIncomplete(
            f"khoa oceans_beach_info {sido}: 페이지마다 totalCount가 다르다 "
            f"{sorted(set(declared))} — 순회 중 목록이 바뀌었다."
        )
    if received < declared[0]:
        raise KhoaBeachSnapshotIncomplete(
            f"khoa oceans_beach_info {sido}: 선언 {declared[0]}건 중 {received}건만 받았다 — "
            "목록이 잘렸을 수 있어 부재 은퇴 적재를 멈춘다."
        )


async def _khoa_beach_page(
    client: Any,
    sido: str,
    *,
    page_no: int,
    num_of_rows: int,
) -> ProviderPage:
    """KHOA 해수욕장 한 페이지를 재시도 경계 안에서 완전히 소진한다.

    ``page.total_count``를 쓰지 않고 **raw body의 ``totalCount``를 직접 읽는다.**
    provider가 ``total_count=parsed if parsed is not None else len(rows)``로
    대체하기 때문이다(``khoa/client.py``). 만재 100행 페이지에서 upstream이
    ``totalCount``를 빠뜨리면 대체값이 100이 되고, 그것을 권위로 믿으면
    ``seen >= declared``가 참이라 **첫 페이지에서 종료**한다 — 종전 짧은 페이지
    휴리스틱보다도 나쁘다(적대 리뷰 실증). raw에 없으면 없는 것으로 둔다.
    """

    page = await client.aoceans_beach_info(
        sido,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )
    raw = getattr(page, "raw", None)
    declared = raw.get("totalCount") if isinstance(raw, dict) else None
    try:
        total_count = int(declared) if declared is not None else None
    except (TypeError, ValueError):
        total_count = None
    return ProviderPage(
        items=list(page.items),
        total_count=total_count,
        # **정지 조건을 하나 더 준다.** `pageNo`를 무시하는 upstream은 같은 페이지를
        # 영원히 돌려주는데, `total_count`만 보는 순회는 `seen`이 늘어나므로 그것을
        # 정상 진행으로 읽는다. raw 응답을 지문으로 주면 반복을 알아챈다
        # (`provider_pagination` §stall). visitkorea가 쓰는 것과 같은 자리다.
        fingerprint=raw if isinstance(raw, dict) else None,
    )


#: khoa 해수욕장 순회의 **절대** 페이지 상한. 100행 × 30 = 3,000건이고 전국 해수욕장은
#: 수백 개 규모다(시도 하나에 3,000이면 크게 넘는다). 이 오퍼레이션의 실측 일일 한도는
#: 10,000이고 시도 17개를 도므로, 상한이 없으면 선언 총건수 하나가 틀리는 것만으로
#: 하루치를 넘길 수 있다. 넘으면 조용히 자르지 않고 ``ProviderPaginationOverrun``으로
#: 실패한다 — 그때 숫자를 의도적으로 올려라.
_KHOA_BEACH_MAX_PAGES: Final = 30


async def fetch_standard_parking_lots(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """전국주차장정보표준데이터(15012896) 공개 파일을 서비스키 없이 stream한다.

    Open API(``tn_pubr_prkplce_info_api``)는 운영 키가 활용신청되지 않아 403
    (``SERVICE_KEY_IS_NOT_REGISTERED_ERROR``)이다 — 마지막 성공 2026-11-03. 포털 공개
    파일은 키를 받지 않는다(2026-11-10 실측 18,994행). 행은 같은 ``PublicParkingLot``
    모델이고 자연키 ``prkplce_no``도 같은 값이라 feature identity가 바뀌지 않는다(prod
    17,986 entity 중 17,875가 파일에 있다).
    """
    # 키가 필요 없다 — settings는 재시도 예산(비율·하한)에만 쓴다.
    datagokr = cast(Any, importlib.import_module("datagokr"))
    provider_transport = outbound_provider_transport(DATAGOKR_CALL_TARGET)
    client = datagokr.DataGoKrClient(http_transport=provider_transport)
    try:
        records = await _read_datagokr_standard_file(
            settings, client.parking, label="datagokr parking file"
        )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    for record in _one_row_per_parking_number(records):
        yield record


def _canonical_raw(record: Any) -> str:
    """원문(``raw``)의 정렬 JSON — 같은 자연키 행 중 무엇이 남는지를 파일 순서와 떼어 놓는다."""
    return json.dumps(
        getattr(record, "raw", None), sort_keys=True, ensure_ascii=False, default=str
    )


def _in_canonical_order(records: Sequence[Any]) -> list[Any]:
    """원문 정렬 JSON 순서로 되돌려 준다(박물관미술관·관광지).

    자연키 ``이름::도로명``이 같은 행이 박물관 26·관광지 18개 키에 있고 내용이 다르다
    (2026-11-10 실측). 적재는 같은 키를 나중 행으로 덮으므로 파일 순서가 바뀌면 남는 행이
    바뀐다 — 순서를 원문으로 고정하면 같은 행이 남는다. 키는 변환이 만들므로 여기서 거르지
    않는다(주차장은 번호가 원천 필드라 거른다).
    """
    return sorted(records, key=_canonical_raw)


def _one_row_per_parking_number(records: Sequence[Any]) -> list[Any]:
    """같은 ``prkplce_no``의 행 중 하나만 남긴다 — 파일 순서와 무관하게 같은 행을.

    공개 파일의 ``PRKPLCE_NO``는 18,994행 중 17,878개만 고유하고 같은 번호의 행 내용이 다르다
    (2026-11-10 실측 1,030개 번호). 적재는 같은 번호를 한 entity로 덮으므로 남는 행이 순서에
    달리면 run마다 내용이 뒤집힐 수 있다. 원문(``raw``)을 정렬 JSON으로 만든 값이 가장 작은 행을
    고른다. 번호 없는 행은 그대로 둔다(변환이 이름·주소로 키를 만든다). 순서는 처음 나온 자리.
    """
    chosen: dict[str, tuple[str, int]] = {}
    for index, record in enumerate(records):
        number = getattr(record, "prkplce_no", None)
        if not number:
            continue
        digest = _canonical_raw(record)
        kept = chosen.get(number)
        if kept is None or digest < kept[0]:
            chosen[number] = (digest, index)
    keep = {index for _, index in chosen.values()}
    return [
        record
        for index, record in enumerate(records)
        if not getattr(record, "prkplce_no", None) or index in keep
    ]


#: TourAPI 축제 목록 한 페이지 행 수. ``searchFestival2``는 1,000행 페이지를 준다 — 수집 창
#: 안의 축제는 900건 안팎이라(2026-11-10 실측 879) 한 sweep이 1호출이다.
_VISITKOREA_FESTIVAL_PAGE_SIZE: Final = 1000
#: 축제 순회의 **절대** 페이지 상한 — 1,000행 × 10 = 10,000건이면 국내 연간 축제 수를 크게 넘는다.
#: 이 오퍼레이션의 일일 한도는 1,000이다(``docs/etl/upstream-quota.md``). 넘으면 조용히 자르지
#: 않고 ``ProviderPaginationOverrun``으로 실패한다 — 그때 숫자를 의도적으로 올려라.
_VISITKOREA_FESTIVAL_MAX_PAGES: Final = 10


class VisitKoreaFestivalSnapshotIncomplete(RuntimeError):
    """축제 목록이 완전하지 않다(선언보다 짧거나 순회 중 바뀌었다) — 은퇴 적재 전에 멈춘다."""


async def fetch_visitkorea_festivals(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """TourAPI ``searchFestival2`` 축제·공연·행사의 ``TourItem``(유일한 축제 원천, 2026-11-10).

    ``eventStartDate``는 :func:`kortravelmap.providers.visitkorea.festival_window_start`(한 해 전
    그달 1일, KST)다 — 원천은 그날 이후에 끝나는 행사를 준다. 이 dataset은 목록에 없는 축제를
    **은퇴**시키므로 목록이 완전해야 한다. 다음이면 :class:`VisitKoreaFestivalSnapshotIncomplete`로
    실패한다(관광지 fetcher와 같은 규칙).

    - 응답에 ``totalCount``가 없다(provider는 받은 행 수로 채운다 — 선언 없이는 완전성을 모른다).
    - 페이지마다 받은 ``totalCount``가 다르다(순회 중 등록·삭제로 목록이 밀렸다).
    - 목록이 비었거나 고유 contentid 수가 선언보다 적다.
    """
    api_key = _visitkorea_service_key(settings, "festivals")
    visitkorea = cast(Any, importlib.import_module("visitkorea"))
    provider_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    client = visitkorea.KrTourApiClient(service_key=api_key, http_transport=provider_transport)
    kst = timezone(timedelta(hours=9))
    start = festival_window_start(datetime.now(kst).date())
    declared: list[int] = []
    seen: set[str] = set()
    budget = provider_call_retry_budget(settings, expected_calls=_VISITKOREA_FESTIVAL_MAX_PAGES)

    async def _page(page_no: int) -> ProviderPage:
        page = await provider_call_with_retry(
            partial(
                client.search_festival,
                start,
                arrange="C",
                page_no=page_no,
                num_of_rows=_VISITKOREA_FESTIVAL_PAGE_SIZE,
            ),
            label=f"visitkorea search_festival p{page_no}",
            budget=budget,
            count_retries=True,
        )
        raw = getattr(page, "raw", None)
        if isinstance(raw, Mapping) and raw.get("totalCount") in (None, ""):
            raise VisitKoreaFestivalSnapshotIncomplete(
                "TourAPI searchFestival2: 응답에 totalCount가 없다."
            )
        declared.append(int(page.total_count))
        return ProviderPage(
            items=page.items,
            total_count=page.total_count,
            fingerprint=raw,
        )

    try:
        async for record in aiter_paginated_items(
            _page,
            num_of_rows=_VISITKOREA_FESTIVAL_PAGE_SIZE,
            label="visitkorea search_festival",
            absolute_max_pages=_VISITKOREA_FESTIVAL_MAX_PAGES,
            warn=_LOGGER.warning,
        ):
            content_id = str(getattr(record, "content_id", "") or "").strip()
            if content_id:
                seen.add(content_id)
            yield record
        if len(set(declared)) > 1:
            raise VisitKoreaFestivalSnapshotIncomplete(
                f"TourAPI searchFestival2: 순회 중 선언 건수가 바뀌었다({min(declared)}~"
                f"{max(declared)}) — 밀린 목록으로 은퇴시키지 않는다."
            )
        expected = max(declared, default=0)
        if expected == 0 or not seen:
            raise VisitKoreaFestivalSnapshotIncomplete(
                "TourAPI searchFestival2: 목록이 비었다 — 축제 전체를 은퇴시키지 않는다."
            )
        if len(seen) < expected:
            raise VisitKoreaFestivalSnapshotIncomplete(
                f"TourAPI searchFestival2: 선언 {expected}건 중 고유 {len(seen)}건만 받았다 — "
                "부분 snapshot으로 은퇴시키지 않는다."
            )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


#: TourAPI 관광지 목록 한 페이지 행 수. ``areaBasedList2``는 1,000행 페이지를 준다
#: (2026-11-09 운영 키 실측: 12,560건 = 13페이지). 한 sweep이 오퍼레이션 일일 한도
#: 1,000의 1.3%다.
_VISITKOREA_ATTRACTION_PAGE_SIZE: Final = 1000
#: 타입마다 목록 순회의 **절대** 페이지 상한 — 1,000행 × 40 = 40,000건이면 가장 큰 관광지(12)의
#: 세 배다.
_VISITKOREA_ATTRACTION_MAX_PAGES: Final = 40
#: ``detailCommon2``가 연속으로 이만큼 실패하면 이번 적재의 상세 받기를 멈춘다(원천 장애).
_VISITKOREA_DETAIL_MAX_CONSECUTIVE_FAILURES: Final = 20
#: 상세를 그만 받는 실패 — 일일 한도·속도 제한·인증 실패는 다음 항목도 똑같이 실패한다.
_VISITKOREA_DETAIL_STOP_KINDS: Final = frozenset({"rate_limit", "auth"})
#: 타입마다 받아들이는 contentid 없는 행의 상한. 원천은 contentid가 빈 행을 실제로 준다
#: (2026-12-12 n150 실측: 관광지(12) 선언 12,656건 = 받은 12,656행, 그중 1행 "제주베니스랜드"의
#: contentid가 비었다). 그 행은 선언 건수에 들어가지만 Feature가 될 수 없다(변환이 건너뛴다).
#: 그래서 완전성은 "고유 contentid + 고유 contentid 없는 행(이름·주소·좌표 키) ≥ 선언"으로 센다.
#: 이 상한을 넘으면 빈 행으로 채워진 페이지로 보고 종전처럼 실패한다.
_VISITKOREA_ATTRACTION_MAX_IDLESS_ROWS: Final = 10


def _visitkorea_idless_key(record: object) -> tuple[str, str, str, str]:
    """contentid 없는 행의 안정 키 — 이름·주소·좌표(``mapx``·``mapy``)."""
    title, addr, map_x, map_y = (
        str(getattr(record, name, "") or "").strip()
        for name in ("title", "addr1", "map_x", "map_y")
    )
    return (title, addr, map_x, map_y)


class VisitKoreaAttractionSnapshotIncomplete(RuntimeError):
    """관광지 목록이 완전하지 않다(선언보다 짧거나 순회 중 바뀌었다) — 은퇴 적재 전에 멈춘다."""


def _visitkorea_service_key(settings: KorTravelMapSettings, what: str) -> str:
    secret = settings.data_go_kr_service_key
    if secret is None:
        raise ProviderCredentialMissing(
            f"visitkorea {what} live fetch에는 "
            "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY (source DATA_GO_KR_SERVICE_KEY)가 "
            "필요하다."
        )
    return secret.get_secret_value()




async def fetch_visitkorea_tourist_attractions(
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    """TourAPI ``areaBasedList2`` 관광지(12)·문화시설(14)·레포츠(28)의 ``TourItem``(#1459).

    data.go.kr 서비스키에 "한국관광공사_국문 관광정보 서비스_GW"(15101578)가 활용신청돼 있어야
    한다 — 축제(``searchFestival2``)와 같은 서비스다. 2026-11-09 운영 키 기준 12,560·2,753·3,717건,
    1,000행 페이지로 13·3·4호출.

    이 dataset은 목록에 없는 장소를 **은퇴**시키므로 세 목록이 모두 완전해야 한다. 타입마다
    다음이면 :class:`VisitKoreaAttractionSnapshotIncomplete`로 실패한다(재시도는 목록 20호출뿐이다).

    - 페이지마다 받은 ``totalCount``가 한 번이라도 다르다 — 순회 중 등록·삭제로 목록이 밀렸다.
      밀린 목록은 경계 행 하나를 빠뜨릴 수 있고 그 행이 은퇴한다.
    - 고유 contentid 수 + contentid 없는 행 수가 선언 건수보다 적다(빈 페이지·중복으로 채워진
      페이지). contentid 없는 행은 원천이 실제로 주는 행이라 선언 건수에 든다 — 다만
      :data:`_VISITKOREA_ATTRACTION_MAX_IDLESS_ROWS`를 넘으면 실패한다.
    """
    api_key = _visitkorea_service_key(settings, "tourist attractions")
    visitkorea = cast(Any, importlib.import_module("visitkorea"))
    provider_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    client = visitkorea.KrTourApiClient(service_key=api_key, http_transport=provider_transport)
    budget = provider_call_retry_budget(
        settings,
        expected_calls=_VISITKOREA_ATTRACTION_MAX_PAGES * len(TOURAPI_PLACE_CONTENT_TYPE_IDS),
    )
    try:
        for content_type_id in TOURAPI_PLACE_CONTENT_TYPE_IDS:
            declared: list[int] = []
            seen: set[str] = set()
            idless_keys: set[tuple[str, str, str, str]] = set()

            async def _page(
                page_no: int, content_type_id: str = content_type_id, declared: list[int] = declared
            ) -> ProviderPage:
                page = await provider_call_with_retry(
                    partial(
                        client.area_based_list,
                        content_type_id=content_type_id,
                        arrange="D",
                        page_no=page_no,
                        num_of_rows=_VISITKOREA_ATTRACTION_PAGE_SIZE,
                    ),
                    label=f"visitkorea area_based_list({content_type_id}) p{page_no}",
                    budget=budget,
                    count_retries=True,
                )
                raw = getattr(page, "raw", None)
                if isinstance(raw, Mapping) and raw.get("totalCount") in (None, ""):
                    # provider는 totalCount가 없으면 받은 행 수로 채운다 — 그러면 "1,000건 중
                    # 1,000건"이 되어 나머지가 은퇴한다. 선언이 없으면 완전성을 말할 수 없다.
                    raise VisitKoreaAttractionSnapshotIncomplete(
                        f"TourAPI contentTypeId {content_type_id}: 응답에 totalCount가 없다."
                    )
                declared.append(int(page.total_count))
                return ProviderPage(
                    items=page.items,
                    total_count=page.total_count,
                    fingerprint=getattr(page, "raw", None),
                )

            async for record in aiter_paginated_items(
                _page,
                num_of_rows=_VISITKOREA_ATTRACTION_PAGE_SIZE,
                label=f"visitkorea area_based_list({content_type_id})",
                absolute_max_pages=_VISITKOREA_ATTRACTION_MAX_PAGES,
                warn=_LOGGER.warning,
            ):
                content_id = str(getattr(record, "content_id", "") or "").strip()
                if content_id:
                    seen.add(content_id)
                else:
                    # 같은 id 없는 행이 불안정한 페이지 경계에서 두 번 오면 한 번만 센다 — 중복이
                    # 빠진 진짜 행을 가리지 않게(리뷰 #1644).
                    idless_keys.add(_visitkorea_idless_key(record))
                yield record
            if len(set(declared)) > 1:
                raise VisitKoreaAttractionSnapshotIncomplete(
                    f"TourAPI contentTypeId {content_type_id}: 순회 중 선언 건수가 바뀌었다"
                    f"({min(declared)}~{max(declared)}) — 밀린 목록으로 은퇴시키지 않는다."
                )
            expected = max(declared, default=0)
            if expected == 0 or not seen:
                # 원천은 "없음"(resultCode 03)을 빈 페이지로 준다 — 세 타입 모두 수천 건이라
                # 0은 "못 받았음"이다. 받아들이면 그 타입 전체가 은퇴한다.
                raise VisitKoreaAttractionSnapshotIncomplete(
                    f"TourAPI contentTypeId {content_type_id}: 목록이 비었다 — 그 타입 전체를 "
                    "은퇴시키지 않는다."
                )
            idless = len(idless_keys)
            if idless > _VISITKOREA_ATTRACTION_MAX_IDLESS_ROWS:
                raise VisitKoreaAttractionSnapshotIncomplete(
                    f"TourAPI contentTypeId {content_type_id}: contentid 없는 행이 {idless}건"
                    f"(상한 {_VISITKOREA_ATTRACTION_MAX_IDLESS_ROWS}) — 빈 행으로 채워진 목록으로 "
                    "은퇴시키지 않는다."
                )
            if len(seen) + idless < expected:
                raise VisitKoreaAttractionSnapshotIncomplete(
                    f"TourAPI contentTypeId {content_type_id}: 선언 {expected}건 중 고유 "
                    f"{len(seen)}건(contentid 없는 행 {idless}건)만 받았다 — 부분 snapshot으로 "
                    "은퇴시키지 않는다."
                )
            if idless:
                _LOGGER.warning(
                    "TourAPI contentTypeId %s: contentid 없는 행 %d건은 선언 %d건에 들지만 "
                    "적재하지 않는다(변환이 건너뛴다).",
                    content_type_id,
                    idless,
                    expected,
                )
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)


async def fetch_visitkorea_attraction_details(
    settings: KorTravelMapSettings,
    content_ids: Sequence[str],
    *,
    before_call: Callable[[], None] | None = None,
) -> dict[str, tuple[str, str]]:
    """contentid별 ``detailCommon2`` ``(overview, homepage)`` — 받지 못한 항목은 결과에 없다.

    asset이 예산 안에서 고른 contentid만 넘긴다
    (``kortravelmap.providers.visitkorea_attractions.plan_attraction_details``). 원천에 상세가
    없다는 답(``failure_kind="no_data"``)은 ``("", "")``로 돌려준다 — 받은 것으로 저장돼 다음
    run이 다시 묻지 않는다. 일일 한도·속도 제한·인증 실패를 만나면 그 자리에서 멈추고 받은 데까지
    돌려준다(적재는 상세 없이 계속한다). 그 밖의 실패는 항목만 건너뛰고, 연속
    :data:`_VISITKOREA_DETAIL_MAX_CONSECUTIVE_FAILURES`번이면 멈춘다.

    ``before_call``은 원천 호출 **직전마다** 한 번 불린다 — asset이 하루 장부에 한 건씩 예약한다.
    멈춘 뒤 남은 항목은 부르지 않으므로 예약도 남지 않는다(실제로 보낸 호출만 한도를 쓴다).
    훅(장부 쓰기)이 실패하면 한도를 지킬 수 없으니 더 부르지 않고 받은 데까지 돌려준다
    (fail-closed — 이미 받은 상세는 버리지 않는다).
    """
    if not content_ids:
        return {}
    api_key = _visitkorea_service_key(settings, "attraction details")
    visitkorea = cast(Any, importlib.import_module("visitkorea"))
    provider_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    client = visitkorea.KrTourApiClient(service_key=api_key, http_transport=provider_transport)
    details: dict[str, tuple[str, str]] = {}
    failures = 0
    try:
        for content_id in content_ids:
            if before_call is not None:
                try:
                    before_call()
                except Exception as exc:  # noqa: BLE001 — 장부 저장소 장애. 받은 상세는 지킨다.
                    _LOGGER.warning(
                        "TourAPI detailCommon2 장부 예약 실패 — 더 부르지 않고 "
                        "받은 %d건까지만 쓴다: %r",
                        len(details),
                        exc,
                    )
                    break
            note_upstream_request()
            try:
                detail = await client.detail_common(content_id)
            except Exception as exc:  # noqa: BLE001 — provider 예외 계층을 import하지 않는다
                kind = getattr(exc, "failure_kind", None)
                if kind == "no_data":
                    details[content_id] = ("", "")
                    failures = 0
                    continue
                if kind in _VISITKOREA_DETAIL_STOP_KINDS or quota_exhaustion_cause(exc):
                    _LOGGER.warning(
                        "TourAPI detailCommon2 중단(%s) — 받은 %d건까지만 쓴다",
                        kind,
                        len(details),
                    )
                    break
                failures += 1
                if failures >= _VISITKOREA_DETAIL_MAX_CONSECUTIVE_FAILURES:
                    _LOGGER.warning(
                        "TourAPI detailCommon2 연속 %d회 실패 — 받은 %d건까지만 쓴다",
                        failures,
                        len(details),
                    )
                    break
                continue
            failures = 0
            details[content_id] = (detail.overview or "", detail.homepage or "")
    finally:
        try:
            await client.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    return details


#: 상세 op → 로그 이름(원천 오퍼레이션).
_VISITKOREA_DETAIL_OP_LABEL: Final[dict[str, str]] = {
    "intro": "detailIntro2",
    "images": "detailImage2",
    "accessibility": "KorWithService2/detailWithTour2",
}


def _raw_text_fields(raw: Any, keys: Iterable[str]) -> dict[str, str]:
    """원천 행에서 ``keys``의 비지 않은 문자열만 남긴다(저장 크기·변경 감지를 좁힌다)."""
    if not isinstance(raw, Mapping):
        return {}
    kept: dict[str, str] = {}
    for key in sorted(keys):
        value = raw.get(key)
        if value is not None and str(value).strip():
            kept[key] = str(value).strip()
    return kept


async def _visitkorea_detail_op_call(
    op: TourApiDetailOp, request: TourApiDetailRequest, client: Any, hub: Any
) -> Any:
    """상세 op 한 건 → 저장할 ``data``(dict 또는 list). 원천에 없으면 빈 값."""
    content_id = request.content_id
    if op == "intro":
        page = await client.detail_intro(content_id, request.content_type_id)
        rows = [item.raw for item in page.items]
        return _raw_text_fields(rows[0], TOURAPI_INTRO_RAW_KEYS) if rows else {}
    if op == "images":
        page = await client.detail_images(content_id, num_of_rows=TOURAPI_MAX_IMAGES)
        return [
            _raw_text_fields(
                item.raw, ("originimgurl", "smallimageurl", "imgname", "cpyrhtDivCd", "serialnum")
            )
            for item in page.items
        ]
    if op == "accessibility":
        page = await hub.call("with", "detailWithTour2", {"contentId": content_id})
        rows = list(page.items)
        return _raw_text_fields(rows[0], TOURAPI_ACCESSIBILITY_FIELDS) if rows else {}
    raise ValueError(f"알 수 없는 TourAPI 상세 op: {op!r}")


async def fetch_visitkorea_detail_ops(
    settings: KorTravelMapSettings,
    requests: Mapping[TourApiDetailOp, Sequence[TourApiDetailRequest]],
    *,
    before_call: Callable[[TourApiDetailOp], None] | None = None,
) -> dict[TourApiDetailOp, dict[str, Any]]:
    """op별 상세(소개·이미지·무장애)를 받는다 → ``{op: {contentid: data}}``(ADR-126).

    asset이 op마다 예산 안에서 고른 요청만 넘긴다
    (``kortravelmap.providers.visitkorea_attractions.plan_tourapi_detail_ops``). 원천에 없다는
    답(빈 목록·``failure_kind="no_data"``)은 빈 값으로 돌려준다 — 받은 것으로 저장돼 다음 run이
    다시 묻지 않는다. data.go.kr 한도는 **오퍼레이션마다** 걸리므로 한 op이 한도·인증 실패로
    멈춰도 다른 op은 계속한다. 그 밖의 실패는 항목만 건너뛰고, 연속
    :data:`_VISITKOREA_DETAIL_MAX_CONSECUTIVE_FAILURES`번이면 그 op을 멈춘다.

    ``before_call(op)``은 원천 호출 **직전마다** 한 번 불린다 — asset이 그 op의 하루 장부에 한
    건씩 예약한다. 호출했으나 실패한 건은 쿼터를 썼으므로 예약이 남고, 멈춘 뒤 부르지 않은 몫은
    예약되지 않는다(2026-11-29 prod: detailImage2가 연속 20회 실패로 멈췄는데 run 시작 때 900건을
    한꺼번에 예약해 그날 예산을 다 태웠다). 훅(장부 쓰기)이 실패하면 그 op은 더 부르지 않고 받은
    데까지 돌려준다(fail-closed — 이미 받은 상세는 버리지 않는다).
    """
    if not any(requests.values()):
        return {}
    api_key = _visitkorea_service_key(settings, "detail ops")
    visitkorea = cast(Any, importlib.import_module("visitkorea"))
    # client와 hub가 transport 하나를 빌려 쓴다(라이브러리는 닫지 않는다 — 아래 finally가 닫는다).
    provider_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    client = visitkorea.KrTourApiClient(service_key=api_key, http_transport=provider_transport)
    hub = visitkorea.TourApiHubClient(service_key=api_key, http_transport=provider_transport)
    results: dict[TourApiDetailOp, dict[str, Any]] = {}
    try:
        for op, op_requests in requests.items():
            label = _VISITKOREA_DETAIL_OP_LABEL.get(op, op)
            received: dict[str, Any] = {}
            failures = 0
            for request in op_requests:
                if before_call is not None:
                    try:
                        before_call(op)
                    except Exception as exc:  # noqa: BLE001 — 장부 저장소 장애. 받은 상세는 지킨다.
                        _LOGGER.warning(
                            "TourAPI %s 장부 예약 실패 — 더 부르지 않고 받은 %d건까지만 쓴다: %r",
                            label,
                            len(received),
                            exc,
                        )
                        break
                note_upstream_request()
                try:
                    data = await _visitkorea_detail_op_call(op, request, client, hub)
                except Exception as exc:  # noqa: BLE001 — provider 예외 계층을 import하지 않는다
                    kind = getattr(exc, "failure_kind", None)
                    if kind == "no_data":
                        received[request.content_id] = [] if op == "images" else {}
                        failures = 0
                        continue
                    if kind in _VISITKOREA_DETAIL_STOP_KINDS or quota_exhaustion_cause(exc):
                        _LOGGER.warning(
                            "TourAPI %s 중단(%s) — 받은 %d건까지만 쓴다", label, kind, len(received)
                        )
                        break
                    failures += 1
                    if failures == 1:
                        # provider 시그니처 변화 같은 결함이 "매일 0건"으로 숨지 않게
                        # 첫 실패를 남긴다.
                        _LOGGER.warning(
                            "TourAPI %s 실패(%s, contentid=%s): %r",
                            label,
                            kind,
                            request.content_id,
                            exc,
                        )
                    if failures >= _VISITKOREA_DETAIL_MAX_CONSECUTIVE_FAILURES:
                        _LOGGER.warning(
                            "TourAPI %s 연속 %d회 실패 — 받은 %d건까지만 쓴다",
                            label,
                            failures,
                            len(received),
                        )
                        break
                    continue
                failures = 0
                received[request.content_id] = data
            results[op] = received
    finally:
        try:
            await client.aclose()
        finally:
            try:
                await hub.aclose()
            finally:
                await aclose_outbound_transport(provider_transport)
    return results


#: 서비스 목록 페이지 크기와 상한(1,000행 × 60 = 6만 — 무장애 목록은 수천 건이다).
_VISITKOREA_MEMBER_PAGE_SIZE: Final = 1000
_VISITKOREA_MEMBER_MAX_PAGES: Final = 60


async def fetch_visitkorea_service_members(
    settings: KorTravelMapSettings, service: str
) -> frozenset[str] | None:
    """TourAPI 형제 서비스(무장애 ``with``)의 ``areaBasedList2`` contentid 집합.

    상세(``detailWithTour2``)는 그 서비스에 실린 관광지에만 값이 있다 — 먼저
    목록으로 거른다(ADR-126). 목록은 그 서비스의 별도 오퍼레이션이라 상세 한도를 쓰지 않는다.
    contentid는 국문 서비스(KorService2)와 같은 관리번호로 본다(같은 관광공사 DB — 배포 뒤 표본으로
    확인한다). 실패(활용신청 없음·한도·장애)·불완전(선언 건수보다 적음)이면 ``None`` — 호출자는 그
    op을 이번 run에 받지 않는다.
    """
    try:
        api_key = _visitkorea_service_key(settings, f"{service} members")
    except ProviderCredentialMissing:
        return None
    visitkorea = cast(Any, importlib.import_module("visitkorea"))
    provider_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    hub = visitkorea.TourApiHubClient(service_key=api_key, http_transport=provider_transport)
    members: set[str] = set()
    total = 0
    try:
        for page_no in range(1, _VISITKOREA_MEMBER_MAX_PAGES + 1):
            note_upstream_request()
            page = await hub.call(
                service,
                "areaBasedList2",
                {"arrange": "A"},  # 제목순 — 수정순(C)은 순회 중 수정으로 행이 밀린다
                page_no=page_no,
                num_of_rows=_VISITKOREA_MEMBER_PAGE_SIZE,
            )
            rows = list(page.items)
            for row in rows:
                content_id = str((row or {}).get("contentid") or "").strip()
                if content_id:
                    members.add(content_id)
            total = int(getattr(page, "total_count", 0) or 0)
            if len(rows) < _VISITKOREA_MEMBER_PAGE_SIZE or len(members) >= total:
                break
        else:
            _LOGGER.warning("TourAPI %s 목록이 %d쪽을 넘는다 — 불완전", service, page_no)
            return None
    except Exception as exc:  # noqa: BLE001 — provider 예외 계층을 import하지 않는다
        _LOGGER.warning("TourAPI %s 목록 실패: %r", service, exc)
        return None
    finally:
        try:
            await hub.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    if total and len(members) < total:
        _LOGGER.warning(
            "TourAPI %s 목록 선언 %d건 중 고유 %d건 — 불완전", service, total, len(members)
        )
        return None
    return frozenset(members)


#: 관광사진 목록 페이지 크기와 run 상한(ADR-130). 2026-11-29 실호출 6,115건 = 7쪽. 상한은 장부가
#: 없는 실행(큐 runner)에서도 run 한 번의 호출을 묶는다.
TOURAPI_PHOTO_GALLERY_PAGE_SIZE: Final = 1000
TOURAPI_PHOTO_GALLERY_MAX_PAGES: Final = 12


class TourApiPhotoGalleryIncomplete(RuntimeError):
    """관광사진 목록이 끝까지 오지 않았다 — 표를 바꾸지 않는다(빠진 사진이 지워지므로)."""


def tourapi_declared_total_count(
    page: Any, *, label: str, error: Callable[[str], Exception]
) -> int:
    """TourAPI 목록 페이지의 **원문** ``totalCount``(ADR-130 결정 3).

    provider ``Page.total_count``는 원문에 ``totalCount``가 없으면 받은 행 수로 채운다 — 그 값을
    믿으면 잘린 한 쪽이 "선언 수와 같은 완전한 목록"이 된다. 그래서 raw body에서 직접 읽고, 없거나
    음이 아닌 정수가 아니면 ``error(메시지)``를 던진다.
    """
    raw = getattr(page, "raw", None)
    value = raw.get("totalCount") if isinstance(raw, Mapping) else None
    if value is None or (isinstance(value, str) and not value.strip()):
        raise error(f"{label}: 응답에 totalCount가 없다 — 선언 없이 완전성을 말할 수 없다.")
    try:
        declared = int(str(value).strip())
    except ValueError as exc:
        raise error(f"{label}: totalCount {value!r}가 정수가 아니다.") from exc
    if declared < 0:
        raise error(f"{label}: totalCount {declared}가 음수다.")
    return declared


async def fetch_tourapi_photo_gallery_rows(
    settings: KorTravelMapSettings,
    *,
    before_call: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    """관광사진 ``galleryList1``(제목별 대표 사진) 전량의 원문 행(ADR-130).

    ``before_call``은 data.go.kr 호출 **직전마다** 불린다 — asset이 그날 장부에 한 건씩 예약하고,
    남은 몫이 없으면 예외로 멈춘다(부르지 않은 호출은 예약되지 않는다). 정렬은 제목순(``B``)이다 —
    수정순(``C``)은 순회 중 수정으로 행이 밀린다.

    다음이면 :class:`TourApiPhotoGalleryIncomplete`다(표를 바꾸지 않는다): 원문에 ``totalCount``가
    없다(:func:`tourapi_declared_total_count`), 페이지마다 받은 ``totalCount``가 다르다, 고유
    ``galContentId`` 수가 선언 수와 다르다, run 상한
    (:data:`TOURAPI_PHOTO_GALLERY_MAX_PAGES`)을 넘는다.
    선언 수까지 함께 줄어든 목록은 여기서 못 잡는다 — 표 교체 직전의 급감 가드가 잡는다.
    """
    api_key = _visitkorea_service_key(settings, "photo gallery")
    visitkorea = cast(Any, importlib.import_module("visitkorea"))
    provider_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    hub = visitkorea.TourApiHubClient(service_key=api_key, http_transport=provider_transport)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    declared: int | None = None
    try:
        for page_no in range(1, TOURAPI_PHOTO_GALLERY_MAX_PAGES + 1):
            if before_call is not None:
                before_call()
            note_upstream_request()
            page = await hub.call(
                "photo_gallery",
                "galleryList1",
                {"arrange": "B"},
                page_no=page_no,
                num_of_rows=TOURAPI_PHOTO_GALLERY_PAGE_SIZE,
            )
            total = tourapi_declared_total_count(
                page, label="관광사진 galleryList1", error=TourApiPhotoGalleryIncomplete
            )
            if declared is None:
                declared = total
            elif total != declared:
                raise TourApiPhotoGalleryIncomplete(
                    f"관광사진 목록 totalCount가 순회 중 바뀌었다({declared} → {total})"
                )
            page_rows = [dict(row) for row in page.items]
            for row in page_rows:
                content_id = str(row.get("galContentId") or "").strip()
                if content_id and content_id not in seen:
                    seen.add(content_id)
                    rows.append(row)
            if len(page_rows) < TOURAPI_PHOTO_GALLERY_PAGE_SIZE or len(seen) >= declared:
                break
        else:
            raise TourApiPhotoGalleryIncomplete(
                f"관광사진 목록이 {TOURAPI_PHOTO_GALLERY_MAX_PAGES}쪽을 넘는다 — run 상한"
            )
    finally:
        try:
            await hub.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    if declared is None or len(seen) != declared:
        raise TourApiPhotoGalleryIncomplete(
            f"관광사진 목록 선언 {declared}건 중 고유 {len(seen)}건 — 불완전"
        )
    return rows
#: 고캠핑 ``basedList`` 페이지 크기·run 페이지 상한(ADR-130). 2026-11-29 운영 키 3,133건 = 4호출.
#: 상한은 그 두 배다 — 장부가 없는 실행(큐 runner)은 이 상한이 run을 묶는다(ADR-130 결정 1).
TOURAPI_GOCAMPING_PAGE_SIZE: Final = 1000
TOURAPI_GOCAMPING_MAX_PAGES: Final = 8


class TourApiGoCampingSnapshotIncomplete(RuntimeError):
    """고캠핑 목록이 완전하지 않다(선언보다 짧거나 순회 중 바뀌었다) — 은퇴 적재 전에 멈춘다."""


async def fetch_tourapi_gocamping_sites(
    settings: KorTravelMapSettings,
    *,
    before_call: Callable[[], None] | None = None,
) -> AsyncIterator[Mapping[str, Any]]:
    """TourAPI 고캠핑 ``basedList`` 전량의 원문 행(ADR-130 결정 10).

    data.go.kr 서비스키에 "한국관광공사_고캠핑 정보 조회서비스_GW"(15101933)가 활용신청돼 있어야
    한다. ``TourApiHubClient.call("gocamping", "basedList", …)``의 원문 행 dict를 그대로 낸다(값은
    문자열). ``before_call``은 원천 호출 **직전마다**(재시도 포함) 불린다 — asset이 하루 장부에 한
    건씩 예약하고, 남은 몫이 없으면 예외로 호출을 막는다(``assets.tourapi_list_call_guard``).

    이 dataset은 목록에 없는 캠핑장을 은퇴시키므로 목록이 완전해야 한다. 다음이면
    :class:`TourApiGoCampingSnapshotIncomplete`로 실패한다.

    - 응답에 ``totalCount``가 없다(선언 없이 완전성을 말할 수 없다).
    - 페이지마다 받은 ``totalCount``가 한 번이라도 다르다(순회 중 등록·삭제로 목록이 밀렸다).
    - 목록이 비었거나 고유 ``contentId`` 수가 선언 건수보다 적다.
    """
    api_key = _visitkorea_service_key(settings, "gocamping")
    visitkorea = cast(Any, importlib.import_module("visitkorea"))
    provider_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    hub = visitkorea.TourApiHubClient(service_key=api_key, http_transport=provider_transport)
    budget = provider_call_retry_budget(settings, expected_calls=TOURAPI_GOCAMPING_MAX_PAGES)
    declared: list[int] = []
    seen: set[str] = set()

    async def _call(page_no: int) -> Any:
        if before_call is not None:
            before_call()
        return await hub.call(
            "gocamping",
            "basedList",
            page_no=page_no,
            num_of_rows=TOURAPI_GOCAMPING_PAGE_SIZE,
        )

    async def _page(page_no: int) -> ProviderPage:
        page = await provider_call_with_retry(
            partial(_call, page_no),
            label=f"tourapi gocamping basedList p{page_no}",
            budget=budget,
            count_retries=True,
        )
        raw = getattr(page, "raw", None)
        if not isinstance(raw, Mapping) or raw.get("totalCount") in (None, ""):
            # provider는 totalCount가 없으면 받은 행 수로 채운다 — 선언이 없으면 완전성을 모른다.
            raise TourApiGoCampingSnapshotIncomplete("TourAPI 고캠핑: 응답에 totalCount가 없다.")
        declared.append(int(page.total_count))
        return ProviderPage(
            items=list(page.items), total_count=page.total_count, fingerprint=raw
        )

    try:
        async for row in aiter_paginated_items(
            _page,
            num_of_rows=TOURAPI_GOCAMPING_PAGE_SIZE,
            label="tourapi gocamping basedList",
            absolute_max_pages=TOURAPI_GOCAMPING_MAX_PAGES,
            warn=_LOGGER.warning,
        ):
            if not isinstance(row, Mapping):
                raise TourApiGoCampingSnapshotIncomplete(
                    f"TourAPI 고캠핑: 행 모양이 dict가 아니다({type(row).__name__})."
                )
            content_id = str(row.get("contentId") or "").strip()
            if content_id:
                seen.add(content_id)
            yield row
    finally:
        try:
            await hub.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    if len(set(declared)) > 1:
        raise TourApiGoCampingSnapshotIncomplete(
            f"TourAPI 고캠핑: 순회 중 선언 건수가 바뀌었다({min(declared)}~{max(declared)}) — "
            "밀린 목록으로 은퇴시키지 않는다."
        )
    expected = max(declared, default=0)
    if expected == 0 or not seen:
        raise TourApiGoCampingSnapshotIncomplete(
            "TourAPI 고캠핑: 목록이 비었다 — 전체를 은퇴시키지 않는다(활용신청·원천 상태 확인)."
        )
    if len(seen) < expected:
        raise TourApiGoCampingSnapshotIncomplete(
            f"TourAPI 고캠핑: 선언 {expected}건 중 고유 {len(seen)}건만 받았다 — 부분 snapshot으로 "
            "은퇴시키지 않는다."
        )
#: 두루누비 목록 페이지 크기·상한(ADR-130). 코스 175·길 수십 건이라 한 쪽이면 끝난다 — 상한은
#: 장부가 없는 실행(큐 runner)의 run 호출 수를 묶는 장치다(목록당 최대 이만큼).
_DURUNUBI_PAGE_SIZE: Final = 1000
_DURUNUBI_MAX_PAGES: Final = 3
#: GPX를 못 받은 코스 비율이 이보다 크면 snapshot 불완전으로 멈춘다. 그 이하면 못 받은 코스는
#: 선 없이(``gpx_failed``) 넘기고 asset이 부재 은퇴에서 뺀다(기존 코스 유지 — 2026-11-30 리뷰).
DURUNUBI_GPX_FAILURE_RATIO_MAX: Final = 0.10
#: GPX 동시 내려받기 수(두루누비 웹 서버 — data.go.kr 게이트웨이가 아니다).
_DURUNUBI_GPX_CONCURRENCY: Final = 2
#: GPX 파일 하나의 상한(초). provider 내부 timeout과 별개로 run 전체가 한 파일에 묶이지 않게
#: 한다 — 넘으면 그 코스만 실패(유지)다.
DURUNUBI_GPX_TIMEOUT_SECONDS: Final = 60.0


class DurunubiSnapshotIncomplete(RuntimeError):
    """두루누비 목록·GPX가 완전하지 않다 — 적재·은퇴 전에 멈춘다(ADR-130 공통 3·결정 14)."""


async def _durunubi_list(
    hub: Any,
    operation: str,
    id_field: str,
    before_call: Callable[[], None] | None,
) -> list[dict[str, Any]]:
    """``courseList``/``routeList`` 전량.

    원문 ``totalCount``가 있고(없으면 불완전 — :func:`tourapi_declared_total_count`), 페이지마다
    같고, 고유 id 수가 선언 수와 같아야 완전하다. 호출 **직전마다** ``before_call``(하루 장부
    예약 — 소진이면 예외).
    """
    rows: list[dict[str, Any]] = []
    ids: set[str] = set()
    declared: int | None = None
    for page_no in range(1, _DURUNUBI_MAX_PAGES + 1):
        if before_call is not None:
            before_call()
        note_upstream_request()
        page = await hub.service("durunubi").typed.call(
            operation, {}, page_no=page_no, num_of_rows=_DURUNUBI_PAGE_SIZE
        )
        items = [dict(row.raw, routeIdx=row.route_idx) for row in page.items]
        total = tourapi_declared_total_count(
            page, label=f"두루누비 {operation}", error=DurunubiSnapshotIncomplete
        )
        if declared is None:
            declared = total
        elif total != declared:
            raise DurunubiSnapshotIncomplete(
                f"두루누비 {operation}: 순회 중 totalCount가 {declared} → {total}로 바뀌었다"
            )
        for row in items:
            key = str(row.get(id_field) or "").strip()
            if key and key not in ids:
                ids.add(key)
                rows.append(row)
        if len(items) < _DURUNUBI_PAGE_SIZE or len(ids) >= declared:
            break
    else:
        raise DurunubiSnapshotIncomplete(
            f"두루누비 {operation}: {_DURUNUBI_MAX_PAGES}쪽을 넘는다(선언 {declared}건)"
        )
    if len(ids) != declared:
        raise DurunubiSnapshotIncomplete(
            f"두루누비 {operation}: 선언 {declared}건 중 고유 {id_field} {len(ids)}건"
        )
    return rows


def _gpx_segments(track: Any) -> tuple[tuple[tuple[float, float], ...], ...]:
    """provider ``DurunubiGpxTrack`` → ``((lon, lat), ...)`` 세그먼트(고도는 버린다 — 2D 선)."""
    return tuple(
        tuple((float(point.lon), float(point.lat)) for point in segment)
        for segment in track.segments
    )


async def fetch_tourapi_durunubi_courses(
    settings: KorTravelMapSettings,
    *,
    before_call: Callable[[], None] | None = None,
) -> AsyncIterator[DurunubiCourseRecord]:
    """두루누비 코스(``courseList``) + 길(``routeList``) + 코스별 GPX → 코스 record(ADR-130).

    data.go.kr 서비스키에 "한국관광공사_두루누비 정보 서비스_GW"(15101974) 활용신청이 있어야 한다.
    목록 두 개는 data.go.kr 호출이라 ``before_call``(하루 장부 훅)을 호출마다 부른다. GPX는
    ``python-visitkorea-api`` ``fetch_durunubi_gpx``가 두루누비 웹에서 받는다(장부에 세지 않는다,
    파일마다 :data:`DURUNUBI_GPX_TIMEOUT_SECONDS` 상한). GPX를 못 받은 코스도 **선 없이**
    (``gpx_failed=True``) 낸다 — 원천 목록에는 있으므로 asset이 부재 은퇴에서 빼 기존 코스를
    유지한다. 실패 비율이 :data:`DURUNUBI_GPX_FAILURE_RATIO_MAX`를 넘으면
    :class:`DurunubiSnapshotIncomplete`로 멈춘다. 모두 받은 뒤에 낸다.
    """
    api_key = _visitkorea_service_key(settings, "durunubi")
    visitkorea = cast(Any, importlib.import_module("visitkorea"))
    provider_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    hub = visitkorea.TourApiHubClient(service_key=api_key, http_transport=provider_transport)
    try:
        courses = await _durunubi_list(hub, "courseList", "crsIdx", before_call)
        routes = await _durunubi_list(hub, "routeList", "routeIdx", before_call)
    finally:
        try:
            await hub.aclose()
        finally:
            await aclose_outbound_transport(provider_transport)
    if not courses:
        raise DurunubiSnapshotIncomplete("두루누비 courseList가 0건이다 — 못 받은 것으로 본다")
    route_by_id = {str(row.get("routeIdx") or "").strip(): row for row in routes}
    semaphore = asyncio.Semaphore(_DURUNUBI_GPX_CONCURRENCY)
    failures: list[str] = []

    def _failed(row: dict[str, Any], course_id: str) -> DurunubiCourseRecord:
        failures.append(course_id)
        return DurunubiCourseRecord(
            course=row,
            route=route_by_id.get(str(row.get("routeIdx") or "").strip()),
            gpx_segments=(),
            gpx_failed=True,
        )

    async def _one(row: dict[str, Any]) -> DurunubiCourseRecord:
        course_id = str(row.get("crsIdx") or "").strip()
        url = str(row.get("gpxpath") or "").strip()
        if not url:
            return _failed(row, course_id)
        async with semaphore:
            # GPX는 data.go.kr 장부에는 세지 않지만 원천 요청이므로 run 계수에는 센다.
            note_upstream_request()
            try:
                track = await asyncio.wait_for(
                    visitkorea.fetch_durunubi_gpx(url, http_transport=gpx_transport),
                    timeout=DURUNUBI_GPX_TIMEOUT_SECONDS,
                )
            except Exception as exc:  # noqa: BLE001 — provider 예외 계층을 import하지 않는다
                if not failures:
                    _LOGGER.warning(
                        "두루누비 GPX 실패(crsIdx=%s, %s): %s",
                        course_id,
                        getattr(exc, "failure_kind", None),
                        type(exc).__name__,
                    )
                return _failed(row, course_id)
        return DurunubiCourseRecord(
            course=row,
            route=route_by_id.get(str(row.get("routeIdx") or "").strip()),
            gpx_segments=_gpx_segments(track),
            gpx_name=getattr(track, "name", None),
        )

    # GPX 호출은 코스마다 라이브러리가 client를 새로 만든다 — 모두 transport 하나를 빌려 쓴다.
    gpx_transport = outbound_provider_transport(VISITKOREA_CALL_TARGET)
    tasks = [asyncio.create_task(_one(row)) for row in courses]
    try:
        results = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await aclose_outbound_transport(gpx_transport)
    if len(failures) > len(courses) * DURUNUBI_GPX_FAILURE_RATIO_MAX:
        raise DurunubiSnapshotIncomplete(
            f"두루누비 GPX {len(failures)}/{len(courses)}건 실패 — "
            f"상한 {DURUNUBI_GPX_FAILURE_RATIO_MAX:.0%}을 넘는다(첫 실패 {sorted(failures)[:3]})"
        )
    if failures:
        _LOGGER.warning(
            "두루누비 GPX %d/%d건 실패 — 그 코스는 이번 run에 갱신하지 않고 유지한다",
            len(failures),
            len(courses),
        )
    for record in results:
        yield record


async def _send_counted(
    transport: httpx.AsyncBaseTransport, request: httpx.Request
) -> httpx.Response:
    note_upstream_request()
    return await transport.handle_async_request(request)


class _TravelTransport(httpx.AsyncBaseTransport):
    """SDK 내부의 페이지·파일·재시도도 실제 요청마다 센다."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        send: Callable[[httpx.Request], Awaitable[httpx.Response]],
    ) -> None:
        self.inner = inner
        self.send = send

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self.send(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


def _travel_transport(target: str) -> _TravelTransport:
    inner = outbound_provider_transport(target) or httpx.AsyncHTTPTransport()
    return _TravelTransport(inner, partial(_send_counted, inner))


async def fetch_datagokr_river_museums(settings: KorTravelMapSettings) -> AsyncIterator[Any]:
    from datagokr import DataGoKrClient

    async with (
        _travel_transport(DATAGOKR_CALL_TARGET) as logged,
        DataGoKrClient(http_transport=logged, timeout=60, max_rps=1) as client,
    ):
        async for row in client.file_data.iter_file_all("datagokr_river_museums"):
            yield row


async def fetch_datagokr_visiting_breweries(settings: KorTravelMapSettings) -> AsyncIterator[Any]:
    from datagokr import DataGoKrClient

    async with (
        _travel_transport(DATAGOKR_CALL_TARGET) as logged,
        DataGoKrClient(http_transport=logged, timeout=60, max_rps=1) as client,
    ):
        async for row in client.file_data.iter_file_all("datagokr_visiting_breweries"):
            yield row


async def fetch_krforest_welfare(settings: KorTravelMapSettings) -> AsyncIterator[Any]:
    from krforest import ForestClient

    async with (
        _travel_transport(KRFOREST_CALL_TARGET) as logged,
        ForestClient(http_transport=logged, files_only=True) as client,
    ):
        for institution in await client.travel.forest_welfare_institutions():
            yield institution


async def fetch_knps_geosites(settings: KorTravelMapSettings) -> AsyncIterator[Any]:
    from knps import KnpsClient

    async with (
        _travel_transport(KNPS_CALL_TARGET) as logged,
        KnpsClient(
            http_transport=logged,
        ) as client,
    ):
        for place in await client.files.read_place_records("geosites"):
            yield place


async def fetch_krmount_points(settings: KorTravelMapSettings) -> AsyncIterator[Any]:
    from krmount import OPEN_APIS, MountClient

    # 승인은 자료 번호별이다. 요청 전에 목록을 검사하고 SDK 추가 항목은 자동 채택하지 않는다.
    raw_ids = settings.krmount_point_dataset_ids
    if not re.fullmatch(r"[0-9]{8}(?:,[0-9]{8}){0,16}", raw_ids):
        raise ValueError("KOMOUNT: 잘못된 숲길 지점 자료 번호 목록")
    numbers = raw_ids.split(",")
    if len(set(numbers)) != len(numbers) or not set(numbers).issubset(OPEN_APIS):
        raise ValueError("KOMOUNT: 중복 또는 미등록 숲길 지점 자료 번호")

    secret = settings.data_go_kr_service_key
    if not secret:
        raise ProviderCredentialMissing("KOMOUNT service key required")
    async with MountClient(
        transport=_travel_transport(KRMOUNT_CALL_TARGET), service_key=secret.get_secret_value()
    ) as client:
        for number in numbers:
            observed = False
            async for record in client.iter_records(number):
                observed = True
                yield number, record
            if not observed:
                raise ValueError(f"KOMOUNT {number}: 빈 지점 응답")


async def fetch_krmount_courses(settings: KorTravelMapSettings) -> AsyncIterator[Any]:
    from itertools import islice

    from krmount import GPX_DATASETS, MountClient, iter_gpx

    async with MountClient(
        transport=_travel_transport(KRMOUNT_CALL_TARGET),
    ) as client:
        for number in GPX_DATASETS:
            tracks = iter_gpx(await client.download(number))
            count = 0
            while batch := await asyncio.to_thread(list, islice(tracks, 32)):
                count += len(batch)
                for track in batch:
                    yield number, track
            if not count:
                raise ValueError(f"KOMOUNT {number}: empty GPX archive")


async def fetch_transport_shelters(settings: KorTravelMapSettings) -> AsyncIterator[Any]:
    """Transport mobility exports use offset and a snapshot timestamp, not cursors."""
    base_url, headers = _transport_connection(settings)
    path = "/v1/service/exports/mobility/shelters"
    budget = _transport_run_budget()
    offset = 0
    stamp = None
    async with outbound_async_client(
        target=TRANSPORT_CALL_TARGET,
        base_url=base_url,
        timeout=transport_http_timeout(settings),
        headers=headers,
    ) as client:
        for _ in range(_TRANSPORT_MAX_PAGES):
            response = await _transport_get(
                client,
                path,
                {"limit": 500, "offset": offset},
                budget=budget,
                response_byte_limit=2 * 1024 * 1024,
            )
            page = _transport_json(response, path)
            if (
                not isinstance(page, dict)
                or not isinstance(page.get("has_more"), bool)
                or not isinstance(page.get("items"), list)
                or not 0 < len(page["items"]) <= 500
            ):
                raise TransportExportContractError("invalid shelters page")
            collected = page.get("collected_at")
            if not isinstance(collected, str) or not collected or (stamp and stamp != collected):
                raise TransportExportContractError("inconsistent shelters snapshot")
            try:
                timestamp = datetime.fromisoformat(collected)
            except ValueError as exc:
                raise TransportExportContractError("invalid shelter timestamp") from exc
            if timestamp.utcoffset() != timedelta(0):
                raise TransportExportContractError("shelter timestamp must be UTC")
            stamp = collected
            for row in page["items"]:
                if not isinstance(row, dict) or row.get("facility_type") != "rest_area":
                    raise TransportExportContractError("invalid shelter")
                yield row
                offset += 1
            if not page["has_more"]:
                return
        raise TransportExportContractError("shelters page limit exceeded")
