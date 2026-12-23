"""forest로 옮기는 숲·산 자료의 수집 정지(485) 통합 시험."""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.infra import feature_repo
from kortravelmap.infra.feature_identity import resolve_feature_identity
from kortravelmap.infra.provider_refresh_policy_repo import (
    list_all_provider_refresh_policies,
    list_operation_refresh_states,
)
from kortravelmap.providers.knps import knps_point_records_to_bundles

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

PAUSED = {
    "knps_campgrounds",
    "knps_geosites",
    "knps_protected_areas",
    "knps_restrooms",
    "knps_shelters",
    "knps_trails",
    "knps_visitor_centers",
    "krforest_arboretums",
    "krforest_dulle_trails",
    "krforest_mountain_trails",
    "krforest_recreation_forests",
    "krforest_welfare",
}
_ID = (
    "(SELECT provider_dataset_id FROM provider_sync.provider_datasets "
    "WHERE dataset_key = :dataset_key)"
)


@dataclass(frozen=True)
class _Record:
    source_id: str
    name: str | None
    longitude: Decimal | None
    latitude: Decimal | None
    raw: dict[str, Any]


def _pause_sql() -> str:
    path = Path(__file__).resolve().parents[2] / "alembic/versions/485_forest_overlap_pause.py"
    spec = importlib.util.spec_from_file_location("_forest_overlap_pause", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module._PAUSE_SQL)


async def test_only_the_forest_datasets_are_paused(migrated_session: AsyncSession) -> None:
    policies = await list_all_provider_refresh_policies(migrated_session)
    assert {p.dataset_key for p in policies if not p.enabled} == PAUSED
    assert {p.targeted_policy for p in policies if not p.enabled} == {"allow_targeted"}

    states = await list_operation_refresh_states(migrated_session)
    points = states["feature_place_knps_points_job"]
    assert points["knps_cultural_resources"]
    assert not points["knps_shelters"]
    assert all(states["feature_notice_krforest_landslide_forecast_issues_job"].values())


async def test_only_other_datasets_run_even_if_every_schedule_is_left_on(
    migrated_session: AsyncSession,
) -> None:
    """저장된 상태 때문에 일정이 켜져 있어도 head의 정책으로는 12개만 시작에서 멈춘다."""
    from kortravelmap.dagster.refresh_policy_gate import disabled_datasets, run_operation_groups
    from kortravelmap.dagster.schedules import (
        FEATURE_LOAD_SCHEDULE_SPECS,
        KNPS_DATASET_SCHEDULE_SPECS,
    )

    states = await list_operation_refresh_states(migrated_session)
    stopped: set[str] = set()
    ran: set[str] = set()
    for spec in (*FEATURE_LOAD_SCHEDULE_SPECS, *KNPS_DATASET_SCHEDULE_SPECS):
        run = SimpleNamespace(
            job_name=spec.job_name, run_config=spec.run_config, asset_selection=None
        )
        disabled = disabled_datasets(
            run,
            states,
            groups=run_operation_groups(run, None),
            declared=[scope.dataset_key for scope in spec.execution_scopes],
        )
        stopped.update(disabled)
        if not disabled:
            ran.add(spec.schedule_name)
    assert stopped == PAUSED
    assert {
        "feature_notice_krforest_landslide_forecast_issues_job",
        "feature_place_knps_points_job",
    } <= {
        spec.job_name
        for spec in (*FEATURE_LOAD_SCHEDULE_SPECS, *KNPS_DATASET_SCHEDULE_SPECS)
        if spec.schedule_name in ran
    }


async def test_running_the_pause_again_changes_nothing(migrated_session: AsyncSession) -> None:
    """운영에서 먼저 끈 행은 그대로 두고, 켜져 있던 행은 다른 값을 지킨 채 끈다."""
    sql = text(_pause_sql())
    before = await list_all_provider_refresh_policies(migrated_session)
    await migrated_session.execute(sql)
    assert await list_all_provider_refresh_policies(migrated_session) == before

    await migrated_session.execute(
        text(
            "UPDATE ops.provider_refresh_policies SET enabled = true, stale_after_minutes = 77, "
            f"max_concurrent = 3, revision = 9 WHERE provider_dataset_id = {_ID}"
        ),
        {"dataset_key": "knps_trails"},
    )
    await migrated_session.execute(sql)
    after = {p.dataset_key: p for p in await list_all_provider_refresh_policies(migrated_session)}
    trails = after["knps_trails"]
    assert (trails.enabled, trails.stale_after_minutes, trails.max_concurrent, trails.revision) == (
        False, 77, 3, 10,
    )
    assert after["knps_shelters"] == next(p for p in before if p.dataset_key == "knps_shelters")


async def test_places_of_a_paused_dataset_stay_visible(migrated_session: AsyncSession) -> None:
    """정책은 수집만 정한다. 지도, 묶음, 검색, 주변, 상세와 서비스 batch의 응답이 같아야 한다."""
    record = _Record(
        "shp:paused-shelter",
        "수집정지시험대피소",
        Decimal("126.9780"),
        Decimal("37.5665"),
        {"순번": "1", "시설물": "수집정지시험대피소"},
    )
    [bundle] = await knps_point_records_to_bundles(
        [record], dataset_key="knps_shelters", fetched_at=datetime(2026, 12, 23, tzinfo=UTC)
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

    async def set_enabled(value: bool) -> None:
        await migrated_session.execute(
            text(
                "UPDATE ops.provider_refresh_policies SET enabled = :value "
                f"WHERE provider_dataset_id = {_ID}"
            ),
            {"value": value, "dataset_key": "knps_shelters"},
        )

    await set_enabled(True)
    collecting = await responses()
    for name, value in collecting.items():
        assert feature_id in repr(value), name
    await set_enabled(False)
    assert await responses() == collecting
