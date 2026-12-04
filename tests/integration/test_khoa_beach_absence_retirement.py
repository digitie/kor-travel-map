"""해양수산부 해수욕장 부재 은퇴 — 실제 PG(T-MOF-BEACH-129 후속 2026-12-04).

prod에서 원천에서 빠진 해수욕장(구름포::충남::태안군 등)이 옛 이름으로 활성으로 남았다. khoa 적재가
이제 snapshot 전량으로 ``retire_features_absent_from_snapshot``을 부른다(asset은
``load_authoritative_feature_snapshot(retire_absent_from_snapshot=True)``). 은퇴는 기존 경로다:

- 원천에서 빠진 단독 해수욕장 Feature는 retired, 그 원천 entity는 철회(``withdrawn_at``)된다.
- TourAPI와 병합된 해수욕장은 다른 살아 있는 primary(TourAPI)가 있으므로 Feature가 남고 해양수산부
  원천만 철회된다(ADR-133).
- snapshot에 있는 해수욕장은 그대로다.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.infra.feature_repo import load_bundles, retire_features_absent_from_snapshot
from kortravelmap.providers.khoa import (
    BEACH_SOURCE_ENTITY_TYPE,
    DATASET_KEY_BEACHES,
    KHOA_PROVIDER_NAME,
)
from tests.integration.test_mof_beach_representative_source import (
    _khoa,
    _merge,
    _tour,
    _uuid,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration


async def _state(session: AsyncSession, feature_id: str) -> dict[str, Any]:
    row = (
        await session.execute(
            text(
                "SELECT f.lifecycle_state, "
                "  (SELECT bool_and(se.withdrawn_at IS NOT NULL) "
                "     FROM provider_sync.source_links sl "
                "     JOIN provider_sync.source_entities se USING (source_entity_key) "
                "     JOIN provider_sync.provider_datasets d USING (provider_dataset_id) "
                "    WHERE sl.feature_id = f.feature_id AND d.dataset_key = :dataset) "
                "  AS khoa_withdrawn "
                "FROM feature.features f WHERE f.feature_id = CAST(:id AS uuid)"
            ),
            {"id": feature_id, "dataset": DATASET_KEY_BEACHES},
        )
    ).mappings().one()
    return dict(row)


async def test_absent_beach_is_retired_and_merged_one_keeps_its_feature(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    kept = await _khoa(name="경포", latitude=37.8055, longitude=128.9077)
    dropped = await _khoa(name="구름포", sido_name="충남", gugun_name="태안군",
                          latitude=36.80, longitude=126.15)
    merged_beach = await _khoa(name="송지호", gugun_name="고성군",
                               latitude=38.33, longitude=128.52)
    tour = await _tour()
    await load_bundles(session, [kept, dropped, merged_beach, tour])
    master = await _uuid(session, tour)
    merged_loser = await _uuid(session, merged_beach)
    await _merge(session, master=master, loser=merged_loser)

    # 원천에서 구름포·송지호가 빠진 snapshot.
    retired = await retire_features_absent_from_snapshot(
        session,
        provider=KHOA_PROVIDER_NAME,
        dataset_key=DATASET_KEY_BEACHES,
        source_entity_type=BEACH_SOURCE_ENTITY_TYPE,
        snapshot_source_entity_ids={kept.source_record.source_entity_id},
    )

    assert retired >= 1
    gone = await _state(session, await _uuid(session, dropped))
    assert gone == {"lifecycle_state": "retired", "khoa_withdrawn": True}
    # 병합 master는 TourAPI가 살아 있어 남고, 해양수산부 원천만 철회됐다.
    survivor = await _state(session, master)
    assert survivor == {"lifecycle_state": "active", "khoa_withdrawn": True}
    stays = await _state(session, await _uuid(session, kept))
    assert stays == {"lifecycle_state": "active", "khoa_withdrawn": False}
