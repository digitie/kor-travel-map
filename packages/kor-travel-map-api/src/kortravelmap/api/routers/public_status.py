"""``GET /health`` / ``GET /readyz`` / ``GET /version`` — public 상태 확인 (T-213h).

user-facing 표면. 기존 ``/debug/health``·``/debug/version``과 별개로 루트
경로에 두고 user OpenAPI subset에 포함한다. ``/health``는 **liveness**(의존 없는
정적 200)다. liveness probe는 DB 장애에도 동작해야 한다. ``/readyz``는 요청을 받을
준비가 됐는지를 DB와 PostGIS로 판정해 200 또는 503만 낸다. 무엇이 왜 실패했는지는
운영자 표면 ``/v1/ops/health-deep``에서만 보인다. ``/version``은
배포 프로그램/메인 lib 버전 + (있으면) commit으로 클라이언트 호환성 확인용이다.
응답은 admin과 동일한 ``{data, meta}`` envelope를 쓴다.
"""

from __future__ import annotations

import os
from time import perf_counter
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from kortravelcommon.health import (
    ProbeFailure,
    bounded_probe,
    liveness,
    readiness_status_code,
)
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap import __version__ as KOR_TRAVEL_MAP_VERSION
from kortravelmap.api import __version__ as API_VERSION
from kortravelmap.api.db import get_session
from kortravelmap.api.response import Meta, make_meta

router = APIRouter(tags=["public"])


class HealthData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    service: str


class PublicHealthResponse(BaseModel):
    """``GET /health`` 응답 (liveness)."""

    model_config = ConfigDict(extra="forbid")

    data: HealthData
    meta: Meta


class ReadinessData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "degraded"]
    service: str


class PublicReadinessResponse(BaseModel):
    """``GET /readyz`` 응답. 200과 503의 모양이 같다."""

    model_config = ConfigDict(extra="forbid")

    data: ReadinessData
    meta: Meta


class VersionData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    kor_travel_map_version: str
    openapi_version: str
    commit: str | None = None


class PublicVersionResponse(BaseModel):
    """``GET /version`` 응답. ``commit``은 앱들이 함께 쓰는 자리이고 ``data.commit``과 같다."""

    model_config = ConfigDict(extra="forbid")

    data: VersionData
    commit: str | None = None
    meta: Meta


@router.get(
    "/health",
    response_model=PublicHealthResponse,
    summary="public liveness probe",
)
async def get_public_health() -> PublicHealthResponse:
    """liveness — 의존 없이 항상 ``status='ok'`` 200. 준비 확인은 ``/readyz``."""
    started_at = perf_counter()
    return PublicHealthResponse(
        data=HealthData(**liveness(service="kor-travel-map")),
        meta=make_meta(started_at=started_at),
    )


@router.get(
    "/readyz",
    response_model=PublicReadinessResponse,
    responses={503: {"model": PublicReadinessResponse, "description": "준비되지 않음"}},
    summary="public readiness probe",
)
async def get_public_readiness(
    session: Annotated[AsyncSession, Depends(get_session)],
    response: Response,
) -> PublicReadinessResponse:
    """DB에 연결되고 PostGIS가 있으면 200, 아니면 503. 실패한 까닭은 싣지 않는다."""
    started_at = perf_counter()
    probe = await bounded_probe(
        lambda: session.scalar(text("SELECT 1 FROM pg_extension WHERE extname = 'postgis'"))
    )
    ready = not isinstance(probe, ProbeFailure) and probe.value is not None
    response.status_code = readiness_status_code(ready)
    return PublicReadinessResponse(
        data=ReadinessData(status="ok" if ready else "degraded", service="kor-travel-map"),
        meta=make_meta(started_at=started_at),
    )


def _image_commit() -> str | None:
    """이미지를 만든 커밋. ``docker/api.Dockerfile``이 빌드할 때 적는다.

    커밋을 주지 않고 빌드하면 ``development``가 적히므로 커밋으로 보이지 않는다.
    """
    revision = os.environ.get("KOR_TRAVEL_MAP_IMAGE_REVISION", "").strip()
    return None if revision in {"", "development"} else revision


@router.get(
    "/version",
    response_model=PublicVersionResponse,
    summary="public version",
)
async def get_public_version() -> PublicVersionResponse:
    """배포 프로그램(admin)/메인 lib 버전 + 이미지를 만든 commit."""
    started_at = perf_counter()
    commit = _image_commit()
    return PublicVersionResponse(
        data=VersionData(
            version=API_VERSION,
            kor_travel_map_version=KOR_TRAVEL_MAP_VERSION,
            openapi_version=API_VERSION,
            commit=commit,
        ),
        commit=commit,
        meta=make_meta(started_at=started_at),
    )
