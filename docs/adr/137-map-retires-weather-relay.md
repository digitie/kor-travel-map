# ADR-137 — Map에서 Weather 조회와 상태 적재를 종료한다

- 상태: accepted (2026-12-21, 소유자 결정). 운영 반영은 소비자 전환 뒤에 한다.
- 범위: [ADR-114](114-weather-transport-state-in-memory-db.md)의 Weather 부분과 [ADR-135](135-consumers-read-transport-weather-detail-from-source.md)의 Weather 기본 화면 예외를 대체한다.

## 결정

날씨 정본은 Weather다. 기본 화면도 소비자가 원천에서 읽으면 Map이 별도 세대와 관리자 자격을 유지할 필요가 없다.
Map은 Weather export를 호출하지 않고, Valkey에 날씨를 적재하거나 서비스 API로 중계하지 않는다.
서비스의 `locations`, `locations/batch`, `locations/{feature_id}`, `nearest`, `status` 다섯 경로(`/v1/service/weather/` 아래)는 대체 경로나 리다이렉트를 두지 않는다.
Transport 상태 여섯 종류와 장소, 일반 알림, 사용자 OpenAPI는 유지한다. 기존 `FeatureKind.WEATHER`와 값 정의, 비활성 원천 기록, 공유 저장 형식은 이력 해석을 위해 남긴다.

## 전환 순서와 실패 시 경계

1. PinVi 등 모든 호출자의 기본 화면·상세·예약 작업에서 원천 직접 조회, 권한, 위치 식별자, 결측·장애 표시를 확인한다. Map 호출이 남거나 service·admin 계약 재고정 및 소비자 검증이 끝나지 않으면 배포하지 않는다. 계약 장부의 대기 상태는 승인 증빙이 아니다.
2. 이전 정의가 보이는 동안 Map 위치의 일정·센서·저장 예외를 기록하고 `weather_state_` 뒤에 `locations`, `current`, `forecast_ultra_short`, `forecast_short`, `forecast_mid`, `forecast_external`이 붙는 여섯 작업의 `_schedule`만 정지한다. 대기·진행 중인 실행을 비우고 새 요청이 없는지 확인한다. 중단 전 스냅샷을 새 정의에 일괄 복원하지 않는다.
3. 전환 때 Map에 전달하던 Weather 전용 설정과 자격 마운트를 제외한다. 공유 API 키, 다른 앱의 자격, Transport·장소 일정과 운영자 예외는 유지한다. 새 정의에서 제거한 작업과 API의 부재, 기존 교통 상태 6종의 신선도와 장소 조회, 무관한 일정·센서의 전후 일치를 확인한다.
4. 실패 시 원인을 확인하고 필요하면 이전 이미지·설정·정의를 함께 복구한다. 이전 정의와 접근 권한을 확인한 뒤 기록한 상태만 복구한다. 과거 실행 이력, DB 행, Valkey 키 삭제나 저장소 전체 초기화는 이 변경에 포함하지 않는다.
