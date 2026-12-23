"""주소 글의 첫 낱말로 시도를 읽는다 — 주소로 찾은 좌표를 써도 되는지 가리는 데 쓴다.

원천 좌표가 없는 장소는 주소로 좌표를 찾는다(#1459 §4). 정지오코더는 남한 주소만 알아서, 그 밖의
주소를 물으면 이름이 비슷한 남한의 다른 곳을 답할 수 있다. 그래서 묻기 전에 북한 주소를 거르고,
답을 받은 뒤에는 주소의 시도와 답의 시도를 견준다.

시도를 읽지 못하는 글은 ``None``이다. 모르는 것을 틀렸다고 하지 않는다.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

from kortravelmap.core.venue_match import sido_family

__all__ = ["address_sido_family", "is_north_korea_address", "sido_conflicts"]

#: 국가유산 소재지는 시도가 정해지지 않은 행에 ``기타 전국``을 띄어쓰기 없이 앞에 붙인다
#: (``기타 전국평남 강서군 …``). 앞의 우편번호도 함께 걷는다.
_LEADING_NOISE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:[(\[]?\d{5}[)\]]?\s*)?(?:기타\s*전국\s*)?"
)
#: 북한의 도와, 도 없이 적히는 큰 도시. 강원도와 경기도는 시군까지 적혔고 그 이름이 남한에 없는
#: 것만 넣는다. 고성군·철원군처럼 양쪽에 있거나 김화군·개풍군처럼 옛 땅 일부가 남한인 이름은
#: 가릴 수 없어 넣지 않는다.
_NORTH_KOREA: Final[re.Pattern[str]] = re.compile(
    r"^(?:평안[남북]도|함경[남북]도|황해[남북]?도|평[남북]|함[남북]|황해|[자량양]강도"
    r"|평양(?:직할시|특별시|시|부)?|개성(?:직할시|특별시|특급시|시|부)|남포(?:직할시|특별시|특급시|시)"
    r"|나선(?:직할시|특별시|시)|북한"
    r"|강원(?:특별자치도|도)?\s*(?:통천|회양|이천|평강|안변|문천|법동|세포|창도|천내|판교)군"
    r"|강원(?:특별자치도|도)?\s*(?:원산|문천)시"
    r"|경기(?:도)?\s*(?:개성시|장단군))(?=\s|$)"
)
_SIDO_NAME: Final[re.Pattern[str]] = re.compile(
    r"(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주"
    r"|충청[남북]|전라[남북]|경상[남북]|전남광주통합)"
    r"(?:특별자치시|특별자치도|특별시|광역시|직할시|시|도)?"
)
#: 시군구가 도에서 광역시로 옮겨 간 짝. 옛 주소를 물으면 지금 시도로 답하는 것이 맞다
#: (경상북도 군위군 → 대구광역시 군위군).
_SPLIT_FROM: Final[frozenset[frozenset[str]]] = frozenset(
    frozenset(pair)
    for pair in (
        ("대구", "경북"),
        ("부산", "경남"),
        ("울산", "경남"),
        ("인천", "경기"),
        ("서울", "경기"),
        ("대전", "충남"),
        ("세종", "충남"),
        ("세종", "충북"),
    )
)


def _body(text: str | None) -> str:
    return _LEADING_NOISE.sub("", unicodedata.normalize("NFC", text or ""))


def is_north_korea_address(text: str | None) -> bool:
    """주소가 북한의 도나 도시 이름으로 시작하는가(``평남``·``황해도``·``평양시`` …)."""
    return _NORTH_KOREA.match(_body(text)) is not None


def address_sido_family(text: str | None) -> str | None:
    """주소 첫 낱말의 시도 계열(:func:`~kortravelmap.core.venue_match.sido_family`).

    모르면 ``None``이다.
    ``광주``와 ``광주시``는 경기도 광주시일 수 있어 읽지 않는다.
    """
    words = _body(text).split(maxsplit=1)
    if not words or words[0] in {"광주", "광주시"} or _SIDO_NAME.fullmatch(words[0]) is None:
        return None
    return sido_family(words[0])


def sido_conflicts(address_text: str | None, sido_name: str | None) -> bool:
    """주소에 적힌 시도와 답의 시도가 다른가. 어느 한쪽이라도 모르면 거짓이다."""
    asked, answered = address_sido_family(address_text), address_sido_family(sido_name)
    if asked is None or answered is None or asked == answered:
        return False
    return frozenset((asked, answered)) not in _SPLIT_FROM
