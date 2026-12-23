"""``scripts/verify-all-gates.sh``가 CI 차단 스텝을 빠뜨리지 않는지 검사한다.

2026-08-08~09에 같은 실패를 다섯 번 반복했다 — 변경 범위보다 좁은 집합만 검증하고
"green"이라 선언했다. 네 번째는 그 실패를 막으려고 만든 게이트 스크립트 자체가 CI
차단 스텝 22개 중 10개만 돌리면서 "전부 돌린다"고 적은 것이었고, 여섯 번째 적대
리뷰는 **이 감사 테스트조차** 변이 7종을 놓친다는 것을 실증했다:

- D 이름 없는 스텝(``- run:``)
- E 멀티라인 ``run: |``의 두 번째 이후 명령
- G 새 워크플로 파일 통째
- H 스텝의 자기 가드 제거(면제가 계속 유효한 척)
- I coverage 플래그 drift
- J·K **스크립트가 자기 게이트를 잃어도 침묵**(admin과 user-client의 같은 npm run
  이름을 구분 못 함)

그래서 이 판은 목록을 하드코딩하지 않는다. 워크플로 파일을 디렉터리에서 찾고,
차단 여부를 **트리거로** 판정하고, 스텝의 모든 명령을 본다. 감사가 자기 사각을
스스로 못 보면 그 위의 "green"은 근거가 되지 못한다.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "scripts" / "verify-all-gates.sh"
_WORKFLOW_DIR = _ROOT / ".github" / "workflows"

#: 이 트리거 중 하나라도 있으면 PR을 막는 워크플로다. ``workflow_dispatch`` 전용은
#: 수동 실행이라 로컬 미러링 대상이 아니다.
_BLOCKING_TRIGGERS = ("pull_request", "push", "merge_group")

#: CI에 있으나 로컬에서 **의도적으로** 돌리지 않는 명령과 그 이유.
#: 새 항목을 넣을 때는 반드시 이유를 적는다 — 이유 없는 면제가 곧 다음 사각이다.
_EXEMPT: dict[str, str] = {
    "ruff format --check": (
        "lint.yml에서 `if: false`다. 이 저장소는 자동 format을 쓰지 않으며 286개 "
        "파일이 재포맷 대상이라 켜면 즉시 red가 된다."
    ),
    "python -m pip install": "의존성 설치는 컨테이너 이미지가 대신한다.",
    "pip install": "의존성 설치는 컨테이너 이미지가 대신한다(위 항목과 같은 이유).",
    "mv ": "coverage 데이터 이동은 job 간 전달용이라 로컬에 대응물이 없다.",
    "npx --yes npm@12.2.3 ci": "의존성 설치. 로컬은 이미 설치된 node_modules를 쓴다.",
    "if [ -d tests/fixtures ]": (
        "fixture-replay 스텝은 `if [ -d tests/fixtures ]`로 **자기 자신을 가드**한다. "
        "이 저장소에 tests/fixtures가 없어 CI에서도 echo만 하고 끝난다. 면제 키가 그 "
        "가드 문자열 자체이므로, 가드를 없애 진짜 차단 게이트가 되면 이 면제는 더 "
        "이상 매치되지 않고 감사가 즉시 실패한다."
    ),
    "echo ": "안내 출력은 게이트가 아니다 — 실패를 만들 수 없으므로 미러링 대상이 아니다.",
    "python scripts/ci_integration_scope.py ": (
        "ci.yml의 job 사이 배선이다 — `scope`는 PR 변경 경로로 integration 실행을 건너뛸지 "
        "정하고, `verdict`는 그 실행 job의 결과(needs.*.result)를 required check로 옮긴다. "
        "로컬은 언제나 integration 전체를 돌고 job 결과라는 입력이 없어 대응물이 없다. "
        "판정 규칙은 tests/unit/test_ci_integration_scope.py가 고정한다."
    ),
    "python3 scripts/ci_mocked_e2e_scope.py ": (
        "아래 항목과 같은 배선(판정 job은 setup-python 없이 runner 이미지의 python3를 쓴다)."
    ),
    "python scripts/ci_mocked_e2e_scope.py ": (
        "frontend.yml의 job 사이 배선이다 — `scope`는 PR 변경 경로로 mocked e2e 실행을 건너뛸지 "
        "정하고, `verdict`는 그 실행 job의 결과(needs.*.result)를 check `admin mocked e2e`로 "
        "옮긴다. job 결과라는 입력이 로컬에 없다. 판정 규칙은 "
        "tests/unit/test_ci_mocked_e2e_scope.py가 고정한다."
    ),
    "bash scripts/ci-mocked-e2e.sh": (
        "admin mocked e2e 전체 suite. runner가 **clean exact-HEAD git checkout**을 요구한다"
        "(HEAD를 archive해 frontend 이미지를 빌드하고 build-info revision·source digest를 대조). "
        "이 스크립트는 dirty 작업본을 tar로 복사해 돌고 Windows worktree의 `.git`은 WSL에서 "
        "읽히지 않아 같은 전제를 만들 수 없다. 로컬 재현은 Linux clean clone에서 같은 스크립트를 "
        "직접 부른다(docs/dev-environment.md §8.1.2)."
    ),
    "python scripts/ci_test_shards.py ": (
        "ci.yml이 한 suite를 여러 runner로 나눌 때 이 조각이 돌 파일을 고른다. "
        "로컬은 나누지 않고 같은 pytest 명령으로 전체를 돈다. "
        "규칙은 tests/unit/test_ci_test_shards.py가 고정한다."
    ),
    "python .kt-common/tools/shard_tests.py verify ": (
        "위 조각들의 합이 전체 시험 목록과 같은지 본다. 로컬은 나누지 않아 합칠 것이 없다."
    ),
    "python -m coverage combine ": (
        "job이 나눠 잰 coverage 원시 데이터를 합친다. 로컬은 나누지 않아 합칠 것이 없다 — "
        "`mv `와 같은 job 간 전달이다. 합친 뒤의 임계는 면제가 아니다(아래 두 항목)."
    ),
    "python -m coverage report --show-missing": (
        "unit과 integration을 합산해 pyproject `fail_under`를 판정한다(ci.yml integration-gate). "
        "로컬은 두 suite를 따로 돌아 합산 입력이 없다. 임계 값은 "
        "test_documented_integration_coverage_threshold_matches_pyproject가 고정한다. "
        "`report --fail-under=N`은 면제하지 않는다 — 같은 임계가 로컬 pytest에 있어야 한다."
    ),
    "python -m coverage xml": "분석용 산출물을 만들 뿐이고 아무것도 판정하지 않는다.",
}


def _blocking_workflows() -> list[Path]:
    """PR을 막는 워크플로를 **디렉터리에서 찾는다**(하드코딩하지 않는다).

    파일 목록을 상수로 박으면 새 워크플로가 통째로 추가돼도 감사가 침묵한다
    (적대 리뷰 변이 G).
    """

    candidates = sorted(
        [*_WORKFLOW_DIR.glob("*.yml"), *_WORKFLOW_DIR.glob("*.yaml")]
    )
    found: list[Path] = []
    reusable: set[str] = set()
    for path in candidates:
        text = path.read_text(encoding="utf-8")
        # 헤더는 **열 0의 ``jobs:``**까지다. `text.split("jobs:")`는 주석이나 문자열
        # 안의 `jobs:` 한 조각에도 잘려, 그 앞에 트리거가 없으면 워크플로가 통째로
        # 안 보인다(적대 리뷰 8라운드 X5b). 주석 줄은 트리거 근거가 아니다.
        header_lines: list[str] = []
        for line in text.splitlines():
            if re.match(r"^jobs:\s*$", line):
                break
            if not line.lstrip().startswith("#"):
                header_lines.append(line)
        header = "\n".join(header_lines)
        # `on: pull_request:` 뿐 아니라 `on: [push, pull_request]` 배열도 차단이다.
        if any(
            re.search(rf"(?<![A-Za-z_]){trigger}(?![A-Za-z_])", header)
            for trigger in _BLOCKING_TRIGGERS
        ):
            found.append(path)
            # 차단 워크플로가 job-level `uses:`로 부르는 재사용 워크플로도 차단이다.
            reusable.update(
                re.findall(r"uses:\s*\./\.github/workflows/([\w.-]+)", text)
            )
    for name in sorted(reusable):
        target = _WORKFLOW_DIR / name
        if target.exists() and target not in found:
            found.append(target)
    return found


def _step_commands(lines: list[str], begin: int, stop: int) -> list[str]:
    """한 스텝의 ``run:`` 명령을 **전부** 돌려준다.

    멀티라인 ``run: |``은 줄마다 별개 명령이다 — 첫 줄만 보면 두 번째 이후가
    무방비가 된다(변이 E).
    """

    block = lines[begin:stop]
    if any(re.match(r"^\s*if:\s*false\s*$", entry) for entry in block):
        return []
    commands: list[str] = []
    for entry in block:
        # 로컬 composite action은 임의의 명령을 돌린다 — `run:`만 보면 안 보인다.
        local_action = re.match(r"^\s*(?:- )?uses:\s*(\./[\w./-]+)\s*$", entry)
        # 재사용 workflow는 action이 아니다. `_blocking_workflows`가 그 파일의 명령을 따로 읽는다.
        if local_action is not None and not local_action.group(1).startswith(
            "./.github/workflows/"
        ):
            commands.append(f"uses {local_action.group(1)}")
    for offset, entry in enumerate(block):
        run = re.match(r"^(\s*)(?:- )?run: (.*)$", entry)
        if run is None:
            continue
        body = run.group(2).strip()
        if body != "|":
            commands.append(body)
            break
        indent = len(run.group(1)) + 2
        raw: list[str] = []
        for follow in lines[begin + offset + 1 : stop]:
            if follow.strip() and not follow.startswith(" " * indent):
                break
            text = follow.strip()
            # 쉘 주석은 명령이 아니다 — 게이트로 세면 감사가 헛짚는다.
            if text and not text.startswith("#"):
                raw.append(text)
        # 제어 흐름이 있는 블록은 **쪼개지 않는다**. `if [ -d … ]`로 자기를 가드하는
        # 스텝을 줄 단위로 나누면 가드와 본체가 떨어져, 가드를 없애는 변경(변이 H)이
        # 면제 매칭을 그대로 통과한다. 순차 명령 블록만 줄마다 본다(변이 E).
        if any(re.match(r"^(if|for|while|case)\b", entry) for entry in raw):
            commands.append(" ".join(raw))
            break
        current: list[str] = []
        for text in raw:
            current.append(text)
            if not text.endswith("\\"):
                commands.append(" ".join(part.rstrip("\\").strip() for part in current))
                current = []
        break
    return commands


#: kor-travel-common 재사용 workflow → 그 job이 돌리는 common 도구(`common-repo-tooling.yml`).
#: job-level ``uses:``라 ``run:`` 스텝이 없어도 게이트다 — 로컬은 형제 checkout의 같은 도구를
#: 돌려야 한다. 여기 없는 common 재사용 workflow(frontend-consumer-guard 등)는 종전대로
#: 미러 대상 밖이다.
_COMMON_REUSABLE_TOOLS: dict[str, str] = {
    "fragments-check.yml": "tools/fragments.py",
    "task-ledger-check.yml": "tools/task_ledger.py",
    "alembic-check.yml": "tools/alembic_lint.py",
    "redaction-check.yml": "tools/check_prod_redaction.py",
}


def _workflow_commands() -> dict[str, list[str]]:
    """차단 워크플로의 ``run:`` 명령을 모은다.

    스텝 경계는 ``- name:`` **또는 이름 없는 ``- run:``**(변이 D)에서 시작해 다음
    스텝 시작까지다. 고정 크기 창으로 자르면 주석이 길 때 스텝을 통째로 놓친다.
    common 재사용 workflow job은 ``common <도구 경로>`` 의사 명령으로 센다.
    """

    found: dict[str, list[str]] = {}
    for path in _blocking_workflows():
        lines = path.read_text(encoding="utf-8").split("\n")
        starts = [
            index
            for index, line in enumerate(lines)
            if re.match(r"^\s*- (name|run|uses): ", line)
        ]
        starts.append(len(lines))
        commands: list[str] = []
        for begin, stop in zip(starts, starts[1:], strict=False):
            commands.extend(_step_commands(lines, begin, stop))
        for line in lines:
            reusable = re.match(
                r"^\s*uses:\s*digitie/kor-travel-common/\.github/workflows/([\w.-]+)@",
                line,
            )
            if reusable is not None and reusable.group(1) in _COMMON_REUSABLE_TOOLS:
                commands.append(f"common {_COMMON_REUSABLE_TOOLS[reusable.group(1)]}")
        found[path.name] = commands
    return found


def _is_exempt(command: str) -> bool:
    """면제는 **명령의 접두**로만 판정한다.

    부분문자열 면제는 밀수 토큰이 된다 — 진짜 차단 스텝을
    ``bash scripts/verify-x.sh && echo done``이나
    ``pip install ruff && bash scripts/verify-x.sh``로 적으면 ``echo ``/``pip install``
    이 명령 **어딘가에** 있다는 이유로 통째로 면제됐다(적대 리뷰 8라운드 X3·X4·X6·X7).
    면제표의 "echo는 실패를 만들 수 없다"는 서술도 그래서 거짓이었다 — 코드가 하던
    일은 "echo인 명령"이 아니라 "echo를 포함한 명령"의 면제였다.

    로컬 composite action(``uses ./…``)은 저장소 안의 임의 명령을 돌리므로 게이트다.
    """

    if command.startswith("uses ./"):
        return False
    # 제어 흐름 블록(`if … fi`)은 통째로 하나의 명령이다. 단, **`fi` 뒤에 남는 것이
    # 있으면** 그건 가드와 무관한 별개 명령이므로 면제가 아니다 — 예전에는 가드
    # 블록 뒤에 한 줄을 덧붙여 통째로 면제받을 수 있었다(9라운드 R16).
    if command.startswith("if "):
        stripped = command.rstrip()
        if not stripped.endswith(" fi"):
            # `fi` 뒤에 무언가 남았다 = 가드와 무관한 별개 명령이 붙어 있다.
            return False
        head = stripped[: -len(" fi")]
        # `partition(" fi")`를 쓰면 안 된다 — 본문의 " fixture"에도 걸려 블록이
        # 엉뚱한 데서 잘린다(실측으로 밟았다).
        return any(head.startswith(marker) for marker in _EXEMPT)
    # 이어 붙인 명령은 **구간마다** 판정한다. `&&`만 갈랐더니 `;`와 `||`가 그대로
    # 열려 있었다(9라운드 R14·R15) — `echo start; bash verify.sh`가 `echo ` 접두로
    # 통째 면제됐다. 세 연결자를 모두 가른다.
    segments = [
        segment.strip()
        for segment in re.split(r"&&|\|\||;", command)
        if segment.strip()
    ]
    return bool(segments) and all(
        any(segment.startswith(marker) for marker in _EXEMPT) for segment in segments
    )


_ADOPTION_CI = 'cd consumer && python3 -IB ../common/tools/consumer_adoption.py --base "$BASE" '
_ADOPTION_LOCAL = 'python3 -IB "${COMMON_ROOT}/tools/consumer_adoption.py" --base origin/main '


def _identifying_fragments(command: str) -> list[str] | None:
    """스텝을 유일하게 식별하는 조각들. 하나라도 스크립트에 없으면 누락이다."""

    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    # npm 잠금 인자가 npm 실행 명령으로 분류되기 전에 전체 채택 인자를 대조한다.
    if command.startswith(_ADOPTION_CI):
        return [
            "tools/consumer_adoption.py",
            "--base origin/main " + command.removeprefix(_ADOPTION_CI),
        ]
    npm_index = next(
        (i for i, token in enumerate(tokens) if re.fullmatch(r"npm(?:@[0-9][^ ]*)?", token)),
        None,
    )
    if npm_index is not None:
        rest = tokens[npm_index + 1 :]
        if "run" not in rest or rest.index("run") + 1 >= len(rest):
            return None
        script = rest[rest.index("run") + 1]
        if not re.fullmatch(r"[a-z0-9:-]+", script):
            return None
        # native-fs 사본도 frontend 디렉터리 이름을 유지한다. 기존 CI/local
        # workspace 구분을 보존하며 pinned npm과 기본 npm을 같은 명령으로 읽는다.
        fragments = [f"run {script}"]
        for i, token in enumerate(rest):
            if token in {"-w", "--workspace"} and i + 1 < len(rest):
                fragments.append(rest[i + 1].rsplit("/", 1)[-1])
                break
            if token.startswith(("-w=", "--workspace=")):
                fragments.append(token.split("=", 1)[1].rsplit("/", 1)[-1])
                break
        return fragments
    if command.startswith("uses "):
        return [command.split(maxsplit=1)[1]]
    if command.startswith("common "):
        return [command.split(maxsplit=1)[1]]
    if "export_openapi.py" in command:
        # `--check`가 빠지면 검사가 아니라 재작성이 된다 — 로컬이 drift를 만들고도
        # 통과한다. **이 분기는 아래 일반 script 분기보다 먼저 와야 한다** —
        # 순서가 뒤바뀌면 경로만 조각이 되어 플래그 drift를 놓친다(변이 N6).
        fragments = ["export_openapi.py"]
        fragments.extend(
            flag for flag in ("--check", "--profile all") if flag in command
        )
        return fragments
    if "build_one" in command:
        # 산출물 수 대조 스텝(docker-images.yml). 로컬이 빌드만 하고 대조를 빼면
        # "일부만 구워도 통과"가 그대로 남는다. 아래 일반 script 분기보다 **먼저**
        # 와야 한다 — 이 블록도 `scripts/docker-buildx.sh`를 담고 있어서, 순서가
        # 뒤바뀌면 빌드 스텝과 같은 조각으로 접혀 대조가 사라져도 침묵한다.
        return ["build_one", ".oci"]
    if re.search(r"(?:^|\s)mypy\s", command):
        # mypy는 `-p <package>`와 **파일 경로** 두 형태로 쓰인다. 이 분기는 아래
        # 일반 script 분기보다 **먼저 와야 한다** — 경로 형태가 거기에 먼저 잡히면
        # 경로만 조각이 되어 `--strict`가 사라져도 감사가 침묵한다. 종전에는
        # `mypy --strict -p ...`만 보는 분기가 script 분기 **뒤에** 있어서, 파일을
        # mypy에 편입한 순간 변이 N4가 그 형태로 되살아났다(적대 리뷰 9라운드).
        tokens = command.split()
        rest = tokens[tokens.index("mypy") + 1 :]
        fragments = [token for token in rest if token.startswith("--")]
        position = 0
        while position < len(rest):
            token = rest[position]
            if token == "-p" and position + 1 < len(rest):
                fragments.append(f"-p {rest[position + 1]}")
                position += 2
                continue
            if not token.startswith("-"):
                fragments.append(token)
            position += 1
        return fragments
    # `.sh`와 `.mjs`도 본다. 종전에는 `.py`만 봐서 CI가 셸 스크립트를 게이트로 돌리면
    # 감사기가 그 형태를 **식별하지 못했다** — 그러면 면제표로 밀어 넣는 것 외에
    # 길이 없었고, 면제는 곧 사각이다(docker-images.yml에서 실제로 밟았다).
    script_call = re.search(r"(scripts/[\w./-]+\.(?:py|sh|mjs))", command)
    if script_call is not None:
        return [script_call.group(1)]
    if command.startswith("pytest "):
        # 경로를 **전부** 요구한다. 첫 경로 하나만 보면 로컬이
        # `pytest tests/unit tests/lint` -> `pytest tests/unit`으로 줄여도 통과한다
        # (적대 리뷰 8라운드 X1). 같은 축소를 ruff/mypy에는 이미 막아 놓고 pytest만
        # 빠져 있었다.
        fragments = [
            token
            for token in command.split()[1:]
            if not token.startswith("-") and "/" in token
        ]
        if not fragments:
            fragments = [command.split()[1]]
        gate = re.search(r"--cov-fail-under=(\d+)", command)
        if gate is not None and gate.group(1) != "0":
            fragments.append(f"--cov-fail-under={gate.group(1)}")
        return fragments
    if command.startswith("python -m coverage report"):
        # 나눠 돈 suite의 임계는 합산에서 판정한다. 로컬은 같은 임계를 pytest에 직접 건다.
        gate = re.search(r"--fail-under=(\d+)", command)
        return [f"--cov-fail-under={gate.group(1)}"] if gate is not None else None
    if command.startswith("ruff check"):
        # 경로를 전부 요구한다. `ruff check` 하나만 보면 로컬이 7경로 중 1개로
        # 좁혀도 통과한다(적대 리뷰 7라운드 변이 N3).
        return ["ruff check", *command.split()[2:]]
    if "lint_imports_command" in command:
        return ["lint_imports_command"]
    return None


def _contains_token(line: str, fragment: str) -> str | None:
    """조각이 **토큰 경계에서** 나타나는지 본다.

    단순 부분문자열이면 조각을 서로 빌려준다 — `-p kortravelmap`이
    `-p kortravelmap.api` 줄에도 매치돼 `mypy core` 게이트를 지워도 감사기가
    침묵했다(적대 리뷰 7라운드). 조각 뒤에 식별자 문자가 이어지면 다른 대상이다.
    """

    start = 0
    while True:
        index = line.find(fragment, start)
        if index < 0:
            return None
        after = index + len(fragment)
        trailing = line[after : after + 1]
        if trailing not in {".", "-", "_", "/", ":"} and not trailing.isalnum():
            return line
        start = after


def _expanded_script_lines() -> list[str]:
    """스크립트 줄을 **셸 변수를 펼친 상태로** 돌려준다.

    게이트가 `$ADMIN` 같은 변수를 쓰면 리터럴 경로가 그 줄에 없다. 펼치지 않으면
    감사가 실재하는 게이트를 없다고 오판한다 — 반대로 펼치지 않은 채 조각을 느슨히
    잡으면 변이 J·K(다른 게이트가 조각을 빌려줌)를 놓친다.
    """

    text = _SCRIPT.read_text(encoding="utf-8")
    assignments = dict(re.findall(r'^([A-Z_]+)="([^"]*)"$', text, flags=re.M))
    logical: list[str] = []
    pending: list[str] = []
    for line in text.splitlines():
        # **주석은 증거가 아니다.** 실행문을 지우고 같은 문자열을 주석으로 남기면
        # 게이트가 사라져도 감사기가 침묵한다 — 실제로 커밋 5235c910이 그렇게 해서
        # react-doctor 게이트를 주석만으로 통과시켰고, 적대 리뷰 7라운드가 잡았다.
        if line.lstrip().startswith("#"):
            continue
        for name, value in assignments.items():
            line = line.replace(f"${name}", value)
        # 줄바꿈 이어쓰기(`\`)는 한 논리 줄이다. 안 이으면 이어진 쪽 조각이
        # `run_gate` 호출과 떨어져, 아래 도달성 판정에서 사라진다.
        if line.rstrip().endswith("\\"):
            pending.append(line.rstrip()[:-1])
            continue
        logical.append(" ".join([*pending, line]) if pending else line)
        pending = []
    if pending:
        logical.append(" ".join(pending))
    return logical


def _gate_lines() -> list[str]:
    """**``run_gate``로 실제 실행되는** 줄만 돌려준다.

    스크립트 어딘가에 조각이 있기만 하면 되는 판정은 약하다 — 실행문을 지워도
    헬퍼 함수 본문이나 주석에 같은 문자열이 남아 감사기가 침묵한다(변이 M7:
    ``run_gate "admin react-doctor" doctor_on_native_fs``를 지워도
    ``doctor_on_native_fs`` 본문의 ``run doctor``가 조각을 대신 만족시켰다).

    그래서 도달성을 본다: ``run_gate`` 호출 줄, 그리고 그 줄이 **이름으로 부르는**
    함수의 본문만 증거로 인정한다. 아무도 부르지 않는 함수는 죽은 코드다.
    """

    gate_lines: list[str] = []
    for line in _expanded_script_lines():
        if not line.lstrip().startswith('run_gate "'):
            continue
        gate_lines.append(line)
        gate_lines.extend(_helper_bodies_for(line))
    return gate_lines


def _shell_function_bodies() -> dict[str, list[str]]:
    bodies: dict[str, list[str]] = {}
    current: str | None = None
    for line in _expanded_script_lines():
        define = re.match(r"^(\w+)\(\)\s*\{", line)
        if define is not None:
            current = define.group(1)
            bodies[current] = []
            continue
        if current is not None:
            if line.startswith("}"):
                current = None
            else:
                bodies[current].append(line)
    return bodies


def _helper_bodies_for(line: str) -> list[str]:
    """``line``이 **이름으로 부르는** 함수의 본문(간접 호출 포함)."""

    bodies = _shell_function_bodies()
    collected: list[str] = []
    seen: set[str] = set()
    queue = [name for name in bodies if _contains_token(line, name)]
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        collected.extend(bodies[name])
        queue.extend(
            other
            for entry in bodies[name]
            for other in bodies
            if other not in seen and _contains_token(entry, other)
        )
    return collected


def test_gate_script_covers_every_ci_blocking_command() -> None:
    """CI가 돌리는 명령의 **식별 가능한 조각**이 게이트 스크립트에 있어야 한다.

    문자열 동등이 아니라 조각 포함으로 본다 — 로컬은 컨테이너/``python -m`` 접두가
    붙어 명령이 그대로 같을 수 없기 때문이다.
    """

    # 조각을 파일 전체에서 따로 찾으면 안 된다 — admin과 user-client의 게이트가
    # 서로의 조각을 빌려줘, 스크립트가 둘 중 하나를 지워도 통과한다(변이 J·K).
    # **한 줄에 모두** 있어야 그 게이트가 실재하는 것이다.
    script_lines = _gate_lines()
    missing: list[str] = []
    unrecognized: list[str] = []
    for workflow, commands in _workflow_commands().items():
        for command in commands:
            if _is_exempt(command):
                continue
            fragments = _identifying_fragments(command)
            if fragments is None:
                # 알아보지 못하는 명령 형태를 조용히 넘기면 새 게이트가 무방비로
                # 추가된다. 인식 규칙을 넓히거나 _EXEMPT에 이유와 함께 적어야 한다.
                unrecognized.append(f"{workflow}: {command[:90]}")
                continue
            if not any(
                all(_contains_token(line, fragment) for fragment in fragments)
                for line in script_lines
            ):
                missing.append(f"{workflow}: {command[:80]} (조각 {fragments})")

    assert missing == [], (
        "CI 차단 스텝이 scripts/verify-all-gates.sh에 없다. 스크립트에 추가하거나, "
        "돌리지 않는 이유를 _EXEMPT에 적어라:\n" + "\n".join(missing)
    )
    assert unrecognized == [], (
        "이 명령 형태를 감사기가 식별하지 못한다 — 조용히 통과시키면 새 게이트가 "
        "무방비가 된다. _identifying_fragments에 규칙을 넣거나 _EXEMPT에 이유를 "
        "적어라:\n" + "\n".join(unrecognized)
    )


def test_common_adoption_mirrors_all_consumer_arguments() -> None:
    """CI와 로컬이 같은 범위를 단일 호출로 검사해야 한다."""
    [command] = _workflow_commands()["common-adoption.yml"]
    [line] = [entry for entry in _gate_lines() if "tools/consumer_adoption.py" in entry]
    _, runner, invocation = shlex.split(line)[1:]
    assert runner == "host_py"
    assert invocation.startswith(_ADOPTION_LOCAL)
    assert command.startswith(_ADOPTION_CI)
    args = shlex.split(command.removeprefix(_ADOPTION_CI))
    assert shlex.split(invocation.removeprefix(_ADOPTION_LOCAL)) == args
    assert args.count("--lock") == 2
    assert args.count("--palette") == args.count("--ux") == 1


def test_blocking_workflows_are_discovered_not_hardcoded() -> None:
    """차단 워크플로를 디렉터리에서 찾는다 — 새 파일이 생기면 자동으로 포함된다."""

    names = {path.name for path in _blocking_workflows()}
    assert {"ci.yml", "lint.yml", "openapi.yml", "frontend.yml"} <= names
    # workflow_dispatch 전용은 PR을 막지 않으므로 미러링 대상이 아니다.
    assert "postgis-only.yml" not in names


def test_gate_sources_have_no_invisible_control_characters() -> None:
    """감사기·게이트 스크립트에 보이지 않는 제어문자가 없어야 한다.

    2026-08-09에 같은 사고를 두 번 냈다 — 셸 헤어독으로 파일을 고치면서 정규식
    `\b`(단어 경계)가 **백스페이스 문자(0x08)로 들어갔다**. 눈으로도 diff로도
    보이지 않고 패턴만 조용히 무력화된다. 첫 번째는 제어 흐름 감지를, 두 번째는
    차단 워크플로 판정을 통째로 죽였다(둘 다 "잡아야 할 것을 안 잡는" 방향이다).

    탭과 개행만 허용한다.
    """

    allowed = {0x09, 0x0A, 0x0D}
    for path in (Path(__file__), _SCRIPT, _ROOT / "scripts" / "audit-mutation-battery.py"):
        raw = path.read_bytes()
        bad = sorted({byte for byte in raw if byte < 0x20 and byte not in allowed})
        assert bad == [], f"{path.name}에 제어문자 {[hex(b) for b in bad]}"


def test_documented_integration_coverage_threshold_matches_pyproject() -> None:
    """스크립트가 적어 둔 integration 합산 임계가 실제 설정과 같아야 한다.

    CI의 integration 스텝은 ``--cov-fail-under``를 주지 않는다 — 임계는
    ``pyproject.toml``의 ``fail_under``에서 **암묵적으로** 온다. 그래서 조각 감사로는
    이 축의 drift가 보이지 않는다(적대 리뷰 8라운드 A6). 로컬이 그 합산 게이트를
    재현하지 못한다는 사실은 스크립트 머리말에 적혀 있고, 여기서는 **적어 둔 숫자가
    거짓이 되지 않게** 못을 박는다.
    """

    pyproject = (_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r"^fail_under\s*=\s*(\d+)", pyproject, flags=re.M)
    assert match is not None, "pyproject.toml에 fail_under가 없다"
    header = _SCRIPT.read_text(encoding="utf-8")
    assert f"fail_under={match.group(1)}" in header, (
        f"스크립트 머리말의 임계가 pyproject({match.group(1)})와 다르다"
    )


def _run_gate_invocations() -> list[str]:
    """``run_gate`` **호출 줄만** 돌려준다(헬퍼 본문 제외).

    무력화 검사는 호출 줄에 걸어야 한다 — 헬퍼 본문에는 정당한 파이프가 있다
    (``py()``의 ``tar | tar``). 대상을 좁히지 않으면 검사가 거짓 양성으로 죽고,
    죽은 검사는 없는 검사다.
    """

    return [
        line
        for line in _expanded_script_lines()
        # `run_gate() {` 정의 줄은 호출이 아니다.
        if line.lstrip().startswith('run_gate "')
    ]


def test_gate_commands_do_not_pipe_away_their_exit_code() -> None:
    """게이트 명령에 파이프를 걸면 종료코드가 마지막 명령의 것이 된다.

    ``py()`` 주석이 이 실패 모드를 적어 두고 있었는데 검사는 없었다 —
    ``py 'python -m mypy --strict -p kortravelmap | cat'`` 한 번으로 게이트가
    영원히 통과한다(컨테이너 ``sh``에 pipefail이 없다). 9라운드 적대 리뷰 R5.
    """

    single_pipe = re.compile(r"(?<!\|)\|(?!\|)")
    offenders = [
        line.strip()[:110]
        for line in _run_gate_invocations()
        if single_pipe.search(line)
    ]
    assert offenders == [], (
        "게이트 명령에 파이프가 있다 — 종료코드가 파이프 마지막 명령의 것이 된다:\n"
        + "\n".join(offenders)
    )


def test_gate_runner_is_one_of_the_declared_helpers() -> None:
    """게이트 실행자를 ``echo`` 같은 것으로 바꿔치기하면 조각은 그대로 남는다.

    ``run_gate "pytest api" py '...'`` -> ``run_gate "pytest api" echo '...'``는
    조각(경로·플래그)이 전부 줄에 남아 미러링 감사를 통과하면서 아무것도 실행하지
    않는다(9라운드 R8). 실행자를 **선언된 헬퍼 집합**으로 못 박는다.
    """

    text = _SCRIPT.read_text(encoding="utf-8")
    helpers = set(re.findall(r"^(\w+)\(\)\s*\{", text, flags=re.M)) - {"run_gate"}
    bad: list[str] = []
    for line in _run_gate_invocations():
        parts = re.match(r'\s*run_gate\s+"[^"]*"\s+(\S+)', line)
        if parts is None or parts.group(1) not in helpers:
            bad.append(line.strip()[:110])
    assert bad == [], (
        f"게이트 실행자가 선언된 헬퍼({sorted(helpers)})가 아니다:\n" + "\n".join(bad)
    )


def test_gate_script_accounts_for_failures_and_exits_nonzero() -> None:
    """실패 회계와 종료코드는 도달성 판정 **밖**이라 아무도 안 보고 있었다.

    ``FAILED+=("$name")`` 한 줄을 지우거나 마지막 ``exit 1``을 ``exit 0``으로
    바꾸면 게이트 25개가 전부 FAIL을 찍어도 스크립트는 0으로 끝난다(9라운드 R6·R7).
    """

    text = _SCRIPT.read_text(encoding="utf-8")
    assert 'FAILED+=("$name")' in text, "run_gate가 실패를 기록하지 않는다"
    assert "${#FAILED[@]}" in text, "실패 개수를 판정에 쓰지 않는다"
    tail = text.rsplit("${#FAILED[@]}", 1)[-1]
    assert re.search(r"^exit 1\s*$", tail, flags=re.M), (
        "실패가 있는데도 스크립트가 0으로 끝난다"
    )


def test_container_copy_failure_is_fatal() -> None:
    """소스 복사 실패를 삼키면 **낡은 트리** 위에서 게이트가 통과한다.

    9라운드 R13은 이 브랜치가 방금 고친 그 삼킴을 한 줄로 되돌린다.
    """

    text = _SCRIPT.read_text(encoding="utf-8")
    assert "exit 97" in text, "컨테이너 소스 복사 실패가 치명이 아니다"


def test_blocking_workflows_do_not_neuter_steps() -> None:
    """``continue-on-error``는 스텝을 남긴 채 **차단력만** 없앤다.

    ``if: false``만 보던 감사기는 이것을 몰랐다(9라운드 R2).
    """

    offenders = [
        path.name
        for path in _blocking_workflows()
        if re.search(
            r"^\s*(?:- )?continue-on-error:\s*true\s*$",
            path.read_text(encoding="utf-8"),
            flags=re.M,
        )
    ]
    assert offenders == [], (
        "차단 워크플로에 continue-on-error가 있다 — 스텝이 있어도 PR을 막지 못한다: "
        f"{offenders}"
    )


def test_local_gates_all_have_a_ci_counterpart() -> None:
    """**역방향** 감사: 로컬에 있는 게이트가 CI에도 있는가.

    미러링 감사는 CI -> 로컬 한 방향만 봤다. 그래서 CI에서 스텝을 통째로 지우면
    (vitest·admin eslint·mypy core 등) 감사기가 침묵했다(9라운드 R1·R3·R4).
    로컬 게이트가 CI에 없다는 것은 둘 중 하나다 — CI가 약해졌거나, 로컬이 CI에
    없는 것을 돌고 있거나. 어느 쪽이든 사람이 봐야 한다.
    """

    ci_fragment_sets = [
        fragments
        for commands in _workflow_commands().values()
        for command in commands
        if not _is_exempt(command)
        for fragments in [_identifying_fragments(command)]
        if fragments is not None
    ]
    orphans: list[str] = []
    for line in _gate_lines():
        if not line.lstrip().startswith('run_gate "'):
            continue
        name = re.search(r'run_gate\s+"([^"]*)"', line)
        reachable = [line, *_helper_bodies_for(line)]
        if not any(
            all(_contains_token(entry, fragment) for fragment in fragments)
            for fragments in ci_fragment_sets
            for entry in reachable
        ):
            orphans.append(name.group(1) if name else line.strip()[:80])
    assert orphans == [], (
        "로컬 게이트에 대응하는 CI 스텝이 없다 — CI에서 지워졌거나 로컬만 돈다:\n"
        + "\n".join(orphans)
    )


#: 게이트 줄에 있으면 **그 게이트는 실패할 수 없다**. 값과 이유를 함께 둔다.
_FAILURE_SUPPRESSORS: dict[str, str] = {
    "|| true": "실패해도 0으로 덮는다.",
    "|| :": "`:`는 no-op이라 `|| true`와 같다.",
    "|| exit 0": "실패를 성공 종료로 바꾼다.",
    "; true": "종료코드가 마지막 명령(`true`)의 것이 된다.",
    "set +e": "이후 실패가 스크립트 종료코드에 반영되지 않는다.",
    "--exit-zero": "린터가 발견을 하고도 0으로 끝난다.",
    "|| echo": "실패를 출력으로 바꿔 삼킨다.",
    # pytest는 경로를 그대로 두고 **플래그로** 스위트를 줄일 수 있다. 경로 조각
    # 감사로는 원리적으로 안 보인다(9라운드 R9·R10) — `--ignore`로 감사기 자신을
    # 빼도 침묵했다. ruff/mypy에는 없는 축이라 pytest만 열려 있었다.
    "--ignore": "pytest 스위트를 경로는 남긴 채 줄인다.",
    "--deselect": "특정 테스트를 빼고 돈다.",
    " -k ": "이름 필터로 스위트를 줄인다.",
    " --no-cov": "coverage 게이팅을 끈다.",
}


def test_gate_script_does_not_suppress_failures() -> None:
    """게이트가 **실패할 수 있는지**를 본다.

    미러링 감사는 "CI의 명령이 스크립트에 있는가"만 봤다. 그래서 어떤 게이트든
    `|| true`를 붙여 무력화해도 조각은 그대로라 침묵했다(적대 리뷰 8라운드
    X2a·X2c·X9·X10 — mypy/integration/openapi/next build 전부 생존).

    스크립트 자신은 이 실패 모드를 알고 있었다 — `py()` 주석이 "파이프를 걸지 마라,
    exit code가 마지막 명령의 것이 되어 게이트가 늘 통과한다"고 적어 두었다.
    아는 것과 검사하는 것은 다르다.
    """

    offenders: list[str] = []
    for line in _gate_lines():
        for marker, reason in _FAILURE_SUPPRESSORS.items():
            if marker in line:
                offenders.append(f"{marker} ({reason}): {line.strip()[:100]}")
    assert offenders == [], (
        "게이트가 실패를 삼킨다 — 통과해도 근거가 되지 못한다:\n" + "\n".join(offenders)
    )


def test_gate_script_keeps_eslint_warning_budget_at_zero() -> None:
    """eslint 게이트의 경고 예산이 0에서 벗어나지 않는다.

    로컬이 `--max-warnings=9999`를 덧붙이면 CI와 같은 npm script를 부르면서도
    판정만 느슨해진다. 조각 일치로는 보이지 않는다(변이 X2b).
    """

    budgets = re.findall(r"--max-warnings[= ](\d+)", "\n".join(_gate_lines()))
    assert all(value == "0" for value in budgets), (
        f"eslint 경고 예산이 0이 아니다: {budgets}"
    )


def test_geo_live_mode_is_probed_before_and_after() -> None:
    """live 모드 선언을 **반증할 장치**가 스크립트에 있어야 한다.

    geo 5건은 도달 불가면 조용히 skip된다. 그래서 "터널로 실제 실행"이라는 출력은
    그 자체로 근거가 되지 못한다 — 실제로 그 출력과 함께 5건이 skip된 실행이 있다.
    probe를 지우면(9라운드 R11) 그 상태로 되돌아가는데, 조각 감사는 경로
    (`tests/integration`)만 보므로 원리적으로 못 본다.

    사전 probe만으로도 부족하다. integration은 20~50분이고 probe는 시작 시 한 번만
    도니, 도중에 ssh가 끊기면 여전히 조용한 skip이다. 사후 단언까지 요구한다.
    """

    integration = [
        line for line in _run_gate_invocations() if "tests/integration" in line
    ]
    assert integration, "integration 게이트가 없다"
    # 게이트마다 따로 본다. 모은 문자열에서 찾으면 한 게이트의 probe를 지워도 다른
    # 게이트의 것이 대신 만족시킨다(변이 R11·R11b가 실제로 살아남았다).
    for line in integration:
        # 사전/사후를 **따로** 요구한다. "geo_live_probe.py가 줄에 있는가"만 보면 한쪽만
        # 지워도 통과한다 — 사후 단언이 남아 있어 문자열이 여전히 존재하기 때문이다.
        assert "geo_live_probe.py || exit 96" in line, (
            "geo live 사전 probe가 없다 — live 모드 선언을 반증할 장치가 사라졌다: "
            + line.strip()[:80]
        )
        # 사후 단언은 **그 게이트가 쓴** 로그를 읽어야 한다.
        log = re.search(r"> (/tmp/[\w.-]+\.log) 2>&1", line)
        assert log is not None, line.strip()[:80]
        assert f"--assert-ran {log.group(1)} " in line, (
            "geo live 사후 단언이 없다 — 실행 도중 터널이 끊겨도 green이 된다: "
            + line.strip()[:80]
        )


def test_integration_gate_runs_the_ci_postgis_lane() -> None:
    """CI ``integration`` matrix의 lane(ADR-118)을 로컬도 **같은 이미지로** 돈다.

    조각 감사는 ``tests/integration`` 경로만 보므로 게이트가 이미지를 넘기지 않아
    기본값에서 돌아도 침묵한다. 기본값이 지금은 같은 digest여도, CI가 matrix로 넘기는
    값을 로컬도 정본에서 읽어 넘겨야 둘이 갈릴 때 드러난다.
    """

    integration = [
        line for line in _run_gate_invocations() if "tests/integration" in line
    ]
    pinned = [
        line
        for line in integration
        if "import SHARED_GLIBC_POSTGIS_IMAGE" in line
        and "export KTM_TEST_POSTGIS_IMAGE;" in line
    ]
    assert len(pinned) == 1, integration
    assert len(integration) == 1, integration


def test_exempt_entries_state_a_reason() -> None:
    """면제에는 이유가 붙어야 한다 — 이유 없는 면제가 다음 사각이다."""

    assert all(reason.strip() for reason in _EXEMPT.values())
    assert all(len(reason) > 20 for reason in _EXEMPT.values())


@pytest.mark.parametrize("npm", ["npm", "npx --yes npm@12.2.3"])
@pytest.mark.parametrize("selector", ["-w", "--workspace", "--workspace="])
def test_dependency_gate_identifies_native_and_pinned_npm(npm: str, selector: str) -> None:
    workspace = "packages/kor-travel-map-admin/frontend"
    separator = "" if selector.endswith("=") else " "
    command = f"{npm} {selector}{separator}{workspace} run check:dependencies"
    assert _identifying_fragments(command) == ["run check:dependencies", "frontend"]


def test_dependency_gate_does_not_borrow_another_workspaces_command() -> None:
    fragments = _identifying_fragments(
        "npm -w packages/kor-travel-map-admin/frontend run check:dependencies"
    )
    assert fragments is not None
    other = "npm -w packages/kor-travel-map-user-client run check:dependencies"
    assert not all(_contains_token(other, fragment) for fragment in fragments)
