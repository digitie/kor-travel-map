## 2026-12-05 — journal·CHANGELOG 조각 방식: PR마다 나던 docs 충돌 제거(브랜치 `claude/journal-fragments`, PR #1633)

- 원인: 모든 PR이 `journal.md`·`resume.md`·`CHANGELOG.md` 맨 위 같은 줄에 항목을 끼워 넣어, 하나가 머지되면 열린
  PR 전부가 CONFLICTING이 되고 해소 push가 CI(~40분)를 다시 돌렸다.
- 결정(`docs/tasks-rule.md` §9): PR은 `docs/journal.d/<브랜치>.md`·`changelog.d/<브랜치>.md` 조각만 더한다. 접기는
  `scripts/assemble_fragments.py --apply`를 docs 전용 PR에서 돌린다(main 직접 push·봇 커밋 없음, ADR-021/038). 순서는
  `git log --first-parent`의 조각 추가 커밋 committer 시각(머지 시각), 최신이 위. 접은 journal이 225,280 bytes를 넘으면
  아무것도 쓰지 않고 거절(§8 분리 먼저). `resume.md`는 PR마다 고치지 않는다 — 후속 단계는 조각의 `- 다음:` 줄,
  열린 작업은 `tasks.md`.
- pre-commit journal hook은 줄이 추가된 조각만 기록으로 인정(정본·archive shard 직접 편집 불인정). 조각 형식은
  `tests/lint/test_doc_fragments_are_valid.py`, 접기는 `tests/unit/test_assemble_fragments.py`(임시 git 저장소의
  `--no-ff`·squash 머지 순서, 미커밋·동률, 형식 거절, 상한 거절 시 무변경).
- 지시 문서 갱신: AGENTS.md·CLAUDE.md·SKILL.md·agent-guide·agent-workflow·dev-environment·README. 역사 이관 없음.
- 리뷰 1차(REQUEST_CHANGES) 반영: (B1) 머리 `# ` 제목(`# CHANGELOG`) 아래 첫 항목 자리에 접는다. (N1) shallow clone·
  접기 브랜치의 동기화 merge면 `--apply` 거절, 접기는 갓 받은 origin/main에서 새 브랜치로. (N2·N4) lint
  `scripts/check_fragment_policy.py`(PR만): main에 있는 조각 수정·정본 직접 추가 거절(접기·§8 분리 예외), 후속 PR은
  `-<PR번호>` 접미. (N3) 상대 링크는 접힐 정본 기준. (N5) 접기는 Claude 몫, 열린 접기 PR 확인. (N6) resume 정본 문구에
  "마지막 접기 기준" 단서. (N7) debug-ui-admin-workflows 옛 지시. (N8) 임시 파일 뒤 `os.replace`.
- 별건: opentelemetry-api 1.46.0이 fastapi telemetry를 깨 모든 PR pytest red — #1636(`opentelemetry-api<1.46`).
- 다음: 리뷰 2인 → 머지 → 첫 접기 PR은 조각이 쌓이면(이 조각 포함).
