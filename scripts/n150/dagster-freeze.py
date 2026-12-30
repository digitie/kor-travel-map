#!/usr/bin/env python3
"""Map Dagster code location의 자동 writer를 전부 멈추고(freeze) 그대로 되돌린다(unfreeze).

usage:
  dagster-freeze.py status   [--snapshot ABS_FILE]
  dagster-freeze.py freeze   --snapshot ABS_FILE [--resume] [--dry-run] [--include-state]
                             [--wait-timeout S] [--settle S] [--poll S] [--max-age-hours H]
  dagster-freeze.py unfreeze --snapshot ABS_FILE [--dry-run] [--accept-missing] [--max-age-hours H]
                             [--location-wait S]

옛 ``~/freeze.py``는 산사태 schedule과 update-request 큐 sensor 둘만 멈췄다. PG에 쓰는 나머지
Map instigator(MOIS·consistency·GC·file scan·feature 적재 schedule 등 약 42개)는 그대로 돌았다
(수집 실패 감사 2026-11-23 §1.4, §4 #10). 이 도구는 **Map code location 하나의** schedule·sensor
전체를 대상으로 한다. 다른 location(PinVi·concierge)은 읽지도 바꾸지도 않는다.
--include-state는 호환용이며 모든 Map run을 기다린다.

freeze
  0. 스냅샷 경로는 절대 경로만 받는다(다른 cwd에서 다시 돌려 엉뚱한 새 스냅샷을 쓰지 않게).
     파일이 이미 있으면 ``--resume``일 때만 이어 쓴다(``--max-age-hours`` 안, 스냅샷이 RUNNING으로
     적지 않은 instigator가 지금 RUNNING이면 거부). 이 파일 검사는 webserver에 묻기 전에 한다 —
     ``--resume`` 없이 이미 있는 파일을 주면 webserver 상태와 상관없이 3이다. 새로 쓸 때 RUNNING
     launcher가 하나도 없으면 "이미 얼어 있다"로 보고 거부한다 — 그 상태를 스냅샷하면 unfreeze가
     아무것도 되살리지 못한다.
  1. 모든 schedule·sensor의 상태·코드 기본값·저장 상태 여부를 스냅샷 파일에 남긴다
     (0600, 임시 파일 → fsync → rename).
  2. 모든 launcher를 멈춘다. 실패 시 관찰 sensor를 유지한다.
  3. Map의 활성 run이 0이 될 때까지 기다린다.
  4. run-status sensor가 마지막 terminal 사건을 DB에 반영했는지 본다 — ``--settle``초 뒤, 켜진
     run-status sensor마다 run이 0이 된 뒤 사유 없는 SKIPPED(처리할 사건 없음) tick을 서로 다른 두
     시각에 볼 때까지. Dagster가 빈 tick에 붙이는 문구는 사유로 치지 않는다. 그 밖의 사유가 있는
     SKIPPED는 사건 하나를 처리한 tick이다(failure sensor).
     그다음 run을 다시 센다: run-status sensor 하나(``feature_operation_success_sensor``)는
     completion job run을 **낸다**. 새 run이 있으면 3으로 돌아간다.
  5. run-status sensor를 멈추고 run을 다시 센다. 그 사이 run이 생겼으면 방금 멈춘 run-status
     sensor를 되살리고 1로 끝난다.
  6. 전부 STOPPED이고 기다리는 run이 0이면 ``FREEZE_OK``(0).
     대기 초과·실패는 ``FREEZE_INCOMPLETE``(1)이고, ``--resume``으로 같은 명령을 다시 돌리면 이어
     한다. 1·2로 끝났고 이번 호출이 스냅샷을 썼거나 ``--resume``으로 이어 받았으면 ``rollback:``
     줄로 되돌리는 길을 적는다.

unfreeze
  스냅샷이 RUNNING으로 적은 instigator만 되살린다(run-status sensor → 나머지 sensor → schedule).
  **지금(회전 뒤) 코드 기본값이 RUNNING인 것은 ``reset``**(저장 행을 지워 코드 기본값으로 — 코드가
  정본이다, ``packages/kor-travel-map-dagster/.../schedule_defaults.py``), **코드 기본값이
  STOPPED인데 스냅샷이 RUNNING으로 적은 것만 ``start``**(운영자가 일부러 켠 override — 예: 캠페인
  동안의 MOIS continuation sensor)다. ``start``로 되살린 것은 ``override`` 줄로 알린다 — 계속
  돌려야 하면 코드 기본값으로 옮길 drift다. 스냅샷이 STOPPED로 적은 것은 그대로 둔다(코드 기본값이
  RUNNING이어도 — 운영자가 일부러 멈춘 override, ``override`` 줄로 알린다). 스냅샷 없이는
  거부한다. 지금 정의에 없는 이름은 ``missing``으로 알리고 1로 끝난다(``--accept-missing``이면
  알리고 진행). 성공하면 스냅샷을
  ``<FILE>.restored-<UTC>``로 옮긴다. 스냅샷 때 RUNNING이 코드 기본값 덕(저장 행 없음)이었는데
  회전이 그 기본값을 STOPPED로 내렸으면 되살리지 않고 ``reset``한다(코드가 내린 결정을 따른다).
  ``--max-age-hours``(기본 48)보다 오래된 스냅샷은 거부한다.
  회전이 cron을 바꾼 schedule은 ``start``한 뒤 ``reset``한다 — ``reset``만 하면 마지막 tick과 지금
  사이에 든 새 시각을 놓친 것으로 보고 곧바로 run을 띄운다. cron이 그대로면 창 안에 놓친 tick 가운데
  마지막 한 번을 ``reset`` 뒤 바로 돌린다. 회전 직후에는 location이 다시 로드되기 전이라
  webserver가 ``RepositoryNotFoundError``를 낸다 — 그동안 ``--location-wait``초(기본 300)까지
  기다린다. 1·2로 끝나고 스냅샷이 남으면 location이 (일부) 얼어 있다는 ``retry:`` 줄을 적는다.

스냅샷은 재부팅에 살아남는 곳(운영 계정 홈)에 둔다 — ``/tmp``에 두었다가 사라지면 부분 freeze 뒤의
새 스냅샷이 이미 멈춘 것을 STOPPED로 적어 영구히 꺼 둘 수 있다.

이 도구가 막지 못하는 writer: Map API의 ``launchRun``(관리자 "지금 실행"·offline upload), 관리자
화면의 schedule 켜기, 이미 요청된 backfill. 운영 창에서는 따로 멈춘다.

환경 변수 (값은 출력하지 않는다)
  KTM_DAGSTER_FREEZE_GRAPHQL_URL     기본 ``http://127.0.0.1:11002/graphql``
                                     (n150 공용 webserver loopback, 인증 없음)
  KTM_DAGSTER_FREEZE_BASIC_AUTH_FILE 있으면 ``user:password`` 한 줄 파일로 Basic Auth
                                     (https 또는 loopback 주소일 때만, redirect는 따라가지 않는다)
  KTM_DAGSTER_FREEZE_LOCATION        기본 ``kortravelmap.dagster.definitions``
  KTM_DAGSTER_FREEZE_REPOSITORY      기본 ``__repository__``

종료 코드: 0 성공·dry-run, 1 불완전, 2 입력·연결 오류, 3 스냅샷 안전 검사 거부.

GraphQL mutation 인자·반환형은 n150 Dagster 1.13.24 스키마를 introspection으로 확인한 모양이다
(``stopRunningSchedule(scheduleOriginId, scheduleSelectorId)``·``stopSensor(jobOriginId,
jobSelectorId)`` → ``StopSensorMutationResult``·``startSensor``/``resetSensor`` → ``Sensor``).
HTTP 5xx·연결 오류는 backoff로 다시 시도한다(공용 PG 재생성 직후 webserver의 첫 storage 호출이
HTTP 500을 내는 일이 있었다, 2026-11-23).
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import math
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol, TypeVar

DESCRIPTION = "Map Dagster code location의 자동 writer를 전부 멈추고 그대로 되돌린다."
SNAPSHOT_FORMAT = "ktm-dagster-freeze/v1"
DEFAULT_URL = "http://127.0.0.1:11002/graphql"
DEFAULT_LOCATION = "kortravelmap.dagster.definitions"
DEFAULT_REPOSITORY = "__repository__"
REPOSITORY_RUN_TAG_KEY = ".dagster/repository"
# 조회 조건에 쓴다. SUSPENDED를 넣으면 이 값을 모르는 옛 host가 조회 전체를 거절한다.
NONTERMINAL_RUN_FILTER = ("QUEUED", "NOT_STARTED", "STARTING", "STARTED", "MANAGED", "CANCELING")
# 받아 온 상태를 가를 때 쓴다. 조회하는 사이 멈춘 실행도 끝나지 않은 실행이다.
NONTERMINAL_RUN_STATUSES = frozenset({*NONTERMINAL_RUN_FILTER, "SUSPENDED"})
RETRY_DELAYS = (2, 5, 10, 20, 30, 45, 60)
LOCATION_POLL_SECONDS = 10.0
RUN_LIST_LIMIT = 200

EXIT_OK = 0
EXIT_INCOMPLETE = 1
EXIT_ERROR = 2
EXIT_REFUSED = 3


class Gql(Protocol):
    def __call__(self, *, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...


class FreezeError(RuntimeError):
    """사람이 읽을 secret-free 오류."""


class LocationNotLoaded(FreezeError):
    """webserver에 Map location이 (아직) 로드돼 있지 않다(회전 직후 ``RepositoryNotFoundError``)."""


# --------------------------------------------------------------------------- GraphQL


def _basic_auth_header(path: str) -> str:
    try:
        raw = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise FreezeError(f"basic auth 파일을 읽지 못했다: {type(exc).__name__}") from None
    if ":" not in raw or "\n" in raw:
        raise FreezeError("basic auth 파일은 user:password 한 줄이어야 한다")
    return "Basic " + base64.b64encode(raw.encode()).decode()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """3xx를 따라가지 않는다 — urllib는 POST redirect에 Authorization을 그대로 실어 보낸다."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def http_transport(
    url: str, *, auth_file: str | None = None, sleep: Callable[[float], None] = time.sleep
) -> Gql:
    """urllib GraphQL POST. 오류 문자열에 URL·인증을 넣지 않는다."""

    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise FreezeError("KTM_DAGSTER_FREEZE_GRAPHQL_URL을 해석하지 못했다") from None
    if parts.scheme not in {"http", "https"} or not host or parts.username or parts.password:
        raise FreezeError("KTM_DAGSTER_FREEZE_GRAPHQL_URL은 userinfo 없는 http(s) URL이어야 한다")
    headers = {"content-type": "application/json"}
    if auth_file:
        if parts.scheme != "https" and host not in _LOOPBACK_HOSTS:
            raise FreezeError("Basic Auth는 https 또는 loopback 주소로만 보낸다")
        headers["authorization"] = _basic_auth_header(auth_file)
    opener = urllib.request.build_opener(_NoRedirect)

    def post(*, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps({"query": query, "variables": variables}).encode()
        last = ""
        for attempt in range(len(RETRY_DELAYS) + 1):
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with opener.open(request, timeout=60) as response:
                    payload = json.load(response)
            except urllib.error.HTTPError as exc:
                last = f"HTTP {exc.code}"
                exc.close()
                if exc.code < 500:
                    raise FreezeError(last) from None
            except (json.JSONDecodeError, http.client.HTTPException, OSError) as exc:
                # 연결 오류·잘린 응답·JSON이 아닌 응답(프록시 오류 페이지) — 다시 시도한다.
                # URLError·TimeoutError·ConnectionError는 OSError다.
                last = type(exc).__name__
            except ValueError as exc:
                # 잘못된 URL — 메시지에 URL 원문이 들 수 있어 이름만 남긴다.
                raise FreezeError(f"GraphQL 요청 실패: {type(exc).__name__}") from None
            else:
                if not isinstance(payload, dict):
                    raise FreezeError("GraphQL 응답이 객체가 아니다")
                if payload.get("errors"):
                    raise FreezeError("GraphQL errors: " + json.dumps(payload["errors"])[:300])
                data = payload.get("data")
                if not isinstance(data, dict):
                    raise FreezeError("GraphQL 응답에 data가 없다")
                return data
            if attempt < len(RETRY_DELAYS):
                delay = RETRY_DELAYS[attempt]
                print(f"  retry {attempt + 1}/{len(RETRY_DELAYS)} in {delay}s ({last})")
                sleep(delay)
        raise FreezeError(f"gave up after {len(RETRY_DELAYS) + 1} attempts: {last}")

    return post


_REPOSITORY_QUERY = """
query KtmFreezeInstigators($s: RepositorySelector!) {
  repositoryOrError(repositorySelector: $s) {
    __typename
    ... on Repository {
      schedules {
        id name defaultStatus canReset cronSchedule scheduleState { selectorId status }
      }
      sensors {
        id name sensorType defaultStatus canReset sensorState { selectorId status }
      }
    }
    ... on RepositoryNotFoundError { message }
    ... on PythonError { message }
  }
}
"""

_SENSOR_TICKS_QUERY = """
query KtmFreezeSensorTicks($s: RepositorySelector!, $after: Float) {
  repositoryOrError(repositorySelector: $s) {
    __typename
    ... on Repository {
      sensors {
        name
        sensorState { ticks(limit: 1, afterTimestamp: $after) { status timestamp skipReason } }
      }
    }
    ... on RepositoryNotFoundError { message }
    ... on PythonError { message }
  }
}
"""

_RUNS_QUERY = """
query KtmFreezeRuns(
  $limit: Int!, $repositorySelector: RepositorySelector!, $runsFilter: RunsFilter!
) {
  repositoryOrError(repositorySelector: $repositorySelector) {
    __typename
    ... on RepositoryNotFoundError { message }
    ... on PythonError { message }
  }
  runsOrError(filter: $runsFilter, limit: $limit) {
    __typename
    ... on Runs { results { runId status jobName } }
    ... on PythonError { message }
  }
}
"""

_STOP_SCHEDULE = """
mutation KtmFreezeStopSchedule($o: String, $i: String) {
  stopRunningSchedule(scheduleOriginId: $o, scheduleSelectorId: $i) {
    __typename
    ... on ScheduleStateResult { scheduleState { status } }
    ... on PythonError { message }
  }
}
"""

_STOP_SENSOR = """
mutation KtmFreezeStopSensor($o: String, $i: String) {
  stopSensor(jobOriginId: $o, jobSelectorId: $i) {
    __typename
    ... on StopSensorMutationResult { instigationState { status } }
    ... on PythonError { message }
  }
}
"""

_START_SCHEDULE = """
mutation KtmFreezeStartSchedule($s: ScheduleSelector!) {
  startSchedule(scheduleSelector: $s) {
    __typename
    ... on ScheduleStateResult { scheduleState { status } }
    ... on PythonError { message }
  }
}
"""

_RESET_SCHEDULE = """
mutation KtmFreezeResetSchedule($s: ScheduleSelector!) {
  resetSchedule(scheduleSelector: $s) {
    __typename
    ... on ScheduleStateResult { scheduleState { status } }
    ... on PythonError { message }
  }
}
"""

_START_SENSOR = """
mutation KtmFreezeStartSensor($s: SensorSelector!) {
  startSensor(sensorSelector: $s) {
    __typename
    ... on Sensor { sensorState { status } }
    ... on PythonError { message }
  }
}
"""

_RESET_SENSOR = """
mutation KtmFreezeResetSensor($s: SensorSelector!) {
  resetSensor(sensorSelector: $s) {
    __typename
    ... on Sensor { sensorState { status } }
    ... on PythonError { message }
  }
}
"""


@dataclass(frozen=True)
class Instigator:
    kind: str  # "schedule" | "sensor"
    name: str
    status: str  # RUNNING | STOPPED
    origin_id: str
    selector_id: str
    sensor_type: str | None = None
    default_status: str | None = None
    #: Dagster ``canReset`` — 인스턴스에 저장된 상태가 있다(코드 기본값을 덮고 있다).
    stored: bool = True
    #: schedule의 cron. 회전이 cron을 바꿨는지 스냅샷과 견준다.
    cron: str | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.name}"

    @property
    def is_observer(self) -> bool:
        """run-status sensor — 끝난 run을 DB에 반영한다. 멈추는 것은 맨 마지막이다."""

        return self.kind == "sensor" and self.sensor_type == "RUN_STATUS"


