# journal 아카이브 — 2026-11 (c)

[현행 기록](../journal.md)에서 docs/tasks-rule.md §8에 따라 완전한 절을 원문 그대로 분리했다. 읽기 전용 이력이다. 상대 링크만 `docs/archive/` 기준으로 다시 맞췄다.

## 2026-11-19 — T-READ-09 100 km nearby: LATERAL을 page 뒤로, 거리순은 KNN

- 진단(prod `map-api` 컨테이너 안 읽기 전용 트랜잭션, `jit=off`, 몇 회만): "100km nearby"(서울시청, place, 51행) 5.4초 중
  **5.0초가 primary source LATERAL**이었다 — 반경 안 201,401행마다 `source_links→source_entities→provider_datasets→heads→
  records` 5단 join + 정렬을 돌고 나서 51행을 잘랐다. 반경 scan 자체는 0.27초.
- 고친 것(`feature_repo._nearby_sql`, 좌표·by-target 공용):
  1. primary source LATERAL은 `LIMIT`로 잘린 page 행에만 붙인다. provider 필터는 같은 선택 규칙의 상관 subquery(필터가
     있을 때만 돈다).
  2. 거리순 page는 GiST KNN이다. `distance_m`을 `<->`로 계산한다 — PostGIS 3.6의 `<->`(`geometry_distance_centroid`)는
     `ST_Distance`와 **같은 C 함수**(prosrc `ST_Distance`)라 값이 같다. KNN은 정렬 키가 하나일 때만 생기므로(PG18) 후보
     subquery를 `ORDER BY distance_m FETCH FIRST (:limit_plus_one) ROWS WITH TIES`로 자르고 바깥에서 `(distance_m,
     feature_id)`로 다시 정렬한다. WITH TIES가 n번째 거리와 같은 행을 모두 남겨 동률 tiebreak가 종전과 같다.
  3. 반경 술어는 `ST_DWithin` 대신 그것이 펼쳐지는 `&& ST_Expand` + `<-> <= 반경`으로 쓴다. 종전 계획은 `ST_DWithin`
     filter 뒤 20만 행을 27행으로 추정했다(펼친 술어는 50,814행 — 실측 201,401에 훨씬 가깝다). 추정이 틀리면 planner가
     KNN과 bitmap을 잘못 견준다. 두 술어가 갈리는 (행, 반경) 쌍은 prod 133만 쌍 중 0,
     통합 시험(경계 반경 포함)도 0.
  - 시행착오: 정렬 키 둘로는 KNN path가 안 생겼고, 후보에 상한이 없으면 바깥 LIMIT이 정렬 너머로 안 전해져 custom plan이
    전 행 bitmap+정렬(377 ms)을 골랐다(generic plan만 KNN 5 ms).
- prod 읽기 전용 EXPLAIN(t1118e, 다른 작업의 I/O가 겹친 창이라 종전 SQL은 기준선보다 느리게 나왔다): 새 SQL "100km nearby"
  p50 **4.5 ms**(종전 기준선 5,200 ms), 100 km 전 kind 4.2, event 57.7, provider 필터 168, 속성 필터 143, route 37.7,
  5 km 4.1(종전 1,107), 1 km 4.0(종전 189), 300 m 3.9(종전 16.6), 100 km 갱신순 3.8, **이름순 1,248**(종전 ≈ 9초 — 반경 안 전
  행 정렬이라 남는다). prepared statement 10회(custom→generic) 14~16 ms(왕복 포함).
- 동등성: `tests/integration/test_features_nearby_equivalence.py`(종전 SQL oracle, page walk 전체)와 prod 읽기 전용 대조
  6묶음 13 page가 전부 같았다. 회귀 가드: page 행 수 이하의 LATERAL loops, KNN 순서 scan 가능, `<->`=`ST_Distance` 함수
  동일성, 구조 unit 시험. harness `matched_rows`는 KNN 상한도 함께 뗀다.
- 운영 배포는 하지 않았다(소유자의 Map 회전에 싣는다). OpenAPI 변화 없음.

## 2026-11-19 — T-READ-10 저배율 집계 단축(alembic 454 + HashAggregate)

