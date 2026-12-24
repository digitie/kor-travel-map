"""계획 시험의 ``is_key_lookup`` 판정 — 키로 찾는 두 방식만 통과한다."""

from __future__ import annotations

from typing import Any

import pytest

from tests.integration.perf_gate import is_key_lookup

pytestmark = pytest.mark.unit

_KEY = "(feature_id = beach.feature_id)"
_OTHER = "((kind)::text = 'place'::text)"


_KEYS = frozenset({"idx"})


def _index_scan(condition: str | None, *, name: str = "idx", only: bool = False) -> dict[str, Any]:
    node = {"Node Type": "Index Only Scan" if only else "Index Scan", "Index Name": name}
    return node if condition is None else {**node, "Index Cond": condition}


def _bitmap_index(condition: str | None) -> dict[str, Any]:
    node = {"Node Type": "Bitmap Index Scan", "Index Name": "idx"}
    return node if condition is None else {**node, "Index Cond": condition}


def _bitmap_heap(*children: dict[str, Any]) -> dict[str, Any]:
    return {
        "Node Type": "Bitmap Heap Scan",
        "Relation Name": "features",
        "Recheck Cond": _KEY,
        "Plans": list(children),
    }


@pytest.mark.parametrize(
    "scan",
    [
        _index_scan(_KEY),
        _index_scan(_KEY, only=True),
        _index_scan(f"({_OTHER} AND {_KEY})"),
        _bitmap_heap(_bitmap_index(_KEY)),
        _bitmap_heap(
            _bitmap_index(_KEY),
            {"Node Type": "Seq Scan", "Parent Relationship": "SubPlan", "Filter": _OTHER},
        ),
        _bitmap_heap({"Node Type": "BitmapOr", "Plans": [_bitmap_index(_KEY)] * 2}),
        _bitmap_heap(
            {"Node Type": "BitmapAnd", "Plans": [_bitmap_index(_OTHER), _bitmap_index(_KEY)]}
        ),
    ],
)
def test_key_lookup_is_recognised_in_both_access_methods(scan: dict[str, Any]) -> None:
    assert is_key_lookup(scan, "feature_id", _KEYS)


@pytest.mark.parametrize(
    "scan",
    [
        {"Node Type": "Seq Scan", "Filter": _KEY},
        # 색인을 처음부터 끝까지 걷고 읽은 뒤에 거른다.
        {**_index_scan(None), "Filter": _KEY},
        {**_index_scan(_OTHER), "Filter": _KEY},
        _index_scan("(parent_feature_id = beach.feature_id)"),
        # 키가 뒤쪽 열인 색인이다.
        _index_scan(_KEY, name="idx_trailing"),
        _bitmap_heap({**_bitmap_index(_KEY), "Index Name": "idx_trailing"}),
        # Recheck Cond에 키가 있어도 색인 조건이 다르면 키로 찾은 것이 아니다.
        _bitmap_heap(_bitmap_index(_OTHER)),
        _bitmap_heap(_bitmap_index(None)),
        _bitmap_heap(),
        # 하위 질의가 키로 찾아도 이 표를 키로 찾은 것은 아니다.
        _bitmap_heap(
            _bitmap_index(_OTHER),
            {**_index_scan(_KEY), "Parent Relationship": "SubPlan"},
        ),
        _bitmap_heap(
            {"Node Type": "BitmapOr", "Plans": [_bitmap_index(_KEY), _bitmap_index(_OTHER)]}
        ),
    ],
)
def test_other_access_paths_are_not_key_lookups(scan: dict[str, Any]) -> None:
    assert not is_key_lookup(scan, "feature_id", _KEYS)