@dataclass(frozen=True)
class Target:
    location: str
    repository: str

    def repository_selector(self) -> dict[str, str]:
        return {"repositoryLocationName": self.location, "repositoryName": self.repository}

    def runs_filter(self, **fields: object) -> dict[str, object]:
        """이 code location의 run만 — Dagster가 모든 run에 다는 repository tag로 좁힌다."""

        tag = {"key": REPOSITORY_RUN_TAG_KEY, "value": f"{self.repository}@{self.location}"}
        return {**fields, "tags": [tag]}


def _repository(data: dict[str, Any]) -> dict[str, Any]:
    repo = data.get("repositoryOrError") or {}
    if repo.get("__typename") != "Repository":
        detail = str(repo.get("message"))[:200]
        message = f"code location을 읽지 못했다: {repo.get('__typename')} {detail}"
        # Dagster는 location이 로드 오류이거나 다시 로드되는 중이면 RepositoryNotFoundError를 낸다.
        if repo.get("__typename") == "RepositoryNotFoundError":
            raise LocationNotLoaded(message)
        raise FreezeError(message)
    return dict(repo)


def list_instigators(gql: Gql, target: Target) -> dict[str, Instigator]:
    repo = _repository(gql(query=_REPOSITORY_QUERY, variables={"s": target.repository_selector()}))
    try:
        return _parse_instigators(repo)
    except (KeyError, TypeError, AttributeError) as exc:
        raise FreezeError(f"instigator 응답 모양이 예상과 다르다: {type(exc).__name__}") from None


