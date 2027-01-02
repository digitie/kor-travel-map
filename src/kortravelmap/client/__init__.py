"""``kortravelmap.client`` — ``AsyncKorTravelMapClient`` (라이브러리 진입점).

kor-travel-map API/Dagster 내부 구현과 테스트가 사용하는 Python 진입점이다. consumer
운영 연동은 ADR-045 이후 OpenAPI HTTP 계약만 사용하고, 이 client를 직접 import하지
않는다. 본 client는 SQLAlchemy 2 async ``AsyncEngine``을 주입받으며
**transaction 경계의 소유자**다 — ``infra/*_repo.py``는 "commit은 호출자 책임"으로
``session.execute``만 하므로, write 메서드가 ``session.begin()``으로
commit/rollback을 잡는다 (단위 of work).

오케스트레이션 범위 (#122 실 DB 적재):
- ``load_feature_bundles`` — provider 변환 출력(``FeatureBundle``)을 한
  transaction으로 적재 (``infra.load_bundles``).
- ``sync_dedup_candidates`` — cross-provider 중복 후보 탐지(``core.dedup.
  find_dedup_candidates``, 순수) → ``ops.dedup_review_queue`` 적재
  (``infra.enqueue_dedup_candidates``). 두 feature가 먼저 적재돼 있어야 함(FK).
- ``enqueue_feature_update_request`` — admin/OpenAPI feature update request를
  ``ops.feature_update_requests``와 연결 ``ops.import_jobs``에 한 transaction으로
  적재한다.
- ``preview_feature_update_request`` — DB write 없이 scope 해석 결과를 반환한다.
- 읽기: ``features_in_bounds`` / ``get_feature`` / ``pending_dedup_reviews``.

engine 수명은 호출자 소유 (ADR-004 ``infra/db.py`` — ``await engine.dispose()``는
호출자 책임). 따라서 ``__aexit__``는 engine을 닫지 않는다.

후속(별도 PR): ``upload_feature_files`` / ``upsert_sync_state`` 등.
weather 적재·조회(``load_weather_values``/``build_weather_card`` 등)는 ADR-105로
제거했다 — 날씨 정본은 kor-travel-weather다.

ADR 참조
--------
- ADR-002 — async-only (sync 인터페이스 추가 금지)
- ADR-045 — consumer 연계는 OpenAPI, client는 kor-travel-map 내부 API/Dagster용
- ADR-004 — ORM 매핑만, 쿼리는 raw SQL (``infra/*_repo.py``); client가 commit
- ADR-016 — dedup 후보 ``ops.dedup_review_queue`` 적재
- ADR-020 — 본 모듈에 FastAPI/Uvicorn import 금지 (디버그 REST는 별도 패키지)
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic
from types import TracebackType
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, TypeVar

from kortravelcommon.backoff import exponential_delay
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.client._bundle_spool import BundleSpool
from kortravelmap.core.dedup import (
    ROUTE_OVERLAP_RULE,
    DedupAdmissionRule,
    find_dedup_candidates,
    find_sibling_candidates,
    reassess_queued_pair,
    route_overlap_candidate,
)
from kortravelmap.core.exceptions import IntegrityFindingPersistenceError
from kortravelmap.core.feature_operation import (
    DagsterFeatureOperationCursor,
    DagsterFeatureOperationMutation,
    DagsterFeatureOperationPage,
    FeatureOperationAbandonResult,
    FeatureOperationInvariantConflict,
    ProviderDatasetOperationKey,
    ProviderDatasetOperationMembership,
)
from kortravelmap.core.gallery_match import GalleryPhoto
from kortravelmap.core.place_supplement import SupplementItem
from kortravelmap.core.providers import normalize_provider_name
from kortravelmap.core.snapshot_shrink import (
    DEFAULT_SNAPSHOT_SHRINK_GUARD,
    SnapshotShrinkGuard,
)
from kortravelmap.core.sync_scope import DATASET_WIDE_SYNC_SCOPE
from kortravelmap.core.venue_match import VenueCandidate
from kortravelmap.enrichment import (
    PhoneEnrichmentCandidate,
    PhoneEnrichmentResult,
    apply_place_phone_enrichment,
    find_place_phone_candidates,
)
from kortravelmap.infra import geo_release_repo
from kortravelmap.infra.admin_feature_code_check_repo import (
    AdminFeatureCodeCheck,
    list_admin_feature_code_checks,
    record_admin_feature_code_check,
)
from kortravelmap.infra.advisory_lock import (
    advisory_lock,
    connection_advisory_lock,
    discard_connection_on_failure,
    try_advisory_lock,
    xact_advisory_lock,
)
from kortravelmap.infra.batch_dag import (
    BatchDagCancellationWon,
    BatchDagMvPrepared,
    BatchDagPrepared,
    BatchDagRunResult,
    batch_dag_mutex_key,
    fail_batch_dag_phase,
    finish_batch_mv_phase,
    make_batch_dag_request,
    plan_batch_dag,
    prepare_batch_dag,
    reload_batch_phase_loss_result,
    run_batch_consistency_phase,
    start_batch_mv_phase,
)
from kortravelmap.infra.cache_target_reconciliation_repo import (
    observe_expired_cache_target_snapshot_backlog as repo_observe_cache_target_snapshot_backlog,
)
from kortravelmap.infra.cache_target_reconciliation_repo import (
    prune_expired_cache_target_snapshots_batch as repo_prune_cache_target_snapshots_batch,
)
from kortravelmap.infra.cache_target_snapshot_gc_observation_repo import (
    record_cache_target_snapshot_gc_observation as repo_record_cache_target_snapshot_gc_observation,
)
from kortravelmap.infra.canonical_feature_ids import resolve_canonical_feature_ids
from kortravelmap.infra.consistency import (
    BACKUP_LAST_SUCCESS_WARN_SECONDS,
    DEDUP_PENDING_WARN_THRESHOLD,
    DEDUP_SCORE_REGRESSION_WARN_POINTS,
    PROVIDER_LAST_SUCCESS_WARN_SECONDS,
    ConsistencyReport,
    FileObjectRef,
)
from kortravelmap.infra.consistency import (
    run_consistency_checks as repo_run_consistency_checks,
)
from kortravelmap.infra.db import (
    make_async_session_factory,
    make_connection_session_factory,
)
from kortravelmap.infra.dedup_refresh_repo import (
    DedupRefreshScope,
    list_dedup_eligible_feature_ids,
    list_dedup_refresh_features,
    list_route_overlap_pairs,
)
from kortravelmap.infra.dedup_repo import (
    DedupEligibility,
    DedupQueueResult,
    DedupRescore,
    DedupScoreRegression,
    StaleDedupReview,
    apply_dedup_rescores,
    enqueue_dedup_candidates,
    list_stale_dedup_reviews,
    pending_dedup_reviews,
    queue_score,
    score_regression,
)
from kortravelmap.infra.enrichment_review_repo import (
    EnrichmentDecisionResult,
)
from kortravelmap.infra.enrichment_review_repo import (
    decide_enrichment_review as repo_decide_enrichment_review,
)
from kortravelmap.infra.enrichment_review_repo import (
    pending_enrichment_reviews as repo_pending_enrichment_reviews,
)
from kortravelmap.infra.failure_summary import FailureSummary
from kortravelmap.infra.feature_geocode_reuse import (
    read_reusable_geo_columns as repo_read_reusable_geo_columns,
)
from kortravelmap.infra.feature_operation_repo import (
    abandon_dagster_feature_run as repo_abandon_dagster_feature_run,
)
from kortravelmap.infra.feature_operation_repo import (
    append_dagster_feature_attempt_event as repo_append_dagster_feature_attempt_event,
)
from kortravelmap.infra.feature_operation_repo import (
    ensure_dagster_feature_operation as repo_ensure_dagster_feature_operation,
)
from kortravelmap.infra.feature_operation_repo import (
    finish_dagster_feature_membership as repo_finish_dagster_feature_membership,
)
from kortravelmap.infra.feature_operation_repo import (
    is_reconcilable_dagster_feature_run as repo_is_reconcilable_dagster_feature_run,
)
from kortravelmap.infra.feature_operation_repo import (
    list_feature_operation_memberships as repo_list_feature_operation_memberships,
)
from kortravelmap.infra.feature_operation_repo import (
    list_reconcilable_dagster_feature_runs as repo_list_reconcilable_feature_runs,
)
from kortravelmap.infra.feature_operation_repo import (
    reconcile_dagster_feature_run as repo_reconcile_dagster_feature_run,
)
from kortravelmap.infra.feature_operation_repo import (
    record_feature_operation_invariant_conflict,
)
from kortravelmap.infra.feature_operation_repo import (
    record_feature_operation_reconcile_stalled as repo_record_reconcile_stalled,
)
from kortravelmap.infra.feature_operation_repo import (
    resolve_feature_operation_dataset_membership as repo_resolve_operation_dataset_member,
)
from kortravelmap.infra.feature_operation_repo import (
    resolve_feature_operation_memberships as repo_resolve_feature_operation_memberships,
)
from kortravelmap.infra.feature_operation_repo import (
    resolve_frozen_feature_operation_datasets as repo_resolve_frozen_feature_operation_datasets,
)
from kortravelmap.infra.feature_repo import (
    BaseReprojectionBacklog,
    EnrichmentLoadResult,
    FeatureLoadResult,
    FeatureSearchPage,
    NearbyFeaturePage,
    NoticeFeatureLoadResult,
    NoticeReconcileResult,
    arm_feature_curation_write_wait,
    capture_provider_curation_input,
    features_in_bbox,
    find_active_primary_source_entities,
    get_feature_row,
    get_feature_rows_by_ids,
    load_bundles,
    load_source_record_links,
    lock_feature_curation_write,
    read_base_reprojection_backlog,
    resolve_active_provider_dataset_id,
    retire_features_absent_from_snapshot,
    retire_features_by_source_entity_ids,
    retire_features_withdrawn_by_provider,
    retire_geometryless_area_features_by_source,
    retire_placeless_events_superseded_by_venue,
    supersede_stale_notice_features,
)
from kortravelmap.infra.feature_repo import (
    features_nearby as repo_features_nearby,
)
from kortravelmap.infra.feature_repo import (
    features_nearby_poi_cache_target as repo_features_nearby_poi_cache_target,
)
from kortravelmap.infra.feature_repo import (
    find_unchanged_active_source_entities as repo_find_unchanged_active_source_entities,
)
from kortravelmap.infra.feature_repo import (
    get_notice_snapshot_watermark as repo_get_notice_snapshot_watermark,
)
from kortravelmap.infra.feature_repo import (
    load_authoritative_notice_snapshot as repo_load_authoritative_notice_snapshot,
)
from kortravelmap.infra.feature_repo import (
    load_notice_event_bundles as repo_load_notice_event_bundles,
)
from kortravelmap.infra.feature_repo import (
    purge_expired_notices as repo_purge_expired_notices,
)
from kortravelmap.infra.feature_repo import (
    reobserve_unchanged_source_entities as repo_reobserve_unchanged_source_entities,
)
from kortravelmap.infra.feature_repo import (
    search_features as repo_search_features,
)
from kortravelmap.infra.feature_update_executor import (
    FEATURE_UPDATE_EXECUTION_FAILED_EVENT_CODE,
    FEATURE_UPDATE_RETRIES_EXHAUSTED_EVENT_CODE,
    FEATURE_UPDATE_RUN_FAILED_EVENT_CODE,
    FeatureUpdateExecutionResult,
    FeatureUpdateRetryOutcome,
    ProviderDatasetRefreshRunner,
    fail_update_request_state,
    mark_update_request_cache_targets_failed,
    record_update_request_failure_events,
    record_update_request_relay_failed,
    record_update_request_retry_events,
    retry_or_fail_update_request_state,
)
from kortravelmap.infra.feature_update_executor import (
    execute_feature_update_request as repo_execute_feature_update_request,
)
from kortravelmap.infra.feature_update_executor import (
    execute_next_feature_update_request as repo_execute_next_feature_update_request,
)
from kortravelmap.infra.feature_update_repo import (
    FEATURE_UPDATE_MAX_RETRIES,
    FeatureUpdateRequest,
    FeatureUpdateRequestPage,
    FeatureUpdateRequestPreview,
)
from kortravelmap.infra.feature_update_repo import (
    enqueue_feature_update_request as repo_enqueue_feature_update_request,
)
from kortravelmap.infra.feature_update_repo import (
    get_update_request as repo_get_update_request,
)
from kortravelmap.infra.feature_update_repo import (
    list_update_requests as repo_list_update_requests,
)
from kortravelmap.infra.feature_update_repo import (
    peek_next_update_request as repo_peek_next_update_request,
)
from kortravelmap.infra.feature_update_repo import (
    peek_update_requests as repo_peek_update_requests,
)
from kortravelmap.infra.feature_update_repo import (
    preview_feature_update_request as repo_preview_feature_update_request,
)
from kortravelmap.infra.feature_update_repo import (
    start_update_request as repo_start_update_request,
)
from kortravelmap.infra.integrity_violation_repo import (
    IntegrityObservationReceipt,
    close_stale_integrity_findings,
    find_fresh_open_findings,
    purge_resolved_integrity_findings,
    resolve_open_findings_by_key,
    resolve_primary_features_by_source_record,
    sync_integrity_findings,
)
from kortravelmap.infra.jobs_repo import ImportJobDatasetTarget, ImportJobEvent
from kortravelmap.infra.lock_wait import armed_lock_wait_expired
from kortravelmap.infra.merge_repo import MergeOutcome, merge_from_review
from kortravelmap.infra.place_gallery_repo import (
    PlaceGalleryRefreshResult,
    refresh_place_gallery_images,
)
from kortravelmap.infra.place_supplement_repo import (
    SupplementRefreshResult,
    purge_place_supplements,
    read_supplement_payloads,
    refresh_place_supplements,
    tourapi_content_ids,
)
from kortravelmap.infra.price_repo import PriceFeatureLoadResult
from kortravelmap.infra.price_repo import (
    load_price_values as repo_load_price_values,
)
from kortravelmap.infra.provider_field_candidates import arm_provider_field_shadow
from kortravelmap.infra.provider_refresh_policy_repo import (
    list_operation_refresh_states as repo_list_operation_refresh_states,
)
from kortravelmap.infra.search_prominence_repo import (
    SearchProminenceRefreshResult,
    refresh_search_prominence,
)
from kortravelmap.infra.source_replay_repo import CurrentSourceRecord
from kortravelmap.infra.source_replay_repo import (
    count_active_source_entities as repo_count_active_source_entities,
)
from kortravelmap.infra.source_replay_repo import (
    read_current_source_records as repo_read_current_source_records,
)
from kortravelmap.infra.source_replay_repo import (
    read_detail_priority_scores as repo_read_detail_priority_scores,
)
from kortravelmap.infra.status_repo import StatusCounts, gather_status_counts
from kortravelmap.infra.sync_state_repo import (
    SyncState,
)
from kortravelmap.infra.sync_state_repo import (
    get_sync_state as repo_get_sync_state,
)
from kortravelmap.infra.sync_state_repo import (
    get_sync_state_for_operation_membership as repo_get_sync_state_for_operation_membership,
)
from kortravelmap.infra.sync_state_repo import (
    list_sync_states as repo_list_sync_states,
)
from kortravelmap.infra.sync_state_repo import (
    record_sync_failure as repo_record_sync_failure,
)
from kortravelmap.infra.sync_state_repo import (
    record_sync_failure_for_operation_membership as repo_record_operation_failure,
)
from kortravelmap.infra.sync_state_repo import (
    record_sync_success as repo_record_sync_success,
)
from kortravelmap.infra.sync_state_repo import (
    record_sync_success_for_operation_membership as repo_record_operation_success,
)
from kortravelmap.infra.theme_attach_repo import (
    ThemeAttachMode,
    ThemeAttachReport,
    ThemeAttachSpec,
    load_theme_attach_bundles,
)
from kortravelmap.infra.transaction_limits import (
    apply_transaction_limits,
    remaining_seconds,
    transaction_deadline,
)
from kortravelmap.infra.venue_candidates_repo import (
    find_venue_candidates as repo_find_venue_candidates,
)
from kortravelmap.infra.wikipedia_repo import (
    RecordOutcome,
    WikipediaFreshnessUpdate,
    WikipediaMatchedArticle,
    WikipediaMatchWrite,
    WikipediaScopePlace,
    apply_wikipedia_freshness,
    list_wikipedia_matched_articles,
    list_wikipedia_scope_places,
    prune_wikipedia_matches,
    purge_wikipedia_matches,
    record_wikipedia_match,
)
from kortravelmap.mois import DEFAULT_BATCH_SIZE as MOIS_DEFAULT_BATCH_SIZE
from kortravelmap.mois import (
    MoisBulkJobResult,
    MoisBulkSyncResult,
    MoisClosedJobResult,
    MoisIncrementalJobResult,
    load_mois_license_features_bulk,
    run_mois_license_bulk_job,
    run_mois_license_closed_job,
    run_mois_license_incremental_job,
    sync_mois_license_features_bulk,
)
from kortravelmap.mois_authority_changes import (
    AuthorityChanges,
    find_authority_changes,
    read_license_row_keys,
)
from kortravelmap.offline_upload import (
    OfflineUploadColumnMapping,
    OfflineUploadLoadResult,
    OfflineUploadObjectStore,
    OfflineUploadValidationResult,
)
from kortravelmap.offline_upload import (
    run_offline_upload_load_job as repo_run_offline_upload_load_job,
)
from kortravelmap.offline_upload import (
    run_offline_upload_validation_job as repo_run_offline_upload_validation_job,
)
from kortravelmap.providers.mois import DATASET_KEY_BULK as MOIS_DATASET_KEY_BULK
from kortravelmap.providers.mois import DATASET_KEY_HISTORY as MOIS_DATASET_KEY_HISTORY
from kortravelmap.providers.mois import PROVIDER_NAME as MOIS_PROVIDER_NAME
from kortravelmap.settings import (
    FEATURE_LOAD_CURATION_LOCK_WAIT_SECONDS_DEFAULT,
    FEATURE_LOAD_CURATION_LOCK_WAIT_TOTAL_SECONDS_DEFAULT,
)

if TYPE_CHECKING:
    from collections.abc import (
        AsyncIterable,
        AsyncIterator,
        Collection,
        Iterable,
        Mapping,
        Sequence,
    )
    from datetime import datetime
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

    from kortravelmap.core.dedup import DedupCandidate, DedupInput, DedupMatch
    from kortravelmap.dto import FeatureBundle, SourceLink, SourceRecord
    from kortravelmap.dto.geo_dataset import DatasetRef, GeoLoadContext
    from kortravelmap.dto.price import PriceValue
    from kortravelmap.geocoding import AddressResolver, ReverseGeocoder
    from kortravelmap.infra.feature_geocode_stamp_repo import GeoCoverage
    from kortravelmap.infra.scope_repo import SigunguByRadiusResolver
    from kortravelmap.providers.mois import MoisLicensePlaceRecord
    from kortravelmap.settings import KorTravelMapSettings

_LOG = logging.getLogger(__name__)

_T = TypeVar("_T")

#: fence 대기가 55P03으로 끝난 뒤 쓰기 transaction을 다시 열기 전 쉬는 시간(초)의 첫 값과 천장.
#: 시도마다 두 배, 0.5~1배 jitter — 줄 선 적재들이 같은 순간에 다시 줄을 서지 않게 하고, 그 틈에
#: API 단건 writer·root 완결이 fence를 잡을 수 있게 한다(T-LOAD-LOCK-WAIT 3안).
_FEATURE_LOAD_REOPEN_BACKOFF_SECONDS: Final[float] = 5.0
_FEATURE_LOAD_REOPEN_BACKOFF_MAX_SECONDS: Final[float] = 60.0
#: 남은 예산이 이보다 짧으면 다시 열지 않는다. 무장은 늘리기만 하므로
#: (엔진 ``lock_timeout`` 이상은 그대로) 남은 예산이 엔진 값(Dagster 30초)보다
#: 짧은 마지막 대기는 실제로 엔진 값만큼 기다려 예산을 넘긴다 — 바닥을 엔진
#: 값과 같게 둬 그 초과를 없앤다. 엔진 값이 더 큰 환경에서는 마지막 시도가
#: 최대 (엔진 값 − 30초)만큼 예산을 넘을 수 있다.
_FEATURE_LOAD_REOPEN_MIN_WAIT_MS: Final[int] = 30_000


class FeatureLoadRunLog(Protocol):
    """run 로그 sink — Dagster ``context.log``처럼 완성된 문장 하나를 받는다."""

    def info(self, msg: str) -> Any: ...

    def warning(self, msg: str) -> Any: ...


@dataclass(frozen=True)
class FeatureLoadRunScope:
    """적재를 부르는 run의 경계 — fence 대기 예산을 run 상한 안에 묶고 그 사건을 run 로그에 남긴다.

    ``deadline``은 :func:`time.monotonic` 기준 시각이다(run 상한에서 꼬리를 뺀 값). 있으면
    :meth:`AsyncKorTravelMapClient._run_feature_load_write`의 총 예산·각 대기가 그 앞에서 끝난다 —
    fence 줄에서 run 상한을 넘겨 Dagster run monitor의 강제 FAILURE로 끝나지 않고, 예산 소진(55P03)
    으로 끝난다. ``log``는 다시 열기 사건을 run 이벤트 로그에도 싣는다(이 모듈의 Python logger는
    Dagster ``managed_python_loggers``에 없어 event log에 닿지 않는다).
    """

    deadline: float | None = None
    log: FeatureLoadRunLog | None = None


_FEATURE_LOAD_RUN_SCOPE: ContextVar[FeatureLoadRunScope | None] = ContextVar(
    "kortravelmap_feature_load_run_scope", default=None
)


@contextmanager
def feature_load_run_scope(scope: FeatureLoadRunScope) -> Iterator[None]:
    """이 문맥(같은 task와 그 자식 task)의 적재 호출에 ``scope``를 건다."""
    token = _FEATURE_LOAD_RUN_SCOPE.set(scope)
    try:
        yield
    finally:
        _FEATURE_LOAD_RUN_SCOPE.reset(token)


def _emit_feature_load_event(level: Literal["info", "warning"], msg: str, *args: object) -> None:
    getattr(_LOG, level)(msg, *args)
    scope = _FEATURE_LOAD_RUN_SCOPE.get()
    if scope is not None and scope.log is not None:
        getattr(scope.log, level)(msg % args)

#: 큐 요청 상태 전이 뒤 후처리(relay ``failed``·target 실패 시각·import job event) 전체의 마감(초).
#: 호출자가 더 이른 마감을 걸었으면 그쪽을 지킨다 — failure sensor는 상태 전이와 후처리를 함께
#: ADR-112 run-status 예산(20초) 안에 묶는다(:func:`~kortravelmap.infra.transaction_limits.
#: transaction_deadline`, #1551 리뷰).
_FEATURE_UPDATE_FOLLOWUP_BUDGET_SECONDS: Final[float] = 20.0
#: 후처리 시도 하나의 마감(초). 시도마다 이 마감에서 ADR-112 규칙으로 서버 쪽 상한을 건다(8초면
#: ``statement_timeout`` 5초·``lock_timeout`` 4초) — 앞 단계가 막혀도 뒤 단계에 몫이 남는다.
_FEATURE_UPDATE_FOLLOWUP_ATTEMPT_SECONDS: Final[float] = 8.0
#: 남은 시간이 이보다 적으면 새 시도를 시작하지 않는다(서버 쪽 ``statement_timeout``의 바닥값).
_FEATURE_UPDATE_FOLLOWUP_MIN_ATTEMPT_SECONDS: Final[float] = 1.0
#: 후처리 단계가 실패했을 때 한 번 더 시도하기 전의 대기(초).
_FEATURE_UPDATE_FOLLOWUP_RETRY_DELAY_SECONDS: Final[float] = 1.0

__all__ = [
    "AsyncKorTravelMapClient",
    "FeatureLoadRunLog",
    "FeatureLoadRunScope",
    "feature_load_run_scope",
    "BatchDagRunResult",
    "CacheTargetSnapshotGcDrainResult",
    "DEDUP_REGRESSION_METADATA_LIMIT",
    "DEDUP_RESCORE_BATCH_SIZE",
    "DedupRefreshResult",
    "DedupRescoreResult",
    "DedupScoreRegression",
    "DedupSyncResult",
    "DagsterFeatureOperationCursor",
    "DagsterFeatureOperationMutation",
    "DagsterFeatureOperationPage",
    "FeatureOperationInvariantConflict",
    "IntegrityFindingSyncResult",
    "OfflineUploadColumnMapping",
    "OfflineUploadLoadResult",
    "OfflineUploadValidationResult",
    "PriceFeatureLoadResult",
    "ProviderDatasetOperationMembership",
    "ProviderDatasetOperationKey",
]


@dataclass(frozen=True)
class DedupSyncResult:
    """``sync_dedup_candidates`` 결과 — 탐지된 후보 + 큐 적재 카운트.

    - ``candidates`` — ``find_dedup_candidates`` 출력 (score 내림차순).
    - ``queue`` — ``ops.dedup_review_queue`` upsert 결과
      (inserted/updated/skipped).
    """

    candidates: list[DedupCandidate]
    queue: DedupQueueResult


@dataclass(frozen=True)
class DedupRefreshResult:
    """DB 기준 dedup 후보 refresh 결과."""

    mode: str
    left_scope: DedupRefreshScope
    right_scope: DedupRefreshScope | None
    left_count: int
    right_count: int
    candidates: list[DedupCandidate]
    queue: DedupQueueResult
    stale_dropped: int = 0
    """비교 뒤 쓰기 직전 다시 보니 비활성·삭제돼 큐에 올리지 않은 후보 수(2026-11-29)."""

    def as_metadata(self) -> dict[str, object]:
        """Dagster metadata로 바로 기록할 수 있는 summary."""
        metadata: dict[str, object] = {
            "mode": self.mode,
            "left_scope": self.left_scope.as_metadata(),
            "right_scope": (
                self.right_scope.as_metadata() if self.right_scope is not None else None
            ),
            "left_count": self.left_count,
            "right_count": self.right_count,
            "candidates_total": len(self.candidates),
            "queue_inserted": self.queue.inserted,
            "queue_updated": self.queue.updated,
            "queue_skipped": self.queue.skipped,
            "queue_regressions": len(self.queue.regressions),
            "stale_dropped": self.stale_dropped,
        }
        return metadata


DEDUP_RESCORE_BATCH_SIZE: Final[int] = 500
"""재채점 한 묶음의 행 수. 읽기·쓰기 transaction이 각각 이만큼만 쥔다.

