## 2026-12-12 — 공용 운영 콘솔 P1(Map PR1): 운영 이벤트 원장·`/v1/ops/live` 교체·458 퇴역·ADR-065 receipt 재설계

- PR #1649(브랜치 `claude/ops-console-p1-ledger`). common 060ee84(py 0.1.0.dev8 `[http,ops]`·`[dagster,ops]`),
  ui 0.2.10·tokens 0.1.11(common-ref 02d08af, artifact 16603492602 SHA256SUMS·SRI 대조). toast는 쓰지 않는다.
- alembic `475_ops_event_ledger`: common `ledger_upgrade_sql`+`store_upgrade_sql` 출력을 사이드카로 얼렸다
  (`test_ops_event_ledger_ddl`가 생성기와 바이트 비교). namespace `KTML`(1263816012), runtime =
  `ktm_feature_runtime`(emit_event·원장 SELECT만), 정비 = `ktm_feature_service`(ADR-100 단일 LOGIN이라 분리는 이름뿐).
  458 표·표식·적용 trigger·`bump_ops_live_topic_revision`과 `ops_live_ticket_claims`를 지우고, 원본 statement
  trigger 일곱을 `emit_ops_live_topic_event`로 바꿨다 — transaction-local GUC로 transaction·topic당 이벤트 하나.
  import job·job event·갱신 요청·offline upload에 row trigger(heartbeat만 바뀐 갱신 제외). ACL 조정기 인벤토리·원장
  sequence USAGE 금지·head-schema 재생성.
- API: common `LiveHub`/`build_live_router`(BFF 발급이라 `issue_tickets=False`), `GET /v1/ops/capabilities`
  (`meta.live_cursor`·`ledger_id`), route policy에 common WS 인라인 인증 표식. common 운영 모델 `PageMeta` 이름이 Map
  `PageMeta`와 겹쳐 세 경로를 OpenAPI 밖에 두었다(user 계약을 흔들지 않게). 종전 `ops_live_auth.py`·연결별 polling 삭제.
- ADR-065 receipt: POI target PUT/DELETE가 같은 transaction에서 `x.map.poi_cache_target`을
  `dedupe_key = poi-target:<id>:<lock_version>`으로 내고, commit 뒤 그 seq를 `meta.live_seq`로 돌려준다(
  `architecture/poi-target-causal-receipt-conditional-delete.md` 개정). live e2e는 같은 seq의 event를 단언한다.
- admin UI: `api/live.ts`를 common `useOpsLive` 어댑터로 — capabilities cursor를 since로 구독한 **뒤** 화면 query를
  다시 읽고(cursor가 스냅샷보다 앞선다), 이벤트마다 무효화, reset이면 cursor 재조회. BFF `POST /api/ops/live-ticket`
  (Origin·Sec-Fetch-Site·같은 origin·세션·세션당 분당 10회).
- 원장 보존: hourly `cache_target_snapshot_gc` job에 `purge_ops_event_ledger`(24h). 저장 표 `purge_older_than`은 PR3.
- 실측(개발 장비 PG18, 대조군·이벤트 5라운드 교차, `reports/ops-ledger-lock-measurement-2026-12-12.md`): 원장 잠금 보유
  p99 6.0 ms·대기 p99 8.5 ms, 이벤트 commit p50 +0.9 ms(WAL fsync 2.4 ms/commit이 잠금 안), 긴 적재 transaction이 열린
  동안 다른 writer 지연 변화 없음(pending 1행), RC catch-up 500 이벤트 subtransaction 0, RR + dedupe 충돌 fallback은
  overflow(Map 경로엔 없음). n150 재측정은 배포 때.
- 시험: 통합(원장 trigger·savepoint·권한·receipt, API capabilities·polling·WS Origin 거절·since 재전송, alembic 구조
  계약·ACL), API·Dagster·frontend 단위, `SET CONSTRAINTS ALL` 금지 lint, ruff·mypy --strict·tsc·eslint.
- 적대 리뷰 반영(2인): 비밀·Origin을 Manager 공용 env `KT_OPS_LIVE_TICKET_SECRET`·`KT_OPS_LIVE_ALLOWED_ORIGINS`로,
  어댑터는 cursor 재시도·cursor 전 WS 미연결·논리 topic별 500 ms 무효화 묶음(`cancelRefetch: false`)·같은 원장 구독
  합치기·filter 바뀌면 새 구독 이름과 새 cursor·WS 거절은 REST polling, BFF `sub`에 세션별 접미사, 475는 GUC 이름을
  topic 단위로·진행률만 바뀐 갱신 제외·run 재연결 때 옛 run에도 이벤트·갱신 요청 INSERT가 짝 job 이벤트에 request_id,
  receipt 조회 실패는 200 + `live_seq: null`, `SET CONSTRAINTS ALL` lint를 파일 전체·경로 확대로, 단일 LOGIN 절충을
  문서화하고 `T-OPS-CONSOLE-MAINT-LOGIN` 등록.
- 다음: 조정자 rot 배포(PR 본문 배포 노트) → n150 원장 잠금 재측정, PR2 Dagster 브리지, PR3 로그·동작.
