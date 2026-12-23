"""Dagster resource factory 단위 테스트."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from io import BytesIO
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, cast

import httpx
import psycopg
import pytest
from dagster import build_init_resource_context
from kortravelmap.geocoding import GeoCallStats
from kortravelmap.infra import provider_credentials
from kortravelmap.settings import KorTravelMapSettings
from pydantic import SecretStr

from kortravelmap.dagster import definitions as dagster_definitions
from kortravelmap.dagster import resources
from kortravelmap.dagster.feature_operation_tracking import (
    FeatureOperationExecutionGuard,
)
from kortravelmap.dagster.resources import (
    PROVIDER_RECORD_RESOURCE_SPECS,
    build_offline_upload_store_from_settings,
    build_provider_record_guard_resource,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)

_PANEL_CLIENT = object()
_PANEL_INSTANCE = object()
_PANEL_RUN_ID = "panel-test"
_PANEL_GUARD = FeatureOperationExecutionGuard(
    client=cast(Any, _PANEL_CLIENT),
    instance=_PANEL_INSTANCE,
    operation_key=None,
    memberships=(),
    dagster_run_id=_PANEL_RUN_ID,
    trigger_kind=None,
)


def _guarded_init_resource_context(
    *,
    config: dict[str, object] | None = None,
) -> Any:
    return SimpleNamespace(
        resource_config=config or {},
        resources=SimpleNamespace(
            feature_operation_guard=_PANEL_GUARD,
            kor_travel_map_client=_PANEL_CLIENT,
        ),
        instance=_PANEL_INSTANCE,
        run=SimpleNamespace(job_name="panel_only_job", run_id=_PANEL_RUN_ID),
    )


class _FakeS3Client:
    def get_object(self, *, Bucket: str, Key: str) -> dict[str, BytesIO]:
        return {"Body": BytesIO(f"{Bucket}:{Key}".encode())}


class _FakeEngine:
    def __init__(self) -> None:
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


class _FakeSyncEngine:
    def __init__(self) -> None:
        self.dispose_close: bool | None = None

    def dispose(self, *, close: bool = True) -> None:
        self.dispose_close = close


class _FakeSqlAlchemyAsyncEngine:
    def __init__(self) -> None:
        self.sync_engine = _FakeSyncEngine()
        self.async_dispose_called = False

    async def dispose(self) -> None:
        self.async_dispose_called = True


class _FakeClient:
    def __init__(self, engine: _FakeEngine, *, settings: KorTravelMapSettings) -> None:
        self.engine = engine
        self.settings = settings


class _FakeHttpClient:
    instances: list[_FakeHttpClient] = []

    def __init__(self, *, base_url: str, timeout: float) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.closed = False
        type(self).instances.append(self)

    async def aclose(self) -> None:
        self.closed = True


class _FakeKnpsFiles:
    def __init__(self) -> None:
        self.point_calls: list[str] = []
        self.geometry_calls: list[str] = []

    async def read_place_records(self, dataset_key: str) -> tuple[object, ...]:
        self.point_calls.append(dataset_key)
        return (object(),)

    async def read_geo_records(self, dataset_key: str) -> tuple[object, ...]:
        self.geometry_calls.append(dataset_key)
        return (object(),)


class _FakeKnpsClient:
    instances: list[_FakeKnpsClient] = []

    def __init__(self, *, http_transport: Any = None) -> None:
        assert http_transport is None
        self.files = _FakeKnpsFiles()
        self.closed = False
        type(self).instances.append(self)

    async def aclose(self) -> None:
        self.closed = True


async def _collect_async(records: AsyncIterator[object]) -> list[object]:
    return [record async for record in records]


async def test_build_offline_upload_store_uses_offline_upload_bucket() -> None:
    settings = KorTravelMapSettings(
        object_store_endpoint_url="http://127.0.0.1:12101",
        object_store_region="us-east-1",
        object_store_access_key_id=SecretStr("access"),
        object_store_secret_access_key=SecretStr("secret"),
        offline_upload_bucket="kor-travel-map-uploads",
    )

    store = build_offline_upload_store_from_settings(settings, s3_client=_FakeS3Client())
    body = await store.read_bytes("offline-uploads/u1/features.jsonl")

    assert store.bucket == "kor-travel-map-uploads"
    assert body == b"kor-travel-map-uploads:offline-uploads/u1/features.jsonl"


async def test_kor_travel_map_client_resource_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeEngine()
    options: dict[str, object] = {}

    def make_engine(_dsn: object, **kwargs: object) -> _FakeEngine:
        options.update(kwargs)
        return engine

    monkeypatch.setattr(resources, "make_async_engine", make_engine)
    monkeypatch.setattr(resources, "AsyncKorTravelMapClient", _FakeClient)

    resource_fn = cast(
        "Callable[[object], Iterator[_FakeClient]]",
        resources.kor_travel_map_client_resource.resource_fn,
    )
    resource_iter = resource_fn(build_init_resource_context())
    client = next(resource_iter)
    assert options == {
        "pool_size": 1,
        "max_overflow": 0,
        "server_settings": {
            "statement_timeout": "600000",
            "lock_timeout": "30000",
            # 운영 콘솔 §7.2 — run 밖 resource는 run id가 없다.
            "application_name": "dagster-run:-",
        },
    }

    assert client.engine is engine
    assert engine.disposed is False

    with pytest.raises(StopIteration):
        next(resource_iter)

    assert engine.disposed is True


def test_dispose_async_engine_uses_sync_no_close_for_sqlalchemy_engine() -> None:
    engine = _FakeSqlAlchemyAsyncEngine()

    resources._dispose_async_engine(engine)

    assert engine.sync_engine.dispose_close is False
    assert engine.async_dispose_called is False


def test_reverse_geocoder_resource_requires_base_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """ADR-058/F-01 — base URL 미설정 시 geocoder는 None이 아니라 실패한다(결정성)."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL", raising=False)

    resource_fn = cast(
        "Callable[[object], Iterator[object | None]]",
        resources.reverse_geocoder_resource.resource_fn,
    )
    resource_iter = resource_fn(build_init_resource_context())

    with pytest.raises(RuntimeError, match="reverse_geocoder가 필수"):
        next(resource_iter)


