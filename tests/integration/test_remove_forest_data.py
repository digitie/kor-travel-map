"""``scripts/remove_forest_data.py``로 숲·산 자료를 지우고 마이그레이션 487까지 올린다.

숲·산 변환 코드는 이미 없다. 남은 자료의 변환 결과에 옛 자료 이름을 붙여 486 DB에 싣는다.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.core.ids import make_source_record_key
from kortravelmap.dto import FeatureKind, NoticeDetail, RouteDetail
from kortravelmap.infra import feature_repo
from kortravelmap.infra.db import make_async_engine, normalize_async_dsn
from kortravelmap.providers.knps import cultural_resources_to_bundles
from tests.integration._application_300_bootstrap import _TEST_MIGRATOR_PASSWORD
from tests.integration.test_retire_forest_datasets import (
    _AFTER,
    _upgrade,
    _version,
    db_at_486,  # noqa: F401  # fixture
)

if TYPE_CHECKING:
    from alembic.config import Config
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kortravelmap.dto import FeatureBundle

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
AT = datetime(2026, 12, 23, 12, tzinfo=timezone(timedelta(hours=9)))
TOTAL = 7  # 대피소 2, 등산 코스 3, 산사태 예보 2


@dataclass(frozen=True)
class _Point:
    source_id: str
    name: str
    longitude: Decimal
    latitude: Decimal
    raw: dict[str, Any]


@pytest.fixture
async def forest_engine(
    pg_container: Any,
    db_at_486: tuple[Config, Any],  # noqa: F811
) -> AsyncIterator[AsyncEngine]:
    """486까지만 올린 DB의 engine."""
    database = await db_at_486[1].fetchval("SELECT current_database()")
    url = make_url(normalize_async_dsn(pg_container.get_connection_url())).set(database=database)
    engine = make_async_engine(url.render_as_string(hide_password=False))
    try:
        yield engine
    finally:
        await engine.dispose()


def _tool(engine: AsyncEngine, *args: str) -> tuple[int, str]:
    """운영과 같이 표준 입력으로 주고 배포용 계정으로 접속한다. (종료 코드, 출력)"""
    dsn = engine.url.set(username="ktm_feature_service", password=_TEST_MIGRATOR_PASSWORD)
    done = subprocess.run(
        [sys.executable, "-", *args],
        input=(ROOT / "scripts/remove_forest_data.py").read_text(encoding="utf-8"),
        env={
            "KOR_TRAVEL_MAP_PG_DSN": dsn.render_as_string(hide_password=False),
            "PYTHONUTF8": "1",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        encoding="utf-8",
    )
    return done.returncode, done.stdout


async def _points(*names: str) -> list[FeatureBundle]:
    lon, lat = Decimal("126.978"), Decimal("37.5665")
    records = [
        _Point(f"shp:{name}", name, lon + number, lat, {"시설물": name})
        for number, name in enumerate(names)
    ]
    return await cultural_resources_to_bundles(records, fetched_at=AT)


async def _forest(provider: str, dataset: str, kind: FeatureKind, *names: str) -> list[Any]:
    """문화자원 변환 결과를 옛 숲·산 자료의 장소, 길, 예보로 바꾼다."""
    changed = []
    for number, bundle in enumerate(await _points(*names)):
        record = bundle.source_record
        key = make_source_record_key(
            provider=provider,
            dataset_key=dataset,
            source_entity_type=record.source_entity_type,
            source_entity_id=record.source_entity_id,
            raw_payload_hash=record.raw_payload_hash,
        )
        fields: dict[str, Any] = {"kind": kind}
        feature_id = bundle.feature.feature_id
        if kind is FeatureKind.ROUTE:
            fields["geom"] = f"LINESTRING({127 + number} 37.5, {127.01 + number} 37.5)"
            fields["detail"] = RouteDetail(
                feature_id=feature_id,
                route_type="hiking",
                geometry_source="probe",
                geometry_status="provided",
            )
        elif kind is FeatureKind.NOTICE:
            fields["coord"] = None
            fields["detail"] = NoticeDetail(
                feature_id=feature_id,
                notice_type="landslide",
                severity=2,
                valid_start_time=AT,
                source_agency="강원특별자치도",
            )
        changed.append(
            bundle.model_copy(
                update={
                    "feature": bundle.feature.model_copy(update=fields),
                    "source_record": record.model_copy(
                        update={
                            "provider": provider,
                            "dataset_key": dataset,
                            "source_record_key": key,
                        }
                    ),
                    "source_link": bundle.source_link.model_copy(
                        update={"source_record_key": key}
                    ),
                }
            )
        )
    return changed


async def _row_counts(engine: AsyncEngine) -> dict[str, int]:
    tables = (
        "feature.features", "feature.feature_aliases", "feature.feature_base_field_values",
        "feature.feature_routes", "feature.feature_notices", "provider_sync.source_records",
        "provider_sync.source_entities", "provider_sync.source_links",
        "provider_sync.provider_feature_identities",
    )
    async with AsyncSession(engine) as session:
        return {
            table: int(await session.scalar(text(f"SELECT count(*) FROM {table}")) or 0)
            for table in tables
        }


async def _references(engine: AsyncEngine, gone: list[str]) -> dict[str, int]:
    """지운 장소의 번호가 남아 있는 표."""
    async with AsyncSession(engine) as session:
        columns = (
            await session.execute(
                text(
                    "SELECT format('%I.%I', n.nspname, c.relname), quote_ident(a.attname)"
                    "  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid"
                    "  JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped"
                    "   AND n.nspname IN ('feature', 'ops', 'provider_sync')"
                    "   AND a.attname LIKE '%feature_id%'"
                )
            )
        ).all()
        found = {}
        for table, column in columns:
            sql = text(f"SELECT count(*) FROM {table} WHERE {column}::text = ANY(:gone)")
            if number := await session.scalar(sql, {"gone": gone}):
                found[f"{table}.{column}"] = int(number)
        return found


async def _seed_forest(session: AsyncSession) -> tuple[list[Any], Any]:
    """지울 자료와, 남는 장소에 함께 묶인 중복 후보·명단."""
    for bundles in (
        await _forest(
            "python-knps-api", "knps_shelters", FeatureKind.PLACE, "대피소 하나", "대피소 둘"
        ),
        await _forest(
            "python-krforest-api", "krforest_mountain_trails", FeatureKind.ROUTE,
            "코스 하나", "코스 둘", "코스 셋",
        ),
        await _forest(
            "python-krforest-api", "krforest_landslide_forecast_issues", FeatureKind.NOTICE,
            "예보 하나", "예보 둘",
        ),
    ):
        await feature_repo.load_bundles(session, bundles)
    places = (await session.execute(text("SELECT name, feature_id FROM feature.features"))).all()
    ids = {place.name: place.feature_id for place in places}
    shelter, kept = ids["대피소 하나"], ids["남는 암자"]
    first, second = sorted((shelter, kept))
    await session.execute(
        text(
            "INSERT INTO ops.dedup_review_queue (feature_id_a, feature_id_b, total_score,"
            " name_score, spatial_score, category_score) VALUES (:a, :b, 50, 50, 50, 50)"
        ),
        {"a": first, "b": second},
    )
    key = f"forest-{uuid4().hex[:8]}"
    theme = await session.scalar(
        text(
            "INSERT INTO feature.curated_themes (theme_slug, theme_name, theme_group)"
            " VALUES (:key, '명단', 'test') RETURNING theme_id"
        ),
        {"key": key},
    )
    collection = await session.scalar(
        text(
            "INSERT INTO feature.curation_collections (collection_key, theme_id, title)"
            " VALUES (:key, :theme, '명단') RETURNING collection_id"
        ),
        {"key": key, "theme": theme},
    )
    for number, place in enumerate((shelter, kept)):
        await session.execute(
            text(
                "INSERT INTO feature.curation_items"
                " (collection_id, feature_id, external_item_id, place_name)"
                " VALUES (:collection, :place, :number, '항목')"
            ),
            {"collection": collection, "place": place, "number": str(number)},
        )
    return [place for place in places if not place.name.startswith("남는")], collection


async def test_forest_data_is_removed_in_batches_before_487(
    db_at_486: tuple[Config, Any],  # noqa: F811
    forest_engine: AsyncEngine,
) -> None:
    async with AsyncSession(forest_engine) as session, session.begin():
        kept = await _points("남는 암자", "남는 탑")
        await feature_repo.load_bundles(session, kept)
    before = await _row_counts(forest_engine)
    async with AsyncSession(forest_engine) as session, session.begin():
        places, collection = await _seed_forest(session)
    assert len(places) == TOTAL

    config, connection = db_at_486
    with pytest.raises(Exception, match="purge them first"):
        await _upgrade(config)

    code, output = _tool(forest_engine, "count")
    assert code == 0, output
    assert f"모두\t{TOTAL}\n" in output
    assert "막는 기록\t없음" in output

    code, output = _tool(forest_engine, "delete", "--expect", str(TOTAL))
    assert code == 1
    assert "prepare를 먼저 실행한다" in output
    code, output = _tool(forest_engine, "prepare")
    assert code == 0, output
    code, output = _tool(forest_engine, "delete", "--expect", str(TOTAL + 1))
    assert code == 1
    assert f"대상이 {TOTAL}곳이다" in output

    batches = ("--batch", "2", "--pause", "0")
    code, output = _tool(
        forest_engine, "delete", "--expect", str(TOTAL), "--limit", "3", *batches
    )
    assert code == 0, output
    assert f"모두\t{TOTAL - 3}\n" in output
    code, output = _tool(forest_engine, "delete", "--expect", str(TOTAL - 3), *batches)
    assert code == 0, output
    code, output = _tool(forest_engine, "finish")
    assert code == 0, output

    assert await _row_counts(forest_engine) == before
    # 상태가 바뀐 이력은 더하기만 하는 기록이라 남긴다.
    assert await _references(forest_engine, [str(place.feature_id) for place in places]) == {
        "feature.feature_state_transitions.feature_id": TOTAL
    }
    async with AsyncSession(forest_engine) as session:
        gone, stays = (
            await session.execute(
                text(
                    "SELECT feature_id, status FROM feature.curation_items"
                    " WHERE collection_id = :collection ORDER BY external_item_id"
                ),
                {"collection": collection},
            )
        ).all()
        assert tuple(gone) == (None, "archived")
        assert stays.feature_id is not None
        assert stays.status != "archived"
        indexes = "SELECT count(*) FROM pg_class WHERE relname LIKE 'tmp_base_field_values%'"
        assert await session.scalar(text(indexes)) == 0

    await _upgrade(config)
    assert await _version(connection) == _AFTER
    assert await _row_counts(forest_engine) == before


async def test_a_place_with_an_operator_edit_stops_the_deletion(
    forest_engine: AsyncEngine,
) -> None:
    async with AsyncSession(forest_engine) as session, session.begin():
        shelters = await _forest(
            "python-knps-api", "knps_shelters", FeatureKind.PLACE, "고친 대피소"
        )
        await feature_repo.load_bundles(session, shelters)
        place = await session.scalar(
            text("SELECT feature_id FROM feature.features WHERE name = '고친 대피소'")
        )
        await session.execute(
            text(
                "INSERT INTO ops.feature_overrides (feature_id, field_path, override_value, status)"
                " VALUES (:place, 'core.name', '\"새 이름\"', 'active')"
            ),
            {"place": place},
        )
    try:
        assert _tool(forest_engine, "prepare")[0] == 0
        code, output = _tool(forest_engine, "delete", "--expect", "1")
        assert code == 1
        assert "운영자가 고친 값 1" in output
        assert "모두\t1\n" in _tool(forest_engine, "count")[1]
    finally:
        async with AsyncSession(forest_engine) as session, session.begin():
            await session.execute(
                text("DELETE FROM ops.feature_overrides WHERE feature_id = :place"),
                {"place": place},
            )
        code, output = _tool(forest_engine, "delete", "--expect", "1", "--pause", "0")
        assert code == 0, output
        assert _tool(forest_engine, "finish")[0] == 0
