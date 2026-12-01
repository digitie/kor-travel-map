# ADR-092 — 큐레이션 membership과 자동 후보를 분리해 단일 쓰기 정본으로 만든다

- 상태: accepted
- 날짜: 2026-08-11
- 결정자: human + Codex
- 관계: ADR-063, ADR-069, ADR-071, ADR-111, ADR-115, ADR-117
- 설계 문서: [큐레이션 membership과 자동 후보 — 설계 문서](../architecture/curation-membership-and-candidates.md) — 세부 스펙·
  구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [큐레이션 계약](../curated-features.md)(현행 계약),
  [T-VN-40 큐레이션 단일 writer 상세 설계](../reports/t-vn-40-curation-write-model-detailed-design-2026-08-11.md)

## 맥락

legacy 큐레이션 overlay 표 하나가 source rule이 만든 자동 후보, 운영자 선별 상태, 공개 테마 membership, legacy REST
projection을 한 행에 함께 보관했다. 한편 ADR-063이 도입한 collection과 item은 공식·수동 collection과 item을 보관한다.
전환기의 양방향 trigger가 두 모델을 동기화했지만, 운영자가 소유하는 공개 membership의 정본이 어느 쪽인지와 자동 후보가
공개 대상인지를 하나로 정의하지 못했다.

이 상태에서는 source rule refresh, 관리자 선별, collection import, Feature merge, Dagster refresh가 서로 다른 relation을
갱신한 뒤 의미 보존을 trigger에 맡긴다. 후보는 공개 collection item이 아니어도 되는데 overlay의 상태값으로 함께 취급됐다.

## 결정

- **소비자용 큐레이션 membership의 정본은 collection과 item 하나다.** 공개 Feature aggregate의 큐레이션 목록, 공개 큐레이션
  API, 관리자 collection 관리, PinVi는 이 둘만 읽는다.
- **자동 source rule의 결과는 별도 후보 relation에 두고, 공개 membership으로 자동 승격하지 않는다.** 운영자 또는 명시적
  import command가 collection과 item을 고른 경우에만 정본 item이 생긴다. 원천이 사라지거나 rule에서 빠지는 것은 후보의
  관측일 뿐, 운영자 판단과 기존 item을 지우거나 비공개로 바꾸지 않는다 — 공개 membership의 수명은 collection/item 정책이
  소유한다.
- **쓰기는 이름 붙은 command로만 한다.** 후보 refresh, 승격·거절, collection import와 수동 item 변경, merge에 따른 대상
  이동은 각각 정해진 repository/DB command만 수행하고, runtime의 raw DML은 후보 lifecycle과 collection membership에 허용하지
  않는다. writer 사이의 잠금 순서도 이 계약의 일부로 고정하며 교착 재시도는 그 순서를 대신하지 않는다 — 대량 writer가
  Feature마다 잡던 advisory fence는 ADR-111이 전역 gate 하나로 바꿨고, 큐레이션 import와 item 명령은 그 순서의 맨 앞에서
  protocol gate를 배타로 잡는다(ADR-117).

## 검토한 대안과 트레이드오프

별도 대안 절은 없고, 원문의 근거가 다음 비교를 적는다.

- **후보와 공식 membership을 하나의 상태 enum으로 표현** — 둘은 lifecycle·공개 의미·writer가 달라 상태 전이와 권한이 섞인다.
  기각.
- **두 모델을 trigger 동기화로 유지** — 두 정본의 drift를 사후에 복구하게 된다. 한 정본에서만 쓰게 하는 쪽을 골랐다.
- **소비자용 모델을 새로 만들기** — collection/item이 이미 공식 source identity와 운영자 결정을 보존하므로 필요 없다.
- **source rule이 공개 선택까지 결정** — 후보를 명시적 command로 승격해야 rule의 점수와 공개 선택을 독립적으로 감사할 수
  있다. 기각.

## 결과

- 좋아지는 것: 공개 API와 PinVi는 후보·거절 데이터를 우연히 노출하지 않고 정본 membership만 본다. 관리자는 후보 검토와
  collection 편집을 분리한 화면과 감사 기록을 가질 수 있다. merge와 provider refresh가 어떤 relation의 행을 공개로 만들 수
  있는지 분명해진다.
- 감수하는 것: source rule refresh, 관리자 UI/API, Dagster asset, merge, OpenAPI와 PinVi, live fixture를 함께 전환해야 하고
  전환 단계들을 독립 PR로 나눠 병합할 수 없다. 기존 rule과 legacy 행은 migration preflight와 checksum 대조가 필요하다.
- 되돌리려면: legacy overlay는 redirect·dual-write·trigger shim·읽기 호환 view 없이 같은 release에서 물리 제거한다. 원문이
  허용한 rollback은 옛 binary와 새 데이터를 섞어 다시 띄우는 방식이 아니라 fresh clone/reload뿐이다.
