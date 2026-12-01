# 공개 Weather API와 3년 이력 보존

> 이 문서는 종전 **ADR-062**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-062 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 이 문서는 옮긴 날 기준 기록이며 더 고치지 않는다 — 규칙·스펙의 현행 정본은 [rest-api.md](../architecture/rest-api.md)이고 변경도 거기에 쓴다.

- 상태: superseded by ADR-104/105 (2026-10-01 — Map에서 날씨 기능 제거)
- 날짜: 2026-07-09
- 결정자: user + codex
- 관련: ADR-072 — bitemporal 시간 의미·무결성·batch/current projection

> **superseded (2026-10-01, ADR-104/105)**: Map은 KMA를 적재하지 않고(ADR-104) weather feature·날씨 notice
> 기능·데이터·전용 스키마를 지웠다(ADR-105, migration `402`). 이 ADR이 정한 공개 weather API(`/v1/features/weather/*`)와 3년 보존은 더 이상 Map에 없다 —
> 날씨 정본은 kor-travel-weather다. 아래 본문은 당시 결정 기록으로 남긴다.

## 컨텍스트

외부 시스템은 kor-travel-map REST API를 통해 현재 날씨뿐 아니라 단기/중기 예보,
과거 발표 예보, 기상특보 이력을 조회해야 한다. 같은 `valid_at`에 대해 현재 발표와
3시간 전/1일 전 발표를 비교하려면 `issued_at`별 예보 snapshot이 삭제되지 않아야 한다.

기존 문서에는 `weather_values` 30일 보존이 남아 있었고, `/features/{feature_id}/weather`
카드 API는 최신값 요약이라 외부 시스템의 timeline 비교에 충분하지 않았다.

## 결정

1. `feature.feature_weather_values`는 기본 3년 보존으로 운영한다.
2. 예보/관측값은 `issued_at`, `valid_at`, `observed_at`을 보존한 timeline row로 공개한다.
3. 외부 시스템용 공개 API는 별도 `/v1/weather/*`가 아니라 feature API 하위에 둔다.
   - 좌표 기준 forecast: `GET /v1/features/weather/forecast`
   - feature 기준 forecast: `GET /v1/features/{feature_id}/weather/forecast`
   - KMA 기상특보 이력: `GET /v1/features/weather/alerts`
4. KMA 중기예보(`forecast_style=mid`)는 weather forecast timeline의 1차 공개 대상에 포함한다.
5. KMA 기상특보 이력은 별도 alert table을 만들지 않고 `provider_sync.source_records`
   이력을 공개 projection으로 조회한다.
6. 지도 weather marker는 zoom 14 이상 개별 feature marker에서 예보 보유 weather feature도
   라벨을 표시한다.

## 근거

- 기존 `WeatherValue` identity가 `issued_at + valid_at + metric_key`를 포함하므로,
  발표 시점이 다른 예보 snapshot을 새 테이블 없이 보존할 수 있다.
- 외부 시스템은 feature_id를 모를 수 있으므로 좌표 기반 nearest weather anchor 조회가 필요하다.
- source_record는 payload hash 기반 이력 구조라 기상특보 재발표/등급 변경 이력에 적합하다.

## 결과

- `weather_values` 30일 purge 문서 정책은 폐기한다.
- 3년 범위 조회를 위한 보조 인덱스를 추가한다.
- 기존 `/v1/features/{feature_id}/weather` 카드 API는 호환성을 위해 유지한다.
- weather는 독립 리소스가 아니라 feature의 공용 속성/시계열로 다루므로, 공개 REST 표면도
  `/v1/features` 아래에서 관리한다.
- 3년을 넘는 장기 기후 분석은 본 API의 1차 범위가 아니다.

## 개정 (2026-07-18, ADR-072)

3년 보존과 feature 하위 공개 weather 표면은 유지한다. `issued_at`/`valid_at`/`observed_at`
나열만으로 시간 의미를 정의하던 부분은 ADR-072의 `target_at`/`known_at` bitemporal 계약으로
확장하며, 공개 원문 payload 대신 typed projection을 사용한다.
