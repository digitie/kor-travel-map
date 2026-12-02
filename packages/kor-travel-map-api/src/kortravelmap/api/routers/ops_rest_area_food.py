"""``GET /v1/ops/rest-area-food/review`` — 휴게소 먹거리 연결·주유소 짝 검토 목록 (ADR-127).

휴게소 ↔ 한국도로공사 표준 코드 연결과 고속도로 주유소 ↔ 휴게소 짝은 규칙으로 자동 판정한다
(``providers.rest_area_food``). 자동으로 쓰지 않는 것만 여기서 본다 — 고치는 길은 규칙(코드)이고,
사람이 값을 덮어쓰는 저장소는 두지 않는다(소유자 결정 2026-11-27: "decide simply").

- ``unlinked_rest_areas``: 휴게소 상태(``transport.rest_areas``)에 있는데 먹거리 상태
  (``transport.rest_area_food``)에 없는 휴게소. 이름이 한국도로공사 표기와 다르거나 같은 이름이
  둘 이상이다.
- ``station_pairs``: 적재 job이 정해 둔 주유소 짝(``RestAreaFoodState.stations``, 일대일로 다듬은
  결과 — 주유소 상세와 같은 판정). ``automatic=false``가 검토 대상이다(PinVi에는 보이지 않는다).
  ``include_automatic=true``면 자동 짝도 함께 준다.
- ``fuel_link_reviews``: 휴게소 주유소 연결(``RestAreaState.fuel_link``, ADR-136)에
  검토 후보가 남은 휴게소 — 모호하거나(``ambiguous``), 노선 코드가 다르거나
  (``route_conflict``), 다른 휴게소와 주유소를 다퉜다(``shared_station``). 자동 연결이지만
  다툰 코드가 빠진 휴게소도 후보와 함께 나온다.
- ``unlinked_fuel_prices``: 유가 상태(``transport.rest_area_fuel_prices``)에 있는데 어느
  휴게소의 자동 연결에도 없는 주유소. 휴게소가 없는 단독 주유소(수도권제1순환선
  "성남(구리)" 등)가 정상적으로 여기 남는다.

값은 Valkey 지금 세대만 읽는다(PG를 읽지 않는다). 유가 세대가 아직 없으면 ``unlinked_fuel_prices``는
비어 있다.
"""

from __future__ import annotations

import logging
from time import perf_counter
from typing import Annotated, TypeVar

