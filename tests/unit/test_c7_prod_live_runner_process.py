"""C7 runner process/container lifecycle의 subprocess 회귀 테스트."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run-c7-prod-live-e2e.sh"
LIFECYCLE = ROOT / "scripts" / "lib" / "c7-prod-runner-lifecycle.sh"


@pytest.mark.parametrize(
    ("signal_name", "expected_status"),
    [("INT", 128 + signal.SIGINT), ("TERM", 128 + signal.SIGTERM)],
)
def test_lifecycle_preserves_signal_exit_status(
    tmp_path: Path,
    signal_name: str,
    expected_status: int,
) -> None:
    marker = tmp_path / "exit-status"
    script = f"""
set -euo pipefail
source {LIFECYCLE!s}
trap 'printf "%s" "$?" > {marker!s}' EXIT
trap 'exit_for_signal {expected_status}' {signal_name}
kill -s {signal_name} "$$"
"""

    result = subprocess.run(
        ["/bin/bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=5,
    )

    assert result.returncode == expected_status, result.stderr
    assert marker.read_text(encoding="ascii") == str(expected_status)


def test_retired_target_blocks_runner_before_docker_or_state_mutation(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for command in ("dirname", "git", "python3", "timeout"):
        resolved = shutil.which(command)
        assert resolved is not None
        (fake_bin / command).symlink_to(resolved)

    result = subprocess.run(
        ["/bin/bash", str(RUNNER)],
        capture_output=True,
        env={"PATH": str(fake_bin)},
        text=True,
        timeout=10,
    )

    assert result.returncode != 0
    assert "C7 writes blocked: no approved zero-upstream target" in result.stderr
    assert "required command is missing" not in result.stderr
    assert "BLOCKED.json" not in result.stderr


def test_docker_preflight_still_rejects_a_missing_binary(tmp_path: Path) -> None:
    """Exercise only the tool guard without overriding the production write fence."""
    script = RUNNER.read_text(encoding="utf-8")
    helpers = script[script.index("die() {") : script.index("initialize_state_paths() {")]
    result = subprocess.run(
        ["/bin/bash", "-c", helpers + "\nrequire_command docker"],
        capture_output=True,
        env={"PATH": str(tmp_path)},
        text=True,
        timeout=5,
    )
    assert result.returncode != 0
    assert "required command is missing: docker" in result.stderr
    assert not list(tmp_path.iterdir())


def test_lifecycle_terminates_term_resistant_child_with_bounded_wait() -> None:
    script = f"""
set -euo pipefail
source {LIFECYCLE!s}
setsid /bin/bash -c 'trap "" TERM; while :; do /bin/sleep 1; done' &
ACTIVE_COMMAND_PID=$!
ACTIVE_COMMAND_PGID=$ACTIVE_COMMAND_PID
terminate_active_command 2
[[ -z "$ACTIVE_COMMAND_PID" ]]
[[ -z "$ACTIVE_COMMAND_PGID" ]]
"""

    result = subprocess.run(
        ["/bin/bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=5,
    )

    assert result.returncode == 0, result.stderr


def test_lifecycle_fake_docker_removes_exact_residual_container(
    tmp_path: Path,
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    container_id = "a" * 64
    cid = tmp_path / "container-10.cid"
    cid.write_text(container_id, encoding="ascii")
    cid.chmod(0o600)
    runtime = tmp_path / "runtime.A1b2C3"
    reference = tmp_path / "container-10.json"
    reference.write_text(
        json.dumps(
            {
                "container_name": "kor-travel-map-c7-e2e-10",
                "creator_pgid": 0,
                "creator_pid": 0,
                "creator_sid": 0,
                "creator_start_ticks": 0,
                "phase": "created",
                "runtime": str(runtime),
                "version": 1,
            }
        ),
        encoding="utf-8",
    )
    reference.chmod(0o600)
    outcome = tmp_path / "container-10.outcome.json"
    outcome.write_text('{"phase":"create","status":0,"version":1}\n', encoding="utf-8")
    outcome.chmod(0o600)
    marker = tmp_path / "removed"
    timeout_script = fake_bin / "timeout"
    timeout_script.write_text(
        '#!/bin/sh\nshift 2\nexec "$@"\n',
        encoding="utf-8",
    )
    timeout_script.chmod(0o700)
    docker_script = fake_bin / "docker"
    docker_script.write_text(
        "#!/bin/sh\n"
        'if [ "$1 $2" = "container ls" ]; then\n'
        f"  printf '%s\\n' '{container_id}'\n"
        "  exit 0\n"
        "fi\n"
        'if [ "$1 $2" = "container rm" ]; then\n'
        f"  : > '{marker}'\n"
        "  exit 0\n"
        "fi\n"
        "exit 2\n",
        encoding="utf-8",
    )
    docker_script.chmod(0o700)
    script = f"""
set -euo pipefail
source {LIFECYCLE!s}
ACTIVE_CID_FILE={cid!s}
ACTIVE_CONTAINER_REF_FILE={reference!s}
ACTIVE_CREATE_OUTCOME_FILE={outcome!s}
ACTIVE_CONTAINER_NAME=kor-travel-map-c7-e2e-10
RUNTIME_DIR={runtime!s}
remove_active_container {os.getuid()} {os.getgid()}
[[ ! -e "$ACTIVE_CID_FILE" ]]
[[ ! -e "$ACTIVE_CONTAINER_REF_FILE" ]]
[[ ! -e "$ACTIVE_CREATE_OUTCOME_FILE" ]]
"""
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"

    result = subprocess.run(
        ["/bin/bash", "-c", script],
        capture_output=True,
        env=env,
        text=True,
        timeout=5,
    )

    assert result.returncode == 0, result.stderr
    assert marker.exists()
