"""CI admin mocked e2e job을 이 PR에서 돌릴지 판정하고, 그 결과를 잇는다.

admin frontend mocked Playwright e2e 전체 suite(``scripts/ci-mocked-e2e.sh``)는 frontend
이미지 빌드와 브라우저 실행이 들어가 화면 검사에서 가장 비싼 job이다. 그 suite가
읽는 것을 하나도 바꾸지 않은 PR(백엔드·문서만 바꾼 PR)에서는 돌리지 않는다.

두 하위 명령:

``scope``
    ``pull_request``에서만 변경 경로를 본다. 머지 커밋(``refs/pull/N/merge``)의 첫 부모는
    base tip이라 ``git diff HEAD^1 HEAD``가 PR이 바꾼 경로 전부다(``fetch-depth: 2``).
    ``--no-renames``로 이동의 **원래 경로도** 본다 — rename 감지가 켜져 있으면 새 경로만
    나와, frontend 밖으로 파일을 옮긴 PR이 e2e를 건너뛴다.
    경로 **하나라도** 아래 관련 목록에 들면 ``e2e=true``다. push·판정 실패·빈 목록은
    언제나 ``true``(fail-open — 시험을 더 도는 쪽으로만 틀린다).

``verdict``
    지금은 ``ci.yml``의 ``gate``가 같은 규칙으로 판정하므로 부르는 곳이 없다. ``ci.yml``의
    ``required-names``를 지울 때 함께 지운다. 실행 job이 ``success``이거나,
    ``skipped``이면서 ``scope``가 ``false``라고 말했을 때만 통과다. ``scope`` 자체가
    실패해 출력이 비면 실패다(fail-closed).

``ci_integration_scope.py``와 방향이 반대다 — 그쪽은 "통합 시험이 읽지 않는 경로"의 허용
목록이고, 이쪽은 "mocked e2e가 읽는 경로"의 목록이다. e2e가 읽는 표면이 훨씬 좁고 잘
정의돼 있어서다(frontend 이미지 빌드 입력 + spec + runner). 목록 밖의 입력이 생기면
그 변경은 e2e를 건너뛴다 — ``tests/unit/test_ci_mocked_e2e_scope.py``가 frontend 이미지의
빌드 입력(``docker/frontend.Dockerfile``의 ``COPY``)이 전부 목록 안인지 고정한다.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Sequence

#: mocked e2e 결과를 바꿀 수 있는 경로. 하나라도 걸리면 e2e를 돈다.
MOCKED_E2E_RELEVANT = re.compile(
    r"^(?:"
    # spec·runner·manifest·화면 소스·vendor tgz·Playwright config 전부.
    r"packages/kor-travel-map-admin/frontend/"
    # frontend가 workspace로 소비하는 공용 마커 패키지.
    r"|packages/map-marker-react/"
    # frontend 이미지 deps stage가 읽는 workspace manifest.
    r"|packages/kor-travel-map-user-client/package\.json$"
    # admin 화면 타입(`gen:types`)의 원천.
    r"|packages/kor-travel-map-api/openapi\.json$"
    # 루트 npm 입력.
    r"|package\.json$"
    r"|package-lock\.json$"
    r"|\.npmrc$"
    r"|\.nvmrc$"
    # frontend 이미지 빌드 입력.
    r"|\.dockerignore$"
    # runner는 `git archive HEAD`로 빌드 컨텍스트를 만든다 — eol·export-ignore가 바이트를 바꾼다.
    r"|\.gitattributes$"
    r"|docker/frontend\.Dockerfile$"
    r"|docker/install-healthcheck-curl\.sh$"
    r"|scripts/frontend-build-inputs\.mjs$"
    r"|scripts/frontend-source-digest\.mjs$"
    r"|scripts/verify-npm-tree\.mjs$"
    # 실행 환경과 이 판정 자체.
    r"|scripts/ci-mocked-e2e\.sh$"
    r"|scripts/ci_mocked_e2e_scope\.py$"
    r"|\.github/workflows/(?:mocked-e2e|ci)\.yml$"
    r")"
)


def e2e_needed(paths: Sequence[str]) -> bool:
    """변경 경로 중 하나라도 관련 목록에 들면 ``True``. 빈 목록도 ``True``다."""

    changed = [path for path in paths if path]
    if not changed:
        return True
    return any(MOCKED_E2E_RELEVANT.match(path) is not None for path in changed)


def _changed_paths() -> list[str] | None:
    try:
        result = subprocess.run(
            ["git", "diff", "--no-renames", "--name-only", "HEAD^1", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"변경 경로를 읽지 못했다 — mocked e2e를 돈다: {exc}", file=sys.stderr)
        return None
    return result.stdout.splitlines()


def scope(event_name: str, base_ref: str) -> bool:
    if event_name != "pull_request":
        print(f"{event_name or '(event 없음)'} — mocked e2e를 언제나 돈다")
        return True
    if base_ref != "main":
        # base를 바꿔도 CI가 다시 돌지 않는다. 다른 branch와 비교해 건너뛴 결과는
        # main으로 옮긴 뒤에도 성공으로 남는다.
        print(f"base가 main이 아니다({base_ref!r}) — mocked e2e를 언제나 돈다")
        return True
    paths = _changed_paths()
    if paths is None:
        return True
    needed = e2e_needed(paths)
    relevant = [path for path in paths if path and MOCKED_E2E_RELEVANT.match(path)]
    print(f"변경 경로 {len(paths)}개, mocked e2e 관련 {len(relevant)}개 → e2e={needed}")
    for path in relevant[:20]:
        print(f"  {path}")
    return needed


def verdict(run_result: str, needed: str) -> bool:
    if run_result == "success":
        return True
    return run_result == "skipped" and needed == "false"


def main(argv: Sequence[str]) -> int:
    if len(argv) >= 1 and argv[0] == "scope":
        run_suite = scope(
            os.environ.get("GITHUB_EVENT_NAME", ""), os.environ.get("GITHUB_BASE_REF", "")
        )
        line = f"e2e={'true' if run_suite else 'false'}\n"
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as handle:
                handle.write(line)
        else:
            print(line, end="")
        return 0
    if len(argv) == 3 and argv[0] == "verdict":
        run_result, needed = argv[1], argv[2]
        if verdict(run_result, needed):
            print(f"mocked e2e 실행 job={run_result}, 판정 e2e={needed or '(없음)'} — 통과")
            return 0
        print(
            f"::error::mocked e2e 실행 job={run_result}, 판정 e2e={needed or '(없음)'} — "
            "mocked e2e가 통과하지 않았거나 건너뛸 근거가 없다"
        )
        return 1
    print("usage: ci_mocked_e2e_scope.py scope | verdict <run-result> <needed>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
