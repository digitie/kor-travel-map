from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from kortravelmap.infra.curation_repo import (
    _GET_SERVICE_CURATION_ITEM_SNAPSHOT_SQL,
    CurationServiceCollectionSnapshot,
    get_curation_service_collection_snapshot,
    get_curation_service_item_snapshot,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def travel_runtime(dagster_runtime_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """실제 수집 LOGIN으로 적재부터 재조정까지 수행하고 모두 롤백한다."""
    async with AsyncSession(dagster_runtime_engine, expire_on_commit=False) as session:
        identity = await session.execute(
            text("""
            SELECT session_user, current_user,
                   pg_has_role(current_user,'ktm_feature_runtime','USAGE')
        """)
        )
        assert tuple(identity.one()) == ("ktm_feature_service", "ktm_feature_service", True)
        assert await session.scalar(
            text("""
            SELECT bool_and(
                has_table_privilege(role_name, 'feature.curation_collections', 'SELECT')
                AND NOT has_any_column_privilege(role_name,
                    'feature.curation_collections', 'INSERT, UPDATE')
                AND NOT has_table_privilege(role_name,
                    'feature.curation_collections', 'DELETE, TRUNCATE')
            ) FROM (VALUES (current_user), ('ktm_feature_runtime'::name)) AS roles(role_name)
        """)
        )
        parents = text("""
            SELECT collection_key, row_revision, updated_at, xmin FROM feature.curation_collections
            WHERE collection_key IN ('forest-top-100','visiting-breweries') ORDER BY collection_key
        """)
        before = (await session.execute(parents)).all()
        assert len(before) == 2
        yield session
        assert (await session.execute(parents)).all() == before


async def test_travel_parent_update_denied(travel_runtime: AsyncSession) -> None:
    # WHERE false여도 PostgreSQL은 기존 수집 SQL의 부모 UPDATE 권한을 검사한다.
    with pytest.raises(DBAPIError) as denied:
        async with travel_runtime.begin_nested():
            await travel_runtime.execute(
                text("UPDATE feature.curation_collections SET row_revision=1 WHERE false")
            )
    assert getattr(denied.value.orig, "sqlstate", None) == "42501"


async def test_brewery_reconcile_without_seed(travel_runtime: AsyncSession) -> None:
    """seed 실패와 독립적으로 두 번째 부모 UPDATE 회귀도 잡는다."""
    from kortravelmap.infra.feature_repo import lock_feature_curation_write
    from kortravelmap.infra.travel_collections import reconcile_brewery_memberships

    await lock_feature_curation_write(travel_runtime)
    await reconcile_brewery_memberships(travel_runtime, {"unmatched"})


async def _snapshot(session: AsyncSession, cid: str) -> CurationServiceCollectionSnapshot:
    page = await get_curation_service_collection_snapshot(session, collection_id=cid)
    assert page is not None
    assert page.item_count == len(page.items)
    for item in page.items:
        assert (
            await get_curation_service_item_snapshot(
                session, curation_item_id=item.curation_item_id
            )
            == item
        )
        # 단건 DTO는 item revision만 보존하므로 실제 단건 SQL의 부모 revision도 검사한다.
        result = await session.execute(
            text(_GET_SERVICE_CURATION_ITEM_SNAPSHOT_SQL),
            {"collection_id": None, "curation_item_id": item.curation_item_id},
        )
        assert result.mappings().one()["collection_row_revision"] == page.row_revision
    return page


async def test_travel_catalog(migrated_session: AsyncSession) -> None:
    rows = (
        await migrated_session.execute(
            text("""SELECT collection_key FROM feature.curation_collections
        WHERE collection_key IN ('forest-top-100','visiting-breweries')
        AND status='published' AND visibility='public'""")
        )
    ).all()
    assert len(rows) == 2


async def test_representative_course_membership(travel_runtime: AsyncSession) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from krmount import Point, Track

    from kortravelmap.infra.feature_repo import load_bundles
    from kortravelmap.infra.travel_collections import seed_travel_items
    from kortravelmap.providers.travel_content import mountain_route

    courses = []
    tracks = []
    for n in [1, 2]:
        member = f"100대명산/가리산/가리산_{n}.gpx"
        track = Track(
            member + "#1",
            f"가리산 {n}코스",
            member,
            ((Point(127.1, 37.2, None), Point(127.2, 37.2, None)),),
        )
        tracks.append(track)
        courses.append(mountain_route("15098177", track, fetched_at=datetime.now(UTC)))
    cid = await travel_runtime.scalar(
        text(
            "SELECT collection_id::text FROM feature.curation_collections "
            "WHERE collection_key='forest-top-100'"
        )
    )
    assert cid
    page = await _snapshot(travel_runtime, cid)
    assert page.item_count == 0
    await load_bundles(travel_runtime, courses)
    await seed_travel_items(travel_runtime, courses)
    first = await _snapshot(travel_runtime, cid)
    assert first.row_revision > page.row_revision
    await load_bundles(travel_runtime, courses)
    await seed_travel_items(travel_runtime, courses)
    page = await _snapshot(travel_runtime, cid)
    assert page == first
    assert page.item_count == 1
    [item] = page.items
    assert item.feature_kind == "route"
    assert item.item_title == "가리산"
    changed = mountain_route(
        "15098177",
        replace(tracks[0], name="새 코스명"),
        fetched_at=datetime.now(UTC) + timedelta(seconds=1),
    )
    # 같은 산의 다른 코스가 먼저 와도 원래 대표 코스를 갱신한다.
    reordered = [courses[1], changed]
    await load_bundles(travel_runtime, reordered)
    await seed_travel_items(travel_runtime, reordered)
    page = await _snapshot(travel_runtime, cid)
    [updated] = page.items
    assert updated.curation_item_id == item.curation_item_id
    assert updated.feature_uuid == item.feature_uuid
    assert updated.source_record_key == changed.source_record.source_record_key
    assert updated.source_record_key != item.source_record_key
    assert updated.row_revision == item.row_revision + 1
    assert page.row_revision == first.row_revision + 1
    await load_bundles(travel_runtime, reordered)
    await seed_travel_items(travel_runtime, reordered)
    assert await _snapshot(travel_runtime, cid) == page
    assert page.item_set_hash != first.item_set_hash
    await travel_runtime.execute(
        text(
            "UPDATE feature.curation_items SET status='rejected', row_revision=row_revision+1 "
            "WHERE collection_id=CAST(:cid AS uuid)"
        ),
        {"cid": cid},
    )
    rejected = await _snapshot(travel_runtime, cid)
    assert rejected.row_revision > page.row_revision
    assert rejected.item_count == 0
    await seed_travel_items(travel_runtime, courses[::-1])
    page = await _snapshot(travel_runtime, cid)
    assert page == rejected


async def test_brewery_address_correction(travel_runtime: AsyncSession) -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from kortravelmap.infra.feature_repo import load_bundles
    from kortravelmap.infra.travel_collections import (
        reconcile_brewery_memberships,
        seed_travel_items,
    )
    from kortravelmap.providers.travel_content import place_bundles

    session = travel_runtime
    cid = await session.scalar(
        text(
            "SELECT collection_id::text FROM feature.curation_collections "
            "WHERE collection_key='visiting-breweries'"
        )
    )
    assert cid

    async def refresh(*roads: str, beverage: str = "탁주") -> None:
        ids = set()
        for road in roads:
            row = SimpleNamespace(
                raw={
                    "상호명": "양조장",
                    "주소": road,
                    "홈페이지": "",
                    "주종": beverage,
                    "양조장상시방문가능여부": "Y",
                    "양조장예약방문가능여부": "N",
                    "양조장선정유효기간년도": "2026",
                }
            )
            batch = await place_bundles(
                "datagokr_visiting_breweries", [row], fetched_at=datetime.now(UTC)
            )
            await load_bundles(session, batch)
            await seed_travel_items(session, batch)
            ids.add(batch[0].source_record.source_entity_id)
        await reconcile_brewery_memberships(session, ids)

    empty = await _snapshot(session, cid)
    assert empty.item_count == 0
    await refresh("이전 주소", "운영자 주소")
    first = await _snapshot(session, cid)
    assert first.item_count == 2
    assert first.row_revision > empty.row_revision
    await refresh("이전 주소", "운영자 주소")
    assert await _snapshot(session, cid) == first
    await session.execute(
        text("""UPDATE feature.curation_items SET operator_updated_at=now(),
        item_title='운영자 제목', row_revision=row_revision+1
        WHERE collection_id=CAST(:cid AS uuid) AND address_hint='운영자 주소'"""),
        {"cid": cid},
    )
    edited = await _snapshot(session, cid)
    assert edited.row_revision > first.row_revision
    [protected] = [item for item in edited.items if item.item_title == "운영자 제목"]
    previous = edited
    for current in ["수정 주소", "이전 주소"]:
        await refresh(current)
        page = await _snapshot(session, cid)
        assert page.row_revision > previous.row_revision
        assert page.item_set_hash != previous.item_set_hash
        assert protected in page.items
        previous = page
        await refresh(current)
        assert await _snapshot(session, cid) == page
        await refresh()
        assert await _snapshot(session, cid) == page
        assert page.item_count == 2
        states = (
            await session.execute(
                text("""SELECT address_hint,source_present
            FROM feature.curation_items WHERE collection_id=CAST(:cid AS uuid)"""),
                {"cid": cid},
            )
        ).all()
        assert dict(states) == {
            "운영자 주소": True,
            "이전 주소": current == "이전 주소",
            "수정 주소": current == "수정 주소",
        }

    [original] = [item for item in previous.items if item != protected]
    await refresh("이전 주소", beverage="약주")
    changed = await _snapshot(session, cid)
    assert protected in changed.items
    [updated] = [item for item in changed.items if item != protected]
    assert updated.curation_item_id == original.curation_item_id
    assert updated.source_record_key != original.source_record_key
    assert updated.row_revision > original.row_revision
    assert changed.row_revision > previous.row_revision
    assert changed.item_set_hash != previous.item_set_hash
    await refresh("이전 주소", beverage="약주")
    assert await _snapshot(session, cid) == changed

    # 원본이 바뀌어 기존 키가 공개 조건에서 빠져도 수동 편집한 행은 덮어쓰지 않는다.
    operator_row = text("""
        SELECT to_jsonb(i) FROM feature.curation_items i
        WHERE curation_item_id=CAST(:item AS uuid)
    """)
    params = {"item": protected.curation_item_id}
    before = await session.scalar(operator_row, params)
    assert before is not None
    assert before["operator_updated_at"] is not None
    await refresh("이전 주소", "운영자 주소", beverage="약주")
    after = await _snapshot(session, cid)
    assert after.item_count == 1
    assert after.item_set_hash != changed.item_set_hash
    assert after.row_revision > changed.row_revision
    assert await session.scalar(operator_row, params) == dict(
        before, row_revision=before["row_revision"] + 1
    )
    await refresh("이전 주소", "운영자 주소", beverage="약주")
    assert await _snapshot(session, cid) == after
    await refresh("운영자 주소")
    restored = await _snapshot(session, cid)
    assert restored.row_revision > after.row_revision
    assert restored.item_count == 1  # 일반 항목은 명단에서 빠지고 편집 항목만 복귀
    assert restored.items[0].curation_item_id == protected.curation_item_id
    assert await session.scalar(operator_row, params) == dict(
        before, row_revision=before["row_revision"] + 2
    )


async def test_highway_facility_viewport_filters(migrated_session: AsyncSession) -> None:

    from kortravelmap.infra.admin_feature_repo import (
        admin_features_in_bbox,
        cluster_admin_features_in_bbox,
    )
    from kortravelmap.infra.feature_repo import load_bundles
    from tests.integration._historical_places import historical_place

    await load_bundles(migrated_session, [historical_place(2), historical_place(3)])
    await migrated_session.execute(
        text("UPDATE feature.features SET sido_code='44' WHERE kind='place'")
    )
    for facility, marker in [("rest_area", "highway-rest-area"), ("service_area", "fast-food")]:
        [row] = await admin_features_in_bbox(
            migrated_session,
            min_lon=126,
            max_lon=127,
            min_lat=36,
            max_lat=37,
            travel_place=facility,
        )
        assert row["facility_type"] == facility
        assert row["marker_icon"] == marker
        [cluster] = await cluster_admin_features_in_bbox(
            migrated_session,
            min_lon=126,
            max_lon=127,
            min_lat=36,
            max_lat=37,
            travel_place=facility,
            cluster_unit="sido",
        )
        assert cluster["feature_count"] == 1
        assert cluster["singleton"]["marker_icon"] == marker
