# ADR-098: provider Feature identity는 `(dataset, kind, 자연키)`다 — source entity가 아니다

- 상태: accepted
- 날짜: 2026-09-09
- 결정자: human, AI agent
- 관계: ADR-009, ADR-068, ADR-083
- 설계 문서: [provider Feature identity — 설계 문서](../architecture/provider-feature-identity.md) — 세부 스펙·구현 기록의 정본.
  이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [T-VN-39 재키 설계 보고서](../reports/t-vn-39-rekey-design-2026-09-09.md)

## 맥락

ADR-068은 Feature 정본 PK를 UUID surrogate로 옮기면서 무엇이 그 UUID를 결정하는지는 정하지 않았다. source entity의
identity는 정했지만 그 entity와 Feature의 대응(1:1인지 N:1인지)은 어디에도 없었다.

PK를 legacy 업무키에서 UUID로 재키하는 시점에, provider 적재의 멱등을 지탱하던 유일한 축이 바로 그 업무키였다. writer는
호출마다 새 UUID 후보를 만들고, 생성 프로시저는 결정적 legacy ID의 충돌로 중복을 걸렀다. 재키 뒤에는 둘 중 하나가 반드시
일어난다 — legacy ID를 그대로 보내면 타입 오류이고, 새 UUID를 보내면 충돌이 영원히 걸리지 않아 적재마다 중복 Feature가
생긴다. 후자는 오류를 내지 않고 두 번째 적재에서야 드러난다. identity 해석의 재설계는 재키의 부수 효과가 아니라 본체다.

축을 두 번 틀렸고 두 번 다 실측이 잡았다. 먼저 원천 연결의 primary 연결을 축으로 삼았다가 통합 시험이 깨졌다 — legacy
ID가 법정동 코드와 분류를 해시에 넣어, 재분류나 행정구역 변경 때 새 Feature가 주조되고 같은 entity가 구·신 양쪽의 primary가
되는 실제 형태가 있었다. 다음에는 source entity 자체가 축이 아님이 드러났다 — 한 주유소의 제품별 entity 여럿이 같은 가격
Feature 하나에 누적되는 것처럼 entity → Feature는 정당하게 N:1이다.

## 결정

- **provider 원천에서 온 Feature의 identity는 (provider dataset, Feature kind, 자연키)가 결정한다.** legacy ID의 입력에서
  identity 입력이 아닌 법정동 코드와 분류만 뺀 것이다. source entity의 identity는 provenance 축으로 그대로 남고, 원천 연결은
  "이 Feature가 어떤 원천에서 왔는가"를 적는 N:M 관계라 identity 해석에 쓰지 않는다.
- **그 결박은 전용 claim 표가 물화한다.** claim이 Feature보다 먼저 서야 하므로 Feature 표로 가는 FK를 두지 않는다 — 수동
  경로의 identity claim과 같은 이유, 같은 모양이다.
- **legacy 결정적 ID(`f_*`)는 identity가 아니라 alias다.** 생성 함수는 그대로지만 그 산출물은 Feature를 결정하는 값이 아니라
  alias 등록부에 실리는 옛 주소다. alias 등록부는 "모든 Feature의 두 번째 이름"이 아니라 바깥에서 이 Feature를 가리킨 적이
  있는 주소의 등록부다 — 발급하는 주체는 이전 세대 ID를 옮겨 싣는 backfill과 provider 생성 경로뿐이고, 관리자 수동·요청
  승인·큐레이션·core 경로가 만든 Feature에 alias가 없는 것이 정상이다.

## 검토한 대안과 트레이드오프

- **원천 연결의 primary 연결을 축으로(entity 하나에 primary Feature 하나)** — identity 이행 중 한 entity가 구·신 Feature 양쪽의
  primary로 남는 실제 형태가 있어, 그것은 당시의 불변식이 아니었다. 기각(1차 실패).
- **source entity를 축으로** — entity → Feature가 N:1인 원천에서는 새 entity가 나올 때마다 새 Feature가 주조된다. 재키가
  고치려던 중복을 재키가 만든다. 기각(2차 실패).
- **legacy ID에서 UUID를 파생하는 방식으로 되돌리기** — ADR-083이 의도적으로 버린 것이다. 기각.
- 감수한 것 — 자연키가 provider 시스템에서 재사용되면(폐업한 곳의 코드를 다른 곳에 배정하는 식) 서로 다른 사물이 한
  Feature로 합쳐진다. 종전 축도 같은 약점이 있었지만 법정동 코드가 달라 우연히 갈렸을 수 있고, 이 축은 그 우연을 없앤다.
  실제로 관측되면 축에 성분을 더하거나 provider별 재사용 정책을 명시해야 한다. alias 발급 규칙은 더 약하다 — 수동 Feature를
  옛 주소로 부르는 운영 관행이 남아 있으면 같은 주소로 provider만 찾히는 비대칭이 운영 문제로 돌아온다.

## 결과

- 좋아지는 것: 재분류·행정구역 변경이 Feature를 가르지 않고 제자리 갱신이 된다 — alias가 한 행 늘 뿐이고 옛 URL이 보존된다.
  Feature ID를 해시 입력으로 받는 fact key가 처음으로 불변이 된다.
- 감수하는 것: 그 fact key가 전부 달라져 재적재가 필요하다 — 소유자가 재적재 비용을 승인한 아래에서만 받아들일 수 있다.
  모든 provider 변환이 자연키를 Feature에 실어야 하고, lint가 그 자리들을 결박한다.
- 되돌리려면: 되돌리는 절차는 원문에 없다. 전환은 claim 표를 재키 앞에서 만들고 backfill과 writer 전환을 재키와 같은
  transaction에 묶었다 — 나누면 멱등 앵커가 없는 head가 배포될 수 있고 증상이 두 번째 적재까지 숨는다.
