#!/usr/bin/env python3
"""PR이 journal·CHANGELOG 정본 대신 조각을 쓰는지 본다(`docs/tasks-rule.md` §9.1·§9.5).

`base...HEAD`(merge-base부터 PR까지) diff에서 다음을 거절한다.

1. main에 이미 있는 조각을 고친 것(`M`) — 접기 PR이 그 파일을 지우면 modify/delete 충돌이 나고,
   고친 내용은 옛 머지 시각 자리에 접힌다. 같은 브랜치의 후속 PR도 새 이름 조각을 더한다.
2. `docs/journal.md`에 줄을 더한 것 — 접기 PR(조각을 지우는 PR)과 §8 archive 분리 PR
   (`docs/archive/journal-*.md`를 더하거나 고치는 PR)만 예외.
3. `CHANGELOG.md`에 줄을 더한 것 — 접기 PR만 예외.

    python scripts/check_fragment_policy.py origin/main
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterable

FRAGMENT_DIRS = ("docs/journal.d/", "changelog.d/")
JOURNAL = "docs/journal.md"
CHANGELOG = "CHANGELOG.md"
ARCHIVE_PREFIX = "docs/archive/journal-"


def is_fragment(path: str) -> bool:
    for directory in FRAGMENT_DIRS:
        name = path.removeprefix(directory)
        if name != path and "/" not in name and name.endswith(".md") and name != "README.md":
            return True
    return False


def violations(changes: Iterable[tuple[str, str]], added: dict[str, int]) -> list[str]:
    """`changes` = (`git diff --name-status --no-renames`의 상태 글자, 경로)."""
    changes = list(changes)
    fold = any(status == "D" and is_fragment(path) for status, path in changes)
    archive_split = any(
        status in {"A", "M"} and path.startswith(ARCHIVE_PREFIX) for status, path in changes
    )
    problems = [
        f"{path}: main에 이미 있는 조각을 고쳤다 — 새 이름의 조각을 더하라(§9.1)"
        for status, path in changes
        if status == "M" and is_fragment(path)
    ]
    if added.get(JOURNAL, 0) > 0 and not (fold or archive_split):
        problems.append(
            f"{JOURNAL}에 줄을 더했다 — PR은 docs/journal.d/<브랜치>.md 조각에 쓴다(§9.1·§9.5)"
        )
    if added.get(CHANGELOG, 0) > 0 and not fold:
        problems.append(
            f"{CHANGELOG}에 줄을 더했다 — PR은 changelog.d/<브랜치>.md 조각에 쓴다(§9.1·§9.5)"
        )
    return problems


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def main(argv: list[str]) -> int:
    base = argv[1] if len(argv) > 1 and argv[1] else "origin/main"
    span = f"{base}...HEAD"
    changes: list[tuple[str, str]] = []
    for line in _git("diff", "--name-status", "--no-renames", span).splitlines():
        status, _, path = line.partition("\t")
        if path:
            changes.append((status[:1], path))
    added: dict[str, int] = {}
    numstat = _git("diff", "--numstat", "--no-renames", span, "--", JOURNAL, CHANGELOG)
    for line in numstat.splitlines():
        count, _, rest = line.partition("\t")
        _, _, path = rest.partition("\t")
        if count.isdigit():
            added[path] = int(count)
    problems = violations(changes, added)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
