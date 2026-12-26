## 2026-12-26 — `/version`에 이미지 커밋 보이기

- **FIXED** `/version`이 API 이미지를 만든 커밋을 보인다. 전에는 늘 비어 있었다.
- **ADDED** `/version` 응답의 맨 위에 `commit`을 더했다. `data.commit`은 그대로다.
- **FIXED** 큐레이션 후보의 감사 전이를 읽지 못했을 때 다시 시도할 수 있다.
