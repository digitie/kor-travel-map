# GitHub branch protection 운영 절차

본 문서는 ADR-021/038과 Sprint 5 `T-204` 기준 `main` branch protection을 운영자가
설정할 때 쓰는 절차다. 목적은 `main` 직접 push, CI 미검증 merge, force-push 사고를
서버에서 차단하는 것이다.

## 1. 전제

- 저장소 관리자 권한이 필요하다.
- 모든 변경은 feature branch + PR + squash merge로 들어간다.
- 로컬 검증은 PR push 전 1차 확인이고, GitHub Actions는 merge 전 2차 gate다.
- 단일 운영자가 self-merge해야 하는 경우에도 PR 페이지에서 diff/check를 한 번 더
  확인한다. GitHub required approval은 작성자 본인의 approval을 세지 않을 수 있으므로,
  실제 1인 운영이 필요하면 repository admin bypass를 명시적으로 허용하고 이 결정을
  `docs/adr/README.md`나 운영 메모에 남긴다.

## 2. 설정 위치

GitHub 웹 UI:

```text
Settings -> Branches -> Branch protection rules -> Add branch ruleset
```

branch name pattern:

```text
main
```

이미 ruleset을 쓰는 저장소라면 `Rules -> Rulesets`에서 같은 의미로 설정해도 된다.
이 문서의 정책 값이 정본이고, GitHub UI 용어가 바뀌면 가장 가까운 equivalent 항목을
선택한다.

## 3. 필수 설정

다음 항목을 켠다.

| 항목 | 값 |
|------|----|
| Require a pull request before merging | enabled |
| Required approvals | `1` |
| Dismiss stale pull request approvals when new commits are pushed | enabled 권장 |
| Require status checks to pass before merging | enabled |
| Require branches to be up to date before merging | enabled |
| Do not allow bypassing the above settings | 1인 운영 bypass가 필요 없을 때만 enabled |
| Restrict deletions | enabled |
| Do not allow force pushes | enabled |

`Require conversation resolution before merging`은 review thread를 실제로 쓰기 시작하면
enabled로 둔다. 현재 자동 에이전트 PR에서는 blocker가 아니므로 optional이다.

## 4. Required status checks 기준

필수 검사는 `gate` 하나로 옮긴다(2026-12-23). `gate`는 `ci.yml`의 다른 job이 모두 끝난 뒤 판정한다.
하나라도 실패·취소되거나 이유 없이 건너뛰면 막는다. 통합 시험과 mocked e2e는 `changes` job이 필요
없다고 했을 때만 건너뛴 것을 인정한다. 안쪽 job의 이름이 바뀌어도 이 설정은 고치지 않는다.

옮기는 순서:

1. `gate`를 더한 PR을 병합한다. 그 PR부터 `gate`와 아래 옛 이름이 함께 나온다.
2. 관리자가 필수 검사에 `gate`를 넣고 아래 옛 이름을 모두 뺀다.
3. `ci.yml`의 `required-names` job과 `scripts/ci_mocked_e2e_scope.py`의 `verdict`를 지운다. 2보다 먼저
   지우면 모든 PR이 막힌다. 열려 있던 PR은 병합 뒤 새 push가 있어야 `gate`가 생긴다.

옮기기 전까지 T-203 이후 모든 PR에서 항상 생성되는 required check는 다음이다.

```text
lint
pytest (Python 3.12)
pytest integration (PostGIS, pg18)
pytest fixture replay
openapi-drift
type-check + next build (Node 20)
admin mocked e2e
```

2026-12-22부터 Python은 운영 이미지와 같은 3.12 하나다. 종전의 `pytest (Python 3.11)`과
`pytest (Python 3.13)`은 더 이상 생성되지 않으므로 required에 남기지 않는다.

`pytest (Python 3.12)` check 이름은 branch protection 호환을 위해 유지하지만, 실제
내용은 unit/lint/admin/dagster unit test의 판정이다. PostGIS 통합 테스트와 fixture replay는
별도 check로 분리한다.

PostGIS 통합 테스트는 lane 하나다(ADR-118). `pg18`은 n150 공용 instance가 실제로 도는
digest(PostgreSQL 18 + PostGIS 3.6, glibc)다. 2026-10-28에 PG16 `alpine`·`glibc` 두 lane을
이것으로 바꿨다(ADR-103의 두 lane 결정 대체). main에 required status check가 걸려 있지
않으므로 초록 확인은 PR 본문과 리뷰가 한다. branch protection을 켤 때는 옛 이름
(`pytest integration (PostGIS)`·`(PostGIS, alpine)`·`(PostGIS, glibc)`) 대신 위 이름을
넣는다 — 옛 이름은 더 이상 생성되지 않아 required로 남기면 모든 PR이 영원히 대기한다.

