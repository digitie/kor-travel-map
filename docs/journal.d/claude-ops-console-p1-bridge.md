## 2026-12-12 — 공용 운영 콘솔 P1(Map PR2): Dagster 브리지·실패 서명·Telegram 경보·운영 동작(ActionStore)

- alembic `476_ops_failure_signatures`: `ops.ops_run_summary`·`ops_failure_signature`·`ops_failure_occurrence`·`ops_alert_delivery`
  (runtime 권한·ACL 인벤토리·receipt head CHECK), 종전 MCST 실패 sensor가 남긴 `ops.system_log` `dagster.run_failed/canceled` 행 삭제.
- API lifespan 브리지(`KOR_TRAVEL_MAP_API_OPS_BRIDGE_ENABLED`): common `DagsterBridge`(전용 NullPool leader 세션
  `pg_try_advisory_lock(1263816012, 2)`·epoch fencing·겹쳐 읽기 dedupe·2초/5초) + Map 콜백 — run 종료마다 `ops_run_summary`, 실패면
  서명(common `failure_components`·`classify_signature`, 앱 frame `kortravelmap`, `infra:`·`CANCELED:max_runtime:`·`CANCELED:manual:`)·
  발생·`failure.signature`·경보 `pending`을 같은 fenced transaction에. commit 뒤 Telegram 전송(`[map] <job> <signature>`), leader
  sweeper가 5분 넘은 pending·failed를 5분→1시간 backoff로 5회까지. 60초마다 `dagster.schedule`·`dagster.sensor`·`dagster.location`·
  `dependency.health`(바뀐 것만). Dagster GraphQL은 프로세스 수명 client 하나 + 명명 operation(`KtOps*`) 확장 문서 + 관찰 캐시.
- `POST /v1/ops/actions`·`GET /v1/ops/actions/{id}`·`POST .../recover`(common `ActionStore`, 결과 5종·problem+json `result`·`action_id`):
  run.cancel·force_terminate·reexecute, job.launch, schedule.start·stop·reset, sensor.start·stop, failure.ack·mute·unmute. 종전
  `POST /v1/ops/pipeline/schedules/{name}/commands`는 같은 경로 facade(tier 규칙 공통 — reset·run은 사유 5자 필요).
  `allowed_actions` 빌더는 PR3 화면용으로 재사용 함수로 둔다.
- Dagster: `mcst_job_failure_sensor`·`mcst_job_canceled_sensor`·`record_dagster_run_failure` 퇴역(같은 사실 두 곳 금지), client resource
  `application_name = dagster-run:<id8>`·`bind_call_context(run_id, step_key)`, 보존 op `purge_ops_console_records`(90일·서명 180일).
- OpenAPI: common dev9가 운영 계약 schema 이름을 모두 `Ops*`로 바꿔 Map `PageMeta`와의 충돌이 사라졌다 — 임시 우회
  `_stabilize_component_names`는 지웠다(user·service spec 바이트 불변 확인, full spec만 `OpsActionOutcome`·`OpsEnvelope_*` 이름).
- 경보 env는 Manager `ops_console` 공용 이름(`KT_OPS_TELEGRAM_BOT_TOKEN`·`KT_OPS_TELEGRAM_CHAT_ID`·`KT_OPS_APP`)을 읽는다(빈 값 = 꺼짐).
  run filter 조회(`KtOpsRunsUpdatedSince`·`KtOpsRunsByTag`)에는 서버가 `.dagster/repository` tag를 주입한다(§4.10 scope).
- 다음: 리뷰 2인 → PR1 머지 뒤 main으로 retarget → 조정자 rot 배포(PR 본문 배포 노트). PR3 실행 상세·실패 알림 화면이 `allowed_actions`를 쓴다.

## 2026-12-13 — 운영 콘솔 PR2: common py 0.1.0.dev10 채택(정상 취소·재조회 확정·schedule 범위)

