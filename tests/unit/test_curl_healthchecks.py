"""H1(2026-12-12) — HTTP healthcheck는 점검마다 인터프리터를 띄우지 않고 curl을 exec로 부른다.

odroid(4코어 ARM)·n150이 과부하일 때 Python/Node probe 자체가 timeout나 멀쩡한 서비스를
unhealthy로 만들었다. 점검 1회 자식 CPU(x86, 30회 평균): `python -c urllib` 25.8 ms, `node -e`
29.5 ms, curl 5.9 ms. 정본 argv는 transport PR #372와 같다 — 2xx만 성공, 3xx는 실패
(`--location --max-redirs 0` → exit 47), 1 MiB 상한, 전체 시간 상한, proxy env 무시, 무출력.

이 파일은 (1) compose가 선언한 argv가 정본과 같은지, (2) 그 argv를 호스트 curl로 실제 로컬
HTTP 서버에 돌렸을 때 판정이 맞는지, (3) runtime 이미지가 curl을 설치하는지를 잰다.
"""

from __future__ import annotations

import http.server
import os
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

#: 정본 argv에서 URL만 뺀 앞부분. 서비스마다 마지막 원소(URL)만 다르다.
CURL_PREFIX: list[str] = [
    "CMD",
    "curl",
    "-q",
    "--silent",
    "--fail",
    "--location",
    "--max-redirs",
    "0",
    "--max-time",
    "4",
    "--max-filesize",
    "1048576",
    "--noproxy",
    "*",
    "--output",
    "/dev/null",
]

#: (compose 파일, 서비스) → 선언해야 하는 URL(compose 해석 전 문자열).
EXPECTED_URLS: dict[tuple[str, str], str] = {
    ("docker-compose.yml", "api"): "http://127.0.0.1:${KOR_TRAVEL_MAP_API_PORT:-12701}/health",
    ("docker-compose.yml", "frontend"): "http://127.0.0.1:12705/login",
    (
        "docker-compose.host.yml",
        "frontend",
    ): "http://127.0.0.1:${KOR_TRAVEL_MAP_ADMIN_WEB_PORT:-12705}/login",
}

_COMPOSE_FILES = (
    "docker-compose.yml",
    "docker-compose.host.yml",
    "docker-compose.external-db.yml",
    "docker-compose.external-infra.yml",
    "docker-compose.external-object-store.yml",
)


def _load(name: str) -> dict[str, Any]:
    text = (ROOT / name).read_text(encoding="utf-8")
    # host overlay는 `!reset` 태그를 쓴다 — 값만 필요하므로 태그를 무시하고 읽는다.
    loader = type("_L", (yaml.SafeLoader,), {})
    loader.add_multi_constructor(
        "!",
        lambda ldr, _suffix, node: (
            ldr.construct_sequence(node)
            if isinstance(node, yaml.SequenceNode)
            else ldr.construct_mapping(node)
            if isinstance(node, yaml.MappingNode)
            else ldr.construct_scalar(node)
        ),
    )
    data = yaml.load(text, Loader=loader)  # noqa: S506 - SafeLoader 파생, 태그만 무시
    assert isinstance(data, dict)
    return data


def _healthchecks() -> Iterator[tuple[str, str, dict[str, Any]]]:
    for name in _COMPOSE_FILES:
        for service_name, service in (_load(name).get("services") or {}).items():
            healthcheck = (service or {}).get("healthcheck")
            if healthcheck:
                yield name, service_name, healthcheck


@pytest.mark.parametrize(("compose", "service"), sorted(EXPECTED_URLS))
def test_http_healthcheck_is_canonical_curl_exec(compose: str, service: str) -> None:
    healthcheck = _load(compose)["services"][service]["healthcheck"]
    assert healthcheck["test"] == [*CURL_PREFIX, EXPECTED_URLS[(compose, service)]]
    # docker healthcheck timeout이 curl 전체 상한(4초)보다 길어야 curl이 먼저 끝난다.
    assert healthcheck["timeout"] == "5s"


@pytest.mark.parametrize(("compose", "service"), sorted(EXPECTED_URLS))
def test_curl_probed_services_reap_orphans(compose: str, service: str) -> None:
    """n150 운영 map-api 좀비 3·map-ui 6 — PID 1(uvicorn/node)은 고아를 거두지 않는다."""
    if compose != "docker-compose.yml":
        pytest.skip("overlay는 base의 init을 물려받는다")
    assert _load(compose)["services"][service].get("init") is True


def test_no_healthcheck_spawns_node_or_urllib_probe() -> None:
    """HTTP 판정만 하는 probe에 인터프리터가 돌아오지 않는다.

    dagster webserver의 GraphQL 본문 검사는 HTTP-only가 아니라 예외로 남는다.
    """
    for compose, service, healthcheck in _healthchecks():
        text = " ".join(str(part) for part in healthcheck["test"])
        assert "node -e" not in text, (compose, service)
        if "repositoriesOrError" not in text:
            assert "urllib.request" not in text, (compose, service)


def _seconds(value: str) -> float:
    units = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
    for suffix in ("ms", "s", "m", "h"):
        if value.endswith(suffix):
            return float(value[: -len(suffix)]) * units[suffix]
    raise AssertionError(value)


def test_no_healthcheck_interval_below_30_seconds() -> None:
    for compose, service, healthcheck in _healthchecks():
        interval = healthcheck.get("interval")
        assert interval is not None, (compose, service)
        assert _seconds(interval) >= 30, (compose, service, interval)
        # 기동 판정만 빠르게 — start_interval은 start_period 안에서만 돈다.
        if "start_interval" in healthcheck:
            assert "start_period" in healthcheck, (compose, service)