def test_reverse_geocoder_resource_builds_and_closes_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL",
        "http://127.0.0.1:12501",
    )
    monkeypatch.setenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_CONNECT_TIMEOUT_SECONDS", "0.75")
    monkeypatch.setenv(
        "KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY",
        "geo-public-key",
    )
    _FakeHttpClient.instances = []
    sentinel = object()
    injected_stats: list[Any] = []

    def _fake_client(
        client: _FakeHttpClient,
        *,
        api_key: SecretStr | None = None,
        stats: Any = None,
        transient_attempts: int = 1,
    ) -> tuple[str, _FakeHttpClient]:
        assert api_key is not None
        # 적재 resource만 geo 일시 장애 재시도를 켠다(ADR-116 2026-10-23 개정).
        assert transient_attempts == 3
        assert api_key.get_secret_value() == "geo-public-key"
        # **대역이 계약을 따라와야 한다.** 이 인자를 받지 않으면 resource가 계수를
        # 주입하도록 바뀐 것을 대역이 가려 버린다(TypeError로 드러나긴 하지만,
        # 받기만 하고 세지 않으면 조용히 지나간다). 그래서 받은 것을 기록한다.
        injected_stats.append(stats)
        return ("kraddr", client)

    def _fake_reverse(
        client: tuple[str, _FakeHttpClient],
        *,
        region_fallback_radius_km: float | None = None,
        cache: object | None = None,
    ) -> object:
        assert client[0] == "kraddr"
        assert region_fallback_radius_km == 0.1
        assert cache is None  # 기본은 꺼짐
        return sentinel

    monkeypatch.setattr(httpx, "AsyncClient", _FakeHttpClient)
    monkeypatch.setattr(resources, "KorTravelGeoRestClient", _fake_client)
    monkeypatch.setattr(resources, "kor_travel_geo_reverse_geocoder", _fake_reverse)

    resource_fn = cast(
        "Callable[[object], Iterator[Any]]",
        resources.reverse_geocoder_resource.resource_fn,
    )
    resource_iter = resource_fn(build_init_resource_context())
    reverse_geocoder = next(resource_iter)

    assert reverse_geocoder is sentinel
    # resource가 geo 경계 계수를 **실제로 주입한다.** 이것이 없으면 왕복 수가
    # 아무 데도 기록되지 않고, 이후의 모든 상한이 분모 없이 정해진다.
    assert injected_stats, "resource가 geo 계수를 주입하지 않았다."
    assert isinstance(injected_stats[0], GeoCallStats)
    assert len(_FakeHttpClient.instances) == 1
    http = _FakeHttpClient.instances[0]
    assert http.base_url == "http://127.0.0.1:12501"
    # connect는 따로, read·write·pool은 기존 timeout(ADR-110 결정 3).
    assert http.timeout == httpx.Timeout(2.5, connect=0.75)
    assert not http.closed

    with pytest.raises(StopIteration):
        next(resource_iter)

    assert http.closed


