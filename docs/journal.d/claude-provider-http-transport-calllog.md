## 2026-12-12 — 운영 콘솔 호출 로그: provider 라이브러리 호출까지(#1650 위 stacked)

- 문제: #1650(P1 PR3)은 Map이 직접 만드는 httpx client만 감쌌다. provider 라이브러리(python-*-api)는 client를 스스로 만들어
  datagokr·khoa·visitkorea·knps·krforest·krheritage·mois·mcst 호출이 `ops.ops_call_log`에 보이지 않았다. seoulgokr는 URL 경로에 인증키가 있어 기존 요청 수 훅으로만 센다(#1650).
- 라이브러리 8개: public client에 keyword-only `http_transport: httpx.AsyncBaseTransport | None = None`(이름 통일 — 기존
  `transport`/`session`과 겹치지 않게). 생략하면 종전 기본 client 그대로, 주면 그 객체가 만드는 모든 client(호출마다 새로 만드는 것·
  redirect 포함)가 지난다. **borrowed** — 라이브러리는 닫지 않는다(no-op `aclose` proxy). `session`과 함께 주면 `ValueError`.
  datagokr#29·khoa#17·visitkorea#27·knps#25·krforest#17·krheritage#15·mois#15·mcst#22, 전부 squash 머지 — 핀 8개 상향.
- Map: `infra.outbound_http.outbound_provider_transport(target)` — 래퍼가 주입됐으면 `AsyncHTTPTransport(retries=0)`(라이브러리
  기본 transport와 같은 설정)를 감싸 주고, 아니면 `None`(CLI·단위 시험은 종전 동작). Map이 소유하므로 client를 닫은 뒤
  `aclose_outbound_transport`로 닫는다. Dagster fetcher 27곳 + MOIS Phase A sync 1곳 + 두루누비 GPX(코스마다 lib이 client를
  새로 만든다 — transport 하나를 빌려 쓴다). GPX 실패 시 진행 중인 요청을 취소하고 회수한 뒤 transport를 닫는다.
  MOIS Phase A는 Dagster 실행과 단계 식별자를 함께 기록한다. `target`은 라이브러리 이름. operation은 `provider_path_operation` — 공공 API 경로의
  operation 이름(`KorService2/searchFestival2`)은 남기고 숫자가 과반인 기관 코드·파일 번호만 `{id}`.
- 시험: 실제 라이브러리 8종 + 실제 래퍼 모양(`AsyncCallLogTransport`)으로 fetcher를 돌려 호출 하나 = 기록 하나·서비스키 미노출·
  transport 전부 닫힘을 확인(Dagster 단위), `ThreadedCallSink`가 provider 모양 호출을 `ops.ops_call_log`에 쓰는 것(PostGIS).
- 남은 것: transport를 주입하면 httpx가 `HTTP(S)_PROXY`를 보지 않는다(Map 배포는 환경 proxy 없음). khoa `afetch_observatory_list`의
  VWorld 보조 호출·mois/mcst RustFS 저장은 Map이 쓰지 않는다.
