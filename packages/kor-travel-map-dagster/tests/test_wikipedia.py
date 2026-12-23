"""위키백과 보조 안내 job(ADR-131) — Wikipedia-API + MediaWiki/Wikidata를 MockTransport로.

실호출 없음. ``fixtures/wikipedia/``의 ``geosearch``·``wbgetentities``·``extracts``는 설계 중 공개
API에서 소량(2026-11-29) 받은 실제 응답이다(wbgetentities는 P31·P625·P14061 claim만 남겼다).
``revisions_sungnyemun.json``은 같은 날 받은 ``prop=info`` 실제 응답(pageid·lastrevid·fullurl)을
``formatversion=2``·``prop=info|revisions`` 모양으로 옮긴 것이다 — 판 시각은 ``touched`` 직전으로
둔 시험값이다.

여기서는 DB 없이 가짜 client로 **HTTP 쪽 결정**(오류 본문·대기·재시도·신선도 분류·닫기)을 본다.
기록 규칙(차단·두 번 관측·QID 충돌)은 실제 DB 시험
``tests/integration/test_place_wikipedia_*``가 본다.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from dagster import DefaultScheduleStatus, Failure
from kortravelmap.core.wikipedia_match import WIKIPEDIA_MATCH_RULE_VERSION
from kortravelmap.dto import KST
from kortravelmap.infra.wikipedia_repo import (
    WikipediaFreshnessUpdate,
    WikipediaMatchedArticle,
    WikipediaMatchWrite,
    WikipediaScopePlace,
)
from kortravelmap.providers.wikipedia import (
    WikimediaSchemaDriftError,
    WikipediaPlace,
    place_fingerprint,
)
from kortravelmap.settings import KorTravelMapSettings
from pydantic import ValidationError

from kortravelmap.dagster.definitions import defs
from kortravelmap.dagster.wikipedia import (
    PLACE_WIKIPEDIA_JOB_NAME,
    PLACE_WIKIPEDIA_SCHEDULE_NAME,
    WIKIPEDIA_POOL,
    _WikimediaUpstream,
    check_library_response,
    refresh_place_wikipedia_supplements_op,
    run_wikipedia_refresh,
    select_places,
)

_FIXTURES = Path(__file__).parent / "fixtures" / "wikipedia"
_NOW = datetime(2026, 11, 30, 18, 0, tzinfo=KST)
_LON, _LAT = 126.97530833333, 37.559972222222
_QID = "Q465345"
_TITLE = "숭례문"
_REV = 42513622


def _fixture(name: str) -> Any:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


def _scope_place(
    feature_id: str = "00000000-0000-0000-0000-000000000001",
    *,
    name: str = "숭례문",
    lon: float | None = _LON,
    lat: float | None = _LAT,
    has_description: bool = False,
    state: str | None = None,
    decided_at: datetime | None = None,
    qid: str | None = None,
    revision_id: int | None = None,
    fingerprint: str | None = None,
    rule_version: str | None = None,
    demotion_observed_at: datetime | None = None,
    recheck_requested: bool = False,
) -> WikipediaScopePlace:
    return WikipediaScopePlace(
        feature_id=feature_id,
        name=name,
        lon=lon,
        lat=lat,
        address_text="서울특별시 중구 세종대로 40",
        heritage_key=None,
        has_description=has_description,
        state=state,
        reason=None,
        place_fingerprint=fingerprint,
        rule_version=rule_version,
        decided_at=decided_at,
        wikidata_qid=qid,
        revision_id=revision_id,
        demotion_observed_at=demotion_observed_at,
        recheck_requested=recheck_requested,
    )


def _fingerprint(place: WikipediaScopePlace) -> str:
    return place_fingerprint(
        WikipediaPlace(
            feature_id=place.feature_id,
            name=place.name,
            lon=place.lon,
            lat=place.lat,
            address_text=place.address_text,
            heritage_key=place.heritage_key,
        )
    )


class _FakeClient:
    """DB 대신 — 판정 기록·신선도 기록을 남긴다. ``matched`` 기록은 신선도 대상이 된다."""

    def __init__(
        self,
        places: list[WikipediaScopePlace],
        *,
        articles: list[WikipediaMatchedArticle] | None = None,
    ) -> None:
        self.places = places
        self.articles = list(articles or [])
        self.writes: list[WikipediaMatchWrite] = []
        self.updates: list[WikipediaFreshnessUpdate] = []
        self.purged = 0
        self.pruned = 0

    async def purge_wikipedia_matches(self) -> int:
        self.purged += 1
        return 7

    async def prune_wikipedia_matches(self) -> int:
        self.pruned += 1
        return 0

    async def list_wikipedia_scope_places(self) -> list[WikipediaScopePlace]:
        return self.places

    async def record_wikipedia_match(self, write: WikipediaMatchWrite) -> str:
        self.writes.append(write)
        if write.state == "matched" and write.wikidata_qid and write.article_title:
            self.articles.append(
                WikipediaMatchedArticle(
                    feature_id=write.feature_id,
                    wikidata_qid=write.wikidata_qid,
                    article_title=write.article_title,
                    revision_id=None,
                )
            )
        return "recorded"

    async def list_wikipedia_matched_articles(self) -> list[WikipediaMatchedArticle]:
        return self.articles

    async def apply_wikipedia_freshness(self, update: WikipediaFreshnessUpdate) -> bool:
        self.updates.append(update)
        return True


Handler = Callable[[httpx.Request], httpx.Response]


def _revisions(
    *,
    revid: int = _REV,
    timestamp: str = "2026-11-03T01:36:05Z",
    missing: bool = False,
    redirect: bool = False,
) -> dict[str, Any]:
    if missing:
        return {"batchcomplete": True, "query": {"pages": [{"title": _TITLE, "missing": True}]}}
    payload = copy.deepcopy(_fixture("revisions_sungnyemun.json"))
    page = payload["query"]["pages"][0]
    page["lastrevid"] = revid
    page["revisions"][0]["revid"] = revid
    page["revisions"][0]["timestamp"] = timestamp
    if redirect:
        page["redirect"] = True
    return payload


class _Wikimedia:
    """ko.wikipedia·Wikidata MockTransport — 받은 요청을 남기고 종류별 응답을 바꿔 끼운다."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.queued: dict[str, list[httpx.Response]] = {}

    def queue(self, kind: str, *responses: httpx.Response) -> None:
        self.queued.setdefault(kind, []).extend(responses)

    @staticmethod
    def kind_of(request: httpx.Request) -> str:
        params = request.url.params
        if request.url.host == "www.wikidata.org":
            return "wbgetentities"
        if params.get("list") == "geosearch":
            return "geosearch"
        return str(params.get("prop"))

    def kinds(self) -> list[str]:
        return [self.kind_of(request) for request in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        kind = self.kind_of(request)
        params = request.url.params
        if self.queued.get(kind):
            return self.queued[kind].pop(0)
        if kind == "wbgetentities":
            assert params["sites"] == "kowiki"
            assert params["maxlag"] == "5"
            return httpx.Response(200, json=_fixture("wbgetentities_sungnyemun.json"))
        assert request.url.host == "ko.wikipedia.org"
        assert params["maxlag"] == "5"
        if kind == "geosearch":
            return httpx.Response(200, json=_fixture("geosearch_sungnyemun.json"))
        if kind == "info|revisions":
            assert params["formatversion"] == "2"
            assert params["rvprop"] == "ids|timestamp"
            assert "redirects" not in params  # 넘겨주기는 따라가지 않는다
            return httpx.Response(200, json=_revisions())
        if kind == "extracts":
            assert params["exintro"] == "1"
            assert params["explaintext"] == "1"
            return httpx.Response(200, json=_fixture("extracts_sungnyemun.json"))
        raise AssertionError(f"예상하지 않은 요청: {request.url}")


class _Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _settings(**overrides: Any) -> KorTravelMapSettings:
    return KorTravelMapSettings(wikipedia_request_interval_seconds=0.2, **overrides)


async def _run(
    client: _FakeClient,
    wikimedia: Handler,
    *,
    sleeps: _Sleeps | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    **settings: Any,
) -> Any:
    return await run_wikipedia_refresh(
        client,  # type: ignore[arg-type]
        _settings(**settings),
        transport=transport or httpx.MockTransport(wikimedia),
        sleep=sleeps or _Sleeps(),
        clock=lambda: 0.0,
        now=lambda: _NOW,
    )


def _error_body(code: str, **extra: Any) -> dict[str, Any]:
    return {"error": {"code": code, "info": "시험", **extra}, "servedby": "mw-api"}


def _matched_article(revision_id: int | None = _REV) -> WikipediaMatchedArticle:
    return WikipediaMatchedArticle(
        feature_id="00000000-0000-0000-0000-000000000009",
        wikidata_qid=_QID,
        article_title=_TITLE,
        revision_id=revision_id,
    )


async def test_first_run_matches_exactly_then_fresh_check_stores_verbatim_excerpt() -> None:
    wikimedia = _Wikimedia()
    client = _FakeClient([_scope_place()])

    result = await _run(client, wikimedia)

    (write,) = client.writes
    assert write.state == "matched"
    assert write.reason == "exact_name"
    assert write.match_method == "exact_name"
    assert write.wikidata_qid == _QID
    assert write.article_title == _TITLE
    assert write.place_name == "숭례문"
    assert write.rule_version == WIKIPEDIA_MATCH_RULE_VERSION
    assert write.evidence["candidate_count"] == 50
    (update,) = client.updates
    assert update.action == "set"
    supplement = update.summary
    assert supplement is not None
    assert supplement.description.startswith("숭례문(崇禮門)은 대한민국의 서울특별시에")
    assert supplement.source_url == "https://ko.wikipedia.org/wiki/%EC%88%AD%EB%A1%80%EB%AC%B8"
    assert supplement.revision_url == f"https://ko.wikipedia.org/w/index.php?oldid={_REV}"
    assert supplement.revision_timestamp == datetime(2026, 11, 3, 10, 36, 5, tzinfo=KST)
    assert supplement.attribution == "위키백과 '숭례문' 문서 도입부 발췌(평문) · CC BY-SA 4.0"
    assert supplement.retrieved_at == _NOW
    # 판정(geosearch → Wikidata) 다음 신선도(판 확인 → 도입부 → 판 재확인).
    assert wikimedia.kinds() == [
        "geosearch",
        "wbgetentities",
        "info|revisions",
        "extracts",
        "info|revisions",
    ]
    assert wikimedia.requests[1].url.params["titles"] == "숭례문"
    assert result.matched == 1
    assert result.summaries_set == 1
    assert result.requests == 5
    assert client.pruned == 1


async def test_user_agent_is_the_configured_generic_client_name() -> None:
    wikimedia = _Wikimedia()
    client = _FakeClient([_scope_place()])
    default_agent = KorTravelMapSettings().wikipedia_user_agent

    await _run(client, wikimedia)

    assert default_agent.startswith("kor-travel-map/")
    assert "(+https://github.com/digitie/kor-travel-map)" in default_agent
    for request in wikimedia.requests:
        agent = request.headers["User-Agent"]
        assert agent.startswith(default_agent)
        assert "@" not in agent  # 개인 이메일을 싣지 않는다

    custom = _Wikimedia()
    await _run(
        _FakeClient([_scope_place()]), custom, wikipedia_user_agent="ktm-test/1 (+https://x.test)"
    )
    assert all(r.headers["User-Agent"].startswith("ktm-test/1") for r in custom.requests)


def test_user_agent_rejects_email_and_control_characters() -> None:
    with pytest.raises(ValidationError, match="이메일"):
        KorTravelMapSettings(wikipedia_user_agent="ktm/1 (ops@example.com)")
    with pytest.raises(ValidationError, match="제어 문자"):
        KorTravelMapSettings(wikipedia_user_agent="ktm/1 (+https://x.test)\n")


def test_request_interval_floor_is_point_two_seconds() -> None:
    with pytest.raises(ValidationError):
        KorTravelMapSettings(wikipedia_request_interval_seconds=0.1)
    assert KorTravelMapSettings(wikipedia_request_interval_seconds=0.2)


async def test_error_body_in_geosearch_is_a_failure_not_zero_candidates() -> None:
    """High: HTTP 200 ``error`` 본문을 "후보 0건"으로 읽어 판정을 지우지 않는다."""
    wikimedia = _Wikimedia()
    wikimedia.queue(
        "geosearch", httpx.Response(200, json=_error_body("internal_api_error_DBQueryError"))
    )
    stored = _scope_place(
        state="matched",
        qid=_QID,
        revision_id=_REV,
        rule_version=WIKIPEDIA_MATCH_RULE_VERSION,
        decided_at=_NOW - timedelta(days=1),
        recheck_requested=True,
    )
    stored = _scope_place(
        state="matched",
        qid=_QID,
        revision_id=_REV,
        rule_version=WIKIPEDIA_MATCH_RULE_VERSION,
        decided_at=_NOW - timedelta(days=1),
        recheck_requested=True,
        fingerprint=_fingerprint(stored),
    )
    client = _FakeClient([stored], articles=[_matched_article()])

    result = await _run(client, wikimedia)

    assert client.writes == []  # 판정을 기록하지 않았다(unmatched로 덮지 않음)
    assert result.failed == 1
    assert "wbgetentities" not in wikimedia.kinds()
    # 신선도는 따로 돈다 — 같은 판이라 확인 시각만.
    assert [update.action for update in client.updates] == ["touch"]


async def test_geosearch_schema_drift_stops_the_run_instead_of_reading_zero_metres() -> None:
    """라이브러리는 ``dist``가 없으면 거리 0m로 읽는다 — 응답 hook이 먼저 형식 변경으로 막는다."""
    drifted = copy.deepcopy(_fixture("geosearch_sungnyemun.json"))
    for row in drifted["query"]["geosearch"]:
        row["distance"] = row.pop("dist")
    wikimedia = _Wikimedia()
    wikimedia.queue("geosearch", httpx.Response(200, json=drifted))
    places = [_scope_place(f"00000000-0000-0000-0000-{index:012d}") for index in range(1, 4)]
    client = _FakeClient(places)

    with pytest.raises(Failure, match="형식 변경") as caught:
        await _run(client, wikimedia)

    assert client.writes == []  # unmatched로 덮지 않았다
    assert client.updates == []
    assert wikimedia.kinds() == ["geosearch"]  # 다음 장소로 넘어가지 않는다
    metadata = caught.value.metadata
    assert metadata["schema_drift_endpoint"].value == "geosearch"
    assert metadata["schema_drift_missing"].value == "dist"
    assert metadata["schema_drift_unseen_keys"].value == "distance"
    # 공개 식별자(처음 어긋난 문서 제목·feature_id) — 필드 값은 없다.
    assert metadata["schema_drift_identifiers"].value == (
        "subject=숭례문, feature_id=00000000-0000-0000-0000-000000000001"
    )
    assert "28.3" not in str(caught.value)


async def test_decision_drift_still_clears_a_deleted_article() -> None:
    """판정 단계 형식 변경(wbgetentities)이 신선도 확인 — 삭제 문서의 요약을 지우는 유일한 곳 — 을
    건너뛰게 하지 않는다. 판정은 멈추고, 삭제 문서는 지우고, run은 끝에서 실패한다."""
    drifted = copy.deepcopy(_fixture("wbgetentities_sungnyemun.json"))
    for entity in drifted["entities"].values():
        entity["statements"] = entity.pop("claims")
    wikimedia = _Wikimedia()
    wikimedia.queue("wbgetentities", httpx.Response(200, json=drifted))
    wikimedia.queue("info|revisions", httpx.Response(200, json=_revisions(missing=True)))
    places = [_scope_place(f"00000000-0000-0000-0000-{index:012d}") for index in range(1, 4)]
    client = _FakeClient(places, articles=[_matched_article()])

    with pytest.raises(Failure, match="신선도 확인.*끝까지") as caught:
        await _run(client, wikimedia)

    assert client.writes == []  # 판정은 첫 형식 변경에서 멈췄다
    assert [(u.action, u.reason) for u in client.updates] == [("clear", "missing")]
    assert wikimedia.kinds() == ["geosearch", "wbgetentities", "info|revisions"]
    metadata = caught.value.metadata
    assert metadata["schema_drift_endpoint"].value == "wbgetentities"
    assert metadata["schema_drift_identifiers"].value == (
        f"subject={_QID}, feature_id=00000000-0000-0000-0000-000000000001"
    )


async def test_revision_status_drift_stops_freshness() -> None:
    drifted = _revisions()
    del drifted["query"]["pages"][0]["fullurl"]
    wikimedia = _Wikimedia()
    wikimedia.queue("info|revisions", httpx.Response(200, json=drifted))
    client = _FakeClient([], articles=[_matched_article()])

    with pytest.raises(Failure, match="신선도 확인도 멈췄다") as caught:
        await _run(client, wikimedia)

    assert client.updates == []
    assert caught.value.metadata["schema_drift_identifiers"].value == f"subject={_TITLE}"


async def test_extract_that_followed_a_redirect_is_not_loaded_and_is_drift() -> None:
    """라이브러리는 redirects=1을 강제한다 — 판 상태가 두 번 다 "넘겨주기 아님"인데 extracts가
    넘겨주기를 따라갔으면 싣지 않고 형식 변경으로 낸다(넘겨주기 표시를 잃지 않는다)."""
    wikimedia = _Wikimedia()
    wikimedia.queue(
        "info|revisions",
        httpx.Response(200, json=_revisions(revid=_REV + 1)),
        httpx.Response(200, json=_revisions(revid=_REV + 1)),
    )
    wikimedia.queue(
        "extracts", httpx.Response(200, json=_fixture("extracts_followed_redirect.json"))
    )
    client = _FakeClient([], articles=[_matched_article()])

    with pytest.raises(Failure, match="넘겨주기를 따라갔다") as caught:
        await _run(client, wikimedia)

    assert client.updates == []  # 대상 문서의 도입부를 싣지 않았다
    assert caught.value.metadata["schema_drift_missing"].value == "redirect"


async def test_extract_that_followed_a_redirect_made_during_fetch_is_a_race_not_drift() -> None:
    wikimedia = _Wikimedia()
    wikimedia.queue(
        "info|revisions",
        httpx.Response(200, json=_revisions(revid=_REV + 1)),
        httpx.Response(200, json=_revisions(revid=_REV + 1, redirect=True)),  # 받는 사이 넘겨주기
    )
    wikimedia.queue(
        "extracts", httpx.Response(200, json=_fixture("extracts_followed_redirect.json"))
    )
    client = _FakeClient([], articles=[_matched_article()])

    result = await _run(client, wikimedia)

    assert client.updates == []
    assert result.changed_during_fetch == 1


def _library_response(url: str, payload: Any) -> httpx.Response:
    return httpx.Response(200, json=payload, request=httpx.Request("GET", url))


@pytest.mark.parametrize(
    "url",
    [
        "https://ko.wikipedia.org/w/api.php?action=query&prop=info&titles=x",  # 둘 다 아님
        "https://ko.wikipedia.org/w/rest.php/v1/page/x",  # 경로가 바뀜
    ],
)
async def test_library_hook_fails_closed_on_unknown_request_shape(url: str) -> None:
    """라이브러리 요청 모양이 바뀌면 검사를 건너뛰지 않고(fail-open) 형식 변경으로 막는다."""
    with pytest.raises(WikimediaSchemaDriftError) as caught:
        await check_library_response(_library_response(url, {"query": {"pages": {}}}))

    assert caught.value.endpoint == "library"


async def test_library_hook_checks_known_requests() -> None:
    geosearch = "https://ko.wikipedia.org/w/api.php?action=query&list=geosearch&gscoord=1|2"
    await check_library_response(_library_response(geosearch, _fixture("geosearch_empty.json")))
    with pytest.raises(WikimediaSchemaDriftError):
        await check_library_response(_library_response(geosearch, {"query": {}}))


async def test_wbgetentities_schema_drift_stops_the_run() -> None:
    drifted = copy.deepcopy(_fixture("wbgetentities_sungnyemun.json"))
    for entity in drifted["entities"].values():
        entity["statements"] = entity.pop("claims")
    wikimedia = _Wikimedia()
    wikimedia.queue("wbgetentities", httpx.Response(200, json=drifted))
    client = _FakeClient([_scope_place()])

    with pytest.raises(Failure, match="wbgetentities"):
        await _run(client, wikimedia)

    assert client.writes == []


async def test_extracts_schema_drift_stops_the_run_and_keeps_the_stored_summary() -> None:
    drifted = copy.deepcopy(_fixture("extracts_sungnyemun.json"))
    for page in drifted["query"]["pages"].values():
        page["text"] = page.pop("extract")
    wikimedia = _Wikimedia()
    wikimedia.queue("info|revisions", httpx.Response(200, json=_revisions(revid=_REV + 1)))
    wikimedia.queue("extracts", httpx.Response(200, json=drifted))
    client = _FakeClient([], articles=[_matched_article()])

    with pytest.raises(Failure, match="extracts"):
        await _run(client, wikimedia)

    assert client.updates == []  # 빈 도입부로 읽어 요약을 지우지 않는다


async def test_maxlag_body_waits_retry_after_exactly_then_retries() -> None:
    wikimedia = _Wikimedia()
    wikimedia.queue(
        "geosearch",
        httpx.Response(200, json=_error_body("maxlag", lag=3), headers={"Retry-After": "7"}),
        httpx.Response(200, json=_error_body("maxlag", lag=12)),  # 헤더 없음 → lag(12초)
    )
    sleeps = _Sleeps()
    client = _FakeClient([_scope_place()])

    result = await _run(client, wikimedia, sleeps=sleeps)

    assert 7.0 in sleeps.calls
    assert 12.0 in sleeps.calls
    assert wikimedia.kinds()[:3] == ["geosearch", "geosearch", "geosearch"]
    assert result.matched == 1
    assert result.waited_seconds == 19.0


async def test_rate_limit_retry_after_is_honoured_beyond_sixty_seconds() -> None:
    """Robot policy: Retry-After를 60초로 자르지 않는다(Wikidata 직접 호출)."""
    wikimedia = _Wikimedia()
    wikimedia.queue("wbgetentities", httpx.Response(429, headers={"Retry-After": "120"}))
    sleeps = _Sleeps()

    result = await _run(_FakeClient([_scope_place()]), wikimedia, sleeps=sleeps)

    assert 120.0 in sleeps.calls
    assert result.matched == 1


async def test_retry_after_beyond_policy_ceiling_stops_the_run_without_retrying() -> None:
    wikimedia = _Wikimedia()
    wikimedia.queue("geosearch", httpx.Response(429, headers={"Retry-After": "1800"}))
    sleeps = _Sleeps()

    with pytest.raises(Failure, match="1800초 기다리라고"):
        await _run(_FakeClient([_scope_place()]), wikimedia, sleeps=sleeps)

    assert wikimedia.kinds() == ["geosearch"]  # 더 일찍 다시 묻지 않는다
    assert 1800.0 not in sleeps.calls


async def test_sustained_failures_stop_the_run_and_close_both_clients() -> None:
    class _Closing(httpx.MockTransport):
        closed = 0

        async def aclose(self) -> None:
            type(self).closed += 1

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")  # 다시 묻지 않는 오류 — 장소마다 바로 실패

    places = [_scope_place(f"00000000-0000-0000-0000-{index:012d}") for index in range(1, 30)]
    client = _FakeClient(places)
    transport = _Closing(broken)

    with pytest.raises(Failure, match="연속 5번"):
        await _run(client, broken, transport=transport)

    assert client.writes == []
    assert _Closing.closed == 2  # httpx client(async with)와 Wikipedia-API 안쪽 client(finally)


async def test_kill_switch_purges_without_any_request() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"꺼져 있으면 외부 호출이 없어야 한다: {request.url}")

    client = _FakeClient([_scope_place()])

    result = await _run(client, refuse, wikipedia_enabled=False)

    assert result.enabled is False
    assert result.purged == 7
    assert client.purged == 1
    assert client.writes == []


