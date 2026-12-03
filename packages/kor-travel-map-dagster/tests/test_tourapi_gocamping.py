"""TourAPI 고캠핑 fetcher·asset 경로(ADR-130 결정 1~3·10).

fetcher 시험은 ``visitkorea`` 모듈 대역을 심는다. 대역 이름·인자는 실물과 같다
(``visitkorea/hub.py``: ``TourApiHubClient(service_key=…)``,
``call(service, operation, params=None, *, page_no, num_of_rows)`` → ``Page``(``items``·
``total_count``·``raw``), ``aclose()``). 실호출은 없다.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import DagsterInstance, Failure, build_asset_context
from kortravelmap.core.snapshot_shrink import DEFAULT_SNAPSHOT_SHRINK_GUARD, SnapshotShrinkRefused
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import assets
from kortravelmap.dagster.provider_fetchers import (
    TourApiGoCampingSnapshotIncomplete,
    fetch_tourapi_gocamping_sites,
)

_SETTINGS = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))


def _site(content_id: str, **fields: str) -> dict[str, str]:
    return {
        "contentId": content_id,
        "facltNm": f"캠핑장 {content_id}",
        "manageSttus": "운영",
        "induty": "자동차야영장",
        "addr1": "강원 홍천군 서면 팔봉산로 1",
        "mapX": "127.70",
        "mapY": "37.70",
        "modifiedtime": "2026-11-01 10:00:00",
        **fields,
    }


class _FakeHub:
    instances: list[_FakeHub] = []
    pages: list[tuple[list[dict[str, str]], str | None]] = []

    def __init__(self, service_key: str | None = None, **_: Any) -> None:
        self.service_key = service_key
        self.calls: list[tuple[str, str, int | None, int | None]] = []
        self.closed = False
        type(self).instances.append(self)

    async def call(
        self,
        service: str,
        operation: str,
        params: dict[str, Any] | None = None,
        *,
        page_no: int | None = 1,
        num_of_rows: int | None = 10,
    ) -> Any:
        self.calls.append((service, operation, page_no, num_of_rows))
        rows, total = type(self).pages[(page_no or 1) - 1]
        # 실물 ``raw``는 응답 body다 — 쪽마다 ``pageNo``·행이 달라 정체 검사를 지난다.
        raw: dict[str, Any] = {"pageNo": page_no, "items": rows}
        if total is not None:
            raw["totalCount"] = total
        return SimpleNamespace(items=tuple(rows), total_count=int(total or len(rows)), raw=raw)

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> type[_FakeHub]:
    _FakeHub.instances = []
    _FakeHub.pages = []
    module = ModuleType("visitkorea")
    module.__dict__["TourApiHubClient"] = _FakeHub
    monkeypatch.setitem(sys.modules, "visitkorea", module)
    monkeypatch.setattr(
        "kortravelmap.dagster.provider_fetchers.TOURAPI_GOCAMPING_PAGE_SIZE", 2
    )
    return _FakeHub


async def _drain(**kwargs: Any) -> list[Any]:
    return [row async for row in fetch_tourapi_gocamping_sites(_SETTINGS, **kwargs)]


async def test_walks_every_page_calling_the_hook_before_each_call(hub: type[_FakeHub]) -> None:
    hub.pages = [([_site("1"), _site("2")], "3"), ([_site("3")], "3")]
    hooked: list[int] = []
    rows = await _drain(before_call=lambda: hooked.append(len(hub.instances[0].calls)))
    assert [row["contentId"] for row in rows] == ["1", "2", "3"]
    assert hub.instances[0].calls == [
        ("gocamping", "basedList", 1, 2),
        ("gocamping", "basedList", 2, 2),
    ]
    assert hooked == [0, 1]  # 호출 **전에** 불린다(그 시점 호출 수 0, 1)
    assert hub.instances[0].closed


async def test_a_refusing_hook_stops_before_the_call(hub: type[_FakeHub]) -> None:
    hub.pages = [([_site("1"), _site("2")], "3"), ([_site("3")], "3")]
    allowed = iter([True])

    def _guard() -> None:
        if not next(allowed, False):
            raise assets.TourApiDailyBudgetExhausted("spent")

    with pytest.raises(assets.TourApiDailyBudgetExhausted):
        await _drain(before_call=_guard)
    assert len(hub.instances[0].calls) == 1  # 두 번째 쪽은 부르지 않았다
    assert hub.instances[0].closed


async def test_a_short_list_fails(hub: type[_FakeHub]) -> None:
    hub.pages = [([_site("1"), _site("1")], "3"), ([], "3")]
    with pytest.raises(TourApiGoCampingSnapshotIncomplete, match="고유 1건"):
        await _drain()


async def test_a_list_that_changes_during_the_walk_fails(hub: type[_FakeHub]) -> None:
    hub.pages = [([_site("1"), _site("2")], "3"), ([_site("3"), _site("4")], "4"), ([], "4")]
    with pytest.raises(TourApiGoCampingSnapshotIncomplete, match="바뀌었다"):
        await _drain()


async def test_an_empty_list_fails(hub: type[_FakeHub]) -> None:
    hub.pages = [([], "0")]
    with pytest.raises(TourApiGoCampingSnapshotIncomplete, match="비었다"):
        await _drain()


async def test_a_list_without_total_count_fails(hub: type[_FakeHub]) -> None:
    hub.pages = [([_site("1")], None)]
    with pytest.raises(TourApiGoCampingSnapshotIncomplete, match="totalCount"):
        await _drain()


# -- asset ---------------------------------------------------------------------


@pytest.fixture
def loaded(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def _fetched_at(_context: Any) -> Any:
        from datetime import UTC, datetime

        return datetime(2026, 11, 29, tzinfo=UTC)

    async def _transform(_context: Any, transform: Any, records: Any, /, **kwargs: Any) -> Any:
        kwargs.pop("reverse_geocoder", None)
        return await transform(list(records), **kwargs)

    async def _load(_context: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_fetched_at", _fetched_at)
    monkeypatch.setattr(assets, "_transform_reusing_geo", _transform)
    monkeypatch.setattr(assets, "_reverse_geocoder", lambda _context: None)
    monkeypatch.setattr(assets, "_load", _load)
    return calls


def _fake_fetch(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, str]]) -> list[str]:
    events: list[str] = []

    async def _fetch(
        _settings: Any, *, before_call: Any = None
    ) -> AsyncIterator[dict[str, str]]:
        for row in rows:
            if before_call is not None:
                before_call()
            events.append(row["contentId"])
            yield row

    monkeypatch.setattr(assets, "fetch_tourapi_gocamping_sites", _fetch)
    return events


async def test_asset_reserves_in_the_ledger_and_loads_a_retiring_snapshot(
    monkeypatch: pytest.MonkeyPatch, loaded: list[dict[str, Any]]
) -> None:
    instance = DagsterInstance.ephemeral()
    _fake_fetch(
        monkeypatch,
        [_site("1"), _site("2", manageSttus="휴장"), _site("3", manageSttus="폐업")],
    )
    result = await assets.run_feature_place_tourapi_gocamping(
        build_asset_context(instance=instance)
    )
    assert result == "loaded"
    (call,) = loaded
    assert call["dataset_key"] == "tourapi_gocamping"
    assert call["retire_absent_from_snapshot"] is True
    assert call["source_entity_type"] == "gocamping_site"
    assert call["absent_retire_guard"] is DEFAULT_SNAPSHOT_SHRINK_GUARD
    # 휴장은 싣고(은퇴 아님), 폐업은 빠진다(부재 은퇴).
    assert [b.source_record.source_entity_id for b in call["bundles"]] == ["1", "2"]
    ledger = assets._DetailCallLedger.of(build_asset_context(instance=instance))
    assert ledger is not None
    assert ledger.used("gocamping") == 3  # 호출(대역에서는 행) 직전마다 한 건


async def test_asset_stops_when_the_day_is_spent(
    monkeypatch: pytest.MonkeyPatch, loaded: list[dict[str, Any]]
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_DAILY_BUDGET", "1")
    events = _fake_fetch(monkeypatch, [_site("1"), _site("2")])
    with pytest.raises(Failure, match="하루 상한") as raised:
        await assets.run_feature_place_tourapi_gocamping(
            build_asset_context(instance=DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is False  # 같은 날 재시도는 같은 자리에서 멈춘다
    assert events == ["1"]
    assert loaded == []  # 부분 목록으로 은퇴시키지 않는다


async def test_kill_switch_stops_before_any_call(
    monkeypatch: pytest.MonkeyPatch, loaded: list[dict[str, Any]]
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_TOURAPI_GOCAMPING_ENABLED", "false")
    events = _fake_fetch(monkeypatch, [_site("1")])
    with pytest.raises(Failure, match="ENABLED=false") as raised:
        await assets.run_feature_place_tourapi_gocamping(
            build_asset_context(instance=DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is False
    assert events == []
    assert loaded == []


class _Forbidden(Exception):
    """활용신청 없는 서비스키 — visitkorea ``TourApiAuthError``처럼 ``failure_kind="auth"``."""

    failure_kind = "auth"
    status_code = 403


async def test_auth_failure_is_not_retried(
    monkeypatch: pytest.MonkeyPatch, loaded: list[dict[str, Any]]
) -> None:
    async def _fetch(_settings: Any, *, before_call: Any = None) -> AsyncIterator[dict[str, str]]:
        raise _Forbidden("SERVICE_KEY_IS_NOT_REGISTERED_ERROR")
        yield {}  # pragma: no cover — async generator 모양

    monkeypatch.setattr(assets, "fetch_tourapi_gocamping_sites", _fetch)
    with pytest.raises(Failure) as raised:
        await assets.run_feature_place_tourapi_gocamping(
            build_asset_context(instance=DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is False
    assert raised.value.metadata["terminal_reason"].value == "auth"
    assert loaded == []


async def test_shrink_refusal_fails_without_retry(
    monkeypatch: pytest.MonkeyPatch, loaded: list[dict[str, Any]]
) -> None:
    _fake_fetch(monkeypatch, [_site("1")])

    async def _refusing_load(_context: Any, **_kwargs: Any) -> Any:
        raise SnapshotShrinkRefused("급감", previous=3133, current=1)

    monkeypatch.setattr(assets, "_load", _refusing_load)
    with pytest.raises(Failure, match="되감았다") as raised:
        await assets.run_feature_place_tourapi_gocamping(
            build_asset_context(instance=DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is False
    assert raised.value.metadata["terminal_reason"].value == "snapshot_shrink"


class _Log:
    def __init__(self) -> None:
        self.warnings: list[str] = []

    def warning(self, message: str) -> None:
        self.warnings.append(message)

    def info(self, _message: str) -> None:
        return None


async def test_queue_runner_context_reads_the_resource_without_a_ledger(
    monkeypatch: pytest.MonkeyPatch, loaded: list[dict[str, Any]]
) -> None:
    events = _fake_fetch(monkeypatch, [])
    log = _Log()
    context = SimpleNamespace(
        instance=None, log=log, resources=SimpleNamespace(tourapi_gocamping=[_site("9")])
    )
    await assets.run_feature_place_tourapi_gocamping(context)  # type: ignore[arg-type]
    assert events == []  # asset이 직접 받지 않았다
    assert [b.source_record.source_entity_id for b in loaded[0]["bundles"]] == ["9"]
    assert any("장부" in warning for warning in log.warnings)


async def test_an_empty_list_never_reaches_the_load(
    monkeypatch: pytest.MonkeyPatch, loaded: list[dict[str, Any]]
) -> None:
    _fake_fetch(monkeypatch, [])
    with pytest.raises(Failure, match="0행"):
        await assets.run_feature_place_tourapi_gocamping(
            build_asset_context(instance=DagsterInstance.ephemeral())
        )
    assert loaded == []
