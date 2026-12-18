# Docker 독립 app runbook

본 문서는 ADR-045/047/056 기준 kor-travel-map 독립 프로그램을 로컬에서 빌드·기동·스모크하는
절차다. 고정 포트는 API `12701`, admin UI `12705`, Dagster `12702`이다.
`kor-travel-docker-manager`가 띄우는 PostgreSQL에서 map DB는 공용 instance
`kor-travel-shared-postgres`(host **`11000`**) 안의 전용 DATABASE다(ADR-103, 2026-09-28 —
Manager의 이전 창 전까지는 전용 instance `kor-travel-map-postgres`, host `12700`). 포트는
Manager가 렌더한 DSN이 정본이다. **`5432`를 듣는 것은 없다.** RustFS S3 API는
`12101`, console은 `12105`다. 공유 PostGIS/RustFS를 쓰는 external DB/infra 형상은
standalone local launcher가 아니라 application/metadata permit을 발급하는 Docker Manager
production flow만 사용한다.

## 0. 실행 셸

이 runbook의 `npm run docker:build`, `npm run docker:buildx`, `npm run docker:up`,
`npm run docker:backup`, `npm run admin:stack`,
`npm run ports:stop`은 루트
`package.json`에서
`bash scripts/*.sh`를 실행한다.
`scripts/*.sh`는 Bash 전용 문법(`source`, array, `BASH_SOURCE`)을 사용하므로
PowerShell에서 `.sh` 파일을 직접 실행하지 않는다.

권장 순서:

1. WSL 셸에서 실행한다.
2. Windows에서 실행해야 한다면 Git Bash를 사용하고, `bash`, `docker`, `npm`이 같은
   셸에서 보이는지 확인한다.
3. PowerShell에서는 다음처럼 WSL에 위임한다.

```powershell
wsl bash -lc "cd /mnt/f/dev/kor-travel-map-codex && npm run docker:up"
```

## 1. 환경변수

provider 실행 키는 루트 `.env`, API auth/route/backup 설정은 API 전용 `.env`에
분리한다. 두 파일 모두 git에 커밋하지 않는다. API 전용 파일은 Compose 기동의 필수
입력이라 없으면 API를 인증 기본값으로 시작하지 않고 즉시 실패한다.

```bash
cp .env.example .env
chmod 600 .env
cp packages/kor-travel-map-api/.env.example packages/kor-travel-map-api/.env
chmod 600 packages/kor-travel-map-api/.env
```

Compose frontend는 root `.env`에서 UI login/session/BFF 변수만 명시적으로 전달하며 root
파일 전체를 `env_file`로 읽지 않는다. `KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET`은 BFF 공유
secret의 단일 정본이며 API와 frontend server가 같은 이름을 직접 읽는다. 이 값과 password
hash, session secret이 없으면 Compose 해석 단계에서
실패한다.

`scripts/load-env.sh`와 `docker-compose.yml`은 기존 provider repo에서 쓰던 키 이름을
Dagster/provider 실행용 환경변수로 매핑한다. REST API backend는 provider credential을
받지 않으며 dataset preview는 fixture-only다. Compose의 API service도 root `.env`를
`env_file`로 읽지 않아 provider secret을 process environment에 보유하지 않는다.
기존 설치를 갱신할 때는 BFF 공유 secret만 root `.env`에 두고 나머지
`KOR_TRAVEL_MAP_API_*` auth/route/backup 값을 API 전용 파일로 옮긴 다음 기동한다.
CORS/metrics도 API 전용 파일이 정본이며 root
`.env.example`과 `scripts/load-env.sh`는 이 runtime 설정을 더 이상 주입하지 않는다.
`KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED`의 standalone 기본값은 `false`다. Compose opt-in은
api service의 `environment` interpolation 입력인 shell 또는 root project `.env`에서만 `true`를
명시한다. package API `.env`(`env_file`)의 같은 값은 service `environment`보다 우선하지 않는다.
직접 API process를 기동할 때만 package API env가 입력이다. 승인된 Docker Manager production은
canonical service의 literal `true`를 사용한다. 설정 enablement와 각 요청의
`AdminProxyContext.actor` 감사는 서로 대체하지 않는다.

| 입력 키 예                                        | 실행 시 export/결선                                                                                         |
| ------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `DATA_GO_KR_SERVICE_KEY`, `KMA_API_KEY`           | `KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY`                                                                     |
| `OPINET_API_KEY`                                  | `KOR_TRAVEL_MAP_OPINET_API_KEY`                                                                             |
| `KEX_GO_API_KEY`, `KREX_API_KEY`                  | `KOR_TRAVEL_MAP_KREX_EX_API_KEY`, `KOR_TRAVEL_MAP_KREX_GO_API_KEY`                                          |
| `KOR_TRAVEL_GEO_VWORLD_API_KEY`, `VWORLD_API_KEY` | `NEXT_PUBLIC_VWORLD_API_KEY` |
| `KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY` | geo-issued consumer key의 root 정본. backend는 같은 이름, admin UI는 Compose/Manager가 server-only `KOR_TRAVEL_GEO_API_KEY`로만 결선하며 browser-global 별칭은 만들지 않는다 |

> ⚠️ geo **소비자** 키는 VWorld 키로 채우지 않는다. 두 이름이 비슷하지만 다른
> 자격증명이고, geo는 VWorld 키를 `401 E0401`로 거절한다. 2026-08-13 prod 장애가
> 정확히 그 혼동이었다(T-VN-H46B). 위 표의 두 줄이 예전에는 VWorld 소스를 geo 소비자
> 키로 흘려보냈고, `scripts/load-env.sh`에서 그 경로를 걷어냈다.
> `tests/unit/test_geo_key_provenance.py`가 재유입을 막는다.

객체 저장소는 `KOR_TRAVEL_MAP_OBJECT_STORE_*`를 사용한다. Docker 내부 endpoint는
`KOR_TRAVEL_MAP_DOCKER_OBJECT_STORE_ENDPOINT_URL`(기본 `http://rustfs:9000`)로 주입하고,
host/browser 공개 URL은 `KOR_TRAVEL_MAP_OBJECT_STORE_PUBLIC_BASE_URL`(기본
`http://127.0.0.1:12101/kor-travel-map`)을 사용한다. offline upload 원본 bucket은
`KOR_TRAVEL_MAP_OFFLINE_UPLOAD_BUCKET`(기본 `kor-travel-map-uploads`)이다.
로컬 venv stack도 Docker compose와 같은 RustFS 개발 credential 기본값
`kor-travel-map-dev-access` / `kor-travel-map-dev-secret`을 사용한다.
Postgres host 포트 기본값은 `KOR_TRAVEL_MAP_POSTGRES_HOST_PORT=5432`이다.
T-VN-34A부터 bootstrap owner DSN을 API/Dagster application DSN으로 재사용하지 않는다.
권한 600의 ignored deployment env 또는 vault에 아래를 서로 다른 credential로 둔다.

| 용도 | 필수 환경변수 | DB login |
| --- | --- | --- |
| ownership bootstrap | `KOR_TRAVEL_MAP_BOOTSTRAP_PG_DSN` | deployment bootstrap owner |
| Alembic | `KOR_TRAVEL_MAP_MIGRATOR_PG_DSN` | `ktm_feature_migrator` |
| API runtime | `KOR_TRAVEL_MAP_API_RUNTIME_PG_DSN` | `ktm_feature_api_runtime` |
| Dagster runtime | `KOR_TRAVEL_MAP_DAGSTER_RUNTIME_PG_DSN` | `ktm_feature_dagster_runtime` |
| Dagster metadata | `KOR_TRAVEL_MAP_DAGSTER_METADATA_USER`, `KOR_TRAVEL_MAP_DAGSTER_METADATA_PASSWORD`, `KOR_TRAVEL_MAP_DOCKER_DAGSTER_PG_URL` | 별도 metadata DB owner/login |

다섯 password는 각각 32..256 URI-unreserved 문자이며 서로 달라야 한다. launcher는 bootstrap,
migrator, API runtime, Dagster runtime, metadata DSN의 scheme/login/password/database를 선언한
값과 exact 대조한다. 선언용 password만 다르게 두고 실제 DSN에서 같은 password를 재사용하는
형상도 container 생성 전에 거부한다.

