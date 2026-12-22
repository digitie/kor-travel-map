"""471(ADR-133 개정) 범주 대표 우선순위의 상수가 해양수산부 변환기와 맞는지 본다.

우선순위 행의 범주는 그 원천이 싣는 범주여야 순환하지 않는다 — 우선순위 원천이 대표가 되면 base
범주가 그 원천의 값이 되고, 그 범주가 우선순위 행의 범주와 같아야 대표가 유지된다(471 docstring 3).
공개 해수욕장 목록 소속 술어(``public_views_repo``)도 같은 dataset key를 쓴다.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from kortravelmap.infra import public_views_repo
from kortravelmap.providers.khoa import BEACH_CATEGORY, DATASET_KEY_BEACHES

pytestmark = pytest.mark.unit

_PATH = (
    Path(__file__).resolve().parents[2]
    / "alembic/versions/471_category_rep_priority.py"
)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_rev471_priority", _PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_beach_priority_row_matches_the_mof_transformer() -> None:
    module = _migration()
    assert module.BEACH_CATEGORY == BEACH_CATEGORY == "01050100"
    assert module.MOF_BEACH_DATASET_KEY == DATASET_KEY_BEACHES


def test_public_beach_membership_uses_the_mof_dataset() -> None:
    predicate = public_views_repo._PUBLIC_BEACH_SOURCE_PREDICATE_SQL
    assert f"dataset_key = '{DATASET_KEY_BEACHES}'" in predicate
    assert "source_role = 'primary'" in predicate
    assert "withdrawn_at IS NULL" in predicate
    assert "beach_dataset.is_active" in predicate
    # 소속은 대표·place_kind가 아니라 원천 연결이다(병합 전·후 같은 장소가 한 번).
    for sql in (
        public_views_repo._PUBLIC_BEACH_LIST_SQL,
        public_views_repo._PUBLIC_BEACH_DETAIL_SQL,
        public_views_repo._PUBLIC_BEACH_MARKERS_SQL,
    ):
        assert public_views_repo._PUBLIC_BEACH_MEMBER_SQL in sql
        assert "place_kind" not in sql


def test_rule_view_orders_priority_after_liveness_and_before_first_attached() -> None:
    sql = _migration()._RULE_VIEW_SQL
    order = sql[sql.index("ORDER BY") :]
    live = order.index("withdrawn_at IS NOT NULL")
    priority = order.index("COALESCE(rp.priority, 0) DESC")
    first = order.index("sl.created_at")
    assert live < priority < first
