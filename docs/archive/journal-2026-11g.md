# journal 아카이브 — 2026-11 (g)

[현행 기록](../journal.md)에서 docs/tasks-rule.md §8에 따라 완전한 절을 원문 그대로 분리했다. 읽기 전용 이력이다. 상대 링크만 `docs/archive/` 기준으로 다시 맞췄다.

## 2026-11-27 — 대표 원천을 쓰기 시점에 유지(ADR-125, alembic 459, T-READ-13)

- 근거(prod 읽기 전용, jit off, #1561 코드를 리터럴로 렌더링): `sort=provider` 첫 페이지 2.7 s(냉 6.5 s, hash 127 MB·정렬
  50 MB), `+provider_dataset_id`(MOIS) 2.0~2.4 s, `sort=name` + 드문 dataset(knps_shelters 22건) **19~44 s**(`lower(name)`
  색인을 걸으며 행마다 대표 원천 LATERAL), 흔한 dataset 9 ms. primary가 둘 이상인 Feature 817건(전부 서로 다른 provider)의
  대표가 "가장 최근 관측" 규칙이라 적재 주기에 따라 바뀌었다(729건이 가장 자주 적재되는 TourAPI).
- 결정(ADR-125): 대표 = 가장 먼저 붙은 primary 연결(`created_at`, `source_entity_key COLLATE "C"`). 규칙 view
  `feature.feature_primary_source_rule` 하나, 사본 `feature.feature_primary_sources`(Feature당 한 행)를 `source_links` 문장
  trigger 셋(transition table, 규칙 열이 바뀐 primary만)·`features` 행 trigger·TRUNCATE trigger가 같은 transaction에서
  맞춘다(`ENABLE ALWAYS`·`SECURITY DEFINER`). 재계산은 사본 행을 `feature_id` 순으로 잠근 뒤 새 문장에서 계산 — 같은 Feature를
  두 transaction이 바꿔도 write skew 없음. 열이 아니라 표인 이유: `row_revision` ETag·`features` 행 잠금·HOT. prod에서
  730건의 대표 provider가 바뀐다(primary 하나인 99.8%는 그대로).
- 읽기: 관리자 목록(키 단계는 사본 색인 keyset·dataset 색인, 꾸밈은 정본 `provider_datasets`), nearby(page 표시·`providers`),
  dedup 검토 둘. 공용 조각 `infra/primary_source.py`. 정합성 검사 F10(ERROR) 추가. OpenAPI 바이트 변화 없음.
- migration 459(한 transaction): 표·view·함수·색인 → trigger 없이 5만 행 조각 backfill(쓰기 안 막음) → trigger(`SHARE ROW
  EXCLUSIVE`, `lock_timeout` 5 s) → 같은 조각으로 따라잡기 → ANALYZE. prod 조각 하나의 규칙 계산 0.29 s(전체를 한 번에 하면
  worker마다 정렬 83 MB 디스크). 쓰기 대기 창 추정 3~6 s. 배포는 Manager one-shot, writer drain 선행.
- 적대 리뷰 2인: ① RR·SERIALIZABLE writer가 lock-only xmax를 지나 옛 snapshot으로 덮는 구멍(재현) → refresh가
  언제나 새 행 버전을 쓴다(+회귀 시험). ② 행 단위 upsert 비용 +2.5 ms/행 → refresh 보통 경로 두 문장으로 +1.1 ms/행.
  ③ 따라잡기가 규칙을 두 번 계산 → 한 번. ④ trigger 생성 잠금 순서가 writer와 반대(교착) → `LOCK TABLE features,
  source_links` 먼저. ⑤ 공개 view `source_raw_data`의 셋째 규칙 사본 → 유지 표로. ANALYZE·receipt는 창 밖으로,
  fillfactor 90.
- 합성 prod 규모(44.2만, 실제 dataset 분포, 로컬 PG18, 통합 시험과 같은 상자): provider asc 7.6 s → 3.9 ms, desc 2.5 ms, 22만
  번째 cursor 5.6 s → 3.0 ms, 드문 dataset + 이름 28.8 s → 2.1 ms, provider + MOIS 3.6 s → 298 ms, name·kind 회귀 없음. F10
  3.2 s·0건. 쓰기(운영 모양 — 연결 하나에 한 문장 upsert): 새 primary +1.1 ms/행, 같은 값 재적재 차이 없음.
- 시험: `tests/integration/test_feature_primary_sources_sync.py`(쓰기 종류별 사본=규칙, data-modifying CTE, replica 역할·런타임
  login, view 술어 push-down, 따라잡기 SQL 복구, 두 transaction 경쟁 2순서), `test_admin_feature_list_sort.py` 규칙·계획 갱신,
  unit SQL 모양·F10 순서. head 오라클·migration graph·runtime 권한 표 갱신.

## 2026-11-27 — 관리자 feature 목록 정렬 지연(kind·provider·issue_count 12~39 s)

- 근거: 2026-11-25 live e2e에서 `GET /v1/admin/features?sort=issue_count`가 "Failed to fetch". API `slow_request`는
  `db_statements=1`·`db_ms`≈전체(18~39 s, PSI io 60~75%). n150 읽기 전용 `EXPLAIN (ANALYZE, BUFFERS)`(유휴): `kind` 18.6 s·
  `provider` 13.2 s·`issue_count` 12.7 s, 버퍼 900만 hit — 부하는 증폭일 뿐 원인은 질의 모양이었다(`name`·`updated_at`은 ms).
- 원인: 표시용 LATERAL(대표 원천 다섯 표 + 이슈 jsonb 집계)이 `base` 안에 있어 정렬 키가 인덱스를 못 타면 필터 통과 feature
  전부(43만)마다 두 LATERAL을 돈 뒤 top-N을 골랐다.
- 수정(`admin_feature_repo._admin_features_sql`): 키 단계(`base`: 필터+`sort_key`) → `page`(keyset·LIMIT) → 꾸밈 단계(LATERAL은
  페이지 행에만). 키 단계에는 쓰는 것만: `issue_count` 정렬·`has_issue`면 건수 LATERAL, `provider_dataset_id`면 대표 원천
  LATERAL, `provider` 정렬이면 대표 원천을 `DISTINCT ON` 집합 선택(같은 FROM·순서 조각 — 마지막 키가 PK라 같은 행). 목록 문장
  동안만 `plan_cache_mode=force_custom_plan`·`jit=off`(T-READ-12 방식) — 같은 연결 6번째부터 generic plan이 `provider`를
  10~13 s로 되돌렸고, `kind` 0.6 s 중 0.5 s가 JIT 컴파일이었다.
