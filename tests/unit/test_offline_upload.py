"""offline upload parser 단위 테스트."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest

import kortravelmap.geocoding as geocoding_mod
import kortravelmap.offline_upload as offline_upload_mod
from kortravelmap.core.ids import (
    make_feature_id,
    make_payload_hash,
    make_source_record_key,
)
from kortravelmap.dto import (
    Address,
    Coordinate,
    Feature,
    FeatureBundle,
    FeatureKind,
    PlaceDetail,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.geocoding import (
    GEO_LOAD_TRANSIENT_ATTEMPTS,
    AddressResolver,
    GeoCallStats,
    KorTravelGeoRestClient,
    kor_travel_geo_address_resolver,
)
from kortravelmap.infra.feature_repo import FeatureLoadResult
from kortravelmap.infra.jobs_repo import ImportJob
from kortravelmap.infra.offline_upload_repo import OfflineUpload
from kortravelmap.offline_upload import (
    parse_offline_feature_bundles,
    parse_offline_tabular_feature_bundles_async,
    preview_offline_tabular_upload,
    run_offline_upload_load_job,
    run_offline_upload_validation_job,
    validate_offline_tabular_upload,
    validate_offline_tabular_upload_async,
)

pytestmark = pytest.mark.unit

_KST = timezone(timedelta(hours=9))
_FETCHED_AT = datetime(2026, 6, 3, 14, 0, tzinfo=_KST)
_PROVIDER_DATASET_ID = 101
_OPERATION_KEY = "offline_upload_test_op"
_SYNC_SCOPE = "dataset_wide"


def test_parse_offline_feature_bundles_jsonl() -> None:
    bundle = _bundle("jsonl-001")
    payload = bundle.model_dump_json().encode("utf-8")

    parsed = parse_offline_feature_bundles(
        payload,
        detected_format="jsonl",
        detected_encoding="utf-8",
        original_filename="features.jsonl",
    )

    assert len(parsed) == 1
    assert parsed[0].feature.feature_id == bundle.feature.feature_id
    assert parsed[0].source_link.source_record_key == (bundle.source_record.source_record_key)


def test_parse_offline_feature_bundles_json_items() -> None:
    bundle = _bundle("json-001")
    payload = {"items": [bundle.model_dump(mode="json")]}

    parsed = parse_offline_feature_bundles(
        json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        original_filename="features.json",
    )

    assert parsed[0].feature.name == "오프라인 테스트 장소"


def test_parse_offline_feature_bundles_csv_with_column_mapping() -> None:
    body = (
        "name,lon,lat,address,source_id\n"
        "오프라인 CSV 장소,126.9780,37.5665,서울특별시 중구 세종대로,csv-001\n"
    ).encode()

    parsed = parse_offline_feature_bundles(
        body,
        detected_format="csv",
        original_filename="features.csv",
        provider="offline-test-provider",
        dataset_key="offline_csv",
        column_mapping={
            "name": "name",
            "lon": "lon",
            "lat": "lat",
            "address": "address",
            "source_id": "source_id",
        },
    )

    assert len(parsed) == 1
    assert parsed[0].feature.name == "오프라인 CSV 장소"
    assert parsed[0].feature.coord == Coordinate(lon=Decimal("126.9780"), lat=Decimal("37.5665"))
    assert parsed[0].source_record.source_entity_id == "csv-001"
    assert parsed[0].source_record.raw_data["address"] == "서울특별시 중구 세종대로"


def test_preview_offline_tabular_upload_returns_headers_and_sample_rows() -> None:
    body = b"name\tlon\tlat\nA\t126.9\t37.5\nB\t127.0\t37.6\n"

    preview = preview_offline_tabular_upload(
        body,
        detected_format="tsv",
        original_filename="features.tsv",
        sample_size=1,
    )

    assert preview.parsed_format == "tsv"
    assert preview.delimiter == "\t"
    assert preview.headers == ("name", "lon", "lat")
    assert preview.rows_total == 2
    assert preview.rows_sampled == 1
    assert preview.sample_rows[0]["name"] == "A"


def test_validate_offline_tabular_upload_reports_mapping_errors() -> None:
    body = b"name,lon,lat\nA,126.9,37.5\n"

    result = validate_offline_tabular_upload(
        _csv_upload(body),
        body,
        provider="offline-test-provider",
        dataset_key="offline_csv",
        column_mapping={"name": "name", "lon": "x", "lat": "lat"},
    )

    assert result.has_errors is True
    assert result.valid_rows == 0
    assert result.error_rows == 1
    assert {issue.code for issue in result.issues} == {
        "missing_required_column",
        "dto_validation_failed",
    }


@pytest.mark.asyncio
async def test_run_offline_upload_validation_job_persists_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = (
        "name,lon,lat,address,source_id,bjd_code\n"
        "오프라인 CSV 장소,126.9780,37.5665,서울특별시 중구 세종대로,csv-001,1114010300\n"
    ).encode()
    upload = _csv_upload(body)
    calls = _FakeOfflineUploadCalls(upload)
    _patch_offline_job_repos(monkeypatch, calls)

    result = await run_offline_upload_validation_job(
        object(),
        upload.upload_id,
        store=_MemoryStore({upload.storage_key: body}),
        column_mapping={
            "name": "name",
            "lon": "lon",
            "lat": "lat",
            "address": "address",
            "source_id": "source_id",
            "bjd_code": "bjd_code",
        },
        operator="pytest",
    )

    assert result.has_errors is False
    assert result.upload.status == "validated"
    assert result.job is not None
    assert result.job.status == "done"
    assert result.valid_rows == 1
    assert result.error_rows == 0
    assert calls.validation_state == "validated"
    assert calls.updated_payloads[-1]["valid_rows"] == 1
    assert calls.heartbeats == ["read_object", "validate_tabular_rows"]


@pytest.mark.asyncio
async def test_run_offline_upload_validation_job_records_failed_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b"name,lon,lat\nA,126.9,37.5\n"
    upload = _csv_upload(body)
    calls = _FakeOfflineUploadCalls(upload)
    _patch_offline_job_repos(monkeypatch, calls)

    result = await run_offline_upload_validation_job(
        object(),
        upload.upload_id,
        store=_MemoryStore({upload.storage_key: body}),
        column_mapping={"name": "name", "lon": "missing", "lat": "lat"},
    )

    assert result.has_errors is True
    assert result.upload.status == "validation_failed"
    assert result.job is not None
    assert result.job.status == "failed"
    assert result.error_rows == 1
    assert calls.validation_state == "validation_failed"
    assert calls.finished_jobs[-1].error_message == "offline upload validation failed: 1 rows"


@pytest.mark.asyncio
async def test_run_offline_upload_load_job_uses_validation_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = (
        "name,lon,lat,address,source_id,bjd_code\n"
        "오프라인 CSV 장소,126.9780,37.5665,서울특별시 중구 세종대로,csv-001,1114010300\n"
    ).encode()
    upload = _csv_upload(body, state="validated", validation_job_id="job-validation")
    calls = _FakeOfflineUploadCalls(upload)
    calls.validation_payload = {
        "column_mapping": {
            "name": "name",
            "lon": "lon",
            "lat": "lat",
            "address": "address",
            "source_id": "source_id",
            "bjd_code": "bjd_code",
        }
    }
    loaded_bundle_names: list[str] = []
    _patch_offline_job_repos(monkeypatch, calls)

    async def _load_bundles(_session: object, bundles: list[FeatureBundle]) -> FeatureLoadResult:
        loaded_bundle_names.extend(bundle.feature.name for bundle in bundles)
        return FeatureLoadResult(
            bundles_total=len(bundles),
            features_inserted=len(bundles),
            source_records_inserted=len(bundles),
            source_links_inserted=len(bundles),
        )

    monkeypatch.setattr(offline_upload_mod, "load_bundles", _load_bundles)

    result = await run_offline_upload_load_job(
        _NestedSession(),
        upload.upload_id,
        store=_MemoryStore({upload.storage_key: body}),
        dagster_run_id="run-1",
    )

    assert result.acquired is True
    assert result.upload.status == "loaded"
    assert result.job is not None
    assert result.job.status == "done"
    assert result.load == FeatureLoadResult(
        bundles_total=1,
        features_inserted=1,
        source_records_inserted=1,
        source_links_inserted=1,
    )
    assert loaded_bundle_names == ["오프라인 CSV 장소"]
    assert calls.load_state == "loaded"
    assert calls.heartbeats == [
        "read_object",
        "parse_feature_bundles",
        "load_feature_bundles",
    ]


@pytest.mark.asyncio
async def test_run_offline_upload_load_job_records_parser_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b"name,lon,lat\nA,126.9,37.5\n"
    upload = _csv_upload(body, state="validated", validation_job_id="job-validation")
    calls = _FakeOfflineUploadCalls(upload)
    calls.validation_payload = {"column_mapping": {"name": "name", "lon": "x", "lat": "lat"}}
    _patch_offline_job_repos(monkeypatch, calls)

    result = await run_offline_upload_load_job(
        _NestedSession(),
        upload.upload_id,
        store=_MemoryStore({upload.storage_key: body}),
    )

    assert result.acquired is True
    assert result.upload.status == "load_failed"
    assert result.job is not None
    assert result.job.status == "failed"
    assert result.error_message == "lon column 'x'이 header에 없음."
    assert calls.load_state == "load_failed"


@pytest.mark.asyncio
async def test_run_offline_upload_load_job_uses_preclaimed_loading_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = (
        "name,lon,lat,address,source_id,bjd_code\n"
        "오프라인 선전이 장소,126.9780,37.5665,서울특별시 중구 세종대로,csv-preclaim,1114010300\n"
    ).encode()
    upload = _csv_upload(
        body,
        state="loading",
        validation_job_id="job-validation",
        load_job_id="job-load-preclaimed",
    )
    calls = _FakeOfflineUploadCalls(upload)
    calls.jobs["job-load-preclaimed"] = ImportJob(
        job_id="job-load-preclaimed",
        kind="offline_upload_load",
        payload={"upload_id": upload.upload_id},
        status="running",
        progress=0,
        current_stage=None,
        source_checksum=upload.checksum_sha256,
        error_message=None,
    )
    calls.validation_payload = {
        "column_mapping": {
            "name": "name",
            "lon": "lon",
            "lat": "lat",
            "address": "address",
            "source_id": "source_id",
            "bjd_code": "bjd_code",
        }
    }
    _patch_offline_job_repos(monkeypatch, calls)

    async def _load_bundles(_session: object, bundles: list[FeatureBundle]) -> FeatureLoadResult:
        return FeatureLoadResult(
            bundles_total=len(bundles),
            features_inserted=len(bundles),
            source_records_inserted=len(bundles),
            source_links_inserted=len(bundles),
        )

    monkeypatch.setattr(offline_upload_mod, "load_bundles", _load_bundles)

    result = await run_offline_upload_load_job(
        _NestedSession(),
        upload.upload_id,
        store=_MemoryStore({upload.storage_key: body}),
        dagster_run_id="run-preclaimed",
    )

    assert result.acquired is True
    assert result.job is not None
    assert result.job.job_id == "job-load-preclaimed"
    assert calls.bound_run_ids == ["run-preclaimed"]
    assert result.job.dagster_run_id == "run-preclaimed"
    assert result.upload.status == "loaded"


@pytest.mark.asyncio
async def test_run_offline_upload_load_job_reports_lock_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b"name,lon,lat\nA,126.9,37.5\n"
    upload = _csv_upload(body, state="validated", validation_job_id="job-validation")
    calls = _FakeOfflineUploadCalls(upload)
    _patch_offline_job_repos(monkeypatch, calls, lock_acquired=False)

    result = await run_offline_upload_load_job(
        _NestedSession(),
        upload.upload_id,
        store=_MemoryStore({upload.storage_key: body}),
    )

    assert result.acquired is False
    assert result.error_message == "offline upload load advisory lock busy"
    assert calls.jobs == {}


def _bundle(source_id: str) -> FeatureBundle:
    raw_payload = {
        "source_id": source_id,
        "name": "오프라인 테스트 장소",
        "lon": "126.9780",
        "lat": "37.5665",
    }
    payload_hash = make_payload_hash(raw_payload)
    source_record_key = make_source_record_key(
        provider="offline-test-provider",
        dataset_key="offline_jsonl",
        source_entity_type="offline_feature_bundle",
        source_entity_id=source_id,
        raw_payload_hash=payload_hash,
    )
    feature_id = make_feature_id(
        bjd_code="1111010100",
        kind="place",
        category="02020101",
        source_type="offline_test",
        source_natural_key=source_id,
    )
    feature = Feature(
        feature_id=feature_id,
        kind=FeatureKind.PLACE,
        name="오프라인 테스트 장소",
        coord=Coordinate(lon=Decimal("126.9780"), lat=Decimal("37.5665")),
        category="02020101",
        marker_icon="marker",
        marker_color="P-01",
        detail=PlaceDetail(feature_id=feature_id, place_kind="offline_test"),
    )
    source_record = SourceRecord(
        provider="offline-test-provider",
        dataset_key="offline_jsonl",
        source_entity_type="offline_feature_bundle",
        source_entity_id=source_id,
        raw_payload_hash=payload_hash,
        raw_data=raw_payload,
        fetched_at=_FETCHED_AT,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,
        match_method="offline_upload",
        confidence=100,
    )
    return FeatureBundle(
        feature=feature,
        source_record=source_record,
        source_link=source_link,
    )


def _csv_upload(
    body: bytes,
    *,
    state: str = "uploaded",
    validation_job_id: str | None = None,
    load_job_id: str | None = None,
) -> OfflineUpload:
    checksum = hashlib.sha256(body).hexdigest()
    return OfflineUpload(
        upload_id="00000000-0000-0000-0000-000000000011",
        provider_dataset_id=_PROVIDER_DATASET_ID,
        sync_scope=_SYNC_SCOPE,
        operation_key=_OPERATION_KEY,
        original_filename="features.csv",
        storage_backend="rustfs",
        storage_key="offline/features.csv",
        byte_size=len(body),
        checksum_sha256=checksum,
        detected_format="csv",
        detected_encoding="utf-8",
        status=state,
        validation_job_id=validation_job_id,
        load_job_id=load_job_id,
        created_by="pytest",
        created_at=_FETCHED_AT,
        updated_at=_FETCHED_AT,
    )


class _MemoryStore:
    def __init__(self, objects: Mapping[str, bytes]) -> None:
        self._objects = dict(objects)

    async def read_bytes(self, storage_key: str) -> bytes:
        return self._objects[storage_key]


class _NestedSession:
    @asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[None]:
        yield


class _FakeOfflineUploadCalls:
    def __init__(self, upload: OfflineUpload) -> None:
        self.upload = upload
        self.jobs: dict[str, ImportJob] = {}
        self.validation_payload: dict[str, Any] | None = None
        self.updated_payloads: list[dict[str, Any]] = []
        self.bound_run_ids: list[str] = []
        self.finished_jobs: list[ImportJob] = []
        self.heartbeats: list[str] = []
        self.validation_state: str | None = None
        self.load_state: str | None = None

    def _replace_upload(self, **changes: object) -> OfflineUpload:
        if "state" in changes:
            changes["status"] = changes.pop("state")
        data = self.upload.__dict__ | changes
        self.upload = OfflineUpload(**data)
        return self.upload

    def _replace_job(self, job: ImportJob, **changes: object) -> ImportJob:
        data = job.__dict__ | changes
        updated = ImportJob(**data)
        self.jobs[job.job_id] = updated
        return updated


def _patch_offline_job_repos(
    monkeypatch: pytest.MonkeyPatch,
    calls: _FakeOfflineUploadCalls,
    *,
    lock_acquired: bool = True,
) -> None:
    async def _try_xact_advisory_lock(_session: object, _key: str) -> bool:
        return lock_acquired

    async def _get_offline_upload(_session: object, upload_id: str) -> OfflineUpload | None:
        return calls.upload if upload_id == calls.upload.upload_id else None

    async def _resolve_provider_dataset_display(
        _session: object,
        provider_dataset_id: int,
    ) -> tuple[str, str]:
        assert provider_dataset_id == _PROVIDER_DATASET_ID
        return "offline-test-provider", "offline_csv"

    async def _start_import_job(
        _session: object,
        *,
        kind: str,
        payload: Mapping[str, Any] | None = None,
        source_checksum: str | None = None,
        dagster_run_id: str | None = None,
        dataset_membership: object | None = None,
        trigger_kind: str | None = None,
    ) -> ImportJob:
        job_id = f"job-{len(calls.jobs) + 1}"
        job = ImportJob(
            job_id=job_id,
            kind=kind,
            payload=dict(payload or {}),
            status="running",
            progress=0,
            current_stage=None,
            source_checksum=source_checksum,
            error_message=None,
            dagster_run_id=dagster_run_id,
            trigger_kind=trigger_kind,  # type: ignore[arg-type]
        )
        calls.jobs[job_id] = job
        return job

    async def _heartbeat_import_job(
        _session: object,
        job_id: str,
        *,
        progress: int | None = None,
        current_stage: str | None = None,
    ) -> ImportJob:
        job = calls.jobs[job_id]
        calls.heartbeats.append(current_stage or "")
        return calls._replace_job(
            job,
            progress=progress if progress is not None else job.progress,
            current_stage=current_stage,
        )

    async def _finish_import_job(
        _session: object,
        job_id: str,
        *,
        status: str,
        error_message: str | None = None,
    ) -> ImportJob:
        job = calls._replace_job(
            calls.jobs[job_id],
            status=status,
            progress=100 if status == "done" else calls.jobs[job_id].progress,
            error_message=error_message,
        )
        calls.finished_jobs.append(job)
        return job

    async def _update_import_job_payload(
        _session: object,
        job_id: str,
        *,
        payload: Mapping[str, Any],
    ) -> ImportJob:
        calls.updated_payloads.append(dict(payload))
        return calls._replace_job(calls.jobs[job_id], payload=dict(payload))

    async def _bind_import_job_dagster_run(
        _session: object,
        job_id: str,
        *,
        dagster_run_id: str,
    ) -> ImportJob:
        calls.bound_run_ids.append(dagster_run_id)
        return calls._replace_job(
            calls.jobs[job_id], dagster_run_id=dagster_run_id
        )

    async def _get_import_job(_session: object, job_id: str) -> ImportJob | None:
        if job_id == calls.upload.validation_job_id and calls.validation_payload is not None:
            return ImportJob(
                job_id=job_id,
                kind="offline_upload_validate",
                payload=calls.validation_payload,
                status="done",
                progress=100,
                current_stage=None,
                source_checksum=calls.upload.checksum_sha256,
                error_message=None,
            )
        return calls.jobs.get(job_id)

    async def _mark_validating(
        _session: object,
        *,
        upload_id: str,
        validation_job_id: str,
    ) -> OfflineUpload:
        assert upload_id == calls.upload.upload_id
        return calls._replace_upload(state="validating", validation_job_id=validation_job_id)

    async def _finish_validation(
        _session: object,
        *,
        upload_id: str,
        status: str,
    ) -> OfflineUpload:
        assert upload_id == calls.upload.upload_id
        calls.validation_state = status
        return calls._replace_upload(state=status)

    async def _mark_loading(
        _session: object,
        *,
        upload_id: str,
        load_job_id: str,
    ) -> OfflineUpload:
        assert upload_id == calls.upload.upload_id
        return calls._replace_upload(state="loading", load_job_id=load_job_id)

    async def _finish_load(
        _session: object,
        *,
        upload_id: str,
        status: str,
    ) -> OfflineUpload:
        assert upload_id == calls.upload.upload_id
        calls.load_state = status
        return calls._replace_upload(state=status)

    monkeypatch.setattr(
        offline_upload_mod, "try_xact_advisory_lock", _try_xact_advisory_lock
    )
    monkeypatch.setattr(offline_upload_mod, "get_offline_upload", _get_offline_upload)
    monkeypatch.setattr(
        offline_upload_mod,
        "_resolve_provider_dataset_display",
        _resolve_provider_dataset_display,
    )
    monkeypatch.setattr(
        offline_upload_mod,
        "start_provider_dataset_import_job",
        _start_import_job,
    )
    monkeypatch.setattr(offline_upload_mod, "heartbeat_import_job", _heartbeat_import_job)
    monkeypatch.setattr(offline_upload_mod, "finish_import_job", _finish_import_job)
    monkeypatch.setattr(offline_upload_mod, "update_import_job_payload", _update_import_job_payload)
    monkeypatch.setattr(
        offline_upload_mod,
        "bind_import_job_dagster_run",
        _bind_import_job_dagster_run,
    )
    monkeypatch.setattr(offline_upload_mod, "get_import_job", _get_import_job)
    monkeypatch.setattr(offline_upload_mod, "mark_offline_upload_validating", _mark_validating)
    monkeypatch.setattr(offline_upload_mod, "finish_offline_upload_validation", _finish_validation)
    monkeypatch.setattr(offline_upload_mod, "mark_offline_upload_loading", _mark_loading)
    monkeypatch.setattr(offline_upload_mod, "finish_offline_upload_load", _finish_load)


# ─── geo가 주소로 답을 주지 못한 행 ──────────────────────────────────────────

# geo가 하나로 정하지 못한 지번(``삼성면``은 음성군에만 있다).
_GEO_AMBIGUOUS: dict[str, Any] = {
    "status": "OK",
    "ambiguous": True,
    "candidates": [
        {
            "confidence": 0.5,
            "match_kind": "parcel",
            "address": {
                "full": "충청북도 음성군 삼성면 용대리 6-1",
                "legal_dong_code": "4377034021",
            },
            "region": {"sig_cd": "43770", "bjd_cd": "4377034021"},
        }
    ],
}
# 읍·면이나 리가 빠진 지번. geo는 ``fallback="api"``여도 외부에 묻지 않고 이렇게 답한다.
_GEO_NOT_FOUND: dict[str, Any] = {"status": "NOT_FOUND", "ambiguous": False, "candidates": []}

# 번지 없이 리 이름만 적힌 주소. 전국의 같은 이름이 모두 0.98이고 모호하다는 표시가 없다.
_GEO_SAME_NAME: dict[str, Any] = {
    "status": "OK",
    "ambiguous": False,
    "candidates": [
        {
            "confidence": 0.98,
            "match_kind": "region",
            "address": {"full": full, "legal_dong_code": code},
            "region": {"sig_cd": code[:5], "bjd_cd": code},
        }
        for full, code in (
            ("충청북도 음성군 삼성면 용대리", "4377034021"),
            ("충청북도 충주시 앙성면 용대리", "4313031021"),
        )
    ],
}

_no_geo_answer = pytest.mark.parametrize(
    "geo_answer",
    [_GEO_AMBIGUOUS, _GEO_NOT_FOUND, _GEO_SAME_NAME],
    ids=["ambiguous", "not_found", "same_name"],
)
_GEO_MAPPING = {
    "name": "name",
    "lon": "lon",
    "lat": "lat",
    "address": "address",
    "source_id": "source_id",
}
_GEO_HEADER = "name,lon,lat,address,source_id\n"
_CHUNGJU = Coordinate(lon=Decimal("127.7437"), lat=Decimal("37.1056"))


@asynccontextmanager
async def _fake_geo(answer: dict[str, Any]) -> AsyncIterator[tuple[AddressResolver, list[Any]]]:
    """늘 같은 답을 주는 가짜 geo와 받은 요청. 실제 geo나 외부 제공자에는 나가지 않는다."""
    requests: list[Any] = []

    def _answer(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=answer)

    async with httpx.AsyncClient(
        base_url="http://kor-travel-geo.test", transport=httpx.MockTransport(_answer)
    ) as http:
        client = KorTravelGeoRestClient(http, require_auth=False)
        yield kor_travel_geo_address_resolver(client, fallback="api"), requests


async def _reverse_only_chungju(coord: Coordinate) -> Address | None:
    if coord != _CHUNGJU:
        return None
    return Address(bjd_code="4313031021", sigungu_code="43130", sido_code="43")


@_no_geo_answer
async def test_row_without_an_address_answer_takes_the_code_from_the_coordinate(
    geo_answer: dict[str, Any],
) -> None:
    async with _fake_geo(geo_answer) as (resolver, requests):
        [bundle] = await parse_offline_tabular_feature_bundles_async(
            (
                _GEO_HEADER + "충주 장소,127.7437,37.1056,충청북도 충주시 용대리 6-1,row-1\n"
            ).encode(),
            detected_format="csv",
            original_filename="features.csv",
            provider="offline-test-provider",
            dataset_key="offline_csv",
            column_mapping=_GEO_MAPPING,
            address_resolver=resolver,
            reverse_geocoder=_reverse_only_chungju,
        )

    # 주소 칸은 하나라 도로명으로 한 번만, 외부 조회를 허용해 물었다.
    assert [(request["road_address"], request["fallback"]) for request in requests] == [
        ("충청북도 충주시 용대리 6-1", "api")
    ]
    assert bundle.feature.address.bjd_code == "4313031021"
    assert bundle.feature.address.sigungu_code == "43130"
    # 원래 적힌 주소 글자는 그대로 남는다.
    assert bundle.feature.address.road == "충청북도 충주시 용대리 6-1"


@_no_geo_answer
async def test_validation_reports_rows_without_any_code_and_keeps_going(
    geo_answer: dict[str, Any],
) -> None:
    """코드를 못 구한 행과 좌표가 빈 행만 오류로 적고 나머지 행을 계속 본다."""
    body = (
        _GEO_HEADER
        + "좌표 답 없음,127.0,37.0,충청북도 충주시 용대리 6-1,row-1\n"
        + "좌표 없음,,,충청북도 충주시 용대리 6-1,row-2\n"
        + "충주 장소,127.7437,37.1056,충청북도 충주시 용대리 6-1,row-3\n"
    ).encode()
    async with _fake_geo(geo_answer) as (resolver, _requests):
        result = await validate_offline_tabular_upload_async(
            _csv_upload(body),
            body,
            provider="offline-test-provider",
            dataset_key="offline_csv",
            column_mapping=_GEO_MAPPING,
            address_resolver=resolver,
            reverse_geocoder=_reverse_only_chungju,
        )

    assert (result.valid_rows, result.error_rows) == (1, 2)
    assert [(issue.row_number, issue.message) for issue in result.issues] == [
        (2, "row 2: bjd_code가 없고 kor-travel-geo geocode 보강에 실패함"),
        (3, "row 3: required column 'lon' is empty"),
    ]


@_no_geo_answer
async def test_load_records_the_failure_instead_of_raising(
    monkeypatch: pytest.MonkeyPatch, geo_answer: dict[str, Any]
) -> None:
    """적재는 한 행이라도 코드를 못 구하면 아무것도 넣지 않고 실패로 기록한다."""
    body = (
        _GEO_HEADER
        + "충주 장소,127.7437,37.1056,충청북도 충주시 용대리 6-1,row-1\n"
        + "좌표 답 없음,127.0,37.0,충청북도 충주시 용대리 6-1,row-2\n"
    ).encode()
    upload = _csv_upload(body, state="validated", validation_job_id="job-validation")
    calls = _FakeOfflineUploadCalls(upload)
    calls.validation_payload = {"column_mapping": _GEO_MAPPING}
    _patch_offline_job_repos(monkeypatch, calls)

    async def _load_bundles(_session: object, _bundles: list[FeatureBundle]) -> FeatureLoadResult:
        raise AssertionError("코드를 못 구한 행이 있으면 적재하지 않는다")

    monkeypatch.setattr(offline_upload_mod, "load_bundles", _load_bundles)

    async with _fake_geo(geo_answer) as (resolver, _requests):
        result = await run_offline_upload_load_job(
            _NestedSession(),
            upload.upload_id,
            store=_MemoryStore({upload.storage_key: body}),
            address_resolver=resolver,
            reverse_geocoder=_reverse_only_chungju,
        )

    assert result.upload.status == "load_failed"
    assert result.job is not None
    assert result.job.status == "failed"
    assert result.error_message == "row 3: bjd_code가 없고 kor-travel-geo geocode 보강에 실패함"


@asynccontextmanager
async def _limited_geo(
    rejections: int, *, attempts: int, stats: GeoCallStats | None = None
) -> AsyncIterator[tuple[AddressResolver, list[int]]]:
    """처음 ``rejections``번은 429로 거절하고 그다음부터 충주시 답을 주는 가짜 geo."""
    statuses: list[int] = []

    def _answer(_request: httpx.Request) -> httpx.Response:
        if len(statuses) < rejections:
            statuses.append(429)
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"code": "E0200"})
        statuses.append(200)
        candidate = {
            "confidence": 1.0,
            "address": {"full": "충주시", "legal_dong_code": "4313031021"},
            "region": {"sig_cd": "43130", "bjd_cd": "4313031021"},
        }
        return httpx.Response(200, json={"status": "OK", "candidates": [candidate]})

    async with httpx.AsyncClient(
        base_url="http://kor-travel-geo.test", transport=httpx.MockTransport(_answer)
    ) as http:
        client = KorTravelGeoRestClient(
            http, require_auth=False, transient_attempts=attempts, stats=stats
        )
        yield kor_travel_geo_address_resolver(client, fallback="api"), statuses


@pytest.fixture
def _no_geo_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(geocoding_mod, "_GEO_TRANSIENT_BACKOFF_SECONDS", 0.0)


@pytest.mark.usefixtures("_no_geo_wait")
async def test_load_survives_a_rejected_geo_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """geo가 한 번 거절해도 업로드 전체가 실패하지 않는다."""
    body = (_GEO_HEADER + "충주 장소,127.0,37.0,충북 충주시 용대1길 1,row-1\n").encode()
    upload = _csv_upload(body, state="validated", validation_job_id="job-validation")
    calls = _FakeOfflineUploadCalls(upload)
    calls.validation_payload = {"column_mapping": _GEO_MAPPING}
    _patch_offline_job_repos(monkeypatch, calls)
    codes: list[str | None] = []

    async def _load_bundles(_session: object, bundles: list[FeatureBundle]) -> FeatureLoadResult:
        codes.extend(bundle.feature.address.bjd_code for bundle in bundles)
        return FeatureLoadResult(bundles_total=len(bundles), features_inserted=len(bundles))

    monkeypatch.setattr(offline_upload_mod, "load_bundles", _load_bundles)
    async with _limited_geo(1, attempts=GEO_LOAD_TRANSIENT_ATTEMPTS) as (resolver, statuses):
        result = await run_offline_upload_load_job(
            _NestedSession(),
            upload.upload_id,
            store=_MemoryStore({upload.storage_key: body}),
            address_resolver=resolver,
            reverse_geocoder=_reverse_only_chungju,
        )

    assert statuses == [429, 200]
    assert result.error_message is None
    assert result.upload.status == "loaded"
    assert codes == ["4313031021"]


@pytest.mark.usefixtures("_no_geo_wait")
async def test_validation_stops_when_geo_keeps_rejecting(monkeypatch: pytest.MonkeyPatch) -> None:
    """geo가 답하지 못하는 것은 행의 잘못이 아니다. 남은 행을 묻지 않고 멈춘다."""
    body = (
        _GEO_HEADER
        + "".join(f"장소 {n},127.0,37.0,충북 충주시 용대1길 {n},row-{n}\n" for n in range(1, 6))
    ).encode()
    upload = _csv_upload(body)
    calls = _FakeOfflineUploadCalls(upload)
    _patch_offline_job_repos(monkeypatch, calls)

    async with _limited_geo(100, attempts=2) as (resolver, statuses):
        result = await run_offline_upload_validation_job(
            _NestedSession(),
            upload.upload_id,
            store=_MemoryStore({upload.storage_key: body}),
            column_mapping=_GEO_MAPPING,
            address_resolver=resolver,
            reverse_geocoder=_reverse_only_chungju,
        )

    assert statuses == [429, 429]
    assert result.upload.status == "validation_failed"
    assert [issue.code for issue in result.issues] == ["validation_job_failed"]
    assert "2번째 줄" in result.issues[0].message
    assert "429" in result.issues[0].message


async def test_a_row_geo_cannot_process_is_that_rows_error() -> None:
    """geo가 한 주소에만 HTTP 500을 주면 나머지 행은 계속 검증한다."""
    body = (
        _GEO_HEADER
        + "".join(
            f"장소 {n},127.7437,37.1056,충북 충주시 용대1길 {n},row-{n}\n" for n in range(1, 4)
        )
    ).encode()

    def _answer(request: httpx.Request) -> httpx.Response:
        if "용대1길 2" in json.dumps(json.loads(request.content), ensure_ascii=False):
            return httpx.Response(500, json={"code": "E0500"})
        return httpx.Response(200, json={"status": "NOT_FOUND", "candidates": []})

    async with httpx.AsyncClient(
        base_url="http://kor-travel-geo.test", transport=httpx.MockTransport(_answer)
    ) as http:
        client = KorTravelGeoRestClient(http, require_auth=False, transient_attempts=2)
        result = await validate_offline_tabular_upload_async(
            _csv_upload(body),
            body,
            provider="p",
            dataset_key="d",
            column_mapping=_GEO_MAPPING,
            address_resolver=kor_travel_geo_address_resolver(client, fallback="api"),
            reverse_geocoder=_reverse_only_chungju,
        )

    assert (result.valid_rows, result.error_rows) == (2, 1)
    assert [issue.row_number for issue in result.issues] == [3]
    assert "500" in result.issues[0].message


async def test_validation_result_carries_the_discard_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = (_GEO_HEADER + "충주 장소,127.7437,37.1056,용대리,row-1\n").encode()
    upload = _csv_upload(body)
    calls = _FakeOfflineUploadCalls(upload)
    _patch_offline_job_repos(monkeypatch, calls)
    stats = GeoCallStats()

    async with httpx.AsyncClient(
        base_url="http://kor-travel-geo.test",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=_GEO_SAME_NAME)),
    ) as http:
        client = KorTravelGeoRestClient(http, require_auth=False, stats=stats)
        result = await run_offline_upload_validation_job(
            _NestedSession(),
            upload.upload_id,
            store=_MemoryStore({upload.storage_key: body}),
            column_mapping=_GEO_MAPPING,
            address_resolver=kor_travel_geo_address_resolver(client, fallback="api"),
            reverse_geocoder=_reverse_only_chungju,
            geo_stats=stats,
        )

    assert result.valid_rows == 1
    expected = {"ambiguous": 1, "low_confidence": 0, "not_found": 0}
    assert result.geo_discarded == expected
    assert result.as_payload()["geo_discarded"] == expected
