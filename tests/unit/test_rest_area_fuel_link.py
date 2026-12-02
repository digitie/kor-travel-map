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
    rest_area_legacy_feature_id,
    rest_area_state_build,
    rest_area_state_item,
    rest_area_states,
)
from kortravelmap.providers.krex import (
    drop_superseded_legacy_rest_areas,
    legacy_rest_area_natural_key,
    plan_rest_area_identity_renames,
    rest_area_natural_key,
    rest_areas_to_bundles,
)
from kortravelmap.providers.rest_area_food import (
    REST_AREA_FUEL_AUTO_METHODS,
    link_rest_area_fuel,
    link_rest_areas,
    with_rest_area_links,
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


def _filled(areas: list[transport.TransportRestArea]) -> list[transport.TransportRestArea]:
    """파서 수정 뒤(transport#324)를 흉내 낸다 — 노선·방향이 채워지고 transport 키가 따라 바뀐다.

    실제 값 대신 0615 연결의 노선·상하행을 쓴다(키 모양만 중요하다).
    """
    links = link_rest_areas([(a.natural_key, a.name) for a in areas], _foods())
    out = []
    for area in areas:
        food = links[area.natural_key].food
        route = food.route_code if food is not None else "0000"
        direction = {"up": "상행", "down": "하행"}.get(food.direction or "", "") if food else ""
        out.append(replace(
            area,
            route_name=route,
            direction=direction,
            natural_key="::".join(v.strip().lower() for v in (area.name, route, direction)),
        ))
    return out


def test_map_key_equals_the_transport_key_before_and_after_the_parser_fix() -> None:
    """ADR-136(소유자 결정): Map 키 = transport 키(``name::route::direction``)."""
    for area in [*_areas(), *_filled(_areas())]:
        assert rest_area_natural_key(cast("Any", area)) == area.natural_key
    [first, *_] = _areas()
    with pytest.raises(transport.TransportExportContractError, match="자연키 불일치"):
        rest_area_states([replace(first, natural_key="다른::키::값")], _foods())


def test_the_one_time_key_change_keeps_links_and_aliases_the_old_ids() -> None:
    """파서 수정 뒤 id는 한 번 바뀐다 — 주유소 연결은 그대로, 옛 id는 lookup 별칭으로 남는다."""
    before = rest_area_states(_areas(), _foods())
    after = rest_area_states(_filled(_areas()), _foods())
    assert [state.fuel_link for state in after] == [state.fuel_link for state in before]
    assert all(b.feature_id != a.feature_id for b, a in zip(before, after, strict=True))
    # 옛 세대의 id가 새 세대 항목의 lookup 별칭이다(상세 API가 옛 id로도 찾는다).
    assert [rest_area_legacy_feature_id(state) for state in after] == [
        state.feature_id for state in before
    ]
    assert [rest_area_state_item(state).lookup_keys for state in after] == [
        (state.feature_id,) for state in before
    ]
    # 아직 비어 있는 키에는 별칭이 없다(같은 id다).
    assert all(rest_area_legacy_feature_id(state) is None for state in before)
    assert after[0].route_name is not None


def test_the_rename_plan_pairs_every_real_rest_area_once() -> None:
    """PG Feature 정체를 옮길 장치가 없어 짝은 보고용이다 — 운영 고정 입력 16곳이 모두 하나씩 짝."""
    old = [area.natural_key for area in _areas()]
    new = [area.natural_key for area in _filled(_areas())]
    renames, ambiguous = plan_rest_area_identity_renames(old, new)
    assert renames == dict(zip(old, new, strict=True))
    assert ambiguous == []
    # 새 키가 이미 섞여 있거나 옛 키가 아직 오면 짝짓지 않는다.
    assert plan_rest_area_identity_renames(old, old) == ({}, [])
    assert plan_rest_area_identity_renames(new, new) == ({}, [])


def test_two_new_keys_for_one_old_name_are_ambiguous() -> None:
    renames, ambiguous = plan_rest_area_identity_renames(
        ["덕평::::"], ["덕평::영동선::상행", "덕평::영동선::하행"]
    )
    assert renames == {}
    assert ambiguous == ["덕평::::"]


def test_food_states_use_the_map_key() -> None:
    foods = [
        replace(food, menus=(transport.TransportRestAreaFoodMenu(
            "1", "소떡소떡", 4500, True, None, None, "all_year", None
        ),))
        for food in _foods()
    ]
    states = rest_area_food_states(
        _filled(_areas()), foods, collected_at=datetime(2026, 12, 2, tzinfo=UTC)
    )
    assert states
    assert all(state.natural_key.count("::") == 2 for state in states)
    assert not any(state.natural_key.endswith("::::") for state in states)


def test_colliding_keys_are_quarantined_and_the_rest_loads() -> None:
    """같은 키의 두 행은 둘 다 빼고 나머지는 적재한다 — 적재 전체를 멈추지 않는다."""
    areas = _areas()
    twin = replace(areas[0], phone_number="000-0000-0000")
    build = rest_area_state_build([*areas, twin], _foods())
    assert [area.name for area in build.quarantined] == [areas[0].name, areas[0].name]
    assert len(build.states) == len(areas) - 1
    quality = build.quality_metadata()
    assert quality["identity_quarantined"] == 2
    assert quality["identity_alert"] is True
    assert rest_area_state_build(areas, _foods()).quality_metadata()["identity_alert"] is False


def test_a_name_seen_on_two_routes_is_two_identities() -> None:
    """노선·방향이 키에 들어가므로 같은 이름이라도 노선이 다르면 다른 휴게소다(격리하지 않는다)."""
    [first, *_] = _filled(_areas())
    other = replace(
        first,
        route_name="다른선",
        natural_key="::".join((first.name.lower(), "다른선", first.direction or "")),
    )
    build = rest_area_state_build([first, other], _foods())
    assert build.quarantined == []
    assert len(build.states) == 2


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


async def test_the_pg_place_points_at_the_state_item() -> None:
    """PG 휴게소 place와 Valkey 휴게소 상태는 다른 id다 — place의 transport_ref가 상태 id를 준다."""
    areas = _filled(_areas())
    bundles = await rest_areas_to_bundles(
        cast("Any", with_rest_area_links(areas, _foods())), fetched_at=datetime.now(UTC)
    )
    states = {state.natural_key: state for state in rest_area_states(areas, _foods())}
    for bundle in bundles:
        ref = bundle.feature.detail.facility_info["transport_ref"]  # type: ignore[union-attr]
        state = states[ref["natural_key"]]
        assert ref["kind"] == "rest_area"
        assert ref["state_feature_id"] == state.feature_id
        # 운영 PG는 역지오코딩 bjd로 다른 f_*를 만들고 저장 id는 UUID다
        # (이 시험은 geocoder 없이 돈다).
        assert bundle.source_record.raw_data["transport_ref"] == ref
    linked = [b for b in bundles if b.feature.detail.facility_info.get("ex_link")]  # type: ignore[union-attr]
    assert linked
    assert all(
        b.feature.detail.facility_info["transport_ref"]["std_rest_code"]  # type: ignore[union-attr]
        == b.feature.detail.facility_info["ex_link"]["std_rest_code"]  # type: ignore[union-attr]
        for b in linked
    )


# -- transport 3일 창의 겹침(옛 키·새 키가 한 export에, ADR-136 B2) ------------------------------


def test_an_export_with_both_key_forms_keeps_links_and_supersedes_the_old_rows() -> None:
    """transport는 3일 창 안의 옛 ``이름::::`` 행을 새 키 행과 함께 낸다.

    옛 행만 빼고 연결은 그대로다.
    """
    legacy = _areas()
    filled = _filled(legacy)
    both = [*legacy, *filled]
    clean = rest_area_state_build(filled, _foods())
    overlap = rest_area_state_build(both, _foods())
    assert [s.natural_key for s in overlap.states] == [s.natural_key for s in clean.states]
    assert [s.fuel_link for s in overlap.states] == [s.fuel_link for s in clean.states]
    assert overlap.quarantined == []
    quality = overlap.quality_metadata()
    assert quality["legacy_rows_superseded"] == len(legacy)
    assert quality["identity_legacy_aliases"] == len(legacy)
    assert quality["identity_legacy_alias_ambiguous"] == 0
    # 옛 id가 새 휴게소 항목의 별칭이다.
    before_ids = {state.feature_id for state in rest_area_states(legacy, _foods())}
    aliases = {key for item in overlap.state_items() for key in item.lookup_keys}
    assert aliases == before_ids
    # 먹거리도 겹침에 흔들리지 않는다.
    foods = [
        replace(food, menus=(transport.TransportRestAreaFoodMenu(
            "1", "소떡소떡", 4500, True, None, None, "all_year", None
        ),))
        for food in _foods()
    ]
    at = datetime(2026, 12, 2, tzinfo=UTC)
    assert [
        (s.natural_key, s.std_rest_code)
        for s in rest_area_food_states(both, foods, collected_at=at)
    ] == [
        (s.natural_key, s.std_rest_code)
        for s in rest_area_food_states(filled, foods, collected_at=at)
    ]


def test_the_pg_path_supersedes_before_linking_and_pairs_every_rest_area() -> None:
    """PG 적재: 0615 연결 전에 옛 행을 빼야 같은 이름 둘이 코드를 다투지 않는다.

    짝은 전부 하나씩이다.
    """
    legacy = _areas()
    filled = _filled(legacy)
    kept, superseded = drop_superseded_legacy_rest_areas(cast("Any", [*legacy, *filled]))
    assert len(superseded) == len(legacy)
    linked = with_rest_area_links(cast("Any", kept), _foods())
    assert [a.ex_std_rest_code for a in linked] == [
        a.ex_std_rest_code for a in with_rest_area_links(filled, _foods())
    ]
    assert any(a.ex_std_rest_code for a in linked)
    renames, ambiguous = plan_rest_area_identity_renames(
        [a.natural_key for a in legacy], [a.natural_key for a in kept]
    )
    assert len(renames) == len(legacy)
    assert ambiguous == []


def test_a_legacy_row_without_a_filled_twin_stays() -> None:
    legacy = _areas()
    filled = _filled(legacy[:1])
    kept, superseded = drop_superseded_legacy_rest_areas(cast("Any", [*legacy, *filled]))
    assert [a.natural_key for a in superseded] == [legacy[0].natural_key]
    assert len(kept) == len(legacy)


def test_the_legacy_key_survives_names_with_the_separator() -> None:
    assert legacy_rest_area_natural_key("강릉(강릉)::영동선::하행") == "강릉(강릉)::::"
    assert legacy_rest_area_natural_key("a::b::영동선::하행") == "a::b::::"
    assert legacy_rest_area_natural_key("a::b::::") == "a::b::::"
    assert legacy_rest_area_natural_key("이름만") == "이름만"


def test_an_old_id_shared_by_two_routes_gets_no_alias() -> None:
    """같은 이름이 두 노선에 있으면 옛 id가 둘을 가리킨다 — 별칭을 달지 않고 metadata에 센다."""
    [first, *_] = _filled(_areas())
    other = replace(
        first,
        route_name="다른선",
        natural_key="::".join((first.name.lower(), "다른선", first.direction or "")),
    )
    build = rest_area_state_build([first, other], _foods())
    assert all(item.lookup_keys == () for item in build.state_items())
    assert build.quality_metadata()["identity_legacy_alias_ambiguous"] == 2
    assert build.quality_metadata()["identity_legacy_aliases"] == 0


async def test_state_feature_id_matches_for_a_legacy_key_too() -> None:
    """원천이 노선·방향을 비워 주는 지금(``이름::::``)도 PG place의 state_feature_id가 상태 id다."""
    areas = _areas()
    bundles = await rest_areas_to_bundles(cast("Any", areas), fetched_at=datetime.now(UTC))
    states = {state.natural_key: state for state in rest_area_states(areas, _foods())}
    for bundle in bundles:
        ref = bundle.feature.detail.facility_info["transport_ref"]  # type: ignore[union-attr]
        assert ref["natural_key"].endswith("::::")
        assert ref["state_feature_id"] == states[ref["natural_key"]].feature_id
