# journal 아카이브 — 2026-11 (d)

[현행 기록](../journal.md)에서 docs/tasks-rule.md §8에 따라 완전한 절을 원문 그대로 분리했다. 읽기 전용 이력이다. 상대 링크만 `docs/archive/` 기준으로 다시 맞췄다.

## 2026-11-21 — 관리자 프런트 소수정 셋: drawer e2e flake·모바일 44px 터치 표적·파이프라인 비활성 사유

- `admin-shell.spec.ts` "mobile: 메뉴 버튼이 좌측 drawer를…"의 간헐 실패는 drawer `slide-in-from-left` 도중 `boundingBox().x`를
  잰 것이다(x<0). `data-state=open` → `getAnimations()` finished → `expect.poll(x)==0`으로 바꿨다(임의 sleep 없음).
- 모바일(md 미만) 상단 바 동작은 라벨이 숨어 32px 아이콘 버튼이었다. 셸 동작 래퍼(`map-shell-actions`)와 icon 크기 Button에
  `max-md:min-h-11 max-md:min-w-11`(44px)을 걸었다 — 데스크톱은 h-8 그대로. 메뉴 버튼·drawer 닫기는 공통 셸이 이미 44px.
- `Button`에 opt-in `focusableWhenDisabled`: 사유(`disabledReason`)가 있는 비활성을 native `disabled` 대신 `aria-disabled`로
  두고(활성화는 onClick에서 막음) hover/focus tooltip + 상시 `aria-describedby`(sr-only 형제)로 사유를 노출한다. 파이프라인
  페이지 동작 버튼(헤더 갱신 요청 생성·요청 dialog·스케줄 명령/cron/claim·실행 취소/run-now)에 적용하고 스케줄 잠금
  사유(`scheduleControlsDisabledReason`)를 채웠다. 다른 화면은 그대로(native disabled + `title`).
- 시험: vitest `button.test.tsx`(icon 크기 min-size·opt-in 의미), Playwright 모바일 44px·데스크톱 32px, 파이프라인 사유
  tooltip/설명(`toHaveAccessibleDescription`). OpenAPI 변경 없음. 배포하지 않았다.

## 2026-11-21 — T-READ-12 저배율 집계가 연결 6번째 실행부터 generic plan으로 뒤집힘

- 증상(운영 읽기 전용 조사): `/v1/features/in-bounds` zoom 7 sido 집계(pg_stat_statements queryid
  -1199203723901693282, API mean 480 ms·stddev 370)가 정상상태 ~630 ms, 꼬리 1–4 s, read_timeout 503 하나.
- 원인: asyncpg는 집계 SQL을 연결마다 prepared statement로 재사용하고 `plan_cache_mode=auto`는 6번째 실행부터
  generic plan을 고려한다. generic plan은 bbox 선택도를 기본값으로 봐(rows=1) `idx_feature_cluster_points_coord_gist`
  직렬 scan을 고른다(685–902 ms). custom plan은 Parallel Seq Scan + HashAggregate(147–191 ms). 세션에서
  `force_custom_plan`이면 146–154 ms, 계획 비용 약 7 ms. harness·tier-1 gate는 매번 `EXPLAIN`으로 계획해 이 전환을
  볼 수 없었다.
- 고침: `_CLUSTER_HASH_AGGREGATE_ON_SQL`/`_OFF_SQL`이 `enable_sort`와 같은 문장에서 `plan_cache_mode`를
  `force_custom_plan`으로 두고(transaction-local) 집계 뒤 직전 값으로 되돌린다. harness·tier-1 gate는 같은 상수를
  import하므로 그대로 따라온다. `scripts/read_path_probe.py`에 case별 warm-up(`--warmup-per-case`, 기본 6 × pool 15 =
  90, 분위에서 제외)을 더해 결과가 연결 나이에 흔들리지 않게 했다.
