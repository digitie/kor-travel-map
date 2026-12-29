"""ADR-067 공개 projection의 3축 상태 matrix 통합 테스트.

T-VN-34B에서 ``feature.public_features``는 lifecycle=active,
publication=published, quality=valid의 교집합만 노출한다. retired lifecycle은
항상 숨기고, active지만 draft/suppressed publication 또는 quarantined quality인
행도 같은 공개 경로 어디에서도 노출하지 않는다.

상태별 fixture × 공개 read 경로(detail/batch/bbox/cluster/search/nearby/
in-area/collection/curated/public views) 교차 검사. (weather anchor·기상특보 이력
경로는 ADR-105로 제거했다.)
공개 술어는 alembic 0096의 VIEW 한 곳에만 정의된다 — 본 테스트는 그 술어의
소비자들이 전부 같은 판정을 내리는지 검증한다.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from sqlalchemy import text

from kortravelmap.infra import (
    curation_repo,
    feature_repo,
    public_views_repo,
)
from kortravelmap.infra.feature_repo import bbox_arm_binds, feature_match_binds
from kortravelmap.infra.poi_cache_target_repo import upsert_poi_cache_target
from tests.integration._subtype_seed import seed_feature_subtype
from tests.integration.perf_gate import explain_plan, index_names

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))
_NOW = datetime(2026, 7, 19, 12, 0, tzinfo=_KST)
_SEARCH_CURSOR_KEY = b"integration-feature-search-cursor-signing-key-0001"

# 서울시청 근처 bbox.
_BBOX = {"min_lon": 126.9, "min_lat": 37.5, "max_lon": 127.1, "max_lat": 37.7}


def _fixture_feature_uuid(label: str) -> str:
    """fixture 표찰(``pfv:paths:active`` 류)을 결정적 uuid로 옮긴다 (T-VN-39).

    재키(309) 뒤 ``feature.features.feature_id``는 uuid다. 이 파일이 쓰던 표찰은
    uuid 표기가 아니라 identity 열에 애초에 들어갈 수 없고, ADR-098에서 정본 키는
    **서버가 발급하는 랜덤 UUIDv7**이라 값이 뜻을 담지도 않는다. 표찰이 지니던
    "어느 fixture인가"는 ``name``과 각 테스트의 ``ids`` 매핑이 이미 들고 있으므로
    여기서 필요한 것은 표찰마다 유일하고 재현 가능한 uuid 하나뿐이다.

    ``uuid5``로 접는 이유는 실패 메시지의 uuid를 표찰로 되짚기 위해서다 — 같은
    표찰이면 항상 같은 값이고, ``test_alias_map_collation_glibc``가 이미 같은 방식을
    쓴다. version/variant 니블만 v7로 다시 찍어 재키 뒤 실제로 흐르는 값과 **모양까지**
    같게 둔다(정본 키가 v7이라는 것이 ADR-098의 선언이다).
    """
    raw = bytearray(uuid5(NAMESPACE_URL, label).bytes)
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(raw)))


async def _ins_feature(
    session: AsyncSession,
    *,
    feature_id: str,
    name: str,
    lifecycle_state: str = "active",
    publication_state: str = "published",
    quality_state: str = "valid",
    kind: str = "place",
    category: str = "06020000",
    lon: float = 126.978,
    lat: float = 37.5665,
    detail: str = "{}",
    geom_wkt: str | None = None,
    sido: str = "11",
    sigungu: str = "11140",
    bjd: str = "1114010100",
) -> None:
    await session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, coord,
                lifecycle_state, publication_state, quality_state,
                sido_code, sigungu_code, legal_dong_code, updated_at
            )
            VALUES (
                CAST(:feature_id AS uuid), :kind, :name, :category,
                x_extension.ST_SetSRID(
                    x_extension.ST_MakePoint(
                        CAST(:lon AS double precision),
                        CAST(:lat AS double precision)
                    ),
                    4326
                ),
                :lifecycle_state, :publication_state, :quality_state,
                :sido, :sigungu, :bjd, CAST(:updated_at AS timestamptz)
            )
            """
        ),
        {
            "feature_id": feature_id,
            "kind": kind,
            "name": name,
            "category": category,
            "lon": lon,
            "lat": lat,
            "lifecycle_state": lifecycle_state,
            "publication_state": publication_state,
            "quality_state": quality_state,
            "sido": sido,
            "sigungu": sigungu,
            "bjd": bjd,
            "updated_at": _NOW,
        },
    )
    # T-VN-35(ADR-086): kind별 값의 정본은 subtype이다 — core INSERT만으로는
    # 조립 뷰가 돌려주는 detail이 비어 있다.
    await seed_feature_subtype(
        session,
        feature_id=feature_id,
        kind=kind,
        detail=json.loads(detail),
        geom_wkt=geom_wkt,
    )
    await session.flush()


# 유효한 3축 tuple 전체: active 3×2 조합과 retired/suppressed 2조합.
_STATE_MATRIX: tuple[tuple[str, str, str, str, bool], ...] = (
    ("active", "active", "published", "valid", True),
    ("quarantined", "active", "published", "quarantined", False),
    ("draft", "active", "draft", "valid", False),
    ("draft-quarantined", "active", "draft", "quarantined", False),
    ("suppressed", "active", "suppressed", "valid", False),
    ("suppressed-quarantined", "active", "suppressed", "quarantined", False),
    ("retired", "retired", "suppressed", "valid", False),
    ("retired-quarantined", "retired", "suppressed", "quarantined", False),
)


