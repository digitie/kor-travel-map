"""공통 시간 모델과 요청 결과의 형식·크기 제한."""

from __future__ import annotations

import pytest
from kortravelcommon.opening_hours import OpeningHours
from pydantic import ValidationError

from kortravelmap.place_research.models import (
    DownloadedPhoto,
    ResearchOutput,
    ResearchPatch,
    ResearchResult,
)

pytestmark = pytest.mark.unit


def test_menus_hours_and_other_prices() -> None:
    result = ResearchResult.model_validate(
        {
            "opening_hours": {"source_text": "평일 10시부터"},
            "recommended_menus": [{"name": "정식", "price": "만원"}],
            "signature_menus": [{"name": "불고기"}],
            "prices": [{"name": "입장료", "price": "무료"}],
        }
    )
    assert isinstance(result.opening_hours, OpeningHours)
    assert result.signature_menus
    assert result.signature_menus[0].price is None
    assert ResearchResult.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"menus": []},
        {"opening_hours": {"periods": "invalid"}},
        {"description": "\x00"},
        {"closed": "false"},
        {"homepage_url": "javascript:alert(1)"},
        {"booking_urls": ["https://wrong@example.org/"]},
    ],
)
def test_invalid_patch(value: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ResearchPatch.model_validate({"result": value})


def test_five_photos_only() -> None:
    item = DownloadedPhoto(
        content=b"\xff\xd8\xff", content_type="image/jpeg", source_url="https://example.org/image"
    )
    assert len(ResearchOutput(result=ResearchResult(), photos=[item] * 5).photos) == 5
    with pytest.raises(ValidationError):
        ResearchOutput(result=ResearchResult(), photos=[item] * 6)
    with pytest.raises(ValidationError):
        DownloadedPhoto.model_validate(item.model_dump() | {"content": b"<html>"})
