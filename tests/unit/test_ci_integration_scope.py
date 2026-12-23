"""``scripts/ci_integration_scope.py`` — 통합 시험 건너뛰기 판정과 결과 판정을 고정한다."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import ci_integration_scope as scope

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "paths",
    [
        ["docs/journal.d/claude-ci-speed.md"],
        ["docs/tasks.md", "changelog.d/x.md", "CHANGELOG.md", "README.md"],
        ["packages/kor-travel-map-admin/frontend/src/app/page.tsx"],
        ["packages/map-marker-react/src/maki.ts", ".github/workflows/frontend.yml"],
    ],
)
def test_paths_the_integration_suite_never_reads_skip_it(paths: list[str]) -> None:
    assert scope.integration_needed(paths) is False


@pytest.mark.parametrize(
    "paths",
    [
        # 빈 목록은 판정 실패로 본다 — 시험을 더 도는 쪽으로 틀린다.
        [],
        # 통합 시험(test_evidence_restore.py)이 직접 읽는 유일한 문서.
        ["docs/backup-restore.md"],
        ["docs/tasks.md", "src/kortravelmap/core/ids.py"],
        ["alembic/env.py"],
        ["tests/integration/test_x.py"],
        ["packages/kor-travel-map-api/openapi.json"],
        ["packages/kor-travel-map-user-client/src/index.ts"],
        ["package-lock.json"],
        ["pyproject.toml"],
        [".github/workflows/ci.yml"],
        ["scripts/ci_integration_scope.py"],
        ["docker/constraints-dagster.txt"],
        # 접두가 같아도 다른 디렉터리는 허용 목록 밖이다.
        ["docsx/a.md"],
        ["packages/kor-travel-map-admin/README.md"],
    ],
)
def test_anything_else_runs_the_integration_suite(paths: list[str]) -> None:
    assert scope.integration_needed(paths) is True


def test_the_only_document_the_integration_suite_reads_is_not_skippable() -> None:
    """허용 목록이 docs/를 통째로 열면 통합 시험이 읽는 문서 변경을 건너뛴다.

    통합 시험이 저장소 문서를 여는 곳이 늘면 이 검사가 그 경로를 요구한다.
    """

    readers = sorted(
        path.name
        for path in (_ROOT / "tests" / "integration").rglob("*.py")
        if '/ "docs" /' in path.read_text(encoding="utf-8")
    )
    assert readers == ["test_evidence_restore.py"]
    assert scope.integration_needed(["docs/backup-restore.md"]) is True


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
