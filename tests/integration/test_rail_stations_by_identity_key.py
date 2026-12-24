"""transport 역 키로 공개 역 장소를 찾는 조회(``GET /v1/features/rail-stations``) 통합 시험."""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kortravelmap.infra.feature_repo import (
    _RAIL_STATIONS_BY_IDENTITY_KEY_SQL,
    rail_stations_by_identity_key,
)
from tests.integration._subtype_seed import seed_feature_subtype

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

SEOUL_1 = "서울교통공사|1호선|133|서울역"
SEOUL_4 = "서울교통공사|4호선|426|서울역"
BROKEN = "깨짐|1호선|1|깨짐"
BUSAN_1 = "부산교통공사|1호선|113|부산역"


async def _station(
    session: AsyncSession,
    name: str,
    keys: list[str],
    *,
    category: str = "06030200",
    publication_state: str = "published",
) -> str:
    feature_id = str(uuid.uuid4())
    await session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, coord,
                lifecycle_state, publication_state, quality_state
            ) VALUES (
                CAST(:feature_id AS uuid), 'place', :name, :category,
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(126.97, 37.55), 4326),
                'active', :publication_state, 'valid'
            )
            """
        ),
        {
            "feature_id": feature_id,
            "name": name,
            "category": category,
            "publication_state": publication_state,
        },
    )
    ref: dict[str, Any] = {
        "kind": "rail_station",
        "anchor_identity_key": keys[0] if keys else "-",
        "lines": [{"identity_key": key, "source": "kric_public_file"} for key in keys],
    }
    await seed_feature_subtype(
        session,
        feature_id=feature_id,
        kind="place",
        detail={
            "place_kind": "rail_station",
            "facility_info": {"transport_ref": ref} if keys else {},
        },
    )
    return feature_id


async def test_finds_public_stations_for_many_keys_in_one_query(
    migrated_session: AsyncSession,
) -> None:
    seoul = await _station(migrated_session, "서울역", [SEOUL_1, SEOUL_4], category="06030300")
    busan = await _station(migrated_session, "부산역", [BUSAN_1])
    await _station(migrated_session, "키 없는 역", [])
    await _station(
        migrated_session, "숨긴 역", ["숨김|1호선|1|숨김"], publication_state="suppressed"
    )
    await _station(migrated_session, "역 아님", ["식당|1호선|1|식당"], category="02010100")
    for name, broken in (
        ("null 역", "null"), ("객체 역", f'{{"identity_key": "{BROKEN}"}}'),
        ("문자열 역", f'["{BROKEN}"]'), ("숫자 역", "[1]"),
    ):
        await migrated_session.execute(
            text(
                "UPDATE feature.feature_places SET facility_info = jsonb_build_object("
                "'transport_ref', jsonb_build_object('lines', CAST(:lines AS jsonb))) "
                "WHERE feature_id = CAST(:feature_id AS uuid)"
            ),
            {"lines": broken, "feature_id": await _station(migrated_session, name, ["임시"])},
        )
    await migrated_session.flush()

    rows = await rail_stations_by_identity_key(
        migrated_session,
        identity_keys=[
            SEOUL_4, BUSAN_1, SEOUL_1, SEOUL_1,
            "없음|1호선|1|없음", "숨김|1호선|1|숨김", "식당|1호선|1|식당", BROKEN,
        ],
    )

    assert {row["identity_key"]: (row["feature_uuid"], row["name"]) for row in rows} == {
        SEOUL_1: (seoul, "서울역"),
        SEOUL_4: (seoul, "서울역"),
        BUSAN_1: (busan, "부산역"),
    }
    assert len(rows) == 3
    assert all((row["lon"], row["lat"]) == pytest.approx((126.97, 37.55)) for row in rows)


async def test_reads_only_the_stations_of_the_keys(migrated_session: AsyncSession) -> None:
    """역이 많아도 키로 바로 찾는다. 역 전체를 읽던 때는 버퍼가 역 수에 비례했다."""
    # 앞 시험의 작은 표에서 자동으로 모인 통계가 있으면 "통계가 없을 때"가 아니다. 먼저 지운다.
    for table in ("feature_places", "features"):
        await migrated_session.execute(
            text("SELECT pg_catalog.pg_clear_relation_stats('feature', :table)"), {"table": table}
        )
        await migrated_session.execute(
            text(
                "SELECT pg_catalog.pg_clear_attribute_stats('feature', :table, attname, false) "
                "FROM pg_catalog.pg_stats WHERE schemaname = 'feature' AND tablename = :table"
            ),
            {"table": table},
        )
    await migrated_session.execute(
        text(
            """
            WITH station AS (
                INSERT INTO feature.features (
                    feature_id, kind, name, category, coord,
                    lifecycle_state, publication_state, quality_state
                )
                SELECT gen_random_uuid(), 'place', '역 ' || n, '06030200',
                       x_extension.ST_SetSRID(x_extension.ST_MakePoint(127, 37), 4326),
                       'active', 'published', 'valid'
                  FROM generate_series(1, 1500) AS n
                RETURNING feature_id, name
            )
            INSERT INTO feature.feature_places (feature_id, kind, place_kind, facility_info)
            SELECT feature_id, 'place', 'rail_station',
                   jsonb_build_object('transport_ref', jsonb_build_object('lines',
                       jsonb_build_array(jsonb_build_object('identity_key', name || '|1'),
                                         jsonb_build_object('identity_key', name || '|2'))))
              FROM station
            """
        )
    )
    keys = [f"역 {n}|{line}" for n in range(1, 11) for line in (1, 2)]
    # 통계가 있을 때와 없을 때(올린 직후) 모두 색인을 쓴다.
    explain = text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + _RAIL_STATIONS_BY_IDENTITY_KEY_SQL)
    for statement in (None, "ANALYZE feature.feature_places", "ANALYZE feature.features"):
        if statement is not None:
            await migrated_session.execute(text(statement))
        raw = (
            await migrated_session.execute(explain, {"identity_keys": keys})
        ).scalar_one()
        [plan] = json.loads(raw) if isinstance(raw, str) else raw
        assert "idx_feature_places_transport_lines" in json.dumps(plan), plan
        buffers = plan["Plan"]["Shared Hit Blocks"] + plan["Plan"]["Shared Read Blocks"]
        assert buffers < 600, (statement, buffers, plan)
    rows = await rail_stations_by_identity_key(migrated_session, identity_keys=keys)
    assert {row["identity_key"]: row["name"] for row in rows} == {
        key: key.split("|")[0] for key in keys
    }
