#!/usr/bin/env python3
"""PR이 journal·CHANGELOG 정본 대신 조각을 쓰는지 본다(`docs/tasks-rule.md` §9.1·§9.5).

`base...HEAD`(merge-base부터 PR까지) diff에서 다음을 거절한다.

1. main에 이미 있는 조각을 고친 것(`M`) — 접기 PR이 그 파일을 지우면 modify/delete 충돌이 나고,
   고친 내용은 옛 머지 시각 자리에 접힌다. 같은 브랜치의 후속 PR도 새 이름 조각을 더한다.
2. 접기 PR이 아닌데 조각을 지운 것(`D`) — 남의 조각을 접지 않고 잃는다.
3. `docs/journal.md`·`CHANGELOG.md`에 **항목 제목 줄(`## `)을 더한 것** — 새 항목은 조각으로 쓴다.
   옛 항목 본문의 오탈자 정정처럼 제목을 더하지 않는 편집은 막지 않는다.

예외:

- **접기 PR** = 조각을 하나 이상 지우고, diff의 모든 경로가 `docs/journal.md`·`CHANGELOG.md`·
  `docs/resume.md`·지운 조각뿐인 PR — 두 정본 모두 제목 추가 허용.
- **§8 archive 분리 PR** = `docs/archive/journal-*.md`를 새로 더하고(`A`) `docs/journal.md`가
  순감소하는 PR — journal만 제목 추가 허용(경계 재조정으로 표 제목 등이 움직일 수 있다).

    python scripts/check_fragment_policy.py origin/main
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

FRAGMENT_DIRS = ("docs/journal.d/", "changelog.d/")
JOURNAL = "docs/journal.md"
CHANGELOG = "CHANGELOG.md"
RESUME = "docs/resume.md"
ARCHIVE_PREFIX = "docs/archive/journal-"
CANONICALS = (JOURNAL, CHANGELOG)
_ADDED_HEADING = re.compile(r"^\+## ")


@dataclass(frozen=True)
class LineStat:
    added: int = 0
    deleted: int = 0
    added_headings: int = 0


def is_fragment(path: str) -> bool:
    for directory in FRAGMENT_DIRS:
        name = path.removeprefix(directory)
        if name != path and "/" not in name and name.endswith(".md") and name != "README.md":
            return True
    return False


def is_fold(changes: list[tuple[str, str]]) -> bool:
    deleted = [path for status, path in changes if status == "D" and is_fragment(path)]
    allowed = {JOURNAL, CHANGELOG, RESUME}
    return bool(deleted) and all(
        path in allowed or (status == "D" and is_fragment(path)) for status, path in changes
    )


def violations(changes: Iterable[tuple[str, str]], stats: Mapping[str, LineStat]) -> list[str]:
    """`changes` = (`git diff --name-status --no-renames`의 상태 글자, 경로)."""
    changes = list(changes)
    fold = is_fold(changes)
    journal = stats.get(JOURNAL, LineStat())
    archive_split = journal.deleted > journal.added and any(
        status == "A" and path.startswith(ARCHIVE_PREFIX) for status, path in changes
    )
    problems = [
        f"{path}: main에 이미 있는 조각을 고쳤다 — 새 이름의 조각을 더하라(§9.1)"
        for status, path in changes
        if status == "M" and is_fragment(path)
    ]
    if not fold:
        problems += [
            f"{path}: 접기 PR이 아닌데 조각을 지웠다 — "
            "접기는 정본·resume·조각 삭제만 담는 docs PR(§9.2)"
            for status, path in changes
            if status == "D" and is_fragment(path)
        ]
    exempt = {JOURNAL: fold or archive_split, CHANGELOG: fold}
    fragment_dir = {JOURNAL: "docs/journal.d", CHANGELOG: "changelog.d"}
    for path in CANONICALS:
        if stats.get(path, LineStat()).added_headings > 0 and not exempt[path]:
            problems.append(
                f"{path}에 항목 제목(## )을 더했다 — "
                f"PR은 {fragment_dir[path]}/<브랜치>.md 조각에 쓴다(§9.1·§9.5)"
            )
    return problems


def _git(*args: str) -> str:
    # quotepath=off: 비ASCII 경로가 "\355..."로 인용돼 접두 비교가 빗나가지 않게.
    return subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def parse_name_status_z(output: str) -> list[tuple[str, str]]:
    """`--name-status -z --no-renames` 출력: 상태\\0경로\\0 반복."""
    fields = output.split("\0")
    return [
        (fields[index][:1], fields[index + 1])
        for index in range(0, len(fields) - 1, 2)
        if fields[index]
    ]


def main(argv: list[str]) -> int:
    base = argv[1] if len(argv) > 1 and argv[1] else "origin/main"
    span = f"{base}...HEAD"
    changes = parse_name_status_z(_git("diff", "--name-status", "-z", "--no-renames", span))
    stats: dict[str, LineStat] = {}
    for path in CANONICALS:
        numstat = _git("diff", "--numstat", "--no-renames", span, "--", path).split("\t")
        if len(numstat) < 2 or not numstat[0].isdigit():
            continue
        patch = _git("diff", "--no-renames", "-U0", span, "--", path)
        headings = sum(1 for line in patch.splitlines() if _ADDED_HEADING.match(line))
        stats[path] = LineStat(int(numstat[0]), int(numstat[1]), headings)
    problems = violations(changes, stats)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
