# `300` candidate provenance은 Docker tag의 재해석을 허용하지 않는다. builder/runtime
# 모두 같은 immutable Python base를 써서 sealed Git archive → image RootFS prefix를
# fresh oracle과 final verifier가 독립적으로 재관측할 수 있게 한다.
FROM python:3.12-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md alembic.ini ./
COPY alembic/env.py alembic/script.py.mako ./alembic/
COPY alembic/baseline ./alembic/baseline
COPY alembic/versions ./alembic/versions
COPY src ./src
COPY packages/kor-travel-map-api ./packages/kor-travel-map-api
# Dagster 이미지와 같은 설치 버전 정본(나열한 pydantic·SQLAlchemy·psycopg·asyncpg 등만,
# 전체 freeze는 아니다). API는 dagster를 설치하지 않지만 같은 파일을 읽어 두 이미지가
# 한 버전 집합을 공유한다.
COPY docker/constraints-dagster.txt ./docker/constraints-dagster.txt

# T-VN-C01(2026-08-18): H35 helper가 저장소에서 사라져 `rm -f`가 필요 없어졌다.
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir --prefix=/install \
        -c docker/constraints-dagster.txt \
        . ./packages/kor-travel-map-api

FROM python:3.12-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS runtime

# ADR-066 T-VN-01 — API image는 production 배포 아티팩트다. compose 밖에서 바로
# 실행해도 fail-closed 기동 검증이 걸리도록 image 기본 profile을 production으로 둔다.
ARG KOR_TRAVEL_MAP_GIT_COMMIT=development
ARG KOR_TRAVEL_MAP_GIT_TREE=development
ARG KOR_TRAVEL_MAP_DOCKERFILE_SHA256=development
ARG KOR_TRAVEL_MAP_BASE_IMAGE_REFERENCE=python:3.12-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ARG KOR_TRAVEL_MAP_BASE_IMAGE_ID=sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

LABEL org.opencontainers.image.revision="$KOR_TRAVEL_MAP_GIT_COMMIT" \
    io.kor-travel-map.application-baseline.candidate-git-tree="$KOR_TRAVEL_MAP_GIT_TREE" \
    io.kor-travel-map.application-baseline.candidate-dockerfile-sha256="$KOR_TRAVEL_MAP_DOCKERFILE_SHA256" \
    io.kor-travel-map.application-baseline.candidate-base-image-reference="$KOR_TRAVEL_MAP_BASE_IMAGE_REFERENCE" \
    io.kor-travel-map.application-baseline.candidate-base-image-id="$KOR_TRAVEL_MAP_BASE_IMAGE_ID"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin \
    PYTHONNOUSERSITE=1 \
    KOR_TRAVEL_MAP_IMAGE_REVISION="$KOR_TRAVEL_MAP_GIT_COMMIT" \
    KOR_TRAVEL_MAP_API_PROFILE=production

WORKDIR /app

# H1(2026-12-12) — compose healthcheck는 점검마다 Python을 띄우지 않고 curl을 exec 형식으로
# 부른다(점검 1회 자식 CPU 25.8 ms → 5.9 ms). 그래서 runtime에 /usr/bin/curl이 있어야 한다.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system appuser \
    && useradd --system --gid appuser --home-dir /app --shell /usr/sbin/nologin appuser

COPY --from=builder /install /usr/local
COPY --chown=root:root alembic.ini ./
COPY --chown=root:root alembic/env.py alembic/script.py.mako ./alembic/
COPY --chown=root:root alembic/baseline ./alembic/baseline
COPY --chown=root:root alembic/versions ./alembic/versions
COPY --chown=root:root docker/api-entrypoint.sh ./docker/api-entrypoint.sh
COPY --chown=root:root docker/application-schema-head.py /usr/local/bin/ktm-application-schema
COPY --chown=root:root resources/curations ./resources/curations

RUN chown -R root:root /app/alembic /app/alembic.ini /app/docker/api-entrypoint.sh \
    /app/resources/curations \
    && find /app/alembic -type d -exec chmod 0555 {} + \
    && find /app/alembic -type f -exec chmod 0444 {} + \
    && find /app/resources/curations -type d -exec chmod 0555 {} + \
    && find /app/resources/curations -type f -exec chmod 0444 {} + \
    && chmod 0444 /app/alembic.ini \
    && chmod 0555 /app /app/docker /usr/local/bin/ktm-application-schema \
    && chmod 0555 ./docker/api-entrypoint.sh \
    && su -s /bin/sh -c 'test ! -w /app \
        && test ! -w /app/docker/api-entrypoint.sh \
        && test ! -w /app/alembic/baseline \
        && test ! -w /app/resources/curations \
        && ! mv /app/resources/curations/manifest.json /app/resources/curations/replaced.json \
        && test ! -w /usr/local/bin/ktm-application-schema' appuser

USER appuser

EXPOSE 12701

ENTRYPOINT ["/app/docker/api-entrypoint.sh"]
