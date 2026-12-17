# changelog.d — CHANGELOG 조각

사용자 가시 변경이 있는 PR은 `CHANGELOG.md`를 직접 고치지 않고 이 디렉터리에 조각 파일 하나를 더한다.
형식·이름·접기 규칙은 `docs/journal.d/README.md`와 같고(상대 링크는 저장소 루트 `CHANGELOG.md` 기준)(첫 줄 `## YYYY-MM-DD — 제목`, 본문은 종전
`**ADDED**`/`**CHANGED**`/`**FIXED**` 불릿), 정본은 `docs/tasks-rule.md` §9다.
접기: `python ../kor-travel-common/tools/fragments.py --root . apply` (journal과 함께 접는다, 설정 `docs/fragments.toml`).
