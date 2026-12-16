"""``kortravelmap.providers.kor_travel_transport_state`` — transport export → Valkey 상태 값
(ADR-114).

``providers.kor_travel_transport``가 엄격히 파싱한 transport export 행을 ``dto.transport_state``
값과 :class:`~kortravelmap.infra.valkey_state.StateItem`으로 바꾼다. HTTP는 Dagster fetcher가,
저장은 ``infra.valkey_state``가 한다 — 이 모듈은 변환과 데이터셋 정의(이름·교체 거부 기준·신선도
상한)만 갖는다.

**식별자는 PG 변환과 같은 규칙이다**(ADR-114 D1). kind·category·``source_type``·자연키는
``providers.opinet``·``krex``·``krairport``와 같고, ``bjd_code``만 ``None``으로 고정한다 —
transport export에 VWorld 행정 블록(ADR-114 결정 6)이 실려도 id가 바뀌지 않게 하려는 것이다.
자연키·제목 규칙은 ``krex``의 공개 함수를 그대로 부른다(복제하지 않는다).

이 모듈은 geo를 부르지 않는다. 행정 코드는 export가 실어 줄 때까지 비어 있다.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Final, cast

from pydantic import BaseModel

from kortravelmap.category import mapbox_maki_icon_or_none
from kortravelmap.core.address import normalize_korean_text, normalize_phone_number
from kortravelmap.core.ids import make_feature_id
from kortravelmap.dto import FeatureKind
from kortravelmap.dto.transport_state import (
    AirportState,
    FuelPriceState,
    FuelStationState,
    HighwayIncidentState,
    RestAreaFoodState,
    RestAreaFuelLinkState,
    RestAreaFuelPriceState,
    RestAreaMenuItemState,
    RestAreaState,
    RestAreaStationPairState,
    StateAddress,
    StateCoordinate,
)
from kortravelmap.infra.valkey_state import JoinCounts, ShrinkGuard, StateItem
from kortravelmap.providers.fuel_station_state_ids import fuel_station_state_feature_id
from kortravelmap.providers.kor_travel_transport import (
    DATASET_KEY_AIRPORTS,
    DATASET_KEY_HIGHWAY_INCIDENTS,
    DATASET_KEY_REST_AREA_FUEL_PRICES,
    INCIDENT_SET_MAX_AGE,
    KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
    TransportAirport,
    TransportExportContractError,
    TransportFuelStation,
    TransportHighwayIncident,
    TransportRestArea,
    TransportRestAreaFood,
    TransportRestAreaFuelPrice,
)
from kortravelmap.providers.krairport import AIRPORT_CATEGORY, AIRPORT_MARKER_COLOR
from kortravelmap.providers.krex import (
    REST_AREA_CATEGORY,
    REST_AREA_MARKER_COLOR,
    REST_AREA_MARKER_ICON,
    TRAFFIC_NOTICE_CATEGORY,
    TRAFFIC_NOTICE_MARKER_COLOR,
    TRAFFIC_NOTICE_MARKER_ICON,
    drop_superseded_legacy_rest_areas,
    legacy_rest_area_natural_key,
    parse_krex_occurrence,
    rest_area_display_name,
    rest_area_natural_key,
    rest_area_state_feature_id,
    safe_notice_type,
    split_rest_area_key_collisions,
    synthesize_notice_title,
    traffic_notice_natural_key,
)
from kortravelmap.providers.opinet import (
    OPINET_PRODUCT_KEY_MAP,
    OPINET_PRODUCT_NAME_KO,
    OPINET_STATION_CATEGORY,
    OPINET_STATION_MARKER_COLOR,
    OPINET_STATION_MARKER_ICON,
)
from kortravelmap.providers.rest_area_food import (
    MenuItem,
    RestAreaFuelLink,
    RestAreaPoint,
    StationPoint,
    link_rest_area_fuel,
    link_rest_areas,
    pair_stations,
    summarize_menus,
)

if TYPE_CHECKING:
    # 이 frozen dataclass들은 krex Protocol의 shape이다. Protocol이 settable 속성·Decimal 좌표를
    # 선언해 mypy가 구조 일치를 거부하므로 PG 경로(Dagster asset)처럼 cast로 넘긴다.
    from kortravelmap.providers.krex import (
        KrexRestAreaItem,
        KrexTrafficNoticeItem,
    )

__all__ = [
    "AIRPORT_MARKER_ICON",
    "DATASET_AIRPORTS",
    "DATASET_FUEL_STATIONS",
    "DATASET_HIGHWAY_INCIDENTS",
    "DATASET_REST_AREAS",
    "DATASET_REST_AREA_FOOD",
    "DATASET_REST_AREA_FUEL_PRICES",
    "KOREA_LAT_RANGE",
    "KOREA_LON_RANGE",
    "TRANSPORT_STATE_DATASETS",
    "TransportStateDataset",
    "airport_state",
    "fuel_station_state",
    "highway_incident_state",
    "rest_area_food_state_item",
    "rest_area_food_states",
    "rest_area_fuel_join_counts",
    "rest_area_fuel_price_lookup_keys",
    "rest_area_fuel_price_state",
    "RestAreaStateBuild",
    "rest_area_state",
    "rest_area_legacy_feature_id",
    "rest_area_state_build",
    "rest_area_state_item",
    "rest_area_states",
    "state_coordinate",
    "to_state_item",
]

AIRPORT_MARKER_ICON: Final[str] = mapbox_maki_icon_or_none(AIRPORT_CATEGORY) or "airport"
"""공항 maki icon. PG 경로(``krairport``)와 같은 계산이다."""

KOREA_LON_RANGE: Final[tuple[float, float]] = (120.0, 135.0)
KOREA_LAT_RANGE: Final[tuple[float, float]] = (30.0, 45.0)
"""좌표로 받아들이는 범위(ADR-114 D1). 밖이거나 (0, 0)이면 좌표 없음으로 둔다."""


@dataclass(frozen=True, slots=True)
class TransportStateDataset:
    """Valkey 상태 데이터셋 하나의 정의(ADR-114 D1·D4·D5)."""

    name: str
    """Valkey 키의 ``{ds}``."""
    guard: ShrinkGuard
    max_age: timedelta
    """이보다 오래된 세대는 응답에 ``stale=true``."""


DATASET_FUEL_STATIONS: Final[TransportStateDataset] = TransportStateDataset(
    name="transport.fuel_stations",
    guard=ShrinkGuard(min_ratio=0.9, baseline_min=100, min_count=10_000),
    max_age=timedelta(hours=48),
)
DATASET_REST_AREAS: Final[TransportStateDataset] = TransportStateDataset(
    name="transport.rest_areas",
    guard=ShrinkGuard(min_ratio=0.9, baseline_min=20, min_count=100),
    max_age=timedelta(days=8),
)
DATASET_REST_AREA_FUEL_PRICES: Final[TransportStateDataset] = TransportStateDataset(
    name="transport.rest_area_fuel_prices",
    guard=ShrinkGuard(min_ratio=0.8, baseline_min=20, min_count=80),
    max_age=timedelta(hours=48),
)
DATASET_REST_AREA_FOOD: Final[TransportStateDataset] = TransportStateDataset(
    name="transport.rest_area_food",
    # 2026-11-27 운영 215곳 중 213곳에 메뉴가 붙는다(ADR-127).
    guard=ShrinkGuard(min_ratio=0.9, baseline_min=20, min_count=100),
    max_age=timedelta(days=8),
)
DATASET_HIGHWAY_INCIDENTS: Final[TransportStateDataset] = TransportStateDataset(
    name="transport.highway_incidents",
    # transport #265(ADR-013 2026-11-24 개정): 전국 활성 돌발 0건은 상류 이상이라 transport가
    # 성공으로 게시하지 않고 export가 503을 낸다 — Map에서는 상류 미준비로 건너뛴다. 그래도 200 +
    # 0건이 오면(옛 transport·계약 위반) 기준과 상관없이 거부하는 방어선으로 절대 하한 1건을 둔다.
    guard=ShrinkGuard(min_ratio=0.25, baseline_min=20, min_count=1),
    max_age=INCIDENT_SET_MAX_AGE,
)
DATASET_AIRPORTS: Final[TransportStateDataset] = TransportStateDataset(
    name="transport.airports",
    guard=ShrinkGuard(min_ratio=0.8, baseline_min=5, min_count=10),
    max_age=timedelta(days=8),
)

TRANSPORT_STATE_DATASETS: Final[tuple[TransportStateDataset, ...]] = (
    DATASET_FUEL_STATIONS,
    DATASET_REST_AREAS,
    DATASET_REST_AREA_FUEL_PRICES,
    DATASET_REST_AREA_FOOD,
    DATASET_HIGHWAY_INCIDENTS,
    DATASET_AIRPORTS,
)


def _source_type(dataset_key: str) -> str:
    return f"{KOR_TRAVEL_TRANSPORT_PROVIDER_NAME}:{dataset_key}"


def state_coordinate(lon: float | None, lat: float | None) -> StateCoordinate | None:
    """한국 주변 범위 안의 좌표만 받는다. 밖이거나 (0, 0)·NaN이면 ``None``."""
    if lon is None or lat is None:
        return None
    if not (KOREA_LON_RANGE[0] <= lon <= KOREA_LON_RANGE[1]):
        return None
    if not (KOREA_LAT_RANGE[0] <= lat <= KOREA_LAT_RANGE[1]):
        return None
    return StateCoordinate(lon=lon, lat=lat)


def _price_float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _phone(value: str | None) -> str | None:
    return normalize_phone_number(value) if value else None


def fuel_station_state(station: TransportFuelStation) -> FuelStationState:
    """주유소 + 유종별 최신가. id는 PG의 주유소 **place** feature와 같은
    입력(``bjd_code=None``)."""
    feature_id = fuel_station_state_feature_id(station.uni_id)
    prices = [
        FuelPriceState(
            product_key=OPINET_PRODUCT_KEY_MAP.get(
                price.product_code.strip(), price.product_code.strip().lower()
            ),
            product_code=price.product_code.strip(),
            product_name=OPINET_PRODUCT_NAME_KO.get(
                OPINET_PRODUCT_KEY_MAP.get(price.product_code.strip(), "")
            ),
            price=_price_float(price.price),
            provider_updated_at=price.provider_updated_at,
            collected_at=price.collected_at,
        )
        for price in station.prices
    ]
    road = normalize_korean_text(station.address_road)
    jibun = normalize_korean_text(station.address_jibun)
    return FuelStationState(
        feature_id=feature_id,
        category=OPINET_STATION_CATEGORY,
        marker_icon=OPINET_STATION_MARKER_ICON,
        marker_color=OPINET_STATION_MARKER_COLOR,
        name=normalize_korean_text(station.name) or station.name,
        natural_key=station.uni_id,
        coord=state_coordinate(station.lon, station.lat),
        address=StateAddress(road=road or jibun, jibun=jibun),
        phone=_phone(station.tel),
        brand_code=station.brand,
        brand_name=station.brand_name,
        is_self=station.is_self,
        is_24h=station.is_24h,
        has_carwash=station.has_carwash,
        has_maintenance=station.has_maintenance,
        has_cvs=station.has_cvs,
        lpg_available=station.lpg_yn,
        prices=prices,
        source_last_seen_at=station.last_seen_at,
    )


def _map_rest_area_key(area: TransportRestArea) -> str:
    """Map 휴게소 자연키(``name::route::direction``, ADR-136 — transport와 같은 규칙)."""
    return rest_area_natural_key(cast("KrexRestAreaItem", area))


def _rest_area_feature_id(natural_key: str) -> str:
    return rest_area_state_feature_id(natural_key)


def rest_area_legacy_feature_id(state: RestAreaState) -> str | None:
    """노선·방향이 비어 있던 동안 이 휴게소가 가졌던 상태 id(``이름::::``에서 나온 id).

    자연키가 이미 그 꼴이면 ``None``(같은 id다). Valkey 휴게소 세대의 lookup 별칭으로 실려 옛 id로
    상세를 물어도 지금 휴게소를 찾는다(ADR-136 한 번의 정체 변화).
    """
    legacy = legacy_rest_area_natural_key(state.natural_key)
    return None if legacy == state.natural_key else _rest_area_feature_id(legacy)


def rest_area_state_item(state: RestAreaState) -> StateItem:
    """휴게소 상태 → Valkey 항목.

    옛 id(:func:`rest_area_legacy_feature_id`)를 lookup 별칭으로 단다.
    """
    legacy = rest_area_legacy_feature_id(state)
    return to_state_item(state, lookup_keys=(legacy,) if legacy else ())


def _fuel_link_state(link: RestAreaFuelLink) -> RestAreaFuelLinkState:
    return RestAreaFuelLinkState(
        method=link.method,
        confidence=link.confidence,
        station_codes=list(link.station_codes),
        candidates=list(link.candidates),
    )


def rest_area_state(
    area: TransportRestArea, *, fuel_link: RestAreaFuelLink | None = None
) -> RestAreaState:
    """휴게소. transport 자연키가 Map 규칙과 다르면 계약 위반이다(PG 경로와 같은 검사, ADR-136)."""
    natural_key = _map_rest_area_key(area)
    if area.natural_key != natural_key:
        raise TransportExportContractError(
            f"rest-areas.item.natural_key: 휴게소 자연키 불일치 "
            f"(transport={area.natural_key!r}, map={natural_key!r})."
        )
    feature_id = _rest_area_feature_id(natural_key)
    return RestAreaState(
        feature_id=feature_id,
        category=REST_AREA_CATEGORY,
        marker_icon=REST_AREA_MARKER_ICON,
        marker_color=REST_AREA_MARKER_COLOR,
        name=rest_area_display_name(normalize_korean_text(area.name) or area.name),
        natural_key=natural_key,
        route_name=area.route_name,
        direction=area.direction,
        coord=state_coordinate(area.lon, area.lat),
        address=StateAddress(),
        phone=_phone(area.phone_number),
        has_gas_station=area.has_gas_station,
        has_lpg_station=area.has_lpg_station,
        has_ev_charger=area.has_ev_charger,
        fuel_link=_fuel_link_state(fuel_link) if fuel_link is not None else None,
    )


@dataclass(frozen=True, slots=True)
class RestAreaStateBuild:
    """휴게소 상태 한 벌과 정체가 겹쳐 격리한 원천 행(ADR-136)."""

    states: list[RestAreaState]
    quarantined: list[TransportRestArea]
    superseded: list[TransportRestArea] = field(default_factory=list)
    """같은 이름의 채운 키 행이 있어 뺀 옛 키(``이름::::``) 행(transport 3일 창의 겹침)."""

    def _legacy_counts(self) -> Counter[str]:
        return Counter(
            legacy for legacy in map(rest_area_legacy_feature_id, self.states) if legacy
        )

    def state_items(self) -> list[StateItem]:
        """Valkey 항목. 옛 id 별칭은 **한 휴게소만** 가리킬 때만 단다.

        같은 이름이 두 노선에 있으면 옛 id가 둘을 가리키므로 별칭을 달지 않는다(모호 — metadata
        ``identity_legacy_alias_ambiguous``).
        """
        counts = self._legacy_counts()
        items: list[StateItem] = []
        for state in self.states:
            legacy = rest_area_legacy_feature_id(state)
            keys = (legacy,) if legacy and counts[legacy] == 1 else ()
            items.append(to_state_item(state, lookup_keys=keys))
        return items

    def quality_metadata(self) -> dict[str, object]:
        """run metadata ``identity_*``·``legacy_rows_superseded``. 격리가 있으면 경보한다."""
        keys = sorted({_map_rest_area_key(area) for area in self.quarantined})
        counts = self._legacy_counts()
        return {
            "identity_quarantined": len(self.quarantined),
            "identity_quarantined_keys": ", ".join(keys)[:1000],
            "identity_alert": bool(self.quarantined),
            "identity_legacy_aliases": sum(1 for count in counts.values() if count == 1),
            "identity_legacy_alias_ambiguous": sum(
                count for count in counts.values() if count > 1
            ),
            "legacy_rows_superseded": len(self.superseded),
        }


def _drop_superseded(
    areas: Sequence[TransportRestArea],
) -> tuple[list[TransportRestArea], list[TransportRestArea]]:
    kept, superseded = drop_superseded_legacy_rest_areas(cast("Sequence[KrexRestAreaItem]", areas))
    return (
        cast("list[TransportRestArea]", kept),
        cast("list[TransportRestArea]", superseded),
    )


def _split_collisions(
    areas: Sequence[TransportRestArea],
) -> tuple[list[TransportRestArea], list[TransportRestArea]]:
    # TransportRestArea는 krex Protocol의 shape다(mypy 구조 일치 거부 — 위 TYPE_CHECKING 주석).
    kept, quarantined = split_rest_area_key_collisions(cast("Sequence[KrexRestAreaItem]", areas))
    return (
        cast("list[TransportRestArea]", kept),
        cast("list[TransportRestArea]", quarantined),
    )


def rest_area_state_build(
    areas: Sequence[TransportRestArea], foods: Sequence[TransportRestAreaFood]
) -> RestAreaStateBuild:
    """휴게소 기준정보 + 0615 코드 → 휴게소 상태와 휴게소 주유소 연결(ADR-136).

    연결은 :func:`~kortravelmap.providers.rest_area_food.link_rest_area_fuel`이 정한다.
    자연키(``name::route::direction``)가 겹치는 행은 모두 격리하고 나머지로 상태를 만든다 — 적재
    전체를 멈추지 않는다. transport 키가 Map 규칙과 다르면 계약 위반이다.
    """
    current, superseded = _drop_superseded(areas)
    kept, quarantined = _split_collisions(current)
    pairs = [(_map_rest_area_key(area), area.name) for area in kept]
    links = link_rest_area_fuel(pairs, foods)
    return RestAreaStateBuild(
        states=[
            rest_area_state(area, fuel_link=links[key])
            for area, (key, _) in zip(kept, pairs, strict=True)
        ],
        quarantined=quarantined,
        superseded=superseded,
    )


def rest_area_states(
    areas: Sequence[TransportRestArea], foods: Sequence[TransportRestAreaFood]
) -> list[RestAreaState]:
    """:func:`rest_area_state_build`의 상태만(격리 행은 빠진다)."""
    return rest_area_state_build(areas, foods).states


def _menu_item(item: MenuItem) -> RestAreaMenuItemState:
    return RestAreaMenuItemState(
        name=item.name, price=item.price, tags=list(item.tags), season=item.season
    )


def rest_area_food_states(
    areas: Sequence[TransportRestArea],
    foods: Sequence[TransportRestAreaFood],
    stations: Sequence[FuelStationState] = (),
    *,
    collected_at: datetime,
) -> list[RestAreaFoodState]:
    """휴게소마다 KREX 코드를 잇고 메뉴를 요약하고 400 m 안 주유소를 짝짓는다(ADR-127).

    연결하지 못한 휴게소는 빠진다. 연결 실패·검토 짝은 관리자
    API(``/v1/ops/rest-area-food/review``)가
    본다. 메뉴가 없는 휴게소도 빠진다. 주유소 짝은 전체를 한 번에 보고 일대일로
    다듬는다(``pair_stations``).
    """
    areas, _ = _drop_superseded(areas)
    areas, _ = _split_collisions(areas)
    states = {state.natural_key: state for state in (rest_area_state(area) for area in areas)}
    links = link_rest_areas(((_map_rest_area_key(area), area.name) for area in areas), foods)
    out: list[RestAreaFoodState] = []
    for key, link in sorted(links.items()):
        if not link.linked or link.food is None or link.method not in ("name_exact", "name_merged"):
            continue
        area = states[key]
        summary = summarize_menus(link.food.menus)
        if summary.menu_count == 0:
            # 메뉴 없는 휴게소는 내지 않는다 — 0502만 비어 와도 데이터셋 건수가 줄어 교체 거부
            # (ShrinkGuard)가 막는다. 연결만 된 휴게소를 세면 메뉴 전멸이 guard를 통과한다.
            continue
        out.append(RestAreaFoodState(
            feature_id=area.feature_id,
            rest_area_name=area.name,
            natural_key=key,
            coord=area.coord,
            std_rest_code=link.food.std_rest_code,
            ex_name=link.food.name,
            route_code=link.food.route_code,
            route_name=link.food.route_name,
            direction_code=link.food.direction,
            link_method=link.method,
            link_confidence=link.confidence,
            menu_count=summary.menu_count,
            price_min=summary.price_min,
            price_median=summary.price_median,
            price_max=summary.price_max,
            menus=[_menu_item(item) for item in summary.menus],
            menu_recommendations=list(link.food.menu_recommendations),
            featured=[_menu_item(item) for item in summary.featured],
            seasonal=[_menu_item(item) for item in summary.seasonal],
            menu_updated_on=summary.menu_updated_on,
            source_collected_at=collected_at,
        ))
    pairs = pair_stations(
        (
            StationPoint(station.feature_id, station.name, station.coord.lon, station.coord.lat)
            for station in stations
            if station.coord is not None
        ),
        [
            RestAreaPoint(
                food.feature_id, food.rest_area_name, food.direction_code,
                food.coord.lon, food.coord.lat,
            )
            for food in out
            if food.coord is not None
        ],
    )
    names = {station.feature_id: station.name for station in stations}
    by_area: dict[str, list[RestAreaStationPairState]] = {}
    for station_id, pair in sorted(pairs.items()):
        by_area.setdefault(pair.key, []).append(RestAreaStationPairState(
            feature_id=station_id,
            name=names[station_id],
            distance_m=round(pair.distance_m, 1),
            confidence=pair.confidence,
            method=pair.method,
            automatic=pair.automatic,
        ))
    return [
        food.model_copy(update={"stations": by_area.get(food.feature_id, [])}) for food in out
    ]


def rest_area_food_state_item(state: RestAreaFoodState) -> StateItem:
    """먹거리 상태 → Valkey 항목.

    자동 짝 주유소의 feature_id를 lookup 키로 단다(주유소 상세가 쓴다).
    """
    return to_state_item(
        state,
        lookup_keys=tuple(station.feature_id for station in state.stations if station.automatic),
    )


def rest_area_fuel_price_state(record: TransportRestAreaFuelPrice) -> RestAreaFuelPriceState:
    """휴게소 주유소 최신가. id는 PG의 휴게소 유가 price feature와 같은 입력이다.

    세대 lookup 키는 :func:`rest_area_fuel_price_lookup_keys` — 0615 표준 코드다(ADR-136).
    """
    service_area_code = record.service_area_code.strip()
    if not service_area_code:
        raise TransportExportContractError(
            "rest-area-fuel-prices.item.service_area_code: 비어 있다."
        )
    feature_id = make_feature_id(
        bjd_code=None,
        kind=FeatureKind.PRICE.value,
        category=REST_AREA_CATEGORY,
        source_type=_source_type(DATASET_KEY_REST_AREA_FUEL_PRICES),
        source_natural_key=service_area_code,
    )
    return RestAreaFuelPriceState(
        feature_id=feature_id,
        service_area_code=service_area_code,
        service_area_name=normalize_korean_text(record.service_area_name)
        or record.service_area_name,
        std_rest_code=record.std_rest_code,
        route_code=record.route_code,
        route_name=record.route_name,
        direction=record.direction,
        oil_company=record.oil_company,
        phone=_phone(record.phone_number),
        address=normalize_korean_text(record.address),
        gasoline_price=record.gasoline_price,
        diesel_price=record.diesel_price,
        lpg_price=record.lpg_price,
        observed_at=record.observed_at,
    )


def rest_area_fuel_price_lookup_keys(state: RestAreaFuelPriceState) -> tuple[str, ...]:
    """유가 세대의 lookup 키 — 0615 표준 코드(``RestAreaFuelLinkState.station_codes``와 같은 값).

    표준 코드가 없는 행은 휴게소에 붙지 않는다(관리자 검토 목록의 미연결 유가로 보인다).
    """
    return (state.std_rest_code,) if state.std_rest_code else ()


def rest_area_fuel_join_counts(
    areas: Iterable[RestAreaState],
    prices: Iterable[RestAreaFuelPriceState],
    *,
    min_rate: float,
    measured_at: datetime,
    basis_generation: str | None = None,
) -> JoinCounts:
    """휴게소 유가 행이 휴게소에 얼마나 붙는가(ADR-136) — 서비스 API가 붙이는 길과 같은 판정이다.

    분모는 유가 행 수다. 행의 0615 표준 코드가 어느 휴게소의 자동 연결(``station_codes``)에 있으면
    ``matched``, 자동 연결에는 없고 검토 후보(``candidates``)에만 있으면 ``ambiguous``, 그 밖은
    잇지 못한 것이다(표준 코드가 없는 행 포함). 휴게소가 없는 단독 주유소(운영 4행)는 정상적으로
    잇지 못한 쪽에 남는다 — 하한은 그만큼 여유를 두고 정한다.
    """
    linked: set[str] = set()
    candidates: set[str] = set()
    for area in areas:
        if area.fuel_link is None:
            continue
        linked.update(area.fuel_link.station_codes)
        candidates.update(area.fuel_link.candidates)
    total = matched = ambiguous = 0
    for price in prices:
        total += 1
        code = price.std_rest_code
        if code is not None and code in linked:
            matched += 1
        elif code is not None and code in candidates:
            ambiguous += 1
    return JoinCounts(
        total=total,
        matched=matched,
        ambiguous=ambiguous,
        min_rate=min_rate,
        measured_at=measured_at,
        basis_generation=basis_generation,
    )


def highway_incident_state(incident: TransportHighwayIncident) -> HighwayIncidentState:
    """활성 돌발. 자연키·제목·유형은 PG 변환(``krex``)과 같은 함수로 만든다."""
    notice_item = cast("KrexTrafficNoticeItem", incident)
    natural_key = traffic_notice_natural_key(notice_item)
    feature_id = make_feature_id(
        bjd_code=None,
        kind=FeatureKind.NOTICE.value,
        category=TRAFFIC_NOTICE_CATEGORY,
        source_type=_source_type(DATASET_KEY_HIGHWAY_INCIDENTS),
        source_natural_key=natural_key,
    )
    title = synthesize_notice_title(notice_item)
    return HighwayIncidentState(
        feature_id=feature_id,
        category=TRAFFIC_NOTICE_CATEGORY,
        marker_icon=TRAFFIC_NOTICE_MARKER_ICON,
        marker_color=TRAFFIC_NOTICE_MARKER_COLOR,
        title=normalize_korean_text(title) or title,
        notice_type=safe_notice_type(incident.incident_type),
        natural_key=natural_key,
        occurred_at=parse_krex_occurrence(incident.occurred_date, incident.occurred_time),
        incident_type=incident.incident_type,
        incident_type_code=incident.incident_type_code,
        process_status=incident.process_status,
        process_status_code=incident.process_status_code,
        route_no=incident.route_no,
        route_name=incident.route_name,
        direction=incident.direction,
        point_name=incident.point_name,
        message=normalize_korean_text(incident.message),
        congestion_length=incident.congestion_length,
        coord=state_coordinate(incident.longitude, incident.latitude),
    )


def airport_state(airport: TransportAirport) -> AirportState:
    """공항. 자연키는 IATA 코드(``parse_airport``가 대문자로 맞춘다)."""
    feature_id = make_feature_id(
        bjd_code=None,
        kind=FeatureKind.PLACE.value,
        category=AIRPORT_CATEGORY,
        source_type=_source_type(DATASET_KEY_AIRPORTS),
        source_natural_key=airport.code,
    )
    coordinate = airport.coordinate
    return AirportState(
        feature_id=feature_id,
        category=AIRPORT_CATEGORY,
        marker_icon=AIRPORT_MARKER_ICON,
        marker_color=AIRPORT_MARKER_COLOR,
        name=normalize_korean_text(airport.name_korean) or airport.name_english or airport.code,
        name_english=airport.name_english,
        iata_code=airport.code,
        icao_code=airport.icao_code,
        municipality=normalize_korean_text(airport.municipality),
        coord=(
            state_coordinate(coordinate.lon, coordinate.lat) if coordinate is not None else None
        ),
        address=StateAddress(),
    )


def to_state_item(value: BaseModel, *, lookup_keys: tuple[str, ...] = ()) -> StateItem:
    """값 모델 → :class:`StateItem`. ``feature_id``·``coord``(있으면)를 모델에서 읽는다."""
    fields: Mapping[str, object] = value.__dict__
    feature_id = fields.get("feature_id")
    if not isinstance(feature_id, str) or not feature_id:
        raise ValueError(f"{type(value).__name__}에 feature_id가 없다.")
    coord = fields.get("coord")
    return StateItem(
        id=feature_id,
        value=value.model_dump_json(),
        coord=(coord.lon, coord.lat) if isinstance(coord, StateCoordinate) else None,
        lookup_keys=lookup_keys,
    )
