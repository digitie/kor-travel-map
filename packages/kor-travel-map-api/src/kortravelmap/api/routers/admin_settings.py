"""``/admin/settings`` 라우터: 외부 서비스 API 키의 상태 조회와 저장·교체·삭제.

조회는 조회자, 쓰기는 관리자다(:mod:`kortravelmap.api.admin_roles`). 응답과 오류에는 값을
싣지 않는다. 모델과 규칙은 :mod:`kortravelcommon.provider_keys`의 것이다.
"""

from __future__ import annotations

from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from kortravelcommon.provider_keys import AsyncProviderKeys, ProviderKeyError
from kortravelcommon.provider_keys.api import (
    PROVIDER_KEY_ERRORS,
    ProviderKeySettings,
    ProviderKeyUpdate,
    provider_key_settings,
)
from kortravelcommon.secrets import (
    SECRET_KEY_MISSING,
    SECRET_KEY_MISSING_STATUS,
    SecretKeyMissing,
)
from kortravelmap.infra.provider_credentials import api_provider_keys
from kortravelmap.settings import CREDENTIAL_KEY_ENV, KorTravelMapSettings
from pydantic import BaseModel, ConfigDict

from kortravelmap.api.auth import AdminProxyContext, require_admin_frontend
from kortravelmap.api.db import get_engine
from kortravelmap.api.response import Meta, make_meta

__all__ = ["router"]

router = APIRouter(prefix="/admin", tags=["admin-settings"])


class AdminSettingsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProviderKeySettings
    meta: Meta


async def _provider_keys() -> AsyncProviderKeys:
    return api_provider_keys(await get_engine(), KorTravelMapSettings())


def _problem(exc: ProviderKeyError | SecretKeyMissing) -> HTTPException:
    """화면은 이 ``code``와 문구를 그대로 쓴다. 문구에는 입력한 값이 없다."""
    if isinstance(exc, SecretKeyMissing):
        return HTTPException(
            status_code=SECRET_KEY_MISSING_STATUS,
            detail={
                "code": SECRET_KEY_MISSING,
                "message": f"암호화 키({CREDENTIAL_KEY_ENV})가 없어 키를 저장할 수 없습니다.",
                "details": {},
            },
        )
    return HTTPException(
        status_code=exc.status,
        detail={"code": exc.code, "message": str(exc), "details": {}},
        headers={"Retry-After": str(exc.retry_after)} if exc.retry_after else None,
    )


@router.get("/settings", response_model=AdminSettingsResponse)
async def get_admin_settings(
    _context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    keys: Annotated[AsyncProviderKeys, Depends(_provider_keys)],
) -> AdminSettingsResponse:
    """외부 서비스 API 키의 상태. 값은 반환하지 않는다."""

    started_at = perf_counter()
    try:
        statuses = await keys.statuses()
    except PROVIDER_KEY_ERRORS as exc:
        raise _problem(exc) from None
    return AdminSettingsResponse(
        data=provider_key_settings(keys, statuses), meta=make_meta(started_at=started_at)
    )


@router.patch("/settings", response_model=AdminSettingsResponse)
async def patch_admin_settings(
    body: ProviderKeyUpdate,
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    keys: Annotated[AsyncProviderKeys, Depends(_provider_keys)],
) -> AdminSettingsResponse:
    """외부 서비스 API 키를 저장·교체·삭제하고 새 상태를 돌려준다."""

    started_at = perf_counter()
    try:
        statuses = await keys.save(body.provider_keys, actor=context.actor)
    except PROVIDER_KEY_ERRORS as exc:
        raise _problem(exc) from None
    return AdminSettingsResponse(
        data=provider_key_settings(keys, statuses), meta=make_meta(started_at=started_at)
    )
