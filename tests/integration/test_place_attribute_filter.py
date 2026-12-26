"""장소 속성 필터·코드(ADR-121 §7) — 실 PostGIS에서 읽기 경로 전부.

속성은 source link에서 유도한다: Feature에 걸린 ``primary``/``enrichment`` link의 원천 entity
(dataset, entity 유형)이 ``feature.dataset_place_attributes``에서 코드에 묶이면 그 Feature가
그 속성을 가진다. 여기서는 master Feature 셋에 MCST 목록 entity를 ``enrichment``로 직접 걸고
(붙임 엔진은 ``test_theme_attach_load.py``가 본다) 다음을 확인한다.

- 검색(bbox·q)·in-bounds(item·cluster)·주변·목록이 **AND** 의미로 거른다.
- 응답 행의 ``attribute_codes``가 정렬된 공개 코드다.
- ``secondary`` 같은 다른 역할의 link·묶이지 않은 entity 유형은 속성을 만들지 않는다.
- 읽기는 API runtime role(``ktm_feature_service``)로 돈다 — 권한 회귀를 본다.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.infra import admin_feature_repo, feature_repo, merge_repo, place_attribute_repo
from tests.integration._attribute_filter_before import attribute_filter_before
from tests.integration._feature_ids import feature_uuid
from tests.integration.conftest import as_api_runtime

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_FETCHED = datetime(2026, 11, 10, 3, 0, tzinfo=UTC)
_SIGNING_KEY = b"place-attribute-filter-integration-cursor-key-0001"
_MCST = "python-mcst-api"
_BARRIER_FREE_DATASET = "mcst_barrier_free_places_csv"
_PET_DATASET = "mcst_pet_friendly_culture_facilities_csv"
#: 다른 모듈의 seed와 겹치지 않는 빈 좌표대(부산 앞바다 쪽).
_LON, _LAT = 129.3311, 35.0123
_BBOX = (_LON - 0.01, _LAT - 0.01, _LON + 0.01, _LAT + 0.01)

_BOTH = "pa:both"  # 무장애 + 반려동물
_BARRIER_ONLY = "pa:barrier-only"
_TARGET_ID = feature_uuid("pa:nearby-target")
_NONE = "pa:none"  # 속성 link 없음(secondary 역할 link만)


async def _dataset_id(session: AsyncSession, dataset_key: str, provider: str = _MCST) -> int:
    return int(
        (
            await session.execute(
                text(
                    """
                    INSERT INTO provider_sync.provider_datasets (
                        provider, dataset_key, display_name, source_kind,
                        is_active, capabilities
                    )
                    SELECT :provider, :dataset_key, :dataset_key, 'system', true,
                           jsonb_build_object('schema_version', 1,
                                              'produces', '[]'::jsonb,
                                              'extensions', '{}'::jsonb)
                    ON CONFLICT (provider, dataset_key) DO UPDATE
                        SET display_name = provider_datasets.display_name
                    RETURNING provider_dataset_id
                    """
                ),
                {"provider": provider, "dataset_key": dataset_key},
            )
        ).scalar_one()
    )


async def _map_dataset(session: AsyncSession, dataset_key: str, code: str) -> int:
    """migration 446 seed가 없는 환경(빈 catalog)에서도 (dataset, culture_place) → 코드를 건다."""
    dataset_id = await _dataset_id(session, dataset_key)
    await session.execute(
        text(
            """
            INSERT INTO feature.dataset_place_attributes (
                provider_dataset_id, source_entity_type, attribute_code
            )
            VALUES (:dataset_id, 'culture_place', :code)
            ON CONFLICT DO NOTHING
            """
        ),
        {"dataset_id": dataset_id, "code": code},
    )
    return dataset_id


async def _insert_place(
    session: AsyncSession, *, label: str, name: str, east_m: float
) -> str:
    feature_id = feature_uuid(label)
    await session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, coord,
                lifecycle_state, publication_state, quality_state, updated_at,
                sido_code, sigungu_code, legal_dong_code
            )
            VALUES (
                :feature_id, 'place', :name, '01040100',
                x_extension.ST_SetSRID(
                    x_extension.ST_MakePoint(
                        CAST(:lon AS double precision), CAST(:lat AS double precision)
                    ),
                    4326
                ),
                'active', 'published', 'valid', :updated_at,
                '26', '26440', '2644010100'
            )
            """
        ),
        {
            "feature_id": feature_id,
            "name": name,
            "lon": _LON + east_m / 91_000.0,
            "lat": _LAT,
            "updated_at": _FETCHED,
        },
    )
    return feature_id


async def _link(
    session: AsyncSession,
    *,
    feature_id: str,
    dataset_id: int,
    entity_id: str,
    role: str,
    entity_type: str = "culture_place",
) -> None:
    entity_key = f"pa-entity:{dataset_id}:{entity_type}:{entity_id}"
    await session.execute(
        text(
            """
            INSERT INTO provider_sync.source_entities (
                source_entity_key, provider_dataset_id, source_entity_type,
                source_entity_id, first_seen_at, last_seen_at
            )
            VALUES (:entity_key, :dataset_id, :entity_type, :entity_id, :ts, :ts)
            """
        ),
        {
            "entity_key": entity_key,
            "dataset_id": dataset_id,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "ts": _FETCHED,
        },
    )
    await session.execute(
        text(
            """
            INSERT INTO provider_sync.source_links (
                feature_id, source_entity_key, source_role, match_method, confidence
            )
            VALUES (:feature_id, :entity_key, :role, 'natural_key', 90)
            """
        ),
        {"feature_id": feature_id, "entity_key": entity_key, "role": role},
    )


