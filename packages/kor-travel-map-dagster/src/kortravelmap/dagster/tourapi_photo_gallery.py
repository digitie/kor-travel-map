"""TourAPI 관광사진 → 장소 이미지 보강 asset·job·schedule(ADR-130 관광사진).

Feature를 만들지 않는다. 갤러리 목록 전량(``galleryList1``, 제목별 대표 사진)을 받아 공개 place와
제목·촬영장소로 매칭하고(``core.gallery_match``, 모호하면 담지 않음) Feature 밖 파생 표
``feature.place_gallery_images``를 통째로 바꾼다. 공개 상세가 읽을 때 ``visitor_info.images`` 뒤에
잇는다.

- kill switch ``KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_ENABLED``가 꺼져 있으면 원천을 부르기 전에
  멈춘다(표는 그대로).
- data.go.kr 호출은 직전마다 그날 장부(op ``photo_gallery``)에 한 건씩 예약한다. 장부가 없는 실행은
  fetcher 페이지 상한만으로 묶인다(ADR-130 결정 1).
- 목록이 불완전하거나(``totalCount`` 없음 포함) 장부가 바닥나면 표를 바꾸지 않고 실패한다.
- 매칭 결과가 지금 표보다 20% 넘게 줄면 표를 바꾸지 않고 실패한다(급감 가드 — 원천 감소를 확인한
  run 한 번만 run tag ``kor_travel_map.allow_snapshot_shrink=true``로 넘긴다).
- 장부 소진·인증 실패(403)·쿼터·급감·kill switch는 step 재시도 없이 실패한다
  (``allow_retries=False``).
- 장부 read-modify-write를 직렬로 돌리려고 다른 장부 사용 asset과 같은 ``GEO_HEAVY_POOL``이다.
- 공개 노출은 api 쪽 ``KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_PUBLIC_ENABLED``가 따로 끈다
  (표는 그대로).
"""

from typing import TYPE_CHECKING, Any, Final, cast

from kortravelcommon.dagster_runtime import SINGLE_PROCESS_EXECUTOR
from kortravelmap.core.snapshot_shrink import SnapshotShrinkRefused
from kortravelmap.providers.tourapi_photo_gallery import gallery_photos_from_rows
from kortravelmap.settings import KorTravelMapSettings

from dagster import (
    MAX_RUNTIME_SECONDS_TAG,
    AssetExecutionContext,
    AssetSelection,
    Failure,
    MaterializeResult,
    ScheduleDefinition,
    asset,
    define_asset_job,
)

from .assets import (
    GEO_HEAVY_POOL,
    require_tourapi_extra_service_enabled,
    tourapi_extra_service_daily_budget,
    tourapi_extra_service_failure,
    tourapi_extra_snapshot_guard,
    tourapi_list_call_guard,
)
from .provider_fetchers import fetch_tourapi_photo_gallery_rows
from .run_priority import run_priority_tags
from .schedule_defaults import default_schedule_status
from .schedule_overrides import cron_for_schedule
from .schedules import KST_TIMEZONE
from .upstream_requests import counting_upstream_requests

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient

__all__ = [
    "TOURAPI_PHOTO_GALLERY_ASSETS",
    "TOURAPI_PHOTO_GALLERY_JOBS",
    "TOURAPI_PHOTO_GALLERY_JOB_NAME",
    "TOURAPI_PHOTO_GALLERY_SCHEDULES",
    "run_tourapi_photo_gallery_images",
    "tourapi_photo_gallery_place_images",
]

TOURAPI_PHOTO_GALLERY_JOB_NAME: Final = "tourapi_photo_gallery_images_job"
_SCHEDULE_NAME: Final = "tourapi_photo_gallery_images_weekly_schedule"

_JOB_TAGS: Final[dict[str, str]] = {
    "kor_travel_map.job_scope": "place_enrichment",
    "kor_travel_map.job_kind": "tourapi_photo_gallery_images",
    "kor_travel_map.timezone": KST_TIMEZONE,
}


