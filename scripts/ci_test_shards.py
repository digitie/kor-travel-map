"""CI에서 pytest suite 하나를 여러 runner로 나눈다(``ci.yml``의 ``api``·``integration``).

이 스크립트는 **이 조각이 돌지 않을 파일**을 ``--ignore``로 적어 ``PYTEST_ADDOPTS``에 넣는다.
그래서 workflow의 pytest 명령은 나누기 전과 같고, ``scripts/verify-all-gates.sh``가 도는 전체
명령과도 같다. 조각의 합이 전체와 같은지는 판정 job이 common의 ``shard_tests.py verify``로 본다.

    python scripts/ci_test_shards.py --suite packages/kor-travel-map-api/tests \\
        --durations .github/test-durations/api.json --shard 1 --shards 2

나누는 규칙은 common ``tools/shard_tests.py``의 ``build_plan``이다. 파일을 쪼개지 않으므로 한 파일
안의 시험 순서와 module fixture는 그대로다. 시간 파일이 없거나 낡아도 시험이 빠지지는 않는다 —
조각의 길이만 고르지 않게 된다.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

#: workflow가 common checkout을 두는 곳. ``shard_tests.py``는 pytest plugin이기도 하다.
SHARD_TOOLS = Path(".kt-common/tools")


def ignored_files(all_files: Sequence[str], mine: Sequence[str]) -> list[str]:
    """이 조각이 돌지 않을 파일. 순서는 수집 순서다."""

    own = set(mine)
    if not own or not own <= set(all_files):
        raise ValueError("조각의 파일이 비었거나 전체 목록에 없다")
    return [name for name in dict.fromkeys(all_files) if name not in own]


def pytest_addopts(ignored: Sequence[str]) -> str:
    """``PYTEST_ADDOPTS`` 값. pytest가 ``shlex``로 나눈다."""

    return shlex.join(["-p", "shard_tests", *(f"--ignore={name}" for name in ignored)])


def collect(suite: str, target: Path) -> None:
    """suite 전체의 시험 이름을 적는다. 수집이 실패하면 멈춘다."""

    done = subprocess.run(
        [sys.executable, "-m", "pytest", suite, "--collect-only", "-q", "-p", "no:cacheprovider"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if done.returncode != 0:
        print(done.stdout[-4000:], done.stderr[-4000:], sep="\n", file=sys.stderr)
        raise SystemExit(f"{suite}: 수집 실패(exit {done.returncode})")
    target.write_text(done.stdout, encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--suite", required=True)
    parser.add_argument("--durations", type=Path, required=True)
    parser.add_argument("--shard", type=int, required=True)
    parser.add_argument("--shards", type=int, required=True)
    args = parser.parse_args(argv)
    if not 1 <= args.shard <= args.shards:
        parser.error(f"조각 번호 {args.shard}는 1~{args.shards}이어야 한다")

    tools = SHARD_TOOLS.resolve()
    sys.path.insert(0, str(tools))
    from shard_tests import build_plan, file_of, read_collected

    plan: Callable[[list[str], dict[str, float], int], list[list[str]]] = build_plan
    record = Path(os.environ["RUNNER_TEMP"]) / "shard-record"
    record.mkdir(parents=True, exist_ok=True)
    collect(args.suite, record / "collected.txt")
    ids = read_collected(record / "collected.txt")
    durations: dict[str, float] = {}
    if args.durations.is_file():
        durations = json.loads(args.durations.read_text(encoding="utf-8"))
    mine = plan(ids, durations, args.shards)[args.shard - 1]
    ignored = ignored_files([file_of(node) for node in ids], mine)
    print(
        f"{args.suite} 조각 {args.shard}/{args.shards}: 전체 시험 {len(ids)}개, "
        f"이 조각 파일 {len(mine)}개, 제외 파일 {len(ignored)}개"
    )
    for name in mine:
        print(f"  {name}")
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as handle:
        handle.write(f"PYTEST_ADDOPTS={pytest_addopts(ignored)}\n")
        handle.write(f"KT_SHARD_RECORD={record / 'record.json'}\n")
        handle.write(f"PYTHONPATH={tools}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
