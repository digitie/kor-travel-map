"""``/admin/settings`` 라우터: 외부 서비스 API 키의 상태 조회와 저장·교체·삭제.

조회는 조회자, 쓰기는 관리자다(:mod:`kortravelmap.api.admin_roles`). 응답과 오류에는 값을
싣지 않는다.
"""

from __future__ import annotations

from datetime import datetime
from time import perf_counter
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from kortravelcommon.secrets import SECRET_KEY_MISSING, SECRET_KEY_MISSING_STATUS, SecretKeyMissing
from kortravelmap.infra.provider_credentials import (
    CREDENTIAL_KEY_ENV,
    InvalidProviderCredentialUpdate,
    ProviderCredentialStatus,
    ProviderCredentialWriteError,
    credential_cache,
    credential_cipher,
    normalize_provider_credential_update,
    provider_credential_statuses,
    update_provider_credentials,
)
from kortravelmap.settings import KorTravelMapSettings
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import AdminProxyContext, require_admin_frontend
from kortravelmap.api.db import get_session
from kortravelmap.api.response import Meta, make_meta

__all__ = ["router"]

router = APIRouter(prefix="/admin", tags=["admin-settings"])


class AdminSecretStatus(BaseModel):
    """저장된 비밀값의 상태. 값은 담지 않는다."""

    model_config = ConfigDict(extra="forbid")

    configured: bool
    hint: str | None = Field(default=None, max_length=4, description="끝 네 글자")
    error: Literal["SECRET_KEY_MISSING", "SECRET_DECRYPT_FAILED"] | None = Field(
        default=None,
        description="저장한 값을 읽을 수 없는 이유. 이때 환경 설정의 값으로 대신하지 않는다.",
    )


class AdminProviderCredentialRecord(BaseModel):
    """외부 서비스 API 키 하나의 상태."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    env_var: str
    consumer: Literal["api", "dagster"] = Field(description="이 키를 쓰는 프로세스")
    source: Literal["db", "env", "none"] = Field(
        description=(
            "지금 쓰는 값의 출처. `db`는 관리 화면에서 저장한 값, `env`는 환경 설정의 값이다. "
            "`none`은 저장한 값이 없고 API 프로세스의 환경 설정에도 없다는 뜻이다. `consumer`가 "
            "`dagster`면 수집 프로세스의 환경 설정에는 있을 수 있다."
        )
    )
    status: AdminSecretStatus
    updated_at: datetime | None = None
    updated_by: str | None = None


INVALID_PROVIDER_CREDENTIAL = "INVALID_PROVIDER_CREDENTIAL"


class AdminSettingsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    writable: bool = Field(description="암호화 key가 있어 새 값을 저장할 수 있는가")
    provider_credentials: list[AdminProviderCredentialRecord]


class AdminSettingsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: AdminSettingsData
    meta: Meta


class AdminSettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_credentials: dict[str, SecretStr | None] = Field(
        default_factory=dict,
        max_length=20,
        description="저장할 키(이름 → 값). 빈 값은 지금 값을 그대로 둔다.",
    )
    clear_provider_credentials: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="저장한 값을 삭제할 키 이름. 삭제하면 환경 설정의 값을 쓴다.",
    )


def _record(item: ProviderCredentialStatus) -> AdminProviderCredentialRecord:
    return AdminProviderCredentialRecord(
        name=item.credential.name,
        label=item.credential.label,
        env_var=item.credential.env_var,
        consumer=item.credential.consumer,
        source=item.source,
        status=AdminSecretStatus.model_validate(item.status.to_dict()),
        updated_at=item.updated_at,
        updated_by=item.updated_by,
    )


async def _response(
    session: AsyncSession, settings: KorTravelMapSettings, started_at: float
) -> AdminSettingsResponse:
    items = await provider_credential_statuses(session, settings)
    return AdminSettingsResponse(
        data=AdminSettingsData(
            writable=credential_cipher(settings) is not None,
            provider_credentials=[_record(item) for item in items],
        ),
        meta=make_meta(started_at=started_at),
    )


@router.get("/settings", response_model=AdminSettingsResponse)
async def get_admin_settings(
    _context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminSettingsResponse:
    """외부 서비스 API 키의 상태. 값은 반환하지 않는다."""

    return await _response(session, KorTravelMapSettings(), perf_counter())


@router.patch("/settings", response_model=AdminSettingsResponse)
async def patch_admin_settings(
    body: AdminSettingsUpdateRequest,
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminSettingsResponse:
    """외부 서비스 API 키를 저장·교체·삭제하고 새 상태를 돌려준다."""

    started_at = perf_counter()
    settings = KorTravelMapSettings()
    try:
        writes, clear = normalize_provider_credential_update(
            {
                name: value.get_secret_value() if value is not None else None
                for name, value in body.provider_credentials.items()
            },
            body.clear_provider_credentials,
        )
    except InvalidProviderCredentialUpdate as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            # 화면이 이 code의 문구를 그대로 보여 준다. 문구에는 입력한 값이 없다.
            detail={"code": INVALID_PROVIDER_CREDENTIAL, "message": str(exc), "details": {}},
        ) from None
    try:
        await update_provider_credentials(
            session,
            cipher=credential_cipher(settings),
            writes=writes,
            clear=clear,
            actor=context.actor,
        )
    except SecretKeyMissing:
        raise HTTPException(
            status_code=SECRET_KEY_MISSING_STATUS,
            detail={
                "code": SECRET_KEY_MISSING,
                "message": f"암호화 키({CREDENTIAL_KEY_ENV})가 없어 키를 저장할 수 없습니다.",
                "details": {},
            },
        ) from None
    except ProviderCredentialWriteError as exc:
        if exc.sqlstate != "55P03":
            raise
        # 앱 전체의 lock_timeout 처리(503, 다시 시도)와 같은 답이다. 문구만 이 화면에 맞춘다.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "LOCK_TIMEOUT",
                "message": "다른 요청이 같은 키를 바꾸는 중입니다. 잠시 뒤 다시 시도하세요.",
                "details": {},
            },
            headers={"Retry-After": "5"},
        ) from None
    await session.commit()
    # 이 프로세스는 바로, 다른 프로세스는 정해진 간격 안에 새 값을 읽는다.
    credential_cache.invalidate()
    return await _response(session, settings, started_at)
