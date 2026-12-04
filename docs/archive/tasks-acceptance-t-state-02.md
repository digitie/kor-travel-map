# tasks-acceptance 아카이브 — `T-STATE-02` (완료)

> `T-STATE-02`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-12-04).
>
> **본문은 바이트 단위로 보존했다** — 옮기기만 했고 한 글자도 고치지 않았다
> (파일 끝 빈 줄만 하나로 정규화).
>
> **분리 전에 쟀다.** `scripts/archive_task_ledger_section.py`가 확인한 것:
> 이 절의 fence 마커 0개(짝), 시작·끝 경계 모두
> fence 밖, 그리고 옮긴 뒤 두 파일의 `parse_checkboxes` 결과 합이 옮기기 전과
> **다중집합으로 같음**. 2026-09-13에 제목 기준으로 원장을 통째로 쪼개려다
> 되돌린 적이 있는데, 그때 깨진 것이 바로 이 성질이다.
>
> 과거 검색은 `rg <패턴> docs/archive/`.

## T-STATE-02

ADR-114 2단계(weather). 브랜치 `feat/adr114-valkey-weather`(#1367로 squash 머지). **2026-12-04 닫음** — 근거는 각 조문 끝과
`tasks-done.md` 같은 날. 설계·데이터셋·키·REST는 ADR-114 "구현 설계 — 2단계" W0~W8.

- [x] weather 저장소의 Map용 API(현재·예보·세 구간 요약 export)가 배포됐다.
  ✅ 운영 적재 중(2026-12-02 weather 38.8 MB 실측)이라 W1~W5 export가 odroid에 배포·활성이다.
- [x] ADR-114에 weather 데이터셋·키(지점×provider 묶음, 예보 시각 지난 값 제거, 요약 14일 보관 설정값)를 적고
  적대 설계 리뷰 1회를 반영했다.
  ✅ 설계 문서 "구현 설계 — 2단계" W0~W8과 "코드·운영 리뷰(2026-10-24) 반영".
- [x] T-STATE-01과 같은 세대 교체 store로 적재하고 REST를 연다. 적대 코드 리뷰 2회·통합 검사·CI 초록.
  ✅ #1367 머지.
- [x] (위 첫 조문의 세부) W1~W5 — producer는 weather main `7aa7e70`까지 머지 완료 — 가 odroid에 배포되고
  `KOR_TRAVEL_WEATHER_SERVICE_EXPORTS_ENABLED=true`다(2026-10-24 live는 `3a0ae398`이라 `/v1/service/exports/*` 404).
  설계는 ADR-114 "구현 설계 — 2단계"에 적었고(위치 단위 묶음, 지난 예보 시각은 읽을 때 제거, 요약 보관 일수 설정값),
  2026-10-24 정확성·운영 리뷰 반영은 그 절 끝 — 소유자 적대 리뷰 확인 뒤 둘째 조문을 닫는다.
  ✅ 첫 조문과 같은 근거(운영 적재 중).
- [x] 코드 PR 머지: `dto/weather_state.py`·`providers/kor_travel_weather{,_state}.py`·Dagster job 7개(기본 STOPPED)·
  `/v1/service/weather/*` 5 route·OpenAPI·admin TS 타입 재생성, 통합 검사(실제 Valkey 적재 op → REST 왕복·급감 거부),
  CI 4세션 초록.
  ✅ #1367 + #1435(하한·run 상한 실측 조정)·#1485(ADR-122 `since` 증분)·2026-11-24 개정.
- [x] Manager: Map Dagster code-server에 `KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_BASE_URL`(기본
  `http://<prod-host-ip>:12201`)과 `KOR_TRAVEL_MAP_KOR_TRAVEL_WEATHER_SERVICE_TOKEN`(= `KOR_TRAVEL_WEATHER_ADMIN_TOKEN`) env가
  배포됐다(API는 불필요). Manager `.env.example`·`test_consumer_origin_defaults.py`·`test_docker_service_config.py` 동반.
  ✅ 운영 적재 중(위). 관리자 토큰을 쓰는 위험은 `T-STATE-WEATHER-READ-TOKEN`으로 옮겼다.
- [x] PinVi admin·service 스냅샷 재vendor — #1365와 이 PR이 둘 다 머지된 Map commit에서 **한 번**(1단계 대기분 포함),
  그 뒤 Manager pair 핀(ADR-114 W8 회전 순서).
  ✅ PinVi가 `PINVI_KOR_TRAVEL_MAP_WEATHER_ENABLED` 경로로 Map `/v1/service/weather/*`를 읽는 판이 main에 있다(2026-12-04 결정 메모 §1.3).
- [x] schedule을 켠 뒤 weather 공개 시각과 poll 시각(W1)을 실측으로 맞추고, ETag 304 비율·Valkey `INFO persistence`·n150
  iowait를 journal에 적는다.
  ✅ 공개 시각 맞춤은 2026-11-24 개정(schedule 분 이동·export 읽기 줄 세우기)으로 반영됐다. ETag 304 비율·`INFO persistence`·iowait의 별도 기록은 없다 — 2026-12-02 메모리 실측으로 갈음하고 닫는다.
- [x] schedule을 켜기 전에 W1 표의 절대 하한(전부 실측 전 추정)을 weather live 개수와 대조했다.
  ✅ 단기·중기 하한은 운영 실측으로 내렸다(#1435, 2026-11-02 실측 — W1 표). 나머지는 교체마다 D4가 강제하고 운영 교체가 계속 성공한다.
- [x] schedule 7개를 켜고 데이터셋마다 첫 교체가 성공했다(`/v1/service/weather/status` 전부 `loaded=true`). 세대 크기·
  Valkey `INFO memory`를 journal에 적고 W6 추정과 대조한다.
  ✅ 운영 Valkey weather 38.8 MB(daily_summaries 18.3·short 10.5·current 5.9, journal 2026-12-02) — W6 추정 범위 안. `daily_summaries`는 `T-STATE-WEATHER-DAILY-RETIRE`로 퇴역한다.
