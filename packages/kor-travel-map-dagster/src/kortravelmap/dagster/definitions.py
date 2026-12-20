"""Dagster code location entrypoint."""

from __future__ import annotations

from typing import Any, Final, cast

from kortravelcommon.dagster_runtime import RETRY_WAIT_EXECUTOR
from kortravelmap.settings import KorTravelMapSettings

from dagster import (
    Definitions,
    InitResourceContext,
    ResourceDefinition,
    resource,
)
from dagster import (
    Field as DagsterField,
)

from .assets import FEATURE_LOAD_ASSETS
from .batch_dag import BATCH_DAG_JOBS
from .feature_operation_completion import FEATURE_OPERATION_COMPLETION_JOBS
from .feature_operation_sensors import FEATURE_OPERATION_TRACKING_SENSORS
from .feature_update_runner import feature_update_runner_resource
from .file_registry_scan import (
    FILE_REGISTRY_SCAN_JOBS,
    FILE_REGISTRY_SCAN_SCHEDULES,
)
from .geo_release_sensor import kor_travel_geo_release_sensor
from .maintenance import MAINTENANCE_JOBS, MAINTENANCE_SCHEDULES
from .manual_provider_dedup import (
    MANUAL_PROVIDER_DEDUP_JOBS,
    MANUAL_PROVIDER_DEDUP_SCHEDULES,
)
from .mcst_features import MCST_FEATURE_ASSETS
from .mois_chunked_load import mois_load_continuation_sensor
from .mois_source_sync import MOIS_SOURCE_SYNC_JOBS, MOIS_SOURCE_SYNC_SCHEDULES
from .offline_uploads import OFFLINE_UPLOAD_JOBS
from .ops_telemetry import install_dagster_call_logging
from .resources import (
    PROVIDER_RECORD_RESOURCE_DEFINITIONS,
    datagokr_file_data_dataset_key_resource,
    feature_operation_guard_resource,
    kor_travel_geo_dataset_resource,
    kor_travel_map_client_resource,
    mois_load_plan_resource,
    offline_upload_store_resource,
    reverse_geocoder_resource,
)
from .run_heartbeat import RUN_HEARTBEAT_JOBS
from .schedule_overrides import load_schedule_cron_overrides
from .schedules import FEATURE_LOAD_JOBS, FEATURE_LOAD_SCHEDULES
from .sensors import FEATURE_UPDATE_JOBS, FEATURE_UPDATE_SENSORS
from .tourapi_photo_gallery import (
    TOURAPI_PHOTO_GALLERY_ASSETS,
    TOURAPI_PHOTO_GALLERY_JOBS,
    TOURAPI_PHOTO_GALLERY_SCHEDULES,
)
from .transport_state import (
    TRANSPORT_STATE_JOBS,
    TRANSPORT_STATE_SCHEDULES,
    TRANSPORT_STATE_SENSORS,
)
from .weather_state import WEATHER_STATE_JOBS, WEATHER_STATE_SCHEDULES
from .wikipedia import WIKIPEDIA_JOBS, WIKIPEDIA_SCHEDULES

REQUIRED_RESOURCE_KEYS: Final[tuple[str, ...]] = (
    "kor_travel_map_client",
    "feature_operation_guard",
    "reverse_geocoder",
    "kor_travel_geo_dataset",
    "feature_update_runner",
    "offline_upload_store",
    "fetched_at",
    "strict_address",
    "transport_fuel_stations",
    "transport_rest_areas",
    "transport_rail_stations",
    "transport_ferry_ports",
    "krheritage_items",
    "krheritage_events",
    "mois_license_records",
    "mois_dataset_key",
    "mois_load_plan",
    "knps_point_records",
    "knps_point_dataset_key",
    "knps_geometry_records",
    "knps_geometry_dataset_key",
    "krforest_recreation_forests",
    "krforest_arboretums",
    "krforest_welfare",
    "knps_geosites",
    "datagokr_river_museums",
    "datagokr_visiting_breweries",
    "transport_shelters",
    "krmount_points",
    "krmount_courses",
    "krforest_mountain_trails",
    "krforest_dulle_trails",
    "tourapi_durunubi_courses",
    "krforest_landslide_forecast_issues",
    "standard_museums",
    "standard_tourist_attractions",
    "standard_parking_lots",
    "standard_special_streets",
    "standard_traditional_markets",
    "standard_city_parks",
    "standard_rural_experience_villages",
    "datagokr_file_data_records",
    "datagokr_file_data_dataset_key",
    "khoa_beaches",
    "transport_airports",
    "visitkorea_festivals",
    "visitkorea_tourist_attractions",
    "tourapi_gocamping",
    "kor_travel_concierge_youtube_features",
    "provider_upstream_retry_budget_minimum",
    "provider_upstream_retry_budget_percent",
    "mcst_culture_records",
    "mcst_theme_attach_mode",
)
"""Feature 적재 asset이 요구하는 Dagster resource key."""

