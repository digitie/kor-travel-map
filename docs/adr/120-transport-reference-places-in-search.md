# ADR-120 — transport 기준정보(휴게소·철도역·항구·공항)는 검색되는 Map place로 둔다

- 상태: proposed — 첫 적재를 실측하면 accepted
- 날짜: 2026-11-09
- 결정자: 소유자(방향)
- 관계: ADR-114
- 설계 문서: [transport 기준정보 place(휴게소·철도역·항구·공항) — 설계 문서](../etl/transport-reference-places-etl.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

2026-11-08 PinVi 여행 시나리오 검증에서 운영 검색이 교통 거점을 거의 찾지 못했다. 다음 날 읽기 전용 실측에서 휴게소(215건)·
공항(15건)은 transport 출처 place가 이미 있었고(이름 표기와 검색 순위 때문에 찾아지지 않았다), 철도역·여객선 터미널은
transport 출처 Feature가 없었다. transport에는 역·항구의 저변동 기준정보를 내는 export가 있다.

ADR-114는 transport의 현재값(유가·돌발)을 Valkey로 옮기고 PG의 transport Feature를 퇴역하기로 했다. 그러나 Valkey
표면에는 이름 검색이 없고, 장소는 현재값이 아니라 기준정보다. 검색·근처·상세는 PG Feature에서만 나온다.

소유자 방향은 Map이 이미 소비하는 transport 자료로 휴게소·기차역·여객터미널·공항 검색을 채우는 것이다. 이 결정은 Map
쪽만 다룬다.

## 결정

- **transport가 정본인 저변동 기준정보인 장소는 PG place Feature로 둔다.** 휴게소·공항(기존)과 철도역·항구(신규)가
  여기에 들고, Map 검색·in-bounds·상세의 대상이다. 현재값(유가·돌발·주차)은 계속 Valkey에 둔다. 그래서 ADR-114가 정한
  PG transport Feature 퇴역 가운데 휴게소·공항 place의 퇴역은 취소한다. 주유소 place의 퇴역 여부는 이 결정이 정하지
  않는다 — 열린 결정으로 남는다.

## 검토한 대안과 트레이드오프

- **Valkey 상태에 이름 검색 추가** — 검색·근처·상세가 PG와 Valkey 두 표면으로 갈린다. 장소는 기준정보이고 PG Feature가
  정본 표면이다. 기각.

## 결과

- 좋아지는 것: 휴게소·공항 place가 남고 철도역·항구가 더해져, 교통 거점이 다른 장소와 같은 표면(Map 검색·in-bounds·
  상세)에서 나온다. admin·service OpenAPI는 그대로라 PinVi 재vendor는 필요 없다.
- 감수하는 것: 일반·고속철도에만 있는 역은 transport에 원천이 없어 여전히 빠진다(transport 쪽 원천 추가가 필요하다).
  버스터미널은 범위 밖으로 남겼다.
- 되돌리려면: 되돌리는 절차는 기록되지 않았다. 장소를 PG에서 내리면 이름 검색·근처·상세에서 사라진다 — 그 셋은 PG
  Feature에서만 나오고 Valkey 표면에는 이름 검색이 없다.
