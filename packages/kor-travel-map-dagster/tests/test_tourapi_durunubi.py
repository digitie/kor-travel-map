"""두루누비 코스 fetcher·asset 경로(ADR-130 결정 13·14).

fetcher 테스트는 ``visitkorea`` 모듈 대역을 심는다. 대역 이름·인자는 실물과 같다
(``visitkorea/hub.py``: ``TourApiHubClient.call(service, operation, params, *, page_no,
num_of_rows)`` → ``Page``(``items``·``total_count``·``raw`` 원문 body — 원문에 ``totalCount``가
없으면 provider는 ``total_count``를 받은 행 수로 채운다); ``visitkorea/durunubi.py``:
``fetch_durunubi_gpx(url)`` → ``DurunubiGpxTrack``(``name``·``segments`` of ``lon/lat/ele``)).
"""

from __future__ import annotations

import asyncio
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import DagsterInstance, Failure
from kortravelmap.core.snapshot_shrink import DEFAULT_SNAPSHOT_SHRINK_GUARD
from kortravelmap.providers.tourapi_durunubi import DurunubiCourseRecord
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import assets
from kortravelmap.dagster.provider_fetchers import (
    DurunubiSnapshotIncomplete,
    fetch_tourapi_durunubi_courses,
)

_SETTINGS = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))


def _course(index: int) -> dict[str, Any]:
    return {
        "routeIdx": "T_ROUTE_MNG0000000001",
        "crsIdx": f"T_CRS_{index:04d}",
        "crsKorNm": f"코스 {index}",
        "crsDstnc": "2",
        "crsTotlRqrmHour": "40",
        "crsLevel": "2",
        "crsCycle": "비순환형",
        "brdDiv": "DNWW",
        "gpxpath": f"https://www.durunubi.kr/{index}.gpx",
    }


class _Hub:
    instances: list[_Hub] = []
    courses: list[dict[str, Any]] = []
    routes: list[dict[str, Any]] = [{"routeIdx": "T_ROUTE_MNG0000000001", "themeNm": "남파랑길"}]
    total_override: int | None = None
    omit_total = False

    def __init__(self, service_key: str | None = None, **_: Any) -> None:
        self.calls: list[tuple[str, str, int, int]] = []
        self.closed = False
        type(self).instances.append(self)

    def service(self, service: str) -> Any:
        assert service == "durunubi"
        return SimpleNamespace(typed=self)

    async def call(
        self,
        operation: str,
        params: dict[str, Any],
        *,
        page_no: int,
        num_of_rows: int,
    ) -> Any:
        service = "durunubi"
        self.calls.append((service, operation, page_no, num_of_rows))
        rows = type(self).courses if operation == "courseList" else type(self).routes
        start = (page_no - 1) * num_of_rows
        total = type(self).total_override if operation == "courseList" else None
        declared = total if total is not None else len(rows)
        page_rows = tuple(rows[start : start + num_of_rows])
        raw: dict[str, Any] = {} if type(self).omit_total else {"totalCount": str(declared)}
        return SimpleNamespace(
            items=tuple(
                SimpleNamespace(raw=row, route_idx=row.get("routeIdx")) for row in page_rows
            ),
            total_count=len(page_rows) if type(self).omit_total else declared,
            raw=raw,
        )

    async def aclose(self) -> None:
        self.closed = True


_GPX_FAILS: set[str] = set()
_GPX_SLOW: set[str] = set()


async def _fetch_gpx(url: str, *, http_transport: Any = None) -> Any:
    assert http_transport is None  # 호출 로그 래퍼가 없으면 라이브러리 기본 client
    if url in _GPX_SLOW:
        await asyncio.sleep(5)
    if url in _GPX_FAILS:
        error = RuntimeError("gpx down")
        error.failure_kind = "server"  # type: ignore[attr-defined]
        raise error
    point = SimpleNamespace
    return SimpleNamespace(
        name="track",
        segments=(
            (
                point(lon=129.124, lat=35.1009, ele=12.0),
                point(lon=129.13, lat=35.105, ele=None),
            ),
        ),
    )