DEFAULT_RESOURCE_VALUES: Final[dict[str, object]] = {
    "fetched_at": None,
    "feature_update_failure_notifier": None,
    "mois_dataset_key": "mois_license_features_bulk",
}
"""운영 definitions가 교체하지 않아도 안전한 기본 resource 값."""

# KNPS dataset key는 ``KorTravelMapSettings``에서 읽어 fetcher(``fetch_knps_*_records``)와
# asset의 ``knps_*_dataset_key`` resource가 같은 dataset을 보게 한다(불일치 방지).
# strict_address는 주소/좌표 검증 모드(strict/drop/off, #376)를 settings에서 읽는다.
SETTINGS_VALUE_RESOURCES: Final[dict[str, str]] = {
    "knps_point_dataset_key": "knps_point_dataset_key",
    "knps_geometry_dataset_key": "knps_geometry_dataset_key",
    "provider_upstream_retry_budget_minimum": "provider_upstream_retry_budget_minimum",
    "provider_upstream_retry_budget_percent": "provider_upstream_retry_budget_percent",
    "strict_address": "dagster_address_validation",
    "mcst_theme_attach_mode": "mcst_theme_attach_mode",
}
"""resource key → 같은 값을 제공하는 ``KorTravelMapSettings`` 속성명."""

DEFAULT_RESOURCE_DEFINITIONS: Final[dict[str, ResourceDefinition]] = {
    "kor_travel_map_client": kor_travel_map_client_resource,
    "feature_operation_guard": feature_operation_guard_resource,
    "feature_update_runner": feature_update_runner_resource,
    "offline_upload_store": offline_upload_store_resource,
    "reverse_geocoder": reverse_geocoder_resource,
    "kor_travel_geo_dataset": kor_travel_geo_dataset_resource,
    "mois_load_plan": mois_load_plan_resource,
    "datagokr_file_data_dataset_key": datagokr_file_data_dataset_key_resource,
    **PROVIDER_RECORD_RESOURCE_DEFINITIONS,
}
"""환경변수 기반 실제 구현을 제공하는 기본 Dagster resource."""


def _missing_resource(key: str) -> ResourceDefinition:
    @resource(description=f"{key} resource는 운영 definitions에서 실제 구현으로 교체한다.")
    def _resource() -> object:
        raise RuntimeError(
            f"Dagster resource {key!r}가 설정되지 않았음. "
            "kor-travel-map Dagster 배포 설정에서 실제 resource를 주입해야 함."
        )

    return _resource


def _value_resource(key: str, value: object) -> ResourceDefinition:
    @resource(description=f"{key} 기본 resource 값.")
    def _resource() -> object:
        return value

    return _resource


def _settings_value_resource(key: str, attr: str) -> ResourceDefinition:
    if attr in {"knps_point_dataset_key", "knps_geometry_dataset_key"}:

        @resource(
            config_schema={
                "dataset_key": DagsterField(
                    str,
                    default_value="",
                    is_required=False,
                    description=(
                        "operation registry가 launch 시 고정한 KNPS dataset key. "
                        "비어 있으면 settings 값을 사용한다."
                    ),
                )
            },
            description=(
                f"{key} resource 값을 run snapshot 또는 "
                f"KorTravelMapSettings.{attr}에서 읽는다."
            ),
        )
        def _knps_resource(context: InitResourceContext) -> object:
            configured = context.resource_config.get("dataset_key")
            return configured or getattr(KorTravelMapSettings(), attr)

        return _knps_resource

    @resource(description=f"{key} resource 값을 ``KorTravelMapSettings.{attr}``에서 읽는다.")
    def _resource() -> object:
        return getattr(KorTravelMapSettings(), attr)

    return _resource