async def _seed_matrix(
    session: AsyncSession, prefix: str, *, name_token: str, **kw: Any
) -> dict[str, str]:
    """유효 3축 상태 matrix 8종을 넣고 suffix→feature_id 매핑을 돌려준다.

    ``prefix``는 더 이상 ``feature_id``의 접두사가 아니다(재키 뒤 그 열은 uuid다) —
    표찰 namespace로만 남아 테스트끼리 uuid가 겹치지 않게 한다. 어느 행이 어느
    상태인지는 반환하는 ``ids`` 매핑이 정본이다.
    """
    ids: dict[str, str] = {}
    for i, (suffix, lifecycle_state, publication_state, quality_state, _public) in enumerate(
        _STATE_MATRIX
    ):
        fid = _fixture_feature_uuid(f"{prefix}:{suffix}")
        await _ins_feature(
            session,
            feature_id=fid,
            name=f"{name_token} {suffix}",
            lifecycle_state=lifecycle_state,
            publication_state=publication_state,
            quality_state=quality_state,
            # 같은 좌표에 몰리지 않게 미세 offset (bbox/반경 안 유지).
            lon=126.978 + i * 0.0001,
            lat=37.5665 + i * 0.0001,
            **kw,
        )
        ids[suffix] = fid
    return ids


def _expected_public(ids: dict[str, str]) -> set[str]:
    return {ids[suffix] for suffix, _l, _p, _q, public in _STATE_MATRIX if public}





async def test_view_exists_with_single_predicate(migrated_session: AsyncSession) -> None:
    """0096 view가 ADR-067의 3축 공개 predicate를 단독으로 가진다."""
    viewdef = (
        await migrated_session.execute(
            text("SELECT pg_get_viewdef('feature.public_features'::regclass, true)")
        )
    ).scalar_one()
    for column, value in (
        ("lifecycle_state", "active"),
        ("publication_state", "published"),
        ("quality_state", "valid"),
    ):
        assert re.search(rf"{column}(::text)? = '{value}'(::text)?", viewdef)
    # legacy status는 반환 shape에 남아도 predicate가 되어서는 안 된다.
    assert re.search(r"\bstatus(::text)?\s*=", viewdef) is None
    assert re.search(r"\bdeleted_at\s+IS\s+NULL\b", viewdef) is None


async def test_view_membership_matches_state_matrix(migrated_session: AsyncSession) -> None:
    ids = await _seed_matrix(migrated_session, "pfv:member", name_token="멤버십장소")
    # 재키 전에는 seed를 ``feature_id LIKE 'pfv:member:%'``로 다시 집었다. 정본 키가
    # uuid가 된 지금 그 축은 존재하지 않으므로(그리고 되살려서도 안 된다 — 키에 뜻을
    # 담지 않는 것이 ADR-098의 요지다) 방금 심은 8행을 명시적으로 건다. 재는 것은
    # 종전과 같다: 그 8행 중 view가 통과시키는 것은 active tuple 하나뿐이다.
    rows = (
        await migrated_session.execute(
            text(
                "SELECT CAST(feature_id AS text) FROM feature.public_features "
                "WHERE feature_id = ANY(CAST(:feature_ids AS uuid[]))"
            ),
            {"feature_ids": list(ids.values())},
        )
    ).scalars()
    assert set(rows) == _expected_public(ids) == {ids["active"]}


async def test_bbox_cluster_search_nearby_share_projection(
    migrated_session: AsyncSession,
) -> None:
    """bbox(경량/geometry)·cluster·search(q/bbox)·nearby가 같은 공개 집합을 돌려준다."""
    ids = await _seed_matrix(migrated_session, "pfv:paths", name_token="교차로장소")
    public = _expected_public(ids)

    # bbox reader는 DTO가 아니라 raw row를 돌려주므로 ``feature_id`` 슬롯은 재키 뒤
    # uuid 값이다 — 경계로 나가는 text 표기는 ``feature_uuid`` 슬롯이 계속 진다
    # (309 뷰 재생성). 여기서 재는 것은 membership이므로 text로 맞춰 비교한다.
    bbox_rows = await feature_repo.features_in_bbox(
        migrated_session, **_BBOX, price_stale_hide_days=None
    )
    assert {str(r["feature_id"]) for r in bbox_rows} == public
    assert {r["feature_uuid"] for r in bbox_rows} == public

    bbox_geom_rows = await feature_repo.features_in_bbox(
        migrated_session, **_BBOX, include_geometry=True, price_stale_hide_days=None
    )
    assert {str(r["feature_id"]) for r in bbox_geom_rows} == public

    clusters = await feature_repo.cluster_features_in_bbox(
        migrated_session, **_BBOX, cluster_unit="sigungu"
    )
    assert {c["cluster_key"]: c["feature_count"] for c in clusters} == {"11140": 1}

    search_q = await feature_repo.search_features(
        migrated_session,
        q="교차로장소",
        include_total=True,
        cursor_signing_key=_SEARCH_CURSOR_KEY,
    )
    assert {item.feature_id for item in search_q.items} == public
    assert search_q.total_count == len(public)

    search_bbox = await feature_repo.search_features(
        migrated_session,
        bbox=(_BBOX["min_lon"], _BBOX["min_lat"], _BBOX["max_lon"], _BBOX["max_lat"]),
        cursor_signing_key=_SEARCH_CURSOR_KEY,
    )
    assert {item.feature_id for item in search_bbox.items} == public

    nearby = await feature_repo.features_nearby(
        migrated_session, lon=126.978, lat=37.5665, radius_m=500.0, limit=50
    )
    assert {item.feature_id for item in nearby.items} == public

    # 과도기에는 ``features_nearby(statuses=...)``가 남아 있었고, 여기서 "그 인자를
    # 넘겨도 3축 공개 membership이 흔들리지 않는다"를 단언했다. T-VN-34C가 인자
    # 자체를 없앴으므로 그 단언은 이제 signature가 대신한다 — 존재하지 않는 인자는
    # 결과를 좁힐 수도 넓힐 수도 없다. 호출을 남기면 legacy status를 공개 경로의
    # 입력으로 되살리는 셈이라 삭제한다. 위 ``nearby`` 단언이 공개 집합의 정본이다.


