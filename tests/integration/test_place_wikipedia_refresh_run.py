"""위키백과 보조 안내 run 전체(ADR-131) — 실제 PostGIS + Dagster runtime 로그인 + MockTransport.

``run_wikipedia_refresh``를 실제 ``AsyncKorTravelMapClient``(Dagster runtime 롤
``ktm_feature_service`` — 운영과 같은 권한)로 돌려, HTTP 쪽 결정이 DB에 어떻게 남는지 본다:

- 첫 run: 정확 일치 판정 → 신선도 단계가 도입부를 받아 싣는다 → 공개 읽기가 낸다.
- 일시 오류: HTTP 200 ``error`` 본문(geosearch·판 확인)은 판정·요약을 지우지 않는다.
- 두 번 관측: 같은 입력에서 후보가 사라진 관측 한 번은 표시만, 두 번째에 내린다.
- 신선도: 삭제 → 요약 제거·재판정 요청, 묵은 넘겨주기 → 같음, 받는 사이 새 판 → 옛 요약 유지,
  묵은 새 판 → 새 요약.

시험마다 연결 하나의 바깥 transaction 안에서 돈다 — seed는 소유자 롤로, run·읽기는
``SET LOCAL SESSION AUTHORIZATION 'ktm_feature_service'``(Dagster runtime 롤, 운영 권한)
뒤에 한다. client의 session은 그 연결에 savepoint로 붙어
(``join_transaction_mode="create_savepoint"``) run의 짧은 transaction마다 commit해도
바깥으로 새지 않고, 끝에 바깥 transaction을 되돌린다 — 공유 DB에 장소를 남기지
않는다(남기면 서울 근처 bbox·근처 검색 시험이 그 장소를 본다). client 감싸개는
판정·신선도 대상을 이 시험의 장소로 좁힌다(기록·읽기는 실제 repo 그대로).
"""

from __future__ import annotations

