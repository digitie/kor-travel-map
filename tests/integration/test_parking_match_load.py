"""공영주차장을 두 번 적재해도 장소 번호가 그대로다 — 실제 DB의 읽기와 적재를 지난다. 자료는 가짜다."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.core.parking_match import StoredParking, match_parking_lots
from kortravelmap.infra.feature_repo import (
    load_bundles,
    resolve_active_provider_dataset_id,
    retire_features_by_source_entity_ids,
)
from kortravelmap.infra.source_replay_repo import read_current_source_records
from kortravelmap.providers.standard_data import (
    DATASET_KEY_PARKING_LOTS,
    parking_facts,
    parking_item_facts,
    parking_lots_to_bundles,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_PROVIDER = "data.go.kr-standard"
_FIRST = datetime(2027, 1, 15, 3, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _Lot:
    prkplce_no: str | None
    prkplce_nm: str | None
    instt_code: str | None
    latitude: float | None
    longitude: float | None = 127.1
    prkplce_se: str | None = "공영"
    rdnmadr: str | None = None
    lnmadr: str | None = "가상도 가상시 하늘동 1-1"
    prkcmprt: int | None = 10
    parkingchrge_info: str | None = "무료"
    phone_number: str | None = None
    oper_day: str | None = None
    weekday_oper_open_hhmm: str | None = None
    weekday_oper_colse_hhmm: str | None = None
    sat_oper_oper_open_hhmm: str | None = None
    sat_oper_close_hhmm: str | None = None
    holiday_oper_open_hhmm: str | None = None
    holiday_close_open_hhmm: str | None = None
    raw: Any = None


async def _load(session: AsyncSession, lots: list[_Lot], at: datetime) -> dict[str, int]:
    dataset_id = await resolve_active_provider_dataset_id(
        session, provider=_PROVIDER, dataset_key=DATASET_KEY_PARKING_LOTS
    )
    current = await read_current_source_records(
        session, provider_dataset_id=dataset_id, active_only=False
    )
    match = match_parking_lots(
        [StoredParking(row.source_entity_id, parking_facts(row.raw_data), True) for row in current],
        [parking_item_facts(lot) for lot in lots],
    )
    rows = [
        (lot, entity_id)
        for lot, entity_id in zip(lots, match.entity_ids, strict=True)
        if entity_id is not None
    ]
    await load_bundles(
        session,
        await parking_lots_to_bundles(
            [lot for lot, _ in rows], fetched_at=at, entity_ids=[entity_id for _, entity_id in rows]
        ),
    )
    return dict(match.counts)


async def _places(session: AsyncSession) -> dict[str, tuple[str, str]]:
    """식별값 → (장소 번호, 이름)."""
    rows = await session.execute(
        text(
            "SELECT entity.source_entity_id, feature.feature_id::text, feature.name"
            " FROM provider_sync.source_entities AS entity"
            " JOIN provider_sync.provider_datasets AS dataset USING (provider_dataset_id)"
            " JOIN provider_sync.source_links AS link USING (source_entity_key)"
            " JOIN feature.features AS feature ON feature.feature_id = link.feature_id"
            " WHERE dataset.dataset_key = :dataset"
        ),
        {"dataset": DATASET_KEY_PARKING_LOTS},
    )
    return {row[0]: (row[1], row[2]) for row in rows}


async def test_place_numbers_survive_clashes_and_renumbering(
    migrated_session: AsyncSession,
) -> None:
    ours = _Lot("1-1", "가람", "A", 37.50)
    other = _Lot("1-1", "나루", "B", 36.50, lnmadr="가상도 물빛시 바람동 2-2")
    # 옛 코드가 번호만으로 싣던 상태.
    await load_bundles(
        migrated_session, await parking_lots_to_bundles([ours], fetched_at=_FIRST)
    )
    before = await _places(migrated_session)
    assert set(before) == {"1-1"}

    counts = await _load(migrated_session, [other, ours], _FIRST + timedelta(days=30))
    first = await _places(migrated_session)
    assert first["1-1"] == before["1-1"]
    assert first["B::1-1::나루"][1] == "나루"
    assert counts["new"] == 1

    # 두 기관이 번호를 다시 매겼다. 번호로 맞추면 두 장소가 서로 덮인다.
    moved = [replace(other, prkplce_no="7"), replace(ours, prkplce_no="8", prkcmprt=99)]
    counts = await _load(migrated_session, moved, _FIRST + timedelta(days=60))
    assert await _places(migrated_session) == first
    assert (counts["matched_renumbered"], counts["new"]) == (2, 0)


async def test_a_hidden_place_is_not_created_again(migrated_session: AsyncSession) -> None:
    lot = _Lot("5-5", "다솜", "A", 37.40)
    await _load(migrated_session, [lot], _FIRST)
    dataset_id = await resolve_active_provider_dataset_id(
        migrated_session, provider=_PROVIDER, dataset_key=DATASET_KEY_PARKING_LOTS
    )
    await retire_features_by_source_entity_ids(
        migrated_session,
        provider=_PROVIDER,
        dataset_key=DATASET_KEY_PARKING_LOTS,
        source_entity_type="parking_lot",
        source_entity_ids={"A::5-5::다솜"},
    )
    assert not await read_current_source_records(migrated_session, provider_dataset_id=dataset_id)
    counts = await _load(migrated_session, [lot], _FIRST + timedelta(days=30))
    assert (counts["matched_same"], counts["new"]) == (1, 0)
    assert set(await _places(migrated_session)) == {"A::5-5::다솜"}
