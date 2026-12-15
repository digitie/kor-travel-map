"""운영 콘솔 PR2 통합 시험 — Dagster 브리지(fencing·겹쳐 읽기 dedupe·실패 서명·경보 전달)와 동작
(common ``ActionStore`` 재생·불일치·진행 중·unknown → recover)을 실제 PostgreSQL(alembic head,
runtime LOGIN)에서 돌린다. Dagster는 ``httpx.MockTransport`` 가짜 GraphQL이다(실제 Map 확장
문서·관찰 캐시를 탄다).
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from kortravelcommon.ops.action_store import ActionStore
from kortravelcommon.ops.dagster_bridge import Fenced
from kortravelcommon.ops.models import OpsActionRequest, OpsActionTarget
from kortravelmap.api.ops_actions import ActionPrincipal, OpsActionService
from kortravelmap.api.ops_bridge import MAP_LEDGER, MapOpsBridge, leader_engine_for
from kortravelmap.api.ops_dagster import MapDagsterGraphQL
from kortravelmap.api.ops_failures import AlertDispatcher, TelegramAlerter
from kortravelmap.api.settings import ApiSettings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from kortravelmap.infra.db import make_async_engine

pytestmark = pytest.mark.integration

LOCATION = "kortravelmap.dagster.definitions"
REPOSITORY = "__repository__"
JOB = "feature_sync_job"


def _cursor(value: int) -> str:
    return base64.b64encode(
        json.dumps({"type": "STORAGE_ID", "value": value}).encode("utf-8")
    ).decode("utf-8")


@dataclass
class FakeDagster:
    """명명 operation별로 답하는 가짜 webserver(요청 이름을 기록한다)."""

    runs: dict[str, dict[str, Any]] = field(default_factory=dict)
    events: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    unavailable: bool = False
    terminate_typename: str = "TerminateRunSuccess"
    event_reads: list[tuple[str, Any]] = field(default_factory=list)
    event_page: Callable[[str, str | None], dict[str, Any]] | None = None
    tag_runs: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add_run(
        self,
        run_id: str,
        status: str,
        *,
        update: float,
        tags: dict[str, str] | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        self.runs[run_id] = {
            "runId": run_id,
            "jobName": JOB,
            "status": status,
            "updateTime": update,
            "startTime": update - 60,
            "endTime": update if status in {"SUCCESS", "FAILURE", "CANCELED"} else None,
            "repositoryOrigin": {"repositoryLocationName": LOCATION, "repositoryName": REPOSITORY},
            "tags": [{"key": k, "value": v} for k, v in (tags or {}).items()],
            "canTerminate": status in {"QUEUED", "STARTED"},
        }
        self.events[run_id] = events or []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        name = body.get("operationName")
        variables = body.get("variables") or {}
        self.calls.append(str(name))
        if self.unavailable:
            return httpx.Response(503)
        if name == "KtOpsRunsUpdatedSince":
            since = variables["filter"]["updatedAfter"]
            results = [r for r in self.runs.values() if r["updateTime"] > since]
            return httpx.Response(
                200, json={"data": {"runsOrError": {"__typename": "Runs", "results": results}}}
            )
        if name == "KtOpsRunEvents":
            run_id = variables["runId"]
            events = self.events.get(run_id, [])
            self.event_reads.append((run_id, variables.get("afterCursor")))
            if self.event_page is not None:
                page = self.event_page(run_id, variables.get("afterCursor"))
                if page:
                    return httpx.Response(200, json={"data": {"logsForRun": page}})
            data: dict[str, Any] = {
                "logsForRun": {
                    "__typename": "EventConnection",
                    "cursor": _cursor(len(events)),
                    "hasMore": False,
                    "events": events,
                }
            }
            return httpx.Response(200, json={"data": data})
        if name == "KtOpsBridgeRunScope":
            run = self.runs.get(variables["runId"])
            payload = {"__typename": "Run", **run} if run else {"__typename": "RunNotFoundError"}
            return httpx.Response(200, json={"data": {"pipelineRunOrError": payload}})
        if name == "KtOpsRunTags":
            run_id = variables["runId"]
            run = self.tag_runs.get(run_id, self.runs.get(run_id))
            payload = {"__typename": "Run", **run} if run else {"__typename": "RunNotFoundError"}
            return httpx.Response(200, json={"data": {"runOrError": payload}})
        if name == "KtOpsRunForAction":
            run = self.runs.get(variables["runId"])
            payload = {"__typename": "Run", **run} if run else {"__typename": "RunNotFoundError"}
            return httpx.Response(200, json={"data": {"runOrError": payload}})
        if name == "KtOpsTerminateRun":
            run = self.runs[variables["runId"]]
            run["status"] = "CANCELING"
            result: dict[str, Any] = {"__typename": self.terminate_typename}
            if self.terminate_typename == "TerminateRunSuccess":
                result["run"] = {"runId": run["runId"], "status": "CANCELING"}
            return httpx.Response(200, json={"data": {"terminateRun": result}})
        if name == "KtOpsCatalogStates":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "repositoryOrError": {
                            "__typename": "Repository",
                            "schedules": [
                                {
                                    "name": "feature_sync_hourly",
                                    "pipelineName": JOB,
                                    "defaultStatus": "RUNNING",
                                    "scheduleState": {
                                        "id": "s1",
                                        "selectorId": "sel1",
                                        "status": "STOPPED",
                                        "ticks": [],
                                    },
                                    "futureTicks": {"results": []},
                                }
                            ],
                            "sensors": [],
                        },
                        "workspaceOrError": {
                            "__typename": "Workspace",
                            "locationEntries": [
                                {"name": LOCATION, "loadStatus": "LOADED",
                                 "locationOrLoadError": {"__typename": "RepositoryLocation"}},
                                {"name": "other_app", "loadStatus": "LOADED",
                                 "locationOrLoadError": None},
                            ],
                        },
                    }
                },
            )
        return httpx.Response(200, json={"errors": [{"message": f"unexpected {name}"}]})


def _step_failure(run_id: str, ts: int) -> list[dict[str, Any]]:
    return [
        {"__typename": "ExecutionStepStartEvent", "runId": run_id, "message": "start",
         "timestamp": str(ts), "level": "DEBUG", "stepKey": "fetch[3]",
         "eventType": "STEP_START"},
        {
            "__typename": "ExecutionStepFailureEvent",
            "runId": run_id,
            "message": "Execution of step failed.",
            "timestamp": str(ts + 1000),
            "level": "ERROR",
            "stepKey": "fetch[3]",
            "eventType": "STEP_FAILURE",
            "error": {
                "className": "DagsterExecutionStepExecutionError",
                "message": "Error occurred while executing op",
                "stack": [],
                "cause": {
                    "className": "httpx.HTTPStatusError",
                    "message": "Client error '429' for url 'https://x/y?serviceKey=SECRET123'",
                    "stack": [
                        '  File "/app/src/kortravelmap/providers/kma.py", line 10, '
                        "in fetch_forecast\n"
                    ],
                    "cause": None,
                },
            },
        },
    ]


@dataclass
class Telegram:
    sent: list[str] = field(default_factory=list)
    status: int = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.sent.append(body["text"])
        if self.status != 200:
            return httpx.Response(self.status, json={"ok": False})
        return httpx.Response(200, json={"ok": True, "result": {}})


@pytest.fixture
async def runtime_engine(api_runtime_engine: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    engine = make_async_engine(api_runtime_engine.url.render_as_string(hide_password=False))
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def clean_ops(migrated_engine: AsyncEngine) -> AsyncIterator[None]:
    async def wipe() -> None:
        async with migrated_engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE ops.ops_run_summary, ops.ops_failure_signature, "
                    "ops.ops_failure_occurrence, ops.ops_alert_delivery, ops.ops_bridge_run"
                )
            )
            await conn.execute(text("DELETE FROM ops.ops_action WHERE state = 'in_progress'"))
            await conn.execute(
                text("UPDATE ops.ops_bridge_state SET runs_updated_after = NULL WHERE id = 1")
            )

    await wipe()
    yield
    await wipe()


Builder = Callable[..., tuple[MapOpsBridge, FakeDagster, Telegram]]


@pytest.fixture
async def make_bridge(runtime_engine: AsyncEngine) -> AsyncIterator[Builder]:
    created: list[tuple[MapOpsBridge, httpx.AsyncClient, httpx.AsyncClient, AsyncEngine]] = []

    def build(*, telegram_enabled: bool = True) -> tuple[MapOpsBridge, FakeDagster, Telegram]:
        dagster, telegram = FakeDagster(), Telegram()
        client = httpx.AsyncClient(transport=httpx.MockTransport(dagster.handler))
        tg_client = httpx.AsyncClient(transport=httpx.MockTransport(telegram.handler))
        graphql = MapDagsterGraphQL(
            client, "http://dagster.test/graphql", location=LOCATION, repository=REPOSITORY
        )
        alerter = TelegramAlerter(
            tg_client,
            bot_token="123:abc" if telegram_enabled else None,
            chat_id="-5000" if telegram_enabled else None,
        )
        leader = leader_engine_for(
            runtime_engine.url.render_as_string(hide_password=False)
        )
        bridge = MapOpsBridge(
            engine=runtime_engine,
            leader_engine=leader,
            graphql=graphql,
            dispatcher=AlertDispatcher(runtime_engine, alerter),
            catalog_interval_seconds=3600,
        )
        created.append((bridge, client, tg_client, leader))
        return bridge, dagster, telegram

    try:
        yield build
    finally:
        for bridge, client, tg_client, leader in created:
            await bridge.bridge.step_down()
            await client.aclose()
            await tg_client.aclose()
            await leader.dispose()


async def _events(engine: AsyncEngine, topic: str, key_prefix: str = "") -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT kind, key, data FROM ops.ops_event WHERE topic = :t "
                    "AND key LIKE :k ORDER BY seq"
                ),
                {"t": topic, "k": key_prefix + "%"},
            )
        ).all()
    return [{"kind": r[0], "key": r[1], "data": r[2]} for r in rows]


async def test_bridge_epoch_loss_rolls_back_the_cycle(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None
) -> None:
    """잠금을 쥔 채 epoch를 잃은 옛 leader는 이벤트·요약을 하나도 쓰지 못한다(fencing)."""
    bridge, dagster, _telegram = make_bridge()
    run_id = str(uuid.uuid4())
    assert await bridge.cycle() is not None  # leader 획득·빈 주기
    epoch = bridge.bridge.epoch
    dagster.add_run(run_id, "SUCCESS", update=9_999_999_999.0)
    async with migrated_engine.begin() as conn:  # 다른 leader가 epoch를 올렸다
        await conn.execute(text("UPDATE ops.ops_bridge_state SET epoch = epoch + 1 WHERE id = 1"))
    with pytest.raises(Fenced):
        await bridge.cycle()
    assert bridge.bridge.epoch is None  # 내려놓았다
    assert await _events(migrated_engine, "dagster.run", run_id) == []
    async with migrated_engine.connect() as conn:
        summary = (
            await conn.execute(
                text("SELECT count(*) FROM ops.ops_run_summary WHERE run_id = :r"), {"r": run_id}
            )
        ).scalar_one()
    assert summary == 0
    assert epoch is not None
    # 다시 leader가 되면 같은 run을 처음부터 끝낸다(cursor도 전진하지 않았다).
    assert await bridge.cycle() is not None
    assert [e["data"]["status"] for e in await _events(migrated_engine, "dagster.run", run_id)] == [
        "SUCCESS"
    ]


async def test_overlapped_reads_are_deduplicated_and_failure_alerts_once(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None
) -> None:
    """겹쳐 읽기로 같은 run·step을 두 번 읽어도 이벤트는 한 번, 실패 서명·발생·경보도 한 번."""
    bridge, dagster, telegram = make_bridge()
    run_id = str(uuid.uuid4())
    dagster.add_run(
        run_id,
        "FAILURE",
        update=9_999_999_000.0,
        tags={"dagster/failure_reason": "STEP_FAILURE", "dagster/schedule_name": "hourly"},
        events=_step_failure(run_id, 1_765_000_000_000),
    )
    assert await bridge.cycle() is not None
    assert await bridge.cycle() is not None  # 같은 창(updatedAfter − 30초)을 다시 읽는다
    assert dagster.event_reads == [(run_id, None)]  # 완료 콜백에서는 재조회하지 않는다.
    runs = await _events(migrated_engine, "dagster.run", run_id)
    assert [e["data"]["status"] for e in runs] == ["FAILURE"]
    steps = await _events(migrated_engine, "dagster.step", run_id)
    assert [e["kind"] for e in steps] == ["step.step_start", "step.step_failure"]
    async with migrated_engine.connect() as conn:
        summary = (
            await conn.execute(
                text(
                    "SELECT status, trigger_kind, trigger_name, signature "
                    "FROM ops.ops_run_summary WHERE run_id = :r"
                ),
                {"r": run_id},
            )
        ).one()
        signature = (
            await conn.execute(
                text(
                    "SELECT signature, kind, count_total, state, sample_message, components "
                    "FROM ops.ops_failure_signature"
                )
            )
        ).one()
        delivery = (
            await conn.execute(
                text("SELECT status, attempts, run_id FROM ops.ops_alert_delivery")
            )
        ).one()
    assert summary[0] == "FAILURE"
    assert summary[1:3] == ("schedule", "hourly")
    assert summary[3] == signature[0]
    assert signature[0].startswith("v1:")
    assert signature[1:4] == ("v1", 1, "open")
    assert "SECRET123" not in (signature[4] or "")
    assert signature[5]["root_error_class"] == "httpx.HTTPStatusError"
    assert signature[5]["app_frame"] == "kortravelmap.providers.kma:fetch_forecast"
    assert signature[5]["step_key_normalized"] == "fetch"
    assert delivery == ("sent", 1, run_id)
    [message] = telegram.sent
    assert message.splitlines()[0] == f"[map] {JOB} {signature[0]}"
    assert "SECRET123" not in message
    statuses = [
        e["data"].get("delivery", {}).get("status")
        for e in await _events(migrated_engine, "failure.signature", signature[0])
    ]
    assert statuses == ["pending", "sent"]


async def test_alert_rules_recurrence_resolve_and_retry(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None
) -> None:
    """open 재발은 경보 없음 → 성공이 resolve → 1시간 지난 재발은 다시 경보. 전송 실패는 sweeper가
    재시도."""
    bridge, dagster, telegram = make_bridge()
    base = 9_999_990_000.0
    tags = {"dagster/failure_reason": "STEP_FAILURE"}
    first, second, ok, third = (str(uuid.uuid4()) for _ in range(4))
    dagster.add_run(first, "FAILURE", update=base, tags=tags, events=_step_failure(first, 1))
    await bridge.cycle()
    dagster.add_run(second, "FAILURE", update=base + 10, tags=tags, events=_step_failure(second, 2))
    await bridge.cycle()
    async with migrated_engine.connect() as conn:
        deliveries = (
            await conn.execute(text("SELECT run_id FROM ops.ops_alert_delivery"))
        ).scalars().all()
        count = (
            await conn.execute(text("SELECT count_total FROM ops.ops_failure_signature"))
        ).scalar_one()
    assert deliveries == [first]  # open 재발은 묶는다
    assert count == 2
    dagster.add_run(ok, "SUCCESS", update=base + 20)
    await bridge.cycle()
    async with migrated_engine.begin() as conn:
        state = (
            await conn.execute(text("SELECT state FROM ops.ops_failure_signature"))
        ).scalar_one()
        assert state == "resolved"
        # 1시간 coalescing 창을 지난 것으로 둔다.
        await conn.execute(
            text("UPDATE ops.ops_failure_signature SET last_alert_at = now() - interval '2 hours'")
        )
    telegram.status = 500
    dagster.add_run(third, "FAILURE", update=base + 30, tags=tags, events=_step_failure(third, 3))
    await bridge.cycle()
    async with migrated_engine.begin() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT status, attempts, error_code, next_attempt_at IS NOT NULL "
                    "FROM ops.ops_alert_delivery WHERE run_id = :r"
                ),
                {"r": third},
            )
        ).one()
        assert row == ("failed", 1, "HTTP_500", True)
        await conn.execute(
            text(
                "UPDATE ops.ops_alert_delivery SET next_attempt_at = now() - interval '1 second' "
                "WHERE run_id = :r"
            ),
            {"r": third},
        )
    telegram.status = 200
    assert await bridge.dispatcher.sweep() == 1
    async with migrated_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT status, attempts, error_code FROM ops.ops_alert_delivery "
                    "WHERE run_id = :r"
                ),
                {"r": third},
            )
        ).one()
        state = (
            await conn.execute(text("SELECT state FROM ops.ops_failure_signature"))
        ).scalar_one()
    assert row == ("sent", 2, None)
    assert state == "open"


async def test_late_processed_failure_after_success_stays_resolved(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None
) -> None:
    """한 주기에 같은 job의 실패(먼저 끝남)·성공(뒤에 끝남)이 같이 오면 common 브리지는 최신부터
    콜백한다 — 성공이 먼저 기록돼도 옛 실패가 서명을 다시 열거나 알리지 않는다(리뷰 M1)."""
    bridge, dagster, telegram = make_bridge()
    base = 9_999_970_000.0
    failed, ok = str(uuid.uuid4()), str(uuid.uuid4())
    # Dagster runsOrError는 최신 run부터 준다 — 뒤에 끝난 성공이 먼저 콜백된다.
    dagster.add_run(ok, "SUCCESS", update=base + 60)
    dagster.add_run(failed, "FAILURE", update=base, tags={"dagster/failure_reason": "STEP_FAILURE"},
                    events=_step_failure(failed, 5))
    await bridge.cycle()
    async with migrated_engine.connect() as conn:
        sig = (
            await conn.execute(
                text("SELECT state, count_total, last_run_id FROM ops.ops_failure_signature")
            )
        ).one()
        deliveries = (
            await conn.execute(text("SELECT count(*) FROM ops.ops_alert_delivery"))
        ).scalar_one()
    assert sig == ("resolved", 1, failed)
    assert deliveries == 0
    assert telegram.sent == []


async def _seed_unfinished(engine: AsyncEngine, run_id: str, status: str = "STARTED") -> None:
    """옛 leader가 일부 쪽까지만 읽은 원장 행을 만든다."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO ops.ops_bridge_run (run_id, job_key, status, update_time, "
                "log_cursor, finished, updated_at) VALUES (:r, :j, :status, 1.0, "
                "'opaque-cursor', false, now())"
            ),
            {"r": run_id, "j": f"{LOCATION}:{JOB}", "status": status},
        )


