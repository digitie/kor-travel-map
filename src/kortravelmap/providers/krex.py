"""``kortravelmap.providers.krex`` — 고속도로(한국도로공사) 데이터 → multi-kind 변환.

원천: kor-travel-transport export(ADR-106). Map은 ``python-krex-api``를 직접 부르지 않는다 —
transport가 휴게소 기준정보(data.go.kr 표준데이터)·휴게소 주유소 유가(EX)·고속도로 돌발(EX
실시간)을 수집해 ``/v1/service/exports/*``로 내고, ``providers.kor_travel_transport``가 그 응답을
이 모듈의 입력 Protocol shape로 바꾼다. provider 정체성은 ``kor-travel-transport``다.

지원 dataset:

| 함수 | dataset_key | Feature.kind | DTO |
|------|-------------|--------------|-----|
| ``rest_areas_to_bundles`` | ``transport_rest_areas`` | place | FeatureBundle |
| ``rest_area_fuel_price_records_to_features_and_values`` |
  ``transport_rest_area_fuel_prices`` | price | FeatureBundle + PriceValue |
| ``traffic_notices_to_bundles`` | ``transport_highway_incidents`` | notice | FeatureBundle |

ADR 참조
--------
- ADR-009 — make_feature_id/source_record_key/payload_hash
- ADR-018 — Feature.detail은 PlaceDetail/NoticeDetail instance
- ADR-027 — NOTICE_TYPES + normalize_notice_type alias
- ADR-098 — identity ``(dataset, kind, natural_key)``
- ADR-106 — 원천을 kor-travel-transport export로 이관

설계 메모
--------
- 휴게소 기준정보에는 안정 식별자가 없어 자연키를 ``name::route_name::direction``으로 파생한다
  (`_rest_area_natural_key`, ADR-136) — kor-travel-transport의 휴게소 정체와 글자 그대로 같고,
  두 값이 다르면 계약 위반으로 실패한다. 한 snapshot에 같은 키가 둘이면 그 행들만 격리하고
  나머지를 적재한다.
- 돌발 notice는 사건 단서로 자연키를 파생한다(`_traffic_notice_natural_key`): occurred_date +
  occurred_time + route_no + direction + point_name + incident_type_code. 좌표는 일부 사건에만
  있다 — 없으면 **coordless**(bjd_code 미상 → global feature_id).
- **transient**: 돌발 feed는 해소된 사건이 사라지는 휘발성 피드다. transport의 활성 집합
  export(마지막 성공 수집이 본 사건 전체)를 그대로 reconcile하므로 여기 없는 계보는 닫힌다.
  원천에 종료 시각 컬럼이 없어 `valid_until`은 None이다.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Final, Protocol, TypeVar, runtime_checkable

from kortravelmap.core.address import (
    extract_sido_code,
    extract_sigungu_code,
    normalize_korean_text,
    normalize_phone_number,
)
from kortravelmap.core.ids import (
    make_feature_id,
    make_payload_hash,
    make_source_record_key,
)
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.dto import (
    Address,
    AdminEvidence,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    NoticeDetail,
    PlaceDetail,
    PriceDomain,
    PriceValue,
    SourceLink,
    SourceRecord,
    SourceRole,
    normalize_notice_type,
)
from kortravelmap.dto.transport_ref import TRANSPORT_REF_KEY, RestAreaTransportRef
from kortravelmap.geocoding import (
    AddressResolver,
    ReverseGeocoder,
    cached_reverse_geocoder,
)
from kortravelmap.providers.kor_travel_transport import (
    DATASET_KEY_HIGHWAY_INCIDENTS,
    DATASET_KEY_REST_AREA_FUEL_PRICES,
    DATASET_KEY_REST_AREAS,
    KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
)

__all__ = [
    # Protocols
    "KrexRestAreaItem",
    "KrexRestAreaFuelPriceRecord",
    "KrexTrafficNoticeItem",
    # 변환 함수
    "rest_areas_to_bundles",
    "rest_area_fuel_price_records_to_features_and_values",
    "traffic_notices_to_bundles",
    # 자연키·표시 규칙 (ADR-114 Valkey 상태가 PG 경로와 같은 규칙을 쓴다)
    "parse_krex_occurrence",
    "drop_superseded_legacy_rest_areas",
    "legacy_rest_area_natural_key",
    "rest_area_state_feature_id",
    "plan_rest_area_identity_renames",
    "rest_area_display_name",
    "rest_area_natural_key",
    "split_rest_area_key_collisions",
    "safe_notice_type",
    "synthesize_notice_title",
    "traffic_notice_natural_key",
    # 메타
    "REST_AREA_SOURCE_ENTITY_TYPE",
    "REST_AREA_CATEGORY",
    "TRAFFIC_NOTICE_CATEGORY",
    "REST_AREA_MARKER_ICON",
    "REST_AREA_MARKER_COLOR",
    "REST_AREA_PRICE_MARKER_ICON",
    "REST_AREA_PRICE_MARKER_COLOR",
    "TRAFFIC_NOTICE_MARKER_ICON",
    "TRAFFIC_NOTICE_MARKER_COLOR",
]


_LOGGER = logging.getLogger(__name__)

# -- 상수 --------------------------------------------------------------

_REST_AREA_ENTITY_TYPE: Final[str] = "rest_area"
_REST_AREA_PRICE_ENTITY_TYPE: Final[str] = "rest_area_price"
_TRAFFIC_NOTICE_ENTITY_TYPE: Final[str] = "traffic_notice"

REST_AREA_SOURCE_ENTITY_TYPE: Final[str] = _REST_AREA_ENTITY_TYPE
"""휴게소 place feature의 ``source_entity_type`` 공개 별칭 — 유가 locator 조회
(`list_primary_place_locator`) 호출자가 private 상수에 의존하지 않게 한다(#547)."""

REST_AREA_CATEGORY: Final[str] = "06040101"
"""`PlaceCategoryCode.TRANSPORT_REST_AREA_HIGHWAY_EX` — 고속도로 휴게소."""

# notice kind의 ``Feature.category``는 ADR-023 강제로 8자리 숫자. notice는
# `NoticeDetail.notice_type`가 진짜 분류 — category는 부차적이므로 PlaceCategory
# Code에 notice 도메인이 등록될 때까지 placeholder ``"99000000"`` 사용. 도메인
# 구분은 `NoticeDetail.payload['domain']='highway'`로.
TRAFFIC_NOTICE_CATEGORY: Final[str] = "99000000"

REST_AREA_MARKER_ICON: Final[str] = "fast-food"
REST_AREA_MARKER_COLOR: Final[str] = "P-06"
REST_AREA_PRICE_MARKER_ICON: Final[str] = "fuel"
REST_AREA_PRICE_MARKER_COLOR: Final[str] = "P-08"

TRAFFIC_NOTICE_MARKER_ICON: Final[str] = "roadblock"
TRAFFIC_NOTICE_MARKER_COLOR: Final[str] = "P-13"

_KST: Final[timezone] = timezone(timedelta(hours=9))
"""ADR-019 — naive하게 파싱된 incident datetime에 부착할 KST tzinfo."""

_TRAFFIC_NOTICE_SOURCE_AGENCY: Final[str] = "한국도로공사"
"""krex EX = 한국도로공사(Korea Expressway Corp) — Incident에 기관 컬럼이 없어
변환부가 고정 부여한다 (ADR-044)."""

_TRAFFIC_NOTICE_DEFAULT_TYPE: Final[str] = "traffic"
"""Incident.incident_type이 NOTICE_TYPES/alias에 매핑되지 않을 때의 fallback
notice_type (ADR-027 generic). EX incidentType 원문은 payload/title에 보존."""


# -- Protocols ---------------------------------------------------------


@runtime_checkable
class KrexRestAreaItem(Protocol):
    """krex 휴게소 정보 row shape (place Feature 생성용).

    provider model ``krex.models.RestArea`` 정합 (ADR-024/044). 이 dataset
    (``tn_pubr_public_rest_area_api``, ``KrexClient.restarea.list_all``)은
    **안정 식별자(uni_id)도 주소 컬럼도 없다**. 따라서 자연키는 ``name``+``route_name``+
    ``direction``으로 파생한다(``_rest_area_natural_key`` — transport와 같은 규칙, ADR-136).

    파생 자연키 tradeoff (ADR-009/016/136)
    - **충돌**: 같은 name+route_name+direction의 서로 다른 휴게소는 한 키가 된다 — 변환부가 그
      행들을 모두 격리하고 나머지를 적재한다(``split_rest_area_key_collisions``).
    - **rename 단절**: 휴게소명/노선/방향 표기가 바뀌면 키가 달라져 새 Feature가 된다 — 원천이
      노선·방향을 비웠다 채우는 2026-12의 한 번이 그 경우다(``plan_rest_area_identity_renames``).
    """

    name: str
    """휴게소명. Feature.name. (provider ``RestArea.name``)"""

    route_name: str | None
    """고속도로 노선명 (예: '경부고속도로'). (provider ``RestArea.route_name``)"""

    direction: str | None
    """방향 (예: '서울방향'/'부산방향'). (provider ``RestArea.direction``)"""

    lon: float | Decimal | None
    """경도 WGS84. provider는 ``float`` — 변환부에서 ``Decimal(str(...))`` 강제."""

    lat: float | Decimal | None
    """위도 WGS84. provider는 ``float`` — 변환부에서 ``Decimal(str(...))`` 강제."""

    phone_number: str | None
    """대표 전화번호. (provider ``RestArea.phone_number``)"""


@runtime_checkable
class KrexRestAreaFuelPriceRecord(Protocol):
    """휴게소 주유소 현재 유가 row shape(transport ``rest-area-fuel-prices`` item)."""

    service_area_code: str
    """휴게소/주유소 안정 코드. price Feature 자연키."""

    route_name: str | None
    direction: str | None
    oil_company: str | None
    service_area_name: str | None
    phone_number: str | None
    address: str | None
    gasoline_price: int | Decimal | None
    diesel_price: int | Decimal | None
    lpg_price: int | Decimal | None
    observed_at: datetime
    """원천에 관측 시각이 없어 transport 수집 시각이다(PriceValue ``observed_at``)."""
    raw: Mapping[str, Any]


@runtime_checkable
class KrexTrafficNoticeItem(Protocol):
    """krex 교통 공지(돌발) row shape — provider ``krex.models.Incident`` 정합.

    ADR-044 실측 (provider PR#9, ``openapi/burstInfo/realTimeSms`` repoint, #378):
    notice Feature가 필요로 하는 식별자/제목/notice_type/효력기간/severity/기관은
    **provider에 없으므로** krtour 변환부(`_traffic_notice_item_to_bundle`)가
    전부 파생한다. 좌표(latitude/longitude)는 일부 row에만 있다(실측 36/99).

    파생 자연키 tradeoff (사용자 승인, ADR-009/044)
    - Incident에 안정 id가 없어 occurred_date+occurred_time+route_no+raw payload
      hash로 자연키를 파생한다(`_traffic_notice_natural_key`). raw가 byte 단위로
      바뀌면(예: smsText 수정, accProcessCode 진행→완료 전이) 자연키가 달라져
      새 Feature로 적재될 수 있다.
    - EX 돌발 feed는 휘발성(transient) — 해소된 사건은 사라진다. 재실행마다
      활성 집합으로 refresh. realTimeSms에는 종료 시각 컬럼이 없어
      `valid_until`은 None(모듈 docstring 참조).
    """

    occurred_date: str | None
    """발생 일자 (예: '2023.09.27'). (provider ``Incident.occurred_date`` ←
    원천 ``accDate``) 방어적 파싱 — `_parse_krex_occurrence`."""

    occurred_time: str | None
    """발생 시각 (예: '09:11:24'). (provider ``Incident.occurred_time`` ←
    원천 ``accHour``)"""

    incident_type: str | None
    """돌발유형명 (예: '이벤트/홍보'). (provider ``Incident.incident_type`` ←
    원천 ``accType``) 변환부가 `normalize_notice_type`로 정규화, 실패 시
    ``traffic`` fallback."""

    incident_type_code: str | None
    """돌발유형 코드 (예: '15'). (provider ``Incident.incident_type_code`` ←
    원천 ``accTypeCode``)"""

    direction: str | None
    """방향 한글 텍스트 (예: '대구방향'). (provider ``Incident.direction`` ←
    원천 ``startEndTypeCode``)"""

    message: str | None
    """돌발 문자 본문. (provider ``Incident.message`` ← 원천 ``smsText``)
    Feature.name/description 파생."""

    point_name: str | None
    """돌발지점명. (provider ``Incident.point_name`` ← 원천 ``accPointNM``,
    whitespace-only는 provider가 None 처리)"""

    route_no: str | None
    """노선 번호 (예: '0552'). (provider ``Incident.route_no`` ← 원천 ``nosunNM``)"""

    route_name: str | None
    """노선명 (예: '대구부산선'). (provider ``Incident.route_name`` ← 원천 ``roadNM``)"""

    process_status: str | None
    """처리 상태명 (예: '진행'). (provider ``Incident.process_status`` ←
    원천 ``accProcessNM``)"""

    process_status_code: str | None
    """처리 상태 코드 (예: '1'). (provider ``Incident.process_status_code`` ←
    원천 ``accProcessCode``)"""

    latitude: float | Decimal | None
    """위도 WGS84 (일부 row만). provider는 ``float`` — 변환부에서
    ``Decimal(str(...))`` 강제. (provider ``Incident.latitude``)"""

    longitude: float | Decimal | None
    """경도 WGS84 (일부 row만). **원천 키는 ``altitude``** — provider가 경도로
    매핑한다(포털 명세 '돌발시작이정경도'). (provider ``Incident.longitude``)"""

    congestion_length: float | None
    """정체 길이 km. (provider ``Incident.congestion_length`` ← 원천 ``lateLength``)"""

    series_no: int | None
    """연번. (provider ``Incident.series_no`` ← 원천 ``seriesNM``)"""

    raw: Mapping[str, Any]
    """provider 원본 row. 자연키 hash + payload 보존에 사용. (provider ``Incident.raw``)"""


# -- helpers -----------------------------------------------------------


def _coord_or_none(
    lat: Decimal | None, lon: Decimal | None
) -> Coordinate | None:
    if lat is None or lon is None:
        return None
    return Coordinate(lon=lon, lat=lat)


def _to_decimal_or_none(value: float | Decimal | None) -> Decimal | None:
    """provider 좌표(``float``)를 deterministic하게 ``Decimal``로 강제.

    ``Decimal(str(...))``로 float repr의 이진 잡음 없이 변환한다(ADR-044 —
    provider ``RestArea.lat/lon``은 ``float``).
    """
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


REST_AREA_DISPLAY_LABEL: Final[str] = "휴게소"
"""휴게소 표시 이름에 붙이는 말."""

_REST_AREA_DIRECTION_LABEL: Final[str] = "방향"
_REST_AREA_DIRECTION_NAME = re.compile(r"^(?P<base>[^()]+)\((?P<direction>[^()]+)\)$")


def rest_area_display_name(name: str) -> str:
    """휴게소 Feature 이름(ADR-120).

    transport 휴게소 기준정보(data.go.kr 표준데이터)는 "강릉(인천)"·"행담도"처럼 "휴게소"를 빼고,
    괄호 안에 진행 방향(목적지)을 적는다. 그대로 저장하면 "강릉휴게소"를 찾을 때 이름이 검색어를
    품지 않아 약국·주차장 행 뒤로 밀린다(#1459 §2). 그래서

    - "휴게소"가 이미 있으면 그대로,
    - "<이름>(<방향>)" 꼴이면 "<이름>휴게소(<방향>방향)" — 방향이 이미 "방향"으로 끝나면 덧붙이지
      않는다,
    - 그 밖에는 "<이름>휴게소".

    두 번 적용해도 같다. 원천 이름은 raw ``name``과 자연키에 그대로 남는다.
    """
    stripped = name.strip()
    if not stripped or REST_AREA_DISPLAY_LABEL in stripped:
        return stripped
    match = _REST_AREA_DIRECTION_NAME.match(stripped)
    if match is None:
        return f"{stripped}{REST_AREA_DISPLAY_LABEL}"
    base = match.group("base").strip()
    direction = match.group("direction").strip()
    if not direction.endswith(_REST_AREA_DIRECTION_LABEL):
        direction = f"{direction}{_REST_AREA_DIRECTION_LABEL}"
    return f"{base}{REST_AREA_DISPLAY_LABEL}({direction})"


def _rest_area_destination(name: str) -> tuple[str, str | None]:
    """원천 이름 "강릉(인천)" → ("강릉", "인천"). 괄호가 없으면 행선지 None."""
    match = _REST_AREA_DIRECTION_NAME.match(name.strip())
    if match is None:
        return name.strip(), None
    destination = match.group("direction").strip()
    if destination.endswith(_REST_AREA_DIRECTION_LABEL):
        destination = destination[: -len(_REST_AREA_DIRECTION_LABEL)]
    return match.group("base").strip(), destination or None


_REST_AREA_KEY_SEPARATOR: Final[str] = "::"


def _rest_area_natural_key(item: KrexRestAreaItem) -> str:
    """휴게소 자연키 — ``name::route_name::direction``(각 strip→lower, None은 ``""``).

    ADR-136(소유자 결정 2026-12-02): **kor-travel-transport의 휴게소 정체
    (``rest_area_identity``)와 글자 그대로 같다** — transport export의 ``natural_key``와 같기를
    변환부가 검사한다. 원천(data.go.kr)이 노선·방향을 비워 주는 동안은 ``강릉(강릉)::::``이고,
    파서가 고쳐지면(python-krex-api#22 → transport#324) 한 번 ``강릉(강릉)::영동선::하행``으로
    바뀐다 — 그 한 번의 정체 변화와 그 영향은 ``docs/etl/rest-area-fuel-link.md`` §5가 다룬다.
    구분자 ``::``는 ADR-009 `_validate_component` 예약 문자 ``|``를 피한다.
    """
    return _REST_AREA_KEY_SEPARATOR.join(
        (value or "").strip().lower() for value in (item.name, item.route_name, item.direction)
    )


def rest_area_state_feature_id(natural_key: str) -> str:
    """Map 휴게소 **상태**(Valkey) id — ``make_feature_id(bjd_code=None, …, natural_key)``.

    PG 휴게소 place의 ``feature_id``(UUID, ADR-068)와 다른 네임스페이스다(ADR-114 D1 — 상태 id는
    행정 블록이 실려도 바뀌지 않게 ``bjd_code=None``). PG place는 이 값을 ``transport_ref``에 실어
    소비자가 지오 검색 없이 상태 상세로 가게 한다(ADR-136).
    """
    return make_feature_id(
        bjd_code=None,
        kind=FeatureKind.PLACE.value,
        category=REST_AREA_CATEGORY,
        source_type=f"{KOR_TRAVEL_TRANSPORT_PROVIDER_NAME}:{DATASET_KEY_REST_AREAS}",
        source_natural_key=natural_key,
    )


def legacy_rest_area_natural_key(natural_key: str) -> str:
    """노선·방향이 비어 있던 동안의 같은 휴게소 키(``이름::::``) — 자연키의 이름 칸 + 빈 두 칸.

    파서 수정 전 세대가 쓰던 키다. Valkey 휴게소 상태는 이 키에서 나온 옛 id를 lookup 별칭으로
    단다(옛 id로 상세를 물어도 찾는다, ADR-136).
    """
    # 이름에 ``::``가 있어도 뒤의 두 칸(노선·방향)만 떼어 낸다.
    parts = natural_key.rsplit(_REST_AREA_KEY_SEPARATOR, 2)
    if len(parts) != 3:
        return natural_key
    return f"{parts[0]}{_REST_AREA_KEY_SEPARATOR}{_REST_AREA_KEY_SEPARATOR}"


_RestAreaT = TypeVar("_RestAreaT", bound=KrexRestAreaItem)


def drop_superseded_legacy_rest_areas(
    items: Iterable[_RestAreaT],
) -> tuple[list[_RestAreaT], list[_RestAreaT]]:
    """같은 snapshot에 ``이름::::`` 행과 이름이 같은 채운 키 행이 함께 있으면 옛 행을 뺀다.

    ``(남길 행, 뺀 옛 행)``(ADR-136). transport export는 마지막 성공 집합만이 아니라 3일 창
    (``CURRENT_SET_WINDOW``) 안에 본 행을 함께 낸다 — 파서 수정 배포 뒤 약 3일은 한 휴게소가 옛 키와
    새 키로 두 번 나온다. 둘 다 받으면 같은 이름의 두 휴게소가 0615 코드를 다퉈 먹거리·유가 연결이
    끊기고, 옛 Feature가 퇴역하지 않는다. 채운 키가 지금 원천의 것이므로 옛 행만 뺀다(호출자가
    ``legacy_rows_superseded``로 센다).
    """
    rows = list(items)
    filled_names = {
        legacy_rest_area_natural_key(key)
        for key in (_rest_area_natural_key(item) for item in rows)
        if legacy_rest_area_natural_key(key) != key
    }
    kept: list[_RestAreaT] = []
    superseded: list[_RestAreaT] = []
    for item in rows:
        key = _rest_area_natural_key(item)
        if key == legacy_rest_area_natural_key(key) and key in filled_names:
            superseded.append(item)
        else:
            kept.append(item)
    return kept, superseded


def plan_rest_area_identity_renames(
    existing_keys: Iterable[str], incoming_keys: Iterable[str]
) -> tuple[dict[str, str], list[str]]:
    """한 번의 정체 변화(``이름::::`` → ``이름::노선::방향``)에서 옛 키 → 새 키 짝을 정한다.

    ``(짝, 모호한 옛 키)``. 새 집합에 없는 옛 키 ``이름::::``과, 옛 집합에 없는 새 키 중 이름 칸이
    같은 것이 **하나씩**일 때만 짝짓는다. 같은 이름의 새 키가 둘 이상이면 고르지 않고 모호로 둔다.
    PG Feature 정체를 옮기는 장치는 Map에 없으므로(``provider_feature_identities``는 런타임이
    고칠 수 없다) 이 짝은 **보고용**이다 — 적재 로그·run metadata와 소비자 재매핑(PinVi)이 쓴다.
    """
    existing = set(existing_keys)
    incoming = set(incoming_keys)
    vanished = {
        key for key in existing - incoming if key == legacy_rest_area_natural_key(key)
    }
    by_name: dict[str, list[str]] = {}
    for key in sorted(incoming - existing):
        legacy = legacy_rest_area_natural_key(key)
        if legacy != key and legacy in vanished:
            by_name.setdefault(legacy, []).append(key)
    renames = {old: new[0] for old, new in by_name.items() if len(new) == 1}
    ambiguous = sorted(old for old, new in by_name.items() if len(new) > 1)
    return renames, ambiguous


def split_rest_area_key_collisions(
    items: Iterable[_RestAreaT],
) -> tuple[list[_RestAreaT], list[_RestAreaT]]:
    """한 snapshot 안에서 자연키(``name::route::direction``)가 겹치는 행을 **모두** 격리한다.

    ``(남길 행, 격리한 행)``(ADR-136). 같은 키로 읽히는 서로 다른 행은 어느 쪽이 맞는지 알 수 없어
    조용히 합치지 않고 둘 다 뺀다 — 나머지는 그대로 적재된다. 격리는 호출자가 metadata·경보로
    알린다. 2026-12-02 data.go.kr 원천 215행에는 겹침이 없다(이름·이름+노선+방향 모두 0).
    """
    rows = [item for item in items if (item.name or "").strip()]
    counts = Counter(_rest_area_natural_key(item) for item in rows)
    kept = [item for item in rows if counts[_rest_area_natural_key(item)] == 1]
    quarantined = [item for item in rows if counts[_rest_area_natural_key(item)] > 1]
    return kept, quarantined


def _parse_numeric(raw: str | Decimal | int | float | None) -> Decimal | None:
    """가격/관측값 입력을 Decimal로 정규화 (천 단위 ',' 흡수, None pass-through)."""
    if raw is None:
        return None
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, int | float):
        return Decimal(str(raw))
    cleaned = str(raw).replace(",", "").strip()
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except (ValueError, ArithmeticError):
        return None


