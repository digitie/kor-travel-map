"""``kortravelmap.providers.knps`` — 국립공원 문화자원 → place Feature 변환.

국립공원의 탐방안내소·야영장·화장실·대피소·지질명소·탐방로·보호지역은 kor-travel-forest가
수집한다. Map은 문화자원만 받는다.

파일 해석(CP949 디코딩, 좌표 변환)은 `python-knps-api`의 책임이고(ADR-006/044), 본 모듈은
이미 행 단위로 풀린 record를 받아 ``FeatureBundle``을 만드는 순수 변환 함수만 둔다(ADR-002).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Protocol, runtime_checkable

from kortravelmap.category import get_category, is_known_category_code
from kortravelmap.core.address import normalize_korean_text
from kortravelmap.core.ids import (
    make_feature_id,
    make_payload_hash,
    make_source_record_key,
)
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.dto import (
    Address,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    PlaceDetail,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.geocoding import ReverseGeocoder, cached_reverse_geocoder

__all__ = [
    "DATASET_KEY_CULTURAL_RESOURCES",
    "PROVIDER_NAME",
    "KnpsPointRecord",
    "cultural_resources_to_bundles",
    "resolve_cultural_resource_category",
]


PROVIDER_NAME: Final[str] = "python-knps-api"
"""canonical provider name (ADR-024/028 ``CANONICAL_PROVIDER_NAMES``)."""

DATASET_KEY_CULTURAL_RESOURCES: Final[str] = "knps_cultural_resources"
"""국립공원 문화자원 dataset key."""

_MARKER_COLOR: Final[str] = "P-08"
_SOURCE_ENTITY_TYPE: Final[str] = "knps_facility"


@runtime_checkable
class KnpsPointRecord(Protocol):
    """파싱된 KNPS point dataset 한 행의 입력 shape.

    knps-api raw CSV를 호출자/파서가 행 단위로 푼 결과. provider 변환 함수는 본
    Protocol만 의존 — 실제 model(dataclass/dict wrapper)이 이 shape를 만족하면 된다.
    """

    @property
    def source_id(self) -> str:
        """provider 원천 식별자 (관리번호/일련번호 등). dedup/결정적 ID용."""
        ...

    @property
    def name(self) -> str | None:
        """시설 이름 (한글). knps-api ``KnpsPlaceRecord.name``은 ``str | None``
        (ADR-044 — provider 실모델 기준). 없으면 행 skip."""
        ...

    @property
    def longitude(self) -> Decimal | float | None:
        """경도 (WGS84). ``None``이면 좌표 없는 feature."""
        ...

    @property
    def latitude(self) -> Decimal | float | None:
        """위도 (WGS84)."""
        ...

    @property
    def raw(self) -> dict[str, Any]:
        """원천 row 전체 (raw_data JSONB 보존 + subtype 분기용)."""
        ...


def resolve_cultural_resource_category(raw: dict[str, Any]) -> tuple[str, str]:
    """cultural_resources row의 ``RESOURCE_TYPE``에 따라 (category, place_kind).

    ``docs/etl/knps-feature-etl.md §2.3`` 분기표. 키 이름은 대소문자/한영 변형을 폭넓게
    탐색하고, 못 찾으면 일반 유산 코드로 fallback.
    """
    # RESOURCE_TYPE 후보 키 (knps CSV 컬럼 변형 대비).
    rtype = ""
    for key in ("RESOURCE_TYPE", "resource_type", "자원유형", "구분", "유형"):
        val = raw.get(key)
        if val:
            rtype = str(val)
            break

    if "사찰" in rtype:
        return "01070100", "temple"  # TOURISM_HERITAGE_TEMPLE
    if any(tok in rtype for tok in ("유적", "사적", "기념물")):
        return "01070300", "historic_site"  # TOURISM_HERITAGE_HISTORIC_SITE
    return "01070000", "cultural_resource"  # TOURISM_HERITAGE (기타)


def _coord(record: KnpsPointRecord) -> Coordinate | None:
    """record 좌표 → ``Coordinate`` (없거나 0/범위밖이면 ``None``)."""
    lon, lat = record.longitude, record.latitude
    if lon is None or lat is None:
        return None
    try:
        return Coordinate(lon=Decimal(str(lon)), lat=Decimal(str(lat)))
    except (ValueError, ArithmeticError):
        # 한국 경계 밖/파싱 실패 → 좌표 없는 feature로 (Coordinate validator raise).
        return None


def _maki_for(category: str) -> str:
    """category 코드의 maki icon (없으면 fallback 'marker')."""
    if is_known_category_code(category):
        return get_category(category).mapbox_maki_icon or "marker"
    return "marker"


#: provider가 원천 값을 **고친** 이름(예: python-knps-api a472a37의 ``現노고단대피소`` →
#: ``노고단대피소``)을 원천 행에 덧붙이는 예약 키. 원천 필드와 겹치지 않게 ``__`` 접두를 쓴다
#: (provider의 ``__knps_point_wgs84__``와 같은 관례).
_DISPLAY_NAME_RAW_KEY: Final[str] = "__map_display_name__"


def _point_raw_data(record: KnpsPointRecord) -> dict[str, Any]:
    """원천 행 + (이름이 원천 값 그대로가 아닐 때만) 표시 이름.

    원천 행이 같으면 해시도 같아서 적재가 그 행을 "바뀌지 않음"으로 보고 Feature 이름을 고치지
    않는다 — provider의 이름 정규화가 바뀌어도 운영 이름이 옛 값으로 남는다. 그래서 MOIS
    ``display_name``처럼 **결과**를 해시에 넣는다. 이름이 원천 값 중 하나와 같은 평범한 행은
    해시가 그대로다(재변환 없음).
    """
    raw_data = dict(record.raw)
    name = record.name
    if (
        name is not None
        and name.strip()
        and name not in {value for value in raw_data.values() if isinstance(value, str)}
    ):
        raw_data[_DISPLAY_NAME_RAW_KEY] = name
    return raw_data


async def _point_record_to_bundle(
    record: KnpsPointRecord,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
) -> FeatureBundle | None:
    """KNPS point record 1건 → place ``FeatureBundle``.

    이름 없는 record는 ``None`` 반환 — ``Feature.name`` 필수에 표시/검색 단서가
    없다 (mcst/datagokr file-data와 동일 규칙, 호출자가 skip).
    """
    normalized_name = normalize_korean_text(record.name)
    if normalized_name is None:  # None/빈/공백-only 이름 모두 skip
        return None

    category, place_kind = resolve_cultural_resource_category(record.raw)

    raw_data = _point_raw_data(record)
    payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider=PROVIDER_NAME,
        dataset_key=DATASET_KEY_CULTURAL_RESOURCES,
        source_entity_type=_SOURCE_ENTITY_TYPE,
        source_entity_id=record.source_id,
        raw_payload_hash=payload_hash,
    )

    # KNPS file dataset엔 법정동코드가 없다. 좌표가 있고 reverse_geocoder가 주입되면
    # feature_id 계산 전에 await해 bjd_code를 채운다 (ADR-009 — feature_id는 bjd 의존).
    coord = _coord(record)
    address: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        address = await reverse_geocoder(coord)
    bjd_code = address.bjd_code if address is not None else None

    feature_id = make_feature_id(
        bjd_code=bjd_code,  # 없으면 make_feature_id 내부에서 'global'
        kind=FeatureKind.PLACE.value,
        category=category,
        source_type=f"{PROVIDER_NAME}:{DATASET_KEY_CULTURAL_RESOURCES}",
        source_natural_key=record.source_id,
    )

    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=record.source_id,
        kind=FeatureKind.PLACE,
        name=normalized_name,
        coord=coord,
        address=address or Address(),
        category=category,
        marker_icon=_maki_for(category),
        marker_color=_MARKER_COLOR,
        detail=PlaceDetail(
            feature_id=feature_id,
            place_kind=place_kind,
            payload={"knps_dataset": DATASET_KEY_CULTURAL_RESOURCES},
        ),
    )
    source_record = SourceRecord(
        provider=normalize_provider_name(PROVIDER_NAME),
        dataset_key=DATASET_KEY_CULTURAL_RESOURCES,
        source_entity_type=_SOURCE_ENTITY_TYPE,
        source_entity_id=record.source_id,
        raw_payload_hash=payload_hash,
        raw_data=raw_data,
        fetched_at=fetched_at,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,  # KNPS는 해당 시설의 1차 source
        match_method="natural_key",
        confidence=100,
    )
    return FeatureBundle(
        feature=feature, source_record=source_record, source_link=source_link
    )


async def cultural_resources_to_bundles(
    records: Iterable[KnpsPointRecord],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """국립공원 문화자원의 파싱된 행들 → ``list[FeatureBundle]`` (입력 순서 유지).

    이름 없는 행은 건너뛴다. 원천에 법정동코드가 없으므로 ``reverse_geocoder``를 주면 좌표로
    ``bjd_code``를 채워 ``feature_id``가 'global' bucket을 벗어난다(ADR-009). 같은 좌표는 한 번만
    묻는다.
    """
    geocoder = (
        cached_reverse_geocoder(reverse_geocoder)
        if reverse_geocoder is not None
        else None
    )
    bundles: list[FeatureBundle] = []
    for record in records:
        bundle = await _point_record_to_bundle(
            record, fetched_at=fetched_at, reverse_geocoder=geocoder
        )
        if bundle is not None:
            bundles.append(bundle)
    return bundles
