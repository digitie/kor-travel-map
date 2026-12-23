"""Provider public client live fetcher + live resource 단위 테스트 (T-RV-04b)."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from types import ModuleType, SimpleNamespace
from typing import Any, cast

import pytest
from kortravelmap.providers.visitkorea import festival_window_start
from kortravelmap.settings import KorTravelMapSettings
from pydantic import BaseModel, ConfigDict, Field, SecretStr

import kortravelmap.dagster.provider_fetchers as provider_fetchers
from kortravelmap.dagster.feature_operation_tracking import (
    FeatureOperationExecutionGuard,
)
from kortravelmap.dagster.provider_fetchers import (
    KhoaBeachSnapshotIncomplete,
    ProviderCredentialMissing,
    StandardFileSnapshotIncomplete,
    VisitKoreaFestivalSnapshotIncomplete,
    fetch_khoa_beaches,
    fetch_knps_geometry_records,
    fetch_knps_point_records,
    fetch_kor_travel_concierge_youtube_features,
    fetch_krforest_arboretums,
    fetch_krforest_landslide_forecast_issues,
    fetch_krforest_recreation_forests,
    fetch_krheritage_events,
    fetch_krheritage_items,
    fetch_mois_license_records,
    fetch_standard_city_parks,
    fetch_standard_museums,
    fetch_standard_parking_lots,
    fetch_standard_rural_experience_villages,
    fetch_standard_special_streets,
    fetch_standard_tourist_attractions,
    fetch_standard_traditional_markets,
    fetch_visitkorea_festivals,
    without_representative_name,
)
from kortravelmap.dagster.provider_pagination import (
    ProviderPaginationOverrun,
    ProviderPaginationStalled,
)
from kortravelmap.dagster.resources import (
    PROVIDER_RECORD_RESOURCE_DEFINITIONS,
    PROVIDER_RECORD_RESOURCE_SPECS,
    build_provider_record_guard_resource,
    build_provider_record_live_resource,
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


def _guarded_init_resource_context() -> Any:
    return SimpleNamespace(
        resource_config={},
        resources=SimpleNamespace(
            feature_operation_guard=_PANEL_GUARD,
            kor_travel_map_client=_PANEL_CLIENT,
        ),
        instance=_PANEL_INSTANCE,
        run=SimpleNamespace(job_name="panel_only_job", run_id=_PANEL_RUN_ID),
    )


#: data.go.kr 서비스키를 요구하는 resource의 대표. 표준데이터는 2026-11-10부터
#: 공개 파일(키 없음)이라 국가유산 행사를 쓴다.
_DATAGOKR_SPEC = {
    spec.resource_key: spec for spec in PROVIDER_RECORD_RESOURCE_SPECS
}["krheritage_events"]


class _FakeKrtourAiAgentResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeKrtourAiAgentAsyncClient:
    payloads: list[dict[str, Any]] = []
    instances: list[_FakeKrtourAiAgentAsyncClient] = []

    def __init__(
        self,
        *,
        base_url: str,
        timeout: float,
        headers: dict[str, str],
    ) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.headers = headers
        self.calls: list[tuple[str, dict[str, str | int]]] = []
        self.closed = False
        _FakeKrtourAiAgentAsyncClient.instances.append(self)

    async def __aenter__(self) -> _FakeKrtourAiAgentAsyncClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self.closed = True

    async def get(
        self,
        path: str,
        *,
        params: dict[str, str | int],
    ) -> _FakeKrtourAiAgentResponse:
        self.calls.append((path, dict(params)))
        index = len(self.calls) - 1
        return _FakeKrtourAiAgentResponse(type(self).payloads[index])


def _install_fake_kor_travel_concierge_httpx(
    monkeypatch: pytest.MonkeyPatch,
    payloads: list[dict[str, Any]],
) -> type[_FakeKrtourAiAgentAsyncClient]:
    _FakeKrtourAiAgentAsyncClient.payloads = payloads
    _FakeKrtourAiAgentAsyncClient.instances = []
    monkeypatch.setattr(
        provider_fetchers.httpx,
        "AsyncClient",
        _FakeKrtourAiAgentAsyncClient,
    )
    return _FakeKrtourAiAgentAsyncClient


class _FakeStandardPage:
    """datagokr ``StandardPage``의 종료 판정에 필요한 최소 표면."""

    def __init__(self, items: list[object], total_count: int) -> None:
        self.items = items
        self.total_count = total_count


class _FakeStandardService:
    """datagokr 표준데이터 service — **``list`` 페이지 표면**을 흉내낸다.

    Map은 provider의 ``iter_all()``을 더 이상 쓰지 않는다. 그 구현이 짧은 페이지를
    무조건 마지막 페이지로 읽는데(`b8f1254`), 같은 릴리스의 행 단위
    ``except ValidationError: continue``와 겹치면 기형 행 하나가 목록을 조용히
    끊기 때문이다. Map은 ``total_count``가 권위인 자기 페이지네이터로 옮겼고,
    fake도 그 표면을 들어야 그 변화를 잴 수 있다.
    """

    def __init__(self, records: list[object]) -> None:
        self._records = records
        self.pages: list[int] = []

    async def list(
        self, *, page_no: int = 1, num_of_rows: int = 1000, **_filters: Any
    ) -> _FakeStandardPage:
        self.pages.append(page_no)
        start = (page_no - 1) * num_of_rows
        return _FakeStandardPage(
            list(self._records[start : start + num_of_rows]), len(self._records)
        )


class _FakeStandardFileService(_FakeStandardService):
    """공개 파일 표면(``iter_file_pages``)까지 흉내낸다 — 전통시장·특화거리(키 없음)."""

    def __init__(self, records: list[object], *, declared: int | None = None) -> None:
        super().__init__(records)
        self._declared = len(records) if declared is None else declared
        self.file_reads = 0

    async def iter_file_pages(self) -> Any:
        self.file_reads += 1
        if self._records:
            yield _FakeStandardPage(list(self._records), self._declared)


#: 이름은 유지한다 — 호출부(테스트)가 그대로 읽히게.
_FakeMuseumArtService = _FakeStandardService


def _park_row(
    manage_no: str | None, name: str, *, reference: str = "2026-09-22", raw: Any = None
) -> Any:
    """도시공원 fetcher가 키를 만들 수 있는 최소 행(``PublicCityPark`` 모양)."""
    from types import SimpleNamespace

    return SimpleNamespace(
        manage_no=manage_no,
        park_nm=name,
        rdnmadr=None,
        lnmadr="서울특별시 용산구 효창동 255",
        latitude=37.5,
        longitude=127.0,
        reference_date=date.fromisoformat(reference),
        raw=raw if raw is not None else {"PARK_NM": name, "MANAGE_NO": manage_no},
    )


class _FakeDataGoKrClient:
    instances: list[_FakeDataGoKrClient] = []

    def __init__(self, *, api_key: str | None = None, **_kwargs: Any) -> None:
        self.api_key = api_key
        self.closed = False
        self.museum_art = _FakeStandardFileService([object(), object(), object()])
        self.tourist_attraction = _FakeStandardFileService([object(), object()])
        self.parking = _FakeStandardFileService([object(), object(), object(), object()])
        self.special_street = _FakeStandardFileService([object(), object()])
        self.traditional_market = _FakeStandardFileService([object(), object(), object()])
        self.city_park = _FakeStandardFileService(
            [_park_row("1", "가공원"), _park_row("2", "나공원")]
        )
        async def empty_files(slug: str) -> Any:
            for row in []:
                yield row

        self.file_data = SimpleNamespace(iter_file_all=empty_files)
        self.rural_experience_village = _FakeStandardFileService([object(), object()])
        self.recreation_forest = _FakeStandardFileService([object(), object()])
        _FakeDataGoKrClient.instances.append(self)

    async def aclose(self) -> None:
        self.closed = True


def _install_fake_datagokr(monkeypatch: pytest.MonkeyPatch) -> type[_FakeDataGoKrClient]:
    _FakeDataGoKrClient.instances = []
    module = ModuleType("datagokr")
    module.__dict__["DataGoKrClient"] = _FakeDataGoKrClient
    monkeypatch.setitem(sys.modules, "datagokr", module)
    return _FakeDataGoKrClient


async def test_kor_travel_concierge_youtube_fetch_paginates_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_kor_travel_concierge_httpx(
        monkeypatch,
        [
            {"items": [{"id": 1}], "next_cursor": "c2", "has_more": True},
            {"items": [{"id": 2}], "next_cursor": None, "has_more": False},
        ],
    )
    settings = KorTravelMapSettings(
        kor_travel_concierge_base_url="https://kor-travel-concierge.example",
        kor_travel_concierge_api_key=SecretStr("concierge-read-key"),
    )

    records = [
        item async for item in fetch_kor_travel_concierge_youtube_features(settings)
    ]

    assert records == [{"id": 1}, {"id": 2}]
    assert len(fake.instances) == 1
    client = fake.instances[0]
    assert client.base_url == "https://kor-travel-concierge.example"
    assert client.headers == {"X-API-Key": "concierge-read-key"}
    assert client.closed is True
    # 기본 endpoint는 ``changes`` — cursor 없이 시작하면 후보당 1행 ledger 전체
    # (upsert/reject/tombstone)를 재생해 철회 전파까지 포함한 full sync가 된다.
    # ``snapshot``은 active upsert만 반환해 reject/tombstone이 영구 미전파된다.
    assert client.calls == [
        ("/api/v1/features/changes", {"limit": 200}),
        ("/api/v1/features/changes", {"limit": 200, "cursor": "c2"}),
    ]


async def test_kor_travel_concierge_youtube_fetch_snapshot_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``snapshot``은 opt-in — 철회 전파가 필요 없는 일회성 초기 적재 검증용."""
    fake = _install_fake_kor_travel_concierge_httpx(
        monkeypatch,
        [{"items": [], "next_cursor": None, "has_more": False}],
    )
    settings = KorTravelMapSettings(
        kor_travel_concierge_base_url="https://kor-travel-concierge.example",
        kor_travel_concierge_api_key=SecretStr("concierge-read-key"),
        kor_travel_concierge_feature_sync_endpoint="snapshot",
    )

    _ = [item async for item in fetch_kor_travel_concierge_youtube_features(settings)]

    assert fake.instances[0].calls == [
        ("/api/v1/features/snapshot", {"limit": 200}),
    ]


