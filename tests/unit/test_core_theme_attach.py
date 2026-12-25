"""``kortravelmap.core.theme_attach`` — 붙임 규칙 theme-attach-v2(ADR-121 §5)."""

from __future__ import annotations

import pytest

from kortravelmap.core.theme_attach import (
    AttachCandidate,
    PlanFeature,
    decide_attach,
    haversine_m,
    normalize_place_name,
    pair_rejection,
    plan_existing_features,
    trigram_similarity,
)


def _c(
    fid: str,
    name: str,
    d: float,
    *,
    tier: int = 1,
    category: str = "01040100",
    published: bool = True,
) -> AttachCandidate:
    return AttachCandidate(
        feature_id=fid,
        name=name,
        category=category,
        distance_m=d,
        tier=tier,  # type: ignore[arg-type]
        published=published,
    )


# ── 정규화 ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "core", "branch"),
    [
        ("국립중앙박물관", "국립중앙박물관", None),
        ("(주)교보문고 광화문점", "교보문고", "광화문점"),
        ("주식회사 알라딘 중고서점", "알라딘중고서점", None),
        ("홍콩반점", "홍콩반점", None),
        ("스타벅스(강남점)", "스타벅스", "강남점"),
        ("본점", "본점", None),
        ("Café  Lumière!", "cafélumière", None),
    ],
)
def test_normalize_place_name(raw: str, core: str, branch: str | None) -> None:
    normalized = normalize_place_name(raw)
    assert normalized.core == core
    assert normalized.branch == branch


def test_trigram_similarity_matches_pg_trgm_definition() -> None:
    # pg_trgm: similarity('abc','abc') = 1, 서로 다른 낱말은 0.
    assert trigram_similarity("abc", "abc") == 1.0
    assert trigram_similarity("abc", "xyz") == 0.0
    # "  abc " → {"  a"," ab","abc","bc "}, "  abd " → {"  a"," ab","abd","bd "}: 2/6.
    assert trigram_similarity("abc", "abd") == pytest.approx(2 / 6)
    assert trigram_similarity("", "abc") == 0.0


def test_haversine_one_degree_latitude() -> None:
    assert haversine_m(127.0, 37.0, 127.0, 38.0) == pytest.approx(111_195, rel=1e-3)


# ── 채택 경계 ────────────────────────────────────────────────────────────


def test_accepts_close_and_similar() -> None:
    decision = decide_attach(
        "국립중앙박물관", [_c("m1", "국립중앙박물관", 40)], master_category_prefixes=None
    )
    assert (decision.state, decision.target_feature_id, decision.tier) == ("matched", "m1", 1)


def test_rejects_beyond_150m_even_if_identical() -> None:
    decision = decide_attach(
        "국립중앙박물관", [_c("m1", "국립중앙박물관", 151)], master_category_prefixes=None
    )
    assert decision.state == "none"


def test_mid_distance_needs_high_score() -> None:
    # 100m에서는 s ≥ 0.8이 필요하다 — 한 글자 다른 짧은 이름은 떨어진다.
    weak = decide_attach("가나다라", [_c("m1", "가나다마", 100)], master_category_prefixes=None)
    assert weak.state == "none"
    strong = decide_attach(
        "서울시립미술관", [_c("m1", "서울시립미술관", 100)], master_category_prefixes=None
    )
    assert strong.state == "matched"


def test_branch_mismatch_is_rejected() -> None:
    decision = decide_attach(
        "스타벅스(강남점)",
        [_c("m1", "스타벅스(역삼점)", 10, category="02020101")],
        master_category_prefixes=None,
    )
    assert decision.state == "none"


def test_generic_name_needs_30m_and_near_exact() -> None:
    far = decide_attach("공영주차장", [_c("m1", "공영주차장", 40)], master_category_prefixes=None)
    assert far.state == "none"
    near = decide_attach("공영주차장", [_c("m1", "공영주차장", 20)], master_category_prefixes=None)
    assert near.state == "matched"


def test_category_prefix_filters_tier1_only() -> None:
    master = _c("m1", "책방오늘", 10, category="02010000")
    tier2 = _c("x2", "책방오늘", 10, tier=2, category="00000000")
    decision = decide_attach("책방오늘", [master, tier2], master_category_prefixes=("0104",))
    assert (decision.state, decision.target_feature_id, decision.tier) == ("matched", "x2", 2)


def test_tier1_beats_tier2() -> None:
    decision = decide_attach(
        "수성유원지",
        [_c("x2", "수성유원지", 5, tier=2), _c("m1", "수성유원지", 40)],
        master_category_prefixes=None,
    )
    assert (decision.target_feature_id, decision.tier) == ("m1", 1)


def test_tie_between_two_masters_is_ambiguous() -> None:
    decision = decide_attach(
        "한국민속촌",
        [_c("m1", "한국민속촌", 30), _c("m2", "한국민속촌", 35)],
        master_category_prefixes=None,
    )
    assert decision.state == "ambiguous"


