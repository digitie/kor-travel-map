"""``/admin/issues`` 운영 이슈 검토/조치 라우터 (ADR-046, DA-D-04 / T-212).

``ops.data_integrity_violations`` 큐(정합성/주소 매칭 이슈)를 admin이 조회하고
resolve/ignore/reopen하거나, kor-travel-geo REST v2(ADR-046)로 정/역지오코딩을
재시도해 feature 주소·좌표를 덮어쓴다. 목록은 keyset cursor(``ops_repo``),
단건/조치는 ``integrity_violation_repo`` + ``feature_address_repo`` raw SQL을 쓴다.
모든 성공 응답은 ``{data, meta}`` envelope(DA-D-03).

kor-travel-geo 호출은 ``_forward_geocode`` / ``_reverse_geocode`` 모듈-레벨 헬퍼 뒤에
둔다 — base URL 미설정 시 503, 단위 테스트는 헬퍼를 monkeypatch한다.
"""

from __future__ import annotations

from datetime import datetime
from time import perf_counter
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from kortravelmap.core.exceptions import GeoAuthNotConfiguredError
from kortravelmap.geocoding import (
    KorTravelGeoRestClient,
    geo_http_timeout,
    geocode_response_to_address,
    geocode_response_to_coordinate,
    reverse_response_to_address,
)
from kortravelmap.infra import feature_identity
from kortravelmap.infra.feature_address_repo import (
    FeatureAddressSnapshot,
    apply_feature_address_override,
    get_feature_address_snapshot,
)
from kortravelmap.infra.integrity_violation_repo import (
    DataIntegrityViolation,
    DataIntegrityViolationStateConflict,
    get_data_integrity_violation,
    set_data_integrity_violation_status,
)
from kortravelmap.infra.ops_repo import OpsIntegrityIssue, list_ops_integrity_issues
from kortravelmap.infra.outbound_http import GEO_CALL_TARGET, outbound_async_client
from kortravelmap.settings import KorTravelMapSettings
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.api.auth import AdminProxyContext, require_admin_frontend
from kortravelmap.api.db import get_read_snapshot_session, get_session
from kortravelmap.api.domain_command_service import (
    domain_command_transaction,
    idempotent_domain_command,
)
from kortravelmap.api.response import Meta, ProblemDetail, make_meta

__all__ = [
    "router",
    "AdminIssueRecord",
    "AdminIssuePatchRequest",
    "AdminIssueListResponse",
    "AdminIssueDetailResponse",
    "AdminIssueActionResponse",
]

router = APIRouter(prefix="/admin/issues", tags=["admin-issues"])

IssueStatus = Literal["open", "acknowledged", "resolved", "ignored"]
IssueSeverity = Literal["info", "warning", "error", "critical"]
IssueAction = Literal[
    "resolve",
    "ignore",
    "reopen",
    "retry_geocode",
    "retry_reverse_geocode",
    "apply_kor_travel_geo_address",
    "manual_override",
]

_STATUS_BY_ACTION: dict[str, str] = {
    "resolve": "resolved",
    "ignore": "ignored",
    "reopen": "open",
}


class _KorTravelGeoUnavailable(GeoAuthNotConfiguredError):
    """kor-travel-geo base URL이 설정되지 않아 지오코딩을 수행할 수 없을 때."""


# ── envelope 모델 ────────────────────────────────────────────────────────────


class IssueCoordBody(BaseModel):
    """WGS84 좌표. 외부 인터페이스는 lon/lat 순서 (SKILL.md DO NOT #5)."""

    model_config = ConfigDict(extra="forbid")

    lon: float = Field(ge=124.0, le=132.0)
    lat: float = Field(ge=33.0, le=39.5)


class AdminIssueRecord(BaseModel):
    """``ops.data_integrity_violations`` HTTP 표현."""

    model_config = ConfigDict(extra="forbid")

    issue_id: str
    provider_dataset_id: int | None = None
    provider: str | None = None
    dataset_key: str | None = None
    source_record_key: str | None = None
    feature_id: str | None = None
    violation_type: str
    severity: str
    message: str
    payload: dict[str, Any]
    status: str
    detected_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None = None


class AdminIssueFeatureSnapshot(BaseModel):
    """이슈에 연결된 feature 주소/좌표 스냅샷."""

    model_config = ConfigDict(extra="forbid")

    feature_id: str
    lon: float | None = None
    lat: float | None = None
    address: dict[str, Any]
    legal_dong_code: str | None = None
    sido_code: str | None = None
    sigungu_code: str | None = None
    road_address_management_no: str | None = None
    lifecycle_state: Literal["active", "retired"]
    publication_state: Literal["draft", "published", "suppressed"]
    quality_state: Literal["valid", "quarantined"]


