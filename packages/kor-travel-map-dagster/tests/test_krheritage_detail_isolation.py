"""국가유산 상세 하나의 실패를 장소 하나로 가둔다(싣지 않기·기존 Feature 유지·상한).

krheritage ``cd5f90a``부터 상세의 형식 변경(``<item>`` 없는 응답)·HTML 오류 page가 예외다.
실패한 장소를 목록 행으로 실으면 ``feature_id``(법정동 포함)가 바뀔 수 있다 — 원천 좌표가 없는
장소는 상세의 소재지로 법정동을 얻기 때문이다. 그래서 이번 run에서 **싣지 않고** 기존 Feature를
그대로 둔다(이 적재는 부재 은퇴를 하지 않는다). 실패가 상한을 넘으면 적재 전에 멈춘다.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import Failure
from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.infra.feature_repo import FeatureLoadResult
from pydantic import BaseModel, ValidationError

import kortravelmap.dagster.assets as assets
import kortravelmap.dagster.provider_fetchers as provider_fetchers
from kortravelmap.dagster.assets import krheritage_detail_failure_limit
from kortravelmap.dagster.provider_fetchers import (
    KRHERITAGE_DETAIL_FAILURE_MAX,
    KrHeritageDetailOutage,
    KrHeritageDetailUnavailable,
    fetch_krheritage_items,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)


class SchemaDriftError(Exception):
    """krheritage ``SchemaDriftError`` 대역 — 모듈로 provider 오류 계열을 가른다."""


SchemaDriftError.__module__ = "krheritage.exceptions"


class _Strict(BaseModel):
    ccba_kdcd: int


def _validation_error() -> ValidationError:
    try:
        _Strict.model_validate({"ccba_kdcd": "not-a-number"})
    except ValidationError as exc:
        return exc
    raise AssertionError("unreachable")


def _summary(index: int) -> SimpleNamespace:
    return SimpleNamespace(
        key=SimpleNamespace(ccba_kdcd="11", ccba_asno=f"{index:04d}", ccba_ctcd="11"),
        name_ko=f"숭례문{index}",
    )


_Failures = dict[int, BaseException] | Callable[[int], BaseException | None]


class _Search:
    def __init__(self, failures: _Failures, total: int) -> None:
        self.failures = failures
        self.total = total
        self.detail_calls = 0

    async def list(self, *, page_size: int = 100, page: int = 1, **_filters: Any) -> Any:
        start = (page - 1) * page_size
        items = [_summary(i) for i in range(start, min(start + page_size, self.total))]
        return SimpleNamespace(items=items, total=self.total)

    async def details(self, ccba_kdcd: str, ccba_asno: str, ccba_ctcd: str) -> Any:
        self.detail_calls += 1
        index = int(ccba_asno)
        error = (
            self.failures.get(index) if isinstance(self.failures, dict) else self.failures(index)
        )
        if error is not None:
            raise error
        return SimpleNamespace(detail=index)


def _install(
    monkeypatch: pytest.MonkeyPatch, failures: _Failures, *, total: int = 3
) -> _Search:
    search = _Search(failures, total)

    class _Client:
        def __init__(self, **_kwargs: Any) -> None:
            self.search = search

        async def aclose(self) -> None:
            return None

    module = ModuleType("krheritage")
    module.__dict__["HeritageClient"] = _Client
    monkeypatch.setitem(sys.modules, "krheritage", module)
    return search


def _settings() -> Any:
    from kortravelmap.settings import KorTravelMapSettings

    return KorTravelMapSettings(krheritage_kind_codes="11", allow_unverified_heritage_images=False)


@pytest.mark.parametrize(
    "error",
    [
        SchemaDriftError("no key for declared fields"),
        _validation_error(),
    ],
    ids=["provider-drift", "detail-model-validation"],
)
async def test_a_failed_detail_becomes_a_marker_not_a_summary_row(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    _install(monkeypatch, {1: error})

    records = [record async for record in fetch_krheritage_items(_settings())]

    assert [getattr(record, "detail", None) for record in records] == [0, None, 2]
    marker = records[1]
    assert isinstance(marker, KrHeritageDetailUnavailable)
    assert (marker.ccba_kdcd, marker.ccba_asno, marker.ccba_ctcd) == ("11", "0001", "11")
    assert marker.failure_kind == type(error).__name__
    assert marker.transient is False


async def test_a_non_provider_exception_is_re_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, {0: TypeError("Map 쪽 결함")})

    with pytest.raises(TypeError, match="Map 쪽 결함"):
        [record async for record in fetch_krheritage_items(_settings())]


def test_failure_limit_is_two_percent_capped_at_fifty() -> None:
    assert krheritage_detail_failure_limit(100) == 2
    assert krheritage_detail_failure_limit(1_000) == 20
    assert krheritage_detail_failure_limit(4_000) == 50
    # 50건 미만 run은 상한 0 — 상세 하나만 실패해도 멈춘다(의도).
    assert krheritage_detail_failure_limit(49) == 0


def _marker(index: int, *, kind: str = "SchemaDriftError", transient: bool = False) -> Any:
    return KrHeritageDetailUnavailable(
        ccba_kdcd="11",
        ccba_asno=f"{index:04d}",
        ccba_ctcd="11",
        failure_kind=kind,
        transient=transient,
    )


class _Client:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def load_authoritative_feature_snapshot(
        self, bundles: Any, **kwargs: Any
    ) -> tuple[str, int]:
        self.calls.append({"bundles": list(bundles), **kwargs})
        return "loaded", 0


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    records: list[Any] | BaseException,
    *,
    client: Any = None,
) -> tuple[Any, list[list[Any]], list[dict[str, Any]], list[str]]:
    client = _Client() if client is None else client
    transformed: list[list[Any]] = []
    reported: list[dict[str, Any]] = []
    warnings: list[str] = []

    async def _records(_context: Any, _key: str) -> list[Any]:
        if isinstance(records, BaseException):
            raise records
        return records

    async def _fetched(_context: Any) -> datetime:
        return datetime.now(UTC)

    async def _transform(_context: Any, _fn: Any, items: Any, **_kwargs: Any) -> list[Any]:
        transformed.append(list(items))
        # 변환 대역: bundle 자리에 원천 표식을 그대로 둔다(적재 호출 인자만 본다).
        return list(items)

    async def _load(_context: Any, **kwargs: Any) -> Any:
        return await kwargs["load_all"](kwargs["bundles"], None)

    monkeypatch.setattr(assets, "_record_list", _records)
    monkeypatch.setattr(assets, "_fetched_at", _fetched)
    monkeypatch.setattr(assets, "_transform_reusing_geo", _transform)
    monkeypatch.setattr(assets, "_load", _load)
    monkeypatch.setattr(assets, "_reverse_geocoder", lambda _c: None)
    monkeypatch.setattr(assets, "_address_geocoder", lambda _c: None)
    monkeypatch.setattr(assets, "_resource_object", lambda _c, _k: client)
    monkeypatch.setattr(
        assets, "_add_output_metadata", lambda _c, metadata: reported.append(dict(metadata))
    )
    return client, transformed, reported, warnings


def test_a_failed_detail_is_not_loaded_and_its_feature_is_left_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """좌표 없는 장소의 상세가 실패해도 feature_id가 바뀌지 않고 은퇴되지 않는다.

    목록 행으로 다른 feature_id의 행을 만들지 않는다 — 그 장소는 이번 적재 입력에서 빠지고, 적재는
    부재 은퇴 없이(``retire_geometryless_areas``만) 돌아 기존 Feature를 그대로 둔다.
    """

    good = [SimpleNamespace(detail=i) for i in range(99)]
    records: list[Any] = [*good, _marker(99)]
    client, transformed, reported, warnings = _wire(monkeypatch, records)
    context = SimpleNamespace(
        log=SimpleNamespace(warning=warnings.append, info=lambda *_a, **_k: None)
    )

    assert asyncio.run(assets.run_feature_place_krheritage_items(context)) == "loaded"

    assert transformed == [good]
    (call,) = client.calls
    assert call["bundles"] == good
    assert call["retire_geometryless_areas"] is True
    assert not call.get("retire_absent_from_snapshot", False)
    # 부재 은퇴를 켜는 날을 위해 실패 장소를 유지 entity로 늘 넘긴다(지금은 쓰이지 않는다).
    assert call["retained_source_entity_ids"] == frozenset({"11-0099-11"})
    assert reported[0]["krheritage_detail_unavailable_count"] == 1
    assert reported[0]["krheritage_detail_unavailable_keys"] == ["11-0099-11"]
    assert len(warnings) == 1


def test_drift_dominated_failures_over_the_cap_fail_without_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records: list[Any] = [SimpleNamespace(detail=i) for i in range(97)] + [
        _marker(97), _marker(98), _marker(99, kind="ReadTimeout", transient=True)
    ]
    client, transformed, _reported, _warnings = _wire(monkeypatch, records)

    with pytest.raises(Failure) as caught:
        asyncio.run(assets.run_feature_place_krheritage_items(SimpleNamespace()))

    assert caught.value.allow_retries is False
    assert "형식 변경" in str(caught.value.description)
    assert transformed == []
    assert client.calls == []
    metadata = {key: value.value for key, value in caught.value.metadata.items()}
    assert metadata["krheritage_detail_unavailable_count"] == 3
    assert metadata["krheritage_detail_unavailable_kinds"] == "ReadTimeout=1, SchemaDriftError=2"


def test_transient_dominated_failures_over_the_cap_keep_step_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records: list[Any] = [SimpleNamespace(detail=i) for i in range(97)] + [
        _marker(97, kind="ReadTimeout", transient=True),
        _marker(98, kind="HTTPStatusError", transient=True),
        _marker(99),
    ]
    client, transformed, _reported, _warnings = _wire(monkeypatch, records)

    with pytest.raises(Failure) as caught:
        asyncio.run(assets.run_feature_place_krheritage_items(SimpleNamespace()))

    # 원천 장애다 — step 재시도(60·180·420초)가 지나갈 수 있다. "형식 변경"이라고 말하지 않는다.
    assert caught.value.allow_retries is True
    assert "형식 변경" not in str(caught.value.description)
    assert transformed == []
    assert client.calls == []


class _Session:
    """``AsyncKorTravelMapClient`` 적재 transaction 대역(부재 은퇴 가드 단위 시험과 같다)."""

    def __init__(self) -> None:
        self.info: dict[str, Any] = {}

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield


class _Bundle:
    def __init__(self, entity_id: str) -> None:
        self.source_record = SimpleNamespace(source_entity_id=entity_id)




def test_enabling_absent_retirement_does_not_retire_failed_detail_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """누가 부재 은퇴를 켜도 상세 실패 장소는 은퇴되지 않는다 — 실제 client의 부재 판정으로 본다.

    상세 실패 장소는 snapshot에 있었지만 싣지 못한 entity다. 유지 entity로 넘기지 않으면 부재
    은퇴가 일시 실패 한 번에 그 장소를 내린다(다음 정상 run이 되살리는 flap, PinVi 저장 장소 끊김).
    운영 코드에는 부재 은퇴를 켜는 스위치가 없다 — 여기서만 client 호출의 은퇴 방식을 바꿔 본다.
    """

    # 저장된 장소: 이번에 실은 99건 + 상세가 실패한 0099 + 원천에서 정말 사라진 9999.
    stored = {f"11-{i:04d}-11" for i in range(100)} | {"11-9999-11"}
    retired: set[str] = set()
    retire_modes: list[str] = []

    async def _load_bundles(_session: Any, _bundles: Any, *, geo: Any = None) -> FeatureLoadResult:
        return FeatureLoadResult()

    async def _retire_absent(_session: Any, **kwargs: Any) -> int:
        retire_modes.append("absent")
        gone = stored - set(kwargs["snapshot_source_entity_ids"])
        retired.update(gone)
        return len(gone)

    async def _retire_geometryless(_session: Any, **_kwargs: Any) -> int:
        retire_modes.append("geometryless")
        return 0

    async def _capture(_session: Any, **_kwargs: Any) -> FeatureLoadResult:
        return FeatureLoadResult()

    monkeypatch.setattr("kortravelmap.client.load_bundles", _load_bundles)
    monkeypatch.setattr(
        "kortravelmap.client.retire_features_absent_from_snapshot", _retire_absent
    )
    monkeypatch.setattr(
        "kortravelmap.client.retire_geometryless_area_features_by_source", _retire_geometryless
    )
    monkeypatch.setattr("kortravelmap.client.capture_provider_curation_input", _capture)
    client = AsyncKorTravelMapClient(object())  # type: ignore[arg-type]
    client._session_factory = _Session  # type: ignore[assignment]  # noqa: SLF001
    real_load = client.load_authoritative_feature_snapshot

    async def _absent_retiring_load(bundles: Any, **kwargs: Any) -> Any:
        # asset이 넘긴 그대로에서 은퇴 방식만 부재 은퇴로 바꾼다(유지 entity는 asset 값 그대로).
        kwargs["retire_geometryless_areas"] = False
        kwargs["retire_absent_from_snapshot"] = True
        return await real_load(bundles, **kwargs)

    monkeypatch.setattr(client, "load_authoritative_feature_snapshot", _absent_retiring_load)

    good = [_Bundle(f"11-{i:04d}-11") for i in range(99)]
    _wire(monkeypatch, [*good, _marker(99)], client=client)
    context = SimpleNamespace(
        log=SimpleNamespace(warning=lambda *_a, **_k: None, info=lambda *_a, **_k: None)
    )

    asyncio.run(assets.run_feature_place_krheritage_items(context))

    assert retire_modes == ["absent"]
    assert retired == {"11-9999-11"}  # 상세 실패 0099는 남는다


def _no_boundary_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """호출 단위 재시도(수십 초 backoff)를 걷어 낸다 — 실패 하나 = 재시도를 다 쓴 실패 하나."""

    async def _once(call: Callable[[], Awaitable[Any]], **_kwargs: Any) -> Any:
        return await call()

    monkeypatch.setattr(provider_fetchers, "provider_call_with_retry", _once)


async def test_a_whole_source_outage_stops_the_fetch_at_the_absolute_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_boundary_retry(monkeypatch)
    search = _install(monkeypatch, lambda _i: ConnectionError("khs.go.kr down"), total=4_000)

    with pytest.raises(KrHeritageDetailOutage) as caught:
        [record async for record in fetch_krheritage_items(_settings())]

    # ~4,000건을 다 부르지 않고 51번째 실패에서 멈춘다.
    assert search.detail_calls == KRHERITAGE_DETAIL_FAILURE_MAX + 1
    outage = caught.value
    assert len(outage.failed) == KRHERITAGE_DETAIL_FAILURE_MAX + 1
    assert outage.attempted == KRHERITAGE_DETAIL_FAILURE_MAX + 1
    assert all(record.transient for record in outage.failed)


async def test_scattered_failures_past_the_absolute_cap_stop_the_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """연속이 아니어도 누적 실패가 절대 상한(50)을 넘으면 어떤 run 크기에서도 상한 초과다."""

    _no_boundary_retry(monkeypatch)
    search = _install(
        monkeypatch,
        lambda i: SchemaDriftError("no key") if i % 2 == 0 else None,
        total=4_000,
    )

    with pytest.raises(KrHeritageDetailOutage) as caught:
        [record async for record in fetch_krheritage_items(_settings())]

    outage = caught.value
    assert len(outage.failed) == KRHERITAGE_DETAIL_FAILURE_MAX + 1
    assert search.detail_calls == 2 * KRHERITAGE_DETAIL_FAILURE_MAX + 1
    assert not any(record.transient for record in outage.failed)


@pytest.mark.parametrize(
    "error",
    [ConnectionError("blip"), SchemaDriftError("HTML 200 점검 page")],
    ids=["transient-cluster", "drift-cluster"],
)
def test_a_cluster_of_consecutive_failures_under_the_cap_still_loads(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    """몰려 난 실패 30건(점검 page·짧은 망 장애)은 누적 상한 안이면 멈추지 않고 적재한다."""

    _no_boundary_retry(monkeypatch)
    _install(
        monkeypatch,
        lambda i: error if 1_000 <= i < 1_030 else None,
        total=4_000,
    )

    async def _fetch_all() -> list[Any]:
        return [record async for record in fetch_krheritage_items(_settings())]

    records = asyncio.run(_fetch_all())

    assert len(records) == 4_000
    assert sum(isinstance(r, KrHeritageDetailUnavailable) for r in records) == 30

    client, transformed, reported, warnings = _wire(monkeypatch, records)
    context = SimpleNamespace(
        log=SimpleNamespace(warning=warnings.append, info=lambda *_a, **_k: None)
    )
    assert asyncio.run(assets.run_feature_place_krheritage_items(context)) == "loaded"
    (call,) = client.calls
    assert len(call["bundles"]) == 3_970
    assert len(call["retained_source_entity_ids"]) == 30
    assert reported[0]["krheritage_detail_unavailable_limit"] == 50


@pytest.mark.parametrize(
    ("transient", "retryable"),
    [(True, True), (False, False)],
    ids=["transient-outage-retries", "drift-outage-does-not-retry"],
)
def test_an_early_abort_fails_the_asset_with_the_cap_classification(
    monkeypatch: pytest.MonkeyPatch, transient: bool, retryable: bool
) -> None:
    from kortravelmap.dagster.quota_exhaustion import raise_terminal_if_provider_schema_drift

    kind = "ConnectError" if transient else "SchemaDriftError"
    count = KRHERITAGE_DETAIL_FAILURE_MAX + 1
    failed = [_marker(i, kind=kind, transient=transient) for i in range(count)]
    outage = KrHeritageDetailOutage(failed, attempted=count)
    client, transformed, _reported, _warnings = _wire(monkeypatch, outage)

    with pytest.raises(Failure) as caught:
        asyncio.run(assets.run_feature_place_krheritage_items(SimpleNamespace()))

    assert caught.value.allow_retries is retryable
    assert ("형식 변경" in str(caught.value.description)) is not retryable
    assert caught.value.__cause__ is outage
    assert transformed == []
    assert client.calls == []
    metadata = {key: value.value for key, value in caught.value.metadata.items()}
    assert metadata["krheritage_detail_unavailable_count"] == count
    assert metadata["krheritage_detail_attempted_before_abort"] == count
    # run의 실제 상한과 헷갈리지 않게 fetcher 문턱은 다른 이름이다.
    assert metadata["krheritage_detail_abort_threshold"] == KRHERITAGE_DETAIL_FAILURE_MAX
    assert "krheritage_detail_unavailable_limit" not in metadata
    # 실행 경계의 drift 판정이 일시 장애 중단을 재시도 없음으로 뒤집지 않는다(원 예외가 없다).
    raise_terminal_if_provider_schema_drift(caught.value)
