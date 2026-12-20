from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def test_travel_catalog(migrated_session: AsyncSession) -> None:
    rows = (
        await migrated_session.execute(
            text("""SELECT collection_key FROM feature.curation_collections
        WHERE collection_key IN ('forest-top-100','visiting-breweries')
        AND status='published' AND visibility='public'""")
        )
    ).all()
    assert len(rows) == 2


async def test_representative_course_membership(migrated_session: AsyncSession) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from krmount import Point, Track

    from kortravelmap.infra.curation_repo import get_curation_service_collection_snapshot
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
    await load_bundles(migrated_session, courses)
    await seed_travel_items(migrated_session, courses)
    cid = await migrated_session.scalar(
        text(
            "SELECT collection_id::text FROM feature.curation_collections "
            "WHERE collection_key='forest-top-100'"
        )
    )
    assert cid
    page = await get_curation_service_collection_snapshot(migrated_session, collection_id=cid)
    assert page
    assert page.item_count == 1
    [item] = page.items
    assert item.feature_kind == "route"
    assert item.item_title == "가리산"
    changed = mountain_route(
        "15098177",
        replace(tracks[0], name="새 코스명"),
        fetched_at=datetime.now(UTC) + timedelta(seconds=1),
    )
    await load_bundles(migrated_session, [changed])
    await seed_travel_items(migrated_session, [changed])
    page = await get_curation_service_collection_snapshot(migrated_session, collection_id=cid)
    assert page
    assert page.items[0].source_record_key == changed.source_record.source_record_key
    await migrated_session.execute(
        text(
            "UPDATE feature.curation_items SET status='rejected' "
            "WHERE collection_id=CAST(:cid AS uuid)"
        ),
        {"cid": cid},
    )
    await seed_travel_items(migrated_session, courses[::-1])
    page = await get_curation_service_collection_snapshot(migrated_session, collection_id=cid)
    assert page
    assert page.item_count == 0


async def test_brewery_address_correction(migrated_session: AsyncSession) -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from kortravelmap.infra.curation_repo import get_curation_service_collection_snapshot
    from kortravelmap.infra.feature_repo import load_bundles
    from kortravelmap.infra.travel_collections import (
        reconcile_brewery_memberships,
        seed_travel_items,
    )
    from kortravelmap.providers.travel_content import place_bundles

    session = migrated_session
    cid = await session.scalar(
        text(
            "SELECT collection_id::text FROM feature.curation_collections "
            "WHERE collection_key='visiting-breweries'"
        )
    )
    assert cid

    async def refresh(*roads: str) -> None:
        ids = set()
        for road in roads:
            row = SimpleNamespace(
                raw={
                    "상호명": "양조장",
                    "주소": road,
                    "홈페이지": "",
                    "주종": "탁주",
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

    await refresh("이전 주소", "운영자 주소")
    await session.execute(
        text("""UPDATE feature.curation_items SET operator_updated_at=now()
        WHERE collection_id=CAST(:cid AS uuid) AND address_hint='운영자 주소'"""),
        {"cid": cid},
    )
    for current in ["수정 주소", "수정 주소", "이전 주소"]:
        await refresh(current)
        await refresh()
        page = await get_curation_service_collection_snapshot(session, collection_id=cid)
        assert page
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


async def test_highway_facility_viewport_filters(migrated_session: AsyncSession) -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from kortravelmap.infra.admin_feature_repo import (
        admin_features_in_bbox,
        cluster_admin_features_in_bbox,
    )
    from kortravelmap.infra.feature_repo import load_bundles
    from kortravelmap.providers.krex import rest_areas_to_bundles
    from kortravelmap.providers.travel_content import place_bundles

    now = datetime.now(UTC)
    service = SimpleNamespace(
        name="서산휴게소",
        route_name="서해안고속도로",
        direction="목포",
        lat=36.78,
        lon=126.65,
        phone_number=None,
    )
    shelter = dict(
        name="쉼터", provider_id="1", facility_type="rest_area", latitude=36.79, longitude=126.66
    )
    await load_bundles(migrated_session, await rest_areas_to_bundles([service], fetched_at=now))
    await load_bundles(
        migrated_session, await place_bundles("transport_shelters", [shelter], fetched_at=now)
    )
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