async def test_failover_prepares_failure_detail_before_recording(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None
) -> None:
    """빈 캐시는 같은 주기에서 처음부터 복구하고, 검증한 결과만 한 번 기록한다."""
    bridge, dagster, _telegram = make_bridge()
    run_id = str(uuid.uuid4())
    assert await bridge.cycle() is not None  # leader
    await _seed_unfinished(migrated_engine, run_id)
    dagster.add_run(run_id, "FAILURE", update=9_999_960_000.0,
                    tags={"dagster/failure_reason": "STEP_FAILURE"},
                    events=_step_failure(run_id, 9))
    assert await bridge.cycle() is not None
    assert dagster.event_reads == [(run_id, "opaque-cursor"), (run_id, None)]
    async with migrated_engine.connect() as conn:
        comp = (
            await conn.execute(text("SELECT components FROM ops.ops_failure_signature"))
        ).scalar_one()
    assert comp["app_frame"] == "kortravelmap.providers.kma:fetch_forecast"


@pytest.mark.parametrize("missing", [True, False])
async def test_unverified_event_defers_only_its_run_and_retries_the_same_window(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None, missing: bool,
) -> None:
    bridge, dagster, telegram = make_bridge()
    bad, good = str(uuid.uuid4()), str(uuid.uuid4())
    mixed = _step_failure(bad, 1)
    if missing:
        del mixed[-1]["runId"]
    else:
        mixed[-1]["runId"] = good
    dagster.add_run(bad, "FAILURE", update=9_999_900_000.0, events=mixed)
    dagster.add_run(good, "SUCCESS", update=9_999_901_000.0)
    dagster.runs[good]["jobName"] = "other_job"  # 같은 작업의 후속 성공은 이전 실패를 해소한다.

    stats = await bridge.cycle()
    assert stats is not None
    assert stats.run_ids == [good]
    assert stats.finished == 1
    assert bridge.graphql.observation(bad) is None
    assert not await _events(migrated_engine, "dagster.run", bad)
    assert not await _events(migrated_engine, "dagster.step", bad)
    async with migrated_engine.connect() as conn:
        assert (await conn.scalars(text("SELECT run_id FROM ops.ops_bridge_run"))).all() == [good]
        assert (await conn.scalars(text("SELECT run_id FROM ops.ops_run_summary"))).all() == [good]
    assert not telegram.sent

    dagster.events[bad] = _step_failure(bad, 1)
    stats = await bridge.cycle()
    assert stats is not None
    assert stats.run_ids == [bad]
    assert stats.finished == 1
    assert len(await _events(migrated_engine, "dagster.run", good)) == 1
    assert len(await _events(migrated_engine, "dagster.run", bad)) == 1
    assert len(telegram.sent) == 1


