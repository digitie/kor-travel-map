"""지도 목록·묶음 조회가 고치기 전 SQL과 같은 답을 낸다.

``fixtures/bbox_read_sql_before_483.json``은 고치기 전(6a8c0c42e) SQL을 그대로 적은 비교 기준이다.
고치지 않는다. 지금의 조회 함수가 같은 자료에서 같은 항목·순서·값, 같은 묶음·개수·순서를 내는지
본다. 묶음의 평균 좌표는 더하는 순서가 달라 1e-9도까지만 비교한다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest
from sqlalchemy import text

from kortravelmap.core.feature_match import parse_feature_match
from kortravelmap.infra import feature_repo
from kortravelmap.infra.feature_repo import feature_match_binds

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_BEFORE: Final[dict[str, str]] = {
    name: "\n".join(lines)
    for name, lines in json.loads(
        (Path(__file__).parent / "fixtures" / "bbox_read_sql_before_483.json").read_text("utf-8")
    ).items()
}

_NATIONWIDE = {"min_lon": 125.0, "min_lat": 33.0, "max_lon": 132.0, "max_lat": 39.0}
_BBOXES: Final[tuple[dict[str, float], ...]] = (
    _NATIONWIDE,
    {"min_lon": 126.9, "min_lat": 37.4, "max_lon": 127.1, "max_lat": 37.6},
    # 변이 좌표 격자 위에 있다(변 위의 점, 변에 걸친 경로).
    {"min_lon": 127.0, "min_lat": 37.5, "max_lon": 127.02, "max_lat": 37.52},
)
_FILTERS: Final[tuple[dict[str, Any], ...]] = (
    {},
    {"kinds": ["place", "event", "notice", "price"]},
    {"kinds": ["place"]},
    {"kinds": ["event", "notice"]},
    {"kinds": ["route", "area"]},
    {"categories": ["06050000", "02010100"]},
    {"providers": ["kor-travel-concierge-youtube"]},
    {"providers": ["none-such"]},
    {"attributes": ["barrier_free"]},
    {"match": ["place:02000000", "event"], "exclude": ["place:02020000"]},
    {"exclude": ["place"]},
)

#: 좌표를 0.01도 격자에 올려 같은 자리에 여러 장소가 놓이게 한다. 이름·분류·도로명은 값이 적어
#: 겹치는 영상 장소와, 하나만 달라 겹치지 않는 장소가 모두 많이 생긴다.
_SEED_SQL: Final[str] = """
INSERT INTO feature.features (
    feature_id, kind, name, category, coord, address, marker_icon, marker_color,
    lifecycle_state, publication_state, quality_state,
    sido_code, sigungu_code, legal_dong_code
)
SELECT
    CAST(md5('bbox-eq-' || g) AS uuid), kind,
    CASE
      WHEN g % 50 = 0 THEN '청주' || CASE WHEN g % 100 = 0 THEN '국제' ELSE '' END || '공항'
      ELSE (ARRAY['가게', '가 게', 'Shop', 'shop', '카페☕'])[1 + g % 5]
    END,
    CASE
      WHEN g % 50 = 0 THEN '06050000'
      ELSE (ARRAY['02010100', '02020100'])[1 + (g / 5) % 2]
    END,
    CASE WHEN g % 41 = 0 THEN NULL ELSE x_extension.ST_SetSRID(
      x_extension.ST_MakePoint(126.95 + (g / 10 % 10) * 0.01, 37.48 + (g / 100 % 5) * 0.01), 4326
    ) END,
    CASE g % 3
      WHEN 0 THEN '{}'::jsonb
      WHEN 1 THEN jsonb_build_object('road', '세종대로 1')
      ELSE jsonb_build_object('road', '세종대로 2')
    END,
    'marker', '#123456', 'active',
    CASE WHEN g % 19 = 0 THEN 'suppressed' ELSE 'published' END, 'valid',
    CASE WHEN g % 23 = 0 THEN NULL ELSE (11 + g % 3)::text END,
    CASE WHEN g % 29 = 0 THEN NULL ELSE '11' || (110 + g % 7)::text END,
    CASE WHEN g % 31 = 0 THEN NULL ELSE '11110' || (10100 + g % 11)::text END