async def test_detail_and_batch_rows_use_projection(migrated_session: AsyncSession) -> None:
    """단건(detail)·batch가 F-1 양방향 모두에서 view와 같은 판정을 내린다."""
    ids = await _seed_matrix(migrated_session, "pfv:detail", name_token="상세장소")

    # active지만 비공개 tuple과 retired tuple 모두 payload 없이 숨긴다.
    for suffix, _lifecycle, _publication, _quality, public in _STATE_MATRIX:
        row = await feature_repo.get_public_feature_row(migrated_session, ids[suffix])
        assert (row is not None) is public, f"single read mismatch for {suffix}"

    # ghost는 "심지 않은 정본 키"다 — 재키 뒤 이 자리는 uuid[]로 캐스팅되므로
    # 표찰이 아니라 실재하지 않는 uuid여야 한다.
    all_ids = [ids[suffix] for suffix, *_ in _STATE_MATRIX] + [
        _fixture_feature_uuid("pfv:detail:ghost")
    ]
    rows = await feature_repo.get_public_feature_rows_by_ids(migrated_session, all_ids)
    assert set(rows) == _expected_public(ids)
    # raw read(admin/감사)는 기존 계약 유지 — 전 상태 반환.
    raw = await feature_repo.get_feature_rows_by_ids(migrated_session, all_ids)
    assert set(raw) == {ids[suffix] for suffix, *_ in _STATE_MATRIX}


async def test_service_batch_classifies_five_states_in_request_order(
    migrated_session: AsyncSession,
) -> None:
    ids = await _seed_matrix(migrated_session, "pfv:service", name_token="서비스장소")
    unchanged_id = _fixture_feature_uuid("pfv:service:unchanged")
    await _ins_feature(
        migrated_session,
        feature_id=unchanged_id,
        name="변경 없는 서비스장소",
    )
    unchanged_row = await feature_repo.get_public_feature_row(migrated_session, unchanged_id)
    assert unchanged_row is not None

    requested = (
        (ids["active"], None),
        (ids["retired"], None),
        (ids["retired-quarantined"], None),
        (ids["draft"], None),
        (ids["suppressed"], None),
        (ids["quarantined"], None),
        (_fixture_feature_uuid("pfv:service:ghost"), None),
        (unchanged_id, int(unchanged_row["row_revision"])),
    )
    batch = await feature_repo.get_service_feature_batch_items(migrated_session, requested)

    assert [item.feature_id for item in batch] == [feature_id for feature_id, _ in requested]
    assert [item.state for item in batch] == [
        "found",
        "retired",
        "retired",
        "suppressed",
        "suppressed",
        "suppressed",
        "missing",
        "unchanged",
    ]
    assert batch[0].trip_card == {
        "feature_id": ids["active"],
        "kind": "place",
        "name": "서비스장소 active",
        "category": "06020000",
        "lon": 126.978,
        "lat": 37.5665,
        "address": {},
        "marker_icon": None,
        "marker_color": None,
    }
    assert batch[0].row_revision is not None
    assert batch[1].row_revision is not None
    assert batch[2].row_revision is not None
    assert batch[3].row_revision is not None
    assert batch[4].row_revision is not None
    assert batch[5].row_revision is not None
    assert batch[6].row_revision is None
    assert batch[7].row_revision == unchanged_row["row_revision"]
    assert all(item.trip_card is None for item in batch[1:])


async def test_nearby_by_target_uses_projection(migrated_session: AsyncSession) -> None:
    ids = await _seed_matrix(migrated_session, "pfv:target", name_token="타깃장소")
    target = await upsert_poi_cache_target(
        migrated_session,
        external_system="external-app",
        target_key="public-view-matrix",
        lon=126.978,
        lat=37.5665,
        radius_km=1.0,
    )
    page = await feature_repo.features_nearby_poi_cache_target(
        migrated_session, target_id=target.target_id, limit=50
    )
    assert {item.feature_id for item in page.items} == _expected_public(ids)


async def test_contained_in_area_uses_projection(migrated_session: AsyncSession) -> None:
    ids = await _seed_matrix(migrated_session, "pfv:area", name_token="구역내장소")
    polygon = "POLYGON((126.9 37.5, 127.1 37.5, 127.1 37.7, 126.9 37.7, 126.9 37.5))"
    zone_id = _fixture_feature_uuid("pfv:area:zone")
    zone_off_id = _fixture_feature_uuid("pfv:area:zone-off")
    for area_id, lifecycle_state, publication_state in (
        (zone_id, "active", "published"),
        (zone_off_id, "retired", "suppressed"),
    ):
        # T-VN-35(ADR-086): geometry 정본은 ``feature_areas``다(core에 geom 없음).
        await migrated_session.execute(
            text(
                """
                INSERT INTO feature.features (
                    feature_id, kind, name, category,
                    lifecycle_state, publication_state, quality_state, updated_at
                )
                VALUES (
                    CAST(:fid AS uuid), 'area', '검증 구역', '03000000',
                    :lifecycle_state, :publication_state, 'valid', :ts
                )
                """
            ),
            {
                "fid": area_id,
                "lifecycle_state": lifecycle_state,
                "publication_state": publication_state,
                "ts": _NOW,
            },
        )
        await seed_feature_subtype(
            migrated_session,
            feature_id=area_id,
            kind="area",
            detail={"area_kind": "area"},
            geom_wkt=polygon,
        )
    await migrated_session.flush()

    rows = await feature_repo.features_contained_in_area(
        migrated_session, feature_id=zone_id, kinds=["place"]
    )
    # ``features_contained_in_area``는 raw row를 그대로 돌려주므로 ``feature_id``는
    # 재키 뒤 uuid 값이다(경계 text 표기는 ``feature_uuid`` 슬롯이 진다).
    assert {str(r["feature_id"]) for r in rows} == _expected_public(ids)

    # 비공개 area 자체는 공개 in-area 조회의 기준이 될 수 없다.
    off_rows = await feature_repo.features_contained_in_area(
        migrated_session, feature_id=zone_off_id, kinds=["place"]
    )
    assert off_rows == []


