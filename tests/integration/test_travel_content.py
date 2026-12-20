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
