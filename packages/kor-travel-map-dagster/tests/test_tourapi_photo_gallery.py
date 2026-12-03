"""관광사진 목록 fetcher·장소 이미지 asset(ADR-130) — 실호출 없음.

``visitkorea`` 대역의 ``TourApiHubClient.call(service, operation, params, *, page_no, num_of_rows)``
은 실물(``visitkorea/hub.py``) 시그니처와 같다. 행 모양은 2026-11-29 n150 실호출과 같다
(값은 문자열).
"""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import DagsterInstance, Failure, build_asset_context
from kortravelmap.core.snapshot_shrink import SnapshotShrinkRefused
from kortravelmap.infra.place_gallery_repo import PlaceGalleryRefreshResult
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import assets, tourapi_photo_gallery
from kortravelmap.dagster.provider_fetchers import (
    TourApiPhotoGalleryIncomplete,
    fetch_tourapi_photo_gallery_rows,
)
from kortravelmap.dagster.upstream_requests import counting_upstream_requests

_SETTINGS = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))


def _row(content_id: str, title: str = "정림사지박물관") -> dict[str, str]:
    return {
        "galContentId": content_id,
        "galContentTypeId": "17",
        "galTitle": title,
        "galWebImageUrl": f"https://tong.visitkorea.or.kr/cms2/website/63/{content_id}.jpg",
        "galCreatedtime": "20180403185048",
        "galModifiedtime": "20261119114517",
        "galPhotographyMonth": "201708",
        "galPhotographyLocation": "충청남도 부여군 부여읍",
        "galPhotographer": "한국관광공사 김지호",
        "galSearchKeyword": "정림사지박물관, 부여",
    }


class _FakeHub:
    """``Page``처럼 ``raw``(원문 body)에 ``totalCount``를 싣는다 — ``None``이면 원문에 없다.

    provider는 원문에 ``totalCount``가 없으면 ``total_count``를 받은 행 수로 채운다(실물과 같게).
    """

    pages: list[tuple[int | None, list[dict[str, str]]]] = []
    calls: list[tuple[str, str, dict[str, Any], int, int]] = []
    closed = 0
    error: BaseException | None = None

    def __init__(self, service_key: str | None = None, **_: Any) -> None:
        assert service_key == "service-key"

    async def call(
        self,
        service: str,
        operation: str,
        params: dict[str, Any],
        *,
        page_no: int,
        num_of_rows: int,
    ) -> Any:
        type(self).calls.append((service, operation, dict(params), page_no, num_of_rows))
        if type(self).error is not None:
            raise type(self).error
        total, rows = type(self).pages[page_no - 1]
        raw: dict[str, Any] = {} if total is None else {"totalCount": str(total)}
        return SimpleNamespace(
            items=tuple(rows), total_count=len(rows) if total is None else total, raw=raw
        )

    async def aclose(self) -> None:
        type(self).closed += 1


class _AuthError(Exception):
    """visitkorea ``TourApiAuthError``처럼 ``failure_kind``·``status_code``를 싣는다."""

    failure_kind = "auth"
    status_code = 403


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> type[_FakeHub]:
    _FakeHub.pages = []
    _FakeHub.calls = []
    _FakeHub.closed = 0
    _FakeHub.error = None
    module = ModuleType("visitkorea")
    module.__dict__["TourApiHubClient"] = _FakeHub
    monkeypatch.setitem(sys.modules, "visitkorea", module)
    return _FakeHub


def _full_pages(total: int, page_size: int) -> list[tuple[int, list[dict[str, str]]]]:
    ids = [str(1000 + i) for i in range(total)]
    return [(total, [_row(i) for i in ids[s : s + page_size]]) for s in range(0, total, page_size)]