async def test_place_without_coordinate_is_recorded_unmatched_without_request() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"좌표 없는 장소는 호출하지 않는다: {request.url}")

    client = _FakeClient([_scope_place(lon=None, lat=None)])

    await _run(client, refuse)

    (write,) = client.writes
    assert write.state == "unmatched"
    assert write.reason == "no_coordinate"


async def test_freshness_same_revision_only_touches() -> None:
    wikimedia = _Wikimedia()
    client = _FakeClient([], articles=[_matched_article()])

    result = await _run(client, wikimedia)

    assert wikimedia.kinds() == ["info|revisions"]
    assert [update.action for update in client.updates] == ["touch"]
    assert result.summaries_unchanged == 1


async def test_freshness_skips_revisions_younger_than_settle_window() -> None:
    """M-5: 48시간이 안 된 판은 받지 않는다(반달리즘 회피) — 기존 요약 유지."""
    wikimedia = _Wikimedia()
    young = (_NOW - timedelta(hours=5)).astimezone(KST).isoformat()
    wikimedia.queue(
        "info|revisions", httpx.Response(200, json=_revisions(revid=_REV + 1, timestamp=young))
    )
    client = _FakeClient([], articles=[_matched_article()])

    result = await _run(client, wikimedia)

    assert wikimedia.kinds() == ["info|revisions"]
    assert client.updates == []
    assert result.revisions_unsettled == 1


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (_revisions(missing=True), [("clear", "missing")]),
        (_revisions(redirect=True), [("clear", "redirect")]),
        (_revisions(redirect=True, timestamp="2026-11-30T08:00:00Z"), []),
    ],
)
async def test_freshness_deletion_and_settled_redirect_clear_summary(
    payload: dict[str, Any], expected: list[tuple[str, str]]
) -> None:
    wikimedia = _Wikimedia()
    wikimedia.queue("info|revisions", httpx.Response(200, json=payload))
    client = _FakeClient([], articles=[_matched_article()])

    await _run(client, wikimedia)

    assert [(update.action, update.reason) for update in client.updates] == expected
    assert "extracts" not in wikimedia.kinds()


