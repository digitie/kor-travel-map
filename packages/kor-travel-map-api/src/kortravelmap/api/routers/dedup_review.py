"""``/admin/features/dedup-reviews`` 운영 중복 후보 검토 라우터."""

from __future__ import annotations

from datetime import datetime
from time import perf_counter
from typing import Annotated, Any, Literal, cast, get_args

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from kortravelmap.infra import feature_identity
from kortravelmap.infra.admin_feature_repo import (
    DedupFeatureSummary,
    DedupReviewDetail,
    DedupReviewPage,
    DedupReviewRow,
    ReviewFeatureDetail,
    ReviewSourceDetail,
    get_dedup_review_detail,
    list_dedup_reviews,
    merge_dedup_review,
    set_dedup_review_decision,
)
from kortravelmap.infra.advisory_lock import xact_advisory_lock
from kortravelmap.infra.merge_repo import (
    MergeConflictError,
    MergeError,
    MergeNotFoundError,
    MergeOutcome,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import AdminProxyContext, require_admin_frontend, require_admin_role
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.domain_command_service import (
    domain_command_transaction,
    idempotent_domain_command,
)
from kortravelmap.api.identity_projection import response_feature_id
from kortravelmap.api.list_sort_params import (
    LIST_ORDER_DESCRIPTION,
    LIST_SORT_DESCRIPTION,
    DedupReviewSort,
    SortOrder,
)
from kortravelmap.api.response import Meta, make_meta

__all__ = [
    "router",
    "feature_router",
    "ops_read_router",
    "DedupReviewRecord",
    "DedupReviewListResponse",
    "DedupReviewDetailResponse",
    "DedupReviewDecisionRequest",
    "DedupReviewDecisionResponse",
]


router = APIRouter(
    prefix="/admin/dedup-reviews",
    tags=["admin-dedup"],
    include_in_schema=False,
)
feature_router = APIRouter(
    prefix="/admin/features/dedup-reviews",
    tags=["admin-dedup"],
)

ops_read_router = APIRouter(
    prefix="/ops/dedup-reviews",
    tags=["ops-dedup"],
)

DedupStatus = Literal["pending", "accepted", "rejected", "merged", "ignored"]
DedupDecision = Literal["accepted", "rejected", "merged", "ignored"]
DedupEligibility = Literal[
    "eligible", "below_threshold", "auto_merge_band_excluded", "feature_ineligible"
]
"""큐 행의 마지막 채점 판정(alembic 468, ``infra.dedup_repo.DedupEligibility``)."""
DedupEligibilityFilter = Literal[
    "eligible", "below_threshold", "auto_merge_band_excluded", "feature_ineligible", "unjudged"
]
"""목록 필터 값 — ``unjudged``는 판정 안 한 행(``eligibility`` null)이다."""
DedupMatchRule = Literal[
    "score", "same_name", "score_or_same_name", "score_or_proximity", "route_overlap"
]
"""후보를 올린 진입 규칙(``core.dedup.DedupRuleName``)."""

_SCORED_AT_DESCRIPTION = (
    "점수(total_score·성분)를 현재 데이터로 마지막으로 계산한 시각. refresh가 다시 내보낸 쌍은 "
    "upsert가, 내보내지 않은 pending 쌍은 refresh 뒤 재채점이 갱신한다. null = 기록 전 점수."
)
_ELIGIBILITY_DESCRIPTION = (
    "마지막 채점 때 그 행의 진입 규칙(match_rule — 점수 문턱·이름 규칙·반경·자동 병합 밴드) 판정. "
    "eligible = 만족, below_threshold = 두 Feature는 dedup 대상인데 지금 데이터로는 규칙 미달"
    "(점수 문턱·이름·반경·종류·행사 회차), auto_merge_band_excluded = 점수가 자동 병합 밴드"
    "(85점 이상)로 올랐는데 그 규칙이 그 밴드를 큐에 올리지 않음(미달이 아니라 강한 중복), "
    "feature_ineligible = 한쪽 이상이 dedup 대상 자격"
    "(활성·공개·유효·대표 원천, 점 규칙은 좌표까지)을 잃음. null = 판정 안 함(선형 겹침 규칙, 진입 "
    "규칙 기록 전 행). 행을 닫지 않는다 — 판정은 관리자가 한다."
)


class DedupFeatureRecord(BaseModel):
    """Dedup 후보 한쪽 feature summary."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    name: str
    kind: str
    category: str
    lon: float | None = None
    lat: float | None = None
    provider: str | None = None
    dataset_key: str | None = None


class DedupReviewRecord(BaseModel):
    """``GET /admin/features/dedup-reviews`` item."""

    model_config = ConfigDict(extra="forbid")

    review_id: str
    status: str
    total_score: float
    name_score: float
    spatial_score: float
    category_score: float
    feature_a: DedupFeatureRecord
    feature_b: DedupFeatureRecord
    distance_m: float | None = None
    decision_reason: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    scored_at: datetime | None = Field(default=None, description=_SCORED_AT_DESCRIPTION)
    eligibility: DedupEligibility | None = Field(
        default=None, description=_ELIGIBILITY_DESCRIPTION
    )


class DedupReviewListData(BaseModel):
    """Dedup review list data."""

    model_config = ConfigDict(extra="forbid")

    items: list[DedupReviewRecord]


class DedupReviewListResponse(BaseModel):
    """``GET /admin/features/dedup-reviews`` response."""

    model_config = ConfigDict(extra="forbid")

    data: DedupReviewListData
    meta: Meta


class ReviewSourceDetailRecord(BaseModel):
    """Review 상세 source record/link snapshot."""

    model_config = ConfigDict(extra="forbid")

    source_record_key: str
    provider: str
    dataset_key: str
    source_entity_type: str
    source_entity_id: str
    raw_payload_hash: str
    raw_data: dict[str, Any]
    fetched_at: datetime | None = None
    imported_at: datetime | None = None
    observed_at: datetime | None = None
    source_role: str | None = None
    match_method: str | None = None
    confidence: int | None = None
    linked_at: datetime | None = None


class ReviewFeatureDetailRecord(BaseModel):
    """Review 상세 feature snapshot."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    kind: str
    name: str
    category: str
    lifecycle_state: Literal["active", "retired"]
    publication_state: Literal["draft", "published", "suppressed"]
    quality_state: Literal["valid", "quarantined"]
    lon: float | None = None
    lat: float | None = None
    address: dict[str, Any]
    detail: dict[str, Any]
    urls: dict[str, Any]
    raw_refs: list[dict[str, Any]]
    marker_icon: str | None = None
    marker_color: str | None = None
    created_at: datetime
    updated_at: datetime
    sources: list[ReviewSourceDetailRecord]


class DedupReviewDetailData(BaseModel):
    """Dedup review 상세 비교 data."""

    model_config = ConfigDict(extra="forbid")

    review_id: str
    status: str
    total_score: float
    name_score: float
    spatial_score: float
    category_score: float
    distance_m: float | None = None
    decision_reason: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    scored_at: datetime | None = Field(default=None, description=_SCORED_AT_DESCRIPTION)
    eligibility: DedupEligibility | None = Field(
        default=None, description=_ELIGIBILITY_DESCRIPTION
    )
    match_rule: DedupMatchRule | None = Field(
        default=None,
        description=(
            "후보를 올린 진입 규칙. null = 규칙 기록 전 행(refresh가 다시 내보내면 채워진다)."
        ),
    )
    max_distance_m: float | None = Field(
        default=None, description="진입 규칙의 반경(m). null = 반경 없음 또는 규칙 기록 전."
    )
    peak_total_score: float | None = Field(
        default=None,
        description=(
            "pending 동안 받은 가장 높은 total_score(회귀 흔적 — 지금 점수와의 차가 누적 하락). "
            "null = 추적 전 행."
        ),
    )
    peak_scored_at: datetime | None = Field(
        default=None,
        description="peak_total_score를 처음 쓴 시각. null = 468 이전 점수에서 시작한 최고점.",
    )
    feature_a: ReviewFeatureDetailRecord
    feature_b: ReviewFeatureDetailRecord


class DedupReviewDetailResponse(BaseModel):
    """``GET /admin/features/dedup-reviews/{review_id}`` response."""

    model_config = ConfigDict(extra="forbid")

    data: DedupReviewDetailData
    meta: Meta


class DedupReviewDecisionRequest(BaseModel):
    """``PATCH /admin/features/dedup-reviews/{review_id}`` body."""

    model_config = ConfigDict(extra="forbid")

    decision: DedupDecision
    master_feature_id: str | None = None
    decision_reason: str | None = Field(default=None, min_length=1)
    reviewed_by: str | None = Field(
        default=None,
        deprecated=True,
        description=(
            "[deprecated·ignored] 감사 actor는 인증 principal에서만 파생한다 "
            "(ADR-066 D-2, T-VN-20). PinVi 호환을 위해 수용하되 값은 무시하며, "
            "PinVi는 전송 중단 예정 (docs/integration-map.md)."
        ),
    )


class DedupReviewDecisionData(BaseModel):
    """Dedup decision result data."""

    model_config = ConfigDict(extra="forbid")

    review_id: str
    decision: DedupDecision
    changed: bool
    master_feature_id: str | None = None
    loser_feature_id: str | None = None
    merge_id: str | None = None
    source_links_moved: int | None = None
    source_links_dropped: int | None = None


class DedupReviewDecisionResponse(BaseModel):
    """``PATCH /admin/features/dedup-reviews/{review_id}`` response."""

    model_config = ConfigDict(extra="forbid")

    data: DedupReviewDecisionData
    meta: Meta


def _feature(item: DedupFeatureSummary) -> DedupFeatureRecord:
    # T-VN-32C PR-2 — 응답 feature 참조 표시는 UUID 정본. review 페어 키
    # (queue의 feature_id_a/b)·merge 내부 매칭은 legacy 축 그대로다.
    return DedupFeatureRecord(
        feature_id=response_feature_id(item),
        name=item.name,
        kind=item.kind,
        category=item.category,
        lon=item.lon,
        lat=item.lat,
        provider=item.provider,
        dataset_key=item.dataset_key,
    )


def _record(row: DedupReviewRow) -> DedupReviewRecord:
    return DedupReviewRecord(
        review_id=row.review_id,
        status=row.status,
        total_score=row.total_score,
        name_score=row.name_score,
        spatial_score=row.spatial_score,
        category_score=row.category_score,
        feature_a=_feature(row.feature_a),
        feature_b=_feature(row.feature_b),
        distance_m=row.distance_m,
        decision_reason=row.decision_reason,
        reviewed_by=row.reviewed_by,
        reviewed_at=row.reviewed_at,
        created_at=row.created_at,
        scored_at=row.scored_at,
        eligibility=_eligibility(row.eligibility),
    )


def _eligibility(value: str | None) -> DedupEligibility | None:
    """DB CHECK(``ck_dedup_eligibility``)가 막는 값 밖이면 계약 위반이다 — 조용히 넘기지 않는다."""
    if value is None:
        return None
    if value == "eligible":
        return "eligible"
    if value == "below_threshold":
        return "below_threshold"
    if value == "auto_merge_band_excluded":
        return "auto_merge_band_excluded"
    if value == "feature_ineligible":
        return "feature_ineligible"
    raise ValueError(f"unknown dedup eligibility: {value!r}")


def _match_rule(value: str | None) -> DedupMatchRule | None:
    """DB CHECK(``ck_dedup_admission_rule``) 밖 값은 계약 위반이다."""
    if value is None:
        return None
    for rule in get_args(DedupMatchRule):
        if value == rule:
            return cast("DedupMatchRule", rule)
    raise ValueError(f"unknown dedup match rule: {value!r}")


def _source_detail(row: ReviewSourceDetail) -> ReviewSourceDetailRecord:
    return ReviewSourceDetailRecord.model_validate(row, from_attributes=True)


def _feature_detail(row: ReviewFeatureDetail) -> ReviewFeatureDetailRecord:
    # T-VN-32C PR-2 — 상세 비교 feature snapshot의 응답 feature_id는 UUID 정본.
    return ReviewFeatureDetailRecord(
        feature_id=response_feature_id(row),
        kind=row.kind,
        name=row.name,
        category=row.category,
        lifecycle_state=row.lifecycle_state,
        publication_state=row.publication_state,
        quality_state=row.quality_state,
        lon=row.lon,
        lat=row.lat,
        address=row.address,
        detail=row.detail,
        urls=row.urls,
        raw_refs=row.raw_refs,
        marker_icon=row.marker_icon,
        marker_color=row.marker_color,
        created_at=row.created_at,
        updated_at=row.updated_at,
        sources=[_source_detail(source) for source in row.sources],
    )


def _detail(row: DedupReviewDetail) -> DedupReviewDetailData:
    return DedupReviewDetailData(
        review_id=row.review_id,
        status=row.status,
        total_score=row.total_score,
        name_score=row.name_score,
        spatial_score=row.spatial_score,
        category_score=row.category_score,
        distance_m=row.distance_m,
        decision_reason=row.decision_reason,
        reviewed_by=row.reviewed_by,
        reviewed_at=row.reviewed_at,
        created_at=row.created_at,
        scored_at=row.scored_at,
        eligibility=_eligibility(row.eligibility),
        match_rule=_match_rule(row.match_rule),
        max_distance_m=row.max_distance_m,
        peak_total_score=row.peak_total_score,
        peak_scored_at=row.peak_scored_at,
        feature_a=_feature_detail(row.feature_a),
        feature_b=_feature_detail(row.feature_b),
    )


def _decision_response(
    *,
    review_id: str,
    decision: DedupDecision,
    changed: bool,
    started_at: float,
    request: Request,
    outcome: MergeOutcome | None = None,
) -> DedupReviewDecisionResponse:
    return DedupReviewDecisionResponse(
        data=DedupReviewDecisionData(
            review_id=review_id,
            decision=decision,
            changed=changed,
            # T-VN-32C 치환 제외 — merge outcome은 write 결과 감사 레코드라 내부
            # DB 참조(legacy 정본 키)를 그대로 보여준다 (merge_repo 미확장).
            master_feature_id=outcome.master_feature_id if outcome else None,
            loser_feature_id=outcome.loser_feature_id if outcome else None,
            merge_id=outcome.merge_id if outcome else None,
            source_links_moved=outcome.source_links_moved if outcome else None,
            source_links_dropped=outcome.source_links_dropped if outcome else None,
        ),
        meta=make_meta(request, started_at=started_at),
    )


@ops_read_router.get(
    "",
    response_model=DedupReviewListResponse,
    operation_id="ops_dedup_reviews_list",
    description="기존 ops read principal로 후보 목록만 조회한다. 판정·병합 권한은 제공하지 않는다.",
)
@feature_router.get("", response_model=DedupReviewListResponse)
@router.get("", response_model=DedupReviewListResponse)
async def list_reviews(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
    review_status: Annotated[
        list[DedupStatus] | None,
        Query(alias="status", description="dedup review status 반복 필터"),
    ] = None,
    provider: Annotated[list[str] | None, Query()] = None,
    dataset_key: Annotated[list[str] | None, Query()] = None,
    kind: Annotated[list[str] | None, Query()] = None,
    category: Annotated[list[str] | None, Query()] = None,
    eligibility: Annotated[
        list[DedupEligibilityFilter] | None,
        Query(
            description=(
                "마지막 채점 판정 반복 필터(예: below_threshold = 후보 규칙 미달만). "
                "unjudged는 판정 안 한 행(eligibility null)이다."
            )
        ),
    ] = None,
    min_score: Annotated[float | None, Query(ge=0, le=100)] = None,
    max_score: Annotated[float | None, Query(ge=0, le=100)] = None,
    q: Annotated[str | None, Query()] = None,
    page_size: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: Annotated[str | None, Query()] = None,
    sort: Annotated[
        DedupReviewSort | None,
        Query(description=LIST_SORT_DESCRIPTION),
    ] = None,
    order: Annotated[SortOrder | None, Query(description=LIST_ORDER_DESCRIPTION)] = None,
) -> DedupReviewListResponse:
    started_at = perf_counter()
    try:
        review_page: DedupReviewPage = await list_dedup_reviews(
            session,
            statuses=review_status if review_status is not None else ("pending",),
            providers=provider,
            dataset_keys=dataset_key,
            kinds=kind,
            categories=category,
            eligibilities=eligibility,
            min_score=min_score,
            max_score=max_score,
            # T-VN-32C PR-2 (S9) — UUID 표기 검색어를 legacy 정본 키로 정규화.
            q=await feature_identity.legacy_id_for_filter(session, q),
            page_size=page_size,
            cursor=cursor,
            sort=sort,
            order=order,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DedupReviewListResponse(
        data=DedupReviewListData(
            items=[_record(item) for item in review_page.items],
        ),
        meta=make_meta(
            request,
            started_at=started_at,
            page_size=page_size,
            next_cursor=review_page.next_cursor,
            total=review_page.total_count,
        ),
    )


@feature_router.get(
    "/{review_id}",
    response_model=DedupReviewDetailResponse,
    responses={404: {"description": "review_id 없음"}},
)
@router.get(
    "/{review_id}",
    response_model=DedupReviewDetailResponse,
    responses={404: {"description": "review_id 없음"}},
)
async def get_review_detail(
    request: Request,
    review_id: str,
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
) -> DedupReviewDetailResponse:
    started_at = perf_counter()
    detail = await get_dedup_review_detail(session, review_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"dedup review 없음: {review_id!r}",
        )
    return DedupReviewDetailResponse(
        data=_detail(detail),
        meta=make_meta(request, started_at=started_at),
    )


async def require_admin_for_merge(request: Request) -> None:
    """병합은 한쪽 Feature를 종료하므로 관리자만 한다. DB session보다 먼저 본문만 보고 거절한다."""

    try:
        payload = await request.json()
    except ValueError:
        return  # 형식 오류는 본문 검증이 422로 처리한다.
    if isinstance(payload, dict) and payload.get("decision") == "merged":
        require_admin_role(request)


@feature_router.patch(
    "/{review_id}",
    response_model=DedupReviewDecisionResponse,
    dependencies=[Depends(require_admin_for_merge)],
    responses={404: {"description": "review_id 없음"}, 409: {"description": "전이 불가"}},
)
@router.patch(
    "/{review_id}",
    response_model=DedupReviewDecisionResponse,
    dependencies=[Depends(require_admin_for_merge)],
    responses={404: {"description": "review_id 없음"}, 409: {"description": "전이 불가"}},
)
@idempotent_domain_command("admin.dedup-review.decide")
async def decide_review(
    request: Request,
    review_id: str,
    body: DedupReviewDecisionRequest,
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DedupReviewDecisionResponse:
    started_at = perf_counter()
    if body.decision == "merged":
        # T-VN-32C PR-2 (W4) — 프론트가 응답에서 복사한 참조를 master로
        # 되돌린다. 후보 쌍 등가 비교가 성립하려면 정본 uuid여야 한다.
        # canonical uuid인데 해석 miss면 원문 유지 — 기존 409(후보 쌍에 없음)
        # 계약이 그대로 판정한다. 어떤 Feature도 가리키지 않는 문자열만 422다.
        master_ref = body.master_feature_id
        if master_ref is not None:
            try:
                master_ref = await feature_identity.canonical_feature_id_for_filter(
                    session, master_ref
                )
            except feature_identity.FeatureIdentityRefError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc
        try:
            # 같은 후보 병합 직렬화(ADR-039 `dedup-merge:{id}` 키)는 transaction-level lock
            # 이다 — domain command transaction이 commit·rollback될 때 풀린다. session
            # lock은 본문 실패(MergeError) 때 연결을 버려 같은 transaction의 command 기록을
            # 깨뜨리고(kortravelcommon.pg_advisory 규칙), commit 전에 풀려 경합 창도 남긴다.
            async with domain_command_transaction(session):
                await xact_advisory_lock(session, f"dedup-merge:{review_id}")
                outcome = await merge_dedup_review(
                    session,
                    review_id,
                    master_feature_id=master_ref,
                    merged_by=context.actor,
                    reason=body.decision_reason,
                )
        except MergeError as exc:
            if isinstance(exc, MergeNotFoundError):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=str(exc),
                ) from exc
            if isinstance(exc, MergeConflictError):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=str(exc),
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="dedup review merge failed",
            ) from exc
        return _decision_response(
            review_id=review_id,
            decision=body.decision,
            changed=True,
            outcome=outcome,
            started_at=started_at,
            request=request,
        )

    async with domain_command_transaction(session):
        changed = await set_dedup_review_decision(
            session,
            review_id,
            decision=body.decision,
            reviewed_by=context.actor,
            decision_reason=body.decision_reason,
        )
    if not changed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"pending dedup review 전이 실패: {review_id!r}",
        )
    return _decision_response(
        review_id=review_id,
        decision=body.decision,
        changed=True,
        started_at=started_at,
        request=request,
    )
