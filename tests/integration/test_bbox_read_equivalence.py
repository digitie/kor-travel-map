"""지도 목록·묶음 조회가 고치기 전 SQL과 같은 답을 내고, 화면 크기에 맞게 읽는다.

``fixtures/bbox_read_sql_before_483.json``은 고치기 전(6a8c0c42e) SQL을 그대로 적은 비교 기준이다.
고치지 않는다. 지금의 조회 함수가 같은 자료에서 같은 항목·순서·값, 같은 묶음·개수·순서를 내는지
본다. 묶음의 평균 좌표는 더하는 순서가 달라 1e-9도까지만 비교한다.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.core.feature_match import parse_feature_match
from kortravelmap.infra import feature_repo
from kortravelmap.infra.feature_repo import bbox_arm_binds, feature_match_binds
from tests.integration._db_cleanup import truncate_committed_test_rows

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.ext.asyncio import AsyncEngine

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
    # 바다(빈 화면).
    {"min_lon": 130.0, "min_lat": 34.0, "max_lon": 131.0, "max_lat": 35.0},
)
_VIDEO: Final[str] = "kor-travel-concierge-youtube"
_FILTERS: Final[tuple[dict[str, Any], ...]] = (
    {},
    {"kinds": ["place", "event", "notice", "price"]},
    {"kinds": ["place"]},
    {"kinds": ["event"]},
    {"kinds": ["notice"]},
    {"kinds": ["price"]},
    {"kinds": ["route"]},
    {"kinds": ["area"]},
    {"kinds": ["event", "notice"]},
    {"kinds": ["route", "area"]},
    {"kinds": ["notice", "area"]},
    {"categories": ["06050000", "02010100"]},
    {"providers": [_VIDEO]},
    {"providers": ["bbox-eq-other"]},
    {"providers": ["none-such"]},
    {"attributes": ["bbox_eq_a"]},
    {"attributes": ["bbox_eq_a", "bbox_eq_b"]},
    {"attributes": ["bbox_eq_b"], "providers": [_VIDEO]},
    {"match": ["place:02000000"]},
    {"match": ["place:06050000", "notice"]},
    {"match": ["place:02000000", "event"], "exclude": ["place:02020000"]},
    {"match": ["area"], "attributes": ["bbox_eq_a"]},
    {"exclude": ["place"]},
)
_NO_ROWS: Final[dict[str, Any]] = {"providers": ["none-such"]}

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
    CASE WHEN g % 41 = 0 AND kind NOT IN ('route', 'area') THEN NULL ELSE x_extension.ST_SetSRID(
      x_extension.ST_MakePoint(126.95 + (g / 10 % 10) * 0.01, 37.48 + (g / 100 % 5) * 0.01), 4326
    ) END,
    CASE g % 3
      WHEN 0 THEN '{}'::jsonb
      WHEN 1 THEN jsonb_build_object('road', '세종대로 1')
      ELSE jsonb_build_object('road', '세종대로 2')
    END,
    'marker', '#123456',
    CASE WHEN g % 17 = 0 THEN 'retired' ELSE 'active' END,
    CASE WHEN g % 19 = 0 OR g % 17 = 0 THEN 'suppressed' ELSE 'published' END,
    CASE WHEN g % 43 = 0 THEN 'quarantined' ELSE 'valid' END,
    CASE WHEN g % 23 = 0 THEN NULL ELSE (11 + g % 3)::text END,
    CASE WHEN g % 29 = 0 THEN NULL ELSE '11' || (110 + g % 7)::text END,
    CASE WHEN g % 31 = 0 THEN NULL ELSE '11110' || (10100 + g % 11)::text END
FROM (
    SELECT g, CASE
        WHEN g % 50 = 0 OR g % 10 < 6 THEN 'place' WHEN g % 10 = 6 THEN 'event'
        WHEN g % 10 = 7 THEN 'notice' WHEN g % 20 = 8 THEN 'price' WHEN g % 20 = 18 THEN 'area'
        ELSE 'route'
    END AS kind
    FROM generate_series(1, 3000) AS g
) AS raw
"""
#: 원천: 990901 영상, 990902 다른 제공자(속성 둘). 공지는 계보가 있는 교통 돌발 dataset에 붙인다.
_SEED_DETAIL_SQL: Final[tuple[str, ...]] = (
    f"""
    INSERT INTO provider_sync.provider_datasets
        (provider_dataset_id, provider, dataset_key, display_name, source_kind)
    OVERRIDING SYSTEM VALUE VALUES
        (990901, '{_VIDEO}', 'bbox_eq_video', '영상', 'openapi'),
        (990902, 'bbox-eq-other', 'bbox_eq_other', '다른 원천', 'openapi')
    """,
    """
    INSERT INTO feature.place_attributes (attribute_code, label_ko, attribute_group, visibility)
    SELECT code, code, 'accessibility', 'public'
    FROM unnest(ARRAY['bbox_eq_a', 'bbox_eq_b']) AS code
    """,
    """
    INSERT INTO feature.dataset_place_attributes
    VALUES (990901, 'item', 'bbox_eq_a'), (990902, 'item', 'bbox_eq_a'),
           (990902, 'item', 'bbox_eq_b')
    """,
    # 장소의 3분의 2가 영상 장소다. 공항은 일반 공항과 영상 후보가 섞인다.
    """
    INSERT INTO feature.feature_places (feature_id, kind, place_kind)
    SELECT feature_id, 'place', CASE
        WHEN category = '06050000' AND name LIKE '%국제%' THEN 'airport'
        WHEN hashtext(feature_id::text) % 3 = 0 THEN 'shop'
        ELSE 'youtube_place_candidate' END
    FROM feature.features WHERE kind = 'place'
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
    INSERT INTO feature.feature_routes
        (feature_id, kind, route_type, geometry_source, geometry_status)
    SELECT feature_id, 'route', 'hiking', 'provider', 'present'
    FROM feature.features WHERE kind = 'route'
    """,
    """
    INSERT INTO feature.feature_route_geometries (feature_id, kind, geom)
    SELECT feature_id, 'route', x_extension.ST_Multi(x_extension.ST_SetSRID(
        x_extension.ST_MakeLine(
            coord, x_extension.ST_Translate(coord, 0.015, 0.005 * (hashtext(name) % 4))
        ), 4326))
    FROM feature.features WHERE kind = 'route'
    """,
    """
    INSERT INTO feature.feature_areas (feature_id, kind, geom, area_kind, area_square_meters)
    SELECT feature_id, 'area', x_extension.ST_Multi(x_extension.ST_SetSRID(
        x_extension.ST_MakeEnvelope(
            x_extension.ST_X(coord), x_extension.ST_Y(coord),
            x_extension.ST_X(coord) + 0.01 * (1 + abs(hashtext(feature_id::text)) % 3),
            x_extension.ST_Y(coord) + 0.012), 4326)), 'park', 10
    FROM feature.features WHERE kind = 'area'
    """,
    # 교통 공지의 계보는 DB trigger가 원천의 ``occurred_date``로 만든다.
    # 원천이 없는 Feature도 조금 남긴다. 영상 유형이지만 원천이 다른 장소는 겹쳐도 빼지 않는다.
    """
    CREATE TEMP TABLE bbox_eq_entity ON COMMIT DROP AS
    SELECT feature_id, kind, 'bbox-eq-' || feature_id AS entity_key,
        CASE WHEN kind = 'notice' THEN (
            SELECT provider_dataset_id FROM provider_sync.provider_datasets
            WHERE provider = 'kor-travel-transport' AND dataset_key = 'transport_highway_incidents'
          )
          WHEN abs(hashtext('p' || feature_id)) % 5 = 0 THEN 990902 ELSE 990901 END AS dataset_id,
        abs(hashtext('l' || feature_id)) AS h
    FROM feature.features WHERE abs(hashtext('n' || feature_id)) % 11 <> 0
    """,
    """
    INSERT INTO provider_sync.source_entities (
        source_entity_key, source_entity_type, source_entity_id, first_seen_at, last_seen_at,
        provider_dataset_id)
    SELECT entity_key, CASE WHEN kind = 'notice' THEN 'traffic_notice' ELSE 'item' END, entity_key,
        now() - interval '9 day', now(), dataset_id
    FROM bbox_eq_entity
    """,
    """
    INSERT INTO provider_sync.source_records (
        source_record_key, raw_data, raw_payload_hash, fetched_at, source_entity_key)
    SELECT 'record-' || entity_key, jsonb_build_object('occurred_date', (h % 60)::text),
        md5(entity_key), now(), entity_key
    FROM bbox_eq_entity
    """,
    """
    INSERT INTO provider_sync.source_entity_heads (
        source_entity_key, current_source_record_key, observed_at, lineage_key)
    SELECT entity_key, 'record-' || entity_key, now() - make_interval(hours => h / 60 % 3),
        'bbox-eq'
    FROM bbox_eq_entity
    """,
    """
    INSERT INTO provider_sync.source_links (
        feature_id, source_role, match_method, confidence, source_entity_key)
    SELECT feature_id, 'primary', 'exact', 100, entity_key FROM bbox_eq_entity
    """,
    # 다른 원천이 보강한 장소(속성은 보강 원천에서도 온다).
    """
    INSERT INTO provider_sync.source_links (
        feature_id, source_role, match_method, confidence, source_entity_key)
    SELECT a.feature_id, 'enrichment', 'exact', 90, b.entity_key
    FROM bbox_eq_entity AS a
    CROSS JOIN (
        SELECT entity_key FROM bbox_eq_entity WHERE dataset_id = 990902 ORDER BY 1 LIMIT 1
    ) AS b
    WHERE a.h % 13 = 0 AND a.entity_key <> b.entity_key
    """,
)
_SEEDED_TABLES: Final[tuple[str, ...]] = (
    "feature.features",
    "feature.feature_cluster_points",
    "feature.feature_places",
    "feature.feature_events",
    "feature.feature_notices",
    "feature.feature_route_geometries",
    "feature.feature_areas",
    "feature.feature_primary_sources",
    "provider_sync.source_entities",
    "provider_sync.source_records",
    "provider_sync.source_entity_heads",
    "provider_sync.source_links",
)


