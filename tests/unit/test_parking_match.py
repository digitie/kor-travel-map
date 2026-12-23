"""공영주차장 파일의 행과 저장된 장소의 대조(``core.parking_match``). 이름과 주소는 모두 가짜다."""

from __future__ import annotations

import random
from dataclasses import replace
from decimal import Decimal

import pytest

from kortravelmap.core.parking_match import (
    ParkingFacts,
    ParkingMatch,
    StoredParking,
    match_parking_lots,
)
from kortravelmap.dto import Coordinate

pytestmark = pytest.mark.unit

_M = Decimal("0.000009")  # 위도 약 1m


def _row(
    institution: str | None,
    number: str,
    name: str,
    *,
    north: int | None = 0,
    address: str | None = None,
    content: str = "",
) -> ParkingFacts:
    """``north``는 기준점에서 북쪽으로 몇 m인지다. ``None``이면 좌표가 없다."""
    coord = None
    if north is not None:
        coord = Coordinate(lon=Decimal("127"), lat=Decimal("37") + north * _M)
    return ParkingFacts.of(
        institution=institution,
        number=number,
        name=name,
        addresses=(address,),
        coord=coord,
        content=content,
    )


def _stored(*places: tuple[str, ParkingFacts], recent: bool = True) -> list[StoredParking]:
    return [StoredParking(entity_id, facts, recent) for entity_id, facts in places]


def _after(
    before: list[StoredParking], match: ParkingMatch, rows: list[ParkingFacts]
) -> list[StoredParking]:
    """적재한 뒤 저장된 모습 — 맞은 장소는 새 원본을 갖고, 나머지는 그대로 남는다."""
    places = {place.entity_id: replace(place, recent=False) for place in before}
    for entity_id, facts in zip(match.entity_ids, rows, strict=True):
        if entity_id is not None:
            places[entity_id] = StoredParking(entity_id, facts, True)
    return list(places.values())


def test_the_same_number_from_two_institutions_is_two_places() -> None:
    rows = [_row("A", "1-1", "가람"), _row("B", "1-1", "나루", north=9000)]
    match = match_parking_lots(_stored(("1-1", rows[1])), rows)
    # 저장돼 있던 곳은 옛 식별값을 그대로 쓰고, 덮여 있던 곳만 새로 생긴다.
    assert match.entity_ids == ("A::1-1::가람", "1-1")
    assert (match.counts["matched_same"], match.counts["new"]) == (1, 1)


def test_renumbered_places_keep_their_identity() -> None:
    stored = _stored(("n1", _row("A", "1", "샛별3")), ("n2", _row("A", "2", "샛별4", north=200)))
    # 번호가 서로 바뀌었다. 번호로 맞추면 두 장소의 내용이 뒤바뀐다.
    rows = [_row("A", "2", "샛별3"), _row("A", "1", "샛별4", north=200)]
    match = match_parking_lots(stored, rows)
    assert match.entity_ids == ("n1", "n2")
    assert match.counts["matched_renumbered"] == 2


@pytest.mark.parametrize(
    ("name", "north", "kept"),
    [
        ("가람 제5 공영주차장", 20, True),
        ("가람 제6 주차장", 0, False),  # 숫자가 다르면 다른 곳이다
        ("가람 제5 공영주차장", 150, False),
    ],
)
def test_a_small_rename_keeps_the_place(name: str, north: int, kept: bool) -> None:
    stored = _stored(("n1", _row("A", "1", "가람 제5 주차장")))
    match = match_parking_lots(stored, [_row("A", "1", name, north=north)])
    assert (match.entity_ids[0] == "n1") is kept


def test_a_place_without_a_stored_institution_is_found_by_number_and_name() -> None:
    stored = _stored(("n1", _row(None, "1", "가람")))
    assert match_parking_lots(stored, [_row("A", "1", "가람", north=500)]).entity_ids == ("n1",)
    assert match_parking_lots(stored, [_row("A", "1", "가람", north=1500)]).counts["new"] == 1


