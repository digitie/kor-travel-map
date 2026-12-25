"""Prometheus metrics endpoint tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from kortravelcommon.testing.prometheus import (
    assert_promtool_rules,
    assert_rules_metrics_exposed,
)

from kortravelmap.api.app import create_app
from kortravelmap.api.db import get_session
from kortravelmap.api.prometheus import _route_path
from kortravelmap.api.settings import ApiSettings

RULES = Path(__file__).resolve().parents[3] / "deploy/prometheus/alerts.yml"


@pytest.mark.unit
def test_alert_rules_with_promtool() -> None:
    assert_promtool_rules(RULES, RULES.parent / "tests/alerts_test.yml")


def _metric_lines(body: str, metric: str) -> list[str]:
    """Exposition 본문에서 ``metric{`` 으로 시작하는 sample 라인만 추린다.

    ``metric{`` 직후로 앵커해 ``metric_created``/``metric_bucket`` 같은 파생 라인과 구분한다.
    실패 시 진단 메시지로도 쓴다(어떤 라벨 조합이 실제로 기록됐는지 노출).
    """
    prefix = metric + "{"
    return [line for line in body.splitlines() if line.startswith(prefix)]


def _parse_sample(line: str) -> tuple[dict[str, str], float | None]:
    """``metric{labels} value`` 한 줄을 (라벨 dict, 값)으로 파싱한다."""
    head, _, raw_value = line.rpartition(" ")
    _, _, label_block = head.partition("{")
    labels: dict[str, str] = {}
    for pair in label_block.rstrip("}").split(","):
        key, sep, val = pair.partition("=")
        if sep:
            labels[key.strip()] = val.strip().strip('"')
    try:
        return labels, float(raw_value)
    except ValueError:
        return labels, None


def _find_http_request(
    body: str, **want: str
) -> tuple[dict[str, str], float | None] | None:
    """``http_requests_total`` 라인 중 want 라벨을 모두 만족하는 첫 sample.

    라벨 순서/포맷·값 누적에 견고하게 라인 단위로 파싱한다(정확-값 비교 대신 라벨 일치).
    ``_total{`` 시작 라인만 골라 ``_total_created`` 파생 라인과 구분한다.
    """
    for line in _metric_lines(body, "kor_travel_map_http_requests_total"):
        labels, value = _parse_sample(line)
        if all(labels.get(key) == val for key, val in want.items()):
            return labels, value
    return None


def _find_request_exception(
    body: str, **want: str
) -> tuple[dict[str, str], float | None] | None:
    """``http_request_exceptions_total`` 라인 중 want 라벨을 모두 만족하는 첫 sample."""
    for line in _metric_lines(body, "kor_travel_map_http_request_exceptions_total"):
        labels, value = _parse_sample(line)
        if all(labels.get(key) == val for key, val in want.items()):
            return labels, value
    return None


@pytest.mark.unit
def test_prometheus_metrics_endpoint_records_http_request() -> None:
    app = create_app(ApiSettings(features_routes_enabled=False))
    client = TestClient(app)

    response = client.get("/health")
    assert response.status_code == 200

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert metrics.headers["content-type"].startswith("text/plain")
    body = metrics.text
    assert "kor_travel_map_app_info" in body
    sample = _find_http_request(
        body, method="GET", status_code="200", surface="system"
    )
    assert sample is not None, _metric_lines(
        body, "kor_travel_map_http_requests_total"
    )
    labels, value = sample
    assert value is not None
    assert value >= 1.0
    # path는 정규 라우트 템플릿이어야 한다(__unmatched__ 아님). ``/health``는 public_status_router가
    # prefix 없이 마운트되므로 정확히 ``/health``로 기록돼야 한다(ADR-048 /v1 clean cut).
    assert labels["path"] == "/health"
    assert "kor_travel_map_http_request_duration_seconds_bucket" in body
    assert "kor_travel_map_http_response_size_bytes_bucket" in body
    assert 'path="/metrics"' not in body


@pytest.mark.unit
@pytest.mark.parametrize(("extension", "status_code"), [(1, 200), (None, 503)])
def test_readiness_probe_is_counted_as_system(extension: int | None, status_code: int) -> None:
    """준비 확인의 503은 상태 확인이다. 5xx 경보가 세는 요청에 들어가지 않는다."""

    class _Session:
        async def scalar(self, _statement: object) -> int | None:
            return extension

    async def _session() -> AsyncIterator[_Session]:
        yield _Session()

    app = create_app(ApiSettings(features_routes_enabled=False))
    app.dependency_overrides[get_session] = _session
    client = TestClient(app)

    assert client.get("/readyz").status_code == status_code

    body = client.get("/metrics").text
    sample = _find_http_request(body, path="/readyz", status_code=str(status_code))
    assert sample is not None, _metric_lines(body, "kor_travel_map_http_requests_total")
    assert sample[0]["surface"] == "system"


@pytest.mark.unit
def test_prometheus_metrics_records_public_rest_surface() -> None:
    app = create_app(
        ApiSettings(
            admin_routes_enabled=False,
            debug_routes_enabled=False,
            ops_routes_enabled=False,
        )
    )
    client = TestClient(app)

    response = client.get("/v1/categories")
    assert response.status_code == 200

    body = client.get("/metrics").text
    sample = _find_http_request(
        body, method="GET", status_code="200", surface="public"
    )
    assert sample is not None, _metric_lines(
        body, "kor_travel_map_http_requests_total"
    )
    labels, value = sample
    assert value is not None
    assert value >= 1.0
    # surface=public인 요청은 /v1/categories뿐. path 라벨은 외부 REST 계약의
    # 매칭된 라우트 템플릿 ``/v1/categories``로 기록돼야 한다
    # (__unmatched__ 아님).
    assert labels["path"] == "/v1/categories"


@pytest.mark.unit
def test_route_path_prefers_external_contract_over_relative_scope_route() -> None:
    """FastAPI가 상대 route path를 scope에 넣어도 최상위 계약 경로를 유지한다."""
    request = Request(
        {
            "type": "http",
            "app": SimpleNamespace(routes=[]),
            "route": SimpleNamespace(path="/categories"),
            "fastapi": {
                "effective_route_context": SimpleNamespace(path="/v1/categories")
            },
        }
    )

    assert _route_path(request) == "/v1/categories"


@pytest.mark.unit
def test_prometheus_metrics_uses_unmatched_label_for_404() -> None:
    app = create_app(ApiSettings(features_routes_enabled=False))
    client = TestClient(app)

    response = client.get("/missing/path")
    assert response.status_code == 404

    body = client.get("/metrics").text
    assert (
        'kor_travel_map_http_requests_total{method="GET",'
        'path="__unmatched__",status_code="404",surface="other"} 1.0'
    ) in body


@pytest.mark.unit
def test_prometheus_metrics_exception_uses_routed_path_label() -> None:
    """라우팅된 /v1/... 엔드포인트에서 예외가 나면 정규 템플릿 path로 집계해야 한다(#448).

    예외 카운터는 진입 시점의 잠정 path(best-effort, __unmatched__ 가능)가 아니라,
    예외 전파 시점에 채워진 ``scope['route']`` 기준 템플릿 path를 라벨로 써야 한다.
    """
    app = create_app(ApiSettings(features_routes_enabled=False))

    @app.get("/v1/boom/{item_id}")
    async def boom_endpoint(item_id: str) -> dict[str, str]:
        raise RuntimeError("boom")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/v1/boom/42")
    assert response.status_code == 500

    body = client.get("/metrics").text
    sample = _find_request_exception(
        body, method="GET", exception_type="RuntimeError"
    )
    assert sample is not None, _metric_lines(
        body, "kor_travel_map_http_request_exceptions_total"
    )
    labels, value = sample
    assert value is not None
    assert value >= 1.0
    # 정규 라우트 템플릿이어야 한다(__unmatched__ 아님). path param은 ``{item_id}``로 보존된다.
    assert labels["path"] == "/v1/boom/{item_id}"


@pytest.mark.unit
def test_prometheus_metrics_records_db_query_metrics() -> None:
    app = create_app(ApiSettings(features_routes_enabled=False))
    metrics = app.state.prometheus_metrics

    metrics.observe_db_query(
        statement="SELECT 1",
        duration_seconds=0.002,
        status="ok",
    )

    body = TestClient(app).get("/metrics").text
    assert (
        'kor_travel_map_db_queries_total{operation="select",path="__unknown__",'
        'status="ok",surface="unknown"} 1.0'
    ) in body
    assert "kor_travel_map_db_query_duration_seconds_bucket" in body


@pytest.mark.unit
def test_prometheus_metrics_records_db_query_with_request_labels() -> None:
    app = create_app(ApiSettings(features_routes_enabled=False))
    metrics = app.state.prometheus_metrics

    @app.get("/probe-db")
    async def probe_db_query_metric() -> dict[str, bool]:
        metrics.observe_db_query(
            statement="UPDATE feature.features SET updated_at = updated_at",
            duration_seconds=0.004,
            status="ok",
        )
        return {"ok": True}

    client = TestClient(app)
    response = client.get("/probe-db")
    assert response.status_code == 200

    body = client.get("/metrics").text
    assert (
        'kor_travel_map_db_queries_total{operation="update",path="/probe-db",'
        'status="ok",surface="other"} 1.0'
    ) in body


@pytest.mark.unit
def test_prometheus_metrics_can_be_disabled() -> None:
    app = create_app(
        ApiSettings(
            features_routes_enabled=False,
            prometheus_metrics_enabled=False,
        )
    )
    client = TestClient(app)

    response = client.get("/metrics")
    assert response.status_code == 404
    assert "/metrics" not in client.get("/openapi.json").json()["paths"]


# ── /metrics scrape identity 경계 (ADR-066 결정 4, T-VN-02) ──────────────────

_METRICS_TOKEN = "metrics-token-0000000000000000000000000000"


@pytest.mark.unit
def test_metrics_endpoint_requires_bearer_token_when_configured() -> None:
    app = create_app(
        ApiSettings(
            features_routes_enabled=False,
            metrics_token=_METRICS_TOKEN,
        )
    )
    client = TestClient(app)

    missing = client.get("/metrics")
    assert missing.status_code == 401

    wrong = client.get(
        "/metrics",
        headers={"Authorization": "Bearer not-the-metrics-token-000000000000000"},
    )
    assert wrong.status_code == 401

    wrong_scheme = client.get(
        "/metrics",
        headers={"Authorization": _METRICS_TOKEN},
    )
    assert wrong_scheme.status_code == 401

    duplicate = client.get(
        "/metrics",
        headers=[("Authorization", f"Bearer {_METRICS_TOKEN}"), ("Authorization", "Bearer wrong")],
    )
    assert duplicate.status_code == 401
    assert _METRICS_TOKEN not in duplicate.text

    # 라벨이 없는 빈 counter만으로는 선택자 오타를 검출할 수 없다.
    assert client.get("/health").status_code == 200
    app.state.prometheus_metrics.observe_db_pool_wait(1.0)
    # Prometheus scrape_config `authorization`(type Bearer) 경로.
    granted = client.get(
        "/metrics",
        headers={"Authorization": f"Bearer {_METRICS_TOKEN}"},
    )
    assert granted.status_code == 200
    assert granted.headers["content-type"].startswith("text/plain")
    assert_rules_metrics_exposed(RULES, granted.text)


@pytest.mark.unit
def test_metrics_local_token_may_be_short_but_must_match() -> None:
    app = create_app(
        ApiSettings(
            _env_file=None, profile="local-dev", features_routes_enabled=False, metrics_token="dev"
        )
    )
    client = TestClient(app)
    assert client.get("/metrics", headers={"Authorization": "Bearer dev"}).status_code == 200
    assert client.get("/metrics", headers={"Authorization": "Bearer devx"}).status_code == 401


@pytest.mark.unit
def test_metrics_endpoint_stays_open_without_token_in_local_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 미설정(None)은 로컬 scrape 하위호환 — 기존 open scrape 유지 (T-VN-02).
    monkeypatch.delenv("KOR_TRAVEL_MAP_API_METRICS_TOKEN", raising=False)
    app = create_app(ApiSettings(features_routes_enabled=False))
    assert app.state.settings.metrics_token is None
    client = TestClient(app)
    assert client.get("/metrics").status_code == 200


@pytest.mark.unit
def test_metrics_non_ascii_authorization_fails_closed_401_not_500() -> None:
    # Starlette은 raw 헤더 bytes를 latin-1로 디코드하므로 비-ASCII Authorization
    # 값은 code point >127을 가진 str이 된다. 이를 상수시간 str 비교에 그대로
    # 넣으면 TypeError(→500)가 난다. dependency를 직접 호출해(httpx가 client측에서
    # 비-ASCII 헤더를 막으므로 Starlette 디코드 결과를 재현) 401 fail-closed를
    # 검증한다.
    from fastapi import HTTPException

    from kortravelmap.api.auth import require_metrics_token

    settings = ApiSettings(
        _env_file=None,
        features_routes_enabled=False,
        metrics_token=_METRICS_TOKEN,
    )
    # latin-1 디코드 결과와 동일한, code point 0xFF/0xFE를 담은 헤더 값.
    request = Request(
        {
            "type": "http",
            "app": SimpleNamespace(state=SimpleNamespace(settings=settings)),
            "headers": [(b"authorization", b"Bearer \xff\xfe-not-the-token")],
        }
    )
    with pytest.raises(HTTPException) as excinfo:
        require_metrics_token(request)
    assert excinfo.value.status_code == 401


@pytest.mark.unit
def test_custom_method_does_not_create_a_series() -> None:
    app = create_app(ApiSettings(features_routes_enabled=False))
    client = TestClient(app)
    response = client.request("X-NONCE", "/unregistered/secret-id")
    assert response.status_code == 404
    body = client.get("/metrics").text
    assert _find_http_request(body, method="other", path="__unmatched__", status_code="404")
    assert "secret-id" not in body
    assert "X-NONCE" not in body