async def test_kor_travel_concierge_youtube_fetch_changes_uses_initial_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_kor_travel_concierge_httpx(
        monkeypatch,
        [{"items": [], "next_cursor": None, "has_more": False}],
    )
    settings = KorTravelMapSettings(
        kor_travel_concierge_base_url="https://kor-travel-concierge.example/",
        kor_travel_concierge_api_key=SecretStr("agent-key"),
        kor_travel_concierge_feature_sync_endpoint="changes",
        kor_travel_concierge_feature_cursor="cursor-1",
        kor_travel_concierge_feature_page_size=50,
    )

    records = [
        item async for item in fetch_kor_travel_concierge_youtube_features(settings)
    ]

    assert records == []
    assert fake.instances[0].base_url == "https://kor-travel-concierge.example"
    assert fake.instances[0].calls == [
        (
            "/api/v1/features/changes",
            {"limit": 50, "cursor": "cursor-1"},
        )
    ]


async def test_kor_travel_concierge_youtube_fetch_raises_when_credential_missing() -> None:
    generator = fetch_kor_travel_concierge_youtube_features(
        KorTravelMapSettings(
            kor_travel_concierge_base_url=None,
            kor_travel_concierge_api_key=SecretStr("agent-key"),
        )
    )

    with pytest.raises(ProviderCredentialMissing):
        await anext(generator)


async def test_kor_travel_concierge_youtube_fetch_requires_api_key() -> None:
    generator = fetch_kor_travel_concierge_youtube_features(
        KorTravelMapSettings(
            kor_travel_concierge_base_url="https://kor-travel-concierge.example",
            kor_travel_concierge_api_key=None,
        )
    )

    with pytest.raises(ProviderCredentialMissing, match="DB read scope 키"):
        await anext(generator)


async def test_kor_travel_concierge_youtube_fetch_raises_on_non_advancing_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C-06 — has_more=true인데 next_cursor가 직전 cursor와 같으면(stall) RuntimeError."""
    _install_fake_kor_travel_concierge_httpx(
        monkeypatch,
        [
            {"items": [{"id": 1}], "next_cursor": "c2", "has_more": True},
            {"items": [{"id": 2}], "next_cursor": "c2", "has_more": True},
        ],
    )
    settings = KorTravelMapSettings(
        kor_travel_concierge_base_url="https://kor-travel-concierge.example",
        kor_travel_concierge_api_key=SecretStr("agent-key"),
    )

    with pytest.raises(RuntimeError, match="이전 cursor와 같다"):
        [item async for item in fetch_kor_travel_concierge_youtube_features(settings)]


async def test_kor_travel_concierge_youtube_fetch_raises_on_missing_next_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C-06 — has_more=true인데 next_cursor가 없으면(None/빈 문자열) RuntimeError."""
    _install_fake_kor_travel_concierge_httpx(
        monkeypatch,
        [{"items": [{"id": 1}], "next_cursor": None, "has_more": True}],
    )
    settings = KorTravelMapSettings(
        kor_travel_concierge_base_url="https://kor-travel-concierge.example",
        kor_travel_concierge_api_key=SecretStr("agent-key"),
    )

    with pytest.raises(RuntimeError, match="next_cursor가 없다"):
        [item async for item in fetch_kor_travel_concierge_youtube_features(settings)]


class _FakeEventService:
    """``by_month`` 표면을 흉내낸다.

    Map은 provider의 ``iter_months()``를 더 이상 쓰지 않는다. 그 안에서 달을 돌면
    이 층이 요청 수를 셀 수 없는데, 비어 있는 달도 요청 1건을 쓰므로 record 수로는
    역산되지 않는다. Map이 창을 소유하고 달마다 부르므로, fake도 그 표면을 들어야
    "달마다 한 번 세는가"를 잴 수 있다.

    이 fake는 첫 달에 record를 전부 주고 나머지 달은 비운다 — 요청 수와 record
    수가 다르다는 사실 자체가 이 변경의 이유이기 때문이다.
    """

    def __init__(self, records: list[object]) -> None:
        self._records = records
        self.calls: list[tuple[int, int]] = []

    # 실물: ``krheritage/services/event.py:21``의 ``async def by_month``.
    async def by_month(self, *, year: int, month: int) -> tuple[object, ...]:
        self.calls.append((year, month))
        if len(self.calls) == 1:
            return tuple(self._records)
        return ()


class _FakeHeritageKey:
    def __init__(self, kind_code: str, index: int) -> None:
        self.ccba_kdcd = kind_code
        self.ccba_asno = f"{index:04d}"
        self.ccba_ctcd = "11"


class _FakeHeritageSummary:
    def __init__(self, kind_code: str, index: int) -> None:
        self.key = _FakeHeritageKey(kind_code, index)
        self.name_ko = f"{kind_code}-{index}"


class _FakeHeritagePage:
    def __init__(self, items: list[object], total: int) -> None:
        self.items = items
        self.total = total


class _FakeHeritageSearchService:
    """국가유산 검색 service — **``list`` + ``details``** 표면을 흉내낸다.

    Map은 provider의 ``iter_all_details()``를 더 이상 쓰지 않는다. 그 안의
    ``iter_pages``가 ``if len(result.items) < page_size: return`` 하나로 끝내는데,
    같은 provider가 복합키 결측 row를 건너뛰므로 둘이 겹치면 목록이 조용히
    끊긴다. Map은 ``PaginatedResult.total``이 권위인 자기 페이지네이터로 옮겼고,
    fake도 그 표면을 들어야 그 변화를 잴 수 있다.
    """

    def __init__(self, details_by_kind: dict[str, list[object]]) -> None:
        self._details_by_kind = details_by_kind
        self.calls: list[tuple[int, str]] = []
        self.image_calls: list[tuple[str, str, str]] = []

    # 실물: ``krheritage/services/search.py:29``의 ``async def list``
    # (keyword-only ``page_size``/``page``/``ccba_*``).
    async def list(
        self, *, page_size: int = 100, page: int = 1, **filters: Any
    ) -> _FakeHeritagePage:
        kind_code = str(filters.get("ccba_kdcd", ""))
        if page == 1:
            self.calls.append((page_size, kind_code))
        details = self._details_by_kind.get(kind_code, [])
        start = (page - 1) * page_size
        window = details[start : start + page_size]
        summaries = [
            _FakeHeritageSummary(kind_code, start + offset)
            for offset in range(len(window))
        ]
        return _FakeHeritagePage(list(summaries), len(details))

    # 실물: ``krheritage/services/search.py:70``의 ``async def details``
    # (``ccba_*`` 3개 위치인자).
    async def details(self, ccba_kdcd: str, ccba_asno: str, ccba_ctcd: str) -> object:
        del ccba_ctcd
        return _FakeHeritageDetail(self._details_by_kind[ccba_kdcd][int(ccba_asno)])

    # 실물: ``krheritage/services/search.py``의 ``async def images``(0.1.2, 같은 위치인자 3개).
    async def images(self, ccba_kdcd: str, ccba_asno: str, ccba_ctcd: str) -> tuple[object, ...]:
        self.image_calls.append((ccba_kdcd, ccba_asno, ccba_ctcd))
        return (f"image-{ccba_kdcd}-{ccba_asno}",)


class _FakeHeritageDetail:
    """상세 대역 — 실물 ``HeritageDetail``처럼 ``model_copy(update=...)``로 이미지를 붙인다."""

    def __init__(self, payload: object, images: tuple[object, ...] = ()) -> None:
        self.payload = payload
        self.images = images

    def model_copy(self, *, update: dict[str, Any]) -> _FakeHeritageDetail:
        return _FakeHeritageDetail(self.payload, update["images"])


class _FakeHeritageClient:
    instances: list[_FakeHeritageClient] = []
    details_by_kind: dict[str, list[object]] = {}

    def __init__(self, *, api_key: str | None = None, **_kwargs: Any) -> None:
        self.api_key = api_key
        self.closed = False
        self.event = _FakeEventService([object(), object()])
        self.search = _FakeHeritageSearchService(type(self).details_by_kind)
        _FakeHeritageClient.instances.append(self)

    # 실물 ``HeritageClient``에 sync ``close``는 없다 — ``aclose``뿐이다
    # (``krheritage/client.py:80``). fetcher의 ``finally``가 부르는 이름과
    # 같아야 "닫혔다"는 단언이 뜻을 갖는다.
    async def aclose(self) -> None:
        self.closed = True


def _install_fake_krheritage(
    monkeypatch: pytest.MonkeyPatch,
    *,
    details_by_kind: dict[str, list[object]] | None = None,
) -> type[_FakeHeritageClient]:
    _FakeHeritageClient.instances = []
    _FakeHeritageClient.details_by_kind = details_by_kind or {}
    module = ModuleType("krheritage")
    module.__dict__["HeritageClient"] = _FakeHeritageClient
    monkeypatch.setitem(sys.modules, "krheritage", module)
    return _FakeHeritageClient


def test_mois_fetch_raises_when_source_db_unset() -> None:
    settings = KorTravelMapSettings(mois_source_db_path=None)

    generator = fetch_mois_license_records(settings)
    with pytest.raises(ProviderCredentialMissing):
        next(generator)


def test_mois_fetch_raises_when_source_db_file_missing(tmp_path: Any) -> None:
    missing = tmp_path / "does-not-exist.sqlite"
    settings = KorTravelMapSettings(mois_source_db_path=str(missing))

    generator = fetch_mois_license_records(settings)
    with pytest.raises(ProviderCredentialMissing):
        next(generator)


