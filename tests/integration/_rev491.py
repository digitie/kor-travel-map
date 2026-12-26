"""491(후보를 한 번만 계산, 표마다 따로 읽는 트리거 함수)의 migration module.

바꾼 글자의 정본은 migration 하나뿐이다(복사하지 않는다).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/491_generation_once_lookup_plans.py"


def module() -> Any:
    spec = importlib.util.spec_from_file_location("_rev491_generation_once", _PATH)
    assert spec is not None
    assert spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded
