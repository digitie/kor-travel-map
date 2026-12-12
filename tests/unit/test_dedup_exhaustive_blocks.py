"""탐색 반경 없는 dedup 비교의 정확 blocking은 전수 비교와 같은 후보를 낸다(2026-12-12).

``core.dedup._ExhaustiveBlocks``는 ``max_distance_m`` 없는 점수 비교에서 600 m 반경 안이거나
정규화 이름이 같은 쌍만 비교한다. 나머지 쌍은 점수 상한이 수동 검토 임계값(0.65) 밑이라 언제나
제외되기 때문이다. 이 시험은 blocking을 끈 전수 비교와 **같은 후보 목록(순서 포함)**을 내는지
여러 무작위 입력으로 대조한다 — 가지치기일 뿐 판정 규칙이 아니다.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from kortravelmap.core import dedup
from kortravelmap.core.dedup import find_dedup_candidates, find_sibling_candidates
from kortravelmap.dto import Coordinate
from kortravelmap.dto.address import Address

pytestmark = pytest.mark.unit


@dataclass(frozen=True)
class _F:
    feature_id: str
    name: str
    coord: Coordinate | None
    category: str
    kind: str = "place"
    detail: object = None
    address: Address = field(default_factory=Address)


_NAMES = [
    "부산타워",
    "부산 타워",
    "부산타워(본관)",
    "광안대교",
    "광안리해수욕장",
    "광안리 해수욕장",
    "용두산공원",
    "중앙공원",
    "중앙 공원",
    "타워",
    "",
    "경포해수욕장",
    "경포해변",
    # 긴 이름과 한 글자만 다른 이름 — 이름 점수가 1에 가장 가까운 비동일 쌍.
    "가" * 60,
    "가" * 59 + "나",
    "가" * 61,
]
# 0306은 하위 코드를 같은 범주로 접는다(category_similarity). 빈 범주도 섞는다.
_CATS = ["01050300", "01000000", "03060000", "03060100", "04020000", ""]
# 세 군집(부산·강릉·제주) — 군집 안은 반경 안팎이 섞이고 군집끼리는 수백 km다.
_CENTERS = [
    (Decimal("35.10"), Decimal("129.03")),
    (Decimal("37.80"), Decimal("128.90")),
    (Decimal("33.45"), Decimal("126.55")),
]


def _features(seed: int, prefix: str, count: int) -> list[_F]:
    rng = random.Random(seed)
    out: list[_F] = []
    for n in range(count):
        lat0, lon0 = rng.choice(_CENTERS)
        # 0~3 km 안에 흩는다 — 600 m 경계 양쪽에 고르게 걸린다.
        lat = lat0 + Decimal(rng.randint(0, 3000)) / Decimal(111_000)
        lon = lon0 + Decimal(rng.randint(0, 3000)) / Decimal(90_000)
        coord = None if n % 13 == 0 else Coordinate(lon=lon, lat=lat)
        kind = "route" if n % 29 == 0 else "place"
        out.append(_F(f"{prefix}{n}", rng.choice(_NAMES), coord, rng.choice(_CATS), kind))
    return out


def _brute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dedup._ExhaustiveBlocks, "build", classmethod(lambda cls, *_: None))


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("match", ["score", "score_or_proximity"])
@pytest.mark.parametrize("include_auto_merge", [True, False])
def test_blocked_pair_candidates_equal_the_exhaustive_comparison(
    monkeypatch: pytest.MonkeyPatch, seed: int, match: str, include_auto_merge: bool
) -> None:
    left = _features(seed, "a", 140)
    right = _features(seed + 100, "b", 160)

    blocked = find_dedup_candidates(
        left,
        right,
        include_auto_merge=include_auto_merge,
        match=match,  # type: ignore[arg-type]
    )
    with monkeypatch.context() as patch:
        _brute(patch)
        exhaustive = find_dedup_candidates(
            left,
            right,
            include_auto_merge=include_auto_merge,
            match=match,  # type: ignore[arg-type]
        )

    assert exhaustive, "시험 입력이 후보를 하나도 만들지 않으면 대조가 의미 없다"
    assert blocked == exhaustive


@pytest.mark.parametrize("seed", range(6))
def test_blocked_sibling_candidates_equal_the_exhaustive_comparison(
    monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    items = _features(seed, "s", 220)

    blocked = find_sibling_candidates(items)
    with monkeypatch.context() as patch:
        _brute(patch)
        exhaustive = find_sibling_candidates(items)

    assert exhaustive
    assert blocked == exhaustive


def test_far_apart_same_category_same_name_pair_is_still_found() -> None:
    # 같은 범주·같은 정규화 이름이면 거리와 무관하게 0.65다 — 이름 색인이 집는다.
    left = [_F("a", "부산 타워", Coordinate(lon=Decimal("129.03"), lat=Decimal("35.10")), "X")]
    right = [_F("b", "부산타워", Coordinate(lon=Decimal("126.55"), lat=Decimal("33.45")), "X")]

    (cand,) = find_dedup_candidates(left, right)

    assert (cand.feature_id_a, cand.feature_id_b) == ("a", "b")


def test_a_far_near_identical_long_name_is_not_a_candidate_either_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 한 글자만 다른 긴 이름은 이름 점수가 1보다 작아 반경 밖에서는 임계값에 못 미친다.
    busan = Coordinate(lon=Decimal("129.03"), lat=Decimal("35.10"))
    two_km_north = Coordinate(lon=Decimal("129.03"), lat=Decimal("35.12"))
    left = [_F("a", "가" * 60, busan, "X")]
    right = [_F("b", "가" * 59 + "나", two_km_north, "X")]

    assert find_dedup_candidates(left, right) == []
    _brute(monkeypatch)
    assert find_dedup_candidates(left, right) == []


def test_an_unprovable_bound_falls_back_to_the_exhaustive_comparison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 거리 감쇠가 바뀌어 반경 밖 거리 성분이 커지면 부등식이 서지 않는다 — 전수로 돈다.
    monkeypatch.setattr(dedup, "SPATIAL_DECAY_METERS", 1_000_000.0)
    assert dedup._ExhaustiveBlocks.build([], []) is None
    # 이름이 아주 길어도 근거가 서지 않는다.
    monkeypatch.undo()
    huge = _F("h", "가" * 50_000, None, "X")
    assert dedup._ExhaustiveBlocks.build([huge], []) is None
    assert dedup._ExhaustiveBlocks.build([], []) is not None
