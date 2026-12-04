"""보조 원천 방문 안내 공개 읽기(ADR-133 결정 3, ``T-SECONDARY-VISITOR-INFO``) — 실제 PG.

해수욕장 쌍(해양수산부 ↔ TourAPI)을 병합한 master에서 대표가 아닌 원천의 ``visitor_info``가
``infra.secondary_visitor_repo``로 읽히는지, 대표·철회·비활성 dataset·끊긴 연결은 빠지는지, 보조
관측이 바뀌면 digest(ETag)가 바뀌는지 본다. 어느 원천이 대표인지는 규칙(ADR-125·133)이 정하므로
시험은 대표를 DB에서 읽어 "다른 쪽"을 기대한다.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from kortravelmap.infra.feature_repo import load_bundles
from kortravelmap.infra.secondary_visitor_repo import read_secondary_visitor_info
from kortravelmap.providers.khoa import DATASET_KEY_BEACHES
from kortravelmap.providers.visitkorea_attractions import DATASET_KEY_VISITKOREA_ATTRACTIONS
from tests.integration.test_mof_beach_representative_source import (
    _entity,
    _khoa,
    _merge,
    _tour,
    _uuid,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration


async def _merged_beach(session: AsyncSession) -> tuple[str, str, str]:
    """병합 master와 (대표 entity, 보조 entity)."""
    tour = await _tour()
    await load_bundles(session, [tour])
    khoa = await _khoa()
    await load_bundles(session, [khoa])
    master, loser = await _uuid(session, tour), await _uuid(session, khoa)
    await _merge(session, master=master, loser=loser)
    tour_entity = await _entity(session, DATASET_KEY_VISITKOREA_ATTRACTIONS)
    khoa_entity = await _entity(session, DATASET_KEY_BEACHES)
    # 보조 관측은 병합 뒤 그 원천의 다음 관측(fan-out)이나 재투영의 밀려남으로 생긴다 — 둘 다
    # 한 번씩 다시 적재해 양쪽 관측이 master에 닿게 한다.
    await load_bundles(session, [await _khoa(beach_width_m=75.0)])
    representative = str(
        await session.scalar(
            text(
                "SELECT source_entity_key FROM feature.feature_primary_sources "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": master},
        )
    )
    secondary = tour_entity if representative == khoa_entity else khoa_entity
    return master, representative, secondary


async def test_non_representative_visitor_info_is_read_and_filtered(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    master, representative, secondary = await _merged_beach(session)
    has_secondary = await session.scalar(
        text(
            "SELECT count(*) FROM feature.feature_secondary_source_fields "
            "WHERE feature_id = CAST(:id AS uuid) AND source_entity_key = :key "
            "AND field_values -> 'place.facility_info' ? 'visitor_info'"
        ),
        {"id": master, "key": secondary},
    )
    assert has_secondary == 1

    read = await read_secondary_visitor_info(session, master)
    assert [item.source_entity_key for item in read.items] == [secondary]
    assert representative not in {item.source_entity_key for item in read.items}
    assert read.items[0].visitor_info.attribution
    assert read.digest is not None

    # 보조 관측이 바뀌면 digest(ETag)도 바뀐다.
    async with session.begin_nested():
        await session.execute(
            text(
                "UPDATE feature.feature_secondary_source_fields "
                "SET updated_at = updated_at + interval '1 second' "
                "WHERE feature_id = CAST(:id AS uuid) AND source_entity_key = :key"
            ),
            {"id": master, "key": secondary},
        )
    changed = await read_secondary_visitor_info(session, master)
    assert changed.digest is not None
    assert changed.digest != read.digest

    # 철회된 원천은 싣지 않는다.
    nested = await session.begin_nested()
    await session.execute(
        text(
            "UPDATE provider_sync.source_entities "
            "SET withdrawn_at = now(), withdrawal_reason = 'provider_tombstone' "
            "WHERE source_entity_key = :key"
        ),
        {"key": secondary},
    )
    withdrawn = await read_secondary_visitor_info(session, master)
    assert withdrawn.items == ()
    assert withdrawn.digest is None
    await nested.rollback()

    # dataset이 비활성이면 싣지 않는다.
    nested = await session.begin_nested()
    await session.execute(
        text(
            "UPDATE provider_sync.provider_datasets SET is_active = false "
            "WHERE provider_dataset_id = (SELECT provider_dataset_id "
            "FROM provider_sync.source_entities WHERE source_entity_key = :key)"
        ),
        {"key": secondary},
    )
    inactive = await read_secondary_visitor_info(session, master)
    assert inactive.items == ()
    await nested.rollback()

    # 연결이 primary가 아니면(끊김·역할 변경) 싣지 않는다.
    nested = await session.begin_nested()
    await session.execute(
        text(
            "UPDATE provider_sync.source_links SET source_role = 'enrichment' "
            "WHERE feature_id = CAST(:id AS uuid) AND source_entity_key = :key"
        ),
        {"id": master, "key": secondary},
    )
    unlinked = await read_secondary_visitor_info(session, master)
    assert unlinked.items == ()
    await nested.rollback()

    assert [item.source_entity_key for item in (await read_secondary_visitor_info(
        session, master
    )).items] == [secondary]


async def test_single_source_place_has_no_provider_supplement(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    khoa = await _khoa()
    await load_bundles(session, [khoa])
    read = await read_secondary_visitor_info(session, await _uuid(session, khoa))
    assert read.items == ()
    assert read.digest is None


async def test_same_dataset_as_representative_is_not_a_supplement(
    migrated_session: AsyncSession,
) -> None:
    """대표와 같은 dataset의 다른 행(같은 장소를 두 번 실은 행)은 거의 같은 소개라 싣지 않는다."""
    session = migrated_session
    first = await _khoa()
    second = await _khoa(name="경포2", latitude=37.8060, longitude=128.9080)
    await load_bundles(session, [first, second])
    master, loser = await _uuid(session, first), await _uuid(session, second)
    await _merge(session, master=master, loser=loser)
    # loser claim 적재가 fan-out으로 master에 보조 관측을 남긴다.
    await load_bundles(session, [await _khoa(name="경포2", latitude=37.8060, longitude=128.9080,
                                             beach_width_m=80.0)])
    stored = await session.scalar(
        text(
            "SELECT count(*) FROM feature.feature_secondary_source_fields "
            "WHERE feature_id = CAST(:id AS uuid)"
        ),
        {"id": master},
    )
    assert stored == 1
    read = await read_secondary_visitor_info(session, master)
    assert read.items == ()
    assert read.digest is None