- 진단(운영 `map-api` 컨테이너 안, 읽기 전용 transaction·`jit=off`, `EXPLAIN (ANALYZE, BUFFERS)` 몇 번): 전국 sido 전 kind
  집계 1.6 s 중 geometry 후보 CTE 0.68 s — route geometry 5.8만 개(평균 118점, 표 232 MB)를 요청마다 풀어
  `ST_Intersects`·`ST_XMin`…·`ST_PointOnSurface`를 계산하고, 그 5.8만 행을 `pk_features`로 하나씩 조인(0.17 s)한다.
  point arm은 GiST 순서 heap 읽기 34만 행(0.4~0.7 s), 그 뒤 40만 행 **정렬**(GroupAggregate)이 0.1~0.2 s. 지역 코드는
  이미 `features`에 저장돼 있다 — "질의 때 지역 배정"은 원인이 아니었다.
- 수정: ① route geometry STORED 생성 컬럼 다섯(`marker_point`·`geom_xmin`…, 종전 요청 시 식과 같은 식). bbox 안에
  완전히 든 route는 geometry를 풀지 않고 `ST_Intersects`도 건너뛴다(포함 ⇒ 교차). area는 열을 달지 않았다
  (`to_jsonb(area_row)`가 큐레이션 입력 해시에 통째 들어가 해시가 바뀐다, 422행이라 요청 때 계산해도 작다).
  ② 집계 문장 동안만 `enable_sort = off`(`set_config(..., true)` 후 직전 값 복원) — HashAggregate.
- 기각한 것(같은 n150 합성 DB, 반복 교차 p50): `features (feature_id) INCLUDE (kind, category, 코드 셋, coord)` 덮개 색인
  — 조인이 index-only가 되지만 이득 1~6%(911 → 903 ms)라 색인 하나(약 45 MB·쓰기 증폭)를 더할 값이 없다. 시도 키 덮개
  색인 — planner가 고르지 않았다. 한 번에 훑는(single-pass LEFT JOIN) 변형 — 더 느렸다(1.6 s). 지역 묶음 `COLLATE "C"`
  — 정렬은 빨라지지만 HashAggregate보다 작다. 사전 집계·rollup 표 — T-101(2026-09-07 소유자 제외).
- 실측(n150, 합성 42만 행 = place 35만·route 5.77만(평균 129점)·area 422·event 1.5천, tmpfs PG18, 반복 10회 교차, p50):
  전국 sido 전 kind **1,214 → 705 ms**(−42%), 같은 bbox point-only 397 → 250 ms(−37%), 수도권 시군구 전 kind
  145 → 124 ms·point-only 100 → 85 ms, 서울 읍면동 전 kind 90 → 64 ms·point-only 119 → 91 ms. 처음 목표
  "전 kind < 300 ms"는 닿지 않는다(point-only 기준선부터 365 ms) — acceptance 목표를 800 ms/300 ms로 적었다.
- 동등성: `tests/integration/test_cluster_rollup_equivalence.py`가 종전 SQL 사본과 3단위 × bbox 3 × kind 필터 4를 비교한다
  (변에 닿는 route·1e-7도 넘는 route·MBR만 겹치는 route·bbox를 가로지르는 route·구멍 난 area·비공개·코드 없음 포함, geom
  UPDATE 뒤 한 번 더, 요청 경로 함수도). 개수는 정확히 같고 평균 좌표는 1e-9도 안(계획이 바뀌면 float 합 순서만 다르다).
  bench DB에서도 시도·시군구·읍면동 개수 일치, 좌표 차 1e-12도 안팎.
- 다시 쓰기 비용: 합성 route 5.77만 행·153 MB에서 `ALTER TABLE … ADD COLUMN … STORED` 5.1 s(tmpfs, 같은 표 `VACUUM FULL`
  4.7 s). prod에서 다섯 식만 계산하는 읽기 전용 dry run(운영 `map-api` 컨테이너, 병렬 3)이 7.6 s였다(단일 프로세스면
  약 22 s, NULL 결과 0) — 다시 쓰기·색인 재구축을 더해 prod는 30~60 s `ACCESS EXCLUSIVE`로 본다. 그 동안 route/area를 읽는
  요청이 기다린다.
  migration은 `lock_timeout` 5 s·`statement_timeout` 300 s, route 적재가 돌면 실패하고 다시 돌리면 된다. `features`(42만 행)는
  건드리지 않는다(backfill 없음 — 생성 컬럼이 다시 쓰기 중에 채워진다).
