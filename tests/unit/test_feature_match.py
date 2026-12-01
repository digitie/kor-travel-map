"""ADR-134 선택자 ``match``/``exclude`` — 파서·정규화·접두 helper·바인드 builder 불변식.

DB 없이 돈다. SQL 결과(OR·제외 우선·묶음=항목)는
``tests/integration/test_feature_match_in_bounds.py``가 본다.
설계 정본은 ``docs/architecture/feature-match-selectors.md``.
"""

from __future__ import annotations

import dataclasses
import re

import pytest

from kortravelmap.category import (
    PLACE_CATEGORY_BY_CODE,
    PLACE_CATEGORY_DEFINITIONS,
    PlaceCategoryCode,
    category_subtree_prefix,
)
from kortravelmap.category import _presentation as presentation
from kortravelmap.core import search_region
from kortravelmap.core.feature_match import (
    MAX_FEATURE_MATCH_SELECTORS,
    FeatureMatch,
    FeatureMatchError,
    parse_feature_match,
)
from kortravelmap.infra import feature_repo
from kortravelmap.infra.feature_repo import (
    FEATURE_MATCH_BIND_NAMES,
    feature_match_binds,
)

pytestmark = pytest.mark.unit


def _parse(
    match: list[str] | None = None, exclude: list[str] | None = None
) -> FeatureMatch:
    parsed = parse_feature_match(match, exclude)
    assert parsed is not None
    return parsed


def _error(
    match: list[str] | None = None, exclude: list[str] | None = None
) -> FeatureMatchError:
    with pytest.raises(FeatureMatchError) as caught:
        parse_feature_match(match, exclude)
    return caught.value


# ─── 문법·의미 검증 ─────────────────────────────────────────────────────────────


def test_absent_selectors_are_none() -> None:
    assert parse_feature_match(None, None) is None


@pytest.mark.parametrize(
    "raw",
    [
        "",
        " place",
        "place ",
        "Place",
        "place:",
        "place:0201",
        "place:020100000",
        "place:0201000a",
        "place:０２０１００００",  # 전각 숫자 — ``\d``가 아니라 [0-9]만 받는다
        "place::02010000",
        ":02010000",
        "place:02010000:x",
        "place,event",
        "x" * 17,
    ],
)
def test_syntax_errors_are_invalid_selectors(raw: str) -> None:
    for kwargs in ({"match": [raw]}, {"exclude": [raw]}):
        error = _error(**kwargs)
        assert error.details == {"invalid_selectors": [raw]}


def test_unknown_kind_is_reported() -> None:
    error = _error(match=["bogus", "place"], exclude=["zzz:02010000"])
    assert error.details == {"unknown_kinds": ["bogus", "zzz"]}


@pytest.mark.parametrize("code", ["99000000", "02019900", "12345678"])
def test_codes_outside_the_catalog_are_unknown_categories(code: str) -> None:
    assert _error(match=[f"place:{code}"]).details == {"unknown_categories": [code]}
    assert _error(exclude=[f"notice:{code}"]).details == {"unknown_categories": [code]}


def test_depth_zero_code_is_rejected_in_match_and_exclude() -> None:
    assert _error(match=["place:00000000"]).details == {"unknown_categories": ["00000000"]}
    assert _error(exclude=["place:00000000"]).details == {"unknown_categories": ["00000000"]}


def test_max_items_counts_after_dedup() -> None:
    codes = [c.code for c in PLACE_CATEGORY_DEFINITIONS if c.depth >= 1]
    sixteen = [f"place:{code}" for code in codes[:MAX_FEATURE_MATCH_SELECTORS]]
    assert len(_parse(match=sixteen * 3).match) == MAX_FEATURE_MATCH_SELECTORS
    seventeen = [f"place:{code}" for code in codes[: MAX_FEATURE_MATCH_SELECTORS + 1]]
    assert _error(match=seventeen).details == {"max_items": 16, "received": 17}
    assert _error(exclude=seventeen).details == {"max_items": 16, "received": 17}
    # 상한은 match·exclude 각각이다.
    both = _parse(match=sixteen, exclude=sixteen)
    assert len(both.match) == len(both.exclude) == MAX_FEATURE_MATCH_SELECTORS


def test_inactive_catalog_code_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    """카탈로그에 있으면 활성 플래그와 상관없이 받는다(접두의 뜻이 잘 정의된다)."""
    parent = PLACE_CATEGORY_BY_CODE["02000000"]
    fake = dataclasses.replace(
        parent,
        code="02090000",
        tier2_code="09",
        tier2_name="가짜 비활성",
        depth=2,
        parent_code="02000000",
        is_active=False,
    )
    monkeypatch.setitem(PLACE_CATEGORY_BY_CODE, fake.code, fake)
    parsed = _parse(match=["place:02090000"])
    assert parsed.match[0].prefix == "0209"
    assert feature_match_binds(parsed)["cat_keys"] == ["place:0209"]


