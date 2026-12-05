## 2026-12-05 — Map 세 구간 날씨 요약 수집 종료

- n150 PinVi `68806db0`에서 Weather 직결 조회로 지난 날짜 세 구간 요약을 반환했다. 같은 운영 검증에서 Map GET은 1건이며 `daily_summaries` 요청과 `sections` 생략은 0건이었다. Map batch도 1건 성공했다.
- `weather_state_daily_summaries` job과 schedule을 Dagster 등록 및 기본값에서 제거했다. 배포 후 해당 schedule과 job이 목록에 없는지 확인한 뒤 Valkey 키 정리와 읽기 계약 변경을 진행한다. 기존 데이터 읽기 호환성 테스트는 유지한다.

### 첫 배포

1. 기존 코드에서 `weather_state_daily_summaries_schedule`의 상태를 기록하고 Dagster에서 이 스케줄 하나를 STOPPED로 전환한다. 회전 스냅샷이 이 상태를 담도록 한 뒤 일반 freeze를 시작한다.
2. `QUEUED`, `NOT_STARTED`, `STARTING`, `STARTED`, `MANAGED`, `CANCELING`인 실행이 모두 끝난 뒤 코드 서버를 교체한다. 주유소 전량 적재도 완료될 때까지 기다린다.
3. 새 code location에서 퇴역 job과 schedule이 조회되지 않고 나머지 스케줄과 센서가 복원됐는지 확인한다. 이전 이미지로 되돌릴 경우 첫 단계에 기록한 요약 스케줄 상태도 복원한다.
