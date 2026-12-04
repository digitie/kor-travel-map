# tasks-acceptance 아카이브 — `T-DEDUP-REFRESH-DEPLOY` (완료)

> `T-DEDUP-REFRESH-DEPLOY`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-DEDUP-REFRESH-DEPLOY

배포 뒤 운영자가 `consistency_dedup_refresh`를 한 번 수동 실행해(또는 다음 05:45 KST schedule run) 아래를 기록한다.

- [x] `refresh_dedup_candidates` SUCCESS(시도 1회), metadata `failed_scope_count=0`, `stale_dropped` 값 기록.
  — 2026-12-04 prod 읽기 전용: 수동 run `54b1c83b`(2026-12-01 00:12Z)와 뒤 schedule run 셋(12-01·02·03 20:45Z) 모두 SUCCESS. `54b1c83b`: 재시도 없음(`dagster/max_retries` 0), `failed_scope_count` 0, `stale_dropped` 0,
  후보 11,347·큐 삽입 2,901·갱신 7,477.
- [x] `run_consistency_check`가 run의 첫 step이고 `ops.feature_consistency_reports`에 새 행이 생겼으며 `summary.by_code`에
  F1~F10이 모두 있다. 그 step 소요 시간을 기록한다(F10은 prod 첫 실행).
  — 2026-12-04: `54b1c83b` 첫 step `run_consistency_check` 19.8 s, 보고 `4185f9ce`의 `by_code` F1~F10·F2G 전부, F10 0.
- [x] run 전체 시간이 3시간(`MAX_RUNTIME_SECONDS_TAG` 10800) 미만이고 Postgres 로그에 idle-in-transaction 종료가 없다.
  — 2026-12-04: 44분(`54b1c83b`), schedule run 38~51분. 공용 PG 로그 2026-11-30 이후 `idle-in-transaction` 0줄.
