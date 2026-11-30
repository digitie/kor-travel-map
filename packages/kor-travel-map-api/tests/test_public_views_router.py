"""``/v1/public/*`` 공개 view 라우터 단위 테스트 (T-222b)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kortravelmap.infra import public_views_repo

from kortravelmap.api.app import create_app
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

_KST = timezone(timedelta(hours=9))
_UPDATED = datetime(2026, 6, 12, 9, 0, tzinfo=_KST)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(ApiSettings()))


async def _fake_session() -> AsyncIterator[Any]:
    yield object()


def _expected_uuid(feature_id: str) -> str:
    """결정적 mock uuid — 테스트 편의 규약이지 저장 계약(0083 비파생 v7)이 아니다."""
    from kortravelmap.core.ids import feature_uuid_from_legacy

    return str(feature_uuid_from_legacy(feature_id))


def _beach_row() -> public_views_repo.PublicBeachRow:
    return public_views_repo.PublicBeachRow(
        feature_id="f_beach_1",
        feature_uuid=_expected_uuid("f_beach_1"),
        display_name="광안리 해수욕장",
        lon=129.118,
        lat=35.155,
        sido_code="26",
        sigungu_code="26110",
        legal_dong_code="2611010100",
        address={"road": "부산광역시 수영구 광안해변로", "legal": "부산 수영구 광안동"},
        detail={
            "place_kind": "beach",
            "phones": ["051-000-0000"],
            "facility_info": {
                "beach_kind": "일반",
                "beach_width_m": "25",
                "beach_length_m": 1400,
                "beach_material": "모래",
                "image_url": "https://example.test/beach.jpg",
            },
        },
        urls={"homepage": "https://example.test/beach"},
        source_raw_data={"beach_kind": "일반"},
        marker_icon="beach",
        marker_color="P-07",
        source_providers=("python-khoa-api",),
        updated_at=_UPDATED,
    )


def _festival_row() -> public_views_repo.PublicFestivalRow:
    return public_views_repo.PublicFestivalRow(
        feature_id="f_festival_1",
        feature_uuid=_expected_uuid("f_festival_1"),
        festival_name="미래 봄꽃 축제",
        lon=126.9239,
        lat=37.5263,
        sido_code="11",
        sigungu_code="11560",
        legal_dong_code="1156010100",
        address={"road": "서울특별시 영등포구 여의공원로 120", "legal": "서울 영등포구"},
        detail={
            "event_kind": "festival",
            "starts_on": "2099-05-02",
            "ends_on": "2099-05-05",
            "venue_name": "여의도공원",
            "tel": "02-000-0000",
            "payload": {"organizer_name": "영등포구청", "provider_org_name": "서울시"},
        },
        urls={"homepage": "https://example.test/festival"},
        source_raw_data={
            "fstvl_co": "축제 상세",
            "auspc_instt_nm": "주최기관",
            "suprt_instt_nm": "후원기관",
            "reference_date": "2099-04-01",
        },
        marker_icon="star",
        marker_color="P-11",
        source_providers=("data.go.kr-standard",),
        updated_at=_UPDATED,
    )


def test_public_view_routes_mounted_in_openapi(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert "/v1/public/beaches" in spec["paths"]
    assert "/v1/public/beaches/map-markers" in spec["paths"]
    assert "/v1/public/beaches/{feature_id}" in spec["paths"]
    assert "/v1/public/festivals/monthly" in spec["paths"]
    assert "/v1/public/festivals/map-markers" in spec["paths"]
    assert "/v1/public/festivals/{feature_id}" in spec["paths"]
    schemas = spec["components"]["schemas"]
    assert "BeachPublicView" in schemas
    assert "FestivalPublicView" in schemas
    assert "PublicFestivalMonthlyResponse" in schemas


def test_public_view_routes_disabled_with_features_gate() -> None:
    disabled = TestClient(create_app(ApiSettings(features_routes_enabled=False)))
    assert disabled.get("/v1/public/beaches").status_code == 404
    assert disabled.get("/v1/public/festivals/monthly").status_code == 404


def test_list_public_beaches_maps_page(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import public_views as public_views_mod

    async def _list(_session: Any, **kwargs: Any) -> public_views_repo.PublicBeachPage:
        assert kwargs["sido_code"] == "26"
        assert kwargs["page_size"] == 10
        return public_views_repo.PublicBeachPage(items=(_beach_row(),), next_cursor="n")

    monkeypatch.setattr(
        public_views_mod.public_views_repo,
        "list_public_beaches",
        _list,
    )
    client.app.dependency_overrides[get_session] = _fake_session
    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        # T-VN-07: 제거된 no-op 옵션(include_forecast)을 옛 caller가 보내도 FastAPI가
        # 미지 파라미터를 무시해 정상 200이어야 한다(no 500).
        r = client.get(
            "/v1/public/beaches",
            params={"sido_code": "26", "page_size": 10, "include_forecast": "true"},
        )
        assert r.status_code == 200
        body = r.json()
        item = body["data"]["items"][0]
        # T-VN-32C 값 전환 — 응답 feature_id 값은 stub row의 UUID 정본이고,
        # next_cursor는 repo가 치환 전 legacy 축으로 encode한 값 그대로다.
        assert item["feature_id"] == _expected_uuid("f_beach_1")
        assert item["road_address"] == "부산광역시 수영구 광안해변로"
        assert item["beach_width_m"] == 25.0
        assert item["beach_length_m"] == 1400.0
        assert item["source_providers"] == ["python-khoa-api"]
        # 응답 필드는 옵션 제거 뒤에도 모델 기본값(null/[])으로 유지된다(구현 시 재도입).
        assert item["latest_water_quality"] is None
        assert item["upcoming_index_forecasts"] == []
        assert body["meta"]["page"] == {
            "page_size": 10,
            "next_cursor": "n",
            "total": None,
        }
    finally:
        client.app.dependency_overrides.clear()


def test_openapi_drops_beach_noop_quality_forecast_options(client: TestClient) -> None:
    # T-VN-07 (D-9-6) — 아무 동작 없던 include_quality/include_forecast 옵션을
    # OpenAPI route 서명에서 제거한다. 응답 필드는 구현 시점 재도입을 위해 유지한다.
    spec = client.get("/openapi.json").json()
    for path in ("/v1/public/beaches", "/v1/public/beaches/{feature_id}"):
        params = spec["paths"][path]["get"].get("parameters", [])
        names = {parameter["name"] for parameter in params}
        assert "include_quality" not in names, path
        assert "include_forecast" not in names, path
    beach_properties = spec["components"]["schemas"]["BeachPublicView"]["properties"]
    assert "latest_water_quality" in beach_properties
    assert "upcoming_index_forecasts" in beach_properties


def test_public_beach_markers_reject_partial_bbox(client: TestClient) -> None:
    r = client.get("/v1/public/beaches/map-markers", params={"min_lon": 126})
    assert r.status_code == 422
    assert "bbox" in r.json()["detail"]


def test_public_festival_monthly_maps_items_and_months(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import public_views as public_views_mod

    async def _monthly(
        _session: Any,
        **kwargs: Any,
    ) -> public_views_repo.PublicFestivalPage:
        assert kwargs["month_start"] == date(2099, 5, 1)
        assert kwargs["month_end"] == date(2099, 5, 31)
        assert kwargs["include_months"] is True
        return public_views_repo.PublicFestivalPage(
            items=(_festival_row(),),
            months=(
                public_views_repo.PublicFestivalMonthSummary(
                    year=2099, month=4, count=1
                ),
                public_views_repo.PublicFestivalMonthSummary(
                    year=2099, month=5, count=2
                ),
            ),
            next_cursor=None,
        )

    monkeypatch.setattr(
        public_views_mod.public_views_repo,
        "list_public_festivals_monthly",
        _monthly,
    )
    client.app.dependency_overrides[get_session] = _fake_session
    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/public/festivals/monthly",
            params={"year": 2099, "month": 5, "page_size": 12},
        )
        assert r.status_code == 200
        body = r.json()
        item = body["data"]["items"][0]
        # T-VN-32C 값 전환 — 응답 feature_id 값은 stub row의 UUID 정본.
        assert item["feature_id"] == _expected_uuid("f_festival_1")
        assert item["festival_name"] == "미래 봄꽃 축제"
        assert item["event_status"] == "scheduled"
        assert item["festival_content"] == "축제 상세"
        assert item["organizer_name"] == "영등포구청"
        assert item["auspc_instt_name"] == "주최기관"
        assert item["reference_date"] == "2099-04-01"
        assert body["data"]["months"] == [
            {"year": 2099, "month": 4, "count": 1},
            {"year": 2099, "month": 5, "count": 2},
        ]
    finally:
        client.app.dependency_overrides.clear()


def test_get_public_festival_404(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import public_views as public_views_mod

    async def _missing(_session: Any, *, feature_id: str) -> None:
        assert feature_id == _expected_uuid("missing")
        return

    monkeypatch.setattr(public_views_mod.public_views_repo, "get_public_festival", _missing)
    client.app.dependency_overrides[get_session] = _fake_session
    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get("/v1/public/festivals/missing")
        assert r.status_code == 404
    finally:
        client.app.dependency_overrides.clear()


def test_public_festival_monthly_rejects_partial_bbox(client: TestClient) -> None:
    r = client.get(
        "/v1/public/festivals/monthly",
        params={"year": 2099, "month": 5, "min_lon": 128.8, "min_lat": 37.7},
    )
    assert r.status_code == 422
    assert "bbox" in r.json()["detail"]


def test_public_festival_monthly_passes_bbox_to_repo(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.api.db import get_read_snapshot_session, get_session
    from kortravelmap.api.routers import public_views as public_views_mod

    seen: dict[str, Any] = {}

    async def _monthly(
        _session: Any,
        **kwargs: Any,
    ) -> public_views_repo.PublicFestivalPage:
        seen.update(kwargs)
        return public_views_repo.PublicFestivalPage(items=(), months=(), next_cursor=None)

    monkeypatch.setattr(
        public_views_mod.public_views_repo,
        "list_public_festivals_monthly",
        _monthly,
    )
    client.app.dependency_overrides[get_session] = _fake_session
    client.app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        r = client.get(
            "/v1/public/festivals/monthly",
            params={
                "year": 2099,
                "month": 12,
                "sido_code": "51",
                "min_lon": 128.8,
                "min_lat": 37.7,
                "max_lon": 129.0,
                "max_lat": 37.9,
            },
        )
        assert r.status_code == 200
        assert (seen["min_lon"], seen["min_lat"], seen["max_lon"], seen["max_lat"]) == (
            128.8,
            37.7,
            129.0,
            37.9,
        )
        assert seen["sido_code"] == "51"
    finally:
        client.app.dependency_overrides.clear()


def _typed_beach_row(facility_extra: dict[str, Any], phones: list[str]) -> Any:
    from dataclasses import replace

    return replace(
        _beach_row(),
        detail={
            "place_kind": "beach",
            "phones": phones,
            "facility_info": {
                **facility_extra,
                "visitor_info": {
                    "source": "mof_beach",
                    "attribution": "해양수산부",
                    "beach": {
                        "characteristics": "모래",
                        "width_m": 60.0,
                        "length_m": 1800.0,
                        "related_site_name": "솔향강릉",
                        "related_site_url": "http://www.gn.go.kr/tour/",
                        "emergency_contact": "강릉시보건소(033-660-7500)",
                    },
                },
            },
        },
        urls={},
        source_raw_data={},
    )


def test_beach_view_reads_typed_mof_beach_profile() -> None:
    """ADR-129 — 평면 값이 없으면 typed ``visitor_info.beach``가 채운다."""
    from kortravelmap.api.routers.public_views import _beach_view

    view = _beach_view(_typed_beach_row({}, []))
    assert view.beach_kind == "모래"
    assert view.beach_width_m == 60.0
    assert view.beach_length_m == 1800.0
    assert view.emergency_contact == "강릉시보건소(033-660-7500)"
    assert view.related_site_name == "솔향강릉"
    assert view.related_site_url == "http://www.gn.go.kr/tour/"
    assert view.homepage_url is None


def test_beach_view_operator_override_beats_typed_source_values() -> None:
    """운영자 override 자리(평면 ``facility_info``·``phones``)가 원천 묶음보다 먼저다."""
    from kortravelmap.api.routers.public_views import _beach_view

    view = _beach_view(
        _typed_beach_row(
            {"beach_kind": "자갈", "beach_width_m": 75, "beach_length_m": "2,000m"},
            ["033-111-2222"],
        )
    )
    assert view.beach_kind == "자갈"
    assert view.beach_width_m == 75.0
    assert view.beach_length_m == 2000.0
    assert view.emergency_contact == "033-111-2222"
    # 평면 대응이 없는 관련 사이트는 원천 값 그대로.
    assert view.related_site_url == "http://www.gn.go.kr/tour/"


def test_beach_view_without_profile_keeps_legacy_fallbacks() -> None:
    from kortravelmap.api.routers.public_views import _beach_view

    view = _beach_view(_beach_row())
    assert view.beach_kind == "일반"
    assert view.emergency_contact == "051-000-0000"
    assert view.related_site_url is None


def _mof_row_from_converter(**source: Any) -> public_views_repo.PublicBeachRow:
    """해양수산부 변환기가 실제로 만든 저장값(detail)·원문(raw)으로 공개 row를 만든다."""
    import asyncio
    from dataclasses import dataclass, field, replace

    from kortravelmap.providers.khoa import (
        DATASET_KEY_BEACHES,
        KHOA_PROVIDER_NAME,
        beaches_to_bundles,
    )

    @dataclass(frozen=True)
    class _Beach:
        name: str = "경포"
        sido_name: str = "강원특별자치도"
        gugun_name: str | None = "강릉시"
        latitude: float | None = 37.8055
        longitude: float | None = 128.9071
        beach_kind: str | None = None
        image_url: str | None = None
        beach_width_m: float | None = None
        beach_length_m: float | None = None
        link_url: str | None = None
        link_name: str | None = None
        emergency_contact: str | None = None
        raw: Any = field(default_factory=dict)

    [bundle] = asyncio.run(beaches_to_bundles([_Beach(**source)], fetched_at=_UPDATED))
    assert bundle.feature.detail is not None
    # 저장·조회 모양 그대로(JSON 직렬화) — 공개 projection의 ``detail``이 이 값이다.
    stored = bundle.feature.detail.model_dump(mode="json")
    return replace(
        _beach_row(),
        display_name=bundle.feature.name,
        detail={"place_kind": stored["place_kind"], "facility_info": stored["facility_info"]},
        urls={},
        source_raw_data=dict(bundle.source_record.raw_data),
        source_provider=KHOA_PROVIDER_NAME,
        source_dataset_key=DATASET_KEY_BEACHES,
    )


def test_mof_beach_view_does_not_revive_placeholders_from_raw() -> None:
    """리뷰(중간): 변환기가 거른 "없음"·0.0이 대표 원천 원문 대체 조회로 되살아나지 않는다.

    원문은 원천 값 그대로 남는다(``raw_data``) — 그래서 대표가 해양수산부면 원문을 읽지 않는다.
    """
    from kortravelmap.api.routers.public_views import _beach_view

    row = _mof_row_from_converter(
        beach_kind="없음",
        beach_width_m=0.0,
        beach_length_m=0.0,
        emergency_contact="없음",
        link_url="없음",
        link_name="없음",
    )
    # 원문에는 원천 값이 그대로 있다(고정 — 이 값이 되살아나던 경로).
    assert row.source_raw_data["beach_kind"] == "없음"
    assert row.source_raw_data["beach_width_m"] == 0.0
    assert row.source_raw_data["beach_length_m"] == 0.0
    assert row.source_raw_data["emergency_contact"] == "없음"
    assert "visitor_info" not in row.detail["facility_info"]  # 거르고 나면 담을 것이 없다
    view = _beach_view(row)
    assert view.display_name == "경포해수욕장"
    assert view.beach_kind is None
    assert view.beach_width_m is None
    assert view.beach_length_m is None
    assert view.emergency_contact is None
    assert view.related_site_name is None
    assert view.related_site_url is None


def test_mof_beach_view_reads_converter_values() -> None:
    from kortravelmap.api.routers.public_views import _beach_view

    view = _beach_view(
        _mof_row_from_converter(
            beach_kind="모래",
            beach_width_m=60.0,
            beach_length_m=1800.0,
            emergency_contact="강릉시보건소(033-660-7500)",
            link_url="http://www.gn.go.kr/tour/",
            link_name="솔향강릉",
        )
    )
    assert (view.beach_kind, view.beach_width_m, view.beach_length_m) == ("모래", 60.0, 1800.0)
    assert view.emergency_contact == "강릉시보건소(033-660-7500)"
    assert (view.related_site_name, view.related_site_url) == (
        "솔향강릉",
        "http://www.gn.go.kr/tour/",
    )


def test_non_mof_representative_keeps_raw_fallback() -> None:
    """대표가 다른 원천이면(옛 모양 원문) 원문 대체 조회는 종전대로다."""
    from dataclasses import replace

    from kortravelmap.api.routers.public_views import _beach_view

    row = replace(
        _beach_row(),
        detail={"place_kind": "beach", "facility_info": {}},
        source_raw_data={"beachWid": "35", "emergency_contact": "051-111-1111"},
        source_provider="python-visitkorea-api",
        source_dataset_key="tourapi_attractions",
    )
    view = _beach_view(row)
    assert view.beach_width_m == 35.0
    assert view.emergency_contact == "051-111-1111"
