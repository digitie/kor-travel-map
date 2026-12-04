"""`scripts/n150/valkey-state-audit.sh`의 판정 — 가짜 ``docker``로 응답을 꽂아 종료 코드를 본다.

Lua 판정 자체는 ``tests/integration/test_valkey_state_audit.py``가 실제 Valkey로 본다. 여기서는
셸이 응답을 읽는 방식만 본다: 0 정상 / 1 주의(고아·데이터셋 0개·메모리 비율) / 2 측정 실패
(오류 줄, 숫자가 아닌 값, 잘린 응답). 데이터셋 이름에 "error"가 들어가도 실패로 읽지 않는다.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(shutil.which("bash") is None, reason="bash 필요"),
]

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "n150" / "valkey-state-audit.sh"
_MEMORY = (
    "# Memory\r\nused_memory:88114744\r\nmaxmemory:1073741824\r\n"
    "maxmemory_policy:noeviction\r\n"
)
_FAKE_DOCKER = """#!/usr/bin/env bash
case "$1" in
  compose) echo deadbeef ;;
  exec)
    cat > /dev/null
    case "$*" in
      *"INFO memory"*) cat "$FAKE_DIR/memory" ;;
      *) cat "$FAKE_DIR/audit" ;;
    esac ;;
esac
"""


def _run(tmp_path: Path, audit: str, memory: str = _MEMORY) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(_FAKE_DOCKER, encoding="utf-8", newline="\n")
    docker.chmod(0o755)
    (tmp_path / "memory").write_text(memory, encoding="utf-8", newline="")
    (tmp_path / "audit").write_text(audit, encoding="utf-8", newline="")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_DIR": str(tmp_path),
    }
    return subprocess.run(
        ["bash", str(_SCRIPT)],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )


def test_clean_datasets_exit_zero(tmp_path: Path) -> None:
    result = _run(tmp_path, "ktm:state:v1:transport.rest_areas\n4\n0\n")
    assert result.returncode == 0, result.stderr
    assert "dataset ktm:state:v1:transport.rest_areas keys=4 orphans=0" in result.stdout


def test_orphans_warn(tmp_path: Path) -> None:
    result = _run(tmp_path, "ktm:state:v1:transport.fuel_stations\n20\n16\n")
    assert result.returncode == 1
    assert "고아 세대 키 16개" in result.stdout


def test_zero_datasets_warn(tmp_path: Path) -> None:
    result = _run(tmp_path, "")
    assert result.returncode == 1
    assert "하나도 없다" in result.stdout


def test_dataset_named_error_is_not_failure(tmp_path: Path) -> None:
    result = _run(tmp_path, "ktm:state:v1:weather.error_codes\n2\n0\n")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "audit",
    [
        "ERR Error running script\n",
        "(error) NOAUTH Authentication required.\n",
        "ktm:state:v1:transport.fuel_stations\n20\n",  # 잘린 응답
        "ktm:state:v1:transport.fuel_stations\n20\nabc\n",  # 숫자 아님
        "garbage\n1\n0\n",  # prefix 모양 아님
    ],
)
def test_malformed_audit_exits_two(tmp_path: Path, audit: str) -> None:
    result = _run(tmp_path, audit)
    assert result.returncode == 2
    assert "측정 실패" in result.stderr


def test_malformed_memory_exits_two(tmp_path: Path) -> None:
    result = _run(tmp_path, "ktm:state:v1:a\n1\n0\n", memory="used_memory:12x\nmaxmemory:0\n")
    assert result.returncode == 2
    assert "정수가 아니다" in result.stderr
