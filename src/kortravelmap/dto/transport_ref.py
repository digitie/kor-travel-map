"""``PlaceTransportRef`` — transport 기준정보 place의 kor-travel-transport 조회 키.

공항·철도역·여객선 항구 place는 kor-travel-transport 기준정보 export에서 온다(ADR-106·ADR-120 —
``docs/etl/transport-reference-places-etl.md``). 그 장소의 **상세 자료**(항공편·주차·역 시간표·
운항 시간표 …)는 Map이 싣지 않는다 — 소비자(PinVi 서버)가 transport의 토큰 보호 service export를
**직접** 부른다. 이 모델은 그때 쓸 transport 쪽 키를 typed로 준다.

고속도로 휴게소 place(ADR-136)도 같은 필드를 쓴다 — ``kind="rest_area"``는 transport 휴게소
키(= Map 휴게소 키)와 Map **휴게소 상태** id(``/v1/service/transport/rest-areas/{id}``, PG
feature_id와 다른 네임스페이스)를 주어 소비자가 지오 검색 없이 휴게소 유가·먹거리 상세로 가게
한다.

주유소 place(06020000, ADR-114 결정 7 ② — 2026-12-05 소유자: PG place로 남는다)도 같다 —
``kind="fuel_station"``은 오피넷 주유소 ID(``uni_id``)와 Map **주유소 상태** id
(``/v1/service/transport/fuel-stations/{id}``)를 주어 소비자가 검색·지도에서 연 주유소에 현재가·
편의시설 상세를 붙이게 한다.

저장 위치는 ``PlaceDetail.facility_info["transport_ref"]``이고 ``PlaceDetail``이 그 키를 이 모델로
검증·정규화한다(DB 컬럼·protocol 함수 불변 — ``visitor_info``와 같은 방식, ADR-126). 공개 상세
``GET /v1/features/{feature_id}``는 이것을 ``detail.facility_info``에서 떼어 최상위 typed 필드
``transport_ref``로 낸다(정본은 그 필드 하나).

키 형식 — **transport 원래 형식 그대로다**(Map 자연키 형식이 아니다):

- 공항 ``iata_code``: IATA 3자 대문자(예: ``GMP``) — transport ``/v1/service/exports/airports``의
  ``code``이자 주차 export의 ``airport_code``.
- 철도역 ``lines[].identity_key``: transport ``/v1/service/exports/rail-stations``의 ``natural_key``
  (= transport ``rail_station_references.identity_key``). 구분자 ``|``를 **그대로** 둔다(예:
  ``서울교통공사|1호선|133|서울역``). Map Feature 자연키(``provider_natural_key``)는 같은 값의
  ``|``를 ``::``로 바꾼 것이라(ADR-009) transport에 그대로 보내면 안 된다. transport에서 행의
  유일성은 ``(source, identity_key)``이므로 ``source``를 함께 준다.
- 항구 ``port_key``: transport ``/v1/service/exports/ferry-ports``의 ``natural_key``
  (``{source}:{port_id}``).

원천 raw(``source_records.raw_data``)를 통째로 공개하지 않는다 — 조회·표시에 필요한 키와 이름만
고른다(좌표·주소·mapping revision 등은 싣지 않는다).
"""

from __future__ import annotations

from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "TRANSPORT_REF_KEY",
    "AirportTransportRef",
    "FerryPortTransportRef",
    "FuelStationTransportRef",
    "PlaceTransportRef",
    "RailStationLineRef",
    "RailStationTransportRef",
    "RestAreaTransportRef",
    "optional_ref_text",
]

TRANSPORT_REF_KEY: Final = "transport_ref"
"""``PlaceDetail.facility_info`` 안에서 :data:`PlaceTransportRef`가 사는 키."""

_TEXT_MAX: Final = 400
"""문자열 칸 하나의 상한.

transport 열 중 가장 긴 ``rail_station_references.identity_key``(String(400))에 맞춘다 — 운영기관
String(120)·노선 String(160)·역번호 String(80)·항구 ID String(120)·KRIC 코드(Text, 실제 수 자)가
모두 그 안이다. 상한을 transport보다 좁게 두면 이상한 행 하나가 주간 적재 전체를 실패시킨다.
선택 칸의 빈 문자열은 변환기가 ``None``으로 바꿔 넘긴다(:func:`optional_ref_text`)."""

