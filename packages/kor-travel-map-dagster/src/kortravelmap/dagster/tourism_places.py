"""관광안내소·온천·향토문화유산·공중화장실·공연전시 일정의 적재.

장소 네 자료는 500행 안팎으로 나눠 묶음마다 저장한다. 공중화장실은 5만 곳이 넘어 한 번의 실행 시간
안에 다 찾지 못할 수 있다. 새로 생기거나 바뀐 행부터 처리하므로 시간이 모자라 멈춰도 다음 실행이
이어서 채운다. 새 행을 다 처리하지 못한 실행은 실패로 끝내고 원천에서 빠진 장소도 내리지 않는다.
"""

import math
import time
from collections.abc import Container
from functools import partial
from typing import TYPE_CHECKING, Any, Final, cast

from kortravelmap.core.ids import make_payload_hash
from kortravelmap.core.types import KST
from kortravelmap.dto.geo_dataset import GeoApplied
from kortravelmap.providers.culture_events import (
    CULTURE_EVENT_ENTITY_TYPE,
    DATASET_KEY_CULTURE_EVENTS,
    culture_events_to_bundles,
)
from kortravelmap.providers.culture_events import PROVIDER_NAME as CULTURE_PROVIDER_NAME
from kortravelmap.providers.tourism_places import (
    TOURISM_PLACE_DATASETS,
    DesignatedHeritages,
    TourismPlaceRow,
    select_tourism_place_rows,
    tourism_places_to_bundles,
)
from kortravelmap.settings import KorTravelMapSettings

from dagster import AssetExecutionContext, Failure, asset

from .assets import (
    _COMMON_RESOURCE_KEYS,
    _STANDARD_RETIRE_RATIO_ENV,
    FEATURE_LOAD_RETRY_POLICY,
    GEO_HEAVY_POOL,
    SNAPSHOT_SHRINK_OVERRIDE_TAG,
    _address_geocoder,
    _feature_result_cursor_extra,
    _fetched_at,
    _load,
    _record_feature_sync_success,
    _record_list,
    _refuse_empty_conversion,
    _resource_object,
    _reverse_geocoder,
    _transform_reusing_geo,
    tourapi_extra_snapshot_guard,
)
from .etl import DagsterFeatureLoadResult, _add_output_metadata
from .feature_operation_tracking import run_tracked_feature_asset
from .run_deadline import run_deadline
from .standard_snapshot_guards import (
    check_snapshot_retirement,
    refuse_geocode_storm,
    refuse_unsafe_retirement,
)

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient

__all__ = [
    "TOURISM_FEATURE_ASSETS",
    "feature_event_mcst_culture_events",
    "feature_place_mois_public_restrooms",
    "feature_place_standard_hot_springs",
    "feature_place_standard_local_heritages",
    "feature_place_standard_tourist_information_centers",
    "run_feature_event_mcst_culture_events",
    "run_feature_place_mois_public_restrooms",
    "run_feature_place_standard_hot_springs",
    "run_feature_place_standard_local_heritages",
    "run_feature_place_standard_tourist_information_centers",
]

_CHUNK_ROWS: Final = 500
_RUN_CAP_SECONDS: Final = 21_600
_DESIGNATED_MIN: Final = 10_000
"""지정 유산 목록의 최소 건수. 2027-01-02에 해제된 것을 빼고 1만 5천 건쯤이다."""
_CULTURE_ABSENT_MAX_RATIO: Final = 0.5
"""끝나지 않은 행사가 한 번에 이보다 많이 빠지면 목록이 잘린 것으로 본다."""
_CULTURE_GUARD_MIN: Final = 20
_LOAD_SECONDS: Final = 7_200
"""한 번에 싣는 시간. 같은 pool의 아침 수집이 오래 기다리지 않게 묶는다."""


