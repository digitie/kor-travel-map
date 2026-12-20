"""Dagster GraphQL transport, URL validation, and response parsing."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from time import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from kortravelcommon.dagster_run_scope import matches_run, matches_run_events
from kortravelcommon.http import bounded_request
from kortravelcommon.ops.dagster_events import EventCursorError, next_event_cursor
from kortravelmap.core.dagster_asset_labels import DAGSTER_ASSET_KOREAN_LABELS
from kortravelmap.core.feature_operation import EXECUTION_SCOPES_TAG

from kortravelmap.api.dagster_schema import (
    DagsterAssetGroup,
    DagsterAssetSummary,
    DagsterGraphqlError,
    DagsterInstigationTick,
    DagsterJob,
    DagsterRepository,
    DagsterRunDetailData,
    DagsterRunEvent,
    DagsterRunFailure,
    DagsterRunSummary,
    DagsterSchedule,
    DagsterSensor,
)
from kortravelmap.api.settings import ApiSettings

__all__ = [
    "DagsterUrlConfigurationError",
    "DagsterUrls",
    "JsonDict",
    "MAX_TICKS_IN_WINDOW",
    "REPOSITORY_RUN_TAG_KEY",
    "SCHEDULE_TICK_WINDOW_SECONDS",
    "SENSOR_TICK_WINDOW_SECONDS",
    "as_dict",
    "candidate_graphql_url",
    "candidate_internal_graphql_url",
    "dagster_urls",
    "default_cron_for_schedule",
    "graphql_error_message",
    "optional_string",
    "parse_repositories",
    "parse_run_detail",
    "parse_runs",
    "post_graphql",
    "repository_connection",
    "repository_guard_error",
    "run_repository_origin",
    "schedule_note",
    "tick_window_variables",
]

JsonDict = dict[str, Any]
_ALLOWED_DAGSTER_SCHEMES = {"http", "https"}
_MAX_EVENT_CURSOR_LENGTH = 2048

_DEFAULT_SCHEDULE_CRONS: dict[str, str] = {
    "consistency_dedup_refresh_daily_schedule": "45 5 * * *",
    # ADR-114 — Valkey transport 상태 적재(dagster `TRANSPORT_STATE_SPECS`와 같은 값).
    "transport_state_fuel_stations_schedule": "17 * * * *",
    "transport_state_rest_areas_schedule": "47 4 * * *",
    "transport_state_rest_area_fuel_prices_schedule": "27 * * * *",
    "transport_state_highway_incidents_schedule": "3-59/10 * * * *",
    "transport_state_airports_schedule": "53 4 * * *",
    "transport_state_rest_area_food_schedule": "7 5 * * *",
    # ADR-114 2단계 — Valkey weather 상태 적재(dagster `WEATHER_STATE_SPECS`와 같은 값).
    "weather_state_locations_schedule": "37 4 * * *",
    "weather_state_current_schedule": "25,40 * * * *",
    "weather_state_forecast_ultra_short_schedule": "48 * * * *",
    "weather_state_forecast_short_schedule": "50 2-23/3 * * *",
    "weather_state_forecast_mid_schedule": "50 6,7,18,19 * * *",
    "weather_state_forecast_external_schedule": "55 */3 * * *",
    "mois_localdata_source_sync_weekly_schedule": "0 4 * * 1",
    "feature_place_transport_fuel_stations_weekly_schedule": "35 0 * * *",
    "feature_place_transport_rest_areas_weekly_schedule": "20 4 * * 1",
    "feature_place_transport_rail_stations_weekly_schedule": "30 4 * * 1",
    "feature_place_transport_ferry_ports_weekly_schedule": "40 4 * * 1",
    "feature_place_krheritage_items_monthly_schedule": "15 2 2 * *",
    "feature_event_krheritage_events_monthly_schedule": "25 3 2 * *",
    "feature_place_mois_licenses_monthly_schedule": "35 4 2 * *",
    "feature_place_knps_points_monthly_schedule": "45 3 3 * *",
    "feature_geometry_knps_records_monthly_schedule": "15 4 3 * *",
    "feature_place_krforest_recreation_forests_monthly_schedule": "5 4 4 * *",
    "feature_place_krforest_arboretums_monthly_schedule": "15 4 4 * *",
    "feature_place_krforest_welfare_monthly_schedule": "15 3 10 * *",
    "feature_place_knps_geosites_monthly_schedule": "15 3 11 * *",
    "feature_place_datagokr_river_museums_monthly_schedule": "15 3 12 * *",
    "feature_place_datagokr_visiting_breweries_monthly_schedule": "15 3 13 * *",
    "feature_place_transport_shelters_monthly_schedule": "15 3 14 * *",
    "feature_place_krmount_points_monthly_schedule": "15 3 15 * *",
    "feature_route_krmount_courses_monthly_schedule": "15 3 16 * *",
    "feature_route_krforest_mountain_trails_monthly_schedule": "25 4 4 * *",
    "feature_route_krforest_dulle_trails_monthly_schedule": "35 4 4 * *",
    "feature_route_tourapi_durunubi_courses_monthly_schedule": "45 4 6 * *",
    "feature_notice_krforest_landslide_forecast_issues_six_daily_schedule": (
        "20 1,5,9,13,17,21 * * *"
    ),
    "feature_place_standard_museums_monthly_schedule": "25 4 4 * *",
    "feature_place_standard_tourist_attractions_monthly_schedule": "35 4 4 * *",
    "feature_place_standard_parking_lots_monthly_schedule": "45 4 4 * *",
    "feature_place_standard_special_streets_monthly_schedule": "50 4 4 * *",
    "feature_place_standard_traditional_markets_monthly_schedule": "40 5 5 * *",
    "feature_place_standard_city_parks_monthly_schedule": "50 5 5 * *",
    "feature_place_standard_rural_experience_villages_monthly_schedule": "55 5 5 * *",
    "feature_place_visitkorea_tourist_attractions_daily_schedule": "45 4 * * *",
    "feature_place_tourapi_gocamping_weekly_schedule": "15 5 * * 1",
    "feature_place_datagokr_seoul_bookstores_monthly_schedule": "52 4 4 * *",
    "feature_place_datagokr_gyeonggi_muslim_friendly_restaurants_monthly_schedule": "53 4 4 * *",
    "feature_place_datagokr_ansan_world_restaurants_monthly_schedule": "54 4 4 * *",
    "feature_place_datagokr_jeju_local_restaurants_monthly_schedule": "56 4 4 * *",
    "feature_place_khoa_beaches_monthly_schedule": "55 4 4 * *",
    "feature_place_transport_airports_monthly_schedule": "5 5 4 * *",
    "feature_place_kor_travel_concierge_youtube_monthly_schedule": "40 3 3 * *",
    "feature_event_visitkorea_festivals_daily_schedule": "35 4 * * *",
    "feature_place_mcst_culture_monthly_schedule": "30 4 3 * *",
    # ADR-131 — 위키백과 보조 안내(dagster `WIKIPEDIA_SCHEDULES`와 같은 값, 기본 STOPPED).
    "place_wikipedia_supplements_monthly_schedule": "10 3 6 * *",
}

_FILE_DOWNLOAD_SCHEDULE_HINTS = {
    "datagokr_filedata",
    "file_data",
    "localdata",
    "mcst_file",
}


#: Dagster가 **모든** run에 생성 시점에 다는 tag(`dagster/_core/storage/dagster_run.py`).
#: 값은 ``<repository>@<location>``이다. 공유 webserver에서 run 조회를 이 저장소의
#: code location으로 좁히는 손잡이다.
#:
#: **filter 전용이다 — 응답에서 읽지 말 것.** ``RunsFilter.tags``는 storage의
#: ``run_tags``를 보므로 이 hidden tag로 좁혀진다. 그러나 GraphQL ``Run.tags``는
#: ``.dagster/*``(``TagType.HIDDEN``)를 걸러 내고 돌려준다(``GrapheneRun.resolve_tags``,
#: n150 1.13.24 실측). run 하나의 소속은 ``Run.repositoryOrigin``으로 읽는다.
REPOSITORY_RUN_TAG_KEY = ".dagster/repository"


#: ``ticks(limit: N)`` 조회 창. ``afterTimestamp``가 없으면 Dagster storage는 instigator의
#: **전체** tick 이력을 읽는다(``selector_id = X OR (selector_id IS NULL AND origin = Y)``라
#: 인덱스 순서 scan이 안 되고 BitmapOr → 전 행 heap 읽기 → 정렬). 공유 ``dagster_shared``의
#: ``job_ticks``(2026-10-13 약 40만 행)에서 overview 문서가 webserver statement timeout(HTTP
#: 500 at 15초)이나 cold 10.0초로 ``bounded_request`` 상한에 걸려, 관리자 UI가 큐 sensor를 신뢰할
#: 수 없다며 갱신 요청을 막았다. n150 실측(창 적용 후, 문서별): overview 0.08~0.12초, schedules
#: 0.18~0.24초, summary 0.20~0.22초(디스크 대기가 큰 순간의 첫 호출은 이보다 훨씬 길 수 있다).
#: PinVi #581과 같은 처방이고 두 창 값도 같다.
#:
#: **비용은 창 안의 tick 수에 비례한다**(n150 읽기 전용 EXPLAIN ANALYZE, 같은 sensor 하나:
#: 창 안 211행 0.45초, 9,690행 cold 7.4초, 33,971행 warm 0.14~0.22초). 그래서 창은 "가장 조밀한
#: instigator가 창 안에 남기는 tick 수"로 묶는다 — ``tests/unit/test_dagster_tick_window.py``가
#: 배포되는 Definitions의 가장 짧은 cron 간격·sensor 최소 간격으로 그 수를 ``MAX_TICKS_IN_WINDOW``
#: 이하로 강제한다(``*/10`` schedule × 2일 = 288행). 처음 둔 62일(월간 cron 2주기)은 schedule이
#: 전부 STOPPED인 오늘만 쌌다 — ``*/10`` 하나가 켜지면 8,900행이 되어 위 7초대로 돌아간다.
#:
#: 대가: 주간·월간 schedule은 마지막 tick이 2일보다 오래면 ``recent_ticks``가 빈 목록이고,
#: 1시간 넘게 tick이 없는 sensor도 그렇다(멈춘 것과 아직 안 돈 것이 응답에서 구분되지 않는다).
#: 관리자 UI는 RUNNING인데 빈 목록이면 "창 안 tick 없음"으로 표시한다(값은
#: ``packages/kor-travel-map-admin/frontend/src/lib/dagster-tick-window.ts``, 같은 테스트가 대조).
#: 운영자 cron override(``load_schedule_cron_overrides``)는 정의에 없으므로 테스트가 보지 못한다 —
#: override 간격이 창보다 길면 같은 빈 목록이고, ``*/10``보다 조밀하면 비용이 그만큼 커진다.
SCHEDULE_TICK_WINDOW_SECONDS = 2 * 24 * 60 * 60
SENSOR_TICK_WINDOW_SECONDS = 60 * 60
#: 위 창 안에 instigator 하나가 남길 수 있는 tick 수의 상한(테스트가 정의에 대조한다).
MAX_TICKS_IN_WINDOW = 300


def tick_window_variables(
    *, schedules: bool = True, sensors: bool = True, now: float | None = None
) -> dict[str, float]:
    """``$scheduleTicksAfter``·``$sensorTicksAfter`` 값 — 호출 시각에서 창만큼 뺀 epoch 초.

    GraphQL은 선언만 하고 쓰지 않는 변수를 거부하므로 문서가 선언한 쪽만 고른다.
    """

    current = time() if now is None else now
    variables: dict[str, float] = {}
    if schedules:
        variables["scheduleTicksAfter"] = current - SCHEDULE_TICK_WINDOW_SECONDS
    if sensors:
        variables["sensorTicksAfter"] = current - SENSOR_TICK_WINDOW_SECONDS
    return variables


@dataclass(frozen=True)
class DagsterUrls:
    """Map API가 말을 거는 Dagster — endpoint와 그 안의 **Map code location**.

    webserver 하나가 여러 프로젝트의 code location을 싣는 공유 plane에서는 URL만으로
    대상이 정해지지 않는다. 그래서 조회는 전부 이 repository selector로 좁힌다
    (``repositoryOrError``와 ``runsOrError``의 repository tag filter). 프로젝트별 webserver에서도
    같은 selector가 유일한 repository를 가리키므로 오늘 배포와 호환된다.

    GraphQL URL은 둘이다. ``graphql_url``은 backend가 **호출하는** endpoint(공유 plane에서는
    loopback webserver)이고, ``public_graphql_url``은 응답으로 **보고**하고 링크에 쓰는
    공개 endpoint다(C7이 이 값의 sha256을 대조한다). 응답 DTO에는 공개 URL만 싣는다 —
    ``packages/kor-travel-map-api/tests/test_dagster_graphql_url_split.py``가
    실제로 POST된 URL과 응답을 대조한다. 따로 주지 않으면 둘은 같다.
    """

    dagster_url: str
    graphql_url: str
    repository_name: str
    repository_location_name: str
    public_graphql_url: str = ""

    def __post_init__(self) -> None:
        if not self.public_graphql_url:
            object.__setattr__(self, "public_graphql_url", self.graphql_url)

    def repository_selector(self) -> dict[str, str]:
        """GraphQL ``RepositorySelector`` — ``repositoryOrError``와 launch selector의 공통 부분."""

        return {
            "repositoryName": self.repository_name,
            "repositoryLocationName": self.repository_location_name,
        }

    def repository_run_tag(self) -> dict[str, str]:
        """이 code location의 run만 고르는 ``ExecutionTag``."""

        return {
            "key": REPOSITORY_RUN_TAG_KEY,
            "value": f"{self.repository_name}@{self.repository_location_name}",
        }

    def runs_filter(self, **fields: object) -> dict[str, object]:
        """``RunsFilter``에 이 code location의 repository tag를 더한다.

        호출자가 준 ``tags``가 있으면 뒤에 합친다 — Dagster는 tag 조건을 AND로 본다.
        """

        extra_tags = fields.pop("tags", None)
        tags: list[object] = [self.repository_run_tag()]
        if isinstance(extra_tags, list):
            tags.extend(extra_tags)
        return {**fields, "tags": tags}


class DagsterUrlConfigurationError(ValueError):
    """Dagster URL 설정이 backend allowlist를 통과하지 못했다."""


def candidate_graphql_url(settings: ApiSettings) -> str:
    """보고·링크용 공개 GraphQL URL(검증 전)."""

    if settings.dagster_graphql_url:
        return settings.dagster_graphql_url
    return f"{settings.dagster_url.rstrip('/')}/graphql"


def candidate_internal_graphql_url(settings: ApiSettings) -> str:
    """backend가 호출하는 GraphQL URL(검증 전). 따로 없으면 공개 URL을 호출한다."""

    return settings.dagster_internal_graphql_url or candidate_graphql_url(settings)


def _normalised_allowed_hosts(settings: ApiSettings) -> set[str]:
    return {
        host.strip().lower().rstrip(".") for host in settings.dagster_allowed_hosts if host.strip()
    }


def _validated_http_url(
    raw_url: str,
    *,
    setting_name: str,
    allowed_hosts: set[str] | None,
    require_graphql_path: bool = False,
) -> str:
    """URL 모양을 검사하고 정규화한다. ``allowed_hosts``가 None이면 host를 대조하지 않는다 —
    backend가 호출하지 않고 보고만 하는 URL이다(SSRF 경계 밖)."""
    value = raw_url.strip()
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError as exc:
        raise DagsterUrlConfigurationError(f"{setting_name} is not a valid URL") from exc
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_DAGSTER_SCHEMES:
        raise DagsterUrlConfigurationError(f"{setting_name} scheme must be http or https")
    if parsed.username is not None or parsed.password is not None:
        raise DagsterUrlConfigurationError(f"{setting_name} must not include userinfo")
    hostname = parsed.hostname
    if hostname is None:
        raise DagsterUrlConfigurationError(f"{setting_name} host is required")
    if allowed_hosts is not None and hostname.lower().rstrip(".") not in allowed_hosts:
        raise DagsterUrlConfigurationError(f"{setting_name} host is not in dagster_allowed_hosts")
    if parsed.query or parsed.fragment:
        raise DagsterUrlConfigurationError(f"{setting_name} must not include query or fragment")
    if require_graphql_path and not parsed.path.rstrip("/").endswith("/graphql"):
        raise DagsterUrlConfigurationError(f"{setting_name} path must end with /graphql")
    return urlunsplit((scheme, parsed.netloc, parsed.path, "", ""))


def dagster_urls(settings: ApiSettings) -> DagsterUrls:
    allowed_hosts = _normalised_allowed_hosts(settings)
    dagster_url = _validated_http_url(
        settings.dagster_url,
        setting_name="dagster_url",
        allowed_hosts=allowed_hosts,
    )
    split = settings.dagster_internal_graphql_url is not None
    # 호출하는 URL만 allowlist를 지난다(SSRF 경계). 따로 주지 않았으면 공개 URL이 곧
    # 호출 URL이므로 오늘처럼 allowlist를 지나야 한다.
    graphql_url = _validated_http_url(
        candidate_internal_graphql_url(settings),
        setting_name="dagster_internal_graphql_url" if split else "dagster_graphql_url",
        allowed_hosts=allowed_hosts,
        require_graphql_path=True,
    )
    public_graphql_url = (
        _validated_http_url(
            candidate_graphql_url(settings),
            setting_name="dagster_graphql_url",
            allowed_hosts=None,
            require_graphql_path=True,
        )
        if split
        else graphql_url
    )
    return DagsterUrls(
        dagster_url=dagster_url.rstrip("/"),
        graphql_url=graphql_url,
        public_graphql_url=public_graphql_url,
        repository_name=settings.dagster_repository_name,
        repository_location_name=settings.dagster_repository_location_name,
    )


def as_dict(value: object) -> JsonDict:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _string(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def optional_string(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _optional_float(value: object) -> float | None:
    if isinstance(value, int | float):
        return float(value)
    return None


def _string_list(value: object) -> list[str]:
    return [item for item in _list(value) if isinstance(item, str)]


def _asset_name(asset_node: JsonDict) -> str:
    asset_key = as_dict(asset_node.get("assetKey"))
    path = [part for part in _list(asset_key.get("path")) if isinstance(part, str)]
    if path:
        return "/".join(path)
    return _string(asset_node.get("id"), "unknown_asset")


def _asset_display_name(asset_name: str) -> str:
    return DAGSTER_ASSET_KOREAN_LABELS.get(asset_name, asset_name)


def _parse_jobs(raw_jobs: list[object]) -> list[DagsterJob]:
    jobs: list[DagsterJob] = []
    for raw in raw_jobs:
        entry = as_dict(raw)
        jobs.append(
            DagsterJob(
                name=_string(entry.get("name"), "unknown_job"),
                is_job=bool(entry.get("isJob")),
            )
        )
    return jobs


def _parse_graphql_error(raw_error: object) -> DagsterGraphqlError | None:
    error = as_dict(raw_error)
    if not error:
        return None
    return DagsterGraphqlError(
        message=optional_string(error.get("message")),
        stack=_string_list(error.get("stack")),
        class_name=optional_string(error.get("className")),
    )


def graphql_error_message(raw_error: object) -> str:
    """GraphQL ``errors[]`` 항목 → 사람이 읽을 메시지(dict repr 노출 방지).

    GraphQL 스펙 오류는 ``{"message": ..., "locations": ..., "path": ...}`` dict라
    ``str(dict)``이면 UI에 파이썬 repr이 새어나간다. ``message``를 우선 추출한다.
    """
    error = as_dict(raw_error)
    message = optional_string(error.get("message"))
    if message:
        return message
    return str(raw_error)


def _parse_ticks(raw_ticks: object) -> list[DagsterInstigationTick]:
    ticks: list[DagsterInstigationTick] = []
    for raw in _list(raw_ticks):
        entry = as_dict(raw)
        tick_id = _string(entry.get("tickId"))
        if not tick_id:
            continue
        ticks.append(
            DagsterInstigationTick(
                tick_id=tick_id,
                status=_string(entry.get("status"), "UNKNOWN"),
                timestamp=_optional_float(entry.get("timestamp")) or 0.0,
                end_timestamp=_optional_float(entry.get("endTimestamp")),
                run_ids=_string_list(entry.get("runIds")),
                run_keys=_string_list(entry.get("runKeys")),
                skip_reason=optional_string(entry.get("skipReason")),
                cursor=optional_string(entry.get("cursor")),
                error=_parse_graphql_error(entry.get("error")),
            )
        )
    return ticks


# 운영자 cron override 분 필드 ``*/N`` 최소 step(분). 정당한 10분 주기(KREX 교통공지)는
# 허용하되 그보다 잦은 고빈도는 막는다(#613 가드 + #617 KREX 10분 스케줄 reconcile).


def _schedule_note(schedule_name: str, default_cron: str | None) -> str | None:
    """운영자가 cron을 바꾸기 전에 읽는 한 줄.

    2026-09-13까지 이 함수는 모든 schedule에 대해 "provider rate limit의 약 90%
    이하를 목표로 한 기본값"이라고 답했다. **그 90%는 계산된 적이 없다.** 분모(각
    오퍼레이션의 일일 트래픽)를 이 저장소가 갖고 있지 않았고, 분자(주기당 요청 수)도
    지표로 나오지 않는다. 32개 schedule 중 31개가 같은 문자열을 받았다 — 즉 그것은
    schedule에 대한 진술이 아니라 상수였다.

    지금은 분모만 실측돼 있다(``docs/etl/upstream-quota.md``, 오퍼레이션당 500~10,000).
    분자가 없으므로 **비율을 말할 수 없다.** 그래서 여기서는 아는 것만 말하고 —
    이것이 저장소가 고른 기본값이라는 사실 — 나머지는 실측 표를 가리킨다.
    """

    lowered = schedule_name.lower()
    if any(token in lowered for token in _FILE_DOWNLOAD_SCHEDULE_HINTS):
        return "파일 다운로드 계열 기본 주기는 월 1회입니다."
    cadence = "시간 단위 " if default_cron and default_cron.endswith(" * * * *") else ""
    return (
        f"이 저장소가 고른 {cadence}기본값입니다. "
        "upstream 일일 한도 대비 소비량은 schedule마다 다릅니다 — "
        "실측 한도는 docs/etl/upstream-quota.md에 있습니다."
    )


def schedule_note(schedule_name: str, default_cron: str | None) -> str | None:
    """공용 스케줄 행 ``note``(parity G5)에 싣는 같은 한 줄."""
    return _schedule_note(schedule_name, default_cron)


def default_cron_for_schedule(schedule_name: str, current_cron: str | None) -> str | None:
    return _DEFAULT_SCHEDULE_CRONS.get(schedule_name, current_cron)


def _parse_schedules(
    raw_schedules: list[object],
    *,
    overrides: dict[str, str] | None = None,
) -> list[DagsterSchedule]:
    schedules: list[DagsterSchedule] = []
    overrides = overrides or {}
    for raw in raw_schedules:
        entry = as_dict(raw)
        state = as_dict(entry.get("scheduleState"))
        name = _string(entry.get("name"), "unknown_schedule")
        cron_schedule = optional_string(entry.get("cronSchedule"))
        default_cron = default_cron_for_schedule(name, cron_schedule)
        pipeline_name = optional_string(entry.get("pipelineName"))
        override_cron = overrides.get(name)
        schedule = DagsterSchedule(
            name=name,
            description=optional_string(entry.get("description")),
            pipeline_name=pipeline_name,
            mode=optional_string(entry.get("mode")),
            cron_schedule=cron_schedule,
            default_cron_schedule=default_cron,
            override_cron_schedule=override_cron,
            effective_cron_schedule=cron_schedule,
            override_saved=override_cron is not None,
            override_effective=(
                None if override_cron is None else override_cron == cron_schedule
            ),
            execution_timezone=optional_string(entry.get("executionTimezone")),
            default_status=optional_string(entry.get("defaultStatus")),
            can_reset=bool(entry.get("canReset")),
            status=optional_string(state.get("status")),
            state_id=optional_string(state.get("id")),
            selector_id=optional_string(state.get("selectorId")),
            repository_name=optional_string(state.get("repositoryName")),
            repository_location_name=optional_string(state.get("repositoryLocationName")),
            schedule_note=_schedule_note(name, default_cron),
            can_run_now=pipeline_name is not None,
            disabled_reason=(
                None if pipeline_name is not None else "schedule job 이름이 없습니다."
            ),
            recent_ticks=_parse_ticks(state.get("ticks")),
        )
        schedule._execution_scopes_tag = _definition_tag(entry, EXECUTION_SCOPES_TAG)
        schedules.append(schedule)
    return schedules


def _definition_tag(entry: JsonDict, key: str) -> str | None:
    """GraphQL ``tags { key value }`` 목록에서 한 key의 값을 꺼낸다(없으면 None)."""
    raw_tags = entry.get("tags")
    if not isinstance(raw_tags, list):
        return None
    for raw in raw_tags:
        tag = as_dict(raw)
        if tag.get("key") == key:
            return optional_string(tag.get("value"))
    return None


def _parse_sensors(raw_sensors: list[object]) -> list[DagsterSensor]:
    sensors: list[DagsterSensor] = []
    for raw in raw_sensors:
        entry = as_dict(raw)
        state = as_dict(entry.get("sensorState"))
        sensors.append(
            DagsterSensor(
                name=_string(entry.get("name"), "unknown_sensor"),
                status=optional_string(state.get("status")),
                recent_ticks=_parse_ticks(state.get("ticks")),
            )
        )
    return sensors


def _parse_asset_groups(raw_assets: list[object]) -> list[DagsterAssetGroup]:
    groups: defaultdict[str, list[str]] = defaultdict(list)
    for raw in raw_assets:
        entry = as_dict(raw)
        group_name = _string(entry.get("groupName"), "default")
        groups[group_name].append(_asset_name(entry))

    return [
        DagsterAssetGroup(
            group_name=group_name,
            asset_count=len(assets),
            assets=sorted(assets),
            asset_items=[
                DagsterAssetSummary(
                    name=asset,
                    display_name=_asset_display_name(asset),
                )
                for asset in sorted(assets)
            ],
        )
        for group_name, assets in sorted(groups.items())
    ]


def repository_connection(raw_repository: JsonDict) -> JsonDict:
    """``repositoryOrError`` 결과를 ``parse_repositories``가 읽는 connection 모양으로 편다.

    조회는 selector로 이 저장소의 repository **하나**만 받는다. 파서는 connection의
    ``nodes``를 돌므로 ``Repository``는 원소 하나짜리 connection이 되고, 오류 타입
    (``RepositoryNotFoundError``·``PythonError``)은 ``message``를 가진 채 그대로
    지나가 파서의 오류 경로를 탄다.
    """

    if raw_repository.get("__typename") == "Repository":
        return {"__typename": "RepositoryConnection", "nodes": [raw_repository]}
    return raw_repository


def parse_repositories(
    raw_connection: JsonDict,
    *,
    overrides: dict[str, str] | None = None,
) -> tuple[list[DagsterRepository], list[str]]:
    errors: list[str] = []
    if raw_connection.get("__typename") != "RepositoryConnection":
        message = optional_string(raw_connection.get("message")) or "Dagster repository 조회 실패"
        return [], [message]

    repositories: list[DagsterRepository] = []
    for raw in _list(raw_connection.get("nodes")):
        entry = as_dict(raw)
        location = as_dict(entry.get("location"))
        assets = _list(entry.get("assetNodes"))
        repositories.append(
            DagsterRepository(
                name=_string(entry.get("name"), "__repository__"),
                location_name=_string(location.get("name"), "unknown_location"),
                jobs=_parse_jobs(_list(entry.get("pipelines"))),
                schedules=_parse_schedules(
                    _list(entry.get("schedules")),
                    overrides=overrides,
                ),
                sensors=_parse_sensors(_list(entry.get("sensors"))),
                asset_count=len(assets),
                asset_groups=_parse_asset_groups(assets),
            )
        )
    return repositories, errors


_RUN_STATUSES = frozenset(
    {
        "NOT_STARTED",
        "QUEUED",
        "STARTING",
        "STARTED",
        "CANCELING",
        "SUCCESS",
        "FAILURE",
        "CANCELED",
        "MANAGED",
    }
)
ACTIVE_RUN_STATUSES = ["NOT_STARTED", "QUEUED", "STARTING", "STARTED", "CANCELING"]
ACTIVE_RUN_LIMIT = 1000


def parse_runs(
    raw_runs: JsonDict,
    *,
    dagster_urls: DagsterUrls,
    limit: int = ACTIVE_RUN_LIMIT,
) -> tuple[list[DagsterRunSummary], dict[str, int], list[str]]:
    """불완전·손상된 조회를 빈 정상 결과로 바꾸지 않는다."""
    if raw_runs.get("__typename") != "Runs":
        return [], {}, ["Dagster run 조회 실패"]
    results = raw_runs.get("results")
    if not isinstance(results, list) or len(results) > limit:
        return [], {}, ["Dagster run 목록 형식 또는 조회 상한이 올바르지 않습니다."]
    runs: list[DagsterRunSummary] = []
    for raw in results:
        if not isinstance(raw, dict):
            return [], {}, ["Dagster run 행 형식이 올바르지 않습니다."]
        run_id, status = raw.get("runId"), raw.get("status")
        if (
            not isinstance(run_id, str)
            or not run_id.strip()
            or not isinstance(status, str)
            or status not in _RUN_STATUSES
        ):
            return [], {}, ["Dagster run identity/status가 올바르지 않습니다."]
        if not matches_run(
            raw,
            location=dagster_urls.repository_location_name,
            repository=dagster_urls.repository_name,
        ):
            continue
        runs.append(_parse_run_summary(raw))
    # 저장소 선필터와 실제 소속이 다르면 일부 결과임을 알리고 동기화 사전 검사는 중단한다.
    errors = [] if len(runs) == len(results) else ["Dagster run 저장소가 일치하지 않습니다."]
    return runs, dict(Counter(run.status for run in runs)), errors


def merge_recent_active_runs(
    data: JsonDict,
    *,
    recent_limit: int,
    dagster_urls: DagsterUrls,
) -> tuple[list[DagsterRunSummary], dict[str, int], list[str]]:
    """최근 페이지 밖 활성 run을 별도 조회해 합치고 run id로 중복을 제거한다."""
    recent, _, errors = parse_runs(
        as_dict(data.get("runsOrError")), limit=recent_limit, dagster_urls=dagster_urls
    )
    raw_active = as_dict(data.get("activeRunsOrError"))
    active, _, active_errors = parse_runs(raw_active, dagster_urls=dagster_urls)
    errors.extend(active_errors)
    if any(run.status not in ACTIVE_RUN_STATUSES for run in active):
        errors.append("활성 run 조회에 종료된 실행이 포함됐습니다.")
    if len(_list(raw_active.get("results"))) >= ACTIVE_RUN_LIMIT:
        errors.append("활성 run 조회 상한에 도달했습니다. 전체 목록을 확인할 수 없습니다.")
    merged = {run.run_id: run for run in active}
    merged.update({run.run_id: run for run in recent})
    runs = sorted(
        merged.values(), key=lambda run: run.update_time or run.start_time or 0, reverse=True
    )
    return runs, dict(Counter(run.status for run in runs)), errors


def _parse_run_summary(entry: JsonDict) -> DagsterRunSummary:
    tags = {
        _string(as_dict(tag).get("key")): _string(as_dict(tag).get("value"))
        for tag in _list(entry.get("tags"))
        if _string(as_dict(tag).get("key"))
    }
    return DagsterRunSummary(
        run_id=_string(entry.get("runId"), "unknown_run"),
        job_name=optional_string(entry.get("jobName")),
        status=_string(entry.get("status"), "UNKNOWN"),
        start_time=_optional_float(entry.get("startTime")),
        end_time=_optional_float(entry.get("endTime")),
        update_time=_optional_float(entry.get("updateTime")),
        tags=tags,
    )


def _parse_run_event(raw_event: object) -> DagsterRunEvent:
    event = as_dict(raw_event)
    return DagsterRunEvent(
        event_type=_string(event.get("__typename"), "DagsterEvent"),
        message=optional_string(event.get("message")),
        timestamp=optional_string(event.get("timestamp")),
        level=optional_string(event.get("level")),
        step_id=optional_string(event.get("stepKey")),
        dagster_event_type=optional_string(event.get("eventType")),
        error=_parse_graphql_error(event.get("error")),
    )


def _is_failure_event(event: DagsterRunEvent) -> bool:
    if event.error is not None:
        return True
    event_type = (event.dagster_event_type or event.event_type).upper()
    return event.level == "ERROR" or "FAIL" in event_type


def _failure_message(event: DagsterRunEvent) -> str | None:
    if event.error is not None:
        if event.error.class_name and event.error.message:
            return f"{event.error.class_name}: {event.error.message}"
        if event.error.message:
            return event.error.message
        if event.error.class_name:
            return event.error.class_name
        return event.error.stack[0] if event.error.stack else None
    return event.message


def _run_failures(events: list[DagsterRunEvent]) -> list[DagsterRunFailure]:
    return [
        DagsterRunFailure(
            event_type=event.event_type,
            message=_failure_message(event),
            timestamp=event.timestamp,
            level=event.level,
            step_id=event.step_id,
            dagster_event_type=event.dagster_event_type,
            error=event.error,
        )
        for event in events
        if _is_failure_event(event)
    ]


def run_repository_origin(raw_run: JsonDict) -> dict[str, str] | None:
    """``Run.repositoryOrigin``을 ``RepositorySelector`` 모양으로 읽는다.

    두 이름 중 하나라도 문자열이 아니면 ``None`` — 소속을 모르는 run이다.
    """

    origin = as_dict(raw_run.get("repositoryOrigin"))
    repository_name = optional_string(origin.get("repositoryName"))
    location_name = optional_string(origin.get("repositoryLocationName"))
    if not repository_name or not location_name:
        return None
    return {"repositoryName": repository_name, "repositoryLocationName": location_name}


def repository_guard_error(data: JsonDict) -> str | None:
    """같은 요청의 ``repositoryOrError``가 이 code location을 찾았는가.

    run 조회는 ``.dagster/repository`` tag로 좁힌다. location 이름이 틀리면 그
    filter는 **조용히 0건**을 돌려준다 — "run 없음"과 구분되지 않는다. 그래서 run
    조회에는 같은 selector의 ``repositoryOrError``를 함께 싣고, ``Repository``가
    아니면 그 메시지를 오류로 올린다.
    """

    repository = as_dict(data.get("repositoryOrError"))
    if repository.get("__typename") == "Repository":
        return None
    return optional_string(repository.get("message")) or (
        "Dagster code location을 찾을 수 없습니다: "
        f"{_string(repository.get('__typename'), 'repositoryOrError 없음')}"
    )


def parse_run_detail(
    raw_run: JsonDict,
    *,
    dagster_urls: DagsterUrls,
    checked_at: datetime,
    expected_run_id: str,
    after: str | None,
) -> DagsterRunDetailData:
    typename = _string(raw_run.get("__typename"))
    if typename == "Run":
        raw_run_id = raw_run.get("runId")
        if not isinstance(raw_run_id, str) or not raw_run_id:
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message="Dagster Run 응답에 유효한 runId가 없습니다.",
            )
        if raw_run_id != expected_run_id:
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message=(
                    "Dagster Run 응답의 runId가 요청과 일치하지 않습니다: "
                    f"{raw_run_id}"
                ),
            )
        # run id는 instance 전역에서 유일하다. 공유 webserver에서는 다른 프로젝트의
        # run도 id로 조회되므로, 이 code location의 run이 아니면 없는 것으로 답한다.
        # 소속은 ``repositoryOrigin``으로 읽는다 — ``Run.tags``에는 hidden
        # ``.dagster/repository``가 오지 않는다(``REPOSITORY_RUN_TAG_KEY`` 참고).
        # origin이 없으면 소속을 증명할 수 없으므로 역시 없는 것으로 답한다.
        run_origin = run_repository_origin(raw_run)
        if not matches_run(
            raw_run,
            location=dagster_urls.repository_location_name,
            repository=dagster_urls.repository_name,
            expected_run_id=expected_run_id,
        ):
            observed = (
                "origin 없음"
                if run_origin is None
                else f"{run_origin['repositoryName']}@{run_origin['repositoryLocationName']}"
            )
            return DagsterRunDetailData(
                status="not_found",
                dagster_url=dagster_urls.dagster_url,
                graphql_url=dagster_urls.public_graphql_url,
                checked_at=checked_at,
                errors=[f"이 code location의 Dagster run이 아닙니다: {raw_run_id} ({observed})"],
            )

        raw_event_connection = raw_run.get("eventConnection")
        if not isinstance(raw_event_connection, dict):
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message="Dagster Run 응답의 eventConnection이 객체가 아닙니다.",
            )
        required_page_fields = {"cursor", "hasMore", "events"}
        missing_page_fields = required_page_fields - raw_event_connection.keys()
        if missing_page_fields:
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message=(
                    "Dagster Run eventConnection 필드가 누락됐습니다: "
                    + ", ".join(sorted(missing_page_fields))
                ),
            )
        raw_cursor = raw_event_connection["cursor"]
        raw_has_more = raw_event_connection["hasMore"]
        raw_events = raw_event_connection["events"]
        if raw_cursor is not None and not isinstance(raw_cursor, str):
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message="Dagster Run event cursor가 문자열 또는 null이 아닙니다.",
            )
        if not isinstance(raw_has_more, bool):
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message="Dagster Run event hasMore가 boolean이 아닙니다.",
            )
        if not isinstance(raw_events, list):
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message="Dagster Run events가 배열이 아닙니다.",
            )
        try:
            next_event_cursor(after=after, has_more=raw_has_more, cursor=raw_cursor)
            if raw_cursor is not None and len(raw_cursor) > _MAX_EVENT_CURSOR_LENGTH:
                raise EventCursorError
        except EventCursorError:
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message="Dagster Run event cursor를 사용할 수 없습니다.",
            )

        if not matches_run_events(raw_events, expected_run_id):
            return _run_detail_error(
                dagster_urls=dagster_urls,
                checked_at=checked_at,
                message="Dagster Run 이벤트의 실행을 확인할 수 없습니다.",
            )
        events = [_parse_run_event(raw_event) for raw_event in raw_events]
        failure_events = _run_failures(events)
        return DagsterRunDetailData(
            status="ok",
            dagster_url=dagster_urls.dagster_url,
            graphql_url=dagster_urls.public_graphql_url,
            checked_at=checked_at,
            run=_parse_run_summary(raw_run),
            events=events,
            failure_reason=(failure_events[-1].message if failure_events else None),
            failure_events=failure_events,
            # 마지막 쪽에도 Dagster가 반환한 원시 위치를 보존한다.
            event_cursor=raw_cursor,
            event_has_more=raw_has_more,
        )
    if typename == "RunNotFoundError":
        return DagsterRunDetailData(
            status="not_found",
            dagster_url=dagster_urls.dagster_url,
            graphql_url=dagster_urls.public_graphql_url,
            checked_at=checked_at,
            errors=[_string(raw_run.get("message"), "Dagster run을 찾을 수 없습니다.")],
        )
    if typename == "PythonError":
        message = optional_string(raw_run.get("message")) or "Dagster run 상세 조회 실패"
        return DagsterRunDetailData(
            status="error",
            dagster_url=dagster_urls.dagster_url,
            graphql_url=dagster_urls.public_graphql_url,
            checked_at=checked_at,
            errors=[message],
        )
    return DagsterRunDetailData(
        status="error",
        dagster_url=dagster_urls.dagster_url,
        graphql_url=dagster_urls.public_graphql_url,
        checked_at=checked_at,
        errors=[f"알 수 없는 Dagster run 응답 타입: {typename or 'unknown'}"],
    )


def _run_detail_error(
    *, dagster_urls: DagsterUrls, checked_at: datetime, message: str
) -> DagsterRunDetailData:
    return DagsterRunDetailData(
        status="error",
        dagster_url=dagster_urls.dagster_url,
        graphql_url=dagster_urls.public_graphql_url,
        checked_at=checked_at,
        errors=[message],
    )


async def post_graphql(
    client: httpx.AsyncClient,
    graphql_url: str,
    variables: dict[str, object],
    query: str,
) -> JsonDict:
    response = await bounded_request(
        client,
        "POST",
        graphql_url,
        json={"query": query, "variables": variables},
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Dagster 응답은 객체이어야 합니다.")
    return payload
