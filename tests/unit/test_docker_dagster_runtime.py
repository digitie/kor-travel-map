"""Docker Dagster 운영 형상 회귀 테스트."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Final
from unittest.mock import patch

import pytest
import yaml
from dagster._core.definitions.run_request import InstigatorType
from dagster._core.instance.config import (
    ConcurrencyConfig,
    dagster_instance_config,
    get_default_tick_retention_settings,
    get_tick_retention_settings,
)
from dagster._core.instance.ref import InstanceRef
from dagster._core.run_coordinator.queued_run_coordinator import QueuedRunCoordinator

ROOT = Path(__file__).resolve().parents[2]
_CURSOR_SIGNING_SECRET = "cursor-signing-secret-000000000000000000000000"
_OPS_FIXTURE_TOKEN = "fixture-token-00000000000000000000000000000"
_MANUAL_FEATURE_CREATE_TOKEN = "manual-feature-create-token-00000000000000000000"
_MANUAL_FEATURE_CREATE_DIGEST = hashlib.sha256(
    _MANUAL_FEATURE_CREATE_TOKEN.encode("utf-8")
).hexdigest()
_SEALED_RUNTIME_PATH = "/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin"
_API_IMAGE_ENV: Final = {
    "PATH": _SEALED_RUNTIME_PATH,
    "PYTHONNOUSERSITE": "1",
}
def _compose() -> dict[str, Any]:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def _dagster_yaml() -> dict[str, Any]:
    return yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_text(encoding="utf-8"))


def _command_text(command: object) -> str:
    if isinstance(command, str):
        return command
    if isinstance(command, list):
        return " ".join(str(part) for part in command)
    return ""


def _dockerfile(path: str) -> str:
    return (ROOT / "docker" / path).read_text(encoding="utf-8")


def _script(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _assigned_env_keys(text: str, *, prefix: str) -> set[str]:
    keys: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line.removeprefix("export ")
        if "=" not in line:
            continue
        key = line.split("=", maxsplit=1)[0]
        if key.startswith(prefix):
            keys.add(key)
    return keys


@pytest.mark.unit
def test_dagster_local_writes_land_in_the_appuser_owned_state_directory() -> None:
    """로컬에 쓰는 두 축이 `DAGSTER_HOME`이 아니라 `/opt/dagster/state`를 가리켜야 한다.

    `dagster.Dockerfile`은 `/opt/dagster`를 root 소유로 만든 뒤 `/opt/dagster/state`
    **하나만** appuser에게 넘긴다. `DAGSTER_HOME`(설정)은 봉인이고 uid 999는 그 아래에
    디렉터리를 만들 수 없다.

    그런데 `local_artifact_storage`/`compute_logs`를 선언하지 않으면 Dagster는 기본값인
    `$DAGSTER_HOME/storage`를 쓰려 하고, run이
    `PermissionError: '/opt/dagster/dagster_home/storage'`로 죽는다. 2026-09-11 prod
    실측에서 **성공한 run이 하나도 없었다** — 컨테이너는 계속 healthy였다.

    그래서 이 검사가 있다. healthy와 "run이 완주한다"는 다른 사실이고, 전자만 보는
    게이트는 후자를 영원히 놓친다.
    """
    config = _dagster_yaml()
    state_root = "/opt/dagster/state/"

    for key in ("local_artifact_storage", "compute_logs"):
        assert key in config, (
            f"{key}가 선언되지 않았다 — Dagster가 봉인된 DAGSTER_HOME에 쓰려 한다"
        )
        base_dir = config[key]["config"]["base_dir"]
        assert base_dir.startswith(state_root), (
            f"{key}.base_dir가 appuser 소유 state 밖을 가리킨다: {base_dir}"
        )

    # run/event/schedule은 postgres가 갖는다 — 로컬로 되돌아가면 같은 벽에 부딪힌다.
    assert "postgres" in config["storage"]


def test_docker_compose_uses_persistent_dagster_storage_and_daemon() -> None:
    services = _compose()["services"]

    assert "dagster-db-init" in services
    assert "dagster-daemon" in services
    assert services["postgres"]["environment"]["POSTGRES_DB"] == "postgres"
    postgres_healthcheck = services["postgres"]["healthcheck"]["test"]
    assert 'test "$$(cat /proc/1/comm)" = postgres' in postgres_healthcheck[1]
    assert "-d postgres" in postgres_healthcheck[1]

    dagster = services["dagster"]
    daemon = services["dagster-daemon"]

    assert dagster["command"] == [
        "/usr/local/bin/dagster-webserver",
        "-w",
        "/opt/dagster/dagster_home/workspace.yaml",
        "-h",
        "0.0.0.0",
        "-p",
        "${KOR_TRAVEL_MAP_DAGSTER_PORT:-12702}",
    ]
    assert "dagster dev" not in _command_text(dagster["command"])
    assert "/usr/local/bin/dagster-daemon run" in _command_text(daemon["command"])
    for service in (dagster, daemon):
        assert service["build"]["dockerfile"] == "docker/dagster.Dockerfile"
        assert "entrypoint" not in service
        assert (
            "kor-travel-map-dagster-storage-permit:"
            "/run/kor-travel-map-dagster-storage-permit:ro" in service["volumes"]
        )

    assert dagster["environment"]["KOR_TRAVEL_MAP_DAGSTER_PG_URL"]
    assert daemon["environment"]["KOR_TRAVEL_MAP_DAGSTER_PG_URL"]
    assert "dagster-db-init" in dagster["depends_on"]
    assert "dagster-db-init" in daemon["depends_on"]
    for service in (dagster, daemon):
        assert "db-role-bootstrap-300" not in service["depends_on"]


@pytest.mark.unit
def test_tvn34_compose_never_derives_runtime_or_metadata_credentials_from_bootstrap(
    tmp_path: Path,
) -> None:
    """ADR-090/ADR-100 principal DSN은 ignored env 입력이며 bootstrap fallback이 아니다.

    ADR-100이 세 principal DSN 이름을 `KOR_TRAVEL_MAP_PG_DSN` 하나로 합치면서 원래
    문장("migrator DSN이 api service environment에 없다")은 **어디에도 존재하지 않는
    이름**을 보는 항진명제가 됐다. 주제 자체는 살아 있다 — 소비자 종류에 따라 주입
    형태가 달라야 한다.

    * runtime consumer(api·dagster·daemon·candidate migration one-shot)는 `:?`로
      **hard-require**한다. 여기에 `:-` 기본값이 생기면 host env 누락이 조용히 빈
      DSN으로 기동을 허용한다.
    * bootstrap one-shot(metadata init·fresh DB create·role bootstrap)은 의도적으로
      `:-`로 pass-empty한다. `:?`를 쓰면 profile-disabled external overlay가 실행도
      하기 전에 compose interpolation 단계에서 죽는다. 그 대신 shell preflight가
      service 실행 시점에 fail-closed 한다.

    그 갈림을 raw compose 값으로 재고, **두 집합이 DSN 소비자 전부**임도 함께 못박는다
    (제3의 형태로 조용히 들어오는 새 소비자를 잡는다).
    """

    compose = _compose()["services"]
    required_dsn = "${KOR_TRAVEL_MAP_PG_DSN:?KOR_TRAVEL_MAP_PG_DSN is required}"
    pass_empty_dsn = "${KOR_TRAVEL_MAP_PG_DSN:-}"
    runtime_dsn_services = (
        "api",
        "dagster",
        "dagster-code-server",
        "dagster-daemon",
        "db-application-schema-fresh",
    )
    bootstrap_dsn_services = (
        "dagster-db-init",
        "db-application-create-fresh-300",
        "db-role-bootstrap-300",
    )
    for service_name in runtime_dsn_services:
        assert compose[service_name]["environment"]["KOR_TRAVEL_MAP_PG_DSN"] == (
            required_dsn
        ), service_name
    for service_name in bootstrap_dsn_services:
        environment = compose[service_name]["environment"]
        assert environment["KOR_TRAVEL_MAP_PG_DSN"] == pass_empty_dsn, service_name
        assert environment["KOR_TRAVEL_MAP_SERVICE_PASSWORD"] == (
            "${KOR_TRAVEL_MAP_SERVICE_PASSWORD:-}"
        ), service_name
    assert {
        service_name
        for service_name, service in compose.items()
        if "KOR_TRAVEL_MAP_PG_DSN" in (service.get("environment") or {})
    } == set(runtime_dsn_services) | set(bootstrap_dsn_services)
    for service_name in ("dagster", "dagster-daemon"):
        assert "db-role-bootstrap-300" not in compose[service_name]["depends_on"]

    load_env = _script("scripts/load-env.sh")
    assert "KOR_TRAVEL_MAP_PG_DSN:-postgresql" not in load_env
    assert "KOR_TRAVEL_MAP_PG_DSN_SYNC:-postgresql" not in load_env
    assert "KOR_TRAVEL_MAP_POSTGRES_PASSWORD:-kor_travel_map" not in load_env

    for compose_path in (
        "docker-compose.yml",
        "docker-compose.host.yml",
        "docker-compose.external-db.yml",
        "docker-compose.external-infra.yml",
    ):
        raw = _script(compose_path)
        assert "kor_travel_map:kor_travel_map" not in raw, compose_path
        assert "KOR_TRAVEL_MAP_POSTGRES_PASSWORD:-kor_travel_map" not in raw, compose_path

    bootstrap = _script("docker/postgres-role-bootstrap.sh")
    assert bootstrap.startswith("#!/bin/sh\n")
    assert "PATH=/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin" in bootstrap
    assert "until /usr/local/bin/psql" in bootstrap
    assert not any(line.strip().startswith("REASSIGN OWNED") for line in bootstrap.splitlines())
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES" not in bootstrap
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ktm_feature_runtime" not in bootstrap
    assert "REVOKE ALL ON SCHEMA feature, provider_sync, ops FROM PUBLIC" in bootstrap

    # T-102 pg_prewarm의 **유일한** 설치 지점이다. migration 0022는 "current_user가
    # superuser일 때만 만든다"로 짜였는데 ADR-090 이후 alembic은 NOSUPERUSER
    # LOGIN(ADR-100 통합 뒤로는 `ktm_feature_service`)으로만 돌아 그 분기가 영구
    # no-op이 됐다. pg_prewarm은
    # trusted extension이 아니라 schema owner 권한으로도 만들 수 없으므로, 이 dedicated
    # superuser 연결에서 빠지면 확장이 **어디서도** 생기지 않고 prewarm이 조용히
    # no-op으로 남는다. 그 상태로도 게이트가 전부 green이었기 때문에 여기서 못박는다.
    assert "CREATE EXTENSION IF NOT EXISTS pg_prewarm WITH SCHEMA x_extension" in bootstrap
    # 관리형 Postgres에는 contrib이 없을 수 있다. 없을 때 기동을 막지 않도록
    # available 여부를 먼저 본다는 것도 계약의 일부다.
    assert "pg_available_extensions" in bootstrap
    assert "validate_map_database_credentials KOR_TRAVEL_MAP_DAGSTER_PG_URL" in bootstrap
    role_service = compose["db-role-bootstrap-300"]
    for required_name in (
        "KOR_TRAVEL_MAP_POSTGRES_INIT_HOST",
        # ADR-100: 세 per-role DSN 대신 하나의 service DSN + 하나의 service
        # password가 온다. preflight가 이 둘을 `ktm_feature_service` login에
        # 결박하므로 bootstrap one-shot은 여전히 둘을 모두 받아야 한다.
        "KOR_TRAVEL_MAP_SERVICE_PASSWORD",
        "KOR_TRAVEL_MAP_PG_DSN",
        "KOR_TRAVEL_MAP_DAGSTER_POSTGRES_DB",
        "KOR_TRAVEL_MAP_DAGSTER_METADATA_USER",
        "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD",
        "KOR_TRAVEL_MAP_DAGSTER_PG_URL",
    ):
        assert required_name in role_service["environment"]
    assert any(
        "database-credential-preflight.sh:/usr/local/lib/kor-travel-map/"
        "database-credential-preflight.sh:ro" in volume
        for volume in role_service["volumes"]
    )

    # wrong target confirmation must fail before a network/psql side effect.
    result = subprocess.run(
        ["sh", "docker/postgres-role-bootstrap.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_ENABLED": "true",
            "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN": "postgresql://unused.invalid/ktm",
            # `require_value`가 confirm-database 검사보다 앞서므로 비어 있으면 이
            # 검사가 다른 문구로 죽는다.
            "KOR_TRAVEL_MAP_SERVICE_PASSWORD": "test-only",
            "KOR_TRAVEL_MAP_POSTGRES_DB": "dedicated_map",
            "KOR_TRAVEL_MAP_POSTGRES_USER": "bootstrap",
            "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_CONFIRM_DATABASE": "other_database",
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "must equal KOR_TRAVEL_MAP_POSTGRES_DB" in result.stderr
    assert "psql" not in result.stderr


@pytest.mark.unit
def test_fresh_role_bootstrap_rejects_dsn_credential_reuse_before_psql() -> None:
    bootstrap_password = "bootstrap0000000000000000000000000000000000000000000000000000000"
    service_password = "service000000000000000000000000000000000000000000000000000000000"
    metadata_password = "metadata0000000000000000000000000000000000000000000000000000000"
    result = subprocess.run(
        ["sh", "docker/postgres-role-bootstrap.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_ENABLED": "true",
            "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_PHASE": "baseline-300",
            "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_CONFIRM_DATABASE": "kor_travel_map",
            "KOR_TRAVEL_MAP_POSTGRES_DB": "kor_travel_map",
            "KOR_TRAVEL_MAP_POSTGRES_USER": "kor_travel_map",
            "KOR_TRAVEL_MAP_POSTGRES_PASSWORD": bootstrap_password,
            "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN": (
                "postgresql://kor_travel_map:"
                f"{bootstrap_password}@postgres:5432/kor_travel_map"
            ),
            "KOR_TRAVEL_MAP_SERVICE_PASSWORD": service_password,
            "KOR_TRAVEL_MAP_PG_DSN": (
                "postgresql+asyncpg://ktm_feature_service:"
                f"{service_password}@postgres:5432/kor_travel_map"
            ),
            "KOR_TRAVEL_MAP_DAGSTER_POSTGRES_DB": "kor_travel_map_dagster",
            "KOR_TRAVEL_MAP_DAGSTER_METADATA_USER": "kor_travel_map_dagster",
            "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD": metadata_password,
            # 실제 metadata DSN만 application bootstrap password를 재사용한다.
            "KOR_TRAVEL_MAP_DAGSTER_PG_URL": (
                "postgresql://kor_travel_map_dagster:"
                f"{bootstrap_password}@postgres:5432/kor_travel_map_dagster"
            ),
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "credential does not match" in result.stderr
    assert "bootstrap DSN did not accept connections" not in result.stderr


@pytest.mark.unit
def test_resolved_dagster_services_exclude_application_privileged_credentials(
    tmp_path: Path,
) -> None:
    """root deployment env의 bootstrap/service 비밀은 Dagster에 전달되지 않는다.

    ADR-100 이후 **DSN은 더 이상 이 검사의 주제가 아니다.** 통합 전에는 api DSN과
    dagster DSN이 서로 다른 이름이어서 "api DSN이 dagster에 새지 않는다"를 물을 수
    있었지만, 지금은 두 소비자가 같은 `KOR_TRAVEL_MAP_PG_DSN`을 **설계상 공유**한다.
    그 이름을 아래 금지 집합에 넣으면 "production이 기동을 거부해야 한다"로 뒤집힌다.

    살아 있는 주제: bootstrap superuser DSN·bootstrap/service **비밀번호**·bootstrap
    DB 좌표는 Dagster process에 들어가지 않는다. 그 값들은 아래에서 poison으로
    주입하고 resolved Dagster service 어디에도 나타나지 않음을 확인한다.
    """

    reset_overlay = tmp_path / "reset-api-env-file.yml"
    reset_overlay.write_text(
        "services:\n  api:\n    env_file: !reset []\n",
        encoding="utf-8",
    )
    poison = "privileged-value-must-not-enter-dagster"
    environment = {
        "PATH": os.environ["PATH"],
        "COMPOSE_DISABLE_ENV_FILE": "1",
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_METRICS_TOKEN": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_SERVICE_TOKEN": "resolver-dummy",
        "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN": _MANUAL_FEATURE_CREATE_TOKEN,
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": (
            _MANUAL_FEATURE_CREATE_DIGEST
        ),
        "KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH": "resolver-dummy",
        "KOR_TRAVEL_MAP_UI_SESSION_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN": poison,
        "KOR_TRAVEL_MAP_SERVICE_PASSWORD": poison,
        "KOR_TRAVEL_MAP_POSTGRES_PASSWORD": poison,
        # 공유 runtime DSN은 Dagster가 **받아야** 하는 값이므로 poison이 아니다.
        # 여기에 poison을 넣으면 아래 leak 검사가 정상 배선을 사고로 읽는다.
        "KOR_TRAVEL_MAP_PG_DSN": "postgresql://service@example.invalid/ktm",
        "KOR_TRAVEL_MAP_DOCKER_DAGSTER_PG_URL": (
            "postgresql://metadata@example.invalid/ktm_dagster"
        ),
    }
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(ROOT / "docker-compose.yml"),
            "-f",
            str(reset_overlay),
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    privileged_names = {
        "KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE",
        "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN",
        "KOR_TRAVEL_MAP_SERVICE_PASSWORD",
        "KOR_TRAVEL_MAP_POSTGRES_DB",
        "KOR_TRAVEL_MAP_POSTGRES_PASSWORD",
        "KOR_TRAVEL_MAP_POSTGRES_USER",
    }
    for service_name in (
        "dagster",
        "dagster-code-server",
        "dagster-daemon",
        "dagster-storage-migrate",
    ):
        service = services[service_name]
        assert privileged_names.isdisjoint(service.get("environment", {})), service_name
        assert poison not in json.dumps(service, sort_keys=True), service_name
    # dagster/code-server/daemon은 공유 DSN을 **받는다**. 위 금지 집합이 그것을
    # 잡지 않는다는 사실이 우연이 아니라 계약임을 여기서 명시한다(집합에 넣으면
    # 이 줄과 충돌한다).
    for service_name in ("dagster", "dagster-code-server", "dagster-daemon"):
        assert services[service_name]["environment"]["KOR_TRAVEL_MAP_PG_DSN"] == (
            environment["KOR_TRAVEL_MAP_PG_DSN"]
        ), service_name
    assert "KOR_TRAVEL_MAP_PG_DSN" not in (
        services["dagster-storage-migrate"].get("environment") or {}
    )


@pytest.mark.unit
def test_bridge_admin_bff_uses_exact_trusted_peer_address() -> None:
    compose = _compose()
    services = compose["services"]

    assert compose["networks"]["admin-control"]["ipam"]["config"] == [
        {"subnet": "172.31.254.0/29"}
    ]
    assert services["api"]["networks"]["admin-control"]["ipv4_address"] == (
        "172.31.254.2"
    )
    assert services["frontend"]["networks"]["admin-control"]["ipv4_address"] == (
        "172.31.254.3"
    )
    assert services["api"]["environment"][
        "KOR_TRAVEL_MAP_API_ADMIN_TRUSTED_PROXY_CIDRS"
    ] == '["172.31.254.3/32"]'

    host_compose = _script("docker-compose.host.yml")
    assert host_compose.count("networks: !reset []") == 2
    assert (
        "KOR_TRAVEL_MAP_API_ADMIN_TRUSTED_PROXY_CIDRS: "
        "'[\"127.0.0.1/32\",\"::1/128\"]'"
    ) in host_compose


@pytest.mark.unit
def test_root_env_example_has_no_inline_comments_in_assignments() -> None:
    assignments = (
        line
        for line in _script(".env.example").splitlines()
        if line and not line.startswith("#") and "=" in line
    )
    assert all(" #" not in line for line in assignments)


@pytest.mark.unit
def test_docker_compose_has_runtime_healthchecks_and_readiness_order() -> None:
    services = _compose()["services"]

    api = services["api"]
    frontend = services["frontend"]
    dagster = services["dagster"]

    assert "/health" in _command_text(api["healthcheck"]["test"])
    assert "debug/health" not in _command_text(api["healthcheck"]["test"])
    # H1 — curl exec 형식(정확한 argv는 test_curl_healthchecks.py가 잰다).
    assert frontend["healthcheck"]["test"][:2] == ["CMD", "curl"]
    assert "12705" in _command_text(frontend["healthcheck"]["test"])
    assert "KOR_TRAVEL_MAP_DAGSTER_PORT" in _command_text(dagster["healthcheck"]["test"])

    assert frontend["depends_on"]["api"]["condition"] == "service_healthy"


@pytest.mark.unit
def test_docker_compose_isolates_provider_credentials_from_api() -> None:
    services = _compose()["services"]
    shared_provider_keys = {
        "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY",
        "KOR_TRAVEL_MAP_SEOUL_OPEN_DATA_API_KEY",
    }
    all_provider_keys = shared_provider_keys | {"KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH"}

    api = services["api"]
    assert api["env_file"] == [
        {
            "path": "packages/kor-travel-map-api/.env",
            "required": True,
            "format": "raw",
        }
    ]
    assert all_provider_keys.isdisjoint(api["environment"])
    assert {
        "KOR_TRAVEL_MAP_OFFLINE_UPLOAD_PREFIX",
        "KOR_TRAVEL_MAP_MOIS_SOURCE_SYNC_TTL_HOURS",
        "KOR_TRAVEL_MAP_FILE_REGISTRY_E2E_BACKUP_TTL_DAYS",
    } <= set(api["environment"])
    assert {
        key for key in api["environment"] if key.startswith("KOR_TRAVEL_MAP_API_")
    } == {
        "KOR_TRAVEL_MAP_API_HOST",
        "KOR_TRAVEL_MAP_API_PORT",
        "KOR_TRAVEL_MAP_API_DAGSTER_URL",
        "KOR_TRAVEL_MAP_API_DAGSTER_ALLOWED_HOSTS",
        "KOR_TRAVEL_MAP_API_ADMIN_TRUSTED_PROXY_CIDRS",
        # ADR-066 T-VN-01 — production fail-closed 기본값과 hard-require
        # service token은 compose environment가 정본으로 주입한다.
        "KOR_TRAVEL_MAP_API_PROFILE",
        "KOR_TRAVEL_MAP_API_DEBUG_ROUTES_ENABLED",
        "KOR_TRAVEL_MAP_API_PUBLIC_API_KEY_REQUIRED",
        # T-VN-H02R — standalone compose도 미설정 시 fail-closed(False)다.
        "KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED",
        "KOR_TRAVEL_MAP_API_SERVICE_TOKEN",
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET",
        # ADR-066 결정 4 (T-VN-02) — /metrics scrape identity token도 같은
        # hard-require 패턴이다.
        "KOR_TRAVEL_MAP_API_METRICS_TOKEN",
        # n150 isolated run은 run-local map.env의 세 principal과 enabled boundary를
        # compose environment에서 API에만 명시 전달한다. 빈 기본값은 external
        # overlay의 profile-disabled API를 compose interpolation에서 막지 않는다.
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_BRIDGE_ENABLED",
        "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED",
        # 공용 운영 콘솔 PR3 — 서버 간 ops:logs token과 타임라인 병합 peer 고정 목록(선택).
        "KOR_TRAVEL_MAP_API_OPS_LOGS_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_TIMELINE_PEERS",
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256",
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED",
        # T-VN-40C canonical curation은 PinVi 전용 token digest만 Map API에 둔다.
        # 원문 token은 어떤 Map runtime에도 전달하지 않는다.
        "KOR_TRAVEL_MAP_API_PINVI_CURATION_SNAPSHOT_TOKEN_SHA256",
        "KOR_TRAVEL_MAP_API_PINVI_CURATION_CUTOVER_MAPPING_TOKEN_SHA256",
        # 키를 바꾸는 동안에만 두는 다음 키. 비어 있으면 쓰지 않는다.
        "KOR_TRAVEL_MAP_API_SERVICE_TOKEN_NEXT",
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN_NEXT",
        "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN_NEXT",
        "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN_NEXT",
        "KOR_TRAVEL_MAP_API_OPS_LOGS_TOKEN_NEXT",
        "KOR_TRAVEL_MAP_API_PINVI_CURATION_SNAPSHOT_TOKEN_SHA256_NEXT",
        "KOR_TRAVEL_MAP_API_PINVI_CURATION_CUTOVER_MAPPING_TOKEN_SHA256_NEXT",
        # ADR-100: DB DSN은 `KOR_TRAVEL_MAP_API_` 접두어를 잃고
        # `KOR_TRAVEL_MAP_PG_DSN`이 됐으므로 이 접두어 집합에서 빠진다.
        # `:?` hard-require 형상은
        # test_tvn34_compose_never_derives_runtime_or_metadata_credentials_from_bootstrap이
        # 소유한다.
    }
    assert "KOR_TRAVEL_MAP_PG_DSN" in api["environment"]
    assert "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET" in api["environment"]
    # admin secret과 같은 hard-require 패턴 — host env 누락 시 compose 평가 실패.
    assert "KOR_TRAVEL_MAP_API_SERVICE_TOKEN is required" in str(
        api["environment"]["KOR_TRAVEL_MAP_API_SERVICE_TOKEN"]
    )
    assert "KOR_TRAVEL_MAP_API_METRICS_TOKEN is required" in str(
        api["environment"]["KOR_TRAVEL_MAP_API_METRICS_TOKEN"]
    )
    assert "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET is required" in str(
        api["environment"]["KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET"]
    )
    assert api["environment"]["KOR_TRAVEL_MAP_API_OPS_READ_TOKEN"] == (
        "${KOR_TRAVEL_MAP_API_OPS_READ_TOKEN:-}"
    )
    assert api["environment"]["KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN"] == (
        "${KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN:-}"
    )
    assert api["environment"]["KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN"] == (
        "${KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN:-}"
    )
    assert api["environment"]["KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED"] == (
        "${KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED:-false}"
    )
    for name in (
        "KOR_TRAVEL_MAP_API_PINVI_CURATION_SNAPSHOT_TOKEN_SHA256",
        "KOR_TRAVEL_MAP_API_PINVI_CURATION_CUTOVER_MAPPING_TOKEN_SHA256",
    ):
        assert api["environment"][name] == f"${{{name}:-}}"
        assert {
            service_name
            for service_name, service in services.items()
            if name in service.get("environment", {})
        } == {"api"}
    assert api["environment"]["KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED"] == (
        "${KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED:-false}"
    )

    root_api_keys = _assigned_env_keys(_script(".env.example"), prefix="KOR_TRAVEL_MAP_API_")
    assert root_api_keys == {
        "KOR_TRAVEL_MAP_API_PORT",
        "KOR_TRAVEL_MAP_API_INTERNAL_URL",
        # compose interpolation이 root env에서 읽는 hard-require secret
        # (T-VN-01 service token, T-VN-02 metrics token, T-VN-15 cursor key).
        "KOR_TRAVEL_MAP_API_SERVICE_TOKEN",
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET",
        "KOR_TRAVEL_MAP_API_METRICS_TOKEN",
    }

    package_api_keys = _assigned_env_keys(
        _script("packages/kor-travel-map-api/.env.example"),
        prefix="KOR_TRAVEL_MAP_API_",
    )
    assert {
        "KOR_TRAVEL_MAP_API_PROFILE",
        "KOR_TRAVEL_MAP_API_PUBLIC_API_KEY_REQUIRED",
        "KOR_TRAVEL_MAP_API_CORS_ALLOW_ORIGINS",
        "KOR_TRAVEL_MAP_API_BACKUP_COMMAND_ENABLED",
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED",
        "KOR_TRAVEL_MAP_API_SERVICE_TOKEN",
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256",
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED",
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET",
        "KOR_TRAVEL_MAP_API_PROMETHEUS_METRICS_ENABLED",
        "KOR_TRAVEL_MAP_API_METRICS_TOKEN",
        "KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED",
        "KOR_TRAVEL_MAP_API_DEBUG_ROUTES_ENABLED",
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED",
        "KOR_TRAVEL_MAP_API_ADMIN_ROUTES_ENABLED",
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED",
    } <= package_api_keys
    assert "KOR_TRAVEL_MAP_API_OPS_ACTOR" not in package_api_keys
    assert all(
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET"
        not in services[name]["environment"]
        for name in ("frontend", "dagster", "dagster-daemon")
    )

    ops_keys = {
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED",
        "KOR_TRAVEL_MAP_API_OPS_ACTOR",
    }
    assert ops_keys - {"KOR_TRAVEL_MAP_API_OPS_ACTOR"} <= set(api["environment"])
    assert "KOR_TRAVEL_MAP_API_OPS_ACTOR" not in api["environment"]
    # compose ``environment``는 package env_file을 이긴다. 그래서 이 키들을
    # api service에 둔 이상 **보간 소스는 root .env/host env뿐**이고, 문서가
    # "package env에만 둬라"라고 말하면 운영자가 그대로 따랐을 때 ops principal이
    # 빈 문자열로 꺼지고 OPS_PRINCIPAL_REQUIRED=true가 false로 내려앉는다
    # (headerless BFF 우회 재개방). 문서와 compose가 다시 갈라지지 못하게 묶는다.
    env_example = _script(".env.example")
    for key in sorted(ops_keys - {"KOR_TRAVEL_MAP_API_OPS_ACTOR"}):
        assert api["environment"][key] in (f"${{{key}:-}}", f"${{{key}:-false}}"), (
            f"{key}는 root .env/host env 보간으로만 채워야 한다"
        )
    assert "root .env(또는 host env)에" in env_example, (
        ".env.example이 ops principal 배치 위치를 compose 경계와 다르게 안내한다"
    )
    assert all(
        all(key not in services[name]["environment"] for key in ops_keys)
        for name in ("frontend", "dagster", "dagster-daemon")
    )
    assert "KOR_TRAVEL_MAP_OPS_TOKEN" not in _script(".env.example")

    load_env_api_keys = _assigned_env_keys(
        _script("scripts/load-env.sh"), prefix="KOR_TRAVEL_MAP_API_"
    )
    assert load_env_api_keys == {
        "KOR_TRAVEL_MAP_API_HOST",
        "KOR_TRAVEL_MAP_API_PORT",
        "KOR_TRAVEL_MAP_API_DAGSTER_URL",
        "KOR_TRAVEL_MAP_API_DAGSTER_ALLOWED_HOSTS",
    }

    for service_name in ("dagster", "dagster-daemon"):
        environment = services[service_name]["environment"]
        assert shared_provider_keys <= set(environment), service_name
        assert "env_file" not in services[service_name]

    for service_name in ("dagster", "dagster-daemon"):
        environment = services[service_name]["environment"]
        assert environment["KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL"].endswith(
            "http://host.docker.internal:12501}"
        )
        assert "KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH" in environment
        assert "KOR_TRAVEL_MAP_OBJECT_STORE_PREFIX" in environment
        assert "KOR_TRAVEL_MAP_OFFLINE_UPLOAD_PREFIX" in environment

    frontend_environment = services["frontend"]["environment"]
    assert {
        "KOR_TRAVEL_MAP_API_INTERNAL_URL",
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET",
        "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN",
        "KOR_TRAVEL_MAP_UI_ADMIN_USERNAME",
        "KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES",
        "KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH",
        "KOR_TRAVEL_MAP_UI_SESSION_SECRET",
        "KOR_TRAVEL_MAP_UI_TRUSTED_PROXY_HOPS",
        "KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS",
        "KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS",
    } <= set(frontend_environment)

    entrypoint = _script("docker/api-entrypoint.sh")
    for removed_key in (
        "KOR_TRAVEL_MAP_API_KMA_SERVICE_KEY",
        "KOR_TRAVEL_MAP_API_KMA_APIHUB_KEY",
        "KOR_TRAVEL_MAP_API_OPINET_SERVICE_KEY",
        "KOR_TRAVEL_MAP_API_DATAGOKR_SERVICE_KEY",
        "KOR_TRAVEL_MAP_API_VISITKOREA_SERVICE_KEY",
        "KOR_TRAVEL_MAP_API_KREX_SERVICE_KEY",
        "KOR_TRAVEL_MAP_API_KNPS_SERVICE_KEY",
        "KOR_TRAVEL_MAP_API_AIRKOREA_SERVICE_KEY",
        "KOR_TRAVEL_MAP_API_KRFOREST_SERVICE_KEY",
        "KOR_TRAVEL_MAP_API_ETL_LIVE_PREVIEW_ENABLED",
    ):
        assert removed_key in entrypoint
    assert "removed provider runtime key must not enter API container" in entrypoint


@pytest.mark.unit
def test_tvn_m01_compose_keeps_manual_create_credentials_in_exact_runtimes() -> None:
    services = _compose()["services"]
    raw_name = "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN"
    digest_name = "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256"
    flag_name = "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED"
    credential_names = (raw_name, digest_name, flag_name)

    api_environment = services["api"]["environment"]
    frontend_environment = services["frontend"]["environment"]
    assert digest_name in api_environment
    assert "is required" in api_environment[digest_name]
    assert api_environment[flag_name] == f"${{{flag_name}:-false}}"
    assert raw_name not in api_environment
    assert raw_name in frontend_environment
    assert "is required" in frontend_environment[raw_name]
    assert digest_name not in frontend_environment
    assert flag_name not in frontend_environment

    for service_name, service in services.items():
        if service_name in {"api", "frontend"}:
            continue
        environment = service.get("environment", {})
        assert raw_name not in environment, service_name
        assert digest_name not in environment, service_name
        assert flag_name not in environment, service_name

    root_keys = _assigned_env_keys(_script(".env.example"), prefix="KOR_TRAVEL_MAP_")
    assert {raw_name, digest_name, flag_name}.isdisjoint(root_keys)
    api_keys = _assigned_env_keys(
        _script("packages/kor-travel-map-api/.env.example"),
        prefix="KOR_TRAVEL_MAP_",
    )
    frontend_keys = _assigned_env_keys(
        _script("packages/kor-travel-map-admin/frontend/.env.example"),
        prefix="KOR_TRAVEL_MAP_",
    )
    assert {digest_name, flag_name} <= api_keys
    assert raw_name not in api_keys
    assert raw_name in frontend_keys
    assert digest_name not in frontend_keys
    assert flag_name not in frontend_keys

    for dockerfile in (
        "docker/api.Dockerfile",
        "docker/frontend.Dockerfile",
        "docker/dagster.Dockerfile",
    ):
        text = _script(dockerfile)
        for credential_name in credential_names:
            assert credential_name not in text, dockerfile
    for build_script in (
        "scripts/frontend-build-inputs.mjs",
        "scripts/frontend-source-digest.mjs",
    ):
        text = _script(build_script)
        for credential_name in credential_names:
            assert credential_name not in text, build_script
    for build_script in ("scripts/docker-build.sh", "scripts/docker-buildx.sh"):
        text = _script(build_script)
        for credential_name in credential_names:
            assert f'--build-arg "{credential_name}=' not in text, build_script
            assert f"--secret id={credential_name}" not in text, build_script


@pytest.mark.unit
def test_application_300_compose_requires_explicit_fresh_bootstrap() -> None:
    """fresh bootstrap은 normal startup dependency가 아니어야 한다."""

    services = _compose()["services"]
    bootstrap = services["db-role-bootstrap-300"]
    assert bootstrap["profiles"] == ["fresh-init"]
    assert bootstrap["environment"]["KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_PHASE"] == (
        "baseline-300"
    )
    assert bootstrap["entrypoint"] == [
        "/bin/sh",
        "/usr/local/bin/postgres-role-bootstrap",
    ]
    assert bootstrap["volumes"] == [
        "./docker/postgres-role-bootstrap.sh:/usr/local/bin/postgres-role-bootstrap:ro",
        "./scripts/database-credential-preflight.sh:/usr/local/lib/kor-travel-map/"
        "database-credential-preflight.sh:ro",
    ]
    fresh_database = services["db-application-create-fresh-300"]
    assert fresh_database["profiles"] == ["fresh-init"]
    assert fresh_database["depends_on"]["postgres"]["condition"] == (
        "service_healthy"
    )
    fresh_database_command = _command_text(fresh_database["command"])
    assert fresh_database["volumes"] == [
        "./scripts/database-credential-preflight.sh:/usr/local/lib/kor-travel-map/"
        "database-credential-preflight.sh:ro"
    ]
    assert (
        "validate_map_database_credentials KOR_TRAVEL_MAP_DAGSTER_PG_URL"
        in fresh_database_command
    )
    assert (
        fresh_database_command.index("requires exact database confirmation")
        < fresh_database_command.index("database_count=")
    )
    assert (
        fresh_database_command.index("validate_map_database_credentials")
        < fresh_database_command.index("database_count=")
    )
    assert "fresh application database already exists" in fresh_database_command
    assert "--template template0" in fresh_database_command
    assert bootstrap["depends_on"]["db-application-create-fresh-300"][
        "condition"
    ] == "service_completed_successfully"
    fresh_metadata = services["dagster-db-init-fresh-300"]
    assert fresh_metadata["profiles"] == ["fresh-init"]
    assert fresh_metadata["environment"]["KOR_TRAVEL_MAP_DAGSTER_PROFILE"] == (
        "local-dev"
    )
    assert services["dagster-db-init"]["environment"][
        "KOR_TRAVEL_MAP_DAGSTER_PROFILE"
    ] == "${KOR_TRAVEL_MAP_DAGSTER_PROFILE:-${KOR_TRAVEL_MAP_API_PROFILE:-production}}"
    assert fresh_metadata["depends_on"]["db-role-bootstrap-300"]["condition"] == (
        "service_completed_successfully"
    )
    fresh_migration = services["db-application-schema-fresh"]
    assert fresh_migration["profiles"] == ["fresh-init"]
    assert "db-role-bootstrap-300" not in fresh_migration["depends_on"]
    assert fresh_migration["depends_on"]["dagster-db-init-fresh-300"][
        "condition"
    ] == "service_completed_successfully"
    # 전용 one-shot(1,422줄)이 receipt를 대조하던 자리다. 봉인이 사라진 뒤 남는 일은
    # API entrypoint의 local-dev 분기와 같아서 같은 두 명령으로 되돌렸다.
    assert fresh_migration["entrypoint"] == ["/bin/sh", "-c"]
    command = "\n".join(fresh_migration["command"])
    assert "python -I -m alembic upgrade head" in command
    assert "python -I -m kortravelmap.infra.runtime_privileges" in command
    # ADR-100: migration DSN과 runtime DSN이 한 이름이 됐으므로 이 one-shot이 받는
    # DB 입력은 정확히 하나다. 두 개로 되돌아오면(= 어느 쪽이든 per-role 이름이
    # 부활하면) 이 정확 일치가 깨진다.
    assert set(fresh_migration["environment"]) == {
        "KOR_TRAVEL_MAP_APPLICATION_SCHEMA_PROFILE",
        "KOR_TRAVEL_MAP_PG_DSN",
        "KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE",
    }
    assert fresh_migration["environment"][
        "KOR_TRAVEL_MAP_APPLICATION_SCHEMA_PROFILE"
    ] == "local-dev"
    for removed_service in (
        "db-role-bootstrap",
        "db-migrate-to-m01-bootstrap-boundary",
        "db-role-bootstrap-m01",
        "db-migrate-to-m05-bootstrap-boundary",
        "db-role-bootstrap-m05-pre",
        "db-migrate-m05",
        "db-role-bootstrap-m05-repair",
    ):
        assert removed_service not in services
    for runtime_name in ("api", "dagster", "dagster-daemon"):
        assert "db-role-bootstrap-300" not in services[runtime_name]["depends_on"]

    phase_script = _script("docker/postgres-role-bootstrap.sh")
    assert "must be exactly baseline-300" in phase_script
    assert "baseline-300 bootstrap requires a fresh DB" in phase_script
    assert "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_PHASE:-baseline-300" in phase_script

    launcher = _script("scripts/docker-up.sh")
    assert "--profile fresh-init run --rm db-application-schema-fresh" in launcher
    assert "services=(postgres dagster-db-init db-role-bootstrap-300" not in launcher
    assert "KOR_TRAVEL_MAP_DAGSTER_METADATA_USER" in launcher
    assert "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD" in launcher

    fresh_acceptance = _script("scripts/run-tvn34c-n150-fresh-live-e2e.sh")
    assert "KOR_TRAVEL_MAP_DAGSTER_METADATA_USER=kor_travel_map_dagster" in fresh_acceptance
    assert "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD=$metadata_password" in fresh_acceptance
    assert (
        "KOR_TRAVEL_MAP_DOCKER_DAGSTER_PG_URL="
        "postgresql://kor_travel_map_dagster:$metadata_password@postgres:5432/"
        "kor_travel_map_dagster" in fresh_acceptance
    )
    assert (
        "KOR_TRAVEL_MAP_DOCKER_DAGSTER_PG_URL="
        "postgresql://kor_travel_map:$postgres_password" not in fresh_acceptance
    )
    assert (
        "KOR_TRAVEL_MAP_DAGSTER_STORAGE_PERMIT_VOLUME="
        "$MAP_PROJECT-dagster-storage-permit" in fresh_acceptance
    )
    assert "dagster-daemon\n  verify_map_schema" in fresh_acceptance
    assert "verify_dagster_processes" in fresh_acceptance
    assert 'containers["dagster-daemon"]' in fresh_acceptance
    assert 'item["State"]["Status"] != "running"' in fresh_acceptance
    assert "Dagster metadata DSN split-brain detected" in fresh_acceptance

    dockerfile = _script("docker/api.Dockerfile")
    assert "transition-application-schema-0236-to-300.py" not in dockerfile
    assert "ktm-application-schema-handoff" not in dockerfile
    # 봉인된 배포 permit 다섯은 이미지에서 빠졌다. 그것들이 지키던 "런타임이 자기
    # 이미지와 다른 스키마의 DB에 붙지 않는다"는 `db.py`의 런타임 preflight가 잰다.
    for removed in (
        "application-schema-db-contract.py",
        "application-schema-fresh-300.py",
        "application-schema-fresh-finalize.py",
        "application-schema-final-permit.py",
        "application-schema-contract.py",
    ):
        assert removed not in dockerfile
    assert "application-schema-head.py" in dockerfile
    assert "ktm-application-schema" in dockerfile
    for removed_image_path in (
        "migrate-to-m01-bootstrap-boundary.sh",
        "migrate-to-m05-bootstrap-boundary.sh",
        "migrate-m05.sh",
        "pre-squash-revisions.txt",
    ):
        assert removed_image_path not in dockerfile


@pytest.mark.unit
@pytest.mark.parametrize(
    "build_script",
    ["scripts/docker-build.sh", "scripts/docker-buildx.sh"],
)
def test_build_wrappers_remove_manual_create_credentials_before_git_child(
    build_script: str,
) -> None:
    script = _script(build_script)
    guard = script.index("for manual_create_key in")
    unset_boundary = script.index('unset "$manual_create_key"', guard)
    git_boundary = script.index("git ", unset_boundary)

    assert guard < unset_boundary < git_boundary
    if build_script.endswith("docker-build.sh"):
        compose_build = script.index('"${compose[@]}" build')
        placeholder = script.index("manual-feature-create-build-placeholder")
        assert git_boundary < placeholder < compose_build


@pytest.mark.unit
@pytest.mark.parametrize(
    ("build_script", "key"),
    [
        ("scripts/docker-build.sh", "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN"),
        (
            "scripts/docker-buildx.sh",
            "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256",
        ),
    ],
)
def test_build_wrappers_reject_manual_create_keys_in_root_dotenv(
    tmp_path: Path,
    build_script: str,
    key: str,
) -> None:
    root_env = tmp_path / "root.env"
    sensitive_value = "manual-create-build-boundary-value"
    root_env.write_text(f"{key}={sensitive_value}\n", encoding="utf-8")

    result = subprocess.run(
        ["bash", build_script],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert f"{key} must not be configured in root env" in result.stderr
    assert sensitive_value not in result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("build_script", "credential_name", "credential_value"),
    [
        (
            "scripts/docker-build.sh",
            "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN",
            _MANUAL_FEATURE_CREATE_TOKEN,
        ),
        (
            "scripts/docker-buildx.sh",
            "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256",
            _MANUAL_FEATURE_CREATE_DIGEST,
        ),
    ],
)
def test_build_wrappers_reject_manual_create_credential_alias(
    tmp_path: Path,
    build_script: str,
    credential_name: str,
    credential_value: str,
) -> None:
    root_env = tmp_path / "root.env"
    root_env.write_text(
        f"GITHUB_TOKEN=build-secret-{credential_value}-suffix\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", build_script],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            credential_name: credential_value,
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert (
        "manual Feature create credentials must be distinct from exported environment values"
        in result.stderr
    )
    assert credential_value not in result.stdout + result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("explicit_value", "expected"),
    [(None, "false"), ("true", "true")],
)
def test_docker_compose_resolves_destructive_opt_in_exactly(
    tmp_path: Path,
    explicit_value: str | None,
    expected: str,
) -> None:
    """공식 compose의 raw interpolation을 실제 Compose resolver로 검증한다."""

    raw_value = _compose()["services"]["api"]["environment"][
        "KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED"
    ]
    compose_file = tmp_path / "compose.yml"
    compose_file.write_text(
        yaml.safe_dump(
            {
                "services": {
                    "api": {
                        "image": "scratch",
                        "environment": {
                            "KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED": raw_value,
                        },
                    }
                }
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    env = {
        "PATH": os.environ["PATH"],
        "COMPOSE_DISABLE_ENV_FILE": "1",
    }
    if explicit_value is not None:
        env["KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED"] = explicit_value
    result = subprocess.run(
        ["docker", "compose", "-f", str(compose_file), "config", "--format", "json"],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    resolved = json.loads(result.stdout)
    assert resolved["services"]["api"]["environment"] == {
        "KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED": expected
    }


@pytest.mark.unit
def test_docker_compose_publishes_host_ports_on_localhost_by_default() -> None:
    services = _compose()["services"]
    bind_prefix = "${KOR_TRAVEL_MAP_DOCKER_BIND_HOST:-127.0.0.1}:"

    exposed_services = ["postgres", "rustfs", "api", "frontend", "dagster"]
    for service_name in exposed_services:
        for port_mapping in services[service_name]["ports"]:
            assert port_mapping.startswith(bind_prefix), (service_name, port_mapping)

    assert services["api"]["environment"]["KOR_TRAVEL_MAP_API_HOST"] == "0.0.0.0"


@pytest.mark.unit
def test_dagster_image_config_points_storage_to_postgres() -> None:
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_text(encoding="utf-8"))

    assert config["telemetry"] == {"enabled": False}
    assert config["storage"]["postgres"]["postgres_url"] == {
        "env": "KOR_TRAVEL_MAP_DAGSTER_PG_URL"
    }
    assert "run_storage" not in config
    assert "event_log_storage" not in config
    assert "schedule_storage" not in config


@pytest.mark.unit
def test_dagster_image_config_captures_provider_retry_warnings() -> None:
    """이 검사의 주제는 **provider 재시도 경고가 event stream에 실리는가**다.

    `python_logs` 전체를 정확 일치로 고정하면 다른 모듈의 logger가 목록에 더해질
    때마다 여기가 낡는다 — 바로 아래 `..._serializes_provider_pools`가 같은 이유로
    이미 한 번 고쳐졌다("`concurrency` 전체를 정확 일치로 고정하면 `runs` 쪽이
    바뀔 때마다 여기가 낡는다 — 실제로 이 PR 안에서 두 번 낡았다").

    그래서 **주제만** 정확히 본다: 이 logger가 목록에 있고 레벨이 WARNING인가.
    목록에 새로 들어오는 다른 logger는 그것을 필요로 하는 쪽이 자기 검사로 결박한다
    (`tests/lint/test_geo_call_stats_reach_the_event_stream.py`가 geo 경계 계수를
    그렇게 결박한다). 다만 `python_logs`에 **모르는 key**가 조용히 들어오는 것은
    여전히 잡는다.
    """

    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_text(encoding="utf-8"))
    logs = config["python_logs"]

    assert set(logs) == {"managed_python_loggers", "python_log_level"}
    assert "kortravelmap.dagster.provider_fetchers" in logs["managed_python_loggers"]
    assert logs["python_log_level"] == "WARNING"


@pytest.mark.unit
def test_dagster_image_config_recovers_orphaned_runs() -> None:
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_text(encoding="utf-8"))

    assert config["run_monitoring"] == {
        "enabled": True,
        "start_timeout_seconds": 600,
        "cancel_timeout_seconds": 600,
        "max_runtime_seconds": 21600,
        "max_resume_run_attempts": 0,
        "poll_interval_seconds": 15,
    }


@pytest.mark.unit
def test_dagster_image_config_serializes_provider_pools() -> None:
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_text(encoding="utf-8"))

    # 이 검사의 주제는 **pool**이다. `concurrency` 전체를 정확 일치로 고정하면
    # `runs` 쪽이 바뀔 때마다 여기가 낡는다 — 실제로 이 PR 안에서 두 번 낡았다.
    # 그래서 주제만 정확 일치로 보고, 형제 key는 **집합으로만** 본다(새 key가
    # 조용히 들어오는 것은 여전히 잡는다). `runs`의 뜻은
    # `test_one_job_class_cannot_take_the_whole_queue`와
    # `test_the_run_queue_limit_is_declared_and_load_bearing`이 소유한다.
    assert set(config["concurrency"]) == {"pools", "runs"}, config["concurrency"]
    assert config["concurrency"]["pools"] == {"default_limit": 1, "granularity": "run"}


@pytest.mark.unit
def test_whatever_hosts_the_recovery_daemons_is_health_checked() -> None:
    """`run_monitoring`에 의존한다면 그것을 담은 프로세스가 감시받아야 한다.

    `run_monitoring`(프로세스가 사라진 run을 회수)과 queued run dequeue는 전부
    `dagster-daemon` 프로세스 안의 스레드다. 그런데 그 컨테이너에는 healthcheck가
    없었다 — 바로 옆 webserver는 갖고 있다. 그리고 daemon은 스레드 하나가 죽으면
    controller의 `check_daemon_threads`가 프로세스를 **스스로 끝내도록** 설계돼
    있다.

    그래서 두 실패가 조용했다.

    1. 프로세스가 나가면 컨테이너가 Exited로 남고 회수 기제가 사라진다. `docker
       compose ps`는 unhealthy를 말하지 않는다 — 애초에 health가 없으니까.
    2. 스레드가 살아 있으면서 끼이면 heartbeat만 낡는다. 그것을 보는 것이 아무것도
       없다.

    형제 저장소 `kor-travel-weather`가 1번 계열로 18시간 정지했다. 이 PR의 다른
    조치들(큐 상한, coalesce, run 상한)은 **모두 그 daemon이 살아 있다는 전제 위에
    서 있다.** 전제를 재지 않으면 그 조치들이 언제 무력해졌는지 알 수 없다.

    요구를 **유도**한다 — `docker/dagster.yaml`이 `run_monitoring.enabled: true`면
    그 기제를 실행하는 서비스에 healthcheck가 있어야 한다. `run_monitoring`을 끄면
    이 요구도 함께 사라지므로 리터럴 결박이 아니다.

    판정은 dagster가 제공하는 정식 CLI(`dagster-daemon liveness-check`)를 쓰는지로
    본다. 직접 만든 판정은 `all_daemons_live`가 보는 것(required daemon 전부의
    heartbeat 신선도, `ignore_errors=True`)과 갈라질 수 있다.

    그리고 **다시 올라오는지**까지 본다. healthcheck는 상태를 보이게 만들지만
    아무것도 되돌리지 않는다 — docker는 unhealthy로 재시작하지 않고(그건 Swarm이다)
    Exited 컨테이너를 되살리는 watchdog도 이 배포에 없다. 회수하는 것이 없어진 것을
    회수해 줄 것이 없으면, 위 검사는 "누군가 볼 수 있다"까지다.

    `always`는 거부한다. 명시적 stop도 되돌려 파괴적 rebuild와 Manager의 stop
    버튼과 싸운다. `unless-stopped`는 명시적 stop을 존중하고 스스로 나간 경우만
    잡는다.

    **이 게이트가 지배하는 것.** prod의 daemon 서비스는 이 저장소의 compose가 아니라
    `kor-travel-docker-manager/docker-compose.yml`이 정의한다 — 같은 계약을 그쪽
    저장소에도 넣었다(`backend/tests/test_dagster_daemon_liveness_contract.py`).
    이 게이트가 지배하는 것은 local dev(`scripts/docker-up.sh`)와 n150 격리 live
    e2e 스택이다. 그 둘도 회수 기제 위에서 돌기 때문에 같은 요구를 받는다.
    """
    config = _dagster_yaml()
    if not config.get("run_monitoring", {}).get("enabled"):
        pytest.skip("run_monitoring이 꺼져 있으면 이 요구도 없다")

    services = _compose()["services"]
    hosts = {
        name: service
        for name, service in services.items()
        if "dagster-daemon" in _command_text(service.get("command"))
    }
    assert hosts, (
        "`dagster-daemon`을 실행하는 서비스를 찾지 못했다 — 이 게이트의 파서가 낡았다"
    )

    for name, service in hosts.items():
        healthcheck = service.get("healthcheck")
        assert healthcheck, (
            f"`{name}`이 run_monitoring과 queue dequeue를 담고 있는데 healthcheck가 "
            "없다. 그 프로세스가 나가거나 스레드가 끼이면 회수 기제가 조용히 사라지고, "
            "이 저장소의 큐 상한·coalesce·run 상한이 전부 무력해진다."
        )
        probe = _command_text(healthcheck.get("test"))
        assert "liveness-check" in probe, (
            f"`{name}`의 healthcheck가 dagster의 정식 판정을 쓰지 않는다: {probe}. "
            "직접 만든 판정은 `all_daemons_live`가 보는 것과 갈라진다."
        )
        # 기동 창이 없으면 첫 heartbeat 전에 unhealthy로 떨어진다.
        assert healthcheck.get("start_period"), (name, healthcheck)
        # 유예를 기본값(1800초)에 맡기면 끼인 스레드를 31분 뒤에 알게 된다.
        # `interval`·`retries`를 줄여도 그 지연은 줄지 않는다 — 그 둘은 프로브를
        # 얼마나 자주 부르는가이고 지연을 정하는 것은 tolerance다.
        environment = service.get("environment") or {}
        raw = environment.get("DAGSTER_DAEMON_HEARTBEAT_TOLERANCE")
        assert raw is not None, (
            f"`{name}`이 DAGSTER_DAEMON_HEARTBEAT_TOLERANCE를 선언하지 않는다 — "
            "dagster 기본값 1800초가 이긴다."
        )
        text = str(raw)
        default = text.split(":-", maxsplit=1)[1].rstrip("}") if ":-" in text else text
        assert default.isdecimal(), (name, raw)
        # 300은 dagster 자신이 같은 controller에서 "이만큼 낡으면 계속할 수 없다"로
        # 쓰는 값(`DEFAULT_WORKSPACE_FRESHNESS_TOLERANCE`)이다. 임의값이 아니다.
        assert 1 <= int(default) <= 300, (
            f"`{name}`의 유예 기본값이 {default}초다 — 그 창 동안 회수 기제가 멈춘 채로 "
            "healthy로 보고된다."
        )
        restart = service.get("restart")
        assert restart == "unless-stopped", (
            f"`{name}`의 restart 정책이 `unless-stopped`가 아니다: {restart!r}. "
            "healthcheck는 상태를 보이게 하지만 되돌리지 않는다 — 이 서비스가 "
            "스스로 나가면 회수 기제가 없어진 채로 남는다. `always`는 명시적 stop도 "
            "되돌려 파괴적 rebuild와 싸우므로 쓰지 않는다."
        )


@pytest.mark.unit
def test_the_shipped_dagster_config_passes_dagsters_own_validator(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """배에 실리는 `dagster.yaml`을 Dagster 자신에게 물어 본다.

    손으로 쓴 key 검사는 **Dagster가 그 조합을 받아들이는지**를 말하지 않는다.
    2026-09-12에 그 차이가 값을 치렀다. 동시 실행 상한을
    `run_coordinator.config.max_concurrent_runs`에 두었더니 Dagster가 거부했다:

        DagsterInvalidConfigError: Found config value for `['max_concurrent_runs']`
        in `run_coordinator` which is incompatible with the `concurrency > runs` config

    `concurrency`에 `pools`가 선언돼 있으면 그 둘은 상호 배타이고, 정본 자리는
    `concurrency > runs`다(`validate_concurrency_config`). 그 사실을 이 저장소의
    어느 검사도 알지 못했다 — prod 이미지 안에서 직접 파싱해 보고서야 나왔다.
    배포 경로에서 이것이 터지면 파괴적 rebuild 한 번이 탄다(같은 날 실제로 그
    종류의 실수 하나가 스택을 한 시간 넘게 내렸다).

    그래서 CI가 같은 질문을 한다. 이 검사의 힘은 **우리가 무엇을 아는지에
    의존하지 않는다는 것**이다 — Dagster의 스키마가 정본이고 버전과 함께 움직인다.
    손으로 쓴 key 목록은 우리가 아는 것만 재고, 이것은 Dagster가 아는 것을 잰다.
    """
    # storage DSN은 StringSource라 스키마 검증에 값이 필요하지 않지만, 검증기가
    # 뒤에서 해석하려 들어도 실패하지 않게 자리만 채운다. 실제 DSN이 아니다.
    monkeypatch.setenv("KOR_TRAVEL_MAP_DAGSTER_PG_URL", "postgresql://validator.invalid/x")
    home = tmp_path / "dagster_home"
    home.mkdir()
    shutil.copyfile(ROOT / "docker" / "dagster.yaml", home / "dagster.yaml")

    config, custom_instance_class = dagster_instance_config(str(home))
    reference = InstanceRef.from_dir(str(home))

    assert custom_instance_class is None, custom_instance_class
    assert config["storage"]["postgres"]["postgres_url"] == {
        "env": "KOR_TRAVEL_MAP_DAGSTER_PG_URL"
    }
    # 세 storage가 전부 postgres로 해석되는 것까지 본다. 선언을 지우면 Dagster는
    # `DAGSTER_HOME` 아래 SQLite로 조용히 떨어지고, SQLite는 동시 writer를 하나만
    # 받는다 — 형제 저장소 weather에서 그것이 `database is locked`로 나타나
    # 종결 이벤트를 잃은 run이 `STARTED`로 영구히 남았다.
    #
    # **그리고 이름이 실재하는 클래스인지까지 본다.** `InstanceRef.from_dir`는
    # `ConfigurableClassData` — 모듈명과 클래스명 **문자열** — 만 만든다. import는
    # `rehydrate()`에서만 일어나고 `from_dir`는 그것을 부르지 않는다. 그래서
    # class_name 단언만으로는 `dagster_postgres`가 이미지 의존에서 빠져도, 모듈이
    # 개명돼도 초록이다 — prod daemon은 rehydrate에서 죽는데 CI는 모른다.
    # `rehydrate()` 자체는 engine을 만들고 접속하므로 CI에서 쓸 수 없다. 접속 없이
    # **import와 속성 조회만** 태운다.
    for data, expected in (
        (reference.run_storage_data, "PostgresRunStorage"),
        (reference.event_storage_data, "PostgresEventLogStorage"),
        (reference.schedule_storage_data, "PostgresScheduleStorage"),
    ):
        assert data is not None
        assert data.class_name == expected, (data.module_name, data.class_name)
        module = importlib.import_module(data.module_name)
        assert isinstance(getattr(module, data.class_name), type), data


@pytest.mark.unit
def test_one_job_class_cannot_take_the_whole_queue() -> None:
    """worker run이 큐 전량을 먹지 못하게 묶여 있다.

    `feature_update_request_queue_sensor`는 15초마다 tick하고 tick당 RunRequest를
    최대 10개 낸다 — 그 수가 `max_concurrent_runs`와 **같다**. request마다 run_key가
    다르므로 10개가 전부 별개 run으로 뜨고, `feature_update_request_worker` job에는
    `dagster/max_runtime` tag가 없어 각 run이 전역 6시간을 쓸 수 있다. 그 run은
    슬롯만 잡는 것이 아니다 — 멈춘 upstream 호출이 `async with session.begin():`
    안에 있어 advisory lock 2개와 전용 connection이 run 수명 내내 유지된다.

    슬롯이 만석이면 daemon은 priority sort **이전에** `return []`한다. 즉 만석
    구간에서 우선순위는 아무것도 바꾸지 않고, 배분은 큐 설정에서 강제해야 한다.

    `key`는 sensor가 실제로 찍는 상수에서 **import**해 대조한다 — 리터럴을 다시
    적으면 두 곳이 따로 낡는다. `value`가 없어야 한다: value 없는 항목은 그 key를
    가진 in-progress run **전체**를 세므로, request id가 매번 달라도 worker class
    전체가 묶인다. value를 주면 같은 id를 가진 run만 세어 상한이 무의미해진다.
    """
    from kortravelmap.dagster.sensors import FEATURE_UPDATE_REQUEST_ID_TAG

    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_text(encoding="utf-8"))
    runs = config["concurrency"]["runs"]
    limits = runs["tag_concurrency_limits"]
    assert isinstance(limits, list), limits
    assert limits, limits

    matched = [entry for entry in limits if entry.get("key") == FEATURE_UPDATE_REQUEST_ID_TAG]
    assert len(matched) == 1, (FEATURE_UPDATE_REQUEST_ID_TAG, limits)
    entry = matched[0]
    assert set(entry) == {"key", "limit"}, entry
    assert "value" not in entry, (
        "value를 주면 같은 id를 가진 run만 센다 — request id는 매번 다르므로 "
        "상한이 아무것도 막지 않는다"
    )
    limit = entry["limit"]
    assert type(limit) is int, limit
    assert limit >= 1, limit
    assert limit < runs["max_concurrent_runs"], (
        f"worker 상한 {limit}이 큐 전량 {runs['max_concurrent_runs']}과 같거나 크면 "
        "한 job class가 큐를 전부 먹을 수 있다"
    )


@pytest.mark.unit
def test_the_run_queue_limit_is_declared_and_load_bearing(tmp_path: Path) -> None:
    """동시 실행 상한을 암묵 기본값에 맡기지 않는다 — 그리고 그것이 실제로 지배한다.

    이 값을 선언하지 않아도 Dagster는 `QueuedRunCoordinator`로 큐를 돌린다 —
    `InstanceRef.from_dir`의 기본값이다. 즉 큐는 선언 여부와 무관하게 이미
    우리를 지배하고 있었고, 그 상한만 우리가 모르고 있었다. 2026-09-12 prod
    실측: `_max_concurrent_runs = 10`인데 `_inst_data.config_yaml`이 `{}`다.

    형제 저장소 `kor-travel-weather`가 이 자리에서 두 번 멈췄다. 프로세스가 사라진
    run이 `STARTED`로 남아 슬롯을 영구 점유하고, 컨테이너 교체가 쌓이면 상한이
    "돌지 않는 run"으로 가득 차 daemon이 "Maximum is 10, won't launch more"만
    적는다. 두 번째에는 시간별 수집이 18시간 멈췄다.

    **이 검사의 첫 판은 항진명제였다.** yaml을 직접 조작하고 자기가 만든 헬퍼로
    되읽어 "선언이 지배한다"고 적었는데, 그것은 "dict에 넣은 값을 dict에서 읽으면
    같다"에 불과했다 — Dagster 코드가 한 줄도 돌지 않았다. 적대 리뷰가 네 렌즈에서
    독립적으로 그것을 잡았다. 지금은 Dagster의 실제 resolver
    (`ConcurrencyConfig.from_concurrency_settings`)를 태운다.

    그때 박아 둔 불변식 하나도 틀렸다 — "`runs`를 지우면 `None`"이라고 적었지만
    실제로는 `QueuedRunCoordinator`의 버전 기본값으로 **되돌아간다**(실측: 10).
    그래서 지금은 기본값과도 배포값과도 다른 탐침값으로 그 차이를 본다.

    coordinator class도 함께 박는다. 비-queued coordinator로 바뀌면
    `ConcurrencyConfig`가 `run_queue_config = None`을 만들고 `concurrency > runs`는
    **스키마상 유효한 죽은 설정**이 된다 — 그 상태로 조용히 되돌아가지 않게 한다.
    """
    raw = (ROOT / "docker" / "dagster.yaml").read_text(encoding="utf-8")
    config = yaml.safe_load(raw)
    declared = config["concurrency"]["runs"]["max_concurrent_runs"]
    assert type(declared) is int, declared
    assert declared >= 1, declared
    # `run_coordinator`에 두면 Dagster가 거부한다 — `pools`와 상호 배타다.
    assert "run_coordinator" not in config, config.get("run_coordinator")

    def resolve(concurrency: dict[str, Any]) -> int | None:
        queue = ConcurrencyConfig.from_concurrency_settings(
            concurrency, QueuedRunCoordinator().get_run_queue_config()
        ).run_queue_config
        return None if queue is None else queue.max_concurrent_runs

    assert resolve(config["concurrency"]) == declared

    # 선언한 값이 지배하는지 — 버전 기본값과도, 배포값과도 다른 탐침값으로 본다.
    probe_value = declared + 3
    probe = yaml.safe_load(raw)
    probe["concurrency"]["runs"]["max_concurrent_runs"] = probe_value
    assert resolve(probe["concurrency"]) == probe_value

    # 지우면 파일이 정본이 아니게 된다 — 버전 기본값으로 되돌아간다.
    dropped = yaml.safe_load(raw)
    del dropped["concurrency"]["runs"]
    assert resolve(dropped["concurrency"]) != probe_value, (
        "`concurrency > runs`를 지워도 탐침값이 남는다면 이 파일은 정본이 아니다"
    )

    # coordinator가 queued가 아니면 위 상한은 죽은 설정이 된다.
    #
    # `from_dir`은 저장소 디렉터리에 직접 걸지 않는다 — 그 함수가 앞으로 무엇을
    # 만들지에 이 검사가 의존하게 되면 안 된다. 임시 `DAGSTER_HOME`에 복사해 읽는다.
    home = tmp_path / "queue_home"
    home.mkdir()
    shutil.copyfile(ROOT / "docker" / "dagster.yaml", home / "dagster.yaml")
    reference = InstanceRef.from_dir(str(home))
    assert reference.run_coordinator_data is not None
    assert reference.run_coordinator_data.class_name == "QueuedRunCoordinator", (
        reference.run_coordinator_data
    )


@pytest.mark.unit
def test_tick_history_has_an_upper_bound() -> None:
    """상한이 **없던** tick에 상한을 준다 — 있던 것을 늘리지 않는다.

    처음에는 양쪽에 `purge_after_days: 14`를 주었다. 그것이 틀렸다. Dagster의
    기본값이 두 축에서 반대 부호이기 때문이다(`get_default_tick_retention_settings`,
    실측):

        schedule : 네 status 전부 -1 (영구 보존)
        sensor   : SKIPPED 7일, 나머지 -1

    그리고 bare int는 **네 status 전부**에 적용된다. 즉 sensor에 14를 주는 것은
    이미 7일로 지워지고 있던 것을 14일로 **늘리는** 일이다. 2026-09-12 prod 실측:

        SENSOR   / SKIPPED   18.40 행/분   ← 전체 tick의 93%
        SCHEDULE / 전체       ~1.0 행/분

    sensor SKIPPED를 7 → 14로 올리면 정상상태가 ~185k → ~371k행이 된다. schedule
    쪽 새 상한이 그 +186k를 상쇄하려면 연속 가동 ~129일이 필요한데 파괴적 rebuild
    주기는 훨씬 짧다 — **모든 현실적 구간에서 표를 키운다.** 적대 리뷰가 두 렌즈에서
    독립적으로 이것을 잡았다.

    그래서 이 검사는 리터럴이 아니라 **부호**를 본다: 모든 status에 유한 상한이
    있고, 기본값이 이미 유한했던 곳은 그보다 느슨해지지 않는다. 그리고 판정을
    Dagster의 해석 함수(`get_tick_retention_settings`)에 맡긴다 — bare int든
    status별 dict든 같은 규칙으로 재게 된다.
    """
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_text(encoding="utf-8"))
    retention = config["retention"]
    assert set(retention) == {"schedule", "sensor"}, retention

    for kind, instigator in (
        ("schedule", InstigatorType.SCHEDULE),
        ("sensor", InstigatorType.SENSOR),
    ):
        default = get_default_tick_retention_settings(instigator)
        resolved = get_tick_retention_settings(retention[kind], default)
        assert set(resolved) == set(default), (kind, sorted(s.value for s in resolved))
        for status, days in resolved.items():
            assert days >= 1, (kind, status.value, days)
            previous = default[status]
            # 기본값이 유한했던 status는 그보다 늘리지 않는다. `-1`(영구)이던
            # status는 어떤 유한값이든 개선이다.
            if previous >= 1:
                assert days <= previous, (
                    f"{kind}/{status.value}: 기본값 {previous}일이 이미 유한했는데 "
                    f"{days}일로 늘렸다 — 상한을 주는 자리에서 늘리면 반대 방향이다"
                )
@pytest.mark.unit
def test_local_admin_stack_defaults_schedules_to_stopped() -> None:
    """dev daemon이 prod용 기본 RUNNING schedule로 공유 키 할당량을 태우지 않는다.

    ``schedule_defaults``의 비운영 스택 gate.
    """

    script = _script("scripts/run-admin-stack.sh")
    gate = (
        'KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES='
        '"${KOR_TRAVEL_MAP_DAGSTER_DEFAULT_SCHEDULES:-stopped}"'
    )
    assert gate in script
    # DAGSTER_PROCESS_ENV 수집(KOR_TRAVEL_MAP_*) 전에 정해야 webserver·daemon에 넘어간다.
    assert script.index(gate) < script.index("DAGSTER_PROCESS_ENV=()")


@pytest.mark.unit
def test_local_admin_stack_uses_same_dagster_postgres_config_and_daemon() -> None:
    script = _script("scripts/run-admin-stack.sh")

    assert "KOR_TRAVEL_MAP_API_ENV_FILE" in script
    assert "required API env file is missing" in script
    assert "inline comments are not allowed in API env values" in script
    assert "shared admin proxy secret must be configured only in root env" in script
    assert (
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET must be at least 32 characters "
        "without surrounding whitespace"
    ) in script
    assert "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN" in script
    assert "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN" in script
    assert "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN" in script
    assert "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED" in script
    assert "KOR_TRAVEL_MAP_API_OPS_ACTOR was removed" in script
    assert "ops read, cancel, and fixture tokens must be distinct" in script
    assert "ops principal keys are allowed only in the API package env" in script
    assert "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET" in script
    assert 'cd "$ROOT_DIR/packages/kor-travel-map-api"' in script
    assert "start_bg api env -i" in script
    assert "start_bg web env -i" in script
    assert "start_bg dagster env -i" in script
    assert "start_bg dagster-daemon env -i" in script
    assert '"${API_SHARED_ENV[@]}"' in script
    assert '"${API_SCOPED_ENV[@]}"' in script
    assert '"${FRONTEND_PROCESS_ENV[@]}"' in script
    assert '"${DAGSTER_PROCESS_ENV[@]}"' in script
    assert "KOR_TRAVEL_MAP_FILE_REGISTRY_*" in script
    assert "KOR_TRAVEL_MAP_MOIS_SOURCE_SYNC_TTL_HOURS" in script
    assert 'KOR_TRAVEL_MAP_API_BACKUP_ROOT="$api_backup_root"' in script
    assert 'KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET="$frontend_proxy_secret"' in script
    assert 'install -m 0644 "$ROOT_DIR/docker/dagster.yaml"' in script
    assert "CREATE DATABASE" not in script
    assert "alembic upgrade head" not in script
    assert "loopback local-dev smoke launcher" in script
    assert "must be one strict loopback PostgreSQL DSN" in script
    # 기대 revision은 **파생값**이어야 한다. 리터럴 `300`을 다시 박으면 migration 하나에
    # admin stack이 자기 DB를 거절한다 — 종전에 실제로 그런 상태였다.
    assert "pre-provisioned exact application revision " in script
    assert "pre-provisioned exact application revision 300" not in script
    assert "_application_schema_head()" in script
    assert "KOR_TRAVEL_MAP_APPLICATION_GRAPH" in script
    assert "Dagster metadata database identity is not dedicated" in script
    assert "dagster-webserver" in script
    assert "dagster-daemon" in script
    assert "dagster dev" not in script
    assert 'KOR_TRAVEL_MAP_DAGSTER_PG_URL="$KOR_TRAVEL_MAP_DAGSTER_PG_URL"' in script
    assert "start_bg dagster-daemon env" in script
    assert "ensure_bg_alive dagster-daemon" in script

    host_compose = _script("docker-compose.host.yml")
    assert "KOR_TRAVEL_MAP_HOST_API_INTERNAL_URL" in host_compose


@pytest.mark.unit
def test_local_admin_stack_env_validation_rejects_ambiguous_secrets(tmp_path: Path) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )

    process_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
        "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
        "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
    }

    api_env.write_text(
        "KOR_TRAVEL_MAP_API_BACKUP_ROOT=data/backups\n"
        "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED=false\n"
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=\n"
        "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=\n"
        "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN=\n",
        encoding="utf-8",
    )
    valid = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert valid.returncode == 0, valid.stderr
    assert valid.stdout.strip() == "admin stack environment is valid"

    api_env.write_text(
        "KOR_TRAVEL_MAP_API_BACKUP_ROOT=data/backups # ambiguous\n",
        encoding="utf-8",
    )
    inline_comment = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert inline_comment.returncode != 0
    assert "inline comments are not allowed" in inline_comment.stderr

    api_env.write_text(
        "KOR_TRAVEL_MAP_API_ADMIN_PROXY_SECRET=shared-secret\n",
        encoding="utf-8",
    )
    duplicate_secret_source = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert duplicate_secret_source.returncode != 0
    assert "shared admin proxy secret must be configured only in root env" in (
        duplicate_secret_source.stderr
    )

    api_env.write_text(
        "KOR_TRAVEL_MAP_API_BACKUP_ROOT=data/backups\n",
        encoding="utf-8",
    )
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=' shared-secret '\n",
        encoding="utf-8",
    )
    frontend_whitespace = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert frontend_whitespace.returncode != 0
    assert "must be at least 32 characters without surrounding whitespace" in (
        frontend_whitespace.stderr
    )

    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_OPINET_SERVICE_KEY=stale-secret\n",
        encoding="utf-8",
    )
    removed_provider_key = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert removed_provider_key.returncode != 0
    assert "removed provider runtime key is not allowed" in removed_provider_key.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("extra_lines", "expected_error"),
    [
        (
            "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET=short\n",
            "must be at least 32 characters",
        ),
        (
            "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET="
            "cursor signing secret value 00000000000000000000\n",
            "must contain no whitespace",
        ),
        (
            "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET=shared-secret-at-least-32-characters\n",
            "must be distinct from admin and service credentials",
        ),
        (
            f"KOR_TRAVEL_MAP_API_SERVICE_TOKEN={_CURSOR_SIGNING_SECRET}\n"
            f"KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET={_CURSOR_SIGNING_SECRET}\n",
            "must be distinct from admin and service credentials",
        ),
        (
            f"KOR_TRAVEL_MAP_API_METRICS_TOKEN={_CURSOR_SIGNING_SECRET}\n"
            f"KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET={_CURSOR_SIGNING_SECRET}\n",
            "must be distinct from the metrics credential",
        ),
        (
            f"KOR_TRAVEL_MAP_API_VWORLD_API_KEY={_CURSOR_SIGNING_SECRET}\n"
            f"KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET={_CURSOR_SIGNING_SECRET}\n",
            "must be distinct from the public API key",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN="
            "read-token-00000000000000000000000000000000\n"
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN="
            "cancel-token-000000000000000000000000000000\n"
            f"KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN={_CURSOR_SIGNING_SECRET}\n"
            f"KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET={_CURSOR_SIGNING_SECRET}\n",
            "must be distinct from ops credentials",
        ),
    ],
)
def test_local_admin_stack_validates_cursor_signing_secret(
    tmp_path: Path,
    extra_lines: str,
    expected_error: str,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_PROFILE=local-dev\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=true\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n"
        + extra_lines,
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr


@pytest.mark.unit
def test_local_admin_stack_accepts_local_cursor_signing_secret(
    tmp_path: Path,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_PROFILE=local-dev\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=true\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256="
        f"{_MANUAL_FEATURE_CREATE_DIGEST}\n"
        f"KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET={_CURSOR_SIGNING_SECRET}\n",
        encoding="utf-8",
    )
    frontend_env.write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("api_profile", "root_extra", "expected_error"),
    [
        ("production", "", "loopback local-dev smoke launcher"),
        (
            "local-dev",
            "KOR_TRAVEL_MAP_APPLICATION_FINAL_PERMIT_PATH=/run/forbidden\n",
            "rejects production authority input",
        ),
    ],
)
def test_local_admin_stack_rejects_production_authority_before_children(
    tmp_path: Path,
    api_profile: str,
    root_extra: str,
    expected_error: str,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET="
        "shared-secret-at-least-32-characters\n"
        + root_extra,
        encoding="utf-8",
    )
    api_env.write_text(
        f"KOR_TRAVEL_MAP_API_PROFILE={api_profile}\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr


@pytest.mark.unit
def test_manual_feature_create_launcher_validates_scoped_credential_parity(
    tmp_path: Path,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_PROFILE=local-dev\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256="
        f"{_MANUAL_FEATURE_CREATE_DIGEST}\n",
        encoding="utf-8",
    )
    frontend_env.write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )
    process_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
        "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
        "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
        "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
    }

    valid = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert valid.returncode == 0, valid.stderr
    assert valid.stdout.strip() == "admin stack environment is valid"

    api_env.write_text(
        "KOR_TRAVEL_MAP_API_PROFILE=local-dev\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false\n"
        f"KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256={'0' * 64}\n",
        encoding="utf-8",
    )
    mismatch = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert mismatch.returncode != 0
    assert "raw token SHA-256 must match the API digest" in mismatch.stderr
    combined_output = mismatch.stdout + mismatch.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


@pytest.mark.unit
def test_admin_launcher_unsets_secret_store_manual_create_env_before_children(
    tmp_path: Path,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_PROFILE=local-dev\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n",
        encoding="utf-8",
    )
    frontend_env.write_text("", encoding="utf-8")
    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
            "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN": (
                _MANUAL_FEATURE_CREATE_TOKEN
            ),
            "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": (
                _MANUAL_FEATURE_CREATE_DIGEST
            ),
            "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED": "false",
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "admin stack environment is valid"
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output

    launcher = _script("scripts/run-admin-stack.sh")
    raw_capture = launcher.index(
        'FRONTEND_PROCESS_ENV+=("$name=${!name}")'
    )
    digest_capture = launcher.index(
        'API_SCOPED_ENV+=("$manual_api_key=${!manual_api_key}")'
    )
    unset_boundary = launcher.index(
        "unset \\\n  KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN"
    )
    validate_only = launcher.index("KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY")
    preflight_ports = launcher.index('"$ROOT_DIR/scripts/preflight-ports.sh"')
    database_preflight = launcher.index(
        'echo "verify pre-provisioned local application and Dagster databases"'
    )
    assert max(raw_capture, digest_capture) < unset_boundary
    assert unset_boundary < min(validate_only, preflight_ports, database_preflight)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("alias_name", "alias_value"),
    [
        (
            "KOR_TRAVEL_MAP_OBJECT_STORE_ACCESS_KEY_ID",
            f"prefix-{_MANUAL_FEATURE_CREATE_TOKEN}-suffix",
        ),
        (
            "KOR_TRAVEL_MAP_OBJECT_STORE_SECRET_ACCESS_KEY",
            f"prefix-{_MANUAL_FEATURE_CREATE_DIGEST}-suffix",
        ),
    ],
)
def test_admin_launcher_rejects_process_only_manual_create_alias(
    tmp_path: Path,
    alias_name: str,
    alias_value: str,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_PROFILE=local-dev\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n",
        encoding="utf-8",
    )
    frontend_env.write_text("", encoding="utf-8")

    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
            "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN": (
                _MANUAL_FEATURE_CREATE_TOKEN
            ),
            "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": (
                _MANUAL_FEATURE_CREATE_DIGEST
            ),
            "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED": "false",
            alias_name: alias_value,
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert (
        "manual Feature create credentials must be distinct from exported environment values"
        in result.stderr
    )
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


@pytest.mark.unit
def test_admin_launcher_rejects_api_scoped_manual_create_alias(
    tmp_path: Path,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_PROFILE=local-dev\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256="
        f"{_MANUAL_FEATURE_CREATE_DIGEST}\n"
        "KOR_TRAVEL_MAP_API_BACKUP_ROOT="
        f"prefix-{_MANUAL_FEATURE_CREATE_TOKEN}-suffix\n",
        encoding="utf-8",
    )
    frontend_env.write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "manual Feature create credentials are not allowed in api runtime aliases" in (
        result.stderr
    )
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


@pytest.mark.unit
def test_manual_feature_create_launcher_rejects_root_env_and_ambiguous_flag(
    tmp_path: Path,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n"
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )
    api_env.write_text("", encoding="utf-8")
    frontend_env.write_text("", encoding="utf-8")
    process_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
        "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
        "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
        "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
    }
    root_leak = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert root_leak.returncode != 0
    assert "must not be configured in root env because Dagster reads that file" in (
        root_leak.stderr
    )
    assert _MANUAL_FEATURE_CREATE_TOKEN not in root_leak.stderr

    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=FALSE\n",
        encoding="utf-8",
    )
    ambiguous_flag = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert ambiguous_flag.returncode != 0
    assert "must be exactly true or false" in ambiguous_flag.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("key", "value"),
    [
        (
            "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256",
            _MANUAL_FEATURE_CREATE_DIGEST,
        ),
        ("KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED", "false"),
    ],
)
def test_admin_launcher_rejects_api_only_manual_create_key_in_frontend_dotenv(
    tmp_path: Path,
    key: str,
    value: str,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text("", encoding="utf-8")
    frontend_env.write_text(f"{key}={value}\n", encoding="utf-8")

    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert f"API-only key is not allowed in frontend env: {key}" in result.stderr
    assert value not in result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("public_assignment", "expected_error"),
    [
        (
            f"NEXT_PUBLIC_REUSED_CREDENTIAL={_MANUAL_FEATURE_CREATE_TOKEN}\n",
            "manual Feature create credential must be distinct from public frontend values",
        ),
        (
            "NEXT_PUBLIC_REUSED_CREDENTIAL="
            "${KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN}\n",
            "public frontend env must not reference the manual Feature create credential",
        ),
    ],
)
def test_admin_launcher_rejects_public_manual_create_credential_alias(
    tmp_path: Path,
    public_assignment: str,
    expected_error: str,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_PROFILE=local-dev\n"
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256="
        f"{_MANUAL_FEATURE_CREATE_DIGEST}\n",
        encoding="utf-8",
    )
    frontend_env.write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n"
        + public_assignment,
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


@pytest.mark.unit
@pytest.mark.parametrize(
    ("dotenv_contents", "expected_error"),
    [
        (
            "   export   KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED "
            " = true # accepted by Next\n",
            "API-only key is not allowed in frontend env",
        ),
        (
            f"PRIVATE_CREATE_VALUE={_MANUAL_FEATURE_CREATE_TOKEN}\n"
            "NEXT_PUBLIC_REUSED_CREDENTIAL=prefix-$PRIVATE_CREATE_VALUE-suffix\n",
            "manual Feature create credentials are not allowed in frontend runtime aliases",
        ),
        (
            f"PRIVATE_CREATE_DIGEST={_MANUAL_FEATURE_CREATE_DIGEST}\n"
            "NEXT_PUBLIC_REUSED_DIGEST=prefix-${PRIVATE_CREATE_DIGEST}-suffix\n",
            "manual Feature create credentials are not allowed in frontend runtime aliases",
        ),
        (
            f"PRIVATE_FRONTEND_ALIAS=prefix-{_MANUAL_FEATURE_CREATE_DIGEST}-suffix\n",
            "manual Feature create credentials are not allowed in frontend runtime aliases",
        ),
    ],
)
def test_frontend_dotenv_validator_uses_next_parser_and_expansion(
    tmp_path: Path,
    dotenv_contents: str,
    expected_error: str,
) -> None:
    (tmp_path / ".env.development.local").write_text(
        dotenv_contents,
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            "node",
            "scripts/validate-frontend-manual-create-env.mjs",
            str(tmp_path),
        ],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "NODE_ENV": "development",
        },
        input=(
            f"{_MANUAL_FEATURE_CREATE_TOKEN}\0"
            f"{_MANUAL_FEATURE_CREATE_DIGEST}\0"
        ),
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


@pytest.mark.unit
def test_frontend_dotenv_validator_uses_auto_loaded_raw_for_public_check(
    tmp_path: Path,
) -> None:
    (tmp_path / ".env.development.local").write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n"
        "NEXT_PUBLIC_REUSED_CREDENTIAL="
        "prefix-${KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN}-suffix\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            "node",
            "scripts/validate-frontend-manual-create-env.mjs",
            str(tmp_path),
        ],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "NODE_ENV": "development",
        },
        input="\0\0",
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert (
        "manual Feature create credentials must be distinct from public frontend values"
        in result.stderr
    )
    assert _MANUAL_FEATURE_CREATE_TOKEN not in result.stdout + result.stderr


@pytest.mark.unit
def test_frontend_dotenv_validator_replays_private_process_env_expansion(
    tmp_path: Path,
) -> None:
    (tmp_path / ".env.development.local").write_text(
        "NEXT_PUBLIC_REUSED_CREDENTIAL=$KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET\n",
        encoding="utf-8",
    )
    private_alias = (
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET="
        "prefix-$KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN-suffix"
    )

    result = subprocess.run(
        [
            "node",
            "scripts/validate-frontend-manual-create-env.mjs",
            str(tmp_path),
        ],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "NODE_ENV": "development",
        },
        input=(
            f"{_MANUAL_FEATURE_CREATE_TOKEN}\0"
            f"{_MANUAL_FEATURE_CREATE_DIGEST}\0"
            f"{private_alias}\0"
        ),
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert (
        "manual Feature create credentials must be distinct from public frontend values"
        in result.stderr
    )
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


_PBKDF2_HASH_BODY = "pbkdf2_sha256$310000$c2FsdC1zYWx0LXNhbHQ$ZGlnZXN0LWRpZ2VzdC1kaWdlc3Q"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("hash_value", "expect_ok"),
    [
        pytest.param(
            _PBKDF2_HASH_BODY,
            False,
            id="unescaped-dollar-destroyed-by-expansion",
        ),
        pytest.param(
            "'" + _PBKDF2_HASH_BODY + "'",
            False,
            id="single-quotes-do-not-prevent-expansion",
        ),
        pytest.param(
            _PBKDF2_HASH_BODY.replace("$", "\\$"),
            True,
            id="backslash-escaped-hash-survives",
        ),
    ],
)
def test_frontend_dotenv_validator_rejects_expansion_destroyed_password_hash(
    tmp_path: Path,
    hash_value: str,
    expect_ok: bool,
) -> None:
    r"""dotenv-expand가 pbkdf2 hash의 `$`를 확장해 파괴하면 조용한 401 대신 기동 실패.

    실측(2026-08-31 live e2e): 홑따옴표도 보호하지 못하고 87자 hash가 45자로
    붕괴했다. 유일한 생존 경로는 `\$` 이스케이프다.
    """
    (tmp_path / ".env.development.local").write_text(
        f"KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH={hash_value}\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            "node",
            "scripts/validate-frontend-manual-create-env.mjs",
            str(tmp_path),
        ],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "NODE_ENV": "development",
        },
        input="\0\0",
        check=False,
        capture_output=True,
        text=True,
    )

    if expect_ok:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert "KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH is not a valid" in result.stderr


@pytest.mark.unit
def test_admin_launcher_runs_exact_next_dotenv_validator_before_children() -> None:
    launcher = _script("scripts/run-admin-stack.sh")
    validator = launcher.index("validate-frontend-manual-create-env.mjs")
    credential_unset = launcher.index(
        "unset \\\n  KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN"
    )
    preflight = launcher.index('"$ROOT_DIR/scripts/preflight-ports.sh"')

    assert validator < credential_unset < preflight


@pytest.mark.unit
def test_docker_up_rejects_public_manual_create_credential_reuse(
    tmp_path: Path,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256="
        f"{_MANUAL_FEATURE_CREATE_DIGEST}\n",
        encoding="utf-8",
    )
    frontend_env.write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", "scripts/docker-up.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
            "NEXT_PUBLIC_REUSED_CREDENTIAL": (
                f"prefix-{_MANUAL_FEATURE_CREATE_TOKEN}-suffix"
            ),
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert (
        "manual Feature create credentials must be distinct from public frontend values"
        in result.stderr
    )
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


@pytest.mark.unit
def test_docker_up_rejects_raw_manual_create_token_in_api_env(
    tmp_path: Path,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text("", encoding="utf-8")
    api_env.write_text(
        "  export  KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN "
        f" = {_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )
    frontend_env.write_text("", encoding="utf-8")

    result = subprocess.run(
        ["bash", "scripts/docker-up.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "raw manual Feature create token is not allowed in API env" in result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in result.stdout + result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("leak_target", "expected_error"),
    [
        (
            "root",
            "manual Feature create credentials must be distinct from exported environment values",
        ),
        ("api", "raw manual Feature create token must not appear in API env"),
    ],
)
def test_docker_up_rejects_manual_create_bytes_under_unrelated_env_key(
    tmp_path: Path,
    leak_target: str,
    expected_error: str,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_lines = [
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters",
    ]
    api_lines = [
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false",
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256="
        f"{_MANUAL_FEATURE_CREATE_DIGEST}",
    ]
    leak_line = (
        "UNRELATED_RUNTIME_VALUE="
        f"prefix-{_MANUAL_FEATURE_CREATE_TOKEN}-suffix"
    )
    if leak_target == "root":
        root_lines.append(leak_line)
    else:
        api_lines.append(leak_line)
    root_env.write_text("\n".join(root_lines) + "\n", encoding="utf-8")
    api_env.write_text("\n".join(api_lines) + "\n", encoding="utf-8")
    frontend_env.write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", "scripts/docker-up.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


@pytest.mark.unit
def test_docker_up_rejects_manual_create_mismatch_before_build(tmp_path: Path) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false\n"
        f"KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256={'0' * 64}\n",
        encoding="utf-8",
    )
    frontend_env.write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["bash", "scripts/docker-up.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "raw token SHA-256 must match the API digest" in result.stderr
    assert "docker compose" not in result.stdout
    combined_output = result.stdout + result.stderr
    assert _MANUAL_FEATURE_CREATE_TOKEN not in combined_output
    assert _MANUAL_FEATURE_CREATE_DIGEST not in combined_output


def _run_docker_up_with_database_env(
    tmp_path: Path,
    *,
    overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    frontend_env = tmp_path / "frontend.env"
    root_env.write_text("", encoding="utf-8")
    api_env.write_text(
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED=false\n"
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256="
        f"{_MANUAL_FEATURE_CREATE_DIGEST}\n",
        encoding="utf-8",
    )
    frontend_env.write_text(
        f"KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN={_MANUAL_FEATURE_CREATE_TOKEN}\n",
        encoding="utf-8",
    )
    bootstrap_password = "bootstrap0000000000000000000000000000000000000000000000000000000"
    service_password = "service000000000000000000000000000000000000000000000000000000000"
    metadata_password = "metadata0000000000000000000000000000000000000000000000000000000"
    environment = {
        "PATH": os.environ["PATH"],
        "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
        "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
        "KOR_TRAVEL_MAP_FRONTEND_ENV_FILE": str(frontend_env),
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": "proxy-secret-000000000000000000000000000000000000",
        "KOR_TRAVEL_MAP_POSTGRES_DB": "kor_travel_map",
        "KOR_TRAVEL_MAP_POSTGRES_USER": "kor_travel_map",
        "KOR_TRAVEL_MAP_POSTGRES_PASSWORD": bootstrap_password,
        "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN": (
            "postgresql://kor_travel_map:"
            f"{bootstrap_password}@postgres:5432/kor_travel_map"
        ),
        "KOR_TRAVEL_MAP_SERVICE_PASSWORD": service_password,
        "KOR_TRAVEL_MAP_PG_DSN": (
            "postgresql+asyncpg://ktm_feature_service:"
            f"{service_password}@postgres:5432/kor_travel_map"
        ),
        "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_CONFIRM_DATABASE": "kor_travel_map",
        "KOR_TRAVEL_MAP_DAGSTER_POSTGRES_DB": "kor_travel_map_dagster",
        "KOR_TRAVEL_MAP_DAGSTER_METADATA_USER": "kor_travel_map_dagster",
        "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD": metadata_password,
        "KOR_TRAVEL_MAP_DOCKER_NETWORK": "host",
        "KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL": (
            "postgresql://kor_travel_map_dagster:"
            f"{metadata_password}@127.0.0.1:5432/kor_travel_map_dagster"
        ),
    }
    # `scripts/docker-up.sh`에는 ADR-100 collapse가 아직 닿지 않았다 — 그 launcher는
    # 아래 retired 이름들을 여전히 `require_env`로 요구하므로, 그것을 채워 주지
    # 않으면 이 harness가 preflight 분기에 **도달하지 못하고** 다른 문구로 죽는다.
    # 값은 읽히지 않는 placeholder다(preflight는 collapsed 이름만 본다). launcher가
    # 정리되면 이 bridge는 스스로 빈 사전이 되고 harness는 collapsed 이름만 쓴다.
    launcher_source = _script("scripts/docker-up.sh")
    environment.update(
        {
            retired_name: "not-read-by-the-collapsed-preflight"
            for retired_name in (
                "KOR_TRAVEL_MAP_MIGRATOR_PG_DSN",
                "KOR_TRAVEL_MAP_API_RUNTIME_PG_DSN",
                "KOR_TRAVEL_MAP_DAGSTER_RUNTIME_PG_DSN",
                "KOR_TRAVEL_MAP_MIGRATOR_PASSWORD",
                "KOR_TRAVEL_MAP_API_RUNTIME_PASSWORD",
                "KOR_TRAVEL_MAP_DAGSTER_RUNTIME_PASSWORD",
            )
            if retired_name in launcher_source
        }
    )
    environment.update(overrides or {})
    return subprocess.run(
        ["bash", "scripts/docker-up.sh"],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("dsn_name", "dsn", "expected_error"),
    [
        # ADR-100: 세 DSN이 하나가 됐어도 "이 DSN은 선언된 login/password/DB에
        # 결박된다"는 세 갈래는 그대로 남는다 — 비밀번호가 다른 principal 것,
        # login이 다른 role, DB가 다른 이름. 문구를 row별로 못박아 두면 어떤 row가
        # 더 이른 검사에서 죽어 "엉뚱한 이유로 초록"이 되는 것을 잡는다.
        (
            "KOR_TRAVEL_MAP_PG_DSN",
            "postgresql+asyncpg://ktm_feature_service:"
            "metadata0000000000000000000000000000000000000000000000000000000@"
            "postgres:5432/kor_travel_map",
            "KOR_TRAVEL_MAP_PG_DSN credential does not match "
            "KOR_TRAVEL_MAP_SERVICE_PASSWORD and its dedicated login",
        ),
        (
            "KOR_TRAVEL_MAP_PG_DSN",
            "postgresql+asyncpg://wrong_login:"
            "service000000000000000000000000000000000000000000000000000000000@"
            "postgres:5432/kor_travel_map",
            "KOR_TRAVEL_MAP_PG_DSN credential does not match "
            "KOR_TRAVEL_MAP_SERVICE_PASSWORD and its dedicated login",
        ),
        (
            "KOR_TRAVEL_MAP_PG_DSN",
            "postgresql+asyncpg://ktm_feature_service:"
            "service000000000000000000000000000000000000000000000000000000000@"
            "postgres:5432/wrong_database",
            "KOR_TRAVEL_MAP_PG_DSN database does not match "
            "KOR_TRAVEL_MAP_POSTGRES_DB",
        ),
        (
            "KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL",
            "postgresql://kor_travel_map_dagster:"
            "bootstrap0000000000000000000000000000000000000000000000000000000@"
            "127.0.0.1:5432/kor_travel_map_dagster",
            "KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL credential does not match "
            "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD and its dedicated login",
        ),
    ],
)
def test_docker_up_binds_each_database_dsn_to_declared_credential_before_launch(
    tmp_path: Path,
    dsn_name: str,
    dsn: str,
    expected_error: str,
) -> None:
    result = _run_docker_up_with_database_env(
        tmp_path,
        overrides={dsn_name: dsn},
    )

    assert result.returncode != 0
    assert expected_error in result.stderr
    assert "preflight-ports" not in result.stdout + result.stderr


@pytest.mark.unit
def test_docker_up_rejects_declared_database_credential_reuse_before_launch(
    tmp_path: Path,
) -> None:
    # ADR-100: 쌍 목록이 5개 이름에서 3개로 줄었지만 service login과 Dagster
    # metadata login은 **여전히 서로 다른 비밀번호여야** 한다. 이 쌍이 살아 있는
    # 쌍이다(비교가 자기 자신이 되지 않는다).
    shared_password = "shared000000000000000000000000000000000000000000000000000000000"
    result = _run_docker_up_with_database_env(
        tmp_path,
        overrides={
            "KOR_TRAVEL_MAP_SERVICE_PASSWORD": shared_password,
            "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD": shared_password,
        },
    )

    assert result.returncode != 0
    assert "database credentials must be pairwise distinct" in result.stderr
    assert "preflight-ports" not in result.stdout + result.stderr


@pytest.mark.unit
def test_docker_up_keeps_real_manual_create_credentials_out_of_build_children() -> None:
    launcher = _script("scripts/docker-up.sh")
    capture_boundary = launcher.index(
        'manual_create_raw="$KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN"'
    )
    unset_boundary = launcher.index(
        "unset \\\n  KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN"
    )
    git_boundary = launcher.index('git -C "$ROOT_DIR" rev-parse HEAD')
    preflight_boundary = launcher.index('"$ROOT_DIR/scripts/preflight-ports.sh"')
    build_boundary = launcher.index(
        'KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN='
        'manual-feature-create-build-placeholder'
    )
    runtime_boundary = launcher.index(
        'KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN="$manual_create_raw"',
        build_boundary,
    )
    no_build_boundary = launcher.index('up -d --no-build', runtime_boundary)
    clear_boundary = launcher.index('manual_create_raw=""')
    status_boundary = launcher.index(
        'KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN='
        'manual-feature-create-build-placeholder',
        clear_boundary,
    )

    assert capture_boundary < unset_boundary < git_boundary < preflight_boundary
    assert preflight_boundary < build_boundary < runtime_boundary < no_build_boundary
    assert no_build_boundary < clear_boundary
    assert clear_boundary < status_boundary
    assert "manual-feature-create-build-placeholder" in launcher
    assert "up -d --build" not in launcher


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ops_lines", "expected_error"),
    [
        (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=read-token-00000000000000000000000000000000\n",
            "must be configured together",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=\n",
            "must be configured together",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=\n",
            "must be configured together",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=\n"
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=cancel-token-000000000000000000000000000000\n",
                "must all be empty or all be non-empty",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=short\n"
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=cancel-token-000000000000000000000000000000\n",
            "must be at least 32 characters",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=read token-00000000000000000000000000000000\n"
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=cancel-token-000000000000000000000000000000\n",
            "must contain no whitespace",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=same-token-00000000000000000000000000000000\n"
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=same-token-00000000000000000000000000000000\n",
                "ops read, cancel, and fixture tokens must be distinct",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED=true\n",
            "required but read/cancel/fixture tokens are absent",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED=true\n"
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=\n"
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=\n",
            "required but read/cancel/fixture tokens are empty",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED=TRUE\n",
            "must be exactly true or false",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_ACTOR=service:pinvi\n",
            "KOR_TRAVEL_MAP_API_OPS_ACTOR was removed",
        ),
        (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=shared-secret-at-least-32-characters\n"
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=cancel-token-000000000000000000000000000000\n",
            "distinct from the admin proxy secret",
        ),
        (
            "KOR_TRAVEL_MAP_API_SERVICE_TOKEN=read-token-00000000000000000000000000000000\n"
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=read-token-00000000000000000000000000000000\n"
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=cancel-token-000000000000000000000000000000\n",
            "distinct from the service token",
        ),
    ],
)
def test_local_admin_stack_rejects_invalid_ops_principal_pair(
    tmp_path: Path,
    ops_lines: str,
    expected_error: str,
) -> None:
    root_env = tmp_path / "root.env"
    api_env = tmp_path / "api.env"
    root_env.write_text(
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET=shared-secret-at-least-32-characters\n",
        encoding="utf-8",
    )
    if (
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=" in ops_lines
        and "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=" in ops_lines
        and "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN=" not in ops_lines
    ):
        fixture_token = _OPS_FIXTURE_TOKEN
        if (
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN=\n" in ops_lines
            and "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN=\n" in ops_lines
        ):
            fixture_token = ""
        ops_lines += f"KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN={fixture_token}\n"
    api_env.write_text(ops_lines, encoding="utf-8")

    result = subprocess.run(
        ["bash", "scripts/run-admin-stack.sh"],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "KOR_TRAVEL_MAP_ENV_FILE": str(root_env),
            "KOR_TRAVEL_MAP_API_ENV_FILE": str(api_env),
            "KOR_TRAVEL_MAP_ADMIN_STACK_VALIDATE_ONLY": "1",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr


@pytest.mark.unit
@pytest.mark.parametrize("raw_value", ["", _MANUAL_FEATURE_CREATE_TOKEN])
def test_api_container_rejects_manual_create_raw_token_before_migration(
    raw_value: str,
) -> None:
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env={
            **_API_IMAGE_ENV,
            "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN": raw_value,
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "raw manual Feature create token must not enter API container" in (
        result.stderr
    )
    assert raw_value not in result.stderr or raw_value == ""
    assert "alembic" not in result.stderr


@pytest.mark.unit
def test_api_container_requires_manual_create_digest_with_false_production_flag() -> None:
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env={
            **_API_IMAGE_ENV,
            "KOR_TRAVEL_MAP_API_PROFILE": "production",
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": (
                "shared-secret-at-least-32-characters"
            ),
            "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED": "false",
            "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED": "false",
            "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED": "false",
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert (
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256 must be configured"
        in result.stderr
    )
    assert "alembic" not in result.stderr


@pytest.mark.unit
def test_api_entrypoint_settings_credential_preflight_precedes_migration() -> None:
    entrypoint = _script("docker/api-entrypoint.sh")
    raw_rejection = entrypoint.index(
        "raw manual Feature create token must not enter API container"
    )
    settings_preflight = entrypoint.index("kortravelmap.api.settings_check || exit 1")
    credential_unset = entrypoint.index(
        "unset \\\n  KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256"
    )
    migration = entrypoint.index("alembic upgrade head")
    runtime_privileges = entrypoint.index("kortravelmap.infra.runtime_privileges")
    credential_restore = entrypoint.index(
        'export KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256='
    )
    uvicorn = entrypoint.index("kortravelmap.api.app:app")
    assert raw_rejection < settings_preflight < credential_unset < migration
    assert migration < runtime_privileges < credential_restore < uvicorn


@pytest.mark.unit
def test_api_entrypoint_exposes_manual_create_settings_only_to_app_runtime(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    evidence = tmp_path / "child-env.txt"
    recorder = (
        'digest_state=unset\n'
        'digest_value=""\n'
        'flag_state=unset\n'
        'flag_value=""\n'
        'if [ "${KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256+x}" = x ]; then\n'
        '  digest_state=set\n'
        '  digest_value="$KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256"\n'
        'fi\n'
        'if [ "${KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED+x}" = x ]; then\n'
        '  flag_state=set\n'
        '  flag_value="$KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED"\n'
        'fi\n'
        'printf "%s|%s|%s|%s|%s\\n" "$label" "$digest_state" '
        '"$digest_value" "$flag_state" "$flag_value" >>"$EVIDENCE"\n'
    )
    alembic_stub = bin_dir / "alembic"
    alembic_stub.write_text(
        "#!/bin/sh\n"
        'label="alembic-${1:-unknown}"\n'
        f"{recorder}"
        'if [ "${1:-}" = "current" ]; then echo "0224_c7_external_system_scope"; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    python_stub = bin_dir / "python"
    python_stub.write_text(
        "#!/bin/sh\n"
        'if [ "${1:-}" = "-I" ]; then shift; fi\n'
        'if [ "${1:-}" = "-m" ] && [ "${2:-}" = "alembic" ]; then\n'
        "  shift 2\n"
        f"  exec '{alembic_stub}' \"$@\"\n"
        "fi\n"
        'if [ "${1:-}" = "-m" ] && [ "${2:-}" = "kortravelmap.api.settings_check" ]; then\n'
        "  label=settings-preflight\n"
        "  cat >/dev/null\n"
        'elif [ "${1:-}" = "-m" ] '
        '&& [ "${2:-}" = "kortravelmap.infra.runtime_privileges" ]; then\n'
        "  label=runtime-privileges\n"
        'elif [ "${1:-}" = "-m" ] && [ "${2:-}" = "uvicorn" ]; then\n'
        "  label=uvicorn\n"
        "else\n"
        "  label=python-other\n"
        "fi\n"
        f"{recorder}"
        "exit 0\n",
        encoding="utf-8",
    )
    python_stub.chmod(0o755)
    alembic_stub.chmod(0o755)

    result = _run_entrypoint(
        f"{bin_dir}:{os.environ['PATH']}",
        {
            "EVIDENCE": str(evidence),
            "KOR_TRAVEL_MAP_API_PROFILE": "local-dev",
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": (
                "shared-secret-at-least-32-characters"
            ),
            "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED": "false",
            "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED": "false",
            "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": (
                _MANUAL_FEATURE_CREATE_DIGEST
            ),
            "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED": "false",
            "KOR_TRAVEL_MAP_PG_DSN": "postgresql://service/db",
        },
    )

    assert result.returncode == 0, result.stderr
    rows = [line.split("|") for line in evidence.read_text(encoding="utf-8").splitlines()]
    by_label = {row[0]: row[1:] for row in rows}
    assert by_label["settings-preflight"] == [
        "set",
        _MANUAL_FEATURE_CREATE_DIGEST,
        "set",
        "false",
    ]
    for label in ("alembic-current", "alembic-upgrade", "runtime-privileges"):
        assert by_label[label] == ["unset", "", "unset", ""]
    assert by_label["uvicorn"] == [
        "set",
        _MANUAL_FEATURE_CREATE_DIGEST,
        "set",
        "false",
    ]


@pytest.mark.unit
def test_api_container_rejects_stale_provider_env_even_when_empty() -> None:
    process_env = {
        **_API_IMAGE_ENV,
        "KOR_TRAVEL_MAP_API_OPINET_SERVICE_KEY": "",
    }
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "removed provider runtime key must not enter API container" in result.stderr


@pytest.mark.unit
def test_api_container_rejects_legacy_root_ops_principal() -> None:
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env={
            **_API_IMAGE_ENV,
            "KOR_TRAVEL_MAP_OPS_TOKEN": "legacy-secret",
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "legacy root ops principal keys" in result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    "proxy_secret",
    [None, "", " shared-secret", "shared-secret "],
)
def test_api_container_requires_unambiguous_proxy_secret(
    proxy_secret: str | None,
) -> None:
    process_env = dict(_API_IMAGE_ENV)
    if proxy_secret is not None:
        process_env["KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET"] = proxy_secret
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env=process_env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "must be at least 32 characters without surrounding whitespace" in (
        result.stderr
    )


@pytest.mark.unit
def test_api_container_rejects_legacy_duplicate_proxy_secret() -> None:
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env={
            **_API_IMAGE_ENV,
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": "shared-secret",
            "KOR_TRAVEL_MAP_API_ADMIN_PROXY_SECRET": "shared-secret",
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "legacy API-specific admin proxy secret" in result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ops_env", "expected_error"),
    [
        (
            {
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": (
                    "read-token-00000000000000000000000000000000"
                )
            },
            "must be configured together",
        ),
        (
            {"KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": ""},
            "must be configured together",
        ),
        (
            {"KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": ""},
            "must be configured together",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": "",
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": (
                    "cancel-token-000000000000000000000000000000"
                ),
            },
                "must all be empty or all be non-empty",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": "short",
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": (
                    "cancel-token-000000000000000000000000000000"
                ),
            },
            "must be at least 32 characters",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": (
                    "read token-00000000000000000000000000000000"
                ),
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": (
                    "cancel-token-000000000000000000000000000000"
                ),
            },
            "must contain no whitespace",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": (
                    "same-token-00000000000000000000000000000000"
                ),
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": (
                    "same-token-00000000000000000000000000000000"
                ),
            },
            "ops read, cancel, and fixture tokens must be distinct",
        ),
        (
            {"KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED": "true"},
            "required but read/cancel/fixture tokens are absent",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED": "true",
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": "",
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": "",
            },
            "required but read/cancel/fixture tokens are empty",
        ),
        (
            {"KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED": ""},
            "must be exactly true or false",
        ),
        (
            {"KOR_TRAVEL_MAP_API_OPS_ACTOR": ""},
            "KOR_TRAVEL_MAP_API_OPS_ACTOR was removed",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": (
                    "shared-secret-at-least-32-characters"
                ),
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": (
                    "cancel-token-000000000000000000000000000000"
                ),
            },
            "distinct from the admin proxy secret",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_SERVICE_TOKEN": (
                    "read-token-00000000000000000000000000000000"
                ),
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": (
                    "read-token-00000000000000000000000000000000"
                ),
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": (
                    "cancel-token-000000000000000000000000000000"
                ),
            },
            "distinct from the service token",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_SERVICE_TOKEN": (
                    "shared-secret-at-least-32-characters"
                ),
            },
            "must be distinct from KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET",
        ),
    ],
)
def test_api_container_rejects_invalid_ops_principal_pair(
    ops_env: dict[str, str],
    expected_error: str,
) -> None:
    if (
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN" in ops_env
        and "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN" in ops_env
        and "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN" not in ops_env
    ):
        fixture_token = _OPS_FIXTURE_TOKEN
        if (
            ops_env["KOR_TRAVEL_MAP_API_OPS_READ_TOKEN"] == ""
            and ops_env["KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN"] == ""
        ):
            fixture_token = ""
        ops_env = {
            **ops_env,
            "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN": fixture_token,
        }
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env={
            **_API_IMAGE_ENV,
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": (
                "shared-secret-at-least-32-characters"
            ),
            **ops_env,
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr


def _entrypoint_stub_path(tmp_path: Path) -> str:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("alembic", "python"):
        command = bin_dir / name
        command.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        command.chmod(0o755)
    return f"{bin_dir}:{os.environ['PATH']}"


_MIGRATION_BASE_ENV: Final = {
    "KOR_TRAVEL_MAP_API_PROFILE": "local-dev",
    "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": "shared-secret-at-least-32-characters",
    "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": "",
    "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": "",
    "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN": "",
    "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED": "false",
    # ADR-100: alembic과 API runtime은 한 LOGIN(`ktm_feature_service`)이므로 DSN도
    # 하나다. entrypoint의 `${KOR_TRAVEL_MAP_PG_DSN:?...}`가 profile과 무관하게
    # 이 값을 요구한다. Entrypoint unit stub은 접속하지 않으므로 식별자만 있는
    # dummy를 준다.
    "KOR_TRAVEL_MAP_PG_DSN": "postgresql://service@example.invalid/ktm",
}


def _migration_stub_path(
    tmp_path: Path,
    *,
    image_head: str,
    heads_script: str | None = None,
    current_script: str | None = None,
) -> tuple[str, Path]:
    """`alembic heads`가 ``image_head``를 내고, `upgrade`는 흔적을 남기는 stub.

    흔적 파일이 있으면 **DB를 건드렸다**는 뜻이다. 게이트가 막았는지 여부를 이걸로 판정한다.
    ``heads_script``/``current_script``를 주면 해당 분기를 통째로 바꾼다
    (multi-head·실행 실패·stale-image 재현용).
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    marker = tmp_path / "upgrade-ran"
    heads_body = heads_script if heads_script is not None else f"echo '{image_head} (head)'"
    current_body = current_script if current_script is not None else "true"
    alembic = bin_dir / "alembic"
    alembic.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        f"  heads) {heads_body} ;;\n"
        f"  current) {current_body} ;;\n"
        f"  upgrade) echo ran > '{marker}' ;;\n"
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    alembic.chmod(0o755)
    python = bin_dir / "python"
    python.write_text(
        "#!/bin/sh\n"
        "if [ \"${1:-}\" = -I ] && [ \"${2:-}\" = -m ] "
        "&& [ \"${3:-}\" = alembic ]; then\n"
        "  shift 3\n"
        "  exec \"$(dirname \"$0\")/alembic\" \"$@\"\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    python.chmod(0o755)
    return f"{bin_dir}:{os.environ['PATH']}", marker


def _run_entrypoint(path: str, extra: dict[str, str]) -> subprocess.CompletedProcess[str]:
    stub_bin = Path(path.split(":", 1)[0])
    entrypoint = stub_bin.parent / "api-entrypoint-under-test.sh"
    source = (ROOT / "docker" / "api-entrypoint.sh").read_text(encoding="utf-8")
    source = source.replace("/usr/local/bin/", f"{stub_bin}/").replace(
        "/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin",
        path,
    )
    entrypoint.write_text(source, encoding="utf-8")
    # ADR-100: production일 때 migration DSN을 빼던 분기는 삭제했다. 그 분기는
    # "production API는 migrator DSN이 env에 있기만 해도 거부한다"를 통과시키기
    # 위한 것이었고, 그 거절이 사라진 지금 남은 하나의 DSN을 production에서 빼면
    # `${KOR_TRAVEL_MAP_PG_DSN:?...}`가 모든 production 검사를 같은 문구로
    # 죽인다(= 아래 모든 production 검사가 주제와 무관하게 초록/빨강이 된다).
    base_env = dict(_MIGRATION_BASE_ENV)
    return subprocess.run(
        ["sh", str(entrypoint)],
        cwd=ROOT,
        env={
            "PATH": path,
            "PYTHONNOUSERSITE": "1",
            **base_env,
            **extra,
        },
        check=False,
        capture_output=True,
        text=True,
    )


def _image_layout_300_only(tmp_path: Path) -> Path:
    """최종 API image처럼 active root 300만 둔다."""
    image_root = tmp_path / "image"
    (image_root / "docker").mkdir(parents=True)
    (image_root / "alembic" / "versions").mkdir(parents=True)
    (image_root / "docker" / "api-entrypoint.sh").write_bytes(
        (ROOT / "docker" / "api-entrypoint.sh").read_bytes()
    )
    (image_root / "alembic" / "versions" / "400_schema_baseline.py").touch()
    return image_root


def _run_image_layout_entrypoint(
    image_root: Path,
    path: str,
    extra: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    stub_bin = Path(path.split(":", 1)[0])
    entrypoint = stub_bin.parent / "image-api-entrypoint-under-test.sh"
    entrypoint.write_text(
        (image_root / "docker" / "api-entrypoint.sh")
        .read_text(encoding="utf-8")
        .replace("/usr/local/bin/", f"{stub_bin}/"),
        encoding="utf-8",
    )
    return subprocess.run(
        ["sh", str(entrypoint)],
        cwd=image_root,
        env={"PATH": path, **_MIGRATION_BASE_ENV, **extra},
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.unit
def test_api_container_bounds_generic_upgrade_failure_retries(
    tmp_path: Path,
) -> None:
    """active 300 경로 밖의 historic failure 분류를 runtime에 남기지 않는다."""
    head = "0225_tvn40c_physical_removal"
    path, marker = _migration_stub_path(tmp_path, image_head=head)
    alembic = tmp_path / "bin" / "alembic"
    alembic.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        f"  heads) echo '{head} (head)' ;;\n"
        "  current) true ;;\n"
        "  upgrade)\n"
        f"    echo ran >> '{marker}'\n"
        "    echo 'sqlalchemy.exc.InternalError: tvn40 identity mapping: unmapped/ambiguous "
        "legacy rows - detached=1 no_candidate=0 multi_candidate=0 no_evidence=0"
        " item_claimed_twice=0 (legacy_total=4424).' >&2\n"
        "    exit 1 ;;\n"
        "esac\n"
        "exit 0\n",
        encoding="utf-8",
    )
    result = _run_entrypoint(
        path,
        {
            "KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD": head,
            "KOR_TRAVEL_MAP_MIGRATION_RETRIES": "5",
            "KOR_TRAVEL_MAP_MIGRATION_RETRY_SLEEP_SECONDS": "0",
        },
    )
    assert result.returncode != 0
    assert marker.read_text(encoding="utf-8").count("ran") == 5
    assert "retrying (1/5)" in result.stderr, result.stderr
    assert "failed after 5 attempts" in result.stderr
    # 원문 stderr(원인별 count)가 그대로 보인다.
    assert "detached=1" in result.stderr


@pytest.mark.unit
def test_api_container_refuses_image_whose_alembic_head_differs(tmp_path: Path) -> None:
    """이미지의 alembic head가 기대값과 다르면 **DB를 건드리기 전에** 죽어야 한다.

    2026-08-03 prod 사고 재현이다. pin은 목표 revision을 가리켰는데 실제로는 chain이
    `0072`까지만 담긴 옛 이미지가 배포됐고, entrypoint가 조건 없이 `alembic upgrade head`를
    돌려 prod를 `0063` -> `0072`로 올린 뒤 **오류 없이** 끝냈다(그 이미지 기준으로는
    head가 맞으니까). `0072`는 공개 큐레이션 링크를 신뢰 불가로 두고 `0073`이 복구하는
    구조라 공개 표면이 0건이 됐다.

    핵심은 종료 코드가 아니라 **upgrade가 실행되지 않았다는 것**이다. 실행됐다면 이미
    중간 상태가 만들어졌고, 그 지점에는 되돌릴 길이 없다.
    """
    path, marker = _migration_stub_path(tmp_path, image_head="0072_curation_provenance")
    result = _run_entrypoint(
        path,
        {"KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD": "0078_cache_target_gc_observe"},
    )

    assert result.returncode != 0, result.stdout
    assert not marker.exists(), (
        "head가 어긋나는데 alembic upgrade가 실행됐다 — DB가 이미 중간 상태로 갔다."
    )
    assert "0072_curation_provenance" in result.stderr
    assert "0078_cache_target_gc_observe" in result.stderr


@pytest.mark.unit
def test_api_container_migrates_when_alembic_head_matches(tmp_path: Path) -> None:
    """기대값과 같으면 평소대로 migration을 돌린다 — 게이트가 정상 배포를 막으면 안 된다."""
    path, marker = _migration_stub_path(
        tmp_path, image_head="0078_cache_target_gc_observe"
    )
    result = _run_entrypoint(
        path,
        {"KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD": "0078_cache_target_gc_observe"},
    )

    assert result.returncode == 0, result.stderr
    assert marker.exists(), "head가 일치하는데 migration이 실행되지 않았다."


@pytest.mark.unit
@pytest.mark.parametrize(
    ("api_profile", "migration_label", "expected_migration_role_state"),
    [
        # production의 migration 단계 child는 이제 `alembic heads` 비교 하나다.
        # 그 gate는 profile 분기의 `unset` **직후**에 돌므로, 이 검사가 재는 성질은
        # 그대로다 — 스위치는 걷히고 DSN은 남는다.
        ("production", "alembic-heads", "unset"),
        ("local-dev", "alembic-upgrade", "set"),
    ],
)
def test_api_entrypoint_keeps_the_single_dsn_but_strips_the_schema_owner_switch(
    tmp_path: Path,
    api_profile: str,
    migration_label: str,
    expected_migration_role_state: str,
) -> None:
    """ADR-100 이후 이 자리에 남은 **유일한** 구분을 잰다.

    이 검사는 `test_production_api_rejects_migrator_credential_before_permit`을
    대체한다. 그 검사의 주제 — "production API는 `KOR_TRAVEL_MAP_MIGRATOR_PG_DSN`이
    env에 있기만 해도 기동을 거부한다" — 는 세 DSN이 한 이름이 되면서 소멸했다.
    금지할 두 번째 이름이 없고, 이름만 옮기면 "production은 자기가 요구하는 DSN을
    받으면 기동을 거부해야 한다"로 **뒤집힌다**.

    같은 자리에 살아 있는 구분은 두 가지다.

    1. `KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE`은 profile로 갈린다. production은
       migration을 소유하지 않으므로(별도 fresh-init one-shot 소유) 그 스위치를
       걷어내고, local-dev convenience migration만 켠다. host env가 `true`를 주입해도
       production migration 단계 child에는 전달되지 않아야 한다.
    2. 그 스위치는 exec 전에 **항상** 걷지만 DSN은 **남겨야 한다.** 종전 entrypoint는
       exec 전에 per-role DSN 두 개를 unset했다. 그 unset을 통합된 이름으로 그대로
       옮기면 uvicorn이 DB 자격 없이 뜨고, 이 검사가 그때 빨개진다.
    """

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    evidence = tmp_path / "child-env.txt"
    runtime_dsn = "postgresql+asyncpg://ktm_feature_service@example.invalid/ktm"
    recorder = (
        'role_state=unset\n'
        'role_value=""\n'
        'if [ "${KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE+x}" = x ]; then\n'
        '  role_state=set\n'
        '  role_value="$KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE"\n'
        'fi\n'
        'dsn_state=unset\n'
        'dsn_value=""\n'
        'if [ "${KOR_TRAVEL_MAP_PG_DSN+x}" = x ]; then\n'
        '  dsn_state=set\n'
        '  dsn_value="$KOR_TRAVEL_MAP_PG_DSN"\n'
        'fi\n'
        'printf "%s|%s|%s|%s|%s\\n" "$label" "$role_state" "$role_value" '
        '"$dsn_state" "$dsn_value" >>"$EVIDENCE"\n'
    )
    python_stub = bin_dir / "python"
    python_stub.write_text(
        "#!/bin/sh\n"
        'if [ "${1:-}" = "-I" ]; then shift; fi\n'
        'if [ "${1:-}" = "-m" ] && [ "${2:-}" = "alembic" ]; then\n'
        '  label="alembic-${3:-unknown}"\n'
        f"{recorder}"
        '  if [ "${3:-}" = "heads" ]; then echo "300 (head)"; fi\n'
        "  exit 0\n"
        "fi\n"
        'if [ "${1:-}" = "-m" ] && [ "${2:-}" = "kortravelmap.api.settings_check" ]; then\n'
        "  label=settings-preflight\n"
        "  cat >/dev/null\n"
        'elif [ "${1:-}" = "-m" ] && [ "${2:-}" = "uvicorn" ]; then\n'
        "  label=uvicorn\n"
        'elif [ "${1:-}" = "-m" ]; then\n'
        '  label="module-${2:-unknown}"\n'
        "else\n"
        "  label=python-other\n"
        "fi\n"
        f"{recorder}"
        "exit 0\n",
        encoding="utf-8",
    )
    python_stub.chmod(0o755)

    extra = {
        "EVIDENCE": str(evidence),
        "KOR_TRAVEL_MAP_API_PROFILE": api_profile,
        "KOR_TRAVEL_MAP_PG_DSN": runtime_dsn,
        # 배포 env가 schema-owner 스위치를 주입한 상황을 재현한다.
        "KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE": "true",
        "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED": "false",
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED": "false",
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": "a" * 64,
    }
    if api_profile == "production":
        extra["KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD"] = "300"
    result = _run_entrypoint(f"{bin_dir}:{os.environ['PATH']}", extra)

    assert result.returncode == 0, result.stderr
    rows = [line.split("|") for line in evidence.read_text(encoding="utf-8").splitlines()]
    by_label = {row[0]: row[1:] for row in rows}

    migration_child = by_label[migration_label]
    assert migration_child[0] == expected_migration_role_state, by_label
    # migration 단계도 DSN은 받는다 — 걷는 대상은 스위치뿐이다.
    assert migration_child[2:] == ["set", runtime_dsn], by_label

    # exec 대상(uvicorn)은 스위치를 절대 못 보고 DSN은 반드시 본다.
    assert by_label["uvicorn"] == ["unset", "", "set", runtime_dsn], by_label


@pytest.mark.unit
@pytest.mark.parametrize("mode_value", ["none", "auto", "off", ""])
def test_api_container_rejects_removed_migration_mode_env(
    tmp_path: Path, mode_value: str
) -> None:
    """`KOR_TRAVEL_MAP_MIGRATION_MODE`는 제거됐다 — 어떤 값이든 거부한다.

    `MODE=none`(orchestrator 소유 migration)은 명분이던 H35 typed helper가 같은 사고
    대응에서 사문화되며 소비자 없는 fail-open 스위치만 남았다(적대 리뷰 F2). 조용히
    무시하면 none을 기대한 배포에서 migration이 몰래 돌게 되므로, 설정 자체를 거부한다.
    """
    path, marker = _migration_stub_path(
        tmp_path, image_head="0078_cache_target_gc_observe"
    )
    result = _run_entrypoint(path, {"KOR_TRAVEL_MAP_MIGRATION_MODE": mode_value})

    assert result.returncode != 0, result.stdout
    assert not marker.exists(), "제거된 MODE env가 설정됐는데 migration이 실행됐다."
    assert "was removed" in result.stderr


@pytest.mark.unit
def test_api_container_rejects_set_but_empty_expected_head(tmp_path: Path) -> None:
    """set-but-empty가 조용히 게이트를 끄면 안 된다 (적대 리뷰 결함 2).

    compose의 `${HOST_VAR:-}` 패턴에서 host env가 누락되면 빈 값이 들어온다. 그때
    EXPECTED_HEAD 검사가 무음으로 사라진다 — pin 전달 실패가 곧 게이트 해제가 된다.
    같은 스크립트의 profile 검사가 세운 set-vs-unset 규약대로 빈 값을 거부한다.
    """
    path, marker = _migration_stub_path(
        tmp_path, image_head="0078_cache_target_gc_observe"
    )
    result = _run_entrypoint(path, {"KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD": ""})

    assert result.returncode != 0, result.stdout
    assert not marker.exists(), "EXPECTED_HEAD가 빈 값인데 migration이 실행됐다."


@pytest.mark.unit
def test_api_container_fails_fast_for_unknown_active_graph_revision(tmp_path: Path) -> None:
    """active 300 image 밖 revision은 retry나 archive replay 없이 거부한다."""
    path, marker = _migration_stub_path(
        tmp_path,
        image_head="0104_tvn36_final_fence",
        current_script=(
            "echo \"FAILED: Can't locate revision identified by "
            "'0300_future_generation'\"; exit 255"
        ),
    )
    result = _run_entrypoint(path, {})

    assert result.returncode != 0, result.stdout
    assert not marker.exists(), "unsupported revision인데 upgrade가 실행됐다."
    assert "unsupported by this image" in result.stderr
    assert "Can't locate revision" in result.stderr, (
        "실제 alembic 오류 원문이 로그에 없다 — 운영자가 원인을 추적할 수 없다."
    )
    assert "retrying" not in result.stderr, "영구 오류를 retry 루프로 두드렸다."


@pytest.mark.unit
def test_api_container_rejects_retired_0236_and_requires_fresh_rebuild(
    tmp_path: Path,
) -> None:
    """exact 0236도 in-place로 수리하지 않고 destructive fresh만 안내한다."""
    path, marker = _migration_stub_path(
        tmp_path,
        image_head="0104_tvn36_final_fence",
        current_script=(
            "echo \"FAILED: Can't locate revision identified by "
            "'0236_tvn41s_compaction_drained'\"; exit 255"
        ),
    )
    result = _run_entrypoint(path, {})

    assert result.returncode != 0, result.stdout
    assert not marker.exists(), "퇴역 revision인데 upgrade가 실행됐다."
    # `0236` 전용 안내는 없어졌다. 그 분기는 in-place 이관 경로가 있던 시절의 것이고,
    # 지금은 알 수 없는 revision을 전부 한 가지로 거절한다 — alembic 원문을 그대로
    # 실어 주므로 운영자는 어느 revision인지 여전히 본다.
    assert "unsupported by this image" in result.stderr
    assert "0236_tvn41s_compaction_drained" in result.stderr
    assert "ktm-application-schema-handoff" not in result.stderr
    assert "retrying" not in result.stderr, "영구 오류를 retry 루프로 두드렸다."


@pytest.mark.unit
def test_api_image_with_only_300_root_rejects_archived_revision(
    tmp_path: Path,
) -> None:
    """최종 image는 executable archive 없이 unsupported revision을 차단한다."""
    path, marker = _migration_stub_path(
        tmp_path,
        image_head="300",
        current_script=(
            "echo \"FAILED: Can't locate revision identified by "
            "'0078_cache_target_gc_observe'\"; exit 255"
        ),
    )
    image_root = _image_layout_300_only(tmp_path)

    result = _run_image_layout_entrypoint(image_root, path, {})

    assert result.returncode != 0, result.stdout
    assert not marker.exists(), "unsupported revision인데 upgrade가 실행됐다."
    assert "unsupported by this image" in result.stderr
    assert not (image_root / "alembic" / "retired_versions").exists()


@pytest.mark.unit
def test_api_container_transient_db_error_still_reaches_retry_loop(
    tmp_path: Path,
) -> None:
    """일시 오류(연결 실패 등)는 종전대로 retry 루프가 처리한다 — fast-fail이 앗아가면 안 된다."""
    path, marker = _migration_stub_path(
        tmp_path,
        image_head="0078_cache_target_gc_observe",
        current_script='echo "connection refused" >&2; exit 1',
    )
    result = _run_entrypoint(
        path,
        {
            "KOR_TRAVEL_MAP_MIGRATION_RETRIES": "1",
        },
    )

    # upgrade stub은 성공하므로 retry 루프 1회째에 통과해 기동까지 가야 한다.
    assert result.returncode == 0, result.stderr
    assert marker.exists(), "일시 오류 뒤 retry 루프가 upgrade를 실행하지 않았다."


@pytest.mark.unit
def test_api_container_refuses_multi_head_image(tmp_path: Path) -> None:
    """이미지에 alembic head가 둘이면 (분기 병합 누락) 배포를 막는다."""
    path, marker = _migration_stub_path(
        tmp_path,
        image_head="unused",
        heads_script=(
            "printf '%s\\n%s\\n' '0078_cache_target_gc_observe (head)' "
            "'0078_rogue_branch (head)'"
        ),
    )
    result = _run_entrypoint(
        path,
        {"KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD": "0078_cache_target_gc_observe"},
    )

    assert result.returncode != 0, result.stdout
    assert not marker.exists(), "head가 둘인데 migration이 실행됐다."
    assert "more than one alembic head" in result.stderr


@pytest.mark.unit
def test_api_container_reports_broken_alembic_as_such_not_as_mismatch(
    tmp_path: Path,
) -> None:
    """alembic 실행 실패를 'revision 불일치'로 오진하면 안 된다 (적대 리뷰 결함 1).

    alembic은 CommandError를 **stdout**에 쓰고 비정상 종료한다 — stderr만 버리고 출력을
    파싱하면 `FAILED:`가 head 값처럼 흘러들어 "revision이 다르게 빌드됐다"는 오진이
    나간다. exit code로 먼저 판정해야 사고 대응이 엉뚱한 곳을 파지 않는다.
    """
    path, marker = _migration_stub_path(
        tmp_path,
        image_head="unused",
        heads_script="echo 'FAILED: No script_location key found'; exit 255",
    )
    result = _run_entrypoint(
        path,
        {"KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD": "0078_cache_target_gc_observe"},
    )

    assert result.returncode != 0, result.stdout
    assert not marker.exists()
    assert "alembic heads failed" in result.stderr, result.stderr
    assert "does not match" not in result.stderr, (
        "alembic 실행 실패가 head 불일치로 오진됐다."
    )
    assert "FAILED: No script_location" in result.stderr, (
        "alembic이 stdout에 남긴 실제 원인이 로그에 없다 (적대 리뷰 F4)."
    )


@pytest.mark.unit
def test_api_container_allows_empty_ops_tokens_when_not_required(
    tmp_path: Path,
) -> None:
    # ADR-066 T-VN-02 (#742): 컨테이너 기본 profile은 production이므로 빈 ops
    # pair opt-out은 local-dev를 명시할 때만 유효하다(production은 아래
    # 전용 테스트에서 migration 전에 거부됨을 검증).
    path = _entrypoint_stub_path(tmp_path)
    result = _run_entrypoint(
        path,
        {
            "KOR_TRAVEL_MAP_API_PROFILE": "local-dev",
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": ("shared-secret-at-least-32-characters"),
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED": "false",
        },
    )

    assert result.returncode == 0, result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    "ops_env",
    [
        # #742 재현: production + both-explicit-empty pair.
        {
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED": "false",
        },
        # pair 완전 미설정도 같은 사유로 거부된다.
        {},
    ],
)
def test_api_container_production_refuses_unconfigured_ops_pair_before_migration(
    ops_env: dict[str, str],
) -> None:
    """production + ops surface 활성 + ops pair 미구성 → migration 전에 단일
    일관 에러로 거부한다 (ADR-066 T-VN-02, issue #742).

    PROFILE env를 주지 않는다 — Docker image ENV/compose 기본과 같은 production
    기본을 entrypoint가 따르는지 함께 검증한다. alembic stub이 없으므로
    migration이 실행되면 다른 에러가 나온다 — settings production matrix와
    lockstep인 문구 하나만 나와야 한다.
    """

    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env={
            **_API_IMAGE_ENV,
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": (
                "shared-secret-at-least-32-characters"
            ),
            **ops_env,
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert (
        "production profile is fail-closed (ADR-066): "
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN, KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN, "
        "and KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN "
        "must be configured while the ops surface is enabled"
    ) in result.stderr
    assert "alembic" not in result.stderr


@pytest.mark.unit
def test_api_container_production_allows_empty_ops_pair_when_ops_surface_off(
    tmp_path: Path,
) -> None:
    path = _entrypoint_stub_path(tmp_path)
    result = _run_entrypoint(
        path,
        {
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": ("shared-secret-at-least-32-characters"),
            "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED": "false",
            "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN": "",
            "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED": "false",
            "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET": _CURSOR_SIGNING_SECRET,
        },
    )

    assert result.returncode == 0, result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("cursor_secret", "expected_error"),
    [
        (None, "must be configured while the public features surface is enabled"),
        ("short", "must be at least 32 characters"),
        ("cursor signing secret " + "c" * 32, "must contain no whitespace"),
        (
            "shared-secret-at-least-32-characters",
            "must be distinct from admin and service credentials",
        ),
    ],
)
def test_api_container_rejects_invalid_cursor_secret_before_migration(
    cursor_secret: str | None,
    expected_error: str,
) -> None:
    env = {
        **_API_IMAGE_ENV,
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": (
            "shared-secret-at-least-32-characters"
        ),
        "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED": "false",
    }
    if cursor_secret is not None:
        env["KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET"] = cursor_secret
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr
    assert "alembic" not in result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("credential_env", "expected_error"),
    [
        (
            {"KOR_TRAVEL_MAP_API_SERVICE_TOKEN": _CURSOR_SIGNING_SECRET},
            "must be distinct from admin and service credentials",
        ),
        (
            {"KOR_TRAVEL_MAP_API_METRICS_TOKEN": _CURSOR_SIGNING_SECRET},
            "must be distinct from the metrics credential",
        ),
        (
            {"KOR_TRAVEL_MAP_API_VWORLD_API_KEY": _CURSOR_SIGNING_SECRET},
            "must be distinct from the public API key",
        ),
        (
            {
                "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN": _CURSOR_SIGNING_SECRET,
                "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN": (
                    "cancel-token-000000000000000000000000000000"
                ),
                "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN": _OPS_FIXTURE_TOKEN,
            },
            "must be distinct from ops credentials",
        ),
    ],
)
def test_api_container_rejects_cursor_secret_reused_as_credential(
    credential_env: dict[str, str],
    expected_error: str,
) -> None:
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env={
            **_API_IMAGE_ENV,
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": (
                "shared-secret-at-least-32-characters"
            ),
            "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED": "false",
            "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET": _CURSOR_SIGNING_SECRET,
            **credential_env,
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr
    assert "alembic" not in result.stderr


