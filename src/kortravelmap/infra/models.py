"""``kortravelmap.infra.models`` — SQLAlchemy 2 declarative + GeoAlchemy2 매핑.

**매핑만**. 비즈니스 로직 / 쿼리 메서드 금지 — 쿼리는 ``infra/*_repo.py``의
raw SQL ``text()`` (ADR-004). 본 모듈은 Alembic ``target_metadata``의 원천이며
ORM 인스턴스 read mapping 용도로도 사용 가능.

구성:
- ``features`` — kind 공통 core (ADR-012 ``coord_5179`` STORED generated column).
  kind별 값과 선·면 geometry는 여기 없다 — subtype이 정본이다(ADR-086).
- kind별 typed subtype 5종 — ``feature_places`` / ``feature_events`` /
  ``feature_notices`` / ``feature_routes`` / ``feature_areas``. core의
  ``UNIQUE (feature_id, kind)``를 kind 상수 CHECK + 복합 FK로 참조하는
  **배타 arc**다(한 feature는 최대 한 subtype, subtype이 있는 동안 kind 불변).
- ``feature_price_values`` — price는 subtype이 없고 값 정본이 이 표다(ORM 미매핑,
  ``alembic_exclusions``). weather도 subtype이 없었지만 값 표
  ``feature_weather_values``·``current_weather_summary``는 migration 402가 지웠다
  (ADR-105 — Map은 weather 기능을 갖지 않는다). kind ``weather``는 정의로 남는다.
- ``source_records`` / ``source_links`` / ``provider_sync_state`` —
  provider 적재 추적. ``feature_files``, ``ops.*``도 여기 매핑돼 있다.
- 4 schemas (feature / provider_sync / ops / x_extension)

아직 없는 테이블: ``feature_opening_periods`` / ``feature_special_days``
(0002의 후속 PR 항목 — 영업시간은 현재 subtype JSONB가 갖는다).

뷰는 매핑하지 않는다 — ``feature.public_features``는 alembic이 소유하고 repo가
raw SQL로 읽는다. typed detail 조립은 public projection·materializer·reader가
각각 명시적으로 소유하며 private bridge view는 없다.

ADR 참조
--------
- ADR-004 — ORM 매핑만, 쿼리는 raw SQL (``infra/*_repo.py``)
- ADR-007·ADR-118 — PostgreSQL 18 + PostGIS 3.6 + pg_trgm + pgcrypto
- ADR-008 — extension은 ``x_extension`` schema 격리
- ADR-012 — ``coord_5179`` STORED generated column (반경 검색 인덱스)
- ADR-018 — Feature.detail은 kind별 Pydantic 모델 (자유 dict 금지)
- ADR-086 — kind별 typed subtype 분해와 배타 arc
- ADR-019 — 모든 datetime ``TIMESTAMPTZ`` (KST aware)
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Final

from geoalchemy2 import Geometry
from kortravelcommon.collection_load import collection_load_tables
from kortravelcommon.provider_keys import provider_key_table
from kortravelcommon.schedule_settings import schedule_settings_table
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    Sequence,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSTZRANGE, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.schema import conv

from kortravelmap.core.managed_file_states import (
    MANAGED_FILE_EVENT_KIND_VALUES,
    MANAGED_FILE_KIND_VALUES,
    MANAGED_FILE_ORPHAN_REASON_VALUES,
    MANAGED_FILE_REGISTERED_BY_VALUES,
    MANAGED_FILE_STATUS_VALUES,
    MANAGED_FILE_STORAGE_BACKEND_VALUES,
)
from kortravelmap.core.offline_upload_states import OFFLINE_UPLOAD_STATE_VALUES
from kortravelmap.core.pipeline_cancellation_states import (
    PIPELINE_CANCELLATION_RESULT_VALUES,
    PIPELINE_CANCELLATION_ROOT_KIND_VALUES,
    PIPELINE_CANCELLATION_STATUS_VALUES,
)
from kortravelmap.core.writer_drain_states import (
    WRITER_DRAIN_CANCEL_RESULTS,
    WRITER_DRAIN_INSTIGATION_KINDS,
    WRITER_DRAIN_LEASE_STATES,
    WRITER_DRAIN_OWNER_KINDS,
    WRITER_DRAIN_PAUSE_RESULTS,
    WRITER_DRAIN_RECEIPT_OPERATIONS,
    WRITER_DRAIN_RESTORE_RESULTS,
)
from kortravelmap.infra.curation_link_basis import ALL_LINK_BASES

_CANONICAL_WHITESPACE_SQL = (
    "(' ' || chr(9) || chr(10) || chr(11) || chr(12) || chr(13) "
    "|| chr(28) || chr(29) || chr(30) || chr(31) || chr(133) "
    "|| chr(160) || chr(5760) || chr(8192) || chr(8193) || chr(8194) "
    "|| chr(8195) || chr(8196) || chr(8197) || chr(8198) || chr(8199) "
    "|| chr(8200) || chr(8201) || chr(8202) || chr(8232) || chr(8233) "
    "|| chr(8239) || chr(8287) || chr(12288))"
)

__all__ = [
    "metadata",
    "Base",
    "FeatureRow",
    "FeatureStateTransitionRow",
    "ManualFeatureIdentityClaimRow",
    "FeatureCreationOriginRow",
    "FeatureRequestRow",
    "ManualProviderDedupCaseRow",
    "ManualProviderDedupResolutionRow",
    "FeatureReferenceReconciliationEventRow",
    "FeatureReferenceReconciliationAckRow",
    "FeatureReferenceReconciliationSubscriptionRow",
    "FeatureReferenceReconciliationLeaseRow",
    "FeatureAliasRow",
    "PlaceAiResearchRow",
    "PlaceAiPhotoRow",
    "ProviderDatasetRow",
    "ProviderDatasetOperationRow",
    "ProviderDatasetOperationScopeRow",
    "SourceEntityRow",
    "SourceEntityHeadRow",
    "SourceIdentityDistinctionRow",
    "SourceIdentityMoveRow",
    "NoticeLifecycleScopeRow",
    "NoticeLineageStateRow",
    "SourceRecordRow",
    "SourceLinkRow",
    "CuratedThemeRow",
    "CuratedSourceRow",
    "CuratedSourceRuleRow",
    "CurationCollectionRow",
    "CurationItemRow",
    "CurationCutoverIdentityMappingRow",
    "CurationRuleReconcileOperationRow",
    "CurationRuleReconcileScopeMemberRow",
    "ThemeCandidateGenerationRow",
    "ThemeCandidateGenerationObservationRow",
    "ThemeFeatureCandidateRow",
    "ThemeFeatureCandidateTransitionRow",
    "CurationImportBatchRow",
    "CurationImportRowRow",
    "CurationLinkDecisionRow",
    "ProviderSyncStateRow",
    "FeatureConsistencyReportRow",
    "DedupReviewQueueRow",
    "EnrichmentReviewQueueRow",
    "ImportJobRow",
    "ImportJobDatasetRow",
    "C6cCancelProbeFixtureRow",
    "ImportJobEventRow",
    "ImportJobEventClockSlotRow",
    "OfflineUploadRow",
    "FeatureOverrideFieldPathRow",
    "FeatureBaseFieldValueRow",
    "ProviderFieldShadowPolicyRow",
    "ProviderFieldShadowCandidateRow",
    "FeatureOverrideRow",
    "FeatureUpdateRequestRow",
    "FeatureUpdateRequestDatasetRow",
    "FeatureUpdateRequestIdempotencyRow",
    "PipelineCancellationRow",
    "PipelineCancellationRunRow",
    "PipelineCancellationMemberRow",
    "CacheTargetWriterDrainLeaseRow",
    "CacheTargetWriterDrainInstigationRow",
    "CacheTargetWriterDrainRunRow",
    "IntegrityObservationScopeRow",
    "IntegrityObservationRunRow",
    "IntegrityFindingObservationRow",
    "DataIntegrityViolationRow",
    "PoiCacheTargetRow",
    "PoiCacheTargetFeatureLinkRow",
    "PoiCacheTargetStreamRow",
    "PoiCacheTargetRestoreFenceRow",
    "PoiCacheTargetSourceHeadRow",
    "PoiCacheTargetSourceEventRow",
    "PoiCacheTargetRefreshMemberRow",
    "PoiCacheTargetReconciliationRequestRow",
    "PoiCacheTargetOutboxEventRow",
    "PoiCacheTargetOutboxClaimRow",
    "PoiCacheTargetOutboxDeliveryRow",
    "PoiCacheTargetOutboxClaimEventRow",
    "PoiCacheTargetSnapshotRow",
    "PoiCacheTargetSnapshotMaterialRow",
    "PoiCacheTargetSnapshotMaterialItemRow",
    "PoiCacheTargetSnapshotGcObservationRow",
    "ProviderRefreshPolicyRow",
    "DagsterScheduleAuditEventRow",
    "DagsterScheduleActiveClaimRow",
    "DagsterScheduleClaimResolutionRow",
    "FeatureMergeHistoryRow",
    "ManagedFileRow",
    "ManagedFileEventRow",
]


# Naming convention — Alembic autogenerate 안정성 + DB 가시성.
_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _sql_text_literals(values: tuple[str, ...]) -> str:
    """SQLAlchemy ``CheckConstraint`` 문자열용 quoted literal 목록."""

    return ",".join(f"'{value}'" for value in values)


class Base(DeclarativeBase):
    """SQLAlchemy 2 declarative base. 모든 row class 상속."""

    metadata = MetaData(naming_convention=_NAMING_CONVENTION)


metadata: MetaData = Base.metadata
"""Alembic ``target_metadata``의 원천."""


# =============================================================================
# feature.features  (docs/architecture/data-model.md §1)
# =============================================================================


class FeatureRow(Base):
    """``feature.features`` row mapping (ADR-012 ``coord_5179`` generated).

    raw SQL 쿼리는 ``infra/feature_repo.py``의 ``_SQL`` 상수에서 (ADR-004).
    본 클래스는 ORM read mapping + Alembic autogenerate 원천.
    """

    __tablename__ = "features"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('place','event','notice','price','weather','route','area')",
            name=conv("ck_features_ck_features_kind"),
        ),
        CheckConstraint(
            "lifecycle_state IN ('active','retired')",
            name="lifecycle_state",
        ),
        CheckConstraint(
            "publication_state IN ('draft','published','suppressed')",
            name="publication_state",
        ),
        CheckConstraint(
            "quality_state IN ('valid','quarantined')",
            name="quality_state",
        ),
        CheckConstraint(
            "lifecycle_state = 'active' OR publication_state = 'suppressed'",
            name="state_tuple",
        ),
        CheckConstraint("row_revision >= 1", name=conv("ck_features_row_revision")),
        CheckConstraint(
            "coord IS NULL OR ("
            "ST_X(coord) BETWEEN 124.0 AND 132.0 AND "
            "ST_Y(coord) BETWEEN 33.0 AND 39.5)",
            name=conv("ck_features_ck_features_coord_pair"),
        ),
        CheckConstraint(
            "("
            "coord IS NULL AND coord_precision_digits IS NULL"
            ") OR ("
            "coord IS NOT NULL AND coord_precision_digits BETWEEN 3 AND 8"
            ")",
            name=conv("ck_features_ck_features_coord_precision"),
        ),
        Index(
            "idx_features_coord_gist",
            "coord",
            postgresql_using="gist",
            postgresql_where=text(
                "lifecycle_state = 'active' "
                "AND publication_state = 'published' "
                "AND quality_state = 'valid'"
            ),
        ),
        Index(
            "idx_features_coord_5179_gist",
            "coord_5179",
            postgresql_using="gist",
            postgresql_where=text(
                "lifecycle_state = 'active' "
                "AND publication_state = 'published' "
                "AND quality_state = 'valid'"
            ),
        ),
        Index(
            "idx_features_kind_category",
            "kind",
            "category",
            postgresql_where=text(
                "lifecycle_state = 'active' "
                "AND publication_state = 'published' "
                "AND quality_state = 'valid'"
            ),
        ),
        # `idx_features_updated_keyset`(같은 키의 공개 3축 partial)은 469가 지웠다 — 15일 창
        # 탐색 0(T-READ-07). 공개 `updated_at DESC` 정렬도 아래 admin 비부분 색인이 받는다.
        Index(
            "idx_features_lower_name_keyset",
            text("lower(name)"),
            "feature_id",
            postgresql_where=text(
                "lifecycle_state = 'active' "
                "AND publication_state = 'published' "
                "AND quality_state = 'valid'"
            ),
        ),
        # admin scope 조회축. 0096이 공개 3축 partial로 좁힌 인덱스들은 admin이
        # 쓰지 못한다 — T-VN-34C가 admin 목록의 상태 기본 필터를 제거해 admin은
        # 상태 무필터로 읽고, 축을 지정해도 AND 결합이라 공개 술어를 함의하지 않는다.
        # 그래서 admin 기본 화면이 Seq Scan으로 떨어졌다(alembic 0098 참조).
        # 두 표면의 조회 의미를 맞추는 대신 admin에 자기 인덱스를 준다.
        Index(
            "idx_features_admin_lower_name_keyset",
            text("lower(name)"),
            "feature_id",
        ),
        Index(
            "idx_features_admin_updated_keyset",
            text("updated_at DESC"),
            text("feature_id DESC"),
        ),
        Index(
            "idx_features_admin_created_keyset",
            text("created_at DESC"),
            text("feature_id DESC"),
        ),
        Index("idx_features_legal_dong_code", "legal_dong_code"),
        Index(
            "idx_features_sigungu",
            "sigungu_code",
            "kind",
            postgresql_where=text(
                "lifecycle_state = 'active' "
                "AND publication_state = 'published' "
                "AND quality_state = 'valid' "
                "AND sigungu_code IS NOT NULL"
            ),
        ),
        Index(
            "idx_features_parent",
            "parent_feature_id",
            postgresql_where=text("parent_feature_id IS NOT NULL"),
        ),
        Index(
            "idx_features_sibling",
            "sibling_group_id",
            postgresql_where=text("sibling_group_id IS NOT NULL"),
        ),
        Index(
            "idx_features_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "x_extension.gin_trgm_ops"},
            postgresql_where=text(
                "lifecycle_state = 'active' "
                "AND publication_state = 'published' "
                "AND quality_state = 'valid'"
            ),
        ),
        # 447(#1475) — admin 부분 검색용 **비부분** trigram. 식은
        # ``admin_feature_repo._ADMIN_FEATURES_Q_FEATURE_ARMS``의 술어와 같다. 이름은
        # 공개 부분 인덱스(``name``)와 겨루지 않도록 ``lower(name)``이다. opclass는
        # ``x_extension.gin_trgm_ops``이고 migration이 소유한다(식 인덱스의 opclass는
        # 비교 대상이 아니다).
        Index(
            "idx_features_admin_lower_name_trgm",
            text("lower(name)"),
            postgresql_using="gin",
        ),
        Index(
            "idx_features_admin_feature_id_trgm",
            text("(feature_id)::text"),
            postgresql_using="gin",
        ),
        Index(
            "idx_features_admin_address_trgm",
            text("(address)::text"),
            postgresql_using="gin",
        ),
        # T-VN-35A(0084) — typed subtype의 배타 arc 참조 대상. subtype 행이
        # (feature_id, kind) 복합 FK로 이 UNIQUE를 참조하고 각자 kind 상수
        # CHECK를 가지므로 ① 한 feature는 최대 한 subtype에만 존재하고
        # ② subtype 행이 있는 동안 core kind 변경이 FK 위반으로 막힌다
        # (혼합 kind row 거부 = 35B 요구의 선언적 구현).
        UniqueConstraint("feature_id", "kind", name=conv("uq_features_id_kind")),
        {"schema": "feature"},
    )

    # ADR-068 UUID 정본 identity. T-VN-39 재키(309)가 shadow ``feature_uuid``를
    # 걷어내고 이 컬럼 자체를 uuid로 만들었다 — legacy ``f_*`` 문자열은
    # ``feature_aliases.alias``(text)에만 남는다. 값은 비파생 UUIDv7
    # (app 정본 core/ids.make_feature_uuid)이고 DB server default도 fill 트리거도
    # 없다 — 309가 ``trg_features_feature_uuid_fill``을 영구 삭제했다.
    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)

    # 좌표 (ADR-012 — 양 좌표계 보유, coord_5179는 STORED generated).
    # T-VN-18(F-8/D-12-3): geoalchemy2 자동 full GiST를 끈다(spatial_index=False).
    # 공개 술어 partial GiST(idx_features_*_gist, WHERE 3축 public predicate)만
    # __table_args__에 명시적으로 유지한다 — 자동 full은 write 비용만 늘리고 공개
    # 조회는 partial로 충분하다. 0061이 DB의 자동 full 3개를 drop한다.
    coord: Mapped[Any | None] = mapped_column(Geometry("POINT", srid=4326, spatial_index=False))
    coord_precision_digits: Mapped[int | None] = mapped_column(SmallInteger)
    coord_5179: Mapped[Any | None] = mapped_column(
        Geometry("POINT", srid=5179, spatial_index=False),
        Computed(
            "CASE WHEN coord IS NULL THEN NULL ELSE ST_Transform(coord, 5179) END",
            persisted=True,
        ),
    )

    # 주소 (kortravelmap.dto.Address 직렬화, ADR-041 — kraddr-base 흡수).
    address: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    legal_dong_code: Mapped[str | None] = mapped_column(String(10))
    road_name_code: Mapped[str | None] = mapped_column(String)
    road_address_management_no: Mapped[str | None] = mapped_column(String)
    admin_dong_code: Mapped[str | None] = mapped_column(String(10))
    sido_code: Mapped[str | None] = mapped_column(String(2))
    sigungu_code: Mapped[str | None] = mapped_column(String(5))

    # 표시.
    urls: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    marker_icon: Mapped[str | None] = mapped_column(String)
    marker_color: Mapped[str | None] = mapped_column(String)

    # 관계.
    parent_feature_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="SET NULL"),
    )
    sibling_group_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))

    # 상세 (ADR-018 — Pydantic DETAIL_MODELS 직렬화).
    raw_refs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
    )
    # T-VN-34C(ADR-090) 직교 상태 정본. legacy status/soft-delete/user-change
    # surrogate는 final migration에서 물리 제거했다.
    lifecycle_state: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'active'"),
    )
    publication_state: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'published'"),
    )
    quality_state: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'valid'"),
    )
    # T-VN-13(D-10-3): server-owned monotonic row revision. 모든 UPDATE에서
    # feature.force_features_row_revision() 트리거가 +1 강제 — If-Match/ETag 낙관적
    # 동시성 validator.
    row_revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class FeatureStateTransitionRow(Base):
    """``feature.feature_state_transitions`` append-only full-tuple audit (ADR-090).

    ``feature_id``(T-VN-39 재키 이후 uuid 정본 identity)에 의도적으로 Feature FK가
    없다. Feature hard purge 뒤에도 식별자와 state evidence가 남아야 하므로
    cascade를 금지한다.
    """

    __tablename__ = "feature_state_transitions"
    __table_args__ = (
        CheckConstraint(
            "transition_kind IN ("
            "'initial','legacy_backfill','provider_sync','admin','user_request',"
            "'merge','quality_validation','system'"
            ")",
            name="kind",
        ),
        CheckConstraint(
            "btrim(reason_code) <> ''",
            name="reason",
        ),
        CheckConstraint(
            "btrim(principal) <> ''",
            name="principal",
        ),
        CheckConstraint(
            "(from_lifecycle_state IS NULL AND from_publication_state IS NULL "
            "AND from_quality_state IS NULL) OR ("
            "from_lifecycle_state IN ('active','retired') "
            "AND from_publication_state IN ('draft','published','suppressed') "
            "AND from_quality_state IN ('valid','quarantined') "
            "AND (from_lifecycle_state = 'active' OR from_publication_state = 'suppressed')"
            ")",
            name="old_tuple",
        ),
        CheckConstraint(
            "to_lifecycle_state IN ('active','retired') "
            "AND to_publication_state IN ('draft','published','suppressed') "
            "AND to_quality_state IN ('valid','quarantined') "
            "AND (to_lifecycle_state = 'active' OR to_publication_state = 'suppressed')",
            name="new_tuple",
        ),
        CheckConstraint(
            "(from_lifecycle_state IS NULL AND transition_kind IN ("
            "'initial','legacy_backfill','provider_sync'"
            ")) OR (from_lifecycle_state IS NOT NULL AND transition_kind NOT IN ("
            "'initial','legacy_backfill'"
            "))",
            name="initial_old_tuple",
        ),
        CheckConstraint(
            "(transition_kind = 'provider_sync' "
            "AND provider_dataset_id IS NOT NULL "
            "AND btrim(source_entity_key) <> '' "
            "AND btrim(source_record_key) <> '' "
            "AND jsonb_typeof(provider_evidence) = 'object' "
            "AND jsonb_typeof(provider_evidence -> 'authoritative_receipt') = 'string' "
            "AND btrim(provider_evidence ->> 'authoritative_receipt') <> '') "
            "OR (transition_kind <> 'provider_sync' "
            "AND provider_dataset_id IS NULL AND source_entity_key IS NULL "
            "AND source_record_key IS NULL AND provider_evidence IS NULL)",
            name="provider_provenance",
        ),
        CheckConstraint(
            "row_revision >= 1",
            name="row_revision",
        ),
        Index(
            "idx_feature_state_transitions_feature_occurred",
            "feature_id",
            "occurred_at",
            "transition_id",
        ),
        {"schema": "feature"},
    )

    transition_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    from_lifecycle_state: Mapped[str | None] = mapped_column(Text)
    from_publication_state: Mapped[str | None] = mapped_column(Text)
    from_quality_state: Mapped[str | None] = mapped_column(Text)
    to_lifecycle_state: Mapped[str] = mapped_column(Text, nullable=False)
    to_publication_state: Mapped[str] = mapped_column(Text, nullable=False)
    to_quality_state: Mapped[str] = mapped_column(Text, nullable=False)
    transition_kind: Mapped[str] = mapped_column(Text, nullable=False)
    reason_code: Mapped[str] = mapped_column(Text, nullable=False)
    principal: Mapped[str] = mapped_column(Text, nullable=False)
    causation_ref: Mapped[str | None] = mapped_column(Text)
    provider_dataset_id: Mapped[int | None] = mapped_column(BigInteger)
    source_entity_key: Mapped[str | None] = mapped_column(Text)
    source_record_key: Mapped[str | None] = mapped_column(Text)
    provider_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    invoker_role: Mapped[str] = mapped_column(Text, nullable=False)
    state_procedure_definer: Mapped[str] = mapped_column(Text, nullable=False)
    audit_writer_definer: Mapped[str] = mapped_column(Text, nullable=False)


# =============================================================================
# feature.manual_feature_identity_claims / feature.feature_creation_origins
# (ADR-093 / T-VN-M01)
# =============================================================================


class ManualFeatureIdentityClaimRow(Base):
    """수동 생성 exact identity 예약의 append-only snapshot.

    ``feature_id``는 ``features.feature_id``와 같은 canonical UUID다 — T-VN-39
    재키(309) 이후 그 컬럼 자체가 uuid다. hard purge 뒤에도 예약을 보존해야
    하므로 ``feature.features`` FK는 의도적으로 두지 않는다.
    """

    __tablename__ = "manual_feature_identity_claims"
    __table_args__ = (
        CheckConstraint(
            "feature_kind IN ('place','event')",
            name=conv("ck_manual_feature_identity_claims_kind"),
        ),
        CheckConstraint(
            "char_length(name_key) BETWEEN 1 AND 200 AND octet_length(name_key) <= 512",
            name=conv("ck_manual_feature_identity_claims_name_key"),
        ),
        CheckConstraint(
            "lon_e6 BETWEEN 124000000 AND 132000000",
            name=conv("ck_manual_feature_identity_claims_lon_e6"),
        ),
        CheckConstraint(
            "lat_e6 BETWEEN 33000000 AND 39500000",
            name=conv("ck_manual_feature_identity_claims_lat_e6"),
        ),
        CheckConstraint(
            "claim_basis IN ('manual_create','legacy_admin_route')",
            name=conv("ck_manual_feature_identity_claims_basis"),
        ),
        # exact 예약은 **살아 있는 claim만** 대상으로 한다(306). 해제된 claim은 증거로
        # 남되 같은 이름·좌표의 재생성을 막지 않는다 — 그러지 않으면 purge가 영구
        # tombstone을 남긴다.
        Index(
            "uq_manual_feature_identity_claims_exact",
            "feature_kind",
            "name_key",
            "lon_e6",
            "lat_e6",
            unique=True,
            postgresql_where=text("NOT identity_released"),
        ),
        CheckConstraint(
            "(purged_by_command_id IS NULL) = (purged_at IS NULL)",
            name=conv("ck_manual_feature_identity_claims_purge_pair"),
        ),
        CheckConstraint(
            "NOT identity_released OR purged_by_command_id IS NOT NULL",
            name=conv("ck_manual_feature_identity_claims_release_needs_purge"),
        ),
        ForeignKeyConstraint(
            ["purged_by_command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("fk_manual_feature_identity_claims_purge_command"),
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "claimed_by_command_id",
            name=conv("uq_manual_feature_identity_claims_command"),
        ),
        UniqueConstraint(
            "feature_id",
            "claimed_by_command_id",
            name=conv("uq_manual_feature_identity_claims_feature_command"),
        ),
        ForeignKeyConstraint(
            ["claimed_by_command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("fk_manual_feature_identity_claims_command"),
            ondelete="RESTRICT",
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        nullable=False,
    )
    feature_kind: Mapped[str] = mapped_column(Text, nullable=False)
    name_key: Mapped[str] = mapped_column(Text(collation="C"), nullable=False)
    lon_e6: Mapped[int] = mapped_column(Integer, nullable=False)
    lat_e6: Mapped[int] = mapped_column(Integer, nullable=False)
    claimed_by_command_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    claim_basis: Mapped[str] = mapped_column(Text, nullable=False)
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    #: purge 승인이자 기록. **fence가 이것을 본다** — 이 값이 있어야 Feature를 지울 수
    #: 있다. 지속 상태의 순수 함수로 남기려고 세션 GUC 같은 표식을 쓰지 않는다.
    purged_by_command_id: Mapped[int | None] = mapped_column(BigInteger)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 예약 해제. purge의 **명시 파라미터**이지 자동이 아니다 — `mistaken_creation`은
    #: 보통 놓고 `erasure_required`는 보통 쥔다(같은 것이 다시 만들어지면 안 되므로).
    identity_released: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class ManualFeaturePurgeRecordRow(Base):
    """purge가 들고 다니는 **자기 복구점**의 append-only 기록.

    DB 수준 restore 경로에 기대지 않으려고 있다 — `map_application`은 어느 주기 백업에도
    없고(T-VN-H43 보류) restore/swap은 300 baseline 정책으로 닫혀 있다. 그 상태에서
    되돌릴 수 없는 삭제를 열려면 삭제 자신이 복구점을 남겨야 한다.

    `captured_rows`가 NULL인 것은 결손이 아니라 `erasure_required`의 **의도된 부재**다 —
    법적 삭제 요구에 payload를 담으면 삭제의 목적이 무너진다. `captured_sha256`이 그
    사실을 증언한다.
    """

    __tablename__ = "manual_feature_purge_records"
    __table_args__ = (
        CheckConstraint(
            "reason_code IN ('mistaken_creation', 'erasure_required')",
            name=conv("ck_manual_feature_purge_records_reason"),
        ),
        CheckConstraint(
            "btrim(purged_by_actor) <> '' AND char_length(purged_by_actor) <= 200",
            name=conv("ck_manual_feature_purge_records_actor"),
        ),
        CheckConstraint(
            "captured_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_manual_feature_purge_records_digest"),
        ),
        CheckConstraint(
            "(reason_code = 'mistaken_creation' AND captured_rows IS NOT NULL "
            "AND jsonb_typeof(captured_rows) = 'object') "
            "OR (reason_code = 'erasure_required' AND captured_rows IS NULL)",
            name=conv("ck_manual_feature_purge_records_payload"),
        ),
        CheckConstraint(
            "captured_relation_count >= 0 AND captured_row_count >= 0",
            name=conv("ck_manual_feature_purge_records_counts"),
        ),
        UniqueConstraint(
            "feature_id",
            name=conv("uq_manual_feature_purge_records_feature"),
        ),
        UniqueConstraint(
            "purged_by_command_id",
            name=conv("uq_manual_feature_purge_records_command"),
        ),
        ForeignKeyConstraint(
            ["purged_by_command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("fk_manual_feature_purge_records_command"),
            ondelete="RESTRICT",
        ),
        {"schema": "feature"},
    )

    purge_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    #: 309 `_EVIDENCE_RENAME` — 옛 ``feature_uuid``가 이 이름을 물려받았다.
    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    #: 옛 ``feature_id``. legacy 문자열을 **증거로** 남기는 자리라 uuid로 옮기지
    #: 않고 이름만 정직하게 바꿨다(309 `_EVIDENCE_RENAME`).
    #:
    #: RENAME은 NOT NULL을 보존하지만 309 `_EVIDENCE_RENAME`이 곧바로
    #: `DROP NOT NULL`을 낸다 — 재키 뒤 태어난 Feature는 legacy 주소를 애초에 갖지
    #: 않으므로(ADR-098 결정 6) 여기의 NULL은 결손이 아니라 참이다.
    legacy_feature_id: Mapped[str | None] = mapped_column(Text)
    reason_code: Mapped[str] = mapped_column(Text, nullable=False)
    identity_released: Mapped[bool] = mapped_column(Boolean, nullable=False)
    purged_by_command_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purged_by_actor: Mapped[str] = mapped_column(Text, nullable=False)
    captured_rows: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    captured_relation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    captured_row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    captured_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    purged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class FeatureCreationOriginRow(Base):
    """검증된 Feature 생성 provenance의 append-only snapshot.

    origin도 hard purge 뒤에 남아야 하므로 ``feature.features`` FK가 없다. 대신
    복합 FK가 동일 command로 생성된 identity claim만 참조하도록 고정한다.
    """

    __tablename__ = "feature_creation_origins"
    __table_args__ = (
        CheckConstraint(
            "origin_kind IN ('manual_admin', 'manual_curation', 'manual_request')",
            name=conv("ck_feature_creation_origins_kind"),
        ),
        CheckConstraint(
            "(origin_kind = 'manual_admin' "
            "AND creator_principal_id = 'admin-ui-bff.manual-feature-create.v1') "
            "OR (origin_kind = 'manual_curation' "
            "AND creator_principal_id IN ("
            "'admin-ui-bff.manual-curation-feature-create.v1', "
            "'admin-ui-bff.curation-import.manual-feature-row.v1')) "
            "OR (origin_kind = 'manual_request' "
            "AND creator_principal_id = 'feature-request.approval.v1')",
            name=conv("ck_feature_creation_origins_principal"),
        ),
        CheckConstraint(
            "btrim(created_by_actor) <> '' AND char_length(created_by_actor) <= 200",
            name=conv("ck_feature_creation_origins_actor"),
        ),
        UniqueConstraint(
            "creation_command_id",
            name=conv("uq_feature_creation_origins_command"),
        ),
        UniqueConstraint(
            "feature_id",
            "creation_command_id",
            name=conv("uq_feature_creation_origins_feature_command"),
        ),
        ForeignKeyConstraint(
            ["creation_command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("fk_feature_creation_origins_command"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["feature_id", "creation_command_id"],
            [
                "feature.manual_feature_identity_claims.feature_id",
                "feature.manual_feature_identity_claims.claimed_by_command_id",
            ],
            name=conv("fk_feature_creation_origins_claim"),
            ondelete="RESTRICT",
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        nullable=False,
    )
    origin_kind: Mapped[str] = mapped_column(Text, nullable=False)
    creation_command_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    creator_principal_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_actor: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    invoker_role: Mapped[str] = mapped_column(Text, nullable=False)
    procedure_definer: Mapped[str] = mapped_column(Text, nullable=False)


class FeatureRequestRow(Base):
    """M04의 immutable external submit와 admin-only resolution queue."""

    __tablename__ = "feature_requests"
    __table_args__ = (
        CheckConstraint(
            "submitted_by_principal = 'service:feature-request'",
            name=conv("ck_feature_requests_principal"),
        ),
        CheckConstraint(
            "jsonb_typeof(request_payload) = 'object' "
            "AND jsonb_typeof(request_payload -> 'kind') = 'string' "
            "AND request_payload ->> 'kind' IN ('place', 'event') "
            "AND jsonb_typeof(request_payload -> 'name') = 'string' "
            "AND nullif(btrim(request_payload ->> 'name'), '') IS NOT NULL "
            "AND char_length(request_payload ->> 'name') <= 200 "
            "AND jsonb_typeof(request_payload -> 'lon') = 'number' "
            "AND (request_payload ->> 'lon')::numeric BETWEEN 124 AND 132 "
            "AND jsonb_typeof(request_payload -> 'lat') = 'number' "
            "AND (request_payload ->> 'lat')::numeric BETWEEN 33 AND 39.5 "
            "AND jsonb_typeof(request_payload -> 'categories') = 'array' "
            "AND jsonb_array_length(request_payload -> 'categories') <= 10 "
            "AND NOT jsonb_path_exists(request_payload, "
            "'$.categories[*] ? (@.type() != \"string\")') "
            "AND (NOT request_payload ? 'note' OR ("
            "jsonb_typeof(request_payload -> 'note') = 'string' "
            "AND char_length(request_payload ->> 'note') <= 2000))",
            name=conv("ck_feature_requests_payload"),
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'exact_conflict')",
            name=conv("ck_feature_requests_status"),
        ),
        CheckConstraint(
            "(status = 'pending' AND resolved_at IS NULL AND resolved_by_actor IS NULL "
            "AND resolution_command_id IS NULL AND resolved_feature_id IS NULL "
            "AND rejection_reason IS NULL) "
            "OR (status IN ('approved', 'exact_conflict') AND resolved_at IS NOT NULL "
            "AND resolved_by_actor IS NOT NULL AND resolution_command_id IS NOT NULL "
            "AND resolved_feature_id IS NOT NULL AND rejection_reason IS NULL) "
            "OR (status = 'rejected' AND resolved_at IS NOT NULL "
            "AND resolved_by_actor IS NOT NULL AND resolution_command_id IS NOT NULL "
            "AND resolved_feature_id IS NULL "
            "AND nullif(btrim(rejection_reason), '') IS NOT NULL)",
            name=conv("ck_feature_requests_resolution"),
        ),
        UniqueConstraint(
            "resolution_command_id",
            name=conv("uq_feature_requests_resolution_command"),
        ),
        UniqueConstraint(
            "submission_command_id",
            name=conv("uq_feature_requests_submission_command"),
        ),
        ForeignKeyConstraint(
            ["submission_command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("feature_requests_submission_command_id_fkey"),
        ),
        ForeignKeyConstraint(
            ["resolution_command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("feature_requests_resolution_command_id_fkey"),
        ),
        ForeignKeyConstraint(
            ["resolved_feature_id"],
            ["feature.features.feature_id"],
            name=conv("feature_requests_resolved_feature_id_fkey"),
        ),
        {"schema": "ops"},
    )

    request_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    submitted_by_principal: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'service:feature-request'"),
    )
    request_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'")
    )
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    submission_command_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_actor: Mapped[str | None] = mapped_column(Text)
    resolution_command_id: Mapped[int | None] = mapped_column(BigInteger)
    resolved_feature_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    rejection_reason: Mapped[str | None] = mapped_column(Text)


# =============================================================================
# ops.manual_provider_dedup_* / feature reference reconciliation (T-VN-M05)
# =============================================================================


class ManualProviderDedupCaseRow(Base):
    """수동 Feature와 provider Feature의 immutable dedup episode evidence."""

    __tablename__ = "manual_provider_dedup_cases"
    __table_args__ = (
        CheckConstraint(
            "scorer_id = 'manual-provider-v1'",
            name=conv("ck_manual_provider_dedup_cases_scorer"),
        ),
        CheckConstraint(
            "manual_feature_row_revision >= 1 "
            "AND provider_feature_row_revision >= 1 "
            "AND distance_meters >= 0",
            name=conv("ck_manual_provider_dedup_cases_revisions"),
        ),
        CheckConstraint(
            "name_score BETWEEN 0 AND 1 AND spatial_score BETWEEN 0 AND 1 "
            "AND category_score BETWEEN 0 AND 1 AND total_score BETWEEN 0 AND 1",
            name=conv("ck_manual_provider_dedup_cases_scores"),
        ),
        CheckConstraint(
            "evidence_fingerprint ~ '^[0-9a-f]{64}$' "
            "AND scorer_input_sha256 ~ '^[0-9a-f]{64}$' "
            # 사본 도메인은 원본(source_records, 1~64 prefix 규약)과 같아야 한다
            # — 303 참조.
            "AND source_record_raw_payload_hash ~ '^[0-9a-f]{1,64}$'",
            name=conv("ck_manual_provider_dedup_cases_hashes"),
        ),
        CheckConstraint(
            "decision_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_manual_provider_dedup_cases_decision_fingerprint"),
        ),
        CheckConstraint(
            "jsonb_typeof(manual_feature_snapshot) = 'object' "
            "AND jsonb_typeof(provider_feature_snapshot) = 'object' "
            "AND jsonb_typeof(detector_causation) = 'object'",
            name=conv("ck_manual_provider_dedup_cases_json"),
        ),
        ForeignKeyConstraint(
            ["manual_feature_id"],
            ["feature.features.feature_id"],
            name=conv("fk_manual_provider_dedup_cases_manual_identity"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["provider_feature_id"],
            ["feature.features.feature_id"],
            name=conv("fk_manual_provider_dedup_cases_provider_identity"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["manual_feature_id", "manual_creation_command_id"],
            [
                "feature.feature_creation_origins.feature_id",
                "feature.feature_creation_origins.creation_command_id",
            ],
            name=conv("fk_manual_provider_dedup_cases_manual_origin"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["manual_feature_id", "manual_creation_command_id"],
            [
                "feature.manual_feature_identity_claims.feature_id",
                "feature.manual_feature_identity_claims.claimed_by_command_id",
            ],
            name=conv("fk_manual_provider_dedup_cases_manual_claim"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["provider_feature_id", "source_entity_key"],
            [
                "provider_sync.source_links.feature_id",
                "provider_sync.source_links.source_entity_key",
            ],
            name=conv("fk_manual_provider_dedup_cases_provider_link"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_entity_key", "source_record_key"],
            [
                "provider_sync.source_records.source_entity_key",
                "provider_sync.source_records.source_record_key",
            ],
            name=conv("fk_manual_provider_dedup_cases_source_record"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name=conv("fk_manual_provider_dedup_cases_provider_dataset"),
            ondelete="RESTRICT",
        ),
        Index(
            "idx_manual_provider_dedup_cases_manual_pending",
            "manual_feature_id",
            text("created_at DESC"),
        ),
        Index(
            "idx_manual_provider_dedup_cases_provider_pending",
            "provider_feature_id",
            text("created_at DESC"),
        ),
        # 재심 차단 조회가 이 세 값으로 들어간다(migration 305). 없으면 case가
        # 쌓일수록 후보 하나마다 전체 스캔이 된다.
        Index(
            "idx_manual_provider_dedup_cases_decision_fence",
            "manual_feature_id",
            "provider_feature_id",
            "decision_fingerprint",
        ),
        {"schema": "ops"},
    )

    case_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    manual_feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    manual_creation_command_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    manual_feature_row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider_feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    provider_feature_row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_record_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_record_raw_payload_hash: Mapped[str] = mapped_column(Text, nullable=False)
    source_head_observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    manual_feature_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    provider_feature_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    scorer_id: Mapped[str] = mapped_column(Text, nullable=False)
    scorer_input_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    name_score: Mapped[float] = mapped_column(Numeric(9, 8), nullable=False)
    spatial_score: Mapped[float] = mapped_column(Numeric(9, 8), nullable=False)
    category_score: Mapped[float] = mapped_column(Numeric(9, 8), nullable=False)
    total_score: Mapped[float] = mapped_column(Numeric(9, 8), nullable=False)
    distance_meters: Mapped[float] = mapped_column(Numeric(14, 3), nullable=False)
    evidence_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    #: 재심 차단 키(migration 305). `evidence_fingerprint`와 **다르다** — 그 지문은
    #: `row_revision`과 source head 관측 시각을 포함해 score와 무관한 patch 하나에도
    #: 달라지므로 차단에 쓸 수 없다. 여기에는 판정을 좌우하는 것만 들어간다.
    decision_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    detector_causation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class ManualProviderDedupResolutionRow(Base):
    """case별 유일한 immutable terminal resolution."""

    __tablename__ = "manual_provider_dedup_resolutions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('kept', 'merged', 'manual_retired', 'superseded')",
            name=conv("ck_manual_provider_dedup_resolutions_decision"),
        ),
        CheckConstraint(
            "(decision = 'superseded' AND command_id IS NULL AND actor IS NULL "
            "AND reason IS NULL AND superseded_by_case_id IS NOT NULL "
            "AND jsonb_typeof(detector_causation) = 'object') "
            "OR (decision IN ('kept', 'merged', 'manual_retired') "
            "AND command_id IS NOT NULL AND nullif(btrim(actor), '') IS NOT NULL "
            "AND nullif(btrim(reason), '') IS NOT NULL "
            "AND superseded_by_case_id IS NULL AND detector_causation IS NULL)",
            name=conv("ck_manual_provider_dedup_resolutions_causation"),
        ),
        UniqueConstraint("case_id", name=conv("uq_manual_provider_dedup_resolutions_case")),
        UniqueConstraint("command_id", name=conv("uq_manual_provider_dedup_resolutions_command")),
        ForeignKeyConstraint(
            ["case_id"],
            ["ops.manual_provider_dedup_cases.case_id"],
            name=conv("fk_manual_provider_dedup_resolutions_case"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("fk_manual_provider_dedup_resolutions_command"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["superseded_by_case_id"],
            ["ops.manual_provider_dedup_cases.case_id"],
            name=conv("fk_manual_provider_dedup_resolutions_superseded_case"),
            ondelete="RESTRICT",
        ),
        {"schema": "ops"},
    )

    resolution_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    case_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    command_id: Mapped[int | None] = mapped_column(BigInteger)
    actor: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    superseded_by_case_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    detector_causation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    resolved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class FeatureReferenceReconciliationEventRow(Base):
    """manual retire resolution의 immutable consumer delivery envelope."""

    __tablename__ = "feature_reference_reconciliation_events"
    __table_args__ = (
        CheckConstraint(
            "action IN ('rebind', 'detach')",
            name=conv("ck_feature_reference_reconciliation_events_action"),
        ),
        CheckConstraint(
            "payload_schema_version = 1 AND event_sha256 ~ '^[0-9a-f]{64}$' "
            "AND jsonb_typeof(event_payload) = 'object'",
            name=conv("ck_feature_reference_reconciliation_events_payload"),
        ),
        CheckConstraint(
            "old_feature_row_revision_before_transition >= 1 "
            "AND manual_retire_row_revision_after_transition >= 2",
            name=conv("ck_feature_reference_reconciliation_events_revisions"),
        ),
        CheckConstraint(
            "(action = 'rebind' AND replacement_feature_id IS NOT NULL "
            "AND replacement_feature_row_revision IS NOT NULL) "
            "OR (action = 'detach' AND replacement_feature_id IS NULL "
            "AND replacement_feature_row_revision IS NULL)",
            name=conv("ck_feature_reference_reconciliation_events_replacement"),
        ),
        UniqueConstraint(
            "resolution_id",
            name=conv("uq_feature_reference_reconciliation_events_resolution"),
        ),
        UniqueConstraint(
            "event_sequence",
            name=conv("uq_feature_reference_reconciliation_events_sequence"),
        ),
        # 448(ADR-121 R4): 사건 출처가 둘이다. 출처마다 생성 열에 FK를 건다 — case_id·
        # resolution_id 열과 payload 모양은 그대로다(MCST 출처는 batch_id·item_id를 싣는다).
        CheckConstraint(
            "origin_kind IN ('manual_provider_dedup', 'mcst_theme_transition')",
            name=conv("ck_feature_reference_reconciliation_events_origin"),
        ),
        ForeignKeyConstraint(
            ["manual_resolution_ref"],
            ["ops.manual_provider_dedup_resolutions.resolution_id"],
            name=conv("fk_feature_reference_reconciliation_events_manual_resolution"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["manual_case_ref"],
            ["ops.manual_provider_dedup_cases.case_id"],
            name=conv("fk_feature_reference_reconciliation_events_manual_case"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["mcst_batch_ref", "mcst_item_ref"],
            [
                "ops.mcst_theme_transition_items.batch_id",
                "ops.mcst_theme_transition_items.item_id",
            ],
            name=conv("fk_feature_reference_reconciliation_events_mcst_item"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("fk_feature_reference_reconciliation_events_command"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["manual_retire_transition_id"],
            ["feature.feature_state_transitions.transition_id"],
            name=conv("fk_feature_reference_reconciliation_events_transition"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["old_feature_id"],
            ["feature.features.feature_id"],
            name=conv("fk_feature_reference_reconciliation_events_old_identity"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["replacement_feature_id"],
            ["feature.features.feature_id"],
            name=conv("fk_feature_reference_reconciliation_events_replacement_identity"),
            ondelete="RESTRICT",
        ),
        Index("idx_feature_reference_reconciliation_events_sequence", "event_sequence"),
        {"schema": "ops"},
    )

    event_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    event_sequence: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), nullable=False
    )
    case_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    resolution_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    old_feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    old_feature_row_revision_before_transition: Mapped[int] = mapped_column(
        BigInteger, nullable=False
    )
    replacement_feature_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    replacement_feature_row_revision: Mapped[int | None] = mapped_column(BigInteger)
    manual_retire_transition_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    manual_retire_row_revision_after_transition: Mapped[int] = mapped_column(
        BigInteger, nullable=False
    )
    command_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payload_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    event_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    event_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    origin_kind: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'manual_provider_dedup'::text")
    )
    manual_case_ref: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        Computed(
            "CASE WHEN origin_kind = 'manual_provider_dedup' THEN case_id END", persisted=True
        ),
    )
    manual_resolution_ref: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        Computed(
            "CASE WHEN origin_kind = 'manual_provider_dedup' THEN resolution_id END",
            persisted=True,
        ),
    )
    mcst_batch_ref: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        Computed(
            "CASE WHEN origin_kind = 'mcst_theme_transition' THEN case_id END", persisted=True
        ),
    )
    mcst_item_ref: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        Computed(
            "CASE WHEN origin_kind = 'mcst_theme_transition' THEN resolution_id END",
            persisted=True,
        ),
    )


class McstThemeTransitionBatchRow(Base):
    """``ops.mcst_theme_transition_batches`` — ADR-121 R4 전환 실행 batch(448)."""

    __tablename__ = "mcst_theme_transition_batches"
    __table_args__ = (
        UniqueConstraint("command_id", name=conv("uq_mcst_theme_transition_batches_command")),
        UniqueConstraint(
            "plan_sha256",
            "batch_size",
            "batch_index",
            name=conv("uq_mcst_theme_transition_batches_plan_index"),
        ),
        CheckConstraint(
            "plan_sha256 ~ '^[0-9a-f]{64}$' AND batch_size > 0 AND batch_index >= 0 "
            "AND rule_version <> ''",
            name=conv("ck_mcst_theme_transition_batches_plan"),
        ),
        ForeignKeyConstraint(
            ["command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("fk_mcst_theme_transition_batches_command"),
            ondelete="RESTRICT",
        ),
        {"schema": "ops"},
    )

    batch_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    command_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    plan_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    rule_version: Mapped[str] = mapped_column(Text, nullable=False)
    batch_size: Mapped[int] = mapped_column(Integer, nullable=False)
    batch_index: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class McstThemeTransitionItemRow(Base):
    """``ops.mcst_theme_transition_items`` — 전환된 MCST Feature 하나(448). 되돌림 근거를 담는다."""

    __tablename__ = "mcst_theme_transition_items"
    __table_args__ = (
        UniqueConstraint("feature_id", name=conv("uq_mcst_theme_transition_items_feature")),
        UniqueConstraint(
            "batch_id", "item_id", name=conv("uq_mcst_theme_transition_items_batch_item")
        ),
        CheckConstraint(
            "action IN ('retire', 'attach', 'collapse')",
            name=conv("ck_mcst_theme_transition_items_action"),
        ),
        CheckConstraint(
            "(action = 'retire') = (target_feature_id IS NULL) "
            "AND (action = 'retire') = (merge_id IS NULL) "
            "AND (target_feature_id IS NULL OR target_feature_id <> feature_id)",
            name=conv("ck_mcst_theme_transition_items_target"),
        ),
        CheckConstraint(
            "old_row_revision >= 1 AND row_revision_after > old_row_revision",
            name=conv("ck_mcst_theme_transition_items_revisions"),
        ),
        CheckConstraint(
            "jsonb_typeof(before_state) = 'object' AND jsonb_typeof(evidence) = 'object'",
            name=conv("ck_mcst_theme_transition_items_json"),
        ),
        ForeignKeyConstraint(
            ["batch_id"],
            ["ops.mcst_theme_transition_batches.batch_id"],
            name=conv("fk_mcst_theme_transition_items_batch"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["feature_id"],
            ["feature.features.feature_id"],
            name=conv("fk_mcst_theme_transition_items_feature"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["target_feature_id"],
            ["feature.features.feature_id"],
            name=conv("fk_mcst_theme_transition_items_target"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["transition_id"],
            ["feature.feature_state_transitions.transition_id"],
            name=conv("fk_mcst_theme_transition_items_transition"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["merge_id"],
            ["ops.feature_merge_history.merge_id"],
            name=conv("fk_mcst_theme_transition_items_merge"),
            ondelete="RESTRICT",
        ),
        {"schema": "ops"},
    )

    item_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    batch_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    dataset_key: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    target_feature_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    old_row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    transition_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    row_revision_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    merge_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    before_state: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class FeatureReferenceReconciliationSubscriptionRow(Base):
    """service principal의 immutable reconciliation activation cursor."""

    __tablename__ = "feature_reference_reconciliation_subscriptions"
    __table_args__ = (
        CheckConstraint(
            "initial_event_sequence >= 0",
            name=conv("ck_ref_recon_subscriptions_initial_cursor"),
        ),
        CheckConstraint(
            "btrim(principal_id) <> '' AND char_length(principal_id) <= 200",
            name=conv("ck_feature_reference_reconciliation_subscriptions_principal"),
        ),
        {"schema": "ops"},
    )

    principal_id: Mapped[str] = mapped_column(Text, primary_key=True)
    initial_event_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    read_scope: Mapped[str] = mapped_column(Text, nullable=False)
    ack_scope: Mapped[str] = mapped_column(Text, nullable=False)
    activated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class FeatureReferenceReconciliationAckRow(Base):
    """principal별 event의 append-only local receipt acknowledgement."""

    __tablename__ = "feature_reference_reconciliation_acks"
    __table_args__ = (
        CheckConstraint(
            "event_sha256 ~ '^[0-9a-f]{64}$' "
            "AND local_receipt_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_feature_reference_reconciliation_acks_hashes"),
        ),
        UniqueConstraint(
            "command_id",
            name=conv("uq_feature_reference_reconciliation_acks_command"),
        ),
        ForeignKeyConstraint(
            ["event_id"],
            ["ops.feature_reference_reconciliation_events.event_id"],
            name=conv("fk_feature_reference_reconciliation_acks_event"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["principal_id"],
            ["ops.feature_reference_reconciliation_subscriptions.principal_id"],
            name=conv("fk_feature_reference_reconciliation_acks_principal"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["command_id"],
            ["ops.domain_commands.command_id"],
            name=conv("fk_feature_reference_reconciliation_acks_command"),
            ondelete="RESTRICT",
        ),
        {"schema": "ops"},
    )

    event_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    principal_id: Mapped[str] = mapped_column(Text, primary_key=True)
    event_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    local_receipt_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    command_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    acked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class FeatureReferenceReconciliationLeaseRow(Base):
    """strict prefix delivery의 mutable server-issued lease/fencing state."""

    __tablename__ = "feature_reference_reconciliation_leases"
    __table_args__ = (
        CheckConstraint(
            "acked_through_sequence >= 0 AND lease_epoch >= 0",
            name=conv("ck_feature_reference_reconciliation_leases_cursor"),
        ),
        ForeignKeyConstraint(
            ["principal_id"],
            ["ops.feature_reference_reconciliation_subscriptions.principal_id"],
            name=conv("fk_feature_reference_reconciliation_leases_principal"),
            ondelete="RESTRICT",
        ),
        {"schema": "ops"},
    )

    principal_id: Mapped[str] = mapped_column(Text, primary_key=True)
    acked_through_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    worker_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    lease_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


# =============================================================================
# feature.feature_{places,events,notices,routes,areas}  (T-VN-35 typed subtype)
# =============================================================================
#
# 배타 arc(표준 typed-subtype 패턴): 각 subtype은 kind 상수 CHECK를 갖고
# ``(feature_id, kind)`` 복합 FK로 core를 참조한다 — 한 feature는 최대 한
# subtype에만 존재하고(core kind는 단일 값), subtype 행이 있는 동안 core
# kind 변경이 FK 위반으로 막힌다. identity 사본 일치 FK
# ``fk_feature_*s_identity_pair``는 T-VN-39 재키(309)가 shadow 컬럼과 함께
# 영구 삭제했다 — 재키 뒤에는 결합축이 uuid ``feature_id`` 하나다.
#
# T-VN-35(ADR-086 결정 4): core ``detail``/``geom``은 0086에서 **제거됐다**.
# kind별 값의 정본은 subtype 테이블이고, 응답용 ``detail``/``geom``은
# public projection과 snapshot materializer가 core+subtype을 명시적으로 직접
# 조립한다. 별도 detail bridge view는 T-VN-34C에서 제거됐다.


def _subtype_table_args(kind: str, *extra: Any) -> tuple[Any, ...]:
    """subtype 공통 제약 — kind 상수 CHECK + 배타 arc FK."""
    table = f"feature_{kind}s"
    return (
        CheckConstraint(f"kind = '{kind}'", name=conv(f"ck_{table}_kind")),
        ForeignKeyConstraint(
            ["feature_id", "kind"],
            ["feature.features.feature_id", "feature.features.kind"],
            name=conv(f"fk_{table}_feature_kind"),
            ondelete="CASCADE",
        ),
        *extra,
        {"schema": "feature"},
    )


class _FeatureSubtypeBase(Base):
    """subtype 공통 identity 컬럼 (추상 — 테이블을 만들지 않는다)."""

    __abstract__ = True

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)


class FeaturePlaceRow(_FeatureSubtypeBase):
    """``feature.feature_places`` — place 전용 typed 컬럼 (dto ``PlaceDetail``)."""

    __tablename__ = "feature_places"
    __table_args__ = _subtype_table_args(
        "place",
        Index(
            "idx_feature_places_opening_hours",
            "feature_id",
            postgresql_where=text("business_hours IS NOT NULL"),
        ),
        Index(
            "idx_feature_places_transport_lines",
            literal_column("(facility_info #> '{transport_ref,lines}'::text[])").label("lines"),
            postgresql_using="gin",
            postgresql_ops={"lines": "jsonb_path_ops"},
            postgresql_where=text("(facility_info #> '{transport_ref,lines}'::text[]) IS NOT NULL"),
        ),
    )

    place_kind: Mapped[str] = mapped_column(String, nullable=False)
    phones: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    biz_number: Mapped[str | None] = mapped_column(String)
    license_date: Mapped[date | None] = mapped_column(Date)
    business_hours: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    facility_info: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    reviews_link: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class FeatureEventRow(_FeatureSubtypeBase):
    """``feature.feature_events`` — event 전용 typed 컬럼 (dto ``EventDetail``)."""

    __tablename__ = "feature_events"
    __table_args__ = _subtype_table_args(
        "event",
        CheckConstraint(
            "starts_on IS NULL OR ends_on IS NULL OR starts_on <= ends_on",
            name=conv("ck_feature_events_period"),
        ),
        Index(
            "idx_feature_events_period",
            "starts_on",
            "ends_on",
        ),
        Index(
            "idx_feature_events_opening_hours",
            "feature_id",
            postgresql_where=text("opening_hours IS NOT NULL"),
        ),
    )

    event_kind: Mapped[str] = mapped_column(String, nullable=False)
    starts_on: Mapped[date | None] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)
    timezone: Mapped[str] = mapped_column(
        String, nullable=False, server_default=text("'Asia/Seoul'")
    )
    opening_hours: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    venue_name: Mapped[str | None] = mapped_column(String)
    tel: Mapped[str | None] = mapped_column(String)
    content_id: Mapped[str | None] = mapped_column(String)
    content_type_id: Mapped[str | None] = mapped_column(String)
    area_code: Mapped[str | None] = mapped_column(String)
    sigungu_code: Mapped[str | None] = mapped_column(String)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class FeatureNoticeRow(_FeatureSubtypeBase):
    """``feature.feature_notices`` — notice 전용 typed 컬럼 (dto ``NoticeDetail``).

    ``valid_start_time``/``valid_end_time``이 typed timestamptz가 되면서
    read 필터의 ``detail->>'valid_end_time'`` 파싱(+ ``pg_input_is_valid``
    방어 cast)이 소멸한다 — 35D의 최대 실익. ``valid_during``은 두 시각에서
    파생되는 stored ``tstzrange``이며 발효 전 철회(``end < start``)를
    ``empty``로 표현한다(T-VN-37D).
    """

    __tablename__ = "feature_notices"
    __table_args__ = _subtype_table_args(
        "notice",
        CheckConstraint(
            "severity IS NULL OR severity BETWEEN 0 AND 5",
            name=conv("ck_feature_notices_severity"),
        ),
        Index(
            "idx_feature_notices_validity",
            "valid_end_time",
            "valid_start_time",
        ),
    )

    notice_type: Mapped[str] = mapped_column(String, nullable=False)
    severity: Mapped[int | None] = mapped_column(SmallInteger)
    valid_start_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_end_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_during: Mapped[Any] = mapped_column(
        TSTZRANGE,
        Computed(
            """
            CASE
                WHEN valid_start_time IS NULL AND valid_end_time IS NULL
                    THEN NULL::tstzrange
                WHEN valid_start_time IS NOT NULL
                     AND valid_end_time IS NOT NULL
                     AND valid_end_time < valid_start_time
                    THEN 'empty'::tstzrange
                ELSE tstzrange(valid_start_time, valid_end_time, '[)'::text)
            END
            """,
            persisted=True,
        ),
    )
    source_agency: Mapped[str | None] = mapped_column(String)
    officer_name: Mapped[str | None] = mapped_column(String)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class FeatureRouteGeometryRow(Base):
    """``feature.feature_route_geometries`` — route geometry 전용 relation (ADR-099 2단계).

    geometry가 route 행의 **98.5%**였다(43 kB 중 나머지가 633 B). 그리고
    `to_jsonb(route)`를 쓰는 곳이 셋이다 — causal seal, theme candidate의
    `candidate_input_hash` 계산, admin 후보 목록 API 응답(페이지당 N배).
    행을 좁히면 그 셋이 함께 줄어든다. (`match_evidence`는 detail을 담지 않는다 —
    초안의 "영구 저장" 서술은 2026-09-20 적대 리뷰가 정정했다.)

    **FK는 `feature.features`를 직접 가리킨다.** purge 증거 포획이
    `confrelid='feature.features'` 한 단계만 훑으므로, `feature_routes`에 매달면
    2단 CASCADE로 지워지되 복구점에 남지 않는다.
    """

    __tablename__ = "feature_route_geometries"
    __table_args__ = (
        CheckConstraint(
            "kind = 'route'", name=conv("ck_feature_route_geometries_kind")
        ),
        ForeignKeyConstraint(
            ["feature_id", "kind"],
            ["feature.features.feature_id", "feature.features.kind"],
            name=conv("fk_feature_route_geometries_feature_kind"),
            ondelete="CASCADE",
        ),
        Index(
            "idx_feature_route_geometries_geom_gist",
            "geom",
            postgresql_using="gist",
            postgresql_where=text("public_ready"),
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    geom: Mapped[Any] = mapped_column(
        Geometry("MULTILINESTRING", srid=4326, spatial_index=False), nullable=False
    )
    #: 공개 bbox 술어가 **조인 없이** partial GiST를 타려면 술어 컬럼이 geometry와
    #: 같은 행에 있어야 한다(ADR-086 결정 5). `sync_subtype_public_ready`가 민다.
    public_ready: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    #: 봉인이 보는 geometry 지문. **생성 컬럼**이라 동기화할 코드가 없고,
    #: 프로시저를 우회한 `UPDATE ... SET geom`까지 DB가 덮는다.
    #: `x_extension.digest`/`ST_AsEWKB`가 IMMUTABLE임을 실측으로 확인했다.
    geom_digest: Mapped[str | None] = mapped_column(
        Text,
        Computed(
            "encode(x_extension.digest(x_extension.st_asewkb(geom), 'sha256'::text),"
            " 'hex'::text)",
            persisted=True,
        ),
    )
    #: 저배율 집계(T-READ-10, migration 454)의 대표점·정확 범위. **생성 컬럼**이라 geom과
    #: 같은 행·같은 transaction에서 DB가 계산한다(동기화 코드 없음). 집계 SQL은 geometry가
    #: bbox 안에 완전히 들어 있으면 ``marker_point``(= ``ST_PointOnSurface(geom)``)를 그대로
    #: 쓰고 ``ST_Intersects``를 건너뛴다 — 종전에 요청마다 5.8만 개 geometry를 풀어 계산하던
    #: 값과 같은 식이다. 범위는 ``ST_XMin(geom)`` 등(좌표로 계산한 double, ``&&``의 float4
    #: 캐시 bbox가 아니다).
    marker_point: Mapped[Any | None] = mapped_column(
        Geometry("POINT", srid=4326, spatial_index=False),
        Computed("x_extension.st_pointonsurface(geom)", persisted=True),
    )
    geom_xmin: Mapped[float | None] = mapped_column(
        Double, Computed("x_extension.st_xmin((geom)::x_extension.box3d)", persisted=True)
    )
    geom_xmax: Mapped[float | None] = mapped_column(
        Double, Computed("x_extension.st_xmax((geom)::x_extension.box3d)", persisted=True)
    )
    geom_ymin: Mapped[float | None] = mapped_column(
        Double, Computed("x_extension.st_ymin((geom)::x_extension.box3d)", persisted=True)
    )
    geom_ymax: Mapped[float | None] = mapped_column(
        Double, Computed("x_extension.st_ymax((geom)::x_extension.box3d)", persisted=True)
    )


class FeatureRouteRow(_FeatureSubtypeBase):
    """``feature.feature_routes`` — route 전용 속성.

    geometry는 ADR-099 2단계에서 :class:`FeatureRouteGeometryRow`로 갔다. 이 행에
    남은 것은 비-공간 속성뿐이다.

    **"route 행이 있으면 geometry가 있다"**는 ADR-086의 `geom NOT NULL`이 지키던
    불변식이고, 이제 아래 DEFERRABLE FK가 그 자리를 대신한다. DEFERRABLE이어야
    하는 이유는 둘이다 — 재적재가 한 트랜잭션에 두 문장을 내고, purge CASCADE가
    중간 상태에서 잠시 위반이 된다.
    """

    __tablename__ = "feature_routes"
    __table_args__ = _subtype_table_args(
        "route",
        ForeignKeyConstraint(
            ["feature_id"],
            ["feature.feature_route_geometries.feature_id"],
            name="fk_feature_routes_geometry",
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    # Core 3축의 DB-owned derived projection. Runtime은 이 열을 직접 쓸 수 없다.
    public_ready: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    route_type: Mapped[str] = mapped_column(String, nullable=False)
    geometry_source: Mapped[str | None] = mapped_column(String)
    geometry_status: Mapped[str | None] = mapped_column(String)
    total_distance_meters: Mapped[Any | None] = mapped_column(Numeric)
    expected_duration_minutes: Mapped[int | None] = mapped_column(Integer)
    difficulty: Mapped[str | None] = mapped_column(String)
    begin_name: Mapped[str | None] = mapped_column(String)
    begin_address: Mapped[str | None] = mapped_column(String)
    end_name: Mapped[str | None] = mapped_column(String)
    end_address: Mapped[str | None] = mapped_column(String)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class FeatureAreaRow(_FeatureSubtypeBase):
    """``feature.feature_areas`` — area 전용 (geometry 정본이 여기로 이동)."""

    __tablename__ = "feature_areas"
    __table_args__ = _subtype_table_args(
        "area",
        Index(
            "idx_feature_areas_geom_gist",
            "geom",
            postgresql_using="gist",
            postgresql_where=text("public_ready"),
        ),
    )

    geom: Mapped[Any] = mapped_column(
        Geometry("MULTIPOLYGON", srid=4326, spatial_index=False), nullable=False
    )
    # Route와 같은 cross-relation index bridge; 독립 상태 정본이 아니다.
    public_ready: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    area_kind: Mapped[str] = mapped_column(String, nullable=False)
    boundary_source: Mapped[str | None] = mapped_column(String)
    area_square_meters: Mapped[Any | None] = mapped_column(Numeric)
    regulation_scope: Mapped[str | None] = mapped_column(String)
    administrative_office: Mapped[str | None] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class FeatureGeocodeStampRow(Base):
    """``feature.feature_geocode_stamps`` — 행별 지오코딩 스탬프(ADR-109 결정 1, migration 407).

    "이 Feature의 geo 유도 값은 어느 geo 데이터 지문(``geo_data_token``)으로 해석됐는가"를
    ``features`` **밖에** 둔다 — ``features`` 열로 두면 스탬프 갱신이 ``row_revision``을 전진시켜
    ETag·seal·PinVi cache target을 값 변화 없이 흔든다. 두 토큰은 NOT NULL이다(NULL 스탬프를
    만들지 않는다 — 스탬프 **부재**가 stale이다). 읽기·쓰기는
    ``infra/feature_geocode_stamp_repo.py``.
    """

    __tablename__ = "feature_geocode_stamps"
    __table_args__ = (
        CheckConstraint(
            "reverse_outcome IN ('called', 'geocoded', 'not_called')",
            name=conv("ck_feature_geocode_stamps_reverse_outcome"),
        ),
        CheckConstraint(
            "geo_version_token ~ '^dv1-[0-9a-f]{32}$'",
            name=conv("ck_feature_geocode_stamps_version_token"),
        ),
        CheckConstraint(
            "geo_data_token ~ '^dd1-[0-9a-f]{32}$'",
            name=conv("ck_feature_geocode_stamps_data_token"),
        ),
        ForeignKeyConstraint(
            ["feature_id"],
            ["feature.features.feature_id"],
            name=conv("fk_feature_geocode_stamps_feature"),
            ondelete="CASCADE",
        ),
        Index("idx_feature_geocode_stamps_data_token", "geo_data_token"),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    geo_version_token: Mapped[str] = mapped_column(Text, nullable=False)
    geo_data_token: Mapped[str] = mapped_column(Text, nullable=False)
    reverse_outcome: Mapped[str] = mapped_column(Text, nullable=False)
    stamped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


#: migration 436 CHECK의 공백 집합(Python ``str.isspace()``) — ``feature_repo``와 같은 값이다.
_SEARCH_ALIAS_WHITESPACE_SQL: Final[str] = (
    "("
    + " || ".join(
        f"chr({codepoint})"
        for codepoint in (
            0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x1C, 0x1D, 0x1E, 0x1F, 0x20, 0x85, 0xA0, 0x1680,
            0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009,
            0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000,
        )
    )
    + ")"
)  # fmt: skip


class FeatureSearchAliasRow(Base):
    """``feature.feature_search_aliases`` — 검색어 별칭(migration 436).

    ``alias``는 정규화한 검색어(NFC·공백 제거·소문자, ``feature_repo.search_alias_key``)이고
    ``canonical_name``은 그 검색어가 뜻하는 ``features.name``이다. ``/v1/features/search``가
    이름이 정확히 같은 공개 Feature를 맨 앞 순위로 더한다. Feature id가 아니라 이름을 담는
    이유는 migration 436 docstring에 있다. 식별자 별칭 ``feature_aliases``와는 다른 표다.
    """

    __tablename__ = "feature_search_aliases"
    __table_args__ = (
        CheckConstraint(
            "alias <> '' AND char_length(alias) <= 200 "
            f"AND alias = translate(alias, {_SEARCH_ALIAS_WHITESPACE_SQL}, '') "
            "AND alias = lower(alias) AND alias IS NFC NORMALIZED",
            name=conv("ck_feature_search_aliases_alias_key"),
        ),
        CheckConstraint(
            "canonical_name <> '' AND char_length(canonical_name) <= 500 "
            f"AND canonical_name = btrim(canonical_name, {_SEARCH_ALIAS_WHITESPACE_SQL}) "
            "AND canonical_name IS NFC NORMALIZED",
            name=conv("ck_feature_search_aliases_canonical_name"),
        ),
        {"schema": "feature"},
    )

    alias: Mapped[str] = mapped_column(Text, primary_key=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class FeatureSearchProminenceRow(Base):
    """``feature.feature_search_prominence`` — 검색 인지도(migration 451, 2026-11-11 P6).

    공개 place마다 0~9. 검색 순위의 마지막 자리(유사도보다 앞)다. 계산은
    ``infra.search_prominence_repo.refresh_search_prominence``가 하고 maintenance job이 부른다.
    ``feature.features`` FK는 두지 않는다(Feature 쓰기 경로와 잠금을 엮지 않는다).
    """

    __tablename__ = "feature_search_prominence"
    __table_args__ = (
        CheckConstraint(
            "prominence BETWEEN 0 AND 9",
            name=conv("ck_feature_search_prominence_range"),
        ),
        CheckConstraint(
            "dataset_count >= 0 AND heritage_items >= 0",
            name=conv("ck_feature_search_prominence_counts"),
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    prominence: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    dataset_count: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    heritage_items: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class PlaceWikipediaMatchRow(Base):
    """``feature.place_wikipedia_matches`` — 위키백과 보조 안내 매칭 판정·요약(migration 463,
    ADR-131).

    공개 place 하나에 한 행. 판정(``state``·``reason``·``match_method``·``evidence``)과 typed 요약
    (``summary`` — ``WikipediaVisitorSupplement``)을 함께 둔다. Dagster job
    ``place_wikipedia_supplements``가 쓰고 공개 상세가 읽는다. ``feature.features`` FK는 두지 않는다
    (451·455와 같다).
    """

    __tablename__ = "place_wikipedia_matches"
    __table_args__ = (
        CheckConstraint(
            "state IN ('matched', 'ambiguous', 'unmatched')",
            name=conv("ck_place_wikipedia_matches_state"),
        ),
        CheckConstraint(
            "reason ~ '^[a-z][a-z_]{1,47}$'",
            name=conv("ck_place_wikipedia_matches_reason"),
        ),
        CheckConstraint(
            "match_method IS NULL OR match_method IN ('identifier', 'exact_name')",
            name=conv("ck_place_wikipedia_matches_method"),
        ),
        CheckConstraint(
            "wikidata_qid IS NULL OR wikidata_qid ~ '^Q[1-9][0-9]{0,11}$'",
            name=conv("ck_place_wikipedia_matches_qid"),
        ),
        CheckConstraint(
            "state <> 'matched' OR (wikidata_qid IS NOT NULL AND article_title IS NOT NULL "
            "AND match_method IS NOT NULL)",
            name=conv("ck_place_wikipedia_matches_matched"),
        ),
        CheckConstraint(
            "CASE WHEN state = 'matched' THEN true "
            "WHEN reason IN ('qid_taken', 'qid_conflict') THEN "
            "state = 'ambiguous' AND wikidata_qid IS NOT NULL AND match_method IS NOT NULL "
            "ELSE wikidata_qid IS NULL AND article_title IS NULL AND match_method IS NULL END",
            name=conv("ck_place_wikipedia_matches_claim"),
        ),
        CheckConstraint(
            "article_title IS NULL OR (article_title <> '' AND char_length(article_title) <= 255)",
            name=conv("ck_place_wikipedia_matches_title"),
        ),
        CheckConstraint(
            "place_name <> '' AND char_length(place_name) <= 2000",
            name=conv("ck_place_wikipedia_matches_place_name"),
        ),
        CheckConstraint(
            "place_fingerprint ~ '^[0-9a-f]{32}$'",
            name=conv("ck_place_wikipedia_matches_fingerprint"),
        ),
        CheckConstraint(
            "rule_version ~ '^wikipedia-match-v[1-9][0-9]{0,3}$'",
            name=conv("ck_place_wikipedia_matches_rule"),
        ),
        CheckConstraint(
            "(summary IS NULL) = (revision_id IS NULL) "
            "AND (summary IS NULL) = (summary_fetched_at IS NULL) "
            "AND (summary IS NULL) = (revision_timestamp IS NULL) "
            "AND (summary IS NULL OR (state = 'matched' AND jsonb_typeof(summary) = 'object' "
            "AND summary ->> 'source' = 'wikipedia' "
            "AND starts_with(summary ->> 'source_url', 'https://ko.wikipedia.org/') "
            "AND starts_with(summary ->> 'revision_url', 'https://ko.wikipedia.org/')))",
            name=conv("ck_place_wikipedia_matches_summary"),
        ),
        CheckConstraint(
            "summary IS NULL OR octet_length(summary::text) <= 65536",
            name=conv("ck_place_wikipedia_matches_summary_size"),
        ),
        CheckConstraint(
            "revision_id IS NULL OR revision_id > 0",
            name=conv("ck_place_wikipedia_matches_revision"),
        ),
        CheckConstraint(
            "jsonb_typeof(evidence) = 'object'",
            name=conv("ck_place_wikipedia_matches_evidence"),
        ),
        CheckConstraint(
            "octet_length(evidence::text) <= 65536",
            name=conv("ck_place_wikipedia_matches_evidence_size"),
        ),
        CheckConstraint(
            "state = 'matched' "
            "OR (demotion_observed_at IS NULL AND empty_intro_observed_at IS NULL)",
            name=conv("ck_place_wikipedia_matches_pending"),
        ),
        Index(
            "uq_place_wikipedia_matches_matched_qid",
            "wikidata_qid",
            unique=True,
            postgresql_where=text("state = 'matched'"),
        ),
        Index(
            "ix_place_wikipedia_matches_claimed_qid",
            "wikidata_qid",
            postgresql_where=text("wikidata_qid IS NOT NULL"),
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    match_method: Mapped[str | None] = mapped_column(Text, nullable=True)
    wikidata_qid: Mapped[str | None] = mapped_column(Text, nullable=True)
    article_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    place_name: Mapped[str] = mapped_column(Text, nullable=False)
    place_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    rule_version: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    revision_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    revision_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    summary_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    demotion_observed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    empty_intro_observed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    recheck_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class PlaceWikipediaBlockRow(Base):
    """``feature.place_wikipedia_blocks`` — 관리자가 막은 (장소, 위키데이터 QID) 매칭(migration 463,
    ADR-131 §4).

    판정(후보에서 뺌)·기록(그 QID로 ``matched`` 금지)·공개 읽기(즉시 숨김)가 모두 지킨다. 넣기는
    SQL이다(``docs/runbooks/wikipedia-supplements.md``). FK는 두지 않는다(판정 표와 같다).
    """

    __tablename__ = "place_wikipedia_blocks"
    __table_args__ = (
        CheckConstraint(
            "wikidata_qid ~ '^Q[1-9][0-9]{0,11}$'",
            name=conv("ck_place_wikipedia_blocks_qid"),
        ),
        CheckConstraint(
            "btrim(reason) <> '' AND char_length(reason) <= 500",
            name=conv("ck_place_wikipedia_blocks_reason"),
        ),
        CheckConstraint(
            "btrim(blocked_by) <> '' AND char_length(blocked_by) <= 200",
            name=conv("ck_place_wikipedia_blocks_by"),
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    wikidata_qid: Mapped[str] = mapped_column(Text, primary_key=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    blocked_by: Mapped[str] = mapped_column(Text, nullable=False)
    blocked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class PlaceGalleryImageRow(Base):
    """``feature.place_gallery_images`` — 관광사진 장소 이미지(ADR-130).

    migration은 ``place_gallery_images`` revision이다(번호는 머지 순서로 정해진다).

    한국관광공사 관광사진 갤러리 사진 ↔ 공개 place 매칭 결과다. Feature 밖 파생 표라 원천 소유
    ``visitor_info``를 건드리지 않고, 공개 상세가 읽을 때 ``visitor_info.images`` 뒤에 잇는다.
    갱신은 ``infra.place_gallery_repo.replace_place_gallery_images``(전량 교체)가 한다.
    ``feature.features`` FK는 두지 않는다(검색 인지도 표와 같다).
    """

    __tablename__ = "place_gallery_images"
    __table_args__ = (
        CheckConstraint(
            "position BETWEEN 0 AND 29",
            name=conv("ck_place_gallery_images_position"),
        ),
        CheckConstraint(
            "image_url ~ '^https?://'",
            name=conv("ck_place_gallery_images_url"),
        ),
        CheckConstraint(
            "photography_month IS NULL OR photography_month ~ '^[0-9]{6}$'",
            name=conv("ck_place_gallery_images_month"),
        ),
        CheckConstraint(
            "jsonb_typeof(match_evidence) = 'object'",
            name=conv("ck_place_gallery_images_evidence"),
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    gallery_content_id: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    image_url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    photographer: Mapped[str | None] = mapped_column(Text)
    photography_month: Mapped[str | None] = mapped_column(Text)
    photography_location: Mapped[str | None] = mapped_column(Text)
    source_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    match_rule: Mapped[str] = mapped_column(Text, nullable=False)
    match_evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    refreshed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class PlaceSupplementRow(Base):
    """``feature.place_supplements`` — 이미 있는 장소에 붙이는 다른 기관의 자료.

    새 장소를 만들지 않고 원천 소유 값도 바꾸지 않는다. 못 붙인 행도 까닭과 함께 남긴다.
    갱신은 ``infra.place_supplement_repo``가 자료마다 통째로 바꾼다.
    """

    __tablename__ = "place_supplements"
    __table_args__ = (
        PrimaryKeyConstraint("dataset_key", "source_key", name=conv("pk_place_supplements")),
        CheckConstraint(
            "state IN ('attached', 'ambiguous', 'unattached') "
            "AND (state = 'attached') = (cardinality(feature_ids) > 0)",
            name=conv("ck_place_supplements_state"),
        ),
        CheckConstraint(
            "jsonb_typeof(payload) = 'object' AND jsonb_typeof(match_evidence) = 'object'",
            name=conv("ck_place_supplements_payload"),
        ),
        CheckConstraint(
            "source_url IS NULL OR source_url ~ '^https?://'",
            name=conv("ck_place_supplements_url"),
        ),
        Index("ix_place_supplements_features", "feature_ids", postgresql_using="gin"),
        Index("ix_place_supplements_state", "dataset_key", "state", "source_key"),
        {"schema": "feature"},
    )

    dataset_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    feature_ids: Mapped[list[str]] = mapped_column(
        ARRAY(UUID(as_uuid=False)), nullable=False, server_default=text("'{}'::uuid[]")
    )
    match_evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reference_date: Mapped[date | None] = mapped_column(Date)
    source_url: Mapped[str | None] = mapped_column(Text)
    is_ready: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    geom: Mapped[str | None] = mapped_column(
        Geometry("MULTIPOLYGON", srid=4326, spatial_index=False)
    )
    refreshed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


provider_credentials = provider_key_table(
    Base.metadata, name="provider_credentials", schema="ops"
)
"""관리 화면에서 저장한 외부 서비스 API 키(migration 484·488). 값은 암호문만 둔다."""


class ProviderCredentialEventRow(Base):
    """외부 서비스 API 키를 바꾼 기록(migration 484). 이름과 동작만 남긴다."""

    __tablename__ = "provider_credential_events"
    __table_args__ = (
        PrimaryKeyConstraint("event_id", name=conv("pk_provider_credential_events")),
        CheckConstraint(
            "action IN ('set', 'clear', 'rotate')",
            name=conv("ck_provider_credential_events_action"),
        ),
        Index("ix_provider_credential_events_occurred", text("occurred_at DESC")),
        {"schema": "ops"},
    )

    event_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class PinviEnrichmentRow(Base):
    """철회 뒤에도 마지막 수신 판을 보존한다."""

    __tablename__ = "pinvi_enrichments"
    __table_args__ = (
        PrimaryKeyConstraint(name=conv("pinvi_enrichments_pkey")),
        CheckConstraint(
            "revision BETWEEN 1 AND 9007199254740991", name=conv("pinvi_enrichments_revision_check")
        ),
        CheckConstraint("jsonb_typeof(data) = 'object'", name=conv("pinvi_enrichments_data_check")),
        CheckConstraint(
            "data IS NOT NULL OR category_code IS NULL", name=conv("pinvi_enrichments_check")
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "feature.features.feature_id",
            name="pinvi_enrichments_feature_id_fkey",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    category_code: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class PlaceAiResearchRow(Base):
    """Pinvi가 요청한 장소별 조사 상태와 결과(migration 479)."""

    __tablename__ = "place_ai_research"
    __table_args__ = (
        PrimaryKeyConstraint(name=conv("place_ai_research_pkey")),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name=conv("place_ai_research_status_check"),
        ),
        CheckConstraint(
            "attempts BETWEEN 0 AND 3",
            name=conv("place_ai_research_attempts_check"),
        ),
        CheckConstraint(
            "jsonb_typeof(result) = 'object'",
            name=conv("place_ai_research_result_check"),
        ),
        CheckConstraint(
            "(status = 'running') = (claim_id IS NOT NULL)",
            name=conv("place_ai_research_check"),
        ),
        Index(
            "ix_place_ai_due",
            "available_at",
            "feature_id",
            postgresql_where=text("status IN ('queued','running')"),
        ),
        Index("ix_place_ai_recent", text("updated_at DESC"), "feature_id"),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "feature.features.feature_id",
            name="place_ai_research_feature_id_fkey",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    # 479의 OWNED BY 시퀀스는 Alembic이 SERIAL로 인식하므로 server_default를 중복 선언하지 않는다.
    revision: Mapped[int] = mapped_column(
        BigInteger, Sequence("place_ai_revision", schema="feature"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    claim_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    source_revision: Mapped[int | None] = mapped_column(BigInteger)
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    result: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    error_code: Mapped[str | None] = mapped_column(Text)


class PlaceAiPhotoRow(Base):
    """장소 조사에 속하는 사진과 출처(migration 479). 원천 사진과 별도로 보관한다."""

    __tablename__ = "place_ai_photos"
    __table_args__ = (
        PrimaryKeyConstraint(name=conv("place_ai_photos_pkey")),
        UniqueConstraint("feature_id", "position", name="place_ai_photos_feature_id_position_key"),
        CheckConstraint(
            "position BETWEEN 0 AND 4",
            name=conv("place_ai_photos_position_check"),
        ),
        CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name=conv("place_ai_photos_content_type_check"),
        ),
        CheckConstraint(
            "octet_length(content) BETWEEN 1 AND 5242880",
            name=conv("place_ai_photos_content_check"),
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "feature.place_ai_research.feature_id",
            name="place_ai_photos_feature_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKey(
            "feature.features.feature_id",
            name="fk_place_ai_photos_feature",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    photo_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    caption: Mapped[str | None] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class FeatureClusterPointRow(Base):
    """``feature.feature_cluster_points`` — 저배율 집계 전용 좁은 표(migration 455, T-READ-10).

    Feature 하나에 한 행. ``features`` 몫(kind·category·지역 코드·coord·공개 3축 곱 ``public``)과
    geometry 몫(``marker_point``·``geom_xmin``…)은 DB trigger가 **같은 transaction에서** 맞춘다 —
    애플리케이션은 쓰지 않는다(런타임 권한은 SELECT뿐). FK는 두지 않는다(purge 증거 포획이
    ``features`` 자식을 훑는다). 읽는 곳은 ``feature_repo``의 bbox 묶음·목록 조회다.
    """

    __tablename__ = "feature_cluster_points"
    __table_args__ = (
        Index(
            "idx_feature_cluster_points_coord_gist",
            "coord",
            postgresql_using="gist",
            postgresql_where=text("public AND kind NOT IN ('route', 'area', 'notice')"),
        ),
        Index(
            "idx_feature_cluster_points_notice_coord_gist",
            "coord",
            postgresql_using="gist",
            postgresql_where=text("public AND kind = 'notice' AND coord IS NOT NULL"),
        ),
        Index(
            "idx_feature_cluster_points_page",
            "feature_id",
            postgresql_include=["coord", "kind", "category"],
            postgresql_where=text("public"),
        ),
        Index(
            "idx_feature_cluster_points_kind_category",
            "kind",
            "category",
            postgresql_where=text("public"),
        ),
        Index(
            "idx_feature_cluster_points_bounds_gist",
            "geom_bounds",
            postgresql_using="gist",
            postgresql_where=text("public AND kind IN ('route', 'area')"),
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)
    sido_code: Mapped[str | None] = mapped_column(String(2))
    sigungu_code: Mapped[str | None] = mapped_column(String(5))
    legal_dong_code: Mapped[str | None] = mapped_column(String(10))
    coord: Mapped[Any | None] = mapped_column(
        Geometry("POINT", srid=4326, spatial_index=False)
    )
    public: Mapped[bool] = mapped_column(Boolean, nullable=False)
    marker_point: Mapped[Any | None] = mapped_column(
        Geometry("POINT", srid=4326, spatial_index=False)
    )
    geom_xmin: Mapped[float | None] = mapped_column(Double)
    geom_xmax: Mapped[float | None] = mapped_column(Double)
    geom_ymin: Mapped[float | None] = mapped_column(Double)
    geom_ymax: Mapped[float | None] = mapped_column(Double)
    #: 정확 범위의 사각형 — bbox와 겹치는 route/area 후보를 GiST로 찾는다(생성 컬럼).
    geom_bounds: Mapped[Any | None] = mapped_column(
        Geometry("POLYGON", srid=4326, spatial_index=False),
        Computed(
            "x_extension.st_makeenvelope(geom_xmin, geom_ymin, geom_xmax, geom_ymax, 4326)",
            persisted=True,
        ),
    )


class FeaturePrimarySourceRow(Base):
    """``feature.feature_primary_sources`` — Feature의 대표 원천(migration 459, ADR-125).

    Feature 하나에 한 행. 규칙의 정의는 view ``feature.feature_primary_source_rule``(primary
    연결 중 가장 먼저 붙은 것) 하나이고, 이 표는 그 결과를 DB trigger가 **같은 transaction에서**
    유지한 사본이다 — 애플리케이션은 쓰지 않는다(런타임 권한은 SELECT뿐). 원천이 없으면 세
    열이 모두 NULL이다. ``provider``는 ``provider_datasets.provider``(불변 식별)의 사본이고 정렬
    색인을 위해 둔다. FK는 두지 않는다(455와 같은 이유).
    """

    __tablename__ = "feature_primary_sources"
    __table_args__ = (
        CheckConstraint(
            "(source_entity_key IS NULL) = (provider_dataset_id IS NULL) "
            "AND (provider_dataset_id IS NULL) = (provider IS NULL)",
            name=conv("ck_feature_primary_sources_shape"),
        ),
        # 관리자 ``sort=provider`` keyset — 식은 ``admin_feature_repo``의 정렬 키와 같다.
        Index(
            "idx_feature_primary_sources_provider_keyset",
            text("COALESCE(provider, ''::text)"),
            "feature_id",
        ),
        # 관리자 ``provider_dataset_id`` 필터.
        Index(
            "idx_feature_primary_sources_dataset",
            "provider_dataset_id",
            "feature_id",
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    source_entity_key: Mapped[str | None] = mapped_column(Text)
    provider_dataset_id: Mapped[int | None] = mapped_column(BigInteger)
    provider: Mapped[str | None] = mapped_column(Text)


class FeatureSecondarySourceFieldsRow(Base):
    """``feature.feature_secondary_source_fields`` — 비대표 원천의 마지막 field 관측(462, ADR-133).

    Feature의 base field는 대표 원천(:class:`FeaturePrimarySourceRow`)만 쓴다. 같은 Feature에
    붙은 다른 원천의 관측은 provider patch payload 모양 그대로(field 단위 병합) 여기 남는다 —
    보조 원천의 ``visitor_info``(``field_values -> 'place.facility_info' -> 'visitor_info'``)와
    대표가 바뀔 때의 재투영 원천이다. 쓰기는 DB procedure·trigger뿐이다(런타임 권한은 SELECT).
    연결(``source_links`` PK)이 사라지면 같이 지워지고, 병합이 연결을 옮기면 따라간다.
    """

    __tablename__ = "feature_secondary_source_fields"
    __table_args__ = (
        CheckConstraint(
            "jsonb_typeof(field_values) = 'object' "
            "AND jsonb_typeof(geometry_wkt) = 'object' "
            "AND btrim(source_raw_payload_hash) <> ''",
            name=conv("ck_feature_secondary_source_fields_shape"),
        ),
        ForeignKeyConstraint(
            ["feature_id", "source_entity_key"],
            [
                "provider_sync.source_links.feature_id",
                "provider_sync.source_links.source_entity_key",
            ],
            name=conv("fk_feature_secondary_source_fields_link"),
            ondelete="CASCADE",
            onupdate="CASCADE",
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    source_entity_key: Mapped[str] = mapped_column(Text, primary_key=True)
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_record_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_raw_payload_hash: Mapped[str] = mapped_column(Text, nullable=False)
    field_values: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    geometry_wkt: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class FeatureBaseReprojectionQueueRow(Base):
    """``feature.feature_base_reprojection_queue`` — 대표 원천이 바뀐 Feature(462, ADR-133).

    ``feature_primary_sources``의 대표가 다른 원천으로 바뀌면 DB 행 trigger가 넣고, protocol gate
    P를 쥔 writer가 ``feature.drain_feature_base_reprojection``으로 비우며 base를 새 대표의 관측으로
    다시 투영한다. 항목마다 서브트랜잭션이라 실패한 항목은 ``attempts``·``last_error``·
    ``last_failed_at``을 남기고 남는다(5회면 보류, 하루 뒤 재시도). 런타임 권한은 없다(procedure만).
    """

    __tablename__ = "feature_base_reprojection_queue"
    __table_args__ = (
        CheckConstraint(
            "attempts >= 0 "
            "AND (attempts = 0) = (last_failed_at IS NULL) "
            "AND (last_failed_at IS NULL) = (last_error IS NULL)",
            name=conv("ck_feature_base_reprojection_queue_failure"),
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RepresentativeSourcePriorityRow(Base):
    """``feature.representative_source_priorities`` — 범주별 대표 원천 우선순위(471, ADR-133 개정).

    범주 ``category``에서 이 dataset의 살아 있는 primary를 "가장 먼저 붙은 것" 규칙보다 먼저 대표로
    고른다(``priority``가 클수록 먼저). ``scope='dataset'``이면 그 dataset이 그 범주만 싣는 원천이라
    Feature의 현재 범주와 무관하게, ``feature_category``면 Feature의 현재 ``category``가 맞을 때만.
    규칙의 정의는 view ``feature.feature_primary_source_rule``이다. 쓰기는
    migration뿐이다(런타임 권한 SELECT) — 행을
    바꾸면 대표 재계산·재투영이 함께 돌아야 한다. 첫 행: 해수욕장(``01050100``) × 해양수산부
    ``khoa_beaches``(소유자 결정 2026-12-04).
    """

    __tablename__ = "representative_source_priorities"
    __table_args__ = (
        CheckConstraint(
            "category ~ '^[0-9]{8}$' AND priority > 0 "
            "AND scope IN ('dataset', 'feature_category') AND btrim(reason) <> ''",
            name=conv("ck_representative_source_priorities_shape"),
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name=conv("fk_representative_source_priorities_dataset"),
        ),
        {"schema": "feature"},
    )

    category: Mapped[str] = mapped_column(Text, primary_key=True)
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class PlaceAttributeRow(Base):
    """``feature.place_attributes`` — 공개 장소 속성 catalog(ADR-121, migration 446).

    속성은 별도 상태가 아니다 — Feature에 걸린 ``primary``/``enrichment`` link의
    (dataset, entity 유형)이 :class:`DatasetPlaceAttributeRow`로 이 코드에 묶여 있으면 그
    Feature가 이 속성을 가진다.
    """

    __tablename__ = "place_attributes"
    __table_args__ = (
        CheckConstraint(
            "attribute_code ~ '^[a-z][a-z0-9_]{1,47}$'",
            name=conv("ck_place_attributes_code"),
        ),
        CheckConstraint(
            "label_ko <> '' AND char_length(label_ko) <= 100",
            name=conv("ck_place_attributes_label"),
        ),
        CheckConstraint(
            "attribute_group IN ('companion', 'accessibility', 'bookstore', 'cuisine')",
            name=conv("ck_place_attributes_group"),
        ),
        CheckConstraint(
            "visibility IN ('public', 'admin_only')",
            name=conv("ck_place_attributes_visibility"),
        ),
        {"schema": "feature"},
    )

    attribute_code: Mapped[str] = mapped_column(Text, primary_key=True)
    label_ko: Mapped[str] = mapped_column(Text, nullable=False)
    attribute_group: Mapped[str] = mapped_column(Text, nullable=False)
    visibility: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'public'::text")
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class DatasetPlaceAttributeRow(Base):
    """``feature.dataset_place_attributes`` — (dataset, entity 유형) → 속성(ADR-121)."""

    __tablename__ = "dataset_place_attributes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_dataset_place_attributes_provider_dataset",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["attribute_code"],
            ["feature.place_attributes.attribute_code"],
            name="fk_dataset_place_attributes_attribute_code_place_attributes",
            ondelete="CASCADE",
        ),
        {"schema": "feature"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_entity_type: Mapped[str] = mapped_column(Text, primary_key=True)
    attribute_code: Mapped[str] = mapped_column(Text, primary_key=True)


class ThemeAttachDecisionRow(Base):
    """``provider_sync.theme_attach_decisions`` — apply 모드 MCST 적재의 행별 붙임 판정(ADR-121).

    근거 보관용이다 — 속성의 정본은 source link다. dataset별 snapshot과 같이 움직인다.
    """

    __tablename__ = "theme_attach_decisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_theme_attach_decisions_provider_dataset_id_provider_datasets",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "state IN ('owner', 'matched', 'sticky', 'redirected', 'created', "
            "'ambiguous', 'unresolved')",
            name=conv("ck_theme_attach_decisions_state"),
        ),
        CheckConstraint(
            "(state IN ('ambiguous', 'unresolved')) = (target_feature_id IS NULL)",
            name=conv("ck_theme_attach_decisions_target"),
        ),
        CheckConstraint(
            "jsonb_typeof(evidence) = 'object'",
            name=conv("ck_theme_attach_decisions_evidence"),
        ),
        {"schema": "provider_sync"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    natural_key: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    target_feature_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    rule_version: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ThemeAttachWatermarkRow(Base):
    """``provider_sync.theme_attach_watermarks`` — dataset별 마지막 apply 워터마크(alembic 473).

    F1의 MCST 면제 경계다(T-F1-APPLY-WATERMARK). 판정 행과 따로 있어 판정이 지워져도 남는다.
    ``last_applied_at``은 ``source_entities.last_seen_at``과 같은 시계다.
    """

    __tablename__ = "theme_attach_watermarks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_theme_attach_watermarks_provider_datasets",
            ondelete="CASCADE",
        ),
        {"schema": "provider_sync"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    last_applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class FeatureAliasRow(Base):
    """``feature.feature_aliases`` — legacy ``f_*`` alias 보존 (T-VN-32A, ADR-068 결정 3).

    T-VN-39 재키(309) 이후 구조: 결합축은 ``feature_id``(uuid FK) 하나이고
    legacy ``f_*`` 문자열은 ``alias``(text)에만 남는다 — shadow ``feature_uuid``
    사본과 그것을 고정하던 identity 사본 일치 FK·CHECK는 영구 삭제됐다.
    컬럼·제약 이름은 freeze
    ``contracts/vnext/target-schema-v1.sql`` §4의 대응물과 정합한다
    (``pk_feature_aliases`` / ``fk_feature_aliases_feature`` /
    ``ck_feature_aliases_alias_canonical`` / ``ck_feature_aliases_kind_canonical`` /
    ``idx_feature_aliases_feature``).

    freeze가 미정으로 남긴 3건은 T-VN-32A가 결정했다 (alembic 0079 docstring):

    - alias_kind 값 집합 — 닫힌 CHECK ``('legacy_feature_id')``
    - FK ON DELETE — ``CASCADE`` (alias는 파생값·재계산 가능)
    - backfill generator — ``uuid5(FEATURE_UUID_NAMESPACE, feature_id)``

    **alias는 "모든 Feature의 두 번째 이름"이 아니라 바깥에서 이 Feature를 가리킨
    적이 있는 주소의 등록부다** (ADR-098 결정 6). 행 생성은 0079 AFTER INSERT
    트리거(``trg_features_legacy_alias``)가 Feature 전수에 대해 맡았으나 309가 그
    트리거를 영구 삭제했고, 재키 뒤 alias를 발급하는 주체는 둘뿐이다:

    1. 이전 세대가 **실제로 발행했던** ``f_*``를 옮겨 싣는 backfill,
    2. provider 생성 경로 ``feature.create_provider_feature_with_initial_state``
       — Feature INSERT와 같은 transaction에서 명시적으로 넣는다
       (``_309_create_provider_feature_with_initial_state.sql``; alias INSERT는
       core CALL **뒤**에 있다 — 앞에 두면 FK가 즉시 검사되어 신규 provider
       Feature마다 23503이 난다).

    **admin 수동·요청 승인·큐레이션·core 경로가 만든 Feature는 alias를 갖지 않으며
    그것이 정상 상태다** — 결손이 아니다. 근거는 정보량이다: provider ``f_*``는
    ``sha1(bjd|kind|category|source_type|natural_key)``라 provider 레코드를 가진
    제3자가 Map을 본 적 없어도 계산할 수 있는 주소이고, 재분류로 값이 바뀌어도 옛
    주소가 alias로 남아 구 URL이 산다. 반면 manual ``f_*``는
    ``sha1(…|manual::{서버가 방금 발급한 UUIDv7})``이라 **정본 키의 순수 함수**다 —
    밖에서 계산할 수 없고, 계산할 수 있는 사람은 이미 정본 키를 쥐고 있으며, uuid는
    드리프트하지 않으므로 "재분류마다 alias가 는다"는 이득이 원리적으로 없다.
    ADR-068 결정 3 원문("**기존** ``f_*`` 값은 … 보존한다")은 **보존 규칙이지 발급
    규칙이 아니다**.
    """

    __tablename__ = "feature_aliases"
    __table_args__ = (
        CheckConstraint(
            "alias <> '' AND alias = btrim(alias)",
            name=conv("ck_feature_aliases_ck_feature_aliases_alias_canonical"),
        ),
        CheckConstraint(
            "alias_kind <> '' AND alias_kind = btrim(alias_kind)",
            name=conv("ck_feature_aliases_ck_feature_aliases_kind_canonical"),
        ),
        CheckConstraint(
            "alias_kind IN ('legacy_feature_id')",
            name=conv("ck_feature_aliases_ck_feature_aliases_alias_kind"),
        ),
        # 309 `_COLLATERAL_RECREATE`. 삭제된 `ck_feature_aliases_legacy_identity`
        # (`alias = feature_id`)의 자리를 값 관계가 아니라 **형태**로 받는다 —
        # legacy alias는 `make_feature_id` 산출물
        # (`f_{bjd|global}_{kind[0]}_{sha1[:16]}`)만 담고 uuid 표기는 이 형태에
        # 걸리지 않으므로 "정본 키를 alias로 되풀이하지 않는다"가 DB 층에서
        # 강제된다. bjd 자리가 `.+`인 것은 의도다 — `make_feature_id`는 `bjd_code`를
        # 검증하지 않아 밑줄 섞인 값이 원리적으로 가능하고, `[^_]+`로 조이면 그런
        # provider 하나가 전량 23514로 멎는다.
        #
        # `conv()`는 접두를 **붙이는** 것이 아니라 naming_convention 적용을 **막는**
        # 마커다. 리터럴 이름을 주면 이 metadata의 `ck_%(table_name)s_%(constraint_name)s`가
        # 덧붙어 `ck_feature_aliases_ck_feature_aliases_legacy_alias_shape`가 되고,
        # 309 `_COLLATERAL_RECREATE`가 DB에 만드는 이름과 글자 단위로 어긋난다.
        # 위 3건이 이중 접두인 것은 conv 때문이 아니라, 컨벤션에 이미 걸려 이중이 된
        # DB 이름을 conv로 그대로 고정하고 있기 때문이다.
        CheckConstraint(
            "alias_kind <> 'legacy_feature_id' "
            "OR alias ~ '^f_.+_[a-z]_[0-9a-f]{16}$'",
            name=conv("ck_feature_aliases_legacy_alias_shape"),
        ),
        # identity 사본 일치 FK(``fk_feature_aliases_identity_pair``)와
        # ``ck_feature_aliases_legacy_identity``(``alias = feature_id``)는 309가
        # 영구 삭제했다 — ``feature_id``가 uuid가 되어 text ``alias``와 비교할
        # 연산자가 없고, legacy 키가 업무키가 아니라는 것이 재키의 요지다.
        Index("idx_feature_aliases_feature", "feature_id"),
        # 447(#1475) — admin 부분 검색의 legacy ``f_*`` 조각 갈래.
        Index(
            "idx_feature_aliases_alias_trgm",
            "alias",
            postgresql_using="gin",
            postgresql_ops={"alias": "x_extension.gin_trgm_ops"},
        ),
        # T-VN-32C alias-map 이관 표면의 keyset scan index (alembic 0081).
        # 실제 DDL은 `(alias COLLATE "C")`지만 PG 반영(reflection)은 index
        # collation을 노출하지 않아 metadata에 COLLATE 식을 쓰면 alembic
        # check가 영구 drift를 보고한다 — 컬럼 index로 선언해 반영과 정합
        # 시키고 COLLATE 정본은 0081 migration이 소유한다.
        Index("idx_feature_aliases_alias_c", "alias"),
        {"schema": "feature"},
    )

    alias: Mapped[str] = mapped_column(Text, primary_key=True)
    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "feature.features.feature_id",
            ondelete="CASCADE",
            name=conv("fk_feature_aliases_feature"),
        ),
        nullable=False,
    )
    alias_kind: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# provider_sync.provider_datasets / source lineage  (ADR-087)
# =============================================================================


# ---------------------------------------------------------------------------
# provider_sync.provider_feature_identities  (T-VN-39, ADR-068 결정 2)
# ---------------------------------------------------------------------------
class ProviderFeatureIdentityRow(Base):
    """provider 원천 → Feature identity 결박. **재키가 부순 멱등의 대체 앵커다.**

    ``feature.features.feature_id``가 uuid가 되면
    ``create_feature_with_initial_state``의 ``ON CONFLICT (feature_id)``가 결정성을
    잃는다(writer가 매 호출 새 UUIDv7을 만들기 때문). 이 표의 PK가 그 자리를 받는다.

    **축 선택의 근거**: ``make_feature_id``는
    ``bjd_code|kind|category|source_type|source_natural_key``를 해시하는데, ADR-068
    결정 2가 ``bjd_code``·``category``를 identity 입력에서 배제하라고 정했다. 남는
    셋이 이 PK다.

    ``source_entity_key``를 축으로 쓰면 **안 된다** — ``providers/opinet.py``는
    주유소 하나(natural key 1개)가 제품코드마다 다른 source entity를 갖고 그 가격들이
    같은 price anchor Feature에 누적된다. entity 축이면 제품코드가 늘 때마다 Feature가
    갈라진다.

    ``feature.features``로 가는 FK를 두지 **않는다** — claim이 Feature보다 먼저 서야
    하기 때문이고, ``ManualFeatureIdentityClaimRow``가 같은 이유로 같은 모양이다.
    """

    __tablename__ = "provider_feature_identities"
    __table_args__ = (
        CheckConstraint(
            "feature_kind IN ('place', 'event', 'notice', 'price', "
            "'weather', 'route', 'area')",
            name=conv("ck_provider_feature_identities_kind"),
        ),
        CheckConstraint(
            "btrim(natural_key) = natural_key AND natural_key <> '' "
            # SQL 표준 구문 `position(x in y)`는 PostgreSQL이 그 형태로 보존해
            # deparse하므로 migration의 함수형과 갈린다 — `alembic check`가 CHECK
            # expression drift로 잡았다(2026-09-09 실측). 양쪽을 `strpos`로 맞춘다.
            "AND strpos(natural_key, '|') = 0",
            name=conv("ck_provider_feature_identities_natural_key"),
        ),
        CheckConstraint(
            "btrim(bound_by_operation) = bound_by_operation "
            "AND bound_by_operation <> ''",
            name=conv("ck_provider_feature_identities_operation"),
        ),
        Index("idx_provider_feature_identities_feature", "feature_id"),
        {"schema": "provider_sync"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "provider_sync.provider_datasets.provider_dataset_id",
            ondelete="RESTRICT",
            name="fk_provider_feature_identities_dataset",
        ),
        primary_key=True,
    )
    feature_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    natural_key: Mapped[str] = mapped_column(Text, primary_key=True)
    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    bound_by_operation: Mapped[str] = mapped_column(Text, nullable=False)
    bound_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("clock_timestamp()"), nullable=False
    )


class ProviderDatasetRow(Base):
    """DB가 소유하는 provider×dataset identity와 산출 capability."""

    __tablename__ = "provider_datasets"
    __table_args__ = (
        UniqueConstraint("provider", "dataset_key", name="uq_provider_datasets_identity"),
        CheckConstraint(
            "provider <> '' AND provider = btrim(provider) "
            "AND provider = normalize(provider, NFC) AND length(provider) <= 112",
            name=conv("ck_provider_datasets_provider_canonical"),
        ),
        CheckConstraint(
            "dataset_key <> '' AND dataset_key = btrim(dataset_key) "
            "AND dataset_key = normalize(dataset_key, NFC) AND length(dataset_key) <= 112",
            name=conv("ck_provider_datasets_dataset_key_canonical"),
        ),
        CheckConstraint(
            "display_name <> '' AND display_name = btrim(display_name) "
            "AND display_name = normalize(display_name, NFC) AND length(display_name) <= 256",
            name=conv("ck_provider_datasets_display_name_canonical"),
        ),
        CheckConstraint(
            "source_kind IN ('openapi', 'filedata', 'manual', 'system', 'standard', 'internal')",
            name=conv("ck_provider_datasets_source_kind"),
        ),
        CheckConstraint(
            "provider_sync.is_valid_provider_dataset_capabilities(capabilities)",
            name=conv("ck_provider_datasets_capabilities"),
        ),
        {"schema": "provider_sync"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    dataset_key: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    capabilities: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        # NOTE: JSON 리터럴로 쓰면 ``:1``이 SQLAlchemy ``text()`` bind param으로
        # 잡혀 alembic autogenerate/check가 server-default 비교에서 크래시한다.
        # jsonb_build_object로 콜론을 없애 같은 기본값을 표현한다.
        server_default=text(
            "jsonb_build_object("
            "'schema_version', 1, "
            "'produces', jsonb_build_array(), "
            "'extensions', jsonb_build_object()"
            ")"
        ),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class ProviderDatasetOperationRow(Base):
    """Dataset별 enabled operation. scope는 별도 정규 child가 소유한다."""

    __tablename__ = "provider_dataset_operations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_provider_dataset_operations_dataset",
        ),
        UniqueConstraint(
            "provider_dataset_id",
            "operation_key",
            "operation_kind",
            name="uq_provider_dataset_operations_kind",
        ),
        CheckConstraint(
            "operation_key <> '' AND operation_key = btrim(operation_key) "
            "AND operation_key = normalize(operation_key, NFC) AND length(operation_key) <= 128",
            name=conv("ck_provider_dataset_operations_key_canonical"),
        ),
        CheckConstraint(
            "operation_kind IN ('feature_load', 'refresh', 'preview')",
            name=conv("ck_provider_dataset_operations_kind"),
        ),
        CheckConstraint(
            "jsonb_typeof(config) = 'object'",
            name=conv("ck_provider_dataset_operations_config"),
        ),
        Index(
            "idx_provider_dataset_operations_enabled",
            "provider_dataset_id",
            "operation_key",
            postgresql_where=text("is_enabled"),
        ),
        {"schema": "provider_sync"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    operation_key: Mapped[str] = mapped_column(Text, primary_key=True)
    operation_kind: Mapped[str] = mapped_column(Text, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class ProviderDatasetOperationScopeRow(Base):
    """Refresh operation의 canonical scope child."""

    __tablename__ = "provider_dataset_operation_scopes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id", "operation_key", "operation_kind"],
            [
                "provider_sync.provider_dataset_operations.provider_dataset_id",
                "provider_sync.provider_dataset_operations.operation_key",
                "provider_sync.provider_dataset_operations.operation_kind",
            ],
            name="fk_provider_dataset_operation_scopes_operation",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "operation_kind = 'refresh'",
            name=conv("ck_provider_dataset_operation_scopes_refresh_only"),
        ),
        CheckConstraint(
            "provider_sync.is_valid_provider_dataset_sync_scope(sync_scope)",
            name=conv("ck_provider_dataset_operation_scopes_syntax"),
        ),
        Index(
            "idx_provider_dataset_operation_scopes_operation",
            "provider_dataset_id",
            "operation_key",
        ),
        {"schema": "provider_sync"},
    )

    # DB PK는 triple이다(``pk_provider_dataset_operation_scopes``). 이 모듈은 raw SQL
    # 저장소의 Alembic ``target_metadata`` 원천이므로(모듈 docstring, ADR-004) 이
    # class를 ORM 방식으로 쓰는 코드는 없다 — identity map이 행을 접는 시나리오는
    # 이 저장소에서 도달하지 않는다. 실제 위험은 **아무 게이트도 이 어긋남을 보지
    # 못한다**는 것이다: alembic autogenerate는 PK 제약을 비교 대상에 넣지 않아
    # `alembic check`가 통과한다. 그래서 PK 전용 대조 게이트를 따로 세웠다
    # (``test_alembic_head_primary_keys_match_orm_declarations``).
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sync_scope: Mapped[str] = mapped_column(Text, primary_key=True)
    operation_key: Mapped[str] = mapped_column(Text, primary_key=True)
    operation_kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'refresh'"),
    )


class SourceEntityRow(Base):
    """Dataset FK 아래 provider 자연 entity. 현재 관측은 head가 소유한다."""

    __tablename__ = "source_entities"
    __table_args__ = (
        UniqueConstraint(
            "source_entity_key",
            "provider_dataset_id",
            name="uq_source_entities_key_dataset",
        ),
        UniqueConstraint(
            "provider_dataset_id",
            "source_entity_type",
            "source_entity_id",
            name="uq_source_entities_provider_identity",
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_source_entities_provider_dataset",
        ),
        CheckConstraint(
            "first_seen_at <= last_seen_at",
            name=conv("ck_source_entities_seen_order"),
        ),
        # 461(T-HIKE-COURSE-FOLLOWUP b) — 마지막 철회 시각·사유. 다시 관측되면 둘 다 NULL.
        CheckConstraint(
            "(withdrawn_at IS NULL) = (withdrawal_reason IS NULL)",
            name=conv("ck_source_entities_withdrawal_shape"),
        ),
        CheckConstraint(
            "withdrawal_reason IN ('provider_tombstone', 'provider_withdrawn', "
            "'provider_superseded', 'provider_snapshot_absent')",
            name=conv("ck_source_entities_withdrawal_reason"),
        ),
        Index(
            "idx_source_entities_provider_dataset",
            "provider_dataset_id",
        ),
        # 447(#1475) — admin 부분 검색의 원천 식별자 갈래.
        Index(
            "idx_source_entities_source_entity_id_trgm",
            "source_entity_id",
            postgresql_using="gin",
            postgresql_ops={"source_entity_id": "x_extension.gin_trgm_ops"},
        ),
        {"schema": "provider_sync"},
    )

    source_entity_key: Mapped[str] = mapped_column(Text, primary_key=True)
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_entity_id: Mapped[str] = mapped_column(Text, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawal_reason: Mapped[str | None] = mapped_column(Text)


class NoticeLifecycleScopeRow(Base):
    """notice lifecycle scope의 모드·적용 watermark·state fingerprint."""

    __tablename__ = "notice_lifecycle_scopes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_notice_lifecycle_scopes_dataset",
        ),
        UniqueConstraint(
            "provider_dataset_id",
            "source_entity_type",
            name="uq_notice_lifecycle_scopes_identity",
        ),
        CheckConstraint(
            "mode IN ('snapshot', 'event')",
            name=conv("ck_notice_lifecycle_scopes_mode"),
        ),
        {"schema": "provider_sync"},
    )

    notice_lifecycle_scope_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)


class NoticeLineageStateRow(Base):
    """Authoritative notice snapshot에 알려진 계보의 최근 존재 상태."""

    __tablename__ = "notice_lineage_states"
    __table_args__ = (
        ForeignKeyConstraint(
            ["notice_lifecycle_scope_id"],
            ["provider_sync.notice_lifecycle_scopes.notice_lifecycle_scope_id"],
            name="fk_notice_lineage_states_scope",
            ondelete="CASCADE",
        ),
        Index(
            "idx_notice_lineage_states_scope_present",
            "notice_lifecycle_scope_id",
            "present",
            text("changed_at DESC"),
        ),
        {"schema": "provider_sync"},
    )

    notice_lifecycle_scope_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    lineage_key: Mapped[str] = mapped_column(Text, primary_key=True)
    present: Mapped[bool] = mapped_column(Boolean, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SourceIdentityDistinctionRow(Base):
    """관리번호와 이름이 같지만 다른 업체라고 사람이 확인한 원천 식별값의 짝(migration 486)."""

    __tablename__ = "source_identity_distinctions"
    __table_args__ = (
        PrimaryKeyConstraint(
            "provider_dataset_id",
            "source_entity_type",
            "source_entity_id",
            "other_source_entity_id",
            name=conv("pk_source_identity_distinctions"),
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name=conv("fk_source_identity_distinctions_dataset"),
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "source_entity_id <> other_source_entity_id",
            name=conv("ck_source_identity_distinctions_different"),
        ),
        {"schema": "provider_sync"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_entity_id: Mapped[str] = mapped_column(Text, nullable=False)
    other_source_entity_id: Mapped[str] = mapped_column(Text, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class SourceIdentityMoveRow(Base):
    """원천 식별값을 옮긴 기록(migration 486). 되돌릴 때 거꾸로 따라간다."""

    __tablename__ = "source_identity_moves"
    __table_args__ = (
        PrimaryKeyConstraint("move_id", name=conv("pk_source_identity_moves")),
        UniqueConstraint(
            "batch_id",
            "old_source_entity_key",
            name=conv("uq_source_identity_moves_batch_old"),
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name=conv("fk_source_identity_moves_dataset"),
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "old_source_entity_id <> new_source_entity_id",
            name=conv("ck_source_identity_moves_changed"),
        ),
        CheckConstraint(
            "reason IN ('add_authority', 'authority_changed')",
            name=conv("ck_source_identity_moves_reason"),
        ),
        {"schema": "provider_sync"},
    )

    move_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    batch_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    old_source_entity_id: Mapped[str] = mapped_column(Text, nullable=False)
    new_source_entity_id: Mapped[str] = mapped_column(Text, nullable=False)
    old_source_entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    new_source_entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    moved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class SourceRecordRow(Base):
    """``provider_sync.source_records`` row mapping.

    raw snapshot은 immutable이며 mutable 관측 시각·만료·current pointer는
    :class:`SourceEntityHeadRow`가 소유한다.
    """

    __tablename__ = "source_records"
    __table_args__ = (
        UniqueConstraint(
            "source_record_key",
            "source_entity_key",
            "fetched_at",
            name="uq_source_records_record_entity_fetched",
        ),
        UniqueConstraint(
            "source_entity_key",
            "raw_payload_hash",
            name="uq_source_records_entity_payload",
        ),
        UniqueConstraint(
            "source_entity_key",
            "source_record_key",
            name="uq_source_records_entity_record",
        ),
        Index(
            "idx_source_records_entity_history",
            "source_entity_key",
            text("fetched_at DESC"),
            text("imported_at DESC"),
            text("source_record_key DESC"),
        ),
        Index(
            "idx_source_records_imported_at_brin",
            "imported_at",
            postgresql_using="brin",
        ),
        Index(
            "idx_source_records_fetched_at_brin",
            "fetched_at",
            postgresql_using="brin",
        ),
        {"schema": "provider_sync"},
    )

    source_record_key: Mapped[str] = mapped_column(String, primary_key=True)
    source_entity_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "provider_sync.source_entities.source_entity_key",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    raw_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    raw_payload_hash: Mapped[str] = mapped_column(String, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class SourceEntityHeadRow(Base):
    """Entity의 검증된 immutable record head와 mutable observation 상태."""

    __tablename__ = "source_entity_heads"
    __table_args__ = (
        ForeignKeyConstraint(
            ["source_entity_key"],
            ["provider_sync.source_entities.source_entity_key"],
            name="fk_source_entity_heads_entity",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["source_entity_key", "current_source_record_key"],
            [
                "provider_sync.source_records.source_entity_key",
                "provider_sync.source_records.source_record_key",
            ],
            name="fk_source_entity_heads_record",
            ondelete="RESTRICT",
        ),
        # 474: 재관측마다 바뀌는 ``observed_at``을 색인에서 뺐다 — 관측 전진이 HOT이다.
        # ``lineage_key``는 head마다 거의 유일하다(fillfactor 80은 DDL이 소유).
        Index("idx_source_entity_heads_lineage", "lineage_key"),
        # 447(#1475) — admin 부분 검색의 현재 record key 갈래.
        Index(
            "idx_source_entity_heads_record_key_trgm",
            "current_source_record_key",
            postgresql_using="gin",
            postgresql_ops={"current_source_record_key": "x_extension.gin_trgm_ops"},
        ),
        {"schema": "provider_sync"},
    )

    source_entity_key: Mapped[str] = mapped_column(Text, primary_key=True)
    current_source_record_key: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    # T-VN-33(0091)이 notice 계보 물화를 source_records에서 head로 옮겼다.
    # ``trg_source_entity_head_lineage_key``(ENABLE ALWAYS)가 값을 소유하므로
    # writer는 채우지 않는다 — metadata는 NOT NULL 물리 컬럼만 선언한다.
    lineage_key: Mapped[str] = mapped_column(String, nullable=False)


# =============================================================================
# provider_sync.source_links  (docs/architecture/data-model.md §3)
# =============================================================================


class SourceLinkRow(Base):
    """``provider_sync.source_links`` row mapping — Feature ↔ SourceEntity N:M.

    PK = ``(feature_id, source_entity_key)``. primary 판정은
    ``source_role = 'primary'`` 하나만 사용한다.
    """

    __tablename__ = "source_links"
    __table_args__ = (
        CheckConstraint(
            "source_role IN ('primary','base_address','base_coordinate',"
            "'enrichment','correction','duplicate_candidate','media',"
            "'weather_context')",
            name=conv("ck_source_links_ck_source_links_role"),
        ),
        CheckConstraint(
            "confidence BETWEEN 0 AND 100",
            name=conv("ck_source_links_ck_source_links_confidence"),
        ),
        Index(
            "idx_source_links_entity",
            "source_entity_key",
        ),
        Index(
            "idx_source_links_role",
            "source_role",
        ),
        Index(
            "idx_source_links_primary",
            "feature_id",
            postgresql_where=text("source_role = 'primary'"),
        ),
        {"schema": "provider_sync"},
    )

    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="CASCADE"),
        primary_key=True,
    )
    source_entity_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "provider_sync.source_entities.source_entity_key",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    source_role: Mapped[str] = mapped_column(
        String,
        nullable=False,
        server_default=text("'enrichment'"),
    )
    match_method: Mapped[str] = mapped_column(String, nullable=False)
    confidence: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# feature.curated_*  (docs/curated-features.md, T-223c-1)
# =============================================================================


class CuratedThemeRow(Base):
    """``feature.curated_themes`` row mapping — 테마 metadata."""

    __tablename__ = "curated_themes"
    __table_args__ = (
        CheckConstraint(
            "visibility IN ('admin_only','public')",
            name=conv("ck_curated_themes_visibility"),
        ),
        CheckConstraint(
            "char_length(theme_slug) BETWEEN 1 AND 128 "
            "AND char_length(theme_name) BETWEEN 1 AND 200",
            name="snapshot_text_bounds",
        ),
        # 0025는 inline ``TEXT NOT NULL UNIQUE``로 만들어 PostgreSQL 기본명
        # ``curated_themes_theme_slug_key``를 얻는다. 명시 constraint로 그 이름을
        # 그대로 반영한다(naming convention은 ``uq_curated_themes_theme_slug``라
        # 달라 column ``unique=True``는 이름이 어긋난다).
        UniqueConstraint("theme_slug", name="curated_themes_theme_slug_key"),
        Index(
            "idx_curated_themes_group_visibility",
            "theme_group",
            "visibility",
            "theme_slug",
        ),
        ForeignKeyConstraint(
            ["owner_provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_curated_themes_owner_provider_dataset",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(owner_kind IS NULL AND owner_provider_dataset_id IS NULL) OR "
            "(owner_kind = 'operator' AND owner_provider_dataset_id IS NULL) OR "
            "(owner_kind = 'provider_dataset' "
            "AND owner_provider_dataset_id IS NOT NULL)",
            name="owner_shape",
        ),
        {"schema": "feature"},
    )

    theme_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    theme_slug: Mapped[str] = mapped_column(Text, nullable=False)
    theme_name: Mapped[str] = mapped_column(Text, nullable=False)
    theme_description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("''"),
    )
    theme_group: Mapped[str] = mapped_column(Text, nullable=False)
    default_curated: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    visibility: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'admin_only'"),
    )
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    owner_kind: Mapped[str | None] = mapped_column(Text)
    owner_provider_dataset_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class CuratedSourceRow(Base):
    """``feature.curated_sources`` row mapping — provider source metadata."""

    __tablename__ = "curated_sources"
    __table_args__ = (
        UniqueConstraint(
            "provider_dataset_id",
            name="uq_curated_sources_dataset",
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_curated_sources_dataset",
        ),
        CheckConstraint(
            "source_kind IN ('openapi','filedata','standard','internal','manual')",
            name=conv("ck_curated_sources_source_kind"),
        ),
        CheckConstraint(
            "update_cycle IN ('realtime','daily','weekly','monthly','annual','one_time','unknown')",
            name=conv("ck_curated_sources_update_cycle"),
        ),
        CheckConstraint(
            "provider_status IN ('implemented','provider_needed','manual_only','deprecated')",
            name=conv("ck_curated_sources_provider_status"),
        ),
        CheckConstraint(
            "row_count IS NULL OR row_count >= 0",
            name=conv("ck_curated_sources_row_count"),
        ),
        # ``uq_curated_sources_dataset``(UNIQUE)가 이미 provider_dataset_id 단일
        # 열 btree를 만든다 — 0090/freeze 계약 어디에도 같은 열의 별도 index는
        # 없다. 중복 선언은 metadata에만 존재하는 유령이었다.
        Index(
            "idx_curated_sources_status",
            "provider_status",
            text("updated_at DESC"),
            text("source_id DESC"),
        ),
        {"schema": "feature"},
    )

    source_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_name: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    license: Mapped[str | None] = mapped_column(Text)
    update_cycle: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'unknown'"),
    )
    last_source_modified_at: Mapped[Any | None] = mapped_column(Date)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_expected_at: Mapped[Any | None] = mapped_column(Date)
    row_count: Mapped[int | None] = mapped_column(Integer)
    freshness_note: Mapped[str | None] = mapped_column(Text)
    provider_status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'implemented'"),
    )
    row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    observation_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("1")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class CuratedSourceRuleRow(Base):
    """``feature.curated_source_rules`` row mapping — source 후보화 rule."""

    __tablename__ = "curated_source_rules"
    __table_args__ = (
        CheckConstraint(
            # ADR-092가 `curated` action을 candidate 생성으로 재해석해 `candidate`와
            # 같은 뜻이 됐다. 두 값이 공존하면 읽는 사람마다 다르게 해석하므로
            # `0227`이 데이터를 정규화하고 이 목록에서 뺐다(T-VN-40B).
            "default_action IN ('candidate','ignore')",
            name=conv("ck_curated_source_rules_action"),
        ),
        CheckConstraint(
            "jsonb_typeof(region_scope) = 'object'",
            name=conv("ck_curated_source_rules_region_scope"),
        ),
        CheckConstraint(
            "detail_selector IS NULL OR jsonb_typeof(detail_selector) = 'object'",
            name=conv("ck_curated_source_rules_detail_selector"),
        ),
        Index(
            "idx_curated_source_rules_enabled",
            "enabled",
            "source_id",
            text("priority DESC"),
        ),
        Index(
            "idx_curated_source_rules_theme",
            "theme_id",
            "enabled",
            text("priority DESC"),
        ),
        ForeignKeyConstraint(
            ["owner_provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_curated_source_rules_owner_provider_dataset",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(owner_kind IS NULL AND owner_provider_dataset_id IS NULL) OR "
            "(owner_kind = 'operator' AND owner_provider_dataset_id IS NULL) OR "
            "(owner_kind = 'provider_dataset' "
            "AND owner_provider_dataset_id IS NOT NULL)",
            name="owner_shape",
        ),
        {"schema": "feature"},
    )

    rule_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    theme_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curated_themes.theme_id", ondelete="CASCADE"),
        nullable=False,
    )
    source_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curated_sources.source_id", ondelete="CASCADE"),
        nullable=False,
    )
    place_kind: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    region_scope: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    # 단일 source를 detail JSON 값으로 분할하는 선택 필터(예: concierge youtube
    # channel/playlist 그룹핑). {"path": ["payload","kor_travel_concierge",...],
    # "value": "<grouping-value>"}. NULL이면 미적용.
    detail_selector: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    default_action: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'candidate'"),
    )
    priority: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    owner_kind: Mapped[str | None] = mapped_column(Text)
    owner_provider_dataset_id: Mapped[int | None] = mapped_column(BigInteger)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class CurationCollectionRow(Base):
    """테마·제목·회차·공식 출처를 공유하는 큐레이션 묶음."""

    __tablename__ = "curation_collections"
    __table_args__ = (
        CheckConstraint("btrim(collection_key) <> ''", name="key"),
        CheckConstraint("btrim(title) <> ''", name="title"),
        CheckConstraint(
            "char_length(title) BETWEEN 1 AND 300 AND char_length(edition_key) <= 100",
            name="snapshot_text_bounds",
        ),
        CheckConstraint(
            "status IN ('draft','published','archived')",
            name="status",
        ),
        CheckConstraint(
            "visibility IN ('admin_only','public')",
            name="visibility",
        ),
        CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name="metadata",
        ),
        Index(
            "idx_curation_collections_theme_status_edition",
            "theme_id",
            "status",
            "edition_key",
            "collection_id",
        ),
        Index(
            "idx_curation_collections_source_status",
            "source_id",
            "status",
            "collection_id",
        ),
        {"schema": "feature"},
    )

    collection_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    collection_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    theme_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curated_themes.theme_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curated_sources.source_id", ondelete="SET NULL"),
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    edition_key: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"))
    visibility: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'admin_only'")
    )
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(Text)
    row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CurationItemRow(Base):
    """기존 Feature가 큐레이션 묶음에 속한다는 membership 한 건."""

    __tablename__ = "curation_items"
    __table_args__ = (
        CheckConstraint("btrim(external_item_id) <> ''", name="external_id"),
        CheckConstraint(
            "external_component_id <> '' AND external_component_id = btrim(external_component_id)",
            name="external_component_id_canonical",
        ),
        CheckConstraint("btrim(place_name) <> ''", name="place_name"),
        CheckConstraint(
            "status IN ('candidate','included','rejected','archived')",
            name="status",
        ),
        CheckConstraint("sort_order >= 0", name="sort_order"),
        CheckConstraint(
            "curation_relation IN ("
            "'primary_stop','food_stop','cafe_stop','bookstore_stop',"
            "'nearby_option','accessibility_support','pet_support',"
            "'family_support','theme_area_anchor'"
            ")",
            name="relation",
        ),
        CheckConstraint(
            "reuse_policy IN ('allowed','blocked','manual_review')",
            name="reuse_policy",
        ),
        CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name="metadata",
        ),
        UniqueConstraint(
            "collection_id",
            "external_item_id",
            "external_component_id",
            name="uq_curation_items_component_identity",
        ),
        Index(
            "uq_curation_items_active_source_feature",
            "collection_id",
            "external_item_id",
            "feature_id",
            unique=True,
            postgresql_where=text(
                "source_present AND archived_at IS NULL AND feature_id IS NOT NULL"
            ),
        ),
        Index(
            "idx_curation_items_collection_status_order",
            "collection_id",
            "source_present",
            "status",
            "sort_order",
            "curation_item_id",
        ),
        Index(
            "idx_curation_items_feature_status_collection",
            "feature_id",
            "source_present",
            "status",
            "collection_id",
        ),
        Index(
            "idx_curation_items_service_snapshot_candidates",
            "collection_id",
            "curation_item_id",
            postgresql_include=(
                "accepted_link_decision_id",
                "feature_id",
                "source_record_key",
            ),
            postgresql_where=text(
                "archived_at IS NULL AND source_present AND status = 'included' "
                "AND feature_id IS NOT NULL AND accepted_link_decision_id IS NOT NULL"
            ),
        ),
        ForeignKeyConstraint(
            ["current_import_row_id", "curation_item_id"],
            [
                "feature.curation_import_rows.import_row_id",
                "feature.curation_import_rows.curation_item_id",
            ],
            name=conv("fk_curation_items_current_import_row"),
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            [
                "accepted_link_decision_id",
                "curation_item_id",
                "feature_id",
            ],
            [
                "feature.curation_link_decisions.decision_id",
                "feature.curation_link_decisions.curation_item_id",
                "feature.curation_link_decisions.feature_id",
            ],
            name=conv("fk_curation_items_accepted_link_decision"),
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        {"schema": "feature"},
    )

    curation_item_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    collection_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curation_collections.collection_id", ondelete="CASCADE"),
        nullable=False,
    )
    feature_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="SET NULL"),
    )
    source_record_key: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("provider_sync.source_records.source_record_key", ondelete="SET NULL"),
    )
    current_import_row_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    accepted_link_decision_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    external_item_id: Mapped[str] = mapped_column(Text, nullable=False)
    external_component_id: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'primary'"),
    )
    place_name: Mapped[str] = mapped_column(Text, nullable=False)
    address_hint: Mapped[str | None] = mapped_column(Text)
    source_present: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    source_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'candidate'"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    item_title: Mapped[str | None] = mapped_column(Text)
    item_summary: Mapped[str | None] = mapped_column(Text)
    curation_relation: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'nearby_option'")
    )
    reuse_policy: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'manual_review'")
    )
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_by: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(Text)
    operator_updated_by: Mapped[str | None] = mapped_column(Text)
    operator_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CurationCutoverIdentityMappingRow(Base):
    """Map legacy curated identity에서 canonical membership으로의 immutable cutover map."""

    __tablename__ = "curation_cutover_identity_mappings"
    __table_args__ = (
        CheckConstraint(
            "mapping_kind IN ('legacy_projection','official_membership','manual_membership')",
            name=conv("curation_cutover_identity_mappings_mapping_kind_check"),
        ),
        CheckConstraint(
            "source_row_hash ~ '^[0-9a-f]{64}$'",
            name=conv("curation_cutover_identity_mappings_source_row_hash_check"),
        ),
        UniqueConstraint(
            "curation_item_id",
            name="curation_cutover_identity_mappings_curation_item_id_key",
        ),
        {"schema": "ops"},
    )

    legacy_curated_feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    collection_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curation_collections.collection_id", ondelete="RESTRICT"),
        nullable=False,
    )
    curation_item_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curation_items.curation_item_id", ondelete="RESTRICT"),
        nullable=False,
    )
    mapping_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_row_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class CurationRuleReconcileOperationRow(Base):
    """후보 재평가의 immutable command/system operation receipt."""

    __tablename__ = "curation_rule_reconcile_operations"
    __table_args__ = (
        CheckConstraint(
            "after_rule_revision >= 1",
            name=conv("curation_rule_reconcile_operations_after_rule_revision_check"),
        ),
        CheckConstraint(
            "after_rule_input_hash ~ '^[0-9a-f]{64}$'",
            name=conv("curation_rule_reconcile_operations_after_rule_input_hash_check"),
        ),
        CheckConstraint(
            "operation_kind IN ('create','patch','archive')",
            name=conv("curation_rule_reconcile_operations_operation_kind_check"),
        ),
        CheckConstraint(
            "(operation_kind = 'create' AND before_rule_revision IS NULL "
            "AND before_rule_input_hash IS NULL AND after_rule_revision = 1) OR "
            "(operation_kind IN ('patch','archive') "
            "AND before_rule_revision IS NOT NULL "
            "AND before_rule_input_hash IS NOT NULL "
            "AND after_rule_revision >= before_rule_revision "
            "AND after_rule_input_hash IS DISTINCT FROM before_rule_input_hash)",
            name=conv("ck_curation_rule_reconcile_operation_revision_shape"),
        ),
        CheckConstraint(
            "actor = btrim(actor) AND actor <> ''",
            name=conv("curation_rule_reconcile_operations_actor_check"),
        ),
        CheckConstraint(
            "scope_members_hash ~ '^[0-9a-f]{64}$'",
            name=conv("curation_rule_reconcile_operations_scope_members_hash_check"),
        ),
        CheckConstraint(
            "(command_id IS NOT NULL AND system_operation_key IS NULL) OR "
            "(command_id IS NULL AND system_operation_key IS NOT NULL "
            "AND system_operation_key = btrim(system_operation_key) "
            "AND system_operation_key <> '')",
            name=conv("ck_curation_rule_reconcile_operation_origin"),
        ),
        Index(
            "uq_curation_rule_reconcile_command",
            "rule_id",
            "command_id",
            unique=True,
            postgresql_where=text("command_id IS NOT NULL"),
        ),
        Index(
            "uq_curation_rule_reconcile_system_operation",
            "rule_id",
            "system_operation_key",
            unique=True,
            postgresql_where=text("system_operation_key IS NOT NULL"),
        ),
        {"schema": "ops"},
    )

    operation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    rule_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curated_source_rules.rule_id", ondelete="RESTRICT"),
        nullable=False,
    )
    operation_kind: Mapped[str] = mapped_column(Text, nullable=False)
    before_rule_revision: Mapped[int | None] = mapped_column(BigInteger)
    after_rule_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    before_rule_input_hash: Mapped[str | None] = mapped_column(Text)
    after_rule_input_hash: Mapped[str] = mapped_column(Text, nullable=False)
    command_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("ops.domain_commands.command_id", ondelete="RESTRICT"),
    )
    system_operation_key: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    scope_member_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    scope_members_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class CurationRuleReconcileScopeMemberRow(Base):
    """재평가 operation의 정렬된 immutable source/Feature scope member."""

    __tablename__ = "curation_rule_reconcile_scope_members"
    __table_args__ = (
        CheckConstraint(
            "member_kind IN ('source_entity','feature')",
            name=conv("curation_rule_reconcile_scope_members_member_kind_check"),
        ),
        CheckConstraint(
            "member_key = btrim(member_key) AND member_key <> ''",
            name=conv("curation_rule_reconcile_scope_members_member_key_check"),
        ),
        CheckConstraint(
            "before_identity_hash IS NOT NULL OR after_identity_hash IS NOT NULL",
            name=conv("ck_curation_rule_reconcile_scope_identity"),
        ),
        {"schema": "ops"},
    )

    operation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.curation_rule_reconcile_operations.operation_id",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    member_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    member_key: Mapped[str] = mapped_column(Text, primary_key=True)
    before_identity_hash: Mapped[str | None] = mapped_column(Text)
    after_identity_hash: Mapped[str | None] = mapped_column(Text)


class ThemeCandidateGenerationRow(Base):
    """한 rule 평가의 complete immutable receipt."""

    __tablename__ = "theme_candidate_generations"
    __table_args__ = (
        CheckConstraint(
            "rule_row_revision >= 1",
            name=conv("theme_candidate_generations_rule_row_revision_check"),
        ),
        CheckConstraint(
            "generation_kind IN ('provider_full_snapshot','scoped_reconcile',"
            "'rule_reconcile','legacy_backfill')",
            name=conv("theme_candidate_generations_generation_kind_check"),
        ),
        CheckConstraint(
            "generation_input_set_hash ~ '^[0-9a-f]{64}$'",
            name=conv("theme_candidate_generations_generation_input_set_hash_check"),
        ),
        CheckConstraint(
            "jsonb_typeof(rule_input) = 'object'",
            name=conv("theme_candidate_generations_rule_input_check"),
        ),
        CheckConstraint(
            "eligibility_removed_candidate_count >= 0",
            name=conv("theme_candidate_generations_eligibility_removed_candidate_check"),
        ),
        UniqueConstraint("generation_key", name="theme_candidate_generations_generation_key_key"),
        Index(
            "idx_theme_candidate_generations_rule_completed",
            "rule_id",
            text("completed_at DESC"),
            text("generation_id DESC"),
        ),
        Index(
            "uq_theme_candidate_generation_provider_job",
            "rule_id",
            "source_job_id",
            unique=True,
            postgresql_where=text("generation_kind = 'provider_full_snapshot'"),
        ),
        Index(
            "uq_theme_candidate_generation_reconcile_operation",
            "rule_id",
            "reconcile_operation_id",
            unique=True,
            postgresql_where=text("generation_kind IN ('scoped_reconcile','rule_reconcile')"),
        ),
        {"schema": "feature"},
    )

    generation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    rule_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curated_source_rules.rule_id", ondelete="RESTRICT"),
        nullable=False,
    )
    rule_row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    generation_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_job_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("ops.import_jobs.job_id", ondelete="RESTRICT")
    )
    reconcile_operation_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.curation_rule_reconcile_operations.operation_id",
            ondelete="RESTRICT",
        ),
    )
    command_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("ops.domain_commands.command_id", ondelete="RESTRICT")
    )
    generation_key: Mapped[str] = mapped_column(Text, nullable=False)
    rule_input_hash: Mapped[str] = mapped_column(Text, nullable=False)
    rule_input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    generation_input_set_hash: Mapped[str] = mapped_column(Text, nullable=False)
    observed_candidate_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    eligibility_removed_candidate_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class ThemeCandidateGenerationObservationRow(Base):
    """generation이 실제로 산출한 candidate identity/hash 한 건."""

    __tablename__ = "theme_candidate_generation_observations"
    __table_args__ = (
        UniqueConstraint(
            "generation_id",
            "source_entity_key",
            "feature_id",
            name="uq_theme_candidate_generation_observation_identity",
        ),
        Index(
            "idx_theme_candidate_generation_observations_candidate",
            "candidate_id",
            text("generation_id DESC"),
        ),
        {"schema": "feature"},
    )

    generation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.theme_candidate_generations.generation_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    candidate_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    source_entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    source_record_key: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_input_hash: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class ThemeFeatureCandidateRow(Base):
    """rule-derived admin review candidate current row."""

    __tablename__ = "theme_feature_candidates"
    __table_args__ = (
        UniqueConstraint(
            "rule_id",
            "source_entity_key",
            "feature_id",
            name="uq_theme_feature_candidates_rule_entity_feature",
        ),
        ForeignKeyConstraint(
            ["source_entity_key", "source_record_key"],
            [
                "provider_sync.source_records.source_entity_key",
                "provider_sync.source_records.source_record_key",
            ],
            name="fk_theme_feature_candidates_source_record",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "review_state IN ('open','promoted','rejected')",
            name=conv("theme_feature_candidates_review_state_check"),
        ),
        CheckConstraint(
            "disposition IN ('active','merged')",
            name=conv("theme_feature_candidates_disposition_check"),
        ),
        CheckConstraint(
            "(disposition = 'active' AND merged_into_candidate_id IS NULL "
            "AND retired_at IS NULL) OR (disposition = 'merged' "
            "AND merged_into_candidate_id IS NOT NULL AND retired_at IS NOT NULL)",
            name=conv("ck_theme_feature_candidates_disposition"),
        ),
        Index(
            "idx_theme_feature_candidates_rule_open_keyset",
            "rule_id",
            text("updated_at DESC"),
            text("candidate_id DESC"),
            postgresql_where=text(
                "disposition = 'active' AND review_state = 'open' AND eligibility_present"
            ),
        ),
        Index(
            "idx_theme_feature_candidates_open_keyset",
            text("updated_at DESC"),
            text("candidate_id DESC"),
            postgresql_where=text(
                "disposition = 'active' AND review_state = 'open' AND eligibility_present"
            ),
        ),
        Index(
            "idx_theme_feature_candidates_state_keyset",
            "review_state",
            "eligibility_present",
            text("updated_at DESC"),
            text("candidate_id DESC"),
            postgresql_where=text("disposition = 'active'"),
        ),
        Index(
            "idx_theme_feature_candidates_feature_state",
            "feature_id",
            "review_state",
            "eligibility_present",
            "candidate_id",
            postgresql_where=text("disposition = 'active'"),
        ),
        Index(
            "idx_theme_feature_candidates_source_entity",
            "source_entity_key",
            "candidate_id",
        ),
        {"schema": "feature"},
    )

    candidate_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    rule_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.curated_source_rules.rule_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_entity_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey("provider_sync.source_entities.source_entity_key", ondelete="RESTRICT"),
        nullable=False,
    )
    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_record_key: Mapped[str] = mapped_column(Text, nullable=False)
    rule_row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rule_input_hash: Mapped[str] = mapped_column(Text, nullable=False)
    source_record_hash: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_input_hash: Mapped[str] = mapped_column(Text, nullable=False)
    review_state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    eligibility_present: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    disposition: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'"))
    merged_into_candidate_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.theme_feature_candidates.candidate_id", ondelete="RESTRICT"),
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rank_score: Mapped[Any] = mapped_column(
        Numeric(10, 4), nullable=False, server_default=text("0")
    )
    proposal_title: Mapped[str | None] = mapped_column(Text)
    proposal_summary: Mapped[str | None] = mapped_column(Text)
    match_evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class ThemeFeatureCandidateTransitionRow(Base):
    """candidate review/eligibility/merge state의 immutable audit."""

    __tablename__ = "theme_feature_candidate_transitions"
    __table_args__ = (
        UniqueConstraint(
            "candidate_id",
            "candidate_row_revision",
            name="uq_candidate_transition_candidate_revision",
        ),
        Index(
            "idx_candidate_transitions_candidate_keyset",
            "candidate_id",
            text("transition_id DESC"),
        ),
        Index(
            "idx_candidate_transitions_command",
            "command_id",
            postgresql_where=text("command_id IS NOT NULL"),
        ),
        {"schema": "feature"},
    )

    transition_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    from_feature_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    to_feature_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    rule_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    source_entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    from_review_state: Mapped[str | None] = mapped_column(Text)
    to_review_state: Mapped[str] = mapped_column(Text, nullable=False)
    from_eligibility_present: Mapped[bool | None] = mapped_column(Boolean)
    to_eligibility_present: Mapped[bool] = mapped_column(Boolean, nullable=False)
    from_disposition: Mapped[str | None] = mapped_column(Text)
    to_disposition: Mapped[str] = mapped_column(Text, nullable=False)
    winner_candidate_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    transition_kind: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rule_row_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rule_input_hash: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_input_hash: Mapped[str] = mapped_column(Text, nullable=False)
    generation_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.theme_candidate_generations.generation_id", ondelete="RESTRICT"),
    )
    provider_dataset_id: Mapped[int | None] = mapped_column(BigInteger)
    source_record_key: Mapped[str | None] = mapped_column(Text)
    source_record_hash: Mapped[str | None] = mapped_column(Text)
    collection_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    curation_item_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    command_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("ops.domain_commands.command_id", ondelete="RESTRICT")
    )
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    reason_code: Mapped[str] = mapped_column(Text, nullable=False)
    causation_ref: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    invoker_role: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_procedure_definer: Mapped[str] = mapped_column(Text, nullable=False)
    audit_writer_definer: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )


class CurationImportBatchRow(Base):
    """성공한 curation import 파일/정규화 row 집합의 append-only receipt."""

    __tablename__ = "curation_import_batches"
    __table_args__ = (
        CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_curation_import_batches_ck_curation_import_batches_sha256"),
        ),
        CheckConstraint(
            "batch_kind IN ('csv_upload','normalized_rows','forward_recovery')",
            name=conv("ck_curation_import_batches_ck_curation_import_batches_kind"),
        ),
        CheckConstraint(
            "row_count >= 0",
            name=conv("ck_curation_import_batches_ck_curation_import_batches_row_count"),
        ),
        CheckConstraint(
            "actor = btrim(actor) AND actor <> ''",
            name=conv("ck_curation_import_batches_ck_curation_import_batches_actor"),
        ),
        CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name=conv("ck_curation_import_batches_ck_curation_import_batches_metadata"),
        ),
        UniqueConstraint(
            "command_id",
            name=conv("uq_curation_import_batches_command"),
        ),
        UniqueConstraint(
            "import_batch_id",
            "command_id",
            name=conv("uq_curation_import_batches_identity_command"),
        ),
        Index(
            "idx_curation_import_batches_sha_time",
            "content_sha256",
            text("imported_at DESC"),
            "import_batch_id",
        ),
        {"schema": "feature"},
    )

    import_batch_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    command_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "ops.domain_commands.command_id",
            name=conv("fk_curation_import_batches_command"),
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    content_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    batch_kind: Mapped[str] = mapped_column(Text, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class CurationImportRowRow(Base):
    """한 import batch의 exact normalized source row evidence."""

    __tablename__ = "curation_import_rows"
    __table_args__ = (
        CheckConstraint(
            "row_number > 0",
            name=conv("ck_curation_import_rows_ck_curation_import_rows_row_number"),
        ),
        CheckConstraint(
            "source_row_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_curation_import_rows_ck_curation_import_rows_sha256"),
        ),
        CheckConstraint(
            "jsonb_typeof(row_payload) = 'object'",
            name=conv("ck_curation_import_rows_ck_curation_import_rows_payload"),
        ),
        CheckConstraint(
            "jsonb_typeof(provenance) = 'object'",
            name=conv("ck_curation_import_rows_ck_curation_import_rows_provenance"),
        ),
        ForeignKeyConstraint(
            ["import_batch_id"],
            ["feature.curation_import_batches.import_batch_id"],
            name=conv("fk_curation_import_rows_batch"),
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["curation_item_id"],
            ["feature.curation_items.curation_item_id"],
            name=conv("fk_curation_import_rows_item"),
            ondelete="RESTRICT",
            # dedup merge의 legacy-conflict detach가 curation_items.curation_item_id를
            # 재작성한다(`merge_repo._DETACH_CONFLICTING_LEGACY_CURATION_ITEMS_SQL`).
            # NO ACTION(기본값)이면 그 UPDATE 자체가 FK 위반을 낸다 — T-VN-H41,
            # `0074_curation_item_rekey_cascade`.
        ),
        UniqueConstraint(
            "import_batch_id",
            "row_number",
            name=conv("uq_curation_import_rows_batch_row"),
        ),
        UniqueConstraint(
            "import_row_id",
            "curation_item_id",
            name=conv("uq_curation_import_rows_item_pointer"),
        ),
        Index(
            "idx_curation_import_rows_item_time",
            "curation_item_id",
            text("imported_at DESC"),
            "import_row_id",
        ),
        {"schema": "feature"},
    )

    import_row_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    import_batch_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        nullable=False,
    )
    curation_item_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        nullable=False,
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    source_row_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    row_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    provenance: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class CurationLinkDecisionRow(Base):
    """Feature link 승인·철회의 append-only 운영 결정."""

    __tablename__ = "curation_link_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision_kind IN ('accepted','revoked')",
            name=conv("ck_curation_link_decisions_ck_curation_link_decisions_kind"),
        ),
        CheckConstraint(
            # 값 목록은 `curation_link_basis`가 소유한다. 여기 열거하면 값이 늘 때
            # 세 곳(DB CHECK / 공개·merge 술어 / 이 metadata)이 따로 놀게 된다.
            f"match_basis IN ({_sql_text_literals(tuple(sorted(ALL_LINK_BASES)))})",
            name=conv("ck_curation_link_decisions_ck_curation_link_decisions_basis"),
        ),
        CheckConstraint(
            "resolver_version = btrim(resolver_version) AND resolver_version <> ''",
            name=conv("ck_curation_link_decisions_ck_curation_link_decisions_resolver"),
        ),
        CheckConstraint(
            "jsonb_typeof(evidence) = 'object'",
            name=conv("ck_curation_link_decisions_ck_curation_link_decisions_evidence"),
        ),
        CheckConstraint(
            "actor = btrim(actor) AND actor <> ''",
            name=conv("ck_curation_link_decisions_ck_curation_link_decisions_actor"),
        ),
        CheckConstraint(
            "supersedes_decision_id IS DISTINCT FROM decision_id",
            name=conv("ck_curation_link_decisions_ck_curation_link_decisions_n_5a74"),
        ),
        ForeignKeyConstraint(
            ["curation_item_id"],
            ["feature.curation_items.curation_item_id"],
            name=conv("fk_curation_link_decisions_item"),
            ondelete="RESTRICT",
            # T-VN-H41 — `fk_curation_import_rows_item`과 같은 이유.
        ),
        ForeignKeyConstraint(
            ["import_row_id", "curation_item_id"],
            [
                "feature.curation_import_rows.import_row_id",
                "feature.curation_import_rows.curation_item_id",
            ],
            name=conv("fk_curation_link_decisions_import_row"),
            ondelete="RESTRICT",
            # item이 재작성되면 import row 쪽도 위 FK로 먼저 캐스케이드된다. 이
            # 합성 FK도 같이 캐스케이드하지 않으면 그 직후 자기모순 상태가 된다.
        ),
        ForeignKeyConstraint(
            ["supersedes_decision_id", "curation_item_id"],
            [
                "feature.curation_link_decisions.decision_id",
                "feature.curation_link_decisions.curation_item_id",
            ],
            name=conv("fk_curation_link_decisions_supersedes"),
            ondelete="RESTRICT",
            # supersedes 사슬은 전부 같은 item에 묶여 있다는 불변식을 이 합성
            # 키가 강제한다. item이 재작성되면 사슬 전체가 같이 옮겨가야 한다.
        ),
        UniqueConstraint(
            "decision_id",
            "curation_item_id",
            name=conv("uq_curation_link_decisions_item_pointer"),
        ),
        UniqueConstraint(
            "decision_id",
            "curation_item_id",
            "feature_id",
            name=conv("uq_curation_link_decisions_item_target"),
        ),
        UniqueConstraint(
            "decision_id",
            "curation_item_id",
            "import_row_id",
            name=conv("uq_curation_link_decisions_import_row_pointer"),
            # T-VN-M03: import child linkage가 "이 accepted decision이 그 item의,
            # 그리고 **그 import row의** 것"임을 FK 하나로 결박하려면 이 triple이
            # unique여야 한다. 기존 두 unique는 import row 축을 담지 않는다.
        ),
        Index(
            "idx_curation_link_decisions_item_time",
            "curation_item_id",
            text("decided_at DESC"),
            "decision_id",
        ),
        Index(
            "idx_curation_link_decisions_basis_time",
            "match_basis",
            text("decided_at DESC"),
            "decision_id",
        ),
        {"schema": "feature"},
    )

    decision_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    curation_item_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        nullable=False,
    )
    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    import_row_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    decision_kind: Mapped[str] = mapped_column(Text, nullable=False)
    match_basis: Mapped[str] = mapped_column(Text, nullable=False)
    resolver_version: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    supersedes_decision_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))


class ProviderSyncStateRow(Base):
    """``provider_sync.provider_sync_state`` row mapping — exact operation cursor 추적."""

    __tablename__ = "provider_sync_state"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id", "sync_scope", "operation_key"],
            [
                "provider_sync.provider_dataset_operation_scopes.provider_dataset_id",
                "provider_sync.provider_dataset_operation_scopes.sync_scope",
                "provider_sync.provider_dataset_operation_scopes.operation_key",
            ],
            name="fk_provider_sync_state_exact_operation_scope",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('active','paused','disabled','failed')",
            name=conv("ck_provider_sync_state_ck_provider_sync_state_status"),
        ),
        Index(
            "idx_provider_sync_state_next_run",
            "next_run_after",
            postgresql_where=text("status='active'"),
        ),
        {"schema": "provider_sync"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sync_scope: Mapped[str] = mapped_column(String, primary_key=True)
    operation_key: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(
        String,
        nullable=False,
        server_default=text("'active'"),
    )
    cursor: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )
    last_failure_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    next_run_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# ops.feature_consistency_reports  (ADR-033 Phase 1 / ADR-017 미러)
# =============================================================================


class FeatureConsistencyReportRow(Base):
    """``ops.feature_consistency_reports`` row mapping — 정합성 배치 결과.

    ADR-033 Phase 1: F1~F3 critical 케이스를 ``infra/consistency.py``의 raw SQL
    (ADR-004)로 검사한 결과를 1 배치 = 1 행으로 영속화. ``cases``는 케이스별
    결과 array, ``summary``는 집계(total / by_severity / by_code). Dagster 게이트
    (swap 차단)는 Phase 2(Sprint 5) — 본 테이블은 그 전까지 "관측" 용도.
    """

    __tablename__ = "feature_consistency_reports"
    __table_args__ = (
        CheckConstraint(
            "severity_max IN ('OK','WARN','ERROR')",
            name=conv("ck_feature_consistency_reports_feature_consistency_repo_55c7"),
        ),
        Index("idx_reports_batch", "batch_id"),
        Index("idx_reports_started", text("started_at DESC"), text("report_id DESC")),
        Index(
            "idx_reports_severity_started",
            "severity_max",
            text("started_at DESC"),
            text("report_id DESC"),
        ),
        {"schema": "ops"},
    )

    report_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    batch_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    severity_max: Mapped[str] = mapped_column(String, nullable=False)
    cases: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


# =============================================================================
# ops.dedup_review_queue  (ADR-016 / docs/architecture/data-model.md §9.2)
# =============================================================================


class DedupReviewQueueRow(Base):
    """``ops.dedup_review_queue`` row mapping — cross-provider 중복 후보 검토 큐.

    ``core.dedup.find_dedup_candidates``가 만든 ``manual_review``(및 옵션
    ``auto_merge``) 후보를 영속화한다 (ADR-016, SPRINT-3 §2.5). raw SQL은
    ``infra/dedup_repo.py``의 ``_SQL`` 상수에서 (ADR-004).

    점수는 0~100 ``NUMERIC(5,2)`` (core.scoring의 0.0~1.0 ×100). ``status``는
    운영자 검토 워크플로(pending→accepted/rejected/merged/ignored),
    ``decision_reason``에 알고리즘 제안(auto_merge/manual_review)을 보관.
    ``feature_id_a < feature_id_b`` 정규화 + ``(feature_id_a, feature_id_b)``
    UNIQUE — 재스캔은 pending 행 점수만 갱신.
    """

    __tablename__ = "dedup_review_queue"
    __table_args__ = (
        UniqueConstraint("feature_id_a", "feature_id_b", name="uq_dedup_pair"),
        CheckConstraint("feature_id_a < feature_id_b", name="ck_dedup_pair_order"),
        CheckConstraint(
            "status IN ('pending','accepted','rejected','merged','ignored')",
            name="ck_dedup_status",
        ),
        CheckConstraint(
            "total_score BETWEEN 0 AND 100 AND "
            "name_score BETWEEN 0 AND 100 AND "
            "spatial_score BETWEEN 0 AND 100 AND "
            "category_score BETWEEN 0 AND 100",
            name="ck_dedup_scores",
        ),
        # alembic 468 — 재채점 판정(``infra.dedup_repo.DedupEligibility``). NULL = 판정 안 함.
        CheckConstraint(
            "eligibility IN "
            "('eligible','below_threshold','auto_merge_band_excluded','feature_ineligible')",
            name="ck_dedup_eligibility",
        ),
        # alembic 468·472 — 진입 규칙(``core.dedup.DedupAdmissionRule``). 셋 다 NULL = 기록 전 행.
        CheckConstraint(
            "(match_rule IS NULL AND max_distance_m IS NULL AND include_auto_merge IS NULL) "
            "OR (match_rule = 'route_overlap' AND max_distance_m IS NULL "
            "AND include_auto_merge IS NULL) "
            "OR (match_rule IN ('score','score_or_proximity') AND include_auto_merge IS NOT NULL "
            "AND (max_distance_m IS NULL OR max_distance_m > 0)) "
            "OR (match_rule IN ('same_name','score_or_same_name') "
            "AND include_auto_merge IS NOT NULL AND max_distance_m > 0)",
            name="ck_dedup_admission_rule",
        ),
        # alembic 468 — 최고점(upsert·재채점이 GREATEST로만 올린다). 둘 다 NULL = 추적 전 행,
        # 최고점만 있고 시각이 NULL = 468 이전 점수에서 시작한 최고점.
        CheckConstraint(
            "(peak_total_score IS NULL AND peak_scored_at IS NULL) "
            "OR (peak_total_score IS NOT NULL "
            "AND peak_total_score BETWEEN 0 AND 100 AND peak_total_score >= total_score)",
            name="ck_dedup_peak_score",
        ),
        Index(
            "idx_dedup_status_score",
            "status",
            text("total_score DESC"),
            text("review_id DESC"),
        ),
        {"schema": "ops"},
    )

    review_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    feature_id_a: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="CASCADE"),
        nullable=False,
    )
    feature_id_b: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="CASCADE"),
        nullable=False,
    )
    total_score: Mapped[Any] = mapped_column(Numeric(5, 2), nullable=False)
    name_score: Mapped[Any] = mapped_column(Numeric(5, 2), nullable=False)
    spatial_score: Mapped[Any] = mapped_column(Numeric(5, 2), nullable=False)
    category_score: Mapped[Any] = mapped_column(Numeric(5, 2), nullable=False)
    status: Mapped[str] = mapped_column(
        String,
        nullable=False,
        server_default=text("'pending'"),
    )
    decision_reason: Mapped[str | None] = mapped_column(String)
    reviewed_by: Mapped[str | None] = mapped_column(String)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    # alembic 468 (2026-11-30) — 점수 기준 시각과 그때의 큐 진입 규칙 판정. refresh upsert와
    # refresh 뒤 재채점(다시 내보내지 않은 pending 행)이 점수와 함께 쓴다. NULL = 열 도입 전 점수.
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    eligibility: Mapped[str | None] = mapped_column(Text)
    # 진입 규칙 — upsert가 쓰고 재채점이 다시 적용한다. NULL = 기록 전(468 이전) 행.
    match_rule: Mapped[str | None] = mapped_column(Text)
    max_distance_m: Mapped[float | None] = mapped_column(Double)
    include_auto_merge: Mapped[bool | None] = mapped_column(Boolean)
    # 회귀 흔적 — pending 동안 받은 가장 높은 점수와 그 점수를 처음 쓴 시각(upsert·재채점 공통).
    peak_total_score: Mapped[Any] = mapped_column(Numeric(5, 2), nullable=True)
    peak_scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# =============================================================================
# ops.enrichment_review_queue  (ADR-042 / T-RV-52c)
# =============================================================================


class EnrichmentReviewQueueRow(Base):
    """``ops.enrichment_review_queue`` row mapping — 축제 enrichment 수동 검토 큐.

    visitkorea(2차)↔datagokr(1차) 축제 이름 유사도가 자동 확정 임계 미만·검토 하한
    이상인 모호한 매칭을 영속화한다(``providers/visitkorea.festival_to_review_candidates``).
    raw SQL은 ``infra/enrichment_review_repo.py``의 ``_SQL`` 상수에서 (ADR-004).

    dedup_review_queue와 달리 두 번째 feature/병합이 없다 — 기존 1차 feature
    (``target_feature_id``)에 이미 영속한 immutable source record를 ENRICHMENT
    link으로 잇는다. source의 provider/dataset/entity 식별과 raw payload는 queue에
    중복 저장하지 않고 canonical source entity/record를 join해 읽는다. ``status``은
    pending→accepted/rejected/ignored, ``name_score``는 0~100 ``NUMERIC(5,2)``이다.
    ``(target_feature_id, source_entity_key)``가 재스캔 identity이며 pending 행만
    점수·표시 이름·후보 record를 최신으로 바꾼다.
    """

    __tablename__ = "enrichment_review_queue"
    __table_args__ = (
        UniqueConstraint(
            "target_feature_id",
            "source_entity_key",
            name="uq_enrichment_review_candidate",
        ),
        ForeignKeyConstraint(
            ["source_entity_key"],
            ["provider_sync.source_entities.source_entity_key"],
            name="fk_enrichment_review_queue_source_entity",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_entity_key", "source_record_key"],
            [
                "provider_sync.source_records.source_entity_key",
                "provider_sync.source_records.source_record_key",
            ],
            name="fk_enrichment_review_queue_source_record",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('pending','accepted','rejected','ignored')",
            name="ck_enrichment_review_status",
        ),
        CheckConstraint(
            "name_score BETWEEN 0 AND 100",
            name="ck_enrichment_review_name_score",
        ),
        Index(
            "idx_enrichment_review_status_score",
            "status",
            text("name_score DESC"),
            text("review_id DESC"),
        ),
        # 0090이 만든 index는 (source_entity_key, source_record_key) 2열이다 —
        # ``fk_enrichment_review_queue_source_record``를 그대로 뒷받침하고
        # source_entity_key 단독 조회는 선행 prefix로 함께 처리한다.
        Index(
            "idx_enrichment_review_queue_source_entity_record",
            "source_entity_key",
            "source_record_key",
        ),
        {"schema": "ops"},
    )

    review_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    target_feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="CASCADE"),
        nullable=False,
    )
    source_entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_record_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_name: Mapped[str] = mapped_column(String, nullable=False)
    target_name: Mapped[str] = mapped_column(String, nullable=False)
    name_score: Mapped[Any] = mapped_column(Numeric(5, 2), nullable=False)
    status: Mapped[str] = mapped_column(
        String,
        nullable=False,
        server_default=text("'pending'"),
    )
    decision_reason: Mapped[str | None] = mapped_column(String)
    reviewed_by: Mapped[str | None] = mapped_column(String)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# T-VN-36 field override lineage (ADR-091)
# =============================================================================


class FeatureOverrideFieldPathRow(Base):
    """``ops.feature_override_field_paths``의 고정 typed field registry.

    registry 문자열은 SQL 식별자로 실행되지 않는다. T-VN-36 command procedure가
    이 행을 allow-list로 읽은 뒤, path별 정적 assignment만 수행한다.
    """

    __tablename__ = "feature_override_field_paths"
    __table_args__ = (
        CheckConstraint(
            "field_path <> '' AND field_path = btrim(field_path)",
            name=conv("ck_feature_override_field_paths_canonical"),
        ),
        CheckConstraint(
            "feature_kind IN ('*','place','event','notice','route','area')",
            name=conv("ck_feature_override_field_paths_kind"),
        ),
        CheckConstraint(
            "target_relation IN ('features','feature_places','feature_events',"
            "'feature_notices','feature_routes','feature_areas')",
            name=conv("ck_feature_override_field_paths_relation"),
        ),
        CheckConstraint(
            "value_kind IN ('text','integer','numeric','boolean','json_object',"
            "'json_array','text_array','date','timestamptz','uuid','geometry')",
            name=conv("ck_feature_override_field_paths_value_kind"),
        ),
        CheckConstraint(
            "geometry_type IS NULL OR geometry_type IN ('POINT','MULTILINESTRING','MULTIPOLYGON')",
            name=conv("ck_feature_override_field_paths_geometry_type"),
        ),
        CheckConstraint(
            "(value_kind = 'geometry' AND geometry_type IS NOT NULL) OR "
            "(value_kind <> 'geometry' AND geometry_type IS NULL)",
            name=conv("ck_feature_override_field_paths_geometry_kind"),
        ),
        UniqueConstraint(
            "feature_kind",
            "target_relation",
            "target_column",
            name="uq_feature_override_field_paths_target",
        ),
        {"schema": "ops"},
    )

    field_path: Mapped[str] = mapped_column(Text, primary_key=True)
    feature_kind: Mapped[str] = mapped_column(Text, nullable=False)
    target_relation: Mapped[str] = mapped_column(Text, nullable=False)
    target_column: Mapped[str] = mapped_column(Text, nullable=False)
    value_kind: Mapped[str] = mapped_column(Text, nullable=False)
    geometry_type: Mapped[str | None] = mapped_column(Text)
    allows_null: Mapped[bool] = mapped_column(Boolean, nullable=False)
    requires_source: Mapped[bool] = mapped_column(Boolean, nullable=False)
    provider_writable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    operator_writable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False)


class ProviderFieldShadowPolicyRow(Base):
    """불변 provider 정책 header와 완결 fieldset(ADR115, migration 410)."""

    __tablename__ = "provider_field_shadow_policies"
    __table_args__ = (
        CheckConstraint(
            "policy_revision >= 1",
            name=conv("provider_field_shadow_policies_policy_revision_check"),
        ),
        CheckConstraint(
            "normalizer_revision = btrim(normalizer_revision) "
            "AND normalizer_revision <> '' AND length(normalizer_revision) <= 128",
            name=conv("provider_field_shadow_policies_normalizer_revision_check"),
        ),
        CheckConstraint(
            "jsonb_typeof(fields) = 'array' AND jsonb_array_length(fields) BETWEEN 1 AND 256",
            name=conv("provider_field_shadow_policies_fields_check"),
        ),
        Index("idx_provider_field_shadow_policies_dataset", "provider_dataset_id"),
        {"schema": "feature"},
    )

    policy_revision: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    provider_dataset_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "provider_sync.provider_datasets.provider_dataset_id",
            name=conv("provider_field_shadow_policies_provider_dataset_id_fkey"),
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    normalizer_revision: Mapped[str] = mapped_column(Text, nullable=False)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)


class ProviderFieldShadowCandidateRow(Base):
    """원천 값 R1과 검증 head R2를 분리한 shadow 후보(기존 effective 미변경)."""

    __tablename__ = "provider_field_shadow_candidates"
    __table_args__ = (
        CheckConstraint(
            "btrim(validated_source_hash) <> ''",
            name=conv("provider_field_shadow_candidates_validated_source_hash_check"),
        ),
        CheckConstraint(
            "availability IN ('value', 'removed', 'unresolved')",
            name=conv("provider_field_shadow_candidates_availability_check"),
        ),
        CheckConstraint(
            "reason IN ('supplied', 'explicit_null', 'omitted_carry', 'omitted_remove', "
            "'missing_initial_value', 'presence_unknown', 'geo_evidence_unsupported')",
            name=conv("provider_field_shadow_candidates_reason_check"),
        ),
        CheckConstraint(
            "value_json IS NULL OR value_geometry IS NULL",
            name=conv("ck_provider_field_shadow_candidates_single_value"),
        ),
        CheckConstraint(
            "availability <> 'value' OR (value_source_record_key IS NOT NULL "
            "AND value_source_hash IS NOT NULL AND value_observed_at IS NOT NULL "
            "AND (value_json IS NOT NULL OR value_geometry IS NOT NULL))",
            name=conv("ck_provider_field_shadow_candidates_value"),
        ),
        CheckConstraint(
            "(value_source_record_key IS NULL) = (value_source_hash IS NULL)",
            name=conv("ck_provider_field_shadow_candidates_record_hash"),
        ),
        ForeignKeyConstraint(
            ["policy_revision", "provider_dataset_id"],
            [
                "feature.provider_field_shadow_policies.policy_revision",
                "feature.provider_field_shadow_policies.provider_dataset_id",
            ],
            name="fk_provider_field_shadow_candidates_policy",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_provider_field_shadow_candidates_policy",
            "policy_revision",
            "provider_dataset_id",
            "field_path",
        ),
        Index("idx_provider_field_shadow_candidates_entity", "source_entity_key"),
        Index("idx_provider_field_shadow_candidates_value_record", "value_source_record_key"),
        Index(
            "idx_provider_field_shadow_candidates_validated_record", "validated_source_record_key"
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "feature.features.feature_id",
            name=conv("provider_field_shadow_candidates_feature_id_fkey"),
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    field_path: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "ops.feature_override_field_paths.field_path",
            name=conv("provider_field_shadow_candidates_field_path_fkey"),
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_entity_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "provider_sync.source_entities.source_entity_key",
            name=conv("provider_field_shadow_candidates_source_entity_key_fkey"),
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    policy_revision: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    value_source_record_key: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "provider_sync.source_records.source_record_key",
            name=conv("provider_field_shadow_candidates_value_source_record_key_fkey"),
            ondelete="RESTRICT",
        ),
    )
    value_source_hash: Mapped[str | None] = mapped_column(Text)
    validated_source_record_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "provider_sync.source_records.source_record_key",
            name=conv("provider_field_shadow_candidat_validated_source_record_key_fkey"),
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    validated_source_hash: Mapped[str] = mapped_column(Text, nullable=False)
    value_json: Mapped[
        dict[str, Any] | list[Any] | str | int | float | bool | None
    ] = mapped_column(
        JSONB
    )
    value_geometry: Mapped[Any | None] = mapped_column(
        Geometry("GEOMETRY", srid=4326, spatial_index=False)
    )
    availability: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    value_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    normalizer_revision: Mapped[str | None] = mapped_column(Text)


class FeatureBaseFieldValueRow(Base):
    """``feature.feature_base_field_values``의 최신 canonical provider base.

    행 부재는 원천이 아직 해당 field를 관측하지 않았음을 뜻하며 JSON ``null``과
    다르다. geometry는 JSON으로 다운캐스트하지 않고 별도 PostGIS 열에 보존한다.
    """

    __tablename__ = "feature_base_field_values"
    __table_args__ = (
        CheckConstraint(
            "base_revision >= 1",
            name=conv("ck_feature_base_field_values_revision"),
        ),
        CheckConstraint(
            "(value_json IS NULL) <> (value_geometry IS NULL)",
            name=conv("ck_feature_base_field_values_single_value"),
        ),
        CheckConstraint(
            "btrim(source_raw_payload_hash) <> ''",
            name=conv("ck_feature_base_field_values_source_hash"),
        ),
        ForeignKeyConstraint(
            ["feature_id"],
            ["feature.features.feature_id"],
            name="fk_feature_base_field_values_feature_identity",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["field_path"],
            ["ops.feature_override_field_paths.field_path"],
            name="fk_feature_base_field_values_field_path",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_feature_base_field_values_dataset",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_entity_key"],
            ["provider_sync.source_entities.source_entity_key"],
            name="fk_feature_base_field_values_entity",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["source_record_key"],
            ["provider_sync.source_records.source_record_key"],
            name="fk_feature_base_field_values_record",
            ondelete="RESTRICT",
        ),
        # 474: ``source_record_key``는 새 record마다 바뀐다 — 색인에 두면 출처만 옮기는 갱신도
        # HOT이 안 된다. 이 색인을 타는 질의는 앞 두 열만 쓴다(fillfactor 85는 DDL이 소유).
        Index(
            "idx_feature_base_field_values_source",
            "provider_dataset_id",
            "source_entity_key",
        ),
        {"schema": "feature"},
    )

    feature_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    field_path: Mapped[str] = mapped_column(Text, primary_key=True)
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_record_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_raw_payload_hash: Mapped[str] = mapped_column(Text, nullable=False)
    value_json: Mapped[dict[str, Any] | str | int | float | bool | None] = mapped_column(JSONB)
    value_geometry: Mapped[Any | None] = mapped_column(
        Geometry("GEOMETRY", srid=4326, spatial_index=False)
    )
    base_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class FeatureOverrideRow(Base):
    """``ops.feature_overrides`` row mapping.

    active operator intent와 revoke tombstone을 보존한다. T-VN-36에서는
    ``feature_base_field_values``의 canonical provider base와 분리되고, generic
    field path는 registry/typed command를 거쳐서만 materialize된다. lifecycle path는
    ADR-090의 별도 state command가 계속 소유한다.
    """

    __tablename__ = "feature_overrides"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active','inactive','superseded','revoked')",
            name="ck_overrides_status",
        ),
        CheckConstraint(
            "field_path <> 'lifecycle_state' OR ("
            "jsonb_typeof(override_value) = 'string' "
            "AND override_value #>> '{}' IN ('active','retired')"
            ")",
            name="lifecycle_state_value",
        ),
        Index("idx_overrides_feature", "feature_id", "status"),
        Index("idx_overrides_field", "field_path"),
        Index(
            "uq_overrides_active_feature_field",
            "feature_id",
            "field_path",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "idx_overrides_prevent_reactivation",
            "feature_id",
            "field_path",
            postgresql_where=text("status = 'active' AND prevent_provider_reactivation"),
        ),
        {"schema": "ops"},
    )

    override_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="CASCADE"),
        nullable=False,
    )
    source_record_key: Mapped[str | None] = mapped_column(
        String,
        ForeignKey(
            "provider_sync.source_records.source_record_key",
            ondelete="SET NULL",
        ),
    )
    source_provider_dataset_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("provider_sync.provider_datasets.provider_dataset_id", ondelete="SET NULL"),
    )
    source_entity_key: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("provider_sync.source_entities.source_entity_key", ondelete="SET NULL"),
    )
    source_raw_payload_hash: Mapped[str | None] = mapped_column(Text)
    field_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    override_value: Mapped[dict[str, Any] | str | int | float | bool | None] = mapped_column(JSONB)
    value_geometry: Mapped[Any | None] = mapped_column(
        Geometry("GEOMETRY", srid=4326, spatial_index=False)
    )
    prevent_provider_reactivation: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'active'"),
    )
    reason: Mapped[str | None] = mapped_column(Text)
    command_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("ops.domain_commands.command_id", ondelete="RESTRICT"),
    )
    base_revision: Mapped[int | None] = mapped_column(BigInteger)
    created_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[str | None] = mapped_column(Text)
    revoked_reason: Mapped[str | None] = mapped_column(Text)


# =============================================================================
# ops.import_jobs  (ADR-011)
# =============================================================================


class ImportJobRow(Base):
    """``ops.import_jobs`` row mapping — ETL 적재 작업 큐 (data-model.md §9.1).

    프로세스 재시작 시 진행 상황을 잃지 않도록 작업 상태를 영속화한다 (ADR-011).
    다중 워커는 ``infra/jobs_repo.py``의 ``SELECT ... FOR UPDATE SKIP LOCKED`` +
    advisory lock으로 직렬화한다. raw SQL은 ``infra/jobs_repo.py`` (ADR-004).

    상태 전이: queued → running → done | failed | cancelled. ``heartbeat_at``은
    running 워커가 주기적으로 갱신 — lifespan startup 복구가 만료 행을 failed로
    정리한다.
    """

    __tablename__ = "import_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','done','failed','cancelled')",
            name=conv("ck_import_jobs_ck_import_jobs_state"),
        ),
        CheckConstraint(
            "progress BETWEEN 0 AND 100",
            name="ck_import_jobs_progress",
        ),
        CheckConstraint(
            "(cancellation_id IS NULL AND cancellation_requested_at IS NULL "
            "AND cancellation_requested_by IS NULL AND cancellation_reason IS NULL) OR "
            "(cancellation_id IS NOT NULL AND cancellation_requested_at IS NOT NULL "
            "AND cancellation_requested_by IS NOT NULL)",
            name="ck_import_jobs_cancellation_marker",
        ),
        CheckConstraint(
            "trigger_kind IS NULL OR trigger_kind IN "
            "('schedule','manual','sensor','update_request','backfill','system')",
            name="ck_import_jobs_trigger_kind",
        ),
        CheckConstraint(
            "dispatch_requested_at IS NULL OR kind = 'feature_update_request'",
            name=conv("ck_import_jobs_dispatch_requested_at"),
        ),
        CheckConstraint(
            "(quarantined_at IS NULL AND quarantine_reason IS NULL) OR "
            "(quarantined_at IS NOT NULL AND "
            "quarantine_reason = 'unlinked_feature_update_component')",
            name=conv("ck_import_jobs_quarantine_shape"),
        ),
        CheckConstraint(
            "(kind = 'provider_feature_load_run' "
            "AND operation_key IS NOT NULL "
            "AND operation_key = btrim(operation_key) AND operation_key <> '') "
            "OR (kind <> 'provider_feature_load_run' AND operation_key IS NULL)",
            name=conv("ck_import_jobs_operation_key_shape"),
        ),
        CheckConstraint(
            "dagster_run_status IS NULL OR "
            "(kind = 'provider_feature_load_run' AND dagster_run_status IN "
            "('QUEUED','NOT_STARTED','MANAGED','STARTING','STARTED','CANCELING',"
            "'SUCCESS','FAILURE','CANCELED'))",
            name="ck_import_jobs_dagster_run_status",
        ),
        CheckConstraint(
            "dataset_membership_mode IN ('root','single','multiple')",
            name=conv("ck_import_jobs_membership_mode"),
        ),
        CheckConstraint(
            "kind NOT IN ('provider_feature_load_run','provider_feature_load') OR "
            "((started_at IS NULL OR created_at <= started_at) AND "
            "(finished_at IS NULL OR created_at <= finished_at) AND "
            "(started_at IS NULL OR finished_at IS NULL OR "
            "started_at <= finished_at))",
            name="ck_import_jobs_feature_engine_timeline",
        ),
        Index("idx_import_jobs_created_keyset", text("created_at DESC"), text("job_id DESC")),
        Index("idx_import_jobs_status", "status", "created_at", "queue_sequence"),
        Index(
            "idx_import_jobs_kind_status",
            "kind",
            "status",
            text("created_at DESC"),
            text("job_id DESC"),
        ),
        Index(
            "idx_import_jobs_feature_update_queue",
            "job_id",
            postgresql_where=text(
                "kind = 'feature_update_request' AND status = 'queued' AND cancellation_id IS NULL"
            ),
        ),
        Index(
            "idx_import_jobs_quarantined",
            text("quarantined_at DESC"),
            text("job_id DESC"),
            postgresql_where=text("quarantined_at IS NOT NULL"),
        ),
        Index(
            "idx_import_jobs_heartbeat",
            "heartbeat_at",
            postgresql_where=text("status='running'"),
        ),
        Index(
            "idx_import_jobs_load_batch_created",
            "load_batch_id",
            text("created_at DESC"),
            text("job_id DESC"),
            postgresql_where=text("load_batch_id IS NOT NULL"),
        ),
        Index(
            "idx_import_jobs_parent_created",
            "parent_job_id",
            text("created_at DESC"),
            text("job_id DESC"),
            postgresql_where=text("parent_job_id IS NOT NULL"),
        ),
        Index(
            "idx_import_jobs_dagster_run_id",
            "dagster_run_id",
            postgresql_where=text("dagster_run_id IS NOT NULL"),
        ),
        Index(
            "uq_import_jobs_feature_run",
            "dagster_run_id",
            unique=True,
            postgresql_where=text("kind = 'provider_feature_load_run' AND parent_job_id IS NULL"),
        ),
        Index("idx_import_jobs_cancellation_id", "cancellation_id"),
        CheckConstraint(
            "root_kind IN ('import_job','update_request')",
            name="ck_import_jobs_root_kind",
        ),
        Index("idx_import_jobs_root", "root_id", "root_kind"),
        {"schema": "ops"},
    )

    job_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    queue_sequence: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        # DB default는 ``nextval('ops.import_jobs_queue_sequence_seq')``이지만
        # alembic은 이 sequence를 SERIAL로 인식해 비교에서 omit한다. metadata에
        # 명시 server_default를 두면 None↔nextval 위양성 diff가 생겨 제거한다
        # (실제 default 부여는 0020 migration의 컬럼 DEFAULT가 담당).
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    dataset_membership_mode: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'root'"),
    )
    load_batch_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    parent_job_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.import_jobs.job_id", ondelete="SET NULL"),
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'queued'"),
    )
    progress: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    current_stage: Mapped[str | None] = mapped_column(Text)
    source_checksum: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    # Dagster run 연결 실컬럼 (ADR-064/T-ADM-C3) — payload JSONB 조회 hot path 제거.
    dagster_run_id: Mapped[str | None] = mapped_column(Text)
    # root/component 멤버십을 stamp한다(ADR-077) — read-time 재귀 lineage 제거.
    # DB 트리거가 parent에서 파생(자식은 부모의 root 승계, root는 자기 자신).
    root_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    root_kind: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_kind: Mapped[str | None] = mapped_column(Text)
    operation_key: Mapped[str | None] = mapped_column(Text)
    dagster_run_status: Mapped[str | None] = mapped_column(Text)
    cancellation_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.pipeline_cancellations.cancellation_id",
            ondelete="RESTRICT",
        ),
    )
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )
    cancellation_requested_by: Mapped[str | None] = mapped_column(Text)
    cancellation_reason: Mapped[str | None] = mapped_column(Text)
    quarantined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quarantine_reason: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatch_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# ops.c6c_cancel_probe_fixtures  (ADR-086 / T-VN-41F1J)
# =============================================================================


class C6cCancelProbeFixtureRow(Base):
    """Map이 소유하는 runless cancel-probe fixture의 durable receipt."""

    __tablename__ = "c6c_cancel_probe_fixtures"
    __table_args__ = (
        CheckConstraint(
            "state IN ('armed','consumed','finalized')",
            name="ck_c6c_cancel_probe_fixtures_state",
        ),
        CheckConstraint(
            "(state = 'armed' AND cancellation_id IS NULL "
            " AND consumed_at IS NULL AND finalized_at IS NULL) OR "
            "(state = 'consumed' AND cancellation_id IS NOT NULL "
            " AND consumed_at IS NOT NULL AND finalized_at IS NULL) OR "
            "(state = 'finalized' AND cancellation_id IS NOT NULL "
            " AND consumed_at IS NOT NULL AND finalized_at IS NOT NULL "
            " AND finalized_at >= consumed_at)",
            name=conv("ck_c6c_cancel_probe_fixtures_ck_c6c_cancel_probe_fixtur_e283"),
        ),
        ForeignKeyConstraint(
            ["job_id"],
            ["ops.import_jobs.job_id"],
            name="fk_c6c_cancel_probe_fixtures_job",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["cancellation_id"],
            ["ops.pipeline_cancellations.cancellation_id"],
            name="fk_c6c_cancel_probe_fixtures_cancellation",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("job_id", name="uq_c6c_cancel_probe_fixtures_job"),
        UniqueConstraint(
            "cancellation_id",
            name="uq_c6c_cancel_probe_fixtures_cancellation",
        ),
        {"schema": "ops"},
    )

    transaction_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
    )
    job_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    cancellation_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# =============================================================================
# ops.import_job_datasets  (ADR-087)
# =============================================================================


class ImportJobDatasetRow(Base):
    """단일 import job에 snapshot된 canonical dataset-operation member."""

    __tablename__ = "import_job_datasets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["job_id"],
            ["ops.import_jobs.job_id"],
            name="fk_import_job_datasets_job",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "job_id",
            "provider_dataset_id",
            "sync_scope",
            "operation_key",
            name="uq_import_job_datasets_exact_identity",
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id", "sync_scope", "operation_key"],
            [
                "provider_sync.provider_dataset_operation_scopes.provider_dataset_id",
                "provider_sync.provider_dataset_operation_scopes.sync_scope",
                "provider_sync.provider_dataset_operation_scopes.operation_key",
            ],
            name="fk_import_job_datasets_exact_operation_scope",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "job_id",
            "import_job_dataset_id",
            name="uq_import_job_datasets_job_member",
        ),
        Index(
            "idx_import_job_datasets_exact_operation_job",
            "provider_dataset_id",
            "sync_scope",
            "operation_key",
            "job_id",
        ),
        {"schema": "ops"},
    )

    import_job_dataset_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    job_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sync_scope: Mapped[str] = mapped_column(Text, nullable=False)
    operation_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# ops.import_job_events  (T-221b)
# =============================================================================


class ImportJobEventRow(Base):
    """``ops.import_job_events`` row mapping — import job 단계별 event timeline."""

    __tablename__ = "import_job_events"
    __table_args__ = (
        CheckConstraint(
            "level IN ('debug','info','warning','error','critical')",
            name=conv("ck_import_job_events_level"),
        ),
        ForeignKeyConstraint(
            ["job_id", "import_job_dataset_id"],
            [
                "ops.import_job_datasets.job_id",
                "ops.import_job_datasets.import_job_dataset_id",
            ],
            name="fk_import_job_events_job_member",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_import_job_events_time",
            text("occurred_at DESC"),
            text("event_id DESC"),
            postgresql_where=text("quarantined_at IS NULL"),
        ),
        Index(
            "idx_import_job_events_job_time",
            "job_id",
            text("occurred_at DESC"),
            text("event_id DESC"),
            postgresql_where=text("quarantined_at IS NULL"),
        ),
        Index(
            "idx_import_job_events_level_time",
            "level",
            text("occurred_at DESC"),
            text("event_id DESC"),
            postgresql_where=text("quarantined_at IS NULL"),
        ),
        # keyset은 ``(occurred_at, event_id)``다 — tiebreaker가 빠지면 페이지마다
        # Sort가 붙는다. 부분 술어도 질의의 ``quarantined_at IS NULL``과 같아야
        # 격리 행을 훑지 않는다 (0057이 갖고 있던 두 보증).
        # ``level``은 key가 아니라 INCLUDE다: dataset scope 조회는 member 마다
        # 상위 limit만 뽑아 합치는데, level filter가 heap을 때리면 member 수에
        # 비례한 random I/O가 살아난다. INCLUDE로 두면 그 scan이 index-only로
        # 남고 key 순서(=keyset 정렬)는 건드리지 않는다.
        Index(
            "idx_import_job_events_member_time",
            "import_job_dataset_id",
            text("occurred_at DESC"),
            text("event_id DESC"),
            postgresql_include=["level"],
            postgresql_where=text("import_job_dataset_id IS NOT NULL AND quarantined_at IS NULL"),
        ),
        {"schema": "ops"},
    )

    event_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    job_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.import_jobs.job_id", ondelete="CASCADE"),
        nullable=False,
    )
    import_job_dataset_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    feature_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    stage: Mapped[str | None] = mapped_column(Text)
    level: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    quarantined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# ops.import_job_event_clock_slots  (457 live revision projection, 0052 singleton 대체)
# =============================================================================


class ImportJobEventClockSlotRow(Base):
    """Event DML commit을 누락 없이 감지하는 revision slot. 읽는 값은 ``SUM(revision)``이다.

    event AFTER STATEMENT trigger가 다른 transaction이 잡지 않은 slot에 statement당 1을 더한다
    (``FOR UPDATE SKIP LOCKED``) — 긴 transaction이 slot 하나를 쥐어도 다른 event 기록은 기다리지
    않는다. 직접 쓰기·DELETE·TRUNCATE는 guard trigger가 거부한다(alembic 457).
    """

    __tablename__ = "import_job_event_clock_slots"
    __table_args__ = (
        CheckConstraint(
            "revision >= 0",
            name=conv("ck_import_job_event_clock_slots_revision_nonnegative"),
        ),
        {"schema": "ops"},
    )

    slot_id: Mapped[int] = mapped_column(
        Integer,
        Identity(always=True),
        primary_key=True,
    )
    revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


# =============================================================================
# ops.offline_uploads  (ADR-045 D-14 / T-208g)
# =============================================================================


class OfflineUploadRow(Base):
    """``ops.offline_uploads`` row mapping — 오프라인 원본 파일 메타데이터."""

    __tablename__ = "offline_uploads"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({_sql_text_literals(OFFLINE_UPLOAD_STATE_VALUES)})",
            name="ck_offline_uploads_status",
        ),
        CheckConstraint("byte_size >= 0", name="ck_offline_uploads_byte_size"),
        CheckConstraint(
            "checksum_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_offline_uploads_checksum_sha256",
        ),
        CheckConstraint(
            "(status = 'deleting') = (delete_command_id IS NOT NULL)",
            name="ck_offline_uploads_delete_owner",
        ),
        # offline upload도 실행 membership이라 scope PK와 같은 triple을 참조한다
        # (ADR-088 §결정 2). pair FK로 두면 scope PK가 triple인 이상 붙지 않는다.
        ForeignKeyConstraint(
            ["provider_dataset_id", "sync_scope", "operation_key"],
            [
                "provider_sync.provider_dataset_operation_scopes.provider_dataset_id",
                "provider_sync.provider_dataset_operation_scopes.sync_scope",
                "provider_sync.provider_dataset_operation_scopes.operation_key",
            ],
            name="fk_offline_uploads_exact_operation_scope",
            ondelete="RESTRICT",
        ),
        # 멱등 키는 identity triple + checksum 4열이다(alembic 0092). writer의
        # ``ON CONFLICT``가 이 열 집합을 중재자로 지목하므로 여기와
        # ``offline_upload_repo._RESERVE_SQL``이 어긋나면 42P10으로 죽는다.
        #
        # 3열(0090~0091)로 두면 identity와 모순이었다: 같은 (dataset, scope)에
        # 형제 refresh operation을 등록하는 것은 scope PK가 triple이 된 뒤로 정상
        # write인데, 멱등 키가 operation을 안 보면 operation을 교체한 뒤 같은 파일을
        # 다시 올릴 때 **없어진 operation에 결박된 옛 행**이 UNIQUE 위반을 냈다.
        # 형제 membership 테이블의 identity UNIQUE도 ``operation_key``를 포함한다
        # (uq_import_job_datasets_exact_identity = job_id + triple,
        # uq_feature_update_request_datasets_identity = request_id + triple).
        UniqueConstraint(
            "provider_dataset_id",
            "sync_scope",
            "operation_key",
            "checksum_sha256",
            name="uq_offline_uploads_dataset_scope_checksum",
        ),
        Index(
            "idx_offline_uploads_dataset_created",
            "provider_dataset_id",
            text("created_at DESC"),
        ),
        Index("idx_offline_uploads_status", "status", text("created_at DESC")),
        {"schema": "ops"},
    )

    upload_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sync_scope: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'dataset_wide'"),
    )
    operation_key: Mapped[str] = mapped_column(Text, nullable=False)
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    storage_backend: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    detected_format: Mapped[str | None] = mapped_column(Text)
    detected_encoding: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'uploaded'"),
    )
    validation_job_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.import_jobs.job_id", ondelete="SET NULL"),
    )
    load_job_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.import_jobs.job_id", ondelete="SET NULL"),
    )
    delete_command_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("ops.domain_commands.command_id", ondelete="RESTRICT"),
    )
    created_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# ops.feature_update_requests  (ADR-045)
# =============================================================================


class FeatureUpdateRequestRow(Base):
    """``ops.feature_update_requests`` row mapping — Dagster update request 큐.

    Admin/OpenAPI가 만든 지리 범위/provider 범위 업데이트 입력과 generation을 저장한다.
    lifecycle/Dagster/cancellation은 unique ``job_id``의 canonical import job 단일 정본이다.
    """

    __tablename__ = "feature_update_requests"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ("
            "'feature_ids','center_radius','sigungu_by_radius','bbox',"
            "'provider_dataset','cache_target_keys'"
            ")",
            name="ck_feature_update_scope",
        ),
        CheckConstraint(
            "run_mode IN ('queued','now')",
            name="ck_feature_update_run_mode",
        ),
        CheckConstraint(
            "ops.is_valid_feature_update_scope(scope_type, scope)",
            name=conv("ck_feature_update_requests_scope_shape"),
        ),
        CheckConstraint(
            "ops.is_valid_feature_update_policy(update_policy)",
            name=conv("ck_feature_update_requests_update_policy_shape"),
        ),
        CheckConstraint(
            "dataset_membership_mode IN ('single','multiple')",
            name=conv("ck_feature_update_requests_membership_mode"),
        ),
        CheckConstraint(
            "priority BETWEEN 0 AND 1000",
            name=conv("ck_feature_update_requests_priority_range"),
        ),
        CheckConstraint(
            "generation > 0",
            name=conv("ck_feature_update_requests_generation_positive"),
        ),
        CheckConstraint(
            "retry_count >= 0",
            name=conv("ck_feature_update_requests_retry_count_nonnegative"),
        ),
        CheckConstraint(
            "jsonb_typeof(matched_scope) = 'object'",
            name=conv("ck_feature_update_requests_matched_scope_object"),
        ),
        CheckConstraint(
            "reason IS NULL OR (reason <> '' AND reason = btrim(reason) "
            "AND reason !~ '^[[:space:]]|[[:space:]]$' "
            "AND char_length(reason) <= 500)",
            name=conv("ck_feature_update_requests_reason_shape"),
        ),
        UniqueConstraint(
            "job_id",
            name=conv("uq_feature_update_requests_job_id"),
        ),
        Index(
            "idx_feature_update_priority",
            text("priority DESC"),
            "created_at",
            "request_id",
        ),
        Index(
            "idx_feature_update_created",
            text("created_at DESC"),
            text("request_id DESC"),
        ),
        {"schema": "ops"},
    )

    request_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    scope_type: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    dataset_membership_mode: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'single'"),
    )
    update_policy: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    run_mode: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("50"),
    )
    matched_scope: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    job_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.import_jobs.job_id", ondelete="RESTRICT"),
        nullable=False,
    )
    operator: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    generation: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )
    #: 재발행 횟수(456). 상한을 넘으면 request를 ``failed``로 닫는다.
    retry_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    #: 이 시각 전에는 큐 sensor가 집지 않는다(456). ``NULL``이면 즉시.
    next_dispatch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FeatureUpdateRequestDatasetRow(Base):
    """feature update request가 생성 시점에 고정한 canonical dataset/scope snapshot."""

    __tablename__ = "feature_update_request_datasets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["request_id"],
            ["ops.feature_update_requests.request_id"],
            name="fk_feature_update_request_datasets_request",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id", "sync_scope", "operation_key"],
            [
                "provider_sync.provider_dataset_operation_scopes.provider_dataset_id",
                "provider_sync.provider_dataset_operation_scopes.sync_scope",
                "provider_sync.provider_dataset_operation_scopes.operation_key",
            ],
            name="fk_feature_update_request_datasets_exact_operation_scope",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "request_id",
            "provider_dataset_id",
            "sync_scope",
            "operation_key",
            name="uq_feature_update_request_datasets_identity",
        ),
        # 조회는 ``scoped_request_seeds``(pipeline_repo) 한 곳뿐이고 술어는
        # provider_dataset_id 하나, 투영은 request_id 하나다 — 0090/freeze 계약이
        # 정한 2열이 그 경로를 index-only로 덮는다. scope/operation을 중간에
        # 끼우면 index만 넓어지고 얻는 것이 없다.
        Index(
            "idx_feature_update_request_datasets_dataset_request",
            "provider_dataset_id",
            "request_id",
        ),
        {"schema": "ops"},
    )

    feature_update_request_dataset_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    request_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sync_scope: Mapped[str] = mapped_column(Text, nullable=False)
    operation_key: Mapped[str] = mapped_column(Text, nullable=False)


class FeatureUpdateRequestIdempotencyRow(Base):
    """Actor-scoped append-only feature update request idempotency ledger."""

    __tablename__ = "feature_update_request_idempotency"
    __table_args__ = (
        CheckConstraint(
            "fingerprint_version = 1",
            name=conv("ck_feature_update_request_idempotency_fingerprint_version"),
        ),
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_feature_update_request_idempotency_fingerprint"),
        ),
        CheckConstraint(
            "btrim(actor) <> '' AND char_length(actor) <= 200",
            name=conv("ck_feature_update_request_idempotency_actor"),
        ),
        Index(
            "idx_feature_update_request_idempotency_request",
            "request_id",
        ),
        {"schema": "ops"},
    )

    actor: Mapped[str] = mapped_column(Text, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    fingerprint_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    request_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    request_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.feature_update_requests.request_id", ondelete="RESTRICT"),
        nullable=False,
    )
    reused_active_request: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class DomainCommandRow(Base):
    """Actor-scoped immutable command identity."""

    __tablename__ = "domain_commands"
    __table_args__ = (
        CheckConstraint(
            "btrim(actor) <> '' AND char_length(actor) <= 200",
            name=conv("ck_domain_commands_actor"),
        ),
        CheckConstraint(
            "operation ~ '^[a-z][a-z0-9_.-]{0,127}$'",
            name=conv("ck_domain_commands_operation"),
        ),
        CheckConstraint(
            "fingerprint_version IN (1, 2)",
            name=conv("ck_domain_commands_fingerprint_version"),
        ),
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_domain_commands_request_fingerprint"),
        ),
        UniqueConstraint(
            "actor",
            "operation",
            "idempotency_key",
            name=conv("uq_domain_commands_actor_operation_key"),
        ),
        {"schema": "ops"},
    )

    command_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    fingerprint_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    request_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class DomainCommandResultRow(Base):
    """Actor-scoped immutable terminal command result."""

    __tablename__ = "domain_command_results"
    __table_args__ = (
        CheckConstraint(
            "response_status BETWEEN 200 AND 599",
            name=conv("ck_domain_command_results_response_status"),
        ),
        CheckConstraint(
            "jsonb_typeof(response_body) = 'object'",
            name=conv("ck_domain_command_results_response_body"),
        ),
        CheckConstraint(
            "jsonb_typeof(response_headers) = 'object'",
            name=conv("ck_domain_command_results_response_headers"),
        ),
        {"schema": "ops"},
    )

    command_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("ops.domain_commands.command_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    response_headers: Mapped[dict[str, str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class BackupCommandExecutionRow(Base):
    """Backup/restore side effect의 explicit recovery state machine."""

    __tablename__ = "backup_command_executions"
    __table_args__ = (
        CheckConstraint(
            "effect_kind IN ('create', 'delete', 'restore', 'swap')",
            name=conv("ck_backup_command_executions_effect_kind"),
        ),
        CheckConstraint(
            "phase IN ('prepared', 'effect_started', 'effect_succeeded')",
            name=conv("ck_backup_command_executions_phase"),
        ),
        CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'",
            name=conv("ck_backup_command_executions_input_digest"),
        ),
        CheckConstraint(
            "effect_token ~ '^[0-9a-f]{64}$'",
            name=conv("ck_backup_command_executions_effect_token"),
        ),
        CheckConstraint(
            "marker_key ~ '^[a-z0-9][a-z0-9_.-]{0,127}$'",
            name=conv("ck_backup_command_executions_marker_key"),
        ),
        CheckConstraint(
            "(effect_kind <> 'delete') OR "
            "(prepared_result IS NOT NULL "
            "AND jsonb_typeof(prepared_result) = 'object')",
            name=conv("ck_backup_command_executions_delete_result"),
        ),
        CheckConstraint(
            "(phase = 'prepared' AND effect_started_at IS NULL "
            "AND effect_completed_at IS NULL AND output_digest IS NULL "
            "AND marker_sha256 IS NULL) OR "
            "(phase = 'effect_started' AND effect_started_at IS NOT NULL "
            "AND effect_completed_at IS NULL AND output_digest IS NULL "
            "AND marker_sha256 IS NULL) OR "
            "(phase = 'effect_succeeded' AND effect_started_at IS NOT NULL "
            "AND effect_completed_at IS NOT NULL "
            "AND output_digest IS NOT NULL "
            "AND output_digest ~ '^[0-9a-f]{64}$' "
            "AND marker_sha256 IS NOT NULL "
            "AND marker_sha256 ~ '^[0-9a-f]{64}$')",
            name=conv("ck_backup_command_executions_phase_evidence"),
        ),
        {"schema": "ops"},
    )

    command_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("ops.domain_commands.command_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    effect_kind: Mapped[str] = mapped_column(Text, nullable=False)
    effect_token: Mapped[str] = mapped_column(Text, nullable=False)
    phase: Mapped[str] = mapped_column(Text, nullable=False)
    backup_id: Mapped[str] = mapped_column(Text, nullable=False)
    app_db: Mapped[str | None] = mapped_column(Text)
    dagster_db: Mapped[str | None] = mapped_column(Text)
    rustfs_volume: Mapped[str | None] = mapped_column(Text)
    marker_key: Mapped[str] = mapped_column(Text, nullable=False)
    input_digest: Mapped[str] = mapped_column(Text, nullable=False)
    prepared_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output_digest: Mapped[str | None] = mapped_column(Text)
    marker_sha256: Mapped[str | None] = mapped_column(Text)
    prepared_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    effect_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effect_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OfflineUploadCommandExecutionRow(Base):
    """Offline object/Dagster side effect의 explicit recovery state machine."""

    __tablename__ = "offline_upload_command_executions"
    __table_args__ = (
        CheckConstraint(
            "effect_kind IN ('create', 'delete', 'load')",
            name=conv("ck_offline_upload_command_executions_effect_kind"),
        ),
        CheckConstraint(
            "phase IN ('prepared', 'effect_started', 'effect_succeeded')",
            name=conv("ck_offline_upload_command_executions_phase"),
        ),
        CheckConstraint(
            "input_digest ~ '^[0-9a-f]{64}$'",
            name=conv("ck_offline_upload_command_executions_input_digest"),
        ),
        CheckConstraint(
            "(effect_kind <> 'create') OR "
            "(storage_backend IS NOT NULL AND btrim(storage_backend) <> '' "
            "AND bucket IS NOT NULL AND btrim(bucket) <> '' "
            "AND storage_key IS NOT NULL AND btrim(storage_key) <> '' "
            "AND content_type IS NOT NULL AND btrim(content_type) <> '' "
            "AND byte_size IS NOT NULL AND byte_size > 0 "
            "AND content_sha256 IS NOT NULL "
            "AND content_sha256 ~ '^[0-9a-f]{64}$' "
            "AND metadata_digest IS NOT NULL "
            "AND metadata_digest ~ '^[0-9a-f]{64}$')",
            name=conv("ck_offline_upload_command_executions_create_identity"),
        ),
        CheckConstraint(
            "(phase = 'prepared' AND effect_started_at IS NULL "
            "AND effect_completed_at IS NULL AND output_digest IS NULL "
            "AND dagster_run_id IS NULL) OR "
            "(phase = 'effect_started' AND effect_started_at IS NOT NULL "
            "AND effect_completed_at IS NULL AND output_digest IS NULL "
            "AND dagster_run_id IS NULL) OR "
            "(phase = 'effect_succeeded' AND effect_started_at IS NOT NULL "
            "AND effect_completed_at IS NOT NULL "
            "AND output_digest IS NOT NULL "
            "AND output_digest ~ '^[0-9a-f]{64}$')",
            name=conv("ck_offline_upload_command_executions_phase_evidence"),
        ),
        CheckConstraint(
            "(effect_kind <> 'load' OR phase <> 'effect_succeeded') OR "
            "(load_job_id IS NOT NULL AND dagster_run_id IS NOT NULL "
            "AND btrim(dagster_run_id) <> '')",
            name=conv("ck_offline_upload_command_executions_load_proof"),
        ),
        {"schema": "ops"},
    )

    command_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("ops.domain_commands.command_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    effect_kind: Mapped[str] = mapped_column(Text, nullable=False)
    phase: Mapped[str] = mapped_column(Text, nullable=False)
    upload_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    storage_backend: Mapped[str | None] = mapped_column(Text)
    bucket: Mapped[str | None] = mapped_column(Text)
    storage_key: Mapped[str | None] = mapped_column(Text)
    content_type: Mapped[str | None] = mapped_column(Text)
    byte_size: Mapped[int | None] = mapped_column(BigInteger)
    content_sha256: Mapped[str | None] = mapped_column(Text)
    metadata_digest: Mapped[str | None] = mapped_column(Text)
    load_job_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    dagster_run_id: Mapped[str | None] = mapped_column(Text)
    input_digest: Mapped[str] = mapped_column(Text, nullable=False)
    output_digest: Mapped[str | None] = mapped_column(Text)
    prepared_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    effect_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effect_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# =============================================================================
# ops.cache_target_writer_drain_*  (T-VN-41D private control plane)
# =============================================================================


class CacheTargetWriterDrainLeaseRow(Base):
    """Map writer drain의 durable owner lease (공개 REST 미노출)."""

    __tablename__ = "cache_target_writer_drain_leases"
    __table_args__ = (
        UniqueConstraint(
            "owner_kind",
            "owner_id",
            name=conv("uq_cache_target_writer_drain_leases_owner"),
        ),
        CheckConstraint(
            f"owner_kind IN ({_sql_text_literals(WRITER_DRAIN_OWNER_KINDS)})",
            name=conv("ck_cache_target_writer_drain_leases_owner_kind"),
        ),
        CheckConstraint(
            f"state IN ({_sql_text_literals(WRITER_DRAIN_LEASE_STATES)})",
            name=conv("ck_cache_target_writer_drain_leases_state"),
        ),
        CheckConstraint(
            "snapshot_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_cache_target_writer_drain_leases_snapshot_sha256"),
        ),
        CheckConstraint(
            "receipt_sha256 IS NULL OR receipt_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_cache_target_writer_drain_leases_receipt_sha256"),
        ),
        CheckConstraint(
            "receipt_prior_sha256 IS NULL OR receipt_prior_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_cache_target_writer_drain_leases_receipt_prior_sha256"),
        ),
        CheckConstraint(
            "failure_code IS NULL OR failure_code ~ '^[A-Z][A-Z0-9_]{0,63}$'",
            name=conv("ck_cache_target_writer_drain_leases_failure_code"),
        ),
        CheckConstraint(
            "(state <> 'draining') = (receipt_sha256 IS NOT NULL "
            "AND receipt_operation IS NOT NULL) AND "
            "(receipt_operation IS NULL OR receipt_operation IN "
            f"({_sql_text_literals(WRITER_DRAIN_RECEIPT_OPERATIONS)}))",
            name=conv("ck_cache_target_writer_drain_leases_receipt"),
        ),
        CheckConstraint(
            "(state = 'restored') = (restored_at IS NOT NULL)",
            name=conv("ck_cache_target_writer_drain_leases_restored_at"),
        ),
        Index(
            "uq_cache_target_writer_drain_leases_active",
            text("(1)"),
            unique=True,
            postgresql_where=text("state IN ('draining','drained','restoring')"),
        ),
        Index(
            "idx_cache_target_writer_drain_leases_owner_history",
            "owner_kind",
            "owner_id",
            text("created_at DESC"),
        ),
        {"schema": "ops"},
    )

    lease_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    owner_kind: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    receipt_sha256: Mapped[str | None] = mapped_column(Text)
    receipt_operation: Mapped[str | None] = mapped_column(Text)
    receipt_prior_sha256: Mapped[str | None] = mapped_column(Text)
    failure_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CacheTargetWriterDrainInstigationRow(Base):
    """lease 시작 당시 schedule/sensor의 exact identity와 원래 상태."""

    __tablename__ = "cache_target_writer_drain_instigations"
    __table_args__ = (
        CheckConstraint(
            f"kind IN ({_sql_text_literals(WRITER_DRAIN_INSTIGATION_KINDS)})",
            name=conv("ck_cache_target_writer_drain_instigations_kind"),
        ),
        CheckConstraint(
            "selector_id = btrim(selector_id) AND selector_id <> '' AND "
            "state_id = btrim(state_id) AND state_id <> '' AND "
            "origin_id = btrim(origin_id) AND origin_id <> '' AND "
            "instigation_name = btrim(instigation_name) AND instigation_name <> '' AND "
            "repository_name = btrim(repository_name) AND repository_name <> '' AND "
            "repository_location_name = btrim(repository_location_name) "
            "AND repository_location_name <> ''",
            name=conv("ck_cache_target_writer_drain_instigations_identity"),
        ),
        CheckConstraint(
            f"pause_result IN ({_sql_text_literals(WRITER_DRAIN_PAUSE_RESULTS)}) AND "
            f"restore_result IN ({_sql_text_literals(WRITER_DRAIN_RESTORE_RESULTS)})",
            name=conv("ck_cache_target_writer_drain_instigations_results"),
        ),
        CheckConstraint(
            "(was_running AND pause_result <> 'not_required') OR "
            "(NOT was_running AND pause_result = 'not_required' "
            "AND restore_result = 'not_requested')",
            name=conv("ck_cache_target_writer_drain_instigations_original_state"),
        ),
        # 470(T-WRITER-DRAIN-RESTORE): 원래 상태의 출처. NULL 둘은 470 이전 lease 행이다.
        # 저장 상태가 없던(코드 기본값) 것은 실행 여부가 코드 기본값과 같다.
        CheckConstraint(
            "(default_running IS NULL AND had_stored_status IS NULL) OR "
            "(default_running IS NOT NULL AND had_stored_status IS NOT NULL "
            "AND (had_stored_status OR was_running = default_running))",
            name=conv("ck_cache_target_writer_drain_instigations_status_origin"),
        ),
        CheckConstraint(
            "kind = 'sensor' OR paused_cursor IS NULL",
            name=conv("ck_cache_target_writer_drain_instigations_paused_cursor"),
        ),
        ForeignKeyConstraint(
            ["lease_id"],
            ["ops.cache_target_writer_drain_leases.lease_id"],
            ondelete="RESTRICT",
            name=conv("fk_cache_target_writer_drain_instigations_lease"),
        ),
        Index(
            "idx_cache_target_writer_drain_instigations_lease",
            "lease_id",
        ),
        {"schema": "ops"},
    )

    lease_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    selector_id: Mapped[str] = mapped_column(Text, primary_key=True)
    state_id: Mapped[str] = mapped_column(Text, nullable=False)
    origin_id: Mapped[str] = mapped_column(Text, nullable=False)
    instigation_name: Mapped[str] = mapped_column(Text, nullable=False)
    repository_name: Mapped[str] = mapped_column(Text, nullable=False)
    repository_location_name: Mapped[str] = mapped_column(Text, nullable=False)
    was_running: Mapped[bool] = mapped_column(Boolean, nullable=False)
    pause_result: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pending'"),
    )
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restore_result: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'not_requested'"),
    )
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 코드에 선언된 기본 상태가 RUNNING인가(Dagster ``defaultStatus``).
    default_running: Mapped[bool | None] = mapped_column(Boolean)
    #: lease 시작 때 명시 저장 상태(RUNNING/STOPPED)가 있었는가(Dagster ``canReset``). 거짓이면
    #: 코드 기본값(``DECLARED_IN_CODE``)으로 돌던 것이라 restore가 ``reset*``으로 되돌린다.
    had_stored_status: Mapped[bool | None] = mapped_column(Boolean)
    #: pause 직후(멈춘 상태) sensor cursor — 관측 기록. restore는 이 값으로 되감지 않는다.
    paused_cursor: Mapped[str | None] = mapped_column(Text)


class CacheTargetWriterDrainRunRow(Base):
    """lease가 발견한 Dagster run과 terminal cancel의 one-shot reservation."""

    __tablename__ = "cache_target_writer_drain_runs"
    __table_args__ = (
        CheckConstraint(
            "dagster_run_id = btrim(dagster_run_id) AND dagster_run_id <> '' AND "
            "initial_status = btrim(initial_status) AND initial_status <> ''",
            name=conv("ck_cache_target_writer_drain_runs_identity"),
        ),
        CheckConstraint(
            f"cancel_result IN ({_sql_text_literals(WRITER_DRAIN_CANCEL_RESULTS)})",
            name=conv("ck_cache_target_writer_drain_runs_cancel_result"),
        ),
        CheckConstraint(
            "terminal_status IS NULL OR terminal_status ~ '^[A-Z_]+$'",
            name=conv("ck_cache_target_writer_drain_runs_terminal_status"),
        ),
        CheckConstraint(
            "(cancel_result = 'pending' AND cancel_reserved_at IS NULL "
            "AND cancel_dispatched_at IS NULL AND terminal_status IS NULL) OR "
            "(cancel_result IN ('reserved','outcome_uncertain') "
            "AND cancel_reserved_at IS NOT NULL AND cancel_dispatched_at IS NULL "
            "AND terminal_status IS NULL) OR "
            "(cancel_result = 'dispatched' AND cancel_reserved_at IS NOT NULL "
            "AND cancel_dispatched_at IS NOT NULL AND terminal_status IS NULL) OR "
            "(cancel_result = 'terminal' AND terminal_status IS NOT NULL)",
            name=conv("ck_cache_target_writer_drain_runs_cancel_evidence"),
        ),
        ForeignKeyConstraint(
            ["lease_id"],
            ["ops.cache_target_writer_drain_leases.lease_id"],
            ondelete="RESTRICT",
            name=conv("fk_cache_target_writer_drain_runs_lease"),
        ),
        Index("idx_cache_target_writer_drain_runs_lease", "lease_id"),
        {"schema": "ops"},
    )

    lease_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    dagster_run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    initial_status: Mapped[str] = mapped_column(Text, nullable=False)
    cancel_result: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pending'"),
    )
    cancel_reserved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terminal_status: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


# =============================================================================
# ops.pipeline_cancellations / members / runs  (ADR-064 T-ADM-C3d)
# =============================================================================


class PipelineCancellationRow(Base):
    """계층형 취소 workflow attempt."""

    __tablename__ = "pipeline_cancellations"
    __table_args__ = (
        CheckConstraint(
            f"root_kind IN ({_sql_text_literals(PIPELINE_CANCELLATION_ROOT_KIND_VALUES)})",
            name="ck_pipeline_cancellations_root_kind",
        ),
        CheckConstraint(
            f"status IN ({_sql_text_literals(PIPELINE_CANCELLATION_STATUS_VALUES)})",
            name="ck_pipeline_cancellations_status",
        ),
        CheckConstraint(
            "previous_cancellation_id IS NULL OR previous_cancellation_id <> cancellation_id",
            name="ck_pipeline_cancellations_previous",
        ),
        CheckConstraint(
            "(status = 'in_progress' AND finished_at IS NULL) OR "
            "(status <> 'in_progress' AND finished_at IS NOT NULL)",
            name="ck_pipeline_cancellations_finished",
        ),
        CheckConstraint(
            "(status IN ('in_progress','completed') AND error IS NULL) OR "
            "(status IN ('retryable','failed') AND error IS NOT NULL "
            " AND jsonb_typeof(error) = 'object')",
            name="ck_pipeline_cancellations_error_shape",
        ),
        Index(
            "uq_pipeline_cancellations_active_root",
            "root_kind",
            "root_id",
            unique=True,
            postgresql_where=text("status = 'in_progress'"),
        ),
        Index(
            "idx_pipeline_cancellations_root_history",
            "root_kind",
            "root_id",
            text("requested_at DESC"),
            text("cancellation_id DESC"),
        ),
        Index(
            "idx_pipeline_cancellations_previous",
            "previous_cancellation_id",
        ),
        {"schema": "ops"},
    )

    cancellation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    previous_cancellation_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.pipeline_cancellations.cancellation_id",
            ondelete="RESTRICT",
        ),
    )
    root_kind: Mapped[str] = mapped_column(Text, nullable=False)
    root_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'in_progress'"),
    )
    requested_by: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PipelineCancellationRunRow(Base):
    """attempt 안에서 한 번만 terminate할 Dagster run."""

    __tablename__ = "pipeline_cancellation_runs"
    __table_args__ = (
        CheckConstraint(
            f"result IN ({_sql_text_literals(PIPELINE_CANCELLATION_RESULT_VALUES)})",
            name=conv("ck_pipeline_cancellation_runs_ck_pipeline_cancellation__5a49"),
        ),
        CheckConstraint(
            "(termination_reserved_at IS NULL OR initial_status IS NOT NULL) AND ("
            " (result = 'pending' AND terminal_status IS NULL AND error IS NULL) OR "
            " (result = 'cancelled' AND terminal_status = 'CANCELED' AND error IS NULL) OR "
            " (result = 'already_terminal' AND "
            "  (terminal_status IS NULL OR terminal_status IN ('SUCCESS','FAILURE')) "
            "  AND error IS NULL) OR "
            " (result = 'cancel_failed' AND terminal_status IS NULL AND error IS NOT NULL "
            "  AND jsonb_typeof(error) = 'object'))",
            name=conv("ck_pipeline_cancellation_runs_ck_pipeline_cancellation__83d7"),
        ),
        CheckConstraint(
            "(engine_started_at IS NULL AND engine_finished_at IS NULL) OR "
            "(result IN ('cancelled','already_terminal') "
            "AND engine_finished_at IS NOT NULL "
            "AND (engine_started_at IS NULL OR "
            "engine_started_at <= engine_finished_at))",
            name=conv("ck_pipeline_cancellation_runs_ck_pipeline_cancellation__3296"),
        ),
        ForeignKeyConstraint(
            ["cancellation_id"],
            ["ops.pipeline_cancellations.cancellation_id"],
            ondelete="RESTRICT",
            name="fk_pipeline_cancellation_runs_attempt",
        ),
        {"schema": "ops"},
    )

    cancellation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
    )
    dagster_run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    initial_status: Mapped[str | None] = mapped_column(Text)
    termination_reserved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pending'"),
    )
    terminal_status: Mapped[str | None] = mapped_column(Text)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    engine_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    engine_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PipelineCancellationMemberRow(Base):
    """attempt의 frozen canonical import job과 대상별 실제 결과."""

    __tablename__ = "pipeline_cancellation_members"
    __table_args__ = (
        CheckConstraint(
            f"result IN ({_sql_text_literals(PIPELINE_CANCELLATION_RESULT_VALUES)})",
            name=conv("ck_pipeline_cancellation_members_ck_pipeline_cancellati_e484"),
        ),
        CheckConstraint(
            "(result = 'pending' AND terminal_status IS NULL AND error IS NULL) OR "
            "(result = 'cancelled' AND terminal_status = 'cancelled' AND error IS NULL) OR "
            "(result = 'already_terminal' "
            " AND terminal_status IN ('done','failed','cancelled') AND error IS NULL) OR "
            "(result = 'cancel_failed' AND terminal_status IS NULL AND error IS NOT NULL "
            " AND jsonb_typeof(error) = 'object')",
            name=conv("ck_pipeline_cancellation_members_ck_pipeline_cancellati_36d3"),
        ),
        CheckConstraint(
            "operation_kind IS NULL OR "
            "(operation_kind = btrim(operation_kind) AND operation_kind <> '')",
            name=conv("ck_pipeline_cancellation_members_operation_kind"),
        ),
        CheckConstraint(
            "requires_run_termination = "
            "(dagster_run_id IS NOT NULL AND (initial_status = 'running' OR "
            "(initial_status = 'queued' AND COALESCE(operation_kind IN "
            "('provider_feature_load_run','provider_feature_load'), false))))",
            name=conv("ck_pipeline_cancellation_members_ck_pipeline_cancellati_c38b"),
        ),
        ForeignKeyConstraint(
            ["cancellation_id"],
            ["ops.pipeline_cancellations.cancellation_id"],
            ondelete="RESTRICT",
            name="fk_pipeline_cancellation_members_attempt",
        ),
        ForeignKeyConstraint(
            ["cancellation_id", "dagster_run_id"],
            [
                "ops.pipeline_cancellation_runs.cancellation_id",
                "ops.pipeline_cancellation_runs.dagster_run_id",
            ],
            ondelete="RESTRICT",
            name="fk_pipeline_cancellation_members_run",
        ),
        Index(
            "idx_pipeline_cancellation_members_job",
            "job_id",
            text("updated_at DESC"),
            text("cancellation_id DESC"),
        ),
        Index(
            "idx_pipeline_cancellation_members_run",
            "cancellation_id",
            "dagster_run_id",
        ),
        {"schema": "ops"},
    )

    cancellation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
    )
    job_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.import_jobs.job_id",
            name="fk_pipeline_cancellation_members_job",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    dagster_run_id: Mapped[str | None] = mapped_column(Text)
    operation_kind: Mapped[str | None] = mapped_column(Text)
    requires_run_termination: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    initial_status: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pending'"),
    )
    terminal_status: Mapped[str | None] = mapped_column(Text)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# ops.integrity_observation_* / data_integrity_violations / poi_cache_*
# =============================================================================


class IntegrityObservationScopeRow(Base):
    """canonical dataset별 monotonic observation generation fence."""

    __tablename__ = "integrity_observation_scopes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_integrity_observation_scopes_dataset",
        ),
        UniqueConstraint(
            "provider_dataset_id",
            name="uq_integrity_observation_scopes_dataset",
        ),
        CheckConstraint(
            "latest_generation >= 0 "
            "AND latest_authoritative_generation >= 0 "
            "AND latest_authoritative_generation <= latest_generation",
            name=conv("ck_integrity_observation_scopes_ck_integrity_observatio_2e27"),
        ),
        {"schema": "ops"},
    )

    integrity_observation_scope_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    latest_generation: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    latest_authoritative_generation: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class IntegrityObservationRunRow(Base):
    """한 external Dagster run의 불변 generation과 authoritative receipt."""

    __tablename__ = "integrity_observation_runs"
    __table_args__ = (
        CheckConstraint(
            "generation > 0",
            name=conv("ck_integrity_observation_runs_ck_integrity_observation__b773"),
        ),
        CheckConstraint(
            "external_run_id = btrim(external_run_id) AND external_run_id <> ''",
            name=conv("ck_integrity_observation_runs_ck_integrity_observation__c764"),
        ),
        CheckConstraint(
            "status IN ('collecting','authoritative','superseded')",
            name=conv("ck_integrity_observation_runs_ck_integrity_observation__5835"),
        ),
        CheckConstraint(
            "source_observations >= 0 "
            "AND findings_observed >= 0 "
            "AND findings_unique >= 0 "
            "AND findings_upserted >= 0 "
            "AND findings_unique <= findings_observed "
            "AND findings_upserted <= findings_unique",
            name=conv("ck_integrity_observation_runs_ck_integrity_observation__0779"),
        ),
        CheckConstraint(
            "(status = 'collecting' AND completed_at IS NULL) "
            "OR (status IN ('authoritative','superseded') "
            "AND completed_at IS NOT NULL)",
            name=conv("ck_integrity_observation_runs_ck_integrity_observation__b94e"),
        ),
        ForeignKeyConstraint(
            ["integrity_observation_scope_id"],
            ["ops.integrity_observation_scopes.integrity_observation_scope_id"],
            name=conv("fk_integrity_observation_runs_scope"),
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "integrity_observation_scope_id",
            "generation",
            name=conv("uq_integrity_observation_runs_generation_v2"),
        ),
        UniqueConstraint(
            "integrity_observation_scope_id",
            "external_run_id",
            name=conv("uq_integrity_observation_runs_external_run_v2"),
        ),
        Index(
            "idx_integrity_observation_runs_scope_status",
            "integrity_observation_scope_id",
            "status",
            text("generation DESC"),
        ),
        {"schema": "ops"},
    )

    observation_run_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    integrity_observation_scope_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    external_run_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'collecting'"),
    )
    source_observations: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    findings_observed: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    findings_unique: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    findings_upserted: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IntegrityFindingObservationRow(Base):
    """observation run이 실제로 본 dedupe key의 불변 집합."""

    __tablename__ = "integrity_finding_observations"
    __table_args__ = (
        CheckConstraint(
            "dedupe_key ~ '^av2_[0-9a-f]{64}$'",
            name=conv("ck_integrity_finding_observations_ck_integrity_finding__49d3"),
        ),
        ForeignKeyConstraint(
            ["observation_run_id"],
            ["ops.integrity_observation_runs.observation_run_id"],
            name=conv("fk_integrity_finding_observations_run"),
            ondelete="CASCADE",
        ),
        Index(
            "idx_integrity_finding_observations_key_run",
            "dedupe_key",
            "observation_run_id",
        ),
        {"schema": "ops"},
    )

    observation_run_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(Text, primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class DataIntegrityViolationRow(Base):
    """``ops.data_integrity_violations`` row mapping — 이슈 1건 = 운영 큐 1행."""

    __tablename__ = "data_integrity_violations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_data_integrity_violations_dataset",
        ),
        CheckConstraint(
            "severity IN ('info','warning','error','critical')",
            name="ck_violations_severity",
        ),
        CheckConstraint(
            "status IN ('open','acknowledged','resolved','ignored')",
            name="ck_violations_status",
        ),
        Index(
            "idx_violations_type_status",
            "violation_type",
            "status",
        ),
        # T-VN-H30A (migration 0067): 열린 이슈에 한해 dedupe_key 1건으로 접는다.
        # 파이프라인이 매 run 같은 export를 전량 재생해도 큐가 부풀지 않게 하는 근거이며,
        # ``sync_integrity_findings``의 ON CONFLICT 추론 대상이다.
        Index(
            "uq_violations_open_dedupe_key",
            text("(payload ->> 'dedupe_key')"),
            unique=True,
            postgresql_where=text("status IN ('open', 'acknowledged') AND payload ? 'dedupe_key'"),
        ),
        Index(
            "idx_violations_feature",
            "feature_id",
            postgresql_where=text("feature_id IS NOT NULL"),
        ),
        Index(
            "idx_violations_source_record",
            "source_record_key",
            postgresql_where=text("source_record_key IS NOT NULL"),
        ),
        Index(
            "idx_violations_detected_brin",
            "detected_at",
            postgresql_using="brin",
        ),
        Index(
            "idx_violations_status_seen",
            "status",
            text("last_seen_at DESC"),
            text("issue_id DESC"),
        ),
        Index(
            "idx_data_integrity_violations_dataset_status",
            "provider_dataset_id",
            "status",
            text("last_seen_at DESC"),
            postgresql_where=text("provider_dataset_id IS NOT NULL"),
        ),
        Index(
            "idx_violations_feature_seen",
            "feature_id",
            text("last_seen_at DESC"),
            text("issue_id DESC"),
            postgresql_where=text("feature_id IS NOT NULL"),
        ),
        {"schema": "ops"},
    )

    issue_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    provider_dataset_id: Mapped[int | None] = mapped_column(BigInteger)
    source_record_key: Mapped[str | None] = mapped_column(
        String,
        ForeignKey(
            "provider_sync.source_records.source_record_key",
            ondelete="SET NULL",
        ),
    )
    feature_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="SET NULL"),
    )
    violation_type: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'open'"),
    )
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PoiCacheTargetRow(Base):
    """``ops.poi_cache_targets`` row mapping — 외부 POI/cache target."""

    __tablename__ = "poi_cache_targets"
    __table_args__ = (
        CheckConstraint(
            "scope_mode IN ('center_radius','sigungu_by_radius')",
            name="ck_poi_cache_targets_scope_mode",
        ),
        CheckConstraint(
            "refresh_policy IN ('provider_default','follow_system','allow_targeted','disabled')",
            name="ck_poi_cache_targets_refresh_policy",
        ),
        CheckConstraint(
            "radius_km > 0 AND radius_km <= 100",
            name="ck_poi_cache_targets_radius",
        ),
        CheckConstraint(
            "ST_X(coord) BETWEEN 124.0 AND 132.0 AND ST_Y(coord) BETWEEN 33.0 AND 39.5",
            name="ck_poi_cache_targets_coord",
        ),
        CheckConstraint(
            "coord_precision_digits BETWEEN 3 AND 8",
            name="ck_poi_cache_targets_precision",
        ),
        CheckConstraint(
            "lock_version >= 1",
            name="ck_poi_cache_targets_lock_version",
        ),
        CheckConstraint(
            "external_system <> '' AND char_length(external_system) <= 112 "
            "AND external_system = "
            f"btrim(external_system, {_CANONICAL_WHITESPACE_SQL}) "
            "AND external_system = normalize(external_system, NFC)",
            name=conv("ck_poi_cache_targets_external_system_identity"),
        ),
        CheckConstraint(
            "target_key <> '' AND char_length(target_key) <= 512 "
            "AND target_key = "
            f"btrim(target_key, {_CANONICAL_WHITESPACE_SQL}) "
            "AND target_key = normalize(target_key, NFC)",
            name=conv("ck_poi_cache_targets_target_key_identity"),
        ),
        Index(
            "uq_poi_cache_targets_active_key",
            "external_system",
            "target_key",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_poi_cache_targets_source_identity",
            "target_id",
            "external_system",
            "target_key",
            unique=True,
        ),
        Index(
            "idx_poi_cache_targets_coord_5179",
            "coord_5179",
            postgresql_using="gist",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_poi_cache_targets_next_refresh",
            "next_eligible_refresh_at",
            postgresql_where=text("deleted_at IS NULL AND update_enabled"),
        ),
        {"schema": "ops"},
    )

    target_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    lock_version: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )
    external_system: Mapped[str] = mapped_column(Text, nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    lon: Mapped[Any] = mapped_column(Numeric(12, 8), nullable=False)
    lat: Mapped[Any] = mapped_column(Numeric(12, 8), nullable=False)
    coord: Mapped[Any] = mapped_column(
        Geometry("POINT", srid=4326, spatial_index=False),
        nullable=False,
    )
    coord_5179: Mapped[Any] = mapped_column(
        Geometry("POINT", srid=5179, spatial_index=False),
        Computed("ST_Transform(coord, 5179)", persisted=True),
    )
    coord_precision_digits: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        server_default=text("6"),
    )
    coord_key: Mapped[str] = mapped_column(Text, nullable=False)
    radius_km: Mapped[Any] = mapped_column(Numeric(8, 3), nullable=False)
    scope_mode: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'center_radius'"),
    )
    update_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    refresh_policy: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'provider_default'"),
    )
    provider_overrides: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    last_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_eligible_refresh_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PoiCacheTargetFeatureLinkRow(Base):
    """``ops.poi_cache_target_feature_links`` row mapping."""

    __tablename__ = "poi_cache_target_feature_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_poi_cache_target_feature_links_dataset",
        ),
        CheckConstraint(
            "relation IN ('within_radius','same_sigungu','manual')",
            name="ck_poi_cache_link_relation",
        ),
        Index(
            "idx_poi_cache_links_feature",
            "feature_id",
            postgresql_where=text("active"),
        ),
        Index(
            "idx_poi_cache_target_feature_links_dataset",
            "provider_dataset_id",
            postgresql_where=text("active AND provider_dataset_id IS NOT NULL"),
        ),
        {"schema": "ops"},
    )

    target_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.poi_cache_targets.target_id", ondelete="CASCADE"),
        primary_key=True,
    )
    feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="CASCADE"),
        primary_key=True,
    )
    provider_dataset_id: Mapped[int | None] = mapped_column(BigInteger)
    distance_m: Mapped[Any | None] = mapped_column(Numeric(12, 2))
    relation: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'within_radius'"),
    )
    active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PoiCacheTargetStreamRow(Base):
    """외부 system별 cache target stream control."""

    __tablename__ = "poi_cache_target_streams"
    __table_args__ = (
        CheckConstraint(
            "external_system <> '' AND char_length(external_system) <= 112 "
            "AND external_system = "
            f"btrim(external_system, {_CANONICAL_WHITESPACE_SQL}) "
            "AND external_system = normalize(external_system, NFC)",
            name=conv("ck_poi_cache_target_streams_ck_cache_target_streams_ext_40b1"),
        ),
        CheckConstraint(
            "btrim(consumer_id) <> '' AND char_length(consumer_id) <= 128",
            name=conv("ck_poi_cache_target_streams_ck_cache_target_streams_consumer"),
        ),
        CheckConstraint(
            "restore_epoch > 0 AND control_version > 0",
            name=conv("ck_poi_cache_target_streams_ck_cache_target_streams_versions"),
        ),
        CheckConstraint(
            "status IN ('ready','fenced','blocked')",
            name=conv("ck_poi_cache_target_streams_ck_cache_target_streams_status"),
        ),
        CheckConstraint(
            "(status = 'blocked') = (blocked_event_id IS NOT NULL)",
            name=conv("ck_poi_cache_target_streams_ck_cache_target_streams_blocked"),
        ),
        {"schema": "ops"},
    )

    external_system: Mapped[str] = mapped_column(Text, primary_key=True)
    consumer_id: Mapped[str] = mapped_column(Text, nullable=False)
    restore_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    control_version: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'fenced'"),
    )
    blocked_event_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_outbox_events.event_id",
            name="fk_cache_target_streams_blocked_event",
            ondelete="RESTRICT",
        ),
    )
    last_barrier_command_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "ops.domain_commands.command_id",
            name="fk_cache_target_streams_barrier_command",
            ondelete="RESTRICT",
        ),
    )
    consumer_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PoiCacheTargetRestoreFenceRow(Base):
    """restore epoch CAS와 barrier receipt의 불변 이력."""

    __tablename__ = "poi_cache_target_restore_fences"
    __table_args__ = (
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_restore_fences_ck_cache_target_rest_322d"),
        ),
        CheckConstraint(
            "restore_epoch = previous_restore_epoch + 1",
            name=conv("ck_poi_cache_target_restore_fences_ck_cache_target_rest_49d3"),
        ),
        CheckConstraint(
            "control_version = previous_control_version + 1",
            name=conv("ck_poi_cache_target_restore_fences_ck_cache_target_rest_62e5"),
        ),
        CheckConstraint(
            "superseded_delivery_count >= 0",
            name=conv("ck_poi_cache_target_restore_fences_ck_cache_target_rest_9c5b"),
        ),
        CheckConstraint(
            "invalidated_claim_count >= 0",
            name=conv("ck_poi_cache_target_restore_fences_ck_cache_target_rest_e080"),
        ),
        CheckConstraint(
            "(superseded_reconciliation_count = 0 "
            "AND superseded_reconciliation_request_id IS NULL) OR "
            "(superseded_reconciliation_count = 1 "
            "AND superseded_reconciliation_request_id IS NOT NULL)",
            name=conv("ck_poi_cache_target_restore_fences_ck_cache_target_rest_6e67"),
        ),
        CheckConstraint(
            "btrim(reason) <> '' AND char_length(reason) <= 1000",
            name=conv("ck_poi_cache_target_restore_fences_ck_cache_target_rest_3328"),
        ),
        UniqueConstraint(
            "command_id",
            name=conv("uq_cache_target_restore_fences_command"),
        ),
        UniqueConstraint(
            "external_system",
            "restore_epoch",
            name=conv("uq_cache_target_restore_fences_epoch"),
        ),
        ForeignKeyConstraint(
            ["external_system", "superseded_reconciliation_request_id"],
            [
                "ops.poi_cache_target_reconciliation_requests.external_system",
                "ops.poi_cache_target_reconciliation_requests.request_id",
            ],
            name="fk_cache_target_restore_fences_superseded_reconciliation",
            ondelete="RESTRICT",
        ),
        {"schema": "ops"},
    )

    fence_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    external_system: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "ops.poi_cache_target_streams.external_system",
            name="fk_cache_target_restore_fences_stream",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    consumer_id: Mapped[str] = mapped_column(Text, nullable=False)
    command_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "ops.domain_commands.command_id",
            name="fk_cache_target_restore_fences_command",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    previous_restore_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    restore_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_control_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    control_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    invalidated_claim_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    superseded_delivery_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    superseded_reconciliation_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    superseded_reconciliation_request_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PoiCacheTargetSourceHeadRow(Base):
    """natural key별 source generation head와 durable tombstone."""

    __tablename__ = "poi_cache_target_source_heads"
    __table_args__ = (
        CheckConstraint(
            "source_payload_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_source_heads_ck_cache_target_source_b79b"),
        ),
        CheckConstraint(
            "target_key <> '' AND char_length(target_key) <= 512 "
            "AND target_key = "
            f"btrim(target_key, {_CANONICAL_WHITESPACE_SQL}) "
            "AND target_key = normalize(target_key, NFC)",
            name=conv("ck_poi_cache_target_source_heads_ck_cache_target_source_b73c"),
        ),
        CheckConstraint(
            "state IN ('active','deleted')",
            name=conv("ck_poi_cache_target_source_heads_ck_cache_target_source_b31f"),
        ),
        CheckConstraint(
            "restore_epoch > 0 AND source_generation > 0 AND target_sequence >= 0",
            name=conv("ck_poi_cache_target_source_heads_ck_cache_target_source_ebce"),
        ),
        CheckConstraint(
            "state <> 'active' OR target_id IS NOT NULL",
            name=conv("ck_poi_cache_target_source_heads_ck_cache_target_source_0235"),
        ),
        ForeignKeyConstraint(
            ["target_id", "external_system", "target_key"],
            [
                "ops.poi_cache_targets.target_id",
                "ops.poi_cache_targets.external_system",
                "ops.poi_cache_targets.target_key",
            ],
            name=conv("fk_cache_target_source_heads_target"),
            ondelete="RESTRICT",
        ),
        Index(
            "idx_cache_target_source_heads_target",
            "target_id",
            unique=True,
            postgresql_where=text("target_id IS NOT NULL"),
        ),
        {"schema": "ops"},
    )

    external_system: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "ops.poi_cache_target_streams.external_system",
            name="fk_cache_target_source_heads_stream",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    target_key: Mapped[str] = mapped_column(Text, primary_key=True)
    target_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    state: Mapped[str] = mapped_column(Text, nullable=False)
    restore_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_payload_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    last_source_event_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_source_events.event_id",
            name="fk_cache_target_source_heads_last_event",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    target_sequence: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PoiCacheTargetSourceEventRow(Base):
    """source command의 immutable event/replay ledger."""

    __tablename__ = "poi_cache_target_source_events"
    __table_args__ = (
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_source_events_ck_cache_target_sourc_fd1e"),
        ),
        CheckConstraint(
            "source_payload_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_source_events_ck_cache_target_sourc_160e"),
        ),
        CheckConstraint(
            "operation IN ('upsert','delete')",
            name=conv("ck_poi_cache_target_source_events_ck_cache_target_sourc_986c"),
        ),
        CheckConstraint(
            "outcome IN ('applied','stale')",
            name=conv("ck_poi_cache_target_source_events_ck_cache_target_sourc_7859"),
        ),
        CheckConstraint(
            "restore_epoch > 0 AND source_generation > 0",
            name=conv("ck_poi_cache_target_source_events_ck_cache_target_sourc_0ce9"),
        ),
        CheckConstraint(
            "target_lock_version IS NULL OR target_lock_version > 0",
            name=conv("ck_cache_target_source_events_target_lock_version"),
        ),
        CheckConstraint(
            "outcome <> 'applied' OR (target_id IS NOT NULL AND target_lock_version IS NOT NULL)",
            name=conv("ck_cache_target_source_events_applied_target_receipt"),
        ),
        ForeignKeyConstraint(
            ["external_system", "target_key"],
            [
                "ops.poi_cache_target_source_heads.external_system",
                "ops.poi_cache_target_source_heads.target_key",
            ],
            name=conv("fk_cache_target_source_events_head"),
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "external_system",
            "idempotency_key",
            name=conv("uq_cache_target_source_events_idempotency"),
        ),
        UniqueConstraint(
            "external_system",
            "target_key",
            "restore_epoch",
            "source_generation",
            name=conv("uq_cache_target_source_events_generation"),
        ),
        Index(
            "idx_cache_target_source_events_head_time",
            "external_system",
            "target_key",
            text("recorded_at DESC"),
            "event_id",
        ),
        {"schema": "ops"},
    )

    event_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    external_system: Mapped[str] = mapped_column(Text, nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    restore_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    source_payload_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_targets.target_id",
            name="fk_cache_target_source_events_target",
            ondelete="RESTRICT",
        ),
    )
    target_lock_version: Mapped[int | None] = mapped_column(BigInteger)
    refresh_request_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.feature_update_requests.request_id",
            name="fk_cache_target_source_events_refresh_request",
            ondelete="RESTRICT",
        ),
    )
    job_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.import_jobs.job_id",
            name="fk_cache_target_source_events_job",
            ondelete="RESTRICT",
        ),
    )
    domain_command_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "ops.domain_commands.command_id",
            name="fk_cache_target_source_events_domain_command",
            ondelete="RESTRICT",
        ),
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PoiCacheTargetRefreshMemberRow(Base):
    """refresh request 시작 시 캡처한 target source stamp."""

    __tablename__ = "poi_cache_target_refresh_members"
    __table_args__ = (
        CheckConstraint(
            "restore_epoch > 0 AND source_generation > 0",
            name=conv("ck_poi_cache_target_refresh_members_ck_cache_target_ref_d752"),
        ),
        ForeignKeyConstraint(
            ["external_system", "target_key"],
            [
                "ops.poi_cache_target_source_heads.external_system",
                "ops.poi_cache_target_source_heads.target_key",
            ],
            name=conv("fk_cache_target_refresh_members_head"),
            ondelete="RESTRICT",
        ),
        Index(
            "idx_cache_target_refresh_members_target",
            "target_id",
            "request_id",
        ),
        {"schema": "ops"},
    )

    request_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.feature_update_requests.request_id",
            name="fk_cache_target_refresh_members_request",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    target_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_targets.target_id",
            name="fk_cache_target_refresh_members_target",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    external_system: Mapped[str] = mapped_column(Text, nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    restore_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PoiCacheTargetReconciliationRequestRow(Base):
    """operator가 요청한 snapshot reconciliation lifecycle."""

    __tablename__ = "poi_cache_target_reconciliation_requests"
    __table_args__ = (
        CheckConstraint(
            "btrim(reason) <> '' AND char_length(reason) <= 1000",
            name=conv("ck_cache_target_reconciliation_requests_reason"),
        ),
        CheckConstraint(
            "status IN ('preparing','running','succeeded','failed','superseded')",
            name=conv("ck_cache_target_reconciliation_requests_status"),
        ),
        CheckConstraint(
            "phase_version > 0",
            name=conv("ck_cache_target_reconciliation_requests_phase_version"),
        ),
        CheckConstraint(
            "expected_merkle_root IS NULL OR expected_merkle_root ~ '^[0-9a-f]{64}$'",
            name=conv("ck_cache_target_reconciliation_requests_expected_root"),
        ),
        CheckConstraint(
            "actual_merkle_root IS NULL OR actual_merkle_root ~ '^[0-9a-f]{64}$'",
            name=conv("ck_cache_target_reconciliation_requests_actual_root"),
        ),
        CheckConstraint(
            "(status = 'preparing' AND started_at IS NOT NULL "
            "AND completed_at IS NULL AND snapshot_id IS NULL "
            "AND expected_merkle_root IS NULL AND actual_merkle_root IS NULL "
            "AND error_code IS NULL) OR "
            "(status = 'running' AND started_at IS NOT NULL "
            "AND completed_at IS NULL AND snapshot_id IS NOT NULL "
            "AND expected_merkle_root IS NOT NULL AND actual_merkle_root IS NULL "
            "AND error_code IS NULL) OR "
            "(status = 'succeeded' AND started_at IS NOT NULL "
            "AND completed_at IS NOT NULL AND snapshot_id IS NOT NULL "
            "AND expected_merkle_root IS NOT NULL AND actual_merkle_root IS NOT NULL "
            "AND error_code IS NULL) OR "
            "(status = 'failed' AND started_at IS NOT NULL "
            "AND completed_at IS NOT NULL AND snapshot_id IS NOT NULL "
            "AND expected_merkle_root IS NOT NULL AND actual_merkle_root IS NOT NULL "
            "AND error_code IS NOT NULL) OR "
            "(status = 'superseded' AND started_at IS NOT NULL "
            "AND completed_at IS NOT NULL AND actual_merkle_root IS NULL "
            "AND error_code = 'restore_fenced' AND "
            "((snapshot_id IS NULL AND expected_merkle_root IS NULL) OR "
            "(snapshot_id IS NOT NULL AND expected_merkle_root IS NOT NULL)))",
            name=conv("ck_cache_target_reconciliation_requests_lifecycle"),
        ),
        UniqueConstraint(
            "command_id",
            name=conv("uq_cache_target_reconciliation_requests_command"),
        ),
        UniqueConstraint(
            "external_system",
            "request_id",
            name=conv("uq_cache_target_reconciliation_requests_stream_request"),
        ),
        Index(
            "idx_cache_target_reconciliation_requests_stream_status",
            "external_system",
            "status",
            text("created_at DESC"),
            "request_id",
        ),
        Index(
            "idx_cache_target_reconciliation_requests_snapshot_status",
            "snapshot_id",
            "status",
            postgresql_where=text("snapshot_id IS NOT NULL"),
        ),
        Index(
            "uq_cache_target_reconciliation_requests_active_stream",
            "external_system",
            unique=True,
            postgresql_where=text("status IN ('preparing','running')"),
        ),
        {"schema": "ops"},
    )

    request_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    external_system: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "ops.poi_cache_target_streams.external_system",
            name="fk_cache_target_reconciliation_requests_stream",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    command_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "ops.domain_commands.command_id",
            name="fk_cache_target_reconciliation_requests_command",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'preparing'"),
    )
    phase_version: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )
    snapshot_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_snapshots.snapshot_id",
            name="fk_cache_target_reconciliation_requests_snapshot",
            ondelete="RESTRICT",
        ),
    )
    expected_merkle_root: Mapped[str | None] = mapped_column(Text)
    actual_merkle_root: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PoiCacheTargetOutboxEventRow(Base):
    """PinVi에 전달하는 immutable cache target result event."""

    __tablename__ = "poi_cache_target_outbox_events"
    __table_args__ = (
        CheckConstraint(
            "source_payload_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_outbox_events_ck_cache_target_outbo_400d"),
        ),
        CheckConstraint(
            "payload_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_outbox_events_ck_cache_target_outbo_9411"),
        ),
        CheckConstraint(
            "event_type IN ("
            "'cache_target.state_applied',"
            "'cache_target.links_reconciled',"
            "'refresh_request.status_changed',"
            "'cache_target.reconciled'"
            ")",
            name=conv("ck_poi_cache_target_outbox_events_ck_cache_target_outbo_c9fd"),
        ),
        CheckConstraint(
            "restore_epoch > 0 AND ("
            "(event_scope = 'target' AND target_key IS NOT NULL "
            "AND target_id IS NOT NULL AND source_generation > 0 "
            "AND target_sequence > 0 AND event_type <> 'cache_target.reconciled') OR "
            "(event_scope = 'stream' AND target_key IS NULL "
            "AND target_id IS NULL AND source_generation IS NULL "
            "AND target_sequence IS NULL AND event_type = 'cache_target.reconciled' "
            "AND reconciliation_request_id IS NOT NULL))",
            name=conv("ck_poi_cache_target_outbox_events_ck_cache_target_outbo_6652"),
        ),
        CheckConstraint(
            "event_scope IN ('target','stream')",
            name=conv("ck_poi_cache_target_outbox_events_ck_cache_target_outbox_scope"),
        ),
        CheckConstraint(
            "jsonb_typeof(payload) = 'object'",
            name=conv("ck_poi_cache_target_outbox_events_ck_cache_target_outbo_885c"),
        ),
        ForeignKeyConstraint(
            ["external_system", "target_key"],
            [
                "ops.poi_cache_target_source_heads.external_system",
                "ops.poi_cache_target_source_heads.target_key",
            ],
            name=conv("fk_cache_target_outbox_head"),
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "relay_order",
            name=conv("uq_cache_target_outbox_relay_order"),
        ),
        UniqueConstraint(
            "external_system",
            "target_key",
            "restore_epoch",
            "source_generation",
            "target_sequence",
            name=conv("uq_cache_target_outbox_semantic_order"),
        ),
        Index(
            "idx_cache_target_outbox_stream_order",
            "external_system",
            "relay_order",
        ),
        Index(
            "idx_cache_target_outbox_state_material_order",
            "external_system",
            text("relay_order DESC"),
            postgresql_where=text("event_type = 'cache_target.state_applied'"),
        ),
        {"schema": "ops"},
    )

    event_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    relay_order: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    event_scope: Mapped[str] = mapped_column(Text, nullable=False)
    external_system: Mapped[str] = mapped_column(Text, nullable=False)
    target_key: Mapped[str | None] = mapped_column(Text)
    target_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_targets.target_id",
            name="fk_cache_target_outbox_target",
            ondelete="RESTRICT",
        ),
    )
    restore_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_generation: Mapped[int | None] = mapped_column(BigInteger)
    target_sequence: Mapped[int | None] = mapped_column(BigInteger)
    source_payload_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    payload_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    source_event_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_source_events.event_id",
            name="fk_cache_target_outbox_source_event",
            ondelete="RESTRICT",
        ),
    )
    refresh_request_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.feature_update_requests.request_id",
            name="fk_cache_target_outbox_refresh_request",
            ondelete="RESTRICT",
        ),
    )
    job_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.import_jobs.job_id",
            name="fk_cache_target_outbox_job",
            ondelete="RESTRICT",
        ),
    )
    domain_command_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "ops.domain_commands.command_id",
            name="fk_cache_target_outbox_domain_command",
            ondelete="RESTRICT",
        ),
    )
    reconciliation_request_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_reconciliation_requests.request_id",
            name="fk_cache_target_outbox_reconciliation_request",
            ondelete="RESTRICT",
        ),
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PoiCacheTargetOutboxClaimRow(Base):
    """external system global stream의 단일 active lease."""

    __tablename__ = "poi_cache_target_outbox_claims"
    __table_args__ = (
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_outbox_claims_ck_cache_target_outbo_40df"),
        ),
        CheckConstraint(
            "status IN ('active','acked','expired','invalidated')",
            name=conv("ck_poi_cache_target_outbox_claims_ck_cache_target_outbo_ac7d"),
        ),
        CheckConstraint(
            "first_relay_order > 0 AND last_relay_order >= first_relay_order",
            name=conv("ck_poi_cache_target_outbox_claims_ck_cache_target_outbo_d094"),
        ),
        CheckConstraint(
            "acked_through_relay_order IS NULL OR "
            "acked_through_relay_order BETWEEN first_relay_order AND last_relay_order",
            name=conv("ck_poi_cache_target_outbox_claims_ck_cache_target_outbo_0bdb"),
        ),
        CheckConstraint(
            "(status = 'active' AND completed_at IS NULL) OR "
            "(status <> 'active' AND completed_at IS NOT NULL)",
            name=conv("ck_poi_cache_target_outbox_claims_ck_cache_target_outbo_6de5"),
        ),
        UniqueConstraint(
            "external_system",
            "idempotency_key",
            name=conv("uq_cache_target_outbox_claims_idempotency"),
        ),
        Index(
            "uq_cache_target_outbox_claims_active_stream",
            "external_system",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "idx_cache_target_outbox_claims_lease",
            "lease_expires_at",
            "external_system",
            postgresql_where=text("status = 'active'"),
        ),
        {"schema": "ops"},
    )

    claim_id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    external_system: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "ops.poi_cache_target_streams.external_system",
            name="fk_cache_target_outbox_claims_stream",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    consumer_id: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    lease_token: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    first_relay_order: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_relay_order: Mapped[int] = mapped_column(BigInteger, nullable=False)
    acked_through_relay_order: Mapped[int | None] = mapped_column(BigInteger)
    lease_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PoiCacheTargetOutboxDeliveryRow(Base):
    """outbox event별 retry/dead/terminal 가변 전달 상태."""

    __tablename__ = "poi_cache_target_outbox_deliveries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','leased','retry','dead','delivered','superseded')",
            name=conv("ck_poi_cache_target_outbox_deliveries_ck_cache_target_o_15f4"),
        ),
        CheckConstraint(
            "delivery_version > 0 AND attempt_count >= 0",
            name=conv("ck_poi_cache_target_outbox_deliveries_ck_cache_target_o_59b7"),
        ),
        CheckConstraint(
            "(status = 'leased') = "
            "(claim_id IS NOT NULL AND lease_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL)",
            name=conv("ck_poi_cache_target_outbox_deliveries_ck_cache_target_o_a10f"),
        ),
        CheckConstraint(
            "(status = 'delivered') = (delivered_at IS NOT NULL)",
            name=conv("ck_poi_cache_target_outbox_deliveries_ck_cache_target_o_5f5e"),
        ),
        CheckConstraint(
            "(status = 'superseded') = (superseded_at IS NOT NULL)",
            name=conv("ck_poi_cache_target_outbox_deliveries_ck_cache_target_o_1c8f"),
        ),
        CheckConstraint(
            "error_class IS NULL OR error_class IN ('transient','permanent')",
            name=conv("ck_poi_cache_target_outbox_deliveries_ck_cache_target_o_28fa"),
        ),
        CheckConstraint(
            "error_fingerprint IS NULL OR error_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_outbox_deliveries_ck_cache_target_o_d009"),
        ),
        Index(
            "idx_cache_target_outbox_deliveries_due",
            "available_at",
            "event_id",
            postgresql_where=text("status IN ('pending','retry')"),
        ),
        Index(
            "idx_cache_target_outbox_deliveries_claim",
            "claim_id",
            "event_id",
            postgresql_where=text("claim_id IS NOT NULL"),
        ),
        {"schema": "ops"},
    )

    event_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_outbox_events.event_id",
            name="fk_cache_target_outbox_deliveries_event",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_version: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    claim_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_outbox_claims.claim_id",
            name="fk_cache_target_outbox_deliveries_claim",
            ondelete="RESTRICT",
        ),
    )
    lease_token: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_class: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_fingerprint: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class PoiCacheTargetOutboxClaimEventRow(Base):
    """claim event의 consumer 적용과 contiguous ACK 사이 durable gap."""

    __tablename__ = "poi_cache_target_outbox_claim_events"
    __table_args__ = (
        CheckConstraint(
            "relay_order > 0 AND position > 0",
            name=conv("ck_poi_cache_target_outbox_claim_events_ck_cache_target_49fc"),
        ),
        CheckConstraint(
            "ack_payload_fingerprint IS NULL OR ack_payload_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_outbox_claim_events_ck_cache_target_7a05"),
        ),
        CheckConstraint(
            "prefix_acked_at IS NULL OR consumer_applied_at IS NOT NULL",
            name=conv("ck_poi_cache_target_outbox_claim_events_ck_cache_target_e719"),
        ),
        UniqueConstraint(
            "claim_id",
            "relay_order",
            name=conv("uq_cache_target_claim_events_order"),
        ),
        UniqueConstraint(
            "claim_id",
            "position",
            name=conv("uq_cache_target_claim_events_position"),
        ),
        Index(
            "idx_cache_target_claim_events_applied_gap",
            "claim_id",
            "relay_order",
            postgresql_where=text("consumer_applied_at IS NOT NULL AND prefix_acked_at IS NULL"),
        ),
        {"schema": "ops"},
    )

    claim_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_outbox_claims.claim_id",
            name="fk_cache_target_claim_events_claim",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    event_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_outbox_events.event_id",
            name="fk_cache_target_claim_events_event",
            ondelete="RESTRICT",
        ),
        primary_key=True,
    )
    relay_order: Mapped[int] = mapped_column(BigInteger, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    consumer_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    prefix_acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ack_payload_fingerprint: Mapped[str | None] = mapped_column(Text)


class PoiCacheTargetSnapshotMaterialRow(Base):
    """한 MVCC view에서 고정한 source membership 하나(0231).

    identity는 `(external_system, restore_epoch, material_high_watermark_relay_order)`다.
    UNIQUE는 `compacted_at IS NULL`에만 건다 — compaction된 material이 identity를 영구
    점유하면 같은 source 상태를 다시 고정할 수 없다.
    """

    __tablename__ = "poi_cache_target_snapshot_materials"
    __table_args__ = (
        CheckConstraint(
            "restore_epoch > 0 AND material_high_watermark_relay_order >= 0 "
            "AND safe_high_watermark_relay_order "
            ">= material_high_watermark_relay_order "
            "AND item_count >= 0 "
            "AND (material_bytes IS NULL OR material_bytes >= 0)",
            name=conv("ck_poi_cache_target_snapshot_materials_counts"),
        ),
        CheckConstraint(
            "merkle_root ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_snapshot_materials_root"),
        ),
        CheckConstraint(
            "compacted_at IS NULL OR compacted_at >= materialized_at",
            name=conv("ck_poi_cache_target_snapshot_materials_compaction"),
        ),
        # 배출은 표시 이후에만 있을 수 있고 표시보다 앞설 수 없다. 두 시각의 순서를 DB가 쥔다.
        CheckConstraint(
            "compaction_drained_at IS NULL "
            "OR (compacted_at IS NOT NULL AND compaction_drained_at >= compacted_at)",
            name=conv(
                "ck_poi_cache_target_snapshot_materials_drained_after_compacted"
            ),
        ),
        CheckConstraint(
            "orphaned_at IS NULL OR orphaned_at >= materialized_at",
            name=conv("ck_poi_cache_target_snapshot_materials_orphaned_at"),
        ),
        UniqueConstraint(
            "material_id",
            "external_system",
            name=conv("uq_cache_target_snapshot_materials_receipt"),
        ),
        Index(
            "uq_cache_target_snapshot_materials_live_identity",
            "external_system",
            "restore_epoch",
            "material_high_watermark_relay_order",
            unique=True,
            postgresql_where=text("compacted_at IS NULL"),
        ),
        # receipt 삭제 trigger가 찍은 orphan 상태를 GC가 훑는 순서다. 상태가 없는
        # material은 색인에서 빠지므로 audit material이 쌓여도 orphan 갈래 비용이 늘지
        # 않는다.
        Index(
            "idx_cache_target_snapshot_materials_orphaned",
            "external_system",
            "materialized_at",
            "material_id",
            postgresql_where=text("orphaned_at IS NOT NULL"),
        ),
        # GC backlog 판정 전용. "표시됐지만 아직 배출 중"만 담으므로 배출이 끝난 material은
        # 빠진다 — audit material이 아무리 쌓여도 이 판정이 커지지 않는다(0236).
        Index(
            "idx_poi_cache_target_snapshot_materials_draining",
            "material_id",
            postgresql_where=text(
                "compacted_at IS NOT NULL AND compaction_drained_at IS NULL"
            ),
        ),
        {"schema": "ops"},
    )

    material_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    external_system: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "ops.poi_cache_target_streams.external_system",
            name="fk_cache_target_snapshot_materials_stream",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    restore_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    material_high_watermark_relay_order: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    #: material을 처음 고정할 때 관측한 **전역** relay order. 모든 receipt가 이 값을
    #: replay cursor로 광고한다. 재사용 시점의 더 높은 값을 쓰면 그 사이에 낀
    #: 비-membership event를 consumer가 건너뛴다.
    safe_high_watermark_relay_order: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    item_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: 0231 이전 material에는 canonical byte 실측이 없다. 발명하지 않고 NULL로 둔다.
    material_bytes: Mapped[int | None] = mapped_column(BigInteger)
    merkle_root: Mapped[str] = mapped_column(Text, nullable=False)
    materialized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    #: "item을 되찾기 **시작**했다"는 표시. item은 표시된 뒤에만 지우고 재사용은 표시된
    #: material을 잡지 않으므로, 표시되지 않았다는 것이 곧 item이 온전하다는 뜻이다.
    #: audit receipt가 붙은 material은 이 표시가 영구히 남아 page가 410이 되고, orphan은
    #: 표를 비운 뒤 행째 사라진다.
    compacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 마지막 receipt가 삭제된 순간 찍는 orphan 상태. 이 표시는 되돌리지 않고, 표시된
    #: material에는 새 receipt를 붙일 수 없게 DB trigger가 막는다.
    orphaned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: item을 다 비운 시각(0236). `compacted_at`이 "회수를 시작했다"라면 이것은 "다 비웠다"다.
    #: 둘을 나눠 두는 이유는 GC backlog 판정 때문이다 — item 존재를 직접 재면 compacted
    #: material 하나마다 index probe 한 번이고 audit material은 영구 보존이라 그 수가 단조
    #: 증가한다. 이 열의 partial index가 그 질문을 상수 시간으로 만든다.
    compaction_drained_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class PoiCacheTargetSnapshotMaterialItemRow(Base):
    """material에 고정한 NFC byte-order canonical row(0231).

    `external_system`은 material이 소유하므로 여기 두지 않는다 — 1,000,000행짜리 표에서
    material마다 같은 값을 되풀이할 이유가 없다.
    """

    __tablename__ = "poi_cache_target_snapshot_material_items"
    __table_args__ = (
        CheckConstraint(
            "row_number > 0 AND source_generation > 0",
            name=conv("ck_poi_cache_target_snapshot_material_items_bounds"),
        ),
        CheckConstraint(
            "state IN ('active','deleted')",
            name=conv("ck_poi_cache_target_snapshot_material_items_state"),
        ),
        CheckConstraint(
            "source_payload_fingerprint ~ '^[0-9a-f]{64}$'",
            name=conv("ck_poi_cache_target_snapshot_material_items_digest"),
        ),
        UniqueConstraint(
            "material_id",
            "target_key",
            name=conv("uq_cache_target_snapshot_material_items_key"),
        ),
        {"schema": "ops"},
    )

    material_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey(
            "ops.poi_cache_target_snapshot_materials.material_id",
            name="fk_cache_target_snapshot_material_items_material",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    row_number: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    source_generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_payload_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)


class PoiCacheTargetSnapshotRow(Base):
    """material 하나를 누가 언제 받아갔는지 적는 immutable receipt(0231).

    material은 `PoiCacheTargetSnapshotMaterialRow`가 소유한다. generic page와
    reconciliation은 각자 receipt를 만들고 같은 material을 가리키므로, 한쪽이 다른 쪽의
    만료 시각까지 물려받지 않고도 item을 공유한다.
    """

    __tablename__ = "poi_cache_target_snapshots"
    __table_args__ = (
        CheckConstraint(
            "receipt_kind IN ('generic','reconciliation')",
            name=conv("ck_poi_cache_target_snapshots_receipt_kind"),
        ),
        CheckConstraint(
            "expires_at > created_at",
            name=conv("ck_poi_cache_target_snapshots_ck_cache_target_snapshots_expiry"),
        ),
        # material의 `external_system`과 묶는다. receipt가 그 열을 들고 있는 이유는
        # stream FK와 조회 술어인데, 복합 FK가 없으면 그 사본이 material과 조용히
        # 갈라질 수 있다.
        ForeignKeyConstraint(
            ["material_id", "external_system"],
            [
                "ops.poi_cache_target_snapshot_materials.material_id",
                "ops.poi_cache_target_snapshot_materials.external_system",
            ],
            name="fk_cache_target_snapshots_material",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_cache_target_snapshots_stream_time",
            "external_system",
            text("created_at DESC"),
            "snapshot_id",
        ),
        Index(
            "idx_cache_target_snapshots_expiry",
            "expires_at",
            "snapshot_id",
        ),
        Index(
            "idx_cache_target_snapshots_stream_expiry",
            "external_system",
            "expires_at",
            "snapshot_id",
        ),
        Index(
            "idx_cache_target_snapshots_material",
            "material_id",
            "expires_at",
            "snapshot_id",
        ),
        {"schema": "ops"},
    )

    snapshot_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    external_system: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "ops.poi_cache_target_streams.external_system",
            name="fk_cache_target_snapshots_stream",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    material_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    receipt_kind: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PoiCacheTargetSnapshotGcObservationRow(Base):
    """Acquired background GC run별 referenced snapshot 보존 추세."""

    __tablename__ = "poi_cache_target_snapshot_gc_observations"
    __table_args__ = (
        CheckConstraint(
            "(previous_observation_run_id IS NULL "
            "AND previous_observed_at IS NULL "
            "AND previous_referenced_items IS NULL "
            "AND previous_referenced_headers IS NULL) OR "
            "(previous_observation_run_id IS NOT NULL "
            "AND previous_observation_run_id = btrim(previous_observation_run_id) "
            "AND previous_observation_run_id <> '' "
            "AND length(previous_observation_run_id) <= 255 "
            "AND previous_observation_run_id <> dagster_run_id "
            "AND previous_observed_at IS NOT NULL "
            "AND previous_referenced_items IS NOT NULL "
            "AND previous_referenced_items >= 0 "
            "AND previous_referenced_headers IS NOT NULL "
            "AND previous_referenced_headers >= 0)",
            name=conv("ck_cache_target_snapshot_gc_observations_previous"),
        ),
        CheckConstraint(
            "dagster_run_id = btrim(dagster_run_id) "
            "AND dagster_run_id <> '' "
            "AND length(dagster_run_id) <= 255",
            name=conv("ck_cache_target_snapshot_gc_observations_run_id"),
        ),
        CheckConstraint(
            "referenced_items >= 0 AND referenced_headers >= 0",
            name=conv("ck_cache_target_snapshot_gc_observations_counts"),
        ),
        CheckConstraint(
            "growth_min_interval_seconds BETWEEN 1 AND 86400",
            name=conv("ck_cache_target_snapshot_gc_observations_growth_interval"),
        ),
        CheckConstraint(
            "(growth_baseline_run_id IS NULL "
            "AND growth_baseline_observed_at IS NULL "
            "AND growth_baseline_referenced_items IS NULL "
            "AND growth_baseline_referenced_headers IS NULL) OR "
            "(growth_baseline_run_id IS NOT NULL "
            "AND growth_baseline_run_id = btrim(growth_baseline_run_id) "
            "AND growth_baseline_run_id <> '' "
            "AND length(growth_baseline_run_id) <= 255 "
            "AND growth_baseline_run_id <> dagster_run_id "
            "AND growth_baseline_observed_at IS NOT NULL "
            "AND growth_baseline_referenced_items IS NOT NULL "
            "AND growth_baseline_referenced_items >= 0 "
            "AND growth_baseline_referenced_headers IS NOT NULL "
            "AND growth_baseline_referenced_headers >= 0)",
            name=conv("ck_cache_target_snapshot_gc_observations_growth_baseline"),
        ),
        CheckConstraint(
            "(growth_baseline_run_id IS NULL "
            "AND growth_baseline_eligible = ("
            "previous_observation_run_id IS NULL "
            "OR observed_at > previous_observed_at)) OR "
            "(growth_baseline_run_id IS NOT NULL "
            "AND growth_baseline_eligible = ("
            "observed_at > growth_baseline_observed_at "
            "AND (previous_observation_run_id IS NULL "
            "OR observed_at > previous_observed_at) "
            "AND extract(epoch FROM observed_at - growth_baseline_observed_at) "
            ">= growth_min_interval_seconds))",
            name=conv("ck_cache_target_snapshot_gc_observations_eligibility"),
        ),
        UniqueConstraint(
            "dagster_run_id",
            name=conv("uq_cache_target_snapshot_gc_observations_run_id"),
        ),
        Index(
            "idx_cache_target_snapshot_gc_observations_time",
            "observed_at",
        ),
        Index(
            "idx_cache_target_snapshot_gc_observations_growth_baseline",
            "observation_id",
            postgresql_where=text("growth_baseline_eligible"),
        ),
        {"schema": "ops"},
    )

    observation_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    dagster_run_id: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    referenced_items: Mapped[int] = mapped_column(BigInteger, nullable=False)
    referenced_headers: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_observation_run_id: Mapped[str | None] = mapped_column(Text)
    previous_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    previous_referenced_items: Mapped[int | None] = mapped_column(BigInteger)
    previous_referenced_headers: Mapped[int | None] = mapped_column(BigInteger)
    growth_baseline_run_id: Mapped[str | None] = mapped_column(Text)
    growth_baseline_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    growth_baseline_referenced_items: Mapped[int | None] = mapped_column(BigInteger)
    growth_baseline_referenced_headers: Mapped[int | None] = mapped_column(BigInteger)
    growth_baseline_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    growth_min_interval_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False)


class ProviderRefreshPolicyRow(Base):
    """``ops.provider_refresh_policies`` row mapping."""

    __tablename__ = "provider_refresh_policies"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_provider_refresh_policies_dataset",
        ),
        CheckConstraint(
            "source_kind IN ('openapi','filedata','manual','system')",
            name="ck_provider_refresh_source_kind",
        ),
        CheckConstraint(
            "targeted_policy IN ('follow_system','allow_targeted','disabled')",
            name=conv("ck_provider_refresh_policies_ck_provider_refresh_target_9acf"),
        ),
        CheckConstraint(
            "max_concurrent > 0",
            name="ck_provider_refresh_max_concurrent",
        ),
        CheckConstraint(
            "system_interval_seconds IS NULL OR system_interval_seconds > 0",
            name=conv("ck_provider_refresh_policies_ck_provider_refresh_system_3f4b"),
        ),
        CheckConstraint(
            "optimal_interval_seconds IS NULL OR optimal_interval_seconds > 0",
            name=conv("ck_provider_refresh_policies_ck_provider_refresh_optima_98bf"),
        ),
        CheckConstraint(
            "min_interval_seconds IS NULL OR min_interval_seconds > 0",
            name="ck_provider_refresh_min_interval",
        ),
        CheckConstraint(
            "stale_after_minutes IS NULL OR stale_after_minutes > 0",
            name="ck_provider_refresh_stale_after",
        ),
        CheckConstraint(
            "revision >= 1 AND revision <= 9223372036854775807",
            name="ck_provider_refresh_revision",
        ),
        CheckConstraint(
            "max_requests_per_minute IS NULL OR max_requests_per_minute > 0",
            name="ck_provider_refresh_rpm",
        ),
        CheckConstraint(
            "max_requests_per_hour IS NULL OR max_requests_per_hour > 0",
            name="ck_provider_refresh_rph",
        ),
        CheckConstraint(
            "max_requests_per_day IS NULL OR max_requests_per_day > 0",
            name="ck_provider_refresh_rpd",
        ),
        CheckConstraint(
            "burst_size IS NULL OR burst_size > 0",
            name="ck_provider_refresh_burst",
        ),
        Index(
            "idx_provider_refresh_enabled",
            "enabled",
            "provider_dataset_id",
        ),
        Index("idx_provider_refresh_source_kind", "source_kind"),
        {"schema": "ops"},
    )

    provider_dataset_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_kind: Mapped[str] = mapped_column(Text, nullable=False)
    targeted_policy: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'follow_system'"),
    )
    system_interval_seconds: Mapped[int | None] = mapped_column(Integer)
    optimal_interval_seconds: Mapped[int | None] = mapped_column(Integer)
    min_interval_seconds: Mapped[int | None] = mapped_column(Integer)
    stale_after_minutes: Mapped[int | None] = mapped_column(Integer)
    max_requests_per_minute: Mapped[int | None] = mapped_column(Integer)
    max_requests_per_hour: Mapped[int | None] = mapped_column(Integer)
    max_requests_per_day: Mapped[int | None] = mapped_column(Integer)
    max_concurrent: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    burst_size: Mapped[int | None] = mapped_column(Integer)
    rate_limit_source: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    config_source: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'db'"),
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class DagsterScheduleAuditEventRow(Base):
    """``ops.dagster_schedule_audit_events`` append-only command event."""

    __tablename__ = "dagster_schedule_audit_events"
    __table_args__ = (
        CheckConstraint(
            "btrim(schedule_name) <> ''",
            name=conv("ck_dagster_schedule_audit_events_schedule_name_not_blank"),
        ),
        CheckConstraint(
            "command IN ('update','default','start','stop','reset','run')",
            name=conv("ck_dagster_schedule_audit_events_command"),
        ),
        CheckConstraint(
            "phase IN ('requested','succeeded','failed')",
            name=conv("ck_dagster_schedule_audit_events_phase"),
        ),
        CheckConstraint(
            "btrim(actor) <> '' AND char_length(actor) <= 200",
            name=conv("ck_dagster_schedule_audit_events_actor"),
        ),
        CheckConstraint(
            "reason IS NULL OR char_length(reason) <= 500",
            name=conv("ck_dagster_schedule_audit_events_reason"),
        ),
        CheckConstraint(
            "jsonb_typeof(details) = 'object'",
            name=conv("ck_dagster_schedule_audit_events_details_object"),
        ),
        Index(
            "idx_dagster_schedule_audit_schedule_created",
            "schedule_name",
            text("created_at DESC"),
            text("event_id DESC"),
        ),
        Index(
            "idx_dagster_schedule_audit_command",
            "command_id",
            "event_id",
        ),
        Index(
            "uq_dagster_schedule_audit_requested_command",
            "command_id",
            unique=True,
            postgresql_where=text("phase = 'requested'"),
        ),
        Index(
            "uq_dagster_schedule_audit_terminal_command",
            "command_id",
            unique=True,
            postgresql_where=text("phase IN ('succeeded','failed')"),
        ),
        {"schema": "ops"},
    )

    event_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    command_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    schedule_name: Mapped[str] = mapped_column(Text, nullable=False)
    command: Mapped[str] = mapped_column(Text, nullable=False)
    phase: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class DagsterScheduleActiveClaimRow(Base):
    """불명 terminal 결과 전 동일 schedule 재실행을 막는 durable claim."""

    __tablename__ = "dagster_schedule_active_claims"
    __table_args__ = (
        CheckConstraint(
            "btrim(schedule_name) <> ''",
            name=conv("ck_dagster_schedule_active_claims_schedule_name_not_blank"),
        ),
        CheckConstraint(
            "resolvable_after >= created_at + interval '5 minutes'",
            name=conv("ck_dagster_schedule_active_claims_resolution_lease"),
        ),
        CheckConstraint(
            "operation_finished_at IS NULL OR operation_finished_at >= created_at",
            name=conv("ck_dagster_schedule_active_claims_finished_after_create"),
        ),
        UniqueConstraint(
            "schedule_name",
            name=conv("uq_dagster_schedule_active_claims_schedule_name"),
        ),
        {"schema": "ops"},
    )

    command_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
    )
    schedule_name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    resolvable_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        # PostgreSQL이 저장·반사하는 정규형(괄호 포함 interval 리터럴)과 일치시킨다.
        server_default=text("(clock_timestamp() + '00:05:00'::interval)"),
    )
    operation_finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )


class DagsterScheduleClaimResolutionRow(Base):
    """불명 schedule claim의 운영자 확인 결과를 보존하는 append-only 행."""

    __tablename__ = "dagster_schedule_claim_resolutions"
    __table_args__ = (
        CheckConstraint(
            "btrim(schedule_name) <> ''",
            name=conv("ck_dagster_schedule_claim_resolutions_schedule_name_not_blank"),
        ),
        CheckConstraint(
            "resolution IN ('confirmed_applied','confirmed_not_applied')",
            name=conv("ck_dagster_schedule_claim_resolutions_resolution"),
        ),
        CheckConstraint(
            "btrim(actor) <> '' AND char_length(actor) <= 200",
            name=conv("ck_dagster_schedule_claim_resolutions_actor"),
        ),
        CheckConstraint(
            "btrim(reason) <> '' AND char_length(reason) <= 500",
            name=conv("ck_dagster_schedule_claim_resolutions_reason"),
        ),
        CheckConstraint(
            "jsonb_typeof(details) = 'object'",
            name=conv("ck_dagster_schedule_claim_resolutions_details_object"),
        ),
        UniqueConstraint(
            "command_id",
            name=conv("uq_dagster_schedule_claim_resolutions_command_id"),
        ),
        Index(
            "idx_dagster_schedule_claim_resolutions_schedule_created",
            "schedule_name",
            text("created_at DESC"),
            text("resolution_id DESC"),
        ),
        {"schema": "ops"},
    )

    resolution_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    command_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        nullable=False,
    )
    schedule_name: Mapped[str] = mapped_column(Text, nullable=False)
    resolution: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class KorTravelGeoReleaseRow(Base):
    """``ops.kor_travel_geo_releases`` — geo 릴리스 재지오코딩 계획(ADR-109 결정 5, migration 408).

    계획 1행 = ``(geo_data_token, plan_seq)``. ``baseline``은 처음 관측한 토큰의 기준선
    기록이다(계획 없음 — 소유자 결정 2026-10-15). 같은 토큰의 활성(``planned|running``) 계획은
    하나다. 읽기·쓰기는 ``infra/geo_release_repo.py``.
    """

    __tablename__ = "kor_travel_geo_releases"
    __table_args__ = (
        UniqueConstraint(
            "geo_data_token", "plan_seq", name="uq_kor_travel_geo_releases_token_seq"
        ),
        CheckConstraint(
            "state IN ('baseline', 'planned', 'running', 'done', 'superseded')",
            name=conv("ck_kor_travel_geo_releases_state"),
        ),
        CheckConstraint("plan_seq >= 1", name=conv("ck_kor_travel_geo_releases_plan_seq")),
        CheckConstraint(
            "residual_stale IS NULL OR residual_stale >= 0",
            name=conv("ck_kor_travel_geo_releases_residual"),
        ),
        CheckConstraint(
            "reference_months IS NULL OR jsonb_typeof(reference_months) = 'object'",
            name=conv("ck_kor_travel_geo_releases_reference_months"),
        ),
        CheckConstraint(
            "geo_version_token ~ '^dv1-[0-9a-f]{32}$'",
            name=conv("ck_kor_travel_geo_releases_version_token"),
        ),
        CheckConstraint(
            "geo_data_token ~ '^dd1-[0-9a-f]{32}$'",
            name=conv("ck_kor_travel_geo_releases_data_token"),
        ),
        Index(
            "uq_kor_travel_geo_releases_active_token",
            "geo_data_token",
            unique=True,
            postgresql_where=text("state IN ('planned', 'running')"),
        ),
        {"schema": "ops"},
    )

    plan_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    geo_data_token: Mapped[str] = mapped_column(Text, nullable=False)
    plan_seq: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    geo_version_token: Mapped[str] = mapped_column(Text, nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reference_months: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    residual_stale: Mapped[int | None] = mapped_column(Integer)
    sweep_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class KorTravelGeoReleaseItemRow(Base):
    """``ops.kor_travel_geo_release_items`` — 계획의 항목(ADR-109 결정 5.3, migration 408).

    1행 = Dagster run 1개 — ``(operation_key, run_config)``가 같은 dataset은
    ``provider_dataset_ids`` 하나로 묶인다. ``position``이 실행 순서, ``run_config`` NULL은 job
    기본값이다. dataset FK는 없다(배열 — dataset은 지우지 않고 비활성화만 한다).
    """

    __tablename__ = "kor_travel_geo_release_items"
    __table_args__ = (
        UniqueConstraint(
            "plan_id",
            "operation_key",
            "provider_dataset_ids",
            name="uq_kor_travel_geo_release_items_run",
        ),
        ForeignKeyConstraint(
            ["plan_id"],
            ["ops.kor_travel_geo_releases.plan_id"],
            name=conv("fk_kor_travel_geo_release_items_plan"),
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "cardinality(provider_dataset_ids) >= 1",
            name=conv("ck_kor_travel_geo_release_items_datasets"),
        ),
        CheckConstraint(
            "state_reason IS NULL OR state_reason IN ('disabled', 'no_geo_dependency', "
            "'queue_only', 'operator', 'sweep', 'run_not_launched', 'no_progress', "
            "'run_failed', 'superseded', 'canceled')",
            name=conv("ck_kor_travel_geo_release_items_state_reason"),
        ),
        CheckConstraint(
            "state IN ('pending', 'requested', 'done', 'failed', 'skipped')",
            name=conv("ck_kor_travel_geo_release_items_state"),
        ),
        CheckConstraint(
            "state <> 'skipped' OR state_reason IS NOT NULL",
            name=conv("ck_kor_travel_geo_release_items_skip_reason"),
        ),
        CheckConstraint(
            '"position" >= 1', name=conv("ck_kor_travel_geo_release_items_position")
        ),
        CheckConstraint(
            "attempt_seq >= 1", name=conv("ck_kor_travel_geo_release_items_attempt")
        ),
        CheckConstraint(
            "run_config IS NULL OR jsonb_typeof(run_config) = 'object'",
            name=conv("ck_kor_travel_geo_release_items_run_config"),
        ),
        {"schema": "ops"},
    )

    plan_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    operation_key: Mapped[str] = mapped_column(Text, nullable=False)
    provider_dataset_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), nullable=False)
    run_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    attempt_seq: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    state: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'::text")
    )
    state_reason: Mapped[str | None] = mapped_column(Text)
    run_key: Mapped[str | None] = mapped_column(Text)
    dagster_run_id: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


dagster_schedule_settings = schedule_settings_table(Base.metadata, schema="ops")
"""관리 화면에서 바꾼 수집 주기(migration 488). 코드 위치를 읽을 때 일정에 싣는다."""

collection_load_table_pair = collection_load_tables(Base.metadata, schema="ops")
"""수집 실행마다 쓴 자원과, 실시간 화면을 보는 중인지(migration 488)."""

for _table in (dagster_schedule_settings, *collection_load_table_pair):
    # 공용 선언의 CHECK 이름은 표 이름으로 시작한다. 위 규칙이 표 이름을 한 번 더 붙이면 63자에서
    # 잘리므로 migration의 이름으로 고정한다.
    for _check in _table.constraints:
        if isinstance(_check, CheckConstraint):
            _rule = str(_check.name).rsplit(f"{_table.name}_", 1)[-1].removesuffix("_check")
            _check.name = conv(f"ck_{_table.name}_{_rule}")


class FeatureMergeHistoryRow(Base):
    """``ops.feature_merge_history`` row mapping — dedup 병합 이력 (ADR-016).

    ``ktmctl dedup-merge``가 ``dedup_review_queue`` 후보 1쌍을 master/loser로
    확정해 병합할 때 1행 INSERT한다. loser의 ``source_links``는 master로 재지정되고
    loser feature는 soft-delete(status='deleted')된다. raw SQL은
    ``infra/merge_repo.py`` (ADR-004). master/loser FK는 feature 하드 삭제 시
    CASCADE, ``review_id`` FK는 큐 행 삭제 시 SET NULL(이력 보존).
    """

    __tablename__ = "feature_merge_history"
    __table_args__ = (
        CheckConstraint(
            "master_feature_id <> loser_feature_id",
            name="ck_merge_history_distinct",
        ),
        Index("idx_merge_history_loser", "loser_feature_id"),
        Index(
            "idx_merge_history_master",
            "master_feature_id",
            text("merged_at DESC"),
        ),
        {"schema": "ops"},
    )

    merge_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=text("x_extension.gen_random_uuid()"),
    )
    master_feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="CASCADE"),
        nullable=False,
    )
    loser_feature_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("feature.features.feature_id", ondelete="CASCADE"),
        nullable=False,
    )
    score: Mapped[Any | None] = mapped_column(Numeric(5, 2))
    review_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.dedup_review_queue.review_id", ondelete="SET NULL"),
    )
    merged_by: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    merged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


# =============================================================================
# ops.managed_files / ops.managed_file_events  (파일 관리 registry, PR-D)
# =============================================================================


class ManagedFileRow(Base):
    """``ops.managed_files`` row mapping — 시스템 저장 파일 현재 상태.

    파일 1개(백업 artifact는 디렉터리 1개) = 1행. ``location``은 논리 루트
    키(``backup_root``/``mois_source``/``object_store``/``offline_uploads``),
    ``path``는 루트 상대 경로/object key — 물리 경로는 배포마다 달라서
    ``meta.physical``에만 스냅샷한다. 이력은 ``ManagedFileEventRow``.
    """

    __tablename__ = "managed_files"
    __table_args__ = (
        CheckConstraint(
            f"storage_backend IN ({_sql_text_literals(MANAGED_FILE_STORAGE_BACKEND_VALUES)})",
            name="ck_managed_files_storage_backend",
        ),
        CheckConstraint(
            f"kind IN ({_sql_text_literals(MANAGED_FILE_KIND_VALUES)})",
            name="ck_managed_files_kind",
        ),
        CheckConstraint(
            f"status IN ({_sql_text_literals(MANAGED_FILE_STATUS_VALUES)})",
            name="ck_managed_files_status",
        ),
        CheckConstraint(
            "orphan_reason IS NULL OR orphan_reason IN "
            f"({_sql_text_literals(MANAGED_FILE_ORPHAN_REASON_VALUES)})",
            name="ck_managed_files_orphan_reason",
        ),
        CheckConstraint(
            f"registered_by IN ({_sql_text_literals(MANAGED_FILE_REGISTERED_BY_VALUES)})",
            name="ck_managed_files_registered_by",
        ),
        CheckConstraint("byte_size >= 0", name="ck_managed_files_byte_size"),
        CheckConstraint(
            "checksum_sha256 IS NULL OR checksum_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_managed_files_checksum_sha256",
        ),
        CheckConstraint(
            "jsonb_typeof(meta) = 'object'",
            name="ck_managed_files_meta_object",
        ),
        ForeignKeyConstraint(
            ["provider_dataset_id"],
            ["provider_sync.provider_datasets.provider_dataset_id"],
            name="fk_managed_files_dataset",
        ),
        CheckConstraint(
            "(provider_dataset_id IS NOT NULL AND provider_name IS NULL) OR "
            "(provider_dataset_id IS NULL AND provider_name IS NOT NULL) OR "
            "(provider_dataset_id IS NULL AND provider_name IS NULL)",
            name=conv("ck_managed_files_owner_v2"),
        ),
        UniqueConstraint(
            "storage_backend",
            "location",
            "path",
            name="uq_managed_files_backend_location_path",
        ),
        Index(
            "idx_managed_files_status_kind",
            "status",
            "kind",
            text("updated_at DESC"),
        ),
        Index(
            "idx_managed_files_kind_downloaded",
            "kind",
            text("downloaded_at DESC"),
        ),
        Index(
            "idx_managed_files_provider_dataset",
            "provider_dataset_id",
            postgresql_where=text("provider_dataset_id IS NOT NULL"),
        ),
        Index(
            "idx_managed_files_provider_name",
            "provider_name",
            postgresql_where=text("provider_name IS NOT NULL"),
        ),
        Index(
            "idx_managed_files_origin_job",
            "origin_import_job_id",
            postgresql_where=text("origin_import_job_id IS NOT NULL"),
        ),
        Index(
            "idx_managed_files_upload",
            "upload_id",
            postgresql_where=text("upload_id IS NOT NULL"),
        ),
        # fillfactor=90은 마이그레이션 DDL이 소유한다(ORM 물리 스토리지 파라미터 불필요).
        {"schema": "ops"},
    )

    file_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    storage_backend: Mapped[str] = mapped_column(Text, nullable=False)
    location: Mapped[str] = mapped_column(Text, nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    is_directory: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    provider_dataset_id: Mapped[int | None] = mapped_column(BigInteger)
    provider_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'active'"),
    )
    orphan_reason: Mapped[str | None] = mapped_column(Text)
    registered_by: Mapped[str] = mapped_column(Text, nullable=False)
    byte_size: Mapped[int | None] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str | None] = mapped_column(Text)
    # soft ref (FK 없음): offline-uploads DELETE가 row를 hard-delete하므로
    # FK면 provenance가 지워지거나(SET NULL) 기존 삭제 API가 깨진다(RESTRICT).
    upload_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    origin_import_job_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.import_jobs.job_id", ondelete="SET NULL"),
    )
    origin_dagster_run_id: Mapped[str | None] = mapped_column(Text)
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 비인덱스 유지 — scan마다 도는 UPDATE의 HOT 경로(fillfactor=90과 세트).
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class ManagedFileEventRow(Base):
    """``ops.managed_file_events`` row mapping — registry append-only 이력.

    상태 전이 시에만 기록한다(스캔 no-op은 부모 ``last_seen_at``으로 충분).
    ``uq_managed_file_events_run_dedupe``가 run당 ``loaded`` 이벤트를 1개로
    dedupe한다(MOIS fetch가 한 run에서 slug 42회 반복 호출되는 경로).
    """

    __tablename__ = "managed_file_events"
    __table_args__ = (
        CheckConstraint(
            f"event_kind IN ({_sql_text_literals(MANAGED_FILE_EVENT_KIND_VALUES)})",
            name="ck_managed_file_events_event_kind",
        ),
        CheckConstraint(
            "jsonb_typeof(detail) = 'object'",
            name="ck_managed_file_events_detail_object",
        ),
        Index(
            "idx_managed_file_events_file",
            "file_id",
            text("occurred_at DESC"),
        ),
        Index(
            "idx_managed_file_events_job",
            "import_job_id",
            postgresql_where=text("import_job_id IS NOT NULL"),
        ),
        Index(
            "uq_managed_file_events_run_dedupe",
            "file_id",
            "event_kind",
            "dagster_run_id",
            unique=True,
            postgresql_where=text("dagster_run_id IS NOT NULL"),
        ),
        {"schema": "ops"},
    )

    event_id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    file_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("ops.managed_files.file_id", ondelete="CASCADE"),
        nullable=False,
    )
    event_kind: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    import_job_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("ops.import_jobs.job_id", ondelete="SET NULL"),
    )
    dagster_run_id: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )


# 초기에는 raw SQL migration이 소유해 ORM에 빠져 있던 CHECK다. Alembic 1.19의
# 이름 기반 comparator가 fresh DB와 target_metadata를 완전하게 대조할 수 있도록
# DB의 실제 constraint 이름과 식을 metadata에도 등록한다. 이름은 PostgreSQL의
# 63-byte 절단 결과까지 포함한 catalog 값이므로 naming convention을 재적용하지 않는다.
_MIGRATION_OWNED_CHECK_CONSTRAINTS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    (
        "feature",
        "curated_source_rules",
        (("ck_curated_source_rules_revision_positive", "row_revision >= 1"),),
    ),
    (
        "feature",
        "curated_sources",
        (
            (
                "ck_curated_sources_observation_revision_positive",
                "observation_revision >= 1",
            ),
            ("ck_curated_sources_revision_positive", "row_revision >= 1"),
        ),
    ),
    (
        "feature",
        "curated_themes",
        (("ck_curated_themes_revision_positive", "row_revision >= 1"),),
    ),
    (
        "feature",
        "curation_collections",
        (("ck_curation_collections_revision_positive", "row_revision >= 1"),),
    ),
    (
        "feature",
        "curation_items",
        (("ck_curation_items_revision_positive", "row_revision >= 1"),),
    ),
    (
        "feature",
        "theme_candidate_generation_observations",
        (
            (
                "theme_candidate_generation_observati_candidate_input_hash_check",
                "candidate_input_hash ~ '^[0-9a-f]{64}$'",
            ),
        ),
    ),
    (
        "feature",
        "theme_candidate_generations",
        (
            (
                "ck_theme_candidate_generations_origin",
                "(generation_kind = 'provider_full_snapshot' "
                "AND source_job_id IS NOT NULL "
                "AND reconcile_operation_id IS NULL AND command_id IS NULL) OR "
                "(generation_kind IN ('scoped_reconcile','rule_reconcile') "
                "AND source_job_id IS NULL AND reconcile_operation_id IS NOT NULL) OR "
                "(generation_kind = 'legacy_backfill' "
                "AND source_job_id IS NULL AND reconcile_operation_id IS NULL "
                "AND command_id IS NULL)",
            ),
            (
                "theme_candidate_generations_generation_key_check",
                "generation_key = btrim(generation_key) AND generation_key <> ''",
            ),
            (
                "theme_candidate_generations_observed_candidate_count_check",
                "observed_candidate_count >= 0",
            ),
            (
                "theme_candidate_generations_rule_input_hash_check",
                "rule_input_hash ~ '^[0-9a-f]{64}$'",
            ),
        ),
    ),
    (
        "feature",
        "theme_feature_candidate_transitions",
        (
            (
                "ck_candidate_transition_initial_shape",
                "(transition_kind = 'eligibility_materialize' "
                "AND from_review_state IS NULL AND from_eligibility_present IS NULL "
                "AND from_disposition IS NULL AND to_review_state = 'open' "
                "AND to_eligibility_present AND to_disposition = 'active') OR "
                "(transition_kind = 'legacy_backfill' "
                "AND from_review_state IS NULL AND from_eligibility_present IS NULL "
                "AND from_disposition IS NULL AND to_disposition = 'active') OR "
                "(transition_kind = 'eligibility_refresh' "
                "AND from_review_state = to_review_state "
                "AND from_eligibility_present AND to_eligibility_present "
                "AND from_disposition = 'active' AND to_disposition = 'active') OR "
                "(transition_kind = 'eligibility_restore' "
                "AND from_review_state = to_review_state "
                "AND NOT from_eligibility_present AND to_eligibility_present "
                "AND from_disposition = 'active' AND to_disposition = 'active') OR "
                "(transition_kind = 'eligibility_remove' "
                "AND from_review_state = to_review_state "
                "AND from_eligibility_present AND NOT to_eligibility_present "
                "AND from_disposition = 'active' AND to_disposition = 'active') OR "
                "(transition_kind = 'admin_promote' "
                "AND from_review_state = 'open' AND to_review_state = 'promoted' "
                "AND from_eligibility_present AND to_eligibility_present "
                "AND from_disposition = 'active' AND to_disposition = 'active') OR "
                "(transition_kind = 'admin_reject' "
                "AND from_review_state = 'open' AND to_review_state = 'rejected' "
                "AND from_eligibility_present AND to_eligibility_present "
                "AND from_disposition = 'active' AND to_disposition = 'active') OR "
                "(transition_kind = 'merge_retarget' "
                "AND from_review_state IS NOT NULL "
                "AND from_eligibility_present IS NOT NULL "
                "AND from_disposition = 'active' AND to_disposition = 'active' "
                "AND from_feature_id IS DISTINCT FROM to_feature_id) OR "
                "(transition_kind = 'merge_collapse' "
                "AND from_review_state IS NOT NULL "
                "AND from_eligibility_present IS NOT NULL "
                "AND from_disposition = 'active' AND to_disposition = 'merged' "
                "AND winner_candidate_id IS NOT NULL)",
            ),
            (
                "ck_candidate_transition_kind_shape",
                "(transition_kind IN ('eligibility_materialize','eligibility_refresh',"
                "'eligibility_restore','eligibility_remove') "
                "AND generation_id IS NOT NULL AND provider_dataset_id IS NOT NULL "
                "AND source_record_key IS NOT NULL AND source_record_hash IS NOT NULL "
                "AND command_id IS NULL AND collection_id IS NULL "
                "AND curation_item_id IS NULL) OR "
                "(transition_kind = 'admin_promote' AND generation_id IS NULL "
                "AND command_id IS NOT NULL AND collection_id IS NOT NULL "
                "AND curation_item_id IS NOT NULL) OR "
                "(transition_kind = 'admin_reject' AND generation_id IS NULL "
                "AND command_id IS NOT NULL AND collection_id IS NULL "
                "AND curation_item_id IS NULL) OR "
                "(transition_kind IN ('merge_retarget','merge_collapse') "
                "AND generation_id IS NULL AND command_id IS NOT NULL) OR "
                "(transition_kind = 'legacy_backfill' AND generation_id IS NOT NULL "
                "AND command_id IS NULL AND actor = 'migration:tvn40')",
            ),
            (
                "theme_feature_candidate_transition_candidate_row_revision_check",
                "candidate_row_revision >= 1",
            ),
            (
                "theme_feature_candidate_transitions_actor_check",
                "actor = btrim(actor) AND actor <> ''",
            ),
            (
                "theme_feature_candidate_transitions_candidate_input_hash_check",
                "candidate_input_hash ~ '^[0-9a-f]{64}$'",
            ),
            (
                "theme_feature_candidate_transitions_causation_ref_check",
                "jsonb_typeof(causation_ref) = 'object'",
            ),
            (
                "theme_feature_candidate_transitions_from_disposition_check",
                "from_disposition IN ('active','merged')",
            ),
            (
                "theme_feature_candidate_transitions_from_review_state_check",
                "from_review_state IN ('open','promoted','rejected')",
            ),
            (
                "theme_feature_candidate_transitions_reason_code_check",
                "reason_code = btrim(reason_code) AND reason_code <> ''",
            ),
            (
                "theme_feature_candidate_transitions_rule_input_hash_check",
                "rule_input_hash ~ '^[0-9a-f]{64}$'",
            ),
            (
                "theme_feature_candidate_transitions_rule_row_revision_check",
                "rule_row_revision >= 1",
            ),
            (
                "theme_feature_candidate_transitions_to_disposition_check",
                "to_disposition IN ('active','merged')",
            ),
            (
                "theme_feature_candidate_transitions_to_review_state_check",
                "to_review_state IN ('open','promoted','rejected')",
            ),
            (
                "theme_feature_candidate_transitions_transition_kind_check",
                "transition_kind IN ('eligibility_materialize','eligibility_refresh',"
                "'eligibility_restore','eligibility_remove','admin_promote',"
                "'admin_reject','merge_retarget','merge_collapse','legacy_backfill')",
            ),
        ),
    ),
    (
        "feature",
        "theme_feature_candidates",
        (
            (
                "theme_feature_candidates_candidate_input_hash_check",
                "candidate_input_hash ~ '^[0-9a-f]{64}$'",
            ),
            (
                "theme_feature_candidates_match_evidence_check",
                "jsonb_typeof(match_evidence) = 'object'",
            ),
            ("theme_feature_candidates_row_revision_check", "row_revision >= 1"),
            (
                "theme_feature_candidates_rule_input_hash_check",
                "rule_input_hash ~ '^[0-9a-f]{64}$'",
            ),
            (
                "theme_feature_candidates_rule_row_revision_check",
                "rule_row_revision >= 1",
            ),
            (
                "theme_feature_candidates_source_record_hash_check",
                "source_record_hash ~ '^[0-9a-f]{1,64}$'",
            ),
        ),
    ),
    (
        "ops",
        "curation_rule_reconcile_operations",
        (
            (
                "curation_rule_reconcile_operations_before_rule_input_hash_check",
                "before_rule_input_hash ~ '^[0-9a-f]{64}$'",
            ),
            (
                "curation_rule_reconcile_operations_before_rule_revision_check",
                "before_rule_revision >= 1",
            ),
            (
                "curation_rule_reconcile_operations_scope_member_count_check",
                "scope_member_count >= 0",
            ),
        ),
    ),
    (
        "ops",
        "curation_rule_reconcile_scope_members",
        (
            (
                "curation_rule_reconcile_scope_member_before_identity_hash_check",
                "before_identity_hash ~ '^[0-9a-f]{64}$'",
            ),
            (
                "curation_rule_reconcile_scope_members_after_identity_hash_check",
                "after_identity_hash ~ '^[0-9a-f]{64}$'",
            ),
        ),
    ),
    (
        "ops",
        "feature_overrides",
        (
            (
                "ck_feature_overrides_base_revision",
                "base_revision IS NULL OR base_revision >= 1",
            ),
            (
                "ck_feature_overrides_revocation_pair",
                "status <> 'revoked' OR (revoked_at IS NOT NULL AND btrim(revoked_by) <> '')",
            ),
            (
                "ck_feature_overrides_value_storage",
                "value_geometry IS NULL OR override_value IS NULL",
            ),
        ),
    ),
    (
        "ops",
        "import_jobs",
        (
            (
                "ck_import_jobs_ck_import_jobs_registry_version_owner",
                "operation_key IS NULL OR kind = 'provider_feature_load_run'",
            ),
            (
                "ck_import_jobs_update_request_shape",
                "kind <> 'feature_update_request' OR quarantined_at IS NOT NULL OR "
                "(parent_job_id IS NULL AND load_batch_id IS NULL "
                "AND trigger_kind = 'update_request' AND operation_key IS NULL "
                "AND dagster_run_status IS NULL AND payload = '{}'::jsonb "
                "AND (dagster_run_id IS NULL OR "
                "(dagster_run_id = btrim(dagster_run_id) AND dagster_run_id <> '')) "
                "AND (status <> 'queued' OR dagster_run_id IS NULL) "
                "AND (status <> 'running' OR dagster_run_id IS NOT NULL))",
            ),
        ),
    ),
    (
        "provider_sync",
        "source_records",
        (
            (
                "ck_source_records_payload_hash_canonical",
                "raw_payload_hash ~ '^[0-9a-f]{1,64}$'",
            ),
            (
                "ck_source_records_raw_data_object",
                "jsonb_typeof(raw_data) = 'object'",
            ),
        ),
    ),
)

for _schema, _table_name, _checks in _MIGRATION_OWNED_CHECK_CONSTRAINTS:
    _table = Base.metadata.tables[f"{_schema}.{_table_name}"]
    _existing_names = {constraint.name for constraint in _table.constraints}
    for _name, _sqltext in _checks:
        if _name in _existing_names:
            raise RuntimeError(f"중복 CHECK constraint metadata: {_schema}.{_table_name}.{_name}")
        _table.append_constraint(CheckConstraint(_sqltext, name=conv(_name)))

