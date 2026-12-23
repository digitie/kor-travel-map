"""같은 원본의 기존 행 보정(#1459 §4·§6).

좌표 결측 backfill, 잘못 찾은 좌표 걷기, concierge 해수욕장 재투영을 본다.

원본(payload)이 같으면 ``became_current``가 거짓이라 적재가 Feature 본문을 다시 쓰지 않는다. 그래서
정지오코딩 fallback 이전에 좌표 없이 적재된 주차장·국가유산 행, 그리고 근거 없는 해수욕장
제안으로 적재된 concierge 행은 원천이 바뀌기 전까지 고쳐지지 않았다. 이 파일은 재적재 한 번이 그것을
고치고, 두 번째 재적재는 아무것도 바꾸지 않는다는 것을 실제 PostGIS에서 본다.

(종전 대표 행은 표준데이터 축제였다 — 2026-11-10 축제 원천이 TourAPI로 바뀌며 그 dataset은
퇴역했고, TourAPI 축제는 원천 좌표를 늘 준다. 같은 backfill scope의 주차장으로 옮겼다.)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.dto import Address, Coordinate
from kortravelmap.infra import feature_identity, feature_repo
from kortravelmap.providers.kor_travel_concierge import (
    DATASET_KEY_YOUTUBE_PLACE_CANDIDATES,
    KOR_TRAVEL_CONCIERGE_PROVIDER_NAME,
    KOR_TRAVEL_CONCIERGE_YOUTUBE_CATEGORY_FALLBACK,
    kor_travel_concierge_items_to_bundles,
)
from kortravelmap.providers.krheritage import heritage_items_to_bundles
from kortravelmap.providers.standard_data import parking_lots_to_bundles

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from kortravelmap.dto import FeatureBundle

pytestmark = pytest.mark.integration

_FETCHED = datetime(2026, 11, 9, tzinfo=UTC)
_POINT = Coordinate(lon=Decimal("128.7170"), lat=Decimal("37.6770"))


async def _geocode(_address: Address) -> Coordinate | None:
    return _POINT


async def _reverse(_coord: Coordinate) -> Address | None:
    return Address(
        legal="강원특별자치도 평창군 대관령면 횡계리",
        bjd_code="5176025021",
        sigungu_code="51760",
        sido_code="51",
        sido_name="강원특별자치도",
        sigungu_name="평창군",
    )


@dataclass(frozen=True)
class _ParkingLot:
    """``PublicParkingLotItem`` Protocol 만족(provider ``PublicParkingLot`` 필드 이름)."""

    prkplce_no: str | None
    prkplce_nm: str | None
    prkplce_se: str | None = "공영"
    rdnmadr: str | None = None
    lnmadr: str | None = None
    prkcmprt: int | None = 30
    parkingchrge_info: str | None = "무료"
    latitude: float | None = None
    longitude: float | None = None
    phone_number: str | None = None
    instt_code: str | None = None
    oper_day: str | None = None
    weekday_oper_open_hhmm: str | None = None
    weekday_oper_colse_hhmm: str | None = None
    sat_oper_oper_open_hhmm: str | None = None
    sat_oper_close_hhmm: str | None = None
    holiday_oper_open_hhmm: str | None = None
    holiday_close_open_hhmm: str | None = None
    raw: Any = None


def _parking_lot() -> _ParkingLot:
    return _ParkingLot(
        prkplce_no="BACKFILL-PARKING-1459",
        prkplce_nm="백필 횡계 공영주차장 1459",
        rdnmadr="강원특별자치도 평창군 대관령면 대관령로 135-9",
        lnmadr="강원특별자치도 평창군 대관령면 횡계리 661",
    )


async def _stored(session: AsyncSession, bundle: FeatureBundle) -> dict[str, Any]:
    identity = await feature_identity.resolve_feature_identity(session, bundle.feature.feature_id)
    assert identity is not None
    row = (
        await session.execute(
            text(
                "SELECT x_extension.ST_X(coord) AS lon, x_extension.ST_Y(coord) AS lat,"
                " sigungu_code, category, row_revision"
                " FROM feature.features WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": identity.feature_id},
        )
    ).mappings().one()
    return dict(row)


async def test_same_payload_reload_backfills_a_geocoded_coordinate_once(
    migrated_session: AsyncSession,
) -> None:
    [unplaced] = await parking_lots_to_bundles([_parking_lot()], fetched_at=_FETCHED)
    assert unplaced.feature.coord is None
    first = await feature_repo.load_bundles(migrated_session, [unplaced])
    assert first.features_inserted == 1
    before = await _stored(migrated_session, unplaced)
    assert before["lon"] is None

    [placed] = await parking_lots_to_bundles(
        [_parking_lot()],
        fetched_at=_FETCHED,
        reverse_geocoder=_reverse,
        address_geocoder=_geocode,
    )
    # 원본은 그대로다 — 같은 source record(payload hash)다.
    assert placed.source_record.raw_payload_hash == unplaced.source_record.raw_payload_hash
    second = await feature_repo.load_bundles(migrated_session, [placed])
    assert second.features_updated == 1
    after = await _stored(migrated_session, placed)
    assert (after["lon"], after["lat"]) == pytest.approx((128.7170, 37.6770))
    assert after["sigungu_code"] == "51760"

    third = await feature_repo.load_bundles(migrated_session, [placed])
    assert third.features_updated == 0
    assert (await _stored(migrated_session, placed))["row_revision"] == after["row_revision"]


def _concierge_item(name: str, category: str) -> dict[str, Any]:
    return {
        "export_id": "ytpc_914590",
        "candidate_id": 914590,
        "operation": "upsert",
        "schema_version": 1,
        "place": {
            "name": name,
            "description": None,
            "gemini_enriched_description": None,
            "category_label": "관광 > 자연명소 > 해수욕장",
            "category_code_suggestion": category,
            "longitude": 127.1260,
            "latitude": 36.4640,
            "address": {
                "official_address": "충청남도 공주시 금성동 53-51",
                "road_address": None,
                "legal_dong_code": None,
                "sido_code": None,
                "sigungu_code": None,
            },
        },
        "youtube": {
            "video_id": "video-1459",
            "video_url": "https://www.youtube.com/watch?v=video-1459",
            "video_title": "공주 여행",
            "source_type": "keyword",
            "source_value": "공주 여행",
            "source_title": "공주 여행",
            "source_search_query": "공주 여행",
            "corrected_search_query": "공주 여행",
            "channel_id": "channel-1459",
            "channel_title": "여행 채널",
            "channel_summary": None,
            "playlist_id": None,
            "playlist_title": None,
            "video_summary": None,
        },
        "evidence": {
            "timestamp_start": "00:01:00",
            "timestamp_end": "00:02:00",
            "transcript_excerpt": "공산성에 왔습니다.",
            "gemini_url_evidence": None,
            "confidence_score": 0.9,
            "providers": {"kakao": {}},
        },
        "source_record": {
            "provider": KOR_TRAVEL_CONCIERGE_PROVIDER_NAME,
            "dataset_key": DATASET_KEY_YOUTUBE_PLACE_CANDIDATES,
            "source_entity_type": "extracted_place_candidate",
            "source_entity_id": "914590",
        },
        "updated_at": "2026-11-08T00:00:00Z",
    }


async def test_same_payload_reload_reprojects_an_unsupported_beach_category(
    migrated_session: AsyncSession,
) -> None:
    item = _concierge_item("공산성", "01050100")
    [bundle] = await kor_travel_concierge_items_to_bundles([item], fetched_at=_FETCHED)
    # 종전 변환(제안을 그대로 받던 때)의 결과를 같은 원본으로 심는다.
    legacy = bundle.model_copy(
        update={"feature": bundle.feature.model_copy(update={"category": "01050100"})}
    )
    await feature_repo.load_bundles(migrated_session, [legacy])
    assert (await _stored(migrated_session, legacy))["category"] == "01050100"

    reload = await feature_repo.load_bundles(migrated_session, [bundle])
    assert reload.features_updated == 1
    assert (
        await _stored(migrated_session, bundle)
    )["category"] == KOR_TRAVEL_CONCIERGE_YOUTUBE_CATEGORY_FALLBACK


def _heritage(location_text: str) -> SimpleNamespace:
    return SimpleNamespace(
        key=SimpleNamespace(
            ccba_kdcd="13", ccba_asno="0009990000000", ccba_ctcd="ZZ", natural_key="13-999-ZZ"
        ),
        name_ko="걷기시험 고분군",
        category="사적",
        region="기타 전국",
        sigungu=None,
        longitude="0.0",
        latitude="0.0",
        location_text=location_text,
        designated_at="19340101",
        owner=None,
        image_url=None,
    )


async def _placed_and_unplaced(location_text: str) -> tuple[FeatureBundle, FeatureBundle]:
    """같은 원본의 (주소로 점을 찍은 변환, 좌표가 없는 지금 변환)."""
    [unplaced] = await heritage_items_to_bundles([_heritage(location_text)], fetched_at=_FETCHED)
    assert unplaced.feature.coord is None
    address = await _reverse(_POINT)
    assert address is not None
    placed = unplaced.model_copy(
        update={
            "feature": unplaced.feature.model_copy(update={"coord": _POINT, "address": address})
        }
    )
    return placed, unplaced


async def _on_map(session: AsyncSession) -> set[str]:
    rows = await feature_repo.features_in_bbox(
        session, min_lon=128.7, min_lat=37.6, max_lon=128.8, max_lat=37.7
    )
    return {str(row["feature_id"]) for row in rows}


async def _found(session: AsyncSession) -> set[str]:
    page = await feature_repo.search_features(
        session, q="걷기시험 고분군", cursor_signing_key=b"k" * 32
    )
    return {str(row.feature_id) for row in page.items}


async def test_same_payload_reload_withdraws_a_north_korea_heritage_point_once(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    placed, unplaced = await _placed_and_unplaced("기타 전국평남 강서군 수산면 운남리 252")
    await feature_repo.load_bundles(session, [placed])
    identity = await feature_identity.resolve_feature_identity(session, placed.feature.feature_id)
    assert identity is not None
    feature_id = str(identity.feature_id)
    assert feature_id in await _on_map(session)
    assert feature_id in await _found(session)

    result = await feature_repo.load_bundles(session, [unplaced])
    assert (result.features_inserted, result.features_updated) == (0, 1)
    after = await _stored(session, placed)
    assert (after["lon"], after["lat"], after["sigungu_code"]) == (None, None, None)
    # 장소 번호는 그대로이고 상세는 열린다. 지도와 이름 검색에는 나오지 않는다.
    detail = await feature_repo.get_public_feature_row(session, feature_id)
    assert detail is not None
    assert detail["name"] == "걷기시험 고분군"
    assert detail["lon"] is None
    assert feature_id not in await _on_map(session)
    assert feature_id not in await _found(session)

    again = await feature_repo.load_bundles(session, [unplaced])
    assert again.features_updated == 0
    assert (await _stored(session, placed))["row_revision"] == after["row_revision"]


async def test_withdrawal_keeps_a_coordinate_set_by_an_operator(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    placed, unplaced = await _placed_and_unplaced("기타 전국황해도 서흥군 용평면 답동 산21")
    await feature_repo.load_bundles(session, [placed])
    identity = await feature_identity.resolve_feature_identity(session, placed.feature.feature_id)
    assert identity is not None
    # 고친 값의 행만 심는다. 적재는 고친 필드를 건드리지 않으므로 지금 점이 그대로 남아야 한다.
    await session.execute(
        text(
            "INSERT INTO ops.feature_overrides (feature_id, field_path, value_geometry, status)"
            " VALUES (CAST(:id AS uuid), 'core.coord',"
            " x_extension.ST_SetSRID(x_extension.ST_MakePoint(128.717, 37.677), 4326), 'active')"
        ),
        {"id": identity.feature_id},
    )

    await feature_repo.load_bundles(session, [unplaced])
    after = await _stored(session, placed)
    # 사람이 정한 점이 남고, 원천이 적은 남한 주소 코드는 걷힌다.
    assert (after["lon"], after["lat"]) == pytest.approx((128.717, 37.677))
    assert after["sigungu_code"] is None
    again = await feature_repo.load_bundles(session, [unplaced])
    assert again.features_updated == 0


async def test_reload_without_an_answer_keeps_the_point_of_a_south_korea_heritage(
    migrated_session: AsyncSession,
) -> None:
    placed, unplaced = await _placed_and_unplaced("강원특별자치도 평창군 대관령면 횡계리 661")
    await feature_repo.load_bundles(migrated_session, [placed])
    result = await feature_repo.load_bundles(migrated_session, [unplaced])
    assert result.features_updated == 0
    after = await _stored(migrated_session, placed)
    assert (after["lon"], after["lat"]) == pytest.approx((128.7170, 37.6770))