async def test_fetches_all_pages_sorted_by_title_and_counts_calls(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.dagster import provider_fetchers

    monkeypatch.setattr(provider_fetchers, "TOURAPI_PHOTO_GALLERY_PAGE_SIZE", 2)
    hub.pages = _full_pages(5, 2)
    reserved: list[int] = []
    with counting_upstream_requests() as counter:
        rows = await fetch_tourapi_photo_gallery_rows(
            _SETTINGS, before_call=lambda: reserved.append(1)
        )
    assert [row["galContentId"] for row in rows] == ["1000", "1001", "1002", "1003", "1004"]
    assert [call[:4] for call in hub.calls] == [
        ("photo_gallery", "galleryList1", {"arrange": "B"}, page) for page in (1, 2, 3)
    ]
    assert len(reserved) == 3  # 호출 직전마다 한 건
    assert counter[0] == 3
    assert hub.closed == 1


async def test_budget_exhaustion_stops_before_the_next_call(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.dagster import provider_fetchers

    monkeypatch.setattr(provider_fetchers, "TOURAPI_PHOTO_GALLERY_PAGE_SIZE", 2)
    hub.pages = _full_pages(5, 2)
    allowed = iter([True, False])

    def _guard() -> None:
        if not next(allowed):
            raise assets.TourApiDailyBudgetExhausted("spent")

    with pytest.raises(assets.TourApiDailyBudgetExhausted):
        await fetch_tourapi_photo_gallery_rows(_SETTINGS, before_call=_guard)
    assert len(hub.calls) == 1  # 두 번째 쪽은 부르지 않았다
    assert hub.closed == 1


async def test_total_count_drift_is_incomplete(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.dagster import provider_fetchers

    monkeypatch.setattr(provider_fetchers, "TOURAPI_PHOTO_GALLERY_PAGE_SIZE", 2)
    hub.pages = [(5, [_row("1"), _row("2")]), (6, [_row("3"), _row("4")])]
    with pytest.raises(TourApiPhotoGalleryIncomplete, match="totalCount"):
        await fetch_tourapi_photo_gallery_rows(_SETTINGS)


async def test_missing_raw_total_count_is_incomplete(hub: type[_FakeHub]) -> None:
    # provider는 totalCount가 없으면 받은 행 수(2)로 채운다 — 그것을 믿으면 잘린 한 쪽이
    # 완전해 보인다.
    hub.pages = [(None, [_row("1"), _row("2")])]
    with pytest.raises(TourApiPhotoGalleryIncomplete, match="totalCount가 없다"):
        await fetch_tourapi_photo_gallery_rows(_SETTINGS)


async def test_fewer_unique_ids_than_declared_is_incomplete(hub: type[_FakeHub]) -> None:
    hub.pages = [(3, [_row("1"), _row("1"), _row("2")])]
    with pytest.raises(TourApiPhotoGalleryIncomplete, match="고유 2건"):
        await fetch_tourapi_photo_gallery_rows(_SETTINGS)


async def test_page_cap_bounds_a_run_without_a_ledger(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.dagster import provider_fetchers

    monkeypatch.setattr(provider_fetchers, "TOURAPI_PHOTO_GALLERY_PAGE_SIZE", 1)
    monkeypatch.setattr(provider_fetchers, "TOURAPI_PHOTO_GALLERY_MAX_PAGES", 2)
    hub.pages = _full_pages(5, 1)
    with pytest.raises(TourApiPhotoGalleryIncomplete, match="run 상한"):
        await fetch_tourapi_photo_gallery_rows(_SETTINGS)
    assert len(hub.calls) == 2


class _Client:
    def __init__(self, *, refuse: bool = False) -> None:
        self.photos: list[Any] | None = None
        self.allow_shrink: bool | None = None
        self.refuse = refuse

    async def refresh_place_gallery_images(
        self, photos: list[Any], *, allow_shrink: bool = False
    ) -> PlaceGalleryRefreshResult:
        self.allow_shrink = allow_shrink
        if self.refuse and not allow_shrink:
            raise SnapshotShrinkRefused("급감", previous=100, current=10)
        self.photos = list(photos)
        return PlaceGalleryRefreshResult(
            photos=len(photos),
            matched_photos=1,
            matched_features=1,
            deleted=4,
            inserted=1,
            skipped={"no_candidate": len(photos) - 1},
        )


def _context(client: _Client, instance: DagsterInstance, **run_tags: str) -> Any:
    context = build_asset_context(resources={"kor_travel_map_client": client}, instance=instance)
    if run_tags:
        # build_asset_context는 run을 만들지 않는다 — run tag만 읽히게 덧씌운다.
        return SimpleNamespace(
            resources=context.resources,
            instance=context.instance,
            log=context.log,
            run=SimpleNamespace(tags=run_tags),
        )
    return context


async def test_asset_reserves_ledger_and_replaces_the_table(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    hub.pages = [(2, [_row("1"), _row("2", "부소산성")])]
    client = _Client()
    instance = DagsterInstance.ephemeral()
    metadata = await tourapi_photo_gallery.run_tourapi_photo_gallery_images(
        _context(client, instance)
    )
    assert client.photos is not None
    assert [photo.title for photo in client.photos] == ["정림사지박물관", "부소산성"]
    assert metadata["inserted"] == 1
    assert metadata["skipped_no_candidate"] == 1
    ledger = assets._DetailCallLedger.of(build_asset_context(instance=instance))
    assert ledger is not None
    assert ledger.used("photo_gallery") == 1


async def test_asset_kill_switch_stops_before_any_call(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    monkeypatch.setenv("KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_ENABLED", "false")
    client = _Client()
    with pytest.raises(Failure, match="ENABLED=false") as raised:
        await tourapi_photo_gallery.run_tourapi_photo_gallery_images(
            _context(client, DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is False  # 설정은 run 안에서 바뀌지 않는다
    assert hub.calls == []
    assert client.photos is None


async def test_asset_spent_day_fails_without_touching_the_table(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    monkeypatch.setenv("KOR_TRAVEL_MAP_TOURAPI_PHOTO_GALLERY_DAILY_BUDGET", "0")
    hub.pages = [(1, [_row("1")])]
    client = _Client()
    with pytest.raises(Failure, match="표를 바꾸지 않는다") as raised:
        await tourapi_photo_gallery.run_tourapi_photo_gallery_images(
            _context(client, DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is False
    assert raised.value.metadata["terminal_reason"].value == "daily_budget_exhausted"
    assert hub.calls == []
    assert client.photos is None


async def test_asset_auth_failure_is_not_retried(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 활용신청이 없는 서비스키는 403 — 같은 날 몇 번을 다시 해도 같다.
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    hub.error = _AuthError("SERVICE_KEY_IS_NOT_REGISTERED_ERROR")
    client = _Client()
    with pytest.raises(Failure) as raised:
        await tourapi_photo_gallery.run_tourapi_photo_gallery_images(
            _context(client, DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is False
    assert raised.value.metadata["terminal_reason"].value == "auth"
    assert client.photos is None


async def test_asset_incomplete_list_keeps_step_retries(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    hub.pages = [(None, [_row("1")])]
    client = _Client()
    with pytest.raises(Failure, match="totalCount") as raised:
        await tourapi_photo_gallery.run_tourapi_photo_gallery_images(
            _context(client, DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is True  # 일시적일 수 있다
    assert client.photos is None


async def test_asset_shrink_refusal_fails_without_retry_and_tag_overrides(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    hub.pages = [(1, [_row("1")])]
    client = _Client(refuse=True)
    with pytest.raises(Failure, match="크게 줄었다") as raised:
        await tourapi_photo_gallery.run_tourapi_photo_gallery_images(
            _context(client, DagsterInstance.ephemeral())
        )
    assert raised.value.allow_retries is False
    assert raised.value.metadata["terminal_reason"].value == "snapshot_shrink"
    assert client.allow_shrink is False
    assert client.photos is None

    # 운영자가 원천 감소를 확인한 run 한 번만 tag로 넘긴다.
    hub.calls = []
    metadata = await tourapi_photo_gallery.run_tourapi_photo_gallery_images(
        _context(
            client,
            DagsterInstance.ephemeral(),
            **{assets.SNAPSHOT_SHRINK_OVERRIDE_TAG: "true"},
        )
    )
    assert client.allow_shrink is True
    assert metadata["inserted"] == 1


async def test_asset_refuses_an_empty_list(
    hub: type[_FakeHub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    hub.pages = [(0, [])]
    client = _Client()
    with pytest.raises(Failure, match="0건"):
        await tourapi_photo_gallery.run_tourapi_photo_gallery_images(
            _context(client, DagsterInstance.ephemeral())
        )
    assert client.photos is None


# definitions import가 처음이면 Dagster beta 경고가 난다 — test_definitions와 같은 필터.
@pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)
def test_job_and_schedule_are_registered_stopped_and_pooled() -> None:
    from kortravelmap.dagster.definitions import defs

    job = defs.resolve_job_def(tourapi_photo_gallery.TOURAPI_PHOTO_GALLERY_JOB_NAME)
    assert job is not None
    schedule = defs.resolve_schedule_def("tourapi_photo_gallery_images_weekly_schedule")
    assert schedule.default_status.value == "STOPPED"
    asset_def = tourapi_photo_gallery.tourapi_photo_gallery_place_images
    assert asset_def.op.pool == assets.GEO_HEAVY_POOL  # 장부 RMW 직렬화
