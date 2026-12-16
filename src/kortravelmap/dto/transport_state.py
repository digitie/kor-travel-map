"""``kortravelmap.dto.transport_state`` — Valkey에 담는 transport 현재 상태의 값 모델 (ADR-114).

Map Dagster의 ``transport_state_*`` job이 이 모델의 JSON을 Valkey 세대 키에 쓰고, Map API의
``/v1/service/transport/*``가 같은 모델로 읽어 그대로 응답한다. 값의 모양은 여기 한 곳이 정본이다
(ADR-114 "구현 설계 — 1단계" D2). 모양을 바꾸면 Valkey 키 접두사의 스키마 버전
(``infra.valkey_state.STATE_KEY_PREFIX``)도 함께 올린다 — 옛 세대 값을 새 모델로 읽지 않는다.

- ``feature_id``는 ``core.make_feature_id``(``bjd_code=None``)로 만든 legacy 형식 문자열이다
  (ADR-114 D1). PG feature의 UUID와 다른 네임스페이스다.
- 시각은 timezone이 있는 값만 받는다(ADR-019). 원천이 준 timezone을 그대로 둔다.
- 행정 코드(``bjd_code``)는 transport export가 VWorld 블록을 실을 때(ADR-114 결정 6) 채운다.
  1단계에서는 비어 있다 — Map은 이 데이터에 geo를 부르지 않는다.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Literal, Protocol

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationInfo,
    field_validator,
    model_validator,
)

__all__ = [
    "AirportState",
    "FuelPriceState",
    "FuelStationState",
    "HighwayIncidentState",
    "RestAreaFoodState",
    "RestAreaFuelLinkState",
    "RestAreaFuelPriceState",
    "RestAreaMenuItemState",
    "RestAreaMenuRecommendationState",
    "RestAreaState",
    "RestAreaStationPairState",
    "StateAddress",
    "StateCoordinate",
    "current_menu_recommendations",
    "menu_recommendation_rows",
]


class _StateModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StateCoordinate(_StateModel):
    """WGS84 경위도."""

    lon: float = Field(ge=-180.0, le=180.0)
    lat: float = Field(ge=-90.0, le=90.0)


class StateAddress(_StateModel):
    """원천이 준 주소 문자열과(있으면) 행정 코드."""

    road: str | None = None
    jibun: str | None = None
    bjd_code: str | None = Field(
        default=None,
        description=(
            "법정동 코드 10자리. transport VWorld 블록이 실릴 때만 채워진다"
            "(ADR-114 결정 6)."
        ),
    )


class FuelPriceState(_StateModel):
    """주유소 유종 하나의 최신 가격."""

    product_key: str = Field(
        description="표준 유종 키(gasoline·diesel·premium_gasoline·kerosene·lpg)."
    )
    product_code: str = Field(description="오피넷 유종 코드(B027·D047·B034·C004·K015).")
    product_name: str | None = None
    price: float | None = Field(description="원/L. null이면 지금 판매하지 않는다.")
    unit: Literal["KRW/L"] = "KRW/L"
    provider_updated_at: AwareDatetime | None = Field(
        default=None, description="오피넷이 그 유종 가격을 마지막으로 바꾼 시각."
    )
    collected_at: AwareDatetime = Field(
        description="transport가 이 가격을 현재가로 마지막으로 확인한 수집 시각."
    )


class FuelStationState(_StateModel):
    """오피넷 주유소 1곳 + 유종별 최신가."""

    feature_id: str
    kind: Literal["place"] = "place"
    category: str
    marker_icon: str
    marker_color: str
    name: str
    natural_key: str = Field(description="오피넷 주유소 ID(uni_id).")
    coord: StateCoordinate | None
    address: StateAddress
    phone: str | None = None
    brand_code: str | None = None
    brand_name: str | None = None
    is_self: bool | None = None
    is_24h: bool | None = None
    has_carwash: bool | None = None
    has_maintenance: bool | None = None
    has_cvs: bool | None = None
    lpg_available: bool | None = None
    prices: list[FuelPriceState]
    source_last_seen_at: AwareDatetime = Field(
        description="transport가 이 주유소를 원천에서 마지막으로 본 시각."
    )


class RestAreaFuelLinkState(_StateModel):
    """휴게소 하나와 휴게소 주유소(유가)의 연결.

    ADR-136, ``providers.rest_area_food.link_rest_area_fuel``.

    연결 키는 한국도로공사 0615 표준 코드다(유가 export ``service_area_code2``와 같다).
    """

    method: Literal[
        "name_route_code",
        "name_only",
        "name_prefix_route_code",
        "ambiguous",
        "route_conflict",
        "shared_station",
        "no_match",
    ] = Field(
        description=(
            "name_route_code·name_only·name_prefix_route_code는 자동 연결이다. "
            "나머지는 붙이지 않고 관리자 검토 목록(/v1/ops/rest-area-food/review)에 "
            "남는다."
        )
    )
    confidence: float = Field(ge=0.0, le=1.0)
    station_codes: list[str] = Field(
        description=(
            "자동으로 붙이는 주유소 표준 코드(6자리). 양방향 휴게소는 방향마다 "
            "하나씩 둘 이상일 수 있다. 유가가 지금 없는 코드도 있다."
        )
    )
    candidates: list[str] = Field(
        default_factory=list, description="붙이지 않은 검토 후보 표준 코드."
    )


class RestAreaState(_StateModel):
    """고속도로 휴게소 1곳."""

    feature_id: str
    kind: Literal["place"] = "place"
    category: str
    marker_icon: str
    marker_color: str
    name: str
    natural_key: str = Field(
        description=(
            "``name::route_name::direction``(각 strip→lower) — kor-travel-transport 휴게소 "
            "키와 같다(ADR-136). 원천이 노선·방향을 비워 주는 동안은 ``강릉(강릉)::::``이다."
        )
    )
    route_name: str | None = None
    direction: str | None = None
    coord: StateCoordinate | None
    address: StateAddress
    phone: str | None = None
    has_gas_station: bool | None = None
    has_lpg_station: bool | None = None
    has_ev_charger: bool | None = None
    fuel_link: RestAreaFuelLinkState | None = Field(
        default=None,
        description="휴게소 주유소 연결(ADR-136). 휴게소 먹거리 export를 받지 못한 옛 값이면 null.",
    )


class RestAreaMenuItemState(_StateModel):
    """휴게소 메뉴 하나(한국도로공사 0502)."""

    name: str
    price: int | None = Field(description="원. 원천에 없으면 null.")
    tags: list[Literal["best", "premium", "recommended"]] = Field(
        description="대표(bestfoodyn)·프리미엄·추천 표시."
    )
    season: Literal["all_year", "summer", "winter"] | None = None


class RestAreaStationPairState(_StateModel):
    """이 휴게소와 짝지은(또는 검토로 남긴) 오피넷 주유소 하나(ADR-127)."""

    feature_id: str = Field(description="주유소 상태(FuelStationState)의 feature_id.")
    name: str
    distance_m: float = Field(ge=0.0)
    confidence: float = Field(ge=0.0, le=1.0)
    method: str
    automatic: bool = Field(description="true면 주유소 상세에 이 휴게소 먹거리가 보인다.")


class RestAreaMenuRecommendationState(_StateModel):
    """Transport가 이 방향의 도로공사 메뉴와 대조한 추천 음식."""

    name: str = Field(description="일치하면 공식 메뉴명, 미일치하면 웹에서 확인한 음식명.")
    matched: StrictBool = Field(description="이 방향의 현행 판매 목록과 일치하면 true.")


class _Menu(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def price(self) -> int | None: ...


def menu_recommendation_rows(data: Mapping[str, object]) -> list[object]:
    """새 키가 없을 때만 이전 추천명을 일치 항목으로 읽는다. 명시한 빈 배열은 유지한다."""
    if "menu_recommendations" in data:
        rows = data["menu_recommendations"]
        if not isinstance(rows, list):
            raise ValueError("menu_recommendations: 배열이어야 한다.")
        return rows
    legacy = data.get("recommended_menus", [])
    if not isinstance(legacy, list) or not all(isinstance(name, str) for name in legacy):
        raise ValueError("recommended_menus: 문자열 배열이어야 한다.")
    return [{"name": name, "matched": True} for name in legacy]


def current_menu_recommendations(
    rows: Iterable[object], menus: Iterable[_Menu],
) -> list[RestAreaMenuRecommendationState]:
    """표준 코드별 수집, 코드 병합과 Valkey 읽기에 같은 방향의 판매 목록을 적용한다."""
    listed: set[str] = set()
    available: dict[str, str] = {}
    for menu in menus:
        official = menu.name.strip()
        if not official:
            continue
        key = unicodedata.normalize("NFC", official)
        listed.add(key)
        # 0원 안내는 미일치 추천에서도 제외한다. 가격 미상인 메뉴의 공식 표기는 유지한다.
        if menu.price != 0:
            available[key] = official
    if not available:
        return []
    picks: dict[str, RestAreaMenuRecommendationState] = {}
    for row in rows:
        if isinstance(row, RestAreaMenuRecommendationState):
            raw, matched = row.name, row.matched
        elif isinstance(row, Mapping) and row.keys() == {"name", "matched"}:
            raw, matched = row["name"], row["matched"]
        else:
            continue
        if not isinstance(raw, str) or not isinstance(matched, bool):
            continue
        name = raw.strip()
        key = unicodedata.normalize("NFC", name)
        if not key or key in picks or not name.isprintable():
            continue
        if matched:
            if key not in available:
                continue
            name = available[key]
        elif key in listed or len(name) > 200 or re.search(r"(?i)https?:|www\.|[<>@]|://", name):
            # 미일치 음식은 판매 여부를 알 수 없다. 공식 메뉴나 매장 안내로 승격하지 않는다.
            continue
        picks[key] = RestAreaMenuRecommendationState(name=name, matched=matched)
        if len(picks) == 3:
            break
    return list(picks.values())


class RestAreaFoodState(_StateModel):
    """휴게소 하나의 먹거리 요약과 한국도로공사 표준 코드 연결(ADR-127).

    ``feature_id``는 같은 휴게소의 :class:`RestAreaState` ``feature_id``다(데이터셋
    ``transport.rest_area_food``). 값은 transport ``rest-area-food`` export에서 결정적으로 계산한다
    — Map은 별도 검색이나 추천 생성을 하지 않는다.
    """

    feature_id: str
    rest_area_name: str = Field(description="휴게소 표시 이름(RestAreaState.name과 같다).")
    natural_key: str
    coord: StateCoordinate | None
    std_rest_code: str = Field(
        description="한국도로공사 휴게소 표준 코드 6자리(0615 svarCd = 0502 stdRestCd)."
    )
    ex_name: str = Field(description="한국도로공사 원천 이름. 예: 서울만남(부산)휴게소.")
    route_code: str | None = None
    route_name: str | None = None
    direction_code: Literal["up", "down"] | None = Field(
        default=None, description="상행·하행(0615 gudClssCd)."
    )
    link_method: Literal["name_exact", "name_merged"]
    link_confidence: float = Field(ge=0.0, le=1.0)
    menu_count: int = Field(ge=0)
    price_min: int | None = None
    price_median: int | None = Field(
        default=None, description="0보다 큰 가격의 중앙값(짝수 개면 낮은 쪽)."
    )
    price_max: int | None = None
    menus: list[RestAreaMenuItemState] = Field(
        default_factory=list,
        description="전체 메뉴와 매장 안내. 0원은 무료가 아닌 가격 미제공이다."
    )
    menu_recommendations: list[RestAreaMenuRecommendationState] = Field(
        default_factory=list,
        max_length=3,
        description=(
            "Transport 추천 순서대로 일치·미일치를 합쳐 최대 3개. "
            "matched=false인 음식은 공식 메뉴에서 판매 여부를 확인할 수 없다."
        ),
    )
    recommended_menus: list[str] = Field(
        default_factory=list,
        validate_default=True,
        max_length=3,
        description=(
            "menu_recommendations 중 matched=true인 판매 메뉴명만 추천 순서대로 최대 3개. "
            "도로공사 추천 태그와 별개이며 일치하는 추천이 없으면 빈 배열."
        ),
    )
    featured: list[RestAreaMenuItemState] = Field(
        description="대표 → 프리미엄 → 추천 순, 같은 무리는 가격 순. 최대 12."
    )
    seasonal: list[RestAreaMenuItemState] = Field(description="여름·겨울 메뉴. 최대 10.")
    menu_updated_on: date | None = Field(
        default=None, description="원천 메뉴 수정일(lastDtime) 가운데 가장 늦은 날."
    )
    source_collected_at: AwareDatetime = Field(
        description="transport가 한국도로공사에서 이 메뉴를 받은 시각(화면의 기준일)."
    )
    attribution: Literal["한국도로공사"] = "한국도로공사"
    stations: list[RestAreaStationPairState] = Field(
        default_factory=list,
        description=(
            "400 m 안에서 이 휴게소를 고른 오피넷 주유소(일대일로 다듬은 결과). Valkey 값에는 "
            "자동·검토가 모두 있고, 서비스 응답에는 자동(automatic=true)만 싣는다."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _read_recommendations(cls, value: object) -> object:
        if not isinstance(value, Mapping):
            return value
        return {**value, "menu_recommendations": menu_recommendation_rows(value)}

    @field_validator("menu_recommendations", mode="before")
    @classmethod
    def _current_picks(
        cls, value: list[object], info: ValidationInfo,
    ) -> list[RestAreaMenuRecommendationState]:
        return current_menu_recommendations(value, info.data.get("menus", []))

    @field_validator("recommended_menus", mode="before")
    @classmethod
    def _matched_names(cls, value: object, info: ValidationInfo) -> list[str]:
        return [pick.name for pick in info.data.get("menu_recommendations", []) if pick.matched]


class RestAreaFuelPriceState(_StateModel):
    """휴게소 주유소 1곳의 최신 유가(휴게소에 읽을 때 붙인다)."""

    feature_id: str
    kind: Literal["price"] = "price"
    service_area_code: str = Field(description="유가 원천의 휴게소 코드(B 코드). 이 값의 자연키.")
    service_area_name: str | None = None
    std_rest_code: str | None = Field(
        default=None,
        description=(
            "한국도로공사 0615 표준 코드(원천 serviceAreaCode2). 휴게소 연결 키 — "
            "RestAreaFuelLinkState.station_codes와 맞춘다(ADR-136)."
        ),
    )
    route_code: str | None = None
    route_name: str | None = None
    direction: str | None = None
    oil_company: str | None = None
    phone: str | None = None
    address: str | None = None
    gasoline_price: int | None = None
    diesel_price: int | None = None
    lpg_price: int | None = None
    unit: Literal["KRW/L"] = "KRW/L"
    observed_at: AwareDatetime


class HighwayIncidentState(_StateModel):
    """고속도로 활성 돌발 1건."""

    feature_id: str
    kind: Literal["notice"] = "notice"
    category: str
    marker_icon: str
    marker_color: str
    title: str
    notice_type: str
    natural_key: str
    occurred_at: AwareDatetime | None = Field(
        default=None, description="원천 발생 일자·시각(KST). 읽을 수 없으면 null."
    )
    incident_type: str | None = None
    incident_type_code: str | None = None
    process_status: str | None = None
    process_status_code: str | None = None
    route_no: str | None = None
    route_name: str | None = None
    direction: str | None = None
    point_name: str | None = None
    message: str | None = None
    congestion_length: float | None = None
    coord: StateCoordinate | None


class AirportState(_StateModel):
    """국내 운영 공항 1곳."""

    feature_id: str
    kind: Literal["place"] = "place"
    category: str
    marker_icon: str
    marker_color: str
    name: str
    name_english: str
    iata_code: str
    icao_code: str | None = None
    municipality: str | None = None
    coord: StateCoordinate | None
    address: StateAddress
