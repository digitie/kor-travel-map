"""수집 화면의 조회와 주기 저장을 실제 DB와 가짜 Dagster로 본다.

가짜 Dagster는 켜짐·꺼짐을 바꾸는 요청을 받으면 시험을 실패시킨다. 주기를 바꾸고 되돌리는 일은
일부러 꺼 둔 일정의 상태를 건드리지 않아야 한다.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from kortravelcommon.ops.action_store import ActionStore
from kortravelmap.api import db as api_db
from kortravelmap.api.admin_roles import ADMIN_ROLES_HEADER
from kortravelmap.api.app import create_app
from kortravelmap.api.auth import ADMIN_ACTOR_HEADER, ADMIN_PROXY_SECRET_HEADER
from kortravelmap.api.ops_actions import ACTION_SPECS
from kortravelmap.api.ops_bridge import MAP_LEDGER
from kortravelmap.api.ops_collections import (
    POLICY_OFF_MESSAGE,
    build_map_collections,
    read_schedule_settings,
)
from kortravelmap.api.ops_dagster import MapDagsterGraphQL
from kortravelmap.api.ops_dataset_schedule import DatasetScheduleIndex, DatasetScheduleState
from kortravelmap.api.settings import ApiSettings
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kortravelmap.core.dagster_collections import CATALOG, DEFAULT_SCHEDULE_CRONS
from kortravelmap.core.feature_operation import EXECUTION_SCOPES_TAG

pytestmark = pytest.mark.integration

_LOCATION = "kortravelmap.dagster.definitions"
_REPOSITORY = "__repository__"
_PLACE = "feature_place_standard_museums_monthly_schedule"
_LICENSES = "feature_place_mois_licenses_monthly_schedule"
_DEFAULT = DEFAULT_SCHEDULE_CRONS[_PLACE]
_CHANGED = "5 2 11 * *"
_SECRET = "proxy-secret"
_OPS_TOKEN = "ops-read-token-for-tests-only-000000"


@dataclass
class _Dagster:
    """저장한 주기를 다시 읽을 때 싣는다. 켜짐·꺼짐은 저장된 값 그대로다."""

    engine: AsyncEngine
    stopped: set[str] = field(default_factory=set)
    loaded: dict[str, tuple[str | None, int]] = field(default_factory=dict)
    reloads: int = 0
    documents: list[str] = field(default_factory=list)
    schedules_sent: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    async def respond(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        query = body["query"]
        assert "repositoriesOrError" not in query
        if "repositoryOrError" in query:
            assert "repositoryOrError(repositorySelector: $repositorySelector)" in query
            assert body["variables"]["repositorySelector"] == {
                "repositoryLocationName": _LOCATION, "repositoryName": _REPOSITORY,
            }
        if "runsOrError" in query:
            filters = [v for v in body["variables"].values() if isinstance(v, dict)]
            assert len(filters) == query.count("runsOrError")
            for run_filter in filters:
                assert {"key": ".dagster/repository", "value": f"{_REPOSITORY}@{_LOCATION}"} in (
                    run_filter["tags"]
                )
        self.documents.append(query)
        response = httpx.Response(200, json={"data": await self._data(query)})
        if "KtOpsServerSchedules" in query:
            self.schedules_sent.set()
        return response

    async def _data(self, query: str) -> dict[str, Any]:
        if "mutation" in query:
            assert "reloadRepositoryLocation" in query, query
            self.reloads += 1
            settings = await read_schedule_settings(self.engine)
            self.loaded = {name: (row.cron, row.revision) for name, row in settings.items()}
            return {"change": {"locationOrLoadError": {"__typename": "RepositoryLocation"}}}
        repository = {
            "__typename": "Repository", "name": _REPOSITORY, "location": {"name": _LOCATION},
        }
        if "KtOpsScheduleTargets" in query:
            return {"repositoryOrError": {**repository, "schedules": [
                {"name": name, "pipelineName": _job(name), "tags": []}
                for name in DEFAULT_SCHEDULE_CRONS
            ]}}
        if "KtOpsServerSchedules" in query:
            assert "pipelineName tags { key value }" in query
            return {"repositoryOrError": {
                **repository, "jobs": [],
                "schedules": [self._schedule(name) for name in DEFAULT_SCHEDULE_CRONS],
            }}
        if "KtOpsSensors" in query:
            return {"repositoryOrError": {**repository, "sensors": []}}
        if "OpsRunLimits" in query:
            return {"instance": {
                "runQueueConfig": None, "poolConfig": None, "concurrencyLimits": [],
            }}
        if any(op in query for op in ("OpsActiveRuns", "OpsRunHistory", "OpsRunChanges")):
            return {"runs": {"__typename": "Runs", "results": []}}
        return {}

    def _schedule(self, name: str) -> dict[str, Any]:
        cron, revision = self.loaded.get(name, (None, 0))
        default = DEFAULT_SCHEDULE_CRONS[name]
        return {
            "name": name, "cronSchedule": cron or default, "executionTimezone": "Asia/Seoul",
            "pipelineName": _job(name), "tags": [],
            "scheduleState": {"status": "STOPPED" if name in self.stopped else "RUNNING"},
            "metadataEntries": [
                {"label": "kortravel/default_cron", "text": default},
                {"label": "kortravel/cron_source", "text": "setting" if cron else "default"},
                {"label": "kortravel/cron_revision", "text": str(revision)},
            ],
        }


def _job(schedule: str) -> str:
    return schedule.removesuffix("_monthly_schedule") + "_job"


@dataclass
class _Screen:
    http: httpx.AsyncClient
    dagster: _Dagster
    engine: AsyncEngine

    async def items(self, headers: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
        response = await self.http.get("/v1/ops/collections", headers=headers or _headers("admin"))
        assert response.status_code == 200, response.text
        return {item["schedule"]: item for item in response.json()["data"]["items"]}

    async def schedule_items(self) -> dict[str, dict[str, Any]]:
        # 첫 목록은 일정 조회가 끝나기 전에 올 수 있다. 읽는 중일 때만 한 번 더 본다.
        self.dagster.schedules_sent.clear()
        items = await self.items()
        assert items.keys() == DEFAULT_SCHEDULE_CRONS.keys()
        if items[_PLACE]["enabled"] is None:
            for name in (_PLACE, _LICENSES):
                assert items[name]["enabled"] is None
                assert items[name]["next_run_missing"] == "unread"
                assert items[name]["overlap_pending"] is True
            await asyncio.wait_for(self.dagster.schedules_sent.wait(), timeout=5)
            items = await self.items()
            assert items.keys() == DEFAULT_SCHEDULE_CRONS.keys()
        return items

    async def save(
        self, cron: str | None, revision: int, *, schedule: str = _PLACE,
        shown: str | None = None, headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        params: dict[str, Any] = {
            "expected_revision": revision,
            "expected_cron": shown or DEFAULT_SCHEDULE_CRONS[schedule],
        }
        if cron is not None:
            params["cron"] = cron
        return await self.http.post(
            "/v1/ops/actions",
            json={
                "action": "schedule.clear_cron" if cron is None else "schedule.set_cron",
                "target": {"kind": "schedule", "id": schedule},
                "reason": "새 시간표에 맞춤", "params": params,
            },
            headers={**(headers or _headers("admin")), "Idempotency-Key": str(uuid4())},
        )


def _headers(role: str) -> dict[str, str]:
    return {
        ADMIN_ACTOR_HEADER: "tester", ADMIN_PROXY_SECRET_HEADER: _SECRET, ADMIN_ROLES_HEADER: role,
    }


def _app(engine: AsyncEngine, dagster: _Dagster, *, editable: bool) -> Any:
    settings = ApiSettings(
        admin_proxy_secret=SecretStr(_SECRET), public_api_key_required=False, vworld_api_key=None,
        ops_read_token=SecretStr(_OPS_TOKEN),
        # 셋은 함께 있어야 한다. 이 시험은 읽기 키만 쓴다.
        ops_cancel_token=SecretStr("ops-cancel-token-for-tests-only-0000"),
        ops_fixture_token=SecretStr("ops-fixture-token-for-tests-only-000"),
        dagster_repository_location_name=_LOCATION, dagster_repository_name=_REPOSITORY,
    )
    app = create_app(settings)
    client = httpx.AsyncClient(transport=httpx.MockTransport(dagster.respond))
    graphql = MapDagsterGraphQL(
        client, "http://dagster.test/graphql", location=_LOCATION, repository=_REPOSITORY
    )
    app.state.ops_dagster_client = client
    app.state.ops_dagster_graphql = graphql
    if editable:
        # 운영 브리지가 띄울 때 만드는 것과 같다.
        app.state.map_collections = build_map_collections(
            settings=settings, engine=engine, graphql=graphql, client=client,
            audit=ActionStore(engine, MAP_LEDGER, fingerprint_key=b"test" * 8),
            resources=None, editable=True,
        )
    return app


@pytest.fixture
async def screen(
    api_runtime_engine: AsyncEngine, migrated_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Screen]:
    monkeypatch.setattr(api_db, "_get_engine", lambda: api_runtime_engine)
    dagster = _Dagster(migrated_engine)
    app = _app(api_runtime_engine, dagster, editable=True)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as http:
            yield _Screen(http, dagster, migrated_engine)
    finally:
        await app.state.ops_dagster_client.aclose()
        async with migrated_engine.begin() as connection:
            await connection.execute(text("DELETE FROM ops.dagster_schedule_settings"))


async def test_change_and_restore_keep_stopped_schedules_stopped(screen: _Screen) -> None:
    """꺼 둔 일정의 주기를 바꾸고 되돌려도 꺼진 채다. 상태를 바꾸는 요청은 한 번도 없다."""
    screen.dagster.stopped = {_PLACE, _LICENSES}
    before = await screen.schedule_items()
    assert before[_PLACE]["enabled"] is before[_LICENSES]["enabled"] is False

    saved = await screen.save(_CHANGED, 0)
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["result"] == "accepted"
    current = await screen.schedule_items()
    assert current[_LICENSES]["enabled"] is False
    changed = current[_PLACE]
    assert (changed["current"]["cron"], changed["revision"]) == (_CHANGED, 1)
    assert (changed["applied"], changed["enabled"]) == (True, False)
    row = (await read_schedule_settings(screen.engine))[_PLACE]
    assert (row.cron, row.base_cron, row.updated_by) == (_CHANGED, _DEFAULT, "tester")
    assert row.applied

    restored = await screen.save(None, 1, shown=_CHANGED)
    assert restored.status_code == 200, restored.text
    after = await screen.schedule_items()
    assert after[_PLACE]["current"]["cron"] == _DEFAULT
    assert after[_PLACE]["enabled"] is after[_LICENSES]["enabled"] is False
    assert screen.dagster.reloads == 2
    mutations = [query for query in screen.dagster.documents if "mutation" in query]
    assert len(mutations) == 2
    assert not any(
        word in query
        for query in mutations
        for word in ("resetSchedule", "startSchedule", "stopRunningSchedule")
    )


async def test_stopped_schedules_are_unknown_until_the_first_reply(
    screen: _Screen, monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen.dagster.stopped = {_PLACE, _LICENSES}
    release = asyncio.Event()
    original = _Dagster._data
    read = _Screen.items

    async def delayed(client: _Dagster, query: str) -> dict[str, Any]:
        if "KtOpsServerSchedules" in query:
            await release.wait()
        return await original(client, query)

    async def observe(view: _Screen) -> dict[str, dict[str, Any]]:
        rows = await read(view)
        if not release.is_set():
            release.set()
            for name in (_PLACE, _LICENSES):
                assert rows[name]["enabled"] is None
                assert rows[name]["next_run_missing"] == "unread"
                assert rows[name]["overlap_pending"] is True
        return rows

    monkeypatch.setattr(_Dagster, "_data", delayed)
    monkeypatch.setattr(_Screen, "items", observe)
    try:
        rows = await asyncio.wait_for(screen.schedule_items(), timeout=10)
    finally:
        release.set()
    assert rows[_PLACE]["enabled"] is rows[_LICENSES]["enabled"] is False
    assert sum("KtOpsServerSchedules" in query for query in screen.dagster.documents) == 1
    assert not screen.dagster.reloads
    assert not await read_schedule_settings(screen.engine)


def test_no_action_clears_a_stored_schedule_state() -> None:
    assert "schedule.reset" not in ACTION_SPECS


async def test_locked_too_often_and_stale_changes_are_refused(screen: _Screen) -> None:
    locked = await screen.save("0 3 5 * *", 0, schedule=_LICENSES)
    assert (locked.status_code, locked.json()["code"]) == (409, "SCHEDULE_LOCKED")
    often = await screen.save("5 2 * * *", 0)
    assert (often.status_code, often.json()["code"]) == (409, "INTERVAL_OUT_OF_RANGE")
    wrong = await screen.save("99 2 11 * *", 0)
    assert wrong.json()["code"] == "PARAM_INVALID_CRON"
    stale = await screen.save(_CHANGED, 4)
    assert (stale.status_code, stale.json()["code"]) == (409, "REVISION_CONFLICT")
    assert await read_schedule_settings(screen.engine) == {}
    assert screen.dagster.reloads == 0


async def test_only_administrators_change_a_schedule(screen: _Screen) -> None:
    viewer = _headers("viewer")
    service = {"X-Kor-Travel-Map-Ops-Token": _OPS_TOKEN, "X-Kor-Travel-Map-Ops-Scope": "ops:read"}
    for headers in (viewer, service):
        shown = await screen.items(headers)
        assert not any(item["allowed_actions"] for item in shown.values())
        refused = await screen.save(_CHANGED, 0, headers=headers)
        assert refused.status_code == 403, refused.text
    assert (await screen.http.get("/v1/ops/collections")).status_code == 401
    assert await read_schedule_settings(screen.engine) == {}


async def test_collection_with_its_policy_off_is_marked_and_cannot_change(
    screen: _Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def off(_session: object) -> dict[str, dict[str, bool]]:
        return {_job(_PLACE): {"standard_museums": False}}

    monkeypatch.setattr("kortravelmap.api.ops_collections.list_operation_refresh_states", off)
    item = (await screen.items())[_PLACE]
    assert POLICY_OFF_MESSAGE in json.dumps(item, ensure_ascii=False)
    refused = await screen.save(_CHANGED, 0)
    assert refused.status_code == 409, refused.text
    assert await read_schedule_settings(screen.engine) == {}


async def test_process_without_the_bridge_only_shows(
    api_runtime_engine: AsyncEngine, migrated_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_db, "_get_engine", lambda: api_runtime_engine)
    dagster = _Dagster(migrated_engine)
    app = _app(api_runtime_engine, dagster, editable=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as http:
        view = _Screen(http, dagster, migrated_engine)
        shown = (await view.items())[_PLACE]
        assert shown["current"]["cron"] == _DEFAULT
        refused = await view.save(_CHANGED, 0)
        assert refused.status_code in (409, 503), refused.text
    await app.state.ops_dagster_client.aclose()
    assert await read_schedule_settings(migrated_engine) == {}


async def test_other_views_read(screen: _Screen) -> None:
    for path in ("/timeline", "/live", f"/{_PLACE}", f"/{_PLACE}/preview?cron=5 2 11 * *"):
        response = await screen.http.get(f"/v1/ops/collections{path}", headers=_headers("viewer"))
        assert response.status_code == 200, (path, response.text)
        assert response.headers["cache-control"] == "no-store"


async def test_slower_schedule_moves_the_freshness_limit(screen: _Screen) -> None:
    """한 달에서 두 달로 늘리면 신선도 기준도 두 배가 되고, 바꾼 때부터 센다."""
    assert next(s for s in CATALOG.specs if s.schedule == _PLACE).edit.max_interval is not None
    assert (await screen.save("5 2 11 */2 *", 0)).status_code == 200
    settings = await read_schedule_settings(screen.engine)
    state = DatasetScheduleState("dagster_operation_key_tag", "RUNNING", (_PLACE,), (_PLACE,), None)
    index = DatasetScheduleIndex("ok", (), {"museums": state}).with_settings(settings)
    slowed = index.for_operation_keys(("museums",))
    assert 1.9 < slowed.slower < 2.1
    assert slowed.slower_since is not None
    assert datetime.now(UTC) - slowed.slower_since < timedelta(minutes=1)
    faster = {_PLACE: settings[_PLACE].__class__(**{
        **{name: getattr(settings[_PLACE], name) for name in settings[_PLACE].__slots__},
        "applied_cron": "5 2 1,15 * *",
    })}
    same = DatasetScheduleIndex("ok", (), {"museums": state}).with_settings(faster)
    assert same.for_operation_keys(("museums",)).slower == 1.0


async def test_restore_after_slow_schedule_starts_a_new_freshness_window(screen: _Screen) -> None:
    from unittest.mock import Mock

    from kortravelmap.api.ops_dataset_service import _freshness

    from kortravelmap.infra.provider_refresh_policy_repo import ProviderRefreshPolicy
    from kortravelmap.infra.sync_state_repo import SyncState

    slow = "5 2 11 */2 *"
    assert (await screen.save(slow, 0)).status_code == 200
    assert (await screen.save(None, 1, shown=slow)).status_code == 200
    settings = await read_schedule_settings(screen.engine)
    restored = settings[_PLACE]
    assert restored.applied_cron == _DEFAULT
    assert restored.applied_at is not None
    state = DatasetScheduleState("dagster_operation_key_tag", "RUNNING", (_PLACE,), (_PLACE,), None)
    index = DatasetScheduleIndex("ok", (), {"museums": state}).with_settings(settings)
    schedule = index.for_operation_keys(("museums",))
    now = restored.applied_at
    sync = Mock(spec=SyncState, last_success_at=now - timedelta(days=40))
    policy = Mock(spec=ProviderRefreshPolicy, enabled=True, stale_after_minutes=31 * 1440)
    fresh = _freshness(sync, policy, schedule, now=now)
    assert not fresh.is_overdue
    assert fresh.due_at == now + timedelta(days=31)
    assert _freshness(sync, policy, schedule, now=now + timedelta(days=32)).is_overdue
    sync.last_success_at = now + timedelta(days=2)
    assert not _freshness(sync, policy, schedule, now=now + timedelta(days=32)).is_overdue


@pytest.mark.parametrize("failure", ["unavailable", "missing", "database", "busy"])
async def test_unknown_policy_never_permits_save(
    screen: _Screen, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    from sqlalchemy.exc import SQLAlchemyError

    original = MapDagsterGraphQL.schedule_targets
    calls = 0

    async def targets(client: MapDagsterGraphQL) -> list[dict[str, Any]]:
        nonlocal calls
        from kortravelcommon.ops.dagster_bridge import DagsterUnavailable

        calls += 1
        if failure == "unavailable" and calls == 1:
            raise DagsterUnavailable("REPOSITORY_UNAVAILABLE")
        rows = await original(client)
        return [row for row in rows if failure != "missing" or row["name"] != _PLACE]

    async def states(_session: object) -> dict[str, dict[str, bool]]:
        if failure == "database":
            raise SQLAlchemyError
        return {_job(_PLACE): {"standard_museums": failure == "busy"}}

    monkeypatch.setattr(MapDagsterGraphQL, "schedule_targets", targets)
    monkeypatch.setattr("kortravelmap.api.ops_collections.list_operation_refresh_states", states)
    async with screen.engine.begin() as conn:
        if failure == "busy":
            await conn.execute(
                text("LOCK TABLE ops.provider_refresh_policies IN ROW EXCLUSIVE MODE")
            )
        refused = await screen.save(_CHANGED, 0)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "COLLECTION_POLICY_UNAVAILABLE"
    assert not await read_schedule_settings(screen.engine)
    assert not screen.dagster.reloads


async def test_restore_needs_independent_policy_during_location_outage(
    screen: _Screen, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelcommon.ops.dagster_bridge import DagsterUnavailable

    assert (await screen.save(_CHANGED, 0)).status_code == 200
    enabled = False

    async def unavailable(_client: MapDagsterGraphQL) -> list[dict[str, Any]]:
        raise DagsterUnavailable("REPOSITORY_UNAVAILABLE")

    async def states(_session: object) -> dict[str, dict[str, bool]]:
        return {_job(_PLACE): {"standard_museums": enabled}}

    monkeypatch.setattr(MapDagsterGraphQL, "schedule_targets", unavailable)
    monkeypatch.setattr("kortravelmap.api.ops_collections.list_operation_refresh_states", states)
    blocked = await screen.save(None, 1, shown=_CHANGED)
    assert blocked.status_code == 409
    assert (await read_schedule_settings(screen.engine))[_PLACE].revision == 1
    enabled = True
    assert (await screen.save(None, 1, shown=_CHANGED)).status_code == 200
    assert (await read_schedule_settings(screen.engine))[_PLACE].cron is None


async def test_policy_is_read_after_the_schedule_write_lock(
    screen: _Screen, monkeypatch: pytest.MonkeyPatch,
) -> None:
    enabled = True

    async def states(_session: object) -> dict[str, dict[str, bool]]:
        return {_job(_PLACE): {"standard_museums": enabled}}

    monkeypatch.setattr("kortravelmap.api.ops_collections.list_operation_refresh_states", states)
    async with screen.engine.begin() as conn:
        await conn.execute(text("LOCK TABLE ops.dagster_schedule_settings IN SHARE MODE"))
        request = asyncio.create_task(screen.save(_CHANGED, 0))
        async with asyncio.timeout(10):
            while not await conn.scalar(text(  # noqa: ASYNC110 - 다른 DB 연결의 대기 상태를 본다.
                "SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted "
                "AND relation = 'ops.dagster_schedule_settings'::regclass "
                "AND mode = 'ShareRowExclusiveLock')"
            )):
                await asyncio.sleep(0.01)
        enabled = False
    refused = await request
    assert refused.status_code == 409
    assert refused.json()["code"] == "COLLECTION_POLICY_OFF"
    assert not await read_schedule_settings(screen.engine)


@pytest.mark.parametrize("case", [
    "stale_target", "duplicate", "missing_job", "scope_changed", "invalid_scope",
    "duplicate_scope", "valid_off", "matching_scope",
])
async def test_policy_matches_the_loaded_definition(
    screen: _Screen, monkeypatch: pytest.MonkeyPatch, case: str,
) -> None:
    original = _Dagster._data
    other = "feature_place_standard_city_parks_job"
    scope = {"key": EXECUTION_SCOPES_TAG, "value": json.dumps([{"dataset_key": "parks"}])}

    async def targets(client: _Dagster, query: str) -> dict[str, Any]:
        response = await original(client, query)
        if "KtOpsScheduleTargets" in query:
            rows = response["repositoryOrError"]["schedules"]
            row = next(r for r in rows if r["name"] == _PLACE)
            if case == "stale_target":
                row["pipelineName"] = other
            elif case == "duplicate":
                rows.append(row.copy())
            elif case == "missing_job":
                del row["pipelineName"]
            elif "scope" in case:
                row["tags"] = [scope]
        elif "KtOpsServerSchedules" in query:
            rows = response["repositoryOrError"]["schedules"]
            row = next(r for r in rows if r["name"] == _PLACE)
            if case == "scope_changed":
                row["tags"] = [dict(scope, value=json.dumps([{"dataset_key": "museums"}]))]
            elif case == "invalid_scope":
                row["tags"] = [dict(scope, value="{}")]
            elif case == "duplicate_scope":
                row["tags"] = [scope, scope]
            elif case == "matching_scope":
                row["tags"] = [scope]
        return response

    async def states(_session: object) -> dict[str, dict[str, bool]]:
        members = {"museums": False}
        if "scope" in case:
            members["parks"] = True
        return {_job(_PLACE): members, other: {"parks": True}}

    monkeypatch.setattr(_Dagster, "_data", targets)
    monkeypatch.setattr("kortravelmap.api.ops_collections.list_operation_refresh_states", states)
    response = await screen.save(_CHANGED, 0)
    saved = await read_schedule_settings(screen.engine)
    if case == "matching_scope":
        assert response.status_code == 200
        assert saved[_PLACE].cron == _CHANGED
        assert screen.dagster.reloads == 1
        return
    assert response.status_code == 409
    expected = "COLLECTION_POLICY_OFF" if case == "valid_off" else "COLLECTION_POLICY_UNAVAILABLE"
    assert response.json()["code"] == expected
    assert not saved
    assert not screen.dagster.reloads


@pytest.mark.parametrize("operation", ["KtOpsScheduleTargets", "KtOpsServerSchedules"])
@pytest.mark.parametrize("fault", ["repository", "location", "type", "partial"])
async def test_wrong_repository_never_permits_save(
    screen: _Screen, monkeypatch: pytest.MonkeyPatch, operation: str, fault: str,
) -> None:
    original = MapDagsterGraphQL.common_graphql

    async def reply(
        client: MapDagsterGraphQL, document: str, variables: dict[str, object],
    ) -> dict[str, Any]:
        payload = await original(client, document, variables)
        if operation not in document:
            return payload
        repo = payload["data"]["repositoryOrError"]
        if fault == "repository":
            repo["name"] = "other"
        elif fault == "location":
            repo["location"]["name"] = "other"
        elif fault == "type":
            repo["__typename"] = "RepositoryNotFoundError"
        else:
            payload["errors"] = [{"message": "partial"}]
        return payload

    monkeypatch.setattr(MapDagsterGraphQL, "common_graphql", reply)
    refused = await screen.save(_CHANGED, 0)
    assert refused.status_code == 409
    expected = (
        "COLLECTION_POLICY_UNAVAILABLE" if operation == "KtOpsScheduleTargets"
        else "LOCATION_LOAD_FAILED"
    )
    assert refused.json()["code"] == expected
    assert not await read_schedule_settings(screen.engine)
    assert screen.dagster.reloads == 0


async def test_concurrent_saves_compare_their_own_ready_targets(
    screen: _Screen, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextvars import ContextVar

    stale = ContextVar("stale", default=False)
    both = asyncio.Barrier(2)
    original = _Dagster._data

    async def reply(client: _Dagster, query: str) -> dict[str, Any]:
        data = await original(client, query)
        if "KtOpsScheduleTargets" in query:
            if stale.get():
                rows = data["repositoryOrError"]["schedules"]
                next(r for r in rows if r["name"] == _PLACE)["pipelineName"] = "other"
            await both.wait()
        return data

    async def states(_session: object) -> dict[str, dict[str, bool]]:
        return {_job(_PLACE): {"museums": False}, "other": {"parks": True}}

    async def save(changed: bool) -> str:
        stale.set(changed)
        response = await screen.save(_CHANGED, 0)
        assert response.status_code == 409
        return str(response.json()["code"])

    monkeypatch.setattr(_Dagster, "_data", reply)
    monkeypatch.setattr("kortravelmap.api.ops_collections.list_operation_refresh_states", states)
    async with asyncio.timeout(12):
        failures = await asyncio.gather(save(True), save(False))
    assert failures == ["COLLECTION_POLICY_UNAVAILABLE", "COLLECTION_POLICY_OFF"]
    assert not await read_schedule_settings(screen.engine)
    assert screen.dagster.reloads == 0
