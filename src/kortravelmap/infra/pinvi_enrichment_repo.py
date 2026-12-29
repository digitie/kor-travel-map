"""Pinvi의 공개 보강본을 정본 UUID와 송신 판으로만 교체한다."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def put(
    session: AsyncSession,
    feature_id: UUID,
    revision: int,
    category_code: str | None,
    data: dict[str, Any] | None,
) -> int | None:
    """낮은 판과 같은 판은 쓰지 않고 현재 판을 반환한다. 숨겨도 판은 남는다."""
    params = {
        "fid": feature_id,
        "withdraw": data is None and category_code is None,
        "revision": revision,
        "category": category_code,
        "data": json.dumps(data, ensure_ascii=False) if data is not None else None,
    }
    # 삭제나 비공개 전환과 직렬화하고 다음 문장에서 잠금 이후 공개 상태를 확인한다.
    await session.execute(
        text("SELECT 1 FROM feature.features WHERE feature_id=:fid FOR SHARE"), params
    )
    # 비공개 중에도 기존 보강본의 철회를 기록해야 재공개 때 이전 판이 노출되지 않는다.
    current = await session.scalar(
        text("""
        INSERT INTO feature.pinvi_enrichments AS e (feature_id, revision, category_code, data)
        SELECT CAST(:fid AS uuid), :revision, :category, CAST(:data AS jsonb)
        WHERE EXISTS (SELECT 1 FROM feature.pinvi_place_targets WHERE feature_id=:fid)
           OR (:withdraw AND EXISTS (
               SELECT 1 FROM feature.pinvi_enrichments WHERE feature_id=:fid
           ))
        ON CONFLICT (feature_id) DO UPDATE
          SET revision=excluded.revision, category_code=excluded.category_code, data=excluded.data
          WHERE e.revision < excluded.revision
        RETURNING revision
        """),
        params,
    )
    if current is None:
        # 충돌 시 상대편의 커밋을 새 스냅샷에서 읽는다.
        current = await session.scalar(
            text("""SELECT revision FROM feature.pinvi_enrichments
                    WHERE feature_id=:fid AND (:withdraw OR EXISTS (
                        SELECT 1 FROM feature.pinvi_place_targets WHERE feature_id=:fid
                    ))"""),
            params,
        )
    return int(current) if current is not None else None