def test_reverse_geocoder_resource_reports_the_geo_call_counts(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """teardown이 계수를 **로그로** 낸다 — 실패한 step은 output metadata를 못 낸다."""

    monkeypatch.setenv(
        "KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL", "http://127.0.0.1:12501"
    )
    monkeypatch.setenv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY", "geo-public-key")
    _FakeHttpClient.instances = []
    seen: list[Any] = []

    def _fake_client(
        client: _FakeHttpClient,
        *,
        api_key: SecretStr | None = None,
        stats: Any = None,
        transient_attempts: int = 1,
    ) -> tuple[str, _FakeHttpClient]:
        seen.append(stats)
        return ("kraddr", client)

    def _fake_reverse(
        client: tuple[str, _FakeHttpClient],
        *,
        region_fallback_radius_km: float | None = None,
        cache: object | None = None,
    ) -> object:
        return object()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeHttpClient)
    monkeypatch.setattr(resources, "KorTravelGeoRestClient", _fake_client)
    monkeypatch.setattr(resources, "kor_travel_geo_reverse_geocoder", _fake_reverse)

    resource_fn = cast(
        "Callable[[object], Iterator[Any]]",
        resources.reverse_geocoder_resource.resource_fn,
    )
    resource_iter = resource_fn(build_init_resource_context())
    next(resource_iter)
    stats = seen[0]
    assert isinstance(stats, GeoCallStats)
    # resource 수명 동안 쌓인 왕복이 teardown 로그에 그대로 나와야 한다.
    stats.record("reverse", failed=False)
    stats.record("regions_within_radius", failed=True)

    with (
        caplog.at_level(logging.WARNING, logger=resources._LOGGER.name),
        pytest.raises(StopIteration),
    ):
        next(resource_iter)

    messages = [record.getMessage() for record in caplog.records]
    assert any("reverse=1" in message for message in messages), messages
    assert any("regions_within_radius=1" in message for message in messages), messages
    assert any("실패" in message for message in messages), messages


def test_datagokr_file_data_dataset_key_resource_prefers_run_config() -> None:
    resource_fn = cast(
        "Callable[[object], str]",
        resources.datagokr_file_data_dataset_key_resource.resource_fn,
    )

    result = resource_fn(
        _guarded_init_resource_context(
            config={"dataset_key": "datagokr_jeju_local_restaurants"}
        )
    )

    assert result == "datagokr_jeju_local_restaurants"


def test_datagokr_file_data_records_resource_uses_configured_dataset_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    calls: list[str] = []
    sentinel = [object()]

    def _fake_fetch(
        _settings: KorTravelMapSettings, *, dataset_key: str
    ) -> list[object]:
        calls.append(dataset_key)
        return sentinel

    monkeypatch.setattr(resources, "fetch_datagokr_file_data_records", _fake_fetch)
    resource_def = resources.PROVIDER_RECORD_RESOURCE_DEFINITIONS[
        "datagokr_file_data_records"
    ]
    resource_fn = cast("Callable[[object], object]", resource_def.resource_fn)

    result = resource_fn(
        _guarded_init_resource_context(
            config={"dataset_key": "datagokr_ansan_world_restaurants"}
        )
    )

    assert result is sentinel
    assert calls == ["datagokr_ansan_world_restaurants"]


