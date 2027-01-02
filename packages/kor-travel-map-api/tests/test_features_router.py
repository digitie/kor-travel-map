"""``test_features_router`` — ``/v1/features`` 조회 라우터 (PR, ADR-035/004/012).

DB 무관 단위 테스트:
- 라우터 마운트 + OpenAPI 노출
- ``features_routes_enabled=False`` 시 unmount
- bbox min>max 422 검증 (DB 도달 전 차단)
- get_session 의존성 override로 404 / bbox 결과 매핑

실 DB(testcontainers) 적재→조회 round-trip은 메인 lib 통합 테스트
``tests/integration/test_feature_repo_load.py`` + frontend e2e(#117)에서.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kortravelmap.core.exceptions import (
    FeatureSearchCursorInvalidError,
    FeatureSearchCursorQueryMismatchError,
    FeatureSearchCursorTamperedError,
    FeatureSearchCursorVersionUnsupportedError,
)

from kortravelmap.api.app import create_app
from kortravelmap.api.settings import ApiSettings


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None)))


@pytest.fixture
def dbless_client(client: TestClient) -> TestClient:
    """요청 검증 테스트가 runtime DSN에 의존하지 않도록 빈 세션만 주입한다."""
    from kortravelmap.api.db import get_read_snapshot_session, get_session

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        yield client
    finally:
        client.app.dependency_overrides.clear()


async def _no_route_summaries(_session: Any, _feature_ids: Any) -> dict[str, Any]:
    return {}


def _event_etag(revision: int) -> str:
    from kortravelmap.api.routers import features as features_mod

    return f'"{revision}-{features_mod._event_projection_digest(None)}"'


#: event 행 ETag — 축제 visitor_info 읽기 투영 판 digest가 섞인다(ADR-126).
_EVENT_ETAG_7 = _event_etag(7)


def test_event_projection_version_is_pinned() -> None:
    """축제 visitor_info 투영 판은 고정값이다 — 투영 규칙을 바꾸면 판과 이 시험을 함께 올린다.

    ``_event_etag``는 기대값을 같은 상수로 계산하므로 판을 올리지 않아도 통과한다. 이 시험이
    "투영은 바꿨는데 판은 그대로(배포 뒤 304로 옛 응답 유지)"를 잡는다(v3: 공공누리 0·2·4 이미지).
    """
    import hashlib

    from kortravelmap.api.routers import features as features_mod

    assert features_mod._EVENT_VISITOR_INFO_PROJECTION == "event-visitor-info-v3"
    expected = hashlib.sha256(b"|event-visitor-info-v3").hexdigest()[:16]
    assert features_mod._event_projection_digest(None) == expected
    assert f'"7-{expected}"' == _EVENT_ETAG_7


def _expected_uuid(feature_id: str) -> str:
    """mock resolver가 돌려줄 결정적 uuid — **테스트 편의 규약**이지 계약이 아니다.

    0083(T-VN-32C)부터 저장 계약은 비파생 UUIDv7이다. 여기서 파생을 쓰는 건
    DB 없는 unit에서 참조 문자열만으로 기대값을 재계산하기 위해서다.
    """
    from kortravelmap.core.ids import feature_uuid_from_legacy

    return str(feature_uuid_from_legacy(feature_id))


def _patch_resolved_identity(
    monkeypatch: pytest.MonkeyPatch,
    *,
    feature_id: str | None = None,
) -> None:
    """T-VN-32B 경계 alias 해석을 mock — 형식 계약(422)은 실제 검증을 태운다.

    ``feature_id``가 주어지면 어떤 참조든 그 legacy id로 해석(UUID 참조 시나리오),
    없으면 참조 문자열 자신을 legacy id로 해석한다.
    """
    from kortravelmap.infra import feature_identity

    async def _resolve(_session: Any, ref: str) -> feature_identity.FeatureIdentity:
        feature_identity.validate_feature_ref(ref)
        resolved = feature_id if feature_id is not None else ref
        return feature_identity.FeatureIdentity(
            feature_id=resolved,
            feature_uuid=_expected_uuid(resolved),
        )

    monkeypatch.setattr(feature_identity, "resolve_feature_identity", _resolve)


def _patch_feature_attributes(
    monkeypatch: pytest.MonkeyPatch,
    attributes: tuple[Any, ...] = (),
) -> None:
    """공개 상세의 장소 속성 조회(ADR-121)를 stub한다 — DB 없는 단위 테스트용.

    상세는 ETag digest 때문에 304 판정 전에 속성을 읽는다. ``attributes``는
    ``place_attribute_repo.PlaceAttribute`` tuple이다.
    """
    from kortravelmap.api.routers import features as features_mod

    async def _attributes(
        _session: Any, _feature_id: str, *, public_only: bool
    ) -> tuple[Any, ...]:
        assert public_only is True
        return attributes

    monkeypatch.setattr(
        features_mod.place_attribute_repo,
        "list_feature_place_attributes",
        _attributes,
    )

    # 관광사진 장소 이미지(ADR-130)도 304 판정 전에 읽는다 — 기본은 없음.
    async def _gallery(_session: Any, _feature_id: str) -> list[Any]:
        return []

    monkeypatch.setattr(
        features_mod.place_gallery_repo, "list_place_gallery_images", _gallery
    )

    async def _supplements(_session: Any, _feature_id: str, **_kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(
        features_mod.place_supplement_repo, "list_place_supplements", _supplements
    )


@pytest.mark.unit
def test_features_routes_mounted_in_openapi(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert "/v1/features" in spec["paths"]
    assert "/v1/features/in-bounds" in spec["paths"]
    assert "/v1/features/search" in spec["paths"]
    assert "/v1/features/nearby" in spec["paths"]
    assert "/v1/features/{feature_id}" in spec["paths"]
    assert "/v1/features/{feature_id}/price" in spec["paths"]
    assert "/v1/features/batch" in spec["paths"]
    schemas = spec["components"]["schemas"]
    assert "FeatureSummary" in schemas
    assert "FeaturePriceResponse" in schemas
    assert "FeaturesInBboxResponse" in schemas
    assert "FeatureDetailResponse" in schemas
    assert "FeatureDetailEnvelopeResponse" in schemas
    assert "FeatureBatchResponse" in schemas
    assert "FeatureSearchResponse" in schemas
    assert "FeaturesNearbyResponse" in schemas
    # T-VN-34C: 공개 projection은 공개 가능 여부를 이미 보장한다. 구 단일
    # ``status``와 그것을 받아도 아무 효과 없는 filter는 표면에 남기지 않는다.
    assert "status" not in schemas["FeatureSummary"]["properties"]
    assert "status" not in schemas["FeatureDetailResponse"]["properties"]
    assert "status" not in schemas["NearbyFeatureSummary"]["properties"]
    nearby_parameters = spec["paths"]["/v1/features/nearby"]["get"].get(
        "parameters", []
    )
    target_parameters = spec["paths"]["/v1/features/nearby/by-target"]["get"].get(
        "parameters", []
    )
    assert "status" not in {item["name"] for item in nearby_parameters}
    assert "status" not in {item["name"] for item in target_parameters}
    batch_responses = spec["paths"]["/v1/features/batch"]["post"]["responses"]
    assert "503" in batch_responses
    assert (
        batch_responses["503"]["content"]["application/problem+json"]["schema"]["$ref"]
        == "#/components/schemas/ProblemDetail"
    )


@pytest.mark.unit
def test_features_in_bbox_exposes_provider_filter(client: TestClient) -> None:
    """``/v1/features``(지도 뷰포트 endpoint)가 provider(소스) 필터 파라미터를 노출해야
    한다 — admin 지도의 소스 필터가 실제로 동작하려면 이 endpoint가 provider를 받아
    ``features_in_bbox(providers=...)``로 넘겨야 한다(엔드포인트 오인 회귀 방지)."""
    spec = client.get("/openapi.json").json()
    params = spec["paths"]["/v1/features"]["get"].get("parameters", [])
    names = {p["name"] for p in params}
    assert "provider" in names, f"/v1/features must expose the provider filter; has {sorted(names)}"


@pytest.mark.unit
def test_features_nearby_validation(dbless_client: TestClient) -> None:
    # radius_m 필수 — 누락 시 DB 도달 전 422.
    assert (
        dbless_client.get(
            "/v1/features/nearby", params={"lon": 127.0, "lat": 37.5}
        ).status_code
        == 422
    )
    # lon 범위 초과 → 422.
    assert (
        dbless_client.get(
            "/v1/features/nearby", params={"lon": 200.0, "lat": 37.5, "radius_m": 1000}
        ).status_code
        == 422
    )
    # radius_m must be > 0 → 422.
    assert (
        dbless_client.get(
            "/v1/features/nearby", params={"lon": 127.0, "lat": 37.5, "radius_m": 0}
        ).status_code
        == 422
    )
    # invalid sort → 422.
    assert (
        dbless_client.get(
            "/v1/features/nearby",
            params={"lon": 127.0, "lat": 37.5, "radius_m": 1000, "sort": "bogus"},
        ).status_code
        == 422
    )


@pytest.mark.unit
def test_features_routes_disabled_unmounts() -> None:
    app = create_app(ApiSettings(features_routes_enabled=False))
    c = TestClient(app)
    # bbox 조회는 422(검증) 이전에 라우트 자체가 없어 404.
    r = c.get(
        "/v1/features",
        params={
            "min_lon": 126,
            "min_lat": 37,
            "max_lon": 127,
            "max_lat": 38,
        },
    )
    assert r.status_code == 404
    assert c.get("/v1/features/x").status_code == 404
    assert c.post("/v1/features/batch", json={"feature_ids": ["x"]}).status_code == 404


@pytest.mark.unit
def test_bbox_min_greater_than_max_returns_422(client: TestClient) -> None:
    """min>max는 DB 도달 전 422 (get_session 의존성 미평가 경로는 아니지만
    검증이 핸들러 본문 첫 줄이라 빈 세션으로도 충분 — override로 안전 보장)."""
    from kortravelmap.api.db import get_read_snapshot_session, get_session

    async def _empty_session() -> AsyncIterator[Any]:
        yield None  # 검증에서 막히므로 세션 미사용

    client.app.dependency_overrides[get_session] = _empty_session

    client.app.dependency_overrides[get_read_snapshot_session] = _empty_session
    try:
        r = client.get(
            "/v1/features",
            params={
                "min_lon": 128,
                "min_lat": 37,
                "max_lon": 127,
                "max_lat": 38,
            },
        )
        assert r.status_code == 422
        assert "bbox" in r.json()["detail"]
    finally:
        client.app.dependency_overrides.clear()


class _FakeSession:
    """``feature_repo`` 호출을 가로채는 최소 fake (DB 무관 단위 테스트용)."""

    def __init__(self, *, get_row: dict[str, Any] | None, bbox_rows: list[dict[str, Any]]):
        self._get_row = get_row
        self._bbox_rows = bbox_rows


@pytest.mark.unit
def test_get_feature_404_when_missing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    async def _none_get_row(_session: Any, _fid: str) -> None:
        return None

    _patch_resolved_identity(monkeypatch)
    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _none_get_row)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get("/v1/features/nonexistent")
        assert r.status_code == 404
        assert "nonexistent" in r.json()["detail"]
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_get_feature_404_when_notice_is_ended_or_non_latest(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    row = {
        "feature_id": "notice-old",
        "kind": "notice",
        "row_revision": 7,
        "deleted_at": None,
    }

    async def _get_row(_session: Any, _fid: str) -> dict[str, Any]:
        return row

    async def _public_identities(
        _session: Any, feature_ids: list[str]
    ) -> dict[str, str]:
        assert feature_ids == ["notice-old"]
        return {}

    _patch_resolved_identity(monkeypatch)
    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(
        features_mod.feature_repo,
        "public_active_notice_feature_identities",
        _public_identities,
    )

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get("/v1/features/notice-old")
        assert r.status_code == 404
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_list_features_maps_bbox_rows(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    rows = [
        {
            "feature_id": "f1",
            "feature_uuid": _expected_uuid("f1"),
            "kind": "place",
            "name": "장소",
            "category": "01010100",
            "lon": 126.97,
            "lat": 37.56,
            "marker_icon": "star",
            "marker_color": "P-03",
            "price_summary": None,
        },
        {
            "feature_id": "f2",
            "feature_uuid": _expected_uuid("f2"),
            "kind": "place",
            "name": "장소2",
            "category": "01010100",
            "lon": 126.98,
            "lat": 37.57,
            "marker_icon": "star",
            "marker_color": "P-03",
            "price_summary": None,
        },
    ]

    async def _bbox(_session: Any, **_kw: Any) -> list[dict[str, Any]]:
        assert _kw["limit"] in (101, 2)
        assert _kw["cursor"] is None
        assert _kw["price_stale_hide_days"] is None
        return rows[:1] if _kw["limit"] == 101 else rows

    monkeypatch.setattr(features_mod.feature_repo, "features_in_bbox", _bbox)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/features",
            params={
                "min_lon": 126,
                "min_lat": 37,
                "max_lon": 127,
                "max_lat": 38,
                "kind": ["place"],
            },
        )
        assert r.status_code == 200
        body = r.json()
        # T-VN-32C 값 전환 — 응답 feature_id 값은 stub row의 UUID 정본이다.
        assert body["data"]["items"][0]["feature_id"] == _expected_uuid("f1")
        # feature_uuid는 같은 값의 명시 필드로 병행 노출된다.
        assert body["data"]["items"][0]["feature_uuid"] == _expected_uuid("f1")
        assert body["data"]["items"][0]["lon"] == 126.97
        assert body["data"]["items"][0]["price_summary"] is None
        assert body["meta"]["page"] == {
            "page_size": 100,
            "next_cursor": None,
            "total": None,
        }

        # T-VN-32C 회귀 — 같은 응답에서 feature_id는 UUID 정본으로 치환되지만
        # next_cursor는 치환 **전** row의 legacy 축(keyset 술어와 동일)이다.
        paged = client.get(
            "/v1/features",
            params={
                "min_lon": 126,
                "min_lat": 37,
                "max_lon": 127,
                "max_lat": 38,
                "kind": ["place"],
                "page_size": 1,
            },
        )
        assert paged.status_code == 200
        paged_body = paged.json()
        assert paged_body["data"]["items"][0]["feature_id"] == _expected_uuid("f1")
        assert paged_body["meta"]["page"]["next_cursor"] == (
            features_mod.feature_repo.encode_bbox_cursor("f1")
        )
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_list_features_include_geometry_maps_route_area_rows(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    rows = [
        {
            "feature_id": "route1",
            "feature_uuid": _expected_uuid("route1"),
            "kind": "route",
            "name": "탐방로",
            "category": "02000000",
            "lon": 127.0,
            "lat": 37.5,
            "marker_icon": "park",
            "marker_color": "P-06",
            "geometry": {
                "type": "LineString",
                "coordinates": [[127.0, 37.5], [127.1, 37.6]],
            },
            "area_square_meters": None,
        },
        {
            "feature_id": "area1",
            "feature_uuid": _expected_uuid("area1"),
            "kind": "area",
            "name": "국립공원",
            "category": "03000000",
            "lon": 127.2,
            "lat": 37.7,
            "marker_icon": "park",
            "marker_color": "P-06",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [127.0, 37.5],
                        [127.2, 37.5],
                        [127.2, 37.7],
                        [127.0, 37.7],
                        [127.0, 37.5],
                    ]
                ],
            },
            "area_square_meters": 12345.6,
        },
    ]

    async def _bbox(_session: Any, **_kw: Any) -> list[dict[str, Any]]:
        assert _kw["include_geometry"] is True
        return rows

    monkeypatch.setattr(features_mod.feature_repo, "features_in_bbox", _bbox)
    # route 요약(ADR-128)은 별도 시험이 본다 — 여기서는 가짜 session에 닿지 않게 비운다.
    monkeypatch.setattr(
        features_mod.route_summary_repo, "list_public_route_summaries", _no_route_summaries
    )

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/features",
            params={
                "min_lon": 126,
                "min_lat": 37,
                "max_lon": 128,
                "max_lat": 38,
                "include_geometry": "true",
            },
        )
        assert r.status_code == 200
        body = r.json()
        route, area = body["data"]["items"]
        assert route["geometry"]["type"] == "LineString"
        assert route["area_square_meters"] is None
        assert area["geometry"]["type"] == "Polygon"
        assert area["area_square_meters"] == 12345.6
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_list_features_default_omits_geometry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """include_geometry 미지정 시 repo는 include_geometry=False로 호출되고
    응답의 geometry/area_square_meters는 None이다 (PR #512 follow-up)."""
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    rows = [
        {
            "feature_id": "f1",
            "feature_uuid": _expected_uuid("f1"),
            "kind": "place",
            "name": "장소",
            "category": "01010100",
            "lon": 126.97,
            "lat": 37.56,
            "marker_icon": "star",
            "marker_color": "P-03",
        }
    ]

    async def _bbox(_session: Any, **_kw: Any) -> list[dict[str, Any]]:
        assert _kw["include_geometry"] is False
        return rows

    monkeypatch.setattr(features_mod.feature_repo, "features_in_bbox", _bbox)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/features",
            params={
                "min_lon": 126,
                "min_lat": 37,
                "max_lon": 127,
                "max_lat": 38,
            },
        )
        assert r.status_code == 200
        item = r.json()["data"]["items"][0]
        assert item["geometry"] is None
        assert item["area_square_meters"] is None
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_list_public_features_in_bounds_include_geometry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``GET /features/in-bounds`` 의 include_geometry=true는 repo로 전달되고
    route/area geometry가 매핑된다 (PR #512 follow-up)."""
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    rows = [
        {
            "feature_id": "route1",
            "feature_uuid": _expected_uuid("route1"),
            "kind": "route",
            "name": "탐방로",
            "category": "02000000",
            "lon": 127.0,
            "lat": 37.5,
            "marker_icon": "park",
            "marker_color": "P-06",
            "geometry": {
                "type": "LineString",
                "coordinates": [[127.0, 37.5], [127.1, 37.6]],
            },
            "area_square_meters": None,
        }
    ]

    async def _bbox(_session: Any, **_kw: Any) -> list[dict[str, Any]]:
        assert _kw["include_geometry"] is True
        return rows

    monkeypatch.setattr(features_mod.feature_repo, "features_in_bbox", _bbox)
    # route 요약(ADR-128)은 별도 시험이 본다 — 여기서는 가짜 session에 닿지 않게 비운다.
    monkeypatch.setattr(
        features_mod.route_summary_repo, "list_public_route_summaries", _no_route_summaries
    )

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/features/in-bounds",
            params={
                "min_lon": 126,
                "min_lat": 37,
                "max_lon": 128,
                "max_lat": 38,
                "include_geometry": "true",
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body["meta"]["cluster"] is None
        route = body["data"]["items"][0]
        assert route["geometry"]["type"] == "LineString"
        assert route["area_square_meters"] is None
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_list_public_features_in_bounds_uses_envelope(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    rows = [
        {
            "feature_id": "f1",
            "feature_uuid": _expected_uuid("f1"),
            "kind": "place",
            "name": "장소",
            "category": "01010100",
            "lon": 126.97,
            "lat": 37.56,
            "marker_icon": "star",
            "marker_color": "P-03",
        }
    ]

    async def _bbox(_session: Any, **_kw: Any) -> list[dict[str, Any]]:
        assert _kw["categories"] == ["01010100"]
        return rows

    monkeypatch.setattr(features_mod.feature_repo, "features_in_bbox", _bbox)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/features/in-bounds",
            params={
                "min_lon": 126,
                "min_lat": 37,
                "max_lon": 127,
                "max_lat": 38,
                "category": ["01010100"],
            },
        )
        assert r.status_code == 200
        body = r.json()
        # T-VN-32C 값 전환 — 응답 feature_id 값은 stub row의 UUID 정본이다.
        assert body["data"]["items"][0]["feature_id"] == _expected_uuid("f1")
        assert body["meta"]["cluster"] is None
        assert "duration_ms" in body["meta"]
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_get_feature_detail_maps_row(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    row = {
        "feature_id": "f1",
        "feature_uuid": _expected_uuid("f1"),
        "kind": "event",
        "name": "축제",
        "category": "01000000",
        "lon": 126.92,
        "lat": 37.52,
        "coord_5179_srid": 5179,
        "address": {"road": "서울"},
        "detail": {"event_kind": "festival", "payload": {"raw_source_field": "x"}},
        "urls": {},
        "raw_refs": [],
        "legal_dong_code": None,
        "sido_code": "11",
        "sigungu_code": "11560",
        "marker_icon": "star",
        "marker_color": "P-11",
        "row_revision": 7,
        "parent_feature_id": None,
        "sibling_group_id": None,
        "created_at": "2026-05-29T00:00:00+09:00",
        "updated_at": "2026-05-29T00:00:00+09:00",
        "deleted_at": None,
    }

    async def _get_row(_session: Any, _fid: str) -> dict[str, Any]:
        return row

    async def _curations(
        _session: Any, *, feature_ids: list[str], public_only: bool
    ) -> dict[str, tuple[Any, ...]]:
        assert feature_ids == ["f1"]
        assert public_only is True
        return {}

    _patch_resolved_identity(monkeypatch)
    _patch_feature_attributes(monkeypatch)
    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(
        features_mod.curation_repo,
        "list_curation_items_by_feature_ids",
        _curations,
    )

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get("/v1/features/f1")
        assert r.status_code == 200
        body = r.json()
        assert body["data"]["kind"] == "event"
        # T-VN-32C 값 전환 — 응답 feature_id 값은 UUID 정본, feature_uuid 병행.
        assert body["data"]["feature_id"] == _expected_uuid("f1")
        assert body["data"]["feature_uuid"] == _expected_uuid("f1")
        # T-VN-05: provider raw passthrough(``payload``)는 공개 detail에서 벗겨진다.
        assert body["data"]["detail"] == {"event_kind": "festival"}
        assert "payload" not in body["data"]["detail"]
        assert body["data"]["updated_at"] == "2026-05-29T00:00:00+09:00"
        assert body["data"]["row_revision"] == 7
        # event는 축제 visitor_info 읽기 투영 판을 ETag digest에 섞는다(ADR-126).
        assert r.headers["ETag"] == _EVENT_ETAG_7
        assert body["data"]["curations"] == []
        # T-VN-05: raw observation lineage는 공개 detail에서 제거됐다.
        assert "observations" not in body["data"]
        assert "duration_ms" in body["meta"]
        # 공개 응답 schema는 raw/infra/dedup 전용 필드를 노출하지 않는다.
        assert "created_at" not in body["data"]
        assert "coord_5179_srid" not in body["data"]
        assert "parent_feature_id" not in body["data"]
        assert "sibling_group_id" not in body["data"]

        cached = client.get(
            "/v1/features/f1",
            headers={
                "Origin": "http://localhost:12705",
                "If-None-Match": _EVENT_ETAG_7,
            },
        )
        assert cached.status_code == 304
        assert cached.headers["ETag"] == _EVENT_ETAG_7
        assert cached.headers["Access-Control-Allow-Origin"] == (
            "http://localhost:12705"
        )
        assert "etag" in cached.headers["Access-Control-Expose-Headers"].casefold()
        assert cached.content == b""

        malformed = client.get(
            "/v1/features/f1",
            headers={"If-None-Match": 'W/"7"'},
        )
        assert malformed.status_code == 422
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_get_feature_accepts_uuid_ref_via_boundary_resolution(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-VN-32B 경계 alias 해석 — canonical UUID 참조도 같은 detail로 해석된다.

    경계에서 UUID → legacy 정본 키로 해석한 뒤 내부 조회는 legacy 키로만 한다.
    응답 ``feature_id`` 값은 UUID 정본(T-VN-32C 값 전환), ``feature_uuid`` 병행.
    """
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    row = {
        "feature_id": "f1",
        "feature_uuid": _expected_uuid("f1"),
        "kind": "place",
        "name": "장소",
        "category": "01010100",
        "lon": 126.97,
        "lat": 37.56,
        "address": {},
        "detail": {},
        "urls": {},
        "legal_dong_code": None,
        "sido_code": None,
        "sigungu_code": None,
        "marker_icon": None,
        "marker_color": None,
        "row_revision": 3,
        "updated_at": "2026-08-04T00:00:00+09:00",
        "deleted_at": None,
    }
    requested_ids: list[str] = []

    async def _get_row(_session: Any, feature_id: str) -> dict[str, Any]:
        requested_ids.append(feature_id)
        return row

    async def _curations(
        _session: Any, *, feature_ids: list[str], public_only: bool
    ) -> dict[str, tuple[Any, ...]]:
        assert feature_ids == ["f1"]
        return {}

    _patch_resolved_identity(monkeypatch, feature_id="f1")
    _patch_feature_attributes(monkeypatch)
    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(
        features_mod.curation_repo,
        "list_curation_items_by_feature_ids",
        _curations,
    )

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(f"/v1/features/{_expected_uuid('f1')}")
        assert r.status_code == 200
        # 내부 전달은 해석된 legacy 정본 키.
        assert requested_ids == ["f1"]
        body = r.json()
        # T-VN-32C 값 전환 — 응답 feature_id 값은 UUID 정본.
        assert body["data"]["feature_id"] == _expected_uuid("f1")
        assert body["data"]["feature_uuid"] == _expected_uuid("f1")
        assert r.headers["ETag"] == '"3"'
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("kind", "detail", "area_kind", "route_type"),
    [
        ("area", {"area_kind": "national_park", "payload": {"x": 1}}, "national_park", None),
        ("route", {"route_type": "hiking_trail"}, None, "hiking_trail"),
        ("place", {"area_kind": "national_park"}, None, None),
    ],
)
def test_get_feature_detail_exposes_typed_area_kind_and_route_type(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    detail: dict[str, Any],
    area_kind: str | None,
    route_type: str | None,
) -> None:
    from kortravelmap.api.routers import features as features_mod

    row = {
        "feature_id": "f1",
        "feature_uuid": _expected_uuid("f1"),
        "kind": kind,
        "name": "북한산 국립공원",
        "category": "01020101",
        "lon": 126.97,
        "lat": 37.66,
        "address": {},
        "detail": detail,
        "urls": {},
        "legal_dong_code": None,
        "sido_code": None,
        "sigungu_code": None,
        "marker_icon": None,
        "marker_color": None,
        "row_revision": 1,
        "updated_at": "2026-11-27T00:00:00+09:00",
        "deleted_at": None,
    }

    async def _get_row(_session: Any, _feature_id: str) -> dict[str, Any]:
        return row

    async def _curations(_session: Any, **_kw: Any) -> dict[str, tuple[Any, ...]]:
        return {}

    _patch_resolved_identity(monkeypatch, feature_id="f1")
    _patch_feature_attributes(monkeypatch)
    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(
        features_mod.route_summary_repo, "list_public_route_summaries", _no_route_summaries
    )
    monkeypatch.setattr(
        features_mod.curation_repo, "list_curation_items_by_feature_ids", _curations
    )
    _override_sessions(client)
    try:
        r = client.get("/v1/features/f1")
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert data["area_kind"] == area_kind
        assert data["route_type"] == route_type
        assert "payload" not in data["detail"]
    finally:
        client.app.dependency_overrides.clear()


_RAIL_TRANSPORT_REF: dict[str, Any] = {
    "kind": "rail_station",
    "anchor_identity_key": "서울교통공사|1호선|133|서울역",
    "lines": [
        {
            "identity_key": "서울교통공사|1호선|133|서울역",
            "source": "kric_file",
            "operator_name": "서울교통공사",
            "line_name": "1호선",
            "station_number": "133",
            "operator_code": "S1",
            "line_code": "1",
            "station_code": "0150",
        }
    ],
}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("kind", "facility_info", "expected_ref", "expected_facility"),
    [
        (
            "place",
            {"operators": ["서울교통공사"], "line_count": 1, "transport_ref": _RAIL_TRANSPORT_REF},
            _RAIL_TRANSPORT_REF,
            {"operators": ["서울교통공사"], "line_count": 1},
        ),
        (
            "place",
            {
                "icao_code": "RKSS",
                "transport_ref": {"kind": "airport", "iata_code": "GMP", "icao_code": "RKSS"},
            },
            {"kind": "airport", "iata_code": "GMP", "icao_code": "RKSS"},
            {"icao_code": "RKSS"},
        ),
        # 저장값이 모델에 맞지 않으면 500이 아니라 키만 비운다(쓰기 경로가 정본).
        (
            "place",
            {"port_id": "INC", "transport_ref": {"kind": "ferry_port", "port_key": "x"}},
            None,
            {"port_id": "INC"},
        ),
        # transport 기준정보 place가 아니면 null이다.
        ("place", {"seats": 40}, None, {"seats": 40}),
    ],
)
def test_get_feature_detail_exposes_typed_transport_ref(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    facility_info: dict[str, Any],
    expected_ref: dict[str, Any] | None,
    expected_facility: dict[str, Any],
) -> None:
    """공개 상세는 ``facility_info.transport_ref``를 떼어 최상위 typed ``transport_ref``로 낸다."""
    from kortravelmap.api.routers import features as features_mod

    row = {
        "feature_id": "f1",
        "feature_uuid": _expected_uuid("f1"),
        "kind": kind,
        "name": "서울역",
        "category": "06030300",
        "lon": 126.9706,
        "lat": 37.5546,
        "address": {},
        "detail": {"feature_id": "f1", "place_kind": "rail_station",
                   "facility_info": facility_info},
        "urls": {},
        "legal_dong_code": None,
        "sido_code": None,
        "sigungu_code": None,
        "marker_icon": "rail",
        "marker_color": "P-10",
        "row_revision": 1,
        "updated_at": "2026-12-02T00:00:00+09:00",
        "deleted_at": None,
    }

    async def _get_row(_session: Any, _feature_id: str) -> dict[str, Any]:
        return row

    async def _curations(_session: Any, **_kw: Any) -> dict[str, tuple[Any, ...]]:
        return {}

    _patch_resolved_identity(monkeypatch, feature_id="f1")
    _patch_feature_attributes(monkeypatch)
    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(
        features_mod.route_summary_repo, "list_public_route_summaries", _no_route_summaries
    )
    monkeypatch.setattr(
        features_mod.curation_repo, "list_curation_items_by_feature_ids", _curations
    )
    _override_sessions(client)
    try:
        r = client.get("/v1/features/f1")
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert data["transport_ref"] == expected_ref
        assert data["detail"]["facility_info"] == expected_facility
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_get_feature_ref_format_error_maps_to_422(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """형식 오류 참조(공백 패딩·길이 초과)는 DB 해석 전에 422다 (T-VN-32B)."""
    from kortravelmap.api.db import get_read_snapshot_session, get_session

    _patch_resolved_identity(monkeypatch)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        padded = client.get("/v1/features/%20f1")
        assert padded.status_code == 422

        overlong = client.get("/v1/features/" + "x" * 257)
        assert overlong.status_code == 422
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_mois_place_detail_strips_raw_provider_payload(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MOIS 인허가 place의 공개 detail은 provider raw subset(``payload``)을 감춘다.

    T-VN-05(F-3): providers/mois.py PlaceDetail.payload의 mng_no/status_code/
    detail_status_*/opn_authority_code/title/epsg5174가 공개 표면에 새면 안 된다.
    typed 공개-안전 필드(place_kind/phones/facility_info/license_date)는 유지한다.
    """
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    row = {
        "feature_id": "mois:1",
        "feature_uuid": _expected_uuid("mois:1"),
        "kind": "place",
        "name": "관광식당",
        "category": "07010100",
        "lon": 127.0,
        "lat": 37.5,
        "address": {"road": "서울"},
        "detail": {
            "feature_id": "mois:1",
            "place_kind": "license_place",
            "phones": ["02-000-0000"],
            "facility_info": {"seats": 40},
            "license_date": "2020-01-01",
            "payload": {
                "mng_no": "MNG-123",
                "status_code": "01",
                "status_name": "영업중",
                "detail_status_code": "13",
                "detail_status_name": "영업중",
                "opn_authority_code": "3210000",
                "title": "내부 원문 제목",
                "epsg5174": {"x": 1.0, "y": 2.0},
            },
        },
        "urls": {},
        "legal_dong_code": None,
        "sido_code": "11",
        "sigungu_code": "11110",
        "marker_icon": "restaurant",
        "marker_color": "P-07",
        "row_revision": 3,
        "updated_at": "2026-05-29T00:00:00+09:00",
        "deleted_at": None,
    }

    async def _get_row(_session: Any, _fid: str) -> dict[str, Any]:
        return row

    async def _curations(
        _session: Any, *, feature_ids: list[str], public_only: bool
    ) -> dict[str, tuple[Any, ...]]:
        return {}

    _patch_resolved_identity(monkeypatch)
    _patch_feature_attributes(monkeypatch)
    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(
        features_mod.curation_repo,
        "list_curation_items_by_feature_ids",
        _curations,
    )

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get("/v1/features/mois:1")
        assert r.status_code == 200
        detail = r.json()["data"]["detail"]
        # provider raw subset은 통째로 사라진다.
        assert "payload" not in detail
        serialized = str(r.json())
        for raw_key in (
            "mng_no",
            "status_code",
            "detail_status_code",
            "opn_authority_code",
            "epsg5174",
        ):
            assert raw_key not in serialized
        # typed 공개-안전 필드는 유지된다.
        assert detail["place_kind"] == "license_place"
        assert detail["facility_info"] == {"seats": 40}
        assert detail["license_date"] == "2020-01-01"
        assert "observations" not in r.json()["data"]
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_get_area_contained_features_maps_rows(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    area_row = {
        "feature_id": "area1",
        "kind": "area",
        "name": "국립공원",
        "category": "03000000",
        "lon": 127.0,
        "lat": 37.5,
        "area_square_meters": 12345.0,
        "address": {},
        "detail": {},
        "urls": {},
        "legal_dong_code": None,
        "sido_code": None,
        "sigungu_code": None,
        "marker_icon": None,
        "marker_color": None,
        "updated_at": "2026-05-29T00:00:00+09:00",
        "deleted_at": None,
    }
    contained_rows = [
        {
            "feature_id": "place1",
            "feature_uuid": _expected_uuid("place1"),
            "kind": "place",
            "name": "포함 장소",
            "category": "01000000",
            "lon": 127.01,
            "lat": 37.51,
            "marker_icon": "star",
            "marker_color": "P-03",
        }
    ]

    async def _get_row(_session: Any, _fid: str) -> dict[str, Any]:
        return area_row

    async def _contained(_session: Any, **kw: Any) -> list[dict[str, Any]]:
        assert kw["feature_id"] == _expected_uuid("area1")
        assert kw["limit"] == 51
        return contained_rows

    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(
        features_mod.feature_repo,
        "features_contained_in_area",
        _contained,
    )

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/features/area1/contained-features",
            params={"page_size": 51},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["data"]["area_square_meters"] == 12345.0
        # T-VN-32C 값 전환 — area/포함 item 참조 모두 UUID 정본.
        assert body["data"]["area_feature_id"] == _expected_uuid("area1")
        assert body["data"]["items"][0]["feature_id"] == _expected_uuid("place1")
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_get_area_contained_features_rejects_non_area(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    async def _get_row(_session: Any, _fid: str) -> dict[str, Any]:
        return {"feature_id": "place1", "kind": "place", "deleted_at": None}

    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get("/v1/features/place1/contained-features")
        assert r.status_code == 422
        assert "area feature" in r.json()["detail"]
    finally:
        client.app.dependency_overrides.clear()


_CONTAINING_ROWS = [
    {
        "feature_id": "prot1",
        "feature_uuid": _expected_uuid("prot1"),
        "name": "북한산 우이령 명승",
        "category": "01070300",
        "area_kind": "protected_area",
        "boundary_source": "knps",
        "area_square_meters": 1.5e6,
        "marker_icon": "park",
        "marker_color": "P-06",
    },
    {
        "feature_id": "park1",
        "feature_uuid": _expected_uuid("park1"),
        "name": "북한산 국립공원",
        "category": "01020101",
        "area_kind": "national_park",
        "boundary_source": "knps",
        "area_square_meters": 7.9e7,
        "marker_icon": "park",
        "marker_color": "P-06",
    },
]


def _override_sessions(client: TestClient) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session
    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session


@pytest.mark.unit
def test_feature_containing_areas_uses_feature_coord_and_excludes_self(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.routers import features as features_mod

    place_row = {
        "feature_id": "place1",
        "kind": "place",
        "name": "도선사",
        "category": "01070100",
        "lon": 126.99,
        "lat": 37.68,
        "deleted_at": None,
    }

    async def _get_row(_session: Any, _fid: str) -> dict[str, Any]:
        return place_row

    async def _containing(_session: Any, **kw: Any) -> list[dict[str, Any]]:
        assert kw["lon"] == 126.99
        assert kw["lat"] == 37.68
        assert kw["exclude_feature_id"] == _expected_uuid("place1")
        assert kw["area_kinds"] == ["national_park", "protected_area"]
        assert kw["limit"] == 5
        return _CONTAINING_ROWS

    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(features_mod.feature_repo, "areas_containing_point", _containing)
    _override_sessions(client)
    try:
        r = client.get(
            "/v1/features/place1/containing-areas",
            params=[
                ("area_kind", "national_park"),
                ("area_kind", "protected_area"),
                ("page_size", "5"),
            ],
        )
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert data["feature_id"] == _expected_uuid("place1")
        assert (data["lon"], data["lat"]) == (126.99, 37.68)
        assert [item["area_kind"] for item in data["items"]] == [
            "protected_area",
            "national_park",
        ]
        assert data["items"][1]["name"] == "북한산 국립공원"
        assert data["items"][1]["feature_id"] == _expected_uuid("park1")
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_rail_stations_returns_found_keys_and_limits_input(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.routers import features as features_mod

    known, unknown = "서울교통공사|4호선|426|서울역", "없는공사|1호선|1|없는역"
    asked: list[list[str]] = []

    async def _find(_session: Any, *, identity_keys: list[str]) -> list[dict[str, Any]]:
        asked.append(identity_keys)
        return [
            {
                "identity_key": known,
                "feature_id": "place1",
                "feature_uuid": _expected_uuid("place1"),
                "name": "서울역",
                "lon": 126.97,
                "lat": 37.55,
            }
        ]

    monkeypatch.setattr(features_mod.feature_repo, "rail_stations_by_identity_key", _find)
    _override_sessions(client)
    try:
        path = "/v1/features/rail-stations"
        r = client.get(path, params=[("identity_key", known), ("identity_key", unknown)])
        assert r.status_code == 200, r.text
        assert r.json()["data"] == {
            "items": [
                {
                    "identity_key": known,
                    "feature_id": _expected_uuid("place1"),
                    "name": "서울역",
                    "lon": 126.97,
                    "lat": 37.55,
                }
            ]
        }
        assert asked == [[known, unknown]]
        for bad in ([], [("identity_key", "")], [("identity_key", "k" * 401)],
                    [("identity_key", known), ("identity_key", "a\x00b")],
                    [("identity_key", str(n)) for n in range(21)]):
            assert client.get(path, params=bad).status_code == 422
        assert len(asked) == 1
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_feature_containing_areas_returns_empty_for_feature_without_coord(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.routers import features as features_mod

    async def _get_row(_session: Any, _fid: str) -> dict[str, Any]:
        return {"feature_id": "n1", "kind": "place", "lon": None, "lat": None}

    async def _containing(_session: Any, **_kw: Any) -> list[dict[str, Any]]:
        raise AssertionError("좌표 없는 feature로 공간 질의를 하면 안 된다")

    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(features_mod.feature_repo, "areas_containing_point", _containing)
    _override_sessions(client)
    try:
        r = client.get("/v1/features/n1/containing-areas")
        # 좌표 없는 feature는 입력 오류가 아니다 — "덮는 구역 없음"(lon/lat null).
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert data["items"] == []
        assert data["lon"] is None
        assert data["lat"] is None
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_point_containing_areas_validates_inputs_and_maps_rows(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.routers import features as features_mod

    seen: dict[str, Any] = {}

    async def _containing(_session: Any, **kw: Any) -> list[dict[str, Any]]:
        seen.update(kw)
        return _CONTAINING_ROWS[1:]

    monkeypatch.setattr(features_mod.feature_repo, "areas_containing_point", _containing)
    _override_sessions(client)
    try:
        r = client.get("/v1/features/containing-areas", params={"lon": 126.99, "lat": 37.68})
        assert r.status_code == 200, r.text
        assert seen == {
            "lon": 126.99,
            "lat": 37.68,
            "area_kinds": None,
            "limit": 20,
        }
        data = r.json()["data"]
        assert data["feature_id"] is None
        assert data["items"][0]["area_kind"] == "national_park"
        # 한국 범위 밖 좌표·모르는 area_kind·상한 초과는 422.
        assert client.get(
            "/v1/features/containing-areas", params={"lon": 0, "lat": 0}
        ).status_code == 422
        assert client.get(
            "/v1/features/containing-areas",
            params={"lon": 126.99, "lat": 37.68, "area_kind": "volcano"},
        ).status_code == 422
        assert client.get(
            "/v1/features/containing-areas",
            params={"lon": 126.99, "lat": 37.68, "page_size": 51},
        ).status_code == 422
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_features_batch_returns_exhaustive_typed_items(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.infra import feature_identity
    from kortravelmap.infra.feature_repo import FeatureBatchItemRow

    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    # T-VN-32C 회귀 (echo 계약) — "found"는 UUID **대문자 표기**로 요청한다.
    # 경계 해석은 legacy 정본 키("found")로 조회하되, 응답 item feature_id는
    # 요청 표기 그대로(대문자 유지, canonicalize 금지) echo여야 한다.
    found_uuid_ref = _expected_uuid("found").upper()

    async def _resolve_bulk(
        _session: Any, refs: Any
    ) -> dict[str, feature_identity.FeatureIdentity]:
        resolved: dict[str, feature_identity.FeatureIdentity] = {}
        for ref in refs:
            feature_identity.validate_feature_ref(ref)
            legacy = "found" if ref == found_uuid_ref else ref
            resolved[ref] = feature_identity.FeatureIdentity(
                feature_id=legacy,
                feature_uuid=_expected_uuid(legacy),
            )
        return resolved

    monkeypatch.setattr(
        feature_identity, "resolve_feature_identities_bulk", _resolve_bulk
    )

    async def _get_items(
        _session: Any,
        items: tuple[tuple[str, int | None], ...],
    ) -> tuple[FeatureBatchItemRow, ...]:
        # UUID 참조도 경계 해석된 **legacy 정본 키**로 조회된다 (T-VN-32C).
        assert items == (
            ("found", None),
            ("retired", None),
            ("suppressed", None),
            ("missing", None),
            ("unchanged", 17),
        )
        return (
            FeatureBatchItemRow(
                feature_id="found",
                state="found",
                row_revision=9,
                trip_card={
                    "feature_id": "found",
                    "kind": "event",
                    "name": "축제",
                    "category": "01000000",
                    "lon": 126.92,
                    "lat": 37.52,
                    "address": {"road": "서울"},
                    "marker_icon": "star",
                    "marker_color": "P-11",
                },
                feature_uuid=_expected_uuid("found"),
            ),
            FeatureBatchItemRow(
                feature_id="retired",
                state="retired",
                row_revision=10,
                trip_card=None,
                feature_uuid=_expected_uuid("retired"),
            ),
            FeatureBatchItemRow(
                feature_id="suppressed",
                state="suppressed",
                row_revision=11,
                trip_card=None,
                feature_uuid=_expected_uuid("suppressed"),
            ),
            FeatureBatchItemRow(
                feature_id="missing",
                state="missing",
                row_revision=None,
                trip_card=None,
            ),
            FeatureBatchItemRow(
                feature_id="unchanged",
                state="unchanged",
                row_revision=17,
                trip_card=None,
                feature_uuid=_expected_uuid("unchanged"),
            ),
        )

    monkeypatch.setattr(features_mod.feature_repo, "get_service_feature_batch_items", _get_items)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.post(
            "/v1/features/batch",
            json={
                "items": [
                    {"feature_id": found_uuid_ref},
                    {"feature_id": "retired"},
                    {"feature_id": "suppressed"},
                    {"feature_id": "missing"},
                    {"feature_id": "unchanged", "known_row_revision": 17},
                ]
            },
        )
        assert r.status_code == 200
        items = r.json()["data"]["items"]
        assert [item["state"] for item in items] == [
            "found",
            "retired",
            "suppressed",
            "missing",
            "unchanged",
        ]
        # T-VN-32C echo 예외 — UUID로 요청한 item의 feature_id는 요청 표기
        # **그대로**(대문자 UUID) 되돌아온다. legacy로 요청한 item은 legacy echo.
        # feature_uuid는 정본 병행 노출(missing 제외). trip_card.feature_id는
        # item echo와 동일 값이어야 한다 — PinVi가 등식을 런타임 강제(리뷰 F1).
        assert items[0] == {
            "state": "found",
            "feature_id": found_uuid_ref,
            "feature_uuid": _expected_uuid("found"),
            "row_revision": 9,
            "trip_card": {
                "feature_id": found_uuid_ref,
                "kind": "event",
                "name": "축제",
                "category": "01000000",
                "lon": 126.92,
                "lat": 37.52,
                "address": {"road": "서울"},
                "marker_icon": "star",
                "marker_color": "P-11",
                # event라 route 요약이 없다(ADR-128 — kind=route만 채운다).
                "route": None,
            },
        }
        assert items[1] == {
            "state": "retired",
            "feature_id": "retired",
            "feature_uuid": _expected_uuid("retired"),
            "row_revision": 10,
        }
        assert items[2] == {
            "state": "suppressed",
            "feature_id": "suppressed",
            "feature_uuid": _expected_uuid("suppressed"),
            "row_revision": 11,
        }
        assert items[3] == {"state": "missing", "feature_id": "missing"}
        assert items[4] == {
            "state": "unchanged",
            "feature_id": "unchanged",
            "feature_uuid": _expected_uuid("unchanged"),
            "row_revision": 17,
        }
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_features_batch_rejects_duplicate_ids_before_db(
    dbless_client: TestClient,
) -> None:
    r = dbless_client.post(
        "/v1/features/batch",
        json={"items": [{"feature_id": "same"}, {"feature_id": "same"}]},
    )
    assert r.status_code == 422
    assert r.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.unit
def test_features_batch_maps_database_failure_to_service_unavailable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.exc import OperationalError

    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    async def _get_items(
        _session: Any,
        _items: tuple[tuple[str, int | None], ...],
    ) -> None:
        raise OperationalError("SELECT feature batch", {}, OSError("database unavailable"))

    monkeypatch.setattr(features_mod.feature_repo, "get_service_feature_batch_items", _get_items)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        response = client.post(
            "/v1/features/batch",
            json={"items": [{"feature_id": "unavailable"}]},
        )
        assert response.status_code == 503
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["code"] == "FEATURE_BATCH_UNAVAILABLE"
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("revision", "expected_status"),
    [
        (9_223_372_036_854_775_807, 200),
        (9_223_372_036_854_775_808, 422),
    ],
)
def test_features_batch_bounds_known_revision_to_postgres_bigint(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    revision: int,
    expected_status: int,
) -> None:
    from kortravelmap.infra.feature_repo import FeatureBatchItemRow

    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    called = False

    async def _get_items(
        _session: Any,
        items: tuple[tuple[str, int | None], ...],
    ) -> tuple[FeatureBatchItemRow, ...]:
        nonlocal called
        called = True
        assert items == ((_expected_uuid("boundary"), 9_223_372_036_854_775_807),)
        return (
            FeatureBatchItemRow(
                feature_id="boundary",
                state="unchanged",
                row_revision=9_223_372_036_854_775_807,
                trip_card=None,
            ),
        )

    monkeypatch.setattr(features_mod.feature_repo, "get_service_feature_batch_items", _get_items)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        response = client.post(
            "/v1/features/batch",
            json={
                "items": [
                    {
                        "feature_id": "boundary",
                        "known_row_revision": revision,
                    }
                ]
            },
        )
        assert response.status_code == expected_status
        assert called is (expected_status == 200)
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_search_features_maps_page_and_requires_scope(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.infra.feature_repo import FeatureSearchPage, FeatureSearchRow

    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    async def _search(_session: Any, **_kw: Any) -> FeatureSearchPage:
        assert _kw["q"] == "경복궁"
        assert _kw["page_size"] == 50
        assert _kw["include_total"] is True
        assert isinstance(_kw["cursor_signing_key"], bytes)
        assert len(_kw["cursor_signing_key"]) >= 32
        return FeatureSearchPage(
            items=(
                FeatureSearchRow(
                    feature_id="f1",
                    kind="place",
                    name="경복궁",
                    category="01070100",
                    lon=126.977,
                    lat=37.5796,
                    marker_icon="monument",
                    marker_color="P-01",
                    score=1.0,
                    feature_uuid=_expected_uuid("f1"),
                ),
            ),
            total_count=1,
            next_cursor=None,
        )

    monkeypatch.setattr(features_mod.feature_repo, "search_features", _search)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/features/search",
            params={"q": "경복궁", "include_total": "true"},
        )
        assert r.status_code == 200
        body = r.json()
        # T-VN-32C 값 전환 — 검색 item feature_id 값은 UUID 정본.
        assert body["data"]["items"][0]["feature_id"] == _expected_uuid("f1")
        assert body["data"]["items"][0]["feature_uuid"] == _expected_uuid("f1")
        assert "status" not in body["data"]["items"][0]
        assert body["meta"]["page"] == {
            "page_size": 50,
            "next_cursor": None,
            "total": 1,
        }
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_search_features_omits_total_without_count_request(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.infra.feature_repo import FeatureSearchPage

    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    async def _search(_session: Any, **kwargs: Any) -> FeatureSearchPage:
        assert kwargs["include_total"] is False
        return FeatureSearchPage(items=(), total_count=None, next_cursor=None)

    monkeypatch.setattr(features_mod.feature_repo, "search_features", _search)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        response = client.get("/v1/features/search", params={"q": "경복궁"})
        assert response.status_code == 200
        assert response.json()["meta"]["page"]["total"] is None
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("error", "expected_code"),
    [
        (
            FeatureSearchCursorInvalidError("invalid"),
            "FEATURE_SEARCH_CURSOR_INVALID",
        ),
        (
            FeatureSearchCursorVersionUnsupportedError("unsupported"),
            "FEATURE_SEARCH_CURSOR_VERSION_UNSUPPORTED",
        ),
        (
            FeatureSearchCursorTamperedError("tampered"),
            "FEATURE_SEARCH_CURSOR_TAMPERED",
        ),
        (
            FeatureSearchCursorQueryMismatchError("mismatch"),
            "CURSOR_QUERY_MISMATCH",
        ),
    ],
)
def test_search_features_maps_typed_cursor_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected_code: str,
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    async def _search(_session: Any, **_kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(features_mod.feature_repo, "search_features", _search)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        response = client.get(
            "/v1/features/search",
            params={"q": "경복궁", "cursor": "opaque"},
        )
        assert response.status_code == 422
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["code"] == expected_code
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_search_features_rejects_partial_bbox(
    dbless_client: TestClient,
) -> None:
    # bbox는 4개(min_lon/min_lat/max_lon/max_lat) 모두 지정해야 한다 (T-214e).
    r = dbless_client.get(
        "/v1/features/search",
        params={"min_lon": 127, "min_lat": 37, "max_lon": 126},
    )
    assert r.status_code == 422
    assert "bbox" in r.json()["detail"]


@pytest.mark.unit
def test_search_features_rejects_missing_scope(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    async def _search(_session: Any, **_kw: Any) -> None:
        raise ValueError("q 또는 bbox 중 하나는 필요합니다")

    monkeypatch.setattr(features_mod.feature_repo, "search_features", _search)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session

    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get("/v1/features/search")
        assert r.status_code == 422
        assert "q 또는 bbox" in r.json()["detail"]
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_search_features_shows_parking_display_name(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """주차장 Feature는 "<이름> 주차장"으로 보이고, 순서·다른 분류 이름은 그대로다(436)."""
    from kortravelmap.infra.feature_repo import FeatureSearchPage, FeatureSearchRow

    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import features as features_mod

    def _row(feature_id: str, name: str, category: str) -> FeatureSearchRow:
        return FeatureSearchRow(
            feature_id=feature_id,
            kind="place",
            name=name,
            category=category,
            lon=128.84,
            lat=36.728,
            marker_icon=None,
            marker_color=None,
            score=1.0,
            rank=1,
            feature_uuid=_expected_uuid(feature_id),
        )

    async def _search(_session: Any, **_kw: Any) -> FeatureSearchPage:
        return FeatureSearchPage(
            items=(
                _row("heritage", "안동 도산서원", "01070300"),
                _row("parking", "도산서원", "06010000"),
                _row("named-parking", "소수서원 주차장", "06010000"),
            ),
            total_count=None,
            next_cursor=None,
        )

    monkeypatch.setattr(features_mod.feature_repo, "search_features", _search)

    async def _fake_session() -> AsyncIterator[Any]:
        yield object()

    client.app.dependency_overrides[get_session] = _fake_session
    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        response = client.get("/v1/features/search", params={"q": "도산서원"})
        assert response.status_code == 200
        names = [item["name"] for item in response.json()["data"]["items"]]
        assert names == ["안동 도산서원", "도산서원 주차장", "소수서원 주차장"]
    finally:
        client.app.dependency_overrides.clear()


@pytest.mark.unit
def test_public_feature_models_apply_parking_display_name() -> None:
    """공개 feature read 모델 네 개가 같은 표시 규칙을 쓴다(검색·bbox·상세·batch·주변)."""
    from datetime import UTC, datetime

    from kortravelmap.api.routers.features import (
        FeatureDetailResponse,
        FeatureSummary,
        FeatureTripCard,
        NearbyFeatureSummary,
    )

    common = {"feature_id": "f1", "kind": "place", "category": "06010000"}
    summary = FeatureSummary(**common, name="고씨굴", lon=128.53, lat=37.13)
    assert summary.name == "고씨굴 주차장"
    trip_card = FeatureTripCard.model_validate(
        {
            **common,
            "name": "고씨굴(강변)",
            "lon": 128.53,
            "lat": 37.13,
            "address": {},
            "marker_icon": None,
            "marker_color": None,
        }
    )
    assert trip_card.name == "고씨굴(강변) 주차장"
    nearby = NearbyFeatureSummary(
        **common, name="하회마을관광지", lon=128.53, lat=36.55, distance_m=12.0
    )
    assert nearby.name == "하회마을관광지 주차장"
    detail = FeatureDetailResponse(
        **common,
        name="도산서원",
        address={},
        detail={},
        urls={},
        row_revision=1,
        updated_at=datetime(2026, 11, 2, tzinfo=UTC),
    )
    assert detail.name == "도산서원 주차장"
    # 주차장이 아니면 이름을 건드리지 않는다.
    heritage = FeatureSummary(
        feature_id="f2", kind="place", category="01070300", name="도산서원", lon=1.0, lat=2.0
    )
    assert heritage.name == "도산서원"


@pytest.mark.unit
@pytest.mark.parametrize(("kind", "key"), [("place", "business_hours"), ("event", "opening_hours")])
def test_effective_hours_and_time_sensitive_etag(
    dbless_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    key: str,
) -> None:
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from kortravelmap.infra.admin_feature_repo import _override_payload_for_change

    from kortravelmap.api.routers import features

    old = {
        "open_now": False,
        "periods": [{"open": {"day": 5, "time": "2000"}, "close": {"day": 6, "time": "0200"}}],
    }
    row: dict[str, Any] = {
        "feature_id": "f1",
        "feature_uuid": _expected_uuid("f1"),
        "kind": kind,
        "name": "야간 개장",
        "category": "01020101",
        "lon": None,
        "lat": None,
        "address": {},
        "detail": {key: old},
        "urls": {},
        "legal_dong_code": None,
        "sido_code": None,
        "sigungu_code": None,
        "marker_icon": None,
        "marker_color": None,
        "row_revision": 1,
        "updated_at": "2026-12-18T00:00:00+09:00",
        "deleted_at": None,
    }
    _patch_resolved_identity(monkeypatch, feature_id="f1")
    _patch_feature_attributes(monkeypatch)
    monkeypatch.setattr(
        features.feature_repo, "get_public_feature_row", AsyncMock(return_value=row)
    )
    monkeypatch.setattr(
        features.curation_repo, "list_curation_items_by_feature_ids", AsyncMock(return_value={})
    )
    when = datetime(2026, 12, 18, 16, tzinfo=UTC)  # 토요일 01시
    monkeypatch.setattr(features, "kst_now", lambda: when)
    path = "/v1/features/f1"
    response = dbless_client.get(path)
    assert response.status_code == 200
    assert response.json()["data"]["detail"] == {key: old, "opening_status": "open"}
    assert row["detail"] == {key: old}
    assert response.headers["Cache-Control"] == "no-cache"
    headers = {"If-None-Match": response.headers["ETag"]}
    assert dbless_client.get(path, headers=headers).status_code == 304
    when = when.replace(hour=17)
    closed = dbless_client.get(path, headers=headers)
    assert closed.status_code == 200
    assert closed.headers["ETag"] != response.headers["ETag"]
    assert closed.json()["data"]["detail"]["opening_status"] == "closed"

    # 실제 운영자 입력 경계로 만든 휴무를 실효 열로 읽는다. 원천 스냅샷은 무시한다.
    when = when.replace(hour=16)
    values, _ = _override_payload_for_change(
        feature_id="f1",
        feature_uuid=_expected_uuid("f1"),
        kind=kind,
        payload={
            "detail": {
                key: {
                    **old,
                    "open_now": True,
                    "special_days": [{"date": "2026-12-19", "is_closed": True}],
                }
            }
        },
        include_required_create_fields=False,
    )
    row["detail"] = {key: values[f"{kind}.{key}"], "payload": {key: old}}
    assert dbless_client.get(path).json()["data"]["detail"] == {
        key: values[f"{kind}.{key}"],
        "opening_status": "closed",
    }
    row["detail"] = {key: {"periods": [{"open": {"day": 5, "time": "2000"}}]}}
    assert dbless_client.get(path).json()["data"]["detail"] == {
        **row["detail"],
        "opening_status": "unknown",
    }
    row["detail"] = {key: None}
    assert dbless_client.get(path).json()["data"]["detail"] == {key: None}


@pytest.mark.unit
def test_video_evidence_changes_public_detail_etag(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.api.routers import features as features_mod

    videos = [{"video_id": "a", "starts": ["00:03"]}]

    async def _row(*_args: Any) -> dict[str, Any]:
        return {
            "feature_id": "f1", "feature_uuid": _expected_uuid("f1"), "kind": "place",
            "name": "문암생태공원", "category": "01000000", "lon": 127.4, "lat": 36.6,
            "address": {}, "detail": {"place_kind": "youtube_place_candidate"},
            "urls": {}, "legal_dong_code": None, "sido_code": None, "sigungu_code": None,
            "marker_icon": "marker", "marker_color": "P-10", "row_revision": 1,
            "updated_at": "2026-12-02T00:00:00+09:00", "deleted_at": None,
        }

    async def _videos(*_args: Any) -> list[dict[str, Any]]:
        return videos

    async def _curations(_session: Any, **_kw: Any) -> dict[str, tuple[Any, ...]]:
        return {}

    _patch_resolved_identity(monkeypatch, feature_id="f1")
    _patch_feature_attributes(monkeypatch)
    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _row)
    monkeypatch.setattr(features_mod.feature_repo, "public_place_videos", _videos)
    monkeypatch.setattr(
        features_mod.curation_repo, "list_curation_items_by_feature_ids", _curations
    )
    _override_sessions(client)
    try:
        first = client.get("/v1/features/f1")
        assert first.json()["data"]["detail"]["videos"] == videos
        headers = {"If-None-Match": first.headers["ETag"]}
        assert client.get("/v1/features/f1", headers=headers).status_code == 304
        videos.append({"video_id": "b", "starts": []})
        latest = client.get("/v1/features/f1", headers=headers)
        assert latest.status_code == 200
        assert latest.json()["data"]["detail"]["videos"] == videos
    finally:
        client.app.dependency_overrides.clear()