- 함께 고친 결함: cursor가 응답의 원문 이름을 싣고 keyset은 `lower(name)`과 비교했다(en_US `'gs25' < 'GS25'`) — prod 실측 같은
  이름 4건이 asc 1건, desc는 같은 행 무한 반복. 이제 cursor는 SQL `sort_key` 값.
- 실측(prod 읽기 전용, 같은 연결 8회): `kind` 0.13 s·`issue_count` 0.55 s·`provider` 2.1 s, `issue_count`+`has_issue`+`kinds`
  29.3→2.7 s. 옛/새 결과 prod 15 조합 3쪽까지 값 동일, 적대 리뷰의 차등 시험 4,320 조합 일치. 잔여(후속 후보): `provider` 정렬은
  hash 노드 ~127 MB를 쓴다 — 대표 원천을 쓰기 경로에서 유지하면 인덱스 keyset이 된다. 드문 `provider_dataset_id` + 이름 정렬 ~3 s,
  `has_issue`의 EXISTS화·`issue_count`의 GROUP BY join화도 후보(종전보다 느린 조합은 없음).
- 시험: `tests/integration/test_admin_feature_list_sort.py`(정렬×방향 page 1·2·3 합=전체, 정렬 순서, 대표 원천 일치, 꾸밈
  LATERAL이 페이지 행만), unit SQL 모양·cursor·plan mode. `test_t212d`의 이름 정렬 gate는 최상위가 아니라 `page`의
  `Limit` 아래에 `Sort`가 없는지 본다. `test_candidate_arms_use_admin_trigram_indexes`는 앞 시험의 rollback
  행으로 autoanalyze가 돈 뒤 다른 B-tree 훑기를 골라 깨졌다 — plain index scan도 끄고 본다. journal 2026-10-14~24 70절을
  `archive/journal-2026-10k.md`로 분리(바이트 단위 재구성 검산, 링크만 재기준화). OpenAPI·migration 없음.

## 2026-11-25 — Map 읽기 전용 live 스펙 drift 정비(운영 최종 e2e 후속)

- 근거: 2026-11-25 n150 운영 최종 e2e(읽기 전용 live 스펙, chain16 D1 방식 — root env에서 D1 6개 키만, 쓰기 스펙 제외,
  workers=1). 코드 회귀는 없고 실패는 전부 테스트 drift였다.
- `features-detail` 31건 404: `_fixtures.ts` `FEATURE_IDS`가 재생성 전 스냅샷. 새 `e2e/live/_live-feature-sample.ts`가 실행
  시점에 `GET /v1/admin/features`(kind별 active·published·valid, 이름순 25건, round-robin)로 표본을 뽑고, 스펙은 slot
  번호(`sample #07`)로 돈다(실제 id는 annotation). 재생성과 무관하다. 상세 상단 바의 옛 `Admin` 링크 → `Feature 목록`
  (상단 바 동작 영역으로 scope — 사이드바에도 같은 이름이 있다).
- 화면 이름 drift(`uploads-backups-poi` 34건·`reviews` 29건): 새 `e2e/live/_admin-nav.ts`가 h1·사이드바 링크를 nav
  정본(`src/lib/admin-nav.ts`)에서 읽는다(`Offline uploads`→`오프라인 업로드`, `POI cache targets`→`POI 캐시 대상`,
  nav `Issues`→`이슈`). issues 필터는 `이슈 검색`·`이슈 심각도 필터`. 리뷰 큐 pager는 keyset CursorPager(첫 페이지·
  다음 페이지만, `마지막 페이지` 없음)라 pager nav 두 벌·버튼 접미 일치로 보고, `다음` 활성은 첫 목록 응답의
  `next_cursor`와 같은지로 본다(데이터 무관). 보강 상세는 `detail` 버튼이 아니라 행 클릭으로 열린다. offline-uploads
  필터는 `provider dataset ID filter`(정수) 한 칸 — 입력이 목록 GET `provider_dataset_id`로 나가는지 본다.
- `features-input-roundtrip`: 정렬 `status` 옵션이 사라져 60초 타임아웃 — 정렬 컬럼을 select의 option에서 런타임에 읽는다.
- `ops-consistency-drilldown-roundtrip`: `provider=`는 #966 이후 router가 받지 않아 조용히 무시됐다 —
  `provider_dataset_id` 드릴다운으로 바꾸고 `provider_dataset_id=0`이 422인지도 본다.
- `features-map`: maplibre-gl 6.17.0 npm tarball은 `dist/maplibre-gl-shared.mjs`를 원래 0바이트로 싣고 worker는 단일
  번들이다(tarball 실측). worker는 비어 있지 않아야 하고, shared는 worker가 참조할 때만 비어 있지 않아야 한다. 클러스터
  클릭은 겹친 클러스터가 포인터를 가로채 타임아웃 — 중심점이 가려지지 않은 클러스터를 고르고, 모두 가려지면 Enter로 활성화.
- 적대 리뷰 2인 반영: 화면 h1은 레이아웃이 pathname으로 그려 오류 경계에서도 남으므로 `expectAdminPageLoaded`가 페이지
  자신의 `admin-shell-content`까지 본다. 정렬 옵션 집합은 OpenAPI `AdminFeatureSort` 전체와 같아야 한다. feature 표본은
  kind별 순차 조회·빈 kind 자리는 다른 kind로 채운다. `isVisible` 분기 race는 `.or()` 대기로, 없는 dataset id는 빈 결과.
- 시험: live 스펙만 바뀌었다(앱 코드·OpenAPI·migration 없음). n150 `~/gate-slot.sh` 읽기 전용 재실행(PR 댓글): 최종
  커밋에서 바뀐 6개 스펙 전부 통과(5·13·114·118·171·259), 첫 커밋 run에서 나머지 7개 스펙도 통과. 첫 run의
  `sort=issue_count` "Failed to fetch"는 n150 PSI io 60~75% 중 admin 목록 정렬 18~39초였던 부하성 지연이다(부하 낮은
  run 2는 통과) — 목록 캡처가 이제 같은 요청의 실패를 메시지에 싣는다.

## 2026-11-25 — writer-drain sensor GraphQL을 Dagster 1.13 스키마에 맞춤

