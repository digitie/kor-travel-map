## 2026-12-12 — weather 예보: 거부된 전량이 만료된 예보를 계속 서비스하던 문제

- **FIXED (Dagster)** weather 예보 전량이 거부 기준에 걸려도 증분은 계속 받는다(전량은 1시간 이상 간격으로, 그 사이 증분을 하나 이상 받은 뒤 다시 시도). 지금
  서비스 중인 유효 위치보다 나빠지지 않는 전량은 거부하지 않아, 다 만료된 예보를 지키려고 새 전량을 거부하지 않는다.
- **CHANGED (Dagster)** 외부 예보(`weather.forecast_external`) 전량에 절대 하한 200곳 — 빈 전량을 받지 않는다.
- **ADDED (Dagster)** 예보 run metadata `served_valid_count`·`served_valid_ratio`·`served_forecast_expired`·
  `effective_floor` 등. 만료된 예보를 서비스 중이거나 유효 위치가 하한 아래면 run이 재시도 없이 실패한다.