async def test_notice_public_ids_use_projection(migrated_session: AsyncSession) -> None:
    ids = await _seed_matrix(migrated_session, "pfv:notice", name_token="공지", kind="notice")
    visible = set(
        await feature_repo.public_active_notice_feature_identities(
            migrated_session, [ids[suffix] for suffix, *_ in _STATE_MATRIX]
        )
    )
    assert visible == _expected_public(ids)


async def _link_mof_beach_source(session: AsyncSession, feature_id: str, label: str) -> None:
    """해양수산부 해수욕장 원천(``khoa_beaches``)을 primary로 붙인다 — 공개 해수욕장 목록 소속
    (T-BEACH-MERGE-OWNERSHIP 소유자 결정 2026-12-04: 소속 = 해양수산부 원천 연결)."""
    from kortravelmap.core.ids import make_payload_hash, make_source_record_key

    dataset_id = await session.scalar(
        text(
            "SELECT provider_dataset_id FROM provider_sync.provider_datasets "
            "WHERE dataset_key = 'khoa_beaches'"
        )
    )
    keys = {
        "provider": "python-khoa-api",
        "dataset_key": "khoa_beaches",
        "source_entity_type": "beach",
        "source_entity_id": f"pfv-{label}",
    }
    payload_hash = make_payload_hash({"fixture": label})
    entity = feature_repo._make_source_entity_key(**keys)
    record = make_source_record_key(**keys, raw_payload_hash=payload_hash)
    await session.execute(
        text(
            "INSERT INTO provider_sync.source_entities (source_entity_key, provider_dataset_id, "
            "source_entity_type, source_entity_id, first_seen_at, last_seen_at) "
            "VALUES (:entity, :dataset, 'beach', :sid, now(), now())"
        ),
        {"entity": entity, "dataset": dataset_id, "sid": keys["source_entity_id"]},
    )
    await session.execute(
        text(
            "INSERT INTO provider_sync.source_records (source_record_key, source_entity_key, "
            "raw_data, raw_payload_hash, fetched_at) "
            "VALUES (:record, :entity, CAST(:raw AS jsonb), :hash, now())"
        ),
        {
            "record": record,
            "entity": entity,
            "raw": json.dumps({"fixture": label}),
            "hash": payload_hash,
        },
    )
    await session.execute(
        text(
            "INSERT INTO provider_sync.source_entity_heads (source_entity_key, "
            "current_source_record_key, observed_at) VALUES (:entity, :record, now())"
        ),
        {"entity": entity, "record": record},
    )
    await session.execute(
        text(
            "INSERT INTO provider_sync.source_links (feature_id, source_entity_key, source_role, "
            "match_method, confidence) "
            "VALUES (CAST(:fid AS uuid), :entity, 'primary', 'fixture', 100)"
        ),
        {"fid": feature_id, "entity": entity},
    )


async def test_public_beach_views_use_projection(migrated_session: AsyncSession) -> None:
    ids = await _seed_matrix(
        migrated_session,
        "pfv:beach",
        name_token="해수욕장",
        category="01050100",
        detail='{"place_kind": "beach"}',
    )
    for suffix, feature_id in ids.items():
        await _link_mof_beach_source(migrated_session, feature_id, f"beach-{suffix}")
    # 해양수산부 원천이 없는 해수욕장 모양 행(TourAPI 등)은 목록에 들지 않는다.
    tour_only = await _seed_matrix(
        migrated_session,
        "pfv:beach-tour-only",
        name_token="해변",
        category="01050100",
        detail='{"place_kind": "beach"}',
    )
    # 재키 전에는 "이 테스트가 심은 행"을 feature_id 접두사로 걸러냈다. 정본 키가
    # uuid가 된 뒤 그 축은 없으므로 심은 키 집합 자체로 거른다 — 걸러내는 목적
    # (같은 DB에 있는 다른 해수욕장 행과 섞이지 않게)은 그대로다.
    seeded = set(ids.values()) | set(tour_only.values())
    page = await public_views_repo.list_public_beaches(migrated_session)
    listed = {row.feature_id for row in page.items if row.feature_id in seeded}
    assert listed == _expected_public(ids)

    markers = await public_views_repo.list_public_beach_markers(migrated_session)
    marker_ids = {m.feature_id for m in markers if m.feature_id in seeded}
    assert marker_ids == _expected_public(ids)

    for suffix, _lifecycle, _publication, _quality, public in _STATE_MATRIX:
        row = await public_views_repo.get_public_beach(migrated_session, feature_id=ids[suffix])
        assert (row is not None) is public, f"beach detail mismatch for {suffix}"


