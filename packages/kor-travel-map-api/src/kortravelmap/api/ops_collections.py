"""수집 화면(``GET {ops}/collections*``)과 주기 저장을 Map에 잇는다.

화면 규칙, 저장, 반영은 공용 :class:`CollectionConsole`이 갖는다. 일정의 설명과 기본 주기는
:mod:`kortravelmap.core.dagster_collections`에 있다. 여기서는 Map의 DB, Dagster, 갱신 정책을
연결한다.

저장한 주기를 1분마다 다시 확인하는 일은 운영 브리지가 맡는다. 그래서 브리지를 켜지 않은
프로세스에서는 화면을 보기만 하고 주기는 바꿀 수 없다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from kortravelcommon.ops.collection_console import COLLECTION_ACTIONS, CollectionConsole
from kortravelcommon.ops.dagster_bridge import DagsterUnavailable
from kortravelcommon.ops.resources import read_available_memory
from kortravelcommon.schedule_apply import ScheduleApplier
from kortravelcommon.schedule_settings import ScheduleSetting, mark_applied, read_settings
from kortravelmap.core.dagster_collections import CATALOG
from kortravelmap.core.feature_operation import EXECUTION_SCOPES_TAG, schedule_policy_disabled
from kortravelmap.infra.models import collection_load_table_pair, dagster_schedule_settings
from kortravelmap.infra.provider_refresh_policy_repo import list_operation_refresh_states
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.dagster_graphql import repository_connection

if TYPE_CHECKING:
    import httpx
    from kortravelcommon.ops.action_store import ActionStore
    from kortravelcommon.ops.resource_reader import ResourceReader
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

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


_POLICY_UNKNOWN = "이 일정의 갱신 정책을 확인하지 못했습니다."


_Target = tuple[str, str | None]


def _target(row: dict[str, Any]) -> _Target | None:
    job, tags = row.get("pipelineName"), row.get("tags")
    if not isinstance(job, str) or not job or job != job.strip() or not isinstance(tags, list):
        return None
    scope = None
    for tag in tags:
        if not isinstance(tag, dict) or not isinstance(tag.get("key"), str):
            return None
        value = tag.get("value")
        if not isinstance(value, str):
            return None
        if tag["key"] == EXECUTION_SCOPES_TAG:
            if scope is not None or not _valid_scopes(value):
                return None
            scope = value
    return job, scope


def _valid_scopes(value: str) -> bool:
    try:
        scopes = json.loads(value)
    except (ValueError, RecursionError):
        return False
    return isinstance(scopes, list) and bool(scopes) and all(
        isinstance(item, dict) and isinstance(key := item.get("dataset_key"), str)
        and bool(key) and key == key.strip() for item in scopes
    )


def _index(rows: list[dict[str, Any]]) -> dict[str, _Target]:
    found: dict[str, _Target] = {}
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(name := row.get("name"), str):
            return {}
        if name in seen:
            found.pop(name, None)
        elif target := _target(row):
            found[name] = target
        seen.add(name)
    return found


async def _targets(graphql: MapDagsterGraphQL) -> dict[str, _Target]:
    try:
        return _index(await graphql.schedule_targets())
    except (DagsterUnavailable, KeyError, TypeError, AttributeError):
        return {}


@dataclass
class _ReadyTarget:
    name: str
    target: _Target | None = None


async def _collection_query(
    graphql: MapDagsterGraphQL, document: str, variables: dict[str, object],
    ready: _ReadyTarget | None = None,
) -> dict[str, Any]:
    """공용 일정·감지기 조회에는 Map 저장소 한 건만 연결한다."""
    if "RepositoryConnection" not in document:
        return await graphql.common_graphql(document, variables)
    # 공용 파서의 응답 필드명만 원래 문서에서 얻는다. 그 문서는 전송하지 않는다.
    match = re.match(r"\s*query\s+(OpsServerSchedules|OpsSensors)\s*\{\s*(\w+)\s*\{", document)
    if not match:
        raise DagsterUnavailable("UNKNOWN_COLLECTION_QUERY")
    operation, field = match.groups()
    repository = await graphql.collection_repository("Kt" + operation)
    if ready is not None and operation == "OpsServerSchedules":
        # ready가 메타데이터를 확인하는 바로 그 응답에서 실행 범위도 읽는다.
        ready.target = _index(repository["schedules"]).get(ready.name)
    return {"data": {field: repository_connection(repository)}}


def _policy_problem(
    target: tuple[str, str | None] | None,
    states: dict[str, dict[str, bool]],
    *,
    restoring: bool = False,
) -> str | None:
    if target is None:
        # 코드 위치 장애 중에도 모든 대상이 허용된 원장이라면 옛 값은 지울 수 있다.
        if restoring and states and all(all(group.values()) for group in states.values()):
            return None
        return "COLLECTION_POLICY_UNAVAILABLE"
    if schedule_policy_disabled(states, job_name=target[0], execution_scopes_tag=target[1]):
        return "COLLECTION_POLICY_OFF"
    return None


async def _policy_blocks(engine: AsyncEngine, graphql: MapDagsterGraphQL) -> dict[str, str]:
    targets = await _targets(graphql)
    try:
        async with AsyncSession(engine) as session:
            states = await list_operation_refresh_states(session)
    except SQLAlchemyError:
        return dict.fromkeys(CATALOG.schedules, _POLICY_UNKNOWN)
    return {
        name: POLICY_OFF_MESSAGE if name in targets else _POLICY_UNKNOWN
        for name in CATALOG.schedules
        if _policy_problem(targets.get(name), states)
    }


async def _prepare_policy(
    graphql: MapDagsterGraphQL, name: str, restoring: bool, ready: _ReadyTarget,
) -> Callable[[AsyncConnection], Awaitable[str | None]]:
    target = (await _targets(graphql)).get(name)

    async def check(conn: AsyncConnection) -> str | None:
        try:
            # 저장 직전에 읽고 새 정책 삽입도 저장과 엇갈리지 않게 한다.
            async with conn.begin_nested():
                await conn.execute(
                    text("LOCK TABLE ops.provider_refresh_policies IN SHARE MODE NOWAIT")
                )
                async with AsyncSession(conn, join_transaction_mode="rollback_only") as session:
                    states = await list_operation_refresh_states(session)
        except SQLAlchemyError:
            return "COLLECTION_POLICY_UNAVAILABLE"
        if target is None or ready.target is None:
            return _policy_problem(None, states, restoring=restoring)
        if target != ready.target:
            return "COLLECTION_POLICY_UNAVAILABLE"
        return _policy_problem(target, states, restoring=restoring)

    return check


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

    # 같은 프로세스의 다른 저장·재대조와 섞이지 않게 요청별로 한 번만 대조한다.
    pending: ContextVar[_ReadyTarget | None] = ContextVar("map_ready_target", default=None)

    async def prepare(
        name: str, restoring: bool,
    ) -> Callable[[AsyncConnection], Awaitable[str | None]]:
        ready = _ReadyTarget(name)
        guard = await _prepare_policy(graphql, name, restoring, ready)
        pending.set(ready)
        return guard

    async def read_graphql(document: str, variables: dict[str, object]) -> dict[str, Any]:
        return await _collection_query(graphql, document, variables)

    async def apply_graphql(document: str, variables: dict[str, object]) -> dict[str, Any]:
        ready = pending.get()
        if ready is not None and "query OpsServerSchedules" in document:
            pending.set(None)
            return await _collection_query(graphql, document, variables, ready)
        return await read_graphql(document, variables)

    async def alert(_location: str) -> None:
        if on_failure is not None:
            await on_failure(
                "Map 수집 주기 반영 확인이 3회 이상 연속 실패했습니다. "
                "Dagster 코드 위치 상태와 수집 화면의 반영 대기 일정을 확인하세요."
            )

    applier = (
        ScheduleApplier(
            apply_graphql,
            location=graphql.location,
            read=lambda: read_schedule_settings(engine),
            mark=mark,
            on_failure=alert if on_failure else None,
        )
        if editable
        else None
    )
    prometheus = settings.ops_prometheus_url.strip()
    console = CollectionConsole(
        CATALOG,
        location=graphql.location,
        graphql=read_graphql,
        engine=lambda: engine,
        settings_table=dagster_schedule_settings,
        load_tables=collection_load_table_pair,
        applier=applier,
        audit=audit,
        resources=resources,
        host=HOST,
        app_labels=_APP_LABELS,
        policy_blocks=lambda: _policy_blocks(engine, graphql),
        prepare_policy=prepare,
        memory_history=(
            (lambda: read_available_memory(client, prometheus, HOST)) if prometheus else None
        ),
        access=lambda principal: principal.action.access,
    )
    return MapCollections(console, applier)
