# journal 아카이브 — 2026-11 (e)

[현행 기록](../journal.md)에서 docs/tasks-rule.md §8에 따라 완전한 절을 원문 그대로 분리했다. 읽기 전용 이력이다. 상대 링크만 `docs/archive/` 기준으로 다시 맞췄다.

## 2026-11-24 — 큐 요청 일시 실패 재발행·상한과 실패 원인 기록(감사 §4 #15·§1.3 P1, alembic 456)

- 배경(`docs/reports/2026-11-23-collection-failure-audit.md`): ① 큐 요청은 일시 DB 오류에도 한 번에 `failed`로
  닫혔다(10-22 한꺼번에 넣은 13건이 `import_job_events` INSERT lock timeout으로 실패 — 전역 단일 행
  `import_job_event_clock`을 긴 적재 transaction이 commit까지 쥔다). ② worker run이 claim 전에 실패하면(launch 실패 —
  n150 fd 고갈) failure sensor가 generation만 +1해 15초 뒤 곧바로 새 run을 냈고 상한·backoff가 없었다. ③ 실패 원인이
  Map DB에 남지 않았다 — request는 `ProviderDatasetRefreshFailure: provider refresh asset execution failed` 한 줄(원인은
  `__cause__`에만), operation root는 `{"kind":"dagster_run_terminal","status":"FAILURE"}` 한 줄.
- alembic 456: `ops.feature_update_requests.retry_count`(≥0)·`next_dispatch_at`. 큐 peek은 `next_dispatch_at <= now()`인
  것만 집는다. 재발행 SQL은 claim 전 `queued`(+run 없음) 또는 그 run의 `running`을 같은 문장에서 queued·generation+1·
  retry_count+1·`next_dispatch_at = now() + min(30분, 60초 × 2^n) × [0.5, 1.0)`로 돌린다. 상한(`FEATURE_UPDATE_MAX_RETRIES`=5,
  약 31분)을 넘으면 같은 상태 술어에서 `failed`로 닫는다(claim 전 `queued`도 — 종전 `finish_update_request`는 running만
  닫아 launch 실패 request가 영원히 재발행됐다). `advance_update_request_generation_after_pre_start_failure`는 지웠다.
- executor: 실패를 `infra/failure_summary.py`로 요약한다 — SQLSTATE(55P03·40001·40P01·08xxx·57P0x·53300)·
  `connection_invalidated`·asyncpg 연결 예외로 **일시 DB 실패**를 가르고(명시적 `__cause__`·`orig`만 따른다,
  `__context__`는 정리 중의 다른 실패일 수 있어 따르지 않는다), 메시지는 SQL 본문·bind parameter·serviceKey·token·DSN
  비밀번호·Bearer를 걷고 300자로 자른다. 일시 DB 실패면 request를 **종결하지 않고** `FeatureUpdateTransientFailure`(분류·
  실패 단계)를 올린다 — 실패한 phase는 이미 되감겼고, 같은 연결로 terminal 쓰기를 하면 끊긴 연결에선 그것도 실패하고
  lock 경합이면 같은 lock을 다시 기다린다. 결정적 실패는 종전대로 닫되 `error_message`가 가장 안쪽 원인을 덧붙이고
  (`… ← 원인 Type: msg`, 머리는 종전 `Type: msg` 그대로), **모든** 실패가 terminal import job event
  (`FEATURE_UPDATE_EXECUTION_FAILED` 또는 provider의 좁은 code)에 분류·원인 연쇄·실패 단계·Dagster run id를 남긴다.
- Dagster 큐 op: `FeatureUpdateTransientFailure`와 claim 전 일시 DB 실패를 **새 연결로** `reschedule_update_request_after_failure`
  에 넘긴다 — 재발행이면 run SUCCESS + output metadata(`retry_scheduled`·다음 발행 시각), 상한이면 `failed`로 닫고 run
  FAILURE. failure sensor: `RUN_FAILURE` 이벤트의 `first_step_failure_event`에서 실패 step·오류 타입·메시지·가장 안쪽 원인을
  storage를 다시 읽지 않고 꺼내(`dagster/run_failure_detail.py`) 메시지와 payload에 싣는다. claim 전 실패는 backoff 재발행
  (상한), claim 뒤 실패(run이 도중에 죽음)는 재발행하지 않고 `FEATURE_UPDATE_RUN_FAILED`로 닫으며 PinVi relay에도
  `failed`를 낸다(종전에는 relay event가 없었다). 재발행 뒤의 PinVi "running" 재통지는 같은 payload라 replay로 접힌다.
