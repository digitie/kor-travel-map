# ADR-086: kind별 typed subtype 분해와 배타 arc

- 상태: accepted
- 날짜: 2026-08-06
- 결정자: human, AI agent
- 관계: ADR-018, ADR-070, ADR-090, ADR-102, ADR-105
- 설계 문서: [kind별 typed subtype 분해와 배타 arc — 설계 문서](../architecture/typed-feature-subtypes.md) — 세부 스펙·
  구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

Feature 표 하나가 일곱 kind를 한 행 모양에 담았고, kind별 필드는 jsonb 상세 속성 안에 있었다. 자유 dict 금지(ADR-018)가
DTO 계층에서 kind와 상세 모델의 일치를 강제했지만 **DB는 그 계약을 몰랐다.** 실측으로 드러난 구멍이 셋이다.

- provider upsert가 kind를 조용히 바꿀 수 있었고, DB에는 kind의 값 집합 검사밖에 없었다.
- admin 수정 경로가 DTO 검증을 거치지 않고 kind와 무관한 임의 상세 값을 저장했다.
- 시간·geometry 불변식이 술어로 흩어져 있었다 — notice 유효기간은 문자열을 매 질의 다시 해석했고, route/area의
  geometry 필수 여부는 사후 보정으로 다뤘다.

당시 prod는 place가 대부분이고 route·area는 0행이었다. 상세 키는 kind별로 완전히 갈려 있었고 kind가 바뀐 이력은 없었다.

## 결정

- **kind별 값의 정본은 typed subtype 표 하나다 — core의 jsonb 상세 속성을 없앤다.** place·event·notice·route·area에
  subtype 표를 두고 writer는 subtype에만 쓴다. 응답이 요구하는 상세 속성은 저장하지 않고 subtype에서 조립한다(당시의
  조립 view는 ADR-090의 final cutover에서 typed 직접 조립으로 바뀌었다). 값이 두 곳에 있는 shadow 병행은 하지 않는다.
  price와 당시의 weather에는 subtype을 만들지 않는다 — 상세가 비어 있고 값의 정본을 값 표가 소유한다.
- **배타 arc를 DB 제약으로 선언한다.** core의 (Feature, kind) 유일성과 subtype의 kind 상수·복합 FK로, 한 Feature는
  subtype 하나에만 있고 subtype 행이 있는 동안 core의 kind는 바뀌지 못한다.
- **선·면 geometry의 정본은 core가 아니라 route/area 쪽에 있다. point 좌표는 subtype으로 내리지 않고 core에 둔다.**
  geometry가 필수인 kind와 없어야 하는 kind가 술어가 아니라 테이블 구조로 갈린다(route geometry는 뒤에 보조 relation으로
  옮겼고 같은 불변식을 FK로 지킨다 — [종전 ADR-099](../architecture/curation-seal-fold-and-route-geometry.md)).

## 검토한 대안과 트레이드오프

- **shadow 병행(이중 쓰기 + drift 관측)** — 호환성을 위해 복잡도를 사는 거래인데, 그 복잡도가 이 결정이 없애려던
  문제(값이 두 곳에 있고 DB가 계약을 모른다)를 다시 만든다. reader만 되돌릴 수 있다는 이점보다 이중 쓰기와 drift 관측이
  계속 지우는 비용이 크다. 버렸다.
- **kind 불변을 trigger로 지키기** — 복제 role로 우회하는 창구가 남는다. 선언적 제약에서 부수적으로 얻는 쪽을 택했다.
- **point subtype 분리** — 좌표는 네 kind가 함께 써서 kind 상수 제약을 걸 수 없고(배타 arc가 깨진다), 거의 모든 read에
  조인을 강제하며, 공간 인덱스 술어가 조인 너머로 밀린다. "core 유지 + geometry 계약 강화"로 바꿨다.
- 감수한 것: 상세를 조립하는 조회는 subtype 조인을 탄다. 플랜이 중요한 공간 술어는 조립 결과가 아니라 subtype을 직접
  참조해야 한다.

## 결과

- 좋아지는 것: kind 변경과 geometry 없는 route/area를 코드 규율이 아니라 DB가 거부하고, 상세 계약의 판정은 write 경계 한
  곳이 갖는다. 값이 한 곳에만 있어 drift가 생길 수 없다. notice 유효기간이 문자열 해석 대신 typed 시각 비교가 된다. 응답
  계약은 그대로다.
- 감수하는 것: 이관할 수 없는 행은 건너뛰지 않고 migration을 멈춘다 — 건너뛴 행은 상세 열 제거로 복구할 수 없게
  사라지기 때문이다. 서로 다른 kind의 병합은 거부한다. geometry는 route/area 전용이자 필수라 다른 kind에 실으면 DTO 구성
  시점에 거부한다.
- 되돌리려면: 당시에는 downgrade가 subtype에서 core 열을 역조립해 무손실로 복귀할 수 있었다(등가성은 전수 대조로
  확인). 지금은 migration이 forward-only라(ADR-102) 되돌리는 것도 앞으로 가는 migration이어야 한다.
