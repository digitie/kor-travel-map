"""장소 보조 자료 표(``feature.place_supplements``) 갱신·읽기 통합 시험.

DB는 세션 내내 공유되므로 이름은 이 파일 고유("보조검…")로 짓는다. 값은 모두 지어낸 것이다.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from sqlalchemy import text

from kortravelmap.core.place_supplement import SupplementItem
from kortravelmap.core.place_supplement_catalog import HERITAGE_IDENTITY
from kortravelmap.core.snapshot_shrink import SnapshotShrinkGuard, SnapshotShrinkRefused
from kortravelmap.infra import merge_repo
from kortravelmap.infra.place_supplement_repo import (
    BOUNDARIES_PER_PLACE,
    SUPPLEMENTS_PER_DATASET,
    list_place_boundaries,
    list_place_supplements,
    list_supplement_rows,
    place_supplement_digest,
    purge_place_supplements,
    read_supplement_payloads,
    refresh_place_supplements,
    supplement_dataset_counts,
)
from tests.integration._subtype_seed import seed_feature_subtype

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_BOUNDARIES = "krheritage_boundaries"
_STORES = "datagokr_good_price_stores"
_NATURAL_KEY = "13-0099990000000-11"
_TODAY = date(2027, 1, 2)


def _uuid(label: str) -> str:
    raw = bytearray(uuid5(NAMESPACE_URL, f"place-supplement:{label}").bytes)
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


async def _place(
    session: AsyncSession,
    label: str,
    name: str,
    road: str,
    *,
    publication_state: str = "published",
    category: str = "02000000",
) -> str:
    feature_id = _uuid(label)
    await session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, coord, address,
                lifecycle_state, publication_state, quality_state
            ) VALUES (
                CAST(:feature_id AS uuid), 'place', :name, :category,
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(127.0, 37.5), 4326),
                CAST(:address AS jsonb), 'active', :publication_state, 'valid'
            )
            """
        ),
        {
            "feature_id": feature_id,
            "name": name,
            "address": json.dumps({"road": road}, ensure_ascii=False),
            "publication_state": publication_state,
            "category": category,
        },
    )
    await seed_feature_subtype(session, feature_id=feature_id, kind="place")
    return feature_id


async def _link_heritage(session: AsyncSession, feature_id: str) -> None:
    params = {
        "provider": HERITAGE_IDENTITY[0],
        "dataset_key": HERITAGE_IDENTITY[1][0],
        "entity": "place-supplement-heritage",
        "entity_id": _NATURAL_KEY,
        "feature_id": feature_id,
    }
    await session.execute(
        text(
            "INSERT INTO provider_sync.source_entities (source_entity_key, provider_dataset_id, "
            "source_entity_type, source_entity_id, first_seen_at, last_seen_at) "
            "SELECT :entity, provider_dataset_id, 'heritage', :entity_id, now(), now() "
            "FROM provider_sync.provider_datasets "
            "WHERE provider = :provider AND dataset_key = :dataset_key"
        ),
        params,
    )
    await session.execute(
        text(
            "INSERT INTO provider_sync.source_links "
            "(feature_id, source_entity_key, source_role, match_method, confidence) "
            "VALUES (CAST(:feature_id AS uuid), :entity, 'primary', 'natural_key', 100)"
        ),
        params,
    )


def _store(key: str, name: str, address: str, **values: Any) -> SupplementItem:
    return SupplementItem(
        source_key=key,
        title=name,
        payload={"business_type": "한식"},
        names=(name,),
        addresses=(address,),
        sido="서울특별시",
        sigungu="노원구",
        **values,
    )


