## 2026-12-13 — 공용 운영 콘솔 P1(Map PR1) common py 0.1.0.dev10·ui 0.2.12 재핀, 475 사이드카 dev10 재동결

- 핀: `kor-travel-common[http,ops]`·`[dagster,ops]` @ f874eaf(py 0.1.0.dev10), ui 0.2.12·tokens 0.1.13(common-ref
  4177151, artifact 16625253641 ZIP digest·`SHA256SUMS`·SRI 대조, 0.2.10·0.1.11 tgz 삭제). toast는 쓰지 않는다.
- 475 사이드카를 dev10 `ledger_upgrade_sql`+`store_upgrade_sql` 출력으로 다시 얼렸다 — 475는 어떤 영속 DB에도
  적용된 적이 없어(CI·testcontainers뿐) dev8 판을 고치는 forward migration을 두지 않았다. dev10 `store_upgrade_sql`이
  `store_patch_sql`의 모양(재조회 확정 열·정비 역할 UPDATE·새 감사 함수)을 처음부터 만들므로 patch는 475에 따로
  얼리지 않는다. 단위 시험이 문장 포함 관계를, 통합 시험(PG18)이 "475+ACL 조정 뒤 patch 두 번 = catalog 그대로"를
  고정한다. 한 번뿐인 예외 — 배포 뒤에는 새 forward migration에 patch를 얼린다.
- 결함 수정: ACL 조정기 `_OPS_LEDGER_ACL`이 `REVOKE ALL ON ALL TABLES`(열 권한까지 회수) 뒤 dev8 열 목록만 다시 줘
  dev10 `resolved_*` UPDATE가 조정 뒤 사라졌다 — `OPS_ACTION_RUNTIME_UPDATE_COLUMNS`로 dev10 목록을 주고 사이드카와
  대조하는 단위 시험을 더했다. 단일 LOGIN의 `purge_older_than`(만료 시도 unknown 확정 → 완료 행 삭제)·재조회 확정
  열 갱신이 dev10 감사 보호를 통과하는지 통합 시험으로 확인(LOGIN이 schema owner member라 정비 제한 분기를 타지 않는다
  — 받아들인 절충, T-OPS-CONSOLE-MAINT-LOGIN).
- breaking 적응: `Capabilities`·`Envelope` → `OpsCapabilities`·`OpsEnvelope`, TS `LivePollData` → `OpsLivePollData`.
  이름 충돌 우회(`include_in_schema=False`)를 지우고 `GET /v1/ops/capabilities`·`GET /v1/ops/live/events`를 admin
  OpenAPI에 실었다(스키마 11개, user·service 불변) — openapi-diff·consumer-rollout 지문, admin `types.ts` 재생성.
  `useOpsLive` 판별 합집합: BFF `live_disabled`(ticket 비밀 없음)·WebSocket 없음이면 `transport: "polling"`으로 원장을
  읽어 무효화를 잇는다(종전엔 hook을 끄고 화면 REST polling만). polling 401은 로그인 필요로 멈춘다. 1012 재연결·
  원장 재생성 감지는 common이 맡아 Map 쪽 감시가 없다. `RequestLogMiddleware` 우회·IP 가림 기대값은 PR1에 없다.
- 시험(로컬 WSL): 통합 `test_ops_event_ledger`(10)·`test_alembic_upgrade`(15)·`test_runtime_privileges_acl`(8)·
  `test_api_ops_live`(2)·`test_alembic_metadata_consistency`(4, head-schema 재생성), 단위 475 DDL(6), vitest live-hook(5)·
  live·live-ticket route, tsc 3종·eslint·`check:dependencies`, ruff·mypy --strict(main·api), OpenAPI drift.
- 다음: 적대 리뷰 2인 → 머지 → 조정자 rot(PR 본문 배포 노트). PinVi admin OpenAPI 재vendor가 rot보다 먼저.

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

- 리뷰 반영: 원장 reset 이후 cursor 조회를 재시도하고, cursor 전에 시작한 조회를 취소해 새 스냅샷과 원장 재생 사이의 누락을 막는다.
