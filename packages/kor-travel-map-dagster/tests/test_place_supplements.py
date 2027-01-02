"""장소 보조 자료 수집 — 실호출 없음. 응답은 라이브러리 시그니처에 맞춘 지어낸 값이다."""

from __future__ import annotations

import sys
from collections.abc import Callable, Collection
from datetime import date, timedelta
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import DefaultScheduleStatus, Failure, build_asset_context
from kortravelmap.core.place_supplement import SupplementItem
from kortravelmap.core.place_supplement_catalog import SUPPLEMENT_DATASETS
from kortravelmap.core.snapshot_shrink import SnapshotShrinkRefused
from kortravelmap.infra.place_supplement_repo import SupplementRefreshResult
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import place_supplement_fetchers as fetchers
from kortravelmap.dagster import place_supplements
from kortravelmap.dagster.assets import TourApiDailyBudgetExhausted
from kortravelmap.dagster.upstream_requests import counting_upstream_requests

_SETTINGS = KorTravelMapSettings(
    data_go_kr_service_key=SecretStr("service-key"), enckc_api_key=SecretStr("article-key")
)
_ITEM = SupplementItem(source_key="k", title="가나", payload={}, names=("가나",))


class _AuthError(Exception):
    status_code = 403


class _NoData(Exception):
    pass


class _Client:
    def __init__(self, *, shrink: bool = False, stored: bool = False) -> None:
        self.shrink = shrink
        self.stored = stored
        self.refreshed: list[tuple[str, int, bool]] = []
        self.complete: list[bool] = []
        self.purged: list[str] = []

    async def refresh_place_supplements(
        self,
        dataset_key: str,
        items: list[SupplementItem],
        *,
        complete: bool,
        allow_shrink: bool,
    ) -> SupplementRefreshResult:
        if self.shrink:
            raise SnapshotShrinkRefused("급감", previous=10, current=1)
        self.refreshed.append((dataset_key, len(items), allow_shrink))
        self.complete.append(complete)
        return SupplementRefreshResult(
            items=len(items),
            deleted=0,
            inserted=len(items),
            counts={"attached": 1, "ambiguous": 0, "unattached": 0},
        )

    async def purge_place_supplements(self, dataset_key: str) -> int:
        self.purged.append(dataset_key)
        return 3

    async def read_supplement_payloads(self, _dataset_key: str) -> dict[str, dict[str, Any]]:
        return {"k": {}} if self.stored else {}


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Callable[[KorTravelMapSettings], None]:
    def use(value: KorTravelMapSettings) -> None:
        monkeypatch.setattr(place_supplements, "KorTravelMapSettings", lambda: value)

    use(_SETTINGS)
    return use


def _batch(items: list[SupplementItem], **values: Any) -> fetchers.SupplementBatch:
    return fetchers.SupplementBatch(items, **values)


async def _run(client: _Client, dataset_key: str, outcome: Any) -> dict[str, Any]:
    async def fetch(*_args: Any) -> fetchers.SupplementBatch:
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome if isinstance(outcome, fetchers.SupplementBatch) else _batch(outcome)

    return await place_supplements.run_place_supplement(
        build_asset_context(resources={"kor_travel_map_client": client}), dataset_key, fetch
    )


def test_every_dataset_has_one_stopped_schedule() -> None:
    assert [plan.dataset_key for plan in place_supplements._PLANS] == list(SUPPLEMENT_DATASETS)
    for schedule in place_supplements.PLACE_SUPPLEMENT_SCHEDULES:
        assert schedule.default_status is DefaultScheduleStatus.STOPPED


async def test_refresh_reports_attached_counts(settings: Any) -> None:
    client = _Client()
    metadata = await _run(client, "datagokr_century_stores", [_ITEM])
    assert client.refreshed == [("datagokr_century_stores", 1, False)]
    assert metadata["state"] == "완료"
    assert metadata["attached"] == 1


