"""``GET /health`` / ``GET /readyz`` / ``GET /version`` 라우터 테스트 (T-213h)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_session
from kortravelmap.api.settings import ApiSettings


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(ApiSettings()))


@pytest.mark.unit
def test_public_status_in_openapi(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert "/health" in spec["paths"]
    assert "/version" in spec["paths"]
    schemas = spec["components"]["schemas"]
    assert "PublicHealthResponse" in schemas
    assert "PublicVersionResponse" in schemas


@pytest.mark.unit
def test_public_health_liveness(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["data"]["status"] == "ok"
    assert body["data"]["service"] == "kor-travel-map"
    assert "duration_ms" in body["meta"]


@pytest.mark.unit
def test_public_version(client: TestClient) -> None:
    r = client.get("/version")
    assert r.status_code == 200
    data = r.json()["data"]
    assert isinstance(data["version"], str)
    assert data["version"]
    assert isinstance(data["kor_travel_map_version"], str)
    assert data["kor_travel_map_version"]
    assert data["openapi_version"]
    assert "commit" in data  # 미설정이면 None


def _image_revision_env() -> str:
    """API Dockerfile의 ENV 가운데 빌드 커밋을 담는 이름."""
    dockerfile = Path(__file__).parents[3] / "docker" / "api.Dockerfile"
    names = re.findall(
        r'^(?:ENV)?\s+([A-Z_]+)="\$KOR_TRAVEL_MAP_GIT_COMMIT"',
        dockerfile.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert len(names) == 1
    return names[0]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("revision", "commit"),
    [("a" * 40, "a" * 40), ("development", None), ("", None), (None, None)],
)
def test_public_version_reports_the_commit_the_image_records(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, revision: str | None, commit: str | None
) -> None:
    # 이름을 Dockerfile에서 읽는다. 코드와 이미지가 다른 이름을 쓰면 여기서 실패한다.
    name = _image_revision_env()
    if revision is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, revision)
    body = client.get("/version").json()
    assert body["commit"] == commit
    assert body["data"]["commit"] == commit


@pytest.mark.unit
def test_public_status_mounted_without_features() -> None:
    # liveness/version은 features_routes_enabled=False(DB 없는 부팅)에서도 떠야 한다.
    c = TestClient(create_app(ApiSettings(features_routes_enabled=False)))
    assert c.get("/health").status_code == 200
    assert c.get("/version").status_code == 200


class _ProbeSession:
    def __init__(self, result: object) -> None:
        self._result = result

    async def scalar(self, _statement: object) -> object:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


@pytest.mark.unit
@pytest.mark.parametrize(
    ("result", "status_code", "status"),
    [(1, 200, "ok"), (None, 503, "degraded"), (SQLAlchemyError("private-marker"), 503, "degraded")],
    ids=["ready", "no-postgis", "db-error"],
)
def test_public_readiness(result: object, status_code: int, status: str) -> None:
    app = create_app(ApiSettings())
    app.dependency_overrides[get_session] = lambda: _ProbeSession(result)
    r = TestClient(app).get("/readyz")
    assert r.status_code == status_code
    # 준비되지 않은 까닭은 공개 표면에 싣지 않는다.
    assert r.json()["data"] == {"status": status, "service": "kor-travel-map"}
    assert "private-marker" not in r.text


@pytest.mark.unit
def test_public_liveness_does_not_touch_database() -> None:
    app = create_app(ApiSettings())
    app.dependency_overrides[get_session] = lambda: _ProbeSession(SQLAlchemyError("down"))
    assert TestClient(app).get("/health").status_code == 200
