"""ADR-134 선택자 ``match``(OR)·``exclude``(우선) — in-bounds items와 cluster가 같은 술어인가.

설계 §2.3 표의 Map 쪽 행을 그대로 돌린다. 기대 집합은 SQL이 아니라 아래 Python 참조 구현
(``_reference``)이 정한다 — "선택자가 feature에 맞는다 ⇔ kind가 같고, 코드가 있으면 저장 분류가
그 코드의 하위 분류 접두로 시작한다". 각 경우에서

1. items(경량·geometry 두 변형)의 feature 집합 = 참조 구현의 기대 집합,
2. 읍면동 cluster의 묶음 집합 = items의 행정코드 집합(feature마다 읍면동 코드를 따로 줬으므로
   묶음 하나 = feature 하나 — 묶음과 항목의 **membership**이 같다),

를 본다. 그 밖에 cluster SQL 갈래 판정(옛 ``kind=place``·``match=place:*``는 point 전용 #1455,
route 선택은 geometry 갈래)과, 선택자를 안 보낸 요청의 EXPLAIN이 조각을 뺀 SQL과 글자까지 같은지를
고정한다. 설계 정본은 ``docs/architecture/feature-match-selectors.md``.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.category import category_subtree_prefix
from kortravelmap.core.feature_match import parse_feature_match
from kortravelmap.infra import feature_repo
from kortravelmap.infra.feature_repo import bbox_arm_binds, feature_match_binds
from tests.integration._feature_ids import feature_uuid
from tests.integration._subtype_seed import seed_feature_subtype

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone(timedelta(hours=9)))
_BBOX = {"min_lon": 127.0, "min_lat": 37.0, "max_lon": 127.1, "max_lat": 37.1}

#: (라벨, kind, 저장 분류). 모두 bbox 안이고 읍면동 코드가 서로 다르다.
_SEED: tuple[tuple[str, str, str], ...] = (
    ("fm:food-leaf", "place", "02010100"),
    ("fm:food-tier2", "place", "02010000"),
    # 카탈로그 밖이지만 0201 하위 — 접두 판정이라 place:02010000에 든다(잎 전개는 놓친다).
    ("fm:food-off-catalog", "place", "02019900"),
    # 식음 Tier1만 — 음식점·카페 어느 쪽에도 들지 않는다.
    ("fm:food-tier1", "place", "02000000"),
    ("fm:cafe", "place", "02020100"),
    ("fm:lodging", "place", "03010000"),
    ("fm:tour-tier1", "place", "01000000"),
    ("fm:beach", "place", "01050100"),
    ("fm:fuel", "place", "06020000"),
    ("fm:festival", "event", "01090000"),
    ("fm:notice", "notice", "99000000"),
    ("fm:price-rest-area", "price", "06040101"),
    ("fm:price-fuel", "price", "06020000"),
    # bbox 변을 가로지르는 route — cluster geometry 갈래(교차 부분 위의 점)를 탄다.
    ("fm:route", "route", "01080500"),
)
_ROUTE_WKT = "LINESTRING(126.95 37.05, 127.05 37.05)"
_DEFAULT_KINDS = ("event", "notice", "place", "price")


def _fuel_exclude(kinds: tuple[str, ...]) -> list[str]:
    return [f"{kind}:06020000" for kind in kinds]


#: 설계 §2.3의 Map 쪽 행(PinVi가 실효 kind마다 붙이는 주유소 exclude 포함) + §4.1·§6.1 시험.
_CASES: dict[str, tuple[list[str] | None, list[str] | None]] = {
    "default-4-kinds-minus-fuel": (list(_DEFAULT_KINDS), _fuel_exclude(_DEFAULT_KINDS)),
    "place": (["place"], _fuel_exclude(("place",))),
    "event": (["event"], _fuel_exclude(("event",))),
    "food": (["place:02010000"], _fuel_exclude(("place",))),
    "event+food+cafe": (
        ["event", "place:02010000", "place:02020000"],
        _fuel_exclude(("event", "place")),
    ),
    "notice+lodging": (["notice", "place:03000000"], _fuel_exclude(("notice", "place"))),
    "price+tourism-no-festival": (
        ["place:01000000", "price"],
        _fuel_exclude(("place", "price")),
    ),
    "place-union-food": (["place", "place:02010000"], _fuel_exclude(("place",))),
    "fuel-group-is-empty": (["place:06020000"], _fuel_exclude(("place",))),
    "exclude-whole-kind-only": (None, ["notice"]),
    "match-place-exclude-place": (["place"], ["place"]),
    "exclude-wins-over-match": (["place:02000000"], ["place:02020000"]),
    "route": (["route"], None),
}


def _matches(selector: str, kind: str, category: str) -> bool:
    selector_kind, _, code = selector.partition(":")
    if selector_kind != kind:
        return False
    return not code or category.startswith(category_subtree_prefix(code))


def _reference(match: list[str] | None, exclude: list[str] | None) -> set[str]:
    """설계 §2.1 의미의 참조 구현(SQL과 독립)."""
    expected: set[str] = set()
    for label, kind, category in _SEED:
        included = not match or any(_matches(s, kind, category) for s in match)
        excluded = any(_matches(s, kind, category) for s in exclude or [])
        if included and not excluded:
            expected.add(label)
    return expected


def _dong(index: int) -> str:
    return f"11110{index + 101:05d}"


async def _seed(session: AsyncSession) -> dict[str, str]:
    """``_SEED``를 넣고 읍면동 코드 → 라벨을 돌려준다."""
    by_dong: dict[str, str] = {}
    for index, (label, kind, category) in enumerate(_SEED):
        dong = _dong(index)
        by_dong[dong] = label
        is_route = kind == "route"
        await session.execute(
            text(
                """
                INSERT INTO feature.features (
                    feature_id, kind, name, category, coord,
                    lifecycle_state, publication_state, quality_state, updated_at,
                    sido_code, sigungu_code, legal_dong_code
                )
                VALUES (
                    :fid, :kind, :name, :category,
                    CASE WHEN CAST(:has_coord AS boolean) THEN
                      x_extension.ST_SetSRID(
                        x_extension.ST_MakePoint(
                          CAST(:lon AS double precision), CAST(:lat AS double precision)
                        ), 4326
                      )
                    END,
                    'active', 'published', 'valid', :ts, '11', '11110', :dong
                )
                """
            ),
            {
                "fid": feature_uuid(label),
                "kind": kind,
                "name": label,
                "category": category,
                "has_coord": not is_route,
                "lon": 127.001 + index * 0.005,
                "lat": 37.05,
                "ts": _NOW,
                "dong": dong,
            },
        )
        await seed_feature_subtype(
            session,
            feature_id=feature_uuid(label),
            kind=kind,
            geom_wkt=_ROUTE_WKT if is_route else None,
        )
    await session.flush()
    return by_dong


def _labels_of(rows: list[dict[str, Any]]) -> set[str]:
    by_id = {feature_uuid(label): label for label, _, _ in _SEED}
    return {by_id[str(row["feature_id"])] for row in rows}


async def test_or_semantics_items_and_clusters_share_membership(
    migrated_session: AsyncSession,
) -> None:
    by_dong = await _seed(migrated_session)
    for name, (match, exclude) in _CASES.items():
        feature_match = parse_feature_match(match, exclude)
        expected = _reference(match, exclude)
        light = await feature_repo.features_in_bbox(
            migrated_session, **_BBOX, price_stale_hide_days=None, feature_match=feature_match
        )
        geometry = await feature_repo.features_in_bbox(
            migrated_session,
            **_BBOX,
            include_geometry=True,
            price_stale_hide_days=None,
            feature_match=feature_match,
        )
        clusters = await feature_repo.cluster_features_in_bbox(
            migrated_session,
            **_BBOX,
            cluster_unit="eupmyeondong",
            feature_match=feature_match,
        )
        assert _labels_of(light) == expected, name
        assert _labels_of(geometry) == expected, name
        assert {by_dong[c["cluster_key"]] for c in clusters} == expected, name
        assert all(c["feature_count"] == 1 for c in clusters), name
        sido = await feature_repo.cluster_features_in_bbox(
            migrated_session, **_BBOX, cluster_unit="sido", feature_match=feature_match
        )
        assert sum(c["feature_count"] for c in sido) == len(expected), name


async def test_semantic_rows_of_the_design_table(migrated_session: AsyncSession) -> None:
    """참조 구현이 설계 표와 같은 답을 내는지 몇 행을 손으로 못박는다(참조 구현 자체의 회귀)."""
    await _seed(migrated_session)
    assert _reference(*_CASES["food"]) == {"fm:food-leaf", "fm:food-tier2", "fm:food-off-catalog"}
    assert "fm:festival" not in _reference(*_CASES["price+tourism-no-festival"])
    assert _reference(*_CASES["price+tourism-no-festival"]) == {
        "fm:tour-tier1",
        "fm:beach",
        "fm:price-rest-area",
    }
    assert _reference(*_CASES["fuel-group-is-empty"]) == set()
    assert _reference(*_CASES["match-place-exclude-place"]) == set()
    assert "fm:notice" not in _reference(*_CASES["exclude-whole-kind-only"])
    assert "fm:route" in _reference(*_CASES["exclude-whole-kind-only"])
    assert _reference(*_CASES["exclude-wins-over-match"]) == {
        "fm:food-leaf",
        "fm:food-tier2",
        "fm:food-off-catalog",
        "fm:food-tier1",
    }
    default = _reference(*_CASES["default-4-kinds-minus-fuel"])
    assert {"fm:fuel", "fm:price-fuel", "fm:route"}.isdisjoint(default)
    assert {"fm:notice", "fm:festival", "fm:price-rest-area"} <= default


async def test_no_selector_request_is_unchanged(migrated_session: AsyncSession) -> None:
    """선택자 없는 요청(옛 kind×4 포함)은 조각이 없던 때와 같은 결과다."""
    await _seed(migrated_session)
    legacy = list(_DEFAULT_KINDS)
    rows = await feature_repo.features_in_bbox(
        migrated_session, **_BBOX, kinds=legacy, price_stale_hide_days=None
    )
    # 옛 계열에는 주유소 제외가 없다 — 오늘과 같다.
    assert _labels_of(rows) == {label for label, kind, _ in _SEED if kind in legacy}
    everything = await feature_repo.features_in_bbox(
        migrated_session, **_BBOX, price_stale_hide_days=None
    )
    assert _labels_of(everything) == {label for label, _, _ in _SEED}


async def _xact_st_intersects_calls(session: AsyncSession) -> int:
    value = await session.scalar(
        text(
            "SELECT COALESCE(sum(pg_stat_get_xact_function_calls(p.oid)), 0) "
            "FROM pg_proc AS p WHERE p.proname = 'st_intersects'"
        )
    )
    return int(value or 0)


@pytest.mark.parametrize(
    ("legacy_kinds", "match", "exclude", "geometry_arm"),
    [
        (["place"], None, None, False),
        (None, ["place"], None, False),
        (None, ["place:02010000"], ["place:06020000"], False),
        (None, ["route"], None, True),
        # exclude는 실효 kind를 넓히지 않는다 — exclude만이면 제한 없음(geometry 갈래).
        (None, None, ["notice"], True),
    ],
)
async def test_cluster_branch_follows_effective_kinds(
    migrated_session: AsyncSession,
    legacy_kinds: list[str] | None,
    match: list[str] | None,
    exclude: list[str] | None,
    geometry_arm: bool,
) -> None:
    """point 전용 SQL(#1455)은 ST_Intersects를 부르지 않는다. bbox를 가로지르는 route가 있으면
    geometry 갈래는 부른다."""
    await _seed(migrated_session)
    await migrated_session.execute(text("SET LOCAL track_functions = 'all'"))
    before = await _xact_st_intersects_calls(migrated_session)
    await feature_repo.cluster_features_in_bbox(
        migrated_session,
        **_BBOX,
        cluster_unit="sido",
        kinds=legacy_kinds,
        feature_match=parse_feature_match(match, exclude),
    )
    called = await _xact_st_intersects_calls(migrated_session) > before
    assert called is geometry_arm


# ─── 선택자 없는 요청의 계획 = 조각을 뺀 SQL의 계획 (설계 §4.3, R1) ─────────────────


def _strip_fragment(sql: str) -> str:
    stripped = sql
    for alias in ("f", "cluster_point"):
        stripped = stripped.replace(feature_repo._feature_match_filter_sql(alias), "")
    # 갈래를 통째로 끄는 조건에도 선택자가 있다. 옛 ``kinds`` 부분만 남긴다.
    for kind in ("place", "notice"):
        selectable = feature_repo._kind_selectable_sql(kind)
        stripped = stripped.replace(selectable, selectable.partition("\n")[0])
    assert stripped != sql
    assert ":whole_kinds" not in stripped
    return stripped


async def _explain_lines(
    session: AsyncSession, sql: str, params: dict[str, Any]
) -> list[str]:
    rows = (
        await session.execute(text("EXPLAIN (VERBOSE, COSTS OFF) " + sql), params)
    ).scalars().all()
    # 바인드 번호($n)는 바인드 수가 달라 어긋날 수 있으므로 지운다
    # (값으로 접힌 상수는 그대로 남는다).
    return [re.sub(r"\$\d+", "$?", str(line)) for line in rows]


_ITEM_PARAMS: dict[str, Any] = {
    **_BBOX,
    "categories": None,
    "providers": None,
    "attributes": None,
    "cursor_feature_id": None,
    "limit": 501,
    "price_stale_hide_days": None,
}
_CLUSTER_PARAMS: dict[str, Any] = {
    **_BBOX,
    "categories": None,
    "providers": None,
    "attributes": None,
    "limit": 501,
}


@pytest.mark.parametrize("kinds", [list(_DEFAULT_KINDS), None], ids=["legacy-kind-x4", "no-kind"])
@pytest.mark.parametrize(
    "statement",
    ["items", "items+geometry", "cluster-point-only", "cluster-all"],
)
async def test_explain_without_selectors_equals_sql_without_fragment(
    migrated_session: AsyncSession, statement: str, kinds: list[str] | None
) -> None:
    await _seed(migrated_session)
    for table in ("feature.features", "feature.feature_cluster_points"):
        await migrated_session.execute(text(f"ANALYZE {table}"))
    sql, params = {
        "items": (feature_repo._FEATURES_IN_BBOX_SQL, _ITEM_PARAMS),
        "items+geometry": (feature_repo._FEATURES_IN_BBOX_WITH_GEOMETRY_SQL, _ITEM_PARAMS),
        "cluster-point-only": (
            feature_repo._CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT["sido"],
            _CLUSTER_PARAMS,
        ),
        "cluster-all": (feature_repo._CLUSTER_BBOX_SQL_BY_UNIT["sido"], _CLUSTER_PARAMS),
    }[statement]
    if statement.startswith("items"):
        params = {**params, **bbox_arm_binds(kinds)}
    with_fragment = await _explain_lines(
        migrated_session, sql, {**params, "kinds": kinds, **feature_match_binds()}
    )
    without_fragment = await _explain_lines(
        migrated_session, _strip_fragment(sql), {**params, "kinds": kinds}
    )
    assert with_fragment == without_fragment
    assert not any("^@" in line or "whole_kinds" in line for line in with_fragment)


async def test_explain_with_selectors_keeps_fragment_in_filter(
    migrated_session: AsyncSession,
) -> None:
    """대조군 — 선택자가 있으면 접두 검사가 Filter에 남는다(접힘 시험이 공허하지 않다)."""
    await _seed(migrated_session)
    kinds = list(_DEFAULT_KINDS)
    lines = await _explain_lines(
        migrated_session,
        feature_repo._CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT["sido"],
        {
            **_CLUSTER_PARAMS,
            "kinds": None,
            **feature_match_binds(parse_feature_match(kinds, _fuel_exclude(tuple(kinds)))),
        },
    )
    assert any("^@" in line for line in lines)
    # 종료 행사와 중복 공항은 feature_id 집합을 한 번 해시한다. 선택자 자체가
    # 행마다 하위 쿼리를 호출하는 계획은 여전히 허용하지 않는다.
    for line in lines:
        if "cluster_point" in line:
            assert "SubPlan" not in re.sub(
                r"cluster_point\.feature_id = \(hashed SubPlan \d+\)", "", line
            )


# ─── 선택도 추정 (리뷰 A Medium) ─────────────────────────────────────────────────
# (kind, 접두) 연결 문자열 검사는 통계가 없어 planner가 행 수를 수백 배 낮게 본다 — items 경로가
# 그 추정으로 nested loop를 골라 candidates CTE를 행마다 다시 훑었다. 칩 하나짜리 분류 선택자(kind
# 하나)에는 연결 검사가 걸리지 않아야 하고, 추정이 실제의 10배 안에 있어야 한다.

_BULK_SEED_SQL = """
INSERT INTO feature.features (
    feature_id, kind, name, category, coord,
    lifecycle_state, publication_state, quality_state, updated_at,
    sido_code, sigungu_code, legal_dong_code
)
SELECT
    gen_random_uuid(),
    CASE WHEN g % 10 = 0 THEN 'event' WHEN g % 10 = 1 THEN 'price' ELSE 'place' END,
    'fm-bulk ' || g,
    (ARRAY['02010100','02010000','02020100','03010000','01050100','06020000',
           '05010000','01000000'])[1 + (g % 8)],
    x_extension.ST_SetSRID(
        x_extension.ST_MakePoint(127.0 + (g % 100) * 0.001, 37.0 + (g / 100) * 0.001), 4326
    ),
    'active', 'published', 'valid', :ts, '11', '11110', '1111010100'
FROM generate_series(1, 4000) AS g
"""


async def _estimate_vs_actual(
    session: AsyncSession, binds: dict[str, Any]
) -> tuple[float, float]:
    fragment = feature_repo._feature_match_filter_sql("f")
    plan = (
        await session.execute(
            text(
                "EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) "
                f"SELECT f.feature_id FROM feature.features AS f WHERE TRUE {fragment}"
            ),
            binds,
        )
    ).scalar_one()
    node = plan[0]["Plan"]
    return float(node["Plan Rows"]), float(node["Actual Rows"])


@pytest.mark.parametrize(
    ("match", "exclude"),
    [
        (["place:02010000"], ["place:06020000"]),
        (["place:02020000"], None),
        (["place:03000000"], ["place:06020000"]),
        (["event", "place:02010000", "place:02020000"], ["event:06020000", "place:06020000"]),
        (list(_DEFAULT_KINDS), _fuel_exclude(_DEFAULT_KINDS)),
    ],
)
async def test_category_selector_estimate_is_close_to_actual(
    migrated_session: AsyncSession, match: list[str], exclude: list[str] | None
) -> None:
    await migrated_session.execute(text(_BULK_SEED_SQL), {"ts": _NOW})
    await migrated_session.execute(text("ANALYZE feature.features"))
    binds = feature_match_binds(parse_feature_match(match, exclude))
    assert binds["cat_pair_keys"] is None
    assert binds["excl_pair_keys"] is None
    estimated, actual = await _estimate_vs_actual(migrated_session, binds)
    assert actual > 0
    assert actual / 10 <= estimated <= actual * 10, (estimated, actual)


async def test_pair_key_check_is_what_breaks_the_estimate(migrated_session: AsyncSession) -> None:
    """대조군 — 같은 선택자에 연결 문자열 짝 검사를 억지로 걸면 추정이 10배 넘게 낮아진다.

    위 시험이 공허하지 않음(짝 검사를 다시 상시로 걸면 잡힌다)을 보인다.
    """
    await migrated_session.execute(text(_BULK_SEED_SQL), {"ts": _NOW})
    await migrated_session.execute(text("ANALYZE feature.features"))
    binds = feature_match_binds(parse_feature_match(["place:02010000"], None))
    estimated, actual = await _estimate_vs_actual(
        migrated_session, {**binds, "cat_pair_keys": ["place:0201"]}
    )
    assert estimated < actual / 10, (estimated, actual)
