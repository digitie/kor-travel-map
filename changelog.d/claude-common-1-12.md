## 2026-12-23 — 수집 일정 화면과 접근 키 관리

- **ADDED (UI)** 메뉴에 **수집 일정**을 더했다. 수집마다 무엇을 언제 받는지, 다른 수집과 얼마나 겹치는지, 실행할 때 쓴 자원을 보고 주기를 바꾼다.
- **ADDED (UI)** 외부에 발급한 키에 만료일과 분·하루 한도를 정하고 최근 30일 사용량을 볼 수 있다. 전에 발급한 키는 그대로 쓴다.
- **ADDED (API)** 서버 키마다 다음 키(`…_NEXT`)를 함께 받아 멈추지 않고 바꿀 수 있다. 운영 설정에서 짧은 값이나 예시 값이 있으면 API가 시작하지 않는다.
- **CHANGED (API)** 외부에 발급한 키의 응답 모양이 바뀌었다(`public_api_key_id`→`id`, `state`→`status`, 발급 응답 `key`→`api_key`). 발급할 때 `per_minute`와 `per_day`를 보내야 하며 비울 때는 `null`이다.
- **FIXED (API)** `KT_OPS_LIVE_TICKET_SECRET`이 빈 값이면 API가 시작하지 않던 것을 고쳤다. 설정하지 않은 것과 같이 실시간 채널만 닫힌다.
- **CHANGED** DB 오류 문장에 조회 값을 싣지 않는다.
- **REMOVED (API)** 일정을 코드 기본값으로 되돌리는 동작과 `KOR_TRAVEL_MAP_API_PUBLIC_API_KEY_CACHE_TTL_S`, `KOR_TRAVEL_MAP_DAGSTER_SCHEDULE_OVERRIDES_REQUIRED` 설정.
- **CHANGED (DB)** migration 488·489. 앞뒤 버전을 함께 띄울 수 없다. 앱을 모두 멈추고 올린다.
