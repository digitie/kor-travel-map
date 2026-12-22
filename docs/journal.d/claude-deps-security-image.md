## 2026-12-22 — 웹 이미지 정리와 쓰지 않는 의존성 제거

- 관리 웹은 이미지 최적화를 쓰지 않아 껐다. 이미지에서 sharp를 뺐고, 이미지 변환만 보던 `verify-next-sharp.mjs`도 지웠다.
- Manager의 비밀번호 명령이 쓰는 모듈은 이미지에 남긴다.
- 관리 화면의 요청 검사를 강화했다.
- `geo` 선택 의존성(GeoPandas, GDAL)을 뺐다. Map의 코드, 이미지, CI 어디서도 쓰지 않았다. SHP는 제공자 라이브러리가 읽는다. ADR-007을 개정했다.
- Common UI 1.9.0과 Python 1.11.0을 적용하고 의존성을 공용 기준에 맞췄다. Node 26.15.1, npm 12.2.3, TypeScript 6, SQLAlchemy 2.1, Starlette 1.x, Dagster 1.13.35다. Dagster는 공용 host가 먼저 올라간 뒤 배포한다.
- Dagster의 새 run 상태 `SUSPENDED`는 끝나지 않은 것으로 다루고 원장에는 `STARTED`로 남긴다. DB migration은 없다.
- 백업 폴더를 읽을 수 없으면 빈 목록 대신 오류로 답한다.
- dev 의존성 audit이 0건이 되어 2026-11-18의 예외를 없앴다.
- 관리 웹 이미지에 개발 도구가 들어가면 CI가 실패한다.
