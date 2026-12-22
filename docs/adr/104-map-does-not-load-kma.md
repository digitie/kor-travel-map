# ADR-104: Map은 KMA(기상청)를 적재하지 않는다 — KMA는 kor-travel-weather가 소유한다

- 상태: accepted
- 날짜: 2026-10-01
- 결정자: 소유자
- 관계: ADR-045, ADR-088, ADR-102, ADR-105
- 설계 문서: 없음. `docs/etl/kma-load-removal.md`는 2026-12-22에 지웠다(원문은 git 이력). 계속 지킬 결정은 아래 "계속 지킬 세부 결정"에
  옮겼고 번호는 그 문서의 것이다.

## 맥락

Map과 kor-travel-weather는 data.go.kr 서비스 키를 함께 쓰고, 한도는 서비스가 아니라 오퍼레이션마다 걸린다. weather는 KMA
단기·초단기·중기 예보와 특보를 자기 Dagster에서 적재한다.

Map은 그 전부터 KMA 자동 적재를 코드 목록으로만 끄고 있었다. 그 장치는 의도적으로 능력을 남겨서, Dagster UI 실행·백필,
dataset 범위 큐 요청, 운영 검증 요청은 그대로 KMA를 불렀다. DB 카탈로그도 KMA 갱신 operation을 켜 둔 채라 운영 화면이
갱신 능력을 보였다.

## 결정

- **KMA는 kor-travel-weather가 소유하고, Map은 KMA를 부르지 않는다.**
- **끄지 않고 능력째 없앤다.** Map의 KMA 적재 정의(Dagster 정의·큐 경로·handler 등록)를 지우고, DB 카탈로그의 KMA 적재
  operation을 이름이 아니라 provider 정체성으로 골라 끈다. API·UI의 실행 경로가 모두 operation의 켜짐 여부로 이어지므로
  수동 실행·백필·큐 요청 어느 길로도 KMA에 닿지 않는다. 카탈로그 행은 이력이 참조하므로 지우지 않는다.

## 검토한 대안과 트레이드오프

- **코드 목록으로 끄고 능력은 남긴다(종전)** — 수동 실행·백필·큐 요청·운영 검증 요청이 여전히 KMA를 불렀고, 카탈로그가
  갱신 능력을 냈다. 버렸다.
- 감수한 것 — 이미 적재된 KMA 데이터는 더는 갱신되지 않는다(결정 당시 prod에는 KMA feature·sync state가 없어 잃는 갱신이
  없었다). KMA 쓰기 시나리오를 쓰던 운영 검증 러너는 요청 단계에서 거부된다.

## 결과

- 좋아지는 것: Map의 KMA upstream 호출이 0이 되고, 키의 KMA 오퍼레이션 한도를 weather가 전부 쓴다. 재도입은 이름이 아니라
  provider 정체성과 효과(KMA client import·KMA 서비스 호출)에 결박한 시험이 막는다.
- 감수하는 것: Map은 KMA 데이터를 스스로 갱신하지 못한다. 이 결정은 변환 계약과 기존 데이터의 읽기를 남겼지만, 이어서
  ADR-105가 그것까지 지웠다.
- 되돌리려면: 새 ADR과 새 migration으로 한다 — 카탈로그를 끈 migration은 forward-only다.

## 계속 지킬 세부 결정

설계 문서를 지우면서 옮겼다(2026-12-22). 코드와 문서가 인용하는 `ADR-104 결정 N`은 이 번호다.

- **결정 2 — 끌 대상은 이름이 아니라 정체성으로 고른다.** migration `401_retire_map_kma_refresh`는 provider가 `python-kma-api`인
  dataset의 `refresh`·`feature_load` operation을 모두 끄고, 켜진 행이 남으면 실패한다. API 요청, 운영 화면, 업로드 후보가 모두
  operation의 켜짐 여부로 이어지므로 이것이 실행 경로를 닫는다.
- **결정 3 — 카탈로그 행은 지우지 않는다.** operation·scope·dataset 행을 import job, 갱신 요청, sync state가 FK로 가리킨다.
- **결정 5 — 재도입 방지 시험은 정체성과 효과에 결박한다.** `packages/kor-travel-map-dagster/tests/test_map_dagster_has_no_weather.py`가
  시드 카탈로그에서 KMA 소유 operation key를 유도해 Dagster 정의·handler·큐가 받지 않는지 보고, 런타임 소스가 KMA client나
  KMA 서비스 경로를 쓰지 않는지 본다. head DB의 켜진 KMA operation이 0인 것은 `tests/integration/test_provider_catalog.py`가 본다.
