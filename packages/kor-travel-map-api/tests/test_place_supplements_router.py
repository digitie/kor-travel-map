"""장소 보조 자료의 공개 상세·경계·관리 조회. DB 없이 repo를 stub한다."""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kortravelmap.core.ids import feature_uuid_from_legacy
from kortravelmap.core.place_supplement_catalog import SUPPLEMENT_DATASETS
from kortravelmap.infra import feature_identity, place_supplement_repo
from kortravelmap.infra.place_supplement_repo import (
    PlaceBoundary,
    PlaceSupplement,
    SupplementDatasetCounts,
    SupplementRow,
)

from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.place_supplement_views import hidden_supplement_datasets
from kortravelmap.api.routers import features
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

_NOW = datetime(2027, 1, 2, 3, 0, tzinfo=UTC)
_SECRET = "place-supplement-admin-proxy-secret-0000000000000"
_FORECAST = PlaceSupplement(
    dataset_key="visitkorea_concentration",
    source_key="51130:가나관광지",
    title="가나관광지",
    payload={"forecast": [{"date": "2027-01-02", "rate": 71.89}]},
    reference_date=date(2027, 1, 2),
    source_url=None,
    refreshed_at=_NOW,
)


async def _fake_session() -> AsyncIterator[Any]:
    yield object()


