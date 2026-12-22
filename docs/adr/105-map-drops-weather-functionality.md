# ADR-105: Map에서 날씨 feature와 날씨 notice 기능을 지운다 — 정의는 남긴다

- 상태: accepted
- 날짜: 2026-10-01
- 결정자: 소유자
- 관계: ADR-088, ADR-102, ADR-104, ADR-114
- 설계 문서: 없음. `docs/architecture/weather-functionality-removal.md`는 2026-12-22에 지웠다(원문은 git 이력). 계속 지킬 결정은
  아래 "계속 지킬 세부 결정"에 옮겼고 번호는 그 문서의 것이다.

## 맥락

ADR-104로 Map은 KMA를 적재하지 않게 됐지만, Map에는 다른 출처(AirKorea 대기질·휴게소 기상·산악기상·산불위험예보)의 weather
feature와 KMA 기상특보 notice, 그것을 담는 날씨 전용 스키마·REST 경로·UI가 남아 있었다. 날씨의 정본은 kor-travel-weather이고
PinVi는 이미 Map의 날씨 경로를 부르지 않았다. 소유자는 Map에서 날씨 feature와 날씨 notice 기능, 그 데이터와 스키마를 지우되
Feature 정의는 남기라고 결정했다. notice 가운데 지우는 것은 날씨 출처뿐이다.

## 결정

- **날씨는 Map DB의 Feature가 아니다.** weather kind feature의 모든 출처와 날씨 출처 notice의 적재 경로·Dagster 정의·변환·REST
  경로와 응답 필드·큐 경로·UI를 지운다. 비-날씨 notice와 notice 공용 스키마는 그대로다. 뒤에 ADR-114가 weather의 현재·예보
  상태를 Map에 다시 들였지만 DB 스키마가 아니라 메모리 DB에 두므로, Map DB의 날씨 Feature 경로는 지운 그대로다.
- **정의는 남긴다.** weather를 포함한 kind·category 열거, DTO·타입, category 정의, Feature id 생성 함수, marker 카탈로그, DB의
  kind 허용값은 지우지 않는다. 열거값을 지우는 것 자체가 스키마 변경이기 때문이다.
- **데이터와 날씨 전용 스키마를 지우고, 백업하지 않는다.** 대상은 이름이 아니라 정체성(weather를 내는 dataset, 또는 KMA
  provider의 notice)으로 고른다. 날씨 전용 표·함수·인덱스를 걷고 대상 dataset의 operation을 끄고 비활성화한다. 카탈로그 행과
  append-only 이력은 참조 때문에 남긴다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 범위는 소유자 결정이 정했다 — 날씨 출처 notice만 지우고 notice kind와 비-날씨 notice는 남기며, 정의는
남긴다.

- 감수한 것 — 삭제 migration에는 배포 전 백업 단계가 없어 지운 데이터는 되돌릴 수 없다(정기 백업은 이 결정과 무관하다).
  결정 당시 prod에는 지울 날씨 Feature 행이 없었고, 실제로 지워진 것은 매분 날씨 요약 schedule의 기록과 카탈로그 상태였다.
  공개 계약에서 날씨 선택 필드가 빠져 PinVi는 다음 짝에서 계약 스냅샷을 다시 떠야 했다.

## 결과

- 좋아지는 것: Map DB에서 날씨의 저장·적재·서빙이 사라지고, 매분 날씨 요약을 다시 계산하던 schedule도 사라진다. 재도입은
  이름이 아니라 kind·provider 정체성과 효과에 결박한 시험이 막고, ADR-114의 메모리 DB 표면 하나만 예외다.
- 감수하는 것: 지운 데이터와 날씨 전용 스키마는 백업 없이 사라졌다.
- 되돌리려면: 지운 데이터는 되돌릴 수 없다. 정의가 남아 있어 날씨를 다시 들일 때 kind·id 체계를 새로 만들 필요는 없다 —
  ADR-114가 그 정의로 메모리 DB 경로를 들였다.

## 계속 지킬 세부 결정

설계 문서를 지우면서 옮겼다(2026-12-22). 코드와 문서가 인용하는 `ADR-105 결정 N`은 이 번호다.

- **결정 2 — 남는 notice.** 산림청 산사태 예보는 날씨 출처가 아니므로 남는다. notice 공용 스키마(`feature.feature_notices`,
  `provider_sync.notice_*`)도 남는다. 교통 돌발 notice는 이 결정이 남겼으나 뒤에 ADR-114 결정 7과 ADR-138이 걷었다.
- **결정 3 — 남는 정의.** kind·category enum(`weather` 포함), `WeatherValue`와 그 enum, category 정의, `make_feature_id`, marker 카탈로그,
  DB의 kind 허용값이다. `WeatherValue`의 뜻은 [weather-feature-normalization.md](../etl/weather-feature-normalization.md)에 있다.
- **결정 4 — 지울 대상은 정체성으로 고른다.** migration `402_remove_map_weather_data`는 `capabilities.produces`에 `weather`가 있거나
  notice이면서 provider가 `python-kma-api`인 dataset을 고른다. 남는 데이터의 계보를 끊게 되면 중단한다. 카탈로그 행과 append-only
  이력은 남긴다.
- **결정 5 — 재도입 방지 시험**은 이름이 아니라 kind·provider 정체성과 효과(client import, 적재 함수 호출)에 결박한다. Dagster, API, 관리 화면,
  migration, 카탈로그에 하나씩 있다.
- **동결 계약은 고치지 않는다.** `contracts/vnext/target-*-v1.*`는 rev 300 당시의 기록이라 지운 weather 표를 계속 선언한다. 현재 스키마의
  정본은 alembic head다. `_frozen_h35_*` 함수의 KMA 문구도 해시로 고정한 과거 replay라 남긴다.
