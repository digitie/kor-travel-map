"""``score_or_proximity`` — 같은 범주·근접 반경 안이면 이름과 무관하게 검토 큐(ADR-129 결정 4 후속).

해양수산부 해수욕장 "경포해수욕장" ↔ TourAPI "경포해변"은 이름 점수로 문턱(0.65)에 못 미친다
(T-BEACH-MERGE-OWNERSHIP, prod "원천명+해변" 짝 57건). 이 규칙은 점수를 바꾸지 않고 최소
``manual_review``로 올린다 — 자동 병합 밴드로 올리지 않는다. 근접 반경은 규칙에 묶인 상수
(``PROXIMITY_RADIUS_M``)이고 ``max_distance_m``은 점수 규칙의 탐색 반경(선택)이다. 근접으로만 오른
후보는 상호 최근접이고 두 쪽에 다른 후보가 없을 때만 남는다.
"""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from kortravelmap.core.dedup import (
    DEDUP_MATCH_MODES,
    DEDUP_RULE_NAMES,
    PROXIMITY_RADIUS_M,
    PROXIMITY_REASON_PREFIX,
    SAME_NAME_REASON,
    SAME_NAME_REGION_PREFIX_REASON,
    DedupAdmissionRule,
    DedupPoint,
    find_dedup_candidates,
    find_sibling_candidates,
    reassess_queued_pair,
    region_address,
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


def _mof(north_m: float = 0.0, *, fid: str = "mof", name: str = "경포해수욕장") -> DedupPoint:
    return DedupPoint(feature_id=fid, name=name, coord=_at(north_m), category=_BEACH, kind="place")


def _tour(
    north_m: float, *, fid: str = "tour", name: str = "경포해변", category: str = _BEACH
) -> DedupPoint:
    return DedupPoint(
        feature_id=fid, name=name, coord=_at(north_m), category=category, kind="place"
    )


def _proximity(left: list[DedupPoint], right: list[DedupPoint], **kw: object):  # type: ignore[no-untyped-def]
    return find_dedup_candidates(left, right, match="score_or_proximity", **kw)  # type: ignore[arg-type]


def test_name_divergent_beach_pair_is_below_the_score_threshold() -> None:
    """전제 — 이 짝은 점수로는 큐에 들지 않는다(규칙이 필요한 이유)."""
    a, b = _mof(), _tour(250)
    score = score_pair(
        name_a=a.name, name_b=b.name, coord_a=a.coord, coord_b=b.coord,
        cat_a={a.category}, cat_b={b.category},
    )
    assert score < THRESHOLD_MANUAL
    assert find_dedup_candidates([a], [b]) == []


def test_proximity_lifts_same_category_pair_inside_radius_to_manual_review() -> None:
    [candidate] = _proximity([_mof()], [_tour(250)])
    assert candidate.decision == DedupDecision.MANUAL_REVIEW
    assert candidate.reason is not None
    assert candidate.reason.startswith(PROXIMITY_REASON_PREFIX)
    distance = float(candidate.reason[len(PROXIMITY_REASON_PREFIX) : -1])
    assert math.isclose(distance, 250, abs_tol=2)
    # 점수는 바꾸지 않는다 — F7 재계산과 같은 식이다.
    assert candidate.score < THRESHOLD_MANUAL


def test_proximity_radius_is_the_rule_constant_not_the_search_radius() -> None:
    """탐색 반경(max_distance_m)을 넓혀도 근접 판정은 상수 반경이다."""
    assert PROXIMITY_RADIUS_M == 600.0
    assert _proximity([_mof()], [_tour(650)], max_distance_m=3000) == []
    assert len(_proximity([_mof()], [_tour(550)], max_distance_m=3000)) == 1


def test_score_admission_keeps_the_wide_search() -> None:
    """점수 규칙은 탐색 반경 없이 종전처럼 전수 비교한다 — 긴 해변의 1 km 넘는 같은 이름 짝."""
    [candidate] = _proximity([_mof()], [_tour(1200, name="경포해수욕장")])
    assert candidate.reason is None  # 점수 후보
    assert candidate.score >= THRESHOLD_MANUAL


def test_proximity_ignores_another_category() -> None:
    assert _proximity([_mof()], [_tour(100, name="경포호수광장", category=_ATTRACTION)]) == []


def test_same_name_below_threshold_keeps_the_same_name_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """이름 키가 같은데 0.65 밑이면 사유는 proximity가 아니라 same_name이다.

    정규화 이름이 같고 범주 묶음이 같으면 점수가 늘 0.65 이상이라, 0.65 밑의 같은 이름은 이름
    키 규칙(지역명 접두 등)에서만 생긴다 — 그 판정 함수를 바꿔 끼워 본다.
    """
    import kortravelmap.core.dedup as dedup

    monkeypatch.setattr(dedup, "_same_name", lambda a, b: SAME_NAME_REASON)
    [candidate] = _proximity([_mof()], [_tour(250)])
    assert candidate.score < THRESHOLD_MANUAL
    assert candidate.reason == SAME_NAME_REASON


def test_region_prefix_same_name_keeps_its_reason_and_skips_mutual_nearest() -> None:
    """지역명 접두만 다른 이름("강릉 경포해변" ↔ "경포해변", 강릉시)은 이름 사유다.

    근접 사유가 아니라서 상호 최근접 거름을 받지 않는다 — 더 가까운 다른 해변("강문해변")이
    있어도 남고, 그 근접 짝은 해양수산부 쪽이 이미 이름 후보를 가졌으므로 빠진다.
    """
    gangneung = region_address("강원특별자치도", "강릉시")
    mof = DedupPoint(
        feature_id="mof", name="강릉 경포해변", coord=_at(0), category=_BEACH, kind="place",
        address=gangneung,
    )
    same = DedupPoint(
        feature_id="same", name="경포해변", coord=_at(450), category=_BEACH, kind="place",
        address=gangneung,
    )
    nearer = DedupPoint(
        feature_id="nearer", name="강문해변", coord=_at(150), category=_BEACH, kind="place",
        address=gangneung,
    )
    cands = _proximity([mof], [same, nearer])
    assert [(c.feature_id_b, c.reason) for c in cands] == [
        ("same", SAME_NAME_REGION_PREFIX_REASON)
    ]
    [candidate] = cands
    assert candidate.decision == DedupDecision.MANUAL_REVIEW
    assert candidate.score < THRESHOLD_MANUAL


def test_proximity_needs_mutual_nearest() -> None:
    """해양수산부 하나 근처에 TourAPI 둘 — 더 가까운 쪽만 근접 후보다(이웃 해변 오짝 거름)."""
    cands = _proximity(
        [_mof()],
        [_tour(150, fid="near", name="경포해변"), _tour(450, fid="far", name="강문해변")],
    )
    assert [(c.feature_id_b, (c.reason or "")[:20]) for c in cands] == [
        ("near", PROXIMITY_REASON_PREFIX[:20])
    ]


def test_proximity_skips_sides_that_already_have_a_score_candidate() -> None:
    """TourAPI 쪽이 이미 다른 해양수산부 행과 점수 후보면 근접 사유로 다시 묶지 않는다."""
    cands = _proximity(
        [_mof(0, fid="mof-a", name="강문해수욕장"), _mof(400, fid="mof-b", name="경포해수욕장")],
        [_tour(10, fid="tour", name="강문해수욕장")],
    )
    assert {(c.feature_id_a, c.reason) for c in cands} == {("mof-a", None)}


def test_proximity_rule_is_two_set_only_and_radius_is_optional() -> None:
    assert "score_or_proximity" in DEDUP_MATCH_MODES
    assert "score_or_proximity" in DEDUP_RULE_NAMES
    DedupAdmissionRule(match="score_or_proximity")  # 탐색 반경은 선택
    with pytest.raises(ValueError, match="두 집합"):
        find_sibling_candidates([_mof(), _tour(10)], match="score_or_proximity")


def test_reassess_applies_the_pairwise_proximity_rule_again() -> None:
    rule = DedupAdmissionRule(match="score_or_proximity")
    inside = reassess_queued_pair(_mof(), _tour(250), rule=rule)
    assert inside.verdict == "eligible"
    assert inside.decision_reason is not None
    assert inside.decision_reason.startswith(PROXIMITY_REASON_PREFIX)
    # TourAPI 좌표가 근접 반경 밖으로 고쳐졌으면 미달이다(닫지 않고 표시만).
    outside = reassess_queued_pair(_mof(), _tour(700), rule=rule)
    assert outside.verdict == "below_threshold"
    assert outside.decision_reason is None