@pytest.mark.parametrize("mismatch", ["run_id", "missing", "cursor"])
async def test_inconsistent_replay_never_finishes_from_partial_cache(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None, mismatch: str,
) -> None:
    """원장 복구 때 처음부터 읽은 결과가 다르면 반복해도 옛 위치와 미완료 상태를 보존한다."""
    bridge, dagster, telegram = make_bridge()
    bad, good = str(uuid.uuid4()), str(uuid.uuid4())
    await _seed_unfinished(migrated_engine, bad)
    dagster.add_run(bad, "FAILURE", update=9_999_900_000.0, events=_step_failure(bad, 1))
    dagster.add_run(good, "SUCCESS", update=9_999_901_000.0)
    dagster.runs[good]["jobName"] = "other_job"  # 같은 작업의 후속 성공은 이전 실패를 해소한다.

    def inconsistent_page(run_id: str, after: str | None) -> dict[str, Any]:
        if run_id != bad or after is not None:
            return {}
        events = _step_failure(good if mismatch == "run_id" else bad, 1)
        if mismatch == "missing":
            del events[-1]["runId"]
        return {
            "__typename": "EventConnection", "hasMore": False, "events": events,
            "cursor": "drift" if mismatch == "cursor" else _cursor(2),
        }

    dagster.event_page = inconsistent_page
    for _ in range(4):
        assert await bridge.cycle() is not None
    assert len(await _events(migrated_engine, "dagster.run", good)) == 1
    assert not await _events(migrated_engine, "dagster.run", bad)
    assert not await _events(migrated_engine, "dagster.step", bad)
    assert not telegram.sent
    async with migrated_engine.connect() as conn:
        assert (await conn.execute(text(
            "SELECT status, log_cursor, finished FROM ops.ops_bridge_run WHERE run_id = :r"
        ), {"r": bad})).one() == ("STARTED", "opaque-cursor", False)
        assert (await conn.scalars(text("SELECT run_id FROM ops.ops_run_summary"))).all() == [good]
        assert not (await conn.execute(text("SELECT 1 FROM ops.ops_failure_signature"))).first()

    dagster.event_page = None
    stats = await bridge.cycle()
    assert stats is not None
    assert stats.run_ids == [bad]
    assert stats.finished == 1
    assert len(telegram.sent) == 1


