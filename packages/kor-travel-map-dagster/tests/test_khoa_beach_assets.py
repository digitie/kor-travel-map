"""해양수산부 해수욕장 snapshot 부재 은퇴와 가드(T-MOF-BEACH-129 후속 2026-12-04).

prod에서 원천에서 빠진 해수욕장 2곳이 옛 이름으로 남아 있었다 — 적재에 부재 은퇴가 없었다. 이제
전량을 한 snapshot으로 ``retire_absent_from_snapshot`` 적재하고, 그 전에 (1) 0행·변환 0건,
(2) 하한(``KHOA_BEACH_SNAPSHOT_FLOOR``) 밑, (3) 직전 활성 대비 부재 비율 상한·시도 통째 부재에서
``_load``에 닿기 전에 멈춘다. (4) 비율 상한은 env로 그 run만 올린다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from dagster import Failure

from kortravelmap.dagster import assets

_FETCHED = datetime(2026, 12, 4, 3, 0, tzinfo=UTC)
_RATIO_ENV = "KOR_TRAVEL_MAP_KHOA_BEACH_RETIRE_MAX_ABSENT_RATIO"
_SIDOS = ("충남", "강원", "전남", "경북", "제주")


@dataclass(frozen=True)
class _Beach:
    """``khoa.OceanBeachInfo`` 모양."""

    name: str
    sido_name: str
    gugun_name: str | None = "태안군"
    latitude: float | None = 36.7
    longitude: float | None = 126.1
    beach_kind: str | None = "모래"
    image_url: str | None = None
    beach_width_m: float | None = 50.0
    beach_length_m: float | None = 1000.0
    link_url: str | None = None
    link_name: str | None = None
    emergency_contact: str | None = None
    raw: Any = field(default_factory=dict)


@dataclass(frozen=True)
class _Current:
    source_entity_id: str
    raw_data: dict[str, Any]
    withdrawn_at: datetime | None = None


class _Client:
    """직전 활성 원본만 돌려주는 client 대역(은퇴 가드가 읽는다)."""

    def __init__(self, current: list[_Current] | None = None) -> None:
        self.current = current or []
        self.reads: list[tuple[str, str]] = []

    async def read_current_source_records(
        self, *, provider: str, dataset_key: str
    ) -> tuple[list[_Current], int]:
        self.reads.append((provider, dataset_key))
        return self.current, len(self.current)


def _beaches(count: int) -> list[_Beach]:
    return [
        _Beach(
            name=f"해변{index}",
            sido_name=_SIDOS[index % len(_SIDOS)],
            latitude=34.0 + index / 1000,
            longitude=126.0 + index / 1000,
        )
        for index in range(count)
    ]


def _current(rows: list[_Beach]) -> list[_Current]:
    return [
        _Current(f"{row.name}::{row.sido_name}::{row.gugun_name}", {"sido_name": row.sido_name})
        for row in rows
    ]


def _context(
    records: list[Any], *, client: _Client | None = None, metadata: dict[str, Any] | None = None
) -> Any:
    sink = metadata if metadata is not None else {}
    return cast(
        Any,
        SimpleNamespace(
            resources=SimpleNamespace(
                khoa_beaches=records,
                fetched_at=_FETCHED,
                kor_travel_map_client=client or _Client(),
            ),
            log=SimpleNamespace(info=lambda *_: None, warning=lambda *_: None),
            add_output_metadata=sink.update,
        ),
    )


def _no_load(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_load(context: object, **kwargs: Any) -> str:
        raise AssertionError("은퇴 적재에 닿으면 안 된다")

    monkeypatch.setattr(assets, "_load", _fake_load)


async def test_live_run_retires_beaches_absent_from_the_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """prod 모양 — 직전 활성 275곳 중 2곳이 원천에서 빠졌다. 은퇴 플래그로 적재한다."""
    monkeypatch.delenv(_RATIO_ENV, raising=False)
    rows = _beaches(275)
    client = _Client(_current(rows))
    seen: dict[str, Any] = {}
    metadata: dict[str, Any] = {}

    async def _fake_load(context: object, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    result = await assets.run_feature_place_khoa_beaches(
        _context(rows[2:], client=client, metadata=metadata)
    )
    assert result == "loaded"
    assert seen["dataset_key"] == "khoa_beaches"
    assert seen["provider"] == "python-khoa-api"
    assert seen["source_entity_type"] == "beach"
    assert seen["retire_absent_from_snapshot"] is True
    assert seen["authoritative_snapshot_complete"] is True
    assert seen["record_sync_state"] is True
    assert len(seen["bundles"]) == 273
    assert metadata["retire_guard_previous_active"] == 275
    assert metadata["retire_guard_absent"] == 2
    assert client.reads == [("python-khoa-api", "khoa_beaches")]


async def test_empty_snapshot_never_reaches_the_load(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_load(monkeypatch)
    with pytest.raises(Failure) as raised:
        await assets.run_feature_place_khoa_beaches(_context([]))
    assert raised.value.allow_retries is False


async def test_thin_snapshot_under_the_floor_never_reaches_the_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """첫 적재(직전 활성 0)라도 하한 밑이면 멈춘다 — 비율 가드는 비교할 것이 없다."""
    monkeypatch.setenv(_RATIO_ENV, "1.0")
    _no_load(monkeypatch)
    rows = _beaches(assets.KHOA_BEACH_SNAPSHOT_FLOOR - 1)
    with pytest.raises(Failure, match="하한") as raised:
        await assets.run_feature_place_khoa_beaches(_context(rows))
    assert raised.value.allow_retries is False


@pytest.mark.parametrize(
    ("dropped", "ratio_env", "allowed"),
    [(20, None, True), (30, None, False), (30, "0.2", True), (60, "1.0", True)],
)
async def test_absent_ratio_cap_and_one_run_override(
    monkeypatch: pytest.MonkeyPatch, dropped: int, ratio_env: str | None, allowed: bool
) -> None:
    """직전 활성 대비 부재 비율 상한(기본 10%) — 넘으면 멈추고, env로 그 run만 올린다(1.0 = 끔)."""
    if ratio_env is None:
        monkeypatch.delenv(_RATIO_ENV, raising=False)
    else:
        monkeypatch.setenv(_RATIO_ENV, ratio_env)
    rows = _beaches(275)
    client = _Client(_current(rows))
    seen: dict[str, Any] = {}

    async def _fake_load(context: object, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    # 앞에서 빼면 시도가 고르게 빠진다(시도 묶음 가드와 섞이지 않게).
    context = _context(rows[dropped:], client=client)
    if allowed:
        assert await assets.run_feature_place_khoa_beaches(context) == "loaded"
        assert seen["retire_absent_from_snapshot"] is True
    else:
        with pytest.raises(Failure, match=_RATIO_ENV) as raised:
            await assets.run_feature_place_khoa_beaches(context)
        assert raised.value.allow_retries is False
        assert not seen


async def test_a_whole_sido_missing_stops_even_under_the_ratio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """시도별 페이지 하나가 통째로 빈 snapshot — 부재 비율은 상한 안이어도 은퇴 없이 멈춘다."""
    monkeypatch.delenv(_RATIO_ENV, raising=False)
    rows = [*_beaches(270), *(_Beach(name=f"제주외{i}", sido_name="울릉") for i in range(6))]
    client = _Client(_current(rows))
    _no_load(monkeypatch)
    with pytest.raises(Failure, match="울릉") as raised:
        await assets.run_feature_place_khoa_beaches(_context(rows[:270], client=client))
    assert raised.value.allow_retries is False


async def test_already_withdrawn_entities_are_not_counted_as_absent_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """병합 Feature에 연결만 남은 철회 entity는 직전 활성이 아니다.

    세면 매 run 같은 부재가 비율에 쌓여 상한에 닿는다(리뷰 M)."""
    monkeypatch.delenv(_RATIO_ENV, raising=False)
    rows = _beaches(275)
    withdrawn = [
        _Current(c.source_entity_id, c.raw_data, withdrawn_at=_FETCHED)
        for c in _current(rows[:40])
    ]
    client = _Client([*withdrawn, *_current(rows[40:])])
    metadata: dict[str, Any] = {}

    async def _fake_load(context: object, **kwargs: Any) -> str:
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    # 철회된 40곳은 원천에 없다(14.5%) — 세면 10% 상한을 넘지만 세지 않으므로 통과한다.
    result = await assets.run_feature_place_khoa_beaches(
        _context(rows[40:], client=client, metadata=metadata)
    )
    assert result == "loaded"
    assert metadata["retire_guard_previous_active"] == 235
    assert metadata["retire_guard_absent"] == 0


async def test_a_sido_with_a_single_beach_vanishing_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """해수욕장이 한두 곳뿐인 시도(울산 등)도 통째로 빠지면 멈춘다(min_group_active=1)."""
    monkeypatch.delenv(_RATIO_ENV, raising=False)
    rows = [*_beaches(270), _Beach(name="진하", sido_name="울산", gugun_name="울주군")]
    client = _Client(_current(rows))
    _no_load(monkeypatch)
    with pytest.raises(Failure, match="울산"):
        await assets.run_feature_place_khoa_beaches(_context(rows[:270], client=client))


async def test_raised_ratio_env_warns_every_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(_RATIO_ENV, "0.5")
    rows = _beaches(275)
    warnings: list[str] = []

    async def _fake_load(context: object, **kwargs: Any) -> str:
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    context = _context(rows, client=_Client(_current(rows)))
    context.log.warning = warnings.append
    assert await assets.run_feature_place_khoa_beaches(context) == "loaded"
    assert any(_RATIO_ENV in message for message in warnings)
