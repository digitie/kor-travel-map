# journal 아카이브 — 2026-11 (f)

[현행 기록](../journal.md)에서 docs/tasks-rule.md §8에 따라 완전한 절을 원문 그대로 분리했다. 읽기 전용 이력이다. 상대 링크만 `docs/archive/` 기준으로 다시 맞췄다(이 분리분에는 상대 링크가 없다).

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

## 2026-11-24 — Map Dagster 전체 freeze 도구·미기동 schedule 6개 활성 반영(수집 실패 감사 §4 #10·#11)

- #10: n150 `~/freeze.py`는 산사태 schedule과 update-request 큐 sensor 둘만 멈춰, PG에 쓰는 나머지 Map
  instigator 약 42개(MOIS·consistency·GC·file scan·feature 적재 schedule)가 운영 창 안에서 그대로 돌았다.
  `scripts/n150/dagster-freeze.py`(표준 라이브러리, host `python3`)로 저장소 정본을 만들었다. `freeze`는 Map
  location의 모든 schedule·sensor 상태·코드 기본값·저장 여부(`canReset`)를 스냅샷(절대 경로, 0600, fsync 뒤 rename)한
  뒤 launcher(schedule·non-run-status sensor)를 멈추고 Map run(repository tag로 좁힘) 0을 기다린다. 그다음
  run-status sensor마다 run 0 뒤 SKIPPED tick(처리할 사건 없음)을 서로 다른 두 시각에 보는지 보고 run을 다시 센다 —
  `feature_operation_success_sensor`는 completion job run을 **낸다**(적대 리뷰 H1). 그 뒤 run-status sensor를 멈추고,
  그 사이 run이 생기면 되살린 채 1로 끝난다. launcher 정지 실패·대기 초과도 run-status sensor를 켜 둔 채 1.
  기존 스냅샷은 `--resume`(24시간 안)일 때만 이어 쓰고, 스냅샷이 RUNNING으로 적지 않은 것이 지금 RUNNING이거나,
  새 스냅샷인데 RUNNING launcher가 0이면(이미 얼어 있음 — 다른 경로로 재실행) 거부한다(3, 리뷰 H2). `unfreeze`는
  스냅샷의 RUNNING만 되살리되(run-status sensor 먼저) 저장 상태가 없던 기본 RUNNING은 `reset`으로(저장된 행이
  코드 기본값을 덮지 않게, 리뷰 M2), STOPPED(MOIS continuation 등)는 그대로, 스냅샷 없거나 비었거나 count가 다르면
  거부, `missing`은 `--accept-missing`으로만 마치고, 성공하면 스냅샷을 `.restored-<UTC>`로 옮긴다. 주소·인증은
  env에서 읽고 출력하지 않는다(잘못된 URL도 원문 없이 2, Basic Auth는 https·loopback에만, redirect 안 따라감).
  PinVi·concierge location은 읽지도 바꾸지도 않는다. mutation 인자·반환형은 n150 Dagster 1.13.24 introspection으로
  확인했다(`stopSensor(jobOriginId, jobSelectorId)`). 같은 introspection으로 보면 `writer_drain_service.py`의
  `stopSensor(id, sensorOriginId, sensorSelectorId)`·`... on SensorState`는 이 버전 스키마와 맞지 않는다(범위 밖, 기록만).
- #11: 미기동 6개(TourAPI 관광지 daily·표준 지역특화거리·전통시장·국가유산 item·concierge YouTube·transport
  주유소)는 `DISABLED_FEATURE_LOAD_SCHEDULES`에 넣을 문서화된 보류 사유가 없었다(관광지·시장·특화거리는
  T-TOURAPI-LOAD·T-MARKET-LOAD의 "켜기"만 남은 상태, 국가유산 item·YouTube는 기록 없음, 주유소 place는 ADR-114의
  "열린 결정"이지 중지 결정이 아님). 소유자 결정으로 부모가 2026-11-24 prod에서 6개를 켰다. 코드 기본 상태는
  저장소 관례대로 STOPPED 그대로 두고 `schedules.py` 주석·`test_prod_enabled_schedules_are_built_but_start_stopped`로
  기록했다. cron은 바꾸지 않았다(prod가 지금 그 값으로 돈다).
