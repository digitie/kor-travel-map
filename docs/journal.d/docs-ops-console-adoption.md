## 2026-12-12 — 공용 운영 콘솔(common ops console) 채택 포인터·task 등록(문서만)

- kor-travel-common이 운영 콘솔 설계를 accepted로 머지했다(common PR #112 — `docs/architecture/ops-console.md`, ADR-022 WS 실시간 채널·
  이벤트 원장·fan-out, ADR-023 운영 telemetry 공통화). `integration-map.md`에 Map 관점 요약 절(채택 화면, `{ops}` = `/v1/ops` 계약,
  WS API origin 직결 + `Origin` 허용 목록 + 30초 1회용 ticket, 같은 transaction 원장·commit 순서 seq·두 번 미루는 deferred trigger,
  Dagster 브리지 leader, Prometheus 지표, 공용 Telegram 운영 그룹, 가림·보존)을 더했다 — 계약은 복사하지 않고 링크만.
- `T-OPS-CONSOLE`을 열었다(P1 — 진행 중, common P0 먼저). 해제 조건은 설계 §13.1 체크리스트 15항 + Map 고유 항목(현행 `/v1/ops/live`
  교체, alembic 458 topic bump 퇴역과 POI target causal receipt(종전 ADR-065) 원장 `seq` 재설계, `record_dagster_run_failure` sensor 대체).
- 같은 날 PinVi·geo·transport·weather·Manager에도 같은 포인터 PR을 냈다(PinVi P1, geo·transport·weather P2 다른 에이전트, Manager는
  외부 선행 소유).
- 다음: common P0 릴리스 뒤 `T-OPS-CONSOLE` 체크리스트 1~3부터.