- 핀: API·Dagster `kor-travel-common` → `f874eaff`(py 0.1.0.dev10). `Ops*` 이름 기계 치환(`OpsActionRequest`·`OpsActionTarget`·
  `OpsActionOutcome`·`OpsAllowedAction`·`OpsEnvelope`·`OpsCapabilities`).
- run 동작 가능 여부는 common `dagster_ops.run_allowed_actions`가 정본(`OPS_RUN_ACTION_NAMES`): `run.cancel`(tier 2, `SAFE_TERMINATE`)은
  대기·실행 중이고 `canTerminate`일 때(아니면 `NOT_TERMINABLE`), `run.force_terminate`(tier 3, 문구 run_id 앞 8자)는 끝나지 않은 모든 run
  (멈춘 `CANCELING`·좀비 `STARTED` 포함, 종전 "CANCELING만" 폐기), `run.reexecute`는 앱 상태 없는 실패 run. 끝난 run은 `NOT_RUNNING`.
- Map 앱 상태(`has_app_state`) 정의 `MAP_APP_STATE_TAGS` = `kor_travel_map.operation_key`·`feature_update_request_id`·`upload_id`·
  `geo_release_plan_id` + common `supports_full_reexecution` 불가 → 재실행 `APP_STATE`(common 재실행은 원본 tag를 옮기지 않아 Map 추적·
  실행 scope 선언 밖에서 돈다). `execute_run_action(app_state_tags=…)`에도 같은 집합. Map 파이프라인 run(operation_key·update request)의
  정상 취소는 `PIPELINE_CANCEL_REQUIRED` — 정본은 Map 계층형 취소(`/v1/ops/pipeline/executions/{kind}/{id}/cancel`); 강제 종료는 마지막
  수단으로 남긴다(`CANCELED`면 reconcile sensor가 import job을 닫는다). `KtOpsRunForAction`이 tag·선택 실행 field를 더 읽는다.
- "결과 확인"(`GET /v1/ops/actions/{id}`)·recover는 먼저 상위를 다시 조회해 결과가 정해지면 다시 실행하지 않고
  `ActionStore.resolve_unknown`으로 확정한다(`resolved_by = requery`, 시도 수 그대로, 원장 `data.resolution = requery`): 취소는
  `CANCELING`/`CANCELED`면 accepted·취소 없이 끝났으면 blocked `NOT_RUNNING`, 강제 종료는 `CANCELED`만, 재실행은 대체 run, job.launch는
  동작 tag run. 정해지지 않으면(아직 실행 중 등) recover가 종전처럼 다시 보낸다. 기록 view에 `resolved_by`.
- `dagster.schedule`·`dagster.sensor` 이벤트에 조작 범위 `kind`·`code_location`·`repository`·`job_key`(common `OpsScheduleItem`).
- ACL 인벤토리 `_OPS_LEDGER_ACL`의 `ops_action` UPDATE 열에 dev10 `resolved_by`·`resolved_request_id`(없으면 resolve가 42501).
- 자유 텍스트: PR2 응답에는 `sample_message`·실패 사슬 `message`·run event `message`가 없다(서명 이벤트·동작 응답 모두). 저장 `sample_message`는
  가린 한 줄 300자. 읽기 화면(PR4)이 `ops:logs` 없으면 빼야 한다.
- 보존: `ops_action` purge 등록은 PR3(400일). 정비 LOGIN(`ktm_feature_service`)으로 dev10 `purge_older_than`이 lease 만료 `in_progress`를
  확정한 뒤 지우는 것을 통합 시험으로 고정했다.
- 시험(로컬 WSL, PR1 dev10 사이드카를 임시로 재생성해 실행): 단위 `test_ops_actions`·`test_ops_failures`·GraphQL 스키마 71, 관련 단위 581,
  통합 `test_ops_bridge_actions` 11·`test_runtime_privileges_acl` 8, `mypy --strict` API 84파일.

- standalone Compose는 브리지 활성화 플래그와 공용 경보 값을 API에 전달한다. 운영 배포에서는 브리지 플래그를 true로 설정한다.
