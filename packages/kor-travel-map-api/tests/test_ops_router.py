"""``/v1/ops/*`` 라우터 단위 테스트."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from kortravelmap.infra.ops_repo import (
    OpsConsistencyReport,
    OpsConsistencyReportPage,
    OpsIntegrityIssue,
    OpsIntegrityIssueCounts,
    OpsIntegrityIssuePage,
)
from kortravelmap.infra.status_repo import StatusCounts
from sqlalchemy.exc import SQLAlchemyError

from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.settings import ApiSettings


def _canonical(feature_id: str) -> str:
    """재키 뒤 정본 키 — 경계가 해석해 내려보내는 값이다.

    결정적 mock 규약이지 저장 계약(0083 비파생 v7)이 아니다.
    """
    from kortravelmap.core.ids import feature_uuid_from_legacy

    return str(feature_uuid_from_legacy(feature_id))

class _FakeBegin:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeSession:
    def __init__(self) -> None:
        self.rollback_calls = 0

    def begin(self) -> _FakeBegin:
        return _FakeBegin()

    async def rollback(self) -> None:
        self.rollback_calls += 1


@pytest.fixture
def session() -> _FakeSession:
    return _FakeSession()


@pytest.fixture
def client(session: _FakeSession) -> TestClient:
    app = create_app(ApiSettings())

    async def _fake_session() -> AsyncIterator[_FakeSession]:
        yield session

    app.dependency_overrides[get_session] = _fake_session
    app.dependency_overrides[get_read_snapshot_session] = _fake_session
    return TestClient(app)


def _report() -> OpsConsistencyReport:
    now = datetime(2026, 6, 3, tzinfo=UTC)
    return OpsConsistencyReport(
        report_id="22222222-2222-2222-2222-222222222222",
        batch_id="33333333-3333-3333-3333-333333333333",
        started_at=now,
        finished_at=now,
        severity_max="WARN",
        cases=[],
        summary={"total_violations": 3, "by_code": {"F4": 3}},
    )


def _issue() -> OpsIntegrityIssue:
    return OpsIntegrityIssue(
        issue_id="44444444-4444-4444-4444-444444444444",
        provider_dataset_id=42,
        provider="python-mois-api",
        dataset_key="mois_license_features_bulk",
        source_record_key="src-1",
        feature_id="feature-1",
        violation_type="missing_coordinate",
        severity="error",
        message="좌표 없음",
        payload={"source": "unit"},
        status="open",
        detected_at=datetime(2026, 6, 3, tzinfo=UTC),
        last_seen_at=datetime(2026, 6, 4, tzinfo=UTC),
        resolved_at=None,
    )


@pytest.mark.unit
def test_remaining_ops_routes_mounted_in_openapi(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert {
        "/v1/ops/metrics",
        "/v1/ops/health-deep",
        "/v1/ops/consistency/reports",
        "/v1/ops/consistency/issues",
    } <= set(spec["paths"])
    assert "OpsMetricsResponse" in spec["components"]["schemas"]

@pytest.mark.unit
def test_ops_metrics_maps_counts(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import ops as module

    async def _counts(_session: Any) -> StatusCounts:
        return StatusCounts(
            features_total=10,
            features_active=9,
            features_inactive=1,
            features_by_kind={"place": 8, "event": 2},
            source_records_by_provider={"python-mois-api": 10},
            import_jobs_by_status={"running": 1},
            dedup_queue_by_status={"merged": 1, "rejected": 1, "pending": 2},
        )

    async def _issue_counts(_session: Any) -> OpsIntegrityIssueCounts:
        return OpsIntegrityIssueCounts(
            open_total=3,
            by_status={"open": 3},
            by_severity={"error": 2, "warning": 1},
            by_type={"missing_coordinate": 2, "missing_address": 1},
        )

    async def _latest(_session: Any) -> OpsConsistencyReport:
        return _report()

    monkeypatch.setattr(module, "gather_status_counts", _counts)
    monkeypatch.setattr(module, "get_ops_integrity_issue_counts", _issue_counts)
    monkeypatch.setattr(module, "get_latest_consistency_report", _latest)
    response = client.get("/v1/ops/metrics")

    assert response.status_code == 200
    body = response.json()
    assert "duration_ms" in body["meta"]
    data = body["data"]
    assert data["features_total"] == 10
    assert data["import_jobs_by_status"] == {"running": 1}
    assert data["dedup_fp_stats"]["confirmed"] == 1
    assert data["dedup_fp_stats"]["rejected"] == 1
    assert data["data_integrity_issues"]["open_total"] == 3
    assert data["latest_consistency_report"]["severity_max"] == "WARN"


@pytest.mark.unit
def test_consistency_and_issue_lists_pass_filters(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import ops as module

    async def _reports(_session: Any, **kwargs: Any) -> OpsConsistencyReportPage:
        assert kwargs == {
            "severity_max": "WARN",
            "limit": 5,
            "cursor": None,
            "sort": "severity_max",
            "order": "asc",
        }
        return OpsConsistencyReportPage(items=(_report(),), next_cursor=None)

    async def _issues(_session: Any, **kwargs: Any) -> OpsIntegrityIssuePage:
        assert kwargs == {
            "status": "open",
            "severity": "error",
            "violation_type": "missing_coordinate",
            "provider_dataset_id": 42,
            "provider": "python-mois-api",
            "dataset_key": "mois_license_features_bulk",
            # 이 표면은 uuid 축이다 — 경계가 참조를 정본 키로 풀어 내려보낸다.
            "feature_id": _canonical("feature-1"),
            "limit": 5,
            "cursor": None,
            "sort": "severity",
            "order": None,
        }
        return OpsIntegrityIssuePage(items=(_issue(),), next_cursor=None)

    monkeypatch.setattr(module, "list_ops_consistency_reports", _reports)
    monkeypatch.setattr(module, "list_ops_integrity_issues", _issues)
    reports = client.get(
        "/v1/ops/consistency/reports?severity_max=WARN&page_size=5&sort=severity_max&order=asc"
    )
    issues = client.get(
        "/v1/ops/consistency/issues?status=open&severity=error&"
        "violation_type=missing_coordinate&provider_dataset_id=42&"
        "feature_id=feature-1&page_size=5&sort=severity&"
        "provider=python-mois-api&dataset_key=mois_license_features_bulk"
    )

    assert reports.status_code == 200
    assert reports.json()["data"]["items"][0]["summary"]["by_code"] == {"F4": 3}
    assert reports.json()["meta"]["page"]["page_size"] == 5
    assert issues.status_code == 200
    assert issues.json()["data"]["items"][0]["issue_id"] == _issue().issue_id
    assert issues.json()["data"]["items"][0]["message"] == "좌표 없음"
    assert issues.json()["data"]["items"][0]["last_seen_at"] == "2026-06-04T00:00:00Z"
    assert issues.json()["meta"]["page"]["page_size"] == 5
    for path in ("consistency/reports", "consistency/issues", "dedup-reviews"):
        assert client.get(f"/v1/ops/{path}?sort=payload").status_code == 422


@pytest.mark.unit
def test_health_deep_hides_database_errors(
    client: TestClient, session: _FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    execute = AsyncMock(side_effect=SQLAlchemyError("private-marker"))
    monkeypatch.setattr(session, "execute", execute, raising=False)
    response = client.get("/v1/ops/health-deep")
    assert response.status_code == 503
    assert "private-marker" not in response.text
    checks = response.json()["data"]["checks"]
    assert [item["status"] for item in checks] == ["error", "error", "ok"]
    assert checks[2]["detail"].startswith("미점검")


@pytest.mark.unit
def test_health_deep_ok(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import ops as module
    from kortravelmap.api.routers.ops import OpsHealthCheck

    async def _database(_session: Any) -> OpsHealthCheck:
        return OpsHealthCheck(component="database", status="ok")

    async def _postgis(_session: Any) -> OpsHealthCheck:
        return OpsHealthCheck(component="postgis", status="ok", detail="3.5")

    async def _prewarm(_session: Any) -> OpsHealthCheck:
        return OpsHealthCheck(
            component="prewarm",
            status="ok",
            detail="extension=present, autoprewarm=off",
        )

    monkeypatch.setattr(module, "_check_database", _database)
    monkeypatch.setattr(module, "_check_postgis", _postgis)
    monkeypatch.setattr(module, "_check_prewarm", _prewarm)
    response = client.get("/v1/ops/health-deep")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"data", "meta"}
    assert body["data"]["status"] == "ok"
    assert {check["component"]: check["status"] for check in body["data"]["checks"]} == {
        "database": "ok",
        "postgis": "ok",
        "prewarm": "ok",
    }
    assert "duration_ms" in body["meta"]


@pytest.mark.unit
def test_health_deep_status_follows_required_checks(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import ops as module
    from kortravelmap.api.routers.ops import OpsHealthCheck

    async def _database(_session: Any) -> OpsHealthCheck:
        return OpsHealthCheck(component="database", status="error", detail="down")

    async def _postgis(_session: Any) -> OpsHealthCheck:
        return OpsHealthCheck(component="postgis", status="ok", detail="3.5")

    async def _prewarm(_session: Any) -> OpsHealthCheck:
        return OpsHealthCheck(component="prewarm", status="ok")

    monkeypatch.setattr(module, "_check_database", _database)
    monkeypatch.setattr(module, "_check_postgis", _postgis)
    monkeypatch.setattr(module, "_check_prewarm", _prewarm)
    response = client.get("/v1/ops/health-deep")

    assert response.status_code == 503
    assert response.json()["data"]["status"] == "degraded"
