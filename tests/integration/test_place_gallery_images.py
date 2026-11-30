"""관광사진 장소 이미지 표(migration ``place_gallery_images``) 갱신·읽기 통합 테스트(ADR-130).

- 제목 접기 키(검색과 같은 SQL — 공백·끝 괄호 무시)가 이름과 같은 공개 place만 후보다.
- 지역이 맞고 모호하지 않을 때만 붙고, 갱신은 표를 통째로 바꾼다(두 번째 갱신에 빠진 사진은
  지워진다).
- 비공개 place는 후보가 아니다.
- 관광 분류(``01``·``0303`` 휴양림)만 후보다 — 같은 이름의 MOIS 음식점·숙박업소는 후보가 아니다.
- 매칭 결과가 지금 표보다 크게 줄면 표를 바꾸지 않는다(급감 가드).

DB는 세션 내내 공유되므로 이름은 이 파일 고유("갤접검…")로 짓고, 단언은 심은 행끼리만 본다.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from sqlalchemy import text

from kortravelmap.core.gallery_match import GalleryPhoto
from kortravelmap.core.snapshot_shrink import SnapshotShrinkGuard, SnapshotShrinkRefused
from kortravelmap.infra.place_gallery_repo import (
    list_place_gallery_images,
    refresh_place_gallery_images,
)
from tests.integration._subtype_seed import seed_feature_subtype

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration


def _uuid(label: str) -> str:
    raw = bytearray(uuid5(NAMESPACE_URL, f"place-gallery:{label}").bytes)
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


async def _place(
    session: AsyncSession,
    label: str,
    *,
    name: str,
    sido: str,
    sigungu: str,
    lon: float,
    lat: float,
    publication_state: str = "published",
    category: str = "01040100",
) -> str:
    feature_id = _uuid(label)
    await session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, coord, address,
                lifecycle_state, publication_state, quality_state
            )
            VALUES (
                CAST(:feature_id AS uuid), 'place', :name, :category,
                x_extension.ST_SetSRID(
                    x_extension.ST_MakePoint(
                        CAST(:lon AS double precision), CAST(:lat AS double precision)
                    ),
                    4326
                ),
                CAST(:address AS jsonb), 'active', :publication_state, 'valid'
            )
            """
        ),
        {
            "feature_id": feature_id,
            "name": name,
            "lon": lon,
            "lat": lat,
            "address": json.dumps(
                {"sido_name": sido, "sigungu_name": sigungu}, ensure_ascii=False
            ),
            "publication_state": publication_state,
            "category": category,
        },
    )
    await seed_feature_subtype(session, feature_id=feature_id, kind="place")
    return feature_id


def _photo(content_id: str, title: str, location: str, month: str = "201708") -> GalleryPhoto:
    raw: dict[str, Any] = {"galContentId": content_id, "galTitle": title}
    return GalleryPhoto(
        content_id=content_id,
        title=title,
        image_url=f"https://tong.visitkorea.or.kr/cms2/website/00/{content_id}.jpg",
        photographer="한국관광공사 김지호",
        photography_month=month,
        photography_location=location,
        keywords=(title,),
        modified_at=None,
        raw=raw,
    )


async def _rows(session: AsyncSession, feature_id: str) -> list[tuple[str, int, str]]:
    result = await session.execute(
        text(
            "SELECT gallery_content_id, position, match_rule FROM feature.place_gallery_images "
            "WHERE feature_id = CAST(:id AS uuid) ORDER BY position"
        ),
        {"id": feature_id},
    )
    return [(str(r[0]), int(r[1]), str(r[2])) for r in result.all()]


