## 2026-12-12 — Map Dagster sensor 간격·executor·TourAPI 관광지·dedup refresh

- **CHANGED (Dagster)** sensor 최소 간격을 늘렸다 — 갱신 요청 큐 15→120초, worker 실패·operation 상태 30→120초, reconcile 30→300초, transport·MCST 실패 30→300초. 갱신 요청이 worker run이 되기까지 최대 2분 걸린다.
- **CHANGED (Dagster)** kortravelcommon 0.1.0.dev5. 재시도 대기 없는 job(transport·weather 상태 job 등)과 MOIS 소스 sync는 run 하나 = 프로세스 하나(in-process executor)로 돈다.
- **FIXED (Dagster)** `feature_place_visitkorea_tourist_attractions_job`이 원천의 contentid 없는 행 하나 때문에 매일 "부분 snapshot"으로 실패하던 것을 고쳤다.
- **CHANGED** 탐색 반경 없는 dedup 후보 비교가 결과는 같게 600 m 격자·이름 색인 쌍만 비교한다(`consistency_dedup_refresh` 비교 약 3,100초 → 수 초).
