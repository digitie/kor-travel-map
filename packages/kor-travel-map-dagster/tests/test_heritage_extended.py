"""국가유산 추가 종목 수집 — 종목마다 따로 받고, 실패 상한을 종목의 대상 수에 맞춘다."""

from __future__ import annotations

import sys
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from kortravelmap.providers.krheritage import EXTENDED_HERITAGE_KINDS
from kortravelmap.settings import KorTravelMapSettings

from kortravelmap.dagster import heritage_extended
from kortravelmap.dagster.provider_fetchers import (
    KrHeritageDetailOutage,
    KrHeritageKindRecords,
    KrHeritagePageMissing,
    fetch_krheritage_designations,
    fetch_krheritage_extended_kinds,
)

NOW = datetime(2027, 1, 11, tzinfo=UTC)


class _DriftError(Exception):
    pass


_DriftError.__module__ = "krheritage.exceptions"


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    total: int,
    broken: Collection[int] = (),
    cancelled: Collection[int] = (),
    blank: int | None = None,
) -> list[str]:
    asked: list[str] = []

    def row(kind: str, index: int) -> SimpleNamespace:
        number = f"{index:04d}"
        key = SimpleNamespace(
            ccba_kdcd=kind, ccba_asno=number, ccba_ctcd="11", natural_key=f"{kind}-{number}-11"
        )
        return SimpleNamespace(
            key=key,
            name_ko=f"가상 {index}",
            longitude=127.0,
            latitude=37.0,
            ccbaCncl="Y" if index in cancelled else "N",
            model_extra={},
        )

    class Search:
        async def list(self, *, page_size: int, page: int, ccba_kdcd: str) -> Any:
            asked.append(ccba_kdcd)
            if page == blank:
                return SimpleNamespace(items=[], total=0)
            start = (page - 1) * page_size
            items = [row(ccba_kdcd, i) for i in range(start, min(start + page_size, total))]
            return SimpleNamespace(items=items, total=total)

        async def details(self, kind: str, number: str, _city: str) -> Any:
            if int(number) in broken:
                raise _DriftError(number)
            return row(kind, int(number))

    class Client:
        def __init__(self, **_: Any) -> None:
            self.search = Search()

        async def aclose(self) -> None:
            return None

    module = ModuleType("krheritage")
    module.__dict__["HeritageClient"] = Client
    monkeypatch.setitem(sys.modules, "krheritage", module)
    return asked


def _sources() -> dict[str, Any]:
    settings = KorTravelMapSettings(allow_unverified_heritage_images=False)
    return {source.kind_code: source for source in fetch_krheritage_extended_kinds(settings)}


async def test_a_kind_is_asked_only_when_its_turn_comes(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _install(monkeypatch, total=100, broken={3, 4})
    sources = _sources()
    assert list(sources) == list(EXTENDED_HERITAGE_KINDS)
    assert asked == []
    found: KrHeritageKindRecords = await sources["24"].fetch()
    assert set(asked) == {"24"}
    assert (len(found.records), len(found.failed)) == (98, 2)


async def test_failure_limit_follows_the_size_of_the_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, total=100, broken={3, 4, 5})
    with pytest.raises(KrHeritageDetailOutage) as caught:
        await _sources()["24"].fetch()
    assert len(caught.value.failed) == 3


async def test_cancelled_designations_are_reported_without_asking_for_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, total=100, cancelled={3, 4})
    found = await _sources()["24"].fetch()
    assert found.cancelled == {"24-0003-11", "24-0004-11"}
    assert len(found.records) == 98


@pytest.mark.parametrize("blank", [1, 2, 3])
async def test_blank_page_fails_the_kind_instead_of_ending_it(
    monkeypatch: pytest.MonkeyPatch, blank: int
) -> None:
    """빈 쪽을 끝으로 보면 덜 받은 종목이 받은 종목으로 적힌다."""
    _install(monkeypatch, total=250, blank=blank)
    with pytest.raises(KrHeritagePageMissing, match=f"{blank}쪽"):
        await _sources()["24"].fetch()
    with pytest.raises(KrHeritagePageMissing, match=f"{blank}쪽"):
        [row async for row in fetch_krheritage_designations(KorTravelMapSettings())]


def _stored(kind: str, *, days: int) -> Any:
    return SimpleNamespace(
        source_entity_id=f"{kind}-1-11", observed_at=NOW - timedelta(days=days)
    )


def test_resume_skips_kinds_loaded_in_this_round() -> None:
    pending, skipped = heritage_extended._pending_kinds(
        [_stored("18", days=1), _stored("79", days=30)], NOW
    )
    assert skipped == ("18",)
    assert pending == tuple(kind for kind in EXTENDED_HERITAGE_KINDS if kind != "18")
    # 모두 실은 뒤 다시 돌리면 처음부터 받는다.
    everything = [_stored(kind, days=1) for kind in EXTENDED_HERITAGE_KINDS]
    assert heritage_extended._pending_kinds(everything, NOW) == (tuple(EXTENDED_HERITAGE_KINDS), ())
