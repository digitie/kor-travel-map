"""``kortravelmap.providers.wikipedia`` — 위키백과 보조 안내의 장소↔문서 매칭 규칙(ADR-131).

이 모듈은 **순수 함수**다(네트워크 없음). HTTP는 Dagster 적재 코드
(``kortravelmap.dagster.wikipedia``)가
공개 client Wikipedia-API(``wikipediaapi``)와 MediaWiki·Wikidata 공개 Action API로 하고, 받은 값을
여기 dataclass로 넘긴다. 매칭 규칙의 정본은 이 모듈과 ADR-131 §4다.

매칭이 틀리면 남의 장소에 남의 설명이 붙는다 — 그래서 규칙(``wikipedia-match-v2``)은 **정확 일치만
싣는다(fail-closed)**:

0. 장소 좌표가 없으면 후보를 모을 수 없다 → ``unmatched(no_coordinate)``.
1. 관리자 차단 목록의 (장소, QID)는 후보에서 뺀다.
2. 식별자 일치 — 국가유산 자연키(``11-00010000-11``)와 Wikidata ``P14061``(``11,00010000,11``)이
   같은 QID가 정확히 하나이고 5km 안이면 이름과 상관없이 채택(``identifier``).
3. 유형 거부 — ``P31``이 없거나 사람·동음이의·목록·사건·기업 등이면 후보에서 뺀다.
4. 정확 일치 — 정규화한 이름이 문서 제목·label·alias 중 하나와 **같고**(유사도가 아니다),
   괄호 꼬리·숫자로 갈리는 형제 문서가 아니며, 거리 ≤ 500m(넓은 지형 3km)이면 통과(``exact_name``).
   Jaro-Winkler 점수는 감사 근거로만 남긴다 — '44호분'↔'45호분', '동삼층석탑'↔'서삼층석탑'처럼
   한 글자로 갈리는 형제가 0.95를 넘기 때문이다(v1의 결함).
5. 모호성 — 통과 후보가 둘 이상이면 1위가 거리로 확실히 앞설 때만 채택, 아니면 ``ambiguous``.
6. 한 문서 = 한 장소 — 같은 QID를 다른 장소가 노리면 :func:`resolve_qid_conflict`가 가른다
   (식별자 > 정확 일치, 같은 수준이면 둘 다 ``ambiguous``).

판정 근거(후보별 QID·거리·이름 점수·유형·거부 사유)는 ``evidence``로 남겨 감사할 수 있게 한다.
"""

from __future__ import annotations

import difflib
import hashlib
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal

import jellyfish

from kortravelmap.core.wikipedia_match import (
    EVIDENCE_MAX_BYTES,
    MATCH_METHOD_STRENGTH,
    PUBLIC_MATCH_METHODS,
    WIKIPEDIA_MATCH_RULE_VERSION,
    MatchMethod,
    bound_evidence,
    resolve_qid_conflict,
)
from kortravelmap.dto import (
    WikipediaVisitorSupplement,
    cc_by_sa_4_0_license,
    wikipedia_attribution,
)

__all__ = [
    "EVIDENCE_MAX_BYTES",
    "GEOSEARCH_LIMIT",
    "GEOSEARCH_RADIUS_M",
    "MATCH_METHOD_STRENGTH",
    "PUBLIC_MATCH_METHODS",
    "WIKIDATA_PREFILTER_SCORE",
    "WIKIPEDIA_MATCH_RULE_VERSION",
    "FreshnessAction",
    "GeoCandidate",
    "MatchDecision",
    "MatchMethod",
    "MatchState",
    "RevisionStatus",
    "WikidataEntity",
    "WikipediaPlace",
    "bound_evidence",
    "build_wikipedia_supplement",
    "classify_freshness",
    "clean_extract",
    "decide_match",
    "heritage_key_to_wikidata",
    "name_qualifier_conflict",
    "name_score",
    "normalize_name",
    "parse_revision_status",
    "parse_wbgetentities",
    "place_fingerprint",
    "place_name_variants",
    "prefilter_titles",
    "resolve_qid_conflict",
    "revision_permalink",
    "sibling_difference",
]

