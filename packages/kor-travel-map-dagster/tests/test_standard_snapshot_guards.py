"""표준데이터 공개 파일 은퇴 가드 순수 판정(ADR-132 리뷰 반영)."""

from __future__ import annotations

import pytest

from kortravelmap.dagster.standard_snapshot_guards import (
    check_snapshot_retirement,
    standard_institution_of,
)


def _previous(groups: dict[str, int]) -> dict[str, str | None]:
    return {f"{group}-{index}": group for group, count in groups.items() for index in range(count)}


def test_first_load_has_nothing_to_compare() -> None:
    check = check_snapshot_retirement({}, ["a"], ["X"], max_absent_ratio=0.1)
    assert check.safe
    assert check.absent_ratio == 0.0


def test_institution_rename_with_entities_kept_is_not_a_vanish() -> None:
    """기관 이름·코드가 바뀌어도(광주광역시 → 전남광주통합특별시) 그 기관 entity가 남으면 빠진 게
    아니다."""
    previous = _previous({"OLD": 20, "B": 80})
    check = check_snapshot_retirement(
        previous, list(previous), ["NEW", "B"], max_absent_ratio=0.1
    )
    assert check.missing_groups == ()
    assert check.safe


def test_vanished_institution_is_named_even_under_the_ratio() -> None:
    previous = _previous({"A": 1111, "B": 50})
    present = [key for key, group in previous.items() if group == "A"]
    check = check_snapshot_retirement(previous, present, ["A"], max_absent_ratio=0.1)
    assert check.absent_ratio < 0.1
    assert check.missing_groups == ("B",)
    assert not check.safe


def test_small_institution_is_left_to_the_ratio() -> None:
    previous = _previous({"A": 100, "tiny": 2})
    present = [key for key, group in previous.items() if group == "A"]
    check = check_snapshot_retirement(previous, present, ["A"], max_absent_ratio=0.1)
    assert check.missing_groups == ()
    assert check.safe


@pytest.mark.parametrize(("ratio", "safe"), [(0.1, False), (1.0, True)])
def test_ratio_one_disables_both_checks(ratio: float, safe: bool) -> None:
    previous = _previous({"A": 10, "B": 10})
    check = check_snapshot_retirement(previous, [], [], max_absent_ratio=ratio)
    assert check.safe is safe


def test_institution_prefers_code_then_name() -> None:
    both = {"instt_code": "B552149", "instt_nm": "한국농어촌공사"}
    assert standard_institution_of(both) == "B552149"
    assert standard_institution_of({"instt_nm": "한국농어촌공사"}) == "한국농어촌공사"
    assert standard_institution_of({}) is None
