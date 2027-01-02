"""장소 보조 자료의 공개 응답 모양 — 자료마다 출처·이용 조건·안내를 함께 낸다."""

from __future__ import annotations

import functools
from collections.abc import Sequence
from datetime import date, datetime
from itertools import groupby
from typing import Any

from kortravelmap.core.place_supplement_catalog import SUPPLEMENT_DATASETS
from kortravelmap.infra.place_supplement_repo import PlaceBoundary, PlaceSupplement
from kortravelmap.settings import KorTravelMapSettings
from pydantic import BaseModel, ConfigDict, Field

from kortravelmap.api.response import Meta

__all__ = [
    "PlaceBoundariesResponse",
    "PlaceSupplementGroup",
    "boundary_data",
    "hidden_supplement_datasets",
    "supplement_groups",
]

BOUNDARY_DATASET = "krheritage_boundaries"


class PlaceSupplementItem(BaseModel):
    """자료 안의 한 건."""

    model_config = ConfigDict(extra="forbid")

    title: str
    details: dict[str, Any] = Field(description="자료마다 모양이 다르다. 모르는 칸은 무시한다.")
    url: str | None = None
    reference_date: date | None = Field(default=None, description="원천이 밝힌 기준일.")


class PlaceSupplementGroup(BaseModel):
    """다른 기관의 자료 하나에서 이 장소에 붙은 것."""

    model_config = ConfigDict(extra="forbid")

    dataset_key: str = Field(description="열린 집합이다. 모르는 값은 표시하지 않는다.")
    label: str
    source_name: str = Field(description="출처로 표시할 기관 이름.")
    source_page: str
    license: str
    notice: str | None = Field(default=None, description="자료와 함께 보일 안내 문장.")
    is_forecast: bool = Field(description="``true``면 실제 값이 아니라 예측이다. 그대로 밝힌다.")
    refreshed_at: datetime = Field(description="Map이 받은 시각.")
    is_truncated: bool = Field(description="``true``면 건수나 크기가 많아 뒤를 잘랐다.")
    items: list[PlaceSupplementItem]


class PlaceBoundaryItem(BaseModel):
    """지정구역이나 보호구역 하나."""

    model_config = ConfigDict(extra="forbid")

    title: str
    details: dict[str, Any]
    geometry: dict[str, Any] = Field(description="GeoJSON MultiPolygon(EPSG:4326).")
    is_simplified: bool = Field(
        description="``true``면 점이 많아 약 5m 안에서 단순화한 모양이다."
    )


class PlaceBoundariesData(BaseModel):
    """장소에 붙은 경계 목록."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    source_name: str
    source_page: str
    license: str
    notice: str | None
    refreshed_at: datetime | None = Field(
        description="Map이 받은 시각. 원천은 기준일을 밝히지 않는다. 경계가 없으면 ``null``이다."
    )
    is_truncated: bool = Field(description="``true``면 경계가 많아 일부만 냈다.")
    items: list[PlaceBoundaryItem]


class PlaceBoundariesResponse(BaseModel):
    """``GET /features/{feature_id}/boundaries`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: PlaceBoundariesData
    meta: Meta


@functools.cache
def hidden_supplement_datasets() -> tuple[str, ...]:
    """사용 설정이 꺼져 공개하지 않는 자료. 컨테이너 env는 기동 뒤 바뀌지 않아 한 번만 읽는다."""
    settings = KorTravelMapSettings()
    return tuple(
        key
        for key, dataset in SUPPLEMENT_DATASETS.items()
        if dataset.enabled_setting is not None and not getattr(settings, dataset.enabled_setting)
    )


def supplement_groups(rows: Sequence[PlaceSupplement]) -> list[PlaceSupplementGroup]:
    """``dataset_key`` 순으로 읽은 행을 자료별로 묶는다. 목록에서 뺀 자료의 행은 내지 않는다."""
    groups: list[PlaceSupplementGroup] = []
    for dataset_key, members in groupby(rows, key=lambda row: row.dataset_key):
        dataset = SUPPLEMENT_DATASETS.get(dataset_key)
        if dataset is None:
            continue
        group = list(members)
        groups.append(
            PlaceSupplementGroup(
                dataset_key=dataset_key,
                label=dataset.label,
                source_name=dataset.source_name,
                source_page=dataset.source_page,
                license=dataset.license,
                notice=dataset.notice,
                is_forecast=dataset.is_forecast,
                refreshed_at=max(row.refreshed_at for row in group),
                is_truncated=any(row.is_truncated for row in group),
                items=[
                    PlaceSupplementItem(
                        title=row.title,
                        details=dict(row.payload),
                        url=row.source_url,
                        reference_date=row.reference_date,
                    )
                    for row in group
                ],
            )
        )
    return groups


def boundary_data(
    feature_id: str, rows: Sequence[PlaceBoundary], *, is_truncated: bool
) -> PlaceBoundariesData:
    dataset = SUPPLEMENT_DATASETS[BOUNDARY_DATASET]
    return PlaceBoundariesData(
        feature_id=feature_id,
        source_name=dataset.source_name,
        source_page=dataset.source_page,
        license=dataset.license,
        notice=dataset.notice,
        refreshed_at=max((row.refreshed_at for row in rows), default=None),
        is_truncated=is_truncated,
        items=[
            PlaceBoundaryItem(
                title=row.title,
                details=dict(row.payload),
                geometry=dict(row.geometry),
                is_simplified=row.is_simplified,
            )
            for row in rows
        ],
    )
