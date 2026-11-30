# journal 아카이브 — 2026-11 (b)

[현행 기록](../journal.md)에서 docs/tasks-rule.md §8에 따라 완전한 절을 원문 그대로 분리했다. 읽기 전용 이력이다. 상대 링크만 `docs/archive/` 기준으로 다시 맞췄다.

## 2026-11-18 — 공통 guard 호출을 T-029 커밋으로(Common T-417)

- `.github/workflows/common-frontend-policy.yml`의 호출 SHA와 `common-ref`를 `55a921b` → `0dec9543c8c8730ce7b05837f2fbe6c31d4ede65`(Common T-029 병합, 공통 Node 축 26.13.1)로 같이 올렸다. 새 guard는 정책 세 파일과 Node/npm 축을 이 ref에서 읽고, 도구 규칙(`check_node_toolchain`)을 더 돌린다.
- 도구 규칙 입력을 채웠다: `toolchain-manifests`(루트·`map-marker-react`·`kor-travel-map-user-client`), `node-dockerfiles`(`docker/frontend.Dockerfile`). C7 live e2e 이미지는 생산 이미지가 아니라 넣지 않았다.
- 새 검사기가 frontend 이미지에서 걸어 고친 것: `apt-get`(ca-certificates·git) RUN 삭제 — lock에 git 의존성이 없고 Node가 CA를 내장한다; `npm ci --workspaces --include=optional` → `--engine-strict`(optional은 기본 포함이라 설치 트리는 같다); runner의 `groupadd`/`useradd`(`nextjs`) 대신 이미지 내장 비root `node` 사용자(uid 1000). compose에 frontend 볼륨·`user:` 지정이 없어 영향 없음.
- `.nvmrc`·`engines`는 ADR-124(#1507)로 이미 26.13.1이라 이번 축에서 그대로 통과한다(T-024 읽기 전용 실행의 FAIL 두 줄 해소). 의존성·산출물 대조도 같은 ref로 통과(로컬 재현, Node 26.13.1).
- 기존 검증 스크립트와의 겹침: `verify-npm-tree.mjs`(설치 트리 `npm ls` problems 0)·`verify-next-sharp.mjs`(Sharp ABI 실변환)는 설치 결과를 보고, 공통 도구 규칙은 선언·이미지·npm 명령 형식만 정적으로 본다. 겹치지 않으므로 둘 다 남긴다.
- 검증: 공통 검사기 로컬 PASS, 관련 단위 테스트 5개 파일(실패 13건은 node_modules 없는 체크아웃의 dotenv validator 등 환경 — main 기준선과 같은 13건). frontend·docker-images·공통 정책은 PR CI. n150 게이트 `NOT_RUN`(CI 우선).

## 2026-11-18 — dev 포함 npm audit 게이트 한시 완화(GHSA-fc5q-39xc-vjpf)

- 2026-11-17T15:56Z picomatch ReDoS advisory 범위가 `<= 4.0.7`(최신)로 넓어져 frontend 워크플로의
  `npm high 취약점 gate (dev 포함)`이 main과 모든 PR에서 빨갰다. 패치가 없고 picomatch는 dev 도구
  (vite·vitest·tinyglobby·fast-glob/micromatch·@typescript-eslint)로만 들어온다. `audit:high`(`--omit=dev`)는 0건.
- §10.6 2번 절차대로 dev 단계만 완화했다. `audit:*` 스크립트는 그대로 두고, CI 스텝과
  `verify-all-gates.sh`가 새 `audit:dev:known`(`scripts/audit-dev-known-advisories.mjs`)을 돈다 — high 이상 근원
  advisory가 이 하나뿐일 때만 통과, 다른 advisory는 계속 막는다. 테스트가 목록을 이 하나로 고정하고
  목록 밖 high·critical·읽기 실패를 빨갛게 확인한다. `|| true` 거부 단언은 유지.
- 다시 조일 조건(패치된 picomatch를 lockfile·`overrides`로 소비)은 [§10.6](../dev-environment.md)에 적었다.

## 2026-11-18 — 읽기 성능 Map 작업: 소유자 결정 적용 결과(문서 전용)

- 머지: `T-READ-08` autovacuum 문턱(alembic 453, #1509), `T-READ-02` 느린 요청 로그·pool 지표(#1510), `T-READ-01` 기준선
  도구(#1512, 실행은 측정 창). 셋 다 Map 회전(spec 불변)으로 나간다 — 배포는 하지 않았다.
- 브랜치만(머지 안 함):
  - `perf/t-read-03-public-read-deadline` — 공개 읽기 요청 마감. PinVi `T-READ-PIN-04`가 머지·**운영 반영**된 것을 확인한
    뒤 머지·배포한다(그 전에는 PinVi가 503 `READ_TIMEOUT`을 세 번 다시 보낸다). 독립 적대 리뷰 1회 반영.
  - `perf/t-read-04-transport-near-batch` — `POST /v1/service/transport/{dataset}/near-batch`. 덧붙이기만 하는 route라 기존
    소비자와 호환되지만 **service·full OpenAPI가 바뀐다**. 머지하면 그 뒤 Map 회전은 PinVi 재vendor 없이 pair gate를 통과하지
    못한다 — 위 둘(08·02)을 Map 단독 회전으로 낼 수 있게 PinVi `T-READ-PIN-01` ③(재vendor + near-batch client + 405 fallback)이
    준비될 때 머지하고 한 pair 회전으로 낸다.
- 대기(측정 뒤, 결정 1):
  - `T-READ-05` — 채택 판정이 측정(전처리 두 질의가 검색 시간의 5% 이상)이다. 코드로 보이는 이득은 따뜻할 때 수 ms로
    추정되고(F-07), 바꾸면 지역 이름 선택(표본 → 최빈값)과 문턱 3만 근처의 좁음/넓음 판정이 달라질 수 있으며 새 refresh에
    기댄다. 측정 없이 이득이 분명하지 않다.
  - `T-READ-06` — 묵은 키 허용은 정해졌지만(결정 3) 채택 판정(이름 정규화 비중 30%)과 되돌림 기준(p50 40%)이 측정이다.
    40만 행 표·refresh·평가 묶음까지 큰 변경이라 측정 전에 하지 않는다.
  - `T-READ-07` — 지울 색인은 14일 간격 두 스냅샷과 읽는 경로로 정한다. 3.6일 창의 "탐색 0"은 근거가 약하고(§4.1) 지운
    색인은 되살리는 비용이 크다. fillfactor 90도 적재 전후 측정으로 정한다.
- 운영 쪽 관측의 남은 몫(Map 코드 밖): 지표 켜기·token(Manager `T-READ-MGR-03`), scrape(`T-READ-MGR-02`), PG
  `pg_stat_statements`·느린 질의 로그(`T-READ-MGR-01` — **공용 PG 재생성 창** 필요).

## 2026-11-18 — T-READ-01: 읽기 기준선 도구(실행은 측정 창에서)

- 소유자 결정(2026-11-18)에 따라 **도구만** 넣었다. 운영 DB·운영 API에서 돌리지 않았다 — 조용한 측정 창은 소유자가
  따로 잡는다.
- `scripts/perf_tier2_release_harness.py`: 연결을 운영 API처럼 `jit=off` + `statement_timeout` 30초로
  (`HARNESS_SERVER_SETTINGS`), `--output <파일>`(`.safe.json`, DSN 없음, 사용한 연결 설정을 함께 적는다), viewport
  6 → 13개(지역 검색 "부산 맛집"·"서울 맛집", 수도권 시군구 집계 zoom 10, 서울시청 읍면동 집계 zoom 12·13 — PinVi 기본
  kind·500건, 서울 개별 행 500건 zoom 14, 상세 1건). 지역 검색은 운영과 같은 `_resolve_search_region` →
  `_search_region_arms` → `_search_region_params` → `_search_score_sql`로 SQL과 인자를 만들고, 전처리 셋(별칭·지역
  표본·지역 행 수)을 따로 잰다. 이름 정규화 비중은 **빼고 잰다** — `compacted`·`hits`의 식을 원래 열·상수로 바꾼
  harness 전용 변형의 p50으로 (i − ii) / i(`region_search[].name_normalization.share`). 비교 키를 모두 같은 상수로
  두면 뒤의 접기(`ST_ClusterDBSCAN` partition)가 후보 전부를 한 무리로 묶어 비용이 달라지므로 비교 키는 정규화하지
  않은 원래 열로 뒀다. 운영 SQL 모양이 바뀌면 변형 생성이 추측하지 않고 실패한다.
- 지역 검색 viewport의 최소 반환 행은 0이다(fixture가 그 지역을 모르면 빈 결과다 — 보고서의 `returned_rows`와
  `region_resolved`가 보여 준다). 다른 새 viewport는 1행 이상이어야 성공 보고서를 낸다(종전 fail-closed 그대로).
- 새 `scripts/read_path_probe.py`: HTTP만(표준 `urllib`, DB·`kortravelmap` import 없음 — 시험). PinVi 모양 요청
  9종(in-bounds zoom 7·10·12·13·14, 검색 셋, 상세 1건)을 30회씩 보내 `meta.duration_ms`와 왕복 시간 p50·p95, status,
  묶음 전후 PSI io `some avg60`을 적는다. service token은 `--token-file` 또는 `KOR_TRAVEL_MAP_PROBE_SERVICE_TOKEN`에서
  읽어 헤더로만 보내고 출력·파일에 쓰지 않는다(시험). loopback이 아닌 대상은 보고서에 `<non-loopback>`으로만 적는다.
- 남은 해제 조건(acceptance `T-READ-01` 둘째~여섯째)은 측정 창의 실행과 보고서다.

## 2026-11-18 — T-READ-02: 요청 도착 시각·느린 요청 로그·pool 대기 지표

- 소유자 결정(2026-11-18)에 따라 측정 없이 가치가 분명한 관측 코드로 진행했다(계획 F-03 — 운영 Map에는 읽기 지연을 볼
  수단이 없다).
- 미들웨어(http 미들웨어 중 가장 바깥)가 `request.state.started_monotonic`을 적고(`T-READ-03`의 요청 마감 기준),
  요청별 DB 누산기(`api/request_timing.py`)를 ContextVar로 건다. cursor 이벤트는 이제 **지표 flag와 무관하게** engine에
  걸려 문장 수·DB 시간을 그 누산기에 더한다. 추가 DB 왕복은 없다(통합 시험 — handler가 보낸 2문장이 그대로 2).
- 느린 요청 로그: `KOR_TRAVEL_MAP_API_SLOW_REQUEST_LOG_MS`(기본 1000, 0이면 끔) 이상이면 WARNING 한 줄 —
  route template·status·`duration_ms`·`db_statements`·`db_ms`·`pool_waits`·`pool_wait_ms`·request id. query string·
  header·좌표는 쓰지 않고, client가 보낸 request id는 `[A-Za-z0-9._:-]{1,64}`가 아니면 `-`로 쓴다.
- pool: `make_async_engine`에 `poolclass` 인자(기본 None = 종전). API engine은 `TimedAsyncQueuePool`(`_do_get`만 감싸
  시간을 잰다 — 크기·overflow·timeout 판정은 부모 그대로). `/metrics`에 `kor_travel_map_db_pool_wait_seconds`
  histogram과 `kor_travel_map_db_pool_checked_out`·`_overflow` gauge(scrape 때 `pool.checkedout()`·`overflow()`).
  세션 의존성은 바꾸지 않았다 — pool 크기 1에서 공개 key 인증 세션 → 읽기 snapshot 세션이 차례로 동작한다(통합 시험).
- OpenAPI 불변(미들웨어·`include_in_schema=False`). Map 회전(spec 불변)으로 나간다. 운영에서 지표를 켜는 것은 Manager
  `T-READ-MGR-03`, 긁는 것은 `T-READ-MGR-02`, PG 쪽 관측(`pg_stat_statements`·느린 질의 로그)은 공용 PG 재생성 창이
  필요한 `T-READ-MGR-01`이다 — Map 코드로 할 수 있는 몫은 이 PR이 전부다.
- 배포는 이 PR에서 하지 않았다. acceptance 마지막 항목(운영 로그의 1초 넘는 요청 줄)은 배포 뒤다.

## 2026-11-18 — T-READ-08: `feature.features` autovacuum 문턱(alembic 453)

- 소유자 결정(2026-11-18, 계획 "소유자 결정" 절)에 따라 측정 없이 개선이 분명한 작업으로 진행했다. 근거는 이미 실측이다
  (2026-11-17 §4.1·F-14 — 통계 창 동안 autovacuum 0회, dead 약 6.3만, all-visible 58%, reloptions 없음).
  acceptance ①의 "설정 전" 수치는 그 실측으로 대신하고, ③(적재 24시간 뒤 all-visible 0.95·`Heap Fetches` 1% 미만)은
  소유자가 잡을 측정 창에서 잰다 — 그때까지 이 작업은 열린 채다.
- alembic `453_features_autovacuum`: `ALTER TABLE feature.features SET (autovacuum_vacuum_scale_factor = 0.02,
  autovacuum_vacuum_insert_scale_factor = 0.05, autovacuum_analyze_scale_factor = 0.02)`(계획 제안값) + receipt head CHECK.
  forward-only, 마지막 문장 `SET ROLE ktm_feature_schema_owner`.
- 배포 영향: catalog만 바꾼다(표 재작성 없음 — autovacuum storage parameter는 PostgreSQL이 다시 쓰지 않는다). 잠금은 `SHARE UPDATE EXCLUSIVE`라 읽기·적재
  쓰기를 막지 않는다. 그 표에 autovacuum이 돌고 있으면 PG가 `deadlock_timeout` 뒤 취소하므로 그 ALTER만 `lock_timeout`
  5초다(수동 VACUUM·ANALYZE 중이면 5초 뒤 실패 — 재시도). 배포 직후 새 문턱(dead 약 8.9천)을 넘어 있으므로 그 표의
  autovacuum이 한 번 돈다 — heap 약 379 MB·색인 약 720 MB를 비용 상한으로 천천히 훑는다. 그 동안 n150 디스크 I/O가 는다.
- 배포는 이 PR에서 하지 않았다(Map 회전, spec 불변).

## 2026-11-18 — 읽기 성능 계획: 소유자 결정 기록(문서 전용)

- 소유자 결정 셋을 [계획](../reports/2026-11-17-read-performance-plan.md) "소유자 결정 (2026-11-18)" 절에 적었다 — ① 코드만 보고도
  개선이 분명한 작업만 지금 하고, 가치가 새 측정에 달린 작업은 소유자가 따로 잡을 조용한 창까지 기다린다(그때까지 운영에서
  측정 job 금지). ② Map과 PinVi는 병렬(PinVi는 다른 에이전트). ③ `T-READ-06`은 refresh 전까지 옛 사전 계산 키로 순위를
  매기는 것을 허용한다 — acceptance `T-READ-06` 셋째 항목을 닫았다.
- 코드·운영 변경 없음.

## 2026-11-17 — 정확 Node 26.13.1 핀(ADR-124, Common T-416 채택)

- 소유자 결정(2026-11-17): Common T-416 "추천안 대로 node는 최신버전으로". 질의 당시 값 22.23.1 대신 nodejs.org 색인의 최신 LTS 줄(26 Lithium) 최신 patch **26.13.1**로 고정했다. 가장 새 항목 `v27.0.0-alpha`는 alpha라 제외. npm은 공통 축 12.0.1 유지(26.13.1 동봉 npm은 11.20.0).
- 루트 `.nvmrc` 신설, 루트·관리자 frontend `engines.node` 정확 `26.13.1`(lock의 두 항목 포함), CI `node-version`, `docker/frontend.Dockerfile`의 `node:26.13.1-bookworm-slim` digest.
- live e2e 실행 이미지(`docker/c7-playwright.Dockerfile`): Playwright base의 Node는 apt major 판이라 정확 `engines` + `engine-strict`에서 `npm ci`가 거절된다. 같은 digest의 공식 이미지에서 `node`만 `/usr/local/bin`으로 복사했다.
- guard 호출(`55a921b`)은 그대로다. 그 판은 `engines`를 읽지 않는다. 공통 축이 26.13.1이 되는 Common T-029 뒤에 T-417로 옮긴다.
- 검증: 관련 단위 테스트 6개 파일 96건 로컬 통과(`test_frontend_dependency_security`·`test_ci_workflows`·`test_c7_prod_live_runner_contract`·`test_dockerfile_workspace_manifest_coverage`·`test_ci_builds_production_dockerfiles`·`test_tvn34c_n150_fresh_live_runner`). frontend build·docker-images는 PR CI. n150 게이트·live e2e는 `NOT_RUN`(prod 배포·e2e 진행 중이라 n150 변경 금지).

## 2026-11-17 — Common 공통화 재조사 계획의 Map 포인터(문서 전용)

- 소유자 요청으로 kor-travel-common이 다섯 저장소를 다시 조사해 계획을 냈다(Common `docs/plan/commonization-plan-2026-11-17.md`, 적대 리뷰 2회 반영). Map 조사 기준은 `f1788da9`.
- Map 몫은 여섯이다: Common `T-480b`(API compose healthcheck를 `kortravelcommon.http_health` exec 형식으로, 선행 없음),
  `T-418`(`components/ui/*` 순수 재수출 shim 제거, 선행 없음), `T-416`(정확 Node/npm 핀 채택 여부 결정 — 소유자에게 질의됐고 답 대기),
  `T-417`(guard 호출 SHA·도구 규칙 이관, `T-416`이 채택일 때), `T-419`(Common `T-025`의 ui·tokens patch 릴리스 당일 재vendor — 그날 옛 guard에 남아 있을 때만),
  `T-415`(선택형 패키지 `@kor-travel/admin-kit` 채택, Common `T-221` 뒤. `T-416` 결정을 기다리지 않는다. 옛 guard면 `T-419` 뒤).
- `docs/tasks.md`에 `T-COMMON-PLAN-20261117` 한 줄, `docs/tasks-acceptance.md`에 같은 이름의 절을 뒀다. 수용 기준 본문은 Common이 소유한다.
- 코드 변경 없음. 진행 중인 작업과 다음 한 작업은 바뀌지 않는다.

## 2026-11-17 — 읽기 성능 계획(Map·weather·transport)

- 소유자 요청으로 세 서비스의 읽기 경로를 코드와 운영 관측으로 검토해 [계획](../reports/2026-11-17-read-performance-plan.md)을 썼다. 코드·설정·운영 변경
  없음. 기준 commit은 Map `f1788da9`·weather `e68f16a7`·transport `60095379`·PinVi `b1605949`·Manager `31d56e4e`.
- 측정 창(03:31~05:14Z, 배포·e2e 중, 읽기 전용): n150 PSI io `full` avg10 63%, Map API 프로세스 VmSwap 154 MB(RSS
  14 MB), 운영 Map 지표 꺼짐·PG 느린 질의 로그와 `pg_stat_statements` 없음. PinVi `/metrics`로 `/features/in-bounds`
  38건 중 503이 15건, 상류를 부르지 않는 PinVi route 둘이 평균 1.63초·6.53초. bbox 색인 탐색당 평균 11.7만 색인 행.
  checkpointer write 시간이 버퍼당 약 48 ms. e2e가 끝나지 않아 조용한 호스트의 기준선과 PinVi `app.api_call_log`
  전수 집계는 하지 않았다 — `T-READ-01`·`T-READ-PIN-06`의 일이다.
- odroid(읽기 전용): CPU idle 0%(Dagster run 작업), PG 데이터가 있는 NVMe 남은 공간 1.9 GB — 소유자에게 전달됐다.
- 적대 리뷰 2회 반영. 1회차: `T-READ-03`을 요청 마감 예산·공개 전용 의존성으로 다시 쓰고 PinVi의 재시도 금지
  (`T-READ-PIN-04`)를 선행으로 뒀다. 2회차: Map과 PinVi는 OpenAPI hash가 같아야 회전하므로 spec을 바꾸는
  `T-READ-04`를 "Map 머지 → PinVi 재vendor 머지 → 한 pair 회전"으로 고쳤고 `T-READ-03`은 spec 불변을 요구 사항으로
  했다. PinVi의 요청당 비용·동시 호출 상한(교통·날씨)을 0단계로 올렸고, autovacuum(`T-READ-08`)과 디스크 쓰기 주체
  (`T-READ-MGR-06`)를 더했다. 작업은 30개(Map 8·PinVi 7·Manager 7·weather 4·transport 4)이고 계획 §8이 단계 순이다.
- 원장: `T-READ-01`~`08`. **해제 조건은 acceptance의 같은 ID 절이 소유한다.** 자리를 내려고 닫힌 절 둘
  (`T-VN-M02-TRUNCATE-FENCE`·`T-VN-M05-VERIFY-RECEIPT`, 둘 다 tasks-done에 완료 기록)을
  `scripts/archive_task_ledger_section.py --apply`로 `docs/archive/`에 옮겼다. 도구 검산 통과 — 체크박스 176건·175건이
  두 파일에 그대로, 원장 223,003 → 211,173 bytes. 본문은 도구가 옮긴 그대로다.
- weather·transport·PinVi·Manager `docs/tasks.md`에는 이 계획을 가리키는 한 줄을 둔다(각 저장소 브랜치
  `docs/read-performance-plan-20261117`).

## 2026-11-17 — 관리자 프런트 공통 후보12 채택(ui 0.2.1·tokens 0.1.2·vworld-map-web 1.0.4)

- kor-travel-common #57·#58(동결 `97f8ed98`)이 정책 정본을 올렸다. 공통 guard는 고정 ref와 무관하게 common **main**의 정책·정본을 읽으므로, 옛 산출물로는 guard가 실패한다.
- `packages/kor-travel-map-admin/frontend/vendor`의 ui 0.2.0→0.2.1·tokens 0.1.1→0.1.2·vworld-map-web 1.0.3→1.0.4(Firefox·Safari 바탕지도 누락 수정, maplibre-vworld-react #33)·vworld-map-rn 1.0.1→1.0.2(사용하지 않는 원장 항목, 정본과 맞춤)를 바꿨다. `common-artifacts.json`은 중앙 원장 값으로 맞췄고, lock은 npm 12.0.1 lock-only로 해당 3항목만 갱신했다.
- guard·common-ref는 `55a921b` 그대로 둔다. `97f8ed98`의 guard는 정확 Node/npm 도구 규칙(root `.nvmrc`=22.23.1, `engines.node` 정확값, common ADR-018)도 검사하는데 Map root는 범위(`^22.22.2 || ^24.15.0 || >=26.0.0`)를 선언하고 `.nvmrc`가 없어 실패한다(CI 실측). 그 이관은 engine-strict 아래 개발 Node를 22.23.1로 고정하는 별도 결정이다.
- ui·tokens는 내장 정책만 바뀌어 화면·CSS 변화가 없다. `VWorldMapHandle` 구현이 없어 rn 1.0.2의 `paddingPx` 확장은 해당 없다.

## 2026-11-17 — 공개 월별 축제 bbox 필터(PinVi 추천 여행 주변 축제)

- `GET /v1/public/festivals/monthly`에 선택 bbox(`min_lon`/`min_lat`/`max_lon`/`max_lat`, 4값 함께·일부만이면 422).
  목록과 `months` count 모두 `coord && ST_MakeEnvelope(…, 4326)`(GiST, 변환 없음 — ADR-012)로 좁히고 시도·시군구와 AND.
  map-markers와 같은 술어 조각(`_PUBLIC_FESTIVAL_BBOX_WHERE_SQL`)을 공유한다. 페이징은 기존 keyset cursor 그대로.
- 동기: PinVi `/notice-plans/{id}/highlights`가 시도 첫 50건만 읽어 바쁜 달에 근처 축제를 놓쳤다. user·full OpenAPI
  additive 변경(service 불변) — PinVi user 재vendor. 배포는 PinVi와 함께(PinVi는 옛 Map에서도 응답 좌표로 다시 거른다).

## 2026-11-16 — 북카페 재적재가 기존 행을 바꾸지 못한 원인: 재투영 scope 누락

- 증상: #1501 배포(t1116d) 뒤 `feature_place_mcst_culture_job` run `78380ace` SUCCESS인데 '카페 에무' 등이
  `01040000`/`museum` 그대로.
- 운영 실측(읽기 전용): dataset 50 `mcst_cafe_bookstores_csv` head 1,059건 전부 11:14Z에 관측 전진(run이 처리함),
  현재 record hash는 10-23 것 그대로 → `became_current` 거짓 → 본문 미기록. 활성 1,054건 `01040000`, 원본이 바뀐
  5건만 `02020000`. base 소유자는 dataset 50 자신이고 override 없음.
- 원인: 같은 원본 재투영은 `_CATEGORY_REPROJECTION_SCOPES`에 든 dataset만 한다. #1501이 그 scope를 빠뜨렸다.
- 수정: scope에 `mcst_cafe_bookstores_csv` 추가 + `_FIXED_FEATURE_CATEGORIES` ⊂ scope 단위 검사 + 통합 재투영
  검사에 북카페 형태 추가. prod 반영은 배포 뒤 북카페 dataset 재적재 한 번.

## 2026-11-16 — MCST 북카페를 카페로 표시

- 소유자 결정: `cafe_bookstores_csv`(북카페) 행의 표시 분류를 01040000 문화시설 → 02020000 카페.
- 목록 분류 `spec.category`는 feature_id seed라 그대로 두고 `_structured_category`의 고정 표시 분류로만 바꾼다.
  ID를 바꾸면 재적재가 새 행을 만들고 기존 행이 고아로 남는다. 회귀 검사 `test_cafe_bookstore_is_cafe_but_keeps_list_seeded_feature_id`.
- prod 반영은 배포 뒤 MCST `cafe_bookstores_csv` 재적재가 필요하다.

## 2026-11-16 — SRCH-002 "안동장" 첫 행은 Map 순위가 아니다

- PinVi live e2e(20261112-125734) SRCH-002: 서울 화면에서 "안동하회마을" 첫 행이 "안동장". prod Map(451) 직접 실측은 안동하회마을 1위(rank 10000108, 품음 단계 1·목적지 일치), 서울 중식당 안동장은 trigram만(0.22, 단계 2) 24위였다.
- 원인은 PinVi `region_biased_items`: bbox 없이 전국 40건을 받아 화면 안 행을 최대 limit//2개 앞으로 당긴다 — 일치 단계를 모르므로 유사도만 행이 이름 일치를 넘는다. Map은 q+bbox를 단계 안 가중으로 이미 처리한다(서울 bbox로도 안동하회마을 1위). 고칠 곳은 PinVi(bbox를 Map에 넘기고 클라이언트 재정렬 제거).
- Map 쪽은 그 계약을 회귀 검사로 고정: `test_bbox_never_lifts_a_similarity_only_row_over_a_name_match`.
- 분류 라벨: "카페 에무"=MCST 북카페 CSV 데이터셋 고정 분류 01040000(문화시설, 정책), 캠핑장=MOIS 유원시설 인허가 "수원산 오토캠핑장 트램펄린" 01010400(데이터 그대로 맞음). 롯데호텔 서울·김포국제공항은 main(#1499+452)로 숙박·공항이 첫 행임을 prod DB에 main 코드로 확인.

## 2026-11-12 — 접기 대표 회귀(#1495 후속)

- 배포 뒤 rankprobe: 접기 대표를 순위로만 골라 관광 그룹 0의 MCST 촬영지 행(01000000)이 MOIS 호텔 행을 숨겼다. 대표 = (구체 분류, 비MCST, 순위), 자리는 무리 최솟값. 원천 조회는 둘 이상 무리에만.

## 2026-11-12 — D2 fixture가 Feature 쓰기 gate를 긴 대기로 먼저 잡는다

- t1112b(Map aa38c30a) D2는 spec 2/2 통과 뒤 helper `purge`가 55P03(lock timeout)으로 죽어 `purge-failed` BLOCKED.
  gate 함수가 세션 `lock_timeout` 0을 1초로 바꿔 잡는데, 같은 시각 큐 적재(krforest 산사태 notice)가 쓰기 단계에서 gate를 쥐고 있었다.
  UI(#1496)·검색(#1481) 회귀 아님. lane은 runbook §6 `recover`(identity 일치)로 정리(잔여 TVN36 1건 purge), D2 재실행 GREEN.
- 고침: fixture `seed`·`cleanup`·`purge`가 DB를 건드리기 전에 `execute_with_lock_wait`로 gate를 600초 상한으로 먼저 잡는다.
  뒤의 procedure 획득은 같은 transaction 재진입이다. 회귀 검사 `tests/unit/test_d2_fixture_gate_lock_wait.py`(수정 전 red 확인). 다음 회전에 실린다.

## 2026-11-11 — 예보 단기 전량 ReadTimeout 원인·page size

- 단기 위치 약 1,450곳이 limit 2,000 페이지 하나에 들어 요청 하나가 artifact 전부(cold 약 1,174초)를 읽다 300초 timeout. 예보 page size 200으로 나눔. 초단기 상한 600→1,800초. 초단기 808건 거부는 weather 원천 coverage였다.

## 2026-11-12 — 검색 3단계 main 병합과 C11 검증 보존

- 검토된720과 upstream5742b45의 이력을 merge로 보존했다. incoming 코드·검사16개는 main 원문 그대로다.
- frontend/root package·lock·vendor·C11 Scope2 payload는720과 동일하여 D286/286·unit440·Doctor0 증거를 재사용한다.
- backend 검색·SQL·migration·archive 단위104PASS. Dagster 대상은 로컬 redis 의존성 누락으로 수집불가 원시를 보존했고 새 정확 HEAD CI로 확인한다. 실제 DB/Dagster 작업은 실행하지 않았다.

## 2026-11-12 — C11 D의 정렬 버튼 회귀 검사 보강

- C11 새 이미지 D에서 정렬1건이 원 실행/재시도 모두 옛 로컬 bg-brand 클래스 단언으로 실패했다.
  원286검사·실패/trace/report를 taskroot validation/c11-map-weather-20261112/에 보존한다.
- 공통 Button은 bg-primary를 쓰고 Map의 primary는 기존 brand 토큰에 연결된다.
  해당 검사만 aria-pressed·공통 variant·실제 brand 배경색과 비선택 대비를 함께 확인하도록 보강한다.
  정렬 GET/cursor 단언·286 inventory·retry/timeout·앱 runtime·lock/vendor는 유지한다.
- 부모 batch1 frozen6b 이후 테스트1파일/이 기록만 별도 delta다. 수정 후 전체 D를 새 source로 재검증한다.
  첫 D285PASS/1FAIL을 최종 성공으로 집계하지 않는다. Weather 새 build/20+5도 같은 슬롯2에서 이어 실행한다.

## 2026-11-12 — main 검색 2단계 병합과 C11 runtime 기준 보존

- origin/main cb38c33b40d3b041a0b6df3fb50f340d1c98839a의 검색 순위2단계 변경을 merge한다.
  기존925/e4/f55/C11 f569 commit은 재작성하지 않는다. 문서 충돌2개는 incoming 새 절과 기존 이력/보관 인덱스를 함께 보존했다.
- 비문서9개는 incoming 원문과 동일하고 frontend 전체·root package/lock/vendor는 f56976ec9adf7482e66299195aea0cd381eca667와 같다.
  유입 category/feature repository/속성 SQL 및 archive 링크 단위123PASS. DB/수집기 lifecycle·실제 migration은 실행하지 않았다.
- C11의 전체440·Doctor0·lint/type·local/external canonical guard·npm peer0을 n150 f569 source로 확인했고,
  새 production 이미지의 정식D286 strict/전체runner cleanup과 Weather20+5는 같은 슬롯2에서 진행 중이다.
  이 merge에서 UI를 바꾸지 않았으므로 frontend 전체를 다시 설치/빌드하지 않는다. 원 리뷰/CI delta는 별도 재확인한다.

## 2026-11-12 — 검색 순위 3단계(검색 인지도, alembic 451)

- 1차 설계(이웃 300 m 안 이름 포함 행의 원천)는 prod 여주 846행에 59 s — 쌍마다 정규화. 같은 이름 해시 결합 + 국가유산 이름 낱말 해시 결합으로 바꿔 전체 34만 행 5.3 s(읽기 전용 실측). 분포: 0(MOIS 단독) 195,651 · 1 95,401 · 2~6 약 5만 · 7~9 94. 신륵사(여주) 6, (제천) 4.

## 2026-11-12 — 검색 순위 2단계(실효 그룹·중복 접기)

- 상위 8개의 25%가 같은 장소 반복(MCST 4종·TourAPI·표준데이터). 첫 접기는 행 쌍 반조인(`OR NOT EXISTS`)이라 후보 제곱 — "강화 펜션" 44 s. 대표 거리 창 함수 → 적대 리뷰(휴게소 상·하행 접힘, 다른 도시 무리 미접힘) 뒤 키별 DBSCAN 무리 + feature_id 해시 반조인.

## 2026-11-12 — C11 정본과 FocusScope fix2 채택

integration-11-review 단일pack의 원장7개·vendor7개를 동일 bytes로 동기화한다.
공통 producer a35481349d6747b4f13b958ae64d9c0bbd0b5413,
FocusScope source1752a539c8d5ae57961a0fa2702d2573d48fefe7의
1.3.1+kortravel.fix.2를 runtime file 직접 의존성과 root override로 연결한다.
Lightning CSS fix.4는 dev 필수이며 지도9a bytes를 유지한다. RN은 vendor/원장에만 두고 웹에 설치하지 않는다.
중앙 workflow 실행 코드는55a921b55d248106cbe320e7f5305f3d3cdb60fe를 유지한다.
C10 checkpoint·원925/e4·원 A/B와 전후 실패 로그를 보존한다.
n150 슬롯2에서 기존 cache를 재사용해 명시 file 설치/실제 UI94+tokens25+Scope15 bytes,
외부 C11 canonical guard 및 최종 frontend gate를 검증 중이다.
검증 완료·독립2리뷰·CI·merge·부모 go 전까지 배포하지 않는다. DB/API/RustFS/Dagster lifecycle 변경 없음.

## 2026-11-12 — A 검토의 공통 Button variant/size 전달 수정

- 원A의 A-CONS-P2-02를 같은 SSR 대조로 재현했다. ghost/link/outline·icon-xs metadata가
  default로 남고 ghost/link에 primary 채움이 남았다. Common 직접 호출은 정상이다.
- variant/size를 공통 primitive로 전달하고 로컬 전체 CVA 색상/크기 recipe는 공통 정본에 위임했다.
  Map에는 focus outline·disabled 설명 도달성 정책만 남겼다. loading root/라벨/포커스·접근성 이름과
  활성화 차단은 유지한다. Link용 buttonVariants도 같은 공통 크기를 사용한다.
- 새 회귀8개는 수정 전6FAIL/2PASS, 수정 후8PASS. 기존adapter21개를 포함해29PASS,
  세 파일 타입·scoped lint PASS, 실제 Map source 전체 Doctor325files 진단0이다.
  기존 Geo 도구/동일 c9 Common Button 원문을 읽기 재사용한 경량 fixture임을 구분한다.
- b102의 GitHub Python3.11/3.12/3.13 unit+lint 단계는 모두 PASS를 확인했다.
  전체 API/Dagster job 완료 및 중앙 정책 PASS와 혼동하지 않는다.
- C10은 metadata/hash checkpoint만 유지한다. disabled fieldset Scope fix2의 C11과 부모 n150 슬롯 전까지
  Map/Weather heavy 설치/build/browser는 보류한다. C11에서 실제 Map 기존432+새8 전체·Doctor/build/
  D286 strict+cleanup을 확인하며, 현재29개를 전체440개 성공으로 집계하지 않는다.
- taskroot validation/map-A-button-closure-20261112/에 before/after SSR·8개·21개·type/lint/Doctor를 보존한다.
  원A/B raw와925/e4/b102 이력은 그대로 두고 원 reviewer closure용 별도 delta를 제공한다.

## 2026-11-12 — B 검토의 CI 계약·문서 크기 실패 수정

- e4 CI와 같은7개 실패를 원 단언 그대로 재현했다. 원시 job 로그와 before7FAIL을
  taskroot validation/map-B-closure-20261112/에 보존한다. 원925/e4·B원문은 수정하지 않는다.
- verify-all-gates에 공통 의존성 명령을 실제 mirror하고 기본 npm/고정 npm의 workspace script를
  같은 감사 규칙으로 읽는다. 명령 삭제·workspace 바꿔치기 변이도 검출한다. 면제는 추가하지 않았다.
- root override 계약은 정본의 CSS와 추후 C10 FocusScope만 명시적으로 direct file/override/모든 lock copy와
  대조한다. 미등록 override·stock 중첩 copy·SRI/선언 drift는 거부한다. package/lock/vendor는 아직 불변이다.
- Playwright runner 계약은 frontend 선언 버전과 immutable64자리 digest를 대조한다.
  Geo 안내 문장은 제품 literal을 유지하며 파서가 포매터 줄바꿈을 읽고 식/문구 drift는 검출한다.
- 관련7개 모듈90PASS(정상/변이 대조군 포함). 전체 backend unit은 기존 WSL venv의
  common/redis/pyshp/timeout plugin 누락으로 collection10오류다. 원시 로그를 보존하고 정확 HEAD CI에서 재검증한다.
- 오래된 완전한 절을 journal-2026-10g/resume-2026-09e에 원문 그대로 보관하고 인덱스/링크를 남겼다.
  옮긴 절을 되넣어 기존 문서가 byte-exact로 재구성됨을 확인했다. 한도225280은 바꾸지 않았다.
- C10은 다음 별도 후보 채택 단계다. n150 heavy 슬롯은 부모 배정 대기이며
  공통·UI runtime·lock/vendor 재포장·운영 API/DB/Dagster lifecycle은 수행하지 않았다.