async def test_missing_key_and_missing_permission_end_without_touching_rows(
    settings: Callable[[KorTravelMapSettings], None],
) -> None:
    client = _Client()
    denied = await _run(client, "visitkorea_barrier_free", _AuthError("denied"))
    assert (denied["state"], denied["reason"]) == ("신청 필요", "권한 없음")
    settings(KorTravelMapSettings(enckc_api_key=None))
    missing = await _run(client, "enckc_articles", AssertionError("부르면 안 된다"))
    assert (missing["state"], missing["reason"]) == ("신청 필요", "키 없음")
    assert client.refreshed == []


async def test_denied_after_it_worked_is_a_failure(settings: Any) -> None:
    with pytest.raises(Failure) as caught:
        await _run(_Client(stored=True), "enckc_articles", _AuthError("denied"))
    assert caught.value.allow_retries is False


async def test_disabled_dataset_never_calls_the_source_and_removes_rows(settings: Any) -> None:
    client = _Client()
    metadata = await _run(client, "visitkorea_spot100", AssertionError("부르면 안 된다"))
    assert metadata == {"state": "꺼짐", "deleted": 3}
    assert client.purged == ["visitkorea_spot100"]


async def test_empty_list_and_sharp_drop_fail_without_retry(settings: Any) -> None:
    for client, items in ((_Client(), []), (_Client(shrink=True), [_ITEM])):
        with pytest.raises(Failure) as caught:
            await _run(client, "datagokr_century_stores", items)
        assert caught.value.allow_retries is False
        assert client.refreshed == []


async def test_partial_batches_are_saved_before_the_run_ends(settings: Any) -> None:
    client = _Client()
    stopped = _batch([_ITEM], is_complete=False, stopped="하루 몫을 다 썼다")
    metadata = await _run(client, "visitkorea_concentration", stopped)
    assert (metadata["state"], client.complete) == ("일부", [False])
    broken = _batch([_ITEM], skipped={"1": "오류"}, failure=ValueError("응답이 바뀌었다"))
    with pytest.raises(Failure, match="저장했다") as caught:
        await _run(client, "visitkorea_barrier_free", broken)
    assert caught.value.allow_retries is False
    assert len(client.refreshed) == 2


