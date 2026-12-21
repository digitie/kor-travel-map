"""Legacy router와 분리된 Dagster query/parser application service 회귀."""

from __future__ import annotations

import httpx
import pytest

from kortravelmap.api import dagster_graphql
from kortravelmap.api import dagster_query_service as service
from kortravelmap.api.settings import ApiSettings

_SETTINGS = ApiSettings(
    dagster_url="http://dagster.example:12302",
    dagster_allowed_hosts=["dagster.example"],
)


# Dagster GraphQL ``Run``의 실제 모양 — hidden ``.dagster/*`` tag는 ``tags``에 오지 않고,
# 소속 code location은 ``repositoryOrigin``으로 온다(n150 1.13.24 실측).
_MAP_RUN_ORIGIN: dict[str, str] = {
    "repositoryName": "__repository__",
    "repositoryLocationName": "kortravelmap.dagster.definitions",
}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summary_service_parses_repository_and_run_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # tick 창은 호출 시각 기준이다 — 시계를 고정해 값까지 대조한다.
    monkeypatch.setattr(dagster_graphql, "time", lambda: 1_000_000_000.0)

    async def _post(**kwargs: object) -> dict[str, object]:
        assert kwargs["variables"] == {
            "limit": 3,
            "scheduleTicksAfter": 1_000_000_000.0 - dagster_graphql.SCHEDULE_TICK_WINDOW_SECONDS,
            "sensorTicksAfter": 1_000_000_000.0 - dagster_graphql.SENSOR_TICK_WINDOW_SECONDS,
            "activeRunsFilter": {
                "tags": [
                    {
                        "key": ".dagster/repository",
                        "value": "__repository__@kortravelmap.dagster.definitions",
                    }
                ],
                "statuses": dagster_graphql.ACTIVE_RUN_STATUSES,
            },
            "repositorySelector": {
                "repositoryName": "__repository__",
                "repositoryLocationName": "kortravelmap.dagster.definitions",
            },
            "runsFilter": {
                "tags": [
                    {
                        "key": ".dagster/repository",
                        "value": "__repository__@kortravelmap.dagster.definitions",
                    }
                ]
            },
        }
        assert kwargs["query"] == service._DAGSTER_SUMMARY_QUERY
        return {
            "data": {
                "version": "1.13.7",
                "repositoryOrError": {
                    "__typename": "Repository",
                    "name": "__repository__",
                    "location": {"name": "kortravelmap.dagster.definitions"},
                    "pipelines": [{"name": "job", "isJob": True}],
                    "schedules": [],
                    "sensors": [],
                    "assetNodes": [
                        {
                            "id": "asset-1",
                            "groupName": "features_place",
                            "assetKey": {"path": ["feature_place_mois_licenses"]},
                        }
                    ],
                },
                "activeRunsOrError": {"__typename": "Runs", "results": []},
                "runsOrError": {
                    "__typename": "Runs",
                    "results": [
                        {
                            "runId": "run-1",
                            "repositoryOrigin": _MAP_RUN_ORIGIN,
                            "jobName": "job",
                            "status": "SUCCESS",
                            "tags": [],
                        }
                    ],
                },
            }
        }

    monkeypatch.setattr(dagster_graphql, "post_graphql", _post)
    async with httpx.AsyncClient() as client:
        response = await service.get_summary(
            settings=_SETTINGS,
            client=client,
            overrides={},
            page_size=3,
        )

    assert response.data.status == "ok"
    assert response.data.repository_count == 1
    assert response.data.job_count == 1
    assert response.data.asset_count == 1
    assert response.data.run_counts == {"SUCCESS": 1}
    assert response.data.recent_runs[0].run_id == "run-1"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cursor", "has_more"),
    [("cursor-1", True), ("cursor-0", False), (" x ", True), ("x" * 2048, True)]
)
async def test_run_detail_service_parses_event_page_and_forwards_cursor(
    monkeypatch: pytest.MonkeyPatch, cursor: str, has_more: bool,
) -> None:
    async def _post(**kwargs: object) -> dict[str, object]:
        assert kwargs["variables"] == {
            "runId": "run-1",
            "eventLimit": 5,
            "afterCursor": "cursor-0",
        }
        return {
            "data": {
                "runOrError": {
                    "__typename": "Run",
                    "runId": "run-1",
                    "jobName": "job",
                    "status": "FAILURE",
                    "tags": [],
                    "repositoryOrigin": _MAP_RUN_ORIGIN,
                    "eventConnection": {
                        "cursor": cursor,
                        "hasMore": has_more,
                        "events": [
                            {
                                "__typename": "RunFailureEvent",
                                "runId": "run-1",
                                "message": "failed",
                                "timestamp": "1710000030.0",
                                "level": "ERROR",
                                "stepKey": None,
                                "eventType": "RUN_FAILURE",
                                "error": {
                                    "message": "boom",
                                    "stack": ["traceback"],
                                    "className": "RuntimeError",
                                },
                            }
                        ],
                    },
                }
            }
        }

    monkeypatch.setattr(dagster_graphql, "post_graphql", _post)
    async with httpx.AsyncClient() as client:
        response = await service.get_run_detail(
            settings=_SETTINGS,
            client=client,
            run_id="run-1",
            page_size=5,
            after="cursor-0",
        )

    assert response.data.status == "ok"
    assert response.data.event_cursor == cursor
    assert response.data.event_has_more is has_more
    assert response.data.failure_reason == "RuntimeError: boom"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("cursor", [None, "", "   ", "previous", "x" * 2049, 1])
