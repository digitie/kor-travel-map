# ADR-072: Weather bitemporal 사실과 current summary

- 상태: superseded by ADR-104, ADR-105
- 날짜: 2026-07-18
- 결정자: 사용자 + Codex
- 관계: ADR-104, ADR-105
- 설계 문서: [Weather bitemporal 사실과 current summary — 설계 문서](../archive/adr-072-weather-bitemporal.md) — 세부
  스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

weather 행은 발표·유효·관측·수집 시각을 nullable tuple로 섞었고 semantic UNIQUE, source FK, 기간 순서 제약이 불완전했다.
최신 카드와 범위 조회는 원본 이력을 행마다 다시 조회했다.

## 결정

- **weather 사실은 대상 시각과 시스템이 알게 된 시각의 두 시간 축으로 저장한다.** provider 고유의 발표·유효·관측 시각은
  typed로 보존한다.
- **최신 weather·price 카드는 원본 이력과 분리한, 원본에서 다시 만들 수 있는 current summary로 제공한다.**

## 검토한 대안과 트레이드오프

별도 대안 절은 없다. 첫 단계에서 알게 된 시각별 정정 이력을 모두 보존하는 fact-history 전환을 견주었으나, 정정 시점을
재현할 소비자도 전환도 없던 때라 변경 범위만 커진다고 보고 semantic tuple마다 현재 행 하나를 두는 단계를 먼저 했다.
감수한 것: 기존 nullable 시간 tuple을 정규화하고 writer와 UNIQUE를 함께 전환해야 한다.

## 결과

- 당시 좋아진 것: 시점별 예보 재현, semantic 중복 제거, 원천 계보가 한 모델로 모인다.
- 대체: Map은 KMA를 적재하지 않고(ADR-104) weather feature·날씨 notice 기능·데이터·전용 스키마를 지웠다(ADR-105).
  weather fact 표와 weather current summary는 지워졌다. price 쪽 fact·summary 결정은 종전 ADR-089
  ([current-summary-fact-reference-and-rebuild-receipt.md](../architecture/current-summary-fact-reference-and-rebuild-receipt.md))가
  이어받았다. 날씨 정본은 kor-travel-weather다.
