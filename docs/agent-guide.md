# agent-guide.md — 에이전트 작업·문서화 가이드

이 문서는 AI 에이전트가 본 저장소에서 작업할 때의 행동 지침이다. `AGENTS.md`,
`SKILL.md`와 함께 읽는다.

## 1. 첫 5분 진입 프로토콜

새 세션이 들어오면 이 순서로 컨텍스트를 확보한다:

1. `README.md` — 정체성, 빠른 시작, 문서 지도
2. `SKILL.md` — DO NOT 룰, 도메인 어휘
3. `docs/sprints/README.md` — Sprint 1~5 + ADR-034 9단계 순서
4. `docs/architecture/architecture.md` 목차 — 의존 방향, 데이터 흐름
5. `docs/resume.md` — "다음 한 작업"
6. 최신 journal 3건 — 직전 컨텍스트(접히지 않은 조각 `python ../kor-travel-common/tools/fragments.py --root . print journal`
   → `docs/journal.md` 상단, `docs/tasks-rule.md` §9.4)
7. 관련 ADR (`docs/adr/README.md` — ADR 목록·번호 색인·다음 후보 번호의 정본)
8. 직결 docs (provider 추가면 `docs/architecture/provider-contract.md`, 현재 sprint면
   `docs/sprints/SPRINT-N.md` 등)
9. **운영 runbook** (`docs/runbooks/`) — 에이전트 공용. 실제 작업 시작 전
   [agent-workflow.md](runbooks/agent-workflow.md)(표준 1-PR 흐름)와
   [agent-failure-patterns.md](runbooks/agent-failure-patterns.md)(반복 실패 회피)는
   훑고 들어간다. 게이트가 깨지면 failure-patterns부터 본다.

5~10분 안에 위 9개를 훑으면 거의 모든 작업의 정합성 판단이 가능하다.

### 1.1 코드 수정 우선순위

본 저장소에서 코드 작성·수정은 **최소 코드 변경**이나 **기존 임시 계약과의
호환성**보다 완성도, 최적 구조, 확장성, 안정성을 우선한다. 문제를 발견하면
호출부만 맞추는 shim, 임시 adapter, 런타임 추정값으로 덮기 전에 데이터 모델,
migration, DTO, repository, API schema, 테스트가 같은 계약을 공유하는지 먼저 본다.
PR scope는 작게 유지하되, 그 scope 안에서는 production으로 이어질 구조를 택한다.

### 1.2 자기 worktree로 이동

본 저장소는 **에이전트별 고정 worktree** 정책을 쓴다 (`docs/codegraph-
worktree.md`). 새 세션 진입 후 컨텍스트 확보 직전에 자기 worktree로 이동:

```bash
# 어떤 AI 에이전트인지에 따라:
cd /mnt/f/dev/kor-travel-map-codex && git status       # ChatGPT Codex
cd /mnt/f/dev/kor-travel-map-claude && git status      # Claude Code
cd /mnt/f/dev/kor-travel-map-antigravity && git status # Google Antigravity 2.0
```

