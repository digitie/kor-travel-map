"""공용 운영 실시간 채널 배선(common ops.live) 단위 시험 — 인증·scope·설정·topic."""

from __future__ import annotations

import pytest
from kortravelcommon.ops.live import DEFAULT_TOPICS
from pydantic import SecretStr, ValidationError

from kortravelmap.api.app import create_app
from kortravelmap.api.auth import OPS_ACTOR, OPS_ADMIN_SCOPES, OpsOperatorContext
from kortravelmap.api.route_policy import build_route_policy_matrix
from kortravelmap.api.routers.ops_live import (
    MAP_LIVE_AUDIENCE,
    MAP_LIVE_TOPICS,
    build_ops_live_hub,
    ops_live_principal,
)
from kortravelmap.api.settings import ApiSettings, ops_live_ticket_secret_is_usable

pytestmark = pytest.mark.unit

_SECRET = "Xq7-ops-live-ticket-unit-9vB2kLm4Rt8"


def test_admin_session_gets_all_ops_scopes_and_service_token_only_read() -> None:
    admin = ops_live_principal(OpsOperatorContext(actor="admin", scopes=OPS_ADMIN_SCOPES))
    assert not ops_live_principal(OpsOperatorContext(actor="admin")).scopes
    assert admin.scopes == frozenset({"ops:read", "ops:logs", "ops:metrics"})
    service = ops_live_principal(
        OpsOperatorContext(actor=OPS_ACTOR, scopes=frozenset({"ops:read"}))
    )
    assert service.scopes == frozenset({"ops:read"})


@pytest.mark.parametrize("scopes", [frozenset(), frozenset({"ops:logs"})])
def test_service_without_read_scope_gets_no_live_access(scopes: frozenset[str]) -> None:
    service = ops_live_principal(OpsOperatorContext(actor=OPS_ACTOR, scopes=scopes))
    assert service.scopes == frozenset()


def test_map_topics_are_durable_app_topics_with_data_key_filters() -> None:
    names = {spec.name for spec in MAP_LIVE_TOPICS}
    assert names == {
        "x.map.import_job",
        "x.map.import_job_event",
        "x.map.feature_update_request",
        "x.map.offline_upload",
        "x.map.poi_cache_target",
        "x.map.provider_sync",
        "x.map.dataset_projection",
        "x.map.dagster_schedules",
    }
    assert all(spec.durable and spec.scope == "ops:read" for spec in MAP_LIVE_TOPICS)
    import_job = next(spec for spec in MAP_LIVE_TOPICS if spec.name == "x.map.import_job")
    assert import_job.check_filter({"dagster_run_id": "r1"})
    assert not import_job.check_filter({"message": "x"})


def test_hub_declares_common_topics_and_uses_configured_origins() -> None:
    hub = build_ops_live_hub(
        ApiSettings(
            _env_file=None,
            ops_live_ticket_secret=SecretStr(_SECRET),
            ops_live_allowed_origins=["https://admin.example"],
        )
    )
    assert hub.audience == MAP_LIVE_AUDIENCE == "map-ops-live"
    assert hub.allowed_origins == frozenset({"https://admin.example"})
    # 동작 기록(``action``)은 작업한 계정을 담고 있어 실시간으로 내보내지 않는다.
    assert {spec.name for spec in DEFAULT_TOPICS} - set(hub.topics) == {"action"}
    assert hub.ticket_keys == _SECRET.encode()


def test_missing_secret_falls_back_to_unsignable_process_key() -> None:
    hub = build_ops_live_hub(ApiSettings(_env_file=None))
    assert isinstance(hub.ticket_keys, bytes)
    assert len(hub.ticket_keys) == 32


def test_an_empty_secret_from_compose_starts_the_api_and_rejects_every_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KT_OPS_LIVE_TICKET_SECRET", "")
    settings = ApiSettings(_env_file=None)
    assert settings.ops_live_ticket_secret is None
    # 빈 값으로 서명한 ticket도 통과하지 못한다.
    assert len(build_ops_live_hub(settings).ticket_keys) == 32