async def _load_tourism_places(
    context: AssetExecutionContext, dataset_key: str, *, designated: Container[object] = ()
) -> DagsterFeatureLoadResult:
    """목록 전체를 묶음으로 나눠 싣고, 끝까지 갔을 때만 빠진 장소를 내린다."""
    dataset = TOURISM_PLACE_DATASETS[dataset_key]
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    deadline = run_deadline(cast(Any, context), _RUN_CAP_SECONDS, _RUN_CAP_SECONDS - _LOAD_SECONDS)
    fetched_at = await _fetched_at(context)
    records = await _record_list(context, dataset_key)
    if not records:
        raise Failure(description=f"{dataset.label}: 받은 목록이 0행이라 적재를 멈춘다.")
    selection = select_tourism_place_rows(dataset_key, records, designated=designated)
    refuse_geocode_storm(selection, label=dataset.label)
    _refuse_empty_conversion(selection.rows, records, replay=False, label=dataset.label)

    current, _ = await client.read_current_source_records(
        provider=dataset.provider, dataset_key=dataset_key
    )
    stored = {
        record.source_entity_id: record for record in current if record.withdrawn_at is None
    }
    field = dataset.institution_field
    keys = {key for _, key in selection.rows}
    check = check_snapshot_retirement(
        {key: str(record.raw_data.get(field) or "") for key, record in stored.items()},
        keys,
        {str(row.raw.get(field) or "") for row, _ in selection.rows},
        max_absent_ratio=KorTravelMapSettings().standard_retire_max_absent_ratio,
    )
    refuse_unsafe_retirement(check, label=dataset.label, env_name=_STANDARD_RETIRE_RATIO_ENV)

    fresh: list[tuple[TourismPlaceRow, str]] = []
    unchanged: list[tuple[TourismPlaceRow, str]] = []
    for row, key in selection.rows:
        before = stored.get(key)
        same = before is not None and before.raw_payload_hash == make_payload_hash(dict(row.raw))
        (unchanged if same else fresh).append((row, key))
    rows = [*fresh, *unchanged]
    # 묶음 크기를 고르게 나눈다. 끝에 몇 행짜리 묶음이 남으면 한 행의 오류가 큰 비율로 보인다.
    count = math.ceil(len(rows) / _CHUNK_ROWS)
    size = math.ceil(len(rows) / count)
    total: DagsterFeatureLoadResult | None = None
    located = loaded = 0
    for start in range(0, len(rows), size):
        late = time.monotonic() > deadline
        if late and start < len(fresh):
            raise Failure(
                description=(
                    f"{dataset.label}: 실행 시간이 다 되어 새 행 {len(fresh) - start}곳을 남겼다. "
                    "다시 실행하면 남은 곳부터 이어진다. 빠진 장소는 내리지 않았다."
                ),
                allow_retries=False,
            )
        last = late or start + size >= len(rows)
        bundles = await _transform_reusing_geo(
            context,
            partial(tourism_places_to_bundles, dataset_key),
            rows[start : start + size],
            fetched_at=fetched_at,
            reverse_geocoder=_reverse_geocoder(context),
            address_geocoder=_address_geocoder(context),
        )
        located += sum(bundle.feature.coord is not None for bundle in bundles)
        loaded += len(bundles)
        result = await _load(
            context,
            provider=dataset.provider,
            dataset_key=dataset_key,
            bundles=bundles,
            authoritative_snapshot_complete=last,
            source_entity_type=dataset.place_kind if last else None,
            retire_absent_from_snapshot=last,
            # 앞 묶음에서 실은 곳과 이번에 못 실은 곳도 목록에는 있던 것이다.
            retained_source_entity_ids=keys if last else (),
            record_sync_state=False,
            geo_applied=GeoApplied(reverse=True, geocode=False),
            address_failure_mode="drop",
        )
        total = result if total is None else total.merge(result)
        if last:
            break
    assert total is not None
    _add_output_metadata(
        context,
        {
            **selection.as_metadata(),
            **check.as_metadata(),
            "rows_new_or_changed": len(fresh),
            "rows_processed": loaded,
            "rows_left_for_next_run": len(rows) - loaded,
            "rows_without_coordinate": loaded - located,
        },
    )
    if loaded == len(rows):
        total = total.complete_authoritative_snapshot()
    await _record_feature_sync_success(
        context,
        client,
        provider=dataset.provider,
        dataset_key=dataset_key,
        cursor_extra=_feature_result_cursor_extra(total),
        observation_receipt=total.observation_receipt,
    )
    return total


