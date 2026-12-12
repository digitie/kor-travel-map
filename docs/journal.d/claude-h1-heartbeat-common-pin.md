## 2026-12-12 — H1 2단계: kortravelcommon heartbeat pin, standalone code-server를 heartbeat 래퍼로(T-H1-HEALTH-CURL)

- 근거: Dagster code-server inline probe는 점검마다 Python+grpc를 새로 띄운다(점검 1회 자식 CPU 81.5 ms, n150 0.49초) —
  부하 때 probe 자체가 timeout나 멀쩡한 서비스를 unhealthy로 만든다. kor-travel-common PR #111(0.1.0.dev6, 미머지)의
  `kortravelcommon.heartbeat`·`dagster_heartbeat:code_server_probe`가 판정을 code server 프로세스 안 스레드로 옮긴다.
- pin: API·Dagster 패키지의 kor-travel-common을 `aefdc86`(dev3) → `cda3c1a`(PR #111 head, dev6, Breaking 없음).
- entrypoint 봉인: production에 `/usr/local/bin/python -m kortravelcommon.heartbeat run --file /tmp/kt-heartbeat --probe
  kortravelcommon.dagster_heartbeat:code_server_probe -- /usr/local/bin/dagster code-server start -h 127.0.0.1 -p <port> -m
  kortravelmap.dagster.definitions` 18-argv 하나를 더 받는다(인터프리터를 빼고 `python -I`로 실행). 옛 9-argv
  `/usr/local/bin/dagster code-server start …`도 그대로 받는다 — Manager compose 전환과 이미지 회전 순서를 묶지 않는다.
- standalone compose code-server: 위 command, healthcheck `find /tmp/kt-heartbeat -mmin +2 -exec false {} +`,
  `restart: unless-stopped`(probe가 장기 실패 때 PID 1을 끝낸다 — 종전 standalone은 판정만 했다).
- 다음: Common #111 머지 → merge commit으로 재pin → 리뷰 → 머지 → 이미지 회전 → Manager compose code-server 전환(Manager 몫).

- 2026-12-12 적대 리뷰 반영: Common py-v0.1.0.dev6 `cda3c1a`로 재핀, 로컬 code-server healthcheck은 파일이 낡았을 때만 `heartbeat check --escalate-*`를 띄워 정지한 프로세스를 SIGKILL한다(바깥 escalation).
- 2026-12-12 dev7 재핀: Common py-v0.1.0.dev7(`088fa94`, 앞 컨테이너 실행·앞 부팅 파일로는 escalation하지 않는 수정 + 운영 콘솔 P0). entrypoint의 heartbeat 래퍼 두 분기는 preflight 전에 `/tmp/kt-heartbeat`를 지운다(같은 리뷰 P1, dev7과 무관하게 고리를 끊는다).
