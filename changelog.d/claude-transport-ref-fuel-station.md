## 2026-12-05 — 주유소 place `transport_ref.kind="fuel_station"`(T-TRANSPORT-REF-FUEL)

- **ADDED (공개 계약, additive)**: `GET /v1/features/{feature_id}`의 `transport_ref`에 `kind="fuel_station"`
  (`natural_key` = 오피넷 `uni_id`, `state_feature_id` = `GET /v1/service/transport/fuel-stations/{id}`의 id). 주유소 place
  (06020000)에만 있다. OpenAPI user·full, types 2곳(admin frontend·user-client). PinVi는 검색·지도에서 연 주유소에 이 키로 주유소
  시트(현재가·편의시설)를 연다 — 모르는 `kind`는 무시하는 규약이라 재vendor 전에도 깨지지 않는다.
- **CHANGED (dagster)**: 주유소 place payload에 이 키가 실려 다음 적재에서 한 번 전량 다시 쓰인다 — payload 정규화(#1635)와
  같은 배포에 실으면 전량 재기록은 한 번이다.