def test_tie_between_two_mcst_features_is_not_ambiguous() -> None:
    # 같은 장소가 여러 MCST 목록에 있는 것 — 전환 계획이 묶음을 하나로 접는다.
    decision = decide_attach(
        "한국민속촌",
        [_c("x2", "한국민속촌", 0, tier=2), _c("x1", "한국민속촌", 0, tier=2)],
        master_category_prefixes=None,
    )
    assert (decision.state, decision.target_feature_id) == ("matched", "x1")


def test_suppressed_master_makes_ambiguous() -> None:
    decision = decide_attach(
        "한국민속촌", [_c("m1", "한국민속촌", 30, published=False)], master_category_prefixes=None
    )
    assert decision.state == "ambiguous"


def test_exclude_self() -> None:
    decision = decide_attach(
        "가",
        [_c("self", "가", 0, tier=2)],
        master_category_prefixes=None,
        exclude_feature_ids=frozenset({"self"}),
    )
    assert decision.state == "none"


# ── 전환 계획 ────────────────────────────────────────────────────────────


def _pf(
    fid: str,
    *,
    dataset: str = "mcst_barrier_free_places_csv",
    name: str = "수성유원지",
    created: str = "2026-01-01",
    place_list: bool = False,
    pet_business: bool = False,
    candidates: tuple[AttachCandidate, ...] = (),
    public: bool = True,
) -> PlanFeature:
    return PlanFeature(
        feature_id=fid,
        dataset_key=dataset,
        name=name,
        created_at=created,
        place_list=place_list,
        pet_business=pet_business,
        master_category_prefixes=None,
        candidates=candidates,
        public=public,
    )


def test_plan_retire_attach_collapse_keep() -> None:
    features = [
        _pf("pet", pet_business=True, name="행복동물병원"),
        _pf("a", candidates=(_c("M", "수성유원지", 20),)),
        _pf(
            "b",
            dataset="mcst_family_infant_culture_facilities_csv",
            name="대구미술관",
            created="2026-02-01",
            candidates=(_c("c", "대구미술관", 5, tier=2),),
        ),
        _pf(
            "c",
            dataset="mcst_media_famous_places_csv",
            name="대구미술관",
            created="2026-03-01",
            place_list=True,
            candidates=(_c("b", "대구미술관", 5, tier=2),),
        ),
        _pf("lonely", name="어딘가"),
    ]
    plan = {entry.feature_id: entry for entry in plan_existing_features(features)}
    assert plan["pet"].action == "retire"
    assert (plan["a"].action, plan["a"].target_feature_id) == ("attach", "M")
    # 장소 목록 Feature가 생존자다(생성이 늦어도).
    assert (plan["c"].action, plan["c"].target_feature_id) == ("keep", None)
    assert (plan["b"].action, plan["b"].target_feature_id) == ("collapse", "c")
    assert plan["lonely"].action == "keep"


def test_plan_tier2_edge_to_attaching_feature_follows_master() -> None:
    features = [
        _pf("a", candidates=(_c("M", "수성유원지", 20),)),
        _pf("b", candidates=(_c("a", "수성유원지", 5, tier=2), _c("M", "수성유원지", 25))),
    ]
    plan = {entry.feature_id: entry for entry in plan_existing_features(features)}
    assert (plan["b"].action, plan["b"].target_feature_id) == ("attach", "M")


def test_plan_inherited_attach_requires_own_acceptance() -> None:
    # b는 a에만 가깝고 master M은 자기 규칙으로 받지 못한다(후보에 없다) — 물려받지 않는다.
    features = [
        _pf("a", candidates=(_c("M", "수성유원지", 20),)),
        _pf("b", candidates=(_c("a", "수성유원지", 5, tier=2),)),
    ]
    plan = {entry.feature_id: entry for entry in plan_existing_features(features)}
    assert plan["b"].action == "ambiguous"
    assert plan["b"].evidence["reason"] == "inherited_unaccepted"


def test_plan_collapse_survivor_must_be_public() -> None:
    features = [
        _pf(
            "hidden",
            name="대구미술관",
            created="1",
            place_list=True,
            public=False,
            candidates=(_c("shown", "대구미술관", 5, tier=2),),
        ),
        _pf(
            "shown",
            name="대구미술관",
            created="2",
            candidates=(_c("hidden", "대구미술관", 5, tier=2),),
        ),
    ]
    plan = {entry.feature_id: entry for entry in plan_existing_features(features)}
    assert (plan["shown"].action, plan["shown"].target_feature_id) == ("keep", None)
    assert (plan["hidden"].action, plan["hidden"].target_feature_id) == ("collapse", "shown")


