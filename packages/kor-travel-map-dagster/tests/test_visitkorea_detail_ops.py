"""TourAPI 상세 op(소개·이미지·무장애) fetcher·asset 경로(ADR-126).

fetcher 테스트는 ``visitkorea`` 모듈 대역을 심는다. 대역 메서드 이름·인자는 실물과 같다
(``visitkorea/client.py``: ``detail_intro(content_id, content_type_id)``,
``detail_images(content_id, *, num_of_rows)``;
``visitkorea/hub.py``: ``TourApiHubClient.call(service, operation, params)``).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import DagsterInstance
from kortravelmap.providers.visitkorea_attractions import (
    TOURAPI_DETAIL_RAW_KEY,
    TourApiDetailRequest,
)
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import assets
from kortravelmap.dagster.provider_fetchers import fetch_visitkorea_detail_ops
from kortravelmap.dagster.upstream_requests import counting_upstream_requests

KST = timezone(timedelta(hours=9))
_SETTINGS = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))


class _ProviderError(Exception):
    def __init__(self, failure_kind: str) -> None:
        super().__init__(failure_kind)
        self.failure_kind = failure_kind


def _page(*rows: dict[str, Any]) -> Any:
    return SimpleNamespace(items=tuple(SimpleNamespace(raw=row) for row in rows))


class _FakeClient:
    instances: list[_FakeClient] = []
    errors: dict[tuple[str, str], str] = {}

    def __init__(self, service_key: str | None = None, **_: Any) -> None:
        self.service_key = service_key
        self.closed = False
        self.calls: list[tuple[str, str]] = []
        type(self).instances.append(self)

    def _maybe_fail(self, op: str, content_id: str) -> None:
        self.calls.append((op, content_id))
        kind = type(self).errors.get((op, content_id))
        if kind is not None:
            raise _ProviderError(kind)

    async def detail_intro(self, content_id: str, content_type_id: str) -> Any:
        self._maybe_fail("intro", content_id)
        return _page(
            {
                "contentid": content_id,
                "contenttypeid": content_type_id,
                "usetime": f"상시 {content_id}",
                "restdate": "",
                "unrelated": "x",
            }
        )

    async def detail_images(self, content_id: str, *, num_of_rows: int = 10) -> Any:
        self._maybe_fail("images", content_id)
        assert num_of_rows == 20
        return _page(
            {"originimgurl": "http://tong.visitkorea.or.kr/a.jpg", "cpyrhtDivCd": "Type1"}
        )


    async def aclose(self) -> None:
        self.closed = True


class _FakeHub(_FakeClient):
    instances: list[_FakeClient] = []

    async def call(self, service: str, operation: str, params: dict[str, Any]) -> Any:
        assert (service, operation) == ("with", "detailWithTour2")
        self._maybe_fail("accessibility", params["contentId"])
        return SimpleNamespace(items=({"wheelchair": "대여 가능", "contentid": "x"},))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> type[_FakeClient]:
    _FakeClient.instances = []
    _FakeHub.instances = []
    _FakeClient.errors = {}
    module = ModuleType("visitkorea")
    module.__dict__["KrTourApiClient"] = _FakeClient
    module.__dict__["TourApiHubClient"] = _FakeHub
    monkeypatch.setitem(sys.modules, "visitkorea", module)
    return _FakeClient


def _req(*ids: str) -> tuple[TourApiDetailRequest, ...]:
    return tuple(TourApiDetailRequest(content_id=cid, content_type_id="12") for cid in ids)


async def test_each_op_keeps_only_known_fields_and_closes(fake: type[_FakeClient]) -> None:
    with counting_upstream_requests() as counter:
        result = await fetch_visitkorea_detail_ops(
            _SETTINGS,
            {
                "intro": _req("1"),
                "images": _req("1"),
                "accessibility": _req("1"),
            },
        )
    assert result == {
        "intro": {"1": {"usetime": "상시 1"}},
        "images": {
            "1": [{"originimgurl": "http://tong.visitkorea.or.kr/a.jpg", "cpyrhtDivCd": "Type1"}]
        },
        "accessibility": {"1": {"wheelchair": "대여 가능"}},
    }
    assert counter[0] == 3
    assert all(client.closed for client in [*_FakeClient.instances, *_FakeHub.instances])


async def test_a_quota_stop_on_one_op_does_not_stop_the_others(fake: type[_FakeClient]) -> None:
    fake.errors = {("intro", "2"): "rate_limit", ("images", "2"): "no_data"}
    result = await fetch_visitkorea_detail_ops(
        _SETTINGS, {"intro": _req("1", "2", "3"), "images": _req("1", "2", "3")}
    )
    assert set(result["intro"]) == {"1"}  # 한도 뒤로는 부르지 않는다
    assert result["images"]["2"] == []  # 원천에 없음 = 받은 빈 값
    assert set(result["images"]) == {"1", "2", "3"}
    intro_calls = [c for c in _FakeClient.instances[0].calls if c[0] == "intro"]
    assert intro_calls == [("intro", "1"), ("intro", "2")]


async def test_before_call_counts_only_calls_actually_sent(fake: type[_FakeClient]) -> None:
    # 실패한 호출은 쿼터를 썼으니 센다. 연속 실패로 멈춘 뒤의 항목은 부르지 않으니 세지 않는다.
    ids = [str(n) for n in range(30)]
    fake.errors = {("images", cid): "request" for cid in ids}
    fake.errors[("intro", "2")] = "rate_limit"
    sent: list[str] = []

    result = await fetch_visitkorea_detail_ops(
        _SETTINGS,
        {"intro": _req("1", "2", "3"), "images": _req(*ids)},
        before_call=sent.append,
    )

    assert result == {"intro": {"1": {"usetime": "상시 1"}}, "images": {}}
    assert sent.count("intro") == 2  # 한도 응답까지 두 건 — "3"은 부르지 않았다
    assert sent.count("images") == 20  # 연속 20회 실패로 멈췄다 — 나머지 10건은 예약 안 함
    assert len([c for c in _FakeClient.instances[0].calls if c[0] == "images"]) == 20


async def test_ledger_hook_failure_stops_the_op_and_keeps_what_was_received(
    fake: type[_FakeClient],
) -> None:
    # 장부(KV) 쓰기가 깨지면 한도를 지킬 수 없다 — 더 부르지 않되 이미 받은 상세는 버리지 않는다.
    hook_calls: list[str] = []

    def _hook(op: str) -> None:
        hook_calls.append(op)
        if op == "intro" and hook_calls.count("intro") == 2:
            raise RuntimeError("kvs down")

    result = await fetch_visitkorea_detail_ops(
        _SETTINGS, {"intro": _req("1", "2", "3"), "images": _req("1")}, before_call=_hook
    )

    assert result["intro"] == {"1": {"usetime": "상시 1"}}  # 첫 건은 남는다
    intro_calls = [c for c in _FakeClient.instances[0].calls if c[0] == "intro"]
    assert intro_calls == [("intro", "1")]  # 예약 실패 뒤로는 부르지 않는다
    assert set(result["images"]) == {"1"}  # 다른 op은 제 장부 예약이 되면 계속한다


async def test_no_requests_open_no_client(fake: type[_FakeClient]) -> None:
    assert await fetch_visitkorea_detail_ops(_SETTINGS, {"intro": ()}) == {}
    assert fake.instances == []


# -- asset ------------------------------------------------------------------

_T = datetime(2026, 11, 1, 9, 0, tzinfo=KST)


def _tour_item(content_id: str) -> Any:
    visitkorea = pytest.importorskip("visitkorea")
    base: dict[str, Any] = {
        name: None for name in visitkorea.TourItem.model_fields if name != "raw"
    }
    base.update(
        content_id=content_id,
        content_type_id="12",
        title=f"관광지 {content_id}",
        modified_time=_T,
        raw={},
    )
    return visitkorea.TourItem.model_validate(base)


class _Client:
    def __init__(self, stored: list[Any], scores: dict[str, int] | None = None) -> None:
        self.stored = stored
        self.scores = scores
        self.score_reads = 0

    async def read_current_source_records(self, **_: str) -> tuple[list[Any], int]:
        return self.stored, len(self.stored)

    async def read_detail_priority_scores(self, **_: str) -> dict[str, int]:
        self.score_reads += 1
        if self.scores is None:
            raise PermissionError("no grant")
        return self.scores


def _ledger_values(instance: DagsterInstance) -> dict[str, str]:
    """실제 instance KV에 남은 그날 장부 값(op → 예약 수)."""
    day = datetime.now(KST).date().isoformat()
    keys = {f"{assets._DETAIL_LEDGER_PREFIX}/{op}/{day}" for op in assets.TOURAPI_DETAIL_OPS}
    stored = instance.daemon_cursor_storage.get_cursor_values(keys)
    return {key.split("/")[-2]: value for key, value in stored.items()}


def _context(
    client: object,
    *,
    retry_number: int = 0,
    instance: DagsterInstance | None = None,
    ledger: bool = True,
) -> Any:
    # 장부는 대역이 아니라 실제 ephemeral Dagster instance다 — 가짜 KV가 실물에 없는 API 이름을
    # 가져 회귀를 숨긴 적이 있다(2026-11-29, ``kvs_get``).
    warnings: list[str] = []
    if ledger and instance is None:
        instance = DagsterInstance.ephemeral()
    return SimpleNamespace(
        resources=SimpleNamespace(kor_travel_map_client=client),
        log=SimpleNamespace(info=lambda *_a, **_k: None, warning=warnings.append),
        retry_number=retry_number,
        warnings=warnings,
        instance=instance if ledger else None,
    )


MEMBERS: dict[str, frozenset[str] | None] = {}
#: 서비스 목록을 물은 형제 서비스 이름(순서대로).
ASKED_SERVICES: list[str] = []
#: op → 그 op에서 실제로 보낸 뒤 멈출 호출 수(연속 실패·한도 응답 흉내). 없으면 전부 보낸다.
STOP_AFTER: dict[str, int] = {}


@pytest.fixture
def requested(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    seen: list[Any] = []

    async def _fetch(
        settings: Any, requests: Any, *, before_call: Any = None
    ) -> dict[str, dict[str, Any]]:
        del settings
        seen.append({op: [r.content_id for r in reqs] for op, reqs in requests.items()})
        result: dict[str, dict[str, Any]] = {}
        for op, reqs in requests.items():
            sent = reqs[: STOP_AFTER.get(op, len(reqs))]
            for _ in sent:
                if before_call is not None:
                    before_call(op)  # 실물처럼 호출 직전마다 장부에 한 건
            # 멈춘 op은 받은 것이 없다(실패한 호출도 예약은 남는다).
            result[op] = (
                {} if op in STOP_AFTER else {r.content_id: {"usetime": "새"} for r in sent}
            )
        return result

    async def _members(settings: Any, service: str) -> frozenset[str] | None:
        del settings
        ASKED_SERVICES.append(service)
        return MEMBERS.get(service)

    monkeypatch.setattr(assets, "fetch_visitkorea_detail_ops", _fetch)
    monkeypatch.setattr(assets, "fetch_visitkorea_service_members", _members)
    MEMBERS.clear()
    STOP_AFTER.clear()
    ASKED_SERVICES.clear()
    MEMBERS.update({"with": frozenset({"a", "b", "c"})})
    for name in ("INTRO", "IMAGE", "ACCESSIBILITY"):
        monkeypatch.setenv(f"KOR_TRAVEL_MAP_VISITKOREA_DETAIL_{name}_DAILY_BUDGET", "1")
    return seen


async def test_asset_prioritises_scored_rows_and_keeps_stored(requested: list[Any]) -> None:
    stored = [
        SimpleNamespace(
            source_entity_id="a",
            raw_data={
                TOURAPI_DETAIL_RAW_KEY: {
                    "intro": {"modified_time": _T.isoformat(), "data": {"usetime": "저장"}}
                }
            },
        )
    ]
    client = _Client(stored, scores={"c": 12})
    records = [_tour_item(cid) for cid in ("a", "b", "c")]

    details = await assets._tourapi_detail_ops(_context(client), records, replay=False)

    assert requested == [
        {"intro": ["c"], "images": ["c"], "accessibility": ["c"]}
    ]
    assert details["a"]["intro"]["data"] == {"usetime": "저장"}
    # 새로 받은 op에는 받은 KST 날짜가 붙는다(visitor_info.freshness). 저장 op은 그대로다.
    assert details["c"]["intro"] == {
        "modified_time": _T.isoformat(),
        "data": {"usetime": "새"},
        "fetched_on": datetime.now(timezone(timedelta(hours=9))).date().isoformat(),
    }
    assert "fetched_on" not in details["a"]["intro"]
    assert "b" not in details  # 예산 밖


async def test_replay_and_retry_fetch_nothing(requested: list[Any]) -> None:
    client = _Client([], scores={})
    records = [_tour_item("a")]
    assert await assets._tourapi_detail_ops(_context(client), records, replay=True) == {}
    assert await assets._tourapi_detail_ops(
        _context(client, retry_number=1), records, replay=False
    ) == {}
    assert requested == []
    assert client.score_reads == 0


async def test_unreadable_priority_falls_back_without_failing(requested: list[Any]) -> None:
    client = _Client([], scores=None)
    context = _context(client)
    details = await assets._tourapi_detail_ops(context, [_tour_item("a")], replay=False)
    assert set(details) == {"a"}
    assert any("우선순위" in warning for warning in context.warnings)


async def test_daily_ledger_caps_the_second_run_of_the_same_day(requested: list[Any]) -> None:
    instance = DagsterInstance.ephemeral()
    client = _Client([], scores={})
    records = [_tour_item(cid) for cid in ("a", "b")]
    await assets._tourapi_detail_ops(_context(client, instance=instance), records, replay=False)
    # 첫 run이 하루 상한(1)을 다 썼다 — 같은 날 재실행·큐 runner는 아무것도 받지 않는다.
    await assets._tourapi_detail_ops(_context(client, instance=instance), records, replay=False)
    assert requested == [{"intro": ["a"], "images": ["a"], "accessibility": ["a"]}]
    assert _ledger_values(instance) == dict.fromkeys(assets.TOURAPI_DETAIL_OPS, "1")


async def test_a_stopped_op_returns_its_unused_budget(
    requested: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 회귀(2026-11-29 prod run 201d7f7f): detailImage2가 연속 20회 실패로 멈췄는데 run 시작 때
    # 계획 900건을 한꺼번에 예약해 그날 예산을 다 태웠다. 이제 실제로 보낸 호출만 센다.
    for name in ("INTRO", "IMAGE"):
        monkeypatch.setenv(f"KOR_TRAVEL_MAP_VISITKOREA_DETAIL_{name}_DAILY_BUDGET", "3")
    STOP_AFTER["images"] = 1
    instance = DagsterInstance.ephemeral()
    client = _Client([], scores={})
    records = [_tour_item(cid) for cid in ("a", "b", "c")]

    await assets._tourapi_detail_ops(_context(client, instance=instance), records, replay=False)

    ledger = _ledger_values(instance)
    assert ledger["intro"] == "3"  # 다 보냈다
    assert ledger["images"] == "1"  # 1건 보내고 멈췄다 — 남은 2건은 예약되지 않는다
    # 같은 날 다음 run은 images의 남은 몫(2)을 다시 쓸 수 있다.
    STOP_AFTER.clear()
    await assets._tourapi_detail_ops(_context(client, instance=instance), records, replay=False)
    assert requested[-1]["images"] == ["a", "b"]
    assert requested[-1]["intro"] == []
    assert _ledger_values(instance)["images"] == "3"


async def test_member_list_failure_skips_only_that_op(requested: list[Any]) -> None:
    MEMBERS["with"] = None
    client = _Client([], scores={})
    context = _context(client)
    await assets._tourapi_detail_ops(context, [_tour_item("a"), _tour_item("b")], replay=False)
    assert requested == [{"intro": ["a"], "images": ["a"], "accessibility": []}]
    assert any("with 목록" in warning for warning in context.warnings)


async def test_pet_service_is_never_asked(
    requested: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 소유자 결정(2026-11-30): KorPetTourService2를 쓰지 않는다 — 활용신청 없이 매 run 403을 내던
    # 목록·상세를 부르지 않는다. 옛 env 예산이 남아 있어도 무시된다.
    monkeypatch.setenv("KOR_TRAVEL_MAP_VISITKOREA_DETAIL_PET_DAILY_BUDGET", "900")
    stored = [
        SimpleNamespace(
            source_entity_id="a",
            raw_data={
                TOURAPI_DETAIL_RAW_KEY: {
                    "pet": {"modified_time": _T.isoformat(), "data": {"acmpyTypeCd": "옛"}}
                }
            },
        )
    ]
    context = _context(_Client(stored, scores={}))
    details = await assets._tourapi_detail_ops(context, [_tour_item("a")], replay=False)
    assert ASKED_SERVICES == ["with"]
    assert all("pet" not in ops for ops in requested)
    assert "pet" not in details.get("a", {})  # 옛 저장값은 이어 쓰지 않는다(raw_data에서 빠진다)
    assert not any("pet" in warning for warning in context.warnings)


async def test_missing_stored_reader_fails_closed(requested: list[Any]) -> None:
    from dagster import Failure

    with pytest.raises(Failure, match="current 원본"):
        await assets._tourapi_detail_ops(
            _context(SimpleNamespace()), [_tour_item("a")], replay=False
        )


def test_detail_common_budgets_follow_settings_with_module_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kortravelmap.providers.visitkorea import DATASET_KEY_VISITKOREA_FESTIVALS

    plain = KorTravelMapSettings()
    assert assets._detail_common_run_budget(plain, "visitkorea_tourist_attractions") == 850
    assert assets._detail_common_run_budget(plain, DATASET_KEY_VISITKOREA_FESTIVALS) == 50
    monkeypatch.setenv("KOR_TRAVEL_MAP_VISITKOREA_DETAIL_COMMON_FESTIVAL_BUDGET", "")
    monkeypatch.setenv("KOR_TRAVEL_MAP_VISITKOREA_DETAIL_COMMON_ATTRACTION_BUDGET", "4000")
    env = KorTravelMapSettings()
    assert env.visitkorea_detail_common_festival_budget is None  # 빈 값 = 코드 기본값
    assert assets._detail_common_run_budget(env, "visitkorea_tourist_attractions") == 4000


def test_budgets_come_from_settings() -> None:
    settings = KorTravelMapSettings(
        visitkorea_detail_intro_daily_budget=5000, visitkorea_detail_image_daily_budget=0
    )
    budgets = assets.tourapi_detail_op_budgets(settings)
    assert budgets == {"intro": 5000, "images": 0, "accessibility": 900}


async def test_context_without_ledger_fetches_nothing(requested: list[Any]) -> None:
    # 큐 runner의 직접 context(instance 없음)는 하루 한도를 지킬 수 없다 — 받지 않는다.
    context = _context(_Client([], scores={}), ledger=False)
    await assets._tourapi_detail_ops(context, [_tour_item("a")], replay=False)
    assert requested == []
    assert any("장부" in warning for warning in context.warnings)


def _ledger_round_trip(instance: DagsterInstance) -> None:
    from dagster import build_asset_context

    ledger = assets._DetailCallLedger.of(build_asset_context(instance=instance))
    assert ledger is not None
    assert ledger.used("intro") == 0
    assert ledger.remaining("intro", daily=10, run_budget=8) == 8
    ledger.reserve("intro", 3)
    ledger.reserve("intro", 4)  # 두 번째 예약은 덮어쓰지 않고 더한다(upsert 위 RMW)
    assert ledger.used("intro") == 7
    assert ledger.remaining("intro", daily=10, run_budget=8) == 3
    assert ledger.used("images") == 0  # op마다 따로 센다
    # 다른 run(새 장부 객체)도 같은 instance KV에서 같은 값을 본다.
    again = assets._DetailCallLedger.of(build_asset_context(instance=instance))
    assert again is not None
    assert again.used("intro") == 7


def test_ledger_round_trips_on_a_real_in_memory_instance() -> None:
    # 회귀(2026-11-29 prod): 1.13.24 run storage에는 ``kvs_get``이 없어 장부가 늘 "없음"이었다.
    _ledger_round_trip(DagsterInstance.ephemeral())


def test_ledger_round_trips_on_a_real_sqlite_instance(tmp_path: Path) -> None:
    # prod는 Postgres run storage지만 같은 ``DaemonCursorStorage`` 계약(upsert)이다.
    with DagsterInstance.local_temp(str(tmp_path)) as instance:
        _ledger_round_trip(instance)


def test_ledger_ignores_a_duck_typed_instance() -> None:
    # 실물이 아닌 instance는 장부로 쓰지 않는다 — 대역 KV가 실물 API를 흉내내 회귀를 숨기지 못한다.
    fake = SimpleNamespace(
        daemon_cursor_storage=SimpleNamespace(get_cursor_values=dict, set_cursor_values=dict)
    )
    context: Any = SimpleNamespace(instance=fake)
    assert assets._DetailCallLedger.of(context) is None


def test_ledger_writers_share_one_single_run_pool() -> None:
    # ``reserve``는 read-modify-write다(``set_cursor_values``는 upsert, 원자적 증가 없음).
    # 장부를 쓰는 두 asset이 같은 pool(``default_limit: 1``·``granularity: run``)이어야
    # 예약이 겹치지 않는다.
    pools = {
        asset_def.op.pool
        for asset_def in (
            assets.feature_place_visitkorea_tourist_attractions,
            assets.feature_event_visitkorea_festivals,
        )
    }
    assert pools == {assets.GEO_HEAVY_POOL}


# -- 실제 provider 예외가 정지 로직을 지나는가 ----------------------------------------------------


class _GatewaySession:
    """실제 provider client에 꽂는 HTTP 대역 — 오퍼레이션별 평면 게이트웨이 오류를 돌려준다.

    응답 모양은 2026-11-29 prod 실측(KorService2/detailImage2 + subImageYN)과 같다:
    HTTP 200 + ``{"responseTime", "resultCode", "resultMsg"}``(``response.header`` 없음).
    """

    def __init__(self, codes: dict[str, tuple[str, str]]) -> None:
        self.codes = codes
        self.calls: list[str] = []

    async def get(self, url: str, **kwargs: Any) -> Any:  # 실물 호출: get(url, params=, timeout=)
        del kwargs
        operation = url.rsplit("/", 1)[-1]
        self.calls.append(operation)
        code, message = self.codes[operation]
        payload = {
            "responseTime": "2026-11-29T15:10:29.695",
            "resultCode": code,
            "resultMsg": message,
        }
        return SimpleNamespace(status_code=200, text=json.dumps(payload), json=lambda: payload)


async def test_real_provider_flat_gateway_errors_drive_the_stop_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    visitkorea = pytest.importorskip("visitkorea")
    session = _GatewaySession(
        {
            # 평면 10(request) — 항목 실패, 연속 20회에서 그 op만 멈춘다.
            "detailImage2": ("10", "INVALID_REQUEST_PARAMETER_ERROR(subImageYN)"),
            # 평면 30(auth) — 첫 건에서 그 op을 멈춘다.
            "detailIntro2": ("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"),
            # 평면 22(rate_limit) — 첫 건에서 그 op을 멈춘다.
            "detailWithTour2": ("22", "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR"),
        }
    )
    real_client, real_hub = visitkorea.KrTourApiClient, visitkorea.TourApiHubClient
    # 실물 client·hub에 HTTP 대역만 꽂는다(TPS 상한은 시험 시간을 위해 넉넉히).
    monkeypatch.setattr(
        visitkorea,
        "KrTourApiClient",
        lambda service_key, http_transport=None: real_client(
            service_key, session=session, max_rps=1000.0, http_transport=http_transport
        ),
    )
    monkeypatch.setattr(
        visitkorea,
        "TourApiHubClient",
        lambda service_key, http_transport=None: real_hub(
            service_key, session=session, max_rps=1000.0, http_transport=http_transport
        ),
    )
    ids = [str(n) for n in range(25)]
    sent: list[str] = []

    result = await fetch_visitkorea_detail_ops(
        _SETTINGS,
        {"images": _req(*ids), "intro": _req(*ids), "accessibility": _req(*ids)},
        before_call=sent.append,
    )

    assert result == {"images": {}, "intro": {}, "accessibility": {}}
    assert session.calls.count("detailImage2") == 20
    assert session.calls.count("detailIntro2") == 1
    assert session.calls.count("detailWithTour2") == 1
    assert sent.count("images") == 20
    assert sent.count("intro") == 1
    assert sent.count("accessibility") == 1