async def _reverse_geocode(
    coord: Coordinate | None, geocoder: ReverseGeocoder | None
) -> tuple[str | None, str | None, str | None, str | None]:
    """reverse geocoding 결과 → (bjd_code, sigungu_code, sido_code, admin)."""
    if coord is None or geocoder is None:
        return (None, None, None, None)
    geo = await geocoder(coord)
    if geo is None:
        return (None, None, None, None)
    bjd = geo.bjd_code  # geocoding이 이미 정규화·검증
    sigungu = geo.sigungu_code or extract_sigungu_code(bjd)
    sido = geo.sido_code or extract_sido_code(bjd)
    return (bjd, sigungu, sido, geo.admin)


# -- rest_areas → place FeatureBundle ----------------------------------


async def _rest_area_item_to_bundle(
    item: KrexRestAreaItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
) -> FeatureBundle:
    lon = _to_decimal_or_none(item.lon)
    lat = _to_decimal_or_none(item.lat)
    coord = _coord_or_none(lat, lon)
    bjd_code, sigungu, sido, admin = await _reverse_geocode(coord, reverse_geocoder)
    # source(tn_pubr_public_rest_area_api)에 주소 컬럼이 없어 road는 항상 None
    # (좌표 reverse geocoding만으로 행정구역을 채운다). address_resolver fallback은
    # 입력 주소가 없으므로 적용 불가 — 좌표가 없으면 bjd_code 미상으로 남는다.
    road_name_code: str | None = None

    address = Address(
        road=None,
        admin=admin,
        bjd_code=bjd_code,
        sigungu_code=sigungu,
        sido_code=sido,
        road_name_code=road_name_code,
    )

    natural_key = _rest_area_natural_key(item)
    supplied_key = getattr(item, "natural_key", None)
    if supplied_key is not None and supplied_key != natural_key:
        # transport와 Map의 자연키 규칙이 갈라지면 같은 휴게소가 두 Feature로 갈린다(ADR-136).
        raise ValueError(
            f"휴게소 자연키 불일치: transport={supplied_key!r}, map={natural_key!r}"
        )
    name_normalized = normalize_korean_text(item.name) or item.name
    display_name = rest_area_display_name(name_normalized)
    # ADR-127: transport ``rest-area-food``와 이름으로 이은 한국도로공사 표준 코드·노선·상하행. 원천
    # (data.go.kr)이 노선·방향을 비워 주므로 facility_info의 두 키를 여기서 채운다(자연키는 그대로).
    ex_code: str | None = getattr(item, "ex_std_rest_code", None)
    ex_route_name: str | None = getattr(item, "ex_route_name", None)
    _, destination = _rest_area_destination(item.name)
    # 이름 괄호의 행선지("강릉방향")가 원천 방향 필드("하행")보다 앞선다 — 원천 필드가
    # 채워져도 표시가 "상행/하행"으로 바뀌지 않게 한다.
    direction_label = (
        f"{destination}{_REST_AREA_DIRECTION_LABEL}" if destination else item.direction
    )
    ex_link: dict[str, Any] | None = (
        {
            "std_rest_code": ex_code,
            "route_code": getattr(item, "ex_route_code", None),
            "route_name": ex_route_name,
            "direction_code": getattr(item, "ex_direction_code", None),
            "method": getattr(item, "ex_link_method", None),
            "confidence": getattr(item, "ex_link_confidence", None),
        }
        if ex_code
        else None
    )
    raw_data: dict[str, Any] = {
        "natural_key": natural_key,
        "name": item.name,
        # 표시 이름 규칙(ADR-120)이 바뀌면 payload hash도 바뀌어 저장 이름이 다시 쓰인다 — 같은
        # payload는 적재가 건너뛰므로(재관측만) 규칙 결과를 payload에 싣는다.
        "display_name": display_name,
        "route_name": item.route_name,
        "direction": item.direction,
        "lon": str(lon) if lon is not None else None,
        "lat": str(lat) if lat is not None else None,
        "phone_number": item.phone_number,
    }
    if ex_link is not None:
        raw_data["ex_link"] = ex_link
    # ADR-136: PG place → 휴게소 상태 상세로 가는 typed 조회 키. payload에도 실어 이 키가 생기기 전
    # 적재된 행이 다음 적재에서 한 번 다시 쓰인다(같은 payload는 적재가 건너뛴다).
    transport_ref = RestAreaTransportRef(
        natural_key=natural_key,
        state_feature_id=rest_area_state_feature_id(natural_key),
        std_rest_code=ex_code if ex_code and ex_code.isdigit() and len(ex_code) == 6 else None,
    ).model_dump(mode="json")
    raw_data[TRANSPORT_REF_KEY] = transport_ref
    if direction_label != item.direction:
        # 원천 이름에서 유도한 방향 표시도 hash에 넣는다 — 규칙이 바뀌면 다시 쓰인다.
        raw_data["direction_label"] = direction_label
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
        dataset_key=DATASET_KEY_REST_AREAS,
        source_entity_type=_REST_AREA_ENTITY_TYPE,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=bjd_code,
        kind=FeatureKind.PLACE.value,
        category=REST_AREA_CATEGORY,
        source_type=f"{KOR_TRAVEL_TRANSPORT_PROVIDER_NAME}:{DATASET_KEY_REST_AREAS}",
        source_natural_key=natural_key,
    )

    phones: list[str] = []
    if item.phone_number:
        normalized_tel = normalize_phone_number(item.phone_number)
        if normalized_tel:
            phones.append(normalized_tel)

    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=FeatureKind.PLACE,
        name=display_name,
        coord=coord,
        address=address,
        category=REST_AREA_CATEGORY,
        marker_icon=REST_AREA_MARKER_ICON,
        marker_color=REST_AREA_MARKER_COLOR,
        detail=PlaceDetail(
            feature_id=feature_id,
            place_kind="rest_area",
            phones=phones,
            facility_info={
                # 출력 키 "highway_name"은 PlaceDetail 계약 유지 — 값은 provider
                # ``RestArea.route_name``에서 읽고, 비어 있으면 한국도로공사 노선명(ADR-127).
                "direction": direction_label,
                "highway_name": item.route_name or ex_route_name,
                **({"ex_link": ex_link} if ex_link is not None else {}),
                TRANSPORT_REF_KEY: transport_ref,
            },
        ),
    )

    source_record = SourceRecord(
        provider=normalize_provider_name(KOR_TRAVEL_TRANSPORT_PROVIDER_NAME),
        dataset_key=DATASET_KEY_REST_AREAS,
        source_entity_type=_REST_AREA_ENTITY_TYPE,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
        raw_data=raw_data,
        fetched_at=fetched_at,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,
        match_method="natural_key",
        confidence=100,
    )
    return FeatureBundle(
        feature=feature, source_record=source_record, source_link=source_link
    )


