"""``GET /admin/place-supplements`` — 장소 보조 자료의 붙인 수와 못 붙인 행 조회(읽기 전용)."""

from __future__ import annotations

from datetime import date, datetime
from time import perf_counter
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from kortravelmap.core.place_supplement_catalog import SUPPLEMENT_DATASETS
from kortravelmap.infra import place_supplement_repo
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.db import get_read_snapshot_session
from kortravelmap.api.place_supplement_views import hidden_supplement_datasets
from kortravelmap.api.response import Meta, make_meta

__all__ = ["router"]

router = APIRouter(prefix="/admin/place-supplements", tags=["admin-place-supplements"])

SupplementState = Literal["attached", "ambiguous", "unattached"]


class PlaceSupplementDatasetRecord(BaseModel):
    """보조 자료 하나의 출처와 수."""

    model_config = ConfigDict(extra="forbid")

    dataset_key: str
    label: str
    source_name: str
    source_page: str
    license: str
    is_forecast: bool
    is_public: bool = Field(description="사용 설정이 꺼져 있으면 false다.")
    attached: int = Field(description="장소에 붙은 행.")
    ambiguous: int = Field(description="같은 이름의 장소가 떨어져 여럿이라 붙이지 않은 행.")
    unattached: int = Field(description="맞는 장소를 찾지 못한 행.")
    not_ready: int = Field(description="상세를 아직 받지 못해 공개하지 않는 행.")
    refreshed_at: datetime | None = None
    reference_date: date | None = None


class PlaceSupplementDatasetListData(BaseModel):
    """보조 자료 목록."""

    model_config = ConfigDict(extra="forbid")

    items: list[PlaceSupplementDatasetRecord]


class PlaceSupplementDatasetListResponse(BaseModel):
    """``GET /admin/place-supplements`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: PlaceSupplementDatasetListData
    meta: Meta


class PlaceSupplementRowRecord(BaseModel):
    """원천 행 하나와 붙인 결과."""

    model_config = ConfigDict(extra="forbid")

    source_key: str
    title: str
    state: SupplementState
    reason: str | None = Field(default=None, description="붙이지 않은 까닭.")
    feature_ids: list[str]
    is_ready: bool
    reference_date: date | None = None
    source_url: str | None = None


class PlaceSupplementRowListData(BaseModel):
    """행 목록."""

    model_config = ConfigDict(extra="forbid")

    items: list[PlaceSupplementRowRecord]


class PlaceSupplementRowListResponse(BaseModel):
    """``GET /admin/place-supplements/{dataset_key}/rows`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: PlaceSupplementRowListData
    meta: Meta


@router.get(
    "",
    response_model=PlaceSupplementDatasetListResponse,
    summary="장소 보조 자료별 붙인 수와 못 붙인 수",
)
async def list_place_supplement_datasets(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
) -> PlaceSupplementDatasetListResponse:
    started_at = perf_counter()
    counts = await place_supplement_repo.supplement_dataset_counts(session)
    hidden = hidden_supplement_datasets()
    items = []
    for key, dataset in SUPPLEMENT_DATASETS.items():
        count = counts.get(key)
        items.append(
            PlaceSupplementDatasetRecord(
                dataset_key=key,
                label=dataset.label,
                source_name=dataset.source_name,
                source_page=dataset.source_page,
                license=dataset.license,
                is_forecast=dataset.is_forecast,
                is_public=key not in hidden,
                attached=count.attached if count else 0,
                ambiguous=count.ambiguous if count else 0,
                unattached=count.unattached if count else 0,
                not_ready=count.not_ready if count else 0,
                refreshed_at=count.refreshed_at if count else None,
                reference_date=count.reference_date if count else None,
            )
        )
    return PlaceSupplementDatasetListResponse(
        data=PlaceSupplementDatasetListData(items=items),
        meta=make_meta(request, started_at=started_at),
    )


@router.get(
    "/{dataset_key}/rows",
    response_model=PlaceSupplementRowListResponse,
    summary="장소 보조 자료의 행과 붙인 결과",
    responses={404: {"description": "모르는 자료"}},
)
async def list_place_supplement_rows(
    request: Request,
    dataset_key: str,
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
    state: Annotated[SupplementState | None, Query(description="붙인 결과 필터.")] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[
        str | None, Query(max_length=300, description="앞 쪽의 ``next_cursor``.")
    ] = None,
) -> PlaceSupplementRowListResponse:
    started_at = perf_counter()
    if dataset_key not in SUPPLEMENT_DATASETS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="모르는 자료다.")
    rows = await place_supplement_repo.list_supplement_rows(
        session, dataset_key, state=state, after=cursor, limit=page_size + 1
    )
    page = rows[:page_size]
    return PlaceSupplementRowListResponse(
        data=PlaceSupplementRowListData(
            items=[
                PlaceSupplementRowRecord.model_validate(row, from_attributes=True) for row in page
            ]
        ),
        meta=make_meta(
            request,
            started_at=started_at,
            page_size=page_size,
            next_cursor=page[-1].source_key if len(rows) > page_size else None,
        ),
    )
