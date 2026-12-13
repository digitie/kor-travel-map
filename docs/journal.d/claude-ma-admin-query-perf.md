## 2026-12-12 — MA: 관리자 지도 집계·목록 느린 질의 1차 구현(인계)

- 원인(n150 읽기 전용 prod `EXPLAIN`): 관리자 시도 집계가 kind 필터(UI 기본 `notice`)와 무관하게 route geometry 표 전체(179 MB,
  7.2만 행)를 훑으며 `ST_Intersects`·`ST_Intersection`을 계산했다 — subtype GiST가 공개 부분 색인이라 관리자 bbox는 못 탄다.
  이름 정렬 목록의 훑기 경로는 드문 q·kind 조합에서 정렬 색인을 끝까지(61만 행) 걸었다.
- 변경: geometry 갈래에 bind 전용 kind 판정(One-Time Filter), `feature_cluster_points` 관리자 부분 GiST(479) 후보, bbox 안 geometry는
  저장된 `marker_point`, 가로지르는 것만 교차 계산. 목록은 정렬 색인 2만 행 걸음 뒤 덜 차면 집합 계획으로 다시 묻는다.
- 로컬(PG18 tmpfs, 합성 61만 Feature·route 7.2만) 집계 p50: 시도 notice 1,957 → 58 ms, 시도 전 kind 4,160 → 1,355 ms, 시도 route
  4,708 → 544 ms. prod `EXPLAIN`(notice): cost 872k → 23.6k(geometry 갈래 `One-Time Filter: false`).
- 478 뒤에 479를 연결하고 스키마와 이력 그래프를 다시 생성했다. 목록 상한 초과 시 걸음 계획으로 넘어가는 회귀 검사를 갱신했다. 실측은 PR 본문에 기록한다.