worktree가 아직 없으면 `docs/codegraph-worktree.md` §3 "최초 setup" 참조.
codegraph 인덱스는 `codegraph sync`로 증분 동기(있다면) / `codegraph init -i`
(최초). 사용자가 직접 작업할 때는 메인 worktree(`F:\dev\kor-travel-map\`)를
쓰고 `kor-travel-map-*`에는 들어가지 않는다.

## 2. 결정·기록 5종 (필수 유지)

| 파일 | 역할 | 갱신 시점 |
|------|------|----------|
| `docs/adr/README.md` | ADR 목록·번호 색인 | 아키텍처 결정(축 규칙·세 질문)이 생길 때 — 그 밖의 결정은 설계 문서·PR 본문 |
| `docs/resume.md` | 진척도 + "다음 한 작업" — 마지막 접기 기준, 그 뒤 최신은 조각의 `- 다음:` | 접기 PR·소유자 우선순위 변경 때만 — PR마다 고치지 않는다(`tasks-rule.md` §9.3) |
| `docs/journal.md` + `docs/journal.d/` | 작업 로그 (역시간순) | 작업 끝낼 때마다 **조각** `docs/journal.d/<브랜치>.md` — 정본은 접기 PR만(`tasks-rule.md` §9) |
| `docs/tasks.md` | 백로그 — **진행/예정(`[ ]`)** + 상단 "진행 중인 작업 인덱스" | 작업 추가/시작 시 |
| `docs/tasks-done.md` | 완료·아카이브(`[x]`) + 머지 history 표 (2026-06-09 분리) | 작업 완료/포기 시 + PR 머지 시 |
| `docs/sprints/SPRINT-N.md` | Sprint별 진입/산출물/DoD | Sprint 진입/종료 PR마다 |

코드/문서를 바꿨는데 위 5개 중 관련된 것이 하나도 갱신되지 않았다면 그
PR은 불완전하다.

## 3. ADR 작성 규약

> 정본은 [`docs/adr/README.md`](adr/README.md)의 "규약 — ADR에 쓰는 것과 쓰지 않는 것"이다. 아래는 요약이다.

ADR에는 시스템 전반에 영향을 주고 되돌리기 어려운 **아키텍처 결정**만 쓴다. 먼저 **축 규칙**을 본다 — 이미 다른
ADR이 그은 경로·경계·모델 위에 dataset·원천·화면·필드·job 하나를 더하는 결정은 ADR이 아니다. 그다음 **세 질문**
(비용: 뒤집는 비용이 큰가 / 영향 범위: 모든 적재기·writer·라우터를 구속하거나 다른 서비스가 따라야 하는가 / 논쟁과
대안: 이 결정이 새로 그은 경계의 대안을 단점을 감수하고 골랐는가) 가운데 하나라도 "예"면 ADR을 쓰고, 셋 다
"아니오"거나 애매하면 쓰지 않는다. **세부는 설계 문서에 쓴다** — 기능의 흐름·스펙·구현 기록은
`docs/architecture/`·`docs/etl/`, 운영 절차는 `docs/runbooks/`, 작업 규칙은 `SKILL.md` §4, 작은 변경의 이유는
PR 본문·커밋·주석이다. 큰 기능은 설계 문서를 먼저 쓰고 핵심 분기점 1~2개만 ADR로 뗀다.

번호: `ADR-NNN` 연번. 다음 번호는 `docs/adr/README.md` 머리의 "다음 후보"가 정본이다(여기 박지 않는다).
ADR 목록에서 빠진 번호도 다시 쓰지 않는다.

```markdown
# ADR-NNN — <결정을 한 문장으로>

- 상태: proposed | accepted | superseded by ADR-XXX
- 날짜: YYYY-MM-DD
- 결정자: <누구>
- 관계: <대체·의존하는 ADR 번호>
- 설계 문서: <세부가 있는 문서 링크 — 없으면 줄을 뺀다>

## 맥락
## 결정
## 검토한 대안과 트레이드오프
## 결과
```

결정이 뒤집힐 때:
- 새 ADR을 추가하고
- 옛 ADR의 상태를 `superseded by ADR-XXX`로 표시
- **옛 ADR 본문은 지우지 않는다** — 결정 이력을 남긴다.

## 4. journal 엔트리 형식

PR은 `docs/journal.md`를 직접 고치지 않고 조각 `docs/journal.d/<브랜치의 / 를 - 로>.md`를 더한다. 접기 PR이
머지 순서대로(가장 위가 가장 최근) 정본 상단에 접는다. 규칙은 `docs/tasks-rule.md` §9.

```markdown
## 2026-05-25 — 캐시 전략을 설계 문서에 기록 (claude)
**작업**: 캐시 전략을 설계 문서에 기록
**변경 파일**:
- docs/architecture/performance.md §9 갱신
**결정**: 라이브러리 in-memory 캐시 도입하지 않음, 호출자 책임
**발견**: PinVi는 Redis를 이미 가지고 있어 외부 캐시는 자연스럽다
**다음**: 코드 작성 단계 진입 전 사용자 확인 받기
```

`작업/변경/결정/발견/다음` 5개 필드를 유지. 빈 필드는 생략 가능.

## 5. resume.md 형식

PR마다 고치지 않는다 — 접기 PR(접힌 조각의 `다음`을 반영)과 소유자 우선순위 변경 때만(`docs/tasks-rule.md` §9.3).

```markdown
# resume.md

## 현재 상태
현재 상태는 `docs/resume.md`와 `docs/tasks.md`를 정본으로 본다.
(ADR 목록과 다음 번호는 resume에 적지 않는다 — `docs/adr/README.md`가 정본이다.)

## 다음 한 작업
ADR-045 독립 프로그램화(Docker compose + admin-first OpenAPI + 독립 Dagster).

## 진척도
- [x] AGENTS.md / README / SKILL / CLAUDE
- [x] docs/architecture, decisions(ADR-001~049), data-model
- [x] provider 변환, PostGIS 적재/조회, consistency report, dedup queue
- [x] MOIS Step A~D + dedup-merge + feature_merge_history + phone enrichment
- [ ] ADR-045 독립 프로그램화 + Sprint 5 MOIS-sibling provider

## 차단 사유 / 결정 대기
- (없음)
```

## 6. tasks.md 형식

task 문서(`tasks.md`/`tasks-done.md`) 작성·유지 규약은 [`docs/tasks-rule.md`](tasks-rule.md)가 정본.

## 7. 변경 분류별 체크리스트

### 7.1 ADR 추가만

- [ ] 먼저 ADR 대상인지 `docs/adr/README.md`의 축 규칙·세 질문으로 확인한다 — 아니면 설계 문서에 쓴다
- [ ] `docs/adr/README.md` ADR 목록에 행을 더하고 머리의 "다음 후보" 번호를 올린다
- [ ] journal 조각(`docs/journal.d/`)

### 7.2 docs 신규/수정

- [ ] 한국어 산문 (코드 식별자만 영문)
- [ ] 관련 ADR 링크
- [ ] journal 조각(`docs/journal.d/`)

### 7.3 DTO 추가/변경 (코드 단계 진입 후)

- [ ] **수정 전 영향도 평가** — MCP `codegraph_explore` 또는 CLI
      `codegraph callers <sym>` + `codegraph impact <file>`로 호출자 파악
      (`docs/codegraph-worktree.md` §7).
- [ ] `dto/` 모듈 + Pydantic validator
- [ ] `tests/unit/test_dto_*.py` validator branch 100%
- [ ] 관련 통합 테스트
- [ ] `docs/architecture/data-model.md` 갱신 (DDL과 동기)
- [ ] DB schema 변경 시 Alembic migration
- [ ] 데이터 모델의 축이 바뀌면 ADR(`docs/adr/README.md`의 축 규칙·세 질문), 그 밖에는 설계 문서
- [ ] journal 조각(`docs/journal.d/`)
- [ ] OpenAPI export 재실행

### 7.4 raw SQL 추가/변경

- [ ] `infra/*_repo.py`의 `_SQL` 상수에 추가
- [ ] `tests/integration/`에 EXPLAIN 검증 테스트 1개 이상
- [ ] 인덱스 무효화 회피 확인
- [ ] `docs/architecture/performance.md` 패턴/안티패턴 갱신 (필요 시)
- [ ] journal 조각(`docs/journal.d/`)

### 7.5 provider 추가

- [ ] `providers/<name>.py` 변환 함수 (순수)
- [ ] `tests/fixtures/<name>/` 3개+ fixture
- [ ] `tests/unit/test_providers_<name>.py`
- [ ] `tests/integration/test_load_<name>.py`
- [ ] `docs/<name>-feature-etl.md` (provider별 ETL 문서 — 표준 10섹션)
- [ ] `docs/architecture/provider-contract.md`의 provider 카탈로그 추가
- [ ] `docs/external-apis.md`에 API 키 발급/호출 정책
- [ ] 새 dataset_key·source_role은 ETL 설계 문서에 쓴다 — ADR은 축이 바뀔 때만(`docs/adr/README.md` 규약)
- [ ] `pyproject.toml`의 provider extra에 git URL+sha 핀
- [ ] journal 조각(`docs/journal.d/`)

## 7.5 PR 워크플로 (ADR-021, 필수)

main에 직접 push 금지. 모든 변경은 feature branch + PR.

### 7.5.1 시작

```bash
cd ~/dev/kor-travel-map
git checkout main
git pull origin main
git checkout -b feat/<topic>      # 또는 fix/, chore/, docs/, refactor/, adr/
```

### 7.5.2 작업

- 짧은 commit + 명확한 메시지. 첫 줄 70자 이내. 형식 권장 (kor-travel-geo 패턴 미러):
  ```
  <scope>: <verb> <object> (#T-NNN 또는 ADR-NNN 또는 issue)

  본문 — "왜" 위주. 변경 내용은 diff가 알려준다.

  Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>
  ```
  - `<scope>`: `dto` / `core` / `infra` / `providers/<name>` / `client` / `cli` /
    `docs` / `chore` / `category` / `debug-ui`
  - `<verb>`: `add` / `fix` / `refactor` / `move` / `remove` / `tighten` / `rename` / `document`
- 작업 단위로 journal 조각 `docs/journal.d/<브랜치>.md`, (필요 시) `docs/adr/README.md`,
  CHANGELOG 조각 `changelog.d/<브랜치>.md` 갱신. 정본 `journal.md`·`resume.md`·`CHANGELOG.md`는
  docs 전용 접기 PR만 고친다(`docs/tasks-rule.md` §9).
- 단위 테스트 + lint + mypy + lint-imports 통과 확인 (코드 작성 단계).

### 7.5.3 PR 작성

표준 PR 본문 (kor-travel-geo `docs/agent-guide.md` 패턴 미러):

```bash
git push -u origin feat/<topic>
gh pr create --title "<scope>: <imperative summary (≤70자)>" --body "$(cat <<'EOF'
## 동기 (Motivation)
- 무엇을 바꾸는지 + 왜 바꾸는지 (한 문단)

## 변경 (Changes)
- 파일/모듈별 핵심 변경
- 새 DTO/엔드포인트/스키마/ADR 있으면 명시

## 영향 (Impact)
- BREAKING 여부 (DTO 시그니처, DB schema, OpenAPI)
- PinVi / 디버그 UI / provider 어느 쪽에 변경 필요한지

## 검증 (Verification)
- [ ] pytest tests/unit -q
- [ ] ruff check . / mypy --strict / lint-imports
- [ ] (해당 시) pytest tests/integration -q
- [ ] (해당 시) EXPLAIN 통합 테스트로 인덱스 사용 검증
- [ ] (해당 시) OpenAPI export check

## 문서 (Docs)
- [ ] journal 조각 docs/journal.d/<브랜치>.md
- [ ] 아키텍처 결정(docs/adr/README.md의 축 규칙·세 질문)이면 ADR 추가 + README 목록. 그 밖의 설계 결정은 설계 문서·PR 본문
- [ ] 사용자 가시 변경 시 CHANGELOG 조각 changelog.d/<브랜치>.md
- [ ] DTO/스키마 변경 시 docs/{data-model,feature-model}.md
- [ ] provider 추가 시 docs/<provider>-feature-etl.md

## 관련 (Related)
- ADR-XXX
- T-NNN
- (외부 issue/spec 링크)

🤖 Generated with [Claude Code](https://claude.com/claude-code)
EOF
)"
```

### 7.5.4 브랜치 명명 규약

| prefix | 용도 |
|--------|------|
| `feat/` | 새 기능 (DTO, repository, provider, route 추가 등) |
| `fix/` | 버그 수정 |
| `chore/` | 의존성, 설정, CI, 빌드 등 |
| `docs/` | 문서만 |
| `refactor/` | 동작 변경 없는 재구조화 |
| `adr/` | 결정 단독 PR |
| `agent/<id>/<topic>` | 다중 에이전트가 병행 작업할 때 |

### 7.5.5 리뷰 / merge

- 단일 작성자/검토자라도 PR 페이지에서 변경 한 번 더 확인 후 merge.
- merge 방식: **Squash and merge** 권장 (main 히스토리 깔끔).
- 또는 의미 있는 단위로 commit이 정렬되어 있으면 rebase + merge.
- merge commit 제목: PR 제목과 동일하게.
- merge 후 feature branch는 `gh` UI 또는 `git push origin --delete <branch>`로 삭제.

### 7.5.6 main 직접 push 차단

GitHub branch protection (운영자 수동 설정):
- Require pull request before merging
- Require at least 1 approval (자체 PR은 self-approve 허용 운영 모델)
- Require status checks to pass (lint, test, lint-imports, openapi drift)
- Restrict force-push

운영자가 위를 설정해 두면 `git push origin main`은 서버에서 거부된다.

### 7.5.7 핸드오프

세션이 중단되면 PR 코멘트에 handoff 노트
(`docs/windows-reinstall-recovery.md` §4 포맷). 다음 에이전트/사람은 PR URL과
`docs/resume.md`만 보면 바로 인수받을 수 있다.

## 8. 코드 작성 단계 (Sprint 4 진입 준비)

본 저장소는 T-014 승인 (2026-05-25, PR#16) 이후 **코드 작성 단계**다.
현재 진척은 `docs/resume.md`와 `docs/tasks.md`를 정본으로 본다.
신규 코드는 항상 PR (ADR-021).

기본 작업 절차:
1. 사용자 의도 명확화 (어떤 모듈/계층/메서드인지)
2. ADR이 필요한지 확인 — `docs/adr/README.md`의 축 규칙·세 질문. 아키텍처 결정이 아니면 설계 문서
   (`docs/architecture/`·`docs/etl/`)에 쓴다
3. 테스트 우선 작성 (`docs/test-strategy.md` §12 우선순위)
4. 구현 (`pytest -q`/`ruff check`/`mypy --strict`/`lint-imports` 통과)
5. 통합 테스트 + EXPLAIN 검증 (DB 닿는 경우)
6. journal 조각 `docs/journal.d/<브랜치>.md` (+ ADR/`changelog.d/` 조각/OpenAPI 해당 시)

## 9. Linux/WSL 단일 실행 흐름

- 브랜치 전환, 커밋, push 같은 Git 명령도 Linux/WSL `git`으로 수행한다.
- 파일 조회·수정·테스트·lint·build·Docker·Python/Node/npm·`gh`/GitHub CLI·`codegraph`는
  모두 WSL에서 `/mnt/f/dev/kor-travel-map-<agent>`로 이동해 실행한다.
- Playwright e2e는 n150 Linux 환경에서 먼저 실행한다. n150에서 실행할 수 없을 때만
  Windows 호스트 브라우저를 fallback으로 사용한다. 서버는 Linux/WSL/Docker 기준이다.
- `data/`는 NTFS에 보관하고 git에는 넣지 않는다.
- WSL ext4 mirror는 대량 I/O 성능·격리 필요 시의 선택 경로다. 일반 개발은 NTFS
  worktree의 WSL 마운트 경로(`/mnt/f/...`)에서 실행한다.

상세 절차는 `docs/dev-environment.md`.

## 10. 도움이 안 될 때

- 사용자 요청이 모호하면 `AskUserQuestion` 사용 (최대 4지선다 + Other).
- 코드 작성 요청이 명백히 `AGENTS.md` 규칙과 충돌하면 충돌을 명시하고 대안을
  제시.
- 모르는 도메인 어휘가 나오면 `SKILL.md` §6 검색 → 없으면 사용자에게 질의.
- 같은 결정이 두 번째로 흔들리면 기록으로 고정한다 — 아키텍처 결정이면 ADR, 그 밖에는 설계 문서나
  `SKILL.md` §4(`docs/adr/README.md` 규약).

## 11. 다른 에이전트와의 핸드오프

세션이 중단되거나 새 에이전트가 인수받을 때 가장 최근 journal 엔트리(아직 접히지 않았으면
`docs/journal.d/` 조각)가 핸드오프 노트 역할을 한다. 다음 단서를 모두 포함:

- 무엇을 했는지
- 무엇이 남았는지
- 어떤 결정이 보류 중인지
- 어떤 파일을 가장 먼저 봐야 하는지

PR 핸드오프 표준 포맷은 `docs/windows-reinstall-recovery.md` 참고.

## 12. 마침

이 가이드는 살아 있는 문서다. 작업하면서 빠진 룰이 발견되면 `agent-guide.md`나 `SKILL.md` §4를 직접
수정한다(구조를 바꾸는 결정이면 ADR도 함께 — `docs/adr/README.md` 규약).

## 13. 이관된 결정 (구 ADR)

아래는 프로그램 핵심 구조가 아니라 에이전트 process/convention 결정이라 ADR에서
이 가이드로 이관한 항목이다.

### 13.1 관련 라이브러리 로컬 우선 조회 (구 ADR-044)

형제 `python-*-api` provider 라이브러리(`python-kma-api`/`python-opinet-api`/
`python-krex-api`/`python-datagokr-api`/`python-visitkorea-api`/`python-knps-api`
등)와 `maplibre-vworld-react`는 같은 머신의 `F:\dev\`(WSL `~/dev/`) 아래 로컬에
체크아웃돼 있으므로, client·model·codes·스펙을 확인할 때는 **로컬 체크아웃을 1차
source**로 `Glob`/`Read` 조회하고 GitHub 원격 fetch는 로컬에 없을 때만 fallback
한다(GitHub 404/private는 "미존재" 근거가 아님 — PR#53에서 `python-datagokr-api`를
404로 오판해 wiring을 잘못 보류한 사고가 계기). 데이터 정합성(코드 매핑·필드 의미·
단위·분류값)의 1차 책임은 각 provider 라이브러리에 있으므로 본 lib는 그 정의를
신뢰·미러하고, 불일치 발견 시 provider 라이브러리(+공식 API 스펙) 기준으로 정렬
하며 필요하면 그 라이브러리에 직접 PR한다(독자 재정의 금지 — drift 회피).

### 13.2 GitHub Actions CI/CD를 머지 게이트로 사용 (구 ADR-038)

2026-05-26 "CI 쓰지마" 지시(로컬 검증 후 머지 직행)는 PR#33에서 reverse됐다.
운영 단계 진입 + 다중 에이전트 PR 증가로 "내 PC에서 됨" 함정(환경 차이, Python
3.11/3.12/3.13 matrix 누락)을 막기 위해 GitHub Actions(`ci.yml` unit+integration
matrix, `lint.yml` ruff+mypy+import-linter, `openapi.yml` drift gate)를 PR/main
push 머지 게이트로 재활성화한다. 로컬 검증은 PR 푸시 전 1차 확인용으로 유지하고
CI는 matrix를 포함한 2차 차단선이다(branch protection 설정은 §7.5.6 참조).

### 13.3 벤더링된 agent/skill 설정의 언어·context-discovery 예외 (구 ADR-059)

`.claude/`·`.agents/`·`.codex/`·`.opencode/` 아래 상위 카탈로그에서 벤더링한
agent/skill 원문은 `AGENTS.md` 한국어 문서 언어 정책의 예외로 **영어 원문을
유지**한다(상위 동기화 충실성·재동기 비용 회피). 단 본 저장소 관례에 맞춘 적응은
허용하며, 특히 존재하지 않는 `context-manager` agent 의존은 빈 stub을 만들지 않고
본 저장소 실제 context-discovery 절차(`CLAUDE.md`→`AGENTS.md`→`SKILL.md`→
`docs/architecture/architecture.md`→`docs/resume.md` + codegraph 질의)로 치환한다.
범위·근거는 `.claude/agents/README.md`와 `AGENTS.md` 문서 언어 정책 단락에 명시한다.
