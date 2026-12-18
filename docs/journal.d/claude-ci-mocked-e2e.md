## 2026-12-18 — admin mocked e2e 전체 suite를 CI job으로 실행(`admin mocked e2e`)

- 배경: CI는 mocked e2e를 `e2e:list`(로드 검사)로만 돌려 spec이 화면 변경을 따라가지 못하고 묵었다(#1686에서 327개 중
  92개 실패 정리). 소유자 결정으로 mocked suite를 CI에서 **실행**한다.
- `frontend.yml`에 job 셋 — `mocked e2e 범위 판정`(`scripts/ci_mocked_e2e_scope.py scope`) → `admin mocked e2e run`
  (관련 경로가 바뀐 PR과 모든 push) → 판정 job **`admin mocked e2e`**(언제나 check를 낸다, ci.yml integration 판정과 같은
  모양). branch-protection runbook의 required 목록에 넣었다.
- 실행은 `scripts/ci-mocked-e2e.sh` 하나(CI·로컬 공용): Playwright 공식 이미지 `v1.65.0-noble`(digest 고정, `@playwright/test`
  선언·lock 판과 다르면 시작 전 실패) 안에서 frontend 이미지와 같은 node digest의 exact Node로 저장소 checkpoint runner
  (`D`)를 돈다 — exact HEAD frontend 이미지 빌드·내부망 컨테이너·deny proxy·failure manifest 대조는 runner 그대로.
- runner 변경: `MOCKED_E2E_ARTIFACT_DIR`이 있으면 HTML report·trace·`mocked-failure-report.json`을 정리 전에 저장소
  밖으로 복사(CI는 실패 시 artifact로 올린다). setup 실패 로그에 메시지를 남긴다(이름 `Error`만 남아 원인을 알 수 없었다).
- 샤딩하지 않는다 — reporter가 suite 전체 인벤토리(개수·SHA-256)를 한 번에 대조하는 설계라 샤드별 판정이 불가능하다.
- 첫 CI·로컬 실행에서 부하 flake 2건(재시도에서 통과 → manifest에 없는 flaky라 gate 실패): 홈 rail의 'Feature 지도'
  클릭이 메뉴 재배치와 겹쳐 사라짐(`features.spec.ts`, CI·로컬 둘 다 재현) → 이동될 때까지 클릭 재시도(`toPass`);
  스케줄 응답 유실 claim 시험이 클릭 직후 mock 요청 수를 즉시 읽음(`ops-pipeline.spec.ts`) → `expect.poll`.
- 시험: `tests/unit/test_ci_mocked_e2e_scope.py`(판정 규칙, frontend Dockerfile COPY·runner import가 관련 목록 안인지, job 배선),
  gate 미러 감사 면제 2건(배선 스크립트, clean exact-HEAD가 필요한 e2e 실행).
- 적대 리뷰(회귀 포착·무음 통과 / 비용 lens) 반영: 범위 판정이 rename의 원래 경로를 놓쳐 frontend 밖으로 옮긴 PR이 e2e를
  건너뛰던 구멍 → `--no-renames`; `.gitattributes`(git archive 빌드 컨텍스트) 관련 경로 추가; step timeout(22분)을 job(30분)보다
  짧게 둬 멈춘 실행도 실패 증거를 올린다; 클릭 재시도 상한 10초; 판정 job은 setup-python 없이 runner `python3`.
  남긴 것: 컨테이너 `npm ci` + 이미지 빌드 안 `npm ci`의 이중 설치(이미지 layer cache는 runner의 build 경로를 바꿔야 해 보류),
  수동 취소 run의 판정 job은 skipped(ci.yml integration 판정과 같은 성질), main은 아직 required check 미설정(runbook만 갱신).
- 다음: 소유자가 branch protection required에 `admin mocked e2e`를 넣는다(runbook §4). suite가 8분을 넘으면 이미지 layer cache
  (`--cache-from type=gha`) 또는 샤딩 재검토.
