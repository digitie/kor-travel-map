"""460(ADR-126 visitor_info 원천 소유)가 ``apply_provider_feature_field_patch``에 낸 바늘 하나.

426 사이드카 본문을 고정하는 시험들이 head 본문과 비교할 때 이 편집을 얹는다 — 바늘 문자열의
정본은 migration 하나뿐이다(복사하지 않는다).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parents[2] / "alembic/versions/460_visitor_info_provider_owned.py"
)


def _module():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("_rev460_visitor_info", _PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def with_460_patch_edit(body: str) -> str:
    """426 provider patch 본문 → 460 뒤 본문(바늘이 정확히 하나여야 한다)."""
    module = _module()
    assert body.count(module._PATCH_OLD) == 1
    return body.replace(module._PATCH_OLD, module._PATCH_NEW, 1)
