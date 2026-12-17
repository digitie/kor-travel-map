"""조사 결과와 내려받은 사진의 저장 경계. 원천 DTO와 독립적이다."""

from __future__ import annotations

from typing import Annotated, Literal
from urllib.parse import urlsplit

from kortravelcommon.opening_hours import OpeningHours
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

Status = Literal["queued", "running", "completed", "failed"]


def _https(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.port not in (None, 443)
        or "\\" in value
        or not value.isprintable()
        or any(c.isspace() for c in value)
    ):
        raise ValueError("HTTPS 주소가 필요합니다.")
    return value


Link = Annotated[str, Field(max_length=2048), AfterValidator(_https)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Price(StrictModel):
    name: Name
    price: Name | None = None


class ResearchResult(StrictModel):
    opening_hours: OpeningHours | None = None
    description: str | None = Field(default=None, max_length=10000)
    review_summary: str | None = Field(default=None, max_length=5000)
    closed: bool | None = None
    recommended_menus: list[Price] | None = Field(default=None, max_length=100)
    signature_menus: list[Price] | None = Field(default=None, max_length=100)
    prices: list[Price] | None = Field(default=None, max_length=100)
    homepage_url: Link | None = None
    booking_urls: list[Link] | None = Field(default=None, max_length=20)
    sources: list[Link] | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def bounded(self) -> ResearchResult:
        data = self.model_dump_json(exclude_unset=True)
        if len(data.encode()) > 131072 or r"\u0000" in data:
            raise ValueError("조사 결과의 형식 또는 크기가 잘못되었습니다.")
        return self


class ResearchPatch(StrictModel):
    result: ResearchResult

    @field_validator("result")
    @classmethod
    def nonempty(cls, value: ResearchResult) -> ResearchResult:
        if not value.model_fields_set:
            raise ValueError("변경할 항목이 필요합니다.")
        return value


class DownloadedPhoto(StrictModel):
    content: bytes = Field(min_length=1, max_length=5 * 1024 * 1024, repr=False)
    content_type: Literal["image/jpeg", "image/png", "image/webp"]
    source_url: Link
    caption: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def verify_format(self) -> DownloadedPhoto:
        signature = {
            "image/jpeg": b"\xff\xd8\xff",
            "image/png": b"\x89PNG\r\n\x1a\n",
            "image/webp": b"RIFF",
        }
        if (
            not self.content.startswith(signature[self.content_type])
            or (self.content_type == "image/webp" and self.content[8:12] != b"WEBP")
            or (self.caption and "\x00" in self.caption)
        ):
            raise ValueError("잘못된 사진입니다.")
        return self


class ResearchOutput(StrictModel):
    result: ResearchResult
    photos: list[DownloadedPhoto] = Field(default_factory=list, max_length=5)
    # 재조사에서 사진을 교체할 때만 쓰는 내부 신호다. 결과 JSON에는 저장하지 않는다.
    photos_incomplete: bool = Field(default=False, exclude=True)