def _parse_instigators(repo: dict[str, Any]) -> dict[str, Instigator]:
    found: dict[str, Instigator] = {}
    for entry in repo.get("schedules") or []:
        state = entry["scheduleState"]
        item = Instigator(
            kind="schedule",
            name=entry["name"],
            status=state["status"],
            origin_id=entry["id"],
            selector_id=state["selectorId"],
            default_status=entry.get("defaultStatus"),
            stored=bool(entry.get("canReset", True)),
            cron=entry.get("cronSchedule"),
        )
        found[item.key] = item
    for entry in repo.get("sensors") or []:
        state = entry["sensorState"]
        if not entry.get("sensorType"):
            raise FreezeError("sensorType이 없어 실행 결과 감지기를 구분할 수 없다.")
        item = Instigator(
            kind="sensor",
            name=entry["name"],
            status=state["status"],
            origin_id=entry["id"],
            selector_id=state["selectorId"],
            sensor_type=entry.get("sensorType"),
            default_status=entry.get("defaultStatus"),
            stored=bool(entry.get("canReset", True)),
        )
        found[item.key] = item
    return found


def latest_sensor_ticks(gql: Gql, target: Target, after: float) -> dict[str, dict[str, Any]]:
    """sensor 이름 → ``after`` 이후 최신 tick(없으면 빠진다)."""

    repo = _repository(
        gql(
            query=_SENSOR_TICKS_QUERY,
            variables={"s": target.repository_selector(), "after": after},
        )
    )
    latest: dict[str, dict[str, Any]] = {}
    for entry in repo.get("sensors") or []:
        ticks = (entry.get("sensorState") or {}).get("ticks") or []
        if ticks:
            latest[entry["name"]] = ticks[0]
    return latest


def active_runs(gql: Gql, target: Target) -> list[dict[str, str]]:
    data = gql(
        query=_RUNS_QUERY,
        variables={
            "limit": RUN_LIST_LIMIT,
            "repositorySelector": target.repository_selector(),
            "runsFilter": target.runs_filter(statuses=list(NONTERMINAL_RUN_FILTER)),
        },
    )
    repo = data.get("repositoryOrError") or {}
    if repo.get("__typename") != "Repository":
        # location 이름이 틀리면 tag filter가 조용히 0건이 된다 — 그것을 "run 0"으로 읽지 않는다.
        raise FreezeError(f"code location을 찾지 못했다: {repo.get('__typename')}")
    runs = data.get("runsOrError")
    if not isinstance(runs, dict) or runs.get("__typename") != "Runs":
        raise FreezeError("run 목록을 읽지 못했다")
    rows = runs.get("results")
    # 관측 상한에 걸린 목록을 거부한다.
    if not isinstance(rows, list) or len(rows) >= RUN_LIST_LIMIT:
        raise FreezeError("run 목록이 불완전하거나 조회 상한에 도달했다")
    for row in rows:
        if (
            not isinstance(row, dict)
            or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("runId", "jobName"))
            or row.get("status") not in NONTERMINAL_RUN_STATUSES
        ):
            raise FreezeError("run 행이 올바르지 않다")
    return rows


def _ok(data: dict[str, Any], field: str, ok_type: str) -> None:
    value = data.get(field) or {}
    if value.get("__typename") != ok_type:
        raise FreezeError(f"{field}: {value.get('__typename')} {str(value.get('message'))[:200]}")


def stop(gql: Gql, item: Instigator) -> None:
    variables = {"o": item.origin_id, "i": item.selector_id}
    if item.kind == "schedule":
        result = gql(query=_STOP_SCHEDULE, variables=variables)
        _ok(result, "stopRunningSchedule", "ScheduleStateResult")
    else:
        result = gql(query=_STOP_SENSOR, variables=variables)
        _ok(result, "stopSensor", "StopSensorMutationResult")


def _cron_changed(entry: dict[str, Any], item: Instigator) -> bool:
    """회전이 이 schedule의 cron을 바꿨다. 옛 스냅샷(``cron`` 없음)은 알 수 없어 아니라고 본다."""

    return item.kind == "schedule" and bool(entry.get("cron")) and entry["cron"] != item.cron