- operation root(`dagster_run_terminal`): FAILURE 상태 sensor 반영 때 `failure_reason`·`failed_step`·`error_type`·`error`·
  `cause`를 더한다(reconcile·completion 경로는 이벤트가 없어 종전 모양). member attempt event(`feature_operation.attempt`)의
  `error`에도 분류·메시지·원인·step·run id를 싣는다(종전 code·type뿐).
- 관리자 화면: 실행 상세 이벤트 목록이 위 code 넷의 payload에서 승인된 필드만(분류·DB 실패 종류·실패 단계·실패 step·
  재발행 n/5·다음 발행·Dagster run) 보여 준다(`components/feature-update-failure-detail.tsx`). API·OpenAPI 변경 없음.
- 남은 구조 문제(이번에 고치지 않음): `import_job_event_clock` 단일 행을 긴 적재 transaction이 쥐는 것 — 재발행은 경합을
  분 단위로 기다려 줄 뿐 원인을 없애지 않는다.
- 시험: unit `tests/unit/test_failure_summary.py`, Dagster `test_run_failure_detail.py`·`test_sensors.py`(재발행·상한·결정적·
  원인 메시지), integration `test_feature_update_transient_retry.py`(backoff·peek 숨김·상한·owner·executor 미종결·terminal
  event·sensor 경로 상한), `test_feature_update_repo.py` 재발행 API로 이관, mocked e2e `ops-pipeline.spec.ts`
  "큐 요청 실패 원인·재발행 일정". head-schema.sql·migration graph·forward-only 목록 갱신.

## 2026-11-24 — 다건 호출 provider 호출 단위 재시도·쿼터 결과 코드 분류(감사 §4 #15·§1.3 P0/P1)

- 배경: `upstream_retry.py`의 설명과 달리 적용처는 KHOA 하나뿐이었다. 국가유산(행사 14달·본체 상세 ~4,000건)·
  산림청 페이지·TourAPI 축제/관광지 페이지·서울 책방·표준데이터 공개 파일·concierge export·MCST slug·MOIS LOCALDATA
  업종은 5xx·timeout 한 번에 asset(또는 op) 전체가 실패했고 step 재시도가 처음부터 다시 돌았다
  (`docs/reports/2026-11-23-collection-failure-audit.md` §1.3 P0).
- 새 판정 `dagster/upstream_transient.py`: HTTP 상태가 있으면 408·425·429·500·502·503·504만 일시 오류(2xx·3xx
  상태는 무시 — visitkorea·krforest가 결과 코드 오류에 200을 싣는다), 없으면 lib 분류(`retryable`,
  `failure_kind` network·server·timeout), 그다음 전송 계층 예외, 분류 속성 없는 lib의 일시 오류 타입 선언
  (datagokr `TransportError`·mois `MoisServerError`·mcst `McstNetworkError`), 마지막으로 명시적 `__cause__`.
  쿼터 소진은 언제나 거절. `Retry-After`(header 초·HTTP-date, `retry_after` 속성)를 읽는다.
- `upstream_retry`: `jitter`(equal jitter, 기본 꺼짐 — 상태 job 시험 결정성 유지), `retry_after`(대기 하한, 120초를
  넘으면 예산을 쓰지 않고 원 예외). 예산은 fetcher(dataset)마다 settings 비례 예산(`provider_upstream_retry_budget_*`,
  hard cap 32)이다 — run 공유 예산을 넓히던 첫 판은 적대 리뷰가 "settings 0으로 끄는 스위치가 먹지 않고 같은 run의
  transport·weather 상한까지 올린다"로 잡아 KHOA가 쓰던 방식으로 되돌렸다.
