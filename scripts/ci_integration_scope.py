"""CI ``integration`` job을 이 PR에서 건너뛰어도 되는지 판정하고, 그 결과를 잇는다.

PostGIS 통합 시험(``tests/integration``)은 ci workflow에서 가장 비싼 job이다. 문서·
CHANGELOG 조각·admin frontend만 바꾼 PR은 그 시험이 읽는 어떤 것도 바꾸지 않는다 —
그 PR에서는 runner를 18분 잡지 않는다.

두 하위 명령:

``scope``
    ``pull_request``에서만 변경 경로를 본다. 머지 커밋(``refs/pull/N/merge``)의 첫 부모는
    base tip이라 ``git diff HEAD^1 HEAD``가 PR이 바꾼 경로 전부다(``fetch-depth: 2``).
    **모든** 경로가 아래 허용 목록에 들 때만 ``integration=false``다. push·판정 실패·빈
    목록은 언제나 ``true``(fail-open — 시험을 더 도는 쪽으로만 틀린다).

``verdict``
    required check ``pytest integration (PostGIS, pg18)``을 내는 판정 job이 부른다.
    통합 실행 job이 ``success``이거나, ``skipped``이면서 ``scope``가 ``false``라고 말했을
    때만 통과다. ``scope`` 자체가 실패해 출력이 비면 실패다(fail-closed).

허용 목록은 보수적으로 둔다. 통합 시험이 저장소 파일을 읽는 곳은
``test_evidence_restore.py``의 ``docs/backup-restore.md`` 하나라 그 파일은 뺀다.
``tests/unit/test_ci_integration_scope.py``가 목록과 판정을 고정한다.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Sequence

#: 통합 시험이 읽지 않는 경로. 하나라도 밖이면 통합 시험을 돈다.
INTEGRATION_IRRELEVANT = re.compile(
    r"^(?:"
    r"docs/(?!backup-restore\.md$)"
    r"|changelog\.d/"
    r"|CHANGELOG\.md$"
    r"|README\.md$"
    r"|packages/kor-travel-map-admin/frontend/"
    r"|packages/map-marker-react/"
    r"|\.github/workflows/(?:frontend|mocked-e2e|common-frontend-policy)\.yml$"
    r")"
)


def integration_needed(paths: Sequence[str]) -> bool:
    """변경 경로 중 하나라도 허용 목록 밖이면 ``True``. 빈 목록도 ``True``다."""

    changed = [path for path in paths if path]
    if not changed:
        return True
    return any(INTEGRATION_IRRELEVANT.match(path) is None for path in changed)


def _changed_paths() -> list[str] | None:
    try:
        result = subprocess.run(
            ["git", "diff", "--no-renames", "--name-only", "HEAD^1", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"변경 경로를 읽지 못했다 — 통합 시험을 돈다: {exc}", file=sys.stderr)
        return None
    return result.stdout.splitlines()


def scope(event_name: str, base_ref: str) -> bool:
    if event_name != "pull_request":
        print(f"{event_name or '(event 없음)'} — 통합 시험을 언제나 돈다")
        return True
    if base_ref != "main":
        # base를 바꿔도 CI가 다시 돌지 않는다. 다른 branch와 비교해 건너뛴 결과는
        # main으로 옮긴 뒤에도 성공으로 남는다.
        print(f"base가 main이 아니다({base_ref!r}) — 통합 시험을 언제나 돈다")
        return True
    paths = _changed_paths()
    if paths is None:
        return True
    needed = integration_needed(paths)
    outside = [path for path in paths if path and INTEGRATION_IRRELEVANT.match(path) is None]
    print(f"변경 경로 {len(paths)}개, 통합 시험 관련 {len(outside)}개 → integration={needed}")
    for path in outside[:20]:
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
        line = f"integration={'true' if run_suite else 'false'}\n"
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
            print(f"통합 실행 job={run_result}, 판정 integration={needed or '(없음)'} — 통과")
            return 0
        print(
            f"::error::통합 실행 job={run_result}, 판정 integration={needed or '(없음)'} — "
            "통합 시험이 통과하지 않았거나 건너뛸 근거가 없다"
        )
        return 1
    print("usage: ci_integration_scope.py scope | verdict <run-result> <needed>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
