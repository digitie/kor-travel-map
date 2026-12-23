"""공영주차장 파일의 행을 이미 저장된 장소와 대조해 식별값을 정한다 — 순수 함수.

원천의 관리번호는 식별값이 되지 못한다. 기관마다 같은 번호를 쓰고, 같은 기관이 번호를 다시 매기기도
한다. 그래서 식별값은 **처음 만들 때 정하고 바꾸지 않는다**. 적재할 때마다 파일의 행을 저장된 장소와
견줘 그 장소의 식별값을 쓰고, 짝이 없는 행만 새 식별값 ``기관 코드::번호::이름``을 받는다. 저장된
식별값의 번호가 지금 번호와 다를 수 있다 — 지금 번호는 원본에 있다.

단계(앞 단계를 파일 전체에 끝낸 뒤 다음으로 간다):

1. 기관·번호·이름이 같고 1km 안
2. 기관·이름이 같고 300m 안 — 번호를 다시 매긴 경우
3. 번호·이름이 같고 1km 안 — 기관 코드가 바뀌었거나, 저장된 기관 코드가 없거나, 합쳐 둔 두 행 중
   한쪽이 사라진 경우. 두 기관이 다르고 지번이나 도로명이 분명히 다르면 100m 안에서만 잇는다
4. 기관·번호와 이름 속 숫자가 같고 100m 안 — 이름이 조금 바뀐 경우("제5"와 "제6"은 다른 곳)

어느 단계든 번지까지 적힌 주소가 같으면 거리와 상관없이 인정한다. 후보가 여럿이면 서로에게 가장
가까운 짝을 고른다. 다음 후보와의 차이가 :data:`TIE_MARGIN_M`보다 작으면 고르지 않고 **보류**한다
— 그 행은 적재하지 않고 저장된 장소도 그대로 둔다.

남은 행 가운데 번호와 이름이 같고 기관이 다르며 1km 안(또는 같은 주소)인 것은 같은 시설을 두 기관이
올린 것으로 보고 합친다. 주소가 분명히 다르면 100m 안에서만 합친다 — 같은 시설도 기관마다 옆
지번으로 적는다. 결과는 입력 순서와 상관없다.

번지는 동·리·가·읍·면이나 도로 이름 바로 뒤에 오는 수다. "하늘2동", "하늘로3가", "12번길"처럼 이름에
든 수는 번지가 아니다. 주소가 분명히 다르다는 것은 지번끼리 또는 도로명끼리 견줘 다르거나, 시군구가
다른 것이다. 견줄 것이 없으면 다르다고 보지 않는다.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from kortravelmap.dto import Coordinate

from .scoring import haversine_meters

__all__ = [
    "MAX_NEW_RATIO",
    "MAX_UNMATCHED_RATIO",
    "TIE_MARGIN_M",
    "ParkingFacts",
    "ParkingMatch",
    "StoredParking",
    "match_parking_lots",
]

SAME_PLACE_M: Final = 1000.0
RENUMBERED_M: Final = 300.0
RENAMED_M: Final = 100.0
NEXT_LOT_M: Final = 100.0
"""이름과 번호가 같고 이만큼 가까우면 지번이 달라도 같은 시설로 본다."""
TIE_MARGIN_M: Final = 10.0
"""가장 가까운 후보와 다음 후보의 거리 차이가 이보다 작으면 고르지 않는다."""

MAX_NEW_RATIO: Final = 0.05
"""새 장소가 저장된 장소의 이 비율을 넘으면 적재하지 않는다."""
MAX_UNMATCHED_RATIO: Final = 0.05
"""직전 적재에서 본 장소 가운데 짝을 잃은 것이 이 비율을 넘으면 적재하지 않는다."""
_GUARD_BASELINE_MIN: Final = 20

_NOT_WORD: Final = re.compile(r"[^0-9a-z가-힣]")
_NOT_ADDRESS: Final = re.compile(r"[^0-9a-z가-힣\-]")
_LOT: Final = re.compile(
    r"(?P<unit>[0-9a-z가-힣]*(?:동|리|읍|면|로|길|\d가))\s*(?:지하\s*)?"
    r"(?P<lot>산?\s*\d+(?:\s*-\s*\d+)?)"
    r"(?:번지|호)?(?:(?=외|일원|일대)|(?![0-9a-z가-힣]|\s*-\s*\d))"
)
"""번지나 건물번호. 바로 뒤에 글자가 붙은 수("2동", "3가", "12번길", "3층")는 아니다."""
_ROAD_GAP: Final = re.compile(r"(?<=[로길])\s+(?=\d+[가-힣]{0,2}길)")
"""도로 이름 하나를 띄어 쓴 자리("하늘로 12번길"). "하늘로 12"의 수는 건물번호다."""
_DISTRICT: Final = re.compile(r"[가-힣]+(?:시|군|구)(?=\s)")
_NOT_DISTRICT: Final = ("특별시", "광역시", "특별자치시")


def _plain(value: str | None) -> str:
    return unicodedata.normalize("NFKC", value or "").lower()


def _lots(address: str) -> Iterable[tuple[str, str]]:
    """``(도로 이름, 건물번호)``와 ``("", 지번)``.

    행정동과 법정동 이름이 섞여 있어 지번은 번호만 견준다.
    """
    for found in _LOT.finditer(_ROAD_GAP.sub("", address)):
        unit, lot = found["unit"], re.sub(r"\s", "", found["lot"])
        if lot.strip("산0-"):
            yield (unit if unit.endswith(("로", "길")) else "", lot)


def _letters(value: str | None, drop: re.Pattern[str]) -> str:
    return drop.sub("", _plain(value))


@dataclass(frozen=True, slots=True)
class ParkingFacts:
    """한 주차장 행에서 대조에 쓰는 값."""

    institution: str
    number: str
    name: str
    """:meth:`of`가 정규화한 이름(글자와 숫자만)."""
    addresses: frozenset[str]
    """번지까지 적힌 주소만 든다 — 동 이름까지만 같아서는 같은 곳이라는 근거가 못 된다."""
    coord: Coordinate | None
    lots: frozenset[tuple[str, str]]
    """주소에서 뽑은 지번과 도로명 건물번호. 두 주소가 다른지 볼 때 쓴다."""
    districts: frozenset[str]
    """주소의 시군구 이름."""
    content: str
    """파일 행의 원문 정렬 JSON. 순서와 상관없이 같은 행을 고르는 마지막 기준이다."""

    @classmethod
    def of(
        cls,
        *,
        institution: str | None,
        number: str | None,
        name: str | None,
        addresses: Iterable[str | None],
        coord: Coordinate | None,
        content: str = "",
    ) -> ParkingFacts:
        plain = [_plain(address) for address in addresses]
        lots = {address: frozenset(_lots(address)) for address in plain}
        return cls(
            institution=(institution or "").strip(),
            number=(number or "").strip(),
            name=_letters(name, _NOT_WORD) or (name or "").strip(),
            addresses=frozenset(_letters(a, _NOT_ADDRESS) for a in plain if lots[a]),
            coord=coord,
            lots=frozenset[tuple[str, str]]().union(*lots.values()),
            districts=frozenset(
                name
                for address in plain
                for name in _DISTRICT.findall(address)
                if not name.endswith(_NOT_DISTRICT)
            ),
            content=content,
        )

    @property
    def order(self) -> tuple[str, str, str, str]:
        return (self.institution, self.number, self.name, self.content)


@dataclass(frozen=True, slots=True)
class StoredParking:
    """저장된 장소 하나와 그 현재 원본."""

    entity_id: str
    facts: ParkingFacts
    recent: bool
    """직전 적재에서 파일에 있던 장소인가."""


@dataclass(frozen=True, slots=True)
class ParkingMatch:
    """대조 결과. ``entity_ids``는 입력 행과 같은 순서이고 ``None``은 적재하지 않는 행이다."""

    entity_ids: tuple[str | None, ...]
    counts: Mapping[str, int]
    held_entity_ids: tuple[str, ...] = field(default=())
    """어느 행인지 정하지 못해 이번에 갱신하지 않은 저장된 장소."""

    def refusal(self) -> str | None:
        """적재하면 안 되는 까닭(없으면 ``None``). 처음 싣는 자료에는 견줄 것이 없어 보지 않는다."""
        counts = self.counts
        if counts["stored"] < _GUARD_BASELINE_MIN:
            return None
        if counts["new"] > MAX_NEW_RATIO * counts["stored"]:
            return (
                f"새 장소가 {counts['new']}곳으로 저장된 {counts['stored']}곳의 "
                f"{MAX_NEW_RATIO:.0%}를 넘는다"
            )
        if counts["recent_unmatched"] > MAX_UNMATCHED_RATIO * counts["recent"]:
            return (
                f"직전에 있던 {counts['recent']}곳 가운데 {counts['recent_unmatched']}곳이 "
                f"짝을 잃어 {MAX_UNMATCHED_RATIO:.0%}를 넘는다"
            )
        return None


def _distance(a: ParkingFacts, b: ParkingFacts) -> float | None:
    if a.coord is None or b.coord is None:
        return None
    return haversine_meters(a.coord, b.coord)


def _cost(a: ParkingFacts, b: ParkingFacts, limit: float) -> float | None:
    """같은 곳으로 볼 수 있으면 거리, 아니면 ``None``. 좌표가 없고 주소가 같으면 0이다."""
    distance = _distance(a, b)
    if a.addresses & b.addresses:
        return distance or 0.0
    return distance if distance is not None and distance <= limit else None


def _exact_cost(a: ParkingFacts, b: ParkingFacts) -> float | None:
    """기관·번호·이름이 모두 같은 짝. 좌표를 견줄 수 없으면 같은 곳으로 보되 맨 뒤로 민다."""
    if _distance(a, b) is None and not a.addresses & b.addresses:
        return SAME_PLACE_M
    return _cost(a, b, SAME_PLACE_M)


def _lots_differ(a: ParkingFacts, b: ParkingFacts) -> bool:
    """지번끼리, 도로명끼리 견줄 것이 있고 같은 것이 하나도 없는가."""
    if a.addresses & b.addresses or a.lots & b.lots:
        return False
    kinds = {bool(road) for road, _ in a.lots} & {bool(road) for road, _ in b.lots}
    return bool(kinds)


def _institution_cost(a: ParkingFacts, b: ParkingFacts) -> float | None:
    """번호와 이름만 같은 짝. 이웃 기관의 다른 시설이면 ``None``이다."""
    cost = _cost(a, b, SAME_PLACE_M)
    if cost is None or cost <= NEXT_LOT_M:
        return cost
    two_institutions = a.institution and b.institution and a.institution != b.institution
    return None if two_institutions and _lots_differ(a, b) else cost


def _digits(name: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\d+", name))


@dataclass(frozen=True, slots=True)
class _Step:
    label: str
    key: Callable[[ParkingFacts], Hashable | None]
    """같은 값끼리만 견준다. ``None``이면 이 단계에서 빠진다."""
    cost: Callable[[ParkingFacts, ParkingFacts], float | None]


_STEPS: Final = (
    _Step(
        "matched_same",
        lambda f: (f.institution, f.number, f.name) if f.institution and f.number else None,
        _exact_cost,
    ),
    _Step(
        "matched_renumbered",
        lambda f: (f.institution, f.name) if f.institution else None,
        lambda a, b: _cost(a, b, RENUMBERED_M),
    ),
    _Step(
        "matched_institution",
        lambda f: (f.number, f.name) if f.number or not f.institution else None,
        _institution_cost,
    ),
    _Step(
        "matched_renamed",
        lambda f: (
            (f.institution, f.number, _digits(f.name)) if f.institution and f.number else None
        ),
        lambda a, b: _cost(a, b, RENAMED_M),
    ),
)


def _clear_best(options: Mapping[int, float]) -> int | None:
    """다음 후보보다 뚜렷이 가까운 후보. 차이가 작으면 ``None``."""
    ranked = sorted(options.items(), key=lambda item: item[1])
    if len(ranked) > 1 and ranked[1][1] - ranked[0][1] < TIE_MARGIN_M:
        return None
    return ranked[0][0]


def _pair(
    stored: Mapping[int, ParkingFacts], rows: Mapping[int, ParkingFacts], step: _Step
) -> tuple[dict[int, int], set[int], set[int]]:
    """한 단계의 ``행 → 저장된 장소``와, 정하지 못한 행·장소."""
    buckets: dict[Hashable, list[int]] = defaultdict(list)
    for index, facts in stored.items():
        if (key := step.key(facts)) is not None:
            buckets[key].append(index)
    by_row: dict[int, dict[int, float]] = {}
    by_stored: dict[int, dict[int, float]] = defaultdict(dict)
    for index, facts in rows.items():
        for candidate in buckets.get(step.key(facts), ()):
            if (cost := step.cost(stored[candidate], facts)) is not None:
                by_row.setdefault(index, {})[candidate] = cost
                by_stored[candidate][index] = cost

    pairs: dict[int, int] = {}
    while True:
        # 한 바퀴에서 고른 짝을 한꺼번에 뺀다 — 바퀴 안의 순서가 결과에 들지 않는다.
        chosen = {
            row: best
            for row, options in by_row.items()
            if (best := _clear_best(options)) is not None and _clear_best(by_stored[best]) == row
        }
        if not chosen:
            return pairs, set(by_row), {index for options in by_row.values() for index in options}
        pairs.update(chosen)
        taken = set(chosen.values())
        by_row = {
            row: left
            for row, options in by_row.items()
            if row not in chosen and (left := {k: v for k, v in options.items() if k not in taken})
        }
        by_stored = {
            index: {row: cost for row, cost in options.items() if row not in chosen}
            for index, options in by_stored.items()
            if index not in taken
        }


def _same_facility(a: ParkingFacts, b: ParkingFacts) -> bool:
    """두 기관이 같은 번호와 이름으로 올린 한 시설인가."""
    if a.institution == b.institution or (cost := _institution_cost(a, b)) is None:
        return False
    if cost <= NEXT_LOT_M or a.addresses & b.addresses or not (a.districts and b.districts):
        return True
    return a.districts <= b.districts or b.districts <= a.districts


def _new_id(facts: ParkingFacts, taken: set[str]) -> str | None:
    """새 식별값. 이미 쓰는 값이면 주소를 붙이고, 그래도 겹치면 ``None``이다."""
    base = f"{facts.institution}::{facts.number}::{facts.name}"
    for candidate in (base, *(f"{base}::{address}" for address in sorted(facts.addresses))):
        if candidate not in taken:
            return candidate
    return None


def match_parking_lots(
    stored: Sequence[StoredParking], rows: Sequence[ParkingFacts]
) -> ParkingMatch:
    """파일의 모든 행에 식별값을 정한다. 단계와 규칙은 모듈 설명에 있다."""
    result: list[str | None] = [None] * len(rows)
    counts: dict[str, int] = {"stored": len(stored), "rows": len(rows), "merged": 0, "new": 0}

    # 같은 기관이 같은 번호와 이름으로 같은 자리에 두 번 올린 행은 하나만 견준다.
    left: dict[int, ParkingFacts] = {}
    seen: dict[tuple[str, str, str], list[ParkingFacts]] = defaultdict(list)
    for index in sorted(range(len(rows)), key=lambda i: rows[i].order):
        facts = rows[index]
        twins = seen[(facts.institution, facts.number, facts.name)]
        if any(_cost(twin, facts, TIE_MARGIN_M) is not None for twin in twins):
            counts["merged"] += 1
            continue
        twins.append(facts)
        left[index] = facts

    waiting = {index: place.facts for index, place in enumerate(stored)}
    kept: dict[tuple[str, str], list[ParkingFacts]] = defaultdict(list)
    held_stored: set[int] = set()
    held = 0
    for step in _STEPS:
        pairs, held_rows, held_now = _pair(waiting, left, step)
        counts[step.label] = len(pairs)
        for row, index in pairs.items():
            result[row] = stored[index].entity_id
            del waiting[index]
        for index in held_now:
            del waiting[index]
        held_stored |= held_now
        held += len(held_rows)
        for row in (*pairs, *held_rows):
            facts = left.pop(row)
            kept[(facts.number, facts.name)].append(facts)

    taken = {place.entity_id for place in stored}
    for index, facts in left.items():  # 위에서 정렬한 순서 그대로다
        same = kept[(facts.number, facts.name)]
        if facts.number and any(_same_facility(other, facts) for other in same):
            counts["merged"] += 1
            continue
        same.append(facts)
        entity_id = _new_id(facts, taken)
        if entity_id is None:
            held += 1
            continue
        taken.add(entity_id)
        result[index] = entity_id
        counts["new"] += 1

    counts["held"] = held
    counts["absent"] = len(waiting)
    counts["recent"] = sum(place.recent for place in stored)
    counts["recent_unmatched"] = sum(
        stored[index].recent for index in (*waiting, *held_stored)
    )
    accounted = sum(counts[step.label] for step in _STEPS) + sum(
        counts[label] for label in ("merged", "new", "held")
    )
    if accounted != len(rows):
        raise RuntimeError(f"주차장 {len(rows)}행 가운데 {accounted}행만 처리했다")
    return ParkingMatch(
        entity_ids=tuple(result),
        counts=counts,
        held_entity_ids=tuple(sorted(stored[index].entity_id for index in held_stored)),
    )
