"""공개 상세의 보조 안내(ADR-131·ADR-133) — 판별 union 목록·라이선스·ETag·kill switch."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Iterator
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kortravelmap.core.ids import feature_uuid_from_legacy
from kortravelmap.dto import (
    KST,
    PlaceVisitorSupplement,
    ProviderVisitorSupplement,
    WikipediaVisitorSupplement,
)
from kortravelmap.infra.wikipedia_repo import WikipediaSupplementRead
from kortravelmap.providers.wikipedia import build_wikipedia_supplement
from pydantic import TypeAdapter, ValidationError

from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.routers import features as features_mod
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

_SUPPLEMENT = build_wikipedia_supplement(
    title="숭례문",
    qid="Q465345",
    revision_id=42513622,
    revision_timestamp=datetime(2026, 11, 20, 9, 0, tzinfo=KST),
    source_url="https://ko.wikipedia.org/wiki/%EC%88%AD%EB%A1%80%EB%AC%B8",
    extract="숭례문(崇禮門)은 대한민국의 서울특별시에 있는 건축물로 ...",
    retrieved_at=datetime(2026, 11, 29, 18, 0, tzinfo=KST),
)
assert _SUPPLEMENT is not None
_DIGEST = "0123456789abcdef"


def canonical_ref(ref: str) -> str:
    """conftest echo resolver와 같은 사상(legacy 참조 → 결정적 uuid)."""
    return str(feature_uuid_from_legacy(ref))


async def _fake_session() -> AsyncIterator[Any]:
    yield object()


def _row(kind: str = "place") -> dict[str, Any]:
    return {
        "feature_id": "f1",
        "feature_uuid": canonical_ref("f1"),
        "kind": kind,
        "name": "숭례문",
        "category": "01000000",
        "lon": 126.975,
        "lat": 37.56,
        "address": {},
        "detail": {"facility_info": {}},
        "urls": {},
        "legal_dong_code": None,
        "sido_code": "11",
        "sigungu_code": "11140",
        "marker_icon": "star",
        "marker_color": "P-11",
        "row_revision": 7,
        "updated_at": "2026-11-29T00:00:00+09:00",
    }


def _client(monkeypatch: pytest.MonkeyPatch, *, kind: str = "place") -> Iterator[TestClient]:
    app = create_app(ApiSettings(public_api_key_required=False, vworld_api_key=None))
    app.dependency_overrides[get_session] = _fake_session
    app.dependency_overrides[get_read_snapshot_session] = _fake_session

    async def _feature_row(_session: Any, _feature_id: str) -> dict[str, Any]:
        return _row(kind)

    async def _curations(_session: Any, **_kwargs: Any) -> dict[str, tuple[Any, ...]]:
        return {}

    async def _attributes(_session: Any, _feature_id: str, *, public_only: bool) -> tuple[()]:
        return ()

    async def _gallery(_session: Any, _feature_id: str) -> list[Any]:
        # 관광사진 갤러리 표(ADR-130)도 place 상세가 읽는다 — 이 시험은 갤러리 없음으로 둔다.
        return []

    monkeypatch.setattr(features_mod.feature_repo, "get_public_feature_row", _feature_row)
    monkeypatch.setattr(features_mod.place_gallery_repo, "list_place_gallery_images", _gallery)

    async def _supplements(_session: Any, _feature_id: str, **_kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(
        features_mod.place_supplement_repo, "list_place_supplements", _supplements
    )
    monkeypatch.setattr(
        features_mod.curation_repo, "list_curation_items_by_feature_ids", _curations
    )
    monkeypatch.setattr(
        features_mod.place_attribute_repo, "list_feature_place_attributes", _attributes
    )
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    async def _read(_session: Any, feature_id: str) -> WikipediaSupplementRead:
        calls.append(feature_id)
        assert _SUPPLEMENT is not None
        return WikipediaSupplementRead(supplement=_SUPPLEMENT, digest=_DIGEST)

    monkeypatch.setattr(features_mod.wikipedia_repo, "read_wikipedia_supplement", _read)
    return calls


def test_detail_carries_supplement_beside_visitor_info(
    monkeypatch: pytest.MonkeyPatch, stored: list[str]
) -> None:
    client = next(_client(monkeypatch))

    response = client.get("/v1/features/f1")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["visitor_info"] is None  # 원천 방문 안내는 건드리지 않는다
    (supplement,) = data["visitor_info_supplements"]
    assert supplement["source"] == "wikipedia"
    assert supplement["title"] == "숭례문"
    assert supplement["attribution"] == "위키백과 '숭례문' 문서 도입부 발췌(평문) · CC BY-SA 4.0"
    assert supplement["revision_url"] == "https://ko.wikipedia.org/w/index.php?oldid=42513622"
    assert supplement["revision_timestamp"] == "2026-11-20T09:00:00+09:00"
    assert supplement["license"] == {
        "kind": "cc_by_sa_4_0",
        "name": "CC BY-SA 4.0",
        "url": "https://creativecommons.org/licenses/by-sa/4.0/deed.ko",
        "attribution_required": True,
        "share_alike": True,
        "derivatives_allowed": True,
        "commercial_allowed": True,
    }
    assert stored == [canonical_ref("f1")]
    # 보조 안내 판이 ETag에 섞인다(row_revision 없이 바뀌므로).
    digest = hashlib.sha256(f"|{_DIGEST}".encode()).hexdigest()[:16]
    etag = f'"7-{digest}"'
    assert response.headers["ETag"] == etag
    assert client.get("/v1/features/f1", headers={"If-None-Match": etag}).status_code == 304
    assert client.get("/v1/features/f1", headers={"If-None-Match": '"7"'}).status_code == 200


def test_kill_switch_hides_supplement_and_restores_revision_etag(
    monkeypatch: pytest.MonkeyPatch, stored: list[str]
) -> None:
    client = next(_client(monkeypatch))
    client.app.state.wikipedia_enabled = False  # type: ignore[attr-defined]

    response = client.get("/v1/features/f1")

    assert response.status_code == 200
    assert response.json()["data"]["visitor_info_supplements"] == []
    assert response.headers["ETag"] == '"7"'
    assert stored == []  # 꺼지면 표를 읽지도 않는다


def test_kill_switch_env_is_read_when_lifespan_did_not_run(
    monkeypatch: pytest.MonkeyPatch, stored: list[str]
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED", "false")
    client = next(_client(monkeypatch))

    response = client.get("/v1/features/f1")

    assert response.json()["data"]["visitor_info_supplements"] == []
    assert stored == []


def test_non_place_does_not_read_supplement(
    monkeypatch: pytest.MonkeyPatch, stored: list[str]
) -> None:
    client = next(_client(monkeypatch, kind="area"))

    response = client.get("/v1/features/f1")

    assert response.status_code == 200
    assert response.json()["data"]["visitor_info_supplements"] == []
    assert stored == []


def test_openapi_exposes_source_discriminated_union_and_text_license() -> None:
    """M-6: 목록 항목은 ``source`` 판별 union — 위키백과와 provider 원천(ADR-133 결정 3)."""
    schema = features_mod.FeatureDetailResponse.model_json_schema()
    prop = schema["properties"]["visitor_info_supplements"]
    items = prop["items"]
    assert items["discriminator"]["propertyName"] == "source"
    assert set(items["discriminator"]["mapping"]) == {"wikipedia", "provider"}
    refs = {entry["$ref"].rsplit("/", 1)[-1] for entry in items["oneOf"]}
    assert refs == {"WikipediaVisitorSupplement", "ProviderVisitorSupplement"}
    wikipedia = schema["$defs"]["WikipediaVisitorSupplement"]
    assert wikipedia["properties"]["license"]["$ref"].endswith("TextContentLicense")
    assert "revision_timestamp" in wikipedia["required"]
    assert wikipedia["properties"]["source_url"]["pattern"] == r"^https://ko\.wikipedia\.org/\S+$"
    provider = schema["$defs"]["ProviderVisitorSupplement"]
    assert provider["properties"]["visitor_info"]["$ref"].endswith("PlaceVisitorInfo")
    kind = schema["$defs"]["TextContentLicense"]["properties"]["kind"]
    # 값이 하나뿐인 Literal은 pydantic이 const로 낸다(값이 늘면 enum이 된다).
    assert kind.get("const") == "cc_by_sa_4_0" or kind.get("enum") == ["cc_by_sa_4_0"]


def test_provider_supplement_item_round_trips_in_the_union() -> None:
    """provider 원천 항목도 같은 목록 모양으로 읽힌다."""
    adapter = TypeAdapter(list[PlaceVisitorSupplement])
    assert _SUPPLEMENT is not None
    items = adapter.validate_python(
        [
            _SUPPLEMENT.model_dump(mode="json"),
            {
                "source": "provider",
                "visitor_info": {"source": "krheritage", "attribution": "국가유산청"},
            },
        ]
    )
    assert isinstance(items[0], WikipediaVisitorSupplement)
    assert isinstance(items[1], ProviderVisitorSupplement)
    assert items[1].visitor_info.attribution == "국가유산청"
    with pytest.raises(ValidationError, match="does not match any of the expected tags"):
        adapter.validate_python([{"source": "unknown"}])


_SECONDARY_DIGEST = "fedcba9876543210"


def _secondary_read(*infos: dict[str, Any]) -> Any:
    from kortravelmap.dto import PlaceVisitorInfo
    from kortravelmap.infra.secondary_visitor_repo import (
        SecondaryVisitorInfo,
        SecondaryVisitorInfoRead,
    )

    return SecondaryVisitorInfoRead(
        items=tuple(
            SecondaryVisitorInfo(
                source_entity_key=f"entity-{index}",
                dataset_key=f"dataset-{index}",
                visitor_info=PlaceVisitorInfo.model_validate(info),
            )
            for index, info in enumerate(infos)
        ),
        digest=_SECONDARY_DIGEST if infos else None,
    )


def _stub_secondary(monkeypatch: pytest.MonkeyPatch, read: Any) -> list[str]:
    calls: list[str] = []

    async def _read(_session: Any, feature_id: str) -> Any:
        calls.append(feature_id)
        return read

    monkeypatch.setattr(features_mod.secondary_visitor_repo, "read_secondary_visitor_info", _read)
    return calls


def test_provider_supplements_follow_wikipedia_and_mix_etag(
    monkeypatch: pytest.MonkeyPatch, stored: list[str]
) -> None:
    """보조 원천 방문 안내(ADR-133 결정 3) — 위키백과 뒤에 provider 항목, 판이 ETag에 섞인다."""
    calls = _stub_secondary(
        monkeypatch,
        _secondary_read(
            {"source": "tourapi", "attribution": "한국관광공사", "description": "경포대 앞 백사장"}
        ),
    )
    client = next(_client(monkeypatch))

    response = client.get("/v1/features/f1")

    assert response.status_code == 200, response.text
    wikipedia, provider = response.json()["data"]["visitor_info_supplements"]
    assert wikipedia["source"] == "wikipedia"
    assert provider == {
        "source": "provider",
        "visitor_info": {
            **provider["visitor_info"],
            "source": "tourapi",
            "attribution": "한국관광공사",
            "description": "경포대 앞 백사장",
        },
    }
    assert calls == [canonical_ref("f1")]
    first = hashlib.sha256(f"|{_DIGEST}".encode()).hexdigest()[:16]
    digest = hashlib.sha256(f"{first}|{_SECONDARY_DIGEST}".encode()).hexdigest()[:16]
    assert response.headers["ETag"] == f'"7-{digest}"'


def test_no_provider_supplement_keeps_the_etag(
    monkeypatch: pytest.MonkeyPatch, stored: list[str]
) -> None:
    _stub_secondary(monkeypatch, _secondary_read())
    client = next(_client(monkeypatch))
    client.app.state.wikipedia_enabled = False  # type: ignore[attr-defined]

    response = client.get("/v1/features/f1")

    assert response.json()["data"]["visitor_info_supplements"] == []
    assert response.headers["ETag"] == '"7"'


def test_provider_supplement_without_any_guidance_is_dropped(
    monkeypatch: pytest.MonkeyPatch, stored: list[str]
) -> None:
    """출처 말고 안내가 없는 보조 관측(``is_empty``)은 항목으로 내지 않는다."""
    _stub_secondary(
        monkeypatch,
        _secondary_read({"source": "krheritage", "attribution": "국가유산청"}),
    )
    client = next(_client(monkeypatch))
    client.app.state.wikipedia_enabled = False  # type: ignore[attr-defined]

    response = client.get("/v1/features/f1")

    assert response.status_code == 200
    assert response.json()["data"]["visitor_info_supplements"] == []


def test_non_place_does_not_read_provider_supplements(
    monkeypatch: pytest.MonkeyPatch, stored: list[str]
) -> None:
    calls = _stub_secondary(monkeypatch, _secondary_read())
    client = next(_client(monkeypatch, kind="area"))

    assert client.get("/v1/features/f1").status_code == 200
    assert calls == []
