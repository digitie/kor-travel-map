"""운영 콘솔 Dagster GraphQL — 명명 operation 레지스트리·scope 주입·run 관찰 캐시(설계 §4.10·§6.1).

브리지(:mod:`kortravelmap.api.ops_bridge`)와 동작(:mod:`kortravelmap.api.ops_actions`)이 쓰는
Dagster GraphQL 경로는 이 모듈 하나다.

- **프로세스 수명 client 하나**: ``httpx.AsyncClient``를 앱 lifespan에서 한 번 만들고(keep-alive)
  모든 호출을 common ``bounded_request``(응답 4 MiB·전체 deadline 10초·redirect 금지)로 보낸다.
  수집 화면의 호출만 30초다(코드 위치를 다시 읽는 데 오래 걸린다).
  종전 Map 경로(요청마다 client 생성)는 운영 콘솔에서 쓰지 않는다.
- **명명 operation만**: 문서는 서버 상수다(``KtOps*``). 런타임에 조립하지 않는다. common 브리지가
  보내는 ``KtOpsRunsUpdatedSince``·``KtOpsRunEvents``는 같은 이름의 **확장 문서**로 보낸다 —
  common이 읽는 field는 모두 그대로 두고 run ``tags``와 실패 이벤트의 ``error`` 원인 사슬을 더한다.
  그래서 run 요약(trigger)·실패 서명 구성 요소가 추가 GraphQL 호출 없이 같은 응답에서 나온다.
- **scope**: Map의 ``(repositoryLocationName, repositoryName)`` 하나. run 조회 결과의
  ``repositoryOrigin``이 그 밖이면 common 브리지가 버리고, 동작은
  :meth:`MapDagsterGraphQL.run_for_action`이
  ``None``(run_not_found)으로 거절한다.
- **관찰 캐시**: 확장 응답에서 run별 tag·실패 이벤트를 run_id 키의 유계 dict에 둔다. 브리지가 run
  종료를 기록하기 전에 마지막 위치와 대조한다. 재시작·leader 이전으로 이력이 끊긴 실패 실행은
  transaction 밖에서 처음부터 읽고 검증할 수 없으면 해당 실행만 다음 주기로 미룬다.
- **``launchIdempotentRun`` 호환**: common ``execute_run_action``(원본 run당 재실행 1회 고정 키)과
  ``job.launch``(파생 제출 키)는 kor-travel-common 확장 webserver의 ``launchIdempotentRun``을 쓴다.
  공유 Dagster webserver가 그 확장 없이 떠 있으면(필드 없음 검증 오류) 같은 요청 식별자를 run tag
  ``kortravel/idempotent-request``로 찾고, 없을 때만 표준 ``launchRun``에 그 tag를 달아 보낸다 —
  같은 식별자가 같은 run으로 수렴한다(찾기와 실행 사이의 짧은 경쟁 창은 남는다; 같은
  ``action_id``의 동시 요청은 ``ops_action`` in_progress가 먼저 막는다).
"""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

import httpx
from kortravelcommon.dagster_ops import GraphQL
from kortravelcommon.dagster_run_scope import matches_run, matches_run_events
from kortravelcommon.http import bounded_request
from kortravelcommon.ops.dagster_bridge import OPERATIONS as COMMON_OPERATIONS
from kortravelcommon.ops.dagster_bridge import DagsterUnavailable, DeferBridgeRun
from kortravelcommon.ops.dagster_events import EventCursorError, next_event_cursor

from kortravelmap.api.dagster_graphql import REPOSITORY_RUN_TAG_KEY, tick_window_variables

__all__ = [
    "IDEMPOTENT_REQUEST_TAG",
    "MAP_OPERATIONS",
    "RUN_FILTER_OPERATIONS",
    "FailureObservation",
    "MapDagsterGraphQL",
    "RunObservation",
]

logger = logging.getLogger("kortravelmap.api.ops_dagster")

#: ``runsOrError(filter:)``를 보내는 operation — ``_inject_run_scope``가 좁힌다.
RUN_FILTER_OPERATIONS: Final[frozenset[str]] = frozenset(
    {"KtOpsRunsUpdatedSince", "KtOpsRunsByTag", "KtOpsActiveRuns"}
)

