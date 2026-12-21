"""기존 Map 경로 호환. 구현과 분류 규칙은 Common 1.10.0에서 관리한다."""

from kortravelcommon.feature.dto.transport_ref import (
    TRANSPORT_REF_KEY,
    AirportTransportRef,
    FerryPortTransportRef,
    FuelStationTransportRef,
    PlaceTransportRef,
    RailStationLineRef,
    RailStationTransportRef,
    RestAreaTransportRef,
    optional_ref_text,
)

__all__ = [
    "AirportTransportRef",
    "FerryPortTransportRef",
    "FuelStationTransportRef",
    "PlaceTransportRef",
    "RailStationLineRef",
    "RailStationTransportRef",
    "RestAreaTransportRef",
    "TRANSPORT_REF_KEY",
    "optional_ref_text",
]