- 배포하지 않았다(소유자의 묶음 회전). 운영 반영 뒤 harness로 acceptance를 닫는다.

## 2026-11-19 — T-READ-01 읽기 기준선(조용한 창·적재 중)과 판정

- 소유자 승인(2026-11-19 KST 아침, 예정 창 대신 지금)으로 운영 `map-api` 컨테이너 안에서 harness
  (`--skip-seed --iterations 30`, `jit=off`·`statement_timeout` 30 s·읽기 전용)와 probe(`--iterations 30`)를 돌렸다.
  generation **t1118e**(Map `8e90e56e`). 보고서 [`reports/2026-11-19-read-baseline.md`](../reports/2026-11-19-read-baseline.md),
  원자료 `reports/2026-11-19-read-baseline/{quiet,loaded}/`.
  - 적재 중 run(22:37~22:45Z): harness 도중 공용 Dagster run 4개(PinVi telegram planner, transport highway incidents,
    weather current, weather daily summaries)가 시작돼 probe-2와 겹쳤다. PSI io avg60 최대 1.70.
  - 조용한 창 run(22:47~22:54Z): 공용 Dagster schedule·sensor 69개 정지, active run 0, PSI 0.00~0.17. 계획 §8.1의
    30분 사전 관측은 하지 않았다(두 run 내내 PSI < 5%).
- 판정(두 창 같음): `T-READ-05` **채택 안 함**(부산 맛집 전처리 9.53/382.54 ms = 2.5%. 서울 맛집 23.78/143.94 = 16.5%는
  절대 24 ms라 기록만), `T-READ-06` **채택**(이름 정규화 비중 부산 37%·서울 56%, 상수화 변형 matched 1~5행 차이라
  근사값). `T-READ-07`은 14일 간격 스냅샷이 필요하고 첫 스냅샷을 아직 찍지 않았다.
- 새 발견: "100km nearby" 조용 p50 5,200 ms·p95 5,369 ms — 공개 `/v1/features/nearby`(반경 ≤ 100 km)는 `T-READ-03`
  마감 4.5초에 걸려 503이 된다 → `T-READ-09`. "전국 low-zoom cluster(sido, 전 kind)" p50 1,231 ms·p95 1,311 ms →
  `T-READ-10`. 소유자가 `T-READ-06`·`09`·`10` 구현을 승인했고 다른 에이전트가 병렬로 진행 중이다.
- `T-READ-02` 마지막 항목: 2026-11-18 운영 `map-api` 로그(T-READ-02가 실린 t1118a 이후, 지금 t1118e)에
  `slow_request route=/v1/features/in-bounds … duration_ms=6996` 줄들이 있었다 — 닫는다.
- 이관: `T-READ-01`·`02`·`05` → `tasks-done.md`.

## 2026-11-18 — 운영 회전 t1118a·t1118e(T-READ-02·03·04·08 운영 반영)

