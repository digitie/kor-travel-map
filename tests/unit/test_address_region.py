"""주소 첫머리에서 시도를 읽는 규칙 — 북한 주소 거르기와 답의 시도 견주기."""

from __future__ import annotations

import pytest

from kortravelmap.core.address_region import (
    address_sido_family,
    is_north_korea_address,
    sido_conflicts,
)
from kortravelmap.core.venue_match import current_sido_name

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
        "강원 통천군 고저읍 총석리 1",
        "강원도 통천군 1",
        "기타 전국강원도 원산시 1",
        "강원도 이천군 1",
        "경기 개성시 만월동 1",
        "경기도 장단군 진서면 1",
        "북한 강원도 고성군 온정리 1",
    ],
)
def test_northern_counties_of_a_shared_province(text: str) -> None:
    assert is_north_korea_address(text)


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
        "강원특별자치도 철원군 김화읍 1",
        "강원도 고성군 1",
        "경기도 이천시 1",
        "경기도 파주시 장단면 1",
        "북한산로 1",
        "서울특별시 은평구 북한산로 1",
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


#: 원천들이 시도를 적는 말(옛 이름·지금 이름·줄임말). ``광주``만 경기도 광주시와 헷갈려 뺀다.
_SIDO_SPELLINGS = (
    "서울특별시", "서울시", "서울", "부산직할시", "부산광역시", "부산시", "부산",
    "대구직할시", "대구광역시", "대구시", "대구", "인천직할시", "인천광역시", "인천시", "인천",
    "광주직할시", "광주광역시", "대전직할시", "대전광역시", "대전시", "대전",
    "울산광역시", "울산시", "울산", "세종특별자치시", "세종시", "세종", "경기도", "경기",
    "강원도", "강원특별자치도", "강원", "충청북도", "충북", "충청남도", "충남",
    "전라북도", "전북특별자치도", "전북", "전라남도", "전남광주통합특별시", "전남",
    "경상북도", "경북", "경상남도", "경남", "제주도", "제주특별자치도", "제주",
)  # fmt: skip


@pytest.mark.parametrize("spelling", _SIDO_SPELLINGS)
def test_every_sido_spelling_agrees_with_its_current_name(spelling: str) -> None:
    """이름만 바뀐 시도 때문에 인허가·표준데이터의 맞는 좌표를 버리지 않는다."""
    address = f"{spelling} 가나다로 1"
    assert address_sido_family(address) is not None
    assert not is_north_korea_address(address)
    assert not sido_conflicts(address, current_sido_name(spelling))
    assert not sido_conflicts(address, spelling)
