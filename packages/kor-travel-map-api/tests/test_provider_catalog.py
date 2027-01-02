"""T-VN-33 DB provider dataset catalog/handler binding contract tests."""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from typing import Any

import pytest
from kortravelmap.providers.feature_operation_registry import (
    FEATURE_OPERATION_HANDLERS,
    UnknownFeatureOperationHandlerError,
    feature_operation_handler_keys,
    resolve_feature_operation_handler,
)

from kortravelmap.api import provider_catalog
from kortravelmap.api.provider_catalog import (
    ActiveOperationHandlerDriftError,
    assert_active_operation_handler_exact_set,
    find_provider_dataset_catalog_entry,
    list_active_refresh_operation_bindings,
    list_provider_dataset_catalog,
)


class _FakeResult:
    def __init__(self, rows: list[Mapping[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _FakeResult:
        return self

    def all(self) -> list[Mapping[str, Any]]:
        return self._rows


class _FakeSession:
    def __init__(
        self,
        *,
        catalog_rows: list[Mapping[str, Any]],
        active_operation_rows: list[Mapping[str, Any]],
    ) -> None:
        self.catalog_rows = catalog_rows
        self.active_operation_rows = active_operation_rows
        self.calls: list[tuple[str, dict[str, object] | None]] = []

    async def execute(
        self,
        statement: Any,
        params: dict[str, object] | None = None,
    ) -> _FakeResult:
        sql = str(statement)
        self.calls.append((sql, params))
        rows = (
            self.active_operation_rows
            if "operation.operation_kind = 'refresh'" in sql
            else self.catalog_rows
        )
        return _FakeResult(rows)


_CATALOG_ROWS: list[Mapping[str, Any]] = [
    {
        "provider_dataset_id": 2,
        "provider": "python-example-api",
        "dataset_key": "weather",
        "display_name": "예시 날씨",
        "source_kind": "openapi",
        "is_active": True,
        "capabilities": '{"schema_version": 1, "produces": ["weather"]}',
        "operation_key": "feature_weather_example_job",
        "operation_kind": "refresh",
        "operation_is_enabled": True,
        "operation_config": '{"max_grids": 2}',
        "sync_scope": "dataset_wide",
    },
    {
        "provider_dataset_id": 2,
        "provider": "python-example-api",
        "dataset_key": "weather",
        "display_name": "예시 날씨",
        "source_kind": "openapi",
        "is_active": True,
        "capabilities": '{"schema_version": 1, "produces": ["weather"]}',
        "operation_key": "feature_weather_example_job",
        "operation_kind": "refresh",
        "operation_is_enabled": True,
        "operation_config": '{"max_grids": 2}',
        "sync_scope": "external_system:concierge",
    },
    {
        "provider_dataset_id": 2,
        "provider": "python-example-api",
        "dataset_key": "weather",
        "display_name": "예시 날씨",
        "source_kind": "openapi",
        "is_active": True,
        "capabilities": '{"schema_version": 1, "produces": ["weather"]}',
        "operation_key": "feature_weather_preview_job",
        "operation_kind": "preview",
        "operation_is_enabled": False,
        "operation_config": {},
        "sync_scope": None,
    },
    {
        "provider_dataset_id": 3,
        "provider": "python-example-api",
        "dataset_key": "retired",
        "display_name": "종료 dataset",
        "source_kind": "filedata",
        "is_active": False,
        "capabilities": {"schema_version": 1, "produces": ["place"]},
        "operation_key": None,
        "operation_kind": None,
        "operation_is_enabled": None,
        "operation_config": None,
        "sync_scope": None,
    },
]

_ACTIVE_OPERATION_ROWS: list[Mapping[str, Any]] = [
    {
        "provider_dataset_id": 2,
        "provider": "python-example-api",
        "dataset_key": "weather",
        "operation_key": "feature_weather_example_job",
    },
    {
        "provider_dataset_id": 4,
        "provider": "python-other-api",
        "dataset_key": "weather-copy",
        "operation_key": "feature_weather_example_job",
    },
    {
        "provider_dataset_id": 5,
        "provider": "python-other-api",
        "dataset_key": "place",
        "operation_key": "feature_place_example_job",
    },
]


def _session() -> _FakeSession:
    return _FakeSession(
        catalog_rows=_CATALOG_ROWS,
        active_operation_rows=_ACTIVE_OPERATION_ROWS,
    )


@pytest.mark.unit
async def test_catalog_is_db_projection_with_operations_and_normalized_scopes() -> None:
    session = _session()

    catalog = await list_provider_dataset_catalog(session)  # type: ignore[arg-type]

    assert [(entry.provider, entry.dataset_key) for entry in catalog] == [
        ("python-example-api", "retired"),
        ("python-example-api", "weather"),
    ]
    weather = catalog[1]
    assert weather.provider_dataset_id == 2
    assert weather.produces == ("weather",)
    with pytest.raises(TypeError):
        weather.capabilities["produces"] = ()  # type: ignore[index]
    operation_identities = [
        (operation.operation_key, operation.operation_kind) for operation in weather.operations
    ]
    assert operation_identities == [
        ("feature_weather_example_job", "refresh"),
        ("feature_weather_preview_job", "preview"),
    ]
    refresh = weather.operations[0]
    assert refresh.config == {"max_grids": 2}
    assert refresh.sync_scopes == ("dataset_wide", "external_system:concierge")
    assert "provider_sync.provider_datasets" in session.calls[0][0]
    assert "provider_sync.provider_dataset_operations" in session.calls[0][0]
    assert "provider_sync.provider_dataset_operation_scopes" in session.calls[0][0]
    assert session.calls[0][1] == {"active_only": False}


@pytest.mark.unit
async def test_catalog_lookup_delegates_to_db_projection() -> None:
    session = _session()

    entry = await find_provider_dataset_catalog_entry(  # type: ignore[arg-type]
        session,
        provider="python-example-api",
        dataset_key="weather",
        active_only=True,
    )

    assert entry is not None
    assert entry.provider_dataset_id == 2
    assert session.calls[0][1] == {"active_only": True}


@pytest.mark.unit
async def test_active_refresh_binding_keeps_dataset_identity_outside_handler_registry() -> None:
    session = _session()

    bindings = await list_active_refresh_operation_bindings(session)  # type: ignore[arg-type]

    assert [(item.provider_dataset_id, item.operation_key) for item in bindings] == [
        (2, "feature_weather_example_job"),
        (4, "feature_weather_example_job"),
        (5, "feature_place_example_job"),
    ]


@pytest.mark.unit
async def test_active_operation_and_handler_sets_must_match_exactly() -> None:
    session = _session()

    actual = await assert_active_operation_handler_exact_set(  # type: ignore[arg-type]
        session,
        handler_operation_keys={
            "feature_weather_example_job",
            "feature_place_example_job",
        },
    )

    assert actual == {"feature_weather_example_job", "feature_place_example_job"}

    with pytest.raises(ActiveOperationHandlerDriftError) as raised:
        await assert_active_operation_handler_exact_set(  # type: ignore[arg-type]
            session,
            handler_operation_keys={"feature_weather_example_job", "stale_job"},
        )
    assert raised.value.missing_handler_operation_keys == {"feature_place_example_job"}
    assert raised.value.stale_handler_operation_keys == {"stale_job"}


@pytest.mark.unit
def test_handler_registry_is_key_to_handler_only() -> None:
    # C05A route 2종과 C05B~D 관측·위험·발령 3종을 포함한 현재 정본 수.
    # 2026-10-01 38 → 33: KMA 적재 operation 5개를 ADR-104로 제거했다.
    # 2026-10-01 33 → 29: 남은 weather 적재 operation 4개를 ADR-105로 제거했다
    # (에어코리아·KREX 휴게소 기상·산림청 산악기상·산불위험예보).
    # 2026-10-24 29 → 26: 유가 둘·돌발 하나(ADR-114 결정 7, migration 419).
    # 2026-11-09 26 → 28: transport 철도역·항구 place(ADR-120, migration 438).
    # 2026-11-09 28 → 29: 전통시장 표준데이터(#1459, migration 439).
    # 2026-11-09 29 → 30: TourAPI 관광지(#1459, migration 441).
    # 2026-11-10 30 → 29: 표준데이터 축제·TourAPI 축제 보강 handler 둘을 TourAPI 축제 하나로(449).
    # 2026-11-29 29 → 31: 도시공원·농어촌체험휴양마을 표준데이터(ADR-132, migration 464).
    # 2026-11-29 31 → 32: TourAPI 고캠핑(ADR-130, migration 466).
    # 2026-11-29 32 → 33: TourAPI 두루누비 코스(ADR-130, migration 467).
    # 여행 콘텐츠 장소 6종과 산행 코스 1종 추가.
    # 2026-12-21 40 → 34: 교통 장소 6종은 Transport에서만 적재한다(migration 482).
    # 2026-12-23 숲·산 작업 10종은 forest에서만 적재한다(migration 487).
    # 2027-01-02 24 → 30: 국가유산 추가 종목·관광안내소·온천·향토문화유산·공중화장실·공연전시(493).
    assert len(FEATURE_OPERATION_HANDLERS) == 30
    assert not any(key.startswith("feature_place_transport_") for key in FEATURE_OPERATION_HANDLERS)
    assert feature_operation_handler_keys() == frozenset(FEATURE_OPERATION_HANDLERS)
    binding = resolve_feature_operation_handler("feature_place_knps_points_job")
    assert binding.job_name == "feature_place_knps_points_job"
    assert binding.asset_keys == ("feature_place_knps_points",)
    with pytest.raises(UnknownFeatureOperationHandlerError):
        resolve_feature_operation_handler("missing_operation")

    source = inspect.getsource(provider_catalog)
    assert "PROVIDER_DATASET_CATALOG" not in source
    registry_module = inspect.getmodule(resolve_feature_operation_handler)
    assert registry_module is not None
    registry_source = inspect.getsource(registry_module)
    assert "ProviderDatasetOperationKey" not in registry_source
    assert ".pairs" not in registry_source
