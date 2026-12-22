"""offline upload load Dagster job."""

from typing import TYPE_CHECKING, Any, Final, cast

from kortravelcommon.dagster_runtime import single_process_job
from kortravelmap.geocoding import (
    GEO_LOAD_TRANSIENT_ATTEMPTS,
    GEO_UPLOAD_RETRY_BUDGET_SECONDS,
    GeoCallStats,
    KorTravelGeoRestClient,
    fetch_current_dataset,
    geo_http_timeout,
    kor_travel_geo_address_resolver,
    kor_travel_geo_reverse_geocoder,
)
from kortravelmap.settings import KorTravelMapSettings

from dagster import MAX_RUNTIME_SECONDS_TAG, Failure, OpExecutionContext, op

from .run_priority import run_priority_tags

if TYPE_CHECKING:
    from kortravelmap.client import AsyncKorTravelMapClient
    from kortravelmap.offline_upload import OfflineUploadObjectStore

__all__ = [
    "OFFLINE_UPLOAD_JOBS",
    "OFFLINE_UPLOAD_LOAD_JOB_TAGS",
    "load_offline_upload_op",
    "offline_upload_load_job",
]

OFFLINE_UPLOAD_LOAD_JOB_TAGS: Final[dict[str, str]] = {
    "kor_travel_map.job_scope": "maintenance",
    "kor_travel_map.job_kind": "offline_upload_load",
    **run_priority_tags("offline_upload_load"),
}
"""offline upload load Dagster job 공통 tag."""


@op(
    name="load_offline_upload",
    required_resource_keys={"kor_travel_map_client", "offline_upload_store"},
    config_schema={"upload_id": str},
)
async def load_offline_upload_op(context: OpExecutionContext) -> dict[str, object]:
    """업로드 원본 파일을 FeatureBundle로 파싱해 적재한다."""
    upload_id = str(context.op_config["upload_id"])
    client = cast("AsyncKorTravelMapClient", _resource_object(context, "kor_travel_map_client"))
    store = cast(
        "OfflineUploadObjectStore",
        _resource_object(context, "offline_upload_store"),
    )

    settings = KorTravelMapSettings()
    stats = GeoCallStats()
    if settings.kor_travel_geo_base_url:
        from kortravelmap.geocoding import GEO_CALL_TARGET
        from kortravelmap.infra.outbound_http import outbound_async_client

        async with outbound_async_client(
            target=GEO_CALL_TARGET,
            base_url=settings.kor_travel_geo_base_url.get_secret_value(),
            timeout=geo_http_timeout(settings),
        ) as http:
            kraddr = KorTravelGeoRestClient(
                http,
                api_key=settings.kor_travel_geo_api_key,
                stats=stats,
                # 한 행만 실패해도 업로드 전체가 실패하므로 잠깐의 거절은 다시 묻는다.
                transient_attempts=GEO_LOAD_TRANSIENT_ATTEMPTS,
                retry_budget_seconds=GEO_UPLOAD_RETRY_BUDGET_SECONDS,
            )
            # run-scoped 현재 토큰(ADR-109 결정 2) — asset·큐 runner와 같은 팩토리. 적재 경로의
            # stale 분기·스탬프에 쓰는 것은 T-GR-03이다; 여기서는 어느 geo 데이터셋으로 적재했는지
            # 남긴다.
            current_dataset = await fetch_current_dataset(kraddr, logger=context.log)
            result = await client.run_offline_upload_load_job(
                upload_id,
                store=store,
                dagster_run_id=context.run_id,
                address_resolver=kor_travel_geo_address_resolver(kraddr, fallback="api"),
                reverse_geocoder=kor_travel_geo_reverse_geocoder(kraddr),
            )
    else:
        current_dataset = None
        result = await client.run_offline_upload_load_job(
            upload_id,
            store=store,
            dagster_run_id=context.run_id,
        )
    metadata = result.as_metadata()
    if stats.total_calls:
        # 실패하면 output metadata가 남지 않으므로 로그에도 적는다.
        context.log.info(stats.summary())
        metadata.update(stats.as_metadata())
    metadata["geo_data_token"] = (
        current_dataset.data_token
        if current_dataset is not None and current_dataset.data_token is not None
        else "none"
    )
    context.add_output_metadata(metadata)
    if not result.acquired:
        raise Failure(description=result.error_message or "offline upload load lock busy")
    if result.error_message:
        raise Failure(description=result.error_message)
    return metadata


@single_process_job(
    name="offline_upload_load",
    # 운영자 수동 실행(14일 실행 0, 실측 없음). 업로드는 100 MB까지이고 행마다 geo를 부르므로 전역
    # 상한과 같은 6시간을 명시한다.
    tags={**OFFLINE_UPLOAD_LOAD_JOB_TAGS, MAX_RUNTIME_SECONDS_TAG: "21600"},
    description="ops.offline_uploads 원본 파일을 읽어 FeatureBundle로 적재한다.",
)
def offline_upload_load_job() -> None:
    """운영자가 Dagster UI/API에서 upload_id를 지정해 실행하는 load job."""
    load_offline_upload_op()


OFFLINE_UPLOAD_JOBS: Final = [offline_upload_load_job]


def _resource_object(context: OpExecutionContext, name: str) -> object:
    resources = cast(Any, context.resources)
    if not hasattr(resources, name):
        raise AttributeError(f"Dagster resource 없음: {name}")
    return getattr(resources, name)