async def _seed(session: AsyncSession) -> None:
    # 답과 상관없이 문장마다 0.3초씩 걸리는 JIT를 끈다.
    await session.execute(text("SET LOCAL jit = off"))
    await session.execute(text(_SEED_SQL))
    for statement in _SEED_DETAIL_SQL:
        await session.execute(text(statement))
    for table in _SEEDED_TABLES:
        await session.execute(text(f"ANALYZE {table}"))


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


def _assert_every_filter_found_rows(compared: Counter[str]) -> None:
    """0행끼리 비교한 조건이 없다."""
    assert compared[json.dumps(_NO_ROWS)] == 0
    empty = [f for f in _FILTERS if f != _NO_ROWS and not compared[json.dumps(f)]]
    assert not empty, empty


@pytest.mark.parametrize("geometry", [False, True])
async def test_items_match_sql_before(migrated_session: AsyncSession, geometry: bool) -> None:
    await _seed(migrated_session)
    before_sql = _BEFORE["items_geometry" if geometry else "items"]
    compared: Counter[str] = Counter()
    for bbox in _BBOXES:
        for filters in _FILTERS:
            cursor: str | None = None
            for limit in (2000,) if geometry else (2000, 7, 7):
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
                compared[json.dumps(filters)] += len(before)
                # 둘째·셋째 바퀴는 작은 쪽으로 이어 읽는다.
                if limit == 7 and before:
                    cursor = str(before[-1]["feature_id"])
    _assert_every_filter_found_rows(compared)