async def test_failure_replay_resumes_beyond_one_hundred_thousand_events(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None,
) -> None:
    """원장 꼬리는 매 주기 다시 읽되, 상세는 200쪽 상한 이후 201쪽부터 이어 간다."""
    bridge, dagster, telegram = make_bridge()
    run_id = str(uuid.uuid4())
    await _seed_unfinished(migrated_engine, run_id)
    dagster.add_run(run_id, "FAILURE", update=9_999_900_000.0)

    def event_page(owner: str, after: str | None) -> dict[str, Any]:
        assert owner == run_id
        end = {"__typename": "EventConnection", "hasMore": False, "cursor": "end"}
        if after in {"opaque-cursor", "100000"}:
            return {**end, "events": [{"runId": owner, "message": "last"}]}
        offset = int(after or 0)
        events = [{"runId": owner, "message": "progress"}] * 500
        if not offset:
            events[:2] = _step_failure(owner, 1)
        return {
            "__typename": "EventConnection", "hasMore": True,
            "cursor": str(offset + len(events)), "events": events,
        }

    dagster.event_page = event_page
    first = await bridge.cycle()
    assert first is not None
    assert not first.run_ids
    assert not telegram.sent
    async with migrated_engine.connect() as conn:
        assert (await conn.execute(text(
            "SELECT log_cursor, finished FROM ops.ops_bridge_run WHERE run_id = :r"
        ), {"r": run_id})).one() == ("opaque-cursor", False)
    second = await bridge.cycle()
    assert second is not None
    assert second.finished == 1
    assert [after for _, after in dagster.event_reads] == [
        "opaque-cursor", None, *(str(i) for i in range(500, 100_000, 500)),
        "opaque-cursor", "100000",
    ]
    async with migrated_engine.connect() as conn:
        assert (await conn.execute(text(
            "SELECT log_cursor, finished FROM ops.ops_bridge_run WHERE run_id = :r"
        ), {"r": run_id})).one() == ("end", True)
        components = (await conn.execute(
            text("SELECT components FROM ops.ops_failure_signature")
        )).scalar_one()
    assert components["app_frame"] == "kortravelmap.providers.kma:fetch_forecast"
    assert len(telegram.sent) == 1