from fastapi import APIRouter, Depends, Query, Request
from kortravelmap.dto.transport_state import (
    RestAreaFoodState,
    RestAreaFuelPriceState,
    RestAreaState,
)
from kortravelmap.infra.valkey_state import StateNotLoaded, StateStoreError, ValkeyStateStore
from kortravelmap.providers.kor_travel_transport_state import (
    DATASET_REST_AREA_FOOD,
    DATASET_REST_AREA_FUEL_PRICES,
    DATASET_REST_AREAS,
)
from kortravelmap.providers.rest_area_food import (
    REST_AREA_FUEL_AUTO_METHODS,
    STATION_PAIR_AUTO_CONFIDENCE,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from kortravelmap.api.response import Meta, make_meta
from kortravelmap.api.transport_state_service import get_state_store, state_unavailable

__all__ = ["router"]

router = APIRouter(prefix="/ops/rest-area-food", tags=["ops"])
_LOGGER = logging.getLogger(__name__)

StoreDep = Annotated[ValkeyStateStore, Depends(get_state_store)]
ModelT = TypeVar("ModelT", bound=BaseModel)


class UnlinkedRestArea(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feature_id: str
    name: str
    natural_key: str


class StationPairReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    station_feature_id: str
    station_name: str
    rest_area_feature_id: str
    rest_area_name: str
    distance_m: float
    confidence: float
    method: str
    automatic: bool


class FuelLinkReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feature_id: str
    name: str
    natural_key: str
    method: str
    station_codes: list[str] = Field(description="자동으로 붙인 0615 표준 코드(없으면 빈 배열).")
    candidates: list[str] = Field(description="붙이지 않은 검토 후보 0615 표준 코드.")


class UnlinkedFuelPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feature_id: str
    service_area_code: str
    std_rest_code: str | None
    service_area_name: str | None
    route_name: str | None


class RestAreaFoodReviewData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rest_area_count: int
    linked_count: int
    unlinked_rest_areas: list[UnlinkedRestArea]
    station_count: int = Field(description="휴게소 400 m 안 주유소 수(짝 후보가 있는 주유소).")
    automatic_count: int
    auto_confidence: float = Field(description="자동 하한. 이 미만은 PinVi에 보이지 않는다.")
    station_pairs: list[StationPairReview]
    fuel_linked_count: int = Field(
        description="휴게소 주유소가 하나 이상 자동으로 붙은 휴게소 수(ADR-136)."
    )
    fuel_link_reviews: list[FuelLinkReview] = Field(
        description="휴게소 주유소 연결을 사람이 볼 휴게소(후보가 있는데 자동으로 쓰지 않은 것)."
    )
    fuel_price_count: int = Field(description="유가 상태의 주유소 수(세대가 없으면 0).")
    fuel_price_error: str | None = Field(
        default=None,
        description="유가 세대를 읽지 못했을 때 이유(그때 유가 목록은 비어 있다). 정상이면 null.",
    )
    unlinked_fuel_prices: list[UnlinkedFuelPrice] = Field(
        description="어느 휴게소에도 자동으로 붙지 않은 유가 주유소."
    )


class RestAreaFoodReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: RestAreaFoodReviewData
    meta: Meta


@router.get(
    "/review",
    response_model=RestAreaFoodReviewResponse,
    summary="휴게소 먹거리 연결·주유소 짝·휴게소 유가 연결 검토 목록 (ADR-127·ADR-136)",
)
async def rest_area_food_review(
    request: Request,
    store: StoreDep,
    include_automatic: Annotated[
        bool, Query(description="자동으로 쓰는 짝도 함께 준다.")
    ] = False,
) -> RestAreaFoodReviewResponse:
    started_at = perf_counter()
    try:
        areas = await _all(store, DATASET_REST_AREAS.name, RestAreaState)
        foods = await _all(store, DATASET_REST_AREA_FOOD.name, RestAreaFoodState)
    except StateNotLoaded as exc:
        raise state_unavailable(str(exc)) from exc
    except StateStoreError as exc:
        raise state_unavailable(str(exc)) from exc
    prices: dict[str, RestAreaFuelPriceState] = {}
    fuel_price_error: str | None = None
    try:
        prices = await _all(store, DATASET_REST_AREA_FUEL_PRICES.name, RestAreaFuelPriceState)
    except StateNotLoaded:
        pass
    except StateStoreError as exc:
        # 유가 세대만 읽지 못하면 먹거리·연결 검토는 그대로 준다(유가 목록만 비고 이유를 싣는다).
        _LOGGER.warning("휴게소 유가 세대를 읽지 못해 유가 없이 검토 목록을 준다: %s", exc)
        fuel_price_error = str(exc)
    pairs = [
        StationPairReview(
            station_feature_id=station.feature_id,
            station_name=station.name,
            rest_area_feature_id=food.feature_id,
            rest_area_name=food.rest_area_name,
            distance_m=station.distance_m,
            confidence=station.confidence,
            method=station.method,
            automatic=station.automatic,
        )
        for food in foods.values()
        for station in food.stations
    ]
    automatic = sum(1 for pair in pairs if pair.automatic)
    shown = pairs if include_automatic else [pair for pair in pairs if not pair.automatic]
    shown.sort(key=lambda pair: (pair.automatic, pair.confidence, pair.station_name))
    unlinked = [
        UnlinkedRestArea(feature_id=area.feature_id, name=area.name, natural_key=area.natural_key)
        for area in sorted(areas.values(), key=lambda area: area.name)
        if area.feature_id not in foods
    ]
    fuel_reviews = [
        FuelLinkReview(
            feature_id=area.feature_id,
            name=area.name,
            natural_key=area.natural_key,
            method=area.fuel_link.method,
            station_codes=list(area.fuel_link.station_codes),
            candidates=list(area.fuel_link.candidates),
        )
        for area in sorted(areas.values(), key=lambda area: area.name)
        if area.fuel_link is not None and area.fuel_link.candidates
    ]
    linked_codes = {
        code
        for area in areas.values()
        if area.fuel_link is not None and area.fuel_link.method in REST_AREA_FUEL_AUTO_METHODS
        for code in area.fuel_link.station_codes
    }
    unlinked_prices = [
        UnlinkedFuelPrice(
            feature_id=price.feature_id,
            service_area_code=price.service_area_code,
            std_rest_code=price.std_rest_code,
            service_area_name=price.service_area_name,
            route_name=price.route_name,
        )
        for price in sorted(
            prices.values(), key=lambda price: (price.service_area_name or "", price.feature_id)
        )
        if price.std_rest_code is None or price.std_rest_code not in linked_codes
    ]
    return RestAreaFoodReviewResponse(
        data=RestAreaFoodReviewData(
            rest_area_count=len(areas),
            linked_count=len(areas) - len(unlinked),
            unlinked_rest_areas=unlinked,
            station_count=len(pairs),
            automatic_count=automatic,
            auto_confidence=STATION_PAIR_AUTO_CONFIDENCE,
            station_pairs=shown,
            fuel_linked_count=sum(
                1
                for area in areas.values()
                if area.fuel_link is not None and area.fuel_link.station_codes
            ),
            fuel_link_reviews=fuel_reviews,
            fuel_price_count=len(prices),
            fuel_price_error=fuel_price_error,
            unlinked_fuel_prices=unlinked_prices,
        ),
        meta=make_meta(request, started_at=started_at),
    )


async def _all(
    store: ValkeyStateStore, dataset: str, model: type[ModelT]
) -> dict[str, ModelT]:
    meta = await store.current_meta(dataset)
    out: dict[str, ModelT] = {}
    for key, raw in (await store.generation_items(dataset, meta.generation)).items():
        try:
            out[key] = model.model_validate_json(raw)
        except ValidationError:
            continue
    return out
