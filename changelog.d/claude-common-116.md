## 2026-12-25 — common Python 1.16.0과 UI 1.14.0 채택 준비

- **ADDED** `GET /readyz`. 요청을 받을 준비가 됐으면 200, 아니면 503이다.
- **CHANGED** 커밋해 두는 OpenAPI 파일이 개행 하나로 끝난다.
- **CHANGED** 편집 중 뒤로 가기, 큐레이션 CSV 반영, 큐레이션 항목 보관이 브라우저 기본 창 대신 화면 안의 확인 창으로 묻는다.
- **ADDED** 허용한 출처의 브라우저 코드가 공개 API 응답의 `X-Request-ID`와 `Retry-After`를 읽을 수 있다.