async def rest_areas_to_bundles(
    items: Iterable[KrexRestAreaItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
    address_resolver: AddressResolver | None = None,
) -> list[FeatureBundle]:
    """krex 휴게소 items → ``list[FeatureBundle]`` (place kind, 1차 source).

    호출자는 결과 bundle의 `feature_id`를 캐시(파생 자연키 → feature_id)로 두고
    `rest_area_prices_to_values` 호출 시 동일
    `feature_id`를 전달.

    `address_resolver`는 다른 provider와의 호출 시그니처 호환을 위해 받지만,
    이 dataset에는 주소 컬럼이 없어(ADR-044) **사용되지 않는다** — 행정구역은
    `reverse_geocoder`(좌표 기반)로만 채운다.

    Notes
    -----
    휴게소명(`name`)이 빈 레코드는 유효 `Feature`(name 1자 이상)도 의미 있는
    파생 자연키도 만들 수 없어 **skip**한다. data.go.kr
    ``tn_pubr_public_rest_area_api``가 간혹 표시 필드가 ``null``인 placeholder
    행을 반환하므로(실측, ADR-044) 방어적으로 거른다.
    """
    _ = address_resolver  # 호환용 — 본 dataset은 주소가 없어 미사용 (위 docstring).
    items, superseded = drop_superseded_legacy_rest_areas(items)
    if superseded:
        _LOGGER.info(
            "같은 이름의 채운 키 행이 있어 옛 키(이름::::) %d행을 뺀다"
            "(ADR-136 legacy_rows_superseded).",
            len(superseded),
        )
    items, quarantined = split_rest_area_key_collisions(items)
    if quarantined:
        _LOGGER.warning(
            "휴게소 자연키가 겹쳐 %d행을 적재하지 않는다(ADR-136 격리): %s",
            len(quarantined),
            sorted({_rest_area_natural_key(item) for item in quarantined}),
        )
    geocoder = (
        cached_reverse_geocoder(reverse_geocoder)
        if reverse_geocoder is not None
        else None
    )
    bundles: list[FeatureBundle] = []
    for item in items:
        if not (item.name or "").strip():
            continue
        bundles.append(
            await _rest_area_item_to_bundle(
                item,
                fetched_at=fetched_at,
                reverse_geocoder=geocoder,
            )
        )
    return bundles


# -- rest area fuel prices → price Feature + PriceValue -------------------

_KREX_FUEL_PRODUCTS: Final[tuple[tuple[str, str, str, str], ...]] = (
    ("gasoline", "휘발유", "gasoline_price", "gasolinePrice"),
    ("diesel", "경유", "diesel_price", "dieselPrice"),
    ("lpg", "LPG", "lpg_price", "lpgPrice"),
)


def _fuel_price_raw(record: KrexRestAreaFuelPriceRecord) -> dict[str, Any]:
    raw = getattr(record, "raw", None)
    return dict(raw) if isinstance(raw, Mapping) else {}


def _fuel_price_record_to_bundle_and_values(
    record: KrexRestAreaFuelPriceRecord,
    *,
    fetched_at: datetime,
) -> tuple[FeatureBundle, list[PriceValue]] | None:
    service_area_code = str(record.service_area_code).strip()
    if not service_area_code:
        return None

    display_name = (
        normalize_korean_text(record.service_area_name)
        or record.service_area_name
        or service_area_code
    )
    # typed field의 재구성본이 아니라 provider가 보낸 row를 그대로 보존한다.
    raw_data = _fuel_price_raw(record)
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
        dataset_key=DATASET_KEY_REST_AREA_FUEL_PRICES,
        source_entity_type=_REST_AREA_PRICE_ENTITY_TYPE,
        source_entity_id=service_area_code,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=None,
        kind=FeatureKind.PRICE.value,
        category=REST_AREA_CATEGORY,
        source_type=f"{KOR_TRAVEL_TRANSPORT_PROVIDER_NAME}:{DATASET_KEY_REST_AREA_FUEL_PRICES}",
        source_natural_key=service_area_code,
    )

    values: list[PriceValue] = []
    for product_key, product_name, attr_name, source_key in _KREX_FUEL_PRODUCTS:
        raw_price = getattr(record, attr_name)
        if raw_price is None:
            continue
        value_number = _parse_numeric(raw_price)
        if value_number is None:
            continue
        values.append(
            PriceValue(
                feature_id=feature_id,
                provider=normalize_provider_name(KOR_TRAVEL_TRANSPORT_PROVIDER_NAME),
                price_domain=PriceDomain.REST_AREA_FUEL,
                product_key=product_key,
                product_name=product_name,
                source_product_key=source_key,
                source_product_name=product_name,
                observed_at=record.observed_at,
                value_number=value_number,
                unit="KRW/L",
                normalization_version="krex-v1.0",
                payload={
                    "service_area_code": service_area_code,
                    "service_area_name": record.service_area_name,
                    "product_key": product_key,
                    "product_name": product_name,
                    "price": str(raw_price),
                    "observed_at": record.observed_at.isoformat(),
                },
                source_record_key=source_record_key,
            )
        )
    if not values:
        return None

    road_address = normalize_korean_text(record.address)
    # 유가 row에는 좌표가 없다. 휴게소와의 연결은 Valkey 상태(ADR-136,
    # ``providers.rest_area_food.link_rest_area_fuel``)가 한다 — PG 유가 Feature는 coordless다.
    coord: Coordinate | None = None
    parent_feature_id: str | None = None
    address = Address(road=road_address)
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=service_area_code,
        kind=FeatureKind.PRICE,
        name=f"{display_name} 유가",
        coord=coord,
        address=address,
        category=REST_AREA_CATEGORY,
        marker_icon=REST_AREA_PRICE_MARKER_ICON,
        marker_color=REST_AREA_PRICE_MARKER_COLOR,
        parent_feature_id=parent_feature_id,
        detail=None,
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(KOR_TRAVEL_TRANSPORT_PROVIDER_NAME),
        dataset_key=DATASET_KEY_REST_AREA_FUEL_PRICES,
        source_entity_type=_REST_AREA_PRICE_ENTITY_TYPE,
        source_entity_id=service_area_code,
        raw_payload_hash=payload_hash,
        raw_data=raw_data,
        fetched_at=fetched_at,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,
        match_method="natural_key",
        confidence=100,
    )
    return (
        FeatureBundle(
            feature=feature,
            source_record=source_record,
            source_link=source_link,
        ),
        values,
    )