@pytest.mark.unit
def test_api_container_production_ops_surface_follows_features_flag(
    tmp_path: Path,
) -> None:
    # settings의 resolved_ops_routes_enabled와 같은 해석: OPS flag 미설정이면
    # FEATURES flag를 따른다 — features off면 ops pair 없이도 기동한다.
    path = _entrypoint_stub_path(tmp_path)
    result = _run_entrypoint(
        path,
        {
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": ("shared-secret-at-least-32-characters"),
            "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED": "false",
        },
    )

    assert result.returncode == 0, result.stderr


@pytest.mark.unit
@pytest.mark.parametrize(
    ("env_updates", "expected_error"),
    [
        (
            {"KOR_TRAVEL_MAP_API_PROFILE": "prod"},
            "KOR_TRAVEL_MAP_API_PROFILE must be exactly production or local-dev",
        ),
        (
            # set-but-empty PROFILE은 조용히 production으로 접히지 않고 거부된다
            # (`+x` set-vs-unset — 직접 docker run 경로, T-VN-02 리뷰 S3.4).
            {"KOR_TRAVEL_MAP_API_PROFILE": ""},
            "KOR_TRAVEL_MAP_API_PROFILE must be exactly production or local-dev",
        ),
        (
            {"KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED": "TRUE"},
            "KOR_TRAVEL_MAP_API_OPS_ROUTES_ENABLED must be exactly true or false",
        ),
        (
            {"KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED": "1"},
            "KOR_TRAVEL_MAP_API_FEATURES_ROUTES_ENABLED must be exactly true or false",
        ),
    ],
)
def test_api_container_rejects_ambiguous_profile_or_surface_flags(
    env_updates: dict[str, str],
    expected_error: str,
) -> None:
    result = subprocess.run(
        ["sh", "docker/api-entrypoint.sh"],
        cwd=ROOT,
        env={
            **_API_IMAGE_ENV,
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": (
                "shared-secret-at-least-32-characters"
            ),
            **env_updates,
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr


@pytest.mark.unit
def test_ops_pair_validation_messages_are_lockstep_across_layers() -> None:
    """settings production matrix(정본)와 entrypoint 검사 메시지 lockstep (#742).

    같은 실패를 두 계층이 다른 문구로 설명하면 운영자가 두 번 헤맨다 —
    공유 문구가 양쪽 소스에 그대로 존재해야 한다.
    """

    entrypoint = _script("docker/api-entrypoint.sh")
    settings_source = (
        ROOT
        / "packages"
        / "kor-travel-map-api"
        / "src"
        / "kortravelmap"
        / "api"
        / "settings.py"
    ).read_text(encoding="utf-8")

    for shared_phrase in (
        "must be configured together",
        "must all be empty or all be non-empty",
        "must be configured while ",
        "the ops surface is enabled",
        "production profile is fail-closed (ADR-066)",
    ):
        assert shared_phrase in entrypoint, shared_phrase
        assert shared_phrase in settings_source, shared_phrase
    # 전용성은 settings가 inbound 자격 증명 목록 하나로 쌍마다 "X must be distinct from Y"를
    # 낸다. entrypoint는 ops 셋을 묶어 먼저 거부한다. 문구는 달라도 같은 동사구로 찾게 둔다.
    assert "ops read, cancel, and fixture tokens must be distinct" in entrypoint
    assert '"{credential.name} must be distinct from {earlier.name}"' in settings_source
    assert '("ops read token", "ops_read_token"' in settings_source
    # 제거된 문구가 한쪽에만 되살아나는 회귀 방지 — 옛 provenance 문구.
    assert "absent or configured together" not in entrypoint
    assert "absent or configured together" not in settings_source


@pytest.mark.unit
def test_cursor_signing_secret_messages_are_lockstep_across_runtime_layers() -> None:
    settings_source = (
        ROOT
        / "packages"
        / "kor-travel-map-api"
        / "src"
        / "kortravelmap"
        / "api"
        / "settings.py"
    ).read_text(encoding="utf-8")
    entrypoint = _script("docker/api-entrypoint.sh")
    launcher = _script("scripts/run-admin-stack.sh")

    for shared_phrase in (
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET",
        "must be at least 32 characters",
        "contain no whitespace",
        "must be distinct from",
        "while the public features surface is enabled",
    ):
        assert shared_phrase in settings_source, shared_phrase
        assert shared_phrase in entrypoint, shared_phrase
        assert shared_phrase in launcher, shared_phrase


@pytest.mark.unit
@pytest.mark.parametrize(
    "key",
    [
        "KOR_TRAVEL_MAP_OPS_TOKEN",
        "KOR_TRAVEL_MAP_OPS_ACTOR",
        "KOR_TRAVEL_MAP_OPS_FUTURE_KEY",
        "KOR_TRAVEL_MAP_API_OPS_READ_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_CANCEL_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_FIXTURE_TOKEN",
        "KOR_TRAVEL_MAP_API_OPS_PRINCIPAL_REQUIRED",
        "KOR_TRAVEL_MAP_API_OPS_ACTOR",
        "KOR_TRAVEL_MAP_API_OPS_FUTURE_KEY",
    ],
)
def test_dagster_entrypoint_rejects_any_root_or_api_ops_key_even_when_empty(
    key: str, tmp_path: Path,
) -> None:
    result = _run_dagster_entrypoint(
        tmp_path,
        f"{Path(sys.executable).parent}:{os.environ['PATH']}",
        ["sh", "-c", "exit 0"],
        {key: ""},
    )

    assert result.returncode != 0
    assert f"API-only ops principal key must not enter Dagster process: {key}" in (
        result.stderr
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "key",
    [
        "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN",
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256",
        "KOR_TRAVEL_MAP_API_ADMIN_MANUAL_FEATURE_CREATE_ENABLED",
    ],
)
def test_dagster_entrypoint_rejects_manual_create_keys_even_when_empty(
    key: str, tmp_path: Path,
) -> None:
    result = _run_dagster_entrypoint(
        tmp_path,
        f"{Path(sys.executable).parent}:{os.environ['PATH']}",
        ["sh", "-c", "exit 0"],
        {key: ""},
    )

    assert result.returncode != 0
    assert (
        f"manual Feature create credential key must not enter Dagster process: {key}"
        in result.stderr
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("command", "key"),
    [
        (
            [
                "/usr/local/bin/dagster-webserver",
                "-w",
                "/opt/dagster/dagster_home/workspace.yaml",
                "-h",
                "0.0.0.0",
                "-p",
                "12702",
            ],
            # ADR-100: 두 per-role DSN 이름은 이 금지 집합에서 **빠졌다**(그 자리에
            # KOR_TRAVEL_MAP_PG_DSN을 넣으면 production이 요구하는 이름을 금지하는
            # 자기모순이 된다). 세 password 이름은 SERVICE_PASSWORD 하나로 합쳐졌고
            # 그것은 Dagster가 절대 받을 이유가 없으므로 여기 남는다.
            "KOR_TRAVEL_MAP_SERVICE_PASSWORD",
        ),
        (
            [
                "/usr/local/bin/dagster-daemon",
                "run",
                "-w",
                "/opt/dagster/dagster_home/workspace.yaml",
            ],
            "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN",
        ),
        (
            ["/usr/local/bin/ktm-dagster-storage", "migrate"],
            "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_PHASE",
        ),
    ],
)
def test_dagster_entrypoint_rejects_application_privileged_keys_even_when_empty(
    tmp_path: Path,
    command: list[str],
    key: str,
) -> None:
    """webserver·daemon·metadata one-shot에는 application 특권 자격이 없다."""

    path = f"{Path(sys.executable).parent}:{os.environ['PATH']}"
    result = _run_dagster_entrypoint(
        tmp_path,
        path,
        command,
        {
            "KOR_TRAVEL_MAP_DAGSTER_PROFILE": "production",
            key: "",
        },
    )

    assert result.returncode != 0
    assert (
        "application migration/bootstrap credential key must not enter "
        f"Dagster process: {key}"
    ) in result.stderr

    # 종전에는 열 개 이름이 "파일 안에 문자열로 존재하는가"만 봤다. 그 형태는
    # 집합이 줄어들 때(= 금지가 약해질 때) 조용히 통과하고, 집합에 **요구되는**
    # 이름이 들어와도 통과한다. 그래서 선언된 집합 자체를 뽑아 정확 일치로 본다.
    entrypoint = _script("docker/dagster-entrypoint.sh")
    declared_block = entrypoint.split("exact_names = {", 1)[1].split("}", 1)[0]
    declared_forbidden = set(
        declared_block.replace('"', " ").replace(",", " ").split()
    )
    assert declared_forbidden == {
        "KOR_TRAVEL_MAP_ALEMBIC_USE_SCHEMA_OWNER_ROLE",
        "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN",
        "KOR_TRAVEL_MAP_SERVICE_PASSWORD",
        "KOR_TRAVEL_MAP_POSTGRES_DB",
        "KOR_TRAVEL_MAP_POSTGRES_PASSWORD",
        "KOR_TRAVEL_MAP_POSTGRES_USER",
    }
    # production runtime이 **요구하는** 이름을 금지 집합에 넣는 것은 자기모순이다.
    # 위 정확 일치가 이미 막지만, 뒤집힘이 이 파일에서 재발한 적이 있어 명시한다.
    assert "KOR_TRAVEL_MAP_PG_DSN" not in declared_forbidden
    assert 'name.startswith("KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_")' in entrypoint


@pytest.mark.unit
@pytest.mark.parametrize(
    "key",
    [
        # ADR-100: `..._DAGSTER_RUNTIME_PG_DSN` row는 삭제했다. 그 이름은 더 이상
        # 존재하지 않으므로 `storage_input_preflight`가 볼 대상이 아니며, row를
        # 남기면 그 검사는 "아무 이름도 아닌 것"을 보는 항진명제가 된다.
        # application DSN이 이 one-shot에 들어오는 통로는 이제 하나뿐이고
        # 아래 row가 정확히 그것을 잰다.
        "KOR_TRAVEL_MAP_PG_DSN",
    ],
)
@pytest.mark.parametrize("profile", ["production", "local-dev"])
def test_dagster_storage_entrypoint_rejects_application_inputs_even_when_empty(
    tmp_path: Path,
    key: str,
    profile: str,
) -> None:
    """metadata writer one-shot은 application runtime 값을 받지 않는다."""

    environment = {"KOR_TRAVEL_MAP_DAGSTER_PROFILE": profile, key: ""}
    if profile == "production":
        environment["DAGSTER_HOME"] = "/opt/dagster/dagster_home"
    result = _run_dagster_entrypoint(
        tmp_path,
        _dagster_runtime_command_stub_path(tmp_path),
        ["/usr/local/bin/ktm-dagster-storage", "migrate"],
        environment,
    )

    assert result.returncode != 0
    assert (
        "Dagster metadata migration forbids application runtime inputs"
        in result.stderr
    )


@pytest.mark.unit
def test_dagster_entrypoint_executes_command_without_api_ops_keys(
    tmp_path: Path,
) -> None:
    result = _run_dagster_entrypoint(
        tmp_path,
        f"{Path(sys.executable).parent}:{os.environ['PATH']}",
        ["sh", "-c", "echo dagster-started"],
        {"KOR_TRAVEL_MAP_DAGSTER_PROFILE": "local-dev"},
    )

    assert result.returncode == 0, result.stderr
    assert "dagster-started" in result.stdout


def _run_dagster_entrypoint(
    tmp_path: Path,
    path: str,
    command: list[str],
    extra: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """이미지의 고정 executable 경계를 test-only stub directory로 옮긴다."""

    stub_bin = Path(path.split(":", 1)[0])
    entrypoint = tmp_path / "dagster-entrypoint-under-test.sh"
    source = (ROOT / "docker" / "dagster-entrypoint.sh").read_text(encoding="utf-8")
    source = source.replace("/usr/local/bin/", f"{stub_bin}/").replace(
        "/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin",
        path,
    )
    entrypoint.write_text(source, encoding="utf-8")
    resolved_command = [
        part.replace("/usr/local/bin/", f"{stub_bin}/", 1)
        if part.startswith("/usr/local/bin/")
        else part
        for part in command
    ]
    return subprocess.run(
        ["sh", str(entrypoint), *resolved_command],
        cwd=ROOT,
        env={"PATH": path, "PYTHONNOUSERSITE": "1", **extra},
        check=False,
        capture_output=True,
        text=True,
    )


def _dagster_runtime_command_stub_path(tmp_path: Path) -> str:
    """runtime preflight 호출과 exec target을 구분하는 disposable PATH를 만든다."""

    bin_dir = tmp_path / "dagster-runtime-bin"
    bin_dir.mkdir()
    (bin_dir / "python").write_text(
        "#!/bin/sh\n"
        "if [ \"${1:-}\" = \"-I\" ]; then\n"
        f"  case \"${{2:-}}\" in '{bin_dir}'/*) exec '{sys.executable}' \"$@\" ;; esac\n"
        "fi\n"
        "if [ \"${1:-}\" = \"-I\" ]; then shift; fi\n"
        "if [ \"${1:-}\" = \"-m\" ] "
        "&& [ \"${2:-}\" = \"kortravelmap.dagster.runtime_preflight\" ]; then\n"
        "  echo runtime-preflight\n"
        "  exit 0\n"
        "fi\n"
        "if [ \"${1:-}\" = \"-c\" ]; then\n"
        "  exit 0\n"
        "fi\n"
        "exit 70\n",
        encoding="utf-8",
    )
    for command in ("dagster-webserver", "dagster-daemon", "ktm-dagster-storage"):
        target = bin_dir / command
        target.write_text(
            f"#!{sys.executable}\nprint('{command}-started')\n",
            encoding="utf-8",
        )
        target.chmod(0o755)
    (bin_dir / "python").chmod(0o755)
    return f"{bin_dir}:{os.environ['PATH']}"


def _dagster_production_runtime_stub_path(
    tmp_path: Path,
) -> tuple[str, Path, Path]:
    """storage 명령 호출 여부와 실제 runtime DSN을 함께 기록하는 PATH다.

    ADR-102: 런타임 기동은 storage 명령(`ktm-dagster-storage`)을 부르지 않는다. 그래서
    그 대역은 불리면 argv를 marker에 남기고 **실패한다** — 불리는 순간 기동이 막히고
    marker가 증거로 남는다.
    """

    bin_dir = tmp_path / "dagster-production-bin"
    bin_dir.mkdir()
    storage_command_marker = tmp_path / "dagster-storage-command-argv"
    runtime_dsn_marker = tmp_path / "dagster-runtime-dsn"
    storage_command = bin_dir / "ktm-dagster-storage"
    (bin_dir / "python").write_text(
        "#!/bin/sh\n"
        "if [ \"${1:-}\" = \"-I\" ]; then\n"
        f"  case \"${{2:-}}\" in '{bin_dir}'/*) exec '{sys.executable}' \"$@\" ;; esac\n"
        "fi\n"
        "if [ \"${1:-}\" = \"-I\" ]; then shift; fi\n"
        "if [ \"${1:-}\" = \"-m\" ] "
        "&& [ \"${2:-}\" = \"kortravelmap.dagster.runtime_preflight\" ]; then\n"
        # ADR-100: 종전 stub은 `..._DAGSTER_RUNTIME_PG_DSN`이 남아 있으면 leak으로
        # 판정했다. 그 이름이 사라지고 entrypoint의 unset도 삭제된 지금 그 판정은
        # 어떤 배선에서도 참이 되지 않는 죽은 가드다. 남은 성질은 아래 marker가
        # 잰다 — 통합된 DSN이 runtime preflight까지 **그대로 도달**한다.
        f"  printf '%s' \"$KOR_TRAVEL_MAP_PG_DSN\" > '{runtime_dsn_marker}'\n"
        "  echo runtime-preflight\n"
        "  exit 0\n"
        "fi\n"
        "if [ \"${1:-}\" = \"-c\" ]; then\n"
        "  exit 0\n"
        "fi\n"
        "exit 70\n",
        encoding="utf-8",
    )
    storage_command.write_text(
        f"#!{sys.executable}\n"
        "import pathlib\n"
        "import sys\n"
        f"pathlib.Path({str(storage_command_marker)!r}).write_text("
        "' '.join(sys.argv[1:]) + '\\n', encoding='utf-8')\n"
        "raise SystemExit(73)\n",
        encoding="utf-8",
    )
    for command in ("dagster-webserver", "dagster-daemon", "dagster"):
        target = bin_dir / command
        target.write_text(
            f"#!{sys.executable}\nprint('{command}-started')\n",
            encoding="utf-8",
        )
        target.chmod(0o755)
    (bin_dir / "python").chmod(0o755)
    storage_command.chmod(0o755)
    return (
        f"{bin_dir}:{os.environ['PATH']}",
        storage_command_marker,
        runtime_dsn_marker,
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("command", "requires_preflight"),
    [
        (
            ["dagster-webserver", "-m", "kortravelmap.dagster.definitions"],
            True,
        ),
        (
            ["dagster-daemon", "run", "-m", "kortravelmap.dagster.definitions"],
            True,
        ),
        (
            ["sh", "-c", "dagster-webserver -m kortravelmap.dagster.definitions"],
            True,
        ),
        (["dagster-daemon", "--help"], False),
        (["ktm-dagster-storage", "migrate"], False),
        (["sh", "-c", "echo dagster-webserver"], False),
    ],
)
def test_dagster_entrypoint_preflights_only_actual_runtime_commands(
    tmp_path: Path,
    command: list[str],
    *,
    requires_preflight: bool,
) -> None:
    path = _dagster_runtime_command_stub_path(tmp_path)
    result = _run_dagster_entrypoint(
        tmp_path,
        path,
        command,
        {"KOR_TRAVEL_MAP_DAGSTER_PROFILE": "local-dev"},
    )

    assert result.returncode == 0, result.stderr
    assert ("runtime-preflight" in result.stdout) is requires_preflight


@pytest.mark.unit
@pytest.mark.parametrize(
    "command",
    [
        [
            "/usr/local/bin/dagster-webserver",
            "-w",
            "/opt/dagster/dagster_home/workspace.yaml",
            "-h",
            "0.0.0.0",
            "-p",
            "12702",
        ],
        [
            "/usr/local/bin/dagster-daemon",
            "run",
            "-w",
            "/opt/dagster/dagster_home/workspace.yaml",
        ],
    ],
)
@pytest.mark.parametrize("runtime_dsn", [None, ""])
def test_dagster_production_requires_the_single_runtime_dsn_before_start(
    tmp_path: Path,
    command: list[str],
    runtime_dsn: str | None,
) -> None:
    """`test_dagster_production_rejects_runtime_dsn_split_brain`을 대체한다.

    원래 주제는 "verifier가 본 named DSN과 Dagster resource가 읽는
    `KOR_TRAVEL_MAP_PG_DSN`이 문자열까지 같다"였다. 두 이름이 한 이름이 된 뒤
    그 비교는 변수를 자기 자신과 비교하는 항진명제이고, entrypoint에서도 삭제됐다.
    이름만 옮기면 `X != X`를 요구하는 검사가 되어 절대 빨개지지 않는다.

    같은 자리에 남은 성질은 fail-closed 요구다 — production runtime은
    `${KOR_TRAVEL_MAP_PG_DSN:?...}`로 **미설정과 빈 값 둘 다** 거부하고, 그 거부는
    실제 Dagster 기동 **앞**에서 일어난다. `:?`가 `:-`로 바뀌거나 사라지면 이 검사가
    빨개진다. 증인은 "Dagster가 뜨지 않았다" 하나다.
    """

    path, _storage_command_marker, _runtime_dsn_marker = (
        _dagster_production_runtime_stub_path(tmp_path)
    )
    environment = {
        "KOR_TRAVEL_MAP_DAGSTER_PROFILE": "production",
        "DAGSTER_HOME": "/opt/dagster/dagster_home",
    }
    if runtime_dsn is not None:
        environment["KOR_TRAVEL_MAP_PG_DSN"] = runtime_dsn
    result = _run_dagster_entrypoint(tmp_path, path, command, environment)

    assert result.returncode != 0
    assert "KOR_TRAVEL_MAP_PG_DSN is required in production" in result.stderr
    assert "-started" not in result.stdout, (
        "DSN이 없는데 Dagster 프로세스가 떴다 — 거부가 기동보다 앞이 아니다"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "command",
    [
        [
            "/usr/local/bin/dagster-webserver",
            "-w",
            "/opt/dagster/dagster_home/workspace.yaml",
            "-h",
            "0.0.0.0",
            "-p",
            "12702",
        ],
        [
            "/usr/local/bin/dagster-daemon",
            "run",
            "-w",
            "/opt/dagster/dagster_home/workspace.yaml",
        ],
    ],
)
def test_dagster_production_uses_verified_runtime_dsn_for_preflight_and_runtime(
    tmp_path: Path,
    command: list[str],
) -> None:
    """같은 DSN이 runtime preflight와 Dagster runtime에 그대로 도달한다."""

    path, _storage_command_marker, runtime_dsn_marker = (
        _dagster_production_runtime_stub_path(tmp_path)
    )
    verified_dsn = "postgresql://dagster@example.invalid/verified"
    result = _run_dagster_entrypoint(
        tmp_path,
        path,
        command,
        {
            "KOR_TRAVEL_MAP_DAGSTER_PROFILE": "production",
            "DAGSTER_HOME": "/opt/dagster/dagster_home",
            # ADR-100: verifier와 Dagster resource가 읽는 DSN 이름이 하나다.
            "KOR_TRAVEL_MAP_PG_DSN": verified_dsn,
        },
    )

    assert result.returncode == 0, result.stderr
    assert runtime_dsn_marker.read_text(encoding="utf-8") == verified_dsn


@pytest.mark.unit
@pytest.mark.parametrize(
    ("profile", "command"),
    [
        (
            "production",
            [
                "/usr/local/bin/dagster-webserver",
                "-w",
                "/opt/dagster/dagster_home/workspace.yaml",
                "-h",
                "0.0.0.0",
                "-p",
                "12702",
            ],
        ),
        (
            "production",
            [
                "/usr/local/bin/dagster-daemon",
                "run",
                "-w",
                "/opt/dagster/dagster_home/workspace.yaml",
            ],
        ),
        (
            "production",
            [
                "/usr/local/bin/dagster",
                "code-server",
                "start",
                "-h",
                "127.0.0.1",
                "-p",
                "4000",
                "-m",
                "kortravelmap.dagster.definitions",
            ],
        ),
        (
            "local-dev",
            [
                "dagster",
                "code-server",
                "start",
                "-m",
                "kortravelmap.dagster.definitions",
            ],
        ),
        ("local-dev", ["dagster-webserver", "-m", "kortravelmap.dagster.definitions"]),
        (
            "local-dev",
            ["dagster-daemon", "run", "-m", "kortravelmap.dagster.definitions"],
        ),
    ],
)
def test_dagster_runtime_preflight_does_not_invoke_the_storage_command(
    tmp_path: Path,
    profile: str,
    command: list[str],
) -> None:
    """ADR-102: 런타임은 metadata DB 신원을 다시 증명하지 않는다.

    종전 `runtime_preflight`는 기동 전에 `ktm-dagster-storage verify-identity`로
    permit과 DB를 대조했다. 그 호출이 사라져도 application head 확인
    (`kortravelmap.dagster.runtime_preflight`)은 그대로 돈다 — 둘을 함께 잰다.
    """

    path, storage_command_marker, _runtime_dsn_marker = (
        _dagster_production_runtime_stub_path(tmp_path)
    )
    environment = {"KOR_TRAVEL_MAP_DAGSTER_PROFILE": profile}
    if profile == "production":
        environment["DAGSTER_HOME"] = "/opt/dagster/dagster_home"
        environment["KOR_TRAVEL_MAP_PG_DSN"] = "postgresql://dagster@example.invalid/x"
    result = _run_dagster_entrypoint(tmp_path, path, command, environment)

    assert not storage_command_marker.exists(), (
        "runtime 기동이 storage 명령을 불렀다: "
        + storage_command_marker.read_text(encoding="utf-8")
    )
    assert result.returncode == 0, result.stderr
    assert "runtime-preflight" in result.stdout
    assert "-started" in result.stdout


_SEALED_CODE_SERVER_TAIL = [
    "-h",
    "127.0.0.1",
    "-p",
    "12703",
    "-m",
    "kortravelmap.dagster.definitions",
]


def _production_code_server_run(
    tmp_path: Path, command: list[str]
) -> subprocess.CompletedProcess[str]:
    path, _storage_command_marker, _runtime_dsn_marker = (
        _dagster_production_runtime_stub_path(tmp_path)
    )
    # 실행 대상 대역이 자기가 받은 env를 말한다 — `-I`는 그 자식들(code-server의 자식 gRPC,
    # run worker)에 이어지지 않으므로, 이어지는 것은 env뿐이다.
    stub = Path(path.split(":", 1)[0]) / "dagster"
    stub.write_text(
        f"#!{sys.executable}\n"
        "import os\n"
        "print('dagster-started', 'PYTHONSAFEPATH=' + os.environ.get('PYTHONSAFEPATH', ''))\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return _run_dagster_entrypoint(
        tmp_path,
        path,
        command,
        {
            "KOR_TRAVEL_MAP_DAGSTER_PROFILE": "production",
            "DAGSTER_HOME": "/opt/dagster/dagster_home",
            "KOR_TRAVEL_MAP_PG_DSN": "postgresql://dagster@example.invalid/x",
        },
    )


@pytest.mark.unit
def test_dagster_production_code_server_accepts_exactly_the_sealed_shape(
    tmp_path: Path,
) -> None:
    """code-server 봉인은 하위 명령 `code-server start` 하나만 받는다(2026-10-07).

    `code-server start`는 location reload에 definitions를 다시 import하는 유일한 모양이다 —
    `api grpc`는 reload를 무시해서 C7의 schedule override가 반영되지 않았고, Manager(#1295)와
    standalone(#1304) compose가 모두 옮긴 뒤 봉인에서 빠졌다(거부는 아래 rejects 테스트).
    정확한 9-argv(loopback `-h`, 숫자 `-p`, 고정 `-m`)이고, 자식 Python까지
    `PYTHONSAFEPATH=1`이 이어진다.
    """

    result = _production_code_server_run(
        tmp_path,
        [
            "/usr/local/bin/dagster",
            "code-server",
            "start",
            "-h",
            "127.0.0.1",
            "-p",
            "12703",
            "-m",
            "kortravelmap.dagster.definitions",
        ],
    )

    assert result.returncode == 0, result.stderr
    assert "runtime-preflight" in result.stdout
    assert "dagster-started PYTHONSAFEPATH=1" in result.stdout


@pytest.mark.unit
@pytest.mark.parametrize(
    "command",
    [
        # `api grpc`는 location reload를 무시한다 — 전환이 끝나(2026-10-07) 봉인에서 뺐다.
        ["api", "grpc", *_SEALED_CODE_SERVER_TAIL],
        # 하위 명령이 섞이면 `code-server start`가 아니다.
        ["code-server", "grpc", *_SEALED_CODE_SERVER_TAIL],
        ["api", "start", *_SEALED_CODE_SERVER_TAIL],
        ["code-server", "stop", *_SEALED_CODE_SERVER_TAIL],
        # 모양은 `code-server start`에서도 그대로 봉인이다.
        ["code-server", "start", "-h", "0.0.0.0", *_SEALED_CODE_SERVER_TAIL[2:]],
        ["code-server", "start", *_SEALED_CODE_SERVER_TAIL[:5], "other.definitions"],
        ["code-server", "start", *_SEALED_CODE_SERVER_TAIL, "--heartbeat-ttl", "1"],
        ["code-server", "start", *_SEALED_CODE_SERVER_TAIL[:4], "-f", "/tmp/defs.py"],
    ],
)
def test_dagster_production_code_server_rejects_other_shapes(
    tmp_path: Path, command: list[str]
) -> None:
    result = _production_code_server_run(tmp_path, ["/usr/local/bin/dagster", *command])

    assert result.returncode != 0
    assert (
        "production Dagster code server argv does not match the sealed launch contract"
        in result.stderr
    )
    assert "dagster-started" not in result.stdout


@pytest.mark.unit
def test_standalone_compose_code_server_is_reloadable_and_sealed(tmp_path: Path) -> None:
    """standalone compose의 code-server는 운영(Manager)과 같은 `code-server start`다(2026-10-05).

    `api grpc`는 location reload를 무시한다 — schedule override처럼 definitions import 때
    읽는 값이 reload로 반영되지 않는다. 문자열 비교에 그치지 않고 compose의 argv를(포트 기본값을
    풀어) 실제 entrypoint 봉인에 넣어 받아들여지는지 본다.
    """

    service = _compose()["services"]["dagster-code-server"]
    port_default = "${KOR_TRAVEL_MAP_DAGSTER_CODE_SERVER_PORT:-12703}"
    command = service["command"]
    # H1(2026-12-12) — heartbeat 래퍼 안의 `code-server start`(운영 Manager와 같은 모양).
    assert command == [
        *_HEARTBEAT_WRAPPER,
        "/usr/local/bin/dagster",
        "code-server",
        "start",
        "-h",
        "127.0.0.1",
        "-p",
        port_default,
        "-m",
        "kortravelmap.dagster.definitions",
    ]

    result = _production_heartbeat_code_server_run(
        tmp_path, [part.replace(port_default, "12703") for part in command]
    )
    assert result.returncode == 0, result.stderr
    assert "runtime-preflight" in result.stdout
    assert "heartbeat-started PYTHONSAFEPATH=1" in result.stdout

    # 판정은 프로세스 안 heartbeat 스레드가 한다 — healthcheck은 파일 신선도만 본다.
    assert service["healthcheck"]["test"] == [
        "CMD", "find", "/tmp/kt-heartbeat", "-mmin", "+2", "-exec", "python", "-I", "-m",
        "kortravelcommon.heartbeat", "check", "--max-age", "120", "--escalate-after", "600",
        "--escalate-never-healthy-after", "1800", "--hold-while-run-workers",
        "--escalate-ceiling", "7200", "--file", "{}", "+",
    ]
    # probe가 장기 실패 때 PID 1을 끝내므로 다시 올라와야 한다(운영 Manager와 같다).
    assert service.get("restart") == "unless-stopped"
    assert service.get("init") is True


_HEARTBEAT_WRAPPER = [
    "/usr/local/bin/python",
    "-m",
    "kortravelcommon.heartbeat",
    "run",
    "--file",
    "/tmp/kt-heartbeat",
    "--probe",
    "kortravelcommon.dagster_heartbeat:code_server_probe",
    "--",
]

_HEARTBEAT_TAIL = [
    "/usr/local/bin/dagster",
    "code-server",
    "start",
    *_SEALED_CODE_SERVER_TAIL,
]


def _production_heartbeat_code_server_run(
    tmp_path: Path, command: list[str]
) -> subprocess.CompletedProcess[str]:
    """heartbeat 래퍼 모양을 production 봉인에 넣는다.

    python 대역은 `-I -m kortravelcommon.heartbeat …`로 불리면 받은 argv와 env를 말한다 —
    entrypoint가 인터프리터 자신을 빼고(`shift`) `python -I "$@"`로 넘겼는지 본다.
    """
    path, _storage_command_marker, _runtime_dsn_marker = (
        _dagster_production_runtime_stub_path(tmp_path)
    )
    python_stub = Path(path.split(":", 1)[0]) / "python"
    source = python_stub.read_text(encoding="utf-8")
    source = source.replace(
        "#!/bin/sh\n",
        "#!/bin/sh\n"
        "if [ \"${1:-}\" = \"-I\" ] && [ \"${2:-}\" = \"-m\" ] "
        "&& [ \"${3:-}\" = \"kortravelcommon.heartbeat\" ]; then\n"
        "  shift 3\n"
        "  echo heartbeat-started PYTHONSAFEPATH=${PYTHONSAFEPATH:-} \"$@\"\n"
        "  exit 0\n"
        "fi\n",
        1,
    )
    python_stub.write_text(source, encoding="utf-8")
    return _run_dagster_entrypoint(
        tmp_path,
        path,
        command,
        {
            "KOR_TRAVEL_MAP_DAGSTER_PROFILE": "production",
            "DAGSTER_HOME": "/opt/dagster/dagster_home",
            "KOR_TRAVEL_MAP_PG_DSN": "postgresql://dagster@example.invalid/x",
        },
    )


@pytest.mark.unit
def test_dagster_production_heartbeat_code_server_accepts_exactly_the_sealed_shape(
    tmp_path: Path,
) -> None:
    """H1 — heartbeat 래퍼 안의 code-server는 정확한 18-argv만 받는다."""
    result = _production_heartbeat_code_server_run(
        tmp_path, [*_HEARTBEAT_WRAPPER, *_HEARTBEAT_TAIL]
    )

    assert result.returncode == 0, result.stderr
    assert "runtime-preflight" in result.stdout
    # 인터프리터는 빠지고 나머지가 그대로 `python -I`에 넘어간다(대상 경로는 시험 대역).
    wrapper = " ".join(["run", *_HEARTBEAT_WRAPPER[4:]])
    tail = " ".join(_HEARTBEAT_TAIL[1:])
    assert f"heartbeat-started PYTHONSAFEPATH=1 {wrapper} " in result.stdout
    assert f"/dagster {tail}" in result.stdout


@pytest.mark.unit
@pytest.mark.parametrize(
    "command",
    [
        # probe를 바꾸면 판정이 달라진다 — 봉인이다.
        [*_HEARTBEAT_WRAPPER[:7], "other.module:probe", "--", *_HEARTBEAT_TAIL],
        [*_HEARTBEAT_WRAPPER[:6], "--grpc-port", "12703", "--", *_HEARTBEAT_TAIL],
        # heartbeat 파일 위치는 healthcheck과 짝이다.
        [*_HEARTBEAT_WRAPPER[:5], "/var/tmp/hb", *_HEARTBEAT_WRAPPER[6:], *_HEARTBEAT_TAIL],
        # 래퍼 안의 대상도 위 9-argv 봉인과 같은 모양이어야 한다.
        [*_HEARTBEAT_WRAPPER, "/usr/local/bin/dagster", "api", "grpc", *_SEALED_CODE_SERVER_TAIL],
        [*_HEARTBEAT_WRAPPER, *_HEARTBEAT_TAIL[:4], "0.0.0.0", *_SEALED_CODE_SERVER_TAIL[2:]],
        # 대상은 봉인된 절대 경로다 — bare 이름(PATH 의존)은 받지 않는다.
        [*_HEARTBEAT_WRAPPER, "dagster", *_HEARTBEAT_TAIL[1:]],
        # 인터프리터도 절대 경로다(production 공통 규칙).
        ["python", *_HEARTBEAT_WRAPPER[1:], *_HEARTBEAT_TAIL],
        [*_HEARTBEAT_WRAPPER, *_HEARTBEAT_TAIL[:-1], "other.definitions"],
        [*_HEARTBEAT_WRAPPER, *_HEARTBEAT_TAIL, "--heartbeat-ttl", "1"],
        # 임의 모듈·스크립트는 받지 않는다.
        ["/usr/local/bin/python", "-c", "print(1)"],
        ["/usr/local/bin/python", "-m", "kortravelmap.dagster.definitions"],
    ],
)
def test_dagster_production_heartbeat_code_server_rejects_other_shapes(
    tmp_path: Path, command: list[str]
) -> None:
    result = _production_heartbeat_code_server_run(tmp_path, command)

    assert result.returncode != 0
    assert "sealed" in result.stderr
    assert "heartbeat-started" not in result.stdout


@pytest.mark.unit
def test_dagster_production_heartbeat_code_server_port_must_be_numeric(
    tmp_path: Path,
) -> None:
    tail = [*_HEARTBEAT_TAIL]
    tail[6] = "12x03"
    result = _production_heartbeat_code_server_run(tmp_path, [*_HEARTBEAT_WRAPPER, *tail])

    assert result.returncode != 0
    assert "port must be numeric" in result.stderr
    assert "heartbeat-started" not in result.stdout


@pytest.mark.unit
@pytest.mark.parametrize(
    "dagster_home",
    ["/tmp/alternate-dagster-home", "", "/opt/dagster/dagster_home/../other"],
)
def test_dagster_production_rejects_alternate_dagster_home(
    tmp_path: Path, dagster_home: str
) -> None:
    """production은 attacker-controlled dagster.yaml로 storage target을 바꾸지 못한다."""

    path = _dagster_runtime_command_stub_path(tmp_path)
    result = _run_dagster_entrypoint(
        tmp_path,
        path,
        [
            "/usr/local/bin/dagster-webserver",
            "-w",
            "/opt/dagster/dagster_home/workspace.yaml",
            "-h",
            "0.0.0.0",
            "-p",
            "12702",
        ],
        {
            "KOR_TRAVEL_MAP_DAGSTER_PROFILE": "production",
            "DAGSTER_HOME": dagster_home,
        },
    )

    assert result.returncode != 0
    assert "production Dagster requires the sealed DAGSTER_HOME" in result.stderr


def _load_dagster_storage_module() -> Any:
    path = ROOT / "docker" / "dagster-storage-migrate.py"
    spec = importlib.util.spec_from_file_location("dagster_storage_migrate_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    dagster_module = ModuleType("dagster")
    dagster_core_module = ModuleType("dagster._core")
    dagster_storage_module = ModuleType("dagster._core.storage")
    dagster_sql_module = ModuleType("dagster._core.storage.sql")
    dagster_sql_module.ALEMBIC_SCRIPTS_LOCATION = "/nonexistent-test-dagster-alembic"  # type: ignore[attr-defined]
    with patch.dict(
        sys.modules,
        {
            "dagster": dagster_module,
            "dagster._core": dagster_core_module,
            "dagster._core.storage": dagster_storage_module,
            "dagster._core.storage.sql": dagster_sql_module,
        },
    ):
        spec.loader.exec_module(module)
    return module


@pytest.mark.unit
def test_dagster_storage_rejects_literal_alternate_config_target() -> None:
    module = _load_dagster_storage_module()
    raw = b"storage:\n  postgres:\n    postgres_url: postgresql://alternate.invalid/db\n"

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_dagster_config(raw)

    assert caught.value.code == "dagster_storage_target_not_sealed"


@pytest.mark.unit
@pytest.mark.parametrize(
    "alternate_key",
    ["run_storage", "event_log_storage", "schedule_storage"],
)
def test_dagster_storage_rejects_alternate_top_level_storage_keys(
    alternate_key: str,
) -> None:
    module = _load_dagster_storage_module()
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_bytes())
    config[alternate_key] = {
        "module": "dagster_postgres.run_storage",
        "class": "PostgresRunStorage",
        "config": {"postgres_url": "postgresql://alternate.invalid/db"},
    }

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_dagster_config(yaml.safe_dump(config).encode("utf-8"))

    assert caught.value.code == "dagster_storage_target_not_sealed"


def _local_write_base_dirs() -> dict[str, str]:
    """`dagster.yaml`이 선언한 로컬 쓰기 경로. 리터럴을 다시 적지 않는다."""
    config = _dagster_yaml()
    return {
        key: config[key]["config"]["base_dir"]
        for key in ("local_artifact_storage", "compute_logs")
    }


def _final_owner_of(dockerfile: str, target: str) -> str | None:
    """Dockerfile의 chown들을 순서대로 적용했을 때 `target`의 최종 소유자.

    `chown -R owner dir`은 그 아래 전부를 가져가고, `chown owner dir`은 그 하나만
    가져간다. 두 형태가 섞여 있고 **순서가 결과를 뒤집으므로** 텍스트 존재 여부로는
    판정할 수 없다.
    """
    owner: str | None = None
    for raw_line in dockerfile.splitlines():
        line = raw_line.strip().removeprefix("&& ").removeprefix("RUN ").strip()
        if not line.startswith("chown "):
            continue
        parts = line.removeprefix("chown ").rstrip("\\").split()
        recursive = parts and parts[0] == "-R"
        if recursive:
            parts = parts[1:]
        if len(parts) < 2:
            continue
        candidate, paths = parts[0], parts[1:]
        for path in paths:
            if path == target or (recursive and target.startswith(path.rstrip("/") + "/")):
                owner = candidate
    return owner


@pytest.mark.unit
def test_the_image_hands_the_declared_local_write_root_to_appuser() -> None:
    """`dagster.yaml`이 가리키는 자리를 `dagster.Dockerfile`이 실제로 넘겨준다.

    `/opt/dagster/state`는 Dockerfile·dagster.yaml·봉인 검사기·테스트 네 곳이
    **각자** 들고 있는 리터럴이다. 봉인 검사기와 config는 이제 서로를 보지만
    (`test_sealed_validator_accepts_the_config_this_repo_actually_ships`),
    **그 값에 실제로 쓰기 권한을 주는 chown**은 아무도 보지 않았다.

    그래서 `chown appuser:appuser /opt/dagster/state`를 지워도 전량이 초록이었다.
    Dockerfile 안의 appuser 자가검사조차 `test ! -w`(설정이 **안** 써지는지)만 보고
    state가 **써지는지는** 보지 않는다. 그러면 컨테이너는 healthy로 뜨고 모든 run이
    `PermissionError`로 죽는다 — 2026-09-11과 같은 모양, 같은 가시성이다.

    순서까지 본다. 뒤따르는 `chown -R root:root`가 그 자리를 되가져가면 앞의
    chown은 없는 것과 같은데, 텍스트 존재 검사로는 그 차이가 보이지 않는다.
    """
    dockerfile = _dockerfile("dagster.Dockerfile")

    for key, base_dir in _local_write_base_dirs().items():
        parent = base_dir.rsplit("/", maxsplit=1)[0]
        owner = _final_owner_of(dockerfile, parent)
        assert owner == "appuser:appuser", (
            f"{key}.base_dir({base_dir})의 상위 `{parent}`를 이미지가 appuser에게 "
            f"넘기지 않는다(최종 소유자: {owner}). uid 999는 그 아래에 디렉터리를 "
            "만들 수 없고, 모든 run이 PermissionError로 죽는다."
        )


@pytest.mark.unit
def test_the_host_dev_stack_rebases_every_declared_local_write_path() -> None:
    """`admin:stack`은 같은 `dagster.yaml`을 호스트에 설치한다 — 경로를 옮겨야 한다.

    `scripts/run-admin-stack.sh`는 `docker/dagster.yaml`을 **바이트 그대로** 호스트
    `DAGSTER_HOME`에 깔고 dagster-webserver/daemon을 호스트 프로세스로 띄운다.
    그런데 그 안의 `base_dir`는 이미지가 만든 `/opt/dagster/state` 아래이고, 호스트의
    비-root dev 사용자는 `/opt`에 디렉터리를 만들 수 없다. 두 key가 없던 시절에는
    Dagster가 기본값 `$DAGSTER_HOME/storage`를 썼으므로 **동작이 바뀐 것**이다.

    그래서 설치 뒤 두 경로를 호스트 자리로 옮긴다. 이 검사는 `dagster.yaml`이
    선언한 key 집합에서 요구를 유도한다 — 나중에 세 번째 로컬 쓰기 축이 생기면
    그것도 함께 빨개진다.
    """
    script = _script("scripts/run-admin-stack.sh")
    install_at = script.find('install -m 0644 "$ROOT_DIR/docker/dagster.yaml"')
    assert install_at >= 0, "admin:stack이 dagster.yaml을 설치하지 않는다 — 파서가 낡았다"

    rebase = script[install_at:]
    for key in _local_write_base_dirs():
        assert f"'{key}'" in rebase or f'"{key}"' in rebase, (
            f"admin:stack이 `{key}`를 호스트 자리로 옮기지 않는다. 컨테이너 전용 "
            "절대경로가 호스트 Dagster에 그대로 먹여져 run 상세를 여는 것만으로 "
            "PermissionError가 난다."
        )
    assert '"$DAGSTER_HOME_DIR"' in rebase


@pytest.mark.unit
def test_sealed_validator_accepts_the_config_this_repo_actually_ships() -> None:
    """`docker/dagster.yaml`은 `_validate_dagster_config`를 통과해야 한다.

    이 검사가 없어서 2026-09-12에 회전 사이클 하나가 탔다. 두 파일이 같은
    최상위 key 집합을 **각자** 들고 있는데 서로를 본 적이 없었다 — 한쪽에
    `local_artifact_storage`/`compute_logs`를 더하자 다른 쪽이
    `dagster_storage_target_not_sealed`로 거절했고, 그 사실은 prod rebuild가
    죽고 나서야 드러났다.

    이웃한 `test_dagster_storage_rejects_alternate_top_level_storage_keys`는 이걸
    못 잡는다. 그건 **거절되는 것**을 보는데, 두 파일이 어긋나면 그 거절은
    이유만 바뀐 채 여전히 일어나기 때문이다 — 항진명제다. 어긋남을 보려면
    **통과하는 것**을 봐야 한다.
    """
    module = _load_dagster_storage_module()

    module._validate_dagster_config((ROOT / "docker" / "dagster.yaml").read_bytes())


@pytest.mark.unit
@pytest.mark.parametrize("key", ["local_artifact_storage", "compute_logs"])
def test_sealed_validator_rejects_local_writes_outside_the_appuser_state(
    key: str,
) -> None:
    """key를 허용한 것이 "아무 데나 써도 된다"가 되지 않아야 한다.

    봉인의 뜻은 "로컬로 새지 않는다"이므로, 두 경로가 이미지가 appuser에게 넘긴
    `/opt/dagster/state` 밖을 가리키면 여전히 거절이다.
    """
    module = _load_dagster_storage_module()
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_bytes())
    config[key]["config"]["base_dir"] = "/opt/dagster/dagster_home/storage"

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_dagster_config(yaml.safe_dump(config).encode("utf-8"))

    assert caught.value.code == "dagster_storage_target_not_sealed"


@pytest.mark.unit
@pytest.mark.parametrize("key", ["local_artifact_storage", "compute_logs"])
@pytest.mark.parametrize(
    "escape",
    [
        "/opt/dagster/state/../dagster_home/storage",
        "/opt/dagster/state/..",
        "/opt/dagster/state",
        "opt/dagster/state/artifacts",
        "/opt/dagster/stateful/artifacts",
    ],
)
def test_sealed_validator_rejects_paths_that_only_look_like_the_state_root(
    key: str, escape: str
) -> None:
    """접두 비교만 하면 `state/../dagster_home`이 통과한다.

    그 문자열이 권한을 주지는 않는다 — config는 root 0444이고 sha256이 핀이다.
    이 검사가 잡으려는 것은 공격이 아니라 **오설정**이고, 오설정은 정확히 그런
    모양으로 온다. `/opt/dagster/stateful`처럼 접두만 같은 이웃 경로도 마찬가지다.
    """
    module = _load_dagster_storage_module()
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_bytes())
    config[key]["config"]["base_dir"] = escape

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_dagster_config(yaml.safe_dump(config).encode("utf-8"))

    assert caught.value.code == "dagster_storage_target_not_sealed"


