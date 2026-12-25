"""Map Dagster 브리지 — API 프로세스 lifespan task(설계 §6.1, common ``ops.dagster_bridge``).

common :class:`~kortravelcommon.ops.dagster_bridge.DagsterBridge`가 leader 선출(전용 NullPool 연결의
``pg_try_advisory_lock(1263816012, 2)``)·epoch fencing·겹쳐 읽기·dedupe·적응 주기(진행 중 2초/없으면
5초)와 ``dagster.run``·``dagster.step`` 이벤트를 맡는다. Map이 붙이는 것은 다음이다.

- **run 종료 콜백**(같은 fenced transaction): ``ops_run_summary`` upsert, 실패면 서명·발생·
  ``failure.signature``·경보 ``pending``(:func:`kortravelmap.api.ops_failures.record_run_finished`).
- **commit 뒤 경보 전송**: 콜백이 모은 전달 키를 cycle이 끝난 뒤 보낸다(fencing으로
  rollback된 cycle의 키는 버린다 — 다음 leader가 같은 run을 다시 끝낸다).
- **60초 주기**(leader만): ``dagster.schedule``·``dagster.sensor``·``dagster.location`` 상태를 읽어
  바뀐 것만 내고, ``dependency.health``(Dagster)를 상태가 바뀔 때만 낸다. 경보 sweeper도 이 주기다.
  이 쓰기들도 ``ops_bridge_state.epoch = 내 epoch`` 검사를 첫 문장으로 하는 transaction이다.

프로세스마다 하나를 띄우고(``KOR_TRAVEL_MAP_API_OPS_BRIDGE_ENABLED``) leader 하나만 쓴다.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import socket
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

import httpx
from kortravelcommon.backoff import bridge_backoff
from kortravelcommon.ops.action_store import ActionStore
from kortravelcommon.ops.dagster_bridge import DagsterBridge, DagsterUnavailable, Fenced
from kortravelcommon.ops.events import LedgerConfig, emit_events
from kortravelcommon.ops.models import to_kst_iso
from sqlalchemy import text

from kortravelmap.api.ops_dagster import RunObservation
from kortravelmap.api.ops_failures import (
    AlertDispatcher,
    DeliveryKey,
    record_run_finished,
)

if TYPE_CHECKING:
    from kortravelcommon.ops.dagster_bridge import BridgeRun, BridgeStats
    from kortravelcommon.ops.live import LiveHub
    from kortravelcommon.ops.resource_reader import ResourceReader
    from kortravelcommon.schedule_apply import ScheduleApplier
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

    from kortravelmap.api.ops_collections import MapCollections
    from kortravelmap.api.ops_dagster import MapDagsterGraphQL
    from kortravelmap.api.settings import ApiSettings

__all__ = [
    "MAP_LEDGER",
    "BridgeRuntime",
    "CatalogSnapshot",
    "MapOpsBridge",
    "leader_engine_for",
    "parse_catalog",
    "start_ops_bridge",
]

logger = logging.getLogger("kortravelmap.api.ops_bridge")

#: alembic 475와 같은 원장 설정(``LEDGER_NAMESPACE_KEY``·runtime·정비 역할). ``bridge_key=2``가
#: leader 잠금.
MAP_LEDGER: Final[LedgerConfig] = LedgerConfig(
    namespace_key=1263816012,
    runtime_roles=("ktm_feature_runtime",),
    maintenance_roles=("ktm_feature_service",),
)

_TERMINAL_FAILURE: Final[frozenset[str]] = frozenset({"FAILURE", "CANCELED"})


@dataclass
class CatalogSnapshot:
    """한 번 읽은 schedule·sensor·location 상태(이벤트 ``data`` 모양 그대로)."""

    schedules: dict[str, dict[str, Any]] = field(default_factory=dict)
    sensors: dict[str, dict[str, Any]] = field(default_factory=dict)
    locations: dict[str, dict[str, Any]] = field(default_factory=dict)
    repository_ok: bool = True


def _tick(raw: object) -> dict[str, Any] | None:
    ticks = raw if isinstance(raw, list) else []
    tick = ticks[0] if ticks and isinstance(ticks[0], dict) else None
    if tick is None:
        return None
    ts = tick.get("timestamp")
    run_ids = tick.get("runIds") if isinstance(tick.get("runIds"), list) else []
    error = tick.get("error") if isinstance(tick.get("error"), dict) else None
    return {
        "status": tick.get("status"),
        "at": to_kst_iso(datetime.fromtimestamp(float(ts), UTC)) if ts is not None else None,
        "run_id": str(run_ids[-1]) if run_ids else None,
        "error_code": (error or {}).get("className"),
    }


def _instigator(
    entry: dict[str, Any],
    state_key: str,
    *,
    schedule: bool,
    location: str,
    repository: str,
) -> dict[str, Any]:
    """``dagster.schedule``·``dagster.sensor`` 이벤트 ``data``(common ``OpsScheduleItem``의 부분).

    조작 상태 범위 ``(repository, code_location, kind, name)``를 함께 싣는다(common dev10 이관 —
    UI ``opsScheduleScope``가 이것으로 센서·스케줄을 구별하고, 없으면 ``SCOPE_UNKNOWN``으로 막는다).
    """
    raw_state = entry.get(state_key)
    state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
    status = state.get("status")
    default = entry.get("defaultStatus")
    data: dict[str, Any] = {
        "name": entry.get("name"),
        "kind": "schedule" if schedule else "sensor",
        "code_location": location,
        "repository": repository,
        "job_key": None,
        "status": status,
        "default_status": default,
        "flags": {"override": status is not None and default is not None and status != default,
                  "overdue": False},
        "holds": [],
        "last_tick": _tick(state.get("ticks")),
        "next_tick_at": None,
    }
    if schedule:
        job_name = entry.get("pipelineName")
        data["job_name"] = job_name
        if isinstance(job_name, str) and job_name:
            data["job_key"] = f"{location}:{job_name}"
        raw_future = entry.get("futureTicks")
        future: dict[str, Any] = raw_future if isinstance(raw_future, dict) else {}
        raw_results = future.get("results")
        results: list[Any] = raw_results if isinstance(raw_results, list) else []
        if results and isinstance(results[0], dict) and results[0].get("timestamp") is not None:
            data["next_tick_at"] = to_kst_iso(
                datetime.fromtimestamp(float(results[0]["timestamp"]), UTC)
            )
    fingerprint = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    data["src_ver"] = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:16]
    return data


def parse_catalog(data: dict[str, Any], *, location: str, repository: str) -> CatalogSnapshot:
    """``KtOpsCatalogStates`` 응답 → 스냅샷.

    location 항목을 **먼저** 읽는다 — 코드 위치 load 오류면 ``repositoryOrError``가 Repository가
    아니므로, 그때도 ``dagster.location``(load 오류)은 나가야 한다. 저장소를 못 읽으면
    ``repository_ok``가 거짓이고 schedule·sensor는 비어 있다(호출자는 직전 상태를 유지한다).
    """
    snapshot = CatalogSnapshot()
    workspace = data.get("workspaceOrError") or {}
    for entry in workspace.get("locationEntries") or []:
        if not isinstance(entry, dict) or entry.get("name") != location:
            continue  # 공용 instance: 다른 앱 위치는 보지 않는다(scope)
        load_error = entry.get("locationOrLoadError")
        error_code = (
            load_error.get("className")
            if isinstance(load_error, dict) and load_error.get("__typename") == "PythonError"
            else None
        )
        snapshot.locations[location] = {
            "name": location,
            "load_status": entry.get("loadStatus"),
            "error_code": error_code,
        }
    repo = data.get("repositoryOrError") or {}
    if repo.get("__typename") != "Repository":
        snapshot.repository_ok = False
        return snapshot
    for entry in repo.get("schedules") or []:
        if isinstance(entry, dict) and entry.get("name"):
            snapshot.schedules[str(entry["name"])] = _instigator(
                entry, "scheduleState", schedule=True, location=location, repository=repository
            )
    for entry in repo.get("sensors") or []:
        if isinstance(entry, dict) and entry.get("name"):
            snapshot.sensors[str(entry["name"])] = _instigator(
                entry, "sensorState", schedule=False, location=location, repository=repository
            )
    return snapshot


def _diff(
    topic: str, kind: str, before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    emits: list[dict[str, Any]] = []
    for name, data in after.items():
        if before.get(name) != data:
            emits.append({"topic": topic, "key": name, "kind": kind, "data": data})
    for name in before.keys() - after.keys():
        emits.append({"topic": topic, "key": name, "kind": f"{topic.split('.')[-1]}.removed",
                      "data": {"name": name, "status": None}})
    return emits


class MapOpsBridge:
    """common 브리지 + Map 콜백·주기 작업. :meth:`run`이 lifespan task다."""

    def __init__(
        self,
        *,
        engine: AsyncEngine,
        leader_engine: AsyncEngine,
        graphql: MapDagsterGraphQL,
        dispatcher: AlertDispatcher,
        hub: LiveHub | None = None,
        active_interval_seconds: float = 2.0,
        idle_interval_seconds: float = 5.0,
        catalog_interval_seconds: float = 60.0,
        leader_id: str | None = None,
        applier: ScheduleApplier | None = None,
    ) -> None:
        self.engine = engine
        self.graphql = graphql
        self.dispatcher = dispatcher
        self.applier = applier
        self.location = graphql.location
        self.catalog_interval = catalog_interval_seconds
        self.active_interval = active_interval_seconds
        self.idle_interval = idle_interval_seconds
        self.bridge = DagsterBridge(
            engine=engine,
            leader_engine=leader_engine,
            cfg=MAP_LEDGER,
            graphql=graphql,
            code_locations=(self.location,),
            repositories={self.location: graphql.repository},
            prepare_finished=self._prepare_finished,
            on_run_finished=self._on_run_finished,
            hub=hub,
            leader_id=leader_id or f"map-api-{socket.gethostname()}-{os.getpid()}",
            active_interval_seconds=active_interval_seconds,
            idle_interval_seconds=idle_interval_seconds,
        )
        self._pending: list[DeliveryKey] = []
        self._catalog: CatalogSnapshot | None = None
        self._catalog_epoch: int | None = None
        self._dependency: dict[str, str] = {}
        self._state_epoch: int | None = None
        self._next_periodic = 0.0

    async def _prepare_finished(self, run: BridgeRun, cursor: str | None) -> dict[str, Any] | None:
        """원장 잠금 전에 필요한 상세를 확정한다. 불완전한 실행만 다음 주기로 미룬다."""
        try:
            if run.status in _TERMINAL_FAILURE:
                observation = await self.graphql.ensure_observation(run.run_id)
                if not observation.complete or observation.cursor != cursor:
                    # 다음 주기의 일부 쪽만 붙여 서로 다른 이력을 완성하지 않는다.
                    observation.from_start = False
                    observation.complete = False
                    return None
            else:
                observation = await self.graphql.ensure_tags(run.run_id)
        except DagsterUnavailable:
            logger.warning("종료 상세 조회 실패로 실행 기록을 보류한다")
            return None
        # 이후 실행의 조회가 캐시를 갱신하거나 밀어내도 검증한 관찰만 기록한다.
        return {"observation": replace(observation, tags=dict(observation.tags))}

    async def _on_run_finished(self, db: AsyncConnection, run: BridgeRun) -> None:
        """같은 fenced transaction 안에서는 준비한 관찰만 쓰고 네트워크를 호출하지 않는다."""
        observation = (run.terminal_payload or {}).get("observation")
        if not isinstance(observation, RunObservation) or observation.run_id != run.run_id:
            raise RuntimeError("준비된 실행 관찰이 없습니다.")
        outcome = await record_run_finished(
            db, run, observation, alerts_enabled=self.dispatcher.alerter.enabled
        )
        if outcome.delivery is not None:
            self._pending.append(outcome.delivery)

    # 한 주기 ------------------------------------------------------------------
    async def cycle(self) -> BridgeStats | None:
        """leader면 브리지 한 주기 + commit 뒤 경보 전송 + (기한이면) 60초 작업."""
        self._pending = []
        stats = await self.bridge.poll_once()
        if stats is None:
            self._forget_leader_state()
            return None
        if self._state_epoch != self.bridge.epoch:
            # 새 epoch(이 프로세스가 다시 leader가 됨) — 옛 epoch에서 낸 상태를 믿지 않는다.
            self._forget_leader_state()
            self._state_epoch = self.bridge.epoch
        pending, self._pending = self._pending, []
        await self.dispatcher.deliver_all(pending)
        await self._set_dependency("dagster", "ok", None)
        now = time.monotonic()
        if now >= self._next_periodic:
            self._next_periodic = now + self.catalog_interval
            try:
                await self.poll_catalog()
            except DagsterUnavailable as exc:
                # catalog 조회만 실패 — 브리지 본 주기는 성공했으니 dependency를 흔들지 않는다.
                logger.warning("schedule·sensor·location 조회 실패(%s)", exc)
            try:
                await self.dispatcher.sweep()
            except Exception:  # noqa: BLE001 — sweeper 실패가 다음 주기를 막지 않는다
                logger.warning("경보 sweeper 실패", exc_info=True)
            await self._reconcile_schedules()
        return stats

    async def _reconcile_schedules(self) -> None:
        """수집 화면에서 저장한 주기가 도는 주기와 다르면 다시 반영한다."""
        if self.applier is None:
            return
        try:
            await self.applier.reconcile()
        except Exception:  # noqa: BLE001 — 반영 실패가 실행 기록을 멈추지 않는다
            logger.warning("저장한 수집 주기를 확인하지 못했다", exc_info=True)

    def _forget_leader_state(self) -> None:
        """leader가 아니게 되면 상태 비교 기준을 버린다 — 다음 leader 임기에 전체를 다시 낸다."""
        self._catalog = None
        self._catalog_epoch = None
        self._dependency = {}
        self._state_epoch = None

    async def _fenced_emit(self, emits: list[dict[str, Any]]) -> None:
        epoch = self.bridge.epoch
        if epoch is None:
            raise Fenced("no epoch")
        async with self.engine.begin() as db:
            fenced = await db.execute(
                text(
                    f"UPDATE {MAP_LEDGER.q('ops_bridge_state')} SET updated_at = now() "
                    "WHERE id = 1 AND epoch = :epoch"
                ),
                {"epoch": epoch},
            )
            if fenced.rowcount != 1:
                raise Fenced(f"epoch {epoch}")
            await emit_events(db, MAP_LEDGER.schema, emits)

    async def poll_catalog(self) -> int:
        """schedule·sensor·location 상태를 읽어 바뀐 것만 낸다. 낸 이벤트 수."""
        data = await self.graphql.execute(
            "KtOpsCatalogStates",
            {"repositorySelector": {"repositoryName": self.graphql.repository,
                                    "repositoryLocationName": self.location}},
        )
        snapshot = parse_catalog(
            data, location=self.location, repository=self.graphql.repository
        )
        before = (
            self._catalog
            if self._catalog is not None and self._catalog_epoch == self.bridge.epoch
            else CatalogSnapshot()
        )
        if not snapshot.repository_ok:
            # 코드 위치 load 오류 — location 상태만 내고 schedule·sensor는 직전 값을 지킨다
            # (사라진 것으로 내지 않는다).
            snapshot.schedules = dict(before.schedules)
            snapshot.sensors = dict(before.sensors)
        emits = [
            *_diff("dagster.schedule", "schedule.state", before.schedules, snapshot.schedules),
            *_diff("dagster.sensor", "sensor.state", before.sensors, snapshot.sensors),
            *_diff("dagster.location", "location.state", before.locations, snapshot.locations),
        ]
        if emits:
            await self._fenced_emit(emits)
        self._catalog = snapshot
        self._catalog_epoch = self.bridge.epoch
        return len(emits)

    async def _set_dependency(self, name: str, status: str, reason: str | None) -> None:
        """``dependency.health`` — 상태가 바뀔 때만(leader만)."""
        if self._dependency.get(name) == status or self.bridge.epoch is None:
            return
        data: dict[str, Any] = {
            "name": name,
            "status": status,
            "checked_at": to_kst_iso(datetime.now(UTC)),
        }
        if reason:
            data["reason"] = reason
        try:
            await self._fenced_emit(
                [{"topic": "dependency.health", "key": name, "kind": "dependency.changed",
                  "data": data}]
            )
        except Fenced:
            await self.bridge.step_down()
            self._forget_leader_state()
            return
        self._dependency[name] = status

    # lifespan task ------------------------------------------------------------
    async def run(self, stop: asyncio.Event) -> None:
        """leader 선출·주기 polling을 계속한다(common ``DagsterBridge.run``과 같은 backoff)."""
        backoff = 1.0
        while not stop.is_set():
            interval = self.bridge.election_interval
            try:
                stats = await self.cycle()
                if stats is not None:
                    interval = self.active_interval if stats.open_runs else self.idle_interval
                backoff = 1.0
            except Fenced:
                # 60초 작업의 fencing 실패도 여기 온다 — 브리지 본 주기와 같이 내려놓는다.
                await self.bridge.step_down()
                self._forget_leader_state()
                interval = self.bridge.election_interval
            except DagsterUnavailable as exc:
                logger.warning("Dagster 조회 실패(%s) — backoff %.0f초", exc, backoff)
                try:
                    await self._set_dependency("dagster", "unavailable", "DAGSTER_UNAVAILABLE")
                except Exception:  # noqa: BLE001 — 상태 이벤트 실패가 루프를 멈추지 않는다
                    logger.debug("dependency.health 기록 실패", exc_info=True)
                interval, backoff = bridge_backoff(backoff)
            except Exception:  # noqa: BLE001 — 한 주기의 실패가 lifespan task를 죽이지 않는다
                logger.warning("브리지 주기 실패", exc_info=True)
                interval, backoff = bridge_backoff(backoff)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=interval)
        await self.bridge.step_down()


@dataclass
class BridgeRuntime:
    """lifespan이 소유하는 브리지 자원(task·전용 leader engine·Telegram client)."""

    bridge: MapOpsBridge
    task: asyncio.Task[None]
    stop: asyncio.Event
    leader_engine: AsyncEngine
    telegram_client: httpx.AsyncClient
    collections: MapCollections
    #: 수집 화면의 값을 미리 읽는 task. 기다리지 않고, 실패해도 화면을 열 때 다시 읽는다.
    warm: asyncio.Task[None]

    async def close(self, *, timeout_seconds: float = 10.0) -> None:
        self.stop.set()
        self.warm.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.warm
        try:
            await asyncio.wait_for(asyncio.shield(self.task), timeout=timeout_seconds)
        except (TimeoutError, asyncio.CancelledError):
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.task
        except Exception:  # noqa: BLE001 — 종료 중 브리지 예외는 로그만
            logger.warning("브리지 종료 중 예외", exc_info=True)
        await self.telegram_client.aclose()
        await self.leader_engine.dispose()


def leader_engine_for(dsn: str) -> AsyncEngine:
    """pooler를 거치지 않는 전용 leader 세션(NullPool — 닫으면 세션 advisory 잠금도 풀린다).

    TCP keepalive를 짧게(10초·3회) 잡아 죽은 leader의 잠금이 오래 남지 않게 한다(설계 §6.1).
    """
    from kortravelmap.infra.db import normalize_async_dsn
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    return create_async_engine(
        normalize_async_dsn(dsn),
        poolclass=NullPool,
        connect_args={
            "server_settings": {
                "application_name": "kor-travel-map-ops-bridge",
                "tcp_keepalives_idle": "10",
                "tcp_keepalives_interval": "10",
                "tcp_keepalives_count": "3",
            }
        },
    )


async def start_ops_bridge(
    *,
    settings: ApiSettings,
    engine: AsyncEngine,
    graphql: MapDagsterGraphQL,
    client: httpx.AsyncClient,
    dsn: str,
    hub: LiveHub | None = None,
    resources: ResourceReader | None = None,
) -> BridgeRuntime:
    """브리지를 lifespan task로 띄운다(``KOR_TRAVEL_MAP_API_OPS_BRIDGE_ENABLED``일 때만 부른다)."""
    from kortravelmap.api.ops_collections import build_map_collections
    from kortravelmap.api.ops_failures import TelegramAlerter
    from kortravelmap.api.routers.ops_actions import fingerprint_key

    telegram_client = httpx.AsyncClient(
        timeout=10.0,
        limits=httpx.Limits(max_connections=2, max_keepalive_connections=1),
        follow_redirects=False,
    )
    token = settings.ops_alert_telegram_bot_token
    alerter = TelegramAlerter(
        telegram_client,
        bot_token=token.get_secret_value() if token is not None else None,
        chat_id=settings.ops_alert_telegram_chat_id,
    )
    leader = leader_engine_for(dsn)
    collections = build_map_collections(
        settings=settings,
        engine=engine,
        graphql=graphql,
        client=client,
        audit=ActionStore(engine, MAP_LEDGER, fingerprint_key=fingerprint_key(settings)),
        resources=resources,
        editable=True,
        on_failure=alerter.send,
    )
    bridge = MapOpsBridge(
        engine=engine,
        leader_engine=leader,
        graphql=graphql,
        dispatcher=AlertDispatcher(engine, alerter, app=settings.ops_app_name),
        hub=hub,
        active_interval_seconds=settings.ops_bridge_active_interval_seconds,
        idle_interval_seconds=settings.ops_bridge_idle_interval_seconds,
        catalog_interval_seconds=settings.ops_bridge_catalog_interval_seconds,
        applier=collections.applier,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(bridge.run(stop), name="kor-travel-map-ops-bridge")
    warm = asyncio.create_task(collections.console.warm(), name="kor-travel-map-ops-warm")
    logger.info(
        "운영 콘솔 Dagster 브리지 시작 location=%s alerts=%s",
        graphql.location,
        "on" if alerter.enabled else "disabled",
    )
    return BridgeRuntime(bridge, task, stop, leader, telegram_client, collections, warm)