#: ``launchIdempotentRun`` 미지원 webserver에서 같은 요청 식별자를 찾는 run tag.
IDEMPOTENT_REQUEST_TAG: Final[str] = "kortravel/idempotent-request"

_MAX_RESPONSE_BYTES: Final[int] = 4 * 1024 * 1024
_TOTAL_TIMEOUT_SECONDS: Final[float] = 10.0
#: 수집 화면의 호출. 주기를 저장하면 코드 위치를 다시 읽을 때까지 기다린다.
_COLLECTION_TIMEOUT_SECONDS: Final[float] = 30.0
_CACHE_SIZE: Final[int] = 4096
#: 실패 run 상세의 쪽 크기·주기별 상한(500 × 200 = 이벤트 10만). common 브리지 page_limit와
#: 같은 500 — 실패 이벤트의 원인 사슬(stack 포함)이 실려도 응답 상한 4 MiB 안에 들게.
_DETAIL_PAGE_LIMIT: Final[int] = 500
_DETAIL_MAX_PAGES: Final[int] = 200
#: Dagster wrapper를 벗기는 깊이(common ``signature.MAX_CAUSE_DEPTH``와 같다).
_CAUSE_DEPTH: Final[int] = 8
#: stack을 함께 읽는 원인 깊이(앱 frame은 대개 첫 두세 단계 안에 있다 — 응답 크기 상한).
_STACK_DEPTH: Final[int] = 4


def _error_tree(depth: int = 0) -> str:
    """``PythonError`` 원인 사슬 선택(런타임 조립이 아니라 모듈 import 때 한 번 만드는 상수)."""
    fields = "className message stack" if depth < _STACK_DEPTH else "className"
    if depth >= _CAUSE_DEPTH:
        return fields
    return f"{fields} cause {{ {_error_tree(depth + 1)} }}"


_ERROR_TREE: Final[str] = _error_tree()

