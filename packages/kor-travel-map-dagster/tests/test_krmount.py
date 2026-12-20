from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from dagster import DefaultScheduleStatus, Failure
from kortravelmap.client import AsyncKorTravelMapClient, IntegrityFindingSyncResult
from kortravelmap.infra.feature_repo import FeatureLoadResult
from kortravelmap.providers.travel_content import place_bundles
from kortravelmap.settings import KorTravelMapSettings
from krmount import OPEN_APIS, MountError
from pydantic import SecretStr

from kortravelmap.dagster import assets
from kortravelmap.dagster import provider_fetchers as pf
from kortravelmap.dagster.schedules import FEATURE_LOAD_SCHEDULES

APPROVED = ["15097947", "15098010"]
ENV = "KOR_TRAVEL_MAP_KRMOUNT_POINT_DATASET_IDS"


@pytest.mark.parametrize("selected", [[*APPROVED, "15097948"], list(OPEN_APIS)])
async def test_komount_sdk_endpoints_and_missing_position(
    monkeypatch: pytest.MonkeyPatch, selected: list[str]
) -> None:
    paths = {v: k for k, v in OPEN_APIS.items()}

    def respond(request: httpx.Request) -> httpx.Response:
        number = paths[request.url.path.split("/B553662/")[1]]
        record = {"crseId": "A", "frtrlId": "T", "frtrlNm": "숲길"}
        if number != "15108066":
            record.update(lat="37.5", lot="127")
        return httpx.Response(
            200,
            json=dict(
                header=dict(resultCode="00"), body=dict(items=[record], pageNo=1, totalCount=1)
            ),
        )

    monkeypatch.setattr(
        pf, "outbound_provider_transport", lambda target: httpx.MockTransport(respond)
    )
    monkeypatch.setenv(ENV, ",".join(selected))
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("test-only"))
    rows = [r async for r in pf.fetch_krmount_points(settings)]
    assert [number for number, _ in rows] == selected
    bundles = await place_bundles("krmount_points", rows, fetched_at=datetime.now(UTC))
    assert len({b.feature.feature_id for b in bundles}) == len(set(selected) - {"15108066"})


@pytest.mark.parametrize(
    "ids",
    [
        "*",
        "15097947,",
        "15097947, 15098010",
        "15097947,15097947",
        "15097947,15098177",
        "15097947,99999999",
        "１５０９７９４７",
        ",".join([*OPEN_APIS, "15097947"]),
    ],
)
async def test_invalid_list_never_opens_transport(
    monkeypatch: pytest.MonkeyPatch, ids: str
) -> None:
    monkeypatch.setenv(ENV, ids)
    transport = Mock()
    monkeypatch.setattr(pf, "outbound_provider_transport", transport)
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("test-only"))
    with pytest.raises(ValueError, match="KOMOUNT"):
        await anext(pf.fetch_krmount_points(settings))
    transport.assert_not_called()