async def _seed(session: AsyncSession) -> dict[str, str]:
    await session.execute(
        text(
            """
            INSERT INTO ops.poi_cache_targets (
                target_id, external_system, target_key, lon, lat, coord, coord_key, radius_km
            )
            VALUES (
                CAST(:target_id AS uuid), 'pa-filter', 'pa-1',
                CAST(:lon AS double precision), CAST(:lat AS double precision),
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(
                    CAST(:lon AS double precision), CAST(:lat AS double precision)), 4326),
                'pa-filter:p6', 1.0
            )
            """
        ),
        {"target_id": _TARGET_ID, "lon": _LON, "lat": _LAT},
    )
    barrier = await _map_dataset(session, _BARRIER_FREE_DATASET, "barrier_free")
    pet = await _map_dataset(session, _PET_DATASET, "pet_friendly")
    base = await _dataset_id(session, "datagokr_museums", provider="data.go.kr-standard")
    ids = {
        _BOTH: await _insert_place(session, label=_BOTH, name="속성필터테스트박물관 가", east_m=0),
        _BARRIER_ONLY: await _insert_place(
            session, label=_BARRIER_ONLY, name="속성필터테스트박물관 나", east_m=40
        ),
        _NONE: await _insert_place(session, label=_NONE, name="속성필터테스트박물관 다", east_m=80),
    }
    for label, feature_id in ids.items():
        # master의 primary link(비MCST) — 속성과 무관하다.
        await _link(
            session, feature_id=feature_id, dataset_id=base, entity_id=label,
            role="primary", entity_type="museum",
        )
    await _link(
        session, feature_id=ids[_BOTH], dataset_id=barrier, entity_id="bf-1", role="enrichment"
    )
    await _link(
        session, feature_id=ids[_BOTH], dataset_id=pet, entity_id="pet-1", role="enrichment"
    )
    await _link(
        session, feature_id=ids[_BARRIER_ONLY], dataset_id=barrier, entity_id="bf-2",
        role="enrichment",
    )
    # 속성을 만들지 않는 link — 다른 역할, 묶이지 않은 entity 유형.
    await _link(
        session, feature_id=ids[_NONE], dataset_id=pet, entity_id="pet-3", role="media"
    )
    await _link(
        session, feature_id=ids[_NONE], dataset_id=barrier, entity_id="bf-3",
        role="enrichment", entity_type="unmapped_type",
    )
    await session.flush()
    return ids


#: 화면·공개·도형 판정이 갈리는 행. 모두 무장애 속성이 있다.
#: (이름표, kind, 대표 좌표의 동쪽 치우침(도, None이면 좌표 없음), 공개 상태)
_EDGES: tuple[tuple[str, str, float | None, str], ...] = (
    ("pa:edge-outside", "place", 0.05, "published"),
    ("pa:edge-private", "place", 0.002, "suppressed"),
    ("pa:edge-no-coord", "place", None, "published"),
    # 대표 좌표는 화면 밖이고 도형은 화면에 걸친다.
    ("pa:edge-route", "route", 0.03, "published"),
    ("pa:edge-area", "area", 0.03, "published"),
    ("pa:edge-notice", "notice", 0.003, "published"),
    ("pa:edge-notice-ended", "notice", 0.004, "published"),
    ("pa:edge-notice-outside", "notice", 0.05, "published"),
    ("pa:edge-event", "event", 0.005, "published"),
    ("pa:edge-event-ended", "event", 0.006, "published"),
)


async def _seed_edges(session: AsyncSession) -> dict[str, str]:
    barrier = await _dataset_id(session, _BARRIER_FREE_DATASET)
    ids = {label: feature_uuid(label) for label, *_ in _EDGES}
    for label, kind, east, publication in _EDGES:
        await session.execute(
            text(
                """
                INSERT INTO feature.features (
                    feature_id, kind, name, category, coord,
                    lifecycle_state, publication_state, quality_state, updated_at,
                    sido_code, sigungu_code, legal_dong_code
                )
                VALUES (
                    :feature_id, :kind, :name, '01040100',
                    x_extension.ST_SetSRID(x_extension.ST_MakePoint(
                        CAST(:lon AS double precision), CAST(:lat AS double precision)), 4326),
                    'active', :publication, 'valid', :updated_at,
                    '26', '26440', '2644010100'
                )
                """
            ),
            {
                "feature_id": ids[label], "kind": kind, "name": f"속성경계 {label}",
                "lon": None if east is None else _LON + east, "lat": _LAT,
                "publication": publication, "updated_at": _FETCHED,
            },
        )
        await _link(
            session, feature_id=ids[label], dataset_id=barrier, entity_id=label, role="enrichment"
        )
    shape = {"west": _LON, "east": _LON + 0.03, "south": _LAT, "north": _LAT + 0.001}
    route, area = ids["pa:edge-route"], ids["pa:edge-area"]
    for statement, params in (
        (
            "INSERT INTO feature.feature_routes "
            "(feature_id, kind, route_type, geometry_source, geometry_status) "
            "VALUES (:id, 'route', 'hiking', 'provider', 'present')",
            {"id": route},
        ),
        (
            "INSERT INTO feature.feature_route_geometries (feature_id, kind, geom) "
            "VALUES (:id, 'route', x_extension.ST_Multi(x_extension.ST_SetSRID("
            "x_extension.ST_MakeLine("
            "x_extension.ST_MakePoint("
            "CAST(:west AS double precision), CAST(:south AS double precision)), "
            "x_extension.ST_MakePoint("
            "CAST(:east AS double precision), CAST(:north AS double precision))), 4326)))",
            {"id": route, **shape},
        ),
        (
            "INSERT INTO feature.feature_areas "
            "(feature_id, kind, geom, area_kind, area_square_meters) "
            "VALUES (:id, 'area', x_extension.ST_Multi(x_extension.ST_MakeEnvelope("
            "CAST(:west AS double precision), CAST(:south AS double precision), "
            "CAST(:east AS double precision), CAST(:north AS double precision), 4326)), "
            "'park', 10)",
            {"id": area, **shape},
        ),
        *(
            (
                "INSERT INTO feature.feature_notices "
                "(feature_id, kind, notice_type, valid_end_time) "
                "VALUES (:id, 'notice', 'safety', now() + make_interval(days => :days))",
                {"id": ids[label], "days": days},
            )
            for label, days in (
                ("pa:edge-notice", 1), ("pa:edge-notice-ended", -1), ("pa:edge-notice-outside", 1),
            )
        ),
        *(
            (
                "INSERT INTO feature.feature_events (feature_id, kind, event_kind, ends_on) "
                "VALUES (:id, 'event', 'festival', "
                "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date + CAST(:days AS integer))",
                {"id": ids[label], "days": days},
            )
            for label, days in (("pa:edge-event", 2), ("pa:edge-event-ended", -2))
        ),
    ):
        await session.execute(text(statement), params)
    await session.flush()
    return ids


