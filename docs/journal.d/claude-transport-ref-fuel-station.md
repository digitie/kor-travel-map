## 2026-12-05 — 주유소 place `transport_ref.kind="fuel_station"`(PR #1639, #1635 위)

- 공개 상세 `transport_ref`에 `FuelStationTransportRef{natural_key=uni_id, state_feature_id}`(additive). 상태 id는
  `providers.fuel_station_state_ids.fuel_station_state_feature_id` 하나가 Valkey 상태 값과 PG place에 준다(카테고리는
  `PlaceCategoryCode.TRANSPORT_FUEL`). payload에도 실려 기존 행이 한 번 다시 쓰인다 — #1635와 같은 배포면 전량 재기록 한 번.
  OpenAPI user·full, types 2곳, contracts 지문(pending 유지).
- PinVi #863(머지): `TransportRef`에 kind 추가 + 카드 플래그 → 주유소 가격 칸. 상태 id 404면 가격 칸만 숨는다.
- 다음: Map 배포 뒤 PinVi 재vendor(T-FUEL-STATION-REF ②), 공개 상세 주유소 하나의 `transport_ref.kind == "fuel_station"`과
  상태 상세 200·PinVi 가격 칸 확인(`T-TRANSPORT-REF-FUEL`).
