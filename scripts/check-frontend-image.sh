#!/usr/bin/env bash
# 관리 웹 이미지에 실행에 필요한 파일만 들어갔는지 본다. 검사는 고정한 @kor-travel/ui 패키지의 것을 쓴다.
# `scripts/docker-buildx.sh` 뒤에 돌리면 그 builder의 캐시로 바로 만든다.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
readonly FRONTEND="packages/kor-travel-map-admin/frontend"
readonly IMAGE="kor-travel-map-frontend:image-check"

ui=("$FRONTEND"/vendor/kor-travel-ui-*.tgz)
[[ ${#ui[@]} -eq 1 && -f "${ui[0]}" ]] || { echo "공용 UI 패키지가 하나가 아니다: ${ui[*]}" >&2; exit 1; }

docker buildx build --load --provenance=false --tag "$IMAGE" --file docker/frontend.Dockerfile .
tar -xzOf "${ui[0]}" package/check-web-image.cjs |
  docker run --rm -i --network none --workdir /app --entrypoint node "$IMAGE" - \
    --server "$FRONTEND/server.js" --require public/maplibre
