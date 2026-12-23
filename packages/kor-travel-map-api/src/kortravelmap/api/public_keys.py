"""외부에 발급하는 공개 API 키의 표 선언. 저장, 확인, 한도, 사용량은 공용 코드가 맡는다."""

from __future__ import annotations

from typing import Final

from kortravelcommon.external_keys.store import PublicApiKeyTables, public_api_key_tables
from sqlalchemy import MetaData

__all__ = ["PUBLIC_API_KEY_TABLES"]

#: 표는 migration 489가 만든다. ORM entity가 아니므로 앱의 metadata에 넣지 않는다.
PUBLIC_API_KEY_TABLES: Final[PublicApiKeyTables] = public_api_key_tables(MetaData(), schema="ops")
