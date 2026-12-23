"""기관 코드만 다른 두 인허가 행이 같은 장소인지 가리는 규칙."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from kortravelmap.mois_authority_changes import (
    AuthorityChange,
    AuthorityChanges,
    LicenseRowKey,
    _match_slug,
)
from kortravelmap.providers.mois import PROMOTED_SERVICE_SLUGS

pytestmark = pytest.mark.unit

_OLD = LicenseRowKey(
    "golf_courses",
    "6470000",
    "A-1",
    "가나 골프장",
    license_date="2001-02-03",
    lot_address="경상북도 가나군 다라면 마바리 1",
    modified_at="2023-01-01",
)
_NEW = replace(
    _OLD,
    authority_code="6270000",
    place_name="가나골프장",
    lot_address="대구광역시 가나군 다라면 마바리 1",
    modified_at="2026-01-01",
)
_MOVED = AuthorityChange(_OLD.entity_id, _NEW.entity_id)


def _match(
    rows: list[LicenseRowKey], loaded: list[LicenseRowKey], *apart: frozenset[str]
) -> AuthorityChanges:
    return _match_slug(rows, {row.entity_id: row for row in loaded}, set(apart))


def test_two_open_rows_of_one_place_load_only_the_newer_authority() -> None:
    old_only = AuthorityChanges(superseded=frozenset({_OLD.entity_id}))
    assert _match([_OLD, _NEW], []) == old_only
    # 새 기관의 행이 이미 적재됐으면 옛 기관의 행만 건너뛴다.
    assert _match([_OLD, _NEW], [_NEW]) == old_only
    # 옛 기관의 행이 적재돼 있으면 장소 번호를 새 기관으로 옮긴다.
    assert _match([_OLD, _NEW], [_OLD]) == AuthorityChanges(changes=(_MOVED,))
    # 둘 다 적재됐으면 옮길 자리가 없다. 둘 다 계속 갱신한다.
    assert _match([_OLD, _NEW], [_OLD, _NEW]) == AuthorityChanges()


def test_the_loaded_row_wins_when_the_modified_time_is_the_same() -> None:
    rows = [replace(_OLD, modified_at=""), replace(_NEW, modified_at="")]
    for loaded, other in ((rows[0], rows[1]), (rows[1], rows[0])):
        assert _match(rows, [loaded]) == AuthorityChanges(superseded=frozenset({other.entity_id}))
    assert len(_match(rows, []).superseded) == 1


@pytest.mark.parametrize(
    "other",
    [
        replace(_NEW, license_date="1999-01-01"),
        replace(_NEW, license_date=""),
        replace(_NEW, lot_address="대구광역시 가나군 다라면 사아리 2"),
        replace(_NEW, lot_address=""),
        replace(_NEW, place_name="사아 골프장"),
        replace(_NEW, mng_no="A-2"),
    ],
)
def test_two_open_rows_that_differ_are_separate_places(other: LicenseRowKey) -> None:
    for loaded in ([], [_OLD]):
        assert _match([_OLD, other], loaded) == AuthorityChanges()


def test_a_distinct_pair_is_not_asked_again() -> None:
    apart = frozenset((_NEW.entity_id, _OLD.entity_id))
    for loaded in ([], [_OLD]):
        assert _match([_OLD, _NEW], loaded, apart) == AuthorityChanges()
    assert _match([_NEW], [_OLD], apart) == AuthorityChanges()


@pytest.mark.parametrize("closed", [[], [replace(_OLD, is_open=False)]])
def test_a_place_that_left_its_authority_moves_only_at_the_same_address(
    closed: list[LicenseRowKey],
) -> None:
    """옛 행이 파일에서 사라졌든 폐업으로 남았든 같다."""
    assert _match([*closed, _NEW], [_OLD]) == AuthorityChanges(changes=(_MOVED,))
    # 주소가 다르면 다른 도시의 업체일 수 있다. 저장된 여행의 장소가 바뀌므로 사람이 정한다.
    for lot_address in ("대구광역시 사아구 자차동 9", ""):
        elsewhere = replace(_NEW, lot_address=lot_address)
        found = _match([*closed, elsewhere], [_OLD])
        assert found == AuthorityChanges(ambiguous=(_MOVED,))
        assert found.places == {_OLD.entity_id: _OLD, elsewhere.entity_id: elsewhere}


def test_a_closed_place_is_not_moved_to_another_closed_row() -> None:
    rows = [replace(_OLD, is_open=False), replace(_NEW, is_open=False)]
    assert _match(rows, [_OLD]) == AuthorityChanges()


def test_a_place_gone_from_the_file_is_asked_when_the_date_cannot_tell() -> None:
    asked = AuthorityChanges(ambiguous=(_MOVED,))
    assert _match([replace(_NEW, license_date="")], [_OLD]) == asked
    assert _match([_NEW], [replace(_OLD, license_date="")]) == asked
    assert _match([replace(_NEW, license_date="1999-01-01")], [_OLD]) == asked
    # 일자도 주소도 다르면 이름이 같은 다른 업체다.
    other = replace(_NEW, license_date="1999-01-01", lot_address="대구광역시 사아구 자차동 9")
    found = _match([other], [_OLD])
    assert found == AuthorityChanges()
    # 이름까지 바뀐 장소는 사람이 이 목록에서 찾는다.
    assert found.missing == (_OLD,)
    assert _match([_NEW], [_OLD]).missing == ()
    assert asked.held == {_NEW.entity_id}


def test_two_places_that_want_one_new_row_are_asked() -> None:
    second = replace(_OLD, authority_code="6480000")
    found = _match([_NEW], [_OLD, second])
    assert found.changes == ()
    assert found.ambiguous == (_MOVED, AuthorityChange(second.entity_id, _NEW.entity_id))
    assert found.counts_by_slug() == {"golf_courses": 2}


def test_the_runbook_query_finds_a_truncated_first_download() -> None:
    """새 형식으로 처음 받은 파일은 견줄 직전 행이 없다. 런북의 조회가 대신 가린다."""
    runbook = Path(__file__).parents[2] / "docs/runbooks/mois-authority-identity.md"
    after_marker = runbook.read_text(encoding="utf-8").split("<!-- baseline-20261223:", 1)[1]
    sql = after_marker.split("```sql", 1)[1].split("```", 1)[0]
    expected = {slug: int(count) for slug, count in re.findall(r"\('(\w+)', (\d+)\)", sql)}
    assert expected.keys() == PROMOTED_SERVICE_SLUGS

    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE mois_place_master (service_slug TEXT)")
        connection.execute(
            "CREATE TABLE mois_batch_sync_log"
            " (service_slug TEXT, sync_kind TEXT, status TEXT, fetched_count INTEGER)"
        )
        # 큰 업종은 행을 만들지 않고 결과에 나오는지로 본다.
        small = {slug: count for slug, count in expected.items() if count < 1000}
        for slug, count in small.items():
            connection.executemany(
                "INSERT INTO mois_place_master VALUES (?)", [(slug,) for _ in range(count)]
            )
            connection.execute(
                "INSERT INTO mois_batch_sync_log VALUES (?, 'localdata_full', 'success', ?)",
                (slug, count),
            )
        suspicious = {row[0] for row in connection.execute(sql)}
        assert suspicious == expected.keys() - small.keys()

        connection.execute(
            "DELETE FROM mois_place_master WHERE rowid IN (SELECT rowid FROM mois_place_master"
            " WHERE service_slug = 'golf_courses' LIMIT 300)"
        )
        connection.execute(
            "UPDATE mois_batch_sync_log SET fetched_count = 355 WHERE service_slug = 'golf_courses'"
        )
        connection.execute(
            "UPDATE mois_batch_sync_log SET status = 'failed' WHERE service_slug = 'ski_resorts'"
        )
        assert {row[0] for row in connection.execute(sql)} - suspicious == {
            "golf_courses", "ski_resorts"
        }  # fmt: skip


def test_two_new_rows_are_asked_only_when_the_modified_time_cannot_tell() -> None:
    later = replace(_NEW, authority_code="6280000", modified_at="2026-02-01")
    found = _match([_NEW, later], [_OLD])
    assert found.changes == (AuthorityChange(_OLD.entity_id, later.entity_id),)
    assert found.superseded == {_NEW.entity_id}
    same_time = replace(later, modified_at=_NEW.modified_at)
    found = _match([_NEW, same_time], [_OLD])
    assert found.changes == ()
    assert found.held == {_NEW.entity_id, same_time.entity_id}
