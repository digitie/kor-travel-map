# ADR-103: n150 prod에서 Map DB는 공용 PostgreSQL instance 안의 전용 DATABASE다 (ADR-045 개정)

- 상태: accepted
- 날짜: 2026-09-28
- 결정자: 기록 없음
- 관계: ADR-045, ADR-118, kor-travel-docker-manager ADR-53
- 설계 문서: [공용 PostgreSQL instance 안의 Map DB — 설계 문서](../architecture/map-db-on-shared-postgres-instance.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

n150 prod에서 Map의 두 DB(애플리케이션·Dagster metadata)와 Map role 가족이 Manager의 공용 PostgreSQL instance로 옮겨 갔다
(정본 Manager ADR-53). ADR-045 결정 1의 "독립 PostGIS DB"와 AGENTS.md의 "공유 DB 아님"을 이에 맞게 개정한다.

## 결정

- **prod에서 Map DB는 공용 instance 안의 전용 DATABASE다.** standalone compose와 격리 하네스는 자기 postgres를 그대로 쓴다.
- **경계는 그대로다.** 외부 소비자는 OpenAPI로만 닿고, 다른 프로젝트 role은 Map DB에 CONNECT할 수 없다(Manager가 막는다).
- **순서가 digest·잠금·Python 비교에 들어가는 text 키는 C collation으로 고정한다.** prod 기본 collation이 glibc 로캘이기
  때문이다. CI 통합 시험은 공용 instance와 같은 이미지에서 돈다(lane 구성은 ADR-118).

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 받아들인 위험 — PostgreSQL·PostGIS 버전 하향과 musl → glibc, 공용 instance 장애와의 결합, fresh
재구축으로 잃은 ops·감사 이력과 일부 잔여 행, bootstrap 동안 호스트 프로세스 표에 보이는 instance 관리자 비밀번호(후속).

## 결과

- 좋아지는 것: 이 ADR에는 기록이 없다(이전의 이유는 Manager ADR-53). Map의 bootstrap 스크립트와 외부 경계는 바뀌지 않는다.
- 감수하는 것: Map DB의 가용성과 버전이 공용 instance를 따르고, 순서에 기대는 text 키마다 collation을 명시해야 한다(회귀
  탐지 시험이 지킨다).
- 되돌리려면: 절차 기록은 없다. 운영 스크립트는 instance 이름·port를 적지 않고 API 컨테이너의 DSN에서 DB를 유도하며, 검증
  러너는 이동·롤백 직후 옛 사본을 고치지 않도록 그 DSN과 대조한다.
