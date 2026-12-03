# ADR-011: 작업 큐는 `import_jobs` 영속화 + advisory lock + SKIP LOCKED

- 상태: accepted
- 날짜: 2026-05-24
- 결정자: 사용자 + Claude
- 관계: ADR-045
- 설계 문서: [작업 큐(`import_jobs`) — 설계 문서](../architecture/import-jobs-queue.md) — 세부 스펙·구현 기록의 정본.
  이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [dagster-boundary.md](../architecture/dagster-boundary.md)(이 큐와 Dagster의 관계),
  [data-model.md](../architecture/data-model.md)(표 정의).

## 맥락

ETL 적재 작업의 상태를 메모리에만 두면 프로세스가 다시 뜰 때 진행 상황을 잃는다. 스펙(SPEC V8)은 적재 작업 표를 표준으로
두었고, kor-travel-geo가 같은 방식을 운영에서 검증했다 — 이 결정은 그 저장소의 같은 결정을 따른 것이다.

## 결정

- **적재 작업의 상태는 메모리가 아니라 Map DB의 영속 표 `import_jobs`에 둔다.** 이 표가 1차 영속 큐다 — Map이 소유한
  Dagster sensor가 이 표를 폴링해 작업을 가져간다(ADR-045).
- **여러 워커는 PostgreSQL advisory lock과 행 잠금 건너뛰기(SKIP LOCKED)로 직렬화한다.** 같은 작업을 두 워커가 가져가지
  않는다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 기록된 것은 둘이다.

- 메모리에만 두는 방식은 재시작 때 진행 상황을 잃는다 — 이 결정의 출발점이다.
- Dagster도 자체 내부 큐를 가질 수 있지만, 그것이 아니라 이 표를 1차 영속 큐로 둔다.

## 결과

- 좋아지는 것: 프로세스가 다시 떠도 작업 상태가 남고, 중복 실행을 막는다.
- 감수하는 것: 다시 뜰 때 실행 중으로 남아 있던 작업은 이어 가지 않는다 — heartbeat가 끊긴 것으로 보고 실패로 닫는다.
- 되돌리려면: 기록 없음. feature update 요청 큐가 이 표 위에 얹혀 있다(ADR-045).
