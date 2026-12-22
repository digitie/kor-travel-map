"""공개 해수욕장/축제 view 조회 repository (T-222b).

본 모듈은 ``/v1/public/*`` HTTP 표면이 쓰는 읽기 전용 projection만 제공한다.
쿼리는 기존 infra 원칙(ADR-004)에 맞춰 raw SQL로 둔다. 공개 view의 판별 기준은
문서 drift가 있는 category가 아니라 domain detail이다:

- 해수욕장: ``kind='place'`` + **해양수산부 해수욕장 원천(``khoa_beaches``)이 primary로 붙음**
  (철회되지 않음) — T-BEACH-MERGE-OWNERSHIP 소유자 결정(2026-12-04). 병합 전·후 같은 장소가
  목록에 한 번만 나온다(병합 loser는 ``public_features``에 없다).
- 축제: ``kind='event'`` + ``detail.event_kind IN ('festival', 'cultural_festival')``
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "PublicBeachPage",
    "PublicBeachRow",
    "PublicFestivalMonthSummary",
    "PublicFestivalPage",
    "PublicFestivalRow",
    "PublicMapMarkerRow",
    "get_public_beach",
    "get_public_festival",
    "list_public_beach_markers",
    "list_public_beaches",
    "list_public_festival_markers",
    "list_public_festivals_monthly",
]

CursorKind = Literal["public_beaches", "public_festivals"]


@dataclass(frozen=True)
class PublicBeachRow:
    """해수욕장 공개 projection row.

    ``feature_uuid``는 T-VN-32C UUID 정본 병행 노출(additive).
    """

    feature_id: str
    display_name: str
    lon: float | None
    lat: float | None
    sido_code: str | None
    sigungu_code: str | None
    legal_dong_code: str | None
    address: dict[str, Any]
    detail: dict[str, Any]
    urls: dict[str, Any]
    source_raw_data: dict[str, Any]
    marker_icon: str | None
    marker_color: str | None
    source_providers: tuple[str, ...]
    updated_at: datetime
    feature_uuid: str | None = None
    source_provider: str | None = None
    """대표 원천(ADR-125·133)의 provider — ``source_raw_data``가 누구의 원문인지."""
    source_dataset_key: str | None = None
    """대표 원천의 dataset key(예: ``khoa_beaches``). 대표가 없으면 ``None``."""


@dataclass(frozen=True)
class PublicFestivalRow:
    """축제 공개 projection row.

    ``feature_uuid``는 T-VN-32C UUID 정본 병행 노출(additive).
    """

    feature_id: str
    festival_name: str
    lon: float | None
    lat: float | None
    sido_code: str | None
    sigungu_code: str | None
    legal_dong_code: str | None
    address: dict[str, Any]
    detail: dict[str, Any]
    urls: dict[str, Any]
    source_raw_data: dict[str, Any]
    marker_icon: str | None
    marker_color: str | None
    source_providers: tuple[str, ...]
    updated_at: datetime
    feature_uuid: str | None = None


@dataclass(frozen=True)
class PublicMapMarkerRow:
    """공개 지도 layer marker row.

    ``feature_uuid``는 T-VN-32C UUID 정본 병행 노출(additive).
    """

    feature_id: str
    name: str
    lon: float
    lat: float
    sigungu_code: str | None
    feature_uuid: str | None = None


@dataclass(frozen=True)
class PublicFestivalMonthSummary:
    """축제 월별 count summary."""

    year: int
    month: int
    count: int


@dataclass(frozen=True)
class PublicBeachPage:
    """해수욕장 공개 목록 keyset page."""

    items: tuple[PublicBeachRow, ...]
    next_cursor: str | None


@dataclass(frozen=True)
class PublicFestivalPage:
    """축제 공개 목록 keyset page."""

    items: tuple[PublicFestivalRow, ...]
    months: tuple[PublicFestivalMonthSummary, ...]
    next_cursor: str | None


_SOURCE_PROVIDERS_LATERAL_SQL: Final[str] = """
LEFT JOIN LATERAL (
    SELECT COALESCE(
        array_agg(DISTINCT dataset.provider ORDER BY dataset.provider)
            FILTER (WHERE dataset.provider IS NOT NULL),
        ARRAY[]::text[]
    ) AS source_providers
    FROM provider_sync.source_links AS sl
    JOIN provider_sync.source_entities AS se
      ON se.source_entity_key = sl.source_entity_key
    JOIN provider_sync.provider_datasets AS dataset
      ON dataset.provider_dataset_id = se.provider_dataset_id
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = se.source_entity_key
    JOIN provider_sync.source_records AS sr
      ON sr.source_entity_key = head.source_entity_key
     AND sr.source_record_key = head.current_source_record_key
    WHERE sl.feature_id = f.feature_id
) AS sp ON true
"""

#: 대표 원천(ADR-125)의 현재 원문. 대표는 유지된 ``feature.feature_primary_sources``가
#: 정하고(가장 먼저 붙은 primary 연결), 여기서는 그 entity의 head가 가리키는 record만
#: 읽는다 — 규칙을 다시 쓰지 않는다.
_PRIMARY_SOURCE_LATERAL_SQL: Final[str] = """
LEFT JOIN feature.feature_primary_sources AS ps_row
  ON ps_row.feature_id = f.feature_id
