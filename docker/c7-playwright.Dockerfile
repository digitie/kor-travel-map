# Playwright 이미지의 Node는 major만 고정된 apt 판이다. 루트 engines가 정확 Node(.nvmrc,
# ADR-124)이고 .npmrc가 engine-strict이므로, 같은 정확 Node 바이너리를 공식 이미지에서
# 가져와 PATH 앞(/usr/local/bin)에 둔다. 브라우저·Playwright 의존성은 base 그대로다.
FROM node:26.13.1-bookworm-slim@sha256:5df79989ed685e09f0a98019db4cebfb22fb9df1a53c0161664a011f7ff6b0f1 AS exact-node

FROM mcr.microsoft.com/playwright:v1.65.0-noble@sha256:6e3fb709361521eb27161606e6da6d2674e5e89fa16516cb37d6fdd91372273d

COPY --from=exact-node /usr/local/bin/node /usr/local/bin/node

WORKDIR /work

# 의존성 layer는 설치 입력(lockfile·workspace manifest·vendor tgz·검사 스크립트)의 내용만으로
# 캐시된다. commit build arg(C7_REPOSITORY_COMMIT)는 이 layer 뒤에 선언한다 — BuildKit은 ARG 선언
# 뒤의 모든 RUN에 그 값을 환경변수로 넣으므로, 앞에 두면 commit마다 `npm ci`가 다시 돌아 n150
# SATA SSD의 PSI io를 몇 분씩 끌어올린다(2026-12-12). lockfile이 같으면 같은 layer를 재사용하고,
# 다르면 새로 설치한다 — 재현성은 Docker layer cache의 내용 주소가 보장한다.
COPY package.json package-lock.json ./
COPY .npmrc ./
COPY packages/map-marker-react/package.json ./packages/map-marker-react/package.json
COPY packages/kor-travel-map-admin/frontend/package.json ./packages/kor-travel-map-admin/frontend/package.json
# workspace의 file:vendor 의존성은 npm ci 전에 exact archive에서 제공해야 한다.
COPY packages/kor-travel-map-admin/frontend/vendor ./packages/kor-travel-map-admin/frontend/vendor
COPY packages/kor-travel-map-user-client/package.json ./packages/kor-travel-map-user-client/package.json
COPY scripts/verify-next-sharp.mjs ./scripts/verify-next-sharp.mjs
COPY scripts/verify-npm-tree.mjs ./scripts/verify-npm-tree.mjs

RUN npx --yes npm@12.0.1 ci --workspaces --include=optional \
    && npx --yes npm@12.0.1 run verify:npm-tree \
    && npx --yes npm@12.0.1 run verify:next-sharp

ARG C7_REPOSITORY_COMMIT

RUN node -e 'if (!/^[0-9a-f]{40}$/.test(process.argv[1] ?? "")) process.exit(1)' \
      "$C7_REPOSITORY_COMMIT"

COPY scripts/c7-loopback-ui-proxy.mjs ./scripts/c7-loopback-ui-proxy.mjs
COPY packages/map-marker-react ./packages/map-marker-react
COPY packages/kor-travel-map-admin/frontend ./packages/kor-travel-map-admin/frontend
COPY packages/kor-travel-map-user-client ./packages/kor-travel-map-user-client

LABEL io.kortravelmap.c7.repository-commit="$C7_REPOSITORY_COMMIT" \
      io.kortravelmap.c7.playwright-base="mcr.microsoft.com/playwright:v1.65.0-noble@sha256:6e3fb709361521eb27161606e6da6d2674e5e89fa16516cb37d6fdd91372273d"

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /work/packages/kor-travel-map-admin/frontend
