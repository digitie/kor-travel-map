"""provider 핀이 그 provider 저장소 기본 브랜치에 **머지된** 커밋인지 확인한다.

PR head SHA로 핀한 채 Map PR이 머지되면, provider PR이 rebase·squash되는 순간 그 SHA는
어느 브랜치에도 없는 커밋이 된다 — 재현 빌드가 깨지거나, 리뷰되지 않은 코드가 이미지에
들어간다. 그래서 머지 전에 각 핀이 provider 기본 브랜치(원격 ``HEAD`` — 대개 ``main``이지만
``python-mcst-api``는 ``master``다)의 조상인지(``git merge-base --is-ancestor``) 본다.

provider 저장소는 전부 공개다. 커밋 그래프만 받는다(``--filter=tree:0``, 트리·blob 없음)
— 저장소당 수 초다. 핀 SHA가 기본 브랜치 이력에 없으면 그 객체 자체가 받아지지 않으므로
"없음"이 곧 "조상 아님"이다.

사용::

    python scripts/check_provider_pins_merged.py         # 전부 확인, 어긋나면 exit 1

exit code: 0 전부 조상, 1 하나 이상 아님, 2 확인 불가(네트워크 등 — 어긋남과 구분).
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

#: ``scripts/generate_provider_surface_manifest.py``의 핀 정규식과 같은 모양
#: (``tests/lint/test_provider_protocol_conformance.py``가 둘이 같은지 고정한다).
PIN_RE = re.compile(
    r'"(?P<dist>[a-z][a-z0-9-]*)(?:\[[A-Za-z0-9_, -]+\])?\s*@\s*git\+https://github\.com/digitie/'
    r"(?P<repo>[a-z0-9-]+)\.git@(?P<sha>[0-9a-f]{40})\""
)

#: 원격 기본 브랜치(``HEAD``)를 받아 두는 ref.
_DEFAULT_REF = "refs/remotes/origin/default"


@dataclass(frozen=True)
class Pin:
    dist: str
    repo: str
    sha: str


def read_pins(pyproject_text: str) -> list[Pin]:
    """주석이 아닌 줄의 provider git 핀."""

    pins: list[Pin] = []
    for line in pyproject_text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = PIN_RE.search(line)
        if match is not None:
            pins.append(Pin(match.group("dist"), match.group("repo"), match.group("sha")))
    return pins


class CheckUnavailable(RuntimeError):
    """확인할 수 없었다 — 어긋남이 아니다."""


def _git(args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )


def is_merged(pin: Pin, workdir: Path) -> bool:
    """``pin.sha``가 ``github.com/digitie/<repo>`` 기본 브랜치의 조상인가."""

    repo_dir = workdir / pin.repo
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(["init", "-q", "--bare"], repo_dir)
    url = f"https://github.com/digitie/{pin.repo}.git"
    fetched = _git(["fetch", "-q", "--filter=tree:0", url, f"+HEAD:{_DEFAULT_REF}"], repo_dir)
    if fetched.returncode != 0:
        raise CheckUnavailable(f"{pin.repo}: fetch 실패 — {fetched.stderr.strip()}")
    if _git(["cat-file", "-e", f"{pin.sha}^{{commit}}"], repo_dir).returncode != 0:
        return False
    ancestor = _git(["merge-base", "--is-ancestor", pin.sha, _DEFAULT_REF], repo_dir)
    return ancestor.returncode == 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    pins = read_pins((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    if not pins:
        print("pyproject.toml에서 provider 핀을 하나도 읽지 못했다", file=sys.stderr)
        return 2
    unmerged: list[Pin] = []
    with tempfile.TemporaryDirectory(prefix="provider-pins-") as tmp:
        for pin in pins:
            try:
                merged = is_merged(pin, Path(tmp))
            except CheckUnavailable as exc:
                print(f"확인 불가: {exc}", file=sys.stderr)
                return 2
            status = "ok" if merged else "NOT MERGED"
            print(f"{status:>10}  {pin.dist} @{pin.sha[:12]} ({pin.repo})")
            if not merged:
                unmerged.append(pin)
    if unmerged:
        print(
            "\nprovider 기본 브랜치에 머지되지 않은 핀이 있다 — provider PR을 머지한 뒤 머지 "
            "SHA로 다시 핀할 것: " + ", ".join(f"{pin.dist}@{pin.sha[:7]}" for pin in unmerged),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