LEFT JOIN LATERAL (
    SELECT sr.raw_data AS source_raw_data
    FROM provider_sync.source_entity_heads AS head
    JOIN provider_sync.source_records AS sr
      ON sr.source_entity_key = head.source_entity_key
     AND sr.source_record_key = head.current_source_record_key
    WHERE head.source_entity_key = ps_row.source_entity_key
) AS ps ON true
"""

#: 대표 원천의 dataset(PK 조회). 해수욕장 view는 대표가 해양수산부 원천이면 원문 대체 조회를
#: 하지 않는다 — 그 원문은 변환기가 거른 자리표시·0을 그대로 담는다(ADR-129 결정 5).
_PRIMARY_SOURCE_DATASET_JOIN_SQL: Final[str] = """
LEFT JOIN provider_sync.provider_datasets AS ps_dataset
  ON ps_dataset.provider_dataset_id = ps_row.provider_dataset_id
"""

# 공개 여부는 ADR-067 ``feature.public_features`` projection이 정본이다 — 아래
# SQL은 그 projection만 FROM 하고 술어를 재구현하지 않는다(T-VN-04, F-1).
#
# T-VN-35(ADR-086): kind별 값의 정본은 subtype 테이블이다. 공개 판별 술어를
# free-form JSONB 탐침(``detail ->> 'place_kind'``)에서 **typed 컬럼**으로
# 옮긴다. kind 판정이 술어가 아니라 구조(어느 subtype에 행이 있는가)로 바뀌므로
# ``f.kind = 'place'`` 중복 술어는 사라진다 — subtype의 kind 상수 CHECK +
# ``(feature_id, kind)`` 복합 FK가 같은 것을 DB에서 강제한다. 응답 ``detail``은
# ``public_features``가 typed subtype 정본에서 조립한다.
_PUBLIC_BEACH_JOIN_SQL: Final[str] = """
JOIN feature.feature_places AS fp ON fp.feature_id = f.feature_id
"""

#: 해수욕장 목록 소속(T-BEACH-MERGE-OWNERSHIP 소유자 결정 2026-12-04): 해양수산부 해수욕장
#: 원천(``khoa_beaches``, dataset 활성)이 primary로 붙어 있고 철회되지 않은 Feature — 대표 규칙
#: (471)이 해양수산부를 고르는 "살아 있음" 조건과 같다. 범주 override로는 빠지지 않는다(연결이
#: 정본). ``place_kind``로 판정하면 병합 뒤 대표 원천에 따라 목록에서 빠질 수 있었다. 부분 질의는
#: dataset 1행 → ``idx_source_entities_provider_dataset`` →
#: ``idx_source_links_entity``로 약 300행이다.
_PUBLIC_BEACH_MEMBER_SQL: Final[str] = """
    SELECT beach_link.feature_id
    FROM provider_sync.provider_datasets AS beach_dataset
    JOIN provider_sync.source_entities AS beach_entity
      ON beach_entity.provider_dataset_id = beach_dataset.provider_dataset_id
    JOIN provider_sync.source_links AS beach_link
      ON beach_link.source_entity_key = beach_entity.source_entity_key
    WHERE beach_dataset.dataset_key = 'khoa_beaches'
      AND beach_link.source_role = 'primary'
      AND beach_dataset.is_active
      AND beach_entity.withdrawn_at IS NULL
