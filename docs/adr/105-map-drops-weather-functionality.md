# ADR-105: Map에서 날씨 feature와 날씨 notice 기능을 지운다 — 정의는 남긴다

- 상태: accepted
- 날짜: 2026-10-01
- 결정자: 소유자
- 관계: ADR-088, ADR-089, ADR-102, ADR-104, ADR-114
- 설계 문서: [Map의 날씨 기능 제거 — 설계 문서](../architecture/weather-functionality-removal.md) — 세부 스펙·구현 기록의 정본.
  이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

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