@pytest.mark.parametrize(
    (
        "provider_resource_key",
        "asset_resource_key",
        "settings_attr",
        "dataset_key",
        "call_attr",
    ),
    [
        (
            "knps_point_records",
            "knps_point_dataset_key",
            "knps_point_dataset_key",
            "knps_restrooms",
            "point_calls",
        ),
        (
            "knps_geometry_records",
            "knps_geometry_dataset_key",
            "knps_geometry_dataset_key",
            "knps_hazard_zones",
            "geometry_calls",
        ),
    ],
)
def test_knps_non_default_snapshot_initializes_provider_and_asset_resources(
    provider_resource_key: str,
    asset_resource_key: str,
    settings_attr: str,
    dataset_key: str,
    call_attr: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline = KorTravelMapSettings(
        knps_point_dataset_key="knps_visitor_centers",
        knps_geometry_dataset_key="knps_trails",
    )
    assert getattr(baseline, settings_attr) != dataset_key
    monkeypatch.setattr(resources, "KorTravelMapSettings", lambda: baseline)
    monkeypatch.setattr(
        dagster_definitions,
        "KorTravelMapSettings",
        lambda: baseline,
    )
    _FakeKnpsClient.instances = []
    knps_module = ModuleType("knps")
    knps_module.__dict__["KnpsClient"] = _FakeKnpsClient
    monkeypatch.setitem(sys.modules, "knps", knps_module)

    provider_def = resources.PROVIDER_RECORD_RESOURCE_DEFINITIONS[
        provider_resource_key
    ]
    provider_fn = cast("Callable[[object], object]", provider_def.resource_fn)
    records = provider_fn(
        _guarded_init_resource_context(config={"dataset_key": dataset_key})
    )
    assert asyncio.run(_collect_async(cast("AsyncIterator[object]", records)))

    asset_def = (
        dagster_definitions.defs.get_repository_def()
        .get_top_level_resources()[asset_resource_key]
    )
    asset_fn = cast("Callable[[object], object]", asset_def.resource_fn)
    asset_value = asset_fn(
        build_init_resource_context(config={"dataset_key": dataset_key})
    )

    assert len(_FakeKnpsClient.instances) == 1
    client = _FakeKnpsClient.instances[0]
    assert getattr(client.files, call_attr) == [dataset_key]
    assert client.closed is True
    assert asset_value == dataset_key
    assert getattr(baseline, settings_attr) != dataset_key


def test_mois_license_records_resource_syncs_source_db_before_fetch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "mois.db"
    monkeypatch.setenv("KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH", str(db_path))
    calls: list[tuple[object, ...]] = []
    sentinel = [object()]

    def _fake_sync(settings: KorTravelMapSettings, *, ttl_hours: float | None) -> None:
        # freshness 게이트(ensure_mois_source_db_fresh)가 read 전에 호출됨을 검증.
        calls.append(("sync", settings.mois_source_db_path, ttl_hours))

    def _fake_fetch(
        settings: KorTravelMapSettings, *, service_slugs: tuple[str, ...] | None = None
    ) -> list[object]:
        calls.append(("fetch", settings.mois_source_db_path, service_slugs))
        return sentinel

    monkeypatch.setattr(resources, "ensure_mois_source_db_fresh", _fake_sync)
    monkeypatch.setattr(resources, "fetch_mois_license_records", _fake_fetch)
    resource_def = resources.PROVIDER_RECORD_RESOURCE_DEFINITIONS[
        "mois_license_records"
    ]
    resource_fn = cast("Callable[[object], object]", resource_def.resource_fn)
    context = _guarded_init_resource_context()
    # ADR-108: 업종 선택은 plan resource에서 오고 SQLite 질의까지 내려간다.
    context.resources.mois_load_plan = resources.resolve_mois_load_plan(
        KorTravelMapSettings(), ["bakeries"], source_max_age_hours=192
    )

    result = resource_fn(context)

    assert result is sentinel
    assert calls == [
        ("sync", str(db_path), 192),
        ("fetch", str(db_path), ("bakeries",)),
    ]


def test_mois_load_plan_resource_reads_the_slug_selection_from_run_config() -> None:
    resource_fn = cast(
        "Callable[[object], object]", resources.mois_load_plan_resource.resource_fn
    )

    selected = resource_fn(
        _guarded_init_resource_context(config={"service_slugs": ["yacht_marinas"]})
    )
    everything = resource_fn(_guarded_init_resource_context(config={"service_slugs": []}))

    assert selected.service_slugs == ("yacht_marinas",)
    assert selected.full_coverage is False
    assert everything.full_coverage is True
    assert everything.run_budget_seconds == KorTravelMapSettings().mois_load_run_budget_seconds
    with pytest.raises(ValueError, match="billiard_halls"):
        resource_fn(_guarded_init_resource_context(config={"service_slugs": ["billiard_halls"]}))

    # 검증 run은 상한 정지·이어 달리기를 작은 업종으로 시험할 수 있다 — 범위는 settings와 같다.
    short = resource_fn(_guarded_init_resource_context(config={"run_budget_seconds": 120}))
    assert short.run_budget_seconds == 120
    with pytest.raises(ValueError, match="60~19800"):
        resource_fn(_guarded_init_resource_context(config={"run_budget_seconds": 30}))

    # 며칠 걸리는 적재만 원천을 오래 쓴다. 주지 않으면 settings의 TTL이다.
    assert everything.source_max_age_hours is None
    long = resource_fn(_guarded_init_resource_context(config={"source_max_age_hours": 192}))
    assert long.source_max_age_hours == 192
    with pytest.raises(ValueError, match="1~336"):
        resource_fn(_guarded_init_resource_context(config={"source_max_age_hours": 337}))


def test_provider_record_resource_env_mapping() -> None:
    specs = {spec.resource_key: spec for spec in PROVIDER_RECORD_RESOURCE_SPECS}

    assert specs["visitkorea_festivals"].kor_travel_map_env_names == (
        "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY",
    )
    assert specs["mois_license_records"].kor_travel_map_env_names == (
        "KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH",
    )
    assert specs["mois_license_records"].source_env_names == ()
    assert specs["knps_point_records"].source_env_names == ()
    assert specs["kor_travel_concierge_youtube_features"].kor_travel_map_env_names == (
        "KOR_TRAVEL_MAP_KOR_TRAVEL_CONCIERGE_BASE_URL",
        "KOR_TRAVEL_MAP_KOR_TRAVEL_CONCIERGE_API_KEY",
    )
    assert specs["kor_travel_concierge_youtube_features"].source_env_names == ()
    # 포털 공개 파일 원천은 서비스키를 요구하지 않는다(2026-11-09, #1459).
    for key in (
        "standard_city_parks",
        "standard_rural_experience_villages",
        "standard_traditional_markets",
        "standard_special_streets",
        "standard_parking_lots",
        "standard_museums",
        "standard_tourist_attractions",
    ):
        assert specs[key].kor_travel_map_env_names == ()


def test_provider_record_guard_message_hides_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "super-secret-value")
    spec = {
        item.resource_key: item for item in PROVIDER_RECORD_RESOURCE_SPECS
    }["visitkorea_festivals"]
    resource_def = build_provider_record_guard_resource(spec)
    resource_fn = cast("Callable[[object], object]", resource_def.resource_fn)

    with pytest.raises(RuntimeError) as exc_info:
        resource_fn(_guarded_init_resource_context())

    message = str(exc_info.value)
    assert "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY" in message
    assert "DATA_GO_KR_SERVICE_KEY" in message
    assert "super-secret-value" not in message
    assert "provider public client wiring PR" in message


@pytest.mark.parametrize("error", [psycopg.OperationalError, psycopg.errors.UndefinedTable])
def test_unread_credential_store_stops_the_fetch(
    monkeypatch: pytest.MonkeyPatch, error: type[psycopg.Error]
) -> None:
    """DB에 붙지 못하거나 표가 없으면 환경 변수의 키로 대신하지 않고 멈춘다."""

    def fail(_dsn: str) -> list[tuple[str, str]]:
        raise error

    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "super-secret-value")
    monkeypatch.setattr(provider_credentials, "_read_rows_sync", fail)
    with pytest.raises(provider_credentials.ProviderCredentialsUnavailable):
        provider_credentials.effective_credential(KorTravelMapSettings(), "data_go_kr_service_key")


def test_run_application_name_uses_the_first_eight_run_id_chars() -> None:
    assert resources.run_application_name("5f0c1a2b-1111-4000-8000-000000000000") == (
        "dagster-run:5f0c1a2b"
    )
    assert resources.run_application_name(None) == "dagster-run:-"
