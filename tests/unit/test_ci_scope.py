"""Map CI는 PR 변경 경로를 한 번 수집하고 두 job의 출력을 함께 쓴다."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import ci_scope

pytestmark = pytest.mark.unit

FRONTEND = "packages/kor-travel-map-admin/frontend/한글\t줄\n바꿈.ts"


@pytest.mark.parametrize(
    ("paths", "integration", "e2e"),
    [
        ([FRONTEND], "false", "true"),
        ([FRONTEND, "docs/moved.md"], "false", "true"),
        (["docs/안내.md"], "false", "false"),
        (["src/한글.py"], "true", "false"),
        ([], "true", "true"),
    ],
)
def test_outputs_share_one_diff(
    paths: list[str], integration: str, e2e: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = b"".join(name.encode() + b"\0" for name in paths)
    run = Mock(return_value=subprocess.CompletedProcess([], 0, raw))
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_BASE_REF", "main")
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    ci_scope.main()
    run.assert_called_once()
    command = run.call_args.args[0]
    assert command[-3:] == ["HEAD^1", "HEAD", "--"]
    assert {"--no-renames", "-z"} <= set(command)
    assert output.read_text(encoding="utf-8") == f"integration={integration}\ne2e={e2e}\n"


@pytest.mark.parametrize(
    "event",
    [("push", "main"), ("", ""), ("pull_request", "integration/t-vn"), ("pull_request", "")],
)
def test_only_main_pr_can_skip(event: tuple[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    read = Mock(side_effect=AssertionError)
    monkeypatch.setattr(ci_scope, "changed_or_none", read)
    assert ci_scope.scope(*event) == {"integration": True, "e2e": True}


def test_missing_parent_runs_both(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", Mock(side_effect=subprocess.CalledProcessError(1, "git"))
    )
    assert ci_scope.scope("pull_request", "main") == {"integration": True, "e2e": True}