def test_mois_fetch_reads_only_the_selected_slugs(tmp_path: Any) -> None:
    """업종 선택(ADR-108)은 SQLite 질의까지 내려간다 — 다른 업종 행은 나오지 않는다."""
    mois_db = pytest.importorskip("mois.db")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    db_file = tmp_path / "mois-source.sqlite"
    setup_engine = create_engine(f"sqlite:///{db_file}")
    mois_db.Base.metadata.create_all(setup_engine)
    with Session(setup_engine) as setup_session:
        for slug, mng_no in (
            ("bakeries", "B-2"),
            ("bakeries", "B-1"),
            ("yacht_marinas", "Y-1"),
            ("general_restaurants", "G-1"),
        ):
            setup_session.add(
                mois_db.PlaceMaster(
                    service_slug=slug, mng_no=mng_no, place_name=mng_no, is_open=True
                )
            )
        setup_session.commit()
    setup_engine.dispose()
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file))

    selected = list(
        fetch_mois_license_records(settings, service_slugs=("yacht_marinas", "bakeries"))
    )

    # 업종은 이름순이 아니라 적재 우선순위 순(레저가 대량 식음보다 먼저), 업종 안은 mng_no 순.
    assert [(r.service_slug, r.mng_no) for r in selected] == [
        ("yacht_marinas", "Y-1"),
        ("bakeries", "B-1"),
        ("bakeries", "B-2"),
    ]
    with pytest.raises(ValueError, match="billiard_halls"):
        next(fetch_mois_license_records(settings, service_slugs=("billiard_halls",)))

    # 운영 우선 업종(settings)이 있으면 그 업종이 맨 앞이다 — plan과 같은 순서 함수.
    prioritized = KorTravelMapSettings(
        mois_source_db_path=str(db_file), mois_load_priority_slugs=("bakeries",)
    )
    assert [
        r.service_slug
        for r in fetch_mois_license_records(
            prioritized, service_slugs=("yacht_marinas", "bakeries")
        )
    ] == ["bakeries", "bakeries", "yacht_marinas"]


def test_mois_fetch_marks_lodging_rows_shadowed_by_an_unselected_earlier_slug(
    tmp_path: Any,
) -> None:
    """관광숙박업만 고른 run도 lodgings의 같은 시설을 알고 가린다(색인은 선택과 무관)."""
    mois_db = pytest.importorskip("mois.db")
    from kortravelmap.providers.mois import ShadowedLicenseRecord
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    db_file = tmp_path / "mois-source.sqlite"
    setup_engine = create_engine(f"sqlite:///{db_file}")
    mois_db.Base.metadata.create_all(setup_engine)
    road = "서울특별시 서초구 신반포로 176 (반포동)"
    with Session(setup_engine) as setup_session:
        setup_session.add_all(
            [
                mois_db.PlaceMaster(
                    service_slug="lodgings", mng_no="L-1", place_name="JW메리어트호텔서울",
                    is_open=True, subtype_name="관광호텔", business_type_name="관광호텔",
                    road_address=road, lon=127.0, lat=37.5,
                ),
                mois_db.PlaceMaster(
                    service_slug="tourist_accommodations", mng_no="T-1",
                    opn_authority_code="3210000",
                    place_name="JW메리어트호텔 서울", is_open=True, subtype_name="관광숙박업",
                    culture_sports_business_type_name="관광숙박업", road_address=road,
                ),
                mois_db.PlaceMaster(
                    service_slug="tourist_accommodations", mng_no="T-2",
                    opn_authority_code="3210000",
                    place_name="다른호텔", is_open=True, subtype_name="관광숙박업",
                    culture_sports_business_type_name="관광숙박업", road_address=road,
                ),
            ]
        )
        setup_session.commit()
    setup_engine.dispose()
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file))

    rows = list(fetch_mois_license_records(settings, service_slugs=("tourist_accommodations",)))

    assert [type(row).__name__ for row in rows] == ["ShadowedLicenseRecord", "PlaceRecord"]
    shadowed = rows[0]
    assert isinstance(shadowed, ShadowedLicenseRecord)
    assert shadowed.record.mng_no == "T-1"
    assert shadowed.winner_source_entity_id == "lodgings::L-1"
    assert rows[1].mng_no == "T-2"


def test_mois_fetch_yields_open_records_and_cleans_up(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    mois_db = pytest.importorskip("mois.db")
    from kortravelmap.providers.mois import PROMOTED_SERVICE_SLUGS
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    slug = sorted(PROMOTED_SERVICE_SLUGS)[0]
    db_file = tmp_path / "mois-source.sqlite"

    # 미리 sync된 Phase A 소스 DB를 흉내: provider 스키마 생성 + open 1행.
    setup_engine = create_engine(f"sqlite:///{db_file}")
    mois_db.Base.metadata.create_all(setup_engine)
    with Session(setup_engine) as setup_session:
        setup_session.add(
            mois_db.PlaceMaster(
                service_slug=slug,
                mng_no="MNG-0001",
                place_name="테스트 업소",
                is_open=True,
            )
        )
        # 영업중이 아닌 행은 iter_open_place_records에서 제외되어야 한다.
        setup_session.add(
            mois_db.PlaceMaster(
                service_slug=slug,
                mng_no="MNG-0002",
                place_name="폐업 업소",
                is_open=False,
            )
        )
        setup_session.commit()
    setup_engine.dispose()

    # engine/session lifecycle을 관찰하기 위해 fetcher가 쓰는 심볼을 delegating
    # proxy로 감싼다(실 query는 그대로 real engine/session에 위임).
    disposed: list[bool] = []
    closed: list[bool] = []
    real_create_engine = provider_fetchers.create_engine
    real_session_cls = provider_fetchers.Session

    class _EngineProxy:
        def __init__(self, engine: Any) -> None:
            self._engine = engine

        def dispose(self, *args: Any, **kwargs: Any) -> Any:
            disposed.append(True)
            return self._engine.dispose(*args, **kwargs)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._engine, name)

    class _SessionProxy:
        def __init__(self, session: Any) -> None:
            self._session = session

        def close(self, *args: Any, **kwargs: Any) -> Any:
            closed.append(True)
            return self._session.close(*args, **kwargs)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._session, name)

    def _spy_create_engine(url: str, *args: Any, **kwargs: Any) -> Any:
        return _EngineProxy(real_create_engine(url, *args, **kwargs))

    def _spy_session(engine: Any, *args: Any, **kwargs: Any) -> Any:
        target = engine._engine if isinstance(engine, _EngineProxy) else engine
        return _SessionProxy(real_session_cls(target, *args, **kwargs))

    monkeypatch.setattr(provider_fetchers, "create_engine", _spy_create_engine)
    monkeypatch.setattr(provider_fetchers, "Session", _spy_session)

    settings = KorTravelMapSettings(mois_source_db_path=str(db_file))
    records = list(fetch_mois_license_records(settings))

    assert len(records) == 1
    assert records[0].service_slug == slug
    assert records[0].mng_no == "MNG-0001"
    assert closed == [True]
    assert disposed == [True]


async def _acollect(agen: AsyncIterator[Any]) -> list[Any]:
    out: list[Any] = []
    async for item in agen:
        out.append(item)
    return out


class _FakeKnpsFiles:
    def __init__(self, records: list[object]) -> None:
        self._records = records
        self.place_calls: list[str] = []
        self.geo_calls: list[str] = []

    async def read_place_records(
        self, key: str, **_kwargs: Any
    ) -> tuple[object, ...]:
        self.place_calls.append(key)
        return tuple(self._records)

    async def read_geo_records(self, key: str, **_kwargs: Any) -> tuple[object, ...]:
        self.geo_calls.append(key)
        return tuple(self._records)


class _FakeKnpsClient:
    instances: list[_FakeKnpsClient] = []
    records: list[object] = []

    def __init__(self, **_kwargs: Any) -> None:
        self.closed = False
        self.files = _FakeKnpsFiles(list(type(self).records))
        _FakeKnpsClient.instances.append(self)

    async def aclose(self) -> None:
        self.closed = True


def _install_fake_knps(
    monkeypatch: pytest.MonkeyPatch, *, records: list[object]
) -> type[_FakeKnpsClient]:
    _FakeKnpsClient.instances = []
    _FakeKnpsClient.records = records
    module = ModuleType("knps")
    module.__dict__["KnpsClient"] = _FakeKnpsClient
    monkeypatch.setitem(sys.modules, "knps", module)
    return _FakeKnpsClient


def test_knps_point_records_fetch_yields_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_knps(monkeypatch, records=[object(), object(), object()])
    settings = KorTravelMapSettings(knps_point_dataset_key="knps_visitor_centers")

    records = asyncio.run(_acollect(fetch_knps_point_records(settings)))

    assert len(records) == 3
    assert len(fake.instances) == 1
    client = fake.instances[0]
    assert client.files.place_calls == ["knps_visitor_centers"]
    assert client.closed is True


def test_knps_geometry_records_fetch_yields_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_knps(monkeypatch, records=[object(), object()])
    settings = KorTravelMapSettings(knps_geometry_dataset_key="knps_trails")

    records = asyncio.run(_acollect(fetch_knps_geometry_records(settings)))

    assert len(records) == 2
    client = fake.instances[0]
    assert client.files.geo_calls == ["knps_trails"]
    assert client.closed is True


def test_knps_point_records_fetch_closes_on_partial_consumption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_knps(monkeypatch, records=[object(), object(), object()])
    settings = KorTravelMapSettings(knps_point_dataset_key="knps_visitor_centers")

    async def _take_one_then_close() -> None:
        agen = fetch_knps_point_records(settings)
        first = await agen.__anext__()
        assert first is not None
        # 조기 종료 시에도 finally의 ``aclose()``가 실행되어 client가 닫혀야 한다.
        await agen.aclose()

    asyncio.run(_take_one_then_close())

    assert fake.instances[0].closed is True


