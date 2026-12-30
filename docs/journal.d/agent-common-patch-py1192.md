## 2026-12-30 — 실행 결과 감지기 복구와 수집 일정 편집 개선

- 배포 중에는 [Common #390](https://github.com/digitie/kor-travel-common/pull/390)을 사용해 실행 결과 감지기를 마지막에 끄고 가장 먼저 복구한다. 감지기 누락·실행 유입을 검사한다. 일정 전체 정지가 만료되었을 때 재조회하고, 편집 대상의 실행만 읽어 겹침과 메모리 예상을 계산한다.
- [Common #388](https://github.com/digitie/kor-travel-common/pull/388)의 Python 1.19.2 제작 커밋 `06c584f6d889920cc1ac115fda8741d6b702e321`과 [검사 기준](https://github.com/digitie/kor-travel-common/commit/9cc2902c0d8eb3f15f148e09b9aed5fdad452b30)을 적용한다. 화면 패키지는 1.18.1을 유지한다.
- DB 스키마와 기존 수집 주기는 변경하지 않는다.