@pytest.fixture(autouse=True)
def fake_visitkorea(monkeypatch: pytest.MonkeyPatch) -> None:
    _Hub.instances = []
    _Hub.courses = [_course(i) for i in range(20)]
    _Hub.total_override = None
    _Hub.omit_total = False
    _GPX_FAILS.clear()
    _GPX_SLOW.clear()
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    module = ModuleType("visitkorea")
    module.__dict__["TourApiHubClient"] = _Hub
    module.__dict__["fetch_durunubi_gpx"] = _fetch_gpx
    monkeypatch.setitem(sys.modules, "visitkorea", module)


async def _collect(**kwargs: Any) -> list[DurunubiCourseRecord]:
    return [record async for record in fetch_tourapi_durunubi_courses(_SETTINGS, **kwargs)]


async def test_fetch_joins_route_rows_and_gpx_and_calls_hook_per_list_page() -> None:
    hook_calls: list[None] = []
    records = await _collect(before_call=lambda: hook_calls.append(None))
    assert len(records) == 20
    assert records[0].route is not None
    assert records[0].route["themeNm"] == "남파랑길"
    assert records[0].gpx_segments == (((129.124, 35.1009), (129.13, 35.105)),)
    (hub,) = _Hub.instances
    assert [call[1] for call in hub.calls] == ["courseList", "routeList"]
    assert all(call[3] == 1000 for call in hub.calls)
    # GPX는 data.go.kr 호출이 아니라 장부 훅을 부르지 않는다 — 목록 두 쪽만.
    assert len(hook_calls) == 2
    assert hub.closed


async def test_budget_exhaustion_stops_before_the_next_call() -> None:
    def _exhausted() -> None:
        raise assets.TourApiDailyBudgetExhausted("spent")

    with pytest.raises(assets.TourApiDailyBudgetExhausted):
        await _collect(before_call=_exhausted)
    (hub,) = _Hub.instances
    assert hub.calls == []
    assert hub.closed


async def test_gpx_failures_within_ten_percent_are_kept_for_retention() -> None:
    # GPX를 못 받은 코스도 목록에는 있다 — 선 없이(gpx_failed) 넘겨 asset이 부재 은퇴에서 뺀다.
    # (종전 동작 "그 코스만 빠진다"는 다음 적재에서 은퇴로 이어졌다 — 2026-11-30 리뷰.)
    _GPX_FAILS.update({"https://www.durunubi.kr/3.gpx", "https://www.durunubi.kr/7.gpx"})
    records = await _collect()
    assert len(records) == 20
    failed = {r.course_id for r in records if r.gpx_failed}
    assert failed == {"T_CRS_0003", "T_CRS_0007"}
    assert all(r.gpx_segments == () for r in records if r.gpx_failed)


async def test_a_slow_gpx_file_times_out_as_a_kept_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.dagster import provider_fetchers

    monkeypatch.setattr(provider_fetchers, "DURUNUBI_GPX_TIMEOUT_SECONDS", 0.05)
    _GPX_SLOW.add("https://www.durunubi.kr/5.gpx")
    records = await _collect()
    assert {r.course_id for r in records if r.gpx_failed} == {"T_CRS_0005"}


async def test_a_course_list_without_total_count_is_incomplete() -> None:
    _Hub.omit_total = True
    with pytest.raises(DurunubiSnapshotIncomplete, match="totalCount가 없다"):
        await _collect()


async def test_gpx_failures_over_ten_percent_fail_the_snapshot() -> None:
    _GPX_FAILS.update(f"https://www.durunubi.kr/{i}.gpx" for i in range(3))
    with pytest.raises(DurunubiSnapshotIncomplete, match="GPX 3/20"):
        await _collect()


async def test_declared_count_mismatch_is_incomplete() -> None:
    _Hub.total_override = 25
    with pytest.raises(DurunubiSnapshotIncomplete):
        await _collect()


async def test_empty_course_list_is_incomplete() -> None:
    _Hub.courses = []
    with pytest.raises(DurunubiSnapshotIncomplete):
        await _collect()