- 근거: n150 webserver(Dagster 1.13.24) introspection(읽기 전용) — `stopSensor(id, jobOriginId, jobSelectorId)` →
  `StopSensorMutationResultOrError`(성공 `StopSensorMutationResult.instigationState`), `startSensor` → `SensorOrError`
  (성공 `Sensor.sensorState`). `SensorState` 타입·`sensorOriginId`/`sensorSelectorId` 인자는 없다. 그래서
  `writer_drain_service.py`의 stop/start sensor 문서는 webserver의 검증 단계에서 거부돼(1.13 webserver는 HTTP 400 →
  `post_graphql`의 `raise_for_status` → `DAGSTER_UNAVAILABLE`로 보인다) drain이 sensor를 멈추지도 되살리지도 못했다
  (2026-11-24 freeze 작업 때 기록만 해 둔 것). schedule·run 문서는 맞았다(`stopRunningSchedule(id, scheduleOriginId,
  scheduleSelectorId)`·`ScheduleStateResult`; InstigationState.id는 `<origin>::<selector>` CompoundID이고 1.13 구현은 `id`를
  우선 쓴다 — n150 Map location 61개 instigator 전부 이 모양).
- 고침: sensor 두 문서와 성공 판정(타입·상태 key)을 (kind, start)별 표 하나로. 문서 모양은 #1541 `dagster-freeze.py`가
  n150에서 성공한 것과 같다.
- 시험: `test_writer_drain_graphql_schema.py` — 모듈 소스의 GraphQL operation 문자열 전부(AST로 수집, 인라인 포함)가
  목록 8개와 같고 설치된 `dagster-graphql` 스키마로 `graphql.validate` 통과, 설치 버전 = `constraints-dagster.txt` 핀
  (n150과 같은 1.13.24), 성공 `__typename`이 결과 union 멤버·상태 key가 `InstigationState`, 문서 selection이 판정 표와
  같은지(alias 없음·성공 fragment 안 `<state key> { status }`). `importorskip`을 쓰지 않아 dagster-graphql이 빠지면 실패한다.
  고치기 전 코드에서 sensor 두 문서가 실패함을 확인. `test_writer_drain_command.py`에 네 mutation의 1.13 응답 모양·변수,
  옛 `SensorState`·오류·STOPPED/RUNNING 불일치·null `instigationState` 거부.
- 적대 리뷰 2인(프로토콜 정확성·시험 가드) 조건부 승인. 프로토콜 리뷰가 임시 Dagster instance에서 이 문서들을 실제
  실행해 확인했다(기본 RUNNING sensor stop, 이미 RUNNING start 멱등, 엉터리 originId여도 `id` 우선).
- **남은 결함(이 PR 밖, 소유자 결정 필요)**: restore가 `was_running` 항목을 무조건 `startSensor`/`startSchedule`로 되살린다.
  저장 상태가 없던 코드 기본 RUNNING(`DECLARED_IN_CODE`)은 pause 때 STOPPED 행이 생기고 restore 뒤 저장된 RUNNING 행이 남아,
  나중에 코드 기본값을 STOPPED로 바꿔도 계속 돈다(freeze 도구는 이 경우 `reset*`을 쓴다). 고치려면 조회·스냅샷·digest에
  `defaultStatus`·`canReset`을 넣어야 해 migration과 receipt 계약(`ktm-cache-target-writer-drain/v1`) 변경이 따른다.
  그 밖에 검증 실패(HTTP 400)가 `DAGSTER_UNAVAILABLE`로 분류되는 것도 후속 후보.
- 다음: API 이미지 회전에 싣는다(writer-drain은 one-shot API image command — Manager 코드에는 아직 호출부가 없다). 운영
  mutation은 실행하지 않았다.

## 2026-11-24 — transport export 계약 정렬(#1542 후속): `EXPORT_SOURCE_INCONSISTENT` 상태 job 다음 tick, 주유소 27.5시간

