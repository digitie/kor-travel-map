"""``GET /features/in-bounds`` 선택자 ``match``/``exclude`` (ADR-134) — DB 무관(repo monkeypatch).

- 422 problem+json에 커스텀 ``details``가 실린다(Query 선언 위반의 ``errors``가 아니다).
- items·clusters 두 모드 모두 ``meta.feature_match``로 정규화한 선택자를 되돌린다.
- 옛 ``kind``·``category`` 요청은 그대로 동작하고 echo가 없다. 옛·새 혼용은 422다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from kortravelmap.core.feature_match import FeatureMatch

from kortravelmap.api.app import create_app
from kortravelmap.api.response import FeatureMatchMeta, Meta
from kortravelmap.api.settings import ApiSettings

pytestmark = pytest.mark.unit

_BBOX = {"min_lon": 126, "min_lat": 37, "max_lon": 127, "max_lat": 38}


@pytest.fixture
def client() -> TestClient:
    app_client = TestClient(create_app(ApiSettings()))
    from kortravelmap.api.db import get_session

    async def _fs() -> AsyncIterator[Any]:
        yield object()

    app_client.app.dependency_overrides[get_session] = _fs
    try:
        yield app_client
    finally:
        app_client.app.dependency_overrides.clear()


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    from kortravelmap.api.routers import features as mod

    calls: dict[str, dict[str, Any]] = {}

    async def _items(_s: Any, **kw: Any) -> list[dict[str, Any]]:
        calls["items"] = kw
        return []

    async def _clusters(_s: Any, **kw: Any) -> list[dict[str, Any]]:
        calls["clusters"] = kw
        return [{"cluster_key": "11", "feature_count": 2, "lon": 126.5, "lat": 37.5}]

    async def _no_route_summaries(_session: Any, items: Any) -> Any:
        return items

    monkeypatch.setattr(mod.feature_repo, "features_in_bbox", _items)
    monkeypatch.setattr(mod.feature_repo, "cluster_features_in_bbox", _clusters)
    monkeypatch.setattr(mod, "_attach_route_summaries", _no_route_summaries)
    return calls


def _query(**params: Any) -> list[tuple[str, Any]]:
    pairs: list[tuple[str, Any]] = list(_BBOX.items())
    for key, value in params.items():
        values = value if isinstance(value, list) else [value]
        pairs.extend((key, v) for v in values)
    return pairs


def _problem(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get("/v1/features/in-bounds", params=_query(**params))
    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    body: dict[str, Any] = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    return body


@pytest.mark.parametrize(
    ("params", "details"),
    [
        ({"match": "bogus"}, {"unknown_kinds": ["bogus"]}),
        ({"match": ""}, {"invalid_selectors": [""]}),
        ({"match": " place"}, {"invalid_selectors": [" place"]}),
        ({"exclude": "place:0201"}, {"invalid_selectors": ["place:0201"]}),
        ({"match": "place:99000000"}, {"unknown_categories": ["99000000"]}),
        ({"match": "place:00000000"}, {"unknown_categories": ["00000000"]}),
        ({"exclude": "place:00000000"}, {"unknown_categories": ["00000000"]}),
        (
            {"match": "place", "kind": "event"},
            {"conflicting_parameters": ["kind", "match"]},
        ),
        (
            {"exclude": "place:06020000", "category": "02010000"},
            {"conflicting_parameters": ["category", "exclude"]},
        ),
    ],
)
def test_selector_errors_are_problem_details(
    client: TestClient,
    captured: dict[str, dict[str, Any]],
    params: dict[str, Any],
    details: dict[str, Any],
) -> None:
    body = _problem(client, **params)
    assert body["details"] == details
    assert body["errors"] == []
    assert captured == {}  # repo에 닿기 전에 막는다.


@pytest.mark.parametrize("parameter", ["match", "exclude"])
def test_max_items_after_dedup_names_the_parameter(
    client: TestClient, captured: dict[str, dict[str, Any]], parameter: str
) -> None:
    from kortravelmap.category import PLACE_CATEGORY_DEFINITIONS

    codes = [c.code for c in PLACE_CATEGORY_DEFINITIONS if c.depth >= 1][:17]
    body = _problem(client, **{parameter: [f"place:{code}" for code in codes]})
    assert body["details"] == {"parameter": parameter, "max_items": 16, "received": 17}
    ok = client.get(
        "/v1/features/in-bounds",
        params=_query(**{parameter: [f"place:{code}" for code in codes[:16]] * 2}),
    )
    assert ok.status_code == 200, ok.text


def test_overlong_selector_is_rejected_without_echo(
    client: TestClient, captured: dict[str, dict[str, Any]]
) -> None:
    overlong = "place:" + "1" * 5000
    body = _problem(client, match=overlong)
    assert body["details"] == {"parameter": "match", "max_length": 25}
    assert overlong not in str(body)
    assert captured == {}


def test_items_mode_echoes_normalized_selectors(
    client: TestClient, captured: dict[str, dict[str, Any]]
) -> None:
    response = client.get(
        "/v1/features/in-bounds",
        params=_query(
            match=["place:02020000", "event", "place:02010000", "event"],
            exclude=["place:06020000", "event:06020000"],
        ),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data"]["mode"] == "items"
    assert body["meta"]["feature_match"] == {
        "match": ["event", "place:02010000", "place:02020000"],
        "exclude": ["event:06020000", "place:06020000"],
    }
    feature_match = captured["items"]["feature_match"]
    assert isinstance(feature_match, FeatureMatch)
    assert feature_match.echo() == body["meta"]["feature_match"]
    assert captured["items"]["kinds"] is None
    assert captured["items"]["categories"] is None


@pytest.mark.parametrize(
    ("params", "echo"),
    [
        ({"exclude": "notice"}, {"match": [], "exclude": ["notice"]}),
        (
            {"match": ["place:02020000", "place:02010000"], "exclude": "place:06020000"},
            {"match": ["place:02010000", "place:02020000"], "exclude": ["place:06020000"]},
        ),
    ],
    ids=["exclude-only", "match"],
)
def test_clusters_mode_echoes_and_passes_the_same_selectors(
    client: TestClient,
    captured: dict[str, dict[str, Any]],
    params: dict[str, Any],
    echo: dict[str, list[str]],
) -> None:
    response = client.get(
        "/v1/features/in-bounds", params=_query(cluster_unit="sido", **params)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data"]["mode"] == "clusters"
    assert body["meta"]["feature_match"] == echo
    assert body["meta"]["cluster"]["cluster_unit"] == "sido"
    assert captured["clusters"]["feature_match"].echo() == echo
    assert captured["clusters"]["kinds"] is None


#: main(선택자 도입 전) 응답의 ``meta`` 키 — 선택자를 안 보낸 요청은 이 모양 그대로여야 한다.
_MAIN_META_KEYS = {"duration_ms", "request_id", "page", "cluster"}


@pytest.mark.parametrize("cluster_unit", [None, "sigungu"])
@pytest.mark.parametrize(
    "params",
    [{"kind": ["place", "event"], "category": "02010000"}, {}],
    ids=["legacy", "no-filter"],
)
def test_requests_without_selectors_keep_main_shape(
    client: TestClient,
    captured: dict[str, dict[str, Any]],
    cluster_unit: str | None,
    params: dict[str, Any],
) -> None:
    """옛 파라미터 요청과 필터 없는 요청은 ``feature_match`` 키 자체가 없다(main과 같은 모양)."""
    query = dict(params)
    if cluster_unit is not None:
        query["cluster_unit"] = cluster_unit
    response = client.get("/v1/features/in-bounds", params=_query(**query))
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"data", "meta"}
    assert set(body["meta"]) == _MAIN_META_KEYS
    assert "feature_match" not in response.text
    call = captured["clusters" if cluster_unit else "items"]
    assert call["kinds"] == params.get("kind")
    assert call["categories"] == ([params["category"]] if "category" in params else None)
    assert call["feature_match"] is None


def test_meta_echo_schema_shape() -> None:
    schema = FeatureMatchMeta.model_json_schema()
    assert set(schema["required"]) == {"match", "exclude"}
    assert schema.get("additionalProperties") is False
    # 값이 없으면 키를 내지 않는다 — 다른 None 필드(page·cluster)는 종전처럼 null로 남는다.
    assert Meta(duration_ms=1).model_dump() == {
        "duration_ms": 1,
        "request_id": "",
        "page": None,
        "cluster": None,
    }
    echoed = Meta(duration_ms=1, feature_match=FeatureMatchMeta(match=["place"], exclude=[]))
    assert echoed.model_dump(mode="json")["feature_match"] == {"match": ["place"], "exclude": []}


def test_openapi_declares_selectors_and_422(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    operation = spec["paths"]["/v1/features/in-bounds"]["get"]
    names = {p["name"] for p in operation["parameters"]}
    assert {"match", "exclude", "kind", "category"} <= names
    for parameter in operation["parameters"]:
        if parameter["name"] in {"match", "exclude"}:
            schema = parameter["schema"]
            # 검증은 코드에서 한다 — Query 선언에 pattern·maxItems가 없어야 커스텀 details가 실린다.
            assert "pattern" not in str(schema)
            assert "maxItems" not in str(schema)
    description = operation["responses"]["422"]["description"]
    for key in (
        "invalid_selectors",
        "unknown_kinds",
        "unknown_categories",
        "max_items",
        "max_length",
        "parameter",
        "conflicting_parameters",
    ):
        assert key in description, key