- 시험: `tests/unit/test_n150_dagster_freeze.py` 38건(가짜 webserver에 n150 Map location 실제 구성 61개 + PinVi
  location, 6개 RUNNING 포함 스냅샷·복원). n150 읽기 전용 `status`·`freeze --dry-run`·스냅샷 없는 `unfreeze` 거부
  확인(instigator 61·RUNNING 59, 6개 모두 RUNNING, run-status sensor 8개의 tick 조회), 상대 경로 거부. 실제 freeze/unfreeze는
  돌리지 않았다. 적대 리뷰 2인(상태 기계·운영/보안) 지적을 반영했다.

## 2026-11-24 — import job event clock을 slot으로 나눔(감사 §1.2·#1544 남은 구조 문제, alembic 457)

- 근거(n150 Map DB 읽기 전용 조회): 10-22 큐 요청 12건 중 8건이 `LockNotAvailableError` + `INSERT INTO
  ops.import_job_events`로 끝났다. 8건 모두 04:55~05:04Z claim 직후 약 30초(Dagster 엔진 `lock_timeout`)에 실패했고,
  04:47:51~06:04:08Z 76분 동안 refresh transaction을 연 앞 요청(04:47:52Z `job.heartbeat` event를 쓰고 같은 transaction에서
  적재)과 정확히 겹친다. 전역 singleton `ops.import_job_event_clock`의 row lock이 commit까지 남은 탓이다. 공용 PG에
  `pg_stat_statements`는 없고(`log_lock_waits=on`), 컨테이너 로그는 11-23 재시작 이후뿐이라 그 창의 lock wait 로그는 없다.
- 457: `ops.import_job_event_clock_slots`(identity slot). event statement trigger가 다른 transaction이 잡지 않은 가장 작은
  slot을 `FOR UPDATE SKIP LOCKED`로 골라 +1, 모두 잡혀 있으면 새 slot. reader(`/v1/ops/live` `event_clock_revision`)는
  `SUM(revision)` — 의미·값이 종전과 같다(commit된 event statement 수, 옛 값은 slot 1로 이관). guard는 trigger 밖
  INSERT/UPDATE/DELETE/TRUNCATE 거부. migration은 옛 표를 ACCESS EXCLUSIVE로 잡아(1초) 진행 중인 event transaction이
  없을 때만 값을 옮긴다. 후보 비교(sequence·별도 transaction·지연 잡기·job별 행)는 `data-model.md` §9.1.1 event clock.
- 시험: integration `test_import_job_event_clock_slots.py` — 긴 event transaction 중 다른 job event가 `lock_timeout` 2초
  아래서 기다리지 않음(main 456에서는 55P03), late commit·rollback·UPDATE statement 감지, slot 수 상한, guard,
  `ktm_curation_command_owner`의 새 slot, 456→457 이관(진행 중 writer면 lock timeout으로 거부).
- 적대 리뷰 2인 반영: ① migration이 `ktm_feature_runtime`에 새 표 권한을 직접 준다(별도 process인 ACL 조정 전
  창에서 runtime event 기록이 42501로 전부 실패하던 것 — 실측). ② transaction이 처음 고른 slot을 transaction-local
  설정에 기억해 다시 쓴다(긴 transaction이 더 낮은 slot을 계속 쥐어 동시 3개에 slot 5개가 되던 것). ③ guard 시험은
  23514만 받고 TRUNCATE는 소유자로, slot 시험에 `lock_timeout`(회귀 시 10분 hang 대신 2초 실패).
- 남은 것: `ops.ops_live_topic_revisions`(provider_sync·dataset_projection·dagster_schedules)도 같은 singleton 꼴이지만
  432 snapshot 잠금 순서와 ADR-065 causal receipt에 묶여 있어 이번에 바꾸지 않았다. 큐 경로에서는 cache target 요청의
  `poi_cache_targets` 갱신이 그 행을 잡는다.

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
