"""앱 코드는 ``SET CONSTRAINTS ALL``을 쓰지 않는다(common ops console 설계 §5.7 "금지와 권한 강제").

운영 이벤트 원장(alembic 475)의 반영은 두 번 미루는 deferred constraint trigger라 transaction의
**마지막 잠금**이다. ``SET CONSTRAINTS ALL IMMEDIATE``는 그 원장 잠금을 transaction 중간에 잡게 해
``topic 행 → 원장``과 ``원장 → topic 행`` 순서가 엇갈리는 교착(40P01)을 연다. 특정 제약만 즉시
검사할 때도 원장 trigger(``ops_event_txmark_apply``) 이름은 넣지 않는다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SCANNED = (
    _ROOT / "src",
    _ROOT / "packages" / "kor-travel-map-api" / "src",
    _ROOT / "packages" / "kor-travel-map-dagster" / "src",
    _ROOT / "alembic" / "versions",
    _ROOT / "scripts",
)
_SUFFIXES = frozenset({".py", ".sql", ".sh", ".ts", ".mjs"})
_FORBIDDEN = re.compile(r"set\s+constraints\s+all\b", re.IGNORECASE)
_LEDGER_TRIGGER = re.compile(r"set\s+constraints\s+[^;\"']*ops_event_txmark_apply", re.IGNORECASE)


def _files() -> list[Path]:
    out: list[Path] = []
    for base in _SCANNED:
        if base.is_dir():
            out.extend(
                path
                for path in base.rglob("*")
                if path.suffix in _SUFFIXES and "node_modules" not in path.parts
            )
    return sorted(out)


def test_application_code_never_sets_all_constraints() -> None:
    offenders = []
    for path in _files():
        content = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(content.splitlines(), 1):
            if _FORBIDDEN.search(line) or _LEDGER_TRIGGER.search(line):
                offenders.append(f"{path.relative_to(_ROOT)}:{number}: {line.strip()[:120]}")
    assert not offenders, (
        "원장 잠금을 transaction 중간에 잡는 SET CONSTRAINTS가 있다(설계 §5.7):\n  "
        + "\n  ".join(offenders)
    )


def test_scanner_sees_application_sources() -> None:
    """탐지기가 대상을 안 보는데 초록인 부류를 막는다."""
    names = {path.name for path in _files()}
    assert "poi_cache_target_repo.py" in names
    assert "475_ops_event_ledger.py" in names
