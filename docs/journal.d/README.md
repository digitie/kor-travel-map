# docs/journal.d — journal 조각

PR은 `docs/journal.md`를 직접 고치지 않고 **이 디렉터리에 자기 조각 파일 하나**를 더한다.
조각은 머지 뒤 `python ../kor-travel-common/tools/fragments.py --root . apply`(common 도구, 설정 `docs/fragments.toml`)가 머지 순서(최신이 위)로
`docs/journal.md` 상단에 접고 지운다. 규칙의 정본은 [`docs/tasks-rule.md`](../tasks-rule.md) §9다.

- **파일 이름**: `<브랜치 이름의 / 를 - 로>.md` 또는 `<task-id>.md` (`[A-Za-z0-9][A-Za-z0-9._-]*.md`).
  PR마다 새 이름을 쓴다 — main에 이미 있는 조각은 고치지 않는다(접기 PR이 지우면 modify/delete 충돌, lint가 거절).
  같은 브랜치의 후속 PR은 `-<PR번호>`를 붙인다.
- **링크**: 상대 링크는 접혀 들어갈 `docs/journal.md` 기준으로 쓴다(예: `tasks-rule.md`) — 이 자리에서는 어긋나 보인다.
- **내용**: 지금까지 `journal.md` 상단에 쓰던 항목 그대로. 첫 줄은 `## YYYY-MM-DD — 제목`,
  `# ` 제목 금지, 한 조각에 `## ` 항목 여러 개 가능(같은 PR의 후속 기록은 같은 조각 위쪽에).
  PR이 남긴 후속 단계는 `- 다음:` 줄로 적는다 — `docs/resume.md`는 PR마다 고치지 않는다.
- `docs/journal.md`에 직접 제목 줄을 더하면 CI(`common-repo-tooling.yml` fragments job의 `policy`)가 거절한다.
- **읽기**: 아직 접히지 않은 최신 기록은 여기 있다. 머지 순서대로 보려면
  `python ../kor-travel-common/tools/fragments.py --root . print journal`(무엇이 어디로 접힐지 요약은 `python ../kor-travel-common/tools/fragments.py --root . status`).
- 이 `README.md`는 조각이 아니다(디렉터리를 비워도 남게 하는 자리).
