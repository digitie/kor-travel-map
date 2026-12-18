## 2026-12-18 — admin mocked e2e 묵은 spec 정리(진행 중)

- main(`4cbb2f012`)에서 mocked checkpoint를 실측했다: 327개 중 92개 실패. CI에는 mocked e2e 실행 job이 없고(`e2e:list` 로드
  검사만) manifest는 2026-11-11 인벤토리(286개)에 멈춰 있어, 그 뒤 화면 변경이 spec에 반영되지 않은 채 쌓였다.
- 원인별 정리는 PR 본문과 이 조각의 최종본에 적는다.