- 호출 지점 정책 `provider_fetchers.provider_call_with_retry`(ADR-006 — client를 감싸지 않고 public 메서드 하나를
  넘긴다): 시도 2회, 15초 기준 backoff + jitter. 적용: 국가유산 행사 달·목록 페이지·상세, 산림청 페이지(휴양림·
  산사태), TourAPI 축제·관광지 페이지, 서울 책방 페이지(키가 경로라 label에 넣지 않음, `SeoulOpenDataError.
  status_code` 추가), 표준데이터 공개 파일(재시도 단위 = 파일 하나, 행 중복 없음), concierge export 페이지,
  MCST slug(CSV를 다 받은 뒤 내보낸다 — 재시도 때 앞 행 중복 없음), MOIS LOCALDATA 업종(업종마다 한 번 commit,
  실패 시도는 session close가 버리고 upsert는 멱등), KHOA(같은 helper로 수렴). 시도마다 `note_upstream_request`
  (페이지네이터가 첫 시도를 세는 자리는 `count_retries=True`로 재시도만 더 센다). MCST slug 실패의 `retryable`도 같은
  판정을 쓴다. 결정적인 httpx 전송 오류(`UnsupportedProtocol`·`LocalProtocolError`)는 재시도하지 않고, datagokr
  `FILE_METADATA_CHANGED`(받는 중 파일이 바뀜)는 파일 단위로 다시 받는다.
- 쿼터(§1.3 P1): datagokr·krheritage `ApiErrorResponse.code`, mois `MoisError.result_code`가 `22` 또는
  메시지 `LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS`면 일일 쿼터(`quota_exhaustion.RESULT_CODE_QUOTA_ATTRIBUTES`,
  모듈 한정). 핀 SHA 소스로 신호가 이미 예외에 있음을 확인해 provider 수정은 필요 없었다.
- 남김: datagokr fileData(odcloud) `iter_pages`는 provider 안 순회라 호출 단위로 못 끊는다(해당 dataset은 활용신청
  미완으로 꺼져 있다). 단건 호출(knps·산림청 SHP)은 step 재시도로 충분해 두었다.
- 시험: `packages/kor-travel-map-dagster/tests/test_provider_call_retry.py`(분류 표·Retry-After·jitter·예산 공유·
  fetcher 9곳·실물 datagokr/krheritage/mois 예외 계약). OpenAPI·migration 없음.

## 2026-11-23 — R4 전환 계획 제외 옵션: 정밀도 미달 쌍을 계획 파일을 고치지 않고 뺀다

- 배경: R4 준비 계획(읽기 전용, `plan_sha256 3f93a4b7…`)의 표본 판정에서 `barrier_free_places` collapse
  (0.94~0.96 — 한 복합 건물 주소의 다른 시설이 0 m로 접힘)와 `world_restaurants` collapse(0.81~0.92 — 다른
  주소의 체인 지점이 접힘)가 게이트 0.97을 못 넘었다. 계획기·실행기 어느 쪽에도 쌍을 빼는 길이 없었고
  `plan.json`을 손으로 고치는 것은 설계 위반이다.
- `mcst-theme-plan --exclude <dataset>:<action>`(반복). dataset은 dataset_key 또는 slug(`_csv` 생략 가능)로
  받아 dataset_key로 기록한다. 제외된 행은 `keep`으로 다시 쓰지 않고 계획의 `excluded_items`에 원래 action·
  대상·`row_revision` 그대로 남긴다(효과는 `keep`과 같다) — 판정(보고서 `by_dataset`·표본)과 운영 결정
  (`exclusions`)을 섞지 않아 표본 감사가 제외 전후로 같은 숫자를 본다. `exclusions`·`excluded_items`가
  `plan_sha256`에 들어 승인한 sha가 "하지 않을 것"까지 고정한다(아무 행도 빼지 않는 제외도 sha를 바꾼다).
- 실행기: `--exclude`를 다시 받아 계획의 제외와 정확히 같을 때만 돈다(리허설 포함, DB 접근 전 종료 코드 2).
  `load_transition_plan`은 제외 쌍의 행이 `items`에 있거나, 제외에 없는 쌍이 `excluded_items`에 있거나,
  남는 전환이 제외된 Feature를 대상으로 하거나, 같은 Feature가 두 번 있으면 거부한다.
  `execute_transition_batch`도 제외 쌍의 행을 받으면 잠금·쓰기 전에 거부한다(라이브러리 직접 호출 방어).
