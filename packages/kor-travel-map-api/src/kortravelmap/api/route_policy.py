"""``kortravelmap.api.route_policy`` — ADR-066 D-1 route policy matrix.

모든 HTTP route와 WebSocket을 ``public-unauthenticated`` / ``public-keyed`` /
``service`` / ``operator`` / ``debug`` / ``metrics`` 중 정확히 하나로 분류하는
**명시적 in-code registry**와, 조립된 FastAPI app을 걸어 다니며 matrix를
데이터로 생성하는 생성기를 둔다 (ADR-066 결정 1).

- 분류 원천은 registry다 — 현재 dependency 배선에서 정책을 **추론하지 않는다**.
  route를 추가하고 registry에 분류를 넣지 않으면 앱 구성 검사(``create_app``)와
  CI(pytest)가 함께 실패한다.
- 배선 검증(``assert_route_policy_wiring``)은 route별로 관측된 enforcing
  dependency가 정책과 일치하는지 확인한다. 다른 task가 소유한 알려진
  배선≠정책 gap은 ``KNOWN_WIRING_EXCEPTIONS`` ledger에 소유 task와 함께
  명시하며, 해당 task가 gap을 닫으면 stale entry가 CI에서 실패해 ledger가
  줄어들도록 강제한다.
- ``operator`` 정책 route 안의 관리자 역할 등급(조회자·운영자·관리자)은
  :mod:`kortravelmap.api.admin_roles`가 method 기본값과 ``ADMIN_ROLE_OVERRIDES``로 정한다.
  ``assert_route_policy_wiring``은 그 override가 실제 ``operator`` route·method를 가리키는지도
  확인한다(가리키는 route가 사라진 stale 항목은 실패).
- WebSocket ``/v1/ops/live``는 kor-travel-common ``ops.live`` hub가 accept 전에 ``Origin``
  허용 목록과 1회용 ticket(``kt1.``)을 직접 검증한다(router 의존성이 없다). 그래서 그
  endpoint가 common 모듈의 것일 때만 ``kortravelcommon_ops_live_ticket``을 enforcement로
  기록한다(common ADR-022, 인증을 중복 구현하지 않는다).

FastAPI 버전 견고성
-------------------
FastAPI 0.136+는 ``include_router`` 결과를 lazy ``_IncludedRouter``로
``app.routes``에 둔다. 본 모듈은 내부 클래스를 직접 순회하지 않고, OpenAPI
생성기가 쓰는 공개 평탄화 helper ``fastapi.routing.iter_route_contexts``로
route를 해석한다(WebSocket은 OpenAPI paths에 나타나지 않으므로 ``openapi()``
기반 열거는 불충분하다). helper가 없는 구버전(<0.136)은 ``app.router.routes``
가 이미 구체 route라 그대로 순회한다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from fastapi.routing import APIWebSocketRoute
from starlette.routing import WebSocketRoute

from kortravelmap.api.admin_roles import ADMIN_ROLE_OVERRIDES
from kortravelmap.api.auth import (
    require_admin_frontend,
    require_admin_manual_feature_create,
    require_cache_target_service_principal,
    require_curation_cutover_service_principal,
    require_curation_snapshot_service_principal,
    require_feature_reference_reconciliation_ack_service_principal,
    require_feature_reference_reconciliation_read_service_principal,
    require_feature_request_service_principal,
    require_metrics_token,
    require_ops_fixture_principal,
    require_ops_operator,
    require_pinvi_admin_features_read_service_principal,
    require_pinvi_ai_research_service_principal,
    require_public_api_key,
    require_service_token,
)

if TYPE_CHECKING:
    from fastapi import FastAPI

__all__ = [
    "KNOWN_WIRING_EXCEPTIONS",
    "ROUTE_POLICIES",
    "RoutePolicy",
    "RoutePolicyError",
    "RoutePolicyMatrixRow",
    "WiringException",
    "assert_route_policy_wiring",
    "assert_routes_classified",
    "build_route_policy_matrix",
]


class RoutePolicy(StrEnum):
    """ADR-066 결정 1의 6개 route 정책."""

    PUBLIC_UNAUTHENTICATED = "public-unauthenticated"
    PUBLIC_KEYED = "public-keyed"
    SERVICE = "service"
    OPERATOR = "operator"
    DEBUG = "debug"
    METRICS = "metrics"


class RoutePolicyError(RuntimeError):
    """미분류 route 또는 정책-배선 불일치 (ADR-066 fail-closed)."""


#: 관측 가능한 enforcing dependency — dependency callable identity로만 판정한다.
_ENFORCEMENT_BY_CALLABLE: dict[Callable[..., Any], str] = {
    require_pinvi_ai_research_service_principal: ("require_pinvi_ai_research_service_principal"),
    require_pinvi_admin_features_read_service_principal: (
        "require_pinvi_admin_features_read_service_principal"
    ),
    require_cache_target_service_principal: "require_cache_target_service_principal",
    require_curation_snapshot_service_principal: ("require_curation_snapshot_service_principal"),
    require_curation_cutover_service_principal: ("require_curation_cutover_service_principal"),
    require_feature_request_service_principal: ("require_feature_request_service_principal"),
    require_feature_reference_reconciliation_read_service_principal: (
        "require_feature_reference_reconciliation_read_service_principal"
    ),
    require_feature_reference_reconciliation_ack_service_principal: (
        "require_feature_reference_reconciliation_ack_service_principal"
    ),
    require_public_api_key: "require_public_api_key",
    require_service_token: "require_service_token",
    require_admin_manual_feature_create: "require_admin_manual_feature_create",
    require_admin_frontend: "require_admin_frontend",
    require_ops_operator: "require_ops_operator",
    require_ops_fixture_principal: "require_ops_fixture_principal",
    require_metrics_token: "require_metrics_token",
}

#: common ``ops.live`` hub의 accept 전 검증(Origin 허용 목록 → ticket 서명·aud·exp·origin → nonce
#: 1회 사용 → scope). endpoint 모듈로만 식별한다 — Map이 만든 WS가 이 이름을 얻을 길은 없다.
_COMMON_LIVE_MODULE = "kortravelcommon.ops.live"
_COMMON_LIVE_TICKET_ENFORCEMENT = "kortravelcommon_ops_live_ticket"

_OPERATOR_ENFORCEMENTS = frozenset(
    {
        "require_admin_manual_feature_create",
        "require_admin_frontend",
        "require_ops_operator",
        _COMMON_LIVE_TICKET_ENFORCEMENT,
    }
)


@dataclass(frozen=True, slots=True)
class RoutePolicyMatrixRow:
    """route policy matrix 1행 — route, methods, 정책, 관측된 enforcement."""

    path: str
    schema_path: str
    methods: tuple[str, ...]
    is_websocket: bool
    include_in_schema: bool
    policy: RoutePolicy
    observed_enforcement: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WiringException:
    """다른 task가 소유한 알려진 배선≠정책 gap (ledger entry).

    소유 task가 gap을 닫으면 이 entry는 stale이 되어
    ``assert_route_policy_wiring``이 제거를 강제한다.
    """

    path: str
    owner: str
    note: str


# ---------------------------------------------------------------------------
# Route policy registry — 분류의 단일 정본 (경로 → 정책).
#
# 경로는 FastAPI route.path 문자열과 정확히 일치해야 한다. 새 route는 여기에
# 분류를 추가하지 않으면 create_app과 CI가 실패한다. `/metrics`는 경로가
# settings(`prometheus_metrics_path`)로 정해지므로 registry가 아니라
# ``build_route_policy_matrix``가 settings에서 동적으로 편입한다.
# ---------------------------------------------------------------------------

ROUTE_POLICIES: dict[str, RoutePolicy] = {
    # -- public-unauthenticated — liveness/version (ADR-066 결정 1)만. D-1의
    #    "public-unauthenticated=(liveness/version)"을 넓히지 않는다.
    #    ``/openapi.json``은 저장소에 export/commit되는 기계 판독 공개 계약
    #    (ADR-031)이라 비밀이 아니고 모든 profile에서 유지한다.
    "/health": RoutePolicy.PUBLIC_UNAUTHENTICATED,
    "/version": RoutePolicy.PUBLIC_UNAUTHENTICATED,
    "/openapi.json": RoutePolicy.PUBLIC_UNAUTHENTICATED,
    # -- debug — 인증 없는 interactive docs UI. production에서 내린다
    #    (app.py의 ``docs_url``/``redoc_url``=None). debug policy의 enforcing
    #    경계는 dependency가 아니라 production-off다. ``/v1/debug/*`` 표면은
    #    2026-09-03에 사라졌고, 다시 생기면 production 기동이 거부한다
    #    (``app._assert_no_production_debug_surface``).
    "/docs": RoutePolicy.DEBUG,
    "/docs/oauth2-redirect": RoutePolicy.DEBUG,
    "/redoc": RoutePolicy.DEBUG,
    # -- public-keyed — 공개 REST read (VWorld 호환 public API key).
    "/v1/categories": RoutePolicy.PUBLIC_KEYED,
    "/v1/place-attributes": RoutePolicy.PUBLIC_KEYED,
    "/v1/curations": RoutePolicy.PUBLIC_KEYED,
    "/v1/curations/collections": RoutePolicy.PUBLIC_KEYED,
    "/v1/curations/collections/{collection_id}": RoutePolicy.PUBLIC_KEYED,
    "/v1/curations/features/{feature_id}": RoutePolicy.PUBLIC_KEYED,
    "/v1/features": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/in-bounds": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/nearby": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/nearby/by-target": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/containing-areas": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/search": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/{feature_id}": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/{feature_id}/contained-features": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/{feature_id}/containing-areas": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/{feature_id}/price": RoutePolicy.PUBLIC_KEYED,
    "/v1/features/{feature_id}/price/snapshot": RoutePolicy.PUBLIC_KEYED,
    "/v1/providers": RoutePolicy.PUBLIC_KEYED,
    "/v1/providers/{provider}/last-sync": RoutePolicy.PUBLIC_KEYED,
    "/v1/public/beaches": RoutePolicy.PUBLIC_KEYED,
    "/v1/public/beaches/map-markers": RoutePolicy.PUBLIC_KEYED,
    "/v1/public/beaches/{feature_id}": RoutePolicy.PUBLIC_KEYED,
    "/v1/public/festivals/map-markers": RoutePolicy.PUBLIC_KEYED,
    "/v1/public/festivals/monthly": RoutePolicy.PUBLIC_KEYED,
    "/v1/public/festivals/{feature_id}": RoutePolicy.PUBLIC_KEYED,
    # -- service — service-to-service surface (X-Kor-Travel-Map-Service-Token).
    "/v1/features/batch": RoutePolicy.SERVICE,
    "/v1/service/cache-targets/{external_system}/{target_key}": RoutePolicy.SERVICE,
    "/v1/service/cache-target-streams/{external_system}": RoutePolicy.SERVICE,
    "/v1/service/cache-target-streams/{external_system}/restore-fences": (RoutePolicy.SERVICE),
    "/v1/service/cache-target-event-claims": RoutePolicy.SERVICE,
    "/v1/service/cache-target-event-acks": RoutePolicy.SERVICE,
    "/v1/service/cache-target-event-nacks": RoutePolicy.SERVICE,
    "/v1/service/cache-target-event-dead-letters/{event_id}": RoutePolicy.SERVICE,
    "/v1/service/cache-target-event-dead-letters/{event_id}/replays": (RoutePolicy.SERVICE),
    "/v1/service/cache-target-reconciliations": RoutePolicy.SERVICE,
    "/v1/service/cache-target-reconciliations/{request_id}/seals": (RoutePolicy.SERVICE),
    "/v1/service/cache-target-reconciliations/{request_id}/completions": (RoutePolicy.SERVICE),
    "/v1/service/cache-target-reconciliations/{request_id}/snapshot": (RoutePolicy.SERVICE),
    "/v1/service/cache-target-snapshots/{external_system}": RoutePolicy.SERVICE,
    # T-VN-32C alias-map DB-to-DB 이관 표면 (ADR-068 전환·복구 경계 read).
    "/v1/service/feature-alias-maps": RoutePolicy.SERVICE,
    "/v1/service/feature-alias-maps/checksum": RoutePolicy.SERVICE,
    # ADR-114 — Valkey transport 현재 상태 read (PinVi 등 service 소비자).
    "/v1/service/transport/fuel-stations": RoutePolicy.SERVICE,
    "/v1/service/transport/fuel-stations/near-batch": RoutePolicy.SERVICE,
    "/v1/service/transport/fuel-stations/{feature_id}": RoutePolicy.SERVICE,
    "/v1/service/transport/fuel-stations/{feature_id}/price-history": RoutePolicy.SERVICE,
    "/v1/service/transport/rest-areas": RoutePolicy.SERVICE,
    "/v1/service/transport/rest-areas/{feature_id}": RoutePolicy.SERVICE,
    "/v1/service/transport/highway-incidents": RoutePolicy.SERVICE,
    "/v1/service/transport/highway-incidents/near-batch": RoutePolicy.SERVICE,
    "/v1/service/transport/highway-incidents/{feature_id}": RoutePolicy.SERVICE,
    "/v1/service/transport/airports": RoutePolicy.SERVICE,
    "/v1/service/transport/airports/{feature_id}": RoutePolicy.SERVICE,
    "/v1/service/transport/status": RoutePolicy.SERVICE,
    # ADR-114 2단계 — Valkey weather 현재·예보·세 구간 요약 read (PinVi 등 service 소비자).
    "/v1/service/weather/locations": RoutePolicy.SERVICE,
    "/v1/service/weather/locations/batch": RoutePolicy.SERVICE,
    "/v1/service/weather/locations/{feature_id}": RoutePolicy.SERVICE,
    "/v1/service/weather/nearest": RoutePolicy.SERVICE,
    "/v1/service/weather/status": RoutePolicy.SERVICE,
    "/v1/service/curation-items/{curation_item_id}/detail-snapshot": RoutePolicy.SERVICE,
    "/v1/service/curation-collections/{collection_id}/detail-snapshot": RoutePolicy.SERVICE,
    "/v1/service/curation-cutover/identity-mappings": RoutePolicy.SERVICE,
    "/v1/service/refresh-requests": RoutePolicy.SERVICE,
    "/v1/service/refresh-requests/{request_id}": RoutePolicy.SERVICE,
    "/v1/service/features/{feature_id}/ai-research": RoutePolicy.SERVICE,
    "/v1/service/admin-features": RoutePolicy.SERVICE,
    "/v1/service/admin-features/{feature_id}": RoutePolicy.SERVICE,
    "/v1/service/feature-requests": RoutePolicy.SERVICE,
    "/v1/service/feature-reference-reconciliations": RoutePolicy.SERVICE,
    "/v1/service/feature-reference-reconciliations/{event_id}/acks": RoutePolicy.SERVICE,
    "/v1/admin/feature-reference-reconciliation-subscriptions": RoutePolicy.OPERATOR,
    # C6c Map-owned cancel-probe service API — generic ServiceToken이 아닌 exact
    # Docker Manager ops:fixture principal을 요구하지만 service artifact에만 노출한다.
    "/v1/ops/contract-fixtures/c6c-cancel-probe/{transaction_id}": RoutePolicy.SERVICE,
    "/v1/ops/contract-fixtures/c6c-cancel-probe/{transaction_id}/finalize": (RoutePolicy.SERVICE),
    # -- operator — feature raw lineage(관측/source). T-VN-05(ADR-073/D-9-1):
    #    raw_data/raw_payload_hash/source_record_key는 공개 detail에서 제거하고
    #    admin BFF 인증 표면으로 이동했다.
    "/v1/features/{feature_id}/sources": RoutePolicy.OPERATOR,
    "/v1/features/{feature_id}/observations/{source_entity_key}/history": (RoutePolicy.OPERATOR),
    # -- operator — admin BFF(trusted proxy secret+actor) 표면.
    "/v1/admin/api-checks/{check_id}": RoutePolicy.OPERATOR,
    "/v1/admin/auth-events": RoutePolicy.OPERATOR,
    "/v1/admin/me": RoutePolicy.OPERATOR,
    "/v1/admin/feature-commands/reconcile": RoutePolicy.OPERATOR,
    "/v1/admin/backups": RoutePolicy.OPERATOR,
    "/v1/admin/backups/{backup_id}": RoutePolicy.OPERATOR,
    "/v1/admin/backups/history": RoutePolicy.OPERATOR,
    "/v1/admin/backups/history/{role}/{backup_id}": RoutePolicy.OPERATOR,
    "/v1/admin/curated-source-rules": RoutePolicy.OPERATOR,
    "/v1/admin/curated-source-rules/{rule_id}": RoutePolicy.OPERATOR,
    "/v1/admin/curated-sources": RoutePolicy.OPERATOR,
    "/v1/admin/curated-sources/{source_id}": RoutePolicy.OPERATOR,
    "/v1/admin/curated-themes": RoutePolicy.OPERATOR,
    "/v1/admin/curated-themes/{theme_id}": RoutePolicy.OPERATOR,
    "/v1/admin/curations": RoutePolicy.OPERATOR,
    "/v1/admin/curations/imports/preview": RoutePolicy.OPERATOR,
    "/v1/admin/curations/import-plans/{import_plan_id}/commit": RoutePolicy.OPERATOR,
    "/v1/admin/curations/import-batches/{import_batch_id}": RoutePolicy.OPERATOR,
    "/v1/admin/curations/import-template.csv": RoutePolicy.OPERATOR,
    "/v1/admin/curations/items/{curation_item_id}/current-import-row": (RoutePolicy.OPERATOR),
    "/v1/admin/curations/link-audit": RoutePolicy.OPERATOR,
    "/v1/admin/curations/quarantine": RoutePolicy.OPERATOR,
    "/v1/admin/curations/quarantine/{collection_id}/items": RoutePolicy.OPERATOR,
    "/v1/admin/curations/quarantine/{collection_id}/reclassify": (RoutePolicy.OPERATOR),
    "/v1/admin/curations/{collection_id}": RoutePolicy.OPERATOR,
    "/v1/admin/curations/{collection_id}/items": RoutePolicy.OPERATOR,
    "/v1/admin/curations/{collection_id}/items/manual-feature": RoutePolicy.OPERATOR,
    "/v1/admin/curations/{collection_id}/items/{curation_item_id}": (RoutePolicy.OPERATOR),
    "/v1/admin/theme-attach-decisions": RoutePolicy.OPERATOR,
    "/v1/admin/theme-feature-candidates": RoutePolicy.OPERATOR,
    "/v1/admin/theme-feature-candidates/{candidate_id}": RoutePolicy.OPERATOR,
    "/v1/admin/theme-feature-candidates/{candidate_id}/transitions": (RoutePolicy.OPERATOR),
    "/v1/admin/theme-feature-candidates/{candidate_id}/promote": (RoutePolicy.OPERATOR),
    "/v1/admin/theme-feature-candidates/{candidate_id}/reject": (RoutePolicy.OPERATOR),
    "/v1/admin/cache-target-event-dead-letters/{event_id}/replays": (RoutePolicy.OPERATOR),
    "/v1/admin/cache-target-reconciliations": RoutePolicy.OPERATOR,
    "/v1/admin/dedup-reviews": RoutePolicy.OPERATOR,
    "/v1/admin/dedup-reviews/{review_id}": RoutePolicy.OPERATOR,
    "/v1/admin/enrichment-reviews": RoutePolicy.OPERATOR,
    "/v1/admin/enrichment-reviews/{review_id}": RoutePolicy.OPERATOR,
    "/v1/admin/ai-research": RoutePolicy.OPERATOR,
    "/v1/admin/ai-research/{feature_id}": RoutePolicy.OPERATOR,
    "/v1/admin/ai-research/{feature_id}/refresh": RoutePolicy.OPERATOR,
    "/v1/admin/ai-research/{feature_id}/photos/{photo_id}": RoutePolicy.OPERATOR,
    "/v1/admin/features": RoutePolicy.OPERATOR,
    "/v1/admin/feature-requests/{request_id}": RoutePolicy.OPERATOR,
    "/v1/admin/feature-requests": RoutePolicy.OPERATOR,
    "/v1/admin/feature-requests/{request_id}/approve": RoutePolicy.OPERATOR,
    "/v1/admin/feature-requests/{request_id}/reject": RoutePolicy.OPERATOR,
    "/v1/admin/manual-provider-dedup-cases": RoutePolicy.OPERATOR,
    "/v1/admin/manual-provider-dedup-cases/{case_id}": RoutePolicy.OPERATOR,
    "/v1/admin/manual-provider-dedup-cases/{case_id}/decisions": RoutePolicy.OPERATOR,
    "/v1/admin/features/in-bounds": RoutePolicy.OPERATOR,
    "/v1/admin/features/dedup-reviews": RoutePolicy.OPERATOR,
    "/v1/admin/features/dedup-reviews/{review_id}": RoutePolicy.OPERATOR,
    "/v1/admin/features/enrichment-reviews": RoutePolicy.OPERATOR,
    "/v1/admin/features/enrichment-reviews/{review_id}": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}/creation-provenance": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}/revision": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}/state": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}/state/reactivate": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}/state/transitions": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}/field-overrides": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}/field-overrides/revoke": RoutePolicy.OPERATOR,
    "/v1/admin/features/{feature_id}/price": RoutePolicy.OPERATOR,
    "/v1/admin/files": RoutePolicy.OPERATOR,
    "/v1/admin/files/rescan": RoutePolicy.OPERATOR,
    "/v1/admin/files/summary": RoutePolicy.OPERATOR,
    "/v1/admin/files/{file_id}": RoutePolicy.OPERATOR,
    "/v1/admin/files/{file_id}/events": RoutePolicy.OPERATOR,
    "/v1/admin/files/{file_id}/purge": RoutePolicy.OPERATOR,
    "/v1/admin/issues": RoutePolicy.OPERATOR,
    "/v1/admin/issues/{issue_id}": RoutePolicy.OPERATOR,
    "/v1/admin/offline-uploads": RoutePolicy.OPERATOR,
    "/v1/admin/offline-uploads/{upload_id}": RoutePolicy.OPERATOR,
    "/v1/admin/offline-uploads/{upload_id}/load": RoutePolicy.OPERATOR,
    "/v1/admin/offline-uploads/{upload_id}/preview": RoutePolicy.OPERATOR,
    "/v1/admin/offline-uploads/{upload_id}/validate": RoutePolicy.OPERATOR,
    "/v1/admin/offline-uploads/{upload_id}/validation": RoutePolicy.OPERATOR,
    "/v1/admin/poi-cache-targets": RoutePolicy.OPERATOR,
    "/v1/admin/poi-cache-targets/{external_system}/{target_key}": (RoutePolicy.OPERATOR),
    "/v1/admin/public-api-keys": RoutePolicy.OPERATOR,
    "/v1/admin/public-api-keys/{public_api_key_id}/revoke": RoutePolicy.OPERATOR,
    # Retired restore URI도 router 조립 뒤 policy matrix의 인증 검사를 받아야 한다.
    # OpenAPI에는 숨기지만, 인증된 operator에게만 compatibility 410을 반환한다.
    "/v1/admin/restore/{backup_id}": RoutePolicy.OPERATOR,
    "/v1/admin/restore/{backup_id}/swap": RoutePolicy.OPERATOR,
    # -- operator — canonical ops datasets/pipeline (BFF 또는 ops principal).
    "/v1/ops/datasets": RoutePolicy.OPERATOR,
    "/v1/ops/datasets/{provider_dataset_id:int}": RoutePolicy.OPERATOR,
    "/v1/ops/datasets/{provider_dataset_id:int}/preview": RoutePolicy.OPERATOR,
    "/v1/ops/datasets/refresh-policy": RoutePolicy.OPERATOR,
    "/v1/ops/rest-area-food/review": RoutePolicy.OPERATOR,
    # -- operator — geo 릴리스 재지오코딩 계획(ADR-109 결정 8, T-GR-04).
    "/v1/ops/geo-releases": RoutePolicy.OPERATOR,
    "/v1/ops/geo-releases/detect": RoutePolicy.OPERATOR,
    "/v1/ops/geo-releases/{plan_id}": RoutePolicy.OPERATOR,
    "/v1/ops/geo-releases/{plan_id}/items/{position}/skip": RoutePolicy.OPERATOR,
    "/v1/ops/geo-releases/{plan_id}/replan": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/dagster-summary": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/dagster-runs": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/dagster-runs/{run_id:path}": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/events": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/executions": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/executions/import_job/{execution_id}/cancel": (RoutePolicy.OPERATOR),
    "/v1/ops/pipeline/executions/update_request/{execution_id}/cancel": (RoutePolicy.OPERATOR),
    "/v1/ops/pipeline/executions/{kind}/{execution_id}": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/overview": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/prechecks/mois-source-sync": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/requests": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/requests/preview": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/requests/{request_id}/run-now": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/schedules": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/schedules/{schedule_name}": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/schedules/{schedule_name}/claims/{command_id}/resolve": (
        RoutePolicy.OPERATOR
    ),
    "/v1/ops/pipeline/schedules/{schedule_name}/commands": RoutePolicy.OPERATOR,
    "/v1/ops/cache-target-streams": RoutePolicy.OPERATOR,
    "/v1/ops/cache-target-event-dead-letters": RoutePolicy.OPERATOR,
    "/v1/ops/cache-target-event-dead-letters/{event_id}": RoutePolicy.OPERATOR,
    "/v1/ops/cache-target-operations/{operation_id}": RoutePolicy.OPERATOR,
    # -- operator — 공용 운영 실시간 채널(kor-travel-common ops.live, ADR-022).
    "/v1/ops/live": RoutePolicy.OPERATOR,
    "/v1/ops/live/events": RoutePolicy.OPERATOR,
    "/v1/ops/capabilities": RoutePolicy.OPERATOR,
    # 공용 읽기 router(parity §3.5) — Map reader. 데이터셋 신선도는 옛 그리드와 경로가 겹쳐
    # ``/freshness`` 아래에 둔다(PinVi 이관 뒤 합친다).
    "/v1/ops/dagster/runs/{run_id}": RoutePolicy.OPERATOR,
    "/v1/ops/dagster/schedules": RoutePolicy.OPERATOR,
    "/v1/ops/work-items": RoutePolicy.OPERATOR,
    "/v1/ops/work-items/{kind}/{item_id}": RoutePolicy.OPERATOR,
    "/v1/ops/work-items/{kind}/{item_id}/events": RoutePolicy.OPERATOR,
    "/v1/ops/freshness/datasets": RoutePolicy.OPERATOR,
    "/v1/ops/freshness/datasets/{dataset_key}": RoutePolicy.OPERATOR,
    "/v1/ops/pipeline/request-actions": RoutePolicy.OPERATOR,
    "/v1/ops/failures": RoutePolicy.OPERATOR,
    "/v1/ops/failures/{signature}": RoutePolicy.OPERATOR,
    # -- operator — 공용 운영 동작(common ActionStore, 설계 §4.9). 역할은 동작마다 다시 본다.
    "/v1/ops/actions": RoutePolicy.OPERATOR,
    "/v1/ops/actions/{action_id}": RoutePolicy.OPERATOR,
    "/v1/ops/actions/{action_id}/recover": RoutePolicy.OPERATOR,
    "/v1/ops/actions/{action_id}/resolve": RoutePolicy.OPERATOR,
    # -- operator — 존치 ops 관측 read(BFF 또는 ops:read principal).
    "/v1/ops/metrics": RoutePolicy.OPERATOR,
    "/v1/ops/resources": RoutePolicy.OPERATOR,
    # 옛 로그 두 경로 — PinVi 이전 전까지의 deprecated 별칭(각각 ``ops:logs``·``ops:read``).
    "/v1/ops/system-logs": RoutePolicy.OPERATOR,
    "/v1/ops/api-call-logs": RoutePolicy.OPERATOR,
    # -- operator — 공용 운영 콘솔 로그·타임라인·호출(§4.8, scope는 endpoint 의존성).
    "/v1/ops/logs": RoutePolicy.OPERATOR,
    "/v1/ops/timeline/{request_id}": RoutePolicy.OPERATOR,
    "/v1/ops/calls/outbound": RoutePolicy.OPERATOR,
    "/v1/ops/calls/inbound": RoutePolicy.OPERATOR,
    "/v1/ops/calls/{call_id}": RoutePolicy.OPERATOR,
    "/v1/ops/dedup-reviews": RoutePolicy.OPERATOR,
    "/v1/ops/consistency/reports": RoutePolicy.OPERATOR,
    "/v1/ops/consistency/issues": RoutePolicy.OPERATOR,
    "/v1/ops/health-deep": RoutePolicy.OPERATOR,
}


#: 배선≠정책이 허용되는 유일한 목록. T-VN-03 clean-cut 뒤 예외는 0건이다.
KNOWN_WIRING_EXCEPTIONS: tuple[WiringException, ...] = ()


# ---------------------------------------------------------------------------
# FastAPI 버전 견고 route 열거
# ---------------------------------------------------------------------------


def _iter_flattened_routes(app: FastAPI) -> Iterator[Any]:
    """lazy ``_IncludedRouter``를 해석한 route 열거 (버전 견고).

    FastAPI 0.136+에서는 OpenAPI 생성기와 같은 공개 helper
    ``iter_route_contexts``를 사용하고, 구버전은 ``app.router.routes``가 이미
    구체 route라 그대로 낸다.
    """

    try:
        from fastapi.routing import iter_route_contexts
    except ImportError:  # pragma: no cover — fastapi<0.136 하위호환 경로.
        yield from app.router.routes
        return
    yield from iter_route_contexts(app.router.routes)


def _observed_enforcement(dependant: Any) -> tuple[str, ...]:
    """route dependant 트리에서 알려진 enforcing dependency를 수집한다."""

    observed: set[str] = set()
    stack = list(getattr(dependant, "dependencies", []) or [])
    while stack:
        dependency = stack.pop()
        call = getattr(dependency, "call", None)
        if call is not None and call in _ENFORCEMENT_BY_CALLABLE:
            observed.add(_ENFORCEMENT_BY_CALLABLE[call])
        stack.extend(getattr(dependency, "dependencies", []) or [])
    return tuple(sorted(observed))


def _inline_enforcement(entry: Any, *, is_websocket: bool) -> tuple[str, ...]:
    """router 의존성 없이 endpoint 안에서 인증하는 route — common ops live WS 하나뿐이다."""

    if not is_websocket:
        return ()
    resolved = getattr(entry, "starlette_route", None) or entry
    original = getattr(entry, "original_route", entry)
    endpoint = getattr(resolved, "endpoint", None) or getattr(original, "endpoint", None)
    if getattr(endpoint, "__module__", None) == _COMMON_LIVE_MODULE:
        return (_COMMON_LIVE_TICKET_ENFORCEMENT,)
    return ()


def _resolve_route(
    entry: Any,
) -> tuple[str | None, str | None, tuple[str, ...], bool, bool, Any]:
    """평탄화 entry를 path/method/schema 포함 여부/dependant로 해석한다.

    FastAPI 0.136+의 ``RouteContext``는 WebSocket/plain route의 해석 결과를
    ``starlette_route``에 담고(``path`` 필드는 비어 있음), APIRoute는 context
    자체가 해석된 path/dependant를 가진다. 구버전의 구체 route는 두 getattr이
    모두 자기 자신으로 떨어진다.
    """

    resolved = getattr(entry, "starlette_route", None) or entry
    original = getattr(entry, "original_route", entry)
    path = getattr(resolved, "path", None) or getattr(original, "path", None)
    schema_path = getattr(resolved, "path_format", None) or path
    is_websocket = isinstance(original, APIWebSocketRoute | WebSocketRoute)
    methods_value = getattr(resolved, "methods", None)
    methods = tuple(sorted(methods_value)) if methods_value else ()
    include_in_schema = bool(getattr(resolved, "include_in_schema", False))
    dependant = getattr(resolved, "dependant", None)
    if dependant is None:
        dependant = getattr(original, "dependant", None)
    return path, schema_path, methods, is_websocket, include_in_schema, dependant


def _registry_for_app(app: FastAPI) -> dict[str, RoutePolicy]:
    """정적 registry + settings 파생 entry(`/metrics` 경로)를 결합한다."""

    registry = dict(ROUTE_POLICIES)
    settings = getattr(app.state, "settings", None)
    if settings is not None and settings.prometheus_metrics_enabled:
        metrics_path = settings.prometheus_metrics_path
        existing = registry.get(metrics_path)
        if existing is not None and existing is not RoutePolicy.METRICS:
            raise RoutePolicyError(
                "prometheus_metrics_path collides with a route already classified "
                f"as {existing.value}: {metrics_path}"
            )
        registry[metrics_path] = RoutePolicy.METRICS
    return registry


def build_route_policy_matrix(app: FastAPI) -> tuple[RoutePolicyMatrixRow, ...]:
    """조립된 app의 전 HTTP/WS route를 분류한 matrix를 데이터로 생성한다.

    registry에 없는 route가 하나라도 있으면 ``RoutePolicyError``를 던진다
    (ADR-066 결정 1 — 미분류 route는 앱 구성 검사와 CI를 실패시킨다).
    """

    registry = _registry_for_app(app)
    rows: list[RoutePolicyMatrixRow] = []
    unclassified: list[str] = []
    for entry in _iter_flattened_routes(app):
        (
            path,
            schema_path,
            methods,
            is_websocket,
            include_in_schema,
            dependant,
        ) = _resolve_route(entry)
        if path is None:
            unclassified.append(f"<no path: {type(entry).__name__}>")
            continue
        policy = registry.get(path)
        if policy is None:
            unclassified.append(path)
            continue
        rows.append(
            RoutePolicyMatrixRow(
                path=path,
                schema_path=schema_path or path,
                methods=methods,
                is_websocket=is_websocket,
                include_in_schema=include_in_schema,
                policy=policy,
                observed_enforcement=_observed_enforcement(dependant)
                + _inline_enforcement(entry, is_websocket=is_websocket),
            )
        )
    if unclassified:
        raise RoutePolicyError(
            "unclassified routes found — add each route to "
            "kortravelmap.api.route_policy.ROUTE_POLICIES with exactly one of "
            "public-unauthenticated/public-keyed/service/operator/debug/metrics "
            "(ADR-066 D-1): " + ", ".join(sorted(set(unclassified)))
        )
    return tuple(sorted(rows, key=lambda row: row.path))


def assert_routes_classified(app: FastAPI) -> None:
    """앱 구성 검사 — 미분류 route가 있으면 조립 시점에 실패한다."""

    build_route_policy_matrix(app)


def _wiring_satisfied(row: RoutePolicyMatrixRow) -> bool:
    """관측된 enforcing dependency가 정책 요구를 충족하는지 판정한다.

    - ``public-unauthenticated``/``debug``: 앱 인증 dependency가 없어야 한다.
      (debug의 enforcing 경계는 dependency가 아니라 production-off다.
      ``/docs``·``/redoc``은 ``is_production``으로, ``/v1/debug`` 표면은
      ``app._assert_no_production_debug_surface``의 기동 거부로 막는다.)
    - ``public-keyed``: ``require_public_api_key``.
    - ``service``: ``require_service_token`` 또는 fixture 전용
      ``require_ops_fixture_principal``.
    - ``operator``: admin BFF·ops principal·ops-live ticket 중 하나 이상.
    - ``metrics``: ``require_metrics_token``.
    """

    observed = set(row.observed_enforcement)
    if row.policy in (RoutePolicy.PUBLIC_UNAUTHENTICATED, RoutePolicy.DEBUG):
        return not observed
    if row.policy is RoutePolicy.PUBLIC_KEYED:
        return "require_public_api_key" in observed
    if row.policy is RoutePolicy.SERVICE:
        return bool(
            observed
            & {
                "require_pinvi_ai_research_service_principal",
                "require_pinvi_admin_features_read_service_principal",
                "require_service_token",
                "require_cache_target_service_principal",
                "require_curation_cutover_service_principal",
                "require_curation_snapshot_service_principal",
                "require_feature_request_service_principal",
                "require_feature_reference_reconciliation_read_service_principal",
                "require_feature_reference_reconciliation_ack_service_principal",
                "require_ops_fixture_principal",
            }
        )
    if row.policy is RoutePolicy.OPERATOR:
        return bool(observed & _OPERATOR_ENFORCEMENTS)
    if row.policy is RoutePolicy.METRICS:
        return "require_metrics_token" in observed
    raise RoutePolicyError(f"unknown route policy: {row.policy!r}")  # pragma: no cover


def _role_override_problems(matrix: tuple[RoutePolicyMatrixRow, ...]) -> list[str]:
    """``ADMIN_ROLE_OVERRIDES``가 실제 ``operator`` route·method만 가리키는지 확인한다."""

    mounted = {row.path for row in matrix}
    operator_methods: dict[str, set[str]] = {}
    for row in matrix:
        if row.policy is RoutePolicy.OPERATOR:
            operator_methods.setdefault(row.path, set()).update(row.methods)
    # admin router를 끈 profile에서는 검사할 route가 없다 — 같은 prefix route가 있을 때만 본다.
    admin_mounted = any(path.startswith("/v1/admin/") for path in mounted)
    return [
        f"{method} {path}: ADMIN_ROLE_OVERRIDES entry does not match an operator route "
        "— remove or fix the role override"
        for method, path in sorted(ADMIN_ROLE_OVERRIDES)
        if (path in mounted or admin_mounted)
        and method not in operator_methods.get(path, set())
    ]


def assert_route_policy_wiring(app: FastAPI) -> tuple[RoutePolicyMatrixRow, ...]:
    """정책-배선 일치를 검증하고 matrix를 반환한다 (CI gate).

    ``KNOWN_WIRING_EXCEPTIONS``에 있는 route만 불일치가 허용되며, 소유 task가
    gap을 닫아 배선이 정책을 충족하게 되면 stale entry로 실패해 ledger 제거를
    강제한다.
    """

    matrix = build_route_policy_matrix(app)
    exceptions_by_path = {entry.path: entry for entry in KNOWN_WIRING_EXCEPTIONS}
    problems: list[str] = _role_override_problems(matrix)
    for row in matrix:
        satisfied = _wiring_satisfied(row)
        exception = exceptions_by_path.get(row.path)
        if exception is not None:
            # ledger는 읽기 전용 gap만 임시 면제한다. ledger된 경로 아래 무인증
            # MUTATION이 T-VN-03 배선 전에 조용히 면제되는 것을 막는다 — 현재
            # ledger 항목은 전부 GET-only ops/curated read다.
            non_get_methods = set(row.methods) - {"GET", "HEAD"}
            if non_get_methods:
                problems.append(
                    f"{row.path}: KNOWN_WIRING_EXCEPTIONS may only exempt read-only "
                    f"routes but this route exposes {sorted(non_get_methods)!r} — "
                    "a non-GET method must not be ledger-exempted; wire the "
                    "enforcing dependency instead"
                )
            if satisfied:
                problems.append(
                    f"{row.path}: KNOWN_WIRING_EXCEPTIONS entry is stale — "
                    f"{exception.owner} closed this gap; remove the ledger entry"
                )
            continue
        if not satisfied:
            problems.append(
                f"{row.path}: policy {row.policy.value} is not enforced by the "
                f"observed dependencies {list(row.observed_enforcement)!r} — "
                "wire the enforcing dependency or add a KNOWN_WIRING_EXCEPTIONS "
                "entry with the owning task"
            )
    if problems:
        raise RoutePolicyError("route policy wiring mismatch (ADR-066 D-1): " + "; ".join(problems))
    return matrix
