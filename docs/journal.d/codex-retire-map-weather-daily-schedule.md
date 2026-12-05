## 2026-12-05 — Map 세 구간 날씨 요약 수집 종료

- n150 PinVi `68806db0`에서 Weather 직결 조회로 지난 날짜 세 구간 요약을 반환했다. 같은 운영 검증에서 Map GET은 1건이며 `daily_summaries` 요청과 `sections` 생략은 0건이었다. Map batch도 1건 성공했다.
- `weather_state_daily_summaries` job과 schedule을 Dagster 등록 및 기본값에서 제거했다. 배포 후 해당 schedule과 job이 목록에 없는지 확인한 뒤 Valkey 키 정리와 읽기 계약 변경을 진행한다. 기존 데이터 읽기 호환성 테스트는 유지한다.
