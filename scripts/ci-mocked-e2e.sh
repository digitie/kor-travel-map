#!/usr/bin/env bash
# admin frontend mocked(route-intercepted) Playwright e2e 전체 suite를 CI와 **같은 방식으로** 돈다.
#
# CI(`.github/workflows/mocked-e2e.yml`의 `mocked-e2e` job)와 로컬 재현이 이 스크립트 하나를 쓴다.
# 실제 판정은 저장소 checkpoint runner(`e2e/run-mocked-checkpoint.mjs`, checkpoint `D`)가 한다:
#   - exact HEAD를 `git archive`해 `docker/frontend.Dockerfile`로 frontend 이미지를 빌드하고,
#     `--internal` 네트워크의 read-only 컨테이너로 띄운 뒤 build-info revision·source digest를 대조한다.
#   - Playwright는 self-owned frontend origin만 직접 열고, 나머지 HTTP/WS는 전부 deny proxy로
#     보낸다(접근 1회라도 있으면 실패, `postcondition_denied_network_attempted`).
#   - `e2e/mocked-failure-reporter.ts`가 `e2e/mocked-failure-manifest.json`과 결과를 대조한다 —
#     새 실패·새 flaky·새 skip, manifest의 known failure가 이제 통과(stale), 시험 인벤토리
#     (개수·SHA-256) 불일치 중 하나라도 있으면 실패다.
#
# 이 스크립트가 하는 일은 실행 환경 고정뿐이다:
#   - Playwright 공식 이미지(@playwright/test와 같은 판, digest 고정) 안에서 runner를 돌린다.
#   - Node는 루트 engines와 같은 exact 판을 frontend 빌드와 같은 node 이미지(digest)에서 꺼내 쓴다.
#   - 호스트 docker CLI·buildx 플러그인·socket을 마운트하고 `--network host`로 돈다 — runner가
#     호스트 docker에 frontend 컨테이너를 만들고 그 내부 IP로 loopback proxy를 건다.
#
# 사용(저장소 루트, clean worktree, Linux/WSL docker):
#   bash scripts/ci-mocked-e2e.sh
# 환경변수(선택):
#   MOCKED_E2E_WORKERS       Playwright workers(기본 4 — GitHub hosted runner vCPU)
#   MOCKED_E2E_ARTIFACT_DIR  산출물(HTML report·trace·mocked-failure-report.json)을 둘 저장소 밖 경로
#   MOCKED_E2E_NPM_CACHE     컨테이너 npm cache로 마운트할 호스트 경로(기본 ~/.npm)
#   MOCKED_E2E_PORT          self-owned frontend loopback 포트(기본 12795)
set -euo pipefail
umask 022

readonly PLAYWRIGHT_VERSION="1.66.1"
readonly PLAYWRIGHT_IMAGE="mcr.microsoft.com/playwright:v1.66.1-noble@sha256:6e51ecafc37cbc4a35e851b5610767561f89e7f0de7d2e91032b74a24f854199"
readonly NODE_IMAGE="node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e"
readonly NODE_VERSION="v26.15.1"
readonly FRONTEND="packages/kor-travel-map-admin/frontend"

die() {
  printf '::error::mocked e2e: %s\n' "$1" >&2
  exit 2
}

repo_root="$(git rev-parse --show-toplevel)" || die "저장소 루트를 찾을 수 없다"
cd "$repo_root"