class _FakeForestNoDataError(Exception):
    """``krforest.ForestNoDataError``의 대역 — 실물은 "더 없음"을 예외로 알린다."""


class _FakeForestPage:
    """실물 ``krforest.models.Page``의 필드 계약을 흉내낸다.

    ``total_count``가 없으면 저장소 페이지네이션 헬퍼가 선언 건수로 상한을 유도하지
    못한다. 종전 대역에는 그 필드가 없었고, 그래서 **페이지네이션이 한 번도
    시험되지 않았다** — 라이브러리 ``iter_pages``의 10,000페이지 fallback이
    아무에게도 보이지 않은 이유다.
    """

    def __init__(self, items: list[object], *, total_count: int | None = None) -> None:
        self.items = tuple(items)
        self.total_count = len(items) if total_count is None else total_count


class _FakeForestTravel:
    def __init__(
        self,
        forests: list[object],
        arboretums: list[object],
        *,
        declared_total: int | None = None,
        page_size_override: int | None = None,
    ) -> None:
        self._forests = forests
        self._arboretums = arboretums
        self._declared_total = declared_total
        self._page_size_override = page_size_override
        self.page_calls: list[int] = []

    async def landslide_forecast_issues(
        self, *, page_no: int = 1, num_of_rows: int = 10, **_kwargs: Any
    ) -> _FakeForestPage:
        self.page_calls.append(page_no)
        size = self._page_size_override or num_of_rows
        start = (page_no - 1) * size
        window = self._forests[start : start + size]
        if not window and self._declared_total is None:
            raise _FakeForestNoDataError("no data")
        return _FakeForestPage(
            window,
            total_count=(
                len(self._forests)
                if self._declared_total is None
                else self._declared_total
            ),
        )

    async def recreation_forest_arboretums(
        self, *, name: str | None = None
    ) -> tuple[object, ...]:
        return tuple(self._arboretums)


class _FakeForestClient:
    """대역에 ``iter_pages``가 **없다**.

    프로덕션 코드가 라이브러리 iterator로 되돌아가면 여기서 ``AttributeError``로
    빨개진다. 그것이 의도다 — 라이브러리 iterator는 ``max_pages``를 주지 않으면
    상한을 ``total_count``에서 유도하고, 그 유도가 실패하면 10,000페이지까지 간다.
    """

    instances: list[_FakeForestClient] = []
    forests: list[object] = []
    arboretums: list[object] = []
    declared_total: int | None = None
    page_size_override: int | None = None

    def __init__(self, *, api_key: str | None = None, **_kwargs: Any) -> None:
        self.api_key = api_key
        self.closed = False
        self.travel = _FakeForestTravel(
            list(type(self).forests),
            list(type(self).arboretums),
            declared_total=type(self).declared_total,
            page_size_override=type(self).page_size_override,
        )
        # 페이지 API를 쓰는 krforest dataset은 이제 산사태 예보발령뿐이다(휴양림은 datagokr 공개
        # 파일로 옮겼다) — 같은 대역이 ``safety`` 표면도 맡는다.
        self.safety = self.travel
        _FakeForestClient.instances.append(self)

    async def aclose(self) -> None:
        self.closed = True


def _install_fake_krforest(
    monkeypatch: pytest.MonkeyPatch,
    *,
    forests: list[object],
    arboretums: list[object],
    declared_total: int | None = None,
    page_size_override: int | None = None,
) -> type[_FakeForestClient]:
    _FakeForestClient.instances = []
    _FakeForestClient.forests = forests
    _FakeForestClient.arboretums = arboretums
    _FakeForestClient.declared_total = declared_total
    _FakeForestClient.page_size_override = page_size_override
    module = ModuleType("krforest")
    module.__dict__["ForestClient"] = _FakeForestClient
    module.__dict__["ForestNoDataError"] = _FakeForestNoDataError
    monkeypatch.setitem(sys.modules, "krforest", module)
    return _FakeForestClient


def test_krforest_landslide_raises_when_credential_missing() -> None:
    settings = KorTravelMapSettings(data_go_kr_service_key=None)

    agen = fetch_krforest_landslide_forecast_issues(settings)
    with pytest.raises(ProviderCredentialMissing):
        asyncio.run(agen.__anext__())


def test_krforest_paged_fetch_yields_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_krforest(
        monkeypatch, forests=[object(), object()], arboretums=[]
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("forest-key"))

    records = asyncio.run(_acollect(fetch_krforest_landslide_forecast_issues(settings)))

    assert len(records) == 2
    client = fake.instances[0]
    assert client.api_key == "forest-key"
    assert client.closed is True


def test_krforest_recreation_forests_no_longer_need_a_service_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """휴양림은 datagokr 공개 파일이다 — 키가 없어도 받고, krforest client를 열지 않는다.

    Open API ``tn_pubr_public_rcrfrst_api``는 Map 운영 키·krforest 라이브러리 키 둘 다 403이었다
    (2026-12-02).
    """
    forest = _install_fake_krforest(monkeypatch, forests=[object()], arboretums=[])
    fake = _install_fake_datagokr(monkeypatch)

    settings = KorTravelMapSettings(data_go_kr_service_key=None)

    records = asyncio.run(_acollect(fetch_krforest_recreation_forests(settings)))

    assert len(records) == 2
    assert forest.instances == []
    assert fake.instances[0].recreation_forest.file_reads == 1
    assert fake.instances[0].recreation_forest.pages == []


def test_krforest_paged_fetch_walks_every_page() -> None:
    """선언 건수가 여러 페이지면 전부 걷는다 — 첫 페이지에서 멈추지 않는다."""

    forests = [object() for _ in range(7)]

    def _run(monkeypatch: pytest.MonkeyPatch) -> list[object]:
        fake = _install_fake_krforest(
            monkeypatch, forests=forests, arboretums=[], page_size_override=3
        )
        settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("forest-key"))
        records = asyncio.run(_acollect(fetch_krforest_landslide_forecast_issues(settings)))
        assert fake.instances[0].travel.page_calls == [1, 2, 3]
        return records

    monkeypatch = pytest.MonkeyPatch()
    try:
        records = _run(monkeypatch)
    finally:
        monkeypatch.undo()
    assert len(records) == 7


def test_krforest_paged_fetch_refuses_to_walk_past_the_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """상한을 넘기면 **조용히 자르지 않고** 실패한다.

    upstream이 선언 건수를 거짓으로 크게 말하는 상황을 만든다. 페이지는 계속
    만재로 돌아오므로 짧은 페이지 휴리스틱도 멈추지 않는다 — 이때 상한이 없으면
    요청이 upstream이 말한 숫자를 따라간다.
    """

    forests = [object() for _ in range(1000)]
    _install_fake_krforest(
        monkeypatch,
        forests=forests,
        arboretums=[],
        declared_total=10**9,
        page_size_override=1,
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("forest-key"))

    with pytest.raises(ProviderPaginationOverrun):
        asyncio.run(_acollect(fetch_krforest_landslide_forecast_issues(settings)))


def test_krforest_arboretums_fetch_yields_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_krforest(
        monkeypatch, forests=[], arboretums=[object(), object(), object()]
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("forest-key"))

    records = asyncio.run(_acollect(fetch_krforest_arboretums(settings)))

    assert len(records) == 3
    assert fake.instances[0].closed is True


def test_standard_museums_fetch_closes_client_on_partial_consumption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_datagokr(monkeypatch)
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    async def _take_one_then_close() -> None:
        agen = fetch_standard_museums(settings)
        first = await agen.__anext__()
        assert first is not None
        # 조기 종료 시에도 finally의 ``aclose()``가 실행되어 client가 닫혀야 한다.
        await agen.aclose()

    asyncio.run(_take_one_then_close())

    assert fake.instances[0].closed is True


class _FakeFestivalPage:
    """실물 ``visitkorea.models.Page``의 필드 계약(``items`` + ``total_count`` + ``raw``)."""

    def __init__(
        self,
        items: list[object],
        *,
        total_count: int | None = None,
        raw: dict[str, Any] | None = None,
    ) -> None:
        self.items = tuple(items)
        self.total_count = len(items) if total_count is None else total_count
        self.raw = raw


class _FakeVisitKoreaClient:
    instances: list[_FakeVisitKoreaClient] = []
    items: list[object] = []
    declared_total: int | None = None
    #: 페이지마다 다른 선언 건수(순회 중 목록이 밀린 경우) — 있으면 ``declared_total``보다 먼저.
    declared_by_page: dict[int, int] | None = None
    #: 응답 body에 ``totalCount``를 싣지 않는다(provider는 받은 행 수로 채운다).
    omit_total_count: bool = False
    page_size_override: int | None = None
    never_advances: bool = False

    def __init__(self, *, service_key: str | None = None, **_kwargs: Any) -> None:
        self.service_key = service_key
        self.closed = False
        self.search_calls: list[Any] = []
        self.search_kwargs: list[dict[str, Any]] = []
        self.page_calls: list[int] = []
        _FakeVisitKoreaClient.instances.append(self)

    async def search_festival(
        self, event_start_date: Any, *, page_no: int = 1, num_of_rows: int = 10, **kw: Any
    ) -> _FakeFestivalPage:
        self.search_calls.append(event_start_date)
        self.search_kwargs.append({"num_of_rows": num_of_rows, **kw})
        self.page_calls.append(page_no)
        cls = type(self)
        size = cls.page_size_override or num_of_rows
        effective_page = 1 if cls.never_advances else page_no
        start = (effective_page - 1) * size
        items = cls.items
        declared = len(items) if cls.declared_total is None else cls.declared_total
        if cls.declared_by_page is not None:
            declared = cls.declared_by_page.get(page_no, declared)
        # 실물 `visitkorea.models.Page`는 파싱 전 body를 `raw`로 들고 있다.
        # 대역이 그것을 흉내내지 않으면 `fingerprint`가 늘 None이 되어
        # **전진 검사가 호출 지점에서 한 번도 돌지 않는다**(2차 리뷰 지적).
        raw: dict[str, Any] = {
            "pageNo": effective_page,
            "items": [id(item) for item in items[start : start + size]],
        }
        if not cls.omit_total_count:
            raw["totalCount"] = declared
        return _FakeFestivalPage(items[start : start + size], total_count=declared, raw=raw)

    # ``iter_pages``는 일부러 두지 않는다 — 라이브러리 iterator는 ``max_pages``가
    # 없으면 상한이 없다. 프로덕션이 그쪽으로 되돌아가면 AttributeError로 빨개진다.

    # 실물 ``visitkorea.KrTourApiClient``의 정리 메서드는 ``async def aclose``
    # 하나다(``visitkorea/client.py:157``; 동기 ``close``는 없다). 대역에 동기
    # ``close``를 남겨 두면 fetcher가 동기 정리로 되돌아가도 초록이 된다.
    async def aclose(self) -> None:
        self.closed = True


