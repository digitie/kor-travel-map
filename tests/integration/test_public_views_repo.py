"""``public_views_repo`` 공개 view SQL 통합 테스트 (T-222b)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import asyncpg

from kortravelmap.infra import feature_repo, public_views_repo
from kortravelmap.providers.khoa import beaches_to_bundles
from tests.integration._tourapi_festival import festival_bundles, festival_item
from tests.integration.perf_gate import (
    indexes_led_by,
    is_key_lookup,
    seed_hot_query_features,
    walk_plan,
)

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))
_FETCHED = datetime(2026, 6, 12, 12, 0, tzinfo=_KST)


async def _canonical_uuid_for_alias(session: Any, legacy_feature_id: str) -> str:
    """provider가 계산한 legacy ``f_*``가 가리키는 정본 키(uuid의 text 표기).

    T-VN-39 재키(309) 뒤 ``feature.features.feature_id``는 uuid이고, 그 값은
    서버가 발급하는 비파생 UUIDv7이다(ADR-098) — provider 라이브러리가 유도한
    ``bundle.feature.feature_id``는 정본 키가 **아니다.** legacy 문자열에서
    정본 키로 가는 유일한 입구가 ``feature_aliases``이고, ADR-098 결정 6에 따라
    그 주소를 발급하는 것이 바로 이 두 테스트가 쓰는 provider 적재 경로다.

    응답의 ``feature_id``/``feature_uuid`` 슬롯은 이름도 값도 uuid의 text
    표기이므로(경계 규칙) 비교 대상을 여기서 같은 표기로 맞춘다.
    """
    return str(
        (
            await session.execute(
                text(
                    "SELECT CAST(a.feature_id AS text) "
                    "FROM feature.feature_aliases AS a "
                    "WHERE a.alias = :alias AND a.alias_kind = 'legacy_feature_id'"
                ),
                {"alias": legacy_feature_id},
            )
        ).scalar_one()
    )


@dataclass(frozen=True)
class _Beach:
    name: str
    sido_name: str
    gugun_name: str | None
    latitude: float | None
    longitude: float | None
    beach_kind: str | None
    image_url: str | None
    beach_width_m: float | None = None
    beach_length_m: float | None = None
    link_url: str | None = None
    link_name: str | None = None
    emergency_contact: str | None = None
    raw: Any = None


async def test_public_beaches_use_place_kind_not_category(migrated_session: Any) -> None:
    """KHOA 해수욕장은 category 01050100(전용 해수욕장, DA-D-07)이어도 공개 view에 포함된다."""

    bundle = (
        await beaches_to_bundles(
            [
                _Beach(
                    name="통합테스트 해수욕장",
                    sido_name="부산광역시",
                    gugun_name="수영구",
                    latitude=35.155,
                    longitude=129.118,
                    beach_kind="일반",
                    image_url="https://example.test/beach.jpg",
                )
            ],
            fetched_at=_FETCHED,
        )
    )[0]
    assert bundle.feature.category == "01050100"
    assert bundle.feature.detail is not None
    assert bundle.feature.detail.place_kind == "beach"
    await feature_repo.load_bundle(migrated_session, bundle)
    await migrated_session.flush()

    feature_uuid = await _canonical_uuid_for_alias(
        migrated_session, bundle.feature.feature_id
    )

    page = await public_views_repo.list_public_beaches(
        migrated_session,
        q="통합테스트",
        page_size=10,
    )
    ids = {row.feature_id for row in page.items}
    assert feature_uuid in ids
    row = next(item for item in page.items if item.feature_id == feature_uuid)
    assert row.feature_uuid == feature_uuid
    assert row.detail["place_kind"] == "beach"
    assert row.source_raw_data["image_url"] == "https://example.test/beach.jpg"
    assert "python-khoa-api" in row.source_providers


async def _load_beaches(session: Any, names: list[str]) -> list[str]:
    """이름마다 해수욕장 하나를 적재하고 정본 id를 같은 순서로 돌려준다."""
    bundles = await beaches_to_bundles(
        [
            _Beach(
                name=name,
                sido_name="부산광역시",
                gugun_name="수영구",
                latitude=35.155 + index * 0.001,
                longitude=129.118,
                beach_kind="일반",
                image_url=f"https://example.test/{index}.jpg",
            )
            for index, name in enumerate(names)
        ],
        fetched_at=_FETCHED,
    )
    for bundle in bundles:
        await feature_repo.load_bundle(session, bundle)
    await session.flush()
    return [
        await _canonical_uuid_for_alias(session, bundle.feature.feature_id)
        for bundle in bundles
    ]


async def test_public_beaches_pages_follow_updated_at_without_gaps(
    migrated_session: Any,
) -> None:
    """쪽을 이어 읽으면 최신순(같으면 id 역순)으로 한 번씩만 나오고, 원천도 그 행의 것이다."""
    loaded = await _load_beaches(
        migrated_session, [f"쪽나눔시험 {index}" for index in range(5)]
    )
    ids = sorted(loaded)
    # 최신순이 id 순서와 어긋나고, 갱신 시각이 같은 셋(ids[1]~ids[3])이 쪽 경계에 걸린다.
    for position, minutes in enumerate((3, 2, 2, 2, 1)):
        await migrated_session.execute(
            text(
                "UPDATE feature.features SET updated_at = :at "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"at": _FETCHED + timedelta(minutes=minutes), "id": ids[position]},
        )

    seen: list[Any] = []
    cursor: str | None = None
    for _ in range(len(ids)):
        page = await public_views_repo.list_public_beaches(
            migrated_session, q="쪽나눔시험", page_size=2, cursor=cursor
        )
        seen.extend(page.items)
        cursor = page.next_cursor
        if cursor is None:
            break
    else:
        pytest.fail("다음 쪽이 끝나지 않는다")

    assert [row.feature_id for row in seen] == [ids[0], ids[3], ids[2], ids[1], ids[4]]
    for row in seen:
        index = loaded.index(row.feature_id)
        assert row.source_raw_data["image_url"] == f"https://example.test/{index}.jpg"
        assert row.source_dataset_key == "khoa_beaches"


async def test_public_beach_with_two_beach_sources_appears_once(migrated_session: Any) -> None:
    """한 장소에 해수욕장 원천이 둘 붙어도 목록과 지도에 한 번만 나온다."""
    merged, other = await _load_beaches(migrated_session, ["두원천시험 1", "두원천시험 2"])
    await migrated_session.execute(
        text(
            "INSERT INTO provider_sync.source_links "
            "(feature_id, source_entity_key, source_role, match_method, confidence) "
            "SELECT CAST(:merged AS uuid), source_entity_key, source_role, "
            "match_method, confidence FROM provider_sync.source_links "
            "WHERE feature_id = CAST(:other AS uuid) AND source_role = 'primary'"
        ),
        {"merged": merged, "other": other},
    )

    page = await public_views_repo.list_public_beaches(migrated_session, q="두원천시험")
    markers = await public_views_repo.list_public_beach_markers(migrated_session)

    assert sorted(row.feature_id for row in page.items) == sorted([merged, other])
    assert sorted(row.feature_id for row in markers) == sorted([merged, other])


async def _load_filter_beaches(session: Any) -> tuple[str, str, str]:
    """지역이 다른 둘(가·나)과 좌표 없는 하나(다). 적재 순서는 이름 순서와 다르다."""
    second, first, third = await _load_beaches(
        session, ["필터시험 나", "필터시험 가", "필터시험 다"]
    )
    for feature_id, sido, sigungu, lon, lat, address in (
        (first, "26", "26500", 129.118, 35.155, {"road": "가람로 1"}),
        (second, "51", "51150", 128.908, 37.806, {"legal": "나래동 2"}),
        (third, "26", "26350", None, None, {"admin": "다솜동 3"}),
    ):
        await session.execute(
            text(
                "UPDATE feature.features SET sido_code = :sido, sigungu_code = :sigungu, "
                "address = CAST(:address AS jsonb), "
                "coord = x_extension.ST_SetSRID(x_extension.ST_MakePoint("
                "CAST(:lon AS double precision), CAST(:lat AS double precision)), 4326), "
                "coord_precision_digits = CASE WHEN CAST(:lon AS double precision) IS NULL "
                "THEN NULL ELSE 6 END "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {
                "id": feature_id,
                "sido": sido,
                "sigungu": sigungu,
                "lon": lon,
                "lat": lat,
                "address": json.dumps(address, ensure_ascii=False),
            },
        )
    return first, second, third


async def test_public_beach_list_filters_by_region_and_text(migrated_session: Any) -> None:
    first, second, third = await _load_filter_beaches(migrated_session)

    async def ids(**filters: Any) -> set[str]:
        page = await public_views_repo.list_public_beaches(migrated_session, **filters)
        assert page.next_cursor is None
        assert len({row.feature_id for row in page.items}) == len(page.items)
        return {row.feature_id for row in page.items}

    assert await ids() == {first, second, third}
    assert await ids(sido_code="26") == {first, third}
    assert await ids(sido_code="51") == {second}
    assert await ids(sigungu_code="26500") == {first}
    assert await ids(sido_code="26", sigungu_code="51150") == set()
    # 이름, 그리고 도로명·법정동·행정동 주소에서 찾는다.
    assert await ids(q="필터시험 나") == {second}
    assert await ids(q="가람로") == {first}
    assert await ids(q="나래동") == {second}
    assert await ids(q="다솜동") == {third}
    assert await ids(q="가람로", sido_code="51") == set()
    assert await ids(q="없는이름") == set()

    page = await public_views_repo.list_public_beaches(migrated_session, q="다솜동")
    assert (page.items[0].lon, page.items[0].lat) == (None, None)


async def test_public_beach_list_page_size_boundary(migrated_session: Any) -> None:
    """남은 행이 쪽 크기와 같으면 다음 쪽이 없고, 하나라도 많으면 있다."""
    loaded = await _load_beaches(migrated_session, [f"쪽크기시험 {index}" for index in range(3)])

    exact = await public_views_repo.list_public_beaches(migrated_session, page_size=3)
    assert len(exact.items) == len(loaded)
    assert exact.next_cursor is None

    short = await public_views_repo.list_public_beaches(migrated_session, page_size=2)
    assert len(short.items) == 2
    assert short.next_cursor is not None
    rest = await public_views_repo.list_public_beaches(
        migrated_session, page_size=1, cursor=short.next_cursor
    )
    assert rest.next_cursor is None
    assert {row.feature_id for row in (*short.items, *rest.items)} == set(loaded)


async def test_public_beach_markers_filter_sort_and_limit(migrated_session: Any) -> None:
    """지도 표시는 좌표가 있는 곳만 이름순으로 낸다."""
    first, second, _without_coord = await _load_filter_beaches(migrated_session)

    async def ids(**filters: Any) -> list[str]:
        rows = await public_views_repo.list_public_beach_markers(migrated_session, **filters)
        return [row.feature_id for row in rows]

    assert await ids() == [first, second]
    assert await ids(max_items=1) == [first]
    assert await ids(sido_code="26") == [first]
    assert await ids(sigungu_code="51150") == [second]
    assert await ids(min_lon=128.0, min_lat=37.0, max_lon=129.0, max_lat=38.0) == [second]
    assert await ids(min_lon=126.0, min_lat=33.0, max_lon=127.0, max_lat=34.0) == []


def _prepared_sql(name: str, sql: str, params: dict[str, Any]) -> tuple[str, str]:
    """``:이름`` SQL을 ``PREPARE``/``EXECUTE`` 문장으로 바꾼다(값은 NULL·숫자·불리언만)."""
    compiled = text(sql).compile(dialect=asyncpg.dialect())
    values = ", ".join(
        "NULL" if params[key] is None else str(params[key]) for key in compiled.positiontup or ()
    )
    return f"PREPARE {name} AS {compiled}", f"EXECUTE {name}({values})"


@pytest.mark.parametrize("plan_cache_mode", ["force_custom_plan", "force_generic_plan"])
@pytest.mark.parametrize("surface", ["list", "markers"])
async def test_public_beach_reads_start_from_beaches(
    migrated_session: Any, surface: str, plan_cache_mode: str
) -> None:
    """Feature와 장소 표는 해수욕장 id로만 찾는다 — 전체를 훑고 거르는 계획이 아니다.

    같은 연결에서 여러 번 실행하면 planner가 값을 모르는 계획(generic)으로 바꾸므로 둘 다 본다.
    작은 시험 자료에서는 통째로 읽는 편이 싸서, 그 선택지를 끄고 조인 순서만 본다.
    """
    await seed_hot_query_features(migrated_session)
    await _load_beaches(migrated_session, ["계획시험 1", "계획시험 2"])
    base = public_views_repo._base_params()
    if surface == "list":
        sql = public_views_repo._PUBLIC_BEACH_LIST_SQL
        params = {
            **base,
            **public_views_repo._beach_cursor_params(None),
            "q_pattern": None,
            "limit": 51,
        }
    else:
        sql = public_views_repo._PUBLIC_BEACH_MARKERS_SQL
        bbox = public_views_repo._bbox_params(
            min_lon=None, min_lat=None, max_lon=None, max_lat=None
        )
        params = {**base, **bbox, "limit": 500}
    connection = await migrated_session.connection()
    for setting in ("enable_hashjoin", "enable_mergejoin", "enable_sort", "enable_seqscan"):
        await connection.exec_driver_sql(f"SET LOCAL {setting} = off")
    await connection.exec_driver_sql(f"SET LOCAL plan_cache_mode = {plan_cache_mode}")
    prepare, execute = _prepared_sql("beach_plan", sql, params)
    await connection.exec_driver_sql(prepare)
    try:
        plan = (
            await connection.exec_driver_sql(f"EXPLAIN (FORMAT JSON) {execute}")
        ).scalar_one()
    finally:
        await connection.exec_driver_sql("DEALLOCATE beach_plan")

    root = (json.loads(plan) if isinstance(plan, str) else plan)[0]["Plan"]
    scans = [
        node
        for node in walk_plan(root)
        if node.get("Relation Name") in {"features", "feature_places"}
    ]
    assert {node["Relation Name"] for node in scans} == {"features", "feature_places"}
    keys = await indexes_led_by(
        migrated_session, "feature_id", "feature.features", "feature.feature_places"
    )
    for node in scans:
        assert is_key_lookup(node, "feature_id", keys), node


async def test_public_festivals_monthly_uses_date_overlap(migrated_session: Any) -> None:
    bundle = (
        await festival_bundles(
            [
                festival_item(
                    "FEST-PUBLIC-MONTHLY",
                    "통합테스트 봄꽃 축제",
                    starts_on=date(2026, 4, 25),
                    ends_on=date(2026, 5, 3),
                    overview="봄꽃 축제 상세",
                    homepage="https://example.test/festival",
                )
            ],
            fetched_at=_FETCHED,
        )
    )[0]
    await feature_repo.load_bundle(migrated_session, bundle)
    await migrated_session.flush()

    feature_uuid = await _canonical_uuid_for_alias(
        migrated_session, bundle.feature.feature_id
    )

    page = await public_views_repo.list_public_festivals_monthly(
        migrated_session,
        month_start=date(2026, 5, 1),
        month_end=date(2026, 5, 31),
        page_size=10,
        include_months=True,
    )
    ids = {row.feature_id for row in page.items}
    assert feature_uuid in ids
    row = next(item for item in page.items if item.feature_id == feature_uuid)
    assert row.feature_uuid == feature_uuid
    assert row.detail["starts_on"] == "2026-04-25"
    assert row.detail["ends_on"] == "2026-05-03"
    # 공개 축제 view의 ``festival_content``는 ``detail.payload.content``를 읽는다(TourAPI 상세).
    assert row.detail["payload"]["content"] == "봄꽃 축제 상세"
    assert row.source_raw_data["overview"] == "봄꽃 축제 상세"
    assert "python-visitkorea-api" in row.source_providers
    assert any(
        month.year == 2026 and month.month == 5 and month.count >= 1
        for month in page.months
    )


async def test_public_festivals_monthly_bbox_filters_items_and_months(
    migrated_session: Any,
) -> None:
    """bbox는 목록과 월 count 모두를 좁히고, 넘친 페이지는 cursor로 이어진다."""
    bundles = await festival_bundles(
        [
            festival_item(
                "FEST-BBOX-GANGNEUNG-1",
                "통합테스트 강릉 겨울 축제",
                starts_on=date(2031, 12, 1),
                ends_on=date(2031, 12, 3),
                addr1="강원특별자치도 강릉시 창해로 514",
                lon=128.9085,
                lat=37.8055,
            ),
            festival_item(
                "FEST-BBOX-GANGNEUNG-2",
                "통합테스트 강릉 불꽃 축제",
                starts_on=date(2031, 12, 2),
                ends_on=date(2031, 12, 4),
                addr1="강원특별자치도 강릉시 경포로 365",
                lon=128.8961,
                lat=37.7954,
            ),
            festival_item(
                "FEST-BBOX-SEOUL",
                "통합테스트 서울 겨울 축제",
                starts_on=date(2031, 12, 1),
                ends_on=date(2031, 12, 5),
            ),
        ],
        fetched_at=_FETCHED,
    )
    for bundle in bundles:
        await feature_repo.load_bundle(migrated_session, bundle)
    await migrated_session.flush()
    gangneung = {
        await _canonical_uuid_for_alias(migrated_session, bundle.feature.feature_id)
        for bundle in bundles[:2]
    }
    seoul = await _canonical_uuid_for_alias(migrated_session, bundles[2].feature.feature_id)

    bbox = {"min_lon": 128.8, "min_lat": 37.7, "max_lon": 129.0, "max_lat": 37.9}
    first = await public_views_repo.list_public_festivals_monthly(
        migrated_session,
        month_start=date(2031, 12, 1),
        month_end=date(2031, 12, 31),
        page_size=1,
        include_months=True,
        **bbox,
    )
    assert len(first.items) == 1
    assert first.next_cursor is not None
    second = await public_views_repo.list_public_festivals_monthly(
        migrated_session,
        month_start=date(2031, 12, 1),
        month_end=date(2031, 12, 31),
        page_size=10,
        cursor=first.next_cursor,
        include_months=False,
        **bbox,
    )
    seen = {row.feature_id for row in (*first.items, *second.items)}
    assert seen == gangneung
    assert seoul not in seen
    december = next(m for m in first.months if (m.year, m.month) == (2031, 12))
    assert december.count == 2

    unfiltered = await public_views_repo.list_public_festivals_monthly(
        migrated_session,
        month_start=date(2031, 12, 1),
        month_end=date(2031, 12, 31),
        page_size=50,
        include_months=False,
    )
    assert {seoul, *gangneung} <= {row.feature_id for row in unfiltered.items}


async def test_public_festivals_monthly_rejects_partial_or_inverted_bbox(
    migrated_session: Any,
) -> None:
    with pytest.raises(ValueError, match="bbox"):
        await public_views_repo.list_public_festivals_monthly(
            migrated_session,
            month_start=date(2031, 12, 1),
            month_end=date(2031, 12, 31),
            min_lon=129.0,
            min_lat=37.7,
            max_lon=128.8,
            max_lat=37.9,
        )
