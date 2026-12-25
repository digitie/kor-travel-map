"""``sort`` query의 칸 이름과 repository 정렬 표가 같은지 본다."""

from __future__ import annotations

import base64
import json
from typing import get_args

import pytest
from kortravelmap.infra.admin_feature_repo import _DEDUP_REVIEW_SORTS
from kortravelmap.infra.list_sort import resolve_list_sort
from kortravelmap.infra.ops_repo import _CONSISTENCY_SORTS, _INTEGRITY_ISSUE_SORTS
from kortravelmap.infra.pipeline_repo import _EXECUTION_SORTS

from kortravelmap.api import list_sort_params as params

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("query_type", "columns"),
    [
        (params.DedupReviewSort, _DEDUP_REVIEW_SORTS),
        (params.IntegrityIssueSort, _INTEGRITY_ISSUE_SORTS),
        (params.ConsistencyReportSort, _CONSISTENCY_SORTS),
        (params.PipelineExecutionSort, _EXECUTION_SORTS),
    ],
)
def test_query_names_match_the_repository_table(query_type: object, columns: object) -> None:
    assert get_args(query_type) == tuple(columns)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "change",
    [
        {"value": "not-a-time"},
        {"value": "2026-07-01T10:00:00"},
        {"value": 3},
        {"ids": ["not-a-uuid"]},
        {"ids": []},
        {"list": "other"},
        {"v": 9},
        {"fp": "0" * 64},
    ],
)
def test_edited_cursor_is_rejected_before_the_database(change: dict[str, object]) -> None:
    def resolve(cursor: str | None) -> object:
        return resolve_list_sort(
            list_name="issues",
            columns=_INTEGRITY_ISSUE_SORTS,
            id_columns=(("issue.issue_id", "uuid"),),
            sort="detected_at",
            order="desc",
            cursor=cursor,
            filters={"status": "open"},
        )

    first = resolve(None)
    assert first is not None
    cursor = first.cursor(  # type: ignore[attr-defined]
        value="2026-07-01 10:00:00.123456+00", ids=("11111111-1111-4111-8111-111111111111",)
    )
    assert resolve(cursor) is not None
    payload = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    edited = base64.urlsafe_b64encode(json.dumps({**payload, **change}).encode()).decode()
    with pytest.raises(ValueError, match="cursor"):
        resolve(edited)
    with pytest.raises(ValueError, match="cursor"):
        resolve("%%%")
