"""관광사진 장소 이미지(``feature.place_gallery_images``) 읽기·전량 교체 — ADR-130.

- :func:`gallery_title_candidates` — 갤러리 제목마다 접기 키와, 그 키가 이름 접기 키와 같은
  관광 분류 공개 place 후보를 읽는다(읽기 전용). 접기 키는 검색 인지도와 같은 SQL
  (:func:`search_prominence_repo._name_key_sql`)이라 검색이 "같은 이름"으로 보는 것과 매칭이
  같은 것을 본다.
- :func:`replace_place_gallery_images` — 매칭 결과로 표를 한 transaction에서 통째로 바꾼다
  (지운 뒤 넣기). 갤러리 목록이 완전할 때만 부른다(호출자 책임). 직전 표보다 크게 줄면 지우지 않고
  멈춘다(급감 가드).
- :func:`list_place_gallery_images` — 공개 상세가 place 1곳의 갤러리 이미지를 읽는다.

``feature.features``는 읽기만 한다. 표 밖(원천 소유 ``visitor_info``)은 건드리지 않는다.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import Text

from kortravelmap.core.gallery_match import (
    GALLERY_MATCH_RULE,
    GalleryCandidate,
    GalleryImageMatch,
    GalleryPhoto,
    gallery_candidate_category_patterns,
    match_gallery_photos,
)
from kortravelmap.core.snapshot_shrink import DEFAULT_SNAPSHOT_SHRINK_GUARD, SnapshotShrinkGuard
from kortravelmap.infra.search_prominence_repo import _name_key_sql

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "PlaceGalleryImage",
    "PlaceGalleryRefreshResult",
    "PlaceGalleryReplaceResult",
    "gallery_title_candidates",
    "list_place_gallery_images",
    "place_gallery_digest",
    "refresh_place_gallery_images",
    "replace_place_gallery_images",
]

#: 후보 조회 한 번의 문장 시간 상한 — 공개 place 전부의 이름 접기 키를 계산한다(주 1회 job).
_CANDIDATE_STATEMENT_TIMEOUT: Final[str] = "10min"
_REPLACE_LOCK_KEY: Final[str] = "kortravelmap.place_gallery_images_refresh"


def _candidates_sql() -> str:
    # 후보 CTE는 **거른 뒤에만** 구체화한다 — 분류(규칙 0)·이름 접기 키가 제목 키 중 하나인 place만
    # 남긴다. 종전처럼 공개 place 전부(수십만 행)의 접기 키를 구체화한 뒤 바깥 JOIN에서 거르면 CTE가
    # work_mem을 넘어 디스크로 넘친다(적대 리뷰 2026-11-30).
    return f"""
WITH titles AS MATERIALIZED (
    SELECT CAST(t.ord AS integer) - 1 AS idx, {_name_key_sql("t.title")} AS title_key
    FROM unnest(CAST(:titles AS text[])) WITH ORDINALITY AS t(title, ord)
),
wanted AS MATERIALIZED (
    SELECT DISTINCT title_key FROM titles WHERE title_key <> ''
),
places AS MATERIALIZED (
    SELECT k.feature_id, k.name, k.address, k.lon, k.lat, k.name_key
    FROM (
        SELECT
            f.feature_id,
            f.name,
            f.address,
            x_extension.ST_X(f.coord) AS lon,
            x_extension.ST_Y(f.coord) AS lat,
            {_name_key_sql("f.name")} AS name_key
        FROM feature.public_features AS f
        WHERE f.kind = 'place'
          AND f.category LIKE ANY (CAST(:category_patterns AS text[]))
    ) AS k
    WHERE k.name_key IN (SELECT title_key FROM wanted)
)
SELECT t.idx, t.title_key, CAST(p.feature_id AS text) AS feature_id, p.name, p.address,
       p.lon, p.lat