로컬 dedicated **빈 DB**는 normal `docker compose up` 전에 `fresh-init` profile의
application role bootstrap→metadata DB/identity permit→restricted root migration 연속
one-shot을 한 번만 명시적으로 실행한다. 세 단계는 한 Compose env snapshot을 공유하므로
중간에 credential bundle을 바꿀 수 없다.

```bash
docker compose -f docker-compose.yml -f docker-compose.host.yml \
  --profile fresh-init run --rm db-application-schema-fresh
```

이는 기본 host topology 명령이다. bridge를 고르면
`KOR_TRAVEL_MAP_DOCKER_NETWORK=bridge`와 `postgres:5432` authority의 단일 DB DSN bundle을
사용하고 `docker-compose.host.yml`을 제외한다. host/bridge authority 혼합은 모든 writer보다
먼저 공통 preflight가 거부한다.

이 service는 `KOR_TRAVEL_MAP_DB_ROLE_BOOTSTRAP_CONFIRM_DATABASE`가 실제
`KOR_TRAVEL_MAP_POSTGRES_DB`와 완전히 같고 DB가 virgin일 때만 final 역할·schema와 exact
`300` root를 준비한다. 이미 `300`인 persistent DB의 재기동은 이 service를 실행하지 않고
`KOR_TRAVEL_MAP_API_PROFILE=local-dev docker compose -f docker-compose.yml -f
docker-compose.host.yml up` 또는
`scripts/docker-up.sh`를 쓴다.
두 명령은 workstation local-dev 전용이다. production API는 blank DB를 스스로 Alembic
upgrade하지 않는다 — 그건 `fresh-init` one-shot의 일이다. 퇴역 lineage를 가리키는 DB를
이 명령으로 고치거나 ownership을 넘기는 것은 금지한다. production 전환은 Manager의
승인된 fresh rebuild만 허용한다. 비밀번호는
`KOR_TRAVEL_MAP_SERVICE_PASSWORD`로 ignored env에만 두며 Alembic revision에는 만들거나
기록하지 않는다. ADR-100 이후 migration과 runtime이 같은 LOGIN(`ktm_feature_service`)이라
받아둘 별도 migrator DSN이 없다 — `docker-compose.local-dev.yml` overlay와 Uvicorn exec
직전의 DSN 제거는 그래서 사라졌다. local-dev API는 `KOR_TRAVEL_MAP_PG_DSN` 하나로 기동 전
closed ACL inventory를 재조정하고, production API는 그 재조정을 하지 않는다 — 별도
`fresh-init` one-shot이 그것을 끝낸다. 이 재조정은
`ALTER DEFAULT PRIVILEGES`를 쓰지 않아 state/audit future table이 runtime DML을 자동 상속할
수 없다.

Dagster metadata는 같은 Postgres container 안의 별도 DB `kor_travel_map_dagster`를 쓴다.
local-dev의 `dagster-db-init` 서비스는 DB 존재를 보장하고 dedicated metadata DSN으로 관측한
system ID/name/OID/owner/login identity와 login role 속성을 root-owned read-only permit으로
기록한다. metadata login은 bootstrap login과 달라야 하고 DB owner와 같아야 하며,
`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`와 role membership 0개를
만족해야 한다. local DB-init은 role과 DB가 모두 없을 때만 처음 생성한다. 둘 다 기존이면
root-owned `0555/0444`, single-link prior permit과 현재 두 DB identity가 exact 일치할 때만
아무것도 변경하지 않고 재사용한다. role/DB 중 하나만 있거나 예약 role·DB, stale/missing
permit, 권한 drift이면 `ALTER ROLE`·membership revoke·DB owner 변경으로 자동 수리하지 않고
mutation 전에 중단한다. production은
Docker Manager가 paired receipt의 Dagster image ID·config digest와 DB identity를 결박한
`docker-manager` authority permit을 별도 volume에 발급한다. Dagster storage migration은 쓰기
전에, webserver/daemon은 기동 전에 같은 permit과 canonical root-owned
`/opt`부터 `/opt/dagster/dagster_home/dagster.yaml`까지 root-owned·비쓰기 가능 경로와 exact
top-level config key 집합을 검증한다. application DB identity, 여러 version row 중 하나라도
raw `300`인 상태,
`feature`/`provider_sync`/`ops` schema를 관측하면 중단한다. 세 process는 검증된
`KOR_TRAVEL_MAP_DAGSTER_PG_URL`(`KOR_TRAVEL_MAP_DOCKER_DAGSTER_PG_URL`)을 통해
`dagster-postgres` storage에 연결한다. 이 login도 bootstrap owner와 재사용하지 않으며
ignored deployment env/vault에만 둔다. host network local-dev는 같은 값을
`KOR_TRAVEL_MAP_HOST_DAGSTER_PG_URL`로 요구한다.

external DB/infra overlay는 Manager-owned production composition의 내부 입력이다.
`scripts/docker-up.sh`에 `KOR_TRAVEL_MAP_DB_EXTERNAL=true` 또는
`KOR_TRAVEL_MAP_INFRA_EXTERNAL=true`를 주면 permit producer가 없는 우회를 만들지 않고 즉시
중단한다. Manager가 띄우는 PostgreSQL(공용 instance, ADR-103) 및 RustFS 형상은 Docker Manager가 dedicated
application role/DB와 `kor_travel_map_dagster` metadata role/DB를 확인하고, actual image ID와
paired receipt를 결박한 두 root-owned permit을 원자적으로 publish한 뒤에만 기동한다.
external overlay가 포트를 조합하지 않는다는 점은 유지되며 포트는 Manager가 검증한 완성 DSN
안에 있다.

> 2026-08-17에 `KOR_TRAVEL_MAP_EXTERNAL_POSTGRES_HOST_PORT`를 제거했다. 이 변수는
> `load-env.sh`가 export하고 문서 3곳이 "override한다"고 설명했지만 **읽는 곳이
> 하나도 없었다** — 값을 바꿔도 접속 대상은 그대로였다. 죽은 포트를 가리키는 것보다
> 효과 없는 손잡이가 더 나쁘다.

`docker-compose.yml`의 host publish는 기본
`KOR_TRAVEL_MAP_DOCKER_BIND_HOST=127.0.0.1`이다. API/frontend/Dagster/Postgres/RustFS
컨테이너 내부 프로세스는 컨테이너 네트워크 접근을 위해 `0.0.0.0`에 listen할 수
있지만, host의 모든 interface로 publish하지 않는다. 외부 접근이 필요하면 VPN,
SSO 게이트웨이, Cloudflare Tunnel, IP allowlist 같은 네트워크 보호를 먼저 구성한 뒤
`KOR_TRAVEL_MAP_DOCKER_BIND_HOST=0.0.0.0`을 명시한다.

frontend 컨테이너에는 `NEXT_PUBLIC_*`만 주입한다. 서버용 API 키는 API/Dagster
프로세스 환경변수로만 둔다. Dagster 임베드용 공개 URL은
`NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL`(기본 `http://127.0.0.1:12702`)이다. 로컬 API가
Dagster GraphQL을 조회할 때는 `KOR_TRAVEL_MAP_API_DAGSTER_URL`을 쓴다. Docker API
컨테이너는 같은 이름의 컨테이너 환경변수를 갖지만, 값은 compose에서
`KOR_TRAVEL_MAP_DOCKER_API_DAGSTER_URL`(기본 내부 서비스명
`http://dagster:12702`)로 주입한다. `.env`의 로컬 `127.0.0.1` 값이 컨테이너 안으로
새지 않게 하기 위한 분리다. Dagster telemetry는 embedded 관리 화면의 첫 실행 안내와
외부 telemetry 호출을 피하기 위해
`DAGSTER_DISABLE_TELEMETRY=yes`를 기본값으로 둔다. Docker Dagster 이미지는
`docker/dagster.yaml`을 포함하며, 이 파일은 telemetry 비활성화와 Postgres metadata
storage, 고아 run 자동 회수(`run_monitoring`)를 함께 설정한다. 재기동 뒤 schedule은
`RUNNING`인데 새 run이 계속 `QUEUED`이면 `STARTED`/`STARTING` 장기 잔존 run이 동시성 슬롯을
점유하는지 먼저 확인한다. 정상 설정에서는 시작·취소 10분, 실행 6시간을 넘긴 run을 daemon이
종료 상태로 전환해 슬롯을 되돌린다. 단, 최신성이 중요한 KREX notice와 OpiNet place/price
job은 `dagster/max_runtime=7200` run tag로 2시간 상한을 적용한다. 이 tag는 schedule과
수동 실행이 공유하는 job 정의에 있다.