"""

#: 상세(id 하나)는 이 술어로 충분하다.
_PUBLIC_BEACH_SOURCE_PREDICATE_SQL: Final[str] = f"""
f.feature_id IN ({_PUBLIC_BEACH_MEMBER_SQL})
"""

#: 목록과 marker는 해수욕장 id(약 300행)를 먼저 구하고 거기서 출발한다. ``f.feature_id IN (…)``로
#: 쓰면 공개 view의 표 7개와 합쳐 ``join_collapse_limit``(8)을 넘어 planner가 이 순서를 고르지
#: 못한다. 그래서 별도 CTE로 두고 FROM의 맨 앞에 놓는다. 한 Feature에 해수욕장 원천이 둘 붙을
#: 수 있어 ``DISTINCT``가 필요하다.
_PUBLIC_BEACH_MEMBER_CTE_SQL: Final[str] = f"""beach AS MATERIALIZED (
    SELECT DISTINCT member.feature_id FROM ({_PUBLIC_BEACH_MEMBER_SQL}) AS member
)"""

_PUBLIC_BEACH_FROM_SQL: Final[str] = f"""
FROM beach
JOIN feature.public_features AS f ON f.feature_id = beach.feature_id
{_PUBLIC_BEACH_JOIN_SQL}
"""

_PUBLIC_BEACH_REGION_WHERE_SQL: Final[str] = """
(CAST(:sido_code AS text) IS NULL OR f.sido_code = CAST(:sido_code AS text))
  AND (
    CAST(:sigungu_code AS text) IS NULL
    OR f.sigungu_code = CAST(:sigungu_code AS text)
  )
"""

#: 목록은 후보를 다 구해 한 쪽을 자른 뒤(``page``) 그 행에만 상세·원천을 붙인다. 바깥 정렬도
#: ``page``의 열로 한다 — ``f``의 열로 정렬하면 최신순 색인에서 출발하는 계획이 다시 가능해진다.
_PUBLIC_BEACH_LIST_SQL: Final[str] = f"""
WITH {_PUBLIC_BEACH_MEMBER_CTE_SQL},
candidates AS MATERIALIZED (
    SELECT f.feature_id, f.updated_at
    {_PUBLIC_BEACH_FROM_SQL}
    WHERE {_PUBLIC_BEACH_REGION_WHERE_SQL}
      AND (
        CAST(:q_pattern AS text) IS NULL
        OR f.name ILIKE CAST(:q_pattern AS text)
        OR COALESCE(f.address ->> 'road', '') ILIKE CAST(:q_pattern AS text)
        OR COALESCE(f.address ->> 'legal', '') ILIKE CAST(:q_pattern AS text)
        OR COALESCE(f.address ->> 'admin', '') ILIKE CAST(:q_pattern AS text)
      )
      AND (
        CAST(:cursor_updated_at AS timestamptz) IS NULL
        OR (
          f.updated_at,
          f.feature_id
        ) < (
          CAST(:cursor_updated_at AS timestamptz),
          CAST(:cursor_feature_id AS uuid)
        )
      )
),
page AS MATERIALIZED (
    SELECT feature_id, updated_at
    FROM candidates
    ORDER BY updated_at DESC, feature_id DESC
    LIMIT :limit
)
SELECT
    f.feature_id,
    CAST(f.feature_id AS text) AS feature_uuid,
    f.name AS display_name,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    f.sido_code,
    f.sigungu_code,
    f.legal_dong_code,
    f.address,
    f.detail,
    f.urls,
    ps.source_raw_data,
    ps_dataset.provider AS source_provider,
    ps_dataset.dataset_key AS source_dataset_key,
    f.marker_icon,
    f.marker_color,
    sp.source_providers,
    f.updated_at
