"""공개 상세의 관광사진 장소 이미지 투영과 ETag(ADR-130 결정 8).

갤러리 이미지는 Feature 밖 표에서 읽어 ``visitor_info.images`` 뒤에 잇는다. row_revision 없이
바뀌므로
갤러리가 있을 때만 ETag에 갤러리 digest를 섞는다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kortravelmap.infra.place_gallery_repo import PlaceGalleryImage, place_gallery_digest

from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.routers import features
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

_GALLERY = [
    PlaceGalleryImage(
        gallery_content_id="2541463",
        position=0,
        image_url="https://tong.visitkorea.or.kr/cms2/website/63/2541463.jpg",
        title="정림사지박물관",
        photographer="한국관광공사 김지호",
    )
]

_SOURCE_INFO: dict[str, Any] = {
    "source": "tourapi",
    "attribution": "한국관광공사",
    "usage_hours": "09:00~18:00",
    "images": [
        {
            "url": "http://tong.visitkorea.or.kr/a.jpg",
            "license": {
                "attribution": "한국관광공사",
                "kogl_type": 1,
                "label": "공공누리 제1유형(출처표시)",
                "derivatives_allowed": True,
                "commercial_allowed": True,
            },
        }
    ],
}


def _uuid(label: str) -> str:
    from kortravelmap.core.ids import feature_uuid_from_legacy

    return str(feature_uuid_from_legacy(label))


def _row(kind: str = "place", facility_info: dict[str, Any] | None = None) -> dict[str, Any]:
    detail: dict[str, Any] = {}
    if facility_info is not None:
        detail = {"place_kind": "tourapi_attraction", "facility_info": facility_info}
    return {
        "feature_id": "f1",
        "feature_uuid": _uuid("f1"),
        "kind": kind,
        "name": "정림사지박물관",
        "category": "01040100",
        "lon": 126.9135,
        "lat": 36.2789,
        "address": {},
        "detail": detail,
        "urls": {},
        "legal_dong_code": None,
        "sido_code": "44",
        "sigungu_code": "44760",
        "marker_icon": "star",
        "marker_color": "P-11",
        "row_revision": 7,
        "updated_at": "2026-11-29T00:00:00+09:00",
    }


async def _fake_session() -> AsyncIterator[Any]:
    yield object()


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    app.dependency_overrides[get_session] = _fake_session
    app.dependency_overrides[get_read_snapshot_session] = _fake_session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _patch(
    monkeypatch: pytest.MonkeyPatch, row: dict[str, Any], gallery: list[PlaceGalleryImage]
) -> list[str]:
    from kortravelmap.infra import feature_identity

    reads: list[str] = []

    async def _resolve(_session: Any, ref: str) -> feature_identity.FeatureIdentity:
        return feature_identity.FeatureIdentity(feature_id=ref, feature_uuid=_uuid(ref))

    async def _get_row(_session: Any, _feature_id: str) -> dict[str, Any]:
        return row

    async def _none(*_args: Any, **_kwargs: Any) -> Any:
        return ()

    async def _curations(_session: Any, **_kwargs: Any) -> dict[str, Any]:
        return {}

    async def _gallery(_session: Any, feature_id: str) -> list[PlaceGalleryImage]:
        reads.append(feature_id)
        return gallery

    monkeypatch.setattr(feature_identity, "resolve_feature_identity", _resolve)
    monkeypatch.setattr(features.feature_repo, "get_public_feature_row", _get_row)
    monkeypatch.setattr(features.place_attribute_repo, "list_feature_place_attributes", _none)
    monkeypatch.setattr(features.curation_repo, "list_curation_items_by_feature_ids", _curations)
    monkeypatch.setattr(features.place_gallery_repo, "list_place_gallery_images", _gallery)
    return reads


def test_gallery_images_follow_the_source_images(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, _row(facility_info={"visitor_info": _SOURCE_INFO}), _GALLERY)
    response = client.get("/v1/features/f1")
    assert response.status_code == 200, response.text
    info = response.json()["data"]["visitor_info"]
    assert info["source"] == "tourapi"
    assert info["usage_hours"] == "09:00~18:00"
    assert [image["url"] for image in info["images"]] == [
        "http://tong.visitkorea.or.kr/a.jpg",
        _GALLERY[0].image_url,
    ]
    gallery = info["images"][1]
    assert gallery["caption"] == "정림사지박물관"
    assert gallery["thumbnail_url"] is None
    assert gallery["license"] == {
        "attribution": "한국관광공사 (김지호)",
        "kogl_type": 1,
        "label": "공공누리 제1유형(출처표시)",
        "derivatives_allowed": True,
        "commercial_allowed": True,
    }


def test_place_without_source_info_gets_gallery_only_info(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, _row(), _GALLERY)
    info = client.get("/v1/features/f1").json()["data"]["visitor_info"]
    assert info["source"] == "tourapi_photo_gallery"
    assert info["attribution"] == "한국관광공사 관광사진 갤러리"
    assert [image["url"] for image in info["images"]] == [_GALLERY[0].image_url]


def test_etag_mixes_the_gallery_digest_only_when_there_are_images(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, _row(), [])
    plain = client.get("/v1/features/f1")
    assert plain.headers["ETag"] == '"7"'
    assert plain.json()["data"]["visitor_info"] is None

    _patch(monkeypatch, _row(), _GALLERY)
    with_gallery = client.get("/v1/features/f1")
    expected = features._gallery_digest(None, place_gallery_digest(_GALLERY))
    assert with_gallery.headers["ETag"] == f'"7-{expected}"'
    # 갤러리가 생기기 전 캐시는 더 이상 맞지 않는다.
    assert client.get("/v1/features/f1", headers={"If-None-Match": '"7"'}).status_code == 200
    cached = client.get("/v1/features/f1", headers={"If-None-Match": f'"7-{expected}"'})
    assert cached.status_code == 304


def test_non_place_does_not_read_the_gallery(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _patch(monkeypatch, _row(kind="event"), _GALLERY)
    response = client.get("/v1/features/f1")
    assert response.status_code == 200, response.text
    assert reads == []
    assert response.json()["data"]["visitor_info"] is None


def test_malformed_stored_gallery_row_is_dropped_not_500() -> None:
    bad = PlaceGalleryImage(
        gallery_content_id="x", position=0, image_url="ftp://nope", title="t", photographer=None
    )
    info = features._visitor_info_with_gallery(None, [bad, *_GALLERY])
    assert info is not None
    assert [image.url for image in info.images] == [_GALLERY[0].image_url]


def test_gallery_digest_changes_with_content() -> None:
    first = place_gallery_digest(_GALLERY)
    assert first is not None
    assert len(first) == 16
    moved = [
        PlaceGalleryImage(
            gallery_content_id="2541463",
            position=0,
            image_url=_GALLERY[0].image_url,
            title="정림사지박물관",
            photographer="라이브스튜디오",
        )
    ]
    assert place_gallery_digest(moved) != first
    assert place_gallery_digest([]) is None
    assert features._gallery_digest("abc", None) == "abc"
