"""``kortravelmap.core.scoring`` — Record Linkage scoring (ADR-016).

같은 장소가 여러 provider에서 다른 이름/좌표로 올라온 경우, 자동 병합 / 수동
검토 / 별개 유지 셋 중 하나를 결정하는 점수 계산.

ADR-016 (SPEC V8 D-14):
- **Blocking** (DB 측): ``ST_DWithin(coord::geography, 100)`` + 같은 ``bjd_code``
  + 같은 ``kind`` 후보군 추출.
- **Scoring** (본 모듈): ``0.45 * name_sim + 0.35 * spatial_sim + 0.20 * category_sim``.
  - name_sim: ``jellyfish.jaro_winkler_similarity(normalize_kr_place_name(a),
    normalize_kr_place_name(b))``
  - spatial_sim: ``math.exp(-haversine_m / 50.0)`` (50m exponential decay)
  - category_sim: Jaccard on category tag set
- **임계값**:
  - `THRESHOLD_AUTO = 0.85` — ``auto_merge`` **표시**(검토 큐 `decision_reason`). 자동으로
    병합하는 실행기는 없다 — 병합은 관리자가 큐에서 한다(#1468).
  - `THRESHOLD_MANUAL = 0.65` — 수동 검토 큐 (`ops.dedup_review_queue`).
  - < 0.65 — 별개 feature 유지.

ADR 참조
--------
- ADR-016 — 본 모듈의 결정 (가중치 + 임계값 + master 선정)
- ADR-019 — datetime aware (master 선정 시 ``updated_at`` 비교)
- ADR-033 — Phase 2 consistency report에서 본 모듈 결과 활용
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Final

import jellyfish

from kortravelmap.dto.coordinate import Coordinate

if TYPE_CHECKING:
    from datetime import datetime

__all__ = [
    # 가중치 + 임계값 상수
    "WEIGHT_NAME",
    "WEIGHT_SPATIAL",
    "WEIGHT_CATEGORY",
    "THRESHOLD_AUTO",
    "THRESHOLD_MANUAL",
    "SPATIAL_DECAY_METERS",
    # scoring 함수
    "normalize_kr_place_name",
    "name_similarity",
    "spatial_similarity",
    "category_similarity",
    "DEDUP_CATEGORY_FAMILIES",
    "dedup_category_family",
    "score_pair",
    "haversine_meters",
    # 결과 분류
    "DedupDecision",
    "classify_decision",
    # master 선정 (병합 시)
    "MasterCandidate",
    "SOURCE_PRIORITY",
    "DATASET_SOURCE_PRIORITY",
    "DEFAULT_SOURCE_PRIORITY",
    "source_priority",
    "select_master",
]


# -- 가중치 (ADR-016 SPEC V8 D-14) ---------------------------------------


WEIGHT_NAME: Final[float] = 0.45
"""name similarity 가중치. 한국어 장소명은 띄어쓰기/접미사 변형이 많아 spatial
보다 약간 우선."""

WEIGHT_SPATIAL: Final[float] = 0.35
"""spatial (좌표 거리) similarity 가중치."""

WEIGHT_CATEGORY: Final[float] = 0.20
"""category tag set Jaccard 가중치. provider 간 category 매핑 불일치 잦음."""

# Sanity check — 합이 정확히 1.0.
assert abs((WEIGHT_NAME + WEIGHT_SPATIAL + WEIGHT_CATEGORY) - 1.0) < 1e-9


SPATIAL_DECAY_METERS: Final[float] = 50.0
"""spatial_sim = exp(-d / 50). 50m에서 0.37, 100m에서 0.14, 200m에서 0.018."""


THRESHOLD_AUTO: Final[float] = 0.85
"""auto-merge 표시 임계값(0~1 척도). 이상이면 후보에 ``auto_merge``라고 적을 뿐 병합하지 않는다.

