# ADR-063 — Feature 관측과 큐레이션 collection을 분리한다

- 상태: accepted
- 날짜: 2026-07-13
- 결정자: human + Codex
- 관계: ADR-069, ADR-073, ADR-088, ADR-092
- 설계 문서: [Feature 관측과 큐레이션 collection — 설계 문서](../architecture/feature-observations-curation-collections.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [큐레이션 계약](../curated-features.md)

## 맥락

Feature 표는 물리 장소의 현재 정본이지만, provider 원천과 큐레이션은 Feature와 수명도 식별 규칙도 다르다. 운영 DB에는
한 Feature에 원천 record가 여럿 연결된 사례와, 같은 좌표에 놓인 여러 Feature가 이미 대량으로 있었다.

- 종전 큐레이션은 테마·묶음 제목·장소 membership을 한 행에 담고 테마와 Feature의 쌍을 유일하게 했다. 같은 장소가
  한국관광 100선의 두 회차에 함께 들어 있다는 사실을 표현할 수 없었고, 큐레이션 지도는 Feature마다 대표 한 행만 남겨
  서로 다른 테마와 회차를 숨겼다.
- 원천 record는 payload가 바뀔 때마다 새 행으로 보존됐는데, Feature와의 연결도 record version마다 생겼다. 현재
  provider 관측과 과거 payload 이력이 한 배열에 섞여, 기본 상세 조회가 "현재값 전부"를 안정적으로 정의하기 어려웠다.

## 결정

- **Feature는 물리 장소의 정본으로 두고, 좌표가 같다는 이유만으로 병합하지 않는다.** 같은 건물 안의 서로 다른
  업소처럼 같은 좌표가 정상인 경우가 있다. 논리적으로 같은 장소라는 dedup 결정이 내려졌을 때만 master Feature로
  병합한다.
- **provider entity와 payload version을 분리한다.** entity가 원천의 식별과 수명을 갖고, payload는 그 아래에 불변
  이력으로 쌓인다. Feature와의 연결은 entity에 건다 — 같은 entity의 payload가 바뀌어도 연결은 늘지 않으며, 한
  Feature에 primary 관측이 여럿일 수 있다. 현재 관측은 entity마다 하나이고 과거 payload는 별도 이력 조회로 낸다.
  entity의 식별은 DB가 소유하는 provider dataset에 묶이고(ADR-069), 현재 관측을 가리키는 head는 따로 둔다(ADR-088).
  관측 계보는 operator 표면이 낸다(ADR-073).
- **큐레이션은 collection과 item으로 분리한다.** collection이 테마·제목·회차·출처·공개 범위를 갖고, item이 공식 항목과
  기존 Feature의 선택적 연결을 갖는다. 같은 Feature는 여러 collection에 제한 없이 들어가고, 공식 항목은 Feature를
  확정하지 못해도 버리지 않고 미연결로 저장한다. Feature 응답과 큐레이션 목록은 관련된 active membership을 모두
  싣는다(공개 표면은 공개된 것만) — 대표 하나만 남기는 선택지는 두지 않는다. collection과 item은 소비자가 읽는
  큐레이션 membership의 유일한 정본이고, source rule이 만든 자동 후보는 별도 수명으로 분리했다(ADR-092).

## 검토한 대안과 트레이드오프

- **종전 모델을 그대로 두기** — 묶음과 membership이 한 행이면 테마·회차 제목이 중복되고 수정 이상이 생긴다. 연결이
  payload version마다 있으면 현재 관측이 이력과 섞인다. 분리하면 현재 관측 조회가 단순한 색인 조회가 되고 payload
  이력 보존과 충돌하지 않는다.
- **같은 좌표의 Feature 자동 병합** — 같은 건물의 서로 다른 장소를 잘못 합칠 위험이 있다. 기각. 서로 다른 Feature가
  같은 화면 좌표에 있으면 지도가 기존의 겹친 마커 선택 흐름으로 모두 보여 준다.
- **구 계약과의 호환 계층** — 당시 이 계약을 쓰는 외부 소비자가 없다는 사용자 결정에 따라 만들지 않았다. 새 public·
  admin UI와 Feature 응답은 collection과 item 계약만 쓴다.

## 결과

- 좋아지는 것: 같은 장소의 여러 연도·캠페인·provider 정보를 잃지 않고 저장하고 한 번에 조회한다. provider 현재값과
  이력의 뜻이 분명해진다. 지도 marker 수와 상세 membership 수가 분리돼 렌더 성능을 유지한다. 공식 CSV를 저장소
  seed와 운영 import가 같은 계약으로 쓴다.
- 감수하는 것: migration이 원천 연결과 기존 큐레이션 데이터를 변환해야 한다. 큐레이션 REST·frontend·Dagster 내부
  계약을 함께 바꿔 변경 범위가 크다. 목록은 먼저 Feature나 collection 키로 페이지를 자른 뒤 배열을 붙여야 하고,
  그러지 않으면 page 경계 오류가 생길 수 있다.
- 되돌리려면: 구 스키마는 새 모델이 담는 사실을 다 표현하지 못한다 — 신규 collection, 수동 변경, 연결·미연결
  membership이 그렇고, payload 이력이 둘 이상인 entity는 종전의 record별 연결을 정확히 복원할 수 없다. 그런 데이터를
  조용히 버리는 downgrade는 금지했고, 종전 큐레이션 overlay는 그 뒤 forward-only로 제거됐다(ADR-092).
