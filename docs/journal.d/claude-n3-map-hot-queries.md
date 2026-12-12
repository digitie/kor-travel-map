## 2026-12-12 — N3-MAP: n150 delta 창 hot query 순위·code-server profile, reconcile page 하한 술어

- 측정(n150 읽기 전용, map `f2dabd5d`·474 배포 뒤): delta 창 A2 05:56 → B 06:58(1.03 h, TourAPI 관광지 감독 run 05:19~05:54는
  뺐다). `kor_travel_map` 적재 쓰기는 창 안에서 WAL 4 MiB/h로 작다. 창 안 1위는 관리자 화면 읽기(bbox `geo_hits` 1.7 s×179,
  이름 정렬 목록 4.7 s×49)였다. `dagster_shared`는 tick INSERT 673/h(배포 전 누적 평균 약 2,150/h, instance 전체).
- code-server py-spy(65분, `--subprocesses --nonblocking`, 호스트 venv): 대기 frame을 뺀 활성 표본 중 run 시작(spawn·import·
  Definitions 재구성) 42%, reconcile sensor의 run storage 읽기 12%, op 계산 7%. 앱 쪽 parsing·pydantic 열점은 없다.
  cgroup CPU는 배포 전 평균 16.9% → 창 안 9.3%(1코어 기준).
- 변경: reconcile sensor의 Dagster insertion page에 결과를 바꾸지 않는 하한(`status IN 전부 AND update_timestamp > watermark run
  생성 − 1시간`)을 준다. n150 같은 질의 EXPLAIN 6회: 약 92 ms·84,173 buffers → 0.23 ms·42 buffers. 규칙은
  `architecture/performance.md` §8.2a.
- 다음: 배포 뒤 `dagster_shared` delta 창에서 그 문장의 call당 buffers가 두 자리인지 본다(T-N3-MAP).
