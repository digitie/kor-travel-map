# ADR-094: C7 신뢰 경계를 compatible-pair manifest v4에서 pinned runtime generation v5 + rebuild journal v7로 옮긴다

- 상태: superseded by ADR-102
- 날짜: 2026-08-20
- 결정자: human, AI agent
- 관계: ADR-102
- 설계 문서: [C7 신뢰 경계(pinned runtime generation v5 + rebuild journal v7) — 설계 문서](../archive/adr-094-c7-pinned-runtime-generation-attestation.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

C7 production live runner와 관리자 feature live acceptance runner의 attested input은 compatible-pair manifest(v4)였다.
[종전 ADR-076](../archive/adr-076-c6c-manifest-v4-map-runtime-provenance.md)이 그 manifest에 Map runtime image 넷의
provenance를 결박했고, [종전 ADR-079](../archive/adr-079-openapi-digest-not-pinned-in-compatible-pair.md)는 거기에 OpenAPI
digest를 더하자는 승격 제안을 기각했다.

그 뒤 Manager가 파괴적 재구축 transaction을 도입하면서 다른 계보의 문서 둘이 생겼다 — 고정된 runtime 세대 manifest와
재구축 journal이다. pair manifest에 필드를 더한 것이 아니라 재구축 transaction이 소유하는 별도 산출물이다. acceptance를
준비하면서 v4가 실제로 무엇을 보고 있었는지 다시 쟀다.

- pair는 image 다섯만 담는다. PinVi web과 PinVi Dagster는 세대 밖이라 어떤 image로 떠 있든 통과했다.
- schema head가 없다. 배포된 코드와 DB head의 불일치는 실제 사고가 지목한 실패 모드인데 pair는 그것을 담지 않는다.
- 어떤 세대가 active인지는 알아도 그 세대가 파괴적 rebuild를 끝까지 통과했는지는 journal만 안다.
- rollback 자리는 DB preimage가 없는 세대를 가리켰다. 새 manifest는 그 자리를 없앴다 — 되돌릴 수 없는 것을 되돌릴 수
  있는 것처럼 적지 않는다.

## 결정

- **두 runner의 attested input을 pair manifest에서 "고정된 runtime 세대 manifest + 재구축 journal" 두 문서로 바꾼다.** pair
  manifest는 이 경계에서 퇴역한다.
- **세대에 든 runtime 전부를 실측으로 대조하고, 두 문서가 같은 재구축의 앞뒤임을 확인한다.** 대조하는 runtime을 다섯에서
  일곱으로 늘려 image를 모두 실측하고, journal이 완결됐으며 그 후보가 manifest의 active 세대와 전체로 같은지를 본다. Map
  schema head는 문서끼리만 비교하지 않고 runner가 재는 실제 migration head와도 대조한다.
- **v4를 받아 통과시키는 호환 경로를 만들지 않는다.** 옛 계약으로 만든 증거 archive는 지우거나 고쳐 쓰지 않고 그 시절
  계약으로 그대로 검사한다.

## 검토한 대안과 트레이드오프

별도 대안 절은 없고, 원문의 근거가 다음 비교를 적는다.

- **v4 유지** — 일곱 runtime을 한 세대로 고정하는 것은 다섯만 고정하는 것보다 엄격히 강하고, schema head와 pinset 결박도
  순증이다. 정확성이 첫째라 바꿨다.
- **v4와 새 문서를 함께 받기** — 어느 쪽이 정본인지가 실행 시점 환경변수에 따라 갈린다. 단일 정본을 위해 호환 경로를 두지
  않았다.
- **pair manifest에 OpenAPI digest를 더하기** — [종전 ADR-079](../archive/adr-079-openapi-digest-not-pinned-in-compatible-pair.md)가 기각한 안이고 그 판단(OpenAPI 결박은 receipt·contract 계층이
  소유한다)은 유지한다. 이 결정은 그 필드를 되살리지 않고 manifest 계보 자체를 바꾼다.

## 결과

- 저장소 쪽 계약(runner·검증 모듈·runbook)은 결정일에 끝났다. n150의 data-dependent 실행은 새 두 문서가 있어야 하고, 그
  문서는 파괴적 rebuild transaction이 처음 만든다.
- 이전 v4 후보 archive는 이력으로 불변이다 — 현행 계약이 바뀌었다고 과거 증거의 모양을 고쳐 쓰지 않는다.
- ADR-102가 이 결정을 대체했다. 배포가 DB를 보존하는 migration 전진으로 바뀌면서 C7 attestation 체인 자체를 걷어냈다.
