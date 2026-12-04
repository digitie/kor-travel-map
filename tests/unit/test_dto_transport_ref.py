"""``PlaceTransportRef`` — transport 기준정보 place의 kor-travel-transport 조회 키 검증."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from kortravelmap.dto import (
    TRANSPORT_REF_KEY,
    AirportTransportRef,
    FerryPortTransportRef,
    FuelStationTransportRef,
    PlaceDetail,
    PlaceTransportRef,
    RailStationTransportRef,
    RestAreaTransportRef,
    optional_ref_text,
)

pytestmark = pytest.mark.unit

_ADAPTER: TypeAdapter[PlaceTransportRef] = TypeAdapter(PlaceTransportRef)

_SEOUL: dict[str, Any] = {
    "kind": "rail_station",
    "anchor_identity_key": "서울교통공사|1호선|133|서울역",
    "lines": [
        {"identity_key": "서울교통공사|1호선|133|서울역", "source": "kric_file",
         "operator_name": "서울교통공사", "line_name": "1호선"},
        {"identity_key": "공항철도|공항철도|A01|서울역", "source": "kric_file"},
    ],
}


def test_union_is_discriminated_by_kind() -> None:
    assert isinstance(_ADAPTER.validate_python({"kind": "airport", "iata_code": "GMP"}),
                      AirportTransportRef)
    assert isinstance(_ADAPTER.validate_python(_SEOUL), RailStationTransportRef)
    port = {"kind": "ferry_port", "port_key": "datagokr_maritime:INC",
            "source": "datagokr_maritime", "port_id": "INC"}
    assert isinstance(_ADAPTER.validate_python(port), FerryPortTransportRef)
    with pytest.raises(ValidationError):
        _ADAPTER.validate_python({"kind": "bus_terminal", "terminal_key": "x"})


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "airport", "iata_code": "gmp"},
        {"kind": "airport", "iata_code": "GMPX"},
        {"kind": "airport", "iata_code": "GMP", "icao_code": "RKS"},
        {"kind": "airport", "iata_code": "GMP", "name_english": "Gimpo"},
        {**_SEOUL, "anchor_identity_key": "다른|역"},
        {**_SEOUL, "lines": []},
        {**_SEOUL, "lines": [_SEOUL["lines"][0], _SEOUL["lines"][0]]},
        {"kind": "ferry_port", "port_key": "datagokr_maritime:BRD",
         "source": "datagokr_maritime", "port_id": "INC"},
    ],
)
def test_malformed_refs_fail_loudly(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _ADAPTER.validate_python(payload)


def test_place_detail_normalizes_and_drops_none() -> None:
    detail = PlaceDetail(
        feature_id="f1",
        facility_info={"line_count": 2, TRANSPORT_REF_KEY: _SEOUL},
    )
    stored = detail.facility_info[TRANSPORT_REF_KEY]
    # 저장 모양은 모든 칸을 낸다(빠진 선택 칸은 null) — 저장값과 읽은 값이 갈라지지 않는다.
    assert stored["lines"][1]["operator_name"] is None
    assert detail.facility_info["line_count"] == 2
    # 같은 값을 다시 넣어도 같은 모양이다(왕복 안정).
    again = PlaceDetail(feature_id="f1", facility_info=detail.facility_info)
    assert again.facility_info == detail.facility_info

    cleared = PlaceDetail(feature_id="f1", facility_info={TRANSPORT_REF_KEY: None, "a": 1})
    assert cleared.facility_info == {"a": 1}


def test_place_detail_rejects_a_malformed_ref() -> None:
    with pytest.raises(ValidationError):
        PlaceDetail(feature_id="f1", facility_info={TRANSPORT_REF_KEY: {"kind": "airport"}})


def test_optional_ref_text_maps_blank_to_none() -> None:
    assert optional_ref_text(None) is None
    assert optional_ref_text("") is None
    assert optional_ref_text("   ") is None
    assert optional_ref_text(" 1호선 ") == "1호선"


def test_text_bounds_follow_transport_columns() -> None:
    """상한은 transport 열(최장 identity_key String(400))에 맞춘다.

    좁게 두면 이상한 행 하나가 적재 전체를 깨뜨린다.
    """
    line = {"identity_key": "k" * 400, "source": "kric_file", "station_number": "9" * 80,
            "operator_code": "c" * 400}
    ref = _ADAPTER.validate_python(
        {"kind": "rail_station", "anchor_identity_key": "k" * 400, "lines": [line]}
    )
    assert isinstance(ref, RailStationTransportRef)
    with pytest.raises(ValidationError):
        _ADAPTER.validate_python(
            {"kind": "rail_station", "anchor_identity_key": "k" * 401,
             "lines": [{**line, "identity_key": "k" * 401}]}
        )


def test_rest_area_ref_carries_the_transport_key_and_the_state_id() -> None:
    """ADR-136: 휴게소 place → 휴게소 상태 상세로 가는 키(지오 검색 없이)."""
    ref = _ADAPTER.validate_python(
        {"kind": "rest_area", "natural_key": "강릉(강릉)::영동선::하행",
         "state_feature_id": "f_global_p_x", "std_rest_code": "000123"}
    )
    assert isinstance(ref, RestAreaTransportRef)
    assert _ADAPTER.validate_python(
        {"kind": "rest_area", "natural_key": "강릉(강릉)::::", "state_feature_id": "f"}
    ).std_rest_code is None  # type: ignore[union-attr]
    for bad in (
        {"natural_key": "강릉(강릉)", "state_feature_id": "f"},
        {"natural_key": "a::b::c", "state_feature_id": "f", "std_rest_code": "12"},
    ):
        with pytest.raises(ValidationError):
            _ADAPTER.validate_python({"kind": "rest_area", **bad})


def test_fuel_station_ref_carries_the_opinet_id_and_the_state_id() -> None:
    """주유소 place → 주유소 상태 상세(현재가·편의시설)로 가는 키(2026-12-05 소유자)."""
    ref = _ADAPTER.validate_python(
        {"kind": "fuel_station", "natural_key": "A0017055", "state_feature_id": "f_global_p_y"}
    )
    assert isinstance(ref, FuelStationTransportRef)
    for bad in (
        {"natural_key": "", "state_feature_id": "f"},
        {"natural_key": "A1", "state_feature_id": "f", "price": 1700},
    ):
        with pytest.raises(ValidationError):
            _ADAPTER.validate_python({"kind": "fuel_station", **bad})
