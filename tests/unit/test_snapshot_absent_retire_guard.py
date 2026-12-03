"""부재 은퇴 급감 가드(ADR-130 결정 3) — ``load_authoritative_feature_snapshot``.

잘린 원천 목록이 "완전한 snapshot"으로 들어오면 빠진 entity가 한 번에 은퇴한다. 가드는 부재 은퇴
직후 같은 transaction에서 직전 집합(은퇴 수 + snapshot·유지 수) 대비 남는 비율을 보고, 넘으면
예외로 transaction 전체(적재 포함)를 되감는다. 유지 entity(``retained_source_entity_ids``)는 부재로
보지 않는다 — 두루누비 GPX 일시 실패 코스가 은퇴하지 않는 근거다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.core.snapshot_shrink import SnapshotShrinkGuard, SnapshotShrinkRefused
from kortravelmap.infra.feature_repo import FeatureLoadResult

pytestmark = pytest.mark.unit


class _Session:
    instances: list[_Session] = []

    def __init__(self) -> None:
        self.info: dict[str, Any] = {}
        self.outcome: str | None = None
        type(self).instances.append(self)

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        try:
            yield
        except BaseException:
            self.outcome = "rollback"
            raise
        self.outcome = "commit"


class _Bundle:
    def __init__(self, entity_id: str) -> None:
        self.source_record = type("_Record", (), {"source_entity_id": entity_id})()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> tuple[AsyncKorTravelMapClient, dict[str, Any]]:
    _Session.instances = []
    instance = AsyncKorTravelMapClient(object())  # type: ignore[arg-type]
    instance._session_factory = _Session  # type: ignore[assignment]  # noqa: SLF001
    seen: dict[str, Any] = {}

    async def _load(_session: Any, bundles: Any, *, geo: Any = None) -> FeatureLoadResult:
        return FeatureLoadResult()

    async def _retire(_session: Any, **kwargs: Any) -> int:
        seen["present"] = set(kwargs["snapshot_source_entity_ids"])
        return int(seen.get("absent", 0))

    async def _capture(_session: Any, **_kwargs: Any) -> FeatureLoadResult:
        seen["sealed"] = True
        return FeatureLoadResult()

    monkeypatch.setattr("kortravelmap.client.load_bundles", _load)
    monkeypatch.setattr("kortravelmap.client.retire_features_absent_from_snapshot", _retire)
    monkeypatch.setattr("kortravelmap.client.capture_provider_curation_input", _capture)
    return instance, seen


_GUARD = SnapshotShrinkGuard(max_drop_ratio=0.2, baseline_min=5)


@pytest.mark.asyncio
async def test_retained_entities_count_as_present(
    client: tuple[AsyncKorTravelMapClient, dict[str, Any]],
) -> None:
    instance, seen = client
    seen["absent"] = 0
    _, retired = await instance.load_authoritative_feature_snapshot(
        [_Bundle(f"c{i}") for i in range(8)],  # type: ignore[misc]
        provider="p",
        dataset_key="d",
        source_entity_type="t",
        retire_absent_from_snapshot=True,
        retained_source_entity_ids={"gpx-failed-1", "gpx-failed-2"},
        absent_retire_guard=_GUARD,
    )
    assert retired == 0
    assert {"gpx-failed-1", "gpx-failed-2"} <= seen["present"]
    assert _Session.instances[-1].outcome == "commit"


@pytest.mark.asyncio
async def test_sharp_absent_retirement_rolls_the_whole_load_back(
    client: tuple[AsyncKorTravelMapClient, dict[str, Any]],
) -> None:
    instance, seen = client
    seen["absent"] = 5  # 직전 10 중 5가 빠진다(50%)
    with pytest.raises(SnapshotShrinkRefused) as raised:
        await instance.load_authoritative_feature_snapshot(
            [_Bundle(f"c{i}") for i in range(5)],  # type: ignore[misc]
            provider="p",
            dataset_key="d",
            source_entity_type="t",
            retire_absent_from_snapshot=True,
            absent_retire_guard=_GUARD,
        )
    assert (raised.value.previous, raised.value.current) == (10, 5)
    assert _Session.instances[-1].outcome == "rollback"
    assert "sealed" not in seen  # seal 전에 멈췄다


@pytest.mark.asyncio
async def test_small_absent_retirement_and_unguarded_loads_commit(
    client: tuple[AsyncKorTravelMapClient, dict[str, Any]],
) -> None:
    instance, seen = client
    seen["absent"] = 2  # 직전 12 중 2(17%)
    _, retired = await instance.load_authoritative_feature_snapshot(
        [_Bundle(f"c{i}") for i in range(10)],  # type: ignore[misc]
        provider="p",
        dataset_key="d",
        source_entity_type="t",
        retire_absent_from_snapshot=True,
        absent_retire_guard=_GUARD,
    )
    assert retired == 2
    assert _Session.instances[-1].outcome == "commit"

    seen["absent"] = 9  # 가드 없음(운영자 override) — 그대로 은퇴한다
    _, retired = await instance.load_authoritative_feature_snapshot(
        [_Bundle("c0")],  # type: ignore[misc]
        provider="p",
        dataset_key="d",
        source_entity_type="t",
        retire_absent_from_snapshot=True,
    )
    assert retired == 9


@pytest.mark.asyncio
async def test_guard_needs_absent_retirement(
    client: tuple[AsyncKorTravelMapClient, dict[str, Any]],
) -> None:
    instance, _ = client
    with pytest.raises(ValueError, match="absent_retire_guard"):
        await instance.load_authoritative_feature_snapshot(
            [],
            provider="p",
            dataset_key="d",
            source_entity_type="t",
            absent_retire_guard=_GUARD,
        )