FROM (
    SELECT g, CASE
        WHEN g % 50 = 0 OR g % 10 < 6 THEN 'place' WHEN g % 10 = 6 THEN 'event'
        WHEN g % 10 = 7 THEN 'notice' WHEN g % 10 = 8 THEN 'price' ELSE 'route'
    END AS kind
    FROM generate_series(1, 3000) AS g
) AS raw
"""
_SEED_DETAIL_SQL: Final[tuple[str, ...]] = (
    # 장소의 3분의 2가 영상 장소다. 공항은 일반 공항과 영상 후보가 섞인다.
    """
    INSERT INTO feature.feature_places (feature_id, kind, place_kind)
    SELECT feature_id, 'place', CASE
        WHEN category = '06050000' AND name LIKE '%국제%' THEN 'airport'
        WHEN hashtext(feature_id::text) % 3 = 0 THEN 'shop'
        ELSE 'youtube_place_candidate' END
    FROM feature.features WHERE kind = 'place'
    """,
    # 영상 유형이지만 원천이 다른 장소도 조금 남긴다(겹쳐도 빼지 않는다).
    """
    UPDATE feature.feature_primary_sources AS source
    SET source_entity_key = 'entity-' || place.feature_id, provider_dataset_id = 1,
        provider = 'kor-travel-concierge-youtube'
    FROM feature.feature_places AS place
    WHERE place.feature_id = source.feature_id
      AND place.place_kind = 'youtube_place_candidate'
      AND hashtext('p' || place.feature_id::text) % 10 <> 0
    """,
    """
    INSERT INTO feature.feature_events (feature_id, kind, event_kind, ends_on)
    SELECT feature_id, 'event', 'festival',
        CASE abs(hashtext(feature_id::text)) % 4 WHEN 0 THEN NULL
          ELSE (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date
               + (abs(hashtext(feature_id::text)) % 4 - 2) END
    FROM feature.features WHERE kind = 'event'
    """,
    """
    INSERT INTO feature.feature_notices (feature_id, kind, notice_type, valid_end_time)
    SELECT feature_id, 'notice', 'safety',
        CASE abs(hashtext(feature_id::text)) % 3 WHEN 0 THEN NULL
          WHEN 1 THEN now() - interval '1 day' ELSE now() + interval '1 day' END
    FROM feature.features WHERE kind = 'notice'
    """,
    """
    INSERT INTO feature.feature_route_geometries (feature_id, kind, geom)
    SELECT feature_id, 'route', x_extension.ST_Multi(x_extension.ST_SetSRID(
        x_extension.ST_MakeLine(
            coord, x_extension.ST_Translate(coord, 0.015, 0.005 * (hashtext(name) % 4))
        ), 4326))
    FROM feature.features WHERE kind = 'route' AND coord IS NOT NULL
    """,
)


async def _seed(session: AsyncSession) -> None:
    await session.execute(text(_SEED_SQL))
    for statement in _SEED_DETAIL_SQL:
        await session.execute(text(statement))
    for table in ("features", "feature_cluster_points", "feature_places", "feature_events"):
        await session.execute(text(f"ANALYZE feature.{table}"))


def _binds(bbox: dict[str, float], filters: dict[str, Any], **extra: Any) -> dict[str, Any]:
    match = parse_feature_match(filters.get("match"), filters.get("exclude"))
    return {
        **bbox,
        **{name: filters.get(name) for name in ("kinds", "categories", "providers", "attributes")},
        **feature_match_binds(match),
        **extra,
    }


def _call(filters: dict[str, Any]) -> dict[str, Any]:
    names = ("kinds", "categories", "providers", "attributes")
    return {
        **{name: filters[name] for name in names if name in filters},
        "feature_match": parse_feature_match(filters.get("match"), filters.get("exclude")),
    }


@pytest.mark.parametrize("geometry", [False, True])
async def test_items_match_sql_before(migrated_session: AsyncSession, geometry: bool) -> None:
    await _seed(migrated_session)
    before_sql = _BEFORE["items_geometry" if geometry else "items"]
    compared = 0
    for bbox in _BBOXES:
        for filters in _FILTERS:
            cursor: str | None = None
            for limit in (2000, 7, 7):
                before = [
                    dict(row)
                    for row in (
                        await migrated_session.execute(
                            text(before_sql),
                            _binds(
                                bbox,
                                filters,
                                limit=limit,
                                cursor_feature_id=cursor,
                                price_stale_hide_days=4,
                            ),
                        )
                    ).mappings()
                ]
                now = await feature_repo.features_in_bbox(
                    migrated_session,
                    **bbox,
                    **_call(filters),
                    limit=limit,
                    cursor=feature_repo.encode_bbox_cursor(cursor) if cursor else None,
                    include_geometry=geometry,
                    price_stale_hide_days=4,
                )
                assert now == before, (bbox, filters, limit, cursor)
                compared += len(before)
                # 둘째·셋째 바퀴는 작은 쪽으로 이어 읽는다.
                if limit == 7 and before:
                    cursor = str(before[-1]["feature_id"])
    assert compared > 3000


@pytest.mark.parametrize("unit", ["sido", "sigungu", "eupmyeondong"])
async def test_clusters_match_sql_before(migrated_session: AsyncSession, unit: str) -> None:
    await _seed(migrated_session)
    compared = 0
    for bbox in _BBOXES:
        for filters in _FILTERS:
            for limit in (2000, 2):
                before = (
                    await migrated_session.execute(
                        text(_BEFORE[f"cluster_{unit}"]), _binds(bbox, filters, limit=limit)
                    )
                ).mappings().all()
                now = await feature_repo.cluster_features_in_bbox(
                    migrated_session, **bbox, **_call(filters), cluster_unit=unit, limit=limit
                )
                where = (bbox, filters, limit)
                assert [(row["cluster_key"], row["feature_count"]) for row in now] == [
                    (row["cluster_key"], row["feature_count"]) for row in before
                ], where
                for mine, theirs in zip(now, before, strict=True):
                    assert mine["lon"] == pytest.approx(theirs["lon"], abs=1e-9), where
                    assert mine["lat"] == pytest.approx(theirs["lat"], abs=1e-9), where
                    assert mine.get("singleton") == theirs["singleton"], where
                compared += len(before)
    assert compared > 50


async def test_seed_covers_every_exclusion(migrated_session: AsyncSession) -> None:
    """비교가 헛돌지 않게, 자료에 빼야 할 것과 남겨야 할 것이 모두 있는지 본다."""
    await _seed(migrated_session)
    rows = await feature_repo.features_in_bbox(migrated_session, **_NATIONWIDE, limit=5000)
    shown = {str(row["feature_id"]) for row in rows}
    in_view = {
        str(row.feature_id): row
        for row in (
            await migrated_session.execute(
                text(
                    """
                    SELECT f.feature_id, f.kind, f.name, f.category, p.place_kind,
                           s.provider, e.ends_on < (CURRENT_TIMESTAMP AT TIME ZONE
                               'Asia/Seoul')::date AS ended,
                           n.valid_end_time <= now() AS notice_ended
                    FROM feature.public_features AS f
                    LEFT JOIN feature.feature_places AS p USING (feature_id)
                    LEFT JOIN feature.feature_primary_sources AS s USING (feature_id)
                    LEFT JOIN feature.feature_events AS e USING (feature_id)
                    LEFT JOIN feature.feature_notices AS n USING (feature_id)
                    WHERE f.coord IS NOT NULL
                    """
                )
            )
        ).all()
    }
    hidden = [row for feature_id, row in in_view.items() if feature_id not in shown]
    kept = [row for feature_id, row in in_view.items() if feature_id in shown]
    video = "kor-travel-concierge-youtube"
    assert any(row.ended for row in hidden)
    assert any(row.kind == "event" and not row.ended for row in kept)
    assert any(row.notice_ended for row in hidden)
    assert any(row.kind == "notice" for row in kept)
    assert any(row.category == "06050000" for row in hidden)
    assert sum(row.provider == video for row in hidden) > 100
    assert sum(row.provider == video for row in kept) > 100


async def test_items_restore_planner_setting(migrated_session: AsyncSession) -> None:
    """목록 조회가 바꾼 ``plan_cache_mode``는 조회 뒤 직전 값으로 돌아온다."""
    setting = text("SELECT current_setting('plan_cache_mode'), current_setting('enable_sort')")
    assert tuple((await migrated_session.execute(setting)).one()) == ("auto", "on")
    await feature_repo.features_in_bbox(migrated_session, **_BBOXES[1])
    assert tuple((await migrated_session.execute(setting)).one()) == ("auto", "on")


_LARGE_SEED_SQL: Final[str] = """
INSERT INTO feature.features (
    feature_id, kind, name, category, coord,
    lifecycle_state, publication_state, quality_state, sido_code
)
SELECT CAST(md5('bbox-plan-' || g) AS uuid), 'place', '장소', '02010100',
    x_extension.ST_SetSRID(
        x_extension.ST_MakePoint(126 + (g % 300) * 0.01, 35 + (g / 300 % 200) * 0.01), 4326
    ), 'active', 'published', 'valid', '11'
FROM generate_series(1, 40000) AS g
"""


async def test_small_bbox_combines_both_coordinate_indexes(
    migrated_session: AsyncSession,
) -> None:
    """공지와 나머지의 좌표 색인을 함께 쓴다. 못 쓰면 PK 순서로 표 전체를 훑는다."""
    await migrated_session.execute(text(_LARGE_SEED_SQL))
    await migrated_session.execute(text("ANALYZE feature.features"))
    await migrated_session.execute(text("ANALYZE feature.feature_cluster_points"))
    bbox = {"min_lon": 127.0, "min_lat": 36.0, "max_lon": 127.05, "max_lat": 36.05}
    plan = json.dumps(
        (
            await migrated_session.execute(
                text("EXPLAIN (FORMAT JSON) " + feature_repo._FEATURES_IN_BBOX_SQL),
                _binds(
                    bbox,
                    {},
                    limit=2000,
                    cursor_feature_id=None,
                    price_stale_hide_days=4,
                    video_repeat_ids=[],
                ),
            )
        ).scalar_one()
    )
    assert "idx_feature_cluster_points_coord_gist" in plan
    assert "idx_feature_cluster_points_notice_coord_gist" in plan
