"""국립공원 문화자원 → place Feature 변환(``providers.knps``)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from kortravelmap.dto import Coordinate, FeatureBundle, FeatureKind, SourceRole
from kortravelmap.providers.knps import (
    DATASET_KEY_CULTURAL_RESOURCES,
    PROVIDER_NAME,
    cultural_resources_to_bundles,
    resolve_cultural_resource_category,
)

_KST = timezone(timedelta(hours=9))
_FETCHED = datetime(2026, 5, 29, 12, 0, tzinfo=_KST)


@dataclass(frozen=True)
class _Rec:
    """`KnpsPointRecord` Protocol 만족."""

    source_id: str
    name: str | None
    longitude: Decimal | None
    latitude: Decimal | None
    raw: dict[str, Any]


def _bundles(records: Iterable[_Rec], **kwargs: Any) -> list[FeatureBundle]:
    return asyncio.run(cultural_resources_to_bundles(records, fetched_at=_FETCHED, **kwargs))


def _one(**over: Any) -> FeatureBundle:
    name = over.get("name", "북한산 문화자원")
    return _bundles(
        [
            _Rec(
                source_id=over.get("source_id", "KN-001"),
                name=name,
                longitude=over.get("longitude", Decimal("126.9876")),
                latitude=over.get("latitude", Decimal("37.6584")),
                # 실제 record처럼 이름은 원천 행의 한 값이다.
                raw=over.get("raw", {"MNG_NO": "KN-001", "KOR_NM": name}),
            )
        ]
    )[0]


@pytest.mark.parametrize(
    ("rtype", "category", "place_kind"),
    [
        ("사찰", "01070100", "temple"),
        ("유적", "01070300", "historic_site"),
        ("사적지", "01070300", "historic_site"),
        ("기념물", "01070300", "historic_site"),
        ("전망대", "01070000", "cultural_resource"),
        ("", "01070000", "cultural_resource"),
    ],
)
def test_cultural_resource_subtype_branching(
    rtype: str, category: str, place_kind: str
) -> None:
    cat, kind = resolve_cultural_resource_category({"RESOURCE_TYPE": rtype})
    assert (cat, kind) == (category, place_kind)


def test_cultural_resource_bundle_dynamic_category() -> None:
    b = _one(
        name="화엄사",
        raw={"RESOURCE_TYPE": "사찰", "MNG_NO": "CR-1"},
    )
    assert b.feature.category == "01070100"
    assert b.feature.detail.place_kind == "temple"
    assert b.feature.marker_icon == "religious-buddhist"


def test_stored_identity_is_unchanged() -> None:
    """이미 실린 장소의 식별값이다. 바뀌면 다음 적재가 같은 장소를 새로 만든다."""
    b = _one(name="화엄사", raw={"RESOURCE_TYPE": "사찰", "MNG_NO": "CR-1", "KOR_NM": "화엄사"})
    assert b.feature.feature_id == "f_global_p_9b8b827c0211ac68"
    assert b.source_record.source_record_key == "sr_345494d04afb805a6a78"
    assert b.source_record.source_entity_type == "knps_facility"
    assert b.source_record.dataset_key == DATASET_KEY_CULTURAL_RESOURCES
    assert b.feature.kind is FeatureKind.PLACE
    assert b.feature.marker_color == "P-08"
    assert b.feature.detail.payload == {"knps_dataset": "knps_cultural_resources"}


def test_missing_coord_yields_none() -> None:
    b = _one(longitude=None, latitude=None)
    assert b.feature.coord is None
    assert b.source_record.raw_data == {"MNG_NO": "KN-001", "KOR_NM": "북한산 문화자원"}


def test_provider_corrected_name_enters_raw_hash_only_when_it_differs_from_source() -> None:
    """provider가 고친 이름은 원천 값과 다르다 — 해시에 넣어 재적재가 이름을 고친다."""
    plain = _one(name="화엄사", raw={"시설물": "화엄사"})
    fixed = _one(name="화엄사", raw={"시설물": "現화엄사"})
    assert plain.source_record.raw_data == {"시설물": "화엄사"}
    assert fixed.source_record.raw_data == {
        "시설물": "現화엄사",
        "__map_display_name__": "화엄사",
    }
    assert (
        fixed.source_record.raw_payload_hash
        != _one(name="現화엄사", raw={"시설물": "現화엄사"}).source_record.raw_payload_hash
    )


def test_out_of_korea_coord_is_dropped() -> None:
    # 한국 경계 밖 좌표는 Coordinate validator가 reject → coord=None.
    b = _one(longitude=Decimal("0.0"), latitude=Decimal("0.0"))
    assert b.feature.coord is None


def test_nameless_records_are_skipped_and_order_is_kept() -> None:
    coord = (Decimal("127.0"), Decimal("37.5"))
    bundles = _bundles(
        [
            _Rec("K-1", None, *coord, {}),
            _Rec("K-2", "둘째", *coord, {}),
            _Rec("K-3", "  ", *coord, {}),
            _Rec("K-4", "넷째", *coord, {}),
        ]
    )
    assert [b.source_record.source_entity_id for b in bundles] == ["K-2", "K-4"]


def test_same_coordinate_is_reverse_geocoded_once() -> None:
    asked: list[Coordinate] = []

    async def reverse(coord: Coordinate) -> None:
        asked.append(coord)

    coord = (Decimal("127.0"), Decimal("37.5"))
    _bundles(
        [_Rec("K-1", "하나", *coord, {}), _Rec("K-2", "둘", *coord, {})],
        reverse_geocoder=reverse,
    )
    assert len(asked) == 1


def test_primary_source_and_bundle_references() -> None:
    b = _one()
    assert b.source_link.source_role is SourceRole.PRIMARY
    assert b.source_link.confidence == 100
    assert b.source_record.provider == PROVIDER_NAME
    assert b.source_link.feature_id == b.feature.feature_id
    assert b.source_link.source_record_key == b.source_record.source_record_key
