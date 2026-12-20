from datetime import UTC, datetime

import pytest
from datagokr import PublicRuralExperienceVillage
from krmount import Record, parse_gpx
from shapely import from_wkt

from kortravelmap.providers.kor_travel_transport import (
    TransportExportContractError,
    parse_rest_area,
)
from kortravelmap.providers.travel_content import mountain_route, place_bundles, village_sources

NOW = datetime(2026, 12, 20, tzinfo=UTC)
pytestmark = pytest.mark.unit


def test_unique_villages_only() -> None:
    base = PublicRuralExperienceVillage.model_validate(
        dict(ctprvnNm="충남", signguNm="공주", exprnVilageNm="밤마을")
    )
    best = {"시도": "충남", "시군": "공주", "마을명": " 밤마을 ", "심사연도": "2024"}
    rural = {
        "시도명": "충남",
        "시군구명": "공주",
        "체험마을명": "밤마을",
        "체험프로그램명": "밤",
        "체험프로그램구분": "농사",
        "대표자성명": "비공개",
    }
    [joined] = village_sources([base], [rural], [best])
    assert joined.raw["village_sources"]["is_eutteum"]
    assert joined.raw["village_sources"]["program"] == "밤"
    assert "비공개" not in str(joined.raw)
    assert village_sources([base], [], [best, best]) == [base]
    assert village_sources([base, base], [], [best]) == [base, base]


def test_gpx_keeps_segments_and_source_namespace() -> None:
    [track] = parse_gpx(b"""<gpx><trk><name>course</name>
    <trkseg><trkpt lon="127" lat="37"/><trkpt lon="127.1" lat="37"/></trkseg>
    <trkseg><trkpt lon="128" lat="37"/><trkpt lon="128.1" lat="37"/></trkseg>
    </trk></gpx>""")
    a, b = [mountain_route(key, track, fetched_at=NOW) for key in ("15098177", "15108080")]
    assert a.feature.feature_id != b.feature.feature_id
    assert len(from_wkt(a.feature.geom).geoms) == 2
    assert a.source_record.raw_data["mountain_name"] is None


async def test_shelters_are_not_service_areas() -> None:
    row = dict(
        name="쉼터",
        provider_id="1",
        facility_type="rest_area",
        latitude=37.1,
        longitude=127.1,
        parking_spaces=0,
    )
    [shelter] = await place_bundles("transport_shelters", [row], fetched_at=NOW)
    assert shelter.feature.marker_icon != "fast-food"
    assert shelter.feature.detail.facility_info["parking_spaces"] == 0
    with pytest.raises(TransportExportContractError):
        parse_rest_area(row)
    with pytest.raises(ValueError, match="invalid shelter type"):
        await place_bundles(
            "transport_shelters", [dict(row, facility_type="service_area")], fetched_at=NOW
        )


async def test_course_ids_can_repeat_at_different_points() -> None:
    rows = [
        ("15097960", Record("1", None, "T", "길", 37.0, lon, {})) for lon in [127.1, 127.2, None]
    ]
    bundles = await place_bundles("krmount_points", rows, fetched_at=NOW)
    assert len({b.feature.feature_id for b in bundles}) == 2


async def test_forward_geocoding_respects_each_forest_rows_conflicts() -> None:
    from decimal import Decimal
    from types import SimpleNamespace

    from kortravelmap.dto import Address, Coordinate

    calls: list[str | None] = []

    async def locate(address: Address) -> Coordinate:
        calls.append(address.road)
        return Coordinate(lon=Decimal("127.1"), lat=Decimal("37.1"))

    rows = [
        SimpleNamespace(
            source_id=str(index),
            name="숲",
            raw={},
            tel=None,
            longitude=None,
            latitude=None,
            address=f"서울특별시 종로구 종로 {index}",
            jibun_address=None,
            coordinate_conflict=index == 1,
            address_conflict=index == 2,
        )
        for index in (1, 2, 3)
    ]
    bundles = await place_bundles(
        "krforest_welfare", rows, fetched_at=NOW, address_geocoder=locate
    )
    assert calls == ["서울특별시 종로구 종로 3"]
    assert [bundle.feature.coord is not None for bundle in bundles] == [False, False, True]
