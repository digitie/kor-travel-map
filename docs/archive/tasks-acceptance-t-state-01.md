# tasks-acceptance 아카이브 — `T-STATE-01` (완료)

> `T-STATE-01`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-STATE-01

ADR-114 1단계(transport). 브랜치 `feat/adr114-valkey-transport`(#1355로 squash 머지). **2026-12-04 닫음** — 근거는 각 조문 끝과
`tasks-done.md` 같은 날. 설계·키·교체 순서는 ADR-114 "구현 설계 — 1단계"
D1~D7, 설계 적대 리뷰 반영은 같은 절 끝.

- [x] 코드 PR 머지: Valkey store(`infra/valkey_state.py`)·값 모델(`dto/transport_state.py`)·변환
  (`providers/kor_travel_transport_state.py`)·Dagster job 5개(기본 STOPPED)·`/v1/service/transport/*` 10 route·
  OpenAPI 재생성, 적대 코드 리뷰 2회 반영, CI 4세션 초록. 통합 검사가 실제 Valkey로 세대 원자 교체·CAS·부분 쓰기
  거부·빈/급감 집합 거부·GEO·cursor 만료 409·Valkey 장애 503을 잰다.
  ✅ #1355 머지(2026-10-23).
- [x] Manager PR(Map Valkey 서비스, Map API·Dagster code-server에 `KOR_TRAVEL_MAP_VALKEY_URL`)과 Map API에 transport
  주소·토큰 env가 배포됐다.
  ✅ Manager Map Valkey(`12704`, compose `x-map-valkey-url`)·env 배포. transport 주소·토큰은 가격 추이 프록시용이라 `T-STATE-PRICE-HISTORY-RETIRE`에서 걷는다.
- [x] PinVi admin 스냅샷 재vendor(admin `openapi.json`이 바뀌었다 — Map API 배포 **전** 머지).
  ✅ PinVi main `ff64b65`(2026-10-24)가 교통 레이어를 Map service REST로 읽는다.
- [x] schedule을 켜기 전에 데이터셋별 절대 하한(ADR-114 D1 표 — 휴게소·휴게소 유가·공항은 추정치)을 transport
  live 개수와 대조했다.
  ✅ 따로 적은 대조 기록은 없다(2026-12-04 확인). 하한은 교체마다 D4가 강제하고 운영 실측(2026-10-24 주유소 11,833·휴게소 215·휴게소 유가 226·돌발 330·공항 15)이 모두 넘었으므로 그 실측으로 갈음한다.
- [x] schedule 5개를 켜고 데이터셋마다 첫 교체가 성공했다(`/v1/service/transport/status` 전부 `loaded=true`,
  `stale=false`). 그 수치·세대 크기·Valkey 메모리 사용량을 journal에 적는다.
  ✅ 2026-10-24 실측 다섯 데이터셋 `loaded=true`·`stale=false`(설계 문서 "결정 7 이행 — 소비자 확인"), 운영 메모리 transport 29.8 MB(journal 2026-12-02). 세대 크기는 배포 generation과 무관한 Valkey 실측이다.
- [x] transport `price-history` export 배포 뒤 `KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_ENABLED=true`에서 실제 이력이
  `history.status=available`로 온다(그 전에는 `unavailable`/`disabled`가 정상이다).
  **ADR-135로 대체 — 수행 안 함**(2026-12-04). PinVi가 transport T4를 직접 부르고 Map 프록시는 퇴역한다(`T-STATE-PRICE-HISTORY-RETIRE`).
- [x] T4 정렬(T-STATE-01-T4, 브랜치 `feat/transport-fuel-price-history-t4`): Map 파서·질의·cursor·이유 enum이 transport
  T4 계약과 같다(ADR-114 D6 "2026-10-24 T4 정렬"). 순서: 코드 PR 머지(적대 리뷰 2회 반영·CI 초록) → PinVi
  재vendor PR(ADR-114 D6 체크리스트 5항목: service·admin vendor, `_EXPECTED_QUERY`+`cursor`, `PRICE_HISTORY_REASONS`,
  `transport_map_fixtures.history_body`·`fx.meta` 새 필드, 페이지 창 재사용·409 처리) → Manager compose PR(`kor-travel-map-api`
  에 transport 주소·토큰·`KOR_TRAVEL_MAP_TRANSPORT_PRICE_HISTORY_ENABLED`) → pair 회전 → 배포 뒤 Map API 컨테이너에서 실제
  주유소 하나로 `available`·두 페이지(`limit=2`)·`source_status`를 확인한다.
  코드 PR(#1365)은 머지됐다. 그 뒤 PinVi 재vendor·Manager compose·회전·운영 확인은 **ADR-135로 대체 — 수행 안 함**(2026-12-04).
