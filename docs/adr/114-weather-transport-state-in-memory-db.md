# ADR-114 — weather·transport의 현재·예보 상태는 Map이 메모리 DB(Valkey)에 들고, PinVi는 Map REST로 읽는다

> ADR-137·[ADR-138](../adr/138-map-retires-transport.md) 이후 Weather·Transport 중계와 적재 절차는 과거 기록이다. 소비자 전환 전에 배포하지 않는다.

- 상태: accepted(2026-12-04, 소유자) — **범위는 ADR-135로 축소**: Map Valkey에 드는 것은 PinVi **기본 화면 값**(지도
  레이어·마커·가격 라벨·주유소 현재가·휴게소 유가/먹거리·날씨 배지·날짜 칩·카드 한 줄 날씨)이다. 결정의 "PinVi는 Map
  REST로만 읽는다"는 장소를 열어 보는 깊은 상세에 한해 ADR-135(2026-12-02, accepted)가 대체했다. 남은 중계 잔재(가격 추이
  프록시, weather `daily_summaries`)의 퇴역과 주유소 place 정본은 설계 문서 "ADR-135 이후 범위" 절이 정본이다.
  **결정 7 ②(장소 퇴역)는 2026-12-05 소유자 결정으로 닫혔다 — 주유소도 PG place로 남는다**(휴게소·공항은 ADR-120이 이미
  취소). 적재 비용은 원천 payload에서 가격·판촉 키를 빼서 푼다(설계 문서 "주유소 정본 — B-2 유지").
  (종전 상태 줄: proposed — 마지막 이행 단계가 배포되면 accepted.)
- 날짜: 2026-10-23
- 결정자: 소유자(방향), Claude(문서)
- 관계: ADR-105, ADR-106, ADR-109
- 설계 문서: [weather·transport 현재·예보 상태(Valkey) — 설계 문서](../architecture/weather-transport-valkey-state.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 코드가 인용하는 `D1`~`D7`·
  `W0`~`W8` 번호도 그 문서의 것이다.

## 맥락

Map은 transport 출처 데이터(주유소·유가·휴게소·고속도로 돌발·공항)를 PG Feature로 적재해 왔다. 그 방식은 가격이
그대로여도 주유소 전부에 새 source record와 가격 fact를 매일 쌓는데(추정 연 17 GB), Map은 transport의 과거 데이터를
쓰지 않는다. weather는 ADR-105로 Map에서 빠졌고 PinVi가 weather 서비스를 직접 불렀다.

소유자가 방향을 정했다 — PinVi의 날씨·교통 진입점을 Map 하나로 모으고, Map은 그 데이터를 메모리에 둔다. 과거 데이터는
Map에 남기지 않고 transport 자체의 이력·통계 기능은 바꾸지 않는다.

Map API와 적재(Dagster run)는 서로 다른 프로세스다. 쓰는 프로세스와 읽는 프로세스가 달라 API 프로세스 내부 메모리는
쓸 수 없고, 두 프로세스가 같이 보는 저장소가 필요하다. 현재·예보만 세면 weather 약 188만 값, transport 약 9만 건이다
(2026-10-22 실측).

## 결정

- **weather·transport의 현재 값과 지금 이후의 예보는 Map이 든다 — PostgreSQL이 아니라 메모리 DB(Valkey)에.** 과거 시점
  값은 두지 않는다(예외인 weather 하루 구간 요약과 요청 때 transport에서 읽어 전하는 가격 추이는 설계 문서).
- ~~**PinVi는 이 데이터를 Map REST(service 표면)로만 읽는다.**~~ **(ADR-135가 대체 — 장소를 열어 보는 깊은 상세는 PinVi
  서버가 원천 service export에서 직접 읽는다. 기본 화면 값은 그대로 Map REST로 읽는다.)** 기본 화면 값을 weather에서 직접 부르던 경로는 이행이 끝나면 지운다(weather
  특보는 범위 밖이라 PinVi가 계속 weather에서 직접 읽는다). Map은 응답마다 신선도를 싣고 오래된 값도 그대로 준다 —
  쓸지는 소비자가 판단한다.
- **이 데이터는 PG Feature가 아니다.** weather는 이렇게 Map에 다시 들어오지만(ADR-105 부분 대체) PG Feature 표면은
  여전히 weather를 내지 않는다. PG에 있던 transport 현재값(유가·돌발)의 적재와 Feature는 메모리 DB 경로가 선 뒤
  퇴역한다. 휴게소·공항 같은 장소는 기준정보이고 검색·근처·상세의 대상이라 PG place Feature로 남는다. 주유소 place의
  퇴역 여부는 정하지 않았다.

## 검토한 대안과 트레이드오프

- **API 프로세스 내부 메모리** — 적재 프로세스와 읽는 프로세스가 달라 공유가 안 되고, 재시작 때마다 예보를 다시 모아야
  한다. 기각.
- **DuckDB·SQLite 메모리 모드** — 프로세스별이라 내부 메모리와 같은 문제다. 기각.
- **PG 최신 상태 표** — 단순하지만 소유자가 메모리 DB를 택했다.
- **transport 출처 데이터를 PG Feature로 두고 최신만 남기는 정리 방식** — 착수했다가 이 결정으로 중단했다.
- 감수한 것 — Map에서 transport의 과거 시점 조회는 할 수 없고(가격 추이만 transport를 통해 준다), weather는 하루 구간
  요약보다 세밀하거나 오래된 과거가 없다. Map 장애가 PinVi의 날씨·교통 표시까지 멈춘다(같은 노드에 있어 위험 증가는
  작다). 운영할 구성요소가 하나 는다.

## 결과

- 좋아지는 것: PinVi의 날씨(특보 제외)·교통 진입점이 Map 하나로 모인다. 값이 그대로여도 매일 쌓이던 PG 유가 적재가
  없어진다. 메모리 DB가 응답하지 않으면 이 표면만 닫히고 나머지 Map 기능에는 영향이 없다.
- 감수하는 것: 이 표면의 식별자는 PG Feature의 식별자와 다른 이름공간이라 소비자가 따로 다룬다. 이 표면의 계약이
  바뀌면 PinVi 재vendor가 필요하다. Map은 weather의 관리자 토큰으로 export를 읽는다 — 그 토큰은 weather 관리자 쓰기 권한도
  주므로 Map code-server가 털리면 weather 관리 표면까지 열린다. weather가 읽기 전용 export 토큰을 낼 때까지 받아들인
  위험이다.
- 되돌리려면: 전체를 되돌리는 절차는 기록이 없다. 메모리 DB의 내용은 백업 대상이 아니고 원천에서 다시 받는다. PG 퇴역은
  단계마다 다르다 — 첫 단계는 데이터를 지우지 않는 soft-delete라 관리자 재활성화나 새 revision으로 되살릴 수 있고,
  마지막 단계인 물리 삭제는 되돌릴 수 없다.
