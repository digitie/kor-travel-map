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
- OpenAPI: common `PageMeta`와 Map `PageMeta` 이름 충돌로 user spec component가 긴 이름으로 바뀌던 것을 막는 `_stabilize_component_names`
  (Map 모델은 짧은 이름, common 모델은 `Ops` 접두).
- 경보 env는 Manager `ops_console` 공용 이름(`KT_OPS_TELEGRAM_BOT_TOKEN`·`KT_OPS_TELEGRAM_CHAT_ID`·`KT_OPS_APP`)을 읽는다(빈 값 = 꺼짐).
  run filter 조회(`KtOpsRunsUpdatedSince`·`KtOpsRunsByTag`)에는 서버가 `.dagster/repository` tag를 주입한다(§4.10 scope).
- 다음: 리뷰 2인 → PR1 머지 뒤 main으로 retarget → 조정자 rot 배포(PR 본문 배포 노트). PR3 실행 상세·실패 알림 화면이 `allowed_actions`를 쓴다.