async def test_stored_run_with_foreign_tags_never_falls_back_to_manual(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None,
) -> None:
    """목록에서 빠진 미완료 실행도 상세의 저장소가 다르면 성공으로 확정하지 않는다."""
    bridge, dagster, _telegram = make_bridge()
    run_id = str(uuid.uuid4())
    await _seed_unfinished(migrated_engine, run_id, "SUCCESS")
    dagster.add_run(run_id, "SUCCESS", update=1.0, tags={"dagster/schedule_name": "hourly"})
    dagster.tag_runs[run_id] = {
        **dagster.runs[run_id],
        "repositoryOrigin": {"repositoryLocationName": LOCATION, "repositoryName": "other"},
    }
    for _ in range(2):
        stats = await bridge.cycle()
        assert stats is not None
        assert stats.run_ids == []
        assert bridge.graphql.observation(run_id) is None
    async with migrated_engine.connect() as conn:
        assert (await conn.execute(text(
            "SELECT log_cursor, finished FROM ops.ops_bridge_run WHERE run_id = :r"
        ), {"r": run_id})).one() == ("opaque-cursor", False)
        assert not (await conn.execute(text("SELECT 1 FROM ops.ops_run_summary"))).first()

    dagster.tag_runs.clear()
    stats = await bridge.cycle()
    assert stats is not None
    assert stats.finished == 1
    async with migrated_engine.connect() as conn:
        assert (await conn.execute(text(
            "SELECT trigger_kind, trigger_name FROM ops.ops_run_summary WHERE run_id = :r"
        ), {"r": run_id})).one() == ("schedule", "hourly")


