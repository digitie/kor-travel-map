"""Dagster code location entrypoint."""

from __future__ import annotations

from typing import Any, Final, cast

from kortravelcommon.collection_sampler import start_collection_sampler
from kortravelcommon.dagster_runtime import RETRY_WAIT_EXECUTOR
from kortravelmap.infra.models import collection_load_table_pair
from kortravelmap.settings import KorTravelMapSettings

from dagster import (
    Definitions,
    ResourceDefinition,
    resource,
)

from .assets import FEATURE_LOAD_ASSETS
from .batch_dag import BATCH_DAG_JOBS
from .collection_settings import collection_engine
from .feature_operation_completion import FEATURE_OPERATION_COMPLETION_JOBS
from .feature_operation_sensors import FEATURE_OPERATION_TRACKING_SENSORS
from .feature_update_runner import feature_update_runner_resource
from .file_registry_scan import (
    FILE_REGISTRY_SCAN_JOBS,
    FILE_REGISTRY_SCAN_SCHEDULES,
)
from .geo_release_sensor import kor_travel_geo_release_sensor
from .heritage_extended import feature_place_krheritage_extended_heritages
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
from .place_supplements import (
    PLACE_SUPPLEMENT_ASSETS,
    PLACE_SUPPLEMENT_JOBS,
    PLACE_SUPPLEMENT_SCHEDULES,
)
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
from .schedules import FEATURE_LOAD_JOBS, FEATURE_LOAD_SCHEDULES
from .sensors import FEATURE_UPDATE_JOBS, FEATURE_UPDATE_SENSORS
from .tourapi_photo_gallery import (
    TOURAPI_PHOTO_GALLERY_ASSETS,
    TOURAPI_PHOTO_GALLERY_JOBS,
    TOURAPI_PHOTO_GALLERY_SCHEDULES,
)
from .tourism_places import TOURISM_FEATURE_ASSETS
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
    "krheritage_items",
    "krheritage_extended_kinds",
    "krheritage_designations",
    "krheritage_events",
    "mois_license_records",
    "mois_dataset_key",
    "mois_load_plan",
    "knps_cultural_resources",
    "datagokr_river_museums",
    "datagokr_visiting_breweries",
    "tourapi_durunubi_courses",
    "standard_museums",
    "standard_tourist_attractions",
    "standard_parking_lots",
    "standard_special_streets",
    "standard_traditional_markets",
    "standard_city_parks",
    "standard_rural_experience_villages",
    "datagokr_file_data_records",
    "datagokr_file_data_dataset_key",
    "datagokr_tourist_information_centers",
    "datagokr_hot_springs",
    "datagokr_local_heritages",
    "mois_public_restrooms",
    "mcst_culture_events",
    "khoa_beaches",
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

# strict_address는 주소/좌표 검증 모드(strict/drop/off, #376)를 settings에서 읽는다.
SETTINGS_VALUE_RESOURCES: Final[dict[str, str]] = {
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
    @resource(description=f"{key} resource 값을 ``KorTravelMapSettings.{attr}``에서 읽는다.")
    def _resource() -> object:
        return getattr(KorTravelMapSettings(), attr)

    return _resource


# 공용 운영 콘솔 호출 로그(§9.4) — production profile에서만 ``ops.ops_call_log`` 싱크를 단다.
install_dagster_call_logging()
# 수집 화면의 부하 기록. code server에서만 자식 실행을 잰다.
start_collection_sampler(collection_engine, collection_load_table_pair)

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
        feature_place_krheritage_extended_heritages,
        *TOURISM_FEATURE_ASSETS,
        *TOURAPI_PHOTO_GALLERY_ASSETS,
        *PLACE_SUPPLEMENT_ASSETS,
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
            *WIKIPEDIA_JOBS,
            *TOURAPI_PHOTO_GALLERY_JOBS,
            *PLACE_SUPPLEMENT_JOBS,
        ],
    ),
    schedules=[
        *FEATURE_LOAD_SCHEDULES,
        *MAINTENANCE_SCHEDULES,
        *MOIS_SOURCE_SYNC_SCHEDULES,
        *MANUAL_PROVIDER_DEDUP_SCHEDULES,
        *FILE_REGISTRY_SCAN_SCHEDULES,
        *WIKIPEDIA_SCHEDULES,
        *TOURAPI_PHOTO_GALLERY_SCHEDULES,
        *PLACE_SUPPLEMENT_SCHEDULES,
    ],
    sensors=[
        *FEATURE_UPDATE_SENSORS,
        *FEATURE_OPERATION_TRACKING_SENSORS,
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
"""``dagster dev -m kortravelmap.dagster.definitions`` 진입점."""