async def test_public_bbox_geometry_arms_use_ready_partial_indexes(
    migrated_session: AsyncSession,
) -> None:
    """실제 공개 bbox SQL이 core·route·area partial GiST를 모두 사용한다."""

    await _ins_feature(
        migrated_session,
        feature_id=_fixture_feature_uuid("pfv:bbox:place"),
        name="bbox 장소",
        kind="place",
        category="06020000",
    )
    # The generated public reader must be measured at a selective cardinality.
    # A three-row relation makes PostgreSQL pick an arbitrary public partial
    # index once seq scans are disabled for the route/area eligibility proof;
    # it does not prove the 4326 bbox access path.  These core-only place rows
    # are valid detailed-view inputs and keep the one in-bounds point highly
    # selective without coupling this planner test to any subtype payload.
    #
    # T-VN-39: ``feature_id``는 uuid다. 연속열 seed를 종전처럼 문자열로 이어 붙이면
    # PostgreSQL이 대입 문맥에서 text를 uuid로 **암묵 변환하지 않으므로** 문장이
    # 선다. 이 행들에 필요한 것은 카디널리티뿐이라 값에 뜻이 없고, 이 테스트 전용
    # 접두 니블로 다른 seed와 겹치지 않는 3,200개를 결정적으로 만든다.
    await migrated_session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category, coord,
                lifecycle_state, publication_state, quality_state
            )
            SELECT
                CAST(
                    'bb000000-0000-7000-8000-' || lpad(g::text, 12, '0') AS uuid
                ),
                'place', 'bbox planner noncandidate', '06020000',
                x_extension.st_setsrid(
                    x_extension.st_makepoint(128.0 + g * 0.00001, 35.0), 4326
                ),
                'active', 'published', 'valid'
            FROM generate_series(1, 3200) AS g
            """
        )
    )

    await _ins_feature(
        migrated_session,
        feature_id=_fixture_feature_uuid("pfv:bbox:route"),
        name="bbox 경로",
        kind="route",
        category="06070000",
        geom_wkt="MULTILINESTRING((126.96 37.55,126.99 37.58))",
    )
    await _ins_feature(
        migrated_session,
        feature_id=_fixture_feature_uuid("pfv:bbox:area"),
        name="bbox 구역",
        kind="area",
        category="06050000",
        geom_wkt=(
            "MULTIPOLYGON(((126.96 37.55,126.99 37.55,126.99 37.58,"
            "126.96 37.55)))"
        ),
    )
    await migrated_session.execute(text("ANALYZE feature.feature_routes"))
    await migrated_session.execute(text("ANALYZE feature.feature_areas"))
    await migrated_session.execute(text("ANALYZE feature.features"))
    await migrated_session.execute(text("ANALYZE feature.feature_cluster_points"))

    plan = await explain_plan(
        migrated_session,
        feature_repo._FEATURES_IN_BBOX_SQL,  # noqa: PLC2701 - generated public SQL gate
        {
            "min_lon": 126.95,
            "min_lat": 37.54,
            "max_lon": 127.00,
            "max_lat": 37.59,
            "kinds": ["route", "area"],
            "categories": None,
            "providers": None,
            "attributes": None,
            **feature_match_binds(),
            **bbox_arm_binds(["route", "area"]),
            "cursor_feature_id": None,
            "limit": 100,
            "price_stale_hide_days": 4,
        },
        planner_default=False,
    )
    assert {
        "idx_feature_route_geometries_geom_gist",
        "idx_feature_areas_geom_gist",
    } <= index_names(plan)

    # The route/area proof deliberately disables seq scans to verify partial
    # index eligibility.  Restore the production planner before asserting the
    # generated point reader's actual 4326 GiST choice.
    await migrated_session.execute(text("SET LOCAL enable_seqscan = on"))
    point_plan = await explain_plan(
        migrated_session,
        feature_repo._FEATURES_IN_BBOX_SQL,  # noqa: PLC2701 - generated public SQL gate
        {
            "min_lon": 126.95,
            "min_lat": 37.54,
            "max_lon": 127.00,
            "max_lat": 37.59,
            "kinds": ["place"],
            "categories": None,
            "providers": None,
            "attributes": None,
            **feature_match_binds(),
            **bbox_arm_binds(["place"]),
            "cursor_feature_id": None,
            "limit": 100,
            "price_stale_hide_days": 4,
        },
        planner_default=True,
    )
    assert "idx_feature_cluster_points_coord_gist" in index_names(point_plan), index_names(
        point_plan
    )


async def test_public_festival_views_use_projection(migrated_session: AsyncSession) -> None:
    """축제 목록·marker·상세도 같은 public view membership만 소비한다."""

    ids = await _seed_matrix(
        migrated_session,
        "pfv:festival",
        name_token="축제",
        kind="event",
        category="02010000",
        detail=(
            '{"event_kind": "festival", "starts_on": "2026-07-01", '
            '"ends_on": "2026-07-31"}'
        ),
    )
    page = await public_views_repo.list_public_festivals_monthly(
        migrated_session,
        month_start=date(2026, 7, 1),
        month_end=date(2026, 7, 31),
    )
    # 접두사 필터가 아니라 심은 키 집합으로 거른다 — 재키 뒤 feature_id는 uuid다.
    seeded = set(ids.values())
    listed = {row.feature_id for row in page.items if row.feature_id in seeded}
    assert listed == _expected_public(ids)

    markers = await public_views_repo.list_public_festival_markers(
        migrated_session,
        month_start=date(2026, 7, 1),
        month_end=date(2026, 7, 31),
    )
    marker_ids = {
        marker.feature_id for marker in markers if marker.feature_id in seeded
    }
    assert marker_ids == _expected_public(ids)

    for suffix, _lifecycle, _publication, _quality, public in _STATE_MATRIX:
        row = await public_views_repo.get_public_festival(
            migrated_session, feature_id=ids[suffix]
        )
        assert (row is not None) is public, f"festival detail mismatch for {suffix}"


async def _dataset_id(session: AsyncSession, provider: str, dataset_key: str) -> int:
    """fixture 전용 catalog 행을 만들고 canonical id를 돌려준다 (T-VN-33).

    provider/dataset_key 자연키 사본이 사라져 curated source·source entity는
    ``provider_dataset_id``만으로 dataset을 가리킨다.
    """

    return int(
        (
            await session.execute(
                text(
                    """
                    INSERT INTO provider_sync.provider_datasets (
                        provider, dataset_key, display_name, source_kind,
                        is_active, capabilities
                    )
                    SELECT :provider, :dataset_key, :provider, 'system', true,
                           jsonb_build_object('schema_version', 1,
                                              'produces', '[]'::jsonb,
                                              'extensions', '{}'::jsonb)
                    ON CONFLICT (provider, dataset_key) DO UPDATE
                        SET display_name = EXCLUDED.display_name
                    RETURNING provider_dataset_id
                    """
                ),
                {"provider": provider, "dataset_key": dataset_key},
            )
        ).scalar_one()
    )


async def _seed_curation_foundation(session: AsyncSession) -> tuple[str, str]:
    theme_id = str(
        (
            await session.execute(
                text(
                    """
                    INSERT INTO feature.curated_themes (
                        theme_slug, theme_name, theme_description, theme_group,
                        default_curated, visibility, metadata
                    ) VALUES (
                        'pfv-matrix-theme', '공개 matrix 테마', '', 'official',
                        false, 'public', '{}'::jsonb
                    )
                    RETURNING theme_id::text
                    """
                )
            )
        ).scalar_one()
    )
    dataset_id = await _dataset_id(session, "python-mcst-api", "pfv-matrix-source")
    source_id = str(
        (
            await session.execute(
                text(
                    """
                    INSERT INTO feature.curated_sources (
                        provider_dataset_id, source_name, source_kind,
                        update_cycle, provider_status, metadata
                    ) VALUES (
                        :dataset_id, '테스트 출처',
                        'manual', 'unknown', 'manual_only', '{}'::jsonb
                    )
                    RETURNING source_id::text
                    """
                ),
                {"dataset_id": dataset_id},
            )
        ).scalar_one()
    )
    return theme_id, source_id


async def test_curation_group_reads_use_projection(migrated_session: AsyncSession) -> None:
    """공개 curation group read(collection 표면)가 비공개 feature를 숨긴다."""
    theme_id, source_id = await _seed_curation_foundation(migrated_session)
    collection = await curation_repo.create_curation_collection(
        migrated_session,
        collection_key="pfv-matrix:2026",
        theme_id=theme_id,
        source_id=source_id,
        title="공개 matrix 컬렉션",
        edition_key="2026",
        status="published",
        visibility="public",
    )
    # 연결 자체의 admin 검증과 별개로, active/published/valid 밖의 tuple은
    # public read에서 숨겨져야 한다.
    #
    # 아래 `test_curated_public_read_uses_projection_admin_unchanged`와 같은 이유로
    # 항목을 먼저 만들고 상태를 나중에 옮긴다. ``add_curation_item``의 가드는 legacy
    # ``deleted_at IS NULL AND status NOT IN ('deleted','hidden')``의 3축 등가물
    # (lifecycle='active' AND publication <> 'suppressed')이라 suppressed feature에
    # 새 항목을 다는 것 자체를 막는다. 이 테스트가 재는 것은 "이미 큐레이션된 feature가
    # 공개 밖으로 나갔을 때 공개 read에서 사라지는가"이므로, 공개 상태에서 연결한 뒤
    # feature만 목표 축으로 옮겨야 의도한 최종 상태가 된다(draft는 가드가 허용하므로
    # 두 단계 어느 쪽이든 같지만, 세 경우를 한 경로로 둔다).
    curated = {
        suffix: _fixture_feature_uuid(f"pfv:cur:{suffix}")
        for suffix in ("active", "suppressed", "draft")
    }
    for suffix, publication_state in (
        ("active", "published"),
        ("suppressed", "suppressed"),
        ("draft", "draft"),
    ):
        await _ins_feature(
            migrated_session,
            feature_id=curated[suffix],
            name=f"큐레이션 {suffix}",
        )
        await curation_repo.add_curation_item(
            migrated_session,
            collection_id=collection.collection_id,
            feature_id=curated[suffix],
            external_item_id=f"pfv-{suffix}",
            status="included",
            sort_order=1,
        )
        if publication_state != "published":
            await migrated_session.execute(
                text(
                    "UPDATE feature.features SET publication_state = :publication_state "
                    "WHERE feature_id = CAST(:feature_id AS uuid)"
                ),
                {
                    "publication_state": publication_state,
                    "feature_id": curated[suffix],
                },
            )
            await migrated_session.flush()

    groups, _cursor = await curation_repo.list_feature_curation_groups(
        migrated_session, public_only=True, theme_slug="pfv-matrix-theme"
    )
    assert {g.feature_id for g in groups} == {curated["active"]}

    active_group = await curation_repo.get_feature_curation_group(
        migrated_session, feature_id=curated["active"], public_only=True
    )
    assert active_group is not None
    for hidden in (curated["suppressed"], curated["draft"]):
        group = await curation_repo.get_feature_curation_group(
            migrated_session, feature_id=hidden, public_only=True
        )
        assert group is None, f"non-public feature exposed via curation group: {hidden}"




async def test_ended_notice_is_hidden_from_curation_and_curated_surfaces(
    migrated_session: AsyncSession,
) -> None:
    """종료 notice가 feature detail 밖 큐레이션 표면에서 재노출되지 않는다 (S2)."""
    theme_id, source_id = await _seed_curation_foundation(migrated_session)
    feature_id = _fixture_feature_uuid("pfv:notice:ended")
    await _ins_feature(
        migrated_session,
        feature_id=feature_id,
        name="종료된 공개 특보",
        kind="notice",
        detail=json.dumps({"valid_end_time": "2000-01-01T00:00:00+00:00"}),
    )
    collection = await curation_repo.create_curation_collection(
        migrated_session,
        collection_key="pfv-ended-notice:2026",
        theme_id=theme_id,
        source_id=source_id,
        title="종료 notice 컬렉션",
        edition_key="2026",
        status="published",
        visibility="public",
    )
    await curation_repo.add_curation_item(
        migrated_session,
        collection_id=collection.collection_id,
        feature_id=feature_id,
        external_item_id="pfv-ended-notice",
        status="included",
    )

    # T-VN-40C — legacy overlay read 축은 물리 삭제됐다. canonical curation 표면만 본다.
    assert (
        await curation_repo.get_feature_curation_group(
            migrated_session, feature_id=feature_id, public_only=True
        )
        is None
    )
    collection_result = await curation_repo.get_curation_collection(
        migrated_session, collection_id=collection.collection_id, public_only=True
    )
    assert collection_result is not None
    public_collection, items = collection_result
    assert items == ()
    assert public_collection.item_count == public_collection.public_item_count == 0


async def test_category_counts_use_projection(migrated_session: AsyncSession) -> None:
    ids = await _seed_matrix(
        migrated_session, "pfv:count", name_token="집계장소", category="09990001"
    )
    counts = await feature_repo.category_feature_counts(migrated_session)
    assert counts.get("09990001", 0) == len(_expected_public(ids))


async def test_collection_items_redact_non_public_linked_features(
    migrated_session: AsyncSession,
) -> None:
    """공개 collection은 신뢰된 공개 Feature 연결 item만 SQL에서 반환한다 (리뷰 S2).

    feature 이름을 ``place_name``으로 자동 복제하고 CSV가 ``address_hint``와
    metadata를 저장하므로 Python에서 feature 필드 일부만 NULL 처리해서는 비공개
    전환 뒤에도 장소 정보를 숨길 수 없다. 공개 SQL은 연결 feature가 최종 공개
    집합에 없거나 Feature에 연결되지 않은 item은 모두 반환하지 않는다. admin read는
    미연결 item을 그대로 보존해 관리자가 원인을 확인할 수 있어야 한다.
    """
    theme_id, source_id = await _seed_curation_foundation(migrated_session)
    collection = await curation_repo.create_curation_collection(
        migrated_session,
        collection_key="pfv-items:2026",
        theme_id=theme_id,
        source_id=source_id,
        title="공개 item matrix 컬렉션",
        edition_key="2026",
        status="published",
        visibility="public",
    )
    # 먼저 모두 public tuple로 연결한 뒤, 연결 후 3축 상태가 바뀌어도 public read가
    # 비공개 feature 자체를 redaction하는지 검증한다.
    item_ids = {
        suffix: _fixture_feature_uuid(f"pfv:item:{suffix}")
        for suffix, *_rest in _STATE_MATRIX
    }
    for i, (suffix, *_rest) in enumerate(_STATE_MATRIX):
        await _ins_feature(
            migrated_session,
            feature_id=item_ids[suffix],
            name=f"아이템장소 {suffix}",
            lon=126.978 + i * 0.0001,
            lat=37.5665 + i * 0.0001,
        )
        await curation_repo.add_curation_item(
            migrated_session,
            collection_id=collection.collection_id,
            feature_id=item_ids[suffix],
            external_item_id=f"pfv-item-{suffix}",
            place_name=f"복제 장소명 {suffix}",
            address_hint=f"복제 주소 {suffix}",
            status="included",
            sort_order=i,
            metadata={"copied_name": f"아이템장소 {suffix}"},
        )
    await curation_repo.add_curation_item(
        migrated_session,
        collection_id=collection.collection_id,
        feature_id=None,
        external_item_id="pfv-item-unlinked",
        place_name="공식 미연결 장소",
        address_hint="공식 주소",
        status="included",
        sort_order=len(_STATE_MATRIX),
        metadata={"official": True},
    )
    for suffix, lifecycle_state, publication_state, quality_state, _public in _STATE_MATRIX:
        await migrated_session.execute(
            text(
                """
                UPDATE feature.features
                SET lifecycle_state = :lifecycle_state,
                    publication_state = :publication_state,
                    quality_state = :quality_state
                WHERE feature_id = CAST(:fid AS uuid)
                """
            ),
            {
                "lifecycle_state": lifecycle_state,
                "publication_state": publication_state,
                "quality_state": quality_state,
                "fid": item_ids[suffix],
            },
        )
    await migrated_session.flush()

    result = await curation_repo.get_curation_collection(
        migrated_session, collection_id=collection.collection_id, public_only=True
    )
    assert result is not None
    row, items = result
    by_external = {item.external_item_id: item for item in items}
    assert set(by_external) == {"pfv-item-active"}
    active = by_external["pfv-item-active"]
    assert active.feature_id == item_ids["active"]
    assert active.feature_name == "아이템장소 active"
    assert active.lon is not None
    assert active.lat is not None
    assert row.item_count == row.public_item_count == 1

    admin_result = await curation_repo.get_curation_collection(
        migrated_session, collection_id=collection.collection_id
    )
    assert admin_result is not None
    _admin_row, admin_items = admin_result
    assert len(admin_items) == len(_STATE_MATRIX) + 1
    unlinked = next(
        item for item in admin_items if item.external_item_id == "pfv-item-unlinked"
    )
    assert unlinked.feature_id is None
    suppressed = next(
        item for item in admin_items if item.external_item_id == "pfv-item-suppressed"
    )
    assert suppressed.place_name == "복제 장소명 suppressed"
    assert suppressed.address_hint == "복제 주소 suppressed"
    assert suppressed.metadata == {"copied_name": "아이템장소 suppressed"}


async def test_pinvi_publication_and_withdrawal(migrated_session: AsyncSession) -> None:
    """공개 장소만 받아 목록·검색·상세에 반영하고, 원천과 최종 수신 판은 보존한다."""
    from kortravelmap.infra import admin_feature_repo, pinvi_enrichment_repo
    from tests.integration.conftest import as_api_runtime

    db = migrated_session
    ids = await _seed_matrix(db, "pfv:pinvi", name_token="보강시험장소")
    key = ids["active"]
    fid = UUID(key)
    put = pinvi_enrichment_repo.put
    data = {"visit": {"parking": "무료"}}
    for other in set(ids.values()) - {key}:
        assert await put(db, UUID(other), 1, None, data) is None
        assert await put(db, UUID(other), 1, None, None) is None
    before = await feature_repo.get_public_feature_row(db, key)
    assert before is not None
    async with as_api_runtime(db):
        assert await put(db, fid, 2, "01040103", data) == 2
        assert await put(db, fid, 2, None, None) == 2
        assert await put(db, fid, 1, None, None) == 2
    public = await feature_repo.get_public_feature_row(db, key)
    assert public is not None
    assert public["category"] == "01040103"
    assert public["detail"]["pinvi_enrichment"] == data
    assert public["detail"]["source_category_code"] == before["category"]
    assert public["row_revision"] > before["row_revision"]
    service = await admin_feature_repo.get_admin_feature_detail(db, key, service=True)
    assert service
    assert service.feature.category == "01040103"
    assert service.feature.detail["pinvi_enrichment"] == data
    assert service.feature.detail["source_category_code"] == before["category"]
    raw = await admin_feature_repo.get_admin_feature_detail(db, key)
    assert raw
    assert raw.feature.category == before["category"]
    assert "pinvi_enrichment" not in raw.feature.detail
    for category, expected in [("01040103", 1), (before["category"], 0)]:
        rows = await feature_repo.features_in_bbox(db, **_BBOX, categories=[category])
        assert len(rows) == expected
        found = await feature_repo.search_features(
            db, q="보강시험장소", categories=[category], cursor_signing_key=_SEARCH_CURSOR_KEY
        )
        assert len(found.items) == expected
    # 관리자가 기존 분류를 고정하면 Pinvi 분류만 가려진다.
    await db.execute(
        text("""INSERT INTO ops.feature_overrides
            (feature_id,field_path,override_value,status,reason,created_by)
            VALUES (:fid,'core.category',to_jsonb(CAST(:category AS text)),'active',
                    '분류 고정','admin:test')"""),
        {"fid": fid, "category": before["category"]},
    )
    manual = await feature_repo.get_public_feature_row(db, key)
    assert manual is not None
    assert manual["category"] == before["category"]
    assert manual["detail"]["pinvi_enrichment"] == data
    await db.execute(
        text("UPDATE ops.feature_overrides SET status='inactive' WHERE feature_id=:fid"),
        {"fid": fid},
    )
    assert await put(db, fid, 3, None, data) == 3
    restored = await feature_repo.get_public_feature_row(db, key)
    assert restored
    assert restored["category"] == before["category"]
    assert restored["detail"]["pinvi_enrichment"] == data
    assert await put(db, fid, 4, None, None) == 4
    assert await put(db, fid, 3, "01040103", data) == 4
    hidden = await feature_repo.get_public_feature_row(db, key)
    assert hidden is not None
    assert hidden["detail"] == before["detail"]
    assert await put(db, fid, 5, "01040103", {}) == 5
    assert await put(db, fid, 6, None, {"sources": []}) == 6
    replaced = await feature_repo.get_public_feature_row(db, key)
    assert replaced is not None
    assert replaced["category"] == before["category"]
    assert replaced["detail"]["pinvi_enrichment"] == {"sources": []}

    # 수동 등록 기원이 확인된 장소에는 공개 여부와 관계없이 쓰지 않는다.
    manual_id = _fixture_feature_uuid("pinvi:manual")
    await _ins_feature(db, feature_id=manual_id, name="직접 등록")
    command = await db.scalar(
        text("""INSERT INTO ops.domain_commands
            (actor, operation, idempotency_key, request_fingerprint)
            VALUES ('admin:pinvi','admin.manual-feature.create.v1',
                    x_extension.gen_random_uuid(), repeat('d', 64))
            RETURNING command_id""")
    )
    args = {"fid": UUID(manual_id), "cmd": command}
    await db.execute(
        text("""INSERT INTO feature.manual_feature_identity_claims
            (feature_id, feature_kind, name_key, lon_e6, lat_e6,
             claimed_by_command_id, claim_basis, claimed_at)
            VALUES (:fid,'place','직접 등록',126978000,37566500,:cmd,'manual_create',now())"""),
        args,
    )
    await db.execute(
        text("""INSERT INTO feature.feature_creation_origins
            (feature_id,origin_kind,creation_command_id,creator_principal_id,created_by_actor,
             created_at,invoker_role,procedure_definer)
            VALUES (:fid,'manual_admin',:cmd,'admin-ui-bff.manual-feature-create.v1',
                    'admin:pinvi',now(),'ktm_feature_service','ktm_manual_feature_procedure_owner')
        """),
        args,
    )
    assert await put(db, UUID(manual_id), 1, None, data) is None


async def test_pinvi_withdraw_while_suppressed(migrated_session: AsyncSession) -> None:
    """기존 비공개 장소에서는 철회만 받아 재공개 뒤에도 지운 판을 유지한다."""
    from kortravelmap.infra.pinvi_enrichment_repo import put
    from tests.integration.conftest import as_api_runtime

    db = migrated_session
    key = _fixture_feature_uuid("pinvi:withdraw")
    fid = UUID(key)
    await _ins_feature(db, feature_id=key, name="재공개 시험")
    before = await feature_repo.get_public_feature_row(db, key)
    assert before is not None
    change = text("UPDATE feature.features SET publication_state=:state WHERE feature_id=:fid")
    assert await put(db, fid, 5, "01040103", {}) == 5
    await db.execute(change, {"state": "suppressed", "fid": fid})
    async with as_api_runtime(db):
        assert await put(db, fid, 6, None, {}) is None
        assert await put(db, fid, 4, None, None) == 5
        assert await put(db, fid, 7, None, None) == 7
        assert await put(db, fid, 7, None, None) == 7
        assert await put(db, fid, 8, "01040103", {}) is None
    await db.execute(change, {"state": "published", "fid": fid})
    assert await put(db, fid, 6, "01040103", {}) == 7
    restored = await feature_repo.get_public_feature_row(db, key)
    assert restored is not None
    assert restored["category"] == before["category"]
    assert restored["detail"] == before["detail"]
