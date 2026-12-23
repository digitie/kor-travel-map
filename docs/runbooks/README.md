# 에이전트 운영 Runbook

`kor-travel-map`을 편집하는 **AI 에이전트 공용** runbook. Claude Code / OpenAI
Codex / Google Antigravity 가 **같은 파일을 공유**한다 — 내용은 에이전트 중립이며,
에이전트별로 다른 부분(worktree 경로, `sandbox/<agent>` 브랜치)은 표로 분기한다.

> PinVi 본체(`F:\dev\tripmate`)의 `docs/runbooks/` 컨벤션(인덱스 + 공통 정책 +
> 에이전트별 worktree)을 본 라이브러리에 맞춰 옮긴 것이다. ADR-045 이후
> PinVi ↔ kor-travel-map은 **OpenAPI 기반 HTTP** 관계다. 운영 절차는 공유하되
> 식별자·포트는 본 lib 기준으로 적는다.

## 1. 인덱스

| 파일 | 범위 |
|------|------|
| [agent-workflow.md](./agent-workflow.md) | 표준 1-PR 작업 흐름 (worktree → 브랜치 → Linux/WSL 편집·검증 → PR → CI green → 머지 → 동기화) + 갱신 필수 문서 |
| [agent-failure-patterns.md](./agent-failure-patterns.md) | 본 repo에서 반복된 **실패 패턴**과 회피·복구법 (CI/로컬 괴리, 자연키, upstream drift, 테스트 격리 등) |
| [provider-credentials.md](./provider-credentials.md) | 관리 화면에서 저장하는 외부 서비스 API 키 — 대상, 우선순위, 암호화 키 보관·교체, 484 되돌리기 |
| [access-keys.md](./access-keys.md) | 외부에 발급한 키와 서버 키 — 발급·한도·사용량, 멈추지 않고 바꾸기, 489 되돌리기 |
| [branch-protection.md](./branch-protection.md) | GitHub `main` branch protection 운영자 설정. PR 필수, required checks, force-push 차단 |
| [docker-app.md](./docker-app.md) | 독립 Docker app 기동/중지/스모크. 고정 포트: API 12701, admin UI 12705, Dagster 12702 |
| [c7-prod-live-e2e.md](./c7-prod-live-e2e.md) | C6c 뒤 n150 production 파괴적 C7 live E2E의 image/schema/job attestation, 실행, evidence, `BLOCKED.json` 복구 |
| [admin-feature-live-acceptance.md](./admin-feature-live-acceptance.md) | #741/#785/T-VN-15 owned Feature production live lane, 핀된 SHA 체크아웃 + C7과 같은 runtime preflight(ADR-102), SIGKILL-safe supervisor·별도 recovery |
| [geo-release-regeocode.md](./geo-release-regeocode.md) | geo 릴리스 재지오코딩(ADR-109) 운영 — 센서 켜기 전 확인, MOIS 수동 실행 후 skip, replan, replay 실패, 롤백 A→B→A |
| [beach-merge-hold.md](./beach-merge-hold.md) | 해수욕장(해양수산부↔TourAPI) dedup 쌍 병합 보류 — `T-BEACH-MERGE-OWNERSHIP` 전까지, 병합 결과가 대표 원천(ADR-133)에 따라 갈리는 이유·확인 질의 |
| [admin-ui-screen-checklist.md](./admin-ui-screen-checklist.md) | admin UI 16 route 화면별 점검(필터/cursor/빈·에러/kill-switch/a11y/e2e 매트릭스) + 신규 폼 추가 절차 (T-218f) |
| [cross-repo-audit-checklist.md](./cross-repo-audit-checklist.md) | 분기 1회 4-repo 계약/문서 drift 점검(origin/main 실측·계약 대조·전제 신선도·결정 전파) (T-217d) — 연동 지도는 [`../integration-map.md`](../integration-map.md) |
| [coord-5179-proj-pin.md](./coord-5179-proj-pin.md) | `feature.features.coord_5179`(STORED generated) PROJ 버전 고정·drift 검사·재계산·GiST REINDEX (T-VN-H04) |
| [invalid-index-recovery.md](./invalid-index-recovery.md) | `CREATE INDEX CONCURRENTLY` 실패로 남는 INVALID index(`indisvalid=false`) 탐지·drop·재빌드 (T-VN-H05) |
| [wikipedia-supplements.md](./wikipedia-supplements.md) | 위키백과 보조 안내(ADR-131) — 수동 실행·표본 감사·관리자 차단 SQL·kill switch·schedule 켜기 조건 |
| [cache-target-generation-outbox.md](./cache-target-generation-outbox.md) | ADR-081 cache target restore fence, pull/ACK/NACK, dead replay, fixed snapshot Merkle와 paired live 절차 |
| [dedup-review-rescore.md](./dedup-review-rescore.md) | dedup 검토 큐 재채점(alembic 468)·정합성 F1/F4/F7 2026-11-30 정의 — 채점 판정 배지·필터·진입 규칙, 배포 뒤 기대값, 기존 F7 32건 처리 지침(북카페 병합·다시서점·더샵갤러리 거절), 점검 질의 |
| [parking-identity.md](./parking-identity.md) | 공영주차장을 저장된 장소와 대조해 싣기 — 반영 순서, 저장된 여행 세기, 적재 결과 읽기, 적재가 멈췄을 때, 되돌리기 |
| [mois-authority-identity.md](./mois-authority-identity.md) | 인허가 식별값의 기관 코드(migration 486) — 반영 순서, 이전 버전으로 되돌리기, 행정구역 개편으로 적재가 멈췄을 때 식별값 옮기기 |
| [mois-lodging-first.md](./mois-lodging-first.md) | MOIS 숙박 우선 적재(T-MOIS-LODGING-FIRST) — 숙박만 수동 적재·통칭 검색 확인·MCST 검토 큐 MOIS master 병합·이어 달리기 사슬(geo 불가 정지 자동 재개) 봉인까지 |
| [representative-source-base.md](./representative-source-base.md) | ADR-133 다중 원천 Feature — "왜 이 field가 안 바뀌나": 대표 판정·base 출처·보조 관측·재투영 대기열(실패·보류)·notice 종료 시각 미반영 추적 질의 |
| [h35-prod-migration-cutover.md](./h35-prod-migration-cutover.md) | H35의 **폐기된** `0063→0078` prod cutover 이력과 typed helper receipt 경계; helper 회귀 리허설은 현재 head `0079`까지 추적 (**prod 실행 금지**) |
| [../backup-restore.md](../backup-restore.md) | 독립 app backup artifact 보존·감사 정책. 대상: `kor_travel_map` + `kor_travel_map_dagster` + RustFS; 복원은 비지원 |

