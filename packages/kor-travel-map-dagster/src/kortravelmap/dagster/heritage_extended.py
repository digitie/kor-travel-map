"""민속·등록·시도 지정 국가유산의 적재.

국보·보물·사적·명승·천연기념물을 받는 수집(``feature_place_krheritage_items``)과 자료, job, 은퇴
범위를 모두 나눈다. 1만 2천여 건이라 종목마다 받고 바로 저장한다.

- 한 종목의 실패는 그 종목만 막는다. 나머지 종목을 저장한 뒤 실행을 실패로 끝낸다.
- 원천이나 지오코더가 잠시 답하지 않으면 남은 종목도 같으므로 거기서 멈춘다.
- 다시 실행하면 최근에 실은 종목을 건너뛰고 남은 종목부터 받는다. 모두 실었으면 처음부터
  다시 받는다.
"""

import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, cast

from kortravelmap.dto.geo_dataset import GeoApplied
from kortravelmap.providers.krheritage import (
    DATASET_KEY_EXTENDED_HERITAGE,
    EXTENDED_HERITAGE_KINDS,
    PROVIDER_NAME,
    heritage_items_to_bundles,
)
from kortravelmap.settings import KorTravelMapSettings

from dagster import AssetExecutionContext, Failure, asset

from .assets import (
    _COMMON_RESOURCE_KEYS,
    FEATURE_LOAD_RETRY_POLICY,
    GEO_HEAVY_POOL,
    _address_geocoder,
    _feature_result_cursor_extra,
    _fetched_at,
    _krheritage_detail_failure_metadata,
    _load,
    _record_feature_sync_success,
    _record_list,
    _resource_object,
    _reverse_geocoder,
    _transform_reusing_geo,
)
from .etl import DagsterFeatureLoadResult, _add_output_metadata
from .feature_operation_tracking import run_tracked_feature_asset
from .mcst_features import _retryable_load_failure
from .provider_fetchers import (
    KrHeritageDetailOutage,
    KrHeritageDetailUnavailable,
    KrHeritageKindSource,
    krheritage_detail_failures_mostly_transient,
)
from .quota_exhaustion import quota_exhaustion_cause
from .run_deadline import run_deadline
from .upstream_transient import is_transient_upstream_failure

if TYPE_CHECKING:
    from collections.abc import Iterable

    from kortravelmap.client import AsyncKorTravelMapClient
    from kortravelmap.infra.source_replay_repo import CurrentSourceRecord

__all__ = [
    "feature_place_krheritage_extended_heritages",
    "run_feature_place_krheritage_extended_heritages",
]

_RUN_CAP_SECONDS: Final = 21_600
_START_KINDS_WITHIN_SECONDS: Final = 7_200
"""실행을 시작하고 이 시간이 지나면 새 종목을 시작하지 않는다."""
_ROUND: Final = timedelta(days=20)
"""이 안에 실은 종목은 이번 차례에 이미 받은 것으로 본다. 월 1회 일정보다 짧다."""


