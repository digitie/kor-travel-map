"""공공 관광 파일·숲길·졸음쉼터의 원천별 식별과 Feature 변환."""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from shapely.geometry import LineString, MultiLineString

from kortravelmap.core.ids import make_feature_id, make_payload_hash, make_source_record_key
from kortravelmap.core.route_course import geodesic_length_m
from kortravelmap.dto import (
    Address,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    RouteDetail,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.dto.route import ROUTE_TYPE_FOREST_TRAIL, ROUTE_TYPE_HIKING_COURSE
from kortravelmap.geocoding import AddressGeocoder
from kortravelmap.providers.krex import REST_AREA_CATEGORY
from kortravelmap.providers.krforest import FOREST_ROUTE_CATEGORY
from kortravelmap.providers.standard_data import (
    MUSEUM_CATEGORY,
    TOURIST_ATTRACTION_CATEGORY,
    _homepage_urls,
    _standard_place_to_bundle,
)

# dataset → provider, place_kind, category, fallback marker
PLACES = {
    "krforest_welfare": (
        "python-krforest-api",
        "forest_welfare",
        TOURIST_ATTRACTION_CATEGORY,
        "park",
    ),
    "knps_geosites": ("python-knps-api", "geosite", TOURIST_ATTRACTION_CATEGORY, "mountain"),
    "datagokr_river_museums": ("python-datagokr-api", "river_museum", MUSEUM_CATEGORY, "museum"),
    "datagokr_visiting_breweries": (
        "python-datagokr-api",
        "visiting_brewery",
        TOURIST_ATTRACTION_CATEGORY,
        "beer",
    ),
    "transport_shelters": ("kor-travel-transport", "drowsy_shelter", REST_AREA_CATEGORY, "parking"),
    "krmount_points": ("python-krmount-api", "trail_poi", TOURIST_ATTRACTION_CATEGORY, "mountain"),
}


def village_sources(
    records: Sequence[Any], rural: Iterable[Mapping[str, str]], best: Iterable[Mapping[str, str]]
) -> list[Any]:
    """양쪽에서 유일한 시도·시군구·마을명만 사용하고 개인 이름은 읽지 않는다."""
    keys = [
        tuple(
            str(getattr(r, k, None) or "").strip()
            for k in ("ctprvn_nm", "signgu_nm", "exprn_vilage_nm")
        )
        for r in records
    ]
    counts = Counter(keys)
    extra: dict[tuple[str, ...], dict[str, Any]] = {}
    for rows, cols in (
        (rural, ("시도명", "시군구명", "체험마을명")),
        (best, ("시도", "시군", "마을명")),
    ):
        index: dict[tuple[str, ...], list[Mapping[str, str]]] = {}
        for row in rows:
            key = tuple(row[c].strip() for c in cols)
            if all(key) and counts[key] == 1:
                index.setdefault(key, []).append(row)
        for key, matches in index.items():
            if len(matches) != 1:
                continue
            fields = extra.setdefault(key, {})
            if cols[0] == "시도":
                fields.update(
                    is_eutteum=True, eutteum_year=matches[0]["심사연도"], eutteum_source="15117119"
                )
            else:
                fields.update(
                    program=matches[0]["체험프로그램명"],
                    program_type=matches[0]["체험프로그램구분"],
                    program_source="15132811",
                )
    return [
        r.model_copy(update={"raw": {**r.raw, "village_sources": extra[k]}}) if k in extra else r
        for r, k in zip(records, keys, strict=True)
    ]


def _eligible_geocoder(
    info: Mapping[str, Any], geocoder: AddressGeocoder | None
) -> AddressGeocoder | None:
    if info.get("coordinate_conflict") or info.get("address_conflict"):
        return None
    return geocoder


async def place_bundles(
    dataset: str,
    records: Iterable[Any],
    *,
    fetched_at: datetime,
    reverse_geocoder: Any = None,
    address_geocoder: Any = None,
) -> list[FeatureBundle]:
    provider, kind, category, icon = PLACES[dataset]
    result = []
    seen = set()
    for obj in records:
        tel = road = legal = lat = lon = url = None
        info: dict[str, Any] = {}
        if dataset == "transport_shelters":
            raw = dict(obj)
            if raw.get("facility_type") != "rest_area":
                raise ValueError("invalid shelter type")
            key, name = raw["provider_id"], raw["name"]
            road, legal = raw.get("road_address"), raw.get("lot_address")
            lon, lat = raw.get("longitude"), raw.get("latitude")
            info = {
                k: raw.get(k)
                for k in (
                    "facility_type",
                    "route_no",
                    "route_name",
                    "direction",
                    "parking_spaces",
                    "has_toilet",
                    "amenities",
                    "reference_date",
                    "cctv_count",
                )
            }
        elif dataset.startswith("datagokr_"):
            raw = dict(obj.raw)
            road = raw["주소"].strip()
            if dataset == "datagokr_river_museums":
                name = raw["문화관명"].strip()
                tel = raw["전화번호"]
                info = dict(
                    dataset_id="15006197",
                    hours=raw["운영시간"],
                    facilities=raw["주요시설"],
                    section=raw["구간명"],
                )
            else:
                name = raw["상호명"].strip()
                url = raw["홈페이지"]
                info = dict(
                    dataset_id="15048756",
                    beverage=raw["주종"],
                    walk_in=raw["양조장상시방문가능여부"],
                    reservation=raw["양조장예약방문가능여부"],
                    validity=raw["양조장선정유효기간년도"],
                )
            if not road:
                raise ValueError("missing address")
            key = make_payload_hash([name, road])
        elif dataset == "krmount_points":
            number, record = obj
            raw = {"dataset_id": number, "record": dict(record.raw)}
            name = record.name or record.trail_name
            lon, lat = record.longitude, record.latitude
            if not name or lon is None or lat is None:
                continue
            key = f"{number}:{record.source_id}:{make_payload_hash([record.trail_id, lon, lat])}"
            info = dict(dataset_id=number, trail_id=record.trail_id, trail_name=record.trail_name)
        else:
            raw = dict(obj.raw)
            key, name = obj.source_id, obj.name
            lon, lat = obj.longitude, obj.latitude
            if dataset == "krforest_welfare":
                tel = obj.tel
                if not obj.address_conflict:
                    road, legal = obj.address, obj.jibun_address
                info = dict(
                    dataset_id="15061976",
                    coordinate_conflict=obj.coordinate_conflict,
                    address_conflict=obj.address_conflict,
                )
            else:
                road = raw.get("대표주소")
                info = dict(
                    dataset_id="15137890",
                    geopark=raw.get("지질공원명"),
                    classification=raw.get("구분"),
                )
        if (
            not isinstance(key, str)
            or not key.strip()
            or not name
            or not name.strip()
            or key in seen
        ):
            raise ValueError(f"{dataset}: missing identity or duplicate")
        seen.add(key)
        result.append(
            await _standard_place_to_bundle(
                provider_name=provider,
                name=name,
                natural_key=key,
                dataset_key=dataset,
                entity_type=kind,
                category=category,
                place_kind=kind,
                road_text=road,
                legal_text=legal,
                latitude=lat,
                longitude=lon,
                phone_raw=tel,
                facility_info=info,
                raw_data=raw,
                default_icon=icon,
                marker_color="P-06",
                fetched_at=fetched_at,
                reverse_geocoder=reverse_geocoder,
                address_geocoder=_eligible_geocoder(info, address_geocoder),
                address_resolver=None,
                urls=_homepage_urls(url),
            )
        )
    return result


class InvalidTrack(ValueError):
    """A track with no usable geometry or out-of-region vertices."""


def mountain_route(number: str, track: Any, *, fetched_at: datetime) -> FeatureBundle:
    """경로를 대표 봉우리로 오인하거나 분리된 구간을 이어 그리지 않는다."""
    provider = "python-krmount-api"
    dataset = "krmount_courses"
    key = f"{number}:{track.source_id}"
    lines = [[(pt.lon, pt.lat) for pt in segment] for segment in track.segments]
    lines = [line for line in lines if len(set(line)) >= 2]
    if not lines or any(
        not (123 <= x <= 133 and 32 <= y <= 39.5) for line in lines for x, y in line
    ):
        raise InvalidTrack("invalid KOMOUNT track")
    geom = LineString(lines[0]) if len(lines) == 1 else MultiLineString(lines)
    lon, lat = lines[0][0]
    raw = {
        "dataset_id": number,
        "member": track.member,
        "name": track.name,
        "mountain_name": track.mountain_name if number == "15098177" else None,
        "part_count": len(lines),
        "geometry_hash": make_payload_hash(geom.wkb_hex),
    }
    digest = make_payload_hash(raw)
    source_key = make_source_record_key(
        provider=provider,
        dataset_key=dataset,
        source_entity_type="mount_course",
        source_entity_id=key,
        raw_payload_hash=digest,
    )
    fid = make_feature_id(
        bjd_code=None,
        kind="route",
        category=FOREST_ROUTE_CATEGORY,
        source_type=f"{provider}:{dataset}",
        source_natural_key=key,
    )
    detail = RouteDetail(
        feature_id=fid,
        route_type=ROUTE_TYPE_HIKING_COURSE if len(lines) == 1 else ROUTE_TYPE_FOREST_TRAIL,
        geometry_source="krmount_gpx",
        geometry_status="provided",
        total_distance_meters=Decimal(str(round(geodesic_length_m(geom), 1))),
        payload={**raw, "course_key": key, "dataset_key": dataset},
    )
    return FeatureBundle(
        feature=Feature(
            feature_id=fid,
            provider_natural_key=key,
            kind=FeatureKind.ROUTE,
            name=track.name,
            coord=Coordinate(lon=Decimal(str(lon)), lat=Decimal(str(lat))),
            address=Address(),
            geom=geom.wkt,
            category=FOREST_ROUTE_CATEGORY,
            marker_icon="mountain",
            marker_color="P-06",
            detail=detail,
        ),
        source_record=SourceRecord(
            provider=provider,
            dataset_key=dataset,
            source_entity_type="mount_course",
            source_entity_id=key,
            raw_payload_hash=digest,
            raw_data=raw,
            fetched_at=fetched_at,
            source_record_key=source_key,
        ),
        source_link=SourceLink(
            feature_id=fid,
            source_record_key=source_key,
            source_role=SourceRole.PRIMARY,
            match_method="natural_key",
            confidence=100,
        ),
    )