# ─── 정규화·echo ─────────────────────────────────────────────────────────────────


def test_normalization_is_dedup_and_codepoint_sort_only() -> None:
    parsed = _parse(
        match=["place:02020000", "place", "event", "place:02010000", "place", "event"],
        exclude=["place:06020000", "event:06020000", "place:06020000"],
    )
    # 포함 관계(place ⊇ place:X)는 지우지 않는다 — 합집합이라 결과가 같다.
    assert parsed.echo() == {
        "match": ["event", "place", "place:02010000", "place:02020000"],
        "exclude": ["event:06020000", "place:06020000"],
    }
    assert [s.raw for s in parsed.match] == sorted(s.raw for s in parsed.match)


def test_only_exclude_echoes_empty_match() -> None:
    parsed = _parse(exclude=["notice"])
    assert parsed.echo() == {"match": [], "exclude": ["notice"]}
    assert parsed.effective_kinds is None


def test_effective_kinds_come_from_match_only() -> None:
    parsed = _parse(match=["place:02010000", "event"], exclude=["route"])
    assert parsed.effective_kinds == frozenset({"place", "event"})


# ─── 접두 helper (카탈로그를 런타임에 순회한다) ─────────────────────────────────


def _ancestors(code: str) -> set[str]:
    seen: set[str] = set()
    parent = PLACE_CATEGORY_BY_CODE[code].parent_code
    while parent is not None:
        seen.add(parent)
        parent = PLACE_CATEGORY_BY_CODE[parent].parent_code
    return seen


def test_subtree_prefix_matches_parent_chain_descendants() -> None:
    """B ≠ A: B가 A의 parent_code 사슬상 자손 ⇔ B가 category_subtree_prefix(A)로 시작."""
    roots = [c for c in PLACE_CATEGORY_DEFINITIONS if c.depth >= 1]
    assert roots
    for a in roots:
        prefix = category_subtree_prefix(a.code)
        for b in PLACE_CATEGORY_DEFINITIONS:
            if b.code == a.code:
                continue
            assert (a.code in _ancestors(b.code)) == b.code.startswith(prefix), (a.code, b.code)


def test_subtree_prefix_agrees_with_existing_private_helpers() -> None:
    for category in PLACE_CATEGORY_DEFINITIONS:
        if category.depth < 1:
            continue
        expected = category_subtree_prefix(category.code)
        assert expected == presentation._category_prefix(PlaceCategoryCode(category.code))
        assert expected == search_region._category_prefix(category)


def test_subtree_prefix_rejects_depth_zero_and_unknown_codes() -> None:
    depth_zero = [c.code for c in PLACE_CATEGORY_DEFINITIONS if c.depth == 0]
    assert depth_zero
    for code in [*depth_zero, "99000000", "02019900", "bogus"]:
        with pytest.raises(ValueError, match="category code"):
            category_subtree_prefix(code)


# ─── 바인드 builder 불변식(설계 §4.1) ────────────────────────────────────────────

_CAT_GROUP = ("cat_prefixes", "cat_kinds", "cat_keys")
_EXCL_GROUP = ("excl_prefixes", "excl_kinds", "excl_keys")

_DEFAULT_KINDS = ["event", "notice", "place", "price"]
_BUILDER_CASES: list[tuple[list[str] | None, list[str] | None]] = [
    (_DEFAULT_KINDS, [f"{k}:06020000" for k in _DEFAULT_KINDS]),
    (["place:02010000"], ["place:06020000"]),
    (["event", "place:02010000", "place:02020000"], ["event:06020000", "place:06020000"]),
    (None, ["notice"]),
    (["place"], ["place"]),
    (["place:01000000", "price"], ["price", "place:06020000"]),
    (["route"], None),
]


def test_no_selector_binds_are_all_null() -> None:
    binds = feature_match_binds()
    assert binds == dict.fromkeys(FEATURE_MATCH_BIND_NAMES)
    assert feature_match_binds(None) == binds


@pytest.mark.parametrize(("match", "exclude"), _BUILDER_CASES)
def test_builder_invariants(match: list[str] | None, exclude: list[str] | None) -> None:
    parsed = _parse(match, exclude)
    binds = feature_match_binds(parsed)
    assert set(binds) == set(FEATURE_MATCH_BIND_NAMES)
    # 1. 안 쓰는 갈래는 NULL — 빈 배열이 없다.
    for name, value in binds.items():
        assert value is None or len(value) > 0, name
    # 2. 갈래 단위로 함께 NULL이거나 함께 비어 있지 않다.
    for group in (_CAT_GROUP, _EXCL_GROUP):
        assert len({binds[name] is None for name in group}) == 1, group
    # 3. 모든 exclude 선택자는 key 하나를 낸다(kind 전체면 ``<kind>:``).
    expected_excl_keys = {
        f"{s.kind}:{s.prefix if s.prefix is not None else ''}" for s in parsed.exclude
    }
    assert set(binds["excl_keys"] or []) == expected_excl_keys
    # 4. kind 전체 제외는 excl_prefixes에 ''도 넣는다.
    if any(s.prefix is None for s in parsed.exclude):
        assert "" in (binds["excl_prefixes"] or [])
    # 5. match의 kind 전체 선택자는 whole_kinds로만 — cat 갈래에 빈 접두가 없다.
    assert set(binds["whole_kinds"] or []) == {s.kind for s in parsed.match if s.prefix is None}
    assert "" not in (binds["cat_prefixes"] or [])
    assert all(not key.endswith(":") for key in binds["cat_keys"] or [])
    # 6. 배열은 중복 없이 코드포인트 순이다.
    for name, value in binds.items():
        if value is not None:
            assert value == sorted(set(value)), name


