## 2026-12-17 — Dagster schedule 합치기 기본화(공용 schedule_factory)

- **CHANGED** 모든 Map Dagster schedule이 공용 `schedule_factory`로 만들어지고, 같은 job의 run(수동 run 포함)이 대기·실행 중이면 그 tick을 합친다(전에는 MOIS 월간·산사태 예보 두 개만). KNPS dataset별 schedule(같은 job 공유)은 그대로 합치지 않는다. cron 최소 간격 세 배(하한 30분)보다 오래 QUEUED인 run 하나만 남으면 한 번 더 띄운다. schedule 이름·cron·기본 상태·tag는 그대로다.
