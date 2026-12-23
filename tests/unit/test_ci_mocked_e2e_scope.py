"""``scripts/ci_mocked_e2e_scope.py`` — mocked e2e 건너뛰기 판정과 결과 판정을 고정한다.

이 판정은 "e2e가 읽는 경로" 목록이라, 목록이 입력 하나를 빠뜨리면 그 입력의 회귀가
e2e 없이 머지된다. 그래서 목록을 손으로 적은 사례만이 아니라 **실제 입력**(frontend
이미지의 COPY 원천, runner가 import하는 저장소 스크립트, CI 스크립트)에서 거꾸로 확인한다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts import ci_mocked_e2e_scope as scope

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_FRONTEND = "packages/kor-travel-map-admin/frontend"


@pytest.mark.parametrize(
    "paths",
    [
        [f"{_FRONTEND}/src/app/page.tsx"],
        [f"{_FRONTEND}/e2e/mocked-failure-manifest.json"],
        [f"{_FRONTEND}/e2e/run-mocked-checkpoint.mjs"],
        [f"{_FRONTEND}/playwright.config.ts"],
        ["packages/map-marker-react/src/maki.ts"],
        ["packages/kor-travel-map-api/openapi.json"],
        ["package-lock.json"],
        ["package.json"],
        [".npmrc"],
        [".gitattributes"],
        ["docker/frontend.Dockerfile"],
        ["scripts/ci-mocked-e2e.sh"],
        ["scripts/ci_mocked_e2e_scope.py"],
        [".github/workflows/mocked-e2e.yml"],
        # 범위 판정과 실행을 잇는 곳이다.
        [".github/workflows/ci.yml"],
        # 하나라도 관련이면 돈다.
        ["docs/tasks.md", f"{_FRONTEND}/src/app/page.tsx"],
        # 빈 목록은 판정 실패로 본다 — 시험을 더 도는 쪽으로 틀린다.
        [],
    ],
)
def test_paths_the_mocked_suite_reads_run_it(paths: list[str]) -> None:
    assert scope.e2e_needed(paths) is True


@pytest.mark.parametrize(
    "paths",
    [
        ["docs/journal.d/claude-ci-mocked-e2e.md"],
        ["src/kortravelmap/core/ids.py", "alembic/env.py"],
        ["packages/kor-travel-map-api/src/kortravelmap/api/app.py"],
        ["packages/kor-travel-map-dagster/src/kortravelmap/dagster/defs.py"],
        ["tests/integration/test_x.py", "pyproject.toml"],
        [".github/workflows/frontend.yml"],
        ["docker/api.Dockerfile"],
        # 접두가 같아도 다른 경로다.
        ["packages/kor-travel-map-admin/README.md"],
        ["package.json.bak"],
        ["packages/kor-travel-map-api/openapi.json.orig"],
    ],
)
def test_paths_the_mocked_suite_never_reads_skip_it(paths: list[str]) -> None:
    assert scope.e2e_needed(paths) is False


def test_every_frontend_image_build_input_is_relevant() -> None:
    """runner가 빌드하는 frontend 이미지의 COPY 원천이 전부 목록 안이다.

    Dockerfile이 새 파일을 COPY하기 시작하면 그 파일 변경이 e2e를 건너뛰지 않게 한다.
    """

    dockerfile = (_ROOT / "docker" / "frontend.Dockerfile").read_text(encoding="utf-8")
    sources: list[str] = []
    for line in dockerfile.splitlines():
        match = re.match(r"^COPY\s+(.*)$", line.strip())
        if match is None or "--from=" in line:
            continue
        tokens = [token for token in match.group(1).split() if not token.startswith("--")]
        sources.extend(tokens[:-1])
    assert len(sources) >= 10, sources
    missing = [
        source
        for source in sources
        if not scope.e2e_needed([source]) and not scope.e2e_needed([f"{source}/x"])
    ]
    assert missing == []


def test_every_repository_script_the_runner_imports_is_relevant() -> None:
    runner = (_ROOT / _FRONTEND / "e2e" / "run-mocked-checkpoint.mjs").read_text(
        encoding="utf-8"
    )
    imported = re.findall(r"\.\./\.\./\.\./\.\./(scripts/[\w.-]+)", runner)
    referenced = re.findall(r'"(scripts/[\w.-]+\.mjs)"', runner)
    paths = sorted({*imported, *referenced})
    assert "scripts/frontend-build-inputs.mjs" in paths
    assert "scripts/frontend-source-digest.mjs" in paths
    assert [path for path in paths if not scope.e2e_needed([path])] == []


def test_changed_paths_report_both_sides_of_a_rename() -> None:
    """rename 감지가 켜져 있으면 frontend 밖으로 옮긴 파일의 원래 경로가 사라진다."""

    source = (_ROOT / "scripts" / "ci_mocked_e2e_scope.py").read_text(encoding="utf-8")
    assert '"--no-renames"' in source


def test_non_pull_request_events_always_run_the_suite() -> None:
    assert scope.scope("push", "") is True
    assert scope.scope("", "") is True


def test_only_pull_requests_into_main_may_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    """base를 main으로 바꿔도 CI가 다시 돌지 않으므로 쌓은 PR에서는 건너뛰지 않는다."""

    monkeypatch.setattr(scope, "_changed_paths", lambda: ["docs/tasks.md"])
    assert scope.scope("pull_request", "main") is False
    assert scope.scope("pull_request", "integration/t-vn") is True
    assert scope.scope("pull_request", "") is True


@pytest.mark.parametrize(
    ("run_result", "needed", "passes"),
    [
        ("success", "true", True),
        ("success", "false", True),
        ("skipped", "false", True),
        # scope가 "돌아야 한다"고 했는데 건너뛰었다.
        ("skipped", "true", False),
        # scope job이 실패해 출력이 비었다 — 건너뛸 근거가 없다.
        ("skipped", "", False),
        ("failure", "true", False),
        ("cancelled", "true", False),
        ("failure", "false", False),
    ],
)
def test_verdict(run_result: str, needed: str, passes: bool) -> None:
    assert scope.verdict(run_result, needed) is passes
    assert scope.main(["verdict", run_result, needed]) == (0 if passes else 1)


def test_ci_workflow_wires_scope_run_and_verdict() -> None:
    """실행은 scope가 true일 때만 돌고, 건너뛴 이유는 gate가 확인한다."""

    workflows = _ROOT / ".github" / "workflows"
    jobs = yaml.safe_load((workflows / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    changes = jobs["changes"]
    assert changes["outputs"]["e2e"] == "${{ steps.e2e.outputs.e2e }}"
    [scope_step] = [step for step in changes["steps"] if step.get("id") == "e2e"]
    assert scope_step["run"] == "python scripts/ci_mocked_e2e_scope.py scope"

    call = jobs["mocked-e2e"]
    assert call["needs"] == "changes"
    assert call["if"] == "needs.changes.outputs.e2e == 'true'"
    assert call["uses"] == "./.github/workflows/mocked-e2e.yml"

    # 불린 workflow 안의 조건은 gate에 보이지 않는다 — 실행 job에는 조건을 두지 않는다.
    called = yaml.safe_load((workflows / "mocked-e2e.yml").read_text(encoding="utf-8"))["jobs"]
    [run_job] = called.values()
    assert "if" not in run_job
    run_commands = [step.get("run", "") for step in run_job["steps"]]
    assert "bash scripts/ci-mocked-e2e.sh" in run_commands
    upload = next(step for step in run_job["steps"] if step.get("uses", "").startswith(
        "actions/upload-artifact@"
    ))
    assert upload["if"] == "failure()"

    assert "mocked-e2e: e2e" in jobs["gate"]["steps"][-1]["with"]["skippable"].splitlines()
