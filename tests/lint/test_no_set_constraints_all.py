"""앱 코드는 ``SET CONSTRAINTS ALL``을 쓰지 않는다(common ops console 설계 §5.7 "금지와 권한 강제").

운영 이벤트 원장(alembic 475)의 반영은 두 번 미루는 deferred constraint trigger라 transaction의
**마지막 잠금**이다. 전체 제약 즉시화는 그 원장 잠금을 transaction 중간에 잡게 해 ``topic 행 →
원장``과 ``원장 → topic 행`` 순서가 엇갈리는 교착(40P01)을 연다. 특정 제약만 즉시 검사할 때도 원장
trigger(``ops_event_txmark_apply``) 이름은 넣지 않는다.

줄 단위가 아니라 **파일 전체**를 본다 — 문자열 이어 붙이기(``"SET CONSTRAINTS " "ALL"``)와
줄바꿈으로 나뉜 문장도 잡는다. 알려진 예외는 이유와 함께 ``_ALLOWED``에만 둔다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SCANNED = (
    _ROOT / "src",
    *sorted((_ROOT / "packages").glob("*/src")),
    *sorted((_ROOT / "packages").glob("*/scripts")),
    _ROOT / "alembic",
    _ROOT / "scripts",
    _ROOT / "contracts",
    _ROOT / "docker",
)
_SUFFIXES = frozenset({".py", ".sql", ".sh", ".ts", ".tsx", ".mjs"})

#: 원장 이전에 끝난 실행 경로라 원장 잠금과 만날 수 없는 파일만 둔다. 새 항목은 이유가 필요하다.
_ALLOWED: dict[str, str] = {
    # squash(`0200`) 전 archive 체인 — 실행되지 않는다(`alembic/legacy_versions/README.md`).
    "alembic/legacy_versions/0066_curation_component_identity.py": "retired archive migration",
    "alembic/legacy_versions/0074_curation_item_rekey_cascade.py": "retired archive migration",
    # T-VN-31 violation fixture: 빈 대상 스키마에 deferred 제약 위반을 즉시 드러내는
    # 계약 시험 입력이다.
    # 원장 표가 없는 DB에서만 돈다.
    "contracts/vnext/violation-fixtures-v1.sql": "contract fixture on a ledger-free schema",
}

#: 문자열 경계(따옴표·이어 붙이기·`+`)와 공백을 지운 뒤 찾는다.
_JOINERS = re.compile(r"""["'`]\s*\+?\s*["'`]|\s+""")
_FORBIDDEN = re.compile(r"setconstraintsall", re.IGNORECASE)
_LEDGER_TRIGGER = re.compile(r"setconstraints[^;]*?ops_event_txmark_apply", re.IGNORECASE)


def _files() -> list[Path]:
    out: list[Path] = []
    for base in _SCANNED:
        if base.is_dir():
            out.extend(
                path
                for path in base.rglob("*")
                if path.suffix in _SUFFIXES and "node_modules" not in path.parts
            )
    return sorted(set(out))


def _normalized(content: str) -> str:
    return _JOINERS.sub("", content)


def test_application_code_never_sets_all_constraints() -> None:
    offenders = []
    for path in _files():
        relative = path.relative_to(_ROOT).as_posix()
        flat = _normalized(path.read_text(encoding="utf-8", errors="replace"))
        hit = _FORBIDDEN.search(flat) or _LEDGER_TRIGGER.search(flat)
        if hit and relative not in _ALLOWED:
            offenders.append(f"{relative}: …{flat[max(0, hit.start() - 30) : hit.end() + 30]}…")
    assert not offenders, (
        "원장 잠금을 transaction 중간에 잡는 SET CONSTRAINTS가 있다(설계 §5.7):\n  "
        + "\n  ".join(offenders)
    )


def test_allowlist_entries_still_need_their_exception() -> None:
    """예외 파일이 더는 금지 문장을 담지 않으면 목록에서 지운다(빈 예외는 다음 위반을 가린다)."""
    stale = [
        name
        for name in _ALLOWED
        if not (_ROOT / name).is_file()
        or not _FORBIDDEN.search(_normalized((_ROOT / name).read_text(encoding="utf-8")))
    ]
    assert not stale, stale


def test_scanner_sees_split_statements_and_application_sources() -> None:
    """탐지기가 대상을 안 보는데 초록인 부류를 막는다."""
    names = {path.name for path in _files()}
    assert "poi_cache_target_repo.py" in names
    assert "475_ops_event_ledger.py" in names
    split = 'op.execute("SET CONSTRAINTS "\n    "ALL IMMEDIATE")'
    assert _FORBIDDEN.search(_normalized(split))
    assert _LEDGER_TRIGGER.search(
        _normalized("SET CONSTRAINTS\n ops.ops_event_txmark_apply IMMEDIATE")
    )