#: 브리지·동작이 보내는 문서 전부(이름 = operation 이름). ``test_ops_dagster_graphql_schema``가
#: 설치된 dagster-graphql 스키마로 모두 검증한다.
MAP_OPERATIONS: Final[Mapping[str, str]] = {
    "KtOpsBridgeRunScope": COMMON_OPERATIONS["KtOpsBridgeRunScope"],
    # 일정마다 싣는 job과 자료. 수집 화면이 갱신 정책을 볼 때 쓴다.
    "KtOpsScheduleTargets": """
query KtOpsScheduleTargets($repositorySelector: RepositorySelector!) {
  repositoryOrError(repositorySelector: $repositorySelector) {
    __typename
    ... on Repository {
      name location { name }
      schedules { name pipelineName tags { key value } }
    }
  }
}
""",
    "KtOpsServerSchedules": """
query KtOpsServerSchedules($repositorySelector: RepositorySelector!) {
  repositoryOrError(repositorySelector: $repositorySelector) {
    __typename
    ... on Repository {
      name location { name }
      jobs { name tags { key value } runTags { key value } }
      schedules {
        name cronSchedule executionTimezone pipelineName tags { key value }
        scheduleState { status }
        metadataEntries { label ... on TextMetadataEntry { text } }
      }
    }
  }
}
""",
    "KtOpsActiveRuns": """
query KtOpsActiveRuns($filter: RunsFilter!) {
  runs: runsOrError(filter: $filter, limit: 100) {
    __typename
    ... on Runs { results { runId pipelineName startTime tags { key value } } }
  }
}
""",
    "KtOpsSensors": """
query KtOpsSensors($repositorySelector: RepositorySelector!) {
  repositoryOrError(repositorySelector: $repositorySelector) {
    __typename
    ... on Repository {
      name location { name }
      sensors { name sensorState { status } }
    }
  }
}
""",
    # common 브리지 operation의 확장 — common이 읽는 field는 그대로, tags만 더한다.
    "KtOpsRunsUpdatedSince": """
query KtOpsRunsUpdatedSince($filter: RunsFilter!, $cursor: String, $limit: Int!) {
  runsOrError(filter: $filter, cursor: $cursor, limit: $limit) {
    __typename
    ... on Runs {
      results {
        runId
        jobName
        status
        updateTime
        startTime
        endTime
        repositoryOrigin { repositoryLocationName repositoryName }
        tags { key value }
      }
    }
    ... on PythonError { message }
    ... on InvalidPipelineRunsFilterError { message }
  }
}
""",
    # common 브리지 operation의 확장 — 실패 이벤트의 원인 사슬(서명 구성 요소)을 더한다.
    "KtOpsRunEvents": f"""
query KtOpsRunEvents($runId: ID!, $afterCursor: String, $limit: Int) {{
  logsForRun(runId: $runId, afterCursor: $afterCursor, limit: $limit) {{
    __typename
    ... on EventConnection {{
      cursor
      hasMore
      events {{
        __typename
        ... on MessageEvent {{ runId message timestamp level stepKey eventType }}
        ... on ExecutionStepFailureEvent {{ error {{ {_ERROR_TREE} }} }}
        ... on RunFailureEvent {{ error {{ {_ERROR_TREE} }} }}
      }}
    }}
    ... on PythonError {{ message }}
    ... on RunNotFoundError {{ message }}
  }}
}}
""",
    # 캐시가 빈 실패 run의 tag(재시작·leader 이전 뒤). 로그는 ``KtOpsRunEvents``를 처음부터 쪽마다
    # 읽는다.
    "KtOpsRunTags": """
query KtOpsRunTags($runId: ID!) {
  runOrError(runId: $runId) {
    __typename
    ... on Run {
      runId
      repositoryOrigin { repositoryLocationName repositoryName }
      tags { key value }
    }
  }
}
""",
    "KtOpsRunForAction": """
query KtOpsRunForAction($runId: ID!) {
  runOrError(runId: $runId) {
    __typename
    ... on Run {
      runId
      status
      canTerminate
      jobName
      mode
      solidSelection
      stepKeysToExecute
      assetSelectionCount
      assetCheckSelectionCount
      repositoryOrigin { repositoryLocationName repositoryName }
      tags { key value }
    }
  }
}
""",
    "KtOpsTerminateRun": """
mutation KtOpsTerminateRun($runId: String!, $policy: TerminateRunPolicy!) {
  terminateRun(runId: $runId, terminatePolicy: $policy) {
    __typename
    ... on TerminateRunSuccess { run { runId status } }
    ... on TerminateRunFailure { message }
    ... on RunNotFoundError { message }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
""",
    "KtOpsRunsByTag": """
query KtOpsRunsByTag($filter: RunsFilter!) {
  runsOrError(filter: $filter, limit: 5) {
    __typename
    ... on Runs {
      results {
        runId
        status
        repositoryOrigin { repositoryLocationName repositoryName }
      }
    }
    ... on PythonError { message }
    ... on InvalidPipelineRunsFilterError { message }
  }
}
""",
    "KtOpsLaunchIdempotentRun": """
mutation KtOpsLaunchIdempotentRun($requestId: String!, $params: ExecutionParams!) {
  launchIdempotentRun(requestId: $requestId, executionParams: $params) {
    __typename
    ... on IdempotentLaunchRunSuccess { run { runId } }
    ... on PythonError { message }
  }
}
""",
    "KtOpsLaunchRun": """
mutation KtOpsLaunchRun($params: ExecutionParams!) {
  launchRun(executionParams: $params) {
    __typename
    ... on LaunchRunSuccess { run { runId } }
    ... on PipelineNotFoundError { message }
    ... on RunConfigValidationInvalid { pipelineName }
    ... on InvalidSubsetError { message }
    ... on RunConflict { message }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
""",
    "KtOpsCatalogStates": """
query KtOpsCatalogStates(
  $repositorySelector: RepositorySelector!, $scheduleTicksAfter: Float!, $sensorTicksAfter: Float!
) {
  repositoryOrError(repositorySelector: $repositorySelector) {
    __typename
    ... on Repository {
      schedules {
        name
        pipelineName
        defaultStatus
        scheduleState {
          id
          selectorId
          status
          ticks(limit: 1, afterTimestamp: $scheduleTicksAfter) {
            status timestamp runIds error { className }
          }
        }
        futureTicks(limit: 1) { results { timestamp } }
      }
      sensors {
        name
        defaultStatus
        sensorState {
          id
          selectorId
          status
          ticks(limit: 1, afterTimestamp: $sensorTicksAfter) {
            status timestamp runIds error { className }
          }
        }
      }
    }
    ... on RepositoryNotFoundError { message }
    ... on PythonError { message }
  }
  workspaceOrError {
    __typename
    ... on Workspace {
      locationEntries {
        name
        loadStatus
        locationOrLoadError { __typename ... on PythonError { className } }
      }
    }
    ... on PythonError { message }
  }
}
""",
    "KtOpsStartSensor": """
mutation KtOpsStartSensor($selector: SensorSelector!) {
  startSensor(sensorSelector: $selector) {
    __typename
    ... on Sensor { sensorState { status } }
    ... on SensorNotFoundError { message }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
""",
    "KtOpsStopSensor": """
mutation KtOpsStopSensor($id: String!, $originId: String!, $selectorId: String!) {
  stopSensor(id: $id, jobOriginId: $originId, jobSelectorId: $selectorId) {
    __typename
    ... on StopSensorMutationResult { instigationState { status } }
    ... on UnauthorizedError { message }
    ... on PythonError { message }
  }
}
""",
}


