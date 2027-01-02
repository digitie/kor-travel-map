"""이미 있는 장소에 다른 기관의 자료를 붙이는 asset·job·schedule.

Feature를 만들지 않는다. 원천 목록을 끝까지 받아 장소와 맞추고 ``feature.place_supplements``에서 그
자료의 행을 통째로 바꾼다. 붙인 수와 못 붙인 수를 까닭별로 run에 남긴다.

- 일정은 모두 꺼진 채 배포한다.
- 키가 없거나 활용신청이 되지 않은 자료는 실패로 쌓지 않는다. ``state=신청 필요``로 끝난다. 전에
  받은 적이 있는 자료가 거부되면 키가 만료된 것이므로 실패다.
- 사용 설정이 꺼진 자료(명소발굴 100×100)는 원천을 부르지 않고 저장한 행을 지운다.
- 목록 하나로 된 자료가 불완전하거나 직전보다 20% 넘게 줄면 바꾸지 않고 실패한다.
- 장소나 시군구마다 따로 받는 자료는 받은 만큼 저장한다. 하루 몫이나 일시 장애로 멈추면
  ``state=일부``로 끝나고, 못 받은 곳이 많으면 저장한 뒤 실패한다.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

from kortravelcommon.dagster_runtime import SINGLE_PROCESS_EXECUTOR
from kortravelmap.core.place_supplement_catalog import SUPPLEMENT_DATASETS
from kortravelmap.core.snapshot_shrink import SnapshotShrinkRefused
from kortravelmap.infra.provider_credentials import effective_credential
from kortravelmap.settings import KorTravelMapSettings

from dagster import (
    MAX_RUNTIME_SECONDS_TAG,
    AssetExecutionContext,
    AssetsDefinition,
    AssetSelection,
    Failure,
    MaterializeResult,
    asset,
    define_asset_job,
)

from . import place_supplement_fetchers as fetchers
from .assets import (
    GEO_HEAVY_POOL,
    SNAPSHOT_SHRINK_OVERRIDE_TAG,
    TOURAPI_EXTRA_SERVICE_DEFAULT_DAILY_BUDGET,
    _tourapi_auth_failure,
    tourapi_extra_snapshot_guard,
    tourapi_list_call_guard,
)
from .run_priority import run_priority_tags
from .schedule_factory import KST_TIMEZONE, map_schedule
from .upstream_requests import counting_upstream_requests
from .upstream_transient import is_transient_upstream_failure

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient

__all__ = [
    "APPLICATION_NEEDED",
    "PLACE_SUPPLEMENT_ASSETS",
    "PLACE_SUPPLEMENT_JOBS",
    "PLACE_SUPPLEMENT_SCHEDULES",
    "run_place_supplement",
]

APPLICATION_NEEDED: Final = "신청 필요"

Fetch = Callable[
    [AssetExecutionContext, KorTravelMapSettings, "AsyncKorTravelMapClient"],
    Awaitable[fetchers.SupplementBatch],
]


def _keyless(
    fetch: Callable[[KorTravelMapSettings], Awaitable[fetchers.SupplementBatch]],
) -> Fetch:
    async def run(
        context: AssetExecutionContext,
        settings: KorTravelMapSettings,
        client: AsyncKorTravelMapClient,
    ) -> fetchers.SupplementBatch:
        return await fetch(settings)

    return run


async def _barrier_free(
    context: AssetExecutionContext,
    settings: KorTravelMapSettings,
    client: AsyncKorTravelMapClient,
) -> fetchers.SupplementBatch:
    return await fetchers.fetch_supplement_barrier_free(
        settings,
        known_ids=await client.tourapi_content_ids(),
        previous=await client.read_supplement_payloads("visitkorea_barrier_free"),
        before_call=tourapi_list_call_guard(
            context, "barrier_free", daily=TOURAPI_EXTRA_SERVICE_DEFAULT_DAILY_BUDGET
        ),
    )


async def _concentration(
    context: AssetExecutionContext,
    settings: KorTravelMapSettings,
    client: AsyncKorTravelMapClient,
) -> fetchers.SupplementBatch:
    return await fetchers.fetch_supplement_concentration(
        settings,
        previous=await client.read_supplement_payloads("visitkorea_concentration"),
        before_call=tourapi_list_call_guard(
            context, "concentration", daily=TOURAPI_EXTRA_SERVICE_DEFAULT_DAILY_BUDGET
        ),
    )


@dataclass(frozen=True, slots=True)
class _Plan:
    dataset_key: str
    period: str
    fetch: Fetch


_PLANS: Final = (
    _Plan(
        "krheritage_boundaries",
        "monthly",
        _keyless(fetchers.fetch_supplement_heritage_boundaries),
    ),
    _Plan(
        "krheritage_palace_buildings",
        "monthly",
        _keyless(fetchers.fetch_supplement_palace_buildings),
    ),
    _Plan(
        "datagokr_good_price_stores",
        "monthly",
        _keyless(fetchers.fetch_supplement_good_price_stores),
    ),
    _Plan(
        "datagokr_century_stores", "monthly", _keyless(fetchers.fetch_supplement_century_stores)
    ),
    _Plan(
        "datagokr_barrier_free_hotels",
        "monthly",
        _keyless(fetchers.fetch_supplement_barrier_free_hotels),
    ),
    _Plan("datagokr_city_tours", "monthly", _keyless(fetchers.fetch_supplement_city_tours)),
    _Plan("visitkorea_barrier_free", "daily", _barrier_free),
    _Plan("visitkorea_concentration", "daily", _concentration),
    _Plan("enckc_articles", "monthly", _keyless(fetchers.fetch_supplement_encyclopedia)),
    _Plan("visitkorea_spot100", "monthly", _keyless(fetchers.fetch_supplement_spot100)),
)


def _failure(dataset_key: str, reason: str, exc: BaseException) -> Failure:
    return Failure(
        description=f"{dataset_key}: 저장한 행을 바꾸지 않았다 — {exc}",
        metadata={"terminal_reason": reason, "provider_error": type(exc).__name__},
        allow_retries=False,
    )


async def run_place_supplement(
    context: AssetExecutionContext, dataset_key: str, fetch: Fetch
) -> dict[str, Any]:
    """자료 하나를 받아 장소에 붙인다 → run metadata."""
    dataset = SUPPLEMENT_DATASETS[dataset_key]
    settings = KorTravelMapSettings()
    client = cast("AsyncKorTravelMapClient", cast(Any, context.resources).kor_travel_map_client)
    if dataset.enabled_setting is not None and not getattr(settings, dataset.enabled_setting):
        deleted = await client.purge_place_supplements(dataset_key)
        context.log.warning(f"{dataset.label}: 사용 설정이 꺼져 있어 {deleted}건을 지웠다")
        return {"state": "꺼짐", "deleted": deleted}
    if dataset.credential is not None and (
        effective_credential(settings, dataset.credential) is None
    ):
        context.log.warning(f"{dataset.label}: 키가 없어 원천을 부르지 않았다")
        return {"state": APPLICATION_NEEDED, "reason": "키 없음"}
    try:
        with counting_upstream_requests() as upstream:
            batch = await fetch(context, settings, client)
    except Exception as exc:
        if dataset.credential is not None and _tourapi_auth_failure(exc) is not None:
            if await client.read_supplement_payloads(dataset_key):
                raise _failure(dataset_key, "auth", exc) from exc
            context.log.warning(f"{dataset.label}: 권한이 없다 — 활용신청을 확인한다")
            return {"state": APPLICATION_NEEDED, "reason": "권한 없음"}
        raise
    items = batch.items
    if not items:
        raise Failure(description=f"{dataset_key}: 목록이 0건이다", allow_retries=False)
    try:
        result = await client.refresh_place_supplements(
            dataset_key,
            items,
            complete=batch.is_complete,
            allow_shrink=tourapi_extra_snapshot_guard(context) is None,
        )
    except SnapshotShrinkRefused as exc:
        context.log.error(
            f"{dataset_key}: 정말 줄었으면 {SNAPSHOT_SHRINK_OVERRIDE_TAG}=true로 한 번 돌린다"
        )
        raise _failure(dataset_key, "snapshot_shrink", exc) from exc
    metadata = {
        "state": "완료" if batch.is_complete and batch.stopped is None else "일부",
        "stopped": batch.stopped or "",
        "skipped": len(batch.skipped),
        "skipped_reasons": [f"{key}: {reason}" for key, reason in batch.skipped.items()][:20],
        "upstream_requests": upstream[0],
        "items": result.items,
        "not_ready": sum(not item.is_ready for item in items),
        "deleted": result.deleted,
        "inserted": result.inserted,
        **result.counts,
    }
    context.log.info(
        f"{dataset.label}: {result.items}건 가운데 {result.counts['attached']}건을 붙였다 · "
        f"{dict(sorted(result.counts.items()))}"
    )
    if batch.skipped or batch.stopped:
        context.log.warning(
            f"{dataset.label}: 건너뜀 {len(batch.skipped)} {batch.skipped} · "
            f"멈춘 까닭 {batch.stopped or '없음'}"
        )
    if batch.failure is not None:
        raise Failure(
            description=f"{dataset_key}: 받은 {result.items}건은 저장했다 — {batch.failure}",
            metadata=metadata,
            allow_retries=is_transient_upstream_failure(batch.failure),
        ) from batch.failure
    return metadata


def _tags(dataset_key: str) -> dict[str, str]:
    return {
        "kor_travel_map.job_scope": "place_enrichment",
        "kor_travel_map.job_kind": f"place_supplement_{dataset_key}",
        "kor_travel_map.timezone": KST_TIMEZONE,
    }


def _asset(plan: _Plan) -> AssetsDefinition:
    @asset(
        name=f"place_supplement_{plan.dataset_key}",
        group_name="place_enrichment",
        required_resource_keys={"kor_travel_map_client"},
        pool=GEO_HEAVY_POOL,
        description=f"{SUPPLEMENT_DATASETS[plan.dataset_key].label}을(를) 이미 있는 장소에 붙인다.",
    )
    async def _supplement(context: AssetExecutionContext) -> MaterializeResult[None]:
        return MaterializeResult(
            metadata=await run_place_supplement(context, plan.dataset_key, plan.fetch)
        )

    return _supplement


def _job(plan: _Plan, definition: AssetsDefinition) -> Any:
    name = f"place_supplement_{plan.dataset_key}_job"
    return define_asset_job(
        name=name,
        executor_def=SINGLE_PROCESS_EXECUTOR,
        selection=AssetSelection.assets(definition),
        tags={
            **_tags(plan.dataset_key),
            MAX_RUNTIME_SECONDS_TAG: "3600",
            **run_priority_tags(name),
        },
        description=f"{SUPPLEMENT_DATASETS[plan.dataset_key].label} 보조 자료 갱신.",
    )


PLACE_SUPPLEMENT_ASSETS: Final = [_asset(plan) for plan in _PLANS]
PLACE_SUPPLEMENT_JOBS: Final = [
    _job(plan, definition)
    for plan, definition in zip(_PLANS, PLACE_SUPPLEMENT_ASSETS, strict=True)
]
PLACE_SUPPLEMENT_SCHEDULES: Final = [
    map_schedule(
        name=f"place_supplement_{plan.dataset_key}_{plan.period}_schedule",
        job=job,
        tags=_tags(plan.dataset_key),
        description=f"{SUPPLEMENT_DATASETS[plan.dataset_key].label} 보조 자료 갱신. 기본 STOPPED.",
    )
    for plan, job in zip(_PLANS, PLACE_SUPPLEMENT_JOBS, strict=True)
]
