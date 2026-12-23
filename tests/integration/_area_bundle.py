"""면(area) Feature 하나를 직접 만든다.

숲·산 자료가 kor-travel-forest로 옮겨 간 뒤 면을 싣는 provider 변환기가 없다. 면 저장과
포함 면 조회는 남아 있어 그 SQL을 이 bundle로 시험한다.
"""

from __future__ import annotations

from datetime import datetime

from kortravelmap.core.geometry import normalize_geometry
from kortravelmap.core.ids import make_feature_id, make_payload_hash, make_source_record_key
from kortravelmap.dto import (
    Address,
    AreaDetail,
    Feature,
    FeatureBundle,
    FeatureKind,
    SourceLink,
    SourceRecord,
    SourceRole,
)

_PROVIDER = "python-knps-api"
_DATASET_KEY = "knps_cultural_resources"
_ENTITY_TYPE = "test_area"


def area_bundle(
    source_id: str,
    name: str,
    geom_wkt: str,
    *,
    area_kind: str,
    category: str,
    fetched_at: datetime,
) -> FeatureBundle:
    wkt, centroid = normalize_geometry(geom_wkt)
    raw = {"id": source_id, "name": name}
    payload_hash = make_payload_hash(raw)
    feature_id = make_feature_id(
        bjd_code=None,
        kind=FeatureKind.AREA.value,
        category=category,
        source_type=f"{_PROVIDER}:{_DATASET_KEY}",
        source_natural_key=source_id,
    )
    record_key = make_source_record_key(
        provider=_PROVIDER,
        dataset_key=_DATASET_KEY,
        source_entity_type=_ENTITY_TYPE,
        source_entity_id=source_id,
        raw_payload_hash=payload_hash,
    )
    return FeatureBundle(
        feature=Feature(
            feature_id=feature_id,
            provider_natural_key=source_id,
            kind=FeatureKind.AREA,
            name=name,
            coord=centroid,
            address=Address(),
            geom=wkt,
            category=category,
            marker_icon="park",
            marker_color="P-10",
            detail=AreaDetail(feature_id=feature_id, area_kind=area_kind),
        ),
        source_record=SourceRecord(
            provider=_PROVIDER,
            dataset_key=_DATASET_KEY,
            source_entity_type=_ENTITY_TYPE,
            source_entity_id=source_id,
            raw_payload_hash=payload_hash,
            raw_data=raw,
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