`run_monitoring`은 worker 소멸을 즉시 감지하지 않고 실행 시간 상한이 지난 run만 처리하며,
이미 쌓인 `QUEUED` run을 만료시키지 않는다. 장기 정체를 복구하거나 같은 상태에서 배포할 때는
다음 순서를 지킨다.

1. Dagster daemon을 먼저 중지해 backlog가 provider로 한꺼번에 실행되지 않게 한다.
2. 상태별 run 수와 가장 오래된 시각을 확인하고, 정체 기간에 쌓인 `QUEUED` run을 취소한다.
   worker가 없는 장기 `STARTED`/`STARTING`도 종료 상태로 정리한다. 현재 실행 중인 정상 run은
   생성 시각과 worker 존재를 확인하기 전 임의로 종료하지 않는다.
3. daemon을 다시 시작한 뒤 queue와 in-progress 수가 설정 상한 아래인지 확인한다.
4. 최신성이 중요한 notice와 OpiNet 가격 job을 각각 한 번 명시적으로 실행한다. notice는 현재
   feed 부재 항목이 종료됐는지, OpiNet은 오늘(KST) `observed_at`/`collected_at` 행이 생겼는지
   DB와 UI 양쪽에서 확인한다.

운영 host별 명령·접속값과 실제 취소 스크립트는 tracked 문서에 넣지 않고
`docs/deploy-runbook.local.md`를 따른다.

같은 설정의 `concurrency.pools`는 pool 기본 한도를 run 단위 1개로 둔다. 현재
`feature_place_opinet_stations`와 `feature_price_opinet_stations`가 같은 `kor_travel_map.opinet_api`
pool을 사용하므로 둘을 동시에 수동 실행해도 하나만 시작해야 한다. 배포 후 Dagster UI/API에서
두 OpiNet run을 함께 제출해 둘 다 즉시 `STARTED`가 되면 이미지의
`$DAGSTER_HOME/dagster.yaml` 반영 여부를 먼저 확인한다.
KREX notice도 별도 `kor_travel_map.krex_notice_snapshot` pool을 사용해 snapshot reconcile을 직렬화한다.
여기에 KREX notice 10분 schedule은 같은 provider/dataset tag의 `QUEUED`/`STARTING`/
`STARTED`/`CANCELING` run이 있으면 해당 tick을 skip해 새 backlog 생성을 예방한다. Dagster
schedule tick 상세의 skip 사유에는 기존 run 상태와 id가 남는다. 이는 배포 전에 이미 쌓인
queue를 지우지는 않으므로 위 복구 절차는 여전히 필요하다. 수동 run과 schedule tick의 동시
제출처럼 조회 직후 생기는 경합은 pool이 Dagster 실행을 직렬화하고, pool 우회 경로까지 아래
PostgreSQL advisory lock이 최종 방어한다.

### pool 이름 변경 배포의 전제 (2026-09-29, `kor_travel_map.` 접두사)

pool 이름이 `opinet_api`·`krex_notice_snapshot`·`kor_travel_geo`에서 `kor_travel_map.` 접두사
이름으로 바뀐다. Dagster pool 슬롯은 **이름으로** 센다. 배포 순간 옛 이름으로 QUEUED·STARTING·
STARTED인 run이 있으면, 새 이름의 run은 그 run을 보지 못하고 바로 시작한다. 그러면 pool이
막으려던 겹침이 한 번 생긴다. OpiNet과 KREX notice는 아래 advisory lock이 fetch→load를 여전히
직렬화한다. `kor_travel_geo` pool의 geo 대량 적재 job 23개에는 그런 lock이 없다. 그래서 겹치면
두 적재가 동시에 돌고, 이것이 pool이 막으려던 디스크 대기 장애(assets.py `GEO_HEAVY_POOL`)다.

**배포 전제 — 둘 중 하나.**

1. pool을 쓰는 job의 run 중 끝나지 않은 것이 0건일 때 배포한다. 아래 읽기 전용 검사는 pool
   job 목록을 live repository에서 유도한다(목록을 문서에 적지 않는다). exit 0이면 진행하고,
   1이면 목록의 run이 끝나기를 기다린 뒤 다시 돌린다. 스크립트로 두지 않은 이유는 이 전제가
   이번 이름 변경 한 번에만 필요하기 때문이다. `scripts/n150`에 Dagster GraphQL 의존을 새로
   들이지 않는다.
2. 또는 writer drain(`ktm-cache-target-writer-drain/v2`) 아래에서 배포한다. drain은 Map의
   RUNNING schedule·sensor를 전부 멈추고, 짧은 grace(`min(15초, dagster_termination_timeout_seconds/2)`)
   뒤 남은 QUEUED·NOT_STARTED·STARTING·STARTED·MANAGED·CANCELING run을 `SAFE_TERMINATE`로 **끊어**
   terminal로 만든다. run이 끝나기를 기다려 주지 않으므로, 끊겨도 되는 run만 있을 때 쓴다.

```sh
# n150, 배포 직전. 대상은 Map Dagster webserver(오늘은 127.0.0.1:12702).
python3 - <<'PY'
import json, urllib.request

URL = "http://127.0.0.1:12702/graphql"
REPOSITORY, LOCATION = "__repository__", "kortravelmap.dagster.definitions"


def gql(query, variables):
    request = urllib.request.Request(
        URL,
        json.dumps({"query": query, "variables": variables}).encode(),
        {"content-type": "application/json"},
    )
    return json.load(urllib.request.urlopen(request, timeout=30))["data"]


data = gql(
    "query($s: RepositorySelector!, $f: RunsFilter!) {"
    " repositoryOrError(repositorySelector: $s) { __typename"
    "  ... on Repository { assetNodes { pools jobNames } } }"
    " runsOrError(filter: $f, limit: 1000) { __typename"
    "  ... on Runs { results { runId jobName status } } } }",
    {
        "s": {"repositoryName": REPOSITORY, "repositoryLocationName": LOCATION},
        "f": {
            "statuses": ["QUEUED", "NOT_STARTED", "STARTING", "STARTED", "MANAGED", "CANCELING"],
            "tags": [{"key": ".dagster/repository", "value": f"{REPOSITORY}@{LOCATION}"}],
        },
    },
)
assert data["repositoryOrError"]["__typename"] == "Repository", data["repositoryOrError"]
assert data["runsOrError"]["__typename"] == "Runs", data["runsOrError"]
pool_jobs = {
    job
    for node in data["repositoryOrError"]["assetNodes"]
    if node["pools"]
    for job in node["jobNames"]  # 수동 materialize(`__ASSET_JOB`)도 센다
}
busy = [run for run in data["runsOrError"]["results"] if run["jobName"] in pool_jobs]
print(f"pool jobs={len(pool_jobs)} nonterminal pool-job runs={len(busy)}")
for run in busy:
    print(run["status"], run["jobName"], run["runId"])
raise SystemExit(1 if busy else 0)
PY
```

2026-09-30 n150 실측 결과는 `pool jobs=27 nonterminal pool-job runs=0`이다(옛 이름 기준,
`__ASSET_JOB` 포함).

실제 최종 방어는 provider 실행 함수의 PostgreSQL advisory lock이다. targeted feature update
worker는 asset pool을 거치지 않고 같은 함수를 직접 실행하므로, OpiNet place/price와 KREX
notice는 fetch→load/reconcile→sync 성공 전체에서 각각 고정된 provider lock을 공유한다. pool과
coalescing은 불필요한 run 시작·queue 누적·DB lock 대기를 줄이는 운영 제어다. worker process가
비정상 종료돼도 connection 종료와 함께 session lock이 풀린다.

OpiNet은 `provider_dataset` 이외 targeted feature update에서
`global_provider_not_targetable` 사유로 정상 skip되는 것이 기대 동작이다. 현재 lowTop 조회가
요청 범위를 소비하지 못하므로 이를 강제로 실행하면 같은 전국 window만 반복해 quota를
고갈시킨다. system schedule이나 provider-wide 수동 run이 갱신을 맡고, Dagster materialization
metadata의 `today_values_count`가 `price_values_upserted`보다 작으면 당일 price 성공으로
합치지 않아 다음 정식 run이 다시 시도한다. 두 값이 같아도 `latest_observed_at`이 cursor
`loaded_at`과 같은 KST 날짜가 아니면 재시도해야 한다. `already_succeeded_today_kst` skip은
같은 KST 날짜에 적재값 전체가 당일 가격인 뒤에만 정상이다.

