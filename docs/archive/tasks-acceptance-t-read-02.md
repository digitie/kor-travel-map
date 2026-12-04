# tasks-acceptance 아카이브 — `T-READ-02` (완료)

> `T-READ-02`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-READ-02

[읽기 성능 계획](/docs/reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [x] 미들웨어가 요청 도착 시각을 `request.state.started_monotonic`에 적는다(시험).
- [x] 지표 flag가 꺼져 있어도 요청 시간이 문턱(기본 1초) 이상이면 route template·status·시간·DB 문장 수·DB 시간 합·
  request id가 한 줄로 남는다(주입한 느린 질의로 시험). 그 줄에 query string·header 값·좌표가 없다.
- [x] `/metrics`에 pool 대기 histogram(pool의 `_do_get` 시간)과 사용 중 연결 gauge가 나온다. 세션 의존성은 연결을 미리
  꺼내지 않는다 — pool 크기 1에서 인증 세션과 읽기 세션이 차례로 동작하는 시험이 통과한다.
- [x] 기본 설정에서 요청당 추가 DB 왕복이 0이다(문장 수 시험). OpenAPI 세 파일이 바뀌지 않았다.
  — 2026-11-18: `packages/kor-travel-map-api/tests/test_request_timing.py`, `tests/integration/test_api_request_timing.py`.
- [x] 배포 뒤 운영 로그에서 1초 넘는 요청 줄을 확인해 journal에 배포 generation과 함께 적었다.
  — 2026-11-19: 2026-11-18 운영 `map-api` 로그(t1118a 이후 generation, 지금 t1118e)에
  `slow_request route=/v1/features/in-bounds … duration_ms=6996` 줄들. journal 2026-11-19 절.
