# 개발 환경 셋업 (Linux/WSL 실행 기준)

본 문서는 `kor-travel-map`(`kortravelmap`)을 PC에서 개발할 때 필요한 시스템
의존성과 셋업 순서를 정리한다. **Git/codegraph를 포함한 모든 개발 명령은 Linux
환경에서 실행한다.** Windows PC에서는 NTFS worktree를 보관 위치로 두더라도 WSL의
`/mnt/f/dev/kor-travel-map-<agent>` 경로에서 Linux `git`/`gh`/`codegraph`와 개발 도구를
실행한다는 정책(`AGENTS.md` §"개발 환경 정책 (Linux/WSL)", `SKILL.md`
§"개발 환경 (Linux/WSL)", `README.md` §"빠른 시작")을 전제로 한다.
Playwright e2e는 **WSL에서 실행하지 않는다.** n150 Linux 환경에서 우선 실행하고,
n150에서 실행할 수 없을 때만 Windows 호스트 브라우저를 fallback으로 사용한다. 형제 라이브러리
(`kor-travel-geo`/`python-kraddr-base`/`python-knps-api` 등)와 동일.

## 0. dev vs prod 구분 (기본 = dev)

**별도 지시가 없으면 dev 환경을 의미한다.** dev와 prod는 주소·포트·네트워크·기동 방식이
다르다.

| | dev (기본, 여기서 실행) | prod |
|---|---|---|
| 기동 | `npm run docker:up`; 사전 준비된 loopback DB smoke만 `npm run admin:stack` | `kor-travel-docker-manager`로 Docker 기동 |
| 주소 | **내부 `127.0.0.1`** | 공식 도메인(reverse proxy) — `docs/deploy.md` §프로덕션 도메인 |
| 포트 | **`12xxx` 고정 포트** (API `12701` · admin UI `12705` · Dagster `12702` · RustFS `12101`/`12105` · geo `12501`/`12505`) | reverse proxy 도메인 뒤 동일 host 포트 |
| Docker 네트워크 | **host 모드 기본** (`docker-compose.host.yml`) | docker-manager 정책 |
| 도메인 env | 사용 안 함(127.0.0.1) | gitignored `.env`/`.env.prod` (외부 노출 금지) |

### 고정 포트 + 내부 주소

dev는 `127.0.0.1`의 12xxx 고정 포트만 쓴다. 호스트 프로세스 stack(`run-admin-stack.sh`)의
bind host 기본도 `127.0.0.1`이다. Windows fallback Playwright e2e처럼 WSL 밖에서 접근해야 할 때만
`KOR_TRAVEL_MAP_API_BIND_HOST=0.0.0.0`(및 `_ADMIN_WEB_BIND_HOST`/`_DAGSTER_BIND_HOST`)로
명시 opt-in한다.

### Docker host 네트워크 (dev 기본)

`npm run docker:up`은 `docker-compose.host.yml`을 기본 적용해 컨테이너를 **host 네트워크
모드**로 띄운다. 컨테이너의 `127.0.0.1`이 호스트 loopback이라 서비스 간/공유 인프라
(kor-travel-geo, kor-travel-docker-manager의 PostGIS/RustFS) 접근이 모두
`127.0.0.1:<12xxx>`로 통일되고, 포트 매핑이 필요 없다. 브리지 네트워크로 되돌리려면:

```bash
KOR_TRAVEL_MAP_DOCKER_NETWORK=bridge npm run docker:up
```

host override는 bridge용 기본값(`dagster`, `rustfs:9000`)을 쓰지 않는다. 외부 공유 DB/infra는
standalone `npm run docker:up` 경로가 아니라 Docker Manager의 production permit flow만
사용한다. 외부 객체 저장소만 쓰는 local-dev 형상은 별도 object-store overlay 계약을 따른다.

### 이미 떠 있는 경우 — 포트 가드 (강제종료 안 물어보고 새 포트로 열지 않음)

`run-admin-stack.sh`/`docker-up.sh`는 기동 전 고정 포트를 점검한다(`scripts/preflight-ports.sh`).
**이미 사용 중이면 새 포트로 열지 않고**, prod 유무와 관계없이 **강제종료할지 사용자에게
묻는다**. 강제종료하지 않으면 **기동을 중지**한다(기존 서비스/prod 보존).

- 대화형(TTY): `[y/N]` 프롬프트. 기본 `N`(중지).
- 비대화형(CI/스크립트): 기본 **중지**. 강제종료하려면 `KOR_TRAVEL_MAP_FORCE_KILL_PORTS=1`.
- 명시적으로 고정 포트를 정리하려면 `npm run ports:stop`(강제종료) — `npm run ports:preflight`는
  점검+프롬프트만 한다.

### 0.1 일회성 DB 컨테이너 이름 규약

검증용으로 PostgreSQL 컨테이너를 손으로 띄울 때가 있다. **`ktm-` 접두어를 쓰지 마라.**

2026-08-17에 `ktm-tvn36-db`(:18736)를 정본 prod DB로 착각한 채 권한 감사를 돌려
**"runtime role의 write 권한이 0개"라는 틀린 결론**을 냈다(실제 94/84/82). 직접
원인은 `127.0.0.1:5432`만 보고 어느 컨테이너가 그 포트를 갖는지 확인하지 않은 것이지만,
**이름이 `ktm-`으로 시작하고 같은 이미지를 쓰는 컨테이너가 상시로 떠 있는 환경**이 그
실수를 쉽게 만들었다. `docker ps` 목록에서 `kor-travel-map-postgres`(당시 prod)와 나란히
보이면 구별이 안 된다. ADR-103 이후 prod map DB는 공용 instance `kor-travel-shared-postgres`
안에 있다 — 어느 instance가 정본인지는 컨테이너 이름이 아니라 실행 중인 Map API 컨테이너의
DSN으로 확인한다.

