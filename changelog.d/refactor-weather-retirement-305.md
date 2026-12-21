## 2026-12-21 — Map의 Weather 중계 종료

- **REMOVED (API)** 서비스 전용 `/v1/service/weather/*` 조회 5개를 제거했다. 기존 호출자는 배포 전에 Weather 직접 조회로 전환해야 한다. 장소와 교통 조회, 사용자용 계약은 유지한다.
- **REMOVED (Dagster)** Weather 전용 일정과 작업 6개 및 Map의 Weather 인증 설정을 제거했다. 기존 정의를 내리기 전에 전용 일정을 정지하고 실행을 비워야 한다.