@pytest.mark.parametrize("unit", ["sido", "sigungu", "eupmyeondong"])
async def test_clusters_match_sql_before(migrated_session: AsyncSession, unit: str) -> None:
    await _seed(migrated_session)
    compared: Counter[str] = Counter()
    for bbox in _BBOXES:
        for filters in _FILTERS:
            for limit in (2000,) if filters else (2000, 2):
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
                compared[json.dumps(filters)] += len(before)
    _assert_every_filter_found_rows(compared)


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
    assert any(row.ended for row in hidden)
    assert any(row.kind == "event" and not row.ended for row in kept)
    assert any(row.notice_ended for row in hidden)
    # 같은 계보의 더 새로운 공지가 있어 가려진 공지.
    assert any(row.kind == "notice" and not row.notice_ended for row in hidden)
    assert any(row.kind == "notice" for row in kept)
    assert any(row.category == "06050000" for row in hidden)
    assert {"route", "area", "price"} <= {row.kind for row in kept}
    assert sum(row.kind == "place" and row.provider == _VIDEO for row in hidden) > 100
    assert sum(row.kind == "place" and row.provider == _VIDEO for row in kept) > 100


@pytest.mark.parametrize("unit", ["sido", "sigungu", "eupmyeondong"])
async def test_view_without_area_places_the_marker_on_itself(
    migrated_session: AsyncSession, unit: str
) -> None:
    """최소와 최대가 같은 화면에 경로나 구역이 걸려도 대표점이 있다."""
    await _seed(migrated_session)
    for lon, lat in ((127.0, 37.5), (127.005, 37.505)):
        rows = await feature_repo.cluster_features_in_bbox(
            migrated_session,
            min_lon=lon,
            min_lat=lat,
            max_lon=lon,
            max_lat=lat,
            cluster_unit=unit,
            kinds=["route", "area"],
        )
        assert rows, (lon, lat)
        for row in rows:
            assert (row["lon"], row["lat"]) == pytest.approx((lon, lat), abs=1e-9)
    # 폭이 없는 화면(선).
    rows = await feature_repo.cluster_features_in_bbox(
        migrated_session,
        min_lon=127.005,
        min_lat=37.4,
        max_lon=127.005,
        max_lat=37.6,
        cluster_unit=unit,
        kinds=["route", "area"],
    )
    assert rows
    assert all(row["lon"] == pytest.approx(127.005, abs=1e-9) for row in rows)


