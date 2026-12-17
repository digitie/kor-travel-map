## 2026-12-17 — 공용화 2단계(Map): common 통합 브랜치 채택 (draft, 머지 보류)

- common 통합 브랜치 `claude/commonize-integration` `b260b923ead9`(main ddee232 + #231 #232 #235 #236 #239 #249 — 첫 통합 `8b0797fe`는 #249 구현이 빠져 다시 만들었다)에 Python을 고정하고 npm tgz를 vendor했다. **임시 고정** — common 릴리스가 나오면 릴리스 커밋·산출물로 다시 고정하고 ready로 바꾼다.
- 저장소 도구: 문서 조각(`docs/fragments.toml`)·task 원장(`docs/task-ledger.toml`)·alembic 규약(`alembic-lint.toml`)·운영 정보 가림(`.prod-redaction-patterns`, `scope: docs`)을 common `tools/` + 재사용 workflow `common-repo-tooling.yml`로 옮기고 Map 스크립트 7개와 그 시험을 지웠다. 명령은 `python ../kor-travel-common/tools/<도구>.py --root . …`. 깨진 `docs/reports/pr-17-60-review*.md`(UTF-16·NUL)는 UTF-8로 바꾸거나(영문) 지웠다(한글본은 커밋 때부터 이미 깨져 내용이 없었다).
- 관리 UI 세션/BFF를 `@kor-travel/ui` admin-session·admin-request·admin-login-limit·admin-auth-audit·admin-bff로. 기존 세션 쿠키는 그대로 검증된다. BFF는 내부 3xx를 `/api/proxy/…`로 바꿔 넘기고(교차 origin redirect는 502), 쓰기 메서드 Origin 검사·로그인 본문 4 KiB·`Sec-Fetch-Site: cross-site` 거절이 더해졌다. VWorld 키 판정·keyless 배경·worker 복사, 날짜·목록 형식, `TypedConfirmField`를 공용으로.
- advisory lock·CLI mutex를 `kortravelcommon.pg_advisory`로(키 값 동일을 시험으로 고정). 공용 session lock은 본문 실패 때 연결을 버리므로, 실패를 같은 transaction에 기록하는 경로(dedup 병합·MOIS·오프라인 업로드·feature update executor)는 transaction-level lock으로 바꿨다. 공개 읽기 마감은 `web.read_budget`.
- Dagster: provider 실패 판정(`MAP_POLICY`)·run scope·stall watchdog·run 완주 게이트·heartbeat 탐침을 common에 위임했다. 탐침 op 이름이 `map_run_heartbeat_emit`이 됐고 게이트 유예는 인자(`--heartbeat-tolerance-seconds`)로 넘긴다.
- DB 백업: 공용 엔진 v1 이력 읽기 경로(`/v1/admin/backups/history`) + quick 검증 + 공용 `BackupHistoryTable`. 복원 교체·계획·생성은 Manager 몫이고 `scripts/docker-backup.sh`(앱 DB·Dagster DB·RustFS·증거를 한 artifact로 묶음)는 남겼다.
- `failure_summary` 가림이 `Authorization: Basic x`의 자격 증명을 남기던 결함을 고쳤다(인증·쿠키 header 값은 줄 끝까지).
- 채택하지 않음: `web.problems`·`web.db_errors`·`TransientDbMiddleware`(Map 공개 오류 본문·500→503 동작이 바뀜), `web.deadline`·`web.admission`(대응 기능 없음), 공용 button/badge(공백 4개 그대로), `@kor-travel/toast`(`toast()` 호출 없음), VWorld 런타임 키·`MapWebGLGuard`(빌드 입력 변경이 먼저).
- 다음: common 릴리스 뒤 최종 고정·ready 전환. 첫 journal 접기 전 `docs/journal.md` archive 분리(225,280 bytes 상한). pre-commit journal 훅이 새 조각(A)만 인정한다 — 같은 조각을 이어 고치는 브랜치는 common 쪽 공백.
