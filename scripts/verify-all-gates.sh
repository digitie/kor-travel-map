#!/usr/bin/env bash
# CI의 **차단 스텝을 1:1로 미러링**한다.
#
# 존재 이유: 2026-08-08에 같은 실수를 네 번 반복했다 — 변경 범위보다 좁은 집합만
# 검증하고 "green"이라 선언했다. (1) 파이썬만 돌리고 프론트를 안 봄, (2) 프론트
# `tsc --noEmit`만 돌리고 CI가 쓰는 `type-check`(tsc 두 번)의 절반을 빠뜨림,
# (3) 바뀐 헬퍼를 호출하는 다른 테스트 파일과 파생 산출물을 안 돌림, (4) 이 파일의
# 첫 판이 CI 차단 스텝 22개 중 10개만 돌리면서 상단에 "전부 돌린다"고 적었다 —
# 그 사각에서 branch-caused ESLint 실패가 실제로 나왔다.
#
# 그래서 목록을 **추측하지 않는다.** 아래는 `.github/workflows/{ci,lint,openapi,
# frontend}.yml`의 `run:` 스텝을 그대로 옮긴 것이다. 워크플로가 바뀌면 이 파일도
# 같이 바꾼다 — `tests/unit/test_gate_script_mirrors_ci.py`가 그 누락을 검사한다.
#
# **의도적으로 제외한 것**(CI에서도 안 돈다):
#   - `lint.yml` `ruff format --check` — `if: false`. 이 저장소는 자동 format을
#     쓰지 않는다(286 파일이 재포맷 대상). 켜지면 여기에도 넣어야 한다.
#   - Playwright **live** e2e — API·DB·admin 서버 기동이 필요해 CI 워크플로에도 없다.
#     n150에서 돌린다(`docs/dev-environment.md`). vitest는 2026-08-09에 CI와 여기 둘 다에
#     넣었다 — 그 전까지 36파일 286케이스가 어느 게이트에도 걸려 있지 않았다.
#   - Playwright **mocked** e2e 전체 suite — CI(`frontend.yml` `admin mocked e2e`)에서는
#     돈다(2026-12-18~). 여기서는 돌리지 않는다: runner가 clean exact-HEAD git checkout을
#     요구하는데 이 스크립트는 dirty 작업본 사본에서 돈다. Linux clean clone에서
#     `bash scripts/ci-mocked-e2e.sh`로 따로 재현한다(docs/dev-environment.md §8.1.2).
#     **이 스크립트가 green이어도 mocked e2e는 검증되지 않았다.**
#
# **여기서 재현 불가한 것**(로컬 하네스의 한계 — 반드시 인지하고 있어야 한다):
#   - Python 버전: CI와 운영 이미지는 3.12다. `KTM_BATTERY_IMAGE`도 3.12여야 하며, 다르면
#     시작하자마자 멈춘다.
#   - **작업본 바이트 ≠ 커밋 바이트**: 이 스크립트는 워크트리를 tar로 복사한다. CI는
#     git checkout이다. `.gitattributes`가 `* text=auto eol=lf`라 git은 LF로 저장하는데
#     Windows에서 파일을 재생성하면 작업본에 CRLF가 남고, 그 상태로 바이트 해시를
#     동결하면 **로컬만 green**이 된다. 2026-08-11에 `openapi-diff-v1.json`이 정확히
#     그렇게 통과했고 CI unit 게이트가 세 파이썬 버전에서 모두 red였다.
#     `tests/unit/test_vnext_contract_artifacts.py::test_frozen_artifacts_have_no_crlf`가
#     동결 artifact 축을 막지만, 바이트를 새로 동결할 때는 커밋될 바이트인지 직접 확인하라.
#
# `docker` CLI와 compose 플러그인은 호스트 것을 read-only로 마운트한다. 이미지에
# CLI가 없어 `docker compose config`를 부르는 테스트 5건이 `FileNotFoundError`로
# 죽었고, 그것을 "환경 노이즈"로 부르며 넘겼다. 안 도는 테스트는 없는 것과 같다.
#
# coverage: api/dagster 게이트는 CI와 같은 `--cov-fail-under`를 건다.
#
# **integration 합산 게이트는 여기서 재현하지 않는다.** CI는 unit job의 coverage
# 아티팩트를 내려받아 `.coverage`로 복원한 뒤 integration을 `--cov-append`로 얹어
# `pyproject.toml`의 `fail_under=80`을 평가한다 — job 간 아티팩트 전달이라 단일
# 실행으로는 같은 숫자가 나오지 않는다. 그리고 `--cov` 없이 돌리면 coverage 자체가
# 측정되지 않아 `fail_under`가 **평가조차 되지 않는다**(적대 리뷰 실증).
# 손으로 재현한 실측은 unit 68% → unit+integration 합산 87.33%로 임계 대비 여유가
# 있으나, 이 스크립트가 그것을 보증하지는 않는다.
#
# 사용:  bash scripts/verify-all-gates.sh [worktree-절대경로]

