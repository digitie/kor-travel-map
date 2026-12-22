## 2026-12-23 — CI에서 API 시험을 두 runner로 나눔

- 측정(#1719 병합 뒤 `ci` 성공 3건): 가장 긴 job이 `pytest (Python 3.12)` 18.6~20.9분이고 그중 API 시험이
  12.7~14.3분이었다. 통합 시험 job은 14.2~16.4분이다.
- API 시험을 `api` job 둘로 나눴다. 파일을 쪼개지 않으므로 한 파일의 시험 순서와 module fixture는 그대로다.
  `scripts/ci_test_shards.py`가 이 조각이 돌지 않을 파일을 `--ignore`로 넘겨 pytest 명령은 나누기 전과 같다.
- required check 이름 `pytest (Python 3.12)`은 판정 job `unit-gate`가 낸다. unit·api의 성공, 조각의 합과 전체
  시험 목록의 일치, 합산한 API coverage 70%를 본다. 앞 단계가 건너뛰거나 취소돼도 통과하지 않는다.
- 조각 도구와 판정은 kor-travel-common의 `shard_tests.py`와 `gate` action을 같은 커밋으로 고정해 쓴다.