def restore(gql: Gql, target: Target, item: Instigator, *, cron_changed: bool = False) -> str:
    """스냅샷의 RUNNING을 되살린다. 지금 코드 기본값이 RUNNING이면 reset, 아니면 start(override).

    기본값은 회전 뒤 지금 정의의 값(``item``)을 본다 — 스냅샷 뒤 배포가 기본값을 RUNNING으로
    옮겼으면 저장 행을 남기지 않고 코드 기본값으로 수렴해야 한다. start는 저장된 RUNNING 행을
    남긴다.

    cron이 바뀐 schedule은 ``start``한 뒤 ``reset``한다. ``reset``만 하면 Dagster가 마지막 tick부터
    새 cron을 세어, 그 사이에 든 시각이 있으면 되살리는 즉시 run을 하나 띄운다. ``start``가 시작
    시각을 지금으로 적고 ``reset``은 그 값을 남긴다.
    """

    if item.default_status == "RUNNING" and not cron_changed:
        reset_to_default(gql, target, item)
        return "reset"
    if item.kind == "schedule":
        selector = dict(target.repository_selector(), scheduleName=item.name)
        result = gql(query=_START_SCHEDULE, variables={"s": selector})
        _ok(result, "startSchedule", "ScheduleStateResult")
    else:
        selector = dict(target.repository_selector(), sensorName=item.name)
        result = gql(query=_START_SENSOR, variables={"s": selector})
        _ok(result, "startSensor", "Sensor")
    if item.default_status == "RUNNING":
        reset_to_default(gql, target, item)
        return "start+reset (cron이 바뀜)"
    return "started"


def reset_to_default(gql: Gql, target: Target, item: Instigator) -> None:
    """저장 행을 지워 지금 코드 기본값으로 되돌린다."""

    if item.kind == "schedule":
        selector = dict(target.repository_selector(), scheduleName=item.name)
        result = gql(query=_RESET_SCHEDULE, variables={"s": selector})
        _ok(result, "resetSchedule", "ScheduleStateResult")
    else:
        selector = dict(target.repository_selector(), sensorName=item.name)
        result = gql(query=_RESET_SENSOR, variables={"s": selector})
        _ok(result, "resetSensor", "Sensor")


# scripts/_common/dagster_quiesce.py에서 가져온다. 단일 파일 설치를 위해 원문을 대조한다.
# SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
# SPDX-License-Identifier: GPL-3.0-or-later
# BEGIN common dagster_quiesce observer transitions
_Item = TypeVar("_Item")


def pause_with_observers(
    launchers: list[_Item],
    *,
    stop: Callable[[list[_Item]], bool],
    drain: Callable[[], bool],
    observers: Callable[[], list[_Item]],
    catch_up: Callable[[list[_Item]], bool],
    active: Callable[[], bool],
    recover: Callable[[list[_Item]], None],
) -> bool:
    """실행 결과를 받는 감지기는 맨 뒤에 멈춘다. 호출자가 같은 기한으로 기다리고 최종 목록을 확인한다.

    stop은 모두 멈춘 때만 참이다. drain은 실행이 없어진 뒤, catch_up은 그 뒤의 사건까지
    반영한 뒤에만 참이다. 감지기가 완료 작업을 내면 새 기준 시각부터 다시 확인한다.
    마지막 정지 중 실행이 생기거나 확인에 실패하면 감지기만 복구한다. 실행은 끊지 않는다.
    """
    if not stop(launchers):
        return False
    while drain():
        watching = observers()
        if watching:
            if not catch_up(watching):
                return False
            if active():
                continue
        confirmed = False
        try:
            stopped = stop(watching) if watching else True
            confirmed = not active() and stopped
            return confirmed
        finally:
            if watching and not confirmed:
                recover(watching)
    return False


def default_lowered(before: str | None, after: str | None) -> bool:
    """새 정의가 켜짐 기본값을 꺼짐으로 내렸다."""
    return before == "RUNNING" and after == "STOPPED"


def restore_plan(
    saved: dict[str, dict[str, Any]],
    current: dict[str, _Item],
    *,
    running: Callable[[_Item], bool],
    default: Callable[[_Item], str | None],
    observer: Callable[[_Item], bool],
) -> tuple[list[str], list[str], list[str]]:
    """저장한 켜짐 중 사라진 이름, 코드가 내린 이름, 되살릴 이름을 순서대로 나눈다.

    키는 종류를 포함한 schedule:이름 또는 sensor:이름이다. 저장 행이 없었다고 확인한
    경우에만 코드의 강등을 따른다. 직접 켠 예외와 옛 스냅샷은 유지한다. 실제 start와
    reset의 선택 및 사라진 이름을 허용할지는 앱이 정한다.
    """
    missing: list[str] = []
    lowered: list[str] = []
    restart: list[str] = []
    for name, old in sorted(saved.items()):
        if old["status"] != "RUNNING":
            continue
        if name not in current:
            missing.append(name)
            continue
        item = current[name]
        if old.get("stored") is False and default_lowered(old.get("default_status"), default(item)):
            lowered.append(name)
        elif not running(item):
            restart.append(name)
    restart.sort(key=lambda k: (not observer(current[k]), not k.startswith("sensor:"), k))
    return missing, lowered, restart


# END common dagster_quiesce observer transitions


# --------------------------------------------------------------------------- snapshot


@dataclass(frozen=True)
class Snapshot:
    taken_at: datetime
    entries: dict[str, dict[str, Any]]  # key → {status, default_status, stored, sensor_type}

    def status(self, key: str) -> str | None:
        entry = self.entries.get(key)
        return None if entry is None else str(entry["status"])


def snapshot_document(
    target: Target, items: dict[str, Instigator], now: datetime
) -> dict[str, Any]:
    instigators = [
        {
            "kind": item.kind,
            "name": item.name,
            "status": item.status,
            "sensor_type": item.sensor_type,
            "default_status": item.default_status,
            "stored": item.stored,
            "cron": item.cron,
        }
        for item in sorted(items.values(), key=lambda value: value.key)
    ]
    return {
        "format": SNAPSHOT_FORMAT,
        "location": target.location,
        "repository": target.repository,
        "taken_at": now.isoformat(),
        "count": len(instigators),
        "instigators": instigators,
    }


