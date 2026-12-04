"""커밋된 journal·CHANGELOG 조각이 접기 형식을 지킨다(`docs/tasks-rule.md` §9).

형식이 틀린 조각은 접기 PR에서야 드러나면 이미 머지된 남의 PR을 고쳐야 한다 — 조각을 더한 PR의
CI에서 막는다.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[2]


def test_committed_fragments_are_well_formed() -> None:
    path = _REPO / "scripts" / "assemble_fragments.py"
    spec = importlib.util.spec_from_file_location("assemble_fragments", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass가 자기 모듈을 sys.modules에서 찾는다.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    problems = [
        problem
        for target in module.TARGETS.values()
        for fragment in module.fragment_paths(_REPO, target)
        for problem in module.validate_fragment(fragment)
    ]
    assert not problems, "조각 형식 결함:\n" + "\n".join(problems)