async def test_freshness_revision_changed_during_fetch_is_not_stored() -> None:
    wikimedia = _Wikimedia()
    wikimedia.queue(
        "info|revisions",
        httpx.Response(200, json=_revisions(revid=_REV + 1)),
        httpx.Response(200, json=_revisions(revid=_REV + 2)),  # 받는 사이 새 판
    )
    client = _FakeClient([], articles=[_matched_article()])

    result = await _run(client, wikimedia)

    assert wikimedia.kinds() == ["info|revisions", "extracts", "info|revisions"]
    assert client.updates == []
    assert result.changed_during_fetch == 1


async def test_freshness_empty_intro_is_reported_not_set() -> None:
    wikimedia = _Wikimedia()
    wikimedia.queue(
        "info|revisions",
        httpx.Response(200, json=_revisions(revid=_REV + 1)),
        httpx.Response(200, json=_revisions(revid=_REV + 1)),
    )
    empty = copy.deepcopy(_fixture("extracts_sungnyemun.json"))
    for page in empty["query"]["pages"].values():
        page["extract"] = "\n\n"
    wikimedia.queue("extracts", httpx.Response(200, json=empty))
    client = _FakeClient([], articles=[_matched_article()])

    result = await _run(client, wikimedia)

    assert [update.action for update in client.updates] == ["empty_intro"]
    assert result.empty_intro == 1