def write_snapshot(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:  # mkstemp가 0600으로 만든다.
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(document, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.replace(tmp_name, f"{tmp_name}.failed")
        raise


def read_snapshot(path: Path, target: Target) -> Snapshot:
    """형식·location·개수가 맞지 않거나 비어 있으면 거부한다."""

    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise FreezeError(f"스냅샷이 없다: {path}") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise FreezeError(f"스냅샷을 읽지 못했다: {path} ({type(exc).__name__})") from None
    if not isinstance(document, dict) or document.get("format") != SNAPSHOT_FORMAT:
        raise FreezeError(f"스냅샷 형식이 {SNAPSHOT_FORMAT}이 아니다")
    if (document.get("location"), document.get("repository")) != (
        target.location,
        target.repository,
    ):
        raise FreezeError("스냅샷의 code location이 대상과 다르다")
    raw = document.get("instigators")
    if not isinstance(raw, list) or not raw or document.get("count") != len(raw):
        raise FreezeError("스냅샷의 instigator 목록이 비었거나 count와 다르다")
    try:
        taken_at = datetime.fromisoformat(str(document["taken_at"]))
        entries = {f"{entry['kind']}:{entry['name']}": dict(entry) for entry in raw}
    except (KeyError, TypeError, ValueError):
        raise FreezeError("스냅샷 항목을 해석하지 못했다") from None
    if len(entries) != len(raw) or taken_at.tzinfo is None:
        raise FreezeError("스냅샷 항목이 중복이거나 taken_at에 timezone이 없다")
    return Snapshot(taken_at=taken_at, entries=entries)


def _absolute(path: Path) -> Path:
    if not path.is_absolute():
        raise FreezeError("--snapshot은 절대 경로여야 한다(다른 cwd에서 다른 파일을 집지 않게)")
    return path


# --------------------------------------------------------------------------- commands


def _summary(items: dict[str, Instigator]) -> str:
    running = sum(1 for item in items.values() if item.status == "RUNNING")
    return f"instigators={len(items)} running={running} stopped={len(items) - running}"


def _runs_line(runs: Sequence[dict[str, str]]) -> str:
    if not runs:
        return "active_runs=0"
    jobs: dict[str, int] = {}
    for run in runs:
        label = f"{run.get('jobName')}/{run.get('status')}"
        jobs[label] = jobs.get(label, 0) + 1
    detail = ", ".join(f"{label}×{count}" for label, count in sorted(jobs.items()))
    more = "+" if len(runs) >= RUN_LIST_LIMIT else ""
    return f"active_runs={len(runs)}{more} ({detail})"


def cmd_status(gql: Gql, target: Target, snapshot: Path | None) -> int:
    items = list_instigators(gql, target)
    print(f"location={target.location} {_summary(items)}")
    for item in sorted(items.values(), key=lambda value: value.key):
        extra = f" [{item.sensor_type}]" if item.sensor_type else ""
        print(f"  {item.status:<8} {item.key}{extra}")
    drift = _override_lines(items, ())
    print(f"overrides (지금 상태 != 코드 기본값)={len(drift)}")
    for line in drift:
        print(line)
    print(_runs_line(active_runs(gql, target)))
    if snapshot is not None and _absolute(snapshot).exists():
        recorded = read_snapshot(snapshot, target)
        diff = []
        for key, entry in sorted(recorded.entries.items()):
            current = items[key].status if key in items else "missing"
            if current != entry["status"]:
                diff.append(f"  {key}: snapshot={entry['status']} now={current}")
        new = sorted(set(items) - set(recorded.entries))
        print(
            f"snapshot={snapshot} taken_at={recorded.taken_at.isoformat()} "
            f"recorded={len(recorded.entries)} differs={len(diff)} new={len(new)}"
        )
        for line in diff:
            print(line)
        for key in new:
            print(f"  {key}: not in snapshot (now={items[key].status})")
    return EXIT_OK


def _stop_all(gql: Gql, items: Iterable[Instigator]) -> list[str]:
    failed: list[str] = []
    for item in items:
        try:
            stop(gql, item)
            print(f"  stopped {item.key}")
        except FreezeError as exc:
            print(f"  ERROR stop {item.key}: {exc}")
            failed.append(item.key)
    return failed


def _running(items: dict[str, Instigator], *, observers: bool) -> list[Instigator]:
    """freeze가 멈출 RUNNING instigator."""

    return sorted(
        (i for i in items.values() if i.status == "RUNNING" and i.is_observer == observers),
        key=lambda i: i.key,
    )


@dataclass
class _Clocks:
    monotonic: Callable[[], float]
    wall: Callable[[], float]
    sleep: Callable[[float], None]


def _wait_runs_zero(
    gql: Gql, target: Target, deadline: float, poll: float, clocks: _Clocks
) -> list[dict[str, str]]:
    runs = active_runs(gql, target)
    while runs and clocks.monotonic() < deadline:
        print(f"  {_runs_line(runs)} — {int(deadline - clocks.monotonic())}s left")
        clocks.sleep(min(poll, max(0.0, deadline - clocks.monotonic())))
        runs = active_runs(gql, target)
    return runs


# Dagster 1.13.35는 sensor가 아무것도 내지 않은 tick에 이 문구를 넣는다. 전에는 비어 있었다.
# 빈 ``SensorResult``에도 같은 문구가 붙지만 Map의 run-status sensor는 그것을 돌려주지 않는다.
_NO_EVENT_REASONS = (None, "", "Sensor function returned an empty result")


def _observers_caught_up(
    gql: Gql,
    target: Target,
    observers: Sequence[Instigator],
    drained_at: float,
    deadline: float,
    poll: float,
    clocks: _Clocks,
) -> list[str]:
    """따라잡지 못한 run-status sensor 목록.

    따라잡음 = run 0 뒤 최신 tick이 **사유 없는** SKIPPED이고, 그런 tick을 서로 다른 두 시각에
    봤다. 사유를 본다: Dagster run-status sensor 감싸개는 사건 하나에 사용자 함수가 값을 돌려주면
    그것을 내고 tick을 끝낸다. ``feature_update_request_failure_sensor``는 실패 사건마다
    ``SkipReason``을 돌려주므로 그 tick은 SKIPPED지만 사건 하나를 처리했고, 실패가 몰렸으면 뒤에
    사건이 남아 있다. 처리할 사건이 없던 tick은 감싸개가 아무것도 내지 않아 사유가 없거나
    Dagster가 정한 문구(``_NO_EVENT_REASONS``) 그대로다. 그 밖의 사유는 처리한 것으로 본다.
    한 번으로는 부족하다: run-status sensor는 tick마다 공용 event log의 사건을 몇 건씩만 읽어,
    다른 location의 사건만 읽은 tick도 사유 없는 SKIPPED가 될 수 있다. 도구 호스트와 Dagster
    서버의 시계 차이도 두 번째 tick이 흡수한다.
    """

    seen: dict[str, set[float]] = {item.name: set() for item in observers}
    while True:
        if clocks.monotonic() >= deadline:
            return sorted(seen)
        ticks = latest_sensor_ticks(gql, target, drained_at)
        if clocks.monotonic() >= deadline:
            return sorted(seen)
        for item in observers:
            tick = ticks.get(item.name) or {}
            stamp = tick.get("timestamp")
            if (
                tick.get("status") == "SKIPPED"
                and "skipReason" in tick
                and tick["skipReason"] in _NO_EVENT_REASONS
                and isinstance(stamp, (int, float))
                and not isinstance(stamp, bool)
                and math.isfinite(stamp)
                and stamp > drained_at
            ):
                seen[item.name].add(stamp)
            else:
                seen[item.name].clear()
        lagging = sorted(name for name, stamps in seen.items() if len(stamps) < 2)
        if not lagging:
            return lagging
        print(f"  waiting for run-status sensor ticks: {', '.join(lagging)}")
        clocks.sleep(min(poll, max(0.0, deadline - clocks.monotonic())))


def _check_sensor_types(snapshot: Snapshot, items: dict[str, Instigator]) -> None:
    for key, entry in snapshot.entries.items():
        if key not in items or entry["kind"] != "sensor":
            continue
        if "sensor_type" in entry and entry["sensor_type"] != items[key].sensor_type:
            raise FreezeError(f"감지기 종류가 스냅샷과 다르다: {key}")


def cmd_freeze(
    gql: Gql,
    target: Target,
    snapshot: Path,
    *,
    dry_run: bool,
    resume: bool,
    wait_timeout: float,
    settle: float,
    poll: float,
    max_age_hours: float = 24.0,
    include_state: bool = False,
    clock: Callable[[], float] = time.monotonic,
    wall: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    clocks = _Clocks(monotonic=clock, wall=wall, sleep=sleep)
    _absolute(snapshot)

    # 파일 검사를 webserver에 묻기 전에 한다 — 이미 있는 남의 파일(창 스냅샷)은 webserver가 오류를
    # 내도 3으로 끝나야 2의 rollback 안내가 그 파일을 가리키지 않는다.
    recorded: Snapshot | None = None
    if snapshot.exists():
        if not resume:
            print(f"REFUSE: 스냅샷이 이미 있다: {snapshot}")
            print("중단된 freeze를 이어 하려면 --resume, 끝난 창의 것이면 먼저 unfreeze하라.")
            return EXIT_REFUSED
        recorded = read_snapshot(snapshot, target)
        age = now() - recorded.taken_at
        if age > timedelta(hours=max_age_hours):
            print(f"REFUSE: 스냅샷이 {age}만큼 오래됐다(--max-age-hours {max_age_hours}).")
            print("지난 창의 스냅샷이면 unfreeze 결과를 먼저 확인하라.")
            print("이어 쓰면 그 뒤에 바뀐 instigator 상태를 잃는다.")
            return EXIT_REFUSED
    elif resume:
        print(f"REFUSE: 이어 할 스냅샷이 없다: {snapshot}")
        return EXIT_REFUSED

    items = list_instigators(gql, target)
    print(f"before: {_summary(items)}")

    if recorded is not None:
        _check_sensor_types(recorded, items)
        stray = sorted(
            key
            for key, item in items.items()
            if item.status == "RUNNING" and recorded.status(key) != "RUNNING"
        )
        if stray:
            print("REFUSE: 스냅샷이 RUNNING으로 적지 않은 instigator가 지금 RUNNING이다:")
            for key in stray:
                print(f"  {key} (snapshot={recorded.status(key) or 'absent'})")
            print("그것을 멈추면 unfreeze가 되살리지 못한다. 누가 켰는지 확인하라.")
            return EXIT_REFUSED
        print(f"snapshot resumed: {snapshot} (taken_at={recorded.taken_at.isoformat()})")
        again = _running(items, observers=False)
        if again:
            # 스냅샷이 RUNNING으로 적은 것은 거부하지 않고 다시 멈춘다. 앞선 시도가 멈추지 못한 것과
            # 창 안에서 누가 다시 켠 것은 여기서 갈리지 않으므로 이름을 남긴다.
            print(
                f"  note: 스냅샷이 RUNNING으로 적은 launcher {len(again)}개가 지금 RUNNING이다 — "
                "앞선 시도가 멈추지 못했거나 창 안에서 다시 켜졌다. 다시 멈춘다:"
            )
            for item in again:
                print(f"    {item.key}")
        # 지금 실행이 없어도 이미 끝난 사건이 남았을 수 있다. 이전 시도에서
        # 멈췄던 결과 감지기도 모두 켜고, 같은 기준 시각 뒤의 빈 tick 두 번을 본다.
        required = {
            key
            for key, old in recorded.entries.items()
            if old["status"] == "RUNNING"
            and old["kind"] == "sensor"
            and (
                old.get("sensor_type") == "RUN_STATUS"
                or (key in items and items[key].is_observer)
                or (key not in items and not old.get("sensor_type"))
            )
        }
        if not required <= items.keys():
            print(f"REFUSE: 누락된 run-status sensor: {sorted(required - items.keys())}")
            return EXIT_REFUSED
        orphaned = [items[key] for key in sorted(required) if items[key].status != "RUNNING"]
        if orphaned and not dry_run:
            for item in orphaned:
                restore(gql, target, item)
                print(f"  restored {item.key} (앞선 정지 뒤 남은 사건 확인)")
            items = list_instigators(gql, target)
            _check_sensor_types(recorded, items)
            if {item.key for item in _running(items, observers=True)} != required or any(
                item.status == "RUNNING" and recorded.status(key) != "RUNNING"
                for key, item in items.items()
            ):
                print("FREEZE_INCOMPLETE 복원한 감지기 또는 스냅샷 상태를 확인하지 못했다.")
                return EXIT_INCOMPLETE
    else:
        if not _running(items, observers=False):
            print("REFUSE: RUNNING launcher가 하나도 없다 — 이미 얼어 있는 것으로 보인다.")
            print("이 상태를 스냅샷하면 unfreeze가 아무것도 되살리지 못한다.")
            print("기존 스냅샷 경로를 확인하라. 아무것도 바꾸지 않았다.")
            return EXIT_REFUSED
        if dry_run:
            print(f"would write snapshot: {snapshot}")
        else:
            write_snapshot(snapshot, snapshot_document(target, items, now()))
            print(f"snapshot written: {snapshot}")

    launchers = _running(items, observers=False)
    print(f"phase 1: stop {len(launchers)} launcher(s) (schedules + non-run-status sensors)")
    if dry_run:
        for item in launchers:
            print(f"  would stop {item.key}")
        observers = _running(items, observers=True)
        print(_runs_line(active_runs(gql, target)))
        print(f"phase 3 would stop {len(observers)} run-status sensor(s) after runs drain")
        for item in observers:
            print(f"  would stop {item.key}")
        print("FREEZE_DRY_RUN")
        return EXIT_OK
    deadline = clocks.monotonic() + wait_timeout
    expected = _running(items, observers=True)
    checking_stop = not expected

    def same_definition(old: Instigator, new: Instigator) -> bool:
        return (
            old.key == new.key
            and old.origin_id == new.origin_id
            and old.selector_id == new.selector_id
            and old.sensor_type == new.sensor_type
        )

    def same_catalog(current: dict[str, Instigator]) -> bool:
        return current.keys() == items.keys() and all(
            same_definition(items[key], value) for key, value in current.items()
        )

    def drain() -> bool:
        print("phase 2: wait for Map runs to finish")
        runs = _wait_runs_zero(gql, target, deadline, poll, clocks)
        if runs:
            print(f"  timeout: {_runs_line(runs)}")
            return False
        print("  active_runs=0")
        return True

    def watching() -> list[Instigator]:
        current = list_instigators(gql, target)
        observers = _running(current, observers=True)
        if (
            not same_catalog(current)
            or _running(current, observers=False)
            or observers != expected
            or any(i.status not in {"RUNNING", "STOPPED"} for i in current.values())
        ):
            raise FreezeError(
                "정지 중 launcher 또는 run-status sensor가 바뀌었다. --resume으로 확인하라."
            )
        return observers

    def caught_up(observers: list[Instigator]) -> bool:
        print(f"phase 3: settle {int(settle)}s, then confirm run-status sensor ticks")
        drained_at = clocks.wall()
        clocks.sleep(min(settle, max(0.0, deadline - clocks.monotonic())))
        lagging = _observers_caught_up(gql, target, observers, drained_at, deadline, poll, clocks)
        if lagging:
            print(f"  run-status sensors not caught up: {lagging}")
            return False
        # tick을 기다리는 동안 다시 켜진 launcher나 바뀐 감지기를 놓치지 않는다.
        watching()
        return True

    def busy() -> bool:
        if not checking_stop:
            runs = active_runs(gql, target)
            if runs:
                print(f"  new runs: {_runs_line(runs)}")
            return bool(runs)
        # 마지막 목록과 실행 조회를 모두 공용 전환의 복구 범위 안에 둔다. 목록을
        # 읽는 사이에도 완료 작업이 생길 수 있어 매번 실행을 나중에 확인한다.
        for _ in range(2):
            current = list_instigators(gql, target)
            if not same_catalog(current) or any(i.status != "STOPPED" for i in current.values()):
                print("  정지 목록이 바뀌었거나 모두 STOPPED인지 확인하지 못했다.")
                return True
            if active_runs(gql, target) or clocks.monotonic() >= deadline:
                print("  정지 중 실행이 생겼거나 기한이 지났다.")
                return True
        return False

    def stop_group(group: list[Instigator]) -> bool:
        nonlocal checking_stop
        if group and group[0].is_observer:
            checking_stop = True
            if clocks.monotonic() >= deadline:
                return False
            print(f"phase 4: stop {len(group)} run-status sensor(s)")
        return not _stop_all(gql, group)

    def recover(observers: list[Instigator]) -> None:
        # 마지막 조회 자체가 끊긴 경우도 정지 직전 확인한 감지기만 복구한다.
        # 같은 이름이 다른 종류나 식별자로 대체됐으면 그것은 켜지 않는다.
        try:
            current = list_instigators(gql, target)
        except FreezeError:
            current = {}
        errors = []
        for observer in observers:
            live = current.get(observer.key)
            if live and not same_definition(observer, live):
                errors.append(observer.key)
                continue
            if live and live.status == "RUNNING":
                continue
            try:
                restore(gql, target, observer)
                print(f"  restored {observer.key}")
            except FreezeError:
                errors.append(observer.key)
        recovered = list_instigators(gql, target)
        for observer in observers:
            live = recovered.get(observer.key)
            if not live or not same_definition(observer, live) or live.status != "RUNNING":
                errors.append(observer.key)
        if errors:
            raise FreezeError(f"run-status sensor 복구 실패: {sorted(set(errors))}")

    if not pause_with_observers(
        launchers,
        stop=stop_group,
        drain=drain,
        observers=watching,
        catch_up=caught_up,
        active=busy,
        recover=recover,
    ):
        print("FREEZE_INCOMPLETE — --resume으로 다시 돌려라.")
        return EXIT_INCOMPLETE

    print(f"after: STOPPED={len(items)} active_runs=0")
    print("FREEZE_OK")
    return EXIT_OK


def _instigators_once_loaded(
    gql: Gql,
    target: Target,
    wait: float,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> dict[str, Instigator]:
    """location이 다시 로드될 때까지 ``wait``초 기다린 뒤 instigator를 읽는다.

    회전이 code-server를 다시 띄우면 webserver가 location을 다시 싣기 전까지
    ``repositoryOrError``가 HTTP 200의 ``RepositoryNotFoundError``다 — 전송 층의 5xx 재시도에
    걸리지 않아 곧바로 2로 끝나고 Map location이 얼어 있는 채 남았다.
    """

    deadline = clock() + wait
    while True:
        try:
            return list_instigators(gql, target)
        except LocationNotLoaded as exc:
            left = deadline - clock()
            if left <= 0:
                raise
            print(f"  waiting for code location to load ({exc}) — {int(left)}s left")
            sleep(min(LOCATION_POLL_SECONDS, left))


def _override_lines(items: dict[str, Instigator], started: Sequence[str]) -> list[str]:
    """코드 기본값과 다른 상태로 남은 instigator — 일부러 둔 예외가 아니면 코드로 옮길 drift다."""

    lines = []
    for key in sorted(items):
        item = items[key]
        if item.default_status is None or item.status == item.default_status:
            continue
        how = "이번에 start로 되살림" if key in started else "저장된 상태"
        lines.append(
            f"  override {key}: now={item.status} code_default={item.default_status} ({how})"
            " — 계속 이 상태여야 하면 코드 기본값으로 옮긴다"
        )
    return lines


def cmd_unfreeze(
    gql: Gql,
    target: Target,
    snapshot: Path,
    *,
    dry_run: bool,
    accept_missing: bool = False,
    max_age_hours: float = 48.0,
    location_wait: float = 300.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    recorded = read_snapshot(_absolute(snapshot), target)
    age = now() - recorded.taken_at
    if age > timedelta(hours=max_age_hours):
        print(f"REFUSE: 스냅샷이 {age}만큼 오래됐다(--max-age-hours {max_age_hours}).")
        print("그 뒤에 일부러 끈 instigator를 다시 켤 수 있다.")
        print("확인했으면 --max-age-hours를 늘려라.")
        return EXIT_REFUSED
    items = _instigators_once_loaded(gql, target, location_wait, clock, sleep)
    want_running = sorted(
        key for key, entry in recorded.entries.items() if entry["status"] == "RUNNING"
    )
    _check_sensor_types(recorded, items)
    missing, lowered, restart = restore_plan(
        recorded.entries,
        items,
        running=lambda item: item.status == "RUNNING",
        default=lambda item: item.default_status,
        observer=lambda item: item.is_observer,
    )
    demoted = [items[key] for key in lowered]
    demoted_keys = set(lowered)
    to_start = [items[key] for key in restart]
    kept_stopped = sorted(set(recorded.entries) - set(want_running))
    unexpected = sorted(
        key
        for key, item in items.items()
        if item.status == "RUNNING" and recorded.status(key) != "RUNNING"
    )
    print(
        f"snapshot: taken_at={recorded.taken_at.isoformat()} recorded={len(recorded.entries)} "
        f"running={len(want_running)} kept_stopped={len(kept_stopped)} to_start={len(to_start)}"
    )
    for key in kept_stopped:
        print(f"  keep STOPPED {key}")
    for key in missing:
        print(f"  missing (지금 정의에 없다) {key}")
    for key in unexpected:
        print(f"  note: 스냅샷이 RUNNING으로 적지 않았는데 지금 RUNNING — 건드리지 않는다: {key}")

    failed: list[str] = []
    for item in demoted:
        # 회전이 기본값을 RUNNING→STOPPED로 내렸다 — 되살리지 않고 코드 기본값으로.
        if dry_run:
            print(f"  would reset (코드 기본값이 STOPPED로 내려감) {item.key}")
            continue
        try:
            reset_to_default(gql, target, item)
            print(f"  reset (코드 기본값이 STOPPED로 내려감 — 되살리지 않는다) {item.key}")
        except FreezeError as exc:
            print(f"  ERROR reset {item.key}: {exc}")
            failed.append(item.key)
    observers = {
        key
        for key in want_running
        if key not in demoted_keys
        and (
            (key in items and items[key].is_observer)
            or (recorded.entries[key].get("sensor_type") == "RUN_STATUS" and key not in items)
        )
        and not (accept_missing and key in missing)
    }
    verified = False
    overrides: list[str] = []
    for item in to_start:
        if dry_run:
            how = "reset" if item.default_status == "RUNNING" else "start (override)"
            if how == "reset" and _cron_changed(recorded.entries[item.key], item):
                how = "start+reset (cron이 바뀜)"
            print(f"  would {how} {item.key}")
            continue
        if not item.is_observer and observers and not verified:
            # 응답만 성공했거나 관찰 감지기가 빠졌다면 실행을 만드는 쪽을 켜지 않는다.
            current = list_instigators(gql, target)
            unavailable = sorted(
                key
                for key in observers
                if key in failed
                or key not in current
                or not current[key].is_observer
                or current[key].status != "RUNNING"
            )
            if unavailable:
                print(f"UNFREEZE_INCOMPLETE run-status sensors unavailable={unavailable}")
                return EXIT_INCOMPLETE
            verified = True
        try:
            how = restore(
                gql, target, item, cron_changed=_cron_changed(recorded.entries[item.key], item)
            )
            print(f"  {how} {item.key}")
            if how == "started":
                overrides.append(item.key)
        except FreezeError as exc:
            print(f"  ERROR restore {item.key}: {exc}")
            failed.append(item.key)
    if dry_run:
        print("UNFREEZE_DRY_RUN")
        return EXIT_OK

    after = list_instigators(gql, target)
    _check_sensor_types(recorded, after)
    mismatch = sorted(
        key
        for key in want_running
        if key not in missing
        and key not in demoted_keys
        and (key not in after or after[key].status != "RUNNING")
    )
    mismatch += sorted(
        key for key in demoted_keys if key not in after or after[key].status != "STOPPED"
    )
    print(f"after: {_summary(after)}")
    for line in _override_lines(after, overrides):
        print(line)
    print(
        "note: 창 동안(taken_at 이후) 놓친 cron tick은 reset한 schedule만 마지막 한 번을 바로 "
        "돌린다. start·start+reset한 월간·주간 schedule의 tick이 창 안에 있었으면 수동 실행을 "
        "검토하라."
    )
    if failed or mismatch or (missing and not accept_missing):
        print(f"UNFREEZE_INCOMPLETE failed={failed} mismatch={mismatch} missing={missing}")
        return EXIT_INCOMPLETE
    restored = snapshot.with_name(f"{snapshot.name}.restored-{now().strftime('%Y%m%dT%H%M%SZ')}")
    os.replace(snapshot, restored)
    print(f"snapshot archived: {restored}")
    print("UNFREEZE_OK" + (f" (accepted missing={missing})" if missing else ""))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="instigator·run 상태(읽기 전용)")
    status.add_argument("--snapshot", type=Path)
    freeze = sub.add_parser("freeze", help="스냅샷 → launcher STOP → run 0 → run-status STOP")
    freeze.add_argument("--snapshot", type=Path, required=True)
    freeze.add_argument("--resume", action="store_true", help="기존 스냅샷으로 이어 한다")
    freeze.add_argument("--dry-run", action="store_true")
    freeze.add_argument("--wait-timeout", type=float, default=3600.0)
    freeze.add_argument("--settle", type=float, default=90.0)
    freeze.add_argument("--poll", type=float, default=30.0)
    freeze.add_argument("--max-age-hours", type=float, default=24.0)
    freeze.add_argument(
        "--include-state",
        action="store_true",
        help="호환용 옵션. 항상 모든 Map 작업을 기다린다.",
    )
    unfreeze = sub.add_parser("unfreeze", help="스냅샷의 RUNNING만 복원")
    unfreeze.add_argument("--snapshot", type=Path, required=True)
    unfreeze.add_argument("--dry-run", action="store_true")
    unfreeze.add_argument("--accept-missing", action="store_true")
    unfreeze.add_argument("--max-age-hours", type=float, default=48.0)
    unfreeze.add_argument(
        "--location-wait",
        type=float,
        default=300.0,
        help="회전 직후 location이 다시 로드될 때까지 기다리는 초",
    )
    return parser


def main(argv: Sequence[str] | None = None, gql: Gql | None = None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)  # 운영 로그로 옮겨도 진행이 바로 보이게
    target = Target(
        location=os.environ.get("KTM_DAGSTER_FREEZE_LOCATION", DEFAULT_LOCATION),
        repository=os.environ.get("KTM_DAGSTER_FREEZE_REPOSITORY", DEFAULT_REPOSITORY),
    )
    snapshot: Path | None = args.snapshot
    existed = bool(snapshot and snapshot.is_absolute() and snapshot.exists())
    try:
        if gql is None:
            gql = http_transport(
                os.environ.get("KTM_DAGSTER_FREEZE_GRAPHQL_URL", DEFAULT_URL),
                auth_file=os.environ.get("KTM_DAGSTER_FREEZE_BASIC_AUTH_FILE") or None,
            )
        if args.command == "status":
            return cmd_status(gql, target, args.snapshot)
        if args.command == "unfreeze":
            code = cmd_unfreeze(
                gql,
                target,
                args.snapshot,
                dry_run=args.dry_run,
                accept_missing=args.accept_missing,
                max_age_hours=args.max_age_hours,
                location_wait=args.location_wait,
            )
        else:
            code = cmd_freeze(
                gql,
                target,
                args.snapshot,
                dry_run=args.dry_run,
                resume=args.resume,
                wait_timeout=args.wait_timeout,
                settle=args.settle,
                poll=args.poll,
                max_age_hours=args.max_age_hours,
                include_state=args.include_state,
            )
    except FreezeError as exc:
        print(f"ERROR {exc}")
        code = EXIT_ERROR
    if args.command == "freeze":
        # 호출 전에 있던 파일은 --resume으로 이어 받았을 때만 이번 호출의 것이다.
        _rollback_hint(args.snapshot, code, dry_run=args.dry_run, owned=args.resume or not existed)
    elif args.command == "unfreeze":
        _retry_hint(args.snapshot, target, code, dry_run=args.dry_run)
    return code


def _rollback_hint(snapshot: Path, code: int, *, dry_run: bool, owned: bool) -> None:
    """freeze가 일부를 멈춘 채 끝났을 수 있으면(1·2) 되돌리는 길을 적는다.

    이번 호출이 스냅샷을 썼거나 ``--resume``으로 이어 받았을 때만 적는다(``owned``). 호출 전에 있던
    남의 파일(창 스냅샷)을 가리키면 그 unfreeze가 창을 접는다. 거부(3)는 아무것도 바꾸지 않았으므로
    적지 않는다. 자동 회전 스크립트도 같은 규칙을 따른다(scripts/n150/README.md §Dagster freeze).
    """

    if dry_run or not owned or code not in (EXIT_INCOMPLETE, EXIT_ERROR):
        return
    if not snapshot.is_absolute() or not snapshot.exists():
        return
    print(f"rollback: 접으려면 unfreeze --snapshot {snapshot} (부분 freeze도 스냅샷대로 되살린다)")
    print(f"rollback: 이어 하려면 원인을 본 뒤 freeze --snapshot {snapshot} --resume")


def _retry_hint(snapshot: Path, target: Target, code: int, *, dry_run: bool) -> None:
    """unfreeze가 1·2로 끝나 읽히는 스냅샷이 남았으면 Map location이 (일부) 얼어 있다고 적는다.

    회전 직후가 가장 흔하다 — location이 다시 로드되지 않았거나(2) 회전이 instigator 이름을
    지웠다(1, ``missing``). 스냅샷이 남아 있는 동안 다음 freeze는 그 파일로 거부(3)한다.
    """

    if dry_run or code not in (EXIT_INCOMPLETE, EXIT_ERROR):
        return
    if not snapshot.is_absolute():
        return
    try:
        read_snapshot(snapshot, target)
    except FreezeError:
        return  # 없거나 깨진 파일 — 되살릴 기준이 아니다.
    print(f"retry: Map location이 아직 (일부) 얼어 있다 — 스냅샷 {snapshot}이 남았다.")
    print(
        "retry: 2면 location 로드를 기다렸다 같은 unfreeze를 다시 돌리고(--location-wait), "
        "1이면 missing·mismatch를 확인한 뒤 다시 돌리거나 --accept-missing으로 마친다."
    )


if __name__ == "__main__":
    sys.exit(main())