### 날씨 제거 배포의 전제 (ADR-105, 옛 분당 schedule)

ADR-105는 Map의 마지막 RUNNING schedule인 `current_weather_summary_refresh_minutely_schedule`을
코드에서 지운다. Dagster는 schedule이 코드에서 사라져도 **instigator state 행을 지우지 않는다.**
RUNNING인 채로 pair를 교체하면, 공유 plane metadata DB(`dagster_shared`)의 `instigators`에
**origin을 로드할 수 없는 RUNNING schedule**이 남는다. 그 schedule은 run을 띄우지 못한다(job이
없다). 대신 Dagster UI의 unloadable 목록에 계속 보이고, 같은 이름이 나중에 코드로 돌아오면
**그 순간 RUNNING으로 되살아난다.**

배포 뒤 Map에는 RUNNING schedule이 0개이고 sensor만 남는다. 이것은 정상이다. 2026-10-02에
`scripts/`·`scripts/lib/c7_prod_runtime.py`·`scripts/n150/*`·run 완주 게이트·Manager
`scripts`·`backend/src`를 확인했다. RUNNING Map schedule이 1개 이상이기를 요구하는 하한은 없다.
게이트가 요구하는 것은 `SCHEDULER` **daemon** heartbeat이고, 이것은 schedule 개수와 무관하다.

**pair를 교체하기 전에** (옛 코드가 아직 로드돼 있을 때) 그 schedule을 멈춘다. 둘 중 하나를 쓴다.

1. Map API(감사 기록이 남는 경로, admin UI `/ops/pipeline?tab=schedules`의 중지 버튼과 같다):
   `POST /v1/ops/pipeline/schedules/current_weather_summary_refresh_minutely_schedule/commands`.
   body는 `{"command": "stop", "reason": "ADR-105 weather removal"}`이고, 헤더는
   `Idempotency-Key: <새 uuid>`와 ops operator 인증이다.
2. Dagster GraphQL(Map Dagster webserver):

   ```graphql
   query ($s: ScheduleSelector!) {
     scheduleOrError(scheduleSelector: $s) {
       __typename ... on Schedule { scheduleState { id status } }
     }
   }
   # $s = {repositoryName: "__repository__",
   #       repositoryLocationName: "kortravelmap.dagster.definitions",
   #       scheduleName: "current_weather_summary_refresh_minutely_schedule"}
   mutation ($id: String!) {
     stopRunningSchedule(id: $id) {
       __typename ... on ScheduleStateResult { scheduleState { status } }
       ... on PythonError { message }
     }
   }
   ```

**배포 뒤에는** Map instigator 중 로드할 수 없는 origin을 가리키는 것이 없는지 읽기 전용으로
확인한다. 대상은 Dagster metadata DB(`dagster_shared`)다. DSN은 Map Dagster 컨테이너의
`KOR_TRAVEL_MAP_DAGSTER_PG_URL`에서 유도한다.

```sql
SELECT instigator_type,
       status,
       (regexp_match(instigator_body,
                     '"(?:job_name|instigator_name)": "([^"]+)"'))[1] AS name
FROM instigators
WHERE instigator_body ILIKE '%kortravelmap%'
ORDER BY instigator_type, name;
```

여기 나온 이름은 전부 지금 로드된 Map 정의에 있어야 한다(Map API `GET /v1/ops/pipeline/schedules`
목록 + Dagster UI sensor 목록). 판정은 이렇다. `current_weather_summary_refresh_minutely_schedule`
(또는 ADR-105가 지운 다른 이름)이 `RUNNING`으로 남아 있으면 그것이 unloadable instigator다.
`STOPPED`로 남은 행은 run을 띄우지 않으므로 그대로 둔다. 교체 전 단계를 놓쳐 `RUNNING`이
남았다면, 코드가 없으므로 Map API는 그 schedule을 찾지 못한다. 그때는 Map Dagster webserver
컨테이너 안에서 state를 직접 멈춘다. Dagster UI의 unloadable schedule 중지와 같은 동작이다.

```sh
C=$(docker ps --filter label=com.docker.compose.service=dagster --format '{{.Names}}' | head -1)
docker exec -i "$C" python3 - <<'PY'
from dagster import DagsterInstance
from dagster._core.scheduler.instigation import InstigatorType

NAME = "current_weather_summary_refresh_minutely_schedule"
LOCATION = "kortravelmap.dagster.definitions"
instance = DagsterInstance.get()
for state in instance.all_instigator_state(instigator_type=InstigatorType.SCHEDULE):
    location = state.origin.repository_origin.code_location_origin.location_name
    if state.instigator_name == NAME and location == LOCATION and state.is_running:
        instance.stop_schedule(state.instigator_origin_id, state.selector_id, None)
        print("stopped", NAME)
PY
```

그 뒤 위 SQL을 다시 돌려 `RUNNING`이 사라졌는지 본다.

### 배포 뒤 run 완주 게이트 (`scripts/dagster_run_completion_gate.py`)

컨테이너가 healthy인 것과 run이 끝나는 것은 다른 사실이다(2026-09-11 사고). 배포 뒤 Map
Dagster webserver 컨테이너에서 게이트를 돌린다. `scripts/`는 이미지에 없으므로 stdin으로 넣는다.

```sh
C=$(docker ps --filter label=com.docker.compose.service=dagster --format '{{.Names}}' | head -1)
docker exec -i "$C" python3 - --json < scripts/dagster_run_completion_gate.py
```

게이트 본체는 공용 `kortravelcommon.dagster_run_completion`이고(2026-12-17 공용화), 이 스크립트는
Map 고정 인자(location `kortravelmap.dagster.definitions`·탐침 `map_run_heartbeat`·gate tag
`kor_travel_map.gate_kind`·DSN/port env 이름)만 붙여 넘긴다. 같은 것을 직접 부르려면
`docker exec -i "$C" python -I -m kortravelcommon.dagster_run_completion --location kortravelmap.dagster.definitions --probe-job map_run_heartbeat --gate-tag kor_travel_map.gate_kind --dsn-env KOR_TRAVEL_MAP_DAGSTER_PG_URL --port-env KOR_TRAVEL_MAP_DAGSTER_PORT --json`이다.
daemon heartbeat 유예는 `--heartbeat-tolerance-seconds`(기본 1800)이고, 컨테이너에
`DAGSTER_DAEMON_HEARTBEAT_TOLERANCE`가 있으면 스크립트가 그 값을 인자로 옮긴다. run 하한은 gate tag
key가 달린 run과 탐침 job 이름의 run을 빼고 센다.

게이트는 매번 **새 탐침 run 하나**를 GraphQL로 띄우고 `SUCCESS`를 기다린다. 이것은 실제 run
launcher 경로다(큐 → launcher → worker → step → 종결 이벤트). 기본 탐침은 `map_run_heartbeat`
(`kortravelmap.dagster.run_heartbeat`)이고, 아무 일도 하지 않는 전용 job이다.

- Map resource를 요구하지 않는다(op 출력용 Dagster 기본 io_manager만). 그래서 DB client·provider·geo client가 그 run에서 만들어지지 않는다.
- run config·schedule·pool·retry가 없다.
- `kor_travel_map.operation_key` tag가 없다. 그래서 상태·reconcile sensor는 이 run을
  `panel_only`로 보고 `ops.import_jobs` 행을 만들지 않는다.
- `dagster/max_runtime=300`이므로, 멈추더라도 5분 뒤 회수된다.

남는 쓰기는 Dagster 자신의 run·event 행과, op 출력 하나가 기본 filesystem io_manager로
`local_artifact_storage` 아래에 남기는 작은 파일뿐이다. 뒤의 파일은 의도다. 사고 자리였던
로컬 쓰기를 실제로 한 번 해 본다.

`--probe-job`을 뒤에 붙여 다른 job을 줄 수 있지만 **일을 하는 job을 주지 않는다.** 종전 탐침
`cache_target_snapshot_gc`는 prod에서 한 번도 돈 적 없는 GC였다. 첫 실행이 최대 2,000 batch를
지우며 600초 상한을 넘길 수 있었다. 기본 탐침이 일을 할 수 없다는 성질은
`tests/lint/test_run_completion_gate_measures_what_it_claims.py`가 스크립트의 고정 인자에서 출발해
잰다. 이 테스트는 이름이 아니라 요구 resource·config·op import·in-process 완주를 본다. 탐침 job은
공용 `kortravelcommon.dagster_probe_job.heartbeat_probe_job`이 만들고 op 이름은 `map_run_heartbeat_emit`이다.