def rest_area_fuel_price_records_to_features_and_values(
    records: Iterable[KrexRestAreaFuelPriceRecord],
    *,
    fetched_at: datetime,
) -> tuple[list[FeatureBundle], list[PriceValue]]:
    """KREX 휴게소 유가 snapshot → price Feature + ``PriceValue`` 목록.

    유가 Feature는 coordless다. 옛 이름 키 locator(#547, ``name::route::direction`` 정확 일치)는
    운영에서 한 건도 맞지 않아 걷어 냈다 — 휴게소 ↔ 유가 연결의 정본은 Valkey 상태의
    ``providers.rest_area_food.link_rest_area_fuel``이다(ADR-136). 이 변환은 Valkey 유가 상태와 같은
    ``feature_id``를 만드는지 대조하는 데 쓴다(운영 PG 유가 적재는 ADR-114로 퇴역).
    """
    bundles: list[FeatureBundle] = []
    values: list[PriceValue] = []
    for record in records:
        converted = _fuel_price_record_to_bundle_and_values(
            record, fetched_at=fetched_at
        )
        if converted is None:
            continue
        bundle, item_values = converted
        bundles.append(bundle)
        values.extend(item_values)
    return bundles, values


# -- traffic_notices → notice FeatureBundle ----------------------------

_KREX_OCCURRED_DATE_FORMATS: Final[tuple[str, ...]] = (
    "%Y.%m.%d",
    "%Y-%m-%d",
    "%Y%m%d",
)
"""``_parse_krex_occurrence``가 차례로 시도할 발생 일자 strptime 포맷
(실측 정본은 ``"2023.09.27"`` — 나머지는 방어적 fallback)."""

