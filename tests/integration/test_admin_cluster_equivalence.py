"""관리자 bbox 집계·개별 행의 종류별 가지치기 전후 결과를 비교한다.

이 파일은 **바뀌기 전 SQL의
사본**(``_legacy_admin_cluster_sql``·``_legacy_admin_points_sql``)을 오라클로 두고 같은 DB·같은
인자에서 결과를 비교한다.

seed는 T-READ-10 등가 시험(``test_cluster_rollup_equivalence``)의 것을 그대로 쓴다 — bbox 안
route, bbox를 가로지르는 route, MBR만 겹치는 route, 변에 정확히 닿는 route, 구멍 난 area, 빈
route, 지역 코드 없는 route, 공개되지 않은(suppressed) 행. 관리자 경로는 비공개 행도 세므로 공개
시험보다 많은 행을 본다.

허용 오차: 개수와 행 집합은 정확히 같아야 한다. 좌표는 평균 계산 순서의 차이만 허용한다(1e-9도). """

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.infra import admin_feature_repo, feature_repo
from tests.integration.test_cluster_rollup_equivalence import _BBOXES, _seed

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_UNITS = {"sido": "sido_code", "sigungu": "sigungu_code", "eupmyeondong": "legal_dong_code"}

_ENV = "x_extension.ST_MakeEnvelope(:min_lon, :min_lat, :max_lon, :max_lat, 4326)"

#: 종전(MA 전) ``_admin_geometry_hits_sql`` 사본 — subtype 표를 직접 훑는다. 고치지 않는다.
_LEGACY_GEO_HITS = f"""
  SELECT feature_id, geom
  FROM feature.feature_route_geometries
  WHERE geom OPERATOR(x_extension.&&) {_ENV}
    AND x_extension.ST_Intersects(geom, {_ENV})
  UNION ALL
  SELECT feature_id, geom
  FROM feature.feature_areas
  WHERE geom OPERATOR(x_extension.&&) {_ENV}
    AND x_extension.ST_Intersects(geom, {_ENV})
"""

#: 종전 point 갈래 술어(kind 판정 없음).
_LEGACY_COORD_WHERE = f"""
  f.coord IS NOT NULL
  AND f.kind NOT IN ('route', 'area')
  AND f.coord OPERATOR(x_extension.&&) {_ENV}"""


def _legacy_admin_cluster_sql(code_col: str) -> str:
    filters = admin_feature_repo._admin_bbox_filters_sql("f")
    return f"""
WITH {feature_repo.attribute_features_cte_sql()},
geo_hits AS ({_LEGACY_GEO_HITS}),
candidates AS (
  SELECT f.{code_col} AS cluster_key, f.coord AS marker_coord
  FROM feature.features AS f
  WHERE f.{code_col} IS NOT NULL
    AND {_LEGACY_COORD_WHERE}
{filters}
  UNION ALL
  SELECT
      f.{code_col} AS cluster_key,
      x_extension.ST_PointOnSurface(x_extension.ST_Intersection(fg.geom, {_ENV})) AS marker_coord
  FROM geo_hits AS fg
  JOIN feature.features AS f ON f.feature_id = fg.feature_id
  WHERE f.{code_col} IS NOT NULL
{filters}
)
SELECT
    cluster_key,
    count(*) AS feature_count,
    avg(x_extension.ST_X(marker_coord)) AS lon,
    avg(x_extension.ST_Y(marker_coord)) AS lat
FROM candidates
WHERE marker_coord IS NOT NULL
GROUP BY cluster_key
ORDER BY feature_count DESC, cluster_key
LIMIT :limit
"""


def _legacy_admin_points_sql() -> str:
    """종전 개별 행 경로의 (feature_id, 대표점) — ``LIMIT``이 걸리지 않을 만큼 큰 한도로 쓴다."""
    filters = admin_feature_repo._admin_bbox_filters_sql("f")
    return f"""
WITH {feature_repo.attribute_features_cte_sql()},
geo_hits AS ({_LEGACY_GEO_HITS})
SELECT CAST(f.feature_id AS text) AS feature_id,
       x_extension.ST_X(f.coord) AS lon, x_extension.ST_Y(f.coord) AS lat
FROM feature.features AS f
WHERE {_LEGACY_COORD_WHERE}
{filters}
UNION ALL
SELECT CAST(f.feature_id AS text),
       x_extension.ST_X(m.marker), x_extension.ST_Y(m.marker)
FROM geo_hits AS fg
JOIN feature.features AS f ON f.feature_id = fg.feature_id
CROSS JOIN LATERAL (
  SELECT x_extension.ST_PointOnSurface(x_extension.ST_Intersection(fg.geom, {_ENV})) AS marker
) AS m
WHERE TRUE
{filters}
"""


_KIND_FILTERS: tuple[list[str] | None, ...] = (
    None,
    ["route"],
    ["area"],
    ["place", "route"],
    ["place"],
    ["notice"],
    ["route", "area"],
)


def _params(bbox: dict[str, float], kinds: list[str] | None) -> dict[str, Any]:
    return {
        **bbox,
        "lifecycle_states": None,
        "publication_states": None,
        "quality_states": None,
        "geometry_source": None,
        "dataset_id": None,
        "travel_place": None,
        "kinds": kinds,
        "categories": ["06020000"] if kinds == ["place", "route"] else None,
        "providers": None,
        "attributes": None,
        "limit": 2000,
    }


def _clusters(rows: Any) -> dict[str, tuple[int, float, float]]:
    return {
        str(row["cluster_key"]): (int(row["feature_count"]), float(row["lon"]), float(row["lat"]))
        for row in rows
    }


