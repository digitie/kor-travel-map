"""외부에 발급하는 공개 API 키의 표 선언. 저장, 확인, 한도, 사용량은 공용 코드가 맡는다."""

from __future__ import annotations

from typing import Final

from kortravelcommon.external_keys.store import PublicApiKeyTables, public_api_key_tables
from kortravelcommon.web.external_keys import ExternalReadPolicy
from sqlalchemy import MetaData

__all__ = ["EXTERNAL_READ", "PUBLIC_API_KEY_TABLES", "PUBLIC_READ_PATHS"]

#: 표는 migration 489가 만든다. ORM entity가 아니므로 앱의 metadata에 넣지 않는다.
PUBLIC_API_KEY_TABLES: Final[PublicApiKeyTables] = public_api_key_tables(MetaData(), schema="ops")

# 등록한 경로 틀에만 외부 읽기를 허용한다. 경로 분류와 런타임이 같은 목록을 쓴다.
PUBLIC_READ_PATHS: Final = frozenset(
    {
        "/v1/categories",
        "/v1/place-attributes",
        "/v1/curations",
        "/v1/curations/collections",
        "/v1/curations/collections/{collection_id}",
        "/v1/curations/features/{feature_id}",
        "/v1/features",
        "/v1/features/in-bounds",
        "/v1/features/nearby",
        "/v1/features/nearby/by-target",
        "/v1/features/containing-areas",
        "/v1/features/rail-stations",
        "/v1/features/search",
        "/v1/features/{feature_id}",
        "/v1/features/{feature_id}/boundaries",
        "/v1/features/{feature_id}/contained-features",
        "/v1/features/{feature_id}/containing-areas",
        "/v1/features/{feature_id}/price",
        "/v1/features/{feature_id}/price/snapshot",
        "/v1/providers",
        "/v1/providers/{provider}/last-sync",
        "/v1/public/beaches",
        "/v1/public/beaches/map-markers",
        "/v1/public/beaches/{feature_id}",
        "/v1/public/festivals/map-markers",
        "/v1/public/festivals/monthly",
        "/v1/public/festivals/{feature_id}",
    }
)
EXTERNAL_READ: Final = ExternalReadPolicy("map", PUBLIC_READ_PATHS)