@dataclass(frozen=True)
class FailureObservation:
    """실패 run의 서명 구성 요소 원천(가리기 전 원문 — 저장 전에 호출자가 가린다)."""

    step_key: str | None
    error: dict[str, Any] | None
    message: str | None


@dataclass
class RunObservation:
    """한 run에서 관찰한 tag·실패 이벤트(확장 문서 응답)."""

    run_id: str
    tags: dict[str, str] = field(default_factory=dict)
    step_failure: FailureObservation | None = None
    run_failure: FailureObservation | None = None
    max_runtime_exceeded: bool = False
    #: run tag를 실제로 읽었는가(빈 tag와 "모름"을 가른다 — trigger 유도).
    tags_known: bool = False
    #: 이 프로세스가 이 run의 로그를 처음부터(``afterCursor`` 없음) 읽기 시작했는가.
    from_start: bool = False
    #: 처음부터 끝까지(``hasMore`` 거짓) 다 읽었는가 — 거짓이면 종료 콜백이 다시 읽는다.
    complete: bool = False
    cursor: str | None = None

    @property
    def failure(self) -> FailureObservation | None:
        """서명에 쓸 실패 — step 실패가 있으면 그것(원인이 가장 구체적), 없으면 run 실패."""
        return self.step_failure or self.run_failure


def _tags(raw: object) -> dict[str, str]:
    tags: dict[str, str] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                key, value = item.get("key"), item.get("value")
                if isinstance(key, str) and isinstance(value, str):
                    tags[key] = value
    return tags


def _combined_error(error: object) -> dict[str, Any] | None:
    """원인 사슬의 stack을 한 줄 목록으로 합친다 — common ``app_frame``은 top ``stack``만 보므로
    wrapper 아래 앱 frame을 찾게 원인 쪽 stack까지 이어 붙인다(가장 깊은 앱 frame이 이긴다)."""
    if not isinstance(error, dict):
        return None
    stack: list[str] = []
    current: object = error
    while isinstance(current, dict):
        raw = current.get("stack")
        if isinstance(raw, list):
            stack.extend(str(line) for line in raw)
        current = current.get("cause")
    combined = dict(error)
    combined["stack"] = stack
    return combined


_MAX_RUNTIME_MARKERS: Final[tuple[str, ...]] = (
    "exceeding maximum runtime",
    "Exceeded maximum runtime",
)


def _observe_events(observation: RunObservation, events: object) -> None:
    if not isinstance(events, list):
        return
    for event in events:
        if not isinstance(event, dict):
            continue
        message = event.get("message")
        if isinstance(message, str) and any(m in message for m in _MAX_RUNTIME_MARKERS):
            observation.max_runtime_exceeded = True
        typename = event.get("__typename")
        if typename == "ExecutionStepFailureEvent":
            step_key = event.get("stepKey")
            observation.step_failure = FailureObservation(
                step_key=step_key if isinstance(step_key, str) else None,
                error=_combined_error(event.get("error")),
                message=message if isinstance(message, str) else None,
            )
        elif typename == "RunFailureEvent":
            observation.run_failure = FailureObservation(
                step_key=None,
                error=_combined_error(event.get("error")),
                message=message if isinstance(message, str) else None,
            )


