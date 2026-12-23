"""공영주차장 asset — 파일의 행을 저장된 장소와 대조해 식별값을 준다. 자료는 모두 가짜다."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from dagster import Failure
from kortravelmap.infra.source_replay_repo import CurrentSourceRecord
from kortravelmap.providers.standard_data import parking_lots_to_bundles

from kortravelmap.dagster import assets
from kortravelmap.dagster.source_replay import ReplayRecordStream

_FETCHED = datetime(2027, 1, 15, 3, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _Lot:
    prkplce_no: str | None
    prkplce_nm: str | None
    instt_code: str | None
    latitude: float | None = 37.5
    longitude: float | None = 127.0
    prkplce_se: str | None = "공영"
    rdnmadr: str | None = None
    lnmadr: str | None = None
    prkcmprt: int | None = 10
    parkingchrge_info: str | None = "무료"
    phone_number: str | None = None
    oper_day: str | None = None
    weekday_oper_open_hhmm: str | None = None
    weekday_oper_colse_hhmm: str | None = None
    sat_oper_oper_open_hhmm: str | None = None
    sat_oper_close_hhmm: str | None = None
    holiday_oper_open_hhmm: str | None = None
    holiday_close_open_hhmm: str | None = None
    raw: Any = None


async def _record(entity_id: str, lot: _Lot, *, age: int = 0) -> CurrentSourceRecord:
    [bundle] = await parking_lots_to_bundles([lot], fetched_at=_FETCHED, entity_ids=[entity_id])
    source = bundle.source_record
    return CurrentSourceRecord(
        source_entity_key=f"se_{entity_id}",
        source_entity_type=source.source_entity_type,
        source_entity_id=source.source_entity_id,
        raw_data=dict(source.raw_data),
        raw_payload_hash=source.raw_payload_hash,
        fetched_at=_FETCHED,
        observed_at=_FETCHED - timedelta(days=age),
    )


class _Client:
    def __init__(self, records: list[CurrentSourceRecord]) -> None:
        self.records = records

    async def read_all_current_source_records(
        self, *, provider: str, dataset_key: str
    ) -> list[CurrentSourceRecord]:
        assert (provider, dataset_key) == ("data.go.kr-standard", "datagokr_parking_lots")
        return self.records

    async def read_current_source_records(
        self, *, provider: str, dataset_key: str, batch_size: int = 1000
    ) -> tuple[list[CurrentSourceRecord], int]:
        return self.records, len(self.records)


class _Run:
    """asset을 끝까지 돌리고 적재로 넘어간 것과 남긴 결과를 모은다."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.metadata: dict[str, Any] = {}
        self.warnings: list[str] = []
        self.loaded: dict[str, str] | None = None

        async def _load(context: object, **kwargs: Any) -> str:
            self.loaded = {
                bundle.source_record.source_entity_id: bundle.feature.name
                async for batch in kwargs["batches"]
                for bundle in batch
            }
            return "loaded"

        monkeypatch.setattr(assets, "_load_snapshot_batches", _load)

    async def __call__(
        self, client: _Client, source: object, tags: dict[str, str] | None = None
    ) -> None:
        context = SimpleNamespace(
            resources=SimpleNamespace(
                standard_parking_lots=source,
                fetched_at=_FETCHED,
                reverse_geocoder=None,
                kor_travel_map_client=client,
            ),
            log=SimpleNamespace(info=lambda message: None, warning=self.warnings.append),
            run=SimpleNamespace(tags=tags or {}),
            add_output_metadata=self.metadata.update,
        )
        await assets.run_feature_place_standard_parking_lots(cast(Any, context))


async def test_a_clashing_number_no_longer_replaces_the_stored_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run(monkeypatch)
    kept = _Lot("1-1", "가람", "A")
    await run(
        _Client([await _record("1-1", kept)]),
        [_Lot("1-1", "나루", "B", latitude=36.0), kept, _Lot("1-1", "가람", "C")],
    )
    assert run.loaded == {"1-1": "가람", "B::1-1::나루": "나루"}
    assert {
        label: run.metadata[f"parking_{label}"]
        for label in ("rows", "matched_same", "merged", "new", "held", "absent")
    } == {"rows": 3, "matched_same": 1, "merged": 1, "new": 1, "held": 0, "absent": 0}


async def test_an_undecided_row_is_reported_and_not_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    run = _Run(monkeypatch)
    stored = [
        await _record("n1", _Lot("1", "공영", "A", latitude=37.500)),
        await _record("n2", _Lot("2", "공영", "A", latitude=37.502)),
    ]
    await run(_Client(stored), [_Lot("9", "공영", "A", latitude=37.501)])
    assert run.loaded == {}
    assert run.metadata["parking_held_entity_ids"] == ["n1", "n2"]
    assert len(run.warnings) == 1


async def test_a_changed_source_stops_before_loading_unless_the_run_is_tagged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lots = [_Lot(str(i), f"가람{i}", "A", latitude=36 + i / 100) for i in range(30)]
    client = _Client([await _record(str(i), lot) for i, lot in enumerate(lots)])
    run = _Run(monkeypatch)
    with pytest.raises(Failure) as failure:
        await run(client, lots[3:])
    assert run.loaded is None
    assert failure.value.allow_retries is False
    assert "3곳이 짝을 잃어" in str(failure.value.description)
    await run(client, lots[3:], {assets.PARKING_MATCH_OVERRIDE_TAG: "true"})
    assert run.loaded is not None and len(run.loaded) == 27

    # 전부터 파일에 없던 장소는 직전 적재에서 본 것이 아니다.
    client.records = [
        await _record(str(i), lot, age=40 if i < 3 else 0) for i, lot in enumerate(lots)
    ]
    await run(client, lots[3:])


async def test_replay_keeps_the_stored_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    # 저장된 식별값의 번호는 지금 번호와 다를 수 있다. 원본에서 다시 만들면 새 장소가 된다.
    lot = _Lot("7", "가람", "A")
    client = _Client([await _record("A::1::가람", lot)])
    stream = ReplayRecordStream(
        cast(Any, client),
        provider="data.go.kr-standard",
        dataset_key="datagokr_parking_lots",
        from_raw=lambda raw: SimpleNamespace(
            **{name: raw.get(name) for name in _Lot.__dataclass_fields__}
        ),
    )
    run = _Run(monkeypatch)
    await run(client, stream)
    assert run.loaded == {"A::1::가람": "가람"}
    assert run.metadata == {}