exit code: `0` 통과, `1` 판정 실패, `2` env/config 부재, `3` 관측 불가(GraphQL·location·탐침 job
부재). exit 3에 "job이 없습니다: map_run_heartbeat"가 찍히면 배포된 이미지가 이 job보다 오래된
것이다.

### 공유 Dagster plane으로 옮기기 전의 drain (Map flip, Manager ADR-54)

> **완료.** Map은 2026-10-01 05:54Z cutover로 **05:58Z부터 공유 plane에서 돈다**. C7은 06:02Z GREEN이었다.
> 아래는 그때 실제로 쓴 절차의 기록이다. 정본은 Manager runbook(`docs/platform-topology.md` §7)과 그것을
> 강제하는 Manager `scripts/dagster-shared-cutover.sh`다.

공유 plane의 run storage(`dagster_shared`)는 새로 시작한다(D1). Map DB의 active provider operation
(`queued`·`running`)이 옛 Map 전용 instance에만 있는 Dagster run을 가리키면, 새 instance의 reconcile
sensor는 그 run을 찾지 못해 영영 "Dagster run을 찾지 못함" 관측 오류로 남긴다 — 종결시킬 run이 없다.
그래서 **flip 전에 Dagster run을 가리키는 active operation을 0건으로 만든다.**

**writer drain(`ktm-cache-target-writer-drain/v2`)은 이 목적에 쓰지 않는다.** 두 가지 이유로 "active
operation 0건"을 만들 수 없다.

- drain은 Map의 RUNNING schedule·sensor를 **전부** 멈춘다. 여기에는 operation을 종결 상태로 반영해야 할
  reconcile sensor와 run-status sensor도 들어간다. 그러면 run이 끝나도 DB의 operation은 그대로 남는다.
- drain은 run을 기다리지 않는다. 약 15초 grace(`min(15초, dagster_termination_timeout_seconds/2)`) 뒤
  남은 run을 `SAFE_TERMINATE`로 끊는다.

writer drain의 원래 용도는 Docker Manager의 cache-target diagnostic/cutover(`owner_kind`
`diagnostic|cutover`)에서 writer fence(Map writer stop) 직전에 Map Dagster producer를 비우는 것이다 —
instigator 원래 상태를 durable하게 기록하고 pause → grace → terminal-cancel → 0건 attest, 끝나면 기록한
상태 그대로 restore한다. 그 용도로는 여전히 유효하다(`docs/architecture/cache-target-writer-drain.md`,
ADR-082).

**실제 절차 (2026-10-01 cutover):**

1. 창 전에 진행 중인 feature load가 스스로 끝나게 둔다. 끝난 뒤 옛 reconcile sensor가 terminal 상태를
   DB에 기록할 때까지 **최악 약 600초**(reconcile lag 300초 + sensor 주기 300초, 2026-12-12 30초에서
   늘었다) 기다린다. 그동안 새 load나
   요청을 시작하지 않는다.
2. Map app DB(DSN은 Map API 컨테이너에서 유도한다)에서 읽기 전용으로 게이트를 본다. **0이어야 한다.**

   ```sql
   SELECT count(*) FROM ops.import_jobs
   WHERE status IN ('queued','running') AND dagster_run_id IS NOT NULL
     AND quarantined_at IS NULL
     AND kind IN ('provider_feature_load_run','feature_update_request');
   ```

3. queue는 닫지 않는다. `DISABLED_FEATURE_LOAD_SCHEDULES`도 필요 없다. 아직 run이 없는 요청
   (`dagster_run_id IS NULL`)은 게이트 대상이 아니고, flip 뒤 새 queue sensor가 DB에서 집어 간다.
4. cutover script는 게이트를 두 번 본다 — precheck에서 한 번, fence와 run-cancel 뒤·switch 전에 한 번.
   두 번째는 그 순간의 snapshot일 뿐이다. 이때 cancel된 `feature_update_request` run은 어느 sensor도
   종결시키지 않는다. 그런 행이 보이면 손으로 정리한다.

flip 뒤 reconcile sensor는 cursor 없이 시작한다. 공유 instance의 Map run(`dagster/code_location`
= Map location)이 한 page(`FEATURE_OPERATION_RECONCILE_PAGE_SIZE`, 200) 이하면 null cursor로 처음부터
훑는다(반영은 멱등) — 첫 tick 전에 매분 weather summary schedule이나 queue sensor가 run을 만들어도
멈추지 않는다. 한 page를 넘는 run이 cursor 없이 쌓인 instance(예: 오래 쓴 전용 instance)는 여전히
"non-empty Dagster storage" 오류로 명시 cursor를 요구한다.

## 2. 포트 정리

기동 전에 고정 포트를 점유한 프로세스를 종료한다.

```bash
npm run ports:stop
# 또는
scripts/stop-fixed-ports.sh 12701 12705 12702 12101 12105
```

## 3. Docker 이미지 빌드

```bash
npm run docker:build
# 내부 실행: docker compose build api frontend dagster dagster-daemon
```

frontend 이미지는 루트 `package-lock.json`을 build context에 포함하고
exact npm 12.0.1의 `npm ci --workspaces --engine-strict`로 의존성을 설치한다. install 전에
.npmrc를 먼저 복사하고 자체 보안 패치를 포함한 Redocly 1.34.22를 설치한다.
이전 minimatch override와 postinstall 보정 스크립트는 제거했다. dependency install script는 검토한
`esbuild@0.28.1`과 `unrs-resolver@1.12.2`만 허용하고 새 package/version은
`strict-allow-scripts`로 거부한다. `--ignore-scripts` 결과는 배포 검증으로 인정하지 않는다.
install 직후 `scripts/verify-next-sharp.mjs`가 Next image optimizer의 실제 SVG→WebP 변환으로
Sharp ABI를 확인한다. `scripts/verify-npm-tree.mjs`는 `npm ls --all --json`의 종료코드와
`problems` 0개를 모두 검사한다.
C7 Playwright image도 의존성 트리·이미지 변환 검증 script와 같은 lockfile을 사용하며 browser/client Playwright
1.64.1을 맞춘다. `package.json` 또는 workspace `package.json`을 바꾼 PR은 Linux에서 npm
12.0.1 지원 Node(`^22.22.2 || ^24.15.0 || >=26.0.0`)와 exact npm 12.0.1로 clean install,
audit high, tree-integrity verifier, optimizer smoke, lockfile 갱신과 frontend/C7 Docker 빌드를
함께 검증한다.

runtime 이미지는 root로 실행하지 않는다. `api`와 `dagster` 이미지는 builder stage에서
Python 패키지를 설치하고 runtime stage에서 `appuser`로 실행한다. `frontend` 이미지는
Next.js `.next/standalone` 산출물만 runner stage로 복사하고 Node 공식 이미지에 내장된
비root `node` 사용자로 `server.js`를 실행한다. Dockerfile을 바꾸는 PR은 multi-stage/non-root/standalone
회귀 테스트를 함께 갱신한다.

`docker/frontend.Dockerfile`은 공통 프론트엔드 정책 guard의 `node-dockerfiles` 입력이다(Common T-417).
guard는 모든 `FROM node`의 정확 버전·digest, stage마다 `npx --yes npm@12.0.1` 같은 npm 명시 선택,
`npm ci`의 명시 `--engine-strict`를 정적으로 검사하고, RUN의 실행 파일을 npm·npx·node·mkdir·chown·echo·printf·rm
(또는 `sh /절대경로.sh`)로 한정한다. 그래서 이 파일에는 `apt-get`·`useradd` 같은 RUN을 두지 않는다
(lock에 git 의존성이 없어 git 설치가 필요 없고, Node가 CA 묶음을 내장한다).

이미지는 다음 파일에서 만든다.

- `docker/api.Dockerfile`
- `docker/frontend.Dockerfile`
- `docker/dagster.Dockerfile`

### 3.1 T-108 multi-platform registry build

N150 16GB(x86_64)와 Odroid M1S(ARM64) 양쪽 배포용 이미지는 buildx로 같은 tag에 묶는다.
기본 platform은 `linux/amd64,linux/arm64`이고 출력은 registry push다.