- 접두어는 **`tmp-`**를 쓴다. 목록에서 한눈에 갈린다.
- **`--rm`을 기본으로** 띄운다. 종료와 함께 사라진다.
- 며칠 남겨야 하면 이름에 **종료 예정일**을 넣는다(예: `tmp-tvn36-db-until-0820`).
- `restart` 정책은 `no`다. 다만 재부팅이 드물면 실질적인 수명 제한이 못 된다 —
  실제로 `restart=no`인 컨테이너가 **9일**을 버텼다.

prod 컨테이너 이름은 `AGENTS.md` §식별자가 정본이다. 그 목록에 없는 이름이
`docker ps`에 보이면 일회성이라는 뜻이어야 한다.

## 1. 권장 호스트

- Windows 11 + WSL2 Ubuntu 24.04
- WSL2 `.wslconfig` (`%UserProfile%\.wslconfig`):
  ```
  [wsl2]
  memory=12GB
  processors=8
  swap=8GB
  localhostForwarding=true
  ```
- Docker Desktop with WSL2 backend (Linux 컨테이너)

### 1.1 실행 위치 강제 규칙

2026-06-28 이후 PC 개발 세션의 실행 위치는 Git/codegraph를 포함해 WSL/Linux로 통일한다.

- `git`, `gh`, `codegraph`, `rg`, `sed`, `python`, `uv`, `pytest`, `ruff`, `mypy`,
  `npm`, `node`, `docker`, `docker compose`, `curl`, 문서/코드 수정 스크립트는 모두
  WSL/Linux에서 실행한다.
- Windows PowerShell/CMD는 n150을 사용할 수 없는 Playwright fallback처럼 명시된 예외에만
  사용한다. 일반 개발용 `git.exe`/Windows Node/npm은 사용하지 않는다.
- WSL 경로는 agent worktree의 NTFS 마운트 경로를 직접 사용한다. 예:
  `/mnt/f/dev/kor-travel-map-codex`.
- Playwright e2e는 **WSL에서 실행하지 않는다.** n150 Linux에서 먼저 실행하고,
  n150 접근/브라우저 실행이 불가할 때만 Windows 호스트 브라우저로 fallback한다.

### n150 CI-parity 게이트 — 마운트 지점은 반드시 `/workspace`

`kor-travel-map-t176-ci:latest` 이미지에는 **저장소 사본이 `/workspace`에 구워져 있다.**
다른 경로로 마운트하면 그 구운 사본이 `sys.path`에서 **이기고**, `src/kortravelmap/*`
import가 조용히 **이미지의 낡은 코드로 해소된다**. 테스트는 통과하지만 내 변경을 안 본다.

```bash
# 옳다 — 마운트가 구운 사본을 덮는다
docker run --rm -v /home/digitie/<dir>:/workspace -w /workspace \
  kor-travel-map-t176-ci:latest bash -lc "python -m pytest tests/unit -q"

# 틀렸다 — src/ import가 이미지의 /workspace/src로 간다
docker run --rm -v /home/digitie/<dir>:/w -w /w ...
```

**실측(2026-07-30)**: 같은 트리를 `/w`로 마운트하면 **2543 passed**,
`/workspace`로 마운트하면 **3053 passed**다. 차이 510건은 수집조차 되지 않았다 —
`packages/kor-travel-map-dagster/tests/*`가 `from kortravelmap.dto import AdminEvidence`에서
`ImportError`로 통째로 죽는데, 이미지의 `/workspace/src`가 그 DTO가 생기기 전 커밋이기
때문이다. `mypy --strict`도 173 → **196 files**로 늘어난다.

**증상이 "통과"라서 위험하다.** `/w` 실행은 실패가 아니라 조용한 축소 통과였다.
게이트 결과를 보고할 때 **통과 건수를 같이 적어** 이런 축소를 알아챌 수 있게 한다.

## 2. 파일 위치 정책

| 종류 | 위치 |
|------|------|
| 코드 보관 | NTFS — `F:\dev\kor-travel-map\` 또는 agent worktree |
| Git/Python/Node 실행 | WSL/Linux — `/mnt/f/dev/kor-travel-map-<agent>` |
| 데이터 (`data/`) | NTFS — `F:\dev\kor-travel-map\data\` (또는 별도 외장) |
| 산출물 (`artifacts/`) | NTFS (백업 자동 sync) |
| 테스트 실행/샌드박스 | 기본 WSL `/mnt/f/...`; ext4 복사는 성능·격리 필요 시에만 |

### 2.1 WSL 실행 정책

코드는 NTFS 드라이브(`F:\dev\kor-travel-map`)에 보관할 수 있지만, 실제 명령 실행은
WSL에서 `/mnt/f/dev/kor-travel-map-<agent>`를 현재 디렉토리로 잡고 수행한다.
브랜치 전환, 커밋, push 같은 Git 작업도 Windows `git.exe`가 아니라 Linux `git`으로
실행한다. PostGIS testcontainers, Docker compose, Python/Node 도구, GitHub CLI, 문서
수정 스크립트도 모두 WSL에서 실행한다.

agent별 worktree (`F:\dev\kor-travel-map-codex` / `F:\dev\kor-travel-map-claude` /
`F:\dev\kor-travel-map-antigravity`)에서도 동일하게 WSL 마운트 경로에서 git 브랜치를
운영하고 개발 도구를 실행한다.

### 2.2 NTFS → ext4 동기 (선택)

기본 테스트와 빌드는 `/mnt/f/dev/kor-travel-map-<agent>`에서 바로 실행한다. 대량
I/O 때문에 성능 격리나 완전한 Linux filesystem 재현이 필요할 때만 NTFS 변경분을 WSL
ext4 디렉토리에 동기화한다:

```bash
# WSL 셸에서 실행
rsync -a --delete \
  --exclude .git --exclude .venv \
  --exclude __pycache__ --exclude .mypy_cache --exclude .pytest_cache \
  --exclude data --exclude artifacts \
  /mnt/f/dev/kor-travel-map/ \
  ~/dev/kor-travel-map/