def test_plan_collapse_without_public_member_is_ambiguous() -> None:
    features = [
        _pf("x", name="대구미술관", public=False, candidates=(_c("y", "대구미술관", 5, tier=2),)),
        _pf("y", name="대구미술관", public=False, candidates=(_c("x", "대구미술관", 5, tier=2),)),
    ]
    plan = {entry.feature_id: entry for entry in plan_existing_features(features)}
    assert {plan["x"].action, plan["y"].action} == {"ambiguous"}
    assert plan["x"].evidence["reason"] == "no_public_survivor"


@pytest.mark.parametrize(
    ("own", "other", "distance", "reason"),
    [
        ("JTN아트홀3관", "JTN아트홀", 0.0, "subfacility"),
        ("국립공원 야영장", "국립공원", 10.0, "subfacility"),
        ("숲의공원A", "숲의공원B", 5.0, "numbered_unit"),
        ("맨션 489-8", "맨션 489-10", 5.0, "numbered_unit"),
        ("시민운동장 5구장", "시민운동장 6구장", 0.0, "numbered_unit"),
        ("시민운동장 5구장", "시민운동장 5구장", 0.0, None),
        ("제2전시장 별관", "제3전시장 별관", 20.0, "numbered_unit"),
        ("레전드야구존 2호점", "레전드야구존", 139.0, "one_sided_branch"),
        ("스타벅스(강남점)", "스타벅스(역삼점)", 5.0, "branch_mismatch"),
        ("QED 광진점", "QED", 0.0, None),
        ("국립중앙박물관", "국립중앙박물관", 40.0, None),
    ],
)
def test_pair_rejection(own: str, other: str, distance: float, reason: str | None) -> None:
    assert (
        pair_rejection(normalize_place_name(own), normalize_place_name(other), distance)
        == reason
    )


def test_subfacility_is_not_attached() -> None:
    decision = decide_attach(
        "JTN아트홀3관", [_c("m1", "JTN아트홀", 0)], master_category_prefixes=None
    )
    assert decision.state == "none"


def test_plan_does_not_collapse_into_retiring_pet_business() -> None:
    features = [
        _pf("pet", pet_business=True, name="해피펫"),
        _pf("x", name="해피펫", candidates=(_c("pet", "해피펫", 3, tier=2),)),
    ]
    plan = {entry.feature_id: entry for entry in plan_existing_features(features)}
    assert plan["x"].action == "keep"


def test_plan_chain_without_direct_match_is_not_collapsed() -> None:
    # a~b, b~c는 직접 일치하지만 a~c는 아니다 — c는 생존자 a에 접히지 않는다.
    features = [
        _pf("a", name="가나다라마", created="1", candidates=(_c("b", "가나다라마", 5, tier=2),)),
        _pf(
            "b",
            name="가나다라마",
            created="2",
            candidates=(_c("a", "가나다라마", 5, tier=2), _c("c", "가나다라마", 5, tier=2)),
        ),
        _pf("c", name="가나다라마", created="3", candidates=(_c("b", "가나다라마", 5, tier=2),)),
    ]
    plan = {entry.feature_id: entry for entry in plan_existing_features(features)}
    assert plan["a"].action == "keep"
    assert (plan["b"].action, plan["b"].target_feature_id) == ("collapse", "a")
    assert plan["c"].action == "ambiguous"
    assert plan["c"].evidence["reason"] == "chained_only"


def test_plan_inherited_attach_rechecks_own_category() -> None:
    # 무장애(분류 제한 없음)가 식당 master에 붙어도 아동서점(0104만)은 물려받지 않는다.
    features = [
        _pf(
            "barrier",
            name="책읽는식당",
            candidates=(_c("M", "책읽는식당", 10, category="02010000"),),
        ),
        PlanFeature(
            feature_id="kids",
            dataset_key="mcst_children_bookstores_csv",
            name="책읽는식당",
            created_at="2",
            place_list=True,
            pet_business=False,
            master_category_prefixes=("0104",),
            candidates=(
                _c("barrier", "책읽는식당", 3, tier=2),
                _c("M", "책읽는식당", 12, category="02010000"),
            ),
        ),
    ]
    plan = {entry.feature_id: entry for entry in plan_existing_features(features)}
    assert (plan["barrier"].action, plan["barrier"].target_feature_id) == ("attach", "M")
    assert plan["kids"].action == "ambiguous"
    assert plan["kids"].evidence["reason"] == "inherited_unaccepted"


# ── 다른 장소인 분류(v2) ───────────────────────────────────────────────────