async def test_items_restore_planner_setting(migrated_session: AsyncSession) -> None:
    """목록 조회가 바꾼 ``plan_cache_mode``는 조회 뒤 직전 값으로 돌아온다."""
    setting = text("SELECT current_setting('plan_cache_mode'), current_setting('enable_sort')")
    assert tuple((await migrated_session.execute(setting)).one()) == ("auto", "on")
    await feature_repo.features_in_bbox(migrated_session, **_BBOXES[1])
    assert tuple((await migrated_session.execute(setting)).one()) == ("auto", "on")


# ─── 다른 commit이 끼어들 때 ─────────────────────────────────────────────────

_TWINS: Final[tuple[str, str]] = (
    "00000000-0000-0000-0000-0000000000a1",
    "00000000-0000-0000-0000-0000000000a2",
)


@pytest.fixture
async def committed_twins(migrated_engine: AsyncEngine) -> Any:
    """같은 자리의 영상 장소 둘. 하나만 보여야 한다."""
    truncate = "TRUNCATE feature.features, provider_sync.source_entities RESTART IDENTITY CASCADE"
    async with AsyncSession(migrated_engine) as session, session.begin():
        await truncate_committed_test_rows(session, truncate)
        await session.execute(text(_SEED_DETAIL_SQL[0]))
        for feature_id in _TWINS:
            for statement in (
                """
                INSERT INTO feature.features (
                    feature_id, kind, name, category, coord, address,
                    lifecycle_state, publication_state, quality_state, sido_code)
                VALUES (:id, 'place', '쌍둥이', '02010100', 'SRID=4326;POINT(127.5 37.5)', '{}',
                    'active', 'published', 'valid', '11')
                """,
                "INSERT INTO feature.feature_places (feature_id, kind, place_kind)"
                " VALUES (:id, 'place', 'youtube_place_candidate')",
                """
                INSERT INTO provider_sync.source_entities (
                    source_entity_key, source_entity_type, source_entity_id,
                    first_seen_at, last_seen_at, provider_dataset_id)
                VALUES (CAST(:id AS text), 'item', CAST(:id AS text), now(), now(), 990901)
                """,
                """
                INSERT INTO provider_sync.source_links (
                    feature_id, source_role, match_method, confidence, source_entity_key)
                VALUES (CAST(CAST(:id AS text) AS uuid), 'primary', 'exact', 100,
                    CAST(:id AS text))
                """,
            ):
                names = {"id": feature_id}
                await session.execute(text(statement), names)
    try:
        yield migrated_engine
    finally:
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, truncate)
            await session.execute(
                text(
                    "DELETE FROM provider_sync.provider_datasets"
                    " WHERE provider_dataset_id IN (990901, 990902)"
                )
            )


