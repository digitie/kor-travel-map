"""Pinvi의 게시된 공개 장소 정보만 받는다. 중첩 필드도 허용 목록으로 제한한다."""

import re
from datetime import date
from typing import Annotated, Any, Literal, Self
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from kortravelcommon.opening_hours import OpeningHours
from kortravelmap.category import PlaceCategoryCode
from kortravelmap.infra import pinvi_enrichment_repo
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    model_validator,
)
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import require_pinvi_enrichment_service_principal
from kortravelmap.api.db import get_session

router = APIRouter(
    prefix="/service/features",
    tags=["service-pinvi-enrichment"],
    dependencies=[Depends(require_pinvi_enrichment_service_principal)],
)
type Text = Annotated[str, Field(min_length=1, max_length=1500, pattern=r"^[^<>\x00-\x1f]+$")]
type OptionalText = Text | None
type Id = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
Day = Annotated[
    str,
    Field(pattern=r"^\d{4}-\d{2}-\d{2}$"),
    AfterValidator(lambda s: date.fromisoformat(s).isoformat()),
]


def _link(url: str) -> str:
    if len(url) > 2048 or re.search(
        r'[\s\x00-\x1f\x7f-\x9f\\<>"\u200b-\u200f\u202a-\u202e\u2066-\u2069]|%(?![0-9a-fA-F]{2})',
        url,
    ):
        raise ValueError("올바르지 않은 주소입니다.")
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or parts.netloc.lower() not in (host, host + ":443")
        or len(host) > 253
        or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
        or host.split(".")[-1]
        in [
            "alt",
            "arpa",
            "corp",
            "example",
            "home",
            "internal",
            "invalid",
            "intranet",
            "lan",
            "local",
            "localdomain",
            "localhost",
            "onion",
            "test",
        ]
        or host in {"bit.ly", "t.co", "tinyurl.com", "naver.me", "goo.gl"}
    ):
        raise ValueError("공개 HTTPS 주소가 필요합니다.")
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key.lower() in {
            "token",
            "access_token",
            "api_key",
            "apikey",
            "password",
            "secret",
            "signature",
            "redirect",
            "redirect_uri",
            "next",
            "url",
        }:
            raise ValueError("허용하지 않는 쿼리입니다.")
        if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"}:
            query.append((key, value))
    return parts._replace(netloc=host, query=urlencode(query), fragment="").geturl()


Link = Annotated[str, AfterValidator(_link)]


class PinviRecord(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, hide_input_in_errors=True
    )


class PinviSource(PinviRecord):
    id: Id
    title: Text
    url: Link


class PinviFact(PinviRecord):
    source_ids: list[Id] = Field(min_length=1)


class PinviHomepage(PinviFact):
    title: Text
    url: Link
    scope: Literal["branch", "brand", "institution"]
    operator: Text


class PinviDated(PinviFact):
    start_date: Day | None = None
    end_date: Day | None = None


class PinviNote(PinviDated):
    closure_scope: Literal["full", "partial"] | None = None
    text: Text
    menu_id: Id | None = None


class PinviReservation(PinviFact):
    target: Text
    status: Literal["required", "optional", "unavailable", "unknown"]
    deadline: OptionalText = None
    method: OptionalText = None
    url: Link | None = None


_HOUR_KEYS = {"timezone", "periods", "special_days", "partial"}


def _schedule(value: dict[str, Any]) -> dict[str, Any]:
    """공개 일정 필드만 받아 공통 형식으로 검증한다."""
    if (
        value.keys() - _HOUR_KEYS
        or "partial" not in value
        or not value.get("timezone")
        or not (value.get("periods") or value.get("special_days"))
    ):
        raise ValueError("영업시간 형식이 올바르지 않습니다.")
    return OpeningHours.model_validate(value).model_dump(mode="json", exclude_unset=True)


Schedule = Annotated[dict[str, Any], AfterValidator(_schedule)]


class PinviVisit(PinviRecord):
    source_ids: list[Id] = []
    opening_hours: Schedule | None = None
    hours: OptionalText = None  # 이전 저장본만 사용
    closed_days: OptionalText = None
    break_time: OptionalText = None
    last_order: OptionalText = None
    admission: OptionalText = None
    parking: OptionalText = None
    last_entry: OptionalText = None


class PinviMenu(PinviFact):
    id: Id
    name: Text
    price_krw: Annotated[int, Field(ge=0)] | None = None
    featured: bool


