# 배포 메모

본 문서는 ADR-045/047/056 기준 독립 kor-travel-map app 배포의 현재 1차 기준이다.
`300` baseline부터 backup은 보존·감사 artifact이고 restore/hot-swap/PITR 경로는 지원하지
않는다. current admin surface는 backup artifact 조회·생성만 제공하고 retire된 restore URI는
인증 뒤 `410 RESTORE_UNSUPPORTED`를 반환한다. `T-108`로 N150 16GB(x86_64)와 Odroid
M1S(ARM64) 양쪽 배포를 위한 multi-platform Docker build 절차를 추가했다. 사용자
재지시에 따라 **streaming replication은 하지 않는다**.

## 서비스

| 서비스 | 기본 포트 | 역할 |
|--------|-----------|------|
| `api` | `12701` | `kor-travel-map-api` FastAPI, OpenAPI/public/admin/debug/ops 라우터 |
| `frontend` | `12705` | Next.js admin UI |
| `dagster` | `12702` | kor-travel-map-owned Dagster UI/code location |
| `postgres` | standalone host `5432` · **n150 prod 공용 `11000`**(이전 창 전까지 `12700`) | 독립 `kor_travel_map` PostGIS DB(prod는 공용 instance 안의 전용 DATABASE, ADR-103). 아래 ⚠️ |
| `rustfs` | API `12101`, console `12105` | S3 호환 객체 저장소(선택, backup 대상) |