@pytest.mark.parametrize("read", ["items", "clusters"])
@pytest.mark.parametrize(
    ("first", "then"), [("published", "suppressed"), ("suppressed", "published")]
)
async def test_commit_between_statements_does_not_lose_or_repeat_a_place(
    committed_twins: AsyncEngine, read: str, first: str, then: str
) -> None:
    """읽는 동안 대표가 내려가거나 올라와도 자리마다 한 번만 센다(READ COMMITTED).

    조회 함수가 문장을 낼 때마다 그 직전과 직후에 다른 연결이 상태를 바꿔 commit한다. 겹치는
    장소를 따로 조회하던 때에는 두 문장이 다른 상태를 봐 0건이나 2건이 나왔다.
    """

    async def publish(state: str) -> None:
        async with committed_twins.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE feature.features SET publication_state = :state WHERE feature_id = :id"
                ),
                {"state": state, "id": _TWINS[0]},
            )

    bbox = {"min_lon": 127.0, "min_lat": 37.0, "max_lon": 128.0, "max_lat": 38.0}
    statements = 1
    turn = 0
    while turn < statements:
        await publish(first)
        async with AsyncSession(committed_twins) as session:
            assert (
                await session.execute(text("SHOW transaction_isolation"))
            ).scalar_one() == "read committed"
            execute = session.execute
            seen = 0

            async def interleaved(*args: Any, **kwargs: Any) -> Any:
                nonlocal seen
                result = await execute(*args, **kwargs)  # noqa: B023 - 이 반복 안에서만 부른다
                if seen == turn:  # noqa: B023
                    await publish(then)
                seen += 1
                return result

            session.execute = interleaved  # type: ignore[method-assign]
            if read == "items":
                rows = await feature_repo.features_in_bbox(session, **bbox)
                assert len(rows) == 1, (turn, rows)
            else:
                clusters = await feature_repo.cluster_features_in_bbox(
                    session, **bbox, cluster_unit="sido"
                )
                assert [row["feature_count"] for row in clusters] == [1], (turn, clusters)
            statements = seen
        turn += 1
    assert statements >= 2


# ─── 계획 ────────────────────────────────────────────────────────────────────

_LARGE_SEED_SQL: Final[str] = """
INSERT INTO feature.features (
    feature_id, kind, name, category, coord,
    lifecycle_state, publication_state, quality_state, sido_code
)
SELECT CAST(md5('bbox-plan-' || g) AS uuid),
    CASE WHEN g % 100 = 0 THEN 'event' WHEN g % 100 = 1 THEN 'price' ELSE 'place' END,
    '장소', (ARRAY['02010100', '02020100', '03010000', '01020300'])[1 + g % 4],
    x_extension.ST_SetSRID(
        x_extension.ST_MakePoint(126 + (g % 300) * 0.01, 35 + (g / 300 % 200) * 0.01), 4326
    ), 'active', 'published', 'valid', '11'
FROM generate_series(1, 40000) AS g
"""
_PLAN_FILTERS: Final[tuple[dict[str, Any], ...]] = (
    {},
    *({"kinds": [kind]} for kind in ("place", "event", "price", "notice", "route", "area")),
    {"categories": ["02010100"]},
    {"match": ["place:02000000"], "exclude": ["place:06020000"]},
    {"match": ["place", "event", "notice"], "exclude": ["place:06020000"]},
    {"match": ["event"]},
)
#: 점의 좌표 색인. 경로·구역 갈래의 ``..._bounds_gist``는 넣지 않는다. 그 갈래는 원본 geometry 표의
#: GiST로 화면을 판정한 뒤 여기서 id로만 찾는다.
_GIST_INDEXES: Final[frozenset[str]] = frozenset(
    {
        "idx_feature_cluster_points_coord_gist",
        "idx_feature_cluster_points_notice_coord_gist",
    }
)


