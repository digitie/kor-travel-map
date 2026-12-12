"""C7 Playwright executor 이미지의 `npm ci` layer가 commit마다 다시 돌지 않는다는 계약.

BuildKit은 ARG 선언 뒤의 모든 RUN에 그 값을 환경변수로 넣는다. commit build arg를 `npm ci`
앞에 두면 commit마다 의존성 layer 캐시가 깨져 n150 SATA SSD의 PSI io를 몇 분씩 끌어올린다
(2026-12-12). 의존성 layer는 설치 입력의 내용만으로 캐시되어야 한다.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "docker" / "c7-playwright.Dockerfile").read_text(encoding="utf-8")
INSTALL = "npx --yes npm@12.0.1 ci --workspaces"


def _instructions() -> list[str]:
    joined = re.sub(r"\\\n", " ", DOCKERFILE)
    return [
        line.strip()
        for line in joined.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_commit_arg_is_declared_after_dependency_install() -> None:
    lines = _instructions()
    install = next(i for i, line in enumerate(lines) if INSTALL in line)
    arg = next(i for i, line in enumerate(lines) if line == "ARG C7_REPOSITORY_COMMIT")
    assert install < arg
    # 설치 layer 앞에는 commit 값에 기대는 지시가 없어야 한다.
    for line in lines[: install + 1]:
        assert "C7_REPOSITORY_COMMIT" not in line


def test_only_install_inputs_are_copied_before_dependency_install() -> None:
    lines = _instructions()
    install = next(i for i, line in enumerate(lines) if INSTALL in line)
    copies = [
        line for line in lines[:install] if line.startswith("COPY ") and "--from=" not in line
    ]
    for line in copies:
        source = line.split()[1]
        assert (
            source.endswith(("package.json", ".npmrc"))
            or source == "packages/kor-travel-map-admin/frontend/vendor"
            or source.startswith("scripts/verify-")
        ), line


def test_commit_is_still_validated_and_labelled() -> None:
    lines = _instructions()
    arg = lines.index("ARG C7_REPOSITORY_COMMIT")
    assert any("C7_REPOSITORY_COMMIT" in line and line.startswith("RUN ") for line in lines[arg:])
    label = 'io.kortravelmap.c7.repository-commit="$C7_REPOSITORY_COMMIT"'
    assert any(label in line for line in lines[arg:])
