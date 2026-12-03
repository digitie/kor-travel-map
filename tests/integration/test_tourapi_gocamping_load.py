"""고캠핑 캠핑장 적재·은퇴·dedup 실 DB 시험(ADR-130 결정 10~12, 2026-11-30 리뷰).

- 휴장은 은퇴가 아니다: 운영 → 휴장 → 운영을 오가도 같은 Feature가 active로 남고, 영업 상태 칸이
  원문을 따라간다.
- 분류(``induty``)가 바뀌어도 identity는 자연키(``contentId``) 축이라 같은 Feature다.
- 폐업으로 snapshot에서 빠지면 은퇴하고, 다시 운영으로 돌아오면 **같은** Feature가 되살아난다.
- dedup: 고캠핑 ``03060000``과 MOIS 야영장업 ``03060100``이 0306 단위로 같은 범주다 — 반경 안
  같은 이름은 후보가 되고(범주 성분 1.0), 반경 밖 같은 이름은 후보가 아니다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from hashlib import md5
from typing import TYPE_CHECKING, Any

import pytest
from geoalchemy2 import WKTElement
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.infra import feature_repo
from kortravelmap.infra.dedup_refresh_repo import DedupRefreshScope
from kortravelmap.infra.models import (
    FeatureRow,
    SourceEntityHeadRow,
    SourceEntityRow,
    SourceLinkRow,
    SourceRecordRow,
)
from kortravelmap.providers.tourapi_gocamping import (
    DATASET_KEY_TOURAPI_GOCAMPING,
    GOCAMPING_ENTITY_TYPE,
    gocamping_sites_to_bundles,
)
from kortravelmap.providers.visitkorea import VISITKOREA_PROVIDER_NAME
from tests.integration._db_cleanup import truncate_committed_test_rows
from tests.integration._feature_ids import feature_uuid
from tests.integration._subtype_seed import seed_feature_subtype

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))
_NOW = datetime(2026, 11, 30, 3, 0, tzinfo=UTC)
_TRUNCATE_SQL = (
    "TRUNCATE feature.features, provider_sync.source_entities, "
    "provider_sync.source_records, "
    "provider_sync.source_links, ops.dedup_review_queue RESTART IDENTITY CASCADE"
)


def _site(content_id: str, *, name: str | None = None, **fields: str) -> dict[str, str]:
    return {
        "contentId": content_id,
        "facltNm": name or f"고캠시험 캠핑장 {content_id}",
        "manageSttus": "운영",
        "induty": "자동차야영장",
        "addr1": "강원 홍천군 서면 팔봉산로 1",
        "mapX": "127.7000",
        "mapY": "37.7000",
        "modifiedtime": "2026-11-01 10:00:00",
        **fields,
    }


async def _load(session: AsyncSession, rows: list[dict[str, str]], *, day: int) -> list[str]:
    bundles = await gocamping_sites_to_bundles(
        rows, fetched_at=datetime(2026, 11, day, 12, 0, tzinfo=_KST)
    )
    await feature_repo.load_bundles(session, bundles)
    await session.flush()
    return [bundle.source_record.source_entity_id for bundle in bundles]


async def _retire_absent(session: AsyncSession, present: set[str]) -> int:
    retired = await feature_repo.retire_features_absent_from_snapshot(
        session,
        provider=VISITKOREA_PROVIDER_NAME,
        dataset_key=DATASET_KEY_TOURAPI_GOCAMPING,
        source_entity_type=GOCAMPING_ENTITY_TYPE,
        snapshot_source_entity_ids=present,
    )
    await session.flush()
    return retired


async def _state(session: AsyncSession, content_id: str) -> dict[str, Any]:
    row = (
        (
            await session.execute(
                text(
                    """
                    SELECT CAST(f.feature_id AS text) AS feature_id, f.category,
                           f.lifecycle_state, p.facility_info
                    FROM provider_sync.source_entities AS e
                    JOIN provider_sync.provider_datasets AS d
                      ON d.provider_dataset_id = e.provider_dataset_id
                    JOIN provider_sync.source_links AS l
                      ON l.source_entity_key = e.source_entity_key
                     AND l.source_role = 'primary'
                    JOIN feature.features AS f ON f.feature_id = l.feature_id
                    JOIN feature.feature_places AS p ON p.feature_id = f.feature_id
                    WHERE d.dataset_key = :dataset_key
                      AND e.source_entity_type = :entity_type
                      AND e.source_entity_id = :content_id
                    """
                ),
                {
                    "dataset_key": DATASET_KEY_TOURAPI_GOCAMPING,
                    "entity_type": GOCAMPING_ENTITY_TYPE,
                    "content_id": content_id,
                },
            )
        )
        .mappings()
        .one()
    )
    return dict(row)


async def test_closure_status_category_change_and_return_keep_one_feature(
    migrated_session: AsyncSession,
) -> None:
    # run 1: 둘 다 운영.
    await _load(migrated_session, [_site("GC1"), _site("GC2", mapX="127.80")], day=1)
    assert await _retire_absent(migrated_session, {"GC1", "GC2"}) == 0
    first = await _state(migrated_session, "GC1")
    second = await _state(migrated_session, "GC2")
    assert first["category"] == "03060100"  # 자동차야영장 → 오토캠핑
    assert first["facility_info"]["manage_status"] == "운영"

    # run 2: GC1은 휴장 + 업종이 섞여 분류가 바뀐다, GC2는 폐업(목록에서 빠진다).
    loaded = await _load(
        migrated_session,
        [
            _site("GC1", manageSttus="휴장", induty="자동차야영장,글램핑", hvofBgnde="2026-12-01"),
            _site("GC2", manageSttus="폐업", mapX="127.80"),
        ],
        day=8,
    )
    assert loaded == ["GC1"]
    assert await _retire_absent(migrated_session, set(loaded)) == 1
    closed = await _state(migrated_session, "GC1")
    assert closed["feature_id"] == first["feature_id"]  # 분류가 바뀌어도 같은 Feature
    assert closed["category"] == "03060000"
    assert closed["lifecycle_state"] == "active"  # 휴장은 은퇴가 아니다
    assert closed["facility_info"]["manage_status"] == "휴장"
    assert (await _state(migrated_session, "GC2"))["lifecycle_state"] == "retired"

    # run 3: 둘 다 다시 운영 — 휴장은 그대로 이어지고, 은퇴한 GC2는 같은 Feature로 되살아난다.
    await _load(migrated_session, [_site("GC1"), _site("GC2", mapX="127.80")], day=15)
    assert await _retire_absent(migrated_session, {"GC1", "GC2"}) == 0
    reopened = await _state(migrated_session, "GC1")
    assert reopened["feature_id"] == first["feature_id"]
    assert reopened["facility_info"]["manage_status"] == "운영"
    returned = await _state(migrated_session, "GC2")
    assert returned["feature_id"] == second["feature_id"]
    assert returned["lifecycle_state"] == "active"


# -- dedup(committed — refresh는 자기 transaction으로 읽는다) ------------------------


@pytest.fixture
async def map_client(migrated_engine: AsyncEngine) -> AsyncIterator[AsyncKorTravelMapClient]:
    client = AsyncKorTravelMapClient(migrated_engine)
    try:
        yield client
    finally:
        async with AsyncSession(migrated_engine) as session, session.begin():
            await truncate_committed_test_rows(session, _TRUNCATE_SQL)


async def _seed_mois_campground(
    engine: AsyncEngine, *, label: str, name: str, lon: float, lat: float
) -> None:
    """MOIS 야영장업처럼 ``03060100``으로 실린 캠핑장 1건(직접 INSERT — 정본 축)."""
    feature_id = feature_uuid(label)
    source_record_key = f"sr-{label}"
    source_entity_key = f"se-{label}"
    async with AsyncSession(engine) as session, session.begin():
        dataset_id = int(
            (
                await session.execute(
                    text(
                        """
                        INSERT INTO provider_sync.provider_datasets (
                            provider, dataset_key, display_name, source_kind,
                            is_active, capabilities
                        )
                        SELECT 'python-mois-api', 'gocamping_it_campgrounds', 'mois', 'system',
                               true, jsonb_build_object('schema_version', 1,
                                                        'produces', '[]'::jsonb,
                                                        'extensions', '{}'::jsonb)
                        ON CONFLICT (provider, dataset_key) DO UPDATE
                            SET display_name = EXCLUDED.display_name
                        RETURNING provider_dataset_id
                        """
                    )
                )
            ).scalar_one()
        )
        session.add(
            FeatureRow(
                feature_id=feature_id,
                kind="place",
                name=name,
                category="03060100",
                coord=WKTElement(f"POINT({lon} {lat})", srid=4326),
                lifecycle_state="active",
                publication_state="published",
                quality_state="valid",
                created_at=_NOW,
                updated_at=_NOW,
            )
        )
        session.add(
            SourceEntityRow(
                source_entity_key=source_entity_key,
                provider_dataset_id=dataset_id,
                source_entity_type="place",
                source_entity_id=label,
                first_seen_at=_NOW,
                last_seen_at=_NOW,
            )
        )
        await session.flush()
        await seed_feature_subtype(session, feature_id=feature_id, kind="place")
        session.add(
            SourceRecordRow(
                source_record_key=source_record_key,
                source_entity_key=source_entity_key,
                raw_payload_hash=md5(source_record_key.encode()).hexdigest(),
                raw_data={"label": label, "name": name},
                fetched_at=_NOW,
                imported_at=_NOW,
            )
        )
        await session.flush()
        session.add(
            SourceEntityHeadRow(
                source_entity_key=source_entity_key,
                current_source_record_key=source_record_key,
                observed_at=_NOW,
            )
        )
        await session.flush()
        session.add(
            SourceLinkRow(
                feature_id=feature_id,
                source_entity_key=source_entity_key,
                source_role="primary",
                match_method="natural_key",
                confidence=100,
                created_at=_NOW,
            )
        )


async def test_gocamping_and_mois_campgrounds_pair_at_the_0306_family_within_radius(
    migrated_engine: AsyncEngine, map_client: AsyncKorTravelMapClient
) -> None:
    # 고캠핑: 업종이 섞여 03060000. 바로 옆(약 40 m) MOIS 03060100은 같은 캠핑장이고,
    # 약 11 km 떨어진 같은 이름은 다른 캠핑장이다.
    async with AsyncSession(migrated_engine) as session, session.begin():
        await _load(
            session,
            [_site("GCD1", name="팔봉산오토캠핑장", induty="자동차야영장,글램핑")],
            day=1,
        )
    await _seed_mois_campground(
        migrated_engine, label="mois-near", name="팔봉산 오토캠핑장", lon=127.7004, lat=37.7002
    )
    await _seed_mois_campground(
        migrated_engine, label="mois-far", name="팔봉산 오토캠핑장", lon=127.8250, lat=37.7000
    )
    near_id = str(feature_uuid("mois-near"))
    far_id = str(feature_uuid("mois-far"))

    result = await map_client.refresh_dedup_candidates_for_scope_pair(
        DedupRefreshScope(
            provider=VISITKOREA_PROVIDER_NAME,
            dataset_key=DATASET_KEY_TOURAPI_GOCAMPING,
            limit=100,
        ),
        DedupRefreshScope(
            provider="python-mois-api",
            categories=("03060000", "03060100", "03060101", "03060102", "03060200"),
            limit=100,
        ),
        max_distance_m=300,
    )
    pairs = {
        frozenset((candidate.feature_id_a, candidate.feature_id_b)): candidate
        for candidate in result.candidates
    }
    near = [candidate for key, candidate in pairs.items() if near_id in key]
    assert len(near) == 1
    assert near[0].category_score == 1.0  # 03060000 ↔ 03060100 — 0306 단위로 같은 범주
    assert not [key for key in pairs if far_id in key]  # 반경 밖 동명은 쌍이 아니다