@pytest.mark.unit
def test_sealed_validator_rejects_dropping_the_run_queue_limit() -> None:
    """`concurrency > runs`가 사라지면 상한이 버전 기본값으로 돌아간다.

    그 값이 무엇인지는 Dagster 버전이 정하고 우리는 모른다 — 형제 저장소
    weather가 정확히 그 상태에서 두 번 멈췄다. 봉인이 그 복귀를 거부한다.
    """
    module = _load_dagster_storage_module()
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_bytes())
    del config["concurrency"]["runs"]

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_dagster_config(yaml.safe_dump(config).encode("utf-8"))

    assert caught.value.code == "dagster_storage_target_not_sealed"


@pytest.mark.unit
@pytest.mark.parametrize(
    "limit",
    [0, -1, None, "10", True],
)
def test_sealed_validator_rejects_a_run_queue_limit_that_is_not_a_positive_int(
    limit: object,
) -> None:
    """상한이 정수가 아니거나 1 미만이면 큐 계약이 성립하지 않는다.

    `True`도 거부한다 — `bool`은 `int`의 하위형이지만 `max_concurrent_runs: true`는
    yaml 오편집이고 1로 해석되면 전체 파이프라인이 직렬화된다.
    """
    module = _load_dagster_storage_module()
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_bytes())
    config["concurrency"]["runs"]["max_concurrent_runs"] = limit

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_dagster_config(yaml.safe_dump(config).encode("utf-8"))

    assert caught.value.code == "dagster_storage_target_not_sealed"


