"""``test_core_dedup`` — cross-provider dedup 후보 (ADR-016, SPRINT-3 §2.5).

knps 사찰 ↔ krheritage temple 시나리오로 ``find_dedup_candidates`` 검증.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from kortravelmap.core.dedup import (
    ROUTE_OVERLAP_REASON_PREFIX,
    ROUTE_OVERLAP_RULE,
    SAME_NAME_REASON,
    DedupAdmissionRule,
    DedupCandidate,
    DedupInput,
    find_dedup_candidates,
    find_sibling_candidates,
    reassess_queued_pair,
    route_overlap_candidate,
)
from kortravelmap.core.scoring import DedupDecision
from kortravelmap.dto.address import Address
from kortravelmap.dto.coordinate import Coordinate

pytestmark = pytest.mark.unit

_TEMPLE_CAT = "01070100"  # TOURISM_HERITAGE_TEMPLE


@dataclass(frozen=True)
class _Stub:
    """``DedupInput`` Protocol 만족 (Feature 대용)."""

    feature_id: str
    name: str
    coord: Coordinate | None
    category: str
    kind: str = "place"
    detail: object = None
    address: Address = field(default_factory=Address)


def _c(lon: str, lat: str) -> Coordinate:
    return Coordinate(lon=Decimal(lon), lat=Decimal(lat))


def test_identical_temple_is_auto_merge() -> None:
    knps = [_Stub("f_knps_1", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)]
    krh = [_Stub("f_krh_1", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)]
    [cand] = find_dedup_candidates(knps, krh)
    assert cand.decision == DedupDecision.AUTO_MERGE
    assert cand.score >= 0.85
    assert cand.feature_id_a == "f_knps_1"
    assert cand.feature_id_b == "f_krh_1"
    assert cand.name_score == pytest.approx(1.0)


def test_far_different_temple_keep_separate_excluded() -> None:
    knps = [_Stub("f_knps_1", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)]
    krh = [_Stub("f_krh_2", "해인사", _c("128.0980", "35.8010"), _TEMPLE_CAT)]
    # 이름·좌표 모두 멀어 KEEP_SEPARATE → 후보 없음.
    assert find_dedup_candidates(knps, krh) == []


def test_include_auto_merge_false_filters() -> None:
    knps = [_Stub("f_knps_1", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)]
    krh = [_Stub("f_krh_1", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)]
    # auto_merge만 있는데 제외 → 빈 list.
    assert find_dedup_candidates(knps, krh, include_auto_merge=False) == []


def test_candidates_sorted_by_score_desc() -> None:
    knps = [
        _Stub("f_knps_1", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT),
        _Stub("f_knps_2", "통도사", _c("129.0630", "35.4870"), _TEMPLE_CAT),
    ]
    krh = [
        _Stub("f_krh_1", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT),
        _Stub("f_krh_2", "통도사", _c("129.0630", "35.4870"), _TEMPLE_CAT),
    ]
    cands = find_dedup_candidates(knps, krh)
    assert len(cands) >= 2
    scores = [c.score for c in cands]
    assert scores == sorted(scores, reverse=True)
    # 각 후보는 자기 짝과 매칭 (자명한 동일쌍).
    top = cands[0]
    assert top.feature_id_a.replace("knps", "") == top.feature_id_b.replace("krh", "")


def test_candidate_carries_component_scores() -> None:
    knps = [_Stub("f_a", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)]
    krh = [_Stub("f_b", "불국사", _c("129.3325", "35.7902"), _TEMPLE_CAT)]
    [cand] = find_dedup_candidates(knps, krh)
    assert isinstance(cand, DedupCandidate)
    assert 0.0 <= cand.name_score <= 1.0
    assert 0.0 <= cand.spatial_score <= 1.0
    assert 0.0 <= cand.category_score <= 1.0
    # 종합 점수는 성분 가중합 범위.
    assert 0.0 <= cand.score <= 1.0


def test_empty_inputs() -> None:
    assert find_dedup_candidates([], []) == []
    knps = [_Stub("f_a", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT)]
    assert find_dedup_candidates(knps, []) == []


# -- J 영역 확장 — 운영에서 자주 보이는 엣지 -----------------------------


def test_manual_review_band_returned() -> None:
    """이름·카테고리 같음 + 좌표 60m 떨어짐 — MANUAL_REVIEW 밴드.

    같은 이름(1.0) + 60m 좌표(exp(-60/50)≈0.30) + 같은 카테고리(1.0):
    0.45*1.0 + 0.35*0.30 + 0.20*1.0 = 0.76 — 0.65 ≤ s < 0.85 → MANUAL.
    """
    knps = [_Stub("f_knps_1", "송광사", _c("127.29500", "35.00900"), _TEMPLE_CAT)]
    # 위도 ~0.00054° ≈ 60m.
    krh = [_Stub("f_krh_1", "송광사", _c("127.29500", "35.00954"), _TEMPLE_CAT)]
    cands = find_dedup_candidates(knps, krh)
    assert len(cands) == 1
    cand = cands[0]
    # 정확히 manual_review band — auto_merge(>=0.85)에 도달하지 않음.
    assert cand.decision == "manual_review", f"score={cand.score} cand={cand}"


def test_include_auto_merge_false_keeps_manual_review() -> None:
    """include_auto_merge=False — auto_merge는 빠지고 manual_review만 남음."""
    # 동일 좌표 + 동일 이름 → auto_merge.
    auto_left = _Stub("f_knps_auto", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)
    auto_right = _Stub("f_krh_auto", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)
    # 동일 이름·카테고리 + 60m 떨어진 좌표 → manual_review band.
    man_left = _Stub("f_knps_man", "송광사", _c("127.29500", "35.00900"), _TEMPLE_CAT)
    man_right = _Stub("f_krh_man", "송광사", _c("127.29500", "35.00954"), _TEMPLE_CAT)

    cands = find_dedup_candidates(
        [auto_left, man_left], [auto_right, man_right], include_auto_merge=False
    )
    # auto_merge는 모두 제외, manual_review만 남는다 — 송광사 쌍이 적어도 1건.
    assert len(cands) >= 1
    for c in cands:
        assert c.decision == "manual_review", f"score={c.score} cand={c}"
    # auto 쌍은 제외 — auto_left/auto_right 쌍이 후보에 없어야.
    assert all(c.feature_id_a != "f_knps_auto" for c in cands)
    assert all(c.feature_id_b != "f_krh_auto" for c in cands)


def test_self_dedup_same_feature_id_kept() -> None:
    """left와 right에 같은 feature_id가 있어도 별도 인스턴스로 비교됨.

    호출 측이 self-dedup 의도가 없다면 사전에 제외해야 한다 — 본 함수는
    그 책임을 갖지 않고, '같은 id 쌍이라도 cross-score한다'는 동작 보장.
    """
    a = _Stub("f_same", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT)
    b = _Stub("f_same", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT)
    cands = find_dedup_candidates([a], [b])
    assert len(cands) == 1
    # 점수는 1.0 — 동일 입력.
    assert cands[0].score == pytest.approx(1.0)
    assert cands[0].feature_id_a == "f_same"
    assert cands[0].feature_id_b == "f_same"


def test_no_coords_both_sides_uses_name_category() -> None:
    """좌표 없으면 name + category로만 점수 — spatial=0이지만 manual 진입 가능.

    same name + same category → 0.45 + 0 + 0.20 = 0.65 → MANUAL_REVIEW 경계.
    """
    a = _Stub("f_a", "불국사", None, _TEMPLE_CAT)
    b = _Stub("f_b", "불국사", None, _TEMPLE_CAT)
    cands = find_dedup_candidates([a], [b])
    assert len(cands) == 1
    cand = cands[0]
    # 정확히 0.65 (threshold 경계). MANUAL_REVIEW로 분류.
    assert cand.score == pytest.approx(0.65)
    assert cand.decision == "manual_review"


def test_one_side_missing_coord_spatial_zero() -> None:
    """한쪽 좌표만 None — spatial_sim=0, name+category만 점수."""
    a = _Stub("f_a", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT)
    b = _Stub("f_b", "불국사", None, _TEMPLE_CAT)
    cands = find_dedup_candidates([a], [b])
    if cands:
        # spatial=0 → max(0.45+0.20)=0.65 만 가능.
        assert cands[0].spatial_score == 0.0
        assert cands[0].score == pytest.approx(0.65)


def test_category_mismatch_excludes() -> None:
    """카테고리 다름 + 좌표 다름 → KEEP_SEPARATE."""
    a = _Stub("f_a", "불국사", _c("129.33", "35.79"), "01070100")
    b = _Stub("f_b", "불국사", _c("129.33", "35.79"), "99999999")
    cands = find_dedup_candidates([a], [b])
    # 좌표·이름 같지만 category=0이라 0.45+0.35+0 = 0.80 < 0.85 → manual_review.
    assert len(cands) == 1
    assert cands[0].decision == "manual_review"
    assert cands[0].category_score == 0.0


def test_score_sorted_desc_and_stable_for_ties() -> None:
    """동일 score가 여럿 있을 때 정렬은 안정(insert 순서 유지)."""
    # 두 쌍 모두 동일 score(1.0). 정렬 후 입력 순서가 유지되는지.
    a1 = _Stub("f_knps_1", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT)
    a2 = _Stub("f_knps_2", "통도사", _c("129.06", "35.49"), _TEMPLE_CAT)
    b1 = _Stub("f_krh_1", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT)
    b2 = _Stub("f_krh_2", "통도사", _c("129.06", "35.49"), _TEMPLE_CAT)
    cands = find_dedup_candidates([a1, a2], [b1, b2])
    # 4 쌍 cross-score: (a1,b1)=1.0, (a1,b2)<1.0, (a2,b1)<1.0, (a2,b2)=1.0.
    # 상위 2건은 동일 점수 1.0 — 정렬 안정성으로 (a1,b1)이 (a2,b2)보다 먼저.
    top_two = cands[:2]
    assert {c.feature_id_a for c in top_two} == {"f_knps_1", "f_knps_2"}
    assert top_two[0].feature_id_a == "f_knps_1"  # left 우선 (입력 순서 유지)
    assert top_two[0].feature_id_b == "f_krh_1"
    assert top_two[0].score == pytest.approx(1.0)


def test_iterable_input_not_just_list() -> None:
    """Iterable 임의 형태(generator/tuple)도 받아들임."""
    def _gen() -> Iterator[DedupInput]:
        yield _Stub("f_knps_1", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT)

    krh = (
        _Stub("f_krh_1", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT),
    )
    cands = find_dedup_candidates(_gen(), krh)
    assert len(cands) == 1
    assert cands[0].decision == "auto_merge"


def test_right_iterable_consumed_once_per_left() -> None:
    """right가 generator라도 left N개에 대해 N번 순회 가능해야(내부 list 변환).

    `find_dedup_candidates`가 right를 매번 새로 만들지 않고도 동작하려면
    내부에서 한 번 list로 변환해야 — 회귀 보호.
    """
    def _gen_right() -> Iterator[DedupInput]:
        yield _Stub("f_krh_1", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT)

    left = [
        _Stub("f_knps_1", "불국사", _c("129.33", "35.79"), _TEMPLE_CAT),
        _Stub("f_knps_2", "통도사", _c("129.06", "35.49"), _TEMPLE_CAT),
    ]
    cands = find_dedup_candidates(left, _gen_right())
    # 2 left × 1 right = 2 score. KEEP_SEPARATE는 빠지므로 1 또는 2건.
    # 핵심: f_knps_2가 right와 한 번이라도 비교되었는지(통도사 vs 불국사 KEEP_SEPARATE).
    # 적어도 f_knps_1쪽 1건은 매칭.
    assert any(c.feature_id_a == "f_knps_1" for c in cands)


def test_candidate_score_rounded_to_4_decimals() -> None:
    """score/성분 점수가 round(_, 4)로 정규화 — 부동소수점 노이즈 차단."""
    a = [_Stub("f_a", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)]
    b = [_Stub("f_b", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)]
    [cand] = find_dedup_candidates(a, b)
    # round(s, 4) 결과의 소수점 자릿수가 4 이하.
    for v in (cand.score, cand.name_score, cand.spatial_score, cand.category_score):
        # str(0.85)는 "0.85" → split "." 후 마지막 ≤ 4 자리.
        rounded_str = f"{v:.10f}".rstrip("0").rstrip(".")
        if "." in rounded_str:
            decimals = rounded_str.split(".")[1]
            assert len(decimals) <= 4, (
                f"{v} has more than 4 decimals after rstrip: {rounded_str}"
            )


# -- find_sibling_candidates (within-set, MOIS self-sibling) ------------------

_REST_CAT = "02010100"  # FOOD_RESTAURANT_KOREAN


def test_sibling_same_business_two_slugs_is_candidate() -> None:
    # 같은 사업장이 general_restaurants + tourist_restaurants 2슬러그로 등록.
    feats = [
        _Stub("f_gen", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
        _Stub("f_tour", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
    ]
    [cand] = find_sibling_candidates(feats)
    assert cand.decision == DedupDecision.AUTO_MERGE
    assert {cand.feature_id_a, cand.feature_id_b} == {"f_gen", "f_tour"}


def test_sibling_unique_pairs_no_symmetric_dup() -> None:
    # 3건 모두 동일 → 고유 쌍 3개(C(3,2)), 대칭/self 제외.
    feats = [
        _Stub("f1", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
        _Stub("f2", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
        _Stub("f3", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
    ]
    cands = find_sibling_candidates(feats)
    assert len(cands) == 3
    pairs = {frozenset((c.feature_id_a, c.feature_id_b)) for c in cands}
    assert pairs == {
        frozenset(("f1", "f2")),
        frozenset(("f1", "f3")),
        frozenset(("f2", "f3")),
    }


def test_sibling_skips_self_pair_on_duplicate_id() -> None:
    # 같은 feature_id가 중복 입력돼도 self-pair는 제외.
    feats = [
        _Stub("dup", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
        _Stub("dup", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
    ]
    assert find_sibling_candidates(feats) == []


def test_sibling_distinct_places_keep_separate() -> None:
    # 다른 이름 + 먼 좌표 → KEEP_SEPARATE → 후보 없음.
    feats = [
        _Stub("f1", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
        _Stub("f2", "전혀다른집", _c("129.0000", "35.1000"), _REST_CAT),
    ]
    assert find_sibling_candidates(feats) == []


def test_sibling_empty_and_single() -> None:
    assert find_sibling_candidates([]) == []
    assert find_sibling_candidates(
        [_Stub("f1", "행복식당", _c("127.0", "37.5"), _REST_CAT)]
    ) == []


def test_sibling_exclude_auto_merge() -> None:
    feats = [
        _Stub("f1", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
        _Stub("f2", "행복식당", _c("127.0000", "37.5000"), _REST_CAT),
    ]
    # auto_merge 후보 → include_auto_merge=False면 제외.
    assert find_sibling_candidates(feats, include_auto_merge=False) == []


@pytest.mark.parametrize("generator", ["cross", "sibling"])
@pytest.mark.parametrize(
    ("start", "end", "venue", "expected"),
    [
        ("2026-05-01", "2026-05-03", "종묘", "auto_merge"),
        ("2025-05-01", "2025-05-03", "종묘", None),
        # 겹치는 기간의 날짜 차이·장소 표기 차이는 사람 검토로 넘긴다(#1444 리뷰).
        ("2026-05-02", "2026-05-04", "종묘", "manual_review"),
        ("2026-05-01", "2026-05-03", "다른 행사장", "manual_review"),
        ("2026-05-08", "2026-05-08", "종묘", None),
        (None, None, "종묘", "manual_review"),
    ],
)
def test_event_occurrence_precedes_identical_name_and_location(
    generator: str, start: str | None, end: str | None, venue: str, expected: str | None,
) -> None:
    from datetime import date

    from kortravelmap.dto import EventDetail, Feature, FeatureKind

    def event(key: str, begins: str | None, ends: str | None, place: str) -> Feature:
        return Feature(
            feature_id=key, kind=FeatureKind.EVENT, name="우리들의 축제",
            coord=_c("126.994", "37.574"), category="01090000",
            marker_icon="star", marker_color="P-11",
            detail=EventDetail(feature_id=key,
                               starts_on=date.fromisoformat(begins) if begins else None,
                               ends_on=date.fromisoformat(ends) if ends else None,
                               venue_name=place),
        )

    a = event("f_event_a", "2026-05-01", "2026-05-03", "종묘")
    b = event("f_event_b", start, end, venue)
    for left, right in ((a, b), (b, a)):
        if generator == "cross":
            found = find_dedup_candidates([left], [right])
        else:
            found = find_sibling_candidates([left, right])
        assert [c.decision for c in found] == ([expected] if expected else [])
        if expected == "manual_review":
            assert len(find_dedup_candidates([left], [right], include_auto_merge=False)) == 1


# ── 큐 행 재채점(2026-11-30) — refresh가 다시 내보내지 않은 pending 행 ───────────

_BOOK = "02020000"
_ATTR = "01040000"
_SCORE = DedupAdmissionRule()


def test_reassess_category_change_drops_to_manual_review_band() -> None:
    """범주가 바뀐 북카페 쌍 — 99.96(auto_merge)이던 행이 80점, 수동 검토 제안이 된다."""
    a = _Stub("a", "최인아책방", _c("127.0285", "37.5240"), _BOOK)
    b = _Stub("b", "최인아책방", _c("127.0285", "37.5240"), _ATTR)
    got = reassess_queued_pair(a, b, rule=_SCORE)
    assert got.score == pytest.approx(0.80)
    assert got.category_score == 0.0
    assert got.verdict == "eligible"
    assert got.decision_reason == DedupDecision.MANUAL_REVIEW


def test_reassess_below_threshold_keeps_no_suggestion() -> None:
    """같은 이름의 먼 서점(범주도 다름) — 45점, 규칙 미달. 제안은 비워 기존 값을 두게 한다."""
    a = _Stub("a", "다시서점", _c("127.0285", "37.5240"), _BOOK)
    b = _Stub("b", "다시서점", _c("129.0756", "35.1796"), _ATTR)
    got = reassess_queued_pair(a, b, rule=_SCORE)
    assert got.score == pytest.approx(0.45)
    assert got.verdict == "below_threshold"
    assert got.decision_reason is None


def test_reassess_reapplies_radius_even_when_score_passes() -> None:
    """반경 규칙 쌍이 반경 밖으로 나가면 점수가 0.65를 넘어도 미달이다(리뷰 D2).

    같은 범주·같은 이름이면 거리와 무관하게 0.65(0.45 + 0.20)라 #1468이 반경으로 끊은 쌍이다.
    """
    a = _Stub("a", "달궁야영장", _c("127.0285", "37.5240"), "03060000")
    b = _Stub("b", "달궁야영장", _c("127.0285", "37.52794"), "03060000")  # 약 438 m
    inside = DedupAdmissionRule(match="score_or_same_name", max_distance_m=500.0)
    outside = DedupAdmissionRule(match="score_or_same_name", max_distance_m=300.0)
    assert reassess_queued_pair(a, b, rule=inside).verdict == "eligible"
    got = reassess_queued_pair(a, b, rule=outside)
    assert got.score >= 0.65
    assert got.verdict == "below_threshold"


def test_reassess_radius_rule_needs_both_coordinates() -> None:
    a = _Stub("a", "달궁야영장", _c("127.0285", "37.5240"), "03060000")
    b = _Stub("b", "달궁야영장", None, "03060000")
    rule = DedupAdmissionRule(match="score", max_distance_m=300.0)
    assert reassess_queued_pair(a, b, rule=rule).verdict == "below_threshold"


def test_reassess_same_name_rule_measures_radius_again() -> None:
    """이름 규칙 행은 반경 안에서만 이름 규칙을 다시 적용한다(리뷰 M2)."""
    a = _Stub("a", "다시서점", _c("127.0285", "37.5240"), _BOOK)
    near = _Stub("b", "다시서점", _c("127.0285", "37.5294"), _ATTR)  # 약 600 m
    far = _Stub("c", "다시서점", _c("127.0285", "37.5348"), _ATTR)  # 약 1,200 m
    rule = DedupAdmissionRule(match="same_name", max_distance_m=1000.0)
    got = reassess_queued_pair(a, near, rule=rule)
    assert got.score < 0.65
    assert (got.verdict, got.decision_reason) == ("eligible", SAME_NAME_REASON)
    assert reassess_queued_pair(a, far, rule=rule).verdict == "below_threshold"
    # 같은 이름 전용 규칙은 이름이 달라지면 점수와 무관하게 미달이다.
    renamed = _Stub("d", "다시책방", _c("127.0285", "37.5240"), _BOOK)
    assert reassess_queued_pair(a, renamed, rule=rule).verdict == "below_threshold"
    # 점수 규칙 행에는 이름 규칙을 새로 열어 주지 않는다.
    assert reassess_queued_pair(a, near, rule=_SCORE).verdict == "below_threshold"


def test_reassess_reapplies_include_auto_merge() -> None:
    """``include_auto_merge=False`` scope는 자동 병합 밴드 쌍을 올리지 않는다 — 재채점도 같다.

    다만 그것은 미달이 아니라 강한 중복이다 — ``below_threshold``("대개 거절")와 갈라
    ``auto_merge_band_excluded``로 낸다(#1591 N3). 제안은 비운다(그 규칙의 후보가 아니다).
    """
    a = _Stub("a", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)
    b = _Stub("b", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)
    assert reassess_queued_pair(a, b, rule=_SCORE).verdict == "eligible"
    no_auto = DedupAdmissionRule(include_auto_merge=False)
    got = reassess_queued_pair(a, b, rule=no_auto)
    assert got.verdict == "auto_merge_band_excluded"
    assert got.decision_reason is None


def test_reassess_auto_merge_band_needs_the_rule_otherwise_met() -> None:
    """밴드 제외 판정은 밴드만 빼면 규칙을 만족할 때뿐이다 — 반경 밖이면 그냥 미달이다."""
    a = _Stub("a", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)
    b = _Stub("b", "불국사", _c("129.3320", "35.7990"), _TEMPLE_CAT)  # 약 1 km
    near_only = DedupAdmissionRule(max_distance_m=300.0, include_auto_merge=False)
    assert reassess_queued_pair(a, b, rule=near_only).verdict == "below_threshold"
    # 수동 검토 밴드 점수면 밴드 제외 규칙에서도 적격이다.
    c = _Stub("c", "불국사", _c("129.3320", "35.7909"), _TEMPLE_CAT)  # 약 100 m
    band = DedupAdmissionRule(include_auto_merge=False)
    got = reassess_queued_pair(a, c, rule=band)
    assert 0.65 <= got.score < 0.85
    assert got.verdict == "eligible"


def test_reassess_route_overlap_rule_is_not_judged() -> None:
    """선형 겹침 후보는 선 geometry로 올라왔다 — 점 두 개로는 판정하지 않는다(점수는 매긴다)."""
    a = _Stub("a", "천왕봉 등산로", _c("127.7300", "35.3370"), "01020000", kind="route")
    b = _Stub("b", "천왕봉 탐방로", _c("127.7300", "35.3370"), "01020000", kind="route")
    queued = route_overlap_candidate(a, b, overlap_ratio=0.87)
    assert queued.reason is not None
    assert queued.reason.startswith(ROUTE_OVERLAP_REASON_PREFIX)
    got = reassess_queued_pair(a, b, rule=ROUTE_OVERLAP_RULE)
    assert got.verdict is None
    assert got.decision_reason is None
    assert got.score == queued.score


def test_reassess_without_recorded_rule_only_flags_certain_misses() -> None:
    """진입 규칙 기록이 없는 행(468 이전): 가장 너그러운 해석에서도 미달일 때만 미달이다."""
    a = _Stub("a", "가나다 서점", _c("127.0285", "37.5240"), _BOOK)
    unrelated = _Stub("b", "XYZ 카페", _c("129.0756", "35.1796"), _ATTR)
    assert reassess_queued_pair(a, unrelated, rule=None).verdict == "below_threshold"
    same = _Stub("c", "가나다 서점", _c("127.0285", "37.5240"), _ATTR)
    got = reassess_queued_pair(a, same, rule=None)
    assert got.verdict is None  # 반경·밴드를 몰라 적격이라 단정하지 않는다
    assert got.decision_reason is None


def test_reassess_kind_change_is_ineligible() -> None:
    a = _Stub("a", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT)
    b = _Stub("b", "불국사", _c("129.3320", "35.7900"), _TEMPLE_CAT, kind="event")
    got = reassess_queued_pair(a, b, rule=_SCORE)
    assert got.score == pytest.approx(1.0)
    assert got.verdict == "below_threshold"


def test_reassess_matches_candidate_scoring() -> None:
    """재채점 점수는 후보 생성과 같은 식·같은 반올림이다(F7이 같은 식으로 비교한다)."""
    a = _Stub("a", "해인사 장경판전", _c("128.0980", "35.8010"), _TEMPLE_CAT)
    b = _Stub("b", "해인사", _c("128.0985", "35.8012"), _TEMPLE_CAT)
    [cand] = find_dedup_candidates([a], [b])
    got = reassess_queued_pair(a, b, rule=_SCORE)
    assert (got.score, got.name_score, got.spatial_score, got.category_score) == (
        cand.score,
        cand.name_score,
        cand.spatial_score,
        cand.category_score,
    )
    assert got.verdict == "eligible"
    assert got.decision_reason == cand.decision


@pytest.mark.parametrize(
    "kwargs",
    [
        {"match": "same_name"},  # 이름 규칙은 반경이 필요하다
        {"match": "score", "max_distance_m": 0.0},
        {"match": "route_overlap", "max_distance_m": 300.0},
        {"match": "nearby"},
    ],
)
def test_admission_rule_rejects_shapes_the_queue_check_rejects(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="dedup 진입 규칙 아님|max_distance_m|반경"):
        DedupAdmissionRule(**kwargs)  # type: ignore[arg-type]
