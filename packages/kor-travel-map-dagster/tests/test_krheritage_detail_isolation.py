"""국가유산 상세 하나의 실패를 장소 하나로 가둔다(목록 행으로 싣기·상한·재시도 없음).

krheritage ``cd5f90a``부터 상세의 형식 변경(``<item>`` 없는 응답)·HTML 오류 page가 예외다. 적재는
authoritative snapshot이라 실패한 장소를 **빼면** 안 된다 — 목록 행으로 싣고 표시한다. 실패가
상한을 넘으면 원천 형식 변경으로 보고 적재 전에 재시도 없이 멈춘다.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from dagster import Failure
from kortravelmap.providers.krheritage import (
    HERITAGE_DETAIL_UNAVAILABLE_KEY,
    KrHeritageDetailUnavailable,
    heritage_items_to_bundles,
)
from kortravelmap.settings import KorTravelMapSettings

import kortravelmap.dagster.assets as assets
from kortravelmap.dagster.assets import krheritage_detail_failure_limit
from kortravelmap.dagster.provider_fetchers import fetch_krheritage_items

pytestmark = pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)


class SchemaDriftError(Exception):
    """krheritage ``SchemaDriftError`` 대역 — 모듈로 provider 오류 계열을 가른다."""


SchemaDriftError.__module__ = "krheritage.exceptions"


def _summary(index: int) -> SimpleNamespace:
    return SimpleNamespace(
        key=SimpleNamespace(
            ccba_kdcd="11",
            ccba_asno=f"{index:04d}",
            ccba_ctcd="11",
            natural_key=f"11-{index:04d}-11",
        ),
        name_ko=f"숭례문{index}",
        category="유적건조물",
        region="서울",
        sigungu="중구",
        owner="중구청",
        longitude=126.975,
        latitude=37.559,
    )


def _detail(index: int) -> SimpleNamespace:
    return SimpleNamespace(
        **vars(_summary(index)),
        location_text="서울 중구 세종대로 40",
        designated_at="19621220",
        image_url="https://example.test/a.jpg",
        content="설명",
        images=(),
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
        return _detail(index)


def _install(
    monkeypatch: pytest.MonkeyPatch, failures: dict[int, BaseException], total: int = 3
) -> None:
    class _Client:
        def __init__(self, **_kwargs: Any) -> None:
            self.search = _Search(failures, total)

        async def aclose(self) -> None:
            return None

    module = ModuleType("krheritage")
    module.__dict__["HeritageClient"] = _Client
    monkeypatch.setitem(sys.modules, "krheritage", module)


def _settings() -> KorTravelMapSettings:
    return KorTravelMapSettings(
        krheritage_kind_codes="11", allow_unverified_heritage_images=False
    )


async def test_one_drifted_detail_is_loaded_from_its_list_row_and_flagged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, {1: SchemaDriftError("no key for declared fields")})

    records = [record async for record in fetch_krheritage_items(_settings())]

    # 장소는 빠지지 않는다 — snapshot에 남아 은퇴되지 않는다.
    assert [record.key.ccba_asno for record in records] == ["0000", "0001", "0002"]
    failed = records[1]
    assert isinstance(failed, KrHeritageDetailUnavailable)
    assert failed.detail_unavailable == "SchemaDriftError"
    assert failed.content is None
    assert failed.location_text is None

    bundles = await heritage_items_to_bundles(records, fetched_at=datetime.now(UTC))

    assert len(bundles) == 3
    flagged = bundles[1]
    assert flagged.source_record.source_entity_id == "11-0001-11"
    assert flagged.source_record.raw_data[HERITAGE_DETAIL_UNAVAILABLE_KEY] == "SchemaDriftError"
    assert flagged.feature.detail.payload[HERITAGE_DETAIL_UNAVAILABLE_KEY] == "SchemaDriftError"
    assert flagged.feature.name == "숭례문1"
    # 상세를 받은 장소에는 표시가 없다.
    assert HERITAGE_DETAIL_UNAVAILABLE_KEY not in bundles[0].source_record.raw_data


async def test_a_non_provider_exception_is_re_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, {0: TypeError("Map 쪽 결함")})

    with pytest.raises(TypeError, match="Map 쪽 결함"):
        [record async for record in fetch_krheritage_items(_settings())]


def test_failure_limit_is_two_percent_capped_at_fifty() -> None:
    assert krheritage_detail_failure_limit(100) == 2
    assert krheritage_detail_failure_limit(1_000) == 20
    assert krheritage_detail_failure_limit(4_000) == 50
    assert krheritage_detail_failure_limit(10) == 0


def _context() -> Any:
    return SimpleNamespace(
        log=SimpleNamespace(warning=lambda *_a, **_k: None, info=lambda *_a, **_k: None),
        add_output_metadata=lambda _metadata: None,
    )


def test_budget_exceeded_fails_without_retry_before_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records: list[Any] = [_detail(i) for i in range(97)] + [
        KrHeritageDetailUnavailable(_summary(97 + i), failure_kind="SchemaDriftError")
        for i in range(3)
    ]

    async def _records(_context: Any, _key: str) -> list[Any]:
        return records

    async def _never(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("상한을 넘으면 변환·적재 전에 멈춰야 한다")

    monkeypatch.setattr(assets, "_record_list", _records)
    monkeypatch.setattr(assets, "_fetched_at", _never)
    monkeypatch.setattr(assets, "_transform_reusing_geo", _never)
    monkeypatch.setattr(assets, "_load", _never)

    with pytest.raises(Failure) as caught:
        asyncio.run(assets.run_feature_place_krheritage_items(_context()))

    # 100건 중 3건(상한 2) — 형식 변경으로 본다. 같은 응답이라 step 재시도도 사지 않는다.
    assert caught.value.allow_retries is False
    metadata = {key: value.value for key, value in caught.value.metadata.items()}
    assert metadata["krheritage_detail_unavailable_count"] == 3
    assert metadata["krheritage_detail_unavailable_kinds"] == "SchemaDriftError=3"


def test_failures_within_budget_are_reported_and_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records: list[Any] = [_detail(i) for i in range(99)] + [
        KrHeritageDetailUnavailable(_summary(99), failure_kind="PayloadParseError")
    ]
    reported: list[dict[str, Any]] = []
    warnings: list[str] = []
    loaded: list[int] = []

    async def _records(_context: Any, _key: str) -> list[Any]:
        return records

    async def _fetched(_context: Any) -> datetime:
        return datetime.now(UTC)

    async def _transform(_context: Any, _fn: Any, items: Any, **_kwargs: Any) -> list[Any]:
        return list(items)

    async def _load(_context: Any, **kwargs: Any) -> str:
        loaded.append(len(kwargs["bundles"]))
        return "loaded"

    monkeypatch.setattr(assets, "_record_list", _records)
    monkeypatch.setattr(assets, "_fetched_at", _fetched)
    monkeypatch.setattr(assets, "_transform_reusing_geo", _transform)
    monkeypatch.setattr(assets, "_load", _load)
    monkeypatch.setattr(assets, "_reverse_geocoder", lambda _c: None)
    monkeypatch.setattr(assets, "_address_geocoder", lambda _c: None)
    monkeypatch.setattr(assets, "_resource_object", lambda _c, _k: None)
    monkeypatch.setattr(
        assets, "_add_output_metadata", lambda _c, metadata: reported.append(dict(metadata))
    )
    context = SimpleNamespace(
        log=SimpleNamespace(warning=warnings.append, info=lambda *_a, **_k: None)
    )

    assert asyncio.run(assets.run_feature_place_krheritage_items(context)) == "loaded"

    assert loaded == [100]
    assert reported == [
        {
            "krheritage_detail_unavailable_count": 1,
            "krheritage_detail_unavailable_kinds": "PayloadParseError=1",
            "krheritage_detail_unavailable_limit": 2,
        }
    ]
    assert len(warnings) == 1
    assert "PayloadParseError" in warnings[0]