> 환경·도구 1차 문서는 별도다 — 본 runbook은 그걸 **운영 절차로 엮는다**.
> - 개발 환경(Linux/WSL, e2e): `docs/dev-environment.md`
> - worktree + codegraph: `docs/codegraph-worktree.md` + `AGENTS.md` §"에이전트 worktree"
> - 진입·문서화 규약: `docs/agent-guide.md`
> - DO NOT 룰: `SKILL.md` §4

## 2. 에이전트별 분기 (공유 표)

| AI 에이전트 | 고정 worktree | 작업 브랜치 push 대상 |
|-------------|---------------|----------------------|
| OpenAI Codex | `F:\dev\kor-travel-map-codex` | `sandbox/codex` |
| Claude Code | `F:\dev\kor-travel-map-claude` | `sandbox/claude` |
| Google Antigravity 2.0 | `F:\dev\kor-travel-map-antigravity` | `sandbox/antigravity` |

- **worktree는 영속**, 작업마다 그 안에서 **브랜치만 새로** 딴다
  (`git switch -c feat/<topic> main`). 메인 trunk(`F:\dev\kor-travel-map`)는
  사람 전용 — 에이전트는 자기 worktree만 만진다.
- 모든 에이전트는 PR을 **`main`** 으로 올린다. `sandbox/<agent>`는 자기 worktree의
  머지 후 동기화용 브랜치(머지된 main을 ff로 따라가며 push)다.
- 자세한 setup: `docs/codegraph-worktree.md`.

## 3. 공통 정책 (요약)

| 항목 | 정책 | 근거 |
|------|------|------|
| Git/codegraph 실행 | **Linux/WSL** (`/mnt/f/dev/kor-travel-map-*`). Windows `git.exe`/Node/npm은 일반 개발에 사용하지 않음. | AGENTS.md, dev-environment.md |
| 테스트 실행 | **Linux/WSL** 기본. 성능·격리 필요 시에만 WSL ext4로 rsync 후 PostGIS/testcontainers 구동. | dev-environment.md |
| `scripts/*.sh` 실행 | WSL Bash. PowerShell은 `.sh` 직접 실행 대신 WSL 위임. | dev-environment.md §2.3 |
| 4 게이트 | `ruff check` + `mypy --strict` + `lint-imports` + `pytest -q` (DTO/admin/frontend 변경 시 OpenAPI/frontend 추가) | ADR-014/032 |
| main 직접 push | **금지** — feature branch + PR + **CI green 후** 머지 | ADR-021/038 |
| import 루트 | `from kortravelmap import ...` (flat 금지) | ADR-054 |
| 결정·기록 5종 | 코드 바꾸면 `decisions/resume/journal/tasks/SPRINT` 중 관련된 것 갱신 | agent-guide.md §2 |

전체 룰은 `SKILL.md` §4(28개), `CLAUDE.md` §5(절대 금지 5개).
