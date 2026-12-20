## 2026-12-21 — Map API 수집 지표와 경보 규칙 (T-509)

- [Prometheus 경보](prometheus-alerting.md) 여섯 개와 Common 재사용 워크플로를 추가했다. 기존 Bearer 인증을 유지하고 HTTP 오류율과 DB 풀 대기·초과 연결 경보를 실제 노출 라벨 및 버킷과 대조했다.
- WSL에서 Common 정적 검사, Prometheus 2.53.1 규칙 검사와 판정 시험, API 지표 시험을 통과했다.
- 다음: Manager 담당자가 배포한 커밋과 인증 방식, 작업자 수, 수집 성공을 확인한 뒤 경보 사본을 반영한다.
