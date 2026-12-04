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


def test_direct_canonical_edits_are_rejected_outside_fold_and_split() -> None:
    journal = policy.violations([("M", "docs/journal.md")], {"docs/journal.md": 3})
    changelog = policy.violations([("M", "CHANGELOG.md")], {"CHANGELOG.md": 1})
    assert journal
    assert "journal.d" in journal[0]
    assert changelog
    assert "changelog.d" in changelog[0]
    # 줄을 지우기만 하는 것(§8 분리의 live 쪽)은 막지 않는다.
    assert policy.violations([("M", "docs/journal.md")], {"docs/journal.md": 0}) == []


def test_fold_pr_may_edit_both_canonicals() -> None:
    changes = [
        ("D", "docs/journal.d/feat-x.md"),
        ("M", "docs/journal.md"),
        ("M", "CHANGELOG.md"),
    ]
    assert policy.violations(changes, {"docs/journal.md": 9, "CHANGELOG.md": 4}) == []


def test_archive_split_may_edit_journal_but_not_changelog() -> None:
    changes = [("A", "docs/archive/journal-2026-12a.md"), ("M", "docs/journal.md")]
    assert policy.violations(changes, {"docs/journal.md": 5}) == []
    assert policy.violations(
        [*changes, ("M", "CHANGELOG.md")], {"docs/journal.md": 5, "CHANGELOG.md": 1}
    )


def test_readme_and_nested_paths_are_not_fragments() -> None:
    assert not policy.is_fragment("docs/journal.d/README.md")
    assert not policy.is_fragment("docs/journal.d/sub/x.md")
    assert not policy.is_fragment("docs/journal.d/x.txt")
    assert policy.is_fragment("changelog.d/x.md")
    # README 삭제는 접기로 치지 않는다.
    assert policy.violations(
        [("D", "docs/journal.d/README.md"), ("M", "docs/journal.md")], {"docs/journal.md": 1}
    )
