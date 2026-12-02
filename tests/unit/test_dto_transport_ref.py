"""``PlaceTransportRef`` — transport 기준정보 place의 kor-travel-transport 조회 키 검증."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from kortravelmap.dto import (
    TRANSPORT_REF_KEY,
    AirportTransportRef,
    FerryPortTransportRef,
    PlaceDetail,
    PlaceTransportRef,
    RailStationTransportRef,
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
