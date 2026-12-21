# ADR-135 — transport·weather가 원천인 상세 정보는 PinVi가 원천 서비스에서 직접 읽는다 — Map은 장소와 조인 키를 낸다

> [ADR-137](../adr/137-map-retires-weather-relay.md) 이후 Weather 중계와 적재 절차는 과거 기록이다. 소비자 전환 전에는 배포하지 않는다. 교통 범위는 유지한다.

- 상태: accepted
- 날짜: 2026-12-02
- 결정자: 소유자(정책 — 2026-12-02), Claude(문서)
- 관계: ADR-114의 "PinVi는 이 데이터를 Map REST로만 읽는다"를 **상세 정보에 한해** 대체한다 — ADR-114의 Valkey 상태와
  지도 표면은 그대로다. ADR-106(transport 데이터의 원천), ADR-120(transport 기준정보 place). PinVi ADR-086이 같은 결정을
  소비자 쪽에서 적는다.

## 맥락

- ADR-114는 PinVi의 날씨·교통 진입점을 Map 하나로 모았다. 그 뒤 PinVi가 장소를 열었을 때 보여 줄 상세 — 주유소의 등급·
  지역 비교·가격 분포·30일 이력, 공항의 운항·주차 현황과 통계, 지하철역 시간표 — 가 늘었다. 이 값들은 전부
  kor-travel-transport(이하 transport)·kor-travel-weather(이하 weather)가 계산하거나 저장하고, Map은 갖고 있지 않다.
- Map을 거치게 하면 상세 하나마다 Map에 같은 계약을 한 벌 더 만들고(중계 endpoint·DTO·OpenAPI·PinVi 재vendor), Map은
  아무것도 더하지 않는 통로가 된다. 원천의 계약이 바뀔 때마다 세 저장소를 순서대로 바꿔야 한다.

## 결정

1. **transport·weather가 원천인 상세 정보는 PinVi 서버가 원천 서비스의 service export(토큰 인증)에서 직접 읽는다.**
   상세 정보 = 사용자가 장소 하나를 열었을 때 그 장소에 대해 보여 주는 원천의 값·계산 결과·시계열이다.
2. **Map은 장소 카탈로그와 기본 화면 값을 낸다.** 장소의 식별·검색·지도 조회(in-bounds)·장소 카드의 기본 정보는 계속 Map이 낸다.
   **사용자가 따로 열지 않아도 늘 보이는 기본 화면**(지도 마커·가격 라벨, 장소 카드·팝업의 간단한 날씨, 날짜 옆 날씨, 주유소 시트의
   현재가·편의시설)에 필요한 값은 원천과 겹치더라도 Map Valkey(ADR-114)에 둔다(2026-12-02 소유자). 직결로 옮기는 것은 사용자가 열어서
   보는 깊은 상세(등급·지역 비교·분포·이력, 전체 예보 시계열·관측 상세·특보 상세, 운항·주차 통계, 시간표)뿐이다.
3. **Map은 원천 조인 키를 공개 상세에 낸다.** transport·weather 원천 장소(주유소·공항·철도역·항구 등)는 PinVi가 원천을
   부를 수 있는 키(오피넷 ID·IATA·transport 역/항구 키 등)를 typed 필드로 싣는다. 원천 raw 전체는 싣지 않는다.
4. 원천 서비스 주소와 토큰은 Manager가 PinVi에 배선한다. 토큰이 없으면 PinVi는 그 상세를 숨기고 장소 카드는 그대로 보인다.

## 검토한 대안과 트레이드오프

- **Map이 상세도 중계한다(ADR-114 그대로).** 진입점이 하나지만, Map이 계산하지 않는 값을 위해 Map에 계약을 한 벌씩 더 만들고
  원천 계약 변경이 세 저장소를 순서대로 건드린다. 기각.
- **PinVi 웹(브라우저)이 원천의 공개 API를 직접 부른다.** 서버 배선이 없지만 공개 gateway의 브라우저용 동시 처리 상한을 원천의
  웹 사용자와 나눠 쓰고, PinVi 화면이 다른 origin과 원천 응답 형태에 직접 묶인다(CORS·CSP). 기각.
- 감수하는 것: PinVi의 외부 의존이 Map 하나에서 transport·weather까지 늘고, 원천 장애가 그 상세에 바로 보인다. 원천 토큰이
  PinVi에도 놓인다.

## 결과

- 좋아지는 것: 상세 하나를 더할 때 원천 export와 PinVi만 바꾼다. Map은 조인 키를 한 번 내면 된다.
- 감수하는 것: PinVi가 원천 셋(Map·transport·weather)의 계약을 따라야 한다. 원천 export 계약은 원천 저장소 문서가 정본이다
  (transport `docs/service-fuel-station-detail.md` 등).
- weather 상세를 직결로 내려면 kor-travel-weather가 자체 Valkey와 상세 service export를 둔다(weather 저장소 ADR). Map weather는
  기본 화면에 쓰는 데이터셋만 남기고, 상세 전용(사용자가 연 화면만 쓰는 것)은 PinVi 전환 뒤 걷어 낸다.
- 이미 Map을 거치는 상세(주유소 상세·가격 이력 중계 `GET /v1/service/transport/fuel-stations/{id}`·`…/price-history`)는
  PinVi가 원천 직결로 옮긴 뒤 소비자가 없으면 지운다.