2026-12-17부터 `pytest integration (PostGIS, pg18)`은 시험을 직접 돌리는 job이 아니라
**판정 job**(`ci.yml`의 `integration-gate`)이 낸다. 시험은 `pytest integration run (PostGIS, pg18, 1/2)`·`2/2`
job이 unit을 기다리지 않고 나눠 돌리고, 판정 job이 그 결과와 unit + integration coverage 합산
(`fail_under`)을 본다. 문서·`changelog.d/`·admin frontend만 바꾼 PR은 run job을 건너뛰지만
(`scripts/ci_integration_scope.py`) 판정 job은 그때도 성공으로 check를 낸다 — workflow 단위
path filter가 아니라 job 안의 판정이라 required check가 사라지지 않는다. required로 넣는 이름은
종전 그대로이고, `... run ...` 이름은 required로 넣지 않는다(건너뛴 PR에서 생성되지 않는다).

2026-12-23부터 `pytest (Python 3.12)`도 **판정 job**(`ci.yml`의 `unit-gate`)이 낸다. 시험은
`pytest unit run (main · dagster)`과 `pytest api run (1/2)`·`(2/2)`가 나눠 돈다. 판정 job은 세 job이 모두
성공했는지, API 조각의 합이 전체 시험 목록과 같은지, 합산한 API coverage가 70% 이상인지 본다.
`... run ...` 이름은 required로 넣지 않는다.

2026-12-18부터 `admin mocked e2e`(지금은 `ci.yml`의 `required-names`가 낸다)는 admin frontend mocked
Playwright e2e 전체 suite의 **판정 job**이다. 실행은 `admin mocked e2e run` job이 admin frontend·
이미지 빌드 입력·OpenAPI 등 관련 경로가 바뀐 PR과 모든 push에서만 하고
(`scripts/ci_mocked_e2e_scope.py`), 판정 job은 건너뛴 PR에서도 성공으로 check를 낸다 — 위
integration 판정과 같은 이유로 required에는 판정 job 이름만 넣는다(`... run`은 넣지 않는다).
실행 방식·manifest 판정·로컬 재현은 `docs/dev-environment.md` §8.1.2.

`openapi-drift`와 `type-check + next build (Node 20)`은 path filter를 제거해 모든 PR에서
생성된다. frontend check 이름의 `Node 20`은 branch protection의 legacy identity일 뿐이며 실제
workflow와 toolchain 계약은 exact Node 26.15.1/npm 12.2.3이다. DTO/admin router/frontend 변경이
없는 PR에서도 check가 실행되므로,
branch protection의 required check로 승격해도 missing check 때문에 merge가 막히지
않는다.

## 5. Merge 정책

- merge 방식은 **Squash and merge**를 기본값으로 둔다.
- merge commit 제목은 PR 제목과 동일하게 둔다.
- merge 후 feature branch는 삭제한다.
- `git push origin main`은 운영자도 사용하지 않는다. 긴급 수정도 단명 branch + PR을
  사용한다.

## 6. 확인 명령

PR merge 전 check 상태:

```bash
gh pr checks <PR_NUMBER> --repo digitie/kor-travel-map
gh pr view <PR_NUMBER> --repo digitie/kor-travel-map \
  --json mergeStateStatus,statusCheckRollup,reviewDecision
```

branch protection API 조회:

```bash
gh api repos/digitie/kor-travel-map/branches/main/protection
```

`required_status_checks.contexts`에 §4의 always-on check가 들어 있어야 한다. 문서-only
PR에서도 `openapi-drift`와 frontend build check가 생성되는지 `gh pr checks`로 확인한다.

## 7. 운영 체크리스트

- [ ] branch name pattern이 `main`인지 확인.
- [ ] PR 필수, approval 1개, stale approval dismiss 설정.
- [ ] required checks: §4의 always-on check 전체.
- [ ] branch up-to-date requirement 설정.
- [ ] force-push/delete 차단.
- [ ] 1인 운영 bypass 필요 여부를 명시적으로 결정.
- [ ] 문서-only PR에서도 `openapi-drift`, `type-check + next build (Node 20)` check가
      생성되는지 확인.
