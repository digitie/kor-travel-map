# 운영 이벤트 원장 잠금 비용 실측 (2026-12-12, T-OPS-CONSOLE P1)

공용 운영 콘솔 설계(kor-travel-common `docs/architecture/ops-console.md` §5.7, ADR-022)의 P0 측정 항목을 Map
원장(alembic `475_ops_event_ledger`)에 대고 잰 기록이다. 원시 결과는
[`ops-ledger-lock-measurement-2026-12-12.json`](ops-ledger-lock-measurement-2026-12-12.json), 재현 스크립트는
[`scripts/measure_ops_ledger_lock.py`](../../scripts/measure_ops_ledger_lock.py)다.

## 환경과 방법

- **개발 장비, n150 아님**: AMD Ryzen 7 7840HS(16 thread), WSL2, `postgres:18`(18.7) 컨테이너 `--memory 512m`,
  `shared_buffers=64MB`, 기본 `synchronous_commit=on`·`fsync=on`. 디스크는 WSL ext4(가상 디스크) — WAL fsync가
  n150 SATA SSD와 다르다. n150급 수치는 배포 뒤 같은 스크립트로 다시 잰다(아래 "남은 일").
- 원장 DDL은 고정한 common(060ee84) `ledger_upgrade_sql` 그대로, transaction당 한 번 emit 함수와 topic statement
  trigger는 475 본문을 스키마(`ops_bench`)만 바꿔 썼다.
- **잠금 획득 시각** = `ops_event` BEFORE INSERT statement trigger(반영 함수가 원장 잠금 바로 뒤에 INSERT한다).
  **대기 시작** = writer가 COMMIT 직전 같은 연결에서 읽은 `clock_timestamp()`, **해제** = COMMIT 직후의
  `clock_timestamp()`. 그래서 보유 시간은 왕복 하나(로컬 ~0.1 ms)만큼 과대 추정이고, 대기 시간에는 원장
  trigger의 두 번 미루기와 COMMIT 처리 앞부분이 들어 있다.
- writer 4개가 각 250번(총 1,000 commit) 이벤트 하나를 내는 짧은 RC transaction을 동시에 commit했다. 대조군은 같은
  writer가 이벤트 없이 한 행을 쓰는 commit이다.
- 긴 적재 transaction은 topic 원본 표에 statement trigger가 걸린 INSERT를 5,000번 한 뒤 열린 채로 있고, 그동안 위
  writer 1,000 commit이 돈다. 그다음 긴 transaction이 commit한다(RR·RC 각각).

## 결과

| 항목 | p50 | p99 | max |
|---|---|---|---|
| 대조군 commit(이벤트 없음) | 4.42 ms | 17.28 ms | 64.12 ms |
| 이벤트 commit 지연 | 7.88 ms | 12.60 ms | 22.05 ms |
| 원장 잠금 대기 | 4.52 ms | 8.90 ms | 18.60 ms |
| 원장 잠금 보유 | 3.75 ms | 6.48 ms | 10.90 ms |
| 긴 RR 적재가 열린 동안 writer commit | 6.70 ms | 10.58 ms | 18.83 ms |
| 긴 RR 적재가 열린 동안 잠금 보유 | 3.18 ms | 4.98 ms | 7.01 ms |
| 긴 RC 적재가 열린 동안 writer commit | 7.81 ms | 11.23 ms | 16.46 ms |

- **이벤트 commit의 지연 증가**: p50 +3.5 ms(4.4 → 7.9 ms). 대부분이 잠금 구간 안의 WAL flush다 — 이벤트 commit
  하나당 WAL fsync **0.92회·2.59 ms**(`pg_stat_io` wal, `track_wal_io_timing`). `synchronous_commit=on`이라 flush가
  직렬 구간 안에 든다(설계 §5.7 "비용과 실패 정책").
- **긴 적재 transaction은 다른 writer를 막지 않는다**: 열린 동안 writer commit p99는 10.6 ms(RR)·11.2 ms(RC)로
  긴 transaction이 없을 때(12.6 ms)와 같다. statement trigger 5,000번이 원장 pending에 남긴 행은 **1개**다
  (transaction·topic당 한 번 — GUC 표식). 458의 topic 행 잠금처럼 commit까지 쥐는 공유 잠금이 없다.
- **긴 적재의 commit**: RR 5.0 ms(대기 1.8 ms·보유 3.8 ms), RC 6.1 ms(대기 1.9 ms·보유 4.8 ms). 이벤트가 하나라
  짧은 writer와 같은 크기다.
- **브리지식 catch-up(이벤트 500개, dedupe_key)**:

| 경로 | subtransaction | 보유 | commit |
|---|---|---|---|
| RC(한 문장 `ON CONFLICT`) | 0 | 27.4 ms | 28.7 ms |
| RR, 충돌 없음(`NOT EXISTS` 한 문장, 예외 블록 1개) | 1 | 31.2 ms | 33.1 ms |
| RR, 내 snapshot 뒤 commit된 같은 dedupe_key 5개(23505 → 행 단위 fallback) | **64+(overflow)** | 67.3 ms | 73.5 ms |

  RR fallback은 설계가 예고한 대로 행마다 subtransaction을 만들어 suboverflow에 들어간다. Map에서 dedupe_key를 쓰는
  생산자는 POI target receipt(API, READ COMMITTED, 쓰기마다 다른 key) 하나뿐이고 PR2 브리지도 RC다 — RR 생산자(긴
  적재)는 dedupe_key 없이 trigger로만 낸다. 그래서 Map 경로에서 fallback은 나지 않는다.

## 판정

- 설계 수용 기준(원장 잠금 대기는 반영 단계 `lock_timeout` 30초, 실제 상한 min(앱 `statement_timeout`, 30초)) 대비
  보유·대기 p99가 수 ms라 여유가 크다. 이벤트 commit 하나당 +3~4 ms는 WAL flush가 잠금 안에 드는 대가다.
- 긴 적재 transaction이 원장 때문에 다른 쓰기를 막는 경로는 없다(458에서 고친 문제가 되살아나지 않는다).
- ADR-022를 다시 열 근거는 이 장비에서는 없다.

## 남은 일

- n150(4코어, SATA SSD, 공용 PG18 instance)에서 같은 스크립트로 다시 잰다 — WAL fsync가 이 장비보다 길면 보유
  시간이 그만큼 늘어난다. 배포 뒤 조정자가 `--writers 2 --iterations 200` 정도로 빈 DB에서 돌린다(운영 DB 금지).
- 브리지 GraphQL 비용·tail 조회 비용은 PR2(브리지) 측정 항목이다.
