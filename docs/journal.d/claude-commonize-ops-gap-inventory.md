## 2026-12-17 — 공용화 1단계: Map ops 작업대·dataset 화면의 공용 공백 기록

- 공용(Python 1.6.0·UI 1.4.0)이 이미 주는 것으로 걷을 수 있는 Map 중복을 점검했다. pipeline 작업대 네 부품(schedule-panel·
  request-dialog·execution-detail-panel·execution-timeline)과 `datasets-client.tsx`는 공용 `ScheduleBoard`·`RunDetail`·
  `DatasetFreshness`가 능력을 다 덮지 않아 그대로 둔다(route 삭제 없음). 공백 표는
  `architecture/common-admin-ui-adoption.md` §공용화 1단계 점검.
- 이번 단계 PR: #1680(schedule_factory), #1681(`@kor-travel/toast` 제거).
- 다음: 공용 단계에서 표의 공백(schedule cron override·run-now·claim, execution root 목록, dataset 정책 편집·drawer, 공용 읽기
  router, button/badge 능력)을 공용에 넣은 뒤 Map을 옮긴다.
