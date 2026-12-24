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

**원천 형식 변경(schema drift)은 조용히 넘기지 않는다.** Map이 직접 읽는 응답(``wbgetentities``·
``prop=info|revisions``)과 라이브러리가 읽기 전에 Map이 확인하는 응답(``geosearch``·``extracts`` —
라이브러리는 없는 키를 ``0``·빈 결과로 채운다)은 "필드 → 원천 키" 표(``_*_FIELDS``)로 검사한다.
응답에 행이 있는데 어떤 필드의 키가 **모든 행에서** 없거나(희소 필드가 아니다), 판정에 바로 쓰이는
필드(``geosearch``의 ``dist`` 등)가 **한 행이라도** 없으면 :class:`WikimediaSchemaDriftError`다.
값이 비어 있는 것(``aliases: {}``)은 정상이다 — 키가 없는 것만 형식 변경으로 본다.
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

from kortravelmap.core.iso_datetime import parse_iso_datetime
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
    "WikimediaSchemaDriftError",
    "WikipediaPlace",
    "bound_evidence",
    "build_wikipedia_supplement",
    "check_extracts_payload",
    "check_geosearch_payload",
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

_UNSEEN_KEYS_MAX: Final = 8
_SUBJECT_MAX: Final = 255


class WikimediaSchemaDriftError(ValueError):
    """Wikimedia 응답 형식이 Map이 읽는 형식과 다르다(원천 형식 변경 의심 — schema drift).

    ``ValueError`` 하위다(응답 모양 오류). 적재 job은 이 예외를 장소 하나의 일시 실패로 넘기지 않고
    run을 멈춘다 — 형식 변경은 다음 장소에서도 똑같이 틀리고, 조용히 넘기면 후보 0건·거리 0m 같은
    틀린 값이 판정을 바꾼다. 메시지·속성에는 엔드포인트·없는 필드·처음 보는 키 이름만 담고 값은 담지
    않는다.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        missing: Sequence[str],
        unseen_keys: Iterable[str] = (),
        detail: str = "",
        subject: str | None = None,
    ) -> None:
        self.endpoint = endpoint
        self.missing_fields = tuple(missing)
        self.unseen_keys = tuple(sorted({str(key) for key in unseen_keys}))[:_UNSEEN_KEYS_MAX]
        self.detail = detail
        #: 공개 식별자 — 응답에서 처음 어긋난 문서 제목·QID(값이 아니라 어느 행인지). 적재 job이
        #: ``feature_id`` 등을 :meth:`add_context`로 더한다. 필드 값은 싣지 않는다.
        self.context: dict[str, str] = {}
        if subject:
            self.context["subject"] = subject[:_SUBJECT_MAX]
        super().__init__(endpoint)

    def add_context(self, **identifiers: str | None) -> None:
        """공개 식별자(``feature_id``·제목 등)를 더한다 — 이미 있는 키는 덮지 않는다."""
        for key, value in identifiers.items():
            if value and key not in self.context:
                self.context[key] = str(value)[:_SUBJECT_MAX]

    def __str__(self) -> str:
        message = (
            f"Wikimedia 응답 형식 변경 의심({self.endpoint}): 없는 필드 {list(self.missing_fields)}"
        )
        if self.detail:
            message += f" — {self.detail}"
        if self.unseen_keys:
            message += f"; 처음 보는 키 {list(self.unseen_keys)}"
        if self.context:
            message += "; " + ", ".join(f"{key}={value}" for key, value in self.context.items())
        return message


#: ``wbgetentities`` 항목(없는 문서 제외)이 보내는 필드 → 응답 키. ``props``로 청한 넷은 한국어 값이
#: 없어도 빈 객체로 온다(``aliases: {}`` — 2026-12-02 공개 API로 확인). 그래서 **항목마다** 넷이
#: 다 있어야 한다(희소 필드가 아니다).
_WBGETENTITIES_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "labels": ("labels",),
    "aliases": ("aliases",),
    "claims": ("claims",),
    "sitelinks": ("sitelinks",),
}
_WBGETENTITIES_KNOWN: Final = frozenset({"type", "id", "missing", "site", "title"})

#: ``list=geosearch`` 행의 필드 → 응답 키. 라이브러리(Wikipedia-API 0.16.0)는 없는 ``dist``·
#: ``lat``·``lon``을 ``0``으로 채운다 — 거리 0m는 500m 반경을 통과하므로 ``title``·``dist``는
#: **행마다** 본다.
_GEOSEARCH_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "title": ("title",),
    "dist": ("dist",),
    "lat": ("lat",),
    "lon": ("lon",),
}
_GEOSEARCH_EVERY_ROW: Final = frozenset({"title", "dist"})
_GEOSEARCH_KNOWN: Final = frozenset({"pageid", "ns", "primary"})

#: ``prop=extracts`` 문서(없는·잘못된 제목 제외) → 응답 키. 라이브러리는 ``extract``가 없으면
#: ``KeyError``를 내지만, Map이 먼저 형식 변경으로 이름 붙인다.
_EXTRACTS_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "title": ("title",),
    "extract": ("extract",),
}
_EXTRACTS_KNOWN: Final = frozenset({"pageid", "ns", "missing", "invalid"})

#: ``prop=info|revisions``(``inprop=url``) 문서(없는·잘못된 제목 제외) → 응답 키. 셋 다 청한 값이라
#: 있는 문서면 늘 온다. ``redirect``는 넘겨주기일 때만 오는 희소 키라 검사에서 뺀다.
_REVISION_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "title": ("title",),
    "fullurl": ("fullurl",),
    "revisions": ("revisions",),
}
_REVISION_KNOWN: Final = frozenset(
    {
        "pageid", "ns", "contentmodel", "pagelanguage", "pagelanguagehtmlcode",
        "pagelanguagedir", "touched", "lastrevid", "length", "redirect", "editurl",
        "canonicalurl", "missing", "invalid", "invalidreason",
    }
)


def _check_fields(
    endpoint: str,
    rows: Sequence[Mapping[str, Any]],
    fields: Mapping[str, tuple[str, ...]],
    *,
    known: frozenset[str] = frozenset(),
    every_row: frozenset[str] = frozenset(),
    subjects: Sequence[str | None] | None = None,
) -> None:
    """응답 행들의 필드 키 검사 — 행이 없으면 보지 않는다.

    필드의 키가 모든 행에서 없으면(일부 행에만 없으면 희소 필드다), ``every_row`` 필드는 한 행이라도
    없으면 :class:`WikimediaSchemaDriftError`. ``subjects``는 행마다의 공개 식별자(제목·QID)다 —
    처음 어긋난 행의 것을 예외에 싣는다.
    """
    if not rows:
        return
    missing: list[str] = []
    first_bad: int | None = None
    for name, keys in fields.items():
        present = [any(key in row for key in keys) for row in rows]
        if not any(present) or (name in every_row and not all(present)):
            missing.append(name if keys == (name,) else f"{name}({'|'.join(keys)})")
            bad = present.index(False)
            first_bad = bad if first_bad is None else min(first_bad, bad)
    if missing:
        expected = known | {key for keys in fields.values() for key in keys}
        unseen = {key for row in rows for key in row if key not in expected}
        subject = None
        if first_bad is not None:
            if subjects is not None:
                subject = subjects[first_bad]
            elif isinstance(rows[first_bad].get("title"), str):
                subject = str(rows[first_bad]["title"])
        raise WikimediaSchemaDriftError(
            endpoint, missing=missing, unseen_keys=unseen, subject=subject
        )


def _query_block(payload: object, endpoint: str) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise WikimediaSchemaDriftError(
            endpoint, missing=["(object)"], detail="응답이 객체가 아니다"
        )
    query = payload.get("query")
    if not isinstance(query, Mapping):
        raise WikimediaSchemaDriftError(
            endpoint, missing=["query"], unseen_keys=payload.keys(), detail="응답에 query가 없다"
        )
    return query


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def check_geosearch_payload(payload: object) -> None:
    """``list=geosearch`` 응답을 라이브러리가 읽기 전에 확인한다(빈 목록은 정상 — 후보 0건).

    Wikipedia-API는 ``query``·``geosearch``가 없으면 후보 0건으로, 행의 ``dist``가 없으면 거리 0m로
    읽는다. 둘 다 판정을 조용히 바꾸므로 여기서 :class:`WikimediaSchemaDriftError`로 막는다.
    """
    query = _query_block(payload, "geosearch")
    rows = query.get("geosearch")
    if not isinstance(rows, list):
        raise WikimediaSchemaDriftError(
            "geosearch", missing=["query.geosearch"], unseen_keys=query.keys()
        )
    if not all(isinstance(row, Mapping) for row in rows):
        raise WikimediaSchemaDriftError("geosearch", missing=["(row)"], detail="행이 객체가 아니다")
    _check_fields(
        "geosearch", rows, _GEOSEARCH_FIELDS, known=_GEOSEARCH_KNOWN, every_row=_GEOSEARCH_EVERY_ROW
    )
    for row in rows:
        if not (isinstance(row["title"], str) and _is_number(row["dist"])):
            raise WikimediaSchemaDriftError(
                "geosearch",
                missing=["title|dist"],
                detail="title이 문자열이 아니거나 dist가 숫자가 아니다",
                subject=row["title"] if isinstance(row["title"], str) else None,
            )


def check_extracts_payload(payload: object) -> tuple[str, ...]:
    """``prop=extracts``(형식판 1) 응답을 라이브러리가 읽기 전에 확인한다.

    돌려주는 값은 따라간 넘겨주기의 원 제목들이다.

    없는 문서(``missing``)·잘못된 제목(``invalid``)은 정상 관측이다 — 라이브러리가 빈 문자열로
    돌려주고, 적재 job의 판 재확인이 삭제로 다룬다. 있는 문서에 ``extract``가 없으면 형식 변경이다.

    라이브러리는 모든 질의에 ``redirects=1``을 붙인다 — 넘겨주기가 된 문서를 물으면 대상 문서의
    도입부를 준다. 그 흔적(``query.redirects``의 ``from``)을 돌려준다; 비어 있지 않으면 적재 job은
    싣지 않는다.
    """
    query = _query_block(payload, "extracts")
    pages = query.get("pages")
    if not isinstance(pages, Mapping) or not pages:
        raise WikimediaSchemaDriftError(
            "extracts", missing=["query.pages"], unseen_keys=query.keys()
        )
    if not all(isinstance(page, Mapping) for page in pages.values()):
        raise WikimediaSchemaDriftError(
            "extracts", missing=["(page)"], detail="문서가 객체가 아니다"
        )
    present = [page for page in pages.values() if "missing" not in page and "invalid" not in page]
    _check_fields(
        "extracts",
        present,
        _EXTRACTS_FIELDS,
        known=_EXTRACTS_KNOWN,
        every_row=frozenset({"extract"}),
    )
    for page in present:
        if not isinstance(page["extract"], str):
            raise WikimediaSchemaDriftError(
                "extracts",
                missing=["extract"],
                detail="extract가 문자열이 아니다",
                subject=page["title"] if isinstance(page["title"], str) else None,
            )
    redirects = query.get("redirects")
    if redirects is None:
        return ()
    if not isinstance(redirects, list) or not all(
        isinstance(item, Mapping)
        and isinstance(item.get("from"), str)
        and isinstance(item.get("to"), str)
        for item in redirects
    ):
        raise WikimediaSchemaDriftError(
            "extracts", missing=["redirects.from|to"], detail="redirects 모양이 다르다"
        )
    return tuple(str(item["from"]) for item in redirects)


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


def _wb_drift(
    detail: str, *, missing: str, subject: str | None = None
) -> WikimediaSchemaDriftError:
    return WikimediaSchemaDriftError(
        "wbgetentities", missing=[missing], detail=detail, subject=subject
    )


def _wb_mapping(value: object, field_name: str) -> Mapping[str, Any]:
    """항목의 객체 필드 — 없거나 빈 값(``{}``·PHP 빈 배열 ``[]``)은 빈 객체, 그 밖의 모양은
    형식 변경.

    키가 없는 것 자체는 :func:`_check_fields`가 응답 단위로 먼저 본다(일부 항목에만 없으면 희소).
    """
    if value is None or value == []:
        return {}
    if not isinstance(value, Mapping):
        raise _wb_drift(f"{field_name}가 객체가 아니다", missing=field_name)
    return value


def _claim_values(claims: Mapping[str, Any], prop: str) -> list[Any]:
    """속성 하나의 값들(``deprecated`` 순위·값 없음 ``novalue``/``somevalue`` 제외).

    claim 구조(``mainsnak``·``snaktype``·``datavalue.value``)가 다르면 형식 변경이다 — 예전처럼
    건너뛰면 ``P31``이 통째로 사라져 모든 후보가 "유형 없음"으로 조용히 떨어진다.
    """
    raw = claims.get(prop)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _wb_drift(f"claims.{prop}가 목록이 아니다", missing=f"claims.{prop}")
    values: list[Any] = []
    for claim in raw:
        if not isinstance(claim, Mapping):
            raise _wb_drift(f"claims.{prop} 항목이 객체가 아니다", missing=f"claims.{prop}")
        if claim.get("rank") == "deprecated":
            continue
        snak = claim.get("mainsnak")
        if not isinstance(snak, Mapping) or not isinstance(snak.get("snaktype"), str):
            raise _wb_drift(
                f"claims.{prop}에 mainsnak.snaktype이 없다", missing="mainsnak.snaktype"
            )
        if snak["snaktype"] != "value":
            continue
        datavalue = snak.get("datavalue")
        if not isinstance(datavalue, Mapping) or "value" not in datavalue:
            raise _wb_drift(
                f"claims.{prop}의 값 snak에 datavalue.value가 없다", missing="datavalue.value"
            )
        values.append(datavalue["value"])
    return values


def _fold_title(title: str) -> str:
    return title.replace("_", " ")


def _parse_entity(qid: str, entity: Mapping[str, Any]) -> WikidataEntity:
    """항목 하나 → :class:`WikidataEntity`. 모양이 다르면 :class:`WikimediaSchemaDriftError`."""
    sitelink = _wb_mapping(entity.get("sitelinks"), "sitelinks").get("kowiki")
    if not isinstance(sitelink, Mapping) or not isinstance(sitelink.get("title"), str):
        # 제목(kowiki)으로 찾은 항목이므로 kowiki sitelink는 늘 있다 — 없으면 형식 변경이다.
        raise _wb_drift(
            "제목으로 찾은 항목에 kowiki sitelink 제목이 없다", missing="sitelinks.kowiki.title"
        )
    title = str(sitelink["title"])
    claims = _wb_mapping(entity.get("claims"), "claims")
    p31: list[str] = []
    for value in _claim_values(claims, "P31"):
        if not isinstance(value, Mapping) or not isinstance(value.get("id"), str):
            raise _wb_drift("P31 값에 id가 없다", missing="P31.id")
        p31.append(str(value["id"]))
    lat = lon = None
    for value in _claim_values(claims, "P625"):
        if not (
            isinstance(value, Mapping)
            and isinstance(value.get("globe"), str)
            and _is_number(value.get("latitude"))
            and _is_number(value.get("longitude"))
        ):
            raise _wb_drift("P625 값에 globe·latitude·longitude가 없다", missing="P625")
        if str(value["globe"]).endswith("/Q2"):
            lat, lon = float(value["latitude"]), float(value["longitude"])
            break
    heritage_ids: list[str] = []
    for value in _claim_values(claims, "P14061"):
        if not isinstance(value, str):
            raise _wb_drift("P14061 값이 문자열이 아니다", missing="P14061")
        heritage_ids.append(value)
    label = _wb_mapping(_wb_mapping(entity.get("labels"), "labels").get("ko"), "labels.ko")
    label_value = label.get("value")
    if label and not isinstance(label_value, str):
        raise _wb_drift("labels.ko에 value가 없다", missing="labels.ko.value")
    alias_rows = _wb_mapping(entity.get("aliases"), "aliases").get("ko") or []
    if not isinstance(alias_rows, list) or not all(
        isinstance(alias, Mapping) and isinstance(alias.get("value"), str)
        for alias in alias_rows
    ):
        raise _wb_drift("aliases.ko가 value 객체의 목록이 아니다", missing="aliases.ko.value")
    return WikidataEntity(
        qid=qid,
        title=title,
        label=str(label_value) if isinstance(label_value, str) else None,
        aliases=tuple(str(alias["value"]) for alias in alias_rows),
        p31=tuple(p31),
        lat=lat,
        lon=lon,
        heritage_ids=tuple(heritage_ids),
    )


def parse_wbgetentities(
    payload: Mapping[str, Any], *, titles: Sequence[str]
) -> dict[str, WikidataEntity]:
    """Wikidata ``wbgetentities``(``sites=kowiki``) 응답 → 한국어 문서 제목 → 항목.

    ``titles``는 요청한 제목이다. 응답은 요청 제목마다 항목(그 kowiki sitelink 제목) 또는 없는
    문서 표시(``missing`` — 넘겨주기 제목도 여기로 온다, 2026-12-02 확인)를 하나씩 담는다. 하나라도
    빠지면, 제목으로 찾은 항목에 kowiki sitelink가 없으면, claim 구조가 다르면
    :class:`WikimediaSchemaDriftError`다(예전에는 건너뛰어 후보가 "Wikidata 없음"으로 조용히
    떨어졌다). 좌표는 지구(Q2) 좌표만 읽는다.
    """
    entities = payload.get("entities")
    if not isinstance(entities, Mapping):
        raise WikimediaSchemaDriftError(
            "wbgetentities",
            missing=["entities"],
            unseen_keys=payload.keys(),
            detail="wbgetentities 응답에 entities가 없다",
        )
    accounted: set[str] = set()
    rows: list[tuple[str, Mapping[str, Any]]] = []
    for key, entity in entities.items():
        if not isinstance(entity, Mapping):
            raise _wb_drift("항목이 객체가 아니다", missing="(entity)")
        if "missing" in entity:
            if isinstance(entity.get("title"), str):
                accounted.add(_fold_title(str(entity["title"])))
            continue
        if not _QID.fullmatch(str(key)):
            raise _wb_drift("항목 키가 QID 모양이 아니다", missing="(qid)", subject=str(key))
        rows.append((str(key), entity))
    _check_fields(
        "wbgetentities",
        [entity for _, entity in rows],
        _WBGETENTITIES_FIELDS,
        known=_WBGETENTITIES_KNOWN,
        every_row=frozenset(_WBGETENTITIES_FIELDS),
        subjects=[qid for qid, _ in rows],
    )
    result: dict[str, WikidataEntity] = {}
    for qid, entity in rows:
        try:
            parsed = _parse_entity(qid, entity)
        except WikimediaSchemaDriftError as exc:
            exc.add_context(subject=qid)
            raise
        accounted.add(_fold_title(parsed.title))
        result[parsed.title] = parsed
    unaccounted = [title for title in titles if _fold_title(title) not in accounted]
    if unaccounted:
        raise WikimediaSchemaDriftError(
            "wbgetentities",
            missing=["entities(요청 제목)"],
            detail=f"요청 제목 {len(unaccounted)}건이 항목에도 없는 문서 표시에도 없다",
            subject=unaccounted[0],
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
        parsed = parse_iso_datetime(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def parse_revision_status(
    payload: Mapping[str, Any], titles: Sequence[str]
) -> dict[str, RevisionStatus]:
    """``action=query&prop=info|revisions``(``formatversion=2``) 응답 → 요청 제목 → 상태.

    요청한 제목이 응답에 없거나 모양이 다르면 :class:`WikimediaSchemaDriftError`
    (``ValueError`` 하위)다 — 지우지 않는다. ``normalized``가 있으면 요청 제목으로 되돌린다. 있는
    문서는 ``inprop=url``로 청한 ``fullurl``과 최신 판(``revid``·``timestamp``)이 늘 있다 — 없으면
    형식 변경이다(예전에는 ``fullurl``이 없으면 조용히 제목으로 URL을 만들었다).
    """
    endpoint = "info|revisions"
    query = payload.get("query")
    if not isinstance(query, Mapping):
        raise WikimediaSchemaDriftError(
            endpoint,
            missing=["query"],
            unseen_keys=payload.keys(),
            detail="revision 응답에 query가 없다",
        )
    renamed: dict[str, str] = {}
    normalized = query.get("normalized") or []
    if not isinstance(normalized, list):
        raise WikimediaSchemaDriftError(endpoint, missing=["normalized"], detail="목록이 아니다")
    for item in normalized:
        if not (
            isinstance(item, Mapping)
            and isinstance(item.get("from"), str)
            and isinstance(item.get("to"), str)
        ):
            raise WikimediaSchemaDriftError(
                endpoint, missing=["normalized.from|to"], detail="normalized 항목 모양이 다르다"
            )
        renamed[str(item["to"])] = str(item["from"])
    pages = query.get("pages")
    if not isinstance(pages, list):
        raise WikimediaSchemaDriftError(
            endpoint, missing=["query.pages"], detail="revision 응답에 pages 목록이 없다"
        )
    if not all(isinstance(page, Mapping) and isinstance(page.get("title"), str) for page in pages):
        raise WikimediaSchemaDriftError(
            endpoint, missing=["title"], detail="revision 응답의 page 모양이 다르다"
        )
    present = [page for page in pages if not (page.get("missing") or page.get("invalid"))]
    _check_fields(
        endpoint,
        present,
        _REVISION_FIELDS,
        known=_REVISION_KNOWN,
        every_row=frozenset(_REVISION_FIELDS),
    )
    result: dict[str, RevisionStatus] = {}
    for page in pages:
        title = str(page["title"])
        requested = renamed.get(title, title)
        if page.get("missing") or page.get("invalid"):
            # 잘못된 제목도 확정 관측이다(그 제목의 문서는 있을 수 없다) — 없는 문서와 같게 다룬다.
            result[requested] = RevisionStatus(title=title, missing=True)
            continue
        revisions = page["revisions"]
        revision = revisions[0] if isinstance(revisions, list) and revisions else None
        revision_id = revision.get("revid") if isinstance(revision, Mapping) else None
        timestamp = (
            _parse_timestamp(revision.get("timestamp")) if isinstance(revision, Mapping) else None
        )
        url = page["fullurl"]
        if not isinstance(revision_id, int) or revision_id <= 0 or timestamp is None:
            raise WikimediaSchemaDriftError(
                endpoint,
                missing=["revisions.revid|timestamp"],
                detail="revision 응답에 판 번호·시각이 없다",
                subject=title,
            )
        if not isinstance(url, str):
            raise WikimediaSchemaDriftError(
                endpoint, missing=["fullurl"], detail="문자열이 아니다", subject=title
            )
        redirect = page.get("redirect", False)
        if not isinstance(redirect, bool):
            raise WikimediaSchemaDriftError(
                endpoint, missing=["redirect"], detail="bool이 아니다", subject=title
            )
        result[requested] = RevisionStatus(
            title=title,
            redirect=redirect,
            revision_id=revision_id,
            timestamp=timestamp,
            url=url,
        )
    missing_titles = [title for title in titles if title not in result]
    if missing_titles:
        raise WikimediaSchemaDriftError(
            endpoint,
            missing=["pages(요청 제목)"],
            detail=f"revision 응답에 요청 제목이 없다: {len(missing_titles)}건",
            subject=missing_titles[0],
        )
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
