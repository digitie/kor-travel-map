"""Pinvi의 게시된 공개 장소 정보만 받는다. 중첩 필드도 허용 목록으로 제한한다."""

from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from kortravelcommon.public_enrichment import PinviPublicData, PinviRecord
from kortravelmap.category import PlaceCategoryCode
from kortravelmap.infra import pinvi_enrichment_repo
from pydantic import Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import require_pinvi_enrichment_service_principal
from kortravelmap.api.db import get_session

router = APIRouter(
    prefix="/service/features",
    tags=["service-pinvi-enrichment"],
    dependencies=[Depends(require_pinvi_enrichment_service_principal)],
)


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
