## 2026-12-05 — 조각 규칙 게이트 정밀화(#1633 후속, 브랜치 `claude/journal-fragments-followup`)

- #1633 리뷰 비차단 지적 반영. lint job에 `scripts/assemble_fragments.py --check`(조각 형식) 스텝, `verify-all-gates.sh`
  미러. `check_fragment_policy.py`는 `git -c core.quotepath=off`·`--name-status -z`로 경로를 그대로 읽는다.
- 접기 PR 예외는 diff의 모든 경로가 두 정본·`docs/resume.md`·지운 조각뿐일 때만 — 접기 PR이 아닌 PR의 조각 삭제는
  위반. §8 분리 예외는 `docs/archive/journal-*.md` 신규(`A`) + `docs/journal.md` 순감소일 때만.
- 정본 거절 기준을 "줄 추가"에서 "항목 제목(`## `) 줄 추가"로 좁혔다 — 옛 항목 본문 정정은 아무 PR에서나 되고, 새 항목·
  제목 변경은 조각이나 접기 PR로(`docs/tasks-rule.md` §9.5).
- `assemble()`은 머리 BOM을 떼고 `# ` 제목을 판정한다.
- 다음: CI green → 리뷰 → 머지.
