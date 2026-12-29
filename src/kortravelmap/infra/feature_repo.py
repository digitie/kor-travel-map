"""``kortravelmap.infra.feature_repo`` — Feature 적재/조회 raw SQL repository.

``FeatureBundle`` (provider 변환 출력)을 ``feature.features`` / ``provider_sync.
source_records`` / ``provider_sync.source_links`` 3 테이블에 한 transaction으로
upsert하는 **첫 DB write 경로** (ADR-004 raw SQL, ORM은 매핑만).

T-VN-35 / ADR-086 — kind별 typed subtype
----------------------------------------

kind별 상세와 geometry의 **정본은 subtype 5종**(``feature_places``/
``feature_events``/``feature_notices``/``feature_routes``/``feature_areas``)이다.
core ``feature.features``에는 ``detail`` JSONB도 ``geom``도 없다(alembic 0084~0086).

- **write**: ``upsert_feature``가 core upsert 직후 같은 트랜잭션에서
  ``feature_subtype.subtype_upsert_sql``을 실행한다. 파생 detail 쓰기는 없다.
- **read**: 공개 조회는 ``feature.public_features``, 비공개 상세는 code-level
  typed core+subtype 명시 조립을 사용한다. private read view는 없다.
- **공간 술어만 예외**: view의 ``geom``은 조인 산출 컬럼이라 인덱스가 없으므로
  bbox 후보 판정은 GiST가 있는 subtype 테이블을 직접 참조한다
  (``_bbox_geometry_ids_sql``).

설계 원칙
---------
- **raw SQL ``text()``만** (ADR-004) — `_SQL` 상수로 모아 EXPLAIN 검증 친화.
- **commit은 호출자 책임** — 본 repo는 ``session.execute``만, transaction 경계는
  ``AsyncKorTravelMapClient.load_feature_bundles`` 또는 호출자가 잡는다 (단위 of work).
- **idempotent** — 모든 upsert는 ``ON CONFLICT ... DO UPDATE`` (재적재 안전,
  test-strategy §4.4). source_records는 payload_hash가 PK 구성요소라
  ``DO NOTHING`` (이력 보존, ADR-017).
- **coord_5179는 건드리지 않음** (ADR-012 STORED generated) — ``coord``만 INSERT.
- **ST_Transform을 술어에 쓰지 않음** (ADR-012) — 좌표 INSERT는
  ``x_extension.ST_SetSRID(x_extension.ST_MakePoint(lon,lat),4326)``.
- **PostGIS 함수는 ``x_extension.`` 스키마 한정** (ADR-008) — raw SQL은 DML 실행
  connection의 search_path에 의존하지 않도록 명시 qualify (asyncpg pool 연결마다
  search_path 보장이 어려움 → ``function st_makepoint does not exist`` 회피).

ADR 참조
--------
- ADR-002 — async-only
- ADR-004 — ORM 매핑만, 쿼리는 raw SQL ``text()``
- ADR-012 — ``coord``(4326)만 저장, ``coord_5179``는 generated, ``ST_Transform`` 술어 금지
- ADR-017 — source_record 이력 보존 (DO NOTHING)
- ADR-018 — ``Feature.detail``은 kind에 맞는 모델
- ADR-086 — kind별 typed subtype이 상세·geometry 정본, core는 공통 축만
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import math
import os
import re
import unicodedata
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from kortravelcommon.pg_errors import original_sqlstate
from pydantic import ValidationError
from sqlalchemy import bindparam, event, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import Text

from kortravelmap.category import (
    PARKING_CATEGORY_PREFIX,
    PARKING_DISPLAY_LABEL,
    PARKING_NAME_MARKER,
    PLACE_CATEGORY_SEARCH_GROUP_BY_TIER1,
    PLACE_CATEGORY_SEARCH_GROUP_FALLBACK,
    PLACE_CATEGORY_SEARCH_GROUP_PREFIX_OVERRIDES,
    SEARCH_DESTINATION_GROUP_MAX,
    SEARCH_NAME_SUFFIX_PATTERNS,
    SEARCH_NAME_SUFFIX_TIER1_CODES,
    SEARCH_NAMED_DESTINATION_EXACT_GROUP,
)
from kortravelmap.core.address_region import is_north_korea_address
from kortravelmap.core.events import has_required_event_details
from kortravelmap.core.exceptions import (
    FeatureSearchCursorInvalidError,
    FeatureSearchCursorQueryMismatchError,
    FeatureSearchCursorTamperedError,
    FeatureSearchCursorVersionUnsupportedError,
)
from kortravelmap.core.feature_match import FeatureMatch
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.core.search_name import LATIN_BRACKET_NAME_PATTERN
from kortravelmap.core.search_region import (
    RegionSearch,
    SearchRegionEntry,
    build_region_token_index,
    search_query_category_intent,
    search_query_tokens,
    split_region_query,
)
from kortravelmap.dto import Address, EventDetail
from kortravelmap.infra.canonical_feature_ids import resolve_canonical_feature_ids
from kortravelmap.infra.domain_command_repo import (
    canonical_domain_command_fingerprint,
    create_domain_command_claim,
    create_domain_command_record,
    lock_domain_command,
)
from kortravelmap.infra.feature_geocode_load import (
    StoredGeoColumns,
    address_column_values,
    differing_columns,
    empty_answer_guard,
    keep_partially_regressed_fields,
    override_mismatches,
    provider_code_present,
    read_stored_geo_columns,
    read_stored_geo_columns_many,
    record_override_geo_stale,
)
from kortravelmap.infra.feature_geocode_stamp_repo import (
    decide_outcome,
    is_stale,
    stale_among,
    upsert_stamps,
)
from kortravelmap.infra.feature_identity import FeatureIdentityAnchorError
from kortravelmap.infra.feature_projection import (
    TYPED_FEATURE_DETAIL_COLUMNS_SQL,
    typed_feature_detail_joins_sql,
)
from kortravelmap.infra.feature_subtype import subtype_params, write_subtype
from kortravelmap.infra.lock_wait import (
    FEATURE_CURATION_WRITE_WAIT_INFO_KEY as FEATURE_CURATION_WRITE_WAIT_INFO_KEY,
)
from kortravelmap.infra.lock_wait import execute_with_lock_wait, pop_armed_lock_wait
from kortravelmap.infra.primary_source import primary_source_display_join_sql
from kortravelmap.infra.provider_field_candidates import (
    capture_provider_field_candidates,
    provider_field_shadow_enabled,
)
from kortravelmap.infra.public_read_budget import (
    apply_public_read_budget,
    public_read_statement_timeout_ms,
)
from kortravelmap.infra.search_prominence_repo import (
    SEARCH_PROMINENCE_DEFAULT,
    SEARCH_PROMINENCE_MAX,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Collection, Iterable, Mapping, Sequence

    from sqlalchemy.engine import Connection, ExceptionContext, Transaction
    from sqlalchemy.orm import SessionTransaction

    from kortravelmap.dto import Feature, FeatureBundle, SourceLink, SourceRecord
    from kortravelmap.dto.geo_dataset import GeoLoadContext, ReverseOutcome

__all__ = [
    "DEFAULT_PRICE_STALE_HIDE_DAYS",
    "EnrichmentLoadResult",
    "FeatureLoadResult",
    "capture_provider_curation_input",
    "FeatureBatchItemRow",
    "FeatureSearchPage",
    "FeatureSearchRow",
    "NearbyFeaturePage",
    "NearbyFeatureRow",
    "ProviderFeatureState",
    "load_source_record_links",
    "upsert_feature",
    "upsert_source_record",
    "upsert_source_link",
    "load_bundle",
    "load_bundles",
    "ProviderEntityReobservationConflict",
    "find_unchanged_active_source_entities",
    "reobserve_unchanged_source_entities",
    "load_authoritative_notice_snapshot",
    "load_notice_event_bundles",
    "retire_features_absent_from_snapshot",
    "retire_features_by_source_entity_ids",
    "retire_features_withdrawn_by_provider",
    "find_active_primary_source_entities",
    "retire_geometryless_area_features_by_source",
    "retire_placeless_events_superseded_by_venue",
    "NoticeReconcileResult",
    "NoticeFeatureLoadResult",
    "get_notice_snapshot_watermark",
    "supersede_stale_notice_features",
    "purge_expired_notices",
    "get_feature_row",
    "get_feature_rows_by_ids",
    "get_public_feature_row",
    "get_public_feature_rows_by_ids",
    "get_service_feature_batch_items",
    "public_active_notice_filter_sql",
    "public_active_notice_feature_identities",
    "list_primary_place_locator",
    "find_place_features_without_phone",
    "set_feature_phones",
    "features_in_bbox",
    "features_contained_in_area",
    "areas_containing_point",
    "CONTAINING_AREAS_MAX_LIMIT",
    "encode_bbox_cursor",
    "SEARCH_WHITESPACE_CODEPOINTS",
    "search_alias_key",
    "search_features",
    "features_nearby_poi_cache_target",
]

_LOG = logging.getLogger(__name__)

_FEATURE_CURATION_WRITE_LOCK_SQL: Final[str] = """
WITH protocol_gate AS MATERIALIZED (
  SELECT ops.lock_scoped_feature_write_protocol(true)
)
SELECT pg_catalog.pg_advisory_xact_lock(
  pg_catalog.hashtextextended('feature-curation-write', 0)
)
FROM protocol_gate
"""


_FEATURE_WRITE_PROTOCOL_SQL: Final[str] = "SELECT ops.lock_scoped_feature_write_protocol(true)"


def arm_feature_curation_write_wait(session: AsyncSession, wait_ms: int) -> None:
    """이 session의 **첫** ``feature-curation-write`` 획득이 ``wait_ms``까지 기다리게 한다.

    provider 적재 transaction 전용이다(client의 적재 메서드가 session을 연 직후 부른다).
    Dagster 엔진의 ``lock_timeout=30000``은 다른 적재의 쓰기 단계 뒤에서 30초만 기다리고
    55P03으로 죽었다(2026-10-22). 잠금 의미·순서(ADR-111 §2)는 그대로이고, 대기 상한만 그 한
    문장에서 늘어난다. API/관리 단건 writer·reconcile sensor·completion sweep은 이 함수를 부르지
    않으므로 **자기 상한**(5s·ADR-112 예산)은 그대로다 — 다만 줄 선 적재들이 fence를 쉬지 않고
    이어 잡으면 그들이 fence를 얻을 틈이 줄어든다(T-LOAD-LOCK-WAIT 절충). ``0``은 끈다.
    """
    if wait_ms < 0:
        raise ValueError("wait_ms는 0 이상이어야 합니다.")
    session.info[FEATURE_CURATION_WRITE_WAIT_INFO_KEY] = wait_ms


_FEATURE_CURATION_FENCE_INFO_KEY: Final[str] = "kortravelmap.feature_curation_fence"
_FEATURE_CURATION_FENCE_STAMP_KEY: Final[str] = "kortravelmap.feature_curation_fence_stamp"
#: fence 없이 P EX만 쥔 transaction의 재진입 증거(434 WI-2). fence는 언제나 P EX를 함께 든다.
_FEATURE_WRITE_PROTOCOL_EX_INFO_KEY: Final[str] = "kortravelmap.feature_write_protocol_ex"
_FEATURE_WRITE_PROTOCOL_EX_STAMP_KEY: Final[str] = "kortravelmap.feature_write_protocol_ex_stamp"
_TRANSACTION_LOCK_STAMP_KEYS: Final[tuple[str, ...]] = (
    _FEATURE_CURATION_FENCE_STAMP_KEY,
    _FEATURE_WRITE_PROTOCOL_EX_STAMP_KEY,
)


def _invalidate_feature_curation_fence(context: ExceptionContext) -> None:
    # Core SQL 오류는 PG transaction을 abort해도 SessionTransaction.is_active가 true일 수 있다.
    # driver의 private 상태 대신 공식 오류 event로 성공 획득 stamp만 무효화한다.
    connection = context.connection
    if connection is not None and not connection.closed and not connection.invalidated:
        for key in _TRANSACTION_LOCK_STAMP_KEYS:
            connection.info.pop(key, None)


@dataclass(frozen=True)
class _FeatureCurationFence:
    """실제 획득한 session·DB transaction의 수명에 한정한 재진입 증거."""

    session_root: SessionTransaction
    connection: Connection
    connection_root: Transaction
    stamp: object
    stamp_key: str = _FEATURE_CURATION_FENCE_STAMP_KEY

    def held_by(self, session: AsyncSession) -> bool:
        bind = session.sync_session.get_bind()
        return (
            (bind is self.connection or bind is self.connection.engine)
            and session.sync_session.get_transaction() is self.session_root
            and self.session_root.is_active
            and not self.connection.closed
            and not self.connection.invalidated
            and self.connection.get_transaction() is self.connection_root
            and self.connection_root.is_active
            and self.connection.info.get(self.stamp_key) is self.stamp
        )


async def _remember_transaction_lock(session: AsyncSession, info_key: str, stamp_key: str) -> None:
    # SQL 대역은 실제 transaction 수명을 증명하지 못하므로 재사용하지 않는다.
    if not isinstance(session, AsyncSession):
        return
    root = session.sync_session.get_transaction()
    if root is None or not root.is_active:
        return
    connection = (await session.connection()).sync_connection
    if connection is None or connection.get_nested_transaction() is not None:
        # 외부 조상 savepoint rollback은 SQLAlchemy의 자식 is_active를 갱신하지 않을 수 있다.
        # public API로 조상 수명을 입증하지 못하므로 nested 획득은 원래처럼 매번 SQL을 쓴다.
        return
    connection_root = connection.get_transaction()
    if connection_root is None or not connection_root.is_active:
        return
    if not event.contains(connection.engine, "handle_error", _invalidate_feature_curation_fence):
        event.listen(connection.engine, "handle_error", _invalidate_feature_curation_fence)
    # pool connection 정보에는 Session/증거 객체 대신 plain stamp만 둔다.
    stamp = object()
    connection.info[stamp_key] = stamp
    session.info[info_key] = _FeatureCurationFence(
        session_root=root,
        connection=connection,
        connection_root=connection_root,
        stamp=stamp,
        stamp_key=stamp_key,
    )


async def _remember_feature_curation_fence(session: AsyncSession) -> None:
    await _remember_transaction_lock(
        session, _FEATURE_CURATION_FENCE_INFO_KEY, _FEATURE_CURATION_FENCE_STAMP_KEY
    )


def _transaction_lock_held(session: AsyncSession, info_key: str) -> bool:
    """이 transaction이 ``info_key``의 잠금을 실제로 쥐고 있다는 증거가 살아 있는가."""
    info = getattr(session, "info", None)
    if not isinstance(info, dict):
        return False
    held = info.pop(info_key, None)
    if isinstance(held, _FeatureCurationFence) and held.held_by(session):
        info[info_key] = held
        return True
    return False


def _protocol_ex_held(session: AsyncSession) -> bool:
    return _transaction_lock_held(session, _FEATURE_CURATION_FENCE_INFO_KEY) or (
        _transaction_lock_held(session, _FEATURE_WRITE_PROTOCOL_EX_INFO_KEY)
    )


async def lock_feature_write_protocol(session: AsyncSession, *, wait_ms: int | None = None) -> None:
    """공통 protocol gate(P)의 **단일** Python 진입이다(434 WI-2).

    P는 배타 전용이다(ADR-117 — 공유 모드는 DB가 23514로 거부한다). 이 transaction이 P를 이미
    쥐었으면(fence 포함) SQL 없이 돌아간다. ``wait_ms``를 주면 그 한 문장만 상한을 늘린다
    (:func:`execute_with_lock_wait`). 434가 나열한 단건 writer 10개는 P를 잡지 않는다 — 행 잠금과
    ADR-111 gate만 쓴다(ADR-117 §2.2).
    """
    if _protocol_ex_held(session):
        return
    if wait_ms is not None and wait_ms > 0:
        await execute_with_lock_wait(
            session, _FEATURE_WRITE_PROTOCOL_SQL, wait_ms, label="protocol gate"
        )
    else:
        await session.execute(text(_FEATURE_WRITE_PROTOCOL_SQL))
    await _remember_transaction_lock(
        session, _FEATURE_WRITE_PROTOCOL_EX_INFO_KEY, _FEATURE_WRITE_PROTOCOL_EX_STAMP_KEY
    )


async def lock_feature_curation_write(session: AsyncSession) -> None:
    """Feature/source/link/curation 의미 writer의 공통 transaction fence.

    session이 :func:`arm_feature_curation_write_wait`로 무장돼 있으면 첫 획득만 긴 대기로
    잡는다(:func:`execute_with_lock_wait`). 같은 transaction의 다음 호출은
    이미 쥔 xact lock은 실제 session·DB transaction의 수명이 유지되는 동안 SQL 없이 재사용한다.
    savepoint 안에서 획득한 잠금은 캐시하지 않는다. 외부 connection transaction 종료나
    새 transaction에서도 다시 잡는다.
    protocol 배타 gate(P)를 먼저 잡고 기존 전역 fence를 잡는다. MATERIALIZED CTE가
    두 잠금의 평가 순서를 강제하며 SQL 왕복은 한 번이다. P는 배타 전용이다(ADR-117).
    기존 전역 충돌 범위와 Feature 병합 의미는 유지한다.
    """

    wait_ms = pop_armed_lock_wait(session)
    if _transaction_lock_held(session, _FEATURE_CURATION_FENCE_INFO_KEY):
        return
    if wait_ms is not None:
        await execute_with_lock_wait(
            session,
            _FEATURE_CURATION_WRITE_LOCK_SQL,
            wait_ms,
            label="feature-curation-write fence",
        )
    else:
        await session.execute(text(_FEATURE_CURATION_WRITE_LOCK_SQL), {})
    # 실패·취소에서는 도달하지 않는다. SQL이 성공한 뒤의 transaction/savepoint만 기억한다.
    await _remember_feature_curation_fence(session)


@dataclass(frozen=True)
class ProviderFeatureState:
    """Provider conversion이 확정한 procedure 전용 3축 상태."""

    lifecycle_state: Literal["active", "retired"]
    publication_state: Literal["draft", "published", "suppressed"]
    quality_state: Literal["valid", "quarantined"]


def _provider_feature_state(feature: Feature) -> ProviderFeatureState:
    """Provider conversion가 명시한 3축을 state procedure에 전달한다."""
    return ProviderFeatureState(
        lifecycle_state=cast(Literal["active", "retired"], feature.lifecycle_state),
        publication_state=cast(
            Literal["draft", "published", "suppressed"], feature.publication_state
        ),
        quality_state=cast(Literal["valid", "quarantined"], feature.quality_state),
    )


def _price_stale_hide_days_default() -> int:
    """현재가 표시 제외 지평선(일) 기본값 — env 우선, 최소 1일.

    repo 계층은 primitive 인자만 받는 설계라 pydantic settings를 만들지 않고
    (필수 env 없이도 import 가능해야 함) env를 import 시 한 번 읽는다. 기본 4일
    = OpiNet 시군 윈도 로테이션 전체 주기 — 이보다 오래된 관측은 "현재 가격"이
    아니라 이력으로만 취급한다(값 보존, 표시만 제외).
    """
    raw = os.environ.get("KOR_TRAVEL_MAP_PRICE_STALE_HIDE_DAYS", "")
    try:
        parsed = int(raw)
    except ValueError:
        return 4
    return max(parsed, 1)


DEFAULT_PRICE_STALE_HIDE_DAYS: Final[int] = _price_stale_hide_days_default()
"""repository ``price_summary`` 기본 표시 제외 지평선(일).

env ``KOR_TRAVEL_MAP_PRICE_STALE_HIDE_DAYS`` (기본 4 = OpiNet 로테이션 1주기).
지도 API는 오래된 관측도 날짜와 함께 표시하기 위해 이 기본값을 ``None``으로 override한다."""


# ─── SQL 상수 (EXPLAIN 검증 대상, test-strategy §4.2) ────────────────────────

# T-VN-34: base INSERT와 세 상태축 쓰기는 procedure만 수행한다.
#
# T-VN-39/ADR-098: provider 경로는 core 프로시저를 **직접 부르지 않는다.** 재키가
# `ON CONFLICT (feature_id)`의 결정적 축을 없애므로, wrapper가
# `(provider_dataset_id, feature_kind, natural_key)`로 identity를 먼저 claim하고
# 그 uuid로 core를 부른다. manual 세 경로가 이미 같은 삼단으로 산다.
_CREATE_PROVIDER_FEATURE_SQL: Final[str] = """
CALL feature.create_provider_feature_with_initial_state(
    CAST(:feature_payload AS jsonb),
    CAST(:identity AS jsonb),
    CAST(:lifecycle_state AS text),
    CAST(:publication_state AS text),
    CAST(:quality_state AS text),
    CAST(:state_context AS jsonb),
    NULL, NULL, NULL
)
"""

_TRANSITION_FEATURE_STATE_SQL: Final[str] = """
CALL feature.transition_feature_state(
    CAST(:feature_id AS uuid),
    CAST(:lifecycle_state AS text),
    CAST(:publication_state AS text),
    CAST(:quality_state AS text),
    CAST(:expected_row_revision AS bigint),
    CAST(:state_context AS jsonb),
    NULL, NULL
)
"""

_APPLY_PROVIDER_FIELD_PATCH_SQL: Final[str] = """
CALL feature.apply_provider_feature_field_patch(
    CAST(:feature_id AS uuid),
    CAST(:provider_dataset_id AS bigint),
    CAST(:source_entity_key AS text),
    CAST(:source_record_key AS text),
    CAST(:expected_row_revision AS bigint),
    CAST(:values AS jsonb),
    CAST(:geometry_wkt AS jsonb),
    NULL, NULL, NULL
)
"""


# notice ``valid_start_time`` 최초 관측 보존 (종전 core ``detail`` upsert의
# ``valid_start_origin='first_probe'`` 분기). provider가 "처음 관측한 시각"을
# 발효 시각으로 추정해 보내는 계보는 재적재마다 시작 시각이 앞뒤로 흔들리므로,
# 이미 저장된 값이 있으면 그것을 정본으로 유지한다.
#
# 종전에는 core upsert 한 문장 안의 ``ON CONFLICT`` CASE였다. detail이 사라지고
# 판정 대상이 subtype typed 컬럼으로 옮겨진 뒤에는 subtype upsert가 공용 헬퍼
# (``feature_subtype.subtype_upsert_sql``)에서 생성되므로 kind 전용 분기를 그 안에
# 넣지 않고, **같은 트랜잭션에서 행 잠금을 잡고 직전 값을 읽어** 파라미터로 넘긴다.
# ``FOR UPDATE``가 동시 writer를 직렬화하므로 read-then-write 경합이 없다(행이
# 없으면 잠글 것도 없고 뒤이은 INSERT의 유니크 인덱스가 직렬화한다).
# provider entity는 DB dataset identity 아래 payload version과 독립적으로 한 행을 유지한다.
_UPSERT_SOURCE_ENTITY_SQL: Final[str] = """
INSERT INTO provider_sync.source_entities (
    source_entity_key, provider_dataset_id,
    source_entity_type, source_entity_id,
    first_seen_at, last_seen_at
) VALUES (
    :source_entity_key, :provider_dataset_id,
    :source_entity_type, :source_entity_id,
    :observed_at, :observed_at
)
ON CONFLICT (source_entity_key) DO UPDATE SET
    -- first_seen_at은 생성 증거이므로 과거 artifact replay로 되돌리지 않는다.
    last_seen_at = GREATEST(
        provider_sync.source_entities.last_seen_at,
        EXCLUDED.last_seen_at
    ),
    -- 원천에 다시 나타났다 — 철회를 푼다(461, T-HIKE-COURSE-FOLLOWUP b). 단 철회보다 오래된
    -- 관측(source replay는 head의 옛 observed_at을 되돌려 쓴다·늦게 도착한 옛 snapshot)은 풀지
    -- 않는다. 관측 시각 = record.imported_at(적재 시각, replay는 옛 관측 시각).
    withdrawn_at = CASE
        WHEN EXCLUDED.last_seen_at >= provider_sync.source_entities.withdrawn_at THEN NULL
        ELSE provider_sync.source_entities.withdrawn_at
    END,
    withdrawal_reason = CASE
        WHEN EXCLUDED.last_seen_at >= provider_sync.source_entities.withdrawn_at THEN NULL
        ELSE provider_sync.source_entities.withdrawal_reason
    END
-- 474(T-MDB-WAL): 관측이 앞으로 가지 않고 풀 철회도 없으면 새 판을 남기지 않는다(같은 시각
-- 재적재·늦게 온 옛 snapshot). 충돌 행 잠금은 WHERE와 무관하게 잡힌다 — source → link → Feature
-- 순서 그대로.
WHERE EXCLUDED.last_seen_at > provider_sync.source_entities.last_seen_at
   OR EXCLUDED.last_seen_at >= provider_sync.source_entities.withdrawn_at
"""

# source_records는 immutable raw snapshot이다. 재관측은 head만 갱신한다(ADR-087).
_UPSERT_SOURCE_RECORD_SQL: Final[str] = """
WITH inserted AS (
INSERT INTO provider_sync.source_records (
    source_record_key, source_entity_key, raw_data, raw_payload_hash,
    fetched_at, imported_at
) VALUES (
    :source_record_key, :source_entity_key, CAST(:raw_data AS jsonb), :raw_payload_hash,
    :fetched_at, :imported_at
)
ON CONFLICT (source_entity_key, raw_payload_hash) DO NOTHING
RETURNING source_record_key, true AS inserted
), canonical AS (
    SELECT source_record_key, inserted FROM inserted
    UNION ALL
    SELECT existing.source_record_key, false AS inserted
    FROM provider_sync.source_records AS existing
    WHERE existing.source_entity_key = :source_entity_key
      AND existing.raw_payload_hash = :raw_payload_hash
      AND NOT EXISTS (SELECT 1 FROM inserted)
)
SELECT source_record_key, inserted
FROM canonical
"""

_UPSERT_SOURCE_ENTITY_HEAD_SQL: Final[str] = """
WITH prior AS MATERIALIZED (
    -- ``FOR UPDATE``를 걸면 **안 된다**. 같은 문장의 ``upserted``가 이 행을
    -- 갱신하므로 lock 획득이 그 갱신을 따라가며 행을 못 보고, ``prior``가 빈
    -- 결과가 된다 — 그러면 ``NOT EXISTS (prior)``가 항상 참이라 재관측마다
    -- ``became_current``가 참이 되어 feature 본문이 매번 재기록된다(실측:
    -- 같은 record 재적재에서 features_updated>0). 동시성은 ON CONFLICT의 행
    -- 잠금이 이미 담당한다 — 여기서 필요한 것은 **문장 이전 값**을 읽는 것뿐이다.
    SELECT current_source_record_key
    FROM provider_sync.source_entity_heads
    WHERE source_entity_key = :source_entity_key
), upserted AS (
    INSERT INTO provider_sync.source_entity_heads (
        source_entity_key, current_source_record_key, observed_at, expires_at
    ) VALUES (
        :source_entity_key, :source_record_key, :observed_at, :expires_at
    )
    ON CONFLICT (source_entity_key) DO UPDATE SET
        current_source_record_key = EXCLUDED.current_source_record_key,
        observed_at = EXCLUDED.observed_at,
        expires_at = EXCLUDED.expires_at,
        updated_at = clock_timestamp()
    WHERE (EXCLUDED.observed_at, EXCLUDED.current_source_record_key)
          > (
              provider_sync.source_entity_heads.observed_at,
              provider_sync.source_entity_heads.current_source_record_key
          )
    RETURNING current_source_record_key
)
SELECT EXISTS (SELECT 1 FROM upserted)
       AND (
           NOT EXISTS (SELECT 1 FROM prior)
           OR (SELECT current_source_record_key FROM prior)
              IS DISTINCT FROM :source_record_key
       ) AS became_current,
       (SELECT current_source_record_key FROM prior) AS previous_key
"""

#: 이 source entity의 primary Feature**들**을 묻는다 — 복수형이 요점이다.
#:
#: 2026-09-08에 `UNIQUE (source_entity_key) WHERE source_role='primary'`를 심었다가
#: 통합 17건이 빨개져 되돌렸다. 그리고 2026-09-09 조사가 **축 자체가 틀렸다**는 것을
#: 보였다: opinet은 `source_entity_id = f"{uni_id}:{prodcd}"`(제품별 N개)인데
#: `source_natural_key = uni_id`(주유소별 1개)이고, 공개 함수 docstring이 "단일 제품
#: 가격을 **같은 price anchor feature에 누적**"이라 명시한다. entity를 identity 축으로
#: 삼으면 새 제품코드가 등장할 때마다 새 Feature가 주조된다 — 재키가 고치려던 중복을
#: 재키가 만든다.
#:
#: 올바른 축은 `(provider_dataset_id, feature_kind, natural_key)`이고 그것은 T-VN-39가
#: `provider_sync.provider_feature_identities`로 착지시킨다.
_RESOLVE_PRIMARY_FEATURE_SQL: Final[str] = """
SELECT feature_id
FROM provider_sync.source_links
WHERE source_entity_key = :source_entity_key
  AND source_role = 'primary'
"""

_UPSERT_SOURCE_LINK_SQL: Final[str] = """
INSERT INTO provider_sync.source_links (
    feature_id, source_entity_key, source_role,
    match_method, confidence, created_at
) VALUES (
    CAST(:feature_id AS uuid),
    (SELECT source_entity_key
     FROM provider_sync.source_records
    WHERE source_record_key = :source_record_key),
    :source_role,
    :match_method, :confidence, :created_at
)
ON CONFLICT (feature_id, source_entity_key) DO UPDATE SET
    source_role = EXCLUDED.source_role,
    match_method = EXCLUDED.match_method,
    confidence = EXCLUDED.confidence
-- 474(T-MDB-WAL): 같은 연결이면 새 판을 남기지 않는다(prod 27일 동안 225만 건이 대부분 같은
-- 값으로 갱신됐다). 이때는 행이 돌아오지 않는다 — 호출자는 "삽입 아님"으로 읽는다.
WHERE (
    provider_sync.source_links.source_role,
    provider_sync.source_links.match_method,
    provider_sync.source_links.confidence
) IS DISTINCT FROM (EXCLUDED.source_role, EXCLUDED.match_method, EXCLUDED.confidence)
RETURNING (xmax = 0) AS inserted
"""

_PUBLIC_FEATURE_ROW_COLUMNS_SQL: Final[str] = """
    feature_id, CAST(feature_uuid AS text) AS feature_uuid, kind, name, category,
    x_extension.ST_X(coord) AS lon, x_extension.ST_Y(coord) AS lat,
    coord_precision_digits,
    CASE
      WHEN kind = 'area' AND geom IS NOT NULL
      THEN x_extension.ST_Area(CAST(geom AS x_extension.geography))
      ELSE NULL
    END AS area_square_meters,
    x_extension.ST_SRID(coord_5179) AS coord_5179_srid,
    address, detail, urls, raw_refs,
    legal_dong_code, sido_code, sigungu_code,
    marker_icon, marker_color,
    parent_feature_id, sibling_group_id,
    created_at, updated_at,
    row_revision
"""

_NONPUBLIC_FEATURE_ROW_COLUMNS_SQL: Final[str] = f"""
    f.feature_id, CAST(f.feature_id AS text) AS feature_uuid,
    f.kind, f.name, f.category,
    f.lifecycle_state, f.publication_state, f.quality_state,
    x_extension.ST_X(f.coord) AS lon, x_extension.ST_Y(f.coord) AS lat,
    f.coord_precision_digits,
    CASE
      WHEN f.kind = 'area' AND a.geom IS NOT NULL
      THEN x_extension.ST_Area(CAST(a.geom AS x_extension.geography))
      ELSE NULL
    END AS area_square_meters,
    x_extension.ST_SRID(f.coord_5179) AS coord_5179_srid,
    f.address, {TYPED_FEATURE_DETAIL_COLUMNS_SQL}, f.urls, f.raw_refs,
    f.legal_dong_code, f.road_name_code, f.road_address_management_no,
    f.admin_dong_code, f.sido_code, f.sigungu_code,
    f.marker_icon, f.marker_color,
    f.parent_feature_id, f.sibling_group_id,
    f.created_at, f.updated_at, f.row_revision
"""

_GET_FEATURE_SQL: Final[str] = f"""
SELECT {_NONPUBLIC_FEATURE_ROW_COLUMNS_SQL}
FROM feature.features AS f
{typed_feature_detail_joins_sql("f")}
WHERE f.feature_id = :feature_id
"""

_GET_FEATURES_BY_IDS_SQL: Final[str] = f"""
SELECT {_NONPUBLIC_FEATURE_ROW_COLUMNS_SQL}
FROM feature.features AS f
{typed_feature_detail_joins_sql("f")}
WHERE f.feature_id = ANY(CAST(:feature_ids AS uuid[]))
"""

# 공개 단건/batch — ADR-067 단일 공개 projection(``feature.public_features``,
# alembic 0096)만 조회한다. 3축 공개 술어(active/published/valid)는 VIEW 한 곳에만
# 정의되어 있고 여기서는 재구현하지 않는다.
_GET_PUBLIC_FEATURE_SQL: Final[str] = f"""
SELECT {_PUBLIC_FEATURE_ROW_COLUMNS_SQL}
FROM feature.public_features
WHERE feature_id = :feature_id
"""

_GET_PUBLIC_FEATURES_BY_IDS_SQL: Final[str] = f"""
SELECT {_PUBLIC_FEATURE_ROW_COLUMNS_SQL}
FROM feature.public_features
WHERE feature_id = ANY(CAST(:feature_ids AS uuid[]))
"""

_FEATURE_LOAD_STATE_SQL: Final[str] = """
SELECT
    f.feature_id IS NOT NULL AS feature_exists,
    f.lifecycle_state,
    f.publication_state,
    f.quality_state,
    f.row_revision,
    COALESCE(EXISTS (
        SELECT 1
        FROM ops.feature_overrides AS fo
        WHERE fo.feature_id = f.feature_id
          AND fo.field_path = 'lifecycle_state'
          AND fo.status = 'active'
          AND fo.override_value = '"retired"'::jsonb
          AND fo.prevent_provider_reactivation
    ), false) AS has_provider_reactivation_override,
    -- publication을 **마지막으로 바꾼** 전이 하나. provider retire가 억제한 것을
    -- provider reingest가 되돌릴 수 있게 하되, 그 뒤에 다른 주체가 publication을
    -- 다시 정했다면 그 결정이 이긴다 (아래 `_provider_reingest_publication`).
    (
        SELECT t.reason_code
        FROM feature.feature_state_transitions AS t
        WHERE t.feature_id = f.feature_id
          AND t.from_publication_state IS DISTINCT FROM t.to_publication_state
        ORDER BY t.transition_id DESC
        LIMIT 1
    ) AS last_publication_reason_code,
    (
        SELECT t.from_publication_state
        FROM feature.feature_state_transitions AS t
        WHERE t.feature_id = f.feature_id
          AND t.from_publication_state IS DISTINCT FROM t.to_publication_state
        ORDER BY t.transition_id DESC
        LIMIT 1
    ) AS last_publication_from_state
FROM (VALUES (CAST(:feature_id AS uuid))) AS wanted(feature_id)
LEFT JOIN feature.features AS f
  ON f.feature_id = wanted.feature_id
"""


def _lineage_sql(head_alias: str, *, entity_alias: str) -> str:
    """유효 계보 key — ``source_entity_heads``에 물화된 값을 읽는다 (ADR-087/088).

    T-VN-37이 계보 key를 물화했고, T-VN-33이 그 자리를 record에서 **head**로
    옮겼다. record는 payload **이력 전체**를 담지만 한 계보에서 실제로 경쟁하는
    것은 entity당 current 하나뿐이라, head에 두면 탐색이 계보 깊이에 무관해진다.

    **유효 계보를 통째로** 저장한다 — out-of-scope도 entity id가 값으로 들어간다.
    읽는 쪽이 ``COALESCE(head.lineage_key, entity.source_entity_id)``로 물러나면
    두 테이블에 걸친 식이 되어 어떤 단일 인덱스도 받지 못한다(실측으로 확인했다).
    ``entity_alias``는 서명 호환을 위해 남기고 쓰지 않는다.
    """

    del entity_alias
    return f"{head_alias}.lineage_key"


def _notice_lineage_sql(
    record_alias: str, *, entity_alias: str, dataset_alias: str
) -> str:
    """raw payload에서 계보를 **재계산**한다 (backfill·검증 전용).

    현행 read 경로는 ``_lineage_sql``로 물화된 값을 읽는다. 이 재계산은 값이
    맞는지 대조할 때와 컬럼이 없던 세대를 재생할 때만 쓴다.

    DB 정본 ``provider_sync.notice_lineage_key``와 글자 단위로 같은 규칙이어야 한다
    (``test_db_lineage_function_matches_frozen_replay_expression``). KMA 기상특보 분기는
    403이 DB 함수에서 걷어낼 때 여기서도 함께 걷어냈다(ADR-105) — 한쪽만 바꾸면 두 벌이
    갈린다.
    """

    return f"""
    CASE
      WHEN {dataset_alias}.provider = 'kor-travel-transport'
       AND {dataset_alias}.dataset_key = 'transport_highway_incidents'
       AND {entity_alias}.source_entity_type = 'traffic_notice'
      THEN COALESCE(
        NULLIF(
          concat_ws(
            '::',
            NULLIF(lower(btrim({record_alias}.raw_data->>'occurred_date')), ''),
            NULLIF(lower(btrim({record_alias}.raw_data->>'occurred_time')), ''),
            NULLIF(lower(btrim({record_alias}.raw_data->>'route_no')), ''),
            NULLIF(lower(btrim({record_alias}.raw_data->>'direction')), ''),
            NULLIF(lower(btrim({record_alias}.raw_data->>'point_name')), ''),
            NULLIF(lower(btrim({record_alias}.raw_data->>'incident_type_code')), '')
          ),
          ''
        ),
        {entity_alias}.source_entity_id
      )
      ELSE {entity_alias}.source_entity_id
    END
    """


def _canonical_notice_feature_sql(
    feature_alias: str,
    record_alias: str,
    *,
    entity_alias: str,
    dataset_alias: str,
    lineage: str | None = None,
) -> str:
    """현재 사건 단위 identity로 만든 notice feature인지 판정하는 SQL.

    KREX 교통 notice의 현 identity는 ``bjd_code=None``과 고정 category를 사용하고,
    ``source_natural_key``는 ``_notice_lineage_sql`` 결과와 같다. (KMA 특보 분기는
    ADR-105로 Map이 기상특보를 적재하지 않게 되면서 제거했다.) 따라서 같은
    source record가 구/신 feature 양쪽에 연결된 identity 이행 동률에서도 현재
    ``make_feature_id`` 결과를 정확히 알아낼 수 있다. 그 외 provider는 근거가
    없으므로 ``false``로 두고 stable ``feature_id`` tie-break에 맡긴다.

    T-VN-39 재키 뒤 ``feature_id``는 uuid라 유도한 ``f_*``와 **직접 비교할 수 없다**
    (`operator does not exist: uuid = text`). 그 값이 실제로 사는 곳은
    ``feature.feature_aliases.alias``이므로 등치 대신 그 등록부를 조회한다 — 판정의
    뜻은 그대로다("이 feature가 현재 계보의 정본 주소를 갖는가").

    이 술어는 여덟 자리에 인라인된다(모든 공개 read 경로). 하나가 깨지면 공개 조회가
    통째로 죽는다.
    """
    # 물화된 계보를 넘기면 그것을 쓴다. 안 넘기면 재계산인데, read 경로에서는
    # raw_data JSON 추출이 행마다 붙어 T-VN-37이 없앤 비용이 되살아난다.
    lineage_sql = lineage or _notice_lineage_sql(
        record_alias,
        entity_alias=entity_alias,
        dataset_alias=dataset_alias,
    )
    return f"""
    CASE
      WHEN {dataset_alias}.provider = 'kor-travel-transport'
       AND {dataset_alias}.dataset_key = 'transport_highway_incidents'
       AND {entity_alias}.source_entity_type = 'traffic_notice'
      THEN EXISTS (
        SELECT 1
        FROM feature.feature_aliases AS canonical_notice_alias
        WHERE canonical_notice_alias.feature_id = {feature_alias}.feature_id
          AND canonical_notice_alias.alias_kind = 'legacy_feature_id'
          AND canonical_notice_alias.alias = (
            'f_global_n_' || left(
              encode(
                x_extension.digest(
                  'global|notice|99000000|'
                  || {dataset_alias}.provider || ':'
                  || {dataset_alias}.dataset_key || '|'
                  || {lineage_sql} || '|',
                  'sha1'
                ),
                'hex'
              ),
              16
            )
          )
      )
      ELSE false
    END
    """


# 종료된 notice 숨김 — valid_end_time이 지난 notice는 지도/검색에서 제외한다
# (§9 "활성 notice만 표시", #632). KREX feed 소멸 reconcile이 채운
# valid_end_time이 이 필터로 즉시 반영된다.
#
# T-VN-35D(ADR-086) — **typed timestamptz 비교**. 종전에는 free-form jsonb
# ``detail->>'valid_end_time'``을 문자열로 읽어 CAST했고, 오염된 한 행(빈 문자열·
# garbage·잘못된 timezone)이 이 함수를 공유하는 **모든** 공개 read를 500으로
# 만들 수 있어 ``pg_input_is_valid`` 가드를 덧대야 했다(report §2 D-9-7 / T-VN-06).
# ``feature_notices.valid_end_time``은 timestamptz 컬럼이라 파싱 불가 값이 애초에
# 존재할 수 없다 — 가드도, 문자열 파싱도 사라진다. 이것이 35D의 최대 실익이다.
#
# 필터 shape은 유지한다: 이 fragment는 alias 하나만 받아 WHERE/ON에 그대로 덧붙는
# **자립형**이어야 한다(#745 이후 curated/curation/collection이 임의 alias로 공유 —
# ``curated_repo``/``curation_repo``). 따라서 LEFT JOIN이 아니라 상관 서브쿼리로
# subtype을 참조한다. 호출자의 FROM 절을 바꾸지 않으므로 감산 정본이 한 곳에 남는다.
# subtype 행이 없거나 ``valid_end_time``이 NULL이면 "종료시각 없음 = 활성"으로
# 종전 의미를 유지한다. 인덱스는 ``idx_feature_notices_validity``(0085).
def _ended_notice_hidden_sql(feature_alias: str) -> str:
    """종료된 notice를 숨기는 SQL fragment를 feature alias에 맞춰 만든다."""

    return f"""
  AND (
    {feature_alias}.kind <> 'notice'
    OR NOT EXISTS (
      SELECT 1
      FROM feature.feature_notices AS ended_notice
      WHERE ended_notice.feature_id = {feature_alias}.feature_id
        AND ended_notice.valid_end_time IS NOT NULL
        AND ended_notice.valid_end_time <= now()
    )
  )
"""


# 한 feature에 여러 계보의 primary entity가 연결될 수 있다. 각 계보의 실제 최신 row를
# 고른 뒤 **모든 계보에서 밀린 feature만** 숨긴다. 한 계보라도 winner면 feature 전체를
# 보존하며, current primary source가 없는 notice도 기존처럼 표시한다.
def _latest_notice_only_sql(feature_alias: str) -> str:
    """구버전 notice를 숨기는 SQL fragment를 feature alias에 맞춰 만든다."""

    current_lineage_sql = _lineage_sql("cur_head", entity_alias="cur_se")
    current_canonical_sql = _canonical_notice_feature_sql(
        feature_alias,
        "cur_sr",
        entity_alias="cur_se",
        dataset_alias="cur_pd",
        lineage=current_lineage_sql,
    )
    other_lineage_sql = _lineage_sql("other_head", entity_alias="other_se")
    other_canonical_sql = _canonical_notice_feature_sql(
        "other_f",
        "other_sr",
        entity_alias="other_se",
        dataset_alias="other_pd",
        lineage=other_lineage_sql,
    )
    rivals = f"""            FROM provider_sync.source_entities AS other_se
            JOIN provider_sync.provider_datasets AS other_pd
              ON other_pd.provider_dataset_id = other_se.provider_dataset_id
            JOIN provider_sync.source_entity_heads AS other_head
              ON other_head.source_entity_key = other_se.source_entity_key
            JOIN provider_sync.source_records AS other_sr
              ON other_sr.source_record_key = other_head.current_source_record_key
            JOIN provider_sync.source_links AS other_sl
              ON other_sl.source_entity_key = other_se.source_entity_key
             AND other_sl.source_role = 'primary'
            JOIN feature.features AS other_f
              ON other_f.feature_id = other_sl.feature_id
            WHERE {other_lineage_sql} = current_notice.lineage_key
              AND other_pd.provider = current_notice.provider
              AND other_pd.dataset_key = current_notice.dataset_key
              AND other_se.source_entity_type = current_notice.source_entity_type
              AND other_f.feature_id <> {feature_alias}.feature_id
              AND other_f.kind = 'notice'
              AND other_f.lifecycle_state = 'active'"""
    return f"""
  AND (
    {feature_alias}.kind <> 'notice'
    OR NOT EXISTS (
      SELECT 1
      FROM (
        SELECT DISTINCT ON (
            cur_pd.provider,
            cur_pd.dataset_key,
            cur_se.source_entity_type,
            {current_lineage_sql}
        )
            cur_pd.provider,
            cur_pd.dataset_key,
            cur_se.source_entity_type,
            {current_lineage_sql} AS lineage_key,
            cur_head.observed_at AS seen_at,
            cur_sr.source_record_key,
            {current_canonical_sql} AS canonical_identity
        FROM provider_sync.source_links AS cur_sl
        JOIN provider_sync.source_entities AS cur_se
          ON cur_se.source_entity_key = cur_sl.source_entity_key
        JOIN provider_sync.provider_datasets AS cur_pd
          ON cur_pd.provider_dataset_id = cur_se.provider_dataset_id
        JOIN provider_sync.source_entity_heads AS cur_head
          ON cur_head.source_entity_key = cur_se.source_entity_key
        JOIN provider_sync.source_records AS cur_sr
          ON cur_sr.source_record_key = cur_head.current_source_record_key
        WHERE cur_sl.feature_id = {feature_alias}.feature_id
          AND cur_sl.source_role = 'primary'
        ORDER BY
            cur_pd.provider,
            cur_pd.dataset_key,
            cur_se.source_entity_type,
            {current_lineage_sql},
            cur_head.observed_at DESC,
            cur_sr.source_record_key DESC
      ) AS current_notice
      LEFT JOIN LATERAL (
        -- "나보다 나은 현재 head가 있나"를 **두 EXISTS로 나눈다**(ADR-087).
        -- 한 술어 안에 OR로 두면 Postgres가 순서 조건을 Index Cond로 밀지 못하고
        -- Filter로 남겨, 계보 전수를 훑는다. 나누면 앞쪽은 순수 행 비교라
        -- idx_source_entity_heads_lineage의 범위가 되고, 뒤쪽은 동률(= 같은 head를
        -- 두 feature가 공유하는 identity 이행)일 때만 돈다. 사전식 비교라 값은
        -- 종전 3분기와 동일하다.
        SELECT 1 AS better_exists
        WHERE EXISTS (
            SELECT 1{rivals}
              AND (other_head.observed_at, other_sr.source_record_key)
                  > (current_notice.seen_at, current_notice.source_record_key)
            LIMIT 1
        )
        OR EXISTS (
            SELECT 1{rivals}
              AND (other_head.observed_at, other_sr.source_record_key)
                  = (current_notice.seen_at, current_notice.source_record_key)
              AND (
                (
                  {other_canonical_sql}
                  AND NOT current_notice.canonical_identity
                )
                OR (
                  {other_canonical_sql}
                    = current_notice.canonical_identity
                  AND other_f.feature_id < {feature_alias}.feature_id
                )
              )
            LIMIT 1
        )
      ) AS better ON true
      HAVING bool_and(better.better_exists IS NOT NULL)
    )
  )
"""


# ─── H35 고정 세대(0063~0079) replay 전용 ────────────────────────────────
# 그 세대에는 provider_datasets도 source_entity_heads도 없다. 현행 필터를
# 재사용하면 리허설이 존재하지 않는 테이블을 참조한다 — merge에서 실제로
# 그 상태가 됐다. 당시 SQL을 글자 그대로 보존한다.
def _frozen_h35_notice_lineage_sql(alias: str) -> str:
    """``source_records`` 행에서 계보 key를 **재계산**하는 SQL."""

    return f"""
    CASE
      WHEN {alias}.provider = 'python-krex-api'
       AND {alias}.dataset_key = 'krex_traffic_notices'
       AND {alias}.source_entity_type = 'traffic_notice'
      THEN COALESCE(
        NULLIF(
          concat_ws(
            '::',
            NULLIF(lower(btrim({alias}.raw_data->>'occurred_date')), ''),
            NULLIF(lower(btrim({alias}.raw_data->>'occurred_time')), ''),
            NULLIF(lower(btrim({alias}.raw_data->>'route_no')), ''),
            NULLIF(lower(btrim({alias}.raw_data->>'direction')), ''),
            NULLIF(lower(btrim({alias}.raw_data->>'point_name')), ''),
            NULLIF(lower(btrim({alias}.raw_data->>'incident_type_code')), '')
          ),
          ''
        ),
        {alias}.source_entity_id
      )
      WHEN {alias}.provider = 'python-kma-api'
       AND {alias}.dataset_key = 'kma_weather_alerts'
       AND {alias}.source_entity_type = 'weather_alert'
      THEN COALESCE(
        NULLIF(
          concat_ws(
            '::',
            NULLIF(btrim({alias}.raw_data->>'region_code'), ''),
            NULLIF(
              btrim(
                COALESCE(
                  {alias}.raw_data->>'phenomenon',
                  {alias}.raw_data->>'alert_type'
                )
              ),
              ''
            )
          ),
          ''
        ),
        {alias}.source_entity_id
      )
      ELSE {alias}.source_entity_id
    END
    """



# 유효 계보 key — 현행 스키마에서 계보를 읽는 **유일한 방법**이다 (ADR-087).
#
# ``lineage_key``는 notice 전용 규칙이 있는 scope에만 채워지고(그 밖은 NULL),
# 나머지는 ``source_entity_id``가 그대로 계보다. 전 행에 사본을 물화하지 않는
# 이유는 실측이다: 73만 행 중 계보 규칙이 적용되는 것은 744행(0.10%)뿐인데,
# 전 행 backfill은 heap을 826MB → 1,700MB로 **영구히** 부풀리고(VACUUM으로도
# OS에 반환되지 않는다) 그 두 배의 WAL과 2분짜리 ACCESS EXCLUSIVE lock을 낸다.
#
# 0079 세대의 유효 계보 — 그 시절엔 source_records가 계보 key를 직접 들고 있었다.
def _frozen_h35_lineage_sql(alias: str) -> str:
    """``source_records`` alias의 유효 계보 key SQL (고정 세대 전용)."""

    return f"COALESCE({alias}.lineage_key, {alias}.source_entity_id)"


def _frozen_h35_canonical_notice_feature_sql(
    feature_alias: str, source_alias: str, *, lineage: str | None = None
) -> str:
    """현재 사건 단위 identity로 만든 notice feature인지 판정하는 SQL.

    KREX/KMA의 현 identity는 모두 ``bjd_code=None``과 고정 category를 사용하고,
    ``source_natural_key``는 계보 key와 같다. 따라서 같은 source record가 구/신
    feature 양쪽에 연결된 identity 이행 동률에서도 현재 ``make_feature_id`` 결과를
    정확히 알아낼 수 있다. 그 외 provider는 근거가 없으므로 ``false``로 두고
    stable ``feature_id`` tie-break에 맡긴다.

    ``lineage``: 계보 key SQL 식. 기본값은 저장 컬럼이고, 컬럼이 없는 H35 고정
    세대 replay만 재계산 식을 넘긴다.
    """
    lineage = _frozen_h35_lineage_sql(source_alias) if lineage is None else lineage
    return f"""
    CASE
      WHEN (
        ({source_alias}.provider = 'python-krex-api'
         AND {source_alias}.dataset_key = 'krex_traffic_notices'
         AND {source_alias}.source_entity_type = 'traffic_notice')
        OR
        ({source_alias}.provider = 'python-kma-api'
         AND {source_alias}.dataset_key = 'kma_weather_alerts'
         AND {source_alias}.source_entity_type = 'weather_alert')
      )
      THEN {feature_alias}.feature_id = (
        'f_global_n_' || left(
          encode(
            x_extension.digest(
              'global|notice|99000000|'
              || {source_alias}.provider || ':' || {source_alias}.dataset_key || '|'
              || {lineage} || '|',
              'sha1'
            ),
            'hex'
          ),
          16
        )
      )
      ELSE false
    END
    """


def _frozen_h35_latest_notice_only_sql(feature_alias: str) -> str:
    """0079 고정 스키마 세대의 "구버전 notice 숨김" 판정 (역사 표면 **바이트** 보존).

    그 세대에는 ``source_records.lineage_key``가 없다. 리허설의 존재 이유가 "그때
    그 표면을 그대로 재생한다"이므로, 동등해 보이는 재작성도 두지 않고 당시 SQL을
    글자 그대로 남긴다 — ``_frozen_h35_ended_notice_hidden_sql``과 같은 규약이다.
    현행 코드가 이 형태를 되살리는 것을 막기 위해 이 함수 안에만 존재한다.
    """

    lineage_cur = _frozen_h35_notice_lineage_sql("cur_sr")
    canonical_cur = _frozen_h35_canonical_notice_feature_sql(
        feature_alias, "cur_sr", lineage=lineage_cur
    )
    canonical_other = _frozen_h35_canonical_notice_feature_sql(
        "other_f", "other_sr", lineage=_frozen_h35_notice_lineage_sql("other_sr")
    )
    return f"""
  AND (
    {feature_alias}.kind <> 'notice'
    OR NOT EXISTS (
      SELECT 1
      FROM (
        SELECT DISTINCT ON (
            cur_sr.provider,
            cur_sr.dataset_key,
            cur_sr.source_entity_type,
            {lineage_cur}
        )
            cur_sr.provider,
            cur_sr.dataset_key,
            cur_sr.source_entity_type,
            {lineage_cur} AS lineage_key,
            COALESCE(
                cur_sr.last_seen_at, cur_sr.imported_at, cur_sr.fetched_at
            ) AS seen_at,
            cur_sr.source_record_key,
            {canonical_cur} AS canonical_identity
        FROM provider_sync.source_links AS cur_sl
        JOIN provider_sync.source_entities AS cur_se
          ON cur_se.source_entity_key = cur_sl.source_entity_key
        JOIN provider_sync.source_records AS cur_sr
          ON cur_sr.source_record_key = cur_se.current_source_record_key
        WHERE cur_sl.feature_id = {feature_alias}.feature_id
          AND cur_sl.is_primary_source
        ORDER BY
            cur_sr.provider,
            cur_sr.dataset_key,
            cur_sr.source_entity_type,
            {lineage_cur},
            COALESCE(
                cur_sr.last_seen_at, cur_sr.imported_at, cur_sr.fetched_at
            ) DESC,
            cur_sr.source_record_key DESC
      ) AS current_notice
      LEFT JOIN LATERAL (
        SELECT 1 AS better_exists
        FROM provider_sync.source_entities AS other_se
        JOIN provider_sync.source_records AS other_sr
          ON other_sr.source_record_key = other_se.current_source_record_key
         AND {_frozen_h35_notice_lineage_sql("other_sr")} = current_notice.lineage_key
        JOIN provider_sync.source_links AS other_sl
          ON other_sl.source_entity_key = other_se.source_entity_key
        JOIN feature.features AS other_f
          ON other_f.feature_id = other_sl.feature_id
        WHERE other_se.provider = current_notice.provider
          AND other_se.dataset_key = current_notice.dataset_key
          AND other_se.source_entity_type = current_notice.source_entity_type
          AND other_sl.is_primary_source
          AND other_f.feature_id <> {feature_alias}.feature_id
          AND other_f.kind = 'notice'
          AND other_f.deleted_at IS NULL
          AND (
            COALESCE(
                other_sr.last_seen_at, other_sr.imported_at, other_sr.fetched_at
            ) > current_notice.seen_at
            OR (
              COALESCE(
                  other_sr.last_seen_at, other_sr.imported_at, other_sr.fetched_at
              ) = current_notice.seen_at
              AND other_sr.source_record_key > current_notice.source_record_key
            )
            OR (
              COALESCE(
                  other_sr.last_seen_at, other_sr.imported_at, other_sr.fetched_at
              ) = current_notice.seen_at
              AND other_sr.source_record_key = current_notice.source_record_key
              AND (
                (
                  {canonical_other}
                  AND NOT current_notice.canonical_identity
                )
                OR (
                  {canonical_other}
                    = current_notice.canonical_identity
                  AND other_f.feature_id < {feature_alias}.feature_id
                )
              )
            )
          )
        LIMIT 1
      ) AS better ON true
      HAVING bool_and(better.better_exists IS NOT NULL)
    )
  )
"""


# 사용자 활성 조회용 결합 필터 — 계보별 latest만 + 종료 notice 숨김(#632).
# 지도 bbox뿐 아니라 cluster/search/nearby/area/count에도 같은 술어를 적용해야
# legacy/current feature가 동시에 남은 기간에 목록·집계별 노출 결과가 어긋나지 않는다.
# infra raw 단건/다건과 admin 감사 목록만 과거 계보/종료 notice 추적을 위해 제외한다.
#
# 공개 여부 자체는 ADR-067 ``feature.public_features`` projection이 정본이고, 이
# 필터는 그 위에 겹치는 notice 전용 **추가 감산**이다(노출 확대 불가). 경쟁자 후보
# 판정(``_LATEST_NOTICE_ONLY_SQL``의 active lifecycle competitor)은 reconcile
# 의미론(T-VN-06/37 소유)이라 T-VN-04에서 view로 바꾸지 않았다 — 비공개 신규
# feature가 구 feature를 계속 밀어내는 현행 동작 유지.
def public_active_notice_filter_sql(
    feature_alias: str, *, frozen_h35_schema: bool = False
) -> str:
    """모든 공개 read가 공유하는 active/latest notice 감산 SQL을 반환한다.

    호출자는 신뢰된 정적 SQL alias만 넘긴다. 공개 여부의 기본 집합은
    ``feature.public_features``이고, 이 fragment는 종료·구버전 notice만 추가로
    제외한다.

    ``frozen_h35_schema``: H35 cutover 리허설 전용. 그 경로는 **0079로 고정된
    과거 스키마**를 재생하므로 0085가 신설한 ``feature.feature_notices``가
    존재하지 않는다 — 그 세대의 판정(``detail`` 문자열 + 방어 cast)을 그대로
    쓴다. 현행 표면은 typed 비교만 쓴다(T-VN-35, ADR-086).
    """

    if not feature_alias.isidentifier():
        raise ValueError("feature alias must be a SQL identifier")
    if frozen_h35_schema:
        return _frozen_h35_ended_notice_hidden_sql(
            feature_alias
        ) + _frozen_h35_latest_notice_only_sql(feature_alias)
    return _ended_notice_hidden_sql(feature_alias) + _latest_notice_only_sql(feature_alias)


def _frozen_h35_ended_notice_hidden_sql(feature_alias: str) -> str:
    """0079 고정 스키마 세대의 "종료 notice 숨김" 판정 (역사 표면 **바이트** 보존).

    ``detail->>'valid_end_time'``를 방어 cast(``pg_input_is_valid``)와 함께 읽던
    당시 규칙을 **글자 그대로** 옮긴 것이다. 리허설의 존재 이유가 "그때 그 표면을
    그대로 재생한다"이므로 동등해 보이는 재작성도 두지 않는다 — 실제로 안 같다:
    NULL end_time과 cast 불가 문자열에서 판정이 갈린다(원본은 전자를 보이게,
    후자를 숨기게 한다). 현행 코드가 이 형태를 되살리는 것을 막기 위해 이 함수
    안에만 존재한다.
    """

    return f"""
  AND (
    {feature_alias}.kind <> 'notice'
    OR ({feature_alias}.detail ->> 'valid_end_time') IS NULL
    OR CASE
         WHEN pg_input_is_valid({feature_alias}.detail ->> 'valid_end_time', 'timestamptz')
         THEN CAST({feature_alias}.detail ->> 'valid_end_time' AS timestamptz) > now()
         ELSE false
       END
  )
"""


_PUBLIC_ACTIVE_NOTICE_FILTER_SQL: Final[str] = public_active_notice_filter_sql("f")


# service batch는 공개 payload와 base-table lifecycle 판정을 한 snapshot에서 읽는다.
# ``feature.public_features``가 payload의 유일한 출처이고 base row는 존재·lifecycle
# state와 ``row_revision``만 제공한다(ADR-067). notice 종료/계보 감산도 다른 공개
# read와 같은 fragment를 사용한다.
_SERVICE_FEATURE_BATCH_SQL: Final[str] = f"""
WITH requested AS (
    SELECT
        item.feature_id,
        item.known_row_revision,
        item.ordinality
    FROM unnest(
        CAST(:feature_ids AS uuid[]),
        CAST(:known_row_revisions AS bigint[])
    ) WITH ORDINALITY AS item(feature_id, known_row_revision, ordinality)
)
SELECT
    requested.feature_id,
    CAST(base.feature_id AS text) AS feature_uuid,
    CASE
      WHEN base.feature_id IS NULL THEN 'missing'
      WHEN base.lifecycle_state = 'retired' THEN 'retired'
      WHEN visible.feature_id IS NULL THEN 'suppressed'
      WHEN requested.known_row_revision = visible.row_revision THEN 'unchanged'
      ELSE 'found'
    END AS state,
    COALESCE(visible.row_revision, base.row_revision) AS row_revision,
    visible.kind,
    visible.name,
    visible.category,
    x_extension.ST_X(visible.coord) AS lon,
    x_extension.ST_Y(visible.coord) AS lat,
    visible.address,
    visible.marker_icon,
    visible.marker_color
FROM requested
LEFT JOIN feature.features AS base
  ON base.feature_id = requested.feature_id
LEFT JOIN feature.public_features AS visible
  ON visible.feature_id = requested.feature_id
{public_active_notice_filter_sql("visible")}
ORDER BY requested.ordinality
"""


# ─── in-bounds 후보 술어 단일화 (F-8 / ADR-073 D-9-3·D-9-4) ──────────────────
# bbox in-bounds 조회는 세 변형(경량 items / geometry items / cluster rollup)이
# 있고, 이전에는 각자 WHERE 절에 같은 attribute 필터를 복제했으며 include_geometry
# 만 route/area geom을 후보에 넣어 **결과집합**이 달라졌다(EXPLAIN 재현 2220→2221행).
# 아래 두 fragment로 후보 술어를 한 곳에 정의해 재사용한다:
#   - ``_BBOX_PICKED_CTE``              : items(경량/geometry) 공유 공간 후보 id.
#   - ``_bbox_attribute_filter_sql``    : kind/category/provider 공통 속성 필터(3변형 공유).


def _bbox_envelope_sql() -> str:
    """4326 입력 bbox envelope (ADR-012 — 술어에 ST_Transform 없음)."""
    return """x_extension.ST_MakeEnvelope(
        CAST(:min_lon AS double precision), CAST(:min_lat AS double precision),
        CAST(:max_lon AS double precision), CAST(:max_lat AS double precision), 4326)"""


def _bbox_geometry_ids_sql() -> str:
    """bbox와 교차하는 공개 route/area의 id 배열. 좌표가 아니라 geometry로 판정한다.

    ``&&``만으로는 false positive가 실재하므로(F-8) subtype GiST
    (``idx_feature_route_geometries_geom_gist``/``idx_feature_areas_geom_gist``)를 ``&&``로 구동한
    뒤 exact ``ST_Intersects``를 덧댄다. ``ST_Transform``을 술어에 넣지 않는다(ADR-012).
    조립 projection의 ``geom``은 ``COALESCE`` 산출 컬럼이라 인덱스가 없으므로 subtype 표를 직접
    읽는다(T-VN-35D, ADR-086). ``public_ready``는 부분 GiST의 조건이고, 공개 3축의 최종 판정은
    바깥의 공개 view가 한다.
    """
    env = _bbox_envelope_sql()
    return f"""ARRAY(
        SELECT bbox_hit_route.feature_id
        FROM feature.feature_route_geometries AS bbox_hit_route
        WHERE bbox_hit_route.public_ready
          AND bbox_hit_route.geom OPERATOR(x_extension.&&) {env}
          AND x_extension.ST_Intersects(bbox_hit_route.geom, {env})
        UNION ALL
        SELECT bbox_hit_area.feature_id
        FROM feature.feature_areas AS bbox_hit_area
        WHERE bbox_hit_area.public_ready
          AND bbox_hit_area.geom OPERATOR(x_extension.&&) {env}
          AND x_extension.ST_Intersects(bbox_hit_area.geom, {env})
      )"""


# ─── 장소 속성 (ADR-121) ─────────────────────────────────────────────────────
# Feature F가 속성 A를 가진다 ⇔ F의 ``primary``/``enrichment`` source link 중 하나의 원천
# entity (dataset, entity 유형)이 ``feature.dataset_place_attributes``에서 A에 묶여 있다.
# 속성은 저장된 상태가 아니라 link에서 유도한다 — 읽기 경로는 모두 아래 fragment만 쓴다
# (공개 읽기 SQL 열거 테스트가 fragment가 빠진 경로를 잡는다).

#: 속성을 만드는 link 역할(ADR-121 §4.3). ``secondary`` 등 다른 역할은 속성을 만들지 않는다.
PLACE_ATTRIBUTE_LINK_ROLES: Final[tuple[str, ...]] = ("primary", "enrichment")
_PLACE_ATTRIBUTE_ROLES_SQL: Final[str] = ", ".join(
    f"'{role}'" for role in PLACE_ATTRIBUTE_LINK_ROLES
)


def attribute_features_cte_sql(param: str = "attributes") -> str:
    """``attribute_features(ids)`` — 요청 속성 코드를 **모두**(AND) 가진 장소 id의 정렬된 배열.

    ``place_attribute_filter_sql``을 쓰는 문장마다 ``WITH``에 한 번 싣는다. 요청 코드의 dataset →
    entity(``idx_source_entities_provider_dataset``) → link(``idx_source_links_entity``)로 속성
    쪽에서 출발한다. 코드가 없는 요청은 아래 술어가 단락돼 이 CTE를 돌지 않는다.

    id를 모으는 단계와 정렬하는 단계를 두 CTE로 나눈다. 묶음 조회는 ``enable_sort = off``로 도는데,
    한 단계로 두면 정렬을 피하려고 link 전체를 id 순서로 훑는 계획을 고른다.
    """
    if not param.isidentifier():
        raise ValueError("bind parameter must be a SQL identifier")
    return f"""attribute_feature_rows AS MATERIALIZED (
    SELECT tagged.feature_id
    FROM (
      SELECT DISTINCT attr_link.feature_id, attr_map.attribute_code
      FROM feature.dataset_place_attributes AS attr_map
      JOIN provider_sync.source_entities AS attr_entity
        ON attr_entity.provider_dataset_id = attr_map.provider_dataset_id
       AND attr_entity.source_entity_type = attr_map.source_entity_type
      JOIN provider_sync.source_links AS attr_link
        ON attr_link.source_entity_key = attr_entity.source_entity_key
      WHERE attr_map.attribute_code = ANY(CAST(:{param} AS text[]))
        AND attr_link.source_role IN ({_PLACE_ATTRIBUTE_ROLES_SQL})
    ) AS tagged
    GROUP BY tagged.feature_id
    HAVING count(tagged.attribute_code) = (
      SELECT count(DISTINCT wanted_attribute.code)
      FROM unnest(CAST(:{param} AS text[])) AS wanted_attribute(code)
    )
),
attribute_features AS MATERIALIZED (
    SELECT array_agg(feature_id ORDER BY feature_id) AS ids
    FROM attribute_feature_rows
)"""


def place_attribute_filter_sql(feature_alias: str, param: str = "attributes") -> str:
    """요청 속성 코드를 **모두**(AND) 가진 Feature만 남기는 술어(ADR-121 §7.1).

    ``:{param}``은 ``text[]``다. NULL이면 술어가 단락돼 다른 조회 계획에 영향이 없다. 같은 문장의
    ``WITH``에 ``attribute_features_cte_sql``이 있어야 한다. 앞에 ``AND``를 붙이지 않은 괄호 술어를
    돌려준다.

    - ``IN (하위 조회)``로 두지 않는다. planner는 id 집합이 ``work_mem``에 든다고 볼 때만 hash로
      만든다. 통계나 ``work_mem``이 달라져 그 판단이 바뀌면 후보 행마다 집합을 처음부터 훑는다.
      정렬한 배열은 크기와 상관없이 이분 탐색하고, 갈래가 여럿이어도 한 번만 만든다.
    - ``COALESCE``는 planner의 추정을 위한 것이다. ``=``를 그대로 두면 한 행만 남는다고 보고 정렬·
      ``LIMIT``이 있는 조회의 계획이 바뀐다. 감싸면 종전 하위 조회와 같은 기본값(절반)으로 본다.
    - ``Gather``로 나눠 읽는 갈래 안에는 두지 않는다. CTE를 읽는 InitPlan이 그 갈래에 붙으면 갈래가
      parallel worker로 내려가지 못한다. 묶음 조회는 갈래를 합친 뒤에 건다.
    """
    if not feature_alias.isidentifier():
        raise ValueError("feature alias must be a SQL identifier")
    if not param.isidentifier():
        raise ValueError("bind parameter must be a SQL identifier")
    ids = "(SELECT ids FROM attribute_features)"
    feature_id = f"{feature_alias}.feature_id"
    return f"""(
    CAST(:{param} AS text[]) IS NULL
    OR COALESCE(({ids})[width_bucket({feature_id}, {ids})] = {feature_id}, FALSE)
  )"""


#: 어느 별칭에 건 ``place_attribute_filter_sql``이든 찾는다(1번 묶음 = 별칭).
_PLACE_ATTRIBUTE_FILTER_RE: Final[re.Pattern[str]] = re.compile(
    re.escape(place_attribute_filter_sql("ALIAS"))
    .replace("ALIAS", r"(\w+)", 1)
    .replace("ALIAS", r"\1")
)


#: 속성을 가진 장소가 이보다 많으면 하나씩 PK로 찾지 않고 좁은 표를 화면 범위로 훑는다.
_ATTRIBUTE_PROBE_MAX: Final[int] = 5000

_ATTRIBUTE_IS_COMMON_SQL: Final[str] = f"""
SELECT count(*) > {_ATTRIBUTE_PROBE_MAX}
FROM (
    SELECT 1
    FROM feature.dataset_place_attributes AS attr_map
    JOIN provider_sync.source_entities AS attr_entity
      ON attr_entity.provider_dataset_id = attr_map.provider_dataset_id
     AND attr_entity.source_entity_type = attr_map.source_entity_type
    WHERE attr_map.attribute_code = :attribute
    LIMIT {_ATTRIBUTE_PROBE_MAX + 1}
) AS probed
"""


async def is_common_attribute(session: AsyncSession, code: str) -> bool:
    """속성의 원천이 ``_ATTRIBUTE_PROBE_MAX``보다 많은가. 그 수까지만 센다."""
    result = await session.execute(text(_ATTRIBUTE_IS_COMMON_SQL), {"attribute": code})
    return bool(result.scalar_one())


def _attribute_features_in_view_sql(envelope: str, *, public_only: bool) -> str:
    """``attribute_features(ids)`` 가운데 화면에 들 수 있는 장소만 남긴 CTE들.

    속성을 가진 장소 수는 planner가 모른다(늘 한 행으로 본다). 그래서 두 방법을 모두 적고 실행할
    때 센 수로 하나만 돌린다. 적으면 그 장소들만 PK로 찾는다. 많으면 하나씩 찾는 무작위 읽기가
    범위를 훑는 것보다 느리므로 좁은 표를 범위로 훑으며 배열에서 이분 탐색한다.

    route/area는 좌표가 아니라 geometry로 판정하므로 범위와 상관없이 남긴다. 줄이는 단계와
    정렬하는 단계를 나누는 까닭은 ``attribute_features_cte_sql``과 같다.
    """
    public = "attr_point.public AND " if public_only else ""
    in_view = f"attr_point.coord OPERATOR(x_extension.&&) {envelope}"
    count = "SELECT COALESCE(cardinality(ids), 0) FROM attribute_all_features"
    ids = "(SELECT ids FROM attribute_all_features)"
    has_attribute = (
        f"COALESCE(({ids})[width_bucket(attr_point.feature_id, {ids})]"
        " = attr_point.feature_id, FALSE)"
    )
    return f"""attribute_all_features AS MATERIALIZED (
    SELECT array_agg(feature_id ORDER BY feature_id) AS ids
    FROM attribute_feature_rows
),
attribute_features_in_view AS MATERIALIZED (
    SELECT attr_point.feature_id
    FROM attribute_feature_rows AS attr_row
    JOIN feature.feature_cluster_points AS attr_point ON attr_point.feature_id = attr_row.feature_id
    WHERE ({count}) <= {_ATTRIBUTE_PROBE_MAX}
      AND {public}(attr_point.kind IN ('route', 'area') OR {in_view})
    UNION ALL
    SELECT attr_point.feature_id
    FROM feature.feature_cluster_points AS attr_point
    WHERE ({count}) > {_ATTRIBUTE_PROBE_MAX}
      AND {public}attr_point.kind NOT IN ('route', 'area', 'notice')
      AND attr_point.coord IS NOT NULL
      AND {in_view}
      AND {has_attribute}
    UNION ALL
    SELECT attr_point.feature_id
    FROM feature.feature_cluster_points AS attr_point
    WHERE ({count}) > {_ATTRIBUTE_PROBE_MAX}
      AND {public}attr_point.kind IN ('route', 'area', 'notice')
      AND {has_attribute}
),
attribute_features AS MATERIALIZED (
    SELECT array_agg(feature_id ORDER BY feature_id) AS ids
    FROM attribute_features_in_view
)"""


def attribute_driven_sql(
    sql: str, *, envelope: str | None = None, public_only: bool = True, max_arms: int | None = None
) -> str:
    """속성 필터가 있는 요청에 쓰는 목록 문장. ``sql``과 결과가 같고 속성 장소에서 출발한다.

    ``sql``의 술어는 ``:attributes``가 NULL일 수 있어 색인 조건이 되지 못한다. 그래서 planner는
    범위나 id 순서로 장소를 훑으며 거른다. 맞는 장소가 드물면 ``LIMIT``도 멈추지 못한다. 속성을
    요청한 것이 확실하면 술어를 ``feature_id = ANY (배열)``로 바꿔 PK로 바로 찾는다.

    ``envelope``을 주면 배열을 만들 때 좁은 표에서 화면 밖 장소를 먼저 버린다(``public_only``면
    공개되지 않은 장소도). 화면 조건은 본문에도 그대로 있다.

    겹친 영상 장소를 찾는 CTE(별칭 ``v``)의 술어는 그대로 둔다. 영상 원천에서 출발해야 싸다.
    ``max_arms``를 주면 앞에서부터 그만큼만 바꾼다. 뒤 갈래가 더 작은 집합에서 출발할 때 쓴다.
    묶음에는 쓰지 않는다. 묶음은 어차피 범위 전체를 훑고, 병렬 집계가 더 빠르다.
    """
    gather = attribute_features_cte_sql()
    if sql.count(gather) != 1:
        raise ValueError("sql must embed attribute_features exactly once")
    replaced = 0

    def by_id(match: re.Match[str]) -> str:
        nonlocal replaced
        if match[1] == "v" or replaced == max_arms:
            return match[0]
        replaced += 1
        ids = "CAST((SELECT ids FROM attribute_features) AS uuid[])"
        return f"{match[1]}.feature_id = ANY ({ids})"

    driven = _PLACE_ATTRIBUTE_FILTER_RE.sub(by_id, sql)
    if not replaced:
        raise ValueError("sql must embed the place attribute filter")
    if envelope is None:
        return driven
    rows, _, _ = gather.partition("attribute_features AS MATERIALIZED (")
    return driven.replace(
        gather, rows + _attribute_features_in_view_sql(envelope, public_only=public_only)
    )


def place_attribute_codes_sql(feature_alias: str, *, public_only: bool = True) -> str:
    """Feature 하나의 속성 코드 ``text[]``(코드 오름차순, 중복 없음) — 상관 ``ARRAY`` 식.

    ``public_only``면 ``feature.place_attributes.visibility = 'public'`` 코드만 싣는다(공개
    경로). admin 경로는 ``admin_only`` 코드까지 싣는다. 속성이 없으면 빈 배열이다. 호출부는
    ``ORDER BY … LIMIT``이 붙은 최종 SELECT 목록(또는 이미 잘린 MATERIALIZED 후보)에만 둔다 —
    PostgreSQL은 비싼 target 식을 정렬·LIMIT 뒤로 미뤄 페이지 행에만 계산한다.
    """
    if not feature_alias.isidentifier():
        raise ValueError("feature alias must be a SQL identifier")
    visibility = "\n        AND attr_catalog.visibility = 'public'" if public_only else ""
    return f"""ARRAY(
      SELECT DISTINCT attr_map.attribute_code
      FROM provider_sync.source_links AS attr_link
      JOIN provider_sync.source_entities AS attr_entity
        ON attr_entity.source_entity_key = attr_link.source_entity_key
      JOIN feature.dataset_place_attributes AS attr_map
        ON attr_map.provider_dataset_id = attr_entity.provider_dataset_id
       AND attr_map.source_entity_type = attr_entity.source_entity_type
      JOIN feature.place_attributes AS attr_catalog
        ON attr_catalog.attribute_code = attr_map.attribute_code
      WHERE attr_link.feature_id = {feature_alias}.feature_id
        AND attr_link.source_role IN ({_PLACE_ATTRIBUTE_ROLES_SQL}){visibility}
      ORDER BY attr_map.attribute_code
    )"""


#: ``_feature_match_filter_sql``의 바인드 이름 전부. ``feature_match_binds``가 이 키를 모두 채운다.
FEATURE_MATCH_BIND_NAMES: Final[tuple[str, ...]] = (
    "whole_kinds",
    "cat_prefixes",
    "cat_kinds",
    "cat_pair_keys",
    "excl_whole_kinds",
    "excl_prefixes",
    "excl_kinds",
    "excl_pair_keys",
)


def _feature_match_filter_sql(feature_alias: str) -> str:
    """선택자 ``match``(OR)·``exclude``(우선) 술어 조각 (ADR-134, 설계 §4.2).

    items 두 변형과 cluster 모든 갈래가 ``_bbox_attribute_filter_sql``을 거쳐 **이 조각 하나**를
    쓴다 — 묶음 개수와 항목 목록이 같은 술어에서 나온다.

    - 갈래마다 바인드 가드를 건다. 안 쓰는 갈래의 바인드는 NULL이고(빈 배열이 아니다),
      custom plan에서 상수로 접혀 갈래째 사라진다. 선택자 없는 요청은 조각 전체가 사라져
      Filter가 조각 도입 전과 같다(``tests/integration/test_feature_match_in_bounds.py``의 EXPLAIN
      시험이 고정한다).
    - 분류 갈래는 컬럼 검사 둘(``category ^@ ANY(접두)``, ``kind = ANY``)로 판정한다 — 둘 다 통계가
      있어 planner가 선택도를 제대로 잡는다. (kind, 접두) 짝 검사(``kind || ':' || category``)는
      통계가 없어 추정을 수백 배 낮추므로, 선택자 짝 집합이 kind × 접두 곱과 **다를 때만**
      ``*_pair_keys``를 채워 건다(PinVi 칩처럼 kind 하나짜리 분류 선택자에는 걸리지 않는다).
    - kind 전체 제외는 ``kind <> ALL(:excl_whole_kinds)`` 한 줄이다(분류 접두 배열에 빈 문자열을
      넣지 않는다). 분류 제외는 ``IS NOT TRUE``라 NULL-safe다.
    - 상관 subquery를 쓰지 않는다(cluster 집계의 parallel scan 유지). ``ST_Transform`` 없음.
    """
    if not feature_alias.isidentifier():
        raise ValueError("feature alias must be a SQL identifier")
    a = feature_alias
    return f"""
  AND (
    (CAST(:whole_kinds AS text[]) IS NULL AND CAST(:cat_prefixes AS text[]) IS NULL)
    OR (
      CAST(:whole_kinds AS text[]) IS NOT NULL
      AND {a}.kind = ANY (CAST(:whole_kinds AS text[]))
    )
    OR (
      CAST(:cat_prefixes AS text[]) IS NOT NULL
      AND {a}.category ^@ ANY (CAST(:cat_prefixes AS text[]))
      AND {a}.kind = ANY (CAST(:cat_kinds AS text[]))
      AND (
        CAST(:cat_pair_keys AS text[]) IS NULL
        OR ({a}.kind || ':' || {a}.category) ^@ ANY (CAST(:cat_pair_keys AS text[]))
      )
    )
  )
  AND (
    CAST(:excl_whole_kinds AS text[]) IS NULL
    OR {a}.kind <> ALL (CAST(:excl_whole_kinds AS text[]))
  )
  AND (
    CAST(:excl_prefixes AS text[]) IS NULL
    OR (
      {a}.category ^@ ANY (CAST(:excl_prefixes AS text[]))
      AND {a}.kind = ANY (CAST(:excl_kinds AS text[]))
      AND (
        CAST(:excl_pair_keys AS text[]) IS NULL
        OR ({a}.kind || ':' || {a}.category) ^@ ANY (CAST(:excl_pair_keys AS text[]))
      )
    ) IS NOT TRUE
  )"""


def _sorted_or_none(values: set[str]) -> list[str] | None:
    return sorted(values) if values else None


def _category_arm_binds(
    pairs: set[tuple[str, str]],
) -> tuple[list[str] | None, list[str] | None, list[str] | None]:
    """(kind, 접두) 짝 집합 → (접두, kind, 짝 key).

    짝 key는 짝 집합이 kind × 접두 곱과 다를 때만 채운다(같으면 컬럼 검사 둘로 정확하다).
    """
    if not pairs:
        return None, None, None
    kinds = {kind for kind, _ in pairs}
    prefixes = {prefix for _, prefix in pairs}
    exact_product = len(pairs) == len(kinds) * len(prefixes)
    pair_keys = None if exact_product else sorted(f"{kind}:{prefix}" for kind, prefix in pairs)
    return sorted(prefixes), sorted(kinds), pair_keys


def feature_match_binds(feature_match: FeatureMatch | None = None) -> dict[str, list[str] | None]:
    """선택자 조각의 바인드 여덟 개(설계 §4.1). 인자가 없으면 모두 NULL(조각 전체가 접힌다).

    in-bounds SQL을 직접 바인드하는 호출자(perf gate·harness·통합 시험)는 이 dict를 펼쳐 넣는다
    (``**feature_match_binds()``) — 조각에 바인드가 늘어도 호출자가 다시 깨지지 않게 한다.

    불변식(``tests/unit/test_feature_match.py``가 고정한다):

    1. 안 쓰는 갈래는 NULL이다. 빈 배열을 넣지 않는다 — 빈 배열이면 "match 없음" 가드가 거짓이
       되고 ``= ANY('{}')``도 거짓이라 모든 행이 걸러진다.
    2. (``cat_prefixes``, ``cat_kinds``)와 (``excl_prefixes``, ``excl_kinds``)는 묶음째 NULL이거나
       묶음째 비어 있지 않다. ``*_pair_keys``는 그 묶음이 있고 선택자 짝 집합이 kind × 접두 곱과
       다를 때만 채운다(곱과 같으면 컬럼 검사 둘로 정확하다).
    3. 모든 exclude 선택자가 바인드에 드러난다 — kind 전체면 ``excl_whole_kinds``, 분류가 있으면
       (kind, 접두) 짝(곱 또는 ``excl_pair_keys``).
    4. 접두 배열에 빈 문자열이 없다(kind 전체 제외는 ``excl_whole_kinds``로만 간다).
    5. kind 전체 match 선택자는 ``whole_kinds``로만 간다.
    6. 배열은 중복 없이 코드포인트 순이다.
    """
    whole_kinds: set[str] = set()
    cat_pairs: set[tuple[str, str]] = set()
    excl_whole_kinds: set[str] = set()
    excl_pairs: set[tuple[str, str]] = set()
    if feature_match is not None:
        for selector in feature_match.match:
            if selector.prefix is None:
                whole_kinds.add(selector.kind)
            else:
                cat_pairs.add((selector.kind, selector.prefix))
        for selector in feature_match.exclude:
            if selector.prefix is None:
                excl_whole_kinds.add(selector.kind)
            else:
                excl_pairs.add((selector.kind, selector.prefix))
    cat_prefixes, cat_kinds, cat_pair_keys = _category_arm_binds(cat_pairs)
    excl_prefixes, excl_kinds, excl_pair_keys = _category_arm_binds(excl_pairs)
    return {
        "whole_kinds": _sorted_or_none(whole_kinds),
        "cat_prefixes": cat_prefixes,
        "cat_kinds": cat_kinds,
        "cat_pair_keys": cat_pair_keys,
        "excl_whole_kinds": _sorted_or_none(excl_whole_kinds),
        "excl_prefixes": excl_prefixes,
        "excl_kinds": excl_kinds,
        "excl_pair_keys": excl_pair_keys,
    }


#: 지도와 검색에서 빼는 Feature id. 둘 다 정해진 종류의 id만 낸다(행사, 공항 장소).
_ENDED_EVENT_IDS_SQL: Final[str] = """
    SELECT e.feature_id FROM feature.feature_events AS e
    WHERE e.ends_on < (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date
"""
_DUPLICATE_AIRPORT_IDS_SQL: Final[str] = """
    SELECT candidate.feature_id
    FROM feature.public_features AS candidate
    JOIN feature.feature_places AS cp ON cp.feature_id = candidate.feature_id
    JOIN feature.public_features AS airport
      ON airport.category = '06050000'
     AND airport.name = regexp_replace(candidate.name, '(국제)?공항$', '국제공항')
     AND x_extension.ST_DWithin(airport.coord_5179, candidate.coord_5179, 3000)
    JOIN feature.feature_places AS ap ON ap.feature_id = airport.feature_id
    WHERE candidate.category = '06050000' AND cp.place_kind = 'youtube_place_candidate'
      AND ap.place_kind = 'airport'
"""


def _discovery_filter_sql(alias: str) -> str:
    """현재 지도와 검색에만 적용한다. 원본 상세·기록은 보존한다."""
    if not alias.isidentifier():
        raise ValueError("feature alias must be a SQL identifier")
    return f"""
  AND ({alias}.kind <> 'event' OR {alias}.feature_id NOT IN ({_ENDED_EVENT_IDS_SQL}  ))
  AND ({alias}.category <> '06050000' OR {alias}.feature_id NOT IN ({_DUPLICATE_AIRPORT_IDS_SQL}  ))
"""


def _video_places_sql(sources: str = "feature.feature_primary_sources") -> str:
    """공개된 영상 후보 장소. ``sources``는 ``(feature_id, provider)``를 내는 관계 이름이다."""
    return f"""
SELECT v.feature_id, v.category, v.coord, v.name, v.address ->> 'road' AS road,
       x_extension.ST_X(v.coord) AS lon, x_extension.ST_Y(v.coord) AS lat
FROM {sources} AS fps
JOIN feature.public_features AS v ON v.feature_id = fps.feature_id
JOIN feature.feature_places AS p ON p.feature_id = v.feature_id
WHERE COALESCE(fps.provider, '') = 'kor-travel-concierge-youtube'
  AND p.place_kind = 'youtube_place_candidate' AND v.coord IS NOT NULL
"""


def _source_selection_sql(feature_alias: str, *, attributes: bool = True) -> str:
    if not feature_alias.isidentifier():
        raise ValueError("feature alias must be a SQL identifier")
    attribute_sql = f"\n  AND {place_attribute_filter_sql(feature_alias)}" if attributes else ""
    return f"""
  AND (
    CAST(:providers AS text[]) IS NULL
    OR EXISTS (
      SELECT 1
      FROM provider_sync.source_links AS pl
      JOIN provider_sync.source_entities AS pr
        ON pr.source_entity_key = pl.source_entity_key
      JOIN provider_sync.provider_datasets AS pd
        ON pd.provider_dataset_id = pr.provider_dataset_id
      WHERE pl.feature_id = {feature_alias}.feature_id
        AND pl.source_role = 'primary'
        AND pd.provider = ANY(CAST(:providers AS text[]))
    )
  ){attribute_sql}
"""


def _kind_selectable_sql(kind: str) -> str:
    """요청의 kind 조건이 ``kind``를 고를 수 있는가. 행을 보지 않으므로 custom plan에서 상수다."""
    if not kind.isidentifier():
        raise ValueError("kind must be an identifier")
    return f"""(CAST(:kinds AS text[]) IS NULL OR '{kind}' = ANY (CAST(:kinds AS text[])))
    AND (
      (CAST(:whole_kinds AS text[]) IS NULL AND CAST(:cat_kinds AS text[]) IS NULL)
      OR '{kind}' = ANY (CAST(:whole_kinds AS text[]))
      OR '{kind}' = ANY (CAST(:cat_kinds AS text[]))
    )
    AND (
      CAST(:excl_whole_kinds AS text[]) IS NULL
      OR '{kind}' <> ALL (CAST(:excl_whole_kinds AS text[]))
    )"""


# 후보 ID는 영상에 종속된다. 같은 이름·분류·도로명·정확한 좌표만 지도에서
# 한 번 센다. 원본/일정 참조는 유지하고, 대표가 내려가면 다음 공개 후보가 남는다.
#
# 본 조회와 **한 문장**이다. 따로 조회해 id를 넘기면 READ COMMITTED에서 두 문장 사이에 끼어든
# commit 때문에 장소가 사라지거나 두 번 나온다.
#
# - ``NOT IN (하위 조회)``로 두지 않는다. 하위 조회 안에 ``Gather``가 생기면 그것을 품은 scan이
#   parallel worker로 내려가지 못해, 전국 묶음 조회가 병렬 집계를 잃는다(prod 2026-12-22: 756 ms →
#   307 ms). 정렬한 배열 하나로 만들어 두면 worker가 값으로 받는다.
# - 행마다 배열을 처음부터 훑지 않게 ``width_bucket``으로 이분 탐색한다.
# - 묶는 열은 ``COLLATE "C"``로 비교한다. 같은지만 보면 되는데 DB 기본 정렬 규칙은 1,538행을
#   줄 세우는 데 80 ms를 썼다. 두 규칙 모두 바이트가 같아야 같다고 보므로 묶음은 같다.
# - ``video_sources``를 ``MATERIALIZED``로 두지 않는다. 화면과 상관없이 영상 원천 전부를 읽게 되어
#   확대한 화면(zoom 16)이 14 ms → 115 ms로 느려졌다. planner가 좁은 화면은 좌표 색인에서, 넓은
#   화면은 원천 목록에서 출발한다.
# - 장소를 고를 수 없는 요청은 계산하지 않는다. custom plan에서 조건이 상수로 접힌다.
def _video_repeats_ctes_sql(code_col: str | None) -> str:
    """``video_repeats(ids)`` — 화면 안에서 빼야 할 영상 장소 id의 정렬된 배열(없으면 NULL)."""
    if code_col is not None and not code_col.isidentifier():
        raise ValueError("invalid cluster code column")
    area = f"AND v.{code_col} IS NOT NULL" if code_col else ""
    return f"""video_sources AS NOT MATERIALIZED (
    SELECT feature_id, provider FROM feature.feature_primary_sources
    WHERE COALESCE(provider, '') = 'kor-travel-concierge-youtube'
),
video_repeats AS MATERIALIZED (
    SELECT array_agg(feature_id ORDER BY feature_id) AS ids
    FROM (
        SELECT feature_id, row_number() OVER (
            PARTITION BY name COLLATE "C", category COLLATE "C", road COLLATE "C", lon, lat
            ORDER BY feature_id
        ) AS position
        FROM ({_video_places_sql("video_sources")}
              AND v.coord OPERATOR(x_extension.&&) {_bbox_envelope_sql()}
              AND {_kind_selectable_sql("place")}
              {area}
              {_source_selection_sql("v")}) AS video_place
    ) AS ranked
    WHERE position > 1
)"""


def _not_video_repeat_sql(feature_id: str) -> str:
    """``feature_id`` 식이 ``video_repeats``에 없다."""
    ids = "(SELECT ids FROM video_repeats)"
    return f"({ids})[width_bucket({feature_id}, {ids})] IS DISTINCT FROM {feature_id}"


async def public_place_videos(
    session: AsyncSession, feature_id: str
) -> list[dict[str, Any]]:
    """지도 대표와 같은 공개 영상 후보에서 동영상별 근거를 모은다."""
    result = await session.execute(
        text(f"""
        WITH videos AS NOT MATERIALIZED ({_video_places_sql()})
        SELECT p.facility_info ->> 'youtube_video_id' AS video_id,
               p.facility_info ->> 'youtube_video_title' AS title,
               p.facility_info ->> 'youtube_channel_title' AS channel,
               p.facility_info ->> 'timestamp_start' AS start
        FROM videos a JOIN videos b
          ON b.coord OPERATOR(x_extension.&&) a.coord
         AND a.lon = b.lon AND a.lat = b.lat AND a.name = b.name
         AND a.category = b.category AND a.road IS NOT DISTINCT FROM b.road
        JOIN feature.feature_places p ON p.feature_id = b.feature_id
        WHERE a.feature_id = :feature_id
        ORDER BY video_id, start, b.feature_id
        """),
        {"feature_id": feature_id},
    )
    videos: dict[str, dict[str, Any]] = {}
    for row in result.mappings():
        key = row["video_id"]
        if not key:
            continue
        video = videos.setdefault(
            key,
            {"video_id": key, "title": row["title"], "channel": row["channel"], "starts": []},
        )
        if row["start"] and row["start"] not in video["starts"]:
            video["starts"].append(row["start"])
    return list(videos.values())


def _bbox_attribute_filter_sql(
    feature_alias: str, *, discovery: bool = True, attributes: bool = True
) -> str:
    """kind/category/provider/장소 속성/선택자 공통 필터 (items 경량/geometry + cluster 공유).

    세 변형이 같은 SQL을 재사용해 이중 복제를 제거한다(ADR-073 D-9-4). NULL 배열이면
    술어가 단락(short-circuit)돼 인덱스 기반 조회에 영향이 없다. provider 필터는
    primary source(``source_role = 'primary'``) 기준 EXISTS다. 장소 속성 필터는
    ``place_attribute_filter_sql``(ADR-121)이다. 선택자(``match``/``exclude``) 조각은
    ``_feature_match_filter_sql``(ADR-134)이고, 옛 ``:kinds``/``:categories`` 줄은 옛 파라미터가
    사라질 때까지 남는다(한 요청에 둘을 섞지 않는다 — API가 422로 막는다).

    ``discovery=False``는 행사도 장소도 없는 갈래에 쓴다. 끝난 행사와 겹치는 공항을 빼는 조건은
    그 갈래에서 늘 참인데, 계획 시간만 갈래마다 더 든다. ``attributes=False``는 장소 속성을 갈래를
    합친 뒤에 거르는 묶음 조회의 병렬 갈래에 쓴다.
    """
    if not feature_alias.isidentifier():
        raise ValueError("feature alias must be a SQL identifier")
    discovery_sql = _discovery_filter_sql(feature_alias) if discovery else ""
    return f"""
  AND (CAST(:kinds AS text[]) IS NULL OR {feature_alias}.kind = ANY(CAST(:kinds AS text[])))
  AND (
    CAST(:categories AS text[]) IS NULL
    OR {feature_alias}.category = ANY(CAST(:categories AS text[]))
  ){_feature_match_filter_sql(feature_alias)}{discovery_sql}
{_source_selection_sql(feature_alias, attributes=attributes)}
"""


# notice lineage 가시성 read — 응답 계약인 ``feature_uuid`` 슬롯을 함께 반환한다.
# T-VN-39 재키 뒤 ``feature_id``가 곧 uuid라 두 값은 같고, view는 그 슬롯을
# ``CAST(feature_id AS text)``로 계속 노출한다(309 뷰 재생성).
_PUBLIC_ACTIVE_NOTICE_IDENTITIES_SQL: Final[str] = f"""
SELECT f.feature_id, CAST(f.feature_uuid AS text) AS feature_uuid
FROM feature.public_features AS f
WHERE f.feature_id = ANY(CAST(:feature_ids AS uuid[]))
  AND f.kind = 'notice'
{_PUBLIC_ACTIVE_NOTICE_FILTER_SQL}
"""

# bbox 조회 — ADR-012: 입력 bbox는 4326, GIST(coord) 인덱스 사용. 공개 여부는
# ADR-067 단일 projection(``feature.public_features``)이 결정한다 — 이 파일의
# 공개 read SQL은 술어를 재구현하지 않는다. view의 3축 공개 predicate와 일치하는
# partial index가 이 hot path를 받는다.
# kinds 필터는 NULL이면 전체 (asyncpg ARRAY 바인딩). 경량 표현(좌표 + 표시 메타).
_CURRENT_MAP_SUMMARY_CTES: Final[str] = """
price_points AS (
    SELECT
        candidate.feature_id,
        fact.provider_dataset_id,
        dataset.dataset_key,
        dataset.display_name AS dataset_display_name,
        dataset.provider,
        fact.price_domain,
        fact.product_key,
        fact.product_name,
        fact.source_product_key,
        fact.source_product_name,
        fact.value_number,
        fact.unit,
        fact.observed_at,
        fact.known_at
    FROM candidates AS candidate
    JOIN feature.current_price_summary AS summary
      ON summary.feature_id = candidate.feature_id
    JOIN feature.feature_price_values AS fact
      ON fact.price_value_key = summary.price_value_key
    JOIN provider_sync.provider_datasets AS dataset
      ON dataset.provider_dataset_id = fact.provider_dataset_id
     AND dataset.is_active
    WHERE candidate.kind = 'price'
      AND (
        CAST(:price_stale_hide_days AS integer) IS NULL
        OR fact.observed_at >= now()
             - make_interval(days => CAST(:price_stale_hide_days AS integer))
      )
),
price_summaries AS (
    SELECT
        feature_id,
        jsonb_agg(
            jsonb_build_object(
                'provider_dataset_id', provider_dataset_id,
                'dataset_key', dataset_key,
                'dataset_display_name', dataset_display_name,
                'provider', provider,
                'price_domain', price_domain,
                'product_key', product_key,
                'product_name', product_name,
                'source_product_key', source_product_key,
                'source_product_name', source_product_name,
                'value_number', value_number,
                'unit', unit,
                'observed_at', observed_at,
                'known_at', known_at
            )
            ORDER BY
                CASE product_key
                  WHEN 'gasoline' THEN 10
                  WHEN 'diesel' THEN 20
                  WHEN 'premium_gasoline' THEN 30
                  WHEN 'lpg' THEN 40
                  ELSE 100
                END,
                product_name NULLS LAST,
                product_key,
                provider_dataset_id,
                price_domain
        ) AS price_summary
    FROM price_points
    GROUP BY feature_id
)
"""

# 목록은 id를 좁은 표 ``feature_cluster_points``에서 먼저 고르고(``picked``), 넓은 ``features``는
# 고른 행만 PK로 읽는다. 종전에는 화면 안 후보 전부(서울 zoom 14에서 4만 행, 1.8만 블록)를 넓은
# 표에서 읽은 뒤 2,000행만 남겼다. 좁은 표의 ``public``·``coord``·``kind``·``category``는 DB
# trigger가 같은 transaction에서 맞추므로 후보 집합과 순서는 같다(T-READ-10 후속, 아래 주석).
#
# 공지가 아닌 점, 공지, geometry로 판정하는 route/area는 종류가 달라 서로소다.
# 점 중 Pinvi가 분류를 바꾼 장소는 원래 분류로 고른 후보와 섞이지 않게 따로 고른다.
#
# - 세 갈래를 한 ``WHERE``의 OR로 묶지 않는다. kind나 분류 조건이 부분 색인의 조건을 만족시키면
#   planner가 화면 좌표를 색인 조건에 넣지 않고 좌표 색인 전체를 훑는 계획을 골랐다(부산 장소
#   0.2초 → 3.7초). 갈래마다 좌표가 AND 조건이면 그 계획이 생기지 않는다.
# - 갈래마다 ``ORDER BY feature_id LIMIT``를 둔다. 위 ``:limit``개는 갈래별 위 ``:limit``개 안에
#   있다. 빽빽한 화면은 id 순 색인(``idx_feature_cluster_points_page``)을 앞에서부터 읽다 멈추고,
#   성긴 화면은 좌표 색인으로 찾아 정렬한다. 이 색인은 걸러 내는 열을 담고 있어, 추정이 틀려
#   끝까지 읽어도 표를 무작위로 읽지 않는다. 드문 kind·분류는 ``..._kind_category``로 찾는다.
# - 요청이 고를 수 없는 갈래는 ``:pick_*``로 끈다(``bbox_arm_binds``). custom plan에서는 상수라
#   계획에서 빠진다.
# 묶음과 속성 검색 개수는 좁은 표에 상세와 같은 분류를 적용한다.
_PUBLIC_CLUSTER_POINTS: Final = """(
    SELECT cluster_point.feature_id, cluster_point.kind,
           COALESCE(pv.category_code, cluster_point.category) AS category,
           cluster_point.sido_code, cluster_point.sigungu_code, cluster_point.legal_dong_code,
           cluster_point.coord, cluster_point.public
    FROM feature.feature_cluster_points AS cluster_point
    LEFT JOIN feature.pinvi_place_overlay AS pv
      ON pv.feature_id = cluster_point.feature_id AND cluster_point.kind = 'place'
)"""


def _bbox_picked_arm_sql(arm: str, predicate: str, *, discovery: bool = False) -> str:
    def page(source: str, membership: str) -> str:
        return f"""(
    SELECT cluster_point.feature_id
    FROM {source} AS cluster_point
    WHERE CAST(:{arm} AS boolean)
      AND {membership}
      AND {predicate}
    {_bbox_attribute_filter_sql("cluster_point", discovery=discovery)}
      AND (
        CAST(:cursor_feature_id AS uuid) IS NULL
        OR cluster_point.feature_id > CAST(:cursor_feature_id AS uuid)
      )
    ORDER BY cluster_point.feature_id ASC
    LIMIT :limit
    )"""

    if arm != "pick_points":
        return page("feature.feature_cluster_points", "cluster_point.public")

    # 원래 분류 열의 통계와 페이지 색인을 유지한다. 분류가 바뀐 장소만 따로 읽어
    # 같은 필터와 커서를 적용한 뒤 전체 순서에서 합친다. 두 집합은 서로소다.
    original = page(
        "feature.feature_cluster_points",
        "cluster_point.public AND cluster_point.feature_id NOT IN (SELECT feature_id FROM recoded)",
    )
    corrected = page(
        "feature.public_features",
        "cluster_point.kind = 'place' "
        "AND cluster_point.feature_id IN (SELECT feature_id FROM recoded)",
    )
    return f"{original} UNION ALL {corrected}"


_BBOX_POINT_IN_VIEW_SQL: Final[str] = f"""cluster_point.coord IS NOT NULL
      AND cluster_point.coord OPERATOR(x_extension.&&) {_bbox_envelope_sql()}"""
_BBOX_POINT_ARM_SQL: Final[str] = _bbox_picked_arm_sql(
    "pick_points",
    f"""cluster_point.kind NOT IN ('route', 'area', 'notice')
      AND {_BBOX_POINT_IN_VIEW_SQL}
      AND (
        cluster_point.kind <> 'place'
        OR {_not_video_repeat_sql("cluster_point.feature_id")}
      )""",
    discovery=True,
)
_BBOX_NOTICE_ARM_SQL: Final[str] = _bbox_picked_arm_sql(
    "pick_notices",
    f"""cluster_point.kind = 'notice'
      AND {_BBOX_POINT_IN_VIEW_SQL}{public_active_notice_filter_sql("cluster_point")}""",
)
_BBOX_GEOMETRY_ARM_SQL: Final[str] = _bbox_picked_arm_sql(
    "pick_geometries",
    f"""cluster_point.kind IN ('route', 'area')
      AND cluster_point.feature_id = ANY ({_bbox_geometry_ids_sql()})""",
)
_BBOX_PICKED_CTE: Final[str] = f"""{attribute_features_cte_sql()},
{_video_repeats_ctes_sql(None)},
recoded AS MATERIALIZED (
    SELECT feature_id FROM feature.pinvi_place_overlay WHERE category_code IS NOT NULL
),
picked AS MATERIALIZED (
    SELECT feature_id FROM (
    {_BBOX_POINT_ARM_SQL}
    UNION ALL
    {_BBOX_NOTICE_ARM_SQL}
    UNION ALL
    {_BBOX_GEOMETRY_ARM_SQL}
    ) AS arms
    ORDER BY feature_id ASC
    LIMIT :limit
)"""

_FEATURES_IN_BBOX_SQL: Final[str] = f"""
WITH {_BBOX_PICKED_CTE},
candidates AS MATERIALIZED (
    SELECT
        f.feature_id, CAST(f.feature_uuid AS text) AS feature_uuid,
        f.kind, f.name, f.category,
        x_extension.ST_X(f.coord) AS lon, x_extension.ST_Y(f.coord) AS lat,
        f.marker_icon, f.marker_color
    FROM feature.public_features AS f
    JOIN picked ON picked.feature_id = f.feature_id
),
{_CURRENT_MAP_SUMMARY_CTES}
SELECT
    candidate.feature_id, candidate.feature_uuid,
    candidate.kind, candidate.name, candidate.category,
    candidate.lon, candidate.lat,
    candidate.marker_icon, candidate.marker_color,
    price_summaries.price_summary,
    {place_attribute_codes_sql("candidate")} AS attribute_codes
FROM candidates AS candidate
LEFT JOIN price_summaries USING (feature_id)
ORDER BY candidate.feature_id ASC
"""

_FEATURES_IN_BBOX_WITH_GEOMETRY_SQL: Final[str] = f"""
WITH {_BBOX_PICKED_CTE},
candidates AS MATERIALIZED (
    SELECT
        f.feature_id, CAST(f.feature_uuid AS text) AS feature_uuid,
        f.kind, f.name, f.category,
        x_extension.ST_X(f.coord) AS lon,
        x_extension.ST_Y(f.coord) AS lat,
        f.marker_icon, f.marker_color,
        CASE
          WHEN f.kind = 'route' AND f.geom IS NOT NULL
          THEN CAST(x_extension.ST_AsGeoJSON(x_extension.ST_Simplify(f.geom, 0.0001), 6) AS jsonb)
          WHEN f.kind = 'area' AND f.geom IS NOT NULL
          THEN CAST(
            x_extension.ST_AsGeoJSON(x_extension.ST_SimplifyPreserveTopology(f.geom, 0.0001), 6)
            AS jsonb
          )
          ELSE NULL
        END AS geometry,
        CASE
          WHEN f.kind = 'area' AND f.geom IS NOT NULL
          THEN x_extension.ST_Area(CAST(f.geom AS x_extension.geography))
          ELSE NULL
        END AS area_square_meters
    FROM feature.public_features AS f
    JOIN picked ON picked.feature_id = f.feature_id
),
{_CURRENT_MAP_SUMMARY_CTES}
SELECT
    candidate.feature_id, candidate.feature_uuid,
    candidate.kind, candidate.name, candidate.category,
    candidate.lon, candidate.lat,
    candidate.marker_icon, candidate.marker_color,
    price_summaries.price_summary,
    candidate.geometry,
    candidate.area_square_meters,
    {place_attribute_codes_sql("candidate")} AS attribute_codes
FROM candidates AS candidate
LEFT JOIN price_summaries USING (feature_id)
ORDER BY candidate.feature_id ASC
"""

#: 속성 필터가 있는 목록. ``include_geometry``로 고른다.
_FEATURES_IN_BBOX_BY_ATTRIBUTE_SQL: Final[dict[bool, str]] = {
    False: attribute_driven_sql(_FEATURES_IN_BBOX_SQL, envelope=_bbox_envelope_sql()),
    True: attribute_driven_sql(
        _FEATURES_IN_BBOX_WITH_GEOMETRY_SQL, envelope=_bbox_envelope_sql()
    ),
}


# bbox 내 region rollup 클러스터링 (T-213c). cluster_unit → 고정 canonical 행정코드
# 컬럼(allowlist — SQL injection 불가). 경계를 가로지르는 geometry도 선택 단위의 저장
# 코드 하나에만 귀속한다. 공간 교차 지점별로 여러 cluster에 복제하지 않으므로 cluster
# feature_count 합계가 code 보강된 items 후보 수와 일치한다. items와 같은 exact 후보
# 술어를 사용해 mode 전환이 공간 후보 universe를 바꾸지 않게 한다
# (ADR-073 D-9-2·D-9-4). point/legacy 후보의
# 대표 좌표는 coord, geometry 후보의 대표 좌표는 bbox와 실제 교차한 부분 위의 점이다.
# 따라서 centroid가 bbox 밖인 route/area도 count와 지도 마커에 빠지지 않으며 반환
# marker는 bbox 내부에 있다. ``ST_Transform``은 술어에 넣지 않는다(ADR-012).
#
# #1455 — 후보 술어는 ``_BBOX_PICKED_CTE``와 같은 두 arm(point coord /
# subtype geometry)이지만, 집계에서는 OR + ``feature_id = ANY(ARRAY(...))`` 대신 두
# arm을 UNION ALL로 나눈다. 전국 bbox에서 geometry 후보 배열이 5.8만 개가 되자
# ``= ANY``가 행마다 배열을 선형 탐색해(5.8만×5.8만) route/area 집계가 15~30 s 걸렸다.
# 두 arm은 서로소다 — point arm은 route/area kind를 배제하고, subtype 행은
# ``(feature_id, kind)`` FK로 route/area만 가리킨다. geometry 대표점은 subtype 표의
# geometry로 계산한다(조립 view의 COALESCE geom 산출식을 쓰지 않는다). geometry가
# bbox 안에 완전히 들어 있으면 교차 = 원
# geometry이므로 비싼 ST_Intersection을 건너뛴다. 포함 판정은 좌표에서 다시 계산한
# double 범위(ST_XMin 등 — box3d 변환은 좌표로 계산한다)를 bbox와 비교한다. ``@``는
# float4로 바깥 반올림된 캐시 bbox라 bbox를 아주 조금 벗어난 geometry도 포함으로 보고
# 대표점이 bbox 밖에 찍힐 수 있고, ``ST_CoveredBy``는 같은 판정에 GEOS relate를 불러
# 전국 5.4만 건에서 0.4 s를 더 썼다(prod 실측). 요청 kind에 route/area가 없으면
# geometry arm 자체를 싣지 않고, 한쪽만 있으면 다른 subtype 표는 kind 가드로 건너뛴다.
#
# T-READ-10 — route geometry의 포함 판정 범위와 대표점은 요청마다 계산하지 않는다.
# ``feature_route_geometries``의 STORED 생성 컬럼(alembic 454: ``geom_xmin``…``geom_ymax`` =
# ``ST_XMin(geom)``…, ``marker_point`` = ``ST_PointOnSurface(geom)``)이 종전 식과 같은 값을
# 들고 있다. 그래서 bbox 안에 완전히 든 route는 geometry를 풀지 않는다 — 포함이면 교차가
# 자명하므로(비어 있지 않은 geometry의 모든 점이 범위 안이고, 범위가 bbox 안이다)
# ``ST_Intersects``도 건너뛴다. 빈 geometry는 범위가 NULL이라 포함이 아니고, 종전처럼
# ``ST_Intersects``(거짓)로 간다. bbox를 가로지르는 route만 종전 식(교차·교차 부분 위의 점)을
# 계산한다. area는 생성 컬럼이 없다(prod 422행 — 요청 때 계산해도 작고, area 행은 큐레이션
# 입력 해시가 ``to_jsonb``로 통째 읽어 열을 더하면 해시가 바뀐다). area 갈래는 같은 식을
# 그 자리에서 계산해 같은 열 모양으로 낸다. 결과(개수·대표점)는 종전 SQL과 같다 —
# ``tests/integration/test_cluster_rollup_equivalence.py``가 종전 SQL 사본과 비교한다.
#
# T-READ-10 후속(2026-11-19, 소유자가 사전 집계 제외 T-101을 풀었다) — 집계는 좁은 표
# ``feature.feature_cluster_points``(alembic 455)를 읽는다. Feature 하나에 한 행, 집계가 쓰는 열만
# 있다(kind·category·지역 코드·coord·공개 3축 곱 ``public``, route/area 대표점·정확 범위).
# DB trigger가
# ``features``·route/area geometry 쓰기와 **같은 transaction에서** 맞춘다(지연 없음). 그래서
# ① 넓은 ``features`` heap 대신 좁은 표를 훑고
# ② route/area마다 ``features``를 PK로 찾던 조인이 없다.
#
# 모양은 병렬 집계가 가능하게 셋으로 나눈다. 공개 notice 감산 fragment
# (``_PUBLIC_ACTIVE_NOTICE_FILTER_SQL``)는 행마다 상관 subquery라 그 술어를 가진 scan은 parallel
# worker로 내려가지 못한다. fragment의 두 조건은 모두 ``kind <> 'notice' OR …``라 notice가 아닌
# 행에서는 항상 참이다. (1) notice가 아닌 point + bbox 안에 완전히 든 route/area — 좁은 표에서
# ``Gather → Partial HashAggregate``. (2) bbox를 가로지르는 route/area — 실제 geometry로 교차·교차
# 부분 위의 점을 계산한다(MATERIALIZED, 한 번씩). (3) notice point — 좁은 표의 notice
# 색인(483)으로 찾고, 공개 view와 fragment로 거른다. 좌표 있는 공개 notice는 보통 0건이라 색인이
# 비어 있다. 종전에는 ``features``의 좌표 색인과 kind 색인을 전국만큼 읽고 0행을 냈다.
# 각 몫을 지역별 (개수, 좌표 있는 개수, 경도 합, 위도 합)으로 묶어 합친다. 후보 집합은 종전과 같고
# (notice/route/area/그 밖이 서로소, 공개 3축 곱 = 공개 view 술어), 평균은 float 합의 순서만 다르다.
# point 후보의 ``coord && bbox``는 종전과 같은 연산자다(float4 bbox 판정을 바꾸지 않는다).
# n150 합성 42만 행(번갈아 잰 p50)은 journal 2026-11-19 T-READ-10 후속 절.
def _geometry_inside_bbox_sql(alias: str) -> str:
    """``alias``의 정확 범위 열(``geom_xmin``…)이 요청 bbox 안에 있는가(T-READ-10)."""
    if not alias.isidentifier():
        raise ValueError("alias must be a SQL identifier")
    return f"""{alias}.geom_xmin >= CAST(:min_lon AS double precision)
          AND {alias}.geom_xmax <= CAST(:max_lon AS double precision)
          AND {alias}.geom_ymin >= CAST(:min_lat AS double precision)
          AND {alias}.geom_ymax <= CAST(:max_lat AS double precision)"""


def _cluster_bbox_sql(code_col: str, *, include_geometry_arm: bool = True) -> str:
    env = _bbox_envelope_sql()
    bounds_box = "cluster_point.geom_bounds"
    inside = _geometry_inside_bbox_sql("cluster_point")
    point_rows = f"""
    SELECT
        cluster_point.{code_col} AS cluster_key,
        cluster_point.feature_id,
        x_extension.ST_X(cluster_point.coord) AS lon,
        x_extension.ST_Y(cluster_point.coord) AS lat
    FROM {_PUBLIC_CLUSTER_POINTS} AS cluster_point
    WHERE cluster_point.public
      AND cluster_point.kind NOT IN ('route', 'area', 'notice')
      AND cluster_point.{code_col} IS NOT NULL
      AND cluster_point.coord IS NOT NULL
      AND cluster_point.coord OPERATOR(x_extension.&&) {env}
{_bbox_attribute_filter_sql("cluster_point", attributes=False)}"""
    notice_rows = f"""
  SELECT
      f.{code_col},
      any_value(f.feature_id),
      count(*),
      count(*),
      sum(x_extension.ST_X(f.coord)),
      sum(x_extension.ST_Y(f.coord))
  FROM feature.feature_cluster_points AS notice_point
  JOIN feature.public_features AS f ON f.feature_id = notice_point.feature_id
  WHERE notice_point.public
    AND notice_point.kind = 'notice'
    AND f.kind = 'notice'
    AND {_kind_selectable_sql("notice")}
    AND notice_point.coord IS NOT NULL
    AND notice_point.coord OPERATOR(x_extension.&&) {env}
    AND f.{code_col} IS NOT NULL
{_bbox_attribute_filter_sql("f")}{_PUBLIC_ACTIVE_NOTICE_FILTER_SQL}
  GROUP BY f.{code_col}"""
    final = """
, grouped AS (
SELECT
    cluster_key,
    any_value(member_id) AS member_id,
    CAST(sum(n) AS bigint) AS feature_count,
    sum(sum_lon) / CAST(NULLIF(sum(n_coord), 0) AS double precision) AS lon,
    sum(sum_lat) / CAST(NULLIF(sum(n_coord), 0) AS double precision) AS lat
FROM arm_totals
GROUP BY cluster_key
ORDER BY feature_count DESC, cluster_key
LIMIT :limit
)
SELECT g.*,
    CASE WHEN g.feature_count = 1 THEN (
        SELECT jsonb_build_object(
            'feature_id', s.feature_id, 'feature_uuid', s.feature_id,
            'name', s.name, 'kind', s.kind, 'category', s.category,
            'lon', g.lon, 'lat', g.lat, 'marker_icon', s.marker_icon,
            'marker_color', s.marker_color
        )
        FROM feature.public_features AS s WHERE s.feature_id = g.member_id
    ) END AS singleton
FROM grouped AS g
ORDER BY g.feature_count DESC, g.cluster_key
"""
    repeats = f"{attribute_features_cte_sql()},\n{_video_repeats_ctes_sql(code_col)}"
    # 갈래 안이 아니라 합친 뒤에 건다. 안에 두면 배열을 만드는 InitPlan이 그 갈래에 붙어 갈래가
    # parallel worker로 내려가지 못한다. 겹치는 id는 장소뿐이라 route/area에는 영향이 없다.
    # 장소 속성도 같은 까닭으로 합친 뒤에 거른다.
    member_filter = f"""{_not_video_repeat_sql("feature_id")}
    AND {place_attribute_filter_sql("parallel_safe_rows")}"""
    if not include_geometry_arm:
        return f"""
WITH {repeats},
arm_totals AS (
  SELECT cluster_key, any_value(feature_id) AS member_id,
         count(*) AS n, count(lon) AS n_coord, sum(lon) AS sum_lon, sum(lat) AS sum_lat
  FROM ({point_rows}
  ) AS parallel_safe_rows
  WHERE {member_filter}
  GROUP BY cluster_key
  UNION ALL{notice_rows}
)""" + final
    # 넓이가 없는 화면(점이나 선)은 교차 부분이 빈 geometry로 나와 대표점이 없다. 화면 자체가 점이나
    # 선이므로 그 위에서 geometry에 닿는 점을 쓴다.
    flat_view = """x_extension.ST_SetSRID(x_extension.ST_MakeLine(
            x_extension.ST_MakePoint(
              CAST(:min_lon AS double precision), CAST(:min_lat AS double precision)),
            x_extension.ST_MakePoint(
              CAST(:max_lon AS double precision), CAST(:max_lat AS double precision))
          ), 4326)"""
    geometry_filter = f"""
      AND cluster_point.public
      AND cluster_point.kind IN ('route', 'area')
      AND cluster_point.{code_col} IS NOT NULL
      AND {bounds_box} OPERATOR(x_extension.&&) {env}"""
    return f"""
WITH {repeats},
clipped AS MATERIALIZED (
  SELECT
      cluster_point.{code_col} AS cluster_key,
        cluster_point.feature_id,
      CASE WHEN CAST(:min_lon AS double precision) < CAST(:max_lon AS double precision)
             AND CAST(:min_lat AS double precision) < CAST(:max_lat AS double precision)
        THEN x_extension.ST_PointOnSurface(
          x_extension.ST_Intersection(COALESCE(clip_route.geom, clip_area.geom), {env})
        )
        ELSE x_extension.ST_ClosestPoint(
          {flat_view}, COALESCE(clip_route.geom, clip_area.geom)
        )
      END AS marker_coord
  FROM feature.feature_cluster_points AS cluster_point
  LEFT JOIN feature.feature_route_geometries AS clip_route
    ON cluster_point.kind = 'route' AND clip_route.feature_id = cluster_point.feature_id
  LEFT JOIN feature.feature_areas AS clip_area
    ON cluster_point.kind = 'area' AND clip_area.feature_id = cluster_point.feature_id
  WHERE TRUE{geometry_filter}
    AND NOT ({inside})
    AND x_extension.ST_Intersects(COALESCE(clip_route.geom, clip_area.geom), {env})
{_bbox_attribute_filter_sql("cluster_point")}
),
arm_totals AS (
  SELECT cluster_key, any_value(feature_id) AS member_id,
         count(*) AS n, count(lon) AS n_coord, sum(lon) AS sum_lon, sum(lat) AS sum_lat
  FROM ({point_rows}
    UNION ALL
    SELECT
        cluster_point.{code_col},
        cluster_point.feature_id,
        x_extension.ST_X(cluster_point.marker_point),
        x_extension.ST_Y(cluster_point.marker_point)
    FROM feature.feature_cluster_points AS cluster_point
    WHERE {inside}{geometry_filter}
{_bbox_attribute_filter_sql("cluster_point", attributes=False)}
  ) AS parallel_safe_rows
  WHERE {member_filter}
  GROUP BY cluster_key
  UNION ALL
  SELECT
      cluster_key,
      any_value(feature_id),
      count(*),
      count(x_extension.ST_X(marker_coord)),
      sum(x_extension.ST_X(marker_coord)),
      sum(x_extension.ST_Y(marker_coord))
  FROM clipped
  WHERE marker_coord IS NOT NULL
  GROUP BY cluster_key
  UNION ALL{notice_rows}
)""" + final


# cluster_unit → 행정코드 컬럼 (allowlist).
_CLUSTER_CODE_COL: Final[dict[str, str]] = {
    "sido": "sido_code",
    "sigungu": "sigungu_code",
    "eupmyeondong": "legal_dong_code",
}
_CLUSTER_BBOX_SQL_BY_UNIT: Final[dict[str, str]] = {
    unit: _cluster_bbox_sql(col) for unit, col in _CLUSTER_CODE_COL.items()
}
# 요청 kind에 route/area가 없을 때 쓰는 point-only 변형(#1455). geometry arm이 없을
# 뿐 point arm은 위 SQL과 글자까지 같다 — kind 필터가 geometry 후보를 어차피 전부
# 걸러내므로 결과 집합이 같다.
_CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT: Final[dict[str, str]] = {
    unit: _cluster_bbox_sql(col, include_geometry_arm=False)
    for unit, col in _CLUSTER_CODE_COL.items()
}
_GEOMETRY_FEATURE_KINDS: Final[frozenset[str]] = frozenset({"route", "area"})


def _effective_kinds(
    legacy_kinds: Sequence[str] | None,
    feature_match: FeatureMatch | None,
) -> Sequence[str] | frozenset[str] | None:
    """요청이 고른 kind. 옛 ``kinds``가 있으면 그것, 없으면 ``match`` 선택자의 kind 집합이다.

    ``None``은 제한 없음이다. ``exclude``는 넓히지 않는다(ADR-134 §3.5).
    """
    if legacy_kinds is None and feature_match is not None:
        return feature_match.effective_kinds
    return legacy_kinds


def _cluster_needs_geometry_arm(
    legacy_kinds: Sequence[str] | None,
    feature_match: FeatureMatch | None,
) -> bool:
    """cluster SQL에 geometry 갈래를 실을지(#1455): kind 제한이 없거나 route·area를 고를 때."""
    effective = _effective_kinds(legacy_kinds, feature_match)
    return effective is None or not _GEOMETRY_FEATURE_KINDS.isdisjoint(effective)

# T-READ-10 — 집계는 bbox 안 후보 행(전국이면 약 40만)을 행정코드로 묶어 20개 안팎의 묶음을
# 낸다. planner는 그 묶기를 "40만 행 정렬 → GroupAggregate"로 고른다 — 정렬 비용 추정이 text
# 비교를 실제(libc 정렬, prod ``en_US.utf8``)보다 훨씬 싸게 보기 때문이다. n150 실측(합성
# 42만 행, 반복을 교차해 잰 p50): 전국 point-only 397 → 250 ms, 전 kind 815 → 705 ms,
# 읍면동(서울 zoom 12) 90 → 64 ms. 그래서 이 문장 동안만 ``enable_sort``를 꺼 HashAggregate를
# 고르게 한다. 결과는 바뀌지 않는다(계획만 바뀐다 — 개수는 같고 평균 좌표는 float 합의
# 순서만큼, 1e-12도 안팎에서 달라질 수 있다. 종전에도 계획이 바뀌면 그랬다). 맨 끝 묶음
# 정렬(20행 남짓)은 대안이 없으므로 그대로 정렬한다. ``set_config(..., true)``라 transaction
# 안에서만 살고, 집계가 끝나면 직전 값으로 되돌린다(같은 transaction의 다음 문장에 새지
# 않게). 집계가 실패하면 되돌리지 않는다 — 그 transaction은 abort됐고 rollback(또는 그 뒤에 잡은
# savepoint로의 rollback)이 설정도 되돌린다. ``finally``에서 되돌리면 abort된 transaction에서 실패해
# 원래 오류를 가린다. 설정을 집계 문장 안(CTE의 ``set_config``)에 넣는 방법은 듣지 않는다 — 계획은
# 실행 전에 세워진다. harness(``scripts/perf_tier2_release_harness.py``)·tier-1 perf gate도 같은
# 문장을 앞에 둔다.
#
# T-READ-12 — 같은 문장에서 ``plan_cache_mode``도 ``force_custom_plan``으로 둔다. asyncpg는 이
# 집계를 연결마다 prepared statement로 재사용하는데, ``plan_cache_mode=auto``면 6번째 실행부터
# generic plan(파라미터 값을 모르는 계획)을 고려한다. 전국 bbox(zoom 7 sido)에서 generic plan은
# bbox 선택도를 기본값으로 보고(rows=1) ``idx_feature_cluster_points_coord_gist`` 직렬 GiST
# scan을 고르는데, 실제로는 거의 전 행이 걸려 custom plan(Parallel Seq Scan + HashAggregate,
# 147–191 ms)보다 4–5배 느렸다(685–902 ms, prod 2026-11-21 실측 — 정상상태 ~630 ms, 꼬리 1–4 s,
# read_timeout 503). 매 실행 다시 계획하는 비용은 약 7 ms다. ``enable_sort``와 똑같이 transaction
# 안에서만 살고 집계 뒤 직전 값으로 되돌린다. harness·tier-1 gate는 이 상수를 그대로 import해
# 앞에 두므로 같은 설정을 탄다 — 다만 그 둘은 매번 ``EXPLAIN``으로 계획하므로(파라미터 값을 아는
# 계획) generic 전환을 애초에 볼 수 없다. 그 전환은 같은 연결의 반복 요청으로만 드러난다
# (``scripts/read_path_probe.py``의 warm-up이 그 상태를 만든다).
_CLUSTER_HASH_AGGREGATE_ON_SQL: Final[str] = (
    "SELECT current_setting('enable_sort') AS prior_enable_sort, "
    "current_setting('plan_cache_mode') AS prior_plan_cache_mode, "
    "set_config('enable_sort', 'off', true), "
    "set_config('plan_cache_mode', 'force_custom_plan', true)"
)
#: 목록 조회용. 정렬은 그대로 두고 ``plan_cache_mode``만 바꾼다. generic plan은 화면 크기도 어느
#: 갈래가 꺼졌는지도 모른다.
_BBOX_CUSTOM_PLAN_ON_SQL: Final[str] = (
    "SELECT current_setting('enable_sort') AS prior_enable_sort, "
    "current_setting('plan_cache_mode') AS prior_plan_cache_mode, "
    "set_config('plan_cache_mode', 'force_custom_plan', true)"
)
_CLUSTER_HASH_AGGREGATE_OFF_SQL: Final[str] = (
    "SELECT set_config('enable_sort', CAST(:prior_enable_sort AS text), true), "
    "set_config('plan_cache_mode', CAST(:prior_plan_cache_mode AS text), true)"
)


def bbox_arm_binds(
    kinds: Sequence[str] | None = None, feature_match: FeatureMatch | None = None
) -> dict[str, bool]:
    """목록 SQL의 ``:pick_*``. 요청한 kind가 들어갈 수 없는 갈래를 끈다."""
    effective = _effective_kinds(kinds, feature_match)
    chosen = None if effective is None else set(effective)
    return {
        "pick_points": chosen is None or not chosen <= {*_GEOMETRY_FEATURE_KINDS, "notice"},
        "pick_notices": chosen is None or "notice" in chosen,
        "pick_geometries": chosen is None or not _GEOMETRY_FEATURE_KINDS.isdisjoint(chosen),
    }


@asynccontextmanager
async def _plan_settings(session: AsyncSession, plan_sql: str | None) -> AsyncIterator[None]:
    """안에서 부르는 조회 동안만 계획 설정을 켠다. ``None``이면 아무것도 바꾸지 않는다.

    설정은 transaction 안에서만 산다. 실패하면 되돌리지 않는 까닭은
    ``_CLUSTER_HASH_AGGREGATE_ON_SQL`` 위 주석.
    """
    if plan_sql is None:
        yield
        return
    prior = (await session.execute(text(plan_sql))).one()
    yield
    await session.execute(
        text(_CLUSTER_HASH_AGGREGATE_OFF_SQL),
        {
            "prior_enable_sort": prior.prior_enable_sort,
            "prior_plan_cache_mode": prior.prior_plan_cache_mode,
        },
    )


async def _bbox_rows(
    session: AsyncSession, sql: str, params: dict[str, Any], *, plan_sql: str
) -> list[dict[str, Any]]:
    """bbox 목록·묶음 조회 한 번. 계획 설정을 켜고 조회한 뒤 되돌린다."""
    async with _plan_settings(session, plan_sql):
        result = await session.execute(text(sql), params)
        return [dict(row) for row in result.mappings().all()]


async def cluster_features_in_bbox(
    session: AsyncSession,
    *,
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    cluster_unit: str,
    kinds: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    providers: Sequence[str] | None = None,
    limit: int = 2000,
    attributes: Sequence[str] | None = None,
    feature_match: FeatureMatch | None = None,
) -> list[dict[str, Any]]:
    """bbox 내 feature를 행정구역(``cluster_unit``) 단위로 rollup한다 (T-213c).

    ``cluster_unit`` ∈ {sido, sigungu, eupmyeondong} → 각 region code별
    ``{cluster_key, feature_count, lon, lat}``(lon/lat=region 내 feature 평균 좌표).
    point/legacy coord와 route/area geometry의 exact 후보 술어는 items 조회와 같다.
    geometry 후보의 대표 마커는 bbox 교차 부분 위의 점을 사용하되, cluster 귀속은
    geometry가 걸친 공간이 아니라 저장된 canonical 행정코드 하나로 결정한다. 따라서
    경계를 가로지르는 feature도 선택 단위에서 정확히 한 번만 집계된다. region code가
    없는 feature는 rollup할 수 없어 제외된다(주소 미보강 등).

    ``feature_match``(ADR-134)는 items(``features_in_bbox``)와 같은 선택자 조각으로 걸린다.
    geometry 갈래는 **실효 kind**(옛 ``kinds``가 있으면 그것, 없으면 ``match`` 선택자의 kind
    집합)가 제한 없음이거나 route·area를 포함할 때만 싣는다 — ``exclude``는 실효 kind를
    넓히지 않는다.
    """
    if cluster_unit not in _CLUSTER_BBOX_SQL_BY_UNIT:
        raise ValueError("cluster_unit must be one of sido, sigungu, eupmyeondong")
    if min_lon > max_lon or min_lat > max_lat:
        raise ValueError("invalid bbox")
    normalized_kinds = _normalized_filter(kinds)
    sql_by_unit = (
        _CLUSTER_BBOX_SQL_BY_UNIT
        if _cluster_needs_geometry_arm(normalized_kinds, feature_match)
        else _CLUSTER_BBOX_POINT_ONLY_SQL_BY_UNIT
    )
    rows = await _bbox_rows(
        session,
        sql_by_unit[cluster_unit],
        {
            "min_lon": min_lon,
            "min_lat": min_lat,
            "max_lon": max_lon,
            "max_lat": max_lat,
            "kinds": normalized_kinds,
            "categories": _normalized_filter(categories),
            "providers": _normalized_filter(providers),
            "attributes": _normalized_attributes(attributes),
            **feature_match_binds(feature_match),
            "limit": limit,
        },
        plan_sql=_CLUSTER_HASH_AGGREGATE_ON_SQL,
    )
    return [
        {
            "cluster_key": str(row["cluster_key"]),
            "feature_count": int(row["feature_count"]),
            **({"singleton": row["singleton"]} if row.get("singleton") else {}),
            "lon": float(row["lon"]),
            "lat": float(row["lat"]),
        }
        for row in rows
    ]


_FEATURE_SEARCH_CTE_SQL: Final[str] = f"""
WITH {attribute_features_cte_sql()},
candidates AS (
    SELECT
        f.feature_id,
        CAST(f.feature_uuid AS text) AS feature_uuid,
        f.kind,
        f.name,
        f.category,
        x_extension.ST_X(f.coord) AS lon,
        x_extension.ST_Y(f.coord) AS lat,
        f.marker_icon,
        f.marker_color,
        CASE
            WHEN CAST(:q AS text) IS NULL THEN NULL
            ELSE x_extension.similarity(f.name, CAST(:q AS text))
        END AS score
    FROM feature.public_features AS f
    WHERE (
        CAST(:q AS text) IS NULL
        OR f.name OPERATOR(x_extension.%) CAST(:q AS text)
      )
      AND (
        CAST(:bbox_enabled AS boolean) IS FALSE
        OR (
          f.coord IS NOT NULL
          AND f.coord OPERATOR(x_extension.&&) x_extension.ST_MakeEnvelope(
            CAST(:min_lon AS double precision),
            CAST(:min_lat AS double precision),
            CAST(:max_lon AS double precision),
            CAST(:max_lat AS double precision),
            4326
          )
        )
      )
      AND (CAST(:kinds AS text[]) IS NULL OR f.kind = ANY(CAST(:kinds AS text[])))
      AND (
        CAST(:categories AS text[]) IS NULL
        OR f.category = ANY(CAST(:categories AS text[]))
      )
      AND {place_attribute_filter_sql("f")}
{_discovery_filter_sql("f")}{_PUBLIC_ACTIVE_NOTICE_FILTER_SQL}
)
"""

#: 검색 순위(``rank``)의 자리. 큰 자리가 먼저 갈린다 — (지역 검색만) 지역 일치 → 일치 단계 →
#: bbox 안 → 목적지 이름 일치 → 분류 그룹 → 이름 일치 → 분류 구체성 → 검색 인지도(P6). 같은
#: ``rank`` 안에서는 trigram ``score`` 내림차순, ``feature_id`` 오름차순이다. 각 자리 값은 한 자리
#: 수다(``_SEARCH_RANK_DIGIT_MAX``).
#:
#: **검색 인지도**(2026-11-11 P6, ``infra.search_prominence_repo``): 다른 자리가 모두 같을 때
#: 유사도보다 먼저 가른다 — 여러 원천이 싣고 국가유산·TourAPI가 소개한 곳이 앞, MOIS 인허가
#: 대장에만 있는 곳이 뒤다. 자리 값은 ``SEARCH_PROMINENCE_MAX - 인지도``다(높을수록 앞).
#:
#: **목적지 이름 일치**(ADR-120, #1459 §2): 이름이 검색어와 같고 분류가 목적지 그룹
#: (``SEARCH_DESTINATION_GROUP_MAX`` 이하 — 관광·숙박·역·휴게소·공항·여객선터미널)이면 분류 그룹보다
#: 앞이다. "양양국제공항"을 찾으면 이름이 정확히 같은 공항이 이름에 검색어를 품기만 한 관광지
#: "설해원(양양국제공항)"보다, "서울역"을 찾으면 역이 "서울역사박물관"보다 앞이다. 식음·주차처럼
#: 목적지가 아닌 분류의 이름 일치는 종전대로 그룹 **뒤**에서만 가른다 — "하회마을"이라는 서울
#: 음식점이 이름에 "하회마을"을 품은 관광지보다 앞서지 않는다(436의 결정 그대로).
_SEARCH_RANK_MATCH_WEIGHT: Final[int] = 10_000_000
_SEARCH_RANK_BBOX_WEIGHT: Final[int] = 1_000_000
_SEARCH_RANK_DESTINATION_EXACT_WEIGHT: Final[int] = 100_000
_SEARCH_RANK_GROUP_WEIGHT: Final[int] = 10_000
_SEARCH_RANK_EXACT_WEIGHT: Final[int] = 1_000
_SEARCH_RANK_SPECIFICITY_WEIGHT: Final[int] = 100
#: 이름 전체 일치(0) vs tail·끝 한글 괄호 일치(1) — 인지도가 유사도보다 먼저 가르게 되며 유사도가
#: 대신 가르던 순서("광안리" > "아크앤북 광안리")를 자리로 고정한다(2026-11-12 평가).
_SEARCH_RANK_FULLNESS_WEIGHT: Final[int] = 10
_SEARCH_RANK_PROMINENCE_WEIGHT: Final[int] = 1
_SEARCH_RANK_DIGIT_MAX: Final[int] = 9
if SEARCH_PROMINENCE_MAX > _SEARCH_RANK_DIGIT_MAX:  # pragma: no cover — 상수 검사
    raise RuntimeError("search prominence must fit one rank digit")
#: 지역 자리를 뺀 순위의 가장 큰 값(유사도만·bbox 밖·목적지 불일치·가장 큰 그룹·불일치·Tier 1만·
#: 인지도 0).
_SEARCH_RANK_BASE_MAX: Final[int] = (
    2 * _SEARCH_RANK_MATCH_WEIGHT
    + _SEARCH_RANK_BBOX_WEIGHT
    + _SEARCH_RANK_DESTINATION_EXACT_WEIGHT
    + _SEARCH_RANK_DIGIT_MAX * _SEARCH_RANK_GROUP_WEIGHT
    + _SEARCH_RANK_EXACT_WEIGHT
    + _SEARCH_RANK_SPECIFICITY_WEIGHT
    + _SEARCH_RANK_FULLNESS_WEIGHT
    + SEARCH_PROMINENCE_MAX * _SEARCH_RANK_PROMINENCE_WEIGHT
)
#: 지역 일치 자리(#1459 §7). 검색어에서 지역 토큰을 떼어 낸 지역 검색("강릉 호텔")에서만 쓴다 —
#: 그 지역(시군구 코드)에 있고 나머지 검색어("호텔")를 이름에 품거나 그 분류인 행이 0, 아니면 1.
#: 나머지 자리 전부보다 커야 한다(아래 검사). 별칭이 가리키는 이름은 지역과 무관하게 0이다.
_SEARCH_RANK_REGION_WEIGHT: Final[int] = 10 * _SEARCH_RANK_MATCH_WEIGHT
if _SEARCH_RANK_REGION_WEIGHT <= _SEARCH_RANK_BASE_MAX:  # pragma: no cover — 상수 검사
    raise RuntimeError("search region weight must exceed every other rank digit")
#: 지역 자리 예외 — 목적지 이름 일치(``destination_exact``, ADR-120) 행은 지역 밖이어도 지역
#: 일치와 같은 자리다. "김포 공항"의 김포공항(서울 강서구)·"서울 대공원"의 서울대공원(과천)처럼
#: 지역 이름이 이름의 일부인 목적지를 살린다. 식음은 예외가 아니다 — "춘천 닭갈비"·"대구 막창"은
#: 이름이 같은 서울 식당보다 그 지역이다.
#: 순위가 가질 수 있는 가장 큰 값(지역 밖 + 지역을 뺀 최댓값). cursor 검증 상한.
_SEARCH_RANK_MAX: Final[int] = _SEARCH_RANK_REGION_WEIGHT + _SEARCH_RANK_BASE_MAX

#: 검색 비교 키에서 지우는 공백 — Python ``str.isspace()``가 참인 문자 전부(유니코드 고정 집합).
#: ``search_alias_key``와 검색 SQL의 ``translate``가 **같은 집합**을 쓴다. PostgreSQL ``\s``는
#: locale마다 다르고 NBSP(U+00A0)·U+202F 등을 빼므로 쓰지 않는다. migration 436의 별칭 키
#: CHECK도 같은 집합이다(``tests/unit/test_infra_feature_repo.py``가 셋을 대조한다).
SEARCH_WHITESPACE_CODEPOINTS: Final[tuple[int, ...]] = (
    0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x1C, 0x1D, 0x1E, 0x1F, 0x20, 0x85, 0xA0, 0x1680,
    0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200A,
    0x2028, 0x2029, 0x202F, 0x205F, 0x3000,
)  # fmt: skip
_SEARCH_WHITESPACE: Final[frozenset[str]] = frozenset(map(chr, SEARCH_WHITESPACE_CODEPOINTS))
_SEARCH_WHITESPACE_SQL: Final[str] = (
    "(" + " || ".join(f"chr({codepoint})" for codepoint in SEARCH_WHITESPACE_CODEPOINTS) + ")"
)


def _trusted_sql_identifier(column: str) -> str:
    if not column.replace("_", "").replace(".", "").isalnum():
        raise ValueError("column must be a trusted SQL identifier")
    return column


def _search_category_group_sql(column: str) -> str:
    """분류 체계 표(접두 예외, 긴 것 먼저 → Tier 1)에서 유도한 분류 그룹 ``CASE``.

    코드를 SQL에 따로 박지 않는다 — ``PLACE_CATEGORY_SEARCH_GROUP_PREFIX_OVERRIDES``·
    ``…_BY_TIER1``이 정본이다. 키는 숫자(짝수 자리), 값은 한 자리 정수라 이어 붙여도 SQL 주입
    자리가 없다(아래 검사가 강제한다).
    """
    column = _trusted_sql_identifier(column)

    def _group(value: int) -> int:
        if not 0 <= value <= _SEARCH_RANK_DIGIT_MAX:
            raise ValueError(f"search group must be a single digit: {value!r}")
        return value

    whens: list[str] = []
    overrides = sorted(
        PLACE_CATEGORY_SEARCH_GROUP_PREFIX_OVERRIDES.items(),
        key=lambda item: (-len(item[0]), item[0]),
    )
    for prefix, group in overrides:
        if not (prefix.isdigit() and len(prefix) in (4, 6, 8)):
            raise ValueError(f"category prefix must be 4, 6 or 8 digits: {prefix!r}")
        whens.append(f"WHEN left({column}, {len(prefix)}) = '{prefix}' THEN {_group(group)}")
    for tier1, group in sorted(PLACE_CATEGORY_SEARCH_GROUP_BY_TIER1.items()):
        if not (len(tier1) == 2 and tier1.isdigit()):
            raise ValueError(f"tier1 code must be two digits: {tier1!r}")
        whens.append(f"WHEN left({column}, 2) = '{tier1}' THEN {_group(group)}")
    fallback = _group(PLACE_CATEGORY_SEARCH_GROUP_FALLBACK)
    return f"(CASE {' '.join(whens)} ELSE {fallback} END)"


def _search_destination_exact_group_sql(category: str) -> str:
    """``destination_exact_search_group``의 SQL 짝 — ``ranked``를 읽는 ``candidates`` CTE에서 쓴다.

    목적지 이름 일치(``destination_exact``)이고 분류가 고유 이름 목적지(접두 예외 표 — 역·휴게소·
    공항·여객선터미널·전통시장)면 ``SEARCH_NAMED_DESTINATION_EXACT_GROUP``(관광과 같은 0), 아니면
    ``search_group`` 그대로다. 같은 이름의 Tier 1만 있는 관광 행(``01000000``)과는 분류 구체성
    자리가 가른다 — "서울역"·"자갈치시장"은 역·시장 자체가 먼저다(2026-11-10 운영 점검).
    """
    category = _trusted_sql_identifier(category)
    group = SEARCH_NAMED_DESTINATION_EXACT_GROUP
    if type(group) is not int or not 0 <= group <= _SEARCH_RANK_DIGIT_MAX:
        raise ValueError(f"named destination exact group must be a single digit: {group!r}")
    conditions: list[str] = []
    for prefix in sorted(PLACE_CATEGORY_SEARCH_GROUP_PREFIX_OVERRIDES):
        if not (prefix.isdigit() and len(prefix) in (4, 6, 8)):
            raise ValueError(f"category prefix must be 4, 6 or 8 digits: {prefix!r}")
        conditions.append(f"left({category}, {len(prefix)}) = '{prefix}'")
    named = " OR ".join(conditions) if conditions else "FALSE"
    return f"(CASE WHEN destination_exact AND ({named}) THEN {group} ELSE search_group END)"


def _search_effective_group_sql(group: str, category: str, compact_name: str) -> str:
    """``search_effective_group``의 SQL 짝 — 관광·미분류 행의 이름 끝말이 그룹을 정한다(검색 전용).

    ``group``은 저장 분류의 그룹(``_search_category_group_sql``), ``compact_name``은 공백을 지운
    소문자 보이는 이름이다. 끝말 정규식은 ``SEARCH_NAME_SUFFIX_PATTERNS``에서 그대로 온다(작은
    그룹 번호 먼저). 저장 분류는 바꾸지 않는다.
    """
    group = _trusted_sql_identifier(group)
    category = _trusted_sql_identifier(category)
    compact_name = _trusted_sql_identifier(compact_name)
    whens: list[str] = []
    for value in sorted(SEARCH_NAME_SUFFIX_PATTERNS):
        pattern = SEARCH_NAME_SUFFIX_PATTERNS[value]
        if not 0 <= value <= _SEARCH_RANK_DIGIT_MAX:
            raise ValueError(f"search group must be a single digit: {value!r}")
        if "'" in pattern or "\\" in pattern or ":" in pattern:
            raise ValueError(f"search name suffix pattern is not SQL-literal safe: {pattern!r}")
        whens.append(f"WHEN {compact_name} ~ '{pattern}' THEN {value}")
    tiers = sorted(SEARCH_NAME_SUFFIX_TIER1_CODES)
    if not all(len(tier) == 2 and tier.isdigit() for tier in tiers):
        raise ValueError(f"tier1 codes must be two digits: {tiers!r}")
    tier_list = ", ".join(f"'{tier}'" for tier in tiers)
    return (
        f"(CASE WHEN left({category}, 2) IN ({tier_list}) THEN"
        f" (CASE {' '.join(whens)} ELSE {group} END) ELSE {group} END)"
    )


def _search_destination_group_max() -> int:
    """목적지 그룹 상한(``SEARCH_DESTINATION_GROUP_MAX``) — SQL에 박는 한 자리 정수."""
    value = SEARCH_DESTINATION_GROUP_MAX
    if type(value) is not int or not 0 <= value <= _SEARCH_RANK_DIGIT_MAX:
        raise ValueError(f"destination group max must be a single digit: {value!r}")
    return value


def _search_display_name_sql(name: str, category: str) -> str:
    """``public_feature_display_name``의 SQL 짝 — 주차장인데 이름에 "주차"가 없으면 덧붙인다.

    검색의 포함·일치 단계가 **보이는 이름**으로 비교하게 한다("도산서원 주차장"을 찾으면 저장
    이름이 "도산서원"인 주차장이 일치한다). 앞뒤 공백 처리는 Python과 다르지만 비교 키는 공백을
    지우므로 결과가 같다.
    """
    name = _trusted_sql_identifier(name)
    category = _trusted_sql_identifier(category)
    for literal in (PARKING_CATEGORY_PREFIX, PARKING_NAME_MARKER, PARKING_DISPLAY_LABEL):
        if "'" in literal or "\\" in literal or ":" in literal:
            raise ValueError(f"display literal is not SQL-safe: {literal!r}")
    return (
        f"(CASE WHEN left({category}, {len(PARKING_CATEGORY_PREFIX)}) = '{PARKING_CATEGORY_PREFIX}'"
        f" AND strpos({name}, '{PARKING_NAME_MARKER}') = 0"
        f" AND translate({name}, {_SEARCH_WHITESPACE_SQL}, '') <> ''"
        f" THEN {name} || ' {PARKING_DISPLAY_LABEL}' ELSE {name} END)"
    )


def _search_compact_sql(expression: str) -> str:
    """``search_alias_key``의 SQL 짝 — NFC, 공백 제거, 소문자, 마지막에 다시 NFC.

    마지막 NFC의 이유: 공백이 갈라 둔 자모("ᄀ ᅡ")는 공백을 지운 뒤에야, 대문자+결합 부호
    ("J" + U+030C)는 소문자로 바꾼 뒤에야 한 글자로 합쳐진다.
    """
    stripped = f"translate(normalize({expression}, NFC), {_SEARCH_WHITESPACE_SQL}, '')"
    return f"normalize(lower({stripped}), NFC)"


def _search_bracket_base_sql(expression: str) -> str:
    """끝 라틴 괄호 앞 한글 이름의 비교 키(없으면 NULL) — :func:`_search_bracket_part`."""
    return _search_bracket_part(expression, 1)


def _search_bracket_latin_sql(expression: str) -> str:
    """끝 괄호 안 라틴 이름의 비교 키(없으면 NULL) — :func:`_search_bracket_part`."""
    return _search_bracket_part(expression, 2)


def _search_bracket_part(expression: str, group: int) -> str:
    """``core.search_name.latin_bracket_name_parts``의 SQL 짝 — 한 group의 비교 키(없으면 NULL).

    group 1은 괄호 앞 한글 이름, 2는 끝 괄호 안 라틴 이름이다. 패턴은 코드 상수라 ``E''`` literal로
    넣는다(역슬래시를 겹쳐 ``standard_conforming_strings``와 무관하게; 작은따옴표·``:``가 없음은
    모듈 로드 때 확인한다). 이름이 닫는 괄호로 끝나지 않으면 정규식을 돌리지 않는다(행마다 비용).
    """
    trimmed = f"btrim({expression}, {_SEARCH_WHITESPACE_SQL})"
    part = (
        f"CASE WHEN right({trimmed}, 1) IN (')', '）') THEN"
        f" (regexp_match({trimmed}, {_LATIN_BRACKET_NAME_SQL_LITERAL}))[{group}] END"
    )
    return _search_compact_sql(part)


if "'" in LATIN_BRACKET_NAME_PATTERN or ":" in LATIN_BRACKET_NAME_PATTERN:
    raise RuntimeError("LATIN_BRACKET_NAME_PATTERN must be a plain SQL literal")
_LATIN_BRACKET_NAME_SQL_LITERAL: Final[str] = (
    "E'" + LATIN_BRACKET_NAME_PATTERN.replace("\\", "\\\\") + "'"
)


def _search_paren_base_sql(expression: str) -> str:
    """끝 괄호 한 쌍(반각·전각, 안의 글자 무관)을 뗀 이름의 비교 키. 괄호로 끝나지 않으면 NULL.

    ``_search_bracket_part``는 라틴 괄호만 본다 — 이 키는 "신륵사(여주)"·"설해원(양양국제공항)"처럼
    한글 괄호도 뗀다. 괄호 앞이 비면 NULL이다(이름 전체가 괄호인 행).
    """
    trimmed = f"btrim({expression}, {_SEARCH_WHITESPACE_SQL})"
    stripped = f"regexp_replace({trimmed}, '{_SEARCH_DEDUP_TRAILING_BRACKET}', '')"
    return (
        f"CASE WHEN right({trimmed}, 1) IN (')', '）') THEN"
        f" nullif({_search_compact_sql(stripped)}, '') END"
    )


def search_bracket_like_pattern(q: str) -> str | None:
    """끝 괄호 이름 후보 팔(``:bracket_like``)의 ``ILIKE`` 패턴 — 검색어를 품는 이름.

    후보는 다른 팔처럼 ``f.name % :q``(이름 **전체**와의 유사도)로 고르므로, 짧은 한글 이름
    뒤에 긴 영문 괄호가 붙으면("롯데호텔 (Lotte Hotel Seoul Myeongdong)") 한글 이름만으로는
    문턱을 못 넘는다. 이 팔은 이름이 검색어를 품고 닫는 괄호로 끝나는 행을 더한다 — trigram
    GIN이 받으므로 공백을 지운 검색어가 3글자 미만이면 ``None``(팔 없음; 조건이 trigram을 못
    만들면 공개 행 전부를 recheck한다).
    """
    stripped = q.strip()
    if len(search_alias_key(stripped)) < _SEARCH_REGION_TRIGRAM_MIN_CHARS:
        return None
    return _like_contains_pattern(stripped)


def _search_tail_sql(expression: str) -> str:
    """앞뒤 공백을 걷은 뒤 첫 공백(``SEARCH_WHITESPACE_CODEPOINTS`` 어느 것이든)까지 뗀 나머지.

    공백이 없으면 전체다. ``translate``의 대상 문자열은 공백 집합과 길이가 같아야 위치가 맞는다
    (``repeat(' ', N)``, N = 집합 크기).
    """
    trimmed = f"btrim({expression}, {_SEARCH_WHITESPACE_SQL})"
    spaces = "repeat(' ', " + str(len(SEARCH_WHITESPACE_CODEPOINTS)) + ")"
    return (
        f"substr({trimmed}, strpos(translate({trimmed}, {_SEARCH_WHITESPACE_SQL}, {spaces}),"
        " ' ') + 1)"
    )


#: 중복 접기 반경(m, 5179 거리). 같은 장소를 여러 원천이 따로 적재한 행(MCST CSV 4종·TourAPI·
#: 표준데이터)의 좌표 차이는 대개 수십~수백 m다(prod 2026-11-11: 이름 같고 약 100 m 안 13,776묶음).
_SEARCH_DEDUP_RADIUS_M: Final[int] = 300
#: 중복 접기 대상 분류(Tier 1) — 관광·식음·숙박·온천·미분류. 편의(05)·교통(06)·의료(07)는 같은
#: 이름의 다른 시설이 가까이 흔하다: 휴게소 상·하행("덕평휴게소(서울방향)"·"(부산방향)", 50~200 m),
#: 같은 이름의 기차역·지하철역, 주차장·주유소(적대 리뷰 2026-11-12).
_SEARCH_DEDUP_TIER1_CODES: Final[tuple[str, ...]] = ("00", "01", "02", "03", "04")
if not all(code.isdigit() and len(code) == 2 for code in _SEARCH_DEDUP_TIER1_CODES):
    raise RuntimeError("dedup tier1 codes must be two digits")
_SEARCH_DEDUP_TIER1_CODES_SQL: Final[str] = ", ".join(
    f"'{code}'" for code in _SEARCH_DEDUP_TIER1_CODES
)
#: 교통 가운데 접는 분류 접두 — 공항(0605)은 이름이 유일한 시설이라 같은 이름 가까이의 다른
#: 시설이 없다. MCST 촬영지가 "김포국제공항"·"인천국제공항"을 관광(01000000)으로 따로 실어
#: 공항 자체보다 앞섰다(2026-11-12 평가). 역(같은 이름 지하철·기차역)·휴게소(상·하행)는 접지 않는다.
_SEARCH_DEDUP_EXTRA_PREFIXES: Final[tuple[str, ...]] = ("0605",)
if not all(p.isdigit() and len(p) == 4 for p in _SEARCH_DEDUP_EXTRA_PREFIXES):
    raise RuntimeError("dedup extra prefixes must be 4-digit category prefixes")
_SEARCH_DEDUP_EXTRA_PREFIXES_SQL: Final[str] = ", ".join(
    f"'{prefix}'" for prefix in _SEARCH_DEDUP_EXTRA_PREFIXES
)
#: 공항 무리 반경(m) — 같은 이름 공항 행에서 이 안의 같은 이름 행을 한 무리로 본다.
_SEARCH_DEDUP_AIRPORT_RADIUS_M: Final[int] = 5_000
#: 접기 키에서 떼는 끝 괄호(반각·전각) — "신륵사(여주)"와 "신륵사"는 같은 키다(거리로 가른다).
_SEARCH_DEDUP_TRAILING_BRACKET: Final[str] = "[(（][^()（）]*[)）]$"
#: 접기 대표에서 뒤로 미는 원천 — MCST 목록(촬영지·반려동물·무장애 …)은 분류를 Tier 1만 주거나
#: 장소 유형과 다른 분류로 싣는다. 같은 장소의 다른 원천 행이 대표다.
_SEARCH_DEDUP_DEMOTED_PROVIDER: Final[str] = "python-mcst-api"
if not _SEARCH_DEDUP_DEMOTED_PROVIDER.replace("-", "").isalnum():  # pragma: no cover
    raise RuntimeError("demoted provider must be a plain SQL literal")
#: 접기 대표 판정(``dedup_ordered``) — 이 행의 primary 원천이
#: ``_SEARCH_DEDUP_DEMOTED_PROVIDER``인가.
#:
#: ``EXISTS (…)``가 아니라 상관 스칼라 부분질의 ``(SELECT true … LIMIT 1) IS NOT NULL``로 쓴다.
#: Postgres는 식 안의 ``EXISTS``를 ``ANY``로 바꿔 hashed SubPlan 대안을 함께 만들고 비용으로
#: 고른다. 통계가 갱신되면 planner가 hashed 쪽으로 뒤집혀 **질의마다 MCST primary 전부로 해시를
#: 지었다**. 무리가 둘 이상인 행만 확인하면 되므로 행 수는 작다 — planner가 MCST 집합을 해시하면
#: 안 된다. ``LIMIT``이 붙은 스칼라 부분질의는 hashed SubPlan이 될 수 없어 행마다
#: ``source_links`` 인덱스로 한 번 찍는다. 결과는 ``EXISTS``와 같다
#: (``tests/integration/test_feature_search_dedup.py``).
_SEARCH_DEDUP_DEMOTED_PRIMARY_SQL: Final[str] = f"""(
                    SELECT true
                    FROM provider_sync.source_links AS sl
                    JOIN provider_sync.source_entities AS se
                      ON se.source_entity_key = sl.source_entity_key
                    JOIN provider_sync.provider_datasets AS pd
                      ON pd.provider_dataset_id = se.provider_dataset_id
                    WHERE sl.feature_id = dedup_sized.feature_id
                      AND sl.source_role = 'primary'
                      AND pd.provider = '{_SEARCH_DEDUP_DEMOTED_PROVIDER}'
                    LIMIT 1
                  ) IS NOT NULL"""

# 별칭의 정확 이름 및 trigram 후보는 기존 idx_features_name_trgm을 사용한다.
# 별칭 trigram 팔은 원래 이름의 공백 정규화 일치로 좁힌다. 임의의 글자 사이 공백까지
# 모두 찾는 보장은 없으며, 알려진 원천 이름 변형과 기본 planner의 GIN 사용을 검증한다.
#
# bbox는 q 검색에서 **필터가 아니라 순위 가중**이다(bbox 안이 먼저). 술어가 아니라 정렬식이라
# 인덱스와 무관하고, 4326 ``coord``와 ``ST_MakeEnvelope``만 쓴다(ADR-012, ST_Transform 없음).
#
# 지역 검색(``region=True``, #1459 §7)은 후보 팔을 더한다 — 지역 시군구(``:region_codes``,
# ``idx_features_sigungu``)에 있고 이름이 나머지 검색어를 품는 행(``ILIKE :rem_like`` — 공백을
# 지운 나머지 검색어, trigram GIN이 받는 술어라 3글자 이상이면 BitmapAnd가 된다), 그리고 나머지가
# 분류 이름이면(``region_categories=True``) 그 분류(``:rem_categories``)인 행. 후보 술어에 정규화
# 비교 키(``_search_compact_sql``)를 쓰지 않는 이유: 넓은 지역에서는 지역의 모든 행에
# NFC·translate를 돌리게 된다. 비교 키는 후보에만 쓴다.
# 순위 맨 앞 자리에 지역 일치(``_SEARCH_RANK_REGION_WEIGHT``)를 둔다. 지역 검색이 아닌 질의는
# 이 팔·자리 없이 종전 SQL 그대로다(계획도 같다).
#
# 이름 팔(``region_name``)은 셋 중 하나다. ``"ilike"``: 나머지가 3글자 이상 — trigram GIN이 받는다.
# ``"strpos"``: 2글자 이하 — trigram은 3글자 단위라 2글자 ``ILIKE``는 GIN에서 거를 trigram이 없어
# 공개 행 전부를 recheck한다. ``strpos``는 GIN이 받지 않아 그 팔은 ``idx_features_sigungu``로만
# 읽힌다. ``None``: 2글자 이하인데 지역이 넓다
# (``_SEARCH_REGION_SCAN_MAX_ROWS`` 초과). 분류 팔도 같은 상한을 따른다(``_search_region_arms``).
def _feature_search_score_cte(
    *,
    region: bool,
    region_categories: bool = False,
    region_name: Literal["ilike", "strpos"] | None = "ilike",
    region_tokens: Literal["anchor", "scan"] | None = None,
) -> str:
    # ``region``이 거짓이면 다른 인자는 아무 조각도 만들지 않는다(종전 SQL 그대로).
    name_predicate = {
        "ilike": "f.name ILIKE CAST(:rem_like AS text)",
        "strpos": "strpos(lower(f.name), CAST(:rem_compact AS text)) > 0",
    }
    category_arm = (
        """
        OR (
            f.sigungu_code = ANY(CAST(:region_codes AS text[]))
            AND f.category = ANY(CAST(:rem_categories AS text[]))
        )"""
        if region_categories
        else ""
    )
    name_arm = (
        f"""
        OR (
            f.sigungu_code = ANY(CAST(:region_codes AS text[]))
            AND {name_predicate[region_name]}
        )"""
        if region and region_name is not None
        else ""
    )
    # 낱말 덮기 팔(나머지가 두 낱말 이상 — "양양 서프 카페"): 지역 안에서 이름이 나머지의 낱말을
    # **모두** 품는 행. 붙여 쓴 나머지("서프카페")로는 "서프쉑 카페"를 못 찾는다(2026-11-11).
    # ``ILIKE ALL``은 trigram GIN이 받지 못하는 배열 술어라 ``"scan"``은 지역 색인으로만 읽힌다
    # (좁은 지역). ``"anchor"``는 3글자 이상 가장 긴 낱말(``:rem_token_anchor``)을 함께 걸어 GIN이
    # 받게 한다(넓은 지역에서도 지역 전체를 훑지 않는다).
    token_predicate = {
        "anchor": (
            "f.name ILIKE CAST(:rem_token_anchor AS text)\n"
            "            AND f.name ILIKE ALL(CAST(:rem_token_likes AS text[]))"
        ),
        "scan": "f.name ILIKE ALL(CAST(:rem_token_likes AS text[]))",
    }
    token_arm = (
        f"""
        OR (
            f.sigungu_code = ANY(CAST(:region_codes AS text[]))
            AND {token_predicate[region_tokens]}
        )"""
        if region and region_tokens is not None
        else ""
    )
    region_arm = name_arm + category_arm + token_arm if region else ""
    # 분류 일치는 후보 팔과 무관하게 언제나 지역 일치다 — 넓은 지역에서 분류 팔을 빼도 trigram
    # 팔이 찾은 그 분류 행은 같은 자리를 얻는다(지역 크기가 순위를 바꾸지 않게). 낱말 덮기도 같다.
    # 낱말이 하나뿐이면 ``:rem_token_likes``는 NULL이다(``LIKE ALL('{}')``은 참이라 빈 배열 금지).
    category_hit = "\n            OR category = ANY(CAST(:rem_categories AS text[]))"
    token_hit = "\n            OR compact_name LIKE ALL(CAST(:rem_token_likes AS text[]))"
    region_hit_column = (
        f""",
        (
          sigungu_code = ANY(CAST(:region_codes AS text[]))
          AND (
            strpos(compact_name, CAST(:rem_compact AS text)) > 0{category_hit}{token_hit}
          )
        ) IS TRUE AS region_hit"""
        if region
        else ""
    )
    region_rank = (
        f"""
          -- 지역 일치(지역 검색만): 별칭이 가리키는 이름이거나, 지역 안에서 나머지 검색어와
          -- 맞거나, 이름이 검색어 전체와 같은 목적지(관광·숙박·역·휴게소·공항)이면 0.
          CASE
            WHEN compact_raw_name = CAST(:alias_compact AS text) THEN 0
            WHEN region_hit THEN 0
            WHEN destination_exact THEN 0
            ELSE 1
          END * {_SEARCH_RANK_REGION_WEIGHT}
          +"""
        if region
        else ""
    )
    # 지역 일치 행은 나머지 검색어로도 "이름이 품음"·"이름 일치"를 본다("강릉 중앙시장"의 tail).
    region_contains = (
        "\n              OR (region_hit AND (strpos(compact_name, CAST(:rem_compact AS text)) > 0"
        "\n                OR compact_name LIKE ALL(CAST(:rem_token_likes AS text[]))))"
        if region
        else ""
    )
    # 나머지가 분류 낱말("펜션"·"캠핑장")이면 첫 낱말을 뗀 이름 일치(tail)를 보지 않는다 — "터 펜션"
    # 같은 두 낱말 이름만 이름 일치가 되어 지역 안 순서가 임의로 갈렸다(2026-11-11 "강화 펜션").
    region_exact = (
        "\n                OR (region_hit AND (compact_name = CAST(:rem_compact AS text)"
        "\n                  OR compact_base_name = CAST(:rem_compact AS text)"
        "\n                  OR compact_paren_base_name = CAST(:rem_compact AS text)"
        "\n                  OR compact_bracket_name = CAST(:rem_compact AS text)"
        "\n                  OR (NOT CAST(:rem_is_category AS boolean)"
        "\n                    AND compact_tail = CAST(:rem_compact AS text))))"
        if region
        else ""
    )
    # 이름 전체 일치(tail·끝 한글 괄호 제외) — 같은 이름 일치 안에서 이름 전체가 같은 행이 첫 낱말을
    # 뗀 나머지만 같거나 끝 괄호 표식을 뗀 이름만 같은 행보다 앞이다("광안리"가 "아크앤북 광안리"
    # 보다, 경주의 "불국사"가 "불국사(서울)"보다). 인지도(P6)가 유사도보다 먼저 가르게 되며
    # 유사도가 대신 가르던 이 순서를 자리로 고정한다(2026-11-12 평가). 라틴 괄호의 한글·영문
    # 이름은 전체 일치다.
    region_exact_full = (
        "\n                OR (region_hit AND (compact_name = CAST(:rem_compact AS text)"
        "\n                  OR compact_base_name = CAST(:rem_compact AS text)"
        "\n                  OR compact_bracket_name = CAST(:rem_compact AS text)))"
        if region
        else ""
    )
    return f"""
WITH {attribute_features_cte_sql()},
name_candidates AS MATERIALIZED (
    SELECT
        f.feature_id,
        CAST(f.feature_uuid AS text) AS feature_uuid,
        f.kind,
        f.name,
        f.category,
        f.coord,
        f.coord_5179,
        f.sigungu_code,
        f.marker_icon,
        f.marker_color,
        x_extension.similarity(f.name, CAST(:q AS text)) AS score,
        -- 분류 의도(검색어 전체가 분류 낱말 — ``core.search_region.search_query_category_intent``):
        -- 그 분류·하위·조상·미분류가 아닌 행은 그 낱말을 이름에 품었어도 다른 업종이다. 뒤 CTE는
        -- 인라인이라 열을 읽을 때마다 식을 다시 돈다 — 물질화하는 여기서 한 번만 계산한다.
        (
          CAST(:intent_categories AS text[]) IS NOT NULL
          AND NOT f.category = ANY(CAST(:intent_categories AS text[]))
        ) IS TRUE AS intent_conflict
    FROM feature.public_features AS f
    WHERE (
        f.name OPERATOR(x_extension.%) CAST(:q AS text)
        OR f.name = CAST(:alias_name AS text)
        OR (
            f.name OPERATOR(x_extension.%) CAST(:alias_name AS text)
            AND {_search_compact_sql("f.name")} = CAST(:alias_compact AS text)
        )
        -- 끝 괄호 이름(core.search_name): 검색어를 품고 닫는 괄호로 끝나는 이름. 순위는 아래
        -- compact_base_name/compact_bracket_name이 정한다(품기만 하면 종전처럼 "품음" 단계).
        OR (
            f.name ILIKE CAST(:bracket_like AS text)
            AND right(f.name, 1) IN (')', '）')
        ){region_arm}
      )
      -- 점이 없는 place·event는 검색에 내지 않는다(#1459 §4 — 좌표 없는 축제·주차장이 이름 일치
      -- 1위를 차지해 핀·동선에 쓸 수 없었다). route·area는 geometry가 위치이고, notice·price는
      -- 원래 점 없이 행정구역에 걸리는 kind라 그대로 둔다.
      AND (f.coord IS NOT NULL OR f.kind NOT IN ('place', 'event'))
{_discovery_filter_sql("f")}{_PUBLIC_ACTIVE_NOTICE_FILTER_SQL}
),
filtered AS (
    SELECT
        name_candidates.*,
        {_search_display_name_sql("name", "category")} AS display_name
    FROM name_candidates
    WHERE (CAST(:kinds AS text[]) IS NULL OR kind = ANY(CAST(:kinds AS text[])))
      AND (
        CAST(:categories AS text[]) IS NULL
        OR category = ANY(CAST(:categories AS text[]))
      )
      AND {place_attribute_filter_sql("name_candidates")}
),
compacted AS (
    -- 이 CTE와 hits·ranked 끝의 ``OFFSET 0``은 계획 울타리다. 없으면 planner가 세 단계를 펴서
    -- 비교 키 식(NFC·translate·정규식)을 열을 읽는 자리마다 다시 계산한다. 행을 저장하지 않고
    -- 행마다 한 번만 계산한다(결과는 같다).
    -- 비교 키는 보이는 이름(주차장 표시 이름 포함)에서 만든다. tail은 첫 공백까지(지역명 —
    -- "안동 도산서원")를 뗀 나머지다. 공백이 없으면 이름 전체다.
    SELECT
        filtered.*,
        {_search_compact_sql("display_name")} AS compact_name,
        CASE WHEN CAST(:alias_compact AS text) IS NOT NULL
             THEN {_search_compact_sql("name")} END AS compact_raw_name,
        {_search_compact_sql(_search_tail_sql("display_name"))} AS compact_tail,
        -- 이름 끝 라틴 괄호의 두 변형(core.search_name): "JW 메리어트 호텔 서울 (JW Marriott
        -- Hotel Seoul)"의 한글 이름과 영문 이름. 저장하지 않고 원래 이름에서 뗀다(없으면 NULL).
        {_search_bracket_base_sql("name")} AS compact_base_name,
        -- 끝 괄호(한글 표식 포함 — "신륵사(여주)")를 뗀 이름. 괄호 안은 같은 이름을 가르는 표식이라
        -- 괄호 앞 이름이 검색어와 같으면 이름 일치다(2026-11-11 P6).
        {_search_paren_base_sql("name")} AS compact_paren_base_name,
        {_search_bracket_latin_sql("name")} AS compact_bracket_name,
        {_search_category_group_sql("category")} AS category_search_group
    FROM filtered
    OFFSET 0
),
hits AS (
    -- 실효 검색 그룹(검색 전용): 관광·미분류로 저장됐어도 이름 끝말이 숙박·식음·지점이면 그 그룹.
    -- 분류 의도 검색이면 의도와 맞는 행이 그룹 0, 맞서는 행은 그 뒤(관광이었어도 1 이상)다.
    -- 목적지 이름 일치는 의도와 무관한 본래 그룹(``base_search_group``)으로 본다 — 의도로
    -- 그룹 0이 된 주차장·카페가 목적지가 되지 않는다(이름 비교 식을 더 많은 행에
    -- 돌리지도 않는다).
    SELECT
        compacted.*,
        {_search_effective_group_sql("category_search_group", "category", "compact_name")}
          AS base_search_group,
        CASE
          WHEN CAST(:intent_categories AS text[]) IS NULL
          THEN {_search_effective_group_sql("category_search_group", "category", "compact_name")}
          WHEN intent_conflict
          THEN greatest(
            {_search_effective_group_sql("category_search_group", "category", "compact_name")},
            1
          )
          ELSE 0
        END AS search_group{region_hit_column}
    FROM compacted
    OFFSET 0
),
ranked AS (
    -- 이름 일치: 이름이 검색어와 같거나, 첫 낱말(지역명 — "안동 도산서원")을 뗀 나머지가
    -- 검색어와 같다(공백 무시). 지역 검색이면 지역 일치 행은 나머지 검색어로도 본다.
    -- 목적지 이름 일치(ADR-120): 이름 전체가 검색어와 같은 목적지. 첫 낱말을 뗀 나머지는 관광
    -- (그룹 0)에만 쓴다 — "신라스테이 해운대"(숙박)가 "해운대"로 관광지 앞에 서지 않게 한다.
    -- 이름 끝 라틴 괄호의 한글 이름·영문 이름도 이름 전체와 같은 자격이다(core.search_name).
    SELECT
        hits.*,
        (
          compact_name = CAST(:q_compact AS text)
          OR compact_base_name = CAST(:q_compact AS text)
          OR compact_paren_base_name = CAST(:q_compact AS text)
          OR compact_bracket_name = CAST(:q_compact AS text)
          OR compact_tail = CAST(:q_compact AS text){region_exact}
        ) IS TRUE AS name_exact,
        (
          compact_name = CAST(:q_compact AS text)
          OR compact_base_name = CAST(:q_compact AS text)
          OR compact_bracket_name = CAST(:q_compact AS text){region_exact_full}
        ) IS TRUE AS name_exact_full,
        (
          base_search_group <= {_search_destination_group_max()}
          -- 분류 의도와 맞서는 행은 이름이 같아도 목적지 일치가 아니다(그룹보다 앞서지 않는다).
          AND NOT intent_conflict
          AND (
            compact_name = CAST(:q_compact AS text)
            OR compact_base_name = CAST(:q_compact AS text)
            OR compact_bracket_name = CAST(:q_compact AS text)
            -- 끝 괄호(한글 표식)를 뗀 이름은 관광(그룹 0)에만 목적지 일치다 — "하회마을(민박)"
            -- 같은 숙소가 관광지 앞에 서지 않게(tail과 같은 규칙, 적대 리뷰 2026-11-12).
            OR (base_search_group = 0 AND compact_paren_base_name = CAST(:q_compact AS text))
            OR (base_search_group = 0 AND compact_tail = CAST(:q_compact AS text))
          )
        ) IS TRUE AS destination_exact,
        prominence.prominence AS search_prominence
    FROM hits
    -- 검색 인지도(P6): 후보와 해시 결합한다(후보마다 PK 탐색을 두지 않는다).
    LEFT JOIN feature.feature_search_prominence AS prominence
      ON prominence.feature_id = hits.feature_id
    OFFSET 0
),
scored AS (
    SELECT
        feature_id,
        feature_uuid,
        kind,
        name,
        category,
        x_extension.ST_X(coord) AS lon,
        x_extension.ST_Y(coord) AS lat,
        marker_icon,
        marker_color,
        score,
        coord_5179,
        -- 중복 접기 키(검색 전용): 같은 이름(공백·대소문자·끝 괄호 무시)의 관광·식음·숙박·미분류
        -- place(``_SEARCH_DEDUP_TIER1_CODES``). 좌표가 없으면 접지 않는다. 정규식은 이름이 닫는
        -- 괄호로 끝날 때만 돈다.
        CASE
          WHEN kind = 'place' AND coord_5179 IS NOT NULL
            AND (left(category, 2) IN ({_SEARCH_DEDUP_TIER1_CODES_SQL})
              OR left(category, 4) IN ({_SEARCH_DEDUP_EXTRA_PREFIXES_SQL}))
          THEN CASE
            WHEN right(compact_name, 1) IN (')', '）')
            THEN regexp_replace(compact_name, '{_SEARCH_DEDUP_TRAILING_BRACKET}', '')
            ELSE compact_name
          END
        END AS dedup_key,
        ({region_rank}
          -- 일치 단계: 0 별칭이 가리키는 이름, 1 이름이 검색어를 품음(공백 무시), 2 유사도만.
          CASE
            WHEN compact_raw_name = CAST(:alias_compact AS text) THEN 0
            WHEN strpos(compact_name, CAST(:q_compact AS text)) > 0{region_contains} THEN 1
            ELSE 2
          END * {_SEARCH_RANK_MATCH_WEIGHT}
          -- bbox 가중: bbox가 없거나 그 안이면 0.
          + CASE
              WHEN CAST(:bbox_enabled AS boolean) IS NOT TRUE THEN 0
              WHEN coord IS NOT NULL
                AND coord OPERATOR(x_extension.&&) x_extension.ST_MakeEnvelope(
                  CAST(:min_lon AS double precision),
                  CAST(:min_lat AS double precision),
                  CAST(:max_lon AS double precision),
                  CAST(:max_lat AS double precision),
                  4326
                ) THEN 0
              ELSE 1
            END * {_SEARCH_RANK_BBOX_WEIGHT}
          -- 목적지 이름 일치: 이름 일치이고 분류가 목적지 그룹이면 0 — 분류 그룹보다 앞(ADR-120).
          + CASE
              WHEN destination_exact THEN 0
              ELSE 1
            END * {_SEARCH_RANK_DESTINATION_EXACT_WEIGHT}
          -- 분류 그룹: 관광 → 숙박·온천·기차역·지하철역·휴게소·공항·여객선터미널·전통시장 → 식음 →
          -- 그 밖(분류 체계에서 유도, 접두 예외 먼저). 이름이 검색어와 같은 고유 이름 목적지
          -- (역·휴게소·공항·여객선터미널·전통시장)는 관광과 같은 그룹이다.
          + {_search_destination_exact_group_sql("category")} * {_SEARCH_RANK_GROUP_WEIGHT}
          -- 이름 일치(분류 불문): 같은 그룹 안에서 이름이 같은 행이 앞.
          + CASE WHEN name_exact THEN 0 ELSE 1 END * {_SEARCH_RANK_EXACT_WEIGHT}
          -- 분류 구체성: Tier 1만 있는 코드(XX000000)는 하위 분류가 있는 코드보다 뒤.
          + CASE WHEN substr(category, 3) = '000000' THEN 1 ELSE 0 END
            * {_SEARCH_RANK_SPECIFICITY_WEIGHT}
          -- 이름 전체 일치: 이름 전체가 같은 행이 첫 낱말을 뗀 나머지(tail)·끝 한글 괄호를 뗀
          -- 이름만 같은 행보다 앞. 분류 구체성 다음이다("안동 도산서원"은 Tier 1만인
          -- "도산서원"보다 앞).
          + CASE WHEN name_exact_full THEN 0 ELSE 1 END * {_SEARCH_RANK_FULLNESS_WEIGHT}
          -- 검색 인지도(P6): 나머지 자리가 같으면 인지도가 높은 행이 앞(유사도보다 먼저).
          + ({SEARCH_PROMINENCE_MAX} - COALESCE(search_prominence, {SEARCH_PROMINENCE_DEFAULT}))
            * {_SEARCH_RANK_PROMINENCE_WEIGHT}
        ) AS search_rank
    FROM ranked
),
-- 중복 접기(P5, 2026-11-11): 같은 접기 키 행을 ``_SEARCH_DEDUP_RADIUS_M`` 이웃으로 이어 묶고
-- (DBSCAN, minpoints 1 — 이웃의 이웃도 같은 무리), 무리마다 정렬 순서((search_rank, -score,
-- feature_id))가 가장 앞인 행 하나만 남긴다. 숨김은 페이지가 아니라 **후보 전체**에서 정하므로
-- cursor 위치와 무관하다 — keyset 정렬 키·개수 질의가 그대로 맞는다. 대표가 정렬 순서의 첫 행이라
-- 접어도 그 무리의 자리는 내려가지 않는다. 다른 도시의 같은 이름은 다른 무리다. 접기 키가 있는
-- 행만 좁은 열로 창 함수를 돌리고(행 쌍 반조인은 후보 수의 제곱이었다), 숨길 행은 feature_id
-- 해시 반조인으로 뺀다.
-- 묶음은 ``COLLATE "C"``로 나눈다. 접기 키는 같은지만 보므로(결정적 collation의 같음은 바이트
-- 같음) DB 기본 collation으로 정렬할 이유가 없고, glibc의 한글 비교는 훨씬 느리다. 화면에 보이는
-- 순서는 이 정렬과 무관하게 ``(search_rank, -score, feature_id)``가 정한다.
dedup_clusters AS (
    SELECT
        feature_id,
        dedup_key,
        category,
        search_rank,
        score,
        coord_5179,
        x_extension.ST_ClusterDBSCAN(coord_5179, {_SEARCH_DEDUP_RADIUS_M}, 1)
          OVER (PARTITION BY dedup_key COLLATE "C") AS dbscan_cluster,
        -- 공항(``_SEARCH_DEDUP_EXTRA_PREFIXES``)은 부지가 넓다 — 같은 이름 촬영지 행이 2 km 넘게
        -- 떨어진다(prod 인천 2,209 m·제주 613 m). 같은 이름의 공항 행이 있으면 그 공항
        -- ``_SEARCH_DEDUP_AIRPORT_RADIUS_M`` 안의 행을 한 무리로 본다.
        max(CASE WHEN left(category, 4) IN ({_SEARCH_DEDUP_EXTRA_PREFIXES_SQL})
                 THEN x_extension.ST_X(coord_5179) END)
          OVER (PARTITION BY dedup_key COLLATE "C") AS airport_x,
        max(CASE WHEN left(category, 4) IN ({_SEARCH_DEDUP_EXTRA_PREFIXES_SQL})
                 THEN x_extension.ST_Y(coord_5179) END)
          OVER (PARTITION BY dedup_key COLLATE "C") AS airport_y
    FROM scored
    WHERE dedup_key IS NOT NULL
),
dedup_sized AS (
    SELECT
        clustered.*,
        count(*) OVER (PARTITION BY dedup_key COLLATE "C", dedup_cluster) AS dedup_size
    FROM (
        SELECT
            feature_id, dedup_key, category, search_rank, score,
            CASE
              WHEN airport_x IS NOT NULL AND x_extension.ST_DWithin(
                coord_5179,
                x_extension.ST_SetSRID(x_extension.ST_MakePoint(airport_x, airport_y), 5179),
                {_SEARCH_DEDUP_AIRPORT_RADIUS_M}
              ) THEN -1
              ELSE dbscan_cluster
            END AS dedup_cluster
        FROM dedup_clusters
    ) AS clustered
),
-- 대표 선택(2026-11-12 회귀 수정): 무리 안에서 **MCST 목록이 primary 원천이 아닌 행**이 대표다.
-- 그 뒤로는 정렬 순서다(같은 그룹 안에서는 rank의 분류 구체성 자리가 하위 분류 행을 앞에 둔다).
-- "JW 메리어트 서울"의 MOIS 숙박 행(03010100)이 MCST 촬영지 행(01000000, 관광 그룹 0)에 접혀 호텔이
-- 관광지로 보이던 것을 막는다. 분류 구체성을 그룹보다 앞에 두지 않는 이유: 비MCST 관광 행
-- (01000000)이 같은 이름의 MOIS 식당과 접히면 관광지가 식당으로 보인다(적대 리뷰). 대표는 무리의
-- 가장 좋은 자리(최소 rank·최대 score)를 물려받는다 — 접어도 그 장소의 자리는 내려가지 않는다.
-- 원천 조회는 둘 이상인 무리의 행에만 한다. R4 뒤 MCST가 MOIS 마스터의 enrichment로 붙으면 그
-- 마스터는 primary가 MOIS라 뒤로 밀리지 않는다.
dedup_ordered AS (
    SELECT
        feature_id,
        dedup_size,
        min(search_rank) OVER cluster AS cluster_rank,
        max(score) OVER cluster AS cluster_score,
        row_number() OVER (
            PARTITION BY dedup_key COLLATE "C", dedup_cluster
            ORDER BY
                CASE
                  WHEN dedup_size > 1 AND {_SEARCH_DEDUP_DEMOTED_PRIMARY_SQL} THEN 1
                  ELSE 0
                END ASC,
                search_rank ASC, score DESC, feature_id ASC
        ) AS dedup_position
    FROM dedup_sized
    WINDOW cluster AS (PARTITION BY dedup_key COLLATE "C", dedup_cluster)
),
candidates AS (
    SELECT
        s.feature_id, s.feature_uuid, s.kind, s.name, s.category, s.lon, s.lat,
        s.marker_icon, s.marker_color,
        COALESCE(d.cluster_score, s.score) AS score,
        COALESCE(d.cluster_rank, s.search_rank) AS search_rank
    FROM scored AS s
    LEFT JOIN dedup_ordered AS d ON d.feature_id = s.feature_id
    WHERE d.feature_id IS NULL OR d.dedup_position = 1
)
"""


_FEATURE_SEARCH_SCORE_CTE_SQL: Final[str] = _feature_search_score_cte(region=False)

_FEATURE_SEARCH_PAGE_TAIL_SQL: Final[str] = f"""
SELECT candidates.*, score::text AS score_cursor,
    {place_attribute_codes_sql("candidates")} AS attribute_codes
FROM candidates
WHERE (
    CAST(:cursor_score AS text) IS NULL
    OR (search_rank, -score, feature_id) > (
        CAST(:cursor_rank AS integer),
        -- score 컬럼은 x_extension.similarity(...) = real(float4). cursor_score는
        -- score::text 왕복값이므로 real로 캐스팅해야 경계값이 정확히 일치하고, 동점 시
        -- feature_id tiebreak로 넘어가 커서 행 자신이 다음 페이지에 재등장(같은 feature_id
        -- 중복)하는 float8 정밀도 버그를 막는다.
        -CAST(:cursor_score AS real),
        CAST(:cursor_feature_id AS uuid)
    )
)
ORDER BY search_rank ASC, score DESC, feature_id ASC
LIMIT :limit_plus_one
"""

_FEATURE_SEARCH_BY_SCORE_SQL: Final[str] = (
    _FEATURE_SEARCH_SCORE_CTE_SQL + _FEATURE_SEARCH_PAGE_TAIL_SQL
)
_FEATURE_SEARCH_BY_ID_SQL: Final[str] = _FEATURE_SEARCH_CTE_SQL + f"""
SELECT candidates.*, {place_attribute_codes_sql("candidates")} AS attribute_codes
FROM candidates
WHERE (
    CAST(:cursor_feature_id AS uuid) IS NULL
    OR feature_id > CAST(:cursor_feature_id AS uuid)
)
ORDER BY feature_id ASC
LIMIT :limit_plus_one
"""

_FEATURE_SEARCH_COUNT_SQL: Final[str] = (
    _FEATURE_SEARCH_CTE_SQL
    + """
SELECT count(*) AS total_count
FROM candidates
"""
)

#: 검색어 없이 화면과 속성으로 찾는 page·개수.
_FEATURE_SEARCH_BY_ATTRIBUTE_SQL: Final[str] = attribute_driven_sql(
    _FEATURE_SEARCH_BY_ID_SQL, envelope=_bbox_envelope_sql()
)
#: 개수는 화면에 보일 열이 필요 없으므로 넓은 ``features`` 대신 좁은 표에서 센다.
_FEATURE_SEARCH_COUNT_BY_ATTRIBUTE_SQL: Final[str] = attribute_driven_sql(
    f"""
WITH {attribute_features_cte_sql()}
SELECT count(*) AS total_count
FROM {_PUBLIC_CLUSTER_POINTS} AS f
WHERE f.public
  AND f.coord IS NOT NULL
  AND f.coord OPERATOR(x_extension.&&) {_bbox_envelope_sql()}
  AND (CAST(:kinds AS text[]) IS NULL OR f.kind = ANY(CAST(:kinds AS text[])))
  AND (CAST(:categories AS text[]) IS NULL OR f.category = ANY(CAST(:categories AS text[])))
  AND {place_attribute_filter_sql("f")}
{_discovery_filter_sql("f")}{public_active_notice_filter_sql("f")}
""",
    envelope=_bbox_envelope_sql(),
)

_FEATURE_SEARCH_SCORE_COUNT_SQL: Final[str] = (
    _FEATURE_SEARCH_SCORE_CTE_SQL
    + """
SELECT count(*) AS total_count
FROM candidates
"""
)

_SEARCH_COUNT_TAIL_SQL: Final[str] = """
SELECT count(*) AS total_count
FROM candidates
"""

_SearchRegionName = Literal["ilike", "strpos"] | None
_SEARCH_REGION_NAME_MODES: Final[tuple[_SearchRegionName, ...]] = ("ilike", "strpos", None)
_SearchRegionTokens = Literal["anchor", "scan"] | None
_SEARCH_REGION_TOKEN_MODES: Final[tuple[_SearchRegionTokens, ...]] = ("anchor", "scan", None)
_SearchRegionKey = tuple[_SearchRegionName, bool, _SearchRegionTokens]


def _feature_search_region_sql(
    *,
    categories: bool,
    count: bool,
    name_mode: _SearchRegionName = "ilike",
    token_mode: _SearchRegionTokens = None,
) -> str:
    """지역 검색 문장 — 본 질의(``count=False``) 또는 개수 질의. ``categories``는 분류 팔,
    ``token_mode``는 낱말 덮기 팔."""
    cte = _feature_search_score_cte(
        region=True,
        region_categories=categories,
        region_name=name_mode,
        region_tokens=token_mode,
    )
    return cte + (_SEARCH_COUNT_TAIL_SQL if count else _FEATURE_SEARCH_PAGE_TAIL_SQL)


#: 지역 검색 SQL — ``(이름 팔, 분류 팔 여부, 낱말 덮기 팔)`` → (본 질의, 개수 질의).
_FEATURE_SEARCH_REGION_SQL: Final[dict[_SearchRegionKey, tuple[str, str]]] = {
    (name_mode, categories, token_mode): (
        _feature_search_region_sql(
            categories=categories, count=False, name_mode=name_mode, token_mode=token_mode
        ),
        _feature_search_region_sql(
            categories=categories, count=True, name_mode=name_mode, token_mode=token_mode
        ),
    )
    for name_mode in _SEARCH_REGION_NAME_MODES
    for categories in (False, True)
    for token_mode in _SEARCH_REGION_TOKEN_MODES
}

#: 지역을 훑는 팔(2글자 이하 이름 팔·분류 팔)을 두는 상한(지역 공개 행 수). 넘으면 두 팔을 빼고
#: trigram 팔(3글자 이상이면 지역 ILIKE 팔도)이 찾은 후보 안에서만 지역 순위를 준다. 이 팔의
#: 비용은 지역의 공개 행 수에 비례해, 상한이 없으면 큰 시도를 붙인 분류 검색이 가장 비싸다.
_SEARCH_REGION_SCAN_MAX_ROWS: Final[int] = 30_000

#: 지역 공개 행 수 — ``idx_features_sigungu`` index-only count.
_SEARCH_REGION_ROW_COUNT_SQL: Final[str] = """
SELECT count(*) AS region_rows
FROM feature.features AS f
WHERE f.lifecycle_state = 'active'
  AND f.publication_state = 'published'
  AND f.quality_state = 'valid'
  AND f.sigungu_code = ANY(CAST(:region_codes AS text[]))
"""

#: 지역 해석 표본(#1459 §7) — 공개 Feature의 시군구 코드마다 주소 시도·시군구 이름 몇 개.
#: 코드 목록은 ``idx_features_sigungu``(공개 술어 partial index)의 loose index scan(재귀 ``min``)
#: 으로 얻고, 코드마다 같은 색인으로 이름이 있는 행 최대 8개를 읽는다. 시군구 수(약 290)만큼의
#: 색인 탐색이라 검색 한 번에 붙여도 싸다 — 캐시를 두지 않는다(ADR-030). 이름은
#: ``core.search_region.build_region_token_index``가 최빈값으로 고른다.
_SEARCH_REGION_ENTRIES_SQL: Final[str] = """
WITH RECURSIVE codes(code) AS (
    SELECT min(f.sigungu_code)
    FROM feature.features AS f
    WHERE f.lifecycle_state = 'active'
      AND f.publication_state = 'published'
      AND f.quality_state = 'valid'
      AND f.sigungu_code IS NOT NULL
  UNION ALL
    SELECT (
        SELECT min(f.sigungu_code)
        FROM feature.features AS f
        WHERE f.lifecycle_state = 'active'
          AND f.publication_state = 'published'
          AND f.quality_state = 'valid'
          AND f.sigungu_code IS NOT NULL
          AND f.sigungu_code > codes.code
    )
    FROM codes
    WHERE codes.code IS NOT NULL
)
SELECT codes.code AS sigungu_code, sample.sido_name, sample.sigungu_name
FROM codes
CROSS JOIN LATERAL (
    SELECT
        f.address ->> 'sido_name' AS sido_name,
        f.address ->> 'sigungu_name' AS sigungu_name
    FROM feature.features AS f
    WHERE f.lifecycle_state = 'active'
      AND f.publication_state = 'published'
      AND f.quality_state = 'valid'
      AND f.sigungu_code = codes.code
      AND (
        COALESCE(f.address ->> 'sigungu_name', '') <> ''
        OR COALESCE(f.address ->> 'sido_name', '') <> ''
      )
    LIMIT 8
) AS sample
WHERE codes.code IS NOT NULL
"""

# ── nearby (반경 주변) — T-READ-09 ─────────────────────────────────────────────
# 요청 하나는 (1) ``origin`` CTE(중심점 5179·반경 m), (2) ``page`` — 반경 안 공개 Feature를
# 정렬 키 순으로 잘라 ``:limit_plus_one``건만 남기는 CTE, (3) 잘린 행에만 primary source와
# 속성 코드를 붙이는 최종 SELECT로 이뤄진다.
#
# 2026-11-19 prod(41.9만 공개 행) "100km nearby"가 5.2초였다. 반경 안 20만 행 **전부**에
# primary source LATERAL(5단 join + 정렬)을 돌고 나서 51건을 잘랐기 때문이다(실측 LATERAL
# 201,401회, 5.0초). 그래서 primary source는 잘린 page 행에만 붙이고, provider 필터가 있을
# 때만 같은 선택 규칙의 상관 subquery로 거른다. 거리순은 GiST KNN(``<->``)으로 가까운
# 행부터 읽어 ``LIMIT``에서 멈춘다. ``<->``(``geometry_distance_centroid``)는 PostGIS
# 3.x에서 ``ST_Distance``와 **같은 C 함수**이고 KNN은 인덱스의 float4 box 거리를 정확
# 거리로 recheck해 재정렬하므로, ``(distance_m, feature_id)`` 순서·cursor 경계가 종전과
# 같다(동률 ``feature_id``는 KNN 위의 Incremental Sort). 최종 SELECT가 같은 키로 다시
# 정렬해 응답 순서를 고정한다.
#
# 반경 술어는 ``ST_DWithin`` 대신 그것이 펼쳐지는 두 조각 — 색인 조건 ``&& ST_Expand``와 거리
# ``<-> <= 반경`` — 으로 직접 쓴다. 점끼리 ``ST_DWithin``은 ``ST_Distance``와 같은 거리 계산을
# ``<=`` 반경으로 비교하므로 결과가 같다(통합 시험이 두 술어가 갈리는 행이 없음을 확인한다). 이유는
# 추정이다: prod에서 ``ST_DWithin`` filter의 선택도가 0.0002로 잡혀 반경 안 20만 행을 27행으로
# 보고, planner가 KNN 대신 전 행 bitmap+정렬(377 ms)을 골랐다. KNN을 강제하면 5 ms였다.
#
# ADR-012: 술어·정렬은 STORED ``coord_5179``에 직접 건다. 입력 좌표 변환은 ``origin``에서
# 1회뿐이고, ``origin``은 FROM 없는 1행 CTE라 상수(또는 InitPlan 값)로 끌어올려진다 —
# KNN 정렬 인자는 행마다 바뀌지 않아야 인덱스를 탈 수 있다.

#: by-target 중심 — target 행을 스칼라 subquery로 읽는다. target이 없거나 삭제됐으면
#: ``pt_5179``가 NULL이라 반경 술어가 참이 되지 않아 빈 page다(종전 join과 같다).
_NEARBY_TARGET_ORIGIN_SQL: Final[str] = """
WITH origin AS (
    SELECT
        (
            SELECT target.coord_5179
            FROM ops.poi_cache_targets AS target
            WHERE target.target_id::text = :target_id
              AND target.deleted_at IS NULL
              AND target.coord_5179 IS NOT NULL
        ) AS pt_5179,
        (
            SELECT COALESCE(CAST(:radius_km AS double precision), target.radius_km)
                     * 1000.0
            FROM ops.poi_cache_targets AS target
            WHERE target.target_id::text = :target_id
              AND target.deleted_at IS NULL
              AND target.coord_5179 IS NOT NULL
        ) AS radius_m
)"""

#: 좌표 중심(T-213b) — 입력 좌표(4326)를 **여기서 1회만** 5179로 변환한다(ADR-012).
_NEARBY_COORD_ORIGIN_SQL: Final[str] = """
WITH origin AS (
    SELECT
        x_extension.ST_Transform(
            x_extension.ST_SetSRID(
                x_extension.ST_MakePoint(
                    CAST(:lon AS double precision), CAST(:lat AS double precision)
                ),
                4326
            ),
            5179
        ) AS pt_5179,
        CAST(:radius_m AS double precision) AS radius_m
)"""


#: nearby 응답의 대표 원천(ADR-125) — 쓰기 시점에 유지된 표에서 page 행에만 붙인다. provider
#: 필터(``_nearby_sql``)도 같은 표의 ``provider``를 본다 — 응답 열과 필터가 같은 값을 본다.
_NEARBY_PRIMARY_SOURCE_JOIN: Final[str] = primary_source_display_join_sql(
    "page", row_alias="ps_row", dataset_alias="ps"
)


#: 반경 거리(m). ``<->``는 ``ST_Distance``와 같은 C 함수(``geometry_distance_centroid`` →
#: ``ST_Distance``)라 값이 종전 ``ST_Distance(...)``와 비트 단위로 같다 — 통합 시험
#: ``test_knn_operator_is_st_distance``가 설치된 PostGIS에서 이를 확인한다. 연산자 형태로
#: 써야 거리순 page가 GiST KNN 순서 scan을 탈 수 있다.
_NEARBY_DISTANCE_EXPR: Final[str] = "f.coord_5179 OPERATOR(x_extension.<->) o.pt_5179"

#: 정렬별 (후보 안 cursor 술어, 후보 정렬, page 정렬, 최종 정렬).
_NEARBY_SORT_PARTS: Final[dict[str, tuple[str, str, str, str]]] = {
    "distance": (
        f"""(
        CAST(:cursor_distance_m AS double precision) IS NULL
        OR ({_NEARBY_DISTANCE_EXPR}, f.feature_id) > (
            CAST(:cursor_distance_m AS double precision),
            CAST(:cursor_feature_id AS uuid)
        )
      )""",
        # KNN — 정렬 키가 ``<->`` 하나여야 planner가 GiST 순서 scan을 고른다(PG18도 둘째
        # 키가 있으면 KNN path를 만들지 않는다). 후보 subquery에도 행 수 상한이 있어야 planner가
        # "앞 몇 행만 읽는다"를 알고 KNN을 고른다 — 바깥 LIMIT은 바깥 정렬 너머로 전해지지 않는다
        # (prod에서 상한 없이 두면 전 행 bitmap+정렬 377 ms, KNN이면 5 ms). ``WITH TIES``는 n번째
        # 거리와 같은 거리의 행을 모두 남기므로 ``(distance_m, feature_id)`` 앞 n행이 빠짐없이
        # 후보에 든다 — 바깥 정렬·LIMIT이 종전과 같은 page를 고른다.
        "\n    ORDER BY distance_m ASC\n    FETCH FIRST (:limit_plus_one) ROWS WITH TIES",
        "candidate.distance_m ASC, candidate.feature_id ASC",
        "page.distance_m ASC, page.feature_id ASC",
    ),
    "name": (
        """(
        CAST(:cursor_name AS text) IS NULL
        OR (f.name, f.feature_id) > (
            CAST(:cursor_name AS text),
            CAST(:cursor_feature_id AS uuid)
        )
      )""",
        "",
        "candidate.name ASC, candidate.feature_id ASC",
        "page.name ASC, page.feature_id ASC",
    ),
    "last_updated_at": (
        """(
        CAST(:cursor_last_updated_at AS timestamptz) IS NULL
        OR (f.updated_at, f.feature_id) < (
            CAST(:cursor_last_updated_at AS timestamptz),
            CAST(:cursor_feature_id AS uuid)
        )
      )""",
        "",
        "candidate.last_updated_at DESC, candidate.feature_id DESC",
        "page.last_updated_at DESC, page.feature_id DESC",
    ),
}


#: nearby 중심 종류 → ``origin`` CTE.
_NEARBY_ORIGINS: Final[dict[str, str]] = {
    "target": _NEARBY_TARGET_ORIGIN_SQL,
    "coord": _NEARBY_COORD_ORIGIN_SQL,
}


def _nearby_sql(origin: str, *, sort: str) -> str:
    """중심 종류(``target``/``coord``)와 정렬 하나로 nearby page SQL을 만든다."""
    cursor_predicate, candidate_order, page_order, final_order = _NEARBY_SORT_PARTS[sort]
    return (
        _NEARBY_ORIGINS[origin]
        + f""",
{attribute_features_cte_sql()},
page AS (
  SELECT candidate.*
  FROM (
    SELECT
        f.feature_id,
        CAST(f.feature_uuid AS text) AS feature_uuid,
        f.kind,
        f.name,
        f.category,
        f.coord,
        {_NEARBY_DISTANCE_EXPR} AS distance_m,
        f.updated_at AS last_updated_at
    FROM origin AS o
    JOIN feature.public_features AS f
      ON f.coord IS NOT NULL
     AND f.coord_5179 IS NOT NULL
     AND f.coord_5179 OPERATOR(x_extension.&&)
           x_extension.ST_Expand(o.pt_5179, o.radius_m)
     AND {_NEARBY_DISTANCE_EXPR} <= o.radius_m
    WHERE (CAST(:kinds AS text[]) IS NULL OR f.kind = ANY(CAST(:kinds AS text[])))
      AND (
        CAST(:categories AS text[]) IS NULL
        OR f.category = ANY(CAST(:categories AS text[]))
      )
      AND (
        CAST(:providers AS text[]) IS NULL
        OR EXISTS (
          SELECT 1
          FROM feature.feature_primary_sources AS fps
          WHERE fps.feature_id = f.feature_id
            AND fps.provider = ANY(CAST(:providers AS text[]))
        )
      )
      AND {place_attribute_filter_sql("f")}
{_discovery_filter_sql("f")}{_PUBLIC_ACTIVE_NOTICE_FILTER_SQL}
      AND {cursor_predicate}{candidate_order}
  ) AS candidate
  ORDER BY {page_order}
  LIMIT :limit_plus_one
)
SELECT
    page.feature_id,
    page.feature_uuid,
    page.kind,
    page.name,
    page.category,
    x_extension.ST_X(page.coord) AS lon,
    x_extension.ST_Y(page.coord) AS lat,
    page.distance_m,
    ps.provider AS primary_provider,
    ps.dataset_key AS primary_dataset_key,
    page.last_updated_at,
    {place_attribute_codes_sql("page")} AS attribute_codes
FROM page
{_NEARBY_PRIMARY_SOURCE_JOIN}
ORDER BY {final_order}
"""
    )


_NEARBY_SQL_BY_SORT: Final[dict[str, str]] = {
    sort: _nearby_sql("target", sort=sort) for sort in _NEARBY_SORT_PARTS
}
_NEARBY_COORD_SQL_BY_SORT: Final[dict[str, str]] = {
    sort: _nearby_sql("coord", sort=sort) for sort in _NEARBY_SORT_PARTS
}
_NEARBY_COORD_DISTANCE_SQL: Final[str] = _NEARBY_COORD_SQL_BY_SORT["distance"]

#: 반경을 덮는 4326 도형. 좁은 표에는 4326 좌표만 있다. 5179의 직선은 4326에서 조금 휘므로 변을
#: 나누고 여유를 두어, 반경 안의 장소를 빠뜨리지 않게 한다. 정확한 거리는 본문이 본다.
_NEARBY_ENVELOPE_SQL: Final[str] = (
    "(SELECT x_extension.ST_Transform(x_extension.ST_Segmentize("
    "x_extension.ST_Expand(o.pt_5179, o.radius_m * 1.01 + 10), o.radius_m / 4 + 10), 4326)"
    " FROM origin AS o)"
)
#: 속성을 요청했을 때 쓰는 nearby 문장. (중심 종류, 정렬) → SQL.
_NEARBY_BY_ATTRIBUTE_SQL: Final[dict[tuple[str, str], str]] = {
    (origin, sort): attribute_driven_sql(
        _nearby_sql(origin, sort=sort), envelope=_NEARBY_ENVELOPE_SQL
    )
    for origin in _NEARBY_ORIGINS
    for sort in _NEARBY_SORT_PARTS
}

# snapshot retirement — 주어진 (provider, dataset_key, source_entity_type)의
# **primary source**로 적재된 feature 중, snapshot source_entity_id 집합에 없는
# 것을 lifecycle ``retired`` + publication ``suppressed``로 전이한다. 전체 snapshot
# 적재 후 호출해 "이번 snapshot에서 사라진" feature를 비활성화한다 (Step A bulk,
# ADR-017 — place는 무기한 유지). 이미 retired이면 건너뛴다.
# source entity→dataset natural identity join을 사용한다. ``:keys`` 빈 배열이면 전체
# 비활성화(snapshot이 비었음을 의미).
#: 이 Feature를 아직 주장하는 다른 primary — 철회(461 ``withdrawn_at``)되지 않은 원천만 센다.
#: 연결은 은퇴해도 남으므로 "연결이 있다"만 보면 먼저 철회된 원천이 나중 철회를 영영 막는다
#: (T-HIKE-COURSE-FOLLOWUP b — 재인허가 병합·다른 dataset 순차 철회·chunk 분할 철회).
#: 비활성 dataset의 entity는 세지 않는다 — 그 dataset은 철회를 기록할 수 없으므로(쓰기 trigger)
#: 세면 영원히 master를 지킨다.
_PRIMARY_STILL_CLAIMED_SQL: Final[str] = """SELECT 1
    FROM provider_sync.source_links AS other
    JOIN provider_sync.source_entities AS other_entity
      ON other_entity.source_entity_key = other.source_entity_key
    JOIN provider_sync.provider_datasets AS other_dataset
      ON other_dataset.provider_dataset_id = other_entity.provider_dataset_id
    WHERE other.feature_id = f.feature_id
      AND other.source_role = 'primary'
      AND other.source_entity_key <> sl.source_entity_key
      AND other_entity.withdrawn_at IS NULL
      AND other_dataset.is_active"""

_SOFT_DELETE_NOT_IN_SNAPSHOT_SQL: Final[str] = f"""
SELECT DISTINCT f.feature_id, pd.provider_dataset_id
FROM feature.features AS f
JOIN provider_sync.source_links AS sl ON sl.feature_id = f.feature_id
JOIN provider_sync.source_entities AS se ON se.source_entity_key = sl.source_entity_key
JOIN provider_sync.provider_datasets AS pd ON pd.provider_dataset_id = se.provider_dataset_id
WHERE f.lifecycle_state = 'active'
  AND sl.source_role = 'primary'
  AND pd.provider = :provider
  AND pd.dataset_key = :dataset_key
  AND se.source_entity_type = :source_entity_type
  AND NOT (se.source_entity_id = ANY(CAST(:keys AS text[])))
  -- ADR-121 결정 4: 아직 Feature를 주장하는(철회되지 않은) 다른 primary가 남은 Feature는
  -- 이 원천의 부재로 내리지 않는다. 부재 entity는 이 문장 앞에서 철회로 기록된다
  -- (_MARK_WITHDRAWN_ABSENT_SQL) — 그래서 같은 dataset의 다른 entity라도 snapshot에 있으면
  -- 남기고, 둘 다 빠졌거나 다른 원천이 **먼저** 철회됐으면 내린다(_PRIMARY_STILL_CLAIMED_SQL).
  AND NOT EXISTS (
    {_PRIMARY_STILL_CLAIMED_SQL}
  )
"""


# Step C 폐업/취소 — snapshot 부재 retirement의 inverse. 주어진 source_entity_id
# 집합에 **속하는** primary-source feature를 retired/suppressed로 전이(폐업/취소된
# 인허가·tombstone·철회·코스가 대신한 구간). ADR-017 — place는 무기한 유지, 이미
# retired이면 건너뛴다. ``:keys`` 빈 배열이면 아무 것도 비활성화하지 않는다.
#
# 부재 은퇴(_SOFT_DELETE_NOT_IN_SNAPSHOT_SQL, ADR-121 결정 4)와 같은 규칙: 아직 Feature를
# 주장하는(철회되지 않은) 다른 primary가 남은 Feature(병합 master)는 내리지 않는다 — 한 원천의
# 철회가 다른 원천이 아직 주장하는 Feature를 지우지 않는다(T-HIKE-COURSE-FOLLOWUP b). 대상 entity는
# 이 문장 앞에서 철회로 기록되므로(_MARK_WITHDRAWN_BY_IDS_SQL) 대상 primary가 모두 빠졌거나 다른
# primary가 먼저 철회됐으면 내린다.
# MOIS 승격 제외 철회(retire_features_withdrawn_by_provider)도 이 문장을 쓴다(정본 하나).
_INACTIVATE_BY_ENTITY_IDS_SQL: Final[str] = f"""
SELECT DISTINCT f.feature_id, pd.provider_dataset_id
FROM feature.features AS f
JOIN provider_sync.source_links AS sl ON sl.feature_id = f.feature_id
JOIN provider_sync.source_entities AS se ON se.source_entity_key = sl.source_entity_key
JOIN provider_sync.provider_datasets AS pd ON pd.provider_dataset_id = se.provider_dataset_id
WHERE f.lifecycle_state = 'active'
  AND sl.source_role = 'primary'
  AND pd.provider = :provider
  AND pd.dataset_key = :dataset_key
  AND se.source_entity_type = :source_entity_type
  AND se.source_entity_id = ANY(CAST(:keys AS text[]))
  AND NOT EXISTS (
    {_PRIMARY_STILL_CLAIMED_SQL}
  )
"""


# 과거 보정 — kind='area'인데 경계 geometry가 없는 provider feature만
# retired/suppressed 전이.
# 새 place row와 같은 source_entity_id를 공유할 수 있으므로 entity-id 기반 폐업 메서드를
# 재사용하지 않고 feature kind/geometry 조건을 직접 건다.
#
# **0086 이후 write가 선차단한다** — geometry 없는 area/route bundle은
# ``upsert_feature``가 ``ValueError``로 거부하므로 이 상태는 새로 생기지 않는다.
# 남은 역할은 0086 이전에 적재된 잔재를 한 번 정리하는 것뿐이며, "geometry 없음"은
# 이제 ``features.geom IS NULL``이 아니라 **``feature_areas`` 행 부재**로 판정한다.
_INACTIVATE_GEOMETRYLESS_AREA_BY_SOURCE_SQL: Final[str] = """
SELECT DISTINCT f.feature_id, pd.provider_dataset_id
FROM feature.features AS f
JOIN provider_sync.source_links AS sl ON sl.feature_id = f.feature_id
JOIN provider_sync.source_entities AS se ON se.source_entity_key = sl.source_entity_key
JOIN provider_sync.provider_datasets AS pd ON pd.provider_dataset_id = se.provider_dataset_id
WHERE f.lifecycle_state = 'active'
  AND f.kind = 'area'
  AND NOT EXISTS (
    SELECT 1 FROM feature.feature_areas AS a WHERE a.feature_id = f.feature_id
  )
  AND sl.source_role = 'primary'
  AND pd.provider = :provider
  AND pd.dataset_key = :dataset_key
  AND se.source_entity_type = :source_entity_type
"""


#: 철회 기록(461). 이미 철회된 entity는 처음 시각·사유를 지킨다(매 run 다시 쓰지 않는다).
_MARK_WITHDRAWN_BY_IDS_SQL: Final[str] = """
UPDATE provider_sync.source_entities AS entity
SET withdrawn_at = clock_timestamp(),
    withdrawal_reason = CAST(:reason AS text)
FROM provider_sync.provider_datasets AS dataset
WHERE dataset.provider_dataset_id = entity.provider_dataset_id
  AND dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
  AND dataset.is_active
  AND entity.source_entity_type = :source_entity_type
  AND entity.source_entity_id = ANY(CAST(:keys AS text[]))
  AND entity.withdrawn_at IS NULL
"""

_MARK_WITHDRAWN_ABSENT_SQL: Final[str] = """
UPDATE provider_sync.source_entities AS entity
SET withdrawn_at = clock_timestamp(),
    withdrawal_reason = 'provider_snapshot_absent'
FROM provider_sync.provider_datasets AS dataset
WHERE dataset.provider_dataset_id = entity.provider_dataset_id
  AND dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
  AND dataset.is_active
  AND entity.source_entity_type = :source_entity_type
  AND NOT (entity.source_entity_id = ANY(CAST(:keys AS text[])))
  AND entity.withdrawn_at IS NULL
RETURNING entity.source_entity_key
"""

#: 이번 authoritative snapshot에 **있는** entity(적재된 것 + 주소 검증 drop 등으로 싣지 못한
#: ``retained``)의 부재 철회를 푼다 — 적재되지 않은 행은 upsert를 지나지 않아 풀리지 않는다
#: (#1575 재리뷰 D2). 명시 철회(tombstone·폐업·승격 제외·코스 대체)는 snapshot 존재로 풀지 않는다
#: — 그것은 다시 적재(관측)될 때만 풀린다.
_CLEAR_ABSENT_WITHDRAWAL_PRESENT_SQL: Final[str] = """
UPDATE provider_sync.source_entities AS entity
SET withdrawn_at = NULL,
    withdrawal_reason = NULL
FROM provider_sync.provider_datasets AS dataset
WHERE dataset.provider_dataset_id = entity.provider_dataset_id
  AND dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
  AND dataset.is_active
  AND entity.source_entity_type = :source_entity_type
  AND entity.source_entity_id = ANY(CAST(:keys AS text[]))
  AND entity.withdrawal_reason = 'provider_snapshot_absent'
"""

#: 남김 판정의 근거 — 이 scope의 철회된 entity를 primary로 가졌지만 아직 active인 Feature와,
#: 그것을 지키는(철회되지 않은) 다른 primary entity. 로그로 남긴다(표본 20건 + 총수).
#: 이번 호출의 entity key만 PK로 본다 — 명시 철회는 대상 key, 부재는 이번에 철회로 기록한 key
#: (dataset 전체를 훑지 않는다, #1575 재리뷰).
_KEPT_BY_CLAIMING_PRIMARY_SQL: Final[str] = """
SELECT CAST(f.feature_id AS text) AS feature_id,
       array_agg(DISTINCT other.source_entity_key ORDER BY other.source_entity_key)
           AS claimed_by,
       count(*) OVER () AS kept_total
FROM provider_sync.source_entities AS se
JOIN provider_sync.source_links AS sl
  ON sl.source_entity_key = se.source_entity_key AND sl.source_role = 'primary'
JOIN feature.features AS f ON f.feature_id = sl.feature_id
JOIN provider_sync.source_links AS other
  ON other.feature_id = f.feature_id
 AND other.source_role = 'primary'
 AND other.source_entity_key <> sl.source_entity_key
JOIN provider_sync.source_entities AS other_entity
  ON other_entity.source_entity_key = other.source_entity_key
 AND other_entity.withdrawn_at IS NULL
JOIN provider_sync.provider_datasets AS other_dataset
  ON other_dataset.provider_dataset_id = other_entity.provider_dataset_id
 AND other_dataset.is_active
WHERE f.lifecycle_state = 'active'
  AND se.source_entity_key = ANY(CAST(:entity_keys AS text[]))
  AND se.withdrawn_at IS NOT NULL
GROUP BY f.feature_id
ORDER BY f.feature_id
LIMIT 20
"""


async def _log_kept_by_claiming_primary(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    entity_keys: Sequence[str],
) -> None:
    """철회됐지만 다른 원천이 아직 주장해 남긴 Feature를 근거(지키는 entity)와 함께 로그로 남긴다.

    ``entity_keys``는 이번 호출이 다룬 entity의 ``source_entity_key``다(PK 조회).
    """
    if not entity_keys:
        return
    rows = (
        await session.execute(
            text(_KEPT_BY_CLAIMING_PRIMARY_SQL), {"entity_keys": list(entity_keys)}
        )
    ).mappings().all()
    if rows:
        _LOG.info(
            "%s/%s(%s): 철회됐지만 다른 primary가 아직 주장해 남긴 Feature %d건(표본 %s)",
            provider,
            dataset_key,
            source_entity_type,
            int(rows[0]["kept_total"]),
            [(row["feature_id"], list(row["claimed_by"])) for row in rows],
        )


@dataclass(frozen=True)
class FeatureLoadResult:
    """``load_bundles`` 적재 결과 카운트 (docs/architecture/backend-package.md §1.3).

    - ``features_inserted`` / ``features_updated`` — feature upsert 신규/갱신.
    - ``source_records_inserted`` — 신규 source_record (재적재 시 0).
    - ``source_links_inserted`` / ``source_links_updated`` — link upsert.
    - ``bundles_total`` — 입력 bundle 수.
    """

    bundles_total: int = 0
    features_inserted: int = 0
    features_updated: int = 0
    source_records_inserted: int = 0
    source_links_inserted: int = 0
    source_links_updated: int = 0
    curation_input_member_count: int | None = None
    curation_input_set_hash: str | None = None
    #: 지오코딩 스탬프를 쓴 행(ADR-109 결정 1).
    geo_stamps_written: int = 0
    #: payload는 그대로인데 스탬프가 낡아(stale) 새 geo 값으로 다시 쓴 행.
    geo_stale_rewritten: int = 0
    #: stale이었지만 새 geo 값이 저장값과 같아 ``features``를 쓰지 않고 스탬프만 전진한 행.
    geo_stale_unchanged: int = 0
    #: 빈 답 가드로 주소 열을 덮지 않고 스탬프도 찍지 않은 행.
    geo_empty_guarded: int = 0
    #: ``address_override_geo_stale`` finding을 새로 남긴 행.
    geo_override_stale_findings: int = 0
    #: stale 행에서 같은 법정동인데 새 답이 잃은 geo 전용 필드를 저장값으로 지킨 행.
    geo_partial_kept: int = 0
    #: provider가 더는 Feature로 내지 않아 같은 transaction에서 retired로 내린 Feature
    #: (``retire_features_withdrawn_by_provider`` — MOIS 승격 제외 업태·가려진 숙박 record).
    withdrawn_retired: int = 0
    #: 장소가 채워져 새 Feature가 된 행사의 옛 격리 Feature를 같은 transaction에서 내린 수.
    superseded_retired: int = 0
    #: 이 원천이 그 Feature의 대표가 아니라 base 대신 보조 관측으로 간 쓰기(ADR-133 결정 1·6 —
    #: claim Feature와 fan-out 대상 모두). ``features_updated``에 세지 않는다.
    secondary_observed: int = 0
    #: 적재 끝 재투영 drain(ADR-133 결정 5) — 새 대표의 관측으로 base를 다시 쓴 Feature.
    base_reprojected: int = 0
    #: 같은 drain에서 대표 관측이 없거나 head가 아니라 건너뛴 Feature(다음 관측이 쓴다).
    base_reprojection_skipped: int = 0
    #: 같은 drain에서 재투영이 실패해 대기열에 남긴 Feature(적재는 계속된다).
    base_reprojection_failed: int = 0

    def merge(self, other: FeatureLoadResult) -> FeatureLoadResult:
        """두 결과 카운트를 합산 (streaming 배치 적재 누적용)."""
        return FeatureLoadResult(
            bundles_total=self.bundles_total + other.bundles_total,
            features_inserted=self.features_inserted + other.features_inserted,
            features_updated=self.features_updated + other.features_updated,
            source_records_inserted=(self.source_records_inserted + other.source_records_inserted),
            source_links_inserted=(self.source_links_inserted + other.source_links_inserted),
            source_links_updated=(self.source_links_updated + other.source_links_updated),
            curation_input_member_count=(
                other.curation_input_member_count
                if other.curation_input_member_count is not None
                else self.curation_input_member_count
            ),
            curation_input_set_hash=(
                other.curation_input_set_hash
                if other.curation_input_set_hash is not None
                else self.curation_input_set_hash
            ),
            geo_stamps_written=self.geo_stamps_written + other.geo_stamps_written,
            geo_stale_rewritten=self.geo_stale_rewritten + other.geo_stale_rewritten,
            geo_stale_unchanged=self.geo_stale_unchanged + other.geo_stale_unchanged,
            geo_empty_guarded=self.geo_empty_guarded + other.geo_empty_guarded,
            geo_override_stale_findings=(
                self.geo_override_stale_findings + other.geo_override_stale_findings
            ),
            geo_partial_kept=self.geo_partial_kept + other.geo_partial_kept,
            withdrawn_retired=self.withdrawn_retired + other.withdrawn_retired,
            superseded_retired=self.superseded_retired + other.superseded_retired,
            secondary_observed=self.secondary_observed + other.secondary_observed,
            base_reprojected=self.base_reprojected + other.base_reprojected,
            base_reprojection_skipped=(
                self.base_reprojection_skipped + other.base_reprojection_skipped
            ),
            base_reprojection_failed=(
                self.base_reprojection_failed + other.base_reprojection_failed
            ),
        )


async def capture_provider_curation_input(
    session: AsyncSession, *, provider: str, dataset_key: str
) -> FeatureLoadResult:
    """현재 transaction이 쓴 source head/link 집합의 causal seal을 반환한다."""

    row = (
        await session.execute(
            text(
                """
                SELECT input.input_member_count, input.source_input_set_hash
                FROM provider_sync.provider_datasets AS dataset
                CROSS JOIN LATERAL feature.current_provider_curation_input_set(
                  dataset.provider_dataset_id
                ) AS input
                WHERE dataset.provider = :provider
                  AND dataset.dataset_key = :dataset_key
                """
            ),
            {"provider": provider, "dataset_key": dataset_key},
        )
    ).mappings().one()
    return FeatureLoadResult(
        curation_input_member_count=int(row["input_member_count"]),
        curation_input_set_hash=str(row["source_input_set_hash"]),
    )


FeatureBatchItemState = Literal[
    "found",
    "retired",
    "suppressed",
    "missing",
    "unchanged",
]


@dataclass(frozen=True)
class FeatureBatchItemRow:
    """service batch의 상태 판정과 공개 ``trip_card`` projection.

    ``feature_uuid``는 T-VN-32B UUID 정본 병행 노출(additive) — base row가 있는
    상태(found/retired/suppressed/unchanged)에서 채워지고 missing이면 ``None``.
    """

    feature_id: str
    state: FeatureBatchItemState
    row_revision: int | None
    trip_card: dict[str, Any] | None
    feature_uuid: str | None = None


@dataclass(frozen=True)
class EnrichmentLoadResult:
    """enrichment(``SourceRecord`` + ``SourceLink``) 적재 카운트.

    feature를 만들지 않는 2차 enrichment(visitkorea 등)용. ``load_bundles``의
    ``FeatureLoadResult``와 달리 feature 카운트가 없다.
    """

    enrichments_total: int = 0
    source_records_inserted: int = 0
    source_links_inserted: int = 0
    source_links_updated: int = 0

    def merge(self, other: EnrichmentLoadResult) -> EnrichmentLoadResult:
        return EnrichmentLoadResult(
            enrichments_total=self.enrichments_total + other.enrichments_total,
            source_records_inserted=(self.source_records_inserted + other.source_records_inserted),
            source_links_inserted=(self.source_links_inserted + other.source_links_inserted),
            source_links_updated=(self.source_links_updated + other.source_links_updated),
        )


async def load_source_record_links(
    session: AsyncSession,
    pairs: Iterable[tuple[SourceRecord, SourceLink]],
) -> EnrichmentLoadResult:
    """``(SourceRecord, SourceLink)`` 쌍을 적재한다(enrichment 등 — feature 미생성).

    각 쌍은 ``upsert_source_record`` → ``upsert_source_link`` 순. ``source_link``의
    ``feature_id`` FK가 **이미 존재**해야 한다(1차 source가 먼저 적재돼 있어야 함).
    commit/rollback은 호출자(`AsyncKorTravelMapClient.load_enrichment_links`) 책임.
    """
    await lock_feature_curation_write(session)
    result = EnrichmentLoadResult()
    for record, link in pairs:
        record_inserted = await upsert_source_record(session, record)
        link_inserted = await upsert_source_link(session, link)
        result = result.merge(
            EnrichmentLoadResult(
                enrichments_total=1,
                source_records_inserted=int(record_inserted),
                source_links_inserted=int(link_inserted),
                source_links_updated=int(not link_inserted),
            )
        )
    return result


@dataclass(frozen=True)
class NearbyFeatureRow:
    """외부 POI/cache target 주변 feature summary row.

    ``feature_uuid``는 T-VN-32B UUID 정본 병행 노출(additive).
    """

    feature_id: str
    kind: str
    name: str
    category: str
    lon: float
    lat: float
    distance_m: float
    primary_provider: str | None
    primary_dataset_key: str | None
    last_updated_at: datetime
    feature_uuid: str | None = None
    attribute_codes: tuple[str, ...] = ()
    """공개 장소 속성 코드(ADR-121, 코드 오름차순)."""


@dataclass(frozen=True)
class FeatureSearchRow:
    """사용자 feature 검색 결과 summary row.

    ``feature_uuid``는 T-VN-32B UUID 정본 병행 노출(additive).
    """

    feature_id: str
    kind: str
    name: str
    category: str
    lon: float | None
    lat: float | None
    marker_icon: str | None
    marker_color: str | None
    score: float | None = None
    score_cursor: str | None = None
    feature_uuid: str | None = None
    rank: int | None = None
    """q 검색 순위(작을수록 앞). bbox만 쓴 검색은 ``None``."""
    attribute_codes: tuple[str, ...] = ()
    """공개 장소 속성 코드(ADR-121, 코드 오름차순)."""


@dataclass(frozen=True)
class FeatureSearchPage:
    """사용자 feature 검색 keyset page."""

    items: tuple[FeatureSearchRow, ...]
    next_cursor: str | None
    total_count: int | None = None


@dataclass(frozen=True)
class NearbyFeaturePage:
    """주변 feature keyset page."""

    items: tuple[NearbyFeatureRow, ...]
    next_cursor: str | None


#: geometry가 필수인 kind — subtype ``geom``이 NOT NULL이라 WKT 없이는 행을
#: 만들 수 없다(0086). ``feature_subtype._GEOM_EXPR``와 같은 집합이다.
def _feature_params(feature: Feature) -> dict[str, Any]:
    """``Feature`` DTO → procedure/non-axis core bind params.

    ``geom_wkt``은 core 컬럼이 아니라 route/area **subtype** upsert의 바인딩이다
    (``feature_subtype.subtype_upsert_sql``이 같은 이름의 파라미터를 쓴다).
    """
    coord = feature.coord
    addr = feature.address
    return {
        # T-VN-39/ADR-098: 이 값은 더 이상 identity가 아니라 **alias**다. wrapper가
        # `(provider_dataset_id, kind, natural_key)`로 uuid를 claim하고, 이 문자열은
        # 그 Feature의 legacy 주소로 `feature_aliases`에 append된다. 재분류로 값이
        # 바뀌면 alias가 한 행 늘 뿐 Feature는 갈라지지 않는다.
        "feature_id": feature.feature_id,
        "kind": feature.kind.value,
        "name": feature.name,
        "category": feature.category,
        "lon": float(coord.lon) if coord is not None else None,
        "lat": float(coord.lat) if coord is not None else None,
        "coord_precision_digits": feature.coord_precision_digits,
        "geom_wkt": feature.geom,
        "address": addr.model_dump_json(),
        "legal_dong_code": addr.bjd_code,
        "road_name_code": addr.road_name_code,
        "road_address_management_no": addr.road_address_management_no,
        "admin_dong_code": addr.admin_dong_code,
        "sido_code": addr.sido_code,
        "sigungu_code": addr.sigungu_code,
        "urls": feature.urls.model_dump_json(),
        "marker_icon": feature.marker_icon,
        "marker_color": feature.marker_color,
        "parent_feature_id": feature.parent_feature_id,
        "sibling_group_id": feature.sibling_group_id,
        "raw_refs": _dump_raw_refs(feature),
        "created_at": feature.created_at,
        "updated_at": feature.updated_at,
    }


def _provider_feature_payload(params: Mapping[str, Any]) -> str:
    """Create procedure에 넘길 provider core payload JSON을 만든다.

    세 축은 state procedure의 별도 인자이며 core payload에 넣지 않는다.
    ``geom_wkt``도 typed subtype 전용 바인딩이라 core
    procedure payload가 아니다.
    """
    payload = {
        key: (
            json.loads(value)
            if key in {"address", "urls", "raw_refs"} and isinstance(value, str)
            else value
        )
        for key, value in params.items()
        if key
        not in {
            "geom_wkt",
            "created_at",
            "updated_at",
        }
    }
    return json.dumps(payload, ensure_ascii=False, default=str)


_PATCH_JSON_COLUMNS: Final[frozenset[str]] = frozenset(
    {
        "address",
        "urls",
        "raw_refs",
        "business_hours",
        "facility_info",
        "reviews_link",
        "payload",
        "opening_hours",
    }
)


def _field_value_json_default(value: object) -> object:
    """field ledger 값 직렬화 — ``Decimal``은 JSON **number**로 낸다.

    ``ops.feature_override_field_paths``의 ``numeric`` field(``route.total_distance_meters``·
    ``area.area_square_meters``)는 ``jsonb_typeof = 'number'``를 요구한다. 기본 ``default=str``은
    ``Decimal``을 문자열로 내 ``base JSON value does not match registry type``으로 적재가 죽는다
    (ADR-128에서 route 거리를 처음 채우며 드러났다). 정수면 ``int``, 아니면 ``float`` — 저장
    값은 이미 소수 한두 자리로 반올림돼 있어 float 왕복이 같은 10진 표기를 낸다.
    """
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"field 값이 유한한 수가 아니다: {value!r}")
        return int(value) if value == value.to_integral_value() else float(value)
    return str(value)


def _provider_field_patch_payload(
    feature: Feature,
    *,
    feature_uuid: str,
    parent_feature_id: str | None,
) -> tuple[str, str]:
    """Provider DTO를 registry의 고정 field path 입력으로 낮춘다.

    이 함수는 registry를 읽어 SQL을 조립하지 않는다. 물리 column/path의 대응은
    0099 migration의 static assignment와 같은 고정 목록이며, runtime JSON은 오직
    value container다. 신규 insert의 subtype은 FK 순서상 먼저 생성하지만 existing
    provider refresh는 이 payload를 provider materializer만 거쳐 갱신한다.
    """

    params = _feature_params(feature)
    # T-VN-39: registry의 `core.parent_feature_id`는 프로시저 안에서
    # `NULLIF(p_values ->> 'core.parent_feature_id','')::uuid`로 착지한다
    # (`alembic/head-schema.sql:916`). provider DTO가 든 것은 부모의 legacy
    # **주소**이므로 호출부가 이미 푼 정본 키로 갈아 끼운다.
    params["parent_feature_id"] = parent_feature_id
    values: dict[str, Any] = {
        f"core.{key}": (
            json.loads(value)
            if key in _PATCH_JSON_COLUMNS and isinstance(value, str)
            else value
        )
        for key, value in params.items()
        if key
        in {
            "name",
            "category",
            "coord_precision_digits",
            "address",
            "legal_dong_code",
            "road_name_code",
            "road_address_management_no",
            "admin_dong_code",
            "sido_code",
            "sigungu_code",
            "urls",
            "marker_icon",
            "marker_color",
            "parent_feature_id",
            "sibling_group_id",
            "raw_refs",
        }
    }
    # ``null``은 관측에서 field를 빼는 뜻이 아니다. provider가 좌표를 제거한
    # observation도 base ledger와 effective core에 명시적으로 물화해야 한다.
    geometry_wkt: dict[str, str | None] = {
        "core.coord": (
            f"POINT({float(feature.coord.lon)} {float(feature.coord.lat)})"
            if feature.coord is not None
            else None
        )
    }

    subtype = subtype_params(
        feature_id=feature.feature_id,
        kind=feature.kind.value,
        detail=feature.detail,
    )
    if subtype is not None:
        for column, value in subtype.items():
            if column in {"feature_id", "feature_uuid", "kind"}:
                continue
            values[f"{feature.kind.value}.{column}"] = (
                json.loads(value)
                if column in _PATCH_JSON_COLUMNS and isinstance(value, str)
                else value
            )
    if feature.kind.value in {"route", "area"}:
        assert feature.geom is not None
        geometry_wkt[f"{feature.kind.value}.geom"] = feature.geom
    return (
        json.dumps(values, ensure_ascii=False, default=_field_value_json_default),
        json.dumps(geometry_wkt, ensure_ascii=False),
    )


async def _apply_provider_feature_field_patch(
    session: AsyncSession,
    feature: Feature,
    *,
    feature_uuid: str,
    provider_dataset_id: int,
    source_membership: _ProviderSourceMembership,
    expected_row_revision: int,
) -> _ProviderPatchOutcome:
    """Existing provider Feature를 field-level base/effective procedure로 갱신한다.

    돌려주는 값은 claim Feature 쓰기의 결과이고, fan-out(ADR-133 결정 6) 대상 중 보조 관측으로 간
    쓰기 수를 ``fanout_secondary``에 담는다.
    """

    parent_feature_id: str | None = feature.parent_feature_id
    if parent_feature_id:
        parents = await resolve_canonical_feature_ids(session, [parent_feature_id])
        parent_feature_id = parents[parent_feature_id]
    values, geometry_wkt = _provider_field_patch_payload(
        feature, feature_uuid=feature_uuid, parent_feature_id=parent_feature_id
    )
    outcome = await _apply_provider_field_values(
        session,
        # T-VN-39: 프로시저는 `CAST(:feature_id AS uuid)`로 받는다. `feature.feature_id`는
        # provider 라이브러리가 유도한 legacy `f_*`라 여기서 22P02다 — **정본 키는 이미
        # 인자로 들어와 있다**(claim 축이 풀어 준 값). 기존 Feature 갱신 경로 전량이
        # 이 한 줄에서 죽었고, SQL의 모양은 옳으므로 head 오라클이 볼 수 없었다.
        feature_id=feature_uuid,
        provider_dataset_id=provider_dataset_id,
        source_membership=source_membership,
        expected_row_revision=expected_row_revision,
        values=values,
        geometry_wkt=geometry_wkt,
    )
    fanout_secondary = await _fan_out_provider_field_values(
        session,
        claim_feature_id=feature_uuid,
        feature_kind=feature.kind.value,
        provider_dataset_id=provider_dataset_id,
        source_membership=source_membership,
        values=values,
        geometry_wkt=geometry_wkt,
    )
    return replace(outcome, fanout_secondary=fanout_secondary)


_DRAIN_BASE_REPROJECTION_SQL: Final[str] = """
CALL feature.drain_feature_base_reprojection(CAST(:limit AS integer), NULL, NULL, NULL)
"""

#: 한 번에 비우는 대기 Feature 수. 대표 교체는 병합·철회·연결 삭제·dataset 비활성뿐이라 보통
#: 0~몇 건이다.
_DRAIN_BASE_REPROJECTION_LIMIT: Final[int] = 10000


@dataclass(frozen=True)
class BaseReprojectionDrain:
    """재투영 대기열 한 번 비운 결과(ADR-133 결정 5)."""

    #: 새 대표의 관측으로 base를 다시 쓴 Feature.
    reprojected: int = 0
    #: 대표 관측이 없거나 head가 아니라 건너뛴 Feature — 대기 행은 지워지고 다음 관측이 쓴다.
    skipped: int = 0
    #: 재투영이 실패해 대기열에 남긴 Feature(``attempts``·``last_error`` 기록, writer는 계속).
    failed: int = 0

    @property
    def total(self) -> int:
        return self.reprojected + self.skipped + self.failed

    def as_load_result(self) -> FeatureLoadResult:
        return FeatureLoadResult(
            base_reprojected=self.reprojected,
            base_reprojection_skipped=self.skipped,
            base_reprojection_failed=self.failed,
        )


@dataclass(frozen=True, slots=True)
class BaseReprojectionBacklog:
    """재투영 대기열의 상태. ``held``는 다섯 번 실패해 하루에 한 번만 다시 시도하는 행 수다."""

    queued: int
    held: int
    oldest_age_seconds: int


async def read_base_reprojection_backlog(session: AsyncSession) -> BaseReprojectionBacklog:
    """대기열의 행 수, 보류 수, 가장 오래된 행의 나이. 읽기 전용."""
    row = (
        await session.execute(
            text(
                "SELECT count(*) AS queued, count(*) FILTER (WHERE attempts >= 5) AS held, "
                "       COALESCE(EXTRACT(EPOCH FROM now() - min(queued_at)), 0) AS oldest "
                "FROM feature.feature_base_reprojection_queue"
            )
        )
    ).mappings().one()
    return BaseReprojectionBacklog(
        queued=int(row["queued"]), held=int(row["held"]), oldest_age_seconds=int(row["oldest"])
    )


async def drain_base_reprojection(
    session: AsyncSession, *, caller: str = "writer"
) -> BaseReprojectionDrain:
    """대표 원천이 바뀐 Feature의 base를 새 대표의 관측으로 다시 투영한다(ADR-133 결정 5).

    대표가 바뀌면 DB 행 trigger가 Feature를 대기열(``feature.feature_base_reprojection_queue``)에
    넣는다. 재투영은 protocol gate P를 맨 먼저 잡아야 해서 trigger가 아니라 P를 쥔 writer
    (적재·재관측·은퇴·병합)가 transaction 끝에서 이것으로 한다. 다른 경로(관리자 SQL procedure 등)가
    쌓은 것도 함께 비운다. 대기열이 비었으면 PK 색인 조회 한 번이다. 항목 하나의 실패는 그 항목만
    되돌리고 대기열에 남긴다(procedure의 서브트랜잭션) — writer는 계속된다. 무언가 처리했으면
    ``caller``와 함께 로그를 남긴다(실패가 있으면 WARNING). commit은 호출자 책임.
    """

    await lock_feature_curation_write(session)
    row = (
        await session.execute(
            text(_DRAIN_BASE_REPROJECTION_SQL), {"limit": _DRAIN_BASE_REPROJECTION_LIMIT}
        )
    ).mappings().one()
    drained = BaseReprojectionDrain(
        reprojected=int(row["o_reprojected"]),
        skipped=int(row["o_skipped"]),
        failed=int(row["o_failed"]),
    )
    if drained.failed:
        _LOG.warning(
            "base 재투영 대기열(%s): 재투영 %d · 건너뜀 %d · 실패 %d — 실패 항목은 "
            "feature.feature_base_reprojection_queue의 last_error를 본다(ADR-133)",
            caller,
            drained.reprojected,
            drained.skipped,
            drained.failed,
        )
    elif drained.total:
        _LOG.info(
            "base 재투영 대기열(%s): 재투영 %d · 건너뜀 %d",
            caller,
            drained.reprojected,
            drained.skipped,
        )
    return drained


#: 이 원천이 primary로 붙은 **다른** Feature(같은 kind). 병합은 연결만 master로 옮기고 claim은
#: loser에 남긴다(claim은 INSERT 전용) — 그래서 병합된 원천의 관측은 claim이 가리키는 loser에만
#: 닿고 master에는 닿지 않았다(prod 2026-11-29: 비대표 primary 819건 중 818건). ADR-133 결정 5.
_OTHER_PRIMARY_FEATURES_SQL: Final[str] = """
SELECT CAST(link.feature_id AS text) AS feature_id, f.row_revision
FROM provider_sync.source_links AS link
JOIN feature.features AS f ON f.feature_id = link.feature_id
WHERE link.source_entity_key = :source_entity_key
  AND link.source_role = 'primary'
  AND link.feature_id <> CAST(:feature_id AS uuid)
  AND f.kind = :feature_kind
ORDER BY link.feature_id
"""


async def _fan_out_provider_field_values(
    session: AsyncSession,
    *,
    claim_feature_id: str,
    feature_kind: str,
    provider_dataset_id: int,
    source_membership: _ProviderSourceMembership,
    values: str,
    geometry_wkt: str,
) -> int:
    """같은 관측을 이 원천이 primary로 붙은 다른 Feature에도 보낸다(ADR-133 결정 6).

    받는 쪽에서 무엇이 되는지는 procedure가 정한다 — 그 Feature의 대표 원천이면 base·effective,
    아니면 원천별 보조 관측(``feature.feature_secondary_source_fields``). 원천이 Feature 하나에만
    붙은 보통의 경우(전부의 99.8%)는 색인 조회 한 번으로 끝난다. 돌려주는 값은 보조 관측으로 간
    쓰기 수다.
    """

    targets = (
        await session.execute(
            text(_OTHER_PRIMARY_FEATURES_SQL),
            {
                "source_entity_key": source_membership.source_entity_key,
                "feature_id": claim_feature_id,
                "feature_kind": feature_kind,
            },
        )
    ).mappings().all()
    secondary = 0
    for target in targets:
        outcome = await _apply_provider_field_values(
            session,
            feature_id=str(target["feature_id"]),
            provider_dataset_id=provider_dataset_id,
            source_membership=source_membership,
            expected_row_revision=int(target["row_revision"]),
            values=values,
            geometry_wkt=geometry_wkt,
        )
        secondary += int(outcome.diverted)
    return secondary


@dataclass(frozen=True)
class _ProviderPatchOutcome:
    """provider patch procedure 한 번의 결과."""

    row_revision: int
    #: procedure의 ``o_applied_field_count``. 0이면 이 원천이 그 Feature의 대표가 아니라 관측이
    #: base 대신 보조 관측으로 갔다(ADR-133 결정 1). 값을 주지 않는 옛 호출 모양이면 None.
    applied_field_count: int | None
    #: 같은 관측의 fan-out(ADR-133 결정 6) 중 보조 관측으로 간 쓰기 수.
    fanout_secondary: int = 0
    #: procedure가 base 값을 하나도 바꾸지 않아 Feature를 다시 쓰지 않았다(474 — revision 그대로).
    unchanged: bool = False

    @property
    def diverted(self) -> bool:
        """base·effective를 쓰지 않고 보조 관측으로 갔는가."""
        return self.applied_field_count == 0

    @property
    def secondary_observed(self) -> int:
        """claim Feature와 fan-out을 합한 보조 관측 쓰기 수."""
        return int(self.diverted) + self.fanout_secondary


async def _apply_provider_field_values(
    session: AsyncSession,
    *,
    feature_id: str,
    provider_dataset_id: int,
    source_membership: _ProviderSourceMembership,
    expected_row_revision: int,
    values: str,
    geometry_wkt: str,
) -> _ProviderPatchOutcome:
    """정규 provider observation에서 만든 registry JSON을 한 번 물화한다."""

    row = (
        await session.execute(
            text(_APPLY_PROVIDER_FIELD_PATCH_SQL),
            {
                "feature_id": feature_id,
                "provider_dataset_id": provider_dataset_id,
                "source_entity_key": source_membership.source_entity_key,
                "source_record_key": source_membership.source_record_key,
                "expected_row_revision": expected_row_revision,
                "values": values,
                "geometry_wkt": geometry_wkt,
            },
        )
    ).mappings().one()
    if str(row["o_feature_id"]) != feature_id:
        raise RuntimeError("provider field patch returned a different Feature identity")
    applied = row.get("o_applied_field_count")
    row_revision = int(row["o_row_revision"])
    return _ProviderPatchOutcome(
        row_revision=row_revision,
        applied_field_count=None if applied is None else int(applied),
        # 대표가 아닌 원천(보조 관측)도 revision이 그대로지만 그것은 ``diverted``가 따로 센다.
        unchanged=row_revision == expected_row_revision and applied != 0,
    )


def _provider_state_context(
    *,
    provider_dataset_id: int,
    reason_code: str,
    source_membership: _ProviderSourceMembership,
    transition_kind: Literal["provider_sync"] = "provider_sync",
    causation_ref: str | None = None,
) -> str:
    """DB가 검증할 provider source membership을 포함한 audit context를 만든다.

    ``causation_ref``는 audit 행에 그대로 남는 자유 문자열이다 — 행사 필수 정보 격리·해제는
    어떤 필드가 비었는지/채워졌는지를 JSON 문자열로 싣는다(T-EVENT-QUARANTINE-RELEASE).
    """
    context: dict[str, Any] = {
        "transition_kind": transition_kind,
        "reason_code": reason_code,
        "provider_dataset_id": provider_dataset_id,
        "source_entity_key": source_membership.source_entity_key,
        "source_record_key": source_membership.source_record_key,
    }
    if causation_ref is not None:
        context["causation_ref"] = causation_ref
    return json.dumps(context, ensure_ascii=False)


#: 기간·장소가 없는 행사의 provider 격리 사유(#1447). 원천이 채우면 이 사유의 격리만 자동으로
#: 풀린다(T-EVENT-QUARANTINE-RELEASE, ``docs/architecture/provider-contract.md`` §7.1).
EVENT_REQUIRED_DETAILS_REASON: Final[str] = "provider_event_required_details_v1"
#: 위 격리를 원천 보완으로 푼 전이의 사유.
EVENT_REQUIRED_DETAILS_RELEASE_REASON: Final[str] = "provider_event_required_details_released_v1"
#: :func:`kortravelmap.core.events.has_required_event_details`와 같은 필수 필드(순서 고정).
_EVENT_REQUIRED_DETAIL_FIELDS: Final[tuple[str, ...]] = ("starts_on", "ends_on", "venue_name")


def _missing_event_detail_fields(values: Mapping[str, Any] | None) -> list[str]:
    """행사 필수 필드 중 빈 것 — 공백뿐인 장소도 빈 것이다(``has_required_event_details``)."""
    if values is None:
        return list(_EVENT_REQUIRED_DETAIL_FIELDS)
    return [
        field for field in _EVENT_REQUIRED_DETAIL_FIELDS
        if not (str(values.get(field) or "").strip())
    ]


def _event_detail_causation(**fields: object) -> str:
    """격리·해제 audit의 ``causation_ref`` — 키 순서를 고정한 JSON 문자열."""
    return json.dumps(fields, ensure_ascii=False, sort_keys=True)


def _provider_initial_state_context(
    feature: Feature,
    initial_state: ProviderFeatureState,
    *,
    provider_dataset_id: int,
    source_membership: _ProviderSourceMembership,
) -> str:
    """provider 첫 생성 전이의 context — 필수 정보 없는 행사 격리는 그 사유로 남긴다.

    변환(``krheritage``·``visitkorea`` 축제)이 행사를 격리 상태로 내는 것은 필수 정보 결손뿐이다.
    그 생성 전이를 일반 ``provider_initial``로 남기면 원천이 나중에 채워도 자동 해제가 이 격리를
    알아보지 못한다 — 재투영 경로가 쓰는 사유와 같은 코드로 남긴다.
    """
    detail = feature.detail
    if (
        initial_state.quality_state == "quarantined"
        and feature.kind.value == "event"
        and isinstance(detail, EventDetail)
        and not has_required_event_details(detail)
    ):
        missing = _missing_event_detail_fields({
            "starts_on": detail.starts_on, "ends_on": detail.ends_on,
            "venue_name": detail.venue_name,
        })
        return _provider_state_context(
            provider_dataset_id=provider_dataset_id,
            reason_code=EVENT_REQUIRED_DETAILS_REASON,
            source_membership=source_membership,
            causation_ref=_event_detail_causation(missing_fields=missing),
        )
    return _provider_state_context(
        provider_dataset_id=provider_dataset_id,
        reason_code="provider_initial",
        source_membership=source_membership,
    )


def _dump_raw_refs(feature: Feature) -> str:
    """``feature.raw_refs`` (list[RawDataRef]) → JSONB array 문자열."""
    import json

    return json.dumps(
        [ref.model_dump(mode="json") for ref in feature.raw_refs],
        ensure_ascii=False,
    )


def _source_record_params(
    record: SourceRecord, *, provider_dataset_id: int
) -> dict[str, Any]:
    import json

    return {
        "source_record_key": record.source_record_key,
        "source_entity_key": _make_source_entity_key(
            provider=record.provider,
            dataset_key=record.dataset_key,
            source_entity_type=record.source_entity_type,
            source_entity_id=record.source_entity_id,
        ),
        "provider_dataset_id": provider_dataset_id,
        "provider": record.provider,
        "dataset_key": record.dataset_key,
        "source_entity_type": record.source_entity_type,
        "source_entity_id": record.source_entity_id,
        "raw_data": json.dumps(record.raw_data, ensure_ascii=False, default=str),
        "raw_payload_hash": record.raw_payload_hash,
        "fetched_at": record.fetched_at,
        "imported_at": record.imported_at,
        "observed_at": record.imported_at,
        "expires_at": record.expires_at,
    }


def _make_source_entity_key(
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    source_entity_id: str,
) -> str:
    """Migration과 동일한 provider entity 결정키(``se_`` + SHA-256)."""

    raw = f"{provider}|{dataset_key}|{source_entity_type}|{source_entity_id}"
    return "se_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _source_link_params(
    link: SourceLink, *, feature_id: str | None = None, source_record_key: str | None = None
) -> dict[str, Any]:
    return {
        "feature_id": feature_id if feature_id is not None else link.feature_id,
        "source_record_key": source_record_key or link.source_record_key,
        "source_role": link.source_role.value,
        "match_method": link.match_method,
        "confidence": link.confidence,
        "created_at": link.created_at,
    }


async def _upsert_feature_subtype(
    session: AsyncSession,
    feature: Feature,
    *,
    stored_feature_uuid: str,
    geom_wkt: str | None,
) -> None:
    """kind별 typed subtype upsert (core upsert와 **같은 트랜잭션**).

    subtype 행이 참조하는 identity는 core의 ``feature_id``(uuid) 하나뿐이다 —
    T-VN-39 재키(309)가 subtype의 identity 사본 컬럼과 ``fk_*_identity_pair`` FK를
    함께 없앴으므로 재계산할 파생 identity 자체가 존재하지 않는다.

    그 하나가 ``stored_feature_uuid``다. ``feature.feature_id``는 provider
    라이브러리가 유도한 legacy **주소**이고 subtype 컬럼은 uuid이므로 그것을 넣으면
    22P02다 — 신규 provider Feature 적재 **전량**이 여기서 죽었다. 형제 갈래
    (`_apply_provider_feature_field_patch`, 기존 Feature 갱신)가 같은 실수를 갖고
    있었고 둘 다 같은 커밋에서 고쳤다. 다른 호출부 셋
    (`admin_feature_repo`·`curation_repo`·`feature_request_repo`)은 처음부터
    정본 키를 넘긴다.
    """
    await write_subtype(
        session,
        feature_id=stored_feature_uuid,
        kind=feature.kind.value,
        detail=feature.detail,
        geom_wkt=geom_wkt,
    )


async def upsert_feature(
    session: AsyncSession,
    feature: Feature,
    *,
    provider_dataset_id: int,
    source_membership: _ProviderSourceMembership,
) -> bool:
    """provider Feature를 procedure와 typed subtype으로 적재한다.

    ``coord_5179``는 STORED generated이라 INSERT/UPDATE 대상에서 제외 (ADR-012).

    T-VN-39(309): identity 사본 컬럼 ``features.feature_uuid``와 그 fill 트리거는
    재키가 없앴다. 정본 키는 wrapper가 ``(provider_dataset_id, feature_kind,
    natural_key)``로 claim해 ``o_feature_id``로 돌려주는 ``feature_id``(uuid)
    하나이고, claim과 core 결과의 일치는 DB 안에서 검증된다(ADR-098).

    T-VN-35(ADR-086): core는 kind 공통 축만 쓰고 kind별 상세·geometry는 subtype이
    정본이다. 두 write는 **한 트랜잭션**이며 순서가 강제된다 — subtype의
    ``(feature_id, kind)`` FK가 core 행을 먼저 요구하기 때문이다(commit 경계는
    종전처럼 호출자 책임).

    base INSERT와 3축 initial state는 ``create_feature_with_initial_state``만
    수행한다. existing row의 provider 본문 갱신은 상태 축을 전혀 건드리지 않는
    별도 UPDATE이며, provider의 retire/reingest state transition은 source evidence를
    확보한 ``load_bundle``이 뒤에서 procedure로 수행한다.

    **geometry 없는 route/area는 여기 오지 않는다** — ``Feature`` DTO가 구성
    시점에 거부한다(ADR-086). 종전 geometryless-area retirement 보정은 더 이상
    필요한 상태를 만들 수 없다.
    """
    inserted, _ = await _upsert_provider_feature(
        session,
        feature,
        provider_dataset_id=provider_dataset_id,
        source_membership=source_membership,
    )
    return inserted


async def _upsert_provider_feature(
    session: AsyncSession,
    feature: Feature,
    *,
    provider_dataset_id: int,
    source_membership: _ProviderSourceMembership,
) -> tuple[bool, _ProviderPatchOutcome | None]:
    """:func:`upsert_feature` 본체. 기존 Feature 갱신이면 patch 결과도 돌려준다(새로 만들면 None).

    적재(:func:`load_bundle`)는 그 결과로 "이 원천이 대표가 아니라 보조 관측으로 갔다"(ADR-133)를
    ``features_updated``와 나눠 세고, 그런 행에는 지오코딩 스탬프를 남기지 않는다.
    """
    await lock_feature_curation_write(session)
    if provider_dataset_id <= 0:
        raise ValueError("provider_dataset_id는 양의 정수여야 합니다.")

    params = _feature_params(feature)
    geom_wkt = cast("str | None", params.pop("geom_wkt"))
    # T-VN-39: core 생성 프로시저는 payload의 `parent_feature_id`를
    # `nullif(... , '')::uuid`로 받는다(`alembic/head-schema.sql:3757`). provider가
    # 그 자리에 싣는 것은 **부모의 legacy 주소**다 — opinet 유가처럼 자식 Feature를
    # 매다는 데이터셋 전량이 여기서 22P02였다. 부모는 같은 적재에서 먼저 들어와
    # alias/claim이 이미 있으므로 정본 키로 풀어 넘긴다.
    if params.get("parent_feature_id"):
        parents = await resolve_canonical_feature_ids(
            session, [str(params["parent_feature_id"])]
        )
        params["parent_feature_id"] = parents[str(params["parent_feature_id"])]
    initial_state = _provider_feature_state(feature)
    if not feature.provider_natural_key:
        # 이 값이 없으면 wrapper가 identity를 claim할 수 없다. 조용히 새 Feature를
        # 만드는 대신 여기서 선다 — `tests/lint/test_provider_features_carry_their_natural_key.py`가
        # provider 28곳을 결박하지만, 그 검사를 우회한 경로가 있으면 여기서 드러난다.
        raise FeatureIdentityAnchorError(
            f"provider Feature {feature.feature_id!r}에 provider_natural_key가 없다 — "
            "identity claim 축(ADR-098)의 세 번째 성분이 비어 있다."
        )
    create_row = (
        await session.execute(
            text(_CREATE_PROVIDER_FEATURE_SQL),
            {
                "feature_payload": _provider_feature_payload(params),
                "identity": json.dumps(
                    {
                        "provider_dataset_id": str(provider_dataset_id),
                        "feature_kind": feature.kind.value,
                        "natural_key": feature.provider_natural_key,
                        "legacy_alias": feature.feature_id,
                    }
                ),
                "lifecycle_state": initial_state.lifecycle_state,
                "publication_state": initial_state.publication_state,
                "quality_state": initial_state.quality_state,
                "state_context": _provider_initial_state_context(
                    feature, initial_state,
                    provider_dataset_id=provider_dataset_id,
                    source_membership=source_membership,
                ),
            },
        )
    ).mappings().one()
    inserted = bool(create_row["o_inserted"])
    # T-VN-39: `o_feature_id`가 곧 uuid다. wrapper가 claim과 core 결과의 일치를
    # 이미 DB 안에서 검증하므로(`ck_provider_feature_create_core_identity`), 여기서는
    # 그 값을 받기만 한다 — 검증 지점이 둘이면 어느 쪽이 정본인지 흐려진다.
    stored_feature_uuid = str(create_row["o_feature_id"])
    if inserted:
        await _upsert_feature_subtype(
            session,
            feature,
            stored_feature_uuid=stored_feature_uuid,
            geom_wkt=geom_wkt,
        )
        return True, None
    outcome = await _apply_provider_feature_field_patch(
        session,
        feature,
        feature_uuid=stored_feature_uuid,
        provider_dataset_id=provider_dataset_id,
        source_membership=source_membership,
        expected_row_revision=int(create_row["o_row_revision"]),
    )
    return False, outcome


@dataclass(frozen=True)
class _SourceRecordUpsertState:
    inserted: bool
    became_current: bool
    provider_dataset_id: int
    source_entity_key: str
    source_record_key: str


@dataclass(frozen=True)
class _ProviderSourceMembership:
    """Provider procedure가 검증할 immutable source record membership proof."""

    source_entity_key: str
    source_record_key: str


async def _provider_source_membership_for_feature(
    session: AsyncSession,
    *,
    feature_id: str,
    provider_dataset_id: int,
) -> _ProviderSourceMembership:
    """현재 primary source link에서 procedure proof를 fail-close로 만든다.

    snapshot tombstone/notice reconcile처럼 SourceRecord DTO를 다시 갖고 있지 않은
    provider retire 경로도 있다. 이 경우에는 연결된 entity의 current immutable
    record만 proof로 택한다. link가 없거나 다른 dataset이면 procedure 호출 자체를
    만들지 않는다.
    """
    row = (
        await session.execute(
            text(
                """
                SELECT
                    entity.source_entity_key,
                    record.source_record_key
                FROM provider_sync.source_links AS link
                JOIN provider_sync.source_entities AS entity
                  ON entity.source_entity_key = link.source_entity_key
                JOIN provider_sync.source_entity_heads AS head
                  ON head.source_entity_key = entity.source_entity_key
                JOIN provider_sync.source_records AS record
                  ON record.source_record_key = head.current_source_record_key
                WHERE link.feature_id = :feature_id
                  AND link.source_role = 'primary'
                  AND entity.provider_dataset_id = :provider_dataset_id
                ORDER BY head.observed_at DESC, record.imported_at DESC,
                         entity.source_entity_key, record.source_record_key
                LIMIT 1
                """
            ),
            {
                "feature_id": feature_id,
                "provider_dataset_id": provider_dataset_id,
            },
        )
    ).mappings().one_or_none()
    if row is None:
        raise RuntimeError(
            "provider state transition requires a current primary source membership: "
            f"feature={feature_id!r}, dataset_id={provider_dataset_id}"
        )
    return _ProviderSourceMembership(
        source_entity_key=str(row["source_entity_key"]),
        source_record_key=str(row["source_record_key"]),
    )


#: Feature의 대표 원천(ADR-125)과 그 현재 record — base를 쓸 수 있는 유일한 명의(ADR-133).
_REPRESENTATIVE_MEMBERSHIP_SQL: Final[str] = """
SELECT ps.provider_dataset_id, ps.source_entity_key, head.current_source_record_key
FROM feature.feature_primary_sources AS ps
JOIN provider_sync.source_entity_heads AS head
  ON head.source_entity_key = ps.source_entity_key
JOIN provider_sync.provider_datasets AS dataset
  ON dataset.provider_dataset_id = ps.provider_dataset_id
WHERE ps.feature_id = CAST(:feature_id AS uuid)
  AND dataset.is_active
"""


async def _base_writer_membership_for_feature(
    session: AsyncSession,
    *,
    feature_id: str,
    provider_dataset_id: int,
) -> tuple[int, _ProviderSourceMembership]:
    """Feature 수준 결과(예: notice 종료 시각)를 base에 쓸 명의 — 대표 원천, 없으면 이 dataset.

    대표 규칙이 철회되지 않은 활성 dataset의 primary를 먼저 고르므로(462) 대표 dataset이 비활성인
    것은 그 Feature의 primary가 모두 철회됐거나 비활성일 때뿐이다. 그때나 대표가 없으면(primary 0)
    종전처럼 ``provider_dataset_id``의 현재 primary 연결을 쓴다(비활성 dataset은 procedure 증거
    잠금이 거부한다). 그 명의가 대표가 아니면 procedure가 보조 관측에 둔다 — 호출자는 patch 결과의
    ``diverted``로 확인한다(:func:`_write_notice_end_time`).
    """

    row = (
        await session.execute(text(_REPRESENTATIVE_MEMBERSHIP_SQL), {"feature_id": feature_id})
    ).mappings().one_or_none()
    if row is not None and row["source_entity_key"] is not None:
        return int(row["provider_dataset_id"]), _ProviderSourceMembership(
            source_entity_key=str(row["source_entity_key"]),
            source_record_key=str(row["current_source_record_key"]),
        )
    return provider_dataset_id, await _provider_source_membership_for_feature(
        session, feature_id=feature_id, provider_dataset_id=provider_dataset_id
    )


async def resolve_active_provider_dataset_id(
    session: AsyncSession, *, provider: str, dataset_key: str, lock: bool = False
) -> int:
    """활성 ``provider_datasets`` 행의 대리 키를 찾는다 (T-VN-33, ADR-088).

    문자열 pair를 받는 **경계**(공개 facade·admin 입력·provider 변환)에서만 쓴다.
    내부 경로는 ``provider_dataset_id``를 그대로 들고 다닌다 — 그래야 record마다
    조회가 붙지 않는다.

    inactive이거나 seed되지 않았으면 ``LookupError``다. 조용히 NULL로 넘기면
    cutover 뒤 첫 write가 ``ck_provider_dataset_active_write``로 죽는데, 그때는
    어느 pair가 문제인지 알 수 없다.
    """
    lock_clause = "FOR SHARE" if lock else ""
    provider_dataset_id = (
        await session.execute(
            text(
                f"""
                SELECT provider_dataset_id
                FROM provider_sync.provider_datasets
                WHERE provider = :provider
                  AND dataset_key = :dataset_key
                  AND is_active
                {lock_clause}
                """
            ),
            {"provider": provider, "dataset_key": dataset_key},
        )
    ).scalar_one_or_none()
    if provider_dataset_id is None:
        raise LookupError(
            f"no active provider dataset is seeded for {provider!r}/{dataset_key!r}"
        )
    return int(provider_dataset_id)


async def _upsert_source_record_state(
    session: AsyncSession, record: SourceRecord
) -> _SourceRecordUpsertState:
    provider_dataset_id = await resolve_active_provider_dataset_id(
        session, provider=record.provider, dataset_key=record.dataset_key, lock=True
    )

    params = _source_record_params(record, provider_dataset_id=provider_dataset_id)
    await session.execute(text(_UPSERT_SOURCE_ENTITY_SQL), params)
    row = (await session.execute(text(_UPSERT_SOURCE_RECORD_SQL), params)).mappings().one()
    inserted = bool(row["inserted"])
    # conflict 경로의 DTO key는 current immutable record key와 다를 수 있다.
    # head/link writer는 항상 DB가 확정한 canonical key만 사용해야 한다.
    params["source_record_key"] = str(row["source_record_key"])
    head = (await session.execute(text(_UPSERT_SOURCE_ENTITY_HEAD_SQL), params)).one()
    became_current = bool(head.became_current)
    if (
        became_current
        and head.previous_key is not None
        and record.dataset_key == "datagokr_visiting_breweries"
    ):
        from kortravelmap.infra.travel_collections import advance_pinned_memberships

        await advance_pinned_memberships(
            session, head.previous_key, params["source_record_key"]
        )
    return _SourceRecordUpsertState(
        inserted=inserted,
        became_current=became_current,
        provider_dataset_id=provider_dataset_id,
        source_entity_key=str(params["source_entity_key"]),
        source_record_key=str(params["source_record_key"]),
    )


_CURRENT_SOURCE_RECORD_KEY_SQL: Final[str] = """
SELECT current_source_record_key
FROM provider_sync.source_entity_heads
WHERE source_entity_key = :source_entity_key
"""


async def _source_record_is_current_head(
    session: AsyncSession, record_state: _SourceRecordUpsertState
) -> bool:
    """이 record가 entity의 저장된 head인지 본다. 순서가 뒤바뀐 artifact를 가린다.

    ``became_current``가 참이면 같은 문장이 head를 이 key로 옮겼다. 거짓은 동일 재관측과
    오래된 artifact 둘 다이므로 저장된 head로 구분한다.
    """
    if record_state.became_current:
        return True
    current_key: str | None = await session.scalar(
        text(_CURRENT_SOURCE_RECORD_KEY_SQL),
        {"source_entity_key": record_state.source_entity_key},
    )
    return current_key == record_state.source_record_key


async def upsert_source_record(session: AsyncSession, record: SourceRecord) -> bool:
    """``provider_sync.source_records`` insert. 신규면 ``True``, 이미 있으면 ``False``.

    payload hash가 entity 안에서 유일하므로 payload 변경은 새 immutable row를 남긴다.
    재관측은 raw row를 갱신하지 않고 entity head의 ``observed_at``만 전진시킨다.
    """
    await lock_feature_curation_write(session)
    return (await _upsert_source_record_state(session, record)).inserted


@dataclass(frozen=True)
class _FeatureLoadState:
    exists: bool
    lifecycle_state: str | None
    publication_state: str | None
    quality_state: str | None
    row_revision: int | None
    has_provider_reactivation_override: bool
    last_publication_reason_code: str | None = None
    last_publication_from_state: str | None = None


#: ADR-098: provider Feature의 identity는 `(provider_dataset_id, feature_kind,
#: natural_key)` claim이다. DTO의 `feature_id`는 provider 라이브러리가 유도한 legacy
#: `f_*` 문자열이라 재키 후 정본 키가 아니다 — 그것을 uuid로 캐스트하면 22P02다.
#:
#: claim 표를 여기서 **직접 읽지 않는다.** runtime 롤은 `provider_sync`의 어떤 표에도
#: 직접 접근하지 않으므로(인벤토리가 그 스키마 전체를 runtime에서 회수한다) 직접
#: SELECT는 마이그레이터 롤로 도는 통합 테스트에서만 통과하고 운영에서 permission
#: denied가 난다. 해석은 SECURITY DEFINER 함수가 맡는다.
_RESOLVE_PROVIDER_FEATURE_ID_SQL: Final[str] = """
SELECT feature.resolve_provider_feature_id(
    CAST(:provider_dataset_id AS bigint),
    CAST(:feature_kind AS text),
    CAST(:natural_key AS text)
) AS feature_id
"""


async def _resolve_provider_feature_id(
    session: AsyncSession,
    *,
    provider_dataset_id: int,
    feature_kind: str,
    natural_key: str,
) -> str | None:
    """claim 축으로 정본 키를 푼다. 첫 적재라 claim이 없으면 ``None``."""
    row = (
        await session.execute(
            text(_RESOLVE_PROVIDER_FEATURE_ID_SQL),
            {
                "provider_dataset_id": provider_dataset_id,
                "feature_kind": feature_kind,
                "natural_key": natural_key,
            },
        )
    ).mappings().one()
    resolved = row["feature_id"]
    return None if resolved is None else str(resolved)


async def _feature_load_state(
    session: AsyncSession, feature_id: str
) -> _FeatureLoadState:
    row = (
        await session.execute(
            text(_FEATURE_LOAD_STATE_SQL),
            {"feature_id": feature_id},
        )
    ).mappings().one()
    return _FeatureLoadState(
        exists=bool(row["feature_exists"]),
        lifecycle_state=row["lifecycle_state"],
        publication_state=row["publication_state"],
        quality_state=row["quality_state"],
        row_revision=(int(row["row_revision"]) if row["row_revision"] is not None else None),
        has_provider_reactivation_override=bool(
            row["has_provider_reactivation_override"]
        ),
        last_publication_reason_code=(
            str(row["last_publication_reason_code"])
            if row["last_publication_reason_code"] is not None
            else None
        ),
        last_publication_from_state=(
            str(row["last_publication_from_state"])
            if row["last_publication_from_state"] is not None
            else None
        ),
    )


async def upsert_source_link(
    session: AsyncSession,
    link: SourceLink,
    *,
    feature_id: str | None = None,
    source_record_key: str | None = None,
) -> bool:
    """``provider_sync.source_links`` upsert. 신규 INSERT면 ``True``, 갱신이면 ``False``.

    ``feature_id`` override는 **provider 적재 경로 전용**이다. T-VN-39 재키 뒤
    ``provider_sync.source_links.feature_id``는 uuid이고, provider가 준
    ``SourceLink.feature_id``는 provider 라이브러리가 유도한 legacy ``f_*``라
    정본 키가 아니다(ADR-098). 그 경로는 claim 축
    (:func:`_resolve_provider_feature_id`)이 푼 uuid를 여기로 넘긴다.

    enrichment·리뷰 승인 경로는 이미 DB에서 읽은 정본 uuid를 DTO에 담아 오므로
    override 없이 부른다 — 그래서 기본값이 DTO 값이다.

    ``source_record_key``는 원천 행을 쓴 쪽이 DB에서 받은 key다. 식별값을 옮긴 원천(486)의 행은
    옛 식별값으로 만든 key를 그대로 쓰므로 DTO가 새로 계산한 key와 다를 수 있다.
    """
    await lock_feature_curation_write(session)
    result = await session.execute(
        text(_UPSERT_SOURCE_LINK_SQL),
        _source_link_params(link, feature_id=feature_id, source_record_key=source_record_key),
    )
    # 같은 연결이면 ON CONFLICT ... WHERE가 갱신을 건너뛰어 행이 없다 — 삽입이 아니다.
    return bool(result.scalar_one_or_none())


async def _transition_provider_lifecycle_if_needed(
    session: AsyncSession,
    *,
    feature_id: str,
    desired_state: ProviderFeatureState,
    provider_dataset_id: int,
    source_membership: _ProviderSourceMembership | None,
) -> bool:
    """provider retire/reingest만 procedure로 직렬화한다.

    Provider는 publication/quality를 existing feature에서 바꾸지 않는다. retire는
    publication을 suppressed로 만들고, reingest는 현재 publication을 자동 복원하지
    않는다. active lifecycle override가 있으면 호출 전에도 피하고, procedure가
    경합 시에도 같은 fence를 재검증한다.
    """
    current = await _feature_load_state(session, feature_id)
    return await _transition_provider_lifecycle_from_state(
        session,
        feature_id=feature_id,
        desired_state=desired_state,
        provider_dataset_id=provider_dataset_id,
        source_membership=source_membership,
        current=current,
        retry_on_serialization=True,
    )


_PROVIDER_RETIRE_REASON_CODE: Final[str] = "provider_retire"

# 0095 backfill이 legacy row마다 남기는 전이의 reason code. 이것들도 **provider가 내린
# 은퇴**다 — legacy `deleted_at`은 provider retire가, `status IN ('inactive','deleted')`는
# provider 적재가 만든 값이다. 그런데 backfill은 `from_publication_state`를 NULL로 남기므로
# "되돌릴 값"이 기록돼 있지 않다.
_LEGACY_PROVIDER_RETIRE_REASON_CODES: Final[frozenset[str]] = frozenset(
    {"legacy_provider_retire", "legacy_status_retire"}
)


def _provider_reingest_publication(
    current: _FeatureLoadState, desired_state: ProviderFeatureState
) -> str:
    """provider reingest가 복구할 publication 축을 정한다.

    provider retire는 lifecycle을 ``retired``로 내리면서 publication을
    ``suppressed``로 **함께** 내린다. 그 억제는 독립적인 판단이 아니라 retire의
    기계적 부수효과다. 그래서 reingest가 lifecycle만 되돌리고 publication을 그대로
    두면 feature는 ``feature.public_features``에서 **영구히** 사라진다 — 자동 복구
    경로가 없고, feature마다 If-Match ETag를 붙인 admin ``PATCH /state``를 손으로
    호출하는 것 말고는 되돌릴 방법이 없다. ``retire_features_absent_from_snapshot``은
    provider 피드가 한 번만 비어도 dataset 전량을 retire하므로, 피드가 정상화돼도
    전량이 지도에서 사라진 채 남는다.

    그렇다고 무조건 ``desired_state``를 쓰면 반대 방향으로 틀린다 — retire 이후에
    운영자가 publication을 따로 정했다면 그 결정이 provider 재적재보다 새롭다.

    그래서 **publication을 마지막으로 바꾼 전이 하나**만 본다. 그것이 provider
    retire였고 현재도 그 결과(``suppressed``)가 유지되고 있을 때만, provider가
    자기가 내린 것을 자기가 되돌린다. 그 뒤 누군가 publication을 다시 정했다면
    마지막 전이의 ``reason_code``가 달라지므로 현재 값이 그대로 남는다.
    """

    assert current.publication_state is not None
    if current.publication_state != "suppressed":
        return current.publication_state
    reason_code = current.last_publication_reason_code
    if reason_code == _PROVIDER_RETIRE_REASON_CODE:
        restored = current.last_publication_from_state
        if restored in ("draft", "published"):
            return restored
        # provider retire 전이는 procedure가 항상 실제 이전 값을 적으므로 여기 닿지
        # 않는다. 그래도 axis 값이 아닌 것이 들어오면 호출자 선언값으로 물러난다.
        return desired_state.publication_state
    if reason_code in _LEGACY_PROVIDER_RETIRE_REASON_CODES:
        # 0095 backfill이 넘겨온 세대. provider가 내린 은퇴라는 것은 reason code로
        # 알 수 있지만 되돌릴 값은 기록돼 있지 않다(`from_publication_state`가 NULL).
        # 이 자리를 비워 두면 마이그레이션이 **스스로 만들어낸** 행 전량이 공개
        # 표면에서 영구히 사라진다 — prod는 0087 + 실데이터라 이 집합이 크다.
        # 그래서 호출자가 선언한 값으로 복구한다. 세 호출부 모두 명시적으로
        # declare하므로 임의값이 아니다.
        return desired_state.publication_state
    return current.publication_state


async def _transition_provider_lifecycle_from_state(
    session: AsyncSession,
    *,
    feature_id: str,
    desired_state: ProviderFeatureState,
    provider_dataset_id: int,
    source_membership: _ProviderSourceMembership | None,
    current: _FeatureLoadState,
    retry_on_serialization: bool,
) -> bool:
    """한 optimistic revision에서 provider lifecycle procedure를 실행한다."""
    if not current.exists:
        return False
    assert current.row_revision is not None
    assert current.publication_state is not None
    assert current.quality_state is not None

    target_lifecycle: str | None = None
    target_publication: str | None = None
    reason_code: str | None = None
    if desired_state.lifecycle_state == "retired" and current.lifecycle_state == "active":
        target_lifecycle = "retired"
        target_publication = "suppressed"
        reason_code = "provider_retire"
    elif (
        desired_state.lifecycle_state == "active"
        and current.lifecycle_state == "retired"
        and not current.has_provider_reactivation_override
    ):
        target_lifecycle = "active"
        target_publication = _provider_reingest_publication(current, desired_state)
        reason_code = "provider_reingest"
    if target_lifecycle is None or target_publication is None or reason_code is None:
        return False
    if source_membership is None:
        source_membership = await _provider_source_membership_for_feature(
            session,
            feature_id=feature_id,
            provider_dataset_id=provider_dataset_id,
        )

    params = {
        "feature_id": feature_id,
        "lifecycle_state": target_lifecycle,
        "publication_state": target_publication,
        "quality_state": current.quality_state,
        "expected_row_revision": current.row_revision,
        "state_context": _provider_state_context(
            provider_dataset_id=provider_dataset_id,
            reason_code=reason_code,
            source_membership=source_membership,
        ),
    }
    try:
        # procedure는 expected revision 불일치를 SQLSTATE 40001로 fail-close한다.
        # PostgreSQL error 뒤에도 같은 outer load transaction에서 현재 tuple을 다시
        # 읽어 한 번만 재시도하려면 procedure call을 savepoint로 감싸야 한다.
        async with session.begin_nested():
            await session.execute(text(_TRANSITION_FEATURE_STATE_SQL), params)
    except DBAPIError as exc:
        sqlstate = original_sqlstate(exc)
        error_text = str(exc.orig)
        if (
            sqlstate == "23514"
            and (
                "ck_feature_provider_reactivation_override" in error_text
                # SQLAlchemy asyncpg adapter가 native constraint_name을 문자열에서
                # 누락시키는 경우에도, procedure의 단일 고정 violation 문구는
                # 보존한다. 같은 SQLSTATE의 다른 validation error는 삼키지 않는다.
                or "provider reactivation is fenced by lifecycle override" in error_text
            )
        ):
            # Override 작성과 provider reingest가 맞물린 경우다. procedure가 audit
            # 없는 no-op을 거부한 뒤 repository가 provider load를 정상 완료시킨다.
            return False
        # 40P01(deadlock_detected)도 같은 자리에서 받는다.
        #
        # 0097의 `lock_current_provider_feature_source_evidence`는 provider 전이에
        # **source evidence → source_links → features** 순서를 도입했다(그 순서 자체는
        # bundle writer와 맞춘 것이고, 뒤집으면 entity head↔link 순환이 생긴다).
        # 반면 merge 경로(`merge_repo._LOCK_FEATURES_SQL` → `_MOVE_LINKS_SQL`)는
        # **features → source_links**로 반대다. 두 경로가 겹치면 ABBA deadlock이 난다.
        #
        # deadlock은 PostgreSQL이 한쪽을 죽여 해소하는 transient 오류이고, 문서가
        # 지정한 대응도 transaction 재시도다. savepoint 안에서 났으므로 여기서
        # savepoint까지만 되감고 현재 tuple을 다시 읽어 한 번 재시도한다 —
        # 40001과 같은 구조다. 잠금 순서를 한쪽으로 통일하는 것이 근본 해법이고,
        # 그것은 merge 경로의 획득 순서를 바꾸는 별도 작업이다(T-VN-34 후속).
        if sqlstate not in ("40001", "40P01") or not retry_on_serialization:
            raise
        refreshed = await _feature_load_state(session, feature_id)
        return await _transition_provider_lifecycle_from_state(
            session,
            feature_id=feature_id,
            desired_state=desired_state,
            provider_dataset_id=provider_dataset_id,
            source_membership=source_membership,
            current=refreshed,
            retry_on_serialization=False,
        )
    return True


#: 한 savepoint·한 pipeline(``executemany``)으로 보내는 provider 은퇴 수(T-HIKE-COURSE-FOLLOWUP a).
_PROVIDER_RETIRE_BATCH_SIZE: Final[int] = 1000

#: 은퇴 후보의 현재 상태와 procedure proof(현재 primary source membership)를 **한 문장**으로 읽는다.
#: 행마다 :func:`_feature_load_state` + :func:`_provider_source_membership_for_feature`를
#: 부르던 것과 같은 값이다 — proof는 같은 정렬(``observed_at DESC, imported_at DESC, key``)의
#: 첫 행이다.
_PROVIDER_RETIRE_STATE_SQL: Final[str] = """
SELECT
    CAST(wanted.feature_id AS text) AS feature_id,
    wanted.provider_dataset_id,
    f.lifecycle_state,
    f.quality_state,
    f.row_revision,
    proof.source_entity_key,
    proof.source_record_key
FROM unnest(
    CAST(:feature_ids AS uuid[]), CAST(:provider_dataset_ids AS bigint[])
) WITH ORDINALITY AS wanted(feature_id, provider_dataset_id, ord)
JOIN feature.features AS f ON f.feature_id = wanted.feature_id
LEFT JOIN LATERAL (
    SELECT entity.source_entity_key, record.source_record_key
    FROM provider_sync.source_links AS link
    JOIN provider_sync.source_entities AS entity
      ON entity.source_entity_key = link.source_entity_key
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = entity.source_entity_key
    JOIN provider_sync.source_records AS record
      ON record.source_record_key = head.current_source_record_key
    WHERE link.feature_id = wanted.feature_id
      AND link.source_role = 'primary'
      AND entity.provider_dataset_id = wanted.provider_dataset_id
    ORDER BY head.observed_at DESC, record.imported_at DESC,
             entity.source_entity_key, record.source_record_key
    LIMIT 1
) AS proof ON true
ORDER BY wanted.ord
"""

_RETRYABLE_TRANSITION_SQLSTATES: Final[frozenset[str]] = frozenset({"40001", "40P01"})


async def _retire_provider_candidates(
    session: AsyncSession,
    rows: Sequence[RowMapping],
    *,
    reason_code: str,
) -> int:
    """candidate SELECT 결과를 provider retirement procedure로 전환한다.

    **집합 단위**다(T-HIKE-COURSE-FOLLOWUP a). 예전에는 행마다 상태 읽기·proof 읽기·savepoint·
    ``CALL``을 따로 왕복해 등산 구간 57k 은퇴가 약 13분 fence를 쥐었다. 이제 묶음마다
    상태+proof를 한 문장으로 읽고, 같은 ``feature.transition_feature_state`` procedure를
    ``executemany``(한 pipeline)로 보내고, savepoint는 묶음에 하나다.

    계약은 그대로다 — 같은 procedure가 행마다 source evidence 잠금(같은 순서)·expected
    ``row_revision`` 검증·상태 전이 기록(``feature_state_transitions``, trigger)·``row_revision``
    전진을 한다. 묶음 안의 한 행이라도 revision이 바뀌었거나(40001) deadlock(40P01)이면 묶음
    savepoint를 되감고 그 묶음만 예전 행 단위 경로(현재 상태를 다시 읽고 한 번 재시도)로 돈다.
    proof가 없는 active 후보는 예전처럼 fail-close(``RuntimeError``)다.
    """
    del reason_code  # 전이 reason은 procedure 경로가 정한다(``provider_retire``) — 예전과 같다.
    desired_state = ProviderFeatureState(
        lifecycle_state="retired",
        publication_state="suppressed",
        quality_state="valid",
    )
    # 같은 Feature가 두 번 오면 두 번째는 이미 은퇴한 뒤라 no-op이었다 — 첫 것만 남긴다.
    candidates: dict[str, int] = {}
    for row in rows:
        candidates.setdefault(str(row["feature_id"]), int(row["provider_dataset_id"]))
    items = list(candidates.items())
    retired = 0
    for start in range(0, len(items), _PROVIDER_RETIRE_BATCH_SIZE):
        chunk = items[start : start + _PROVIDER_RETIRE_BATCH_SIZE]
        retired += await _retire_provider_chunk(session, chunk, desired_state=desired_state)
    return retired


async def _retire_provider_chunk(
    session: AsyncSession,
    chunk: Sequence[tuple[str, int]],
    *,
    desired_state: ProviderFeatureState,
) -> int:
    """한 묶음을 한 savepoint 안에서 은퇴시킨다. 재시도 가능한 경합이면 행 단위로 물러난다."""
    states = (
        await session.execute(
            text(_PROVIDER_RETIRE_STATE_SQL),
            {
                "feature_ids": [feature_id for feature_id, _ in chunk],
                "provider_dataset_ids": [dataset_id for _, dataset_id in chunk],
            },
        )
    ).mappings().all()
    params: list[dict[str, Any]] = []
    for state in states:
        if state["lifecycle_state"] != "active":
            continue  # 이미 retired — 행 단위 경로도 no-op이었다.
        if state["source_entity_key"] is None or state["source_record_key"] is None:
            raise RuntimeError(
                "provider state transition requires a current primary source membership: "
                f"feature={state['feature_id']!r}, dataset_id={state['provider_dataset_id']}"
            )
        params.append(
            {
                "feature_id": str(state["feature_id"]),
                "lifecycle_state": desired_state.lifecycle_state,
                "publication_state": desired_state.publication_state,
                "quality_state": state["quality_state"],
                "expected_row_revision": int(state["row_revision"]),
                "state_context": _provider_state_context(
                    provider_dataset_id=int(state["provider_dataset_id"]),
                    reason_code=_PROVIDER_RETIRE_REASON_CODE,
                    source_membership=_ProviderSourceMembership(
                        source_entity_key=str(state["source_entity_key"]),
                        source_record_key=str(state["source_record_key"]),
                    ),
                ),
            }
        )
    if not params:
        return 0
    try:
        async with session.begin_nested():
            await _execute_provider_retire_batch(session, params)
    except DBAPIError as exc:
        if original_sqlstate(exc) not in _RETRYABLE_TRANSITION_SQLSTATES:
            raise
        retired = 0
        for feature_id, provider_dataset_id in chunk:
            retired += int(
                await _transition_provider_lifecycle_if_needed(
                    session,
                    feature_id=feature_id,
                    desired_state=desired_state,
                    provider_dataset_id=provider_dataset_id,
                    source_membership=None,
                )
            )
        return retired
    return len(params)


async def _execute_provider_retire_batch(
    session: AsyncSession, params: Sequence[Mapping[str, Any]]
) -> None:
    """같은 transition procedure를 묶음 하나로 보낸다(asyncpg ``executemany`` — 한 pipeline)."""
    await session.execute(text(_TRANSITION_FEATURE_STATE_SQL), list(params))


async def resolve_primary_features_for_entity(
    session: AsyncSession, *, source_entity_key: str
) -> tuple[str, ...]:
    """이 source entity의 primary link가 가리키는 Feature들.

    **재키(T-VN-39/ADR-098) 후에는 하나여야 한다.** identity가
    ``(provider_dataset_id, feature_kind, natural_key)`` claim으로 옮겨가면서
    ``feature_id``는 서버가 한 번 발급하는 UUIDv7이 됐고, 재분류는 새 Feature를
    주조하는 대신 alias를 한 줄 늘린다.

    재키 **전**에는 그렇지 않았다. Feature identity가 ``make_feature_id``의 ``f_*``
    였고 그것이 ``bjd_code``·``category``를 해시 입력에 썼으므로, 재분류가 새 Feature를
    주조해 같은 entity가 구·신 양쪽의 primary가 됐다. 이 함수가 **튜플을 돌려주는
    것은 그 시절의 흔적**이다 — 시그니처를 좁히지 않고 남겨 둔 이유는, 둘 이상이
    돌아오는 순간이 곧 앵커가 뚫렸다는 신호이기 때문이다. 하나로 좁히면 그 신호를
    관측할 자리가 사라진다.

    관측자는 ``tests/integration/test_feature_repo_load.py``의
    ``test_the_same_provider_entity_never_yields_a_second_feature``다.
    """

    rows = (
        await session.execute(
            text(_RESOLVE_PRIMARY_FEATURE_SQL),
            {"source_entity_key": source_entity_key},
        )
    ).scalars().all()
    return tuple(str(row) for row in rows)


@dataclass
class _GeoChunk:
    """chunk 단위 geo 사실 — :func:`load_bundles`가 한 번에 읽고, 행이 쓰고, 끝에 한 번에 쓴다.

    ``stale``·``stored``는 chunk 시작에 미리 읽은 값이다. 같은 Feature가 chunk에 두 번 나오면 두
    번째부터는 미리 읽은 값이 낡았을 수 있으므로 쓴 id를 ``consumed``에 넣고 그 뒤로는 행 단위로
    다시 묻는다. ``stamps``는 행이 정한 outcome을 모아 chunk 끝에 한 문장으로 쓴다.
    """

    stale: frozenset[str]
    stored: dict[str, StoredGeoColumns]
    stamps: dict[str, ReverseOutcome] = field(default_factory=dict)
    consumed: set[str] = field(default_factory=set)

    def take(self, feature_id: str) -> tuple[bool, StoredGeoColumns] | None:
        if feature_id in self.consumed or feature_id not in self.stored:
            return None
        self.consumed.add(feature_id)
        return feature_id in self.stale, self.stored[feature_id]


# 원본이 같아도 정규화가 달라지는 #1438/#1439 대상만 재투영한다.
# provider 코드를 import하지 않고 scope만 제한한다(의존 방향 보존).
_CATEGORY_REPROJECTION_SCOPES: Final[frozenset[tuple[str, str]]] = frozenset({
    ("python-mcst-api", "mcst_pet_friendly_culture_facilities_csv"),
    ("python-mcst-api", "mcst_barrier_free_places_csv"),
    ("python-mcst-api", "mcst_family_infant_culture_facilities_csv"),
    ("python-mcst-api", "mcst_media_famous_places_csv"),
    ("python-mcst-api", "mcst_leisure_camping_facilities_csv"),
    # #1501: 북카페 목록의 표시 분류를 카페(02020000)로 바꿨다. 원본이 그대로면 이 scope에
    # 없을 때 기존 행이 옛 분류에 머문다(2026-11-16 재적재 실측: 1,054건 01040000 잔류).
    ("python-mcst-api", "mcst_cafe_bookstores_csv"),
    ("python-krheritage-api", "krheritage_event_list"),
    # #1459 §6: 근거 없는 해수욕장 제안을 거르는 규칙이 같은 원본의 기존 행에도 닿게 한다.
    ("kor-travel-concierge-youtube", "youtube_place_candidates"),
})
#: 같은 원본의 기존 행에도 행사 필수 정보 격리·자동 해제를 맞추는 dataset. 축제는 변환이 격리를
#: 정하지만(#1447) 원천이 나중에 기간·장소를 채우면 풀려야 하고, 다시 비면 다시 격리돼야 한다
#: (T-EVENT-QUARANTINE-RELEASE). 분류 재투영(:data:`_CATEGORY_REPROJECTION_SCOPES`)과는 독립이다.
_EVENT_QUALITY_SCOPES: Final[frozenset[tuple[str, str]]] = frozenset({
    ("python-krheritage-api", "krheritage_event_list"),
    ("python-visitkorea-api", "visitkorea_festivals"),
})


#: 원천 좌표가 없어 주소 정지오코딩으로 점을 찾는 dataset(#1459 §4). 원본(payload)이 같으면
#: ``became_current``가 거짓이라 본문을 다시 쓰지 않는다 — 그래서 fallback 이전에 좌표 없이
#: 적재된 행은 원천이 바뀌기 전까지 영영 점을 얻지 못한다. 이 scope에서 원천에 좌표가 없고, 이번
#: 변환이 좌표를 찾았고, 저장 좌표가 NULL이면 같은 원본이어도 본문을 다시 쓴다(한 번뿐 — 다음
#: 실행은 저장 좌표가 있어 그대로다). provider 코드를 import하지 않고 scope만 둔다.
_COORDINATE_BACKFILL_SCOPES: Final[frozenset[tuple[str, str]]] = frozenset({
    ("data.go.kr-standard", "datagokr_parking_lots"),
    ("python-krheritage-api", "krheritage_heritage_features"),
    # 행사 좌표는 장소 Feature·주소에서 온다(#1468 D) — 장소가 나중에 적재되면 같은 원본에 채운다.
    ("python-krheritage-api", "krheritage_event_list"),
    # 원천에 좌표가 없다. 지오코더가 한 번 답하지 못한 곳도 다음 수집에서 채워 중복 비교에 들어간다.
    ("python-datagokr-api", "datagokr_visiting_breweries"),
    ("data.go.kr-standard", "standard_special_streets"),
    ("data.go.kr-standard", "datagokr_traditional_markets"),
    ("data.go.kr-standard", "datagokr_city_parks"),
    ("data.go.kr-standard", "datagokr_rural_experience_villages"),
})

_STORED_COORD_IS_NULL_SQL: Final[str] = """
SELECT f.coord IS NULL
FROM feature.features AS f
WHERE f.feature_id = CAST(:feature_id AS uuid)
  AND f.lifecycle_state = 'active'
"""


def _source_lacks_coordinate(raw_data: Mapping[str, Any]) -> bool:
    """원천 payload의 ``latitude``/``longitude``가 없거나 0인가(국가유산 원천은 ``"0.0"``)."""
    values = (raw_data.get("latitude"), raw_data.get("longitude"))
    if any(value is None or str(value).strip() == "" for value in values):
        return True
    try:
        return any(float(str(value)) == 0.0 for value in values)
    except ValueError:
        return True


def _coordinate_found_by_address(bundle: FeatureBundle) -> bool:
    """원천에 좌표가 없는 행의 점을 이번 변환이 주소로 찾았는가."""
    record = bundle.source_record
    return bundle.feature.coord is not None and (
        # MOIS는 주소로 점을 찾을 행에만 이 표식을 싣는다(``providers.mois``).
        "coord_rule" in record.raw_data
        or (
            (record.provider, record.dataset_key) in _COORDINATE_BACKFILL_SCOPES
            and _source_lacks_coordinate(record.raw_data)
        )
    )


async def _needs_coordinate_backfill(
    session: AsyncSession, bundle: FeatureBundle, *, feature_id: str
) -> bool:
    """같은 원본의 기존 행에 이번 변환이 찾은 좌표를 채워야 하는가(#1459 §4)."""
    if not _coordinate_found_by_address(bundle):
        return False
    stored_is_null = (
        await session.execute(text(_STORED_COORD_IS_NULL_SQL), {"feature_id": feature_id})
    ).scalar_one_or_none()
    return bool(stored_is_null)


# 적재 역할은 value_geometry를 읽지 못한다. 두 값 열에는 정확히 하나만 값이 있으므로
# (ck_feature_base_field_values_single_value) value_json이 비었으면 좌표가 있는 것이다.
_PROVIDER_BASE_HAS_COORD_SQL: Final[str] = """
SELECT EXISTS (
    SELECT 1 FROM feature.feature_base_field_values
    WHERE feature_id = CAST(:feature_id AS uuid) AND field_path = 'core.coord'
      AND source_entity_key = :source_entity_key AND value_json IS NULL
)
"""


def _is_north_korea_heritage_without_coordinate(bundle: FeatureBundle) -> bool:
    raw = bundle.source_record.raw_data
    location = raw.get("location_text")
    return (
        (bundle.source_record.provider, bundle.source_record.dataset_key)
        == ("python-krheritage-api", "krheritage_heritage_features")
        and bundle.feature.coord is None
        and _source_lacks_coordinate(raw)
        and isinstance(location, str)
        and is_north_korea_address(location)
    )


async def _needs_coordinate_withdrawal(
    session: AsyncSession, bundle: FeatureBundle, *, feature_id: str, source_entity_key: str
) -> bool:
    """북한 주소로 잘못 찾은 좌표를 같은 원본의 기존 행에서 걷어야 하는가.

    원천 좌표가 없는 북한 소재 국가유산은 한때 주소로 찾은 남한의 점을 받았다. 이제 변환이 좌표를
    내지 않지만, 원본이 같으면 본문을 다시 쓰지 않아 옛 점이 남는다. 이번 변환에 좌표가 없다는
    것만으로는 걷지 않는다. geo가 잠시 답하지 못한 남한 장소도 그렇게 보인다.

    이 원천이 적은 값(base)만 본다. 사람이 고친 좌표는 base가 아니라서 그대로 남고, 한 번 걷으면
    다시 쓰지 않는다.
    """
    if not _is_north_korea_heritage_without_coordinate(bundle):
        return False
    return bool(
        await session.scalar(
            text(_PROVIDER_BASE_HAS_COORD_SQL),
            {"feature_id": feature_id, "source_entity_key": source_entity_key},
        )
    )


_EVENT_DETAILS_QUARANTINE_HOLD_SQL: Final[str] = """
WITH entry AS (
    SELECT t.transition_id, t.transition_kind, t.reason_code, t.provider_dataset_id,
           t.causation_ref, t.from_quality_state
    FROM feature.feature_state_transitions AS t
    WHERE t.feature_id = CAST(:id AS uuid)
      AND t.to_quality_state = 'quarantined'
      AND t.from_quality_state IS DISTINCT FROM 'quarantined'
    ORDER BY t.transition_id DESC
    LIMIT 1
)
SELECT entry.transition_id, entry.causation_ref, entry.reason_code,
       entry.transition_kind = 'provider_sync'
         AND entry.provider_dataset_id = :provider_dataset_id
         AND (entry.reason_code = :reason
              -- 이 변경 전 생성 격리(소유자 결정 2026-12-04 "풀 것"): 행사 품질 scope의 변환은
              -- 필수 정보 결손으로만 격리를 낸다 — 같은 사유다.
              OR (entry.reason_code = 'provider_initial' AND entry.from_quality_state IS NULL))
         AS owned,
       EXISTS (
           SELECT 1 FROM feature.feature_state_transitions AS later
           WHERE later.feature_id = CAST(:id AS uuid)
             AND later.transition_id > entry.transition_id
             AND later.transition_kind <> 'provider_sync'
       ) AS other_hold
FROM entry
"""


def _quarantine_missing_fields(causation_ref: str | None) -> list[str] | None:
    """격리 전이가 남긴 결손 필드 — 이 기록 이전의 격리(사유만 있음)는 ``None``."""
    if not causation_ref:
        return None
    try:
        parsed = json.loads(causation_ref)
    except ValueError:
        return None
    fields = parsed.get("missing_fields") if isinstance(parsed, dict) else None
    if not isinstance(fields, list):
        return None
    return [str(field) for field in fields if field in _EVENT_REQUIRED_DETAIL_FIELDS]


async def _reconcile_event_required_details_quality(
    session: AsyncSession, *,
    feature_id: str, current: RowMapping, revision: int,
    record_state: _SourceRecordUpsertState, membership: _ProviderSourceMembership,
) -> bool:
    """행사 필수 정보(기간·장소)로 품질 축을 양방향으로 맞춘다(#1447, T-EVENT-QUARANTINE-RELEASE).

    - ``valid``인데 결손이면 :data:`EVENT_REQUIRED_DETAILS_REASON`으로 격리한다(해제 뒤 다시
      비어도 같다).
    - ``quarantined``인데 다 채워졌으면, 격리에 들어간 마지막 전이가 **이 dataset이 이 사유로** 만든
      것이고(이 변경 전 같은 사유의 생성 격리 ``provider_initial`` 포함)
      그 뒤 provider 아닌 주체(관리자·병합·system 등)가 이 행의 상태를 건드리지 않았을 때만
      푼다. 관리자 격리·다른 사유 격리, 그리고 이 사유 위에 다른 주체의 판단이 얹힌 행(다중 사유)은
      그대로 격리 상태로 둔다 — 품질 축은 한 값이라 "이 사유만 지운다"는 상태를 바꾸지 않는 것이다.

    검사 대상은 provider DTO가 아니라 관리자 override가 반영된 최종 ``feature_events``다.
    """
    event = (await session.execute(text("""
        SELECT starts_on, ends_on, venue_name FROM feature.feature_events
        WHERE feature_id = CAST(:id AS uuid)
    """), {"id": feature_id})).mappings().one_or_none()
    missing = _missing_event_detail_fields(None if event is None else dict(event))
    quality = current["quality_state"]
    if quality == "valid":
        if not missing:
            return False
        target, reason = "quarantined", EVENT_REQUIRED_DETAILS_REASON
        causation = _event_detail_causation(missing_fields=missing)
    else:
        if missing:
            return False
        hold = (await session.execute(text(_EVENT_DETAILS_QUARANTINE_HOLD_SQL), {
            "id": feature_id, "reason": EVENT_REQUIRED_DETAILS_REASON,
            "provider_dataset_id": record_state.provider_dataset_id,
        })).mappings().one_or_none()
        if hold is None or not hold["owned"] or hold["other_hold"]:
            return False
        target, reason = "valid", EVENT_REQUIRED_DETAILS_RELEASE_REASON
        # 결손 필드를 남기지 않은 옛 격리는 무엇이 채워졌는지 모른다 — 지어내지 않고 null로 둔다.
        causation = _event_detail_causation(
            released_reason=EVENT_REQUIRED_DETAILS_REASON,
            quarantine_reason_code=str(hold["reason_code"]),
            quarantine_transition_id=int(hold["transition_id"]),
            became_present=_quarantine_missing_fields(hold["causation_ref"]),
        )
    await session.execute(text(_TRANSITION_FEATURE_STATE_SQL), {
        "feature_id": feature_id,
        "lifecycle_state": current["lifecycle_state"],
        "publication_state": current["publication_state"],
        "quality_state": target, "expected_row_revision": revision,
        "state_context": _provider_state_context(
            provider_dataset_id=record_state.provider_dataset_id,
            reason_code=reason, source_membership=membership, causation_ref=causation,
        ),
    })
    return True


#: 장소 없는 옛 KHA 행사를 장소가 채워진 새 Feature가 대신했을 때의 은퇴 사유(2026-12-04 결정).
EVENT_SUPERSEDED_BY_VENUE_REASON: Final[str] = "provider_event_superseded_by_venue_v1"

# KHA 행사 자연키(프로그램 키)는 장소를 포함한다 — 원천이 장소를 채우면 같은 행사가 새 entity가
# 되고 장소 없는 옛 Feature가 격리된 채 남는다. 회차 원 행의 provider 회차 키
# (``seqNo::sDate::eDate``)나 행사명·시도·시군구·주관 단체·기간
# (``subTitle::sido::gugun::groupName::sDate::eDate``)이 같으면 같은 행사로 본다.
# 옛 행은 이 사유(또는 같은 사유의 옛 생성 격리)로 격리 중이고 그 뒤 운영자 전이가 없으며, 이번
# snapshot에 다시 오지 않은 것만 고른다(다시 오면 다음 적재가 재활성해 flap한다).
_PLACELESS_HERITAGE_EVENT_SUCCESSORS_SQL: Final[str] = """
WITH scoped AS (
    SELECT f.feature_id, f.row_revision, f.quality_state, f.publication_state,
           entity.provider_dataset_id, entity.source_entity_key, entity.source_entity_id,
           head.current_source_record_key AS source_record_key, record.raw_data,
           btrim(coalesce(ev.venue_name, '')) = '' AS placeless
    FROM provider_sync.provider_datasets AS dataset
    JOIN provider_sync.source_entities AS entity
      ON entity.provider_dataset_id = dataset.provider_dataset_id
     AND entity.source_entity_type = :source_entity_type
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = entity.source_entity_key
    JOIN provider_sync.source_records AS record
      ON record.source_record_key = head.current_source_record_key
    JOIN provider_sync.source_links AS link
      ON link.source_entity_key = entity.source_entity_key AND link.source_role = 'primary'
    JOIN feature.features AS f
      ON f.feature_id = link.feature_id AND f.kind = 'event' AND f.lifecycle_state = 'active'
    JOIN feature.feature_events AS ev ON ev.feature_id = f.feature_id
    WHERE dataset.provider = :provider AND dataset.dataset_key = :dataset_key
),
occurrence AS (
    SELECT scoped.feature_id, key.occurrence_key
    FROM scoped
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(scoped.raw_data -> 'sessions') = 'array'
             THEN scoped.raw_data -> 'sessions' ELSE '[]'::jsonb END
    ) AS session(row)
    CROSS JOIN LATERAL (VALUES
        (CASE WHEN btrim(coalesce(session.row ->> 'seqNo', '')) <> ''
              THEN 'sn:' || btrim(session.row ->> 'seqNo') || '::'
                   || coalesce(session.row ->> 'sDate', '') || '::'
                   || coalesce(session.row ->> 'eDate', '') END),
        -- 행사명+기간만으로는 다른 향교·지역의 같은 이름 행사가 겹친다(prod 106키) — 장소가 비어도
        -- 있는 시도·시군구·주관 단체를 함께 맞춘다.
        (CASE WHEN btrim(coalesce(session.row ->> 'subTitle', '')) <> ''
                   AND btrim(coalesce(session.row ->> 'sDate', '')) <> ''
              THEN 'title:' || btrim(session.row ->> 'subTitle')
                   || '::' || btrim(coalesce(session.row ->> 'sido', ''))
                   || '::' || btrim(coalesce(session.row ->> 'gugun', ''))
                   || '::' || btrim(coalesce(session.row ->> 'groupName', ''))
                   || '::' || (session.row ->> 'sDate')
                   || '::' || coalesce(session.row ->> 'eDate', '') END)
    ) AS key(occurrence_key)
    WHERE key.occurrence_key IS NOT NULL
),
old AS (
    SELECT scoped.*
    FROM scoped
    CROSS JOIN LATERAL (
        SELECT t.transition_id, t.transition_kind, t.reason_code, t.provider_dataset_id,
               t.from_quality_state
        FROM feature.feature_state_transitions AS t
        WHERE t.feature_id = scoped.feature_id
          AND t.to_quality_state = 'quarantined'
          AND t.from_quality_state IS DISTINCT FROM 'quarantined'
        ORDER BY t.transition_id DESC
        LIMIT 1
    ) AS entry
    WHERE scoped.placeless AND scoped.quality_state = 'quarantined'
      AND NOT (scoped.source_entity_id = ANY(CAST(:present AS text[])))
      AND entry.transition_kind = 'provider_sync'
      AND entry.provider_dataset_id = scoped.provider_dataset_id
      AND (entry.reason_code = :reason
           OR (entry.reason_code = 'provider_initial' AND entry.from_quality_state IS NULL))
      AND NOT EXISTS (
          SELECT 1 FROM feature.feature_state_transitions AS later
          WHERE later.feature_id = scoped.feature_id
            AND later.transition_id > entry.transition_id
            AND later.transition_kind <> 'provider_sync'
      )
)
SELECT DISTINCT ON (old.feature_id)
       CAST(old.feature_id AS text) AS feature_id, old.row_revision, old.quality_state,
       old.provider_dataset_id, old.source_entity_key, old.source_record_key,
       CAST(successor.feature_id AS text) AS successor_feature_id,
       old_key.occurrence_key
FROM old
JOIN occurrence AS old_key ON old_key.feature_id = old.feature_id
JOIN occurrence AS new_key
  ON new_key.occurrence_key = old_key.occurrence_key AND new_key.feature_id <> old.feature_id
JOIN scoped AS successor ON successor.feature_id = new_key.feature_id AND NOT successor.placeless
ORDER BY old.feature_id, successor.feature_id, old_key.occurrence_key
"""


async def retire_placeless_events_superseded_by_venue(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    snapshot_source_entity_ids: Collection[str],
) -> int:
    """장소가 채워진 새 KHA 행사 Feature가 대신한 장소 없는 옛 격리 Feature를 은퇴시킨다.

    후계가 없으면 아무것도 하지 않는다(옛 행은 격리로 남는다). 은퇴는 옛 Feature 자신의 현재
    원본 증거로 한 ``provider_sync`` 전이이고, 품질 축은 그대로 둔다. audit
    ``causation_ref``에 후계 Feature id와 맞춘 회차 키를 남긴다. commit은 호출자 책임.
    """
    rows = (await session.execute(text(_PLACELESS_HERITAGE_EVENT_SUCCESSORS_SQL), {
        "provider": normalize_provider_name(provider), "dataset_key": dataset_key,
        "source_entity_type": source_entity_type,
        "present": sorted(snapshot_source_entity_ids),
        "reason": EVENT_REQUIRED_DETAILS_REASON,
    })).mappings().all()
    params = [
        {
            "feature_id": row["feature_id"],
            "lifecycle_state": "retired",
            "publication_state": "suppressed",
            "quality_state": row["quality_state"],
            "expected_row_revision": int(row["row_revision"]),
            "state_context": _provider_state_context(
                provider_dataset_id=int(row["provider_dataset_id"]),
                reason_code=EVENT_SUPERSEDED_BY_VENUE_REASON,
                source_membership=_ProviderSourceMembership(
                    source_entity_key=str(row["source_entity_key"]),
                    source_record_key=str(row["source_record_key"]),
                ),
                causation_ref=_event_detail_causation(
                    successor_feature_id=row["successor_feature_id"],
                    matched_occurrence_key=row["occurrence_key"],
                ),
            ),
        }
        for row in rows
    ]
    if params:
        await session.execute(text(_TRANSITION_FEATURE_STATE_SQL), params)
    return len(params)


async def _repair_current_provider_projection(
    session: AsyncSession, bundle: FeatureBundle, *,
    feature_id: str, record_state: _SourceRecordUpsertState,
) -> bool:
    """현재 primary의 분류 base를 수렴시키고 행사 필수 정보 격리를 양방향으로 맞춘다.

    호출자는 source upsert와 link write의 잠금을 유지한다. 동일 head 재수집에서도
    원문/hash/관측 증거를 위조하지 않고 field-patch procedure를 거친다.
    다른 provider의 base, lifecycle/publication, 주소/상세는 재투영하지 않는다.
    행사 품질은 :func:`_reconcile_event_required_details_quality`가 맡는다.
    """
    scope = (bundle.source_record.provider, bundle.source_record.dataset_key)
    category_scope = scope in _CATEGORY_REPROJECTION_SCOPES
    event_scope = scope in _EVENT_QUALITY_SCOPES and bundle.feature.kind.value == "event"
    if not (category_scope or event_scope):
        return False
    if not await _source_record_is_current_head(session, record_state):
        return False
    current = (await session.execute(text("""
        SELECT f.row_revision, f.lifecycle_state, f.publication_state, f.quality_state
        FROM feature.features f
        JOIN provider_sync.source_links sl ON sl.feature_id = f.feature_id
        WHERE f.feature_id = CAST(:id AS uuid)
          AND sl.source_entity_key = :entity AND sl.source_role = 'primary'
        FOR UPDATE OF f, sl
    """), {"id": feature_id, "entity": record_state.source_entity_key})).mappings().one_or_none()
    if current is None or current["lifecycle_state"] != "active":
        return False
    revision = int(current["row_revision"])
    membership = _ProviderSourceMembership(
        source_entity_key=record_state.source_entity_key,
        source_record_key=record_state.source_record_key,
    )
    changed: dict[str, Any] = {}
    if category_scope:
        desired = {
            "core.category": bundle.feature.category,
            "core.marker_icon": bundle.feature.marker_icon,
        }
        base = (await session.execute(text("""
            SELECT field_path, provider_dataset_id, source_entity_key, value_json
            FROM feature.feature_base_field_values
            WHERE feature_id = CAST(:id AS uuid) AND field_path = ANY(CAST(:paths AS text[]))
            ORDER BY field_path
        """), {"id": feature_id, "paths": list(desired)})).mappings().all()
        owns_base = len(base) == len(desired) and all(
            row["provider_dataset_id"] == record_state.provider_dataset_id
            and row["source_entity_key"] == record_state.source_entity_key
            for row in base
        )
        changed = {
            str(row["field_path"]): desired[str(row["field_path"])]
            for row in base if row["value_json"] != desired[str(row["field_path"])]
        } if owns_base else {}
    if changed:
        revision = (
            await _apply_provider_field_values(
                session, feature_id=feature_id,
                provider_dataset_id=record_state.provider_dataset_id,
                source_membership=membership, expected_row_revision=revision,
                values=json.dumps(changed, ensure_ascii=False), geometry_wkt="{}",
            )
        ).row_revision
    quality_changed = event_scope and await _reconcile_event_required_details_quality(
        session, feature_id=feature_id, current=current, revision=revision,
        record_state=record_state, membership=membership,
    )
    return bool(changed) or quality_changed


async def load_bundle(
    session: AsyncSession,
    bundle: FeatureBundle,
    *,
    geo: GeoLoadContext | None = None,
    _chunk: _GeoChunk | None = None,
) -> FeatureLoadResult:
    """``FeatureBundle`` 하나를 적재 (source_record → feature → source_link 순).

    동일 source record 재수집이면 원문은 immutable로 유지하고 entity head의 관측만
    전진시킨다. current record가 달라진 경우에만 feature 본문/version을 갱신한다.
    단, source_record만 있고 feature가 없는 비정상 상태는 생성하고, provider가
    다시 보낸 active feature가 과거 retirement 상태라면 복구한다.
    ``user_request`` feature와 provider 재활성화 방지 override는 복구하지 않는다.
    commit은 호출자 책임.

    ``geo``(ADR-109 결정 3·4)가 있으면 지오코딩 스탬프를 관리한다 — 행의 outcome을 정하고, 같은
    payload라도 스탬프가 현재 토큰과 다르면(stale) 새 geo 값으로 주소 열을 다시 맞추며(값이 같으면
    스탬프만), 빈 답이면 덮지 않고, override와 다르면 finding을 남긴다. 토큰이 없거나 run이 데이터셋
    전환을 가로질렀으면(:meth:`GeoLoadContext.effective_token` None) stale 분기도 스탬프 쓰기도 없다
    — 토큰 도입 전과 같다. ``geo``가 None이면(geo를 배선하지 않은 경로 — price 등) 아무것도 바뀌지
    않는다.
    """
    await lock_feature_curation_write(session)
    record_state = await _upsert_source_record_state(
        session, bundle.source_record
    )
    record_inserted = record_state.inserted
    feature_inserted = False
    feature_updated = False
    if not bundle.feature.provider_natural_key:
        raise FeatureIdentityAnchorError(
            f"provider Feature {bundle.feature.feature_id!r}에 provider_natural_key가 "
            "없다 — identity claim 축(ADR-098)의 세 번째 성분이 비어 있다."
        )
    resolved_feature_id = await _resolve_provider_feature_id(
        session,
        provider_dataset_id=record_state.provider_dataset_id,
        feature_kind=bundle.feature.kind.value,
        natural_key=bundle.feature.provider_natural_key,
    )
    feature_state = (
        _FeatureLoadState(
            exists=False,
            lifecycle_state=None,
            publication_state=None,
            quality_state=None,
            row_revision=None,
            has_provider_reactivation_override=False,
        )
        if resolved_feature_id is None
        else await _feature_load_state(session, resolved_feature_id)
    )
    feature_missing = not feature_state.exists
    link_inserted = False
    # Existing Feature refresh must prove the same primary link inside the
    # provider field-patch procedure. New Feature has no FK target until the
    # create procedure returns, so it creates this link immediately afterward.
    if not feature_missing:
        assert resolved_feature_id is not None  # exists=True면 claim이 풀렸다.
        link_inserted = await upsert_source_link(
            session,
            bundle.source_link,
            feature_id=resolved_feature_id,
            source_record_key=record_state.source_record_key,
        )

    # -- geo 재해석(ADR-109 결정 3·4) -------------------------------------------------
    outcome = None
    token: str | None = None
    if geo is not None:
        outcome = decide_outcome(
            geo.geo_applied,
            has_coord=bundle.feature.coord is not None,
            provider_code_present=provider_code_present(bundle.source_record.raw_data),
            legal_dong_code_present=bundle.feature.address.bjd_code is not None,
            evidence=bundle.geo_attempt,
        )
        token = geo.effective_token()
    geo_relevant = outcome in ("called", "geocoded")
    target_id = (
        resolved_feature_id
        if geo is not None and geo_relevant and not feature_missing
        else None
    )
    # 기존 Feature를 건드리는 행은 geo와 무관해도 선읽기를 **소비**한다 — 이 행이 주소 열을
    # 고쳐 쓸 수 있으므로(payload 변경) 같은 chunk의 뒤 행이 낡은 선읽기로 "값 동일"을 오판하지
    # 않게 그 뒤로는 행 단위로 다시 묻는다. 선읽기 값은 geo 대상 행만 쓴다.
    taken = (
        _chunk.take(resolved_feature_id)
        if _chunk is not None and not feature_missing and resolved_feature_id is not None
        else None
    )
    prefetched = taken if target_id is not None else None
    if prefetched is not None:
        stale = token is not None and prefetched[0]
    else:
        stale = (
            token is not None
            and target_id is not None
            and await is_stale(session, target_id, token)
        )
    # 같은 원본이어도 좌표를 새로 채우거나(결측 보정) 잘못 찾은 좌표를 걷으려고 본문을 다시 쓴다.
    coord_repair = (
        not record_state.became_current
        and not feature_missing
        and resolved_feature_id is not None
        and (
            await _needs_coordinate_backfill(session, bundle, feature_id=resolved_feature_id)
            or await _needs_coordinate_withdrawal(
                session,
                bundle,
                feature_id=resolved_feature_id,
                source_entity_key=record_state.source_entity_key,
            )
        )
        # 옛 artifact replay는 현재 원본이 아니다 — 그 본문을 쓰지 않는다(재투영과 같은 조건).
        and await _source_record_is_current_head(session, record_state)
    )
    new_address = bundle.feature.address
    new_geo_values = address_column_values(new_address)
    stored: StoredGeoColumns | None = None
    guarded = False
    if target_id is not None and (record_state.became_current or stale or coord_repair):
        stored = (
            prefetched[1]
            if prefetched is not None
            else await read_stored_geo_columns(session, target_id)
        )
        guarded = empty_answer_guard(
            stored,
            new_geo_values,
            provider_code=provider_code_present(bundle.source_record.raw_data),
        )
    stale_unchanged = False
    stale_rewritten = False
    partial_kept = False
    # 기존 Feature 갱신 patch의 결과. 이 원천이 대표가 아니면 관측이 보조 관측으로 간다(ADR-133).
    patch_outcome: _ProviderPatchOutcome | None = None

    if record_state.became_current or feature_missing or coord_repair:
        feature_to_write = bundle.feature
        if guarded and stored is not None and "address" not in stored.overridden_columns():
            # 빈 답 가드: payload가 바뀐 행도 주소 열만은 저장값을 지킨다(나머지 필드는 패치).
            # ``address``에 override가 있으면 저장값은 override 값이다 — 그것을 provider base로
            # 옮겨 적지 않는다(override를 걷으면 사람 값이 provider 값처럼 남는다). 그 열은
            # patch가 어차피 건너뛰므로 새 답을 그대로 base에 둔다.
            feature_to_write = bundle.feature.model_copy(
                update={"address": Address.model_validate(stored.values["address"] or {})}
            )
        feature_inserted, patch_outcome = await _upsert_provider_feature(
            session,
            feature_to_write,
            provider_dataset_id=record_state.provider_dataset_id,
            source_membership=_ProviderSourceMembership(
                source_entity_key=record_state.source_entity_key,
                source_record_key=record_state.source_record_key,
            ),
        )
        feature_updated = not feature_inserted
    elif stale and not guarded and stored is not None:
        new_address, kept_fields = keep_partially_regressed_fields(stored, new_address)
        if kept_fields:
            # 같은 법정동인데 geo 전용 필드만 사라졌다 — 부분 응답으로 보고 저장값을 지킨다.
            partial_kept = True
            new_geo_values = address_column_values(new_address)
        if differing_columns(stored, new_geo_values):
            feature_inserted, patch_outcome = await _upsert_provider_feature(
                session,
                bundle.feature.model_copy(update={"address": new_address})
                if kept_fields
                else bundle.feature,
                provider_dataset_id=record_state.provider_dataset_id,
                source_membership=_ProviderSourceMembership(
                    source_entity_key=record_state.source_entity_key,
                    source_record_key=record_state.source_record_key,
                ),
            )
            feature_updated = not feature_inserted
            stale_rewritten = True
        else:
            stale_unchanged = True
    # 비대표 원천의 관측은 base·주소 열을 바꾸지 않았다 — 갱신으로 세지 않고, 이 행에는 지오코딩
    # 스탬프도 남기지 않는다(대표의 주소가 이 토큰으로 다시 계산된 것이 아니다 — ADR-133 L2).
    base_diverted = patch_outcome is not None and patch_outcome.diverted
    if base_diverted:
        feature_updated = False
        stale_rewritten = False
    elif patch_outcome is not None and patch_outcome.unchanged:
        # raw만 바뀐 record — base 출처만 옮겼고 Feature는 그대로다(474). 갱신으로 세지 않는다.
        feature_updated = False
    if feature_missing:
        # create wrapper가 claim을 확정했으니 이제 claim 축이 정본 키를 돌려준다.
        # link의 FK 대상은 그 uuid다 — DTO의 legacy ``f_*``를 그대로 넣으면 22P02다.
        resolved_feature_id = await _resolve_provider_feature_id(
            session,
            provider_dataset_id=record_state.provider_dataset_id,
            feature_kind=bundle.feature.kind.value,
            natural_key=bundle.feature.provider_natural_key,
        )
        if resolved_feature_id is None:
            raise FeatureIdentityAnchorError(
                f"provider Feature {bundle.feature.feature_id!r} 생성 직후에도 "
                "identity claim이 없다 — wrapper가 claim을 남기지 않았다."
            )
        link_inserted = await upsert_source_link(
            session,
            bundle.source_link,
            feature_id=resolved_feature_id,
            source_record_key=record_state.source_record_key,
        )
    if feature_inserted:
        # Create procedure는 core identity/state를, subtype FK는 typed detail 행을
        # 먼저 만든다. 그 다음 같은 transaction에서 field patch를 실행해 신규
        # provider Feature도 base ledger와 effective materializer를 반드시 거치게
        # 한다. intermediate head는 배포하지 않는 single-release 규율이라 외부
        # reader가 direct-create 값을 볼 경계는 없다.
        # 정본 키는 바로 위 `feature_missing` 분기가 claim 축에서 이미 풀었다 —
        # `feature_inserted`는 `feature_missing`을 함의하므로 여기서 다시 묻지 않는다.
        # `bundle.feature.feature_id`(legacy `f_*`)를 쓰면 uuid 캐스트에서 22P02다.
        assert resolved_feature_id is not None
        stored_feature_uuid = resolved_feature_id
        created = await _feature_load_state(session, stored_feature_uuid)
        assert created.row_revision is not None
        patch_outcome = await _apply_provider_feature_field_patch(
            session,
            bundle.feature,
            feature_uuid=stored_feature_uuid,
            provider_dataset_id=record_state.provider_dataset_id,
            source_membership=_ProviderSourceMembership(
                source_entity_key=record_state.source_entity_key,
                source_record_key=record_state.source_record_key,
            ),
            expected_row_revision=created.row_revision,
        )
    lifecycle_feature_id = resolved_feature_id or await _resolve_provider_feature_id(
        session,
        provider_dataset_id=record_state.provider_dataset_id,
        feature_kind=bundle.feature.kind.value,
        natural_key=bundle.feature.provider_natural_key,
    )
    if lifecycle_feature_id is None:
        raise FeatureIdentityAnchorError(
            f"provider Feature {bundle.feature.feature_id!r}에 identity claim이 없다 — "
            "lifecycle 전이는 정본 키를 필요로 한다."
        )
    state_updated = await _transition_provider_lifecycle_if_needed(
        session,
        feature_id=lifecycle_feature_id,
        desired_state=_provider_feature_state(bundle.feature),
        provider_dataset_id=record_state.provider_dataset_id,
        source_membership=_ProviderSourceMembership(
            source_entity_key=record_state.source_entity_key,
            source_record_key=record_state.source_record_key,
        ),
    )

    projection_updated = await _repair_current_provider_projection(
        session, bundle, feature_id=lifecycle_feature_id, record_state=record_state,
    )
    feature_updated = feature_updated or projection_updated

    # -- override finding·스탬프(ADR-109 결정 1·4) ---------------------------------------
    override_finding = False
    if token is not None and stored is not None and not guarded and not base_diverted:
        override_finding = await record_override_geo_stale(
            session,
            feature_id=lifecycle_feature_id,
            provider_dataset_id=record_state.provider_dataset_id,
            geo_data_token=token,
            mismatches=override_mismatches(stored, new_geo_values),
        )
    stamped = 0
    if (
        geo is not None
        and outcome is not None
        and not guarded
        and token is not None
        and not base_diverted
    ):
        if _chunk is not None:
            # chunk 끝에 한 문장으로 쓴다(:func:`load_bundles`) — 개수는 그때 센다.
            _chunk.stamps[lifecycle_feature_id] = outcome
        else:
            stamped = await upsert_stamps(
                session, current=geo.current_dataset, outcomes={lifecycle_feature_id: outcome}
            )
    if provider_field_shadow_enabled(
        session,
        provider=bundle.source_record.provider,
        dataset_key=bundle.source_record.dataset_key,
    ) and await _source_record_is_current_head(session, record_state):
        # 기존 typed DTO의 기본 None과 원천 필드 존재는 별개다. 증거가 없으면 recorder가
        # unresolved로 남기며 winner/effective를 갱신하지 않는다. 기본 OFF에는 변환/SQL0회다.
        # 순서가 뒤바뀐 오래된 artifact는 head를 바꾸지 않으므로 건너뛴다. recorder는 현재
        # head만 증거로 받는다(23514). 그대로 넘기면 적재 transaction 전체가 rollback되고
        # 재시도마다 같은 bundle에서 다시 멈춘다. 후보는 현재 head의 것으로 남는다.
        shadow_values, shadow_geometry = "{}", "{}"
        if (
            bundle.provider_field_presence is not None
            and bundle.provider_field_presence.supplied_fields
        ):
            shadow_values, shadow_geometry = _provider_field_patch_payload(
                bundle.feature, feature_uuid=lifecycle_feature_id, parent_feature_id=None
            )
        await capture_provider_field_candidates(
            session,
            feature_id=lifecycle_feature_id,
            dataset_id=record_state.provider_dataset_id,
            entity_key=record_state.source_entity_key,
            record_key=record_state.source_record_key,
            values=shadow_values,
            geometry_wkt=shadow_geometry,
            presence=bundle.provider_field_presence,
        )
    return FeatureLoadResult(
        bundles_total=1,
        features_inserted=int(feature_inserted),
        features_updated=int(feature_updated or state_updated),
        source_records_inserted=int(record_inserted),
        source_links_inserted=int(link_inserted),
        source_links_updated=int(not link_inserted),
        geo_stamps_written=stamped,
        geo_stale_rewritten=int(stale_rewritten),
        geo_stale_unchanged=int(stale_unchanged),
        geo_empty_guarded=int(guarded),
        geo_override_stale_findings=int(override_finding),
        geo_partial_kept=int(partial_kept),
        secondary_observed=0 if patch_outcome is None else patch_outcome.secondary_observed,
    )


_RESOLVE_PROVIDER_FEATURE_IDS_SQL: Final = text(
    """
SELECT input.ordinal::int AS ordinal,
       feature.resolve_provider_feature_id(
           CAST(:provider_dataset_id AS bigint), input.feature_kind, input.natural_key
       )::text AS feature_id
  FROM unnest(CAST(:feature_kinds AS text[]), CAST(:natural_keys AS text[]))
       WITH ORDINALITY AS input(feature_kind, natural_key, ordinal)
"""
).bindparams(
    bindparam("feature_kinds", type_=ARRAY(Text)),
    bindparam("natural_keys", type_=ARRAY(Text)),
)


async def _prefetch_geo_chunk(
    session: AsyncSession, bundles: Sequence[FeatureBundle], geo: GeoLoadContext
) -> _GeoChunk:
    """chunk의 기존 Feature에 대해 stale 여부와 저장 주소 열을 한 번에 읽는다(ADR-109 결정 4).

    행마다 ``is_stale``·``read_stored_geo_columns``를 따로 물으면 MOIS 롤아웃(수십만 행)에서 행당
    왕복이 2~3번 늘어난다. 그래서 chunk 시작에 정본 키를 dataset별로 한 번에 풀고(SECURITY
    DEFINER 해석 함수 — runtime 롤은 claim 표를 직접 읽지 않는다), 스탬프·저장값을 각각 한
    문장으로 읽는다. 첫 적재(claim 없음)는 미리 읽을 것이 없다 — 그런 행은 stale 분기가 없다.
    """
    groups: dict[tuple[str, str], list[FeatureBundle]] = {}
    for bundle in bundles:
        if not bundle.feature.provider_natural_key:
            continue
        outcome = decide_outcome(
            geo.geo_applied,
            has_coord=bundle.feature.coord is not None,
            provider_code_present=provider_code_present(bundle.source_record.raw_data),
            legal_dong_code_present=bundle.feature.address.bjd_code is not None,
            evidence=bundle.geo_attempt,
        )
        if outcome not in ("called", "geocoded"):
            continue
        key = (bundle.source_record.provider, bundle.source_record.dataset_key)
        groups.setdefault(key, []).append(bundle)
    feature_ids: set[str] = set()
    for (provider, dataset_key), members in groups.items():
        provider_dataset_id = await resolve_active_provider_dataset_id(
            session, provider=provider, dataset_key=dataset_key, lock=True
        )
        rows = (
            await session.execute(
                _RESOLVE_PROVIDER_FEATURE_IDS_SQL,
                {
                    "provider_dataset_id": provider_dataset_id,
                    "feature_kinds": [member.feature.kind.value for member in members],
                    "natural_keys": [
                        str(member.feature.provider_natural_key) for member in members
                    ],
                },
            )
        ).mappings().all()
        feature_ids.update(str(row["feature_id"]) for row in rows if row["feature_id"])
    if not feature_ids:
        return _GeoChunk(stale=frozenset(), stored={})
    return _GeoChunk(
        stale=await stale_among(session, feature_ids, geo.effective_token()),
        stored=await read_stored_geo_columns_many(session, feature_ids),
    )


#: 같은 원본을 다시 받은 bundle을 **한 문장으로** 재관측한다(T-MDB-WAL).
#:
#: ``load_bundle``이 같은 record를 다시 받으면 하는 일은 head ``observed_at``·entity
#: ``last_seen_at`` 전진뿐이다 — 단 아래가 모두 참일 때다(아니면 그 bundle은 평소 경로로 간다).
#:
#: - head의 current record가 같은 payload hash이고 만료가 없다(``expires_at`` NULL — 만료를
#:   옮기는 재관측은 평소 경로가 한다).
#: - claim(``provider_dataset_id``·kind·자연키)이 푸는 Feature가 있고 active이며, 그 Feature와
#:   entity의 primary 연결이 bundle의 ``match_method``·``confidence``와 같다(연결 upsert가 바꿀
#:   것이 없다).
#: - 현재 geo 토큰이 있으면 스탬프가 **그 토큰**이다. 옛 토큰의 ``not_called`` 스탬프도 평소
#:   경로로 보낸다 — 평소 경로는 같은 원본에도 스탬프를 현재 토큰·outcome으로 다시 쓴다(MOIS
#:   재개형 적재의 :data:`_UNCHANGED_ACTIVE_ENTITIES_CTE`는 ``not_called``를 토큰 무관하게 받지만
#:   여기서는 받지 않는다 — 그러면 그 Feature는 다시 지오코딩되지 않는다, #1645 리뷰).
#:
#: 호출자(:func:`_reobserve_unchanged_bundles`)는 원본이 같아도 본문을 다시 보는 dataset(좌표
#: backfill·분류 재투영·행사 격리·field shadow), 원하는 lifecycle이 active가 아닌 bundle, primary가
#: 아닌 연결, 같은 chunk에 두 번 나오는 entity를 미리 뺀다. 갱신은 앞으로만 간다 — 같은 시각이면
#: 쓰지 않는다(``_UPSERT_SOURCE_ENTITY_SQL``·``_UPSERT_SOURCE_ENTITY_HEAD_SQL``과 같은 조건).
_REOBSERVE_UNCHANGED_BUNDLES_SQL: Final = text(
    """
WITH wanted AS (
    SELECT *
    FROM unnest(
        CAST(:source_entity_keys AS text[]),
        CAST(:raw_payload_hashes AS text[]),
        CAST(:observed_ats AS timestamptz[]),
        CAST(:feature_kinds AS text[]),
        CAST(:natural_keys AS text[]),
        CAST(:match_methods AS text[]),
        CAST(:confidences AS integer[])
    ) AS wanted(
        source_entity_key, raw_payload_hash, observed_at, feature_kind, natural_key,
        match_method, confidence
    )
), unchanged AS (
    SELECT wanted.source_entity_key, wanted.observed_at
    FROM wanted
    JOIN provider_sync.source_entities AS entity
      ON entity.source_entity_key = wanted.source_entity_key
     AND entity.provider_dataset_id = CAST(:provider_dataset_id AS bigint)
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = wanted.source_entity_key
    JOIN provider_sync.source_records AS record
      ON record.source_record_key = head.current_source_record_key
     AND record.raw_payload_hash = wanted.raw_payload_hash
    WHERE head.expires_at IS NULL
      AND EXISTS (
        SELECT 1
        FROM provider_sync.source_links AS link
        JOIN feature.features AS claimed
          ON claimed.feature_id = link.feature_id
        WHERE link.source_entity_key = wanted.source_entity_key
          AND link.source_role = 'primary'
          AND link.match_method = wanted.match_method
          AND link.confidence = wanted.confidence
          AND link.feature_id = feature.resolve_provider_feature_id(
              CAST(:provider_dataset_id AS bigint), wanted.feature_kind, wanted.natural_key
          )
          AND claimed.lifecycle_state = 'active'
          AND (
              CAST(:current_data_token AS text) IS NULL
              OR EXISTS (
                  SELECT 1
                  FROM feature.feature_geocode_stamps AS stamp
                  WHERE stamp.feature_id = claimed.feature_id
                    AND stamp.geo_data_token = CAST(:current_data_token AS text)
              )
          )
      )
), heads AS (
    UPDATE provider_sync.source_entity_heads AS head
    SET observed_at = unchanged.observed_at,
        updated_at = clock_timestamp()
    FROM unchanged
    WHERE head.source_entity_key = unchanged.source_entity_key
      AND head.observed_at < unchanged.observed_at
    RETURNING head.source_entity_key
), entities AS (
    UPDATE provider_sync.source_entities AS entity
    SET last_seen_at = GREATEST(entity.last_seen_at, unchanged.observed_at),
        withdrawn_at = CASE
            WHEN unchanged.observed_at >= entity.withdrawn_at THEN NULL
            ELSE entity.withdrawn_at
        END,
        withdrawal_reason = CASE
            WHEN unchanged.observed_at >= entity.withdrawn_at THEN NULL
            ELSE entity.withdrawal_reason
        END
    FROM unchanged
    WHERE entity.source_entity_key = unchanged.source_entity_key
      AND (
          entity.last_seen_at < unchanged.observed_at
          OR entity.withdrawn_at <= unchanged.observed_at
      )
    RETURNING entity.source_entity_key
)
SELECT unchanged.source_entity_key,
       (SELECT count(*) FROM heads) AS heads_touched,
       (SELECT count(*) FROM entities) AS entities_touched
FROM unchanged
"""
).bindparams(
    bindparam("source_entity_keys", type_=ARRAY(Text)),
    bindparam("raw_payload_hashes", type_=ARRAY(Text)),
    bindparam("feature_kinds", type_=ARRAY(Text)),
    bindparam("natural_keys", type_=ARRAY(Text)),
    bindparam("match_methods", type_=ARRAY(Text)),
)


def _reobserve_candidate(session: AsyncSession, bundle: FeatureBundle) -> bool:
    """원본이 같으면 재관측만으로 끝나는 모양의 bundle인가(DB를 보기 전 Python 쪽 조건)."""
    record = bundle.source_record
    scope = (record.provider, record.dataset_key)
    return not (
        record.expires_at is not None
        or bundle.source_link.source_role.value != "primary"
        or bundle.feature.lifecycle_state != "active"
        or not bundle.feature.provider_natural_key
        or _coordinate_found_by_address(bundle)
        or _is_north_korea_heritage_without_coordinate(bundle)
        or scope in _CATEGORY_REPROJECTION_SCOPES
        or scope in _EVENT_QUALITY_SCOPES
        or provider_field_shadow_enabled(
            session, provider=record.provider, dataset_key=record.dataset_key
        )
    )


async def _reobserve_unchanged_bundles(
    session: AsyncSession,
    bundles: Sequence[FeatureBundle],
    *,
    geo: GeoLoadContext | None,
) -> tuple[list[FeatureBundle], FeatureLoadResult]:
    """원본이 그대로인 bundle을 dataset마다 한 문장으로 재관측하고 나머지를 돌려준다(T-MDB-WAL).

    prod 2026-11-15~12-12: 적재 per-row 문장(source record·entity·head·link)이 각 약 240만 번
    돌았고 새 source record는 23만 건이었다 — 약 90%가 같은 원본의 재관측이었다. 그 bundle마다
    문장 10여 개가 돌던 것을 dataset당 한 문장으로 바꾼다. 효과는 ``load_bundle``과 같다
    (:data:`_REOBSERVE_UNCHANGED_BUNDLES_SQL`의 조건). 판정과 쓰기가 한 문장이고 호출자가 이미
    feature-curation fence를 쥐었으므로 그 사이에 바뀔 수 없다. 결과는 ``load_bundle``이 같은
    bundle에 냈을 수(``bundles_total``·``source_links_updated``)로 센다.
    """
    keys = [
        _make_source_entity_key(
            provider=bundle.source_record.provider,
            dataset_key=bundle.source_record.dataset_key,
            source_entity_type=bundle.source_record.source_entity_type,
            source_entity_id=bundle.source_record.source_entity_id,
        )
        for bundle in bundles
    ]
    seen: dict[str, int] = {}
    for key in keys:
        seen[key] = seen.get(key, 0) + 1
    groups: dict[tuple[str, str], list[int]] = {}
    for index, bundle in enumerate(bundles):
        if seen[keys[index]] == 1 and _reobserve_candidate(session, bundle):
            record = bundle.source_record
            groups.setdefault((record.provider, record.dataset_key), []).append(index)
    if not groups:
        return list(bundles), FeatureLoadResult()
    token = geo.effective_token() if geo is not None else None
    reobserved: set[int] = set()
    for (provider, dataset_key), members in groups.items():
        provider_dataset_id = await resolve_active_provider_dataset_id(
            session, provider=provider, dataset_key=dataset_key, lock=True
        )
        rows = (
            await session.execute(
                _REOBSERVE_UNCHANGED_BUNDLES_SQL,
                {
                    "provider_dataset_id": provider_dataset_id,
                    "current_data_token": token,
                    "source_entity_keys": [keys[i] for i in members],
                    "raw_payload_hashes": [
                        bundles[i].source_record.raw_payload_hash for i in members
                    ],
                    "observed_ats": [bundles[i].source_record.imported_at for i in members],
                    "feature_kinds": [bundles[i].feature.kind.value for i in members],
                    "natural_keys": [
                        str(bundles[i].feature.provider_natural_key) for i in members
                    ],
                    "match_methods": [bundles[i].source_link.match_method for i in members],
                    "confidences": [bundles[i].source_link.confidence for i in members],
                },
            )
        ).scalars().all()
        done = {str(key) for key in rows}
        reobserved.update(i for i in members if keys[i] in done)
    remaining = [bundle for index, bundle in enumerate(bundles) if index not in reobserved]
    return remaining, FeatureLoadResult(
        bundles_total=len(reobserved), source_links_updated=len(reobserved)
    )


async def load_bundles(
    session: AsyncSession,
    bundles: Iterable[FeatureBundle],
    *,
    geo: GeoLoadContext | None = None,
) -> FeatureLoadResult:
    """``FeatureBundle`` 다수를 같은 session(transaction)에서 순차 적재.

    commit은 호출자 책임 (단위 of work — 하나라도 실패하면 호출자가 rollback).
    bulk COPY 최적화(ADR-013)는 후속 — 본 함수는 정확성 우선 순차 upsert.

    ``geo``가 있으면 geo 사실은 chunk 단위다(:func:`_prefetch_geo_chunk`) — stale 판정·저장값
    읽기는 시작에 한 번, 스탬프는 끝에 한 문장. 끝에서 토큰을 다시 보고, 그 사이 run이 데이터셋
    전환을 가로질렀으면(:meth:`GeoLoadContext.effective_token` None) 스탬프를 쓰지 않는다.
    """
    materialized = list(bundles)
    total = FeatureLoadResult()
    pending = materialized
    if materialized:
        await lock_feature_curation_write(session)
        pending, total = await _reobserve_unchanged_bundles(session, materialized, geo=geo)
    chunk: _GeoChunk | None = None
    if geo is not None and pending:
        chunk = await _prefetch_geo_chunk(session, pending, geo)
    for bundle in pending:
        loaded = await load_bundle(session, bundle, geo=geo, _chunk=chunk)
        total = total.merge(loaded)
    if geo is not None and chunk is not None and chunk.stamps:
        token = geo.effective_token()
        stamped = await upsert_stamps(
            session,
            current=geo.current_dataset if token is not None else None,
            outcomes=chunk.stamps,
        )
        total = total.merge(FeatureLoadResult(geo_stamps_written=stamped))
    if materialized:
        drained = await drain_base_reprojection(session, caller="load_bundles")
        total = total.merge(drained.as_load_result())
    return total


class ProviderEntityReobservationConflict(RuntimeError):
    """재관측하려던 원천 entity가 확인 뒤에 바뀌었다 (ADR-108).

    재개형 적재는 "이미 같은 payload로 적재돼 있다"고 확인한 entity를 변환하지 않고
    관측만 전진시킨다. 확인과 기록 사이에 다른 쓰기가 끼어 그 사실이 깨졌으면 그
    chunk를 통째로 되돌린다 — 다음 실행이 다시 확인하고 필요한 것만 적재한다.
    """


#: 이미 같은 payload로 적재되어 있고, 그 primary feature가 active인 entity.
#:
#: ``load_bundle``이 같은 record를 다시 받았을 때 **아무것도 바꾸지 않는** 조건과 같다(단
#: 점이 없는 행의 좌표 채움은 예외다 — geo 토큰이 바뀐 뒤 한 번은 아래 조건이 그 행을 뺀다).
#: head의 current record가 같은 payload hash면 ``became_current``가 거짓이라 feature 본문을
#: 다시 쓰지 않고, feature가 active면 provider lifecycle 전이도 없다. 그 경우 남는 효과는
#: 관측 시각 전진뿐이고, 그것은 :data:`_REOBSERVE_UNCHANGED_SQL`이 맡는다.
#: retired feature(재활성화 후보)나 head가 다른 payload를 가리키는 entity는 여기서 빠지므로
#: 호출자가 평소 적재 경로로 보낸다. 읽는 표·열은 ``load_bundle``이 이미 읽는 것과 같다.
_UNCHANGED_ACTIVE_ENTITIES_CTE: Final[str] = """
wanted AS (
    SELECT *
    FROM unnest(
        CAST(:source_entity_keys AS text[]),
        CAST(:source_entity_ids AS text[]),
        CAST(:raw_payload_hashes AS text[])
    ) AS wanted(source_entity_key, source_entity_id, raw_payload_hash)
), unchanged AS (
    SELECT wanted.source_entity_key, wanted.source_entity_id
    FROM wanted
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = wanted.source_entity_key
    JOIN provider_sync.source_records AS record
      ON record.source_record_key = head.current_source_record_key
     AND record.raw_payload_hash = wanted.raw_payload_hash
    WHERE EXISTS (
        SELECT 1
        FROM provider_sync.source_links AS link
        JOIN feature.features AS feature
          ON feature.feature_id = link.feature_id
        WHERE link.source_entity_key = wanted.source_entity_key
          AND link.source_role = 'primary'
          AND feature.lifecycle_state = 'active'
          -- ADR-109 결정 4: 현재 geo 토큰이 있으면 스탬프가 그 토큰이거나 `not_called`인 행만
          -- "그대로"다. 스탬프가 없거나 옛 토큰(`called|geocoded`)이면 다시 변환한다. 점이 없는
          -- 행은 `not_called`여도 토큰마다 한 번 다시 변환해 주소로 좌표를 묻는다. 여전히 못 찾으면
          -- 스탬프만 현재 토큰이 되어 같은 토큰에서는 다시 묻지 않는다.
          AND (
              CAST(:current_data_token AS text) IS NULL
              OR EXISTS (
                  SELECT 1
                  FROM feature.feature_geocode_stamps AS stamp
                  WHERE stamp.feature_id = feature.feature_id
                    AND (
                        (stamp.reverse_outcome = 'not_called' AND feature.coord IS NOT NULL)
                        OR stamp.geo_data_token = CAST(:current_data_token AS text)
                    )
              )
          )
    )
)
"""

_FIND_UNCHANGED_ACTIVE_ENTITIES_SQL: Final[str] = (
    "WITH "
    + _UNCHANGED_ACTIVE_ENTITIES_CTE
    + "SELECT source_entity_id FROM unchanged"
)

#: 확인을 **같은 transaction 안에서** 다시 하고, 확인된 것만 관측 시각을 전진시킨다.
#:
#: ``observed_at``이 이미 그 시각 이상이면 쓰지 않는다 — 같은 원천 snapshot으로 다시 돌린
#: run이 백만 행을 매번 다시 쓰지 않게 하려는 것이다(dead tuple·WAL). 트리거
#: ``enforce_source_entity_head_freshness``/``..._seen_at``은 뒤로 가는 것만 막으므로
#: 앞으로만 가는 이 갱신과 충돌하지 않는다. ``expires_at``은 건드리지 않는다 — 같은 시각
#: 재관측에서 그것만 바꾸면 트리거가 거부하고, MOIS record는 만료가 없다.
_REOBSERVE_UNCHANGED_SQL: Final[str] = (
    "WITH "
    + _UNCHANGED_ACTIVE_ENTITIES_CTE
    + """
, heads AS (
    UPDATE provider_sync.source_entity_heads AS head
    SET observed_at = CAST(:observed_at AS timestamptz),
        updated_at = clock_timestamp()
    FROM unchanged
    WHERE head.source_entity_key = unchanged.source_entity_key
      AND head.observed_at < CAST(:observed_at AS timestamptz)
    RETURNING head.source_entity_key
), entities AS (
    UPDATE provider_sync.source_entities AS entity
    SET last_seen_at = GREATEST(entity.last_seen_at, CAST(:observed_at AS timestamptz)),
        -- 다시 관측됐다 — 철회보다 늦은 관측이면 철회를 푼다(461). 철회된 entity는 시각이 같아도
        -- 쓴다.
        withdrawn_at = CASE
            WHEN CAST(:observed_at AS timestamptz) >= entity.withdrawn_at THEN NULL
            ELSE entity.withdrawn_at
        END,
        withdrawal_reason = CASE
            WHEN CAST(:observed_at AS timestamptz) >= entity.withdrawn_at THEN NULL
            ELSE entity.withdrawal_reason
        END
    FROM unchanged
    WHERE entity.source_entity_key = unchanged.source_entity_key
      AND (
          entity.last_seen_at < CAST(:observed_at AS timestamptz)
          OR entity.withdrawn_at <= CAST(:observed_at AS timestamptz)
      )
    RETURNING entity.source_entity_key
)
SELECT
    unchanged.source_entity_id,
    (SELECT count(*) FROM heads) AS heads_touched
FROM unchanged
"""
)


def _unchanged_entity_params(
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    payload_hashes: Mapping[str, str],
    current_data_token: str | None = None,
) -> dict[str, Any]:
    entity_ids = sorted(payload_hashes)
    return {
        "current_data_token": current_data_token,
        "source_entity_keys": [
            _make_source_entity_key(
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                source_entity_id=entity_id,
            )
            for entity_id in entity_ids
        ],
        "source_entity_ids": entity_ids,
        "raw_payload_hashes": [payload_hashes[entity_id] for entity_id in entity_ids],
    }


async def find_unchanged_active_source_entities(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    payload_hashes: Mapping[str, str],
    current_data_token: str | None = None,
) -> frozenset[str]:
    """``source_entity_id → raw_payload_hash`` 중 이미 그대로 적재돼 있는 id를 돌려준다.

    "그대로"는 :data:`_UNCHANGED_ACTIVE_ENTITIES_CTE`의 조건이다 — 다시 적재해도
    관측 시각 말고는 바뀌지 않는 entity. ``current_data_token``이 있으면 지오코딩 스탬프가 그
    토큰이거나 ``not_called``인 행만 "그대로"다(ADR-109 결정 4); None이면 토큰 도입 전과 같다.
    읽기 전용이며 commit하지 않는다(ADR-108).
    """
    if not payload_hashes:
        return frozenset()
    rows = (
        await session.execute(
            text(_FIND_UNCHANGED_ACTIVE_ENTITIES_SQL),
            _unchanged_entity_params(
                provider=normalize_provider_name(provider),
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                payload_hashes=payload_hashes,
                current_data_token=current_data_token,
            ),
        )
    ).scalars().all()
    return frozenset(str(row) for row in rows)


async def reobserve_unchanged_source_entities(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    payload_hashes: Mapping[str, str],
    observed_at: datetime,
    current_data_token: str | None = None,
) -> int:
    """확인된 미변경 entity의 관측 시각을 전진시킨다 (``load_bundle``의 재관측과 같은 효과).

    ``payload_hashes``는 호출자가 앞서 :func:`find_unchanged_active_source_entities`로
    확인한 집합이다. 여기서 **같은 조건을 다시** 확인하고, 하나라도 빠지면
    :class:`ProviderEntityReobservationConflict`로 transaction을 죽인다 — 확인과 기록
    사이에 바뀐 entity를 적재 없이 지나치면 조용한 누락이 된다. 반환값은 실제로 관측
    시각을 갱신한 head 수다. commit은 호출자 책임.
    """
    if not payload_hashes:
        return 0
    await lock_feature_curation_write(session)
    rows = (
        await session.execute(
            text(_REOBSERVE_UNCHANGED_SQL),
            {
                **_unchanged_entity_params(
                    provider=normalize_provider_name(provider),
                    dataset_key=dataset_key,
                    source_entity_type=source_entity_type,
                    payload_hashes=payload_hashes,
                    current_data_token=current_data_token,
                ),
                "observed_at": observed_at,
            },
        )
    ).all()
    confirmed = {str(row.source_entity_id) for row in rows}
    missing = set(payload_hashes) - confirmed
    if missing:
        raise ProviderEntityReobservationConflict(
            f"{len(missing)}개 원천 entity가 확인 뒤에 바뀌었다 "
            f"(예: {sorted(missing)[:3]}) — 이 chunk를 되돌리고 다음 실행이 다시 확인한다."
        )
    # 재관측이 철회를 풀면 대표가 바뀔 수 있다(ADR-133 결정 4·5). 결과는 drain이 로그로 남긴다.
    await drain_base_reprojection(session, caller="reobserve_unchanged_source_entities")
    return int(rows[0].heads_touched) if rows else 0


async def retire_features_absent_from_snapshot(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    snapshot_source_entity_ids: set[str],
) -> int:
    """주어진 primary source의 feature 중 snapshot에 없는 것을 retired 전이.

    전체 snapshot 적재 후 호출 — 이번 snapshot에서 사라진(폐업/제외) feature를
    lifecycle ``retired`` + publication ``suppressed``로 전이한다 (Step A bulk,
    ADR-017 — place는 무기한 유지). 이미 retired인 feature는 건드리지 않는다.
    commit은 호출자 책임.

    Parameters
    ----------
    provider, dataset_key, source_entity_type
        대상 primary source 식별자 (예: ``python-mois-api`` /
        ``mois_license_features_bulk`` / ``license_place``).
    snapshot_source_entity_ids
        이번 snapshot에 포함된 ``source_entity_id`` 집합. 비어 있으면 해당
        source의 모든 선택 가능 feature가 retired 전이된다.

    Returns
    -------
    int
        retired 전이된 feature 수.
    """
    await lock_feature_curation_write(session)
    params = {
        "provider": provider,
        "dataset_key": dataset_key,
        "source_entity_type": source_entity_type,
        "keys": sorted(snapshot_source_entity_ids),
    }
    # snapshot에 있는(적재 못 한 retained 포함) entity의 부재 철회를 먼저 풀고, 부재 entity를
    # 철회로 기록한다 — 보호 판정이 "아직 주장하는 primary"만 센다(461).
    await session.execute(text(_CLEAR_ABSENT_WITHDRAWAL_PRESENT_SQL), params)
    newly_withdrawn = [
        str(key)
        for key in (
            await session.execute(text(_MARK_WITHDRAWN_ABSENT_SQL), params)
        ).scalars()
    ]
    candidates = (
        await session.execute(text(_SOFT_DELETE_NOT_IN_SNAPSHOT_SQL), params)
    ).mappings().all()
    retired = await _retire_provider_candidates(
        session,
        candidates,
        reason_code="provider_snapshot_absent",
    )
    await _log_kept_by_claiming_primary(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        entity_keys=newly_withdrawn,
    )
    # 철회로 대표가 바뀔 수 있다(ADR-133 결정 4·5). 결과는 drain이 로그로 남긴다.
    await drain_base_reprojection(session, caller="retire_features_absent_from_snapshot")
    return retired


async def retire_features_by_source_entity_ids(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    source_entity_ids: set[str],
    withdrawal_reason: str = "provider_tombstone",
) -> int:
    """주어진 ``source_entity_id`` 집합에 **속하는** primary-source feature를 retired 전이.

    Step C 폐업/취소 — provider가 ``closed``/``cancelled``로 통지한 인허가에 대응하는
    feature를 lifecycle ``retired`` + publication ``suppressed``로 전이한다
    (ADR-017 — place는 무기한 유지). snapshot 부재 retirement의
    inverse (snapshot 부재분이 아니라 명시 폐업분)다. 이미 retired인 feature·집합
    밖 feature는 건드리지 않는다. 빈 집합이면 no-op(0). commit은 호출자 책임.

    대상 entity는 먼저 철회로 기록된다(461 ``withdrawn_at``·``withdrawal_reason`` — 다시 적재되면
    풀린다). 아직 Feature를 주장하는(철회되지 않은) 다른 primary를 가진 Feature(병합 master)는
    내리지 않는다 — 부재 은퇴와 같은 규칙이다(ADR-121 결정 4, T-HIKE-COURSE-FOLLOWUP b). 다른
    primary가 같은 호출이든 앞선 호출이든 이미 철회됐으면 내린다. 남긴 Feature는 근거와 함께
    로그로 남긴다.

    Parameters
    ----------
    provider, dataset_key, source_entity_type
        feature가 적재된 **primary source** 식별자 (예: ``python-mois-api`` /
        ``mois_license_features_bulk`` / ``license_place``). 폐업 dataset이 아니라
        feature가 실제 사는 dataset을 가리킨다.
    source_entity_ids
        폐업/취소된 ``source_entity_id`` 집합. 비어 있으면 no-op.

    Returns
    -------
    int
        retired 전이된 feature 수.
    """
    await lock_feature_curation_write(session)
    if not source_entity_ids:
        return 0
    params = {
        "provider": provider,
        "dataset_key": dataset_key,
        "source_entity_type": source_entity_type,
        "keys": sorted(source_entity_ids),
    }
    await session.execute(
        text(_MARK_WITHDRAWN_BY_IDS_SQL), {**params, "reason": withdrawal_reason}
    )
    candidates = (
        await session.execute(text(_INACTIVATE_BY_ENTITY_IDS_SQL), params)
    ).mappings().all()
    retired = await _retire_provider_candidates(
        session,
        candidates,
        reason_code=withdrawal_reason,
    )
    await _log_kept_by_claiming_primary(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        entity_keys=[
            _make_source_entity_key(
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                source_entity_id=entity_id,
            )
            for entity_id in sorted(source_entity_ids)
        ],
    )
    # 철회로 대표가 바뀔 수 있다(ADR-133 결정 4·5). 결과는 drain이 로그로 남긴다.
    await drain_base_reprojection(session, caller="retire_features_by_source_entity_ids")
    return retired


_ACTIVE_PRIMARY_ENTITIES_SQL: Final[str] = """
SELECT DISTINCT se.source_entity_id
FROM provider_sync.source_entities AS se
JOIN provider_sync.provider_datasets AS pd ON pd.provider_dataset_id = se.provider_dataset_id
JOIN provider_sync.source_links AS sl
  ON sl.source_entity_key = se.source_entity_key AND sl.source_role = 'primary'
JOIN feature.features AS f ON f.feature_id = sl.feature_id
WHERE f.lifecycle_state = 'active'
  AND pd.provider = :provider
  AND pd.dataset_key = :dataset_key
  AND se.source_entity_type = :source_entity_type
  AND se.source_entity_id = ANY(CAST(:keys AS text[]))
"""


async def find_active_primary_source_entities(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    source_entity_ids: Collection[str],
) -> frozenset[str]:
    """주어진 entity 중 primary link가 active Feature를 가리키는 것(읽기만).

    MOIS 숙박 계열 중복 흡수가 "가리는 쪽(이긴 record)이 실제로 지도에 있는가"를 묻는다 — 없으면
    가려진 record를 철회하지 않는다(그 시설이 지도에서 사라지지 않게).
    """
    if not source_entity_ids:
        return frozenset()
    rows = await session.execute(
        text(_ACTIVE_PRIMARY_ENTITIES_SQL),
        {
            "provider": provider,
            "dataset_key": dataset_key,
            "source_entity_type": source_entity_type,
            "keys": sorted(set(source_entity_ids)),
        },
    )
    return frozenset(str(value) for value in rows.scalars())


async def retire_features_withdrawn_by_provider(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    source_entity_ids: Collection[str],
) -> int:
    """provider가 **더는 Feature로 내지 않는** entity의 Feature를 retired로 내린다.

    원천에는 영업중으로 남아 있지만 이 저장소가 승격하지 않게 된 record다 — MOIS의 승격 제외
    업태(여행업)와 앞 업종의 같은 시설에 가려진 숙박 record(``providers.mois.LicenseShadowIndex``).
    :func:`retire_features_by_source_entity_ids`와 같은 문장이다 — **그 집합만이 primary
    source인** Feature만 내리고, 관리자가 병합해 다른 primary source를 함께 가진 master는
    남는다. active lifecycle override가 있는 Feature는 procedure가 건너뛴다(관리자 결정 보존).
    빈 집합이면 no-op(0). commit은 호출자 책임.
    """
    return await retire_features_by_source_entity_ids(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        source_entity_ids=set(source_entity_ids),
        withdrawal_reason="provider_withdrawn",
    )


async def retire_geometryless_area_features_by_source(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
) -> int:
    """provider source에 연결된 ``area`` 중 경계 geometry가 없는 feature를 retired 전이.

    기존에 좌표만 있는 record를 ``Feature.kind='area'``로 적재했던 provider를
    재정렬할 때 쓰는 one-way 보정이다. 같은 source entity가 새 ``place`` feature로
    재적재될 수 있으므로 source_entity_id 집합 기반 전환은 쓰지 않는다.
    commit은 호출자 책임.
    """
    await lock_feature_curation_write(session)
    candidates = (
        await session.execute(
            text(_INACTIVATE_GEOMETRYLESS_AREA_BY_SOURCE_SQL),
            {
                "provider": provider,
                "dataset_key": dataset_key,
                "source_entity_type": source_entity_type,
            },
        )
    ).mappings().all()
    return await _retire_provider_candidates(
        session,
        candidates,
        reason_code="provider_invalid_geometry",
    )


# ── notice 라이프사이클 (#632 — 사건 단위 identity + 중복 정리) ─────────────

_NOTICE_SNAPSHOT_RECONCILE_LOCK_SQL: Final[str] = """
SELECT pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('kortravelmap:notice-snapshot-reconcile', 0)
)
"""

_GET_NOTICE_SNAPSHOT_SCOPE_SQL: Final[str] = """
SELECT scope.notice_lifecycle_scope_id, scope.mode, scope.applied_at, scope.state_fingerprint
FROM provider_sync.notice_lifecycle_scopes AS scope
JOIN provider_sync.provider_datasets AS dataset
  ON dataset.provider_dataset_id = scope.provider_dataset_id
WHERE dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
  AND scope.source_entity_type = :source_entity_type
"""

_INSERT_NOTICE_SNAPSHOT_SCOPE_SQL: Final[str] = """
INSERT INTO provider_sync.notice_lifecycle_scopes (
    provider_dataset_id, source_entity_type,
    mode, applied_at, state_fingerprint
) SELECT dataset.provider_dataset_id, :source_entity_type,
    :mode, CAST(:applied_at AS timestamptz), :state_fingerprint
FROM provider_sync.provider_datasets AS dataset
WHERE dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
"""

_UPDATE_NOTICE_SNAPSHOT_SCOPE_SQL: Final[str] = """
UPDATE provider_sync.notice_lifecycle_scopes
SET applied_at = CAST(:applied_at AS timestamptz),
    state_fingerprint = :state_fingerprint
FROM provider_sync.provider_datasets AS dataset
WHERE dataset.provider_dataset_id = provider_sync.notice_lifecycle_scopes.provider_dataset_id
  AND dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
  AND provider_sync.notice_lifecycle_scopes.source_entity_type = :source_entity_type
"""

_UPSERT_NOTICE_EVENT_SCOPE_SQL: Final[str] = """
INSERT INTO provider_sync.notice_lifecycle_scopes (
    provider_dataset_id, source_entity_type,
    mode, applied_at, state_fingerprint
) SELECT dataset.provider_dataset_id, :source_entity_type,
    'event', CAST(:applied_at AS timestamptz), :state_fingerprint
FROM provider_sync.provider_datasets AS dataset
WHERE dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
ON CONFLICT (provider_dataset_id, source_entity_type)
DO UPDATE SET
    applied_at = GREATEST(
        provider_sync.notice_lifecycle_scopes.applied_at,
        EXCLUDED.applied_at
    ),
    state_fingerprint = CASE
        WHEN EXCLUDED.applied_at
             >= provider_sync.notice_lifecycle_scopes.applied_at
        THEN EXCLUDED.state_fingerprint
        ELSE provider_sync.notice_lifecycle_scopes.state_fingerprint
    END
"""


def _sync_notice_lineage_states_sql() -> str:
    """알려진 scope 계보의 present 전이만 changed_at과 함께 저장한다."""
    lineage_sql = _notice_lineage_sql(
        "sr", entity_alias="se", dataset_alias="dataset"
    )
    return f"""
WITH known_lineages AS (
    SELECT DISTINCT {lineage_sql} AS lineage_key
    FROM provider_sync.source_entities AS se
    JOIN provider_sync.provider_datasets AS dataset
      ON dataset.provider_dataset_id = se.provider_dataset_id
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = se.source_entity_key
    JOIN provider_sync.source_records AS sr
      ON sr.source_record_key = head.current_source_record_key
    WHERE dataset.provider = :provider
      AND dataset.dataset_key = :dataset_key
      AND se.source_entity_type = :source_entity_type
    UNION
    SELECT lineage_key
    FROM provider_sync.notice_lineage_states AS state
    JOIN provider_sync.notice_lifecycle_scopes AS scope
      ON scope.notice_lifecycle_scope_id = state.notice_lifecycle_scope_id
    JOIN provider_sync.provider_datasets AS dataset
      ON dataset.provider_dataset_id = scope.provider_dataset_id
    WHERE dataset.provider = :provider
      AND dataset.dataset_key = :dataset_key
      AND scope.source_entity_type = :source_entity_type
    UNION
    SELECT unnest(CAST(:active_keys AS text[]))
), desired AS (
    SELECT
        lineage_key,
        lineage_key = ANY(CAST(:active_keys AS text[])) AS present,
        CAST(NULL AS timestamptz) AS valid_until
    FROM known_lineages
)
INSERT INTO provider_sync.notice_lineage_states (
    notice_lifecycle_scope_id, lineage_key, present, changed_at, valid_until
)
SELECT
    scope.notice_lifecycle_scope_id,
    desired.lineage_key, desired.present, CAST(:closed_at AS timestamptz), desired.valid_until
FROM desired
JOIN provider_sync.notice_lifecycle_scopes AS scope
  ON scope.source_entity_type = :source_entity_type
JOIN provider_sync.provider_datasets AS dataset
  ON dataset.provider_dataset_id = scope.provider_dataset_id
 AND dataset.provider = :provider
 AND dataset.dataset_key = :dataset_key
ON CONFLICT (notice_lifecycle_scope_id, lineage_key)
DO UPDATE SET
    present = EXCLUDED.present,
    changed_at = EXCLUDED.changed_at,
    valid_until = EXCLUDED.valid_until
WHERE provider_sync.notice_lineage_states.present IS DISTINCT FROM EXCLUDED.present
   OR provider_sync.notice_lineage_states.valid_until
      IS DISTINCT FROM EXCLUDED.valid_until
"""


def _notice_snapshot_fingerprint(active_lineage_keys: Sequence[str]) -> str:
    canonical = json.dumps(
        sorted(set(active_lineage_keys)),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return "snapshot:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def _advance_notice_snapshot_scope(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    mode: str,
    checked_at: datetime,
    fingerprint: str,
) -> bool:
    """scope watermark를 전진한다. exact replay면 ``False``를 반환한다."""
    params = {
        "provider": provider,
        "dataset_key": dataset_key,
        "source_entity_type": source_entity_type,
        "mode": mode,
        "applied_at": checked_at,
        "state_fingerprint": fingerprint,
    }
    current = (
        await session.execute(text(_GET_NOTICE_SNAPSHOT_SCOPE_SQL), params)
    ).mappings().one_or_none()
    if current is not None:
        if current["mode"] != mode:
            raise ValueError("notice lifecycle scope mode conflict")
        current_checked_at = current["applied_at"]
        if checked_at < current_checked_at:
            raise ValueError("stale authoritative notice snapshot watermark")
        if checked_at == current_checked_at:
            if fingerprint != current["state_fingerprint"]:
                raise ValueError(
                    "conflicting authoritative notice snapshot at equal watermark"
                )
            return False
        await session.execute(text(_UPDATE_NOTICE_SNAPSHOT_SCOPE_SQL), params)
    else:
        await session.execute(text(_INSERT_NOTICE_SNAPSHOT_SCOPE_SQL), params)
    return True


async def _persist_notice_snapshot_state(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    active_lineage_keys: Sequence[str],
    checked_at: datetime,
) -> None:
    """scope watermark를 검증·전진하고 lineage 상태 전이만 영속화한다."""
    fingerprint = _notice_snapshot_fingerprint(active_lineage_keys)
    params = {
        "provider": provider,
        "dataset_key": dataset_key,
        "source_entity_type": source_entity_type,
        "active_keys": list(active_lineage_keys),
        "closed_at": checked_at,
    }
    await _advance_notice_snapshot_scope(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        mode="snapshot",
        checked_at=checked_at,
        fingerprint=fingerprint,
    )
    # exact replay도 이 동기화를 실행한다. 이전 버전의 부분 반영이나 load 뒤
    # 처음 알려진 lineage 누락을 같은 snapshot 재시도로 self-heal한다.
    await session.execute(text(_sync_notice_lineage_states_sql()), params)


_NOTICE_LINEAGE_EVENT_CONFLICT_SQL: Final[str] = """
WITH incoming AS (
    SELECT lineage_key, present, changed_at, valid_until
    FROM jsonb_to_recordset(CAST(:lineage_events AS jsonb)) AS event(
        lineage_key text,
        present boolean,
        changed_at timestamptz,
        valid_until timestamptz
    )
)
SELECT EXISTS (
    SELECT 1
    FROM incoming
    JOIN provider_sync.notice_lineage_states AS state
      ON state.lineage_key = incoming.lineage_key
    JOIN provider_sync.notice_lifecycle_scopes AS scope
      ON scope.notice_lifecycle_scope_id = state.notice_lifecycle_scope_id
    JOIN provider_sync.provider_datasets AS dataset
      ON dataset.provider_dataset_id = scope.provider_dataset_id
    WHERE dataset.provider = :provider
      AND dataset.dataset_key = :dataset_key
      AND scope.source_entity_type = :source_entity_type
      AND state.changed_at = incoming.changed_at
      AND (
          state.present IS DISTINCT FROM incoming.present
          OR state.valid_until IS DISTINCT FROM incoming.valid_until
      )
)
"""

_UPSERT_NOTICE_LINEAGE_EVENTS_SQL: Final[str] = """
WITH incoming AS (
    SELECT lineage_key, present, changed_at, valid_until
    FROM jsonb_to_recordset(CAST(:lineage_events AS jsonb)) AS event(
        lineage_key text,
        present boolean,
        changed_at timestamptz,
        valid_until timestamptz
    )
)
INSERT INTO provider_sync.notice_lineage_states (
    notice_lifecycle_scope_id, lineage_key, present, changed_at, valid_until
)
SELECT
    scope.notice_lifecycle_scope_id,
    incoming.lineage_key, incoming.present, incoming.changed_at, incoming.valid_until
FROM incoming
JOIN provider_sync.notice_lifecycle_scopes AS scope
  ON scope.source_entity_type = :source_entity_type
JOIN provider_sync.provider_datasets AS dataset
  ON dataset.provider_dataset_id = scope.provider_dataset_id
 AND dataset.provider = :provider
 AND dataset.dataset_key = :dataset_key
ON CONFLICT (notice_lifecycle_scope_id, lineage_key)
DO UPDATE SET
    present = EXCLUDED.present,
    changed_at = EXCLUDED.changed_at,
    valid_until = EXCLUDED.valid_until
WHERE provider_sync.notice_lineage_states.changed_at < EXCLUDED.changed_at
"""

_ACCEPTED_PRESENT_NOTICE_EVENTS_SQL: Final[str] = """
WITH incoming AS (
    SELECT lineage_key, present, changed_at, valid_until
    FROM jsonb_to_recordset(CAST(:lineage_events AS jsonb)) AS event(
        lineage_key text,
        present boolean,
        changed_at timestamptz,
        valid_until timestamptz
    )
)
SELECT incoming.lineage_key
FROM incoming
JOIN provider_sync.notice_lineage_states AS state
  ON state.lineage_key = incoming.lineage_key
JOIN provider_sync.notice_lifecycle_scopes AS scope
  ON scope.notice_lifecycle_scope_id = state.notice_lifecycle_scope_id
JOIN provider_sync.provider_datasets AS dataset
  ON dataset.provider_dataset_id = scope.provider_dataset_id
WHERE dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
  AND scope.source_entity_type = :source_entity_type
  AND incoming.present
  AND state.present
  AND state.changed_at = incoming.changed_at
  AND state.valid_until IS NOT DISTINCT FROM incoming.valid_until
"""


def _notice_lineage_events_fingerprint(
    lineage_events: Mapping[str, tuple[bool, datetime, datetime | None]],
) -> str:
    canonical_events = [
        [
            lineage_key,
            present,
            changed_at.astimezone(UTC).isoformat(),
            valid_until.astimezone(UTC).isoformat()
            if valid_until is not None
            else None,
        ]
        for lineage_key, (present, changed_at, valid_until) in sorted(
            lineage_events.items()
        )
    ]
    canonical = json.dumps(
        canonical_events,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return "events:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def _persist_notice_lineage_events(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    lineage_events: Mapping[str, tuple[bool, datetime, datetime | None]],
    observed_at: datetime,
) -> frozenset[str]:
    """계보별 최신 event를 저장하고 load 가능한 current-present key를 반환한다."""
    fingerprint = _notice_lineage_events_fingerprint(lineage_events)
    scope_params = {
        "provider": provider,
        "dataset_key": dataset_key,
        "source_entity_type": source_entity_type,
        "applied_at": observed_at,
        "state_fingerprint": fingerprint,
    }
    current_scope = (
        await session.execute(text(_GET_NOTICE_SNAPSHOT_SCOPE_SQL), scope_params)
    ).mappings().one_or_none()
    if current_scope is not None and current_scope["mode"] != "event":
        raise ValueError("notice lifecycle scope mode conflict")
    await session.execute(text(_UPSERT_NOTICE_EVENT_SCOPE_SQL), scope_params)
    if not lineage_events:
        return frozenset()
    payload = [
        {
            "lineage_key": lineage_key,
            "present": present,
            "changed_at": changed_at.isoformat(),
            "valid_until": (
                valid_until.isoformat() if valid_until is not None else None
            ),
        }
        for lineage_key, (present, changed_at, valid_until) in sorted(
            lineage_events.items()
        )
    ]
    params = {
        "provider": provider,
        "dataset_key": dataset_key,
        "source_entity_type": source_entity_type,
        "lineage_events": json.dumps(payload, ensure_ascii=False),
    }
    conflict = bool(
        (
            await session.execute(
                text(_NOTICE_LINEAGE_EVENT_CONFLICT_SQL),
                params,
            )
        ).scalar_one()
    )
    if conflict:
        raise ValueError("conflicting notice lineage event at equal event time")
    await session.execute(text(_UPSERT_NOTICE_LINEAGE_EVENTS_SQL), params)
    accepted = await session.execute(
        text(_ACCEPTED_PRESENT_NOTICE_EVENTS_SQL),
        params,
    )
    return frozenset(str(row.lineage_key) for row in accepted)


def _supersede_stale_notice_sql(close_missing: bool) -> str:
    """notice 정리 SQL 2종 — 계보별 latest 아닌 feature retire 후보(+snapshot 동기화).

    ``_PUBLIC_ACTIVE_NOTICE_FILTER_SQL``(read 필터)과 동일 계보/최신 판정을
    write 시점에 set 기반으로 적용한다. ``close_missing=True``면 retire 대신
    현재 feed에 없는 latest 계보를 닫고, 다시 나타난 latest 계보는 이전
    ``valid_end_time``을 지워 활성 상태로 복구한다. feature·계보별 후보는
    ``seen_at``/``source_record_key``를 따로 집계하지 않고 실제 최신 row 하나를
    선택해 read와 winner가 어긋나지 않게 한다. 호출 scope에서 밀린 feature도
    다른 provider/dataset의 primary 계보 winner라면 feature 전체를 삭제하지 않고,
    그 계보로 열린 공유 feature를 현재 scope의 snapshot 부재로 닫지 않는다. 호출
    scope 자체의 winner는 ``ranked``에서 이미 계산하므로 cross-scope 보호 CTE에서
    다시 전수 비교하지 않는다.

    ``close_missing=True``는 ``hidden_before``(적재 이전에 안 보이던 feature_id
    배열)를 추가로 요구한다 — 같은 statement에서 읽는 상태는 이미 이번 적재가
    지나간 뒤라 "직전 가시성"을 스스로 관측할 수 없기 때문이다
    (``_hidden_notice_features``).
    """
    candidate_lifecycle = (
        """
      AND (
        f.lifecycle_state IN ('active', 'retired')
      )
"""
        if close_missing
        else "      AND f.lifecycle_state = 'active'\n"
    )
    lineage_sql = _lineage_sql("head", entity_alias="se")
    canonical_sql = _canonical_notice_feature_sql(
        "f",
        "sr",
        entity_alias="se",
        dataset_alias="dataset",
        lineage=lineage_sql,
    )
    other_lineage_sql = _lineage_sql("other_head", entity_alias="other_se")
    other_canonical_sql = _canonical_notice_feature_sql(
        "other_f",
        "other_sr",
        entity_alias="other_se",
        dataset_alias="other_dataset",
        lineage=other_lineage_sql,
    )
    lineage_cte = f"""
WITH lineage_candidates AS (
    SELECT
        f.feature_id,
        dataset.provider_dataset_id,
        {lineage_sql} AS lineage_key,
        head.observed_at AS seen_at,
        sr.source_record_key AS tiebreak,
        {canonical_sql} AS canonical_identity,
        lineage_state.present AS snapshot_present,
        lineage_state.changed_at AS snapshot_changed_at,
        lineage_state.valid_until AS snapshot_valid_until
    FROM feature.features AS f
    JOIN provider_sync.source_links AS sl
      ON sl.feature_id = f.feature_id
     AND sl.source_role = 'primary'
    JOIN provider_sync.source_entities AS se
      ON se.source_entity_key = sl.source_entity_key
    JOIN provider_sync.provider_datasets AS dataset
      ON dataset.provider_dataset_id = se.provider_dataset_id
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = se.source_entity_key
    JOIN provider_sync.source_records AS sr
      ON sr.source_record_key = head.current_source_record_key
    LEFT JOIN provider_sync.notice_lifecycle_scopes AS lifecycle_scope
      ON lifecycle_scope.provider_dataset_id = se.provider_dataset_id
     AND lifecycle_scope.source_entity_type = se.source_entity_type
    LEFT JOIN provider_sync.notice_lineage_states AS lineage_state
      ON lineage_state.notice_lifecycle_scope_id = lifecycle_scope.notice_lifecycle_scope_id
     AND lineage_state.lineage_key = {lineage_sql}
    WHERE f.kind = 'notice'
      AND dataset.provider = :provider
      AND dataset.dataset_key = :dataset_key
      AND se.source_entity_type = :source_entity_type
{candidate_lifecycle}
),
lineage AS (
    SELECT DISTINCT ON (feature_id, lineage_key)
        feature_id,
        provider_dataset_id,
        lineage_key,
        seen_at,
        tiebreak,
        canonical_identity,
        snapshot_present,
        snapshot_changed_at,
        snapshot_valid_until
    FROM lineage_candidates
    ORDER BY feature_id, lineage_key, seen_at DESC, tiebreak DESC
),
ranked AS (
    SELECT
        feature_id,
        provider_dataset_id,
        lineage_key,
        tiebreak,
        snapshot_present,
        snapshot_changed_at,
        snapshot_valid_until,
        row_number() OVER (
            PARTITION BY lineage_key
            ORDER BY
                seen_at DESC,
                tiebreak DESC,
                canonical_identity DESC,
                feature_id ASC
        ) AS rn
    FROM lineage
),
scoped_feature_ids AS (
    SELECT DISTINCT feature_id
    FROM ranked
),
out_of_scope_feature_lineages AS MATERIALIZED (
    -- MATERIALIZED가 없으면 Postgres가 이 CTE를 갱신 대상 feature마다 다시
    -- 실행한다(T-VN-37 실측: 3,045 notice에서 loops=2,900 → 87.9초). 계보 승패는
    -- 질의당 한 번이면 되는 집합 연산이라 여기서 최적화 장벽을 세운다.
    SELECT DISTINCT ON (
        f.feature_id,
        dataset.provider,
        dataset.dataset_key,
        se.source_entity_type,
        {lineage_sql}
    )
        f.feature_id,
        dataset.provider,
        dataset.dataset_key,
        se.source_entity_type,
        {lineage_sql} AS lineage_key,
        head.observed_at AS seen_at,
        sr.source_record_key AS tiebreak,
        {canonical_sql} AS canonical_identity,
        lineage_state.present AS snapshot_present,
        lineage_state.changed_at AS snapshot_changed_at,
        lineage_state.valid_until AS snapshot_valid_until
    FROM scoped_feature_ids AS scoped
    JOIN feature.features AS f
      ON f.feature_id = scoped.feature_id
    JOIN provider_sync.source_links AS sl
      ON sl.feature_id = f.feature_id
     AND sl.source_role = 'primary'
    JOIN provider_sync.source_entities AS se
      ON se.source_entity_key = sl.source_entity_key
    JOIN provider_sync.provider_datasets AS dataset
      ON dataset.provider_dataset_id = se.provider_dataset_id
    JOIN provider_sync.source_entity_heads AS head
      ON head.source_entity_key = se.source_entity_key
    JOIN provider_sync.source_records AS sr
      ON sr.source_record_key = head.current_source_record_key
    LEFT JOIN provider_sync.notice_lifecycle_scopes AS lifecycle_scope
      ON lifecycle_scope.provider_dataset_id = se.provider_dataset_id
     AND lifecycle_scope.source_entity_type = se.source_entity_type
    LEFT JOIN provider_sync.notice_lineage_states AS lineage_state
      ON lineage_state.notice_lifecycle_scope_id = lifecycle_scope.notice_lifecycle_scope_id
     AND lineage_state.lineage_key = {lineage_sql}
    WHERE f.kind = 'notice'
      AND (
        dataset.provider <> :provider
        OR dataset.dataset_key <> :dataset_key
        OR se.source_entity_type <> :source_entity_type
      )
    ORDER BY
        f.feature_id,
        dataset.provider,
        dataset.dataset_key,
        se.source_entity_type,
        {lineage_sql},
        head.observed_at DESC,
        sr.source_record_key DESC
),
global_feature_wins AS MATERIALIZED (
    SELECT
        current_notice.feature_id,
        bool_or(better.better_exists IS NULL) AS wins_any_lineage,
        bool_or(
            better.better_exists IS NULL
            AND NOT (
                current_notice.provider = :provider
                AND current_notice.dataset_key = :dataset_key
                AND current_notice.source_entity_type = :source_entity_type
            )
        ) AS wins_out_of_scope_lineage,
        bool_or(
            better.better_exists IS NULL
            AND NOT (
                current_notice.provider = :provider
                AND current_notice.dataset_key = :dataset_key
                AND current_notice.source_entity_type = :source_entity_type
            )
            AND current_notice.snapshot_present IS TRUE
        ) AS has_present_out_of_scope_winning_lineage,
        bool_or(
            better.better_exists IS NULL
            AND NOT (
                current_notice.provider = :provider
                AND current_notice.dataset_key = :dataset_key
                AND current_notice.source_entity_type = :source_entity_type
            )
            AND current_notice.snapshot_present IS TRUE
            AND current_notice.snapshot_valid_until IS NULL
        ) AS has_open_present_out_of_scope_winning_lineage,
        max(current_notice.snapshot_valid_until) FILTER (
            WHERE better.better_exists IS NULL
              AND NOT (
                  current_notice.provider = :provider
                  AND current_notice.dataset_key = :dataset_key
                  AND current_notice.source_entity_type = :source_entity_type
              )
              AND current_notice.snapshot_present IS TRUE
        ) AS max_present_valid_until_out_of_scope,
        bool_or(
            better.better_exists IS NULL
            AND NOT (
                current_notice.provider = :provider
                AND current_notice.dataset_key = :dataset_key
                AND current_notice.source_entity_type = :source_entity_type
            )
            AND current_notice.snapshot_present IS NULL
        ) AS has_unknown_out_of_scope_winning_lineage,
        max(current_notice.snapshot_changed_at) FILTER (
            WHERE better.better_exists IS NULL
              AND current_notice.snapshot_present IS FALSE
        ) AS last_inactive_winner_changed_at
    FROM out_of_scope_feature_lineages AS current_notice
    LEFT JOIN LATERAL (
        SELECT 1 AS better_exists
        FROM provider_sync.source_entities AS other_se
        JOIN provider_sync.provider_datasets AS other_dataset
          ON other_dataset.provider_dataset_id = other_se.provider_dataset_id
        JOIN provider_sync.source_entity_heads AS other_head
          ON other_head.source_entity_key = other_se.source_entity_key
        JOIN provider_sync.source_records AS other_sr
          ON other_sr.source_record_key = other_head.current_source_record_key
         AND {other_lineage_sql} = current_notice.lineage_key
        JOIN provider_sync.source_links AS other_sl
          ON other_sl.source_entity_key = other_se.source_entity_key
        JOIN feature.features AS other_f
          ON other_f.feature_id = other_sl.feature_id
        WHERE other_dataset.provider = current_notice.provider
          AND other_dataset.dataset_key = current_notice.dataset_key
          AND other_se.source_entity_type = current_notice.source_entity_type
          AND other_sl.source_role = 'primary'
          AND other_f.feature_id <> current_notice.feature_id
          AND other_f.kind = 'notice'
          AND other_f.lifecycle_state = 'active'
          AND (
            other_head.observed_at > current_notice.seen_at
            OR (
              other_head.observed_at = current_notice.seen_at
              AND other_sr.source_record_key > current_notice.tiebreak
            )
            OR (
              other_head.observed_at = current_notice.seen_at
              AND other_sr.source_record_key = current_notice.tiebreak
              AND (
                (
                  {other_canonical_sql}
                  AND NOT current_notice.canonical_identity
                )
                OR (
                  {other_canonical_sql}
                    = current_notice.canonical_identity
                  AND other_f.feature_id < current_notice.feature_id
                )
              )
            )
          )
        LIMIT 1
    ) AS better ON true
    GROUP BY current_notice.feature_id
)
"""
    if close_missing:
        return (
            lineage_cte
            + """
, feature_snapshot AS (
    SELECT
        feature_id,
        min(provider_dataset_id) AS provider_dataset_id,
        max(tiebreak) FILTER (WHERE rn = 1) AS source_record_key,
        bool_or(rn = 1) AS wins_any_lineage,
        bool_or(
            rn = 1 AND snapshot_present IS TRUE
        ) AS has_present_winning_lineage,
        bool_or(
            rn = 1
            AND snapshot_present IS TRUE
            AND snapshot_valid_until IS NULL
        ) AS has_open_present_winning_lineage,
        max(snapshot_valid_until) FILTER (
            WHERE rn = 1 AND snapshot_present IS TRUE
        ) AS max_present_valid_until,
        bool_or(
            rn = 1 AND snapshot_present IS NULL
        ) AS has_unknown_winning_lineage,
        max(snapshot_changed_at) FILTER (
            WHERE rn = 1 AND snapshot_present IS FALSE
        ) AS inactive_changed_at
    FROM ranked
    GROUP BY feature_id
), feature_lifecycle AS (
    SELECT
        s.feature_id,
        s.provider_dataset_id,
        s.source_record_key,
        (
            s.has_present_winning_lineage
            OR COALESCE(
                global_wins.has_present_out_of_scope_winning_lineage,
                false
            )
        ) AS has_present_winning_lineage,
        (
            s.has_open_present_winning_lineage
            OR COALESCE(
                global_wins.has_open_present_out_of_scope_winning_lineage,
                false
            )
        ) AS has_open_present_winning_lineage,
        (
            s.has_unknown_winning_lineage
            OR COALESCE(
                global_wins.has_unknown_out_of_scope_winning_lineage,
                false
            )
        ) AS has_unknown_winning_lineage,
        COALESCE(
            GREATEST(
                s.max_present_valid_until,
                global_wins.max_present_valid_until_out_of_scope
            ),
            s.max_present_valid_until,
            global_wins.max_present_valid_until_out_of_scope
        ) AS max_present_valid_until,
        COALESCE(
            GREATEST(
                global_wins.last_inactive_winner_changed_at,
                s.inactive_changed_at
            ),
            global_wins.last_inactive_winner_changed_at,
            s.inactive_changed_at,
            CAST(:closed_at AS timestamptz)
        ) AS inactive_changed_at
    FROM feature_snapshot AS s
    LEFT JOIN global_feature_wins AS global_wins
      ON global_wins.feature_id = s.feature_id
    WHERE s.wins_any_lineage
       OR COALESCE(global_wins.wins_out_of_scope_lineage, false)
), lifecycle_desired AS (
    SELECT
        f.feature_id,
        lifecycle.provider_dataset_id,
        lifecycle.source_record_key,
        f.lifecycle_state AS old_lifecycle_state,
        n.valid_end_time AS old_valid_end_time,
        lifecycle.has_present_winning_lineage,
        lifecycle.has_unknown_winning_lineage,
        CASE
          WHEN lifecycle.has_present_winning_lineage
           AND lifecycle.has_open_present_winning_lineage
          THEN NULL
          WHEN lifecycle.has_unknown_winning_lineage
          THEN CASE
            WHEN lifecycle.has_present_winning_lineage
            THEN CASE
              WHEN f.lifecycle_state = 'active'
               AND (
                   n.valid_end_time IS NULL
                   OR n.valid_end_time > CAST(:evaluated_at AS timestamptz)
               )
              THEN CASE
                WHEN n.valid_end_time IS NULL
                THEN NULL
                ELSE GREATEST(
                    lifecycle.max_present_valid_until,
                    n.valid_end_time
                )
              END
              ELSE lifecycle.max_present_valid_until
            END
            ELSE n.valid_end_time
          END
          WHEN lifecycle.has_present_winning_lineage
          THEN lifecycle.max_present_valid_until
          ELSE lifecycle.inactive_changed_at
        END AS desired_valid_end_time,
        EXISTS (
            SELECT 1
            FROM ops.feature_overrides AS fo
            WHERE fo.feature_id = f.feature_id
              AND fo.field_path = 'lifecycle_state'
              AND fo.status = 'active'
              AND fo.override_value = '"retired"'::jsonb
              AND fo.prevent_provider_reactivation
        ) AS reactivation_blocked
    FROM feature.features AS f
    JOIN feature_lifecycle AS lifecycle
      ON lifecycle.feature_id = f.feature_id
    LEFT JOIN feature.feature_notices AS n
      ON n.feature_id = f.feature_id
), lifecycle_targets AS (
    SELECT
        desired.*,
        (
            desired.has_present_winning_lineage
            AND NOT desired.reactivation_blocked
            AND (
                desired.desired_valid_end_time IS NULL
                OR desired.desired_valid_end_time
                   > CAST(:evaluated_at AS timestamptz)
            )
        ) AS should_activate,
        (
            -- 이 statement가 읽는 core/subtype 상태는 **이미 이번 적재가 지나간
            -- 뒤**다. 같은 계보가 다시 나타나면 bundle 적재가 notice subtype을
            -- 통째로 다시 써서(``valid_end_time = EXCLUDED.valid_end_time``,
            -- KREX DTO는 NULL) 닫혀 있던 feature가 여기 도달하기 전에 이미
            -- 열린다. 그러면 "직전에 안 보였다"가 관측 불가라 재등장 집계가
            -- 구조적으로 항상 0이 된다(실측: 적재 전 valid_end=03:20 → 적재 후
            -- NULL → reconcile 반환행 0건). 그래서 **적재 이전** 가시성은
            -- 호출자가 재어 ``hidden_before``로 넘긴다 — 적재가 없는 경로
            -- (close/supersede)는 빈 배열이라 종전 판정 그대로다.
            NOT (desired.feature_id = ANY(CAST(:hidden_before AS uuid[])))
            AND desired.old_lifecycle_state = 'active'
            AND (
                desired.old_valid_end_time IS NULL
                OR desired.old_valid_end_time
                   > CAST(:evaluated_at AS timestamptz)
            )
        ) AS was_visible
    FROM lifecycle_desired AS desired
), lifecycle_changes AS (
    SELECT
        target.*,
        (
            (
                target.should_activate
                OR (
                    target.old_lifecycle_state = 'active'
                )
            )
            AND (
                target.desired_valid_end_time IS NULL
                OR target.desired_valid_end_time
                   > CAST(:evaluated_at AS timestamptz)
            )
        ) AS will_be_visible
    FROM lifecycle_targets AS target
)
-- T-VN-36: notice 효력 종료도 provider base/effective field patch에서만 바꾼다.
-- lifecycle 후보 집합은 여기서 결정하되, 반환행을 읽은 caller가 current source
-- evidence와 Feature revision을 다시 잠가 ``notice.valid_end_time`` path를 물화한다.
-- 미래 발효 전 철회(valid_end < valid_start)는 여전히 허용되는 정상 상태다.
, lifecycle_outcomes AS (
    SELECT
        target.feature_id,
        target.provider_dataset_id,
        target.source_record_key,
        -- caller가 base patch를 할지 판정하려면 **직전 값**도 함께 반환해야 한다.
        -- 종전 판은 CTE 안에서 곧바로 UPDATE했으므로 필요 없었지만, T-VN-36에서
        -- 쓰기를 caller의 field patch로 옮기면서 이 열이 바깥 SELECT 목록에만 남고
        -- projection에서 빠져 SQL 자체가 UndefinedColumn으로 죽었다.
        target.old_valid_end_time,
        target.desired_valid_end_time,
        target.should_activate
          AND target.old_lifecycle_state = 'retired' AS reactivate,
        (NOT target.was_visible AND target.will_be_visible) AS reopened,
        (target.was_visible AND NOT target.will_be_visible) AS closed
    FROM lifecycle_changes AS target
    WHERE (
          target.old_valid_end_time
            IS DISTINCT FROM target.desired_valid_end_time
          OR (
              target.should_activate
              AND target.old_lifecycle_state = 'retired'
          )
          -- 적재가 먼저 되살린 재등장은 여기 도달했을 때 core/subtype이 이미
          -- 최종 상태다(갱신할 컬럼이 없다). 그래도 RETURNING에 실어야 재등장
          -- 집계가 잡히므로 전이 자체를 갱신 조건에 포함한다. ``was_visible``이
          -- ``hidden_before``로 고정되는 경로에서만 참이 되므로, 적재가 이미
          -- 손댄 행 외에는 추가 갱신이 생기지 않는다.
          OR (
              NOT target.was_visible
              AND target.will_be_visible
          )
      )
)
SELECT feature_id, provider_dataset_id, source_record_key, old_valid_end_time,
       desired_valid_end_time,
       reactivate, reopened, closed
FROM lifecycle_outcomes
"""
        )
    return (
        lineage_cte
        + """
, feature_rank AS (
    SELECT
        feature_id,
        min(provider_dataset_id) AS provider_dataset_id,
        bool_or(rn = 1) AS wins_any_lineage,
        bool_or(rn > 1) AS loses_any_lineage
    FROM ranked
    GROUP BY feature_id
)
SELECT r.feature_id, r.provider_dataset_id
FROM feature_rank AS r
JOIN feature.features AS f
  ON f.feature_id = r.feature_id
LEFT JOIN global_feature_wins AS global_wins
  ON global_wins.feature_id = r.feature_id
WHERE r.loses_any_lineage
  AND NOT r.wins_any_lineage
  AND NOT COALESCE(global_wins.wins_any_lineage, false)
  AND f.lifecycle_state = 'active'
"""
    )


# 적재 **이전** 가시성 관측 — ``was_visible``의 정본 입력.
#
# ``_supersede_stale_notice_sql(close_missing=True)``의 판정과 글자 그대로 같은
# 술어의 부정이다(lifecycle_state/valid_end_time + 같은 ``evaluated_at``).
# subtype 행이 아직 없는 신규 feature는 LEFT JOIN으로 ``valid_end_time IS NULL``
# 이 되지만 features 행 자체가 없으므로 결과에 들어오지 않는다 — 처음 적재되는
# 공고를 "재등장"으로 세지 않기 위해 필요한 성질이다.
_HIDDEN_NOTICE_FEATURES_SQL: Final[str] = """
SELECT f.feature_id
FROM feature.features AS f
LEFT JOIN feature.feature_notices AS n
  ON n.feature_id = f.feature_id
WHERE f.feature_id = ANY(CAST(:feature_ids AS uuid[]))
  AND NOT (
      f.lifecycle_state = 'active'
      AND (
          n.valid_end_time IS NULL
          OR n.valid_end_time > CAST(:evaluated_at AS timestamptz)
      )
  )
"""


async def _hidden_notice_features(
    session: AsyncSession,
    *,
    feature_ids: Collection[str],
    evaluated_at: datetime,
) -> frozenset[str]:
    """``feature_ids`` 중 지금 시점에 **보이지 않는** feature 집합.

    입력은 provider가 준 legacy 주소일 수 있다(적재 **전**에 재므로 정본 키를
    아직 모르는 것이 정상이다). 아직 존재하지 않는 참조는 결과에서 빠지고, 그것이
    "아직 없다"의 정확한 표현이다 — 그 Feature는 `old_lifecycle_state`가 NULL이라
    하류의 `was_visible` 판정에서 이미 거짓이다.
    """
    if not feature_ids:
        return frozenset()
    canonical = await resolve_canonical_feature_ids(session, feature_ids, strict=False)
    if not canonical:
        return frozenset()
    rows = await session.execute(
        text(_HIDDEN_NOTICE_FEATURES_SQL),
        {
            "feature_ids": sorted(set(canonical.values())),
            "evaluated_at": evaluated_at,
        },
    )
    return frozenset(str(row.feature_id) for row in rows)


@dataclass(frozen=True)
class NoticeReconcileResult:
    """notice 정리 결과 — 중복 제거 / 계보 소멸 닫기 / 재등장 복구 건수."""

    superseded: int = 0
    closed: int = 0
    reopened: int = 0
    #: 종료 시각을 base에 쓰지 못한 Feature — 쓸 수 있는 명의가 대표가 아니라 보조 관측으로
    #: 갔다(ADR-133). 0이 아니면 로그 WARNING과 같다. 그 Feature의 종료 시각은 그대로다.
    end_time_unapplied: int = 0


@dataclass(frozen=True)
class NoticeFeatureLoadResult:
    """notice bundle 원자 적재와 영속 lifecycle materialize 결과."""

    load: FeatureLoadResult
    reconcile: NoticeReconcileResult


async def load_authoritative_notice_snapshot(
    session: AsyncSession,
    *,
    bundles: Sequence[FeatureBundle],
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    active_lineage_keys: Collection[str],
    observed_at: datetime,
) -> NoticeFeatureLoadResult:
    """full snapshot 적재·state CAS·Feature lifecycle을 한 transaction에서 수행."""
    await lock_feature_curation_write(session)
    await session.execute(text(_NOTICE_SNAPSHOT_RECONCILE_LOCK_SQL))
    normalized_active_keys = sorted(set(active_lineage_keys))
    fingerprint = _notice_snapshot_fingerprint(normalized_active_keys)
    # scope CAS는 적재 전에 수행해 stale/conflicting snapshot이 Feature를
    # 건드리지 못하게 한다. lineage 동기화는 적재 뒤에 수행해야 이번 snapshot에
    # 처음 등장한 source lineage까지 known set에 포함된다.
    await _advance_notice_snapshot_scope(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        mode="snapshot",
        checked_at=observed_at,
        fingerprint=fingerprint,
    )
    # 적재는 notice subtype을 통째로 다시 쓰므로(``valid_end_time``까지) 닫혀
    # 있던 feature가 여기서 이미 열린다. lifecycle 판정이 "직전에 안 보였다"를
    # 잃지 않도록 적재 **이전**에 재고, 같은 시각 기준을 lifecycle에도 넘긴다.
    evaluated_at = datetime.now(UTC)
    hidden_before = await _hidden_notice_features(
        session,
        feature_ids=[bundle.feature.feature_id for bundle in bundles],
        evaluated_at=evaluated_at,
    )
    loaded = await load_bundles(session, bundles)
    await _persist_notice_snapshot_state(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        active_lineage_keys=normalized_active_keys,
        checked_at=observed_at,
    )
    reconciled = await _reconcile_persisted_notice_scope(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        closed_at=observed_at,
        evaluated_at=evaluated_at,
        hidden_before=hidden_before,
    )
    return NoticeFeatureLoadResult(load=loaded, reconcile=reconciled)


async def load_notice_event_bundles(
    session: AsyncSession,
    *,
    bundles: Sequence[FeatureBundle],
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    lineage_events: Mapping[str, tuple[bool, datetime, datetime | None]],
    observed_at: datetime,
) -> NoticeFeatureLoadResult:
    """event notice 적재·member 전이·Feature lifecycle을 한 transaction에서 수행."""
    await lock_feature_curation_write(session)
    bundle_lineage_keys: list[str] = []
    seen_bundle_lineage_keys: set[str] = set()
    duplicate_lineage_keys: set[str] = set()
    for bundle in bundles:
        lineage_key = bundle.source_record.source_entity_id
        bundle_lineage_keys.append(lineage_key)
        if lineage_key in seen_bundle_lineage_keys:
            duplicate_lineage_keys.add(lineage_key)
        seen_bundle_lineage_keys.add(lineage_key)
    if duplicate_lineage_keys:
        raise ValueError(
            "notice event batch contains multiple bundles for one lineage: "
            + ", ".join(sorted(duplicate_lineage_keys))
        )
    invalid_bundle_lineage_keys = sorted(
        lineage_key
        for lineage_key in bundle_lineage_keys
        if lineage_key not in lineage_events
    )
    if invalid_bundle_lineage_keys:
        raise ValueError(
            "notice event bundle requires a matching lineage event: "
            + ", ".join(invalid_bundle_lineage_keys)
        )
    await session.execute(text(_NOTICE_SNAPSHOT_RECONCILE_LOCK_SQL))
    accepted_present = await _persist_notice_lineage_events(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        lineage_events=lineage_events,
        observed_at=observed_at,
    )
    accepted_bundles = [
        bundle
        for bundle in bundles
        if bundle.source_record.source_entity_id in accepted_present
    ]
    materialized_at = datetime.now(UTC)
    active_bundles: list[FeatureBundle] = []
    expired_bundles: list[FeatureBundle] = []
    for bundle in accepted_bundles:
        valid_until = lineage_events[
            bundle.source_record.source_entity_id
        ][2]
        target = (
            active_bundles
            if valid_until is None or valid_until > materialized_at
            else expired_bundles
        )
        target.append(bundle)
    # snapshot 경로와 같은 이유로 적재 이전 가시성을 먼저 잰다.
    hidden_before = await _hidden_notice_features(
        session,
        feature_ids=[bundle.feature.feature_id for bundle in active_bundles],
        evaluated_at=materialized_at,
    )
    loaded = await load_bundles(session, active_bundles)
    # 만료된 rolling-window 발표도 SourceRecord 감사 이력은 남긴다. 다만 일반
    # bundle load의 provider reactivation을 거치면 soft-delete/purge된 Feature가
    # 과거 사건으로 되살아나므로 Feature/source_link는 만들거나 갱신하지 않는다.
    for bundle in expired_bundles:
        source_record_inserted = await upsert_source_record(
            session, bundle.source_record
        )
        loaded = loaded.merge(
            FeatureLoadResult(
                bundles_total=1,
                source_records_inserted=int(source_record_inserted),
            )
        )
    reconciled = await _reconcile_persisted_notice_scope(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        closed_at=max(
            (changed_at for _, changed_at, _ in lineage_events.values()),
            default=observed_at,
        ),
        evaluated_at=materialized_at,
        hidden_before=hidden_before,
    )
    return NoticeFeatureLoadResult(load=loaded, reconcile=reconciled)


async def get_notice_snapshot_watermark(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
) -> datetime | None:
    """해당 authoritative notice scope의 최근 적용 watermark를 반환한다."""
    result = await session.execute(
        text(_GET_NOTICE_SNAPSHOT_SCOPE_SQL),
        {
            "provider": provider,
            "dataset_key": dataset_key,
            "source_entity_type": source_entity_type,
        },
    )
    row = result.mappings().one_or_none()
    return None if row is None else row["applied_at"]


async def supersede_stale_notice_features(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    active_lineage_keys: Collection[str] | None = None,
    closed_at: datetime | None = None,
) -> NoticeReconcileResult:
    """notice 중복/소멸 정리 — 적재 직후 호출하는 write-시점 reconciliation(#632).

    1. **중복 정리**: 같은 계보(``_notice_lineage_sql``)에 feature가 2개 이상이면
       latest(최근 확인 시각) 1개만 남기고 나머지를 lifecycle retire한다. identity 스킴 변경으로
       재키잉된 구세대 feature가 신세대에 밀려나는 경로다.
    2. **snapshot 상태 동기화** (``active_lineage_keys``/``closed_at`` 제공 시):
       현재 feed에 없는 latest 계보는 ``valid_end_time=closed_at``으로 닫고,
       다시 나타난 latest 계보는 기존 ``valid_end_time``을 지운다. transient
       feed(KREX 실시간 돌발)의 소멸과 재등장을 모두 self-heal한다.

    commit은 호출자 책임.
    """
    await lock_feature_curation_write(session)
    snapshot_params: dict[str, object] | None = None
    if active_lineage_keys is not None and closed_at is not None:
        # snapshot 상태 갱신과 공유 Feature lifecycle 판정을 scope 간 직렬화한다.
        # transaction advisory lock이므로 caller commit/rollback까지 유지된다.
        await session.execute(text(_NOTICE_SNAPSHOT_RECONCILE_LOCK_SQL))
        normalized_active_keys = sorted(set(active_lineage_keys))
        snapshot_params = {
            "provider": provider,
            "dataset_key": dataset_key,
            "source_entity_type": source_entity_type,
            "active_keys": normalized_active_keys,
            "closed_at": closed_at,
        }
        await _persist_notice_snapshot_state(
            session,
            provider=provider,
            dataset_key=dataset_key,
            source_entity_type=source_entity_type,
            active_lineage_keys=normalized_active_keys,
            checked_at=closed_at,
        )

    return await _reconcile_persisted_notice_scope(
        session,
        provider=provider,
        dataset_key=dataset_key,
        source_entity_type=source_entity_type,
        closed_at=closed_at if snapshot_params is not None else None,
    )


async def _reconcile_persisted_notice_scope(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    closed_at: datetime | None,
    evaluated_at: datetime | None = None,
    hidden_before: Collection[str] = (),
) -> NoticeReconcileResult:
    """영속 lineage state로 scope의 dedup과 Feature lifecycle을 재계산한다.

    ``hidden_before``는 **이번 적재 이전에** 보이지 않던 feature_id다. 이 함수가
    읽는 상태는 적재가 지나간 뒤라 재등장 feature가 이미 열려 있으므로, 적재를
    앞세우는 호출자(``load_*_notice_*``)는 ``_hidden_notice_features``로 잰 값을
    반드시 넘겨야 재등장/종료 집계가 맞는다. 적재가 없는 호출자는 생략한다.
    """
    lifecycle_evaluated_at = evaluated_at or datetime.now(UTC)
    result = await session.execute(
        text(_supersede_stale_notice_sql(close_missing=False)),
        {
            "provider": provider,
            "dataset_key": dataset_key,
            "source_entity_type": source_entity_type,
        },
    )
    superseded = await _retire_provider_candidates(
        session,
        result.mappings().all(),
        reason_code="provider_notice_superseded",
    )
    closed = 0
    reopened = 0
    end_time_unapplied = 0
    if closed_at is not None:
        result = await session.execute(
            text(_supersede_stale_notice_sql(close_missing=True)),
            {
                "provider": provider,
                "dataset_key": dataset_key,
                "source_entity_type": source_entity_type,
                "closed_at": closed_at,
                "evaluated_at": lifecycle_evaluated_at,
                "hidden_before": sorted(set(hidden_before)),
            },
        )
        snapshot_updates = result.mappings().all()
        for row in snapshot_updates:
            if row["old_valid_end_time"] != row["desired_valid_end_time"]:
                current = await _feature_load_state(session, str(row["feature_id"]))
                if not current.exists or current.row_revision is None:
                    raise RuntimeError("notice lifecycle outcome lost its Feature")
                applied = await _write_notice_end_time(
                    session,
                    feature_id=str(row["feature_id"]),
                    provider_dataset_id=int(row["provider_dataset_id"]),
                    expected_row_revision=current.row_revision,
                    end_time=row["desired_valid_end_time"],
                )
                end_time_unapplied += int(not applied)
            if not bool(row["reactivate"]):
                continue
            await _transition_provider_lifecycle_if_needed(
                session,
                feature_id=str(row["feature_id"]),
                desired_state=ProviderFeatureState(
                    lifecycle_state="active",
                    publication_state="published",
                    quality_state="valid",
                ),
                provider_dataset_id=int(row["provider_dataset_id"]),
                source_membership=None,
            )
        reopened = sum(bool(row["reopened"]) for row in snapshot_updates)
        closed = sum(bool(row["closed"]) for row in snapshot_updates)
        # soft-delete됐던 winner를 복구하면서 같은 계보의 legacy active feature와
        # 다시 공존할 수 있다. 복구가 실제 발생한 경우에만 한 번 더 정리해
        # transaction 밖으로 중복 active feature가 노출되지 않게 한다.
        if reopened:
            result = await session.execute(
                text(_supersede_stale_notice_sql(close_missing=False)),
                {
                    "provider": provider,
                    "dataset_key": dataset_key,
                    "source_entity_type": source_entity_type,
                },
            )
            superseded += await _retire_provider_candidates(
                session,
                result.mappings().all(),
                reason_code="provider_notice_superseded",
            )
    return NoticeReconcileResult(
        superseded=superseded,
        closed=closed,
        reopened=reopened,
        end_time_unapplied=end_time_unapplied,
    )


async def _write_notice_end_time(
    session: AsyncSession,
    *,
    feature_id: str,
    provider_dataset_id: int,
    expected_row_revision: int,
    end_time: datetime | None,
) -> bool:
    """notice 종료 시각을 base에 쓴다. 실제로 base에 닿았으면 True.

    종료 시각은 모든 계보로 계산한 Feature 수준 결과다 — 이 scope의 원천이 아니라 대표 원천 명의로
    쓴다(:func:`_base_writer_membership_for_feature`). 대표의 dataset이 비활성이거나 head가 없으면
    이 scope의 원천으로 물러나는데, 그 원천이 대표가 아니면 procedure가 base 대신 보조 관측에 둔다
    (ADR-133 결정 1) — 종료 시각이 반영되지 않는다. 조용히 지나가지 않게 WARNING을 남기고 False를
    돌려준다(호출자가 ``end_time_unapplied``로 센다). 오류로 끝내지 않는 것은 scope 하나의 이런
    Feature가 그 scope의 모든 notice 적재를 매번 되돌리지 않게 하려는 것이다.
    """

    writer_dataset_id, membership = await _base_writer_membership_for_feature(
        session, feature_id=feature_id, provider_dataset_id=provider_dataset_id
    )
    outcome = await _apply_provider_field_values(
        session,
        feature_id=feature_id,
        provider_dataset_id=writer_dataset_id,
        source_membership=membership,
        expected_row_revision=expected_row_revision,
        values=json.dumps(
            {"notice.valid_end_time": end_time.isoformat() if end_time is not None else None},
            ensure_ascii=False,
        ),
        geometry_wkt="{}",
    )
    if outcome.diverted:
        _LOG.warning(
            "notice 종료 시각을 base에 쓰지 못했다(feature=%s, 명의 %s) — 쓸 수 있는 명의가 그 "
            "Feature의 대표 원천이 아니라 보조 관측으로 갔다(ADR-133). 대표 원천의 dataset 활성·"
            "head를 확인한다(docs/runbooks/representative-source-base.md).",
            feature_id,
            membership.source_entity_key,
        )
        return False
    return True


# 만료 notice purge (docs/etl/notice-feature-etl.md §9) — 종료일(없으면 발표일)
# +1년 지난 notice를 retired/suppressed 전이. maintenance job에서 주기 실행(#632).
#
# T-VN-35D(ADR-086): 효력 기간을 typed 컬럼에서 읽는다. ``kind = 'notice'`` 술어도
# 따로 걸지 않는다 — ``feature_notices`` 조인 자체가 kind 필터다(kind 상수 CHECK +
# ``(feature_id, kind)`` FK). 종전에는 free-form ``detail`` 문자열을 무방비로
# CAST해서, 파싱 불가 값 한 행이면 purge job 전체가 실패했다.
_PURGE_EXPIRED_NOTICES_SQL: Final[str] = """
SELECT DISTINCT ON (f.feature_id)
    f.feature_id,
    entity.provider_dataset_id
FROM feature.features AS f
JOIN feature.feature_notices AS n
  ON n.feature_id = f.feature_id
JOIN provider_sync.source_links AS link
  ON link.feature_id = f.feature_id
 AND link.source_role = 'primary'
JOIN provider_sync.source_entities AS entity
  ON entity.source_entity_key = link.source_entity_key
JOIN provider_sync.provider_datasets AS dataset
  ON dataset.provider_dataset_id = entity.provider_dataset_id
 AND dataset.is_active
WHERE f.lifecycle_state = 'active'
  AND COALESCE(n.valid_end_time, n.valid_start_time)
      < now() - CAST(CAST(:retention AS text) AS interval)
ORDER BY f.feature_id, entity.provider_dataset_id
"""


async def purge_expired_notices(session: AsyncSession, *, retention: str = "1 year") -> int:
    """보존 기간이 지난 notice를 retired/suppressed 전이한다 (§9 보관 정책, #632).

    ``valid_end_time``(없으면 ``valid_start_time``) + ``retention`` 경과분.
    commit은 호출자 책임.
    """
    await lock_feature_curation_write(session)
    result = await session.execute(
        text(_PURGE_EXPIRED_NOTICES_SQL), {"retention": retention}
    )
    return await _retire_provider_candidates(
        session,
        result.mappings().all(),
        reason_code="provider_notice_retention_expired",
    )


# JSONB 컬럼 — raw ``text()`` 쿼리는 driver에 따라 str(asyncpg)로 돌려줄 수 있어
# (typed 컬럼이 없으면 SQLAlchemy JSON 디시리얼라이저 미작동) 명시적으로 파싱한다.
_JSONB_COLUMNS: Final[tuple[str, ...]] = ("address", "detail", "urls", "raw_refs")


async def get_feature_row(session: AsyncSession, feature_id: str) -> dict[str, Any] | None:
    """``feature.features`` 단건 조회 (raw row dict). 없으면 ``None``.

    좌표는 ``lon``/``lat`` (4326)으로 분해해서 반환. ``coord_5179_srid``로
    generated column이 5179로 채워졌는지 확인 가능 (ADR-012). JSONB 컬럼
    (``address``/``detail``/``urls``/``raw_refs``)은 dict/list로 디시리얼라이즈해서
    반환 — driver(asyncpg)가 str로 돌려줘도 일관성 보장. DTO 매핑은 상위(client)
    책임 — 본 repo는 raw row만.
    """
    import json

    result = await session.execute(text(_GET_FEATURE_SQL), {"feature_id": feature_id})
    row = result.mappings().first()
    if row is None:
        return None
    data = dict(row)
    for col in _JSONB_COLUMNS:
        value = data.get(col)
        if isinstance(value, str):
            data[col] = json.loads(value)
    return data


def _deserialize_feature_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    for col in _JSONB_COLUMNS:
        value = data.get(col)
        if isinstance(value, str):
            data[col] = json.loads(value)
    return data


async def get_feature_rows_by_ids(
    session: AsyncSession, feature_ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """여러 feature 상세 row를 한 번에 조회한다.

    ``feature_ids`` 순서는 반환 dict에서 보장하지 않는다. 호출자는 입력 순서와
    key 존재 여부를 비교해 missing 목록을 만든다. **admin/감사·내부 파이프라인용
    raw read** — retired/suppressed feature도 세 상태축과 함께 반환한다(단건
    ``get_feature_row``와 동일 정책). 공개/서비스 read는 ADR-067 projection을 쓰는
    ``get_public_feature_rows_by_ids``를 사용한다.
    """
    normalized = _normalized_filter(feature_ids)
    if normalized is None:
        return {}
    result = await session.execute(text(_GET_FEATURES_BY_IDS_SQL), {"feature_ids": normalized})
    rows = result.mappings().all()
    return {str(row["feature_id"]): _deserialize_feature_row(row) for row in rows}


async def get_public_feature_row(
    session: AsyncSession, feature_id: str
) -> dict[str, Any] | None:
    """공개 feature 단건 조회 — ADR-067 ``feature.public_features`` projection.

    공개 API 단건 상세가 사용한다. public view 밖(비공개 publication 또는
    quarantined quality, retired lifecycle) row는 존재하지 않는 것으로 취급되어
    ``None``을 반환한다 — 공개 술어는 VIEW(alembic 0096) 한 곳에만 정의되어 있고
    여기서 재구현하지 않는다(F-1 재발 방지).
    row shape은 ``get_feature_row``와 동일하다. admin/감사용 raw read는 기존
    ``get_feature_row``를 그대로 사용한다.
    """
    result = await session.execute(text(_GET_PUBLIC_FEATURE_SQL), {"feature_id": feature_id})
    row = result.mappings().first()
    if row is None:
        return None
    return _deserialize_feature_row(row)


async def get_public_feature_rows_by_ids(
    session: AsyncSession, feature_ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """여러 공개 feature 상세 row를 한 번에 조회한다 (ADR-067 projection).

    공개/service batch read가 사용한다. 반환 dict에 없는 ID는 "공개 row 없음"
    (미존재·retired·suppressed 구분 없이)이며, 상태 구분이 필요한 service batch
    item-state 계약은 T-VN-11에서 이 projection과 base 상태를 조합해 구현한다.
    row shape·순서 계약은 ``get_feature_rows_by_ids``와 동일하다.
    """
    normalized = _normalized_filter(feature_ids)
    if normalized is None:
        return {}
    result = await session.execute(
        text(_GET_PUBLIC_FEATURES_BY_IDS_SQL), {"feature_ids": normalized}
    )
    rows = result.mappings().all()
    return {str(row["feature_id"]): _deserialize_feature_row(row) for row in rows}


async def get_service_feature_batch_items(
    session: AsyncSession,
    items: Sequence[tuple[str | None, int | None]],
) -> tuple[FeatureBatchItemRow, ...]:
    """service batch 5-state item을 요청 순서대로 한 SQL snapshot에서 반환한다.

    base table은 존재/lifecycle 상태와 ``row_revision`` 판정에만 사용한다.
    ``trip_card``는 반드시 ``feature.public_features``에서만 만들며 retired,
    suppressed, missing item에는 비공개 payload를 싣지 않는다.

    ``feature_id``가 ``None``인 item은 정본 키로 풀지 못한 참조다(T-VN-39 이후
    라우터가 그것을 원문 문자열로 흘리지 않고 ``None``으로 바꾼다). ``unnest``가
    NULL 원소도 한 행으로 만들고 LEFT JOIN이 무매칭이라 그 item만 ``missing``이
    되며, 요청 순서 echo는 ``WITH ORDINALITY``가 지킨다.
    """
    if not items:
        return ()

    result = await session.execute(
        text(_SERVICE_FEATURE_BATCH_SQL),
        {
            "feature_ids": [feature_id for feature_id, _revision in items],
            "known_row_revisions": [revision for _feature_id, revision in items],
        },
    )
    batch: list[FeatureBatchItemRow] = []
    valid_states: frozenset[str] = frozenset(
        {"found", "retired", "suppressed", "missing", "unchanged"}
    )
    for raw_row in result.mappings().all():
        row = _deserialize_feature_row(raw_row)
        state = str(row["state"])
        if state not in valid_states:
            raise RuntimeError(f"unexpected feature batch state: {state}")
        revision = int(row["row_revision"]) if row["row_revision"] is not None else None
        trip_card = None
        if state == "found":
            trip_card = {
                # ``state == "found"``면 매칭된 행이 있으므로 NULL이 아니다.
                "feature_id": str(row["feature_id"]),
                "kind": str(row["kind"]),
                "name": str(row["name"]),
                "category": str(row["category"]),
                "lon": float(row["lon"]) if row["lon"] is not None else None,
                "lat": float(row["lat"]) if row["lat"] is not None else None,
                "address": row["address"],
                "marker_icon": row["marker_icon"],
                "marker_color": row["marker_color"],
            }
        feature_uuid = row.get("feature_uuid")
        # 미해석 참조(NULL)로 만들어진 missing 행은 정본 키가 없다. `str(None)`을
        # 흘리면 응답에 리터럴 `'None'`이 실린다 — 요청 순서 echo는 라우터가
        # 원문 ref로 맞추므로 여기서는 빈 값이 옳다.
        row_feature_id = row["feature_id"]
        batch.append(
            FeatureBatchItemRow(
                feature_id="" if row_feature_id is None else str(row_feature_id),
                state=cast(FeatureBatchItemState, state),
                row_revision=revision,
                trip_card=trip_card,
                feature_uuid=str(feature_uuid) if feature_uuid is not None else None,
            )
        )
    return tuple(batch)


async def public_active_notice_feature_identities(
    session: AsyncSession,
    feature_ids: Sequence[str],
) -> dict[str, str]:
    """public에서 노출 가능한 active/latest notice의 ``{feature_id: feature_uuid}``.

    notice lineage read의 dual 표면 — 같은 감산 술어를 쓰되 응답 계약대로
    ``feature_uuid`` 슬롯을 함께 반환한다. T-VN-39 재키 뒤 두 값은 같은 uuid이고
    ``feature_uuid``는 그 text 표현이다. 목록·검색·nearby와 같은
    ``_PUBLIC_ACTIVE_NOTICE_FILTER_SQL``을 공유해 종료된 notice와 같은 계보의
    구버전 feature가 ID 직접 조회로 다시 노출되지 않게 한다. 일반
    ``get_feature_row(s)``는 admin/감사용 raw read 계약을 유지한다.
    """
    normalized = _normalized_filter(feature_ids)
    if normalized is None:
        return {}
    result = await session.execute(
        text(_PUBLIC_ACTIVE_NOTICE_IDENTITIES_SQL),
        {"feature_ids": normalized},
    )
    return {str(row.feature_id): str(row.feature_uuid) for row in result}


_LIST_PRIMARY_PLACE_LOCATOR_SQL: Final[str] = """
SELECT
    se.source_entity_id,
    f.feature_id,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    f.legal_dong_code,
    f.admin_dong_code,
    f.sido_code,
    f.sigungu_code,
    f.address ->> 'admin' AS admin_address
FROM feature.features f
JOIN provider_sync.source_links sl
  ON sl.feature_id = f.feature_id AND sl.source_role = 'primary'
JOIN provider_sync.source_entities se
  ON se.source_entity_key = sl.source_entity_key
JOIN provider_sync.provider_datasets dataset
  ON dataset.provider_dataset_id = se.provider_dataset_id
WHERE f.lifecycle_state = 'active'
  AND f.quality_state = 'valid'
  AND f.kind = 'place'
  AND f.coord IS NOT NULL
  AND dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
  AND se.source_entity_type = :source_entity_type
ORDER BY f.feature_id
"""


async def list_primary_place_locator(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
) -> list[tuple[str, str, float, float, Address]]:
    """primary place feature의 ``(source_entity_id, feature_id, lon, lat, region)`` 전량 (#547).

    ``region``은 place의 지역 식별(법정동·행정동·시도·시군구 코드 + 행정동 주소)만 담은
    :class:`~kortravelmap.dto.Address`다. 가격 feature는 역지오코딩하지 않으므로(ADR-106 M5) 이미
    역지오코딩 보강을 거친 place의 코드를 이어받는다 — transport export에는 지역 코드가 없다.

    primary source가 ``(provider, dataset_key, source_entity_type)``이고 좌표가 있는
    place feature를 ``source_entity_id``(provider 파생 자연키)와 함께 반환한다. 좌표가
    없는 row나 미존재 매핑은 제외된다.

    호출자(Dagster 휴게소 유가 asset)는 이 목록으로 휴게소명·노선·방향 자연키 →
    (place feature_id, 좌표) locator를 구성해, lon/lat가 없는 유가 record가 place
    좌표·``parent_feature_id``를 상속하게 한다 — geocoding 계층을 거치지 않고
    이미 적재된 place feature를 좌표 출처로 쓴다(레이어 규칙 준수).
    """
    rows = (
        await session.execute(
            text(_LIST_PRIMARY_PLACE_LOCATOR_SQL),
            {
                "provider": provider,
                "dataset_key": dataset_key,
                "source_entity_type": source_entity_type,
            },
        )
    ).all()

    return [
        (
            str(row.source_entity_id),
            str(row.feature_id),
            float(row.lon),
            float(row.lat),
            _locator_region(row),
        )
        for row in rows
    ]


def _locator_region(row: Any) -> Address:
    """place 행의 지역 코드 → ``Address``. 검증에 걸리는 행은 빈 주소로 두고 로그만 남긴다.

    코드 칼럼은 검증 없는 text다 — 관리자 ``manual_override``가 일부 코드만 넣거나 오타를 내면
    ``Address``가 ``ValidationError``를 낸다. 그 한 행 때문에 locator 전체가 실패하면 모든 가격
    run이 실패하고, override가 provider 보정을 가리므로 저절로 낫지도 않는다.
    """
    try:
        return Address(
            admin=row.admin_address,
            bjd_code=row.legal_dong_code,
            admin_dong_code=row.admin_dong_code,
            sido_code=row.sido_code,
            sigungu_code=row.sigungu_code,
        )
    except ValidationError:
        _LOG.warning(
            "place locator: feature_id=%s의 지역 코드가 Address 검증에 걸려 빈 주소로 둔다",
            row.feature_id,
        )
        return Address()


# T-VN-35(ADR-086): 전화번호 정본은 ``feature_places.phones``(text[])다.
# ``feature_places`` 조인이 곧 ``kind = 'place'`` 필터이며, "번호 없음"은
# jsonb 배열 길이가 아니라 배열 기수로 판정한다.
_FIND_PLACE_NO_PHONE_SQL: Final[str] = """
-- T-VN-39: `PhoneEnrichmentCandidate.feature_id`는 text 계약이고, 이 함수의
-- docstring이 그 값을 `apply_place_phone_enrichment`에 **그대로** 넘기라고
-- 지시한다. 드라이버가 주는 `uuid.UUID`를 흘리면 그 다음 단계가 깨진다.
SELECT CAST(f.feature_id AS text) AS feature_id, f.name, f.address,
       se.source_entity_id
FROM feature.features f
JOIN feature.feature_places p
  ON p.feature_id = f.feature_id
JOIN provider_sync.source_links sl
  ON sl.feature_id = f.feature_id AND sl.source_role = 'primary'
JOIN provider_sync.source_entities se
  ON se.source_entity_key = sl.source_entity_key
JOIN provider_sync.provider_datasets dataset
  ON dataset.provider_dataset_id = se.provider_dataset_id
WHERE f.lifecycle_state = 'active'
  AND f.quality_state = 'valid'
  AND dataset.provider = :provider
  AND dataset.dataset_key = :dataset_key
  AND se.source_entity_type = :source_entity_type
  AND cardinality(p.phones) = 0
ORDER BY f.feature_id
LIMIT :limit
"""

_LOCK_FEATURE_PHONE_OVERRIDE_SQL: Final[str] = """
SELECT row_revision
FROM feature.features
WHERE feature_id = :feature_id
  AND kind = 'place'
FOR UPDATE
"""

_AUTHOR_PHONE_OVERRIDE_SQL: Final[str] = """
CALL feature.author_feature_field_overrides(
    CAST(:feature_id AS uuid), CAST(:expected_row_revision AS bigint),
    CAST(:principal AS text), 'phone_enrichment', CAST(:command_id AS bigint),
    CAST(:values AS jsonb), '{}'::jsonb, NULL, NULL, NULL, NULL
)
"""


async def find_place_features_without_phone(
    session: AsyncSession,
    *,
    provider: str,
    dataset_key: str,
    source_entity_type: str,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """전화번호 없는 place feature 후보 list (phone enrichment 대상, 읽기 전용).

    primary source가 ``(provider, dataset_key, source_entity_type)``인 place 중
    ``feature_places.phones``가 빈 배열인 feature를 반환한다(`feature_id`/`name`/
    `address`/`source_entity_id`). 외부 phone lookup(kakao/naver/google)은 호출자
    책임(ADR-006).
    """
    import json

    rows = (
        (
            await session.execute(
                text(_FIND_PLACE_NO_PHONE_SQL),
                {
                    "provider": provider,
                    "dataset_key": dataset_key,
                    "source_entity_type": source_entity_type,
                    "limit": limit,
                },
            )
        )
        .mappings()
        .all()
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        data = dict(row)
        addr = data.get("address")
        if isinstance(addr, str):
            data["address"] = json.loads(addr)
        out.append(data)
    return out


async def set_feature_phones(session: AsyncSession, feature_id: str, phones: list[str]) -> bool:
    """phone enrichment의 최종 배열을 system field override로 author한다.

    ``place.phones``를 직접 UPDATE하지 않는다. provider refresh가 새 base를 기록해도
    enrichment receipt가 author한 effective 값은 유지되고, 그 명령·actor·reason은
    domain-command ledger와 override provenance에서 모두 추적된다.
    """
    # 공유 writer의 source/link→Feature 순서와 교차하기 전에 protocol EX를 잡는다.
    # 434 DC-1에서도 단건 regime 진입으로 바꾸지 않는다 — 유일한 호출자(전화 enrichment)가
    # 같은 transaction에서 source record/link를 쓰며 그 쓰기는 적재 fence를 잡는다. fence를
    # 여기서 먼저 잡지 않으면 Feature 행 잠금 뒤에 P EX를 기다리는 역순이 된다.
    await lock_feature_curation_write(session)
    locked = (
        await session.execute(
            text(_LOCK_FEATURE_PHONE_OVERRIDE_SQL), {"feature_id": feature_id}
        )
    ).one_or_none()
    if locked is None:
        return False

    principal = "system:phone-enrichment"
    operation = "admin.feature.override.author"
    command_key = str(uuid.uuid4())
    values = {"place.phones": phones}
    await lock_domain_command(
        session,
        actor=principal,
        operation=operation,
        idempotency_key=command_key,
    )
    claim = await create_domain_command_claim(
        session,
        actor=principal,
        operation=operation,
        idempotency_key=command_key,
        request_fingerprint=canonical_domain_command_fingerprint(
            {
                "feature_id": feature_id,
                "values": values,
                "reason_code": "phone_enrichment",
            }
        ),
    )
    result = (
        await session.execute(
            text(_AUTHOR_PHONE_OVERRIDE_SQL),
            {
                "feature_id": feature_id,
                "expected_row_revision": int(locked.row_revision),
                "principal": principal,
                "command_id": claim.command_id,
                "values": json.dumps(values, ensure_ascii=False),
            },
        )
    ).mappings().one()
    if str(result["o_feature_id"]) != feature_id:
        raise RuntimeError("phone enrichment override returned a different Feature")
    await create_domain_command_record(
        session,
        command_id=claim.command_id,
        response_status=200,
        response_body={
            "feature_id": feature_id,
            "row_revision": int(result["o_row_revision"]),
            "overridden_fields": ["place.phones"],
        },
        response_headers={},
    )
    return True


async def features_in_bbox(
    session: AsyncSession,
    *,
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    kinds: list[str] | None = None,
    categories: Sequence[str] | None = None,
    providers: Sequence[str] | None = None,
    limit: int = 1000,
    cursor: str | None = None,
    include_geometry: bool = False,
    price_stale_hide_days: int | None = DEFAULT_PRICE_STALE_HIDE_DAYS,
    attributes: Sequence[str] | None = None,
    feature_match: FeatureMatch | None = None,
) -> list[dict[str, Any]]:
    """bbox 안의 feature 경량 표현 list (지도/목록용). 좌표는 ``lon``/``lat`` (4326).

    ADR-012 — 입력 bbox는 4326, 좁은 표 ``feature_cluster_points``의 ``coord`` GIST 인덱스
    (``idx_feature_cluster_points_coord_gist``)를 사용하는 ``&&`` 연산. 공개 여부는 ADR-067
    ``feature.public_features`` projection(active lifecycle + published publication + valid
    quality)이 결정한다. ``kinds``가 ``None``이면 전체 kind. DTO 매핑은 상위(client)
    책임 — 본 repo는 raw row만.

    **``include_geometry``는 직렬화(serialization)만 제어한다** (F-8 / ADR-073 D-9-3):
    후보 술어는 두 변형이 **동일**하다 — point ``coord``가 bbox에 들거나 route/area
    ``geom``이 bbox와 exact ``ST_Intersects``하면 후보다(``include_geometry`` 무관).
    ``include_geometry=true``이면 그 후보 중 route/area의 GeoJSON geometry + 면적을
    응답 payload에 **추가로 직렬화**할 뿐, 반환되는 feature id 집합(membership)은
    바꾸지 않는다. ``providers``가 주어지면 primary source
    provider 기준(``source_role = 'primary'``)으로 추가 필터한다
    — ``None``이면 술어가 단락(short-circuit)돼 인덱스 기반 bbox 조회에 영향이 없다.
    ``price_stale_hide_days``보다 오래된 price 관측은 ``price_summary``에서 제외한다
    (로테이션 주기 밖 옛 가격이 현재가 마커로 보이지 않게, ``None``이면 끔).
    ``attributes``는 장소 속성 코드 AND 필터다(ADR-121). 행마다 공개 속성 코드
    ``attribute_codes``를 싣는다. ``feature_match``는 선택자 ``match``(OR)·``exclude``(우선)
    필터다(ADR-134) — cluster rollup과 같은 조각이다. ``GET /features`` 목록은 넘기지 않는다.
    """
    attribute_codes = _normalized_attributes(attributes)
    if attribute_codes is not None:
        sql = _FEATURES_IN_BBOX_BY_ATTRIBUTE_SQL[include_geometry]
    else:
        sql = _FEATURES_IN_BBOX_WITH_GEOMETRY_SQL if include_geometry else _FEATURES_IN_BBOX_SQL
    return await _bbox_rows(
        session,
        sql,
        {
            "min_lon": min_lon,
            "min_lat": min_lat,
            "max_lon": max_lon,
            "max_lat": max_lat,
            "kinds": kinds,
            "categories": _normalized_filter(categories),
            "providers": _normalized_filter(providers),
            "limit": limit,
            "cursor_feature_id": _bbox_cursor_feature_id(cursor),
            "price_stale_hide_days": price_stale_hide_days,
            "attributes": attribute_codes,
            **feature_match_binds(feature_match),
            **bbox_arm_binds(kinds, feature_match),
        },
        plan_sql=_BBOX_CUSTOM_PLAN_ON_SQL,
    )


_FEATURES_CONTAINED_IN_AREA_SQL: Final[str] = f"""
WITH area_feature AS (
    SELECT feature_id, geom
    FROM feature.public_features
    WHERE feature_id = :feature_id
      AND kind = 'area'
      AND geom IS NOT NULL
)
SELECT
    f.feature_id,
    CAST(f.feature_uuid AS text) AS feature_uuid,
    f.kind,
    f.name,
    f.category,
    x_extension.ST_X(f.coord) AS lon,
    x_extension.ST_Y(f.coord) AS lat,
    f.marker_icon,
    f.marker_color,
    {place_attribute_codes_sql("f")} AS attribute_codes
FROM area_feature AS a
JOIN feature.public_features AS f
  ON f.feature_id <> a.feature_id
 AND f.coord IS NOT NULL
 AND a.geom OPERATOR(x_extension.&&) f.coord
 AND x_extension.ST_Covers(a.geom, f.coord)
WHERE (CAST(:kinds AS text[]) IS NULL OR f.kind = ANY(CAST(:kinds AS text[])))
{_PUBLIC_ACTIVE_NOTICE_FILTER_SQL}
ORDER BY f.kind ASC, f.name ASC, f.feature_id ASC
LIMIT :limit
"""


async def features_contained_in_area(
    session: AsyncSession,
    *,
    feature_id: str,
    kinds: Sequence[str] | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """area feature polygon이 포함하는 point feature 목록.

    ADR-012/성능 원칙에 맞춰 area ``geom``과 point ``coord``를 둘 다 4326
    geometry로 비교하고, ``geom && coord`` bbox prefilter 뒤 ``ST_Covers``를
    적용한다. ``ST_Transform``을 공간 술어에 넣지 않는다.
    """
    rows = (
        (
            await session.execute(
                text(_FEATURES_CONTAINED_IN_AREA_SQL),
                {
                    "feature_id": feature_id,
                    "kinds": _normalized_filter(kinds),
                    "limit": limit,
                },
            )
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


CONTAINING_AREAS_MAX_LIMIT: Final[int] = 50
"""한 점을 덮는 공개 area 조회의 상한. 실측 최대 중첩은 한 자릿수다(국립공원 ⊃ 명승·천연기념물)."""

#: 점을 **덮는**(경계 포함, ``ST_Covers``) 공개 area. 공간 술어는 subtype 표
#: ``feature.feature_areas``의 부분 GiST(``idx_feature_areas_geom_gist``, ``WHERE public_ready``)를
#: 타도록 ``public_ready``·``&&``를 명시한다 — 조립 projection의 ``geom``은 인덱스가 없는 산출
#: 컬럼이다(:func:`bbox_hit_predicate_sql` docstring). 입력 점은 4326 그대로이고 술어에
#: ``ST_Transform``이 없다(ADR-012). ``public_features`` 조인이 3축 공개 membership의 최종 fence다.
#: 정렬은 작은 면 먼저(가장 구체적인 구역) — 측지 면적은 이미 걸러진 몇 행에서만 계산한다. 저장
#: ``area_square_meters``(provider 공시 면적일 수 있다)와 섞지 않아 정렬 기준이 한 가지다.
_AREAS_CONTAINING_POINT_SQL: Final[str] = """
WITH probe AS (
    SELECT x_extension.ST_SetSRID(
        x_extension.ST_MakePoint(
            CAST(:lon AS double precision), CAST(:lat AS double precision)
        ),
        4326
    ) AS pt
)
SELECT
    f.feature_id,
    CAST(f.feature_uuid AS text) AS feature_uuid,
    f.name,
    f.category,
    a.area_kind,
    a.boundary_source,
    f.marker_icon,
    f.marker_color,
    x_extension.ST_Area(CAST(a.geom AS x_extension.geography)) AS area_square_meters
FROM probe
JOIN feature.feature_areas AS a
  ON a.public_ready
 AND a.geom OPERATOR(x_extension.&&) probe.pt
 AND x_extension.ST_Covers(a.geom, probe.pt)
JOIN feature.public_features AS f
  ON f.feature_id = a.feature_id
WHERE (CAST(:area_kinds AS text[]) IS NULL OR a.area_kind = ANY(CAST(:area_kinds AS text[])))
  AND (CAST(:exclude_feature_id AS uuid) IS NULL
       OR a.feature_id <> CAST(:exclude_feature_id AS uuid))
ORDER BY area_square_meters ASC, f.feature_id ASC
LIMIT :limit
"""


async def areas_containing_point(
    session: AsyncSession,
    *,
    lon: float,
    lat: float,
    area_kinds: Sequence[str] | None = None,
    exclude_feature_id: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """WGS84 점을 덮는 공개 area 목록 — ``contained-features``의 역방향.

    ``ST_Covers``라 경계 위의 점도 "안"이다. ``exclude_feature_id``는 area 자신의 대표점으로
    물을 때 자기 자신을 뺀다. ``limit``은 1..:data:`CONTAINING_AREAS_MAX_LIMIT`.
    """
    if not 1 <= limit <= CONTAINING_AREAS_MAX_LIMIT:
        raise ValueError(f"limit must be 1..{CONTAINING_AREAS_MAX_LIMIT}")
    rows = (
        (
            await session.execute(
                text(_AREAS_CONTAINING_POINT_SQL),
                {
                    "lon": lon,
                    "lat": lat,
                    "area_kinds": _normalized_filter(area_kinds),
                    "exclude_feature_id": exclude_feature_id,
                    "limit": limit,
                },
            )
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


#: transport 역 키(``transport_ref.lines[].identity_key``)로 찾는 공개 역. 키마다
#: ``idx_feature_places_transport_lines``(485)로 그 노선을 가진 장소만 읽는다. ``@>``는 배열 안의
#: 객체만 맞춘다. 모양이 다른 행은 걸리지 않는다.
_RAIL_STATIONS_BY_IDENTITY_KEY_SQL: Final[str] = """
-- 요청한 노선 키의 역만 공개 뷰에서 묶어 읽는다. 통계를 갱신하기 전에도
-- 노선별로 보강 분류를 전체 역에 반복 평가하지 않는다.
WITH station_keys AS MATERIALIZED (
    SELECT wanted.identity_key, p.feature_id
    FROM unnest(CAST(:identity_keys AS text[])) AS wanted(identity_key)
    JOIN feature.feature_places AS p
      ON p.facility_info #> '{transport_ref,lines}'
         @> jsonb_build_array(jsonb_build_object('identity_key', wanted.identity_key))
     AND p.facility_info #> '{transport_ref,lines}' IS NOT NULL
), visible AS MATERIALIZED (
    SELECT feature_id, feature_uuid, name, coord, category
    FROM feature.public_features
    WHERE feature_id = ANY(ARRAY(SELECT feature_id FROM station_keys)) AND kind = 'place'
)
SELECT DISTINCT ON (candidate.identity_key)
    candidate.identity_key,
    f.feature_id,
    CAST(f.feature_uuid AS text) AS feature_uuid,
    f.name,
    x_extension.ST_X(f.coord) AS lon, x_extension.ST_Y(f.coord) AS lat
FROM station_keys AS candidate
JOIN visible AS f ON f.feature_id = candidate.feature_id
WHERE f.category IN ('06030200', '06030300')
ORDER BY candidate.identity_key, f.feature_id
"""


async def rail_stations_by_identity_key(
    session: AsyncSession, *, identity_keys: Sequence[str]
) -> list[dict[str, Any]]:
    """transport 역 키마다 그 역의 공개 장소. 공개 장소가 없는 키는 결과에 없다."""
    rows = await session.execute(
        text(_RAIL_STATIONS_BY_IDENTITY_KEY_SQL),
        {"identity_keys": list(identity_keys)},
    )
    return [dict(row) for row in rows.mappings()]


def _bbox_cursor_feature_id(cursor: str | None) -> str | None:
    if cursor is None:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError("invalid feature bbox cursor") from exc
    if not isinstance(payload, dict) or payload.get("kind") != "features_bbox":
        raise ValueError("invalid feature bbox cursor")
    feature_id = payload.get("feature_id")
    if not isinstance(feature_id, str) or not feature_id:
        raise ValueError("invalid feature bbox cursor")
    return feature_id


def encode_bbox_cursor(feature_id: str) -> str:
    """Return opaque cursor for ``features_in_bbox`` keyset pagination."""

    raw = json.dumps(
        {"kind": "features_bbox", "feature_id": feature_id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


_SEARCH_CURSOR_KIND: Final[str] = "feature_search"
#: v3: 별칭의 공백 정규화로 순위 의미가 달라져 이전 cursor를 재사용하지 않는다.
#: v4: 이름 일치를 분류 그룹 앞으로 옮겨(ADR-120) ``rank`` 값의 뜻이 바뀌었다.
#: v5: 지역 검색(#1459 §7)이 순위 맨 앞 자리(지역 일치)를 더해 ``rank`` 값의 뜻이 바뀌었다.
#: v6: 분류 낱말 나머지의 tail 일치 제거·낱말 덮기(2026-11-11)로 지역 검색 ``rank``가 바뀌었다.
#: v7: 실효 검색 그룹(이름 끝말)·중복 접기(2026-11-11)로 ``rank``와 보이는 행 집합이 바뀌었다.
#: v8: 검색 인지도(P6)가 순위 마지막 자리로 들어와 ``rank`` 값의 자리 배치가 바뀌었다.
#: v9: 접기 대표가 무리의 가장 좋은 자리를 물려받아 보이는 행의 ``rank``가 바뀌었다(2026-11-12).
#: v10: 분류 의도 검색(검색어 전체가 분류 낱말)이 분류 그룹·목적지 일치 자리를 바꿨다(2026-12-12).
_SEARCH_CURSOR_VERSION: Final[int] = 10
_SEARCH_CURSOR_MAX_LENGTH: Final[int] = 2048
_SEARCH_CURSOR_DOMAIN: Final[bytes] = b"kor-travel-map:feature-search-cursor:v1\0"


@dataclass(frozen=True)
class _FeatureSearchContract:
    q: str | None
    bbox: tuple[float, float, float, float] | None
    kinds: tuple[str, ...] | None
    categories: tuple[str, ...] | None
    page_size: int
    include_total: bool
    attributes: tuple[str, ...] | None = None

    @property
    def q_enabled(self) -> bool:
        return self.q is not None

    @property
    def sort(self) -> str:
        return (
            "rank_asc_score_desc_feature_id_asc" if self.q_enabled else "feature_id_asc"
        )

    @property
    def fingerprint(self) -> str:
        query: dict[str, Any] = {
            "q": self.q,
            "bbox": self.bbox,
            "kinds": self.kinds,
            "categories": self.categories,
            "sort": self.sort,
            "page_size": self.page_size,
            "include_total": self.include_total,
        }
        # 장소 속성 필터(ADR-121)는 있을 때만 넣는다 — 필터 없는 진행 중 cursor의
        # fingerprint가 그대로라 version을 올리지 않아도 된다.
        if self.attributes:
            query["attributes"] = self.attributes
        canonical = json.dumps(
            query,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()


def _normalize_search_filter(values: Sequence[str] | None) -> tuple[str, ...] | None:
    if values is None:
        return None
    normalized = sorted({str(value).strip() for value in values if str(value).strip()})
    return tuple(normalized) or None


def _feature_search_contract(
    *,
    q: str | None,
    bbox: tuple[float, float, float, float] | None,
    kinds: Sequence[str] | None,
    categories: Sequence[str] | None,
    page_size: int,
    include_total: bool,
    attributes: Sequence[str] | None = None,
) -> _FeatureSearchContract:
    normalized_q = q.strip() if q is not None else None
    if normalized_q == "":
        normalized_q = None
    if page_size <= 0:
        raise ValueError("page_size must be greater than 0")

    normalized_bbox: tuple[float, float, float, float] | None = None
    if bbox is not None:
        if len(bbox) != 4:
            raise ValueError("invalid bbox")
        normalized_bbox = (
            float(bbox[0]),
            float(bbox[1]),
            float(bbox[2]),
            float(bbox[3]),
        )
        if not all(math.isfinite(value) for value in normalized_bbox):
            raise ValueError("invalid bbox")
        min_lon, min_lat, max_lon, max_lat = normalized_bbox
        if (
            min_lon < -180
            or max_lon > 180
            or min_lat < -90
            or max_lat > 90
            or min_lon > max_lon
            or min_lat > max_lat
        ):
            raise ValueError("invalid bbox")
        normalized_bbox = (
            0.0 if min_lon == 0.0 else min_lon,
            0.0 if min_lat == 0.0 else min_lat,
            0.0 if max_lon == 0.0 else max_lon,
            0.0 if max_lat == 0.0 else max_lat,
        )
    if normalized_q is None and normalized_bbox is None:
        raise ValueError("q 또는 bbox 중 하나는 필요합니다")

    return _FeatureSearchContract(
        q=normalized_q,
        bbox=normalized_bbox,
        kinds=_normalize_search_filter(kinds),
        categories=_normalize_search_filter(categories),
        page_size=min(page_size, 200),
        include_total=include_total,
        attributes=_normalize_search_filter(attributes),
    )


def _search_cursor_signing_key(signing_key: bytes) -> bytes:
    if not isinstance(signing_key, bytes) or len(signing_key) < 32:
        raise ValueError("feature search cursor signing key must be at least 32 bytes")
    return signing_key


def _cursor_b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _cursor_b64decode(segment: str) -> bytes:
    if not segment or "=" in segment:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    try:
        decoded = base64.b64decode(
            segment + "=" * (-len(segment) % 4),
            altchars=b"-_",
            validate=True,
        )
    except (ValueError, binascii.Error) as exc:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor") from exc
    if _cursor_b64encode(decoded) != segment:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    return decoded


def _sign_search_cursor_payload(payload_segment: str, *, signing_key: bytes) -> bytes:
    return hmac.new(
        _search_cursor_signing_key(signing_key),
        _SEARCH_CURSOR_DOMAIN + payload_segment.encode("ascii"),
        hashlib.sha256,
    ).digest()


def _encode_search_cursor_payload(payload: Mapping[str, Any], *, signing_key: bytes) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8")
    payload_segment = _cursor_b64encode(raw)
    signature = _sign_search_cursor_payload(payload_segment, signing_key=signing_key)
    return f"{payload_segment}.{_cursor_b64encode(signature)}"


def _search_cursor_payload(
    cursor: str | None,
    *,
    contract: _FeatureSearchContract,
    signing_key: bytes,
) -> dict[str, Any]:
    _search_cursor_signing_key(signing_key)
    if cursor is None:
        return {}
    if len(cursor) > _SEARCH_CURSOR_MAX_LENGTH or cursor.count(".") != 1:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    payload_segment, signature_segment = cursor.split(".", 1)
    raw_payload = _cursor_b64decode(payload_segment)
    actual_signature = _cursor_b64decode(signature_segment)
    if len(actual_signature) != hashlib.sha256().digest_size:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    expected_signature = _sign_search_cursor_payload(
        payload_segment,
        signing_key=signing_key,
    )
    if not hmac.compare_digest(actual_signature, expected_signature):
        raise FeatureSearchCursorTamperedError("feature search cursor signature mismatch")
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor") from exc
    if not isinstance(payload, dict) or set(payload) != {"v", "kind", "query", "keyset"}:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    try:
        canonical_payload = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor") from exc
    if raw_payload != canonical_payload:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    if type(payload["v"]) is not int:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    if payload["v"] != _SEARCH_CURSOR_VERSION:
        raise FeatureSearchCursorVersionUnsupportedError(
            "unsupported feature search cursor version"
        )
    if not isinstance(payload["kind"], str) or payload["kind"] != _SEARCH_CURSOR_KIND:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    query_fingerprint = payload["query"]
    if (
        not isinstance(query_fingerprint, str)
        or len(query_fingerprint) != 64
        or any(character not in "0123456789abcdef" for character in query_fingerprint)
    ):
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    if query_fingerprint != contract.fingerprint:
        raise FeatureSearchCursorQueryMismatchError(
            "feature search cursor does not match the current query"
        )
    if not isinstance(payload["keyset"], dict):
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    return payload


def _search_cursor_params(
    cursor: str | None,
    *,
    contract: _FeatureSearchContract,
    signing_key: bytes,
) -> dict[str, Any]:
    payload = _search_cursor_payload(
        cursor,
        contract=contract,
        signing_key=signing_key,
    )
    params: dict[str, Any] = {
        "cursor_rank": None,
        "cursor_score": None,
        "cursor_feature_id": None,
    }
    if not payload:
        return params
    keyset = payload["keyset"]
    expected_keys = (
        {"feature_id", "rank", "score"} if contract.q_enabled else {"feature_id"}
    )
    if set(keyset) != expected_keys:
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    feature_id = keyset["feature_id"]
    if (
        not isinstance(feature_id, str)
        or not feature_id
        or feature_id != feature_id.strip()
    ):
        raise FeatureSearchCursorInvalidError("invalid feature search cursor")
    params["cursor_feature_id"] = feature_id
    if contract.q_enabled:
        try:
            score = keyset["score"]
            if not isinstance(score, str) or not math.isfinite(float(score)):
                raise ValueError("score must be a finite string")
            params["cursor_score"] = score
        except (KeyError, TypeError, ValueError) as exc:
            raise FeatureSearchCursorInvalidError("invalid feature search cursor") from exc
        rank = keyset["rank"]
        # bool은 int의 하위형이라 따로 막는다. 순위는 0 이상 ``_SEARCH_RANK_MAX`` 이하의 정수다.
        if type(rank) is not int or not 0 <= rank <= _SEARCH_RANK_MAX:
            raise FeatureSearchCursorInvalidError("invalid feature search cursor")
        params["cursor_rank"] = rank
    return params


def _encode_search_cursor(
    item: FeatureSearchRow,
    *,
    contract: _FeatureSearchContract,
    signing_key: bytes,
) -> str:
    keyset: dict[str, Any] = {"feature_id": item.feature_id}
    if contract.q_enabled:
        score = item.score_cursor if item.score_cursor is not None else str(item.score)
        if not math.isfinite(float(score)):
            raise ValueError("feature search score cursor must be finite")
        if item.rank is None:
            raise ValueError("feature search rank cursor is required for q search")
        keyset["score"] = score
        keyset["rank"] = item.rank
    payload: dict[str, Any] = {
        "v": _SEARCH_CURSOR_VERSION,
        "kind": _SEARCH_CURSOR_KIND,
        "query": contract.fingerprint,
        "keyset": keyset,
    }
    return _encode_search_cursor_payload(payload, signing_key=signing_key)


def _search_row(row: Any) -> FeatureSearchRow:
    lon = row["lon"]
    lat = row["lat"]
    score = row["score"]
    score_cursor = row.get("score_cursor")
    feature_uuid = row.get("feature_uuid")
    search_rank = row.get("search_rank")
    return FeatureSearchRow(
        feature_id=str(row["feature_id"]),
        kind=str(row["kind"]),
        name=str(row["name"]),
        category=str(row["category"]),
        lon=float(lon) if lon is not None else None,
        lat=float(lat) if lat is not None else None,
        marker_icon=row["marker_icon"],
        marker_color=row["marker_color"],
        score=float(score) if score is not None else None,
        score_cursor=str(score_cursor) if score_cursor is not None else None,
        feature_uuid=str(feature_uuid) if feature_uuid is not None else None,
        rank=int(search_rank) if search_rank is not None else None,
        attribute_codes=_attribute_codes(row),
    )


def _attribute_codes(row: Any) -> tuple[str, ...]:
    """SQL ``attribute_codes``(text[]) 열 → 정렬된 tuple. 열이 없거나 NULL이면 빈 tuple."""
    codes = row.get("attribute_codes")
    if not codes:
        return ()
    return tuple(sorted(str(code) for code in codes))


def search_alias_key(q: str) -> str:
    """검색어 정규화 — NFC, ``SEARCH_WHITESPACE_CODEPOINTS`` 제거, 소문자, 마지막에 다시 NFC.

    ``feature.feature_search_aliases.alias``의 형식(migration 436 CHECK)이자 순위의 "이름이
    검색어를 품는가/같은가" 비교 키다. 이름 쪽은 ``_search_compact_sql``이 같은 순서·같은
    공백 집합으로 만든다.
    """
    normalized = unicodedata.normalize("NFC", q)
    compact = "".join(ch for ch in normalized if ch not in _SEARCH_WHITESPACE)
    # 공백이 갈라 둔 자모("ᄀ ᅡ")·대문자+결합 부호("J\u030c")는 지우고 소문자로 바꾼 뒤에야 한
    # 글자로 합쳐진다 — 그래서 마지막에 NFC. 436 별칭 CHECK(``IS NFC NORMALIZED``)와 맞물린다.
    return unicodedata.normalize("NFC", compact.lower())


_SEARCH_ALIAS_LOOKUP_SQL: Final[str] = """
SELECT canonical_name
FROM feature.feature_search_aliases
WHERE alias = CAST(:alias_key AS text)
"""


async def _resolve_search_region(session: AsyncSession, q: str) -> RegionSearch | None:
    """검색어의 지역 토큰을 공개 Feature 표본으로 해석한다(#1459 §7). 낱말이 하나면 조회 없음."""
    if len(search_query_tokens(q)) < 2:
        return None
    rows = (await session.execute(text(_SEARCH_REGION_ENTRIES_SQL))).mappings().all()
    entries = [
        SearchRegionEntry(
            sigungu_code=str(row["sigungu_code"]),
            sido_name=row["sido_name"],
            sigungu_name=row["sigungu_name"],
        )
        for row in rows
    ]
    return split_region_query(q, build_region_token_index(entries))


#: 이 길이 미만의 나머지 검색어는 trigram이 거르지 못한다 — ``_feature_search_score_cte_sql``.
_SEARCH_REGION_TRIGRAM_MIN_CHARS: Final[int] = 3


#: 낱말 덮기에 쓰는 낱말의 최소 길이 — 한 글자("부산 국밥 1"의 "1")는 거의 모든 이름이 품는다.
_SEARCH_REGION_TOKEN_MIN_CHARS: Final[int] = 2


def _trigram_chars(value: str) -> int:
    """pg_trgm이 trigram을 만드는 글자(문자·숫자) 수 — 구두점만인 낱말("...")은 0이다."""
    return sum(1 for ch in value if ch.isalnum())


def _search_region_tokens(region: RegionSearch) -> tuple[str, ...]:
    """나머지 검색어의 낱말 비교 키(``search_alias_key``) — 두 글자 미만 낱말을 뺀 순서대로."""
    return tuple(
        key
        for key in (search_alias_key(token) for token in search_query_tokens(region.remainder))
        if len(key) >= _SEARCH_REGION_TOKEN_MIN_CHARS
    )


def _search_region_token_anchor(tokens: Sequence[str]) -> str | None:
    """GIN이 받을 닻 낱말 — 문자·숫자가 가장 많은 낱말(3글자 이상일 때만, 아니면 ``None``)."""
    if not tokens:
        return None
    anchor = max(tokens, key=_trigram_chars)
    return anchor if _trigram_chars(anchor) >= _SEARCH_REGION_TRIGRAM_MIN_CHARS else None


@dataclass(frozen=True, slots=True)
class _SearchRegionArms:
    """지역 검색의 후보 팔 — 이름 팔 모양, 분류 팔 여부, 낱말 덮기 팔 모양."""

    name_mode: _SearchRegionName
    categories: bool
    token_mode: _SearchRegionTokens = None


async def _search_region_arms(session: AsyncSession, region: RegionSearch) -> _SearchRegionArms:
    """지역이 넓으면(``_SEARCH_REGION_SCAN_MAX_ROWS`` 초과) 지역을 훑는 팔을 뺀다.

    3글자 이상 나머지의 이름 팔은 trigram GIN이 받으므로 넓어도 둔다(``ilike``). 낱말 덮기 팔은
    나머지가 두 낱말(두 글자 이상) 이상일 때만 둔다 — 문자·숫자 3글자 이상 낱말이 있으면 그 낱말을
    GIN 닻으로(``anchor``), 없으면 좁은 지역에서만 지역 색인으로 훑는다(``scan``). 구두점만인
    나머지("...")는 trigram이 없어 GIN이 색인 전체를 읽으므로 짧은 나머지로 본다.
    """
    region_rows = (
        await session.execute(
            text(_SEARCH_REGION_ROW_COUNT_SQL),
            {"region_codes": list(region.sigungu_codes)},
        )
    ).scalar_one()
    narrow = int(region_rows) <= _SEARCH_REGION_SCAN_MAX_ROWS
    long_remainder = (
        _trigram_chars(search_alias_key(region.remainder)) >= _SEARCH_REGION_TRIGRAM_MIN_CHARS
    )
    name_mode: _SearchRegionName = (
        "ilike" if long_remainder else ("strpos" if narrow else None)
    )
    tokens = _search_region_tokens(region)
    token_mode: _SearchRegionTokens = None
    if len(tokens) >= 2:
        if _search_region_token_anchor(tokens) is not None:
            token_mode = "anchor"
        elif narrow:
            token_mode = "scan"
    return _SearchRegionArms(
        name_mode=name_mode,
        categories=narrow and bool(region.category_codes),
        token_mode=token_mode,
    )


def _search_score_sql(
    region: RegionSearch | None, arms: _SearchRegionArms | None = None
) -> tuple[str, str]:
    """(본 질의, 개수 질의) — 지역 검색이면 지역 팔이 있는 변형, 분류 팔은 ``arms``대로."""
    if region is None or arms is None:
        return _FEATURE_SEARCH_BY_SCORE_SQL, _FEATURE_SEARCH_SCORE_COUNT_SQL
    return _FEATURE_SEARCH_REGION_SQL[(arms.name_mode, arms.categories, arms.token_mode)]


def _like_contains_pattern(value: str) -> str:
    """``ILIKE``의 "품는다" 패턴 — 기본 escape 문자(역슬래시)로 역슬래시·``%``·``_``를 막는다."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _search_region_params(
    region: RegionSearch | None, arms: _SearchRegionArms | None = None
) -> dict[str, Any]:
    """지역 검색 SQL의 bind 값. 지역 검색이 아니면 빈 dict(종전 SQL은 이 이름을 쓰지 않는다)."""
    if region is None or arms is None:
        return {}
    rem_compact = search_alias_key(region.remainder)
    params: dict[str, Any] = {
        "region_codes": list(region.sigungu_codes),
        "rem_compact": rem_compact,
        # 나머지가 분류 낱말이면 tail 이름 일치를 끈다(``_feature_search_score_cte``). 분류 낱말은
        # 분류 이름의 앞부분 일치다("캠핑" → 캠핑장, "한옥" → 한옥체험업 — ``core.search_region``).
        "rem_is_category": bool(region.category_codes),
    }
    if arms.name_mode == "ilike":
        params["rem_like"] = _like_contains_pattern(rem_compact)
    params["rem_categories"] = list(region.category_codes)
    # 낱말 덮기(지역 일치·품음 판정): 두 낱말 이상일 때만 배열, 아니면 NULL — 후보 팔 유무와
    # 무관하게 같은 값이다(넓은 지역에서 팔을 빼도 trigram 후보의 자리는 같다).
    tokens = _search_region_tokens(region)
    params["rem_token_likes"] = (
        [_like_contains_pattern(token) for token in tokens] if len(tokens) >= 2 else None
    )
    anchor = _search_region_token_anchor(tokens)
    if arms.token_mode == "anchor" and anchor is not None:
        params["rem_token_anchor"] = _like_contains_pattern(anchor)
    return params


async def search_features(
    session: AsyncSession,
    *,
    q: str | None = None,
    bbox: tuple[float, float, float, float] | None = None,
    kinds: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    page_size: int = 50,
    cursor: str | None = None,
    include_total: bool = False,
    cursor_signing_key: bytes,
    attributes: Sequence[str] | None = None,
) -> FeatureSearchPage:
    """사용자 feature 검색.

    ``q`` 또는 ``bbox`` 중 하나는 필수다. ``q``는 pg_trgm ``%`` 연산자를 사용하고,
    threshold는 현재 transaction에만 ``SET LOCAL``로 적용한다(ADR-004/성능 가이드).
    bbox 술어는 stored ``coord`` 컬럼과 ``ST_MakeEnvelope``만 사용한다.

    검색어 앞(또는 뒤)에 지역 이름이 있고 나머지가 있으면 지역 검색이다(#1459 §7,
    ``core.search_region``): 그 지역에 있고 나머지 검색어를 이름에 품거나 그 분류인 행(그리고
    별칭이 가리키는 이름, 이름 전체가 검색어인 목적지)이 맨 앞이고, 그 안팎은 아래 순서 그대로다.
    지역은 필터가 아니라 순위다. ``q`` 검색은 좌표 없는 place·event를 내지 않는다(#1459 §4).

    ``q`` 검색의 순서(436, ADR-120): 별칭이 가리키는 이름 → 이름이 검색어를 품음 → 유사도만,
    그 안에서 bbox 안 → 목적지(관광·숙박·역·휴게소·공항·여객선터미널·전통시장)의 이름 일치 → 분류
    그룹(관광 → 숙박·온천·기차역·지하철역·휴게소·공항·여객선터미널·전통시장 → 식음 → 그 밖; 이름이
    검색어와 같은 역·휴게소·공항·여객선터미널·전통시장은 관광과 같은 그룹) → 이름 일치(보이는
    이름 기준) → 분류 구체성 →
    ``score`` 내림차순 → ``feature_id``. ``q``와 함께 온 ``bbox``는 **필터가 아니라 순위
    가중**이다. ``q`` 없이 ``bbox``만 오면 종전처럼 bbox 필터 + ``feature_id`` 순이다.
    ``attributes``는 장소 속성 코드 AND 필터(ADR-121)이고 cursor fingerprint에 든다.
    """
    contract = _feature_search_contract(
        q=q,
        bbox=bbox,
        kinds=kinds,
        categories=categories,
        page_size=page_size,
        include_total=include_total,
        attributes=attributes,
    )
    cursor_params = _search_cursor_params(
        cursor,
        contract=contract,
        signing_key=cursor_signing_key,
    )
    min_lon: float | None
    min_lat: float | None
    max_lon: float | None
    max_lat: float | None
    if contract.bbox is not None:
        min_lon, min_lat, max_lon, max_lat = contract.bbox
    else:
        min_lon = min_lat = max_lon = max_lat = None

    q_enabled = contract.q_enabled
    q_compact: str | None = None
    alias_name: str | None = None
    bracket_like: str | None = None
    region: RegionSearch | None = None
    intent_categories: list[str] | None = None
    if contract.q is not None:
        q_compact = search_alias_key(contract.q)
        bracket_like = search_bracket_like_pattern(contract.q)
        # 검색 SQL은 식이 많아(순위 CASE·정규식·창 함수) 추정 비용이 ``jit_above_cost``를 넘는다.
        # 후보 수에 견줘 식이 많아, 켜 두면 컴파일(최적화·방출)이 실행 시간의 대부분을 차지한다.
        # 이 transaction에서만 끈다.
        search_timeout_ms = public_read_statement_timeout_ms(session)
        if search_timeout_ms is None:
            await session.execute(text("SET LOCAL pg_trgm.similarity_threshold = 0.2"))
            await session.execute(text("SET LOCAL jit = off"))
        else:
            # 공개 읽기 마감(T-READ-03): 세 설정을 한 문장으로 보낸다(왕복이 늘지 않는다). ``;``로
            # 이은 문자열은 asyncpg prepared statement에서 실패하므로 ``set_config``를 쓴다.
            await session.execute(
                text(
                    "SELECT set_config('pg_trgm.similarity_threshold', '0.2', true), "
                    "set_config('jit', 'off', true), "
                    "set_config('statement_timeout', :timeout, true)"
                ),
                {"timeout": f"{search_timeout_ms}ms"},
            )
        # 별칭은 PK 조회 한 번이다. 이름을 bind 값으로 넘겨야 본 질의의 별칭 팔이 trigram
        # GIN ``=``로 계획된다(하위 질의로 두면 계획 시점에 값을 모른다).
        alias_name = (
            await session.execute(text(_SEARCH_ALIAS_LOOKUP_SQL), {"alias_key": q_compact})
        ).scalar_one_or_none()
        if not alias_name and q_compact.endswith("공항") and not q_compact.endswith("국제공항"):
            alias_name = q_compact.removesuffix("공항") + "국제공항"
        region = await _resolve_search_region(session, contract.q)
        # 검색어 전체가 분류 낱말이면 그 업종이 이름에 낱말을 품은 다른 업종보다 앞이다.
        intent_categories = list(search_query_category_intent(contract.q)) or None
    arms = await _search_region_arms(session, region) if region is not None else None
    region_params = _search_region_params(region, arms)
    score_sql, score_count_sql = _search_score_sql(region, arms)
    attribute_filter = list(contract.attributes) if contract.attributes is not None else None
    by_attribute = attribute_filter is not None and not q_enabled
    if not q_enabled:
        score_sql = _FEATURE_SEARCH_BY_ATTRIBUTE_SQL if by_attribute else _FEATURE_SEARCH_BY_ID_SQL
        score_count_sql = (
            _FEATURE_SEARCH_COUNT_BY_ATTRIBUTE_SQL if by_attribute else _FEATURE_SEARCH_COUNT_SQL
        )
    effective_limit = contract.page_size
    # 공개 읽기 마감(T-READ-03): 별칭·지역 전처리가 쓴 시간을 빼고 본 질의 상한을 다시 건다.
    await apply_public_read_budget(session)
    params = {
        **region_params,
        "q": contract.q,
        "q_compact": q_compact,
        "alias_name": alias_name,
        "alias_compact": search_alias_key(alias_name) if alias_name else None,
        "intent_categories": intent_categories,
        "bracket_like": bracket_like,
        "bbox_enabled": contract.bbox is not None,
        "min_lon": min_lon,
        "min_lat": min_lat,
        "max_lon": max_lon,
        "max_lat": max_lat,
        "kinds": list(contract.kinds) if contract.kinds is not None else None,
        "categories": list(contract.categories) if contract.categories is not None else None,
        "attributes": attribute_filter,
    }

    # 같은 연결에서 되풀이하면 범위와 속성을 모르는 generic plan으로 바뀌어 느려진다.
    plan_sql = _BBOX_CUSTOM_PLAN_ON_SQL if by_attribute else None
    async with _plan_settings(session, plan_sql):
        result = await session.execute(
            text(score_sql), {**params, "limit_plus_one": effective_limit + 1, **cursor_params}
        )
        rows = result.mappings().all()
    total_count: int | None = None
    if contract.include_total:
        await apply_public_read_budget(session)
        async with _plan_settings(session, plan_sql):
            count_result = await session.execute(text(score_count_sql), params)
            total_count = int(count_result.scalar_one())
    items = tuple(_search_row(row) for row in rows[:effective_limit])
    next_cursor = (
        _encode_search_cursor(
            items[-1],
            contract=contract,
            signing_key=cursor_signing_key,
        )
        if len(rows) > effective_limit and items
        else None
    )
    return FeatureSearchPage(
        items=items,
        next_cursor=next_cursor,
        total_count=total_count,
    )


def _nearby_cursor_payload(cursor: str | None, *, sort: str) -> dict[str, Any]:
    if cursor is None:
        return {}
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError("invalid nearby cursor") from exc
    if not isinstance(payload, dict) or payload.get("sort") != sort:
        raise ValueError("invalid nearby cursor")
    feature_id = payload.get("feature_id")
    if not isinstance(feature_id, str) or not feature_id:
        raise ValueError("invalid nearby cursor")
    return payload


def _nearby_cursor_params(cursor: str | None, *, sort: str) -> dict[str, Any]:
    payload = _nearby_cursor_payload(cursor, sort=sort)
    params: dict[str, Any] = {
        "cursor_distance_m": None,
        "cursor_name": None,
        "cursor_last_updated_at": None,
        "cursor_feature_id": None,
    }
    if not payload:
        return params

    params["cursor_feature_id"] = payload["feature_id"]
    if sort == "distance":
        try:
            params["cursor_distance_m"] = float(payload["distance_m"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("invalid nearby cursor") from exc
    elif sort == "name":
        name = payload.get("name")
        if not isinstance(name, str):
            raise ValueError("invalid nearby cursor")
        params["cursor_name"] = name
    elif sort == "last_updated_at":
        try:
            params["cursor_last_updated_at"] = datetime.fromisoformat(
                str(payload["last_updated_at"])
            )
        except (KeyError, ValueError) as exc:
            raise ValueError("invalid nearby cursor") from exc
    return params


def _encode_nearby_cursor(item: NearbyFeatureRow, *, sort: str) -> str:
    payload: dict[str, Any] = {
        "sort": sort,
        "feature_id": item.feature_id,
    }
    if sort == "distance":
        payload["distance_m"] = item.distance_m
    elif sort == "name":
        payload["name"] = item.name
    elif sort == "last_updated_at":
        payload["last_updated_at"] = item.last_updated_at.isoformat()
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _nearby_row(row: Any) -> NearbyFeatureRow:
    feature_uuid = row.get("feature_uuid")
    return NearbyFeatureRow(
        feature_id=str(row["feature_id"]),
        kind=str(row["kind"]),
        name=str(row["name"]),
        category=str(row["category"]),
        lon=float(row["lon"]),
        lat=float(row["lat"]),
        distance_m=float(row["distance_m"]),
        primary_provider=row["primary_provider"],
        primary_dataset_key=row["primary_dataset_key"],
        last_updated_at=row["last_updated_at"],
        feature_uuid=str(feature_uuid) if feature_uuid is not None else None,
        attribute_codes=_attribute_codes(row),
    )


def _normalized_filter(values: Sequence[str] | None) -> list[str] | None:
    if values is None:
        return None
    normalized = [str(value) for value in values if str(value)]
    return normalized or None


def _normalized_attributes(values: Sequence[str] | None) -> list[str] | None:
    """장소 속성 코드 필터 bind 값 — 중복 제거·정렬. 비면 ``None``(술어 단락)."""
    normalized = _normalize_search_filter(values)
    return list(normalized) if normalized is not None else None


#: 이보다 넓은 반경에서 흔한 속성을 거리순으로 볼 때는 속성이 아니라 가까운 장소에서 출발한다.
_NEARBY_FROM_ATTRIBUTE_MAX_RADIUS_M: Final[float] = 10_000.0


async def _nearby_rows(
    session: AsyncSession,
    origin: str,
    *,
    sort: str,
    radius_m: float | None,
    params: dict[str, Any],
) -> Sequence[RowMapping]:
    """nearby page 한 번. 속성을 요청하면 대개 속성 장소에서 출발한다.

    흔한 속성 하나로 넓은 반경을 거리순으로 볼 때만 종전대로 가까운 장소부터 읽는다. 반경 안의 속성
    장소를 모두 보는 것보다 page가 찰 때까지만 읽는 편이 싸다. 틀리게 골라도 결과는 같다.
    ``radius_m``이 ``None``이면 대상이 정한 반경이고, 좁다고 본다.

    거르는 값이 있으면 요청마다 계획을 새로 세운다. 값을 모르는 generic plan은 같은 연결에서
    되풀이할 때 드문 값에 맞지 않는 계획으로 바뀐다.
    """
    codes = params["attributes"]
    wide = radius_m is not None and radius_m > _NEARBY_FROM_ATTRIBUTE_MAX_RADIUS_M
    from_nearest = codes is None or (
        sort == "distance"
        and wide
        and len(codes) == 1
        and await is_common_attribute(session, codes[0])
    )
    if codes is not None:
        # 공개 읽기 마감: 속성을 확인하느라 쓴 시간을 빼고 본 조회의 상한을 다시 건다.
        await apply_public_read_budget(session)
    if not from_nearest:
        sql = _NEARBY_BY_ATTRIBUTE_SQL[origin, sort]
    else:
        sql = (_NEARBY_SQL_BY_SORT if origin == "target" else _NEARBY_COORD_SQL_BY_SORT)[sort]
    filtered = any(params[name] for name in ("attributes", "kinds", "categories", "providers"))
    async with _plan_settings(session, _BBOX_CUSTOM_PLAN_ON_SQL if filtered else None):
        return (await session.execute(text(sql), params)).mappings().all()


async def features_nearby_poi_cache_target(
    session: AsyncSession,
    *,
    target_id: str,
    radius_km: float | None = None,
    kinds: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    providers: Sequence[str] | None = None,
    sort: str = "distance",
    limit: int = 100,
    cursor: str | None = None,
    attributes: Sequence[str] | None = None,
) -> NearbyFeaturePage:
    """POI/cache target 주변 feature summary를 keyset cursor로 조회한다.

    ADR-012: 반경 술어는 target과 feature의 STORED ``coord_5179`` 컬럼에 직접
    적용한다. 입력 좌표 변환이나 ``ST_Transform``은 WHERE 술어에 두지 않는다.

    공개 read이므로 ADR-067 ``feature.public_features`` projection 안에서만
    조회한다.
    """
    if sort not in _NEARBY_SQL_BY_SORT:
        raise ValueError("sort must be one of distance, name, last_updated_at")
    # NaN은 ``<= 0``을 통과하고 ``<-> <= NaN``은 참이다 — 반경 술어가 전 행을 받지 않게 막는다.
    if radius_km is not None and not (math.isfinite(radius_km) and radius_km > 0):
        raise ValueError("radius_km must be greater than 0")
    if limit <= 0:
        raise ValueError("limit must be greater than 0")
    effective_limit = min(limit, 500)
    rows = await _nearby_rows(
        session,
        "target",
        sort=sort,
        radius_m=None if radius_km is None else radius_km * 1000.0,
        params={
            "target_id": target_id,
            "radius_km": radius_km,
            "kinds": _normalized_filter(kinds),
            "categories": _normalized_filter(categories),
            "providers": _normalized_filter(providers),
            "attributes": _normalized_attributes(attributes),
            "limit_plus_one": effective_limit + 1,
            **_nearby_cursor_params(cursor, sort=sort),
        },
    )
    items = tuple(_nearby_row(row) for row in rows[:effective_limit])
    next_cursor = (
        _encode_nearby_cursor(items[-1], sort=sort)
        if len(rows) > effective_limit and items
        else None
    )
    return NearbyFeaturePage(items=items, next_cursor=next_cursor)


async def features_nearby(
    session: AsyncSession,
    *,
    lon: float,
    lat: float,
    radius_m: float,
    kinds: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    providers: Sequence[str] | None = None,
    sort: str = "distance",
    limit: int = 100,
    cursor: str | None = None,
    attributes: Sequence[str] | None = None,
) -> NearbyFeaturePage:
    """일반 좌표(``lon``/``lat``, 4326) 중심 반경 ``radius_m`` 안 feature summary.

    사용자 현재 위치/추천 흐름용(T-213b). ADR-012: 입력 좌표는 ``origin`` CTE에서
    한 번만 5179로 변환해 상수로 굳히고, 술어는 STORED ``feature.features.coord_5179``에
    직접 반경 술어(``&& ST_Expand`` + ``<->`` 거리)를 적용한다(GiST
    ``idx_features_coord_5179_gist``, 거리순은 KNN — T-READ-09).
    cursor/정렬/응답 shape는 ``features_nearby_poi_cache_target``과 동일
    (``NearbyFeaturePage``). ``sort`` ∈ {distance, name, last_updated_at}.
    공개 read이므로 ADR-067 ``feature.public_features`` projection 안에서만
    조회한다.
    """
    if sort not in _NEARBY_COORD_SQL_BY_SORT:
        raise ValueError("sort must be one of distance, name, last_updated_at")
    if not (math.isfinite(radius_m) and radius_m > 0):
        raise ValueError("radius_m must be greater than 0")
    if limit <= 0:
        raise ValueError("limit must be greater than 0")
    effective_limit = min(limit, 500)
    rows = await _nearby_rows(
        session,
        "coord",
        sort=sort,
        radius_m=radius_m,
        params={
            "lon": lon,
            "lat": lat,
            "radius_m": radius_m,
            "kinds": _normalized_filter(kinds),
            "categories": _normalized_filter(categories),
            "providers": _normalized_filter(providers),
            "attributes": _normalized_attributes(attributes),
            "limit_plus_one": effective_limit + 1,
            **_nearby_cursor_params(cursor, sort=sort),
        },
    )
    items = tuple(_nearby_row(row) for row in rows[:effective_limit])
    next_cursor = (
        _encode_nearby_cursor(items[-1], sort=sort)
        if len(rows) > effective_limit and items
        else None
    )
    return NearbyFeaturePage(items=items, next_cursor=next_cursor)


_CATEGORY_FEATURE_COUNTS_SQL: Final[str] = f"""
SELECT f.category, count(*) AS n
FROM feature.public_features AS f
WHERE TRUE
{_PUBLIC_ACTIVE_NOTICE_FILTER_SQL}
GROUP BY f.category
"""


async def category_feature_counts(session: AsyncSession) -> dict[str, int]:
    """category code → 공개 feature 수 (ADR-067 ``public_features`` projection).

    ``GET /categories?include_counts``(T-213f)에서 정적 카탈로그(144건)에 현재 DB
    분포를 합쳐 보여주기 위한 집계. 공개 표면이므로 active/published/valid 이외의
    3축 tuple은 집계에 포함하지 않는다. 카탈로그에 없는(미지정/legacy) category
    code도 그대로 반환하므로 호출자가 카탈로그와 교차한다.
    """
    rows = (await session.execute(text(_CATEGORY_FEATURE_COUNTS_SQL))).all()
    return {str(row[0]): int(row[1]) for row in rows}