FROM titles AS t
LEFT JOIN places AS p ON p.name_key = t.title_key
ORDER BY t.idx, p.feature_id
"""


async def gallery_title_candidates(
    session: AsyncSession, titles: Sequence[str]
) -> tuple[list[str | None], dict[int, list[GalleryCandidate]]]:
    """제목마다 (접기 키, 그 키와 이름 접기 키가 같은 관광 분류 공개 place 후보) — 읽기 전용."""
    keys: list[str | None] = [None] * len(titles)
    candidates: dict[int, list[GalleryCandidate]] = {}
    if not titles:
        return keys, candidates
    await session.execute(
        text("SELECT set_config('statement_timeout', :value, true)"),
        {"value": _CANDIDATE_STATEMENT_TIMEOUT},
    )
    statement = text(_candidates_sql()).bindparams(
        bindparam("titles", type_=ARRAY(Text())),
        bindparam("category_patterns", type_=ARRAY(Text())),
    )
    rows = (
        await session.execute(
            statement,
            {
                "titles": list(titles),
                "category_patterns": gallery_candidate_category_patterns(),
            },
        )
    ).mappings().all()
    for row in rows:
        index = int(row["idx"])
        keys[index] = row["title_key"] or None
        if row["feature_id"] is None:
            continue
        address = row["address"]
        candidates.setdefault(index, []).append(
            GalleryCandidate(
                feature_id=str(row["feature_id"]),
                name=str(row["name"]),
                address=address if isinstance(address, Mapping) else None,
                lon=None if row["lon"] is None else float(row["lon"]),
                lat=None if row["lat"] is None else float(row["lat"]),
            )
        )
    return keys, candidates


@dataclass(frozen=True, slots=True)
class PlaceGalleryReplaceResult:
    deleted: int
    inserted: int


_INSERT_SQL: Final[str] = """
INSERT INTO feature.place_gallery_images (
    feature_id, gallery_content_id, position, image_url, title, photographer,
    photography_month, photography_location, source_modified_at, match_rule, match_evidence,
    refreshed_at
)
SELECT CAST(r.feature_id AS uuid), r.gallery_content_id, CAST(r.position AS smallint),
       r.image_url, r.title, r.photographer, r.photography_month, r.photography_location,
       CAST(r.source_modified_at AS timestamptz), r.match_rule, r.match_evidence, now()
FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
    feature_id text, gallery_content_id text, position integer, image_url text, title text,
    photographer text, photography_month text, photography_location text,
    source_modified_at text, match_rule text, match_evidence jsonb
)
"""


def _row(match: GalleryImageMatch) -> dict[str, Any]:
    photo = match.photo
    return {
        "feature_id": match.feature_id,
        "gallery_content_id": photo.content_id,
        "position": match.position,
        "image_url": photo.image_url,
        "title": photo.title,
        "photographer": photo.photographer,
        "photography_month": photo.photography_month,
        "photography_location": photo.photography_location,
        "source_modified_at": (
            photo.modified_at.isoformat() if photo.modified_at is not None else None
        ),
        "match_rule": GALLERY_MATCH_RULE,
        "match_evidence": dict(match.evidence),
    }


async def replace_place_gallery_images(
    session: AsyncSession,
    matches: Sequence[GalleryImageMatch],
    *,
    shrink_guard: SnapshotShrinkGuard | None = DEFAULT_SNAPSHOT_SHRINK_GUARD,
) -> PlaceGalleryReplaceResult:
    """표를 이 매칭 결과로 통째로 바꾼다(호출자 transaction 안 — 지운 뒤 넣기).

    수동 실행과 schedule 실행이 겹치면 지운 뒤 넣기가 엇갈린다 — advisory lock으로 직렬화한다.
    ``shrink_guard``가 있으면 지우기 **전에** 지금 표의 행 수와 새 행 수를 견줘, 크게 줄면
    :class:`~kortravelmap.core.snapshot_shrink.SnapshotShrinkRefused`로 멈춘다(아무것도 지우지
    않는다). ``None``은 운영자가 원천 감소를 확인한 run 한 번만 넘긴다.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": _REPLACE_LOCK_KEY},
    )
    if shrink_guard is not None:
        previous = int(
            (
                await session.execute(text("SELECT count(*) FROM feature.place_gallery_images"))
            ).scalar_one()
        )
        shrink_guard.check(previous=previous, current=len(matches))
    # rowcount 대신 RETURNING + fetchall — Result 타입 폭 회피(코드베이스 컨벤션, merge_repo).
    deleted = len(
        (
            await session.execute(
                text("DELETE FROM feature.place_gallery_images RETURNING 1")
            )
        ).fetchall()
    )
    inserted = 0
    if matches:
        payload = json.dumps([_row(match) for match in matches], ensure_ascii=False)
        inserted = len(
            (await session.execute(text(_INSERT_SQL + "RETURNING 1"), {"rows": payload})).fetchall()
        )
    return PlaceGalleryReplaceResult(deleted=deleted, inserted=inserted)