async def test_refresh_attaches_by_address_and_keeps_the_unattached_rows(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    road = "서울특별시 노원구 보조검로 13"
    place = await _place(session, "store", "보조검 식당", road)
    await _place(session, "hidden", "보조검 숨김", road, publication_state="draft")
    items = [
        _store("s1", "보조검식당", f"{road} 1층"),
        _store("s2", "보조검 식당", "서울특별시 노원구 보조검로 15"),
        _store("s3", "보조검 숨김", road),
        replace(_store("s4", "보조검식당", road, is_ready=False), payload={}),
    ]
    result = await refresh_place_supplements(session, _STORES, items, shrink_guard=None)
    assert result.counts["attached"] == 2
    assert result.counts["unattached_address_mismatch"] == 1
    assert result.counts["unattached_no_same_name"] == 1

    rows = await list_place_supplements(session, place, today=_TODAY)
    assert [row.source_key for row in rows] == ["s1"]
    assert place_supplement_digest(rows) is not None
    assert await list_place_supplements(session, place, today=_TODAY, hidden=[_STORES]) == []
    assert set(await read_supplement_payloads(session, _STORES)) == {"s1", "s2", "s3"}

    counts = (await supplement_dataset_counts(session))[_STORES]
    assert (counts.attached, counts.unattached, counts.not_ready) == (2, 2, 1)
    unattached = await list_supplement_rows(session, _STORES, state="unattached")
    assert [(row.source_key, row.reason) for row in unattached] == [
        ("s2", "address_mismatch"),
        ("s3", "no_same_name"),
    ]
    page = await list_supplement_rows(session, _STORES, after="s2", limit=1)
    assert [row.source_key for row in page] == ["s3"]


async def test_boundaries_follow_the_heritage_number_and_become_lon_lat(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    place = await _place(session, "heritage", "보조검 궁", "서울특별시 종로구 보조검길 1")
    await _link_heritage(session, place)
    ring = [
        [953000.0, 1952000.0],
        [953100.0, 1952000.0],
        [953100.0, 1952100.0],
        [953000.0, 1952000.0],
    ]
    item = SupplementItem(
        source_key="13009999000000011:국가지정유산",
        title="보조검 궁",
        payload={"zone": "국가지정유산"},
        source_id="13009999000000011",
        geometry={"type": "MultiPolygon", "coordinates": [[ring]]},
    )
    missing = SupplementItem(
        source_key="13009998000000011:국가지정유산",
        title="보조검 궁",
        payload={"zone": "국가지정유산"},
        source_id="13009998000000011",
    )
    result = await refresh_place_supplements(
        session, _BOUNDARIES, [item, missing], shrink_guard=None
    )
    assert result.counts["attached"] == 1
    # 이름이 같아도 번호가 다르면 붙이지 않는다.
    assert result.counts["unattached_source_id_not_found"] == 1
    (boundary,), truncated = await list_place_boundaries(session, place)
    assert (truncated, boundary.is_simplified) == (False, False)
    assert boundary.geometry["type"] == "MultiPolygon"
    lon, lat = boundary.geometry["coordinates"][0][0][0]
    assert 126.9 < lon < 127.1
    assert 37.4 < lat < 37.7


async def test_sharp_drop_keeps_the_table_and_merge_moves_the_link(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    road = "서울특별시 노원구 보조검로 21"
    loser = await _place(session, "loser", "보조검 병합", road)
    master = await _place(session, "master", "보조검 병합", road)
    items = [_store(f"m{index}", "보조검 병합", road) for index in range(4)]
    await refresh_place_supplements(session, _STORES, items, shrink_guard=None)
    with pytest.raises(SnapshotShrinkRefused):
        await refresh_place_supplements(
            session, _STORES, items[:1], shrink_guard=SnapshotShrinkGuard(baseline_min=2)
        )
    assert len(await list_place_supplements(session, loser, today=_TODAY)) == 4

    await session.execute(
        text(merge_repo._MOVE_SUPPLEMENTS_SQL), {"master": master, "loser": loser}
    )
    assert await list_place_supplements(session, loser, today=_TODAY) == []
    assert len(await list_place_supplements(session, master, today=_TODAY)) == 4
    (row, *_) = await list_supplement_rows(session, _STORES, state="attached")
    assert row.feature_ids == (master,)
    assert await purge_place_supplements(session, _STORES) == 4


async def test_big_boundaries_are_simplified_and_long_lists_are_cut(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    place = await _place(session, "wide", "보조검 성", "서울특별시 종로구 보조검길 2")
    await _link_heritage(session, place)
    steps = 3_000
    top = [[953000.0 + step, 1953000.0 + 0.1 * (step % 2)] for step in range(steps)]
    ring = [[953000.0, 1952000.0], *top, [953000.0 + steps, 1952000.0], [953000.0, 1952000.0]]
    items = [
        SupplementItem(
            source_key=f"13009999000000011:구역 {index:02d}",
            title="보조검 성",
            payload={"zone": f"구역 {index:02d}"},
            source_id="13009999000000011",
            geometry={"type": "MultiPolygon", "coordinates": [[ring]]},
        )
        for index in range(BOUNDARIES_PER_PLACE + 1)
    ]
    await refresh_place_supplements(session, _BOUNDARIES, items, shrink_guard=None)
    boundaries, truncated = await list_place_boundaries(session, place)
    assert truncated
    assert len(boundaries) == BOUNDARIES_PER_PLACE
    assert boundaries[0].is_simplified
    assert len(boundaries[0].geometry["coordinates"][0][0]) < 100


async def test_supplements_are_capped_and_past_forecasts_are_hidden(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    road = "서울특별시 노원구 보조검로 31"
    place = await _place(session, "capped", "보조검 많은집", road, category="01000000")
    many = [
        _store(f"c{index:03d}", "보조검 많은집", road)
        for index in range(SUPPLEMENTS_PER_DATASET + 1)
    ]
    await refresh_place_supplements(session, _STORES, many, shrink_guard=None)
    rows = await list_place_supplements(session, place, today=_TODAY)
    assert len(rows) == SUPPLEMENTS_PER_DATASET
    assert all(row.is_truncated for row in rows)

    days = [{"date": f"2027-01-0{day}", "rate": 10.0} for day in (1, 2, 3)]
    forecast = replace(
        _store("f1", "보조검 많은집", road), payload={"forecast": days}, addresses=()
    )
    await refresh_place_supplements(
        session, "visitkorea_concentration", [forecast], shrink_guard=None
    )
    stores = [_STORES]
    (row,) = await list_place_supplements(session, place, today=_TODAY, hidden=stores)
    assert [day["date"] for day in row.payload["forecast"]] == ["2027-01-02", "2027-01-03"]
    late = date(2027, 2, 1)
    assert await list_place_supplements(session, place, today=late, hidden=stores) == []


async def test_partial_refresh_replaces_only_what_it_got(migrated_session: AsyncSession) -> None:
    session = migrated_session
    road = "서울특별시 노원구 보조검로 41"
    place = await _place(session, "partial", "보조검 부분", road)
    items = [_store(key, "보조검 부분", road) for key in ("p1", "p2", "p3")]
    await refresh_place_supplements(session, _STORES, items, shrink_guard=None)
    changed = replace(items[0], payload={"business_type": "양식"})
    # 덜 받은 목록은 급감으로 보지 않고, 받지 못한 행을 지우지 않는다.
    guard = SnapshotShrinkGuard(baseline_min=2)
    result = await refresh_place_supplements(
        session, _STORES, [changed], complete=False, shrink_guard=guard
    )
    assert (result.deleted, result.inserted) == (1, 1)
    rows = await list_place_supplements(session, place, today=_TODAY)
    assert {row.source_key: row.payload["business_type"] for row in rows} == {
        "p1": "양식",
        "p2": "한식",
        "p3": "한식",
    }