FROM page
JOIN feature.public_features AS f ON f.feature_id = page.feature_id
{_SOURCE_PROVIDERS_LATERAL_SQL}
{_PRIMARY_SOURCE_LATERAL_SQL}
{_PRIMARY_SOURCE_DATASET_JOIN_SQL}
ORDER BY page.updated_at DESC, page.feature_id DESC
"""

_PUBLIC_BEACH_DETAIL_SQL: Final[str] = f"""
SELECT
    f.feature_id,
    CAST(f.feature_id AS text) AS feature_uuid,
    f.name AS display_name,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    f.sido_code,
    f.sigungu_code,
    f.legal_dong_code,
    f.address,
    f.detail,
    f.urls,
    ps.source_raw_data,
    ps_dataset.provider AS source_provider,
    ps_dataset.dataset_key AS source_dataset_key,
    f.marker_icon,
    f.marker_color,
    sp.source_providers,
    f.updated_at
FROM feature.public_features AS f
{_PUBLIC_BEACH_JOIN_SQL}
{_SOURCE_PROVIDERS_LATERAL_SQL}
{_PRIMARY_SOURCE_LATERAL_SQL}
{_PRIMARY_SOURCE_DATASET_JOIN_SQL}
WHERE {_PUBLIC_BEACH_SOURCE_PREDICATE_SQL}
  AND f.feature_id = CAST(:feature_id AS uuid)
"""

_PUBLIC_BEACH_MARKERS_SQL: Final[str] = f"""
WITH {_PUBLIC_BEACH_MEMBER_CTE_SQL}
SELECT
    f.feature_id,
    CAST(f.feature_id AS text) AS feature_uuid,
    f.name,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    f.sigungu_code
{_PUBLIC_BEACH_FROM_SQL}
WHERE {_PUBLIC_BEACH_REGION_WHERE_SQL}
  AND f.coord IS NOT NULL
  AND (
    NOT CAST(:bbox_enabled AS boolean)
    OR f.coord OPERATOR(x_extension.&&) x_extension.ST_MakeEnvelope(
        CAST(:min_lon AS double precision),
        CAST(:min_lat AS double precision),
        CAST(:max_lon AS double precision),
        CAST(:max_lat AS double precision),
        4326
    )
  )
ORDER BY f.name, f.feature_id
LIMIT :limit
"""

_PUBLIC_FESTIVAL_JOIN_SQL: Final[str] = """
JOIN feature.feature_events AS fe ON fe.feature_id = f.feature_id
"""

# ``event_kind``는 subtype에서 NOT NULL이고, backfill·writer 모두 결측을
# sentinel로 덮지 않고 거부한다(ADR-086 — ``'unknown'`` 가짜 값 폐기). 따라서
# 종전 공개 술어의 "event_kind가 없으면 축제로 본다" 분기는 **존재할 수 없는
# 상태를 위한 방어**가 됐고, typed 컬럼을 직접 비교한다. 실측: bench 1,246
# event 전 행이 event_kind 보유(구·신 술어 동치 1,246 = 1,246).
_PUBLIC_FESTIVAL_KIND_WHERE_SQL: Final[str] = """
fe.event_kind IN ('festival', 'cultural_festival')
"""

# 날짜 비교가 ``text -> date`` 왕복 없이 typed 컬럼끼리 이뤄진다 — 종전
# ``NULLIF(f.detail ->> 'starts_on', '')::date``는 오염된 한 행이 22007로 공개
# API를 통째로 500 시킬 수 있는 형태였고(admin 쪽 pg_input_is_valid 가드와 같은
# 문제), subtype이 date 타입을 강제하면서 그 실패 모드가 사라진다.
# 선택 bbox — `&&`는 `feature.features.coord`(geometry 4326) GiST 인덱스를 그대로 탄다.
# 좌표를 변환하지 않는다(ADR-012). bbox가 꺼져 있으면 좌표 없는 행도 남는다.
_PUBLIC_FESTIVAL_BBOX_WHERE_SQL: Final[str] = """
(
    NOT CAST(:bbox_enabled AS boolean)
    OR f.coord OPERATOR(x_extension.&&) x_extension.ST_MakeEnvelope(
        CAST(:min_lon AS double precision),
        CAST(:min_lat AS double precision),
        CAST(:max_lon AS double precision),
        CAST(:max_lat AS double precision),
        4326
    )
)
"""

_PUBLIC_FESTIVAL_BASE_WHERE_SQL: Final[str] = f"""
{_PUBLIC_FESTIVAL_KIND_WHERE_SQL}
  AND {_PUBLIC_FESTIVAL_BBOX_WHERE_SQL}
  AND (CAST(:sido_code AS text) IS NULL OR f.sido_code = CAST(:sido_code AS text))
  AND (
    CAST(:sigungu_code AS text) IS NULL
    OR f.sigungu_code = CAST(:sigungu_code AS text)
  )
  AND fe.starts_on <= CAST(:month_end AS date)
  AND (fe.ends_on IS NULL OR fe.ends_on >= CAST(:month_start AS date))