@pytest.mark.unit
@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda c: c.pop("retention"), id="retention-dropped"),
        pytest.param(lambda c: c.update(retention=None), id="retention-null"),
        pytest.param(lambda c: c.update(retention=14), id="retention-scalar"),
        pytest.param(
            lambda c: c.update(retention=["schedule", "sensor"]), id="retention-list"
        ),
        pytest.param(lambda c: c["retention"].pop("sensor"), id="sensor-dropped"),
        pytest.param(lambda c: c["retention"].pop("schedule"), id="schedule-dropped"),
        pytest.param(
            lambda c: c["retention"]["sensor"].__setitem__("purge_after_days", 0),
            id="zero-days",
        ),
        pytest.param(
            lambda c: c["retention"]["sensor"]["purge_after_days"].pop("failure"),
            id="status-missing",
        ),
        pytest.param(
            lambda c: c["retention"]["schedule"].__setitem__("purge_after_days", -1),
            id="keep-forever",
        ),
    ],
)
def test_sealed_validator_rejects_unbounded_tick_retention(
    mutate: object,
) -> None:
    """tick 보존은 **모든 status에 유한 상한**이어야 한다.

    두 모양이 다 유효하다 — bare int는 네 status 전부에, dict는 적힌 status에만
    적용된다. 그리고 적지 않은 status의 기본값은 `-1`(영구 보존)이라, dict를
    쓰면서 status 하나를 빼먹으면 그 종류는 상한 없이 남는다. `status-missing`
    변이가 그것을 잰다.

    `retention-null`/`retention-scalar`/`retention-list`는 오류 **코드**를 잰다.
    종전에는 `isinstance` 가드가 없어 이 셋이 `DagsterStorageMigrationError`가
    아니라 맨 `TypeError`로 새어 `main()`의 JSON 오류 봉투를 건너뛰었다 —
    배포 래퍼가 분류 코드를 잃는다.
    """
    module = _load_dagster_storage_module()
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_bytes())
    mutate(config)  # type: ignore[operator]

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_dagster_config(yaml.safe_dump(config).encode("utf-8"))

    assert caught.value.code == "dagster_storage_target_not_sealed"


