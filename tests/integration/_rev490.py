"""490(transport_ref 원천 소유)이 ``apply_provider_feature_field_patch``에 낸 편집.

바늘 문자열의 정본은 migration 하나뿐이다(복사하지 않는다).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/490_place_reference_ownership.py"


def module():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("_rev490_place_reference_ownership", _PATH)
    assert spec is not None
    assert spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def with_490_patch_edit(body: str) -> str:
    """489 head provider patch 본문 → 490 뒤 본문(본문 SHA와 바늘 유일성을 migration이 검사)."""
    loaded = module()
    return str(loaded.edited_body(loaded.PATCH_SIGNATURE, body))