def _pending_kinds(
    records: Iterable[CurrentSourceRecord], now: datetime
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(이번에 받을 종목, 이미 실어 건너뛸 종목). 종목은 한 transaction으로 저장된다."""
    done = {
        record.source_entity_id.split("-", 1)[0]
        for record in records
        if now - record.observed_at < _ROUND
    }
    if done.issuperset(EXTENDED_HERITAGE_KINDS):
        done = set()
    return (
        tuple(kind for kind in EXTENDED_HERITAGE_KINDS if kind not in done),
        tuple(kind for kind in EXTENDED_HERITAGE_KINDS if kind in done),
    )


def _is_temporary(exc: Exception) -> bool:
    if isinstance(exc, KrHeritageDetailOutage):
        return krheritage_detail_failures_mostly_transient(exc.failed)
    return is_transient_upstream_failure(exc) or _retryable_load_failure(exc)


async def _load_kind(
    context: AssetExecutionContext,
    client: AsyncKorTravelMapClient,
    source: KrHeritageKindSource,
    fetched_at: datetime,
) -> tuple[DagsterFeatureLoadResult, tuple[KrHeritageDetailUnavailable, ...]]:
    label = EXTENDED_HERITAGE_KINDS[source.kind_code]
    found = await source.fetch()
    if not found.records:
        raise ValueError(f"{label}({source.kind_code}): 실을 행이 0건이다")
    bundles = await _transform_reusing_geo(
        context,
        heritage_items_to_bundles,
        found.records,
        fetched_at=fetched_at,
        reverse_geocoder=_reverse_geocoder(context),
        address_geocoder=_address_geocoder(context),
        include_unverified_images=KorTravelMapSettings().allow_unverified_heritage_images,
    )
    # 원천에서 빠진 장소는 내리지 않는다(국가유산 본체와 같다). 상세를 못 받은 곳도 그대로 남는다.
    result = await _load(
        context,
        provider=PROVIDER_NAME,
        dataset_key=DATASET_KEY_EXTENDED_HERITAGE,
        bundles=bundles,
        authoritative_snapshot_complete=False,
        # 종목 하나를 한 transaction으로 저장한다. 반만 저장된 종목이 "받은 종목"으로 보이지 않는다.
        load_all=lambda kind_bundles, geo: client.load_feature_bundles(kind_bundles, geo=geo),
        record_sync_state=False,
        geo_applied=GeoApplied(reverse=True, geocode=False),
        address_failure_mode="drop",
    )
    context.log.info(
        f"{label}({source.kind_code}): {len(bundles)}곳을 실었다 · 찾아갈 자리가 없는 유물 "
        f"{found.not_visitable}건 · 상세를 못 받은 곳 {len(found.failed)}건"
    )
    return result, found.failed


async def run_feature_place_krheritage_extended_heritages(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    """종목마다 받아 저장하고, 못 받은 종목이 있으면 마지막에 실패로 끝낸다."""
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    deadline = run_deadline(
        cast(Any, context), _RUN_CAP_SECONDS, _RUN_CAP_SECONDS - _START_KINDS_WITHIN_SECONDS
    )
    fetched_at = await _fetched_at(context)
    stored, _ = await client.read_current_source_records(
        provider=PROVIDER_NAME, dataset_key=DATASET_KEY_EXTENDED_HERITAGE
    )
    pending, skipped = _pending_kinds(stored, fetched_at)
    sources: dict[str, KrHeritageKindSource] = {
        source.kind_code: source
        for source in await _record_list(context, "krheritage_extended_kinds")
    }
    total: DagsterFeatureLoadResult | None = None
    loaded: list[str] = []
    unavailable: list[KrHeritageDetailUnavailable] = []
    failures: dict[str, Exception] = {}
    stopped: str | None = None
    for kind in pending:
        if time.monotonic() > deadline:
            stopped = "실행 시간이 다 됐다"
            break
        try:
            result, missing = await _load_kind(context, client, sources[kind], fetched_at)
        except Exception as exc:
            if quota_exhaustion_cause(exc) is not None:
                raise
            context.log.error(f"{EXTENDED_HERITAGE_KINDS[kind]}({kind}): 저장하지 못했다 — {exc}")
            failures[kind] = exc
            if _is_temporary(exc):
                stopped = "원천이나 지오코더가 잠시 답하지 않는다"
                break
            continue
        total = result if total is None else total.merge(result)
        loaded.append(kind)
        unavailable.extend(missing)
    left = [kind for kind in pending if kind not in loaded]
    metadata: dict[str, Any] = {
        "kinds_loaded": ", ".join(loaded),
        "kinds_already_loaded": ", ".join(skipped),
        "kinds_left": ", ".join(left),
        **_krheritage_detail_failure_metadata(unavailable),
    }
    if left:
        reasons = ", ".join(f"{kind} {type(exc).__name__}" for kind, exc in failures.items())
        raise Failure(
            description=(
                f"국가유산 추가 종목 {len(left)}개를 못 실었다: {', '.join(left)}. "
                f"{stopped or '종목마다 난 오류를 확인한다'}"
                f"{f' ({reasons})' if reasons else ''}. 실은 종목은 저장했다. 다시 실행하면 남은 "
                "종목부터 받는다."
            ),
            metadata=metadata,
            allow_retries=bool(failures) and all(map(_is_temporary, failures.values())),
        )
    assert total is not None
    _add_output_metadata(context, metadata)
    await _record_feature_sync_success(
        context,
        client,
        provider=PROVIDER_NAME,
        dataset_key=DATASET_KEY_EXTENDED_HERITAGE,
        cursor_extra=_feature_result_cursor_extra(total),
    )
    return total


@asset(
    group_name="features_place",
    required_resource_keys=_COMMON_RESOURCE_KEYS | {"krheritage_extended_kinds"},
    retry_policy=FEATURE_LOAD_RETRY_POLICY,
    pool=GEO_HEAVY_POOL,
)
async def feature_place_krheritage_extended_heritages(
    context: AssetExecutionContext,
) -> DagsterFeatureLoadResult:
    return await run_tracked_feature_asset(
        context, run_feature_place_krheritage_extended_heritages
    )
