#!/usr/bin/env python3
"""journal·CHANGELOG 조각을 정본 문서 상단에 머지 순서로 접는다(`docs/tasks-rule.md` §9).

PR은 `docs/journal.md`·`CHANGELOG.md`를 직접 고치지 않고 `docs/journal.d/`·`changelog.d/`에
자기 조각 하나를 더한다 — 그러면 열린 PR끼리 같은 줄(파일 머리)을 다투지 않는다. 이 스크립트는
main에서 갈라진 docs 전용 PR 안에서 돌린다(main 직접 push 금지, ADR-021/038).

순서는 **main에 들어온 시각**이다: `git log --first-parent`에서 조각을 더한 커밋(머지 커밋 또는
squash 커밋)의 committer 시각. 파일 이름·브랜치 커밋 시각은 순서에 쓰지 않는다. 같은 시각이면
이름 순, 아직 커밋되지 않은 조각은 가장 새것으로 본다.

    python scripts/assemble_fragments.py                 # 무엇이 어디로 접힐지 요약(쓰지 않음)
    python scripts/assemble_fragments.py --check         # 조각 형식만 검사(실패 시 1)
    python scripts/assemble_fragments.py --print journal # 접힐 블록을 stdout으로(읽기용)
    python scripts/assemble_fragments.py --apply         # 정본에 접고 조각을 지운다

접기는 갓 받은 origin/main에서 새로 딴 브랜치에서만 한다 — shallow clone이나 동기화 merge가 있으면
`--apply`는 거절한다(`--base`로 기준을 바꿀 수 있다).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: `docs/tasks-rule.md` §8 — docs Markdown 한 파일의 상한(`tests/unit/test_docs_archive_links.py`).
DOCS_MAX_BYTES = 220 * 1024

FRAGMENT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.md$")
_ENTRY_HEADING = re.compile(r"^## \S")
_H1 = re.compile(r"^# ")
_CONFLICT_MARKER = re.compile(r"^(?:<{7}|\|{7}|={7}|>{7})(?: |$)")
_NOT_A_FRAGMENT = "README.md"


@dataclass(frozen=True)
class Target:
    name: str
    fragment_dir: str
    document: str
    size_limited: bool


TARGETS: dict[str, Target] = {
    "journal": Target("journal", "docs/journal.d", "docs/journal.md", size_limited=True),
    # CHANGELOG.md는 docs/ 밖이라 §8 상한이 걸리지 않는다(이미 그 상한보다 크다).
    "changelog": Target("changelog", "changelog.d", "CHANGELOG.md", size_limited=False),
}


@dataclass(frozen=True)
class Fragment:
    path: Path
    merged_at: int | None  # None = 아직 커밋되지 않음

    @property
    def name(self) -> str:
        return self.path.name


class FragmentError(ValueError):
    pass


def fragment_paths(root: Path, target: Target) -> list[Path]:
    directory = root / target.fragment_dir
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and path.name != _NOT_A_FRAGMENT and not path.name.startswith(".")
    )


def validate_fragment(path: Path) -> list[str]:
    """조각 하나의 형식 결함 목록(비면 통과)."""
    problems: list[str] = []
    if not FRAGMENT_NAME.match(path.name):
        problems.append(f"{path.name}: 이름은 [A-Za-z0-9][A-Za-z0-9._-]*.md 여야 한다")
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return [*problems, f"{path.name}: UTF-8이 아니다"]
    if text.startswith("﻿"):
        problems.append(f"{path.name}: BOM 금지")
    if "\r" in text:
        problems.append(f"{path.name}: 줄끝은 LF만")
    lines = text.split("\n")
    first = next((line for line in lines if line.strip()), None)
    if first is None:
        return [*problems, f"{path.name}: 비어 있다"]
    if not _ENTRY_HEADING.match(first):
        problems.append(f"{path.name}: 첫 줄은 '## YYYY-MM-DD — 제목' 항목 제목이어야 한다")
    for number, line in enumerate(lines, start=1):
        if _H1.match(line):
            problems.append(f"{path.name}:{number}: '# ' 제목 금지(정본 문서 제목과 섞인다)")
        if _CONFLICT_MARKER.match(line):
            problems.append(f"{path.name}:{number}: 충돌 마커")
    return problems


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def merge_times(root: Path, directory: str) -> dict[str, int]:
    """조각 경로 → main(HEAD first-parent)에 들어온 committer 시각(가장 최근 추가)."""
    output = _git(
        root,
        "log",
        "--first-parent",
        "--diff-merges=first-parent",
        "--no-renames",  # 이름을 바꿔 들어온 조각도 추가(A)로 센다
        "--diff-filter=A",
        "--name-only",
        "--format=%x00%ct",
        "HEAD",
        "--",
        directory,
    )
    times: dict[str, int] = {}
    current: int | None = None
    for raw in output.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("\x00"):
            current = int(line[1:])
            continue
        # log는 새것부터 — 처음 본 것이 가장 최근 추가.
        if current is not None and line not in times:
            times[line] = current
    return times


def ordering_problems(root: Path, base: str) -> list[str]:
    """머지 시각 순서를 믿을 수 없게 만드는 HEAD 상태(§9.2).

    - shallow clone: 잘린 경계 커밋이 그 아래 모든 추가를 떠안아 시각이 뭉개진다.
    - 접기 브랜치에 base와의 merge 커밋(동기화 merge): 그 사이 main에 들어온 조각들이 모두 그 merge
      커밋 하나의 시각을 받는다. 접기 브랜치는 갓 받은 base에서 새로 따고 merge하지 않는다.
    """
    problems: list[str] = []
    if _git(root, "rev-parse", "--is-shallow-repository").strip() == "true":
        problems.append("shallow clone이다 — `git fetch --unshallow` 뒤 다시 하라")
    try:
        merge_base = _git(root, "merge-base", "HEAD", base).strip()
    except subprocess.CalledProcessError:
        return [*problems, f"기준 {base!r}를 찾지 못했다 — `git fetch origin main` 또는 --base"]
    merges = _git(root, "rev-list", "--first-parent", "--merges", f"{merge_base}..HEAD").split()
    if merges:
        problems.append(
            f"접기 브랜치에 {base} 밖 merge 커밋 {len(merges)}개(예: {merges[0][:12]}) — "
            f"동기화 merge는 머지 시각을 뭉갠다. 갓 받은 {base}에서 브랜치를 새로 따라"
        )
    return problems


def collect(root: Path, target: Target) -> list[Fragment]:
    """새것이 앞에 오도록 정렬된 조각들. 형식 결함이 있으면 FragmentError."""
    paths = fragment_paths(root, target)
    problems = [problem for path in paths for problem in validate_fragment(path)]
    if problems:
        raise FragmentError("\n".join(problems))
    times = merge_times(root, target.fragment_dir) if paths else {}
    fragments = [
        Fragment(path, times.get(path.relative_to(root).as_posix())) for path in paths
    ]
    # 새것 먼저: 미커밋(None) → 큰 시각. 같은 시각은 이름 오름차순.
    return sorted(
        fragments,
        key=lambda fragment: (
            0 if fragment.merged_at is None else 1,
            -(fragment.merged_at or 0),
            fragment.name,
        ),
    )


def render_block(fragments: list[Fragment]) -> str:
    """조각 본문을 그대로 이어 붙인 블록(끝에 빈 줄 하나)."""
    parts = [fragment.path.read_text(encoding="utf-8").strip("\n") for fragment in fragments]
    return "\n\n".join(parts) + "\n\n" if parts else ""


def assemble(document_text: str, block: str) -> str:
    """정본의 첫 항목 자리(머리 `# ` 제목과 그 뒤 빈 줄 다음, 없으면 맨 위)에 블록을 얹는다."""
    if not block:
        return document_text
    head = ""
    # BOM이 있으면 떼고 본다 — 그대로 두면 `# ` 제목을 못 알아봐 블록이 제목 위로 간다.
    # 저장소 Markdown은 BOM 없는 UTF-8이므로 BOM은 다시 붙이지 않는다.
    rest = document_text.removeprefix("﻿").lstrip("\n")
    first_line, newline, remainder = rest.partition("\n")
    if _H1.match(first_line):
        head = first_line + "\n\n"
        rest = remainder.lstrip("\n") if newline else ""
    return head + block + rest


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def apply(root: Path, targets: list[Target]) -> list[str]:
    """모든 대상을 검사·계산한 뒤에만 쓴다 — 하나라도 실패하면 아무것도 바꾸지 않는다."""
    plans: list[tuple[Target, list[Fragment], str]] = []
    errors: list[str] = []
    for target in targets:
        fragments = collect(root, target)
        if not fragments:
            continue
        document = root / target.document
        text = assemble(document.read_text(encoding="utf-8"), render_block(fragments))
        size = len(text.encode("utf-8"))
        if target.size_limited and size > DOCS_MAX_BYTES:
            errors.append(
                f"{target.document}: 접으면 {size:,} bytes > {DOCS_MAX_BYTES:,} — "
                "docs/tasks-rule.md §8대로 먼저 docs/archive/로 분리하라"
            )
        plans.append((target, fragments, text))
    if errors:
        raise FragmentError("\n".join(errors))
    # 임시 파일에 다 쓴 뒤에야 os.replace로 바꾼다 — 중간 실패가 정본 하나만 바뀐 상태를 남기지 않게
    # (최선; 교체 두 번 사이의 중단까지 막지는 못한다).
    staged: list[tuple[Path, Path]] = []
    try:
        for target, _, text in plans:
            document = root / target.document
            temporary = document.with_name(f".{document.name}.assemble.tmp")
            temporary.write_text(text, encoding="utf-8", newline="\n")
            staged.append((temporary, document))
    except OSError:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)
        raise
    for temporary, document in staged:
        os.replace(temporary, document)
    report: list[str] = []
    for target, fragments, _ in plans:
        for fragment in fragments:
            fragment.path.unlink()
        report.append(f"{target.document}: 조각 {len(fragments)}개를 접었다")
    return report


def _describe(root: Path, target: Target, fragments: list[Fragment]) -> list[str]:
    lines = [f"{target.document} ← {len(fragments)}개 (새것부터)"]
    for fragment in fragments:
        when = "미커밋" if fragment.merged_at is None else str(fragment.merged_at)
        lines.append(f"  {when:>10}  {_relative(root, fragment.path)}")
    return lines


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="조각 형식만 검사")
    mode.add_argument("--print", dest="print_target", choices=sorted(TARGETS))
    mode.add_argument("--apply", action="store_true", help="정본에 접고 조각을 지운다")
    parser.add_argument(
        "--base", default="origin/main", help="접기 브랜치를 딴 기준(동기화 merge 검사용)"
    )
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")  # Windows 파이프의 cp949가 한글을 깨지 않게
    targets = list(TARGETS.values())
    try:
        if args.check:
            problems = [
                problem
                for target in targets
                for path in fragment_paths(root, target)
                for problem in validate_fragment(path)
            ]
            if problems:
                raise FragmentError("\n".join(problems))
            return 0
        ordering = ordering_problems(root, args.base)
        if args.apply:
            if ordering:
                raise FragmentError("순서를 믿을 수 없어 접지 않는다:\n" + "\n".join(ordering))
            for line in apply(root, targets) or ["접을 조각이 없다"]:
                print(line)
            return 0
        for problem in ordering:  # 읽기 전용 모드는 경고만
            print(f"경고: {problem}", file=sys.stderr)
        if args.print_target:
            sys.stdout.write(render_block(collect(root, TARGETS[args.print_target])))
            return 0
        for target in targets:
            print("\n".join(_describe(root, target, collect(root, target))))
        return 0
    except FragmentError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
