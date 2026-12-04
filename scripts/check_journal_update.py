#!/usr/bin/env python3
"""Require a journal fragment (docs/journal.d/*.md) when staged source or test files change.

PR은 `docs/journal.md`를 직접 고치지 않는다 — 조각을 더하고 접기 PR이 정본에 접는다
(`docs/tasks-rule.md` §9). 그래서 정본·archive shard 편집은 기록으로 인정하지 않는다.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable

FRAGMENT_DIR = "docs/journal.d/"
NOT_A_FRAGMENT = "docs/journal.d/README.md"


def normalize_path(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")


def is_source_or_test_path(path: str) -> bool:
    normalized = normalize_path(path)
    return (
        normalized.startswith(("src/", "tests/"))
        or "/src/" in normalized
        or "/tests/" in normalized
    )


def is_fragment_path(path: str) -> bool:
    normalized = normalize_path(path)
    return (
        normalized.startswith(FRAGMENT_DIR)
        and normalized != NOT_A_FRAGMENT
        and normalized.endswith(".md")
        and "/" not in normalized.removeprefix(FRAGMENT_DIR)
    )


def _added_line_count(path: str) -> int:
    result = subprocess.run(
        ["git", "diff", "--cached", "--numstat", "--", path],
        check=True,
        capture_output=True,
        text=True,
    )
    total = 0
    for line in result.stdout.splitlines():
        added = line.split("	", 1)[0]
        if added.isdigit():
            total += int(added)
    return total


def requires_journal_update(
    paths: list[str],
    *,
    added_lines: Callable[[str], int] = _added_line_count,
) -> bool:
    normalized_paths = {normalize_path(path) for path in paths}
    # 이름만 스테이징돼 있고 추가 줄이 0이면(삭제/공백 정리) 기록이 아니다(R2-S10).
    if any(
        is_fragment_path(path) and added_lines(path) > 0 for path in normalized_paths
    ):
        return False
    return any(is_source_or_test_path(path) for path in normalized_paths)


def staged_paths() -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        check=True,
        capture_output=True,
        text=True,
    )
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def main() -> int:
    if os.environ.get("BYPASS") == "1":
        return 0

    paths = staged_paths()
    if not requires_journal_update(paths):
        return 0

    watched = [path for path in paths if is_source_or_test_path(path)]
    print(
        "journal fragment (docs/journal.d/<branch>.md) required for staged source/test changes.",
        file=sys.stderr,
    )
    print(
        "Add a fragment (docs/tasks-rule.md §9), "
        "or use BYPASS=1 for a one-time intentional bypass.", file=sys.stderr
    )
    for path in watched[:20]:
        print(f"  - {path}", file=sys.stderr)
    if len(watched) > 20:
        print(f"  ... and {len(watched) - 20} more", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