def _install_fake_visitkorea(
    monkeypatch: pytest.MonkeyPatch,
    *,
    items: list[object],
    declared_total: int | None = None,
    declared_by_page: dict[int, int] | None = None,
    omit_total_count: bool = False,
    page_size_override: int | None = None,
    never_advances: bool = False,
) -> type[_FakeVisitKoreaClient]:
    _FakeVisitKoreaClient.instances = []
    _FakeVisitKoreaClient.items = items
    _FakeVisitKoreaClient.declared_total = declared_total
    _FakeVisitKoreaClient.declared_by_page = declared_by_page
    _FakeVisitKoreaClient.omit_total_count = omit_total_count
    _FakeVisitKoreaClient.page_size_override = page_size_override
    _FakeVisitKoreaClient.never_advances = never_advances
    module = ModuleType("visitkorea")
    module.__dict__["KrTourApiClient"] = _FakeVisitKoreaClient
    monkeypatch.setitem(sys.modules, "visitkorea", module)
    return _FakeVisitKoreaClient


def _festival_rows(count: int, *, prefix: str = "fest") -> list[object]:
    """축제 행 — fetcher는 ``content_id``로 고유 건수를 센다."""
    return [SimpleNamespace(content_id=f"{prefix}-{index}") for index in range(count)]


async def test_visitkorea_festivals_raises_when_credential_missing() -> None:
    settings = KorTravelMapSettings(data_go_kr_service_key=None)

    generator = fetch_visitkorea_festivals(settings)
    with pytest.raises(ProviderCredentialMissing):
        await anext(generator)


async def test_visitkorea_festivals_fetch_yields_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_visitkorea(monkeypatch, items=_festival_rows(2))
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    records = await _acollect(fetch_visitkorea_festivals(settings))

    assert len(records) == 2
    client = fake.instances[0]
    assert client.service_key == "service-key"
    assert client.closed is True
    # 수집 창 시작 = 한 해 전 그달 1일(KST). 원천은 그날 이후에 끝나는 행사를 준다.
    today = datetime.now(timezone(timedelta(hours=9))).date()
    assert client.search_calls == [festival_window_start(today)]
    # 1,000행 페이지·수정순 — 창 안 축제(실측 879)가 1호출이다.
    assert client.search_kwargs == [{"num_of_rows": 1000, "arrange": "C"}]


