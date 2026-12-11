## 2026-12-12 — H1 1단계: API·UI HTTP healthcheck을 curl exec로, 30초 미만 주기 제거(T-H1-HEALTH-CURL)

- 근거: n150 운영 map-api는 30초마다 Python urllib, map-ui는 Node fetch probe를 새로 띄웠다(이미지에 curl 없음). 좀비 map-api
  3·map-ui 6. 점검 1회 자식 CPU(x86, 30회 평균): Python 25.8 ms·Node 29.5 ms·curl 5.9 ms.
- 이미지: API runtime apt 줄에 `curl`, UI runner는 `docker/install-healthcheck-curl.sh`(Common Node guard가 Node Dockerfile의
  RUN을 npm/npx·몇 data 명령·정적 sh 스크립트로만 받아서). 둘 다 `/usr/bin/curl`. 압축 크기 API +5.0 MB, UI +4.6 MB
  (unpacked +13.1 MB·+11.9 MB — Debian curl이 libcurl4·krb5·ldap 등을 끌고 온다).
- compose: API `http://127.0.0.1:${KOR_TRAVEL_MAP_API_PORT:-12701}/health`, UI `http://127.0.0.1:12705/login`(host overlay는
  `${KOR_TRAVEL_MAP_ADMIN_WEB_PORT:-12705}`) — 정본 argv(2xx만·3xx는 exit 47·1 MiB·4초·proxy 무시). UI는 `/`가 세션 없으면
  `/login`으로 307이라 옛 fetch(redirect 따라감)와 달리 `/login`을 본다. API·UI `init: true`. postgres·dagster webserver
  포함 모든 healthcheck 주기 ≥ 30초(start_interval로 기동은 빠르게). dagster webserver는 GraphQL 본문 검사라 Python 유지.
- 시험: `tests/unit/test_curl_healthchecks.py` — argv·init·주기 계약, 선언된 argv를 호스트 curl로 로컬 서버에 실행(200/204/299→0,
  302→47, 503→22, 잘림→18, >1 MiB→63, 정지→28 5초 안, 무출력, proxy env 무시), 이미지 curl 설치.
- 다음: 리뷰 → 머지 → 이미지 회전 → Manager compose map-api·map-ui healthcheck을 같은 argv로(Manager 몫, UI 경로 `/login`).
