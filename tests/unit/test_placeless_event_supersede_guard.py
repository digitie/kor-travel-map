"""장소 없는 옛 KHA 행사 은퇴의 snapshot 가드 — ``load_authoritative_feature_snapshot``.

빈 snapshot(원천 장애일 수 있다)이면 은퇴를 부르지 않고, 주소 검증으로 이번에 싣지 못한
entity(``retained_source_entity_ids``)도 snapshot에 있던 것으로 넘긴다(은퇴↔재활성 flap 방지).
설계: ``docs/architecture/provider-contract.md`` §7.1.
"""

from __future__ import annotations

from typing import Any

import pytest

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.infra.feature_repo import FeatureLoadResult
from tests.unit.test_snapshot_absent_retire_guard import _Bundle, _Session

pytestmark = pytest.mark.unit


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> tuple[AsyncKorTravelMapClient, dict[str, Any]]:
    _Session.instances = []
    instance = AsyncKorTravelMapClient(object())  # type: ignore[arg-type]
    instance._session_factory = _Session  # type: ignore[assignment]  # noqa: SLF001
    seen: dict[str, Any] = {}

    async def _load(_session: Any, bundles: Any, *, geo: Any = None) -> FeatureLoadResult:
        return FeatureLoadResult()

    async def _retire_legacy(_session: Any, **_kwargs: Any) -> int:
        return 0

    async def _retire_placeless(_session: Any, **kwargs: Any) -> int:
        seen["present"] = set(kwargs["snapshot_source_entity_ids"])
        return 2

    async def _capture(_session: Any, **_kwargs: Any) -> FeatureLoadResult:
        return FeatureLoadResult()

    monkeypatch.setattr("kortravelmap.client.load_bundles", _load)
    monkeypatch.setattr("kortravelmap.client.retire_features_by_source_entity_ids", _retire_legacy)
    monkeypatch.setattr(
        "kortravelmap.client.retire_placeless_events_superseded_by_venue", _retire_placeless,
    )
    monkeypatch.setattr("kortravelmap.client.capture_provider_curation_input", _capture)
    return instance, seen


@pytest.mark.asyncio
async def test_retained_entities_are_part_of_the_snapshot(
    client: tuple[AsyncKorTravelMapClient, dict[str, Any]],
) -> None:
    instance, seen = client
    result, _ = await instance.load_authoritative_feature_snapshot(
        [_Bundle("loaded-1")],  # type: ignore[list-item]
        provider="python-krheritage-api",
        dataset_key="krheritage_event_list",
        source_entity_type="heritage_event",
        retired_source_entity_ids=set(),
        retained_source_entity_ids={"loaded-1", "address-dropped-1"},
        retire_placeless_events_superseded=True,
    )
    assert seen["present"] == {"loaded-1", "address-dropped-1"}
    assert result.superseded_retired == 2


@pytest.mark.asyncio
async def test_empty_snapshot_retires_nothing(
    client: tuple[AsyncKorTravelMapClient, dict[str, Any]],
) -> None:
    instance, seen = client
    result, _ = await instance.load_authoritative_feature_snapshot(
        [],
        provider="python-krheritage-api",
        dataset_key="krheritage_event_list",
        source_entity_type="heritage_event",
        retired_source_entity_ids=set(),
        retire_placeless_events_superseded=True,
    )
    assert "present" not in seen
    assert result.superseded_retired == 0