GEOSEARCH_RADIUS_M: Final = 3000
"""좌표 후보 반경(m) — 넓은 지형 허용 반경과 같다."""
GEOSEARCH_LIMIT: Final = 50
"""좌표 후보 최대 수(가까운 순). 조밀 지역에서는 반경보다 먼저 찬다 — 먼 후보는 놓친다."""
WIKIDATA_PREFILTER_SCORE: Final = 0.80
"""이 점수 미만의 좌표 후보는 Wikidata를 묻지 않는다(호출 절약 — 판정 기준이 아니다)."""
MatchState = Literal["matched", "ambiguous", "unmatched"]

_NEAR_NAME_SCORE: Final = 0.95
"""정확 일치가 아닌데 이 점수 이상이면 근거에 "근접 이름"(형제 문서 의심)으로 남긴다.

채택 기준이 아니다 — 감사용 표시다."""
_POINT_RADIUS_M: Final = 500.0
_WIDE_RADIUS_M: Final = 3000.0
_IDENTIFIER_MAX_DISTANCE_M: Final = 5000.0
_AMBIGUITY_DISTANCE_RATIO: Final = 3.0
_AMBIGUITY_DISTANCE_GAP_M: Final = 300.0
_EVIDENCE_CANDIDATES_MAX: Final = 20
_EVIDENCE_P31_MAX: Final = 8
_EVIDENCE_TEXT_MAX: Final = 255

#: 장소 후보가 될 수 없는 Wikidata 유형(P31 직접 값).
REJECTED_P31: Final[Mapping[str, str]] = {
    "Q5": "human",
    "Q4167410": "disambiguation",
    "Q13406463": "list",
    "Q4167836": "category",
    "Q11266439": "template",
    "Q101352": "family_name",
    "Q202444": "given_name",
    "Q1656682": "event",
    "Q132241": "festival",
    "Q4830453": "business",
    "Q783794": "company",
}

#: 대표 좌표가 넓은 영역 안 한 점인 지형 — 허용 반경을 넓힌다.
WIDE_P31: Final[frozenset[str]] = frozenset(
    {
        "Q8502",  # mountain
        "Q46831",  # mountain range
        "Q23442",  # island
        "Q22698",  # park
        "Q46169",  # national park
        "Q40080",  # beach
        "Q23397",  # lake
        "Q4022",  # river
        "Q39816",  # valley
        "Q34038",  # waterfall
    }
)