async def test_run_detail_service_fails_closed_on_malformed_pagination(
    monkeypatch: pytest.MonkeyPatch, cursor: object,
) -> None:
    async def _post(**_kwargs: object) -> dict[str, object]:
        return {
            "data": {
                "runOrError": {
                    "__typename": "Run",
                    "runId": "run-1",
                    "status": "SUCCESS",
                    "tags": [],
                    "repositoryOrigin": _MAP_RUN_ORIGIN,
                    "eventConnection": {
                        "cursor": cursor,
                        "hasMore": True,
                        "events": [],
                    },
                }
            }
        }

    monkeypatch.setattr(dagster_graphql, "post_graphql", _post)
    async with httpx.AsyncClient() as client:
        response = await service.get_run_detail(
            settings=_SETTINGS,
            client=client,
            run_id="run-1",
            page_size=5,
            after="previous",
        )

    assert "previous" not in str(response.data.errors)
    assert response.data.status == "error"
    assert response.data.run is None
    assert response.data.events == []
    assert response.data.errors


@pytest.mark.unit
def test_summary_query_is_scoped_to_the_map_code_location() -> None:
    """공유 webserver에서 다른 프로젝트의 repository·run을 읽지 않는다."""

    query = service._DAGSTER_SUMMARY_QUERY
    assert "repositoriesOrError" not in query
    assert "repositoryOrError(repositorySelector: $repositorySelector)" in query
    assert "runsOrError(filter: $runsFilter, limit: $limit)" in query


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summary_reports_a_missing_code_location_as_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _post(**_kwargs: object) -> dict[str, object]:
        return {
            "data": {
                "version": "1.13.24",
                "repositoryOrError": {
                    "__typename": "RepositoryNotFoundError",
                    "message": "Could not find Repository __repository__@x",
                },
                "activeRunsOrError": {"__typename": "Runs", "results": []},
                "runsOrError": {"__typename": "Runs", "results": []},
            }
        }

    monkeypatch.setattr(dagster_graphql, "post_graphql", _post)
    async with httpx.AsyncClient() as client:
        response = await service.get_summary(
            settings=_SETTINGS,
            client=client,
            overrides={},
            page_size=3,
        )

    assert response.data.status == "error"
    assert response.data.repository_count == 0
    assert response.data.errors == ["Could not find Repository __repository__@x"]


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "origin",
    [
        # 공유 webserver의 다른 프로젝트 run.
        {
            "repositoryName": "__repository__",
            "repositoryLocationName": "kortravelweather_dagster.definitions",
        },
        # 같은 location 이름이라도 repository가 다르면 이 selector가 아니다.
        {
            "repositoryName": "other_repository",
            "repositoryLocationName": "kortravelmap.dagster.definitions",
        },
        # 소속을 증명할 수 없는 run.
        None,
        {"repositoryName": "__repository__"},
    ],
)
async def test_run_detail_hides_a_run_of_another_code_location(
    monkeypatch: pytest.MonkeyPatch,
    origin: dict[str, str] | None,
) -> None:
    async def _post(**kwargs: object) -> dict[str, object]:
        # 소속은 repositoryOrigin으로 묻는다 — Run.tags에는 hidden tag가 오지 않는다.
        query = kwargs["query"]
        assert isinstance(query, str)
        assert "repositoryOrigin { repositoryName repositoryLocationName }" in query
        return {
            "data": {
                "runOrError": {
                    "__typename": "Run",
                    "runId": "run-9",
                    "status": "SUCCESS",
                    # 실제 응답 모양: .dagster/* 는 걸러지고 보이는 tag만 온다.
                    "tags": [
                        {
                            "key": "dagster/code_location",
                            "value": "kortravelweather_dagster.definitions",
                        }
                    ],
                    "repositoryOrigin": origin,
                    "eventConnection": {"cursor": None, "hasMore": False, "events": []},
                }
            }
        }

    monkeypatch.setattr(dagster_graphql, "post_graphql", _post)
    async with httpx.AsyncClient() as client:
        response = await service.get_run_detail(
            settings=_SETTINGS,
            client=client,
            run_id="run-9",
            page_size=5,
            after=None,
        )

    assert response.data.status == "not_found"
    assert response.data.run is None
    assert response.data.events == []


@pytest.mark.unit
def test_runs_filter_keeps_caller_fields_and_ands_the_repository_tag() -> None:
    urls = dagster_graphql.dagster_urls(_SETTINGS)
    own_tag = {
        "key": ".dagster/repository",
        "value": "__repository__@kortravelmap.dagster.definitions",
    }
    extra_tag = {"key": "kor_travel_map.operation_key", "value": "x"}

    assert urls.runs_filter(pipelineName="job", tags=[extra_tag]) == {
        "pipelineName": "job",
        "tags": [own_tag, extra_tag],
    }


@pytest.mark.unit
def test_schedule_catalog_has_no_weather_defaults() -> None:
    """운영 화면은 없어진 일정의 초기화 기준을 제공하지 않는다."""
    defaults = dagster_graphql._DEFAULT_SCHEDULE_CRONS
    assert not any(name.startswith("weather_state_") for name in defaults)
    assert not any("transport_" in name for name in defaults)
    assert dagster_graphql.default_cron_for_schedule(
        "feature_place_krforest_arboretums_monthly_schedule", None
    ) == "15 4 4 * *"
