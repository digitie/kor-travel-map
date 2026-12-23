## 2026-12-23 — 흔한 낱말의 장소 검색 속도(결과는 그대로)

- 원인: 후보가 많은 낱말에서 시간 대부분이 두 곳에 들었다. (1) 같은 이름 접기의 창 함수가 접기 키를 DB 기본 collation
  (`en_US.utf8`, glibc)으로 정렬했다. 접기는 키가 같은지만 보므로 언어 규칙이 필요 없다. (2) `compacted`·`hits`·`ranked`가
  인라인돼 비교 키 식(NFC·`translate`·정규식)이 열을 읽는 자리마다 다시 계산됐다.
- 변경: 접기 창 함수 여섯 자리의 `PARTITION BY dedup_key`에 `COLLATE "C"`를 붙이고, 세 CTE 끝에 `OFFSET 0`(계획 울타리)을 뒀다.
  `MATERIALIZED`가 아니라 `OFFSET 0`인 이유는 행을 따로 저장하지 않고 식만 한 번 계산하기 때문이다.
- 화면 순서: 검색의 순서와 cursor는 `(search_rank, -score, feature_id)`이고 셋 다 text가 아니다. 접기 대표도 같은 열로 고른다.
  collation은 순서에 쓰이지 않는다. cursor 버전은 그대로 v10이다.
- 시험: `tests/integration/test_feature_search_plan_equivalence.py`가 고치기 전 SQL과 결과·건수·다음 쪽을 견준다. 정렬 규칙이 다른
  DB 셋(`en_US.utf8`, `C.utf8`, ICU `ko-KR`)에서 같고 서로도 같다.
- 시험하고 넣지 않은 것: 같은 키가 둘 이상인 행만 접기(일부 검색만 조금 더 빨라짐), 이미 NFC인 이름의 정규화 생략(효과 없음),
  새 인덱스(원인이 후보 찾기가 아님).
