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

필수 검사는 `gate` 하나다. 다른 이름은 필수로 넣지 않는다. 안쪽 job의 이름이 바뀌어도 이 설정은 고치지 않는다.

`gate`는 `ci.yml`의 다른 job이 모두 끝난 뒤 판정한다. 하나라도 실패·취소되거나 이유 없이 건너뛰면 막는다.
통합 시험과 mocked e2e는 `changes` job이 필요 없다고 했을 때만 건너뛴 것을 인정한다. `gate`는 모든 PR에서
나오므로 문서만 바꾼 PR도 막히지 않는다.

`gate`가 모으는 주요 판정:

| 판정 | 보는 것 |
|------|---------|
| unit·API | unit·lint·Dagster 시험, API 시험 조각의 합이 전체 목록과 같은지, API coverage 70% |
| 통합 | 통합 시험 조각의 합이 전체 목록과 같은지, 합산 coverage(`fail_under`) |
| mocked e2e | admin frontend Playwright 전체. 재현 방법은 `docs/dev-environment.md` §8.1.2 |
| 그 밖 | lint, OpenAPI drift, frontend 타입 검사와 build, Docker 이미지, 공용 정책 |

통합 시험은 PostgreSQL 18 + PostGIS 3.6 한 종류로 돌고(ADR-118), Python은 운영 이미지와 같은 3.12 하나다.

### 예전 이름에서 옮기는 순서

1. `gate`를 더한 PR의 최종 head에서 예전 이름과 `gate`가 모두 통과하는지 본다.
2. 병합하기 전에 관리자가 필수 검사에 `gate`를 더한다.
3. PR을 병합한다.
4. 관리자가 필수 검사에서 예전 이름을 모두 뺀다.
5. 다음 PR에서 `ci.yml`의 `required-names` job과 `scripts/ci_mocked_e2e_scope.py`의 `verdict`를 지운다. 4보다
   먼저 지우면 모든 PR이 막힌다. 열려 있던 PR은 병합 뒤 새 push가 있어야 `gate`가 생긴다.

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

필수 검사 조회(이 저장소는 ruleset을 쓴다):

```bash
gh api repos/digitie/kor-travel-map/rulesets --jq '.[] | [.id, .name, .enforcement] | @tsv'
gh api repos/digitie/kor-travel-map/rulesets/<ID> \
  --jq '.rules[] | select(.type == "required_status_checks").parameters.required_status_checks[].context'
```

두 번째 명령의 결과가 `gate` 하나여야 한다. 문서만 바꾼 PR에서도 `gate`가 나오는지
`gh pr checks`로 확인한다.

## 7. 운영 체크리스트

- [ ] branch name pattern이 `main`인지 확인.
- [ ] PR 필수, approval 1개, stale approval dismiss 설정.
- [ ] required checks: `gate` 하나.
- [ ] branch up-to-date requirement 설정.
- [ ] force-push/delete 차단.
- [ ] 1인 운영 bypass 필요 여부를 명시적으로 결정.
- [ ] 문서만 바꾼 PR에서도 `gate`가 나오는지 확인.
