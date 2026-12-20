"""두루누비 코스 route 적재 → 공개 요약 왕복 (ADR-130 결정 13).

GPX 점 순서가 진행 방향이라고 provider가 ``payload.course_direction``에 적은 코스는 공개 요약에
출발/도착이 나오고, 세그먼트가 떨어져 방향을 주장하지 않는 코스는 나오지 않는다 — 실 PostGIS
저장(``ST_Multi``)·공개 view를 지난 뒤에도 그런지 본다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest

from kortravelmap.infra import feature_identity, feature_repo, route_summary_repo
from kortravelmap.providers.tourapi_durunubi import (
    DurunubiCourseRecord,
    durunubi_courses_to_bundles,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration

_KST = timezone(timedelta(hours=9))


def _record(
    course_id: str, division: str, segments: tuple[tuple[tuple[float, float], ...], ...]
) -> DurunubiCourseRecord:
    return DurunubiCourseRecord(
        course={
            "routeIdx": "T_ROUTE_IT",
            "crsIdx": course_id,
            "crsKorNm": f"시험 코스 {course_id}",
            "crsDstnc": "3",
            "crsTotlRqrmHour": "55",
            "crsLevel": "3",
            "crsCycle": "비순환형",
            "brdDiv": division,
        },
        route={"routeIdx": "T_ROUTE_IT", "themeNm": "시험길"},
        gpx_segments=segments,
    )


async def test_durunubi_course_summary_exposes_source_direction(
    migrated_session: AsyncSession,
) -> None:
    bundles = await durunubi_courses_to_bundles(
        [
            _record("IT_WALK", "DNWW", (((127.02, 37.5), (127.01, 37.5), (127.0, 37.5)),)),
            # 두 세그먼트가 약 880 m 떨어져 있다 — 한 선으로 잇지 않고 방향을 주장하지 않는다.
            _record(
                "IT_BIKE",
                "DNBW",
                (((127.1, 37.5), (127.11, 37.5)), ((127.12, 37.5), (127.13, 37.5))),
            ),
        ],
        fetched_at=datetime(2026, 11, 29, 12, 0, tzinfo=_KST),
    )
    assert len(bundles) == 2
    await feature_repo.load_bundles(migrated_session, bundles)
    await migrated_session.flush()

    ids: dict[str, str] = {}
    for bundle in bundles:
        identity = await feature_identity.resolve_feature_identity(
            migrated_session, bundle.feature.feature_id
        )
        assert identity is not None
        ids[bundle.source_record.source_entity_id] = identity.feature_id
    summaries = await route_summary_repo.list_public_route_summaries(
        migrated_session, list(ids.values())
    )

    walk = summaries[ids["IT_WALK"]]
    assert walk.route_type == "walking_course"
    assert (walk.route_idx, walk.route_name) == ("T_ROUTE_IT", "시험길")
    assert (walk.geometry_source, walk.dataset_id) == ("tourapi_durunubi_gpx", "15101974")

    from kortravelmap.infra.admin_feature_repo import admin_features_in_bbox

    for source, dataset, matches in [
        ("tourapi_durunubi_gpx", "15101974", True),
        ("krmount_gpx", "15101974", False),
        ("tourapi_durunubi_gpx", "15098177", False),
    ]:
        rows = await admin_features_in_bbox(
            migrated_session, min_lon=126.9, min_lat=37.4, max_lon=127.1, max_lat=37.6,
            geometry_source=source, dataset_id=dataset,
        )
        assert any(row["route_idx"] == "T_ROUTE_IT" for row in rows) is matches
    assert walk.difficulty == "hard"
    assert walk.duration_minutes == 55
    assert walk.duration_basis == "source"
    assert walk.shape == "path"
    # GPX 첫 점 = 출발, 마지막 점 = 도착(동→서로 디지타이징된 코스).
    assert walk.start == pytest.approx((127.02, 37.5))
    assert walk.end == pytest.approx((127.0, 37.5))

    bike = summaries[ids["IT_BIKE"]]
    assert bike.route_type == "cycling_course"
    assert bike.start is None
    assert bike.end is None
    assert bike.shape is None