_LINES_MAX: Final = 256
"""역 하나에 묶이는 노선 행 상한(실제는 한 자리 수 — 묶음 규칙상 넘을 일이 없는 방어 상한)."""

_Key = Annotated[str, Field(min_length=1, max_length=_TEXT_MAX)]
_Name = _Key
_Code = _Key


def optional_ref_text(value: str | None) -> str | None:
    """선택 칸 정규화 — 앞뒤 공백을 걷고, 비면 ``None``.

    transport가 ``""``를 내도 적재가 깨지지 않게 한다.
    """
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class AirportTransportRef(BaseModel):
    """공항(06050000) — transport 공항 키는 IATA 코드다."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["airport"] = "airport"
    iata_code: str = Field(
        pattern=r"^[A-Z0-9]{3}$",
        description=(
            "IATA 공항 코드(대문자 3자, 예: `GMP`) — transport `/v1/service/exports/airports`의 "
            "`code`, 주차 export의 `airport_code`. 항공편·주차 조회 키다."
        ),
    )
    icao_code: str | None = Field(
        default=None,
        pattern=r"^[A-Z0-9]{4}$",
        description="ICAO 공항 코드(대문자 4자, 예: `RKSS`). transport가 내지 않으면 null.",
    )


class RailStationLineRef(BaseModel):
    """역 묶음의 노선 1개 — transport 철도역 export의 한 행(운영기관·노선마다 한 행)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    identity_key: _Key = Field(
        description=(
            "transport 철도역 identity key — `/v1/service/exports/rail-stations` 항목의 "
            "`natural_key` 그대로(구분자 `|` 유지, 예: `서울교통공사|1호선|133|서울역`). "
            "Map 자연키(`|` → `::`)가 아니다."
        ),
    )
    source: _Code = Field(
        description=(
            "transport 원천(`kric_file`·`kric_general_portal` …). transport 행의 유일성은 "
            "`(source, identity_key)`다."
        ),
    )
    operator_name: _Name | None = Field(
        default=None,
        description="운영기관 이름(표시용). 일반철도 목록(`kric_general_portal`)은 비워 낸다.",
    )
    line_name: _Name | None = Field(default=None, description="노선 이름(표시용).")
    station_number: _Code | None = Field(default=None, description="원천 역번호.")
    operator_code: _Code | None = Field(
        default=None,
        description="KRIC 운영기관 코드(transport가 코드 매핑한 행만, 선행 0 보존).",
    )
    line_code: _Code | None = Field(default=None, description="KRIC 노선 코드(매핑한 행만).")
    station_code: _Code | None = Field(default=None, description="KRIC 역 코드(매핑한 행만).")


class RailStationTransportRef(BaseModel):
    """철도역(06030300 기차역·06030200 지하철역) — 역 Feature 하나에 묶인 노선 전부."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["rail_station"] = "rail_station"
    anchor_identity_key: _Key = Field(
        description=(
            "역 Feature의 anchor 노선 identity key(transport 형식, `|` 유지). Map 자연키는 이 "
            "값의 `|`를 `::`로 바꾼 것이다. 반드시 `lines` 중 하나다."
        ),
    )
    lines: list[RailStationLineRef] = Field(
        min_length=1,
        max_length=_LINES_MAX,
        description=(
            "이 역에 묶인 transport 행 가운데 **좌표가 있는 행** 전부(`identity_key` 순, 중복 "
            "없음 — 좌표 없는 행은 역 묶음에 들지 않아 여기 없다). 시간표는 "
            "노선마다 따로이므로 소비자는 행마다 transport를 부르고 "
            "`operator_name`·`line_name`으로 구분해 표시한다."
        ),
    )

    @model_validator(mode="after")
    def _anchor_is_a_member(self) -> Self:
        keys = [line.identity_key for line in self.lines]
        if len(set(keys)) != len(keys):
            # Map 변환기가 같은 identity_key를 두 번 받으면 이미 거부한다 — 여기는 저장값
            # 방어선이다.
            raise ValueError("lines에 같은 identity_key가 두 번 있다")
        if self.anchor_identity_key not in {line.identity_key for line in self.lines}:
            raise ValueError("anchor_identity_key가 lines에 없다")
        return self


class FerryPortTransportRef(BaseModel):
    """여객선 항구(06060000) — transport 항구 키는 ``{source}:{port_id}``다."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["ferry_port"] = "ferry_port"
    port_key: _Key = Field(
        description=(
            "transport 항구 키 — `/v1/service/exports/ferry-ports` 항목의 `natural_key` "
            "(`{source}:{port_id}`)."
        ),
    )
    source: _Code = Field(description="transport 원천.")
    port_id: _Code = Field(description="원천 항구 ID.")

    @model_validator(mode="after")
    def _key_is_source_and_id(self) -> Self:
        if self.port_key != f"{self.source}:{self.port_id}":
            raise ValueError("port_key는 '{source}:{port_id}'여야 한다")
        return self