#: 시도 약칭·정식 이름 — 장소 이름 앞의 행정구역 낱말("서울 숭례문")을 떼어 비교한다.
_SIDO_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북",
        "충남", "전북", "전남", "경북", "경남", "제주", "충청북도", "충청남도", "전라북도",
        "전라남도", "경상북도", "경상남도", "경기도", "강원도", "제주도", "서울특별시",
        "부산광역시", "대구광역시", "인천광역시", "광주광역시", "대전광역시", "울산광역시",
        "세종특별자치시", "강원특별자치도", "전북특별자치도", "제주특별자치도",
    }
)
_REGION_SUFFIX = re.compile(r"(특별자치시|특별자치도|특별시|광역시|시|군|구|도)$")
_PAREN = re.compile(r"[\(\[（［][^\)\]）］]*[\)\]）］]")
_PAREN_INNER = re.compile(r"[\(\[（［]([^\)\]）］]*)[\)\]）］]")
_NON_NAME = re.compile(r"[^0-9a-z가-힣ㄱ-ㆎ一-鿿]+")
_DIGITS = re.compile(r"[0-9]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_QID = re.compile(r"Q[1-9][0-9]{0,11}")

#: 한 글자로 갈리는 형제 문서의 차이 — 방위(동/서/남/북)·좌상/입상 같은 상(像)의 자세.
_DIRECTION_CHARS: Final = frozenset("동서남북")
_STATUE_FORMS: Final = frozenset(
    {"좌", "입", "와", "반가", "의", "좌상", "입상", "와상", "반가상", "의상"}
)


@dataclass(frozen=True, slots=True)
class WikipediaPlace:
    """판정할 장소 하나(공개 place). 좌표는 WGS84 (lon, lat)."""

    feature_id: str
    name: str
    lon: float | None
    lat: float | None
    address_text: str | None = None
    heritage_key: str | None = None
    has_description: bool = False
    blocked_qids: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class GeoCandidate:
    """위키백과 GeoData 좌표 후보(``list=geosearch`` 한 행)."""

    title: str
    distance_m: float
    lat: float | None = None
    lon: float | None = None


@dataclass(frozen=True, slots=True)
class WikidataEntity:
    """후보 문서의 Wikidata 항목에서 읽은 값."""

    qid: str
    title: str
    label: str | None = None
    aliases: tuple[str, ...] = ()
    p31: tuple[str, ...] = ()
    lat: float | None = None
    lon: float | None = None
    heritage_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MatchDecision:
    """한 장소의 판정 — 상태·사유·채택 문서·판정 방법·감사 근거."""

    state: MatchState
    reason: str
    qid: str | None = None
    title: str | None = None
    method: MatchMethod | None = None
    distance_m: float | None = None
    evidence: dict[str, Any] = field(default_factory=dict)


def normalize_name(value: str) -> str:
    """비교용 이름 접기 — NFKC·소문자·괄호 안 제거·공백/문장부호 제거."""
    text = unicodedata.normalize("NFKC", value).lower()
    text = _PAREN.sub(" ", text)
    return _NON_NAME.sub("", text)


def _paren_qualifiers(value: str) -> tuple[str, ...]:
    """이름의 괄호 안 꼬리들(정규화형) — ``남산 (서울)`` → ``("서울",)``."""
    text = unicodedata.normalize("NFKC", value).lower()
    found = (_NON_NAME.sub("", inner) for inner in _PAREN_INNER.findall(text))
    return tuple(sorted(item for item in found if item))


def _digit_runs(value: str) -> tuple[str, ...]:
    """이름 전체(괄호 안 포함)의 숫자 묶음 — ``고분 (44호분)`` → ``("44",)``."""
    return tuple(sorted(_DIGITS.findall(unicodedata.normalize("NFKC", value))))


def name_qualifier_conflict(place_name: str, article_name: str) -> str | None:
    """정규화형이 같아도 형제 문서로 갈리는 경우 → 거부 사유(아니면 ``None``).

    정규화는 괄호 꼬리를 지운다(문서 제목 ``남산 (서울)``의 동음이의 꼬리). 그래서
    ``고분 (44호분)``과 ``고분 (45호분)``이 같아진다. 괄호 안까지 포함한 숫자 묶음이 다르거나,
    양쪽 모두 괄호 꼬리가 있는데 서로 다르면 거부한다(fail-closed — 놓치는 쪽을 택한다).
    """
    if _digit_runs(place_name) != _digit_runs(article_name):
        return "sibling_number"
    place_qualifiers = _paren_qualifiers(place_name)
    article_qualifiers = _paren_qualifiers(article_name)
    if place_qualifiers and article_qualifiers and place_qualifiers != article_qualifiers:
        return "sibling_qualifier"
    return None


def sibling_difference(left: str, right: str) -> str | None:
    """두 정규화 이름이 형제 문서의 전형적 차이로만 갈리는가 → 종류(감사 근거용).

    숫자(``44호분``↔``45호분``) → ``number``, 방위(``동삼층석탑``↔``서삼층석탑``) → ``direction``,
    상의 자세(``좌상``↔``입상``) → ``statue_form``. 그 밖이면 ``None``.
    """
    if left == right:
        return None
    changed: list[str] = []
    matcher = difflib.SequenceMatcher(a=left, b=right, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        changed.extend(part for part in (left[i1:i2], right[j1:j2]) if part)
    if not changed:
        return None
    if all(part.isdigit() for part in changed):
        return "number"
    if all(set(part) <= _DIRECTION_CHARS for part in changed):
        return "direction"
    if all(part in _STATUE_FORMS for part in changed):
        return "statue_form"
    return None


def _region_tokens(address_text: str | None) -> set[str]:
    tokens: set[str] = set(_SIDO_TOKENS)
    if address_text:
        for token in unicodedata.normalize("NFKC", address_text).split()[:3]:
            tokens.add(token)
            stripped = _REGION_SUFFIX.sub("", token)
            if len(stripped) >= 2:
                tokens.add(stripped)
    return tokens


def place_name_variants(name: str, address_text: str | None = None) -> tuple[str, ...]:
    """장소 이름의 비교형들 — 원 이름, 앞 행정구역 낱말을 뗀 이름(그 낱말이 시도·주소 낱말일 때).

    "서울 숭례문"·"경주 불국사"처럼 국가유산 지정 명칭은 지역 접두를 단다. 아무 첫 낱말이나 떼면
    "설악산 국립공원" → "국립공원" 같은 일반명이 생기므로 행정구역 낱말일 때만 뗀다.
    """
    variants: list[str] = []
    base = normalize_name(name)
    if base:
        variants.append(base)
    tokens = unicodedata.normalize("NFKC", name).split()
    if len(tokens) >= 2 and tokens[0] in _region_tokens(address_text):
        rest = normalize_name(" ".join(tokens[1:]))
        if len(rest) >= 2 and rest not in variants:
            variants.append(rest)
    return tuple(variants)


def name_score(variants: Sequence[str], names: Iterable[str]) -> float:
    """장소 비교형과 문서 이름들(제목·label·alias) 사이 최대 Jaro-Winkler(감사 근거용)."""
    best = 0.0
    folded = [n for n in (normalize_name(name) for name in names) if n]
    for variant in variants:
        for candidate in folded:
            if variant == candidate:
                return 1.0
            best = max(best, jellyfish.jaro_winkler_similarity(variant, candidate))
    return best


def _exact_name(variants: Sequence[str], names: Iterable[str]) -> str | None:
    """정규화형이 장소 비교형 중 하나와 같은 문서 이름(원형) — 없으면 ``None``."""
    wanted = set(variants)
    for name in names:
        if normalize_name(name) in wanted:
            return name
    return None


def _closest_sibling(variants: Sequence[str], names: Iterable[str]) -> str | None:
    folded = [n for n in (normalize_name(name) for name in names) if n]
    for variant in variants:
        for candidate in folded:
            kind = sibling_difference(variant, candidate)
            if kind is not None:
                return kind
    return None


def prefilter_titles(place: WikipediaPlace, candidates: Sequence[GeoCandidate]) -> list[str]:
    """Wikidata를 물을 좌표 후보 제목 — 이름이 조금이라도 닮은 것(호출 절약, 판정 기준 아님).

    문서 제목이 장소 이름과 달라도 Wikidata label·alias가 같을 수 있으므로 정확 일치가 아니라
    유사도로 거른다.
    """
    variants = place_name_variants(place.name, place.address_text)
    return [
        candidate.title
        for candidate in candidates
        if name_score(variants, [candidate.title]) >= WIKIDATA_PREFILTER_SCORE
    ]


def heritage_key_to_wikidata(natural_key: str) -> str:
    """Map 국가유산 자연키 ``11-00010000-11`` → Wikidata ``P14061`` 값 ``11,00010000,11``."""
    return natural_key.replace("-", ",")


def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    radius = 6_371_008.8
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def _distance_m(
    place: WikipediaPlace, entity: WikidataEntity, geo: GeoCandidate | None
) -> float | None:
    """Wikidata ``P625``가 있으면 그 거리, 없으면 GeoData 거리."""
    if place.lon is not None and place.lat is not None and entity.lon is not None and (
        entity.lat is not None
    ):
        return _haversine_m(place.lon, place.lat, entity.lon, entity.lat)
    return geo.distance_m if geo is not None else None


def place_fingerprint(place: WikipediaPlace) -> str:
    """판정 입력 지문 — 이름·좌표(1e-5°)·국가유산 키가 같으면 같다(바뀌면 최우선 재판정).

    규칙 판은 넣지 않는다 — ``rule_version`` 열이 따로 있고, 입력이 바뀐 것과 규칙이 바뀐 것은
    재판정 순위·두 번 관측 규칙에서 다르게 다룬다.
    """
    lon = "" if place.lon is None else f"{place.lon:.5f}"
    lat = "" if place.lat is None else f"{place.lat:.5f}"
    raw = "|".join(("wikipedia-place", place.name, lon, lat, place.heritage_key or ""))
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _clip(value: str) -> str:
    return value[:_EVIDENCE_TEXT_MAX]


def _place_evidence(place: WikipediaPlace, variants: Sequence[str]) -> dict[str, Any]:
    return {
        "name": _clip(place.name),
        "variants": [_clip(variant) for variant in variants],
        "lon": place.lon,
        "lat": place.lat,
        "heritage_key": place.heritage_key,
        "blocked_qids": sorted(place.blocked_qids)[:_EVIDENCE_CANDIDATES_MAX],
    }


def decide_match(
    place: WikipediaPlace,
    geo_candidates: Sequence[GeoCandidate],
    entities: Mapping[str, WikidataEntity],
) -> MatchDecision:
    """장소 하나를 판정한다(ADR-131 §4 — 규칙 판 :data:`WIKIPEDIA_MATCH_RULE_VERSION`).

    ``entities``는 문서 제목 → Wikidata 항목(Wikidata를 묻지 않은 후보는 없다). 다른 장소와의
    QID 충돌은 여기서 보지 않는다 — :func:`~kortravelmap.core.wikipedia_match.resolve_qid_conflict`.
    """
    variants = place_name_variants(place.name, place.address_text)
    evidence: dict[str, Any] = {
        "rule": WIKIPEDIA_MATCH_RULE_VERSION,
        "place": _place_evidence(place, variants),
        "candidates": [],
    }
    if place.lon is None or place.lat is None:
        return MatchDecision("unmatched", "no_coordinate", evidence=evidence)
    if not variants:
        return MatchDecision("unmatched", "no_name", evidence=evidence)

    geo_by_title = {candidate.title: candidate for candidate in geo_candidates}
    wanted_heritage = (
        heritage_key_to_wikidata(place.heritage_key) if place.heritage_key else None
    )
    rows: list[dict[str, Any]] = []
    identifier_hits: list[tuple[WikidataEntity, float | None]] = []
    passing: list[tuple[float, WikidataEntity]] = []
    seen_qids: set[str] = set()
    for title, geo in geo_by_title.items():
        entity = entities.get(title)
        row: dict[str, Any] = {
            "title": _clip(title),
            "geo_distance_m": round(geo.distance_m, 1),
        }
        rows.append(row)
        if entity is None:
            row["verdict"] = "no_wikidata"
            continue
        if entity.qid in seen_qids:
            row["verdict"] = "duplicate_qid"
            continue
        seen_qids.add(entity.qid)
        distance = _distance_m(place, entity, geo)
        names = [entity.title, *([entity.label] if entity.label else []), *entity.aliases]
        score = name_score(variants, names)
        wide = any(p31 in WIDE_P31 for p31 in entity.p31)
        row.update(
            {
                "qid": entity.qid,
                "distance_m": None if distance is None else round(distance, 1),
                "name_score": round(score, 4),
                "p31": list(entity.p31[:_EVIDENCE_P31_MAX]),
                "wide": wide,
            }
        )
        if entity.qid in place.blocked_qids:
            row["verdict"] = "blocked"
            continue
        if wanted_heritage is not None and wanted_heritage in entity.heritage_ids:
            if distance is not None and distance > _IDENTIFIER_MAX_DISTANCE_M:
                row["verdict"] = "identifier_far"
                continue
            identifier_hits.append((entity, distance))
            row["verdict"] = "identifier"
            continue
        rejected = [REJECTED_P31[p] for p in entity.p31 if p in REJECTED_P31]
        if not entity.p31:
            row["verdict"] = "no_type"
            continue
        if rejected:
            row["verdict"] = "rejected_type:" + ",".join(sorted(set(rejected)))
            continue
        if distance is None:
            row["verdict"] = "no_distance"
            continue
        matched_name = _exact_name(variants, names)
        if matched_name is None:
            sibling = _closest_sibling(variants, names)
            if sibling is not None:
                row["verdict"] = f"sibling_{sibling}"
            elif score >= _NEAR_NAME_SCORE:
                row["verdict"] = "near_name"
            else:
                row["verdict"] = "name_mismatch"
            continue
        conflict = name_qualifier_conflict(place.name, matched_name)
        if conflict is not None:
            row["verdict"] = conflict
            continue
        limit = _WIDE_RADIUS_M if wide else _POINT_RADIUS_M
        if distance > limit:
            row["verdict"] = "too_far"
            continue
        row["verdict"] = "passed"
        passing.append((distance, entity))

    evidence["candidates"] = rows[:_EVIDENCE_CANDIDATES_MAX]
    evidence["candidate_count"] = len(rows)

    if identifier_hits:
        qids = {entity.qid for entity, _ in identifier_hits}
        if len(qids) > 1:
            evidence["identifier_qids"] = sorted(qids)
            return MatchDecision("ambiguous", "identifier_multiple", evidence=evidence)
        entity, distance = identifier_hits[0]
        return MatchDecision(
            "matched",
            "identifier",
            qid=entity.qid,
            title=entity.title,
            method="identifier",
            distance_m=distance,
            evidence=evidence,
        )
    if not passing:
        reason = "no_candidate" if not rows else "below_threshold"
        return MatchDecision("unmatched", reason, evidence=evidence)
    passing.sort(key=lambda item: (item[0], item[1].qid))
    top_distance, top = passing[0]
    if len(passing) > 1:
        second_distance, second = passing[1]
        clear_by_distance = (
            second_distance >= top_distance * _AMBIGUITY_DISTANCE_RATIO
            and second_distance - top_distance >= _AMBIGUITY_DISTANCE_GAP_M
        )
        if not clear_by_distance:
            evidence["tied_qids"] = [top.qid, second.qid]
            return MatchDecision("ambiguous", "ambiguous_candidates", evidence=evidence)
    return MatchDecision(
        "matched",
        "exact_name",
        qid=top.qid,
        title=top.title,
        method="exact_name",
        distance_m=top_distance,
        evidence=evidence,
    )


def _claim_values(claims: Mapping[str, Any], prop: str) -> list[Any]:
    values: list[Any] = []
    for claim in claims.get(prop, []) or []:
        if not isinstance(claim, Mapping) or claim.get("rank") == "deprecated":
            continue
        snak = claim.get("mainsnak")
        if not isinstance(snak, Mapping) or snak.get("snaktype") != "value":
            continue
        datavalue = snak.get("datavalue")
        if isinstance(datavalue, Mapping):
            values.append(datavalue.get("value"))
    return values


def parse_wbgetentities(payload: Mapping[str, Any]) -> dict[str, WikidataEntity]:
    """Wikidata ``wbgetentities``(``sites=kowiki``) 응답 → 한국어 문서 제목 → 항목.

    없는 문서(``missing``)·kowiki sitelink 없는 항목은 뺀다. 좌표는 지구(Q2) 좌표만 읽는다.
    """
    entities = payload.get("entities")
    if not isinstance(entities, Mapping):
        raise ValueError("wbgetentities 응답에 entities가 없다")
    result: dict[str, WikidataEntity] = {}
    for qid, entity in entities.items():
        if not isinstance(entity, Mapping) or "missing" in entity:
            continue
        if not _QID.fullmatch(str(qid)):
            continue
        sitelink = (entity.get("sitelinks") or {}).get("kowiki")
        if not isinstance(sitelink, Mapping) or not sitelink.get("title"):
            continue
        title = str(sitelink["title"])
        claims = entity.get("claims") or {}
        p31 = tuple(
            str(value["id"])
            for value in _claim_values(claims, "P31")
            if isinstance(value, Mapping) and isinstance(value.get("id"), str)
        )
        lat = lon = None
        for value in _claim_values(claims, "P625"):
            if (
                isinstance(value, Mapping)
                and str(value.get("globe", "")).endswith("/Q2")
                and isinstance(value.get("latitude"), int | float)
                and isinstance(value.get("longitude"), int | float)
            ):
                lat, lon = float(value["latitude"]), float(value["longitude"])
                break
        heritage_ids = tuple(
            str(value) for value in _claim_values(claims, "P14061") if isinstance(value, str)
        )
        label_value = ((entity.get("labels") or {}).get("ko") or {}).get("value")
        aliases = tuple(
            str(alias["value"])
            for alias in (entity.get("aliases") or {}).get("ko", []) or []
            if isinstance(alias, Mapping) and isinstance(alias.get("value"), str)
        )
        result[title] = WikidataEntity(
            qid=str(qid),
            title=title,
            label=str(label_value) if isinstance(label_value, str) else None,
            aliases=aliases,
            p31=p31,
            lat=lat,
            lon=lon,
            heritage_ids=heritage_ids,
        )
    return result


@dataclass(frozen=True, slots=True)
class RevisionStatus:
    """문서 하나의 현재 상태(``prop=info|revisions`` 한 행).

    ``missing``은 삭제·없는 문서(확정 관측), ``redirect``는 다른 문서로 넘겨주기가 된 문서다.
    ``revision_id``·``timestamp``는 그 문서(넘겨주기면 넘겨주기 문서 자신)의 최신 판이다.
    """

    title: str
    missing: bool = False
    redirect: bool = False
    revision_id: int | None = None
    timestamp: datetime | None = None
    url: str | None = None


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def parse_revision_status(
    payload: Mapping[str, Any], titles: Sequence[str]
) -> dict[str, RevisionStatus]:
    """``action=query&prop=info|revisions``(``formatversion=2``) 응답 → 요청 제목 → 상태.

    요청한 제목이 응답에 없거나 모양이 다르면 ``ValueError``다(일시 오류로 다룬다 — 지우지 않는다).
    ``normalized``가 있으면 요청 제목으로 되돌린다.
    """
    query = payload.get("query")
    if not isinstance(query, Mapping):
        raise ValueError("revision 응답에 query가 없다")
    renamed: dict[str, str] = {}
    for item in query.get("normalized") or []:
        if isinstance(item, Mapping) and isinstance(item.get("from"), str):
            renamed[str(item.get("to"))] = str(item["from"])
    pages = query.get("pages")
    if not isinstance(pages, list):
        raise ValueError("revision 응답에 pages 목록이 없다")
    result: dict[str, RevisionStatus] = {}
    for page in pages:
        if not isinstance(page, Mapping) or not isinstance(page.get("title"), str):
            raise ValueError("revision 응답의 page 모양이 다르다")
        title = str(page["title"])
        requested = renamed.get(title, title)
        if page.get("missing") or page.get("invalid"):
            # 잘못된 제목도 확정 관측이다(그 제목의 문서는 있을 수 없다) — 없는 문서와 같게 다룬다.
            result[requested] = RevisionStatus(title=title, missing=True)
            continue
        revisions = page.get("revisions")
        revision = revisions[0] if isinstance(revisions, list) and revisions else None
        revision_id = revision.get("revid") if isinstance(revision, Mapping) else None
        timestamp = (
            _parse_timestamp(revision.get("timestamp")) if isinstance(revision, Mapping) else None
        )
        url = page.get("fullurl")
        if not isinstance(revision_id, int) or revision_id <= 0 or timestamp is None:
            raise ValueError(f"revision 응답에 판 번호·시각이 없다: {title}")
        result[requested] = RevisionStatus(
            title=title,
            redirect=bool(page.get("redirect")),
            revision_id=revision_id,
            timestamp=timestamp,
            url=url if isinstance(url, str) else None,
        )
    missing_titles = [title for title in titles if title not in result]
    if missing_titles:
        raise ValueError(f"revision 응답에 요청 제목이 없다: {len(missing_titles)}건")
    return result


FreshnessAction = Literal[
    "unchanged", "fetch", "unsettled", "missing", "redirect", "redirect_unsettled"
]


def classify_freshness(
    status: RevisionStatus,
    *,
    stored_revision_id: int | None,
    now: datetime,
    settle: timedelta,
) -> FreshnessAction:
    """저장된 요약과 문서의 현재 상태를 견줘 할 일을 정한다(ADR-131 §5).

    - ``missing`` — 삭제(확정) → 요약을 지운다.
    - ``redirect`` — 넘겨주기가 된 지 ``settle`` 넘게 지났다 → 요약을 지우고 재판정을 요청한다.
      아직이면 ``redirect_unsettled``(반달리즘일 수 있다 — 기다린다).
    - ``unchanged`` — 저장한 판이 최신이다.
    - ``unsettled`` — 새 판이 ``settle``보다 어리다(반달리즘 회피 — 받지 않고 기존 요약 유지).
    - ``fetch`` — 새 판(또는 요약 없음)이고 충분히 묵었다 → 본문을 받는다.
    """
    if status.missing:
        return "missing"
    settled = status.timestamp is not None and status.timestamp <= now - settle
    if status.redirect:
        return "redirect" if settled else "redirect_unsettled"
    if stored_revision_id is not None and status.revision_id == stored_revision_id:
        return "unchanged"
    return "fetch" if settled else "unsettled"


def clean_extract(text: str | None) -> str | None:
    """소개 단락 평문 정리 — 줄바꿈 통일·앞뒤 공백·3줄 이상 빈 줄 접기만(원문 그대로)."""
    if text is None:
        return None
    cleaned = _BLANK_LINES.sub("\n\n", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    return cleaned or None


def revision_permalink(revision_id: int) -> str:
    """한국어 위키백과 판 영구 링크."""
    return f"https://ko.wikipedia.org/w/index.php?oldid={revision_id}"


def build_wikipedia_supplement(
    *,
    title: str,
    qid: str,
    revision_id: int,
    revision_timestamp: datetime,
    source_url: str,
    extract: str | None,
    retrieved_at: datetime,
) -> WikipediaVisitorSupplement | None:
    """받은 판 → :class:`WikipediaVisitorSupplement`. 소개 단락이 비면 ``None``(담지 않는다)."""
    description = clean_extract(extract)
    if description is None:
        return None
    return WikipediaVisitorSupplement(
        source="wikipedia",
        title=title,
        source_url=source_url,
        revision_id=revision_id,
        revision_url=revision_permalink(revision_id),
        revision_timestamp=revision_timestamp,
        wikidata_id=qid,
        attribution=wikipedia_attribution(title),
        license=cc_by_sa_4_0_license(),
        description=description,
        retrieved_at=retrieved_at,
    )