async def test_alerts_disabled_without_secrets_and_catalog_scope(
    make_bridge: Builder, migrated_engine: AsyncEngine, clean_ops: None
) -> None:
    bridge, dagster, telegram = make_bridge(telegram_enabled=False)
    run_id = str(uuid.uuid4())
    dagster.add_run(run_id, "FAILURE", update=9_999_980_000.0,
                    tags={"dagster/failure_reason": "RUN_WORKER_RESTART"})
    await bridge.cycle()  # 첫 주기가 60초 작업(catalog·sweeper)도 돈다
    assert await bridge.poll_catalog() == 0  # 바뀐 것만 낸다
    async with migrated_engine.connect() as conn:
        delivery = (await conn.execute(text("SELECT status FROM ops.ops_alert_delivery"))).one()
        sig = (
            await conn.execute(text("SELECT signature, kind FROM ops.ops_failure_signature"))
        ).one()
    assert delivery == ("disabled",)
    assert sig == ("infra:RUN_WORKER_RESTART", "infra")
    assert telegram.sent == []
    # 새 leader 브리지는 첫 주기에 전체 상태를 한 번 낸다(앞 시험 것도 있어 마지막만 본다).
    schedules = await _events(migrated_engine, "dagster.schedule", "feature_sync_hourly")
    assert schedules[-1]["data"]["flags"]["override"] is True
    locations = {e["key"] for e in await _events(migrated_engine, "dagster.location")}
    assert locations == {LOCATION}  # 다른 앱 위치는 내지 않는다(scope)


# 동작 ---------------------------------------------------------------------
@pytest.fixture
async def action_service(
    runtime_engine: AsyncEngine,
) -> AsyncIterator[tuple[OpsActionService, FakeDagster]]:
    dagster = FakeDagster()
    client = httpx.AsyncClient(transport=httpx.MockTransport(dagster.handler))
    graphql = MapDagsterGraphQL(
        client, "http://dagster.test/graphql", location=LOCATION, repository=REPOSITORY
    )
    service = OpsActionService(
        store=ActionStore(runtime_engine, MAP_LEDGER, fingerprint_key=b"k" * 32),
        engine=runtime_engine,
        graphql=graphql,
        settings=ApiSettings.model_construct(ops_launchable_jobs=[]),
        http_client=client,
    )
    try:
        yield service, dagster
    finally:
        await client.aclose()


ADMIN = ActionPrincipal(actor="admin-1", can_operate=True, can_destructive=True)


async def _seed_signature(engine: AsyncEngine, signature: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO ops.ops_failure_signature (signature, kind, job_key, components, "
                "first_seen_at, last_seen_at, last_run_id) VALUES (:s, 'v1', 'loc:job', '{}', "
                "now(), now(), 'r')"
            ),
            {"s": signature},
        )


async def test_action_replay_mismatch_and_in_progress(
    action_service: tuple[OpsActionService, FakeDagster],
    migrated_engine: AsyncEngine,
    clean_ops: None,
) -> None:
    service, _dagster = action_service
    signature = "v1:" + uuid.uuid4().hex[:12]
    await _seed_signature(migrated_engine, signature)
    key = str(uuid.uuid4())
    req = OpsActionRequest(
        action="failure.ack",
        target=OpsActionTarget(kind="failure", id=signature),
        params={"memo": "한도 초과 — 내일 0시 재개 Bearer abc.def"},
    )
    first = await service.submit(principal=ADMIN, idempotency_key=key, req=req, request_id="r1")
    assert first.status_code == 200
    assert first.body["data"]["result"] == "accepted"
    replay = await service.submit(principal=ADMIN, idempotency_key=key, req=req, request_id="r2")
    assert replay.status_code == 200
    assert replay.headers == {"Idempotency-Replayed": "true"}
    assert replay.body["data"]["action_id"] == key
    other = OpsActionRequest(
        action="failure.unmute", target=OpsActionTarget(kind="failure", id=signature)
    )
    mismatch = await service.submit(
        principal=ADMIN, idempotency_key=key, req=other, request_id="r3"
    )
    assert (mismatch.status_code, mismatch.body["code"]) == (409, "IDEMPOTENCY_KEY_MISMATCH")
    # 다른 actor에게는 보이지 않는다.
    stranger = ActionPrincipal(actor="admin-2", can_operate=True, can_destructive=True)
    hidden = await service.get(principal=stranger, action_id=key, request_id="r4")
    assert hidden.status_code == 404
    # 진행 중(lease 안) 같은 키 → 409 IDEMPOTENCY_IN_PROGRESS.
    busy = str(uuid.uuid4())
    begun = await service.store.begin(
        actor=ADMIN.actor, action_id=busy, body=other.model_dump(mode="json"), tier=0
    )
    assert begun.kind == "new"
    conflict = await service.submit(principal=ADMIN, idempotency_key=busy, req=other,
                                    request_id="r5")
    assert (conflict.status_code, conflict.body["code"]) == (409, "IDEMPOTENCY_IN_PROGRESS")
    async with migrated_engine.connect() as conn:
        memo = (
            await conn.execute(
                text("SELECT ack_memo, state FROM ops.ops_failure_signature WHERE signature = :s"),
                {"s": signature},
            )
        ).one()
        actions = (
            await conn.execute(
                text("SELECT count(*) FROM ops.ops_event WHERE topic = 'action' AND key = :k"),
                {"k": f"{ADMIN.actor}:{key}"},
            )
        ).scalar_one()
    assert memo[1] == "acked"
    assert "abc.def" not in memo[0]
    assert actions == 1