@pytest.mark.unit
@pytest.mark.parametrize("key", ["local_artifact_storage", "compute_logs"])
def test_sealed_validator_rejects_dropping_a_local_write_declaration(
    key: str,
) -> None:
    """선언을 지우면 Dagster가 기본값인 봉인된 `DAGSTER_HOME`으로 되돌아간다."""
    module = _load_dagster_storage_module()
    config = yaml.safe_load((ROOT / "docker" / "dagster.yaml").read_bytes())
    del config[key]

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_dagster_config(yaml.safe_dump(config).encode("utf-8"))

    assert caught.value.code == "dagster_storage_target_not_sealed"


@pytest.mark.unit
def test_dagster_storage_rejects_appuser_writable_config_parent() -> None:
    module = _load_dagster_storage_module()
    writable_parent = SimpleNamespace(st_mode=stat.S_IFDIR | 0o777, st_uid=0)

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._validate_root_owned_directory(writable_parent)

    assert caught.value.code == "unsafe_dagster_home_parent"


_FAKE_DAGSTER_HEAD: Final = "fake_dagster_head"
_FAKE_CONTRACT_COLUMNS: Final = {
    "runs": ("id", "run_id", "run_body"),
    "secondary_indexes": ("id", "name", "migration_completed"),
}
_FAKE_CONTRACT_INDEXES: Final = {
    "runs": ("idx_run_id", "runs_pkey"),
    "secondary_indexes": ("secondary_indexes_pkey",),
}
_FAKE_REQUIRED_MIGRATIONS: Final = ("run_partitions", "run_repo_label_tags")
#: ADR-102 이전 이미지가 metadata DB에 설치하던 outbox. 대역이 그 의존을 흉내 낸다.
_LEGACY_OUTBOX_TABLES: Final = frozenset(
    {
        "ktm_dagster_storage_operation_intents",
        "ktm_dagster_storage_operation_receipts",
    }
)
_LEGACY_OUTBOX_FUNCTION: Final = "ktm_reject_dagster_storage_operation_mutation"
_MIGRATION_ERROR_SCHEMA: Final = "kor-travel-map.dagster-storage-migration-error.v1"


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def one(self) -> tuple[Any, ...]:
        assert len(self._rows) == 1
        return self._rows[0]

    def scalar_one(self) -> Any:
        return self.one()[0]