def test_a_shared_address_counts_only_with_a_lot_number() -> None:
    stored = _stored(("n1", _row("A", "1", "가람", north=None, address="가상시 하늘동 12-3")))
    near = _row("A", "9", "가람", north=None, address="가상시  하늘동 12-3")
    assert match_parking_lots(stored, [near]).entity_ids == ("n1",)
    stored = _stored(("n1", _row("A", "1", "가람", north=None, address="가상시 하늘동")))
    vague = _row("A", "9", "가람", north=None, address="가상시 하늘동")
    assert match_parking_lots(stored, [vague]).counts["new"] == 1


@pytest.mark.parametrize(
    ("address", "exact"),
    [
        ("가상시 하늘2동", False),
        ("가상시 하늘로3가", False),
        ("가상시 가온읍 샛별1리", False),
        ("가상시 하늘로12번길", False),
        ("가상시 하늘로 12번길", False),
        ("가상시 하늘동 3층", False),
        ("가상시 제3지구", False),
        ("가상시 하늘2동 0", False),
        ("가상시 하늘2동 12", True),
        ("가상시하늘2동12-3", True),
        ("가상시 하늘로3가 12-3번지", True),
        ("가상시 가온읍 샛별1리 산 12-3", True),
        ("가상시 가온읍 샛별1리 산12-3", True),
        ("가상시 하늘로12번길 5", True),
        ("가상시 하늘로 12", True),
        ("가상시 하늘로 지하 12 (하늘2동)", True),
        ("가상시 하늘2동 12-3 3층", True),
        ("가상시 하늘2동 12-3번지외 2필지", True),
    ],
)
def test_a_number_inside_a_place_name_is_not_a_lot_number(address: str, exact: bool) -> None:
    """번지까지 같으면 멀어도 같은 곳이다. 동 이름까지만 같으면 거리 제한을 지킨다."""
    stored = _stored(("n1", _row("A", "1", "공영", address=address)))
    match = match_parking_lots(stored, [_row("A", "9", "공영", north=2000, address=address)])
    assert (match.entity_ids == ("n1",)) is exact


def test_the_nearest_candidate_wins_and_a_close_call_is_held() -> None:
    stored = _stored(("n1", _row("A", "1", "공영")), ("n2", _row("A", "2", "공영", north=250)))
    rows = [_row("A", "8", "공영", north=20), _row("A", "9", "공영", north=240)]
    assert match_parking_lots(stored, rows).entity_ids == ("n1", "n2")

    # 가운데 있는 한 행은 어느 쪽인지 알 수 없다. 싣지도, 새로 만들지도 않는다.
    match = match_parking_lots(stored, [_row("A", "8", "공영", north=125)])
    assert match.entity_ids == (None,)
    assert (match.counts["held"], match.counts["new"]) == (1, 0)
    assert match.held_entity_ids == ("n1", "n2")


def test_two_institutions_reporting_one_facility_make_one_place() -> None:
    rows = [
        _row("B", "1", "가람", north=3),
        _row("A", "1", "가람"),
        _row("C", "1", "가람", north=1500),
        _row("D", "1", "나루", north=3),
    ]
    match = match_parking_lots([], rows)
    # 기관 코드가 작은 쪽을 남긴다. 멀거나 이름이 다르면 합치지 않는다.
    assert match.entity_ids == (None, "A::1::가람", "C::1::가람", "D::1::나루")
    assert match.counts["merged"] == 1


_ADDRESS_PAIRS = pytest.mark.parametrize(
    ("ours", "theirs", "same"),
    [
        ("가상시 하늘동 12-3", "나라시 바다동 45", False),
        ("가상시 하늘동 12-3", "가상시 하늘동 12-4", False),
        ("가상시 하늘동 12", "가상시 하늘동 산12", False),
        ("가상시 하늘길 1", "가상시 바다길 1", False),
        ("가상시 하늘길 1", "가상시 하늘길 2", False),
        ("가상시 하늘로 12번길 5", "가상시 바다로 12번길 5", False),
        ("가상시 하늘로 12번길 5", "가상시 하늘로 12", False),
        ("가상시 하늘로 12번길 5", "가상시 하늘로 5", False),
        # 견줄 것이 없으면 다르다고 보지 않는다.
        ("가상시 하늘동 12-3", "가상시 하늘길 7", True),
        ("가상시 하늘동 12-3", "가상시 하늘동", True),
        ("가상시 하늘동 12-3", None, True),
        # 같은 곳을 다르게 적었다.
        ("가상시 하늘로 12번길 5", "가상도 가상시 하늘로12번길 5", True),
        ("가상시 하늘대로 12길 5", "가상도 가상시 하늘대로12길 5", True),
        ("가상시 하늘길 12번안길 5", "가상도 가상시 하늘길12번안길 5", True),
        ("가상시 하늘2동 12-3", "가상도 가상시 하늘이동 12-3번지", True),
    ],
)


