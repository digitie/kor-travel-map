## 2026-12-12 — 공용 운영 콘솔 P1(Map PR1): 운영 이벤트 원장·실시간 채널 교체

- **BREAKING (API·admin UI)** `WS /v1/ops/live`가 kor-travel-common 공용 프로토콜(`kt-ops-live.v1`, 30초 1회용 `kt1.` ticket, `Origin` 허용 목록, `since` 재개, 15분 lease)로 바뀌었다. ticket은 admin BFF `POST /api/ops/live-ticket`이 발급한다(종전 `/api/auth/live-ticket` 삭제). 새 설정 `KT_OPS_LIVE_TICKET_SECRET`(BFF·API 공유, 32바이트 이상)·`KT_OPS_LIVE_ALLOWED_ORIGINS`. API와 admin UI를 함께 배포해야 한다.
- **BREAKING (API)** admin POI target `PUT`·`DELETE` 응답 `meta.dataset_projection_revision`을 `meta.live_seq`(운영 원장 seq, 10진 문자열)·`meta.ledger_id`로 바꿨다(ADR-065 receipt 개정).
- **ADDED (API)** `GET /v1/ops/live/events`(polling 대체)·`GET /v1/ops/capabilities`(`meta.live_cursor`). 두 경로는 admin OpenAPI에 common `Ops*` 스키마로 실린다(WS는 OpenAPI 밖).
- **CHANGED (DB)** alembic 475: 운영 이벤트 원장(`ops.ops_event` 외)·운영 저장 표(common py 0.1.0.dev10 DDL — 배포 전 `store_patch_sql`이 이미 포함돼 따로 돌릴 필요 없음), 458 topic revision 퇴역(원장 이벤트 `x.map.*`로 대체), import job·job event·갱신 요청·offline upload 변화도 원장 이벤트를 낸다. forward-only.
- **CHANGED (Dagster)** 매시 `cache_target_snapshot_gc` job이 원장을 24시간 보존으로 정리한다(`purge_ops_event_ledger`). kortravelcommon 0.1.0.dev10(`ops` extra).
- **CHANGED (admin UI)** `@kor-travel/ui` 0.2.12·`@kor-travel/tokens` 0.1.13. 실시간 무효화가 common `useOpsLive` 위에서 돈다. 배포에 ticket 비밀이 없으면 WS 대신 common polling 전용 transport로 원장을 읽어 무효화를 잇는다.