async def test_rejected_is_not_stored_and_unknown_recovers(
    action_service: tuple[OpsActionService, FakeDagster],
    migrated_engine: AsyncEngine,
    clean_ops: None,
) -> None:
    service, dagster = action_service
    run_id = str(uuid.uuid4())
    dagster.add_run(run_id, "STARTED", update=1.0)
    key = str(uuid.uuid4())
    no_reason = OpsActionRequest(action="run.cancel", target=OpsActionTarget(kind="run", id=run_id))
    rejected = await service.submit(principal=ADMIN, idempotency_key=key, req=no_reason,
                                    request_id="r1")
    assert (rejected.status_code, rejected.body["code"]) == (422, "REASON_REQUIRED")
    assert await service.store.get(ADMIN.actor, key) is None  # 저장하지 않는다
    req = OpsActionRequest(
        action="run.cancel",
        target=OpsActionTarget(kind="run", id=run_id),
        reason="상위 장애로 중단",
    )
    dagster.unavailable = True
    unknown = await service.submit(principal=ADMIN, idempotency_key=key, req=req, request_id="r2")
    assert unknown.status_code == 202
    assert unknown.body["data"]["result"] == "unknown"
    view = await service.get(principal=ADMIN, action_id=key, request_id="r3")
    assert view.body["data"]["result"] == "unknown"
    assert view.body["data"]["observed"] == {"source": "dagster", "status": "unavailable"}
    # recover는 역할을 그 시점에 다시 본다.
    demoted = ActionPrincipal(actor=ADMIN.actor, can_operate=True, can_destructive=False)
    forbidden = await service.recover(principal=demoted, action_id=key, request_id="r4",
                                      confirm_text=None)
    assert (forbidden.status_code, forbidden.body["code"]) == (404, "ACTION_NOT_FOUND")
    dagster.unavailable = False
    recovered = await service.recover(principal=ADMIN, action_id=key, request_id="r5",
                                      confirm_text=None)
    assert recovered.status_code == 202
    assert recovered.body["data"]["result"] == "accepted"
    record = await service.store.get(ADMIN.actor, key)
    assert record is not None
    assert (record.result, record.attempt, record.recovered_request_id) == ("accepted", 2, "r5")


async def test_expired_lease_becomes_unknown(
    action_service: tuple[OpsActionService, FakeDagster],
    migrated_engine: AsyncEngine,
    clean_ops: None,
) -> None:
    service, _dagster = action_service
    signature = "v1:" + uuid.uuid4().hex[:12]
    await _seed_signature(migrated_engine, signature)
    key = str(uuid.uuid4())
    req = OpsActionRequest(
        action="failure.unmute", target=OpsActionTarget(kind="failure", id=signature)
    )
    begun = await service.store.begin(
        actor=ADMIN.actor, action_id=key, body=req.model_dump(mode="json"), tier=0
    )
    assert begun.kind == "new"
    async with migrated_engine.begin() as conn:  # 처리하던 프로세스가 죽었다
        await conn.execute(
            text(
                "UPDATE ops.ops_action SET lease_until = now() - interval '1 second' "
                "WHERE action_id = CAST(:k AS uuid)"
            ),
            {"k": key},
        )
    view = await service.get(principal=ADMIN, action_id=key, request_id="r1")
    assert view.body["data"]["result"] == "unknown"
    recovered = await service.recover(principal=ADMIN, action_id=key, request_id="r2",
                                      confirm_text=None)
    assert recovered.body["data"]["result"] == "unchanged"  # 음소거가 아니었다


