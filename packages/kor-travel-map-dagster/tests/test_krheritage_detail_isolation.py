"""국가유산 상세 하나의 실패를 장소 하나로 가둔다(싣지 않기·기존 Feature 유지·상한).

krheritage ``cd5f90a``부터 상세의 형식 변경(``<item>`` 없는 응답)·HTML 오류 page가 예외다.
실패한 장소를 목록 행으로 실으면 ``feature_id``(법정동 포함)가 바뀔 수 있다 — 원천 좌표가 없는
장소는 상세의 소재지로 법정동을 얻기 때문이다. 그래서 이번 run에서 **싣지 않고** 기존 Feature를
그대로 둔다(이 적재는 부재 은퇴를 하지 않는다). 실패가 상한을 넘으면 적재 전에 멈춘다.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import Failure
from pydantic import BaseModel, ValidationError

import kortravelmap.dagster.assets as assets
from kortravelmap.dagster.assets import krheritage_detail_failure_limit
from kortravelmap.dagster.provider_fetchers import (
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


class _Search:
    def __init__(self, failures: dict[int, BaseException], total: int) -> None:
        self.failures = failures
        self.total = total

    async def list(self, *, page_size: int = 100, page: int = 1, **_filters: Any) -> Any:
        start = (page - 1) * page_size
        items = [_summary(i) for i in range(start, min(start + page_size, self.total))]
        return SimpleNamespace(items=items, total=self.total)

    async def details(self, ccba_kdcd: str, ccba_asno: str, ccba_ctcd: str) -> Any:
        index = int(ccba_asno)
        if index in self.failures:
            raise self.failures[index]
        return SimpleNamespace(detail=index)


def _install(monkeypatch: pytest.MonkeyPatch, failures: dict[int, BaseException]) -> None:
    class _Client:
        def __init__(self, **_kwargs: Any) -> None:
            self.search = _Search(failures, 3)

        async def aclose(self) -> None:
            return None

    module = ModuleType("krheritage")
    module.__dict__["HeritageClient"] = _Client
    monkeypatch.setitem(sys.modules, "krheritage", module)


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
    monkeypatch: pytest.MonkeyPatch, records: list[Any]
) -> tuple[_Client, list[list[Any]], list[dict[str, Any]], list[str]]:
    client = _Client()
    transformed: list[list[Any]] = []
    reported: list[dict[str, Any]] = []
    warnings: list[str] = []

    async def _records(_context: Any, _key: str) -> list[Any]:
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
