"""관광사진 장소 이미지 표(migration 462) 갱신·읽기 통합 테스트(ADR-130).

- 제목 접기 키(검색과 같은 SQL — 공백·끝 괄호 무시)가 이름과 같은 공개 place만 후보다.
- 지역이 맞고 모호하지 않을 때만 붙고, 갱신은 표를 통째로 바꾼다(두 번째 갱신에 빠진 사진은
  지워진다).
- 비공개 place는 후보가 아니다.

DB는 세션 내내 공유되므로 이름은 이 파일 고유("갤접검…")로 짓고, 단언은 심은 행끼리만 본다.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from sqlalchemy import text

from kortravelmap.core.gallery_match import GalleryPhoto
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
                CAST(:feature_id AS uuid), 'place', :name, '01040100',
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
