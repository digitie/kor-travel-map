## 2026-12-12 — Map Dagster 부담 줄이기: sensor 간격·executor(common 0.1.0.dev5)·TourAPI 관광지 실패·dedup refresh 비교(MD)

- 근거(n150 읽기 전용, `dagster_shared`·`pg_stat_statements`): Map sensor 14개가 하루 약 4만 1천 tick(거의 전부
  건너뜀)을 공유 `job_ticks`에 남겼고 그 purge가 instance에서 가장 비싼 문장이었다. 7일 run: TourAPI 관광지 job
  7/7 실패(`Exceeded max_retries of 3`, run당 약 690초), `consistency_dedup_refresh` 하루 2,843초(그중
  `refresh_dedup_candidates` p50 2,780초).
- sensor 최소 간격: 큐 15→120초, worker 실패·operation 상태 일곱 개 30→120초, reconcile 30→300초, transport 실패·
  MCST 실패/취소 30→300초. 하루 약 40,900 → 8,200 tick. sensor별 근거는
  [dagster-boundary §9.2](architecture/dagster-boundary.md)와 각 상수 설명.
- executor: kortravelcommon을 0.1.0.dev5(`8216eeb`, tag `py-v0.1.0.dev5`)로 올리고 재시도 대기 없는 job(상태 job 12개·
  completion·worker·heartbeat 등)과 MOIS 소스 sync(`dagster_retry.retry_in_op`로 대기를 op 안에)를 in-process
  (`single_process_job`)로, 재시도 대기가 있는 async job은 기본 `RETRY_WAIT_EXECUTOR`로 둔다. 상태 job의 Valkey 재시도는
  op 안에서 기다리고 `seconds_to_wait=0`으로 요청한다. `consolidated_job`은 쓰지 않는다(상태 job cron이 다르고 job별
  실패·stale 경계가 있다). `tests/test_executor_selection.py`가 job마다 `executor_for`와 대조한다.
- TourAPI 관광지 실패 원인: 원천이 contentid가 빈 행을 준다(n150 실측 관광지(12) 선언 12,656 = 받은 12,656행, 그중
  "제주베니스랜드" 1행 contentid 없음). 완전성 검사가 고유 contentid만 세어 "12,656건 중 12,655건"으로 매일 실패했고,
  결정적 실패라 재시도 3회(60·180·420초 대기)가 690초를 썼다. contentid 없는 행을 선언 건수에 세고(상한 10행) 경고를
  남긴다. provider 라이브러리(python-visitkorea-api)는 원천 값을 그대로 옮기므로 고칠 것이 없다(ADR-004).
- dedup refresh: 탐색 반경 없는 점수 비교(34쌍 중 17쌍)가 순수 Python 전수 비교였다(하루 5억 5천만 쌍, TourAPI 1만 ×
  MCST 4만 한 쌍이 4억). 600 m 격자 + 정규화 이름 색인으로 후보가 될 수 있는 쌍만 비교한다 — 반경 밖·이름 다름이면
  점수 상한이 0.65 밑임을 가중치에서 다시 확인하고, 아니면 전수로 돈다. 운영 feature를 읽기 전용으로 받아 대조:
  비교가 있는 16쌍(1쌍은 오른쪽 0건)의 후보 목록이 전수와 같고 비교 시간 약 3,117초 → 6.5초(WSL). DB 쓰기
  경로(큐 upsert)는 건드리지 않았다(MDB 몫).
- 리뷰(#1644 적대 2인) 반영: contentid 없는 행은 이름·주소·좌표 키로 한 번만 센다(불안정한 페이지의 중복이 빠진
  행을 가리지 않게). 상태 sensor 처리량은 tick당 run 5건(panel-only 포함) → 상태마다 시간당 약 150 run(n150 최대
  61/시간). `docker-app.md` reconcile 대기 330초 → 최악 약 600초, live spec 주석 15초 → 120초.
- 다음: 배포 뒤 n150에서 `job_ticks` 24시간 tick 수·purge 문장 시간을 다시 잰다 — Manager #686(12-12 n150 설치)이
  tick 보존을 바꿔 tick당 DELETE가 3 → 2회가 됐으므로 #686 뒤 기준선과 비교한다(절감 전부를 tick 수에 돌리지 않는다).
  `consistency_dedup_refresh` 실행 시간도 잰다. TourAPI 관광지 job은 12-02 뒤 첫 성공이라 그 사이 목록에서 빠진
  관광지가 은퇴할 수 있다 — 배포 때 감독하에 수동 실행하고 은퇴 건수를 확인한다. common `retry_in_op`이 async op를 받게 되면 `cache_target_snapshot_gc`(하루 24회)와
  maintenance·적재 asset도 in-process로 옮긴다.
