"""갱신 정책이 꺼진 자료의 장소가 그대로 보이는지 본다."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.infra import feature_repo
from kortravelmap.infra.feature_identity import resolve_feature_identity
from kortravelmap.providers.knps import cultural_resources_to_bundles

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class _Record:
    source_id: str
    name: str | None
    longitude: Decimal | None
    latitude: Decimal | None
    raw: dict[str, Any]


async def test_places_stay_visible_when_the_policy_is_off(migrated_session: AsyncSession) -> None:
    """정책은 수집만 정한다. 지도, 검색, 주변, 상세와 서비스 batch의 응답이 같아야 한다."""
    record = _Record(
        "shp:policy-off",
        "수집정지시험문화자원",
        Decimal("126.9780"),
        Decimal("37.5665"),
        {"순번": "1", "시설물": "수집정지시험문화자원"},
    )
    [bundle] = await cultural_resources_to_bundles(
        [record], fetched_at=datetime(2026, 12, 23, tzinfo=UTC)
    )
    await feature_repo.load_bundles(migrated_session, [bundle])
    identity = await resolve_feature_identity(migrated_session, bundle.feature.feature_id)
    assert identity is not None
    feature_id = identity.feature_id
    box: dict[str, Any] = {"min_lon": 126.9, "min_lat": 37.5, "max_lon": 127.1, "max_lat": 37.6}

    async def responses() -> dict[str, Any]:
        page = await feature_repo.search_features(
            migrated_session, q=bundle.feature.name, cursor_signing_key=b"x" * 32
        )
        return {
            "map": await feature_repo.features_in_bbox(
                migrated_session, **box, providers=["python-knps-api"]
            ),
            "search": page.items,
            "nearby": (
                await feature_repo.features_nearby(
                    migrated_session, lon=126.978, lat=37.5665, radius_m=1000
                )
            ).items,
            "detail": await feature_repo.get_public_feature_row(migrated_session, feature_id),
            "batch": await feature_repo.get_service_feature_batch_items(
                migrated_session, [(feature_id, None)]
            ),
        }

    collecting = await responses()
    for name, value in collecting.items():
        assert feature_id in repr(value), name
    changed = await migrated_session.execute(
        text(
            "INSERT INTO ops.provider_refresh_policies "
            "(provider_dataset_id, source_kind, targeted_policy, enabled) "
            "SELECT provider_dataset_id, source_kind, 'allow_targeted', false "
            "FROM provider_sync.provider_datasets "
            "WHERE provider = 'python-knps-api' AND dataset_key = 'knps_cultural_resources' "
            "ON CONFLICT (provider_dataset_id) DO UPDATE SET enabled = false"
        )
    )
    assert changed.rowcount == 1  # type: ignore[attr-defined]
    assert await responses() == collecting