@pytest.fixture(autouse=True)
def _fresh_switch(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("KOR_TRAVEL_MAP_SPOT100_ENABLED", raising=False)
    hidden_supplement_datasets.cache_clear()
    yield
    hidden_supplement_datasets.cache_clear()


def _app(**settings: Any) -> Any:
    app = create_app(
        ApiSettings(public_api_key_required=False, vworld_api_key=None, **settings)
    )
    app.dependency_overrides[get_session] = _fake_session
    app.dependency_overrides[get_read_snapshot_session] = _fake_session
    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(_app())


@pytest.fixture
def admin_client() -> TestClient:
    return TestClient(
        _app(admin_proxy_secret=_SECRET, service_token=None),
        client=("127.0.0.1", 50000),
        headers={
            "X-Kor-Travel-Map-Admin-Proxy-Secret": _SECRET,
            "X-Kor-Travel-Map-Actor": "admin:place-supplement-test",
        },
    )


def _patch_detail(
    monkeypatch: pytest.MonkeyPatch, rows: list[PlaceSupplement], *, kind: str = "place"
) -> list[Collection[str]]:
    calls: list[Collection[str]] = []

    async def _resolve(_session: Any, ref: str) -> feature_identity.FeatureIdentity:
        return feature_identity.FeatureIdentity(
            feature_id=ref, feature_uuid=str(feature_uuid_from_legacy(ref))
        )

    async def _row(_session: Any, _feature_id: str) -> dict[str, Any]:
        return {
            "feature_id": "f1",
            "feature_uuid": str(feature_uuid_from_legacy("f1")),
            "kind": kind,
            "name": "가나관광지",
            "category": "01040100",
            "lon": 127.0,
            "lat": 37.0,
            "address": {},
            "detail": {},
            "urls": {},
            "legal_dong_code": None,
            "sido_code": None,
            "sigungu_code": None,
            "marker_icon": None,
            "marker_color": None,
            "row_revision": 7,
            "updated_at": _NOW,
        }

    async def _none(*_args: Any, **_kwargs: Any) -> Any:
        return ()

    async def _curations(_session: Any, **_kwargs: Any) -> dict[str, Any]:
        return {}

    async def _supplements(
        _session: Any, _feature_id: str, *, today: date, hidden: Collection[str]
    ) -> list[PlaceSupplement]:
        calls.append(hidden)
        return rows

    monkeypatch.setattr(feature_identity, "resolve_feature_identity", _resolve)
    monkeypatch.setattr(features.feature_repo, "get_public_feature_row", _row)
    monkeypatch.setattr(features.place_attribute_repo, "list_feature_place_attributes", _none)
    monkeypatch.setattr(features.curation_repo, "list_curation_items_by_feature_ids", _curations)
    monkeypatch.setattr(features.place_gallery_repo, "list_place_gallery_images", _none)
    monkeypatch.setattr(features.place_supplement_repo, "list_place_supplements", _supplements)
    return calls


def test_detail_groups_supplements_with_source_and_forecast_notice(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _patch_detail(
        monkeypatch, [_FORECAST, replace(_FORECAST, dataset_key="zz_removed_dataset")]
    )
    response = client.get("/v1/features/f1")
    assert response.status_code == 200, response.text
    (group,) = response.json()["data"]["supplements"]
    assert group["dataset_key"] == "visitkorea_concentration"
    assert group["source_name"] == "한국관광공사"
    assert group["is_forecast"] is True
    assert group["is_truncated"] is False
    assert "예측" in group["notice"]
    assert group["items"] == [
        {
            "title": "가나관광지",
            "details": {"forecast": [{"date": "2027-01-02", "rate": 71.89}]},
            "url": None,
            "reference_date": "2027-01-02",
        }
    ]
    # 이용 조건을 확인하는 중인 자료는 기본이 감춤이다.
    assert calls == [("visitkorea_spot100",)]


def test_etag_changes_only_when_something_is_attached(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_detail(monkeypatch, [])
    plain = client.get("/v1/features/f1")
    assert plain.headers["ETag"] == '"7"'
    assert plain.json()["data"]["supplements"] == []
    _patch_detail(monkeypatch, [_FORECAST])
    first = client.get("/v1/features/f1").headers["ETag"]
    _patch_detail(monkeypatch, [replace(_FORECAST, payload={"forecast": []})])
    assert first != client.get("/v1/features/f1").headers["ETag"] != '"7"'


def test_other_kinds_do_not_read_supplements(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _patch_detail(monkeypatch, [_FORECAST], kind="event")
    assert client.get("/v1/features/f1").json()["data"]["supplements"] == []
    assert calls == []


def test_boundaries_return_geojson_with_the_reference_notice(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_detail(monkeypatch, [])
    geometry = {"type": "MultiPolygon", "coordinates": []}

    async def _boundaries(
        _session: Any, _feature_id: str
    ) -> tuple[list[PlaceBoundary], bool]:
        return [PlaceBoundary("k", "가나궁", {"is_buffer": True}, geometry, True, _NOW)], True

    monkeypatch.setattr(features.place_supplement_repo, "list_place_boundaries", _boundaries)
    data = client.get("/v1/features/f1/boundaries").json()["data"]
    assert data["source_name"] == "국가유산청"
    assert "참고용" in data["notice"]
    assert data["is_truncated"] is True
    assert data["refreshed_at"].startswith("2027-01-02T")
    assert data["items"] == [
        {
            "title": "가나궁",
            "details": {"is_buffer": True},
            "geometry": geometry,
            "is_simplified": True,
        }
    ]


def test_admin_lists_every_dataset_with_counts(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _counts(_session: Any) -> dict[str, SupplementDatasetCounts]:
        return {
            "datagokr_century_stores": SupplementDatasetCounts(
                "datagokr_century_stores", 3, 1, 2, 0, _NOW, None
            )
        }

    monkeypatch.setattr(place_supplement_repo, "supplement_dataset_counts", _counts)
    response = admin_client.get("/v1/admin/place-supplements")
    assert response.status_code == 200, response.text
    items = {item["dataset_key"]: item for item in response.json()["data"]["items"]}
    assert set(items) == set(SUPPLEMENT_DATASETS)
    stores = items["datagokr_century_stores"]
    assert (stores["attached"], stores["ambiguous"], stores["unattached"]) == (3, 1, 2)
    assert items["visitkorea_spot100"]["is_public"] is False
    assert items["visitkorea_concentration"]["attached"] == 0


def test_admin_rows_page_by_source_key(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    async def _rows(_session: Any, dataset_key: str, **kwargs: Any) -> list[SupplementRow]:
        seen.update(kwargs, dataset_key=dataset_key)
        return [
            SupplementRow(key, "가나", "unattached", "no_same_name", (), True, None, None)
            for key in ("a", "b")
        ]

    monkeypatch.setattr(place_supplement_repo, "list_supplement_rows", _rows)
    response = admin_client.get(
        "/v1/admin/place-supplements/datagokr_century_stores/rows",
        params={"state": "unattached", "page_size": 1, "cursor": "0"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["source_key"] for item in body["data"]["items"]] == ["a"]
    assert body["meta"]["page"]["next_cursor"] == "a"
    assert seen == {
        "dataset_key": "datagokr_century_stores",
        "state": "unattached",
        "after": "0",
        "limit": 2,
    }
    missing = admin_client.get("/v1/admin/place-supplements/nope/rows")
    assert missing.status_code == 404


def test_admin_list_requires_the_admin_proxy() -> None:
    client = TestClient(_app(admin_proxy_secret=_SECRET))
    assert client.get("/v1/admin/place-supplements").status_code in {401, 403}
