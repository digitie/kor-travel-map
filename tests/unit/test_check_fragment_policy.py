"""PR diff의 조각 규칙 게이트(`scripts/check_fragment_policy.py`, `docs/tasks-rule.md` §9)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    path = ROOT / "scripts" / "check_fragment_policy.py"
    spec = importlib.util.spec_from_file_location("check_fragment_policy", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


policy = _load()
Stat = policy.LineStat
JOURNAL = "docs/journal.md"
CHANGELOG = "CHANGELOG.md"


def test_ordinary_pr_adding_fragments_passes() -> None:
    changes = [
        ("A", "docs/journal.d/feat-x.md"),
        ("A", "changelog.d/feat-x.md"),
        ("M", "src/kortravelmap/dto.py"),
        ("M", "docs/journal.d/README.md"),
    ]
    assert policy.violations(changes, {}) == []


def test_modifying_a_fragment_already_on_main_is_rejected() -> None:
    problems = policy.violations([("M", "docs/journal.d/feat-x.md")], {})
    assert len(problems) == 1
    assert "새 이름" in problems[0]
    assert policy.violations([("M", "changelog.d/feat-x.md")], {})


def test_new_canonical_entries_are_rejected_but_body_fixes_pass() -> None:
    journal = policy.violations([("M", JOURNAL)], {JOURNAL: Stat(3, 0, 1)})
    changelog = policy.violations([("M", CHANGELOG)], {CHANGELOG: Stat(1, 0, 1)})
    assert journal
    assert "journal.d" in journal[0]
    assert changelog
    assert "changelog.d" in changelog[0]
    # 옛 항목 본문 정정(제목 추가 없음)과 줄 삭제만은 막지 않는다.
    assert policy.violations([("M", JOURNAL)], {JOURNAL: Stat(2, 2, 0)}) == []
    assert policy.violations([("M", CHANGELOG)], {CHANGELOG: Stat(0, 5, 0)}) == []


def test_fold_pr_may_add_entries_to_both_canonicals() -> None:
    changes = [
        ("D", "docs/journal.d/feat-x.md"),
        ("D", "changelog.d/feat-x.md"),
        ("M", JOURNAL),
        ("M", CHANGELOG),
        ("M", "docs/resume.md"),
    ]
    stats = {JOURNAL: Stat(9, 0, 2), CHANGELOG: Stat(4, 0, 1)}
    assert policy.violations(changes, stats) == []


def test_fold_exemption_needs_a_pure_fold_diff() -> None:
    # 조각을 지우면서 다른 파일도 바꾸면 접기 PR이 아니다 — 삭제도, 정본 제목 추가도 위반.
    changes = [
        ("D", "docs/journal.d/feat-x.md"),
        ("M", JOURNAL),
        ("M", "src/kortravelmap/dto.py"),
    ]
    problems = policy.violations(changes, {JOURNAL: Stat(9, 0, 1)})
    assert any("접기 PR이 아닌데 조각을 지웠다" in problem for problem in problems)
    assert any(problem.startswith(JOURNAL) for problem in problems)


def test_non_fold_pr_deleting_a_fragment_is_rejected() -> None:
    problems = policy.violations(
        [("D", "docs/journal.d/feat-x.md"), ("A", "docs/journal.d/mine.md"), ("M", "x.py")],
        {},
    )
    assert len(problems) == 1
    assert "조각을 지웠다" in problems[0]


def test_archive_split_needs_a_new_archive_and_a_net_journal_shrink() -> None:
    split = [("A", "docs/archive/journal-2026-12a.md"), ("M", JOURNAL)]
    assert policy.violations(split, {JOURNAL: Stat(3, 400, 1)}) == []
    # 기존 shard를 고치기만 하거나(M), journal이 순증가하면 분리가 아니다.
    edited_shard = [("M", "docs/archive/journal-2026-12a.md"), ("M", JOURNAL)]
    assert policy.violations(edited_shard, {JOURNAL: Stat(3, 400, 1)})
    assert policy.violations(split, {JOURNAL: Stat(50, 10, 1)})
    # 분리 예외는 CHANGELOG에 미치지 않는다.
    assert policy.violations(
        [*split, ("M", CHANGELOG)], {JOURNAL: Stat(3, 400, 1), CHANGELOG: Stat(1, 0, 1)}
    )


def test_readme_and_nested_paths_are_not_fragments() -> None:
    assert not policy.is_fragment("docs/journal.d/README.md")
    assert not policy.is_fragment("docs/journal.d/sub/x.md")
    assert not policy.is_fragment("docs/journal.d/x.txt")
    assert policy.is_fragment("changelog.d/x.md")
    # README 삭제는 접기로 치지 않는다.
    assert policy.violations(
        [("D", "docs/journal.d/README.md"), ("M", JOURNAL)], {JOURNAL: Stat(1, 0, 1)}
    )


def test_name_status_z_parsing_keeps_unusual_paths_verbatim() -> None:
    output = "M\0docs/journal.md\0A\0docs/journal.d/한글 이름.md\0D\0changelog.d/x.md\0"
    assert policy.parse_name_status_z(output) == [
        ("M", "docs/journal.md"),
        ("A", "docs/journal.d/한글 이름.md"),
        ("D", "changelog.d/x.md"),
    ]
    assert policy.parse_name_status_z("") == []
