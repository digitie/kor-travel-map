"""task 원장 규약 게이트 — 해제 조건이 다시 사라지지 않게 한다.

2026-08-27 커밋 ``6d671ef1``(``docs: flatten active task order``)이 ``docs/tasks.md``를
991줄 → 30줄로 줄이면서, 완료 항목을 ``tasks-done.md``로 옮긴 것이 아니라 **아직 열려
있는 항목의 acceptance criteria를 지웠다.** 같은 커밋은 ``tasks-done.md``를 건드리지
않았으므로 그 기준은 어디로도 이관되지 않았다.

다음 날 ``b3bbd3a3``이 ``T-VN-FINAL-REBUILD``를 ``[ ]`` → ``[x]``로 바꿨다. 그 task의
해제 조건 B1~B4는 삭제 직전 **전부 미체크**였다. 조건이 충족된 것이 아니라 조건 자체가
문서에서 사라진 뒤 완료 처리된 것이고, 그 잘못된 완료가 ``T-VN-41F1D-D1``/``-E``/``-D2``
→ ``T-VN-41C`` 네 하위 task에 "배리어가 열렸다"는 형식적 근거를 만들어 줬다.

본 게이트는 그 경로를 막는다.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TASKS = REPO_ROOT / "docs" / "tasks.md"
TASKS_DONE = REPO_ROOT / "docs" / "tasks-done.md"
ACCEPTANCE = REPO_ROOT / "docs" / "tasks-acceptance.md"

# 마커 규약(`[ ]`·`[~]`만, 활성 원장의 `[x]` 금지)·malformed 체크박스·조용한 삭제는
# common `tools/task_ledger.py`(`lint`·`deletions`)가 `common-repo-tooling.yml`의
# task-ledger job에서 본다(설정 `docs/task-ledger.toml`, common
# `docs/runbooks/repo-tooling.md` §5). 이 파일은 그 도구에 없는 **Map 고유 규약**(열린 task의
# 해제 조건 기록·entry 길이·원장 fence 짝)만 남긴다. CI unit job에는 common checkout이
# 없으므로 아래 읽기는 이 파일 안에 둔다 — 규약 판정(malformed 거절 등)은 하지 않고 내용 줄과
# ID만 읽는다.

_CHECKBOX = re.compile(r"^\s*(?:-|(?P<number>\d{1,3})\.)\s+\[(?P<state>[ x~/])\]\s+(?P<text>.*)$")
_TASK_ID = re.compile(r"[*`]*\b(T-[A-Z0-9][A-Z0-9-]*)\b")
_SECTION_HEADING = re.compile(r"^## (?P<title>.+?)\s*$")
_FENCE = re.compile(r"^(```|~~~)")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def _content_lines(text: str) -> Iterator[tuple[str, str | None]]:
    """(내용 줄, 그 줄이 속한 `## ` 절의 task ID) — fence·HTML 주석 안은 내용이 아니다."""

    without_comments = _HTML_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    in_fence, marker = False, ""
    section: str | None = None
    for line in without_comments.splitlines():
        fence = _FENCE.match(line.strip())
        if fence:
            if not in_fence:
                in_fence, marker = True, fence.group(1)
            elif line.strip().startswith(marker):
                in_fence = False
            continue
        if in_fence:
            continue
        heading = _SECTION_HEADING.match(line)
        if heading:
            found = _TASK_ID.search(heading.group("title"))
            section = found.group(1) if found else None
        # 절 제목 줄 자신도 그 절에 귀속한다 — 체크박스가 없는 절도 이름은 보인다.
        yield line, section


def _items() -> list[tuple[str, str]]:
    """활성 원장의 (marker, task) 목록 — 체크박스 줄에 직접 적힌 task ID만."""

    items: list[tuple[str, str]] = []
    for line, _ in _content_lines(TASKS.read_text(encoding="utf-8")):
        match = _CHECKBOX.match(line)
        if match is None:
            continue
        task = _TASK_ID.search(match.group("text"))
        if task is not None:
            items.append((match.group("state"), task.group(1)))
    return items


def test_active_backlog_is_readable() -> None:
    """읽기가 비면 아래 검사는 아무것도 증명하지 못한다."""
    assert _items(), "docs/tasks.md에서 backlog 항목을 하나도 읽지 못했다"


def test_every_open_task_has_recorded_acceptance_criteria() -> None:
    """열린 모든 task의 해제 조건이 ``tasks-acceptance.md``에 있어야 한다.

    이것이 본 게이트의 본체다. 평면화가 다시 일어나도 판정 근거는 남는다 — 그리고
    새 task를 열면서 해제 조건을 적지 않는 것도 여기서 막힌다. 조건 없는 task는
    "완료"를 누가 어떻게 판정하는지 아무도 모른다.
    """
    assert ACCEPTANCE.exists(), (
        "docs/tasks-acceptance.md가 없다 — 열린 task의 해제 조건 정본이다"
    )
    criteria = ACCEPTANCE.read_text(encoding="utf-8")
    open_tasks = sorted({task for marker, task in _items()})

    # 세부 task는 상위 task 섹션이 조건을 소유할 수 있다(T-VN-H49-PINVI → T-VN-H49).
    # 다만 그것을 **이름 접두사로 추론하지 않는다.** 종전 판정은 부모 ID가 파일 어딘가에
    # 있기만 하면 자식을 덮인 것으로 봤는데, `T-VN-M05-ACTIVATION`은 그렇게 통과하면서도
    # 파일 전체에 `ACTIVATION`이 **0번** 나온다 — 부모 `T-VN-M05` 섹션은 provider dedup
    # 이야기이고 activation과 아무 관계가 없다. 게이트가 초록인 채로 아무것도 보지 않았다.
    #
    # 덮임은 **선언**이어야 한다. 부모가 자식을 덮으려면 자식 ID를 자기 섹션에 적어야
    # 하고, 그래야 읽는 사람도 판정 근거를 찾아갈 수 있다.
    sections: dict[str, str] = {}
    current: str | None = None
    for line in criteria.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = ""
        elif current is not None:
            sections[current] += line + "\n"

    def exact_token(task: str, text: str) -> bool:
        # `T-VN-M05`가 `T-VN-M05-ACTIVATION`의 substring으로 매칭되지 않게
        # ID 문자 클래스([A-Z0-9-]) 경계를 직접 건다(R2-S2 — substring covered()).
        return re.search(rf"(?<![A-Z0-9-]){re.escape(task)}(?![A-Z0-9-])", text) is not None

    def covered(task: str) -> bool:
        if any(exact_token(task, heading) for heading in sections):
            return True
        parent = task.rsplit("-", 1)[0]
        if parent == task:
            return False
        for heading, body in sections.items():
            if not exact_token(parent, heading):
                continue
            # 덮임 선언은 list 항목이어야 한다 — 산문 속 우연 언급이나 "다루지
            # 않는다" 부정문이 덮임으로 읽히지 않게 한다. 항목은 `- `로 시작하는
            # 줄 + 그 들여쓰기 연속 줄(markdown continuation)로 구성된다.
            item_lines: list[str] = []
            in_item = False
            for line in body.splitlines():
                stripped = line.strip().lstrip(">").strip()
                if stripped.startswith("- "):
                    in_item = True
                    item_lines.append(stripped)
                elif in_item and line[:1].isspace() and stripped:
                    item_lines.append(stripped)
                elif not stripped:
                    continue
                else:
                    in_item = False
            if any(exact_token(task, line) for line in item_lines):
                return True
        return False

    missing = [task for task in open_tasks if not covered(task)]
    assert not missing, (
        "해제 조건이 기록되지 않은 열린 task다 — docs/tasks-acceptance.md에 "
        f"판정 근거를 적을 것(무엇이 참이면 닫히는가): {missing}"
    )


def test_done_ledger_is_not_empty() -> None:
    """완료 원장이 실제로 존재하고 엔트리를 담고 있어야 한다.

    위 두 검사는 "완료를 원장으로 옮겨라"라고만 말한다. 원장 자체가 비거나 사라지면
    그 지시가 무의미해지므로 최소한의 존재 확인을 둔다.
    """
    assert TASKS_DONE.exists(), "docs/tasks-done.md가 없다"
    assert "- [x]" in TASKS_DONE.read_text(encoding="utf-8"), (
        "docs/tasks-done.md에 완료 엔트리가 하나도 없다"
    )


#: `docs/tasks-rule.md` §5가 정한 entry 본문 상한(문자).
#:
#: 규약은 "1~3문장"이라고 적지만 문장 세기는 한국어에서 신뢰할 수 없다(인용·목록·
#: 코드 백틱이 종결부호를 흉내낸다). 길이는 셀 수 있고, 3문장이 이 상한을 넘는 일은
#: 실제로 없다 — 넘는 것은 acceptance 본문을 옮겨 온 경우다.
_MAX_ENTRY_BODY = 300

#: 제목 줄(`- [ ] T-ID — **제목**`) 상한.
_MAX_ENTRY_TITLE = 110


def _entries() -> list[tuple[str, str, str]]:
    """(task_id, 제목 줄, 본문) — 본문은 다음 체크박스 전까지의 들여쓴 단락."""
    lines = TASKS.read_text(encoding="utf-8").splitlines()
    out: list[tuple[str, str, str]] = []
    current: tuple[str, str] | None = None
    body: list[str] = []
    for line in lines:
        match = re.match(r"^- \[([ x~/])\] ([A-Z0-9-]+) — (.*)$", line)
        if match:
            if current is not None:
                out.append((current[0], current[1], "\n".join(body).strip()))
            current = (match.group(2), match.group(3))
            body = []
        elif current is not None:
            body.append(line)
    if current is not None:
        out.append((current[0], current[1], "\n".join(body).strip()))
    return out


def test_active_entries_do_not_duplicate_acceptance_bodies() -> None:
    """``tasks.md`` entry는 짧게 유지한다 — 해제 조건 본문의 자리는 여기가 아니다.

    2026-09-07 정리 직전 6개 항목이 최대 703자까지 부풀어 있었고, 그 중복본 안에서
    ``T-VN-M05-ACTIVATION``이 **두 pinset 전의 식별자**를 현재형으로 적고 있었다.
    한 사실이 두 곳에 적히면 한 곳만 갱신되고, 갱신되지 않은 쪽을 읽은 사람이
    틀린 작업을 한다(`T-VN-PAIR-V2` 착수 때 실제로 그렇게 됐다).

    길이 상한은 그 재발을 **탐지 가능한 형태로** 고정한다.
    """
    entries = _entries()
    assert entries, "docs/tasks.md에서 entry를 하나도 읽지 못했다"

    too_long_title = [
        f"{task}: 제목 {len(title)}자"
        for task, title, _ in entries
        if len(title) > _MAX_ENTRY_TITLE
    ]
    assert not too_long_title, (
        "tasks-rule.md §5: 제목 줄이 상한을 넘는다 — "
        f"{_MAX_ENTRY_TITLE}자 이하로 줄이고 상세는 tasks-acceptance.md로 옮겨라: {too_long_title}"
    )

    too_long_body = [
        f"{task}: 본문 {len(body)}자" for task, _, body in entries if len(body) > _MAX_ENTRY_BODY
    ]
    assert not too_long_body, (
        "tasks-rule.md §5: entry 본문이 상한을 넘는다 — "
        f"{_MAX_ENTRY_BODY}자 이하로 줄이고 해제 조건은 tasks-acceptance.md가 소유한다: "
        f"{too_long_body}"
    )


# ── 해제 조건 원장이 읽히는 상태로 남아 있는가 ──
# (종전 test_deletion_gate_sees_live_clauses.py 2층)
#
# 삭제 게이트(common `task_ledger.py deletions`)는 fence 밖 내용만 감시한다. fence가 깨지면
# 뒤따르는 절이 통째로 감시 밖이 된다 — `3b11c9757`이 인용 블록 안쪽에 내용을 끼워 넣어
# 그렇게 됐다.


def test_the_real_ledger_has_balanced_fences() -> None:
    """원장의 fence가 짝이 맞고, 여는 쪽만 언어 태그를 단다."""
    lines = ACCEPTANCE.read_text(encoding="utf-8").splitlines()
    depth, marker, opened = 0, "", []
    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        match = _FENCE.match(stripped)
        if not match:
            continue
        if depth == 0:
            depth, marker = 1, match.group(1)
            opened.append((number, stripped))
        elif stripped.startswith(marker):
            depth = 0
            assert stripped == marker, (
                f"L{number}: 닫는 fence가 언어 태그를 달고 있다 ({stripped!r}) — "
                f"짝이 어긋나 여는 자리로 읽혔다는 신호다. 열린 자리: L{opened[-1][0]}"
            )
    assert depth == 0, f"닫히지 않은 fence가 있다 — 마지막으로 연 자리: L{opened[-1][0]}"


@pytest.mark.parametrize(
    "task",
    ["T-VN-LEDGER-ARCHIVE", "T-VN-QUEUE-QUOTA", "T-VN-KREX-TPS-FANOUT"],
)
def test_the_sections_that_were_invisible_are_now_parsed(task: str) -> None:
    """2026-09-16 이전에 fence 안에 갇혀 있던 절의 번호 조문이 감시 대상에서 실제로 읽힌다.

    원장만 보지 않고 감시 대상 전체(`docs/archive/tasks-acceptance-*.md` 포함)를 본다 — 닫힌 절을
    규약 §8대로 아카이브로 옮기는 것은 사라진 것이 아니라 옮겨진 것이고, 삭제 게이트도 아카이브를
    읽는다(`docs/task-ledger.toml` `watched`·`archive_dir`).
    """
    watched = [ACCEPTANCE, *sorted(ACCEPTANCE.parent.glob("archive/tasks-acceptance-*.md"))]
    seen_section: list[str] = []
    clauses = 0
    for path in watched:
        content = list(_content_lines(path.read_text(encoding="utf-8")))
        if any(section == task for _, section in content):
            seen_section.append(path.name)
        clauses += sum(
            1
            for line, section in content
            if section == task
            and (match := _CHECKBOX.match(line)) is not None
            and match.group("number") is not None
        )
    assert seen_section, (
        f"`## {task}` 절이 감시 대상 어디에서도 보이지 않는다 (찾아본 곳 {len(watched)}개)"
    )
    assert clauses, (
        f"{task}의 절은 {seen_section}에서 보이는데 번호 해제 조문이 하나도 읽히지 않았다 — "
        "제목만 남고 조문이 어디에서도 안 보이면 게이트가 지킬 것이 없다"
    )