```bash
KOR_TRAVEL_MAP_IMAGE_TAG="$(git rev-parse --short=12 HEAD)" npm run docker:buildx
```

`docker-buildx.sh`는 worktree clean 여부를 검증할 수 없거나 dirty이면 builder를 실행하기 전에
중단한다. exact 40자 `HEAD`의 tracked bytes를 한 번 `git archive`로 만든 불변 context에서
API·admin·Dagster 세 build를 실행하므로 ignored 파일이나 build 사이 변경은 image 입력이 될 수
없다. 모든 runtime image의 공통 build arg와 OCI `org.opencontainers.image.revision` label에는
같은 HEAD를 박는다. `KOR_TRAVEL_MAP_BUILDX_OUTPUT=oci`는
`KOR_TRAVEL_MAP_BUILDX_OCI_DIR` 아래 API·admin·Dagster별 archive를 생성해 앞선 출력을
덮어쓰지 않는다. 제거된 단일 파일 변수 `KOR_TRAVEL_MAP_BUILDX_OCI_PATH`가 남아 있으면 새
디렉터리 변수로 바꾸라는 오류와 함께 중단한다. admin UI의 `/api/build-info`는 같은 빌드 SHA와
실제 frontend build 입력의 결정적 SHA-256을 반환한다. 배포 뒤에는 Manager가 runtime container의
immutable image ID를 핀된 세대와 대조하고, C7·D2 러너의 runtime preflight가 네 Map runtime의
revision label을 기대 commit과 대조한다(ADR-102 결정 6 — C7 attestation은 걷어냈다). 별도
provenance 정본을 만들지 않는다. E2E runner는 clean
worktree에서 digest를 독립 계산하므로 tag/SHA만 같고 실제 코드가 다른 이미지는 통과할 수 없다.
mocked checkpoint runner는 외부 image/container를 입력받지 않는다. clean `HEAD`의
tracked 파일만 `git archive`로 분리한 context에서 frontend image를 직접 빌드하고, 그
immutable image ID에서 검증용 container를 직접 생성·기동한다. 외부 image의
entrypoint/CMD·mount를 신뢰하지 않으며, 검증용 container는 loopback host network의
정확한 IPv4 `127.0.0.1` `E2E_BASE_URL` port에서
read-only·cap-drop·no-new-privileges로 실행하고 성공·실패·종료 신호에 정리한다.
Docker build와 모든 container lifecycle, 장시간 Playwright child는 별도 process
group의 비동기 managed child로 실행한다. parent 종료 신호가 오면 mode-600 env/build
context를 먼저 unlink하고 child를 bounded 종료한 뒤 container와 runner별 임시 image
tag를 정리한다. BuildKit layer cache는 재실행 성능을 위해 유지한다. 실행 전후 동일
worktree HEAD/status/source digest와 container/image/build-info를 재검증한다. source
digest에는 `.dockerignore`와 실제
`NEXT_PUBLIC_*` build arg가 포함되며, empty 값의 fallback도 build wrapper와 동일하다.
nested `.env*`와 `.cache`는 Docker context와 digest 양쪽에서 제외한다. 공개 build-info
응답을 복제하거나 exact image의 entrypoint를 바꾼 fake server는 테스트를 시작할 수 없다.

기본 image:

- `ghcr.io/digitie/kor-travel-map-api:<tag>`
- `ghcr.io/digitie/kor-travel-map-admin:<tag>`
- `ghcr.io/digitie/kor-travel-map-dagster:<tag>`

provider repo(`python-*-api` 13종)는 2026-06-22부로 전부 public이라 Dagster build는
`GITHUB_TOKEN` 없이 `.[providers]` full ETL 이미지를 빌드한다. 토큰은 선택사항이며
(미인증 rate-limit 회피 / provider가 다시 private 될 때 대비), 주어지면 BuildKit
secret으로만 받고 build arg나 image layer에 남기지 않는다.

단일 platform smoke만 하려면 다음처럼 `docker` output을 사용한다.

```bash
KOR_TRAVEL_MAP_DOCKER_PLATFORMS=linux/amd64 \
KOR_TRAVEL_MAP_BUILDX_OUTPUT=docker \
  npm run docker:buildx
```

## 4. Docker stack 기동

```bash
npm run docker:up
# 내부 실행: 비밀값 대신 build 전용 placeholder로 docker compose build
# 이어서 검증된 UI raw/API digest+flag를 해당 no-build up 프로세스에만 주입
# docker compose up -d --no-build postgres dagster-db-init rustfs rustfs-init api frontend dagster dagster-daemon
```

이 standalone 명령은 local DB 또는 external object-store-only local-dev에만 쓴다. external
DB/infra는 위 명령에 flag를 추가하지 않고 Docker Manager production flow로 기동한다.

M01 수동 Feature 생성 자격은 frontend raw와 API digest/flag로 분리된다. launcher는 세 값을
검증한 직후 일반 process environment에서 제거하므로 Git 조회·포트 preflight·image build에는 실제
값이 들어가지 않는다. Compose build는 비밀이 아닌 고정 placeholder만 받고, 실제 값은 이미지를
다시 빌드하지 않는 `up --no-build` 한 프로세스의 interpolation에만 전달한다. root `.env`에 세 키를
두거나 API env에 raw를 두면 container 생성 전에 거부하고, Dagster entrypoint도 세 키의 유입 자체를
거부한다. custom env override를 쓰더라도 Compose가 실제 읽는 고정 root/API env를 함께 검사한다.
resolved `NEXT_PUBLIC_*` 값이 raw/digest를 포함하는 credential 재사용도 build·runtime 전에 거부한다.
로컬 admin launcher는 Next와 같은 `@next/env` parser와 development precedence로 네 자동 dotenv를
검증한다. API entrypoint는 settings preflight 직후 digest/flag를 일반 migration child에서 제거하고
uvicorn exec 직전에만 복원한다. 모든 오류는 환경변수 이름만 밝히고 값은 출력하지 않는다.

위 `npm run docker:up`/`scripts/docker-up.sh`는 **local-dev stack**용이다. `300`
production에서는 API container가 schema를 변경하지 않는다. production의 유일한 순서는
Docker Manager의 Map-only controlled transaction이다.

1. Manager가 candidate API image와 실제 PostGIS container image를 immutable ID로 확인하고,
   Map writer를 fence한다.
2. virgin DB에는 fixed fresh-300 root만 실행한다. fresh root의 late ACL transaction이 끊겨 raw
   `300`만 남은 경우에는
   Manager가 candidate/reference/DB identity와 pre receipt를 다시 검증한 fixed
   fresh-300-finalize one-shot만 실행할 수 있다. generic Alembic command, `stamp`, backup
   restore, old image restart는 이 경계의 대안이 아니다.
3. Manager가 catalog/seed/privileged/runtime receipt와 application DB identity를 다시 확인한 뒤
   root-owned read-only final permit을 atomically publish한다.
4. Manager가 별도 Dagster metadata DB system ID/name/OID/owner/login과 최소권한 role 속성,
   paired receipt,
   Dagster image/config digest를 확인해 metadata identity permit을 publish한다. 같은 candidate
   image의 fixed storage migration이 그 permit을 검증한 뒤에만 Dagster metadata를 전진시킨다.
5. API가 application permit과 raw `public.alembic_version = 300`을 확인해 health가 된 뒤,
   Manager가 Map UI·Dagster webserver·Dagster daemon을 candidate image로 기동한다. 두 Dagster
   runtime은 application permit과 metadata permit을 모두 검증한다.

따라서 production API/Dagster의 service recreate는 migration이나 DB recovery를 수행하지
않는다. final permit, raw revision, candidate image, DB identity 중 하나라도 불일치하면
Map service는 fail-closed하며 writer fence를 유지한 새 forward-fix candidate가 필요하다.
local-dev `dagster-db-init`는 `kor_travel_map_dagster` metadata DB 존재와 local identity permit만
보장하며 production authority가 아니다. `dagster`는
Dagster webserver, `dagster-daemon`은 schedule/sensor daemon이다. `rustfs-init`는
`kor-travel-map`과 `kor-travel-map-uploads` bucket을 생성한다. Manager가 띄우는 공용 DB
형상(ADR-103)은 Docker Manager production flow만 기동하며 standalone local launcher에서는 거부한다.