# 이미지 판과 @playwright/test 판이 어긋나면 브라우저 build가 맞지 않아 실행이 깨지거나,
# 더 나쁘게는 다른 판 브라우저로 "통과"한다. 선언(package.json)과 설치(lock) 둘 다 대조한다.
declared="$(sed -n 's/^ *"@playwright\/test": "\([^"]*\)".*/\1/p' "$FRONTEND/package.json")"
locked_version() {
  # Node가 찾는 순서대로 본다. npm은 같은 판이 하나면 루트에, 여러 판이면 frontend 아래에 둔다.
  local dir found
  for dir in "$FRONTEND/node_modules" node_modules; do
    found="$(awk -v key="    \"$dir/$1\": {" '
      $0 == key { hit = 1; next }
      hit && /"version":/ { gsub(/[",]/, "", $2); print $2; exit }' package-lock.json)"
    [[ -z "$found" ]] || { echo "$found"; return; }
  done
}
[[ "$declared" == "$PLAYWRIGHT_VERSION" ]] ||
  die "@playwright/test 선언($declared)이 이미지 판($PLAYWRIGHT_VERSION)과 다르다"
for package in @playwright/test playwright playwright-core; do
  locked="$(locked_version "$package")"
  [[ "$locked" == "$PLAYWRIGHT_VERSION" ]] ||
    die "$package lock($locked)이 이미지 판($PLAYWRIGHT_VERSION)과 다르다"
done
[[ "$PLAYWRIGHT_IMAGE" == "mcr.microsoft.com/playwright:v${PLAYWRIGHT_VERSION}-noble@"* ]] ||
  die "Playwright 이미지 태그가 판과 다르다"
grep -qF "$NODE_IMAGE" docker/frontend.Dockerfile ||
  die "frontend.Dockerfile의 node 이미지가 이 스크립트의 판과 다르다"

[[ -z "$(git status --porcelain --untracked-files=normal)" ]] ||
  die "clean worktree에서만 돈다(runner가 exact HEAD를 빌드·대조한다)"
revision="$(git rev-parse HEAD)"

workers="${MOCKED_E2E_WORKERS:-4}"
[[ "$workers" =~ ^[1-9][0-9]*$ ]] || die "MOCKED_E2E_WORKERS는 양의 정수여야 한다"
port="${MOCKED_E2E_PORT:-12795}"
[[ "$port" =~ ^[1-9][0-9]*$ ]] || die "MOCKED_E2E_PORT는 양의 정수여야 한다"
[[ "$port" != "12705" ]] || die "12705는 운영 admin UI 포트다"

docker_bin="$(command -v docker)" || die "docker CLI가 없다"
docker_socket="${DOCKER_SOCKET:-/var/run/docker.sock}"
[[ -S "$docker_socket" ]] || die "docker socket이 없다: $docker_socket"
plugin_dir=""
for candidate in /usr/libexec/docker/cli-plugins /usr/lib/docker/cli-plugins /usr/local/lib/docker/cli-plugins; do
  if [[ -x "$candidate/docker-buildx" ]]; then
    plugin_dir="$candidate"
    break
  fi
done
[[ -n "$plugin_dir" ]] || die "docker buildx 플러그인을 찾을 수 없다"

work="$(mktemp -d)"
cleanup() { rm -rf -- "$work"; }
trap cleanup EXIT

artifact_dir="${MOCKED_E2E_ARTIFACT_DIR:-$work/artifacts}"
mkdir -p "$artifact_dir"
artifact_dir="$(cd "$artifact_dir" && pwd -P)"
case "$artifact_dir/" in
  "$repo_root"/*) die "MOCKED_E2E_ARTIFACT_DIR는 저장소 밖이어야 한다" ;;
esac
npm_cache="${MOCKED_E2E_NPM_CACHE:-$HOME/.npm}"
mkdir -p "$npm_cache"

# exact Node: frontend 이미지 빌드가 쓰는 같은 digest에서 꺼낸다(c7-playwright.Dockerfile과 같은 방식).
docker pull --quiet "$NODE_IMAGE" >/dev/null
docker pull --quiet "$PLAYWRIGHT_IMAGE" >/dev/null
node_container="$(docker create "$NODE_IMAGE")"
docker cp "$node_container:/usr/local/bin/node" "$work/node" >/dev/null
docker rm "$node_container" >/dev/null
mkdir -p "$work/home"

# 일회용 admin 비밀번호. runner가 PBKDF2 해시만 frontend 컨테이너에 넘긴다.
E2E_ADMIN_PASSWORD="$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')"
export E2E_ADMIN_PASSWORD

echo "mocked e2e: revision=$revision workers=$workers image=$PLAYWRIGHT_IMAGE"
started=$SECONDS
status=0
docker run --rm --init --network host \
  --user "$(id -u):$(id -g)" \
  --group-add "$(stat -c %g "$docker_socket")" \
  -v "$docker_socket:/var/run/docker.sock" \
  -v "$docker_bin:/usr/bin/docker:ro" \
  -v "$plugin_dir:/usr/libexec/docker/cli-plugins:ro" \
  -v "$work/node:/usr/local/bin/node:ro" \
  -v "$work/home:/home/runner-e2e" \
  -v "$npm_cache:/npm-cache" \
  -v "$artifact_dir:/artifacts" \
  -v "$repo_root:/repo" \
  -w /repo \
  -e HOME=/home/runner-e2e \
  -e CI=1 \
  -e TZ=UTC \
  -e npm_config_cache=/npm-cache \
  -e MOCKED_E2E_REVISION="$revision" \
  -e MOCKED_E2E_ARTIFACT_DIR=/artifacts \
  -e E2E_BASE_URL="http://127.0.0.1:$port" \
  -e E2E_ADMIN_PASSWORD \
  -e WORKERS="$workers" \
  -e NODE_VERSION="$NODE_VERSION" \
  "$PLAYWRIGHT_IMAGE" \
  bash -euo pipefail -c '
    [[ "$(node --version)" == "$NODE_VERSION" ]] || { echo "node $(node --version) != $NODE_VERSION" >&2; exit 2; }
    git config --global --add safe.directory /repo
    npx --yes npm@12.2.3 ci --workspaces --include=optional --no-audit --no-fund
    cd packages/kor-travel-map-admin/frontend
    exec node e2e/run-mocked-checkpoint.mjs D --workers="$WORKERS"
  ' || status=$?
echo "mocked e2e: exit=$status elapsed=$((SECONDS - started))s artifacts=$artifact_dir"
exit "$status"
