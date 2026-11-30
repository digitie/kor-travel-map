"""``/v1/admin/features/dedup-reviews`` 라우터 단위 테스트."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from kortravelmap.infra.admin_feature_repo import (
    DedupFeatureSummary,
    DedupReviewDetail,
    DedupReviewPage,
    DedupReviewRow,
    ReviewFeatureDetail,
    ReviewSourceDetail,
)
from kortravelmap.infra.merge_repo import (
    MergeConflictError,
    MergeError,
    MergeNotFoundError,
    MergeOutcome,
)

from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.settings import ApiSettings


def _canonical(feature_id: str) -> str:
    """재키 뒤 정본 키 — 경계가 해석해 내려보내는 값이다.

    결정적 mock 규약이지 저장 계약(0083 비파생 v7)이 아니다.
    """
    from kortravelmap.core.ids import feature_uuid_from_legacy

    return str(feature_uuid_from_legacy(feature_id))


class _Tx:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakeSession:
    def __init__(self) -> None:
        self.begin_count = 0

    def begin(self) -> _Tx:
        self.begin_count += 1
        return _Tx()


@pytest.fixture
def session() -> _FakeSession:
    return _FakeSession()


@pytest.fixture
def client(
    session: _FakeSession,
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    from kortravelmap.api import domain_command_service

    app = create_app(
        ApiSettings(
            admin_proxy_secret=None,
            public_api_key_required=False,
            service_token=None,
            vworld_api_key=None,
        )
    )

    async def _fake_session() -> AsyncIterator[_FakeSession]:
        yield session

    app.dependency_overrides[get_session] = _fake_session

    app.dependency_overrides[get_read_snapshot_session] = _fake_session
    monkeypatch.setattr(
        domain_command_service,
        "begin_domain_command",
        AsyncMock(
            return_value=domain_command_service.DomainCommandHandle(
                command_id=1,
                actor="local-dev",
                operation="admin.dedup-review.decide",
                idempotency_key="95000000-0000-4000-8000-000000000001",
                request_fingerprint="a" * 64,
            )
        ),
    )
    monkeypatch.setattr(
        domain_command_service,
        "complete_domain_command",
        AsyncMock(),
    )
    return TestClient(
        app,
        headers={"Idempotency-Key": "95000000-0000-4000-8000-000000000001"},
    )


def _expected_uuid(feature_id: str) -> str:
    """결정적 mock uuid — 테스트 편의 규약이지 저장 계약(0083 비파생 v7)이 아니다."""
    from kortravelmap.core.ids import feature_uuid_from_legacy

    return str(feature_uuid_from_legacy(feature_id))


def _review_row() -> DedupReviewRow:
    now = datetime(2026, 6, 3, tzinfo=UTC)
    feature_a = DedupFeatureSummary(
        feature_id="feature-a",
        name="장소 A",
        kind="place",
        category="01070300",
        lon=126.9,
        lat=37.5,
        provider="python-mois-api",
        dataset_key="mois_license_features_bulk",
        feature_uuid=_expected_uuid("feature-a"),
    )
    feature_b = DedupFeatureSummary(
        feature_id="feature-b",
        name="장소 B",
        kind="place",
        category="01070300",
        lon=126.9001,
        lat=37.5001,
        provider="python-datagokr-api",
        dataset_key="cultural_festivals",
        feature_uuid=_expected_uuid("feature-b"),
    )
    return DedupReviewRow(
        review_id="review-1",
        status="pending",
        total_score=90.0,
        name_score=95.0,
        spatial_score=85.0,
        category_score=100.0,
        feature_a=feature_a,
        feature_b=feature_b,
        distance_m=12.5,
        decision_reason="manual_review",
        reviewed_by=None,
        reviewed_at=None,
        created_at=now,
        scored_at=datetime(2026, 11, 30, 18, 5, tzinfo=UTC),
        eligibility="below_threshold",
    )


def _source_detail() -> ReviewSourceDetail:
    now = datetime(2026, 6, 3, tzinfo=UTC)
    return ReviewSourceDetail(
        source_record_key="sr-a",
        provider="python-mois-api",
        dataset_key="mois_license_features_bulk",
        source_entity_type="place",
        source_entity_id="entity-a",
        raw_payload_hash="hash-a",
        raw_data={"name": "장소 A", "phone": "02-0000-0000"},
        fetched_at=now,
        imported_at=now,
        observed_at=now,
        source_role="primary",
        match_method="natural_key",
        confidence=100,
        linked_at=now,
    )


def _feature_detail(feature_id: str, name: str) -> ReviewFeatureDetail:
    now = datetime(2026, 6, 3, tzinfo=UTC)
    return ReviewFeatureDetail(
        feature_id=feature_id,
        feature_uuid=_expected_uuid(feature_id),
        kind="place",
        name=name,
        category="01070300",
        lifecycle_state="active",
        publication_state="published",
        quality_state="valid",
        lon=126.9,
        lat=37.5,
        address={"legal": "서울"},
        detail={"phone": "02-0000-0000"},
        urls={"homepage": "https://example.invalid"},
        raw_refs=[],
        marker_icon=None,
        marker_color=None,
        created_at=now,
        updated_at=now,
        sources=(_source_detail(),),
    )


def _review_detail() -> DedupReviewDetail:
    now = datetime(2026, 6, 3, tzinfo=UTC)
    return DedupReviewDetail(
        review_id="review-1",
        status="pending",
        total_score=90.0,
        name_score=95.0,
        spatial_score=85.0,
        category_score=100.0,
        distance_m=12.5,
        decision_reason=None,
        reviewed_by=None,
        reviewed_at=None,
        created_at=now,
        feature_a=_feature_detail("feature-a", "장소 A"),
        feature_b=_feature_detail("feature-b", "장소 B"),
    )


@pytest.mark.unit
def test_dedup_review_routes_mounted_in_openapi(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert "/v1/admin/features/dedup-reviews" in spec["paths"]
    assert "/v1/admin/features/dedup-reviews/{review_id}" in spec["paths"]
    assert "/v1/admin/dedup-reviews" not in spec["paths"]
    assert "/v1/admin/dedup-reviews/{review_id}" not in spec["paths"]
    assert "DedupReviewRecord" in spec["components"]["schemas"]
    assert "DedupReviewDetailResponse" in spec["components"]["schemas"]
    # T-VN-H06: keyset cursor 목록이므로 meta는 next_cursor를 노출하는 PageMeta다.
    assert "next_cursor" in spec["components"]["schemas"]["PageMeta"]["properties"]


@pytest.mark.unit
def test_list_dedup_reviews_passes_filters(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import dedup_review as router_mod

    async def _list(_session: Any, **kwargs: Any) -> DedupReviewPage:
        assert kwargs["statuses"] == ["pending"]
        assert kwargs["providers"] == ["python-mois-api"]
        assert kwargs["eligibilities"] == ["below_threshold"]
        assert kwargs["min_score"] == 80
        assert kwargs["page_size"] == 25
        assert kwargs["cursor"] == "opaque-cursor-xyz"
        assert "page" not in kwargs
        return DedupReviewPage(
            items=(_review_row(),),
            total_count=37,
            next_cursor="next-abc",
        )

    monkeypatch.setattr(router_mod, "list_dedup_reviews", _list)

    response = client.get(
        "/v1/admin/features/dedup-reviews",
        params={
            "status": "pending",
            "provider": "python-mois-api",
            "eligibility": "below_threshold",
            "min_score": "80",
            "page_size": "25",
            "cursor": "opaque-cursor-xyz",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["data"]["items"][0]["review_id"] == "review-1"
    # 재채점 판정(2026-11-30) — 관리자 목록이 문턱 미달을 구분한다.
    assert body["data"]["items"][0]["eligibility"] == "below_threshold"
    assert body["data"]["items"][0]["scored_at"] == "2026-11-30T18:05:00Z"
    # T-VN-32C 값 전환 — 응답 feature 참조 표시는 UUID 정본.
    assert body["data"]["items"][0]["feature_a"]["feature_id"] == (_expected_uuid("feature-a"))
    assert body["meta"]["page"] == {
        "page_size": 25,
        "next_cursor": "next-abc",
        "total": 37,
    }


@pytest.mark.unit
def test_list_dedup_reviews_invalid_cursor_returns_422(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """손상된 cursor(잘못된 fingerprint·uuid·score)는 repo ValueError → 라우터 422."""
    from kortravelmap.api.routers import dedup_review as router_mod

    async def _list(_session: Any, **_kwargs: Any) -> DedupReviewPage:
        raise ValueError("invalid dedup_review cursor")

    monkeypatch.setattr(router_mod, "list_dedup_reviews", _list)

    response = client.get(
        "/v1/admin/features/dedup-reviews",
        params={"cursor": "bogus-cursor"},
    )
    assert response.status_code == 422


@pytest.mark.unit
def test_get_dedup_review_detail_returns_two_feature_payloads(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import dedup_review as router_mod

    async def _get(_session: Any, review_id: str) -> DedupReviewDetail | None:
        assert review_id == "review-1"
        return _review_detail()

    monkeypatch.setattr(router_mod, "get_dedup_review_detail", _get)

    response = client.get("/v1/admin/features/dedup-reviews/review-1")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["feature_a"]["name"] == "장소 A"
    assert data["feature_b"]["name"] == "장소 B"
    # T-VN-32C 값 전환 — 상세 비교 feature snapshot의 feature_id는 UUID 정본.
    assert data["feature_a"]["feature_id"] == _expected_uuid("feature-a")
    assert data["feature_b"]["feature_id"] == _expected_uuid("feature-b")
    assert data["feature_a"]["lifecycle_state"] == "active"
    assert data["feature_a"]["publication_state"] == "published"
    assert data["feature_a"]["quality_state"] == "valid"
    assert "status" not in data["feature_a"]
    assert data["feature_a"]["detail"]["phone"] == "02-0000-0000"
    assert data["feature_a"]["sources"][0]["provider"] == "python-mois-api"
    assert data["distance_m"] == 12.5


@pytest.mark.unit
def test_get_dedup_review_detail_exposes_rule_peak_and_auto_merge_band(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """상세는 진입 규칙·최고점(회귀 흔적)과 ``auto_merge_band_excluded`` 판정을 낸다.

    #1591 리뷰 N1·N3.
    """
    from dataclasses import replace

    from kortravelmap.api.routers import dedup_review as router_mod

    peak_at = datetime(2026, 11, 1, 6, 0, tzinfo=UTC)

    async def _get(_session: Any, review_id: str) -> DedupReviewDetail | None:
        return replace(
            _review_detail(),
            eligibility="auto_merge_band_excluded",
            match_rule="score",
            max_distance_m=None,
            peak_total_score=99.96,
            peak_scored_at=peak_at,
        )

    monkeypatch.setattr(router_mod, "get_dedup_review_detail", _get)

    data = client.get("/v1/admin/features/dedup-reviews/review-1").json()["data"]

    assert data["eligibility"] == "auto_merge_band_excluded"
    assert (data["match_rule"], data["max_distance_m"]) == ("score", None)
    assert data["peak_total_score"] == 99.96
    assert data["peak_scored_at"] == "2026-11-01T06:00:00Z"
    assert "previous_total_score" not in data


@pytest.mark.unit
def test_get_dedup_review_detail_missing_returns_404(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import dedup_review as router_mod

    async def _get(_session: Any, _review_id: str) -> None:
        return None

    monkeypatch.setattr(router_mod, "get_dedup_review_detail", _get)

    response = client.get("/v1/admin/features/dedup-reviews/missing")

    assert response.status_code == 404
    assert "dedup review 없음" in response.json()["detail"]


@pytest.mark.unit
def test_patch_accepted_uses_transaction(
    client: TestClient,
    session: _FakeSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import dedup_review as router_mod

    async def _set(_session: Any, review_id: str, **kwargs: Any) -> bool:
        assert review_id == "review-1"
        assert kwargs["decision"] == "accepted"
        # T-VN-20 (ADR-066 D-2): body가 "local-admin"을 보내도(수용·무시) 저장
        # reviewed_by는 인증 principal(local-dev)이어야 한다.
        assert kwargs["reviewed_by"] == "local-dev"
        return True

    monkeypatch.setattr(router_mod, "set_dedup_review_decision", _set)

    response = client.patch(
        "/v1/admin/features/dedup-reviews/review-1",
        json={
            "decision": "accepted",
            "decision_reason": "같은 장소",
            "reviewed_by": "local-admin",
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["changed"] is True
    assert session.begin_count == 1


@pytest.mark.unit
def test_patch_merged_uses_advisory_lock(
    client: TestClient,
    session: _FakeSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import dedup_review as router_mod

    seen_lock: list[str] = []

    @asynccontextmanager
    async def _lock(_session: Any, key: str) -> AsyncIterator[None]:
        seen_lock.append(key)
        yield None

    async def _merge(_session: Any, review_id: str, **kwargs: Any) -> MergeOutcome:
        assert review_id == "review-1"
        assert kwargs["master_feature_id"] == _canonical("feature-a")
        # T-VN-20: merged_by도 인증 principal에서만 파생한다 (body 무시).
        assert kwargs["merged_by"] == "local-dev"
        return MergeOutcome(
            master_feature_id="feature-a",
            loser_feature_id="feature-b",
            source_links_moved=1,
            source_links_dropped=0,
            merge_id="merge-1",
            queue_updated=True,
        )

    monkeypatch.setattr(router_mod, "advisory_lock", _lock)
    monkeypatch.setattr(router_mod, "merge_dedup_review", _merge)

    response = client.patch(
        "/v1/admin/features/dedup-reviews/review-1",
        json={
            "decision": "merged",
            "master_feature_id": "feature-a",
            "decision_reason": "동일 장소",
            "reviewed_by": "local-admin",
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["merge_id"] == "merge-1"
    assert seen_lock == ["dedup-merge:review-1"]
    assert session.begin_count == 1


@pytest.mark.unit
def test_patch_merged_not_found_returns_404(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import dedup_review as router_mod

    @asynccontextmanager
    async def _lock(_session: Any, _key: str) -> AsyncIterator[None]:
        yield None

    async def _merge(_session: Any, review_id: str, **_kwargs: Any) -> MergeOutcome:
        raise MergeNotFoundError(f"review_id 없음 — {review_id!r}")

    monkeypatch.setattr(router_mod, "advisory_lock", _lock)
    monkeypatch.setattr(router_mod, "merge_dedup_review", _merge)

    response = client.patch(
        "/v1/admin/features/dedup-reviews/missing",
        json={"decision": "merged", "master_feature_id": "feature-a"},
    )

    assert response.status_code == 404
    assert "review_id 없음" in response.json()["detail"]


@pytest.mark.unit
def test_patch_merged_conflict_returns_409(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import dedup_review as router_mod

    @asynccontextmanager
    async def _lock(_session: Any, _key: str) -> AsyncIterator[None]:
        yield None

    async def _merge(_session: Any, _review_id: str, **_kwargs: Any) -> MergeOutcome:
        raise MergeConflictError("이미 검토된 후보(status='merged')")

    monkeypatch.setattr(router_mod, "advisory_lock", _lock)
    monkeypatch.setattr(router_mod, "merge_dedup_review", _merge)

    response = client.patch(
        "/v1/admin/features/dedup-reviews/review-1",
        json={"decision": "merged", "master_feature_id": "feature-a"},
    )

    assert response.status_code == 409
    assert "이미 검토" in response.json()["detail"]


@pytest.mark.unit
def test_patch_merged_unknown_merge_error_hides_internal_message(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.routers import dedup_review as router_mod

    @asynccontextmanager
    async def _lock(_session: Any, _key: str) -> AsyncIterator[None]:
        yield None

    async def _merge(_session: Any, _review_id: str, **_kwargs: Any) -> MergeOutcome:
        raise MergeError("internal merge detail")

    monkeypatch.setattr(router_mod, "advisory_lock", _lock)
    monkeypatch.setattr(router_mod, "merge_dedup_review", _merge)

    response = client.patch(
        "/v1/admin/features/dedup-reviews/review-1",
        json={"decision": "merged", "master_feature_id": "feature-a"},
    )

    assert response.status_code == 500
    assert response.json()["detail"] == "dedup review merge failed"


def test_ops_dedup_list_is_read_only_and_uses_ops_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr

    from kortravelmap.api.routers import dedup_review as router_mod

    read_token = "read-token-" + "r" * 32
    cancel_token = "cancel-token-" + "c" * 32
    app = create_app(
        ApiSettings(
            admin_proxy_secret=SecretStr("admin-proxy-" + "a" * 32),
            ops_read_token=SecretStr(read_token),
            ops_cancel_token=SecretStr(cancel_token),
            ops_fixture_token=SecretStr("fixture-token-" + "f" * 32),
            public_api_key_required=False,
            service_token=SecretStr("consumer-token-" + "s" * 32),
            vworld_api_key=None,
        )
    )

    async def fake_session() -> AsyncIterator[_FakeSession]:
        yield _FakeSession()

    app.dependency_overrides[get_read_snapshot_session] = fake_session
    calls: list[dict[str, Any]] = []

    async def list_candidates(_session: Any, **kwargs: Any) -> DedupReviewPage:
        calls.append(kwargs)
        return DedupReviewPage(items=(_review_row(),), total_count=1, next_cursor=None)

    monkeypatch.setattr(router_mod, "list_dedup_reviews", list_candidates)
    client = TestClient(app)
    headers = {"X-Kor-Travel-Map-Ops-Token": read_token, "X-Kor-Travel-Map-Ops-Scope": "ops:read"}
    response = client.get(
        "/v1/ops/dedup-reviews",
        headers=headers,
        params={"status": "pending", "min_score": 70, "page_size": 25},
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["data"]["items"]) == 1
    assert calls[-1]["min_score"] == 70
    assert calls[-1]["statuses"] == ["pending"]
    assert calls[-1]["page_size"] == 25
    for method, path in [
        ("POST", "/v1/ops/dedup-reviews"),
        ("PATCH", "/v1/ops/dedup-reviews/review-1"),
        ("PATCH", "/v1/admin/features/dedup-reviews/review-1"),
    ]:
        denied = client.request(method, path, headers=headers, json={"decision": "accepted"})
        assert denied.status_code in {403, 404, 405}
    assert len(calls) == 1
    for denied_headers in [
        {"X-Kor-Travel-Map-Service-Token": "consumer-token-" + "s" * 32},
        {"X-Kor-Travel-Map-Ops-Token": cancel_token, "X-Kor-Travel-Map-Ops-Scope": "ops:read"},
        {"X-Kor-Travel-Map-Ops-Token": read_token},
        {},
    ]:
        denied = client.get("/v1/ops/dedup-reviews", headers=denied_headers)
        assert denied.status_code in {401, 403, 422}
    assert len(calls) == 1


def test_ops_dedup_openapi_requires_token_and_scope_together() -> None:
    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    schema = app.openapi()
    security = schema["paths"]["/v1/ops/dedup-reviews"]["get"]["security"]
    assert {"AdminBFF": []} in security
    assert {"OpsToken": [], "OpsScope": []} in security
    assert {"OpsToken": []} not in security
    scope = schema["components"]["securitySchemes"]["OpsScope"]
    assert scope["in"] == "header"
    assert scope["name"] == "X-Kor-Travel-Map-Ops-Scope"