class _FakeTransaction:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *_args: object) -> None:
        return None


class _FakeMetadataDatabase:
    """storage one-shot이 보내는 SQL만 해석하는 metadata DB 대역.

    진짜 PostgreSQL이 아니다. 그러나 one-shot이 **무엇을 읽고 무엇을 바꾸는지**를
    상태로 들고 있어서, 같은 대역에서 두 번 돌리면 두 번째 실행이 첫 실행이 남긴 상태를
    본다. 옛 outbox의 두 의존(receipt→intent FK, 두 불변 trigger→함수)도 흉내 낸다 —
    PostgreSQL처럼 의존하는 객체가 남은 채로 지우려 하면 실패한다
    (`test_the_fake_metadata_database_enforces_the_outbox_drop_dependencies`).
    """

    def __init__(
        self,
        *,
        schemas: set[str] | None = None,
        tables: dict[str, set[str]] | None = None,
        indexes: dict[str, set[str]] | None = None,
        version_rows: tuple[str, ...] | None = None,
        completed_markers: set[str] | None = None,
        functions: set[str] | None = None,
    ) -> None:
        self.schemas = set(schemas or ())
        self.tables = {name: set(columns) for name, columns in (tables or {}).items()}
        self.indexes = {name: set(names) for name, names in (indexes or {}).items()}
        #: ``None``이면 ``public.alembic_version`` 표 자체가 없다.
        self.version_rows = version_rows
        self.completed_markers = set(completed_markers or ())
        self.functions = set(functions or ())
        self.statements: list[str] = []
        self.locked = False

    def begin(self) -> _FakeTransaction:
        return _FakeTransaction()

    def commit(self) -> None:
        return None

    def close(self) -> None:
        return None

    def writes(self) -> list[str]:
        return [
            statement
            for statement in self.statements
            if statement.split(" ", 1)[0]
            in {"CREATE", "DROP", "ALTER", "INSERT", "UPDATE", "DELETE", "TRUNCATE"}
        ]

    def execute(
        self, statement: object, parameters: dict[str, Any] | None = None
    ) -> _FakeResult:
        sql = " ".join(str(statement).split())
        self.statements.append(sql)
        params = parameters or {}
        if "pg_advisory_lock(" in sql:
            self.locked = True
            return _FakeResult([(None,)])
        if "pg_advisory_unlock(" in sql:
            unlocked, self.locked = self.locked, False
            return _FakeResult([(unlocked,)])
        if "FROM pg_catalog.pg_namespace WHERE nspname" in sql:
            return _FakeResult([(len(self.schemas & set(params["schemas"])),)])
        if "to_regclass('public.alembic_version')" in sql:
            return _FakeResult([(self.version_rows is not None,)])
        if "SELECT 1 FROM public.alembic_version" in sql:
            assert self.version_rows is not None
            return _FakeResult(
                [(bool(set(self.version_rows) & set(params["revisions"])),)]
            )
        if sql.startswith("DROP TABLE IF EXISTS "):
            names = {
                name.strip().removeprefix("public.")
                for name in sql.removeprefix("DROP TABLE IF EXISTS ").split(",")
            }
            survivors = set(self.tables) - names
            if (
                "ktm_dagster_storage_operation_intents" in names
                and "ktm_dagster_storage_operation_receipts" in survivors
            ):
                raise RuntimeError("receipt FK still depends on the intent table")
            for name in names:
                self.tables.pop(name, None)
                self.indexes.pop(name, None)
            return _FakeResult([])
        if sql.startswith("DROP FUNCTION IF EXISTS "):
            name = (
                sql.removeprefix("DROP FUNCTION IF EXISTS ")
                .removeprefix("public.")
                .removesuffix("()")
            )
            if name == _LEGACY_OUTBOX_FUNCTION and _LEGACY_OUTBOX_TABLES & set(self.tables):
                raise RuntimeError("immutable triggers still depend on the function")
            self.functions.discard(name)
            return _FakeResult([])
        if "JOIN pg_catalog.pg_attribute" in sql:
            rows = [
                (table_name, column_name)
                for table_name, columns in self.tables.items()
                for column_name in sorted(columns)
            ]
            if self.version_rows is not None:
                rows.append(("alembic_version", "version_num"))
            return _FakeResult(rows)
        if "FROM pg_catalog.pg_index" in sql:
            return _FakeResult(
                [
                    (table_name, index_name)
                    for table_name, names in self.indexes.items()
                    for index_name in sorted(names)
                ]
            )
        if "SELECT version_num FROM public.alembic_version" in sql:
            assert self.version_rows is not None
            return _FakeResult([(row,) for row in sorted(self.version_rows)])
        if "FROM public.secondary_indexes" in sql:
            assert "secondary_indexes" in self.tables
            return _FakeResult([(name,) for name in sorted(self.completed_markers)])
        raise AssertionError(f"대역이 모르는 SQL: {sql}")


