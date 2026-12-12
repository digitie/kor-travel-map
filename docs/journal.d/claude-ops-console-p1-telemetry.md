## 2026-12-12 — 공용 운영 콘솔 P1(Map PR3): 요청 ID·로그·호출 로그 텔레메트리, 옛 운영 로그 퇴역(477)

- common `ops` 프리미티브로 배선: `RequestIdMiddleware`(수신 `X-Request-ID`는 admin BFF·ops token·서비스 token만 신뢰, 브라우저는
  서버 발급), `RequestLogMiddleware`(→ `ops.ops_request_log`, 오류·느린 요청·쓰기 전부·읽기 10%), `OpsLogHandler`(WARNING+ →
  `ops.ops_log` + 같은 transaction `log.tail`), `AsyncCallLogTransport`(→ `ops.ops_call_log`). Map이 만드는 httpx client는
  `infra.outbound_http.outbound_async_client` 한 곳에서 만든다(API는 `QueueCallSink`, Dagster는 loop와 무관한 스레드 싱크).
- `record_system_log` → `infra.ops_log_repo.record_ops_log`(도메인 transaction 안, 저장 전 가림, `log.tail`). alembic 477이
  `ops.system_log`·`ops.api_call_log`를 지운다 — 행은 옮기지 않는다(가리지 않은 원문을 가린 저장소에 넣지 않는다).
  `record_dagster_run_failure`는 `ops_log`로 옮겨 두었고 PR2가 지운다(477은 PR2의 476 뒤).
- 새 표면: `GET /v1/ops/logs`(request_id 서버 필터, q = message·event·logger), `/v1/ops/timeline/{request_id}`(앱 간 병합 깊이 1,
  설정 고정 peer), `/v1/ops/calls/{outbound,inbound,{call_id}}`, 서명 cursor(common `CursorCodec`, 키는 `cursor_signing_secret`
  파생 또는 `KOR_TRAVEL_MAP_API_OPS_CURSOR_SECRET`+kid). `ops:logs` token(`KOR_TRAVEL_MAP_API_OPS_LOGS_TOKEN`) 신설.
  옛 `/v1/ops/system-logs`·`/v1/ops/api-call-logs`는 PinVi 이전까지 deprecated 별칭. 정비 job에 `purge_ops_records`(14/7/30/400일).
- common 후속 셋: `PageMeta` 이름이 Map 모델과 겹친다(OpenAPI에서 Map이 `OpsPageMeta`로 되돌려 이름 붙임), `RequestLogMiddleware`가
  FastAPI 0.139+ 지연 include의 상대 route 템플릿을 쓴다(Map 하위 클래스가 effective route로 보정), provider 라이브러리 client 주입점.
- 다음: PinVi가 `/v1/ops/logs`·`/v1/ops/calls/inbound`로 옮긴 뒤 별칭 삭제, 로그 화면을 공용 컴포넌트로 재구성(후속 PR).

- 서울 열린데이터는 URL 경로에 인증키가 있어 호출 기록 transport를 제외하고 기존 요청 수 훅으로 센다.