set -uo pipefail

ROOT="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
# 세 형태를 모두 받는다: `F:\dev\x`(Windows), `/f/dev/x`(Git Bash), `/mnt/f/dev/x`(WSL).
WSL_ROOT="$(printf '%s' "$ROOT" | tr '\\' '/')"
case "$WSL_ROOT" in
  /mnt/*) ;;
  [A-Za-z]:/*)
    drive="${WSL_ROOT%%:*}"
    WSL_ROOT="/mnt/$(printf '%s' "$drive" | tr 'A-Z' 'a-z')${WSL_ROOT#*:}"
    ;;
  /?/*) WSL_ROOT="/mnt${WSL_ROOT}" ;;
esac

IMAGE="${KTM_BATTERY_IMAGE:-ktm-battery:t37}"
# geo live 5건(`tests/integration/test_dedup_with_kraddr_geo_live.py`)의 조건을
# 맞춘다. CI에서는 geo가 도달 불가라 **skip**된다. 그런데 개발 머신에는 로컬 geo가
# 12501에 떠 있어 테스트가 진행하다 "public API key 거부"로 **실패**한다 — CI가
# 절대 보지 않는 red다. 그 red를 "환경 노이즈"라 부르며 넘기는 것이 이 저장소가
# 반복해 온 실패다.
#
# 그래서 둘 중 하나로 확정한다: n150이 닿으면 정본 키로 터널을 뚫어 **진짜로**
# 돌리고(§10.7 절차), 안 닿으면 도달 불가 주소를 줘서 CI와 **똑같이** skip시킨다.
# 어느 쪽이든 판정 근거가 분명하고, 키는 변수에만 담아 출력하지 않는다.
GEO_KEY=""
GEO_BASE="http://127.0.0.1:1"
GEO_TUNNEL_PID=""
# integration 게이트 **직전에** 부른다. 스크립트 시작 시점에 터널을 뚫으면 앞선
# 게이트들을 지나는 동안(실측 20분 이상) ssh가 끊겨, "터널로 실제 실행"이라 적어
# 놓고 결과는 5 skipped가 된다 — 실제로 한 번 그렇게 거짓을 적었다.
setup_geo_live() {
  if ! MSYS_NO_PATHCONV=1 wsl -e bash -lc 'ssh -o BatchMode=yes -o ConnectTimeout=5 n150 true' >/dev/null 2>&1; then
    echo "geo live: n150 미도달 — CI와 같이 skip시킨다(로컬 geo로 흘러가 키 거부 red가 나지 않게)"
    return
  fi
  # 터널은 **이 셸의 백그라운드 job**으로 띄운다. `ssh -f`/`setsid`로 떼어내면
  # `wsl -e` 호출이 끝날 때 WSL이 그 프로세스를 함께 정리해 버려, 다음 호출에서는
  # 이미 죽어 있다(실측: 새 세션에서 Connection refused). 이 job이 살아 있는 동안
  # WSL 세션이 유지되므로 컨테이너가 같은 netns에서 12599를 볼 수 있다.
  MSYS_NO_PATHCONV=1 wsl -e bash -lc 'pkill -f "N -L 12599" >/dev/null 2>&1' >/dev/null 2>&1
  MSYS_NO_PATHCONV=1 wsl -e bash -lc 'ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=6 -L 12599:127.0.0.1:12501 n150' >/dev/null 2>&1 &
  GEO_TUNNEL_PID=$!
  sleep 3
  GEO_KEY="$(MSYS_NO_PATHCONV=1 wsl -e bash -lc 'ssh n150 "cat ~/.secrets/kor-travel-map-public-api-key"' | tr -d '\r\n')"
  if [ -z "$GEO_KEY" ]; then
    echo "geo live: n150은 닿으나 키를 못 읽었다 — CI와 같이 skip시킨다"
    return
  fi
  GEO_BASE="http://127.0.0.1:12599"
  echo "geo live: n150 터널로 실제 실행(키 길이 ${#GEO_KEY})"
}
NPM="npx --yes npm@12.0.1"
ADMIN="packages/kor-travel-map-admin/frontend"
FAILED=()

run_gate() {
  local name="$1"; shift
  printf '%s\n' "--- $name"
  if "$@"; then
    echo "  OK"
  else
    echo "  FAIL"
    FAILED+=("$name")
  fi
}

# 파이썬 게이트는 컨테이너 안에서 돈다. **파이프를 걸지 마라** — 컨테이너 `sh`에는
# pipefail이 없어 exit code가 마지막 명령의 것이 되고, 게이트가 늘 통과한다.
py() {
  MSYS_NO_PATHCONV=1 wsl -e docker run --rm --network host \
    -v /var/run/docker.sock:/var/run/docker.sock \
    -v /usr/bin/docker:/usr/bin/docker:ro \
    -v /usr/libexec/docker/cli-plugins:/usr/libexec/docker/cli-plugins:ro \
    -v "$WSL_ROOT:/src" -e TESTCONTAINERS_RYUK_DISABLED=true \
    -e KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY="$GEO_KEY" \
    -e LIVE_KOR_TRAVEL_GEO_BASE_URL="$GEO_BASE" "$IMAGE" \
    sh -c "{ cd /repo && rm -rf src tests packages contracts alembic scripts .github docs docker \
      && tar -C /src --exclude=node_modules --exclude=.next --exclude=.react-doctor \
             --exclude=__pycache__ -cf - \
             src tests packages contracts alembic scripts .github docs docker \
             alembic.ini pyproject.toml package.json package-lock.json \
             .env.example docker-compose.yml docker-compose.host.yml \
             docker-compose.external-db.yml docker-compose.external-infra.yml \
             docker-compose.external-object-store.yml \
         | tar -C /repo -xf - ; } \
      || { echo 'FATAL: 소스 복사 실패 — 아래 결과는 낡은 트리의 것이다'; exit 97; }; \
      $1"
}

# `scripts/`와 `.github/`는 위에서 복사한다. 안 하면 test_gate_script_mirrors_ci가
# 이미지의 낡은 스크립트/워크플로를 읽어, 방금 고쳐도 옛 내용으로 판정한다
# (실제로 한 번 그렇게 실패했다).
#
# `pyproject.toml`도 복사한다 — coverage `fail_under`와 pytest 설정이 거기 있어서,
# 이미지의 낡은 사본을 읽으면 로컬이 **다른 기준으로** 판정한다.
#
# `cp -r`가 아니라 tar인 이유: `next build` 산출물 `.next/standalone`에 끊어진
# 심링크가 있어 `cp -r`가 non-zero로 끝난다. 예전에는 그 실패를 `;`로 삼켜
# **일부만 복사된 트리** 위에서 게이트가 돌았고, 복사 실패를 치명으로 바꾸자마자
# 드러났다. 빌드 산출물과 node_modules는 애초에 복사 대상이 아니다.
#
# `docs/`도 넣는다 — unit 테스트 7개가 `docs/runbooks/*`·`docs/deploy.md`·
# `docs/archive/**`를 읽는데, 빠져 있어 **이미지에 구워진 3일 낡은 사본**을 검사하고
# 있었다. 이 브랜치는 `docs/journal.md`·`resume.md`를 커밋했고 그 게이트는 그
# 변경을 보지 않은 채 green을 냈다(9라운드 적대 리뷰 F7).
#
# `docker/`도 넣는다 — `tests/unit/test_docker_dagster_runtime.py`가 이 디렉터리의
# entrypoint/bootstrap 스크립트를 읽고 **실제로 실행**한다. 빠져 있을 때 이미지에
# 구워진 사본은 `dagster-entrypoint.sh`가 1539B가 아니라 451B(runtime preflight 이전
# 세대)였고 `postgres-role-bootstrap.sh`는 **아예 없었다**. 그래서 4건이
# 실패했는데, 그건 소스의 결함이 아니라 낡은 사본을 검사한 결과였다 — CI는
# `actions/checkout`으로 전체 트리를 받으므로 같은 4건이 CI에서는 통과한다.
# 복사를 켜자 이 파일 114건이 전부 통과했다.
#
# 루트 파일(package.json / package-lock.json / docker-compose*.yml / .env.example)도
# **이름을 하나씩 적어** 복사한다. 예전에는 빠져 있어 그 파일을 읽는 테스트 6건이
# 이미지에 구워진 낡은 사본을 보고 실패했고, 그걸 "환경 노이즈"로 부르며 넘겼다.
# 낡은 사본을 읽는 것은 노이즈가 아니라 **틀린 것을 검사하는 것**이다.
# glob(`docker-compose*.yml`)을 쓰지 않는 이유: `sh -c` 안에서 glob은 tar의
# `-C`가 아니라 셸의 cwd(/repo)에 대해 펼쳐진다 — 조용히 다른 파일을 집는다.

repo() { MSYS_NO_PATHCONV=1 wsl -e bash -lc "cd $WSL_ROOT && $1"; }

# git이 필요한 게이트는 Git Bash(Windows) 쪽에서 돈다 — 위 주석 참조.
host_py() { ( cd "$ROOT" && eval "$1" ); }

# react-doctor 전용: 프론트 소스를 WSL 네이티브 fs로 복사해 돌린다(위 게이트 주석).
# node_modules는 심링크로 빌려 쓴다 — 복사하면 수 분이 더 걸린다.
doctor_on_native_fs() {
  MSYS_NO_PATHCONV=1 wsl -e bash -lc "
    set -e
    rm -rf /tmp/ktm-gate && mkdir -p /tmp/ktm-gate/frontend
    cd $WSL_ROOT/$ADMIN
    tar -cf - --exclude=node_modules --exclude=.next --exclude=.react-doctor .       | (cd /tmp/ktm-gate/frontend && tar -xf -)
    ln -sfn $WSL_ROOT/node_modules /tmp/ktm-gate/frontend/node_modules
    # CI와 **같은 npm script**를 돌린다(플래그가 갈라지지 않게). 사본 경로가
    # `frontend`로 끝나므로 감사기가 이 실행문을 그대로 식별한다 — 주석으로
    # 식별시키던 앞 판은 실행문을 지워도 감사기가 침묵하는 구멍이었다.
    cd /tmp/ktm-gate/frontend && $NPM run doctor
  "
}

# docker-images.yml 전용: CI와 **같은 스크립트를 같은 환경변수로** 돌린다.
# `oci` 출력은 registry도 `--load`도 요구하지 않고, `docker-buildx.sh`가 자기 buildx
# builder를 만들므로 로컬에서도 그대로 성립한다.
#
# 비싸다(CI 실측 14분 29초). 그래도 면제하지 않는 이유는, 이 게이트가 막으려는 결함이
# 정확히 **"로컬에서 안 돌려서 n150 격리 e2e에서야 드러나는 Dockerfile 결함"**이기
# 때문이다. 여기서 빼면 게이트를 만든 이유가 사라진다.
docker_images_build() {
  MSYS_NO_PATHCONV=1 wsl -e bash -lc "
    set -e
    cd $WSL_ROOT
    rm -rf /tmp/ktm-images-oci
    KOR_TRAVEL_MAP_DOCKER_PLATFORMS=linux/amd64 KOR_TRAVEL_MAP_BUILDX_OUTPUT=oci       KOR_TRAVEL_MAP_BUILDX_OCI_DIR=/tmp/ktm-images-oci bash scripts/docker-buildx.sh
  "
}

# 빌드가 조용히 일부만 굽는 것을 막는다. 기대 집합은 손으로 적지 않고
# `docker-buildx.sh`의 `build_one` 호출에서 파생한다 — CI 스텝과 같은 방식이다.
# 두 조각(`build_one`·`.oci`)은 **한 줄에** 있어야 감사기가 이 게이트를 실재로 본다.
docker_images_count() {
  MSYS_NO_PATHCONV=1 wsl -e bash -lc "
    set -e
    cd $WSL_ROOT
    expected=\$(grep -cE '^build_one ' scripts/docker-buildx.sh); produced=\$(find /tmp/ktm-images-oci -maxdepth 1 -name '*.oci' | wc -l)
    echo \"build_one 호출 \$expected건 / OCI 산출물 \$produced건\"
    [ \"\$produced\" = \"\$expected\" ]
  "
}

# vitest 전용: react-doctor와 같은 이유로 네이티브 fs 사본에서 돌린다.
vitest_on_native_fs() {
  MSYS_NO_PATHCONV=1 wsl -e bash -lc "
    set -e
    rm -rf /tmp/ktm-vitest && mkdir -p /tmp/ktm-vitest/frontend
    cd $WSL_ROOT/$ADMIN
    tar -cf - --exclude=node_modules --exclude=.next --exclude=.react-doctor .       | (cd /tmp/ktm-vitest/frontend && tar -xf -)
    ln -sfn $WSL_ROOT/node_modules /tmp/ktm-vitest/frontend/node_modules
    cd /tmp/ktm-vitest/frontend && $NPM run test
  "
}

if ! py 'python -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))"'; then
  echo "FATAL: $IMAGE를 실행하지 못했거나 Python 3.12가 아니다. CI와 같은 3.12 이미지를 KTM_BATTERY_IMAGE로 준다."
  exit 98
fi

echo "===== common-repo-tooling.yml"
# 조각·원장·alembic·가림 검사는 common 재사용 workflow가 돌린다(common `docs/runbooks/repo-tooling.md`).
# 로컬은 형제 checkout의 같은 도구를 쓴다 — `COMMON_ROOT`가 workflow에 고정한 commit과 같은 ref여야
# 한다. 도구는 `git`을 쓴다. 워크트리의 `.git`이 Windows 경로를 담고 있어 WSL/컨테이너에서는
# "not a git repository"로 죽는다 — Git Bash 쪽에서 돌려야 한다.
COMMON_ROOT="${KTM_COMMON_ROOT:-$ROOT/../kor-travel-common}"
run_gate "Common 채택 계약" host_py 'python3 -IB "${COMMON_ROOT}/tools/consumer_adoption.py" --base origin/main --repo kor-travel-map --app packages/kor-travel-map-admin/frontend --lock npm package-lock.json packages/kor-travel-map-admin/frontend --lock requirements docker/constraints-dagster.txt docker --palette packages/kor-travel-map-admin/frontend/src/app/globals.css both text-primary text-secondary surface-page --ux packages/kor-travel-map-admin/frontend'
run_gate "조각 형식" host_py 'python -X utf8 "$COMMON_ROOT/tools/fragments.py" --root . check'
run_gate "조각 규칙" host_py 'python -X utf8 "$COMMON_ROOT/tools/fragments.py" --root . policy --base origin/main'
run_gate "task 원장 규약" host_py 'python -X utf8 "$COMMON_ROOT/tools/task_ledger.py" --root . lint'
run_gate "task 원장 삭제 게이트" host_py 'python -X utf8 "$COMMON_ROOT/tools/task_ledger.py" --root . deletions --base origin/main'
run_gate "alembic 규약" host_py 'python -X utf8 "$COMMON_ROOT/tools/alembic_lint.py" --root . --require-path-literals'
run_gate "운영 정보 가림" host_py 'python -X utf8 "$COMMON_ROOT/tools/check_prod_redaction.py" --root . --patterns .prod-redaction-patterns --scope docs --all'

echo "===== lint.yml"
# provider 핀이 provider 기본 브랜치에 머지된 커밋인지 — GitHub 공개 저장소의 커밋 그래프를 받는다.
run_gate "provider 핀 머지 여부" host_py 'python scripts/check_provider_pins_merged.py'
run_gate "ruff check (CI 경로)" py 'python -m ruff check src tests packages/kor-travel-map-api/src packages/kor-travel-map-api/tests packages/kor-travel-map-dagster/src packages/kor-travel-map-dagster/tests'
run_gate "mypy core"    py 'python -m mypy --strict -p kortravelmap'
run_gate "mypy api"     py 'python -m mypy --strict -p kortravelmap.api'
run_gate "mypy dagster" py 'python -m mypy --strict -p kortravelmap.dagster'
run_gate "mypy d2 lane" py 'python -m mypy --strict scripts/admin_feature_live_fixture.py scripts/admin_feature_live_state.py scripts/admin_feature_live_supervisor.py scripts/lib/c7_prod_runtime.py scripts/dagster_run_completion_gate.py'
run_gate "mypy image scripts" py 'python -m mypy --strict docker/application-schema-head.py docker/dagster-storage-migrate.py'
run_gate "import-linter" py 'python -c "from importlinter.cli import lint_imports_command; lint_imports_command.main([])"'

echo "===== openapi.yml"
run_gate "OpenAPI drift" py 'python packages/kor-travel-map-api/scripts/export_openapi.py --profile all --check'

echo "===== ci.yml"
run_gate "pytest unit+lint" py \
  'pip install -c docker/constraints-dagster.txt "$(python scripts/knps_provider_requirement.py)" && timeout 1800 python -m pytest tests/unit tests/lint -q > /tmp/g1.log 2>&1; rc=$?; tail -20 /tmp/g1.log; exit $rc'
run_gate "pytest api" py \
  'timeout 1800 python -m pytest packages/kor-travel-map-api/tests/ -q --cov=packages/kor-travel-map-api/src/kortravelmap/api --cov-report=term-missing --cov-fail-under=70 > /tmp/g2.log 2>&1; rc=$?; tail -20 /tmp/g2.log; exit $rc'
run_gate "pytest dagster" py \
  'timeout 1800 python -m pytest packages/kor-travel-map-dagster/tests/ -q --cov=packages/kor-travel-map-dagster/src/kortravelmap/dagster --cov-report=term-missing --cov-fail-under=80 > /tmp/g3.log 2>&1; rc=$?; tail -20 /tmp/g3.log; exit $rc'
setup_geo_live
# live 모드라고 선언했으면 **정말 live여야 한다.** 터널이 끊기면 geo 5건이 조용히
# skip되고 로그에는 "실제 실행"만 남는다. 그 조용한 skip을 exit 96으로 바꾼다.
# CI `integration`의 lane(ADR-118): n150 공용 instance digest. CI처럼 이미지를 명시해 넘긴다 —
# digest는 손으로 적지 않고 정본(`_postgis_image.py`)에서 읽고, 읽기에 실패하면 멈춘다.
run_gate "pytest integration" py \
  'python scripts/geo_live_probe.py || exit 96; KTM_TEST_POSTGIS_IMAGE="$(python -c "from tests.integration._postgis_image import SHARED_GLIBC_POSTGIS_IMAGE as image; print(image)")" || exit 94; export KTM_TEST_POSTGIS_IMAGE; timeout 3000 python -m pytest tests/integration -q > /tmp/g4.log 2>&1; rc=$?; tail -25 /tmp/g4.log; python scripts/geo_live_probe.py --assert-ran /tmp/g4.log || exit 95; exit $rc'
if [ -n "$GEO_TUNNEL_PID" ]; then
  kill "$GEO_TUNNEL_PID" 2>/dev/null
  MSYS_NO_PATHCONV=1 wsl -e bash -lc 'pkill -f "N -L 12599" >/dev/null 2>&1' >/dev/null 2>&1
fi

echo "===== frontend.yml"
run_gate "audit:high"              repo "$NPM run audit:high"
# 2026-11-18 한시 완화(GHSA-fc5q-39xc-vjpf, docs/dev-environment.md §10.6) — CI와 같은 스텝.
run_gate "audit:dev:known"         repo "$NPM run audit:dev:known"
run_gate "verify:npm-tree"         repo "$NPM run verify:npm-tree"
run_gate "admin common dependencies" repo "$NPM -w $ADMIN run check:dependencies"
run_gate "verify:frontend-eslint"  repo "$NPM run verify:frontend-eslint"
run_gate "admin eslint (0 warnings)" repo "$NPM -w $ADMIN run lint"
run_gate "verify:react-doctor-config" repo "$NPM run verify:react-doctor-config"
# react-doctor는 `/mnt/f`(NTFS 마운트)에서 900초 스캔 예산을 넘겨 **코드와 무관하게**
# 실패한다. 실측: NTFS 마운트 = "Scan exceeded its overall time budget: 900s",
# WSL 네이티브 fs 사본 = "No issues found!" 2분 3초. CI는 네이티브 Linux fs다.
# 그래서 네이티브 fs로 복사해 돌린다 — 안 그러면 이 게이트가 로컬에서 늘 red라
# 사람이 무시하게 되고, 그러면 게이트가 없는 것과 같다.
run_gate "admin react-doctor" doctor_on_native_fs
run_gate "verify:next-sharp"       repo "$NPM run verify:next-sharp"
# vitest도 NTFS 마운트에서 느리다(react-doctor와 같은 이유). 네이티브 fs 사본에서 돌린다.
run_gate "admin vitest" vitest_on_native_fs
# Playwright spec·reporter 로드 검사(실행 없음, 서비스·브라우저 불필요). frontend.yml과 같은 명령.
run_gate "admin e2e spec load (--list)" repo "CI=1 $NPM -w $ADMIN run e2e:list"
run_gate "map-marker-react vitest" repo "$NPM -w packages/map-marker-react run test"
run_gate "map-marker-react typecheck" repo "$NPM -w packages/map-marker-react run typecheck"
run_gate "admin gen:types:check"   repo "$NPM -w $ADMIN run gen:types:check"
run_gate "user-client gen:types:check" repo "$NPM -w packages/kor-travel-map-user-client run gen:types:check"
run_gate "user-client type-check"  repo "$NPM -w packages/kor-travel-map-user-client run type-check"
# admin `type-check`는 tsc를 **두 번** 돌린다(app + e2e). 하나만 돌리면 절반이다.
run_gate "admin type-check (app+e2e)" repo "$NPM -w $ADMIN run type-check"
# CI는 이 스텝에 NEXT_PUBLIC_* 를 넣는다(frontend.yml). build-time inline이라 실
# 호출은 없고 임의 값이면 된다 — 안 넘기면 prerender가 "required in production"으로
# 죽어 코드 결함처럼 보인다.
run_gate "admin next build" repo   "NEXT_PUBLIC_KOR_TRAVEL_MAP_API=http://127.0.0.1:8087    NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL=http://127.0.0.1:12302    NEXT_PUBLIC_KOR_TRAVEL_GEO_BASE_URL=http://127.0.0.1:12201    $NPM -w $ADMIN run build"

echo "===== docker-images.yml"
run_gate "production Dockerfiles build" docker_images_build
run_gate "선언한 이미지가 모두 산출됐다" docker_images_count

echo
if [ ${#FAILED[@]} -eq 0 ]; then
  echo "미러링한 CI 차단 스텝을 모두 통과했다."
  exit 0
fi
echo "실패한 게이트 ${#FAILED[@]}개:"
printf '  - %s\n' "${FAILED[@]}"
exit 1