"""

_PUBLIC_FESTIVAL_LIST_SQL: Final[str] = f"""
SELECT
    f.feature_id,
    CAST(f.feature_id AS text) AS feature_uuid,
    f.name AS festival_name,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    f.sido_code,
    f.sigungu_code,
    f.legal_dong_code,
    f.address,
    f.detail,
    f.urls,
    ps.source_raw_data,
    f.marker_icon,
    f.marker_color,
    sp.source_providers,
    f.updated_at
FROM feature.public_features AS f
{_PUBLIC_FESTIVAL_JOIN_SQL}
{_SOURCE_PROVIDERS_LATERAL_SQL}
{_PRIMARY_SOURCE_LATERAL_SQL}
WHERE {_PUBLIC_FESTIVAL_BASE_WHERE_SQL}
  AND (
    CAST(:cursor_start_date AS date) IS NULL
    OR (
      fe.starts_on,
      f.updated_at,
      f.feature_id
    ) > (
      CAST(:cursor_start_date AS date),
      CAST(:cursor_updated_at AS timestamptz),
      CAST(:cursor_feature_id AS uuid)
    )
  )
ORDER BY fe.starts_on ASC, f.updated_at ASC, f.feature_id ASC
LIMIT :limit
"""

_PUBLIC_FESTIVAL_DETAIL_SQL: Final[str] = f"""
SELECT
    f.feature_id,
    CAST(f.feature_id AS text) AS feature_uuid,
    f.name AS festival_name,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    f.sido_code,
    f.sigungu_code,
    f.legal_dong_code,
    f.address,
    f.detail,
    f.urls,
    ps.source_raw_data,
    f.marker_icon,
    f.marker_color,
    sp.source_providers,
    f.updated_at
FROM feature.public_features AS f
{_PUBLIC_FESTIVAL_JOIN_SQL}
{_SOURCE_PROVIDERS_LATERAL_SQL}
{_PRIMARY_SOURCE_LATERAL_SQL}
WHERE {_PUBLIC_FESTIVAL_KIND_WHERE_SQL}
  AND f.feature_id = CAST(:feature_id AS uuid)
"""

_PUBLIC_FESTIVAL_MARKERS_SQL: Final[str] = f"""
SELECT
    f.feature_id,
    CAST(f.feature_id AS text) AS feature_uuid,
    f.name,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    f.sigungu_code
FROM feature.public_features AS f
{_PUBLIC_FESTIVAL_JOIN_SQL}
WHERE {_PUBLIC_FESTIVAL_BASE_WHERE_SQL}
  AND f.coord IS NOT NULL
ORDER BY fe.starts_on ASC, f.name, f.feature_id
LIMIT :limit
"""

_PUBLIC_FESTIVAL_MONTH_SUMMARY_SQL: Final[str] = f"""
WITH months AS (
    SELECT generate_series(
        date_trunc('month', CAST(:month_start AS date)) - interval '1 month',
        date_trunc('month', CAST(:month_start AS date)) + interval '1 month',
        interval '1 month'
    )::date AS month_start
)
SELECT
    EXTRACT(YEAR FROM m.month_start)::int AS year,
    EXTRACT(MONTH FROM m.month_start)::int AS month,
    count(f.feature_id)::int AS count