@pytest.mark.parametrize(
    "value",
    [
        "short",
        "x" * 40,
        "changeme-changeme-changeme-changeme-1",
        "placeholder-0123456789abcdefghijk",
    ],
)
def test_short_or_placeholder_ticket_secret_is_rejected(value: str) -> None:
    with pytest.raises(ValidationError, match="KT_OPS_LIVE_TICKET_SECRET"):
        ApiSettings(_env_file=None, ops_live_ticket_secret=SecretStr(value))


def test_ticket_secret_usability_rules() -> None:
    assert ops_live_ticket_secret_is_usable(_SECRET)
    assert not ops_live_ticket_secret_is_usable(" " + _SECRET)
    assert not ops_live_ticket_secret_is_usable("ab" * 20)


def test_hub_never_falls_back_to_admin_proxy_secret() -> None:
    settings = ApiSettings(_env_file=None, admin_proxy_secret=SecretStr("p" * 8 + _SECRET))
    hub = build_ops_live_hub(settings)
    assert hub.ticket_keys != (settings.admin_proxy_secret.get_secret_value()).encode()


def test_allowed_origins_read_manager_shared_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "KT_OPS_LIVE_ALLOWED_ORIGINS", "https://map.example/, https://map2.example  "
    )
    settings = ApiSettings(_env_file=None)
    assert settings.ops_live_allowed_origins == ["https://map.example", "https://map2.example"]
    monkeypatch.setenv("KT_OPS_LIVE_ALLOWED_ORIGINS", "")
    assert ApiSettings(_env_file=None).ops_live_allowed_origins == []


def test_allowed_origins_default_only_without_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KT_OPS_LIVE_ALLOWED_ORIGINS", raising=False)
    assert ApiSettings(_env_file=None).ops_live_allowed_origins == [
        "http://127.0.0.1:12705",
        "http://localhost:12705",
    ]


def test_live_origins_preserve_explicit_spelling_and_exact_matching() -> None:
    settings = ApiSettings(
        _env_file=None,
        ops_live_allowed_origins=[
            " https://Admin.example:443/ ",
            "http://dev.example:8080///",
            "http://[::1]:12705",
        ],
    )
    allowed = build_ops_live_hub(settings).allowed_origins
    assert allowed == {
        "https://Admin.example:443",
        "http://dev.example:8080",
        "http://[::1]:12705",
    }
    assert "https://admin.example" not in allowed
    assert "https://Admin.example" not in allowed
    assert "https://admin.example:443" not in allowed
    assert "http://dev.example:8081" not in allowed


def test_invalid_live_origins_do_not_enable_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    invalid = (
        "null, *, https://*.example https://admin.example/path https://admin.example? "
        "https://admin.example# https://user@admin.example https://admin.example:65536 "
        "https://127.1 wss://admin.example"
    )
    monkeypatch.setenv("KT_OPS_LIVE_ALLOWED_ORIGINS", invalid)
    assert not build_ops_live_hub(ApiSettings(_env_file=None)).allowed_origins
    monkeypatch.setenv("KT_OPS_LIVE_ALLOWED_ORIGINS", invalid + ", https://ok.example/")
    assert ApiSettings(_env_file=None).ops_live_allowed_origins == ["https://ok.example"]


def test_ticket_secret_reads_shared_env_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KT_OPS_LIVE_TICKET_SECRET", _SECRET)
    settings = ApiSettings(_env_file=None)
    assert settings.ops_live_ticket_secret is not None
    assert settings.ops_live_ticket_secret.get_secret_value() == _SECRET


def test_live_http_routes_are_in_openapi_and_require_operator() -> None:
    app = create_app(ApiSettings(_env_file=None, ops_routes_enabled=True))
    paths = app.openapi()["paths"]
    assert "get" in paths["/v1/ops/live/events"]
    assert "get" in paths["/v1/ops/capabilities"]
    assert paths["/v1/ops/resources"]["get"]["security"] == [{"AdminBFF": []}]
    assert "/v1/ops/live" not in paths
    rows = {row.path: row for row in build_route_policy_matrix(app)}
    assert {"/v1/ops/live", "/v1/ops/live/events", "/v1/ops/capabilities"} <= set(rows)
    assert rows["/v1/ops/live/events"].observed_enforcement == ("require_ops_operator",)
    assert rows["/v1/ops/capabilities"].observed_enforcement == ("require_ops_operator",)
    assert rows["/v1/ops/resources"].observed_enforcement == ("require_ops_operator",)