async def test_freshness_error_body_does_not_clear_anything() -> None:
    """일시 오류(HTTP 200 ``error`` 본문)는 삭제·넘겨주기로 읽지 않는다 — 저장값 그대로."""
    wikimedia = _Wikimedia()
    wikimedia.queue("info|revisions", httpx.Response(200, json=_error_body("readonly")))
    client = _FakeClient([], articles=[_matched_article()])

    result = await _run(client, wikimedia)

    assert client.updates == []
    assert result.failed == 1


async def test_freshness_batches_fifty_titles_per_request() -> None:
    wikimedia = _Wikimedia()

    def respond(request: httpx.Request) -> httpx.Response:
        wikimedia.requests.append(request)
        titles = request.url.params["titles"].split("|")
        pages = [
            {
                "title": title,
                "pageid": index + 1,
                "lastrevid": 5,
                "fullurl": "https://ko.wikipedia.org/wiki/x",
                "revisions": [{"revid": 5, "timestamp": "2026-11-01T00:00:00Z"}],
            }
            for index, title in enumerate(titles)
        ]
        return httpx.Response(200, json={"query": {"pages": pages}})

    articles = [
        WikipediaMatchedArticle(
            feature_id=f"00000000-0000-0000-0000-{index:012d}",
            wikidata_qid=f"Q{index + 1}",
            article_title=f"문서{index}",
            revision_id=5,
        )
        for index in range(120)
    ]
    client = _FakeClient([], articles=articles)

    result = await _run(client, respond)

    sizes = [len(request.url.params["titles"].split("|")) for request in wikimedia.requests]
    assert sizes == [50, 50, 20]
    assert result.freshness_checked == 120
    assert result.summaries_unchanged == 120


