"""요청 행이 곧 작업 큐다. 트랜잭션은 호출자가 소유한다."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.dto.visitor_info import PlaceImage
from kortravelmap.infra import place_gallery_repo, wikipedia_repo
from kortravelmap.place_research.models import ResearchOutput, ResearchResult

# 비공개로 바뀐 요청도 관리자에게는 남긴다. 접수·실행은 공개 뷰의 세 상태 축을 따른다.
_BUMP = "revision=nextval('feature.place_ai_revision'), updated_at=clock_timestamp()"
_ADMIN_JOIN = "FROM feature.place_ai_research AS r JOIN feature.features AS f USING(feature_id)"
_COLUMNS = """r.feature_id, f.name, f.category, r.status, r.revision, r.result,
    r.requested_at, r.updated_at, r.completed_at, r.error_code,
    COALESCE((SELECT jsonb_agg(jsonb_build_object(
        'photo_id', p.photo_id, 'source_url', p.source_url, 'caption', p.caption,
        'content_type', p.content_type) ORDER BY p.position)
        FROM feature.place_ai_photos p WHERE p.feature_id=r.feature_id), '[]'::jsonb) AS photos"""


async def _lock_place(session: AsyncSession, fid: UUID) -> None:
    # purge는 원천 장소를 FOR UPDATE로 잠근 뒤 복구 자료를 읽는다. 조사 행보다 먼저
    # 같은 장소를 잠가야 삭제가 조사 쓰기의 커밋을 기다린 다음 자료를 수집한다.
    await session.execute(
        text("SELECT 1 FROM feature.features WHERE feature_id=:fid FOR KEY SHARE"),
        {"fid": fid},
    )


async def submit(session: AsyncSession, fid: UUID) -> dict[str, Any] | None:
    await _lock_place(session, fid)
    # 충돌 뒤 별도 문장으로 새 snapshot에서 확인한다. 읽기 재시도는 revision도 바꾸지 않는다.
    await session.execute(
        text("""
        INSERT INTO feature.place_ai_research(feature_id)
        SELECT f.feature_id FROM feature.public_features AS f
        WHERE f.feature_id=:fid AND f.kind='place'
        ON CONFLICT (feature_id) DO NOTHING
    """),
        {"fid": fid},
    )
    row = (
        (
            await session.execute(
                text("""
        SELECT r.feature_id,r.status,r.revision FROM feature.place_ai_research AS r
        JOIN feature.public_features AS f USING(feature_id)
        WHERE r.feature_id=:fid AND f.kind='place'
    """),
                {"fid": fid},
            )
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


async def detail(session: AsyncSession, fid: UUID, *, lock: bool = False) -> dict[str, Any] | None:
    if lock:
        await _lock_place(session, fid)
    sql = f"SELECT {_COLUMNS} {_ADMIN_JOIN} WHERE r.feature_id=:fid"
    row = (
        (await session.execute(text(sql + (" FOR UPDATE OF r" if lock else "")), {"fid": fid}))
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


async def listing(
    session: AsyncSession, query: str, status: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    where = (
        _ADMIN_JOIN
        + """ WHERE (CAST(:state AS text) IS NULL OR r.status=:state)
        AND (strpos(lower(f.name), lower(:q))>0 OR cast(r.feature_id AS text)=:q)"""
    )
    params = {"q": query, "state": status}
    total = await session.scalar(text("SELECT count(*) " + where), params)
    rows = await session.execute(
        text(f"""SELECT {_COLUMNS} {where}
        ORDER BY r.updated_at DESC, r.feature_id LIMIT :limit OFFSET :offset"""),
        dict(params, limit=limit, offset=offset),
    )
    return [dict(row) for row in rows.mappings()], int(total or 0)


async def edit(session: AsyncSession, fid: UUID, result: ResearchResult) -> None:
    await _lock_place(session, fid)
    # 수동 편집을 마지막 쓰기로 확정하고 진행 중인 작업의 소유권을 만료시킨다.
    await session.execute(
        text(f"""UPDATE feature.place_ai_research SET {_BUMP},
        status='completed', completed_at=now(), claim_id=NULL, error_code=NULL,
        result=CAST(:result AS jsonb) WHERE feature_id=:fid"""),
        {"fid": fid, "result": result.model_dump_json(exclude_none=True)},
    )


async def remove(session: AsyncSession, fid: UUID) -> None:
    await _lock_place(session, fid)
    await session.execute(
        text("DELETE FROM feature.place_ai_research WHERE feature_id=:fid"), {"fid": fid}
    )


async def photo(session: AsyncSession, fid: UUID, photo_id: UUID) -> tuple[bytes, str] | None:
    row = (
        await session.execute(
            text("""SELECT content, content_type FROM feature.place_ai_photos
        WHERE feature_id=:fid AND photo_id=:photo_id"""),
            {"fid": fid, "photo_id": photo_id},
        )
    ).first()
    return (row[0], row[1]) if row else None


async def remove_photo(session: AsyncSession, fid: UUID, photo_id: UUID) -> bool:
    await _lock_place(session, fid)
    # 재조사와 같은 행을 잠근다. 사진 삭제는 마지막 조사 결과나 작업 소유권을 바꾸지 않는다.
    deleted = await session.scalar(
        text("""DELETE FROM feature.place_ai_photos
        WHERE feature_id=:fid AND photo_id=:photo_id AND EXISTS (
            SELECT 1 FROM feature.place_ai_research
            WHERE feature_id=:fid AND status IN ('completed','failed') FOR UPDATE
        ) RETURNING photo_id"""),
        {"fid": fid, "photo_id": photo_id},
    )
    if deleted is None:
        return False
    await session.execute(
        text(f"UPDATE feature.place_ai_research SET {_BUMP} WHERE feature_id=:fid"),
        {"fid": fid},
    )
    return True


async def refresh(session: AsyncSession, fid: UUID) -> bool:
    await _lock_place(session, fid)
    # 이 경로는 INSERT를 하지 않는다. 성공했던 결과는 새 조사 성공까지 유지한다.
    return (
        await session.scalar(
            text(f"""UPDATE feature.place_ai_research AS r
        SET status='queued', claim_id=NULL, attempts=0, error_code=NULL, available_at=now(), {_BUMP}
        FROM feature.public_features AS f WHERE r.feature_id=:fid AND f.feature_id=r.feature_id
        AND f.kind='place' AND r.status IN ('completed','failed') RETURNING r.feature_id"""),
            {"fid": fid},
        )
        is not None
    )


async def claim(
    session: AsyncSession, *, gallery: bool, wikipedia: bool
) -> tuple[UUID, dict[str, Any]] | None:
    # available_at은 queued의 재시도 시각, running의 임대 만료 시각이다.
    # 비공개 장소도 선점 후 실패 처리해야 하므로 공개 뷰와 별도로 원천 행을 먼저 잠근다.
    # 두 잠금 모두 이 짧은 선점 트랜잭션에서 끝나며 외부 조사 중에는 유지하지 않는다.
    row = (
        (
            await session.execute(
                text("""
        SELECT r.feature_id, f.name, f.category, f.address, f.row_revision,
            x_extension.st_y(f.coord) AS latitude, x_extension.st_x(f.coord) AS longitude,
            (f.feature_id IS NOT NULL) AS eligible, r.attempts
        FROM feature.features AS parent
        JOIN feature.place_ai_research AS r ON r.feature_id=parent.feature_id
        LEFT JOIN feature.public_features AS f ON f.feature_id=r.feature_id AND f.kind='place'
        WHERE r.status IN ('queued','running') AND r.available_at <= now()
        ORDER BY r.available_at, r.feature_id LIMIT 1
        FOR KEY SHARE OF parent SKIP LOCKED
        FOR UPDATE OF r SKIP LOCKED
    """)
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    fid = row["feature_id"]
    if not row["eligible"] or row["attempts"] >= 3:
        await session.execute(
            text(f"""UPDATE feature.place_ai_research SET {_BUMP},
            status='failed', claim_id=NULL, error_code=:code WHERE feature_id=:fid"""),
            {"fid": fid, "code": "PLACE_UNAVAILABLE" if not row["eligible"] else "LEASE_EXPIRED"},
        )
        return None
    token = uuid4()
    await session.execute(
        text(f"""UPDATE feature.place_ai_research SET {_BUMP},
        status='running', source_revision=:revision, attempts=attempts+1, claim_id=:token,
        available_at=now()+interval '15 minutes',
        error_code=NULL WHERE feature_id=:fid"""),
        {"fid": fid, "token": token, "revision": row["row_revision"]},
    )
    images: list[PlaceImage] = []
    raw = await session.scalar(
        text("""SELECT facility_info #> '{visitor_info,images}'
        FROM feature.feature_places WHERE feature_id=:fid"""),
        {"fid": fid},
    )
    if isinstance(raw, list):
        for item in raw[:30]:
            try:
                images.append(PlaceImage.model_validate(item))
            except ValidationError:
                continue
    gallery_rows = (
        await place_gallery_repo.list_place_gallery_images(session, str(fid)) if gallery else []
    )
    wiki = await wikipedia_repo.read_wikipedia_supplement(session, str(fid)) if wikipedia else None
    return token, dict(
        feature_id=str(fid),
        name=row["name"],
        category=row["category"],
        address=row["address"],
        latitude=row["latitude"],
        longitude=row["longitude"],
        images=images,
        gallery_rows=gallery_rows,
        wikipedia_url=str(wiki.supplement.source_url) if wiki else None,
    )


async def finish(
    session: AsyncSession, fid: UUID, token: UUID, output: ResearchOutput | None
) -> bool:
    await _lock_place(session, fid)
    owner = """r.feature_id=:fid AND r.status='running' AND r.claim_id=:token
        AND r.available_at>clock_timestamp()"""
    args = {"fid": fid, "token": token}
    if output is None:
        return (
            await session.scalar(
                text(f"""UPDATE feature.place_ai_research r SET {_BUMP},
            claim_id=NULL, status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'queued' END,
            available_at=now()+attempts*interval '1 minute', error_code='RESEARCH_FAILED'
            WHERE {owner} RETURNING r.feature_id"""),
                args,
            )
            is not None
        )
    changed = await session.scalar(
        text(f"""UPDATE feature.place_ai_research AS r
        SET status='completed', completed_at=now(), claim_id=NULL, error_code=NULL,
        result=CAST(:data AS jsonb), {_BUMP}
        FROM feature.public_features AS f WHERE f.feature_id=r.feature_id AND f.kind='place'
        AND f.row_revision=r.source_revision AND {owner}
        RETURNING r.feature_id"""),
        {**args, "data": output.result.model_dump_json(exclude_none=True)},
    )
    if changed is None:
        return False
    if output.photos:
        # 일부만 내려받았으면 나머지 기존 사진을 보존한다. 새 목록과 URL이 같은 사진만 교체한다.
        old = (
            await session.execute(
                text("""SELECT photo_id, position, source_url
            FROM feature.place_ai_photos WHERE feature_id=:fid ORDER BY position"""),
                {"fid": fid},
            )
        ).all()
        photos = output.photos
        if output.photos_incomplete and old:
            # 장애 때는 같은 주소만 교체하고, 후순위·대체 사진은 빈 자리에만 넣는다.
            existing = {item.source_url for item in old}
            replacements = [p for p in photos if p.source_url in existing]
            additions = [p for p in photos if p.source_url not in existing]
            photos = replacements + additions[: 5 - len(old)]
            if not photos:
                return True
        urls = {item.source_url for item in photos}
        keep = [item for item in old if item.source_url not in urls][: 5 - len(photos)]
        await session.execute(
            text("""DELETE FROM feature.place_ai_photos WHERE feature_id=:fid
            AND NOT(photo_id=ANY(CAST(:keep AS uuid[])))"""),
            {"fid": fid, "keep": [item.photo_id for item in keep]},
        )
        slots = iter(sorted(set(range(5)) - {item.position for item in keep}))
        await session.execute(
            text("""INSERT INTO feature.place_ai_photos
            (feature_id,photo_id,position,source_url,caption,content_type,content)
            VALUES (:fid,:id,:pos,:source_url,:caption,:content_type,:content)"""),
            [dict(fid=fid, id=uuid4(), pos=next(slots), **photo.model_dump()) for photo in photos],
        )
    return True
