"""469 — ``idx_features_updated_keyset``을 지우고 같은 키의 비부분 색인이 정렬을 받는다(T-READ-07).

- 지운 색인이 head에 없다.
- 대체 색인 ``idx_features_admin_updated_keyset``이 같은 키(``updated_at DESC, feature_id DESC``)의
  술어 없는 valid btree로 남아 있다 — 모양 확인이 보는 것과 같은 조건.
- 공개 3축으로 거른 ``updated_at DESC`` keyset 질의가 그 색인을 Sort 없이 탄다.
- 지운 이름이 prewarm 목록에 남지 않는다.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.infra.prewarm import DEFAULT_HOT_RELATIONS

pytestmark = pytest.mark.integration

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "469_drop_features_updated_keyset.py"
)


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_ktm_rev_469", _MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    found = [plan]
    for child in plan.get("Plans", []):
        found.extend(_nodes(child))
    return found


async def test_updated_keyset_dropped_and_full_index_remains(
    migrated_session: AsyncSession,
) -> None:
    module = _load_migration()
    rows = {
        str(row.indexname): row
        for row in (
            await migrated_session.execute(
                text(
                    """
                    SELECT c.relname AS indexname, i.indisvalid, i.indisready,
                           i.indpred IS NOT NULL AS partial,
                           pg_catalog.pg_get_indexdef(i.indexrelid) AS indexdef
                    FROM pg_catalog.pg_index AS i
                    JOIN pg_catalog.pg_class AS c ON c.oid = i.indexrelid
                    WHERE i.indrelid = 'feature.features'::regclass
                      AND c.relname = ANY(:names)
                    """
                ),
                {"names": [module.DROPPED_INDEX, module.REPLACEMENT_INDEX]},
            )
        ).all()
    }

    assert module.DROPPED_INDEX not in rows
    replacement = rows[module.REPLACEMENT_INDEX]
    assert replacement.indisvalid
    assert replacement.indisready
    assert not replacement.partial
    assert "USING btree (updated_at DESC, feature_id DESC)" in replacement.indexdef


def test_dropped_index_not_prewarmed() -> None:
    module = _load_migration()
    assert f"feature.{module.DROPPED_INDEX}" not in DEFAULT_HOT_RELATIONS


async def test_public_updated_keyset_walks_full_index_without_sort(
    migrated_session: AsyncSession,
) -> None:
    run = uuid4().hex[:16]
    await migrated_session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, lifecycle_state,
                publication_state, quality_state, updated_at
            )
            SELECT
                CAST(CAST(:run AS text) || lpad(to_hex(g), 16, '0') AS uuid), 'place',
                'read07 keyset ' || g, '06020000', 'active', 'published', 'valid',
                now() - (g || ' seconds')::interval
            FROM generate_series(1, 5000) AS g
            """
        ),
        {"run": run},
    )
    await migrated_session.execute(text("ANALYZE feature.features"))
    await migrated_session.execute(text("SET LOCAL enable_seqscan = off"))
    raw = (
        await migrated_session.execute(
            text(
                """
                EXPLAIN (FORMAT JSON)
                SELECT feature_id FROM feature.features
                WHERE lifecycle_state = 'active' AND publication_state = 'published'
                  AND quality_state = 'valid'
                  AND (updated_at, feature_id) < (now(), CAST(:cursor AS uuid))
                ORDER BY updated_at DESC, feature_id DESC
                LIMIT 25
                """
            ),
            {"cursor": "ffffffff-ffff-ffff-ffff-ffffffffffff"},
        )
    ).scalar_one()
    plan = (json.loads(raw) if isinstance(raw, str) else raw)[0]["Plan"]
    nodes = _nodes(plan)

    assert any(
        node.get("Index Name") == "idx_features_admin_updated_keyset" for node in nodes
    ), plan
    assert not any(node.get("Node Type") == "Sort" for node in nodes), plan