async def run_feature_place_standard_tourist_information_centers(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    """전국관광안내소표준데이터."""
    return await _load_tourism_places(context, "datagokr_tourist_information_centers")


async def run_feature_place_standard_hot_springs(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    """전국온천표준데이터."""
    return await _load_tourism_places(context, "datagokr_hot_springs")


async def run_feature_place_standard_local_heritages(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    """전국향토문화유적표준데이터. 국가유산청이 싣는 지정 유산은 뺀다."""
    designated = DesignatedHeritages(await _record_list(context, "krheritage_designations"))
    if designated.size < _DESIGNATED_MIN:
        raise Failure(
            description=(
                f"향토문화유산: 지정 유산 목록이 {designated.size}건뿐이라 섞인 지정 유산을 가려낼 "
                "수 없다. 적재를 멈춘다."
            )
        )
    return await _load_tourism_places(
        context, "datagokr_local_heritages", designated=designated
    )


async def run_feature_place_mois_public_restrooms(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    """공중화장실정보."""
    return await _load_tourism_places(context, "mois_public_restrooms")


async def run_feature_event_mcst_culture_events(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    """한눈에보는문화정보의 공연·전시 일정. 기간이 지난 일정은 다음 목록에 없으므로 내려간다."""
    fetched_at = await _fetched_at(context)
    records = await _record_list(context, DATASET_KEY_CULTURE_EVENTS)
    if not records:
        raise Failure(description="한눈에보는문화정보: 받은 목록이 0행이라 적재를 멈춘다.")
    bundles = await _transform_reusing_geo(
        context,
        culture_events_to_bundles,
        records,
        fetched_at=fetched_at,
        reverse_geocoder=_reverse_geocoder(context),
    )
    _refuse_empty_conversion(bundles, records, replay=False, label="한눈에보는문화정보")
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    current, _ = await client.read_current_source_records(
        provider=CULTURE_PROVIDER_NAME, dataset_key=DATASET_KEY_CULTURE_EVENTS
    )
    today = f"{fetched_at.astimezone(KST):%Y%m%d}"
    check = check_snapshot_retirement(
        {
            record.source_entity_id: None
            for record in current
            # 끝난 행사는 목록에서 빠지는 것이 맞다.
            if record.withdrawn_at is None and str(record.raw_data.get("endDate") or "") >= today
        },
        {bundle.source_record.source_entity_id for bundle in bundles},
        (),
        max_absent_ratio=(
            _CULTURE_ABSENT_MAX_RATIO if tourapi_extra_snapshot_guard(context) else 1.0
        ),
    )
    if check.previous_active >= _CULTURE_GUARD_MIN and not check.safe:
        raise Failure(
            description=(
                f"한눈에보는문화정보: 끝나지 않은 행사 {check.previous_active}건 가운데 "
                f"{check.absent}건이 목록에서 빠졌다. 저장한 행사를 내리지 않고 멈춘다. "
                f"정말 줄었으면 {SNAPSHOT_SHRINK_OVERRIDE_TAG}=true로 한 번 돌린다."
            ),
            metadata=dict(check.as_metadata()),  # type: ignore[arg-type]
            allow_retries=False,
        )
    _add_output_metadata(context, check.as_metadata())
    return await _load(
        context,
        provider=CULTURE_PROVIDER_NAME,
        dataset_key=DATASET_KEY_CULTURE_EVENTS,
        bundles=bundles,
        authoritative_snapshot_complete=True,
        source_entity_type=CULTURE_EVENT_ENTITY_TYPE,
        retire_absent_from_snapshot=True,
        geo_applied=GeoApplied(reverse=True, geocode=False),
        address_failure_mode="drop",
    )


@asset(
    group_name="features_place",
    required_resource_keys=_COMMON_RESOURCE_KEYS | {"datagokr_tourist_information_centers"},
    retry_policy=FEATURE_LOAD_RETRY_POLICY,
    pool=GEO_HEAVY_POOL,
)
async def feature_place_standard_tourist_information_centers(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    return await run_tracked_feature_asset(
        context, run_feature_place_standard_tourist_information_centers
    )


@asset(
    group_name="features_place",
    required_resource_keys=_COMMON_RESOURCE_KEYS | {"datagokr_hot_springs"},
    retry_policy=FEATURE_LOAD_RETRY_POLICY,
    pool=GEO_HEAVY_POOL,
)
async def feature_place_standard_hot_springs(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    return await run_tracked_feature_asset(context, run_feature_place_standard_hot_springs)


@asset(
    group_name="features_place",
    required_resource_keys=(
        _COMMON_RESOURCE_KEYS | {"datagokr_local_heritages", "krheritage_designations"}
    ),
    retry_policy=FEATURE_LOAD_RETRY_POLICY,
    pool=GEO_HEAVY_POOL,
)
async def feature_place_standard_local_heritages(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    return await run_tracked_feature_asset(context, run_feature_place_standard_local_heritages)


@asset(
    group_name="features_place",
    required_resource_keys=_COMMON_RESOURCE_KEYS | {"mois_public_restrooms"},
    retry_policy=FEATURE_LOAD_RETRY_POLICY,
    pool=GEO_HEAVY_POOL,
)
async def feature_place_mois_public_restrooms(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    return await run_tracked_feature_asset(context, run_feature_place_mois_public_restrooms)


@asset(
    group_name="features_event",
    required_resource_keys=_COMMON_RESOURCE_KEYS | {"mcst_culture_events"},
    retry_policy=FEATURE_LOAD_RETRY_POLICY,
    pool=GEO_HEAVY_POOL,
)
async def feature_event_mcst_culture_events(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    return await run_tracked_feature_asset(context, run_feature_event_mcst_culture_events)


TOURISM_FEATURE_ASSETS: Final = [
    feature_place_standard_tourist_information_centers,
    feature_place_standard_hot_springs,
    feature_place_standard_local_heritages,
    feature_place_mois_public_restrooms,
    feature_event_mcst_culture_events,
]
