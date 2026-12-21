# weather 예보 거부 기준 운영 (Valkey 상태, 2026-12-12 개정 뒤)

> [ADR-137](../adr/137-map-retires-weather-relay.md) 이후 Weather 중계와 적재 절차는 과거 기록이다. 소비자 전환 전에는 배포하지 않는다. 교통 범위는 유지한다.

정본 결정은 [`docs/etl/weather-forecast-incremental-ingest.md`](../etl/weather-forecast-incremental-ingest.md) 결정 11,
거부 기준(D4)은 [`docs/architecture/weather-transport-valkey-state.md`](../architecture/weather-transport-valkey-state.md)다.
이 문서는 운영자가 run metadata를 읽고 무엇을 할지만 적는다.

## 1. run metadata 읽기 (예보 네 job: `weather_state_forecast_*`)

| 키 | 뜻 | 할 일 |
|---|---|---|
| `skipped=refused`, `effective_floor`, `served_valid_count_at_refusal` | 전량이 하한(`max(절대 하한, min(최근 최대 × 비율, 서비스 중 유효 위치 수))`) 아래라 거부. 다음 tick은 `full_backoff` 증분 | 한두 번은 정상(weather 감속). 이어지면 weather 예보 수집·export를 본다 |
| `sync_plan=full_backoff` | 주기 전량이 거부돼 증분만 잇는 중. 1시간 이상·증분 하나 이상 뒤 전량 재시도 | 없음(자동) |
| `served_forecast_expired=true` + run 실패 | 만료된 세대 서비스 중(유효 0곳 또는 `max_age` 초과) | weather가 멈췄는지 본다. 고쳐지면 다음 전량이 받아들여진다 |
| `served_alert_reason=served_forecast_below_min` + run 실패 | 유효 위치가 절대 하한 아래 | 위와 같다 |
| `served_forecast_coverage_low=true` (초록) | 유효 위치가 최근 최대 × 비율 아래, 하한 위 | 지켜본다 |
| `recent_fulls_below_ratio > 0` (초록, 경고 로그) | 거부 기준 창(최근 전량 6번)에 축소 전량이 남아 있다 | 아래 §2 |

## 2. 축소가 "새 정상"이 되는 것 — 창은 6번만 기억한다

서비스 세대가 만료돼 가는 동안은 비율 기준을 서비스 중 유효 위치 수까지만 요구하므로, 축소된 전량이 받아들여질 수 있다.
그 축소 전량은 `recent_counts`(전량 6번)에 들어간다. **큰 전량 여섯 개가 창에서 다 밀려나면 축소된 크기가 새 최대가 되고,
`recent_fulls_below_ratio`는 0이 된다.** 그 뒤로 원래 크기를 지키는 것은 데이터셋의 **절대 하한(`min_count`)뿐**이다
(초단기·현재 500, 단기 250, 외부 200, 중기 14 — `providers/kor_travel_weather_state.py`).

- `recent_fulls_below_ratio > 0`이 며칠 이어지면, 축소가 상류의 진짜 변화(위치 감소·provider 퇴역)인지 weather 쪽 결손인지
  판단한다. 결손이면 weather를 고친다 — Map 쪽에서 할 것은 없다(다음 정상 전량이 창의 최대를 되돌린다).
- 진짜 변화라 축소된 크기가 새 정상이면 그대로 둔다(창이 스스로 바뀐다). 절대 하한이 새 크기에 비해 너무 낮아졌는지 본다.

## 3. 예보 provider가 정말로 퇴역했을 때 (절대 하한이 코드에 고정)

절대 하한은 코드 상수다. 예를 들어 외부 예보(`weather.forecast_external`) 하한 200곳은 2026-12-12 운영 314~388곳의 약 2/3다.
provider 퇴역으로 전량이 하한 아래로 **정당하게** 줄면 매 전량이 거부되고, 증분이 지난 시각을 떼면서 세대가 비어 가며
`served_forecast_below_min`으로 빨개진다. 순서:

1. weather에서 퇴역이 의도된 것인지 확인한다(weather 저장소의 provider 설정·export 위치 수).
2. 당장은 해당 job을 run config `ops.<op>.config.allow_shrink: true`로 한 번 실행한다. 그 세대를 받아들이고 `recent_counts`를
   새 개수 하나로 다시 시작한다(`meta.guard_override=1`). 그 run은 하한 아래여도 빨갛게 되지 않는다.
3. **같은 날 코드도 고친다** — `kor_travel_weather_state.py`의 그 데이터셋 `ShrinkGuard(min_count=…)`를 새 규모의 약 2/3로
   내리고(근거 주석에 실측을 남긴다), 결정 11·D4 표·이 문서를 갱신한다. 고치지 않으면 다음 주기 전량부터 다시 거부되고,
   `served_forecast_below_min`이 이어진다(`allow_shrink`는 한 번만 넘긴다).
4. 데이터셋이 통째로 없어지면(외부 provider 전부 퇴역) 하한을 내리는 대신 job·schedule을 지우는 것을 검토한다
   (`weather-transport-valkey-state.md`의 데이터셋 퇴역 순서 — job·schedule을 먼저 지우고 배포한 뒤 키를 정리).
