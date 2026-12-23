"""기동 전 설정 확인은 환경 변수 이름과 사유를 알리고, 설정한 값은 어디에도 내지 않는다."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from kortravelmap.api.settings import _ROTATING_DIGESTS, _ROTATING_TOKENS
from kortravelmap.api.settings_check import main

pytestmark = pytest.mark.unit

_API = "KOR_TRAVEL_MAP_API_"
_SHORT = "zq7Short"
_LEAK = "zq7LeakedValue-9f3b"
_GOOD_DIGEST = "ab" * 32


def _good(name: str) -> str:
    return f"{name}-0123456789abcdefghijklmnopqrstuv"


@pytest.fixture(autouse=True)
def production_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """운영 profile이 받아들이는 설정. 시험마다 한 값만 바꾼다."""

    for name in list(os.environ):
        if name.startswith(("KOR_TRAVEL_MAP_", "KT_OPS_")):
            monkeypatch.delenv(name)
    for name, value in {
        f"{_API}PROFILE": "production",
        f"{_API}DEBUG_ROUTES_ENABLED": "false",
        f"{_API}PUBLIC_API_KEY_REQUIRED": "true",
        "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET": _good("proxy"),
        f"{_API}CURSOR_SIGNING_SECRET": _good("cursor"),
        f"{_API}METRICS_TOKEN": _good("metrics"),
        f"{_API}SERVICE_TOKEN": _good("service"),
        f"{_API}OPS_READ_TOKEN": _good("read"),
        f"{_API}OPS_CANCEL_TOKEN": _good("cancel"),
        f"{_API}OPS_FIXTURE_TOKEN": _good("fixture"),
        f"{_API}ADMIN_FEATURE_CREATE_TOKEN_SHA256": _GOOD_DIGEST,
    }.items():
        monkeypatch.setenv(name, value)


def _principals(**changed: object) -> str:
    return json.dumps(
        [
            {
                "principal_id": "svc:one",
                "consumer_id": "one",
                "external_systems": ["one"],
                "token_sha256": "cd" * 32,
                "scopes": ["cache-target:command"],
                **changed,
            }
        ]
    )


def test_valid_settings_pass(capsys: pytest.CaptureFixture[str]) -> None:
    assert main() == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("name", "value", "reason"),
    [
        *((f"{_API}{field.upper()}", _SHORT, "") for field in _ROTATING_TOKENS),
        *((f"{_API}{field.upper()}", _LEAK, "") for field in _ROTATING_DIGESTS),
        (f"{_API}SERVICE_TOKEN", _SHORT, "too_short"),
        (f"{_API}SERVICE_TOKEN", "change-me-32-random-characters-value", "example_value"),
        ("KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET", _SHORT, "at least 32"),
        (f"{_API}CURSOR_SIGNING_SECRET", _SHORT, "at least 32"),
        (f"{_API}METRICS_TOKEN", f"{_LEAK} with space", ""),
        (f"{_API}ADMIN_FEATURE_CREATE_TOKEN_SHA256", _LEAK, "SHA-256"),
        ("KT_OPS_LIVE_TICKET_SECRET", _SHORT, "at least 32"),
        (f"{_API}PUBLIC_API_KEY_REQUIRED", _LEAK, "boolean"),
        (f"{_API}CACHE_TARGET_SERVICE_PRINCIPALS", f'[{{"token_sha256": "{_LEAK}"', "JSON"),
        (f"{_API}CACHE_TARGET_SERVICE_PRINCIPALS", _principals(token_sha256=_LEAK), "[0]"),
        (f"{_API}CACHE_TARGET_SERVICE_PRINCIPALS", _principals(scopes=[_LEAK]), "[0].scopes[0]"),
        (f"{_API}CACHE_TARGET_SERVICE_PRINCIPALS", _principals(**{_LEAK: 1}), "[0]"),
    ],
)
def test_a_bad_setting_is_named_without_its_value(
    name: str,
    value: str,
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(name, value)
    assert main() == 1
    output = "".join(capsys.readouterr())
    assert name in output
    assert reason in output
    assert value not in output
    assert "zq7" not in output


def test_the_command_hides_every_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(f"{_API}SERVICE_TOKEN", _SHORT)
    secrets = [value for name, value in os.environ.items() if name.endswith(("_TOKEN", "_SECRET"))]
    done = subprocess.run(
        [sys.executable, "-m", "kortravelmap.api.settings_check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
        timeout=60,
        check=False,
    )
    assert done.returncode == 1
    assert f"{_API}SERVICE_TOKEN is not usable: too_short" in done.stderr
    assert not [value for value in secrets if value in done.stdout + done.stderr]
    assert "Traceback" not in done.stderr
