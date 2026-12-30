## 2026-12-30 — Feature 지도 원천 정리와 관리자 동작 기록

- Pinvi가 직결한 유가와 돌발 등 교통, 날씨, 산림 전용 표시를 Feature 지도에서 제외했다. 일반 장소, 행사, 공지, 경로와 기존 상세 및 저장 계약은 유지했다. 동작 기록에는 인증한 관리자를 연결한다.
- [Common #382](https://github.com/digitie/kor-travel-common/pull/382)의 Python 1.19.1 제작 커밋 `dc906a64f1c22832e2639c882a563a2e117faf6c`과 UI·tokens·toast 1.18.1 중 이 앱이 사용하는 패키지를 반영한다. 정책 기준은 [Common #383](https://github.com/digitie/kor-travel-common/pull/383)의 병합본 `7835473e45c9df50eedd7a1fabc6caa1a7c7735d`이다.
- [날씨](adr/137-map-retires-weather-relay.md), [교통](adr/138-map-retires-transport.md), [숲·산](adr/139-map-retires-forest-data.md) 이관 경계를 적용했다. Pinvi `d0697510453ac3d554a1e20daabc35467936e557`의 `apps/api/app/`에서 아래 호출을 코드로 확인했다.
  - Transport는 `services/transport_layers.py`가 `clients/kor_travel_transport_state.py`의 주유소·휴게소·돌발·공항 조회와 `clients/kor_travel_transport.py`의 내보내기를 사용한다.
  - Forest는 `services/forest_places.py`가 `clients/kor_travel_forest.py`의 범위 조회·검색을 사용하고 `services/landslide_notices.py`도 같은 클라이언트로 산사태 예보를 읽는다.
  - Weather는 `services/weather_map_markers.py`가 `clients/kor_travel_weather_detail.py`의 `/v1/service/weather/markers`를 사용한다.
- 지도에서 종류를 전부 해제해도 장소·행사·공지·경로만 요청한다. 기존 교통시설은 장소로 선택할 수 있다. 국립공원 문화자원, 두루누비 경로와 으뜸촌을 유지했다. 관리 목록과 별도 상세의 과거 가격·구역 조회 및 API·저장 형식은 유지했다.
- CI는 PR에서 의존성 캐시를 읽고 main 푸시에서만 새 항목을 저장한다.
- 수집 주기를 되돌린 시각도 경보 기준에 반영해 변경 직후의 오경보를 줄인다.
- 저장 직전 실행기에서 읽은 일정 대상과 실행 범위를 정책 조회에 사용한 값과 대조한다. 서로 다르거나 정책을 확인할 수 없으면 변경과 재적용을 중단한다. PostgreSQL에서 화면 요청 23건과 동시 접근·비정상 응답을 시험했다.
- 공개 키가 없거나 잘못된 경우의 401 응답 본문을 구 계약에 맞췄다. 중복 인증은 거절한다. 인증·라우트 등 196건과 OpenAPI 세 종류를 대조했다.