Compose healthcheck 기준은 다음과 같다.

- `api`: 컨테이너 내부 `GET /health`
- `frontend`: 컨테이너 내부 Next.js root(`:12705`)
- `dagster`: 컨테이너 내부 Dagster webserver root

`frontend`는 `api`가 `service_healthy`가 된 뒤 시작한다. `docker compose ps`에서
`api`, `frontend`, `dagster`가 `healthy`인지 확인한 뒤 smoke를 진행한다.

## 5. 사전 준비된 로컬 venv smoke 기동

Docker fresh/normal 경로로 application `300`, dedicated metadata DB와 Dagster storage
migration을 먼저 완료한 뒤 현재 `.venv`와 npm workspace를 smoke할 때만 다음을 사용한다.

```bash
npm run admin:stack
```

이 명령은 strict `local-dev`와 loopback DB만 허용하고, application revision/metadata
identity·storage 준비 상태를 읽기 전용으로 검사한다. DB 생성, Alembic upgrade, Dagster
storage migration 또는 production permit 소비는 하지 않는다. 검증 뒤 `12701`, `12705`,
`12702` 점유 프로세스를 종료하고 API, Next.js dev,
Dagster webserver, Dagster daemon을 백그라운드로 시작한다. 로컬 `DAGSTER_HOME`
기본값은 `.dagster`이며, 실행 때마다 `docker/dagster.yaml`을
`$DAGSTER_HOME/dagster.yaml`로 설치해 Docker와 같은 `storage.postgres`
(`KOR_TRAVEL_MAP_DAGSTER_PG_URL`) instance config를 공유한다. 사전 준비된
`kor_travel_map_dagster`가 없거나 identity/storage 검증에 실패하면 즉시 중단하므로
schedule/run/event metadata가 `$DAGSTER_HOME` 아래 SQLite로 폴백하면 회귀다. 로그는 기본
`.codex_tmp/admin-stack/`에
남는다.

`admin:stack`도 API 전용 `packages/kor-travel-map-api/.env`를 필수로 읽는다. API는
package 디렉터리를 cwd로 사용하고 scoped API 설정+DB/object-store 공유 설정만 받으며,
frontend는 `NEXT_PUBLIC_*`와 UI/BFF 설정만 받는다. 두 process는 빈 환경에서 allowlist를
채우므로 root `.env`의 provider loader credential을 상속하지 않는다. Dagster
webserver/daemon만 main `KOR_TRAVEL_MAP_*` provider 설정을 받는다. root
`KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET`이 비어 있거나 주변 공백을 포함하면 process를 시작하기
전에 실패하고, launcher가 검증된 같은 값을 두 process에 각각 주입한다.
상대 `KOR_TRAVEL_MAP_API_BACKUP_ROOT`는 project root 기준 절대경로로 정규화한다. API env의
inline comment와 root proxy secret 주변 공백도 모호한 값으로 간주해 기동 전에 거절한다.

## 6. 스모크

```bash
curl -fsS http://127.0.0.1:12701/health
curl -fsS -I http://127.0.0.1:12705/ | sed -n '1,8p'
curl -fsS -I http://127.0.0.1:12702/ | sed -n '1,8p'
curl -fsS -I http://127.0.0.1:12101/ | sed -n '1,8p' || true
docker compose ps
```

RustFS console은 `http://127.0.0.1:12105`다. 접근 키는 `.env`의
`KOR_TRAVEL_MAP_OBJECT_STORE_ACCESS_KEY_ID` /
`KOR_TRAVEL_MAP_OBJECT_STORE_SECRET_ACCESS_KEY`를 사용한다.

Dagster `definitions`의 일부 provider asset resource는 운영 구현이 주입되기 전까지
missing resource로 남는다. UI와 code location 로딩은 가능하고,
`offline_upload_store`는 RustFS/S3 기본 resource가 구현되어 있다. 실제 live provider
client resource wiring은 후속이다.

## 7. 중지

```bash
docker compose down
npm run ports:stop
```

로컬 `npm run admin:stack`으로 띄운 `dagster-daemon`은 포트를 열지 않으므로 필요하면
pid 파일로 종료한다. 다음 `admin:stack` 실행도 같은 pid 파일을 보고 이전 daemon을
먼저 정리한다.

```bash
kill "$(cat .codex_tmp/admin-stack/dagster-daemon.pid)" 2>/dev/null || true
rm -f .codex_tmp/admin-stack/dagster-daemon.pid
```

볼륨까지 지울 때만 다음을 사용한다.

```bash
docker compose down -v
```

## 8. 백업 보존·감사 (복원 비지원)

`300` baseline의 backup은 감사·사고 분석용 artifact다. 생성은 `npm run docker:backup`만
지원하며, 생성 전 API·frontend·Dagster writer를 멈춘다. 산출물 구성과 읽기 전용 검증은
[`../backup-restore.md`](../backup-restore.md)가 정본이다.

`npm run docker:restore`, staging restore, hot-swap, PITR, dump import, volume 교체,
`alembic downgrade`와 수동 version-table 편집은 현재 배포물의 지원 경로가 아니다. retire된
HTTP restore URI는 인증 뒤 `410 RESTORE_UNSUPPORTED`, retire된 shell entrypoint는 exit code
`2`로 끝난다. 기존 `0236 → 300` in-place 전환은 지원하지 않으며, 이전 revision 복구도
release 경로가 아니다.

### 8.1 vNext production cutover gate

현재 cutover는 forward-only다. target ADR·DDL·OpenAPI SHA와 KTM/PinVi compatible image를
먼저 고정하고, API mutation·Dagster·admin write·outbox relay를 fence해 active writer `0`과
queue/drain 상태를 확인한다. immutable candidate에서 shadow row count·checksum·FK·semantic
duplicate `0`, typed principal `401/403/422`, read/write smoke와 UI login을 검증한 뒤에만
새 image를 연다. 실패 또는 ambiguity에서는 writer fence를 유지하고 원인을 기록한 다음
`300` 위의 forward fix 후보를 별도 검증한다.

### 8.2 [보존 이력 · 실행 금지] weather 0060 semantic UNIQUE cutover

아래는 retired `0059`/`0060` chain의 과거 기록이다. active graph가 `300` 단일 root로
바뀐 현재에는 **어느 SQL·Docker·Alembic 명령도 실행하면 안 된다.** 특히 이 절에 보이는
restore/PITR·구 image·old revision 언급은 현행 복구 절차가 아니며, 현재 정책은
[`../backup-restore.md`](../backup-restore.md)를 따른다.

0060은 dedup과 UNIQUE 사이에 writer가 들어오는 것을 허용하지 않는다. 아래 절차는 API mutation,
Dagster schedule/sensor/manual/backfill ingress를 service 단위로 막고, migration의 DB lock을 마지막
불변식으로 사용한다. frontend까지 멈춰 admin write 진입점을 닫는다.

```bash
docker compose stop frontend api dagster dagster-daemon
test -z "$(docker compose ps --status running -q frontend api dagster dagster-daemon)"
```

DB에서 기존 write transaction, semantic duplicate, 제약 위반, index/constraint 상태를 확인한다.
첫 쿼리가 0행이 아니면 임의 종료하지 말고 소유 작업을 drain/취소한 뒤 다시 확인한다.

```sql
SELECT a.pid, a.application_name, a.state, l.mode
FROM pg_locks l
JOIN pg_stat_activity a ON a.pid = l.pid
WHERE l.relation = 'feature.feature_weather_values'::regclass
  AND l.granted
  AND l.mode IN (
      'RowExclusiveLock', 'ShareRowExclusiveLock',
      'ExclusiveLock', 'AccessExclusiveLock'
  );

SELECT c.relname, i.indisvalid, i.indisready, i.indisunique
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_index i ON i.indexrelid = c.oid
WHERE n.nspname = 'feature'
  AND c.relname = 'uq_weather_value_identity';

SELECT count(*) AS duplicate_losers
FROM (
    SELECT row_number() OVER (
        PARTITION BY feature_id, provider, weather_domain, forecast_style,
                     metric_key, issued_at, valid_at, observed_at
        ORDER BY collected_at DESC NULLS LAST,
                 updated_at DESC NULLS LAST,
                 weather_value_key DESC
    ) AS rn
    FROM feature.feature_weather_values
) ranked
WHERE rn > 1;

SELECT count(*) FILTER (
           WHERE valid_from IS NOT NULL AND valid_until IS NOT NULL
             AND valid_from > valid_until
       ) AS range_violations,
       count(*) FILTER (
           WHERE jsonb_typeof(payload) <> 'object'
       ) AS payload_violations,
       count(*) FILTER (
           WHERE source_record_key IS NOT NULL
             AND NOT EXISTS (
                 SELECT 1 FROM provider_sync.source_records AS sr
                 WHERE sr.source_record_key = w.source_record_key
             )
       ) AS orphan_source_records
FROM feature.feature_weather_values AS w;

SELECT conname, convalidated
FROM pg_constraint
WHERE conrelid = 'feature.feature_weather_values'::regclass
  AND conname IN (
      'ck_weather_value_range',
      'ck_weather_value_payload_object',
      'fk_weather_value_source_record'
  )
ORDER BY conname;
```