class MapDagsterGraphQL:
    """Map 코드 위치 하나의 운영 콘솔 GraphQL 클라이언트(common ``GraphQLExecutor`` 프로토콜)."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        location: str,
        repository: str,
        cache_size: int = _CACHE_SIZE,
    ) -> None:
        self._client = client
        self._url = url
        self.location = location
        self.repository = repository
        self._cache: OrderedDict[str, RunObservation] = OrderedDict()
        self._cache_size = cache_size
        self._idempotent_supported: bool | None = None

    # 전송 ------------------------------------------------------------------
    async def _post(
        self,
        document: str,
        variables: Mapping[str, Any],
        name: str | None,
        *,
        accept_client_errors: bool = False,
        wait_seconds: float | None = None,
    ) -> Any:
        body: dict[str, Any] = {"query": document, "variables": dict(variables)}
        if name is not None:
            body["operationName"] = name
        # client에 정한 시간은 응답이 오지 않는 동안에도 걸리므로 전체 시간과 함께 늘린다.
        longer: dict[str, Any] = (
            {} if wait_seconds is None else {"timeout": httpx.Timeout(wait_seconds, connect=5.0)}
        )
        try:
            response = await bounded_request(
                self._client,
                "POST",
                self._url,
                json=body,
                max_response_bytes=_MAX_RESPONSE_BYTES,
                total_timeout_seconds=wait_seconds or _TOTAL_TIMEOUT_SECONDS,
                **longer,
            )
        except httpx.HTTPError as exc:
            raise DagsterUnavailable(type(exc).__name__) from exc
        client_error = accept_client_errors and 400 <= response.status_code < 500
        if response.status_code != 200 and not client_error:
            raise DagsterUnavailable(f"HTTP_{response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise DagsterUnavailable("BAD_JSON") from exc

    async def execute(self, operation: str, variables: Mapping[str, Any]) -> dict[str, Any]:
        """명명 operation을 보내 ``data``를 돌려준다(오류·비정상 응답은 ``DagsterUnavailable``)."""
        document = MAP_OPERATIONS.get(operation)
        if document is None:
            raise ValueError(f"등록되지 않은 operation: {operation}")
        # 브리지 폴링과 sensor 조작 전 조회 모두 요청 시점의 같은 창을 적용한다.
        if operation == "KtOpsCatalogStates":
            variables = {**variables, **tick_window_variables()}
        variables = self._inject_run_scope(operation, variables)
        payload = await self._post(document, variables, operation)
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or payload.get("errors"):
            raise DagsterUnavailable("GRAPHQL_ERROR")
        self._observe(operation, variables, data)
        return data

    def _inject_run_scope(
        self, operation: str, variables: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """run filter 조회에 이 코드 위치의 repository tag를 서버가 주입한다(설계 §4.10 scope).

        common 브리지는 ``dagster/code_location`` tag로만 좁히고 응답의 ``repositoryOrigin``으로
        다시 거른다. Map은 다른 run 조회와 같은 hidden tag(``.dagster/repository``,
        ``DagsterUrls.runs_filter``)도 AND로 더해 공유 webserver가 다른 프로젝트 run을 아예
        돌려주지 않게 한다.
        """
        if operation not in RUN_FILTER_OPERATIONS:
            return variables
        return {**variables, "filter": self._repository_filter(variables.get("filter") or {})}

    def _repository_filter(self, value: Mapping[str, Any]) -> dict[str, Any]:
        filt = dict(value)
        tag = {"key": REPOSITORY_RUN_TAG_KEY, "value": f"{self.repository}@{self.location}"}
        tags = [t for t in filt.get("tags") or [] if isinstance(t, dict)]
        if tag not in tags:
            tags.append(tag)
        filt["tags"] = tags
        return filt

    # common ``execute_run_action``용 (문서, 변수) → payload -------------------
    def run_action_graphql(self) -> GraphQL:
        """common ``dagster_ops.execute_run_action``이 요구하는 호출 형태.

        common 모듈의 고정 문서만 보낸다(그 모듈 상수 집합 밖의 문서는 거부).
        ``launchIdempotentRun``을 쓰는 문서는 :meth:`launch_idempotent`가 호환 경로로 보낸다.
        """
        from kortravelcommon import dagster_ops

        allowed = {
            value
            for name, value in vars(dagster_ops).items()
            if name.startswith("_") and isinstance(value, str) and "{" in value
        }

        async def call(document: str, variables: dict[str, object]) -> dict[str, Any]:
            if document not in allowed:
                raise ValueError("common dagster_ops 밖의 GraphQL 문서는 보내지 않는다.")
            if "launchIdempotentRun" in document:
                request_id = str(variables.get("requestId"))
                params = variables.get("params")
                if not isinstance(params, dict):
                    raise ValueError("launchIdempotentRun params가 없다.")
                run_id = await self.launch_idempotent(request_id, params)
                if run_id is None:
                    return {"data": {"launchIdempotentRun": {"__typename": "PythonError"}}}
                return {
                    "data": {
                        "launchIdempotentRun": {
                            "__typename": "IdempotentLaunchRunSuccess",
                            "run": {"runId": run_id},
                        }
                    }
                }
            payload = await self._post(document, variables, None)
            if not isinstance(payload, dict):
                raise DagsterUnavailable("BAD_JSON")
            return payload

        return call

    async def common_graphql(self, document: str, variables: dict[str, object]) -> dict[str, Any]:
        """공용 수집 화면의 실행 조회도 Map 저장소로 좁힌다."""
        if document.startswith("query OpsActiveRuns "):
            document = MAP_OPERATIONS["KtOpsActiveRuns"]
            variables = {"filter": {"statuses": ["STARTING", "STARTED", "CANCELING"]}}
        if "runsOrError" in document:
            # 한 요청에 묶인 각 job과 시간대의 필터를 보존하면서 저장소 태그를 더한다.
            names = re.findall(r"runsOrError\(filter:\s*\$(\w+)", document)
            if len(names) != document.count("runsOrError"):
                raise DagsterUnavailable("UNKNOWN_RUN_FILTER")
            variables = dict(variables)
            for name in names:
                value = variables.get(name)
                if not isinstance(value, dict):
                    raise DagsterUnavailable("MISSING_RUN_FILTER")
                variables[name] = self._repository_filter(value)
        payload = await self._post(
            document, variables, None, wait_seconds=_COLLECTION_TIMEOUT_SECONDS
        )
        if not isinstance(payload, dict):
            raise DagsterUnavailable("BAD_JSON")
        return payload

    async def collection_repository(self, operation: str) -> dict[str, Any]:
        """요청과 응답 양쪽에서 Map 코드 위치와 저장소를 확인한다."""
        selector = {"repositoryName": self.repository, "repositoryLocationName": self.location}
        payload = await self.common_graphql(
            MAP_OPERATIONS[operation], {"repositorySelector": selector},
        )
        data = payload.get("data")
        repo = data.get("repositoryOrError") if isinstance(data, dict) else None
        if (
            payload.get("errors") or not isinstance(repo, dict)
            or repo.get("__typename") != "Repository" or repo.get("name") != self.repository
            or not isinstance(location := repo.get("location"), dict)
            or location.get("name") != self.location
        ):
            raise DagsterUnavailable("REPOSITORY_UNAVAILABLE")
        return repo

    async def schedule_targets(self) -> list[dict[str, Any]]:
        """Map 일정마다 ``name``, ``pipelineName``, ``tags``."""
        repository = await self.collection_repository("KtOpsScheduleTargets")
        return list(repository["schedules"])

    # 멱등 실행 ----------------------------------------------------------------
    async def find_runs_by_tag(self, key: str, value: str) -> list[dict[str, Any]]:
        """이 코드 위치의 run 가운데 tag가 맞는 것(최대 5)."""
        return await self.find_runs_by_tags({key: value})

    async def find_runs_by_tags(self, tags: Mapping[str, str]) -> list[dict[str, Any]]:
        """이 코드 위치의 run 가운데 tag가 **모두** 맞는 것(최대 5, Dagster tag 조건은 AND)."""
        data = await self.execute(
            "KtOpsRunsByTag",
            {"filter": {"tags": [
                *({"key": k, "value": v} for k, v in tags.items()),
                {"key": "dagster/code_location", "value": self.location},
            ]}},
        )
        result = data.get("runsOrError") or {}
        if result.get("__typename") != "Runs":
            raise DagsterUnavailable(str(result.get("__typename") or "NO_RESULT"))
        runs: list[dict[str, Any]] = []
        for item in result.get("results") or []:
            if isinstance(item, dict) and matches_run(
                item, location=self.location, repository=self.repository
            ):
                runs.append(item)
        return runs

    async def launch_idempotent(self, request_id: str, params: Mapping[str, Any]) -> str | None:
        """같은 ``request_id``는 같은 run으로 수렴한다. run_id 또는 실행 거절이면 ``None``.

        상위 응답을 못 받으면 ``DagsterUnavailable``(호출자는 ``unknown``).
        """
        if self._idempotent_supported is not False:
            # 확장이 없는 webserver는 검증 오류를 200 또는 4xx로 준다 — 둘 다 본문을 읽는다.
            payload = await self._post(
                MAP_OPERATIONS["KtOpsLaunchIdempotentRun"],
                {"requestId": request_id, "params": dict(params)},
                "KtOpsLaunchIdempotentRun",
                accept_client_errors=True,
            )
            errors = payload.get("errors") if isinstance(payload, dict) else None
            if errors and _field_missing(errors, "launchIdempotentRun"):
                self._idempotent_supported = False
                logger.info("Dagster webserver에 launchIdempotentRun이 없다 — tag 호환 경로를 쓴다")
            else:
                data = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(data, dict) or errors:
                    raise DagsterUnavailable("GRAPHQL_ERROR")
                self._idempotent_supported = True
                result = data.get("launchIdempotentRun") or {}
                if result.get("__typename") != "IdempotentLaunchRunSuccess":
                    return None
                run_id = (result.get("run") or {}).get("runId")
                return str(run_id) if run_id else None
        existing = await self.find_runs_by_tag(IDEMPOTENT_REQUEST_TAG, request_id)
        if existing:
            return str(existing[0]["runId"])
        launch = dict(params)
        metadata = dict(launch.get("executionMetadata") or {})
        tags = [t for t in metadata.get("tags") or [] if isinstance(t, dict)]
        tags.append({"key": IDEMPOTENT_REQUEST_TAG, "value": request_id})
        metadata["tags"] = tags
        launch["executionMetadata"] = metadata
        data = await self.execute("KtOpsLaunchRun", {"params": launch})
        result = data.get("launchRun") or {}
        if result.get("__typename") != "LaunchRunSuccess":
            return None
        run_id = (result.get("run") or {}).get("runId")
        return str(run_id) if run_id else None

    # 동작용 run 조회 ----------------------------------------------------------
    async def run_for_action(self, run_id: str) -> dict[str, Any] | None:
        """scope 안의 run(없거나 다른 코드 위치면 ``None`` — 존재를 숨긴다)."""
        data = await self.execute("KtOpsRunForAction", {"runId": run_id})
        run = data.get("runOrError") or {}
        if run.get("__typename") != "Run":
            if run.get("__typename") == "RunNotFoundError":
                return None
            raise DagsterUnavailable(str(run.get("__typename") or "NO_RESULT"))
        if not matches_run(
            run, location=self.location, repository=self.repository, expected_run_id=run_id
        ):
            return None
        return run

    # 관찰 ---------------------------------------------------------------------
    def _slot(self, run_id: str) -> RunObservation:
        observation = self._cache.get(run_id)
        if observation is None:
            observation = RunObservation(run_id=run_id)
            self._cache[run_id] = observation
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(run_id)
        return observation

    def _observe(self, operation: str, variables: Mapping[str, Any], data: dict[str, Any]) -> None:
        if operation == "KtOpsRunsUpdatedSince":
            result = data.get("runsOrError") or {}
            if not isinstance(result, dict) or result.get("__typename") != "Runs":
                return
            for item in result.get("results") or []:
                if not isinstance(item, dict) or not isinstance(item.get("runId"), str):
                    continue
                if not matches_run(item, location=self.location, repository=self.repository):
                    self._cache.pop(item["runId"], None)
                    continue
                slot = self._slot(item["runId"])
                slot.tags = _tags(item.get("tags"))
                slot.tags_known = isinstance(item.get("tags"), list)
            return
        run_id = variables.get("runId")
        if not isinstance(run_id, str) or not run_id.strip():
            if operation == "KtOpsRunEvents":
                raise DeferBridgeRun("EVENT_RUN_MISMATCH")
            return
        if operation == "KtOpsBridgeRunScope":
            if matches_run(
                data.get("pipelineRunOrError"), location=self.location,
                repository=self.repository, expected_run_id=run_id,
            ):
                self._slot(run_id)
            else:
                self._cache.pop(run_id, None)
        elif operation == "KtOpsRunEvents":
            try:
                self._observe_page(run_id, variables.get("afterCursor"), data.get("logsForRun"))
            except DeferBridgeRun:
                self._cache.pop(run_id, None)
                raise

    def _observe_page(self, run_id: str, after: str | None, conn: object) -> None:
        """페이지 전체의 소속과 진행을 검증한 뒤에만 관찰을 갱신한다."""
        if isinstance(conn, dict) and conn.get("__typename") == "PythonError":
            # 실제 Dagster 장애는 전체 브리지의 기존 backoff·상태 보고 경로를 유지한다.
            raise DagsterUnavailable("PythonError")
        if not isinstance(conn, dict) or conn.get("__typename") != "EventConnection":
            raise DeferBridgeRun("EVENT_CONNECTION_UNVERIFIED")
        events = conn.get("events")
        if not matches_run_events(events, run_id):
            raise DeferBridgeRun("EVENT_RUN_MISMATCH")
        cursor = conn.get("cursor")
        if not isinstance(cursor, str) or not cursor.strip():
            raise DeferBridgeRun("EVENT_CURSOR_INVALID")
        try:
            more = next_event_cursor(after=after, has_more=conn.get("hasMore"), cursor=cursor)
        except EventCursorError as exc:
            raise DeferBridgeRun("EVENT_CURSOR_INVALID") from exc

        # 소속을 확인한 실행만 캐시한다. 처음부터 읽은 이력이 없으면 종료 준비 때 복원한다.
        observation = self._cache.get(run_id)
        if observation is None:
            return
        # 주기마다 원장의 꼬리를 겹쳐 읽어도 처음부터 검증한 연속 구간은 잃지 않는다.
        # 다른 위치의 쪽도 위에서 검증하지만 그 내용을 중간에 이어 붙이지는 않는다.
        if observation.from_start and not observation.complete and after != observation.cursor:
            return
        if after is None or after != observation.cursor:
            observation = RunObservation(
                run_id=run_id, tags=observation.tags, tags_known=observation.tags_known,
                from_start=after is None,
            )
            self._cache[run_id] = observation
        _observe_events(observation, events)
        observation.cursor = cursor
        observation.complete = observation.from_start and more is None

    def observation(self, run_id: str) -> RunObservation | None:
        return self._cache.get(run_id)

    async def ensure_observation(self, run_id: str) -> RunObservation:
        """한 주기에 정해진 쪽만 읽고, 다음 주기에는 검증된 마지막 위치에서 계속한다."""
        observation = await self.ensure_tags(run_id)
        if observation.complete:
            return observation
        cursor = observation.cursor if observation.from_start else None
        for _ in range(_DETAIL_MAX_PAGES):
            await self.execute(
                "KtOpsRunEvents",
                {"runId": run_id, "afterCursor": cursor, "limit": _DETAIL_PAGE_LIMIT},
            )
            current = self._cache.get(run_id)
            if current is None or not current.from_start or not current.tags_known:
                raise DeferBridgeRun("EVENT_HISTORY_UNVERIFIED")
            if current.complete:
                return current
            cursor = current.cursor
        raise DeferBridgeRun("EVENT_PAGE_LIMIT")

    async def ensure_tags(self, run_id: str) -> RunObservation:
        """run tag만(trigger 유도). 이미 읽었으면 그대로."""
        observation = self._cache.get(run_id)
        if observation is not None and observation.tags_known:
            return observation
        data = await self.execute("KtOpsRunTags", {"runId": run_id})
        run = data.get("runOrError")
        if (
            not isinstance(run, dict) or run.get("__typename") != "Run"
            or not matches_run(
                run, location=self.location, repository=self.repository, expected_run_id=run_id
            )
            or not isinstance(run.get("tags"), list)
        ):
            self._cache.pop(run_id, None)
            raise DeferBridgeRun("RUN_SCOPE_UNVERIFIED")
        observation = self._slot(run_id)
        observation.tags = _tags(run["tags"])
        observation.tags_known = True
        return observation


def _field_missing(errors: object, name: str) -> bool:
    """GraphQL 검증 오류가 '그 field가 스키마에 없음'인가(확장 webserver 미설치 판정)."""
    if not isinstance(errors, list):
        return False
    for error in errors:
        message = error.get("message") if isinstance(error, dict) else None
        if isinstance(message, str) and name in message and "Cannot query field" in message:
            return True
    return False
