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
    MAX_FEATURE_MATCH_SELECTOR_LENGTH,
    MAX_FEATURE_MATCH_SELECTORS,
    FeatureMatch,
    FeatureMatchError,
    FeatureSelector,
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
    assert _error(match=seventeen).details == {
        "parameter": "match",
        "max_items": 16,
        "received": 17,
    }
    assert _error(match=sixteen, exclude=seventeen).details == {
        "parameter": "exclude",
        "max_items": 16,
        "received": 17,
    }
    # 상한은 match·exclude 각각이다.
    both = _parse(match=sixteen, exclude=sixteen)
    assert len(both.match) == len(both.exclude) == MAX_FEATURE_MATCH_SELECTORS


@pytest.mark.parametrize("parameter", ["match", "exclude"])
def test_overlong_values_are_rejected_without_echo(parameter: str) -> None:
    """25자(kind 16 + ``:`` + 8자리)를 넘는 값은 문법을 보기 전에 거절하고 원문을 되돌리지
    않는다."""
    longest = "a" * 16 + ":02010000"
    assert len(longest) == MAX_FEATURE_MATCH_SELECTOR_LENGTH == 25
    # 25자까지는 길이 검사를 지나 다음 단계(kind)에서 거절된다.
    assert _error(**{parameter: [longest]}).details == {"unknown_kinds": ["a" * 16]}
    error = _error(**{parameter: ["place:" + "1" * 5000]})
    assert error.details == {"parameter": parameter, "max_length": 25}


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
    assert feature_match_binds(parsed)["cat_prefixes"] == ["0209"]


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
            assert search_region._category_prefix(category) == category.code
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

_CAT_GROUP = ("cat_prefixes", "cat_kinds")
_EXCL_GROUP = ("excl_prefixes", "excl_kinds")

_DEFAULT_KINDS = ["event", "notice", "place", "price"]
_BUILDER_CASES: list[tuple[list[str] | None, list[str] | None]] = [
    (_DEFAULT_KINDS, [f"{k}:06020000" for k in _DEFAULT_KINDS]),
    (["place:02010000"], ["place:06020000"]),
    (["event", "place:02010000", "place:02020000"], ["event:06020000", "place:06020000"]),
    (None, ["notice"]),
    (["place"], ["place"]),
    (["place:01000000", "price"], ["price", "place:06020000"]),
    (["route"], None),
    # kind 둘 × 접두 둘인데 짝은 둘뿐 — 짝 key가 필요하다.
    (["place:02010000", "price:06040000"], ["place:03000000", "price:06020000"]),
    # kind 전체 제외와 분류 제외가 섞인다.
    (["place", "event"], ["notice", "place:06020000", "event"]),
]


def _pairs(binds: dict[str, list[str] | None], side: str) -> set[tuple[str, str]]:
    """바인드가 뜻하는 (kind, 접두) 짝 집합 — 짝 key가 없으면 kind × 접두 곱."""
    prefixes = binds[f"{side}_prefixes"]
    kinds = binds[f"{side}_kinds"]
    if prefixes is None or kinds is None:
        return set()
    pair_keys = binds[f"{side}_pair_keys"]
    if pair_keys is None:
        return {(kind, prefix) for kind in kinds for prefix in prefixes}
    return {(key.split(":")[0], key.split(":")[1]) for key in pair_keys}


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
    # 2. 갈래 단위로 함께 NULL이거나 함께 비어 있지 않다. 짝 key는 곱과 다를 때만.
    for side, group in (("cat", _CAT_GROUP), ("excl", _EXCL_GROUP)):
        assert len({binds[name] is None for name in group}) == 1, group
        pair_keys = binds[f"{side}_pair_keys"]
        if pair_keys is not None:
            prefixes, kinds = binds[f"{side}_prefixes"] or [], binds[f"{side}_kinds"] or []
            assert len(pair_keys) < len(prefixes) * len(kinds)
    # 3. 모든 exclude 선택자가 바인드에 드러난다(정확히 그 집합).
    assert set(binds["excl_whole_kinds"] or []) == {
        s.kind for s in parsed.exclude if s.prefix is None
    }
    assert _pairs(binds, "excl") == {
        (s.kind, s.prefix) for s in parsed.exclude if s.prefix is not None
    }
    assert _pairs(binds, "cat") == {
        (s.kind, s.prefix) for s in parsed.match if s.prefix is not None
    }
    # 4. 접두 배열에 빈 문자열이 없다(kind 전체 제외는 excl_whole_kinds로만).
    for name in ("cat_prefixes", "excl_prefixes"):
        assert "" not in (binds[name] or []), name
    # 5. match의 kind 전체 선택자는 whole_kinds로만.
    assert set(binds["whole_kinds"] or []) == {s.kind for s in parsed.match if s.prefix is None}
    # 6. 배열은 중복 없이 코드포인트 순이다.
    for name, value in binds.items():
        if value is not None:
            assert value == sorted(set(value)), name


def _starts(value: str, prefixes: list[str] | None) -> bool:
    return any(value.startswith(p) for p in prefixes or [])