FROM months AS m
LEFT JOIN (
    feature.public_features AS f
    {_PUBLIC_FESTIVAL_JOIN_SQL}
  ) ON {_PUBLIC_FESTIVAL_KIND_WHERE_SQL}
 AND (CAST(:sido_code AS text) IS NULL OR f.sido_code = CAST(:sido_code AS text))
 AND (
   CAST(:sigungu_code AS text) IS NULL
   OR f.sigungu_code = CAST(:sigungu_code AS text)
 )
 AND {_PUBLIC_FESTIVAL_BBOX_WHERE_SQL}
 AND fe.starts_on <= (m.month_start + interval '1 month' - interval '1 day')::date
 AND (fe.ends_on IS NULL OR fe.ends_on >= m.month_start)
GROUP BY m.month_start
ORDER BY m.month_start
"""


def _decode_cursor(cursor: str | None, *, kind: CursorKind) -> dict[str, Any]:
    if cursor is None:
        return {}
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError("invalid public view cursor") from exc
    if not isinstance(payload, dict) or payload.get("kind") != kind:
        raise ValueError("invalid public view cursor")
    feature_id = payload.get("feature_id")
    updated_at = payload.get("updated_at")
    if not isinstance(feature_id, str) or not feature_id:
        raise ValueError("invalid public view cursor")
    if not isinstance(updated_at, str) or not updated_at:
        raise ValueError("invalid public view cursor")
    return payload


def _encode_cursor(
    *,
    kind: CursorKind,
    feature_id: str,
    updated_at: datetime,
    start_date: date | None = None,
) -> str:
    payload: dict[str, Any] = {
        "kind": kind,
        "feature_id": feature_id,
        "updated_at": updated_at.isoformat(),
    }
    if start_date is not None:
        payload["start_date"] = start_date.isoformat()
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _beach_cursor_params(cursor: str | None) -> dict[str, Any]:
    payload = _decode_cursor(cursor, kind="public_beaches")
    if not payload:
        return {"cursor_updated_at": None, "cursor_feature_id": None}
    try:
        updated_at = datetime.fromisoformat(str(payload["updated_at"]))
    except ValueError as exc:
        raise ValueError("invalid public view cursor") from exc
    return {
        "cursor_updated_at": updated_at,
        "cursor_feature_id": payload["feature_id"],
    }


def _festival_cursor_params(cursor: str | None) -> dict[str, Any]:
    payload = _decode_cursor(cursor, kind="public_festivals")
    if not payload:
        return {
            "cursor_start_date": None,
            "cursor_updated_at": None,
            "cursor_feature_id": None,
        }
    try:
        start_date = date.fromisoformat(str(payload["start_date"]))
        updated_at = datetime.fromisoformat(str(payload["updated_at"]))
    except (KeyError, ValueError) as exc:
        raise ValueError("invalid public view cursor") from exc
    return {
        "cursor_start_date": start_date,
        "cursor_updated_at": updated_at,
        "cursor_feature_id": payload["feature_id"],
    }


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        loaded = json.loads(value)
        if isinstance(loaded, dict):
            return loaded
    return {}


def _source_providers(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(item) for item in value if item is not None)


def _q_pattern(q: str | None) -> str | None:
    if q is None:
        return None
    stripped = q.strip()
    if not stripped:
        return None
    return f"%{stripped}%"


def _beach_row(row: Any) -> PublicBeachRow:
    lon = row["lon"]
    lat = row["lat"]
    feature_uuid = row.get("feature_uuid")
    return PublicBeachRow(
        feature_id=str(row["feature_id"]),
        feature_uuid=str(feature_uuid) if feature_uuid is not None else None,
        display_name=str(row["display_name"]),
        lon=float(lon) if lon is not None else None,
        lat=float(lat) if lat is not None else None,
        sido_code=row["sido_code"],
        sigungu_code=row["sigungu_code"],
        legal_dong_code=row["legal_dong_code"],
        address=_json_object(row["address"]),
        detail=_json_object(row["detail"]),
        urls=_json_object(row["urls"]),
        source_raw_data=_json_object(row["source_raw_data"]),
        marker_icon=row["marker_icon"],
        marker_color=row["marker_color"],
        source_providers=_source_providers(row["source_providers"]),
        updated_at=row["updated_at"],
        source_provider=row.get("source_provider"),
        source_dataset_key=row.get("source_dataset_key"),
    )


def _festival_row(row: Any) -> PublicFestivalRow:
    lon = row["lon"]
    lat = row["lat"]
    feature_uuid = row.get("feature_uuid")
    return PublicFestivalRow(
        feature_id=str(row["feature_id"]),
        feature_uuid=str(feature_uuid) if feature_uuid is not None else None,
        festival_name=str(row["festival_name"]),
        lon=float(lon) if lon is not None else None,
        lat=float(lat) if lat is not None else None,
        sido_code=row["sido_code"],
        sigungu_code=row["sigungu_code"],
        legal_dong_code=row["legal_dong_code"],
        address=_json_object(row["address"]),
        detail=_json_object(row["detail"]),
        urls=_json_object(row["urls"]),
        source_raw_data=_json_object(row["source_raw_data"]),
        marker_icon=row["marker_icon"],
        marker_color=row["marker_color"],
        source_providers=_source_providers(row["source_providers"]),
        updated_at=row["updated_at"],
    )


def _marker_row(row: Any) -> PublicMapMarkerRow:
    feature_uuid = row.get("feature_uuid")
    return PublicMapMarkerRow(
        feature_id=str(row["feature_id"]),
        feature_uuid=str(feature_uuid) if feature_uuid is not None else None,
        name=str(row["name"]),
        lon=float(row["lon"]),
        lat=float(row["lat"]),
        sigungu_code=row["sigungu_code"],
    )


def _bbox_params(
    *,
    min_lon: float | None,
    min_lat: float | None,
    max_lon: float | None,
    max_lat: float | None,
) -> dict[str, Any]:
    bbox_values = (min_lon, min_lat, max_lon, max_lat)
    bbox_enabled = all(value is not None for value in bbox_values)
    if not bbox_enabled:
        return {
            "bbox_enabled": False,
            "min_lon": 0.0,
            "min_lat": 0.0,
            "max_lon": 0.0,
            "max_lat": 0.0,
        }
    if min_lon is None or min_lat is None or max_lon is None or max_lat is None:
        raise ValueError("bbox는 min_lon/min_lat/max_lon/max_lat를 모두 지정해야 합니다.")
    if min_lon > max_lon or min_lat > max_lat:
        raise ValueError("bbox min 값은 max 값보다 클 수 없습니다.")
    return {
        "bbox_enabled": True,
        "min_lon": min_lon,
        "min_lat": min_lat,
        "max_lon": max_lon,
        "max_lat": max_lat,
    }


def _base_params(
    *,
    sido_code: str | None = None,
    sigungu_code: str | None = None,
) -> dict[str, Any]:
    return {"sido_code": sido_code, "sigungu_code": sigungu_code}


async def list_public_beaches(
    session: AsyncSession,
    *,
    sido_code: str | None = None,
    sigungu_code: str | None = None,
    q: str | None = None,
    page_size: int = 50,
    cursor: str | None = None,
) -> PublicBeachPage:
    """공개 해수욕장 목록을 keyset cursor로 조회한다."""

    params = {
        **_base_params(sido_code=sido_code, sigungu_code=sigungu_code),
        **_beach_cursor_params(cursor),
        "q_pattern": _q_pattern(q),
        "limit": page_size + 1,
    }
    rows = (
        await session.execute(text(_PUBLIC_BEACH_LIST_SQL), params)
    ).mappings().all()
    items = tuple(_beach_row(row) for row in rows[:page_size])
    next_cursor = (
        _encode_cursor(
            kind="public_beaches",
            feature_id=items[-1].feature_id,
            updated_at=items[-1].updated_at,
        )
        if len(rows) > page_size and items
        else None
    )
    return PublicBeachPage(items=items, next_cursor=next_cursor)


async def get_public_beach(
    session: AsyncSession,
    *,
    feature_id: str,
) -> PublicBeachRow | None:
    """해수욕장 공개 상세 1건을 조회한다."""

    row = (
        await session.execute(
            text(_PUBLIC_BEACH_DETAIL_SQL),
            {"feature_id": feature_id},
        )
    ).mappings().first()
    return _beach_row(row) if row is not None else None


async def list_public_beach_markers(
    session: AsyncSession,
    *,
    sido_code: str | None = None,
    sigungu_code: str | None = None,
    min_lon: float | None = None,
    min_lat: float | None = None,
    max_lon: float | None = None,
    max_lat: float | None = None,
    max_items: int = 500,
) -> tuple[PublicMapMarkerRow, ...]:
    """공개 해수욕장 지도 marker를 조회한다."""

    params = {
        **_base_params(sido_code=sido_code, sigungu_code=sigungu_code),
        **_bbox_params(
            min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat
        ),
        "limit": max_items,
    }
    rows = (
        await session.execute(text(_PUBLIC_BEACH_MARKERS_SQL), params)
    ).mappings().all()
    return tuple(_marker_row(row) for row in rows)


async def list_public_festivals_monthly(
    session: AsyncSession,
    *,
    month_start: date,
    month_end: date,
    sido_code: str | None = None,
    sigungu_code: str | None = None,
    min_lon: float | None = None,
    min_lat: float | None = None,
    max_lon: float | None = None,
    max_lat: float | None = None,
    page_size: int = 12,
    cursor: str | None = None,
    include_months: bool = True,
) -> PublicFestivalPage:
    """공개 월별 축제 목록과 선택적 전후 월 count summary를 조회한다.

    bbox(4값 모두)를 주면 목록과 월 count 모두 그 범위 안 좌표의 축제로 좁힌다.
    """

    base = {
        **_base_params(sido_code=sido_code, sigungu_code=sigungu_code),
        **_bbox_params(
            min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat
        ),
        "month_start": month_start,
        "month_end": month_end,
    }
    rows = (
        await session.execute(
            text(_PUBLIC_FESTIVAL_LIST_SQL),
            {
                **base,
                **_festival_cursor_params(cursor),
                "limit": page_size + 1,
            },
        )
    ).mappings().all()
    items = tuple(_festival_row(row) for row in rows[:page_size])
    next_cursor = None
    if len(rows) > page_size and items:
        detail = items[-1].detail
        start_raw = detail.get("starts_on")
        if isinstance(start_raw, str):
            next_cursor = _encode_cursor(
                kind="public_festivals",
                feature_id=items[-1].feature_id,
                updated_at=items[-1].updated_at,
                start_date=date.fromisoformat(start_raw),
            )

    months: tuple[PublicFestivalMonthSummary, ...] = ()
    if include_months:
        month_rows = (
            await session.execute(text(_PUBLIC_FESTIVAL_MONTH_SUMMARY_SQL), base)
        ).mappings().all()
        months = tuple(
            PublicFestivalMonthSummary(
                year=int(row["year"]),
                month=int(row["month"]),
                count=int(row["count"]),
            )
            for row in month_rows
        )
    return PublicFestivalPage(items=items, months=months, next_cursor=next_cursor)


async def get_public_festival(
    session: AsyncSession,
    *,
    feature_id: str,
) -> PublicFestivalRow | None:
    """축제 공개 상세 1건을 조회한다."""

    row = (
        await session.execute(
            text(_PUBLIC_FESTIVAL_DETAIL_SQL),
            {"feature_id": feature_id},
        )
    ).mappings().first()
    return _festival_row(row) if row is not None else None


async def list_public_festival_markers(
    session: AsyncSession,
    *,
    month_start: date,
    month_end: date,
    min_lon: float | None = None,
    min_lat: float | None = None,
    max_lon: float | None = None,
    max_lat: float | None = None,
    max_items: int = 500,
) -> tuple[PublicMapMarkerRow, ...]:
    """공개 축제 지도 marker를 조회한다."""

    params = {
        **_base_params(),
        "month_start": month_start,
        "month_end": month_end,
        **_bbox_params(
            min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat
        ),
        "limit": max_items,
    }
    rows = (
        await session.execute(text(_PUBLIC_FESTIVAL_MARKERS_SQL), params)
    ).mappings().all()
    return tuple(_marker_row(row) for row in rows)