class _FakeMetadataEngine:
    def __init__(self, database: _FakeMetadataDatabase) -> None:
        self.database = database

    def connect(self) -> _FakeMetadataDatabase:
        return self.database

    def dispose(self) -> None:
        return None


def _install_fake_contract(database: _FakeMetadataDatabase) -> None:
    """Dagster `create_all` + stamp가 남기는 것을 대역에 심는다."""

    for table_name, columns in _FAKE_CONTRACT_COLUMNS.items():
        database.tables.setdefault(table_name, set()).update(columns)
    for table_name, names in _FAKE_CONTRACT_INDEXES.items():
        database.indexes.setdefault(table_name, set()).update(names)
    database.version_rows = (_FAKE_DAGSTER_HEAD,)


def _metadata_database_at_head() -> _FakeMetadataDatabase:
    database = _FakeMetadataDatabase(completed_markers=set(_FAKE_REQUIRED_MIGRATIONS))
    _install_fake_contract(database)
    return database


def _with_legacy_outbox(database: _FakeMetadataDatabase) -> _FakeMetadataDatabase:
    database.tables["ktm_dagster_storage_operation_intents"] = {"operation_id"}
    database.tables["ktm_dagster_storage_operation_receipts"] = {"operation_id"}
    database.functions.add(_LEGACY_OUTBOX_FUNCTION)
    return database


_IMAGE_DAGSTER_HOME: Final = Path("/opt/dagster/dagster_home")
_FAKE_METADATA_DSN: Final = "postgresql://redacted/metadata"
_PERMIT_INPUT_CASES: Final = pytest.mark.parametrize(
    "permit_inputs",
    [
        {},
        {
            "KOR_TRAVEL_MAP_DAGSTER_STORAGE_PERMIT_IMAGE_ID": "sha256:" + "0" * 64,
            "KOR_TRAVEL_MAP_DAGSTER_STORAGE_CONFIG_SHA256": "f" * 64,
        },
        {
            "KOR_TRAVEL_MAP_DAGSTER_STORAGE_PERMIT_IMAGE_ID": "",
            "KOR_TRAVEL_MAP_DAGSTER_STORAGE_CONFIG_SHA256": "not-a-digest",
        },
    ],
    ids=["absent", "stale", "malformed"],
)


def _seal_shipped_dagster_config_into_image_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    yaml_uid: int = 0,
) -> bytes:
    """이미지의 root 소유 봉인을 테스트 호스트에 재현한다.

    이미지에는 root 소유 `/opt`·`/opt/dagster`·`/opt/dagster/dagster_home`과 그 안의
    uid 0 · `0444` · nlink 1 `dagster.yaml`이 있다. 테스트 호스트에는 그 경로도 root
    소유 파일도 없으므로 **그 네 경로의 `lstat`과 yaml `open`만** 저장소가 싣는
    `docker/dagster.yaml`의 tmp 사본으로 돌린다. 그 밖의 봉인 검사
    (`_require_migration_environment` → `_safe_dagster_config` →
    `_validate_dagster_config`)는 진짜 코드가 돈다 — env 검증을 통째로 대역으로 바꾸면
    permit env 검사가 그 안에 되살아나도 아래 검사가 초록으로 남는다.
    """

    raw = (ROOT / "docker" / "dagster.yaml").read_bytes()
    shipped = tmp_path / "shipped-dagster.yaml"
    shipped.write_bytes(raw)
    real = os.stat(shipped)
    image_yaml = _IMAGE_DAGSTER_HOME / "dagster.yaml"
    image_directories = {Path("/opt"), Path("/opt/dagster"), _IMAGE_DAGSTER_HOME}
    original_lstat = Path.lstat
    original_open = os.open

    def lstat(self: Path) -> os.stat_result:
        if self in image_directories:
            return os.stat_result((stat.S_IFDIR | 0o755, 1, 1, 2, 0, 0, 4096, 0, 0, 0))
        if self == image_yaml:
            return os.stat_result(
                (
                    stat.S_IFREG | 0o444,
                    real.st_ino,
                    real.st_dev,
                    1,
                    yaml_uid,
                    0,
                    real.st_size,
                    0,
                    0,
                    0,
                )
            )
        return original_lstat(self)

    def open_(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == image_yaml:
            return original_open(shipped, flags, *args, **kwargs)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(os, "open", open_)
    return raw


def _storage_environment(**extra: str) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "DAGSTER_HOME": str(_IMAGE_DAGSTER_HOME),
        "KOR_TRAVEL_MAP_DAGSTER_PG_URL": _FAKE_METADATA_DSN,
        **extra,
    }


def _wire_storage_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    database: _FakeMetadataDatabase,
) -> dict[str, list[object]]:
    """one-shot의 **외부 경계**만 대역으로 바꾼다.

    바꾸는 것: 설치된 Dagster head·catalog 계약, DB 연결, Dagster CLI subprocess,
    `create_all` + stamp. 그 사이의 순서·가드·outbox 제거·부분집합 검사는 진짜 코드다.
    env·`dagster.yaml` 검증도 대역이 아니다 — `main()`을 부르는 검사는
    `_seal_shipped_dagster_config_into_image_paths`로 이미지 경로만 재현한다.
    """

    calls: dict[str, list[object]] = {"bootstrap": [], "instance_migrate": []}
    monkeypatch.setattr(module, "_dagster_storage_head", lambda: _FAKE_DAGSTER_HEAD)
    monkeypatch.setattr(
        module,
        "_dagster_metadata_contract",
        lambda: (
            (),
            dict(_FAKE_CONTRACT_COLUMNS),
            dict(_FAKE_CONTRACT_INDEXES),
            _FAKE_REQUIRED_MIGRATIONS,
        ),
    )
    monkeypatch.setattr(module, "_installed_application_revisions", lambda: {"400", "401"})
    monkeypatch.setattr(module, "create_engine", lambda _dsn: _FakeMetadataEngine(database))

    def bootstrap(connection: object, *_args: object, **_kwargs: object) -> None:
        assert connection is database
        calls["bootstrap"].append(True)
        _install_fake_contract(database)

    def instance_migrate(environment: dict[str, str]) -> None:
        # Dagster `instance migrate` + `reindex`: version을 head로 올리고 필수 data
        # migration marker를 채운다. 이미 끝난 것은 다시 하지 않는다(그 자체가 멱등).
        calls["instance_migrate"].append(dict(environment))
        assert database.version_rows is not None
        database.version_rows = (_FAKE_DAGSTER_HEAD,)
        database.completed_markers |= set(_FAKE_REQUIRED_MIGRATIONS)

    monkeypatch.setattr(module, "_bootstrap_fresh_dagster_catalog", bootstrap)
    monkeypatch.setattr(module, "_run_dagster_instance_migrate", instance_migrate)
    return calls


_MIGRATED: Final = {
    "schema": "kor-travel-map.dagster-storage-migration.v4",
    "status": "migrated",
    "head": _FAKE_DAGSTER_HEAD,
}


@pytest.mark.unit
def test_the_fake_metadata_database_enforces_the_outbox_drop_dependencies() -> None:
    """아래 outbox 제거 검사의 전제 — 대역이 PostgreSQL의 DROP 의존을 실제로 거부한다.

    대역이 아무 순서나 받아 주면 "옛 outbox를 지웠다"는 검사는 순서가 틀려도 초록이다.
    """

    database = _with_legacy_outbox(_FakeMetadataDatabase())

    with pytest.raises(RuntimeError, match="triggers"):
        database.execute(
            "DROP FUNCTION IF EXISTS "
            "public.ktm_reject_dagster_storage_operation_mutation()"
        )
    with pytest.raises(RuntimeError, match="FK"):
        database.execute(
            "DROP TABLE IF EXISTS public.ktm_dagster_storage_operation_intents"
        )
    assert set(database.tables) >= _LEGACY_OUTBOX_TABLES
    assert _LEGACY_OUTBOX_FUNCTION in database.functions


@pytest.mark.unit
def test_the_image_seal_stand_in_still_runs_the_real_config_checks(
    tmp_path: Path,
) -> None:
    """아래 env 검사의 전제 — 이미지 경로 재현이 봉인 검사를 건너뛰지 않는다.

    같은 사본이라도 소유자가 root가 아니면 진짜 `_safe_dagster_config`가 거부해야 한다.
    재현이 검사 자체를 우회하면 "진짜 코드가 돈다"는 말이 거짓이 된다.
    """

    module = _load_dagster_storage_module()
    with pytest.MonkeyPatch.context() as monkeypatch:
        _seal_shipped_dagster_config_into_image_paths(monkeypatch, tmp_path, yaml_uid=999)
        with pytest.raises(module.DagsterStorageMigrationError) as caught:
            module._require_migration_environment(_storage_environment())

    assert caught.value.code == "invalid_dagster_yaml"


@pytest.mark.unit
@_PERMIT_INPUT_CASES
def test_dagster_storage_environment_validation_ignores_permit_inputs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    permit_inputs: dict[str, str],
) -> None:
    """ADR-102: env·`dagster.yaml` 봉인은 permit 입력을 보지 않는다.

    진짜 `_require_migration_environment`를 직접 부른다. permit env 검사가 그 안이나
    `_safe_dagster_config` 안에 되살아나면 `stale`/`malformed`가 빨개진다.
    """

    module = _load_dagster_storage_module()
    raw = _seal_shipped_dagster_config_into_image_paths(monkeypatch, tmp_path)

    assert module._require_migration_environment(
        _storage_environment(**permit_inputs)
    ) == (_FAKE_METADATA_DSN, "production", hashlib.sha256(raw).hexdigest())


@pytest.mark.unit
@_PERMIT_INPUT_CASES
def test_dagster_storage_migrates_a_fresh_database_without_any_permit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    permit_inputs: dict[str, str],
) -> None:
    """ADR-102: storage one-shot은 permit 없이 돈다.

    Manager는 전환기 동안 permit 디렉터리를 마운트하고 두 env를 넣을 수 있다. one-shot은
    그것을 **읽지 않는다** — 파일이 없어도, env가 낡았거나 깨져 있어도 결과가 같다.
    env·`dagster.yaml` 검증은 대역이 아니라 진짜 코드가 돈다.
    """

    # 전제: 이 호스트에 permit 파일이 없다. 있으면 "없이 돈다"를 재지 못하므로 조용히
    # 통과하지 않고 여기서 멈춘다.
    assert not Path("/run/kor-travel-map-dagster-storage-permit/permit.json").exists()
    module = _load_dagster_storage_module()
    database = _FakeMetadataDatabase()
    calls = _wire_storage_boundaries(monkeypatch, module, database)
    _seal_shipped_dagster_config_into_image_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(module.os, "environ", _storage_environment(**permit_inputs))

    exit_code = module.main(["migrate"])
    captured = capsys.readouterr()

    assert exit_code == 0, captured.err
    assert json.loads(captured.out) == _MIGRATED
    assert len(calls["bootstrap"]) == 1
    assert len(calls["instance_migrate"]) == 1
    assert database.version_rows == (_FAKE_DAGSTER_HEAD,)
    assert database.locked is False


@pytest.mark.unit
def test_dagster_storage_migrate_is_idempotent_on_the_same_database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """배포마다 도는 one-shot — 두 번째 실행은 첫 실행이 만든 head DB를 거부하지 않는다.

    종전에는 "final head인데 이번 operation의 intent가 없다"로 두 번째 배포를 막았다.
    """

    module = _load_dagster_storage_module()
    database = _FakeMetadataDatabase()
    calls = _wire_storage_boundaries(monkeypatch, module, database)
    _seal_shipped_dagster_config_into_image_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(module.os, "environ", _storage_environment())

    first_exit = module.main(["migrate"])
    first = capsys.readouterr()
    writes_after_first = len(database.writes())
    second_exit = module.main(["migrate"])
    second = capsys.readouterr()

    assert (first_exit, second_exit) == (0, 0), (first.err, second.err)
    assert json.loads(first.out) == json.loads(second.out) == _MIGRATED
    # bootstrap은 version table이 없던 첫 실행에서만. Dagster migrate/reindex는 매번
    # 돌지만 그 자체가 끝난 migration을 다시 하지 않는다.
    assert len(calls["bootstrap"]) == 1
    assert len(calls["instance_migrate"]) == 2
    # 두 번째 실행의 쓰기는 옛 outbox의 `IF EXISTS` DROP뿐이다.
    assert all(
        statement.startswith("DROP ") and " IF EXISTS " in statement
        for statement in database.writes()[writes_after_first:]
    )
    assert database.version_rows == (_FAKE_DAGSTER_HEAD,)


