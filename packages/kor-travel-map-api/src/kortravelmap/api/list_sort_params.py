"""관리 목록의 ``sort``/``order`` query 타입과 설명.

칸 이름은 각 목록 repository의 정렬 표와 같아야 한다(``tests/test_list_sort_params.py``).
"""

from __future__ import annotations

from typing import Final, Literal

__all__ = [
    "LIST_ORDER_DESCRIPTION",
    "LIST_SORT_DESCRIPTION",
    "ConsistencyReportSort",
    "DedupReviewSort",
    "IntegrityIssueSort",
    "PipelineExecutionSort",
    "SortOrder",
]

SortOrder = Literal["asc", "desc"]
DedupReviewSort = Literal[
    "total_score", "distance_m", "status", "feature_a_name", "feature_b_name", "created_at"
]
IntegrityIssueSort = Literal["detected_at", "severity", "status", "violation_type"]
ConsistencyReportSort = Literal["started_at", "finished_at", "severity_max", "case_count"]
PipelineExecutionSort = Literal["created_at", "finished_at", "status", "progress", "current_stage"]

LIST_SORT_DESCRIPTION: Final = (
    "정렬할 칸. 생략하면 기본 차례다. 빈 값은 방향과 상관없이 맨 뒤이고 같은 값은 id로 가른다. "
    "cursor는 받은 요청과 같은 정렬과 필터에만 쓸 수 있다(다르면 422)."
)
LIST_ORDER_DESCRIPTION: Final = (
    "정렬 방향. `sort`가 있을 때만 받는다. 생략하면 칸마다 정한 방향이다."
)