def _scans(plan: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """좁은 표를 읽는 node와 그 색인 node."""
    if plan.get("Relation Name") == "feature_cluster_points" or "feature_cluster_points" in str(
        plan.get("Index Name")
    ):
        yield plan
    for child in plan.get("Plans", ()):
        yield from _scans(child)


async def _item_scans(
    session: AsyncSession, bbox: dict[str, float], filters: dict[str, Any]
) -> list[dict[str, Any]]:
    match = parse_feature_match(filters.get("match"), filters.get("exclude"))
    plan = (
        await session.execute(
            text("EXPLAIN (ANALYZE, FORMAT JSON) " + feature_repo._FEATURES_IN_BBOX_SQL),
            _binds(
                bbox,
                filters,
                limit=2000,
                cursor_feature_id=None,
                price_stale_hide_days=4,
                **bbox_arm_binds(filters.get("kinds"), match),
            ),
        )
    ).scalar_one()
    return list(_scans(plan[0]["Plan"]))


@pytest.mark.parametrize("statistics", ["analyzed", "missing", "stale"])
async def test_no_filter_drops_the_view_from_the_coordinate_index(
    migrated_session: AsyncSession, statistics: str
) -> None:
    """어떤 kind·분류를 골라도 좌표 색인을 화면 좌표 없이 훑지 않는다.

    좌표 색인은 공지·경로·구역을 뺀 부분 색인이다. 세 갈래를 한 ``WHERE``에 OR로 묶었을 때는
    ``kinds=['place']``만으로 부분 색인의 조건이 채워져, 화면 좌표를 색인 조건에 넣지 않고 색인
    전체를 훑는 계획이 골라졌다. 통계가 없거나 낡았을 때도 그런 계획이 없어야 한다.
    """
    if statistics == "stale":
        await migrated_session.execute(text("ANALYZE feature.feature_cluster_points"))
    await migrated_session.execute(text(_LARGE_SEED_SQL))
    if statistics == "analyzed":
        await migrated_session.execute(text("ANALYZE feature.features"))
        await migrated_session.execute(text("ANALYZE feature.feature_cluster_points"))
    small = {"min_lon": 127.0, "min_lat": 36.0, "max_lon": 127.05, "max_lat": 36.05}
    for filters in _PLAN_FILTERS:
        for bbox in (small, _NATIONWIDE):
            scans = await _item_scans(migrated_session, bbox, filters)
            for scan in scans:
                where = json.dumps([filters, bbox, scan], ensure_ascii=False)
                assert scan["Node Type"] != "Seq Scan", where
                if scan.get("Index Name") in _GIST_INDEXES:
                    assert "&&" in scan.get("Index Cond", ""), where
        if statistics != "analyzed":
            continue
        # 작은 화면은 화면 밖의 행을 읽지 않는다. 드문 종류는 종류 색인으로 찾아도 된다.
        points = await _item_scans(migrated_session, small, filters)
        read = sum(
            (scan["Actual Rows"] + scan.get("Rows Removed by Filter", 0)) * scan["Actual Loops"]
            for scan in points
            if "Relation Name" in scan
        )
        assert read <= 500, (filters, read, points)


async def test_unneeded_arms_leave_the_plan(migrated_session: AsyncSession) -> None:
    """고른 kind가 들어갈 수 없는 갈래는 계획에서 빠진다."""
    small = {"min_lon": 127.0, "min_lat": 36.0, "max_lon": 127.05, "max_lat": 36.05}
    for kinds, arms in ((["place"], 1), (["notice"], 1), (["route"], 1), (["area"], 1), (None, 3)):
        scans = await _item_scans(migrated_session, small, {"kinds": kinds} if kinds else {})
        tables = [scan for scan in scans if "Relation Name" in scan]
        assert len(tables) == arms, (kinds, tables)


async def test_recoded_points_share_order_and_filters(migrated_session: AsyncSession) -> None:
    """분류가 바뀐 점과 원래 점을 한 개씩 이어 읽어도 집계와 같은 장소만 한 번씩 나온다."""
    from uuid import UUID

    from kortravelmap.infra.pinvi_enrichment_repo import put

    db = migrated_session
    ids = [UUID(int=n) for n in range(1, 5)]
    await db.execute(
        text("""INSERT INTO feature.features(feature_id, kind, name, category, coord, sido_code)
            VALUES (:fid, 'place', '분류 시험', :category,
                    x_extension.ST_SetSRID(x_extension.ST_MakePoint(127, 37), 4326), '11')"""),
        [{"fid": fid, "category": "02020100" if fid == ids[1] else "02010100"} for fid in ids],
    )
    await put(db, ids[1], 1, "02010100", {})
    await put(db, ids[2], 1, "02020100", {})
    for filters in ({"categories": ["02010100"]}, {"match": ["place:02010000"]}):
        args = _call(filters)
        cursor = None
        for expected in (ids[0], ids[1], ids[3]):
            rows = await feature_repo.features_in_bbox(
                db, **_NATIONWIDE, **args, limit=1, cursor=cursor
            )
            assert [row["feature_id"] for row in rows] == [expected]
            assert rows[0]["category"] == "02010100"
            cursor = feature_repo.encode_bbox_cursor(str(expected))
        assert not await feature_repo.features_in_bbox(db, **_NATIONWIDE, **args, cursor=cursor)
        groups = await feature_repo.cluster_features_in_bbox(
            db, **_NATIONWIDE, **args, cluster_unit="sido"
        )
        assert [group["feature_count"] for group in groups] == [3]
