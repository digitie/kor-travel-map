# tasks-acceptance 아카이브 — `T-READ-12` (완료)

> `T-READ-12`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-11-29).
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

## T-READ-12

2026-11-21 운영 읽기 전용 조사의 발견이다. `/v1/features/in-bounds` zoom 7 sido 집계가 같은 연결의 asyncpg prepared
statement **6번째 실행부터**(`plan_cache_mode=auto`) custom plan(Parallel Seq Scan on `feature_cluster_points` +
HashAggregate, 147–191 ms)에서 generic plan(`idx_feature_cluster_points_coord_gist` 직렬 scan, 추정 rows=1,
685–902 ms)으로 넘어갔다. 운영 정상상태 ~630 ms, 꼬리 1–4 s, read_timeout 503 하나. 세션에서
`SET plan_cache_mode = force_custom_plan`이면 146–154 ms(계획 비용 약 7 ms). harness·tier-1 gate는 매번 `EXPLAIN`으로
계획해 이 전환을 볼 수 없다.

구현(PR): `_CLUSTER_HASH_AGGREGATE_ON_SQL`/`_OFF_SQL`이 `enable_sort`와 함께 `plan_cache_mode`를 `force_custom_plan`으로
두고(transaction-local) 집계 뒤 직전 값으로 되돌린다. harness·tier-1 gate는 같은 상수를 import한다.
`scripts/read_path_probe.py`는 case마다 warm-up(기본 6 × pool 15 = 90건)을 먼저 보낸다.

- [x] 같은 연결에서 sido 집계를 8번 돌려도 prepared statement의 `generic_plans`가 늘지 않고, 그 문장의 EXPLAIN이
  HashAggregate·좌표 GiST 없음이다(`tests/integration/test_cluster_rollup_equivalence.py`, 전 kind·point-only). 고침을
  되돌리면(`force_custom_plan` → `auto`) 빨개진다.
- [x] 설정 두 개가 집계 뒤 직전 값(`on`·`auto`)으로 돌아온다(같은 파일 scoping 시험).
- [x] 운영 회전 뒤 warm-up 포함 probe(`--warmup-per-case` 기본값)로 zoom 7 집계 서버 p50이 200 ms 안팎이고 연결 나이와
  무관함을 journal에 적었다(언제·어느 배포 generation).
  — 2026-11-22 02:49Z(tread1122a), 회전 t1122a(Map `7a44cf94` — api·ui·dagster-code-server 이미지 revision 일치, 배포
  코드에 `force_custom_plan` 확인). 조용한 창(공용 Dagster instigator 69개 정지, run 0)에서 probe `--warmup-per-case 90`·
  30회: zoom 7 sido 집계 server p50/p95 **185/642 → 158/191 ms**(이전 tread1121c). warm-up 90건이 pool 15 연결마다 6번째
  실행을 넘긴 뒤라 p95가 custom plan 범위에 머문 것이 연결 나이와 무관하다는 근거다. journal 2026-11-23 절.
