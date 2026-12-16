"""외부 AI 호출 없이 실제 공통 검색 결과와 Map 저장 계약을 연결한다."""

import json

import pytest
from kortravelcommon.ai_search import SearchError, SearchResult

from kortravelmap.place_research import research
from kortravelmap.settings import KorTravelMapSettings

_HOURS = {
    "timezone": "Asia/Seoul",
    "periods": [{"open": {"day": 5, "time": "2000"}, "close": {"day": 6, "time": "0200"}}],
    "partial": True,
}
_PLACE = {
    "feature_id": "private-id",
    "name": "한옥",
    "address": {"road": "전주시", "memo": "private"},
    "category": "숙박",
    "trip": "private",
    "user": "private",
}


def test_research_contract() -> None:
    answer = SearchResult(
        json.dumps(
            {
                "description": "한옥 숙박",
                "review_summary": "조용함",
                "closed": False,
                "recommended_menus": [{"name": "한과", "price": "3,000원"}],
                "signature_menus": [{"name": "떡"}],
            }
        ),
        json.dumps({"homepage": "hotel.kr", "bookings": ["stay.kr/rooms/3", "unknown.kr/4"]}),
        ("https://hotel.kr/", "https://stay.kr/rooms/3"),
        _HOURS,
    )
    result = research._parse(answer)
    assert result.opening_hours
    assert result.opening_hours.periods[0].duration_minutes == 360
    assert result.closed is False
    assert result.booking_urls == ["https://stay.kr/rooms/3"]
    assert result.homepage_url == "https://hotel.kr/"
    assert result.recommended_menus
    assert result.recommended_menus[0].price == "3,000원"
    assert result.signature_menus
    assert result.signature_menus[0].price is None
    prompt = research._prompt(_PLACE)
    assert "private" not in prompt
    assert "전주시" in prompt
    assert "폐업" in prompt


@pytest.mark.parametrize("body", ["잘못된 JSON", '{"description":"A","closed":"false"}'])
def test_invalid_research(body: str) -> None:
    with pytest.raises(ValueError, match="validation error"):
        research._parse(SearchResult(body, None, ()))


@pytest.mark.asyncio
async def test_unconfigured() -> None:
    with pytest.raises(SearchError):
        await research.research_place(_PLACE, KorTravelMapSettings(place_research_api_key=None))
