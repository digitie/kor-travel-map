"""휴게소 ↔ 휴게소 주유소(유가) 연결과 휴게소 정체(ADR-136).

입력은 kor-travel-transport 운영 export(2026-12-02)에서 고른 실제 행이다
(``golden/kor-travel-transport/rest-area-fuel-link-20261202.json``). 그날 운영 집합 전체
(휴게소 215 · 0615 586 · 유가 226)에서 이 규칙은 휴게소 214곳에 유가를 붙이고 유가 226행 중
222행을 잇는다 — 남은 4행은 휴게소가 없는 수도권제1순환선 단독 주유소, 남은 휴게소 1곳
(순천(순천))은 주유소가 없다. 노선·방향이 채워진 뒤를 흉내 낸 입력에서도 결과가 같다.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from kortravelmap.providers import kor_travel_transport as transport
from kortravelmap.providers.kor_travel_transport_state import (
    rest_area_food_states,
    rest_area_fuel_join_counts,
    rest_area_fuel_price_lookup_keys,
    rest_area_fuel_price_state,
    rest_area_state_build,
    rest_area_states,
)
from kortravelmap.providers.krex import rest_area_identity_name, rest_area_natural_key
from kortravelmap.providers.rest_area_food import (
    REST_AREA_FUEL_AUTO_METHODS,
    link_rest_area_fuel,
    link_rest_areas,
)

pytestmark = pytest.mark.unit

_FIXTURE = (
    Path(__file__).parent / "golden" / "kor-travel-transport" / "rest-area-fuel-link-20261202.json"
)


def _load() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    return data


def _areas() -> list[transport.TransportRestArea]:
    return [transport.parse_rest_area(row) for row in _load()["rest-areas"]]


def _foods() -> list[transport.TransportRestAreaFood]:
    return [transport.parse_rest_area_food(row) for row in _load()["rest-area-food"]]


def _fuels() -> list[transport.TransportRestAreaFuelPrice]:
    return [transport.parse_rest_area_fuel_price(row) for row in _load()["rest-area-fuel-prices"]]


def _attached(states: list[Any]) -> dict[str, list[str]]:
    """휴게소 이름 → 붙는 유가 행 이름(서비스 API ``_attach_rest_area_prices``와 같은 길)."""
    prices = {}
    for record in _fuels():
        price = rest_area_fuel_price_state(record)
        for key in rest_area_fuel_price_lookup_keys(price):
            prices[key] = price.service_area_name
    return {
        state.name: [
            prices[code] for code in state.fuel_link.station_codes if code in prices
        ]
        for state in states
    }


def test_the_fuel_export_carries_the_0615_standard_code() -> None:
    [first, *_] = _fuels()
    assert first.service_area_code == "B00001"
    assert first.std_rest_code == "000002"
    assert first.route_code == "0010"


def test_real_rows_attach_the_right_stations() -> None:
    attached = _attached(rest_area_states(_areas(), _foods()))
    assert attached == {
        # 한 방향 휴게소: 이름·행선지·노선 코드가 같은 주유소 하나.
        "강릉휴게소(강릉방향)": ["강릉(강릉)주유소"],
        "강릉휴게소(인천방향)": ["강릉(인천)주유소"],
        "서울만남휴게소(부산방향)": ["서울만남(부산)주유소"],
        "밀양영남루휴게소(울산방향)": ["밀양영남루(울산)주유소"],
        # 0615 상하행이 휴게소 행(up)과 주유소 행(down)에서 다르다 — 방향 코드를 보지 않아 맞는다.
        "구리휴게소(일산방향)": ["구리(일산)주유소"],
        # 0615 B 코드가 유가 B 코드와 어긋나는 행(유가 B00218 ↔ 0615 B00222) — 표준 코드로 맞는다.
        "매송휴게소(목포방향)": ["매송(목포)주유소"],
        "매송휴게소(서울방향)": ["매송(서울)주유소"],
        "성주휴게소(창원방향)": ["성주(창원)주유소"],
        # 0502에만 있는 옛 코드와 겹치는 휴게소(함양) — ADR-127 name_merged 연결의 노선 코드를 쓴다.
        "함양휴게소(대전방향)": ["함양(대전)주유소"],
        "함양휴게소(통영방향)": ["함양(통영)주유소"],
        "하남드림휴게소": ["하남드림주유소"],
        # 양방향 휴게소: 방향마다 주유소. 유가가 지금 있는 행만 붙는다.
        "덕평휴게소": ["덕평(인천)주유소"],
        "행담도휴게소": ["행담도(목포)주유소"],
        # 이름 앞부분 + 같은 노선 코드. 고정 입력에는 옥천(부산)·옥천(서울) 휴게소가 없다(리뷰어
        # 모의) — 그 0615 주유소 "옥천(…)"은 옥천만남에 붙지 않는다.
        "마장휴게소": ["마장복합(상)주유소"],
        "옥천만남휴게소": ["옥천만남의광장주유소"],
        # 주유소가 없는 휴게소.
        "순천휴게소(순천방향)": [],
    }


def test_neighbouring_stations_with_a_shared_prefix_are_not_attached() -> None:
    """"구리(일산)"에 "구리남양주(판교)"·근처 단독 "성남(구리)" 주유소가 붙지 않는다."""
    links = link_rest_area_fuel(
        [("구리(일산)::::", "구리(일산)")], _foods()
    )
    assert links["구리(일산)::::"].station_codes == ("000570",)


def test_the_link_does_not_move_when_route_and_direction_are_filled() -> None:
    """파서가 고쳐져 노선·방향이 채워지고 transport 키가 바뀌어도 정체·연결이 그대로다."""
    areas = _areas()
    before = rest_area_states(areas, _foods())
    filled = [
        replace(
            area,
            route_name="영동선",
            direction="하행",
            natural_key=f"{area.name.lower()}::영동선::하행",
        )
        for area in areas
    ]
    after = rest_area_states(filled, _foods())
    assert [state.feature_id for state in after] == [state.feature_id for state in before]
    assert [state.natural_key for state in after] == [state.natural_key for state in before]
    assert [state.fuel_link for state in after] == [state.fuel_link for state in before]
    assert after[0].route_name == "영동선"


def test_food_states_use_the_map_key_not_the_transport_key() -> None:
    areas = [
        replace(area, natural_key=f"{area.name.lower()}::영동선::하행") for area in _areas()
    ]
    foods = [
        replace(food, menus=(transport.TransportRestAreaFoodMenu(
            "1", "소떡소떡", 4500, True, None, None, "all_year", None
        ),))
        for food in _foods()
    ]
    states = rest_area_food_states(areas, foods, collected_at=datetime(2026, 12, 2, tzinfo=UTC))
    assert states
    assert all(state.natural_key.endswith("::::") for state in states)


def test_identity_keys_of_the_real_rows_do_not_move() -> None:
    """정체 정규화(공백·"휴게소"·"방향" 제거)가 운영 이름은 하나도 바꾸지 않는다(id 불변)."""
    for area in _areas():
        assert rest_area_natural_key(cast("Any", area)) == f"{area.name.strip().lower()}::::"


def test_colliding_identities_are_quarantined_and_the_rest_loads() -> None:
    """같은 이름의 두 행은 둘 다 빼고 나머지는 적재한다 — 적재 전체를 멈추지 않는다."""
    areas = _areas()
    twin = replace(areas[0], route_name="다른선", natural_key="x")
    build = rest_area_state_build([*areas, twin], _foods())
    assert [area.name for area in build.quarantined] == [areas[0].name, areas[0].name]
    assert len(build.states) == len(areas) - 1
    quality = build.quality_metadata()
    assert quality["identity_quarantined"] == 2
    assert quality["identity_alert"] is True
    assert rest_area_state_build(areas, _foods()).quality_metadata()["identity_alert"] is False


def test_spelling_variants_are_one_identity() -> None:
    """"덕평"·"덕평휴게소"·"덕평 휴게소"는 한 정체다 — 둘이 같은 snapshot에 오면 격리한다(둘이
    다른 정체로 갈려 주유소를 다투다 둘 다 유가를 잃지 않는다)."""
    deokpyeong = next(area for area in _areas() if area.name == "덕평")
    variant = replace(deokpyeong, name="덕평 휴게소", natural_key="덕평 휴게소::::")
    assert rest_area_natural_key(cast("Any", variant)) == "덕평::::"
    assert rest_area_identity_name("행담도휴게소") == "행담도"
    assert rest_area_identity_name("횡성휴게소(강릉방향)") == "횡성(강릉)"
    build = rest_area_state_build([deokpyeong, variant], _foods())
    assert build.states == []
    assert len(build.quarantined) == 2


def test_okcheon_simulation_prefix_takes_only_names_that_extend_the_rest_area() -> None:
    """리뷰어 모의: 옥천(부산)·옥천(서울) 휴게소를 뺀다. 옥천만남은 옥천만남의광장만 받는다.

    옛 규칙(양방향 앞부분)은 "옥천만남"이 "옥천"으로 시작해 옥천(부산)·옥천(서울) 주유소까지 붙였다.
    """
    links = link_rest_area_fuel([("옥천만남::::", "옥천만남")], _foods())
    assert links["옥천만남::::"].method == "name_prefix_route_code"
    assert links["옥천만남::::"].station_codes == ("000405",)


def test_a_station_named_like_another_0615_rest_area_is_not_a_prefix_match() -> None:
    foods = [
        _food("60", "가나휴게소", "rest_area", "0010"),
        _food("61", "가나다휴게소", "rest_area", "0010"),
        _food("62", "가나다(부산)주유소", "gas_station", "0010"),
    ]
    # Map에 "가나다" 휴게소가 없어도 0615에 있으니 "가나"의 앞부분 후보가 아니다.
    [link] = link_rest_area_fuel([("가나::::", "가나")], foods).values()
    assert link.method == "no_match"


def test_a_shorter_station_name_is_not_a_prefix_match() -> None:
    foods = [
        _food("70", "가나다휴게소", "rest_area", "0010"),
        _food("71", "가나(부산)주유소", "gas_station", "0010"),
    ]
    [link] = link_rest_area_fuel([("가나다::::", "가나다")], foods).values()
    assert link.method == "no_match"


# -- 규칙 경계(합성 행) ---------------------------------------------------------------


def _food(code: str, name: str, cls: Any, route: str | None, direction: Any = "up") -> Any:
    return transport.TransportRestAreaFood(code, name, cls, direction, route, None, ())


def test_two_name_matches_without_a_route_code_stay_unmatched() -> None:
    """노선 코드를 모르는 양방향 휴게소에 방향별 주유소 둘 — 고르지 않고 검토로."""
    foods = [
        _food("1", "가나(서울)주유소", "gas_station", "0010"),
        _food("2", "가나(부산)주유소", "gas_station", "0010", "down"),
    ]
    [link] = link_rest_area_fuel([("가나::::", "가나")], foods).values()
    assert link.method == "ambiguous"
    assert link.station_codes == ()
    assert link.candidates == ("1", "2")


def test_a_station_on_another_route_is_not_attached() -> None:
    foods = [
        _food("10", "가나휴게소", "rest_area", "0010"),
        _food("11", "가나주유소", "gas_station", "0500"),
    ]
    [link] = link_rest_area_fuel([("가나::::", "가나")], foods).values()
    assert link.method == "route_conflict"
    assert link.station_codes == ()


def test_a_unique_full_name_links_without_a_route_code() -> None:
    """0615 휴게소 연결이 없어도(노선 코드 모름) 행선지까지 같은 이름 하나면 붙는다."""
    foods = [_food("21", "가나(부산)주유소", "gas_station", "0010")]
    [link] = link_rest_area_fuel([("가나(부산)::::", "가나(부산)")], foods).values()
    assert (link.method, link.station_codes) == ("name_only", ("21",))
    assert link.method in REST_AREA_FUEL_AUTO_METHODS


def test_a_station_claimed_by_two_rest_areas_goes_to_review() -> None:
    foods = [
        _food("30", "가나휴게소", "rest_area", "0010"),
        _food("31", "가나다휴게소", "rest_area", "0010"),
        _food("32", "가나다라주유소", "gas_station", "0010"),
    ]
    links = link_rest_area_fuel([("가나::::", "가나"), ("가나다::::", "가나다")], foods)
    assert {key: link.method for key, link in links.items()} == {
        "가나::::": "shared_station",
        "가나다::::": "shared_station",
    }
    assert all(link.candidates == ("32",) for link in links.values())


def test_an_exactly_claimed_station_is_not_reused_by_a_prefix_match() -> None:
    foods = [
        _food("40", "가나휴게소", "rest_area", "0010"),
        _food("41", "가나다휴게소", "rest_area", "0010"),
        _food("42", "가나다주유소", "gas_station", "0010"),
    ]
    links = link_rest_area_fuel([("가나::::", "가나"), ("가나다::::", "가나다")], foods)
    assert links["가나다::::"].station_codes == ("42",)
    assert links["가나::::"].method == "no_match"


def test_the_rest_link_is_reused_when_given() -> None:
    foods = [
        _food("50", "가나휴게소", "rest_area", "0010"),
        _food("51", "가나주유소", "gas_station", "0010"),
    ]
    areas = [("가나::::", "가나")]
    rest_links = link_rest_areas(areas, foods)
    assert link_rest_area_fuel(areas, foods, rest_links) == link_rest_area_fuel(areas, foods)


# -- 잇는 비율(관측) -----------------------------------------------------------------


def _join_of(states: list[Any]) -> Any:
    prices = [rest_area_fuel_price_state(record) for record in _fuels()]
    return rest_area_fuel_join_counts(
        states, prices, min_rate=0.5, measured_at=datetime(2026, 12, 2, tzinfo=UTC)
    )


def test_join_counts_follow_the_same_codes_the_api_attaches() -> None:
    states = rest_area_states(_areas(), _foods())
    join = _join_of(states)
    attached = sum(len(names) for names in _attached(states).values())
    assert (join.total, join.matched) == (len(_fuels()), attached)
    assert join.unmatched == join.total - join.matched - join.ambiguous
    assert not join.below_min


def test_join_counts_say_zero_when_the_links_are_gone() -> None:
    states = [
        state.model_copy(update={"fuel_link": None})
        for state in rest_area_states(_areas(), _foods())
    ]
    join = _join_of(states)
    assert (join.matched, join.rate, join.below_min) == (0, 0.0, True)


def test_review_candidates_count_as_ambiguous() -> None:
    [state, *_] = rest_area_states(_areas(), _foods())
    code = _fuels()[0].std_rest_code
    assert code is not None
    review = state.model_copy(update={"fuel_link": state.fuel_link.model_copy(
        update={"method": "ambiguous", "station_codes": [], "candidates": [code]}
    )})
    join = _join_of([review])
    assert (join.matched, join.ambiguous) == (0, 1)
