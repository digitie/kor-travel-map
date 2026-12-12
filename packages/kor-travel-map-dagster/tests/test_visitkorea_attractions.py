"""TourAPI 관광지 fetcher·상세 예산 asset 경로(#1459).

fetcher 테스트는 provider 라이브러리 대신 ``visitkorea`` 모듈 대역을 심는다 — fetcher가 호출
시점에 ``importlib.import_module("visitkorea")``를 하므로 그 대역이 쓰인다. 대역 메서드의 이름·
인자는 실물(``visitkorea/client.py``: ``area_based_list(*, content_type_id, arrange, page_no,
num_of_rows)``, ``detail_common(content_id)``, ``aclose()``)과 같다. asset 테스트는 실물
``TourItem``으로 돈다(frozen pydantic — ``model_copy`` 경로를 그대로 탄다).
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import DagsterInstance, Failure
from kortravelmap.dto import Address, Coordinate
from kortravelmap.providers.visitkorea_attractions import (
    VisitKoreaAttractionItem,
    tourapi_attractions_to_bundles,
)
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import assets
from kortravelmap.dagster.provider_fetchers import (
    ProviderCredentialMissing,
    VisitKoreaAttractionSnapshotIncomplete,
    fetch_visitkorea_attraction_details,
    fetch_visitkorea_tourist_attractions,
)
from kortravelmap.dagster.upstream_requests import counting_upstream_requests

KST = timezone(timedelta(hours=9))
_SETTINGS = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))


class _Page:
    def __init__(self, items: list[Any], total: int, raw: object) -> None:
        self.items = tuple(items)
        self.total_count = total
        self.raw = raw


class _ProviderError(Exception):
    def __init__(self, failure_kind: str) -> None:
        super().__init__(failure_kind)
        self.failure_kind = failure_kind


class _FakeClient:
    instances: list[_FakeClient] = []
    pages: dict[tuple[str | None, int], list[Any]] = {}
    totals: dict[str | None, Any] = {}
    detail_errors: dict[str, str] = {}
    missing_total: frozenset[str] = frozenset()

    def __init__(self, service_key: str | None = None, **_: Any) -> None:
        self.service_key = service_key
        self.closed = False
        self.list_calls: list[dict[str, Any]] = []
        self.detail_calls: list[str] = []
        _FakeClient.instances.append(self)

    async def area_based_list(
        self,
        *,
        content_type_id: str | None = None,
        arrange: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> _Page:
        self.list_calls.append(
            {
                "content_type_id": content_type_id,
                "arrange": arrange,
                "page_no": page_no,
                "num_of_rows": num_of_rows,
            }
        )
        cls = type(self)
        total = cls.totals.get(content_type_id, 0)
        if isinstance(total, dict):
            total = total.get(page_no, max(total.values()))
        rows = cls.pages.get((content_type_id, page_no), [])
        raw: dict[str, Any] = {"type": content_type_id, "page": page_no}
        if content_type_id not in cls.missing_total:
            raw["totalCount"] = total
        return _Page(rows, total, raw=raw)

    async def detail_common(
        self, content_id: str, *, page_no: int = 1, num_of_rows: int = 10
    ) -> Any:
        self.detail_calls.append(content_id)
        kind = type(self).detail_errors.get(content_id)
        if kind is not None:
            raise _ProviderError(kind)
        return SimpleNamespace(overview=f"설명 {content_id}", homepage=None)

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> type[_FakeClient]:
    _FakeClient.instances = []
    _FakeClient.pages = {}
    _FakeClient.totals = {}
    _FakeClient.detail_errors = {}
    _FakeClient.missing_total = frozenset()
    module = ModuleType("visitkorea")
    module.__dict__["KrTourApiClient"] = _FakeClient
    monkeypatch.setitem(sys.modules, "visitkorea", module)
    return _FakeClient


def _rows(*ids: str) -> list[Any]:
    return [SimpleNamespace(content_id=content_id) for content_id in ids]


async def _drain() -> list[Any]:
    return [record async for record in fetch_visitkorea_tourist_attractions(_SETTINGS)]


async def test_missing_credential_is_refused() -> None:
    settings = KorTravelMapSettings(data_go_kr_service_key=None)
    with pytest.raises(ProviderCredentialMissing):
        await fetch_visitkorea_tourist_attractions(settings).__anext__()
    with pytest.raises(ProviderCredentialMissing):
        await fetch_visitkorea_attraction_details(settings, ["1"])


async def test_the_list_walks_every_page_of_each_content_type_and_closes(
    fake: type[_FakeClient],
) -> None:
    fake.pages = {
        ("12", 1): _rows(*(str(n) for n in range(1000))),
        ("12", 2): _rows("x1", "x2"),
        ("14", 1): _rows("c1"),
        ("28", 1): _rows("l1", "l2"),
    }
    fake.totals = {"12": 1002, "14": 1, "28": 2}

    with counting_upstream_requests() as counter:
        records = await _drain()

    assert len(records) == 1005
    (client,) = fake.instances
    assert client.service_key == "service-key"
    assert client.closed is True
    # 관광지(12)·문화시설(14)·레포츠(28) — #1459 수용 예시가 14·28에 있다.
    assert [(c["content_type_id"], c["page_no"]) for c in client.list_calls] == [
        ("12", 1),
        ("12", 2),
        ("14", 1),
        ("28", 1),
    ]
    # 수정일순은 순회 중 수정된 행을 다른 페이지로 옮긴다 — 생성일순이어야 한다.
    assert {call["arrange"] for call in client.list_calls} == {"D"}
    assert {call["num_of_rows"] for call in client.list_calls} == {1000}
    assert counter[0] == 4


async def test_a_short_list_fails_before_retiring_anything(fake: type[_FakeClient]) -> None:
    # 2페이지가 비어 오면 1,000건 밖의 관광지가 전부 은퇴한다 — 선언보다 적으면 실패.
    fake.pages = {("12", 1): _rows(*(str(n) for n in range(1000)))}
    fake.totals = {"12": 1500}

    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match="1500건 중 고유 1000건"):
        await _drain()
    assert fake.instances[0].closed is True


async def test_a_list_that_changes_during_the_walk_fails(fake: type[_FakeClient]) -> None:
    # 삭제 하나와 등록 하나가 겹치면 개수는 맞아도 경계 행 하나가 빠질 수 있다.
    first = _rows(*(str(n) for n in range(1000)))
    fake.pages = {("12", 1): first, ("12", 2): _rows("new")}
    fake.totals = {"12": {1: 1001, 2: 1002}}

    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match="바뀌었다"):
        await _drain()


async def test_a_row_repeated_across_pages_is_not_counted_twice(
    fake: type[_FakeClient],
) -> None:
    first = _rows(*(str(n) for n in range(1000)))
    fake.pages = {("12", 1): first, ("12", 2): [first[-1]]}
    fake.totals = {"12": 1001}

    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match="고유 1000건"):
        await _drain()


async def test_a_row_without_content_id_counts_toward_the_declared_total(
    fake: type[_FakeClient],
) -> None:
    # 2026-12-12 n150 실측: 관광지(12) 선언 12,656건을 다 받았는데 그중 1행의 contentid가 비었다.
    # 종전에는 고유 contentid만 세어 "12,656건 중 12,655건"으로 7일 연속 실패했다.
    fake.pages = {
        ("12", 1): [*_rows(*(str(n) for n in range(999))), SimpleNamespace(content_id="")],
        ("14", 1): _rows("c1"),
        ("28", 1): _rows("l1"),
    }
    fake.totals = {"12": 1000, "14": 1, "28": 1}

    records = await _drain()

    assert len(records) == 1002  # contentid 없는 행도 그대로 넘긴다 — 변환이 건너뛴다


async def test_a_row_without_content_id_does_not_hide_a_short_list(
    fake: type[_FakeClient],
) -> None:
    rows = [*_rows(*(str(n) for n in range(998))), SimpleNamespace(content_id="")]
    fake.pages = {("12", 1): rows}
    fake.totals = {"12": 1000}

    expected = r"고유 998건\(contentid 없는 행 1건\)"
    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match=expected):
        await _drain()


async def test_a_repeated_row_without_content_id_is_counted_once(
    fake: type[_FakeClient],
) -> None:
    # 불안정한 페이지 경계에서 같은 id 없는 행이 두 번 와도 빠진 진짜 행을 가리지 않는다(#1644).
    idless = SimpleNamespace(
        content_id="", title="제주베니스랜드", addr1="제주", map_x=126.3, map_y=33.4
    )
    rows = [*_rows(*(str(n) for n in range(998))), idless, idless]
    fake.pages = {("12", 1): rows}
    fake.totals = {"12": 1000}

    expected = r"고유 998건\(contentid 없는 행 1건\)"
    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match=expected):
        await _drain()


async def test_a_list_padded_with_rows_without_content_id_fails(fake: type[_FakeClient]) -> None:
    padding = [SimpleNamespace(content_id=" ", title=f"이름{n}") for n in range(11)]
    fake.pages = {("12", 1): [*_rows(*(str(n) for n in range(989))), *padding]}
    fake.totals = {"12": 1000}

    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match="contentid 없는 행이 11건"):
        await _drain()


async def test_a_short_culture_list_fails_the_whole_snapshot(fake: type[_FakeClient]) -> None:
    # 한 타입이라도 짧으면 은퇴 적재 전에 멈춘다 — 셋이 한 snapshot이다.
    fake.pages = {("12", 1): _rows("a"), ("14", 1): _rows("c1"), ("28", 1): _rows("l1")}
    fake.totals = {"12": 1, "14": 5, "28": 1}

    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match="contentTypeId 14"):
        await _drain()


@pytest.mark.parametrize("empty_type", ["12", "14", "28"])
async def test_an_empty_type_list_fails_instead_of_retiring_the_type(
    fake: type[_FakeClient], empty_type: str
) -> None:
    # 원천은 resultCode 03을 빈 페이지(totalCount 0)로 준다 — 다른 두 타입이 멀쩡해도 그 타입
    # 전체가 은퇴하면 안 된다.
    fake.pages = {
        (ct, 1): _rows(f"{ct}-a") for ct in ("12", "14", "28") if ct != empty_type
    }
    fake.totals = {ct: (0 if ct == empty_type else 1) for ct in ("12", "14", "28")}

    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match="목록이 비었다"):
        await _drain()


async def test_a_list_without_total_count_fails(fake: type[_FakeClient]) -> None:
    # totalCount가 없으면 provider가 받은 행 수로 채워 "1,000건 중 1,000건"이 된다.
    fake.pages = {("12", 1): _rows("a"), ("14", 1): _rows("b"), ("28", 1): _rows("c")}
    fake.totals = {"12": 1, "14": 1, "28": 1}
    fake.missing_total = frozenset({"28"})

    with pytest.raises(VisitKoreaAttractionSnapshotIncomplete, match="totalCount가 없다"):
        await _drain()


async def test_details_are_fetched_counted_and_closed(fake: type[_FakeClient]) -> None:
    with counting_upstream_requests() as counter:
        details = await fetch_visitkorea_attraction_details(_SETTINGS, ["1", "2"])

    assert details == {"1": ("설명 1", ""), "2": ("설명 2", "")}
    assert counter[0] == 2
    assert fake.instances[0].closed is True


async def test_details_stop_at_the_daily_limit(fake: type[_FakeClient]) -> None:
    fake.detail_errors = {"2": "rate_limit"}
    reserved: list[None] = []

    details = await fetch_visitkorea_attraction_details(
        _SETTINGS, ["1", "2", "3"], before_call=lambda: reserved.append(None)
    )

    assert details == {"1": ("설명 1", "")}
    assert fake.instances[0].detail_calls == ["1", "2"]  # 한도 뒤로는 부르지 않는다
    # 실제로 보낸 두 건만 예약한다(한도 응답도 보낸 호출이다) — 부르지 않은 "3"은 남긴다.
    assert len(reserved) == 2


async def test_ledger_hook_failure_stops_details_and_keeps_received(
    fake: type[_FakeClient],
) -> None:
    calls = 0

    def _hook() -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("kvs down")

    details = await fetch_visitkorea_attraction_details(
        _SETTINGS, ["1", "2", "3"], before_call=_hook
    )

    assert details == {"1": ("설명 1", "")}  # 받은 것은 지킨다
    assert fake.instances[0].detail_calls == ["1"]  # 예약 실패 뒤로는 부르지 않는다


async def test_no_detail_upstream_is_stored_as_received_empty(fake: type[_FakeClient]) -> None:
    # 원천에 상세가 없다는 답은 "받았다"로 남겨야 매 run 예산을 다시 쓰지 않는다.
    fake.detail_errors = {"2": "no_data", "3": "server"}

    details = await fetch_visitkorea_attraction_details(_SETTINGS, ["1", "2", "3", "4"])

    assert details == {"1": ("설명 1", ""), "2": ("", ""), "4": ("설명 4", "")}


async def test_details_with_no_ids_open_no_client(fake: type[_FakeClient]) -> None:
    assert await fetch_visitkorea_attraction_details(_SETTINGS, []) == {}
    assert fake.instances == []


# -- asset: 실물 TourItem으로 저장 상세 재사용·예산·재시도 ------------------------------------

_T = datetime(2026, 11, 1, 9, 0, tzinfo=KST)


def _tour_item(content_id: str, **fields: Any) -> Any:
    visitkorea = pytest.importorskip("visitkorea")
    base: dict[str, Any] = {
        name: None for name in visitkorea.TourItem.model_fields if name != "raw"
    }
    base.update(
        content_id=content_id,
        content_type_id="12",
        title=f"관광지 {content_id}",
        map_x=129.03,
        map_y=35.10,
        modified_time=_T,
        raw={"contentid": content_id},
    )
    base.update(fields)
    return visitkorea.TourItem.model_validate(base)


def test_the_real_tour_item_satisfies_the_protocol() -> None:
    assert isinstance(_tour_item("1"), VisitKoreaAttractionItem)


class _StoredClient:
    def __init__(self, stored: list[Any]) -> None:
        self.stored = stored
        self.reads: list[dict[str, str]] = []

    async def read_current_source_records(self, **kwargs: str) -> tuple[list[Any], int]:
        self.reads.append(kwargs)
        return self.stored, len(self.stored)


def _context(client: object, *, retry_number: int = 0, ledger: bool = True) -> Any:
    # 상세 호출 장부(ADR-126)는 실제 ephemeral Dagster instance KV다 — 대역이 실물에 없는 API
    # 이름(``kvs_get``)을 가져 prod 회귀를 숨긴 적이 있다(2026-11-29).
    return SimpleNamespace(
        resources=SimpleNamespace(kor_travel_map_client=client),
        log=SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None),
        retry_number=retry_number,
        instance=DagsterInstance.ephemeral() if ledger else None,
    )


@pytest.fixture
def requested(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    async def _details(
        settings: Any, content_ids: Any, *, before_call: Any = None
    ) -> dict[str, tuple[str, str]]:
        del settings
        for _ in content_ids:
            if before_call is not None:
                before_call()  # 실물처럼 호출 직전마다 장부에 한 건
        seen.extend(content_ids)
        return {cid: (f"새 설명 {cid}", "") for cid in content_ids}

    monkeypatch.setattr(assets, "fetch_visitkorea_attraction_details", _details)
    return seen


async def test_attach_reuses_stored_detail_and_fetches_the_rest_within_budget(
    monkeypatch: pytest.MonkeyPatch, requested: list[str]
) -> None:
    monkeypatch.setattr(assets, "VISITKOREA_ATTRACTION_DETAIL_BUDGET", 2)
    stored = [
        SimpleNamespace(
            source_entity_id="a",
            raw_data={"modified_time": _T.isoformat(), "overview": "저장 설명", "homepage": ""},
        )
    ]
    client = _StoredClient(stored)
    records = [_tour_item(cid) for cid in ("a", "b", "c", "d")]

    attached = await assets._attach_attraction_details(_context(client), records)

    assert client.reads == [
        {"provider": "python-visitkorea-api", "dataset_key": "visitkorea_tourist_attractions"}
    ]
    assert requested == ["b", "c"]
    assert [(r.content_id, r.overview) for r in attached] == [
        ("a", "저장 설명"),
        ("b", "새 설명 b"),
        ("c", "새 설명 c"),
        ("d", None),  # 예산 밖 — 다음 run이 받는다
    ]


async def test_a_retried_step_does_not_spend_the_detail_budget_again(
    requested: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _StoredClient([])
    records = [_tour_item("a"), _tour_item("b")]
    ledger_opens: list[object] = []
    real_of = assets._DetailCallLedger.of

    def _spy(context: Any) -> Any:
        ledger_opens.append(context)
        return real_of(context)

    monkeypatch.setattr(assets._DetailCallLedger, "of", _spy)
    context = _context(client, retry_number=1)

    attached = await assets._attach_attraction_details(context, records)

    assert requested == []
    assert [r.overview for r in attached] == [None, None]
    assert ledger_opens == []  # 예산 0이면 장부를 읽지도 않는다(리뷰 권장)


async def test_common_ledger_counts_each_call_not_the_whole_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 상세가 연속 실패로 멈추면 부르지 않은 몫은 장부에 남지 않는다(2026-11-29 prod 회귀 —
    # 계획 전체를 run 시작 때 예약해 하루 예산을 태웠다).
    async def _stops_after_one(
        settings: Any, content_ids: Any, *, before_call: Any = None
    ) -> dict[str, tuple[str, str]]:
        del settings, content_ids
        assert before_call is not None
        before_call()  # 한 건만 보내고 멈춘다
        return {}

    monkeypatch.setattr(assets, "fetch_visitkorea_attraction_details", _stops_after_one)
    monkeypatch.setattr(assets, "VISITKOREA_ATTRACTION_DETAIL_BUDGET", 3)
    context = _context(_StoredClient([]))
    records = [_tour_item(cid) for cid in ("a", "b", "c")]

    await assets._attach_attraction_details(context, records)

    ledger = assets._DetailCallLedger.of(context)
    assert ledger is not None
    assert ledger.used("common") == 1


# -- 역지오코딩 결손 상한(drop 모드가 은퇴로 번지지 않게) --------------------------------------


async def _bundles(count: int, *, unresolved: int) -> list[Any]:
    async def _reverse(coord: Coordinate) -> Address | None:
        del coord
        return None

    async def _resolved(coord: Coordinate) -> Address:
        del coord
        return Address(bjd_code="2611010100", sigungu_code="26110", sido_code="26")

    items = [_tour_item(str(n)) for n in range(count)]
    good = await tourapi_attractions_to_bundles(
        items[unresolved:], fetched_at=_T, reverse_geocoder=_resolved
    )
    bad = await tourapi_attractions_to_bundles(
        items[:unresolved], fetched_at=_T, reverse_geocoder=_reverse
    )
    return [*bad, *good]


async def test_a_few_unresolved_rows_are_tolerated() -> None:
    assets._ensure_geo_resolved_enough(await _bundles(40, unresolved=30))


async def test_a_geo_outage_stops_before_retiring() -> None:
    with pytest.raises(Failure, match="법정동을 못 받았다"):
        assets._ensure_geo_resolved_enough(await _bundles(40, unresolved=31))