def _context(*, instance: DagsterInstance | None, resource_records: list[Any]) -> Any:
    async def _records() -> Any:
        for record in resource_records:
            yield record

    warnings: list[str] = []
    return SimpleNamespace(
        resources=SimpleNamespace(tourapi_durunubi_courses=_records()),
        log=SimpleNamespace(info=lambda *_a, **_k: None, warning=warnings.append),
        warnings=warnings,
        instance=instance,
    )


async def test_asset_reserves_the_ledger_when_a_dagster_instance_exists() -> None:
    instance = DagsterInstance.ephemeral()
    context = _context(instance=instance, resource_records=[])
    records = await assets._durunubi_course_records(context)
    assert len(records) == 20
    ledger = assets._DetailCallLedger.of(context)
    assert ledger is not None
    assert ledger.used("durunubi") == 2  # courseList + routeList


async def test_asset_without_ledger_uses_the_resource_records() -> None:
    sentinel = DurunubiCourseRecord(course=_course(1), route=None, gpx_segments=())
    context = _context(instance=None, resource_records=[sentinel])
    assert await assets._durunubi_course_records(context) == [sentinel]
    assert _Hub.instances == []  # 직접 부르지 않았다
    assert any("장부" in warning for warning in context.warnings)


async def test_kill_switch_stops_before_any_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_TOURAPI_DURUNUBI_ENABLED", "false")
    context = _context(instance=DagsterInstance.ephemeral(), resource_records=[])
    with pytest.raises(Failure, match="ENABLED=false") as raised:
        await assets.run_feature_route_tourapi_durunubi_courses(context)
    assert raised.value.allow_retries is False
    assert _Hub.instances == []


async def test_spent_day_fails_without_step_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_TOURAPI_DURUNUBI_DAILY_BUDGET", "0")
    context = _context(instance=DagsterInstance.ephemeral(), resource_records=[])
    with pytest.raises(Failure, match="하루 상한") as raised:
        await assets._durunubi_course_records(context)
    assert raised.value.allow_retries is False
    assert raised.value.metadata["terminal_reason"].value == "daily_budget_exhausted"


async def test_courses_not_built_this_run_are_retained_not_retired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GPX 실패·선/원천 거리 모순으로 bundle이 없는 코스는 ``retained_source_entity_ids``다."""

    from datetime import UTC, datetime

    contradicting = _course(9) | {"crsDstnc": "0.01"}  # 0.7 km 선을 원천은 10 m라고 한다
    records = [
        DurunubiCourseRecord(
            course=_course(1),
            route=None,
            gpx_segments=(((129.124, 35.1009), (129.13, 35.105)),),
        ),
        DurunubiCourseRecord(course=_course(2), route=None, gpx_segments=(), gpx_failed=True),
        DurunubiCourseRecord(
            course=contradicting,
            route=None,
            gpx_segments=(((129.124, 35.1009), (129.13, 35.105)),),
        ),
    ]
    loaded: list[dict[str, Any]] = []

    async def _records(_context: Any) -> list[Any]:
        return records

    async def _fetched_at(_context: Any) -> Any:
        return datetime(2026, 11, 30, tzinfo=UTC)

    async def _transform(_context: Any, transform: Any, items: Any, /, **kwargs: Any) -> Any:
        kwargs.pop("reverse_geocoder", None)
        return await transform(list(items), **kwargs)

    async def _load(_context: Any, **kwargs: Any) -> Any:
        loaded.append(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_durunubi_course_records", _records)
    monkeypatch.setattr(assets, "_fetched_at", _fetched_at)
    monkeypatch.setattr(assets, "_transform_reusing_geo", _transform)
    monkeypatch.setattr(assets, "_reverse_geocoder", lambda _context: None)
    monkeypatch.setattr(assets, "_load", _load)
    context = _context(instance=DagsterInstance.ephemeral(), resource_records=[])
    assert await assets.run_feature_route_tourapi_durunubi_courses(context) == "loaded"
    (call,) = loaded
    assert [b.source_record.source_entity_id for b in call["bundles"]] == ["T_CRS_0001"]
    assert call["retained_source_entity_ids"] == {"T_CRS_0002", "T_CRS_0009"}
    assert call["retire_absent_from_snapshot"] is True
    assert call["absent_retire_guard"] is DEFAULT_SNAPSHOT_SHRINK_GUARD