@_ADDRESS_PAIRS
def test_reports_with_plainly_different_addresses_are_two_places(
    ours: str, theirs: str | None, same: bool
) -> None:
    rows = [_row("A", "1", "공영", address=ours), _row("B", "1", "공영", north=900, address=theirs)]
    match = match_parking_lots([], rows)
    assert (match.counts["merged"], match.counts["new"]) == ((1, 1) if same else (0, 2))


@_ADDRESS_PAIRS
def test_a_neighbour_does_not_inherit_a_place_with_a_different_address(
    ours: str, theirs: str | None, same: bool
) -> None:
    stored = _stored(("n1", _row("A", "1", "공영", address=ours)))
    match = match_parking_lots(stored, [_row("B", "1", "공영", north=900, address=theirs)])
    assert (match.entity_ids == ("n1",)) is same


@pytest.mark.parametrize(("north", "same"), [(0, True), (99, True), (110, False)])
def test_the_next_lot_is_the_same_facility_only_when_close(north: int, same: bool) -> None:
    ours = _row("A", "1", "공영", address="가상시 하늘동 12-3")
    theirs = _row("B", "1", "공영", north=north, address="가상시 하늘동 12-4")
    assert match_parking_lots([], [ours, theirs]).counts["merged"] == same
    # 한 기관의 행만 남아도 저장된 장소를 잇는다.
    assert (match_parking_lots(_stored(("n1", ours)), [theirs]).entity_ids == ("n1",)) is same


def test_reports_from_different_districts_are_two_places() -> None:
    rows = [
        _row("A", "1", "공영", address="가상도 가상시 하늘구 하늘동"),
        _row("B", "1", "공영", north=900, address="가상도 나라시 바다동"),
        _row("C", "1", "공영", north=300, address="가상시 하늘동"),
    ]
    match = match_parking_lots([], rows)
    assert (match.counts["merged"], match.counts["new"]) == (1, 2)


def test_an_exact_duplicate_from_one_institution_is_loaded_once() -> None:
    rows = [_row("A", "1", "가람", content="b"), _row("A", "1", "가람", north=2, content="a")]
    assert match_parking_lots([], rows).entity_ids == (None, "A::1::가람")


def test_a_new_identity_never_takes_one_already_in_use() -> None:
    # 저장된 장소는 번호가 바뀐 채 옛 식별값을 쓰고 있다. 같은 이름의 먼 곳이 그 번호로 새로 왔다.
    stored = _stored(("A::1::가람", _row("A", "2", "가람")))
    rows = [_row("A", "2", "가람"), _row("A", "1", "가람", north=9000, address="가상시 먼길 7")]
    assert match_parking_lots(stored, rows).entity_ids == (
        "A::1::가람",
        "A::1::가람::가상시먼길7",
    )
    # 주소도 없으면 덮지 않고 보류한다.
    match = match_parking_lots(stored, [rows[0], _row("A", "1", "가람", north=9000)])
    assert match.entity_ids == ("A::1::가람", None)
    assert match.counts["held"] == 1


def _first_load() -> tuple[list[StoredParking], list[ParkingFacts], ParkingMatch]:
    """겹친 번호 하나만 저장돼 있던 상태에서 첫 적재를 한다."""
    rows = [
        _row("A", "1", "가람"),
        _row("B", "1", "나루", north=9000),
        _row("A", "2", "다솜", north=20000),
        _row("B", "2", "다솜", north=20005),
        _row("B", "3", "라온", north=30000),
        _row("C", "3", "라온", north=30004),
    ]
    stored = _stored(("1", rows[0]), ("2", rows[2]))
    match = match_parking_lots(stored, rows)
    return _after(stored, match, rows), rows, match


