# tasks-rule.md — task 문서 작성·유지 규칙

`docs/tasks.md` / `docs/tasks-done.md` 의 작성 규약 정본. (구 `agent-guide.md` §6 대체.)

## 1. 세 문서의 역할

| 문서 | 역할 |
|------|------|
| [`docs/tasks.md`](tasks.md) | 열린 `[ ]`(진행/예정/외부추적/보류) 백로그 + 상단 인덱스 |
| [`docs/tasks-done.md`](tasks-done.md) | 완료 `[x]`·폐기·머지 history 아카이브 |
| [`docs/resume.md`](resume.md) | 현재 진척 + "다음 한 작업" (진척 **정본**) |
| [`docs/archive/`](archive/) | `resume.md`·`journal.md`에서 분리한 과거 기록(읽기 전용) |

## 2. tasks.md ↔ tasks-done.md 분리 규칙 (2026-06-09 확립)

- 블록(섹션/Phase) 단위로 라우팅: 열린 `[ ]`가 하나라도 있으면 `tasks.md`, 전부 닫혔으면 `tasks-done.md`.
- 완료 task를 `tasks.md`에 길게 남기지 않는다 — 완료 확인 후 `tasks-done.md`로 옮긴다(이동 시 열린 항목 count 보존).
- 진척 서술은 `resume.md`가 정본 — `tasks.md`에 상태 스냅샷을 중복하지 않는다.

## 3. task ID 스킴

- 기본: `T-NNN` 연번 (예: `T-218`).
- 하위 작업: `T-NNN<letter>` (예: `T-216a`~`g`).
- 잔여/파생: `T-NNN-<slug>` (예: `T-229-buildx`).
- 묶음 prefix 변형 허용 (예: `T-RV-NN`).
- 주제 ID(`T-ADMIN-TANSTACK`, `T-AUDIT-0616`)는 backlog 한정 — 정식화 시 `T-NNN` 부여 권장. 이미 journal/tasks-done에서 참조 중인 ID는 재번호하지 않는다.

## 4. status 마커

- `[ ]` 미완료 · `[x]` 완료 · `[~]` 부분완료(하위 일부 완료).
- 완료 항목 내 해소/철회 표기: `✅`(해소) · `~~취소선~~`(철회).

## 5. 표준 entry 형식

```markdown
- [ ] T-NNN[<letter>|-<slug>] — **<짧은 제목>** (<범위/저장소 표시, 선택>)

  <1~3문장: 무엇을·완료 조건·정본 리포트 링크.>
```

- 모든 backlog 항목은 `[ ]` 체크박스를 단다.
- task당 위치는 하나 — `docs/tasks.md`에 한 줄, 해제 조건은
  `docs/tasks-acceptance.md`에 한 절. 본문을 중복하지 않는다.

## 6. 원장/해제 조건 정합

- **2026-08-27 `6d671ef1`이 `docs/tasks.md`를 평면화하면서 "진행 중인 작업 인덱스"와
  하위 상세 섹션이 함께 사라졌다.** 지금 구조는 한 줄짜리 backlog + 별도 해제 조건
  파일이며, 이 절이 요구하던 인덱스/상세 정합은 대상이 존재하지 않는다. 규약이 없는
  대상을 요구하면 읽는 사람이 규약 전체를 신뢰하지 않게 되므로 현행으로 고쳐 적는다.
- 열린 모든 task는 `docs/tasks-acceptance.md`에 **자기 절**을 갖거나, 상위 task 절이
  자기 ID를 **명시**해야 한다. 이름 접두사만으로 덮였다고 보지 않는다 —
  `tests/lint/test_task_ledger_conventions.py`가 강제한다.
