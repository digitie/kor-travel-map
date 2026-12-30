"""통합 시험과 mocked e2e가 같은 PR 변경 목록으로 각각 실행 여부를 정한다."""

from __future__ import annotations

import os

from scripts._common.ci_changed_paths import changed_or_none
from scripts.ci_integration_scope import integration_needed
from scripts.ci_mocked_e2e_scope import e2e_needed


def scope(event_name: str, base_ref: str) -> dict[str, bool]:
    # base를 바꿔도 CI는 다시 돌지 않는다. main 대상 PR만 첫 부모와 비교해 줄인다.
    paths = (
        changed_or_none("HEAD^1") if (event_name, base_ref) == ("pull_request", "main") else None
    )
    if not paths:
        return {"integration": True, "e2e": True}
    print(f"변경 경로 {len(paths)}개")
    for path in paths[:20]:
        print(f"  {path!r}")
    return {"integration": integration_needed(paths), "e2e": e2e_needed(paths)}


def main() -> None:
    result = scope(os.environ.get("GITHUB_EVENT_NAME", ""), os.environ.get("GITHUB_BASE_REF", ""))
    lines = "".join(f"{name}={str(value).lower()}\n" for name, value in result.items())
    print(lines, end="")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(lines)


if __name__ == "__main__":
    main()
