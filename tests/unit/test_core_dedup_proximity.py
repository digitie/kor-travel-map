"""``score_or_proximity`` — 같은 범주·반경 안이면 이름과 무관하게 검토 큐(ADR-129 결정 4 후속).

해양수산부 해수욕장 "경포해수욕장" ↔ TourAPI "경포해변"은 이름 점수로 문턱(0.65)에 못 미친다
(T-BEACH-MERGE-OWNERSHIP, prod "원천명+해변" 짝 57건). 이 규칙은 점수를 바꾸지 않고 최소
``manual_review``로 올린다 — 자동 병합 밴드로 올리지 않는다.
"""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from kortravelmap.core.dedup import (
    DEDUP_MATCH_MODES,
    DEDUP_RULE_NAMES,
    PROXIMITY_REASON_PREFIX,
    DedupAdmissionRule,
    DedupPoint,
    find_dedup_candidates,
    find_sibling_candidates,
    reassess_queued_pair,
)
from kortravelmap.core.scoring import THRESHOLD_MANUAL, DedupDecision, score_pair
from kortravelmap.dto.coordinate import Coordinate

pytestmark = pytest.mark.unit

_BEACH = "01050100"
_ATTRACTION = "01000000"
_BASE_LAT = 37.8055
_BASE_LON = 128.9077


def _at(north_m: float) -> Coordinate:
    lat = _BASE_LAT + north_m / 111_320.0
    return Coordinate(lon=Decimal(f"{_BASE_LON:.7f}"), lat=Decimal(f"{lat:.7f}"))


def _mof(north_m: float = 0.0) -> DedupPoint:
    return DedupPoint(
        feature_id="mof", name="경포해수욕장", coord=_at(north_m), category=_BEACH, kind="place"
    )


def _tour(north_m: float, *, name: str = "경포해변", category: str = _BEACH) -> DedupPoint:
    return DedupPoint(
        feature_id="tour", name=name, coord=_at(north_m), category=category, kind="place"
    )


def test_name_divergent_beach_pair_is_below_the_score_threshold() -> None:
    """전제 — 이 짝은 점수로는 큐에 들지 않는다(규칙이 필요한 이유)."""
    a, b = _mof(), _tour(250)
    score = score_pair(
        name_a=a.name, name_b=b.name, coord_a=a.coord, coord_b=b.coord,
        cat_a={a.category}, cat_b={b.category},
    )
    assert score < THRESHOLD_MANUAL
    assert find_dedup_candidates([a], [b], max_distance_m=500) == []


def test_proximity_lifts_same_category_pair_inside_radius_to_manual_review() -> None:
    [candidate] = find_dedup_candidates(
        [_mof()], [_tour(250)], max_distance_m=500, match="score_or_proximity"
    )
    assert candidate.decision == DedupDecision.MANUAL_REVIEW
    assert candidate.reason is not None
    assert candidate.reason.startswith(PROXIMITY_REASON_PREFIX)
    assert candidate.reason.endswith("m")
    assert math.isclose(float(candidate.reason[len(PROXIMITY_REASON_PREFIX) : -1]), 250, abs_tol=2)
    # 점수는 바꾸지 않는다 — F7 재계산과 같은 식이다.
    assert candidate.score < THRESHOLD_MANUAL


def test_proximity_ignores_pairs_outside_radius_or_in_another_category() -> None:
    assert find_dedup_candidates(
        [_mof()], [_tour(600)], max_distance_m=500, match="score_or_proximity"
    ) == []
    assert find_dedup_candidates(
        [_mof()],
        [_tour(100, name="경포호수광장", category=_ATTRACTION)],
        max_distance_m=500,
        match="score_or_proximity",
    ) == []


def test_proximity_keeps_score_candidates_and_their_decision() -> None:
    """점수로 이미 드는 짝은 종전 판정 그대로다(근접 사유로 덮지 않는다)."""
    [candidate] = find_dedup_candidates(
        [_mof()],
        [_tour(20, name="경포해수욕장")],
        max_distance_m=500,
        match="score_or_proximity",
    )
    assert candidate.reason is None
    assert candidate.decision in {DedupDecision.MANUAL_REVIEW, DedupDecision.AUTO_MERGE}


def test_proximity_also_applies_within_one_dataset() -> None:
    a = _mof()
    b = DedupPoint(
        feature_id="mof-2", name="강문해수욕장", coord=_at(300), category=_BEACH, kind="place"
    )
    [candidate] = find_sibling_candidates([a, b], max_distance_m=500, match="score_or_proximity")
    assert candidate.decision == DedupDecision.MANUAL_REVIEW


def test_proximity_rule_requires_a_radius() -> None:
    assert "score_or_proximity" in DEDUP_MATCH_MODES
    assert "score_or_proximity" in DEDUP_RULE_NAMES
    with pytest.raises(ValueError, match="max_distance_m"):
        DedupAdmissionRule(match="score_or_proximity")
    with pytest.raises(ValueError, match="max_distance_m"):
        find_dedup_candidates([_mof()], [_tour(10)], match="score_or_proximity")


def test_reassess_applies_the_proximity_rule_again() -> None:
    rule = DedupAdmissionRule(match="score_or_proximity", max_distance_m=500)
    inside = reassess_queued_pair(_mof(), _tour(250), rule=rule)
    assert inside.verdict == "eligible"
    assert inside.decision_reason is not None
    assert inside.decision_reason.startswith(PROXIMITY_REASON_PREFIX)
    # TourAPI 좌표가 반경 밖으로 고쳐졌으면 미달이다(닫지 않고 표시만).
    outside = reassess_queued_pair(_mof(), _tour(700), rule=rule)
    assert outside.verdict == "below_threshold"
    assert outside.decision_reason is None
