# resume 아카이브 — 2026-10 (a)

[현행 기록](../resume.md)에서 docs/tasks-rule.md §8에 따라 완전한 절을 원문 그대로 분리했다. 읽기 전용 이력이다. 상대 링크만 `docs/archive/` 기준으로 다시 맞췄다.

## 2026-10-16 — geo 릴리스 구현 반영 문서(T-GR-07, doc-only): 브랜치 `docs/t-gr-07-geo-release-docs`

**다음 한 작업: 즉시 머지(doc-only) → T-TEST-PLANNER-INDEX(통합 planner flake 결정화).**

- 바뀐 것: ADR-109(accepted)·README, runbook 신규·runbooks 인덱스, `address-geocoding.md`·`integration-map.md`·MOIS/concierge
  ETL·`feature-id-determinism.md`·ADR-108 표식, tasks/tasks-done, CHANGELOG.
- 운영 메모: 센서 켜기 전 확인·MOIS 수동 실행 후 skip은 runbook §3·§4.

## 2026-10-16 — admin UI geo 릴리스 화면(T-GR-06): 브랜치 `feat/t-gr-06-geo-releases-ui`

**다음 한 작업: CI 초록 → 리뷰 → 머지 → (배포는 coordinator) → T-GR-07(문서 마감).**

- 바뀐 것: `src/app/admin/ops/geo-releases/*`, `src/api/geoReleases.ts`, nav, mock·live Playwright 스펙, live 시나리오 카탈로그,
  화면 체크리스트 행·메모, `ReplayIncomplete` 문구, `ops_geo_releases.py` 필드 주석(OpenAPI 불변).
- 바뀌지 않은 것: OpenAPI·gen:types, `/admin/issues`·features 목록.
- 운영 메모: replay 뒤에도 stale 주소 finding은 다음 fetch까지 열려 있다(정상).

## 2026-10-16 — records resource replay 모드(T-GR-08): 브랜치 `feat/t-gr-08-replay-mode`

**다음 한 작업: CI 초록 → 리뷰 → 머지 → 배포 → T-GR-06(admin UI `/admin/ops/geo-releases`).**

- 바뀐 것: `dagster/source_replay.py`, records resource 6개의 `source_mode`, asset 6개(provenance·sync state 생략·선읽기),
  `infra/source_replay_repo.py`·client 읽기, core replay 상수(9 operation launchable, MOIS 제외), 테스트, ADR-109 결정 7 결과.
- 바뀌지 않은 것: OpenAPI(이유 값 이름 `replay_not_launchable_before_t_gr_08`은 계약이라 그대로), 스키마, MOIS 적재 경로.
- **운영 주의.** (1) 릴리스 계획의 MOIS 항목은 센서가 내지 않는다 — 운영자가 MOIS job을 수동 실행하고 그 항목을
  skip해야 계획이 끝난다. MOIS fetch는 소스 DB TTL 안에서만 쿼터 0(TTL ≥168 권고). (2) replay run은 sync state·curation
  seal을 쓰지 않는다 — dataset "마지막 성공"이 replay로 갱신되지 않는다. (3) dagster CI job이 `python-datagokr-api`를
  설치한다(replay golden).

## 2026-10-16 — geo 릴리스 센서(T-GR-05): 브랜치 `feat/t-gr-05-geo-release-sensor`

**다음 한 작업: CI 초록 → 리뷰 → 머지 → 배포(센서는 STOPPED로 들어간다 — odroid geo mv_refresh 실측 뒤 켠다) →
T-GR-06(admin UI) / T-GR-08(replay — 게이트를 연다).**

- 바뀐 것: `dagster/geo_release_sensor.py`(센서·tick 규칙), definitions 등록, repo·client 항목 전이 셋, 테스트.
- 바뀌지 않은 것: 계획 규칙(공용 함수), Manager `dagster.yaml`(새 pool·limit 없음).
- 리뷰 반영으로 바뀐 것: migration 409(항목 사유 `superseded`·`canceled`), admin OpenAPI `state_reason` enum(**PinVi 재vendor
  필요**), `geocoding.open_geo_client`, MOIS 이어 달리기 센서가 릴리스 run을 건너뛴다.
- **운영 주의.** (1) **T-GR-08 전에는 replay 항목(MOIS·datagokr fileData·standard_data)이 든 계획이 `running`으로 남는다 —
  센서를 켜도 완료를 기대하지 말 것.** (2) `attempt_seq`는 단조라 sweep 뒤에도 재요청 상한이 누적된다. (3)
  `failed(run_not_launched)`·`failed(canceled)`는 최종 상태다 — 다시 돌리려면 운영자 `replan`.

## 2026-10-16 — geo 릴리스 계획 표·계획 함수·admin API(T-GR-04): 브랜치 `feat/t-gr-04-geo-release-plan`

**다음 한 작업: CI 초록 → 적대 리뷰 → 머지 → PinVi admin 스냅샷 재vendor(Map API 배포 **전**) → 배포(408) → T-GR-05(센서).**

- 바뀐 것: migration 408·head-schema, `infra/geo_release_repo.py`, `coverage()`, core 계획 상수, client 래퍼, admin
  `/v1/ops/geo-releases` 5 operation(`openapi.json`), lint·통합·API 테스트, `DatasetRef` 관측 필드.
- 바뀌지 않은 것: 적재 경로, Dagster 정의(센서는 T-GR-05), user·service OpenAPI.
- T-GR-05에 넘기는 것: `launch_blocked_reason`이 있는 항목은 내지 않는다(replay 게이트 — T-GR-08이
  `SENSOR_LAUNCHABLE_REPLAY_OPERATION_KEYS`를 채운다), `complete_plan`에 sigungu resolver를 넘긴다, 링크 변경 stream
  이벤트 재검토. 항목은 이미 run 단위다(MCST 항목 1개).

## 2026-10-16 — 적재 경로의 geo 재해석(T-GR-03): 브랜치 `feat/t-gr-03-stale-stamps`

**다음 한 작업: CI 초록 → 적대 리뷰 → 머지 → 배포(롤아웃 첫 run이 스탬프를 채운다 — 격리 스택에서 비용 실측) → T-GR-04(계획 표·
`coverage()`·admin API).**