_KREX_OCCURRED_TIME_FORMATS: Final[tuple[str, ...]] = (
    "%H:%M:%S",
    "%H:%M",
    "%H%M%S",
)
"""``_parse_krex_occurrence``가 차례로 시도할 발생 시각 strptime 포맷
(실측 정본은 ``"09:11:24"``)."""


def _parse_krex_occurrence(
    occurred_date: str | None, occurred_time: str | None
) -> datetime | None:
    """EX incident의 occurred_date+occurred_time을 KST aware datetime으로 방어적 파싱.

    realTimeSms는 발생 시각을 ``accDate``("2023.09.27") + ``accHour``("09:11:24")
    두 컬럼으로 쪼개 내려준다(ADR-044 실측, #378). 일자 파싱 실패 시 None,
    시각 파싱 실패/부재 시 None을 반환한다. date-only는 운영자가 기대하는
    "시작 시각"으로 오해되기 쉬워 호출부에서 최초 probing 시각으로 강등한다.
    naive 결과엔 KST tzinfo를 부착한다(ADR-019).
    """
    date_text = (occurred_date or "").strip()
    if not date_text:
        return None
    parsed_date: date | None = None
    for fmt in _KREX_OCCURRED_DATE_FORMATS:
        try:
            parsed_date = datetime.strptime(date_text, fmt).date()
            break
        except ValueError:
            continue
    if parsed_date is None:
        return None
    time_text = (occurred_time or "").strip()
    if not time_text:
        return None
    parsed_time: time | None = None
    for fmt in _KREX_OCCURRED_TIME_FORMATS:
        try:
            parsed_time = datetime.strptime(time_text, fmt).time()
            break
        except ValueError:
            continue
    if parsed_time is None:
        return None
    return datetime.combine(parsed_date, parsed_time, tzinfo=_KST)


