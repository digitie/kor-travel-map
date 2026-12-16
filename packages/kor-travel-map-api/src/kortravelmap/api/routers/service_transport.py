"""``/v1/service/transport/*`` — Valkey의 transport 현재 상태 읽기 (ADR-114 1단계).

PinVi 같은 service 소비자가 주유소(최신 유가)·휴게소(휴게소 유가)·고속도로 활성 돌발·공항을
읽는다. 값은 Map Dagster ``transport_state_*`` job이 Valkey에 세대 단위로 교체해 둔
것이고(``infra.valkey_state``), 여기서는 지금 세대를 읽기만 한다. 키·교체·신선도의 정본은 ADR-114
"구현 설계 — 1단계" D2~D6이다.

- 목록: 조건이 없으면 ``feature_id`` 사전순 keyset(``cursor``). cursor는 세대를 품어 순회 도중
  교체돼도 같은 세대로 끝난다. 근처(``lon``·``lat``·``radius_m``)·영역(``min_lon``…``max_lat``)은
  가까운 순 ``limit``건이고 ``truncated``로 상한 도달을 알린다.
- 묶음 근처(``POST /{dataset}/near-batch``, 주유소·돌발): 중심 최대 60곳을 한 요청으로 읽는다
  (T-READ-04). 한 세대에서 Valkey 왕복 세 번(포인터 → meta·점마다 ``GEOSEARCH`` pipeline →
  ``HMGET``)이고, 결과는 각 중심 근처 조회의 합집합을 가장 가까운 중심까지의 거리순으로 ``limit``건
  자른 것이다.
- 응답마다 ``freshness``(원천 수집 시각·Map 반영 시각·나이·``stale``)를 싣는다. stale이어도 값은
  준다.
- Valkey 미설정·연결 실패는 이 표면만 503 ``TRANSPORT_STATE_UNAVAILABLE``, 아직 적재 전이면 503
  ``TRANSPORT_STATE_NOT_LOADED``, cursor의 세대가 사라졌으면 409
  ``TRANSPORT_STATE_GENERATION_EXPIRED``.
- 가격 추이는 transport T4에서 요청 시 한 페이지씩 읽어 전한다. transport가 응답하지 않거나 계약이
  어긋나면 현재가는 주고 추이만 ``unavailable``(이유)이다(결정 4). transport의 불투명 cursor를
  그대로 주고받는다. cursor를 보낸 요청에 transport가 409(수집 revision 변경·cursor 만료)면 이
  route는 409 ``TRANSPORT_PRICE_HISTORY_CURSOR_EXPIRED``다 — 누적한 페이지를 버리고 cursor 없이
  처음부터 다시 읽는다.
"""

from __future__ import annotations

import base64
import binascii
import logging
import math
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated, Any, Generic, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from kortravelmap.dto.transport_state import (
    AirportState,
    FuelPriceState,
    FuelStationState,
    HighwayIncidentState,
    RestAreaFoodState,
    RestAreaFuelPriceState,
    RestAreaState,
)
from kortravelmap.infra.valkey_state import (
    GEO_LAT_LIMIT,
    GenerationMeta,
    StateGenerationExpired,
    StateNotLoaded,
    StateStoreError,
    ValkeyStateStore,
)
from kortravelmap.providers.kor_travel_transport_state import (
    DATASET_AIRPORTS,
    DATASET_FUEL_STATIONS,
    DATASET_HIGHWAY_INCIDENTS,
    DATASET_REST_AREA_FOOD,
    DATASET_REST_AREA_FUEL_PRICES,
    DATASET_REST_AREAS,
    TRANSPORT_STATE_DATASETS,
    TransportStateDataset,
)
from kortravelmap.providers.opinet import OPINET_PRODUCT_KEY_MAP, OPINET_PRODUCT_NAME_KO
from kortravelmap.settings import KorTravelMapSettings
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from kortravelmap.api.auth import require_service_token
from kortravelmap.api.response import Meta, ProblemDetail, make_meta
from kortravelmap.api.transport_state_service import (
    PriceHistoryRequest,
    PriceHistoryUnavailableReason,
    fetch_price_history,
    get_state_store,
    state_unavailable,
)

__all__ = ["service_router"]

_LOGGER = logging.getLogger(__name__)

service_router = APIRouter(
    prefix="/service/transport",
    tags=["service-transport-state"],
    dependencies=[Depends(require_service_token)],
)

MAX_LIMIT = 500
DEFAULT_LIMIT = 100
MAX_RADIUS_M = 50_000.0
MAX_NEAR_BATCH_POINTS = 60
MAX_BBOX_SIDE_M = 1_000_000.0
_BOX_MARGIN = 1.02
_EARTH_RADIUS_M = 6_372_797.560856
"""Valkey GEO가 쓰는 지구 반지름(m) — 상자 크기 계산을 서버와 같은 구면으로 한다."""

StoreDep = Annotated[ValkeyStateStore, Depends(get_state_store)]


# -- 응답 모델 -----------------------------------------------------------------