def _fragment_model(binds: dict[str, list[str] | None], kind: str, category: str) -> bool:
    """``_feature_match_filter_sql``을 Python으로 옮긴 모형(SQL과 같은 갈래·가드)."""
    whole, prefixes = binds["whole_kinds"], binds["cat_prefixes"]
    pair = f"{kind}:{category}"
    if whole is None and prefixes is None:
        matched = True
    else:
        matched = (whole is not None and kind in whole) or (
            prefixes is not None
            and _starts(category, prefixes)
            and kind in (binds["cat_kinds"] or [])
            and (binds["cat_pair_keys"] is None or _starts(pair, binds["cat_pair_keys"]))
        )
    if kind in (binds["excl_whole_kinds"] or []):
        return False
    excluded = (
        binds["excl_prefixes"] is not None
        and _starts(category, binds["excl_prefixes"])
        and kind in (binds["excl_kinds"] or [])
        and (binds["excl_pair_keys"] is None or _starts(pair, binds["excl_pair_keys"]))
    )
    return matched and not excluded


def _reference(parsed: FeatureMatch, kind: str, category: str) -> bool:
    def hit(selectors: tuple[FeatureSelector, ...]) -> bool:
        return any(
            s.kind == kind and (s.prefix is None or category.startswith(s.prefix))
            for s in selectors
        )

    return (not parsed.match or hit(parsed.match)) and not hit(parsed.exclude)


@pytest.mark.parametrize(("match", "exclude"), _BUILDER_CASES)
def test_binds_encode_exactly_the_selector_semantics(
    match: list[str] | None, exclude: list[str] | None
) -> None:
    """바인드 모형이 선택자 의미(OR·제외 우선·하위 분류 접두)와 모든 kind × 카탈로그 코드에서 같다.

    짝 key를 생략하는 최적화(짝 집합이 kind × 접두 곱일 때)가 의미를 바꾸지 않음을 함께 본다.
    """
    parsed = _parse(match, exclude)
    binds = feature_match_binds(parsed)
    categories = [c.code for c in PLACE_CATEGORY_DEFINITIONS] + ["02019900", "99000000"]
    for kind in ("place", "event", "notice", "price", "weather", "route", "area"):
        for category in categories:
            expected = _reference(parsed, kind, category)
            assert _fragment_model(binds, kind, category) == expected, (kind, category)


def test_whole_kind_exclude_bind_shape() -> None:
    assert feature_match_binds(_parse(exclude=["notice"])) == {
        **dict.fromkeys(FEATURE_MATCH_BIND_NAMES),
        "excl_whole_kinds": ["notice"],
    }
    assert feature_match_binds(_parse(match=["place"], exclude=["place"])) == {
        **dict.fromkeys(FEATURE_MATCH_BIND_NAMES),
        "whole_kinds": ["place"],
        "excl_whole_kinds": ["place"],
    }
    mixed = feature_match_binds(_parse(exclude=["notice", "place:06020000"]))
    assert mixed["excl_whole_kinds"] == ["notice"]
    assert mixed["excl_prefixes"] == ["0602"]
    assert mixed["excl_kinds"] == ["place"]


def test_pair_keys_only_when_pairs_differ_from_the_product() -> None:
    single_kind = feature_match_binds(_parse(match=["place:02010000", "place:02020000"]))
    assert single_kind["cat_pair_keys"] is None
    product = feature_match_binds(
        _parse(match=["place:02010000", "place:03000000", "price:02010000", "price:03000000"])
    )
    assert product["cat_pair_keys"] is None
    sparse = feature_match_binds(_parse(match=["place:02010000", "price:06040000"]))
    assert sparse["cat_pair_keys"] == ["place:0201", "price:0604"]


def test_design_table_bind_values() -> None:
    """설계 §4.1 표의 두 열(PinVi 기본 요청, {음식점})."""
    kinds = ["event", "notice", "place", "price"]
    default = feature_match_binds(
        _parse(match=kinds, exclude=[f"{k}:06020000" for k in kinds])
    )
    assert default == {
        **dict.fromkeys(FEATURE_MATCH_BIND_NAMES),
        "whole_kinds": kinds,
        "excl_prefixes": ["0602"],
        "excl_kinds": kinds,
    }
    food = feature_match_binds(_parse(match=["place:02010000"], exclude=["place:06020000"]))
    assert food == {
        **dict.fromkeys(FEATURE_MATCH_BIND_NAMES),
        "cat_prefixes": ["0201"],
        "cat_kinds": ["place"],
        "excl_prefixes": ["0602"],
        "excl_kinds": ["place"],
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
    # 목록은 원래 점·Pinvi 분류 적용 점·공지·경로/구역 네 갈래.
    for sql, arms in (
        (feature_repo._CLUSTER_BBOX_SQL_BY_UNIT["sido"], 4),
        (feature_repo._CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT["sido"], 2),
        (feature_repo._FEATURES_IN_BBOX_SQL, 4),
        (feature_repo._FEATURES_IN_BBOX_WITH_GEOMETRY_SQL, 4),
    ):
        assert len(re.findall(r"\w\.kind = ANY \(CAST\(:whole_kinds AS text\[\]\)\)", sql)) == arms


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