async def test_visitkorea_festivals_walks_every_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """한 페이지에 다 담기지 않으면 전부 걷는지 본다."""

    fake = _install_fake_visitkorea(
        monkeypatch, items=_festival_rows(5), page_size_override=2
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    records = await _acollect(fetch_visitkorea_festivals(settings))

    assert len(records) == 5
    assert fake.instances[0].page_calls == [1, 2, 3]


async def test_visitkorea_festivals_refuses_to_walk_past_the_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """visitkorea ``iter_paginated_pages``는 ``max_pages``가 없으면 상한이 없다."""

    _install_fake_visitkorea(
        monkeypatch, items=_festival_rows(1000), declared_total=10**9, page_size_override=1
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    with pytest.raises(ProviderPaginationOverrun):
        await _acollect(fetch_visitkorea_festivals(settings))
    pages = _FakeVisitKoreaClient.instances[0].page_calls
    assert len(pages) <= provider_fetchers._VISITKOREA_FESTIVAL_MAX_PAGES + 1


# -- 완전성 가드: 이 dataset은 목록에 없는 축제를 은퇴시킨다 -------------------


async def test_visitkorea_festivals_refuses_a_response_without_total_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_visitkorea(
        monkeypatch, items=_festival_rows(3), omit_total_count=True
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    with pytest.raises(VisitKoreaFestivalSnapshotIncomplete, match="totalCount"):
        await _acollect(fetch_visitkorea_festivals(settings))
    assert fake.instances[0].closed is True


async def test_visitkorea_festivals_refuses_a_list_that_shifted_while_walking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_visitkorea(
        monkeypatch,
        items=_festival_rows(4),
        declared_by_page={1: 4, 2: 5},
        page_size_override=2,
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    with pytest.raises(VisitKoreaFestivalSnapshotIncomplete, match="선언 건수가 바뀌었다"):
        await _acollect(fetch_visitkorea_festivals(settings))


async def test_visitkorea_festivals_refuses_an_empty_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_visitkorea(monkeypatch, items=[])
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    with pytest.raises(VisitKoreaFestivalSnapshotIncomplete, match="비었다"):
        await _acollect(fetch_visitkorea_festivals(settings))


async def test_visitkorea_festivals_refuses_fewer_unique_rows_than_declared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = _festival_rows(2)
    # 3행이 왔지만 고유 contentid는 2개 — 페이지 경계에서 한 행이 겹치고 한 행이 빠졌다.
    _install_fake_visitkorea(monkeypatch, items=[*rows, rows[0]])
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    with pytest.raises(VisitKoreaFestivalSnapshotIncomplete, match="고유 2건"):
        await _acollect(fetch_visitkorea_festivals(settings))


class _FakeBeachPage:
    def __init__(self, items: list[object], *, total_count: int | None) -> None:
        self.items = tuple(items)
        # fetcher는 provider 대체값이 아니라 raw body의 ``totalCount``를 읽는다.
        self.raw = (
            {"totalCount": total_count, "pageItems": len(items)}
            if total_count is not None
            else {"pageItems": len(items)}
        )


class _FakeKhoaClient:
    instances: list[_FakeKhoaClient] = []
    per_sido: list[object] = []
    #: 시도마다 선언할 ``totalCount``. ``None``이면 받은 행 수(정상), ``"omit"``이면 선언 없음.
    declared: int | str | None = None

    def __init__(self, *, api_key: str | None = None, **kwargs: Any) -> None:
        self.api_key = api_key
        self.kwargs = kwargs
        self.closed = False
        self.calls: list[str] = []
        _FakeKhoaClient.instances.append(self)

    # khoa 6.x(provider PR#13)는 sync 진입점을 전부 없앴다. fake가 옛 표면을 들고
    # 있으면 실제 파손을 못 잡는다 — 실제로 그랬다.
    async def aoceans_beach_info(
        self, sido_nm: str, *, page_no: int = 1, num_of_rows: int = 100, **_kw: Any
    ) -> _FakeBeachPage:
        self.calls.append(sido_nm)
        rows = list(type(self).per_sido)
        declared = type(self).declared
        total: int | None
        if declared == "omit":
            total = None
        elif isinstance(declared, int):
            total = declared
        else:
            total = len(rows)
        # 단일 페이지(short)만 반환 → 페이지네이션 stop.
        return _FakeBeachPage(rows if page_no == 1 else [], total_count=total)

    async def aclose(self) -> None:
        self.closed = True


def _install_fake_khoa(
    monkeypatch: pytest.MonkeyPatch,
    *,
    sidos: tuple[str, ...],
    per_sido: list[object],
    declared: int | str | None = None,
) -> type[_FakeKhoaClient]:
    _FakeKhoaClient.instances = []
    _FakeKhoaClient.per_sido = per_sido
    _FakeKhoaClient.declared = declared
    module = ModuleType("khoa")
    module.__dict__["KhoaClient"] = _FakeKhoaClient
    module.__dict__["OCEANS_BEACH_INFO_DEFAULT_SIDO_NAMES"] = sidos
    monkeypatch.setitem(sys.modules, "khoa", module)
    return _FakeKhoaClient


async def test_khoa_beaches_raises_when_credential_missing() -> None:
    settings = KorTravelMapSettings(data_go_kr_service_key=None)

    generator = fetch_khoa_beaches(settings)
    with pytest.raises(ProviderCredentialMissing):
        await anext(generator)


async def test_khoa_beaches_fetch_iterates_sido_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_khoa(
        monkeypatch, sidos=("부산광역시", "강원특별자치도"), per_sido=[object(), object()]
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    records = [record async for record in fetch_khoa_beaches(settings)]

    # 2 sido × 2 record = 4.
    assert len(records) == 4
    client = fake.instances[0]
    assert client.calls == ["부산광역시", "강원특별자치도"]
    assert client.kwargs == {"timeout": 20.0, "retries": 1, "http_transport": None}
    assert client.closed is True


async def test_khoa_beaches_refuses_rows_without_a_declared_total(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """부재 은퇴의 전제 — 선언 없이 받은 행은 완전성을 말할 수 없다(T-MOF-BEACH-129 후속)."""
    fake = _install_fake_khoa(
        monkeypatch, sidos=("충청남도",), per_sido=[object(), object()], declared="omit"
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    with pytest.raises(KhoaBeachSnapshotIncomplete, match="totalCount 선언이 없다"):
        await _acollect(fetch_khoa_beaches(settings))
    assert fake.instances[0].closed is True


async def test_khoa_beaches_refuses_fewer_rows_than_declared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_khoa(
        monkeypatch, sidos=("충청남도",), per_sido=[object(), object()], declared=3
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    with pytest.raises(KhoaBeachSnapshotIncomplete, match="선언 3건 중 2건"):
        await _acollect(fetch_khoa_beaches(settings))


async def test_khoa_beaches_allows_a_sido_with_no_rows_and_no_declaration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """행도 선언도 없는 시도는 경고만 한다 — 시도 통째 부재는 적재의 시도 묶음 가드가 본다."""
    _install_fake_khoa(monkeypatch, sidos=("서울특별시",), per_sido=[], declared="omit")
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    assert await _acollect(fetch_khoa_beaches(settings)) == []


class _FakeKhoaNetworkError(Exception):
    retryable = True
    failure_kind = "network"


class _FlakyKhoaClient(_FakeKhoaClient):
    fail_first = True

    async def aoceans_beach_info(
        self, sido_nm: str, *, page_no: int = 1, num_of_rows: int = 100, **kw: Any
    ) -> _FakeBeachPage:
        if type(self).fail_first:
            type(self).fail_first = False
            self.calls.append(sido_nm)
            raise _FakeKhoaNetworkError("transient")
        return await super().aoceans_beach_info(
            sido_nm,
            page_no=page_no,
            num_of_rows=num_of_rows,
            **kw,
        )


async def test_khoa_beaches_retries_transient_page_without_record_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeKhoaClient.instances = []
    _FakeKhoaClient.per_sido = [object(), object()]
    _FakeKhoaClient.declared = None
    _FlakyKhoaClient.fail_first = True
    module = ModuleType("khoa")
    module.__dict__["KhoaClient"] = _FlakyKhoaClient
    module.__dict__["OCEANS_BEACH_INFO_DEFAULT_SIDO_NAMES"] = ("부산광역시",)
    monkeypatch.setitem(sys.modules, "khoa", module)
    delays: list[float] = []

    async def _instant_sleep(delay: float) -> None:
        delays.append(delay)

    # async 경계의 backoff는 `asyncio.sleep`으로 간다 — `time.sleep`을 막아도
    # 아무 일도 일어나지 않는다.
    monkeypatch.setattr(
        provider_fetchers.upstream_retry,
        "asyncio",
        SimpleNamespace(sleep=_instant_sleep),
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("svc"))

    records = [record async for record in fetch_khoa_beaches(settings)]

    assert len(records) == 2
    client = _FakeKhoaClient.instances[0]
    assert client.calls == ["부산광역시", "부산광역시"]
    # provider 경계 간격 15초에 equal jitter — [7.5, 15] 구간(감사 §4 #15).
    assert len(delays) == 1
    assert 7.5 <= delays[0] <= 15.0
    assert client.closed is True


def test_khoa_real_exception_contract_matches_default_retry_predicate() -> None:
    khoa_exceptions = pytest.importorskip("khoa.exceptions")
    network = khoa_exceptions.KhoaRequestError(
        "t", failure_kind="network", retryable=True
    )
    quota = khoa_exceptions.KhoaRequestError(
        "t", failure_kind="quota", retryable=True
    )

    assert provider_fetchers.upstream_retry.default_upstream_retryable(network) is True
    assert provider_fetchers.upstream_retry.default_upstream_retryable(quota) is False


@pytest.mark.parametrize(
    ("fetch", "attr", "expected"),
    [
        (fetch_standard_traditional_markets, "traditional_market", 3),
        (fetch_standard_special_streets, "special_street", 2),
        # 주차장 Open API는 운영 키가 403(활용신청 없음, 2026-11-10)이다 — 공개 파일 15012896.
        (fetch_standard_parking_lots, "parking", 4),
        # 박물관미술관 Open API도 운영 키 403(2026-11-10). 관광지는 아직 00이지만 같은 키·같은
        # 원천이라 함께 옮긴다 — 공개 파일 15017323·15021141.
        (fetch_standard_museums, "museum_art", 3),
        (fetch_standard_tourist_attractions, "tourist_attraction", 2),
        # 도시공원·농어촌체험휴양마을 공개 파일(15012890·15013113, ADR-132).
        (fetch_standard_city_parks, "city_park", 2),
        (fetch_standard_rural_experience_villages, "rural_experience_village", 2),
        # 휴양림 공개 파일(15013111) — Open API는 운영 키 403(2026-12-02).
        (fetch_krforest_recreation_forests, "recreation_forest", 2),
    ],
)
def test_standard_files_are_keyless_and_close(
    monkeypatch: pytest.MonkeyPatch, fetch: Any, attr: str, expected: int
) -> None:
    # 포털 공개 파일은 서비스키를 받지 않는다 — 키가 없어도 실패하지 않고, 있어도 넘기지 않는다.
    fake = _install_fake_datagokr(monkeypatch)
    settings = KorTravelMapSettings(data_go_kr_service_key=None)

    records = asyncio.run(_acollect(fetch(settings)))

    assert len(records) == expected
    client = fake.instances[0]
    assert client.api_key is None
    assert getattr(client, attr).file_reads == 1
    assert getattr(client, attr).pages == []  # Open API ``list``는 부르지 않는다
    assert client.closed is True


@pytest.mark.parametrize(
    ("fetch", "attr"),
    [
        (fetch_standard_museums, "museum_art"),
        (fetch_standard_tourist_attractions, "tourist_attraction"),
        # 휴양림명::시도명이 같은 행이 4쌍(2026-12-02) — 나중 행이 덮으므로 순서를 고정한다.
        (fetch_krforest_recreation_forests, "recreation_forest"),
    ],
)
def test_standard_museum_tourist_files_yield_in_canonical_order(
    monkeypatch: pytest.MonkeyPatch, fetch: Any, attr: str
) -> None:
    # 자연키 ``이름::도로명``이 같은 행이 박물관 26·관광지 18개 키에 있고 내용이 다르다(2026-11-10).
    # 적재는 같은 키를 나중 행으로 덮으므로, 파일 순서가 바뀌어도 같은 행이 남게 원문 정렬 JSON
    # 순서로 내준다.
    from types import SimpleNamespace

    rows = [SimpleNamespace(raw={"NM": name}) for name in ("b", "c", "a")]
    outputs = []
    for ordering in (rows, list(reversed(rows))):
        fake = _install_fake_datagokr(monkeypatch)
        original_init = fake.__init__

        def _init(
            self: Any, _rows: list[Any] = ordering, _orig: Any = original_init, **kwargs: Any
        ) -> None:
            _orig(self, **kwargs)
            setattr(self, attr, _FakeStandardFileService(list(_rows)))

        monkeypatch.setattr(fake, "__init__", _init)
        records = asyncio.run(
            _acollect(fetch(KorTravelMapSettings(data_go_kr_service_key=None)))
        )
        outputs.append([r.raw["NM"] for r in records])

    assert outputs[0] == outputs[1] == ["a", "b", "c"]


@pytest.mark.parametrize("reverse", [False, True])
def test_standard_parking_file_duplicate_numbers_pick_one_row_deterministically(
    monkeypatch: pytest.MonkeyPatch, reverse: bool
) -> None:
    # 공개 파일의 PRKPLCE_NO는 18,994행 중 17,878개만 고유하고 같은 번호의 행 내용이 다르다
    # (2026-11-10 실측 1,030개 번호). 적재는 같은 번호를 한 entity로 덮으므로 어느 행이 남는지가
    # 파일 순서에 달리면 안 된다 — 순서와 무관하게 같은 행 하나만 내준다. 번호 없는 행은 그대로다.
    from types import SimpleNamespace

    rows = [
        SimpleNamespace(prkplce_no="100-1-000001", raw={"PRKPLCE_NM": "B"}),
        SimpleNamespace(prkplce_no="100-1-000002", raw={"PRKPLCE_NM": "only"}),
        SimpleNamespace(prkplce_no="100-1-000001", raw={"PRKPLCE_NM": "A"}),
        SimpleNamespace(prkplce_no=None, raw={"PRKPLCE_NM": "no number"}),
    ]
    if reverse:
        rows.reverse()
    fake = _install_fake_datagokr(monkeypatch)
    original_init = fake.__init__

    def _init(self: Any, **kwargs: Any) -> None:
        original_init(self, **kwargs)
        self.parking = _FakeStandardFileService(list(rows))

    monkeypatch.setattr(fake, "__init__", _init)

    records = asyncio.run(
        _acollect(fetch_standard_parking_lots(KorTravelMapSettings(data_go_kr_service_key=None)))
    )

    names = sorted(r.raw["PRKPLCE_NM"] for r in records)
    assert names == ["A", "no number", "only"]


@pytest.mark.parametrize(
    ("fetch", "attr"),
    [
        (fetch_standard_traditional_markets, "traditional_market"),
        (fetch_standard_special_streets, "special_street"),
        (fetch_standard_parking_lots, "parking"),
        (fetch_standard_museums, "museum_art"),
        (fetch_standard_tourist_attractions, "tourist_attraction"),
        (fetch_standard_city_parks, "city_park"),
        (fetch_standard_rural_experience_villages, "rural_experience_village"),
        (fetch_krforest_recreation_forests, "recreation_forest"),
    ],
)
@pytest.mark.parametrize(("rows", "declared"), [(3, 1393), (0, 0), (0, 274)])
def test_standard_files_fail_on_short_or_empty_snapshot(
    monkeypatch: pytest.MonkeyPatch, fetch: Any, attr: str, rows: int, declared: int
) -> None:
    # 전통시장·특화거리는 snapshot에 없는 장소를 은퇴시킨다 — 선언보다 짧거나 빈 파일을 성공으로
    # 넘기면 실제 장소가 내려간다. 주차장은 은퇴하지 않지만 snapshot을 authoritative 완료로
    # 봉인하므로 짧은 파일을 완료로 기록하지 않는다.
    fake = _install_fake_datagokr(monkeypatch)
    settings = KorTravelMapSettings(data_go_kr_service_key=None)
    original_init = fake.__init__

    def _init(self: Any, **kwargs: Any) -> None:
        original_init(self, **kwargs)
        setattr(self, attr, _FakeStandardFileService([object()] * rows, declared=declared))

    monkeypatch.setattr(fake, "__init__", _init)

    with pytest.raises(StandardFileSnapshotIncomplete, match="부분 snapshot"):
        asyncio.run(_acollect(fetch(settings)))
    assert fake.instances[0].closed is True


@pytest.mark.parametrize("reverse", [False, True])
def test_standard_city_park_file_yields_every_row_in_canonical_order(
    monkeypatch: pytest.MonkeyPatch, reverse: bool
) -> None:
    # 행 선택(제외 공원구분·같은 키 중복·시험 행)은 변환(select_city_park_rows)이 snapshot 전체를
    # 보고
    # 한다 — asset이 전량을 한 번에 넘긴다(ADR-132 리뷰 반영, 은퇴 적재). fetcher는 거르지 않고 원문
    # 정렬 순서로만 내준다.
    rows = [
        _park_row("26110-00001", "용두산공원", reference="2026-06-04", raw={"I": "공사"}),
        _park_row("26350-00001", "대천산림문화공원", raw={"I": "b"}),
        _park_row("26110-00001", "용두산공원", reference="2026-10-22", raw={"I": "중구"}),
    ]
    if reverse:
        rows.reverse()
    fake = _install_fake_datagokr(monkeypatch)
    original_init = fake.__init__

    def _init(self: Any, **kwargs: Any) -> None:
        original_init(self, **kwargs)
        self.city_park = _FakeStandardFileService(list(rows))

    monkeypatch.setattr(fake, "__init__", _init)

    records = asyncio.run(
        _acollect(fetch_standard_city_parks(KorTravelMapSettings(data_go_kr_service_key=None)))
    )

    assert [r.raw["I"] for r in records] == ["b", "공사", "중구"]


class _VillageModel(BaseModel):
    """provider ``PublicRuralExperienceVillage`` 모양(대표자명·원문 raw만)."""

    model_config = ConfigDict(frozen=True)

    exprn_vilage_nm: str | None = None
    rprsntv_nm: str | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class _VillageRow:
    exprn_vilage_nm: str | None = None
    rprsntv_nm: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@pytest.mark.parametrize("row_type", [_VillageModel, _VillageRow])
def test_rural_village_fetch_drops_representative_name_at_the_boundary(
    monkeypatch: pytest.MonkeyPatch, row_type: Any
) -> None:
    # 대표자명(RPRSNTV_NM)은 개인 이름이다 — fetcher가 모델 필드와 원문 raw 둘 다에서 지운다
    # (변환·정렬 지문·replay·로그 어디에도 흘러가지 않게, ADR-132 리뷰 반영).
    rows = [
        row_type(
            exprn_vilage_nm="가마을",
            rprsntv_nm="홍길동",
            raw={"EXPRN_VILAGE_NM": "가마을", "RPRSNTV_NM": "홍길동"},
        ),
        row_type(exprn_vilage_nm="나마을", raw={"EXPRN_VILAGE_NM": "나마을"}),
    ]
    fake = _install_fake_datagokr(monkeypatch)
    original_init = fake.__init__

    def _init(self: Any, **kwargs: Any) -> None:
        original_init(self, **kwargs)

        self.rural_experience_village = _FakeStandardFileService(list(rows))

    monkeypatch.setattr(fake, "__init__", _init)

    records = asyncio.run(
        _acollect(
            fetch_standard_rural_experience_villages(
                KorTravelMapSettings(data_go_kr_service_key=None)
            )
        )
    )

    assert [r.exprn_vilage_nm for r in records] == ["가마을", "나마을"]
    assert all(r.rprsntv_nm is None for r in records)
    assert all("RPRSNTV_NM" not in r.raw for r in records)
    assert "홍길동" not in repr(records)
    assert without_representative_name(rows[1]) is rows[1]  # 지울 것이 없으면 그대로


async def test_krheritage_fetch_raises_when_credential_missing() -> None:
    settings = KorTravelMapSettings(data_go_kr_service_key=None)

    generator = fetch_krheritage_events(settings)
    with pytest.raises(ProviderCredentialMissing):
        await anext(generator)


async def test_krheritage_fetch_yields_records_and_closes_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_krheritage(monkeypatch)
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    records = [record async for record in fetch_krheritage_events(settings)]

    assert len(records) == 2
    assert len(fake.instances) == 1
    client = fake.instances[0]
    assert client.api_key == "service-key"
    assert client.closed is True
    # 창은 Map이 소유한다 — 지난달 1개 + 이번 달 + 다음 12개월.
    assert len(client.event.calls) == 14, (
        "rolling window가 14개월이 아니다 — 이 수가 곧 이 fetcher의 요청 수다"
    )
    assert len(set(client.event.calls)) == 14, "같은 달을 두 번 불렀다"


async def test_krheritage_items_fetch_is_keyless_iterates_kind_codes_and_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # khs.go.kr search/detail은 keyless (#380) — credential 없이도 fetch.
    fake = _install_fake_krheritage(
        monkeypatch,
        details_by_kind={"11": [object()], "13": [object(), object()]},
    )
    settings = KorTravelMapSettings(
        data_go_kr_service_key=None,
        krheritage_kind_codes="11, 13",
    )

    records = [record async for record in fetch_krheritage_items(settings)]

    assert len(records) == 3
    assert len(fake.instances) == 1
    client = fake.instances[0]
    assert client.api_key is None
    assert client.closed is True
    # 종목코드별 search.list(page_size=100, page=1, ccba_kdcd=...) 1회씩.
    assert client.search.calls == [(100, "11"), (100, "13")]


async def test_krheritage_items_fetch_stops_at_max_items_per_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_krheritage(
        monkeypatch,
        details_by_kind={
            "11": [object(), object(), object()],
            "12": [object()],
        },
    )
    settings = KorTravelMapSettings(
        krheritage_kind_codes="11,12",
        krheritage_max_items_per_run=2,
    )

    records = [record async for record in fetch_krheritage_items(settings)]

    # detail 1콜/건 보호 — 상한 2에서 중단, 두 번째 종목코드(12)는 미호출.
    assert len(records) == 2
    client = fake.instances[0]
    assert client.closed is True
    assert client.search.calls == [(100, "11")]


async def test_krheritage_items_fetch_attaches_images_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """설정 기본값(소유자 결정 2026-11-29)이면 상세마다 이미지 목록을 받아 ``images``에 붙인다."""
    fake = _install_fake_krheritage(monkeypatch, details_by_kind={"11": [object(), object()]})
    settings = KorTravelMapSettings(krheritage_kind_codes="11")

    records = [record async for record in fetch_krheritage_items(settings)]

    assert [record.images for record in records] == [("image-11-0000",), ("image-11-0001",)]
    assert fake.instances[0].search.image_calls == [("11", "0000", "11"), ("11", "0001", "11")]


async def test_krheritage_items_fetch_keeps_loading_when_an_image_call_fails(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """이미지 목록 실패는 경고 후 그 장소만 이미지 없이 — 국가유산 적재 전체를 멈추지 않는다."""
    fake = _install_fake_krheritage(monkeypatch, details_by_kind={"11": [object(), object()]})

    async def _broken(ccba_kdcd: str, ccba_asno: str, ccba_ctcd: str) -> tuple[object, ...]:
        if ccba_asno == "0000":
            raise ValueError("image endpoint broke")
        return (f"image-{ccba_kdcd}-{ccba_asno}",)

    settings = KorTravelMapSettings(krheritage_kind_codes="11")
    records = []
    async for record in _with_patched_images(fake, monkeypatch, _broken, settings):
        records.append(record)

    assert [record.images for record in records] == [(), ("image-11-0001",)]
    assert "이미지 목록 실패 1건" in caplog.text


async def _with_patched_images(
    fake: type[_FakeHeritageClient],
    monkeypatch: pytest.MonkeyPatch,
    images: Any,
    settings: KorTravelMapSettings,
) -> AsyncIterator[Any]:
    monkeypatch.setattr(_FakeHeritageSearchService, "images", staticmethod(images))
    async for record in fetch_krheritage_items(settings):
        yield record


async def test_krheritage_items_fetch_skips_images_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """끄면 이미지 API를 부르지 않는다 — 상세의 ``images``는 provider 기본값(빈 tuple) 그대로다."""
    fake = _install_fake_krheritage(monkeypatch, details_by_kind={"11": [object()]})
    settings = KorTravelMapSettings(
        krheritage_kind_codes="11", allow_unverified_heritage_images=False
    )

    records = [record async for record in fetch_krheritage_items(settings)]

    assert [record.images for record in records] == [()]
    assert fake.instances[0].search.image_calls == []


async def test_krheritage_items_fetch_surfaces_a_client_without_aclose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """정리는 **무조건** 일어난다 — ``getattr`` guard로 건너뛰지 않는다.

    fetcher는 종전 ``getattr(client, "close", None)`` guard를 버리고
    ``await client.aclose()`` 하나만 남겼다. 실물에 sync ``close``가 없기
    때문이다(``krheritage/client.py:80``에 ``aclose``만 있다). guard가
    되살아나면 ``aclose``가 없는 client는 조용히 지나가고 세션이 샌다 —
    그 조용함을 여기서 깬다.
    """

    class _NoAcloseHeritageClient:
        instances: list[Any] = []

        def __init__(self, *, api_key: str | None = None, **_kwargs: Any) -> None:
            self.api_key = api_key
            self.closed = False
            self.search = _FakeHeritageSearchService({"11": [object()]})
            _NoAcloseHeritageClient.instances.append(self)

        def close(self) -> None:  # 구 계약 — 실물에는 없는 이름이다.
            self.closed = True

    _NoAcloseHeritageClient.instances = []
    module = ModuleType("krheritage")
    module.__dict__["HeritageClient"] = _NoAcloseHeritageClient
    monkeypatch.setitem(sys.modules, "krheritage", module)
    settings = KorTravelMapSettings(krheritage_kind_codes="11")

    with pytest.raises(AttributeError, match="aclose"):
        [record async for record in fetch_krheritage_items(settings)]

    assert _NoAcloseHeritageClient.instances[0].closed is False, (
        "sync ``close``로 대신 닫혔다 — fetcher가 다시 guard를 쓰고 있다"
    )


def test_live_resource_returns_iterable_when_credentials_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    sentinel = [object(), object()]

    def _fake_fetch(_settings: KorTravelMapSettings) -> Iterable[Any]:
        return sentinel

    resource_def = build_provider_record_live_resource(_DATAGOKR_SPEC, _fake_fetch)
    resource_fn = cast("Callable[[object], object]", resource_def.resource_fn)

    result = resource_fn(_guarded_init_resource_context())

    assert result is sentinel


def test_live_resource_wraps_sync_generator_for_dagster_resource(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", "service-key")
    sentinel = [object(), object()]

    def _fake_fetch(_settings: KorTravelMapSettings) -> Iterator[Any]:
        yield from sentinel

    resource_def = build_provider_record_live_resource(_DATAGOKR_SPEC, _fake_fetch)
    resource_fn = cast("Callable[[object], object]", resource_def.resource_fn)

    result = resource_fn(_guarded_init_resource_context())

    assert isinstance(result, Iterable)
    assert not isinstance(result, Iterator)
    assert list(cast(Iterable[Any], result)) == sentinel


def test_live_resource_raises_guard_message_when_credentials_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY", raising=False)

    def _fake_fetch(_settings: KorTravelMapSettings) -> Iterable[Any]:  # pragma: no cover
        raise AssertionError("fetch must not run when credentials are missing")

    resource_def = build_provider_record_live_resource(_DATAGOKR_SPEC, _fake_fetch)
    resource_fn = cast("Callable[[object], object]", resource_def.resource_fn)

    with pytest.raises(RuntimeError) as exc_info:
        resource_fn(_guarded_init_resource_context())

    message = str(exc_info.value)
    assert "KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY" in message
    assert "credential" in message


def test_datagokr_resource_definition_is_live_not_guard() -> None:
    live = PROVIDER_RECORD_RESOURCE_DEFINITIONS["standard_museums"]
    guard = build_provider_record_guard_resource(_DATAGOKR_SPEC)

    assert live.description is not None
    assert "live fetcher" in live.description
    assert "live fetcher" not in (guard.description or "")
    # krheritage_items도 live로 wiring 완료 (#380) — guard 아님.
    heritage_items = PROVIDER_RECORD_RESOURCE_DEFINITIONS["krheritage_items"]
    assert "live fetcher" in (heritage_items.description or "")


def test_krforest_first_page_nodata_is_a_failure_not_an_empty_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """첫 페이지 NODATA를 **삼키지 않는다**.

    krforest fetcher는 authoritative snapshot 적재로 흘러가고, 등산로·둘레길은
    `retire_absent_from_snapshot=True`로 적재된다 — 빈 snapshot 하나가 그 source의
    feature를 **전부 은퇴**시킨다. 종전 라이브러리 iterator는 `ForestNoDataError`를
    잡지 않아 asset이 시끄럽게 죽었는데, 저장소 헬퍼로 옮기며 `end_of_pages`를 단
    것이 그 신호를 조용한 0행 성공으로 바꿨다(2026-09-13 적대 리뷰가 잡았다).
    """

    fake = _install_fake_krforest(monkeypatch, forests=[], arboretums=[])
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("forest-key"))

    with pytest.raises(_FakeForestNoDataError):
        asyncio.run(_acollect(fetch_krforest_landslide_forecast_issues(settings)))
    assert fake.instances[0].closed is True


def test_krforest_nodata_after_the_first_page_is_a_normal_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """과분류 방지 — 마지막 페이지 다음의 NODATA는 정상 종료다."""

    forests = [object() for _ in range(3)]
    _install_fake_krforest(
        monkeypatch, forests=forests, arboretums=[], page_size_override=3
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("forest-key"))

    records = asyncio.run(_acollect(fetch_krforest_landslide_forecast_issues(settings)))

    assert len(records) == 3


async def test_visitkorea_stalled_pagination_is_caught_at_the_call_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """전진 검사가 **호출 지점에서** 실제로 도는지 본다.

    헬퍼 쪽 테스트만 있으면 `_page`가 `fingerprint`를 안 넘겨도 초록이다 —
    2차 적대 리뷰가 정확히 그 상태를 잡았다(대역에 `raw`가 없어 fingerprint가
    늘 None이었다).
    """

    _install_fake_visitkorea(
        monkeypatch, items=_festival_rows(10), declared_total=3000, page_size_override=2,
        never_advances=True,
    )
    settings = KorTravelMapSettings(data_go_kr_service_key=SecretStr("service-key"))

    with pytest.raises(ProviderPaginationStalled):
        await _acollect(fetch_visitkorea_festivals(settings))


#: 2026-12-02 전국휴양림표준데이터(15013111) 공개 파일 실측 행 두 개(키·값·순서 모두 원문 그대로).
_RECREATION_FOREST_FILE_ROWS: tuple[dict[str, str], ...] = (
    {
        "REFERENCE_DATE": "2026-11-10",
        "LONGITUDE": "127.742503",
        "RCRFRST_AR": "808043",
        "RDNMADR": "강원특별자치도 춘천시 동산면 종자리로 224-104",
        "TELEPHONE_NUMBER": "033-264-1156",
        "ADMFEE": "0",
        "INSTITUTION_NM": "강원특별자치도 춘천시청",
        "INSTT_NM": "강원특별자치도 춘천시",
        "RCRFRST_TYPE": "공유림",
        "STAYNG_POSBL_YN": "Y",
        "INSTT_CODE": "4181000",
        "HOMEPAGE_URL": "https://www.foresttrip.go.kr/indvz/main.do?hmpgId=ID02030125",
        "RCRFRST_NM": "춘천숲자연휴양림",
        "ACEPTNC_CO": "100",
        "LATITUDE": "37.747732",
        "MAIN_FCLTY_NM": "숲속의집+산림휴양관+글램핑장+야영장",
        "CTPRVN_NM": "강원특별자치도",
    },
    {
        "REFERENCE_DATE": "2026-09-15",
        "LONGITUDE": "126.5022987644",
        "RCRFRST_AR": "561867",
        "RDNMADR": "전남광주통합특별시 함평군 대동면 학동로 1398-77",
        "TELEPHONE_NUMBER": "",
        "ADMFEE": (
            "(성수기: 3~11월)성인5000원+청소년,군인4000원+어린이,노인2500원"
            " (비수기: 12월~2월) 어른5000원+청소년,군인4000원+어린이,노인2000원"
        ),
        "INSTITUTION_NM": "전남광주통합특별시 함평군청 산림공원과",
        "INSTT_NM": "전남광주통합특별시 함평군",
        "RCRFRST_TYPE": "국유림",
        "STAYNG_POSBL_YN": "N",
        "INSTT_CODE": "5885000",
        "HOMEPAGE_URL": "https://www.hampyeong.go.kr/ecopark/",
        "RCRFRST_NM": "함평자연생태공원",
        "ACEPTNC_CO": "",
        "LATITUDE": "35.1356813503",
        "MAIN_FCLTY_NM": "과학관+나비곤충표본전시관+식물관+캠핑트레일러+반달가슴곰관찰원",
        "CTPRVN_NM": "전남광주통합특별시",
    },
)


async def test_recreation_forest_file_rows_load_through_the_real_provider_model() -> None:
    """실물 ``datagokr.models.PublicRecreationForest``가 변환 Protocol을 만족하고 값이 맞게 간다.

    Open API 시절 krforest 파서는 전화(``phoneNumber``)·주요시설(``mstrFclty``)을 명세와 다른
    이름으로 읽어 늘 비었다. 파일 컬럼(``TELEPHONE_NUMBER``·``MAIN_FCLTY_NM``)은 실제로 채워진다.
    자연키는 휴양림명::시도명, raw_data 키 이름은 종전 그대로다.
    """
    models = pytest.importorskip("datagokr.models")
    from kortravelmap.providers.krforest import (
        RecreationForestItem,
        recreation_forests_to_bundles,
    )

    items = [
        models.PublicRecreationForest.model_validate(
            {**{key.lower(): value for key, value in row.items()}, "raw": dict(row)}
        )
        for row in _RECREATION_FOREST_FILE_ROWS
    ]
    assert all(isinstance(item, RecreationForestItem) for item in items)

    chuncheon, hampyeong = await recreation_forests_to_bundles(
        items, fetched_at=datetime(2026, 12, 2, tzinfo=timezone(timedelta(0)))
    )

    assert chuncheon.feature.provider_natural_key == "춘천숲자연휴양림::강원특별자치도"
    assert hampyeong.feature.provider_natural_key == "함평자연생태공원::전남광주통합특별시"
    assert chuncheon.source_record.provider == "python-krforest-api"
    assert chuncheon.feature.detail.phones == ["033-264-1156"]  # type: ignore[union-attr]
    raw = chuncheon.source_record.raw_data
    assert raw["phone_number"] == "033-264-1156"
    assert raw["institution_code"] == "4181000"
    assert raw["latitude"] == "37.747732"
    assert raw["capacity"] == "100"
    assert raw["reference_date"] == "2026-11-10"
    info = chuncheon.feature.detail.facility_info["visitor_info"]  # type: ignore[union-attr]
    assert info["facilities"] == "숲속의집+산림휴양관+글램핑장+야영장"
    assert info["accommodation_available"] is True
    assert hampyeong.feature.detail.phones == []  # type: ignore[union-attr]
    assert "capacity" not in hampyeong.source_record.raw_data
    assert hampyeong.source_record.raw_data["phone_number"] is None
