## 2026-12-22 — 주소 조회 캐시

- **ADDED** 적재가 좌표로 물은 주소를 Valkey에 두고 다음 적재에서 다시 쓸 수 있다. 좌표나 geo 자료가 바뀌면 다시 묻는다. 기본은 꺼짐이고 `KOR_TRAVEL_MAP_REVERSE_GEOCODE_CACHE_ENABLED`와
  `KOR_TRAVEL_MAP_CACHE_VALKEY_URL`로 켠다. Valkey가 답하지 않아도 적재는 그대로 끝난다.
