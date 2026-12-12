## 2026-12-12 — T-WEATHER-FORECAST-EXPIRY-GUARD: 거부된 예보 전량이 만료된 세대를 59시간 서비스하던 실패 모드 닫기(PR #PRNUM)

- 원인(조사, 읽기 전용): 2026-12-09 → 12-12 Map이 예보 시각이 다 지난 weather 예보 세대를 약 59시간 서비스했다. 24시간
  주기 전량이 거부 기준(초단기 80%·하한 500, 단기 65%·하한 250 × 최근 6번 최대)에 걸리면 `full_synced_at`이 전진하지 않아
  매 tick이 다시 전량 → 거부였고 증분도 멈췄다. weather export는 24시간 넘게 묵은 위치를 빼므로 weather가 느린 동안 전량은
  정상적으로 줄어든다. 12-12 n150 읽기 전용 실측: 회복 뒤 초단기 `recent_counts` 1168~1453·단기 924~1353, 지금 세대는 증분.
- 고침(`etl/weather-forecast-incremental-ingest.md` 결정 11): (a) 거부 기준 = 최근 최대 × 서비스 세대 유효 몫
  (`effective_shrink_baseline` — 미래 시각이 남은 위치 / 개수, `max_age` 넘으면 0). 신선하면 그대로라 보호 의도 유지, 다
  만료면 절대 하한만. (b) 거부된 예보 전량은 `…:{ds}:full_refused`(TTL 6시간) 표지 — `forecast_sync_plan`이 주기 전량만
  `full_backoff`로 미루고 증분을 잇는다. (c) 만료된 세대 서비스·유효 위치 절대 하한 아래는 `served_alert_reason`과 함께
  `stale_alert` → 재시도 없는 run 실패(빨강), 거부 기준 아래·하한 위는 metadata·오류 로그만.
- 시험: 12-09→12-12 시나리오(감속 전량 거부 + 증분 지속, 만료 세대 뒤 축소 전량 수락, 절반 만료 기준 축소, max_age 초과,
  0건 거부·만료 경보·빈 증분, 재시도 간격 뒤 회복), 계획 backoff, 순수 판정, 실제 Valkey(몫·표지 왕복·고아 정리 무관).
- 다음: 리뷰 2인 → 머지 → n150 배포 뒤 예보 run metadata의 `served_valid_ratio`·`effective_baseline` 확인.
