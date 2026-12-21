## 2026-12-21 — Map 교통 중계 종료

- **REMOVED (API)** `/v1/service/transport/*` 12경로와 운영자 휴게소 검토 경로를 종료한다. 소비자는 배포 전에 Transport 직접 조회를 검증해야 한다. 기존 일반 장소와 저장된 참조 ID는 보존한다.
- **REMOVED (ETL)** 교통 갱신과 Valkey 상태 작업을 종료한다. 단방향 migration 482 적용 전에 기존 교통 작업과 큐를 비운다. Map 기본 실행 일정은 31개다. ADR-138을 따른다.
