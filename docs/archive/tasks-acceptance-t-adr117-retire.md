# tasks-acceptance 아카이브 — `T-ADR117-RETIRE` (완료)

> `T-ADR117-RETIRE`의 해제 조건 원문이다. 절은 닫혔고, live 문서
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

## T-ADR117-RETIRE

ADR-117(SH 스냅샷·스칼라 정책 경로 퇴역). 브랜치 `feat/adr117-retire-sh-snapshot`. 착수 조건: PR #1426(434) 머지 — 2026-10-28 충족(main `7d10d559`), PG18 기준(ADR-118) 위에서 재기준.

- [x] prod 읽기 전용 측정(2026-10-27): flag 3종 미설정(OFF), 활성 정책 0·epoch 0, attempt·스냅샷 표 0행, Airport·Rest
  run은 모두 manual(schedule 0건), 427 index 3개 100 MB `idx_scan`=0. 결과는 ADR-117 §1이다.
- [x] migration 435: 434 head 기준 보존 루틴 15개 hash 고정, #1424 433의 reset 함수·ACL 포함, prod 사전 조건 확인,
  대상 DROP(CASCADE 없음), P 공유 모드·regime 분기 제거, 1 s/30 s 상한, `SET ROLE ktm_feature_schema_owner`로 끝남.
  head-schema(pg_dump 18)·graph·receipts 갱신.
- [x] Python·Dagster·CI: ADR-117 §2.1 표의 모듈·env·스크립트·시험 삭제. 공유 P 호출자 0을 lock-order lint가 센다.
  지운 env는 설정돼 있어도 무시된다(기동 거부 같은 결박은 두지 않는다).
- [x] n150 CI-parity 4세션·CI 초록, 적대 리뷰 2인, ADR-117 §4 시험. ADR-115 머리말·T-CWRITE-01~09 대체 이관,
  journal·resume·CHANGELOG. 모두 #1432(2026-10-28 머지, PR 본문에 CI 9종 초록·리뷰 R1/R2 반영).
- [x] 배포(소유자): 419 runbook 순서로 대상 schedule 정지·in-flight 0 → pair 배포 → 표·index 부재와 적재 1회 초록을 journal에 적는다.
  2026-12-04 prod 읽기 전용(head 468): 표 10·index 3·regime 함수 부재, flag 3종 미설정, 10-28 뒤 load run 333건 done(journal 2026-12-04).
