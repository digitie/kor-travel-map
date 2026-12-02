"""``test_providers_krforest`` — 산림청 휴양림/수목원 → FeatureBundle (T-RV-53a).

범위: ``recreation_forests_to_bundles`` / ``arboretums_to_bundles`` happy path,
좌표 nullable, 휴양림 자연키(항상 ``휴양림명::시도명`` — 제공기관코드는 키가 아니다),
place 카테고리/place_kind,
결정성, SourceLink PRIMARY, ReverseGeocoder bjd 보강.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from kortravelmap.dto import Address, Coordinate, FeatureBundle, FeatureKind, SourceRole
from kortravelmap.providers.krforest import (
    ARBORETUM_CATEGORY,
    DATASET_KEY_ARBORETUMS,
    DATASET_KEY_DULLE_TRAILS,
    DATASET_KEY_MOUNTAIN_TRAILS,
    DATASET_KEY_RECREATION_FORESTS,
    FOREST_ROUTE_CATEGORY,
    FOREST_ROUTE_MARKER_COLOR,
    KRFOREST_MARKER_COLOR,
    RECREATION_FOREST_CATEGORY,
    RECREATION_FOREST_PROVINCE_REFILER_CODE,
    recreation_forest_natural_key,
    select_recreation_forest_rows,
    split_recreation_forest_status,
)
from kortravelmap.providers.krforest import (
    arboretums_to_bundles as _arboretums_async,
)
from kortravelmap.providers.krforest import (
    forest_trails_to_bundles as _forest_trails_async,
)
from kortravelmap.providers.krforest import (
    recreation_forests_to_bundles as _recreation_forests_async,
)

KST = timezone(timedelta(hours=9))


def recreation_forests_to_bundles(items: Iterable[Any], **kwargs: Any) -> list[FeatureBundle]:
    return asyncio.run(_recreation_forests_async(items, **kwargs))


def arboretums_to_bundles(items: Iterable[Any], **kwargs: Any) -> list[FeatureBundle]:
    return asyncio.run(_arboretums_async(items, **kwargs))


def forest_trails_to_bundles(items: Iterable[Any], **kwargs: Any) -> list[FeatureBundle]:
    return asyncio.run(_forest_trails_async(items, **kwargs))


@dataclass(frozen=True)
class _Forest:
    """``RecreationForestItem`` 만족 fixture(datagokr ``PublicRecreationForest`` 필드명)."""

    rcrfrst_nm: str | None
    ctprvn_nm: str | None
    rcrfrst_type: str | None
    rdnmadr: str | None
    telephone_number: str | None
    homepage_url: str | None
    latitude: float | None
    longitude: float | None
    instt_code: str | None
    aceptnc_co: int | None = None
    admfee: str | None = None
    stayng_posbl_yn: str | None = None
    main_fclty_nm: str | None = None
    reference_date: date | None = None
    raw: Any = field(default_factory=dict)


@dataclass(frozen=True)
class _Arb:
    """``ForestSpatialItem`` Protocol 만족 fixture."""

    name: str | None
    category: str | None
    address: str | None
    phone_number: str | None
    homepage_url: str | None
    latitude: float | None
    longitude: float | None
    region_code: str | None
    region_name: str | None
    raw: Any = field(default_factory=dict)


@dataclass(frozen=True)
class _Trail:
    """``ForestTrailItem`` Protocol 만족 fixture."""

    name: str | None
    source_id: str | None
    source_file: str | None
    layer_name: str | None
    geometry_type: str | None
    geometry: dict[str, Any] | None
    bbox: tuple[float, float, float, float] | None
    raw: Any = field(default_factory=dict)


_FOREST_1 = _Forest(
    rcrfrst_nm="유명산자연휴양림",
    ctprvn_nm="경기도",
    rcrfrst_type="국유림",
    rdnmadr="경기도 가평군 설악면 유명산길 79-53",
    telephone_number="031-589-5487",
    homepage_url="https://www.foresttrip.go.kr",
    latitude=37.6042,
    longitude=127.4831,
    instt_code="1400000",
)

_FOREST_NO_CODE = _Forest(
    rcrfrst_nm="대관령자연휴양림",
    ctprvn_nm="강원특별자치도",
    rcrfrst_type="국유림",
    rdnmadr="강원특별자치도 강릉시 성산면 대관령옛길 999",
    telephone_number=None,
    homepage_url=None,
    latitude=None,
    longitude=None,
    instt_code=None,
)

_ARB_1 = _Arb(
    name="국립세종수목원",
    category="국립수목원",
    address="세종특별자치시 수목원로 136",
    phone_number="044-251-0001",
    homepage_url="https://www.sjna.or.kr",
    latitude=36.4978,
    longitude=127.2895,
    region_code="36110",
    region_name="세종특별자치시",
)


_TRAIL_LINE = _Trail(
    name="북악산 부암동구간",
    source_id="mountain/111100101.zip/PMNTN.shp:PMNTN_SN:26719",
    source_file="mountain/111100101.zip/PMNTN.shp",
    layer_name="PMNTN",
    geometry_type="LineString",
    geometry={
        "type": "LineString",
        "coordinates": [[126.9700, 37.5900], [126.9800, 37.5950]],
    },
    bbox=(126.9700, 37.5900, 126.9800, 37.5950),
    raw={"MNTN_NM": "북악산", "PMNTN_NM": "부암동구간", "PMNTN_SN": "26719"},
)

_TRAIL_MULTI = _Trail(
    name="지리산둘레길 1구간",
    source_id="dulle/1.shp:Name:1",
    source_file="dulle/1.shp",
    layer_name="dulle",
    geometry_type="MultiLineString",
    geometry={
        "type": "MultiLineString",
        "coordinates": [
            [[127.7000, 35.3000], [127.7100, 35.3050]],
            [[127.7200, 35.3100], [127.7300, 35.3150]],
        ],
    },
    bbox=(127.7000, 35.3000, 127.7300, 35.3150),
    raw={"Name": "1", "ID": "DULE-1"},
)

_TRAIL_POINT = _Trail(
    name="산 정상 표지",
    source_id="point-1",
    source_file="point.shp",
    layer_name="point",
    geometry_type="Point",
    geometry={"type": "Point", "coordinates": [126.9750, 37.5920]},
    bbox=(126.9750, 37.5920, 126.9750, 37.5920),
)

_TRAIL_POLYGON = _Trail(
    name="산림 구역",
    source_id="polygon-1",
    source_file="polygon.shp",
    layer_name="polygon",
    geometry_type="Polygon",
    geometry={
        "type": "Polygon",
        "coordinates": [
            [
                [126.9700, 37.5900],
                [126.9800, 37.5900],
                [126.9800, 37.6000],
                [126.9700, 37.5900],
            ]
        ],
    },
    bbox=(126.9700, 37.5900, 126.9800, 37.6000),
)

_TRAIL_EMPTY = _Trail(
    name="빈 경로",
    source_id="empty-1",
    source_file="empty.shp",
    layer_name="empty",
    geometry_type="LineString",
    geometry={"type": "LineString", "coordinates": []},
    bbox=None,
)


def _now() -> datetime:
    return datetime(2026, 6, 7, 12, 0, 0, tzinfo=KST)


@pytest.mark.unit
def test_forest_trails_promote_only_lines_and_preserve_lineage() -> None:
    duplicate = replace(_TRAIL_LINE, name="중복 입력은 첫 행 승리")
    bundles = forest_trails_to_bundles(
        [_TRAIL_LINE, duplicate, _TRAIL_MULTI, _TRAIL_POINT, _TRAIL_POLYGON, _TRAIL_EMPTY],
        dataset_key=DATASET_KEY_MOUNTAIN_TRAILS,
        fetched_at=_now(),
    )

    assert len(bundles) == 2
    first, second = bundles
    assert first.feature.kind == FeatureKind.ROUTE
    assert first.feature.category == FOREST_ROUTE_CATEGORY
    assert first.feature.marker_color == FOREST_ROUTE_MARKER_COLOR
    assert first.feature.geom is not None
    assert first.feature.geom.startswith("LINESTRING")
    assert first.feature.name == "북악산 부암동구간"
    assert first.feature.detail is not None
    assert first.feature.detail.route_type == "hiking_trail"  # type: ignore[union-attr]
    assert first.source_record.source_entity_type == "mountain_trail_segment"
    assert first.source_record.raw_data["_kortravelmap_spatial"]["geometry_type"] == (
        "LineString"
    )
    assert second.feature.geom is not None
    assert second.feature.geom.startswith("MULTILINESTRING")
    assert second.feature.detail is not None
    assert second.feature.detail.route_type == "hiking_trail"  # type: ignore[union-attr]


@pytest.mark.unit
def test_forest_dulle_route_type_and_deterministic_fallback_key() -> None:
    no_source_id = replace(_TRAIL_MULTI, source_id=None)
    a = forest_trails_to_bundles(
        [no_source_id], dataset_key=DATASET_KEY_DULLE_TRAILS, fetched_at=_now()
    )[0]
    b = forest_trails_to_bundles(
        [no_source_id], dataset_key=DATASET_KEY_DULLE_TRAILS, fetched_at=_now()
    )[0]

    assert a.source_record.source_entity_type == "dulle_trail_segment"
    assert a.source_record.source_entity_id == b.source_record.source_entity_id
    assert a.feature.feature_id == b.feature.feature_id
    assert a.feature.detail is not None
    assert a.feature.detail.route_type == "trekking"  # type: ignore[union-attr]


@pytest.mark.unit
def test_forest_route_reverse_geocoder_and_dataset_guard() -> None:
    async def _fake_rg(coord: Coordinate) -> Address | None:
        return Address(bjd_code="1111010100", sigungu_code="11110", sido_code="11")

    bundle = forest_trails_to_bundles(
        [_TRAIL_LINE],
        dataset_key=DATASET_KEY_MOUNTAIN_TRAILS,
        fetched_at=_now(),
        reverse_geocoder=_fake_rg,
    )[0]
    assert bundle.feature.address.bjd_code == "1111010100"
    assert bundle.feature.feature_id.startswith("f_global_r_")


@pytest.mark.unit
def test_forest_route_identity_ignores_reverse_geocoder_bjd() -> None:
    async def _rg_one(coord: Coordinate) -> Address | None:
        return Address(bjd_code="1111010100", sigungu_code="11110", sido_code="11")

    async def _rg_two(coord: Coordinate) -> Address | None:
        return Address(bjd_code="1111010200", sigungu_code="11110", sido_code="11")

    first = forest_trails_to_bundles(
        [_TRAIL_LINE],
        dataset_key=DATASET_KEY_MOUNTAIN_TRAILS,
        fetched_at=_now(),
        reverse_geocoder=_rg_one,
    )[0]
    second = forest_trails_to_bundles(
        [_TRAIL_LINE],
        dataset_key=DATASET_KEY_MOUNTAIN_TRAILS,
        fetched_at=_now(),
        reverse_geocoder=_rg_two,
    )[0]
    assert first.feature.feature_id == second.feature.feature_id
    assert first.feature.address.bjd_code != second.feature.address.bjd_code

    with pytest.raises(KeyError, match="route dataset_key"):
        forest_trails_to_bundles(
            [_TRAIL_LINE], dataset_key="krforest_unknown", fetched_at=_now()
        )


@pytest.mark.unit
def test_recreation_forest_bundle_per_item_and_order() -> None:
    bundles = recreation_forests_to_bundles([_FOREST_1, _FOREST_NO_CODE], fetched_at=_now())
    assert len(bundles) == 2
    # 제공기관코드가 있어도 자연키는 휴양림명::시도명이다(prod 저장 키와 같은 규칙).
    assert bundles[0].feature.provider_natural_key == "유명산자연휴양림::경기도"


@pytest.mark.unit
def test_recreation_forest_feature_fields() -> None:
    bundle = recreation_forests_to_bundles([_FOREST_1], fetched_at=_now())[0]
    feature = bundle.feature
    assert feature.kind == FeatureKind.PLACE
    assert feature.name == "유명산자연휴양림"
    assert feature.category == RECREATION_FOREST_CATEGORY  # 03030000
    assert feature.marker_color == KRFOREST_MARKER_COLOR
    assert feature.marker_icon  # 비어있지 않음(min_length=1)
    assert feature.coord is not None
    assert float(feature.coord.lat) == pytest.approx(37.6042)
    assert float(feature.coord.lon) == pytest.approx(127.4831)
    detail = feature.detail
    assert detail is not None
    assert detail.place_kind == "recreation_forest"  # type: ignore[union-attr]
    assert detail.phones == ["031-589-5487"]  # type: ignore[union-attr]
    assert (  # forest_type가 facility_info에 보존
        detail.facility_info["forest_type"] == "국유림"  # type: ignore[union-attr]
    )
    assert feature.feature_id.startswith("f_global_p_")


@pytest.mark.unit
def test_recreation_forest_derived_key_when_no_institution_code() -> None:
    bundle = recreation_forests_to_bundles([_FOREST_NO_CODE], fetched_at=_now())[0]
    # 제공기관코드 없음 → 같은 name::sido 키.
    assert bundle.feature.provider_natural_key == "대관령자연휴양림::강원특별자치도"
    assert bundle.feature.coord is None
    assert bundle.feature.feature_id.startswith("f_global_p_")


@pytest.mark.unit
def test_arboretum_feature_fields_and_category() -> None:
    bundle = arboretums_to_bundles([_ARB_1], fetched_at=_now())[0]
    feature = bundle.feature
    assert feature.kind == FeatureKind.PLACE
    assert feature.name == "국립세종수목원"
    assert feature.category == ARBORETUM_CATEGORY  # 01030000
    detail = feature.detail
    assert detail is not None
    assert detail.place_kind == "arboretum"  # type: ignore[union-attr]
    # 안정키 없음 → name::region_code 파생.
    assert bundle.source_record.source_entity_id == "국립세종수목원::36110"
    assert bundle.source_record.dataset_key == DATASET_KEY_ARBORETUMS


@pytest.mark.unit
def test_source_record_provider_and_dataset() -> None:
    source = recreation_forests_to_bundles([_FOREST_1], fetched_at=_now())[0].source_record
    assert source.provider == "python-krforest-api"
    assert source.dataset_key == DATASET_KEY_RECREATION_FORESTS
    assert source.source_entity_type == "recreation_forest"
    # raw_data 키 이름은 종전(krforest) 그대로 — 제공기관코드는 값으로만 남는다.
    assert source.raw_data["institution_code"] == "1400000"
    assert source.raw_data["name"] == "유명산자연휴양림"
    assert source.raw_data["sido_name"] == "경기도"
    assert source.raw_data["phone_number"] == "031-589-5487"
    assert source.raw_data["latitude"] == "37.6042"


@pytest.mark.unit
def test_source_link_primary() -> None:
    link = recreation_forests_to_bundles([_FOREST_1], fetched_at=_now())[0].source_link
    assert link.source_role == SourceRole.PRIMARY
    assert link.match_method == "natural_key"
    assert link.confidence == 100


@pytest.mark.unit
def test_bundle_fk_consistency_and_determinism() -> None:
    a = recreation_forests_to_bundles([_FOREST_1], fetched_at=_now())[0]
    b = recreation_forests_to_bundles([_FOREST_1], fetched_at=_now())[0]
    assert a.feature.feature_id == a.source_link.feature_id
    assert a.source_record.source_record_key == a.source_link.source_record_key
    assert a.feature.feature_id == b.feature.feature_id
    assert a.source_record.source_record_key == b.source_record.source_record_key


@pytest.mark.unit
def test_naive_fetched_at_rejected() -> None:
    with pytest.raises(ValueError, match="aware"):
        recreation_forests_to_bundles([_FOREST_1], fetched_at=datetime(2026, 6, 7, 12, 0, 0))


@pytest.mark.unit
def test_reverse_geocoder_fills_bjd_code() -> None:
    async def _fake_rg(coord: Coordinate) -> Address | None:
        return Address(bjd_code="4151025000", sigungu_code="41510", sido_code="41")

    bundle = recreation_forests_to_bundles(
        [_FOREST_1], fetched_at=_now(), reverse_geocoder=_fake_rg
    )[0]
    assert bundle.feature.address.bjd_code == "4151025000"
    assert bundle.feature.feature_id.startswith("f_4151025000_p_")


# -- T-VN-H30C: AdminEvidence 무장 -----------------------------------------
#
# krforest가 MOIS와 다른 지점: `_resolve_address`의 reverse 호출 조건에 payload 코드가
# **없다**. 따라서 obs(좌표 reverse)와 claim(payload region_code)이 동시에 성립해
# `grade == "dual"`이 실제로 나오고 staleness 축이 발화한다.
#
# prod 실측(2026-08-03): arboretum 205건 전량이 8자리 숫자 = `emd`.


def _rg(bjd: str | None):
    """지정한 bjd_code를 돌려주는 reverse geocoder."""

    async def _fake(coord: Coordinate) -> Address | None:
        if bjd is None:
            return None
        return Address(bjd_code=bjd, sigungu_code=bjd[:5], sido_code=bjd[:2])

    return _fake


@pytest.mark.unit
def test_arboretum_admin_evidence_is_dual_and_detects_staleness() -> None:
    """payload 코드와 reverse 결과가 어긋나면 dual + staleness warning이 나온다."""
    from kortravelmap.dagster.validation import validate_feature_bundle_address

    item = replace(_ARB_1, region_code="36110340")  # 8자리 = emd
    bundle = arboretums_to_bundles([item], fetched_at=_now(), reverse_geocoder=_rg("3611010900"))[0]

    evidence = bundle.admin_evidence
    assert evidence is not None
    assert evidence.grade == "dual", "krforest는 MOIS와 달리 dual이 성립해야 한다"
    assert evidence.claim_kind == "emd"
    assert evidence.claim_code == "36110340"
    assert evidence.obs_code == "3611010900"

    codes = validate_feature_bundle_address(bundle).issue_codes
    assert any(code.startswith("admin_code_stale_") for code in codes), (
        f"staleness warning이 나오지 않았다: {codes}"
    )


@pytest.mark.unit
def test_arboretum_admin_evidence_no_issue_when_codes_agree() -> None:
    """같은 행정구역이면 warning을 만들지 않는다 — 오탐 방지."""
    from kortravelmap.dagster.validation import validate_feature_bundle_address

    item = replace(_ARB_1, region_code="36110340")
    bundle = arboretums_to_bundles([item], fetched_at=_now(), reverse_geocoder=_rg("3611034000"))[0]

    assert bundle.admin_evidence is not None
    assert bundle.admin_evidence.grade == "dual"
    codes = validate_feature_bundle_address(bundle).issue_codes
    assert not [code for code in codes if code.startswith("admin_code_stale_")]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("region_code", "expected_kind"),
    [
        ("4173025000", "bjd"),
        ("36110340", "emd"),
        ("36110", "sigungu"),
        ("36", "sido"),
    ],
)
def test_arboretum_claim_kind_dispatch_by_length(region_code: str, expected_kind: str) -> None:
    """길이 → claim_kind 디스패치. 어긋나면 DTO validator가 ValueError를 던진다."""
    item = replace(_ARB_1, region_code=region_code)
    bundle = arboretums_to_bundles([item], fetched_at=_now())[0]

    evidence = bundle.admin_evidence
    assert evidence is not None
    assert evidence.claim_code == region_code
    assert evidence.claim_kind == expected_kind


@pytest.mark.unit
@pytest.mark.parametrize(
    "region_code",
    [
        "4173025000.0",  # DBF 수치 필드가 float로 읽힌 경우
        "36-110",
        "세종",
        "",
        "   ",
        "1",  # 1자리
        "361",  # 3자리
        "3611",  # 4자리
        "361103",  # 6자리
        "3611034",  # 7자리
        "361103400",  # 9자리
        "36110340000",  # 11자리
    ],
)
def test_arboretum_rejects_unsupported_region_code_without_raising(
    region_code: str,
) -> None:
    """지원하지 않는 형태는 조용히 claim 없음으로 떨어진다 — asset이 죽으면 안 된다.

    원천 `python-krforest-api`는 region_code에 길이·숫자 검증을 전혀 하지 않는다
    (`parser.py`의 `str(value).strip()`). `AdminEvidence` validator는 그런 값에
    ValueError를 던지므로, provider에서 거르지 않으면 **적재 전체가 중단된다**.
    """
    item = replace(_ARB_1, region_code=region_code)
    bundle = arboretums_to_bundles([item], fetched_at=_now())[0]

    evidence = bundle.admin_evidence
    assert evidence is not None
    assert evidence.claim_code is None
    assert evidence.claim_kind is None


@pytest.mark.unit
def test_arboretum_obs_axis_is_reverse_only_not_address_resolver() -> None:
    """obs 축은 좌표 reverse 결과만이다 — 정지오코딩 결과가 섞이면 자기 비교가 된다.

    `address_resolver`는 provider **주소 문자열**을 정지오코딩한 것이라 claim_text와
    출처가 같다. 그걸 obs로 쓰면 "payload가 payload와 다른가"를 묻게 된다.
    """

    async def _no_reverse(coord: Coordinate) -> Address | None:
        return None

    async def _resolver(address: Address) -> Address | None:
        return Address(bjd_code="3611010900", sigungu_code="36110", sido_code="36")

    item = replace(_ARB_1, region_code="36110340")
    bundle = arboretums_to_bundles(
        [item],
        fetched_at=_now(),
        reverse_geocoder=_no_reverse,
        address_resolver=_resolver,
    )[0]

    # address 자체는 resolver 결과로 채워진다.
    assert bundle.feature.address.bjd_code == "3611010900"
    # 그러나 obs 축은 비어 있어야 한다.
    evidence = bundle.admin_evidence
    assert evidence is not None
    assert evidence.obs_code is None
    assert evidence.grade == "claim_only"


@pytest.mark.unit
def test_recreation_forest_never_has_claim_axis() -> None:
    """휴양림 payload에는 행정코드 필드가 없다 — 누가 나중에 발명하지 못하게 고정."""
    bundle = recreation_forests_to_bundles(
        [_FOREST_1], fetched_at=_now(), reverse_geocoder=_rg("4151025000")
    )[0]
    evidence = bundle.admin_evidence
    assert evidence is None or evidence.claim_code is None


@pytest.mark.unit
def test_arming_does_not_add_findings_for_records_without_claim() -> None:
    """무장 부수효과 중립성 — claim이 없는 레코드의 issue 집합이 늘지 않는다.

    MOIS 무장은 `reverse_geocode_not_attempted`를 새로 터뜨렸다. krforest는 prod asset이
    geocoder를 항상 주입하므로 그 위험이 없다는 것을 고정한다.
    """
    from kortravelmap.dagster.validation import validate_feature_bundle_address

    item = replace(_ARB_1, region_code=None)
    bundle = arboretums_to_bundles([item], fetched_at=_now(), reverse_geocoder=_rg("3611010900"))[0]

    codes = set(validate_feature_bundle_address(bundle).issue_codes)
    assert "reverse_geocode_not_attempted" not in codes
    assert not [code for code in codes if code.startswith("admin_code_stale_")]
    assert bundle.admin_evidence is not None
    assert bundle.admin_evidence.grade == "obs_only"


@pytest.mark.unit
def test_recreation_forest_visitor_info_keeps_fee_and_facilities() -> None:
    """입장료·주요시설·수용인원·숙박을 버리지 않는다(ADR-126)."""
    item = replace(
        _FOREST_1,
        admfee="어른 1,000원<br>청소년 600원",
        main_fclty_nm="숲속의집, 산책로",
        aceptnc_co=2000,
        stayng_posbl_yn="Y",
        reference_date=date(2026, 5, 31),
    )
    bundle = recreation_forests_to_bundles([item], fetched_at=_now())[0]
    info = bundle.feature.detail.facility_info["visitor_info"]  # type: ignore[union-attr]
    assert info == {
        "source": "krforest_recreation_forest",
        "attribution": "공공데이터포털 전국휴양림표준데이터",
        "reference_date": "2026-05-31",
        "fee_text": "어른 1,000원\n청소년 600원",
        "facilities": "숲속의집, 산책로",
        "capacity": "2000",
        "accommodation_available": True,
    }
    # raw_data에는 종전 krforest 키 이름으로 원문이 남는다.
    raw = bundle.source_record.raw_data
    assert raw["entrance_fee"] == "어른 1,000원<br>청소년 600원"
    assert raw["main_facilities"] == "숲속의집, 산책로"
    assert raw["capacity"] == "2000"
    assert raw["accommodation_available"] == "Y"
    assert raw["reference_date"] == "2026-05-31"


@pytest.mark.unit
def test_recreation_forest_feature_id_inputs_match_the_stored_rule() -> None:
    """원천을 공개 파일로 바꿔도 ``feature_id`` 입력 규칙은 그대로다(시도가 이미 지금 이름이면).

    prod 저장분(2026-12-02 읽기 전용 확인, 183개)은 provider ``python-krforest-api``·dataset
    ``krforest_recreation_forests``·자연키 ``휴양림명::시도명``으로 만들어졌다. 옛 시도 이름·운영
    상태 표기 행만 키가 바뀐다(아래 시험).
    """
    from kortravelmap.core.ids import make_feature_id

    bundle = recreation_forests_to_bundles(
        [_FOREST_1], fetched_at=_now(), reverse_geocoder=_rg("4182031000")
    )[0]
    assert bundle.feature.provider_natural_key == "유명산자연휴양림::경기도"
    assert bundle.feature.feature_id == make_feature_id(
        bjd_code="4182031000",
        kind=FeatureKind.PLACE.value,
        category=RECREATION_FOREST_CATEGORY,
        source_type="python-krforest-api:krforest_recreation_forests",
        source_natural_key="유명산자연휴양림::경기도",
    )
    assert bundle.source_record.provider == "python-krforest-api"


@pytest.mark.unit
def test_recreation_forests_sharing_a_provider_code_stay_separate() -> None:
    """제공기관코드는 휴양림 여러 곳이 공유한다(2026-12-02 실측 고유 120개/186행).

    그 코드를 키로 쓰면 서로 다른 휴양림이 한 feature로 합쳐진다 — 키는 이름·시도다.
    """
    other = replace(
        _FOREST_1, rcrfrst_nm="중미산자연휴양림", rdnmadr="경기도 양평군 옥천면 중미산로 1152"
    )
    first, second = recreation_forests_to_bundles([_FOREST_1, other], fetched_at=_now())
    assert first.source_record.raw_data["institution_code"] == "1400000"
    assert second.source_record.raw_data["institution_code"] == "1400000"
    assert first.feature.feature_id != second.feature.feature_id
    assert second.feature.provider_natural_key == "중미산자연휴양림::경기도"


@pytest.mark.unit
def test_recreation_forest_without_visitor_fields_has_no_visitor_info() -> None:
    bundle = recreation_forests_to_bundles([_FOREST_1], fetched_at=_now())[0]
    assert "visitor_info" not in bundle.feature.detail.facility_info  # type: ignore[union-attr]


# -- 2026-12-02 리뷰 결정: 시도 정본화·도청 재등록·같은 키·운영 상태·무료 표기 ---------------

_FILE_ROWS: list[dict[str, str]] = json.loads(
    (Path(__file__).parent / "fixtures" / "krforest_recreation_forests_20261202.json").read_text(
        encoding="utf-8"
    )
)["rows"]


def _file_forest(row: dict[str, str]) -> _Forest:
    """공개 파일 원문 행 → Protocol 행(datagokr ``PublicRecreationForest``와 같은 해석)."""

    def text(key: str) -> str | None:
        return row[key].strip() or None

    capacity = row["ACEPTNC_CO"].strip()
    reference = row["REFERENCE_DATE"].strip()
    return _Forest(
        rcrfrst_nm=text("RCRFRST_NM"),
        ctprvn_nm=text("CTPRVN_NM"),
        rcrfrst_type=text("RCRFRST_TYPE"),
        rdnmadr=text("RDNMADR"),
        telephone_number=text("TELEPHONE_NUMBER"),
        homepage_url=text("HOMEPAGE_URL"),
        latitude=float(row["LATITUDE"]) if row["LATITUDE"].strip() else None,
        longitude=float(row["LONGITUDE"]) if row["LONGITUDE"].strip() else None,
        instt_code=text("INSTT_CODE"),
        aceptnc_co=int(capacity) if capacity.isdigit() else None,
        admfee=text("ADMFEE"),
        stayng_posbl_yn=text("STAYNG_POSBL_YN"),
        main_fclty_nm=text("MAIN_FCLTY_NM"),
        reference_date=date.fromisoformat(reference) if reference else None,
        raw=dict(row),
    )


_FILE_ITEMS = [_file_forest(row) for row in _FILE_ROWS]


def _file_row(name: str, *, instt: str | None = None) -> _Forest:
    return next(
        item
        for item in _FILE_ITEMS
        if item.rcrfrst_nm == name and (instt is None or item.instt_code == instt)
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("name", "sido", "key"),
    [
        ("청태산휴양림", "강원도", "청태산휴양림::강원특별자치도"),
        ("횡성자연휴양림", "강원특별자치도", "횡성자연휴양림::강원특별자치도"),
        ("기찬자연휴양림", "전라남도", "기찬자연휴양림::전남광주통합특별시"),
        ("어떤휴양림", "광주광역시", "어떤휴양림::전남광주통합특별시"),
        ("어떤휴양림", "전라북도", "어떤휴양림::전북특별자치도"),
        ("간월자연휴양림(임시 미운영)", "울산광역시", "간월자연휴양림::울산광역시"),
        ("계명산자연휴양림(휴장)", "경상북도", "계명산자연휴양림::경상북도"),
        ("남해편백자연휴양림(남해)", "경상남도", "남해편백자연휴양림(남해)::경상남도"),
    ],
)
def test_recreation_forest_key_uses_current_sido_and_drops_status(
    name: str, sido: str, key: str
) -> None:
    """옛·새 시도 이름이 섞여 와도 키는 지금의 공식 이름, 운영 상태 표기는 키에서 뺀다.

    지역 괄호(``(남해)``)는 상태가 아니라 이름의 일부다.
    """
    assert recreation_forest_natural_key(name, sido) == key


@pytest.mark.unit
def test_recreation_forest_old_sido_rows_rekey_and_baekunsan_merges() -> None:
    """실측 행: 옛 시도 이름 행은 새 이름 키가 되고, 백운산은 두 시도 표기가 한 feature다."""
    bundles = recreation_forests_to_bundles(_FILE_ITEMS, fetched_at=_now())
    keys = [bundle.feature.provider_natural_key for bundle in bundles]
    for old_sido_key in (
        "청태산휴양림::강원특별자치도",
        "숲체원::강원특별자치도",
        "주천강자연휴양림::강원특별자치도",
        "횡성자연휴양림::강원특별자치도",
        "기찬자연휴양림::전남광주통합특별시",
        "유치자연휴양림::전남광주통합특별시",
    ):
        assert old_sido_key in keys
    assert not [key for key in keys if key.endswith(("::강원도", "::전라남도", "::광주광역시"))]
    assert keys.count("백운산자연휴양림::전남광주통합특별시") == 1
    baekunsan_key = "백운산자연휴양림::전남광주통합특별시"
    baekunsan = next(b for b in bundles if b.feature.provider_natural_key == baekunsan_key)
    # 기준일이 늦은 행(2026-07-29, 5800000)이 남는다.
    assert baekunsan.source_record.raw_data["institution_code"] == "5800000"


_EXPECTED_PROVINCE_REFILES = {
    "남해편백자연휴양림(남해)",
    "갈모봉자연휴양림(고성)",
    "산삼휴양밸리(대봉캠핑랜드)",
    "항노화자연휴양림(항노화힐링랜드)",
    "산삼자연휴양림(함양)",
    "대봉산자연휴양림(함양)",
    "한방자연휴양림(산청)",
    "하동편백자연휴양림",
    "구재봉자연휴양림(하동)",
    "화왕산자연휴양림(창녕)",
    "자굴산자연휴양림(의령)",
    "대운산자연휴양림(양산)",
    "거제자연휴양림(거제)",
    "사천케이블카자연휴양림(사천)",
    "월아산자연휴양림(진주)",
}


@pytest.mark.unit
def test_province_refiles_within_50m_with_the_same_name_are_dropped() -> None:
    """경상남도 도청(6480000) 재등록 25행 중 시군 행과 50 m 안·같은 시설 이름인 15행을 뺀다.

    이름 비교는 괄호를 뗀 이름과 괄호 안 이름을 별칭으로 보고 한쪽이 다른 쪽을 품어도 같다고 본다
    (``갈모봉자연휴양림(고성)`` ~ ``고성갈모봉 자연휴양림``, ``산삼휴양밸리(대봉캠핑랜드)`` ~
    ``대봉캠핑랜드``). 이름은 같아도 50 m 밖(오도산 431 m·용추 866 m·도래재 145 m)이거나
    시군 행이 없는 도청 행은 남는다.
    """
    selection = select_recreation_forest_rows(_FILE_ITEMS)

    assert set(selection.province_refiles) == _EXPECTED_PROVINCE_REFILES
    assert selection.as_metadata()["recreation_forest_province_refiles_dropped"] == 15
    kept_refiles = {
        item.rcrfrst_nm
        for item, _key in selection.rows
        if item.instt_code == RECREATION_FOREST_PROVINCE_REFILER_CODE
    }
    assert kept_refiles == {
        "중산자연휴양림(산청)",
        "덕원자연휴양림(하동)",
        "원동자연휴양림(양산)",
        "지리산자연휴양림(함양)",
        "용지봉자연휴양림(김해)",
        "백두대간자연휴양림(거창산림레포츠파크)",
        "오도산자연휴양림(합천)",
        "금원산자연휴양림(거창)",
        "용추자연휴양림(함양)",
        "도래재자연휴양림(밀양)",
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    ("key", "winner_instt", "loser_instt"),
    [
        # 실측 4쌍 — 기준일이 늦은 행이 남는다.
        ("거제자연휴양림::경상남도", "5370000", "B552833"),
        ("백운산자연휴양림::전남광주통합특별시", "5800000", "4840000"),
        ("송정자연휴양림::경상북도", "5220000", "5220053"),
        ("데미샘자연휴양림::전북특별자치도", "4731000", "6540000"),
    ],
)
def test_same_key_pairs_keep_the_latest_reference_date(
    key: str, winner_instt: str, loser_instt: str
) -> None:
    for items in (_FILE_ITEMS, list(reversed(_FILE_ITEMS))):
        selection = select_recreation_forest_rows(items)
        members = [item for item, item_key in selection.rows if item_key == key]
        assert [item.instt_code for item in members] == [winner_instt]


@pytest.mark.unit
def test_same_key_tie_ranks_the_province_refiler_last_and_then_canonical_json() -> None:
    """기준일이 같으면 도청 행이 지고, 그다음은 원문 정렬 JSON이 작은 행이다(순서와 무관)."""
    base = replace(_FOREST_1, reference_date=date(2026, 6, 30))
    province = replace(base, instt_code=RECREATION_FOREST_PROVINCE_REFILER_CODE, latitude=None)
    a = replace(base, raw={"V": "a"})
    b = replace(base, raw={"V": "b"})
    for items in ([province, b, a], [a, province, b], [b, a, province]):
        (only,) = select_recreation_forest_rows(items).rows
        assert only[0] is a


@pytest.mark.unit
def test_same_address_facilities_with_different_names_both_stay() -> None:
    """방화동자연휴양림(숲속의집)·방화동가족휴가촌(오토캠핑장)은 주소·좌표가 같아도 다른 시설."""
    keys = {key for _item, key in select_recreation_forest_rows(_FILE_ITEMS).rows}
    assert "방화동자연휴양림::전북특별자치도" in keys
    assert "방화동가족휴가촌::전북특별자치도" in keys


@pytest.mark.unit
def test_operating_status_suffix_moves_out_of_the_name() -> None:
    """``(휴장)``·``(임시 미운영)``은 이름이 아니라 운영 상태 — 운영 중으로 안 보이게 따로 둔다."""
    assert split_recreation_forest_status("간월자연휴양림(임시 미운영)") == (
        "간월자연휴양림",
        "임시 미운영",
    )
    assert split_recreation_forest_status("남해편백자연휴양림(남해)") == (
        "남해편백자연휴양림(남해)",
        None,
    )
    bundles = recreation_forests_to_bundles(
        [_file_row("간월자연휴양림(임시 미운영)"), _file_row("계명산자연휴양림(휴장)")],
        fetched_at=_now(),
    )
    ganwol, gyemyeong = bundles
    assert ganwol.feature.name == "간월자연휴양림"
    assert ganwol.feature.provider_natural_key == "간월자연휴양림::울산광역시"
    assert ganwol.feature.detail.facility_info["operating_status"] == "임시 미운영"  # type: ignore[union-attr]
    assert ganwol.source_record.raw_data["name"] == "간월자연휴양림(임시 미운영)"  # 원문 보존
    assert gyemyeong.feature.detail.facility_info["operating_status"] == "휴장"  # type: ignore[union-attr]
    open_one = recreation_forests_to_bundles([_file_row("계명산자연휴양림")], fetched_at=_now())[0]
    assert "operating_status" not in open_one.feature.detail.facility_info  # type: ignore[union-attr]
    # 충북 계명산(운영 중)과 경북 계명산(휴장)은 다른 휴양림이다.
    assert open_one.feature.provider_natural_key == "계명산자연휴양림::충청북도"
    assert gyemyeong.feature.provider_natural_key == "계명산자연휴양림::경상북도"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw_fee", "shown"),
    [("0", "무료"), ("0원", "무료"), ("없음", "무료"), ("무", "무료"), ("무료", "무료"),
     ("3000원", "3000원"), ("N", "N")],
)
def test_free_entrance_fee_spellings_show_as_one_value(raw_fee: str, shown: str) -> None:
    bundle = recreation_forests_to_bundles(
        [replace(_FOREST_1, admfee=raw_fee)], fetched_at=_now()
    )[0]
    info = bundle.feature.detail.facility_info["visitor_info"]  # type: ignore[union-attr]
    assert info["fee_text"] == shown
    assert bundle.source_record.raw_data["entrance_fee"] == raw_fee  # 원문은 그대로


@pytest.mark.unit
def test_selection_explains_rekeyed_and_dropped_absences_only() -> None:
    """은퇴 가드에 넘기는 설명 — 옛 규칙 키·거른 행의 키는 설명되고, 진짜 사라진 키는 아니다."""
    selection = select_recreation_forest_rows(_FILE_ITEMS)
    present = {key for _item, key in selection.rows}
    for previous in (
        "청태산휴양림::강원도",
        "백운산자연휴양림::전라남도",
        "기찬자연휴양림::전라남도",
        "간월자연휴양림(임시 미운영)::울산광역시",
        "계명산자연휴양림(휴장)::경상북도",
        "남해편백자연휴양림(남해)::경상남도",
        "월아산자연휴양림(진주)::경상남도",
    ):
        assert selection.explains_absent(previous, present), previous
    # 이름이 바뀐 휴양림(지금은 두루웰숲속문화촌)은 이 규칙으로 설명되지 않는다 — 가드가 센다.
    assert not selection.explains_absent("두루웰자연휴양림::강원도", present)
    assert not selection.explains_absent("없는휴양림::경상남도", present)