- 외부 저장소 작업은 본 저장소에서 직접 실행하지 않는 한 "외부 추적"으로만 둔다.
- 보류 항목은 도입 조건이 충족되기 전까지 Sprint 잔여로 계산하지 않는다.
- **"prod에서 …가 완주한다" 형태의 조문은 증거가 배포 하나를 못 넘긴다(2026-09-16
  실측).** 배포 주기는 prod DB를 **새로 만든다** — `kor_travel_map`과
  `kor_travel_map_dagster`의 생성 시각이 t44a 배포 시각(2026-09-15 12:29–12:30Z)이고,
  그 뒤 run 이력은 배포 이후치만 남는다. 그래서 일회 실측만 적어 둔 조문은 **다음
  배포에서 `[x]`는 그대로인 채 근거만 사라진다.** 실제로 그 자리에 있던 것은
  `T-VN-DAGSTER-STORAGE` 조문 1 하나였다(acceptance의 `[x]` 번호 조문 32건 중 prod
  실측을 근거로 삼은 것 4건을 전수 확인 — 나머지 셋은 재적용으로 되살아나는 성질이거나
  현 배포 이후 측정이다). 넓은 부패는 아니지만 조용한 종류라 규약으로 못박는다:
  - 그런 조문을 닫을 때는 **언제·어느 배포 generation에서 쟀는지**를 함께 적는다.
  - 가능하면 같은 조문 안에 **재적용을 견디는 축**을 둔다 — 렌더링 모델에 들어갔는지,
    회귀가 있는지. 그 축은 새 DB에서 다시 성립하지만 일회 실측은 그렇지 않다.
  - 배포 뒤 그 조문을 다시 읽는 사람은 `[x]`를 근거로 읽지 말고 generation을 본다.

## 7. 완료 처리 워크플로

완료 → `tasks-done.md` 상단에 요약 아카이브 + journal 조각(`docs/journal.d/`, §9). `resume.md`는 PR마다 고치지 않는다(§9.3). 정본 리포트가 있으면 `docs/reports/...`로 링크.

## 8. resume/journal 아카이브 규칙 (2026-07-28 도입)

`resume.md`·`journal.md`는 역시간순 누적 문서라 방치하면 무한히 커진다(도입 시점 실측:
journal **1046 KB**, resume **287 KB** — 단일 파일이 에이전트 read 한도 256 KB를 넘어 통째로
읽히지 않았다). 아래 규칙으로 **현행 문서를 작게 유지**한다.

- **분리 경계**: 백로그 구조가 새로 성립한 시점(현재 기준 **2026-07-26 전면 감사**) 이전 기록은
  `docs/archive/`로 옮긴다. 그 이후 기록만 `resume.md`/`journal.md`에 남긴다.
- **아카이브 파일명**: `archive/{resume,journal}-YYYY-MM[a|b|c].md`. 한 파일이
  **220 KiB(225,280 bytes)**를 넘으면 같은 달 안에서 `a`/`b`/`c`로 더 쪼개
  **모든 파일이 단독으로 읽히게** 한다.
- **인덱스 필수**: live 문서 상단 "과거 기록 아카이브" 표에 파일·기간·엔트리 수·크기를 남긴다.
  과거 내용을 찾을 때는 `rg <패턴> docs/archive/`.
- **새 엔트리는 live 문서 상단에 놓인다** — 2026-12-05부터 PR이 직접 쓰지 않고 조각을 접기 PR이 상단에
  접는다(§9). 아카이브 파일은 원칙적으로 읽기 전용 이력이다.
  예외는 분리 과정에서 깨진 상대 링크를 원래 repo-root 대상을 가리키도록 재기준화하는 복구,
  리베이스가 남긴 git 충돌 마커 **줄 자체**(`<<<<<<<`·`|||||||`·`=======`·`>>>>>>>`)의 삭제(2026-10-16 —
  본문 중복이 없음을 확인하고 마커 줄만 지운다; `tests/lint/test_docs_have_no_conflict_markers.py`), 그리고
  220 KiB(225,280 bytes) 경계 초과를 해소하는 섹션 단위 경계 재조정뿐이다. 이 경우 섹션
  본문은 그대로 보존하고 변경 근거를 live 문서에 기록한다.
