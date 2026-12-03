"""위키백과 보조 안내 매칭 규칙(ADR-131 §4, ``wikipedia-match-v2``) — 정확 일치·형제 문서·근접 동명·
동명이인·좌표 없는 문서·식별자·모호성·차단·QID 충돌 강도·신선도 분류.

네트워크 없음. 후보는 손으로 만든 값이다(실제 응답 모양은 Dagster 시험의 fixture가 본다).
"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from kortravelmap.core.wikipedia_match import (
    EVIDENCE_MAX_BYTES,
    PUBLIC_MATCH_METHODS,
    WIKIPEDIA_MATCH_RULE_VERSION,
    bound_evidence,
    resolve_qid_conflict,
)
from kortravelmap.dto import (
    KST,
    TextContentLicense,
    WikipediaVisitorSupplement,
    cc_by_sa_4_0_license,
)
from kortravelmap.dto.visitor_info import DESCRIPTION_MAX
from kortravelmap.providers.wikipedia import (
    GeoCandidate,
    MatchDecision,
    RevisionStatus,
    WikidataEntity,
    WikimediaSchemaDriftError,
    WikipediaPlace,
    build_wikipedia_supplement,
    check_extracts_payload,
    check_geosearch_payload,
    classify_freshness,
    clean_extract,
    decide_match,
    heritage_key_to_wikidata,
    name_qualifier_conflict,
    name_score,
    normalize_name,
    parse_revision_status,
    parse_wbgetentities,
    place_fingerprint,
    place_name_variants,
    prefilter_titles,
    revision_permalink,
    sibling_difference,
)

# 숭례문(Q465345) 좌표 — Wikidata P625(2026-11-29 공개 API 표본과 같은 값).
_LON, _LAT = 126.97530833333, 37.559972222222


def _place(
    name: str = "숭례문",
    *,
    lon: float | None = _LON,
    lat: float | None = _LAT,
    address: str | None = "서울특별시 중구 세종대로 40",
    heritage_key: str | None = None,
    blocked: frozenset[str] = frozenset(),
) -> WikipediaPlace:
    return WikipediaPlace(
        feature_id="00000000-0000-0000-0000-000000000001",
        name=name,
        lon=lon,
        lat=lat,
        address_text=address,
        heritage_key=heritage_key,
        blocked_qids=blocked,
    )


def _offset(meters_north: float) -> float:
    """위도 방향으로 ``meters_north``만큼 옮긴 위도."""
    return _LAT + meters_north / 111_195.0


def _entity(
    qid: str,
    title: str,
    *,
    p31: tuple[str, ...] = ("Q82117",),
    north_m: float | None = 0.0,
    aliases: tuple[str, ...] = (),
    label: str | None = None,
    heritage_ids: tuple[str, ...] = (),
) -> WikidataEntity:
    return WikidataEntity(
        qid=qid,
        title=title,
        label=label if label is not None else title,
        aliases=aliases,
        p31=p31,
        lat=None if north_m is None else _offset(north_m),
        lon=None if north_m is None else _LON,
        heritage_ids=heritage_ids,
    )


def _decide(place: WikipediaPlace, *entities: tuple[WikidataEntity, float]) -> MatchDecision:
    geo = [GeoCandidate(title=entity.title, distance_m=dist) for entity, dist in entities]
    return decide_match(place, geo, {entity.title: entity for entity, _ in entities})


def _verdicts(decision: MatchDecision) -> dict[str, str]:
    return {row["title"]: row["verdict"] for row in decision.evidence["candidates"]}


def test_exact_name_nearby_is_matched_with_auditable_evidence() -> None:
    decision = _decide(_place(), (_entity("Q465345", "숭례문"), 28.3))

    assert decision.state == "matched"
    assert decision.reason == "exact_name"
    assert decision.method == "exact_name"
    assert decision.qid == "Q465345"
    assert decision.title == "숭례문"
    assert decision.distance_m is not None
    assert decision.distance_m < 1
    evidence = decision.evidence
    assert evidence["rule"] == WIKIPEDIA_MATCH_RULE_VERSION == "wikipedia-match-v2"
    assert evidence["place"]["name"] == "숭례문"
    (row,) = evidence["candidates"]
    assert row["qid"] == "Q465345"
    assert row["name_score"] == 1.0
    assert row["verdict"] == "passed"


def test_region_prefixed_heritage_name_matches_bare_article_title() -> None:
    """국가유산 지정 명칭 "서울 숭례문"은 앞 행정구역 낱말을 떼고도 비교한다."""
    decision = _decide(_place("서울 숭례문"), (_entity("Q465345", "숭례문"), 30.0))

    assert decision.state == "matched"
    assert "숭례문" in decision.evidence["place"]["variants"]


def test_alias_exact_match_counts() -> None:
    """Map "남대문" ↔ 문서 "숭례문"(alias "남대문") — label·alias의 정확 일치도 정확 일치다."""
    decision = _decide(
        _place("남대문"), (_entity("Q465345", "숭례문", aliases=("남대문",)), 30.0)
    )

    assert decision.state == "matched"
    assert decision.method == "exact_name"


def test_leading_non_region_word_is_not_dropped() -> None:
    """아무 첫 낱말이나 떼지 않는다 — "설악산 국립공원"이 "국립공원"과 같아지면 안 된다."""
    assert place_name_variants("설악산 국립공원", "강원특별자치도 속초시 설악산로 833") == (
        "설악산국립공원",
    )
    assert place_name_variants("경주 불국사", "경상북도 경주시 불국로 385") == (
        "경주불국사",
        "불국사",
    )


def test_disambiguation_suffix_in_title_is_ignored() -> None:
    assert normalize_name("남산 (서울)") == "남산"
    assert name_score(("남산",), ["남산 (서울)"]) == 1.0


@pytest.mark.parametrize(
    ("place_name", "article", "verdict"),
    [
        # M-1: Jaro-Winkler 0.95를 넘는 형제 문서 — 한 글자(숫자·방위·자세)로 갈린다.
        ("황남동 44호분", "황남동 45호분", "sibling_number"),
        ("불국사 동삼층석탑", "불국사 서삼층석탑", "sibling_direction"),
        ("석조여래좌상", "석조여래입상", "sibling_statue_form"),
    ],
)
def test_sibling_articles_are_rejected_even_when_similar(
    place_name: str, article: str, verdict: str
) -> None:
    score = name_score(place_name_variants(place_name), [article])
    assert score >= 0.9  # v1(0.95 문턱)이라면 붙었을 수준의 유사도다

    decision = _decide(_place(place_name), (_entity("Q7001", article, north_m=40), 40.0))

    assert decision.state == "unmatched"
    assert _verdicts(decision)[article] == verdict


def test_sibling_hidden_in_parenthesis_is_rejected() -> None:
    """정규화가 괄호를 지워 ``고분 (44호분)``↔``고분 (45호분)``이 같아져도 숫자가 갈라 거부한다."""
    assert normalize_name("고분 (44호분)") == normalize_name("고분 (45호분)")
    assert name_qualifier_conflict("고분 (44호분)", "고분 (45호분)") == "sibling_number"
    assert name_qualifier_conflict("남산 (서울)", "남산 (경주)") == "sibling_qualifier"
    assert name_qualifier_conflict("남산", "남산 (서울)") is None
    assert name_qualifier_conflict("서울 숭례문", "숭례문") is None

    decision = _decide(_place("고분 (44호분)"), (_entity("Q7002", "고분 (45호분)"), 20.0))
    assert decision.state == "unmatched"
    assert _verdicts(decision)["고분 (45호분)"] == "sibling_number"


def test_sibling_difference_labels() -> None:
    assert sibling_difference("황남동44호분", "황남동45호분") == "number"
    assert sibling_difference("동삼층석탑", "서삼층석탑") == "direction"
    assert sibling_difference("석조여래좌상", "석조여래입상") == "statue_form"
    assert sibling_difference("숭례문", "흥인지문") is None
    assert sibling_difference("숭례문", "숭례문") is None


def test_near_but_not_exact_name_is_not_matched() -> None:
    """정확 일치가 아니면 점수가 높아도 싣지 않는다(내부 테스트 단계 — 놓치는 쪽을 택한다)."""
    decision = _decide(_place("숭례문"), (_entity("Q7003", "숭례문루"), 20.0))

    assert decision.state == "unmatched"
    assert _verdicts(decision)["숭례문루"] in {"near_name", "name_mismatch"}


def test_nearby_namesake_with_different_qid_is_ambiguous() -> None:
    """근접 동명 장소 — 같은 이름 문서 둘이 비슷한 거리면 담지 않는다."""
    place = _place("향교", address="경상북도 경주시 교동 17-1")
    decision = _decide(
        place,
        (_entity("Q1001", "향교", p31=("Q484170",), north_m=120), 120.0),
        (_entity("Q1002", "향교 (경주)", p31=("Q484170",), north_m=260), 260.0),
    )

    assert decision.state == "ambiguous"
    assert decision.reason == "ambiguous_candidates"
    assert decision.qid is None
    assert decision.evidence["tied_qids"] == ["Q1001", "Q1002"]


def test_far_namesake_is_separated_by_distance_ratio() -> None:
    """같은 이름이어도 둘째가 충분히 멀면(3배·300m 이상) 가까운 것을 채택한다(넓은 지형)."""
    place = _place("남산", address="서울특별시 중구 삼일대로 231")
    decision = _decide(
        place,
        (_entity("Q2001", "남산 (서울)", p31=("Q8502",), north_m=200), 200.0),
        (_entity("Q2002", "남산 (경주)", p31=("Q8502",), north_m=2500), 2500.0),
    )

    assert decision.state == "matched"
    assert decision.qid == "Q2001"


def test_point_feature_beyond_point_radius_is_too_far() -> None:
    """점 유형(건물)은 500m 밖이면 이름이 같아도 버린다 — 다른 동네의 같은 이름."""
    decision = _decide(_place("숭례문"), (_entity("Q465345", "숭례문", north_m=800), 800.0))

    assert decision.state == "unmatched"
    assert decision.reason == "below_threshold"
    assert decision.evidence["candidates"][0]["verdict"] == "too_far"


def test_person_with_same_name_is_rejected_by_type() -> None:
    """동명이인 — 사람(Q5) 문서는 이름·거리가 맞아도 후보가 아니다."""
    place = _place("이순신", address="서울특별시 종로구 세종대로 172")
    decision = _decide(place, (_entity("Q3001", "이순신", p31=("Q5",), north_m=10), 10.0))

    assert decision.state == "unmatched"
    assert decision.evidence["candidates"][0]["verdict"] == "rejected_type:human"


def test_entity_without_type_is_not_trusted() -> None:
    decision = _decide(_place(), (_entity("Q465345", "숭례문", p31=()), 28.0))

    assert decision.state == "unmatched"
    assert decision.evidence["candidates"][0]["verdict"] == "no_type"


def test_document_without_wikidata_coordinate_uses_geodata_distance() -> None:
    """좌표 없는 Wikidata 항목 — 위키백과 GeoData 거리로 판정한다."""
    decision = _decide(_place(), (_entity("Q465345", "숭례문", north_m=None), 40.0))

    assert decision.state == "matched"
    assert decision.distance_m == 40.0


def test_candidate_without_wikidata_item_is_skipped() -> None:
    geo = [GeoCandidate(title="숭례문", distance_m=10.0)]

    decision = decide_match(_place(), geo, {})

    assert decision.state == "unmatched"
    assert decision.evidence["candidates"][0]["verdict"] == "no_wikidata"


def test_place_without_coordinate_is_unmatched_without_candidates() -> None:
    """좌표 없는 장소 — 후보를 모을 수 없다(fail-closed)."""
    decision = decide_match(_place(lon=None, lat=None), [], {})

    assert decision.state == "unmatched"
    assert decision.reason == "no_coordinate"


def test_no_candidates_is_unmatched() -> None:
    decision = decide_match(_place(), [], {})

    assert decision.state == "unmatched"
    assert decision.reason == "no_candidate"


def test_building_inside_palace_is_not_the_palace() -> None:
    """"덕수궁"은 "덕수궁 함녕전"(건물 하나)과 매칭하지 않는다."""
    place = _place("덕수궁")
    decision = _decide(
        place,
        (_entity("Q4001", "덕수궁 함녕전", north_m=50), 50.0),
        (_entity("Q4002", "덕수궁", p31=("Q53536964",), north_m=60), 60.0),
    )

    assert decision.state == "matched"
    assert decision.qid == "Q4002"
    assert _verdicts(decision)["덕수궁 함녕전"] == "name_mismatch"


def test_blocked_qid_is_never_a_candidate() -> None:
    """M-3: 관리자 차단 목록의 (장소, QID)는 식별자 일치여도 후보에서 뺀다."""
    entity = _entity("Q465345", "숭례문", heritage_ids=("11,00010000,11",))
    place = _place(heritage_key="11-00010000-11", blocked=frozenset({"Q465345"}))

    decision = _decide(place, (entity, 20.0))

    assert decision.state == "unmatched"
    assert _verdicts(decision)["숭례문"] == "blocked"
    assert decision.evidence["place"]["blocked_qids"] == ["Q465345"]


def test_heritage_identifier_wins_over_name() -> None:
    """국가유산 자연키 = Wikidata P14061이면 이름이 달라도 채택한다(5km 안)."""
    place = _place("서울 숭례문 (남대문)", heritage_key="11-00010000-11")
    entity = _entity("Q465345", "숭례문", heritage_ids=("11,00010000,11",), north_m=30)

    decision = _decide(place, (entity, 30.0))

    assert decision.state == "matched"
    assert decision.reason == "identifier"
    assert decision.method == "identifier"
    assert heritage_key_to_wikidata("11-00010000-11") == "11,00010000,11"


def test_heritage_identifier_too_far_is_dropped() -> None:
    place = _place("다른 이름", heritage_key="11-00010000-11")
    entity = _entity("Q465345", "숭례문", heritage_ids=("11,00010000,11",), north_m=9000)

    decision = _decide(place, (entity, 9000.0))

    assert decision.state == "unmatched"
    assert decision.evidence["candidates"][0]["verdict"] == "identifier_far"


def test_two_items_with_same_heritage_identifier_are_ambiguous() -> None:
    place = _place("숭례문", heritage_key="11-00010000-11")
    decision = _decide(
        place,
        (_entity("Q1", "숭례문", heritage_ids=("11,00010000,11",)), 10.0),
        (_entity("Q2", "남대문", heritage_ids=("11,00010000,11",), north_m=20), 20.0),
    )

    assert decision.state == "ambiguous"
    assert decision.reason == "identifier_multiple"


def test_prefilter_skips_unrelated_titles() -> None:
    geo = [
        GeoCandidate(title="숭례문", distance_m=28.0),
        GeoCandidate(title="서울스퀘어", distance_m=500.0),
        GeoCandidate(title="남대문시장", distance_m=190.0),
    ]

    assert prefilter_titles(_place(), geo) == ["숭례문"]


def test_qid_conflict_strength_rule() -> None:
    """M-2: 식별자 > 정확 일치, 같은 수준이면 둘 다 모호(먼저 가진 쪽이 무조건 이기지 않는다)."""
    assert resolve_qid_conflict("exact_name", []) == "take"
    assert resolve_qid_conflict("identifier", ["exact_name"]) == "take"
    assert resolve_qid_conflict("exact_name", ["exact_name"]) == "conflict"
    assert resolve_qid_conflict("identifier", ["identifier", "exact_name"]) == "conflict"
    assert resolve_qid_conflict("exact_name", ["identifier"]) == "yield"
    assert resolve_qid_conflict("exact_name", ["legacy_similar"]) == "take"
    assert PUBLIC_MATCH_METHODS == ("identifier", "exact_name")


def test_fingerprint_changes_with_name_and_coordinate() -> None:
    base = place_fingerprint(_place())

    assert base == place_fingerprint(_place())
    assert base != place_fingerprint(_place("남대문"))
    assert base != place_fingerprint(_place(lat=_offset(10)))
    assert base != place_fingerprint(_place(heritage_key="11-00010000-11"))
    # 차단 목록은 입력 지문이 아니다(차단은 판정 경로가 따로 본다).
    assert base == place_fingerprint(_place(blocked=frozenset({"Q1"})))


def test_bound_evidence_drops_trailing_candidates() -> None:
    evidence = {"rule": "x", "candidates": [{"title": "가" * 200} for _ in range(200)]}

    bounded = bound_evidence(evidence, max_bytes=EVIDENCE_MAX_BYTES)

    assert bounded["candidates_truncated"] is True
    assert 0 < len(bounded["candidates"]) < 200
    assert bound_evidence({"rule": "x", "candidates": []}) == {"rule": "x", "candidates": []}
    with pytest.raises(ValueError, match="상한"):
        bound_evidence({"place": "가" * 20_000, "candidates": []}, max_bytes=1_000)


def _entities_payload() -> dict[str, Any]:
    def claim(prop_value: Any, *, rank: str = "normal") -> dict[str, Any]:
        return {
            "rank": rank,
            "mainsnak": {"snaktype": "value", "datavalue": {"value": prop_value}},
        }

    return {
        "entities": {
            "Q465345": {
                "labels": {"ko": {"language": "ko", "value": "숭례문"}},
                "aliases": {"ko": [{"language": "ko", "value": "남대문"}]},
                "sitelinks": {"kowiki": {"site": "kowiki", "title": "숭례문"}},
                "claims": {
                    "P31": [claim({"id": "Q82117"}), claim({"id": "Q5"}, rank="deprecated")],
                    "P625": [
                        claim({"latitude": 1.0, "longitude": 2.0, "globe": "http://x/Q405"}),
                        claim(
                            {
                                "latitude": _LAT,
                                "longitude": _LON,
                                "globe": "http://www.wikidata.org/entity/Q2",
                            }
                        ),
                    ],
                    "P14061": [claim("11,00010000,11")],
                },
            },
            # 한국어 label·alias가 없는 항목 — 키는 빈 객체로 온다(2026-12-02 공개 API로 확인).
            "Q19657526": {
                "labels": {},
                "aliases": {},
                "sitelinks": {"kowiki": {"site": "kowiki", "title": "태평로2가 지하배수로"}},
                "claims": {"P31": [claim({"id": "Q1"})]},
            },
            # 없는 문서·넘겨주기 제목은 요청 제목을 실은 missing 표시로 온다.
            "-1": {"site": "kowiki", "title": "남대문", "missing": ""},
        }
    }


_ENTITY_TITLES = ["숭례문", "태평로2가 지하배수로", "남대문"]


def test_parse_wbgetentities_reads_types_coordinates_and_identifiers() -> None:
    entities = parse_wbgetentities(_entities_payload(), titles=_ENTITY_TITLES)

    assert set(entities) == {"숭례문", "태평로2가 지하배수로"}
    bare = entities["태평로2가 지하배수로"]
    assert (bare.label, bare.aliases, bare.p31) == (None, (), ("Q1",))
    entity = entities["숭례문"]
    assert entity.qid == "Q465345"
    assert entity.p31 == ("Q82117",)  # deprecated 순위는 버린다
    assert (entity.lat, entity.lon) == (_LAT, _LON)  # 지구(Q2) 좌표만
    assert entity.aliases == ("남대문",)
    assert entity.heritage_ids == ("11,00010000,11",)


def test_parse_wbgetentities_rejects_error_shape() -> None:
    with pytest.raises(ValueError, match="entities"):
        parse_wbgetentities({"error": {"code": "maxlag"}}, titles=["숭례문"])


def _revision_page(title: str, revid: int, ts: str, **extra: Any) -> dict[str, Any]:
    return {
        "title": title,
        "pageid": 1,
        "lastrevid": revid,
        "fullurl": "https://ko.wikipedia.org/wiki/x",
        "revisions": [{"revid": revid, "parentid": revid - 1, "timestamp": ts}],
        **extra,
    }


def test_parse_revision_status_reads_revision_missing_redirect_and_normalized() -> None:
    payload = {
        "batchcomplete": True,
        "query": {
            "normalized": [{"fromencoded": False, "from": "숭례문_", "to": "숭례문"}],
            "pages": [
                _revision_page("숭례문", 42513622, "2026-11-01T03:00:00Z"),
                {"title": "지워진 문서", "missing": True},
                _revision_page("옛 이름", 900, "2026-11-28T00:00:00Z", redirect=True),
                {"title": "잘못[된", "invalid": True, "invalidreason": "x"},
            ],
        },
    }

    statuses = parse_revision_status(payload, ["숭례문_", "지워진 문서", "옛 이름", "잘못[된"])

    assert statuses["숭례문_"].revision_id == 42513622
    assert statuses["숭례문_"].timestamp == datetime(2026, 11, 1, 12, 0, tzinfo=KST)
    assert statuses["지워진 문서"].missing is True
    assert statuses["옛 이름"].redirect is True
    assert statuses["잘못[된"].missing is True  # 잘못된 제목도 확정 관측
    with pytest.raises(ValueError, match="요청 제목"):
        parse_revision_status(payload, ["없는 제목"])
    with pytest.raises(ValueError, match="query"):
        parse_revision_status({"error": {"code": "maxlag"}}, ["숭례문"])
    with pytest.raises(ValueError, match="판 번호"):
        parse_revision_status(
            {"query": {"pages": [_revision_page("x", 1, "2026-11-01T00:00:00Z", revisions=[])]}},
            ["x"],
        )


# ── 원천 형식 변경(schema drift) — 키가 없으면 조용히 None·0·후보 0건으로 읽지 않는다 ──


def test_wbgetentities_drift_when_a_requested_field_is_absent_from_every_entity() -> None:
    payload = _entities_payload()
    for key, entity in payload["entities"].items():
        if key.startswith("Q"):
            entity["statements"] = entity.pop("claims")  # 이름이 바뀐 경우

    with pytest.raises(WikimediaSchemaDriftError) as caught:
        parse_wbgetentities(payload, titles=_ENTITY_TITLES)

    assert caught.value.endpoint == "wbgetentities"
    assert caught.value.missing_fields == ("claims",)
    assert caught.value.unseen_keys == ("statements",)
    assert caught.value.context == {"subject": "Q465345"}  # 공개 식별자(QID)
    assert "남대문" not in str(caught.value)  # 필드 값(alias)은 싣지 않는다


def test_wbgetentities_requested_fields_are_required_on_every_entity() -> None:
    """``props``로 청한 넷은 한국어 값이 없어도 ``{}``로 온다 — 한 항목에만 없어도 형식 변경이다."""
    payload = _entities_payload()
    del payload["entities"]["Q19657526"]["aliases"]

    with pytest.raises(WikimediaSchemaDriftError) as caught:
        parse_wbgetentities(payload, titles=_ENTITY_TITLES)

    assert caught.value.missing_fields == ("aliases",)
    assert caught.value.context == {"subject": "Q19657526"}


@pytest.mark.parametrize(
    ("mutate", "missing"),
    [
        (lambda e: e["Q465345"].update(sitelinks={}), "sitelinks.kowiki.title"),
        (lambda e: e["Q465345"]["claims"]["P31"][0].pop("mainsnak"), "mainsnak.snaktype"),
        (
            lambda e: e["Q465345"]["claims"]["P31"][0]["mainsnak"].pop("datavalue"),
            "datavalue.value",
        ),
        (
            lambda e: e["Q465345"]["claims"]["P31"][0]["mainsnak"]["datavalue"].update(
                value={"numeric-id": 82117}
            ),
            "P31.id",
        ),
        (lambda e: e["Q465345"]["claims"]["P625"][1]["mainsnak"]["datavalue"].update(
            value={"lat": 1.0, "lon": 2.0, "globe": "http://www.wikidata.org/entity/Q2"}
        ), "P625"),
        (lambda e: e.update({"bad-key": {"labels": {}}}), "(qid)"),
    ],
)
def test_wbgetentities_structural_drift_is_raised_not_skipped(mutate: Any, missing: str) -> None:
    """예전에는 건너뛰어 후보가 "Wikidata 없음"·"유형 없음"으로 조용히 떨어졌다."""
    payload = copy.deepcopy(_entities_payload())
    mutate(payload["entities"])

    with pytest.raises(WikimediaSchemaDriftError) as caught:
        parse_wbgetentities(payload, titles=_ENTITY_TITLES)

    assert missing in caught.value.missing_fields


#: 공개 API에서 받은 실제 응답(2026-12-02) — Map Dagster 시험과 같은 fixture를 쓴다.
_LIVE = Path(__file__).resolve().parents[2] / (
    "packages/kor-travel-map-dagster/tests/fixtures/wikipedia"
)


def _live(name: str) -> Any:
    return json.loads((_LIVE / name).read_text(encoding="utf-8"))


def test_wbgetentities_live_redirect_title_and_underscore_title_are_accounted() -> None:
    """실응답: 넘겨주기 제목(남대문)은 요청 제목을 실은 ``missing`` 표시로, 밑줄 제목
    (``태평로2가_지하배수로``)은 sitelink의 공백 제목으로 돌아온다 — 제목 대응 검사가
    오탐하지 않는다."""
    payload = _live("wbgetentities_redirect_underscore.json")
    titles = ["남대문", "태평로2가_지하배수로", "숭례문"]

    entities = parse_wbgetentities(payload, titles=titles)

    assert set(entities) == {"숭례문", "태평로2가 지하배수로"}
    assert entities["숭례문"].qid == "Q465345"


def test_wbgetentities_live_response_missing_a_requested_title_is_drift() -> None:
    payload = _live("wbgetentities_redirect_underscore.json")
    del payload["entities"]["-1"]  # 넘겨주기 제목의 missing 표시가 사라졌다

    with pytest.raises(WikimediaSchemaDriftError) as caught:
        parse_wbgetentities(payload, titles=["남대문", "태평로2가_지하배수로", "숭례문"])

    assert caught.value.missing_fields == ("entities(요청 제목)",)
    assert caught.value.context == {"subject": "남대문"}


def test_live_empty_geosearch_and_followed_redirect_extract() -> None:
    check_geosearch_payload(_live("geosearch_empty.json"))  # 후보 0건은 정상
    # 라이브러리가 강제하는 redirects=1로 넘겨주기를 따라간 extracts — 원 제목을 돌려준다.
    assert check_extracts_payload(_live("extracts_followed_redirect.json")) == ("남대문",)
    assert check_extracts_payload(_fixture_extract()) == ()


def _fixture_extract() -> dict[str, Any]:
    page = {"pageid": 14296, "ns": 0, "title": "숭례문", "extract": "본문"}
    return {"batchcomplete": "", "query": {"pages": {"14296": page}}}


def test_revision_status_drift_when_fullurl_is_missing() -> None:
    page = _revision_page("숭례문", 1, "2026-11-01T00:00:00Z")
    del page["fullurl"]

    with pytest.raises(WikimediaSchemaDriftError) as caught:
        parse_revision_status({"query": {"pages": [page]}}, ["숭례문"])

    assert caught.value.missing_fields == ("fullurl",)
    assert caught.value.context == {"subject": "숭례문"}


def _geosearch(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"batchcomplete": "", "query": {"geosearch": list(rows)}}


_GEO_ROW: dict[str, Any] = {
    "pageid": 14296, "ns": 0, "title": "숭례문", "lat": 37.5597, "lon": 126.9752,
    "dist": 28.3, "primary": "",
}


def test_geosearch_payload_accepts_rows_and_empty_list() -> None:
    check_geosearch_payload(_geosearch(_GEO_ROW, {**_GEO_ROW, "title": "남대문시장"}))
    check_geosearch_payload(_geosearch())  # 후보 0건은 정상


def test_geosearch_row_without_dist_is_drift_not_zero_metres() -> None:
    """Wikipedia-API는 ``dist``가 없으면 0m로 읽는다 — 500m 반경을 통과해 남의 문서가 붙는다."""
    renamed = {key: value for key, value in _GEO_ROW.items() if key != "dist"}
    one_row_missing = _geosearch(_GEO_ROW, {**renamed, "distance": 10.0})

    with pytest.raises(WikimediaSchemaDriftError) as caught:
        check_geosearch_payload(one_row_missing)

    assert caught.value.missing_fields == ("dist",)
    assert caught.value.unseen_keys == ("distance",)
    with pytest.raises(WikimediaSchemaDriftError):
        check_geosearch_payload(_geosearch({**_GEO_ROW, "dist": "28.3"}))


def test_geosearch_without_list_is_drift_not_zero_candidates() -> None:
    with pytest.raises(WikimediaSchemaDriftError, match="query.geosearch"):
        check_geosearch_payload({"batchcomplete": "", "query": {"geo": []}})
    with pytest.raises(WikimediaSchemaDriftError, match="query"):
        check_geosearch_payload({"batchcomplete": ""})


def test_extracts_payload_requires_extract_on_existing_pages_only() -> None:
    page = {"pageid": 14296, "ns": 0, "title": "숭례문", "extract": ""}
    check_extracts_payload({"query": {"pages": {"14296": page}}})
    check_extracts_payload({"query": {"pages": {"-1": {"ns": 0, "title": "x", "missing": ""}}}})
    with pytest.raises(WikimediaSchemaDriftError) as caught:
        check_extracts_payload(
            {"query": {"pages": {"1": {"pageid": 1, "ns": 0, "title": "x", "text": "본문"}}}}
        )
    assert caught.value.missing_fields == ("extract",)
    assert caught.value.unseen_keys == ("text",)


_NOW = datetime(2026, 11, 30, 12, 0, tzinfo=KST)
_SETTLE = timedelta(hours=48)


def _status(**kwargs: Any) -> RevisionStatus:
    values: dict[str, Any] = {
        "title": "숭례문",
        "revision_id": 2,
        "timestamp": _NOW - timedelta(days=10),
    }
    values.update(kwargs)
    return RevisionStatus(**values)


@pytest.mark.parametrize(
    ("status", "stored", "expected"),
    [
        (_status(missing=True, revision_id=None, timestamp=None), 1, "missing"),
        (_status(redirect=True), 1, "redirect"),
        (_status(redirect=True, timestamp=_NOW - timedelta(hours=3)), 1, "redirect_unsettled"),
        (_status(revision_id=1), 1, "unchanged"),
        (_status(timestamp=_NOW - timedelta(hours=3)), 1, "unsettled"),
        (_status(timestamp=_NOW - timedelta(hours=3)), None, "unsettled"),
        (_status(), 1, "fetch"),
        (_status(), None, "fetch"),
    ],
)
def test_classify_freshness(status: RevisionStatus, stored: int | None, expected: str) -> None:
    """M-5: 삭제는 바로, 넘겨주기·새 판은 묵은(48시간) 뒤에만 반영한다."""
    assert classify_freshness(status, stored_revision_id=stored, now=_NOW, settle=_SETTLE) == (
        expected
    )


_FETCHED = datetime(2026, 11, 29, 17, 0, tzinfo=KST)
_REVISED = datetime(2026, 11, 20, 9, 0, tzinfo=KST)


def _supplement(**overrides: Any) -> WikipediaVisitorSupplement | None:
    values: dict[str, Any] = {
        "title": "숭례문",
        "qid": "Q465345",
        "revision_id": 42513622,
        "revision_timestamp": _REVISED,
        "source_url": "https://ko.wikipedia.org/wiki/%EC%88%AD%EB%A1%80%EB%AC%B8",
        "extract": "  숭례문(崇禮門)은 ...\r\n\n\n\n2006년 ...  ",
        "retrieved_at": _FETCHED,
    }
    values.update(overrides)
    return build_wikipedia_supplement(**values)


def test_supplement_keeps_text_verbatim_with_attribution_and_license() -> None:
    supplement = _supplement()

    assert supplement is not None
    assert supplement.source == "wikipedia"
    assert supplement.description == "숭례문(崇禮門)은 ...\n\n2006년 ..."
    # M-7: 변경 표시(도입부 발췌·평문)를 출처 문구에 싣는다.
    assert supplement.attribution == "위키백과 '숭례문' 문서 도입부 발췌(평문) · CC BY-SA 4.0"
    assert supplement.revision_url == revision_permalink(42513622)
    assert supplement.revision_timestamp == _REVISED
    assert supplement.license == cc_by_sa_4_0_license()
    assert supplement.license.share_alike is True
    assert supplement.truncated_fields == []


def test_supplement_over_limit_is_cut_and_marked() -> None:
    supplement = _supplement(
        title="긴 문서", qid="Q1", revision_id=1, extract="가" * (DESCRIPTION_MAX + 10)
    )

    assert supplement is not None
    assert len(supplement.description) == DESCRIPTION_MAX
    assert supplement.truncated_fields == ["description"]
    # 저장값을 되읽어도 같다.
    again = WikipediaVisitorSupplement.model_validate(supplement.model_dump(mode="json"))
    assert again == supplement


def test_empty_extract_yields_no_supplement() -> None:
    assert clean_extract("  \n\n ") is None
    assert _supplement(extract="") is None


def test_text_license_rejects_inconsistent_terms() -> None:
    with pytest.raises(ValidationError):
        TextContentLicense(
            kind="cc_by_sa_4_0",
            name="CC BY-SA 4.0",
            url="https://creativecommons.org/licenses/by-sa/4.0/deed.ko",
            attribution_required=True,
            share_alike=False,
            derivatives_allowed=True,
            commercial_allowed=True,
        )


@pytest.mark.parametrize(
    "url",
    [
        "http://ko.wikipedia.org/wiki/x",  # https만
        "https://en.wikipedia.org/wiki/x",  # 한국어 위키백과만
        "https://ko.wikipedia.org.example.com/wiki/x",
        "https://evil.example/ko.wikipedia.org/x",
    ],
)
def test_supplement_requires_korean_wikipedia_https_links(url: str) -> None:
    with pytest.raises(ValidationError):
        _supplement(source_url=url)
