"""공개 파일 snapshot 은퇴 적재와 가드 — 전통시장·특화거리·도시공원·체험마을(#1459, ADR-132).

네 asset은 snapshot에 없는 장소를 **은퇴**시킨다. 그래서 (1) 정상 run은 은퇴·봉인 플래그로
``_load``를 부르고, (2) 원천 0행이나 변환 0건이면 ``_load``에 닿기 전에 실패해야 한다.
도시공원·체험마을은 (3) 직전 활성 대비 급감·제공기관 통째 부재와 (4) 좌표 결측 폭주에서도
``_load`` 전에 멈춘다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from dagster import Failure

from kortravelmap.dagster import assets

_FETCHED = datetime(2026, 11, 9, 3, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _Street:
    stret_nm: str | None = "광릉숲음식문화특화테마거리"
    stret_intrcn: str | None = None
    rdnmadr: str | None = "경기도 남양주시 진접읍 광릉수목원로 179-19"
    lnmadr: str | None = None
    latitude: float | None = 37.747
    longitude: float | None = 127.187
    stret_lt: float | None = None
    stor_number: int | None = None
    appn_year: int | None = None
    phone_number: str | None = None
    institution_nm: str | None = None
    reference_date: date | None = None
    instt_code: str | None = None
    instt_nm: str | None = None
    raw: Any = field(default_factory=dict)


@dataclass(frozen=True)
class _Market:
    mrkt_nm: str | None = "망원시장"
    mrkt_type: str | None = None
    rdnmadr: str | None = "서울특별시 마포구 망원로8길 7"
    lnmadr: str | None = None
    mrkt_estbl_cycle: str | None = None
    latitude: float | None = 37.557
    longitude: float | None = 126.906
    stor_number: int | None = None
    trtmnt_prdlst: str | None = None
    use_gcct: str | None = None
    homepage_url: str | None = None
    pblic_toilet_yn: str | None = None
    prkplce_yn: str | None = None
    estbl_year: int | None = None
    phone_number: str | None = None
    reference_date: date | None = None
    instt_code: str | None = None
    raw: Any = field(default_factory=dict)


@dataclass(frozen=True)
class _Village:
    exprn_vilage_nm: str | None = "문경오미자권역마을"
    ctprvn_nm: str | None = "경상북도"
    signgu_nm: str | None = "문경시"
    exprn_se: str | None = None
    exprn_cn: str | None = None
    hold_fclty: str | None = None
    exprn_ar: float | None = None
    exprn_pic_url: str | None = None
    rdnmadr: str | None = "경상북도 문경시 동로면 노은1길 26"
    lnmadr: str | None = None
    phone_number: str | None = None
    appn_date: date | None = None
    homepage_url: str | None = None
    institution_nm: str | None = None
    latitude: float | None = 36.7698
    longitude: float | None = 128.3167
    reference_date: date | None = None
    instt_code: str | None = None
    instt_nm: str | None = None
    raw: Any = field(default_factory=dict)


@dataclass(frozen=True)
class _Park:
    manage_no: str | None = "11170-00001"
    park_nm: str | None = "효창공원"
    park_se: str | None = "근린공원"
    rdnmadr: str | None = None
    lnmadr: str | None = "서울특별시 용산구 효창동 255"
    latitude: float | None = 37.544278
    longitude: float | None = 126.959255
    park_ar: float | None = None
    mvm_fclty: str | None = None
    amsmt_fclty: str | None = None
    cnvnnc_fclty: str | None = None
    cltr_fclty: str | None = None
    etc_fclty: str | None = None
    appn_ntfc_date: date | None = None
    institution_nm: str | None = None
    phone_number: str | None = None
    reference_date: date | None = None
    instt_code: str | None = "3020000"
    instt_nm: str | None = None
    raw: Any = field(default_factory=dict)


_CASES = [
    ("standard_special_streets", "run_feature_place_standard_special_streets", _Street(),
     replace(_Street(), stret_nm=" "), "special_street", "standard_special_streets"),
    ("standard_traditional_markets", "run_feature_place_standard_traditional_markets",
     _Market(), replace(_Market(), mrkt_nm=""), "traditional_market",
     "datagokr_traditional_markets"),
    # 농어촌체험휴양마을(ADR-132) — 지정 해제된 마을은 다음 적재에서 은퇴한다.
    ("standard_rural_experience_villages",
     "run_feature_place_standard_rural_experience_villages", _Village(),
     replace(_Village(), exprn_vilage_nm=""), "rural_experience_village",
     "datagokr_rural_experience_villages"),
    # 도시공원(ADR-132 리뷰 반영) — fetcher가 전량을 들고 있으므로 TourAPI처럼 부재 은퇴한다.
    ("standard_city_parks", "run_feature_place_standard_city_parks", _Park(),
     replace(_Park(), park_nm=""), "city_park", "datagokr_city_parks"),
]


@dataclass(frozen=True)
class _Current:
    source_entity_id: str
    raw_data: dict[str, Any]


class _Client:
    """직전 활성 원본만 돌려주는 client 대역(은퇴 가드가 읽는다)."""

    def __init__(self, current: list[_Current] | None = None) -> None:
        self.current = current or []
        self.reads: list[tuple[str, str]] = []

    async def read_current_source_records(
        self, *, provider: str, dataset_key: str
    ) -> tuple[list[_Current], int]:
        self.reads.append((provider, dataset_key))
        return self.current, len(self.current)


def _context(
    resource: str,
    records: list[Any],
    *,
    client: _Client | None = None,
    metadata: dict[str, Any] | None = None,
) -> Any:
    sink = metadata if metadata is not None else {}
    return cast(Any, SimpleNamespace(
        resources=SimpleNamespace(**{
            resource: records,
            "fetched_at": _FETCHED,
            "kor_travel_map_client": client or _Client(),
        }),
        log=SimpleNamespace(info=lambda *_: None, warning=lambda *_: None),
        add_output_metadata=sink.update,
    ))


@pytest.mark.parametrize(("resource", "run", "good", "blank", "entity", "dataset"), _CASES)
async def test_live_run_retires_absent_rows_from_a_complete_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    resource: str, run: str, good: Any, blank: Any, entity: str, dataset: str,
) -> None:
    del blank
    seen: dict[str, Any] = {}

    async def _fake_load(context: object, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    assert await getattr(assets, run)(_context(resource, [good])) == "loaded"
    assert seen["dataset_key"] == dataset
    assert seen["source_entity_type"] == entity
    assert seen["retire_absent_from_snapshot"] is True
    assert seen["authoritative_snapshot_complete"] is True
    assert seen["record_sync_state"] is True
    assert len(seen["bundles"]) == 1


@pytest.mark.parametrize(("resource", "run", "good", "blank", "entity", "dataset"), _CASES)
@pytest.mark.parametrize("which", ["empty", "all_blank"])
async def test_empty_snapshot_or_empty_conversion_never_reaches_the_load(
    monkeypatch: pytest.MonkeyPatch,
    resource: str, run: str, good: Any, blank: Any, entity: str, dataset: str, which: str,
) -> None:
    del good, entity, dataset

    async def _fake_load(context: object, **kwargs: Any) -> str:
        raise AssertionError("은퇴 적재에 닿으면 안 된다")

    monkeypatch.setattr(assets, "_load", _fake_load)
    records = [] if which == "empty" else [blank, blank]
    with pytest.raises(Failure):
        await getattr(assets, run)(_context(resource, records))


@pytest.mark.parametrize(
    ("env", "run", "resource"),
    [
        (
            "KOR_TRAVEL_MAP_STANDARD_CITY_PARKS_ENABLED",
            "run_feature_place_standard_city_parks",
            "standard_city_parks",
        ),
        (
            "KOR_TRAVEL_MAP_STANDARD_RURAL_EXPERIENCE_VILLAGES_ENABLED",
            "run_feature_place_standard_rural_experience_villages",
            "standard_rural_experience_villages",
        ),
    ],
)
async def test_kill_switch_stops_before_fetch_without_retry(
    monkeypatch: pytest.MonkeyPatch, env: str, run: str, resource: str
) -> None:
    """kill switch(기본 true)를 끄면 원천을 받기 전에 재시도 없이 멈춘다(ADR-132)."""
    monkeypatch.setenv(env, "false")

    class _Untouchable:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"꺼진 원천을 읽었다: {name}")

    async def _fake_load(context: object, **kwargs: Any) -> str:
        raise AssertionError("꺼진 원천을 적재했다")

    monkeypatch.setattr(assets, "_load", _fake_load)
    context = cast(Any, SimpleNamespace(resources=_Untouchable(), log=SimpleNamespace()))
    with pytest.raises(Failure) as raised:
        await getattr(assets, run)(context)
    assert raised.value.allow_retries is False
    assert env in str(raised.value.description)


async def test_city_parks_skip_excluded_kinds_and_record_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """어린이·소·묘지공원은 싣지 않고(소유자 결정 2026-11-30) 거른 수를 metadata에 남긴다."""
    monkeypatch.delenv("KOR_TRAVEL_MAP_STANDARD_CITY_PARKS_ENABLED", raising=False)
    rows = [
        _Park(),
        replace(_Park(), manage_no="11170-00002", park_nm="한강로어린이공원", park_se="어린이공원"),
        replace(_Park(), manage_no="11170-00003", park_nm="솔밭소공원", park_se="소공원"),
        replace(_Park(), manage_no="11170-00004", park_nm="테스트공원"),
    ]
    seen: dict[str, Any] = {}
    metadata: dict[str, Any] = {}

    async def _fake_load(context: object, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    result = await assets.run_feature_place_standard_city_parks(
        _context("standard_city_parks", rows, metadata=metadata)
    )
    assert result == "loaded"
    assert [b.source_record.source_entity_id for b in seen["bundles"]] == ["11170-00001::효창공원"]
    assert metadata["standard_rows_excluded_by_kind"] == {"소공원": 1, "어린이공원": 1}
    assert metadata["standard_test_rows_filtered"] == 1
    assert metadata["retire_guard_previous_active"] == 0


def _villages(institution: str, count: int) -> list[_Village]:
    return [
        replace(
            _Village(),
            exprn_vilage_nm=f"마을{institution}{index}",
            instt_code=institution,
            latitude=36.0 + index / 1000,
        )
        for index in range(count)
    ]


def _current(rows: list[_Village]) -> list[_Current]:
    return [
        _Current(f"{row.exprn_vilage_nm}::{row.signgu_nm}", {"instt_code": row.instt_code})
        for row in rows
    ]


async def test_village_retirement_stops_when_an_institution_vanishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """두 기관 파일의 합집합에서 한 기관(어촌어항공단)이 통째로 빠지면 은퇴 없이 멈춘다."""
    monkeypatch.delenv("KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO", raising=False)
    farm = _villages("B552149", 100)
    fishing = _villages("B553968", 8)
    client = _Client(_current(farm + fishing))

    async def _fake_load(context: object, **kwargs: Any) -> str:
        raise AssertionError("은퇴 적재에 닿으면 안 된다")

    monkeypatch.setattr(assets, "_load", _fake_load)
    with pytest.raises(Failure) as raised:
        await assets.run_feature_place_standard_rural_experience_villages(
            _context("standard_rural_experience_villages", farm, client=client)
        )
    assert raised.value.allow_retries is False
    assert "B553968" in str(raised.value.description)
    assert client.reads == [("data.go.kr-standard", "datagokr_rural_experience_villages")]


@pytest.mark.parametrize(
    ("dropped", "ratio_env", "allowed"),
    [(5, None, True), (11, None, False), (11, "0.2", True), (60, "1.0", True)],
)
async def test_village_retirement_absent_ratio_cap(
    monkeypatch: pytest.MonkeyPatch, dropped: int, ratio_env: str | None, allowed: bool
) -> None:
    """직전 활성 대비 부재 비율 상한(기본 10%) — 넘으면 멈추고, env로 그 run만 올린다(1.0 = 끔)."""
    if ratio_env is None:
        monkeypatch.delenv("KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO", raising=False)
    else:
        monkeypatch.setenv("KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO", ratio_env)
    rows = _villages("B552149", 100)
    client = _Client(_current(rows))
    seen: dict[str, Any] = {}

    async def _fake_load(context: object, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    context = _context("standard_rural_experience_villages", rows[dropped:], client=client)
    if allowed:
        result = await assets.run_feature_place_standard_rural_experience_villages(context)
        assert result == "loaded"
        assert seen["retire_absent_from_snapshot"] is True
    else:
        with pytest.raises(Failure, match="11.0%"):
            await assets.run_feature_place_standard_rural_experience_villages(context)
        assert not seen


async def test_missing_coordinates_stop_before_geocoding(monkeypatch: pytest.MonkeyPatch) -> None:
    """원천 좌표 형식이 바뀌어 모든 행이 결측이면 정지오코딩을 부르기 전에 멈춘다."""
    rows = [
        replace(_Park(), manage_no=f"11170-{index:05d}", park_nm=f"공원{index}", latitude=None)
        for index in range(60)
    ]
    called: list[object] = []

    async def _fail(*args: object, **kwargs: object) -> object:
        called.append(args)
        raise AssertionError("변환·적재에 닿으면 안 된다")

    monkeypatch.setattr(assets, "_transform_reusing_geo", _fail)
    monkeypatch.setattr(assets, "_load", _fail)
    with pytest.raises(Failure, match="정지오코딩") as raised:
        await assets.run_feature_place_standard_city_parks(_context("standard_city_parks", rows))
    assert raised.value.allow_retries is False
    assert not called


# -- 휴양림(전국휴양림표준데이터 공개 파일, 2026-12-02 리뷰 결정) ---------------------------------

_FOREST_FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "tests" / "unit" / "fixtures" / "krforest_recreation_forests_20261202.json"
)


@dataclass(frozen=True)
class _Forest:
    rcrfrst_nm: str | None
    ctprvn_nm: str | None
    rcrfrst_type: str | None
    rdnmadr: str | None
    telephone_number: str | None
    homepage_url: str | None
    latitude: float | None
    longitude: float | None
    instt_code: str | None
    aceptnc_co: int | None
    admfee: str | None
    stayng_posbl_yn: str | None
    main_fclty_nm: str | None
    reference_date: date | None
    raw: Any


def _forest_rows() -> list[_Forest]:
    rows = json.loads(_FOREST_FIXTURE.read_text(encoding="utf-8"))["rows"]

    def text(row: dict[str, str], key: str) -> str | None:
        return row[key].strip() or None

    return [
        _Forest(
            rcrfrst_nm=text(row, "RCRFRST_NM"),
            ctprvn_nm=text(row, "CTPRVN_NM"),
            rcrfrst_type=text(row, "RCRFRST_TYPE"),
            rdnmadr=text(row, "RDNMADR"),
            telephone_number=text(row, "TELEPHONE_NUMBER"),
            homepage_url=text(row, "HOMEPAGE_URL"),
            latitude=float(row["LATITUDE"]),
            longitude=float(row["LONGITUDE"]),
            instt_code=text(row, "INSTT_CODE"),
            aceptnc_co=int(row["ACEPTNC_CO"]) if row["ACEPTNC_CO"].isdigit() else None,
            admfee=text(row, "ADMFEE"),
            stayng_posbl_yn=text(row, "STAYNG_POSBL_YN"),
            main_fclty_nm=text(row, "MAIN_FCLTY_NM"),
            reference_date=date.fromisoformat(row["REFERENCE_DATE"]),
            raw=dict(row),
        )
        for row in rows
    ]


def _old_rule_keys(rows: list[_Forest]) -> list[_Current]:
    """이 변경 전 적재가 만든 키 — 원천 이름·시도 그대로(prod 2026-12-02 저장분과 같은 규칙)."""
    keys = sorted({f"{' '.join((row.rcrfrst_nm or '').split())}::{row.ctprvn_nm}" for row in rows})
    return [_Current(key, {"institution_code": None}) for key in keys]


async def test_recreation_forest_run_retires_absent_and_records_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """공개 파일 snapshot 전량을 한 번에 — 부재 은퇴·완전 snapshot으로 적재하고 거른 수를 남긴다."""
    monkeypatch.delenv("KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO", raising=False)
    rows = _forest_rows()
    seen: dict[str, Any] = {}
    metadata: dict[str, Any] = {}

    async def _fake_load(context: object, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    result = await assets.run_feature_place_krforest_recreation_forests(
        _context("krforest_recreation_forests", rows, metadata=metadata)
    )

    assert result == "loaded"
    assert seen["provider"] == "python-krforest-api"
    assert seen["dataset_key"] == "krforest_recreation_forests"
    assert seen["source_entity_type"] == "recreation_forest"
    assert seen["retire_absent_from_snapshot"] is True
    assert seen["authoritative_snapshot_complete"] is True
    assert metadata["recreation_forest_province_refiles_dropped"] == 15
    assert metadata["recreation_forest_duplicate_key_rows"] == 4
    keys = [bundle.feature.provider_natural_key for bundle in seen["bundles"]]
    assert len(keys) == len(set(keys)) == len(rows) - 15 - 4


async def test_recreation_forest_first_run_rekeys_pass_the_retirement_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """키 규칙 변경(옛 시도 이름·운영 상태 표기)과 도청 재등록 거름이 만든 부재는 설명된 부재다.

    실측 행 기준으로 옛 규칙 키의 부재가 10%를 넘지만 가드는 설명된 부재를 세지 않는다 — 적재는
    그 옛 feature를 은퇴시킨다.
    """
    monkeypatch.delenv("KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO", raising=False)
    rows = _forest_rows()
    previous = _old_rule_keys(rows)
    seen: dict[str, Any] = {}
    metadata: dict[str, Any] = {}

    async def _fake_load(context: object, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "loaded"

    monkeypatch.setattr(assets, "_load", _fake_load)
    await assets.run_feature_place_krforest_recreation_forests(
        _context(
            "krforest_recreation_forests", rows, client=_Client(previous), metadata=metadata
        )
    )

    present = {bundle.feature.provider_natural_key for bundle in seen["bundles"]}
    absent = [
        current.source_entity_id
        for current in previous
        if current.source_entity_id not in present
    ]
    assert len(absent) / len(previous) > 0.10  # 설명이 없으면 가드가 멈췄을 크기다
    assert metadata["retire_guard_absent"] == 0
    assert metadata["retire_guard_explained_absent"] == len(absent)
    assert "청태산휴양림::강원도" in metadata["retire_guard_explained_absent_ids"]
    assert "백운산자연휴양림::전라남도" in metadata["retire_guard_explained_absent_ids"]


async def test_recreation_forest_unexplained_disappearance_still_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """설명할 수 없는 부재(원천에서 휴양림이 사라짐)가 10%를 넘으면 여전히 은퇴 없이 멈춘다."""
    monkeypatch.delenv("KOR_TRAVEL_MAP_STANDARD_RETIRE_MAX_ABSENT_RATIO", raising=False)
    rows = _forest_rows()
    previous = _old_rule_keys(rows) + [
        _Current(f"사라진휴양림{index}::경기도", {"institution_code": None}) for index in range(20)
    ]

    async def _fake_load(context: object, **kwargs: Any) -> str:
        raise AssertionError("은퇴 적재에 닿으면 안 된다")

    monkeypatch.setattr(assets, "_load", _fake_load)
    with pytest.raises(Failure) as raised:
        await assets.run_feature_place_krforest_recreation_forests(
            _context("krforest_recreation_forests", rows, client=_Client(previous))
        )
    assert raised.value.allow_retries is False


async def test_recreation_forest_empty_snapshot_never_reaches_the_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_load(context: object, **kwargs: Any) -> str:
        raise AssertionError("은퇴 적재에 닿으면 안 된다")

    monkeypatch.setattr(assets, "_load", _fake_load)
    with pytest.raises(Failure):
        await assets.run_feature_place_krforest_recreation_forests(
            _context("krforest_recreation_forests", [])
        )
