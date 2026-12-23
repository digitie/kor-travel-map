"""수집 화면(``GET {ops}/collections*``)과 주기 저장을 Map에 잇는다.

화면 규칙, 저장, 반영은 공용 :class:`CollectionConsole`이 갖는다. 일정의 설명과 기본 주기는
:mod:`kortravelmap.core.dagster_collections`에 있다. 여기서는 Map의 DB, Dagster, 갱신 정책을
연결한다.

저장한 주기를 1분마다 다시 확인하는 일은 운영 브리지가 맡는다. 그래서 브리지를 켜지 않은
프로세스에서는 화면을 보기만 하고 주기는 바꿀 수 없다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from kortravelcommon.ops.collection_console import COLLECTION_ACTIONS, CollectionConsole
from kortravelcommon.ops.dagster_bridge import DagsterUnavailable
from kortravelcommon.ops.resources import read_available_memory
from kortravelcommon.schedule_apply import ScheduleApplier
from kortravelcommon.schedule_settings import ScheduleSetting, mark_applied, read_settings
from kortravelmap.core.dagster_collections import CATALOG
from kortravelmap.core.feature_operation import EXECUTION_SCOPES_TAG, schedule_policy_disabled
from kortravelmap.infra.models import collection_load_table_pair, dagster_schedule_settings
from kortravelmap.infra.provider_refresh_policy_repo import list_operation_refresh_states
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.dagster_graphql import definition_tag

if TYPE_CHECKING:
    import httpx
    from kortravelcommon.ops.action_store import ActionStore
    from kortravelcommon.ops.resource_reader import ResourceReader
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kortravelmap.api.ops_dagster import MapDagsterGraphQL
    from kortravelmap.api.settings import ApiSettings

__all__ = [
    "COLLECTION_ACTIONS",
    "HOST",
    "POLICY_OFF_MESSAGE",
    "MapCollections",
    "build_map_collections",
    "read_schedule_settings",
    "read_session_schedule_settings",
]

HOST: Final = "n150"
POLICY_OFF_MESSAGE: Final = "이 자료의 갱신 정책이 꺼져 있습니다."
_APP_LABELS: Final[Mapping[str, str]] = {
    "kortravelmap.dagster.definitions": "Map",
    "ktc.dagster.definitions": "Concierge",
    "pinvi.etl.definitions": "PinVi",
    "kor-travel-forest": "Forest",
}


@dataclass(frozen=True)
class MapCollections:
    """프로세스마다 하나. ``applier``가 없으면 보기만 한다."""

    console: CollectionConsole
    applier: ScheduleApplier | None = None


async def read_schedule_settings(engine: AsyncEngine) -> dict[str, ScheduleSetting]:
    """화면에서 저장한 주기."""
    async with engine.connect() as conn:
        return await conn.run_sync(lambda sync: read_settings(sync, dagster_schedule_settings))


async def read_session_schedule_settings(session: AsyncSession) -> dict[str, ScheduleSetting]:
    """이미 연 transaction에서 읽는다."""
    conn = await session.connection()
    return await conn.run_sync(lambda sync: read_settings(sync, dagster_schedule_settings))


async def _policy_blocks(engine: AsyncEngine, graphql: MapDagsterGraphQL) -> dict[str, str]:
    """갱신 정책이 자료를 모두 끈 일정. Dagster를 읽지 못하면 비운다.

    그때는 공용 코드가 코드 위치를 확인하지 못해 주기를 저장하지 않는다. 일정을 돌릴지는
    Dagster가 돌기 직전에 같은 정책으로 다시 정한다.
    """
    try:
        rows = await graphql.schedule_targets()
    except DagsterUnavailable:
        return {}
    async with AsyncSession(engine) as session:
        states = await list_operation_refresh_states(session)
    return {
        row["name"]: POLICY_OFF_MESSAGE
        for row in rows
        if schedule_policy_disabled(
            states,
            job_name=row["pipelineName"],
            execution_scopes_tag=definition_tag(row, EXECUTION_SCOPES_TAG),
        )
    }


def build_map_collections(
    *,
    settings: ApiSettings,
    engine: AsyncEngine,
    graphql: MapDagsterGraphQL,
    client: httpx.AsyncClient,
    audit: ActionStore,
    resources: ResourceReader | None,
    editable: bool,
    on_failure: Callable[[str], Awaitable[object]] | None = None,
) -> MapCollections:
    async def mark(schedule: str, revision: int, cron: str) -> bool:
        async with engine.begin() as conn:
            return await conn.run_sync(
                lambda sync: mark_applied(
                    sync,
                    dagster_schedule_settings,
                    schedule=schedule,
                    revision=revision,
                    cron=cron,
                )
            )

    applier = (
        ScheduleApplier(
            graphql.common_graphql,
            location=graphql.location,
            read=lambda: read_schedule_settings(engine),
            mark=mark,
            on_failure=on_failure,
        )
        if editable
        else None
    )
    prometheus = settings.ops_prometheus_url.strip()
    console = CollectionConsole(
        CATALOG,
        location=graphql.location,
        graphql=graphql.common_graphql,
        engine=lambda: engine,
        settings_table=dagster_schedule_settings,
        load_tables=collection_load_table_pair,
        applier=applier,
        audit=audit,
        resources=resources,
        host=HOST,
        app_labels=_APP_LABELS,
        policy_blocks=lambda: _policy_blocks(engine, graphql),
        memory_history=(
            (lambda: read_available_memory(client, prometheus, HOST)) if prometheus else None
        ),
        access=lambda principal: principal.action.access,
    )
    return MapCollections(console, applier)