- 근거: transport `docs/map-service-exports-handoff.md`(transport #277 `67eac73`, ADR-013).
- `EXPORT_SOURCE_INCONSISTENT`: producer 권장("다음 tick, 반복되면 경보")을 Valkey 상태 job에 적용한다 — `upstream_signal`이
  이 class를 명시적으로 미준비로 본다(건너뜀 + 나이 판정). 처음엔 예외를 `retryable=False`로 바꿔 feature 적재도 다음
  tick으로 했으나 적대 리뷰(Medium)를 받아 되돌렸다: 주·월 feature 적재에게 다음 tick은 한 주이고, step 재시도의 마지막
  시도(420초)가 `Retry-After` 300초 뒤에 오는 run 안 기회를 둔다(producer는 대개 풀리지 않는다고 본다) —
  `EXPORT_SOURCE_NOT_CURRENT`와 같은 규칙(job 경계가 정한다). 남은 항목 리뷰에서 README 표 위치·모르는 값 규칙 범위·run tag
  문장·이 문구를 고쳤고, `touch_checked` 실패는 run 색을 정하지 않게(best-effort) 했다.
- `EXPORT_QUERY_TIMEOUT`(11번째 code, T4 전용): Map API T4 프록시가 `upstream_unavailable`로 내리는 것을 시험으로 고정.
  Dagster fetcher(T1~T3)는 받지 않는다(오면 모르는 code).
- `Retry-After`는 힌트: 현재 값(SOURCE_NOT_CURRENT 60~3600초·NO_HISTORY 300/3600초)을 예로만 적고 Map은 범위를 가정하지
  않는다(fetcher docstring·ADR-106).
- ADR-106: 주유소 export stale 24시간 → 27.5시간(8시간 tick 두 번 연속 실패까지 200), Map 경고 임계 18시간과의 관계(export가
  200을 내는 18~27.5시간 구간에도 Map은 원천 나이로 빨간 run). 상태 job 실패 metadata 정본 참조를 `upstream_signal`로 정정.
- transport 세션이 남긴 항목: 바뀌지 않은 집합 건너뛰기(`skipped=unchanged`)에서 `touch_checked`로 확인 시각을 세대 meta에
  남긴다(metadata `checked`; 판정 나이는 원천 시각 기준이라 그대로). 모르는 값 규칙 통일 — 원천 응답·서비스 세대에서 읽는
  값은 key를 언제나 싣고 모르면 `""`·`-1`(`transport_problem_code`·`transport_retry_after_seconds`·
  `transport_retry_after_cap_seconds` 포함), 재지 않은 계측(`transport_http_*`·`transport_server_*`·`upstream_requests_min`)만
  key를 뺀다. dagster README에 상태 job metadata 키 표. run tag 두 개(`skipped=unchanged` 포함)는 #1542에 이미 들어갔다.
- 시험: `test_upstream_signal.py`(inconsistent는 retryable과 상관없이 미준비), `test_transport_state_jobs.py`(unchanged
  `touch_checked`, 모르는 값 ""·-1), API
  `test_service_transport_router.py`(T4 `EXPORT_QUERY_TIMEOUT`). OpenAPI·migration 없음.

## 2026-11-24 — 관리자 프런트 ui 0.2.6(VirtualTable 선택 칸 44px) 채택과 dedup 선택 칸 e2e

- #1547(`f5fdeba`): `@kor-travel/ui` 0.2.5→0.2.6·tokens 0.1.6→0.1.7(common #83 `05d7f91`, main docs run 45141922011
  artifact 14803131043; 세 tgz `sha256sum -c` OK, SRI가 catalog #84 `309b881`과 같음)을 vendor하고 guard·`common-ref`를 `309b881`로 올렸다.
  toast 0.1.6은 Map이 쓰지 않아 받지 않았다. lock은 두 tgz의 version·resolved·integrity와 ui peer(tokens 0.1.7)만 바뀌었다.
  다른 PR이 진행 중이라 그 PR은 vendor·package·guard만 바꿨고, 이 절과 아래 e2e는 뒤따라 넣었다.
- 0.2.6에서 Map 화면에 닿는 것: VirtualTable 선택 칸이 md 미만에서 폭 44px·최소 높이 44px(`h-11`)가 되어 체크박스 터치
  영역(0.2.5의 `max-md:after:-inset-[15px]`)과 칸 폭이 일치한다. Map `DataTable`은 공통 `VirtualTable` 재수출이라
  `/admin/features/dedup-reviews` 행 선택 칸이 그대로 바뀐다(데스크톱 24px 불변). Dialog 제목 `pr-7`은 닫기 버튼을 그릴
  때만인데 Map `DialogContent` wrapper는 `showCloseButton=false`라 변화 없음, AccordionContent `overflow-clip`은 Map이
  Accordion을 쓰지 않아 무관.
- 시험: `dedup-reviews-actions.spec.ts`에 `row select cell touch target @390px/@1440px`를 더했다. 390px은 칸 폭 44px·높이
  44px 이상, 체크박스 중심에서 상하좌우 21px 지점의 `elementFromPoint`가 모두 체크박스, 칸 오른쪽 밖 1px(옆 칸)은 아님, 왼쪽
  21px 지점을 실제로 누르면 행 상세 대화상자가 아니라 "1개 선택됨". 1440px은 칸 폭 24px. #1547 때 n150 사본에서만 돌린
  일회성 probe를 바탕으로, 옆 칸 누수 판정과 실제 클릭을 더해 정식 시험으로 만들었다. n150 `~/gate-slot.sh` mocked 실행 결과는 PR 댓글.
- OpenAPI·마이그레이션 변경 없음. 배포하지 않았다(부모 통합 회전).

## 2026-11-24 — 상태 적재 job: 상류 미준비는 건너뜀·나이로 판정, weather export 읽기 줄 세우기 (감사 §4 #9)

- 근거: 감사 보고서 §1.3 P1·P2·§3 + n150 Dagster(읽기 전용) 재측정. Map 실패 run 389건 중 상한 초과 124건(`weather_state_current`
  97 — 79건이 W5 :41과 겹친 :40 회차). 재시도 원인 `TransportExportNotCurrent` 220·`_WeatherUnavailable` 119·
  `DagsterExecutionInterruptedError` 100(전부 weather 상태 job — retry policy가 있으면 run 상한 취소도 재시도로 넘어간다)·
  ReadTimeout 39·ConnectError 22. 부모 단독 측정: current 전량 23페이지 p50 20.5초/페이지·합 460초 + 경합 503 7회 = 706초,
  Map grouping 0.4초. weather 조사: 페이지마다 전체 scope 상태·승인 선택 재검증(SQL 82문장), 23페이지는 weather
  `MAX_PAGE_SCOPES=128`, "경합" 503은 statement_timeout 5초 초과, :41 W5 동시 읽기가 current 페이지 간격을 2~3배로.
- 새 모듈 `kortravelmap.dagster.upstream_signal`(ADR-114 "2026-11-24 개정"): 상류 미준비(provider 예외 `retryable=True`·무응답
  전송 오류·HTTP 429/5xx)는 `skipped=upstream_not_ready`(세대 유지, step 재시도 없음), weather 200+stale은 교체, 교체 거부·
  transport 0건은 `skipped=refused`. 모든 결과에 `upstream_state`·서비스 세대·`served_age_seconds`·`stale_alert`를 싣고 run tag
  둘을 언제나 쓴다. **run 결과는 서비스 세대 나이가 데이터셋 `max_age`(REST stale 기준)를 넘었는지로 정한다** — 넘으면 재시도 없는
  실패. 상태 op에서 `RetryPolicy`를 뺐다(Valkey 연결 실패만 op가 `RetryRequested`).
- weather: Valkey 공용 자리 `weather.export_read`(동시성 1, `ValkeyStateStore.shared_lease`)로 원천 읽기를 줄 세우고, 발화를
  벌렸다(W5 :41→:05, 단기 :30→:50, 중기 :40→:50). 503 페이지 재시도는 같은 cursor로 7회·대기 합 180초(±20%), 다음
  페이지를 상한 안에 못 끝내면 스스로 멈춘다(`weather_export_too_slow`). `weather_state_current` 상한 480→600초는 weather 수정
  전 임시책(뒤에 되돌림). page size·ETag는 손대지 않았다(weather 쪽 수정 뒤 별도).
- P2: tag 없던 Map job 7개에 `dagster/max_runtime`(cache_target_snapshot_gc 3600, managed_file_scan 3600,
  manual_provider_dedup_detection 3600, consistency_dedup_refresh 10800, full_load_batch_consistency_gate 10800,
  mois_localdata_source_sync 21600, offline_upload_load 21600 — 앞 둘은 표본 부족으로 전역과 같게 명시). 지수 backoff RetryPolicy
  둘(feature 적재·maintenance)에 `Jitter.PLUS_MINUS`(±delay). "lock busy가 SUCCESS로 끝나고 15초 뒤 새 run"은 큐 requeue에
  not-before가 필요해 큐 재시도 작업과 겹치므로 이 PR에서 뺐다.
- 적대 리뷰 2인(Dagster 의미·운영 안전) 반영: 미준비도 나이 기준으로 빨갛게(설정 오류가 영영 초록이 되지 않게), httpx 분류 축소
  (scheme 없는 주소는 실패), 계약 위반이 재시도 가능한 원인보다 우선, tag 항상 기록, 기준 = 읽기 `max_age`, 고정 간격 단발 재시도엔
  jitter 제외, GC 상한 3600.
- transport #265(`30aed17`, ADR-013 2026-11-24 개정) 반영: 전국 활성 돌발 0건은 transport가 성공으로 게시하지 않고 export가
  503 — Map은 상류 미준비로 건너뛴다. `transport.highway_incidents` guard의 "기준 미만이면 0건 허용"을 없애고 절대 하한 1건을
  방어선으로 남겼다(옛 transport·계약 위반의 200 + 0건은 거부 → 나이 규칙).
- **소유자 결정(2026-11-24) "나이 기준 혼합"과 #1549 합침**: run 결과 기준을 읽기 `max_age`에서 job spec 경고 임계
  (transport settings — 주유소 18시간·휴게소 유가 9시간·돌발 20분·휴게소·공항 2일, 원천 수집 시각 기준; weather spec 2시간~2일,
  Map 적재 시각 기준 — weather `source_collected_at`이 지역 관측망 등 가장 늦은 원천에 끌려가서다. 표는 ADR-114 개정 절)로
  바꿨다. transport 세션 PR #1549(transport export 503 code 분류·HTTP 층 재시도·바뀌지 않은 주유소 집합 건너뛰기·요청 계측)를 이
  PR로 가져와 같은 자리(`transport_state.py` fetch 실패 처리)를 하나의 의미로 맞췄다 — `TransportSourceNotCurrent` 4종·
  `TransportExportBusy`(대기 상한 초과 포함)·`EXPORT_SOURCE_INCONSISTENT`·code 없는 503은 상태 job에서 상류 미준비(건너뜀)로,
  `EXPORT_DISABLED`·`EXPORT_TOO_LARGE`는 재시도 없는 실패로. 그 PR의 `outcome=skipped_upstream_not_current` 실패 경로는 걷었다.
  feature 적재 asset 쪽 분류는 #1549 그대로다.
- 시험: `test_upstream_signal.py`(새), `test_transport_state_jobs.py`·`test_weather_state_jobs.py`·`test_weather_forecast_delta_jobs.py`·
  `test_definitions.py`(모든 job run 상한, 비-feature schedule 다음 tick 전 회수), integration `test_valkey_{transport,weather}_state.py`
  (거부·나이, 공용 자리 동시성·갱신·대기). OpenAPI·migration 없음. 관리자 화면 변화 없음(e2e 대상 아님).

## 2026-11-24 — 공용 run 큐 우선순위 `dagster/priority`(수집 실패 감사 §2.6 #9·§4 #13)

- 배경: 감사 §2.6 #9 — 공용 Dagster 큐에 `dagster/priority`가 없어 10분 고속도로 돌발·30분 weather 현재 상태가
  매월 적재·GC와 같은 FIFO 줄에 섰다. 소유자 결정(2026-11-24)으로 두 plane 공통 규칙이 생겼다(정본: Manager
  `docs/dagster-tenant-fairness.md`): 10 = 1시간 미만 정기 수집·상태 적재, 5 = 1시간 이상·하루 미만 정기 수집,
  0 = 하루 이상·정리·유지보수·검증·수동. 참고 구현은 transport `JOB_PRIORITIES`.
- 구현: `kortravelmap.dagster.run_priority.JOB_RUN_PRIORITIES` 한 표(job 51개 전부 명시)와 `run_priority_tags()`.
  각 모듈의 job 정의 tag(또는 job 공통 tag 상수)에 펼쳐 넣었다 — Dagster가 schedule·sensor `RunRequest`·GraphQL
  `launchRun` tag를 job 정의 tag 위에 덮어 run tag를 만들므로 모든 실행 경로에 실린다. 표에 없는 job은 code
  location 로드에서 `KeyError`. 탐침(`map_run_heartbeat`)은 상대 import 금지(탐침 lint) 때문에 값을 직접 적는다.
  schedule tag로도 쓰이는 공통 상수(maintenance·file scan·dedup·MOIS 원천)에는 넣지 않고 job 정의에서만 펼친다 —
  공용 규칙이 "RunRequest가 같은 key를 덮어쓰지 않게"다.
- 분류(코드 cron 기준): 10 — `transport_state_highway_incidents`(10분)·`weather_state_current`(:25·:40). 5 —
  transport 유가 둘(매시), weather 초단기·일 요약(매시)·단기·외부(3시간)·중기(하루 4회), 산사태 notice(하루 6회).
  0 — 매일 이상 feature 적재 28개·MOIS 원천 동기화, 매일 상태 적재(휴게소·공항·weather 위치), 매시 GC·6시간 file scan(정리),
  큐 worker·offline upload·batch gate·dedup·completion·탐침. 큐 worker(PinVi cache target·관리자 갱신)는 규칙 표에
  없는 대화형 요청이라 0으로 두고 소유자 결정을 기다린다.
- 시험 `packages/kor-travel-map-dagster/tests/test_run_priority.py`: 정의된 job 집합 = 표, 모든 job 정의 tag =
  표 값 ∈ {0,5,10}, 수집 job의 표 값 = 코드 cron 평균 간격에서 따로 유도한 규칙 값, 비수집 job = 0, 모든 schedule
  tick(coalescing 포함)·큐·MOIS 이어 달리기 요청을 daemon의 run tag 합성(`{**job.run_tags, **request.tags}`,
  Dagster 1.13.24 소스 확인)에 넣은 값 확인, 모든 schedule·sensor 요청(큐·MOIS 이어 달리기 실제 판정 함수·completion)에
  key가 없는지, key를 손으로 적는 모듈이 표·탐침 둘뿐인지(정적). 표·job tag·요청 tag·cron을 일부러 틀린 변이 9종이 모두 빨강(리뷰어 재실행).
- 적대 리뷰 2인(분류·실행 경로 / 시험·tag 상호작용·문서): rebase 충돌 표식이 문서 3곳에 남은 것, geo 릴리스 sensor의
  `RunRequest` 덮어쓰기가 Manager 정본 §3("RunRequest가 같은 key를 덮어쓰지 않게")과 어긋남(덮어쓰기 제거 — 산사태
  재지오코딩 run 1건은 5), schedule tag 상수에 key가 실림, MOIS 원천 동기화가 수집 분류 대조에서 빠짐(cron 상수로 뽑아
  넣음), MOIS·completion 요청 시험이 실제 생성 경로를 안 거침, 수동 실행 의미 문서화, CHANGELOG 효과 과장을 고쳤다.
  completion sweep(산사태 root도 완결)과 탐침을 0으로 둔 판단은 표에 주석으로 남겼다.

## 2026-11-24 — Map Dagster freeze 도구 리뷰 후속 2차(#1552 리뷰)

- 근거 확인: 최신 `origin/main`(1dde1da37)과 열린 #1542·#1548·#1549·#1550·#1551은 `scripts/n150/dagster-freeze.py`를
  건드리지 않는다. 지적 8건 모두 코드로 사실을 확인했다(1·8은 같은 결함).
- rollback 안내(P3 둘): `cmd_freeze`가 webserver 조회를 스냅샷 파일 검사보다 먼저 해, 이미 있는 남의 파일(창 스냅샷)로
  부른 호출이 webserver HTTP 500에 2로 끝나며 그 파일의 unfreeze를 권했다(정상이면 3). 파일 검사(있음·`--resume` 없음
  거부, `--resume`인데 없음 거부, 나이 검사)를 webserver 앞으로 옮기고, `main`도 "호출 전에 없던 파일이거나
  `--resume`"일 때만 `rollback:`을 찍는다. 수정 전 스크립트에 새 시험을 돌려 2(`gave up … HTTP 500`)로 재현했다.
- 상태 run과 회전(P3 둘): `DefaultRunLauncher`의 run worker는 code-server의 자식이라 회전이 돌던 상태 run을 끊고, 끊긴
  run의 Valkey 적재 잠금(`set(nx, ex=ttl)`)은 TTL(상한 + 660초)까지 남는다. #1541 판은 상태 run도 비운 뒤 회전했으니
  회귀다. `freeze --include-state`(상태 schedule도 멈추고 그 run도 기다린다 = #1541 판 동작)를 더해 호스트 회전과 공용
  PG 재생성에 쓰게 했다. 창 안 회전도 회전 전용 파일 + `--include-state`면 상태 schedule만 멈추고 되살려 창과 겹치지
  않는다(시험). 기본 freeze의 마지막 `after:` 줄에 `state_runs=N(기다리지 않음)`을 따로 찍는다.
- 회전 끝 unfreeze(P2): 회전 직후 webserver는 location을 다시 싣기 전까지 `repositoryOrError`에
  `RepositoryNotFoundError`(HTTP 200)를 낸다(dagster_graphql `fetch_repository`, `has_code_location` 거짓). 전송 층은 5xx만
  다시 시도해 unfreeze가 곧바로 2로 끝나고 Map이 얼어 있는 채 남았다. `LocationNotLoaded`로 갈라 unfreeze가
  `--location-wait`(기본 300초)까지 기다리고, 1·2로 끝나 읽히는 스냅샷이 남으면 `retry:` 줄을 찍는다. README에 unfreeze
  종료 코드 규칙(2 다시 돌림·1 확인 뒤 `--accept-missing`·3 나이, 0이 아니면 알린다)을 더했다.
- 문구(P3 둘): "상태 job은 Map PG를 읽지도 쓰지도 않는다"는 틀렸다 — run 프로세스(gRPC 서버가 `spawn`으로 띄운다)가
  정의를 import할 때 `cron_for_schedule`이 `ops.dagster_schedule_overrides`를 읽고, compose가 그것을 필수로 둔다.
  "쓰지 않는다 + import 읽기 하나"로 도구·README·runbook·시험 docstring을 고쳤다. 패키지 시험은 schedule tag와 상태
  모듈 소스(`pg_dsn`·`AsyncKorTravelMapClient` 없음)까지 보고, docstring은 무엇을 보고 무엇을 못 보는지 적는다.
- 가짜 webserver(P3): tick 조회가 질의에 있는 필드만 싣는다. 질의에서 `skipReason`을 지운 돌연변이가 이제
  `test_a_skipped_tick_with_a_reason…`에서 죽는다(전에는 살아남았다).
- 시험: `tests/unit/test_n150_dagster_freeze.py` 55건(+9), `test_freeze_skips_state_jobs.py` 3건 — WSL venv(dagster
  1.13.24). n150 접속·실제 freeze는 하지 않았다.

## 2026-11-24 — Map Dagster freeze 도구 리뷰 후속(#1541)

- 따라잡기 판정(P2): Dagster 1.13 run-status sensor 감싸개(`run_status_sensor_definition.py`)는 사건 하나에 사용자
  함수가 값을 돌려주면 그것을 내고 tick을 끝낸다. `feature_update_request_failure_sensor`는 실패 사건마다
  `SkipReason(message)`를 돌려주므로 그 tick은 SKIPPED(사유 있음)이고 사건 하나를 처리했다. 처리할 사건이 없던 tick은
  감싸개가 아무것도 내지 않아 daemon이 사유 없이 SKIPPED로 남긴다(`_daemon/sensor.py`). 도구는 tick의 `skipReason`을
  함께 읽고 사유 없는 SKIPPED만 센다. feature_operation_* sensor는 `SkipReason`을 내지 않는다(reaction → SUCCESS).
  가짜 webserver 시험으로 먼저 재현했다(사유 있는 SKIPPED 두 번에 FREEZE_OK).
- Valkey 상태 schedule(P2·P3): `weather_state`·`transport_state` 모듈의 job은 `kor_travel_map_client`를 요구하지 않고
  operation tag가 없어(run-status sensor가 panel-only로 지나간다) Map PG에 쓰지 않는다(HTTP export·Valkey만, 정의
  import의 schedule override 읽기는 있다 — 2차 정정).
  freeze가 이 12개를 멈추면 창 동안, 그리고 Dagster가 놓친 tick을 따라잡지 않아 하루 한 번 도는 3개(locations·
  rest_areas·airports)는 unfreeze 뒤 최대 약 24시간 낡았다. 보충 실행(unfreeze가 launchRun) 대신 대상에서 뺐다 — 창 안
  낡음도 없애고 mutation을 늘리지 않는다. 접두어(`STATE_JOB_PREFIXES`)로 schedule을 launcher·이어 하기 거부·FREEZE_OK
  판정에서 빼고, run 대기에서 그 job run을 세지 않는다. 스냅샷은 전부 적어 이전 판 스냅샷도 그대로 되살린다.
  `packages/kor-travel-map-dagster/tests/test_freeze_skips_state_jobs.py`가 접두어 = 상태 job·schedule, 그 job의 PG 경로
  없음을 정의로 대조한다(루트 시험은 경고를 오류로 바꿔 Definitions 로드의 BetaWarning을 억제해야 해서 패키지 시험에 둠).
  열린 #1542(상태 job 상류 신호)도 PG 경로를 더하지 않는다(diff 확인).
- 창 안 회전 안내(P2): 안내대로 회전 전용 파일로 새 도구를 부르면 FREEZE_OK 상태에서 freeze가 "이미 얼어 있다"(3),
  unfreeze가 스냅샷 없음(2)으로 늘 실패했다. 회전 스크립트는 저장소에 없고(호스트 전용), 창 안에서는 창 freeze가 이미
  덮으므로 중첩 freeze가 필요 없다. 그 거부는 얼어 있는 상태를 스냅샷하는 사고를 막는 의도된 안전 장치라 도구가 아니라
  안내를 고쳤다 — "회전의 freeze·unfreeze 단계를 뺀다". 거부 메시지도 그렇게 알린다.
- P3: 자동 회전 스크립트의 종료 코드 규칙(0 회전·3 아무것도 안 바뀜·1/2 스냅샷 있으면 unfreeze로 접기)을 README에
  적고, freeze가 1·2로 끝나면 `rollback:` 두 줄을 찍는다. `--resume`은 스냅샷 RUNNING인 launcher가 다시 켜진 것을
  거부하지 않으므로(prod에서는 Map schedule 대부분이 스냅샷 RUNNING) runbook의 "거부(3)로 알린다"를 고치고 `note:`로
  이름을 남긴다.
- 시험: `tests/unit/test_n150_dagster_freeze.py` 46건(+8), `test_freeze_skips_state_jobs.py` 2건 — 로컬 WSL venv(dagster
  1.13.24). n150 접속·실제 freeze는 하지 않았다.

## 2026-11-24 — 큐 요청 재발행 후속: 상한·종결 후처리·실패 run 표시(#1544 리뷰, PR #1551)

- 배경: #1544(큐 요청 일시 실패 재발행, alembic 456)를 머지 뒤 두 관점으로 리뷰했다. 지적마다 최신 main(#1546 event
  clock slot 포함)에서 코드로 다시 확인했다.
- 실패 run이 SUCCESS로 보이던 것: executor가 결정적 실패를 `failed`로 닫은 뒤 scope/request lock 정리 중 연결이
  끊기면 op는 일시 DB 실패를 받고 재발행을 시도한다. 상태가 이미 종결돼 재발행은 0행이고, op는 `state_changed`로 성공을
  돌려 Dagster run이 SUCCESS, failure sensor 알림이 없었다. 이제 재발행이 0행이면 request를 다시 읽어 이 generation이
  `failed`면 그 오류로 run을 실패시킨다(metadata에 `failure_class`를 싣지 않아 sensor는 닫힌 request를 건드리지 않고
  알림만 보낸다). generation 전진·queued·done이면 종전처럼 성공.
- failure sensor의 재발행 상한: op가 재발행을 기록하지 못하고 죽으면 sensor가 대신 재발행하는데 실패 단계를 몰라 기본
  5회를 썼다(op는 provider 갱신 단계에서 2회). `run_failure_detail`이 op Failure metadata의 `stage`도 꺼내고, sensor가
  op와 같은 `_max_retries_for_stage`로 고른 상한을 `fail_update_request(max_retries=…)`에 넘긴다.
- 종결 후처리: executor 밖 종결(재발행 소진·TerminalizationFailed·RUN_FAILED)의 후처리를 relay `failed` →
  cache target `last_failed_at` → import job event 세 단계로 나눴다. 단계마다 자기 transaction이라 import job event
  쪽 실패(trigger 거부 등)가 relay를 되감지 않는다. `last_failed_at`은 executor 종결과 같이 활성 target(삭제·갱신 끔·
  refresh 끔 제외)에만 찍는다 — 계획이 없으므로 scope key로 고른다(`mark_poi_cache_target_keys_refresh_failed`).
  `poi_cache_targets` 갱신은 alembic 458 전에는 `dataset_projection` live topic 행을 기다릴 수 있어 상태 전이 transaction에
  넣지 않았다.
- 시간 상한: #1546 뒤 event clock은 `SKIP LOCKED` slot이라 리뷰가 짚은 "event clock 30초 × 2" 대기는 더 없다. 다만
  relay stream lock helper가 그 transaction의 `lock_timeout`을 0(무제한)으로 되돌려 relay 뒤 문장의 대기는 묶여 있지
  않았고, 이번에 더한 target 갱신은 live topic 행을 기다릴 수 있다. 최종 형태는 아래 2차 리뷰 항목이다 — 저장소 공용
  `transaction_deadline`·`apply_transaction_limits`(ADR-112)로 묶는다.
- 2차 리뷰(같은 PR, 이 세션의 두 관점 리뷰). 지적 9건 중 아래를 고쳤다.
  - failure sensor 마감: 첫 판은 후처리에만 별도 상수(문장 5초·전체 20초)를 걸었고, 상태 전이는 Dagster 엔진 기본값
    (`lock_timeout` 30초, 재발행 SQL은 `FOR UPDATE OF request, job`으로 행 둘)으로 돌았다. ADR-112는 run-status sensor
    반영을 20초 예산·transaction마다 `lock_timeout` min(5초, 남은 − 4초)로 정했다. 이제 sensor가
    `transaction_deadline(+20초)`과 `asyncio.timeout(+23초)`으로 `fail_update_request` 전체를 감싸고, client는 상태 전이
    transaction마다 `apply_transaction_limits`를 부른다(마감이 없는 op 경로는 그대로).
  - 후처리 상한: 전체 마감은 `transaction_deadline`(호출자 마감이 더 이르면 그쪽), 시도마다 8초 마감에서 ADR-112 규칙
    (문장 5초·lock 4초)을 건다. 문장마다 `statement_timeout`이 새로 걸려 relay처럼 문장이 여럿인 시도는 마감을 넘길 수
    있었다 — 시도를 그 마감에서 `asyncio.timeout`으로 끊는다.
  - 누적 상한: `retry_count`는 launch 실패 재발행도 센다. provider 단계 상한(2회)을 단계별로 따로 셀지 정했다 — 누적에
    건다(따로 세면 열·migration이 필요하고, 이미 재발행을 거듭한 요청을 provider 단계에서 더 미루지 않는 편이 상류
    쿼터에 안전하다). 대신 종결 메시지가 상한만 적어 실제 누적과 어긋났다(`재발행 2회 소진`인데 누적 4회) —
    `재발행 상한 N회 소진(누적 M회): …`로 바꿨다. mocked e2e(`ops-pipeline.spec.ts`)의 provider 단계 + `max_retries: 5`
    조합도 나올 수 없는 값이라 2회로 맞췄다.
  - relay 시험이 빈 성공이었다: 시험 요청에 relay member가 없어 relay 단계가 아무것도 쓰지 않았다. member를 캡처한
    요청(stream·source head·`capture_cache_target_refresh_members_by_keys`)으로 outbox `failed` 행을 단언한다.
  - 456 회전 안내: 점검(`running` 수) 뒤 sensor가 새 요청을 claim하는 틈, 고아 `running` 행, 실패 시 API 미기동이
    빠져 있었다 — freeze → `pg_locks` 확인 → 회전(실패 시 재기동·원복) → unfreeze 순서로 다시 적었다.
  - 주석 정정: 상한 소진·TerminalizationFailed 종결의 COMMIT 응답만 잃은 경우 op가 맞추는 것은 run 상태뿐이고 relay
    `failed`·`last_failed_at`·종결 event는 쓰이지 않는다. 다시 내는 것은 relay 종결 여부를 보는 reconciler 몫이다(남은
    위험). executor 자신이 종결한 경우와 구분하지 않고 다시 내면 `error_code`가 다른 `failed` relay가 하나 더 생긴다.
  - 사실이 아니어서 고치지 않은 것: "failure sensor 평가 한 번이 실패 run 최대 5건을 처리해 5 × 50초"는 이 sensor에
    해당하지 않는다. Dagster run-status sensor는 sensor 함수가 `None`이 아닌 값을 돌려주면 그 run에서 tick을 끝내고
    (`run_status_sensor_definition.py`의 `if sensor_return is not None: … return`), 이 sensor는 언제나 `SkipReason`을
    돌려준다. 평가 한 번은 run 하나다 — 그 불변식을 시험으로 고정했다. 다만 "60초 안" 문구는 위 마감으로 바꿨다.
- 시험: dagster 단위(`failed` generation이면 run 실패·다른 generation이면 성공, sensor 상한 2회·launch 실패 5회,
  stage 추출, sensor가 20초 이하 마감을 건 채 반영, 걸린 반영을 끊고 알림은 보냄, 평가 한 번에 run 하나 —
  `SkipReason` 대신 `None`을 돌려주는 변이에서 빨강 확인). 통합(PostGIS) — claim 뒤 transient_db 2회 재발행 뒤 "재발행
  상한 2회 소진(누적 2회)", launch 실패 3회 뒤 provider 단계 첫 실패에서 "재발행 상한 2회 소진(누적 3회)", 세 종결
  경로의 `last_failed_at`(활성만), member를 캡처한 요청에서 import job event가 실패해도 outbox `failed` 행이 남음(relay
  단계를 빼는 변이에서 빨강), source head를 쥔 동안 relay 시도가 서버 쪽(`statement_timeout`)·client 쪽
  (`asyncio.timeout`) 마감에서 끊기고 다음 단계는 같은 session으로 이어짐, 마감을 건 상태 전이가 request 행 lock을
  2초에 55P03으로 포기함, target 행을 쥔 동안 후처리가 상한 안에서 끝남(상한·마감을 빼는 변이에서 각각 빨강 확인).
  기존 `test_client_orchestration`·`test_feature_update_repo`·`test_feature_update_executor` 70건 통과.
- 반영하지 않은 것: migration 456 lock 실패는 코드 결함이 아니라 회전 절차라 `resume.md` 다음 단계에 순서를 적었다.
  COMMIT 응답 유실 뒤 후처리를 다시 내는 reconciler는 만들지 않았다(위).

## 2026-11-24 — live topic revision을 commit 직전에 올림·10-22 큐 상황 전체 재현(alembic 458)

- 재현(`tests/integration/test_queue_concurrency_1022.py`, 모듈 전용 DB): 긴 큐 적재(KNPS 탐방로 실제 asset — runner 맨
  앞에서 topic 원본 셋을 쓰고 역지오코딩에서 transaction을 연 채 멈춤) 동안 큐 요청 12건(KNPS point 5·geometry 4,
  국가유산 item·행사, 축제 cache target)을 실제 asset·Dagster LOGIN·`lock_timeout` 3초로 실행기 경로에 태운다.
  456: 12건 모두 `INSERT INTO ops.import_job_events` `LockNotAvailableError`(prod 10-22 서명). 457·458 뒤: 12건 모두
  `done`, 긴 transaction을 기다린 backend 0. 남는 대기는 다른 요청끼리의 `feature-curation-write` fence(설계).
- 첫 판은 "live topic 행은 경합 없음"으로 결론냈다가 적대 리뷰가 뒤집었다: 쓰기 중간 `record_override_geo_stale`
  (`data_integrity_violations` INSERT)과 꼬리의 주소 finding이 `dataset_projection` 행을 commit까지 쥔다. finding 1건 적재를
  꼬리에서 멈추면 cache target resolve 문장이 lock timeout(리뷰 실측). fixture가 finding 0건·geo token 없음이라 놓쳤다.
- 458: 원본 statement trigger는 `ops.ops_live_topic_pending(txid, topic)` 표식만 남기고(`ON CONFLICT DO NOTHING`, 행 수
  무관), `DEFERRABLE INITIALLY DEFERRED` constraint trigger가 commit 직전에 topic 이름 순서로 `revision + 1`을 적용한다.
  ADR-065 receipt는 `SET CONSTRAINTS … IMMEDIATE`로 표식을 먼저 적용하고 읽는다(인과 그대로). slot+SUM은 receipt 인과를
  깨므로 쓰지 않았다 — 후보 비교·남는 것은 `data-model.md` §9.13. 값은 statement당이 아니라 topic을 바꾼 commit당 1.
- 시험: 위 재현 2건(변환 단계 hold·주소 finding 있는 쓰기 끝 hold), `test_ops_live_topic_revisions`의 late commit 3건을
  "기다리지 않고 commit마다 1"로 고침, unit receipt 순서, 구조 계약(`test_alembic_upgrade`). head-schema 재생성.
- 재리뷰 반영: 표식의 첫 deferred 발화가 표식을 한 번 줄 맨 뒤로 다시 넣는다(`ready`) — 쓰기 중간에 생긴 표식이 뒤따르는
  completeness 검사(쓰기 행 수만큼) 내내 topic 행을 쥐던 것(리뷰 실측 3초 검사). 시험 추가: deferred 순서(재넣기 제거 변이에서
  빨강), 실제 `get_dataset_projection_revision` receipt 인과, transaction당 topic +1·표식 누수 0. 표식 표 권한은 SELECT·INSERT·DELETE.
- 남은 것: 큰 첫 적재의 쓰기 단계가 fence 900초 상한을 넘을 수 있다(ADR-113 재검토 조건, 별도).