async def _assert_same(session: AsyncSession, *, label: str) -> int:
    compared = 0
    for bbox in _BBOXES:
        for kinds in _KIND_FILTERS:
            params = _params(bbox, kinds)
            where = f"{label} bbox={bbox} kinds={kinds}"
            for unit, code_col in _UNITS.items():
                legacy = _clusters(
                    (
                        await session.execute(text(_legacy_admin_cluster_sql(code_col)), params)
                    ).mappings()
                )
                served = _clusters(
                    await admin_feature_repo.cluster_admin_features_in_bbox(
                        session,
                        **bbox,
                        cluster_unit=unit,
                        kinds=kinds,
                        categories=params["categories"],
                        limit=2000,
                    )
                )
                assert {k: v[0] for k, v in served.items()} == {
                    k: v[0] for k, v in legacy.items()
                }, f"{where} unit={unit}"
                for key, (_, lon, lat) in legacy.items():
                    assert served[key][1] == pytest.approx(lon, abs=1e-9), f"{where} unit={unit}"
                    assert served[key][2] == pytest.approx(lat, abs=1e-9), f"{where} unit={unit}"
                compared += len(legacy)
            legacy_points = {
                row["feature_id"]: (row["lon"], row["lat"])
                for row in (
                    await session.execute(text(_legacy_admin_points_sql()), params)
                ).mappings()
            }
            served_points = {
                str(row["feature_id"]): (row["lon"], row["lat"])
                for row in await admin_feature_repo.admin_features_in_bbox(
                    session,
                    **bbox,
                    kinds=kinds,
                    categories=params["categories"],
                    limit=100_000,
                )
            }
            assert served_points.keys() == legacy_points.keys(), where
            for key, (lon, lat) in legacy_points.items():
                if lon is None:
                    assert served_points[key] == (None, None), where
                    continue
                assert served_points[key][0] == pytest.approx(lon, abs=1e-9), where
                assert served_points[key][1] == pytest.approx(lat, abs=1e-9), where
            compared += len(legacy_points)
    return compared


async def test_admin_bbox_reads_match_legacy_sql(migrated_session: AsyncSession) -> None:
    """관리자 집계·개별 행이 종전 SQL과 cluster별 개수·대표점, 행 집합·대표점까지 같다."""
    await _seed(migrated_session)
    # 완전히 포함된 다중 선도 교차 연산 중 교점에서 분할되어 대표점이 달라질 수 있다.
    await migrated_session.execute(
        text(
            """
            UPDATE feature.feature_route_geometries
            SET geom = x_extension.ST_GeomFromText(
                'MULTILINESTRING((127.01 37.41,127.04 37.44),(127.01 37.44,127.04 37.41))',
                4326
            )
            WHERE feature_id = (
                SELECT feature_id FROM feature.features
                WHERE kind = 'route' AND name LIKE 'tread10 %'
                ORDER BY name LIMIT 1
            )
            """
        )
    )
    compared = await _assert_same(migrated_session, label="seed")
    assert compared > 100

    # route 몇 개를 좁은 bbox를 가로지르게 옮기고(위치 변경 후에도 같은 결과여야 한다)
    # 몇 개는 숨긴다(관리자 경로는 비공개도 센다) — 다시 비교한다.
    await migrated_session.execute(
        text(
            """
            UPDATE feature.feature_route_geometries AS g
            SET geom = x_extension.ST_Multi(x_extension.ST_SetSRID(x_extension.ST_MakeLine(
                x_extension.ST_MakePoint(126.98 + (n.rn % 10) * 0.01, 37.39),
                x_extension.ST_MakePoint(127.03 + (n.rn % 10) * 0.01, 37.46)
            ), 4326))
            FROM (
                SELECT f.feature_id, row_number() OVER (ORDER BY f.name) AS rn
                FROM feature.features AS f
                WHERE f.kind = 'route' AND f.name LIKE 'tread10 %'
            ) AS n
            WHERE g.feature_id = n.feature_id AND n.rn % 4 = 0
            """
        )
    )
    await migrated_session.execute(
        text(
            "UPDATE feature.features SET lifecycle_state = 'retired', "
            "publication_state = 'suppressed' WHERE kind = 'route' AND name LIKE 'tread10 %3'"
        )
    )
    await migrated_session.flush()
    await _assert_same(migrated_session, label="after geom/state update")


async def test_admin_geometry_arm_is_skipped_for_point_only_kinds(
    migrated_session: AsyncSession,
) -> None:
    """``kinds``가 route/area를 고르지 않으면 geometry 갈래를 계획 단계에서 건너뛴다(반대도)."""
    await _seed(migrated_session)
    bbox = _BBOXES[0]
    sql = admin_feature_repo._ADMIN_CLUSTER_BBOX_SQL_BY_UNIT["sido"]
    plans: dict[str, str] = {}
    for label, kinds in (("notice", ["notice"]), ("route", ["route"])):
        rows = (
            await migrated_session.execute(
                text("EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF, SUMMARY OFF) " + sql),
                _params(bbox, kinds),
            )
        ).scalars()
        plans[label] = "\n".join(rows)
    # notice: area와 route geometry 표는 한 번도 돌지 않는다(never executed 또는 계획에 없음).
    for line in plans["notice"].splitlines():
        if "feature_areas" in line or "feature_route_geometries" in line:
            assert "never executed" in line or "loops=0" in line, plans["notice"]
    # 도형과의 조인도 features를 읽을 수 있다. 좌표 조건이 있는 점 갈래만 확인한다.
    assert "coord &&" not in plans["route"], plans["route"]
    assert "coord &&" in plans["notice"], plans["notice"]
