## 2026-12-12 — T-WEATHER-FORECAST-EXPIRY-GUARD 후속: 창 축소 표지·provider 퇴역 runbook(#1652 재리뷰 P2, PR #1653)

- (1) 축소 전량이 거부 기준 창(`recent_counts` 6번)에 남은 동안 예보 run metadata `recent_fulls_below_ratio`와 매 run 경고
  로그(초록). 창이 다 바뀌면 원래 크기는 절대 하한만 지킨다는 것을 결정 11·runbook에 적었다.
- (2) `docs/runbooks/weather-forecast-guard.md` 새로 — metadata 읽기, provider 정당한 퇴역 시 `allow_shrink` 한 번 + 같은 날
  `min_count` 코드 변경(외부 200곳 등 하드코딩).
- (3) `ForecastServedHealth.coverage_low`가 거부 판정과 같은 `ceil`을 쓴다.
- 다음: 리뷰 → 머지.
