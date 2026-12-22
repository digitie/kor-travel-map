"""offline upload load Dagster job unit test."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from kortravelmap.client import IntegrityFindingSyncResult
from kortravelmap.dto import Address
from kortravelmap.infra import outbound_http
from kortravelmap.infra.feature_repo import FeatureLoadResult
from kortravelmap.infra.jobs_repo import ImportJob
from kortravelmap.infra.offline_upload_repo import OfflineUpload
from kortravelmap.offline_upload import OfflineUploadLoadResult

from kortravelmap import geocoding
from kortravelmap.dagster import offline_uploads
from kortravelmap.dagster.offline_uploads import offline_upload_load_job

pytestmark = pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)

_KST = timezone(timedelta(hours=9))
_NOW = datetime(2026, 6, 3, 14, 0, tzinfo=_KST)


class _Store:
    pass


class _Client:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run_offline_upload_load_job(
        self,
        upload_id: str,
        *,
        store: object,
        dagster_run_id: str | None = None,
        address_resolver: object | None = None,
        reverse_geocoder: object | None = None,
    ) -> OfflineUploadLoadResult:
        self.calls.append(
            {
                "upload_id": upload_id,
                "store": store,
                "dagster_run_id": dagster_run_id,
                "address_resolver": address_resolver,
                "reverse_geocoder": reverse_geocoder,
            }
        )
        return OfflineUploadLoadResult(
            acquired=True,
            upload=_upload(upload_id),
            job=_job(),
            load=FeatureLoadResult(
                bundles_total=2,
                features_inserted=2,
                source_records_inserted=2,
                source_links_inserted=2,
            ),
            bytes_read=123,
            checksum_sha256="a" * 64,
            parsed_format="jsonl",
        )

    async def record_address_validation_findings(
        self, findings: object, **kwargs: object
    ) -> IntegrityFindingSyncResult:
        """T-VN-H30A: durable finding 기록 (테스트 double은 보관만 한다)."""
        self.recorded_findings = list(findings)  # type: ignore[arg-type]
        count = len(self.recorded_findings)
        return IntegrityFindingSyncResult(count, count, count)


class _LockBusyClient(_Client):
    async def run_offline_upload_load_job(
        self,
        upload_id: str,
        *,
        store: object,
        dagster_run_id: str | None = None,
        address_resolver: object | None = None,
        reverse_geocoder: object | None = None,
    ) -> OfflineUploadLoadResult:
        self.calls.append(
            {
                "upload_id": upload_id,
                "store": store,
                "dagster_run_id": dagster_run_id,
                "address_resolver": address_resolver,
                "reverse_geocoder": reverse_geocoder,
            }
        )
        return OfflineUploadLoadResult(
            acquired=False,
            upload=_upload(upload_id),
            error_message="offline upload load advisory lock busy",
        )


def test_offline_upload_load_job_executes_client() -> None:
    client = _Client()
    store = _Store()

    result = offline_upload_load_job.execute_in_process(
        run_config={
            "ops": {
                "load_offline_upload": {
                    "config": {"upload_id": "00000000-0000-0000-0000-000000000001"}
                }
            }
        },
        resources={"kor_travel_map_client": client, "offline_upload_store": store},
    )

    assert result.success
    assert client.calls[0]["upload_id"] == "00000000-0000-0000-0000-000000000001"
    assert client.calls[0]["store"] is store
    assert client.calls[0]["dagster_run_id"]

    output = result.output_for_node("load_offline_upload")
    assert output["job_status"] == "done"
    assert output["bundles_total"] == 2
    assert output["features_inserted"] == 2


class _AskingClient(_Client):
    """적재 중에 주소 하나를 묻는 client."""

    async def run_offline_upload_load_job(
        self, upload_id: str, **kwargs: Any
    ) -> OfflineUploadLoadResult:
        assert await kwargs["address_resolver"](Address(road="세종대로 110")) is None
        return await super().run_offline_upload_load_job(upload_id, **kwargs)


@pytest.mark.parametrize("budget_left", [True, False])
def test_offline_upload_load_job_asks_geo_again_and_reports_discards(
    monkeypatch: pytest.MonkeyPatch, budget_left: bool
) -> None:
    """geo의 거절 한 번이 적재를 끝내지 않고, 정하지 못한 주소 수가 결과에 남는다.

    재시도에 쓸 시간을 다 썼으면 다시 묻지 않고 실패한다.
    """
    statuses: list[int] = []

    def _geo(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/geocode"):
            return httpx.Response(404, json={})
        statuses.append(200 if statuses else 429)
        return httpx.Response(statuses[-1], json={"status": "NOT_FOUND", "candidates": []})

    def _http(*, target: str, **kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(_geo), **kwargs)

    monkeypatch.setattr(outbound_http, "outbound_async_client", _http)
    monkeypatch.setattr(geocoding, "_GEO_TRANSIENT_BACKOFF_SECONDS", 0.0)
    monkeypatch.setenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL", "http://kor-travel-geo.test")
    monkeypatch.setenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY", "test-key")

    if not budget_left:
        monkeypatch.setattr(offline_uploads, "GEO_UPLOAD_RETRY_BUDGET_SECONDS", 0.0)

    result = offline_upload_load_job.execute_in_process(
        run_config={
            "ops": {
                "load_offline_upload": {
                    "config": {"upload_id": "00000000-0000-0000-0000-000000000001"}
                }
            }
        },
        resources={"kor_travel_map_client": _AskingClient(), "offline_upload_store": _Store()},
        raise_on_error=budget_left,
    )

    if not budget_left:
        assert not result.success
        assert statuses == [429]
        return

    assert statuses == [429, 200]
    output = result.output_for_node("load_offline_upload")
    assert output["geo_retries_total"] == 1
    assert output["geo_discarded_not_found"] == 1
    assert output["geo_discarded_ambiguous"] == 0


def test_offline_upload_load_job_fails_on_lock_busy_skip() -> None:
    client = _LockBusyClient()
    store = _Store()

    result = offline_upload_load_job.execute_in_process(
        run_config={
            "ops": {
                "load_offline_upload": {
                    "config": {"upload_id": "00000000-0000-0000-0000-000000000001"}
                }
            }
        },
        resources={"kor_travel_map_client": client, "offline_upload_store": store},
        raise_on_error=False,
    )

    assert result.success is False
    assert client.calls


def _upload(upload_id: str) -> OfflineUpload:
    return OfflineUpload(
        upload_id=upload_id,
        provider_dataset_id=1,
        sync_scope="dataset_wide",
        operation_key="feature_place_standard_museums_job",
        original_filename="features.jsonl",
        storage_backend="rustfs",
        storage_key=f"offline/{upload_id}/features.jsonl",
        byte_size=123,
        checksum_sha256="a" * 64,
        detected_format="jsonl",
        detected_encoding="utf-8",
        status="loaded",
        validation_job_id=None,
        load_job_id="10000000-0000-0000-0000-000000000001",
        created_by="pytest",
        created_at=_NOW,
        updated_at=_NOW,
    )


def _job() -> ImportJob:
    return ImportJob(
        job_id="10000000-0000-0000-0000-000000000001",
        kind="offline_upload_load",
        payload={},
        status="done",
        progress=100,
        current_stage=None,
        source_checksum="a" * 64,
        error_message=None,
    )