@pytest.mark.unit
def test_dagster_storage_drops_the_legacy_operation_outbox(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """ADR-102 이전 이미지가 만든 head DB — outbox·trigger 함수가 치워지고 성공한다."""

    module = _load_dagster_storage_module()
    database = _with_legacy_outbox(_metadata_database_at_head())
    calls = _wire_storage_boundaries(monkeypatch, module, database)
    _seal_shipped_dagster_config_into_image_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(module.os, "environ", _storage_environment())

    exit_code = module.main(["migrate"])
    captured = capsys.readouterr()

    assert exit_code == 0, captured.err
    assert json.loads(captured.out) == _MIGRATED
    assert not _LEGACY_OUTBOX_TABLES & set(database.tables)
    assert _LEGACY_OUTBOX_FUNCTION not in database.functions
    assert calls["bootstrap"] == []
    assert len(calls["instance_migrate"]) == 1


@pytest.mark.unit
@pytest.mark.parametrize(
    ("schemas", "version_rows"),
    [
        ({"feature"}, None),
        ({"provider_sync"}, None),
        ({"ops"}, None),
        (set(), ("401",)),
        # `public.alembic_version`에 여러 행이 있어도 그중 하나가 application
        # revision이면 application DB다.
        (set(), ("other", "400")),
    ],
)
def test_dagster_storage_refuses_an_application_database_before_any_write(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    schemas: set[str],
    version_rows: tuple[str, ...] | None,
) -> None:
    """관측 가드는 남는다 — DB가 application DB로 보이면 무엇도 바꾸기 전에 멈춘다.

    옛 outbox를 심어 두는 것은 "쓰기 전"을 재기 위해서다. 가드가 DROP보다 뒤에 서면
    outbox가 사라진다.
    """

    module = _load_dagster_storage_module()
    database = _with_legacy_outbox(
        _FakeMetadataDatabase(schemas=schemas, version_rows=version_rows)
    )
    calls = _wire_storage_boundaries(monkeypatch, module, database)
    _seal_shipped_dagster_config_into_image_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(module.os, "environ", _storage_environment())

    exit_code = module.main(["migrate"])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert json.loads(captured.err) == {
        "code": "dagster_storage_targets_application_schema",
        "schema": _MIGRATION_ERROR_SCHEMA,
    }
    assert database.writes() == []
    assert set(database.tables) >= _LEGACY_OUTBOX_TABLES
    assert calls == {"bootstrap": [], "instance_migrate": []}
    assert database.locked is False


@pytest.mark.unit
def test_dagster_storage_postcondition_accepts_objects_beyond_the_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DB가 배포를 넘어 살아남는다 — 여분의 표·column·index는 실패가 아니다(ADR-102)."""

    module = _load_dagster_storage_module()
    database = _metadata_database_at_head()
    _wire_storage_boundaries(monkeypatch, module, database)
    database.tables["ktm_hand_made_table"] = {"id"}
    database.tables["runs"].add("column_left_by_an_older_dagster")
    database.indexes["runs"].add("idx_left_by_an_older_dagster")
    database.completed_markers.add("marker_from_an_older_dagster")

    module._verify_dagster_catalog(database, head=_FAKE_DAGSTER_HEAD)


@pytest.mark.unit
@pytest.mark.parametrize(
    "damage",
    [
        "missing_column",
        "missing_table",
        "missing_index",
        "missing_marker",
        "old_version",
        "extra_version_row",
    ],
)
def test_dagster_storage_postcondition_rejects_anything_the_contract_expects_but_lacks(
    monkeypatch: pytest.MonkeyPatch,
    damage: str,
) -> None:
    module = _load_dagster_storage_module()
    database = _metadata_database_at_head()
    _wire_storage_boundaries(monkeypatch, module, database)
    if damage == "missing_column":
        database.tables["runs"].discard("run_body")
    elif damage == "missing_table":
        del database.tables["runs"]
    elif damage == "missing_index":
        database.indexes["runs"].discard("idx_run_id")
    elif damage == "missing_marker":
        database.completed_markers.discard("run_partitions")
    elif damage == "old_version":
        database.version_rows = ("older_dagster_head",)
    else:
        database.version_rows = (_FAKE_DAGSTER_HEAD, "another_head")

    with pytest.raises(module.DagsterStorageMigrationError) as caught:
        module._verify_dagster_catalog(database, head=_FAKE_DAGSTER_HEAD)

    assert caught.value.code == "dagster_catalog_postcondition_mismatch"


@pytest.mark.unit
def test_dagster_entrypoint_does_not_read_map_application_alembic() -> None:
    entrypoint = _script("docker/dagster-entrypoint.sh")

    assert "python -I -m alembic" not in entrypoint
    assert "alembic current" not in entrypoint
    assert "alembic heads" not in entrypoint
    assert "KOR_TRAVEL_MAP_MIGRATION_EXPECTED_HEAD" not in entrypoint
    assert "KOR_TRAVEL_MAP_MIGRATION_MODE" not in entrypoint


@pytest.mark.unit
def test_dagster_image_ships_storage_command_without_map_alembic_chain() -> None:
    dagster = _dockerfile("dagster.Dockerfile")

    assert "docker/dagster-storage-migrate.py /usr/local/bin/ktm-dagster-storage" in dagster
    assert "COPY --chown=appuser:appuser alembic.ini ./" not in dagster
    assert "COPY --chown=appuser:appuser alembic ./alembic" not in dagster


@pytest.mark.unit
def test_api_image_ships_static_application_schema_head_command() -> None:
    """candidate image는 head/fresh/permit 전용 executable을 함께 봉인한다."""
    api = _dockerfile("api.Dockerfile")
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert (
        "docker/application-schema-head.py /usr/local/bin/ktm-application-schema" in api
    )
    assert "/usr/local/bin/ktm-application-schema" in api
    # 봉인된 배포 one-shot 셋은 이미지에서 빠졌다. head attest command만 남는다 —
    # 그것은 sidecar를 읽지 않고 설치된 graph JSON만 읽는다.
    for removed in (
        "application-schema-fresh-300.py",
        "application-schema-fresh-finalize.py",
        "application-schema-final-permit.py",
        "application-schema-contract.py",
        "application-schema-db-contract.py",
    ):
        assert removed not in api
    assert "_application_migration_graph.json" in pyproject["tool"]["setuptools"][
        "package-data"
    ]["kortravelmap"]


@pytest.mark.unit
def test_docker_compose_runs_storage_migration_before_dagster_services() -> None:
    services = _compose()["services"]
    migration = services["dagster-storage-migrate"]

    assert migration["build"]["dockerfile"] == "docker/dagster.Dockerfile"
    assert migration["command"] == [
        "/usr/local/bin/ktm-dagster-storage",
        "migrate",
    ]
    assert migration["environment"]["DAGSTER_HOME"] == "/opt/dagster/dagster_home"
    assert migration["environment"]["KOR_TRAVEL_MAP_DAGSTER_PG_URL"]
    assert "KOR_TRAVEL_MAP_DAGSTER_PROFILE" in migration["environment"]
    assert "KOR_TRAVEL_MAP_DAGSTER_STORAGE_PERMIT_IMAGE_ID" in migration["environment"]
    assert (
        "KOR_TRAVEL_MAP_DAGSTER_STORAGE_PAIRED_RECEIPT_SHA256"
        in migration["environment"]
    )
    assert "KOR_TRAVEL_MAP_DAGSTER_STORAGE_CONFIG_SHA256" in migration["environment"]
    assert migration["volumes"] == [
        "kor-travel-map-dagster-storage-permit:"
        "/run/kor-travel-map-dagster-storage-permit:ro"
    ]
    assert migration["depends_on"]["dagster-db-init"]["condition"] == (
        "service_completed_successfully"
    )

    db_init = services["dagster-db-init"]
    assert (
        "kor-travel-map-dagster-storage-permit:"
        "/run/kor-travel-map-dagster-storage-permit" in db_init["volumes"]
    )
    assert any(
        "database-credential-preflight.sh:/usr/local/lib/kor-travel-map/"
        "database-credential-preflight.sh:ro" in volume
        for volume in db_init["volumes"]
    )
    init_command = _command_text(db_init["command"])
    assert "dagster-db-init is local-dev only" in init_command
    assert "validate_map_database_credentials KOR_TRAVEL_MAP_DAGSTER_PG_URL" in (
        init_command
    )
    assert "pg_control_system()" in init_command
    assert "local-compose-db-init" in init_command
    assert "dagster-storage-database-permit.v2" in init_command
    assert 'operation_id=' in init_command
    assert '\\"operation_id\\":\\"$$operation_id\\"' in init_command
    assert 'psql "$$KOR_TRAVEL_MAP_DAGSTER_PG_URL"' in init_command
    assert 'session_user' in init_command
    assert "current_user" in init_command
    assert "rolsuper" in init_command
    assert "rolcanlogin" in init_command
    assert "rolinherit" in init_command
    assert "rolcreatedb" in init_command
    assert "rolcreaterole" in init_command
    assert "rolreplication" in init_command
    assert "rolbypassrls" in init_command
    assert "rolconnlimit" in init_command
    assert "rolvaliduntil IS NULL" in init_command
    assert "rolconfig" in init_command
    assert "pg_db_role_setting" in init_command
    assert "pg_auth_members" in init_command
    assert "membership.member = role.oid" in init_command
    assert "membership.roleid = role.oid" in init_command
    assert "granted_role_count" in init_command
    assert "member_role_count" in init_command
    assert "Dagster metadata login must differ from the bootstrap login" in init_command
    assert "Dagster metadata login and database must share one dedicated identity" in init_command
    assert "reserved role cannot be used for Dagster metadata" in init_command
    assert "existing Dagster metadata resources require a sealed prior permit" in init_command
    assert (
        "existing Dagster metadata resources do not match the sealed prior permit"
        in init_command
    )
    assert "LOGIN NOINHERIT" in init_command
    assert "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS" in init_command
    assert "\\getenv metadata_password KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD" in init_command
    assert '-v metadata_password="$$KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD"' not in init_command
    assert "login_role_attributes" in init_command
    assert "ALTER ROLE" not in init_command
    assert "ALTER DATABASE" not in init_command
    assert "REVOKE" not in init_command
    assert init_command.index("role_count=") < init_command.index("CREATE ROLE")
    assert init_command.index("database_count=") < init_command.index("createdb ")

    fresh_metadata = services["dagster-db-init-fresh-300"]
    assert fresh_metadata["extends"] == {"service": "dagster-db-init"}
    assert fresh_metadata["profiles"] == ["fresh-init"]
    assert fresh_metadata["depends_on"]["db-role-bootstrap-300"]["condition"] == (
        "service_completed_successfully"
    )
    assert fresh_metadata["environment"]["KOR_TRAVEL_MAP_DAGSTER_PROFILE"] == (
        "local-dev"
    )
    fresh_application = services["db-application-schema-fresh"]
    assert "db-role-bootstrap-300" not in fresh_application["depends_on"]
    assert fresh_application["depends_on"]["dagster-db-init-fresh-300"][
        "condition"
    ] == "service_completed_successfully"

    host_overlay = _script("docker-compose.host.yml")
    host_init_block = host_overlay.split("  db-role-bootstrap-300:", maxsplit=1)[0]
    assert "    command:" not in host_init_block
    assert "KOR_TRAVEL_MAP_POSTGRES_INIT_HOST: 127.0.0.1" in host_init_block
    assert (
        "KOR_TRAVEL_MAP_DAGSTER_PG_URL: "
        "${KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL:?"
        "KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL is required}" in host_init_block
    )

    for service_name in ("dagster", "dagster-daemon"):
        depends_on = services[service_name]["depends_on"]
        assert depends_on["dagster-storage-migrate"]["condition"] == (
            "service_completed_successfully"
        )
        assert depends_on["api"]["condition"] == "service_healthy", service_name


@pytest.mark.unit
def test_fresh_profile_resolves_metadata_permit_before_application_schema(
    tmp_path: Path,
) -> None:
    reset_overlay = tmp_path / "reset-api-env-file.yml"
    reset_overlay.write_text(
        "services:\n  api:\n    env_file: !reset []\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "--profile",
            "fresh-init",
            "-f",
            str(ROOT / "docker-compose.yml"),
            "-f",
            str(reset_overlay),
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "COMPOSE_DISABLE_ENV_FILE": "1",
            "KOR_TRAVEL_MAP_API_PROFILE": "local-dev",
            "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": "resolver-dummy",
            "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET": "resolver-dummy",
            "KOR_TRAVEL_MAP_API_METRICS_TOKEN": "resolver-dummy",
            "KOR_TRAVEL_MAP_API_SERVICE_TOKEN": "resolver-dummy",
            "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN": _MANUAL_FEATURE_CREATE_TOKEN,
            "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": (
                _MANUAL_FEATURE_CREATE_DIGEST
            ),
            "KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH": "resolver-dummy",
            "KOR_TRAVEL_MAP_UI_SESSION_SECRET": "resolver-dummy",
            "KOR_TRAVEL_MAP_PG_DSN": "postgresql://service.invalid/map",
        },
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    normal_metadata = services["dagster-db-init"]
    fresh_metadata = services["dagster-db-init-fresh-300"]
    assert normal_metadata["environment"]["KOR_TRAVEL_MAP_DAGSTER_PROFILE"] == (
        "local-dev"
    )
    assert fresh_metadata["command"] == normal_metadata["command"]
    assert fresh_metadata["environment"] == {
        **normal_metadata["environment"],
        "KOR_TRAVEL_MAP_DAGSTER_PROFILE": "local-dev",
    }
    assert fresh_metadata["volumes"] == normal_metadata["volumes"]
    assert services["db-application-create-fresh-300"]["depends_on"]["postgres"][
        "condition"
    ] == "service_healthy"
    assert services["db-role-bootstrap-300"]["depends_on"][
        "db-application-create-fresh-300"
    ]["condition"] == "service_completed_successfully"
    assert fresh_metadata["depends_on"]["db-role-bootstrap-300"]["condition"] == (
        "service_completed_successfully"
    )
    assert services["db-application-schema-fresh"]["depends_on"][
        "dagster-db-init-fresh-300"
    ]["condition"] == "service_completed_successfully"


def _local_database_environment(*, metadata_identity: str) -> dict[str, str]:
    bootstrap_password = "bootstrap0000000000000000000000000000000000000000000000000000000"
    service_password = "service000000000000000000000000000000000000000000000000000000000"
    metadata_password = "metadata0000000000000000000000000000000000000000000000000000000"
    return {
        "KOR_TRAVEL_MAP_POSTGRES_INIT_HOST": "postgres",
        "KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_CONFIRM_DATABASE": "kor_travel_map",
        "KOR_TRAVEL_MAP_POSTGRES_DB": "kor_travel_map",
        "KOR_TRAVEL_MAP_POSTGRES_USER": "bootstrap",
        "KOR_TRAVEL_MAP_POSTGRES_PASSWORD": bootstrap_password,
        "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN": (
            "postgresql://bootstrap:"
            f"{bootstrap_password}@postgres:5432/kor_travel_map"
        ),
        # ADR-100: 세 principal password/DSN이 하나가 됐다. 남는 세 비밀번호
        # (bootstrap owner · service login · Dagster metadata login)는 여전히
        # 서로 달라야 하고 preflight의 pairwise 순회가 그것을 잰다.
        "KOR_TRAVEL_MAP_SERVICE_PASSWORD": service_password,
        "KOR_TRAVEL_MAP_PG_DSN": (
            "postgresql+asyncpg://ktm_feature_service:"
            f"{service_password}@postgres:5432/kor_travel_map"
        ),
        "KOR_TRAVEL_MAP_DAGSTER_PROFILE": "local-dev",
        "KOR_TRAVEL_MAP_DAGSTER_POSTGRES_DB": metadata_identity,
        "KOR_TRAVEL_MAP_DAGSTER_METADATA_USER": metadata_identity,
        "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD": metadata_password,
        "KOR_TRAVEL_MAP_DAGSTER_PG_URL": (
            f"postgresql://{metadata_identity}:{metadata_password}@"
            f"postgres:5432/{metadata_identity}"
        ),
        "PGPASSWORD": bootstrap_password,
    }


def _run_fresh_database_creator(
    tmp_path: Path,
    *,
    overrides: dict[str, str],
) -> tuple[subprocess.CompletedProcess[str], bool, bool]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    psql_marker = tmp_path / "psql.called"
    createdb_marker = tmp_path / "createdb.called"
    psql = bin_dir / "psql"
    psql.write_text(
        f"#!/bin/sh\nprintf called > {str(psql_marker)!r}\nexit 92\n",
        encoding="utf-8",
    )
    createdb = bin_dir / "createdb"
    createdb.write_text(
        f"#!/bin/sh\nprintf called > {str(createdb_marker)!r}\nexit 93\n",
        encoding="utf-8",
    )
    psql.chmod(0o755)
    createdb.chmod(0o755)
    command = _command_text(
        _compose()["services"]["db-application-create-fresh-300"]["command"]
    ).replace(
        "/usr/local/lib/kor-travel-map/database-credential-preflight.sh",
        str(ROOT / "scripts" / "database-credential-preflight.sh"),
    )
    environment = {
        **_local_database_environment(
            metadata_identity="kor_travel_map_dagster"
        ),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        **overrides,
    }
    result = subprocess.run(
        ["sh", "-c", command.replace("$$", "$")],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    return result, psql_marker.exists(), createdb_marker.exists()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("overrides", "expected_error"),
    [
        (
            {"KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_CONFIRM_DATABASE": "wrong_db"},
            "requires exact database confirmation",
        ),
        (
            {
                "KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN": (
                    "postgresql://bootstrap:wrong@postgres:5432/kor_travel_map"
                )
            },
            "credential does not match",
        ),
        (
            # ADR-100으로 새로 생긴 결박: 통합된 DSN도 특정 login
            # (`ktm_feature_service`)에 묶여 있어야 한다. 퇴역한 migrator login을
            # 같은 비밀번호로 끼워도 거부해야 한다.
            {
                "KOR_TRAVEL_MAP_PG_DSN": (
                    "postgresql+asyncpg://ktm_feature_migrator:"
                    "service000000000000000000000000000000000000000000000000000000000"
                    "@postgres:5432/kor_travel_map"
                )
            },
            "credential does not match",
        ),
        (
            {
                "KOR_TRAVEL_MAP_DAGSTER_PG_URL": (
                    "postgresql://kor_travel_map_dagster:"
                    "metadata0000000000000000000000000000000000000000000000000000000"
                    "@other-postgres:5432/kor_travel_map_dagster"
                )
            },
            "must share one canonical authority",
        ),
        (
            {"KOR_TRAVEL_MAP_POSTGRES_INIT_HOST": "other-postgres"},
            "must match KOR_TRAVEL_MAP_POSTGRES_INIT_HOST",
        ),
    ],
)
def test_fresh_database_creator_rejects_unbound_inputs_before_mutation(
    tmp_path: Path,
    overrides: dict[str, str],
    expected_error: str,
) -> None:
    result, psql_called, createdb_called = _run_fresh_database_creator(
        tmp_path,
        overrides=overrides,
    )

    assert result.returncode != 0
    assert expected_error in result.stderr
    assert psql_called is False
    assert createdb_called is False


def _run_dagster_db_init_command(
    tmp_path: Path,
    *,
    metadata_identity: str,
    role_count: int,
    database_count: int,
    overrides: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], str, bool]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    psql_log = tmp_path / "psql.log"
    createdb_marker = tmp_path / "createdb.called"
    psql = bin_dir / "psql"
    psql.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {str(psql_log)!r}\n"
        + "case \"$*\" in\n"
        + f"  *'FROM pg_roles'*) printf '{role_count}\\n' ;;\n"
        + f"  *'FROM pg_database'*) printf '{database_count}\\n' ;;\n"
        + "  *) exit 91 ;;\n"
        + "esac\n",
        encoding="utf-8",
    )
    createdb = bin_dir / "createdb"
    createdb.write_text(
        f"#!/bin/sh\nprintf called > {str(createdb_marker)!r}\nexit 93\n",
        encoding="utf-8",
    )
    psql.chmod(0o755)
    createdb.chmod(0o755)
    command = _command_text(_compose()["services"]["dagster-db-init"]["command"])
    command = command.replace(
        "/usr/local/lib/kor-travel-map/database-credential-preflight.sh",
        str(ROOT / "scripts" / "database-credential-preflight.sh"),
    )
    environment = {
        **_local_database_environment(metadata_identity=metadata_identity),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
    }
    environment.update(overrides or {})
    result = subprocess.run(
        ["sh", "-c", command.replace("$$", "$")],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    return (
        result,
        psql_log.read_text(encoding="utf-8") if psql_log.exists() else "",
        createdb_marker.exists(),
    )


@pytest.mark.unit
def test_dagster_db_init_rejects_production_before_database_mutation(
    tmp_path: Path,
) -> None:
    result, psql_log, createdb_called = _run_dagster_db_init_command(
        tmp_path,
        metadata_identity="kor_travel_map_dagster",
        role_count=0,
        database_count=0,
        overrides={"KOR_TRAVEL_MAP_DAGSTER_PROFILE": "production"},
    )

    assert result.returncode != 0
    assert "dagster-db-init is local-dev only" in result.stderr
    assert psql_log == ""
    assert createdb_called is False


@pytest.mark.unit
def test_dagster_db_init_rejects_changed_metadata_credential_before_psql(
    tmp_path: Path,
) -> None:
    reused_application_password = (
        "bootstrap0000000000000000000000000000000000000000000000000000000"
    )
    result, psql_log, createdb_called = _run_dagster_db_init_command(
        tmp_path,
        metadata_identity="kor_travel_map_dagster",
        role_count=0,
        database_count=0,
        overrides={
            "KOR_TRAVEL_MAP_DAGSTER_PG_URL": (
                "postgresql://kor_travel_map_dagster:"
                f"{reused_application_password}@unused.invalid/kor_travel_map_dagster"
            )
        },
    )

    assert result.returncode != 0
    assert "credential does not match" in result.stderr
    assert psql_log == ""
    assert createdb_called is False


@pytest.mark.unit
def test_dagster_db_init_rejects_application_role_before_database_mutation(
    tmp_path: Path,
) -> None:
    # ADR-100: `ktm_feature_dagster_runtime`은 더 이상 존재하지 않는 role이다.
    # 살아 있는 application LOGIN(`ktm_feature_service`)로 바꿔 둔다 — `ktm_*`
    # 예약 pattern을 재는 것은 같지만, 존재하지 않는 이름으로 재면 나중에 "이
    # 검사가 실제 role을 막는다"로 잘못 읽힌다.
    result, psql_log, createdb_called = _run_dagster_db_init_command(
        tmp_path,
        metadata_identity="ktm_feature_service",
        role_count=0,
        database_count=0,
    )

    assert result.returncode != 0
    assert "reserved role cannot be used for Dagster metadata" in result.stderr
    assert psql_log == ""
    assert createdb_called is False


@pytest.mark.unit
def test_dagster_db_init_rejects_unsealed_existing_resources_without_mutation(
    tmp_path: Path,
) -> None:
    result, psql_log, createdb_called = _run_dagster_db_init_command(
        tmp_path,
        metadata_identity="kor_travel_map_dagster",
        role_count=1,
        database_count=1,
    )

    assert result.returncode != 0
    assert "existing Dagster metadata resources require a sealed prior permit" in result.stderr
    assert "CREATE ROLE" not in psql_log
    assert "ALTER ROLE" not in psql_log
    assert "REVOKE" not in psql_log
    assert "ALTER DATABASE" not in psql_log
    assert createdb_called is False


@pytest.mark.unit
@pytest.mark.parametrize(("role_count", "database_count"), [(1, 0), (0, 1)])
def test_dagster_db_init_rejects_partial_resources_without_mutation(
    tmp_path: Path, role_count: int, database_count: int
) -> None:
    result, psql_log, createdb_called = _run_dagster_db_init_command(
        tmp_path,
        metadata_identity="kor_travel_map_dagster",
        role_count=role_count,
        database_count=database_count,
    )

    assert result.returncode != 0
    assert "partial state is not recoverable automatically" in result.stderr
    assert "CREATE ROLE" not in psql_log
    assert "ALTER ROLE" not in psql_log
    assert "ALTER DATABASE" not in psql_log
    assert createdb_called is False


@pytest.mark.unit
def test_host_overlay_inherits_dagster_identity_permit_producer(
    tmp_path: Path,
) -> None:
    """host overlay도 base DB-init command를 교체하지 않고 dedicated DSN만 바꾼다."""

    reset_overlay = tmp_path / "reset-env-file.yml"
    reset_overlay.write_text(
        "services:\n  api:\n    env_file: !reset []\n",
        encoding="utf-8",
    )
    env = {
        "PATH": os.environ["PATH"],
        "COMPOSE_DISABLE_ENV_FILE": "1",
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_METRICS_TOKEN": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_SERVICE_TOKEN": "resolver-dummy",
        "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN": _MANUAL_FEATURE_CREATE_TOKEN,
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": (
            _MANUAL_FEATURE_CREATE_DIGEST
        ),
        "KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH": "resolver-dummy",
        "KOR_TRAVEL_MAP_UI_SESSION_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_PG_DSN": "postgresql://service@example.invalid/ktm",
        "KOR_TRAVEL_MAP_DOCKER_DAGSTER_PG_URL": (
            "postgresql://metadata@example.invalid/ktm_dagster"
        ),
        "KOR_TRAVEL_MAP_DAGSTER_METADATA_USER": "metadata",
        "KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD": "resolver-dummy",
        "KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL": (
            "postgresql://metadata@127.0.0.1:55432/ktm_dagster"
        ),
    }
    resolved = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "--profile",
            "fresh-init",
            "-f",
            str(ROOT / "docker-compose.yml"),
            "-f",
            str(ROOT / "docker-compose.host.yml"),
            "-f",
            str(reset_overlay),
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    services = json.loads(resolved.stdout)["services"]
    init = services["dagster-db-init"]
    command = _command_text(init["command"])

    assert "local-compose-db-init" in command
    assert "pg_control_system()" in command
    assert init["environment"]["KOR_TRAVEL_MAP_POSTGRES_INIT_HOST"] == "127.0.0.1"
    assert init["environment"]["KOR_TRAVEL_MAP_DAGSTER_PG_URL"].endswith(
        "/ktm_dagster"
    )
    assert init["environment"]["KOR_TRAVEL_MAP_DAGSTER_METADATA_USER"] == "metadata"
    host_metadata_dsn = env["KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL"]
    for service_name in (
        "dagster-db-init",
        "dagster-db-init-fresh-300",
        "db-application-create-fresh-300",
        "db-role-bootstrap-300",
    ):
        service = services[service_name]
        assert service["network_mode"] == "host"
        assert service["environment"]["KOR_TRAVEL_MAP_DAGSTER_PG_URL"] == (
            host_metadata_dsn
        )
    assert services["db-application-schema-fresh"]["network_mode"] == "host"


@pytest.mark.unit
def test_admin_proxy_secret_minimum_is_enforced_at_runtime_boundaries() -> None:
    api_entrypoint = _script("docker/api-entrypoint.sh")
    admin_launcher = _script("scripts/run-admin-stack.sh")

    for script, length_expression in (
        (api_entrypoint, "${#api_proxy_secret}"),
        (admin_launcher, "${#frontend_proxy_secret}"),
    ):
        assert "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET" in script
        assert "at least 32 characters" in script
        assert length_expression in script


@pytest.mark.unit
def test_dagster_package_installs_postgres_storage_plugin() -> None:
    pyproject = tomllib.loads(
        (ROOT / "packages" / "kor-travel-map-dagster" / "pyproject.toml").read_text(
            encoding="utf-8"
        )
    )

    dependencies = pyproject["project"]["dependencies"]
    assert any(dep.startswith("dagster-postgres") for dep in dependencies)


@pytest.mark.unit
def test_runtime_docker_images_are_multistage_and_non_root() -> None:
    api = _dockerfile("api.Dockerfile")
    dagster = _dockerfile("dagster.Dockerfile")
    frontend = _dockerfile("frontend.Dockerfile")

    base = (
        "python:3.12-slim-trixie@sha256:"
        "d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14"
    )
    for image in (api, dagster):
        assert image.count(f"FROM {base} AS ") == 2
        assert f"ARG KOR_TRAVEL_MAP_BASE_IMAGE_REFERENCE={base}\n" in image
        assert f"ARG KOR_TRAVEL_MAP_BASE_IMAGE_ID={base.split('@')[1]}\n" in image
    assert " AS builder" in api
    assert " AS runtime" in api
    assert "USER appuser" in api
    assert _script("docker/api-entrypoint.sh").startswith("#!/bin/sh\n")
    assert "-e ." not in api

    assert " AS builder" in dagster
    assert " AS runtime" in dagster
    assert "USER appuser" in dagster
    assert _script("docker/dagster-entrypoint.sh").startswith("#!/bin/sh\n")
    assert 'ENTRYPOINT ["/usr/local/bin/dagster-entrypoint.sh"]' in dagster
    assert "-e ." not in dagster

    node_base = (
        "node:26.15.1-trixie-slim@sha256:"
        "a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e"
    )
    assert f"FROM --platform=$BUILDPLATFORM {node_base} AS deps" in frontend
    assert f"FROM --platform=$BUILDPLATFORM {node_base} AS builder" in frontend
    assert f"FROM {node_base} AS runner" in frontend
    assert "COPY --from=deps /app/package.json ./package.json" in frontend
    # 공통 guard 도구 규칙(T-417)이 받는 RUN 실행 파일만 쓰도록 이미지 내장
    # 비root `node` 사용자로 실행한다(groupadd/useradd RUN 없음).
    assert "USER node" in frontend
    assert "useradd" not in frontend


@pytest.mark.unit
def test_frontend_docker_image_uses_next_standalone_server() -> None:
    dockerfile = _dockerfile("frontend.Dockerfile")
    next_config = (
        ROOT / "packages" / "kor-travel-map-admin" / "frontend" / "next.config.ts"
    ).read_text(encoding="utf-8")

    assert 'output: "standalone"' in next_config
    assert "outputFileTracingRoot: workspaceRoot" in next_config
    assert ".next/standalone" in dockerfile
    assert (
        "COPY --from=builder --chown=node:node "
        "/app/packages/kor-travel-map-admin/frontend/public "
        "./packages/kor-travel-map-admin/frontend/public"
    ) in dockerfile
    assert 'CMD ["node", "packages/kor-travel-map-admin/frontend/server.js"]' in dockerfile
    assert "next start" not in dockerfile


@pytest.mark.unit
@pytest.mark.parametrize(
    "overlay",
    [
        "docker-compose.external-infra.yml",
        "docker-compose.external-db.yml",
        "docker-compose.external-object-store.yml",
    ],
)
def test_external_overlays_keep_candidate_storage_migration_ordering(
    overlay: str, tmp_path: Path
) -> None:
    """외부 infra에서도 같은 후보 image가 storage migration을 완료한 뒤 기동한다."""

    # api의 env_file(required, gitignored)은 병합 해석과 무관 — clean checkout
    # (CI)에서도 resolve되도록 테스트 전용 overlay로 비운다.
    reset_overlay = tmp_path / "reset-env-file.yml"
    reset_overlay.write_text(
        "services:\n  api:\n    env_file: !reset []\n",
        encoding="utf-8",
    )
    env = {
        "PATH": os.environ["PATH"],
        "COMPOSE_DISABLE_ENV_FILE": "1",
        # required(:?) 변수는 병합 해석에만 필요한 더미 — 컨테이너를 띄우지 않는다.
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_METRICS_TOKEN": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_SERVICE_TOKEN": "resolver-dummy",
        "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN": _MANUAL_FEATURE_CREATE_TOKEN,
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": (
            _MANUAL_FEATURE_CREATE_DIGEST
        ),
        "KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH": "resolver-dummy",
        "KOR_TRAVEL_MAP_UI_SESSION_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_PG_DSN": "postgresql://service@example.invalid/ktm",
        "KOR_TRAVEL_MAP_EXTERNAL_DOCKER_DAGSTER_PG_URL": (
            "postgresql://metadata@example.invalid/ktm_dagster"
        ),
        "KOR_TRAVEL_MAP_DOCKER_DAGSTER_PG_URL": (
            "postgresql://metadata@example.invalid/ktm_dagster"
        ),
    }
    resolved = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(ROOT / "docker-compose.yml"),
            "-f",
            str(ROOT / overlay),
            "-f",
            str(reset_overlay),
            "config",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
        cwd=ROOT,
    )
    services = json.loads(resolved.stdout)["services"]
    migration = services["dagster-storage-migrate"]
    assert migration["command"] == [
        "/usr/local/bin/ktm-dagster-storage",
        "migrate",
    ]
    assert migration["environment"]["KOR_TRAVEL_MAP_DAGSTER_PG_URL"]
    if overlay in {
        "docker-compose.external-db.yml",
        "docker-compose.external-infra.yml",
    }:
        assert "host.docker.internal=host-gateway" in migration["extra_hosts"]
    for name in ("dagster", "dagster-daemon"):
        depends = services[name].get("depends_on") or {}
        # external DB/infra overlay는 ownership transfer bootstrap을 profile로
        # 비활성화한다. 따라서 runtime은 운영자가 사전 provision한 전용 DB에만
        # 연결하며, profile-disabled service를 readiness edge로 참조하지 않는다.
        assert "db-role-bootstrap-300" not in depends, (overlay, name, depends)
        assert depends.get("dagster-storage-migrate", {}).get("condition") == (
            "service_completed_successfully"
        ), (overlay, name, depends)
        assert depends.get("api", {}).get("condition") == "service_healthy", (
            overlay,
            name,
            depends,
        )


@pytest.mark.unit
@pytest.mark.parametrize(
    "overlay",
    ["docker-compose.external-db.yml", "docker-compose.external-infra.yml"],
)
def test_host_external_overlays_use_only_the_final_host_metadata_dsn(
    overlay: str, tmp_path: Path
) -> None:
    """host가 final override이면 중간 external DSN secret은 요구하지 않는다."""

    reset_overlay = tmp_path / "reset-env-file.yml"
    reset_overlay.write_text(
        "services:\n  api:\n    env_file: !reset []\n",
        encoding="utf-8",
    )
    host_dsn = "postgresql://metadata@127.0.0.1:55432/kor_travel_map_dagster"
    env = {
        "PATH": os.environ["PATH"],
        "COMPOSE_DISABLE_ENV_FILE": "1",
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_CURSOR_SIGNING_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_METRICS_TOKEN": "resolver-dummy",
        "KOR_TRAVEL_MAP_API_SERVICE_TOKEN": "resolver-dummy",
        "KOR_TRAVEL_MAP_ADMIN_FEATURE_CREATE_TOKEN": _MANUAL_FEATURE_CREATE_TOKEN,
        "KOR_TRAVEL_MAP_API_ADMIN_FEATURE_CREATE_TOKEN_SHA256": (
            _MANUAL_FEATURE_CREATE_DIGEST
        ),
        "KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH": "resolver-dummy",
        "KOR_TRAVEL_MAP_UI_SESSION_SECRET": "resolver-dummy",
        "KOR_TRAVEL_MAP_PG_DSN": "postgresql://service@example.invalid/ktm",
        "KOR_TRAVEL_MAP_DOCKER_DAGSTER_PG_URL": (
            "postgresql://unused@example.invalid/ktm_dagster"
        ),
        "KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL": host_dsn,
    }
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "-f",
            str(ROOT / "docker-compose.yml"),
            # ADR-100: `docker-compose.local-dev.yml`은 삭제됐다. 그 overlay의 유일한
            # 내용은 API의 별도 migration DSN이었고, DSN이 하나가 된 뒤 그 파일이
            # 겹칠 것이 없다. `scripts/docker-up.sh`와 fresh-live e2e 런처도 이
            # `-f`를 더 이상 전달하지 않는다.
            "-f",
            str(ROOT / overlay),
            "-f",
            str(ROOT / "docker-compose.host.yml"),
            "-f",
            str(reset_overlay),
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    for name in ("dagster-storage-migrate", "dagster", "dagster-daemon"):
        assert services[name]["environment"]["KOR_TRAVEL_MAP_DAGSTER_PG_URL"] == (
            host_dsn
        )


@pytest.mark.unit
def test_tvn_m05_external_db_overlays_do_not_start_local_phase_services() -> None:
    """공유 DB는 같은 phase 절차를 운영자가 별도로 실행한다."""

    for overlay in (
        "docker-compose.external-infra.yml",
        "docker-compose.external-db.yml",
    ):
        text = _script(overlay)
        for service_name in (
            "db-role-bootstrap-300:",
        ):
            assert (
                f'{service_name}\n    profiles: ["local-infra"]' in text
            ), (overlay, service_name)

    object_store = _script("docker-compose.external-object-store.yml")
    assert "db-role-bootstrap-300:" not in object_store


def test_the_seoul_open_data_key_travels_with_the_datagokr_file_data_services() -> None:
    """서울 책방의 새 원천 키가 fileData를 돌리는 서비스에 닿아야 한다.

    서울 열린데이터광장은 data.go.kr과 **다른 포털이고 키도 다르다**. 키를 안
    넘기면 fileData 4종 중 서울 책방만 `ProviderCredentialMissing`으로 죽는다 —
    "키는 있는데 영원히 비활성"의 다른 모양이다.
    """

    services = _compose()["services"]
    holders = {
        name
        for name, service in services.items()
        if isinstance(service, dict)
        and "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY" in (service.get("environment") or {})
    }
    assert holders, "data.go.kr 키를 받는 서비스가 하나도 없다 — 검사가 공허하다"
    missing = sorted(
        name
        for name in holders
        if "KOR_TRAVEL_MAP_SEOUL_OPEN_DATA_API_KEY"
        not in services[name]["environment"]
    )
    assert not missing, f"서울 열린데이터광장 키를 못 받는 서비스: {missing}"


def _dagster_process_services() -> dict[str, dict[str, Any]]:
    """dagster 프로세스(webserver·daemon·code-server)를 띄우는 서비스. **이름으로 찾지 않는다.**"""
    markers = ("dagster-webserver", "dagster-daemon", "dagster code-server start")
    services = _compose()["services"]
    return {
        name: service
        for name, service in services.items()
        if any(marker in _command_text(service.get("command")) for marker in markers)
    }


#: exec 형식으로 셸을 다시 부르면(`["CMD", "sh", "-c", ...]`) 같은 래퍼가 돌아온다.
_SHELLS = frozenset({"sh", "/bin/sh", "bash", "/bin/bash"})


@pytest.mark.unit
def test_the_compose_declares_dagster_process_services() -> None:
    """유도의 전제 — 못 찾으면 아래 검사가 항진명제가 된다."""
    assert len(_dagster_process_services()) >= 3, sorted(_dagster_process_services())


@pytest.mark.unit
@pytest.mark.parametrize("service_name", sorted(_dagster_process_services()))
def test_dagster_probes_run_without_a_shell_and_orphans_are_reaped(service_name: str) -> None:
    """Manager #426과 같은 계약(2026-09-27 n150 healthcheck 폭주).

    docker는 컨테이너마다 probe를 하나씩만 돌리지만, `CMD-SHELL`은 timeout 때 `sh`만 죽이고 그 아래
    dagster-import Python을 고아로 남긴다. PID 1인 dagster는 고아를 거두지 않는다. n150에서 그렇게
    좀비가 565개 쌓였고 load가 137까지 갔다. exec 형식 probe와 `init: true`가 둘 다 필요하다.
    """
    service = _dagster_process_services()[service_name]
    test = (service.get("healthcheck") or {}).get("test")
    assert isinstance(test, list), f"`{service_name}`의 healthcheck test가 목록이 아니다: {test!r}"
    assert test[:1] == ["CMD"], (
        f"`{service_name}`의 healthcheck가 exec 형식(`CMD`)이 아니다: {str(test)[:80]}"
    )
    assert len(test) > 1, f"`{service_name}`의 healthcheck에 실행할 프로그램이 없다"
    assert test[1] not in _SHELLS, (
        f"`{service_name}`의 exec probe가 셸({test[1]})을 부른다 — CMD-SHELL과 같은 래퍼다."
    )
    assert service.get("init") is True, f"`{service_name}`에 `init: true`가 없다 — 좀비가 쌓인다."


@pytest.mark.unit
def test_dagster_heartbeat_branches_drop_the_previous_run_file_before_preflight() -> None:
    """H1 리뷰 P1 — /tmp는 컨테이너 재시작을 넘어 남고 init: true 아래 writer PID는 매번 같다.

    preflight(import + DB, 수 초) 동안 첫 healthcheck이 앞 실행의 낡은 파일을 보고 새 writer를
    SIGKILL하지 않도록, heartbeat 래퍼 두 분기(production·local)는 preflight **앞**에서
    파일을 지운다.
    """
    entrypoint = _script("docker/dagster-entrypoint.sh")
    production = entrypoint.split("\n    /usr/local/bin/python)\n", 1)[1].split(
        "\n    /usr/local/bin/ktm-dagster-storage)\n", 1
    )[0]
    local = entrypoint.split("\n    python | /usr/local/bin/python)\n", 1)[1].split(
        "\n    sh | /bin/sh)\n", 1
    )[0]
    for branch in (production, local):
        assert "rm -f -- /tmp/kt-heartbeat" in branch
        assert branch.index("rm -f -- /tmp/kt-heartbeat") < branch.index("runtime_preflight")
