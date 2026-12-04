# tasks-acceptance 아카이브 — `T-READ-01` (완료)

> `T-READ-01`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-READ-01

[읽기 성능 계획](/docs/reports/2026-11-17-read-performance-plan.md) §8이 변경 내용·의존·배포 단위·검증·위험을 적는다. 해제 조건은 이 절이 소유한다.

- [x] harness의 DB 연결이 운영 API처럼 `jit=off`이고 문장 상한 30초가 걸려 있다(설정을 확인하는 시험). probe는 DB
  연결이 없고 service token을 출력·파일에 남기지 않는다(시험).
  — 2026-11-18: `tests/unit/test_perf_tier2_release_harness.py`·`tests/unit/test_read_path_probe.py`.
- [x] harness가 `--skip-seed`로 운영 DB에서 viewport 13개(기존 6 + 지역 검색 2·시군구 집계·서울시청 zoom 12와 13의
  읍면동 집계·개별 행 500건·상세 1건)의 p50·p95·shared read blocks p95·응답 bytes를 `--output` 파일로 낸다.
  — 2026-11-19: [읽기 기준선](/docs/reports/2026-11-19-read-baseline.md) §3, `reports/2026-11-19-read-baseline/{quiet,loaded}/harness.safe.json`.
- [x] 지역 검색 SQL은 `_resolve_search_region`·`_search_region_arms`·`_search_region_params`·`_search_score_sql`로 만든
  것이다. 전처리 질의 셋의 시간과, 빼고 재는 방식의 이름 정규화 비중((전체 − `compacted`·`hits` 식을 상수로 바꾼
  변형) / 전체, 30회 p50)을 적는다.
  — 2026-11-18: 도구는 됐다(13개 viewport·`--output`·네 함수로 만든 지역 검색 SQL·전처리 셋·빼고 재는
  변형 — `scripts/perf_tier2_release_harness.py`). 운영 수치는 소유자가 잡을 조용한 창에서 잰다(계획 "소유자
  결정 (2026-11-18)" 절) — 그때 이 항목과 위 항목을 닫는다.
  — 2026-11-19: 운영 수치는 보고서 §5(전처리 셋·이름 정규화 비중, 두 run).
- [x] HTTP probe가 같은 요청을 30회씩 재고 묶음마다 PSI io `some` avg60을 함께 적는다.
  — 2026-11-19: 보고서 §4, `probe-{1,2}.safe.json`(9 case × 30회, case마다 PSI 전후).
- [x] 계획 §8.1의 조용한 창 절차로 잰 수치와 적재 중 수치가 보고서(`docs/reports/<날짜>-read-baseline.md`와
  `.safe.json`)에 있다. 7일 안에 조용한 창을 얻지 못했으면 가장 낮은 PSI에서 잰 값과 그 PSI를 적고, 뒤 작업을
  진행할지에 대한 소유자 결정을 journal에 적었다. 언제·어느 배포 generation에서 쟀는지 적는다.
  — 2026-11-19: 2026-11-18 22:37~22:54Z, generation t1118e(Map `8e90e56e`). 조용한 창은 소유자 승인 아래 공용 Dagster
  schedule·sensor 69개 정지·active run 0·PSI avg60 0.00~0.17, 적재 중은 다른 tenant run 4개와 겹친 run(PSI 최대 1.70).
  30분 사전 관측은 하지 않았다(보고서 §2).
- [x] 보고서가 `T-READ-05`(5%)·`T-READ-06`(30%)의 채택 판정을 적는다. 조용할 때와 적재 중의 판정이 갈리면 소유자가 정한다.
  — 2026-11-19: 보고서 §5·§7 — `T-READ-05` 채택 안 함, `T-READ-06` 채택. 두 창의 판정은 갈리지 않았다.
