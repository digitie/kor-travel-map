# ADR-045: kor-travel-map은 Docker 독립 프로그램으로 운영하고 외부 경계는 OpenAPI

- 상태: accepted
- 날짜: 2026-06-01
- 결정자: 사용자
- 관계: ADR-011, ADR-020, ADR-055, ADR-103
- 설계 문서: [Docker 독립 프로그램과 OpenAPI 경계 — 설계 문서](../architecture/standalone-program-openapi-boundary.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 코드·문서의 `ADR-045 D-N` 번호는
  [adr045-open-decisions.md](../adr045-open-decisions.md)의 번호다. 기존 설계 문서:
  [adr045-standalone-plan.md](../adr045-standalone-plan.md)(실행 계획).

## 맥락

초기 v2 설계는 kor-travel-map을 외부 소비자가 같은 Python process에서 import하는 하부 라이브러리로 정의했다. 그런데 admin
기능의 범위가 feature 전체 운영, provider 강제 적재, 중복·결측 검토, offline upload, Dagster 기반 업데이트 큐까지 커지면서
요구가 바뀌었다 — Docker에서 도는 독자 프로그램이어야 하고, DB는 공유 DB가 아니라 Map이 소유하며, Dagster도 프로그램 안에
두고, 외부 소비자와는 OpenAPI 기반 HTTP로만 통신한다.

## 결정

- **kor-travel-map은 Docker로 실행하는 독립 프로그램이다.** 한 배포 묶음 안에 API, admin UI, Dagster, DB, (선택) 객체
  저장소를 논리 서비스로 둔다. DB는 소비자와 공유하지 않고 Map이 소유한다 — n150 prod에서는 Manager 공용 instance 안의
  전용 DATABASE다(ADR-103).
- **외부 경계는 OpenAPI(HTTP) 하나다.** 외부 소비자는 Map 라이브러리를 import하지 않고 Map DB에도 직접 연결하지 않는다.
  `feature_id`는 외부 참조 값으로 내보내고, 그 값을 저장하거나 FK로 다루는 일은 소비자 책임이다.
- **Dagster의 asset·job·schedule은 Map 프로그램이 소유한다.** Dagster는 feature 갱신을 수행하는 내부 실행 엔진이다 — 정기
  적재·feature 갱신·정합성 검사를 실행하고, 즉시 실행이든 큐잉이든 실행 요청은 OpenAPI로 받는다.

## 검토한 대안과 트레이드오프

- **소비자 process 안의 라이브러리 + 공유 DB(초기 v2 설계)** — admin·운영 기능이 커지면 배포·장애 격리·DB 소유권이
  흐려진다. 버렸다. 그 대신 HTTP 경계가 생겨 직렬화·네트워크 비용과 장애 지점이 느는 것을 감수한다.

## 결과

- 좋아지는 것: 배포·DB migration·provider key·Dagster schedule을 외부와 독립해 운영한다. 소비자는 HTTP/OpenAPI client만
  알면 되므로 언어·process·DB 경계가 분명하다. admin UI와 외부 소비자가 같은 OpenAPI 계약을 공유해 schema drift가 준다.
- 감수하는 것: OpenAPI versioning, client 생성, 하위 호환을 관리해야 한다. Docker Compose, Dagster metadata DB, migration
  순서까지 Map이 운영한다.
- 되돌리려면: 기록 없음.