> ⚠️ **postgres 포트는 배포 형태에 따라 다르다.**
>
> | 형태 | 포트 | listen | 비고 |
> |---|---|---|---|
> | 저장소 standalone compose | `5432` | 컨테이너 기본 | 로컬 개발·CI |
> | **n150 prod** | **`11000`** | **`127.0.0.1` 전용** | `kor-travel-shared-postgres` 안의 DB `kor_travel_map`·`kor_travel_map_dagster`, host network (ADR-103) |
> | n150 prod, 이전 창 전까지 | `12700` | `127.0.0.1` 전용 | `kor-travel-map-postgres`. 이전 뒤 퇴역, PGDATA 보존 |
>
> prod는 세 단계로 옮겼다. 2026-08-15 커토버(#46)가 kor-travel-geo와 공유하던
> 인스턴스에서 map 전용 인스턴스(`12703`)로 뺐고, 2026-08-17에 **네 프로젝트를 각각
> 전용 인스턴스로 나누면서** 포트를 대역 규칙에 맞춰 `12700`으로 옮겼다. 2026-09-28
> 소유자가 map도 공용 instance로 옮기기로 결정했다(ADR-103, Manager ADR-53 — 이전은
> Manager의 이전 창에서 한다).
>
> **왜 DB만 나누는 것으로 부족했나** — role·ACL·확장은 DB가 아니라 **cluster 전역**이라
> DB를 나눠도 principal이 격리되지 않는다. map을 전용 인스턴스로 옮긴 뒤에도 통합
> 인스턴스에 `ktm_` 역할 7개가 남아 있었고, map migrator 자격증명으로
> `kor_travel_geo`(33GB)에 실제로 접속됐다. 같은 이유가 docker-manager ADR-35가
> map을 분리한 근거였다. ADR-103은 그 격리를 instance 대신 **DB ACL**로 한다 — Manager가
> Map DB의 PUBLIC CONNECT를 닫아 다른 프로젝트 role은 CONNECT할 수 없다. role 이름이
> cluster 전역을 점유하는 것은 받아들인 위험이다.
>
> ⚠️ **prod에 `5432`를 듣는 것은 이제 없다.** 옛 문서를 보고 `5432`로 붙으면 연결
> 자체가 실패한다(예전에는 조용히 geo 인스턴스에 붙었다). 자세히는
> `docs/integration-map.md`.

**호스트 `12xxx` 대역 배치**(2026-08-17 n150 실측, `121xx`~`124xx`는 2026-12-22에 다시 확인). 새 포트를 잡을 때는 자기 프로젝트의
100번대 안에서 고른다 — 대역을 넘으면 다른 프로젝트와 충돌한다.

| 대역 | 소유 | 사용 중 |
|---|---|---|
| `121xx` | RustFS·관측 스택 | 12101 S3 · 12102 Prometheus · 12103 cAdvisor · 12104 Grafana · 12105 RustFS console |
| `122xx` | kor-travel-weather | odroid에서 쓴다 |
| `123xx` | kor-travel-transport | odroid에서 쓴다 |
| `124xx` | kor-travel-forest(예정) | 배정은 Manager #753에 있고 아직 병합 전이다. 지금 이 대역에서 듣는 서비스는 없다 |
| `125xx` | kor-travel-geo | **12500 postgres** · 12501 api · 12502 dagster · 12505 ui |
| `126xx` | kor-travel-concierge | **12600 postgres** · 12601 api · 12602 mcp · 12605 web |
| **`127xx`** | **kor-travel-map** | **12700 postgres**(이전 창 전까지) · 12701 api · 12702 dagster · 12705 ui |
| `128xx` | PinVi | **12800 postgres** · 12801 api · 12802 dagster · 12805 web |
| `129xx` | kor-travel-docker-manager 자체 | 12901 api · 12905 web |

**DB는 각 대역의 `x00`이었다** (2026-08-17). 그 뒤 geo·concierge·pinvi(와 weather·transport)는
공용 instance `11000`으로 모였고 `12500`·`12600`·`12800`은 퇴역했다. map의 `12700`도 ADR-103의
이전 창에서 퇴역한다 — 대역 `x00`은 비워 두되 다른 용도로 재사용하지 않는다(옛 문서·스크립트가
그리로 붙으면 조용히 엉뚱한 것에 닿는다). 새 포트를 잡을 때는 자기 프로젝트의 100번대 안에서 고른다.

Prometheus 성능 메트릭은 별도 포트를 열지 않고 `api`의 같은 host 포트 `12701`에서
`GET /metrics`로 노출한다. 이 endpoint는 공개 REST(`/v1/features`·`/v1/categories`·
`/v1/providers`·`/v1/public`), `/admin`, `/ops`, `/debug`, system route의 HTTP 요청
수/지연 시간/응답 크기/예외와 DB query 수/지연 시간을 함께 제공한다.
pool 체크아웃 대기 histogram(`kor_travel_map_db_pool_wait_seconds`)과 사용 중 연결·overflow
gauge(`kor_travel_map_db_pool_checked_out`·`_overflow`, scrape 때 읽는다)도 같은 endpoint다(T-READ-02).

**느린 요청 로그는 지표와 별개다**(T-READ-02). `KOR_TRAVEL_MAP_API_SLOW_REQUEST_LOG_MS`(기본 `1000`)
이상 걸린 요청마다 logger `kortravelmap.api.slow_request`가 WARNING 한 줄을 남긴다 —
`slow_request method=… route=<route template> status=… duration_ms=… db_statements=… db_ms=…
pool_waits=… pool_wait_ms=… request_id=…`. query string·header 값·좌표는 쓰지 않는다. 운영 값은
기본 `1000`을 그대로 쓴다(compose에 따로 둘 필요가 없다). 로그가 너무 많으면 문턱을 올리고, `0`은
끈다. 운영에서 `/metrics`를 켜는 것(token 포함)은 Manager `T-READ-MGR-03`, 긁는 것은
`T-READ-MGR-02`다.

**공개 읽기 요청 마감**(T-READ-03). 공개 읽기 route(계획 §8.4 T-READ-03 변경 9)는 요청 도착에서 센
`KOR_TRAVEL_MAP_API_PUBLIC_READ_BUDGET_MS`(기본 `4500`) 안에 끝나지 않으면 503 `READ_TIMEOUT`, pool
체크아웃을 `KOR_TRAVEL_MAP_API_PUBLIC_READ_POOL_WAIT_MS`(기본 `2000`) 안에 못 하면 503 `POOL_BUSY`다.
`GET /v1/public/festivals/monthly`만 `…_SLOW_BUDGET_MS`(기본 `14000`)다. **PinVi가 이 두 code를 다시
보내지 않는 판(PinVi `T-READ-PIN-04`)이 운영에 있기 전에는 이 판을 배포하지 않는다** — 그 전에는 멈춘
요청 하나가 무거운 질의 세 번이 된다. 되돌림은 세 값 `0`(종전 동작).

`kor-travel-docker-manager` 관측 스택은 Prometheus `12102`, cAdvisor Exporter
`12103`, Grafana `12104`를 사용한다. 앱은 Prometheus로 능동 연결하지 않고
pull scrape 대상이 된다.

`/metrics`는 scrape identity 경계다(ADR-066 결정 4, T-VN-02).
`KOR_TRAVEL_MAP_API_METRICS_TOKEN`이 설정되면 `Authorization: Bearer <token>`이
일치해야 하고, production profile은 metrics endpoint 활성 시 이 token(앞뒤 공백
없는 32자 이상, admin secret·service/ops token과 다른 값)을 필수화한다 —
compose는 host env `KOR_TRAVEL_MAP_API_METRICS_TOKEN`을 hard-require로 전달한다.
token 미설정 local-dev는 기존 open scrape를 유지한다.

**수집은 이미 연결돼 있다.** Manager의 `config/prometheus/prometheus.yml`에 `kor-travel-map-api` job(`127.0.0.1:12701`, Bearer 인증)이 있다(Manager
`17d17ff0`, 2026-12-21). 2026-12-22 운영 Prometheus에서 이 대상이 `up`인 것을 확인했다. job은 Manager의 `config/docker-targets.yml`에서 만들어지므로 손으로
더하거나 고치지 않는다.

token은 Manager `.env`의 `KOR_TRAVEL_MAP_API_METRICS_TOKEN` 하나다. Manager compose가 같은 값을 map-api 환경 변수와 Prometheus의 compose secret
`kor-travel-map-metrics-token`에 넣는다. 값을 바꾸면 두 컨테이너를 함께 다시 만든다. 한쪽만 바꾸면 수집이 401로 실패한다. `prometheus.yml`에 token을 직접
쓰지 않는다.

`kor-travel-docker-manager`가 인프라를 이미 구동하는 환경에서는 kor-travel-map의
local `postgres`/`rustfs` 서비스를 함께 띄우면 포트가 충돌한다. 이 형상은 standalone
`scripts/docker-up.sh`가 아니라 Docker Manager의 application/metadata permit 발급과 actual
candidate image 검증을 거친 production flow로만 API, Web UI와 Dagster를 올린다.

⚠️ **연결 대상 포트는 `5432`가 아니다.** map의 DB는 docker-manager의 공용 PostgreSQL
**`11000`** 안의 전용 DATABASE다(ADR-103 — 이전 창 전까지는 전용 인스턴스 `12700`). 포트는
Manager가 렌더한 DSN이 정본이다 — 손으로 적지 않는다. RustFS만 `12101`로 그대로다. 옛 문서를
보고 `host.docker.internal:5432`로 붙으면 연결 자체가 실패한다 — 그 포트를 듣는 것이 없다.

`api`, `frontend`, `dagster`는 Docker compose healthcheck를 가진다. `frontend`는
`api`의 `service_healthy` 이후 시작한다.

## 최소 배포 절차

```bash
cp .env.example .env
chmod 600 .env
cp packages/kor-travel-map-api/.env.example packages/kor-travel-map-api/.env
chmod 600 packages/kor-travel-map-api/.env
npm run docker:build
npm run docker:up
```

스모크는 `docs/runbooks/docker-app.md` §6을 따른다.

> **dev vs prod**: 위 `npm run docker:*`는 **이 저장소에서 직접 띄우는 dev/standalone
> 경로**다(기본 Docker host 네트워크 + `127.0.0.1`의 12xxx 고정 포트 + 포트 가드 —
> `docs/dev-environment.md` §0). **prod는 `kor-travel-docker-manager`로 기동하고 공식
> 도메인(reverse proxy, 아래 §프로덕션 도메인)을 적용한다.** 별도 지시가 없으면 dev를
> 의미한다. host 모드를 끄려면 `KOR_TRAVEL_MAP_DOCKER_NETWORK=bridge`.
frontend 이미지는 루트 `package-lock.json`과 exact npm 12.2.3의 clean `npm ci`로 재현 가능한
workspace 의존성 설치를 사용한다. install은 Redocly patch, `npm ls --all --json`
0-problem tree-integrity verifier까지 통과해야 한다. 이미지 최적화는 쓰지 않으며, 완성된 이미지에
개발 도구가 들어가지 않았는지는 `scripts/check-frontend-image.sh`가 확인한다.

## T-108: 양 노드 배포 자동화

운영 하드웨어는 **N150 16GB / NVMe 1TB / Ubuntu 26.04** 노드와 **Odroid M1S**
노드를 병행 대상으로 둔다. Docker image는 `linux/amd64`와 `linux/arm64`를 같은 tag로
빌드해 registry에 push한다.

```bash
KOR_TRAVEL_MAP_IMAGE_TAG="$(git rev-parse --short=12 HEAD)" \
  npm run docker:buildx
```

buildx는 clean 여부를 검증할 수 없는 worktree와 dirty worktree를 모두 거부한다. 실제 Docker
context는 worktree `.`이 아니라 exact 40자 HEAD의 `git archive`로 한 번 고정하므로 ignored
파일이나 순차 build 도중 변경이 image에 섞이지 않는다. API·admin·Dagster web·daemon image
모두 같은 HEAD를 build arg와 `org.opencontainers.image.revision` label로 강제한다. runtime의
일곱 image ID를 핀된 세대와 대조하는 것은 Manager가 맡는다(ADR-102 결정 6 — ADR-094의 C7
attestation은 걷어냈다). C7·D2 러너는 Map 네 runtime의 revision label이 기대 commit인지만
`docker inspect`로 다시 본다.

기본 image 이름은 다음과 같다.

| 서비스 | 기본 image |
|--------|------------|
| `api` | `ghcr.io/digitie/kor-travel-map-api:<tag>` |
| `frontend` | `ghcr.io/digitie/kor-travel-map-admin:<tag>` |
| `dagster`, `dagster-daemon` | `ghcr.io/digitie/kor-travel-map-dagster:<tag>` |

로컬 단일 platform 검증만 할 때는 다음처럼 `--load` 경로를 쓴다.

```bash
KOR_TRAVEL_MAP_DOCKER_PLATFORMS=linux/amd64 \
KOR_TRAVEL_MAP_BUILDX_OUTPUT=docker \
  npm run docker:buildx
```

registry에 push하지 않고 OCI archive를 남길 때는 출력 디렉터리를 지정한다. API·admin·Dagster는
서로 다른 파일로 생성되며 Dagster archive 하나가 web·daemon 두 tag를 함께 가진다.
이전 단일 파일 변수 `KOR_TRAVEL_MAP_BUILDX_OCI_PATH`는 제거됐으며, 설정된 채로 실행하면
예상 artifact를 잃지 않도록 migration 오류로 중단한다.

```bash
KOR_TRAVEL_MAP_BUILDX_OUTPUT=oci \
KOR_TRAVEL_MAP_BUILDX_OCI_DIR=dist/kor-travel-map-images-oci \
  npm run docker:buildx
```

두 노드에 같은 tag를 배포할 수 있게 image manifest만 맞춘다. Postgres streaming
replication은 하지 않는다. backup artifact는 감사·사고 분석용으로만 보존하며, 공유
RustFS의 운영 절차는 `kor-travel-docker-manager` 정본을 따른다.

## 백업 보존·감사 (복원 비지원)

백업 대상은 PinVi와 분리된 `kor_travel_map` app DB, `kor_travel_map_dagster` Dagster
metadata DB, RustFS volume의 3종 묶음이다. cold backup은 write path를 멈춘 뒤 실행한다.

```bash
docker compose stop api frontend dagster dagster-daemon rustfs
npm run docker:backup
```

산출물의 의미·read-only 검증·금지된 수동 변경은 `docs/backup-restore.md`를 따른다.
`npm run docker:restore`, dump import, volume 교체, hot-swap, PITR, archive Alembic replay와
수동 version-table SQL은 지원되지 않는다.

## vNext write-fence cutover (forward-only)

vNext schema/API 전환은 일반 image 교체가 아니라 forward-only data contract 전환이다. 배포 전
정본·감사·파생 데이터를 분류하고, immutable candidate의 isolated fresh acceptance 또는
controlled handoff와 shadow checksum을 검증한다. upstream 재수집은 closed feed, quota, 3년
weather 이력을 대신하는 복구책으로 취급하지 않는다.

배포 순서는 다음과 같다.

1. target ADR·DDL·OpenAPI SHA와 KTM/PinVi compatible commit pair를 freeze한다.
2. PinVi typed consumer를 비활성 상태로 선배포하고 contract smoke를 통과시킨다.
3. write fence를 열기 전에 background writer, Dagster, API mutation, outbox relay를 모두 식별한다.
4. fence 또는 검증된 delta capture를 활성화하고 drain 뒤 backup/checksum을 남긴다.
5. shadow backfill 검증 후 KTM DB/API를 전환하고 PinVi 기능을 활성화한다.
6. 양방향 smoke와 reconciliation을 통과한 뒤 soak한다. legacy column/table/alias 제거는 별도 PR이다.

실패 또는 identity/lineage ambiguity가 생기면 writer fence를 유지하고 forward-fix candidate를
새 transaction에서 검증한다. old snapshot, PITR, old image, Alembic downgrade를 통한 rollback은
허용하지 않는다. lock acquisition timeout과 실제 중단 시간은 별도로 기록한다.

## 이전 이미지로 되돌릴 때의 공개 명단 버전

2026-12-22 수정(#1710)부터 찾아가는 양조장과 100대 명산의 공개 버전은 명단 행의 버전에 항목 버전의 합을 더한 값이다. 그 전 이미지로 되돌리면 공개 버전이 줄어든다(예: 120 →
1). PinVi는 가진 것보다 낮은 버전을 거절하므로 두 명단의 갱신이 계속 실패한다. 이미 가져온 명단은 그대로 남는다.

- 되도록 되돌리지 않고 앞으로 고친다. 되돌릴 이미지를 새로 만들 수 있으면 `_SERVICE_COLLECTION_REVISION_SQL`의 합산 식은 남긴다.
- 그 전 이미지로 되돌려야 하면, 되돌린 동안 PinVi에서 두 명단을 새로 가져오지 않는다. 그 이미지는 양조장 수집도 권한 오류로 실패하므로 항목은 바뀌지 않는다.
- 이 수정이 든 이미지를 다시 배포하면 풀린다. 항목 버전은 DB에 남아 있어 공개 버전이 전과 같거나 높다. DB를 손으로 고치지 않는다.

## 마이그레이션 483 (지도 조회 색인) 배포

483은 `feature.feature_cluster_points`에 색인 셋을 더한다(#1718). 만드는 동안 이 표의 쓰기가 기다리므로 적재를 멈추고 적용한다.

1. 마이그레이션이 끝나면 되도록 적재를 다시 열기 전에 아래를 한 번 돌린다. 트랜잭션 안에서는 돌지 않으므로 `-c`를 나눈다.

   ```bash
   psql … -c "SET ROLE ktm_feature_schema_owner" -c "VACUUM (ANALYZE) feature.feature_cluster_points"
   ```

   표의 주인이 `ktm_feature_schema_owner`다. 주인이 아닌 로그인으로 돌리면 `WARNING: permission denied to vacuum …`만 나오고 **건너뛴 채 종료 코드 0**으로 끝난다. 경고가 없는지 확인한다.

   그 전에 돌릴 자리가 없으면(`rot-pair.sh`는 배포가 끝나면 적재를 스스로 다시 연다) 뒤에 돌려도 된다. 일반 VACUUM은 읽기와 쓰기를 막지 않는다.

   정리되지 않은 표에서는 도심의 분류 조회가 전보다 느렸고(181 → 320 ms, 개발 PC), 돌린 뒤에는 비슷하거나 빨랐다. 자동 VACUUM은 바로 돌지 않을 수 있다.
2. Map은 앞으로 고친다. 함께 올린 geo만 되돌릴 수 있다. downgrade가 없고, 옛 이미지는 마이그레이션 head가 달라 뜨지 못한다. 색인이 문제면 새 마이그레이션에서 지우고, 조회가 문제면 SQL을 고친 새 이미지를 낸다.

## 마이그레이션 490 (교통 조회 키, 검색 별칭) 배포

- 두 저장 프로시저의 본문을 바꾸고 별칭 두 줄을 넣는다. 표를 다시 쓰거나 색인을 만들지 않으므로 큰 표를 잠그지 않는다.
- 옛 이미지는 마이그레이션 head가 달라 490에서 바로 뜨지 못한다. 되돌릴 때는 새 이미지로 `alembic downgrade 489_public_api_key_limits`를 먼저 하고 옛 이미지를
  띄운다. downgrade는 489의 본문을 되살리고 490이 넣은 별칭만 지운다.
- 이 버전은 관리자 목록 네 개의 `sort`를 더한다. 이것을 보내는 PinVi는 Map보다 먼저 띄우지 않는다. 옛 Map과는 정렬 요청이 실패하거나 기본 차례로
  나온다. 새 Map의 관리자 명세를 반영한 PinVi 변경은 Map을 배포하기 전에 병합해 둔다. 되돌릴 때는 PinVi를 먼저 되돌린다.

배포 뒤에 확인한다.

1. 관리자 장소 목록과 지도에서 시설 필터를 켠 조회와 끈 조회의 시간을 하나씩 잰다. 필터의 개선은 합성 자료에서만 쟀다. 수집이나 백업이 없을 때 읽기만 한다.
2. "십리대숲"으로 검색해 태화강 국가정원 십리대숲이 나오는지 본다.
3. 다음 정비 작업(`consistency_dedup_refresh`)의 기록에서 F11이 0건인지, 재투영 대기열과 행정코드 점검이 오류 없이 끝났는지 본다. 대표가 바뀐
   뒤 재투영할 값이 없는 장소는 다음 적재가 고칠 때까지 F11에 남는다. 0이 아니면 재투영 대기열과 그 장소의 마지막 적재 시각을 먼저 본다.
4. 첫 도시공원 적재에서, 관리번호·이름·주소가 같고 위치만 먼 공원은 식별 키가 좌표 기준으로 바뀌어 한 번 은퇴하고 새로 만들어진다. 은퇴한
   수가 이런 공원의 수와 맞는지 본다.

## 마이그레이션 491 (적재 완결 계산, 원천 트리거) 배포

- 함수와 프로시저 네 개의 본문을 바꾸고, 배포 기록 표의 검사 제약에 491을 더한다. 저장된 자료와 색인은 그대로다. 표를 막는 잠금은 행이 적은 배포
  기록 표에만 짧게 걸린다. 5초 안에 잠금을 얻지 못하면 바꾸지 않고 끝난다.
- 바꾸려는 본문이 490과 다르면 멈춘다. 이때는 DB의 본문이 왜 다른지 먼저 찾는다.
- 옛 이미지는 마이그레이션 head가 달라 491에서 바로 뜨지 못한다. 되돌릴 때는 새 이미지로 `alembic downgrade 490_place_reference_ownership`을 먼저 하고
  옛 이미지를 띄운다. 491 배포 영수증이 남아 있으면 490을 다시 올릴 때 검사 제약이 그 영수증을 거부한다. 따라서 491 이미지의
  배포 도구는 489 이하로 바로 내리거나 490을 거쳐 내리는 요청을 모두 거부한다. 영수증을 확인할 수 없는 오프라인 모드도 같다.
  옛 이미지의 도구에는 이 검사가 없으므로 490에서 더 내리지 않는다. 영수증은 보존한다.
- 적재나 정비가 도는 동안에는 배포하지 않는다.

배포 뒤 테마 규칙이 있는 데이터셋의 첫 적재에서 완결에 걸린 시간을 배포 전과 비교하고, 후보가 한꺼번에 빠지지 않았는지 본다.
완결 중에는 규칙 하나의 후보를 여섯 배열에 보관한다. 규칙 본문은 한 번만 보관하지만 후보 수와 원천 키 길이에 따라 배열은 커진다.
이전보다 큰 규칙을 추가할 때는 사본에서 가장 큰 규칙의 후보 수, 배열 크기, DB 프로세스의 메모리 사용량을 함께 확인한다.
배열 크기에는 해시 입력을 만들 때의 JSON과 정렬 공간이 포함되지 않는다.

## 찾아가는 양조장 첫 수집

1. API와 Dagster를 같은 버전으로 함께 배포한다. 합칠 때 남길 장소를 고르는 규칙은 API에, 비교 대상과 수집은 Dagster에 있다.
2. 첫 수집은 월간 일정을 기다리지 않고 관리자 갱신 요청으로 `datagokr_visiting_breweries`를 실행한다.
3. 실행 기록에서 `datagokr_visiting_breweries: 좌표 있음 N곳, 없음 M곳 (이름)`을 확인한다. 좌표가 없는 곳은 중복 검토 목록에 오르지 않으므로 기존 장소와 같은지 직접 본다.
4. 지번 주소로 좌표를 찾은 곳은 원문 주소의 읍면동과 저장된 법정동이 같은지 본다. geo의 지번 조회가 읍면을 비교하지 않아, 다른 면의 같은 이름 리를 돌려줄 수 있다.
5. 확인이 끝나면 월간 일정을 켠다. 기본으로 켜는 목록(`RUNNING_BY_DEFAULT_SCHEDULES`)에는 다음 PR에서 넣는다.

이전 버전으로 되돌린 동안에는 양조장 수집과 양조장이 든 쌍의 합치기를 멈춘다. 이전 버전은 먼저 있던 장소를 남기는 규칙을 모른다.

## T-VN-33 (0084~0091) 배포 — 단발·forward-only

(이 절은 T-VN-33 당시 기록이다. **현재 prod head는 `0232_tvn37d_notice_empty_range`**
— 2026-08-21 `0229`~`0232` 배포.) 그 시점 prod alembic head는 `0083`이었고 `0084`~`0091`이 한 번에 올라갔다. 되돌리는 revision은
없다(`0090`/`0091`의 `downgrade()`가 `RuntimeError`를 던진다). 아래는 이 구간에만
해당하는 사항이며, 위 ADR-075 절차와 함께 읽는다.

**중간 커밋 지점이 하나 있다.** `0090`이 concurrent index를 만들려고
`autocommit_block()`에 들어가는데, 이때 바깥 트랜잭션이 커밋된다. 그 시점의
`alembic_version`은 아직 `0089`다. 따라서 이후 `0091`이 실패하면 **`0084`~`0090`의
DDL은 남고 stamp만 `0089`인** 상태가 된다. 재시도는 `0090`부터 다시 도는 것을
전제로 하며, `0090`의 DDL은 모두 그 재실행에 안전하도록 작성돼 있다
(constraint는 `DROP ... IF EXISTS` 선행, index는 `DROP INDEX CONCURRENTLY IF EXISTS`
선행, `ADD COLUMN`은 `IF NOT EXISTS`). **`alembic_version`을 손으로 고치지 말 것** —
당시에는 legacy migration 재실행으로 처리했다. 이 문단은 `0084`~`0091` 보존 이력이며,
현재 `300` production에 실행 지침으로 적용하지 않는다.

**`0091`은 중단될 수 있고, 그 경우 통째로 롤백된다.** `0091`은 preflight 4개를 갖고
있고 어느 하나라도 걸리면 `RAISE`한다. `0091`에는 `autocommit_block`이 없으므로
그 revision의 작업은 전부 되돌아간다(위의 `0090`까지는 남는다). preflight가 걸리면
메시지의 `HINT`가 지시하는 데이터를 정리한 뒤 재시도한다. 대표적으로:

- `source_links.is_primary_source`와 `source_role='primary'`가 어긋난 행 → 어느 쪽이
  옳은지 판단해 `source_role`을 맞춘다(살아남는 열이다).
- offline upload의 scope가 refresh operation 둘 이상으로 해석되는 경우 → upload에
  operation을 명시한다.

**긴 lock을 잡는 구간.** `0089`가 `source_entities` 전 행을 UPDATE하고(실측 731k /
359MB) 조건에 따라 `source_records`(733k / 1.25GB)를 재작성한다. `0090`은 두 테이블에
non-concurrent UNIQUE를 만든다. 유지보수 창에서 돌린다.

## [보존 이력 · 실행 금지] C7/T-VN-40 legacy prod 배포 (2026-08-18~19)

이전 `0202`~`0224` chain에서는 Manager `.env`의 expected head와 source checkout을 바꾼 뒤
API entrypoint가 Alembic을 실행하고 host에서 Compose를 직접 조작했다. C7 scope 선언과
T-VN-40 identity mapping을 배포한 당시 기록일 뿐이며, **`300` baseline 이후에는 이 절차의
어떤 명령·환경변수·role bootstrap 순서도 실행하지 않는다.** `alembic_version` 수동 변경,
legacy expected-head 주입, API startup migration, host의 직접 production Compose 실행은 모두
현재 계약 위반이다.

현재 production의 유일한 경로는 [Docker app runbook의 Manager controlled
transaction](runbooks/docker-app.md#4-docker-stack-기동)이다. Manager가 실제 API/Dagster
container image ID와 paired receipt를 검증하고 writer fence 아래 virgin `fresh-300` root와
필요한 `fresh-300-finalize` one-shot만 실행한다. application catalog/DB identity와
별도 Dagster metadata DB identity를 확인한 뒤 두 root-owned read-only permit을 원자적으로
발급하고, fixed storage migration→API→UI/Dagster webserver/daemon 순으로 기동한다. 이 current
flow와 n150 live acceptance receipt가 없으면 배포 완료로 간주하지 않는다.

역사적 결과만 보존한다. 2026-08-18 T-VN-40은 identity mapping 4,424건과 관련 ACL/manifest를
검증했고, 2026-08-19 C7은 `external_system:c7-e2e` catalog scope를 추가했다. 세부 실행 로그는
`docs/archive/`와 `docs/journal.md`의 해당 날짜 기록을 참조한다.

## 환경변수

루트 `.env`와 API 전용 `packages/kor-travel-map-api/.env`는 배포 환경의 secret store,
systemd `EnvironmentFile`, 또는 Docker secret로 관리한다. git에는 각 `.env.example`만
둔다. provider key는 루트 파일에 기존 provider repo 이름을 그대로 둘 수 있고,
`scripts/load-env.sh`/`docker-compose.yml`이 Dagster 실행용 이름으로 매핑한다. API auth,
route, backup, CORS, metrics 설정은 API 전용 파일에만 둔다. 이 파일이 없으면 Compose는
인증 기본값으로 기동하지 않고 실패한다.
공식 standalone compose에서 `KOR_TRAVEL_MAP_API_DESTRUCTIVE_ENABLED` 미설정 값은 `false`다.
파괴적 조작이 필요한 standalone Compose는 shell 또는 root project `.env`의 interpolation
입력으로 `true`를 명시한다. package API `.env`의 같은 값은 service `environment`에 의해
덮이므로 Compose opt-in 근거가 아니다. Docker Manager가 소유하는 승인된 production 형상은
canonical API service에 literal `true`를 주입한 뒤 raw/resolved/runtime 검증으로 이를 증명한다.
라이브 조작의 actor는 admin BFF 인증 principal로 별도 감사된다.
`kor-travel-docker-manager`가 띄우는 PostgreSQL은 공용 instance host **`11000`**이고 map은 그
안의 전용 DATABASE다(ADR-103, 이전 창 전까지는 전용 `12700`; `5432`가 아니다 — 위 §서비스
대역표와 §공유 인프라 경고 참조). 그 instance에서 Map fresh bootstrap은 instance의 기존 admin으로
한 번 돈다 — 새 superuser를 만들지 않는다.
`scripts/load-env.sh`는 bootstrap owner로
`KOR_TRAVEL_MAP_PG_DSN`을 합성하지 않는다. API/Dagster runtime, Alembic migrator,
Dagster metadata DSN은 각각 ignored deployment env 또는 vault에 명시해야 하며 누락한
Compose 기동은 fail-closed 한다. external DB/infra는 standalone launcher에서 거부하며,
Docker Manager가 dedicated map DB role·ownership과 두 permit을 검증·발급한다.
bootstrap은 PostgreSQL system object까지 건드리는 `REASSIGN OWNED`를 쓰지 않고 map application
object만 명시 transfer한다. API entrypoint는 Alembic 뒤 migrator `SET ROLE` 경로로 runtime ACL
inventory를 재조정한다. `ALTER DEFAULT PRIVILEGES` fallback은 없으므로 state/audit future table이
runtime DML을 자동으로 얻지 않는다.
`KOR_TRAVEL_MAP_DB_EXTERNAL=true`와 `KOR_TRAVEL_MAP_INFRA_EXTERNAL=true`는
Manager-owned composition의 내부 선택값이며 standalone `scripts/docker-up.sh` 입력이 아니다.

## 프로덕션 도메인 (reverse proxy)

외부 노출은 reverse proxy(Caddy/nginx/Cloudflare Tunnel 등)가 TLS 종단과 라우팅을
담당한다(§보안 경계). 앱 자체는 도메인을 모르고, 아래 env로만 "브라우저가 어떤 주소로
각 서비스에 닿는지"를 안다. **실 도메인은 git에 올리지 않고 운영 노드의 gitignored
`.env`(또는 `.env.prod`)에만 둔다.** `.env.example`에 변수 목록과 예시(placeholder)가 있다.

| reverse proxy 도메인(예시) | 대상 서비스 | host 포트 |
|---|---|---|
| `<map-host>` | `frontend` (admin UI) | `12705` |
| `<map-api-host>` | `api` (FastAPI) | `12701` |
| `<map-dagster-host>` | `dagster` (Dagster UI) | `12702` |
| `<s3-api-host>` | `rustfs` S3 API | `12101` |
| `<s3-console-host>` | `rustfs` console | `12105` |
| `<geo-api-host>` | `kor-travel-geo` REST API | `12501` |
| `<geo-console-host>` | `kor-travel-geo` Web UI | `12505` |

운영 노드의 root `.env`와 API 전용 `packages/kor-travel-map-api/.env`에 나누어 채우는 값:

- `NEXT_PUBLIC_KOR_TRAVEL_MAP_API` / `NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL` —
  프론트(브라우저)가 호출할 API/Dagster 주소. **Next.js build-time inline**이라 도메인을
  바꾸면 frontend 이미지를 **재빌드**한다(`npm run docker:build`).
- API 전용 `.env`의 `KOR_TRAVEL_MAP_API_CORS_ALLOW_ORIGINS` — 프론트 origin(예:
  `["https://<map-host>"]`)을 허용해야 브라우저 cross-origin fetch가 통과한다. root
  `.env` 값은 API container로 전달하지 않으며, API 전용 파일의 기본값은 localhost(`:12705`)다.
- `KOR_TRAVEL_MAP_OBJECT_STORE_PUBLIC_BASE_URL` — feature 파일/업로드 이미지의 **브라우저
  노출 주소**(`https://<s3-api-host>/<bucket>`). API 컨테이너→RustFS 내부 통신은 docker
  네트워크(`http://rustfs:9000`)를 그대로 쓰므로 외부에 노출되는 것은 이 public URL뿐이다.

API→Dagster GraphQL 호출은 docker 내부망(`http://dagster:12702`,
`KOR_TRAVEL_MAP_DOCKER_API_DAGSTER_URL`)을 쓰므로 public 도메인을 추가하지 않는다.

- `NEXT_PUBLIC_KOR_TRAVEL_GEO_BASE_URL` — 프론트(브라우저)가 호출할 kor-travel-geo
  REST API 주소(주소→좌표 lookup 등). **build-time inline**이라 변경 시 재빌드.
- `KOR_TRAVEL_GEO_API_KEY` — admin UI `/api/geo/*` BFF의 server runtime 전용
  kor-travel-geo public API key. browser에 inline하지 않고 `key` query도 받지 않으며,
  `X-KTG-API-Key` header로만 보낸다. Docker Manager가 root
  `KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY`에서 이 이름으로 결선한다.
- `KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL` — 백엔드(API/Dagster)의 server-side 정/역
  지오코딩 보강 주소. **비우면 geocoding이 꺼져 좌표만 적재**한다. geo가 같은 docker
  호스트에 있으면 `http://host.docker.internal:12501`이 프록시 왕복을 피해 더 효율적이다.
- `KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY` — 백엔드(API/Dagster/CLI)의
  kor-travel-geo public endpoint key. URL query가 아니라 `X-KTG-API-Key` header로만
  보내며 geo admin trusted-proxy secret/role은 Map에 주입하지 않는다.
  admin UI도 같은 geo-issued credential을 별도 server-only env로 받지만 VWorld provider
  key나 browser-global env로 fallback하지 않는다.
  geo console(`<geo-console-host>`, `:12505`)은 운영 콘솔 reverse-proxy 라우트일 뿐
  앱 env가 아니다.

## 보안 경계

현재 `kor-travel-map-admin`은 ADR-060의 로그인/BFF와 네트워크 계층을 사용한다. vNext production은
ADR-066에 따라 route policy matrix와 필수 secret을 앱에서도 fail-closed로 검사하며, infra SSO,
VPN, IP allowlist는 그 위의 추가 경계다. debug/operator/raw route를 네트워크 보호만 믿고 열지 않는다.

Docker compose의 host publish는 기본 `KOR_TRAVEL_MAP_DOCKER_BIND_HOST=127.0.0.1`로
localhost에만 열린다. API, Dagster, RustFS console처럼 코드 인증이 없는 운영 surface를
외부 interface에 열어야 하는 배포는 위 네트워크 보호가 먼저 완료된 뒤
`KOR_TRAVEL_MAP_DOCKER_BIND_HOST=0.0.0.0`을 명시한다.

## 이관된 결정 (구 ADR)

- 로컬/개발/compose 기본 포트는 API `12701` · Dagster `12702` · admin UI `12705` ·
  Postgres host `5432`(이 저장소 standalone compose 한정 — container도 `5432`이고
  `KOR_TRAVEL_MAP_POSTGRES_HOST_PORT` 기본값이 그 값이다. **docker-manager가 띄우는
  prod 공용 instance는 `11000`이고 map은 그 안의 전용 DATABASE다** — ADR-103, 이전 창
  전까지는 전용 `12700`) ·
  의존 대상 kor-travel-geo `12501`/`12505`로 고정한다 — 외부 OpenAPI 경계, Windows
  Playwright, WSL 서버, Docker compose가 같은 주소를 바라보게 하기 위함이다(구 ADR-047,
  위 §서비스에서 결정). 추가로 `scripts/stop-fixed-ports.sh`가 기동 전 `12701`/`12705`/
  `12702` listener를 종료해 stale Next.js/uvicorn/Dagster 프로세스가 검증을 오염시키지
  않게 한다(`npm run ports:stop`) (구 ADR-047).
- `.env`의 provider service key 이름은 그대로 두고, `scripts/load-env.sh`와
  `docker-compose.yml`이 실행용 `KOR_TRAVEL_MAP_API_*`/`NEXT_PUBLIC_*` 이름으로 한 번
  매핑한다(평문 키는 git 미커밋) — provider repo별 키 이름이 이미 다르므로 표준 env
  이름으로 매핑하면 운영 실수가 준다(구 ADR-047, 위 §환경변수에서 결정).
- Docker image는 `linux/amd64`(N150 16GB)와 `linux/arm64`(Odroid M1S)를 같은 tag로
  buildx 빌드하고, DB HA(streaming replication·자동 failover·VIP/DNS 전환·RustFS 다중
  노드 복제)는 범위 밖으로 두며 backup artifact는 audit-only로 보존한다 — 같은 manifest여야
  두 노드 배포 절차가 갈라지지 않고, DB HA는 운영 토폴로지 확정 후 별도로 다루는 편이 낫기
  때문이다(구 ADR-056, 위 §T-108에서 결정).
- admin UI(`kor-travel-map-admin`)를 디버그 전용에서 프로덕션 admin/유지보수 surface로 확장한
  결정은 유지한다. 과거에는 네트워크 계층만으로 보호했지만 ADR-060의 로그인/BFF와 ADR-066의
  production fail-closed app gate가 이를 supersede했다. 네트워크 SSO/IP allowlist와 bind host
  기본 `127.0.0.1`도 defense-in-depth로 계속 사용한다. 프로덕션에서 노출되는
  라우터는 prefix를 `/admin/...`·`/ops/...`(운영)와 `/debug/...`(디버그)로 분리하고,
  운영 라우터는 읽기 우선 + 쓰기는 explicit confirmation을 요구한다(구 ADR-035).

## 아직 남은 운영 확장

- Dagster provider public client live fetcher 실제 연결(T-RV-04b).
- 지원되는 recovery format을 새로 설계할 때까지 backup artifact의 read-only 감사 검증만 유지.
- T-RV-19/20/21 및 offline-upload 후속처럼 router/schema/운영 hardening에 남은 항목.
- 자동 failover, Postgres streaming replication, RustFS 다중 노드 복제는 T-108 범위 밖이다.
  현재 T-108은 deterministic multi-platform build까지를 닫는다.