class _Hub:
    """``TourApiHubClient.call`` 대역 — 오퍼레이션마다 행을 정해 둔다."""

    rows: dict[str, Any] = {}
    calls: list[tuple[str, dict[str, Any], int]] = []
    blank: set[tuple[str, int]] = set()

    def __init__(self, service_key: str | None = None, **_: Any) -> None:
        assert service_key == "service-key"

    async def __aenter__(self) -> _Hub:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def call(
        self,
        service: str,
        operation: str,
        params: dict[str, Any],
        *,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> Any:
        type(self).calls.append((operation, params, page_no))
        if (operation, page_no) in type(self).blank:
            return SimpleNamespace(items=(), total_count=0, raw={"totalCount": "0"})
        found = type(self).rows[operation]
        rows = found(params) if callable(found) else found
        page = rows[(page_no - 1) * num_of_rows : page_no * num_of_rows]
        return SimpleNamespace(
            items=tuple(page), total_count=len(rows), raw={"totalCount": str(len(rows))}
        )


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> type[_Hub]:
    _Hub.rows = {}
    _Hub.calls = []
    _Hub.blank = set()
    module = ModuleType("visitkorea")
    module.__dict__.update(TourApiHubClient=_Hub, TourApiNoDataError=_NoData)
    monkeypatch.setitem(sys.modules, "visitkorea", module)
    return _Hub


def _place(content_id: str, modified: str = "20261001000000") -> dict[str, str]:
    return {"contentid": content_id, "title": "가나", "modifiedtime": modified}


async def test_barrier_free_details_only_for_known_and_changed_places(hub: type[_Hub]) -> None:
    hub.rows = {
        "barrierFreeList2": [_place("1"), _place("2"), _place("3")],
        "barrierFreeDetail2": [{"parking": "1"}],
        "barrierFreeImage2": [],
    }
    batch = await fetchers.fetch_supplement_barrier_free(
        _SETTINGS,
        known_ids={"1", "2"},
        previous={"2": {"source_modified": "20261001000000"}},
    )
    assert [params for name, params, _ in hub.calls if name == "barrierFreeDetail2"] == [
        {"contentId": "1"}
    ]
    assert {item.source_key: item.is_ready for item in batch.items} == {
        "1": True,
        "2": False,  # 상세를 받았지만 보일 시설이 없다
        "3": False,
    }


async def test_barrier_free_keeps_what_it_got_when_the_daily_budget_ends(hub: type[_Hub]) -> None:
    hub.rows = {
        "barrierFreeList2": [_place("1"), _place("2")],
        "barrierFreeDetail2": [{"parking": "1"}],
        "barrierFreeImage2": [],
    }
    left = iter([True, True, True, True, False])

    def guard() -> None:
        if not next(left):
            raise TourApiDailyBudgetExhausted("spent")

    batch = await fetchers.fetch_supplement_barrier_free(
        _SETTINGS, known_ids={"1", "2"}, previous={}, before_call=guard
    )
    # 사진을 받지 못한 둘째 곳은 다음 실행이 다시 받는다.
    assert {item.source_key: item.is_ready for item in batch.items} == {"1": True, "2": False}
    assert batch.items[1].payload == {}
    assert batch.stopped is not None
    assert batch.failure is None


async def _barrier_free(hub: type[_Hub], count: int, detail: Any) -> fetchers.SupplementBatch:
    hub.rows = {
        "barrierFreeList2": [_place(str(n)) for n in range(count)],
        "barrierFreeDetail2": detail,
        "barrierFreeImage2": [],
    }
    return await fetchers.fetch_supplement_barrier_free(
        _SETTINGS, known_ids={str(n) for n in range(count)}, previous={}
    )


async def test_one_broken_place_is_skipped_and_asked_again(hub: type[_Hub]) -> None:
    def detail(params: dict[str, Any]) -> list[dict[str, str]]:
        return [{"parking": "Y" if params["contentId"] == "0" else "1"}]

    batch = await _barrier_free(hub, 3, detail)
    assert {item.source_key: item.is_ready for item in batch.items} == {
        "0": False,
        "1": True,
        "2": True,
    }
    assert batch.items[0].payload == {}
    assert list(batch.skipped) == ["0"]
    assert batch.failure is None


async def test_changed_response_shape_stops_early_and_fails_after_saving(hub: type[_Hub]) -> None:
    batch = await _barrier_free(hub, 40, [{"parking": "Y"}])
    assert isinstance(batch.failure, fetchers.SupplementManySkipped)
    assert len(batch.skipped) == fetchers.SKIPPED_MAX + 1
    assert len(batch.items) == 40


async def test_fifteen_malformed_places_do_not_block_fifteen_good_ones(hub: type[_Hub]) -> None:
    def detail(params: dict[str, Any]) -> list[dict[str, str]]:
        return [{"parking": "Y" if int(params["contentId"]) % 2 else "1"}]

    batch = await _barrier_free(hub, 30, detail)
    assert sum(item.is_ready for item in batch.items) == 15
    assert len(batch.skipped) == 15
    assert isinstance(batch.failure, fetchers.SupplementManySkipped)


_NO_RETRY = _SETTINGS.model_copy(
    update={
        "provider_upstream_retry_budget_percent": 0,
        "provider_upstream_retry_budget_minimum": 0,
    }
)
_DAY = date(2027, 1, 2)


@pytest.mark.parametrize("dead", [{"7"}, {"7", "8", "9"}])
async def test_places_that_never_answer_do_not_hold_back_the_others(
    hub: type[_Hub], monkeypatch: pytest.MonkeyPatch, dead: set[str]
) -> None:
    """늘 시간 초과인 곳이 있어도 나머지를 다 받고, 그 곳만 남은 뒤에도 실행은 실패하지 않는다."""
    monkeypatch.setattr(fetchers, "BARRIER_FREE_DETAILS_PER_RUN", 12)

    def detail(params: dict[str, Any]) -> list[dict[str, str]]:
        if params["contentId"] in dead:
            raise TimeoutError("지어낸 시간 초과")
        return [{"parking": "1"}]

    places = {str(n) for n in range(30)}
    hub.rows = {
        "barrierFreeList2": [_place(key) for key in sorted(places)],
        "barrierFreeDetail2": detail,
        "barrierFreeImage2": [],
    }
    saved: dict[str, Any] = {}
    for day in range(6):
        batch = await fetchers.fetch_supplement_barrier_free(
            _NO_RETRY, known_ids=places, previous=saved, today=_DAY + timedelta(days=day)
        )
        assert batch.failure is None
        saved = {item.source_key: item.payload for item in batch.items if item.is_ready}
    assert set(saved) == places - dead
    assert set(batch.skipped) == dead


async def test_outage_of_every_detail_is_a_failure(hub: type[_Hub]) -> None:
    def detail(_params: dict[str, Any]) -> list[dict[str, str]]:
        raise TimeoutError("지어낸 시간 초과")

    hub.rows = {
        "barrierFreeList2": [_place(str(n)) for n in range(20)],
        "barrierFreeDetail2": detail,
    }
    batch = await fetchers.fetch_supplement_barrier_free(
        _NO_RETRY, known_ids={str(n) for n in range(20)}, previous={}
    )
    assert len(batch.skipped) == fetchers.OUTAGE_STREAK
    assert isinstance(batch.failure, TimeoutError)


async def test_details_without_any_facility_are_not_counted_as_received(hub: type[_Hub]) -> None:
    batch = await _barrier_free(hub, 20, [{"parkingNew": "1"}])
    assert isinstance(batch.failure, fetchers.SupplementManySkipped)
    assert all(item.payload == {} for item in batch.items)


async def test_places_without_photos_are_normal(hub: type[_Hub]) -> None:
    def no_photo(_params: dict[str, Any]) -> list[dict[str, str]]:
        raise _NoData

    hub.rows = {
        "barrierFreeList2": [_place("1", "")],
        "barrierFreeDetail2": [{"parking": "1"}],
        "barrierFreeImage2": no_photo,
    }
    batch = await fetchers.fetch_supplement_barrier_free(_SETTINGS, known_ids={"1"}, previous={})
    assert batch.items[0].is_ready
    # 수정 시각이 빈 곳도 한 번 받으면 다시 받지 않는다.
    again = await fetchers.fetch_supplement_barrier_free(
        _SETTINGS, known_ids={"1"}, previous={"1": batch.items[0].payload}
    )
    assert again.items[0].is_ready
    assert [name for name, _, _ in hub.calls].count("barrierFreeDetail2") == 1

async def test_concentration_reads_every_district_to_the_end(
    hub: type[_Hub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fetchers, "_PAGE_SIZE", 2)

    def forecast(params: dict[str, Any]) -> list[dict[str, str]]:
        if params["signguCd"] == "51150":
            raise _NoData
        return [
            {
                "baseYmd": f"2027010{day}",
                "areaCd": params["areaCd"],
                "areaNm": "강원특별자치도",
                "signguCd": params["signguCd"],
                "signguNm": "원주시",
                "tAtsNm": "가나관광지",
                "cnctrRate": "50",
            }
            for day in (2, 3, 4)
        ]

    hub.rows = {
        "ldongCode2": [
            {"lDongRegnCd": "51", "lDongSignguCd": "130"},
            {"lDongRegnCd": "51", "lDongSignguCd": "150"},
        ],
        "tatsCnctrRatedList": forecast,
    }
    batch = await fetchers.fetch_supplement_concentration(_SETTINGS, previous={})
    (item,) = batch.items
    assert batch.is_complete
    assert len(item.payload["forecast"]) == 3
    assert sorted(
        (params["signguCd"], page) for name, params, page in hub.calls if name.startswith("tats")
    ) == [("51130", 1), ("51130", 2), ("51150", 1)]


async def test_rows_that_slide_between_pages_are_noticed(
    hub: type[_Hub], monkeypatch: pytest.MonkeyPatch
) -> None:
    """받는 사이 목록이 밀리면 한 줄이 두 번 오고 다른 줄이 빠진다. 행 수는 그대로다."""
    monkeypatch.setattr(fetchers, "_PAGE_SIZE", 2)
    hub.rows = {"barrierFreeList2": [_place("1"), _place("2"), _place("2")]}
    with pytest.raises(fetchers.SupplementSourceIncomplete, match="서로 다른 행 2건"):
        await fetchers.fetch_supplement_barrier_free(_SETTINGS, known_ids=(), previous={})


async def test_one_broken_district_keeps_the_others(hub: type[_Hub]) -> None:
    def forecast(params: dict[str, Any]) -> list[dict[str, str]]:
        row = {"baseYmd": "20270102", "signguCd": params["signguCd"], "cnctrRate": "50"}
        broken = params["signguCd"] == "51130"
        return [{**row, "areaNm": "강원특별자치도", "tAtsNm": "" if broken else "가나관광지"}]

    hub.rows = {
        "ldongCode2": [
            {"lDongRegnCd": "51", "lDongSignguCd": "130"},
            {"lDongRegnCd": "51", "lDongSignguCd": "150"},
        ],
        "tatsCnctrRatedList": forecast,
    }
    batch = await fetchers.fetch_supplement_concentration(_SETTINGS, previous={})
    assert list(batch.skipped) == ["51130"]
    assert len(batch.items) == 1
    assert not batch.is_complete


def _districts(hub: type[_Hub], count: int, answers: Callable[[str], bool]) -> None:
    def forecast(params: dict[str, Any]) -> list[dict[str, str]]:
        if not answers(params["signguCd"]):
            raise TimeoutError("지어낸 시간 초과")
        row = {"baseYmd": "20270102", "signguCd": params["signguCd"], "cnctrRate": "50"}
        return [{**row, "areaNm": "강원특별자치도", "tAtsNm": f"관광지{params['signguCd']}"}]

    hub.rows = {
        "ldongCode2": [
            {"lDongRegnCd": "51", "lDongSignguCd": f"{n:03d}"} for n in range(100, 100 + count)
        ],
        "tatsCnctrRatedList": forecast,
    }


def _forecast_rows(name: str, *rates: int) -> list[dict[str, str]]:
    return [
        {
            "baseYmd": f"202701{day:02d}",
            "signguCd": "51130",
            "signguNm": "원주시",
            "areaNm": "강원특별자치도",
            "tAtsNm": name,
            "cnctrRate": str(rate),
        }
        for day, rate in enumerate(rates, start=2)
    ]


async def test_two_places_of_one_name_do_not_fail_the_district(
    hub: type[_Hub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fetchers, "_PAGE_SIZE", 4)
    hub.rows = {
        "ldongCode2": [{"lDongRegnCd": "51", "lDongSignguCd": "130"}],
        "tatsCnctrRatedList": [
            *_forecast_rows("가나공원", 10, 20, 30),
            *_forecast_rows("가나공원", 40, 20, 60),
            *_forecast_rows("다라호수", 70, 80, 90),
        ],
    }
    batch = await fetchers.fetch_supplement_concentration(_SETTINGS, previous={})
    assert (batch.is_complete, batch.skipped) == (True, {})
    assert {item.title: (item.is_shared_name, len(item.payload)) for item in batch.items} == {
        "가나공원": (True, 0),
        "다라호수": (False, 1),
    }


async def test_forecast_rows_that_slide_are_still_noticed(
    hub: type[_Hub], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fetchers, "_PAGE_SIZE", 4)
    first, second = _forecast_rows("가나공원", 10, 20, 30), _forecast_rows("다라호수", 70, 80, 90)
    hub.rows = {
        "ldongCode2": [{"lDongRegnCd": "51", "lDongSignguCd": "130"}],
        "tatsCnctrRatedList": [*first, second[0], second[0], second[1]],
    }
    batch = await fetchers.fetch_supplement_concentration(_SETTINGS, previous={})
    assert list(batch.skipped) == ["51130"]
    assert batch.items == []


@pytest.mark.parametrize("blank", [2, 3])
async def test_blank_page_of_a_list_is_not_its_end(
    hub: type[_Hub], monkeypatch: pytest.MonkeyPatch, blank: int
) -> None:
    """본문이 빈 쪽은 "총 0건"으로 온다."""
    monkeypatch.setattr(fetchers, "_PAGE_SIZE", 2)
    hub.rows = {"barrierFreeList2": [_place(str(n)) for n in range(5)]}
    hub.blank = {("barrierFreeList2", blank)}
    with pytest.raises(fetchers.SupplementSourceIncomplete, match="선언 0건"):
        await fetchers.fetch_supplement_barrier_free(_SETTINGS, known_ids=(), previous={})


async def test_blank_detail_is_asked_again(hub: type[_Hub]) -> None:
    def detail(params: dict[str, Any]) -> list[dict[str, str]]:
        return [] if params["contentId"] == "0" else [{"parking": "1"}]

    batch = await _barrier_free(hub, 3, detail)
    assert batch.items[0].payload == {}
    assert list(batch.skipped) == ["0"]


@pytest.mark.parametrize(("day", "is_missing"), [(5, True), (1, False)])
async def test_blank_district_keeps_forecasts_that_are_still_ahead(
    hub: type[_Hub], day: int, is_missing: bool
) -> None:
    def forecast(params: dict[str, Any]) -> list[dict[str, str]]:
        return _forecast_rows("가나공원", 10) if params["signguCd"] == "51130" else []

    hub.rows = {
        "ldongCode2": [
            {"lDongRegnCd": "51", "lDongSignguCd": "130"},
            {"lDongRegnCd": "51", "lDongSignguCd": "150"},
        ],
        "tatsCnctrRatedList": forecast,
    }
    stored = {"51150:다라호수": {"forecast": [{"date": f"2027-01-{day:02d}", "rate": 1.0}]}}
    batch = await fetchers.fetch_supplement_concentration(_SETTINGS, previous=stored, today=_DAY)
    assert list(batch.skipped) == (["51150"] if is_missing else [])
    assert batch.is_complete is not is_missing


async def test_one_silent_district_never_holds_back_the_others(hub: type[_Hub]) -> None:
    _districts(hub, 30, lambda code: code != "51103")
    for day in range(3):
        batch = await fetchers.fetch_supplement_concentration(
            _NO_RETRY, previous={}, today=_DAY + timedelta(days=day)
        )
        assert len(batch.items) == 29
        assert list(batch.skipped) == ["51103"]
        assert (batch.is_complete, batch.stopped, batch.failure) == (False, None, None)


async def test_neighbouring_silent_districts_do_not_block_the_same_rest_every_day(
    hub: type[_Hub],
) -> None:
    dead = {"51103", "51104", "51105"}
    _districts(hub, 30, lambda code: code not in dead)
    seen: set[str] = set()
    for day in range(3):
        batch = await fetchers.fetch_supplement_concentration(
            _NO_RETRY, previous={}, today=_DAY + timedelta(days=day)
        )
        seen |= {item.title for item in batch.items}
    assert len(seen) == 27


async def test_outage_in_the_middle_saves_then_fails(hub: type[_Hub], settings: Any) -> None:
    left = iter([True] * 5)
    _districts(hub, 30, lambda _code: next(left, False))
    batch = await fetchers.fetch_supplement_concentration(_NO_RETRY, previous={})
    assert (len(batch.items), len(batch.skipped)) == (5, fetchers.OUTAGE_STREAK)
    assert batch.stopped is not None
    client = _Client()
    with pytest.raises(Failure, match="받은 5건은 저장했다"):
        await _run(client, "visitkorea_concentration", batch)
    assert client.complete == [False]


async def test_time_limit_saves_what_arrived(
    hub: type[_Hub], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 앞서 한 곳이 답하지 않았어도 멈춘 까닭은 시간이다.
    _districts(hub, 30, lambda code: code != "51100")
    monkeypatch.setattr(fetchers, "_daily_order", lambda values, *_: sorted(values))
    now = iter(range(0, 100_000, 600))
    monkeypatch.setattr(fetchers, "time", SimpleNamespace(monotonic=lambda: next(now)))
    batch = await fetchers.fetch_supplement_concentration(_NO_RETRY, previous={})
    assert (len(batch.items), list(batch.skipped)) == (3, ["51100"])
    assert batch.stopped == "받을 시간이 다 됐다"
    assert str(batch.failure) == "받을 시간이 다 됐다"


async def test_incomplete_list_raises(hub: type[_Hub], monkeypatch: pytest.MonkeyPatch) -> None:
    async def short(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(items=(), total_count=5, raw={"totalCount": "5"})

    monkeypatch.setattr(hub, "call", short)
    with pytest.raises(fetchers.SupplementSourceIncomplete):
        await fetchers.fetch_supplement_concentration(_SETTINGS, previous={})


def _enckc(
    monkeypatch: pytest.MonkeyPatch,
    *,
    total: int,
    pages: int = 2,
    silent: int | None = None,
    blank: Collection[int] = (),
) -> None:
    def article(eid: str) -> SimpleNamespace:
        return SimpleNamespace(
            eid=eid,
            url=f"https://encykorea.aks.ac.kr/Article/{eid}",
            headword="가나사",
            field="종교",
            primary_type="유적/건물",
            era="고대",
            definition="경상북도 가나시에 있는 절.",
            summary="지어낸 요약",
            writer_info="집필자",
            last_modified_time="2026-09-18T11:05:44.07",
            article_aliases=[],
            article_attributes=[],
        )

    class Articles:
        async def list(self, *, page: int, page_size: int) -> Any:
            if page == silent:
                raise TimeoutError("지어낸 시간 초과")
            if page in blank:
                return SimpleNamespace(items=[], total_count=0, total_page=0)
            return SimpleNamespace(
                items=[article(f"E{page}")], total_count=total, total_page=pages
            )

    class Client:
        def __init__(self, key: str, **_: Any) -> None:
            assert key == "article-key"
            self.articles = Articles()

        async def __aenter__(self) -> Client:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

    module = ModuleType("enckc")
    module.__dict__["EnckcClient"] = Client
    monkeypatch.setitem(sys.modules, "enckc", module)


async def test_encyclopedia_reads_the_whole_list_or_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    _enckc(monkeypatch, total=2)
    with counting_upstream_requests():
        batch = await fetchers.fetch_supplement_encyclopedia(_SETTINGS)
    assert [item.source_key for item in batch.items] == ["E1", "E2"]
    assert batch.is_complete
    # 덜 받은 목록은 받은 항목만 바꾸고 실패로 끝낸다.
    _enckc(monkeypatch, total=3)
    batch = await fetchers.fetch_supplement_encyclopedia(_SETTINGS)
    assert not batch.is_complete
    assert isinstance(batch.failure, fetchers.SupplementSourceIncomplete)


@pytest.mark.parametrize("silent", [1, 2])
async def test_a_silent_encyclopedia_page_does_not_block_the_rest(
    monkeypatch: pytest.MonkeyPatch, silent: int
) -> None:
    _enckc(monkeypatch, total=4, pages=4, silent=silent)
    batch = await fetchers.fetch_supplement_encyclopedia(_NO_RETRY)
    assert len(batch.items) == 3
    assert list(batch.skipped) == [f"{silent}쪽"]
    assert not batch.is_complete
    assert isinstance(batch.failure, fetchers.SupplementSourceIncomplete)


@pytest.mark.parametrize("blank", [1, 3, 5])
async def test_a_blank_encyclopedia_page_is_not_the_end(
    monkeypatch: pytest.MonkeyPatch, blank: int
) -> None:
    """본문이 빈 쪽을 라이브러리는 "총 0건"으로 돌려준다."""
    _enckc(monkeypatch, total=5, pages=5, blank={blank})
    batch = await fetchers.fetch_supplement_encyclopedia(_SETTINGS)
    assert len(batch.items) == 4
    assert list(batch.skipped) == [f"{blank}쪽"]
    assert not batch.is_complete
    assert isinstance(batch.failure, fetchers.SupplementSourceIncomplete)


async def test_mostly_blank_encyclopedia_is_never_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enckc(monkeypatch, total=100, pages=100, blank=range(6, 96))
    batch = await fetchers.fetch_supplement_encyclopedia(_SETTINGS)
    assert not batch.is_complete
    assert batch.failure is not None
    _enckc(monkeypatch, total=100, pages=100, blank=range(1, 101))
    with pytest.raises(fetchers.SupplementManySkipped):
        await fetchers.fetch_supplement_encyclopedia(_SETTINGS)
