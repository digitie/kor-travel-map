"""주소 첫머리에서 시도를 읽는 규칙 — 북한 주소 거르기와 답의 시도 견주기."""

from __future__ import annotations

import pytest

from kortravelmap.core.address_region import (
    address_sido_family,
    is_north_korea_address,
    sido_conflicts,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "text",
    [
        "기타 전국평남 강서군 수산면 운남리 252",
        "기타 전국 평북 철산군 부서면 선리 책도 산110",
        "기타 전국함남 덕원군 부내면 선남리 산16",
        "기타 전국함북 나진시 초도동 125-1",
        "기타 전국황해도 연백군 도촌면 토월리 산25",
        "평안남도 평양시 경상리 13-1",
        "평양 경상리 13-1",
        "함경북도 명천군",
        "황해남도 연안군 1",
        "개성시 만월동 1",
        "(12345) 평양시 경상리 1",
    ],
)
def test_north_korea_addresses(text: str) -> None:
    assert is_north_korea_address(text)
    assert address_sido_family(text) is None


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "기타 전국",
        "기타 전국서울특별시 종로구 세종로 1-1",
        "충청남도 보령시 남포면 읍내리 1",
        "서울특별시 종로구 평양냉면길 1",
        "평남동 1",
        "평양냉면 본점 1",
        "함남길 12",
        "강원특별자치도 고성군 현내면 1",
        "경기도 개풍군 1",
        "부산광역시 강서구 1",
    ],
)
def test_other_addresses_are_not_north_korea(text: str | None) -> None:
    assert not is_north_korea_address(text)


@pytest.mark.parametrize(
    ("text", "family"),
    [
        ("서울특별시 종로구 세종로 1-1", "서울"),
        ("서울 종로구 세종로 1-1", "서울"),
        ("(03000) 서울시 종로구 1", "서울"),
        ("기타 전국경북 경주시 1", "경북"),
        ("전라남도 여수시 1", "전남"),
        ("전남광주통합특별시 북구 1", "전남"),
        ("광주광역시 북구 1", "전남"),
        ("강원특별자치도 속초시 1", "강원"),
        ("광주시 오포읍 1", None),
        ("광주 오포읍 1", None),
        ("종로구 세종로 1-1", None),
        ("효행로  278", None),
        ("서울숲길 1", None),
        (None, None),
    ],
)
def test_sido_is_read_from_the_first_word(text: str | None, family: str | None) -> None:
    assert address_sido_family(text) == family


@pytest.mark.parametrize(
    ("asked", "answered", "conflict"),
    [
        ("경북 경주시 진현동 15", "경상북도", False),
        ("경북 경주시 진현동 15", "서울특별시", True),
        ("전라남도 여수시 1", "전남광주통합특별시", False),
        ("강원도 속초시 1", "강원특별자치도", False),
        # 시군구가 옮겨 간 곳 — 옛 주소에 지금 시도로 답한다.
        ("경상북도 군위군 부계면 남산리 1", "대구광역시", False),
        ("경상남도 울산시 남구 1", "울산광역시", False),
        ("충청북도 청원군 부용면 1", "세종특별자치시", False),
        # 어느 한쪽을 모르면 틀렸다고 하지 않는다.
        ("종로구 세종로 1-1", "부산광역시", False),
        ("서울특별시 종로구 1", None, False),
        (None, "서울특별시", False),
    ],
)
def test_sido_conflict(asked: str | None, answered: str | None, conflict: bool) -> None:
    assert sido_conflicts(asked, answered) is conflict
