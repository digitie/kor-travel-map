## 2026-12-26 — `/version`에 이미지 커밋 보이기

- `/version`의 커밋이 늘 비어 있었다. 코드는 `KOR_TRAVEL_MAP_GIT_COMMIT`을 읽는데 이미지는 그 값을 `KOR_TRAVEL_MAP_IMAGE_REVISION`으로 남긴다. 코드가 이미지의 이름을 읽게 했다. 앞 시험은 코드가 읽는 이름을 직접 넣어 이 차이를 잡지 못했다. 이제 시험이 `docker/api.Dockerfile`에서 이름을 읽는다.
- 커밋을 주지 않고 빌드하면 적히는 `development`는 커밋으로 보이지 않는다.
- 맨 위에도 `commit`을 더했다(`data.commit`과 같음). 명세 두 파일(전체, user)과 타입을 다시 만들었다.
- migration 490을 `alembic/deployed.sha256`에 더했다.
- 큐레이션 후보의 감사 전이를 읽지 못하면 화면 낭독기에 알리고 "다시 시도"를 보인다.
