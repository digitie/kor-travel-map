# tasks-acceptance 아카이브 — `T-PG18-CI` (완료)

> `T-PG18-CI`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-PG18-CI

공용 PG 16→18(2026-10-27, Manager #562, pg_upgrade --link). prod Map은 업그레이드된 DB에서 정상(map-api 기동·`/health` 200,
리허설 행 수·amcheck 일치)이지만 **빈 DB 재구축과 catalog를 들여다보는 이후 migration**은 PG18에서 검증된 적이 없다.

- [x] ADR-007 개정 — ADR-118(proposed)이 기본 lane 전환을 결정했다: CI 통합 suite는 공용 instance digest
  (`postgis/postgis:18-3.6@sha256:4a43e3c3…`, glibc) 한 lane이다. alpine 18 lane은 두지 않는다(prod가 glibc다). PR #1431.
- [x] CI에 그 lane(`pytest integration (PostGIS, pg18)`)이 있고 초록이다. n150 CI-parity 4세션 2026-10-28 초록(통합
  1988 PASS/23 skip), #1431 머지 때 GitHub 초록, 2026-12-03 main `8d34cce`(head 468)도 초록(journal 2026-12-04).
- [x] 그 lane이 드러낸 PG16 가정을 고쳤다 — `400_schema_baseline` fresh guard(`attstattarget` NULL, 소유자 `MAINTAIN`,
  contype `'n'`), catalog 해시의 contype `'n'`, `ON DELETE RESTRICT` 23001, parent420 ACL digest. `pg_database.daticulocale`
  (PG17 `datlocale`)은 #1429에서 고쳤다.
- [x] PG16 산출물의 major 의존을 정리했다 — `alembic/head-schema.sql`은 pg_dump 18로 재생성, target fingerprint 7축은 PG18에서
  같은 값으로 재현(environment에 기록).
- [x] PROJ 7.2.1 → 9.8.1(PostGIS 3.5.2 → 3.6.4) — `docs/runbooks/coord-5179-proj-pin.md` §3 drift 검사를 prod에서 읽기 전용으로
  한 번 돌려 `drifted = 0`을 journal에 적는다(0이 아니면 §4). 2026-10-28 n150 prod(PG 18.6·PostGIS 3.6.4·PROJ 9.8.1)
  전수 252,447행 `drifted = 0`, `max_drift_m` 1.63e-9 — §4 불필요(journal 2026-10-28).