@pytest.mark.parametrize("tier", [1, 2])
def test_a_place_is_not_attached_to_its_own_parking_lot(tier: int) -> None:
    parking = _c("p1", "가나다역사문화관", 0, tier=tier, category="06010000")
    assert decide_attach(
        "가나다역사문화관", [parking], master_category_prefixes=None
    ).state == "none"
    # 주차장을 빼면 남은 진짜 상대를 고른다 — 동점으로 다투지 않는다.
    museum = _c("m1", "가나다역사문화관", 10, tier=tier)
    decision = decide_attach(
        "가나다역사문화관", [parking, museum], master_category_prefixes=None
    )
    assert (decision.state, decision.target_feature_id) == ("matched", "m1")


def test_a_parking_row_still_attaches_to_a_parking_lot() -> None:
    parking = _c("p1", "가나다 공영주차장", 5, category="06010000")
    decision = decide_attach("가나다 공영주차장", [parking], master_category_prefixes=None)
    assert decision.target_feature_id == "p1"


def test_excluded_master_categories_apply_to_tier1_only() -> None:
    food = _c("f1", "가나다문화공간", 0, category="02010100")
    kwargs = {"master_category_prefixes": None, "excluded_master_category_prefixes": ("02",)}
    assert decide_attach("가나다문화공간", [food], **kwargs).state == "none"
    listed = _c("t2", "가나다문화공간", 0, tier=2, category="02010100")
    assert decide_attach("가나다문화공간", [food, listed], **kwargs).target_feature_id == "t2"


def test_inherited_attach_respects_the_followers_excluded_categories() -> None:
    """상대가 음식점 master로 붙어도, 음식점을 제외한 목록의 행은 그 master를 물려받지 않는다."""

    def feature(fid: str, excluded: tuple[str, ...], *others: AttachCandidate) -> PlanFeature:
        return PlanFeature(
            feature_id=fid,
            dataset_key=f"ds_{fid}",
            name="가나다문화공간",
            created_at="2026-01-01",
            place_list=True,
            pet_business=False,
            master_category_prefixes=None,
            candidates=others,
            excluded_master_category_prefixes=excluded,
        )

    food = _c("food", "가나다문화공간", 0, category="02010100")
    leader = feature("a", (), food, _c("b", "가나다문화공간", 0, tier=2))
    follower = feature("b", ("02",), food, _c("a", "가나다문화공간", 0, tier=2))
    entries = {entry.feature_id: entry for entry in plan_existing_features([leader, follower])}
    assert (entries["a"].action, entries["a"].target_feature_id) == ("attach", "food")
    assert entries["b"].action == "ambiguous"
    assert entries["b"].evidence["reason"] == "inherited_unaccepted"


@pytest.mark.parametrize("category", ["03000000", "03020100", "03040100", "03050200", "04020100"])
def test_a_place_is_not_attached_to_the_lodging_permit_inside_it(category: str) -> None:
    permit = _c("p1", "가나다스포츠파크", 5, category=category)
    assert decide_attach(
        "가나다스포츠파크", [permit], master_category_prefixes=None
    ).state == "none"
    # 숙박 목록의 행이거나 이름이 숙박 시설이면 붙는다.
    listed = decide_attach(
        "가나다스포츠파크", [permit], master_category_prefixes=None, own_category="03050000"
    )
    assert listed.target_feature_id == "p1"
    named = _c("p2", "가나다호텔", 5, category=category)
    assert decide_attach(
        "가나다호텔", [named], master_category_prefixes=None
    ).target_feature_id == "p2"


@pytest.mark.parametrize("category", ["03030000", "03060000"])
def test_forest_lodges_and_campsites_are_the_place_itself(category: str) -> None:
    site = _c("p1", "가나다숲", 5, category=category)
    assert decide_attach("가나다숲", [site], master_category_prefixes=None).state == "matched"


def test_a_one_direction_rest_area_needs_the_direction_in_the_row() -> None:
    area = _c("r1", "가나다휴게소(목포방향)", 1, category="06040101")
    assert decide_attach("가나다휴게소", [area], master_category_prefixes=None).state == "none"
    assert decide_attach(
        "가나다휴게소(목포방향)", [area], master_category_prefixes=None
    ).target_feature_id == "r1"


def test_inherited_attach_respects_the_lodging_rule() -> None:
    def feature(fid: str, category: str, *others: AttachCandidate) -> PlanFeature:
        return PlanFeature(
            feature_id=fid,
            dataset_key=f"ds_{fid}",
            name="가나다스포츠파크",
            created_at="2026-01-01",
            place_list=True,
            pet_business=False,
            master_category_prefixes=None,
            candidates=others,
            category=category,
        )

    permit = _c("permit", "가나다스포츠파크", 5, category="03040100")
    leader = feature("a", "03050000", permit, _c("b", "가나다스포츠파크", 0, tier=2))
    follower = feature("b", "01080400", permit, _c("a", "가나다스포츠파크", 0, tier=2))
    entries = {entry.feature_id: entry for entry in plan_existing_features([leader, follower])}
    assert entries["a"].target_feature_id == "permit"
    assert entries["b"].action == "ambiguous"
