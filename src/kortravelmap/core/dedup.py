"""``kortravelmap.core.dedup`` — cross-provider dedup 후보 생성 (ADR-016, SPRINT-3 §2.5).

서로 다른 provider의 같은 실세계 장소(예: knps ``cultural_resources``(사찰) ↔
krheritage ``temple``)를 ``score_pair``(ADR-016 Record Linkage)로 cross-score해
``manual_review``/``auto_merge`` 후보를 만든다. 본 모듈은 **순수 함수** (ADR-002
core 계층) — DB 의존 없음. 실제 ``ops.dedup_review_queue`` 적재는 적재
오케스트레이션(후속)이 본 결과를 받아 수행한다.

ADR 참조
--------
- ADR-002 — core 순수 함수 (stdlib/Protocol/scoring만)
- ADR-016 — Record Linkage 가중 점수 + 임계값 (``score_pair``/``classify_decision``)
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Final, Literal, Protocol, cast, runtime_checkable

from kortravelmap.core.events import compare_event_occurrences
from kortravelmap.core.scoring import (
    SPATIAL_DECAY_METERS,
    THRESHOLD_MANUAL,
    WEIGHT_CATEGORY,
    WEIGHT_NAME,
    WEIGHT_SPATIAL,
    DedupDecision,
    category_similarity,
    classify_decision,
    haversine_meters,
    name_similarity,
    normalize_kr_place_name,
    score_pair,
    spatial_similarity,
)
from kortravelmap.core.search_region import category_name_words, region_name_tokens
from kortravelmap.core.theme_attach import GENERIC_PLACE_NAMES
from kortravelmap.dto.address import Address

if TYPE_CHECKING:
    from kortravelmap.dto.coordinate import Coordinate

__all__ = [
    "DEDUP_MATCH_MODES",
    "DEDUP_RULE_NAMES",
    "DEDUP_SCORE_REGRESSION_POINTS",
    "PROXIMITY_RADIUS_M",
    "PROXIMITY_REASON_PREFIX",
    "ROUTE_OVERLAP_REASON_PREFIX",
    "ROUTE_OVERLAP_RULE",
    "REGION_PREFIX_MIN_REST",
    "SAME_NAME_REASON",
    "SAME_NAME_REGION_PREFIX_REASON",
    "DedupAdmissionRule",
    "DedupInput",
    "DedupCandidate",
    "DedupMatch",
    "DedupPoint",
    "DedupReassessment",
    "DedupRuleName",
    "DedupRuleVerdict",
    "find_dedup_candidates",
    "find_sibling_candidates",
    "place_name_keys",
    "reassess_queued_pair",
    "region_address",
    "route_overlap_candidate",
]

DEDUP_SCORE_REGRESSION_POINTS: Final[float] = 10.0
"""큐 점수(0~100)가 이만큼 이상 떨어지면 회귀로 본다 — 정합성 F7 WARN과 재채점·refresh upsert의
``regressions`` metadata가 같은 문턱을 쓴다."""

SAME_NAME_REASON: Final[str] = f"{DedupDecision.MANUAL_REVIEW}:same_name"
"""점수가 모자라도 정규화 이름이 같아 올린 후보의 ``decision_reason``(#1468)."""

SAME_NAME_REGION_PREFIX_REASON: Final[str] = f"{SAME_NAME_REASON}_region_prefix"
"""정규화 이름은 다르고 **자기 지역명 접두를 뗀 이름**이 같아 올린 후보의 ``decision_reason``
(T-DEDUP-MEDIA-HERITAGE — "도산서원" ↔ "안동 도산서원"). 규칙은 :func:`place_name_keys`."""

REGION_PREFIX_MIN_REST: Final[int] = 2
"""지역명 접두를 뗀 뒤 남아야 하는 최소 글자 수 — "안동역"의 "역", "중구청"의 "청"처럼 한 글자만
남는 이름은 떼지 않는다(``core.search_region``의 접미사 규칙과 같은 두 글자 문턱)."""

ROUTE_OVERLAP_REASON_PREFIX: Final[str] = f"{DedupDecision.MANUAL_REVIEW}:route_overlap="
"""선형 겹침으로 올린 후보의 ``decision_reason`` 접두어 — 뒤에 겹침 비율이 붙는다(#1468)."""

PROXIMITY_REASON_PREFIX: Final[str] = f"{DedupDecision.MANUAL_REVIEW}:proximity="
"""점수가 모자라도 같은 범주·근접 반경 안이라 올린 후보의 ``decision_reason`` 접두어 — 뒤에
거리(m)가 붙는다(``score_or_proximity``, ADR-129 결정 4 후속 — 해수욕장 "원천명+해변" 짝)."""

PROXIMITY_RADIUS_M: Final[float] = 600.0
"""``score_or_proximity``의 근접 반경(m) — 규칙 이름에 묶인 상수다. 큐 행의 ``max_distance_m``은 이
규칙에서 **후보 탐색(blocking) 반경**이고(없으면 전수 비교 — 점수 규칙과 같다), 근접 판정은 늘 이
상수로 한다. 그래서 재채점(``reassess_queued_pair``)이 행의 규칙 이름만으로 같은 판정을 다시 낸다.
근거(prod 2026-12-04 읽기 전용): 해양수산부 ↔ TourAPI 해수욕장 상호 최근접 짝 중 다른 후보가 없는
것이 500 m에서 49쌍(뚜렷한 오짝 2), 600 m에서 51쌍 — 늘어난 둘("옹암해수욕장" ↔ "장봉도
옹암해변" 501 m, "표선해비치" ↔ "표선해수욕장" 538 m)은 모두 같은 해수욕장이다. 서로 다른 지정
해수욕장끼리 최근접은 354 m라 반경만으로는 오짝이 생긴다 — 상호 최근접 거름이 그것을 막는다."""

DedupMatch = Literal["score", "same_name", "score_or_same_name", "score_or_proximity"]
"""점 후보의 판정 방식(#1468).

- ``score`` — ADR-016 점수가 ``THRESHOLD_MANUAL`` 이상인 쌍(기존 동작).
- ``same_name`` — 이름 키(:func:`place_name_keys` — 정규화 이름, 그리고 Feature 자기 주소의
  시도·시군구 이름 접두를 뗀 이름)가 하나라도 같은 쌍만. 점수와 무관하게 최소 ``manual_review``로
  올린다(예: 같은 이름의 휴양림·수목원 — 범주가 달라 점수 상한이 0.80이고 28 m 밖이면 0.65에
  못 미친다). 이 규칙은 큐에 올릴 뿐 점수(``score_pair``)를 바꾸지 않는다 — 접두를 떼서 같아진
  쌍이 자동 병합 밴드로 가지 않고, 기존 큐 점수·F7 회귀 감시도 그대로다.
- ``score_or_same_name`` — 둘 중 하나라도 맞으면.
- ``score_or_proximity`` — 점수 규칙(``max_distance_m``은 선택 — 후보 탐색 반경, 없으면 전수
  비교)에 더해, **이름과 무관하게** 범주가 같고(범주 묶음 — ``category_similarity`` 1.0) 근접 반경
  (:data:`PROXIMITY_RADIUS_M`) 안이면 최소 ``manual_review``로 올린다(ADR-129 결정 4 후속,
  T-BEACH-MERGE-OWNERSHIP). 지정 목록 원천과 관광 원천이 같은 장소를 다른 이름으로 싣는 범주용이다 —
  해수욕장 "경포해수욕장" ↔ "경포해변"은 이름 점수로 문턱에 못 미친다. 근접으로만 오른 후보는
  ``find_dedup_candidates``가 한 번 더 거른다: **두 쪽이 서로의 최근접(같은 범주 묶음·근접 반경
  안)이고, 어느 쪽에도 점수·같은 이름 후보가 없을 때만** 남긴다(같은 해안의 이웃 해수욕장 오짝을
  막는다 — 재채점은 쌍 단위라 이 거름은 다시 하지 않는다). 이름이 같으면 사유는 ``same_name``이다.
  점수는 바꾸지 않고 큐에 올릴 뿐이다(자동 병합 밴드로 올리지 않는다). 두 집합 비교 전용이다 —
  ``find_sibling_candidates``는 거부한다(한 집합 안 최근접은 정의가 다르다).
"""

DEDUP_MATCH_MODES: Final[frozenset[str]] = frozenset(
    {"score", "same_name", "score_or_same_name", "score_or_proximity"}
)

_EARTH_RADIUS_M: Final[float] = 6_371_000.0
"""``core.scoring.haversine_meters``와 같은 반지름 — 격자 칸 크기는 같은 거리 정의에서 낸다."""
_GRID_SLACK: Final[float] = 1.01
"""칸을 반경보다 1 % 넓힌다 — 부동소수 경계에서 반경 안 쌍이 두 칸 밖으로 밀리지 않게."""
#: 경도 1도 길이의 하한을 잡는 위도 — 한반도(33~39°N)보다 북쪽으로 잡아 격자 칸이 반경보다
#: 좁아지지 않게 한다(칸이 반경 이상이면 이웃 3×3 칸이 반경 원을 다 덮는다).
_GRID_LAT_BOUND_DEG: Final[float] = 45.0


@runtime_checkable
class DedupInput(Protocol):
    """dedup 후보 생성 입력 shape — ``Feature``가 그대로 만족.

    ``Feature``는 ``feature_id``/``name``/``coord``/``category``를 모두 가지므로
    추가 adapter 없이 직접 넘길 수 있다.
    """

    @property
    def feature_id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def coord(self) -> Coordinate | None: ...

    @property
    def category(self) -> str: ...

    @property
    def kind(self) -> str: ...

    @property
    def detail(self) -> object: ...

    @property
    def address(self) -> Address:
        """주소 — 이름 비교의 지역명 접두 규칙이 ``sido_name``·``sigungu_name``만 본다."""
        ...


@dataclass(frozen=True)
class DedupCandidate:
    """cross-provider 중복 후보 1쌍 (score + 결정 + 성분 점수).

    ``decision``은 ``DedupDecision`` 상수 (``auto_merge``/``manual_review``).
    ``ops.dedup_review_queue`` 적재 시 ``manual_review``만 운영자 검토 대상.
    """

    feature_id_a: str
    feature_id_b: str
    name_a: str
    name_b: str
    score: float
    decision: str
    name_score: float
    spatial_score: float
    category_score: float
    reason: str | None = None
    """큐 ``decision_reason``에 남길 설명. ``None``이면 ``decision``을 그대로 쓴다.

    점수 밖 규칙으로 올린 후보는 그 규칙을 적는다(``manual_review:same_name``,
    ``manual_review:route_overlap=0.87``) — 검토자가 왜 올랐는지 본다(#1468)."""


@dataclass(frozen=True)
class DedupPoint:
    """``DedupInput``을 만족하는 최소 값 객체 — 선형 겹침 후보처럼 repo가 쌍을 직접 찾을 때."""

    feature_id: str
    name: str
    coord: Coordinate | None
    category: str
    kind: str
    detail: object = None
    address: Address = field(default_factory=Address)


def route_overlap_candidate(
    a: DedupInput, b: DedupInput, *, overlap_ratio: float
) -> DedupCandidate:
    """선형 겹침으로 찾은 쌍 → ``manual_review`` 후보(#1468).

    점수 성분은 점 후보와 같은 식(``score_pair``)으로 둔다 — 큐의 ``total_score``를 F7
    (점수 회귀 감시)이 같은 식으로 다시 계산하기 때문이다. 겹침 비율은 ``reason``에 적는다.
    자동 병합하지 않는다: 같은 산의 다른 갈래도 버퍼 안에서 겹칠 수 있다.
    """
    if not 0.0 <= overlap_ratio <= 1.0:
        raise ValueError(f"overlap_ratio는 0~1이어야 한다: {overlap_ratio!r}")
    score = score_pair(
        name_a=a.name,
        name_b=b.name,
        coord_a=a.coord,
        coord_b=b.coord,
        cat_a={a.category},
        cat_b={b.category},
    )
    return DedupCandidate(
        feature_id_a=a.feature_id,
        feature_id_b=b.feature_id,
        name_a=a.name,
        name_b=b.name,
        score=round(score, 4),
        decision=DedupDecision.MANUAL_REVIEW,
        name_score=round(name_similarity(a.name, b.name), 4),
        spatial_score=round(spatial_similarity(a.coord, b.coord), 4),
        category_score=round(category_similarity({a.category}, {b.category}), 4),
        reason=f"{ROUTE_OVERLAP_REASON_PREFIX}{overlap_ratio:.2f}",
    )


def find_dedup_candidates(
    left: Iterable[DedupInput],
    right: Iterable[DedupInput],
    *,
    include_auto_merge: bool = True,
    max_distance_m: float | None = None,
    match: DedupMatch = "score",
) -> list[DedupCandidate]:
    """``left`` × ``right`` cross-score → 중복 후보 리스트 (점수 내림차순).

    같은 실세계 entity일 가능성이 있는 서로 다른 provider feature 쌍을 찾는다.
    ``KEEP_SEPARATE``(< THRESHOLD_MANUAL)는 제외. ``include_auto_merge=False``면
    ``manual_review`` 밴드만(``ops.dedup_review_queue`` 입주분) 반환.

    Parameters
    ----------
    left, right
        ``DedupInput`` (보통 두 provider의 feature 집합; 예: knps 사찰 / krheritage
        temple). 호출 측에서 종류(사찰/temple)로 미리 필터링해 넘긴다.
    include_auto_merge
        ``auto_merge``(>= THRESHOLD_AUTO) 후보 포함 여부. 기본 True.
    max_distance_m
        주어지면 두 좌표가 이 거리(m) 안인 쌍만 본다 — 좌표 격자로 blocking해 비교 수를
        줄이고, 같은 범주·같은 이름이면 거리와 무관하게 0.65가 되는 전국 동명 쌍(체인점 등)을
        끊는다. 좌표가 없는 feature는 이때 비교하지 않는다(#1468).
    match
        ``DedupMatch`` — ``score``(기본)·``same_name``·``score_or_same_name``·
        ``score_or_proximity``(근접 반경은 상수 :data:`PROXIMITY_RADIUS_M`, ``max_distance_m``은
        선택 — 점수 규칙의 탐색 반경).

    Returns
    -------
    list[DedupCandidate]
        score 내림차순. 각 후보는 성분 점수(name/spatial/category) 동봉 →
        운영자 검토·디버깅 용이.

    Notes
    -----
    ``max_distance_m``가 없으면 결과는 전수 비교(O(len(left) × len(right)))와 **같고**, 비교는
    :class:`_ExhaustiveBlocks`가 고른 쌍(정확 blocking 반경 안이거나 정규화 이름이 같은 쌍)만
    한다 — 나머지 쌍은 점수 상한이 수동 검토 임계값 밑이라 언제나 제외되기 때문이다. 있으면 격자
    3×3 이웃 칸만 본다.
    """
    if match not in DEDUP_MATCH_MODES:
        raise ValueError(f"dedup match 방식 아님: {match!r}")
    if max_distance_m is not None and not max_distance_m > 0:
        raise ValueError("max_distance_m은 0보다 커야 한다")
    if match not in ("score", "score_or_proximity") and max_distance_m is None:
        # 이름만 같으면 올리는 방식에 거리 상한이 없으면 전국 동명 시설이 전부 쌍이 된다.
        # 근접 규칙은 반경이 상수(PROXIMITY_RADIUS_M)라 탐색 반경이 없어도 된다.
        raise ValueError(f"match={match!r}에는 max_distance_m이 필요하다")
    if match == "score_or_proximity" or max_distance_m is None:
        # 근접 거름과 전수 blocking이 두 집합을 한 번 더 본다.
        left, right = list(left), list(right)
    candidates: list[DedupCandidate] = []
    if max_distance_m is None:
        right_list = cast("list[DedupInput]", right)
        blocks = _ExhaustiveBlocks.build(right_list, cast("list[DedupInput]", left))
        for a in left:
            others = right_list if blocks is None else blocks.reachable(a)
            for b in others:
                cand = _score_candidate(
                    a, b, include_auto_merge=include_auto_merge, match=match
                )
                if cand is not None:
                    candidates.append(cand)
    else:
        grid = _CoordGrid(right, max_distance_m)
        for a in left:
            if a.coord is None:
                continue
            for b in grid.near(a.coord):
                cand = _score_candidate(
                    a, b, include_auto_merge=include_auto_merge, match=match
                )
                if cand is not None:
                    candidates.append(cand)
    if match == "score_or_proximity":
        candidates = _keep_mutual_nearest_proximity(candidates, left, right)
    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates


def _nearest_by_id(
    items: Iterable[DedupInput], others: list[DedupInput]
) -> dict[str, tuple[float, str]]:
    """``items``마다 ``others`` 중 같은 범주 묶음·근접 반경 안 최근접(거리, id). 동률은 id 순."""
    grid = _CoordGrid(others, PROXIMITY_RADIUS_M)
    nearest: dict[str, tuple[float, str]] = {}
    for item in items:
        if item.coord is None:
            continue
        for other in grid.near(item.coord):
            distance = _proximity_distance(item, other)
            if distance is None:
                continue
            best = nearest.get(item.feature_id)
            if best is None or (distance, other.feature_id) < best:
                nearest[item.feature_id] = (distance, other.feature_id)
    return nearest


def _keep_mutual_nearest_proximity(
    candidates: list[DedupCandidate], left: Iterable[DedupInput], right: Iterable[DedupInput]
) -> list[DedupCandidate]:
    """근접 사유(``proximity=``)로만 오른 후보를 거른다.

    상호 최근접이고 두 쪽 모두 다른 후보가 없을 때만 남긴다.

    "다른 후보"는 이번 비교의 점수·같은 이름 후보다(그 쪽은 이미 짝이 있다). 근접 사유가 아닌 후보는
    그대로 둔다.
    """
    left_list, right_list = list(left), list(right)
    by_left = _nearest_by_id(left_list, right_list)
    by_right = _nearest_by_id(right_list, left_list)
    paired: set[str] = set()
    for cand in candidates:
        if not (cand.reason or "").startswith(PROXIMITY_REASON_PREFIX):
            paired.update((cand.feature_id_a, cand.feature_id_b))
    kept: list[DedupCandidate] = []
    for cand in candidates:
        if (cand.reason or "").startswith(PROXIMITY_REASON_PREFIX) and (
            cand.feature_id_a in paired
            or cand.feature_id_b in paired
            or by_left.get(cand.feature_id_a, (0.0, ""))[1] != cand.feature_id_b
            or by_right.get(cand.feature_id_b, (0.0, ""))[1] != cand.feature_id_a
        ):
            continue
        kept.append(cand)
    return kept


class _CoordGrid:
    """반경 ``radius_m`` 이웃 조회용 위경도 격자. 칸 한 변이 반경 이상이라 3×3 칸이 원을 덮는다."""

    def __init__(self, items: Iterable[DedupInput], radius_m: float) -> None:
        self._radius_m = radius_m
        # 위도 1칸 = 반경(+여유)에 해당하는 중심각. 경도 칸은 45°N에서의 같은 거리라 그보다
        # 남쪽(한반도)에서는 반경보다 넓다.
        self._lat_step = math.degrees(radius_m * _GRID_SLACK / _EARTH_RADIUS_M)
        self._lon_step = self._lat_step / math.cos(math.radians(_GRID_LAT_BOUND_DEG))
        self._cells: dict[tuple[int, int], list[DedupInput]] = defaultdict(list)
        self._index_cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for index, item in enumerate(items):
            if item.coord is not None:
                key = self._key(item.coord)
                self._cells[key].append(item)
                self._index_cells[key].append(index)

    def near_indices(self, coord: Coordinate) -> Iterable[int]:
        """반경 안 항목의 입력 순서 index(칸 순서대로 — 정렬은 호출자가 한다)."""
        lat_key, lon_key = self._key(coord)
        for d_lat in (-1, 0, 1):
            for d_lon in (-1, 0, 1):
                key = (lat_key + d_lat, lon_key + d_lon)
                for item, index in zip(
                    self._cells.get(key, ()), self._index_cells.get(key, ()), strict=True
                ):
                    if item.coord is not None and (
                        haversine_meters(coord, item.coord) <= self._radius_m
                    ):
                        yield index

    def _key(self, coord: Coordinate) -> tuple[int, int]:
        return (
            math.floor(float(coord.lat) / self._lat_step),
            math.floor(float(coord.lon) / self._lon_step),
        )

    def near(self, coord: Coordinate) -> Iterable[DedupInput]:
        lat_key, lon_key = self._key(coord)
        for d_lat in (-1, 0, 1):
            for d_lon in (-1, 0, 1):
                for item in self._cells.get((lat_key + d_lat, lon_key + d_lon), ()):
                    if item.coord is not None and (
                        haversine_meters(coord, item.coord) <= self._radius_m
                    ):
                        yield item


_EXHAUSTIVE_BLOCK_RADIUS_M: Final[float] = PROXIMITY_RADIUS_M
"""탐색 반경 없는 점수 비교(전수 비교)의 **정확한** blocking 반경(m) — 근접 규칙 반경과 같다.

전수 비교의 결과를 바꾸지 않고 비교 수만 줄인다(2026-12-12 n150: ``refresh_dedup_candidates``가
날마다 2,780초, 그중 TourAPI 1만 건 × MCST 4만 건 한 쌍이 비교 4억 회였다). 점수는
``0.45·이름 + 0.35·거리 + 0.20·범주``이고(범주는 한 값끼리라 0 또는 1, 이름 ≤ 1) 임계값은 0.65다.
이 반경 밖(또는 한쪽 좌표 없음)이면 거리 성분은 ``0.35·exp(-600/50)`` ≈ 2.2e-6 이하라:

- 정규화 이름이 다르면 Jaro-Winkler는 1보다 적어도 ``0.2 / 긴 이름 길이``만큼 작다(Jaro의 세
  항 중 하나가 ``1/길이``만큼 모자라고, Winkler 접두 보정은 모자람의 60 %를 남긴다). 그래서
  점수 상한이 ``0.65 − 0.45·0.2/길이 + 2.2e-6``로 임계값 밑이다(이름이 2만 자보다 짧으면 —
  :meth:`_ExhaustiveBlocks.build`가 길이를 확인하고 아니면 전수로 돈다).
- 정규화 이름이 비면 이름 성분이 0이라 상한이 0.20 남짓이다.
- 근접 규칙(``score_or_proximity``)도 이 반경(600 m) 안만 본다.

그래서 이 반경 안이거나 정규화 이름이 같은 쌍만 비교해도 후보 목록은 전수 비교와 같다(같은 순서 —
``tests/unit/test_dedup_exhaustive_blocks.py``가 전수 비교와 대조한다)."""


class _ExhaustiveBlocks:
    """전수 비교(탐색 반경 없음)에서 후보가 될 수 있는 오른쪽 항목만 고른다(결과는 전수와 같다).

    :data:`_EXHAUSTIVE_BLOCK_RADIUS_M` 반경 격자 + 정규화 이름 색인의 합집합이다. 입력 순서
    index를 오름차순으로 돌려준다 — 전수 비교의 순회 순서(왼쪽 하나에 오른쪽을 입력 순으로)와
    같아야 같은 점수의 후보가 같은 순서로 남는다(정렬은 안정 정렬이다).
    """

    def __init__(self, items: Sequence[DedupInput]) -> None:
        self._items = items
        self._grid = _CoordGrid(items, _EXHAUSTIVE_BLOCK_RADIUS_M)
        self._by_name: dict[str, list[int]] = defaultdict(list)
        for index, item in enumerate(items):
            key = normalize_kr_place_name(item.name)
            if key:
                self._by_name[key].append(index)

    @classmethod
    def build(
        cls, items: Sequence[DedupInput], others: Iterable[DedupInput]
    ) -> _ExhaustiveBlocks | None:
        """``items``(오른쪽) 색인. 반경 밖 쌍을 버리는 근거가 서지 않으면 ``None``(전수 비교).

        근거는 :data:`_EXHAUSTIVE_BLOCK_RADIUS_M` 설명의 부등식이다. 가중치·임계값·이름 길이를
        그 자리에서 다시 넣어 확인한다 — 상수가 바뀌어 부등식이 깨지면 조용히 후보를 잃지 않고
        전수로 돈다.
        """
        longest = max(
            (len(normalize_kr_place_name(item.name)) for item in (*items, *others)),
            default=0,
        )
        far_spatial = math.exp(-_EXHAUSTIVE_BLOCK_RADIUS_M / SPATIAL_DECAY_METERS)
        name_gap = 0.2 / max(longest, 1)
        different_name_bound = (
            WEIGHT_NAME * (1.0 - name_gap) + WEIGHT_SPATIAL * far_spatial + WEIGHT_CATEGORY
        )
        empty_name_bound = WEIGHT_SPATIAL * far_spatial + WEIGHT_CATEGORY
        # 부동소수 여유(1e-9)를 두고 엄격히 밑이어야 한다.
        if max(different_name_bound, empty_name_bound) >= THRESHOLD_MANUAL - 1e-9:
            return None
        if PROXIMITY_RADIUS_M > _EXHAUSTIVE_BLOCK_RADIUS_M:
            return None
        return cls(items)

    def reachable_indices(self, item: DedupInput) -> list[int]:
        """``item``과 후보가 될 수 있는 항목의 index(오름차순, 중복 없음)."""
        found: set[int] = set()
        if item.coord is not None:
            found.update(self._grid.near_indices(item.coord))
        key = normalize_kr_place_name(item.name)
        if key:
            found.update(self._by_name.get(key, ()))
        return sorted(found)

    def reachable(self, item: DedupInput) -> list[DedupInput]:
        return [self._items[index] for index in self.reachable_indices(item)]


@lru_cache(maxsize=262_144)
def _name_keys(name: str, sido_name: str | None, sigungu_name: str | None) -> frozenset[str]:
    norm = normalize_kr_place_name(name)
    if not norm:
        return frozenset()
    prefixes = {
        key
        for key in (normalize_kr_place_name(t) for t in region_name_tokens(sido_name, sigungu_name))
        if key
    }
    generic = _generic_remainders()
    keys = {norm}
    frontier = [norm]
    while frontier:
        current = frontier.pop()
        for prefix in prefixes:
            if not current.startswith(prefix):
                continue
            rest = current[len(prefix) :]
            if (
                len(rest) < REGION_PREFIX_MIN_REST
                or rest in generic
                # 지역 낱말이 이어지는 자리에서 자르지 않는다 — "안동시청"을 "안동" + "시청"으로,
                # "강남구청"을 "강남" + "구청"으로 떼면 시설 종류만 남는다.
                or (prefix + rest[0] in prefixes and len(rest) - 1 < REGION_PREFIX_MIN_REST)
            ):
                continue
            if rest not in keys:
                keys.add(rest)
                frontier.append(rest)
    return frozenset(keys)


@lru_cache(maxsize=1)
def _generic_remainders() -> frozenset[str]:
    """접두를 떼고 이것만 남으면 떼지 않는 일반 낱말 — 분류 이름과 붙임 엔진의 일반명.

    "경기도박물관"·"용인시박물관"이 모두 "박물관"이 되어 같은 이름으로 묶이지 않게 한다. 표는 새로
    만들지 않는다: 분류 체계 이름(``core.search_region.category_name_words``)과 ADR-121 붙임 규칙의
    일반명(``core.theme_attach.GENERIC_PLACE_NAMES``)이다.
    """
    words = {*category_name_words(), *GENERIC_PLACE_NAMES}
    return frozenset(key for key in (normalize_kr_place_name(w) for w in words) if key)


def region_address(sido_name: str | None, sigungu_name: str | None) -> Address:
    """DB 행의 시도·시군구 이름 → dedup 입력 ``address``(그 두 칸만 채운다).

    refresh 읽기(``infra.dedup_refresh_repo``)와 재채점 읽기(``infra.dedup_repo``)가 같은 모양을
    만든다 — 재채점이 refresh와 같은 이름 키로 판정하게.
    """
    return Address(sido_name=sido_name or None, sigungu_name=sigungu_name or None)


def place_name_keys(item: DedupInput) -> frozenset[str]:
    """같은 이름 판정에 쓰는 이름 키 — 정규화 이름과, 자기 지역명 접두를 뗀 이름들.

    지역명 접두는 **그 Feature 주소의** 시도·시군구 이름에서 나온 토큰
    (``core.search_region.region_name_tokens`` — 검색 지역 해석과 같은 표)만 뗀다. "안동 도산서원"은
    안동시에 있을 때만 "도산서원" 키를 얻고, 영주시에 있는 "안동 도산서원"은 얻지 못한다. 공백 없는
    "영주소수서원"도 정규화 뒤 앞부분 비교라 같다. 접두가 여럿이면("경북 안동 도산서원") 차례로
    뗀다. 떼지 않는 경우: 남는 이름이 :data:`REGION_PREFIX_MIN_REST` 글자보다 짧을 때("안동역"),
    분류 이름·일반명 하나뿐일 때("경기도박물관" → "박물관"), 지역 낱말의 접미사 뒤에 한 글자만 남을
    때("안동시청"을 "안동" + "시청"으로). 주소에 시도·시군구 이름이 없으면 정규화 이름 하나뿐이다
    (종전 규칙).
    """
    address = item.address
    return _name_keys(item.name, address.sido_name, address.sigungu_name)


def _same_name(a: DedupInput, b: DedupInput) -> str | None:
    """같은 이름이면 큐에 남길 ``decision_reason``, 아니면 ``None``.

    정규화 이름이 같으면 :data:`SAME_NAME_REASON`, 그것은 다르고 지역명 접두를 뗀 키가 겹치면
    :data:`SAME_NAME_REGION_PREFIX_REASON` — 검토자가 어느 규칙으로 올랐는지 본다.
    """
    norm_a = normalize_kr_place_name(a.name)
    if not norm_a:
        return None
    if norm_a == normalize_kr_place_name(b.name):
        return SAME_NAME_REASON
    if place_name_keys(a) & place_name_keys(b):
        return SAME_NAME_REGION_PREFIX_REASON
    return None


def _proximity_distance(a: DedupInput, b: DedupInput) -> float | None:
    """같은 범주 묶음이고 두 좌표가 :data:`PROXIMITY_RADIUS_M` 안이면 그 거리(m).

    아니면 ``None``.
    """
    if a.coord is None or b.coord is None:
        return None
    if category_similarity({a.category}, {b.category}) < 1.0:
        return None
    distance = haversine_meters(a.coord, b.coord)
    return distance if distance <= PROXIMITY_RADIUS_M else None


def _score_candidate(
    a: DedupInput,
    b: DedupInput,
    *,
    include_auto_merge: bool,
    match: DedupMatch = "score",
) -> DedupCandidate | None:
    """한 쌍(a, b)을 score → ``DedupCandidate`` 또는 제외 시 ``None``.

    ``match="score"``면 ``KEEP_SEPARATE``(< THRESHOLD_MANUAL)는 ``None``.
    ``same_name``류는 정규화 이름이 같은 쌍을 점수와 무관하게 최소 ``manual_review``로
    올린다. ``include_auto_merge=False``면 ``auto_merge`` 밴드도 ``None``.
    """
    if a.kind != b.kind:
        return None
    proximity_m = _proximity_distance(a, b) if match == "score_or_proximity" else None
    occurrence = compare_event_occurrences(a.detail, b.detail) if a.kind == "event" else "same"
    if occurrence == "different":
        return None
    same_name_reason = (
        _same_name(a, b) if match in ("same_name", "score_or_same_name") else None
    )
    same_name = same_name_reason is not None
    if match == "same_name" and not same_name:
        return None
    if not same_name and proximity_m is None:
        # 이름 유사도(가장 비싼 성분)를 부르기 전에 상한으로 거른다 — 이름이 완전히 같다고
        # 쳐도 수동 검토 임계값에 못 미치면 결과는 KEEP_SEPARATE다(가지치기일 뿐 판정은 같다,
        # #1459). 식은 ``score_pair``와 같은 순서·같은 가중치라 부동소수 결과도 같다.
        spatial = spatial_similarity(a.coord, b.coord)
        category = category_similarity({a.category}, {b.category})
        bound = WEIGHT_NAME * 1.0 + WEIGHT_SPATIAL * spatial + WEIGHT_CATEGORY * category
        if bound < THRESHOLD_MANUAL:
            return None
    score = score_pair(
        name_a=a.name,
        name_b=b.name,
        coord_a=a.coord,
        coord_b=b.coord,
        cat_a={a.category},
        cat_b={b.category},
    )
    decision = classify_decision(score)
    reason: str | None = None
    if decision == DedupDecision.KEEP_SEPARATE and proximity_m is not None:
        # 이름이 같으면 이름 사유가 앞선다(검토자에게 더 강한 근거).
        decision = DedupDecision.MANUAL_REVIEW
        reason = _same_name(a, b) or f"{PROXIMITY_REASON_PREFIX}{proximity_m:.0f}m"
    if decision == DedupDecision.KEEP_SEPARATE:
        if same_name_reason is None:
            return None
        decision = DedupDecision.MANUAL_REVIEW
        reason = same_name_reason
    elif same_name_reason == SAME_NAME_REGION_PREFIX_REASON and match == "same_name":
        # 접두를 떼서 같아진 이름으로만 들어온 쌍은 큐에 올릴 뿐이다(소유자 결정) — 같은 범주의
        # 가까운 쌍("기장 중앙공원" ↔ "중앙공원" 0 m)이 점수로 자동 병합 밴드여도 수동 검토로 둔다.
        # ``score_or_same_name``에서 점수가 문턱을 넘은 쌍은 점수 규칙이 올린 것이라 그대로다.
        decision = DedupDecision.MANUAL_REVIEW
        reason = same_name_reason
    if decision == DedupDecision.AUTO_MERGE and occurrence == "unknown":
        decision = DedupDecision.MANUAL_REVIEW
    if decision == DedupDecision.AUTO_MERGE and not include_auto_merge:
        return None
    return DedupCandidate(
        feature_id_a=a.feature_id,
        feature_id_b=b.feature_id,
        name_a=a.name,
        name_b=b.name,
        score=round(score, 4),
        decision=decision,
        name_score=round(name_similarity(a.name, b.name), 4),
        spatial_score=round(spatial_similarity(a.coord, b.coord), 4),
        category_score=round(category_similarity({a.category}, {b.category}), 4),
        reason=reason,
    )


def find_sibling_candidates(
    features: Iterable[DedupInput],
    *,
    include_auto_merge: bool = True,
    max_distance_m: float | None = None,
    match: DedupMatch = "score",
) -> list[DedupCandidate]:
    """**같은 집합 내** 중복 후보 (within-set pairwise) — MOIS 자기 sibling·같은 dataset 안 중복.

    하나의 provider/dataset 안에서 같은 실세계 장소가 두 행으로 등록된 경우(예: MOIS
    ``general_restaurants`` ↔ ``tourist_restaurants``, 표준데이터 도시공원을 두 기관이 다른 번호로
    실은 행)를 찾는다. ``find_dedup_candidates``가 두 집합 cross-product인 것과 달리, 본 함수는 한
    집합의 **고유 쌍**만 score한다 — self-pair(같은 feature_id)와 대칭 중복(b,a)을 제외.

    Parameters
    ----------
    features
        같은 dataset의 ``DedupInput`` 집합 (``Feature``가 그대로 만족). 동일
        ``feature_id``가 중복으로 들어와도 self-pair는 건너뛴다.
    include_auto_merge
        ``auto_merge`` 후보 포함 여부 (기본 True).
    max_distance_m
        주어지면 이 거리(m) 안인 쌍만 본다(좌표 격자 blocking — 수천 건 dataset을 O(n²)으로 돌지
        않는다). 좌표가 없는 feature는 이때 비교하지 않는다. ``match``가 ``score``가 아니면 필수다.
    match
        ``DedupMatch`` — :func:`find_dedup_candidates`와 같다.

    Returns
    -------
    list[DedupCandidate]
        score 내림차순. ``feature_id_a``/``_b``는 입력 순서를 따른다.

    Notes
    -----
    ``max_distance_m``가 없으면 결과는 전수 비교(O(n²/2))와 같고, 비교는
    :class:`_ExhaustiveBlocks`가 고른 쌍만 한다(:func:`find_dedup_candidates`와 같은 근거).
    """
    if match not in DEDUP_MATCH_MODES:
        raise ValueError(f"dedup match 방식 아님: {match!r}")
    if max_distance_m is not None and not max_distance_m > 0:
        raise ValueError("max_distance_m은 0보다 커야 한다")
    if match == "score_or_proximity":
        raise ValueError("score_or_proximity는 두 집합 비교 전용이다(find_dedup_candidates)")
    if match != "score" and max_distance_m is None:
        raise ValueError(f"match={match!r}에는 max_distance_m이 필요하다")
    items = list(features)
    candidates: list[DedupCandidate] = []
    if max_distance_m is None:
        blocks = _ExhaustiveBlocks.build(items, items)
        for i in range(len(items)):
            a = items[i]
            later = (
                range(i + 1, len(items))
                if blocks is None
                else (j for j in blocks.reachable_indices(a) if j > i)
            )
            for j in later:
                b = items[j]
                if a.feature_id == b.feature_id:
                    continue  # self-pair (중복 입력) 제외
                cand = _score_candidate(a, b, include_auto_merge=include_auto_merge, match=match)
                if cand is not None:
                    candidates.append(cand)
    else:
        order = {id(item): index for index, item in enumerate(items)}
        grid = _CoordGrid(items, max_distance_m)
        for a in items:
            if a.coord is None:
                continue
            for b in grid.near(a.coord):
                # 고유 쌍만 — 입력 순서가 앞선 쪽이 a다(대칭 중복·self-pair 제외).
                if order[id(b)] <= order[id(a)] or a.feature_id == b.feature_id:
                    continue
                cand = _score_candidate(a, b, include_auto_merge=include_auto_merge, match=match)
                if cand is not None:
                    candidates.append(cand)
    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates


DedupRuleName = Literal[
    "score", "same_name", "score_or_same_name", "score_or_proximity", "route_overlap"
]
"""큐 행이 올라온 진입 규칙(``ops.dedup_review_queue.match_rule``, alembic 468).

점 후보는 refresh 쌍 설정의 ``DedupMatch`` 그대로(``score``·``same_name``·``score_or_same_name``·
``score_or_proximity``),
선형 겹침 후보는 ``route_overlap``이다."""

DEDUP_RULE_NAMES: Final[frozenset[str]] = frozenset(
    {"score", "same_name", "score_or_same_name", "score_or_proximity", "route_overlap"}
)


@dataclass(frozen=True)
class DedupAdmissionRule:
    """후보를 큐에 올린 scope 규칙 — upsert가 행에 남기고 재채점이 그대로 다시 적용한다.

    ``match``·``max_distance_m``·``include_auto_merge``는 refresh 쌍 설정
    (``find_dedup_candidates``의 같은 이름 인자)과 같은 뜻이다. ``route_overlap``은 선 geometry
    규칙이라 반경·밴드 인자를 갖지 않는다(``ck_dedup_review_queue_ck_dedup_admission_rule``).
    """

    match: DedupRuleName = "score"
    max_distance_m: float | None = None
    include_auto_merge: bool = True

    def __post_init__(self) -> None:
        if self.match not in DEDUP_RULE_NAMES:
            raise ValueError(f"dedup 진입 규칙 아님: {self.match!r}")
        if self.max_distance_m is not None and not self.max_distance_m > 0:
            raise ValueError("max_distance_m은 0보다 커야 한다")
        if self.match == "route_overlap" and self.max_distance_m is not None:
            raise ValueError("route_overlap 규칙은 반경을 갖지 않는다")
        if self.match in ("same_name", "score_or_same_name") and self.max_distance_m is None:
            # find_dedup_candidates와 같은 제약 — 반경 없는 이름 규칙은 전국 동명 쌍이 된다.
            # score_or_proximity의 근접 반경은 상수(PROXIMITY_RADIUS_M)라 max_distance_m은
            # 탐색 반경(선택)이다.
            raise ValueError(f"match={self.match!r}에는 max_distance_m이 필요하다")


ROUTE_OVERLAP_RULE: Final[DedupAdmissionRule] = DedupAdmissionRule(match="route_overlap")
"""선형 겹침 후보(``route_overlap_candidate``)의 진입 규칙."""


DedupRuleVerdict = Literal["eligible", "below_threshold", "auto_merge_band_excluded"]
"""큐 행 1쌍이 지금 데이터로 그 행의 진입 규칙을 만족하는가(``DedupReassessment.verdict``).

- ``eligible`` — 만족한다.
- ``below_threshold`` — 미달이다: 점수 문턱 아래(이름 규칙도 없음), 이름 규칙 행인데 이름이 달라짐,
  반경 밖(또는 반경 규칙인데 좌표가 없음), 종류가 달라짐, 행사 회차가 다름이 증명됨.
- ``auto_merge_band_excluded`` — 점수가 자동 병합 밴드(``THRESHOLD_AUTO`` 이상)로 올랐는데 그 행의
  규칙이 ``include_auto_merge=False``라 그 규칙으로는 큐에 오르지 않는다. 미달이 아니라 **강한
  중복**이다 — ``below_threshold``와 섞으면 "대개 거절" 안내가 강한 중복을 거절로 이끈다(#1591 N3).
"""


@dataclass(frozen=True)
class DedupReassessment:
    """큐에 이미 있는 후보 1쌍을 **지금** 데이터로 다시 매긴 결과(2026-11-30).

    점수 성분은 후보를 만들 때와 같은 식(``score_pair``·성분 함수, 소수 넷째 자리)이다.
    ``verdict``는 그 쌍이 지금도 그 행의 진입 규칙(``DedupAdmissionRule``)을 만족하는가다
    (``DedupRuleVerdict``). ``eligible``일 때만 ``decision_reason``이 지금 규칙의 제안이다
    (``auto_merge``가 수동 검토 밴드로 내려왔으면 ``manual_review``) — 그 밖에는 ``None``이고
    호출자는 큐의 기존 값을 둔다.

    ``verdict``가 ``None``이면 판정할 수 없다. 선형 겹침 규칙은 선 geometry로 올라왔고 점 두 개로는
    다시 볼 수 없다. 진입 규칙 기록이 없는 행(468 이전)은 가장 너그러운 해석에서도 미달일 때만
    ``below_threshold``다.
    """

    score: float
    name_score: float
    spatial_score: float
    category_score: float
    verdict: DedupRuleVerdict | None
    decision_reason: str | None


#: 진입 규칙 기록이 없는 행(468 이전)에 쓰는 가장 너그러운 해석 — 이 해석에서도 미달이면 어떤
#: scope 규칙에서도 미달이다(반경·밴드는 더 좁힐 뿐이다). 통과하면 판정하지 않는다(``None``).
_PERMISSIVE_RULE: Final[DedupAdmissionRule] = DedupAdmissionRule(
    match="score_or_same_name", max_distance_m=math.inf
)


def _meets_rule(a: DedupInput, b: DedupInput, rule: DedupAdmissionRule) -> DedupCandidate | None:
    """refresh가 이 규칙으로 이 쌍을 다시 내보낼까 — 내보내면 그 후보, 아니면 ``None``."""
    radius = rule.max_distance_m
    # find_dedup_candidates의 반경 경로와 같다 — 좌표가 없는 Feature는 비교하지 않고, 거리는
    # 격자 이웃 판정과 같은 haversine으로 잰다.
    if (
        radius is not None
        and not math.isinf(radius)
        and (a.coord is None or b.coord is None or haversine_meters(a.coord, b.coord) > radius)
    ):
        return None
    match: DedupMatch = "score" if rule.match == "route_overlap" else rule.match
    return _score_candidate(a, b, include_auto_merge=rule.include_auto_merge, match=match)


def _excluded_only_by_auto_merge_band(
    a: DedupInput, b: DedupInput, rule: DedupAdmissionRule | None
) -> bool:
    """규칙이 자동 병합 밴드를 빼서만 미달인가 — 밴드를 넣으면 ``auto_merge`` 후보가 된다."""
    if rule is None or rule.include_auto_merge:
        return False
    widened = _meets_rule(a, b, replace(rule, include_auto_merge=True))
    return widened is not None and widened.decision == DedupDecision.AUTO_MERGE


def reassess_queued_pair(
    a: DedupInput, b: DedupInput, *, rule: DedupAdmissionRule | None
) -> DedupReassessment:
    """큐 행 1쌍을 현재 Feature 값으로 다시 매긴다 — refresh가 다시 내보내지 않은 pending 행용.

    판정은 그 행이 올라온 진입 규칙을 그대로 다시 적용한다: refresh 후보 생성
    (``find_dedup_candidates`` → ``_score_candidate``)과 같은 ``match``·같은 반경(haversine)·같은
    ``include_auto_merge``다. refresh와 다른 것은 **scope**(어느 provider·dataset·범주 쌍인가)
    하나다 — 재채점은 이 쌍이 아직 그 scope 안에 있는지 보지 않는다. scope 밖으로 나간 쌍도
    두 Feature가 여전히 dedup 대상이면 관리자가 판정할 중복 후보이기 때문이다(그래서 닫지 않는다).

    ``rule``이 ``None``이면(진입 규칙 기록 전 행) ``_PERMISSIVE_RULE``로 미달만 가린다.
    """
    verdict: DedupRuleVerdict | None
    suggestion: str | None = None
    if rule is not None and rule.match == "route_overlap":
        verdict = None
    else:
        candidate = _meets_rule(a, b, rule or _PERMISSIVE_RULE)
        if candidate is not None:
            if rule is None:
                verdict = None
            else:
                verdict = "eligible"
                suggestion = candidate.reason or candidate.decision
        elif _excluded_only_by_auto_merge_band(a, b, rule):
            verdict = "auto_merge_band_excluded"
        else:
            verdict = "below_threshold"
    score = score_pair(
        name_a=a.name,
        name_b=b.name,
        coord_a=a.coord,
        coord_b=b.coord,
        cat_a={a.category},
        cat_b={b.category},
    )
    return DedupReassessment(
        score=round(score, 4),
        name_score=round(name_similarity(a.name, b.name), 4),
        spatial_score=round(spatial_similarity(a.coord, b.coord), 4),
        category_score=round(category_similarity({a.category}, {b.category}), 4),
        verdict=verdict,
        decision_reason=suggestion,
    )
