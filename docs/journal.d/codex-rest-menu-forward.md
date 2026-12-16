## 2026-12-16 — Transport 휴게소 추천 메뉴를 Map 서비스 상세에 전달

- Transport의 `rest-area-food` 항목에서 `recommended_menus`를 받아 Valkey 먹거리 값에 저장한다. 현재 판매 메뉴와 대조해 중복과 0원 매장 안내를 제외하고 첫 추천 순서로 최대 세 개를 남긴다. 필드가 없으면 빈 배열이다. 한국도로공사 추천 태그와 대표·계절 메뉴는 유지했다.
- 서비스 OpenAPI에서 `RestAreaFoodState`를 참조하는 경로는 휴게소 상세와 자동 짝 주유소 상세 두 곳이다. 전체·서비스 계약과 관리자 생성 타입을 갱신했다. 사용자 계약, 화면, PG 적재 정보는 그대로다.
- WSL ext4에서 독립 시험 133건, API 37건, Dagster 81건이 통과했다. 합쳐 실행하면 루트 경고 정책이 Dagster의 기존 센서 `owners` 베타 경고를 오류로 처리해 CI와 같이 패키지별로 검증했다. OpenAPI 세 프로필과 관리자·사용자 타입 일치, CI 범위 Ruff, mypy strict, 의존 계층 네 가지, 공백 검사를 통과했다. 저장소 전체 Ruff에는 변경 밖 Alembic·문서 파일의 기존 지적 46건이 남는다. 실제 외부 호출과 운영 DB·Valkey 작업은 하지 않았다.
- 독립 리뷰 후 같은 이름·목적지라도 노선 코드 또는 노선명이 충돌하면 옛 코드의 추천을 제외했다. 복수 노선 정상 연결을 포함한 먹거리 단위 시험 45건과 변경 모듈 strict mypy를 통과했다.
- 다음: [먹거리 전환 순서](etl/rest-area-food-etl.md)에 따라 Map API 전체 → Dagster → `transport_state_rest_area_food` 1회 순으로 반영한다. 구버전 API는 새 Valkey 키를 거부하므로 복귀할 때는 옛 적재기로 먼저 세대를 교체한다. PinVi가 서비스 계약에 맞춰 두 경로를 확인한다.
