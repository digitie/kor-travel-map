FROM --platform=$BUILDPLATFORM node:26.15.0-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS deps

ENV PUPPETEER_SKIP_DOWNLOAD=1 \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1

WORKDIR /app

COPY package.json ./
COPY package-lock.json ./
COPY .npmrc ./
COPY packages/map-marker-react/package.json ./packages/map-marker-react/package.json
COPY packages/kor-travel-map-admin/frontend/package.json ./packages/kor-travel-map-admin/frontend/package.json
COPY packages/kor-travel-map-admin/frontend/vendor ./packages/kor-travel-map-admin/frontend/vendor
COPY packages/kor-travel-map-user-client/package.json ./packages/kor-travel-map-user-client/package.json
COPY scripts/verify-next-sharp.mjs ./scripts/verify-next-sharp.mjs
COPY scripts/verify-npm-tree.mjs ./scripts/verify-npm-tree.mjs

RUN npx --yes npm@12.0.1 ci --workspaces --engine-strict \
    && npx --yes npm@12.0.1 run verify:npm-tree \
    && npx --yes npm@12.0.1 run verify:next-sharp

FROM --platform=$BUILDPLATFORM node:26.15.0-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS builder

ENV PUPPETEER_SKIP_DOWNLOAD=1 \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1

WORKDIR /app

COPY --from=deps /app/package.json ./package.json
COPY --from=deps /app/package-lock.json ./package-lock.json
COPY --from=deps /app/.npmrc ./.npmrc
COPY --from=deps /app/node_modules ./node_modules
COPY --from=deps /app/packages/map-marker-react/package.json ./packages/map-marker-react/package.json
COPY --from=deps /app/packages/kor-travel-map-admin/frontend/package.json ./packages/kor-travel-map-admin/frontend/package.json
COPY --from=deps /app/packages/kor-travel-map-user-client/package.json ./packages/kor-travel-map-user-client/package.json

COPY packages/map-marker-react ./packages/map-marker-react
COPY packages/kor-travel-map-admin/frontend ./packages/kor-travel-map-admin/frontend
COPY .dockerignore ./.dockerignore
COPY docker/frontend.Dockerfile ./docker/frontend.Dockerfile
COPY scripts/frontend-build-inputs.mjs ./scripts/frontend-build-inputs.mjs
COPY scripts/frontend-source-digest.mjs ./scripts/frontend-source-digest.mjs
COPY scripts/verify-next-sharp.mjs ./scripts/verify-next-sharp.mjs
COPY scripts/verify-npm-tree.mjs ./scripts/verify-npm-tree.mjs

ARG NEXT_PUBLIC_KOR_TRAVEL_MAP_API=http://127.0.0.1:12701
ARG NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL=http://127.0.0.1:12702
ARG KOR_TRAVEL_MAP_GIT_COMMIT=development
# T-221b 좌표 picker(/admin/features/new)가 prerender 시점에 fail-fast로 요구 —
# 누락 시 next build 실패 (ADR-046 kor-travel-geo REST, docker-manager 표준 12501).
ARG NEXT_PUBLIC_KOR_TRAVEL_GEO_BASE_URL=http://127.0.0.1:12501
ARG NEXT_PUBLIC_VWORLD_API_KEY=
ENV NEXT_PUBLIC_KOR_TRAVEL_MAP_API=$NEXT_PUBLIC_KOR_TRAVEL_MAP_API \
    NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL=$NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL \
    NEXT_PUBLIC_KOR_TRAVEL_MAP_GIT_COMMIT=$KOR_TRAVEL_MAP_GIT_COMMIT \
    NEXT_PUBLIC_KOR_TRAVEL_GEO_BASE_URL=$NEXT_PUBLIC_KOR_TRAVEL_GEO_BASE_URL \
    NEXT_PUBLIC_VWORLD_API_KEY=$NEXT_PUBLIC_VWORLD_API_KEY \
    NEXT_TELEMETRY_DISABLED=1

RUN node scripts/frontend-source-digest.mjs \
    --write packages/kor-travel-map-admin/frontend/src/generated/frontend-build-info.ts

RUN npx --yes npm@12.0.1 -w packages/kor-travel-map-admin/frontend run build

FROM node:26.15.0-trixie-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS runner

ARG KOR_TRAVEL_MAP_GIT_COMMIT=development

LABEL org.opencontainers.image.revision="$KOR_TRAVEL_MAP_GIT_COMMIT"

# H1(2026-12-12) — compose healthcheck는 점검마다 Node를 띄우지 않고 curl을 exec 형식으로
# 부른다(점검 1회 자식 CPU 29.5 ms → 5.9 ms). Common Node guard(check_node_toolchain)는 Node
# Dockerfile의 RUN을 npm/npx와 몇 data 명령으로만 받으므로 OS 패키지 설치는 정적 sh 스크립트로
# 한다(guard가 받는 경로). Debian 저장소 판은 베이스 digest가 고정한 trixie을 따른다.
COPY docker/install-healthcheck-curl.sh /tmp/install-healthcheck-curl.sh
RUN sh /tmp/install-healthcheck-curl.sh && rm /tmp/install-healthcheck-curl.sh

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=12705 \
    HOSTNAME=0.0.0.0

WORKDIR /app

COPY --from=builder --chown=node:node /app/packages/kor-travel-map-admin/frontend/.next/standalone ./
COPY --from=builder --chown=node:node /app/packages/kor-travel-map-admin/frontend/public ./packages/kor-travel-map-admin/frontend/public
COPY --from=builder --chown=node:node /app/packages/kor-travel-map-admin/frontend/.next/static ./packages/kor-travel-map-admin/frontend/.next/static

USER node

EXPOSE 12705

CMD ["node", "packages/kor-travel-map-admin/frontend/server.js"]