- 아카이브의 Markdown 상대 링크는 `docs/archive/` 기준으로 실제 파일에 도달해야 한다.
  `tests/unit/test_docs_archive_links.py`가 모든 archive Markdown 링크를 상시 검사하며,
  아카이브를 새로 만들거나 경계를 옮긴 PR은 이 게이트를 반드시 통과시킨다.
- live 문서가 다시 200 KB에 근접하면 같은 방식으로 다음 경계를 잡아 분리한다. 분리 시 섹션 본문이
  **바이트 단위로 보존**됐는지(누락·변경 0건) 확인한 근거를 PR에 남긴다.
- **`docs/tasks-acceptance.md`의 절 분리는 손으로 하지 않는다** —
  common `tools/task_ledger.py`의 `archive`(설정 `docs/task-ledger.toml`)를 쓴다 —
  `python ../kor-travel-common/tools/task_ledger.py --root . report`로 절별 경계를 진단하고
  `… archive "<절 제목>" --to docs/archive/tasks-acceptance-<이름>.md [--apply]`로 옮긴다.
  제목(`## `)은 안전한 경계가 아니다:
  코드 fence가 절 경계를 가로질러, 같은 줄이 원장에서는 체크박스 항목이고 아카이브에서는
  아니게 된다. `report` 실측(2026-09-16)으로 44개 절 중 **21개가 그 자리**이고 그중
  11개는 fence 마커 개수가 짝수라 홀짝만 세서는 걸러지지 않는다(2026-12-17 기준 156개 중 8개). 도구는
  옮긴 뒤 두 파일의 체크박스 파싱 결과 합이 옮기기 전과 **다중집합으로 같은지** 검산하고, 다르면 절
  이름과 사라지는·새로 생기는 항목을 찍고 거절한다(`--apply` 없이는 쓰지도 않는다).
  2026-09-13에 제목 기준 분리가 삭제 게이트를 37번 빨갛게 만든 것이 이 규칙의 출처다
  (`T-VN-LEDGER-ARCHIVE` 조문 2). 이 도구와 삭제 게이트(`deletions`)는 2026-12-17에 Map 사본
  (`scripts/archive_task_ledger_section.py`·`check_task_ledger_deletions.py`·`task_ledger_lint.py`)에서
  kor-travel-common으로 옮겼고 CI는 `common-repo-tooling.yml` task-ledger job이 돌린다.

## 9. journal·CHANGELOG 조각과 접기 (2026-12-05 도입)

PR마다 `journal.md`·`resume.md`·`CHANGELOG.md` **맨 위**에 항목을 끼워 넣던 방식은 모든 PR이 같은 줄을
다퉈, 하나가 머지될 때마다 열린 PR 전부가 CONFLICTING이 되고 해소 push가 CI(~40분)를 다시 돌렸다.
그래서 PR은 정본을 고치지 않고 **자기 이름의 조각 파일**을 더한다(towncrier 방식).

### 9.1 조각 쓰기 (모든 PR — Claude·Codex 공통)

- journal: `docs/journal.d/<이름>.md`, 사용자 가시 변경이면 CHANGELOG: `changelog.d/<이름>.md`.
- `<이름>` = 브랜치 이름의 `/`를 `-`로 바꾼 것(예: `feat/x-y` → `feat-x-y.md`) 또는 task ID.
  `[A-Za-z0-9][A-Za-z0-9._-]*.md`. **PR마다 새 이름** — main에 이미 있는 조각은 고치지 않는다
  (접기 PR이 그 파일을 지우면 modify/delete 충돌이 나고, 고친 내용은 옛 머지 시각 자리에 접힌다).
  같은 브랜치로 후속 PR을 열면 `-<PR번호>`(또는 `-YYYYMMDD`)를 붙인다(`feat-x-y-1640.md`). 같은 PR 안에서는
  자기 조각을 얼마든지 고친다. CI fragments job의 `policy`가 main에 있는 조각의 수정을 거절한다.