migration 전 세 violation count는 모두 0이어야 한다. 0이 아니면 실행하지 말고 authoritative
source와 대조한 승인된 data repair 또는 cutover 전 backup/PITR 복원을 선택한다. 임의 삭제·NULL
치환으로 통과시키지 않는다. migration도 같은 위반을 writer lock 아래 재검사해 destructive
commit 전에 SQLSTATE `23514`로 실패한다.

migration은 5초 안에 `SHARE ROW EXCLUSIVE`를 얻지 못하면 전체 rollback한다. lock을 얻은 뒤
dedup과 non-concurrent UNIQUE를 같은 transaction에서 commit한다. 과거 실패의 동명 index/constraint는
그 전에 5초 timeout의 짧은 autocommit DDL로만 정규화해 main build 동안 `ACCESS EXCLUSIVE`를
보유하지 않는다. fresh 0059에는 정리 DDL이 없다. 따라서 새 실행은 INVALID index를 남기지 않는다. 세 VALIDATE도
각각 session-level 5초 lock timeout을 적용하고 성공·실패 뒤 RESET한다.

배포할 API image ID와 OCI revision, root-only runtime env snapshot, compose network를 먼저 exact
검증한다. tag나 mutable compose build를 migration 입력으로 쓰지 않는다. 다음 immutable image
명령을 `upgrade` 한 번과 read-only 확인에 동일하게 사용한다.

```bash
readonly MAP_API_IMAGE_ID='sha256:<64-hex-image-id>'
readonly MAP_NETWORK='<compose-project>_default'
readonly MAP_API_ENV_FILE='/root/<root-only-api-runtime-env>'

sudo test "$(stat -c '%U:%G %a' "$MAP_API_ENV_FILE")" = 'root:root 600'
sudo docker image inspect "$MAP_API_IMAGE_ID" \
  --format '{{index .Config.Labels "org.opencontainers.image.revision"}}'
sudo docker run --rm --pull never --network "$MAP_NETWORK" \
  --env-file "$MAP_API_ENV_FILE" --entrypoint alembic \
  "$MAP_API_IMAGE_ID" upgrade head
sudo docker run --rm --pull never --network "$MAP_NETWORK" \
  --env-file "$MAP_API_ENV_FILE" --entrypoint alembic \
  "$MAP_API_IMAGE_ID" current
sudo docker run --rm --pull never --network "$MAP_NETWORK" \
  --env-file "$MAP_API_ENV_FILE" --entrypoint alembic \
  "$MAP_API_IMAGE_ID" heads
sudo docker run --rm --pull never --network "$MAP_NETWORK" \
  --env-file "$MAP_API_ENV_FILE" --entrypoint alembic \
  "$MAP_API_IMAGE_ID" check
```

`current`와 유일한 `heads`가 같고 `check`가 성공한 뒤 다음을 모두 확인한다.

```sql
SELECT i.indisvalid, i.indisready, i.indisunique, i.indnullsnotdistinct
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_index i ON i.indexrelid = c.oid
WHERE n.nspname = 'feature'
  AND c.relname = 'uq_weather_value_identity';

SELECT conname, convalidated
FROM pg_constraint
WHERE conrelid = 'feature.feature_weather_values'::regclass
  AND conname IN (
      'ck_weather_value_range',
      'ck_weather_value_payload_object',
      'fk_weather_value_source_record'
  )
ORDER BY conname;

SELECT count(*) AS duplicate_losers
FROM (
    SELECT row_number() OVER (
        PARTITION BY feature_id, provider, weather_domain, forecast_style,
                     metric_key, issued_at, valid_at, observed_at
        ORDER BY collected_at DESC NULLS LAST,
                 updated_at DESC NULLS LAST,
                 weather_value_key DESC
    ) AS rn
    FROM feature.feature_weather_values
) ranked
WHERE rn > 1;

SELECT count(*) FILTER (
           WHERE valid_from IS NOT NULL AND valid_until IS NOT NULL
             AND valid_from > valid_until
       ) AS range_violations,
       count(*) FILTER (
           WHERE jsonb_typeof(payload) <> 'object'
       ) AS payload_violations,
       count(*) FILTER (
           WHERE source_record_key IS NOT NULL
             AND NOT EXISTS (
                 SELECT 1 FROM provider_sync.source_records AS sr
                 WHERE sr.source_record_key = w.source_record_key
             )
       ) AS orphan_source_records
FROM feature.feature_weather_values AS w;
```

> 아래 판정·SQL은 0060 당시 사고 분석용 보존 이력이다. active `300` production에서
> 실행하거나 generic migration/restore 절차로 재사용하지 않는다.

정상은 index boolean 네 값과 세 `convalidated`가 모두 true이고 **post-check의**
`duplicate_losers=0`, violation 세 값이 모두 0이다. 최초 preflight의 duplicate 수는 migration이
제거할 예상 loser이므로 0보다 클 수 있다. 실패하면 service fence를 유지하고 Alembic
current, 위 index, 세 constraint validity를 다시 캡처한다.

- violation이 하나라도 남았던 경우 당시에는 같은 corrupt row를 둔 재시도를 금지하고
  authoritative source 기반 repair를 요구했다. active `300`에서는 이 old restore/PITR 경로를
  사용하지 않고 새 forward-fix candidate와 fresh 검증 자원으로 진행한다.
- current가 0059인데 valid UNIQUE와 NOT VALID/일부 VALID constraint가 있으면 VALIDATE lock timeout
  등 autocommit 뒤 실패였다는 과거 판정이다. 당시 `upgrade head` 재실행 절차는 active `300`에서
  실행 금지다. 현재는 fixed fresh root/finalize executable과 Manager journal만 허용한다.
- 동명 INVALID index가 있으면 과거 concurrent 구현의 잔재다. 다음 원자 cleanup 뒤 preflight와 같은
  immutable image migration을 재실행한다.

```sql
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE feature.feature_weather_values IN SHARE ROW EXCLUSIVE MODE;
DROP INDEX IF EXISTS feature.uq_weather_value_identity;
COMMIT;
```

새 API/Dagster image와 migration head/check, semantic upsert smoke가 모두 성공한 뒤에만
Dagster web/daemon→API→frontend 순서로 재기동한다. 구 writer image는 다시 기동하지 않는다.

0060 `alembic downgrade`도 당시부터 지원하지 않았다. active `300`은 이전 revision DB와 구
API·Dagster image를 복원하는 운영 계획 자체가 없으며, writer fence를 유지한 새 forward-fix
candidate만 허용한다.

## 9. T-108 양 노드 배포 경계

T-108의 양 노드 운영은 같은 image tag를 N150 16GB(x86_64)와 Odroid M1S(ARM64)에 배포할
수 있게 만드는 데서 닫는다. 사용자 재지시에 따라 **streaming replication은 하지 않는다**.
백업 artifact는 감사·사고 분석용으로만 보존하며, 복원 또는 hot-swap 훈련은 지원하지 않는다.

권장 배치:

| 노드                                | 역할      | platform      |
| ----------------------------------- | --------- | ------------- |
| N150 16GB / NVMe 1TB / Ubuntu 26.04 | 운영 후보 | `linux/amd64` |
| Odroid M1S                          | 운영 후보 | `linux/arm64` |

두 노드는 같은 registry tag를 pull한다. 어느 노드를 실제 active host로 둘지는 외부
운영 runbook에서 결정한다. Postgres streaming replication, 자동 failover, VIP/DNS 전환,
RustFS 다중 노드 복제는 이 저장소 T-108 범위에 넣지 않는다.