class AdminIssueListData(BaseModel):
    """이슈 목록 data."""

    model_config = ConfigDict(extra="forbid")

    items: list[AdminIssueRecord]


class AdminIssueListResponse(BaseModel):
    """``GET /admin/issues`` 응답 (DA-D-03 envelope)."""

    model_config = ConfigDict(extra="forbid")

    data: AdminIssueListData
    meta: Meta


class AdminIssueDetailData(BaseModel):
    """이슈 단건 data."""

    model_config = ConfigDict(extra="forbid")

    issue: AdminIssueRecord
    feature: AdminIssueFeatureSnapshot | None = None


class AdminIssueDetailResponse(BaseModel):
    """``GET /admin/issues/{issue_id}`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: AdminIssueDetailData
    meta: Meta


class AdminIssueActionData(BaseModel):
    """``PATCH /admin/issues/{issue_id}`` data."""

    model_config = ConfigDict(extra="forbid")

    issue: AdminIssueRecord
    feature: AdminIssueFeatureSnapshot | None = None
    geocode_candidate: dict[str, Any] | None = None


class AdminIssueActionResponse(BaseModel):
    """``PATCH /admin/issues/{issue_id}`` 응답."""

    model_config = ConfigDict(extra="forbid")

    data: AdminIssueActionData
    meta: Meta


class AdminIssuePatchRequest(BaseModel):
    """이슈 조치 요청. ``action``에 따라 필요한 필드가 다르다."""

    model_config = ConfigDict(extra="forbid")

    action: IssueAction
    reason: str | None = None
    operator: str | None = Field(
        default=None,
        deprecated=True,
        description=(
            "[deprecated·ignored] 감사 actor는 인증 principal에서만 파생한다 "
            "(ADR-066 D-2, T-VN-20). PinVi 호환을 위해 수용하되 값은 무시하며, "
            "PinVi는 전송 중단 예정 (docs/integration-map.md)."
        ),
    )
    address: dict[str, Any] | None = None
    coord: IssueCoordBody | None = None
    legal_dong_code: str | None = None
    sido_code: str | None = None
    sigungu_code: str | None = None
    road_address_management_no: str | None = None


# ── 매퍼 ─────────────────────────────────────────────────────────────────────


def _record(issue: OpsIntegrityIssue | DataIntegrityViolation) -> AdminIssueRecord:
    return AdminIssueRecord(
        issue_id=issue.issue_id,
        provider_dataset_id=issue.provider_dataset_id,
        provider=issue.provider,
        dataset_key=issue.dataset_key,
        source_record_key=issue.source_record_key,
        feature_id=issue.feature_id,
        violation_type=issue.violation_type,
        severity=issue.severity,
        message=issue.message,
        payload=issue.payload,
        status=issue.status,
        detected_at=issue.detected_at,
        last_seen_at=issue.last_seen_at,
        resolved_at=issue.resolved_at,
    )


def _snapshot(row: FeatureAddressSnapshot | None) -> AdminIssueFeatureSnapshot | None:
    if row is None:
        return None
    return AdminIssueFeatureSnapshot(
        feature_id=row.feature_id,
        lon=row.lon,
        lat=row.lat,
        address=row.address,
        legal_dong_code=row.legal_dong_code,
        sido_code=row.sido_code,
        sigungu_code=row.sigungu_code,
        road_address_management_no=row.road_address_management_no,
        lifecycle_state=row.lifecycle_state,
        publication_state=row.publication_state,
        quality_state=row.quality_state,
    )


# ── kor-travel-geo 헬퍼 (테스트 monkeypatch 지점) ─────────────────────────────────


def _kor_travel_geo_base_url() -> str:
    base_url = KorTravelMapSettings().kor_travel_geo_base_url
    if base_url is None:
        raise _KorTravelGeoUnavailable(
            "kor-travel-geo base URL이 설정되지 않아 지오코딩을 수행할 수 없습니다 "
            "(KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_BASE_URL)."
        )
    return base_url.get_secret_value()


def _kor_travel_geo_api_key() -> SecretStr | None:
    return KorTravelMapSettings().kor_travel_geo_api_key


async def _forward_geocode(address: str) -> dict[str, Any] | None:
    """주소 문자열 → kor-travel-geo 정지오코딩 candidate dict. 결과 없으면 ``None``."""
    base_url = _kor_travel_geo_base_url()
    async with outbound_async_client(
        target=GEO_CALL_TARGET,
        base_url=base_url,
        timeout=geo_http_timeout(KorTravelMapSettings()),
    ) as http:
        client = KorTravelGeoRestClient(
            http,
            api_key=_kor_travel_geo_api_key(),
        )
        response = await client.geocode(address)
    coordinate = geocode_response_to_coordinate(response)
    addr = geocode_response_to_address(response)
    if coordinate is None and addr is None:
        return None
    return {
        "lon": float(coordinate.lon) if coordinate is not None else None,
        "lat": float(coordinate.lat) if coordinate is not None else None,
        "address": (
            addr.model_dump(mode="json", exclude_none=True)
            if addr is not None
            else None
        ),
        "legal_dong_code": addr.bjd_code if addr is not None else None,
        "sido_code": addr.sido_code if addr is not None else None,
        "sigungu_code": addr.sigungu_code if addr is not None else None,
        "road_address_management_no": (
            addr.road_address_management_no if addr is not None else None
        ),
    }


async def _reverse_geocode(lon: float, lat: float) -> dict[str, Any] | None:
    """좌표 → kor-travel-geo 역지오코딩 candidate dict. 결과 없으면 ``None``."""
    base_url = _kor_travel_geo_base_url()
    async with outbound_async_client(
        target=GEO_CALL_TARGET,
        base_url=base_url,
        timeout=geo_http_timeout(KorTravelMapSettings()),
    ) as http:
        client = KorTravelGeoRestClient(
            http,
            api_key=_kor_travel_geo_api_key(),
        )
        response = await client.reverse(x=lon, y=lat)
    addr = reverse_response_to_address(response)
    if addr is None:
        return None
    return {
        "address": addr.model_dump(mode="json", exclude_none=True),
        "legal_dong_code": addr.bjd_code,
        "sido_code": addr.sido_code,
        "sigungu_code": addr.sigungu_code,
        "road_address_management_no": addr.road_address_management_no,
    }


def _bbox_tuple(
    min_lon: float | None,
    min_lat: float | None,
    max_lon: float | None,
    max_lat: float | None,
) -> tuple[float, float, float, float] | None:
    parts = (min_lon, min_lat, max_lon, max_lat)
    none_count = sum(1 for value in parts if value is None)
    if none_count == 4:
        return None
    if none_count != 0:
        raise ValueError("bbox는 min_lon/min_lat/max_lon/max_lat 4개를 모두 지정해야 합니다")
    assert min_lon is not None
    assert min_lat is not None
    assert max_lon is not None
    assert max_lat is not None
    if min_lon > max_lon or min_lat > max_lat:
        raise ValueError("bbox min 좌표가 max보다 큽니다")
    return (min_lon, min_lat, max_lon, max_lat)


def _geocode_query(
    feature: FeatureAddressSnapshot | None,
    payload: dict[str, Any],
) -> str | None:
    """정지오코딩에 쓸 주소 문자열. feature.address 우선, 없으면 issue.payload."""
    if feature is not None:
        addr = feature.address
        candidate = addr.get("road") or addr.get("legal") or addr.get("admin")
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    for key in (
        "raw_address",
        "road_address",
        "address",
        "parcel_address",
        "jibun_address",
    ):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


# ── 엔드포인트 ───────────────────────────────────────────────────────────────


@router.get("", response_model=AdminIssueListResponse)
async def list_admin_issues(
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
    issue_status: Annotated[IssueStatus | None, Query(alias="status")] = "open",
    issue_type: Annotated[str | None, Query()] = None,
    provider_dataset_id: Annotated[int | None, Query(gt=0)] = None,
    severity: Annotated[IssueSeverity | None, Query()] = None,
    feature_id: Annotated[str | None, Query()] = None,
    q: Annotated[
        str | None,
        Query(description="message/feature_id/source_record_key 부분일치(ILIKE)."),
    ] = None,
    min_lon: Annotated[float | None, Query(description="bbox 최소 경도 (WGS84).")] = None,
    min_lat: Annotated[float | None, Query(description="bbox 최소 위도.")] = None,
    max_lon: Annotated[float | None, Query(description="bbox 최대 경도.")] = None,
    max_lat: Annotated[float | None, Query(description="bbox 최대 위도.")] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> AdminIssueListResponse:
    """운영 이슈 목록 (keyset cursor).

    ``q``는 message/feature_id/source_record_key 부분일치, ``bbox``는 연결 feature
    좌표가 범위 안에 드는 이슈만 남긴다(ADR-012 STORED coord 4326 GiST; feature_id
    없는 이슈는 bbox 적용 시 제외).
    """
    started_at = perf_counter()
    try:
        bbox_tuple = _bbox_tuple(min_lon, min_lat, max_lon, max_lat)
        # T-VN-32C PR-2 — 운영자가 응답에서 복사한 참조를 정본 키로 정규화.
        # T-VN-39: 두 자리의 바인드 타입이 다르므로 표면도 다르다. `feature_id`는
        # `CAST(:feature_id AS uuid)`로 들어가니 uuid 표기가 보장돼야 하고,
        # `q`는 ILIKE 대상이라 자유 문자열이 그대로 가야 한다.
        page = await list_ops_integrity_issues(
            session,
            status=issue_status,
            severity=severity,
            violation_type=issue_type,
            provider_dataset_id=provider_dataset_id,
            feature_id=await feature_identity.canonical_feature_id_for_filter(
                session, feature_id
            ),
            q=await feature_identity.legacy_id_for_filter(session, q),
            bbox=bbox_tuple,
            limit=page_size,
            cursor=cursor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AdminIssueListResponse(
        data=AdminIssueListData(items=[_record(item) for item in page.items]),
        meta=make_meta(
            started_at=started_at,
            page_size=page_size,
            next_cursor=page.next_cursor,
        ),
    )


@router.get(
    "/{issue_id}",
    response_model=AdminIssueDetailResponse,
    responses={404: {"description": "이슈 없음"}},
)
async def get_admin_issue(
    issue_id: str,
    session: Annotated[AsyncSession, Depends(get_read_snapshot_session)],
) -> AdminIssueDetailResponse:
    """운영 이슈 단건 + 연결 feature 주소/좌표 스냅샷."""
    started_at = perf_counter()
    issue = await get_data_integrity_violation(session, issue_id)
    if issue is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"이슈 없음: {issue_id}",
        )
    feature = (
        await get_feature_address_snapshot(session, issue.feature_id)
        if issue.feature_id is not None
        else None
    )
    return AdminIssueDetailResponse(
        data=AdminIssueDetailData(
            issue=_record(issue),
            feature=_snapshot(feature),
        ),
        meta=make_meta(started_at=started_at),
    )


def _require_feature_id(issue: DataIntegrityViolation) -> str:
    if issue.feature_id is None:
        raise HTTPException(
            status_code=422,
            detail="issue has no linked feature",
        )
    return issue.feature_id


def _resolution_payload(
    action: str, body: AdminIssuePatchRequest, *, actor: str
) -> dict[str, Any]:
    # ADR-066 D-2 (T-VN-20): 감사 operator는 인증 principal(actor)에서만 파생한다.
    return {"action": action, "operator": actor, "reason": body.reason}


@router.patch(
    "/{issue_id}",
    response_model=AdminIssueActionResponse,
    responses={
        404: {"description": "이슈/feature 없음"},
        409: {"description": "상태 전이 충돌"},
        502: {
            "description": "kor-travel-geo provider 오류",
            "model": ProblemDetail,
        },
        503: {"description": "kor-travel-geo 미설정"},
    },
)
@idempotent_domain_command("admin.issue.patch")
async def patch_admin_issue(
    issue_id: str,
    body: AdminIssuePatchRequest,
    context: Annotated[AdminProxyContext, Depends(require_admin_frontend)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminIssueActionResponse:
    """이슈 상태 전이 + kor-travel-geo 재지오코딩/주소 덮어쓰기."""
    started_at = perf_counter()
    issue = await get_data_integrity_violation(session, issue_id)
    if issue is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"이슈 없음: {issue_id}",
        )
    try:
        return await _dispatch_action(
            session,
            issue_id=issue_id,
            issue=issue,
            body=body,
            actor=context.actor,
            started_at=started_at,
        )
    except DataIntegrityViolationStateConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _dispatch_action(
    session: AsyncSession,
    *,
    issue_id: str,
    issue: DataIntegrityViolation,
    body: AdminIssuePatchRequest,
    actor: str,
    started_at: float,
) -> AdminIssueActionResponse:
    action = body.action

    if action in _STATUS_BY_ACTION:
        target_status = _STATUS_BY_ACTION[action]
        async with domain_command_transaction(session):
            updated = await set_data_integrity_violation_status(
                session,
                issue_id,
                status=target_status,
                resolution_payload=_resolution_payload(action, body, actor=actor),
            )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"이슈 없음: {issue_id}")
        return _action_response(updated, feature=None, candidate=None, started_at=started_at)

    if action == "retry_geocode":
        feature = (
            await get_feature_address_snapshot(session, issue.feature_id)
            if issue.feature_id is not None
            else None
        )
        query = _geocode_query(feature, issue.payload)
        if query is None:
            raise HTTPException(
                status_code=422,
                detail="정지오코딩에 사용할 주소 문자열을 찾을 수 없습니다.",
            )
        candidate = await _forward_geocode(query)
        return _action_response(
            issue, feature=feature, candidate=candidate, started_at=started_at
        )

    if action == "retry_reverse_geocode":
        feature_id = _require_feature_id(issue)
        feature = await get_feature_address_snapshot(session, feature_id)
        if feature is None or feature.lon is None or feature.lat is None:
            raise HTTPException(
                status_code=422,
                detail="feature 좌표가 없어 역지오코딩을 수행할 수 없습니다.",
            )
        candidate = await _reverse_geocode(feature.lon, feature.lat)
        return _action_response(
            issue, feature=feature, candidate=candidate, started_at=started_at
        )

    if action == "apply_kor_travel_geo_address":
        feature_id = _require_feature_id(issue)
        feature = await get_feature_address_snapshot(session, feature_id)
        if feature is None or feature.lon is None or feature.lat is None:
            raise HTTPException(
                status_code=422,
                detail="feature 좌표가 없어 역지오코딩을 수행할 수 없습니다.",
            )
        candidate = await _reverse_geocode(feature.lon, feature.lat)
        if candidate is None:
            raise HTTPException(
                status_code=422,
                detail="kor-travel-geo 역지오코딩 결과가 없어 적용할 수 없습니다.",
            )
        async with domain_command_transaction(session):
            result = await apply_feature_address_override(
                session,
                feature_id,
                address=candidate.get("address"),
                legal_dong_code=candidate.get("legal_dong_code"),
                sido_code=candidate.get("sido_code"),
                sigungu_code=candidate.get("sigungu_code"),
                road_address_management_no=candidate.get("road_address_management_no"),
                reason=body.reason,
                operator=actor,
            )
            if result is None:
                raise HTTPException(
                    status_code=404, detail=f"feature 없음: {feature_id}"
                )
            updated = await set_data_integrity_violation_status(
                session,
                issue_id,
                status="resolved",
                resolution_payload=_resolution_payload(action, body, actor=actor),
            )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"이슈 없음: {issue_id}")
        return _action_response(
            updated,
            feature=result.snapshot,
            candidate=candidate,
            started_at=started_at,
        )

    # manual_override
    feature_id = _require_feature_id(issue)
    has_fields = (
        body.address is not None
        or body.coord is not None
        or body.legal_dong_code is not None
        or body.sido_code is not None
        or body.sigungu_code is not None
        or body.road_address_management_no is not None
    )
    if not has_fields:
        raise HTTPException(
            status_code=422,
            detail="manual_override는 address/coord/행정코드 중 최소 1개가 필요합니다.",
        )
    async with domain_command_transaction(session):
        result = await apply_feature_address_override(
            session,
            feature_id,
            address=body.address,
            lon=body.coord.lon if body.coord is not None else None,
            lat=body.coord.lat if body.coord is not None else None,
            legal_dong_code=body.legal_dong_code,
            sido_code=body.sido_code,
            sigungu_code=body.sigungu_code,
            road_address_management_no=body.road_address_management_no,
            reason=body.reason,
            operator=actor,
        )
        if result is None:
            raise HTTPException(status_code=404, detail=f"feature 없음: {feature_id}")
        updated = await set_data_integrity_violation_status(
            session,
            issue_id,
            status="resolved",
            resolution_payload=_resolution_payload(action, body, actor=actor),
        )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"이슈 없음: {issue_id}")
    return _action_response(
        updated, feature=result.snapshot, candidate=None, started_at=started_at
    )


def _action_response(
    issue: OpsIntegrityIssue | DataIntegrityViolation,
    *,
    feature: FeatureAddressSnapshot | None,
    candidate: dict[str, Any] | None,
    started_at: float,
) -> AdminIssueActionResponse:
    return AdminIssueActionResponse(
        data=AdminIssueActionData(
            issue=_record(issue),
            feature=_snapshot(feature),
            geocode_candidate=candidate,
        ),
        meta=make_meta(started_at=started_at),
    )