- 바뀐 것: `GeoLoadContext`·`load_bundle` geo 재해석, client·wrapper 전달, MOIS 토큰 조건·evidence·표식, concierge 규칙·해시,
  run 빈 답 가드(행 단위 최종 빈 답), 토큰 선행 감싸개, 변환 함수 lint, 테스트, ADR-109 결정 2 보강, acceptance 구현 메모.
- 바뀌지 않은 것: 스키마(407 그대로), OpenAPI, price 경로(geo 없음 → 스탬프 0).

## 2026-10-16 — `docker-buildx.sh` `$!` 경주 수정: 브랜치 `fix/buildx-archive-pid-race`

**다음 한 작업: CI 초록 → 리뷰 → 머지.** 이 수정은 Track 1/2와 독립이다(T-GR-03 #1328의 "다음 한 작업"은 그대로).

- 바뀐 것: `scripts/docker-buildx.sh` 정리(`jobs -p`), `tests/unit/test_deploy_automation.py`(스스로 끝나는 가짜 writer·
  고아 단언·결정적 경주 재현), dev 의존성 `pytest-timeout`.

## 2026-10-16 — run-scoped geo 현재 토큰 resource·`geo_applied` 배선(T-GR-02): 브랜치 `feat/t-gr-02-geo-dataset-resource`

**다음 한 작업: CI 초록 → 적대 리뷰 반영 → 머지 → T-GR-03(stale 분기·스탬프·
빈 답 가드·MOIS·concierge — `current_dataset`/`geo_applied`를 client·infra 적재 함수로 넘긴다).**

- 바뀐 것: `fetch_current_dataset`·`geo_dataset_mismatch`, resource `kor_travel_geo_dataset`, asset·MCST `geo_applied`,
  적재 wrapper `geo_*` 메타, offline upload·CLI 팩토리 호출, 테스트 3종, CHANGELOG·acceptance 구현 메모.
- 바뀌지 않은 것: 적재·스탬프 동작, client·infra 시그니처, MOIS 경로, OpenAPI.

## 2026-10-15 — 지오코딩 스탬프 표·geo 데이터셋 토큰(T-GR-01): 브랜치 `feat/t-gr-01-geocode-stamps`

**다음 한 작업: CI(unit 3·integration 2 lane·lint) 초록 → 적대 리뷰 → 머지 → T-GR-02(run-scoped 현재 토큰 resource·
`geo_applied` 배선). 407은 표 하나라 배포는 평소 전진 배포에 실린다.**

- 바뀐 것: migration 407·`head-schema.sql`·migration graph, DTO·repo·geo client(`dataset_version()`·`dataset` 파싱·빈 답
  계수), 런타임 ACL 선언, ADR-109 결정 5 소유자 결정(첫 토큰 = 기준선), acceptance §T-GR-01 구현 메모, CHANGELOG.
- 바뀌지 않은 것: provider 모듈·`Address`·`ReverseGeocoder`·적재 경로(아직 스탬프를 쓰지 않는다)·OpenAPI.

## 2026-10-15 — geo·transport connect timeout 분리(T-MAP-02): 브랜치 `feat/t-map-02-connect-timeout`

**다음 한 작업: CI(unit 3·integration 2 lane·lint) 초록 → 적대 리뷰 → 머지 → 첫 prod 배포(해제 조건, 소유자 결정 2026-10-15) —
배포 generation을 acceptance §T-MAP-02에 적는다. 그다음 T-GR-01(PR-1, migration 407).**

- 바뀐 것: 설정 필드 2개·팩토리 2개, geo 생성 지점 8곳·transport 3곳, 문구(GEO_HEAVY_POOL·MOIS 동시성·transport URL·
  `.env.example`), 테스트 3종(팩토리 값·SYN 드롭 connect 상한·생성 지점 lint), CHANGELOG. 근거는 journal 2026-10-15.
- 바뀌지 않은 것: read timeout 값(geo 10 s·transport 30 s), pool 술어·동시성 값, OpenAPI, Manager compose.

## 2026-10-15 — ADR-110 사실 갱신(odroid 이전 실행됨) + T-GR-00-LEDGER 종결 이관: 브랜치 `docs/adr-110-odroid-facts`

**다음 한 작업: T-MAP-02(connect timeout 분리, 코드 PR) — 해제 조건은 소유자 결정(2026-10-15)으로 "머지 뒤 첫 prod 배포".
그다음 T-GR-01(PR-1, migration 407). Track 1의 '없음 → 첫 data_token = 기준선' 규칙(소유자 결정)은 T-GR-04/05가 구현한다.**

- 바뀐 것: ADR-110 "사실 갱신(2026-10-15)" 절과 포트·머지 상태 갱신, `integration-map.md` §1~§4, CLAUDE.md geocoding 줄,
  ADR README, ADR-109 역포인터(기준선 소유자 결정), T-GR-00-LEDGER `[x]`·이관, acceptance §T-MAP-02 해제 조건(소유자 결정). 실측은 journal 2026-10-15.
- 바뀌지 않은 것: 코드·`.env.example`·OpenAPI·n150(읽기만)·ADR-110의 결정과 열린 결정(전부 proposed 그대로).

## 2026-10-15 — journal·tasks-done 다음 경계 분리(T-GR-00-LEDGER) + T-GR-00·T-MAP-01 종결 이관: 브랜치 `docs/t-gr-00-ledger`

**다음 한 작업: lint.yml 초록 → 머지(doc-only) → ADR-110 사실 갱신 doc-only PR(2026-10-14~15 geo·weather·transport의
odroid 실제 이전·포트 통일·Manager compose 기본값 — 같은 PR이 T-GR-00-LEDGER `[x]`·이관을 싣는다) → T-GR-01(PR-1)·T-MAP-02.**

- 바뀐 것: `journal.md` 2026-09-20~25 8건 → `docs/archive/journal-2026-09e.md`, `tasks-done.md` 2026-08-04~05 2절 →
  `docs/archive/tasks-done-2026-08a.md`(상대 링크 4개 `../` 재기준화), 두 인덱스 표 갱신. T-GR-00(#1315)·T-MAP-01(#1316)
  `[x]`·tasks-done 이관(둘 다 2026-10-13 머지·lint.yml 초록 확인). 실측·검산은 journal 2026-10-15와 acceptance §T-GR-00-LEDGER.
- 바뀌지 않은 것: 코드·테스트·OpenAPI·`tasks-acceptance.md`의 다른 절·n150.

## 2026-10-13 — 공용 PG lock table 고갈(53200) 근본 수정(ADR-111): 브랜치 `fix/bulk-curation-locks` (PR #1319, draft)

**다음 한 작업: CI(PostGIS 두 lane 포함) 초록 → 소유자 머지 → 아래 배포 순서. reconcile sensor는 2026-10-13
12:59:54Z부터 prod에서 꺼져 있다 — `alembic_version`이 `406_feature_write_gate`가 되고 함수 정의를 확인하기
전에는 다시 켜지 않는다.**

배포 runbook(n150, 운영자 — prod는 읽기 외에 이 순서로만 바꾼다):
0. **사전 점검.** `~/preflight.sh`가 PASS일 때만 시작한다. 머지된 main 체크아웃에서 호스트 스크립트 다섯을 다시 맞춘다
   (`scripts/n150/README.md`) — `sudo install -o root -g root -m 0700 scripts/n150/chain17.sh scripts/n150/chain16.sh
   scripts/n150/repin.sh scripts/n150/run-d2.sh scripts/n150/adjudicate.sh /root/` (호스트 `chain16.sh`는 아직 느슨한 D1 게이트다).
1. **pair를 명시해 배포.** ssh 세션에 걸지 않고 systemd-run 유닛으로 띄운다(`chain17.sh` 인자 여섯:
   `MAP REASON REBUILD_UNIT EXECBUILD_UNIT D2_UNIT TAG`):
   `MAP=<merged main sha40>; PINVI=2fa1c166fadc7f744e5179738c97b4b136d08351; T=adr111-$(date -u +%m%d%H%M)`
   `sudo systemd-run --unit=chain17-$T --property=StandardOutput=append:/root/chain17-$T.log --property=StandardError=append:/root/chain17-$T.log env PINVI_OVERRIDE=$PINVI /root/chain17.sh $MAP "ADR-111 gate lock (#1319)" rb-$T eb-$T d2-$T $T`
   → `journalctl -u chain17-$T`·`/root/chain17-$T.log`로 끝까지 본다. 끝나면 `ktdctl pin show`로 원장이 ($MAP, $PINVI)인지 확인한다.
2. **스키마 확인**(Map API 컨테이너 DSN에서 유도한 map DB, 읽기만):
   `SELECT version_num FROM alembic_version;` → `406_feature_write_gate`.
   `SELECT pg_get_functiondef('feature.finalize_provider_curation_root'::regproc)` → `pg_try_advisory_xact_lock(hashtextextended('feature-write-all'`
   포함, `'feature-write:'` 없음. `SELECT proname FROM pg_proc WHERE prosrc LIKE '%feature-write:%' ORDER BY 1;` → 단건 writer
   여섯만(approve·archive/create/patch curation item·manual item·promote). `to_regprocedure('feature.finalize_provider_curation_receipts(bigint,uuid,text,text)')`
   → NULL.
3. **sensor가 아직 꺼져 있는지 확인.** Map Dagster GraphQL(`http://127.0.0.1:11002/graphql`)에서
   `feature_operation_reconciliation_sensor`의 `sensorState.status`가 `STOPPED`인지 본다(2026-10-13 12:59:54Z에 운영자가 껐다).
4. 그 뒤에만 `feature_operation_reconciliation_sensor`를 켠다. root `97ac4e01-…`가 다음 tick에 완결되는지
   (`ops.import_jobs.status='done'`) 본다. sensor는 main 그대로라 실패하면 그 tick을 실패로 두고 30초 뒤 다시 한다 —
   그때는 다시 끄고 원인을 본다(재시도 설계는 `T-RECONCILE-RETRY`).
5. **문제가 생기면** sensor를 멈추고 앞으로 고친다(406은 forward-only — 405 재배포를 약속하지 않는다).

- 바뀐 것: alembic 406(대량 writer 8개 gate 배타 — root 완결만 try-lock·55P03, 단건 6개 gate 공유 +
  `lock_timeout 5s`, 죽은 범위 재검사 제거, 호출자 없는 `finalize_provider_curation_receipts` DROP), API 55P03 → 503
  `LOCK_TIMEOUT`, manifest 해석의 일시 실패를 guard 거부로 감싸지 않음, lint(호출·trigger 전개)·격리 DB 통합 테스트,
  ADR-111. reconcile sensor 재시도 설계는 되돌리고 `T-RECONCILE-RETRY`로 분리. journal 2026-09-16~19 7건 아카이브. OpenAPI 바이트 변경 없음(PinVi 재vendor 불필요).
- 바뀌지 않은 것: Manager `max_locks_per_transaction` 상향(별도 응급조치), prod 컨테이너·DB.

## 2026-10-13 — admin e2e 로드 실패 수정(ESM 전용 `@kor-travel/ui`): 브랜치 `fix/e2e-esm-kor-travel-ui`

**다음 한 작업: draft PR CI 초록 → 적대 리뷰 → 머지 → Map API 배포 → chain16 D1 재실행(11/11 기대) → M05.**
D1은 **Map API 배포 전까지 빨갛다** — `admin-scenario-catalog`의 갱신 요청 dialog는 prod overview가 Dagster tick 조회
시간 초과로 큐 sensor를 신뢰하지 못하는 동안 렌더되지 않는다(배포 전 D1 재실행: 10 passed / 1 failed, 그 하나가 이것).

- 바뀐 것: (1) `SESSION_COOKIE_NAME`을 의존성 없는 `src/lib/session-cookie.ts`로 옮겨 e2e가 ESM 전용
  `@kor-travel/ui/navigation`을 끌어오지 않는다. (2) `frontend.yml`·`scripts/verify-all-gates.sh`에 `e2e:list`(세 config
  `--list` + 커스텀 reporter 로드). (3) Map API Dagster GraphQL 세 문서의 `ticks`에 `afterTimestamp` 창(schedule 2일·sensor
  1시간, 창 안 tick 300 상한을 Definitions에 대조) + 효과 결박 테스트 `tests/unit/test_dagster_tick_window.py`, UI는 빈 창을
  "최근 2일/1시간 tick 없음"으로 표시. (3b) chain16 D1은 `--list` 개수만큼 passed여야 초록. (4) live spec 둘(home 행 찾기, catalog 전제 단언),
  live config `testIgnore` 대체 버그. 원인·실측은 journal 2026-10-13.
- 바뀌지 않은 것: vendored tgz, OpenAPI(PinVi 재vendor 불필요), n150(읽기 전용 live 실행·GraphQL 조회만).

## 2026-10-13 — chain17 B 단계 pair 회전 수정: 브랜치 `fix/chain17-rotate-when-pinvi-changes`

**다음 한 작업: CI(lint·unit) 초록 → 적대 리뷰 → 머지 → n150에서 `sudo install -o root -g root -m 0700
scripts/n150/chain17.sh /root/`로 재복사하고 `/root/chain17-pv.sh`를 치운 뒤, 실패했던 pair(Map `c4d17343`·PinVi `2fa1c166`)를
`PINVI_OVERRIDE=<sha40> /root/chain17.sh …`로 재실행해 B 단계가 회전(또는 이미 수동 회전됐으면 pair 일치로 skip)하는지 본다.**

- 바뀐 것: `scripts/n150/chain17.sh` B 단계 skip 조건이 원장 map·pinvi **둘 다** 일치할 때로 좁혀졌고 회전 뒤 검증도 pair다;
  `PINVI_OVERRIDE`(운영자 `-pv` 변형; 원장과 다른 PinVi를 올릴 때는 같은 Map이든 새 Map이든 준다)를 정본에 흡수;
  원장을 못 읽은 빈 값은 회전 시도 없이 멈춤; launcher 경로 `ROTATE` 변수. 효과 결박 테스트
  `tests/lint/test_chain17_rotates_when_only_pinvi_changes.py`(stub ktdctl·rotate-pinned-pair 위에서 B 단계 실행).
  journal은 §8 상한 초과로 2026-09-14~15 8건을 `docs/archive/journal-2026-09c.md`로 분리했다.
- 바뀌지 않은 것: Manager registry·launcher, chain16 이하, n150 호스트(읽기만). 원인·증거는 journal 2026-10-13.

## 2026-10-13 — geo·transport 호스트 odroid 이전(ADR-110 proposed, Track 2): 브랜치 `docs/adr-110-geo-transport-on-odroid`

**다음 한 작업: 이 doc-only PR을 `lint.yml` 초록 뒤 머지해 `T-MAP-01`을 닫는다(`[x]`·tasks-done 이관은 T-GR-00-LEDGER
PR — 단일 소유) → **T-GR-00-LEDGER(journal 분리)가 어느 코드 PR보다 먼저** → `T-MAP-02`(geo·transport client
connect timeout 분리 — `httpx.Timeout(<기존>, connect=<connect 필드>)` 꼴, 팩토리 하나씩, geo 8곳·transport 3곳)는 Manager·Track 1과 코드 의존이 없어 병렬 착수를
제안하되(ADR-110 열린 결정 6, 설계 §13 사슬과 다름 — 소유자 확인) `geocoding.py`를 T-GR-01과 공유하므로 늦은 PR이
리베이스하고, 배포는 **첫 호스트 플립(transport 4a) 전**이다.**
Map은 n150에 남고 값은 Manager가 갖는다 — Map 쪽에서 기다리는 외부 조건: (a) Manager ADR-58 머지·T-MGR-01b의 compose
`map-api → geo-api` 간선 삭제 뒤 n150 `ensure map` 성공, (b) transport 플립(설계 §11.2 4a/5; T-MGR-01c의 compose 기본값
파생물)은 **odroid plane healthy ∧ `targets validate` transport.host == odroid ∧ odroid `timedatectl` synchronized yes**
(ADR-110 결정 7 '2~4b' 행)가 PASS인 뒤에만 n150 `ensure map`(Map target 전 서비스 재생성, 옛 URL 든 컨테이너 0개) +
transport allow-list에 n150 LAN 주소 `/32`(오늘 파일은 `.env.server14`), (c) geo 플립(8a/9, 메모리 예산 조건 통과 시만)은
풀로드·mv_refresh·키 정책 적용 완료('8a/8b' 행) 뒤 다음 날 n150 `ensure map`(전 서비스) + (풀로드였으면) geo 소비자 키
재발급·root `.env` 재적용 + 키 경로 200 + Track 1 효과 분기(풀로드+수용이고 T-GR-05 배포면 계획 1건 / dump 복원이면
0건 / 센서 미배포면 해당 없음 — 수용 추천, 소유자 결정 대기). geo 키는 오늘도 대조되므로 이전 자체로
키 의미가 바뀌지는 않는다(ADR-110 컨텍스트 4 — `9-전` curl은 선택 smoke). 소유자 결정 — ADR-110 열린 결정 6건(BFF
경로·geo 적재 방식+재계획 수용/skip·키 정책(VWorld 폴백은 Map 가드와 충돌해 불가)·회로차단·task 접두사 `T-MAP-`
임시·T-MAP-02 착수 순서).

- 정본: ADR-110(결정·근거·전환 절차 발췌 — 본문이 정본; Track 2 설계 파일은 세션 scratchpad 출처로 보존되지 않는다).
  연동 문서 `integration-map.md` §1~§4와 CLAUDE.md geocoding 줄에 "계획(ADR-110 proposed, 미구현)" 표식으로 넣었다.
  구현 전까지 모든 서술은 계획이다. LAN 주소 리터럴은 `#508` redaction guard 때문에 호스트 이름으로 썼다. 1차 리뷰
  19 finding + 2차 리뷰 17 finding + 3차 리뷰 17 finding(HIGH 1·MED 5·LOW 11) 전부 반영, 기각 0(journal 2026-10-13
  항목). T-MAP-02 코드 사양은 `httpx.Timeout(<기존>, connect=…)`이다 — `Timeout(connect=, read=)` 둘만은 httpx 0.28.1에서
  ValueError(설계 §13·§9.1 표기는 그 오류, Manager ADR-58·geo ADR-070 작성자에게 전달). 교차 ADR 셋(Manager 58·geo
  070·transport 014)은 병렬 PR에 작성돼 있고 미머지다.
- 코드 변경 없음. `.env.example:198,234` standalone 주석과 `GEO_HEAVY_POOL`/`mois_geocode_concurrency` 근거 문구 갱신은
  T-MAP-02 코드 PR에 싣는다.

## 2026-10-13 — geo 릴리스 재지오코딩 설계(ADR-109 proposed): 브랜치 `docs/adr-109-geo-release-regeocode`

**다음 한 작업: 이 doc-only PR을 docs lint 초록 확인 뒤 즉시 머지해 `T-GR-00`을 닫는다 → `T-GR-00-LEDGER`(journal·
tasks-done 다음 경계 분리, doc-only — `T-GR-00`의 `[x]` 전환·tasks-done 이관을 함께) → `T-GR-01`(스탬프 표
406·`dto/geo_dataset.py`·`dataset_version()`·`GeoCallStats.empty`) 착수.** 실측 `journal.md` 208,660 B·`tasks-done.md`
200,699 B(acceptance §T-GR-00-LEDGER). 소유자 결정 — ADR-109 "열린 결정" 13건, 특히 task 접두사(`T-GR-`
임시)·센서 기본 RUNNING·replay 적용 범위; 미결이면 권장안 기준(결정별 영향 조문은 §T-GR-00). T-GR-01은 결정
비의존이다. 코드는 geo ADR-069 배포와 병렬 가능하고(`dataset` 없는 응답 허용), 활성화 검증은 geo 배포 뒤다.
PR 묶음·의존은 acceptance §T-GR-00.

- 정본: ADR-109(결정·근거) + `docs/etl/address-geocoding.md`(코딩용 상세·테스트 목록). 연동 문서 `integration-map.md`
  §1·§2·§4에 "계획" 표식으로 넣었다. 구현 전까지 모든 서술은 "proposed, 미구현"이다.
- 배포 제약(T-GR-04 뒤): PinVi admin OpenAPI 스냅샷 재vendor가 Map API 배포보다 먼저.

## 2026-10-13 — 고속도로 돌발 job pool 고갈 수정: 브랜치 `fix/highway-incidents-pool`

**다음 한 작업: 적대 리뷰 → PR·CI(통합 두 lane)·머지 → 다음 Map pair 회전 뒤 `feature_notice_transport_highway_incidents_job`
수동 첫 적재 재시도.** PR은 열지 않았고 prod에는 아무것도 하지 않았다. 원인·증거는 journal 2026-10-13.

- `provider_run_lock` 본문이 lock 연결 하나를 순차로 쓴다(Dagster pool 1/0, ADR-107). GC drain도 같은 수정.
- 미결: 큐 경로 strict 실패 증거 client는 실패 경로에서 두 번째 연결을 요구한다(설계 결정 필요).

## 2026-10-13 — weather 잔재 정리: 브랜치 `chore/weather-remnant-cleanup`

**다음 한 작업: CI 전량 green → PR(조정자가 연다)·머지. 배포 영향 없음** — 죽은 코드·주석·문서만 바뀌었고 migration·
OpenAPI·런타임 경로 변화가 없다. 다음 Map pinned-pair 회전 때 이미지에 실린다.

- 지운 것: `make_weather_value_key`(+테스트), `SOURCE_PRIORITY`의 kma/airkorea, api 테스트의 고아 `_CURATED_*` 블록,
  admin UI의 weather 라벨·색. 남긴 것과 이유는 journal 같은 날짜 항목.
- 새 백로그: `T-WX-VNEXT-FREEZE`·`T-WX-SOURCEROLE`·`T-WX-DTO`·`T-WX-NOTICE-CLOSE`(+ Manager KMA env 외부 추적).

## 2026-10-12 — MOIS 재개형 chunk commit 적재(ADR-108): 브랜치 `feat/mois-chunked-resumable-load`

**다음 한 작업: 소유자 결정(ADR-108 "열린 결정") → 적대 리뷰 → PR·CI·머지 → Map pair 회전 → Manager
`feat/map-mois-source-volume` 설치 → `docs/etl/mois-license-feature-etl.md` §13.2의 업종 하나 검증 run.** 전체 적재는 그
검증 뒤 §13.3(이어 달리기 sensor를 켠다). PR은 열지 않았고 prod에는 아무것도 하지 않았다.

- 재개 키 = `(slug::mng_no, raw_payload_hash)` + primary feature active. 이미 그대로인 행은 지오코딩·변환 없이 재관측만,
  chunk(업종 안 500행)마다 transaction 하나. 새 표·마이그레이션 없음.
- 지오코딩: geo에 batch endpoint 없음 → bounded 동시 선조회(기본 2) + run 수명 LRU. 원천 `legal_dong_code` 행·적재된 행은 조회 안 함.
- run 크기: 기본 4시간 상한 → `budget_exhausted` tag → 이어 달리기 sensor(STOPPED). retry 1회. 큐는 MOIS를 건너뛴다.
- 원천 SQLite: 이미지 기본 `/opt/dagster/state/mois/mois_source.db`(appuser). 운영 volume은 Manager 브랜치.
- 설치 순서 주의: **Map 회전이 먼저**, Manager compose가 뒤(새 named volume이 이미지 디렉터리 소유자를 물려받아야 한다).

## 2026-10-07 — entrypoint 봉인에서 `api grpc` 제거: 브랜치 `chore/entrypoint-drop-api-grpc`

**다음 한 작업: CI 전량 → PR(조정자가 연다)·머지. 배포는 하지 않는다 — 다음 Map pinned-pair 회전 때 이미지에 실려
반영된다.** 안전한 이유: 운영 Manager compose(#1295)와 standalone compose(#1304)가 이미 `code-server start`로 띄우므로
최상위 `api grpc`를 띄우는 곳이 없다.

- `docker/dagster-entrypoint.sh` production 봉인은 `/usr/local/bin/dagster code-server start -h 127.0.0.1 -p <port> -m
  kortravelmap.dagster.definitions`(정확한 9-argv) 하나만 받는다. `api grpc`는 다른 모양과 같은 문구("production Dagster
  code server argv does not match the sealed launch contract")로 거부한다. local-dev의 preflight 분기에서도 뺐다.
- proxy가 띄우는 자식(`python -m dagster api grpc --socket …`)은 entrypoint를 지나지 않으므로 영향이 없다(n150 실측).
- 테스트: rejects parametrize에 `api grpc` 추가(먼저 RED 확인), accepts는 `code-server start` 정확한 argv 하나.

## 2026-10-06 — Map·PinVi 공통 Dagster 구현·재구축·live·머지 완료

[Common #28](https://github.com/digitie/kor-travel-common/pull/28) → [Map #1303](https://github.com/digitie/kor-travel-map/pull/1303) → [PinVi #576](https://github.com/digitie/pinvi/pull/576) 순서로 병합했다. Common·Map은 merge commit, PinVi는 main ruleset의 squash-only·linear history 정책에 따라 squash로 병합했다. PinVi 재구축 원본0058369와 검증 HEAD92d0f40는 remote tags codex/pinvi-map-runtime-20261006·codex/pinvi-map-reviewed-20261006 및 유지한 feature branch에 원본 이력을 보존했다. 저장소 설정은 변경하지 않았다. 최종 문서 포함 HEAD의 필수 CI, Common·Map main ancestry와 PinVi 보존 참조, 병합 tree 일치를 확인했다. 실제 paired 재구축, 두 독립 FULL 제품 리뷰·가이드 리뷰·최종 문서 리뷰, Chromium/Firefox×Map/PinVi live UI4건·8캡처, ACL40·D1 11건·D2 normal/attempt0·소유 fixture 정리·잔존0 검증을 완료했다.

머지 후 운영 API/UI/Dagster 여섯 이미지의 healthy 상태·설치 코드·배포 source·committed transaction이 기존 성공 증거와 같음을 실제 read-only 재확인했다. 최종 제품 Common a960bdb/Map1a3c467/PinVi0058369에 문서만 추가됐으며 재구축·장애 주입을 머지 HEAD에서 새로 실행한 것으로 집계하지 않는다. 격리 Map native raise/crash/stall·동시 정상 run·수동 복구는 관련 설치 코드/버전 불변 범위에 한정한다. 공유 운영 worker 장애 주입·운영 RSS 감소율은 미실측이다.

이 요청의 T-COMMON-DAGSTER는 완료 원장으로 이동한다. 기존 외부 transport/HAProxy 및 다른 미완료 task는 유지한다. 다음 작업은 기존 열린 backlog의 우선순위를 따른다.

[머지 후 실제 상태 증거](../reviews/common-dagster-2026-10-05/evidence/final-postmerge-runtime-attestation.json), [가이드·실패·리뷰·수용 이력](../reviews/common-dagster-2026-10-05/README.md). 아래 문단은 각 작성 시점의 이력이며 이 절이 최신 상태다.

## 2026-10-06 — Map·PinVi 공통 Dagster 실제 재구축·live 수용 완료

Common a960bdb, Map 1a3c467, PinVi 0058369의 제품113파일 두 독립 FULL 리뷰와 가이드 리뷰를 통과했다. 공용 Python은 bounded HTTP·경량 child health·실행 복구 정책을 제공하며 앱의 operation/lease/claim·비멱등 쓰기 계약을 유지한다. 요청별 응답4MiB/10초와 정리50ms, DB pool/step 제한·100개 batch를 적용했다. Map tick 조회의 오래된 batch history 정렬 지연은 상태 조건을 명시하여 native indexed LIMIT 경로로 줄였고 실제 summary/UI 복구를 확인했다.

운영 paired 재구축과 설치 source·관련 Common bytes·실제 이미지 identity·여섯 서비스 healthy를 검증했다. Chromium/Firefox×Map/PinVi 실제 UI4건과 캡처8개를 직접 확인했다. ACL40·D1 11건·D2 정상 수용/validator·소유 fixture purge1/7·잔존0/ACTIVE없음/BLOCKED없음까지 통과했다. Common의 ESM export를 읽기 위한 type=module은 별도 테스트 이미지 package.json에만 추가하고 실제 마지막 layer/semantic delta를 증명했다. 앞선 모든 실패·초기 BLOCK와 수정 후 PASS 원문은 보존한다.

격리 native Dagster에서 실제 raise·worker crash·stall/timeout 뒤 수동 재시도와 동시 정상 job을 확인했다. 최종 Map 운영 Dagster 이미지의 관련 설치 코드와 버전이 이전 격리 이미지와 같은지, 실제 최종 이미지 ID가 배포 기록과 맞는지 독립 검증했다. 이 결과는 해당 불변 코드 범위에 한정해 이어받는다. 공유 운영 DB의 worker 장애 주입이나 운영 RSS 감소율 실측으로 설명하지 않는다. 유한 응답·batch·동시성 구조와 합성 메모리 측정은 운영 RSS와 구분한다. 기존 인간 dirty checkout·외부 transport/HAProxy 후속은 보존한다.

다음 한 작업은 문서 포함 exact HEAD CI 통과 후 Common #28 → Map #1303 → PinVi #576 순서로 merge commit 병합하는 것이다. 제품 Git pin의 ancestry를 보존한다. 이 절이 현재 상태이며 아래의 진행 중/NOT_RUN 문단은 이전 시점의 이력이다.

[실제 검증·리뷰 원문과 실패 이력](../reviews/common-dagster-2026-10-05/README.md), [공통 적용 가이드](../runbooks/common-dagster.md).

# resume.md — 현재 진척도와 다음 한 작업

## 2026-10-05 — Map·PinVi 공통 Dagster 보강 (진행 중)

ADR-107과 [적용·복구 가이드](../runbooks/common-dagster.md)에 따라 공통 Python HTTP/Dagster·로그인·메뉴·대시보드를 채택했다. 요청별 연결·응답/시간 상한·활성 run 별도 조회·step/DB 연결/100개 batch를 적용한다. 쓰기 run 자동 복제 없이 기존 operation/lease/claim 복구 계약을 유지한다. [검증 기록](../reviews/common-dagster-2026-10-05/README.md)의 고정 후보 2인 리뷰·운영 재구축·live·CI·merge를 완료해야 한다. 원래 인간 dirty checkout은 보존했다.

## 2026-10-05 — standalone compose code-server `code-server start`: 브랜치 `chore/standalone-compose-code-server-start`

**다음 한 작업: CI 전량 → PR(조정자가 연다)·머지. 배포 영향 없음(standalone compose·주석·문서만, prod는 Manager
compose).** 그 뒤 후속: `docker/dagster-entrypoint.sh` 봉인에서 `api grpc` 분기 제거(+ 수용 테스트 parametrize 정리) — 2026-10-07 `chore/entrypoint-drop-api-grpc`에서 처리.

- standalone healthcheck는 proxy health + 자식 `ListRepositories`(load error면 실패). n150 실측으로 CLI
  `grpc-health-check`는 load error에도 rc=0임을 확인했다.

## 2026-10-05 — 인계: 공용 Dagster 완주 이후 (Codex 등 다음 에이전트는 여기부터)

**다음 한 작업: [`docs/handoff/2026-10-05-shared-dagster-handoff.md`](../handoff/2026-10-05-shared-dagster-handoff.md)를
읽고 §3 TODO를 이어간다.** 2b·2c(weather retention·겹침 skip)는 2026-10-07에 완료하고 배포했다. 다음은 2b의 새 retention 첫 run 확인(2026-10-07 16:45Z)이다. n150 변경 작업 전에는 반드시
사전 점검(`docs/handoff/n150-scripts/preflight.sh`)을 통과시킨다.

- prod(2026-10-07): Map `1a3c4673` · PinVi `0058369c` · Manager `b5f4dcfb`(#466 C6c family 규칙) ·
  transport `c6105233` · weather `a44ed9c3`(python-kma-api `12e7f1f1`). concierge까지 6개 location이 모두 공용 Dagster plane에 있다.
- 2026-10-07: Map main frontend `audit:high`가 10-06부터 빨갛던 것을 #1309(sharp 0.35.5 · source-map-js 1.2.2)로 닫았다.
  entrypoint 봉인에서 `api grpc`를 뺐다(#1308). 이 변경은 다음 Map 회전 때 prod에 반영된다.
- 일정: ~10-19 weather DEFAULT purge, ~11-02 옛 Dagster 메타DB 5개 DROP.
- 소유자 확인 대기: OPNsense HAProxy Map UI `timeout server` 30s→120s.

## 2026-10-04 — D2 restored api-audit: 브랜치 `fix/d2-fixture-restored-audit`

**다음 한 작업: PR(조정자가 연다) → CI 전량 → 머지 → 다음 Map pinned pair. 그 전에 현재 BLOCKED
(`live-20261004102457-782ce6e6b79b`)는 n150 `~/d2-adjudicate-782ce6e6.sh --dry-run` → `--execute`로 판정한 뒤
`/root/run-d2.sh`를 다시 돈다.**

- spec이 실패한 run은 이제 `test-failed-restored`로 기록되고 `recover`가 통과할 수 있다(`api-audit --expect restored`).
- **소유자 후속(edge, 저장소 밖):** OPNsense HAProxy의 Map UI backend `timeout server`를 30초에서 늘려라(예: 120초).
  2026-10-04 D2의 admin create가 약 30초 걸려 edge에서 잘린 것으로 보인다. 별도로 그 create가 DB에서 30초 걸린 원인
  (feature insert +12초, override +29초, 당시 load 약 9)도 조사 대상이다.
- a68c2b7d로 다시 도는 D2는 여전히 엄격한 감사를 쓴다 — 같은 절단이 다시 나면 같은 방식으로 BLOCKED된다.

## 2026-10-04 — transport 소비 후속(Low 다섯): 브랜치 `fix/transport-consumer-lows`

**다음 한 작업: CI 전량 + 적대 리뷰 → PR·머지(소유자 지시: PR은 머지 직전에) → 다음 Map pinned pair. 배포 영향 없음
(migration 없음).**

- 재시도 예산은 run 하나에 하나(`upstream_retry.sharing_run_retry_budget`) — 큐 run의 scope들이 나눠 쓴다.
- transport 503은 `retryable=True` step 실패, 공항 0건은 `transport_empty`, 비-JSON 본문은 `transport_malformed_upstream`.
- 가격 feature는 place locator로 bjd·시도·시군구를 이어받는다(`list_primary_place_locator` 행 5-tuple).
- 관리 UI 로그인 감사 fetch 3초 timeout(실패는 `console.warn`). transport 설정 문서는
  `packages/kor-travel-map-dagster/README.md`가 정본.
- 적대 리뷰 반영: locator 지역 코드는 행별 관대 처리, `retryable=False` transport 실패는 asset step 재시도를 끈다,
  큐 경로 503은 재큐잉하지 않는다(결정). 배포 뒤 첫 가격 적재가 가격 feature 주소를 한 번 고쳐 쓴다.

## 2026-10-02 — Dagster entrypoint가 `code-server start`를 받는다: 브랜치 `fix/dagster-entrypoint-code-server`

**다음 한 작업: CI 전량 + 적대 리뷰 → PR·머지 → 다음 Map pinned pair 배포(이 이미지가 핀에 오른다) → 그 뒤에만
Manager `fix/dagster-code-server-reloadable` 설치(Map code-server를 `code-server start`로 바꾼다) → C7 재실행.**

- 순서가 계약이다: 이 이미지 전의 Map은 `code-server start`를 봉인에서 거부하므로 Manager compose를 먼저 설치하면 Map
  code-server가 뜨지 않는다. 이 이미지는 `api grpc`도 받으므로 지금 compose 아래에서 먼저 핀에 올려도 안전하다.
- production exec가 `PYTHONSAFEPATH=1`을 내보낸다 — `-I`가 이어지지 않는 자식 Python의 cwd-on-`sys.path`를 막는다.
- 후속: standalone `docker-compose.yml`의 code-server 전환(+자식에 묶은 probe), 전환이 끝나면 봉인에서 `api grpc` 제거(둘 다 처리: #1304, 2026-10-07 `chore/entrypoint-drop-api-grpc`).

## 2026-10-02 — 주유소·휴게소·돌발·공항 원천 이관(ADR-106): 브랜치 `feat/transport-api-sources`

**다음 한 작업: 배포 순서 — transport `fix/fuel-latest-prices-incremental` → `feat/map-service-exports` 머지·배포(0022·0023,
`TRANSPORT_SERVICE_EXPORT_TOKEN`·`REST_AREA_COLLECTION_ENABLED=true`) → Manager 브랜치(토큰을 Map dagster에) → Map PR
머지 → 다음 Map pinned pair(migration 404 전진) → C7 재실행(`E2E_C7_SCHEDULE=feature_place_transport_airports_monthly_schedule`).**

- Map 이 여섯 dataset의 원천은 transport export다. transport가 내려가 있으면 해당 적재가 실패한다(오래된 값을 새 값처럼
  적재하지 않는다). 돌발은 transport 수집이 30분 넘게 성공하지 못하면 503 → Map run 실패 → notice를 닫지 않는다.
- n150 `.d2-live.env`의 C7 schedule·update operation 이름이 바뀐다(`feature_place_transport_airports_*`).
- transport export 계약은 pin하지 않는다(ADR-106 4번) — Map에 필요한 모양은 transport API를 직접 바꾼다.
- C7 기준 5(공항 operation)는 transport가 떠 있고 token이 맞아야 GREEN이다(`docs/runbooks/c7-prod-live-e2e.md`).
- 남은 것: transport 관리자 UI의 옛 `fuel_latest_prices` 읽기 모델 경고 코드(행이 사라져 표시되지 않음) 정리.

## 2026-10-01 — Map에서 날씨 feature·기상특보 notice 기능 삭제(ADR-105): 브랜치 `feat/remove-map-kma-dagster`

**다음 한 작업: CI 전량(통합 두 leg) + 적대 리뷰 → PR·머지 → 다음 Map pinned pair 배포(migration 401·402 전진, 되돌릴 수
없음, 백업 면제) → n150 `.d2-live.env`의 `E2E_C7_SCHEDULE=feature_place_krairport_airports_monthly_schedule` → C7 재실행.**

- weather kind 기능·KMA 특보 notice 기능을 Dagster·라이브러리·API·UI·DB에서 지웠다. 정의는 남는다. 산사태·교통 notice는 그대로.
- 402는 weather 전용 표 둘·함수 하나·인덱스 하나를 DROP하고 weather/KMA 특보 dataset을 비활성화한다. prod에서 실제로 지워지는
  행은 `ops.current_summary_runs` weather 2,875건뿐이다(feature 0행).
- **PinVi가 다음 짝을 막는다(배포 차단).** Manager `m05_isolated_harness.py`는 OpenAPI hash 불일치를 거부하고, PinVi
  `test_kor_travel_map_contract.py`는 `BeachPublicView.latest_weather`를 단언한다. 그래서 **PinVi PR
  (`chore/map-drop-weather`: Map OpenAPI 재vendor + 계약 테스트) → Map PR → pair 회전** 순서가 필수다. PinVi 날씨 자체는
  이미 kor-travel-weather를 쓴다.
- 같은 브랜치 후속 반영: run gate probe `map_run_heartbeat`, C7 `ops-c7-update-request-write`(krairport 큐 왕복),
  401 in-flight preflight, 403(KMA lineage 분기 제거), 핀 제거. 남은 것: Manager compose `KOR_TRAVEL_MAP_KMA_WEATHER_*`(Manager PR).

## 2026-10-01 — Map Dagster의 KMA 적재 경로 제거(ADR-104): 브랜치 `feat/remove-map-kma-dagster`

**다음 한 작업: CI 전량(통합 두 leg 포함) + 적대 리뷰 뒤 PR·머지 → 다음 Map pinned pair로 배포(migration 401 전진).**

- KMA job·asset·schedule·resource·큐 runner spec·handler binding을 지웠고 `401_retire_map_kma_refresh`가 카탈로그의
  KMA 적재 operation을 끈다. 재도입은 `test_map_dagster_has_no_weather.py`·`test_head_enables_no_kma_load_operation`이 막는다.
- 배포 영향(prod 읽기 전용 실측): Map KMA instigator·run 0(공유·옛 instance 모두), KMA 멤버십 import job·요청 0,
  KMA feature 0. 배포 뒤 Map location의 job 목록에서 KMA 5개가 사라지고 `/ops/datasets`의 KMA 갱신 capability가 없어진다.
- 후속: C7 러너 가족 정리(KMA 기반, 이미 실행 불가), `python-kma-api` 핀 제거, Manager compose `KOR_TRAVEL_MAP_KMA_*` env 제거.

## 2026-10-01 — Map 공유 Dagster plane cutover 완료, flip 전 drain 문서 정정: 브랜치 `docs/shared-plane-drain`

**다음 한 작업: 문서 PR 머지(소유자). 그 뒤 공유 plane soak 관찰(D6) — 옛 Map 전용 Dagster metadata DB는 보존(D1).**

- Map은 2026-10-01 05:54Z cutover로 05:58Z부터 공유 plane에서 돈다. C7 06:02Z GREEN.
- `docs/runbooks/docker-app.md` "공유 Dagster plane으로 옮기기 전의 drain"을 실제 절차로 고쳤다. writer drain은
  reconcile·run-status sensor까지 멈추고 run을 약 15초 뒤 끊으므로 flip 전 drain이 아니다. 절차는 자연 종료 →
  330초 대기 → `ops.import_jobs` 게이트 0 → queue는 열어 둔다(정본은 Manager topology §7·`dagster-shared-cutover.sh`).

## 2026-10-01 — Map shared-plane 차단 항목: 브랜치 `feat/dagster-shared-map-prep`

**다음 한 작업: CI 전량 + 적대 리뷰 뒤 머지 → 다음 Map pinned pair로 배포(Map 전용 instance에서 동작 불변).**

- run 조회(reconcile sensor, coalescing schedule 둘)는 `map_runs_filter()`로 Map code location만 읽는다. run-status
  sensor는 자기 location만 본다.
- API: `KOR_TRAVEL_MAP_API_DAGSTER_INTERNAL_GRAPHQL_URL`(호출) / `…_DAGSTER_GRAPHQL_URL`(보고·C7 hash). flip 때
  Manager가 호출 URL을 `http://127.0.0.1:11002/graphql`, 공개 URL을 `https://<dagster-host>/graphql`로
  렌더하고 allowlist에서 공개 host를 뺄 수 있다.
- n150 `/root/.d2-live.env`: 지금은 새 `repin.sh`(호스트 사본 재설치 뒤)가 `E2E_C7_PINVI_DAGSTER_SERVICE`를
  `pinvi-dagster-code-server`로 고치고 `E2E_C7_MAP_DAGSTER_CONTROL_PLANE=own`을 덧붙인다. flip 값(URL·hash·Basic
  Auth 파일)은 `scripts/n150/README.md`.
- flip 전 drain: 옛 instance에만 run이 있는 active operation을 먼저 끝낸다(`docs/runbooks/docker-app.md`).
  flip 뒤 reconcile은 Map run이 200건 이하면 null cursor로 처음부터 훑는다.

