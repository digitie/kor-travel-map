## 2026-12-18 — [향후] 컨테이너 베이스 이미지 common T-510 권장안 통일 task 등록(문서만)

- common PR #271이 컨테이너 베이스 이미지 권장안([`container-base-images.md`](https://github.com/digitie/kor-travel-common/blob/main/docs/standards/container-base-images.md),
  T-510 — 권장안, 강제 아님)을 더했다. Map에 `T-BASE-IMAGES`([향후], 크기 M)를 열고 해제 조건을 acceptance에 적었다.
- 요지: api·dagster의 tagless `python@sha256:57cd7c3a…`(application 300 baseline provenance)를 새 baseline 후보 절차로
  `python:3.12-slim-trixie@sha256:<index>`로, frontend `node:26.13.1-bookworm-slim`을 `trixie-slim`으로(`next build`는 `$BUILDPLATFORM`).
  Map은 amd64 전용이라 QEMU 이득은 작고, c7-playwright 시험 이미지는 범위 밖. Dockerfile은 바꾸지 않았다.
- 다음: 다음에 Dockerfile을 손볼 때 `T-BASE-IMAGES` 착수.