async def run_tourapi_photo_gallery_images(context: AssetExecutionContext) -> dict[str, Any]:
    """목록을 받아 매칭하고 표를 바꾼다 → run metadata."""
    settings = KorTravelMapSettings()
    require_tourapi_extra_service_enabled(settings, "photo_gallery")
    daily = tourapi_extra_service_daily_budget(settings, "photo_gallery")
    guard = tourapi_list_call_guard(context, "photo_gallery", daily=daily)
    if guard is None:
        context.log.warning(
            "관광사진: Dagster instance가 없는 실행이라 하루 장부가 없다 — run 페이지 상한으로만 "
            "묶는다(ADR-130 결정 1)."
        )
    try:
        with counting_upstream_requests() as upstream:
            rows = await fetch_tourapi_photo_gallery_rows(settings, before_call=guard)
    except Exception as exc:
        # 장부 소진·인증(403)·쿼터는 재시도 없이, 불완전 목록·일시 장애는 재시도를 남긴다.
        raise tourapi_extra_service_failure(
            "photo_gallery", exc, action="목록을 끝까지 받지 못했다 — 표를 바꾸지 않는다"
        ) from exc
    photos = gallery_photos_from_rows(rows)
    if not photos:
        raise Failure(
            description="관광사진 목록이 0건이다 — 표를 비우지 않도록 멈춘다.",
            allow_retries=False,
        )
    resources = cast(Any, context.resources)
    client = cast("AsyncKorTravelMapClient", resources.kor_travel_map_client)
    try:
        result = await client.refresh_place_gallery_images(
            photos, allow_shrink=tourapi_extra_snapshot_guard(context) is None
        )
    except SnapshotShrinkRefused as exc:
        raise tourapi_extra_service_failure(
            "photo_gallery", exc, action="매칭 결과가 지금 표보다 크게 줄었다 — 표를 바꾸지 않는다"
        ) from exc
    metadata: dict[str, Any] = {
        "rows": len(rows),
        "upstream_requests": upstream[0],
        "photos": result.photos,
        "matched_photos": result.matched_photos,
        "matched_features": result.matched_features,
        "deleted": result.deleted,
        "inserted": result.inserted,
        **{f"skipped_{reason}": count for reason, count in sorted(result.skipped.items())},
    }
    context.log.info(
        f"관광사진: 행 {len(rows)} · 사진 {result.photos} · 붙인 사진 {result.matched_photos} · "
        f"place {result.matched_features} · 표 교체 {result.deleted}→{result.inserted} · "
        f"건너뜀 {dict(sorted(result.skipped.items()))}"
    )
    return metadata


@asset(
    group_name="place_enrichment",
    required_resource_keys={"kor_travel_map_client"},
    pool=GEO_HEAVY_POOL,
    description=(
        "TourAPI 관광사진(공공누리 제1유형) 제목별 대표 사진을 공개 place에 제목·촬영장소로 매칭해 "
        "feature.place_gallery_images를 통째로 바꾼다(ADR-130). 모호하면 담지 않는다."
    ),
)
async def tourapi_photo_gallery_place_images(
    context: AssetExecutionContext,
) -> MaterializeResult[None]:
    return MaterializeResult(metadata=await run_tourapi_photo_gallery_images(context))


_JOB = define_asset_job(
    name=TOURAPI_PHOTO_GALLERY_JOB_NAME,
    # 재시도 대기 없는 asset 하나 — run 하나 = 프로세스 하나(kortravelcommon 0.1.0.dev5).
    executor_def=SINGLE_PROCESS_EXECUTOR,
    selection=AssetSelection.assets(tourapi_photo_gallery_place_images),
    tags={
        **_JOB_TAGS,
        # 목록 7호출 + 공개 place 이름 접기 키 계산 1회 — 30분이면 넉넉하다.
        MAX_RUNTIME_SECONDS_TAG: "1800",
        **run_priority_tags(TOURAPI_PHOTO_GALLERY_JOB_NAME),
    },
    description="TourAPI 관광사진 → 장소 이미지 보강(ADR-130). 주 1회.",
)

TOURAPI_PHOTO_GALLERY_ASSETS: Final = [tourapi_photo_gallery_place_images]
TOURAPI_PHOTO_GALLERY_JOBS: Final = [_JOB]
TOURAPI_PHOTO_GALLERY_SCHEDULES: Final = [
    ScheduleDefinition(
        name=_SCHEDULE_NAME,
        job=_JOB,
        cron_schedule=cron_for_schedule(_SCHEDULE_NAME, "15 6 * * 1"),
        execution_timezone=KST_TIMEZONE,
        # 다른 provider 적재처럼 배포만으로 돌지 않는다 — 운영자가 켠다.
        default_status=default_schedule_status(_SCHEDULE_NAME),
        tags=_JOB_TAGS,
        description="TourAPI 관광사진 장소 이미지 보강 주 1회(월 06:15 KST). 기본 STOPPED.",
    )
]
