"""474(T-MDB-WAL)가 ``apply_provider_feature_field_patch``에 낸 바늘 넷.

426 사이드카 본문(+ 460·462 바늘)을 고정하는 시험들이 head 본문과 비교할 때 이 편집을 얹는다 — 바늘
문자열의 정본은 migration 하나뿐이다(복사하지 않는다).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/474_hot_provider_writes.py"


def _module():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("_rev474_hot_provider_writes", _PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def with_474_patch_edit(body: str) -> str:
    """473 head provider patch 본문 → 474 뒤 본문(본문 SHA와 바늘 유일성을 migration이 검사)."""
    module = _module()
    return str(module.edited_body(module.PATCH_SIGNATURE, body))
