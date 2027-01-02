"""장소 네 자료의 나눠 싣기 — 이어 하기와 은퇴 조건(지어낸 행)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from dagster import Failure
from kortravelmap.core.ids import make_payload_hash
from kortravelmap.providers.tourism_places import select_tourism_place_rows

from kortravelmap.dagster import tourism_places

KEY = "mois_public_restrooms"


def _row(number: int) -> dict[str, str]:
    return {
        "관리번호": str(number),
        "화장실명": f"가상 화장실 {number}",
        "소재지도로명주소": f"경상북도 가상시 가상로 {number}",
        "개방자치단체코드": "5050000",
    }


class _Result:
    observation_receipt = None

    def __init__(self, ids: list[str]) -> None:
        self.ids = ids
        self.complete = False

    def merge(self, other: _Result) -> _Result:
        return _Result(self.ids + other.ids)

    def complete_authoritative_snapshot(self) -> _Result:
        self.complete = True
        return self


class _Run:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, stored: list[dict[str, str]]) -> None:
        self.loads: list[dict[str, Any]] = []
        self.synced: list[_Result] = []
        self.metadata: dict[str, Any] = {}
        self.stored = [
            SimpleNamespace(
                source_entity_id=key,
                raw_data=dict(row.raw),
                raw_payload_hash=make_payload_hash(dict(row.raw)),
                withdrawn_at=None,
            )
            for row, key in select_tourism_place_rows(KEY, stored).rows
        ]

        async def load(context: Any, **kwargs: Any) -> _Result:
            self.loads.append(kwargs)
            return _Result([b.source_record.source_entity_id for b in kwargs["bundles"]])

        async def synced(*_: Any, **kwargs: Any) -> None:
            self.synced.append(kwargs["dataset_key"])

        monkeypatch.setattr(tourism_places, "_load", load)
        monkeypatch.setattr(tourism_places, "_record_feature_sync_success", synced)
        monkeypatch.setattr(tourism_places, "_feature_result_cursor_extra", lambda _: {})
        monkeypatch.setattr(tourism_places, "_reverse_geocoder", lambda _: None)
        monkeypatch.setattr(tourism_places, "_address_geocoder", lambda _: None)
        monkeypatch.setattr(tourism_places, "_CHUNK_ROWS", 2)
        self.deadline(monkeypatch, 1e12)

    def deadline(self, monkeypatch: pytest.MonkeyPatch, value: float) -> None:
        monkeypatch.setattr(tourism_places, "run_deadline", lambda *_: value)

    async def __call__(self, records: list[dict[str, str]]) -> Any:
        async def read(**_: Any) -> tuple[list[Any], int]:
            return self.stored, len(self.stored)

        context = SimpleNamespace(
            resources=SimpleNamespace(
                **{KEY: records},
                fetched_at=datetime(2027, 1, 2, tzinfo=UTC),
                kor_travel_map_client=SimpleNamespace(read_current_source_records=read),
            ),
            log=SimpleNamespace(info=lambda *_: None, warning=lambda *_: None),
            add_output_metadata=self.metadata.update,
        )
        return await tourism_places.run_feature_place_mois_public_restrooms(cast(Any, context))


async def test_new_rows_load_first_and_only_the_last_chunk_retires(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run(monkeypatch, [_row(1), _row(2)])
    result = await run([_row(n) for n in range(1, 6)])
    assert result.ids == ["3", "4", "5", "1", "2"]
    assert result.complete
    assert [load["retire_absent_from_snapshot"] for load in run.loads] == [False, False, True]
    # 앞 묶음에서 실은 곳을 마지막 묶음이 내리지 않는다.
    assert run.loads[-1]["retained_source_entity_ids"] == {"1", "2", "3", "4", "5"}
    assert run.synced == [KEY]
    assert run.metadata["rows_new_or_changed"] == 3


async def test_running_out_of_time_with_new_rows_left_fails_without_retiring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run(monkeypatch, [])
    run.deadline(monkeypatch, 0)
    with pytest.raises(Failure, match="이어진다"):
        await run([_row(n) for n in range(5)])
    assert not run.loads
    assert not run.synced


async def test_running_out_of_time_on_unchanged_rows_still_finishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [_row(n) for n in range(5)]
    run = _Run(monkeypatch, rows)
    run.deadline(monkeypatch, 0)
    result = await run(rows)
    assert len(result.ids) == 2
    assert not result.complete
    assert run.loads[0]["retire_absent_from_snapshot"]
    assert run.metadata["rows_left_for_next_run"] == 3


async def test_a_list_that_shrank_too_much_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run(monkeypatch, [_row(n) for n in range(10)])
    with pytest.raises(Failure):
        await run([_row(0)])
    assert not run.loads


async def test_an_empty_list_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    run = _Run(monkeypatch, [])
    with pytest.raises(Failure, match="0행"):
        await run([])