2026-11-30 prod 실측: pending 9,115행, 500행 읽기 한 번 약 0.34초(두 Feature PK 조회 + 자격 술어) →
19묶음 약 6~7초, 쓰기는 묶음마다 UPDATE 한 문장(행 잠금 500개, 수십 ms). 표 수준 잠금은
``ROW EXCLUSIVE``뿐이라 관리자 판정·refresh upsert와 행 단위로만 만난다."""


DEDUP_REGRESSION_METADATA_LIMIT: Final[int] = 100
"""op metadata에 남기는 회귀 행 수 상한 — 하락 폭 큰 순. ``regression_count``는 전체를 센다.

첫 배포 뒤 재채점처럼 한 번에 수백 행이 떨어질 수 있다. Dagster metadata 한 항목을 키우지 않고,
행 단위 흔적은 큐 행의 ``peak_total_score``가 갖는다(#1591 리뷰)."""


def dedup_regression_metadata(
    regressions: Iterable[DedupScoreRegression],
    *,
    count: int | None = None,
    limit: int = DEDUP_REGRESSION_METADATA_LIMIT,
) -> dict[str, object]:
    """회귀 목록 → ``regression_count``(전체)·``regressions``(하락 폭 상위 ``limit``건) metadata.

    ``count``를 주면 그것을 전체 수로 쓴다 — 이미 상한으로 잘린 목록을 합칠 때(상위 ``limit``은
    각 부분의 상위 ``limit`` 합집합 안에 있으므로 정확하다).
    """
    items = sorted(regressions, key=lambda item: (-item.drop, item.review_id))
    return {
        "regression_count": len(items) if count is None else count,
        "regressions": [
            {
                "review_id": item.review_id,
                "from": item.score_before,
                "to": item.score_after,
                "drop": item.drop,
                "path": item.path,
            }
            for item in items[:limit]
        ],
    }


def dedup_regressions_from_metadata(metadata: Mapping[str, object]) -> list[DedupScoreRegression]:
    """``dedup_regression_metadata``가 만든 ``regressions``를 다시 읽는다(op 사이 전달용)."""
    raw = metadata.get("regressions")
    if not isinstance(raw, list):
        return []
    items: list[DedupScoreRegression] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        before, after = entry.get("from"), entry.get("to")
        if not isinstance(before, int | float) or not isinstance(after, int | float):
            continue
        items.append(
            DedupScoreRegression(
                review_id=str(entry.get("review_id")),
                score_before=float(before),
                score_after=float(after),
                path="rescore" if entry.get("path") == "rescore" else "upsert",
            )
        )
    return items


@dataclass(frozen=True)
class DedupRescoreResult:
    """refresh가 다시 내보내지 않은 pending 행 재채점 결과(2026-11-30)."""

    scored_before: datetime
    examined: int = 0
    updated: int = 0
    batches: int = 0
    by_eligibility: Mapping[str, int] = field(default_factory=dict)
    """읽어서 매긴 행(``examined`` 기준)의 적격성별 수. ``unjudged``는 판정 못 함."""
    dropped: int = 0
    """실제로 쓴 행 중 점수가 조금이라도 떨어진 행 수."""
    regressions: tuple[DedupScoreRegression, ...] = ()
    """실제로 쓴 행 중 ``DEDUP_SCORE_REGRESSION_POINTS`` 이상 떨어진 행 전부.

    재채점이 baseline을 다시 깔면 F7은 "그 하루의 회귀"만 본다. 그래서 어느 행이 얼마나
    떨어졌는지는 op metadata(하락 폭 상위 ``DEDUP_REGRESSION_METADATA_LIMIT``건 + 전체 수)와 큐 행의
    ``peak_total_score``·``peak_scored_at``이 남긴다(2026-11-30 리뷰 D3·N1).
    """

    def as_metadata(self) -> dict[str, object]:
        """Dagster metadata로 바로 기록할 수 있는 summary."""
        return {
            "scored_before": self.scored_before.isoformat(),
            "examined": self.examined,
            "updated": self.updated,
            # 읽은 뒤 쓰기 전에 관리자가 판정했거나 다른 경로가 새 점수를 쓴 행.
            "skipped": self.examined - self.updated,
            "batches": self.batches,
            "by_eligibility": dict(self.by_eligibility),
            "dropped": self.dropped,
            **dedup_regression_metadata(self.regressions),
        }


def _rescore_stale_review(review: StaleDedupReview) -> DedupRescore:
    """큐 행 1건 재채점 — 순수 함수(연결 없음).

    두 Feature 중 하나라도 dedup 대상 자격을 잃었으면 ``feature_ineligible``이 판정을 이긴다(점수는
    그래도 현재 값으로 매긴다 — 관리자가 보는 숫자가 낡지 않게).
    """
    assessment = reassess_queued_pair(review.feature_a, review.feature_b, rule=review.rule)
    eligibility: DedupEligibility | None = (
        "feature_ineligible" if not review.features_eligible else assessment.verdict
    )
    return DedupRescore(
        review_id=review.review_id,
        score_before=review.total_score,
        score=assessment.score,
        name_score=assessment.name_score,
        spatial_score=assessment.spatial_score,
        category_score=assessment.category_score,
        decision_reason=(
            assessment.decision_reason if eligibility == "eligible" else None
        ),
        eligibility=eligibility,
    )


@dataclass(frozen=True, slots=True)
class AddressValidationFinding:
    """durable하게 남길 주소/좌표 검증 finding 1건 (T-VN-H30A).

    ``linked``가 핵심이다. ``ops.data_integrity_violations``의 ``feature_id``/
    ``source_record_key``는 **FK**인데 주소 검증은 적재 **전**에 돌아서, drop된 행은 두 대상이
    아직(또는 영원히) DB에 없다. 그대로 넘기면 FK 위반으로 기록 자체가 실패한다.
    적재된 대상만 ``linked=True``로 표시하고, 나머지는 id를 ``payload``로만 나른다.
    """

    dedupe_key: str
    violation_type: str
    severity: str
    message: str
    provider: str | None = None
    dataset_key: str | None = None
    source_record_key: str | None = None
    feature_id: str | None = None
    linked: bool = False
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class IntegrityFindingSyncResult:
    """주소 검증 finding 관측·중복 제거·durable upsert 카운트."""

    observed_count: int
    unique_count: int
    upserted_count: int

    @property
    def unrecorded_count(self) -> int:
        """고유 finding 중 durable하게 기록되지 않은 건수."""
        return max(0, self.unique_count - self.upserted_count)


@dataclass(frozen=True, slots=True)
class CacheTargetSnapshotGcDrainResult:
    """만료 cache-target snapshot background drain 실행 결과."""

    acquired: bool
    skipped: bool
    batches: int
    deleted_items: int
    deleted_headers: int
    remaining_items: int | None
    remaining_headers: int | None
    #: 이 drain이 compaction으로 표시한 material 수(T-VN-41S). 표시와 item 삭제는
    #: 서로 다른 batch에 걸쳐 있을 수 있으므로 `deleted_items`와 합이 맞지 않는다.
    compacted_materials: int = 0
    total_items: int | None = None
    total_headers: int | None = None
    unexpired_unreferenced_items: int | None = None
    unexpired_unreferenced_headers: int | None = None
    referenced_items: int | None = None
    referenced_headers: int | None = None
    snapshot_table_bytes: int | None = None
    snapshot_index_bytes: int | None = None
    snapshot_dead_tuples: int | None = None
    snapshot_vacuum_lag_seconds: int | None = None
    observation_run_id: str | None = None
    observed_at: datetime | None = None
    observation_referenced_items: int | None = None
    observation_referenced_headers: int | None = None
    previous_observation_run_id: str | None = None
    previous_observed_at: datetime | None = None
    previous_referenced_items: int | None = None
    previous_referenced_headers: int | None = None
    growth_baseline_observation_run_id: str | None = None
    growth_baseline_observed_at: datetime | None = None
    growth_baseline_referenced_items: int | None = None
    growth_baseline_referenced_headers: int | None = None
    observation_growth_baseline_eligible: bool | None = None
    observation_growth_min_interval_seconds: int | None = None


class AsyncKorTravelMapClient:
    """라이브러리 진입점 — DB 적재/조회 + dedup 후보 동기화 오케스트레이션.

    Parameters
    ----------
    engine
        ``infra.make_async_engine`` 등으로 만든 ``AsyncEngine`` (호출자 소유).
    settings
        ``KorTravelMapSettings`` (선택). 현재 적재/dedup 경로는 사용하지 않으나,
        후속 file upload 경로가 참조.

    Examples
    --------
    >>> async with AsyncKorTravelMapClient(engine) as client:  # doctest: +SKIP
    ...     result = await client.load_feature_bundles(bundles)
    ...     sync = await client.sync_dedup_candidates(knps_temples, krh_temples)
    """

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        settings: KorTravelMapSettings | None = None,
    ) -> None:
        self._engine = engine
        self._session_factory = make_async_session_factory(engine)
        self._settings = settings
        #: provider 적재 transaction이 ``feature-curation-write``를 처음 잡을 때 기다릴 상한(ms).
        #: :meth:`_feature_load_transaction`만 쓴다(T-LOAD-LOCK-WAIT).
        self._feature_load_lock_wait_ms = 1000 * (
            settings.feature_load_curation_lock_wait_seconds
            if settings is not None
            else FEATURE_LOAD_CURATION_LOCK_WAIT_SECONDS_DEFAULT
        )
        #: 한 적재가 fence 줄에서 쓰는 총 예산(ms) — 한 번의 대기가 끝나면 받아 둔 입력으로
        #: 쓰기 transaction을 다시 여는 한도다(:meth:`_run_feature_load_write`).
        self._feature_load_lock_total_wait_ms = 1000 * (
            settings.feature_load_curation_lock_wait_total_seconds
            if settings is not None
            else FEATURE_LOAD_CURATION_LOCK_WAIT_TOTAL_SECONDS_DEFAULT
        )
        #: 이 client의 session이 **바깥 transaction에 결합돼 있는가.**
        #:
        #: dagster feature-update runner가 `_bind_client_to_session`으로 복제본을
        #: 만들 때만 참이 된다. 결합된 client에서 난 실패는 그 rollback이 바깥
        #: transaction까지 되감으므로 **회복 불가**다 — 호출자가 완화 모드라도
        #: 삼키면 안 되고, 그 판단을 하려면 이 사실이 노출돼 있어야 한다.
        self._transaction_bound = False
        self._provider_field_shadow_revision = (
            settings.provider_field_shadow_policy_revision if settings is not None else None
        )
        self._provider_field_shadow_scopes = (
            settings.provider_field_shadow_scopes if settings is not None else frozenset()
        )

    async def __aenter__(self) -> AsyncKorTravelMapClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # engine 수명은 호출자 소유 (ADR-004 infra/db.py) — 여기서 dispose 안 함.
        return None

    @asynccontextmanager
    async def _feature_load_transaction(
        self, *, wait_ms: int | None = None, shadow: bool = True
    ) -> AsyncIterator[AsyncSession]:
        """provider 적재 쓰기 transaction — 첫 ``feature-curation-write`` 획득만 길게 기다린다.

        다른 적재의 쓰기 단계가 fence를 쥐는 동안 Dagster 엔진의 ``lock_timeout``(30초)으로는
        55P03으로 죽는다(2026-10-22, 다섯 dataset). 대기 상한은 ``wait_ms``(기본
        ``feature_load_curation_lock_wait_seconds``)이고 그 한 문장만 늘린 뒤 되돌린다
        (:func:`~kortravelmap.infra.feature_repo.arm_feature_curation_write_wait`). 메서드는 이것을
        직접 열지 않고 :meth:`_run_feature_load_write`로 연다. 어느 메서드가 무장되는지는
        ``tests/unit/test_feature_load_curation_lock_wait.py``의 분류표가 정본이다.
        """
        async with self._session_factory() as session, session.begin():
            arm_feature_curation_write_wait(
                session, self._feature_load_lock_wait_ms if wait_ms is None else wait_ms
            )
            if shadow:
                arm_provider_field_shadow(
                    session,
                    self._provider_field_shadow_revision,
                    self._provider_field_shadow_scopes,
                )
            yield session

    async def _run_feature_load_write(
        self,
        write: Callable[[AsyncSession], Awaitable[_T]],
        *,
        shadow: bool = True,
    ) -> _T:
        """``write``를 무장한 적재 transaction에서 돌린다 — fence 줄에서 시간이 다 되면 다시 연다.

        T-LOAD-LOCK-WAIT 3안. 한 번의 대기(``feature_load_curation_lock_wait_seconds``)는 그보다
        오래 쥐는 적재(등산로 대량 은퇴 run 약 33분, ADR-128) 뒤에서 55P03으로 끝난다. 종전에는 그
        실패가 run 실패였고 Dagster retry가 fetch·역지오코딩부터 다시 했다 — 받아 둔 입력을 버리고
        몇 시간을 다시 쓴다. 이제 **무장한 대기 문장이 55P03으로 끝났을 때만**
        (:func:`~kortravelmap.infra.lock_wait.armed_lock_wait_expired`) rollback된 transaction을
        닫고, 짧게 쉰 뒤(jitter backoff) 같은 ``write``로 새 transaction을 연다. 총 예산은
        ``feature_load_curation_lock_wait_total_seconds``이고 마지막 대기는 남은 예산으로 줄인다.

        다시 여는 것이 안전한 이유: 무장한 대기는 fence(P EX)를 처음 잡는 문장이고, 실패한
        transaction은 전부 rollback된다. ``write``는 이미 받아 둔 입력(메모리 bundle·spool)만 읽고
        DB 밖에 남기는 것이 없어야 한다 — 이 클래스의 적재 메서드는 입력을 transaction 앞에서
        ``list``·spool로 굳힌다.

        다시 열지 않는 경우: 다른 오류(행 잠금 55P03·검증·제약 위반), 바깥 transaction에 결합된
        client(큐 경로 — rollback이 executor transaction까지 되감는다, 종전처럼 한 번), 대기를 끈
        설정(``0``), 남은 예산이 :data:`_FEATURE_LOAD_REOPEN_MIN_WAIT_MS`보다 짧을 때.

        대가: 다시 연 시도는 PostgreSQL 잠금 줄의 **맨 뒤**로 간다 — 그 사이 줄에
        선 다른 writer가 먼저 잡는다(FIFO 공정성 상실. 의도: backoff 동안 줄에서
        빠져 API 단건 writer에게 틈을 준다). 예산은 **호출 하나**마다다 — MOIS
        chunk 적재처럼 한 run이 여러 번 부르면(권위 완료도) 호출마다 새 예산을
        받는다. 다시 연 횟수는 성공 시 INFO, 시도마다 WARNING 로그로 남는다.

        run 경계(:func:`feature_load_run_scope`)가 있으면 총 예산과 각 대기를 그 ``deadline`` 앞으로
        깎고, 로그를 run 로그에도 싣는다.
        """
        began = monotonic()
        scope = _FEATURE_LOAD_RUN_SCOPE.get()
        budget_ms = self._feature_load_lock_total_wait_ms
        wait_ms = self._feature_load_lock_wait_ms
        if scope is not None and scope.deadline is not None:
            run_remaining_ms = max(0, int(1000 * (scope.deadline - began)))
            budget_ms = min(budget_ms, run_remaining_ms)
            wait_ms = min(wait_ms, run_remaining_ms)
        attempt = 1
        while True:
            opened: AsyncSession | None = None
            try:
                async with self._feature_load_transaction(
                    wait_ms=wait_ms, shadow=shadow
                ) as session:
                    opened = session
                    result = await write(session)
                if attempt > 1:
                    _emit_feature_load_event(
                        "info",
                        "feature-curation-write fence를 %d번째 시도에서 잡아 적재했다"
                        "(다시 연 횟수 %d, fence 줄 경과 %.0f초)",
                        attempt,
                        attempt - 1,
                        monotonic() - began,
                    )
                return result
            except DBAPIError:
                if (
                    opened is None
                    or self._transaction_bound
                    or not armed_lock_wait_expired(opened)
                ):
                    raise
                pause = exponential_delay(
                    _FEATURE_LOAD_REOPEN_BACKOFF_SECONDS, attempt - 1,
                    cap=_FEATURE_LOAD_REOPEN_BACKOFF_MAX_SECONDS,
                ) * random.uniform(0.5, 1.0)
                remaining_ms = budget_ms - int(1000 * (monotonic() - began + pause))
                if remaining_ms < _FEATURE_LOAD_REOPEN_MIN_WAIT_MS:
                    _emit_feature_load_event(
                        "warning",
                        "feature-curation-write fence 줄 예산 %d초를 %d번 시도로 다 썼다 — "
                        "실패로 끝낸다",
                        budget_ms // 1000,
                        attempt,
                    )
                    raise
                _emit_feature_load_event(
                    "warning",
                    "feature-curation-write fence를 %d번째 시도에서 못 잡았다 — %.1f초 쉬고 "
                    "받아 둔 입력으로 쓰기 transaction을 다시 연다(남은 예산 %.0f초)",
                    attempt,
                    pause,
                    remaining_ms / 1000,
                )
                await asyncio.sleep(pause)
                wait_ms = min(self._feature_load_lock_wait_ms, remaining_ms)
                attempt += 1

    @asynccontextmanager
    async def provider_run_lock(self, key: str) -> AsyncIterator[None]:
        """provider fetch→load 전체 실행을 DB instance 전역에서 직렬화한다.

        Dagster asset pool은 scheduled/manual asset run의 불필요한 동시 시작을
        줄이지만, feature update worker가 같은 실행 함수를 직접 부르는 경로까지
        포괄하지 못한다. session-level advisory lock을 유지해 어느 process/실행
        경로에서 호출하든 같은 ``key``의 provider 작업이 겹치지 않게 한다. process가
        종료되면 PostgreSQL connection과 함께 lock도 해제된다.

        **lock과 본문은 같은 physical connection 하나를 순차로 쓴다.** Dagster
        ``kor_travel_map_client`` resource는 ADR-107에 따라 ``pool_size=1,
        max_overflow=0``이다. 종전에는 lock이 session 하나(=연결 하나)를 끝까지 쥔
        채 본문의 client 호출이 각자 새 session을 열었으므로, 본문의 첫 DB 호출이
        pool의 유일한 연결을 기다리다 ``QueuePool limit of size 1 overflow 0``으로
        죽었다(2026-10-12 prod run ``bfd18ef5``, 4회 시도 모두 30초 만에 같은 자리).
        이제 lock을 잡은 connection에 이 client의 session factory를 lock 구간 동안
        다시 묶는다. client **객체는 그대로**다 — Dagster guard가 resource client와
        identity로 대조하고(``require_feature_operation_guard``), 본문 helper가
        ``context.resources``에서 client를 다시 꺼내므로 복사본을 넘기면 안 된다.
        본문은 이 client로 DB 호출을 **동시에** 하면 안 된다(연결 하나는 한 번에
        한 문장).

        feature update runner가 executor transaction에 결합한 client
        (``_transaction_bound``)는 이미 그 executor connection 하나에 묶여 있으므로
        그 transaction에 **transaction-level** lock(``pg_advisory_xact_lock``)을 건다.
        lock은 executor phase transaction이 끝날 때(commit·rollback) 풀린다. session lock을
        쓰면 본문 실패 때 공용 helper가 executor connection을 버려(executor의 request·scope
        lock과 실패 기록 쓰기가 함께 사라진다) 안 된다.
        """
        if self._transaction_bound:
            async with self._session_factory() as session:
                await xact_advisory_lock(session, key)
                yield
            return

        # `connection_advisory_lock`이 획득 autobegin을 commit해 connection을 transaction
        # 밖에 두고, 본문이 실패·취소되거나 해제가 실패하면 connection을 버려(server가
        # lock을 푼다) lock을 쥔 연결이 pool로 돌아가지 않게 한다.
        async with (
            self._engine.connect() as connection,
            connection_advisory_lock(connection, key),
        ):
            unpinned_session_factory = self._session_factory
            self._session_factory = make_connection_session_factory(connection)
            try:
                yield
            finally:
                self._session_factory = unpinned_session_factory

    async def drain_expired_cache_target_snapshots(
        self,
        *,
        max_batches: int = 2_000,
        max_seconds: float = 3_300,
        item_limit: int = 1_000,
        header_limit: int = 100,
        batch_statement_timeout_ms: int = 30_000,
        observation_run_id: str | None = None,
        observation_retention_days: int = 90,
        observation_growth_min_interval_seconds: int = 300,
    ) -> CacheTargetSnapshotGcDrainResult:
        """만료·미참조 cache-target snapshot backlog를 제한 내에서 비운다.

        별도 lock session의 session-level try-lock으로 process 전역 중복 drain을
        즉시 skip한다. 획득한 실행은 batch마다 새 session/transaction을 열어 commit해
        장시간 transaction과 대량 rollback을 피한다. repo가 반환한 system을 keyset
        cursor로 넘겨 exact 정렬 round-robin을 유지한다. 각 transaction에는 local
        ``statement_timeout``을 적용하고, 한 바퀴 동안 삭제 진척이 없으면 reader lock
        backlog를 남긴 채 종료한다. batch에서는 ``EXISTS``만 확인하고 정확한 전역
        remaining count는 종료 시 별도 observation transaction에서 한 번만 센다. 취소
        예외는 잡지 않아 transaction rollback과 lock 해제 뒤 호출자에게 그대로 전파한다.
        """
        if max_batches <= 0:
            raise ValueError("max_batches는 1 이상이어야 합니다.")
        if max_seconds <= 0:
            raise ValueError("max_seconds는 0보다 커야 합니다.")
        if not 0 < item_limit <= 10_000:
            raise ValueError("item_limit은 1 이상 10000 이하여야 합니다.")
        if not 0 < header_limit <= 1_000:
            raise ValueError("header_limit은 1 이상 1000 이하여야 합니다.")
        if not 0 < batch_statement_timeout_ms <= 300_000:
            raise ValueError(
                "batch_statement_timeout_ms는 1 이상 300000 이하여야 합니다."
            )
        if observation_run_id is not None:
            if (
                observation_run_id != observation_run_id.strip()
                or not observation_run_id
                or len(observation_run_id) > 255
            ):
                raise ValueError(
                    "observation_run_id는 trim된 1~255자 문자열이어야 합니다."
                )
            if not 1 <= observation_retention_days <= 3_650:
                raise ValueError(
                    "observation_retention_days는 1 이상 3650 이하여야 합니다."
                )
            if not 1 <= observation_growth_min_interval_seconds <= 86_400:
                raise ValueError(
                    "observation_growth_min_interval_seconds는 1 이상 86400 "
                    "이하여야 합니다."
                )

        # AsyncConnection context가 physical connection을 끝까지 pin한다. lock 획득
        # transaction은 즉시 commit하되 session-level advisory lock은 같은 backend에
        # 남고, finally의 unlock도 동일 connection에서 실행된다.
        # 실패·취소(망가진 connection에서의 unlock 실패 포함)면 lock 연결을 버려 server가
        # lock을 풀게 한다 — lock을 쥔 채 pool로 돌아가지 않게.
        async with (
            self._engine.connect() as lock_connection,
            discard_connection_on_failure(lock_connection),
            try_advisory_lock(lock_connection, "cache-target-snapshot-gc") as acquired,
        ):
            await lock_connection.commit()
            if not acquired:
                return CacheTargetSnapshotGcDrainResult(
                    acquired=False,
                    skipped=True,
                    batches=0,
                    deleted_items=0,
                    deleted_headers=0,
                    remaining_items=None,
                    remaining_headers=None,
                    compacted_materials=0,
                )
            # batch·관측 session도 lock 연결 위에서 순차로 연다. Dagster
            # ``kor_travel_map_client`` resource는 pool 1·추가 0이라(ADR-107) lock이
            # 연결을 쥔 채 새 session을 열면 두 번째 연결을 기다리다 pool timeout으로
            # 죽는다(고속도로 돌발 ``provider_run_lock``과 같은 결함, prod run
            # ``bfd18ef5``). 각 session은 자기 transaction을 commit해 끝낸다.
            pinned_session_factory = make_connection_session_factory(lock_connection)
            batches = 0
            deleted_items = 0
            deleted_headers = 0
            compacted_materials = 0
            deadline = monotonic() + max_seconds
            after_external_system: str | None = None
            systems_seen_in_round: set[str] = set()
            round_deleted = 0

            while batches < max_batches:
                remaining_seconds = deadline - monotonic()
                if remaining_seconds <= 0:
                    break
                statement_timeout_ms = min(
                    batch_statement_timeout_ms,
                    max(1, int(remaining_seconds * 1_000)),
                )
                async with (
                    pinned_session_factory() as batch_session,
                    batch_session.begin(),
                ):
                    await batch_session.execute(
                        text(
                            "SELECT set_config("
                            "'statement_timeout', :timeout, true)"
                        ),
                        {"timeout": f"{statement_timeout_ms}ms"},
                    )
                    batch = await repo_prune_cache_target_snapshots_batch(
                        batch_session,
                        after_external_system=after_external_system,
                        item_limit=item_limit,
                        header_limit=header_limit,
                    )
                batches += 1
                # compaction 표시도 진행으로 센다. 빼면 "표시만 하고 item은 다음
                # batch에서 지우는" 정상 진행이 no-progress로 읽혀 drain이 멈춘다.
                batch_deleted = (
                    batch.deleted_items
                    + batch.deleted_headers
                    + batch.compacted_materials
                )
                deleted_items += batch.deleted_items
                deleted_headers += batch.deleted_headers
                compacted_materials += batch.compacted_materials
                after_external_system = batch.external_system

                no_progress_round = False
                if batch.external_system is None:
                    no_progress_round = batch.has_more and batch_deleted == 0
                elif batch.external_system in systems_seen_in_round:
                    no_progress_round = round_deleted == 0 and batch_deleted == 0
                    systems_seen_in_round = {batch.external_system}
                    round_deleted = batch_deleted
                else:
                    systems_seen_in_round.add(batch.external_system)
                    round_deleted += batch_deleted
                # acquisition transaction을 오래 유지하지 않으면서 pinned backend의
                # 생존과 lock 소유를 batch 사이에 확인한다.
                await lock_connection.execute(text("SELECT 1"))
                await lock_connection.commit()
                if not batch.has_more or no_progress_round:
                    break

            async with (
                pinned_session_factory() as observation_session,
                observation_session.begin(),
            ):
                await observation_session.execute(
                    text(
                        "SELECT set_config("
                        "'statement_timeout', :timeout, true)"
                    ),
                    {"timeout": f"{batch_statement_timeout_ms}ms"},
                )
                backlog = await repo_observe_cache_target_snapshot_backlog(
                    observation_session
                )
                observation = None
                if observation_run_id is not None:
                    observation = (
                        await repo_record_cache_target_snapshot_gc_observation(
                            observation_session,
                            dagster_run_id=observation_run_id,
                            referenced_items=backlog.referenced_items,
                            referenced_headers=backlog.referenced_headers,
                            retention_days=observation_retention_days,
                            growth_min_interval_seconds=(
                                observation_growth_min_interval_seconds
                            ),
                        )
                    )

            return CacheTargetSnapshotGcDrainResult(
                acquired=True,
                skipped=False,
                batches=batches,
                deleted_items=deleted_items,
                deleted_headers=deleted_headers,
                compacted_materials=compacted_materials,
                remaining_items=backlog.remaining_items,
                remaining_headers=backlog.remaining_headers,
                total_items=backlog.total_items,
                total_headers=backlog.total_headers,
                unexpired_unreferenced_items=(
                    backlog.unexpired_unreferenced_items
                ),
                unexpired_unreferenced_headers=(
                    backlog.unexpired_unreferenced_headers
                ),
                referenced_items=backlog.referenced_items,
                referenced_headers=backlog.referenced_headers,
                snapshot_table_bytes=backlog.snapshot_table_bytes,
                snapshot_index_bytes=backlog.snapshot_index_bytes,
                snapshot_dead_tuples=backlog.snapshot_dead_tuples,
                snapshot_vacuum_lag_seconds=backlog.snapshot_vacuum_lag_seconds,
                observation_run_id=(
                    observation.dagster_run_id if observation is not None else None
                ),
                observed_at=(observation.observed_at if observation is not None else None),
                observation_referenced_items=(
                    observation.referenced_items if observation is not None else None
                ),
                observation_referenced_headers=(
                    observation.referenced_headers if observation is not None else None
                ),
                previous_observation_run_id=(
                    observation.previous_observation_run_id
                    if observation is not None
                    else None
                ),
                previous_observed_at=(
                    observation.previous_observed_at
                    if observation is not None
                    else None
                ),
                previous_referenced_items=(
                    observation.previous_referenced_items
                    if observation is not None
                    else None
                ),
                previous_referenced_headers=(
                    observation.previous_referenced_headers
                    if observation is not None
                    else None
                ),
                growth_baseline_observation_run_id=(
                    observation.growth_baseline_run_id
                    if observation is not None
                    else None
                ),
                growth_baseline_observed_at=(
                    observation.growth_baseline_observed_at
                    if observation is not None
                    else None
                ),
                growth_baseline_referenced_items=(
                    observation.growth_baseline_referenced_items
                    if observation is not None
                    else None
                ),
                growth_baseline_referenced_headers=(
                    observation.growth_baseline_referenced_headers
                    if observation is not None
                    else None
                ),
                observation_growth_baseline_eligible=(
                    observation.growth_baseline_eligible
                    if observation is not None
                    else None
                ),
                observation_growth_min_interval_seconds=(
                    observation.growth_min_interval_seconds
                    if observation is not None
                    else None
                ),
            )

    # ─── write (transaction 소유) ──────────────────────────────────────────

    async def _record_feature_operation_conflict(
        self, conflict: FeatureOperationInvariantConflict
    ) -> None:
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            await record_feature_operation_invariant_conflict(session, conflict)

    async def ensure_dagster_feature_operation(
        self,
        *,
        dagster_run_id: str,
        trigger_kind: str,
        selected_memberships: Sequence[ProviderDatasetOperationMembership],
        operation_key: str,
        engine_created_at: datetime,
        engine_started_at: datetime | None,
        observed_status: str,
    ) -> DagsterFeatureOperationMutation:
        """Dagster run root와 exact canonical member 전체를 ensure한다."""
        try:
            async with self._session_factory() as session, session.begin():
                await apply_transaction_limits(session)
                return await repo_ensure_dagster_feature_operation(
                    session,
                    dagster_run_id=dagster_run_id,
                    trigger_kind=trigger_kind,
                    selected_memberships=selected_memberships,
                    operation_key=operation_key,
                    engine_created_at=engine_created_at,
                    engine_started_at=engine_started_at,
                    observed_status=observed_status,
                )
        except FeatureOperationInvariantConflict as exc:
            await self._record_feature_operation_conflict(exc)
            raise

    async def finish_dagster_feature_membership(
        self,
        *,
        dagster_run_id: str,
        membership: ProviderDatasetOperationMembership,
        authoritative_snapshot_complete: bool = False,
        curation_input_member_count: int | None = None,
        curation_input_set_hash: str | None = None,
    ) -> DagsterFeatureOperationMutation:
        """wrapper가 성공한 exact canonical member 하나를 완료한다."""

        async def _finish(session: AsyncSession) -> DagsterFeatureOperationMutation:
            if authoritative_snapshot_complete:
                await session.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
            # 명시 RC 설정 뒤 repository가 tracking prefix를 행보다 먼저 확보한다.
            return await repo_finish_dagster_feature_membership(
                session,
                dagster_run_id=dagster_run_id,
                membership=membership,
                authoritative_snapshot_complete=authoritative_snapshot_complete,
                curation_input_member_count=curation_input_member_count,
                curation_input_set_hash=curation_input_set_hash,
            )

        try:
            if authoritative_snapshot_complete:
                # 434 WI-1: 권위 완료의 P EX→L은 다른 적재가 P EX를 쥔 동안 적재와 같은
                # 상한까지 기다린다. 이미 commit한 적재의 완료가 엔진의 짧은 상한(30초)에
                # 55P03으로 죽어 fetch·적재를 처음부터 다시 돌지 않게 한다. 그 대기가 끝나도
                # 적재처럼 예산 안에서 다시 연다(T-LOAD-LOCK-WAIT 3안). provider field shadow는
                # 적재 쓰기에만 건다 — 완료는 field를 쓰지 않는다.
                return await self._run_feature_load_write(_finish, shadow=False)
            async with self._session_factory() as session, session.begin():
                return await _finish(session)
        except FeatureOperationInvariantConflict as exc:
            await self._record_feature_operation_conflict(exc)
            raise

    async def append_dagster_feature_attempt_event(
        self,
        *,
        dagster_run_id: str,
        membership: ProviderDatasetOperationMembership,
        attempt_number: int,
        outcome: str,
        error: Mapping[str, Any] | None,
    ) -> ImportJobEvent:
        """step retry attempt를 lifecycle 변경 없이 append-only event로 남긴다."""
        try:
            async with self._session_factory() as session, session.begin():
                return await repo_append_dagster_feature_attempt_event(
                    session,
                    dagster_run_id=dagster_run_id,
                    membership=membership,
                    attempt_number=attempt_number,
                    outcome=outcome,
                    error=error,
                )
        except FeatureOperationInvariantConflict as exc:
            await self._record_feature_operation_conflict(exc)
            raise

    async def reconcile_dagster_feature_run(
        self,
        *,
        dagster_run_id: str,
        trigger_kind: str,
        terminal_status: str,
        selected_memberships: Sequence[ProviderDatasetOperationMembership],
        operation_key: str,
        engine_created_at: datetime,
        engine_started_at: datetime | None,
        engine_finished_at: datetime,
        error: Mapping[str, Any] | None,
    ) -> DagsterFeatureOperationMutation:
        """권위 있는 Dagster terminal을 root와 남은 active child에 반영한다."""
        try:
            async with self._session_factory() as session, session.begin():
                if terminal_status.strip().upper() == "SUCCESS":
                    await session.execute(
                        text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    )
                # isolation 문 다음이어야 한다 — 먼저 쿼리를 보내면 25001(ADR-112 결정 2).
                await apply_transaction_limits(session)
                return await repo_reconcile_dagster_feature_run(
                    session,
                    dagster_run_id=dagster_run_id,
                    trigger_kind=trigger_kind,
                    terminal_status=terminal_status,
                    selected_memberships=selected_memberships,
                    operation_key=operation_key,
                    engine_created_at=engine_created_at,
                    engine_started_at=engine_started_at,
                    engine_finished_at=engine_finished_at,
                    error=error,
                )
        except FeatureOperationInvariantConflict as exc:
            await self._record_feature_operation_conflict(exc)
            raise

    async def list_reconcilable_dagster_feature_runs(
        self,
        *,
        cursor: DagsterFeatureOperationCursor | None,
        page_size: int = 200,
    ) -> DagsterFeatureOperationPage:
        """DB→Dagster sweep용 active unmarked root page를 반환한다."""
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            return await repo_list_reconcilable_feature_runs(
                session, cursor=cursor, page_size=page_size
            )

    async def is_reconcilable_dagster_feature_run(self, *, dagster_run_id: str) -> bool:
        """run의 root가 아직 DB page 대상(active, 취소 marker·quarantine 없음)인가 — 짧은 읽기."""
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            return await repo_is_reconcilable_dagster_feature_run(
                session, dagster_run_id=dagster_run_id
            )

    async def abandon_dagster_feature_run(
        self,
        *,
        dagster_run_id: str,
        dagster_status: str | None,
        engine_finished_at: datetime | None,
        failure: Mapping[str, Any] | str,
        first_failed_at: datetime | None,
    ) -> FeatureOperationAbandonResult:
        """reconcile이 넘기지 못하는 run을 DB 상태에 맞게 닫는다(ADR-112 결정 4).

        운영자 수동 닫기는 ``failure="operator"``로 부른다(``ktmctl reconcile-abandon``).
        """
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            return await repo_abandon_dagster_feature_run(
                session,
                dagster_run_id=dagster_run_id,
                dagster_status=dagster_status,
                engine_finished_at=engine_finished_at,
                failure=failure,
                first_failed_at=first_failed_at,
            )

    async def record_feature_operation_reconcile_stalled(
        self,
        *,
        scope: str,
        dagster_run_id: str,
        dagster_status: str | None,
        first_failed_at: datetime,
        last_failure: Mapping[str, Any],
        alerted_at: datetime | None,
        action: str,
    ) -> None:
        """reconcile 멈춤을 ``feature_operation.reconcile_stalled`` 운영 로그로 남긴다(ADR-112)."""
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            await repo_record_reconcile_stalled(
                session,
                scope=scope,
                dagster_run_id=dagster_run_id,
                dagster_status=dagster_status,
                first_failed_at=first_failed_at,
                last_failure=last_failure,
                alerted_at=alerted_at,
                action=action,
            )

    async def list_feature_operation_memberships(
        self,
        *,
        operation_key: str,
    ) -> tuple[ProviderDatasetOperationMembership, ...]:
        """DB operation key의 현재 enabled canonical member를 읽는다."""
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            return await repo_list_feature_operation_memberships(
                session,
                operation_key=operation_key,
            )

    async def resolve_feature_operation_memberships(
        self,
        *,
        operation_key: str,
    ) -> tuple[ProviderDatasetOperationMembership, ...]:
        """schedule dispatch 전 enabled exact operation membership을 조회한다."""
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            return await repo_resolve_feature_operation_memberships(
                session,
                operation_key=operation_key,
            )

    async def list_operation_refresh_states(self) -> dict[str, dict[str, bool]]:
        """operation key → 자료 → 갱신 정책이 켜져 있는지."""
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            return await repo_list_operation_refresh_states(session)

    async def resolve_frozen_feature_operation_datasets(
        self,
        *,
        memberships: Sequence[ProviderDatasetOperationMembership],
        provider: str,
    ) -> dict[str, ProviderDatasetOperationMembership]:
        """현재 활성 목록을 재선택하지 않고 frozen ID의 dataset key만 읽는다."""
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            return await repo_resolve_frozen_feature_operation_datasets(
                session, memberships=memberships, provider=provider,
            )

    async def resolve_feature_operation_dataset_membership(
        self,
        *,
        operation_key: str,
        provider: str,
        dataset_key: str,
        sync_scope: str | None = None,
    ) -> ProviderDatasetOperationMembership:
        """provider callback의 runtime dataset을 exact canonical member로 바꾼다.

        dataset이 한 operation 아래 scope를 여러 개 갖는 경우는
        ``sync_scope``까지 주어야 exact 해석이 된다.
        """
        async with self._session_factory() as session, session.begin():
            await apply_transaction_limits(session)
            return await repo_resolve_operation_dataset_member(
                session,
                operation_key=operation_key,
                provider=provider,
                dataset_key=dataset_key,
                sync_scope=sync_scope,
            )

    async def load_feature_bundles(
        self,
        bundles: Iterable[FeatureBundle],
        *,
        curation_dataset: tuple[str, str] | None = None,
        geo: GeoLoadContext | None = None,
    ) -> FeatureLoadResult:
        """``FeatureBundle`` 다수를 한 transaction으로 적재 (commit/rollback).

        feature → source_record → source_link 순 idempotent upsert
        (``infra.load_bundles``). 하나라도 실패하면 전체 rollback. ``geo``는 지오코딩 스탬프·stale
        분기 입력이다(ADR-109) — None이면 geo 재해석이 없다(옛 동작).
        """
        materialized = list(bundles)

        async def _write(session: AsyncSession) -> FeatureLoadResult:
            result = await load_bundles(session, materialized, geo=geo)
            if curation_dataset is not None:
                provider, dataset_key = curation_dataset
                result = result.merge(
                    await capture_provider_curation_input(
                        session, provider=provider, dataset_key=dataset_key
                    )
                )
            return result

        return await self._run_feature_load_write(_write)

    async def load_theme_attach_bundles(
        self,
        bundles: Iterable[FeatureBundle],
        *,
        spec: ThemeAttachSpec,
        mode: ThemeAttachMode,
        geo: GeoLoadContext | None = None,
        allow_snapshot_loss: bool = False,
    ) -> tuple[FeatureLoadResult, ThemeAttachReport]:
        """MCST 한 dataset snapshot을 ADR-121 붙임 규칙으로 한 transaction에 적재한다.

        ``mode="dry_run"``은 판정 개수만 계산하고 현행 적재를 한다. ``"apply"``는
        :func:`~kortravelmap.infra.theme_attach_repo.load_theme_attach_bundles`의 경로다.
        curation seal 입력은 같은 transaction에서 잡는다(:meth:`load_feature_bundles`와 같다).
        apply가 빈·급감 snapshot으로 판정·link를 지우려 하면
        :class:`~kortravelmap.infra.theme_attach_repo.ThemeAttachLossGuardError`로 전부 되감는다 —
        ``allow_snapshot_loss``는 원천이 진짜로 비었을 때 운영자가 그 run 한 번만 켠다.
        """
        materialized = list(bundles)

        async def _write(session: AsyncSession) -> tuple[FeatureLoadResult, ThemeAttachReport]:
            loaded, report = await load_theme_attach_bundles(
                session,
                materialized,
                spec=spec,
                mode=mode,
                geo=geo,
                allow_snapshot_loss=allow_snapshot_loss,
            )
            loaded = loaded.merge(
                await capture_provider_curation_input(
                    session, provider=spec.provider, dataset_key=spec.dataset_key
                )
            )
            return loaded, report

        return await self._run_feature_load_write(_write)

    async def find_unchanged_active_source_entities(
        self,
        *,
        provider: str,
        dataset_key: str,
        source_entity_type: str,
        payload_hashes: Mapping[str, str],
        current_data_token: str | None = None,
    ) -> frozenset[str]:
        """이미 같은 payload로 적재돼 있고 primary feature가 active인 entity id (ADR-108).

        재개형 적재가 지오코딩 **전에** 묻는다. 여기 든 record는 다시 적재해도 관측 시각
        말고는 바뀌지 않으므로 변환을 건너뛰고
        :meth:`load_feature_bundles_reobserving`의 재관측으로 넘긴다. 읽기 전용이다.
        """
        async with self._session_factory() as session, session.begin():
            return await repo_find_unchanged_active_source_entities(
                session,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                payload_hashes=payload_hashes,
                current_data_token=current_data_token,
            )

    async def find_mois_authority_changes(
        self,
        *,
        source_db_path: str,
        service_slugs: Sequence[str],
        dataset_key: str = MOIS_DATASET_KEY_BULK,
    ) -> AuthorityChanges:
        """적재된 인허가 장소 가운데 기관 코드가 바뀐 것 — 읽기 전용."""
        rows = await asyncio.to_thread(
            lambda: list(read_license_row_keys(source_db_path, service_slugs))
        )
        async with self._session_factory() as session, session.begin():
            return await find_authority_changes(session, rows, dataset_key=dataset_key)

    async def find_active_primary_source_entities(
        self,
        *,
        provider: str,
        dataset_key: str,
        source_entity_type: str,
        source_entity_ids: Sequence[str],
    ) -> frozenset[str]:
        """entity 중 primary link가 active Feature를 가리키는 것 — 읽기 전용."""
        async with self._session_factory() as session, session.begin():
            return await find_active_primary_source_entities(
                session,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                source_entity_ids=source_entity_ids,
            )

    async def read_reusable_geo_columns(
        self,
        bundles: Sequence[FeatureBundle],
        *,
        current_data_token: str,
    ) -> dict[str, Mapping[str, Any]] | None:
        """payload·좌표·스탬프가 그대로인 행의 저장 주소 유도 열(ADR-116) — 읽기 전용.

        적재가 역지오코딩 **전에** 묻는다. 여기 든 행(``source_record_key``)은 적재해도 주소
        열이 쓰이지 않으므로, 호출자가 저장값을 역지오코더의 답으로 돌려줘 geo 왕복을 건너뛴다.
        fence를 잡지 않는 짧은 읽기 transaction이다(ADR-113 받기 단계·큐 결합 transaction 모두
        안전).

        최적화 조회라 DB 오류로 적재를 죽이지 않는다 — savepoint 안에서 읽고, 실패하면 savepoint만
        되감고 ``None``을 돌려준다(호출자는 전량 지오코딩한다). 큐 경로의 결합 client는
        ``join_transaction_mode="rollback_only"``라 오류가 ``session.begin()`` 밖으로 나가면
        executor의 root transaction까지 되감기므로, 오류는 이 블록 안에서 끝낸다.
        """
        async with self._session_factory() as session, session.begin():
            try:
                async with session.begin_nested():
                    return await repo_read_reusable_geo_columns(
                        session, bundles, current_data_token=current_data_token
                    )
            except SQLAlchemyError as exc:
                _LOG.warning("저장값 재사용 조회 실패 — 이 묶음은 전량 지오코딩: %r", exc)
                return None

    async def read_current_source_records(
        self,
        *,
        provider: str,
        dataset_key: str,
        batch_size: int = 1000,
    ) -> tuple[list[CurrentSourceRecord], int]:
        """dataset의 current 원본 전부(primary Feature가 active인 entity) — replay 읽기(T-GR-08).

        돌려주는 값은 ``(원본들, 읽어야 할 건수)``다. 건수는 첫 transaction에서 같은 술어(head 조인
        제외)로 센다 — 둘이 다르면 부분 replay라 호출자가 실패시킨다(#1333 리뷰 R1).

        ``provider_dataset_id`` 안 ``source_entity_key`` keyset으로 ``batch_size``건씩 읽되
        **적재 전에 끝까지 읽는다**. Dagster client는 연결 한 개(pool 1)이고 snapshot 적재는 한
        transaction이라, 적재 도중 다음 페이지를 읽으면 그 연결을 기다리며 멈춘다. 페이지마다
        짧은 읽기 transaction이다.
        """
        async with self._session_factory() as session, session.begin():
            provider_dataset_id = await resolve_active_provider_dataset_id(
                session, provider=normalize_provider_name(provider), dataset_key=dataset_key
            )
            expected = await repo_count_active_source_entities(
                session, provider_dataset_id=provider_dataset_id
            )
        return (
            await self._read_source_record_pages(
                provider_dataset_id, batch_size=batch_size, active_only=True
            ),
            expected,
        )

    async def read_all_current_source_records(
        self, *, provider: str, dataset_key: str, batch_size: int = 1000
    ) -> list[CurrentSourceRecord]:
        """내려간 장소까지 dataset의 current 원본 전부(읽기 전용).

        파일의 행을 저장된 장소와 대조할 때 쓴다(공영주차장). 읽는 방식은
        :meth:`read_current_source_records`와 같다.
        """
        async with self._session_factory() as session, session.begin():
            provider_dataset_id = await resolve_active_provider_dataset_id(
                session, provider=normalize_provider_name(provider), dataset_key=dataset_key
            )
        return await self._read_source_record_pages(
            provider_dataset_id, batch_size=batch_size, active_only=False
        )

    async def _read_source_record_pages(
        self, provider_dataset_id: int, *, batch_size: int, active_only: bool
    ) -> list[CurrentSourceRecord]:
        records: list[CurrentSourceRecord] = []
        after = ""
        while True:
            async with self._session_factory() as session, session.begin():
                page = await repo_read_current_source_records(
                    session,
                    provider_dataset_id=provider_dataset_id,
                    after_source_entity_key=after,
                    limit=batch_size,
                    active_only=active_only,
                )
            records.extend(page)
            if len(page) < batch_size:
                return records
            after = page[-1].source_entity_key

    async def read_detail_priority_scores(
        self, *, provider: str, dataset_key: str
    ) -> dict[str, int]:
        """dataset entity별 상세 백필 우선 점수(검색 인지도 + 큐레이션 포함, ADR-126, 읽기 전용).

        ``source_entity_id`` → 점수이고 0점 entity는 없다. 상세 op 계획
        (``plan_tourapi_detail_ops``)이 이 점수가 높은 장소의 상세를 먼저 받는다.
        """
        async with self._session_factory() as session, session.begin():
            provider_dataset_id = await resolve_active_provider_dataset_id(
                session, provider=normalize_provider_name(provider), dataset_key=dataset_key
            )
            return await repo_read_detail_priority_scores(
                session, provider_dataset_id=provider_dataset_id
            )

    async def find_venue_candidates(self, name: str) -> list[VenueCandidate]:
        """장소 이름 조각으로 좌표가 있는 공개 장소 Feature 후보를 읽는다(#1468 D, 읽기 전용).

        고르는 규칙은 :func:`kortravelmap.core.venue_match.match_venue`다 — 호출자가 지역과 함께
        적용한다. 이름마다 짧은 읽기 transaction 하나다.
        """
        async with self._session_factory() as session, session.begin():
            return await repo_find_venue_candidates(session, name=name)

    # -- geo 릴리스 재지오코딩 계획(ADR-109 결정 5, T-GR-04) -----------------------------------

    async def create_geo_release_plan(
        self, current: DatasetRef
    ) -> geo_release_repo.GeoReleasePlanOutcome:
        """관측한 geo 현재 데이터셋으로 계획을 만들거나 기존 계획을 돌려준다(한 transaction).

        Dagster 센서(T-GR-05)가 부른다. API ``POST /v1/ops/geo-releases/detect``는 같은
        :func:`~kortravelmap.infra.geo_release_repo.plan_geo_release`를 요청 session으로 부른다.
        """
        async with self._session_factory() as session, session.begin():
            return await geo_release_repo.plan_geo_release(session, current)

    async def get_geo_release_plan(
        self, plan_id: int
    ) -> geo_release_repo.GeoReleasePlan | None:
        """계획 1건과 항목(없으면 None). 읽기 전용."""
        async with self._session_factory() as session, session.begin():
            return await geo_release_repo.get_geo_release_plan(session, plan_id)

    async def geo_release_plan_coverage(
        self, plan: geo_release_repo.GeoReleasePlan
    ) -> GeoCoverage:
        """계획 토큰 기준 커버리지(분모는 그 계획의 비-skip 항목 dataset). 읽기 전용."""
        async with self._session_factory() as session, session.begin():
            return await geo_release_repo.plan_coverage(session, plan)

    async def mark_geo_release_item_requested(
        self, plan_id: int, position: int, *, attempt_seq: int, run_key: str
    ) -> bool:
        """센서가 RunRequest를 내기 직전 — 대기 항목을 ``requested``로(한 transaction)."""
        async with self._session_factory() as session, session.begin():
            return await geo_release_repo.mark_item_requested(
                session, plan_id, position, attempt_seq=attempt_seq, run_key=run_key
            )

    async def settle_geo_release_item(
        self,
        plan_id: int,
        position: int,
        *,
        state: Literal["done", "failed"],
        reason: geo_release_repo.ItemStateReason | None = None,
        dagster_run_id: str | None = None,
    ) -> bool:
        """``requested`` 항목을 run 결과로 끝낸다(한 transaction)."""
        async with self._session_factory() as session, session.begin():
            return await geo_release_repo.settle_item(
                session,
                plan_id,
                position,
                state=state,
                reason=reason,
                dagster_run_id=dagster_run_id,
            )

    async def requeue_geo_release_item(self, plan_id: int, position: int) -> int | None:
        """``requested`` 항목을 다음 ``attempt_seq``의 대기로(한 transaction)."""
        async with self._session_factory() as session, session.begin():
            return await geo_release_repo.requeue_item(session, plan_id, position)

    async def complete_geo_release_plan(
        self,
        plan_id: int,
        *,
        sigungu_resolver: SigunguByRadiusResolver | None,
    ) -> geo_release_repo.GeoReleaseCompletion:
        """끝난 계획의 완료 판정 — 잔여 1회 sweep, 또는 링크 재동기화 뒤 ``done``."""
        async with self._session_factory() as session, session.begin():
            return await geo_release_repo.complete_plan(
                session, plan_id, sigungu_resolver=sigungu_resolver
            )

    async def load_feature_bundles_reobserving(
        self,
        bundles: Iterable[FeatureBundle],
        *,
        provider: str,
        dataset_key: str,
        source_entity_type: str,
        reobserved_payload_hashes: Mapping[str, str],
        observed_at: datetime,
        geo: GeoLoadContext | None = None,
        withdrawn_source_entity_ids: Sequence[str] = (),
    ) -> FeatureLoadResult:
        """chunk 하나를 **한 transaction**으로 닫는다 — 미변경 재관측 + 변경분 적재 (ADR-108).

        재관측 대상이 확인 뒤에 바뀌었으면
        :class:`~kortravelmap.infra.feature_repo.ProviderEntityReobservationConflict`로
        chunk 전체를 되돌린다. 이 경계가 "반쯤 쓰인 chunk"를 만들지 않는 단위다 —
        commit된 chunk는 그 안의 행이 전부 있고, 되돌린 chunk는 하나도 없다.

        ``withdrawn_source_entity_ids``는 이 chunk에서 provider가 더는 Feature로 내지 않는 entity다
        (승격 제외 업태·앞 업종에 가려진 시설). 그 entity만이 primary인 Feature를 같은
        transaction에서 retired로 내린다
        (:func:`~kortravelmap.infra.feature_repo.retire_features_withdrawn_by_provider`) —
        그 수는 결과의 ``withdrawn_retired``다.
        """
        materialized = list(bundles)

        async def _write(session: AsyncSession) -> FeatureLoadResult:
            await repo_reobserve_unchanged_source_entities(
                session,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                payload_hashes=reobserved_payload_hashes,
                observed_at=observed_at,
                current_data_token=geo.effective_token() if geo is not None else None,
            )
            result = await load_bundles(session, materialized, geo=geo)
            if not withdrawn_source_entity_ids:
                return result
            retired = await retire_features_withdrawn_by_provider(
                session,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                source_entity_ids=withdrawn_source_entity_ids,
            )
            return result.merge(FeatureLoadResult(withdrawn_retired=retired))

        return await self._run_feature_load_write(_write)

    async def load_feature_bundle_batches(
        self,
        batches: AsyncIterable[Sequence[FeatureBundle]],
        *,
        curation_dataset: tuple[str, str] | None = None,
        geo: GeoLoadContext | None = None,
        membership_shrink_guard: SnapshotShrinkGuard | None = DEFAULT_SNAPSHOT_SHRINK_GUARD,
    ) -> FeatureLoadResult:
        """async batch stream을 **다 받은 뒤** 한 transaction으로 적재한다(ADR-113).

        stream(upstream fetch·변환·역지오코딩·검증)은 DB session 없이 끝까지 당겨 임시 파일에
        쌓는다(:class:`~kortravelmap.client._bundle_spool.BundleSpool`, 메모리는 batch 하나만큼).
        그 뒤 쓰기 transaction 하나를 열어 같은 batch를 같은 순서로 적재하고, ``curation_dataset``이
        있으면 같은 transaction 끝에서 seal을 읽는다. 전역 ``feature-curation-write`` fence는 쓰기
        단계에만 쥔다 — 종전에는 stream을 transaction 안에서 당겨 fetch·지오코딩 내내 쥐었다
        (2026-10-22 prod 2.5시간+). stream이 실패하면 transaction은 열리지 않고, 쓰기가 실패하면
        전부 rollback한다 — 어느 쪽이든 아무것도 commit되지 않는다.

        ``membership_shrink_guard``는 공식 명단(찾아가는 양조장)에서 빠진 항목을 숨기기 전의 급감
        가드다. 넘으면 :class:`~kortravelmap.core.snapshot_shrink.SnapshotShrinkRefused`로 적재째
        되감는다(``None``이면 보지 않는다).
        """

        drain_began = monotonic()
        with BundleSpool() as spool:
            async for batch in batches:
                spool.append(batch)
            drained = monotonic() - drain_began
            waited: float | None = None
            held_from: float | None = None
            outcome = "rollback"
            write_attempts = 0

            async def _write(session: AsyncSession) -> FeatureLoadResult:
                nonlocal held_from, waited, write_attempts
                write_attempts += 1
                result = FeatureLoadResult()
                if spool.batch_count:
                    # fence를 여기서 먼저 잡는다(같은 transaction의 다음 획득은 재진입) — 대기와
                    # 보유를 따로 재기 위해서다. 잠금 순서(ADR-111 §2)는 같다: 이 transaction이
                    # 잡는 첫 전역 잠금이 이것이다. 대기는 받기 끝부터 재므로 다시 연 시도의
                    # 앞선 대기·backoff까지 든다(T-LOAD-LOCK-WAIT 3안).
                    await lock_feature_curation_write(session)
                    held_from = monotonic()
                    waited = held_from - drained - drain_began
                # spool 되살리기(unpickle)도 fence 아래지만 upsert에 비해 무시할 만하다. 받기
                # 루프를 이 transaction 안으로 다시 들이지 말 것(ADR-113). 다시 연 시도는 spool을
                # 처음부터 다시 읽는다 — 받기(fetch·역지오코딩)는 되풀이하지 않는다.
                brewery_ids: set[str] = set()
                for spooled in spool.batches():
                    result = result.merge(await load_bundles(session, spooled, geo=geo))
                    if curation_dataset == ("python-datagokr-api", "datagokr_visiting_breweries"):
                        from kortravelmap.infra.travel_collections import seed_travel_items

                        await seed_travel_items(session, spooled)
                        brewery_ids.update(
                            b.source_record.source_entity_id
                            for b in spooled
                            if b.source_record.dataset_key == curation_dataset[1]
                        )
                if brewery_ids:
                    from kortravelmap.infra.travel_collections import reconcile_brewery_memberships

                    await reconcile_brewery_memberships(
                        session, brewery_ids, shrink_guard=membership_shrink_guard
                    )
                if curation_dataset is not None:
                    provider, dataset_key = curation_dataset
                    result = result.merge(
                        await capture_provider_curation_input(
                            session, provider=provider, dataset_key=dataset_key
                        )
                    )
                return result

            try:
                result = await self._run_feature_load_write(_write)
                outcome = "commit"
            finally:
                _LOG.info(
                    "스트리밍 snapshot 적재 %s: 받기 %.1f초, fence 대기 %s초, fence 보유 %s초, "
                    "쓰기 시도 %d (batch %d · bundle %d · spool %d bytes)",
                    outcome,
                    drained,
                    "-" if waited is None else f"{waited:.1f}",
                    "-" if held_from is None else f"{monotonic() - held_from:.1f}",
                    write_attempts,
                    spool.batch_count,
                    spool.bundle_count,
                    spool.byte_count,
                )
            return result

    async def load_authoritative_feature_snapshot(
        self,
        bundles: Iterable[FeatureBundle],
        *,
        provider: str,
        dataset_key: str,
        source_entity_type: str,
        retired_source_entity_ids: set[str] | None = None,
        retire_geometryless_areas: bool = False,
        retire_absent_from_snapshot: bool = False,
        retained_source_entity_ids: Collection[str] = (),
        geo: GeoLoadContext | None = None,
        absent_retire_guard: SnapshotShrinkGuard | None = None,
        retire_placeless_events_superseded: bool = False,
    ) -> tuple[FeatureLoadResult, int]:
        """적재·provider lifecycle·curation seal을 한 causal transaction으로 닫는다.

        ``retire_placeless_events_superseded``(KHA 행사)는 장소가 채워져 새 Feature가 된 행사의
        장소 없는 옛 격리 Feature를 같은 transaction에서 은퇴시키고 결과의 ``superseded_retired``로
        센다(:func:`~kortravelmap.infra.feature_repo.retire_placeless_events_superseded_by_venue`).

        ``retained_source_entity_ids``는 snapshot에 있었지만 이번에 싣지 못한(주소 검증 drop)
        entity다 — ``retire_absent_from_snapshot``·``retire_placeless_events_superseded``에서 부재로
        보지 않는다(drop → 은퇴 → 다음 run
        재활성 flap을 막는다).

        ``absent_retire_guard``(``retire_absent_from_snapshot``에서만)는 부재 은퇴가 직전 집합
        (은퇴 수 + snapshot·유지 entity 수)보다 크게 줄이면
        :class:`~kortravelmap.core.snapshot_shrink.SnapshotShrinkRefused`를 던져 이 transaction
        전체(적재 포함)를 되감는다 — 잘린 원천 목록이 대량 은퇴로 이어지지 않게(ADR-130 결정 3).
        """

        if (
            (retired_source_entity_ids is not None and retire_geometryless_areas)
            or (retired_source_entity_ids is not None and retire_absent_from_snapshot)
            or (retire_geometryless_areas and retire_absent_from_snapshot)
        ):
            raise ValueError("retirement mode는 하나만 선택해야 합니다")
        if absent_retire_guard is not None and not retire_absent_from_snapshot:
            raise ValueError("absent_retire_guard는 retire_absent_from_snapshot에서만 쓴다")
        materialized: Sequence[FeatureBundle] = list(bundles)

        async def _write(session: AsyncSession) -> tuple[FeatureLoadResult, int]:
            result = await load_bundles(session, materialized, geo=geo)
            retired = 0
            if retired_source_entity_ids is not None:
                retired = await retire_features_by_source_entity_ids(
                    session,
                    provider=provider,
                    dataset_key=dataset_key,
                    source_entity_type=source_entity_type,
                    source_entity_ids=retired_source_entity_ids,
                )
            elif retire_absent_from_snapshot:
                present = {
                    bundle.source_record.source_entity_id for bundle in materialized
                } | set(retained_source_entity_ids)
                retired = await retire_features_absent_from_snapshot(
                    session,
                    provider=provider,
                    dataset_key=dataset_key,
                    source_entity_type=source_entity_type,
                    snapshot_source_entity_ids=present,
                )
                if absent_retire_guard is not None:
                    # 예외가 이 블록을 빠져나가면 적재까지 함께 되감긴다(아무것도 쓰지 않는다).
                    absent_retire_guard.check(
                        previous=retired + len(present), current=len(present)
                    )
            elif retire_geometryless_areas:
                retired = await retire_geometryless_area_features_by_source(
                    session,
                    provider=provider,
                    dataset_key=dataset_key,
                    source_entity_type=source_entity_type,
                )
            # 빈 snapshot은 원천 장애일 수 있다 — 아무것도 은퇴시키지 않는다. 주소 검증으로 이번에
            # 싣지 못한 entity(``retained_source_entity_ids``)도 snapshot에 있던 것이다(flap 방지).
            if retire_placeless_events_superseded and materialized:
                placeless_retired = await retire_placeless_events_superseded_by_venue(
                    session,
                    provider=provider,
                    dataset_key=dataset_key,
                    source_entity_type=source_entity_type,
                    snapshot_source_entity_ids={
                        bundle.source_record.source_entity_id for bundle in materialized
                    } | set(retained_source_entity_ids),
                )
                result = result.merge(FeatureLoadResult(superseded_retired=placeless_retired))
            # seal은 이 transaction의 마지막 쓰기 뒤에 잡는다 — 은퇴까지 반영한 최종 상태다.
            result = result.merge(
                await capture_provider_curation_input(
                    session, provider=provider, dataset_key=dataset_key
                )
            )
            return result, retired

        return await self._run_feature_load_write(_write)

    async def load_authoritative_notice_snapshot(
        self,
        *,
        bundles: Sequence[FeatureBundle],
        provider: str,
        dataset_key: str,
        source_entity_type: str,
        active_lineage_keys: Collection[str],
        observed_at: datetime,
    ) -> NoticeFeatureLoadResult:
        """full notice snapshot 적재와 lifecycle 반영을 한 transaction으로 수행."""
        async def _write(session: AsyncSession) -> NoticeFeatureLoadResult:
            result = await repo_load_authoritative_notice_snapshot(
                session,
                bundles=bundles,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                active_lineage_keys=active_lineage_keys,
                observed_at=observed_at,
            )
            seal = await capture_provider_curation_input(
                session, provider=provider, dataset_key=dataset_key
            )
            return NoticeFeatureLoadResult(
                load=result.load.merge(seal), reconcile=result.reconcile
            )

        return await self._run_feature_load_write(_write)

    async def load_notice_event_bundles(
        self,
        *,
        bundles: Sequence[FeatureBundle],
        provider: str,
        dataset_key: str,
        source_entity_type: str,
        lineage_events: Mapping[str, tuple[bool, datetime, datetime | None]],
        observed_at: datetime,
    ) -> NoticeFeatureLoadResult:
        """event notice 적재와 member lifecycle 반영을 한 transaction으로 수행."""
        async def _write(session: AsyncSession) -> NoticeFeatureLoadResult:
            result = await repo_load_notice_event_bundles(
                session,
                bundles=bundles,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                lineage_events=lineage_events,
                observed_at=observed_at,
            )
            seal = await capture_provider_curation_input(
                session, provider=provider, dataset_key=dataset_key
            )
            return NoticeFeatureLoadResult(
                load=result.load.merge(seal), reconcile=result.reconcile
            )

        return await self._run_feature_load_write(_write)

    async def retire_features_by_source(
        self,
        *,
        provider: str,
        dataset_key: str,
        source_entity_type: str,
        source_entity_ids: set[str],
    ) -> int:
        """명시 철회/폐기된 source entity의 대응 feature를 retired 전이.

        provider가 ``reject``/``tombstone``/폐업으로 통지한 ``source_entity_id``
        집합에 속하는 primary-source feature를 lifecycle ``retired``와 publication
        ``suppressed``로 전이한다
        (``infra.retire_features_by_source_entity_ids``, ADR-017 — place 무기한
        유지, ADR-050 #4). 빈 집합이면 no-op(0). 한 transaction.
        D-12: 전환된 feature는 batch/단건 read의 ``found``에 status와 함께 남는다.
        """
        async def _write(session: AsyncSession) -> int:
            return await retire_features_by_source_entity_ids(
                session,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                source_entity_ids=source_entity_ids,
            )

        return await self._run_feature_load_write(_write)

    async def retire_geometryless_area_features_by_source(
        self,
        *,
        provider: str,
        dataset_key: str,
        source_entity_type: str,
    ) -> int:
        """경계 geometry 없이 적재된 provider ``area`` feature를 retired 전이.

        기존 변환 정책 보정용 메서드다. ``provider``/``dataset_key``/
        ``source_entity_type``으로 primary source를 한정하고, 실제 feature 조건은
        ``kind='area'`` + ``feature.feature_areas`` 행 부재로 제한한다
        (ADR-086 이후 geometry 정본은 area subtype이고 core ``geom``은 없다).
        한 transaction.
        """
        async def _write(session: AsyncSession) -> int:
            return await retire_geometryless_area_features_by_source(
                session,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
            )

        return await self._run_feature_load_write(_write)

    async def reconcile_notice_features(
        self,
        *,
        provider: str,
        dataset_key: str,
        source_entity_type: str,
        active_lineage_keys: Collection[str] | None = None,
        closed_at: datetime | None = None,
    ) -> NoticeReconcileResult:
        """notice 중복/소멸 정리 — 적재 직후 호출(#632).

        같은 계보의 중복 feature를 soft-delete하고(latest 1개 유지), 현재 feed에
        없는 계보의 latest에 ``valid_end_time``을 채운다.
        ``infra.feature_repo.supersede_stale_notice_features`` 위임. 한 transaction.
        """
        async with self._session_factory() as session, session.begin():
            return await supersede_stale_notice_features(
                session,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
                active_lineage_keys=active_lineage_keys,
                closed_at=closed_at,
            )

    async def get_notice_snapshot_watermark(
        self,
        *,
        provider: str,
        dataset_key: str,
        source_entity_type: str,
    ) -> datetime | None:
        """authoritative notice scope에 실제 반영된 최근 watermark를 조회한다."""
        async with self._session_factory() as session:
            return await repo_get_notice_snapshot_watermark(
                session,
                provider=provider,
                dataset_key=dataset_key,
                source_entity_type=source_entity_type,
            )

    async def purge_expired_notices(self, *, retention: str = "1 year") -> int:
        """보존 기간이 지난 notice를 soft-delete (§9 보관 정책, #632).

        ``infra.feature_repo.purge_expired_notices`` 위임. 한 transaction.
        """
        async with self._session_factory() as session, session.begin():
            return await repo_purge_expired_notices(session, retention=retention)

    async def close_stale_address_validation_findings(
        self,
        *,
        provider: str,
        dataset_key: str,
        run_id: str,
        receipt: IntegrityObservationReceipt,
    ) -> int:
        """불변 observation generation을 authoritative finalize한다. 한 transaction."""

        async with self._session_factory() as session, session.begin():
            provider_dataset_id = await resolve_active_provider_dataset_id(
                session, provider=provider, dataset_key=dataset_key
            )
            return await close_stale_integrity_findings(
                session,
                provider_dataset_id=provider_dataset_id,
                run_id=run_id,
                receipt=receipt,
            )

    @property
    def engine(self) -> AsyncEngine:
        """이 client의 ``AsyncEngine``(호출자 소유). 보존 정비처럼 짧은 transaction을 여러 번
        나눠 여는 공용 도우미(kor-travel-common ``ops.purge``)에 넘긴다."""
        return self._engine

    async def purge_resolved_integrity_findings(self, *, retention: str = "90 days") -> int:
        """보존 기간이 지난 ``resolved`` finding을 삭제한다 (T-VN-H32). 한 transaction.

        ``acknowledged``는 지우지 않는다. ``purge_expired_notices``와 같은 retention 패턴이다.
        """
        async with self._session_factory() as session, session.begin():
            return await purge_resolved_integrity_findings(session, retention=retention)

    async def purge_ops_records(
        self, purge: Callable[[AsyncEngine], Awaitable[Mapping[str, Any]]]
    ) -> Mapping[str, Any]:
        """운영 저장 레코드 보존 삭제를 이 client의 engine으로 돌린다(공용 운영 콘솔 §11).

        삭제기는 호출자(Dagster 정비 job)가 준다 — common ``purge_older_than``(짧은 transaction
        배치)은 API·Dagster 패키지의 의존이라 이 core 패키지가 import하지 않는다.
        """
        return await purge(self._engine)

    async def read_base_reprojection_backlog(self) -> BaseReprojectionBacklog:
        """대표 원천이 바뀐 Feature의 재투영 대기열 상태(ADR-133). 읽기 전용."""
        async with self._session_factory() as session, session.begin():
            return await read_base_reprojection_backlog(session)

    async def list_admin_feature_code_checks(
        self, *, days: int, limit: int
    ) -> list[AdminFeatureCodeCheck]:
        """좌표와 법정동코드를 견줄 관리자 수정 Feature. 읽기 전용."""
        async with self._session_factory() as session, session.begin():
            return await list_admin_feature_code_checks(session, days=days, limit=limit)

    async def record_admin_feature_code_check(
        self, check: AdminFeatureCodeCheck, *, geo_legal_dong_code: str
    ) -> bool:
        """견준 결과를 점검 목록에 올리거나 닫는다. 새로 올렸으면 True."""
        async with self._session_factory() as session, session.begin():
            return await record_admin_feature_code_check(
                session, check, geo_legal_dong_code=geo_legal_dong_code
            )

    async def refresh_search_prominence(self) -> SearchProminenceRefreshResult:
        """공개 place 전부의 검색 인지도(0~9)를 다시 계산해 바뀐 행만 쓴다. 한 transaction.

        ``feature.feature_search_prominence``만 쓴다(Feature 표는 읽기만). maintenance job
        ``consistency_dedup_refresh``가 dedup 후보 갱신 뒤에 부른다(2026-11-11 P6).
        """
        async with self._session_factory() as session, session.begin():
            return await refresh_search_prominence(session)

    async def list_wikipedia_scope_places(self) -> list[WikipediaScopePlace]:
        """위키백과 보조 안내 대상 장소 전부와 저장된 판정(ADR-131). 읽기 전용."""
        async with self._session_factory() as session, session.begin():
            return await list_wikipedia_scope_places(session)

    async def record_wikipedia_match(self, write: WikipediaMatchWrite) -> RecordOutcome:
        """위키백과 판정 한 건을 짧은 transaction 하나로 기록한다(ADR-131 — 차단 목록·두 번 관측·
        한 문서 = 한 장소)."""
        async with self._session_factory() as session, session.begin():
            return await record_wikipedia_match(session, write)

    async def list_wikipedia_matched_articles(self) -> list[WikipediaMatchedArticle]:
        """신선도 확인 대상 — ``matched`` 판정 행 전부(ADR-131 §5). 읽기 전용."""
        async with self._session_factory() as session, session.begin():
            return await list_wikipedia_matched_articles(session)

    async def apply_wikipedia_freshness(self, update: WikipediaFreshnessUpdate) -> bool:
        """매칭된 문서 하나의 신선도 확인 결과를 짧은 transaction 하나로 기록한다 → 바꿨는가."""
        async with self._session_factory() as session, session.begin():
            return await apply_wikipedia_freshness(session, update)

    async def prune_wikipedia_matches(self) -> int:
        """대상에서 빠진 장소의 위키백과 판정 행을 지운다 → 지운 수."""
        async with self._session_factory() as session, session.begin():
            return await prune_wikipedia_matches(session)

    async def purge_wikipedia_matches(self) -> int:
        """kill switch — 위키백과 판정·요약 행을 전부 지운다 → 지운 수."""
        async with self._session_factory() as session, session.begin():
            return await purge_wikipedia_matches(session)
    async def refresh_place_gallery_images(
        self, photos: Sequence[GalleryPhoto], *, allow_shrink: bool = False
    ) -> PlaceGalleryRefreshResult:
        """관광사진 갤러리 목록 전량으로 place 매칭을 다시 해 표를 통째로 바꾼다. 한 transaction.

        ``feature.place_gallery_images``만 쓴다(Feature 표·원천 소유 ``visitor_info``는 읽기만,
        ADR-130). 목록이 완전할 때만 부른다 — 불완전한 목록으로 부르면 빠진 사진이 지워진다.
        새 행이 지금 표보다 크게 줄면 :class:`~kortravelmap.core.snapshot_shrink.
        SnapshotShrinkRefused`로 되감는다. ``allow_shrink``는 운영자가 원천 감소를 확인한
        run만 쓴다.
        """
        async with self._session_factory() as session, session.begin():
            return await refresh_place_gallery_images(
                session,
                photos,
                shrink_guard=None if allow_shrink else DEFAULT_SNAPSHOT_SHRINK_GUARD,
            )

    async def refresh_place_supplements(
        self,
        dataset_key: str,
        items: Sequence[SupplementItem],
        *,
        complete: bool = True,
        allow_shrink: bool = False,
    ) -> SupplementRefreshResult:
        """보조 자료 하나의 목록 전량으로 장소와 다시 맞춰 그 자료의 행을 통째로 바꾼다.

        ``feature.place_supplements``만 쓴다. 목록을 다 받지 못했으면 ``complete=False``로 부른다 —
        받은 행만 바꾼다. 직전보다 크게 줄면
        :class:`~kortravelmap.core.snapshot_shrink.SnapshotShrinkRefused`로 되감는다.
        """
        async with self._session_factory() as session, session.begin():
            return await refresh_place_supplements(
                session,
                dataset_key,
                items,
                complete=complete,
                shrink_guard=None if allow_shrink else DEFAULT_SNAPSHOT_SHRINK_GUARD,
            )

    async def purge_place_supplements(self, dataset_key: str) -> int:
        """보조 자료 하나의 행을 모두 지운다 → 지운 수."""
        async with self._session_factory() as session, session.begin():
            return await purge_place_supplements(session, dataset_key)

    async def read_supplement_payloads(self, dataset_key: str) -> dict[str, dict[str, Any]]:
        """저장한 보조 자료의 공개 내용 — 바뀐 곳의 상세만 다시 받으려고 읽는다."""
        async with self._session_factory() as session:
            return await read_supplement_payloads(session, dataset_key)

    async def tourapi_content_ids(self) -> frozenset[str]:
        """공개 장소가 있는 TourAPI ``contentid``."""
        async with self._session_factory() as session:
            return await tourapi_content_ids(session)

    async def load_enrichment_links(
        self, enrichments: Iterable[tuple[SourceRecord, SourceLink]]
    ) -> EnrichmentLoadResult:
        """2차 enrichment(``SourceRecord`` + ``SourceLink``)를 한 transaction으로 적재.

        각 쌍의 ``source_record`` → ``source_link``(enrichment role) 순 idempotent upsert
        (``infra.load_source_record_links``). **새 Feature는 만들지 않으며**,
        ``source_link.feature_id``가 가리키는 1차 feature가 이미 적재돼 있어야 한다(FK). 하나라도
        실패하면 전체 rollback. (TourAPI 축제를 표준데이터 축제에 이름으로 잇던 호출자는
        2026-11-10 축제 원천 전환으로 사라졌다.)
        """
        pairs = list(enrichments)

        async def _write(session: AsyncSession) -> EnrichmentLoadResult:
            return await load_source_record_links(session, pairs)

        return await self._run_feature_load_write(_write)

    async def list_pending_enrichment_reviews(self, *, limit: int = 100) -> list[dict[str, object]]:
        """검토 대기(``status='pending'``) 축제 enrichment 후보 list (name_score 내림차순).

        admin UI/디버깅용 raw row(점수 float 변환). DTO 매핑은 상위 책임.
        """
        async with self._session_factory() as session:
            return await repo_pending_enrichment_reviews(session, limit=limit)

    async def resolve_enrichment_review(
        self,
        review_id: str,
        decision: str,
        *,
        reviewed_by: str | None = None,
        reason: str | None = None,
    ) -> EnrichmentDecisionResult:
        """축제 enrichment 검토 행에 운영자 결정을 한 transaction으로 반영한다(T-RV-52c).

        ``decision='accepted'``이면 보관된 ``SourceRecord``를 복원해 ENRICHMENT link과
        함께 적재한다. reject/ignore는 상태만 갱신. 이미 검토된 행은 ``changed=False``.
        """
        async with self._session_factory() as session, session.begin():
            return await repo_decide_enrichment_review(
                session,
                review_id,
                decision,
                reviewed_by=reviewed_by,
                reason=reason,
            )

    async def load_mois_license_features_bulk(
        self,
        records: Iterable[MoisLicensePlaceRecord],
        *,
        fetched_at: datetime,
        dataset_key: str = MOIS_DATASET_KEY_BULK,
        reverse_geocoder: ReverseGeocoder | None = None,
        address_resolver: AddressResolver | None = None,
    ) -> FeatureLoadResult:
        """MOIS 인허가 ``PlaceRecord`` 묶음을 변환 → 적재 (한 transaction).

        PROMOTED 슬러그 / 영업중 record만 ``providers.mois``로 bundle화한 뒤
        idempotent upsert (``kortravelmap.mois.load_mois_license_features_bulk``).
        EXCLUDED/미매핑/비영업 record는 변환 단계에서 skip. 하나라도 실패하면
        전체 rollback. snapshot delete는 ``sync_mois_license_features_bulk``,
        advisory lock은 후속 PR (Sprint 4a §9).
        """
        async with self._session_factory() as session, session.begin():
            return await load_mois_license_features_bulk(
                session,
                records,
                fetched_at=fetched_at,
                dataset_key=dataset_key,
                reverse_geocoder=reverse_geocoder,
                address_resolver=address_resolver,
            )

    async def sync_mois_license_features_bulk(
        self,
        records: Iterable[MoisLicensePlaceRecord],
        *,
        fetched_at: datetime,
        dataset_key: str = MOIS_DATASET_KEY_BULK,
        reverse_geocoder: ReverseGeocoder | None = None,
        address_resolver: AddressResolver | None = None,
        batch_size: int = MOIS_DEFAULT_BATCH_SIZE,
    ) -> MoisBulkSyncResult:
        """MOIS 인허가 전체 snapshot 적재 + 부재 feature retirement (한 transaction).

        ``records``는 **이번 전체 snapshot**(영업중 PROMOTED record)이어야 한다 —
        ``batch_size``개씩 streaming 변환·upsert(메모리 바운드) → snapshot에 없는
        기존 feature를 lifecycle ``retired``와 publication ``suppressed``로
        전이(ADR-017)까지 한 단위 of work로 수행한다. 하나라도 실패하면 전체 rollback.
        ``records``로 mois source DB의 ``iter_open_place_records(...)``를 그대로 넘기면
        Step A가 완성된다.
        """
        async with self._session_factory() as session, session.begin():
            return await sync_mois_license_features_bulk(
                session,
                records,
                fetched_at=fetched_at,
                dataset_key=dataset_key,
                reverse_geocoder=reverse_geocoder,
                address_resolver=address_resolver,
                batch_size=batch_size,
            )

    async def run_mois_license_bulk_job(
        self,
        records: Iterable[MoisLicensePlaceRecord],
        *,
        fetched_at: datetime,
        dataset_key: str = MOIS_DATASET_KEY_BULK,
        reverse_geocoder: ReverseGeocoder | None = None,
        address_resolver: AddressResolver | None = None,
        source_checksum: str | None = None,
        batch_size: int = MOIS_DEFAULT_BATCH_SIZE,
    ) -> MoisBulkJobResult:
        """MOIS Step A bulk 적재를 advisory lock + import_jobs 추적으로 실행.

        단일 워커 직렬화(``try_xact_advisory_lock``)로 다른 워커가 적재 중이면
        ``acquired=False``로 skip한다. 획득 시 ``import_jobs`` 작업을 running으로
        시작 → ``batch_size`` streaming 변환·upsert·snapshot prune → done/failed
        종료. 한 transaction — 실패 시 데이터와 작업 기록이 함께 rollback된다
        (원자성 우선; 영속 failed 기록이 필요하면 후속 lifespan 복구가 stale
        running을 정리, ADR-011). ``records``로 mois source DB의
        ``iter_open_place_records(...)``를 그대로 넘기면 Step A가 완성된다.
        """
        async with self._session_factory() as session, session.begin():
            return await run_mois_license_bulk_job(
                session,
                records,
                fetched_at=fetched_at,
                dataset_key=dataset_key,
                reverse_geocoder=reverse_geocoder,
                address_resolver=address_resolver,
                source_checksum=source_checksum,
                batch_size=batch_size,
            )

    async def run_mois_license_incremental_job(
        self,
        records: Iterable[MoisLicensePlaceRecord],
        *,
        fetched_at: datetime,
        new_cursor: dict[str, Any],
        dataset_key: str = MOIS_DATASET_KEY_HISTORY,
        sync_scope: str = DATASET_WIDE_SYNC_SCOPE,
        reverse_geocoder: ReverseGeocoder | None = None,
        address_resolver: AddressResolver | None = None,
        source_checksum: str | None = None,
        batch_size: int = MOIS_DEFAULT_BATCH_SIZE,
    ) -> MoisIncrementalJobResult:
        """MOIS Step B 증분 적재를 advisory lock + import_jobs + cursor 전진으로 실행.

        ``records``는 "지난 cursor 이후 변경된" record만(호출자/provider가 필터링).
        전체 snapshot이 아니므로 snapshot retirement(prune)를 하지 않는다. 성공 시
        ``provider_sync_state``의 cursor를 ``new_cursor``로 전진시킨다. 단일 워커
        직렬화(``acquired=False``면 skip). 한 transaction — 실패 시 데이터·cursor·
        작업 기록이 함께 rollback된다.
        """
        async with self._session_factory() as session, session.begin():
            return await run_mois_license_incremental_job(
                session,
                records,
                fetched_at=fetched_at,
                new_cursor=new_cursor,
                dataset_key=dataset_key,
                sync_scope=sync_scope,
                reverse_geocoder=reverse_geocoder,
                address_resolver=address_resolver,
                source_checksum=source_checksum,
                batch_size=batch_size,
            )

    async def run_mois_license_closed_job(
        self,
        records: Iterable[MoisLicensePlaceRecord],
        *,
        new_cursor: dict[str, Any],
        target_dataset_key: str = MOIS_DATASET_KEY_BULK,
        sync_scope: str = DATASET_WIDE_SYNC_SCOPE,
        source_checksum: str | None = None,
    ) -> MoisClosedJobResult:
        """MOIS Step C 폐업/취소 — 대응 feature를 retired 전이(ADR-017).

        ``records``는 provider가 closed/cancelled로 통지한 인허가. 각 record의
        ``source_entity_id``로 ``target_dataset_key``(보통 bulk)의 feature를
        lifecycle ``retired``와 publication ``suppressed``로 전이하고, closed dataset
        cursor를 ``new_cursor``로 전진시킨다. advisory lock 단일 워커 직렬화
        (``acquired=False``면 skip). 한 transaction.
        """
        async with self._session_factory() as session, session.begin():
            return await run_mois_license_closed_job(
                session,
                records,
                new_cursor=new_cursor,
                target_dataset_key=target_dataset_key,
                sync_scope=sync_scope,
                source_checksum=source_checksum,
            )

    async def run_offline_upload_load_job(
        self,
        upload_id: str,
        *,
        store: OfflineUploadObjectStore,
        dagster_run_id: str | None = None,
        address_resolver: AddressResolver | None = None,
        reverse_geocoder: ReverseGeocoder | None = None,
    ) -> OfflineUploadLoadResult:
        """오프라인 업로드 파일을 ``FeatureBundle``로 파싱해 적재한다.

        ``ops.offline_uploads`` 메타데이터의 ``storage_key``를 store에서 읽고,
        checksum/size 검증 후 JSON/JSONL ``FeatureBundle``을 적재한다. 진행 상태는
        ``ops.import_jobs``와 ``ops.offline_uploads``에 기록된다.
        """
        async with self._session_factory() as session, session.begin():
            return await repo_run_offline_upload_load_job(
                session,
                upload_id,
                store=store,
                dagster_run_id=dagster_run_id,
                address_resolver=address_resolver,
                reverse_geocoder=reverse_geocoder,
            )

    async def run_offline_upload_validation_job(
        self,
        upload_id: str,
        *,
        store: OfflineUploadObjectStore,
        column_mapping: OfflineUploadColumnMapping | Mapping[str, object],
        sample_size: int = 1000,
        operator: str | None = None,
        address_resolver: AddressResolver | None = None,
        reverse_geocoder: ReverseGeocoder | None = None,
    ) -> OfflineUploadValidationResult:
        """CSV/TSV 오프라인 업로드를 load 전에 검증하고 mapping payload를 저장한다."""
        async with self._session_factory() as session, session.begin():
            return await repo_run_offline_upload_validation_job(
                session,
                upload_id,
                store=store,
                column_mapping=column_mapping,
                sample_size=sample_size,
                operator=operator,
                address_resolver=address_resolver,
                reverse_geocoder=reverse_geocoder,
            )

    async def find_place_phone_candidates(
        self,
        *,
        provider: str = MOIS_PROVIDER_NAME,
        dataset_key: str = MOIS_DATASET_KEY_BULK,
        limit: int = 100,
    ) -> list[PhoneEnrichmentCandidate]:
        """전화번호 없는 place feature 후보 (phone enrichment 대상, 읽기 전용).

        외부 phone lookup(kakao/naver/google)은 호출자(백그라운드 워커) 책임(ADR-006).
        """
        async with self._session_factory() as session:
            return await find_place_phone_candidates(
                session, provider=provider, dataset_key=dataset_key, limit=limit
            )

    async def enrich_place_phone(
        self,
        *,
        feature_id: str,
        phone: str,
        enrichment_provider: str,
        source_entity_id: str,
        fetched_at: datetime,
    ) -> PhoneEnrichmentResult:
        """외부 lookup 전화번호를 feature에 보강 (detail.phones + enrichment 이력).

        정규화·dedup·max3 적용 후 ``detail.phones`` 갱신 + ``source_links(role=
        'enrichment')`` 적재. 무효/중복/초과 시 ``applied=False``. 한 transaction.
        """
        async with self._session_factory() as session, session.begin():
            return await apply_place_phone_enrichment(
                session,
                feature_id=feature_id,
                phone=phone,
                enrichment_provider=enrichment_provider,
                source_entity_id=source_entity_id,
                fetched_at=fetched_at,
            )

    async def enqueue_feature_update_request(
        self,
        *,
        scope: Mapping[str, Any],
        dataset_memberships: Sequence[ImportJobDatasetTarget] | None = None,
        update_policy: Mapping[str, Any] | None = None,
        run_mode: str = "queued",
        priority: int = 50,
        operator: str | None = None,
        reason: str | None = None,
        sigungu_resolver: SigunguByRadiusResolver | None = None,
    ) -> FeatureUpdateRequest:
        """Feature update request와 연결 import job을 한 transaction에 생성한다."""
        async with self._session_factory() as session, session.begin():
            return await repo_enqueue_feature_update_request(
                session,
                scope=scope,
                dataset_memberships=dataset_memberships,
                update_policy=update_policy,
                run_mode=run_mode,
                priority=priority,
                operator=operator,
                reason=reason,
                sigungu_resolver=sigungu_resolver,
            )

    async def preview_feature_update_request(
        self,
        *,
        scope: Mapping[str, Any],
        dataset_memberships: Sequence[ImportJobDatasetTarget] | None = None,
        update_policy: Mapping[str, Any] | None = None,
        run_mode: str = "queued",
        priority: int = 50,
        sigungu_resolver: SigunguByRadiusResolver | None = None,
    ) -> FeatureUpdateRequestPreview:
        """scope 해석 결과를 반환하되 아무 행도 저장하지 않는다."""
        async with self._session_factory() as session:
            return await repo_preview_feature_update_request(
                session,
                scope=scope,
                dataset_memberships=dataset_memberships,
                update_policy=update_policy,
                run_mode=run_mode,
                priority=priority,
                sigungu_resolver=sigungu_resolver,
            )

    async def fail_update_request(
        self,
        request_id: str,
        *,
        owner_dagster_run_id: str,
        expected_request_generation: int,
        error_message: str | None = None,
        failure_payload: Mapping[str, Any] | None = None,
        max_retries: int = FEATURE_UPDATE_MAX_RETRIES,
    ) -> FeatureUpdateRequest | None:
        """Dagster worker run 실패를 request에 반영한다(failure sensor 경로).

        - **claim 전**(sensor가 본 queued generation 그대로 — launch 실패): 일시 실패로 보고 backoff
          뒤 재발행한다(``max_retries`` 상한, 기본
          :data:`~kortravelmap.infra.feature_update_repo.FEATURE_UPDATE_MAX_RETRIES`). 상한을 넘으면
          ``failed``로 닫는다. 종전에는 generation만 +1해 15초 뒤 곧바로 새 run을 냈고 상한이
          없었다(감사 §1.3 P1).
        - **claim 후**(이 run이 owner인 ``running``): op가 일시 DB 실패의 재발행을 기록하지 못하고
          죽었다면(``failure_payload["failure_class"] == "transient_db"``) 재발행한다. 상한은
          ``max_retries``다 — failure sensor가 op와 같은 규칙으로 실패 단계에서 고른다(provider
          갱신 단계면 2회, #1544 리뷰). 그 밖(run이 도중에 죽음)은 원인을 모르므로 재발행하지 않고
          ``failed``로 닫고 PinVi relay에도 ``failed``를 낸다.

        상태 전이와 후처리(relay ``failed``·target 실패 시각·import job event)는 **다른
        transaction**이다 — 후처리의 일시 실패(lock·연결)가 상태 전이를 막지 않게 한다(전역 event
        clock 단일 행 경합은 alembic 457이 없앴다). 후처리는 단계마다 자기 transaction이고 전체가
        시간 상한 안에서 끝난다(:meth:`_record_after_state_transition`). 실패하면 상태는 이미 맞고
        경고만 남긴다. 상태가 맞지 않으면(executor가 이미 종결·재발행했다, 취소됐다 등) ``None``.

        호출자가 :func:`~kortravelmap.infra.transaction_limits.transaction_deadline`으로 마감을
        걸면(failure sensor, ADR-112) 상태 전이 transaction에도 그 마감에서 유도한 서버 쪽 상한
        (``lock_timeout`` 5초 이하·``statement_timeout`` 남은 시간 − 3초)을 건다. 마감이 없으면
        엔진 기본값 그대로다.
        """
        message = error_message or "Dagster feature update worker run failed"
        payload = dict(failure_payload or {})
        async with self._session_factory() as session:
            async with session.begin():
                await apply_transaction_limits(session)
                current = await repo_get_update_request(session, request_id)
                if (
                    current is None
                    or current.generation != expected_request_generation
                    or current.status not in {"queued", "running"}
                    or current.cancellation_id is not None
                ):
                    return None
                pre_start = current.status == "queued" and current.dagster_run_id is None
                if pre_start or payload.get("failure_class") == "transient_db":
                    retry_payload = (
                        {**payload, "failure_class": "dispatch", "stage": "before_claim"}
                        if pre_start
                        else payload
                    )
                    outcome = await retry_or_fail_update_request_state(
                        session,
                        request_id,
                        expected_generation=expected_request_generation,
                        owner_dagster_run_id=owner_dagster_run_id,
                        failure_message=message,
                        include_running=not pre_start,
                        max_retries=max_retries,
                    )
                    failed = None
                else:
                    outcome = None
                    retry_payload = payload
                    failed = await fail_update_request_state(
                        session,
                        request_id,
                        expected_generation=expected_request_generation,
                        owner_dagster_run_id=owner_dagster_run_id,
                        error_message=message,
                    )
            if outcome is not None:
                await self._record_retry_outcome(
                    session,
                    outcome,
                    owner_dagster_run_id=owner_dagster_run_id,
                    failure_message=message,
                    payload=retry_payload,
                )
                return outcome.request
            if failed is not None:
                await self._record_failed_request(
                    session,
                    failed,
                    event_code=FEATURE_UPDATE_RUN_FAILED_EVENT_CODE,
                    payload={**payload, "dagster_run_id": owner_dagster_run_id},
                )
            return failed

    async def reschedule_update_request_after_failure(
        self,
        request_id: str,
        *,
        owner_dagster_run_id: str,
        expected_request_generation: int,
        failure: FailureSummary,
        stage: str | None = None,
        max_retries: int = FEATURE_UPDATE_MAX_RETRIES,
    ) -> FeatureUpdateRetryOutcome | None:
        """일시 DB 실패로 멈춘 실행을 backoff 뒤 재발행하거나, 상한을 넘었으면 종결한다.

        Dagster 큐 op가 executor의
        :class:`~kortravelmap.infra.feature_update_executor.FeatureUpdateTransientFailure`(또는
        claim
        전 일시 DB 실패)를 받았을 때 **새 연결로** 부른다 — 실패한 연결은 끊겼거나 lock을 기다리던
        것이다. claim 전 ``queued``와 이 run의 ``running``을 모두 받는다. 상태 전이를 먼저
        commit하고
        event는 다음 transaction에 남긴다(:meth:`fail_update_request`와 같은 이유).
        """
        payload: dict[str, Any] = dict(failure.payload())
        if stage is not None:
            payload["stage"] = stage
        message = failure.describe()
        async with self._session_factory() as session:
            async with session.begin():
                await apply_transaction_limits(session)
                outcome = await retry_or_fail_update_request_state(
                    session,
                    request_id,
                    expected_generation=expected_request_generation,
                    owner_dagster_run_id=owner_dagster_run_id,
                    failure_message=message,
                    max_retries=max_retries,
                )
            if outcome is not None:
                await self._record_retry_outcome(
                    session,
                    outcome,
                    owner_dagster_run_id=owner_dagster_run_id,
                    failure_message=message,
                    payload=payload,
                )
            return outcome

    async def fail_update_request_after_failure(
        self,
        request_id: str,
        *,
        owner_dagster_run_id: str,
        expected_request_generation: int,
        failure: FailureSummary,
        stage: str | None = None,
    ) -> FeatureUpdateRequest | None:
        """executor가 결정적 실패를 기록하지 못했을 때(``FeatureUpdateTerminalizationFailed``) 새
        연결로 그 원인과 함께 ``failed``로 닫는다. 재발행하지 않는다 — 결정적 실패다."""
        payload: dict[str, Any] = dict(failure.payload())
        if stage is not None:
            payload["stage"] = stage
        async with self._session_factory() as session:
            async with session.begin():
                await apply_transaction_limits(session)
                failed = await fail_update_request_state(
                    session,
                    request_id,
                    expected_generation=expected_request_generation,
                    owner_dagster_run_id=owner_dagster_run_id,
                    error_message=failure.describe(),
                )
            if failed is not None:
                await self._record_failed_request(
                    session,
                    failed,
                    event_code=FEATURE_UPDATE_EXECUTION_FAILED_EVENT_CODE,
                    payload={**payload, "dagster_run_id": owner_dagster_run_id},
                )
            return failed

    @classmethod
    async def _record_retry_outcome(
        cls,
        session: AsyncSession,
        outcome: FeatureUpdateRetryOutcome,
        *,
        owner_dagster_run_id: str,
        failure_message: str,
        payload: Mapping[str, Any],
    ) -> None:
        """재발행·상한 소진의 후처리. 소진(``failed``)이면 relay·target 실패 시각도 쓴다."""
        steps: list[tuple[str, Callable[[], Awaitable[object]]]] = []
        if not outcome.rescheduled:
            steps.extend(
                cls._failed_request_side_effects(
                    session,
                    outcome.request,
                    event_code=FEATURE_UPDATE_RETRIES_EXHAUSTED_EVENT_CODE,
                )
            )
        steps.append(
            (
                "import_job_event",
                lambda: record_update_request_retry_events(
                    session,
                    outcome,
                    owner_dagster_run_id=owner_dagster_run_id,
                    failure_message=failure_message,
                    payload=payload,
                ),
            )
        )
        await cls._record_after_state_transition(
            session, steps, request_id=outcome.request.request_id
        )

    @classmethod
    async def _record_failed_request(
        cls,
        session: AsyncSession,
        failed: FeatureUpdateRequest,
        *,
        event_code: str,
        payload: Mapping[str, Any],
    ) -> None:
        """executor 밖에서 ``failed``로 닫은 request의 후처리 — relay·target 실패 시각·event."""
        await cls._record_after_state_transition(
            session,
            [
                *cls._failed_request_side_effects(session, failed, event_code=event_code),
                (
                    "import_job_event",
                    lambda: record_update_request_failure_events(
                        session, failed, event_code=event_code, payload=payload
                    ),
                ),
            ],
            request_id=failed.request_id,
        )

    @staticmethod
    def _failed_request_side_effects(
        session: AsyncSession,
        failed: FeatureUpdateRequest,
        *,
        event_code: str,
    ) -> list[tuple[str, Callable[[], Awaitable[object]]]]:
        """``failed``의 바깥 사실 둘 — PinVi relay ``failed``와 cache target ``last_failed_at``.

        relay를 먼저 쓴다(PinVi가 요청의 끝을 보는 유일한 길이다). 각자 다른 transaction이다 —
        target 갱신은 live topic 행을 기다릴 수 있고(alembic 458 전), import job event는 trigger가
        거부할 수 있다. 어느 쪽 실패도 relay를 되감지 않게 한다(#1544 리뷰).
        """
        return [
            (
                "relay_failed",
                lambda: record_update_request_relay_failed(
                    session, failed, event_code=event_code
                ),
            ),
            (
                "cache_target_failed_at",
                lambda: mark_update_request_cache_targets_failed(session, failed),
            ),
        ]

    @staticmethod
    async def _record_after_state_transition(
        session: AsyncSession,
        steps: Sequence[tuple[str, Callable[[], Awaitable[object]]]],
        *,
        request_id: str,
    ) -> None:
        """상태 전이 뒤의 후처리 — 단계마다 자기 transaction, 실패해도 상태는 이미 맞다.

        단계마다 한 번 더 시도하고 경고만 남긴다. 전체는
        :data:`_FEATURE_UPDATE_FOLLOWUP_BUDGET_SECONDS` 마감 안에서 끝난다 — 호출자가 더 이른
        마감을 걸었으면(failure sensor, ADR-112 run-status 20초) 그쪽이다. 시도마다 저장소 공용
        규칙(:func:`~kortravelmap.infra.transaction_limits.apply_transaction_limits`)으로 서버 쪽
        상한을 건다.

        서버 쪽 상한만으로는 전체 마감을 지키지 못한다. ``statement_timeout``은 문장마다 새로
        걸리고, relay stream lock helper(:func:`~kortravelmap.infra.cache_target_stream_repo.
        lock_stream_row_or_conflict`)는 그 transaction의 ``lock_timeout``을 0(무제한)으로 되돌린다.
        그래서 relay 단계처럼 문장이 여럿인 시도는 문장마다 기다려 마감을 넘길 수 있다. 시도
        하나를 그 시도의 마감에서 ``asyncio.timeout``으로 끊는다(#1551 리뷰).
        """
        with transaction_deadline(monotonic() + _FEATURE_UPDATE_FOLLOWUP_BUDGET_SECONDS):
            for step, record in steps:
                for attempt in (1, 2):
                    remaining = remaining_seconds() or 0.0
                    if remaining < _FEATURE_UPDATE_FOLLOWUP_MIN_ATTEMPT_SECONDS:
                        _LOG.warning(
                            "feature update 후처리 시간 상한 소진(상태 전이는 commit됨): "
                            "request_id=%s step=%s",
                            request_id,
                            step,
                        )
                        break
                    attempt_seconds = min(remaining, _FEATURE_UPDATE_FOLLOWUP_ATTEMPT_SECONDS)
                    try:
                        with transaction_deadline(monotonic() + attempt_seconds):
                            async with asyncio.timeout(attempt_seconds), session.begin():
                                await apply_transaction_limits(session)
                                await record()
                        break
                    except Exception as exc:
                        if attempt == 2:
                            _LOG.warning(
                                "feature update 후처리 실패(상태 전이는 commit됨): request_id=%s "
                                "step=%s error_type=%s",
                                request_id,
                                step,
                                type(exc).__name__,
                            )
                            break
                        await asyncio.sleep(
                            min(
                                _FEATURE_UPDATE_FOLLOWUP_RETRY_DELAY_SECONDS,
                                max(0.0, remaining_seconds() or 0.0),
                            )
                        )

    async def peek_next_update_request(self) -> FeatureUpdateRequest | None:
        """Dagster sensor가 다음 queued request를 상태 변경 없이 확인한다."""
        async with self._session_factory() as session:
            return await repo_peek_next_update_request(session)

    async def peek_update_requests(self, *, limit: int = 10) -> tuple[FeatureUpdateRequest, ...]:
        """Dagster sensor가 queued request batch를 상태 변경 없이 확인한다."""
        async with self._session_factory() as session:
            return await repo_peek_update_requests(session, limit=limit)

    async def mark_update_request_started(
        self,
        request_id: str,
        *,
        dagster_run_id: str,
        expected_generation: int,
    ) -> FeatureUpdateRequest | None:
        """queued generation을 특정 Dagster run owner로 fail-closed claim한다."""
        async with self._session_factory() as session, session.begin():
            return await repo_start_update_request(
                session,
                request_id,
                dagster_run_id=dagster_run_id,
                expected_generation=expected_generation,
            )

    async def execute_next_feature_update_request(
        self,
        *,
        runner: ProviderDatasetRefreshRunner,
        dagster_run_id: str,
        sigungu_resolver: SigunguByRadiusResolver | None = None,
    ) -> FeatureUpdateExecutionResult | None:
        """queued feature update request 1건을 peek하고 lock 아래 claim해 실행한다.

        provider API 호출/Dagster orchestration은 runner가 담당한다. 본 client는
        전용 physical connection의 session-level scope lock을 유지하면서 prepare,
        provider scope, finalize를 각각 commit한다.
        """
        async with self._engine.connect() as connection:
            return await repo_execute_next_feature_update_request(
                connection,
                runner=runner,
                dagster_run_id=dagster_run_id,
                sigungu_resolver=sigungu_resolver,
            )

    async def execute_feature_update_request(
        self,
        request_id: str,
        *,
        runner: ProviderDatasetRefreshRunner,
        dagster_run_id: str,
        expected_request_generation: int | None = None,
        sigungu_resolver: SigunguByRadiusResolver | None = None,
    ) -> FeatureUpdateExecutionResult | None:
        """특정 feature update request를 즉시 실행한다. 없으면 ``None``."""
        async with self._engine.connect() as connection:
            async with (
                AsyncSession(
                    bind=connection,
                    expire_on_commit=False,
                ) as session,
                session.begin(),
            ):
                request = await repo_get_update_request(session, request_id)
            if request is None:
                return None
            return await repo_execute_feature_update_request(
                connection,
                request,
                runner=runner,
                dagster_run_id=dagster_run_id,
                expected_request_generation=expected_request_generation,
                sigungu_resolver=sigungu_resolver,
            )

    async def sync_dedup_candidates(
        self,
        left: Iterable[DedupInput],
        right: Iterable[DedupInput],
        *,
        include_auto_merge: bool = True,
    ) -> DedupSyncResult:
        """cross-provider 중복 후보 탐지 + ``ops.dedup_review_queue`` 적재.

        ``find_dedup_candidates``(순수, ADR-016)로 ``left × right``를 cross-score한
        뒤 후보를 큐에 upsert한다. ``left``/``right``의 feature는 이미
        ``feature.features``에 적재돼 있어야 한다 (큐 FK CASCADE). 후보가
        없으면 빈 큐 결과.

        ``feature_id``는 정본 uuid와 legacy ``f_*`` 주소를 **둘 다** 받는다 —
        ``Feature`` DTO가 그대로 이 표면을 만족하고 그 DTO가 아는 것은 변환기가
        만든 주소뿐이기 때문이다. 해석은 repo가 한다
        (:func:`~kortravelmap.infra.canonical_feature_ids.resolve_canonical_feature_ids`).
        가리키는 Feature가 없으면 쓰기 전에 멈춘다.

        Parameters
        ----------
        left, right
            ``DedupInput`` (보통 두 provider feature 집합; ``Feature``가 그대로 만족).
        include_auto_merge
            ``auto_merge`` 후보 포함 여부 (기본 True). False면 ``manual_review``만.
        """
        candidates = find_dedup_candidates(left, right, include_auto_merge=include_auto_merge)
        if not candidates:
            return DedupSyncResult(candidates=[], queue=DedupQueueResult())
        async with self._session_factory() as session, session.begin():
            queue = await enqueue_dedup_candidates(
                session,
                candidates,
                rule=DedupAdmissionRule(include_auto_merge=include_auto_merge),
            )
        return DedupSyncResult(candidates=candidates, queue=queue)

    async def sync_sibling_candidates(
        self,
        features: Iterable[DedupInput],
        *,
        include_auto_merge: bool = True,
    ) -> DedupSyncResult:
        """**같은 dataset 내** 중복 후보 탐지 + ``ops.dedup_review_queue`` 적재.

        ``find_sibling_candidates``(순수, within-set pairwise)로 한 provider/dataset
        안의 self-sibling(예: MOIS 같은 사업장이 2슬러그로 중복 등록)을 탐지해 큐에
        upsert한다. ``features``의 feature는 이미 ``feature.features``에 적재돼 있어야
        한다 (큐 FK). 후보가 없으면 빈 큐 결과.

        ``sync_dedup_candidates``와 같이 정본 uuid와 legacy ``f_*`` 주소를 둘 다
        받는다.

        Parameters
        ----------
        features
            같은 dataset의 ``DedupInput`` 집합 (``Feature``가 그대로 만족).
        include_auto_merge
            ``auto_merge`` 후보 포함 여부 (기본 True). False면 ``manual_review``만.
        """
        candidates = find_sibling_candidates(features, include_auto_merge=include_auto_merge)
        if not candidates:
            return DedupSyncResult(candidates=[], queue=DedupQueueResult())
        async with self._session_factory() as session, session.begin():
            queue = await enqueue_dedup_candidates(
                session,
                candidates,
                rule=DedupAdmissionRule(include_auto_merge=include_auto_merge),
            )
        return DedupSyncResult(candidates=candidates, queue=queue)

    async def refresh_dedup_candidates_for_scope_pair(
        self,
        left_scope: DedupRefreshScope,
        right_scope: DedupRefreshScope,
        *,
        include_auto_merge: bool = True,
        max_distance_m: float | None = None,
        match: DedupMatch = "score",
    ) -> DedupRefreshResult:
        """DB에 적재된 두 provider/dataset scope를 다시 score해 큐를 갱신한다.

        ``max_distance_m``가 있으면 오른쪽은 왼쪽 feature 반경 안만 DB에서 읽고, 비교도 그
        반경 안 쌍만 한다(#1468). ``match``는 ``core.dedup.DedupMatch``.

        transaction은 **읽기·쓰기 둘로 나눈다** — 그 사이의 비교(``find_dedup_candidates``,
        순수 Python O(left×right))는 연결을 잡지 않는다. 한 transaction에 묶으면 비교가
        서버 ``idle_in_transaction_session_timeout``(n150 10분)을 넘는 순간 서버가 연결을
        끊고 다음 문장이 ``ConnectionDoesNotExistError``로 죽는다(2026-11-24~28 5일 연속
        실패). 쓰기 쪽 정합성은 :meth:`_enqueue_refreshed_candidates`가 지킨다.
        """
        # 후보를 올린 규칙 — 큐 행에 남기고 재채점이 그대로 다시 적용한다(2026-11-30 리뷰 D2).
        rule = DedupAdmissionRule(
            match=match, max_distance_m=max_distance_m, include_auto_merge=include_auto_merge
        )
        async with self._session_factory() as session, session.begin():
            left = await list_dedup_refresh_features(session, left_scope)
            if max_distance_m is None:
                right = await list_dedup_refresh_features(session, right_scope)
            else:
                right = await list_dedup_refresh_features(
                    session,
                    right_scope,
                    near_feature_ids=[feature.feature_id for feature in left],
                    near_radius_m=max_distance_m,
                )
        candidates = find_dedup_candidates(
            left,
            right,
            include_auto_merge=include_auto_merge,
            max_distance_m=max_distance_m,
            match=match,
        )
        queue, stale_dropped = await self._enqueue_refreshed_candidates(candidates, rule)
        return DedupRefreshResult(
            mode="pair",
            left_scope=left_scope,
            right_scope=right_scope,
            left_count=len(left),
            right_count=len(right),
            candidates=candidates,
            queue=queue,
            stale_dropped=stale_dropped,
        )

    async def _enqueue_refreshed_candidates(
        self, candidates: Sequence[DedupCandidate], rule: DedupAdmissionRule
    ) -> tuple[DedupQueueResult, int]:
        """읽기 transaction 밖에서 만든 refresh 후보를 **새 transaction 하나**로 큐에 올린다.

        반환은 ``(큐 결과, 버린 후보 수)``. 정합성 근거:

        - 읽기와 쓰기가 한 transaction이던 때도 격리 수준은 READ COMMITTED였다 — 문장마다
          새 스냅샷이라 "읽은 Feature가 쓸 때도 그대로"는 원래 보장되지 않았다. 나눠도 잃는
          보장은 없다.
        - 그 사이 비활성·삭제된 Feature가 든 후보는 쓰기 직전 다시 보고 버린다(``stale``). 전에는
          삭제된 Feature를 만나면 정본 키 해석이 실패해 그 쌍 전체가 롤백됐다.
        - 쓰기는 이 transaction 하나라 한 쌍의 후보는 전부 들어가거나 전부 안 들어간다.
          upsert는 멱등이고(검토 끝난 행은 건드리지 않는다) 재시도는 같은 결과로 수렴한다.
        """
        if not candidates:
            return DedupQueueResult(), 0
        async with self._session_factory() as session, session.begin():
            eligible = await list_dedup_eligible_feature_ids(
                session,
                [ref for c in candidates for ref in (c.feature_id_a, c.feature_id_b)],
            )
            kept = [
                c
                for c in candidates
                if c.feature_id_a in eligible and c.feature_id_b in eligible
            ]
            queue = (
                await enqueue_dedup_candidates(session, kept, rule=rule)
                if kept
                else DedupQueueResult()
            )
        return queue, len(candidates) - len(kept)

    async def refresh_route_overlap_dedup_candidates(
        self,
        left_scope: DedupRefreshScope,
        right_scope: DedupRefreshScope,
        *,
        buffer_m: float,
        min_overlap_ratio: float,
    ) -> DedupRefreshResult:
        """선형 feature 쌍을 겹침 비율로 찾아 검토 큐에 올린다(#1468).

        왼쪽 선 길이 중 오른쪽 선 ``buffer_m`` 버퍼 안 비율이 ``min_overlap_ratio`` 이상이면
        왼쪽 선마다 가장 많이 겹치는 오른쪽 선 하나와 ``manual_review`` 쌍이 된다. 자동 병합
        밴드는 없다(``core.dedup.route_overlap_candidate``).
        """
        async with self._session_factory() as session, session.begin():
            pairs = await list_route_overlap_pairs(
                session,
                left_scope,
                right_scope,
                buffer_m=buffer_m,
                min_overlap_ratio=min_overlap_ratio,
            )
            candidates = [
                route_overlap_candidate(left, right, overlap_ratio=ratio)
                for left, right, ratio in pairs
            ]
            candidates.sort(key=lambda c: c.score, reverse=True)
            queue = (
                await enqueue_dedup_candidates(session, candidates, rule=ROUTE_OVERLAP_RULE)
                if candidates
                else DedupQueueResult()
            )
        return DedupRefreshResult(
            mode="route_overlap",
            left_scope=left_scope,
            right_scope=right_scope,
            left_count=len({left.feature_id for left, _right, _ratio in pairs}),
            right_count=len({right.feature_id for _left, right, _ratio in pairs}),
            candidates=candidates,
            queue=queue,
        )

    async def refresh_sibling_dedup_candidates(
        self,
        scope: DedupRefreshScope,
        *,
        include_auto_merge: bool = True,
        max_distance_m: float | None = None,
        match: DedupMatch = "score",
    ) -> DedupRefreshResult:
        """DB에 적재된 단일 provider/dataset scope 내부 중복 후보를 재계산한다.

        쌍 refresh와 같이 읽기·비교·쓰기를 나눈다(비교 동안 transaction을 잡지 않는다).
        ``max_distance_m``·``match``는 쌍 refresh와 같은 뜻이다 — 같은 dataset 안 "이름이 같고 50 m
        안" 같은 규칙(ADR-132 도시공원·체험마을)을 격자 blocking으로 돈다.
        """
        async with self._session_factory() as session, session.begin():
            features = await list_dedup_refresh_features(session, scope)
        candidates = find_sibling_candidates(
            features,
            include_auto_merge=include_auto_merge,
            max_distance_m=max_distance_m,
            match=match,
        )
        queue, stale_dropped = await self._enqueue_refreshed_candidates(
            candidates,
            DedupAdmissionRule(
                match=match, max_distance_m=max_distance_m, include_auto_merge=include_auto_merge
            ),
        )
        return DedupRefreshResult(
            mode="sibling",
            left_scope=scope,
            right_scope=None,
            left_count=len(features),
            right_count=0,
            candidates=candidates,
            queue=queue,
            stale_dropped=stale_dropped,
        )

    async def rescore_stale_dedup_reviews(
        self,
        *,
        scored_before: datetime,
        batch_size: int = DEDUP_RESCORE_BATCH_SIZE,
    ) -> DedupRescoreResult:
        """``scored_before`` 전에 마지막으로 채점된 pending 큐 행을 현재 데이터로 다시 매긴다.

        refresh upsert는 **다시 내보낸** 쌍만 갱신한다. 범주가 바뀌어 scope 밖으로 나갔거나 원천이
        고쳐져 점수가 떨어진 쌍은 내보내지지 않으므로 낡은 점수로 남았다(2026-11-30 F7 34건 —
        북카페 쌍이 99.9점으로 남아 있었다). refresh 뒤 이 메서드가 그런 행을 닫지 **않고**
        점수·``eligibility``·``scored_at``을 갱신한다. 닫지 않는 이유는 둘이다 — 관리자 검토
        기록을 지우지 않는다, 일시적 데이터 변화(원천 한 번 흔들림·scope 실패)로 닫혔다가 다시
        열리는 flap이 없다. 관리자 UI는 ``eligibility``로 후보 규칙 미달을 구분한다.

        묶음마다 읽기 transaction → (연결 없이) 채점 → 쓰기 transaction이다(refresh와 같은 규율,
        #1577). 쓰기는 아직 pending이고 그 사이 더 새 점수가 쓰이지 않은 행만 바꾼다. 쓴 행은
        ``scored_at``이 지금이 되어 다음 읽기에서 빠지므로, 재시도는 남은 행부터 이어 간다.
        """
        if batch_size <= 0:
            raise ValueError("batch_size must be greater than 0")
        examined = updated = batches = dropped = 0
        by_eligibility: dict[str, int] = {}
        regressions: list[DedupScoreRegression] = []
        after: str | None = None
        while True:
            async with self._session_factory() as session, session.begin():
                stale = await list_stale_dedup_reviews(
                    session,
                    scored_before=scored_before,
                    after_review_id=after,
                    limit=batch_size,
                )
            if not stale:
                break
            after = stale[-1].review_id
            rescores = [_rescore_stale_review(review) for review in stale]
            async with self._session_factory() as session, session.begin():
                written = await apply_dedup_rescores(
                    session, rescores, scored_before=scored_before
                )
            updated += len(written)
            examined += len(rescores)
            batches += 1
            for rescore in rescores:
                key = rescore.eligibility or "unjudged"
                by_eligibility[key] = by_eligibility.get(key, 0) + 1
                if rescore.review_id not in written:
                    continue
                new_score = queue_score(rescore.score)
                if new_score < rescore.score_before:
                    dropped += 1
                regression = score_regression(
                    rescore.review_id, rescore.score_before, new_score, "rescore"
                )
                if regression is not None:
                    regressions.append(regression)
            if len(stale) < batch_size:
                break
        return DedupRescoreResult(
            scored_before=scored_before,
            examined=examined,
            updated=updated,
            batches=batches,
            by_eligibility=by_eligibility,
            dropped=dropped,
            regressions=tuple(regressions),
        )

    async def current_database_time(self) -> datetime:
        """DB 시계의 지금(``now()``) — dedup 재채점 경계처럼 ``scored_at``(DB ``now()``)과 비교할
        시각은 앱 시계가 아니라 이것으로 잡는다(2026-11-30 리뷰 D7)."""
        async with self._session_factory() as session:
            value: datetime = (await session.execute(text("SELECT now()"))).scalar_one()
        return value

    async def run_consistency_report(
        self,
        *,
        batch_id: str | None = None,
        persist: bool = True,
        sample_limit: int = 20,
        dedup_pending_threshold: int = DEDUP_PENDING_WARN_THRESHOLD,
        provider_last_success_sla_seconds: int = PROVIDER_LAST_SUCCESS_WARN_SECONDS,
        dedup_score_regression_warn_points: float = DEDUP_SCORE_REGRESSION_WARN_POINTS,
        known_file_objects: Iterable[FileObjectRef] | None = None,
        backup_root: Path | None = None,
        backup_last_success_sla_seconds: int = BACKUP_LAST_SUCCESS_WARN_SECONDS,
    ) -> ConsistencyReport:
        """F1~F9 consistency report를 실행하고 필요 시 DB에 저장한다.

        ``backup_root``는 이 process가 그 볼륨을 실제로 보는 경우에만 넘긴다. 안 넘기면
        F9는 count 0 + ``metadata.observed=False``로 남는다 — **백업이 정상이라는
        뜻이 아니라 보지 않았다는 뜻**이다.
        """
        async with self._session_factory() as session, session.begin():
            return await repo_run_consistency_checks(
                session,
                batch_id=batch_id,
                persist=persist,
                sample_limit=sample_limit,
                dedup_pending_threshold=dedup_pending_threshold,
                provider_last_success_sla_seconds=provider_last_success_sla_seconds,
                dedup_score_regression_warn_points=dedup_score_regression_warn_points,
                known_file_objects=known_file_objects,
                backup_root=backup_root,
                backup_last_success_sla_seconds=backup_last_success_sla_seconds,
            )


    async def run_batch_dag_consistency_gate(
        self,
        *,
        child_job_ids: Sequence[str] = (),
        load_batch_id: str | None = None,
        root_kind: str = "full_load_batch",
        root_payload: Mapping[str, Any] | None = None,
        dagster_run_id: str | None = None,
        plan_only: bool = False,
        consistency_persist: bool = True,
        sample_limit: int = 20,
        dedup_pending_threshold: int = DEDUP_PENDING_WARN_THRESHOLD,
        materialized_views: Sequence[str] = (),
        mv_refresh_strategy: str = "swap",
    ) -> BatchDagRunResult:
        """같은 connection/mutex에서 batch gate를 네 transaction phase로 실행한다."""
        request = make_batch_dag_request(
            child_job_ids=child_job_ids,
            load_batch_id=load_batch_id,
            root_kind=root_kind,
            root_payload=root_payload,
            dagster_run_id=dagster_run_id,
            consistency_persist=consistency_persist,
            sample_limit=sample_limit,
            dedup_pending_threshold=dedup_pending_threshold,
            materialized_views=materialized_views,
            mv_refresh_strategy=mv_refresh_strategy,
        )
        if plan_only:
            async with self._session_factory() as session:
                return await plan_batch_dag(session, request)

        result: BatchDagRunResult | None = None
        prepared: BatchDagPrepared | None = None
        async with (
            self._engine.connect() as connection,
            AsyncSession(bind=connection, expire_on_commit=False) as session,
        ):
            try:
                async with advisory_lock(session, batch_dag_mutex_key(request.load_batch_id)):
                    # session-level lock SELECT의 autobegin을 먼저 닫는다. lock은
                    # 같은 connection에서 아래 phase commit 사이에도 유지된다.
                    await session.commit()
                    async with session.begin():
                        prepared_or_result = await prepare_batch_dag(session, request)
                    if isinstance(prepared_or_result, BatchDagRunResult):
                        result = prepared_or_result
                    else:
                        prepared = prepared_or_result

                    report: ConsistencyReport | None = None
                    if result is None and prepared is not None:
                        try:
                            async with session.begin():
                                consistency_or_result = await run_batch_consistency_phase(
                                    session, prepared
                                )
                            if isinstance(consistency_or_result, BatchDagRunResult):
                                result = consistency_or_result
                            else:
                                report = consistency_or_result
                        except BatchDagCancellationWon:
                            async with session.begin():
                                result = await reload_batch_phase_loss_result(session, prepared)
                        except Exception as exc:  # noqa: BLE001
                            message = f"{exc.__class__.__name__}: {exc}"
                            try:
                                async with session.begin():
                                    result = await fail_batch_dag_phase(
                                        session, prepared, message=message
                                    )
                            except BatchDagCancellationWon:
                                async with session.begin():
                                    result = await reload_batch_phase_loss_result(
                                        session,
                                        prepared,
                                        error_message=message,
                                    )

                    mv_phase: BatchDagMvPrepared | None = None
                    if result is None and prepared is not None and report is not None:
                        try:
                            async with session.begin():
                                mv_or_result = await start_batch_mv_phase(session, prepared, report)
                            if isinstance(mv_or_result, BatchDagRunResult):
                                result = mv_or_result
                            else:
                                mv_phase = mv_or_result
                        except BatchDagCancellationWon:
                            async with session.begin():
                                result = await reload_batch_phase_loss_result(
                                    session, prepared, report=report
                                )
                        except Exception as exc:  # noqa: BLE001
                            message = f"{exc.__class__.__name__}: {exc}"
                            try:
                                async with session.begin():
                                    result = await fail_batch_dag_phase(
                                        session,
                                        prepared,
                                        message=message,
                                        report=report,
                                    )
                            except BatchDagCancellationWon:
                                async with session.begin():
                                    result = await reload_batch_phase_loss_result(
                                        session,
                                        prepared,
                                        report=report,
                                        error_message=message,
                                    )

                    if result is None and prepared is not None and mv_phase is not None:
                        try:
                            async with session.begin():
                                result = await finish_batch_mv_phase(session, mv_phase)
                        except BatchDagCancellationWon:
                            async with session.begin():
                                result = await reload_batch_phase_loss_result(
                                    session,
                                    prepared,
                                    report=mv_phase.consistency_report,
                                    mv_job=mv_phase.mv_refresh_job,
                                )
                        except Exception as exc:  # noqa: BLE001
                            message = f"{exc.__class__.__name__}: {exc}"
                            try:
                                async with session.begin():
                                    result = await fail_batch_dag_phase(
                                        session,
                                        prepared,
                                        message=message,
                                        report=mv_phase.consistency_report,
                                        mv_job=mv_phase.mv_refresh_job,
                                    )
                            except BatchDagCancellationWon:
                                async with session.begin():
                                    result = await reload_batch_phase_loss_result(
                                        session,
                                        prepared,
                                        report=mv_phase.consistency_report,
                                        mv_job=mv_phase.mv_refresh_job,
                                        error_message=message,
                                    )
            finally:
                # 남은 session transaction은 반환 전에 닫는다. lock 본문이 실패하면 공용
                # helper가 connection을 버렸으므로(server가 lock을 푼다) commit하지 않는다 —
                # 버린 connection에서의 commit 실패가 원래 예외를 가리지 않게.
                if session.in_transaction() and not connection.invalidated:
                    await session.commit()
        if result is None:
            raise RuntimeError("batch DAG phase orchestration produced no result")
        return result

    async def merge_dedup_review(
        self,
        review_id: str,
        *,
        merged_by: str | None = None,
        reason: str | None = None,
    ) -> MergeOutcome:
        """검토 큐 후보(``review_id``) 1쌍을 master 자동 선정 후 병합한다 (ADR-016).

        ``infra.merge_repo.merge_from_review``를 한 transaction에서 실행: loser의
        source_link를 master로 재지정, loser feature soft-delete, ``feature_merge_history``
        기록, 큐 행 ``merged`` 전이. master는 ``select_master``(좌표 → source 우선순위 →
        updated_at)로 결정. ``pending``과 ``accepted``(중복 표시) 행만 병합한다. 큐 행이 없거나
        거절·무시·병합으로 닫혔으면 ``MergeError``.

        **중복 실행 직렬화(ADR-039)는 호출 측 책임** — CLI ``dedup-merge``가
        ``dedup-merge:{review_id}`` advisory lock으로 감싼다(본 메서드는 lock 미적용).
        """
        async with self._session_factory() as session, session.begin():
            return await merge_from_review(session, review_id, merged_by=merged_by, reason=reason)

    # ─── read ──────────────────────────────────────────────────────────────

    async def get_feature(self, feature_id: str) -> dict[str, Any] | None:
        """``feature.features`` 단건 조회 (raw row dict). 없으면 ``None``."""
        async with self._session_factory() as session:
            return await get_feature_row(session, feature_id)

    async def features_in_bounds(
        self,
        *,
        min_lon: float,
        min_lat: float,
        max_lon: float,
        max_lat: float,
        kinds: list[str] | None = None,
        limit: int = 1000,
        attributes: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """bbox(4326) 안의 feature 경량 표현 list (지도/목록용).

        ``attributes``는 장소 속성 코드 AND 필터(ADR-121)다. 코드 검증은 호출자(API) 몫이다.
        """
        async with self._session_factory() as session:
            return await features_in_bbox(
                session,
                min_lon=min_lon,
                min_lat=min_lat,
                max_lon=max_lon,
                max_lat=max_lat,
                kinds=kinds,
                limit=limit,
                attributes=attributes,
            )

    async def get_features(self, feature_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """여러 feature 상세 row를 한 번에 조회 (``feature_id`` → row dict).

        ``infra.feature_repo.get_feature_rows_by_ids`` 위임. soft-deleted feature는
        제외되므로 입력 순서/누락은 호출자가 key 존재로 판단한다(consumer batch 계약).
        API/Dagster 내부 read path가 admin batch 라우터와 같은 repo를 재사용하도록
        client 표면으로 노출한다(T-213d).
        """
        async with self._session_factory() as session:
            return await get_feature_rows_by_ids(session, feature_ids)

    async def search_features(
        self,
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
        """사용자 feature 검색(pg_trgm ``q`` 또는 ``bbox``) — keyset cursor.

        ``infra.feature_repo.search_features`` 위임. ``q``/``bbox`` 중 하나는 필수
        (둘 다 없으면 ``ValueError``). ``cursor_signing_key``는 인증 credential과
        분리한 32-byte 이상 HMAC key다. ``include_total=False``면 COUNT를 실행하지
        않고 ``total_count=None``을 반환한다. ``q``는 ``SET LOCAL`` threshold로만
        적용한다(ADR-004). ``q``와 함께 온 ``bbox``는 필터가 아니라 순위 가중이다
        (bbox 안이 먼저, migration 436 — 순위 규칙은 repo docstring).
        """
        async with self._session_factory() as session:
            return await repo_search_features(
                session,
                q=q,
                bbox=bbox,
                kinds=kinds,
                categories=categories,
                page_size=page_size,
                cursor=cursor,
                include_total=include_total,
                cursor_signing_key=cursor_signing_key,
                attributes=attributes,
            )

    async def features_nearby(
        self,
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
        """일반 좌표(``lon``/``lat``) 중심 반경 ``radius_m`` 안 feature summary (T-213b).

        ``infra.feature_repo.features_nearby`` 위임. 입력 좌표는 CTE에서 1회만 5179로
        변환하고 술어는 STORED ``coord_5179``에 직접 적용한다(ADR-012). 응답/커서는
        by-target nearby와 동일(``NearbyFeaturePage``). ``sort`` ∈
        {distance, name, last_updated_at}.
        """
        async with self._session_factory() as session:
            return await repo_features_nearby(
                session,
                lon=lon,
                lat=lat,
                radius_m=radius_m,
                kinds=kinds,
                categories=categories,
                providers=providers,
                sort=sort,
                limit=limit,
                cursor=cursor,
                attributes=attributes,
            )

    async def features_nearby_poi_cache_target(
        self,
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
        """POI/cache target(``target_id``) 주변 feature summary — keyset cursor.

        ``infra.feature_repo.features_nearby_poi_cache_target`` 위임. 반경 술어는
        STORED ``coord_5179``에 직접 적용한다(ADR-012). ``sort`` ∈
        {distance, name, last_updated_at}. T-213d로 by-target nearby read path를
        client 표면으로 노출한다(좌표 기준 ``/features/nearby``는 T-213b).
        """
        async with self._session_factory() as session:
            return await repo_features_nearby_poi_cache_target(
                session,
                target_id=target_id,
                radius_km=radius_km,
                kinds=kinds,
                categories=categories,
                providers=providers,
                sort=sort,
                limit=limit,
                cursor=cursor,
                attributes=attributes,
            )

    async def pending_dedup_reviews(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """검토 대기(``status='pending'``) dedup 후보 list — total_score 내림차순."""
        async with self._session_factory() as session:
            return await pending_dedup_reviews(session, limit=limit)

    # ─── provider sync state (T-213g) ───────────────────────────────────────

    async def get_sync_state(
        self,
        *,
        provider: str,
        dataset_key: str,
        operation_key: str,
        sync_scope: str = "dataset_wide",
    ) -> SyncState | None:
        """provider/dataset/scope 1건 sync state. 없으면 ``None`` (read)."""
        async with self._session_factory() as session:
            return await repo_get_sync_state(
                session,
                provider=provider,
                dataset_key=dataset_key,
                operation_key=operation_key,
                sync_scope=sync_scope,
            )

    async def get_sync_state_for_operation_membership(
        self,
        *,
        membership: ProviderDatasetOperationMembership,
    ) -> SyncState | None:
        """active exact operation membership의 sync cursor를 읽는다."""
        async with self._session_factory() as session:
            return await repo_get_sync_state_for_operation_membership(
                session,
                membership=membership,
            )

    async def list_sync_states(
        self,
        *,
        provider: str,
        dataset_key: str | None = None,
        sync_scope: str | None = None,
    ) -> list[SyncState]:
        """provider sync state 목록(데이터 신선도). filter optional (read, T-213g)."""
        async with self._session_factory() as session:
            return await repo_list_sync_states(
                session,
                provider=provider,
                dataset_key=dataset_key,
                sync_scope=sync_scope,
            )

    async def record_sync_success(
        self,
        *,
        provider: str,
        dataset_key: str,
        operation_key: str,
        sync_scope: str = "dataset_wide",
        cursor: dict[str, Any],
        next_run_after: datetime | None = None,
    ) -> SyncState:
        """적재 성공 기록 — cursor 전진 + last_success_at (write, 1 transaction)."""
        async with self._session_factory() as session, session.begin():
            return await repo_record_sync_success(
                session,
                provider=provider,
                dataset_key=dataset_key,
                operation_key=operation_key,
                sync_scope=sync_scope,
                cursor=cursor,
                next_run_after=next_run_after,
            )

    async def record_sync_success_for_operation_membership(
        self,
        *,
        membership: ProviderDatasetOperationMembership,
        cursor: dict[str, Any],
        next_run_after: datetime | None = None,
    ) -> SyncState:
        """active exact operation membership의 cursor 성공 상태를 기록한다."""
        async with self._session_factory() as session, session.begin():
            return await repo_record_operation_success(
                session,
                membership=membership,
                cursor=cursor,
                next_run_after=next_run_after,
            )

    async def record_sync_failure(
        self,
        *,
        provider: str,
        dataset_key: str,
        operation_key: str,
        sync_scope: str = "dataset_wide",
        next_run_after: datetime | None = None,
    ) -> SyncState:
        """적재 실패 기록 — cursor 미전진 + last_failure_at + 연속 실패 +1 (write)."""
        async with self._session_factory() as session, session.begin():
            return await repo_record_sync_failure(
                session,
                provider=provider,
                dataset_key=dataset_key,
                operation_key=operation_key,
                sync_scope=sync_scope,
                next_run_after=next_run_after,
            )

    async def record_sync_failure_for_operation_membership(
        self,
        *,
        membership: ProviderDatasetOperationMembership,
        next_run_after: datetime | None = None,
    ) -> SyncState:
        """active exact operation membership의 실패를 cursor 보존 상태로 기록한다."""
        async with self._session_factory() as session, session.begin():
            return await repo_record_operation_failure(
                session,
                membership=membership,
                next_run_after=next_run_after,
            )

    # ─── price values (T-price) ───────────────────────────────────────────────

    async def load_price_values(
        self,
        values: Iterable[PriceValue],
        *,
        provider_dataset_id: int,
        source_record: SourceRecord,
    ) -> int:
        """exact response가 소유하는 immutable price facts를 append한다."""
        async with self._session_factory() as session, session.begin():
            return await repo_load_price_values(
                session,
                values,
                provider_dataset_id=provider_dataset_id,
                source_record=source_record,
            )

    async def load_price_features(
        self,
        price_bundles: Iterable[FeatureBundle],
        price_values: Iterable[PriceValue],
        *,
        provider_dataset_id: int,
        source_record: SourceRecord,
    ) -> PriceFeatureLoadResult:
        """price anchor와 exact-response immutable facts를 한 transaction으로 적재한다."""
        bundles = list(price_bundles)
        values = list(price_values)

        async def _write(session: AsyncSession) -> PriceFeatureLoadResult:
            features = await load_bundles(session, bundles)
            value_count = await repo_load_price_values(
                session,
                values,
                provider_dataset_id=provider_dataset_id,
                source_record=source_record,
            )
            return PriceFeatureLoadResult(features=features, price_values=value_count)

        return await self._run_feature_load_write(_write)

    async def get_update_request(self, request_id: str) -> FeatureUpdateRequest | None:
        """Feature update request 단건 조회. 없으면 ``None``."""
        async with self._session_factory() as session:
            return await repo_get_update_request(session, request_id)

    async def list_update_requests(
        self,
        *,
        status: str | None = None,
        scope_type: str | None = None,
        provider: str | None = None,
        dataset_key: str | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> FeatureUpdateRequestPage:
        """Feature update request 목록을 keyset cursor로 조회한다."""
        async with self._session_factory() as session:
            return await repo_list_update_requests(
                session,
                status=status,
                scope_type=scope_type,
                provider=provider,
                dataset_key=dataset_key,
                created_from=created_from,
                created_to=created_to,
                limit=limit,
                cursor=cursor,
            )

    async def status_counts(self) -> StatusCounts:
        """운영 현황 카운트 스냅샷 (read-only) — ``ktmctl status``용.

        features(활성/비활성/kind별) + source_records(provider별) + import_jobs
        (status별) + dedup_review_queue(status별)를 한 번에 집계. mutex 불필요.
        """
        async with self._session_factory() as session:
            return await gather_status_counts(session)

    async def find_fresh_open_findings(
        self,
        *,
        violation_type: str,
        expected_source_record_keys: Mapping[str, str],
        max_age_days: int,
        expected_payload_fields: Mapping[str, str] | None = None,
    ) -> frozenset[str]:
        """같은 payload로 최근 열려 있는 finding의 dedupe key(ADR-108 역지오코딩 불가 표식)."""
        async with self._session_factory() as session, session.begin():
            return await find_fresh_open_findings(
                session,
                violation_type=violation_type,
                expected_source_record_keys=expected_source_record_keys,
                max_age_days=max_age_days,
                expected_payload_fields=expected_payload_fields,
            )

    async def resolve_open_findings_by_key(
        self,
        *,
        violation_type: str,
        dedupe_keys: Sequence[str],
        reason: str,
    ) -> int:
        """열린 finding을 dedupe key로 닫는다(ADR-108: 다시 풀린 역지오코딩 불가 표식).

        실패는 ``record_address_validation_findings``와 같이 ``IntegrityFindingPersistenceError``로
        정규화한다 — ``transaction_destroyed``가 호출자에게 "삼켜도 되는 실패"인지를 알려 준다.
        """
        try:
            async with self._session_factory() as session, session.begin():
                return await resolve_open_findings_by_key(
                    session,
                    violation_type=violation_type,
                    dedupe_keys=dedupe_keys,
                    reason=reason,
                )
        except Exception as exc:  # noqa: BLE001
            raise IntegrityFindingPersistenceError(
                provider="(resolve)",
                dataset_key=violation_type,
                observed_count=len(dedupe_keys),
                unique_count=len(set(dedupe_keys)),
                error_type=type(exc).__name__,
                transaction_destroyed=self._transaction_bound,
            ) from None

    async def record_address_validation_findings(
        self,
        findings: Sequence[AddressValidationFinding],
        *,
        provider: str,
        dataset_key: str,
        run_id: str | None = None,
    ) -> IntegrityFindingSyncResult:
        """주소/좌표 검증 결과를 ``ops.data_integrity_violations``에 durable하게 남긴다.

        T-VN-H30A: 지금까지 검증 결과는 Dagster run metadata에만 있어 **run이 사라지면 증거도
        사라졌다**. ``/admin/issues``에서도 보이지 않았다. 같은 export를 매 run 전량 재생해도
        큐가 부풀지 않도록 ``dedupe_key``로 열린 이슈 1건에 접는다.

        ``feature_id``/``source_record_key``는 FK이므로 **적재된 대상에만** 넘긴다. 적재 전
        단계에서 drop된 행은 두 대상이 DB에 없으므로 id를 payload에만 담아야 한다 — 호출자가
        ``AddressValidationFinding.linked``로 구분해 준다.

        DB 예외는 raw SQLAlchemy/asyncpg 객체를 노출하지 않고
        ``IntegrityFindingPersistenceError``로 정규화한다. 호출자는 strict 정책에서 이를
        fail-closed로 처리하고, 다른 정책에서는 명시적 unrecorded metadata로 남길 수 있다.
        """
        if not provider or not dataset_key:
            raise ValueError("provider/dataset_key는 finding 정체성에 필수다.")

        # batch 안 중복 제거 — 같은 dedupe_key가 한 statement에 두 번 오면 Postgres가
        # "ON CONFLICT DO UPDATE command cannot affect row a second time"로 실패한다.
        # (payload가 byte-동일한 중복 레코드가 실제로 export에 존재한다.)
        deduped: dict[str, dict[str, Any]] = {}
        for finding in findings:
            if finding.provider not in {None, provider}:
                raise ValueError("finding provider가 기록 범위와 다르다.")
            if finding.dataset_key not in {None, dataset_key}:
                raise ValueError("finding dataset_key가 기록 범위와 다르다.")
            deduped[finding.dedupe_key] = {
                "provider": provider,
                "dataset_key": dataset_key,
                "source_record_key": (
                    finding.source_record_key if finding.linked else None
                ),
                "feature_id": finding.feature_id if finding.linked else None,
                "violation_type": finding.violation_type,
                "severity": finding.severity,
                "message": finding.message,
                "payload": {
                    **dict(finding.payload),
                    "dedupe_key": finding.dedupe_key,
                    "occurrence_count": 1,
                },
            }
        rows = [deduped[key] for key in sorted(deduped)]
        try:
            async with self._session_factory() as session, session.begin():
                # T-VN-39: `ops.data_integrity_violations.feature_id`는 uuid다.
                # 여기 실려 온 값은 provider 변환기가 유도한 legacy **주소**이므로
                # (`etl.py`의 `issue.feature_id`) 정본 키로 풀어야 한다 — 풀지 않으면
                # 적재된 Feature에 주소/좌표 issue가 하나라도 붙는 순간 22P02다.
                #
                # 해석되지 않는 참조는 `linked=False`로 강등한다. 그 자리는 FK 없는
                # 표현(payload)을 이미 갖고 있고, **source_record_key는 유지한다** —
                # 그 둘은 다른 축이고 하나가 안 풀렸다고 다른 하나를 버릴 이유가 없다.
                canonical = await resolve_canonical_feature_ids(
                    session,
                    (row["feature_id"] for row in rows if row["feature_id"]),
                    strict=False,
                )
                unresolved: list[dict[str, Any]] = []
                for row in rows:
                    reference = row["feature_id"]
                    if reference:
                        row["feature_id"] = canonical.get(reference)
                        if row["feature_id"] is None and row["source_record_key"]:
                            unresolved.append(row)
                # 분류만 재투영한 행은 새 주소가 alias에 없다. 원천 연결로 같은 Feature를 찾아
                # 열린 이슈의 기존 연결을 NULL로 덮지 않는다.
                by_record = await resolve_primary_features_by_source_record(
                    session, [str(row["source_record_key"]) for row in unresolved]
                )
                for row in unresolved:
                    row["feature_id"] = by_record.get(str(row["source_record_key"]))
                provider_dataset_id = await resolve_active_provider_dataset_id(
                    session, provider=provider, dataset_key=dataset_key
                )
                upserted = await sync_integrity_findings(
                    session,
                    provider_dataset_id=provider_dataset_id,
                    findings=rows,
                    external_run_id=run_id,
                )
        except Exception as exc:  # noqa: BLE001
            # 결합된 client에서는 위 `session.begin()`의 rollback이 **바깥
            # transaction까지 되감았다**(`join_transaction_mode="rollback_only"`).
            # 그 사실을 예외에 실어야 호출자가 "삼켜도 되는 실패"와 구분한다 —
            # 구분하지 못하면 되감긴 적재 위로 sync cursor가 전진한다.
            raise IntegrityFindingPersistenceError(
                provider=provider,
                dataset_key=dataset_key,
                observed_count=len(findings),
                unique_count=len(rows),
                error_type=type(exc).__name__,
                transaction_destroyed=self._transaction_bound,
            ) from None
        return IntegrityFindingSyncResult(
            observed_count=len(findings),
            unique_count=len(rows),
            upserted_count=upserted,
        )