큐 ``total_score``는 이 점수 ×100(0~100)이다 — 큐 값과 비교하려면 85로 본다."""

THRESHOLD_MANUAL: Final[float] = 0.65
"""manual-review 임계값. 이 이상 ~ AUTO 미만이면 ``ops.dedup_review_queue``에
입주, 운영자 판단 대기."""


# -- 한국어 장소명 정규화 -------------------------------------------------


# 흔한 시설 접미사 / 접두사 (병합 비교 시 무시).
_NAME_TRIM_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\s+"),  # 다중 공백 → 하나
    re.compile(r"[\(\[].*?[\)\]]"),  # 괄호 안 내용 제거 (예: "장소 (분점)" → "장소")
)

# (선택) 제거할 흔한 접미사. 너무 공격적이면 false-positive 증가 — 보수적으로.
_NAME_SUFFIX_TO_STRIP: Final[tuple[str, ...]] = ()


@lru_cache(maxsize=65536)
def normalize_kr_place_name(name: str) -> str:
    """한국어 장소명 정규화 — Unicode NFKC + lower + 괄호 제거 + 공백 모두 제거.

    한국어 장소명은 provider 간 공백 사용이 비일관적 ("서울시청"/"서울 시청"/
    "서울특별시청"/"서울 특별시청"). name similarity 비교 시 공백 차이로
    동일 장소가 다르게 매칭되는 false-negative를 막기 위해 **모든 공백 제거**.

    Parameters
    ----------
    name
        provider raw 장소명.

    Returns
    -------
    str
        정규화된 비교용 문자열 (공백 0).

    Examples
    --------
    >>> normalize_kr_place_name("서울시청")
    '서울시청'
    >>> normalize_kr_place_name("  서울  시청  ")
    '서울시청'
    >>> normalize_kr_place_name("서울시청(본관)")
    '서울시청'
    """
    if not name:
        return ""
    # NFKC: 전각/반각, 호환 분해/조합 정규화.
    result = unicodedata.normalize("NFKC", name).strip().lower()
    # 괄호 내용 제거.
    for pattern in _NAME_TRIM_PATTERNS[1:]:
        result = pattern.sub("", result)
    # 모든 공백 제거 (한국어 장소명 공백 변형 흡수).
    return _NAME_TRIM_PATTERNS[0].sub("", result)


def name_similarity(a: str, b: str) -> float:
    """장소명 유사도 ∈ [0, 1] — Jaro-Winkler (정규화 후).

    ADR-016: ``jellyfish.jaro_winkler_similarity(normalize_kr_place_name(a), ...)``.
    """
    norm_a = normalize_kr_place_name(a)
    norm_b = normalize_kr_place_name(b)
    if not norm_a or not norm_b:
        return 0.0
    return float(jellyfish.jaro_winkler_similarity(norm_a, norm_b))


# -- 좌표 거리 ----------------------------------------------------------


_EARTH_RADIUS_M: Final[float] = 6_371_000.0
"""평균 지구 반지름 (m). haversine 공식용."""


def haversine_meters(a: Coordinate, b: Coordinate) -> float:
    """두 ``Coordinate`` 간 대원 거리 (m, haversine 공식).

    Python 측 거리 계산이 필요할 때 사용 — 실 DB 반경 검색은 PostGIS
    ``ST_DWithin(coord_5179, ...)``로 한다 (ADR-012).
    """
    lat1 = math.radians(float(a.lat))
    lat2 = math.radians(float(b.lat))
    dlat = math.radians(float(b.lat) - float(a.lat))
    dlon = math.radians(float(b.lon) - float(a.lon))
    inner = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(inner), math.sqrt(1 - inner))
    return _EARTH_RADIUS_M * c


def spatial_similarity(a: Coordinate | None, b: Coordinate | None) -> float:
    """좌표 거리 → 유사도 ∈ [0, 1].

    ADR-016: ``exp(-d / 50)``. 한 쪽이라도 좌표 없으면 0.

    Examples
    --------
    >>> from decimal import Decimal
    >>> c1 = Coordinate(lon=Decimal("126.97"), lat=Decimal("37.57"))
    >>> c2 = Coordinate(lon=Decimal("126.97"), lat=Decimal("37.57"))
    >>> spatial_similarity(c1, c2)
    1.0
    """
    if a is None or b is None:
        return 0.0
    d_m = haversine_meters(a, b)
    return math.exp(-d_m / SPATIAL_DECAY_METERS)


# -- 카테고리 유사도 ----------------------------------------------------


DEDUP_CATEGORY_FAMILIES: Final[tuple[str, ...]] = ("0306",)
"""dedup에서 **하위 코드를 같은 범주로 보는** 분류 앞자리(ADR-130 결정 12, 2026-11-30 리뷰).