def test_whole_kind_exclude_bind_shape() -> None:
    binds = feature_match_binds(_parse(exclude=["notice"]))
    assert binds == {
        "whole_kinds": None,
        "cat_prefixes": None,
        "cat_kinds": None,
        "cat_keys": None,
        "excl_prefixes": [""],
        "excl_kinds": ["notice"],
        "excl_keys": ["notice:"],
    }


def test_design_table_bind_values() -> None:
    """설계 §4.1 표의 두 열(PinVi 기본 요청, {음식점})."""
    kinds = ["event", "notice", "place", "price"]
    default = feature_match_binds(
        _parse(match=kinds, exclude=[f"{k}:06020000" for k in kinds])
    )
    assert default == {
        "whole_kinds": kinds,
        "cat_prefixes": None,
        "cat_kinds": None,
        "cat_keys": None,
        "excl_prefixes": ["0602"],
        "excl_kinds": kinds,
        "excl_keys": [f"{k}:0602" for k in kinds],
    }
    food = feature_match_binds(_parse(match=["place:02010000"], exclude=["place:06020000"]))
    assert food == {
        "whole_kinds": None,
        "cat_prefixes": ["0201"],
        "cat_kinds": ["place"],
        "cat_keys": ["place:0201"],
        "excl_prefixes": ["0602"],
        "excl_kinds": ["place"],
        "excl_keys": ["place:0602"],
    }


def test_fragment_bind_names_equal_helper_keys() -> None:
    """조각에 나오는 바인드 이름 집합 = helper가 주는 키 집합(설계 §4.4)."""
    fragment = feature_repo._feature_match_filter_sql("f")
    names = set(re.findall(r"(?<![:\w]):([a-z_]+)\b", fragment))
    assert names == set(FEATURE_MATCH_BIND_NAMES) == set(feature_match_binds())


def test_fragment_is_shared_by_every_in_bounds_statement() -> None:
    """items 두 변형과 cluster 모든 갈래가 같은 조각을 쓴다(묶음 = 항목의 단일 술어)."""
    statements = {
        "items": feature_repo._FEATURES_IN_BBOX_SQL,
        "items+geometry": feature_repo._FEATURES_IN_BBOX_WITH_GEOMETRY_SQL,
        **{f"cluster[{u}]": s for u, s in feature_repo._CLUSTER_BBOX_SQL_BY_UNIT.items()},
        **{
            f"point-only[{u}]": s
            for u, s in feature_repo._CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT.items()
        },
    }
    for name, sql in statements.items():
        aliases = re.findall(r"AND (\w+)\.kind = ANY \(CAST\(:whole_kinds", sql)
        assert aliases, name
        for alias in set(aliases):
            assert feature_repo._feature_match_filter_sql(alias) in sql, name
        assert "ST_Transform" not in feature_repo._feature_match_filter_sql("f")
    # cluster 전 kind 판: point·clipped·inside·notice 네 갈래, point-only 판: point·notice 두 갈래.
    assert feature_repo._CLUSTER_BBOX_SQL_BY_UNIT["sido"].count(":whole_kinds AS text[]))") == 4
    assert (
        feature_repo._CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT["sido"].count(
            ":whole_kinds AS text[]))"
        )
        == 2
    )


# ─── cluster 갈래 판정(§3.5) ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("legacy", "match", "exclude", "geometry"),
    [
        (None, None, None, True),
        (["place"], None, None, False),
        (["place", "route"], None, None, True),
        (None, ["place"], None, False),
        (None, ["place:02010000"], None, False),
        (None, ["place:02010000", "event"], ["place:06020000"], False),
        (None, ["route"], None, True),
        (None, ["area:01020101"], None, True),
        # exclude는 실효 kind를 넓히지 않는다 — exclude만 있으면 제한 없음.
        (None, None, ["notice"], True),
        (None, ["place"], ["route"], False),
    ],
)
def test_cluster_geometry_arm_follows_effective_kinds(
    legacy: list[str] | None,
    match: list[str] | None,
    exclude: list[str] | None,
    geometry: bool,
) -> None:
    feature_match = parse_feature_match(match, exclude)
    assert feature_repo._cluster_needs_geometry_arm(legacy, feature_match) is geometry
