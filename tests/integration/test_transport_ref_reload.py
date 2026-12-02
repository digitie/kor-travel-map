"""transport 기준정보 place의 ``transport_ref`` — 저장 왕복·기존 행 재기록·공개 상세 투영.

- 철도역 묶음을 적재하면 ``feature_places.facility_info.transport_ref``에 노선마다 transport 원래
  identity key(``|`` 유지)가 남는다.
- 이 키가 생기기 전 적재된 행(``transport_ref`` 없는 payload)은 **다음 정기 적재**가 다시 쓴다 —
  raw에도 같은 값을 실어 payload hash가 바뀌므로 unchanged-skip(ADR-108)에 걸리지 않는다. 수동
  backfill이 필요 없다는 근거다.
- 같은 payload를 다시 적재하면 아무것도 바뀌지 않는다(row_revision 불변).
- 공개 상세(``GET /v1/features/{id}``의 투영)는 그것을 최상위 typed ``transport_ref``로 내고
  ``detail.facility_info``에서는 뺀다.

세션은 테스트마다 롤백된다(``migrated_session``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from kortravelmap.api.routers.features import _detail_from_row
from sqlalchemy import text

from kortravelmap.dto import TRANSPORT_REF_KEY, FeatureBundle, RailStationTransportRef
from kortravelmap.infra import feature_identity, feature_repo
from kortravelmap.infra.feature_repo import load_bundles
from kortravelmap.providers.kor_travel_transport import (
    DATASET_KEY_RAIL_STATIONS,
    parse_rail_station,
)
from kortravelmap.providers.transport_reference_places import _bundle, rail_stations_to_bundles

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_FETCHED = datetime(2026, 12, 1, 19, 30, tzinfo=UTC)
_REFETCHED = datetime(2026, 12, 8, 19, 30, tzinfo=UTC)


def _rail(natural_key: str, name: str, operator: str, lat: float, lon: float) -> Any:
    parts = natural_key.split("|")
    return parse_rail_station(
        {
            "natural_key": natural_key,
            "source": "kric_file",
            "name": name,
            "operator_name": operator,
            "line_name": parts[1],
            "station_number": parts[2],
            "latitude": lat,
            "longitude": lon,
            "operator_code": "S1" if operator == "서울교통공사" else None,
            "line_code": "1" if operator == "서울교통공사" else None,
            "station_code": "0150" if operator == "서울교통공사" else None,
            "code_station_name": None,
            "code_collected_at": None,
            "code_active": operator == "서울교통공사",
            "mapping_method": None,
            "mapping_revision": "r1",
            "admin": None,
        }
    )


_ROWS = [
    _rail("서울교통공사|1호선|133|서울역", "서울역", "서울교통공사", 37.5546, 126.9706),
    _rail("한국철도공사|경의중앙선|P313|서울", "서울", "한국철도공사", 37.5540, 126.9702),
]


def _without_transport_ref(bundle: FeatureBundle) -> FeatureBundle:
    """이 키가 생기기 전 변환기가 만들던 bundle — facility_info·raw 모두 ``transport_ref`` 없음."""
    feature = bundle.feature
    detail = feature.detail
    assert detail is not None
    facility = {
        k: v
        for k, v in detail.facility_info.items()  # type: ignore[union-attr]
        if k != TRANSPORT_REF_KEY
    }
    raw = {k: v for k, v in bundle.source_record.raw_data.items() if k != TRANSPORT_REF_KEY}
    assert feature.coord is not None
    assert feature.address is not None
    return _bundle(
        dataset_key=DATASET_KEY_RAIL_STATIONS,
        entity_type=bundle.source_record.source_entity_type,
        natural_key=feature.provider_natural_key or "",
        name=feature.name,
        category=feature.category,
        coord=feature.coord,
        address=feature.address,
        place_kind=detail.place_kind,  # type: ignore[union-attr]
        marker_color=feature.marker_color or "P-10",
        facility_info=facility,
        raw_data=raw,
        fetched_at=bundle.source_record.fetched_at,
    )


async def _stored(session: AsyncSession, feature_id: str) -> tuple[dict[str, Any], int]:
    row = (
        await session.execute(
            text(
                "SELECT p.facility_info, f.row_revision FROM feature.feature_places AS p "
                "JOIN feature.features AS f USING (feature_id) "
                "WHERE p.feature_id = CAST(:id AS uuid)"
            ),
            {"id": feature_id},
        )
    ).one()
    return dict(row[0]), int(row[1])


async def test_next_load_rewrites_rows_loaded_before_transport_ref(
    migrated_session: AsyncSession,
) -> None:
    session = migrated_session
    [current] = await rail_stations_to_bundles(_ROWS, fetched_at=_FETCHED)
    legacy = _without_transport_ref(current)
    assert legacy.source_record.raw_payload_hash != current.source_record.raw_payload_hash

    # 배포 전 적재 — transport_ref 없음.
    await load_bundles(session, [legacy])
    identity = await feature_identity.resolve_feature_identity(
        session, current.feature.feature_id
    )
    assert identity is not None
    facility, revision_before = await _stored(session, identity.feature_id)
    assert TRANSPORT_REF_KEY not in facility

    # 배포 뒤 첫 정기 적재 — 원천 행은 그대로인데 payload가 달라 Feature 본문을 다시 쓴다.
    [reloaded] = await rail_stations_to_bundles(
        _ROWS,
        fetched_at=_REFETCHED,
        existing_natural_keys={current.feature.provider_natural_key or ""},
    )
    await load_bundles(session, [reloaded])
    facility, revision_after = await _stored(session, identity.feature_id)
    assert revision_after > revision_before
    ref = RailStationTransportRef.model_validate(facility[TRANSPORT_REF_KEY])
    assert ref.anchor_identity_key == "서울교통공사|1호선|133|서울역"
    assert [line.identity_key for line in ref.lines] == [
        "서울교통공사|1호선|133|서울역",
        "한국철도공사|경의중앙선|P313|서울",
    ]
    assert ref.lines[0].station_code == "0150"
    # 운영기관·노선 요약 칸은 그대로다.
    assert facility["line_count"] == 2

    # 같은 payload를 다시 적재하면 아무것도 바뀌지 않는다.
    await load_bundles(session, [reloaded])
    _, revision_again = await _stored(session, identity.feature_id)
    assert revision_again == revision_after

    # 공개 상세 투영 — 최상위 typed 필드가 정본이고 facility_info에서는 빠진다.
    row = await feature_repo.get_public_feature_row(session, identity.feature_id)
    assert row is not None
    detail = _detail_from_row(row)
    assert isinstance(detail.transport_ref, RailStationTransportRef)
    assert detail.transport_ref == ref
    assert TRANSPORT_REF_KEY not in detail.detail["facility_info"]
    assert detail.detail["facility_info"]["line_count"] == 2
