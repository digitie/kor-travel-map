# tasks-acceptance 아카이브 — `T-READ-03` (완료)

> `T-READ-03`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-READ-03

[읽기 성능 계획](/docs/reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다. 운영 반영은 PinVi `T-READ-PIN-04` 뒤다.

- [x] OpenAPI 세 파일이 바뀌지 않았다(`export_openapi.py --check`). 바꿔야만 한다면 이 작업을 멈추고 계획 §8.1의
  "Map+PinVi 한 회전"으로 다시 계획한다.
  — 2026-12-04: #1515 "OpenAPI 불변", CI `openapi-drift` gate.
- [x] `get_read_snapshot_session`·`get_session`과 엔진의 `pool_timeout`이 바뀌지 않았다. 그 의존성을 쓰는 admin·ops·service
  route의 transaction에는 `statement_timeout`이 걸리지 않고(`SHOW statement_timeout` 시험) 57014는 종전처럼 처리된다.
  — 2026-12-04: #1515 머지 시험(`tests/integration/test_api_public_read_deadline.py`)이 고정, 운영 t1118e 이후 계속 실림(지금 generation `36bfd323`(Map #1608, 2026-12-03 11:34Z 기동)). `test_legacy_session_route_has_no_statement_timeout`.
- [x] 범위 안 route의 격리 수준이 바뀌지 않았다(route별 옛 의존성 → 새 의존성 대응 표를 PR에 붙였다).
  — 2026-12-04: #1515 본문 — 배선 표는 단위 시험이 고정, 표 원문은 journal 2026-11-18 T-READ-03 항목.
- [x] 문장 둘이 각각 예산 가까이 걸리는 주입 시험에서 요청 전체가 예산 + 0.5초 안에 503 `READ_TIMEOUT`으로 끝난다
  (문장마다가 아니라 요청 마감이다). 503 뒤 그 연결이 풀에 돌아와 다음 질의가 성공한다.
  — 2026-12-04: `test_request_deadline_spans_statements_and_returns_connection`(#1515).
- [x] pool을 다 쓴 상태의 공개 읽기가 대기 상한 + 0.5초 안에 503 `POOL_BUSY`이고, 그 뒤 pool의 체크아웃 수가 원래대로
  돌아온다(연결 누수 없음). 같은 상태의 admin route는 종전 대기 동작 그대로다. 공개 읽기 전용 엔진으로 갔다면 Map
  API의 최대 연결 수가 15를 넘지 않는다.
  — 2026-12-04: `test_pool_exhaustion_is_pool_busy_without_leaking_and_legacy_route_waits`(#1515, 별도 엔진 없음).
- [x] `GET /v1/public/festivals/monthly`는 긴 예산(기본 14초)을 쓴다 — 5초 걸리는 주입 질의가 200이다.
  — 2026-12-04: `test_slow_budget_dependency_allows_longer_query`(#1515).
- [x] batch route의 57014는 `READ_TIMEOUT`으로 나온다(`FEATURE_BATCH_UNAVAILABLE`가 가로채지 않는다).
  — 2026-12-04: `test_batch_statement_cancel_is_read_timeout`(#1515).
- [x] 마감이 없는 호출자(Dagster·CLI)가 부른 `search_features`는 `statement_timeout`을 바꾸지 않는다(시험). 예산 0이면
  종전 동작과 같다.
  — 2026-12-04: `test_search_features_without_deadline_keeps_statement_timeout`·`test_zero_budget_restores_previous_behaviour`.
- [x] 운영 반영 전에, 운영 PinVi 이미지의 commit이 `T-READ-PIN-04`의 머지 commit을 포함하는지 확인했다. 두 배포
  generation을 이 저장소 journal 한 곳에 적었다.
  — 2026-11-18: PinVi `c21d9c5e`(t1118a)가 `c0090296`을 포함, Map 반영은 t1118e(Map `8e90e56e`). journal 같은 날 절.
