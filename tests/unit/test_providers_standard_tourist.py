"""``test_providers_standard_tourist`` — datagokr 관광지 표준데이터 (T-RV-55a)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest

from kortravelmap.dto import Address, Coordinate, FeatureBundle, FeatureKind, SourceRole
from kortravelmap.providers.standard_data import (
    DATASET_KEY_TOURIST_ATTRACTIONS,
    TOURIST_ATTRACTION_CATEGORY,
    TOURIST_MARKER_COLOR,
)
from kortravelmap.providers.standard_data import (
    tourist_attractions_to_bundles as _tourist_async,
)

KST = timezone(timedelta(hours=9))


def tourist_attractions_to_bundles(
    items: Iterable[Any], **kwargs: Any
) -> list[FeatureBundle]:
    return asyncio.run(_tourist_async(items, **kwargs))


@dataclass(frozen=True)
class _Tourist:
    trrsrt_nm: str | None
    trrsrt_se: str | None
    rdnmadr: str | None
    lnmadr: str | None
    latitude: float | None
    longitude: float | None
    phone_number: str | None
    instt_code: str | None
    raw: Any = field(default_factory=dict)
    # 지정 관광지 속성(ADR-132) — 없으면 None.
    ar: float | None = None
    cnvnnc_fclty: str | None = None
    stayng_info: str | None = None
    mvm_amsmt_fclty: str | None = None
    recrt_cltur_fclty: str | None = None
    hospitality_fclty: str | None = None
    sport_fclty: str | None = None
    appn_date: date | None = None
    aceptnc_co: int | None = None
    prkplce_co: int | None = None
    trrsrt_intrcn: str | None = None
    institution_nm: str | None = None
    reference_date: date | None = None


_T1 = _Tourist(
    trrsrt_nm="에버랜드",
    trrsrt_se="테마파크",
    rdnmadr="경기도 용인시 처인구 포곡읍 에버랜드로 199",
    lnmadr=None,
    latitude=37.2940,
    longitude=127.2020,
    phone_number="031-320-5000",
    instt_code="TR-0001",
)


def _now() -> datetime:
    return datetime(2026, 6, 7, 12, 0, 0, tzinfo=KST)


@pytest.mark.unit
def test_tourist_feature_fields() -> None:
    bundle = tourist_attractions_to_bundles([_T1], fetched_at=_now())[0]
    feature = bundle.feature
    assert feature.kind == FeatureKind.PLACE
    assert feature.name == "에버랜드"
    assert feature.category == TOURIST_ATTRACTION_CATEGORY  # 01000000
    assert feature.marker_color == TOURIST_MARKER_COLOR
    assert feature.marker_icon
    assert feature.coord is not None
    detail = feature.detail
    assert detail is not None
    assert detail.place_kind == "tourist_attraction"  # type: ignore[union-attr]
    assert detail.phones == ["031-320-5000"]  # type: ignore[union-attr]
    assert bundle.source_record.dataset_key == DATASET_KEY_TOURIST_ATTRACTIONS


@pytest.mark.unit
def test_tourist_key_ignores_institution_code() -> None:
    # instt_code는 제공 기관 코드다 — 공개 파일 897행에 164개뿐이라 identity가 될 수 없다.
    bundle = tourist_attractions_to_bundles([_T1], fetched_at=_now())[0]
    assert bundle.source_record.source_entity_id == f"{_T1.trrsrt_nm}::{_T1.rdnmadr}"


@pytest.mark.unit
def test_tourist_derived_key_when_no_instt_code() -> None:
    item = _Tourist(
        trrsrt_nm="남이섬",
        trrsrt_se="관광지",
        rdnmadr="강원특별자치도 춘천시 남산면 남이섬길 1",
        lnmadr=None,
        latitude=None,
        longitude=None,
        phone_number=None,
        instt_code=None,
    )
    bundle = tourist_attractions_to_bundles([item], fetched_at=_now())[0]
    expected = "남이섬::강원특별자치도 춘천시 남산면 남이섬길 1"
    assert bundle.source_record.source_entity_id == expected
    assert bundle.feature.coord is None
    assert bundle.feature.feature_id.startswith("f_global_p_")


@pytest.mark.unit
def test_tourist_source_link_primary_and_determinism() -> None:
    a = tourist_attractions_to_bundles([_T1], fetched_at=_now())[0]
    b = tourist_attractions_to_bundles([_T1], fetched_at=_now())[0]
    assert a.source_record.provider == "data.go.kr-standard"
    assert a.source_record.source_entity_type == "tourist_attraction"
    assert a.source_link.source_role == SourceRole.PRIMARY
    assert a.source_link.confidence == 100
    assert a.feature.feature_id == b.feature.feature_id


@pytest.mark.unit
def test_tourist_reverse_geocoder_fills_bjd() -> None:
    async def _rg(coord: Coordinate) -> Address | None:
        return Address(bjd_code="4146025300", sigungu_code="41460", sido_code="41")

    bundle = tourist_attractions_to_bundles([_T1], fetched_at=_now(), reverse_geocoder=_rg)[0]
    assert bundle.feature.address.bjd_code == "4146025300"
    assert bundle.feature.feature_id.startswith("f_4146025300_p_")


# -- 지정 관광지 속성(ADR-132) -------------------------------------------------


_NODEUL = _Tourist(
    trrsrt_nm="노들섬",
    trrsrt_se="관광지",
    rdnmadr="서울특별시 용산구 양녕로 445",
    lnmadr="서울특별시 용산구 이촌동 302-146",
    latitude=37.51766383,
    longitude=126.9580365,
    phone_number="02-749-4500",
    instt_code="3020000",
    ar=25656.6,
    cnvnnc_fclty="화장실+주차장",
    hospitality_fclty="N",
    sport_fclty="해당없음",
    appn_date=date(1995, 1, 1),
    aceptnc_co=1700,
    prkplce_co=30,
    trrsrt_intrcn="서울특별시 한강위에 있는 섬.",
    institution_nm="인터파크노들씨어터",
    reference_date=date(2026, 9, 22),
)


@pytest.mark.unit
def test_tourist_designated_attributes_in_facility_info() -> None:
    bundle = tourist_attractions_to_bundles([_NODEUL], fetched_at=_now())[0]
    detail = bundle.feature.detail
    assert detail is not None
    info = detail.facility_info  # type: ignore[union-attr]
    assert info["trrsrt_intrcn"] == "서울특별시 한강위에 있는 섬."
    assert info["ar"] == 25656.6
    assert info["aceptnc_co"] == 1700
    assert info["prkplce_co"] == 30
    assert info["appn_date"] == "1995-01-01"
    assert info["cnvnnc_fclty"] == "화장실+주차장"
    assert info["institution_nm"] == "인터파크노들씨어터"
    # 자리표시(N·해당없음)는 값이 없는 것으로 본다.
    assert "hospitality_fclty" not in info
    assert "sport_fclty" not in info
    raw = bundle.source_record.raw_data
    assert raw["hospitality_fclty"] == "N"  # 원문은 raw에 그대로
    assert raw["reference_date"] == "2026-09-22"


@pytest.mark.unit
def test_tourist_payload_hash_unchanged_when_new_fields_absent() -> None:
    # 새 키는 값이 없으면 raw에 두지 않는다 — 이 키가 생기기 전 저장된 원본을 replay해도 같은
    # payload hash가 나와야 한다(ReplayPayloadDrift 방지).
    bundle = tourist_attractions_to_bundles([_T1], fetched_at=_now())[0]
    assert set(bundle.source_record.raw_data) == {
        "trrsrt_nm",
        "trrsrt_se",
        "rdnmadr",
        "lnmadr",
        "latitude",
        "longitude",
        "phone_number",
        "instt_code",
    }


@pytest.mark.unit
def test_tourist_zero_quantities_are_unknown() -> None:
    """면적·수용인원·주차면수 0은 "모름"이다(지자체가 빈칸 대신 0을 적는다 — ADR-132 리뷰)."""
    zeros = replace(_NODEUL, ar=0.0, aceptnc_co=0, prkplce_co=0)
    bundle = tourist_attractions_to_bundles([zeros], fetched_at=_now())[0]
    info = bundle.feature.detail.facility_info  # type: ignore[union-attr]
    assert "ar" not in info
    assert "aceptnc_co" not in info
    assert "prkplce_co" not in info
    raw = bundle.source_record.raw_data
    assert (raw["ar"], raw["aceptnc_co"], raw["prkplce_co"]) == (0.0, 0, 0)  # 원문은 raw에 그대로