class TransportJoinStatus(BaseModel):
    """휴게소 유가가 휴게소에 붙는 비율(ADR-136). 휴게소 유가 데이터셋에만 있다.

    값이 신선해도(stale=false) 붙는 행이 없으면 휴게소의 ``fuel_prices``는 비어 나온다 — 그것을
    ``ok``로 보이지 않게 따로 둔다. 판정 하한은 적재 때 세대에 함께 적힌 값이다.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "degraded", "unavailable"] = Field(
        description=(
            "ok: 하한 이상. degraded: 붙는 행이 있으나 하한 미만. unavailable: 붙는 행이 0건이거나 "
            "아직 재지 않은 세대."
        )
    )
    reason: Literal["below_min_rate", "no_matches", "not_measured"] | None = None
    joined_dataset: Literal["transport.rest_areas"] = "transport.rest_areas"
    total: int | None = Field(default=None, description="유가 행 수(분모).")
    matched: int | None = Field(default=None, description="휴게소에 붙는 유가 행 수.")
    ambiguous: int | None = Field(
        default=None, description="후보 휴게소는 있으나 붙이지 않은(검토) 유가 행 수."
    )
    unmatched: int | None = Field(
        default=None, description="붙지 않는 유가 행 수(휴게소가 없는 단독 주유소 포함)."
    )
    rate: float | None = Field(default=None, description="matched / total.")
    min_rate: float | None = Field(default=None, description="경보 하한(적재 때 설정값).")
    measured_at: AwareDatetime | None = None


class TransportFreshness(BaseModel):
    """세대 하나의 신선도(ADR-114 D5)."""

    model_config = ConfigDict(extra="forbid")

    dataset: str
    generation: str
    source_collected_at: AwareDatetime | None = Field(
        description="원천(transport) 수집 시각. 공항처럼 원천이 주지 않으면 null."
    )
    loaded_at: AwareDatetime = Field(description="Map이 이 세대로 교체한 시각.")
    age_seconds: int = Field(description="source_collected_at(없으면 loaded_at)부터 지금까지.")
    max_age_seconds: int
    stale: bool = Field(description="age_seconds > max_age_seconds. stale이어도 값은 준다.")
    item_count: int
    join: TransportJoinStatus | None = Field(
        default=None,
        description=(
            "휴게소 유가 데이터셋만: 휴게소에 붙는 비율과 판정(ADR-136). 다른 데이터셋은 null."
        ),
    )


class FuelStationOut(FuelStationState):
    distance_m: float | None = Field(default=None, description="근처 검색일 때 중심에서의 거리.")


class RestAreaOut(RestAreaState):
    distance_m: float | None = Field(default=None, description="근처 검색일 때 중심에서의 거리.")
    fuel_prices: list[RestAreaFuelPriceState] = Field(
        default_factory=list,
        description=(
            "이 휴게소 주유소들의 최신 유가(ADR-136). 양방향 휴게소는 방향마다 "
            "한 행씩 둘 이상일 수 있다 — 각 행의 service_area_name 괄호가 행선지다. "
            "연결이 없거나 유가가 아직 적재 전이면 빈 배열."
        ),
    )


class HighwayIncidentOut(HighwayIncidentState):
    distance_m: float | None = Field(default=None, description="근처 검색일 때 중심에서의 거리.")


class AirportOut(AirportState):
    distance_m: float | None = Field(default=None, description="근처 검색일 때 중심에서의 거리.")


_OutT = TypeVar("_OutT", FuelStationOut, RestAreaOut, HighwayIncidentOut, AirportOut)


class FuelStationListData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FuelStationOut]
    truncated: bool = Field(description="근처·영역 검색이 limit에 닿았다(더 있을 수 있다).")
    freshness: TransportFreshness


class RestAreaListData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[RestAreaOut]
    truncated: bool
    freshness: TransportFreshness
    fuel_price_freshness: TransportFreshness | None = Field(
        description="휴게소 유가 데이터셋의 신선도. 아직 적재 전이면 null."
    )


class HighwayIncidentListData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[HighwayIncidentOut]
    truncated: bool
    freshness: TransportFreshness


class AirportListData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AirportOut]
    truncated: bool
    freshness: TransportFreshness


class FuelStationListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: FuelStationListData
    meta: Meta


class RestAreaListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: RestAreaListData
    meta: Meta


class HighwayIncidentListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: HighwayIncidentListData
    meta: Meta


class AirportListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: AirportListData
    meta: Meta


class PairedRestAreaFood(BaseModel):
    """주유소와 짝지은 휴게소의 먹거리(ADR-127). 신뢰도가 자동 하한 이상일 때만 실린다."""

    model_config = ConfigDict(extra="forbid")
    confidence: float = Field(ge=0.0, le=1.0)
    method: str = Field(
        description=(
            "짝 근거(name_direction·name_bidirectional·name_updown_nearest·name_single)."
        )
    )
    distance_m: float
    rest_area: RestAreaFoodState


class FuelStationDetailData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: FuelStationOut
    freshness: TransportFreshness
    rest_area_food: PairedRestAreaFood | None = Field(
        default=None,
        description=(
            "400 m 안 같은 방향 휴게소의 한국도로공사 메뉴 요약(ADR-127). "
            "고속도로 주유소가 아니거나 "
            "짝이 확실하지 않거나 먹거리 데이터셋을 읽지 못하면 null."
        ),
    )
    food_freshness: TransportFreshness | None = Field(
        default=None, description="휴게소 먹거리 데이터셋의 신선도. 아직 적재 전이면 null."
    )


class RestAreaDetailData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: RestAreaOut
    freshness: TransportFreshness
    fuel_price_freshness: TransportFreshness | None
    food: RestAreaFoodState | None = Field(
        default=None,
        description=(
            "한국도로공사 메뉴 요약과 표준 코드 연결(ADR-127). 연결하지 못했거나 먹거리 데이터셋을 "
            "읽지 못하면 null."
        ),
    )
    food_freshness: TransportFreshness | None = Field(
        default=None, description="휴게소 먹거리 데이터셋의 신선도. 아직 적재 전이면 null."
    )


class HighwayIncidentDetailData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: HighwayIncidentOut
    freshness: TransportFreshness


class AirportDetailData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: AirportOut
    freshness: TransportFreshness


class FuelStationDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: FuelStationDetailData
    meta: Meta


class RestAreaDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: RestAreaDetailData
    meta: Meta


class HighwayIncidentDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: HighwayIncidentDetailData
    meta: Meta


class AirportDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: AirportDetailData
    meta: Meta


class PriceHistoryPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_key: str
    product_code: str
    product_name: str | None
    price: float | None = Field(description="원/L. null이면 그때 판매하지 않았다(그대로 전한다).")
    provider_updated_at: AwareDatetime | None = Field(
        description="원천이 행마다 주지 않아 현재 항상 null이다(다른 시각으로 채우지 않는다)."
    )
    observed_at: AwareDatetime = Field(description="오피넷 갱신시각(없으면 처음 본 수집 시각).")
    collected_at: AwareDatetime | None = Field(
        description=(
            "원천이 행마다 주지 않아 현재 항상 null이다(응답 생성 시각으로 채우지 "
            "않는다). 페이지의 수집 시각은 history.source_collected_at이다."
        )
    )


class PriceHistoryBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["available", "unavailable"] = Field(
        description=(
            "unavailable이면 이 페이지를 읽지 못했다는 뜻이다 — has_more=false여도 이력의 끝이 "
            "아니다. 페이지를 이어 읽는 소비자는 매 페이지 status를 확인하고, unavailable이면 "
            "누적한 페이지를 완전한 이력으로 쓰지 않는다."
        )
    )
    reason: PriceHistoryUnavailableReason | None = Field(
        description=(
            "unavailable일 때 이유. disabled(Map 설정이 끔)·not_configured(transport 주소·토큰 "
            "없음) — 이 둘은 transport를 부르지 않았다. upstream_not_found(transport 404 — 없는 "
            "주유소·옛 버전·토큰·접속 주소)·upstream_unsupported(501)·request_rejected(transport "
            "422 — 조회 창 366일 초과·미래 until·변조되었거나 다른 조건의 cursor)·"
            "upstream_no_collection(transport 503 — 성공한 유가 수집 근거가 아직 없다)·"
            "upstream_timeout(timeout)·upstream_unavailable(그 밖의 5xx·연결 실패)·"
            "upstream_rejected(그 밖의 비-200)·upstream_contract(응답 모양이 다름 — 다른 "
            "station_key·요청과 다른 유종이나 창 밖의 행·유한하지 않은 가격·너무 큰 본문 포함). "
            "cursor 만료는 이유가 아니라 HTTP 409다."
        )
    )
    generated_at: AwareDatetime | None = Field(description="transport가 이 페이지를 만든 시각.")
    source_collected_at: AwareDatetime | None = Field(
        description=(
            "이 페이지 이력의 실제 수집 시각 중 가장 이른 값(빈 범위면 transport 마지막 성공 수집)."
        )
    )
    source_status: Literal["ok", "stale"] | None = Field(
        description=(
            "transport 유가 수집 상태(ok·stale). stale이어도 기존 이력은 준다. unavailable이면 "
            "null(성공한 수집 근거가 없으면 reason=upstream_no_collection)."
        )
    )
    has_more: bool = Field(
        description=(
            "다음 페이지가 있다(next_cursor로 읽는다). status=available일 때만 끝을 뜻한다 — "
            "unavailable이면 늘 false다."
        )
    )
    next_cursor: str | None = Field(
        description=(
            "다음 페이지 cursor(불투명, transport 발급·첫 페이지부터 15분 유효). cursor 인자로 "
            "보내며 product_code는 첫 페이지와 똑같이 보낸다(빼거나 바꾸면 request_rejected). "
            "since·until은 cursor가 창을 품으므로 빼도 되고, 보낸다면 첫 페이지와 같은 시각이어야 "
            "한다. meta.page.next_cursor와 같다."
        )
    )
    truncated: bool = Field(
        description="호환용 — has_more와 같다(deprecated, has_more·next_cursor를 쓴다)."
    )
    items: list[PriceHistoryPoint] = Field(
        description="observed_at 내림차순, 유종 합계 최대 limit행."
    )


class FuelStationPriceHistoryData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature_id: str
    natural_key: str
    current_prices: list[FuelPriceState]
    history: PriceHistoryBlock
    freshness: TransportFreshness


class FuelStationPriceHistoryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: FuelStationPriceHistoryData
    meta: Meta


class TransportDatasetStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str
    loaded: bool
    freshness: TransportFreshness | None
    error: str | None = Field(
        default=None, description="이 데이터셋만 읽지 못했을 때 이유(나머지는 그대로 보인다)."
    )


class TransportStatusData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store: Literal["ok"]
    datasets: list[TransportDatasetStatus]


class TransportStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: TransportStatusData
    meta: Meta


class NearBatchPoint(BaseModel):
    """묶음 근처 검색의 중심 하나."""

    model_config = ConfigDict(extra="forbid")

    lon: float = Field(ge=-180, le=180, description="중심 경도.")
    lat: float = Field(ge=-GEO_LAT_LIMIT, le=GEO_LAT_LIMIT, description="중심 위도.")


class NearBatchRequest(BaseModel):
    """``POST /{dataset}/near-batch`` 본문(T-READ-04)."""

    model_config = ConfigDict(extra="forbid")

    points: list[NearBatchPoint] = Field(
        min_length=1,
        max_length=MAX_NEAR_BATCH_POINTS,
        description="근처 검색 중심(최대 60곳). 같은 반경을 모든 중심에 쓴다.",
    )
    radius_m: float = Field(gt=0, le=MAX_RADIUS_M, description="근처 검색 반경(m, 최대 50 km).")
    limit: int = Field(
        default=DEFAULT_LIMIT,
        ge=1,
        le=MAX_LIMIT,
        description="중심 전체를 합쳐 가장 가까운 순으로 이 건수까지.",
    )


_NEAR_BATCH_RESPONSES: dict[int | str, dict[str, Any]] = {
    503: {
        "model": ProblemDetail,
        "description": (
            "TRANSPORT_STATE_UNAVAILABLE(Valkey 미설정·연결 실패) 또는 "
            "TRANSPORT_STATE_NOT_LOADED(아직 적재 전)."
        ),
    },
}


_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    409: {
        "model": ProblemDetail,
        "description": (
            "TRANSPORT_STATE_GENERATION_EXPIRED — cursor의 세대가 사라졌다. 처음부터 다시."
        ),
    },
    503: {
        "model": ProblemDetail,
        "description": (
            "TRANSPORT_STATE_UNAVAILABLE(Valkey 미설정·연결 실패) 또는 "
            "TRANSPORT_STATE_NOT_LOADED(아직 적재 전)."
        ),
    },
}
_DETAIL_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ProblemDetail, "description": "NOT_FOUND — 지금 세대에 그 feature_id가 없다."},
    503: _ERROR_RESPONSES[503],
}
_PRICE_HISTORY_RESPONSES: dict[int | str, dict[str, Any]] = {
    **_DETAIL_RESPONSES,
    409: {
        "model": ProblemDetail,
        "description": (
            "TRANSPORT_PRICE_HISTORY_CURSOR_EXPIRED — cursor를 보냈는데 transport 유가 수집 "
            "revision이 바뀌었거나 cursor(첫 페이지부터 15분)가 만료됐다. 누적한 이력 페이지를 "
            "버리고 cursor 없이 처음부터 다시 읽는다. 첫 페이지(cursor 없음)는 이 오류를 내지 "
            "않는다."
        ),
    },
}


# -- 공통 ----------------------------------------------------------------------


def _problem(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code, detail={"code": code, "message": message, "details": {}}
    )


@asynccontextmanager
async def _state_errors() -> AsyncIterator[None]:
    """store 예외 → 이 표면의 HTTP 오류."""
    try:
        yield
    except StateNotLoaded as exc:
        raise _problem(
            status.HTTP_503_SERVICE_UNAVAILABLE, "TRANSPORT_STATE_NOT_LOADED", str(exc)
        ) from exc
    except StateGenerationExpired as exc:
        raise _problem(
            status.HTTP_409_CONFLICT, "TRANSPORT_STATE_GENERATION_EXPIRED", str(exc)
        ) from exc
    except StateStoreError as exc:
        raise state_unavailable(str(exc)) from exc


def _join_status(meta: GenerationMeta) -> TransportJoinStatus:
    join = meta.join
    if join is None:
        return TransportJoinStatus(status="unavailable", reason="not_measured")
    status: Literal["ok", "degraded", "unavailable"] = "ok"
    reason: Literal["below_min_rate", "no_matches"] | None = None
    if join.matched == 0:
        status, reason = "unavailable", "no_matches"
    elif join.rate < join.min_rate:
        status, reason = "degraded", "below_min_rate"
    return TransportJoinStatus(
        status=status,
        reason=reason,
        total=join.total,
        matched=join.matched,
        ambiguous=join.ambiguous,
        unmatched=join.unmatched,
        rate=round(join.rate, 4),
        min_rate=join.min_rate,
        measured_at=join.measured_at,
    )


def _freshness(dataset: TransportStateDataset, meta: GenerationMeta) -> TransportFreshness:
    reference = meta.source_collected_at or meta.loaded_at
    age = max(0, int((datetime.now(UTC) - reference).total_seconds()))
    max_age = int(dataset.max_age.total_seconds())
    return TransportFreshness(
        dataset=dataset.name,
        generation=meta.generation,
        source_collected_at=meta.source_collected_at,
        loaded_at=meta.loaded_at,
        age_seconds=age,
        max_age_seconds=max_age,
        stale=age > max_age,
        item_count=meta.count,
        join=_join_status(meta) if dataset is DATASET_REST_AREA_FUEL_PRICES else None,
    )


def _encode_cursor(dataset: str, generation: str, after: str) -> str:
    raw = f"{dataset}|{generation}|{after}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str, *, dataset: str) -> tuple[str, str]:
    """cursor → ``(세대, 마지막 id)``. 다른 데이터셋의 cursor는 422다."""
    invalid = _problem(422, "VALIDATION_ERROR", "cursor가 올바르지 않다.")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
        owner, generation, after = decoded.decode().split("|", 2)
    except (ValueError, binascii.Error, UnicodeError) as exc:
        raise invalid from exc
    if owner != dataset or not generation or not after:
        raise invalid
    return generation, after


@dataclass(frozen=True, slots=True)
class _Query:
    cursor: str | None
    limit: int
    lon: float | None
    lat: float | None
    radius_m: float | None
    min_lon: float | None
    min_lat: float | None
    max_lon: float | None
    max_lat: float | None


def _query(
    cursor: Annotated[
        str | None,
        Query(min_length=1, max_length=256, description="직전 페이지 meta.page.next_cursor."),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    lon: Annotated[float | None, Query(ge=-180, le=180, description="근처 검색 중심 경도.")] = None,
    lat: Annotated[
        float | None,
        Query(ge=-GEO_LAT_LIMIT, le=GEO_LAT_LIMIT, description="근처 검색 중심 위도."),
    ] = None,
    radius_m: Annotated[
        float | None, Query(gt=0, le=MAX_RADIUS_M, description="근처 검색 반경(m, 최대 50 km).")
    ] = None,
    min_lon: Annotated[float | None, Query(ge=-180, le=180)] = None,
    min_lat: Annotated[float | None, Query(ge=-GEO_LAT_LIMIT, le=GEO_LAT_LIMIT)] = None,
    max_lon: Annotated[float | None, Query(ge=-180, le=180)] = None,
    max_lat: Annotated[float | None, Query(ge=-GEO_LAT_LIMIT, le=GEO_LAT_LIMIT)] = None,
) -> _Query:
    near = (lon, lat, radius_m)
    box = (min_lon, min_lat, max_lon, max_lat)
    if any(v is not None for v in near) and not all(v is not None for v in near):
        raise _problem(422, "VALIDATION_ERROR", "근처 검색에는 lon·lat·radius_m이 모두 필요하다.")
    if any(v is not None for v in box) and not all(v is not None for v in box):
        raise _problem(
            422,
            "VALIDATION_ERROR",
            "영역 검색에는 min_lon·min_lat·max_lon·max_lat이 모두 필요하다.",
        )
    if lon is not None and min_lon is not None:
        raise _problem(422, "VALIDATION_ERROR", "근처 검색과 영역 검색은 함께 쓸 수 없다.")
    if cursor is not None and (lon is not None or min_lon is not None):
        raise _problem(
            422, "VALIDATION_ERROR", "cursor는 목록 순회에만 쓴다(근처·영역 검색은 cursor가 없다)."
        )
    if min_lon is not None:
        assert min_lat is not None
        assert max_lon is not None
        assert max_lat is not None
        if min_lon > max_lon or min_lat > max_lat:
            raise _problem(422, "VALIDATION_ERROR", "영역은 min ≤ max여야 한다.")
        # 크기 검사도 store를 건드리기 전에 한다 — Valkey가 꺼져 있어도 잘못된 요청은 422다.
        _, _, width, height = bbox_search_box(min_lon, min_lat, max_lon, max_lat)
        if width > MAX_BBOX_SIDE_M * _BOX_MARGIN or height > MAX_BBOX_SIDE_M * _BOX_MARGIN:
            raise _problem(422, "VALIDATION_ERROR", "영역 한 변은 1,000 km 이하여야 한다.")
    return _Query(cursor, limit, lon, lat, radius_m, min_lon, min_lat, max_lon, max_lat)


QueryDep = Annotated[_Query, Depends(_query)]


def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * _EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def bbox_search_box(
    min_lon: float, min_lat: float, max_lon: float, max_lat: float
) -> tuple[float, float, float, float]:
    """bbox를 덮는 ``BYBOX`` 상자 ``(center_lon, center_lat, width_m, height_m)``(ADR-114 D6).

    폭은 적도에 가장 가까운 bbox 위도에서 잰다(경도 1도가 그 위도에서 가장 넓다) — 중심 위도에서
    재면 적도 쪽 모서리가 상자 밖으로 빠진다. 높이는 위도 차. 둘 다 2% 여유를 둔다.
    """
    widest_lat = 0.0 if min_lat <= 0.0 <= max_lat else min(abs(min_lat), abs(max_lat))
    width = _haversine_m(min_lon, widest_lat, max_lon, widest_lat)
    height = _haversine_m(min_lon, min_lat, min_lon, max_lat)
    center_lon = (min_lon + max_lon) / 2
    center_lat = (min_lat + max_lat) / 2
    return center_lon, center_lat, max(width * _BOX_MARGIN, 1.0), max(height * _BOX_MARGIN, 1.0)


def _parse_values(
    model: type[_OutT], ids: Sequence[str], raw: Sequence[bytes | None]
) -> list[_OutT]:
    items: list[_OutT] = []
    for feature_id, value in zip(ids, raw, strict=True):
        if value is None:
            # 세대 키는 불변이다 — id 목록에 있고 값이 없으면 저장소가 깨졌다.
            raise state_unavailable(f"상태 값이 없다: {feature_id}")
        try:
            items.append(model.model_validate_json(value))
        except ValidationError as exc:
            raise state_unavailable(f"상태 값 모양이 다르다: {feature_id}") from exc
    return items


def _in_box(item: _OutT, query: _Query) -> bool:
    coord = item.coord
    assert query.min_lon is not None
    assert query.max_lon is not None
    assert query.min_lat is not None
    assert query.max_lat is not None
    return (
        coord is not None
        and query.min_lon <= coord.lon <= query.max_lon
        and query.min_lat <= coord.lat <= query.max_lat
    )


@dataclass(frozen=True, slots=True)
class _Listing(Generic[_OutT]):
    items: list[_OutT]
    truncated: bool
    next_cursor: str | None
    meta: GenerationMeta


async def _list(
    store: ValkeyStateStore,
    dataset: TransportStateDataset,
    model: type[_OutT],
    query: _Query,
) -> _Listing[_OutT]:
    async with _state_errors():
        if query.cursor is not None:
            generation, after = _decode_cursor(query.cursor, dataset=dataset.name)
            meta = await store.readable_meta(dataset.name, generation)
        else:
            meta = await store.current_meta(dataset.name)
            generation, after = meta.generation, ""
        if query.lon is not None:
            assert query.lat is not None
            assert query.radius_m is not None
            hits = await store.nearby(
                dataset.name,
                generation,
                lon=query.lon,
                lat=query.lat,
                radius_m=query.radius_m,
                count=query.limit + 1,
            )
            truncated = len(hits) > query.limit
            hits = hits[: query.limit]
            ids = [feature_id for feature_id, _ in hits]
            items = _parse_values(model, ids, await store.get_values(dataset.name, generation, ids))
            items = [
                item.model_copy(update={"distance_m": round(distance, 1)})
                for item, (_, distance) in zip(items, hits, strict=True)
            ]
            return _Listing(items, truncated, None, meta)
        if query.min_lon is not None:
            assert query.min_lat is not None
            assert query.max_lon is not None
            assert query.max_lat is not None
            center_lon, center_lat, width, height = bbox_search_box(
                query.min_lon, query.min_lat, query.max_lon, query.max_lat
            )
            ids = await store.within_box(
                dataset.name,
                generation,
                center_lon=center_lon,
                center_lat=center_lat,
                width_m=width,
                height_m=height,
                count=query.limit + 1,
            )
            truncated = len(ids) > query.limit
            ids = ids[: query.limit]
            items = _parse_values(model, ids, await store.get_values(dataset.name, generation, ids))
            return _Listing([item for item in items if _in_box(item, query)], truncated, None, meta)
        ids, has_more = await store.page_ids(
            dataset.name, generation, after=after or None, limit=query.limit
        )
        raw_values = await store.get_values(dataset.name, generation, ids)
        if query.cursor is not None:
            # 읽는 사이 grace가 끝나 세대가 사라졌으면 빈 페이지가 "끝"으로, 빠진 값이 "저장소 깨짐"
            # 으로 보인다 — 값을 풀기 전에 세대를 다시 확인해 409로 알린다.
            await store.generation_meta(dataset.name, generation)
        items = _parse_values(model, ids, raw_values)
        next_cursor = (
            _encode_cursor(dataset.name, generation, ids[-1]) if has_more and ids else None
        )
        return _Listing(items, False, next_cursor, meta)


async def _near_batch(
    store: ValkeyStateStore,
    dataset: TransportStateDataset,
    model: type[_OutT],
    body: NearBatchRequest,
) -> _Listing[_OutT]:
    """중심 여러 곳의 근처를 한 세대에서 — 거리는 가장 가까운 중심까지(T-READ-04)."""
    async with _state_errors():
        meta, hits = await store.nearby_many(
            dataset.name,
            points=[(point.lon, point.lat) for point in body.points],
            radius_m=body.radius_m,
            count=body.limit + 1,
        )
        truncated = len(hits) > body.limit
        hits = hits[: body.limit]
        ids = [feature_id for feature_id, _ in hits]
        raw = await store.get_values(dataset.name, meta.generation, ids)
    items = _parse_values(model, ids, raw)
    items = [
        item.model_copy(update={"distance_m": round(distance, 1)})
        for item, (_, distance) in zip(items, hits, strict=True)
    ]
    return _Listing(items, truncated, None, meta)


async def _detail(
    store: ValkeyStateStore,
    dataset: TransportStateDataset,
    model: type[_OutT],
    feature_id: str,
) -> tuple[_OutT, GenerationMeta]:
    async with _state_errors():
        meta = await store.current_meta(dataset.name)
        raw = await store.get_values(dataset.name, meta.generation, [feature_id])
    if raw[0] is None:
        raise _problem(404, "NOT_FOUND", f"{dataset.name}에 {feature_id}가 없다.")
    return _parse_values(model, [feature_id], raw)[0], meta


async def _rest_area_detail(
    store: ValkeyStateStore, feature_id: str
) -> tuple[RestAreaOut, GenerationMeta]:
    """휴게소 한 곳. 없으면 옛 id 별칭(lookup)으로 지금 휴게소를 찾는다(ADR-136).

    원천이 노선·방향을 채운 뒤 휴게소 자연키가 한 번 ``이름::::`` → ``이름::노선::방향``으로 바뀌어
    상태 id도 바뀐다. 세대는 옛 id를 lookup 별칭으로 들고 있어, 옛 id로 물어도 같은 휴게소를 준다
    (응답의 ``feature_id``는 지금 id다).
    """
    dataset = DATASET_REST_AREAS
    async with _state_errors():
        meta = await store.current_meta(dataset.name)
        raw = await store.get_values(dataset.name, meta.generation, [feature_id])
        resolved = feature_id
        if raw[0] is None:
            [alias] = await store.lookup(dataset.name, meta.generation, [feature_id])
            if alias is not None:
                resolved = alias
                raw = await store.get_values(dataset.name, meta.generation, [alias])
    if raw[0] is None:
        raise _problem(404, "NOT_FOUND", f"{dataset.name}에 {feature_id}가 없다.")
    return _parse_values(RestAreaOut, [resolved], raw)[0], meta


async def _attach_rest_area_prices(
    store: ValkeyStateStore, areas: list[RestAreaOut]
) -> tuple[list[RestAreaOut], TransportFreshness | None]:
    """휴게소에 휴게소 유가를 붙인다(D1, ADR-136).

    휴게소 값의 ``fuel_link.station_codes``(0615 표준 코드)를 유가 세대의
    lookup(표준 코드 → 유가 id)으로 찾는다. 연결은 휴게소 적재 job이 정해 둔다 — 여기서는
    이름을 맞추지 않는다. 유가 데이터셋이 없거나 읽지 못하면 휴게소는 그대로 주고 유가만
    비운다(D6 — 휴게소 응답을 막지 않는다).
    """
    dataset = DATASET_REST_AREA_FUEL_PRICES
    codes_by_area = [
        list(area.fuel_link.station_codes) if area.fuel_link is not None else []
        for area in areas
    ]
    codes = sorted({code for area_codes in codes_by_area for code in area_codes})
    try:
        meta = await store.current_meta(dataset.name)
        price_ids = await store.lookup(dataset.name, meta.generation, codes) if codes else []
        id_by_code = {
            code: price_id for code, price_id in zip(codes, price_ids, strict=True) if price_id
        }
        wanted = sorted(set(id_by_code.values()))
        values = await store.get_values(dataset.name, meta.generation, wanted) if wanted else []
    except StateNotLoaded:
        return areas, None
    except StateStoreError:
        _LOGGER.warning("휴게소 유가 데이터셋을 읽지 못해 유가 없이 응답한다.")
        return areas, None
    prices: dict[str, RestAreaFuelPriceState] = {}
    for price_id, value in zip(wanted, values, strict=True):
        if value is None:
            continue
        try:
            prices[price_id] = RestAreaFuelPriceState.model_validate_json(value)
        except ValidationError:
            _LOGGER.warning("휴게소 유가 값 모양이 다르다: %s", price_id)
    attached: list[RestAreaOut] = []
    for area, area_codes in zip(areas, codes_by_area, strict=True):
        found = [
            prices[id_by_code[code]]
            for code in area_codes
            if code in id_by_code and id_by_code[code] in prices
        ]
        attached.append(area.model_copy(update={"fuel_prices": found}) if found else area)
    return attached, _freshness(dataset, meta)


async def _rest_area_food(
    store: ValkeyStateStore, feature_id: str
) -> tuple[RestAreaFoodState | None, TransportFreshness | None]:
    """휴게소 하나의 먹거리(ADR-127).

    데이터셋이 없거나 읽지 못하면 휴게소 응답은 그대로 둔다(D6).
    """
    dataset = DATASET_REST_AREA_FOOD
    try:
        meta = await store.current_meta(dataset.name)
        raw = await store.get_values(dataset.name, meta.generation, [feature_id])
    except StateNotLoaded:
        return None, None
    except StateStoreError:
        _LOGGER.warning("휴게소 먹거리 데이터셋을 읽지 못해 먹거리 없이 응답한다.")
        return None, None
    return _parse_food(raw[0], feature_id), _freshness(dataset, meta)


def _parse_food(value: bytes | str | None, feature_id: str) -> RestAreaFoodState | None:
    """먹거리 값. 서비스 응답에는 자동 짝 주유소만 남긴다 — 검토 짝은 관리자 목록에만(ADR-127)."""
    if value is None:
        return None
    try:
        food = RestAreaFoodState.model_validate_json(value)
    except ValidationError:
        _LOGGER.warning("휴게소 먹거리 값 모양이 다르다: %s", feature_id)
        return None
    if food.feature_id != feature_id:
        _LOGGER.warning("휴게소 먹거리의 상태 ID가 조회 키와 다르다.")
        return None
    return food.model_copy(
        update={"stations": [station for station in food.stations if station.automatic]}
    )


async def _paired_rest_area_food(
    store: ValkeyStateStore, station: FuelStationOut
) -> tuple[PairedRestAreaFood | None, TransportFreshness | None]:
    """주유소와 자동으로 짝지은 휴게소의 먹거리(ADR-127).

    짝은 적재 job이 전체 주유소·휴게소를 한 번에 보고 일대일로 정해 둔다(``pair_stations``).
    여기서는
    먹거리 세대의 lookup(주유소 feature_id → 휴게소 feature_id)으로 찾기만 한다. 자동 하한 미만 짝은
    lookup에 없다 — 관리자 검토 목록(``/v1/ops/rest-area-food/review``)에만 나온다.
    """
    dataset = DATASET_REST_AREA_FOOD
    try:
        meta = await store.current_meta(dataset.name)
        [rest_area_id] = await store.lookup(dataset.name, meta.generation, [station.feature_id])
        raw = (
            await store.get_values(dataset.name, meta.generation, [rest_area_id])
            if rest_area_id is not None
            else [None]
        )
    except StateNotLoaded:
        return None, None
    except StateStoreError:
        _LOGGER.warning("휴게소 먹거리 데이터셋을 읽지 못해 주유소 먹거리 없이 응답한다.")
        return None, None
    freshness = _freshness(dataset, meta)
    food = _parse_food(raw[0], rest_area_id or station.feature_id)
    pair = next(
        (
            entry
            for entry in (food.stations if food is not None else [])
            if entry.feature_id == station.feature_id and entry.automatic
        ),
        None,
    )
    if food is None or pair is None:
        return None, freshness
    return (
        PairedRestAreaFood(
            confidence=pair.confidence,
            method=pair.method,
            distance_m=pair.distance_m,
            rest_area=food,
        ),
        freshness,
    )


FeatureIdPath = Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_\-]+$")]


# -- 주유소 --------------------------------------------------------------------


@service_router.get(
    "/fuel-stations",
    response_model=FuelStationListResponse,
    summary="주유소 + 유종별 최신가 (목록·근처·영역)",
    responses=_ERROR_RESPONSES,
)
async def list_fuel_stations(
    request: Request, query: QueryDep, store: StoreDep
) -> FuelStationListResponse:
    started_at = perf_counter()
    listing = await _list(store, DATASET_FUEL_STATIONS, FuelStationOut, query)
    return FuelStationListResponse(
        data=FuelStationListData(
            items=listing.items,
            truncated=listing.truncated,
            freshness=_freshness(DATASET_FUEL_STATIONS, listing.meta),
        ),
        meta=make_meta(
            request, started_at=started_at, page_size=query.limit, next_cursor=listing.next_cursor
        ),
    )


@service_router.post(
    "/fuel-stations/near-batch",
    response_model=FuelStationListResponse,
    summary="주유소 묶음 근처 검색 (중심 최대 60곳, 한 세대)",
    responses=_NEAR_BATCH_RESPONSES,
)
async def near_batch_fuel_stations(
    request: Request, body: NearBatchRequest, store: StoreDep
) -> FuelStationListResponse:
    started_at = perf_counter()
    listing = await _near_batch(store, DATASET_FUEL_STATIONS, FuelStationOut, body)
    return FuelStationListResponse(
        data=FuelStationListData(
            items=listing.items,
            truncated=listing.truncated,
            freshness=_freshness(DATASET_FUEL_STATIONS, listing.meta),
        ),
        meta=make_meta(request, started_at=started_at, page_size=body.limit),
    )


@service_router.get(
    "/fuel-stations/{feature_id}",
    response_model=FuelStationDetailResponse,
    summary="주유소 한 곳",
    responses=_DETAIL_RESPONSES,
)
async def get_fuel_station(
    request: Request, store: StoreDep, feature_id: FeatureIdPath
) -> FuelStationDetailResponse:
    started_at = perf_counter()
    item, meta = await _detail(store, DATASET_FUEL_STATIONS, FuelStationOut, feature_id)
    food, food_freshness = await _paired_rest_area_food(store, item)
    return FuelStationDetailResponse(
        data=FuelStationDetailData(
            item=item,
            freshness=_freshness(DATASET_FUEL_STATIONS, meta),
            rest_area_food=food,
            food_freshness=food_freshness,
        ),
        meta=make_meta(request, started_at=started_at),
    )


@service_router.get(
    "/fuel-stations/{feature_id}/price-history",
    response_model=FuelStationPriceHistoryResponse,
    summary="주유소 현재가 + 가격 추이(transport에서 요청 시 읽음)",
    responses=_PRICE_HISTORY_RESPONSES,
)
async def get_fuel_station_price_history(
    request: Request,
    store: StoreDep,
    feature_id: FeatureIdPath,
    product_code: Annotated[
        str | None,
        Query(
            min_length=1, max_length=20, description="오피넷 유종 코드(B027·D047·B034·C004·K015)."
        ),
    ] = None,
    since: Annotated[
        AwareDatetime | None,
        Query(description="이 시각 이상(observed_at). 없으면 until(또는 지금) 30일 전."),
    ] = None,
    until: Annotated[
        AwareDatetime | None,
        Query(description="이 시각 이하(observed_at). 없으면 지금. 미래·366일 넘는 창은 거부된다."),
    ] = None,
    limit: Annotated[
        int, Query(ge=1, le=1000, description="한 페이지의 전체 행 수(유종 합계).")
    ] = 200,
    cursor: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=4096,
            description=(
                "이전 응답의 history.next_cursor(불투명). product_code는 첫 페이지와 똑같이, "
                "since·until은 빼거나 첫 페이지와 같게 보낸다. 409 "
                "TRANSPORT_PRICE_HISTORY_CURSOR_EXPIRED면 받은 페이지를 버리고 cursor 없이 다시 "
                "시작한다."
            ),
        ),
    ] = None,
) -> FuelStationPriceHistoryResponse:
    started_at = perf_counter()
    if since is not None and until is not None and since > until:
        raise _problem(422, "VALIDATION_ERROR", "since는 until보다 늦을 수 없다.")
    item, meta = await _detail(store, DATASET_FUEL_STATIONS, FuelStationOut, feature_id)
    outcome = await fetch_price_history(
        KorTravelMapSettings(),
        item.natural_key,
        request=PriceHistoryRequest(
            product_code=product_code, since=since, until=until, limit=limit, cursor=cursor
        ),
    )
    if outcome.cursor_expired:
        raise _problem(
            status.HTTP_409_CONFLICT,
            "TRANSPORT_PRICE_HISTORY_CURSOR_EXPIRED",
            "transport 유가 수집이 바뀌었거나 cursor가 만료됐다. 받은 이력 페이지를 버리고 cursor "
            "없이 첫 페이지부터 다시 읽는다.",
        )
    if outcome.history is not None:
        points = [
            PriceHistoryPoint(
                product_key=OPINET_PRODUCT_KEY_MAP.get(
                    point.product_code, point.product_code.lower()
                ),
                product_code=point.product_code,
                product_name=OPINET_PRODUCT_NAME_KO.get(
                    OPINET_PRODUCT_KEY_MAP.get(point.product_code, "")
                ),
                price=float(point.price) if point.price is not None else None,
                provider_updated_at=point.provider_updated_at,
                observed_at=point.observed_at,
                collected_at=point.collected_at,
            )
            for point in outcome.history.items
        ]
        history = PriceHistoryBlock(
            status="available",
            reason=None,
            generated_at=outcome.history.generated_at,
            source_collected_at=outcome.history.source_collected_at,
            source_status=outcome.history.source_status,
            has_more=outcome.history.has_more,
            next_cursor=outcome.history.next_cursor,
            truncated=outcome.history.has_more,
            items=points,
        )
    else:
        history = PriceHistoryBlock(
            status="unavailable",
            reason=outcome.reason,
            generated_at=None,
            source_collected_at=None,
            source_status=None,
            has_more=False,
            next_cursor=None,
            truncated=False,
            items=[],
        )
    return FuelStationPriceHistoryResponse(
        data=FuelStationPriceHistoryData(
            feature_id=item.feature_id,
            natural_key=item.natural_key,
            current_prices=list(item.prices),
            history=history,
            freshness=_freshness(DATASET_FUEL_STATIONS, meta),
        ),
        meta=make_meta(
            request, started_at=started_at, page_size=limit, next_cursor=history.next_cursor
        ),
    )


# -- 휴게소 --------------------------------------------------------------------


@service_router.get(
    "/rest-areas",
    response_model=RestAreaListResponse,
    summary="고속도로 휴게소 + 휴게소 유가 (목록·근처·영역)",
    responses=_ERROR_RESPONSES,
)
async def list_rest_areas(
    request: Request, query: QueryDep, store: StoreDep
) -> RestAreaListResponse:
    started_at = perf_counter()
    listing = await _list(store, DATASET_REST_AREAS, RestAreaOut, query)
    items, price_freshness = await _attach_rest_area_prices(store, listing.items)
    return RestAreaListResponse(
        data=RestAreaListData(
            items=items,
            truncated=listing.truncated,
            freshness=_freshness(DATASET_REST_AREAS, listing.meta),
            fuel_price_freshness=price_freshness,
        ),
        meta=make_meta(
            request, started_at=started_at, page_size=query.limit, next_cursor=listing.next_cursor
        ),
    )


@service_router.get(
    "/rest-areas/{feature_id}",
    response_model=RestAreaDetailResponse,
    summary="휴게소 한 곳",
    responses=_DETAIL_RESPONSES,
)
async def get_rest_area(
    request: Request, store: StoreDep, feature_id: FeatureIdPath
) -> RestAreaDetailResponse:
    started_at = perf_counter()
    item, meta = await _rest_area_detail(store, feature_id)
    items, price_freshness = await _attach_rest_area_prices(store, [item])
    food, food_freshness = await _rest_area_food(store, item.feature_id)
    return RestAreaDetailResponse(
        data=RestAreaDetailData(
            item=items[0],
            freshness=_freshness(DATASET_REST_AREAS, meta),
            fuel_price_freshness=price_freshness,
            food=food,
            food_freshness=food_freshness,
        ),
        meta=make_meta(request, started_at=started_at),
    )


# -- 돌발 ----------------------------------------------------------------------


@service_router.get(
    "/highway-incidents",
    response_model=HighwayIncidentListResponse,
    summary="고속도로 활성 돌발 (목록·근처·영역)",
    responses=_ERROR_RESPONSES,
)
async def list_highway_incidents(
    request: Request, query: QueryDep, store: StoreDep
) -> HighwayIncidentListResponse:
    started_at = perf_counter()
    listing = await _list(store, DATASET_HIGHWAY_INCIDENTS, HighwayIncidentOut, query)
    return HighwayIncidentListResponse(
        data=HighwayIncidentListData(
            items=listing.items,
            truncated=listing.truncated,
            freshness=_freshness(DATASET_HIGHWAY_INCIDENTS, listing.meta),
        ),
        meta=make_meta(
            request, started_at=started_at, page_size=query.limit, next_cursor=listing.next_cursor
        ),
    )


@service_router.post(
    "/highway-incidents/near-batch",
    response_model=HighwayIncidentListResponse,
    summary="고속도로 활성 돌발 묶음 근처 검색 (중심 최대 60곳, 한 세대)",
    responses=_NEAR_BATCH_RESPONSES,
)
async def near_batch_highway_incidents(
    request: Request, body: NearBatchRequest, store: StoreDep
) -> HighwayIncidentListResponse:
    started_at = perf_counter()
    listing = await _near_batch(store, DATASET_HIGHWAY_INCIDENTS, HighwayIncidentOut, body)
    return HighwayIncidentListResponse(
        data=HighwayIncidentListData(
            items=listing.items,
            truncated=listing.truncated,
            freshness=_freshness(DATASET_HIGHWAY_INCIDENTS, listing.meta),
        ),
        meta=make_meta(request, started_at=started_at, page_size=body.limit),
    )


@service_router.get(
    "/highway-incidents/{feature_id}",
    response_model=HighwayIncidentDetailResponse,
    summary="활성 돌발 한 건",
    responses=_DETAIL_RESPONSES,
)
async def get_highway_incident(
    request: Request, store: StoreDep, feature_id: FeatureIdPath
) -> HighwayIncidentDetailResponse:
    started_at = perf_counter()
    item, meta = await _detail(store, DATASET_HIGHWAY_INCIDENTS, HighwayIncidentOut, feature_id)
    return HighwayIncidentDetailResponse(
        data=HighwayIncidentDetailData(
            item=item, freshness=_freshness(DATASET_HIGHWAY_INCIDENTS, meta)
        ),
        meta=make_meta(request, started_at=started_at),
    )


# -- 공항 ----------------------------------------------------------------------


@service_router.get(
    "/airports",
    response_model=AirportListResponse,
    summary="국내 운영 공항 (목록·근처·영역)",
    responses=_ERROR_RESPONSES,
)
async def list_airports(request: Request, query: QueryDep, store: StoreDep) -> AirportListResponse:
    started_at = perf_counter()
    listing = await _list(store, DATASET_AIRPORTS, AirportOut, query)
    return AirportListResponse(
        data=AirportListData(
            items=listing.items,
            truncated=listing.truncated,
            freshness=_freshness(DATASET_AIRPORTS, listing.meta),
        ),
        meta=make_meta(
            request, started_at=started_at, page_size=query.limit, next_cursor=listing.next_cursor
        ),
    )


@service_router.get(
    "/airports/{feature_id}",
    response_model=AirportDetailResponse,
    summary="공항 한 곳",
    responses=_DETAIL_RESPONSES,
)
async def get_airport(
    request: Request, store: StoreDep, feature_id: FeatureIdPath
) -> AirportDetailResponse:
    started_at = perf_counter()
    item, meta = await _detail(store, DATASET_AIRPORTS, AirportOut, feature_id)
    return AirportDetailResponse(
        data=AirportDetailData(item=item, freshness=_freshness(DATASET_AIRPORTS, meta)),
        meta=make_meta(request, started_at=started_at),
    )


# -- 상태 ----------------------------------------------------------------------


@service_router.get(
    "/status",
    response_model=TransportStatusResponse,
    summary="Valkey 연결과 데이터셋별 신선도",
    responses={503: _ERROR_RESPONSES[503]},
)
async def get_transport_state_status(
    request: Request, store: StoreDep
) -> TransportStatusResponse:
    started_at = perf_counter()
    datasets: list[TransportDatasetStatus] = []
    async with _state_errors():
        await store.ping()
        for dataset in TRANSPORT_STATE_DATASETS:
            try:
                meta = await store.current_meta(dataset.name)
            except StateNotLoaded:
                datasets.append(
                    TransportDatasetStatus(dataset=dataset.name, loaded=False, freshness=None)
                )
                continue
            except StateStoreError as exc:
                datasets.append(
                    TransportDatasetStatus(
                        dataset=dataset.name, loaded=False, freshness=None, error=str(exc)
                    )
                )
                continue
            datasets.append(
                TransportDatasetStatus(
                    dataset=dataset.name, loaded=True, freshness=_freshness(dataset, meta)
                )
            )
    return TransportStatusResponse(
        data=TransportStatusData(store="ok", datasets=datasets),
        meta=make_meta(request, started_at=started_at),
    )