@dataclass(frozen=True, slots=True)
class PlaceGalleryRefreshResult:
    """한 번의 갱신 — 받은 사진, 붙인 사진·place, 표 교체 수, 건너뛴 사유별 수."""

    photos: int
    matched_photos: int
    matched_features: int
    deleted: int
    inserted: int
    skipped: Mapping[str, int]


async def refresh_place_gallery_images(
    session: AsyncSession,
    photos: Sequence[GalleryPhoto],
    *,
    shrink_guard: SnapshotShrinkGuard | None = DEFAULT_SNAPSHOT_SHRINK_GUARD,
) -> PlaceGalleryRefreshResult:
    """갤러리 목록 전량으로 매칭해 표를 바꾼다(호출자 transaction 안, 목록이 완전할 때만)."""
    keys, candidates = await gallery_title_candidates(
        session, [photo.title for photo in photos]
    )
    result = match_gallery_photos(photos, keys, candidates)
    replaced = await replace_place_gallery_images(
        session, result.matches, shrink_guard=shrink_guard
    )
    return PlaceGalleryRefreshResult(
        photos=len(photos),
        matched_photos=result.matched_photos,
        matched_features=result.matched_features,
        deleted=replaced.deleted,
        inserted=replaced.inserted,
        skipped=dict(result.skipped),
    )


@dataclass(frozen=True, slots=True)
class PlaceGalleryImage:
    """공개 상세가 읽는 갤러리 이미지 1장."""

    gallery_content_id: str
    position: int
    image_url: str
    title: str
    photographer: str | None


async def list_place_gallery_images(
    session: AsyncSession, feature_id: str
) -> list[PlaceGalleryImage]:
    """place 1곳의 갤러리 이미지(``position`` 순)."""
    rows = (
        await session.execute(
            text(
                "SELECT gallery_content_id, position, image_url, title, photographer "
                "FROM feature.place_gallery_images "
                "WHERE feature_id = CAST(:feature_id AS uuid) "
                "ORDER BY position, gallery_content_id"
            ),
            {"feature_id": feature_id},
        )
    ).mappings().all()
    return [
        PlaceGalleryImage(
            gallery_content_id=str(row["gallery_content_id"]),
            position=int(row["position"]),
            image_url=str(row["image_url"]),
            title=str(row["title"]),
            photographer=None if row["photographer"] is None else str(row["photographer"]),
        )
        for row in rows
    ]


def place_gallery_digest(images: Sequence[PlaceGalleryImage]) -> str | None:
    """ETag에 섞을 갤러리 digest(16자 hex). 이미지가 없으면 ``None``(ETag가 종전과 같다)."""
    if not images:
        return None
    material = "|".join(
        f"{image.position}:{image.gallery_content_id}:{image.image_url}:{image.title}:"
        f"{image.photographer or ''}"
        for image in images
    )
    return hashlib.sha256(f"{GALLERY_MATCH_RULE}|{material}".encode()).hexdigest()[:16]
