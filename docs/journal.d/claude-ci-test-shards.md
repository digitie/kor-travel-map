## 2026-12-23 — CI에서 긴 시험을 나누고 필수 검사 `gate`를 더함

- 측정(#1719 병합 뒤 `ci` 성공 3건): 가장 긴 job이 `pytest (Python 3.12)` 18.6~20.9분이고 그중 API 시험이
  12.7~14.3분이었다. 통합 시험 job은 14.2~16.4분이다.
- API 시험을 `api` job 둘로 나눴다. 파일을 쪼개지 않으므로 한 파일의 시험 순서와 module fixture는 그대로다.
  `scripts/ci_test_shards.py`가 이 조각이 돌지 않을 파일을 `--ignore`로 넘겨 pytest 명령은 나누기 전과 같다.
- required check 이름 `pytest (Python 3.12)`은 판정 job `unit-gate`가 낸다. unit·api의 성공, 조각의 합과 전체
  시험 목록의 일치, 합산한 API coverage 70%를 본다. 앞 단계가 건너뛰거나 취소돼도 통과하지 않는다.
- 조각 도구와 판정은 kor-travel-common의 `shard_tests.py`와 `gate` action을 같은 커밋으로 고정해 쓴다.
- 통합 시험도 job 둘로 나눴다. 조각마다 PostGIS 컨테이너가 따로 뜬다. 처음에 시간만 보고 파일을 섞었더니
  `test_status_repo.py` 2건이 실패했다. 앞 파일이 commit한 행을 그 사이의 다른 파일이 치워 왔는데 둘이 다른
  조각으로 갈렸다. 그래서 원래 순서를 지키며 앞뒤로 자른다(`--keep-order`). 합산 coverage 80% 판정과
  필수 검사 이름 `pytest integration (PostGIS, pg18)`은 그대로다.
- PR에서 도는 workflow를 모두 `ci.yml`이 부르고 `gate`가 결과를 모은다. 건너뜀은 `changes`가 필요 없다고 한 통합
  시험과 mocked e2e만 인정한다. 필수 검사 설정이 `gate`로 바뀔 때까지 옛 이름 7개도 그대로 나온다. 옮기는
  순서는 `docs/runbooks/branch-protection.md` §4에 있다.
- `changes`가 PR의 변경 파일을 바르게 가리는지는 common의 정책 검사가 보지 않아 따로 확인했다. main에 병합된 최근
  PR 40건에서 `git diff --no-renames HEAD^1 HEAD`의 목록을 GitHub의 PR 변경 목록과 비교했다. 38건은 같았고 2건
  (#1708, #1723)은 GitHub 쪽에만 파일이 더 있었다. 먼저 병합된 PR 위에 쌓았던 것이라 그 파일은 이미 main에 있었다.
  빠뜨린 파일은 없다. 이 40건에 지금 규칙을 적용하면 통합 시험은 3건, mocked e2e는 13건에서 건너뛴다.
- base가 main이 아닌 PR은 범위를 줄이지 않는다. base를 바꿔도 CI가 다시 돌지 않아, 다른 branch와 비교해 건너뛴
  결과가 main으로 옮긴 뒤에도 성공으로 남기 때문이다.
- push로 도는 CI는 main만 남겼다. `integration/t-vn`은 이제 없는 branch다. push가 낸 `gate`도 같은 커밋을 head로 하는
  PR의 필수 검사로 쓰이는데, 그 실행은 PR에서만 도는 검사를 하지 않는다.