class PinviExhibition(PinviDated):
    id: Id
    title: Text
    description: Text
    permanent: bool
    venue: OptionalText = None
    opening_hours: Schedule | None = None
    hours: OptionalText = None  # 이전 저장본만 사용
    admission: OptionalText = None
    booking_url: Link | None = None
    url: Link | None = None
    artists: OptionalText = None
    age: OptionalText = None
    duration: OptionalText = None


class PinviPublicData(PinviRecord):
    confidence: int | None = Field(default=None, ge=1, le=5)

    checked_at: (
        Annotated[
            str,
            Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T"),
            AfterValidator(lambda s: TypeAdapter(AwareDatetime).validate_python(s).isoformat()),
        ]
        | None
    ) = None
    homepage: PinviHomepage | None = None
    sources: list[PinviSource] = []
    menus: list[PinviMenu] = []
    family: list[PinviNote] = []
    tips: list[PinviNote] = Field(default_factory=list, max_length=3)
    reviews: list[PinviNote] = []
    notices: list[PinviNote] = []
    reservations: list[PinviReservation] = []
    visit: PinviVisit | None = None
    exhibitions: list[PinviExhibition] = []

    @model_validator(mode="after")
    def _check_sources(self) -> Self:
        sources = {source.id: source.url for source in self.sources}
        if len(sources) != len(self.sources):
            raise ValueError("출처 ID가 중복됩니다.")
        facts: list[PinviFact | PinviVisit] = [
            *self.menus,
            *self.reservations,
            *self.notices,
            *self.tips,
            *self.exhibitions,
            *self.family,
            *self.reviews,
        ]
        if self.homepage is not None:
            facts.append(self.homepage)
        if self.visit and self.visit.model_dump(exclude_none=True, exclude_defaults=True):
            facts.append(self.visit)
        for fact in facts:
            if not fact.source_ids or not sources.keys() >= set(fact.source_ids):
                raise ValueError("공개 항목의 출처가 없거나 누락됐습니다.")
            urls = {sources[key] for key in fact.source_ids}
            if (
                isinstance(fact, (PinviHomepage, PinviReservation, PinviExhibition))
                and fact.url
                and fact.url not in urls
            ):
                raise ValueError("출처와 연결되지 않은 주소입니다.")
            if (
                isinstance(fact, PinviExhibition)
                and fact.booking_url
                and fact.booking_url not in urls
            ):
                raise ValueError("출처와 연결되지 않은 예약 주소입니다.")
        return self


class PinviEnrichment(PinviRecord):
    revision: int = Field(ge=1, le=9007199254740991)
    category_code: str | None = Field(pattern=r"^[0-9]{8}$")
    data: PinviPublicData | None

    @model_validator(mode="after")
    def _validate_publication(self) -> Self:
        if self.category_code is not None:
            if self.data is None or self.category_code == "00000000":
                raise ValueError("공개본과 확정된 장소 분류가 필요합니다.")
            PlaceCategoryCode(self.category_code)
        if len(self.model_dump_json(exclude_unset=True).encode()) > 262144:
            raise ValueError("공개 보강본은 256 KiB 이하만 허용합니다.")
        return self


class PinviEnrichmentReceipt(PinviRecord):
    feature_id: UUID
    revision: int


class PinviEnrichmentResponse(PinviRecord):
    data: PinviEnrichmentReceipt


@router.put(
    "/{feature_id}/pinvi-enrichment",
    openapi_extra={"x-required-service-scope": "pinvi:enrichment:write"},
)
async def put_pinvi_enrichment(
    feature_id: UUID,
    body: PinviEnrichment,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PinviEnrichmentResponse:
    """공개 장소의 최신 보강본을 교체한다. 분류 취소는 분류만, 숨김은 두 값 모두 null이다."""
    if request.query_params:
        raise HTTPException(422, "쿼리 매개변수는 허용하지 않습니다.")
    async with session.begin():
        revision = await pinvi_enrichment_repo.put(
            session,
            feature_id,
            body.revision,
            body.category_code,
            body.data.model_dump(mode="json", exclude_unset=True)
            if body.data is not None
            else None,
        )
        if revision is None:
            raise HTTPException(404, "동기화할 공개 장소가 없습니다.")
    return PinviEnrichmentResponse(
        data=PinviEnrichmentReceipt(feature_id=feature_id, revision=revision)
    )
