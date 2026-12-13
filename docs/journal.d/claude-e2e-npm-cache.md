## 2026-12-12 — C7 Playwright executor의 `npm ci` layer를 commit build arg와 분리 + build 전 IO 가드

- 원인: `docker/c7-playwright.Dockerfile`이 `ARG C7_REPOSITORY_COMMIT`을 `npm ci` RUN 앞에 선언하고 그 RUN에서
  commit을 검사했다. BuildKit은 ARG 선언 뒤 모든 RUN에 값을 넣으므로 commit마다 의존성 layer가 다시 만들어졌다.
  n150 실측(main Dockerfile, 새 commit arg): build 342초, PSI io full 평균 52.3%·avg10 정점 81.0%, avg10 > 20%
  298초, sda 쓰기 3,184MB·읽기 1,710MB(IO 게이트 상한 20%).
- 변경: 설치 입력(루트·workspace manifest·lockfile·.npmrc·vendor tgz·verify 스크립트)만 COPY한 뒤 `npm ci` layer,
  그 뒤에 ARG·commit 검증 RUN·`c7-loopback-ui-proxy.mjs`·소스 COPY·LABEL. lockfile이 같으면 Docker layer cache
  (내용 주소)를 재사용하고 다르면 새로 설치한다. executor build 세 경로(`build-c7-playwright-image.sh`,
  tvn34c·clone acceptance 러너)는 시작 전 `~/io-guard.sh --wait`(`MAP_E2E_IO_GUARD`, `off`).
- 결과(n150, branch Dockerfile): 첫 build(layer 없음) 317초·평균 45.5%·쓰기 3,050MB, 이후 다른 commit arg
  두 번은 `npm ci` layer `CACHED` — 3초·16초, 쓰기 129·146MB(−95%), avg10 > 20% 0·10초.
- 시험: `tests/unit/test_c7_playwright_dependency_cache.py`(ARG가 설치 뒤, 설치 앞 COPY는 설치 입력만, commit
  검증·label 유지). 관련 계약 시험 140 통과(1건 `test_orchestrator_guardian_lock_is_not_inherited_by_external_child`는
  WSL 부하에서 실패 후 단독 재실행 통과).
- 다음: 머지 뒤 n150 executor build 첫 회가 layer를 만들고, 그 뒤 commit만 바뀐 build는 `CACHED` 확인.

root 계정에 가드가 없으면 커널 PSI의 IO full avg60을 확인한다. 상한을 넘거나 읽지 못하면 빌드를 보류한다.