# --- runtime 이미지가 curl을 설치한다 ---------------------------------------------------------


def _stage(dockerfile: str, name: str) -> str:
    text = (ROOT / "docker" / dockerfile).read_text(encoding="utf-8")
    marker = f" AS {name}\n"
    start = text.index(marker)
    nxt = text.find("\nFROM ", start)
    return text[start : nxt if nxt != -1 else len(text)]


def test_api_runtime_image_installs_curl() -> None:
    runtime = _stage("api.Dockerfile", "runtime")
    assert "apt-get install -y --no-install-recommends ca-certificates curl" in runtime
    assert "rm -rf /var/lib/apt/lists/*" in runtime


def test_frontend_runner_image_installs_curl_through_static_script() -> None:
    """Common Node guard는 Node Dockerfile의 RUN을 npm/npx와 몇 data 명령으로만 받는다.

    그래서 OS 패키지 설치는 `RUN sh /절대경로.sh`(guard가 받는 정적 스크립트)로 한다.
    """
    runner = _stage("frontend.Dockerfile", "runner")
    assert "COPY docker/install-healthcheck-curl.sh /tmp/install-healthcheck-curl.sh" in runner
    assert (
        "RUN sh /tmp/install-healthcheck-curl.sh && rm /tmp/install-healthcheck-curl.sh" in runner
    )
    # USER node로 내려가기 전(root)에 설치해야 한다.
    assert runner.index("install-healthcheck-curl.sh") < runner.index("USER node")
    script = (ROOT / "docker" / "install-healthcheck-curl.sh").read_text(encoding="utf-8")
    commands = [
        line.strip()
        for line in script.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert commands == [
        "set -eu",
        "apt-get update",
        "apt-get install -y --no-install-recommends curl",
        "rm -rf /var/lib/apt/lists/*",
        "test -x /usr/bin/curl",
        "/usr/bin/curl --version >/dev/null",
    ]
    assert not any("npm" in command for command in commands)


# --- 선언된 argv의 실제 판정 --------------------------------------------------------------------

_BIG = b"x" * (1024 * 1024 + 1)
_RELEASE = threading.Event()


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:
        path = self.path
        if path.startswith("/status/"):
            code = int(path.rsplit("/", 1)[1])
            body = b"ok"
            self.send_response(code)
            if 300 <= code < 400:
                self.send_header("Location", "/status/200")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/truncated":
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"short")
            self.wfile.flush()
            self.close_connection = True
        elif path == "/big":
            self.send_response(200)
            self.send_header("Content-Length", str(len(_BIG)))
            self.end_headers()
            self.wfile.write(_BIG)
        elif path == "/stall":
            # curl이 --max-time 4로 먼저 끊는다. teardown이 풀어 주므로 스레드가 남지 않는다.
            _RELEASE.wait(8)
        else:
            self.send_response(404)
            self.end_headers()


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    # handler 스레드를 server_close가 기다리게 한다(연결 소켓이 시험 안에서 닫힌다).
    httpd.daemon_threads = False
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    yield f"http://{host}:{port}"
    _RELEASE.set()
    httpd.shutdown()
    # 듣는 소켓을 닫는다 — 안 닫으면 GC 때 ResourceWarning이 엉뚱한 다음 시험에서 터진다.
    httpd.server_close()
    thread.join(timeout=5)


def _argv(url: str) -> list[str]:
    # 선언된 argv 그대로 — `CMD`만 빼고 URL만 테스트 서버로 바꾼다.
    declared = _load("docker-compose.yml")["services"]["api"]["healthcheck"]["test"]
    assert declared[:1] == ["CMD"]
    return [*declared[1:-1], url]


@pytest.mark.skipif(shutil.which("curl") is None, reason="호스트에 curl이 없다")
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/status/200", 0),
        ("/status/204", 0),
        ("/status/299", 0),
        ("/status/302", 47),
        ("/status/503", 22),
        ("/truncated", 18),
        ("/big", 63),
    ],
)
def test_declared_argv_verdicts(server: str, path: str, expected: int) -> None:
    result = subprocess.run(  # noqa: S603 - 선언된 고정 argv
        _argv(server + path), capture_output=True, timeout=10, check=False
    )
    assert result.returncode == expected, (path, result)
    assert result.stdout == b""
    assert result.stderr == b""


@pytest.mark.skipif(shutil.which("curl") is None, reason="호스트에 curl이 없다")
def test_declared_argv_stall_is_bounded(server: str) -> None:
    started = time.monotonic()
    result = subprocess.run(  # noqa: S603 - 선언된 고정 argv
        _argv(server + "/stall"), capture_output=True, timeout=10, check=False
    )
    elapsed = time.monotonic() - started
    assert result.returncode == 28
    assert elapsed < 5.0, elapsed  # --max-time 4 < docker timeout 5s
    assert result.stdout == b""
    assert result.stderr == b""


@pytest.mark.skipif(shutil.which("curl") is None, reason="호스트에 curl이 없다")
def test_declared_argv_ignores_proxy_env(server: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # 닫힌 포트를 proxy로 줘도 `--noproxy *`라 직접 붙는다.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        dead = sock.getsockname()[1]
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "http_proxy": f"http://127.0.0.1:{dead}",
        "HTTP_PROXY": f"http://127.0.0.1:{dead}",
    }
    result = subprocess.run(  # noqa: S603 - 선언된 고정 argv
        _argv(server + "/status/200"),
        capture_output=True,
        timeout=10,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result