async def test_slow_response_is_followed_by_a_five_second_pause() -> None:
    """Robot policy: 응답에 1초 넘게 걸린 요청 뒤에는 5초를 쉰다."""
    ticks = iter([0.0, 2.5, 2.5, 2.5, 2.5, 2.5])
    sleeps = _Sleeps()
    upstream = _WikimediaUpstream(0.2, sleep=sleeps, clock=lambda: next(ticks))

    async def ok() -> str:
        return "ok"

    assert await upstream.wikimedia_call(ok) == "ok"  # 0.0 → 2.5초 걸림
    assert await upstream.wikimedia_call(ok) == "ok"

    assert sleeps.calls == [5.0]
    assert upstream.calls == 2


def test_select_places_puts_changed_input_first_and_skips_fresh_matches() -> None:
    def decided(feature_id: str, **kwargs: Any) -> WikipediaScopePlace:
        base = _scope_place(feature_id, **kwargs)
        return _scope_place(feature_id, fingerprint=_fingerprint(base), **kwargs)

    fresh_match = decided(
        "00000000-0000-0000-0000-000000000004",
        state="matched",
        decided_at=_NOW - timedelta(days=400),  # matched는 주기로 재판정하지 않는다
        rule_version=WIKIPEDIA_MATCH_RULE_VERSION,
    )
    stale_unmatched = decided(
        "00000000-0000-0000-0000-000000000003",
        state="unmatched",
        decided_at=_NOW - timedelta(days=200),
        rule_version=WIKIPEDIA_MATCH_RULE_VERSION,
    )
    recent_unmatched = decided(
        "00000000-0000-0000-0000-000000000006",
        state="unmatched",
        decided_at=_NOW - timedelta(days=100),
        rule_version=WIKIPEDIA_MATCH_RULE_VERSION,
    )
    old_rule = decided(
        "00000000-0000-0000-0000-000000000005",
        state="unmatched",
        decided_at=_NOW - timedelta(days=1),
        rule_version="wikipedia-match-v1",
    )
    renamed = _scope_place(
        "00000000-0000-0000-0000-000000000007",
        state="matched",
        decided_at=_NOW - timedelta(days=1),
        rule_version=WIKIPEDIA_MATCH_RULE_VERSION,
        fingerprint="0" * 32,  # 이름·좌표가 바뀌었다
    )
    pending = decided(
        "00000000-0000-0000-0000-000000000008",
        state="matched",
        decided_at=_NOW - timedelta(days=1),
        rule_version=WIKIPEDIA_MATCH_RULE_VERSION,
        demotion_observed_at=_NOW - timedelta(days=1),
    )
    undecided_described = _scope_place(
        "00000000-0000-0000-0000-000000000002", has_description=True
    )
    undecided = _scope_place("00000000-0000-0000-0000-000000000001")

    selected = select_places(
        [
            fresh_match,
            stale_unmatched,
            recent_unmatched,
            old_rule,
            renamed,
            pending,
            undecided_described,
            undecided,
        ],
        budget=10,
        unmatched_recheck_days=180,
        now=_NOW,
    )

    assert [place.feature_id[-1] for place in selected] == ["7", "8", "5", "1", "2", "3"]
    assert select_places([undecided, renamed], budget=1, unmatched_recheck_days=180, now=_NOW) == [
        renamed
    ]


def test_op_runs_in_the_wikipedia_pool() -> None:
    assert WIKIPEDIA_POOL == "kor_travel_map.wikipedia"
    assert refresh_place_wikipedia_supplements_op.pool == WIKIPEDIA_POOL


def test_job_and_monthly_schedule_are_registered_stopped() -> None:
    assert defs.get_job_def(PLACE_WIKIPEDIA_JOB_NAME).name == PLACE_WIKIPEDIA_JOB_NAME
    schedule = defs.resolve_schedule_def(PLACE_WIKIPEDIA_SCHEDULE_NAME)
    assert schedule.job_name == PLACE_WIKIPEDIA_JOB_NAME
    assert schedule.cron_schedule == "10 3 20 * *"
    assert schedule.execution_timezone == "Asia/Seoul"
    assert schedule.default_status == DefaultScheduleStatus.STOPPED