def _ours(ids: dict[str, str], found: list[str]) -> set[str]:
    reverse = {value: key for key, value in ids.items()}
    return {reverse[value] for value in found if value in reverse}


async def test_catalog_and_feature_attributes_follow_links(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    ids = await _seed(session)
    async with session.begin_nested(), as_api_runtime(session):
        catalog = await place_attribute_repo.list_place_attributes(session, public_only=True)
        both = await place_attribute_repo.list_feature_place_attributes(session, ids[_BOTH])
        none = await place_attribute_repo.list_feature_place_attributes(session, ids[_NONE])
    codes = [item.code for item in catalog]
    assert {"barrier_free", "pet_friendly"} <= set(codes)
    # catalog는 sort_order 순이다(반려동물 10 < 무장애 30).
    assert codes.index("pet_friendly") < codes.index("barrier_free")
    assert [item.code for item in both] == ["pet_friendly", "barrier_free"]
    assert none == ()
    digest = place_attribute_repo.place_attribute_digest(both)
    assert digest is not None
    assert len(digest) == 16


async def test_bbox_and_cluster_filter_with_and_semantics(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    ids = await _seed(session)
    min_lon, min_lat, max_lon, max_lat = _BBOX
    bbox = {"min_lon": min_lon, "min_lat": min_lat, "max_lon": max_lon, "max_lat": max_lat}
    async with session.begin_nested(), as_api_runtime(session):
        unfiltered = await feature_repo.features_in_bbox(session, **bbox, limit=500)
        barrier = await feature_repo.features_in_bbox(
            session, **bbox, attributes=["barrier_free"], limit=500
        )
        both = await feature_repo.features_in_bbox(
            session, **bbox, attributes=["pet_friendly", "barrier_free"], limit=500
        )
        with_geometry = await feature_repo.features_in_bbox(
            session, **bbox, attributes=["barrier_free"], include_geometry=True, limit=500
        )
        clusters = await feature_repo.cluster_features_in_bbox(
            session, **bbox, cluster_unit="sigungu", attributes=["barrier_free"]
        )
        both_clusters = await feature_repo.cluster_features_in_bbox(
            session, **bbox, cluster_unit="sigungu",
            attributes=["barrier_free", "pet_friendly"],
        )
    assert _ours(ids, [str(row["feature_id"]) for row in unfiltered]) == {
        _BOTH, _BARRIER_ONLY, _NONE,
    }
    assert _ours(ids, [str(row["feature_id"]) for row in barrier]) == {_BOTH, _BARRIER_ONLY}
    assert _ours(ids, [str(row["feature_id"]) for row in both]) == {_BOTH}
    assert _ours(ids, [str(row["feature_id"]) for row in with_geometry]) == {
        _BOTH, _BARRIER_ONLY,
    }
    codes = {str(row["feature_id"]): list(row["attribute_codes"]) for row in unfiltered}
    assert codes[ids[_BOTH]] == ["barrier_free", "pet_friendly"]
    assert codes[ids[_BARRIER_ONLY]] == ["barrier_free"]
    assert codes[ids[_NONE]] == []
    by_key = {row["cluster_key"]: row["feature_count"] for row in clusters}
    assert by_key.get("26440", 0) >= 2
    both_by_key = {row["cluster_key"]: row["feature_count"] for row in both_clusters}
    assert both_by_key.get("26440", 0) == by_key["26440"] - 1


async def test_search_filters_with_and_semantics_and_codes(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    ids = await _seed(session)
    async with session.begin_nested(), as_api_runtime(session):
        bbox_page = await feature_repo.search_features(
            session, bbox=_BBOX, attributes=["barrier_free"], page_size=50,
            include_total=True, cursor_signing_key=_SIGNING_KEY,
        )
        q_page = await feature_repo.search_features(
            session, q="속성필터테스트박물관", attributes=["barrier_free", "pet_friendly"],
            page_size=50, include_total=True, cursor_signing_key=_SIGNING_KEY,
        )
        q_all = await feature_repo.search_features(
            session, q="속성필터테스트박물관", page_size=50, cursor_signing_key=_SIGNING_KEY,
        )
    assert _ours(ids, [item.feature_id for item in bbox_page.items]) == {_BOTH, _BARRIER_ONLY}
    assert bbox_page.total_count is not None
    assert bbox_page.total_count >= 2
    assert _ours(ids, [item.feature_id for item in q_page.items]) == {_BOTH}
    assert q_page.total_count == 1
    both_row = next(item for item in q_page.items if item.feature_id == ids[_BOTH])
    assert both_row.attribute_codes == ("barrier_free", "pet_friendly")
    assert _ours(ids, [item.feature_id for item in q_all.items]) == {
        _BOTH, _BARRIER_ONLY, _NONE,
    }


async def test_search_cursor_binds_the_attribute_filter(
    migrated_session: AsyncSession,
) -> None:
    """필터가 있는 cursor를 필터 없이 이어 쓰면 CURSOR_QUERY_MISMATCH다."""
    from kortravelmap.core.exceptions import FeatureSearchCursorQueryMismatchError

    session = migrated_session
    await _seed(session)
    async with session.begin_nested(), as_api_runtime(session):
        first = await feature_repo.search_features(
            session, bbox=_BBOX, attributes=["barrier_free"], page_size=1,
            cursor_signing_key=_SIGNING_KEY,
        )
        assert first.next_cursor is not None
        second = await feature_repo.search_features(
            session, bbox=_BBOX, attributes=["barrier_free"], page_size=1,
            cursor=first.next_cursor, cursor_signing_key=_SIGNING_KEY,
        )
        assert second.items
        with pytest.raises(FeatureSearchCursorQueryMismatchError):
            await feature_repo.search_features(
                session, bbox=_BBOX, page_size=1, cursor=first.next_cursor,
                cursor_signing_key=_SIGNING_KEY,
            )


async def test_nearby_filters_with_and_semantics_and_codes(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    ids = await _seed(session)
    async with session.begin_nested(), as_api_runtime(session):
        page = await feature_repo.features_nearby(
            session, lon=_LON, lat=_LAT, radius_m=500, attributes=["barrier_free"], limit=50
        )
        both = await feature_repo.features_nearby(
            session, lon=_LON, lat=_LAT, radius_m=500,
            attributes=["barrier_free", "pet_friendly"], limit=50,
        )
        by_name = await feature_repo.features_nearby(
            session, lon=_LON, lat=_LAT, radius_m=500, attributes=["pet_friendly"],
            sort="name", limit=50,
        )
    assert _ours(ids, [item.feature_id for item in page.items]) == {_BOTH, _BARRIER_ONLY}
    assert _ours(ids, [item.feature_id for item in both.items]) == {_BOTH}
    assert _ours(ids, [item.feature_id for item in by_name.items]) == {_BOTH}
    row = next(item for item in page.items if item.feature_id == ids[_BARRIER_ONLY])
    assert row.attribute_codes == ("barrier_free",)


async def test_admin_reads_apply_the_same_filter(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    ids = await _seed(session)
    min_lon, min_lat, max_lon, max_lat = _BBOX
    async with session.begin_nested(), as_api_runtime(session):
        items = await admin_feature_repo.admin_features_in_bbox(
            session, min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat,
            attributes=["barrier_free", "pet_friendly"],
        )
        clusters = await admin_feature_repo.cluster_admin_features_in_bbox(
            session, min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat,
            cluster_unit="sigungu", attributes=["barrier_free", "pet_friendly"],
        )
        listed = await admin_feature_repo.list_admin_features(
            session, q="속성필터테스트박물관", search_scope="feature",
            attributes=["barrier_free"], page_size=50,
        )
    cluster = next(row for row in clusters if row["cluster_key"] == "26440")
    assert cluster["feature_count"] == 1
    assert cluster["singleton"]["feature_uuid"] == ids[_BOTH]
    assert _ours(ids, [str(row["feature_id"]) for row in items]) == {_BOTH}
    codes = {str(row["feature_id"]): list(row["attribute_codes"]) for row in items}
    assert codes[ids[_BOTH]] == ["barrier_free", "pet_friendly"]
    assert _ours(ids, [item.feature_id for item in listed.items]) == {_BOTH, _BARRIER_ONLY}


async def test_admin_only_codes_never_reach_public_reads(
    migrated_session: AsyncSession,
) -> None:
    """``visibility='admin_only'`` 코드는 공개 코드·상세·digest에 없고 admin 읽기에는 있다."""

    session = migrated_session
    ids = await _seed(session)
    await session.execute(
        text(
            "INSERT INTO feature.place_attributes "
            "(attribute_code, label_ko, attribute_group, visibility, sort_order) "
            "VALUES ('test_admin_only', '운영 전용 시험', 'companion', 'admin_only', 999)"
        )
    )
    hidden = await _map_dataset(session, "mcst_test_admin_only", "test_admin_only")
    await _link(
        session, feature_id=ids[_BOTH], dataset_id=hidden, entity_id="ao-1", role="enrichment"
    )
    await session.flush()
    min_lon, min_lat, max_lon, max_lat = _BBOX
    bbox = {"min_lon": min_lon, "min_lat": min_lat, "max_lon": max_lon, "max_lat": max_lat}
    async with session.begin_nested(), as_api_runtime(session):
        public_rows = await feature_repo.features_in_bbox(session, **bbox, limit=500)
        public_detail = await place_attribute_repo.list_feature_place_attributes(
            session, ids[_BOTH], public_only=True
        )
        admin_rows = await admin_feature_repo.admin_features_in_bbox(session, **bbox)
    public_codes = {
        str(row["feature_id"]): list(row["attribute_codes"]) for row in public_rows
    }
    assert public_codes[ids[_BOTH]] == ["barrier_free", "pet_friendly"]
    assert "test_admin_only" not in [item.code for item in public_detail]
    admin_codes = {str(row["feature_id"]): list(row["attribute_codes"]) for row in admin_rows}
    assert "test_admin_only" in admin_codes[ids[_BOTH]]


_CODES = ["barrier_free", "pet_friendly"]
_VIEW = dict(zip(("min_lon", "min_lat", "max_lon", "max_lat"), _BBOX, strict=True))
_NEAR = {"lon": _LON, "lat": _LAT, "radius_m": 500, "limit": 50}
#: 속성 필터를 쓰는 읽기 경로 전부.
_READS: dict[str, Callable[[Any, list[str]], Awaitable[Any]]] = {
    "map_items": lambda s, a: feature_repo.features_in_bbox(s, **_VIEW, attributes=a, limit=500),
    "map_geometry": lambda s, a: feature_repo.features_in_bbox(
        s, **_VIEW, attributes=a, include_geometry=True, limit=500
    ),
    "cluster": lambda s, a: feature_repo.cluster_features_in_bbox(
        s, **_VIEW, cluster_unit="sigungu", attributes=a
    ),
    "cluster_points": lambda s, a: feature_repo.cluster_features_in_bbox(
        s, **_VIEW, cluster_unit="sigungu", kinds=["place"], attributes=a
    ),
    "nearby_distance": lambda s, a: feature_repo.features_nearby(s, **_NEAR, attributes=a),
    "nearby_name": lambda s, a: feature_repo.features_nearby(
        s, **_NEAR, sort="name", attributes=a
    ),
    "nearby_updated": lambda s, a: feature_repo.features_nearby(
        s, **_NEAR, sort="last_updated_at", attributes=a
    ),
    "nearby_wide": lambda s, a: feature_repo.features_nearby(
        s, **{**_NEAR, "radius_m": 6000}, attributes=a
    ),
    "nearby_target": lambda s, a: feature_repo.features_nearby_poi_cache_target(
        s, target_id=_TARGET_ID, radius_km=0.5, sort="name", attributes=a
    ),
    "search_bbox": lambda s, a: feature_repo.search_features(
        s, bbox=_BBOX, attributes=a, page_size=50, include_total=True,
        cursor_signing_key=_SIGNING_KEY,
    ),
    "search_name": lambda s, a: feature_repo.search_features(
        s, q="속성필터테스트박물관", attributes=a, page_size=50, include_total=True,
        cursor_signing_key=_SIGNING_KEY,
    ),
    "admin_map": lambda s, a: admin_feature_repo.admin_features_in_bbox(
        s, **_VIEW, attributes=a
    ),
    "admin_cluster": lambda s, a: admin_feature_repo.cluster_admin_features_in_bbox(
        s, **_VIEW, cluster_unit="sigungu", attributes=a
    ),
    "admin_list": lambda s, a: admin_feature_repo.list_admin_features(
        s, q="속성필터테스트박물관", search_scope="feature", attributes=a, page_size=50
    ),
    "admin_list_by_name": lambda s, a: admin_feature_repo.list_admin_features(
        s, attributes=a, sort="name", order="asc", page_size=50
    ),
}


class _Recorder:
    """읽기가 보낸 속성 조회를 기록한다. ``before``면 그 조회를 종전 SQL로 바꿔 보낸다.

    ``scan``이면 속성 장소가 많을 때 쓰는 갈래(범위로 훑기)를 적은 자료에서도 고르게 한다.
    """

    def __init__(
        self, session: AsyncSession, *, before: bool = False, scan: bool = False
    ) -> None:
        self._session = session
        self._before = before
        self._scan = scan
        self.sent: list[tuple[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)

    async def execute(self, statement: Any, params: Any = None, **kwargs: Any) -> Any:
        sql = str(getattr(statement, "text", statement))
        if "FROM attribute_features)" in sql:
            self.sent.append((sql, params))
            if self._before:
                statement = text(attribute_filter_before(sql))
            elif self._scan:
                probe_max = feature_repo._ATTRIBUTE_PROBE_MAX
                statement = text(
                    sql.replace(f"<= {probe_max}", "<= 0").replace(f"> {probe_max}", "> 0")
                )
        return await self._session.execute(statement, params, **kwargs)


async def _seed_merged(session: AsyncSession) -> dict[str, str]:
    """장소를 합친 뒤의 자료. 접힌 장소는 퇴역하고 그 원천이 남은 장소에 붙는다."""
    ids = {**await _seed(session), **await _seed_edges(session)}
    async with session.begin_nested(), as_api_runtime(session):
        # 속성이 없던 장소가 무장애 원천을 받는다.
        await merge_repo.apply_feature_merge(
            session, master_id=ids[_NONE], loser_id=ids[_BARRIER_ONLY]
        )
        # 이미 무장애인 장소에 무장애 원천이 하나 더 붙는다.
        await merge_repo.apply_feature_merge(
            session, master_id=ids[_BOTH], loser_id=ids["pa:edge-outside"]
        )
    return ids


@pytest.mark.parametrize("merged", [False, True], ids=["plain", "merged"])
@pytest.mark.parametrize("read", _READS)
async def test_reads_match_the_previous_filter(
    migrated_session: AsyncSession, read: str, merged: bool
) -> None:
    session = migrated_session
    if merged:
        await _seed_merged(session)
    else:
        await _seed(session)
        await _seed_edges(session)
    for codes in (["barrier_free"], ["pet_friendly"], _CODES, ["barrier_free", "no_such_code"]):
        async with session.begin_nested(), as_api_runtime(session):
            current, before = _Recorder(session), _Recorder(session, before=True)
            now = await _READS[read](current, codes)
            assert now == await _READS[read](before, codes), codes
            assert now == await _READS[read](_Recorder(session, scan=True), codes), codes
        assert current.sent
        assert before.sent


async def test_edge_rows_keep_their_place(migrated_session: AsyncSession) -> None:
    """화면 밖·비공개·좌표 없음·도형만 걸침·끝난 것이 각 읽기에서 있어야 할 곳에만 있다."""
    session = migrated_session
    await _seed(session)
    ids = await _seed_edges(session)
    codes = ["barrier_free"]
    shapes = {"pa:edge-route", "pa:edge-area"}
    current = {"pa:edge-notice", "pa:edge-event"}
    for scan in (False, True):
        async with session.begin_nested(), as_api_runtime(session):
            reader = _Recorder(session, scan=scan)
            mapped = await _READS["map_items"](reader, codes)
            searched = await _READS["search_bbox"](reader, codes)
            admin_mapped = await _READS["admin_map"](reader, codes)
            admin_listed = await _READS["admin_list_by_name"](reader, codes)
        assert _ours(ids, [str(row["feature_id"]) for row in mapped]) == shapes | current
        # 범위 검색은 도형이 아니라 대표 좌표로 본다.
        assert _ours(ids, [item.feature_id for item in searched.items]) == current
        assert _ours(ids, [str(row["feature_id"]) for row in admin_mapped]) == shapes | current | {
            "pa:edge-private", "pa:edge-notice-ended", "pa:edge-event-ended",
        }
        # 관리 표는 화면이 없다. 끝난 공지만 기본으로 뺀다.
        assert _ours(ids, [item.feature_id for item in admin_listed.items]) == set(ids) - {
            "pa:edge-notice-ended"
        }


@pytest.mark.parametrize("radius_m", [500, 10_000, 10_001, 100_000])
async def test_nearby_choice_does_not_change_results(
    migrated_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, radius_m: int
) -> None:
    """어느 문장을 고르든 종전 필터와 결과와 순서가 같다. 접힌 장소는 나오지 않는다."""
    session = migrated_session
    ids = await _seed_merged(session)
    common = False

    async def is_common(_session: Any, _code: str) -> bool:
        return common

    monkeypatch.setattr(feature_repo, "is_common_attribute", is_common)
    near = {**_NEAR, "radius_m": radius_m}
    filters: tuple[dict[str, Any], ...] = (
        {}, {"kinds": ["place"]}, {"kinds": ["event"]}, {"categories": ["01040100"]},
        {"categories": ["02010100"]}, {"providers": ["data.go.kr-standard"]},
        {"providers": ["no-such-provider"]},
    )
    for sort in ("distance", "name", "last_updated_at"):
        for wanted in filters:
            for codes in (["barrier_free"], ["pet_friendly"], _CODES):
                pages = []
                for common in (False, True):
                    current, before = _Recorder(session), _Recorder(session, before=True)
                    async with session.begin_nested(), as_api_runtime(session):
                        for reader in (current, before):
                            pages.append(
                                await feature_repo.features_nearby(
                                    reader, **near, **wanted, sort=sort, attributes=codes
                                )
                            )
                    from_attribute = "attribute_features_in_view" in current.sent[0][0]
                    expected = not (
                        common and radius_m > 10_000 and sort == "distance" and len(codes) == 1
                    )
                    assert from_attribute is expected
                assert all(page == pages[0] for page in pages), (sort, wanted, codes)
                if not wanted and codes == ["barrier_free"]:
                    found = _ours(ids, [item.feature_id for item in pages[0].items])
                    assert {_NONE, _BOTH} <= found
                    assert not found & {_BARRIER_ONLY, "pa:edge-outside"}


async def test_nearby_attribute_pages_join_without_gaps(migrated_session: AsyncSession) -> None:
    """속성 장소에서 출발하는 page를 이어 읽으면 한 번에 읽은 것과 같다."""
    session = migrated_session
    await _seed(session)
    await _seed_edges(session)
    near = {**_NEAR, "radius_m": 6000, "attributes": ["barrier_free"]}
    for sort in ("distance", "name", "last_updated_at"):
        whole = await feature_repo.features_nearby(session, **near, sort=sort)
        assert len(whole.items) >= 5
        found: list[Any] = []
        cursor: str | None = None
        while True:
            page = await feature_repo.features_nearby(
                session, **{**near, "limit": 2}, sort=sort, cursor=cursor
            )
            found.extend(page.items)
            cursor = page.next_cursor
            if cursor is None:
                break
        assert found == list(whole.items), sort


@pytest.mark.parametrize("radius_m", [1, 500, 10_000, 100_000])
async def test_nearby_envelope_covers_the_radius(
    migrated_session: AsyncSession, radius_m: int
) -> None:
    """좁은 표에서 미리 거르는 범위가 반경보다 작으면 장소를 조용히 빠뜨린다."""
    sql = (
        feature_repo._NEARBY_COORD_ORIGIN_SQL
        + f""", circle AS (
    SELECT x_extension.ST_DumpPoints(
        x_extension.ST_Transform(x_extension.ST_Buffer(o.pt_5179, o.radius_m, 90), 4326)
    ) AS dumped FROM origin AS o
)
SELECT bool_and((dumped).geom OPERATOR(x_extension.&&) {feature_repo._NEARBY_ENVELOPE_SQL})
FROM circle"""
    )
    for lon, lat in ((126.1, 33.2), (126.98, 37.56), (127.5, 36.0), (131.87, 37.24), (124.6, 38.0)):
        covered = await migrated_session.execute(
            text(sql), {"lon": lon, "lat": lat, "radius_m": radius_m}
        )
        assert covered.scalar_one() is True, (lon, lat)


async def test_repeated_attribute_reads_keep_custom_plans(migrated_session: AsyncSession) -> None:
    """값을 모르는 generic plan으로 바뀌지 않게 하고, 설정은 조회 뒤 되돌린다."""
    session = migrated_session
    await _seed(session)
    reads: dict[str, tuple[str, Callable[[Any], Awaitable[Any]]]] = {
        name: ("force_custom_plan", lambda s, name=name: _READS[name](s, ["barrier_free"]))
        for name in (
            "nearby_distance", "nearby_name", "nearby_updated", "nearby_target", "search_bbox",
            "map_items",
        )
    }
    for name, wanted in (("kinds", ["event"]), ("categories", ["02010100"]), ("providers", ["x"])):
        reads[f"nearby_{name}"] = (
            "force_custom_plan",
            lambda s, kw={name: wanted}: feature_repo.features_nearby(s, **_NEAR, **kw),
        )
    # 거르는 값이 없는 주변 조회는 종전대로 둔다.
    reads["nearby_plain"] = ("auto", lambda s: feature_repo.features_nearby(s, **_NEAR))
    for read, (expected, call) in reads.items():
        modes: list[str] = []

        class _Mode(_Recorder):
            async def execute(self, statement: Any, params: Any = None, **kwargs: Any) -> Any:
                if "FROM attribute_features)" in str(getattr(statement, "text", statement)):
                    shown = await session.execute(text("SHOW plan_cache_mode"))
                    modes.append(shown.scalar_one())  # noqa: B023 - 이 바퀴 안에서만 쓴다
                return await super().execute(statement, params, **kwargs)

        # PostgreSQL은 같은 연결의 여섯 번째 실행부터 generic plan을 고를 수 있다.
        for _ in range(7):
            await call(_Mode(session))
        assert len(modes) >= 7, read
        assert set(modes) == {expected}, read
        after = await session.execute(text("SHOW plan_cache_mode"))
        assert after.scalar_one() == "auto", read


async def test_attribute_count_matches_the_previous_count(migrated_session: AsyncSession) -> None:
    """좁은 표에서 세는 새 개수 문장이 종전 개수 문장과 같은 수를 낸다."""
    session = migrated_session
    await _seed(session)
    await _seed_edges(session)
    before = feature_repo._FEATURE_SEARCH_COUNT_SQL
    now = feature_repo._FEATURE_SEARCH_COUNT_BY_ATTRIBUTE_SQL
    probe_max = feature_repo._ATTRIBUTE_PROBE_MAX
    scan = now.replace(f"<= {probe_max}", "<= 0").replace(f"> {probe_max}", "> 0")
    assert scan != now
    seen: set[int] = set()
    for reach in (0.0045, 0.01, 0.06):
        for kinds in (None, ["place"], ["route", "area"], ["notice"], ["event"]):
            for categories in (None, ["01040100"], ["02010100"]):
                for codes in (["barrier_free"], ["pet_friendly"], _CODES):
                    binds: dict[str, Any] = {
                        "q": None, "bbox_enabled": True,
                        "min_lon": _LON - reach, "max_lon": _LON + reach,
                        "min_lat": _LAT - reach, "max_lat": _LAT + reach,
                        "kinds": kinds, "categories": categories, "attributes": codes,
                    }
                    counts = [
                        (
                            await session.execute(
                                text(sql), {name: binds[name] for name in text(sql)._bindparams}
                            )
                        ).scalar_one()
                        for sql in (before, now, scan)
                    ]
                    assert len(set(counts)) == 1, (binds, counts)
                    seen.add(counts[0])
    assert len(seen) >= 4  # 0끼리만 비교하지 않았다


async def test_attribute_filter_plan_ignores_work_mem(migrated_session: AsyncSession) -> None:
    """속성 장소 집합을 후보 행마다 다시 훑거나 갈래마다 다시 만드는 계획이 없다."""
    session = migrated_session
    await _seed(session)
    barrier = await _dataset_id(session, _BARRIER_FREE_DATASET)
    params = {"lon": _LON, "lat": _LAT, "ts": _FETCHED, "dataset_id": barrier}
    for statement in (
        """
        INSERT INTO feature.features (
            feature_id, kind, name, category, coord,
            lifecycle_state, publication_state, quality_state, updated_at,
            sido_code, sigungu_code, legal_dong_code
        )
        SELECT CAST(md5('pa-plan:' || n) AS uuid), 'place', '속성계획 ' || n, '01040100',
               x_extension.ST_SetSRID(x_extension.ST_MakePoint(
                   CAST(:lon AS double precision) + n * 1e-7,
                   CAST(:lat AS double precision)), 4326),
               'active', 'published', 'valid', :ts, '26', '26440', '2644010100'
        FROM generate_series(1, 20000) AS n
        """,
        # 장소가 아닌 갈래도 행이 충분해야 "종류 색인으로 다 읽고 거르기"가 싸 보이지 않는다.
        """
        INSERT INTO feature.features (
            feature_id, kind, name, category, coord,
            lifecycle_state, publication_state, quality_state, updated_at
        )
        SELECT CAST(md5('pa-plan-other:' || n) AS uuid),
               (ARRAY['notice', 'route', 'area'])[1 + n % 3], '속성계획 ' || n, '01040100',
               x_extension.ST_SetSRID(x_extension.ST_MakePoint(
                   CAST(:lon AS double precision) + n * 1e-7,
                   CAST(:lat AS double precision)), 4326),
               'active', 'published', 'valid', :ts
        FROM generate_series(1, 15000) AS n
        """,
        """
        INSERT INTO feature.feature_notices (feature_id, kind, notice_type)
        SELECT feature_id, 'notice', 'safety' FROM feature.features
        WHERE kind = 'notice' AND name LIKE '속성계획 %'
        """,
        """
        INSERT INTO feature.feature_routes
            (feature_id, kind, route_type, geometry_source, geometry_status)
        SELECT feature_id, 'route', 'hiking', 'provider', 'present' FROM feature.features
        WHERE kind = 'route' AND name LIKE '속성계획 %'
        """,
        """
        INSERT INTO feature.feature_route_geometries (feature_id, kind, geom)
        SELECT feature_id, 'route', x_extension.ST_Multi(x_extension.ST_MakeLine(
            coord, x_extension.ST_Translate(coord, 0.001, 0.001)))
        FROM feature.features WHERE kind = 'route' AND name LIKE '속성계획 %'
        """,
        """
        INSERT INTO feature.feature_areas (feature_id, kind, geom, area_kind, area_square_meters)
        SELECT feature_id, 'area', x_extension.ST_Multi(x_extension.ST_Expand(coord, 0.001)),
               'park', 10
        FROM feature.features WHERE kind = 'area' AND name LIKE '속성계획 %'
        """,
        """
        INSERT INTO provider_sync.source_entities (
            source_entity_key, provider_dataset_id, source_entity_type,
            source_entity_id, first_seen_at, last_seen_at
        )
        SELECT 'pa-plan:' || n, :dataset_id, 'culture_place', 'pa-plan:' || n, :ts, :ts
        FROM generate_series(1, 20000) AS n
        """,
        """
        INSERT INTO provider_sync.source_links (
            feature_id, source_entity_key, source_role, match_method, confidence
        )
        SELECT CAST(md5('pa-plan:' || n) AS uuid), 'pa-plan:' || n, 'enrichment',
               'natural_key', 90
        FROM generate_series(1, 20000) AS n
        """,
    ):
        bound = {key: value for key, value in params.items() if f":{key}" in statement}
        await session.execute(text(statement), bound)
    for table in (
        "feature.features", "feature.feature_cluster_points", "feature.dataset_place_attributes",
        "provider_sync.source_entities", "provider_sync.source_links",
        "feature.feature_notices", "feature.feature_route_geometries", "feature.feature_areas",
    ):
        await session.execute(text(f"ANALYZE {table}"))

    assert await feature_repo.is_common_attribute(session, "barrier_free")
    assert not await feature_repo.is_common_attribute(session, "pet_friendly")

    async def _plan(sql: str, params: Any, work_mem: str) -> str:
        await session.execute(text(f"SET LOCAL work_mem = '{work_mem}'"))
        rows = await session.execute(text("EXPLAIN (COSTS OFF) " + sql), params)
        return "\n".join(rows.scalars())

    for name, read in _READS.items():
        recorder = _Recorder(session)
        await read(recorder, ["barrier_free"])
        assert recorder.sent, name
        for sql, params in recorder.sent:
            for work_mem in ("64kB", "256MB"):
                plan = await _plan(sql, params, work_mem)
                # 속성 장소 집합은 갈래 수·크기와 상관없이 CTE에서 한 번만 만든다.
                assert plan.count("CTE attribute_features\n") == 1, f"{name} {work_mem}\n{plan}"
                assert plan.count("attribute_code = ANY (") == 1, f"{name} {work_mem}\n{plan}"
                by_id = "feature_id = ANY ((InitPlan"
                arms = sql.count("= ANY (CAST((SELECT ids FROM attribute_features) AS uuid[]))")
                if not arms:
                    assert "width_bucket" in plan, f"{name} {work_mem}\n{plan}"
                    continue
                # 속성 장소에서 출발하는 갈래는 모두 색인으로 찾는다. 거르는 조건이 되면 행마다
                # 배열을 처음부터 훑는다.
                lines = [line.strip() for line in plan.splitlines() if by_id in line]
                found = [line for line in lines if line.startswith("Index Cond:")]
                assert len(found) >= arms, f"{name} {work_mem}\n{plan}"
                filters = [line for line in lines if "Filter:" in line]
                assert not filters, f"{name} {work_mem}\n{plan}"