class RestAreaTransportRef(BaseModel):
    """고속도로 휴게소(06040101) — transport 휴게소 키와 Map 휴게소 상태 id(ADR-136).

    PG 휴게소 place의 ``feature_id``(UUID)와 Valkey 휴게소 상태의 id(``f_global_p_…``)는 다른
    네임스페이스다. 이 키로 소비자가 지오 검색 없이 휴게소 상태 상세
    (``GET /v1/service/transport/rest-areas/{state_feature_id}`` — 휴게소 유가·먹거리)로 간다.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["rest_area"] = "rest_area"
    natural_key: _Key = Field(
        description=(
            "transport 휴게소 키 — `/v1/service/exports/rest-areas` 항목의 `natural_key`이자 Map "
            "휴게소 자연키(`name::route_name::direction`, 각 strip→lower — 둘은 같다, ADR-136). "
            "원천이 노선·방향을 비워 주는 동안은 `강릉(강릉)::::` 꼴이다."
        ),
    )
    state_feature_id: _Key = Field(
        description=(
            "Map 휴게소 상태 id — `GET /v1/service/transport/rest-areas/{id}`의 id. 같은 "
            "`natural_key`에서 결정적으로 나온다(PG feature_id와 다르다)."
        ),
    )
    std_rest_code: str | None = Field(
        default=None,
        pattern=r"^[0-9]{6}$",
        description=(
            "한국도로공사 0615 휴게소 표준 코드(ADR-127 이름 연결, 6자리). 연결하지 못했으면 null."
        ),
    )

    @model_validator(mode="after")
    def _key_has_three_slots(self) -> Self:
        if self.natural_key.count("::") != 2:
            raise ValueError("natural_key는 'name::route::direction' 꼴이어야 한다")
        return self


class FuelStationTransportRef(BaseModel):
    """주유소(06020000) — 오피넷 주유소 ID와 Map 주유소 상태 id.

    PG 주유소 place의 ``feature_id``(UUID)와 Valkey 주유소 상태의 id(``f_global_p_…``)는 다른
    네임스페이스다. 이 키로 소비자가 지오 검색 없이 주유소 상태 상세
    (``GET /v1/service/transport/fuel-stations/{state_feature_id}`` — 유종별 현재가·
    편의시설)로 간다.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["fuel_station"] = "fuel_station"
    natural_key: _Key = Field(
        description=(
            "오피넷 주유소 ID(`uni_id`) — transport `/v1/service/exports/fuel-stations` 항목의 "
            "`natural_key`이자 Map 주유소 자연키. transport 깊은 상세(가격 분포·이력) 조회 키다."
        ),
    )
    state_feature_id: _Key = Field(
        description=(
            "Map 주유소 상태 id — `GET /v1/service/transport/fuel-stations/{id}`의 id. 같은 "
            "`natural_key`에서 결정적으로 나온다(PG feature_id와 다르다)."
        ),
    )


PlaceTransportRef = Annotated[
    AirportTransportRef
    | RailStationTransportRef
    | FerryPortTransportRef
    | RestAreaTransportRef
    | FuelStationTransportRef,
    Field(discriminator="kind"),
]
"""transport 기준정보 place의 조회 키 — ``kind`` 판별 union(소비자는 모르는 ``kind``를 무시한다)."""
