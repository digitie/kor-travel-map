# ADR-075: 보존 우선 cutover와 DDL 규율

- 상태: accepted
- 날짜: 2026-07-18
- 결정자: 사용자 + Codex
- 관계: ADR-045, ADR-046
- 설계 문서: [보존 우선 cutover와 DDL 규율 — 설계 문서](../architecture/cutover-and-ddl-discipline.md) — 세부 스펙·구현
  기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

vNext는 identity·lineage·상태·schema와 PinVi 계약을 함께 바꾼다. snapshot 뒤 쓰기를 허용한 채 옛 snapshot으로 되돌리면
그 사이 쓰기가 사라지고, upstream 재수집은 닫힌 feed와 quota 때문에 복구책이 될 수 없다. DDL도 유형마다 잠금·검증 비용이
다르다.

## 결정

- **cutover 안전성의 기준은 호환성 유지가 아니라 데이터 보존과 검증 가능한 복구다.** 데이터를 정본·감사·파생으로 나눠
  보존하고, 정본은 DB-to-DB로 옮기며 검증된 파생만 다시 계산한다. 복구 경로는 실제로 검증한다.
- **소비자를 먼저 배포하고 순차 전환하며, write fence나 검증된 forward journal이 없으면 rollback이 가능하다고 선언하지
  않는다.** soak와 대조가 끝나기 전에는 legacy를 지우지 않는다. ADR-046의 무호환 원칙에서 live PinVi만 이 소비자 우선
  전환을 따른다.
- **DDL은 잠금 특성별로 나눠 다룬다.** 제약 추가와 검증을 분리하고, 대형 rewrite는 shadow·backfill·swap으로 한다.

## 검토한 대안과 트레이드오프

별도 대안 절은 없다. 근거가 견준 것: 호환성 유지를 기준으로 삼는 대신 데이터 보존과 검증 가능한 복구를 기준으로 삼았고,
DDL을 일률로 다루는 대신 잠금 특성별로 나눠 과도한 무중단 추상화와 예측하지 못한 장기 중단을 함께 피했다. 감수한 것:
shadow 저장 공간, 소비자 선배포, write fence와 운영 측정이 필요하다.

## 결과

- 좋아지는 것: schema·API 전환과 rollback이 데이터 유실 없이 검증 가능한 절차가 된다.
- 감수하는 것: 위의 저장 공간·선배포·fence·측정 비용.
- 되돌리려면: 원문에 기록이 없다.