# 공용 운영 콘솔 호출 로그(§9.4) — production profile에서만 ``ops.ops_call_log`` 싱크를 단다.
install_dagster_call_logging()

defs = Definitions(
    # 기본 executor는 재시도 대기(``RetryPolicy(delay=...)``)가 있는 job용이다 — 적재 asset·
    # maintenance·MOIS·파일 스캔. step마다 자식 프로세스를 띄우지만 재시도 대기 중에도 종료 요청을
    # 바로 처리한다(``multiprocess_executor.configured({"max_concurrent": 1})``와 같다). 재시도
    # 대기가 없는 job은 정의에서 ``single_process_job``·``SINGLE_PROCESS_EXECUTOR``로 in-process를
    # 고른다 — run 하나 = 프로세스 하나(상태 job·completion·worker 등, kortravelcommon 0.1.0.dev5).
    # ``tests/test_executor_selection.py``가 job마다 ``executor_for``와 같은지 대조한다.
    executor=RETRY_WAIT_EXECUTOR,
    assets=[
        *FEATURE_LOAD_ASSETS,
        *MCST_FEATURE_ASSETS,
        *TOURAPI_PHOTO_GALLERY_ASSETS,
    ],
    jobs=cast(
        "Any",
        [
            *FEATURE_LOAD_JOBS,
            *FEATURE_UPDATE_JOBS,
            *BATCH_DAG_JOBS,
            *MAINTENANCE_JOBS,
            *MOIS_SOURCE_SYNC_JOBS,
            *OFFLINE_UPLOAD_JOBS,
            *FILE_REGISTRY_SCAN_JOBS,
            *MANUAL_PROVIDER_DEDUP_JOBS,
            *RUN_HEARTBEAT_JOBS,
            *FEATURE_OPERATION_COMPLETION_JOBS,
            *TRANSPORT_STATE_JOBS,
            *WEATHER_STATE_JOBS,
            *WIKIPEDIA_JOBS,
            *TOURAPI_PHOTO_GALLERY_JOBS,
        ],
    ),
    schedules=[
        *FEATURE_LOAD_SCHEDULES,
        *MAINTENANCE_SCHEDULES,
        *MOIS_SOURCE_SYNC_SCHEDULES,
        *MANUAL_PROVIDER_DEDUP_SCHEDULES,
        *FILE_REGISTRY_SCAN_SCHEDULES,
        *TRANSPORT_STATE_SCHEDULES,
        *WEATHER_STATE_SCHEDULES,
        *WIKIPEDIA_SCHEDULES,
        *TOURAPI_PHOTO_GALLERY_SCHEDULES,
    ],
    sensors=[
        *FEATURE_UPDATE_SENSORS,
        *FEATURE_OPERATION_TRACKING_SENSORS,
        *TRANSPORT_STATE_SENSORS,
        mois_load_continuation_sensor,
        kor_travel_geo_release_sensor,
    ],
    resources={
        key: (
            _value_resource(key, DEFAULT_RESOURCE_VALUES[key])
            if key in DEFAULT_RESOURCE_VALUES
            else _settings_value_resource(key, SETTINGS_VALUE_RESOURCES[key])
            if key in SETTINGS_VALUE_RESOURCES
            else DEFAULT_RESOURCE_DEFINITIONS[key]
            if key in DEFAULT_RESOURCE_DEFINITIONS
            else _missing_resource(key)
        )
        for key in REQUIRED_RESOURCE_KEYS
        + tuple(DEFAULT_RESOURCE_VALUES)
        + tuple(SETTINGS_VALUE_RESOURCES)
        + tuple(DEFAULT_RESOURCE_DEFINITIONS)
    },
)

# schedule override는 위 FEATURE_LOAD_SCHEDULES 빌드에서 한 번 읽혀 cron에 baked된다.
# 같은 프로세스에서 이후 다시 읽을 때 stale 캐시가 남지 않게 비운다(#613) — daemon은
# code location reload(새 프로세스)로 최신 override를 반영하므로 webserver reload만으로는
# 즉시 적용되지 않는다.
load_schedule_cron_overrides.cache_clear()
"""``dagster dev -m kortravelmap.dagster.definitions`` 진입점."""
