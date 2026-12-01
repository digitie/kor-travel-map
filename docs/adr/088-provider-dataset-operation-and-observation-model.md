# ADR-088: DB 소유 dataset operation과 immutable observation head

- 상태: accepted
- 날짜: 2026-08-06
- 결정자: human, AI agent
- 관계: ADR-063, ADR-069, ADR-075
- 설계 문서: [provider dataset operation과 observation head — 설계 문서](../architecture/provider-dataset-operation-and-observation-model.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

ADR-069가 provider dataset을 DB 정본으로, source record를 immutable lineage로 정했지만 capability의 최소 모양, 빈 DB의
bootstrap, operation과 코드의 결박, 재관측 시각의 소유자는 충분히 고정하지 않았다. 그 상태에서 FK만 더하면 코드
catalog가 여전히 (provider, dataset) 쌍의 정본으로 남고, 같은 원문을 다시 관측할 때 immutable record를 UPDATE해야 하는
모순이 생긴다.

## 결정

- **실행할 수 있는 operation과 그 scope도 DB 카탈로그가 소유한다.** dataset 행은 identity·활성 상태·표시/원천 metadata와
  "무엇을 산출하는가"만 갖고, 실행은 operation 행과 scope 행으로 정규화한다. 실행 identity는 (dataset, scope, operation)
  세 값이며 sync 상태, job·요청의 member, offline upload가 그 행을 FK로 가리킨다. 코드 registry는 operation key에
  handler를 묶을 뿐 dataset·쌍·capability의 정본이 아니다. 카탈로그 행은 migration이 넣고(식별은 자연키 — [종전 ADR-096](../architecture/catalog-identity-natural-key.md)), 켜진
  operation 집합과 handler 집합이 정확히 같은지 검증한다.
- **비활성 dataset에는 쓰지 못하고, 그 판정은 DB가 한다.** 비활성 dataset을 가리키는 정본 child·membership의 쓰기와 소유
  이전을 공용 DB trigger가 거부하며 우회 경로를 두지 않는다.
- **원문 snapshot은 append-only이고, 재관측 시각과 현재 포인터는 head가 소유한다.** 같은 원문을 다시 관측해도 record를
  고치지 않고 head만 전진시킨다. 들어온 관측 시각이 head 승격의 권위 시간이라 낡은 관측은 head도 만료도 바꾸지 못한다.
  head는 entity마다 정확히 하나의 현재 record를 가리키도록 DB가 보장한다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 감수한 것은 다음과 같다.

- 호환 shim과 장기 이중 쓰기를 만들지 않는다 — legacy 열은 정상 read/write를 걷어낸 뒤 final-schema migration에서 물리
  삭제한다.
- 같은 scope 이름을 쓰는 실행은 sync 상태 한 행을 공유하므로 서로 직렬화해야 한다.

## 결과

- 좋아지는 것: DB를 조회하는 모든 UI·API·ETL 경로가 같은 dataset identity와 capability를 쓰고, 정규화되지 않은 코드
  catalog의 drift는 fail-closed 시험으로 드러난다. 원문 이력과 가변 신선도가 섞이지 않아 UPDATE 금지와 재관측이 함께
  성립한다.
- 감수하는 것: scope 이름은 코드나 env에서 만들 수 없다 — 외부 시스템용 고정 scope도 카탈로그 행으로 선언해야 제출된다.
  구현 범위가 넓어 migration이 여러 revision으로 나뉘었다.
- 되돌리려면: cutover 뒤의 rollback은 final-schema 재구축과 ETL 재실행뿐이다.