- **상대 링크는 접혀 들어갈 정본 기준**으로 쓴다 — journal 조각은 `docs/journal.md` 기준(예: `tasks-rule.md`,
  `architecture/x.md`), CHANGELOG 조각은 저장소 루트 기준(`docs/...`). 접기는 본문을 바꾸지 않으므로 조각 자리에서는
  그 링크가 어긋나 보이는 것이 정상이다.
- 내용은 종전 정본 상단 항목과 같다: 첫 줄 `## YYYY-MM-DD — 제목`, `# ` 제목·충돌 마커·CRLF·BOM 금지,
  한 조각에 `## ` 항목 여러 개 가능. 형식은 CI fragments job의 `check`가 본다(로컬 `python ../kor-travel-common/tools/fragments.py --root . check`).
- pre-commit `kor-travel-map-journal-required`(common `tools/check_journal_update.py --staged`)는 `src/`·`tests/`
  변경 커밋에 그 커밋에서 **새로 만든**(`A`) 내용 있는 journal 조각을 요구한다. 이미 커밋된 조각을 고친 것·
  `journal.md` 직접 편집·archive shard 편집은 기록으로 치지 않는다(일회성 우회는 `BYPASS=1`).

### 9.2 접기 (어디서·언제·어떤 순서로)

- **docs 전용 PR에서만** 접는다: `git fetch origin main` 직후 **갓 받은 `origin/main`에서 브랜치를 새로 따고**
  `python ../kor-travel-common/tools/fragments.py --root . apply` → 커밋 → PR → 바로 머지(docs 전용 PR 규칙). 도구는 형제 checkout
  `../kor-travel-common`(CI workflow에 고정한 commit과 같은 ref)을 쓰고 설정은 `docs/fragments.toml`이다.
  **접기 브랜치에 main을 동기화 merge하지 않는다** — main이 움직였으면 브랜치를 버리고 새로 딴다. 도구는
  shallow clone, 더러운 작업 트리, 추적되지 않은 조각, 보호 브랜치(`main`), HEAD가 `--base`(기본 `origin/main`)와
  다른 상태에서 `apply`를 거절한다(갓 딴 브랜치에서 커밋 전에 실행한다).
- **접는 사람은 Claude**다(Codex는 접지 않는다 — 두 에이전트가 동시에 접으면 같은 조각을 두 번 지우려 다툰다).
  시작 전에 열린 접기 PR이 없는지 본다: `gh pr list --state open --search "fold journal fragments in:title"`.
  접기 PR 제목은 `docs: fold journal fragments (YYYY-MM-DD)`로 고정한다. main 직접 push·봇 커밋은 쓰지 않는다(ADR-021/038). 이 PR은
  정본과 조각 **삭제**만 바꾸고, 열린 PR은 **새 조각 추가**만 하므로 서로 충돌하지 않는다.
- 주기: 아무 때나(권장 주 1회 또는 조각이 10개를 넘을 때). 접지 않아도 정확성은 깨지지 않는다 —
  아직 접히지 않은 최신 기록은 조각에 있다(§9.4).
- **순서 = main에 들어온 순서**, 최신이 위: 기준 ref의 first-parent 이력에서 조각을 더한 커밋(머지 커밋 또는
  squash 커밋)의 순번. 커밋 시각·파일 이름·브랜치 커밋 시각은 쓰지 않는다. 같은 커밋이면 이름 순.
- 접은 결과가 220 KiB(225,280 bytes)를 넘으면 도구가 **아무것도 쓰지 않고** 거절한다 — §8대로 먼저
  `docs/archive/`로 분리한 뒤 다시 접는다. 대상 하나라도 실패하면 전부 쓰지 않는다.
