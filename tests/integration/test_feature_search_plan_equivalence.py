"""장소 검색의 접기 정렬(``COLLATE "C"``)과 계획 울타리(``OFFSET 0``)가 결과를 바꾸지 않는다.

두 가지는 속도만을 위한 것이다. 지금 SQL에서 그 둘만 걷어 낸 SQL을 비교 기준으로 삼아, 같은
자료에서 같은 항목·순서·점수·건수·다음 쪽을 내는지 본다. 기준을 파일로 얼리지 않는 이유는 순위
규칙이 바뀌어도 이 시험이 계속 "이 두 가지는 결과와 무관하다"만 보게 하려는 것이다.

정렬 규칙이 다른 DB 셋(``en_US.utf8``·``C.utf8``·ICU ``ko-KR``)에서 돌리고, 세 DB의 순서가 서로
같은지도 본다. 화면에 보이는 순서가 글자 정렬에 기대고 있다면 여기서 갈린다.
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.core.search_region import search_query_category_intent
from kortravelmap.infra import feature_repo
from kortravelmap.infra.db import make_async_engine, normalize_async_dsn
from tests.integration.test_feature_search_dedup import _feature, _primary_link

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

_CURSOR_KEY = b"integration-feature-search-plan-equivalence-key-001"
_FENCE: Final = "    OFFSET 0\n"
_BYTE_KEY: Final = 'PARTITION BY dedup_key COLLATE "C"'
_DEFAULT_KEY: Final = "PARTITION BY dedup_key"

#: DB 이름표 → ``CREATE DATABASE``의 locale 절.
_LOCALES: Final[dict[str, str]] = {
    "en_US": "LOCALE_PROVIDER libc LOCALE 'en_US.utf8'",
    "C": "LOCALE_PROVIDER libc LOCALE 'C.utf8'",
    "icu_ko": "LOCALE_PROVIDER icu ICU_LOCALE 'ko-KR' LOCALE 'en_US.utf8'",
}

_JUNG = ("11140", "서울특별시", "중구")
_HAEUNDAE = ("26350", "부산광역시", "해운대구")
_M = 0.000009

#: 접기 키가 같거나(공백·대소문자·끝 괄호) 정렬 규칙에 따라 순서가 갈리는 이름들.
_NAMES: Final[tuple[str, ...]] = (
    "가람카페",
    "가람 카페",
    "가람카페(본점)",
    "가람-카페",
    "가람카페 a-b",
    "가람카페 ab",
    "가람카페 B",
    "가람카페 AB",
    "가람 카페 별관",
    "나래 가람카페",
    "Garam Cafe",
    "GARAM CAFE",
    "garam-cafe",
    "가람카페 (Garam Cafe)",
)

_SEOUL_BOX = (126.95, 37.54, 127.05, 37.58)

#: (검색어, 나머지 인자). 분류 필터의 값은 심은 분류다.
_SEARCHES: Final[tuple[tuple[str, dict[str, Any]], ...]] = (
    ("가람카페", {}),
    ("가람 카페", {}),
    ("garam cafe", {}),
    ("카페", {}),
    ("가람카페 AB", {}),
    ("가람별칭", {}),
    ("서울 가람카페", {}),
    ("해운대 카페", {}),
    ("부산 가람 카페", {}),
    ("가람카페", {"bbox": _SEOUL_BOX}),
    ("가람카페", {"categories": ["01000000"]}),
    ("가람카페", {"kinds": ["place"]}),
    ("가람카페", {"kinds": ["event"]}),
    ("가람카페", {"attributes": ["pet_friendly"]}),
    ("서울 가람카페", {"attributes": ["pet_friendly"], "kinds": ["place"]}),
)


def _without_speedups(sql: str) -> str:
    """울타리 셋과 바이트 비교 여섯만 걷어 낸 SQL. 수가 다르면 이 시험이 볼 것이 바뀐 것이다."""
    assert sql.count(_FENCE) == 3
    assert sql.count(_BYTE_KEY) == sql.count(_DEFAULT_KEY) == 6
    return sql.replace(_FENCE, "").replace(_BYTE_KEY, _DEFAULT_KEY)


def _use_reference_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_FEATURE_SEARCH_BY_SCORE_SQL", "_FEATURE_SEARCH_SCORE_COUNT_SQL"):
        monkeypatch.setattr(feature_repo, name, _without_speedups(getattr(feature_repo, name)))
    monkeypatch.setattr(
        feature_repo,
        "_FEATURE_SEARCH_REGION_SQL",
        {
            key: (_without_speedups(page), _without_speedups(count))
            for key, (page, count) in feature_repo._FEATURE_SEARCH_REGION_SQL.items()
        },
    )


async def _seed(session: AsyncSession) -> None:
    cafe = next(
        code
        for code in reversed(search_query_category_intent("카페"))
        if code.startswith("02") and not code.endswith("000000")
    )
    mois = ("python-mois-api", "mois_license_features_bulk")
    mcst = ("python-mcst-api", "mcst_pet_friendly_culture_facilities_csv")
    places = itertools.product(
        ((_JUNG, 126.9900, 37.5600), (_HAEUNDAE, 129.1600, 35.1600)), enumerate(_NAMES)
    )
    for number, ((region, lon, lat), (index, name)) in enumerate(places):
        # 80 m 간격이라 같은 키는 이웃으로 이어져 접히고, 열한 번째부터는 5 km 떨어져 따로 남는다.
        far = 0.05 if index >= 10 else 0.0
        for copy, (category, provider) in enumerate(((cafe, mois), ("01000000", mcst))):
            await _feature(
                session,
                f"plan-eq-{number}-{copy}",
                name=name,
                category=category,
                region=region,
                lon=lon + far,
                lat=lat + (index * 80 + copy * 30) * _M,
                provider=provider,
            )
    await _feature(
        session, "plan-eq-event", name="가람카페", category="01090000",
        region=_JUNG, lon=126.99, lat=37.56, kind="event",
    )
    alias_target = await _feature(
        session, "plan-eq-alias", name="다솜 문화마당", category="01040100",
        region=_JUNG, lon=126.98, lat=37.55,
    )
    await _primary_link(session, alias_target, "plan-eq-alias", mois)
    await session.execute(
        text(
            "INSERT INTO feature.feature_search_aliases (alias, canonical_name) "
            "VALUES ('가람별칭', '다솜 문화마당')"
        )
    )
    await session.execute(
        text(
            "INSERT INTO feature.dataset_place_attributes "
            "(provider_dataset_id, source_entity_type, attribute_code) "
            "SELECT provider_dataset_id, 'place', 'pet_friendly' "
            "FROM provider_sync.provider_datasets "
            "WHERE provider = :provider AND dataset_key = :dataset_key "
            "ON CONFLICT DO NOTHING"
        ),
        {"provider": mcst[0], "dataset_key": mcst[1]},
    )


@pytest.fixture(scope="module")
async def locale_engines(
    pg_container: Any, migrated_engine: AsyncEngine
) -> AsyncIterator[dict[str, AsyncEngine]]:
    """migration을 마친 DB를 정렬 규칙이 다른 새 DB 셋에 옮기고 같은 자료를 심는다."""
    source = pg_container.dbname
    user = pg_container.username
    admin_dsn = normalize_async_dsn(pg_container.get_connection_url())
    engines: dict[str, AsyncEngine] = {}
    databases: list[str] = []
    try:
        for label, locale in _LOCALES.items():
            database = f"search_plan_{label.lower()}_{uuid4().hex}"
            async with migrated_engine.connect() as connection:
                autocommit = await connection.execution_options(isolation_level="AUTOCOMMIT")
                await autocommit.execute(
                    text(f'CREATE DATABASE "{database}" TEMPLATE template0 {locale}')
                )
                databases.append(database)
                await autocommit.execute(
                    text(f'ALTER DATABASE "{database}" SET search_path = public, x_extension')
                )
            code, output = pg_container.exec(
                [
                    "bash",
                    "-o",
                    "pipefail",
                    "-c",
                    f"pg_dump -U {user} {source} | psql -q -v ON_ERROR_STOP=1 -U {user} {database}",
                ]
            )
            assert code == 0, output[-2000:]
            engine = make_async_engine(
                make_url(admin_dsn).set(database=database).render_as_string(hide_password=False)
            )
            engines[label] = engine
            async with AsyncSession(engine) as session, session.begin():
                await _seed(session)
            async with engine.connect() as connection:
                await connection.execute(text("ANALYZE"))
                await connection.commit()
        yield engines
    finally:
        for engine in engines.values():
            await engine.dispose()
        async with migrated_engine.connect() as connection:
            autocommit = await connection.execution_options(isolation_level="AUTOCOMMIT")
            for database in databases:
                await autocommit.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))


async def _walk(engine: AsyncEngine, q: str, *, page_size: int, **kwargs: Any) -> list[Any]:
    """모든 쪽을 cursor로 걸어 (항목 전체, 점수, 쪽 경계, 건수)를 모은다."""
    walked: list[Any] = []
    cursor: str | None = None
    async with AsyncSession(engine) as session:
        for _ in range(200):
            page = await feature_repo.search_features(
                session,
                q=q,
                page_size=page_size,
                cursor=cursor,
                include_total=True,
                cursor_signing_key=_CURSOR_KEY,
                **kwargs,
            )
            walked.append((page.items, page.next_cursor, page.total_count))
            cursor = page.next_cursor
            if cursor is None:
                return walked
    raise AssertionError("검색 쪽이 끝나지 않는다")


async def test_the_databases_really_sort_text_differently(
    locale_engines: dict[str, AsyncEngine],
) -> None:
    """언어 규칙 둘(glibc·ICU)의 기본 정렬이 바이트 순서와 다르다. 같다면 비교가 헛돈다."""
    orders = {}
    for label, engine in locale_engines.items():
        async with engine.connect() as connection:
            orders[label] = tuple(
                (
                    await connection.execute(
                        text(
                            "SELECT v FROM unnest(ARRAY['a-b', 'ab', 'B', 'a', '가']) AS t(v) "
                            "ORDER BY v"
                        )
                    )
                ).scalars()
            )
    assert orders["C"] == ("B", "a", "a-b", "ab", "가")
    assert orders["en_US"] != orders["C"]
    assert orders["icu_ko"] != orders["C"]


@pytest.mark.parametrize("label", list(_LOCALES))
async def test_results_match_the_sql_without_the_speedups(
    locale_engines: dict[str, AsyncEngine], monkeypatch: pytest.MonkeyPatch, label: str
) -> None:
    engine = locale_engines[label]
    now = [await _walk(engine, q, page_size=3, **kwargs) for q, kwargs in _SEARCHES]
    _use_reference_sql(monkeypatch)
    before = [await _walk(engine, q, page_size=3, **kwargs) for q, kwargs in _SEARCHES]
    for search, new_pages, old_pages in zip(_SEARCHES, now, before, strict=True):
        assert new_pages == old_pages, search
        # 빈 결과끼리의 같음은 증거가 아니다. 건수는 걸은 항목 수와 같다.
        items = [item for page_items, _cursor, _total in new_pages for item in page_items]
        assert items, search
        assert {total for _items, _cursor, total in new_pages} == {len(items)}, search
    assert len(now[0]) > 1, "첫 검색은 여러 쪽이어야 cursor를 본다"


async def test_visible_order_does_not_depend_on_the_database_locale(
    locale_engines: dict[str, AsyncEngine],
) -> None:
    for q, kwargs in _SEARCHES:
        orders = {
            label: [
                (item.feature_id, item.score)
                for page_items, _cursor, _total in await _walk(engine, q, page_size=50, **kwargs)
                for item in page_items
            ]
            for label, engine in locale_engines.items()
        }
        assert orders["C"] == orders["en_US"] == orders["icu_ko"], (q, kwargs)


async def test_same_name_rows_are_collapsed_in_every_locale(
    locale_engines: dict[str, AsyncEngine],
) -> None:
    """심은 자료가 실제로 접힌다 — 접기가 비면 정렬 규칙 비교가 헛돈다."""
    for engine in locale_engines.values():
        async with AsyncSession(engine) as session:
            stored = await session.scalar(
                text(
                    "SELECT count(*) FROM feature.features "
                    "WHERE name IN ('가람카페', '가람 카페', '가람카페(본점)') AND kind = 'place'"
                )
            )
        pages = await _walk(engine, "가람카페", page_size=50, kinds=["place"])
        shown = [
            item
            for page_items, _cursor, _total in pages
            for item in page_items
            if item.name in ("가람카페", "가람 카페", "가람카페(본점)")
        ]
        assert stored == 12
        assert len(shown) == 2, [item.name for item in shown]