async def test_refresh_matches_by_fold_key_and_region_and_replaces_the_table(
    migrated_session: AsyncSession,
) -> None:
    museum = await _place(
        migrated_session, "museum", name="갤접검 박물관(부여)", sido="충청남도",
        sigungu="부여군", lon=126.9135, lat=36.2789,
    )
    namesake_far = await _place(
        migrated_session, "namesake", name="갤접검 공원", sido="강원특별자치도",
        sigungu="춘천시", lon=127.73, lat=37.88,
    )
    namesake_near = await _place(
        migrated_session, "namesake2", name="갤접검 공원", sido="강원특별자치도",
        sigungu="춘천시", lon=127.80, lat=37.90,
    )
    hidden = await _place(
        migrated_session, "hidden", name="갤접검 비공개", sido="서울특별시", sigungu="종로구",
        lon=126.98, lat=37.57, publication_state="draft",
    )
    await migrated_session.flush()

    photos = [
        # 공백·끝 괄호를 무시한 같은 이름 + 시군구까지 맞음 → 붙는다.
        _photo("g1", "갤접검박물관", "충청남도 부여군 부여읍"),
        # 같은 이름이지만 다른 시도 → 붙지 않는다.
        _photo("g2", "갤접검 박물관", "경상북도 경주시"),
        # 같은 이름 두 곳이 7 km 떨어져 있다 → 모호.
        _photo("g3", "갤접검 공원", "강원 춘천시"),
        # 비공개 place는 후보가 아니다.
        _photo("g4", "갤접검 비공개", "서울 종로구"),
    ]
    first = await refresh_place_gallery_images(migrated_session, photos)
    assert first.photos == 4
    assert await _rows(migrated_session, museum) == [("g1", 0, "gallery-title-region-v1")]
    assert await _rows(migrated_session, namesake_far) == []
    assert await _rows(migrated_session, namesake_near) == []
    assert await _rows(migrated_session, hidden) == []
    assert first.skipped.get("ambiguous", 0) >= 1
    assert first.skipped.get("region_mismatch", 0) >= 1

    evidence = (
        await migrated_session.execute(
            text(
                "SELECT match_evidence FROM feature.place_gallery_images "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": museum},
        )
    ).scalar_one()
    assert evidence["raw"]["galContentId"] == "g1"  # 매칭 근거 원문 보존
    assert evidence["candidates_in_region"] == 1

    public = await list_place_gallery_images(migrated_session, museum)
    assert [(item.gallery_content_id, item.title) for item in public] == [("g1", "갤접검박물관")]

    # 두 번째 갱신: g1이 빠지고 g5가 들어오면 표가 통째로 바뀐다.
    second = await refresh_place_gallery_images(
        migrated_session, [_photo("g5", "갤접검 박물관", "충남 부여군", month="202001")]
    )
    assert second.deleted >= 1
    assert await _rows(migrated_session, museum) == [("g5", 0, "gallery-title-region-v1")]


async def test_only_tourism_categories_are_candidates_not_restaurants_or_lodging(
    migrated_session: AsyncSession,
) -> None:
    # 같은 이름·같은 지역·바로 옆(50 m)에 MOIS 음식점·모텔·펜션이 있어도 관광지에만 붙는다 —
    # 분류 제한이 없으면 셋 다 후보가 되어 300 m 안 "같은 장소"로 함께 붙는다(적대 리뷰 2026-11-30).
    spot = await _place(
        migrated_session, "cat-spot", name="갤분류 계곡", sido="강원특별자치도",
        sigungu="인제군", lon=128.1700, lat=38.0690, category="01020100",
    )
    restaurant = await _place(
        migrated_session, "cat-food", name="갤분류 계곡", sido="강원특별자치도",
        sigungu="인제군", lon=128.1704, lat=38.0692, category="02010100",
    )
    motel = await _place(
        migrated_session, "cat-motel", name="갤분류 계곡", sido="강원특별자치도",
        sigungu="인제군", lon=128.1702, lat=38.0688, category="03040100",
    )
    pension = await _place(
        migrated_session, "cat-pension", name="갤분류 계곡", sido="강원특별자치도",
        sigungu="인제군", lon=128.1698, lat=38.0691, category="03050100",
    )
    # 음식점만 있는 이름은 후보가 없다.
    food_only = await _place(
        migrated_session, "cat-food-only", name="갤분류 식당", sido="강원특별자치도",
        sigungu="인제군", lon=128.18, lat=38.07, category="02010100",
    )
    # 자연휴양림(0303)은 숙박 Tier 1이어도 관광 장소다.
    forest = await _place(
        migrated_session, "cat-forest", name="갤분류 자연휴양림", sido="강원특별자치도",
        sigungu="인제군", lon=128.2, lat=38.1, category="03030100",
    )
    await migrated_session.flush()

    result = await refresh_place_gallery_images(
        migrated_session,
        [
            _photo("c1", "갤분류 계곡", "강원 인제군"),
            _photo("c2", "갤분류 식당", "강원 인제군"),
            _photo("c3", "갤분류자연휴양림", "강원특별자치도 인제군"),
        ],
        shrink_guard=None,
    )
    assert await _rows(migrated_session, spot) == [("c1", 0, "gallery-title-region-v1")]
    assert await _rows(migrated_session, restaurant) == []
    assert await _rows(migrated_session, motel) == []
    assert await _rows(migrated_session, pension) == []
    assert await _rows(migrated_session, food_only) == []
    assert await _rows(migrated_session, forest) == [("c3", 0, "gallery-title-region-v1")]
    assert result.skipped.get("no_candidate", 0) >= 1  # 식당 제목
    evidence = (
        await migrated_session.execute(
            text(
                "SELECT match_evidence FROM feature.place_gallery_images "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": spot},
        )
    ).scalar_one()
    assert evidence["candidates_by_name"] == 1  # 업소 셋은 DB 후보에서 이미 빠졌다


async def test_sharp_drop_refuses_the_replacement_and_keeps_the_table(
    migrated_session: AsyncSession,
) -> None:
    labels = [f"shrink-{i}" for i in range(4)]
    places = [
        await _place(
            migrated_session, label, name=f"갤급감 명소{i}", sido="전라남도",
            sigungu="순천시", lon=127.4 + i * 0.05, lat=34.9, category="01020100",
        )
        for i, label in enumerate(labels)
    ]
    await migrated_session.flush()
    photos = [_photo(f"s{i}", f"갤급감 명소{i}", "전남 순천시") for i in range(4)]
    guard = SnapshotShrinkGuard(max_drop_ratio=0.2, baseline_min=1)
    # 표를 이 파일 행 4개로 맞춘다(다른 시험이 남긴 행은 첫 교체가 지운다).
    await refresh_place_gallery_images(migrated_session, photos, shrink_guard=None)
    assert [len(await _rows(migrated_session, fid)) for fid in places] == [1, 1, 1, 1]

    # 넷 중 둘만 남는 목록(50% 감소) → 지우지 않고 멈춘다.
    with pytest.raises(SnapshotShrinkRefused) as raised:
        await refresh_place_gallery_images(migrated_session, photos[:2], shrink_guard=guard)
    assert (raised.value.previous, raised.value.current) == (4, 2)
    assert [len(await _rows(migrated_session, fid)) for fid in places] == [1, 1, 1, 1]

    # 넷 중 하나 감소(25%)도 20% 넘게 줄었다 → 멈춘다. 운영자 override(가드 없음)면 바뀐다.
    with pytest.raises(SnapshotShrinkRefused):
        await refresh_place_gallery_images(migrated_session, photos[:3], shrink_guard=guard)
    replaced = await refresh_place_gallery_images(
        migrated_session, photos[:3], shrink_guard=None
    )
    assert replaced.inserted == 3
    assert [len(await _rows(migrated_session, fid)) for fid in places] == [1, 1, 1, 0]
