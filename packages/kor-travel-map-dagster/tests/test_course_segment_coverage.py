"""ADR-128 — 코스가 계보로 가진 구간만 은퇴 대상이다."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from kortravelmap.dagster.assets import _course_segment_ids, _course_segment_map


def _bundle(course_id: str, payload: dict[str, list[str]] | None) -> SimpleNamespace:
    return SimpleNamespace(
        feature=SimpleNamespace(
            detail=None if payload is None else SimpleNamespace(payload=payload)
        ),
        source_record=SimpleNamespace(source_entity_id=course_id),
    )


_BUNDLES = [
    _bundle("course-1", {"segment_source_ids": ["a", "b"]}),
    _bundle("course-2", {"segment_source_ids": ["b", "c"]}),
    _bundle("course-3", None),
]


@pytest.mark.unit
def test_course_segment_ids_unions_payload_lineage() -> None:
    assert _course_segment_ids(_BUNDLES) == {"a", "b", "c"}


@pytest.mark.unit
def test_course_segment_map_keeps_lineage_per_course() -> None:
    """drop된 코스의 구간을 은퇴에서 뺄 수 있게 코스 단위로 든다(#1573 리뷰)."""
    assert _course_segment_map(_BUNDLES) == {
        "course-1": frozenset({"a", "b"}),
        "course-2": frozenset({"b", "c"}),
    }
