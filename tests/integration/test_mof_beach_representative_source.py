"""ADR-129 × ADR-133: 다중 원천 Feature에서 해양수산부 해수욕장 적재 — 실제 PG.

- 해양수산부(khoa)가 **비대표**(병합 master에 나중에 붙은 primary)면
  ``visitor_info.beach``를 포함한 관측은 master의 base·effective에 닿지 않고
  원천별 보조 관측(``feature.feature_secondary_source_fields``)으로만 간다.
- 해양수산부가 **대표**(먼저 붙음)면 병합 loser에 남은 claim으로 적재한 관측이
  fan-out으로 master base에 닿는다 — 표시 이름("경포" → "경포해수욕장")·
  ``visitor_info.beach``가 master에 반영된다(ADR-129 결정 3·4, ADR-133 결정
  6·7의 prod 1건 모양).

변환은 ``beaches_to_bundles``·``tourapi_attractions_to_bundles``(provider SDK
응답 모양의 fixture), 적재는 ``load_bundles``, 병합은 ``apply_feature_merge``
(API runtime role) 그대로다.

ADR-133(#1589, alembic ``462_representative_base_writes``) 위에서 돈다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.core.ids import make_payload_hash, make_source_record_key
from kortravelmap.dto import Address, Coordinate, FeatureBundle
from kortravelmap.infra import feature_identity
from kortravelmap.infra.feature_repo import load_bundles
from kortravelmap.infra.merge_repo import apply_feature_merge
from kortravelmap.providers.khoa import (
    DATASET_KEY_BEACHES,
    KHOA_PROVIDER_NAME,
    beaches_to_bundles,
)
from kortravelmap.providers.visitkorea_attractions import (
    DATASET_KEY_VISITKOREA_ATTRACTIONS,
    tourapi_attractions_to_bundles,
)
from tests.integration.conftest import as_api_runtime

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_FETCHED = datetime(2026, 11, 30, 3, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _Beach:
    """``khoa.OceanBeachInfo`` 모양(강원 경포 — 2026-11-29 진단 호출의 행 모양)."""

    name: str = "경포"
    sido_name: str = "강원"
    gugun_name: str | None = "강릉시"
    latitude: float | None = 37.8055
    longitude: float | None = 128.9077
    beach_kind: str | None = "모래"
    image_url: str | None = None
    beach_width_m: float | None = 60.0
    beach_length_m: float | None = 1800.0
    link_url: str | None = "http://www.gn.go.kr/tour/"
    link_name: str | None = "솔향강릉"
    emergency_contact: str | None = "강릉시보건소(033-660-7500)"
    raw: Any = field(default_factory=dict)


@dataclass(frozen=True)
class _TourItem:
    """TourAPI ``areaBasedList2`` 행 모양(같은 해수욕장, 이름 "경포해변")."""

    content_id: str = "2658397"
    title: str = "경포해변"
    content_type_id: str | None = "12"
    addr1: str | None = "강원특별자치도 강릉시 창해로 514"
    addr2: str | None = None
    zipcode: str | None = None
    tel: str | None = None
    first_image: str | None = None
    first_image2: str | None = None
    map_x: float | None = 128.9085
    map_y: float | None = 37.8051
    lcls_systm1: str | None = "NA"
    lcls_systm2: str | None = "NA02"
    lcls_systm3: str | None = "NA020900"  # 해변·해수욕장 → 01050100
    l_dong_regn_cd: str | None = "51"
    l_dong_signgu_cd: str | None = "150"
    created_time: datetime | None = None
    modified_time: datetime | None = datetime(2026, 6, 1, tzinfo=UTC)
    copyright_division_code: str | None = "Type1"
    overview: str | None = "경포대 앞 백사장"
    homepage: str | None = None


async def _reverse(coord: Coordinate) -> Address:
    del coord
    return Address(bjd_code="5115010100", sigungu_code="51150", sido_code="51")


async def _khoa(**changes: Any) -> FeatureBundle:
    [bundle] = await beaches_to_bundles(
        [_Beach(**changes)], fetched_at=_FETCHED, reverse_geocoder=_reverse
    )
    return bundle


def _before_adr129(bundle: FeatureBundle) -> FeatureBundle:
    """이 PR 전 변환기가 만든 모양 — 판 키·새 원천 키·방문 안내 없음, 표시 이름 = 원천 정점명."""

    raw = {
        key: value
        for key, value in bundle.source_record.raw_data.items()
        if key in {"name", "sido_name", "gugun_name", "beach_kind", "image_url", "latitude",
                   "longitude"}
    }
    payload_hash = make_payload_hash(raw)
    record_key = make_source_record_key(
        provider=KHOA_PROVIDER_NAME,
        dataset_key=DATASET_KEY_BEACHES,
        source_entity_type=bundle.source_record.source_entity_type,
        source_entity_id=bundle.source_record.source_entity_id,
        raw_payload_hash=payload_hash,
    )
    detail = bundle.feature.detail
    assert detail is not None
    facility = {k: v for k, v in detail.facility_info.items() if k != "visitor_info"}  # type: ignore[union-attr]
    return FeatureBundle(
        feature=bundle.feature.model_copy(
            update={
                "name": str(raw["name"]),
                "detail": detail.model_copy(update={"facility_info": facility}),
            }
        ),
        source_record=bundle.source_record.model_copy(
            update={"raw_data": raw, "raw_payload_hash": payload_hash,
                    "source_record_key": record_key}
        ),
        source_link=bundle.source_link.model_copy(update={"source_record_key": record_key}),
    )


async def _tour() -> FeatureBundle:
    [bundle] = await tourapi_attractions_to_bundles(
        [_TourItem()], fetched_at=_FETCHED, reverse_geocoder=_reverse
    )
    return bundle


async def _uuid(session: AsyncSession, bundle: FeatureBundle) -> str:
    identity = await feature_identity.resolve_feature_identity(session, bundle.feature.feature_id)
    assert identity is not None
    return str(identity.feature_id)


async def _entity(session: AsyncSession, dataset_key: str) -> str:
    return str(
        await session.scalar(
            text(
                "SELECT se.source_entity_key FROM provider_sync.source_entities se "
                "JOIN provider_sync.provider_datasets d USING (provider_dataset_id) "
                "WHERE d.dataset_key = :dataset"
            ),
            {"dataset": dataset_key},
        )
    )


async def _merge(session: AsyncSession, *, master: str, loser: str) -> None:
    async with session.begin_nested(), as_api_runtime(session):
        await apply_feature_merge(
            session, master_id=master, loser_id=loser, reason="ADR-129 beach merge test"
        )


async def _state(session: AsyncSession, feature_id: str) -> dict[str, Any]:
    row = (
        await session.execute(
            text("""
            SELECT f.name, p.place_kind, p.facility_info, ps.source_entity_key AS representative,
                   (SELECT array_agg(DISTINCT b.source_entity_key)
                      FROM feature.feature_base_field_values b
                     WHERE b.feature_id = f.feature_id) AS base_owners
            FROM feature.features f
            JOIN feature.feature_places p USING (feature_id)
            JOIN feature.feature_primary_sources ps USING (feature_id)
            WHERE f.feature_id = CAST(:feature AS uuid)"""),
            {"feature": feature_id},
        )
    ).mappings().one()
    secondary = {
        str(r["source_entity_key"]): r["field_values"]
        for r in (
            await session.execute(
                text(
                    "SELECT source_entity_key, field_values "
                    "FROM feature.feature_secondary_source_fields "
                    "WHERE feature_id = CAST(:feature AS uuid)"
                ),
                {"feature": feature_id},
            )
        ).mappings()
    }
    return {**dict(row), "secondary": secondary}


async def test_non_representative_mof_beach_goes_to_secondary_only(
    migrated_session: AsyncSession,
) -> None:
    """TourAPI가 먼저 붙은 병합 master — 해양수산부 갱신(``visitor_info.beach`` 포함)은
    보조 관측뿐이다."""

    session = migrated_session
    tour = await _tour()
    await load_bundles(session, [tour])  # TourAPI 연결이 먼저 → 병합 뒤 대표
    first = await _khoa()
    await load_bundles(session, [first])
    master, loser = await _uuid(session, tour), await _uuid(session, first)
    tour_entity = await _entity(session, DATASET_KEY_VISITKOREA_ATTRACTIONS)
    khoa_entity = await _entity(session, DATASET_KEY_BEACHES)
    await _merge(session, master=master, loser=loser)
    before = await _state(session, master)
    assert before["representative"] == tour_entity
    assert before["name"] == "경포해변"

    # 해양수산부 갱신(폭이 바뀐 새 관측). claim은 loser, fan-out이 master에 보낸다.
    result = await load_bundles(session, [await _khoa(beach_width_m=75.0)])
    after = await _state(session, master)
    # base·effective는 대표(TourAPI) 그대로 — 이름·place_kind·방문 안내 출처.
    assert after["name"] == "경포해변"
    assert after["place_kind"] == before["place_kind"] != "beach"
    assert after["base_owners"] == [tour_entity]
    visitor = after["facility_info"].get("visitor_info") or {}
    assert "beach" not in visitor
    assert visitor.get("source") != "mof_beach"
    # 해양수산부의 관측은 원천별 보조 관측에만 남는다(방문 안내 포함).
    kept = after["secondary"][khoa_entity]
    assert kept["core.name"] == "경포해수욕장"
    beach = kept["place.facility_info"]["visitor_info"]["beach"]
    assert beach["width_m"] == 75.0
    assert beach["emergency_contact"] == "강릉시보건소(033-660-7500)"
    assert kept["place.facility_info"]["visitor_info"]["source"] == "mof_beach"
    assert result.secondary_observed >= 1


async def test_loser_claim_fans_out_display_name_to_master(
    migrated_session: AsyncSession,
) -> None:
    """해양수산부가 먼저 붙은 병합 master(prod 1건의 모양) — loser claim 적재가 master
    이름까지 간다."""

    session = migrated_session
    old = _before_adr129(await _khoa())
    await load_bundles(session, [old])  # 이 PR 전 적재: 이름 "경포", 방문 안내 없음
    tour = await _tour()
    await load_bundles(session, [tour])
    master, loser = await _uuid(session, tour), await _uuid(session, old)
    khoa_entity = await _entity(session, DATASET_KEY_BEACHES)
    tour_entity = await _entity(session, DATASET_KEY_VISITKOREA_ATTRACTIONS)
    # 병합이 남기는 행은 TourAPI 쪽(원천 점수) — 대표는 먼저 붙은 해양수산부(ADR-125·133).
    await _merge(session, master=master, loser=loser)
    merged = await _state(session, master)
    assert merged["representative"] == khoa_entity
    assert merged["name"] == "경포"  # 대표의 (옛) 관측으로 다시 투영됐다
    assert merged["place_kind"] == "beach"

    # 이 PR의 첫 적재: 변환 판으로 hash가 바뀌어 다시 쓴다. claim은 loser — fan-out이
    # master base에 닿는다.
    await load_bundles(session, [await _khoa()])
    after = await _state(session, master)
    assert after["name"] == "경포해수욕장"
    assert after["place_kind"] == "beach"
    assert after["base_owners"] == [khoa_entity]
    visitor = after["facility_info"]["visitor_info"]
    assert visitor["source"] == "mof_beach"
    assert visitor["beach"]["width_m"] == 60.0
    # 밀린 TourAPI 값은 보조 관측으로 남는다(재투영 때 옮겨졌다).
    assert after["secondary"][tour_entity]["core.name"] == "경포해변"
    # claim Feature(loser)도 같은 관측을 받는다 — fan-out은 claim 쓰기에 더해 간다.
    assert (
        await session.scalar(
            text("SELECT name FROM feature.features WHERE feature_id = CAST(:id AS uuid)"),
            {"id": loser},
        )
    ) == "경포해수욕장"