def test_the_second_load_finds_every_place_again() -> None:
    stored, rows, first = _first_load()
    assert first.entity_ids == ("1", "B::1::나루", "2", None, "B::3::라온", None)
    second = match_parking_lots(stored, rows)
    assert second.entity_ids == first.entity_ids
    assert second.counts["new"] == second.counts["held"] == second.counts["recent_unmatched"] == 0


def test_new_places_survive_a_renumbering() -> None:
    stored, rows, first = _first_load()
    renumbered = [
        replace(row, number=f"9{row.number}") if row.institution == "B" else row for row in rows
    ]
    ids = match_parking_lots(stored, renumbered).entity_ids
    assert (ids[1], ids[4]) == (first.entity_ids[1], first.entity_ids[4])


@pytest.mark.parametrize("gone", [2, 3, 4, 5])
def test_a_merged_place_survives_losing_either_report(gone: int) -> None:
    stored, rows, first = _first_load()
    left = [row for index, row in enumerate(rows) if index != gone]
    place = first.entity_ids[2] if gone in (2, 3) else first.entity_ids[4]
    match = match_parking_lots(stored, left)
    assert match.entity_ids.count(place) == 1
    assert match.counts["new"] == 0
    # 사라졌던 쪽이 돌아와도 같은 장소다.
    back = match_parking_lots(_after(stored, match, left), rows)
    assert back.entity_ids.count(place) == 1
    assert back.counts["new"] == 0


def _crowded(rng: random.Random) -> tuple[list[StoredParking], list[ParkingFacts]]:
    """번호, 이름, 자리가 심하게 겹치는 자료."""

    def rows(count: int) -> list[ParkingFacts]:
        return [
            _row(
                rng.choice(["A", "B", "C"]),
                str(rng.randint(1, 6)),
                rng.choice(["가람", "나루", "다솜1", "다솜2"]),
                north=rng.choice([None, *range(0, 1200, 7)]),
                address=rng.choice([None, "가상시 하늘길 1", "가상시 하늘길 2"]),
                content=str(index),
            )
            for index in range(count)
        ]

    return _stored(*((f"s{index}", facts) for index, facts in enumerate(rows(40)))), rows(60)


@pytest.mark.parametrize("seed", range(20))
def test_the_input_order_does_not_change_the_result(seed: int) -> None:
    rng = random.Random(seed)
    stored, rows = _crowded(rng)
    expected = match_parking_lots(stored, rows)
    by_row = dict(zip(rows, expected.entity_ids, strict=True))
    used = [entity_id for entity_id in expected.entity_ids if entity_id is not None]
    assert len(used) == len(set(used))  # 두 행이 한 장소를 덮지 않는다
    for _ in range(5):
        rng.shuffle(stored)
        rng.shuffle(rows)
        shuffled = match_parking_lots(stored, rows)
        assert dict(zip(rows, shuffled.entity_ids, strict=True)) == by_row
        assert shuffled.counts == expected.counts
        assert shuffled.held_entity_ids == expected.held_entity_ids


def _many(count: int, *, institution: str = "A", start: int = 0) -> list[ParkingFacts]:
    return [
        _row(institution, str(index), f"가람{index}", north=index * 40)
        for index in range(start, start + count)
    ]


def test_too_many_new_places_stop_the_load() -> None:
    rows = _many(100)
    stored = _stored(*((str(index), row) for index, row in enumerate(rows)))
    assert match_parking_lots(stored, rows + _many(5, start=100)).refusal() is None
    refusal = match_parking_lots(stored, rows + _many(6, start=100)).refusal()
    assert "새 장소가 6곳" in (refusal or "")


def test_a_sudden_drop_in_matches_stops_the_load() -> None:
    rows = _many(100)
    stored = _stored(*((str(index), row) for index, row in enumerate(rows)))
    assert match_parking_lots(stored, rows[5:]).refusal() is None
    refusal = match_parking_lots(stored, rows[6:]).refusal()
    assert "6곳이 짝을 잃어" in (refusal or "")
    # 전부터 파일에 없던 장소는 세지 않는다.
    gone = enumerate(_many(50, start=500))
    old = _stored(*((f"old{index}", row) for index, row in gone), recent=False)
    assert match_parking_lots([*stored, *old], rows).refusal() is None


def test_the_first_load_has_nothing_to_compare() -> None:
    assert match_parking_lots([], _many(50)).refusal() is None
