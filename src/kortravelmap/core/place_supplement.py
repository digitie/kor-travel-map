"""장소 보조 자료 — 다른 기관의 자료를 이미 있는 장소에 붙이는 규칙(순수 함수).

새 장소를 만들지 않는다. 자료마다 정한 근거(원천 번호, 주소, 좌표, 시군구)가 맞을 때만 붙이고,
이름만 같은 것은 붙이지 않는다. 맞는 장소가 서로 떨어져 여럿이면 ``ambiguous``로 남기고, 없으면
``unattached``로 남긴다. 못 붙인 까닭은 수로 셀 수 있게 ``reason``에 적는다.

같은 이름으로 볼지는 DB가 검색과 같은 접기 키로 고른다(``infra.place_supplement_repo``). 여기서는 그
후보를 근거로 거른다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Final, Literal

from kortravelmap.core.address import normalize_korean_text
from kortravelmap.core.curation_address import parse_address_hint
from kortravelmap.core.theme_attach import GENERIC_PLACE_NAMES, haversine_m, normalize_place_name
from kortravelmap.core.venue_match import sido_family, sigungu_root

__all__ = [
    "NATIONAL_HERITAGE_KINDS",
    "SUPPLEMENT_MATCH_RULE",
    "AddressKey",
    "HeritageKey",
    "MatchProof",
    "SupplementCandidate",
    "SupplementItem",
    "SupplementMatch",
    "SupplementState",
    "address_keys",
    "heritage_key",
    "match_heritage",
    "match_supplement",
    "region_of",
    "regions_in_text",
    "summarize_matches",
]

SUPPLEMENT_MATCH_RULE: Final = "place-supplement-v1"
SAME_PLACE_RADIUS_M: Final = 300.0
"""근거가 맞는 후보가 여럿일 때 같은 장소로 보는 최대 거리(모든 쌍)."""
COORDINATE_RADIUS_M: Final = 150.0

SupplementState = Literal["attached", "ambiguous", "unattached"]
MatchProof = Literal["source_id", "address", "coordinate", "region"]


@dataclass(frozen=True, slots=True)
class AddressKey:
    """건물 하나를 가리키는 주소 — 도로명+건물번호 또는 읍면동리+번지."""

    place: str
    number: str


@dataclass(frozen=True, slots=True)
class SupplementItem:
    """보조 자료 한 건. ``payload``에는 공개해도 되는 값만 담는다."""

    source_key: str
    title: str
    payload: Mapping[str, Any]
    names: tuple[str, ...] = ()
    source_id: str | None = None
    addresses: tuple[str, ...] = ()
    sido: str | None = None
    sigungu: str | None = None
    lon: float | None = None
    lat: float | None = None
    reference_date: date | None = None
    source_url: str | None = None
    geometry: Mapping[str, Any] | None = field(default=None, repr=False)
    """EPSG:5179 MultiPolygon GeoJSON(지정 경계만)."""
    is_ready: bool = True
    """아직 상세를 받지 않은 행은 ``False``다. 공개하지 않는다."""


@dataclass(frozen=True, slots=True)
class SupplementCandidate:
    """이름이나 원천 번호로 고른 공개 장소 하나."""

    feature_id: str
    name: str
    category: str
    address: Mapping[str, Any] | None
    lon: float | None
    lat: float | None


@dataclass(frozen=True, slots=True)
class SupplementMatch:
    state: SupplementState
    feature_ids: tuple[str, ...]
    reason: str
    evidence: Mapping[str, Any]


def _nfc(value: Any) -> str:
    return normalize_korean_text(value) or "" if isinstance(value, str) else ""


# ── 지역 ──────────────────────────────────────────────────────────────────

_SIDO_TOKEN: Final = re.compile(
    r"(?<![가-힣])(?:서울특별시|(?:부산|대구|인천|광주|대전|울산)광역시|세종특별자치시|"
    r"전남광주통합특별시|(?:강원|전북|제주)특별자치도|(?:경기|강원|제주)도|"
    r"(?:충청|전라|경상)[북남]도)"
)
"""설명 글에서 찾는 시도 이름. ``세종``(임금)·``경기``처럼 다른 뜻이 있는 줄임말은 보지 않는다."""
_SIGUNGU_TOKEN: Final = re.compile(
    r"\s*(?:\[[^\]]*\]|\([^)]*\))?\s*([가-힣]{1,6}(?:시|군|구))(?=$|[\s\[(,·의에과와])"
)


def region_of(sido: str | None, sigungu: str | None) -> tuple[str | None, str | None]:
    """(시도 계열, 시군구 어근) — ``전라남도``·``전남광주통합특별시``는 같은 계열이다."""
    family = sido_family(_nfc(sido) or None)
    return family, (None if family == "세종" else sigungu_root(_nfc(sigungu) or None))


def regions_in_text(text: str | None) -> tuple[str | None, str | None]:
    """설명 글에 나온 시도와 바로 뒤 시군구. 시도가 없으면 ``(None, None)``이다.

    서로 다른 시도가 둘 이상 나오면 어느 곳인지 알 수 없어 판정하지 않는다.
    """
    value = _nfc(text)
    found = []
    for matched in _SIDO_TOKEN.finditer(value):
        tail = _SIGUNGU_TOKEN.match(value, matched.end())
        found.append(region_of(matched.group(0), tail.group(1) if tail else None))
    if len({sido for sido, _ in found}) != 1:
        return None, None
    sigungus = {sigungu for _, sigungu in found if sigungu}
    return found[0][0], (next(iter(sigungus)) if len(sigungus) == 1 else None)


def _candidate_region(address: Mapping[str, Any] | None) -> tuple[str | None, str | None]:
    if not address:
        return None, None
    regions = []
    if isinstance(address.get("sido_name"), str):
        sigungu = address.get("sigungu_name")
        regions.append(
            region_of(address["sido_name"], sigungu if isinstance(sigungu, str) else None)
        )
    for key in ("road", "legal", "admin"):
        if isinstance(address.get(key), str):
            hint = parse_address_hint(address[key])
            if hint is not None and hint.sido is not None:
                regions.append(region_of(hint.sido, hint.sigungu))
    sidos = {sido for sido, _ in regions if sido}
    sigungus = {sigungu for _, sigungu in regions if sigungu}
    if len(sidos) != 1:
        return None, None
    return next(iter(sidos)), (next(iter(sigungus)) if len(sigungus) == 1 else None)


# ── 주소 ──────────────────────────────────────────────────────────────────

_PAREN: Final = re.compile(r"[(\[（][^)\]）]*[)\]）]")
_ROAD: Final = re.compile(
    r"([가-힣A-Za-z][가-힣A-Za-z0-9·.]*(?:로|길)(?:\s?\d+(?:번|가|나|다|라)?길)?)"
    r"\s*(지하\s*)?(\d+)(?:\s*-\s*(\d+))?(?=$|[\s,.])"
)
_LOT: Final = re.compile(
    r"([가-힣][가-힣0-9]*(?:읍|면|동|리|가))\s+(산\s*)?(\d+)(?:\s*-\s*(\d+))?(?=$|[^\d층호동])"
)


def _number(prefix: str | None, main: str, sub: str | None) -> str:
    tail = f"-{int(sub)}" if sub and int(sub) else ""
    return f"{(prefix or '').replace(' ', '')}{int(main)}{tail}"


def address_keys(text: str | None) -> frozenset[AddressKey]:
    """주소 글에서 건물 하나를 가리키는 키를 뽑는다. 번호가 없는 주소는 빈 집합이다."""
    value = _PAREN.sub(" ", _nfc(text))
    keys: set[AddressKey] = set()
    for pattern in (_ROAD, _LOT):
        for matched in pattern.finditer(value):
            place = matched.group(1).replace(" ", "")
            keys.add(
                AddressKey(place, _number(matched.group(2), matched.group(3), matched.group(4)))
            )
    return frozenset(keys)


def _candidate_address_keys(address: Mapping[str, Any] | None) -> frozenset[AddressKey]:
    if not address:
        return frozenset()
    keys: frozenset[AddressKey] = frozenset()
    for key in ("road", "legal", "admin"):
        if isinstance(address.get(key), str):
            keys |= address_keys(address[key])
    return keys


# ── 판정 ──────────────────────────────────────────────────────────────────


def _spread_m(candidates: Sequence[SupplementCandidate]) -> float | None:
    worst = 0.0
    for index, left in enumerate(candidates):
        for right in candidates[index + 1 :]:
            if left.lon is None or left.lat is None or right.lon is None or right.lat is None:
                return None
            worst = max(worst, haversine_m(left.lon, left.lat, right.lon, right.lat))
    return worst


def _decide(
    candidates: Sequence[SupplementCandidate], *, method: str, by_name: int
) -> SupplementMatch:
    chosen = sorted({c.feature_id: c for c in candidates}.values(), key=lambda c: c.feature_id)
    spread = _spread_m(chosen)
    evidence = {
        "rule": SUPPLEMENT_MATCH_RULE,
        "method": method,
        "candidates": by_name,
        "accepted": len(chosen),
        "spread_m": None if spread is None else round(spread, 1),
    }
    if len(chosen) > 1 and (spread is None or spread > SAME_PLACE_RADIUS_M):
        return SupplementMatch("ambiguous", (), "several_places", evidence)
    return SupplementMatch("attached", tuple(c.feature_id for c in chosen), method, evidence)


def _unattached(reason: str, *, by_name: int = 0) -> SupplementMatch:
    return SupplementMatch(
        "unattached",
        (),
        reason,
        {"rule": SUPPLEMENT_MATCH_RULE, "method": None, "candidates": by_name, "accepted": 0},
    )


def match_supplement(
    item: SupplementItem,
    *,
    by_source_id: Sequence[SupplementCandidate],
    by_name: Sequence[SupplementCandidate],
    proofs: Sequence[MatchProof],
) -> SupplementMatch:
    """한 건을 붙일 장소를 정한다. ``proofs``에 적은 근거를 차례로 본다."""
    if "source_id" in proofs and item.source_id is not None and by_source_id:
        return _decide(by_source_id, method="source_id", by_name=len(by_source_id))
    others = [proof for proof in proofs if proof != "source_id"]
    if not others:
        return _unattached("source_id_not_found")
    if not by_name:
        return _unattached("no_same_name")
    usable = [name for name in item.names if name]
    if all(normalize_place_name(name).core in GENERIC_PLACE_NAMES for name in usable):
        return _unattached("generic_name", by_name=len(by_name))
    sido, sigungu = region_of(item.sido, item.sigungu)
    in_region = []
    for candidate in by_name:
        own_sido, own_sigungu = _candidate_region(candidate.address)
        if sido is None or own_sido != sido:
            continue
        if sigungu is not None and own_sigungu != sigungu:
            continue
        in_region.append(candidate)
    for proof in others:
        accepted: list[SupplementCandidate] = []
        if proof == "address":
            wanted = frozenset[AddressKey]().union(*(address_keys(a) for a in item.addresses))
            accepted = [c for c in in_region if wanted & _candidate_address_keys(c.address)]
        elif proof == "coordinate":
            if item.lon is not None and item.lat is not None:
                accepted = [
                    c
                    for c in by_name
                    if c.lon is not None
                    and c.lat is not None
                    and haversine_m(item.lon, item.lat, c.lon, c.lat) <= COORDINATE_RADIUS_M
                ]
        elif proof == "region":
            accepted = in_region
        if accepted:
            return _decide(accepted, method=proof, by_name=len(by_name))
    if sido is None and "region" in others:
        return _unattached("no_region", by_name=len(by_name))
    reason = "address_mismatch" if in_region and "address" in others else "region_mismatch"
    return _unattached(reason, by_name=len(by_name))


# ── 국가유산 번호 ─────────────────────────────────────────────────────────

NATIONAL_HERITAGE_KINDS: Final = frozenset({"11", "12", "13", "15", "16", "17", "18", "79", "80"})
"""번호가 전국에서 하나인 종목. 나머지는 시도마다 번호를 따로 매긴다."""

#: 행정구역이 바뀌며 달라진 시도 코드. 목록은 새 코드, 경계 파일과 연계번호는 옛 코드를 쓴다.
_CTCD_FAMILY: Final[Mapping[str, str]] = {"39": "50", "32": "51", "36": "52", "24": "52"}


@dataclass(frozen=True, slots=True)
class HeritageKey:
    kdcd: str
    asno: str
    ctcd: str

    @property
    def family(self) -> str:
        return _CTCD_FAMILY.get(self.ctcd, self.ctcd)


def heritage_key(value: str | None) -> HeritageKey | None:
    """국가유산 번호를 (종목, 지정번호, 시도)로 읽는다.

    - ``13-0001170000000-11`` — 목록의 자연키
    - ``13000117000000011``(17자리) — 지정 경계 파일의 유산코드
    - ``1331101170000``(13자리) — 포털 연계번호
    """
    text = (value or "").strip()
    parts = text.split("-")
    if len(parts) == 3 and all(parts):
        return HeritageKey(*parts)
    if not text.isdigit():
        return None
    if len(text) == 17:
        return HeritageKey(text[:2], text[2:15], text[15:])
    if len(text) == 13:
        return HeritageKey(text[0] + text[2], f"00{text[5:9]}000{text[9:]}", text[3:5])
    return None


def match_heritage(
    key: HeritageKey | None,
    title: str,
    index: Mapping[tuple[str, str], Sequence[tuple[HeritageKey, SupplementCandidate]]],
) -> list[SupplementCandidate]:
    """같은 국가유산인 장소. 시도마다 번호를 매기는 종목은 시도나 이름까지 같아야 한다."""
    if key is None:
        return []
    found = index.get((key.kdcd, key.asno), ())
    if key.kdcd in NATIONAL_HERITAGE_KINDS:
        return [candidate for _, candidate in found]
    exact = [candidate for other, candidate in found if other.family == key.family]
    if exact:
        return exact
    name = normalize_place_name(title).core
    return [c for _, c in found if name and normalize_place_name(c.name).core == name]


def summarize_matches(matches: Sequence[SupplementMatch]) -> dict[str, int]:
    """상태별·까닭별 수 — run 기록에 그대로 남긴다."""
    counts: Counter[str] = Counter({"attached": 0, "ambiguous": 0, "unattached": 0})
    for match in matches:
        counts[match.state] += 1
        if match.state != "attached":
            counts[f"{match.state}_{match.reason}"] += 1
    return dict(counts)