```

`data/`는 NTFS 보관 원본이고 `.git`은 worktree 메타데이터이므로 sync에서 제외한다.

### 2.3 `scripts/*.sh` 실행 셸

루트 `package.json`의 운영 스크립트(`docker:build`, `docker:up`, `docker:backup`,
`admin:stack`, `ports:preflight`, `ports:stop`)는 모두 `bash scripts/*.sh`를 호출한다. 이 파일들은
`#!/usr/bin/env bash`, `source`, Bash array, `BASH_SOURCE`를 전제로 하므로
Windows PowerShell에서 `.sh` 파일을 직접 실행하지 않는다.

표준 실행 위치:

- **WSL 셸**: 권장 경로. Docker Desktop WSL2 backend, WSL Node/npm, Linux optional
  dependency와 가장 잘 맞는다.
- **Git Bash**: 일반 개발 경로가 아니다. WSL 장애 조사처럼 사람이 명시적으로 선택한
  보조 경로에서만 사용한다.
- **PowerShell**: n150을 사용할 수 없는 Playwright fallback처럼 Windows에서 실행해야 하는
  명령만 사용한다. Docker/admin stack 스크립트는 PowerShell에서 직접 호출하지 말고 WSL
  셸에서 실행한다.

예:

```bash
# WSL 셸
cd /mnt/f/dev/kor-travel-map-codex
npm run docker:build
```

```powershell
# PowerShell에서 WSL 셸로 넘길 때
wsl bash -lc "cd /mnt/f/dev/kor-travel-map-codex && npm run docker:build"
```

## 3. 초기 셋업 (코드 작성 단계 진입 시)

```bash
# 1) WSL에서 NTFS 마운트 개발 디렉토리에 메인 repo 클론
cd /mnt/f/dev
git clone https://github.com/digitie/kor-travel-map.git
cd kor-travel-map

# 2) 시스템 의존성 셋업 (GeoPandas/loaders용)
sudo apt update
sudo apt install -y \
  build-essential \
  libpq-dev \
  libgdal-dev gdal-bin \
  libgeos-dev libproj-dev libspatialindex-dev \
  python3-dev

# 4) WSL에서 가상환경 셋업 (uv 권장)
curl -LsSf https://astral.sh/uv/install.sh | sh
uv venv --python 3.11
source .venv/bin/activate
uv pip install -e ".[dev,api,geo,providers]"

# 시스템 GDAL과 Python GDAL 버전 매치
uv pip install "gdal==$(gdal-config --version)"

# .env
cp .env.example .env
$EDITOR .env
cp packages/kor-travel-map-api/.env.example packages/kor-travel-map-api/.env
$EDITOR packages/kor-travel-map-api/.env

# data 링크
ln -s /mnt/f/dev/kor-travel-map/data data

# virgin dedicated DB application role bootstrap→metadata DB/permit→`alembic upgrade head`
# 연속 one-shot — 한 번만 실행.
# normal restart에는 실행하지 않고, production API는 blank DB를 스스로 upgrade하지 않는다.
# 퇴역 lineage(`0200`~`0236`)를 가리키는 DB는 이 이미지가 해석하지 못한다 — 새로 만든다.
docker compose -f docker-compose.yml -f docker-compose.host.yml \
  --profile fresh-init run --rm db-application-schema-fresh

# Docker full stack은 workstation local-dev profile을 명시한다. production profile은
# Docker Manager가 소유한다.
KOR_TRAVEL_MAP_API_PROFILE=local-dev docker compose \
  -f docker-compose.yml -f docker-compose.host.yml \
  up -d

# 단위 테스트 (DB 불필요)
pytest tests/unit -q

# 통합 테스트 (DB 필요)
pytest tests/integration -q
```

위 fresh/normal 명령은 workstation 기본인 host topology다. bridge를 쓸 때만
`KOR_TRAVEL_MAP_DOCKER_NETWORK=bridge`를 명시하고 DB DSN authority를 전부
`postgres:5432`로 맞춘 뒤 `docker-compose.host.yml`을 제외한다. host와 bridge authority가
섞인 credential bundle은 DB writer 실행 전에 거부된다.

## 4. PostgreSQL 및 RustFS 인프라 설정

kor-travel-map 에서 rustfs, postgresql 등 인프라는 kor-travel-geo가 아니라 어딘가에서 잘 동작하는 db, bucket 에 접속하여 활용하며, 그러기 위해서는 설정을 이 프로젝트에 잘 저장해두고 써야 합니다.

## 5. 스키마 초기화

schema·extension·database `search_path`를 수동 DDL로 만들지 않는다. 이런 residue가 있으면
virgin `300` preflight가 mutation 전에 의도적으로 거부한다. 새 local dedicated DB는 위 §3의
`fresh-init` 연속 one-shot만 사용한다. 이 경로가 application role, metadata DB/identity permit,
`feature`/`provider_sync`/`ops` schema, `x_extension` extension과 restricted `300` root를 한
Compose env snapshot으로 만든다. production은 Docker Manager controlled transaction만 쓴다.

## 6. IDE / 편집기

- VS Code + Remote-WSL extension 권장
- `python.defaultInterpreterPath = .venv/bin/python`
- `editor.formatOnSave = true` + ruff
- mypy strict이 IDE에 통합되어 있어야 즉시 피드백.

## 7. provider 라이브러리 로컬 개발 + 로컬 우선 조회 (ADR-044)

모든 형제 `python-*-api` provider 라이브러리 + `maplibre-vworld-react`는 본 repo의
**형제로 `~/dev/` (NTFS: `F:\dev\`) 아래 로컬 체크아웃**되어 있다:

```
~/dev/   (= F:\dev\)
├── kor-travel-map/          # 본 repo
├── python-kma-api/             # 기상청 (단기/초단기/중기/특보)
├── python-opinet-api/          # 한국석유공사 유가
├── python-krex-api/            # 한국도로공사 휴게소
├── python-datagokr-api/        # data.go.kr 표준데이터 (축제 등)
├── python-visitkorea-api/      # VisitKorea TourAPI
├── python-knps-api/            # 국립공원공단
├── python-krheritage-api/      # 국가유산청
├── python-mois-api/            # 행정안전부 인허가
├── python-airkorea-api/ python-krforest-api/ python-khoa-api/ …
├── kor-travel-geo/  python-kraddr-base/   # 주소/지오코딩
└── maplibre-vworld-react/      # frontend VWorld 지도 모델
```

**조회 룰 (ADR-044)**: provider client·model·codes·스펙 확인은 **로컬을 먼저**
(`Glob`/`Read` on `F:\dev\python-*-api/src/...`). GitHub 원격 fetch는 로컬에
없을 때만 fallback — GitHub 404/private는 "미존재" 근거가 아니다. **데이터
정합성(코드/필드/단위 의미)의 1차 책임은 각 provider 라이브러리** — 본 lib는
신뢰·미러하고 불일치 시 그 라이브러리 기준으로 정렬(+필요 시 upstream PR).

git URL + commit sha 핀 + 동시 개발(editable install):

```bash
# 예: opinet 동시 개발
cd ~/dev/kor-travel-map
uv pip install -e ../python-opinet-api
```

`-e`는 editable install. 작업이 끝나면 commit sha로 다시 핀 (`pyproject.toml`
`providers` extra). 로컬 체크아웃은 stale 가능 → 조회 전 `git pull` 권장.

## 8. 단위 vs 통합 테스트 분리

```bash
# 단위만 (DB 불필요, 빠름)
pytest tests/unit -q

# 통합 (testcontainers 사용 — Docker 필요)
pytest tests/integration -q

# fixture replay (외부 API 호출 없음)
pytest tests/fixtures -q

# 전체
pytest -q

# 느린 테스트만 (nightly용)
pytest -m slow -q
```

### 8.1 디버그 UI Playwright e2e — **WSL 금지, n150 우선, Windows fallback**

debug UI(`packages/kor-travel-map-admin`)의 Playwright e2e는 **WSL에서 실행하지 않는다.**
브라우저 실행은 n150 Linux 환경이 1순위다. n150에서 브라우저 실행·접속·권한 문제로
검증할 수 없을 때만 Windows 호스트 브라우저를 2순위 fallback으로 사용한다.

| 구성요소 | 실행 위치 | 명령 |
|----------|-----------|------|
| backend (FastAPI) | **WSL `/mnt/f` worktree** | `npm run admin:stack` (scoped API env 필수, root 직접 uvicorn 금지) |
| frontend (Next.js) | **WSL `/mnt/f` worktree** | `npm run start` (`next start :12705`) |
| **Playwright (chromium)** | **n150 Linux 우선** | `cd packages/kor-travel-map-admin/frontend && npm run e2e` |
| **Playwright fallback** | **Windows만** | `cd packages\kor-travel-map-admin\frontend; npm run e2e` |

WSL은 backend/frontend 서버, 타입체크, lint, Vitest, build를 실행하는 곳이지 Playwright
브라우저를 띄우는 곳이 아니다. WSL에서 `npm run e2e`, `npm run e2e:mocked`,
`npm run e2e:live`, `npx playwright test`, `npx playwright install`을 실행하지 않는다.

Frontend 실행(`npm run dev`/`npm run start`)은 Linux/WSL 고정이다. Windows fallback에서는
frontend 서버를 띄우지 않고, e2e 검증용 Playwright만 실행한다.
실행 전 WSL 셸에서 `which node`/`which npm`이 `/home/.../.nvm/...` 같은 WSL 경로를
가리키는지 확인한다. `/mnt/c/Program Files/nodejs/...`가 나오면 Windows Node가
섞인 상태라 Linux optional native dependency(`@next/swc`, `lightningcss` 등)가
틀어질 수 있으므로 WSL nvm Node를 먼저 활성화한다.

Windows fallback에서는 WSL2 `localhostForwarding=true`로 Windows의
`http://127.0.0.1:12705` / `:12701` 요청이 WSL 서버에 도달한다.
`playwright.config.ts`는 `webServer`를 두지 않으므로 서버 2개는 미리 WSL에 떠 있어야 한다.
단, Windows에서 과거에 띄운 Node 서버가 `127.0.0.1:12705`을 점유하고 있으면
Playwright가 WSL 서버가 아니라 stale Windows 서버를 본다. e2e 전 Windows에서
`netstat -ano | findstr :12705` → `Get-Process -Id <PID>`로 `ProcessName`이
`wslrelay`인지 확인한다. `node`(`C:\Program Files\nodejs\node.exe`)면 해당 PID를
종료하고 WSL frontend를 다시 띄운다.

> **왜 n150 우선인가**: 운영 UI에 가까운 Linux 브라우저 환경에서 e2e를 먼저 검증해
> Windows-only dependency와 localhost forwarding 착시를 줄인다. WSL은 개발 서버/정적
> 검증 경계로만 쓰고, Windows 실행은 n150에서 실행할 수 없을 때의 보조 검증 경로다.

#### 8.1.1 n150에서 live e2e 표준 실행 경로 — **고정 Playwright executor**

n150 호스트의 브라우저 공유 라이브러리·host npm·host Chromium 설치 상태를 실행 계약으로
사용하지 않는다. C7은 다음 공식 image digest를 base로 하는 저장소 전용 executor를 exact
Git commit으로 build하고, tag가 아닌 최종 image ID를 runner env로 넘긴다.

```bash
git rev-parse HEAD
git status --porcelain=v1
scripts/build-c7-playwright-image.sh
```

base는
`mcr.microsoft.com/playwright:v1.64.1-noble@sha256:47b510dd9230bf0b9bfc9b20102241e577ea7a99334ab4c3ca19f19770e9b8ea`
로 고정한다. 최종 C7은 임의 `docker run`이나 host `npm` 명령으로 실행하지 않고
build도 ignored/untracked file이 들어갈 수 없는 exact Git archive script로만 수행한다.
[`run-c7-prod-live-e2e.sh`](../scripts/run-c7-prod-live-e2e.sh)는 핀된 SHA의 평범한 `git archive`
체크아웃에서 호출한다(ADR-102 결정 6 — root 소유 snapshot·host attestation·Manager manifest/journal은
걷어냈다). runner는 origin·compose runtime 일곱·cursor secret 위생·Map image revision·executor
image label(`scripts/lib/c7_prod_runtime.py`), Alembic head/check와 UI login을 read-only로 검증한
뒤에만 상태 journal과 파괴적 spec을 시작한다. 실제 env는 gitignore된 local runbook에만 두며
셸이나 로그에 값을 출력하지 않는다. n150 재핀 사이클 스크립트는 `scripts/n150/`이 정본이다.

sudo 권한은 실행 직전 `sudo -n true`로 다시 확인한다. 접속 자체가 실패한 결과를 passwordless sudo
부재로 해석하지 않는다. C7 실행·복구·evidence 절차는
[`C7 production live E2E 실행·복구`](runbooks/c7-prod-live-e2e.md)가 정본이다.

#### 8.1.2 mocked e2e 전체 suite — CI job `admin mocked e2e`와 로컬 재현

mocked(route-intercepted) e2e(`playwright.config.ts`, `e2e/**` 중 `live/` 제외)는 2026-12-18부터
CI가 **실행**한다(`frontend.yml`). 그 전에는 `e2e:list` 로드 검사만 돌아 spec이 화면 변경을 따라가지
못한 채 묵었다(#1686에서 327개 중 92개 실패 정리).

- **job 셋**(ci.yml integration 판정과 같은 모양): `mocked e2e 범위 판정`
  (`scripts/ci_mocked_e2e_scope.py scope`) → `admin mocked e2e run`(관련 경로가 바뀐 PR과 모든
  push에서만) → **`admin mocked e2e`**(판정 job, 언제나 check를 낸다 — 건너뛴 PR에서도 성공으로
  보고하므로 required check로 넣어도 사라지지 않는다). 관련 경로는 admin frontend 전체·
  `map-marker-react`·`openapi.json`·루트 npm 입력·frontend 이미지 빌드 입력·이 실행 스크립트다
  (목록 정본은 스크립트, 누락은 `tests/unit/test_ci_mocked_e2e_scope.py`가 Dockerfile COPY에서
  거꾸로 잡는다).
- **실행**: `scripts/ci-mocked-e2e.sh`가 Playwright 공식 이미지(`@playwright/test`와 같은 판,
  digest 고정 — 판이 어긋나면 시작 전에 실패) 안에서 exact Node(frontend 이미지와 같은 node
  digest에서 꺼낸 바이너리)로 저장소 checkpoint runner(`npm run e2e:mocked:checkpoint -- D`)를 돈다.
  runner는 exact HEAD를 `git archive`해 frontend 이미지를 빌드하고 `--internal` 네트워크의
  read-only 컨테이너로 띄운 뒤 build-info revision·source digest를 대조한다. 브라우저는 그
  origin만 직접 열고 다른 HTTP/WS는 deny proxy로 간다 — 접근이 1회라도 있으면 실패다.
- **판정**(`e2e/mocked-failure-reporter.ts` ↔ `e2e/mocked-failure-manifest.json`): 새 실패, 새
  flaky(CI는 retry 1회 — 재시도에서 통과해도 manifest에 없으면 실패), 새 skip, manifest의 known
  failure가 이제 통과(stale), 시험 개수·인벤토리 SHA-256 불일치 중 하나라도 있으면 실패다.
  **시험을 추가·삭제·개명한 PR은 manifest의 `discoveredTests`·`testInventorySha256`을 함께
  갱신해야 한다** — 실패 시 올라가는 `mocked-failure-report.json`의 `discoveredTests`·
  `observedTestInventorySha256` 값을 확인해 옮긴다(실패·flaky가 0인지 먼저 본다).
- **산출물**: 실패하면 HTML report(`report/`)·trace·screenshot(`test-results/`)·
  `mocked-failure-report.json`을 artifact `admin-mocked-e2e-<attempt>`로 올린다. trace는
  `npx playwright show-trace <zip>`, report는 `npx playwright show-report <dir>`로 본다.
- **시간**: 아래 로컬 실측 참고. 샤딩하지 않는다 — reporter가 suite 전체 인벤토리를 한 번에
  대조하는 설계라 샤드마다 판정할 수 없다.

로컬 재현(CI와 같은 스크립트·같은 이미지). runner가 clean exact-HEAD git checkout을 요구하므로
Windows worktree(`.git`이 Windows 경로)가 아니라 **Linux/WSL native fs clean clone**에서 돈다.
브라우저는 Playwright 컨테이너 안에서 뜬다(§8.1의 "WSL에서 Playwright 금지"는 호스트 브라우저
얘기다).

```bash
git clone --branch <branch> --single-branch https://github.com/digitie/kor-travel-map.git ~/ktm-mocked
cd ~/ktm-mocked
MOCKED_E2E_ARTIFACT_DIR=$HOME/ktm-mocked-artifacts bash scripts/ci-mocked-e2e.sh
# 선택: MOCKED_E2E_WORKERS(기본 4), MOCKED_E2E_NPM_CACHE(기본 ~/.npm), MOCKED_E2E_PORT(기본 12795)
```

`scripts/verify-all-gates.sh`는 이 suite를 돌리지 않는다(dirty 작업본 사본에서 돌아 runner 전제를
만들 수 없다) — mocked e2e를 건드린 변경은 위 명령으로 따로 확인한다.

### 8.2 디버그 UI 서버 기동 실패 시 1회 점검표

같은 명령을 여러 번 재시도하지 말고 아래 순서로 확인한다. 반복 실패 패턴과 복구법은
`docs/runbooks/agent-failure-patterns.md` §F가 정본이다.

1. WSL Node 확인:
   ```bash
   command -v node
   command -v npm
   ```
   `/mnt/c/Program Files/nodejs/...`가 나오면 Windows Node가 섞인 상태다.
   `~/.nvm/nvm.sh`를 source하고 WSL Node를 활성화한다.
2. Linux optional dependency 확인:
   ```bash
   npx --yes npm@12.0.1 ci --workspaces --include=optional
   npx --yes npm@12.0.1 run verify:npm-tree
   npx --yes npm@12.0.1 run verify:next-sharp
   ```
3. Next lockfile 권한 에러가 있으면 `.next`를 지운다:
   ```bash
   rm -rf packages/kor-travel-map-admin/frontend/.next
   ```
4. `0.0.0.0` 바인드가 필요하면 hardcoded `npm run dev` script 대신 명시 실행:
   ```bash
   cd packages/kor-travel-map-admin/frontend
   npx next dev --port 12705 --hostname 0.0.0.0
   ```
5. 백그라운드 실행 시에는 `setsid -f bash -lc '... nvm use ... exec npx next ...'`
   형태를 사용하고, unquoted `env PATH=...$PATH`를 쓰지 않는다.
6. 성공 보고 전 검증:
   ```bash
   ss -ltnp | rg ':(12701|12705)\b'
   curl -fsS http://127.0.0.1:12701/debug/health
   curl -fsS -I http://127.0.0.1:12705/ | sed -n '1,8p'
   ```

## 9. lint / type

Sprint 5부터 local commit에는 `.pre-commit-config.yaml`을 사용한다. hook 설치도
Linux/WSL `git` 기준으로 실행한다. WSL `/mnt/f/...` 경로에서 worktree를 repo로
인식하지 못하면 `.git` 파일과 worktree metadata가 Windows 경로(`F:/...`)를 가리키는지
먼저 확인하고 `/mnt/f/...` 경로로 고친다.

WSL 셸에서 pre-commit CLI가 보이는 상태로 다음을 한 번 실행한다.

```bash
pre-commit install
```

hook은 staged `src/` 또는 `tests/` 계열 변경에 대해 journal 조각(`docs/journal.d/*.md`, `docs/tasks-rule.md` §9) 추가를 요구하고,
Python 코드 변경 시 `ruff format --check`, `mypy --strict`, `lint-imports`를 실행한다.
의도적으로 journal gate를 한 번 우회할 때만 다음처럼 명시한다.

```bash
BYPASS=1 git commit -m "..."
```

staged 파일 기준으로 hook을 수동 검증할 때는 다음을 사용한다.

```bash
pre-commit run
```

WSL에서 hook 내부 static gate만 검증할 때는 repo-local runner를 직접 호출한다.

```bash
bash scripts/run-precommit-check.sh ruff-format tests/unit/test_pre_commit_config.py
bash scripts/run-precommit-check.sh mypy
bash scripts/run-precommit-check.sh lint-imports
```

현재 main 전체는 아직 `pre-commit run --all-files`의 ruff format 기준으로 정리된 상태가
아니므로, all-files 리포맷은 별도 PR로만 진행한다. `T-202` hook은 충돌을 줄이기 위해
commit에 포함된 Python 파일만 format check한다.

개별 명령은 다음과 같다.

```bash
ruff check .                    # 코드 스타일 + 일부 오류
ruff format .                   # 포매팅
mypy --strict src/kortravelmap    # 타입
lint-imports                    # 의존 계층 검증
```

위 네 가지가 모두 통과해야 PR commit 가능.

## 10. troubleshooting

### 10.1 `psycopg2` import 에러

`psycopg`(v3)와 다름. `pyproject.toml`은 `psycopg[binary,pool]>=3.2`만 사용.
v2(`psycopg2`) 의존성이 들어왔다면 제거.

### 10.2 `function st_makepoint(...) does not exist`

PostGIS extension이 `x_extension` schema에 있는데 `search_path`에 없는 경우.
DSN에 `?options=-csearch_path=public,x_extension` 추가 또는 session에서
`SET search_path` 실행.

### 10.3 testcontainers Docker 권한

Linux에서 `docker.sock` 권한 필요:
```bash
sudo usermod -aG docker $USER
newgrp docker
```

### 10.4 NTFS data 접근 느림

`/mnt/f/...`은 9p 프로토콜이라 random IO가 매우 느리다. 대용량 SHP는 NTFS에
두되, 처리 중간 cache는 ext4 `/tmp`로.

### 10.5 GeoPandas + GDAL 버전 불일치

```bash
gdal-config --version           # 시스템 GDAL
uv pip show gdal                # Python GDAL
# 두 버전이 다르면 segfault. uv pip install "gdal==$(gdal-config --version)"
```

## 10.6 npm 취약점 게이트가 dev 의존성에서 막힐 때

CI는 두 단계를 **둘 다 막는다**(2026-10-27부터).

- `npm high 취약점 gate (배포 의존성)`: `npm run audit:high` = `npm audit --audit-level=high --omit=dev`.
- `npm high 취약점 gate (dev 포함)`: `npm run audit:dev` = `npm audit --audit-level=high`.

dev 포함 게이트는 2026-08-07부터 `|| true`로 비차단이었다. 당시 `@redocly/openapi-core` 1.34.x가
[GHSA-5p4m-2wfm-xmqj](https://github.com/advisories/GHSA-5p4m-2wfm-xmqj)(`js-yaml` quadratic CPU,
CVE-2026-59870)에 걸렸고, 1.x 패치가 없었으며 2.x override는 `openapi-typescript`의 타입 생성을
깼다. 그 뒤 보안 패치된 1.34.22가 나왔고, 루트 `overrides`가 그것으로 고정한다
([2026-10-24 정합](npm-security-alignment-2026-10-24.md)). 전체 트리 audit이 0건이 되어 비차단으로 둘
이유가 없어졌다.

새 dev advisory로 이 단계가 빨개지면 의도한 동작이다. 대응 순서:

1. 패치 릴리스가 있으면 lockfile·`overrides`로 소비한다(배포 의존성과 같은 절차).
2. 패치가 없고 dev 전용 도구에만 닿으면, 원인·영향 범위·다시 조일 조건을 이 절에 적은 PR에서
   `audit:dev`만 한시적으로 완화한다. 테스트(`tests/unit/test_frontend_dependency_security.py`)가
   `audit:*` 스크립트의 `|| true`를 거부하므로 완화는 그 단언과 함께 리뷰를 받는다.

### 현재 한시 완화 — GHSA-fc5q-39xc-vjpf (2026-11-18부터)

- **원인**: [GHSA-fc5q-39xc-vjpf](https://github.com/advisories/GHSA-fc5q-39xc-vjpf)(picomatch ReDoS,
  high)의 영향 범위가 2026-11-17T15:56Z에 `<= 4.0.7`로 넓어졌다. 4.0.7이 최신 릴리스라 패치가 없다.
  그 시각부터 main과 모든 PR에서 dev 포함 단계가 빨갰다(위 2번에 해당).
- **범위**: picomatch는 dev 도구로만 트리에 들어온다 — `vite`·`vitest`·`tinyglobby`(`fdir`)·
  `@next/eslint-plugin-next`(`fast-glob`→`micromatch`)·`@typescript-eslint/typescript-estree`.
  `npm audit --json`(2026-11-18)의 high 이상 근원 advisory는 이것 하나다(그 밖은 `minimatch`
  GHSA-g3hv-75wg-m249 moderate — 문턱 아래). 배포 의존성 게이트 `audit:high`는 0건이고 **그대로 막는다**.
- **방식**: `audit:dev`·`audit:high` 스크립트는 바꾸지 않았다(`|| true` 없음). CI 스텝
  `npm high 취약점 gate (dev 포함)`과 `scripts/verify-all-gates.sh`만 `npm run audit:dev:known`
  (`scripts/audit-dev-known-advisories.mjs`)으로 돈다. 같은 `npm audit --audit-level=high`를 `--json`으로
  돌려 high·critical **근원 advisory**가 모두 완화 목록(지금은 이 하나)에 있을 때만 통과하고, 다른
  advisory가 하나라도 high 이상이면 지금도 빨갛다. audit 결과를 읽지 못해도 실패다.
  `tests/unit/test_frontend_dependency_security.py`가 목록이 정확히 이 advisory 하나인지와, 목록 밖
  high·critical을 막는지(일부러 빨갛게 만든 입력)를 확인한다.
- **다시 조일 조건**: 패치된 picomatch 릴리스가 나와 lockfile·`overrides`로 소비되면, 두 자리(CI 스텝·
  `verify-all-gates.sh`)를 `npm run audit:dev`로 되돌리고 `audit:dev:known`·검사 스크립트·테스트의 예외
  블록을 지운다. advisory가 철회돼도 같다.

## 10.7 geo live 테스트가 "public API key 거부"로 실패할 때

`tests/integration/test_dedup_with_kraddr_geo_live.py`는 실제 kor-travel-geo를 호출한다.
막히는 지점이 셋이고 셋 다 헷갈리게 생겼다 — 2026-08-08에 전부 밟았다.

**① 키는 VWorld 키가 아니다.** `.env.example`의
`KOR_TRAVEL_GEO_API_KEY=$NEXT_PUBLIC_VWORLD_API_KEY` 주석은 낡았다. 두 키는 방향이 다르다:

    Map ──[Map public API key]──▶ geo ──[VWorld key]──▶ VWorld
          geo가 소비자별로 발급          네 곳이 공유(확인됨)

VWorld 키는 `python-vworld-api/.env` · `kor-travel-map/.env`(2개) · geo 컨테이너
`KTG_VWORLD_API_KEY`가 **전부 동일**하다. 하지만 그것으로 geo에 인증하면 거부된다.

**② 키 정본은 n150 `~/.secrets/kor-travel-map-public-api-key`(600)다.**
평문은 채팅·로그·저장소에 남기지 않는다. geo의 `ops.public_api_keys`는 `key_hash`와
`key_hint`만 저장하므로 **분실 시 복구 불가, 재발급만 가능**하다. 발급 현황 확인:

```bash
ssh n150 'docker exec kor-travel-geo-postgres psql -U addr -d kor_travel_geo   -c "SELECT label, state, key_hint, created_at::date FROM ops.public_api_keys ORDER BY created_at DESC;"'
```

`state=active`인 `kor-travel-map` 행이 있어야 한다. 로컬(개발 머신)의 geo DB에는
활성 키가 없을 수 있으니 **prod(n150)** 쪽을 봐야 한다.

**③ 테스트가 읽는 base URL 변수는 `LIVE_KOR_TRAVEL_GEO_BASE_URL`이다.**
`KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL`이 아니다. 이것만 넘기면 테스트는 기본값
(로컬 12501)으로 가고, 로컬에 활성 키가 없으면 "키 거부"처럼 보인다 — 원인이
키가 아니라 **주소**인데 메시지는 키를 가리킨다.

실행 예(prod geo에 SSH 터널을 뚫고 도는 형태):

```bash
wsl -e bash -lc "ssh -N -L 12599:127.0.0.1:12501 n150" &
GK=$(wsl -e bash -lc 'ssh n150 "cat ~/.secrets/kor-travel-map-public-api-key"' | tr -d '
')
docker run --rm --network host -v /var/run/docker.sock:/var/run/docker.sock   -v /mnt/f/dev/<worktree>:/src -e TESTCONTAINERS_RYUK_DISABLED=true   -e KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY="$GK"   -e LIVE_KOR_TRAVEL_GEO_BASE_URL="http://127.0.0.1:12599"   ktm-battery:t37 sh -c '... pytest tests/integration/test_dedup_with_kraddr_geo_live.py'
```

키 전송은 클라이언트가 `X-KTG-API-Key` 헤더로 한다. geo는 쿼리 파라미터 `key`도
받는다(curl로 확인할 때 편하다). 헤더 이름을 `x-api-key`로 잘못 쓰면 400/E0100/
`field: key`가 오는데, 클라이언트는 그 응답을 **키 거부로 해석**한다
(`geocoding.py::_is_public_key_rejection`) — 진단할 때 헷갈리기 쉬우니 주의.

## 10.8 파이썬 컨테이너 하네스는 프론트 게이트를 못 본다

`ktm-battery:*` 컨테이너로 도는 스위트는 `src/ tests/ packages/ contracts/ alembic/`만
복사한다. 그래서 **다음 CI 게이트를 한 번도 실행하지 않는다** —
`.github/workflows/frontend.yml`의 `gen:types:check`(체크인된
`packages/kor-travel-map-admin/frontend/src/api/types.ts`가 `openapi.json`과
일치하는지), `lint`, `next build`(타입체크 포함).

실측 사고(2026-08-08): `openapi.json`만 바꾸고 `types.ts`를 재생성하지 않아
`gen:types:check`가 exit 0 → exit 1로 뒤집혔는데, 파이썬 스위트는 4,529 passed로
green이었다. "환경 노이즈만 남았다"는 판정이 프론트를 보지 못한 판정이었다.

**OpenAPI를 건드렸으면 반드시 함께 돌린다:**

```bash
# 1) 스펙 재생성 (컨테이너 안, 저장소 루트에서 — 하위 디렉터리에서 돌리면 중첩 경로에 쓴다)
python packages/kor-travel-map-api/scripts/export_openapi.py

# 2) 체크인된 프론트 타입 재생성 (WSL, 루트 node_modules 사용)
wsl -e bash -lc 'cd /mnt/f/dev/<worktree>/packages/kor-travel-map-admin/frontend   && ../../../node_modules/.bin/openapi-typescript ../../kor-travel-map-api/openapi.json -o src/api/types.ts'

# 3) 게이트 확인 (exit 0이라야 한다)
wsl -e bash -lc 'cd /mnt/f/dev/<worktree>/packages/kor-travel-map-admin/frontend   && ../../../node_modules/.bin/openapi-typescript ../../kor-travel-map-api/openapi.json -o src/api/types.ts --check; echo EXIT=$?'

# 4) 프론트 타입체크 (next build가 CI에서 이걸 한다)
wsl -e bash -lc 'cd /mnt/f/dev/<worktree>/packages/kor-travel-map-admin/frontend   && ../../../node_modules/.bin/tsc --noEmit'
```

`contracts/vnext/openapi-diff-v1.json`의 baseline sha와
`tests/unit/test_vnext_contract_artifacts.py`의 아티팩트 핀도 함께 갱신해야 한다.
**핀 파일은 LF로 써야 한다** — CRLF로 쓰면 git 정규화 후 CI가 다른 sha를 본다.

## 10.9 WSL의 node는 루트 `.nvmrc`(26.13.1)와 같아야 한다

2026-11-17부터 저장소 `package.json`의 `engines.node`는 정확 `26.13.1`이고 정본은 루트 `.nvmrc`다(종전 ADR-124 — 결정 기록은
[architecture/frontend-workspace-node-npm-pin.md](architecture/frontend-workspace-node-npm-pin.md), 핀 규칙의 현행 정본은 이 절).
`.npmrc`가 `engine-strict=true`라 다른 Node로는 `npm ci`가 거절된다. `nvm install && nvm use`로 맞춘다.
값을 바꿀 때 같은 값으로 함께 바꾸는 자리(결정 기록의 결정 1·3·4): 루트 `.nvmrc`, 루트·관리자 frontend `engines.node`,
CI `node-version`, Node Docker 이미지 tag(frontend 이미지, `docker/c7-playwright.Dockerfile`이 복사하는 공식 이미지 digest),
그리고 npm은 `packageManager`·`engines.npm`·모든 `npx --yes npm@…` 호출(Common 공통 축과 같은 값).
아래는 그 전(범위 engines) 기록이다. WSL 기본
node가 v20이면 **`npm audit fix` 같은 쓰기 명령이 engine 검사로 거부된다**
(`npm error notsup`). 읽기 명령(`npm audit`, `npm run …`)은 통과해서 한동안
드러나지 않는다 — 2026-08-09에 그 상태로 lockfile 취약점을 "환경이 없어 못 고친다"고
블로커로 남길 뻔했다.

```bash
# 설치 (sudo 필요)
wsl -e bash -lc 'cd /tmp   && curl -fsSL -o node.tar.xz https://nodejs.org/dist/v22.22.2/node-v22.22.2-linux-x64.tar.xz   && rm -rf node22 && mkdir node22 && tar -xJf node.tar.xz -C node22 --strip-components=1   && sudo rm -rf /opt/node22 && sudo mv node22 /opt/node22   && sudo ln -sf /opt/node22/bin/node /usr/local/bin/node   && sudo ln -sf /opt/node22/bin/npm  /usr/local/bin/npm   && sudo ln -sf /opt/node22/bin/npx  /usr/local/bin/npx   && node --version'
```

프론트 게이트를 돌리기 전에 `node --version`이 `.nvmrc`와 같은지 확인한다. 다른 Node에서
"통과"한 프론트 결과는 CI(Node 26.13.1)와 다를 수 있다. 위 설치 예시의 버전도 `.nvmrc` 값으로 바꿔 쓴다.

## 11. 운영 환경 정보 (참고)

운영 환경(Odroid M1S, ARM64)에 대한 상세 임계값은 SPEC V8 v8_0이 정한다.
`AGENTS.md` §17의 표가 발췌본. 라이브러리는 운영 환경 결정을 직접 내리지 않고,
PinVi가 주입한 settings(`KOR_TRAVEL_MAP_*`)에 따라 동작한다.

## 12. 작업 흐름 요약

```
1. ~/dev/kor-travel-map에서 작업
2. 변경 → 단위 테스트 → ruff → mypy → lint-imports
3. PostGIS 컨테이너 띄워 통합 테스트
4. journal 조각 `docs/journal.d/<브랜치>.md` 추가(resume.md는 PR마다 고치지 않는다 — `docs/tasks-rule.md` §9)
5. 아키텍처 결정이면 ADR(`docs/adr/README.md` 규약), 그 밖의 설계 결정은 설계 문서
6. git commit
7. rsync 또는 git push (NTFS는 자동 sync 안 됨)
```