캠핑장(``0306``)은 원천마다 같은 시설을 다른 하위 코드로 싣는다 — 고캠핑은 업종이 섞이면
``03060000``, MOIS 야영장업·KNPS 야영장은 ``03060100``(오토캠핑) 등. 정확 일치로 비교하면 같은
캠핑장의 범주 성분이 0이 되어 점수가 0.80에서 막힌다. 그래서 이 앞자리 안의 코드는 그 앞자리의
상위 코드(``03060000``)로 접어 비교한다. 접기는 :func:`category_similarity` 한 곳에서만 하므로
큐 적재·F7 점수 회귀 감시·수동 dedup이 같은 식을 본다. 같은 범주 쌍은 이름만 같아도 0.65가 되므로
dedup scope 쌍이 ``max_distance_m``으로 끊는다(``dagster/maintenance.py``)."""


def dedup_category_family(code: str) -> str:
    """dedup 비교용 범주 — :data:`DEDUP_CATEGORY_FAMILIES` 안의 코드는 그 상위 코드로 접는다.

    >>> dedup_category_family("03060100")
    '03060000'
    >>> dedup_category_family("03050100")
    '03050100'
    """
    for prefix in DEDUP_CATEGORY_FAMILIES:
        if code.startswith(prefix) and len(code) == 8:
            return prefix.ljust(8, "0")
    return code


def category_similarity(
    a_tags: set[str] | frozenset[str] | None,
    b_tags: set[str] | frozenset[str] | None,
) -> float:
    """카테고리 태그 집합 Jaccard 유사도 ∈ [0, 1].

    :data:`DEDUP_CATEGORY_FAMILIES`의 하위 코드는 상위 코드로 접은 뒤 비교한다.

    Parameters
    ----------
    a_tags, b_tags
        카테고리 코드/이름 set. ``None`` 또는 빈 set이면 0.

    Examples
    --------
    >>> category_similarity({"01020101"}, {"01020101"})
    1.0
    >>> category_similarity({"01020101", "01020102"}, {"01020101"})
    0.5
    >>> category_similarity(set(), {"01020101"})
    0.0
    >>> category_similarity({"03060000"}, {"03060100"})
    1.0
    """
    if not a_tags or not b_tags:
        return 0.0
    a_set = {dedup_category_family(tag) for tag in a_tags}
    b_set = {dedup_category_family(tag) for tag in b_tags}
    intersection = len(a_set & b_set)
    union = len(a_set | b_set)
    return intersection / union if union > 0 else 0.0


# -- 종합 scoring -------------------------------------------------------


def score_pair(
    *,
    name_a: str,
    name_b: str,
    coord_a: Coordinate | None,
    coord_b: Coordinate | None,
    cat_a: set[str] | frozenset[str] | None,
    cat_b: set[str] | frozenset[str] | None,
) -> float:
    """ADR-016 종합 점수 ∈ [0, 1].

    ``WEIGHT_NAME * name_sim + WEIGHT_SPATIAL * spatial_sim +
    WEIGHT_CATEGORY * category_sim``.

    keyword-only 인자만 — 호출 측에서 positional 순서 혼동 차단.

    Examples
    --------
    >>> from decimal import Decimal
    >>> c1 = Coordinate(lon=Decimal("126.97"), lat=Decimal("37.57"))
    >>> c2 = Coordinate(lon=Decimal("126.97"), lat=Decimal("37.57"))
    >>> score_pair(
    ...     name_a="서울시청", name_b="서울시청",
    ...     coord_a=c1, coord_b=c2,
    ...     cat_a={"01020101"}, cat_b={"01020101"},
    ... )
    1.0
    """
    n = name_similarity(name_a, name_b)
    s = spatial_similarity(coord_a, coord_b)
    c = category_similarity(cat_a, cat_b)
    return WEIGHT_NAME * n + WEIGHT_SPATIAL * s + WEIGHT_CATEGORY * c


# -- 결과 분류 -----------------------------------------------------------


class DedupDecision:
    """ADR-016 임계값 기준 분류 결과 (string constant container).

    실제 dedup 처리 코드 (Sprint 3+)는 본 enum-like를 사용한다.
    """

    AUTO_MERGE: Final[str] = "auto_merge"
    """``>= THRESHOLD_AUTO``. 강한 중복 **제안**이다 — 큐에 ``auto_merge``로 올라갈 뿐,
    이것을 보고 병합하는 실행기는 없다(병합은 관리자, `feature_merge_history`)."""

    MANUAL_REVIEW: Final[str] = "manual_review"
    """``THRESHOLD_MANUAL <= score < THRESHOLD_AUTO``. ``ops.dedup_review_queue``
    입주 → 운영자 판단 대기."""

    KEEP_SEPARATE: Final[str] = "keep_separate"
    """``< THRESHOLD_MANUAL``. 별개 feature 유지."""


def classify_decision(score: float) -> str:
    """점수 → 결정. ``DedupDecision`` 상수 중 하나 반환.

    Examples
    --------
    >>> classify_decision(0.90)
    'auto_merge'
    >>> classify_decision(0.70)
    'manual_review'
    >>> classify_decision(0.50)
    'keep_separate'
    """
    if score >= THRESHOLD_AUTO:
        return DedupDecision.AUTO_MERGE
    if score >= THRESHOLD_MANUAL:
        return DedupDecision.MANUAL_REVIEW
    return DedupDecision.KEEP_SEPARATE


# -- master 선정 (ADR-016 병합 시) ---------------------------------------


# provider별 원천 신뢰 우선순위 (높을수록 master 우선). ADR-016: 행안부(정부
# 원천) > TourAPI(한국관광공사) > 사용자 등록. 운영 데이터로 재조정 가능(후속).
# 기준: 그 시설의 **원장**(인허가·지정·관리 주체)일수록 위, 다른 목록을 모은 것일수록 아래.
SOURCE_PRIORITY: Final[dict[str, int]] = {
    # 정부 원천(행안부/소관 부처) — 최우선
    "python-mois-api": 50,  # 행정안전부 인허가
    "python-krheritage-api": 45,  # 국가유산청
    "python-knps-api": 45,  # 국립공원공단
    "python-krforest-api": 45,  # 산림청
    # 공공 표준데이터 게이트(data.go.kr)
    "python-datagokr-api": 35,
    # 전국 표준데이터(박물관·관광지·축제·주차장) — 지자체가 표준 스키마로 등록한 시설 목록이라
    # 같은 게이트의 python-datagokr-api와 같은 층이다(#1468).
    "data.go.kr-standard": 35,
    # 한국관광공사 TourAPI
    "python-visitkorea-api": 30,
    # 기타 공공 provider(도메인 한정 원천)
    "kor-travel-transport": 25,  # OpiNet·KREX·공항 원천을 중계(ADR-106)
    "python-khoa-api": 25,
    # 문체부 파일데이터 — 무장애·반려동물·세계음식 같은 **테마 목록**을 모은 것이다. 시설의 원장이
    # 아니어서 원장(MOIS·표준데이터)과 TourAPI보다 아래, 미등록 기본보다 위(#1468).
    "python-mcst-api": 20,
    # concierge가 영상에서 뽑은 후보 — 기계 추출이라 미등록 기본(10)보다 아래, 사용자 등록(0)보다
    # 위다(#1468).
    "kor-travel-concierge-youtube": 5,
}

DATASET_SOURCE_PRIORITY: Final[dict[tuple[str, str], int]] = {
    # 같은 층 provider끼리, 또는 같은 provider 안에서 원장이 정해진 dataset(#1468). 키는
    # ``(provider, dataset_key)``이고 값이 provider 값을 대신한다.
    # 문화유산은 국가유산청이 원장이다 — KNPS 문화자원은 공원 안 유산을 다시 적은 것.
    ("python-knps-api", "knps_cultural_resources"): 40,
    # 같은 이름의 휴양림·수목원은 휴양림이 master다(산림청 같은 provider 안).
    ("python-krforest-api", "krforest_arboretums"): 40,
    # 자연휴양림은 산림청이 원장이다 — MOIS 숙박·관광숙박 인허가(50)보다 위(소유자 결정
    # 2026-11-10, 휴양림 ↔ MOIS 숙박 쌍).
    ("python-krforest-api", "krforest_recreation_forests"): 55,
    # 국립공원 안 탐방로는 KNPS가 원장이다 — 산림청 등산로는 그 구간을 다시 적은 것.
    ("python-krforest-api", "krforest_mountain_trails"): 40,
    # 찾아가는 양조장은 이미 있는 장소에 붙는 선정 명단이라 MCST 테마 목록과 같은 층이다.
    # TourAPI(30)·체험마을(35)과 합치면 먼저 있던 장소가 남는다.
    ("python-datagokr-api", "datagokr_visiting_breweries"): 20,
}
"""dataset 단위 우선순위 보정. ``source_priority``가 provider 값보다 먼저 본다."""

DEFAULT_SOURCE_PRIORITY: Final[int] = 10
"""미등록 provider 기본 우선순위. 사용자 등록(provider 부재)은 ``0``."""


def source_priority(provider: str | None, dataset_key: str | None = None) -> int:
    """원천 우선순위(높을수록 master 우선). ADR-016 master 선정 2순위.

    ``(provider, dataset_key)``가 ``DATASET_SOURCE_PRIORITY``에 있으면 그 값, 아니면
    provider 값. 미등록 provider는 ``DEFAULT_SOURCE_PRIORITY``, 사용자 등록(provider
    ``None``)은 ``0``.
    """
    if not provider:
        return 0
    if dataset_key:
        override = DATASET_SOURCE_PRIORITY.get((provider, dataset_key))
        if override is not None:
            return override
    return SOURCE_PRIORITY.get(provider, DEFAULT_SOURCE_PRIORITY)


@dataclass(frozen=True)
class MasterCandidate:
    """master 선정 입력 — 병합 후보 feature 1건의 선정 관련 속성 (ADR-016).

    - ``has_coord`` — 좌표 보유 여부. 좌표 있는 쪽이 "좌표 정밀도" 1순위에서 우선
      (좌표 없는 feature보다 신뢰).
    - ``provider``/``dataset_key`` — 원천(2순위, ``source_priority``).
    - ``updated_at`` — 최신 갱신(3순위, ADR-019 aware).
    """

    feature_id: str
    has_coord: bool
    updated_at: datetime
    provider: str | None
    dataset_key: str | None = None


def select_master(a: MasterCandidate, b: MasterCandidate) -> tuple[str, str]:
    """병합 후보 1쌍 → ``(master_feature_id, loser_feature_id)`` (ADR-016).

    우선순위: (1) 좌표 보유 → (2) 원천 우선순위(``source_priority``) → (3) ``updated_at``
    최신. 모두 동률이면 ``feature_id`` 사전순 작은 쪽을 master로(결정적 tie-break).

    원천이 ``updated_at``보다 먼저다(#1468). ``updated_at``은 적재 시각이라 거의 항상 둘이
    달라서, 그것이 2순위이면 원천 우선순위는 사실상 한 번도 쓰이지 않는다 — 나중에 적재된
    테마 목록이 원장을 이긴다.

    >>> from datetime import UTC, datetime
    >>> t = datetime(2026, 1, 1, tzinfo=UTC)
    >>> a = MasterCandidate("f_a", has_coord=False, updated_at=t, provider="x")
    >>> b = MasterCandidate("f_b", has_coord=True, updated_at=t, provider="x")
    >>> select_master(a, b)  # b가 좌표 보유 → master
    ('f_b', 'f_a')
    """
    a_key = (a.has_coord, source_priority(a.provider, a.dataset_key), a.updated_at)
    b_key = (b.has_coord, source_priority(b.provider, b.dataset_key), b.updated_at)
    if a_key > b_key:
        return (a.feature_id, b.feature_id)
    if b_key > a_key:
        return (b.feature_id, a.feature_id)
    # 완전 동률 — feature_id 사전순 작은 쪽 master.
    if a.feature_id <= b.feature_id:
        return (a.feature_id, b.feature_id)
    return (b.feature_id, a.feature_id)
