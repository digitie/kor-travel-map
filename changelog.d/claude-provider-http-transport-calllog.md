## 2026-12-12 — 운영 콘솔 호출 로그에 provider 라이브러리 호출

- **ADDED (Dagster)** datagokr·khoa·visitkorea·knps·krforest·krheritage·mois·mcst 라이브러리 호출이 운영 콘솔 호출 로그
  (`ops.ops_call_log`, `target`=라이브러리 이름)에 남는다. 서비스키는 기록되지 않는다.
- **CHANGED** provider 핀 8개 상향 — public client `http_transport` 주입점(생략하면 종전 동작).
