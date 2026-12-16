"""휴게소 먹거리 표면(ADR-127) — 휴게소·주유소 상세와 관리자 검토 목록을 가짜 Valkey로 잰다.

실제 Valkey 교체·GEO는 ``tests/integration/test_valkey_transport_state.py``가 소유한다.
여기서는 응답 모양,
주유소 짝 규칙 적용(자동/검토), 데이터셋 미적재·읽기 실패 때 상세가 그대로 나가는지를 본다.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kortravelmap.dto.transport_state import (
    FuelStationState,
    RestAreaFoodState,
    RestAreaFuelLinkState,
    RestAreaFuelPriceState,
    RestAreaMenuItemState,
    RestAreaState,
    RestAreaStationPairState,
    StateAddress,
    StateCoordinate,
)
from kortravelmap.infra.valkey_state import (
    GenerationMeta,
    JoinCounts,
    StateNotLoaded,
    StateStoreError,
)

from kortravelmap.api.app import create_app
from kortravelmap.api.route_policy import ROUTE_POLICIES, RoutePolicy
from kortravelmap.api.settings import ApiSettings
from kortravelmap.api.transport_state_service import get_state_store, set_state_store_for_test

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 11, 27, 20, 0, tzinfo=UTC)
_REST_DOWN = "f_global_p_rest_down"
_REST_UP = "f_global_p_rest_up"
_REST_FAR = "f_global_p_rest_nofood"
_STATION_DOWN = "f_global_p_station_down"
_STATION_LOCAL = "f_global_p_station_local"


def _rest(
    feature_id: str, name: str, fuel_link: RestAreaFuelLinkState | None = None
) -> RestAreaState:
    return RestAreaState(
        feature_id=feature_id, category="06040101", marker_icon="fast-food", marker_color="P-06",
        name=name, natural_key=f"{feature_id}::::", coord=StateCoordinate(lon=128.2, lat=36.4),
        address=StateAddress(), fuel_link=fuel_link,
    )


_PRICE_LINKED = "f_global_r_price_linked"
_PRICE_ALONE = "f_global_r_price_alone"


def _price(feature_id: str, code: str, std: str, name: str) -> RestAreaFuelPriceState:
    return RestAreaFuelPriceState(
        feature_id=feature_id, service_area_code=code, service_area_name=name,
        std_rest_code=std, route_code="0100", route_name="남해선", direction="부산",
        oil_company="AD", gasoline_price=1830, diesel_price=1820, observed_at=_NOW,
    )


def _food(
    feature_id: str,
    name: str,
    direction: Any,
    stations: list[RestAreaStationPairState] | None = None,
) -> RestAreaFoodState:
    return RestAreaFoodState(
        feature_id=feature_id, rest_area_name=name, natural_key=f"{feature_id}::::",
        coord=StateCoordinate(lon=128.2, lat=36.4), std_rest_code="000101", ex_name=name,
        route_code="0010", route_name="경부선", direction_code=direction, link_method="name_exact",
        link_confidence=1.0, menu_count=2, price_min=4500, price_median=4500, price_max=9000,
        menus=[
            RestAreaMenuItemState(name="소떡소떡", price=4500, tags=["best"], season="all_year"),
            RestAreaMenuItemState(name="국밥", price=9000, tags=[]),
        ],
        recommended_menus=["국밥", "소떡소떡"],
        featured=[
            RestAreaMenuItemState(name="소떡소떡", price=4500, tags=["best"], season="all_year")
        ],
        seasonal=[], menu_updated_on=date(2026, 1, 9), source_collected_at=_NOW,
        stations=stations or [],
    )


def _pair(feature_id: str, name: str, distance: float, confidence: float, method: str) -> Any:
    return RestAreaStationPairState(
        feature_id=feature_id, name=name, distance_m=distance, confidence=confidence,
        method=method, automatic=confidence >= 0.8,
    )


def _station(feature_id: str, name: str) -> FuelStationState:
    return FuelStationState(
        feature_id=feature_id, category="06010101", marker_icon="fuel", marker_color="P-08",
        name=name, natural_key=feature_id, coord=StateCoordinate(lon=128.2001, lat=36.4001),
        address=StateAddress(), prices=[], source_last_seen_at=_NOW,
    )


_VALUES: dict[str, dict[str, str]] = {
    "transport.rest_areas": {
        _REST_DOWN: _rest(
            _REST_DOWN, "사천휴게소(부산방향)",
            RestAreaFuelLinkState(
                method="name_route_code", confidence=1.0, station_codes=["000300"]
            ),
        ).model_dump_json(),
        _REST_UP: _rest(
            _REST_UP, "사천휴게소(순천방향)",
            RestAreaFuelLinkState(
                method="ambiguous", confidence=0.0, station_codes=[],
                candidates=["000301", "000302"],
            ),
        ).model_dump_json(),
        _REST_FAR: _rest(_REST_FAR, "없는휴게소(서울방향)").model_dump_json(),
    },
    "transport.rest_area_food": {
        _REST_DOWN: _food(
            _REST_DOWN, "사천휴게소(부산방향)", "down",
            [
                _pair(_STATION_DOWN, "YM21유통 사천(하)주유소/충전소", 14.0, 0.85,
                      "name_updown_nearest"),
                _pair(_STATION_LOCAL, "상서현대셀프", 190.0, 0.3, "distance_only"),
            ],
        ).model_dump_json(),
        # 이전 세대에는 추천 키가 없었다.
        _REST_UP: _food(_REST_UP, "사천휴게소(순천방향)", "up").model_dump_json(
            exclude={"recommended_menus", "menu_recommendations"}
        ),
    },
    "transport.fuel_stations": {
        _STATION_DOWN: _station(_STATION_DOWN, "YM21유통 사천(하)주유소/충전소").model_dump_json(),
        _STATION_LOCAL: _station(_STATION_LOCAL, "상서현대셀프").model_dump_json(),
    },
    "transport.rest_area_fuel_prices": {
        _PRICE_LINKED: _price(
            _PRICE_LINKED, "B00099", "000300", "사천(부산)주유소"
        ).model_dump_json(),
        _PRICE_ALONE: _price(
            _PRICE_ALONE, "B00500", "000507", "성남(구리)주유소"
        ).model_dump_json(),
    },
}
_LEGACY_REST_DOWN = "f_global_p_rest_down_before_route_direction"
_LOOKUP = {
    "transport.rest_area_food": {_STATION_DOWN: _REST_DOWN},
    # ADR-136: 노선·방향이 채워지기 전 id(``이름::::``)가 지금 휴게소의 lookup 별칭이다.
    "transport.rest_areas": {_LEGACY_REST_DOWN: _REST_DOWN},
    "transport.rest_area_fuel_prices": {"000300": _PRICE_LINKED, "000507": _PRICE_ALONE},
}


class _FakeStore:
    fail: dict[str, type[Exception]] = {}
    join: JoinCounts | None = None

    async def current_meta(self, dataset: str) -> GenerationMeta:
        if dataset in self.fail:
            raise self.fail[dataset](dataset)
        return GenerationMeta(
            dataset=dataset, generation="g-1", count=len(_VALUES.get(dataset, {})), geo_count=0,
            lookup_count=0, duplicates=0, source_collected_at=_NOW, loaded_at=_NOW, run_id=None,
            guard_override=False,
            join=self.join if dataset == "transport.rest_area_fuel_prices" else None,
        )

    async def get_values(self, dataset: str, generation: str, ids: list[str]) -> list[str | None]:
        return [_VALUES.get(dataset, {}).get(key) for key in ids]

    async def lookup(self, dataset: str, generation: str, keys: list[str]) -> list[str | None]:
        return [_LOOKUP.get(dataset, {}).get(key) for key in keys]

    async def ping(self) -> None:
        return None

    async def generation_items(self, dataset: str, generation: str) -> dict[str, bytes]:
        return {key: value.encode() for key, value in _VALUES.get(dataset, {}).items()}


@pytest.fixture
def client() -> Iterator[TestClient]:
    set_state_store_for_test(None)
    _FakeStore.fail = {}
    _FakeStore.join = None
    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    app.dependency_overrides[get_state_store] = _FakeStore
    yield TestClient(app)
    set_state_store_for_test(None)


def test_rest_area_detail_carries_the_food_summary(client: TestClient) -> None:
    response = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["food"]["std_rest_code"] == "000101"
    assert data["food"]["recommended_menus"] == ["국밥", "소떡소떡"]
    assert data["food"]["featured"][0] == {
        "name": "소떡소떡", "price": 4500, "tags": ["best"], "season": "all_year",
    }
    assert data["food"]["attribution"] == "한국도로공사"
    assert data["food_freshness"]["dataset"] == "transport.rest_area_food"
    # 검토 짝(automatic=false)은 서비스 응답에 싣지 않는다.
    assert [entry["automatic"] for entry in data["food"]["stations"]] == [True]


def test_old_food_without_picks_uses_empty_list(client: TestClient) -> None:
    data = client.get(f"/v1/service/transport/rest-areas/{_REST_UP}").json()["data"]
    assert data["food"]["recommended_menus"] == []
    assert data["food"]["menu_recommendations"] == []
    assert data["food"]["featured"][0]["name"] == "소떡소떡"


def test_food_read_rechecks_picks_against_stored_menus(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = _VALUES["transport.rest_area_food"]
    raw = json.loads(values[_REST_DOWN])
    raw.pop("menu_recommendations")
    raw["recommended_menus"] = ["반대 방향", "소떡소떡", "소떡소떡", "국밥"]
    monkeypatch.setitem(values, _REST_DOWN, json.dumps(raw))
    data = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").json()["data"]
    assert data["food"]["recommended_menus"] == ["소떡소떡", "국밥"]
    assert data["food"]["menu_recommendations"] == [
        {"name": "소떡소떡", "matched": True}, {"name": "국밥", "matched": True},
    ]


@pytest.mark.parametrize("legacy", [False, True])
def test_both_details_recheck_the_same_ranked_food(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, legacy: bool,
) -> None:
    values = _VALUES["transport.rest_area_food"]
    raw = json.loads(values[_REST_DOWN])
    expected = [{"name": "소떡소떡", "matched": True}]
    if legacy:
        raw.pop("menu_recommendations")
        raw["recommended_menus"] = ["단종", "소떡소떡"]
    else:
        expected.insert(0, {"name": "옥수수빵", "matched": False})
        raw["menu_recommendations"] = [
            {"name": "없는 메뉴", "matched": True}, {"name": "국밥", "matched": False},
            {"name": "https://example.com", "matched": False}, {"name": "국밥", "matched": 1},
            *expected, *expected,
        ]
    monkeypatch.setitem(values, _REST_DOWN, json.dumps(raw))
    rest = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").json()["data"]
    station = client.get(f"/v1/service/transport/fuel-stations/{_STATION_DOWN}").json()["data"]
    for food in (rest["food"], station["rest_area_food"]["rest_area"]):
        assert food["menu_recommendations"] == expected
        assert food["recommended_menus"] == ["소떡소떡"]
        assert food["menus"] == raw["menus"]
        assert food["featured"] == raw["featured"]


@pytest.mark.parametrize("guidance_only", [True, False])
def test_both_details_recheck_guidance_and_nfc_in_cached_food(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, guidance_only: bool,
) -> None:
    values = _VALUES["transport.rest_area_food"]
    raw = json.loads(values[_REST_DOWN])
    raw["menus"][0].update(name="매장 안내", price=0)
    if guidance_only:
        raw["menus"] = raw["menus"][:1]
        raw["menu_count"] = 1
    raw["menu_recommendations"] = [
        {"name": unicodedata.normalize("NFD", "매장 안내"), "matched": False},
        {"name": "군밤", "matched": False},
        {"name": unicodedata.normalize("NFD", "국밥"), "matched": True},
    ]
    monkeypatch.setitem(values, _REST_DOWN, json.dumps(raw))
    rest = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").json()["data"]
    station = client.get(f"/v1/service/transport/fuel-stations/{_STATION_DOWN}").json()["data"]
    expected = [] if guidance_only else [
        {"name": "군밤", "matched": False}, {"name": "국밥", "matched": True},
    ]
    for food in (rest["food"], station["rest_area_food"]["rest_area"]):
        assert food["menu_recommendations"] == expected
        assert food["recommended_menus"] == ([] if guidance_only else ["국밥"])
        assert food["menus"] == raw["menus"]


def test_unmatched_only_never_restores_outdated_legacy_names(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = _VALUES["transport.rest_area_food"]
    raw = json.loads(values[_REST_DOWN])
    for picks in ([], [{"name": "옛날과자", "matched": False}]):
        raw["menu_recommendations"] = picks
        monkeypatch.setitem(values, _REST_DOWN, json.dumps(raw))
        food = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").json()["data"]["food"]
        assert food["menu_recommendations"] == picks
        assert food["recommended_menus"] == []


def test_mismatched_food_id_never_leaks_recommendations_to_either_detail(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = _VALUES["transport.rest_area_food"]
    raw = json.loads(values[_REST_DOWN])
    raw["feature_id"] = _REST_UP
    monkeypatch.setitem(values, _REST_DOWN, json.dumps(raw))
    rest = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").json()["data"]
    station = client.get(f"/v1/service/transport/fuel-stations/{_STATION_DOWN}").json()["data"]
    assert rest["food"] is None
    assert station["rest_area_food"] is None


def test_rest_area_without_a_link_or_dataset_keeps_the_detail(client: TestClient) -> None:
    far = client.get(f"/v1/service/transport/rest-areas/{_REST_FAR}").json()["data"]
    assert far["food"] is None
    _FakeStore.fail = {"transport.rest_area_food": StateNotLoaded}
    body = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").json()["data"]
    assert body["food"] is None
    assert body["food_freshness"] is None
    _FakeStore.fail = {"transport.rest_area_food": StateStoreError}
    assert client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").status_code == 200


def test_fuel_station_detail_pairs_the_same_direction_rest_area(client: TestClient) -> None:
    data = client.get(f"/v1/service/transport/fuel-stations/{_STATION_DOWN}").json()["data"]
    paired = data["rest_area_food"]
    assert paired["rest_area"]["feature_id"] == _REST_DOWN
    assert paired["rest_area"]["recommended_menus"] == ["국밥", "소떡소떡"]
    assert [pair["automatic"] for pair in paired["rest_area"]["stations"]] == [True]
    assert paired["method"] == "name_updown_nearest"
    assert paired["confidence"] >= 0.8
    assert paired["distance_m"] == 14.0


def test_an_uncertain_pair_is_not_shown(client: TestClient) -> None:
    data = client.get(f"/v1/service/transport/fuel-stations/{_STATION_LOCAL}").json()["data"]
    assert data["rest_area_food"] is None
    assert data["food_freshness"]["dataset"] == "transport.rest_area_food"


def test_review_lists_unlinked_rest_areas_and_uncertain_pairs(client: TestClient) -> None:
    assert ROUTE_POLICIES["/v1/ops/rest-area-food/review"] is RoutePolicy.OPERATOR
    response = client.get("/v1/ops/rest-area-food/review")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["rest_area_count"] == 3
    assert data["linked_count"] == 2
    assert [area["feature_id"] for area in data["unlinked_rest_areas"]] == [_REST_FAR]
    assert data["station_count"] == 2
    assert data["automatic_count"] == 1
    assert [pair["station_feature_id"] for pair in data["station_pairs"]] == [_STATION_LOCAL]
    everything = client.get(
        "/v1/ops/rest-area-food/review", params={"include_automatic": "true"}
    ).json()["data"]["station_pairs"]
    assert {pair["station_feature_id"] for pair in everything} == {_STATION_DOWN, _STATION_LOCAL}


def test_review_is_503_when_a_dataset_is_missing(client: TestClient) -> None:
    _FakeStore.fail = {"transport.rest_area_food": StateNotLoaded}
    assert client.get("/v1/ops/rest-area-food/review").status_code == 503


def test_rest_area_gets_the_prices_of_its_linked_stations(client: TestClient) -> None:
    """ADR-136: 휴게소 값의 0615 코드(fuel_link.station_codes)로 유가를 찾는다."""
    down = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").json()["data"]
    assert [row["std_rest_code"] for row in down["item"]["fuel_prices"]] == ["000300"]
    assert down["fuel_price_freshness"]["dataset"] == "transport.rest_area_fuel_prices"
    # 모호한 연결은 붙이지 않는다(검토 후보만 남는다).
    up = client.get(f"/v1/service/transport/rest-areas/{_REST_UP}").json()["data"]
    assert up["item"]["fuel_prices"] == []
    # 연결 값이 없는 옛 휴게소 값(fuel_link=null)도 그대로 읽힌다.
    far = client.get(f"/v1/service/transport/rest-areas/{_REST_FAR}").json()["data"]
    assert far["item"]["fuel_prices"] == []
    assert far["item"]["fuel_link"] is None


def test_review_lists_fuel_links_to_check_and_unlinked_prices(client: TestClient) -> None:
    data = client.get("/v1/ops/rest-area-food/review").json()["data"]
    assert data["fuel_linked_count"] == 1
    assert [(row["feature_id"], row["method"], row["candidates"]) for row in data[
        "fuel_link_reviews"
    ]] == [(_REST_UP, "ambiguous", ["000301", "000302"])]
    assert data["fuel_price_count"] == 2
    assert [row["std_rest_code"] for row in data["unlinked_fuel_prices"]] == ["000507"]


def test_review_without_a_fuel_price_generation_still_answers(client: TestClient) -> None:
    _FakeStore.fail = {"transport.rest_area_fuel_prices": StateNotLoaded}
    response = client.get("/v1/ops/rest-area-food/review")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["fuel_price_count"] == 0
    assert data["unlinked_fuel_prices"] == []


def _join(total: int, matched: int, min_rate: float = 0.5) -> JoinCounts:
    return JoinCounts(
        total=total, matched=matched, ambiguous=1, min_rate=min_rate, measured_at=_NOW
    )


@pytest.mark.parametrize(
    ("join", "status", "reason"),
    [
        (_join(226, 222), "ok", None),
        (_join(226, 100), "degraded", "below_min_rate"),
        (_join(226, 0), "unavailable", "no_matches"),
        (None, "unavailable", "not_measured"),
    ],
)
def test_fuel_price_freshness_does_not_claim_ok_when_nothing_joins(
    client: TestClient, join: JoinCounts | None, status: str, reason: str | None
) -> None:
    """ADR-136: 값이 있어도 휴게소에 붙는 행이 없으면 join.status가 ok가 아니다."""
    _FakeStore.join = join
    data = client.get(f"/v1/service/transport/rest-areas/{_REST_DOWN}").json()["data"]
    freshness = data["fuel_price_freshness"]
    assert (freshness["join"]["status"], freshness["join"]["reason"]) == (status, reason)
    if join is not None:
        assert freshness["join"]["matched"] == join.matched
        assert freshness["join"]["unmatched"] == join.total - join.matched - 1
    # 휴게소 자체의 신선도에는 join이 없다.
    assert data["freshness"]["join"] is None


def test_the_status_surface_shows_the_join(client: TestClient) -> None:
    _FakeStore.join = _join(226, 0)
    body = client.get("/v1/service/transport/status").json()["data"]
    by_name = {row["dataset"]: row for row in body["datasets"]}
    fuel = by_name["transport.rest_area_fuel_prices"]
    assert fuel["loaded"] is True
    assert fuel["freshness"]["join"]["status"] == "unavailable"
    assert fuel["freshness"]["join"]["reason"] == "no_matches"
    assert by_name["transport.rest_areas"]["freshness"]["join"] is None


def test_review_survives_a_broken_fuel_price_generation(client: TestClient) -> None:
    _FakeStore.fail = {"transport.rest_area_fuel_prices": StateStoreError}
    response = client.get("/v1/ops/rest-area-food/review")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["unlinked_fuel_prices"] == []
    assert data["fuel_price_error"]
    assert data["fuel_link_reviews"]  # 연결 검토는 그대로 나온다


def test_an_old_rest_area_id_still_finds_the_rest_area(client: TestClient) -> None:
    """ADR-136 한 번의 정체 변화: 옛 상태 id로 물어도 지금 휴게소를 준다(id는 지금 것)."""
    response = client.get(f"/v1/service/transport/rest-areas/{_LEGACY_REST_DOWN}")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["item"]["feature_id"] == _REST_DOWN
    assert data["food"]["std_rest_code"] == "000101"
    assert data["food"]["recommended_menus"] == ["국밥", "소떡소떡"]
    assert client.get("/v1/service/transport/rest-areas/f_global_p_unknown").status_code == 404
