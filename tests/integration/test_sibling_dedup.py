"""``test_sibling_dedup`` — MOIS self-sibling 후보 적재 (ADR-016).

같은 사업장이 2슬러그로 중복 적재된 MOIS feature를 ``find_sibling_candidates``로
탐지해 ``ops.dedup_review_queue``에 적재하는지 검증한다 (within-set pairwise).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from kortravelmap.core.dedup import find_sibling_candidates
from kortravelmap.dto.address import Address
from kortravelmap.infra.dedup_repo import enqueue_dedup_candidates
from kortravelmap.infra.feature_repo import get_feature_row
from kortravelmap.mois import load_mois_license_features_bulk

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))
_FETCHED = datetime(2026, 6, 1, 12, 0, tzinfo=_KST)


@dataclass(frozen=True)
class _Record:
    service_slug: str
    mng_no: str | None = "MNG-0001"
    is_open: bool | None = True
    place_name: str | None = "행복식당"
    category: str | None = None
    title: str | None = None
    opn_authority_code: str | None = "3000000"
    status_code: str | None = "01"
    status_name: str | None = "영업/정상"
    detail_status_code: str | None = None
    detail_status_name: str | None = None
    license_date: date | None = None
    telno: str | None = None
    road_address: str | None = None
    lot_address: str | None = None
    road_zip: str | None = None
    lot_zip: str | None = None
    legal_dong_code: str | None = "1111010100"
    road_name_code: str | None = None
    building_management_number: str | None = None
    lon: float | None = 127.0
    lat: float | None = 37.5
    source_x: float | None = None
    source_y: float | None = None
    business_type_name: str | None = None
    subtype_name: str | None = None
    multi_use_business_place_yn: str | None = None
    sanitation_business_status_name: str | None = None
    facility_total_scale: str | None = None
    water_supply_facility_type_name: str | None = None
    culture_sports_business_type_name: str | None = None
    sales_method_name: str | None = None
    designation_date: date | None = None
    building_usage_name: str | None = None
    ground_floor_count: int | None = None
    underground_floor_count: int | None = None
    total_floor_count: int | None = None
    facility_area: float | None = None
    total_area: float | None = None
    sickbed_count: int | None = None
    bed_count: int | None = None
    healthcare_worker_count: int | None = None
    hospital_room_count: int | None = None
    medical_institution_type_name: str | None = None
    medical_subject_names: str | None = None


async def test_sibling_candidates_enqueued(migrated_session: AsyncSession) -> None:
    # 공유 DB에 먼저 커밋된 행만 제외한다. 이름이나 상태로 좁히면 잘못 추가된 행을 놓친다.
    existing_features = (
        await migrated_session.scalars(text("SELECT feature_id FROM feature.features"))
    ).all()
    existing_reviews = (
        await migrated_session.scalars(text("SELECT review_id FROM ops.dedup_review_queue"))
    ).all()

    # 같은 사업장(이름/좌표 동일)이 두 식음 슬러그로 등록 → sibling.
    await load_mois_license_features_bulk(
        migrated_session,
        [
            _Record(service_slug="general_restaurants", mng_no="biz-1"),
            _Record(service_slug="tourist_restaurants", mng_no="biz-1"),
        ],
        fetched_at=_FETCHED,
    )
    await migrated_session.flush()

    # 적재된 feature를 DedupInput으로 재구성(Feature가 Protocol 만족하나 여기선
    # 경량 stub로 row에서 뽑음).
    rows = (
        await migrated_session.execute(
            text(
                # T-VN-39 재키(alembic 309): `feature_id`는 uuid라 driver가
                # `uuid.UUID` 객체를 준다. 아래 `_Feat.feature_id`는 `str` 계약이고
                # 그대로 흘리면 그 계약이 조용히 깨지므로 읽는 자리에서 text로
                # 고정한다 — 값의 축은 그대로 정본 키다.
                "SELECT CAST(feature_id AS text) AS feature_id, name, category, "
                "x_extension.ST_X(coord) lon, x_extension.ST_Y(coord) lat, "
                "lifecycle_state, publication_state, quality_state "
                "FROM feature.features WHERE feature_id <> ALL(CAST(:existing AS uuid[]))"
            ),
            {"existing": existing_features},
        )
    ).all()
    assert len(rows) == 2
    for row in rows:
        assert (row.lifecycle_state, row.publication_state, row.quality_state) == (
            "active", "published", "valid"
        )

    from decimal import Decimal

    from kortravelmap.dto.coordinate import Coordinate

    @dataclass(frozen=True)
    class _Feat:
        feature_id: str
        name: str
        coord: Coordinate | None
        category: str
        kind: str = "place"
        detail: object = None
        address: Address = field(default_factory=Address)

    feats = [
        _Feat(
            r.feature_id,
            r.name,
            Coordinate(lon=Decimal(str(r.lon)), lat=Decimal(str(r.lat))),
            r.category,
        )
        for r in rows
    ]
    candidates = find_sibling_candidates(feats)
    assert len(candidates) == 1

    queue = await enqueue_dedup_candidates(migrated_session, candidates)
    await migrated_session.flush()
    assert queue.inserted == 1

    # 새 대기 항목 하나가 바로 위 두 장소를 참조해야 한다.
    review = (
        await migrated_session.execute(
            text(
                "SELECT status, CAST(feature_id_a AS text) AS a, CAST(feature_id_b AS text) AS b "
                "FROM ops.dedup_review_queue WHERE review_id <> ALL(CAST(:existing AS uuid[]))"
            ),
            {"existing": existing_reviews},
        )
    ).one()
    assert review.status == "pending"
    assert {review.a, review.b} == {row.feature_id for row in rows}
    assert await get_feature_row(migrated_session, candidates[0].feature_id_a) is not None
    assert await get_feature_row(migrated_session, candidates[0].feature_id_b) is not None
