"""dedup 이름 비교의 지역명 접두 규칙(T-DEDUP-MEDIA-HERITAGE).

MCST 촬영지와 국가유산이 같은 장소를 두 Feature로 낸다(prod 2026-12-04 실측 좌표·주소를 그대로
쓴다): "도산서원"(01000000) ↔ "안동 도산서원"(01070300) 316 m, "영주소수서원" ↔ "영주 소수서원"
32 m. 범주가 달라 점수 상한이 0.80이고 28 m 밖이면 0.65에 못 미치므로 점수 규칙으로는 오르지
않는다(소수서원 쌍은 0.635 — 0.015 모자란다). 같은 이름 규칙이 Feature 자기 주소의 지역명
접두를 뗀 이름까지 보아 검토 큐에 올린다 — 자동 병합은 없다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from kortravelmap.core.dedup import (
    SAME_NAME_REASON,
    SAME_NAME_REGION_PREFIX_REASON,
    DedupAdmissionRule,
    find_dedup_candidates,
    place_name_keys,
    reassess_queued_pair,
)
from kortravelmap.core.scoring import THRESHOLD_MANUAL, DedupDecision, score_pair
from kortravelmap.core.search_region import region_name_tokens
from kortravelmap.dto.address import Address
from kortravelmap.dto.coordinate import Coordinate

pytestmark = pytest.mark.unit

_MEDIA = "01000000"  # MCST 촬영지 — 관광 Tier 1
_HERITAGE = "01070300"  # 국가유산 서원
_ANDONG = Address(sido_name="경상북도", sigungu_name="안동시")
_YEONGJU = Address(sido_name="경상북도", sigungu_name="영주시")
_RULE = DedupAdmissionRule(match="same_name", max_distance_m=1000)


@dataclass(frozen=True)
class _Stub:
    feature_id: str
    name: str
    coord: Coordinate | None
    category: str
    kind: str = "place"
    detail: object = None
    address: Address = field(default_factory=Address)


def _c(lon: str, lat: str) -> Coordinate:
    return Coordinate(lon=Decimal(lon), lat=Decimal(lat))


# prod 실측(2026-12-04) — MCST mcst_media_famous_places_csv / krheritage_heritage_features.
_DOSAN_MEDIA = _Stub(
    "mcst-dosan", "도산서원", _c("128.843597", "36.727008"), _MEDIA, address=_ANDONG
)
_DOSAN_HERITAGE = _Stub(
    "krh-dosan", "안동 도산서원", _c("128.840297", "36.728037"), _HERITAGE, address=_ANDONG
)
_SOSU_MEDIA = _Stub(
    "mcst-sosu", "영주소수서원", _c("128.58029", "36.925493"), _MEDIA, address=_YEONGJU
)
_SOSU_HERITAGE = _Stub(
    "krh-sosu",
    "영주 소수서원",
    _c("128.580563171623", "36.9253062982518"),
    _HERITAGE,
    address=_YEONGJU,
)


def _pairs(left: list[_Stub], right: list[_Stub]) -> list[tuple[str, str, str | None, str]]:
    return [
        (c.feature_id_a, c.feature_id_b, c.reason, c.decision)
        for c in find_dedup_candidates(
            left,
            right,
            max_distance_m=_RULE.max_distance_m,
            match="same_name",
        )
    ]


# ── 두 쌍이 검토 큐에 오른다 ─────────────────────────────────────────────────


def test_both_prod_pairs_reach_review_queue() -> None:
    got = _pairs([_DOSAN_MEDIA, _SOSU_MEDIA], [_DOSAN_HERITAGE, _SOSU_HERITAGE])
    assert sorted(got) == [
        ("mcst-dosan", "krh-dosan", SAME_NAME_REGION_PREFIX_REASON, DedupDecision.MANUAL_REVIEW),
        # 공백만 다른 이름 — 정규화 이름이 이미 같다(종전 same_name 규칙).
        ("mcst-sosu", "krh-sosu", SAME_NAME_REASON, DedupDecision.MANUAL_REVIEW),
    ]


def test_score_rule_alone_never_reached_them() -> None:
    """원인 고정: 범주 성분이 0이라 316 m는 0.40, 이름이 같은 32 m도 0.635로 0.65에 못 미친다."""
    for media, heritage in ((_DOSAN_MEDIA, _DOSAN_HERITAGE), (_SOSU_MEDIA, _SOSU_HERITAGE)):
        score = score_pair(
            name_a=media.name,
            name_b=heritage.name,
            coord_a=media.coord,
            coord_b=heritage.coord,
            cat_a={media.category},
            cat_b={heritage.category},
        )
        assert score < THRESHOLD_MANUAL
        assert find_dedup_candidates([media], [heritage]) == []


def test_prefix_rule_does_not_change_score_or_reach_auto_merge() -> None:
    [cand] = find_dedup_candidates(
        [_DOSAN_MEDIA], [_DOSAN_HERITAGE], max_distance_m=1000, match="same_name"
    )
    raw = score_pair(
        name_a="도산서원",
        name_b="안동 도산서원",
        coord_a=_DOSAN_MEDIA.coord,
        coord_b=_DOSAN_HERITAGE.coord,
        cat_a={_MEDIA},
        cat_b={_HERITAGE},
    )
    assert cand.score == round(raw, 4)
    assert cand.name_score < 1.0
    assert cand.decision == DedupDecision.MANUAL_REVIEW


def test_rescore_keeps_prefix_pair_eligible() -> None:
    result = reassess_queued_pair(_DOSAN_MEDIA, _DOSAN_HERITAGE, rule=_RULE)
    assert result.verdict == "eligible"
    assert result.decision_reason == SAME_NAME_REGION_PREFIX_REASON


# ── 접두는 Feature 자기 지역일 때만 뗀다 ──────────────────────────────────────


def test_prefix_not_matching_location_is_not_stripped() -> None:
    # "안동 도산서원"이라는 이름이 영주시 주소에 있으면 "안동"은 그 장소의 지역명이 아니다.
    misplaced = _Stub(
        "krh-x", "안동 도산서원", _DOSAN_HERITAGE.coord, _HERITAGE, address=_YEONGJU
    )
    media = _Stub("mcst-x", "도산서원", _DOSAN_MEDIA.coord, _MEDIA, address=_YEONGJU)
    assert "도산서원" not in place_name_keys(misplaced)
    assert _pairs([media], [misplaced]) == []
    assert reassess_queued_pair(media, misplaced, rule=_RULE).verdict == "below_threshold"


def test_no_address_means_no_prefix_strip() -> None:
    bare = _Stub("krh-bare", "안동 도산서원", _DOSAN_HERITAGE.coord, _HERITAGE)
    assert place_name_keys(bare) == frozenset({"안동도산서원"})
    assert _pairs([_DOSAN_MEDIA], [bare]) == []


def test_same_stripped_name_far_apart_stays_out() -> None:
    # 같은 안동시 안에서도 반경(1 km) 밖이면 다른 장소다 — 지역명 접두 규칙은 반경 규칙
    # 안에서만 돈다.
    far = _Stub("krh-far", "안동 도산서원", _c("128.79", "36.70"), _HERITAGE, address=_ANDONG)
    assert _pairs([_DOSAN_MEDIA], [far]) == []
    # 반경이 없는 점수 규칙에는 이름 규칙이 붙지 않는다.
    assert find_dedup_candidates([_DOSAN_MEDIA], [far]) == []


def test_different_place_sharing_region_prefix_stays_out() -> None:
    # 접두를 떼도 이름이 다르면(안동 하회마을 ↔ 도산서원) 오르지 않는다.
    hahoe = _Stub(
        "krh-hahoe", "안동 하회마을", _DOSAN_HERITAGE.coord, _HERITAGE, address=_ANDONG
    )
    assert _pairs([_DOSAN_MEDIA], [hahoe]) == []


# ── 이름 키 ─────────────────────────────────────────────────────────────────


def test_place_name_keys_strip_forms() -> None:
    def keys(name: str, address: Address = _ANDONG) -> frozenset[str]:
        return place_name_keys(_Stub("x", name, None, _MEDIA, address=address))

    assert keys("안동 도산서원") == {"안동도산서원", "도산서원"}
    assert keys("안동도산서원") == {"안동도산서원", "도산서원"}
    assert keys("안동시 도산서원") >= {"도산서원"}
    # 시도·시군구 접두가 여럿이면 차례로 뗀다.
    assert "도산서원" in keys("경북 안동 도산서원")
    assert "도산서원" in keys("경상북도 안동시 도산서원")
    # 한 글자만 남으면 떼지 않는다.
    assert keys("안동역") == {"안동역"}
    # 이름 자체가 지역명이면 그대로다.
    assert keys("안동") == {"안동"}
    assert keys("영주소수서원", _YEONGJU) == {"영주소수서원", "소수서원"}


def test_region_tokens_follow_search_region_rules() -> None:
    assert region_name_tokens("경상북도", "안동시") == {
        "경상북도", "경상북", "경북", "안동시", "안동"
    }
    # 접미사를 떼면 한 글자만 남는 시군구("중구")는 떼지 않는다.
    assert region_name_tokens("서울특별시", "중구") == {"서울특별시", "서울", "서울시", "중구"}
    assert region_name_tokens(None, None) == frozenset()


def test_place_name_keys_skip_generic_remainders() -> None:
    gyeonggi = Address(sido_name="경기도", sigungu_name="용인시")
    seoul = Address(sido_name="서울특별시", sigungu_name="강남구")

    def keys(name: str, address: Address) -> frozenset[str]:
        return place_name_keys(_Stub("x", name, None, _MEDIA, address=address))

    # 분류 이름만 남으면 떼지 않는다 — 다른 박물관끼리 "박물관"으로 묶이지 않게.
    assert "박물관" not in keys("경기도박물관", gyeonggi)
    assert "박물관" not in keys("용인시박물관", gyeonggi)
    assert "공원" not in keys("용인공원", gyeonggi)
    # 지역 낱말 접미사 뒤 한 글자("시청"·"구청"·"시장")는 시설 종류다.
    assert keys("안동시청", _ANDONG) == {"안동시청"}
    assert keys("강남구청", seoul) == {"강남구청"}
    assert keys("안동시장", _ANDONG) == {"안동시장"}
    # 접미사 글자로 시작해도 이름이 이어지면 뗀다("부여 군수리 사지").
    buyeo = Address(sido_name="충청남도", sigungu_name="부여군")
    assert "군수리사지" in keys("부여군수리사지", buyeo)


def test_prefix_only_pair_is_capped_at_manual_review_in_same_name_scope() -> None:
    # 같은 범주·0 m — 점수는 자동 병합 밴드지만 접두를 떼서만 같아진 이름이라 수동 검토로 둔다.
    gijang = Address(sido_name="부산광역시", sigungu_name="기장군")
    at = _c("129.2", "35.25")
    a = _Stub("park-a", "기장 중앙공원", at, "01050200", address=gijang)
    b = _Stub("park-b", "중앙공원", at, "01050200", address=gijang)
    [cand] = find_dedup_candidates([a], [b], max_distance_m=50, match="same_name")
    assert cand.score >= 0.85
    assert cand.decision == DedupDecision.MANUAL_REVIEW
    assert cand.reason == SAME_NAME_REGION_PREFIX_REASON
    rule = DedupAdmissionRule(match="same_name", max_distance_m=50)
    result = reassess_queued_pair(a, b, rule=rule)
    assert result.verdict == "eligible"
    assert result.decision_reason == SAME_NAME_REGION_PREFIX_REASON
    # 정규화 이름이 같은 쌍은 종전대로 점수가 판정한다.
    same = _Stub("park-c", "기장중앙공원", at, "01050200", address=gijang)
    [exact] = find_dedup_candidates([a], [same], max_distance_m=50, match="same_name")
    assert exact.decision == DedupDecision.AUTO_MERGE