- 시험(n150 gate-slot, testcontainers pg18): 같은 연결에서 sido 집계 8회 뒤 그 prepared statement의 `generic_plans`가
  0이고 EXPLAIN이 HashAggregate·좌표 GiST 없음(전 kind·point-only 두 변형). 고침을 되돌리면(`force_custom_plan` →
  `auto`) 두 변형 모두 `generic_plans` +3·`custom_plans` +5로 빨개진다 — 시드 840행에서도 운영과 같은 6번째 전환이
  재현된다. 관련 통합·probe unit 19 passed.
- 다른 hot 질의 점검(운영 읽기 전용, 2026-11-21 10:39Z, io-guard 0, pg 18.6, `SET LOCAL ROLE ktm_feature_service`,
  harness viewport의 SQL·인자를 SQL `PREPARE` 뒤 같은 연결에서 auto 8회 + `force_custom_plan` 4회, 중앙값 ms):
  sido point-only 108 → **953**(6~8회 1,519·953·620, 강제 custom 114), sido 전 kind 222 → **654**(강제 172) — 고친 대상.
  items in-bounds(같은 `_FEATURES_IN_BBOX_SQL`)는 6번째부터 generic(Nested Loop, `idx_features_coord_gist`)을 고르지만
  갈린다 — 서울 zoom 14 500건은 172 → 83(generic이 더 빠름), 서울 밀집 200건은 52 → 79(6번째 1회 536). 같은 prepared
  statement를 두 화면이 나눠 쓰므로 강제하면 한쪽이 손해라 **고치지 않았다**. 100 km nearby(14/12/11)·카페(146/172/149)·
  부산 맛집(407/429/423)·서울 맛집(166/166/166)은 generic을 한 번도 고르지 않았다(custom 비용이 더 낮다).
- OpenAPI·migration 변화 없음. 배포하지 않았다(부모 통합 회전).

## 2026-11-21 — 관리자 프런트 ui 0.2.4(TabsTrigger focus 정본화)와 Map 탭 override 제거

