# tasks-acceptance 아카이브 — `T-READ-04` (완료)

> `T-READ-04`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-READ-04

[읽기 성능 계획](/docs/reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [x] 점 60개 요청의 Valkey 왕복이 3번 이하이고 `HMGET`이 읽는 id가 limit+1개 이하다(계수 시험).
  — 2026-12-04: `tests/integration/test_valkey_transport_state.py::test_near_batch_is_three_round_trips_and_reads_at_most_limit_plus_one_values`(#1516).
- [x] 결과 집합이 점마다 기존 `?lon&lat&radius_m` 조회를 부른 합집합을 거리순으로 자른 것과 같다(거리 포함, 통합 시험).
  — 2026-12-04: 같은 파일 `test_near_batch_equals_the_union_of_single_point_queries`.
- [x] 세대 교체 중에도 한 세대만 읽는다. 상한(점 60·반경 50 km·limit 500)을 넘으면 422다. Valkey 장애는 기존 route와
  같은 503이다.
  — 2026-12-04: `test_near_batch_reads_one_generation_across_a_concurrent_swap`·`test_near_batch_not_loaded_is_503`,
  `packages/kor-travel-map-api/tests/test_service_transport_router.py`(본문 검증 422·Valkey 미설정 503). 운영 t1118e 이후 계속 실림.
- [x] service OpenAPI drift gate가 통과했다. PinVi의 재vendor PR(`T-READ-PIN-01` ③)이 **머지됐고**, 운영 반영은 Map과
  PinVi를 함께 내는 한 번의 pair 회전으로 했다(회전 generation을 journal에 적는다).
  — 2026-11-18: Map #1516 → PinVi #784 머지, 한 pair 회전 t1118e(Map `8e90e56e` + PinVi `0a1d90c7`). journal 같은 날 절.