import copy
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from kortravelmap.dagster.wikipedia import WikipediaRunResult, run_wikipedia_refresh
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.dto import KST
from kortravelmap.infra.wikipedia_repo import (
    WikipediaMatchedArticle,
    WikipediaScopePlace,
    apply_wikipedia_freshness,
    read_wikipedia_supplement,
    record_wikipedia_match,
)
from kortravelmap.settings import KorTravelMapSettings
from tests.integration.test_place_wikipedia_matches import (
    match_row,
    match_write,
    seed_place,
    summary_update,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

_FIXTURES = (
    Path(__file__).resolve().parents[2]
    / "packages"
    / "kor-travel-map-dagster"
    / "tests"
    / "fixtures"
    / "wikipedia"
)
_NOW = datetime(2026, 11, 30, 18, 0, tzinfo=KST)
_LON, _LAT = 126.97530833333, 37.559972222222


def _fixture(name: str) -> Any:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


class _Scoped:
    """실제 client를 감싸 판정·신선도 대상만 이 시험의 장소로 좁힌다(나머지는 그대로 위임)."""

    def __init__(
        self, inner: AsyncKorTravelMapClient, feature_ids: set[str], decide_ids: set[str]
    ) -> None:
        self._inner = inner
        self._ids = feature_ids
        self._decide_ids = decide_ids

    async def list_wikipedia_scope_places(self) -> list[WikipediaScopePlace]:
        places = await self._inner.list_wikipedia_scope_places()
        return [place for place in places if place.feature_id in self._decide_ids]

    async def list_wikipedia_matched_articles(self) -> list[WikipediaMatchedArticle]:
        articles = await self._inner.list_wikipedia_matched_articles()
        return [article for article in articles if article.feature_id in self._ids]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


async def _no_sleep(_: float) -> None:
    return None


@asynccontextmanager
async def _rolled_back(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """연결 하나의 바깥 transaction — 끝에 되돌린다(공유 DB에 아무것도 남기지 않는다)."""
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()


def _session(connection: AsyncConnection) -> AsyncSession:
    return AsyncSession(
        bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )


async def _as_runtime(connection: AsyncConnection) -> None:
    """이 transaction의 나머지를 Dagster runtime 롤(운영과 같은 권한)로 돈다."""
    await connection.execute(text("SET LOCAL SESSION AUTHORIZATION 'ktm_feature_service'"))


def _client(connection: AsyncConnection, engine: AsyncEngine) -> AsyncKorTravelMapClient:
    client = AsyncKorTravelMapClient(engine)
    # 실제 client 메서드 그대로 — session만 바깥 transaction의 savepoint로 붙인다.
    client._session_factory = async_sessionmaker(  # type: ignore[assignment]
        bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
    )
    return client


async def _run(
    client: AsyncKorTravelMapClient,
    feature_ids: set[str],
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    decide: bool = True,
) -> WikipediaRunResult:
    scoped = _Scoped(client, feature_ids, feature_ids if decide else set())
    return await run_wikipedia_refresh(
        scoped,  # type: ignore[arg-type]
        KorTravelMapSettings(wikipedia_request_interval_seconds=0.2),
        transport=httpx.MockTransport(handler),
        sleep=_no_sleep,
        clock=lambda: 0.0,
        now=lambda: _NOW,
    )


def _kind(request: httpx.Request) -> str:
    if request.url.host == "www.wikidata.org":
        return "wbgetentities"
    if request.url.params.get("list") == "geosearch":
        return "geosearch"
    return str(request.url.params.get("prop"))


def _sungnyemun(
    *, geosearch: httpx.Response | None = None, revisions: httpx.Response | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    """숭례문 실제 응답 fixture. ``geosearch``·``revisions``를 넘기면 그 응답으로 바꾼다."""

    def handler(request: httpx.Request) -> httpx.Response:
        kind = _kind(request)
        if kind == "wbgetentities":
            return httpx.Response(200, json=_fixture("wbgetentities_sungnyemun.json"))
        if kind == "geosearch":
            return geosearch or httpx.Response(200, json=_fixture("geosearch_sungnyemun.json"))
        if kind == "info|revisions":
            return revisions or httpx.Response(200, json=_fixture("revisions_sungnyemun.json"))
        if kind == "extracts":
            return httpx.Response(200, json=_fixture("extracts_sungnyemun.json"))
        raise AssertionError(f"예상하지 않은 요청: {request.url}")

    return handler


async def _row_and_read(connection: AsyncConnection, feature_id: str) -> tuple[Any, Any]:
    async with _session(connection) as session, session.begin():
        return (
            await match_row(session, feature_id),
            await read_wikipedia_supplement(session, feature_id),
        )


async def test_run_matches_survives_error_bodies_and_demotes_only_twice(
    migrated_engine: AsyncEngine,
) -> None:
    async with _rolled_back(migrated_engine) as connection:
        async with _session(connection) as session, session.begin():
            feature_id = await seed_place(
                session, "run-sungnyemun", name="숭례문", lon=_LON, lat=_LAT
            )
        await _as_runtime(connection)
        client = _client(connection, migrated_engine)
        ids = {feature_id}

        # 1) 첫 run — 정확 일치 판정, 신선도 단계가 도입부를 싣는다.
        first = await _run(client, ids, _sungnyemun())
        assert (first.matched, first.summaries_set, first.failed) == (1, 1, 0)
        row, read = await _row_and_read(connection, feature_id)
        assert row is not None
        assert (row["state"], row["match_method"], row["wikidata_qid"]) == (
            "matched",
            "exact_name",
            "Q465345",
        )
        assert row["revision_id"] == 42513622
        assert read is not None
        assert read.supplement.attribution == (
            "위키백과 '숭례문' 문서 도입부 발췌(평문) · CC BY-SA 4.0"
        )

        # 2) 일시 오류 — HTTP 200 error 본문은 "후보 0건"·"삭제"로 읽지 않는다. 저장값 그대로.
        await connection.execute(
            text(
                "UPDATE feature.place_wikipedia_matches SET recheck_requested = true "
                "WHERE feature_id = CAST(:id AS uuid)"
            ),
            {"id": feature_id},
        )
        error = {"error": {"code": "internal_api_error_DBQueryError", "info": "시험"}}
        second = await _run(
            client,
            ids,
            _sungnyemun(
                geosearch=httpx.Response(200, json=error),
                revisions=httpx.Response(200, json=error),
            ),
        )
        assert second.failed == 2
        row, read = await _row_and_read(connection, feature_id)
        assert row is not None
        assert read is not None
        assert (row["state"], row["has_summary"], row["recheck_requested"]) == (
            "matched",
            True,
            True,
        )

        # 3) 후보가 사라진 관측 한 번은 표시만(두 번 관측 규칙) — 공개 요약은 그대로.
        empty = httpx.Response(200, json={"batchcomplete": "", "query": {"geosearch": []}})
        third = await _run(client, ids, _sungnyemun(geosearch=empty))
        assert third.demotion_pending == 1
        row, read = await _row_and_read(connection, feature_id)
        assert row is not None
        assert read is not None
        assert row["state"] == "matched"
        assert row["demotion_observed_at"] is not None

        # 4) 두 번째 연속 관측에 내린다.
        empty_again = httpx.Response(
            200, json={"batchcomplete": "", "query": {"geosearch": []}}
        )
        fourth = await _run(client, ids, _sungnyemun(geosearch=empty_again))
        assert fourth.unmatched == 1
        row, read = await _row_and_read(connection, feature_id)
        assert row is not None
        assert read is None
        assert (row["state"], row["reason"], row["has_summary"]) == (
            "unmatched",
            "no_candidate",
            False,
        )


def _page(title: str, *, revid: int, timestamp: str, redirect: bool = False) -> dict[str, Any]:
    page: dict[str, Any] = {
        "pageid": abs(hash(title)) % 1_000_000 + 1,
        "ns": 0,
        "title": title,
        "lastrevid": revid,
        "fullurl": "https://ko.wikipedia.org/wiki/x",
        "revisions": [{"revid": revid, "timestamp": timestamp}],
    }
    if redirect:
        page["redirect"] = True
    return page


async def test_freshness_deletion_redirect_and_revision_races_on_real_rows(
    migrated_engine: AsyncEngine,
) -> None:
    async with _rolled_back(migrated_engine) as connection:
        await _freshness_scenario(connection, migrated_engine)


async def _freshness_scenario(connection: AsyncConnection, engine: AsyncEngine) -> None:
    titles = {
        "deleted": "흥인지문위키런",
        "redirected": "돈의문위키런",
        "racing": "광희문위키런",
        "updated": "창의문위키런",
    }
    feature_ids: dict[str, str] = {}
    async with _session(connection) as session, session.begin():
        for index, (label, title) in enumerate(titles.items()):
            name = f"{title} 장소"
            qid = f"Q9300{index + 1}"
            feature_id = await seed_place(session, f"run-fresh-{label}", name=name)
            assert await record_wikipedia_match(
                session, match_write(feature_id, place_name=name, qid=qid, title=title)
            ) == "recorded"
            assert await apply_wikipedia_freshness(
                session, summary_update(feature_id, qid=qid, title=title, revision=100)
            )
            feature_ids[label] = feature_id

    calls: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        kind = _kind(request)
        if kind == "extracts":
            title = request.url.params["titles"]
            extract = copy.deepcopy(_fixture("extracts_sungnyemun.json"))
            for page in extract["query"]["pages"].values():
                page["title"] = title
                page["extract"] = f"{title}은 새 판의 도입부다."
            return httpx.Response(200, json=extract)
        assert kind == "info|revisions", request.url
        pages: list[dict[str, Any]] = []
        for title in request.url.params["titles"].split("|"):
            calls[title] = calls.get(title, 0) + 1
            if title == titles["deleted"]:
                pages.append({"title": title, "missing": True})
            elif title == titles["redirected"]:
                pages.append(
                    _page(title, revid=150, timestamp="2026-11-01T00:00:00Z", redirect=True)
                )
            elif title == titles["racing"]:
                revid = 101 if calls[title] == 1 else 102  # 받는 사이 새 판
                pages.append(_page(title, revid=revid, timestamp="2026-11-01T00:00:00Z"))
            else:
                pages.append(_page(title, revid=101, timestamp="2026-11-01T00:00:00Z"))
        return httpx.Response(200, json={"batchcomplete": True, "query": {"pages": pages}})

    # 판정은 건너뛰고(이 시험은 신선도만 본다) 매칭된 네 행의 신선도만 확인한다.
    await _as_runtime(connection)
    result = await _run(
        _client(connection, engine), set(feature_ids.values()), handler, decide=False
    )

    assert result.summaries_cleared == 2
    assert result.changed_during_fetch == 1
    assert result.summaries_set == 1
    async with _session(connection) as session, session.begin():
        rows = {label: await match_row(session, fid) for label, fid in feature_ids.items()}
        updated = await read_wikipedia_supplement(session, feature_ids["updated"])
    for label in ("deleted", "redirected"):
        row = rows[label]
        assert row is not None
        assert (row["state"], row["has_summary"], row["recheck_requested"]) == (
            "matched",
            False,
            True,
        )
    assert rows["deleted"]["evidence"]["article_gone"]["reason"] == "missing"  # type: ignore[index]
    assert rows["redirected"]["evidence"]["article_gone"]["reason"] == "redirect"  # type: ignore[index]
    racing = rows["racing"]
    assert racing is not None
    assert (racing["revision_id"], racing["has_summary"]) == (100, True)  # 옛 판 유지
    assert updated is not None
    assert updated.supplement.revision_id == 101
    assert updated.supplement.description == "창의문위키런은 새 판의 도입부다."
