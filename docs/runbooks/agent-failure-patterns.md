# agent-failure-patterns — 반복 실패 패턴과 회피·복구

본 repo에서 AI 에이전트가 **실제로 반복한** 실패와 그 회피/복구법. 모든 에이전트
(Claude/Codex/Antigravity) 공용 — 새 세션이 같은 함정을 다시 밟지 않게 한다.
출처: 세션 transcript + `MEMORY.md`(WSL venv, Playwright e2e) + PR 회고.

> 사용법: 게이트가 깨지거나 이상하면 먼저 여기서 증상을 찾는다. 각 항목은
> **증상 → 원인 → 회피/복구**.

## A. CI ↔ 로컬 괴리

### A1 — 로컬 mypy/pytest green인데 CI lint red

- **증상**: WSL에서 4 게이트 통과했는데 CI `lint`(mypy --strict)만 red.
- **원인**: WSL 테스트 venv에는 debug-ui 설치(`pip install -e packages/...`)로 들어온
  **전이 의존성**(`httpx`/`alembic` 등)이 깔려 있다. CI lint는 `pip install -e ".[dev]"`
  만 하므로, 메인 패키지가 TYPE_CHECKING-only로 쓰는 stub 패키지가 `[dev]`에 없으면
  로컬은 통과·CI는 실패. (PR#113에서 httpx를 `[dev]`에 추가해 해결.)
- **회피/복구**: 새 `TYPE_CHECKING` import를 추가하면 그 stub을 `[dev]` extra에도
  넣었는지 확인. lint 의심 시 로컬을 믿지 말고 `gh run view <id> --log-failed`로
  실제 step 확인. (`MEMORY.md` wsl-test-venv-masks-dev-extras.)

### A2 — 돌리지 않은 게이트 결과를 보고

- **증상**: "테스트 통과"라고 적었는데 실제로는 실행이 취소/뒤섞여 안 돌았음.
- **원인**: 한 메시지에서 병렬 tool 호출이 취소되거나 출력이 섞일 수 있다.
- **회피**: 검증 명령은 **한 번에 하나씩**, 결과를 실제로 읽고 나서 보고. 길거나
  불안하면 결과를 파일로 남겨 Read로 확인. **안 본 수치는 적지 않는다** — 커밋/PR
  본문 수치는 전부 실측만.

### A3 — 로컬과 CI의 Python 버전 차이

- **증상**: 로컬 green, CI `pytest (Python 3.12)`만 red. CI와 운영 이미지는 3.12 하나다(2026-12-22).
- **원인**: 로컬이 다른 버전이고 버전 한정 API를 썼다. 실제 사례(CI가 3.11도 돌던 때): `typing.Protocol.__protocol_attrs__`는
  **3.12+ 전용** — 3.11엔 없어 AttributeError.
- **회피**: 버전 비의존 코드. Protocol 멤버 열거가 필요하면 `__protocol_attrs__`
  대신 **명시 필드 집합**을 쓴다. 로컬 시험도 3.12로 돌린다.

### A4 — OpenAPI drift 게이트 red (debug-ui 라우터 변경)

- **증상**: 라우터/DTO 추가 후 CI `openapi-drift` red.
- **회피/복구**:
  `python packages/kor-travel-map-api/scripts/export_openapi.py --profile all`로
  `openapi.json`/`openapi.user.json`을 재생성 →
  `python packages/kor-travel-map-api/scripts/export_openapi.py --profile all --check`로
  EXIT=0 확인 → **재생성본을 NTFS로 복사**해 커밋. WSL에서 재생성했으면 그 파일을
  NTFS로 cp 해야 커밋에 들어간다.

## B. Git / worktree / 브랜치

### B1 — `sandbox/<agent>`에 직접 커밋해 버림

- **증상**: feature 브랜치를 안 만들고 작업 → 커밋이 `sandbox/<agent>`에 얹힘.
- **복구**(force-push 불필요): 커밋을 feature 브랜치로 옮기고 sandbox를 되돌린다.
  ```
  git branch feat/<topic>            # 현재 HEAD(커밋 포함)에 브랜치 생성
  git reset --hard origin/main       # sandbox/<agent>를 main으로 되돌림
  git switch feat/<topic>
  git push -u origin feat/<topic>
  ```
- **회피**: 작업 시작 시 `git switch -c feat/<topic> main` 먼저.

### B2 — WSL 미러가 main보다 뒤처짐

- **증상**: WSL `~/dev/kor-travel-map` HEAD가 머지된 main보다 옛 커밋.
- **복구**: `cd ~/dev/kor-travel-map && git fetch origin && git reset --hard
  origin/main`. WSL은 실행 샌드박스라 hard reset 안전(원본은 NTFS).

### B3 — 무관 파일이 커밋에 섞임

- **증상**: `claude.json` 등 세션 파일이 staged.
- **회피**: `git add`에 **관련 파일만 명시**(`git add -A` 지양). 커밋 전 `git status -sb`
  확인.

### B4 — WSL `git`이 worktree를 repo로 인식하지 못함

- **증상**: WSL에서 `git status` 실행 시 `.git/worktrees/...` 경로를 찾지 못하거나
  `fatal: not a git repository`가 나온다. 메시지에 `F:/dev/...` 같은 Windows 경로가
  섞여 있을 수 있다.
- **원인**: 과거 Windows Git 기준으로 만든 worktree의 `.git` 파일 또는
  `.git/worktrees/<name>/gitdir`가 Windows 경로를 가리킨다. 2026-06-28 이후 원칙은
  Linux/WSL `git` 실행이므로 이 포인터도 `/mnt/f/...` 경로여야 한다.
- **복구**: 추적 파일이 아니라 worktree metadata만 수정한다.
  ```
  sed -n '1p' .git
  sed -n '1p' /mnt/f/dev/kor-travel-map/.git/worktrees/<worktree-name>/gitdir
  ```
  `.git`은 `gitdir: /mnt/f/dev/kor-travel-map/.git/worktrees/<worktree-name>`,
  `gitdir` 파일은 `/mnt/f/dev/kor-travel-map-<agent>/.git` 형태로 고친 뒤
  `git status --short --branch`를 다시 확인한다.
- **원칙**: Windows `git.exe`로 우회하지 않는다. rebase/merge/commit/push도 WSL
  `git`으로 실행한다.

### B5 — worktree metadata 복구 중 diff 범위가 폭증함

- **증상**: `.git`이 존재하지 않는 `.git/worktrees/<name>`을 가리켜 `git status`가
  `fatal: not a git repository`로 실패한다. 임시로 `.git/worktrees/<name>`를 다시 만들거나
  `git --git-dir=... --work-tree=... status`를 쓰면 수백 개 파일이 변경된 것처럼 보인다.
- **원인**: worktree 전용 metadata와 index가 사라졌거나 branch/index 기준이 실제 작업 파일의
  누적 상태와 어긋난 것이다. 이 상태에서 `git read-tree HEAD`나 `git add -A`를 바로 실행하면
  현재 세션 변경뿐 아니라 이전 누적 변경·다른 작업의 산출물까지 한 PR에 섞일 수 있다.
- **회피**: 작업 시작·중간 저장·push 직전마다 먼저 Git 연결을 확인한다.
  ```bash
  sed -n '1p' .git
  git status -sb
  git worktree list --porcelain | sed -n '1,80p'
  ```
  `git status`가 깨졌으면 코드 수정을 멈추고 metadata 복구부터 한다. 복구 전에는
  `git add -A`, `git commit`, `git push`를 실행하지 않는다.
- **복구 순서**:
  1. `git --git-dir=<main.git> worktree repair <worktree>`를 먼저 시도한다.
  2. 실패하면 `.git`/`gitdir`/`commondir`만 Linux 경로로 고치고, 바로 staging하지 않는다.
  3. `git status -sb`, `git diff --stat`, `git diff --name-only`로 범위를 읽는다.
  4. 의도 범위가 섞였으면 관련 파일만 `git add <path...>`로 stage한다.
  5. 유실 위험이 더 크면 `codex/<topic>-save` 같은 **draft 보존 PR**을 먼저 만들고,
     본 PR에서 후속으로 범위를 정리한다.
- **보안 게이트**: emergency 보존 PR이어도 push 전에는 `*.local.md`/실제 `.env` staged 여부,
  일반 민감값 패턴 검사, 운영 정보 가림 검사(`python ../kor-travel-common/tools/check_prod_redaction.py --root .
  --patterns .prod-redaction-patterns --scope docs --staged`), prod-specific literal scan을 통과시킨다.

## C. 도메인 계약 (자연키 / 스키마 / upstream)

### C1 — 자연키에 `|` 사용 → make_feature_id 거부

- **증상**: `make_feature_id`/`make_source_record_key`가 `|` 포함 성분을 거부.
- **회피**: 자연키 구분자는 **`::`**(ADR-009). 예: `{slug}::{기관 코드}::{mng_no}`,
  `{alert_id}::{region}`. provider 라이브 테스트의 합성 키도 `::`.

### C2 — raw SQL에서 스키마 미한정

- **증상**: `relation "features" does not exist`.
- **원인**: 테이블은 스키마에 격리됨(ADR-008). raw SQL은 스키마 한정 필요:
  `feature.features`, `provider_sync.{source_records,source_links,provider_sync_state}`,
  `ops.{dedup_review_queue,import_jobs,feature_merge_history,feature_consistency_reports}`.
- **참고**: ORM(`FeatureRow`)은 스키마 인지하지만 `text()` 쿼리는 직접 써야 함.

### C3 — `source_role` / `status` CHECK 위반

- **증상**: `violates check constraint "ck_source_links_..."` 등.
- **회피**: `source_role`는 `primary/base_address/base_coordinate/enrichment/correction/
  duplicate_candidate/media/weather_context`만(‘secondary’ 없음). feature `status`는
  `draft/active/inactive/hidden/broken/deleted`. dedup queue status는
  `pending/accepted/rejected/merged/ignored`.

### C4 — upstream provider 필드 drift (본 lib 책임 아님)

- **증상**: provider 라이브러리 파싱 에러(예: krex `restAreaNm/serviceAreaName is
  required` — data.go.kr이 `entrpsNm`으로 rename).
- **분계(ADR-044)**: 데이터 정합성 1차 책임은 **각 provider 라이브러리**. 본 lib는
  신뢰·미러하고, 불일치 시 그 라이브러리를 고친다(필요 시 upstream PR) — 본 lib에
  방어 코드를 넣지 않는다. 로컬 체크아웃이 뒤처졌으면 `git -C F:\dev\python-<p>-api
  pull`부터.

### C5 — 증분(Step B)에서 snapshot prune 하면 오삭제

- **증상**: 증분 적재가 "사라진" record를 비활성화 → 멀쩡한 feature 삭제.
- **원인**: 증분은 전체 snapshot이 아니라 delta. Step A(bulk)만 prune한다. 폐업은
  Step C(closed)의 책임. 증분 loader는 upsert만.

## D. Python / 타입 / 테스트 함정

### D1 — `normalize_phone_number`는 무효 입력에 원본 반환

- **증상**: 쓰레기 전화번호가 `None`이 아니라 그대로 통과.
- **원인**: 정규화는 provenance 보존용이라 숫자 부족 시 원본을 돌려줌(None 아님).
- **회피**: 품질이 필요한 경로(enrichment)는 **자릿수≥9** 등 자체 검증 추가.

### D2 — `runtime_checkable` Protocol isinstance가 불안정

- **증상**: 모든 멤버 `hasattr`=True인데 `isinstance(obj, SomeProtocol)`=False.
- **원인**: Protocol이 `@property`와 일반 method를 섞어 선언 + 대상이 `__getattr__`
  동적 객체일 때 isinstance 결과가 신뢰 불가.
- **회피**: 변환 코드는 isinstance가 아니라 **attribute 접근**으로 duck-type. 테스트도
  isinstance 대신 대표 필드 접근으로.

### D3 — `Result.rowcount` mypy --strict 에러

- **증상**: `"Result[Any]" has no attribute "rowcount"`.
- **회피**: 코드베이스 컨벤션 — UPDATE/DELETE에 `RETURNING <id>` 붙이고
  `len(result.fetchall())`(또는 `bool(result.fetchall())`)로 영향 행 카운트.

### D4 — commit하는 테스트가 다른 테스트를 오염

- **증상**: 단독 실행은 green, 전체 실행 시 fail(예상 0건인데 이전 테스트가 남긴 행).
- **원인**: `migrated_session`은 rollback 격리지만, **CLI/엔진을 직접 만드는 테스트는
  commit**한다 → 행이 잔존.
- **회피**: commit하는 테스트는 teardown에서 관련 테이블 `TRUNCATE ... RESTART
  IDENTITY CASCADE`. 새 테이블 적재 시 TRUNCATE 목록에 **추가**(예: cursor 테스트면
  `provider_sync.provider_sync_state`도).

### D5 — ruff E501: CJK(한글) 폭

- **증상**: 한글 포함 라인이 100자 이하로 보이는데 E501.
- **회피**: 한글 라인은 더 짧게. 긴 type alias 주석은 추론에 맡겨 제거. 자동수정
  가능한 건 `ruff check --fix`(WSL) 후 NTFS로 동기.

### D6 — `from __future__ import annotations`와 forward-ref

- module-level 변수 주석도 PEP 563로 지연 평가되므로, 뒤에 정의된 타입을 따옴표 없이
  참조해도 된다(ruff UP037이 따옴표 제거 요구). 단 런타임에 그 주석을 evaluate하는
  코드가 없을 때만.

## E. 검증 우선순위 (요약)

1. 게이트는 **WSL에서 실제로** 돌린다(로컬 green ≠ CI, §A1).
2. 결과는 **읽고 나서** 보고한다(§A2).
3. 머지 전 CI **3 버전** green(§A3) + drift(§A4).
4. provider 데이터 이슈는 **그 provider 라이브러리**에서 고친다(§C4).

## F. Admin frontend 실행 함정 (WSL Node / Next.js / Playwright)

### F1 — WSL 셸에서 Windows `npm`을 잡음

- **증상**: "WSL에서 실행"했는데 프로세스가 `/mnt/c/Program Files/nodejs/npm` 또는
  Windows `node.exe`로 떠 있다. `next dev`가 Ready를 찍어도 WSL `ss -ltnp`에
  `:12705` listener가 없다.
- **원인**: 비대화 WSL 셸이 nvm을 source하지 않아 `node`는 없고 Windows `npm`만
  PATH에 남아 있다.
- **회피**: frontend 명령 전 반드시 확인한다.
  ```bash
  command -v node
  command -v npm
  ```
  두 경로 모두 `/home/.../.nvm/...` 같은 **WSL 경로**여야 한다.
  `/mnt/c/Program Files/nodejs/...`가 나오면 즉시 중단하고 WSL Node를 활성화한다.
  ```bash
  export NVM_DIR="$HOME/.nvm"
  . "$NVM_DIR/nvm.sh"
  nvm use 22.23.1
  hash -r
  command -v node npm
  ```

### F2 — Windows npm으로 만든 `node_modules` 때문에 Linux optional native package 누락

- **증상**: WSL Node로 `next build` 시 `Cannot find module
  '../lightningcss.linux-x64-gnu.node'` 또는 `@next/swc` 계열 Linux native binary
  누락 에러.
- **원인**: Windows npm 실행으로 `lightningcss-win32-x64-msvc` 같은 Windows optional
  dependency만 설치되어 있고, WSL/Linux optional dependency가 없다.
- **복구**: WSL Node가 활성화된 상태에서 install을 다시 수행한다.
  ```bash
  export NVM_DIR="$HOME/.nvm"
  . "$NVM_DIR/nvm.sh"
  nvm use 22.23.1
  npx --yes npm@12.2.3 ci --workspaces --include=optional
  npx --yes npm@12.2.3 -w packages/kor-travel-map-admin/frontend run build
  ```
  그래도 native package가 계속 꼬이면 ignored artifact인 `node_modules/`를 WSL에서
  지우고 WSL npm으로 다시 설치한다. Windows npm으로 frontend 서버를 실행하지 않는다.

### F3 — `npm run dev`의 hardcoded hostname과 `0.0.0.0` 요청 혼동

- **증상**: 사용자가 `0.0.0.0` 바인드를 요구했는데 `npm run dev` 기본 script
  (`--hostname 127.0.0.1`)를 그대로 실행한다.
- **회피**: `0.0.0.0`이 필요하면 script에 인자를 덧붙여 중복 hostname을 만들지 말고,
  WSL Node 활성화 후 Next.js를 명시적으로 실행한다.
  ```bash
  cd packages/kor-travel-map-admin/frontend
  npx next dev --port 12705 --hostname 0.0.0.0
  ```
  production 확인은 다음처럼 한다.
  ```bash
  npx next start --port 12705 --hostname 0.0.0.0
  ```

### F4 — `env PATH=...$PATH`가 Windows 경로 공백에서 깨짐

- **증상**: `env: ‘Files’: No such file or directory`.
- **원인**: `$PATH` 안의 `/mnt/c/Program Files/...`가 unquoted `env PATH=...$PATH`
  인자에서 공백 기준으로 쪼개진다.
- **회피**: Windows PATH를 섞지 말고 WSL 최소 PATH를 명시하거나, nvm을 source하는
  `bash -lc`를 사용한다.
  ```bash
  REPO="/mnt/f/dev/kor-travel-map-codex"  # 자기 에이전트 worktree 경로로 교체
  export REPO
  setsid -f bash -lc '
    cd "$REPO/packages/kor-travel-map-admin/frontend"
    export NVM_DIR="$HOME/.nvm"
    . "$NVM_DIR/nvm.sh"
    nvm use 22.23.1 >/dev/null
    exec npx next dev --port 12705 --hostname 0.0.0.0
  ' > "$REPO/.codex_tmp/kor-travel-map-admin-frontend.log" 2>&1
  ```

### F5 — workspace binary 위치 오판

- **증상**: `env: ‘./node_modules/.bin/next’: No such file or directory`.
- **원인**: npm workspace가 의존성을 루트 `node_modules`로 hoist한다. frontend
  패키지 내부 `node_modules/.bin/next`가 없을 수 있다.
- **회피**: frontend 디렉토리에서 `npx next ...`를 쓰거나, 루트 binary를 쓴다.
  ```bash
  cd packages/kor-travel-map-admin/frontend
  npx next dev --port 12705 --hostname 0.0.0.0
  # 또는
  "$(git rev-parse --show-toplevel)/node_modules/.bin/next" dev --port 12705 --hostname 0.0.0.0
  ```

### F6 — `.next/dev/lock` 권한 에러를 반복 재시도

- **증상**: `An IO error occurred while attempting to create and acquire the
  lockfile`, `Permission denied (os error 13)`.
- **원인**: 이전 Next dev/build artifact가 NTFS 위 `.next/dev/lock`에 남아 있거나
  Windows/WSL Node 실행이 섞였다.
- **복구**: 반복 재시도하지 말고 dev artifact를 먼저 지운다.
  ```bash
  rm -rf packages/kor-travel-map-admin/frontend/.next
  ```
  그 다음 WSL Node 확인(F1) → Linux optional dependency 확인(F2) → 서버 기동(F3).

### F7 — `pkill -f`가 자기 셸까지 죽임

- **증상**: `pkill -f 'next dev --port 12705'`를 포함한 명령 자체가 종료되고 이후
  명령이 실행되지 않는다.
- **원인**: `pkill -f`가 현재 shell command line까지 pattern match한다.
- **회피/복구**: 먼저 port listener PID를 확인하고 정확한 PID만 kill한다.
  ```bash
  ss -ltnp | rg ':(12701|12705)\b'
  kill <pid>
  ```
  또는 log/PID 파일을 남긴 경우 그 PID만 종료한다. broad `pkill -f`는 마지막
  수단으로만, 현재 명령줄에 같은 pattern이 들어가지 않게 분리해 실행한다.

### F8 — 백그라운드 서버 기동 후 검증 없이 보고

- **증상**: PID를 출력했지만 실제로 listener가 없거나 프로세스가 바로 종료됨.
- **회피**: 서버 기동 보고 전 항상 세 가지를 확인한다.
  ```bash
  ss -ltnp | rg ':(12701|12705)\b'
  curl -fsS http://127.0.0.1:12701/health
  curl -fsS -I http://127.0.0.1:12705/ | sed -n '1,8p'
  ```
  `Ready` 로그만 믿지 않는다. 실제 listener와 HTTP 200/health 응답을 확인한다.

### F9 — Playwright 실행 위치 혼동

- **증상**: WSL에서 `npm run e2e`/`npx playwright test`/`npx playwright install`을 실행하거나,
  n150 검증 가능 여부를 확인하지 않고 바로 Windows Playwright를 실행한다.
- **원인**: WSL은 backend/frontend 서버와 정적 검증을 실행하는 경계이고, Playwright 브라우저
  실행 경계가 아니다. 특히 지원되지 않는 WSL 배포판에서는 Chromium 설치 자체가 실패할 수 있다.
- **정본**: Playwright Chromium은 **WSL에서 실행하지 않는다.** n150 Linux에서 우선 실행한다.
  n150에서 실행할 수 없을 때만 Windows fallback을 쓴다.
  - WSL: backend `:12701`, frontend `:12705`.
  - n150 Linux: `cd packages/kor-travel-map-admin/frontend && npm run e2e`.
  - Windows fallback: `cd packages\kor-travel-map-admin\frontend; npm run e2e`.
  `playwright.config.ts`에는 `webServer`가 없으므로, fallback 전 WSL 서버가 이미 떠 있어야 한다.

### F10 — Windows stale Node가 `:12705`을 점유해 Playwright가 다른 서버를 봄

- **증상**: WSL에서 `curl http://127.0.0.1:12705/`는 200인데, Windows Playwright나
  Windows `curl.exe http://127.0.0.1:12705/`는 `Internal Server Error` 또는 이전
  빌드 화면을 본다. e2e가 `/`, `/etl`, `/features`에서 동시에 이상하게 실패한다.
- **원인**: 과거에 Windows Node(`C:\Program Files\nodejs\node.exe`)로 띄운 Next.js
  프로세스가 Windows `127.0.0.1:12705`을 직접 점유하고 있다. 이 경우 WSL
  `0.0.0.0:12705` 서버가 떠 있어도 Windows localhost-forwarding이 붙지 못한다.
- **확인**:
  ```bash
  cmd.exe /c "netstat -ano | findstr :12705"
  powershell.exe -NoProfile -Command "Get-Process -Id <PID> | Select-Object Id,ProcessName,Path"
  ```
  정상 forwarding이면 `ProcessName`이 `wslrelay`다. `node`이고 path가
  `C:\Program Files\nodejs\node.exe`면 stale Windows 서버다.
- **복구**:
  ```bash
  powershell.exe -NoProfile -Command "Stop-Process -Id <PID> -Force"
  # 그 다음 WSL에서 frontend를 다시 띄워 wslrelay를 새로 붙인다.
  ```
  이후 반드시 Windows에서 직접 확인한다.
  ```bash
  cmd.exe /c "curl.exe -sS -D - http://127.0.0.1:12705/ -o NUL"
  ```
  Windows `curl.exe`가 200을 보기 전에는 e2e를 돌리지 않는다.

### F11 — n150 UI image 시각/번들 검증 오판

- **증상**: n150 UI가 최신이라고 보고했는데 사용자는 이전 화면을 본다. 또는 Docker inspect의
  `Created`/`StartedAt` 시각을 보고 오전 빌드로 오해한다.
- **원인**:
  - Docker inspect 시각은 UTC다. 예를 들어 `2026-06-30T10:49:30Z`는
    `2026-06-30 19:49:30 KST`다.
  - image 생성 시각은 “그 시각까지의 작업만 포함”한다. 그 이후 작업은 UI rebuild/recreate 전까지
    반영되지 않는다.
  - Next standalone image의 `.next` 위치를 잘못 보면 marker grep이 false negative가 된다. 이 repo
    Docker image의 frontend bundle은 `/app/packages/kor-travel-map-admin/frontend/.next` 아래에 있다.
  - 비로그인 HTML(`/login`)이나 다른 public entrypoint만 확인하면 authenticated admin UI가 최신인지
    판단할 수 없다.
- **확인 절차**:
  ```bash
  # n150에서 UI 컨테이너/image 시각 확인. 출력 시 UTC와 KST를 함께 적는다.
  docker inspect -f '{{.Image}} {{.Created}} {{.State.StartedAt}}' <ui-container>
  docker image inspect -f '{{.Id}} {{.Created}} {{json .RepoTags}}' <ui-image>

  # image 내부 번들 marker 확인. /app/.next가 아니라 실제 frontend package 아래를 본다.
  docker exec <ui-container> sh -lc \
    'grep -R -q "적재 작업" /app/packages/kor-travel-map-admin/frontend/.next && echo marker=yes'
  ```
  public URL 검증은 반드시 로그인된 세션으로 사용자가 접속한 같은 origin을 연다. 캐시 혼동을 줄이기 위해
  `?_check=<timestamp>`를 붙이고, 서버 응답(HTML/JS asset)과 실제 브라우저 DOM을 둘 다 확인한다.
- **판정 기준**:
  - 컨테이너 image 생성 시각이 마지막 UI 변경 시각보다 이전이면 최신 반영이 아니다. UI를 rebuild/recreate한다.
  - image 내부 `.next`와 authenticated public DOM에 새 marker가 있으면 서버는 최신이다. 이 경우 사용자
    브라우저 캐시/서비스워커/탭 상태를 의심하되, 먼저 같은 URL에서 hard reload 또는 새 시크릿 창으로 재확인한다.
  - “최신”이라고 보고할 때는 `image_created_utc`, `image_created_kst`, `container_started_utc`,
    `container_started_kst`, 확인한 marker, 확인한 route를 함께 남긴다.

### F12 — 장시간 Live 실패 뒤 무조건 처음부터 재실행

- **증상**: 실데이터 clone·수십 개 Alembic revision·image build를 이미 통과했는데 UI seed나
  단일 assertion 실패만으로 전체 과정을 다시 실행해 시간과 n150 I/O를 반복 소모한다.
- **원인**: 하네스가 `EXIT`에서 성공·실패를 구분하지 않고 격리 DB/artifact를 즉시 삭제하거나,
  단계별 exact SHA·migration head·fixture identity를 기록하지 않아 재사용 가능성을 증명할
  수 없다.
- **회피**:
  - 각 단계 완료 시 exact code SHA, source DB 기준선, clone 이름, migration head, fixture
    identity와 checksum/row count를 기록한다.
  - 실패 시 API/UI process처럼 재기동 가능한 자원은 정리하고, 재개에 필요한 격리 DB·dump와
    명시적으로 허용한 redacted immutable checkpoint만 보존한다. 허용 checkpoint는 migration
    head·checksum·row count·fixture identity처럼 session/실데이터가 없는 요약으로 제한한다.
    prod DB를 checkpoint나 재개 대상으로 사용하지 않는다.
  - Playwright `storageState`(`admin-state.json` 포함), cookie, raw trace, 실데이터 screenshot,
    민감 로그, 임시 env·session secret은 재개 artifact로 보존하지 않고 성공·실패와 무관하게
    실행 직후 안전하게 폐기한다.
  - 실패 원인 수정이 선행 단계 결과에 영향을 주지 않고 보존 상태의 무결성이 확인되면
    실패한 단계부터 재개한다.
- **처음부터 다시 해야 하는 경우**: clone/artifact가 이미 삭제됐거나, code/data SHA가
  달라졌거나, 선행 migration·seed 자체가 실패 원인의 영향을 받았거나, 상태 무결성을
  증명할 수 없는 경우다. 추측으로 재사용하지 않는다.
- **종료·재사용 판정**:
  - 최종 Live 성공 뒤 API/UI process처럼 재기동 가능한 실행 자원은 정지하되, 격리 DB·dump·
    redacted immutable checkpoint는 PR 성공만으로 즉시 삭제하지 않는다. 인증 상태·raw browser
    artifact·민감 로그·임시 secret은 앞 절 규칙대로 즉시 폐기한다.
  - PR 머지 후 다음 task 착수 전에 migration head, schema/fixture 계약, 파괴적 실행 잔여물,
    code/API 호환성, 디스크 여유를 확인한다.
  - 다음 task가 안전하게 이어 쓸 수 있으면 resource 이름·head·fixture identity와 판정 근거를
    `docs/resume.md`/`docs/journal.md`에 기록해 보존한다. 호환되지 않거나 오염·용량 위험이
    있으면 그때 정확한 격리 DB·dump·process/container·redacted checkpoint만 명시적으로 정리한다.
  - 어느 경우든 prod 기준선·health가 변하지 않았음을 다시 확인한다.

### F13 — prod-derived env가 candidate API 대신 이전 endpoint를 가리킴

- **증상**: 격리 clone과 candidate API/UI를 띄웠는데 로그인은 성공하고 첫 admin API가
  `403`이 되거나, UI BFF 요청이 candidate API access log에 나타나지 않는다.
- **원인**: prod env를 복제하면서 UI의 `KOR_TRAVEL_MAP_API_INTERNAL_URL` 또는 API의 DB/port
  override를 빠뜨렸다. UI 로그인은 자체 인증이라 upstream 오결선을 검출하지 못한다.
- **회피/복구**:
  - 파괴적 요청 전에 컨테이너의 실제 env를 **값 비노출 boolean 비교**로 검사해 UI internal
    URL이 candidate API의 exact loopback port를, API DSN이 격리 clone port를 가리키는지
    확인한다.
  - API production profile의 fail-close 설정과 공유 admin proxy secret의 양쪽 존재·동일성,
    trusted proxy CIDR, UI 로그인 `200 + Set-Cookie`를 먼저 검증한다.
  - 오결선이면 write를 진행하지 않고 잘못 뜬 UI/API와 브라우저 artifact를 폐기한 뒤 해당
    컨테이너 설정 단계부터 재개한다. 로그·env·cookie의 실제 값은 출력하거나 보존하지 않는다.

## 명령 조정 계약 변경의 생성물 누락 (#668)

- 증상: 로컬 API 테스트 통과 후 CI frontend 생성 타입 drift 실패, 또는 migration head가 packaged graph에 없어 runtime readiness 실패.
- 원인: 새 migration/OpenAPI만 갱신하고 정본 파생 graph·admin TS·현행 head 오라클을 빠뜨렸다.
- 회피·복구: application migration graph generator와 admin gen:types를 함께 실행하고 graph/contract gate·gen:types:check·전체 프론트 타입을 확인한다. migration 후 KTM_WRITE_HEAD_SCHEMA=1로 head 오라클을 실제 DB에서 다시 뽑고, flag 없이 metadata 전체·단위/정적 검사를 확인한다. 봉인 baseline은 수정하지 않는다. 이 작업에서 graph negative1→18pass, 생성 TS drift 실패→검사 통과로 확인했다.

- #668 후속 실제 실패: 전체 PostGIS1650pass14skip1fail 중 head 오라클만 drift. generator 두 줄 수정 뒤 WSL metadata4·전체 단위/정적3658pass5skip을 확인했다.