def _traffic_notice_natural_key(item: KrexTrafficNoticeItem) -> str:
    """krtour 측 파생 자연키 — 사건 단서 기반 stable key.

    provider ``Incident``에 안정 식별자가 없어(ADR-044) 사건 단서를 normalize
    (strip→lower) 후 ``::``로 잇는다 — ID 시스템이 예약한 ``|``를 피한다.
    raw payload hash는 ``source_record_key``에만 들어가므로, 문구/처리 상태만 바뀐
    같은 사건은 같은 Feature에 source_record 이력으로 누적된다.

    안정 단서가 하나도 없으면 raw hash fallback을 쓴다. 이 경우는 서로 다른
    coordless/message-only row 충돌을 피하는 방어 경로다.
    """
    parts = tuple(
        part
        for part in (
            (item.occurred_date or "").strip().lower(),
            (item.occurred_time or "").strip().lower(),
            (item.route_no or "").strip().lower(),
            (item.direction or "").strip().lower(),
            (item.point_name or "").strip().lower(),
            (item.incident_type_code or "").strip().lower(),
        )
        if part
    )
    if parts:
        return "::".join(parts)
    return f"raw::{make_payload_hash(item.raw)}"


def _safe_notice_type(incident_type: str | None) -> str:
    """incident_type → canonical notice_type, 매핑 실패 시 generic fallback.

    EX incidentType 원문(코드/한글)은 NOTICE_TYPES/alias에 없을 수 있어
    (`normalize_notice_type` ValueError) ``traffic``으로 강등한다(ADR-027). 원문은
    title/payload에 보존된다.
    """
    if incident_type is None or not incident_type.strip():
        return _TRAFFIC_NOTICE_DEFAULT_TYPE
    try:
        return normalize_notice_type(incident_type.strip())
    except ValueError:
        return _TRAFFIC_NOTICE_DEFAULT_TYPE