- sha 정의가 바뀌어 이전 형식 계획 파일은 "옛 형식"으로 거부한다 — 운영 창에서 어차피 새로 뽑는다. 계획은
  여전히 `SET TRANSACTION READ ONLY` 하나이고 제외는 읽은 뒤 메모리에서만 적용한다.
- 시험: unit `tests/unit/test_mcst_theme_plan_exclude.py`(파싱·계획 내용·sha·변조 거부·실행기가 `items`만
  넘김·불일치 거부), integration `test_excluded_pair_is_left_untouched`(실 PostGIS: 제외 행 active·revision
  불변·사건·장부 0, 같은 batch의 attach는 전환). OpenAPI·migration·PinVi 재vendor 없음.

## 2026-11-23 — 관리자 프런트 ui 0.2.5(입력·선택 컨트롤 focus 정본화)와 Map 덧대기 제거

- `@kor-travel/ui` 0.2.4→0.2.5·tokens 0.1.5→0.1.6(common #81 `fe141143`, main CI artifact 14782962353
  ZIP `sha256:065bfbdf…`; sha256·SRI가 catalog #82 `ade7b3eb`와 같음)를 vendor하고 guard·`common-ref`를 `ade7b3eb`로
  올렸다. toast 0.1.5는 Map이 쓰지 않아 받지 않았다. ui·tokens 의존 목록은 그대로이고 ui peer만 tokens 0.1.6이다.
- 공통 0.2.5 Input·NativeSelect·SelectTrigger·Textarea·Checkbox·Switch·Badge 등이 FS-7.8 단일 outline 2px·offset 2px
  (`outline-kt-focus`)를 직접 내고 체크박스 터치 영역이 md 미만 44px가 됐다. Map wrapper(`input`·`native-select`·
  `checkbox`·`textarea`·`form-*`)에는 덧대기가 없었다. 중복이던 두 곳을 지웠다: `badge-variants.ts`의
  `focus-visible:outline-2/offset-2/outline-focus`(공통 Badge가 같은 값), 파이프라인 요청 대화상자 dry-run 원시
  `<input type="checkbox">`의 같은 세 클래스(`@layer base` `:focus-visible`이 같은 값을 그린다).
- 시험: vitest `field-focus.test.tsx`는 Input·NativeSelect·Checkbox·링크 Badge의 focus 클래스가 정확히 세 개이고
  체크박스에 `max-md:after:-inset-[15px]`가 있음을 본다. Playwright `admin-shell.spec.ts`에 `/ops/logs` 입력·선택의
  Tab 포커스 2px outline 하나·ring·테두리 변화 없음 검사를 더했다.
- Map admin OpenAPI 변경 없음, 마이그레이션 없음.

## 2026-11-23 — 파이프라인 필터 e2e 간헐 실패: 화면이 router의 늦은 `searchParams`를 읽었다

- 증상: `ops-pipeline.spec.ts` "필터가 executions 쿼리 파라미터로 전달된다"가 가끔 `running|101|`(sync_scope 없음)로 실패.
  n150 mocked e2e 재현(main `5586635a`, `--repeat-each=20 --retries=0`): workers 2에서 2/20·4/20, workers 4·40회
  (고친 첫 판)에서도 5/40. 실패 화면은 provider 101, scope 칸은 활성인데 비어 있었다 — 입력이 사라졌다.
- 원인: 화면이 필터를 router의 `useSearchParams`에서 읽었다. Next 16은 same-route `history.replaceState/pushState`를
  **transition**으로 router 상태에 옮기므로 ① `searchParams`가 방금 쓴 URL보다 늦고 ② 이어진 쓰기가 따로·늦게 commit되며
  ③ 늦은 commit의 `HistoryUpdater`가 그 시점 canonical URL을 브라우저에 다시 써 `window.location`도 잠깐 되돌린다.
  빠른 입력(상태 → ID → scope)에서 두 경로로 scope를 잃었다. (a) provider blur가 draft를 버리면 낡은 URL의 빈 ID가 렌더돼
  scope 칸이 비활성으로 바뀌어 포커스·입력을 잃었다 — 같은 task에서 입력 → 포커스 이동을 하는 새 시험이 main에서
  **20/20** 실패(blur 직후 provider `""`·scope disabled). (b) URL 기준 사본(ref)이 늦은 commit에 덮여 provider 없는 URL을
  만들면 triple 규칙이 scope를 지웠다. stress trace에서 scope가 실린 요청은 0건이었고, provider가 반영된 뒤 status만 있는
  요청이 다시 나온 run도 있었다(router 상태 자체의 일시 역행).
- 고침: `useOwnedSearchParams`(새 파일) — 화면이 쓴 query를 같은 렌더의 상태로 들고, router commit은 우리 쓰기(중간·순서
  뒤바뀜 포함)면 무시하고 우리가 쓴 적 없는 commit만 외부 이동으로 받는다(popstate는 대기 목록을 비운다). 파이프라인
  화면의 모든 URL 읽기·쓰기가 이것을 쓴다. 중간 시도 둘(location 기준, 쓴 query ref + blur 보존)은 workers 4에서 각각
  3/20·2/40 실패로 부족해 대체했다. 재시도·sleep은 더하지 않았다.
- 검증(n150 `~/gate-slot.sh`, io-guard 통과 뒤): 원 시험 + 새 시험 workers 4·`--repeat-each=40 --retries=0` **80/80**(두 차례),
  ops-pipeline·admin-shell·home-nav 전체 193 passed, static(check-deps·lint·doctor·vitest·type-check·build) PASS. vitest
  `use-owned-search-params.test.ts`가 늦은·뒤바뀐 commit 무시와 외부 commit 수용을 고정한다. **frontend 코드 변경 — 운영
  반영은 다음 회전.** OpenAPI·migration 없음.

## 2026-11-23 — 읽기 성능 원장 정리: T-READ-12 완료·T-READ-06 보류·T-READ-07 스냅샷 정정

- `T-READ-12` 완료: 회전 t1122a(Map `7a44cf94`, api·ui·dagster-code-server 이미지 revision 일치, 배포 코드에
  `force_custom_plan` 확인) 뒤 2026-11-22 02:49Z 조용한 창(공용 Dagster instigator 69개 정지·run 0, 측정 뒤 그대로 복원)에서
  probe `--warmup-per-case 90`·30회로 쟀다(측정 이름 tread1122a). zoom 7 sido 집계 server p50/p95 **185/642 → 158/191 ms**
  (이전 tread1121c). pool 15 연결마다 6번째 실행을 넘긴 뒤에도 p95가 custom plan 범위(147–191 ms)라 연결 나이와 무관하다.
  다른 case는 오차 범위(zoom 14 122/185 → 92/118, 부산 맛집 435/538 → 437/543). acceptance 마지막 항목을 닫고 tasks-done으로 옮겼다.
- `T-READ-06` **기준 미달 보류, 브랜치 보존**: `feat/t-read-06-search-keys`(`8ecb449e`, alembic 455 시절, 미머지)는 순서
  동등(평가 묶음 63개 × 3페이지)을 보였지만 운영 사본 부산 맛집 p50 감소가 −25.7%·−24.9%로 40% 기준 미달이다. main에는
  들어가지 않았으므로 revert할 것이 없고 브랜치는 지우지 않는다. 기준 조정 머지 여부는 소유자 결정 — tasks.md 보류 항목으로 옮겼다.
- `T-READ-07` 정정: 2026-11-19 기록의 "첫 스냅샷 미촬영"은 틀렸다. 첫 스냅샷은 2026-11-18 23:02Z(t1118e)에 읽기 전용으로
  찍었다(`features` heap 397 MB·색인 756 MB, HOT 갱신 0/59,249). 둘째는 2026-12-03 무렵.
- `T-READ-02`는 acceptance 마지막 항목(운영 `slow_request` 줄)이 2026-11-19에 이미 닫혀 있고 tasks-done에 있다 — 바꾼 것 없음.
- journal이 215,784 B로 §8의 200 KB 경계를 넘어 있어 2026-10-24~28의 완전한 절 91개를
  [journal-2026-10j.md](journal-2026-10j.md)로 원문 그대로 옮겼다(상대 링크만 재기준화, 역변환으로 원래 구간과 바이트
  일치 확인). live에는 제목 stub을 남겼다.

## 2026-11-22 — 관리자 nav 라벨 = 페이지 제목(SSR 제목 깜빡임)·페이지 경계 버튼 비활성 사유

- 증상: #1533 뒤 서버 렌더 첫 화면의 상단 바 제목은 nav 정본 라벨이고, hydration 뒤에는 페이지가 `AdminPageTitle`로 등록한
  제목이다. 네 화면이 달라 첫 화면에서 제목이 한 번 바뀌었다(`/` 홈→운영 홈, 수동/provider 판정→수동/provider 중복 판정,
  큐레이션 후보→큐레이션 후보 검토, 캐시 전파→캐시 전파 스트림).
- 고침: nav 라벨을 더 설명적인 페이지 제목에 맞췄다(390px drawer·rail에 한 줄로 들어간다). 단위 시험
  `admin-nav-titles.test.ts`가 nav 21개 항목마다 `page.tsx` metadata 제목과 그 화면 `<AdminShell>`의 정적 `title`이 nav 라벨과
  같은지 소스에서 확인한다(찾지 못하면 실패).
- 페이지 경계 버튼(첫 페이지·이전·다음·마지막 페이지)은 native `disabled`라 왜 안 눌리는지 말하지 못했다. 공용 `PagerButton`을
  `focusableWhenDisabled` + 사유("첫 페이지입니다"/"마지막 페이지입니다", 전체 페이지 수 미상)로 바꿔 모든 `OffsetPager`·
  `CursorPager`에 적용했다. 경계에 닿아도 방금 누른 `다음`이 포커스를 잃지 않는다. Playwright `toBeDisabled()`는
  `aria-disabled`도 비활성으로 읽어 기존 계약은 그대로다.
- 시험: e2e `admin-shell.spec.ts` 네 화면의 SSR HTML h1 = hydration 뒤 h1(파서 삽입부터 MutationObserver로 기록한 제목이
  하나뿐), `ops-pipeline.spec.ts` 타임라인 경계 버튼 `aria-disabled`·접근성 설명·tooltip·포커스 유지. OpenAPI·migration 없음.

## 2026-11-22 — 관리자 셸을 루트 레이아웃으로: drawer 이동 뒤 포커스가 BODY로 떨어지던 결함

- 증상(n150 prod 390px 점검): drawer 메뉴를 클릭·Enter로 이동하면 포커스가 `#main-content`가 아니라 BODY. 클릭 때는 약
  200 ms 동안 옛 화면의 main에 머물다 BODY로 떨어졌다.
- 원인: 페이지 client 24곳이 각자 `<AdminShell>`(공통 `AdminShell` 래퍼)을 그렸고 루트 `layout.tsx`에는 셸이 없었다. 경로가
  바뀌면 셸 트리 전체가 다시 마운트된다. 공통 0.2.4 `useDrawer`의 `returnToMain`은 셸 내부 state라, 옛 셸이 drawer 닫힘
  애니메이션(~200 ms) 뒤 `onCloseAutoFocus`로 **옛** main에 포커스를 주고 곧 그 노드가 사라져 BODY가 된다. 공통 셸은
  레이아웃 배치(`navigationKey` + `AdminPageTitle`)를 이미 지원하므로 공통 릴리스는 필요 없었다.
- 고침: `AdminShellFrame`(공통 셸 + 메뉴·브랜드·로그아웃, `navigationKey={pathname}`, SSR 첫 제목은 nav 정본 영역·라벨)을
  루트 레이아웃에 한 번 둔다. `/login`은 셸 없이. 페이지 `AdminShell`은 props 그대로 `AdminPageTitle`로 제목·설명·동작을
  등록하고 본문 여백·meta 줄만 그린다 — 페이지 파일 24곳은 바꾸지 않았다. design.md에 배치 규칙을 적었다.
- 시험: Playwright `admin-shell.spec.ts` 390px drawer 이동(클릭·Enter) 뒤 애니메이션 종료를 기다려 `expect.poll`로
  `document.activeElement`가 `#main-content`이고 셸 노드가 그대로인지 본다(고치기 전 빨강 확인). vitest는 셸 노드·main이
  경로 변경 사이에 같은 노드인지, `/login`은 셸이 없는지. OpenAPI 변경 없음. 배포하지 않았다.