@pytest.mark.parametrize(
    "second", ["ok", "mixed", "no_position", "no_name", "empty", "forbidden", "late_failure"]
)
async def test_point_scope_and_atomic_publish(monkeypatch: pytest.MonkeyPatch, second: str) -> None:
    monkeypatch.delenv(ENV, raising=False)
    first_count = 31 if second == "mixed" else 32
    calls: list[tuple[str, int]] = []
    paths = {f"/B553662/{OPEN_APIS[number]}": number for number in APPROVED}

    def respond(request: httpx.Request) -> httpx.Response:
        number = paths[request.url.path]
        page = int(request.url.params["pageNo"])
        calls.append((number, page))
        if number == APPROVED[1] and (second == "forbidden" or page == 2):
            return httpx.Response(403)
        count = first_count if number == APPROVED[0] else (0 if second == "empty" else 1)
        if number == APPROVED[1] and second == "mixed":
            count = 2
        total = 2 if second == "late_failure" and number == APPROVED[1] else count
        items = [dict(poiId=str(i), placeNm="숲길", lat="37.5", lot="127") for i in range(count)]
        if number == APPROVED[1]:
            if second in {"no_position", "mixed"}:
                items[0].pop("lat")
            elif second == "no_name":
                items[0].pop("placeNm")
        return httpx.Response(
            200,
            json=dict(
                header=dict(resultCode="00"), body=dict(items=items, pageNo=page, totalCount=total)
            ),
        )

    monkeypatch.setattr(
        pf, "outbound_provider_transport", lambda target: httpx.MockTransport(respond)
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("test-only"))
    client = AsyncKorTravelMapClient(object())  # type: ignore[arg-type]
    published: list[str] = []

    async def load(session: Any, batch: Any, **kwargs: Any) -> FeatureLoadResult:
        published.extend(b.source_record.raw_data["dataset_id"] for b in batch)
        return FeatureLoadResult(bundles_total=len(batch))

    async def write(callback: Any) -> Any:
        return await callback(object())

    transaction = AsyncMock(side_effect=write)
    monkeypatch.setattr(client, "_run_feature_load_write", transaction)
    monkeypatch.setattr("kortravelmap.client.load_bundles", load)
    monkeypatch.setattr("kortravelmap.client.lock_feature_curation_write", AsyncMock())
    seal = AsyncMock()
    monkeypatch.setattr("kortravelmap.client.capture_provider_curation_input", seal)
    monkeypatch.setattr(
        client,
        "record_address_validation_findings",
        AsyncMock(return_value=IntegrityFindingSyncResult(0, 0, 0)),
    )
    sync = AsyncMock()
    close = AsyncMock()
    monkeypatch.setattr(assets, "_exact_sync_membership", AsyncMock())
    monkeypatch.setattr(client, "record_sync_success_for_operation_membership", sync)
    monkeypatch.setattr(client, "close_stale_address_validation_findings", close)
    context: Any = SimpleNamespace(
        log=Mock(),
        add_output_metadata=Mock(),
        run_id="scope",
        resources=SimpleNamespace(
            krmount_points=pf.fetch_krmount_points(settings),
            kor_travel_map_client=client,
            strict_address="off",
        ),
    )
    if second in {"ok", "mixed"}:
        result = await assets.run_feature_place_krmount_points(context)
        transaction.assert_awaited_once()
        sync.assert_awaited_once()
        assert published == [APPROVED[0]] * first_count + [APPROVED[1]]
        total = 2 if second == "mixed" else 1
        context.log.info.assert_any_call(f"krmount_points 15098010: 1/{total} usable points")
        assert not result.observation_receipt.authoritative_snapshot_complete
    else:
        if second in {"no_position", "no_name"}:
            with pytest.raises(Failure, match="15098010"):
                await assets.run_feature_place_krmount_points(context)
            context.log.info.assert_any_call("krmount_points 15098010: 0/1 usable points")
        else:
            with pytest.raises(ValueError if second == "empty" else MountError):
                await assets.run_feature_place_krmount_points(context)
        transaction.assert_not_awaited()
        sync.assert_not_awaited()
        assert not published
    assert calls == [(APPROVED[0], 1), (APPROVED[1], 1)] + (
        [(APPROVED[1], 2)] if second == "late_failure" else []
    )
    seal.assert_not_awaited()
    close.assert_not_awaited()


def test_mountain_monthly_kst_schedules() -> None:
    by_name = {schedule.name: schedule for schedule in FEATURE_LOAD_SCHEDULES}
    for name, day in (("place_krmount_points", 15), ("route_krmount_courses", 16)):
        schedule = by_name[f"feature_{name}_monthly_schedule"]
        assert schedule.cron_schedule == f"15 3 {day} * *"
        assert schedule.execution_timezone == "Asia/Seoul"
        assert schedule.default_status == DefaultScheduleStatus.STOPPED
