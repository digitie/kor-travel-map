"""``kortravelmap.api.feature_match_params`` — 선택자 ``match``/``exclude`` query 검증(ADR-134).

PR-1은 ``GET /v1/features/in-bounds``(items·clusters)만 받는다. 문법·의미 검증은
:mod:`kortravelmap.core.feature_match`가 하고, 여기서는 422 problem(``VALIDATION_ERROR`` +
``details``)으로 바꾸고 옛 ``kind``/``category``와의 혼용을 막는다.

Query 선언에는 pattern·maxItems를 두지 않는다 — Query 선언 위반은 ``details={"errors": …}``로만
나가 커스텀 ``details``가 실리지 않는다(``place_attribute_params``와 같은 방식). 설계 정본은
``docs/architecture/feature-match-selectors.md``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated

from fastapi import HTTPException, Query, status
from kortravelmap.core.feature_match import (
    MAX_FEATURE_MATCH_SELECTORS,
    FeatureMatch,
    FeatureMatchError,
    parse_feature_match,
)

__all__ = [
    "ExcludeQuery",
    "MatchQuery",
    "resolve_feature_match",
]

_SELECTOR_GRAMMAR = (
    "선택자 문법은 `<kind>` 또는 `<kind>:<8자리 분류 코드>`다. 코드는 그 분류의 **하위 분류 "
    "전체**를 뜻한다(카탈로그 `GET /v1/categories`에 있는 코드, 활성·비활성 모두; 미분류 "
    "`00000000`과 카탈로그 밖 코드는 422). 값을 다듬지 않는다(앞뒤 공백도 422)."
)

MatchQuery = Annotated[
    list[str] | None,
    Query(
        description=(
            "포함 선택자 반복 필터(ADR-134). "
            + _SELECTOR_GRAMMAR
            + " `match`끼리는 **OR**이고 `exclude`가 우선한다. 중복 제거 뒤 최대 "
            f"{MAX_FEATURE_MATCH_SELECTORS}개. 개별 feature 응답과 클러스터 rollup에 같은 "
            "술어가 적용된다. 옛 `kind`·`category`와 한 요청에 섞으면 422다. 적용한 선택자는 "
            "응답 `meta.feature_match`에 중복 제거·코드포인트 순 정렬한 원문 그대로 되돌린다."
        ),
    ),
]

ExcludeQuery = Annotated[
    list[str] | None,
    Query(
        description=(
            "제외 선택자 반복 필터(ADR-134). "
            + _SELECTOR_GRAMMAR
            + " 맞는 feature는 `match`와 상관없이 빠진다(제외 우선). `match` 없이 쓰면 "
            f"\"모든 kind − 제외\"다. 중복 제거 뒤 최대 {MAX_FEATURE_MATCH_SELECTORS}개. "
            "개별 feature 응답과 클러스터 rollup에 같은 술어가 적용된다."
        ),
    ),
]


def _validation_error(message: str, *, details: dict[str, object]) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"code": "VALIDATION_ERROR", "message": message, "details": details},
    )


def resolve_feature_match(
    match: Sequence[str] | None,
    exclude: Sequence[str] | None,
    *,
    legacy_kind: Sequence[str] | None,
    legacy_category: Sequence[str] | None,
) -> FeatureMatch | None:
    """요청 선택자를 검증·정규화한다. 둘 다 없으면 ``None``(옛 동작 그대로).

    옛 계열(``kind``·``category``)과 새 계열(``match``·``exclude``)을 한 요청에 섞으면 422
    ``{"conflicting_parameters": [...]}``다(전환 기간 규칙 — 두 계열의 결합 의미를 정의하지
    않는다).
    """
    if match is None and exclude is None:
        return None
    present = {
        name
        for name, values in (
            ("kind", legacy_kind),
            ("category", legacy_category),
            ("match", match),
            ("exclude", exclude),
        )
        if values is not None
    }
    if present & {"kind", "category"}:
        raise _validation_error(
            "옛 kind·category와 match·exclude는 한 요청에 함께 쓸 수 없습니다.",
            details={"conflicting_parameters": sorted(present)},
        )
    try:
        return parse_feature_match(match, exclude)
    except FeatureMatchError as exc:
        raise _validation_error(exc.message, details=exc.details) from exc