- **t1118a**(n150 prod, green): Map `7dc2af78` + PinVi `c21d9c5e`. Map 쪽에 `T-READ-08`(alembic 453, `feature.features`
  표 단위 autovacuum)·`T-READ-02`(느린 요청 로그·pool 지표)·frontend Node 26.13.1(#1511, guard ref `0dec954`)이 실렸다.
  D1 40/40, D2 11/11, rankprobe hit@1 35/44·hit@8 41/44.
- **t1118d**(실패, 운영 불변): 후보 빌드에서 pinvi-web BuildKit이 `frontend grpc server closed unexpectedly`로 죽었다.
  활성화 전 단계라 런타임은 t1118a 그대로였다.
- **t1118e**(n150 prod, green): Map `8e90e56e` + PinVi `0a1d90c7`. `T-READ-03` 공개 읽기 요청 마감 4.5초(#1515)와
  `T-READ-04` 교통 `near-batch`(Map #1516 / PinVi #784 재vendor + client)를 한 pair 회전으로 냈고, PinVi #785도 함께
  실렸다. D1 40/40, D2 11/11, rankprobe는 t1118a와 같다(hit@1 35/44·hit@8 41/44).
  배포 뒤 live e2e — desktop 298/299(SRCH-043 flaky, 재실행 2/2 통과), mobile 164/167(CORE-014·015·016이
  `ERR_NAME_NOT_RESOLVED` DNS 순간 장애로 실패, 재실행 통과), firefox core green.
- acceptance: `T-READ-03` 마지막 항목(운영 PinVi가 `T-READ-PIN-04` 머지 commit `c0090296`을 포함 — t1118a의
  `c21d9c5e`, 그 뒤 t1118e로 Map 반영; 두 generation을 여기 적음)과 `T-READ-04` 마지막 항목(PinVi #784 머지 뒤 한 pair
  회전 t1118e)을 닫았다. `T-READ-02`의 "운영 로그에서 1초 넘는 요청 줄 확인"은 아직 적지 않았다(다음 확인 때).
  `T-READ-05`·`06`·`07`은 그대로 조용한 창의 기준선(`T-READ-01`)을 기다린다. `T-READ-08` ③(적재 24시간 뒤 all-visible)도
  측정 창 몫이다.
- 알려진 문제(Map 원인 아님): 2026-11-17부터 `weather_state_forecast_short`가 3시간마다 실패한다. kor-travel-weather
  `/v1/service/exports/forecasts`가 503 `EXPORT_TEMPORARILY_UNAVAILABLE`를 돌려준다. weather 쪽(Codex 담당) 문제이고,
  Map은 실패 시 아무것도 쓰지 않는다(직전 상태 유지).

## 2026-11-18 — T-READ-04: 교통 묶음 근처 조회(`near-batch`) — PinVi 재vendor와 함께 머지

- `POST /v1/service/transport/{fuel-stations,highway-incidents}/near-batch`(service 표면, 같은
  `require_service_token`). 본문 `points[]`(1~60)·`radius_m`(≤ 50 km)·`limit`(≤ 500, 기본 100), 넘으면 422.
  `ValkeyStateStore.nearby_many`가 포인터 `GET` → meta `HGETALL`+점마다 `GEOSEARCH … WITHDIST COUNT limit+1`
  pipeline 하나 → 라우터의 `HMGET` 한 번. 점 수와 무관하게 왕복 셋, 한 세대. id마다 가장 가까운 거리만 남겨
  (거리, id)순으로 자르고 `truncated`는 기존 근처 조회와 같은 뜻이다. Valkey 장애·적재 전은 기존 route와 같은 503.
- **spec이 바뀐다** — service·full OpenAPI(admin `openapi.json`·`openapi.service.json`)에 route 둘과
  `NearBatchRequest`·`NearBatchPoint`가 더해진다(user 불변). 그래서 **머지하지 않았다**: 머지하면 다음 Map 회전부터
  PinVi 재vendor가 먼저 있어야 해서 `T-READ-02`·`08`의 Map 단독 회전이 막힌다. 순서는 계획 §8.1 그대로 — 이 PR 머지
  → PinVi `T-READ-PIN-01` ③(재vendor + `near-batch` client + 405 fallback) 머지 → Map+PinVi 한 pair 회전.
- 머지 준비(같은 날): main(#1509~#1515)을 합쳤다. 빨갛던 `test_consumer_rollout_shape`는 T-VN-41 pending
  receipt의 `map_service_openapi_sha256`이 현재 `openapi.service.json` sha와 같아야 한다는 단언이었다 —
  첫 판은 T-VN-40만 재핀하고 41(service 전용 receipt)을 빠뜨렸다. 41의 Map service 지문을 새 spec으로 옮기고
  blocking_reason에 한 문장을 더했다. PinVi vendor 지문과 pending 상태는 그대로다(격리 paired 검증 전 승격 없음).
  PinVi `T-READ-PIN-01` ③ PR과 둘 다 CI green일 때 Map → PinVi 순으로 머지하고, 배포는 한 pair 회전이다.
  이 회전에는 main에 먼저 머지된 `T-READ-02`·`03`·`08`(alembic 453)도 함께 실린다.

## 2026-11-18 — T-READ-03: 공개 읽기 요청 마감(머지, 다음 Map 회전에 실린다)

- `perf/t-read-03-public-read-deadline`(T-READ-02 위). PinVi `T-READ-PIN-04`(Map의 503 `READ_TIMEOUT`·`POOL_BUSY`를
  다시 보내지 않음, PinVi #777, 머지 commit `c0090296`)가 운영에 반영된 것을 확인하고 머지했다 — 운영 회전 `t1118a`
  (Map `7dc2af78` + PinVi `c21d9c5e`, green). PinVi `c21d9c5e`는 `c0090296`을 포함한다(GitHub compare: ahead 4, behind 0).
  T-READ-03 자체의 운영 반영 generation은 그 Map 회전 때 여기에 덧붙인다(acceptance 마지막 항목).
- 새 의존성 셋(`api/db.py`)이 옛 의존성을 **감싼다** — `get_public_read_session`(← `get_session`),
  `get_public_read_snapshot_session`·`get_public_read_slow_snapshot_session`(← `get_read_snapshot_session`). 격리 수준·세션
  수명은 옛 의존성이 그대로 정한다. 감싸는 쪽은 **DB에 닿지 않는다**(422로 끝나는 요청은 연결을 꺼내지 않는다) — 마감을
  `session.info`에 싣고, 그 요청의 pool 체크아웃 상한(min(pool 대기 2초, 남은 예산))을 ContextVar로 걸고, 세션
  `after_begin`에서 남은 시간 − 0.3초(바닥 250 ms)를 그 transaction의 `statement_timeout`으로 건다. 체크아웃 상한은
  `TimedAsyncQueuePool`이 읽어 짧게 기다리고 넘으면 503 `POOL_BUSY`(예산이 먼저면 `READ_TIMEOUT`) — 요청을 취소하지
  않으므로 연결이 새지 않는다(첫 판의 `asyncio.timeout` 방식은 의존성에서 연결을 미리 꺼내 422 시험 7건을 깼다). 시계는
  T-READ-02의 `request.state.started_monotonic`. 옛 의존성·엔진 `pool_timeout`·ADR-112 `transaction_limits`는 그대로.
- `infra/public_read_budget.py`: 마감이 없는 세션(Dagster·CLI·admin)에는 아무것도 보내지 않는다. `search_features`는
  마감이 있으면 `SET LOCAL` 둘을 `set_config` 한 문장(+ `statement_timeout`)으로 보내고 본 질의·개수 질의 앞에서 다시
  건다. 마감이 없으면 종전 그대로(문장 수 불변).
- 오류: 공개 예산 표시가 있는 요청의 57014 → 503 `READ_TIMEOUT`(표시 없는 57014는 종전처럼 500). batch route의
  `except SQLAlchemyError`는 표시가 있는 57014를 다시 던진다. 새 응답 선언·schema·enum 없음 — OpenAPI 불변.
- 적용 route(옛 → 새): bbox·in-bounds·nearby·categories·providers 둘·beaches 목록·beach markers·festival markers·
  curations collections·place-attributes는 `get_session` → `get_public_read_session`. search·nearby/by-target·상세·
  contained-features·price·price/snapshot·batch·beach 상세·festival 상세·curations(목록·collection 상세·feature)는
  `get_read_snapshot_session` → `get_public_read_snapshot_session`. festivals/monthly는 → `…_slow_…`. 배선은 단위 시험이
  표로 고정한다(범위 밖 route가 새 의존성을 쓰면 빨강).
- 관리 화면: `/v1/admin/features/in-bounds`(범위 밖)를 쓰고, 공개 route 중 price·contained-features는 client timeout
  없이 부른다 — 그 둘도 4.5초에서 끊긴다(위험 ③).
- 시험: 단위(배선 표·예산 계산), 통합(PostGIS — 문장 둘 요청 마감, pool 고갈 `POOL_BUSY`·누수 없음·`get_session` route는
  종전처럼 대기, 긴 예산, 예산 0, batch 57014, 마감 없는 `search_features`의 `statement_timeout` 불변, 실제 검색 route).