- `@kor-travel/ui` 0.2.3→0.2.4·tokens 0.1.4→0.1.5(common #79, main pack `9691080c`, docs run 44882394234 artifact
  14698374408; sha256·SRI가 catalog #80과 같음)를 vendor하고 guard·`common-ref`를 `c3f8e6a1`로 올렸다. toast 0.1.4는
  Map이 쓰지 않아 받지 않았다(0.2.3 채택 때와 같음). ui·tokens 의존 목록은 그대로이고 ui peer만 tokens 0.1.5다.
- 공통 0.2.4 TabsTrigger focus가 FS-7.8 단일 outline 2px·offset 2px(`outline-kt-focus`)가 되어 Map
  `components/ui/tabs.tsx`의 0.2.3용 덧대기(`focus-visible:border-transparent`·`ring-0`·`outline-focus`·전환 좁히기)를
  지우고 공통 Tabs를 그대로 다시 내보낸다.
- 시험: vitest `tabs.test.tsx`는 트리거의 `focus-visible:` 변형이 정확히 `outline-2`·`outline-offset-2`·`outline-kt-focus`
  셋이고 ring 유틸·`transition-all`이 없음을 본다. Playwright `admin-shell.spec.ts` 탭 포커스 검사에 테두리 색 불변을 더했다.
- Map admin OpenAPI 변경 없음. 배포하지 않았다(부모 통합 회전).

## 2026-11-21 — T-READ-11 검색 접기 대표 판정이 hashed SubPlan으로 뒤집힌 회귀("부산 맛집" 382→575 ms)

- 증상: n150 prod "부산 맛집" 서버 p50이 기준선(T-READ-01) 382 ms에서 575 ms로 올랐다. 코드 변경이 아니라 계획 변경이다.
- 원인(읽기 전용 EXPLAIN ANALYZE): `dedup_ordered`의 MCST 판정 `EXISTS (…)`를 Postgres가 `ANY`로 바꿔 hashed SubPlan
  대안을 함께 만들고, `source_links`/`source_entities` autoanalyze 뒤 hashed 쪽을 골랐다 — 질의마다 MCST primary
  88,526행 전부로 해시를 지었다(~176 ms). 실제로 판정이 필요한 행은 무리가 둘 이상인 소수다.
- 고침: 판정을 상관 스칼라 부분질의 `(SELECT true … LIMIT 1) IS NOT NULL`(`_SEARCH_DEDUP_DEMOTED_PRIMARY_SQL`)로 —
  LIMIT 스칼라 부분질의는 hashed SubPlan이 될 수 없어 행마다 `source_links` 인덱스로 찍는다. 읽기 전용 실측:
  부산 맛집 585 → 383 ms(같은 51행), 서울 맛집 144 → 157 ms(+13, 수용). OpenAPI·migration 변화 없음.
- 시험: 종전 `EXISTS`로 되돌린 SQL과 같은 행·같은 순서(통합), 판정 SubPlan이 hashed가 아님(계획 모양, 통합).
  함정: pg18 `EXPLAIN (FORMAT JSON)`의 `Subplan Name`에는 "hashed"가 없다 — hashed는 그 SubPlan을 참조하는 식에만
  `(hashed SubPlan N)`으로 찍힌다. 이름만 보던 첫 판은 종전 `EXISTS`에도 초록이었다(n150에서 빨개지게 해 보고 발견).
  고친 판은 VERBOSE 식 참조를 보며, 종전 `EXISTS`는 이 시드에서도 hashed로 계획되어 빨개진다.

## 2026-11-21 — CI 통합 job 35% 정체(6시간 취소)의 원인: nearby 동등성 시험의 통계 공백 + 강제 계획 실행

- 증상: `pytest integration (PostGIS, pg18)`이 `01b602e3`(#1523)부터 35% 줄 뒤에 멈춰 6시간 뒤 취소(run
  44632917554·44667945938, 그리고 다음 push로 취소된 44806776288도 같은 자리에서 1시간 45분 정체). 통과한
  런도 같은 구간(전체 1,815건 중 649~720번)이 **17~23분** 걸렸다 — #1520(T-READ-09, `2e58b828`)부터. 그 전
  (#1519·454)은 1.5분. 즉 #1522(455 trigger·병렬 집계)가 아니라 #1520이 들인
  `tests/integration/test_features_nearby_equivalence.py`가 출처다. #1523은 우연히 겹쳤다.
- 재현(n150, CI와 같은 한 세션 전량, `--durations`, 60초마다 `pg_stat_activity`·`pg_locks` 스냅숏): KNN 시험
  581초, coord page walk 543초, target walk 166초 — 이 셋이 CI의 17~23분이다. 정체 동안 **대기 잠금은 0건**,
  backend는 `active`로 CPU를 썼다 — lock wait·deadlock이 아니다.
- 원인: 그 시험의 `_seed`가 provider 계보 표(`source_links`·`source_entities`·`source_entity_heads`·
  `source_records`)와 `feature_notices`에 1천여 행씩 넣고 `features`만 ANALYZE했다. 세션 DB에서 그 표들은
  한 번도 분석되지 않아(`reltuples = -1`) planner가 행 수를 1로 본다. 그래서 공개 notice 감산 subplan을 색인
  조건 없는 중첩 루프(`pk_source_entity_heads`를 filter로 66만 번 훑기)로 풀었고, 같은 파일의 앞 시험들이
  남긴 상태에서 **행 11개 page 한 문장이 130초**(2.9억 buffer hit)였다(기본 planner 설정, EXPLAIN ANALYZE 실측).
  KNN 시험은 거기에 `enable_seqscan/bitmapscan = off`를 걸고 그 강제 계획을 **실행**했다 — 모든 표의 접근
  경로가 비틀린 계획이라 n150에서 문장 하나 4분+, CI에서는 끝나지 않았다. 비용이 앞 시험이 남긴 표 상태에
  따라 세제곱으로 커져 간헐적이었다.
- 고침: ① `_seed`가 쓴 표 전부를 ANALYZE(transaction 안 ANALYZE는 자기 미commit 행을 센다). ② KNN 시험은
  강제 스위치 아래 계획을 세우기만 하고(실행 안 함) "KNN scan 바로 위가 `Limit`"으로 조기 정지를 본다 —
  후보의 `FETCH FIRST … WITH TIES`를 지우면 빨개지는 것을 확인했다. ③ CI 통합 job에 시험 하나 600초
  (`pytest-timeout`, thread 방식 — 이름과 stack을 찍고 끝낸다)와 job 90분 상한, 수동 PostGIS workflow도 같은
  시험 상한. 결과(n150): coord walk 543→4.3초, target 166→4.1초, KNN 581→0.7초.
- 제품 SQL은 바꾸지 않았다 — 운영 DB는 통계가 있다. 같은 모양(행마다 도는 notice 감산)이 통계 없는 표에서
  무너진다는 것은 시험 시드가 큰 표를 새로 채울 때 함께 ANALYZE해야 한다는 뜻이다.
- 이 절로 journal이 225,297 B가 되어 §8 경계를 넘었다 — 2026-10-24의 완전한 절 23개를
  [journal-2026-10i.md](journal-2026-10i.md)로 원문 그대로 옮겼다(상대 링크만 재기준화, 옮긴 조각과
  원래 구간 바이트 일치 확인). live에는 제목 stub을 남겼다.

## 2026-11-21 — C7 prod GREEN(t1121b, Map `24ffd5a2`) — 네 spec 전부 통과

- 결과: runner rc=0, lane 잔여 없음(audit rc=0), evidence `run-20261120T230130Z-3626497`. spec별 —
  `ops-c7-read-auth` 7/7, `poi-cache-targets-write` @c7-causal 2/2, `ops-c7-update-request-write` 2/2,
  `ops-c7-schedule-write` 2/2. 마지막 GREEN(`bafec797`, 10-03) 이후 첫 GREEN이다.
- 이번 회차에서 고친 것: #1524(파이프라인 "새로고침" 둘 — 공통 Dagster 패널), #1525·#1526(logout 순서가
  acde3726부터 "성공 응답 뒤 close(1000)" — 관측점을 close 호출 기록으로), 그리고 **운영 설정** 하나 — C7의
  `/root/.d2-dagster-basic-auth`가 2026-10-01 값이라 gateway가 401을 냈다(소유자가 10-24 Dagster UI 비밀번호를
  바꿈). 현재 `.env`의 `KOR_TRAVEL_DAGSTER_UI_PASSWORD`로 다시 썼다(root 0600 한 줄, 옛 파일은 `.bak-<UTC>`).
  Dagster UI 비밀번호를 바꾸면 이 파일도 같이 바꿔야 한다.
- 복구: BLOCKED 네 번(t1120b·t1120c·t1121a·t1121b) 모두 runbook §4로 — journal·sentinel을 root 전용
  `/root/c7-recovery-<tag>-<UTC>/`로 복제·SHA-256 기록, 읽기 전용 검증(C7 소유 target 0, schedule RUNNING,
  활성 실행 0) 뒤 runtime·BLOCKED를 그 디렉터리로 **이동**(삭제 없음). 운영 쓰기는 매번 target `restored`.
- 회전: t1120c(`db8497f2`)·t1121a(`9663598b`)·t1121b(`24ffd5a2`), 모두 chain17 + freeze, D1·D2 GREEN, PinVi `716781d0` 그대로.
- 남은 것: main CI의 `pytest integration (PostGIS, pg18)`이 `01b602e3`(#1523)부터 35% 지점에서 6시간 멈춘다
  (#1522 `c5bae138`까지는 통과, #1523은 Python 변경 없음 — 간헐 hang 추정, 원인 미규명). #1524~#1526은 그 위에서 병합했다.

## 2026-11-21 — C7 t1121a: logout 관측점을 `close()` 호출 기록으로(#1525 방식은 page 평가가 막힘)

- #1525(t1121a, Map `9663598b`) 뒤에도 `LAST: 실제 로그아웃` 1건 실패(38.4초, 나머지 6건 GREEN, target `restored`).
  #1525는 /login 문서 이동을 `page.route`로 붙잡고 그 사이 옛 문서에서 close code를 읽으려 했는데, **문서 이동을 붙잡은
  동안에는 page 평가가 진행되지 않는다**(자체 세션 probe: close 대기 5초 timeout, redirect 미완).
- 붙잡지 않으면: logout 응답 200 뒤 24 ms에 /login 문서가 commit되어 close handshake가 끝나기 전에 문서가 바뀐다 —
  JS `close` 이벤트도 Playwright `close` 이벤트도 옛 문서에서 나지 않는다. 결정적인 사실은 앱이 redirect **전에 동기로**
  `close(1000)`을 부른다는 것.
- 고침: init script가 `WebSocket.prototype.close`의 ops live 호출을 같은 탭 sessionStorage에 남기고(click 전 비움),
  /login 도착 뒤 읽는다. 단언은 logout 응답 ok·close 호출 code 1000·|호출−응답| ≤ 2초·ticket/socket 재생성 없음.
  자체 세션 probe로 동일 기제 확인(close 호출 1000, 응답과 -2 ms, 31초 동안 재연결 0).

## 2026-11-21 — C7 t1120c: read-auth 6/7, 마지막 logout 시험은 spec의 순서 가정이 낡음

- #1524 배포(t1120c, Map `db8497f2`) 뒤 C7 `ops-c7-read-auth` 7건 중 6건 통과(count/state·4401·4408 복구·rotation·
  projection 복원 모두 GREEN), `LAST: 실제 로그아웃` 1건이 7.2초에 실패. 운영 쓰기는 target 하나가 `restored`로 끝났다.
- 원인: `acde3726`(2026-10-05)이 로그아웃 순서를 "socket close → logout POST"에서 "logout POST **성공 뒤**
  `publishAdminLogout`(close 1000) → /login"으로 바꿨다(실패한 logout은 live를 유지하고 재시도). spec은 logout
  **응답을 붙잡고** close를 기다려 교착 → 5초 뒤 route handler throw. 마지막 C7 GREEN(`bafec797`, 10-03)은 그 이전이다.
- 고침(spec만): logout 요청은 건드리지 않고 `/login` 문서 이동을 잠깐 붙잡아 옛 문서에서 close code 1000을 읽는다.
  단언은 logout 응답 ok·redirect 전 close 1000·응답 뒤 close 지연 ≤ 2초·ticket/socket 재생성 없음.

## 2026-11-20 — C7 `ops-c7-read-auth` 첫 시험 5초 실패: 파이프라인 화면의 "새로고침" 둘

- t1120b(Map `01b602e3`) C7 첫 시험이 5.06초에 실패했고 나머지는 serial이라 건너뛰었다(journal 모두 `*_pending`, 운영 쓰기 없음).
  기대 시간 상한(15초)보다 짧아 재시도 없는 실패, 즉 strict locator 위반이다.
- 운영 UI에 읽기 전용 Playwright probe(C7 실행 이미지, 로그인·화면 이동·GET 새로고침만)로 재현: 데이터셋 요약·딥링크·
  파이프라인 h1은 모두 통과, `/ops/pipeline`에서 `getByRole("button", { name: "새로고침", exact: true })`가 **2개** —
  상단 바 동작과 실행 탭의 공통 Dagster 운영 패널(`@kor-travel/ui` DagsterOperations, `data-slot="dagster-operations-refresh"`).
- 그 패널은 2026-10-05 `acde3726`에서 들어왔고 마지막 C7 GREEN은 그 전(`bafec797`, 10-03)이라 이번이 그 뒤 첫 C7이었다.
  #1523(공통 AdminShell)의 원인이 아니다. 고침: spec의 새로고침 세 곳을 공통 셸 `data-slot="admin-shell-actions"` 안으로
  한정(`shellRefreshButton`). probe로 두 화면 모두 1개·enabled 확인.
- 남은 일: C7 lane은 BLOCKED 그대로(runbook §4 복구는 소유자), 다음 회전에서 C7 재실행.

## 2026-11-19 — 관리자 프런트 공통 AdminShell(ui 0.2.3) 채택과 버튼 테두리(FS-7.8)

- `@kor-travel/ui` 0.2.1→0.2.3·tokens 0.1.2→0.1.4(common #70·#71, main pack `0e2a3f5a`, SRI는 원장과 같음)를
  vendor하고 guard·`common-ref`를 `d644632e`로 올렸다. toast는 Map이 쓰지 않아 받지 않았다. 0.2.2의 VirtualTable
  변경은 바깥 `min-w-0` 한 줄이다.
- 자체 rail·헤더 셸(`components/admin-shell.tsx`)을 공통 `AdminShell`+`AppMenu`로 바꿨다. lg 이상은 좌측 rail(접힘 키
  `kor-travel-map:sidebar-collapsed`, 기존 "1"/"0" 유지), 그 아래는 상단 바 메뉴 버튼 → 좌측 drawer다(예전엔 메뉴가
  상단 가로 띠로 펼쳐졌다). 맨 위는 한 줄(약 48px) 상단 바: h1 "영역 - 페이지"(영역 = nav 그룹, 홈은 "개요"), 페이지
  설명은 같은 줄에 작게(말줄임, 전체 문장은 title), 동작은 오른쪽 — md 미만에서는 라벨을 숨긴 아이콘 버튼
  (`ShellActionLabel`, 접근성 이름 유지). 워드마크 옆 "admin" 같은 앱 설명은 지웠고 breadcrumbs(2화면)는 상단 바에
  들어가지 않아 없앴다(같은 목적지가 동작 버튼에 있다). 여러 값 요약(`meta`: 백업 저장소·데이터셋 상태)은 본문 맨 위 한 줄.
- nav 정본을 `lib/admin-nav.ts`로 분리하고 페이지 metadata를 "영역 - 페이지 | kor-travel-map"으로 맞췄다. 공통
  `formatAdminTitle`은 `"use client"` 모듈이라 서버 metadata에서 부를 수 없어 같은 규칙을 로컬에 두고 시험으로 둘을 묶었다.
- 버튼 테두리 원인: Map `buttonInteractionClasses`의 **조건 없는 `outline-solid`**. 0.2.1 공통 recipe의
  `outline-none`을 이기려고 붙였는데, twMerge가 `outline-none`을 지운 자리에서 `outline-style: solid`가 상시로 남아
  모든 버튼에 기본 폭(medium = 3px) currentColor outline이 그려졌고, 포커스 때는 그 위에 `focus-visible:border-ring`
  색 테두리까지 겹쳤다. 0.2.3 공통 recipe가 focus를 outline 2px·offset 2px(`--kt-focus`)로 직접 내므로 Map 덧대기
  (`outline-solid`·`focus-visible:outline-*`·`ring-0`)를 모두 지우고 disabled 도달성(`disabled:opacity-100
  disabled:pointer-events-auto`)만 남겼다. globals.css에는 unlayered 버튼 상태 규칙이 없었다(`@layer base`의
  `:focus-visible` 하나와 `font: inherit`만). 옛 `.map-common-menu[data-collapsed]` 접힘 CSS는 AppMenu `compact`로 대체.
- 시험: vitest `admin-shell.test.tsx`(제목 형식·설명·meta·help·nav 21·접힘 키 형식·drawer 열고 링크로 닫힘),
  `admin-nav.test.ts`(공통 함수와 같은 문자열·영역 유도·문서 제목), `button.test.tsx`(7변형 모두 focus outline 한 벌·상시
  outline·ring 없음). Playwright `e2e/admin-shell.spec.ts`(PC 1280·모바일 390: 상단 바 한 줄·작은 설명·문서 제목, 모바일
  drawer 열기·닫기 버튼·메뉴 이동 뒤 닫힘·좌측 x=0·폭 ≤ 280, 쉴 때 outline 없음·Tab 2px 하나·누를 때 테두리 불변,
  모바일 아이콘 동작), `home-nav.spec.ts` 뷰포트 시험을 rail/drawer 기준으로 갱신.
- Map admin OpenAPI 변경 없음. 배포하지 않았다(부모 통합 회전).

## 2026-11-19 — T-READ-10 후속: 좁은 집계 표(alembic 455), T-101 재개

- 소유자 지시(2026-11-19): "전국 시도·전 종류 1,214 → 705 ms, 추가 개선", 목표 p50 < 300 ms. 같은 날 "사전집계도 허용" —
  **T-101 제외(2026-09-07)를 해제**했다. 제외 원문: "하지 않는다. 재개하려면 목표 SLO 정의와, exact-viewport(ADR-073
  accepted 계약) vs region-total 의미 택일이 선행한다 — 후자는 ADR 개정과 PinVi 소비자 계약 변경을 함께 부른다."
  이번 구현은 region-total이 아니라 exact-viewport를 그대로 지키므로 ADR-073·PinVi 계약을 건드리지 않는다.
- 후보 실측(n150 합성 42만 행, 반복을 교차해 잰 p50, 454 기준 약 700 ms):
  - 병렬 집계 — 공개 notice 감산 fragment(상관 subquery)가 scan을 parallel restricted로 묶는다. fragment는 notice가
    아닌 행에서 항상 참이라 notice 몫을 떼면 `Gather → Partial HashAggregate`가 된다. 단독으로 716 → 476 ms, point-only
    266 → 144 ms. 남은 비용은 route 5.8만 행의 `features` PK 조인과 넓은 route heap.
  - (b) 좁은 집계 표 + 병렬 — **채택.** 255 ms(아래).
  - single-pass(features 한 번 + geometry hash join) 611 ms, `parallel_*_cost` 조정·`max_parallel_workers_per_gather` 3 —
    이득 없음(기본값으로 병렬 계획이 나온다). work_mem — 묶음 20~3,500개라 HashAggregate가 기본 64 MB 안에 든다.
  - (a) 데이터 버전 캐시 — 버리지 않았지만 하지 않았다: 집계 결과는 `features`·subtype·`source_links`(provider 필터)·속성
    표·notice(시각) 모두에 달려 값싼 무효화 버전이 없고, harness가 재는 SQL을 줄이지 못한다. 좁은 표로 목표에 닿았다.
  - region rollup(지역별 사전 합계) — 좁은 표로 255 ms에 닿아 더 얹지 않았다(부분 포함 지역의 정확 계산·합계 drift 관리
    비용이 크다).
- 구현: `feature.feature_cluster_points`(Feature당 한 행: kind·category·지역 코드·coord·공개 3축 곱 `public`, route/area
  대표점·정확 범위, 범위 사각형 생성 컬럼) + AFTER ROW trigger 셋(`features` INSERT/관련 열 UPDATE/DELETE,
  route/area INSERT/`geom` UPDATE/DELETE). 각 trigger는 자기 몫 열만 upsert — core와 geometry를 두 transaction이 동시에
  바꿔도 둘 다 남는다. 집계는 (1) notice 아닌 point + bbox 안 route/area(병렬) (2) bbox를 가로지르는 route/area(실제
  geometry, MATERIALIZED) (3) notice(공개 view + fragment)로 묶어 (개수, 좌표 개수, 경도 합, 위도 합)을 합친다.
- 반영 시점: **동기식(지연 0)** — 쓰기 transaction 안에서 이미 맞는다. `tests/integration/test_cluster_points_sync.py`가
  좌표·지역 코드·분류·공개 3축·geometry 갱신/삭제/재삽입·Feature 삭제(cascade)마다 좁은 표 = migration backfill 식,
  집계 = 종전 SQL을 확인한다.
- 실측(n150 합성, 15회 교차 p50; 종전 → 454 → 455):

  | 질의 | 종전 | 454 | 455 |
  |---|---|---|---|
  | 전국 sido 전 kind | 1,297 ms | 711 ms | **255 ms** |
  | 전국 sido point-only | — | 254 ms | **107 ms** |
  | 수도권 시군구 전 kind / point-only | 146 / — ms | 128 / 92 ms | 66 / 37 ms |
  | 서울 읍면동 전 kind / point-only | 106 / — ms | 65 / 92 ms | 39 / 29 ms |

  전국 255 ms 중 약 140 ms는 합성 데이터의 bbox를 가로지르는 route 32개(2만 점짜리 포함)의 실제 교차 계산이다 — prod는
  전국 bbox를 가로지르는 route/area가 4개(2026-11-19 읽기 전용 조회)라 더 낮을 것으로 본다. 동등성: 개수 일치, 평균 좌표
  차 최대 2e-12도.
- 쓰기 영향(n150 합성, 같은 문장을 trigger 켜고/끄고, transaction rollback, 2회): 좌표를 바꾸는 50,000행 UPDATE 7.0~7.4 →
  10.2~10.9 s(+약 40%), 집계와 무관한 열만 바꾸는 50,000행 UPDATE 7.4~7.8 → 7.1~8.1 s(차이 없음 — trigger가 바로 돌아간다),
  INSERT 20,000행 2.2~2.6 → 2.7~2.9 s(+약 10~30%).
- HOT(T-READ-07): `features`에 열·색인을 더하지 않았다. 위 UPDATE 모두 trigger 유무와 관계없이 HOT 0(종전에도 0 —
  `updated_at` 색인). 큐레이션 해시: `features`·subtype 행이 바뀌지 않고 새 표는 어떤 `to_jsonb` 입력에도 없다.
- migration 455(합성 42만 행, tmpfs): 표·함수·trigger 수 ms, backfill 2.1 s, GiST 두 개 0.8 s, ANALYZE 0.4 s. 크기 92 MB
  (heap 58 MB). trigger 생성의 `SHARE ROW EXCLUSIVE`가 commit까지 세 표의 쓰기를 막는다 — prod(디스크)는 10~20 s로 본다.
  적재를 멈춘 뒤 배포한다.
- 적대 리뷰(1회): High 없음. Medium — 상태 전이(features → subtype → 새 표)와 geometry 갱신(subtype → 새 표)의 잠금 순서
  역전으로 deadlock 가능 → `features` trigger 이름을 `trg_features_zz_cluster_point`로 두어 subtype 동기화 뒤에 돌게
  고쳤다. notice·분류 필터·backfill 결합 시험 부족 → 보강. 남긴 Low: SERIALIZABLE 도메인 명령과 같은 Feature의 동시
  geometry 갱신이 새 표 행에서 40001을 낼 수 있다(재시도 대상), area 대표점은 쓰기 때 저장되므로 GEOS 판올림 뒤 새로 계산한
  값과 마지막 자리가 다를 수 있다(454의 route와 같다). TRUNCATE는 문장 trigger로, 복제 역할(`session_replication_role =
  replica`)은 trigger `ENABLE ALWAYS`로 덮었다(CI 통합 런에서 정리 도우미가 남긴 어긋남으로 드러났다). trigger 함수의 PUBLIC
  실행권은 걷었다(런타임 SECURITY DEFINER preflight). `ALTER TABLE … DISABLE TRIGGER`로 이름을 지목해 끄는 경로만 남는다.
- 배포하지 않았다(소유자 묶음 회전).
