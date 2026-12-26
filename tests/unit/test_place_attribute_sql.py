"""장소 속성 필터·코드 fragment가 모든 읽기 경로에 들어 있는지 본다(ADR-121 §7.1).

속성은 source link에서 유도한다 — 필터 술어(``place_attribute_filter_sql``)와 코드 집계
(``place_attribute_codes_sql``)는 각각 한 곳에서만 만들고, 공개·admin 읽기 SQL이 그것을
품는다. 새 읽기 경로가 fragment 없이 생기면(혹은 기존 경로에서 빠지면) 여기서 빨개진다.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from kortravelmap.infra import admin_feature_repo, feature_repo

pytestmark = pytest.mark.unit

#: 필터 fragment의 표식 — 바인드 이름과 묶음 표. 둘 다 있어야 "공용 fragment"다.
_FILTER_MARKERS = (
    "CAST(:attributes AS text[]) IS NULL",
    "FROM attribute_features)",
    feature_repo.attribute_features_cte_sql(),
)
#: 코드 집계 fragment의 표식.
_CODES_MARKER = "AS attribute_codes"


def _filter_sql() -> dict[str, str]:
    """``attribute`` 필터를 받는 읽기 SQL 전부(공개 + admin)."""
    sql: dict[str, str] = {
        "_FEATURES_IN_BBOX_SQL": feature_repo._FEATURES_IN_BBOX_SQL,
        "_FEATURES_IN_BBOX_WITH_GEOMETRY_SQL": feature_repo._FEATURES_IN_BBOX_WITH_GEOMETRY_SQL,
        "_FEATURE_SEARCH_BY_ID_SQL": feature_repo._FEATURE_SEARCH_BY_ID_SQL,
        "_FEATURE_SEARCH_COUNT_SQL": feature_repo._FEATURE_SEARCH_COUNT_SQL,
        "_FEATURE_SEARCH_BY_SCORE_SQL": feature_repo._FEATURE_SEARCH_BY_SCORE_SQL,
        "_FEATURE_SEARCH_SCORE_COUNT_SQL": feature_repo._FEATURE_SEARCH_SCORE_COUNT_SQL,
        "_ADMIN_FEATURES_IN_BBOX_SQL": admin_feature_repo._ADMIN_FEATURES_IN_BBOX_SQL,
    }
    for key, (page, count) in feature_repo._FEATURE_SEARCH_REGION_SQL.items():
        sql[f"_FEATURE_SEARCH_REGION_SQL[{key}]"] = page
        sql[f"_FEATURE_SEARCH_REGION_SQL[{key}].count"] = count
    for sort, statement in feature_repo._NEARBY_SQL_BY_SORT.items():
        sql[f"_NEARBY_SQL_BY_SORT[{sort}]"] = statement
    for sort, statement in feature_repo._NEARBY_COORD_SQL_BY_SORT.items():
        sql[f"_NEARBY_COORD_SQL_BY_SORT[{sort}]"] = statement
    for unit, statement in feature_repo._CLUSTER_BBOX_SQL_BY_UNIT.items():
        sql[f"_CLUSTER_BBOX_SQL_BY_UNIT[{unit}]"] = statement
    for unit, statement in feature_repo._CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT.items():
        sql[f"_CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT[{unit}]"] = statement
    for unit, statement in admin_feature_repo._ADMIN_CLUSTER_BBOX_SQL_BY_UNIT.items():
        sql[f"_ADMIN_CLUSTER_BBOX_SQL_BY_UNIT[{unit}]"] = statement
    for sort in sorted(admin_feature_repo._ADMIN_FEATURE_SORT_KEYS):
        for order in ("asc", "desc"):
            sql[f"_admin_features_sql({sort},{order})"] = admin_feature_repo._admin_features_sql(
                sort=sort, order=order
            )
    return sql


def _codes_sql() -> dict[str, str]:
    """행마다 ``attribute_codes``를 싣는 page SQL 전부."""
    sql: dict[str, str] = {
        "_FEATURES_IN_BBOX_SQL": feature_repo._FEATURES_IN_BBOX_SQL,
        "_FEATURES_IN_BBOX_WITH_GEOMETRY_SQL": feature_repo._FEATURES_IN_BBOX_WITH_GEOMETRY_SQL,
        "_FEATURE_SEARCH_BY_ID_SQL": feature_repo._FEATURE_SEARCH_BY_ID_SQL,
        "_FEATURE_SEARCH_BY_SCORE_SQL": feature_repo._FEATURE_SEARCH_BY_SCORE_SQL,
        "_FEATURES_CONTAINED_IN_AREA_SQL": feature_repo._FEATURES_CONTAINED_IN_AREA_SQL,
        "_ADMIN_FEATURES_IN_BBOX_SQL": admin_feature_repo._ADMIN_FEATURES_IN_BBOX_SQL,
    }
    for key, (page, _count) in feature_repo._FEATURE_SEARCH_REGION_SQL.items():
        sql[f"_FEATURE_SEARCH_REGION_SQL[{key}]"] = page
    for sort, statement in feature_repo._NEARBY_SQL_BY_SORT.items():
        sql[f"_NEARBY_SQL_BY_SORT[{sort}]"] = statement
    for sort, statement in feature_repo._NEARBY_COORD_SQL_BY_SORT.items():
        sql[f"_NEARBY_COORD_SQL_BY_SORT[{sort}]"] = statement
    return sql


def test_every_attribute_filtered_read_embeds_the_shared_fragment() -> None:
    statements = _filter_sql()
    # 열거가 조용히 줄면(이름이 바뀌어 dict가 비면) 검사가 대상을 잃는다.
    assert len(statements) >= 30
    fragment = feature_repo.place_attribute_filter_sql("cluster_point")
    for name, sql in statements.items():
        for marker in _FILTER_MARKERS:
            assert marker in sql, f"{name}: 장소 속성 필터 fragment 누락({marker})"
        assert sql.count("attribute_features AS MATERIALIZED (") == 1, name
        assert "attributes" in set(text(sql)._bindparams), name
    # fragment 자체도 다시 구현되지 않았는지 — 공개 bbox 경로는 정확히 그 문자열을 품는다.
    # 갈래마다 id를 고르는 자리(LIMIT 앞)에 있어야 page가 줄지 않는다.
    for arm in ("pick_points", "pick_notices", "pick_geometries"):
        picked = feature_repo._FEATURES_IN_BBOX_SQL.split(f"CAST(:{arm} AS boolean)")[1]
        assert fragment in picked[: picked.index("LIMIT :limit")], arm
    # UNION 두 갈래(point·geometry arm)를 가진 SQL은 **갈래마다** 필터가 있어야 한다 — 표식이
    # 어딘가에 하나만 있어도 통과하던 검사는 한 갈래가 빠져도 초록이었다(적대 리뷰).
    two_arm = {
        **{f"cluster[{unit}]": sql for unit, sql in feature_repo._CLUSTER_BBOX_SQL_BY_UNIT.items()},
        "_ADMIN_FEATURES_IN_BBOX_SQL": admin_feature_repo._ADMIN_FEATURES_IN_BBOX_SQL,
    }
    for name, sql in two_arm.items():
        assert sql.count(_FILTER_MARKERS[0]) >= 2, f"{name}: 갈래 하나에 필터가 없다"


def _driven_sql() -> dict[str, tuple[str, str]]:
    """속성 장소에서 출발하는 문장과 그 바탕 문장."""
    items = feature_repo._FEATURES_IN_BBOX_BY_ATTRIBUTE_SQL
    pairs = {
        "items": (items[False], feature_repo._FEATURES_IN_BBOX_SQL),
        "items+geometry": (items[True], feature_repo._FEATURES_IN_BBOX_WITH_GEOMETRY_SQL),
        "search": (
            feature_repo._FEATURE_SEARCH_BY_ATTRIBUTE_SQL,
            feature_repo._FEATURE_SEARCH_BY_ID_SQL,
        ),
        "search.count": (
            feature_repo._FEATURE_SEARCH_COUNT_BY_ATTRIBUTE_SQL,
            feature_repo._FEATURE_SEARCH_COUNT_SQL,
        ),
        "admin items": (
            admin_feature_repo._ADMIN_FEATURES_IN_BBOX_BY_ATTRIBUTE_SQL,
            admin_feature_repo._ADMIN_FEATURES_IN_BBOX_SQL,
        ),
    }
    nearby = {
        "target": feature_repo._NEARBY_SQL_BY_SORT,
        "coord": feature_repo._NEARBY_COORD_SQL_BY_SORT,
    }
    for (origin, sort), driven in feature_repo._NEARBY_BY_ATTRIBUTE_SQL.items():
        pairs[f"nearby {origin} {sort}"] = (driven, nearby[origin][sort])
    for sort in sorted(admin_feature_repo._ADMIN_FEATURE_SORT_KEYS):
        pairs[f"admin list {sort}"] = (
            admin_feature_repo._admin_features_sql(sort=sort, order="asc", attribute_filter=True),
            admin_feature_repo._admin_features_sql(sort=sort, order="asc"),
        )
    return pairs


_BY_ID = "= ANY (CAST((SELECT ids FROM attribute_features) AS uuid[]))"


def test_attribute_requests_start_from_the_attribute_places() -> None:
    for name, (driven, base) in _driven_sql().items():
        assert _BY_ID in driven, name
        assert _BY_ID not in base, name
        assert set(text(driven)._bindparams) <= set(text(base)._bindparams), name
        assert driven.count("attribute_features AS MATERIALIZED (") == 1, name
        assert driven.count("attribute_feature_rows AS MATERIALIZED (") == 1, name
        # 일부 갈래만 바뀌면 결과는 같고 조용히 느려진다. 바뀐 갈래 수를 센다.
        arms = 3 if name in ("items", "items+geometry") else 1
        assert driven.count(_BY_ID) == arms, name
    # 영상 원천에서 출발하는 CTE와 도형에서 출발하는 관리 갈래는 종전 술어를 지킨다.
    items = _driven_sql()["items"][0]
    assert feature_repo.place_attribute_filter_sql("v") in items
    admin = _driven_sql()["admin items"][0]
    assert admin.count(_BY_ID) == 1
    assert feature_repo.place_attribute_filter_sql("f") in admin.split("FROM geo_hits AS fg")[1]


def test_admin_text_search_keeps_filtering_candidates() -> None:
    for q_path in ("scan", "hangul_scan", "candidates"):
        assert _BY_ID not in admin_feature_repo._admin_features_sql(
            sort="name", order="asc", q_path=q_path, attribute_filter=True
        )


def test_attribute_driven_sql_rejects_statements_without_the_filter() -> None:
    with pytest.raises(ValueError, match="attribute_features exactly once"):
        feature_repo.attribute_driven_sql("SELECT 1")
    with pytest.raises(ValueError, match="place attribute filter"):
        feature_repo.attribute_driven_sql(
            f"WITH {feature_repo.attribute_features_cte_sql()} SELECT 1"
        )


def test_every_page_read_carries_attribute_codes() -> None:
    public_codes = feature_repo.place_attribute_codes_sql("candidates")
    for name, sql in _codes_sql().items():
        assert _CODES_MARKER in sql, f"{name}: attribute_codes 열 누락"
        assert "feature.place_attributes AS attr_catalog" in sql, name
    # 공개 page는 공개 코드만, admin은 admin_only까지.
    assert "visibility = 'public'" in public_codes
    assert public_codes in feature_repo._FEATURE_SEARCH_BY_ID_SQL
    admin_codes = feature_repo.place_attribute_codes_sql("c", public_only=False)
    assert "visibility" not in admin_codes
    assert admin_codes in admin_feature_repo._ADMIN_FEATURES_IN_BBOX_SQL


def test_attribute_filter_uses_primary_and_enrichment_links_only() -> None:
    cte = feature_repo.attribute_features_cte_sql()
    assert "attr_link.source_role IN ('primary', 'enrichment')" in cte
    # AND 의미: 요청한 서로 다른 코드 수와 Feature가 가진 요청 코드 수가 같다.
    assert "SELECT DISTINCT attr_link.feature_id, attr_map.attribute_code" in cte
    assert "HAVING count(tagged.attribute_code) = (" in cte
    assert "unnest(CAST(:attributes AS text[]))" in cte
    # 정렬한 배열을 한 번 만들고 이분 탐색한다. ``IN (하위 조회)``는 ``work_mem``에 계획이 갈린다.
    assert "array_agg(feature_id ORDER BY feature_id)" in cte
    fragment = feature_repo.place_attribute_filter_sql("f")
    assert "width_bucket(f.feature_id" in fragment
    assert " IN (" not in fragment


def test_cluster_filters_attributes_after_the_parallel_arms() -> None:
    """CTE를 읽는 InitPlan이 병렬 갈래 안에 있으면 전국 묶음이 병렬 집계를 잃는다."""
    for sql in (
        *feature_repo._CLUSTER_BBOX_SQL_BY_UNIT.values(),
        *feature_repo._CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT.values(),
    ):
        arms, _, after = sql.split("arm_totals AS (", 1)[1].partition(") AS parallel_safe_rows")
        assert "attribute_features" not in arms
        assert after.lstrip().startswith("WHERE")
        assert "width_bucket(parallel_safe_rows.feature_id" in after.split("GROUP BY", 1)[0]
    for sql in admin_feature_repo._ADMIN_CLUSTER_BBOX_SQL_BY_UNIT.values():
        arms, _, after = sql.split("\ncandidates AS (", 1)[1].partition("\ngrouped AS (")
        assert "attribute_features" not in arms
        assert "width_bucket(candidates.feature_id" in after.split("GROUP BY", 1)[0]


@pytest.mark.parametrize("alias", ["f; DROP", "1f", "f.x"])
def test_fragments_reject_non_identifier_alias(alias: str) -> None:
    with pytest.raises(ValueError, match="identifier"):
        feature_repo.place_attribute_filter_sql(alias)
    with pytest.raises(ValueError, match="identifier"):
        feature_repo.attribute_features_cte_sql(alias)
    with pytest.raises(ValueError, match="identifier"):
        feature_repo.place_attribute_codes_sql(alias)


def test_search_cursor_fingerprint_ignores_absent_attributes() -> None:
    """속성 필터가 없으면 fingerprint가 종전과 같다 — 진행 중 cursor가 그대로 유효하다."""

    def _contract(attributes: list[str] | None) -> feature_repo._FeatureSearchContract:
        return feature_repo._feature_search_contract(
            q="카페",
            bbox=None,
            kinds=None,
            categories=None,
            page_size=20,
            include_total=False,
            attributes=attributes,
        )

    legacy = feature_repo._feature_search_contract(
        q="카페", bbox=None, kinds=None, categories=None, page_size=20, include_total=False
    )
    assert _contract(None).fingerprint == legacy.fingerprint
    assert _contract([]).fingerprint == legacy.fingerprint
    filtered = _contract(["pet_friendly", "barrier_free"])
    assert filtered.fingerprint != legacy.fingerprint
    # 순서·중복은 fingerprint를 바꾸지 않는다(정렬된 집합).
    reordered = _contract(["barrier_free", "pet_friendly", "barrier_free"])
    assert reordered.fingerprint == filtered.fingerprint
    assert feature_repo._SEARCH_CURSOR_VERSION == 10


def test_normalized_attributes_sorts_dedupes_and_short_circuits() -> None:
    assert feature_repo._normalized_attributes(None) is None
    assert feature_repo._normalized_attributes([]) is None
    assert feature_repo._normalized_attributes([" ", ""]) is None
    assert feature_repo._normalized_attributes(["b", "a", "b"]) == ["a", "b"]


def test_attribute_id_set_is_collected_without_a_sort() -> None:
    """묶음 조회는 ``enable_sort = off``로 돈다. id를 모으는 단계에 정렬이 필요하면 planner가
    정렬 대신 link 전체를 id 순서로 훑는다(합성 126만 건에서 2.7초가 33초)."""
    collect, _, ordered = feature_repo.attribute_features_cte_sql().partition(
        "attribute_features AS"
    )
    assert "attribute_feature_rows AS MATERIALIZED" in collect
    assert "ORDER BY" not in collect
    assert "count(DISTINCT attr_map" not in collect
    assert "ORDER BY feature_id" in ordered
