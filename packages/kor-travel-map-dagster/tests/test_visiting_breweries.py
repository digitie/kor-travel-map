"""찾아가는 양조장 수집이 끝날 때 좌표를 찾지 못한 곳을 기록에 남긴다."""

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from kortravelmap.dto import Address, Coordinate

from kortravelmap.dagster import assets


def _row(name: str, address: str) -> SimpleNamespace:
    return SimpleNamespace(
        raw={
            "상호명": name,
            "주소": address,
            "홈페이지": "",
            "주종": "탁주",
            "양조장상시방문가능여부": "Y",
            "양조장예약방문가능여부": "N",
            "양조장선정유효기간년도": "2026",
        }
    )


@pytest.mark.parametrize(
    ("known", "expected"),
    [
        ({"경기도 오산시 시장길 63"}, "좌표 있음 1곳, 없음 2곳 (고도리 와이너리, 배상면주가)"),
        (
            {
                "경기도 오산시 시장길 63",
                "경기도 포천시 화현면 화현리 512",
                "경상북도 영천시 고경면 고도리 494-3",
            },
            "좌표 있음 3곳, 없음 0곳",
        ),
    ],
)
async def test_collection_logs_breweries_without_a_coordinate(
    monkeypatch: pytest.MonkeyPatch, known: set[str], expected: str
) -> None:
    async def locate(address: Address) -> Coordinate | None:
        if (address.road or address.legal) not in known:
            return None
        return Coordinate(lon=Decimal("127.069"), lat=Decimal("37.154"))

    async def load(_context: Any, *, batches: Any, **_kwargs: Any) -> str:
        assert [len(batch) async for batch in batches] == [3]
        return "loaded"

    monkeypatch.setattr(assets, "_reverse_geocoder", lambda _context: None)
    monkeypatch.setattr(assets, "_address_geocoder", lambda _context: locate)
    monkeypatch.setattr(assets, "_load_snapshot_batches", load)
    monkeypatch.setattr(assets, "tourapi_extra_snapshot_guard", AsyncMock)
    context: Any = SimpleNamespace(
        log=Mock(),
        run_id="brewery",
        resources=SimpleNamespace(
            datagokr_visiting_breweries=[
                _row("오산양조", "경기도 오산시  시장길 63"),
                _row("배상면주가", "경기도 포천시 화현면 화현리 512"),
                _row("고도리 와이너리", "경북 영천시 고경면 고도리 494-3"),
            ]
        ),
    )

    assert await assets.run_feature_place_datagokr_visiting_breweries(context) == "loaded"
    context.log.info.assert_any_call(f"datagokr_visiting_breweries: {expected}")