- 조각 본문은 바이트 그대로 옮긴다(앞뒤 빈 줄만 정리). 조각 사이·기존 본문 앞에 빈 줄 하나.

### 9.3 resume.md는 PR마다 고치지 않는다

`resume.md`는 상태 문서("현재 상태·다음 한 작업")다. 그런데 PR마다 상단에 "브랜치·PR 상태·다음" 블록을 쌓아
journal의 복제가 됐고(같은 날 같은 내용이 두 번), 충돌의 절반이 여기서 났다. 조각을 하나 더 두지 않고 **PR별
갱신을 없앤다**:

- PR이 남긴 후속 단계는 journal 조각의 `- 다음:` 줄에 쓴다. 열린 후속 작업은 종전대로 `docs/tasks.md`.
- `resume.md`는 (1) 접기 PR에서 접힌 조각의 `다음:`을 보고 "현재 상태·다음 한 작업"을 다시 쓸 때,
  (2) 소유자 우선순위가 바뀔 때만 고친다. 옛 per-PR 블록은 옮기지 않는다(역사 이관 없음, §8 분리 대상).

### 9.4 읽기

최신 맥락 = **접히지 않은 조각 + 정본 상단**. `python ../kor-travel-common/tools/fragments.py --root . print journal`이
조각을 머지 순서로 보여 준다(쓰지 않음). 인수 에이전트의 "journal 최신 3건"은 이 출력 → `journal.md` 상단 순이다.

### 9.5 이행과 게이트

- CI `common-repo-tooling.yml` fragments job(kor-travel-common `fragments-check.yml`)이 PR·merge group에서
  `policy --base <base>`로 `merge-base(base, HEAD)..HEAD` diff를 보고 거절하는 것: `docs/journal.md`·`CHANGELOG.md`에
  **항목 제목 줄(`## `, 들여쓴 제목·setext 포함)을 더한 것**, main에 있는 조각의 수정(`M`·`T`), 접기 PR이 아닌
  PR의 조각 삭제(`D`). 모든 이벤트에서 `check`로 조각 형식도 본다. 규칙 정본은 common
  `docs/runbooks/repo-tooling.md` §2, 설정은 `docs/fragments.toml`(바꾸는 PR은 그 파일만 담는다).
- 예외는 둘뿐이다. **접기 PR** = 조각을 하나 이상 지우고 diff의 **모든** 경로가 두 정본·`docs/resume.md`·지운 조각뿐인
  PR(두 정본 모두). 지운 조각은 기준 시점의 가장 오래된 조각들이어야 하고, 정본은 그 조각을 머지 순서대로 접은
  결과와 같아야 한다(`verify_fold`). **§8 archive 분리 PR** = `docs/archive/journal-*.md`를 새로 더하고(`A`)
  `docs/journal.md`가 순감소하며, 정본에서 지운 줄이 모두 새 archive에 있는 PR(journal만, 정본에 더한 줄은
  재배치나 archive 인덱스 줄뿐). 그래서 접기 PR에는 다른 변경을 섞지 않는다.
- **옛 항목 정정**: 제목을 더하지 않는 본문 편집(오탈자·끊어진 링크 정정)은 아무 PR에서나 된다. 항목을 새로
  끼우거나 제목을 고쳐야 하면 조각으로 쓰거나 다음 접기 PR에 싣는다.
- **이미 열려 있던 PR**(2026-12-05 이전 착수)은 다음 main 동기화 때 정본에 더했던 항목을 자기 조각
  (`docs/journal.d/<브랜치>.md`, `changelog.d/<브랜치>.md`)으로 옮기고 정본·`resume.md` 편집을 되돌린다 —
  그러지 않으면 위 게이트가 빨갛다. 옛 per-PR resume 블록은 옮기지 않는다(`- 다음:` 줄 하나로 충분).
