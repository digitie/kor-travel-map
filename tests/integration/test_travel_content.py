from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Literal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from kortravelmap.infra.curation_repo import (
    _GET_SERVICE_CURATION_ITEM_SNAPSHOT_SQL,
    CurationServiceCollectionSnapshot,
    get_curation_service_collection_snapshot,
    get_curation_service_item_snapshot,
    patch_curation_item_command,
)
from tests.integration.conftest import as_api_runtime, as_dagster_runtime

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
    assert updated.row_revision > item.row_revision
    assert page.row_revision > first.row_revision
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


@pytest.fixture
async def travel_admin(migrated_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """수집과 관리자 명령을 각자의 서비스 LOGIN으로 한 transaction에서 섞고 모두 롤백한다."""
    async with migrated_engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="SERIALIZABLE")
        async with AsyncSession(connection, expire_on_commit=False) as session:
            yield session
            await session.rollback()


_OPERATOR = "admin:travel-test"


class _Breweries:
    """실제 변환·적재·명단 갱신과 실제 관리자 명령만 쓴다. 표를 직접 고치지 않는다."""

    def __init__(self, session: AsyncSession, collection_id: str) -> None:
        self.session = session
        self.collection_id = collection_id

    @classmethod
    async def open(cls, session: AsyncSession) -> "_Breweries":
        collection_id = await session.scalar(
            text(
                "SELECT collection_id::text FROM feature.curation_collections "
                "WHERE collection_key='visiting-breweries'"
            )
        )
        assert collection_id
        return cls(session, collection_id)

    async def refresh(
        self, *roads: str, beverage: str = "탁주", seed: bool = True, **guard: Any
    ) -> None:
        from kortravelmap.infra.feature_repo import load_bundles, lock_feature_curation_write
        from kortravelmap.infra.travel_collections import (
            reconcile_brewery_memberships,
            seed_travel_items,
        )
        from kortravelmap.providers.travel_content import place_bundles

        rows = [
            SimpleNamespace(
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
            for road in roads
        ]
        bundles = await place_bundles(
            "datagokr_visiting_breweries", rows, fetched_at=datetime.now(UTC)
        )
        async with as_dagster_runtime(self.session) as runtime:
            await lock_feature_curation_write(runtime)
            await load_bundles(runtime, bundles)
            if seed:
                await seed_travel_items(runtime, bundles)
                await reconcile_brewery_memberships(
                    runtime, {b.source_record.source_entity_id for b in bundles}, **guard
                )

    async def snapshot(self) -> CurationServiceCollectionSnapshot:
        return await _snapshot(self.session, self.collection_id)

    async def row(self, road: str) -> dict[str, Any]:
        row = await self.session.scalar(
            text(
                "SELECT to_jsonb(i) FROM feature.curation_items i "
                "WHERE collection_id=CAST(:cid AS uuid) AND address_hint=:road"
            ),
            {"cid": self.collection_id, "road": road},
        )
        assert row is not None, road
        return dict(row)

    async def patch(self, road: str, **updates: Any) -> dict[str, Any]:
        """관리자 화면이 부르는 명령 그대로다."""
        item = await self.row(road)
        command_id = await self.session.scalar(
            text("""
                INSERT INTO ops.domain_commands
                    (actor, operation, idempotency_key, request_fingerprint)
                VALUES (:actor, 'admin.curation-item.patch', x_extension.gen_random_uuid(), :digest)
                RETURNING command_id
            """),
            {"actor": _OPERATOR, "digest": uuid4().hex * 2},
        )
        assert command_id is not None
        async with as_api_runtime(self.session) as runtime:
            await patch_curation_item_command(
                runtime,
                collection_id=self.collection_id,
                curation_item_id=item["curation_item_id"],
                updates=updates,
                expected_revision=item["row_revision"],
                command_id=command_id,
                principal=_OPERATOR,
            )
        return await self.row(road)


_OPERATOR_FIELDS = (
    "feature_id",
    "status",
    "curation_relation",
    "reuse_policy",
    "item_title",
    "item_summary",
    "place_name",
    "accepted_link_decision_id",
    "operator_updated_at",
    "operator_updated_by",
)


@pytest.mark.parametrize("edit", ["none", "title", "reuse", "relink", "merge"])
async def test_edited_brewery_follows_its_source(
    travel_admin: AsyncSession, edit: Literal["none", "title", "reuse", "relink", "merge"]
) -> None:
    """운영자가 손댄 항목도 원천의 한 칸이 바뀌었다고 공개 명단에서 빠지지 않는다.

    고친 값과 연결 결정은 그대로고 원천 기록 키만 따라간다.
    """
    from kortravelmap.infra.merge_repo import apply_feature_merge
    from tests.integration._historical_places import historical_place

    world = await _Breweries.open(travel_admin)
    await world.refresh("주소 1", "주소 2")
    original = await world.row("주소 1")
    seeded = await world.snapshot()
    assert seeded.item_count == 2
    if edit == "title":
        await world.patch("주소 1", item_title="운영자 제목")
    elif edit == "reuse":
        await world.patch("주소 1", reuse_policy="blocked")
    elif edit == "relink":
        await world.patch("주소 1", feature_id=None)
        unlinked = await world.snapshot()
        assert (unlinked.item_count, unlinked.row_revision > seeded.row_revision) == (1, True)
        await world.patch("주소 1", feature_id=original["feature_id"])
    elif edit == "merge":
        from kortravelmap.infra.feature_repo import load_bundles

        master = historical_place(2)
        await load_bundles(travel_admin, [master])
        master_id = await travel_admin.scalar(
            text("SELECT feature_id::text FROM feature.features WHERE name=:name"),
            {"name": master.feature.name},
        )
        assert master_id
        async with as_api_runtime(travel_admin) as runtime:
            await apply_feature_merge(
                runtime, master_id=master_id, loser_id=original["feature_id"], merged_by=_OPERATOR
            )
    edited = await world.row("주소 1")
    before = await world.snapshot()
    assert before.item_count == 2
    assert (before.row_revision > seeded.row_revision) is (edit != "none")
    resolver = await travel_admin.scalar(
        text(
            "SELECT resolver_version FROM feature.curation_link_decisions "
            "WHERE decision_id=CAST(:id AS uuid)"
        ),
        {"id": edited["accepted_link_decision_id"]},
    )
    assert resolver == {"relink": "manual-admin-v1", "merge": "feature-merge-v1"}.get(
        edit, "official-travel-v1"
    )
    assert (edited["operator_updated_at"] is not None) is (edit == "reuse")

    await world.refresh("주소 1", "주소 2", beverage="약주")
    after = await world.snapshot()
    followed = await world.row("주소 1")
    assert after.item_count == 2
    assert after.row_revision > before.row_revision
    assert followed["source_record_key"] != edited["source_record_key"]
    assert {k: followed[k] for k in _OPERATOR_FIELDS} == {k: edited[k] for k in _OPERATOR_FIELDS}
    await world.refresh("주소 1", "주소 2", beverage="약주")
    assert await world.snapshot() == after
    # 이전 기록으로 돌아가도 같다.
    await world.refresh("주소 1", "주소 2")
    restored = await world.snapshot()
    assert (restored.item_count, restored.row_revision > after.row_revision) == (2, True)


async def test_rejected_brewery_is_left_alone(travel_admin: AsyncSession) -> None:
    world = await _Breweries.open(travel_admin)
    await world.refresh("주소 1", "주소 2")
    rejected = await world.patch("주소 1", status="rejected")
    await world.refresh("주소 1", "주소 2", beverage="약주")
    assert await world.row("주소 1") == rejected
    hidden = await world.snapshot()
    assert hidden.item_count == 1
    # 다시 넣으면 다음 적재가 멈춰 있던 원천 기록을 따라잡는다.
    await world.patch("주소 1", status="included")
    await world.refresh("주소 1", "주소 2", beverage="약주")
    back = await world.snapshot()
    assert (back.item_count, back.row_revision > hidden.row_revision) == (2, True)


@pytest.mark.parametrize("relink", [False, True])
async def test_hidden_without_follow_still_raises_the_revision(
    travel_admin: AsyncSession, relink: bool
) -> None:
    """원천의 현재 기록만 바뀌어 항목이 숨거나 돌아오면 누가 연결했든 공개 버전이 오른다."""
    world = await _Breweries.open(travel_admin)
    await world.refresh("주소 1")
    if relink:
        feature_id = (await world.row("주소 1"))["feature_id"]
        await world.patch("주소 1", feature_id=None)
        await world.patch("주소 1", feature_id=feature_id)
    shown = await world.snapshot()
    await world.refresh("주소 1", beverage="약주", seed=False)
    hidden = await world.snapshot()
    assert (shown.item_count, hidden.item_count) == (1, 0)
    assert hidden.row_revision > shown.row_revision
    await world.refresh("주소 1", seed=False)
    back = await world.snapshot()
    assert (back.item_count, back.row_revision > hidden.row_revision) == (1, True)


async def test_brewery_address_correction(travel_admin: AsyncSession) -> None:
    """양조장 원천에는 번호가 없어 이름과 주소가 정체다. 주소가 바뀌면 새 항목이 된다.

    제목은 제공자 소유 필드라 제목만 고친 항목은 옛 주소와 함께 숨고, 새 주소에는 원천 이름의
    항목이 생긴다. 옛 주소가 돌아오면 고친 제목으로 다시 보인다. 상태·관계·재사용 정책을 고친
    항목은 운영자 소유라 명단에서 빠져도 숨기지 않는다.
    """
    world = await _Breweries.open(travel_admin)
    await world.refresh("주소 1", "주소 2")
    await world.patch("주소 1", item_title="운영자 제목")
    await world.patch("주소 2", reuse_policy="blocked")
    edited = await world.snapshot()
    assert sorted(item.item_title or "" for item in edited.items) == ["양조장", "운영자 제목"]

    await world.refresh("새 주소")
    corrected = await world.snapshot()
    assert corrected.row_revision > edited.row_revision
    assert [item.item_title for item in corrected.items] == ["양조장", "양조장"]
    assert not (await world.row("주소 1"))["source_present"]
    assert (await world.row("주소 1"))["item_title"] == "운영자 제목"
    assert (await world.row("주소 2"))["source_present"]
    await world.refresh("새 주소")
    assert await world.snapshot() == corrected
    await world.refresh()
    assert await world.snapshot() == corrected

    await world.refresh("주소 1")
    restored = await world.snapshot()
    assert restored.row_revision > corrected.row_revision
    assert sorted(item.item_title or "" for item in restored.items) == ["양조장", "운영자 제목"]
    assert not (await world.row("새 주소"))["source_present"]


async def test_short_brewery_list_hides_nothing(travel_admin: AsyncSession) -> None:
    """형식은 맞지만 잘린 명단이면 숨기지 않고 멈춘다. 확인한 실행만 넘긴다."""
    from kortravelmap.core.snapshot_shrink import SnapshotShrinkRefused

    world = await _Breweries.open(travel_admin)
    roads = [f"주소 {number}" for number in range(25)]
    await world.refresh(*roads)
    full = await world.snapshot()
    assert full.item_count == 25
    savepoint = await travel_admin.begin_nested()
    with pytest.raises(SnapshotShrinkRefused) as refused:
        await world.refresh(roads[0])
    assert (refused.value.previous, refused.value.current) == (25, 1)
    assert "이번 명단 1곳, 숨길 항목 24건" in str(refused.value)
    await savepoint.rollback()
    assert await world.snapshot() == full
    # 수가 그대로여도 주소 표기가 많이 바뀌면 숨길 항목이 늘어 같은 판정을 받는다.
    savepoint = await travel_admin.begin_nested()
    with pytest.raises(SnapshotShrinkRefused, match="이번 명단 25곳, 숨길 항목 7건"):
        await world.refresh(*(f"새 {road}" for road in roads[:7]), *roads[7:])
    await savepoint.rollback()
    assert await world.snapshot() == full
    # 20%까지는 자연스러운 변동이다.
    await world.refresh(*roads[:20])
    assert (await world.snapshot()).item_count == 20
    await world.refresh(roads[0], shrink_guard=None)
    assert (await world.snapshot()).item_count == 1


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
