"""TourAPI 형제 서비스 목록의 완전성 판정(ADR-126) — 실호출 없음."""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import provider_fetchers

_SETTINGS = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))


async def _members(
    monkeypatch: pytest.MonkeyPatch, pages: list[tuple[int | None, list[str]]]
) -> frozenset[str] | None:
    """한 쪽 두 행. ``None``은 원문에 ``totalCount``가 없는 응답이다(provider는 행 수로 채운다)."""

    class _Hub:
        def __init__(self, **_: Any) -> None: ...

        async def call(self, *_: Any, page_no: int, **__: Any) -> Any:
            total, ids = pages[page_no - 1]
            return SimpleNamespace(
                items=tuple({"contentid": value} for value in ids),
                total_count=len(ids) if total is None else total,
                raw={} if total is None else {"totalCount": str(total)},
            )

        async def aclose(self) -> None: ...

    module = ModuleType("visitkorea")
    module.__dict__["TourApiHubClient"] = _Hub
    monkeypatch.setitem(sys.modules, "visitkorea", module)
    monkeypatch.setattr(provider_fetchers, "_VISITKOREA_MEMBER_PAGE_SIZE", 2)
    return await provider_fetchers.fetch_visitkorea_service_members(_SETTINGS, "with")


async def test_complete_list_returns_members(monkeypatch: pytest.MonkeyPatch) -> None:
    assert await _members(monkeypatch, [(3, ["1", "2"]), (3, ["3"])]) == {"1", "2", "3"}


@pytest.mark.parametrize(
    "pages",
    [
        pytest.param([(0, ["1"])], id="zero_declared_with_rows"),
        pytest.param([(0, [])], id="empty"),
        pytest.param([(None, ["1"])], id="no_declaration"),
        pytest.param([(3, ["1", "2"]), (3, [])], id="short"),
        # 순회 중 "1"이 지워져 "3"이 앞쪽으로 밀렸다. 받은 두 건은 새 선언 건수와 맞지만 "3"이 없다.
        pytest.param([(4, ["1", "2"]), (3, ["4"])], id="deleted_during_traversal"),
        pytest.param([(3, ["1", "2"]), (2, [])], id="count_matches_after_delete"),
    ],
)
async def test_incomplete_list_is_a_failure(
    monkeypatch: pytest.MonkeyPatch, pages: list[tuple[int | None, list[str]]]
) -> None:
    assert await _members(monkeypatch, pages) is None
