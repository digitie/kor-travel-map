## 2026-12-17 — ci workflow 단축: unit pytest xdist 병렬 + integration을 unit에서 분리 + 문서·frontend PR integration 건너뛰기

- 측정(성공 런 20개, `gh run view --json jobs`): `ci` wall 중앙값 55.8분·최대 70.7분, 첫 job 대기 중앙값 0.3분.
  임계 경로는 `pytest (Python 3.13)` 26~40분 → `pytest integration` 16~18분 직렬이었다. unit job 안에서
  `Run kor-travel-map-api unit tests` 하나가 18~29분(2,087건, 시험마다 `create_app` 약 1.3초 — route ~500개의
  FastAPI 의존성 분석), unit+lint 5~7분, dagster 2~3분. 다른 workflow(lint 1.4·openapi 1.0·frontend 3.9·
  docker-images 5.4·공통 정책 1.6분 중앙값)는 job 자체가 짧고 최대값은 runner 대기(최대 12~24분)였다 —
  `ci`가 job 다섯 개로 runner를 30~40분씩 잡는 것이 계정 동시 실행 한도를 채운 몫이 크다.
- 변경(`.github/workflows/ci.yml`):
  - unit의 세 pytest를 `-n auto --dist loadfile`로(공개 저장소 runner 4 vCPU). dev extra에 `pytest-xdist>=3.6`.
  - integration 실행 job은 `needs: unit`을 버리고 `changes`만 기다린다. 이름은
    `pytest integration run (PostGIS, pg18)`, coverage는 `--cov-fail-under=0`으로 원시 데이터만 보존.
  - 새 판정 job `integration-gate`가 required check 이름 `pytest integration (PostGIS, pg18)`을 낸다 — 실행 결과
    판정(`scripts/ci_integration_scope.py verdict`) 뒤 unit 3.13 + integration 원시 coverage를 `coverage combine`해
    pyproject `fail_under=80`을 판정한다(종전 `--cov-append`와 같은 합산).
  - `changes` job(`scripts/ci_integration_scope.py scope`)이 PR 머지 커밋의 `HEAD^1..HEAD` 경로가 전부 문서
    (`docs/backup-restore.md` 제외 — 통합 시험이 읽는다)·`changelog.d/`·admin frontend·map-marker-react·frontend
    workflow일 때만 integration 실행을 건너뛴다. push와 판정 실패는 언제나 실행. 최근 머지 PR 60개 중 8개가 해당.
- concurrency: 여섯 PR 차단 workflow 모두 group을 `workflow + (PR 번호 || ref)`로, `cancel-in-progress`를
  `github.event_name == 'pull_request'`로 — 대체된 PR run은 취소하고 main push는 취소하지 않는다(종전 다섯은 ref
  단위 `true`라 main push끼리도 취소했고, 공통 프론트엔드 정책 workflow는 concurrency가 없었다). 가벼운 workflow의
  path filter는 넣지 않았다 — `openapi`·`frontend`·`docker-images`는 required/legacy check라 저장소 시험이 `paths:`
  부재를 고정한다(`test_openapi_and_frontend_workflows_create_checks_for_every_pr`, `test_the_workflow_has_no_path_filter`).
- 시험: `tests/unit/test_ci_integration_scope.py`(허용 목록·판정·통합 시험이 읽는 문서 탐지), `test_ci_workflows.py`
  구조 단언 갱신, `test_gate_script_mirrors_ci.py` 면제 두 건(job 간 배선·coverage 합산 — `mv `와 같은 이유).
- 다음: 머지 뒤 실제 런의 job·step 시간으로 전후를 비교한다. integration(17분)이 새 임계 경로면 후속 PR에서
  worker별 PostGIS 컨테이너로 xdist 병렬화를 시도한다(파일 사이 상태 의존 여부를 CI로 확인).
