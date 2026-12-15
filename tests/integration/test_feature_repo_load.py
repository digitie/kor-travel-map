"""``test_feature_repo_load`` — ``infra/feature_repo`` 적재 경로 (testcontainers).

``FeatureBundle`` → ``feature_repo.load_bundles`` → PostGIS 적재 → 재조회 검증.
첫 실 DB write 경로(ADR-004 raw SQL upsert)를 testcontainer에서 끝까지 검증한다.

검증: ① upsert 카운트(신규/갱신) ② idempotent 재적재(ON CONFLICT, §4.4)
③ coord_5179 STORED generated(ADR-012) ④ source_link FK ⑤ source_record 이력
보존(DO NOTHING) ⑥ get_feature_row round-trip.

T-VN-39 재키(alembic 309) 뒤 ``feature.features.feature_id``는 uuid이고, provider
경로가 발급하는 그 값은 **서버가 정한다**(ADR-098). ``FeatureBundle``이 들고 오는
``f_*``는 legacy alias일 뿐 정본 키가 아니므로, 이 파일의 DB 조회 키는 전부
:func:`_canonical_id`가 alias로 되찾은 uuid다. raw SQL로 직접 심는 seed는 고정
UUIDv7 상수를 쓴다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import event, text

from kortravelmap.core.ids import make_payload_hash, make_source_record_key
from kortravelmap.dto import (
    Address,
    Feature,
    FeatureBundle,
    FeatureKind,
    NoticeDetail,
    SourceLink,
    SourceRecord,
    SourceRole,
)
from kortravelmap.infra import admin_feature_repo, feature_identity, feature_repo
from kortravelmap.providers.kor_travel_concierge import (
    DATASET_KEY_YOUTUBE_PLACE_CANDIDATES,
    KOR_TRAVEL_CONCIERGE_PROVIDER_NAME,
    KOR_TRAVEL_CONCIERGE_SOURCE_ENTITY_TYPE,
    kor_travel_concierge_inactive_entity_ids,
    kor_travel_concierge_items_to_bundles,
)
from tests.integration._subtype_seed import seed_feature_subtype
from tests.integration._tourapi_festival import festival_bundles, festival_item

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))
_FETCHED = datetime(2026, 5, 29, 12, 0, tzinfo=_KST)
_SEARCH_CURSOR_KEY = b"integration-feature-search-cursor-signing-key-0001"

#: 어떤 Feature도 갖지 않는 canonical uuid. 재키 뒤 read 표면의 조회 키는 uuid /
#: uuid[]로 캐스팅되므로 "없는 참조" probe도 문자열이 아니라 uuid여야 한다 —
#: 문자열을 넣으면 miss 관측이 아니라 22P02가 된다.
_ABSENT_UUID = "00000000-0000-7000-8000-00000000dead"

#: raw SQL로 직접 심는 seed의 정본 키. provider 경로를 타지 않으므로 alias도 없고,
#: 값이 무엇을 가리키는지는 상수 이름이 진다.
_NOTICE_OLD_REVISION = "00000000-0000-7000-8000-0000000a0001"
_NOTICE_NEW_REVISION = "00000000-0000-7000-8000-0000000a0002"
_ROUTE_BBOX_GEOMETRY = "00000000-0000-7000-8000-0000000a0011"
_AREA_BBOX_GEOMETRY = "00000000-0000-7000-8000-0000000a0012"
_AREA_CONTAINS_QUERY = "00000000-0000-7000-8000-0000000a0021"
_AREA_INSIDE_POINT = "00000000-0000-7000-8000-0000000a0022"
_AREA_OUTSIDE_POINT = "00000000-0000-7000-8000-0000000a0023"
_ROUTE_GEOM_ONLY_NULL_COORD = "00000000-0000-7000-8000-0000000a0031"
_ROUTE_GEOM_ONLY_COORD_OUTSIDE = "00000000-0000-7000-8000-0000000a0032"


async def _canonical_id(session: AsyncSession, legacy_ref: str) -> str:
    """provider 경로가 발급한 정본 키(uuid)를 legacy alias로 되찾는다.

    ADR-098: ``Feature`` DTO의 ``feature_id``는 provider 라이브러리가 유도한
    ``f_*``이고 **정본 키가 아니다** — 정본 키는 서버가 claim
    ``(provider_dataset_id, feature_kind, natural_key)`` 안에서 발급하는 UUIDv7이다.
    바깥에서 그 값을 되찾는 입구는 ``feature_aliases``를 보는
    :func:`~kortravelmap.infra.feature_identity.resolve_feature_identity` 하나뿐이고
    (ADR-068 결정 3), 이 파일의 DB 조회 키는 전부 그 해석 결과다.
    """
    identity = await feature_identity.resolve_feature_identity(session, legacy_ref)
    assert identity is not None, (
        f"legacy alias {legacy_ref!r}가 정본 키로 해석되지 않았다 — "
        "provider 경로가 alias를 남기지 않았거나 Feature가 적재되지 않았다."
    )
    return identity.feature_id


async def _bundle(seed: str = "FEST-REPO-001") -> FeatureBundle:
    # 자연키는 TourAPI contentid — 이름은 동일하게 두고(검색 테스트 전제)
    # contentid에 seed를 넣어 feature를 구분한다.
    item = festival_item(
        seed,
        "서울 봄꽃 축제",
        ends_on=datetime.now(_KST).date() + timedelta(days=1),
        overview="봄꽃 축제 상세.",
    )
    return (await festival_bundles([item], fetched_at=_FETCHED))[0]


def _first_probe_notice_bundle(
    *,
    message: str,
    fetched_at: datetime,
) -> FeatureBundle:
    raw_data = {
        "natural_key": "2026.06.01::0010::서울방향::천안분기점::3",
        "message": message,
    }
    raw_payload_hash = make_payload_hash(raw_data)
    source_record_key = make_source_record_key(
        provider="kor-travel-transport",
        dataset_key="transport_highway_incidents",
        source_entity_type="traffic_notice",
        source_entity_id=raw_data["natural_key"],
        raw_payload_hash=raw_payload_hash,
    )
    # legacy alias의 형태 CHECK(309)는 마지막 마디를 `make_feature_id`의 산출물
    # — 16자 hex — 로 고정한다. 읽기 좋은 이름을 그 자리에 넣으면 23514다.
    feature_id = "f_global_n_f125700be0000001"
    feature = Feature(
        feature_id=feature_id,
        # ADR-098 identity claim 축의 세 번째 성분. 이 값이 없으면 writer가
        # ``FeatureIdentityAnchorError``로 선다 — 재키 뒤 provider seed는 반드시
        # 자연키를 실어야 한다(정본 키는 서버가 이 claim 안에서 발급한다).
        provider_natural_key=raw_data["natural_key"],
        kind=FeatureKind.NOTICE,
        name="[경부고속도로] 공사",
        address=Address(),
        category="99000000",
        marker_icon="roadblock",
        marker_color="P-13",
        detail=NoticeDetail(
            feature_id=feature_id,
            notice_type="roadwork",
            valid_start_time=fetched_at,
            source_agency="한국도로공사",
            payload={
                "domain": "highway",
                "description": message,
                "valid_start_origin": "first_probe",
            },
        ),
        created_at=fetched_at,
        updated_at=fetched_at,
    )
    source_record = SourceRecord(
        provider="kor-travel-transport",
        dataset_key="transport_highway_incidents",
        source_entity_type="traffic_notice",
        source_entity_id=raw_data["natural_key"],
        raw_payload_hash=raw_payload_hash,
        raw_data=raw_data,
        fetched_at=fetched_at,
        imported_at=fetched_at,
        source_record_key=source_record_key,
    )
    source_link = SourceLink(
        feature_id=feature_id,
        source_record_key=source_record_key,
        source_role=SourceRole.PRIMARY,
        match_method="natural_key",
        confidence=100,
        created_at=fetched_at,
    )
    return FeatureBundle(
        feature=feature,
        source_record=source_record,
        source_link=source_link,
    )


async def _insert_geometry_feature(
    session: AsyncSession,
    *,
    feature_id: str,
    kind: str,
    name: str,
    category: str,
    wkt: str,
    lon: float | None,
    lat: float | None,
) -> None:
    """route/area seed — T-VN-35(ADR-086) 이후 geometry 정본은 subtype이다.

    core에는 ``geom`` 컬럼이 없고 ``feature_routes``/``feature_areas``의
    ``geom``이 Multi* NOT NULL이다. 단일 LineString/Polygon WKT도 ``ST_Multi``로
    승격돼 저장되므로 GeoJSON ``type`` 단언은 Multi 변형을 함께 받는다.
    """
    await session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category,
                coord, coord_precision_digits,
                marker_icon, marker_color,
                lifecycle_state, publication_state, quality_state
            )
            VALUES (
                :feature_id, :kind, :name, :category,
                CASE WHEN CAST(:lon AS double precision) IS NULL THEN NULL
                     ELSE x_extension.ST_SetSRID(
                         x_extension.ST_MakePoint(
                             CAST(:lon AS double precision),
                             CAST(:lat AS double precision)
                         ), 4326) END,
                CASE WHEN CAST(:lon AS double precision) IS NULL THEN NULL ELSE 6 END,
                'park', 'P-06', 'active', 'published', 'valid'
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
        },
    )
    await seed_feature_subtype(
        session, feature_id=feature_id, kind=kind, geom_wkt=wkt
    )


async def test_load_bundle_inserts_and_roundtrips(
    migrated_session: AsyncSession,
) -> None:
    bundle = await _bundle()
    result = await feature_repo.load_bundle(migrated_session, bundle)
    await migrated_session.flush()

    assert result.bundles_total == 1
    assert result.features_inserted == 1
    assert result.features_updated == 0
    assert result.source_records_inserted == 1
    assert result.source_links_inserted == 1

    # get_feature_row round-trip — 조회 키는 서버가 발급한 정본 uuid다.
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)
    row = await feature_repo.get_feature_row(migrated_session, feature_uuid)
    assert row is not None
    assert row["kind"] == "event"
    assert row["name"] == bundle.feature.name
    assert isinstance(row["detail"], dict)
    assert row["detail"]  # detail JSONB 비어있지 않음

    # coord_5179 STORED generated (ADR-012) — 좌표 4326 일치
    assert row["coord_5179_srid"] == 5179
    assert row["coord_precision_digits"] == bundle.feature.coord_precision_digits == 6
    assert abs(float(row["lon"]) - float(bundle.feature.coord.lon)) < 1e-6
    assert abs(float(row["lat"]) - float(bundle.feature.coord.lat)) < 1e-6

    # source_link FK와 별도 entity head 정합
    link = (
        await migrated_session.execute(
            text(
                "SELECT head.current_source_record_key AS source_record_key, "
                "sl.source_role "
                "FROM provider_sync.source_links AS sl "
                "JOIN provider_sync.source_entities AS se "
                "ON se.source_entity_key = sl.source_entity_key "
                "JOIN provider_sync.source_entity_heads AS head "
                "ON head.source_entity_key = se.source_entity_key "
                "WHERE sl.feature_id = :fid"
            ),
            {"fid": feature_uuid},
        )
    ).one()
    assert link.source_record_key == bundle.source_record.source_record_key
    assert link.source_role == SourceRole.PRIMARY.value


async def test_load_bundle_is_idempotent(migrated_session: AsyncSession) -> None:
    bundle = await _bundle("FEST-REPO-IDEM")

    first = await feature_repo.load_bundle(migrated_session, bundle)
    await migrated_session.flush()
    assert first.features_inserted == 1
    assert first.source_records_inserted == 1

    before = (
        await migrated_session.execute(
            text(
                "SELECT head.observed_at "
                "FROM provider_sync.source_entity_heads AS head "
                "JOIN provider_sync.source_records AS sr "
                "ON sr.source_entity_key = head.source_entity_key "
                "WHERE sr.source_record_key = :k"
            ),
            {"k": bundle.source_record.source_record_key},
        )
    ).scalar_one()

    mutated = bundle.model_copy(
        update={
            "feature": bundle.feature.model_copy(
                update={"name": "중복 재수집에서 바뀌면 안 되는 이름"}
            )
        }
    )

    # 동일 source_record_key 재적재 — immutable raw record와 entity head는 바뀌지 않는다.
    second = await feature_repo.load_bundle(migrated_session, mutated)
    await migrated_session.flush()
    assert second.features_inserted == 0
    assert second.features_updated == 0
    assert second.source_records_inserted == 0
    assert second.source_links_updated == 1

    # 각 테이블 1행씩만 존재
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)
    fcount = (
        await migrated_session.execute(
            text("SELECT count(*) FROM feature.features WHERE feature_id = :fid"),
            {"fid": feature_uuid},
        )
    ).scalar_one()
    assert fcount == 1
    feature_name = (
        await migrated_session.execute(
            text("SELECT name FROM feature.features WHERE feature_id = :fid"),
            {"fid": feature_uuid},
        )
    ).scalar_one()
    assert feature_name == bundle.feature.name
    source_row = (
        await migrated_session.execute(
            text(
                "SELECT count(*) AS count, max(head.observed_at) AS observed_at "
                "FROM provider_sync.source_records AS sr "
                "JOIN provider_sync.source_entity_heads AS head "
                "ON head.source_entity_key = sr.source_entity_key "
                "WHERE sr.source_record_key = :k"
            ),
            {"k": bundle.source_record.source_record_key},
        )
    ).mappings().one()
    assert source_row["count"] == 1
    assert source_row["observed_at"] == before


async def test_identical_provider_bundle_reactivates_retired_once(
    migrated_session: AsyncSession,
) -> None:
    """동일 payload 재등장도 provider retired 상태를 1회만 self-heal한다."""
    suffix = "RETIRED"
    bundle = await _bundle(f"FEST-REPO-REAPPEARED-{suffix}")
    await feature_repo.load_bundle(migrated_session, bundle)
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)
    await migrated_session.execute(
        text(
            "UPDATE feature.features"
            " SET lifecycle_state = 'retired', publication_state = 'suppressed', "
            "updated_at = now()"
            " WHERE feature_id = :feature_id"
        ),
        {
            "feature_id": feature_uuid,
        },
    )

    recovered = await feature_repo.load_bundle(migrated_session, bundle)
    assert recovered.features_inserted == 0
    assert recovered.features_updated == 1
    assert recovered.source_records_inserted == 0
    state = (
        await migrated_session.execute(
            text(
                "SELECT lifecycle_state, publication_state FROM feature.features"
                " WHERE feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).one()
    assert state.lifecycle_state == "active"
    assert state.publication_state == "suppressed"

    # 복구 뒤 같은 payload는 다시 feature upsert/version write를 일으키지 않는다.
    repeated = await feature_repo.load_bundle(migrated_session, bundle)
    assert repeated.features_updated == 0
    assert repeated.source_records_inserted == 0


async def test_identical_bundle_respects_prevent_reactivation_override(
    migrated_session: AsyncSession,
) -> None:
    bundle = await _bundle("FEST-REPO-OVERRIDE")
    await feature_repo.load_bundle(migrated_session, bundle)
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)
    await migrated_session.execute(
        text(
            "UPDATE feature.features"
            " SET lifecycle_state = 'retired', publication_state = 'suppressed', "
            "updated_at = now()"
            " WHERE feature_id = :feature_id"
        ),
        {"feature_id": feature_uuid},
    )
    await migrated_session.execute(
        text(
            """
            INSERT INTO ops.feature_overrides (
                feature_id, field_path, override_value,
                prevent_provider_reactivation, status
            ) VALUES (
                :feature_id, 'lifecycle_state', to_jsonb('retired'::text), true, 'active'
            )
            """
        ),
        {"feature_id": feature_uuid},
    )

    protected = await feature_repo.load_bundle(migrated_session, bundle)
    assert protected.features_updated == 0
    row = (
        await migrated_session.execute(
            text(
                "SELECT lifecycle_state, publication_state FROM feature.features"
                " WHERE feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).one()
    assert row.lifecycle_state == "retired"
    assert row.publication_state == "suppressed"


def _concierge_item(
    *, candidate_id: int = 9101, description: str = "성산 일출 명소"
) -> dict[str, Any]:
    """concierge feature export 현행 계약(2026-07-14, #202 이후) 미러 item."""
    return {
        "export_id": f"ytpc_{candidate_id}",
        "candidate_id": candidate_id,
        "operation": "upsert",
        "schema_version": 1,
        "place": {
            "name": "성산일출봉",
            "description": description,
            "gemini_enriched_description": None,
            "category_label": "관광지",
            "category_code_suggestion": "01010100",
            "longitude": 126.9410,
            "latitude": 33.4580,
            "address": {
                "official_address": "제주특별자치도 서귀포시 성산읍",
                "road_address": None,
                "legal_dong_code": None,
                "sido_code": None,
                "sigungu_code": None,
            },
        },
        "youtube": {
            "video_id": "video-revert-1",
            "video_url": "https://www.youtube.com/watch?v=video-revert-1",
            "video_title": "제주 동부 여행",
            "source_type": "keyword",
            "source_value": "제주 동부 여행",
            # keyword 수집의 source_title은 접두사 없는 검색어 원문(producer _source_title).
            "source_title": "제주 동부 여행 코스",
            "source_search_query": "제주 동부 여행 코스",
            "corrected_search_query": "제주 동부 여행 코스",
            "channel_id": "channel-revert-1",
            "channel_title": "여행 채널",
            "channel_summary": None,
            "playlist_id": None,
            "playlist_title": None,
            "video_summary": "성산 일출 명소 소개",
        },
        "evidence": {
            "timestamp_start": "00:01:00",
            "timestamp_end": "00:02:00",
            "transcript_excerpt": "성산일출봉에 도착했습니다.",
            "gemini_url_evidence": None,
            "confidence_score": 0.9,
            "providers": {"kakao": {}},
        },
        "source_record": {
            "provider": KOR_TRAVEL_CONCIERGE_PROVIDER_NAME,
            "dataset_key": DATASET_KEY_YOUTUBE_PLACE_CANDIDATES,
            "source_entity_type": KOR_TRAVEL_CONCIERGE_SOURCE_ENTITY_TYPE,
            "source_entity_id": str(candidate_id),
        },
        "updated_at": "2026-07-14T00:00:00Z",
    }


async def _retire_concierge_items(
    session: AsyncSession, items: list[dict[str, Any]]
) -> int:
    """Dagster asset과 동일 경로 — reject/tombstone item → Feature retired 전이."""
    return await feature_repo.retire_features_by_source_entity_ids(
        session,
        provider=KOR_TRAVEL_CONCIERGE_PROVIDER_NAME,
        dataset_key=DATASET_KEY_YOUTUBE_PLACE_CANDIDATES,
        source_entity_type=KOR_TRAVEL_CONCIERGE_SOURCE_ENTITY_TYPE,
        source_entity_ids=kor_travel_concierge_inactive_entity_ids(items),
    )


async def test_video_place_rollup_and_sources(migrated_session: AsyncSession) -> None:
    items = [_concierge_item(candidate_id=9400 + i) for i in range(5)]
    for item in items:
        item["place"]["address"]["sido_code"] = "50"
    items[1]["evidence"]["timestamp_start"] = "00:02:00"
    items[2]["youtube"]["video_id"] = "other-video"
    items[3]["place"]["longitude"] += 0.001
    items[4]["place"]["name"] = "성산일출봉 매표소"
    bundles = await kor_travel_concierge_items_to_bundles(items, fetched_at=_FETCHED)
    await feature_repo.load_bundles(migrated_session, bundles)
    box = dict(min_lon=126.9, max_lon=127.0, min_lat=33.3, max_lat=33.6)
    rows = await feature_repo.features_in_bbox(migrated_session, **box)
    assert len(rows) == 3
    ids = [await _canonical_id(migrated_session, b.feature.feature_id) for b in bundles]
    assert {str(row["feature_id"]) for row in rows} == {min(ids[:3]), *ids[3:]}
    videos = await feature_repo.public_place_videos(migrated_session, ids[0])
    assert len(videos) == 2
    assert sorted(len(v["starts"]) for v in videos) == [1, 2]
    clusters = await feature_repo.cluster_features_in_bbox(
        migrated_session, cluster_unit="sido", **box
    )
    assert sum(c["feature_count"] for c in clusters) == 3
    assert len(await feature_repo.get_public_feature_rows_by_ids(migrated_session, ids)) == 5

    # 최소 ID에 없는 속성·행정코드 때문에 나머지 적격 영상까지 누락되면 안 된다.
    from tests.integration.test_place_attribute_filter import _link, _map_dataset

    other = max(ids[:3])
    dataset = await _map_dataset(migrated_session, "video_test_barrier", "barrier_free")
    await _link(
        migrated_session, feature_id=other, dataset_id=dataset, entity_id="video-bf",
        role="enrichment",
    )
    matches = await feature_repo.features_in_bbox(
        migrated_session, attributes=["barrier_free"], **box
    )
    assert [str(row["feature_id"]) for row in matches] == [other]
    await migrated_session.execute(
        text("UPDATE feature.features SET sido_code = NULL WHERE feature_id = :id"),
        {"id": min(ids[:3])},
    )
    clusters = await feature_repo.cluster_features_in_bbox(
        migrated_session, cluster_unit="sido", **box
    )
    assert sum(c["feature_count"] for c in clusters) == 3


async def test_kor_travel_concierge_revert_reactivates_tombstoned_feature(
    migrated_session: AsyncSession,
) -> None:
    """concierge #202 되돌리기 — tombstone→retired 후 같은 payload 재-upsert가 복구한다.

    concierge 검수 UI의 제거 목록/soft-delete와 되돌리기(reopen) 자체는 tombstone을
    발행하고, 재검수 **재확정 시** 같은 후보의 upsert가 재발행된다(export ledger는
    후보당 1행 최신 operation). 소비 측은 tombstone에서 retired 전이, 재확정
    재-upsert에서 provider self-heal 복구가 성립해야 복원된 후보가 지도에 다시
    보인다(ADR-050 #4 확장).
    """
    item = _concierge_item(candidate_id=9101)
    [bundle] = await kor_travel_concierge_items_to_bundles([item], fetched_at=_FETCHED)
    loaded = await feature_repo.load_bundle(migrated_session, bundle)
    assert loaded.features_inserted == 1
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)

    assert await _retire_concierge_items(
        migrated_session, [{**item, "operation": "tombstone"}]
    ) == 1
    state = (
        await migrated_session.execute(
            text(
                "SELECT lifecycle_state, publication_state FROM feature.features"
                " WHERE feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).one()
    assert state.lifecycle_state == "retired"
    assert state.publication_state == "suppressed"

    # 되돌리기: 같은 payload의 재-upsert(동일 source_record_key) → fast-path 복구.
    recovered = await feature_repo.load_bundle(migrated_session, bundle)
    assert recovered.features_updated == 1
    recovered_state = (
        await migrated_session.execute(
            text(
                "SELECT lifecycle_state, publication_state FROM feature.features"
                " WHERE feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).one()
    assert recovered_state.lifecycle_state == "active"
    # provider retire가 부수적으로 내린 억제는 provider reingest가 되돌린다.
    # docstring이 주장하는 것은 "지도에 다시 보인다"이므로, 축 값이 아니라
    # **공개 표면에 실제로 있는지**를 단언한다 — 축만 보면 공개 술어가 바뀌었을 때
    # 통과하면서 지도에서는 사라진 상태를 놓친다.
    assert recovered_state.publication_state == "published"
    assert (
        await migrated_session.execute(
            text(
                "SELECT count(*) FROM feature.public_features WHERE feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).scalar_one() == 1


async def test_kor_travel_concierge_revert_with_changed_payload_reactivates(
    migrated_session: AsyncSession,
) -> None:
    """되돌리기 + 재검수 수정 — payload가 바뀐 재-upsert도 복구·갱신한다.

    변경 payload는 새 source_record_key(became_current) 경로로 upsert_feature를 타므로,
    동일 payload fast-path와는 다른 복구 분기를 별도로 고정한다. feature_id는 안정
    candidate.id에만 고정되어(ADR-057) 두 payload가 같은 feature로 수렴해야 한다.
    """
    item = _concierge_item(candidate_id=9102)
    [bundle] = await kor_travel_concierge_items_to_bundles([item], fetched_at=_FETCHED)
    await feature_repo.load_bundle(migrated_session, bundle)
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)

    assert await _retire_concierge_items(
        migrated_session, [{**item, "operation": "reject"}]
    ) == 1

    changed_item = _concierge_item(candidate_id=9102, description="재검수로 수정된 설명")
    [changed_bundle] = await kor_travel_concierge_items_to_bundles(
        [changed_item], fetched_at=_FETCHED + timedelta(hours=1)
    )
    assert changed_bundle.feature.feature_id == bundle.feature.feature_id
    assert (
        changed_bundle.source_record.raw_payload_hash
        != bundle.source_record.raw_payload_hash
    )

    recovered = await feature_repo.load_bundle(migrated_session, changed_bundle)
    assert recovered.features_updated == 1
    assert recovered.source_records_inserted == 1
    row = (
        await migrated_session.execute(
            text(
                "SELECT f.lifecycle_state, f.publication_state, "
                "p.facility_info ->> 'description' AS description "
                "FROM feature.features AS f "
                "LEFT JOIN feature.feature_places AS p ON p.feature_id = f.feature_id "
                "WHERE f.feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).one()
    assert row.lifecycle_state == "active"
    assert row.publication_state == "published"
    assert row.description == "재검수로 수정된 설명"
    assert (
        await migrated_session.execute(
            text(
                "SELECT count(*) FROM feature.public_features WHERE feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).scalar_one() == 1


async def test_kor_travel_concierge_revert_respects_admin_prevention(
    migrated_session: AsyncSession,
) -> None:
    """운영자가 prevent_provider_reactivation으로 잠근 feature는 되돌리기도 못 살린다."""
    item = _concierge_item(candidate_id=9103)
    [bundle] = await kor_travel_concierge_items_to_bundles([item], fetched_at=_FETCHED)
    await feature_repo.load_bundle(migrated_session, bundle)
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)

    revision = await admin_feature_repo.get_feature_row_revision(
        migrated_session, feature_uuid
    )
    assert revision is not None
    retired = await admin_feature_repo.transition_admin_feature_state(
        migrated_session,
        feature_uuid,
        expected_row_revision=revision,
        reason_code="operator_retire",
        operator="integration-test",
        action="retire",
    )
    assert retired.lifecycle_state == "retired"

    protected = await feature_repo.load_bundle(migrated_session, bundle)
    assert protected.features_updated == 0
    row = (
        await migrated_session.execute(
            text(
                "SELECT lifecycle_state, publication_state FROM feature.features "
                "WHERE feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).one()
    assert row.lifecycle_state == "retired"
    assert row.publication_state == "suppressed"


async def test_provider_reingest_restores_the_operator_publication_not_a_default(
    migrated_session: AsyncSession,
) -> None:
    """reingest 복구는 retire **직전** publication으로 돌아간다 — 기본값이 아니다.

    운영자가 draft로 내려둔 feature를 provider가 retire했다가 재적재하면,
    되돌아갈 자리는 `published`가 아니라 운영자가 정해둔 `draft`다. 복구를
    "호출자가 선언한 값으로 무조건 덮기"로 구현하면 이 테스트가 red가 된다 —
    공개 표면 소멸을 고치면서 반대로 운영자 의사를 덮어쓰는 실수를 막는다.

    `retired + draft`는 `ck_features_state_tuple`이 막으므로 운영자 의사는
    retire **이전**에만 표명될 수 있다. 그래서 이 순서가 유일하게 도달 가능한
    형태다.
    """
    item = _concierge_item(candidate_id=9104)
    [bundle] = await kor_travel_concierge_items_to_bundles([item], fetched_at=_FETCHED)
    await feature_repo.load_bundle(migrated_session, bundle)
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)

    revision = await admin_feature_repo.get_feature_row_revision(
        migrated_session, feature_uuid
    )
    assert revision is not None
    drafted = await admin_feature_repo.transition_admin_feature_state(
        migrated_session,
        feature_uuid,
        expected_row_revision=revision,
        reason_code="operator_hold",
        operator="integration-test",
        action="patch",
        publication_state="draft",
    )
    assert drafted.publication_state == "draft"

    assert await _retire_concierge_items(
        migrated_session, [{**item, "operation": "tombstone"}]
    ) == 1

    await feature_repo.load_bundle(migrated_session, bundle)
    row = (
        await migrated_session.execute(
            text(
                "SELECT lifecycle_state, publication_state FROM feature.features "
                "WHERE feature_id = :feature_id"
            ),
            {"feature_id": feature_uuid},
        )
    ).one()
    assert row.lifecycle_state == "active"
    assert row.publication_state == "draft"


async def test_notice_first_probe_start_time_is_preserved_on_payload_update(
    migrated_session: AsyncSession,
) -> None:
    first_seen = datetime(2026, 6, 1, 9, 0, tzinfo=_KST)
    second_seen = datetime(2026, 6, 1, 9, 5, tzinfo=_KST)
    first = _first_probe_notice_bundle(
        message="공사 시작",
        fetched_at=first_seen,
    )
    second = _first_probe_notice_bundle(
        message="공사 내용 수정",
        fetched_at=second_seen,
    )

    await feature_repo.load_bundle(migrated_session, first)
    await feature_repo.load_bundle(migrated_session, second)
    await migrated_session.flush()

    detail = (
        await migrated_session.execute(
            text(
                "SELECT jsonb_build_object("
                "'valid_start_time', to_jsonb(n.valid_start_time), "
                "'payload', n.payload"
                ") AS detail "
                "FROM feature.feature_notices AS n WHERE n.feature_id = :fid"
            ),
            {"fid": await _canonical_id(migrated_session, first.feature.feature_id)},
        )
    ).scalar_one()

    # T-VN-35(ADR-086 결정 4 "의도적 정규화 1건"): valid_start_time이 typed
    # timestamptz가 되면서 표기가 canonical UTC ISO로 통일된다(종전에는 writer마다
    # "+09:00"/"+00" 표기가 혼재). 같은 **순간**인지를 비교한다.
    assert datetime.fromisoformat(detail["valid_start_time"]) == first_seen
    assert detail["payload"]["description"] == "공사 내용 수정"
    assert detail["payload"]["valid_start_origin"] == "first_probe"


async def test_load_bundles_aggregates_counts(
    migrated_session: AsyncSession,
) -> None:
    bundles = [await _bundle("FEST-REPO-A"), await _bundle("FEST-REPO-B")]
    result = await feature_repo.load_bundles(migrated_session, bundles)
    await migrated_session.flush()

    assert result.bundles_total == 2
    assert result.features_inserted == 2
    assert result.source_records_inserted == 2
    assert result.source_links_inserted == 2


async def test_get_feature_row_missing_returns_none(
    migrated_session: AsyncSession,
) -> None:
    # 조회 키가 uuid이므로 "없는 참조" probe도 uuid여야 한다 — 문자열을 넣으면
    # miss 관측이 아니라 22P02가 된다.
    row = await feature_repo.get_feature_row(migrated_session, _ABSENT_UUID)
    assert row is None


async def test_features_in_bbox_finds_loaded_feature(
    migrated_session: AsyncSession,
) -> None:
    bundle = await _bundle("FEST-BBOX")
    await feature_repo.load_bundle(migrated_session, bundle)
    await migrated_session.flush()
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)

    lon = float(bundle.feature.coord.lon)
    lat = float(bundle.feature.coord.lat)

    # feature를 포함하는 bbox
    rows = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=lon - 0.1, min_lat=lat - 0.1,
        max_lon=lon + 0.1, max_lat=lat + 0.1,
    )
    # raw row repo는 uuid 컴럼을 드라이버 값(UUID 객체) 그대로 돌려준다 — 표기를 맞춰 비교한다.
    ids = {str(r["feature_id"]) for r in rows}
    assert feature_uuid in ids
    hit = next(r for r in rows if str(r["feature_id"]) == feature_uuid)
    assert abs(float(hit["lon"]) - lon) < 1e-6
    assert hit["kind"] == "event"

    # kind 필터 mismatch면 제외
    rows_place = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=lon - 0.1, min_lat=lat - 0.1,
        max_lon=lon + 0.1, max_lat=lat + 0.1,
        kinds=["place"],
    )
    assert feature_uuid not in {str(r["feature_id"]) for r in rows_place}

    # category 필터 mismatch면 제외
    rows_category = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=lon - 0.1, min_lat=lat - 0.1,
        max_lon=lon + 0.1, max_lat=lat + 0.1,
        categories=["does-not-match"],
    )
    assert feature_uuid not in {str(r["feature_id"]) for r in rows_category}

    # provider(소스) 필터: primary source provider와 일치하면 포함
    rows_provider = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=lon - 0.1, min_lat=lat - 0.1,
        max_lon=lon + 0.1, max_lat=lat + 0.1,
        providers=[bundle.source_record.provider],
    )
    assert feature_uuid in {str(r["feature_id"]) for r in rows_provider}

    # provider 필터 mismatch면 제외
    rows_provider_miss = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=lon - 0.1, min_lat=lat - 0.1,
        max_lon=lon + 0.1, max_lat=lat + 0.1,
        providers=["does-not-match-provider"],
    )
    assert feature_uuid not in {
        str(r["feature_id"]) for r in rows_provider_miss
    }

    # feature 밖 bbox면 빈 결과
    rows_far = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=lon + 1.0, min_lat=lat + 1.0,
        max_lon=lon + 1.1, max_lat=lat + 1.1,
    )
    assert feature_uuid not in {str(r["feature_id"]) for r in rows_far}


async def test_features_in_bbox_hides_stale_notice_revisions(
    migrated_session: AsyncSession,
) -> None:
    old_seen = datetime(2026, 6, 1, 9, 0, tzinfo=_KST)
    new_seen = datetime(2026, 6, 1, 9, 5, tzinfo=_KST)
    await migrated_session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category,
                coord, coord_precision_digits,
                marker_icon, marker_color,
                lifecycle_state, publication_state, quality_state
            )
            VALUES
            (
                :old_id, 'notice', '이전 교통 공지', '99000000',
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(127.5678, 36.1234), 4326),
                6, 'warning', 'P-05', 'active', 'published', 'valid'
            ),
            (
                :new_id, 'notice', '최신 교통 공지', '99000000',
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(127.5678, 36.1234), 4326),
                6, 'warning', 'P-05', 'active', 'published', 'valid'
            )
            """
        ),
        {"old_id": _NOTICE_OLD_REVISION, "new_id": _NOTICE_NEW_REVISION},
    )
    for feature_uuid, suffix, message, series_no, seen_at in (
        (_NOTICE_OLD_REVISION, "old", "공사 시작", "100", old_seen),
        (_NOTICE_NEW_REVISION, "new", "공사 내용 수정", "101", new_seen),
    ):
        source_entity_id = f"legacy-hash-key-{suffix}"
        raw_data = {
            "occurred_date": "2026.06.01",
            "occurred_time": "09:00:00",
            "route_no": "0010",
            "direction": "서울방향",
            "point_name": "천안분기점",
            "incident_type_code": "3",
            "series_no": series_no,
            "message": message,
        }
        raw_payload_hash = make_payload_hash(raw_data)
        source_record_key = make_source_record_key(
            provider="kor-travel-transport",
            dataset_key="transport_highway_incidents",
            source_entity_type="traffic_notice",
            source_entity_id=source_entity_id,
            raw_payload_hash=raw_payload_hash,
        )
        source_entity_key = feature_repo._make_source_entity_key(
            provider="kor-travel-transport",
            dataset_key="transport_highway_incidents",
            source_entity_type="traffic_notice",
            source_entity_id=source_entity_id,
        )
        await migrated_session.execute(
            text(
                """
                INSERT INTO provider_sync.source_entities (
                    source_entity_key, provider_dataset_id,
                    source_entity_type, source_entity_id,
                    first_seen_at, last_seen_at
                ) VALUES (
                    :source_entity_key,
                    (
                        SELECT provider_dataset_id
                        FROM provider_sync.provider_datasets
                        WHERE provider = 'kor-travel-transport'
                          AND dataset_key = 'transport_highway_incidents'
                    ),
                    'traffic_notice', :source_entity_id,
                    :seen_at, :seen_at
                )
                """
            ),
            {
                "source_entity_key": source_entity_key,
                "source_entity_id": source_entity_id,
                "seen_at": seen_at,
            },
        )
        await migrated_session.execute(
            text(
                """
                INSERT INTO provider_sync.source_records (
                    source_record_key, source_entity_key, raw_data, raw_payload_hash,
                    fetched_at, imported_at
                )
                VALUES (
                    :source_record_key, :source_entity_key,
                    CAST(:raw_data AS jsonb), :raw_payload_hash,
                    :seen_at, :seen_at
                )
                """
            ),
            {
                "source_record_key": source_record_key,
                "source_entity_key": source_entity_key,
                "raw_payload_hash": raw_payload_hash,
                "raw_data": json.dumps(raw_data, ensure_ascii=False),
                "seen_at": seen_at,
            },
        )
        await migrated_session.execute(
            text(
                """
                INSERT INTO provider_sync.source_entity_heads (
                    source_entity_key, current_source_record_key, observed_at, expires_at
                ) VALUES (
                    :source_entity_key, :source_record_key, :seen_at, NULL
                )
                """
            ),
            {
                "source_record_key": source_record_key,
                "source_entity_key": source_entity_key,
                "seen_at": seen_at,
            },
        )
        await migrated_session.execute(
            text(
                """
                INSERT INTO provider_sync.source_links (
                    feature_id, source_entity_key, source_role,
                    match_method, confidence, created_at
                )
                VALUES (
                    :feature_id, :source_entity_key, 'primary',
                    'natural_key', 100, :seen_at
                )
                """
            ),
            {
                "feature_id": feature_uuid,
                "source_entity_key": source_entity_key,
                "seen_at": seen_at,
            },
        )
    await migrated_session.flush()

    rows = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=127.5,
        min_lat=36.0,
        max_lon=127.7,
        max_lat=36.2,
        kinds=["notice"],
    )
    ids = {str(row["feature_id"]) for row in rows}

    assert _NOTICE_NEW_REVISION in ids
    assert _NOTICE_OLD_REVISION not in ids


async def test_features_in_bbox_include_geometry_returns_route_area_shape(
    migrated_session: AsyncSession,
) -> None:
    await _insert_geometry_feature(
        migrated_session,
        feature_id=_ROUTE_BBOX_GEOMETRY,
        kind="route",
        name="탐방로",
        category="02000000",
        lon=127.05,
        lat=37.55,
        wkt="LINESTRING(127.0 37.5,127.1 37.6)",
    )
    await _insert_geometry_feature(
        migrated_session,
        feature_id=_AREA_BBOX_GEOMETRY,
        kind="area",
        name="국립공원",
        category="03000000",
        lon=127.05,
        lat=37.55,
        wkt="POLYGON((127.0 37.5,127.1 37.5,127.1 37.6,127.0 37.6,127.0 37.5))",
    )
    await migrated_session.flush()

    rows = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=126.9,
        min_lat=37.4,
        max_lon=127.2,
        max_lat=37.7,
        include_geometry=True,
    )
    by_id = {str(row["feature_id"]): row for row in rows}

    route = by_id[_ROUTE_BBOX_GEOMETRY]
    assert route["geometry"]["type"] in {"LineString", "MultiLineString"}
    assert route["area_square_meters"] is None

    area = by_id[_AREA_BBOX_GEOMETRY]
    assert area["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    assert float(area["area_square_meters"]) > 0


async def test_features_contained_in_area_returns_points_inside_polygon(
    migrated_session: AsyncSession,
) -> None:
    await _insert_geometry_feature(
        migrated_session,
        feature_id=_AREA_CONTAINS_QUERY,
        kind="area",
        name="포함 영역",
        category="03000000",
        lon=127.05,
        lat=37.55,
        wkt="POLYGON((127.0 37.5,127.1 37.5,127.1 37.6,127.0 37.6,127.0 37.5))",
    )
    await migrated_session.execute(
        text(
            """
            INSERT INTO feature.features (
                feature_id, kind, name, category,
                coord, coord_precision_digits,
                marker_icon, marker_color,
                lifecycle_state, publication_state, quality_state
            )
            VALUES
            (
                :inside_id, 'place', '안쪽 장소', '01000000',
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(127.04, 37.54), 4326),
                6, 'star', 'P-03', 'active', 'published', 'valid'
            ),
            (
                :outside_id, 'place', '바깥 장소', '01000000',
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(127.5, 37.9), 4326),
                6, 'star', 'P-03', 'active', 'published', 'valid'
            )
            """
        ),
        {"inside_id": _AREA_INSIDE_POINT, "outside_id": _AREA_OUTSIDE_POINT},
    )
    for point_id in (_AREA_INSIDE_POINT, _AREA_OUTSIDE_POINT):
        await seed_feature_subtype(migrated_session, feature_id=point_id, kind="place")
    await migrated_session.flush()

    rows = await feature_repo.features_contained_in_area(
        migrated_session,
        feature_id=_AREA_CONTAINS_QUERY,
    )
    ids = {str(row["feature_id"]) for row in rows}

    assert _AREA_INSIDE_POINT in ids
    assert _AREA_OUTSIDE_POINT not in ids
    inside = next(row for row in rows if str(row["feature_id"]) == _AREA_INSIDE_POINT)
    assert inside["kind"] == "place"


async def test_features_in_bbox_include_geometry_matches_geom_only_branch(
    migrated_session: AsyncSession,
) -> None:
    """geom-only OR 분기(coord NULL 또는 coord 밖 + geom이 bbox 교차) 검증.

    ``_FEATURES_IN_BBOX_WITH_GEOMETRY_SQL``의 두 번째 OR 항(``kind IN
    ('route','area') AND geom && envelope``)은 coord가 bbox 안에 있으면 첫 항으로
    이미 매칭돼 단독으로 검증되지 않는다. 여기서는 ① coord=NULL(좌표 미상),
    ② coord가 bbox **밖** 두 케이스 모두 geom만으로 반환되는지 확인한다.
    ``ck_features_coord_precision`` 충족 위해 coord=NULL 행은
    coord_precision_digits=NULL로 둔다.
    """
    await _insert_geometry_feature(
        migrated_session,
        feature_id=_ROUTE_GEOM_ONLY_NULL_COORD,
        kind="route",
        name="좌표미상 탐방로",
        category="02000000",
        lon=None,
        lat=None,
        wkt="LINESTRING(127.0 37.5,127.1 37.6)",
    )
    await _insert_geometry_feature(
        migrated_session,
        feature_id=_ROUTE_GEOM_ONLY_COORD_OUTSIDE,
        kind="route",
        name="밖 좌표 탐방로",
        category="02000000",
        lon=129.5,
        lat=35.1,
        wkt="LINESTRING(127.0 37.5,127.1 37.6)",
    )
    await migrated_session.flush()

    rows = await feature_repo.features_in_bbox(
        migrated_session,
        min_lon=126.9,
        min_lat=37.4,
        max_lon=127.2,
        max_lat=37.7,
        include_geometry=True,
    )
    by_id = {str(row["feature_id"]): row for row in rows}

    # coord=NULL이지만 geom이 bbox를 교차 → geom-only 분기로 반환.
    null_coord = by_id[_ROUTE_GEOM_ONLY_NULL_COORD]
    assert null_coord["geometry"]["type"] in {"LineString", "MultiLineString"}
    assert null_coord["lon"] is None
    assert null_coord["lat"] is None

    # coord는 bbox 밖(129.5, 35.1)이지만 geom은 bbox 교차 → geom-only 분기로 반환.
    coord_outside = by_id[_ROUTE_GEOM_ONLY_COORD_OUTSIDE]
    assert coord_outside["geometry"]["type"] in {"LineString", "MultiLineString"}


async def test_features_in_bbox_returns_stable_feature_id_subset(
    migrated_session: AsyncSession,
) -> None:
    bundles = [await _bundle(f"FEST-BBOX-STABLE-{idx}") for idx in range(4)]
    result = await feature_repo.load_bundles(migrated_session, bundles)
    await migrated_session.flush()
    assert result.bundles_total == 4

    lon = float(bundles[0].feature.coord.lon)
    lat = float(bundles[0].feature.coord.lat)
    params = {
        "min_lon": lon - 0.1,
        "min_lat": lat - 0.1,
        "max_lon": lon + 0.1,
        "max_lat": lat + 0.1,
        "limit": 2,
    }

    first = await feature_repo.features_in_bbox(migrated_session, **params)
    second = await feature_repo.features_in_bbox(migrated_session, **params)
    # keyset은 정본 키(uuid) 오름차순이다 — canonical 소문자 표기라
    # 파이썬 문자열 정렬과 Postgres uuid 정렬이 같은 순서를 낸다.
    expected = sorted(
        [
            await _canonical_id(migrated_session, bundle.feature.feature_id)
            for bundle in bundles
        ]
    )[:2]
    assert [str(row["feature_id"]) for row in first] == expected
    assert [str(row["feature_id"]) for row in second] == expected


async def test_get_feature_rows_by_ids_and_search_features(
    migrated_session: AsyncSession,
) -> None:
    first = await _bundle("FEST-SEARCH-A")
    second = await _bundle("FEST-SEARCH-B")
    third = await _bundle("FEST-SEARCH-C")
    await feature_repo.load_bundles(migrated_session, [first, second, third])
    await migrated_session.flush()
    first_uuid = await _canonical_id(migrated_session, first.feature.feature_id)
    second_uuid = await _canonical_id(migrated_session, second.feature.feature_id)
    third_uuid = await _canonical_id(migrated_session, third.feature.feature_id)

    # batch lookup은 ``uuid[]``로 캐스팅한다 — 미존재 probe도 uuid여야
    # 그 키가 결과에서 빠졌다는 것을 관측할 수 있다.
    rows = await feature_repo.get_feature_rows_by_ids(
        migrated_session,
        [first_uuid, _ABSENT_UUID],
    )
    assert set(rows) == {first_uuid}
    persisted_updated_at = await migrated_session.scalar(
        text("SELECT updated_at FROM feature.features WHERE feature_id = :feature_id"),
        {"feature_id": first_uuid},
    )
    assert rows[first_uuid]["updated_at"] == persisted_updated_at

    # retired feature도 non-public raw lookup에는 남아, "철회/폐업됨"과
    # "미존재"를 소비자가 구분한다.
    retired = await feature_repo.retire_features_by_source_entity_ids(
        migrated_session,
        provider=second.source_record.provider,
        dataset_key=second.source_record.dataset_key,
        source_entity_type=second.source_record.source_entity_type,
        source_entity_ids={second.source_record.source_entity_id},
    )
    assert retired == 1
    rows_after = await feature_repo.get_feature_rows_by_ids(
        migrated_session,
        [second_uuid, _ABSENT_UUID],
    )
    assert set(rows_after) == {second_uuid}
    retired_row = rows_after[second_uuid]
    assert retired_row["lifecycle_state"] == "retired"
    assert retired_row["publication_state"] == "suppressed"
    # 검색(목록 read)은 선택 가능 feature만 — 아래 search 루프가 3건 전제를 깨지
    # 않도록 다시 active로 되돌린다.
    await migrated_session.execute(
        text(
            "UPDATE feature.features SET lifecycle_state='active', "
            "publication_state='published', quality_state='valid' "
            "WHERE feature_id = :fid"
        ),
        {"fid": second_uuid},
    )

    lon = float(first.feature.coord.lon)
    lat = float(first.feature.coord.lat)
    # 436부터 q와 함께 온 bbox는 필터가 아니라 순위 가중이다 — 같은 이름의 행이 공유 DB
    # 어디에 있든 결과에 남는다. 그래서 개수 대신 "내 세 행이 keyset을 따라 빠짐·중복 없이
    # 나오는가"를 본다.
    mine = {first_uuid, second_uuid, third_uuid}
    seen: list[str] = []
    total: int | None = None
    cursor: str | None = None
    for _ in range(200):
        page = await feature_repo.search_features(
            migrated_session,
            q="서울 봄꽃 축제",
            bbox=(lon - 0.1, lat - 0.1, lon + 0.1, lat + 0.1),
            kinds=["event"],
            categories=[first.feature.category],
            page_size=1,
            cursor=cursor,
            include_total=True,
            cursor_signing_key=_SEARCH_CURSOR_KEY,
        )
        assert len(page.items) == 1
        assert page.items[0].score_cursor is not None
        assert page.items[0].rank is not None
        total = page.total_count
        seen.append(page.items[0].feature_id)
        cursor = page.next_cursor
        if cursor is None:
            break

    assert cursor is None
    assert len(seen) == len(set(seen)) == total
    assert total is not None
    assert total >= 3
    # 세 Feature는 이름·좌표·분류가 같아 순위·점수가 동점이다 — tie-break 축은 정본 키(uuid).
    assert [feature_id for feature_id in seen if feature_id in mine] == sorted(mine)

    bbox_only = await feature_repo.search_features(
        migrated_session,
        bbox=(lon - 0.1, lat - 0.1, lon + 0.1, lat + 0.1),
        page_size=10,
        include_total=True,
        cursor_signing_key=_SEARCH_CURSOR_KEY,
    )
    assert bbox_only.total_count == 3
    assert first_uuid in {item.feature_id for item in bbox_only.items}


async def test_search_features_include_total_false_skips_count_in_postgres(
    migrated_session: AsyncSession,
) -> None:
    engine = migrated_session.get_bind()
    statements: list[str] = []

    def _record_statement(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(" ".join(statement.lower().split()))

    event.listen(engine, "before_cursor_execute", _record_statement)
    try:
        without_total = await feature_repo.search_features(
            migrated_session,
            bbox=(126.0, 33.0, 130.0, 39.0),
            include_total=False,
            cursor_signing_key=_SEARCH_CURSOR_KEY,
        )
        assert without_total.total_count is None
        assert not any("count(*)" in statement for statement in statements)

        statements.clear()
        with_total = await feature_repo.search_features(
            migrated_session,
            bbox=(126.0, 33.0, 130.0, 39.0),
            include_total=True,
            cursor_signing_key=_SEARCH_CURSOR_KEY,
        )
        assert with_total.total_count is not None
        assert sum("count(*)" in statement for statement in statements) == 1
    finally:
        event.remove(engine, "before_cursor_execute", _record_statement)


async def test_retire_geometryless_area_features_by_source(
    migrated_session: AsyncSession,
) -> None:
    geometryless = await _bundle("AREA-NO-GEOM")
    with_geom = await _bundle("AREA-WITH-GEOM")
    place = await _bundle("AREA-PLACE")
    await feature_repo.load_bundles(migrated_session, [geometryless, with_geom, place])
    await migrated_session.flush()
    geometryless_uuid = await _canonical_id(
        migrated_session, geometryless.feature.feature_id
    )
    with_geom_uuid = await _canonical_id(migrated_session, with_geom.feature.feature_id)
    place_uuid = await _canonical_id(migrated_session, place.feature.feature_id)

    # T-VN-35(ADR-086): kind 전이는 subtype 행이 있으면 배타 arc FK가 막는다.
    # 0086 이전에 적재된 "geometry 없는 area" 잔재를 재현하려면 event subtype을
    # 먼저 지우고 core kind를 옮긴 뒤 area subtype을 (있는 경우만) 만든다.
    for feature_uuid in (geometryless_uuid, with_geom_uuid):
        await migrated_session.execute(
            text("DELETE FROM feature.feature_events WHERE feature_id = :fid"),
            {"fid": feature_uuid},
        )
    await migrated_session.execute(
        text(
            "UPDATE feature.features SET kind = 'area' "
            "WHERE feature_id = ANY(CAST(:fids AS uuid[]))"
        ),
        {"fids": [geometryless_uuid, with_geom_uuid]},
    )
    await migrated_session.flush()
    # geometry가 있는 쪽만 area subtype 행을 갖는다 — "geometry 없음"은 이제
    # ``feature_areas`` 행 부재로 판정된다.
    await seed_feature_subtype(
        migrated_session,
        feature_id=with_geom_uuid,
        kind="area",
        geom_wkt=(
            "POLYGON((126.9 37.5, 126.91 37.5, 126.91 37.51, "
            "126.9 37.51, 126.9 37.5))"
        ),
    )
    await migrated_session.flush()

    retired = await feature_repo.retire_geometryless_area_features_by_source(
        migrated_session,
        provider=geometryless.source_record.provider,
        dataset_key=geometryless.source_record.dataset_key,
        source_entity_type=geometryless.source_record.source_entity_type,
    )
    assert retired == 1

    rows = await feature_repo.get_feature_rows_by_ids(
        migrated_session,
        [geometryless_uuid, with_geom_uuid, place_uuid],
    )
    assert rows[geometryless_uuid]["lifecycle_state"] == "retired"
    assert rows[geometryless_uuid]["publication_state"] == "suppressed"
    assert rows[with_geom_uuid]["lifecycle_state"] == "active"
    assert rows[place_uuid]["lifecycle_state"] == "active"


async def test_area_feature_geom_persists(migrated_session: AsyncSession) -> None:
    """route/area Feature.geom(WKT)이 features.geom으로 적재되는지 (ADR-012)."""
    from kortravelmap.providers.knps import knps_geometry_records_to_bundles

    @dataclass(frozen=True)
    class _GRec:
        source_id: str
        name: str
        geom_wkt: str
        raw: dict

    rec = _GRec(
        "10932",
        "북한산",
        "POLYGON((126.9 37.6, 127.0 37.6, 127.0 37.7, 126.9 37.7, 126.9 37.6))",
        {"WDPA_PID": "10932.0", "ORIG_NAME": "북한산", "DESIG_ENG": "National Park"},
    )
    bundle = (
        await knps_geometry_records_to_bundles(
            [rec], dataset_key="knps_protected_areas", fetched_at=_FETCHED
        )
    )[0]

    await feature_repo.load_bundle(migrated_session, bundle)
    await migrated_session.flush()
    feature_uuid = await _canonical_id(migrated_session, bundle.feature.feature_id)

    # T-VN-35(ADR-086): geometry 정본은 ``feature_areas.geom``(MultiPolygon 4326)이고
    # 조립 뷰가 같은 값을 ``geom``으로 제공한다.
    row = (
        await migrated_session.execute(
            text(
                "SELECT x_extension.ST_SRID(geom) AS srid, "
                "x_extension.GeometryType(geom) AS gtype "
                "FROM feature.feature_areas WHERE feature_id = :fid"
            ),
            {"fid": feature_uuid},
        )
    ).one()
    assert row.srid == 4326
    assert row.gtype == "MULTIPOLYGON"
    projection_row = (
        await migrated_session.execute(
            text(
                "SELECT x_extension.GeometryType(geom) AS gtype "
                "FROM feature.feature_areas WHERE feature_id = :fid"
            ),
            {"fid": feature_uuid},
        )
    ).one()
    assert projection_row.gtype == "MULTIPOLYGON"

    # get_feature_row는 coord(centroid) 기반 lon/lat 반환.
    got = await feature_repo.get_feature_row(migrated_session, feature_uuid)
    assert got is not None
    assert got["kind"] == "area"
    assert got["lon"] is not None  # centroid


async def test_resolve_active_provider_dataset_id_refuses_inactive_catalog_rows(
    migrated_session: AsyncSession,
) -> None:
    """비활성 dataset은 surrogate를 내주지 않고 ``LookupError``다.

    이 해석기는 문자열 pair 경계(공개 facade·admin 입력·provider 변환)에서 쓰는
    유일한 진입점이다. ``AND is_active``가 빠지면 비활성 dataset의 surrogate가
    그대로 write 경로로 흘러가고, 첫 write가 ``ck_provider_dataset_active_write``
    로 죽을 때는 어느 pair가 문제인지 알 수 없다 — 이 함수 docstring이 방지 목적
    으로 명시한 시나리오다.
    """
    bundle = await _bundle("FEST-REPO-ACTIVE-GUARD")
    provider = bundle.source_record.provider
    dataset_key = bundle.source_record.dataset_key

    provider_dataset_id = await feature_repo.resolve_active_provider_dataset_id(
        migrated_session, provider=provider, dataset_key=dataset_key
    )
    assert provider_dataset_id > 0
    # ``lock=True`` 분기도 같은 술어를 쓴다.
    assert (
        await feature_repo.resolve_active_provider_dataset_id(
            migrated_session, provider=provider, dataset_key=dataset_key, lock=True
        )
        == provider_dataset_id
    )

    result = await migrated_session.execute(
        text(
            """
            UPDATE provider_sync.provider_datasets
            SET is_active = false
            WHERE provider_dataset_id = :provider_dataset_id
            """
        ),
        {"provider_dataset_id": provider_dataset_id},
    )
    assert result.rowcount == 1
    await migrated_session.flush()

    for lock in (False, True):
        with pytest.raises(LookupError, match="no active provider dataset is seeded"):
            await feature_repo.resolve_active_provider_dataset_id(
                migrated_session, provider=provider, dataset_key=dataset_key, lock=lock
            )


async def _primary_link_census(session: AsyncSession, source_entity_key: str) -> dict[str, int]:
    """이 source entity에 매달린 primary 링크와 그것이 가리키는 Feature 수.

    **`feature_id`로 세지 않는다.** T-VN-39 재키 후 중복 Feature는 *다른* `feature_id`를
    갖는다 — `WHERE feature_id = :fid`로 스코프하면 중복을 **원리적으로** 볼 수 없다.
    기존 `test_load_bundle_is_idempotent`(:311~)가 정확히 그 모양이고, 그래서 이 게이트를
    따로 둔다. 세는 축은 재키를 건너 살아남는 `source_entity_key`다.
    """

    row = (
        await session.execute(
            text(
                "SELECT count(*) AS links,"
                "       count(DISTINCT feature_id) AS features"
                "  FROM provider_sync.source_links"
                " WHERE source_entity_key = :key AND source_role = 'primary'"
            ),
            {"key": source_entity_key},
        )
    ).mappings().one()
    return {"links": int(row["links"]), "features": int(row["features"])}


async def _entity_key_of(session: AsyncSession, source_record_key: str) -> str:
    return str(
        (
            await session.execute(
                text(
                    "SELECT source_entity_key FROM provider_sync.source_records"
                    " WHERE source_record_key = :k"
                ),
                {"k": source_record_key},
            )
        ).scalar_one()
    )


async def test_the_same_provider_entity_never_yields_a_second_feature(
    migrated_session: AsyncSession,
) -> None:
    """**T-VN-39 멱등 앵커 게이트.** 같은 provider entity는 Feature 하나만 낳는다.

    오늘 이 성질을 지탱하는 것은 `ON CONFLICT (feature_id)`이고 그 `feature_id`는
    `make_feature_id(...)`가 만든 결정적 `f_*`다. 재키 후 `feature_id`가 무작위
    UUIDv7이 되면 그 축이 사라지므로, 308이 `uq_source_links_primary_entity`로
    같은 성질을 **entity 쪽에서** 다시 못 박았다.

    이 게이트는 재키 전후로 **문장이 바뀌지 않는다** — 그것이 요점이다. 세는 축이
    `source_entity_key`라 양쪽 세계에서 같은 뜻을 갖는다.
    """

    bundle = await _bundle("FEST-ANCHOR-ONE")
    first = await feature_repo.load_bundle(migrated_session, bundle)
    await migrated_session.flush()
    assert first.features_inserted == 1

    entity_key = await _entity_key_of(
        migrated_session, bundle.source_record.source_record_key
    )
    assert (await _primary_link_census(migrated_session, entity_key)) == {
        "links": 1,
        "features": 1,
    }

    # 같은 원천을 다시 적재한다. 본문만 달라진다.
    again = bundle.model_copy(
        update={
            "feature": bundle.feature.model_copy(update={"name": "재적재에서 바뀐 이름"})
        }
    )
    second = await feature_repo.load_bundle(migrated_session, again)
    await migrated_session.flush()
    assert second.features_inserted == 0

    census = await _primary_link_census(migrated_session, entity_key)
    assert census == {"links": 1, "features": 1}, (
        "같은 provider entity가 두 Feature의 primary가 됐다 — 멱등 앵커가 뚫렸다."
    )

    # 제품 쪽 관측자로도 같은 것을 본다. 이 함수가 튜플을 돌려주는 것은 재키 **전**
    # 세계의 흔적이고, 둘 이상이 돌아오는 순간이 곧 앵커가 뚫렸다는 신호다.
    resolved = await feature_repo.resolve_primary_features_for_entity(
        migrated_session, source_entity_key=entity_key
    )
    assert len(resolved) == 1, (
        f"primary Feature가 {len(resolved)}개다 — 재키 후에는 하나여야 한다: {resolved}"
    )
