"""DB 없이 공개 API 키 목록을 읽은 상태로 두는 시험 도우미."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

from fastapi import FastAPI
from kortravelcommon.external_keys.runtime import PublicApiKeys
from kortravelcommon.external_keys.store import hash_public_api_key
from kortravelcommon.service_tokens import ServiceKey
from sqlalchemy.ext.asyncio import AsyncEngine

from kortravelmap.api.public_keys import PUBLIC_API_KEY_TABLES

__all__ = ["public_api_keys_of", "use_public_api_keys"]


class _Engine:
    """키 목록 조회에는 준 행을, 호출 수 조회에는 빈 결과를 돌려준다."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[_Engine]:
        yield self

    async def execute(self, statement: Any, _parameters: Any = None) -> list[Any]:
        return self._rows if "key_hash" in str(statement) else []


def public_api_keys_of(
    *values: str, server_keys: tuple[ServiceKey, ...] = (), **conditions: Any
) -> PublicApiKeys:
    """이 원문들이 발급된 저장소. ``conditions``로 만료나 한도를 준다."""

    rows = [
        SimpleNamespace(
            **{
                "key_id": uuid4(),
                "key_hash": hash_public_api_key(value),
                "scopes": ["public:read"],
                "expires_at": None,
                "per_minute": None,
                "per_day": None,
                "sites": None,
                **conditions,
            }
        )
        for value in values
    ]
    now = time.time()
    keys = PublicApiKeys(
        cast("AsyncEngine", _Engine(rows)),
        PUBLIC_API_KEY_TABLES,
        server_keys=server_keys,
        # 시계를 멈춘다. 목록을 한 번만 읽으므로 느린 시험이 오래된 목록(503)으로 끝나거나,
        # 요청 사이에 분이 바뀌어 호출 한도가 새로 시작되는 일을 막는다.
        clock=lambda: now,
        monotonic=lambda: 0.0,
    )
    assert asyncio.run(keys.refresh())
    return keys


def use_public_api_keys(app: FastAPI, *values: str, **conditions: Any) -> PublicApiKeys:
    keys = public_api_keys_of(*values, **conditions)
    app.state.public_api_keys = keys
    return keys
