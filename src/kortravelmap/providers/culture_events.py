"""한눈에보는문화정보(공연·전시 일정) → event ``FeatureBundle``.

실제 응답은 아직 확인하지 못했다(활용신청 전). 명세와 지어낸 응답으로 만들었다.

- 받는 것은 공연과 전시뿐이다. 축제는 TourAPI가 1차 원천이라 이 자료에서 받지 않는다. 그래도 겹치는
  행사는 중복 검토가 본다.
- 포스터와 사진은 이용 조건을 확인하지 못해 주소도 저장하지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any, Final, Protocol, runtime_checkable

from kortravelmap.category import PlaceCategoryCode
from kortravelmap.core.address import normalize_korean_text
from kortravelmap.core.events import has_required_event_details
from kortravelmap.core.ids import make_feature_id, make_payload_hash, make_source_record_key
from kortravelmap.dto import (
    Address,
    EventDetail,
    Feature,
    FeatureBundle,
    FeatureKind,
    FeatureQualityState,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.geocoding import ReverseGeocoder
from kortravelmap.providers.standard_data import _coordinate_or_none

__all__ = [
    "CULTURE_EVENT_ENTITY_TYPE",
    "DATASET_KEY_CULTURE_EVENTS",
    "CultureEventItem",
    "culture_events_to_bundles",
]

PROVIDER_NAME: Final = "python-mcst-api"
DATASET_KEY_CULTURE_EVENTS: Final = "mcst_culture_events"
CULTURE_EVENT_ENTITY_TYPE: Final = "culture_event"
_CATEGORY: Final = PlaceCategoryCode.TOURISM_EVENT.value
_IMAGE_FIELDS: Final = frozenset({"thumbnail", "imgUrl"})


@runtime_checkable
class CultureEventItem(Protocol):
    """공연·전시 한 건(``mcst.CultureEvent``)."""

    seq: str
    title: str
    start_date: date
    end_date: date
    place: str
    realm: str | None
    area: str | None
    sigungu: str | None
    longitude: float | None
    latitude: float | None
    raw: Mapping[str, Any]


async def _to_bundle(
    item: CultureEventItem,
    name: str,
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None,
) -> FeatureBundle:
    coord = _coordinate_or_none(item.longitude, item.latitude)
    geo: Address | None = None
    if coord is not None and reverse_geocoder is not None:
        geo = await reverse_geocoder(coord)
    region = " ".join(part for part in (item.area, item.sigungu) if part) or None
    address = geo or Address(legal=region)
    raw_data = {key: value for key, value in item.raw.items() if key not in _IMAGE_FIELDS}
    payload_hash = make_payload_hash(raw_data)
    record_key = make_source_record_key(
        provider=PROVIDER_NAME,
        dataset_key=DATASET_KEY_CULTURE_EVENTS,
        source_entity_type=CULTURE_EVENT_ENTITY_TYPE,
        source_entity_id=item.seq,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code=address.bjd_code,
        kind=FeatureKind.EVENT.value,
        category=_CATEGORY,
        source_type=f"{PROVIDER_NAME}:{DATASET_KEY_CULTURE_EVENTS}",
        source_natural_key=item.seq,
    )
    payload = {"realm": item.realm, "region": region, "attribution": "한국문화정보원"}
    feature = Feature(
        feature_id=feature_id,
        provider_natural_key=item.seq,
        kind=FeatureKind.EVENT,
        name=name,
        coord=coord,
        address=address,
        category=_CATEGORY,
        marker_icon="theatre",
        marker_color="P-11",
        detail=EventDetail(
            feature_id=feature_id,
            event_kind="culture_event",
            starts_on=item.start_date,
            ends_on=item.end_date,
            venue_name=normalize_korean_text(item.place),
            content_id=item.seq,
            payload={key: value for key, value in payload.items() if value},
        ),
    )
    if not has_required_event_details(feature.detail):
        feature = feature.model_copy(update={"quality_state": FeatureQualityState.QUARANTINED})
    return FeatureBundle(
        feature=feature,
        source_record=SourceRecord(
            provider=PROVIDER_NAME,
            dataset_key=DATASET_KEY_CULTURE_EVENTS,
            source_entity_type=CULTURE_EVENT_ENTITY_TYPE,
            source_entity_id=item.seq,
            raw_payload_hash=payload_hash,
            raw_data=raw_data,
            fetched_at=fetched_at,
            source_record_key=record_key,
        ),
        source_link=SourceLink(
            feature_id=feature_id,
            source_record_key=record_key,
            source_role=SourceRole.PRIMARY,
            match_method="natural_key",
            confidence=100,
        ),
    )


async def culture_events_to_bundles(
    items: Iterable[CultureEventItem],
    *,
    fetched_at: datetime,
    reverse_geocoder: ReverseGeocoder | None = None,
) -> list[FeatureBundle]:
    """공연·전시 행 → event. 이름이 비면 싣지 않는다."""
    return [
        await _to_bundle(item, name, fetched_at=fetched_at, reverse_geocoder=reverse_geocoder)
        for item in items
        if (name := normalize_korean_text(item.title)) is not None
    ]