def _synthesize_notice_title(item: KrexTrafficNoticeItem) -> str:
    """Incident → 비어있지 않은 ``Feature.name`` 합성.

    ``[{route_name|route_no|'고속도로'}] {incident_type|'교통정보'}`` 형태. route와
    type가 모두 비면 point_name(돌발지점명) → message 순으로 80자 truncate해
    쓰고, 그것도 비면 최종 기본 문구를 반환한다(Feature.name은 1자 이상).
    """
    route = (item.route_name or item.route_no or "").strip()
    itype = (item.incident_type or "").strip()
    if route or itype:
        return f"[{route or '고속도로'}] {itype or '교통정보'}".strip()
    point = (item.point_name or "").strip()
    if point:
        return point[:80]
    message = (item.message or "").strip()
    if message:
        return message[:80]
    return "고속도로 교통정보"


async def _traffic_notice_item_to_bundle(
    item: KrexTrafficNoticeItem,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
) -> FeatureBundle:
    # realTimeSms는 일부 row에만 좌표가 있다(실측 36/99, #378). 좌표가 있으면
    # reverse geocoding으로 행정구역을 채우고, 없으면 bjd_code 미상 →
    # global feature_id.
    lon = _to_decimal_or_none(item.longitude)
    lat = _to_decimal_or_none(item.latitude)
    coord = _coord_or_none(lat, lon)
    bjd_code, sigungu, sido, admin = await _reverse_geocode(coord, reverse_geocoder)

    address = Address(
        admin=admin,
        bjd_code=bjd_code,
        sigungu_code=sigungu,
        sido_code=sido,
    )

    natural_key = _traffic_notice_natural_key(item)
    notice_type = _safe_notice_type(item.incident_type)
    title = _synthesize_notice_title(item)
    source_valid_from = _parse_krex_occurrence(
        item.occurred_date, item.occurred_time
    )
    valid_from = source_valid_from or fetched_at
    valid_start_origin = "source" if source_valid_from is not None else "first_probe"
    # realTimeSms에는 종료 시각 컬럼이 없다(#378) — transient feed 만료는 refresh
    # (사라짐) + process_status(payload 보존)가 표현한다(모듈 docstring).
    valid_until: datetime | None = None
    # ``Incident.raw``는 EX API의 원 row다. natural key·정규화된 notice 속성은
    # Feature/lineage에만 두고 immutable source record에는 원 payload만 남긴다.
    raw_data = dict(item.raw)
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=KOR_TRAVEL_TRANSPORT_PROVIDER_NAME,
        dataset_key=DATASET_KEY_HIGHWAY_INCIDENTS,
        source_entity_type=_TRAFFIC_NOTICE_ENTITY_TYPE,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
    )
    # bjd_code는 feature_id에 넣지 않는다(#632) — 정체(congestion) head 좌표가
    # 이동하며 동(洞) 경계를 넘으면 같은 사건이 재키잉돼 중복 feature가 생겼다.
    # 좌표/주소는 표시 속성으로만 유지하고 id는 자연키 단독으로 결정한다.
    feature_id = make_feature_id(
        bjd_code=None,
        kind=FeatureKind.NOTICE.value,
        category=TRAFFIC_NOTICE_CATEGORY,
        source_type=f"{KOR_TRAVEL_TRANSPORT_PROVIDER_NAME}:{DATASET_KEY_HIGHWAY_INCIDENTS}",
        source_natural_key=natural_key,
    )

    title_normalized = normalize_korean_text(title) or title

    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=natural_key,
        kind=FeatureKind.NOTICE,
        name=title_normalized,
        coord=coord,
        address=address,
        category=TRAFFIC_NOTICE_CATEGORY,
        marker_icon=TRAFFIC_NOTICE_MARKER_ICON,
        marker_color=TRAFFIC_NOTICE_MARKER_COLOR,
        detail=NoticeDetail(
            feature_id=feature_id,
            notice_type=notice_type,  # NoticeDetail validator가 다시 정규화(이미 canonical)
            severity=None,  # Incident에 등급 컬럼 없음(ADR-044).
            valid_start_time=valid_from,
            valid_end_time=valid_until,
            source_agency=_TRAFFIC_NOTICE_SOURCE_AGENCY,
            payload={
                "domain": "highway",
                "description": normalize_korean_text(item.message),
                "route_no": item.route_no,
                "route_name": item.route_name,
                "incident_type": item.incident_type,
                "incident_type_code": item.incident_type_code,
                "point_name": item.point_name,
                "direction": item.direction,
                "process_status": item.process_status,
                "process_status_code": item.process_status_code,
                "valid_start_origin": valid_start_origin,
            },
        ),
    )

    source_record = SourceRecord(
        provider=normalize_provider_name(KOR_TRAVEL_TRANSPORT_PROVIDER_NAME),
        dataset_key=DATASET_KEY_HIGHWAY_INCIDENTS,
        source_entity_type=_TRAFFIC_NOTICE_ENTITY_TYPE,
        source_entity_id=natural_key,
        raw_payload_hash=payload_hash,
        raw_data=raw_data,
        fetched_at=fetched_at,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,
        match_method="natural_key",
        confidence=100,
    )
    return FeatureBundle(
        feature=feature,
        source_record=source_record,
        source_link=source_link,
        # 10분 freshness 경로는 geocoder를 결선하지 않는다(assets.py, #667). evidence가 없으면
        # validator는 "좌표 있음 + bjd 없음"을 reverse **실패**(drop)로 본다 — 2026-10-22 prod
        # 첫 적재에서 231/317건이 그렇게 사라졌다. 시도했는지를 실어 보내야 미시도가
        # ``reverse_geocode_not_attempted`` warning으로 갈린다. obs는 좌표 reverse 결과만이다
        # (``_reverse_geocode``는 geocoder 결과만 돌려준다).
        admin_evidence=AdminEvidence(
            obs_code=bjd_code,
            reverse_attempted=coord is not None and reverse_geocoder is not None,
        ),
    )