async def test_unknown_is_resolved_by_requery_and_recover_requeries_first(
    action_service: tuple[OpsActionService, FakeDagster],
    migrated_engine: AsyncEngine,
    clean_ops: None,
) -> None:
    """common dev10 ``resolve_unknown`` — 응답을 잃었지만 효과가 난 동작은 "결과 확인"(GET)이
    상위를 다시 조회해 다시 실행하지 않고 확정한다(시도·토큰 그대로, ``resolved_by = requery``,
    원장 ``action`` 이벤트 ``data.resolution = requery``). recover도 먼저 재조회한다."""
    service, dagster = action_service
    run_id = str(uuid.uuid4())
    dagster.add_run(run_id, "STARTED", update=1.0)
    req = OpsActionRequest(
        action="run.cancel",
        target=OpsActionTarget(kind="run", id=run_id),
        reason="상위 장애로 중단",
    )
    key = str(uuid.uuid4())
    dagster.unavailable = True
    unknown = await service.submit(principal=ADMIN, idempotency_key=key, req=req, request_id="r1")
    assert unknown.body["data"]["result"] == "unknown"
    dagster.unavailable = False
    dagster.runs[run_id]["status"] = "CANCELING"  # 첫 요청이 닿았다 — 응답만 잃었다
    view = await service.get(principal=ADMIN, action_id=key, request_id="r2")
    data = view.body["data"]
    assert (data["result"], data["http_status"], data["resolved_by"], data["attempt"]) == (
        "accepted", 202, "requery", 1,
    )
    assert "KtOpsTerminateRun" not in dagster.calls
    async with migrated_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT result, attempt, resolved_by, resolved_request_id, "
                    "recovered_request_id FROM ops.ops_action WHERE action_id = CAST(:k AS uuid)"
                ),
                {"k": key},
            )
        ).one()
        resolution = (
            await conn.execute(
                text(
                    "SELECT data->>'resolution', data->>'result' FROM ops.ops_event "
                    "WHERE topic = 'action' AND key = :k ORDER BY seq DESC LIMIT 1"
                ),
                {"k": f"{ADMIN.actor}:{key}"},
            )
        ).one()
    assert tuple(row) == ("accepted", 1, "requery", "r2", None)
    assert tuple(resolution) == ("requery", "accepted")
    late = await service.recover(principal=ADMIN, action_id=key, request_id="r3",
                                 confirm_text=None)
    assert (late.status_code, late.body["code"]) == (409, "ACTION_NOT_UNKNOWN")

    # recover — 취소되지 않고 끝난 run은 다시 보내지 않고 blocked(NOT_RUNNING)로 확정한다.
    finished = str(uuid.uuid4())
    dagster.add_run(finished, "STARTED", update=2.0)
    other = OpsActionRequest(
        action="run.cancel",
        target=OpsActionTarget(kind="run", id=finished),
        reason="상위 장애로 중단",
    )
    other_key = str(uuid.uuid4())
    dagster.unavailable = True
    await service.submit(principal=ADMIN, idempotency_key=other_key, req=other, request_id="r4")
    dagster.unavailable = False
    dagster.runs[finished]["status"] = "SUCCESS"
    blocked = await service.recover(principal=ADMIN, action_id=other_key, request_id="r5",
                                    confirm_text=None)
    assert (blocked.status_code, blocked.body["code"], blocked.body["result"]) == (
        409, "NOT_RUNNING", "blocked",
    )
    record = await service.store.get(ADMIN.actor, other_key)
    assert record is not None
    assert (record.result, record.attempt, record.resolved_by) == ("blocked", 1, "requery")
    assert "KtOpsTerminateRun" not in dagster.calls


async def test_maintenance_login_purges_ops_action_with_expired_attempts(
    migrated_engine: AsyncEngine,
    dagster_runtime_engine: AsyncEngine,
) -> None:
    """정비 LOGIN(``ktm_feature_service`` — Dagster 보존 job의 DSN)으로 common dev10
    ``purge_older_than``이 ``ops_action``을 지운다.

    보존 기간을 넘기고 lease도 끝난 ``in_progress``는 먼저 ``unknown``으로 확정한 뒤 완료 행과 함께
    지우고(감사 보호 trigger가 막지 않는다), 아직 lease 안인 행과 보존 기간 안의 행은 남긴다.
    """
    from datetime import timedelta

    from kortravelcommon.ops.purge import purge_older_than

    actor = "purge-" + uuid.uuid4().hex[:8]
    rows = {
        "old_done": ("done", "accepted", 200, None, "now() - interval '401 days'"),
        "old_expired": ("in_progress", None, None, "now() - interval '1 hour'",
                        "now() - interval '401 days'"),
        "old_leased": ("in_progress", None, None, "now() + interval '1 hour'",
                       "now() - interval '401 days'"),
        "recent_done": ("done", "unchanged", 200, None, "now()"),
    }
    ids = {name: str(uuid.uuid4()) for name in rows}
    async with migrated_engine.begin() as conn:
        for name, (state, result, status, lease, created) in rows.items():
            await conn.execute(
                text(
                    "INSERT INTO ops.ops_action (actor, action_id, action, target_kind, "
                    "target_id, tier, request_fingerprint, state, result, http_status, "
                    "lease_until, attempt_token, created_at, updated_at) VALUES (:actor, "
                    "CAST(:aid AS uuid), 'failure.ack', 'failure', 'v1:x', 0, 'fp', :state, "
                    f":result, :status, {lease or 'NULL'}, "
                    f"{'gen_random_uuid()' if state == 'in_progress' else 'NULL'}, "
                    f"{created}, {created})"
                ),
                {"actor": actor, "aid": ids[name], "state": state, "result": result,
                 "status": status},
            )
    try:
        deleted = await purge_older_than(
            dagster_runtime_engine, "ops.ops_action", "created_at", timedelta(days=400)
        )
        async with migrated_engine.connect() as conn:
            left = {
                str(r[0]): (r[1], r[2])
                for r in (
                    await conn.execute(
                        text(
                            "SELECT action_id::text, state, result FROM ops.ops_action "
                            "WHERE actor = :actor"
                        ),
                        {"actor": actor},
                    )
                ).all()
            }
        assert deleted >= 2
        assert left == {
            ids["old_leased"]: ("in_progress", None),
            ids["recent_done"]: ("done", "unchanged"),
        }
    finally:
        # lease 안의 첫 시도와 완료 행은 지울 수 있다(감사 보호 trigger의 허용 범위).
        async with migrated_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM ops.ops_action WHERE actor = :actor"), {"actor": actor}
            )