async def traffic_notices_to_bundles(
    items: Iterable[KrexTrafficNoticeItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """krex 교통 공지(돌발) items → ``list[FeatureBundle]`` (notice kind).

    입력은 provider ``krex.models.Incident``(realTimeSms, #378 — 또는 동일 shape)
    이며, notice Feature에 필요한 모든 파생값은 본 변환부가 생성한다(ADR-044
    reconciliation): 자연키(`_traffic_notice_natural_key`), 제목
    (`_synthesize_notice_title`), notice_type(`_safe_notice_type` — 매핑 실패 시
    ``traffic``), 발생 시각(`_parse_krex_occurrence` → valid_start_time;
    원천 시각이 없거나 파싱 실패하면 fetched_at), source_agency(``한국도로공사`` 고정).
    좌표가 있는 row(실측 36/99)는 Coordinate + reverse geocoding, 없는 row는
    coordless(global feature_id, 원 payload의 노선/지점/방향이 위치 단서)다.

    **transient feed**: 해소된 incident는 사라지므로 재실행마다 활성 집합으로
    refresh되고, 실행 사이 stale Feature가 남는 건 정상이다(모듈 docstring).
    """
    geocoder = (
        cached_reverse_geocoder(reverse_geocoder)
        if reverse_geocoder is not None
        else None
    )
    return [
        await _traffic_notice_item_to_bundle(
            item, fetched_at=fetched_at, reverse_geocoder=geocoder
        )
        for item in items
    ]


# -- 공개 이름 (ADR-114) ------------------------------------------------------
#
# Valkey 상태(``providers.kor_travel_transport_state``)는 PG 변환과 **같은 규칙**으로 자연키·
# 제목·발생 시각을 만들어야 같은 ``feature_id``가 나온다. 규칙을 복제하지 않고 같은 함수를 쓴다.
rest_area_natural_key = _rest_area_natural_key
traffic_notice_natural_key = _traffic_notice_natural_key
safe_notice_type = _safe_notice_type
synthesize_notice_title = _synthesize_notice_title
parse_krex_occurrence = _parse_krex_occurrence
