"""네트워크 재시도 가능한 command의 정적 멱등성 분류 정본.

새 POST/PUT/PATCH/DELETE operation은 이 registry에 명시적으로 추가해야 한다.
``DOMAIN_LEDGER`` 항목은 인증 actor와 UUID ``Idempotency-Key``를 사용하는 공통
ledger에 결합한다. 나머지 항목은 이미 가진 더 강한 식별 경계나 비재시도 근거를
코드로 고정한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

__all__ = [
    "COMMAND_REGISTRY",
    "CommandPolicy",
    "CommandPolicyKind",
    "OperationKey",
    "command_policy",
]

OperationKey = tuple[str, str]


class CommandPolicyKind(StrEnum):
    """OpenAPI write operation의 재시도 계약."""

    DOMAIN_LEDGER = "domain-ledger"
    SPECIALIZED_LEDGER = "specialized-ledger"
    RESOURCE_CONDITIONAL = "resource-conditional"
    NON_RETRYABLE = "non-retryable"
    QUERY = "query"


@dataclass(frozen=True, slots=True)
class CommandPolicy:
    """한 write operation의 멱등성 소유권."""

    kind: CommandPolicyKind
    reason: str
    operation: str | None = None
    success_status: int | None = None
    replay_headers: tuple[str, ...] = ()
    fingerprint_headers: tuple[str, ...] = ()
    fingerprint_version: int = 1
    transaction_isolation: str | None = None

    def __post_init__(self) -> None:
        if self.fingerprint_version not in {1, 2}:
            raise ValueError("unsupported command fingerprint version")
        if self.fingerprint_version != 1 and self.kind is not CommandPolicyKind.DOMAIN_LEDGER:
            raise ValueError("only domain ledger commands may use versioned fingerprints")
        if self.kind in {
            CommandPolicyKind.DOMAIN_LEDGER,
            CommandPolicyKind.SPECIALIZED_LEDGER,
        }:
            if self.operation is None:
                raise ValueError(f"{self.kind.value} policy requires operation")
        elif self.operation is not None:
            raise ValueError(f"{self.kind.value} policy must not declare operation")
        if self.kind is CommandPolicyKind.DOMAIN_LEDGER:
            if self.success_status is None:
                raise ValueError("domain-ledger policy requires success_status")
            unsupported = set(self.replay_headers) - {
                "ETag",
                "Location",
                "Retry-After",
                "Idempotency-Replayed",
            }
            if unsupported:
                raise ValueError(f"unsupported terminal response headers: {sorted(unsupported)}")
            unsupported_fingerprint_headers = set(self.fingerprint_headers) - {
                "If-Match",
                "If-None-Match",
            }
            if unsupported_fingerprint_headers:
                raise ValueError(
                    f"unsupported fingerprint headers: {sorted(unsupported_fingerprint_headers)}"
                )
            if self.transaction_isolation not in {
                None,
                "read-committed",
                "serializable",
            }:
                raise ValueError(
                    f"unsupported domain transaction isolation: {self.transaction_isolation}"
                )
        elif (
            self.success_status is not None
            or self.replay_headers
            or self.fingerprint_headers
            or self.transaction_isolation is not None
        ):
            raise ValueError(
                f"{self.kind.value} policy must not declare terminal response contract"
            )


def _domain(
    operation: str,
    reason: str,
    *,
    success_status: int = 200,
    replay_headers: tuple[str, ...] = (),
    fingerprint_headers: tuple[str, ...] = (),
    fingerprint_version: int = 1,
    transaction_isolation: str | None = None,
) -> CommandPolicy:
    return CommandPolicy(
        kind=CommandPolicyKind.DOMAIN_LEDGER,
        operation=operation,
        reason=reason,
        success_status=success_status,
        replay_headers=replay_headers,
        fingerprint_headers=fingerprint_headers,
        fingerprint_version=fingerprint_version,
        transaction_isolation=transaction_isolation,
    )


def _specialized(operation: str, reason: str) -> CommandPolicy:
    return CommandPolicy(
        kind=CommandPolicyKind.SPECIALIZED_LEDGER,
        operation=operation,
        reason=reason,
    )


def _resource(reason: str) -> CommandPolicy:
    return CommandPolicy(kind=CommandPolicyKind.RESOURCE_CONDITIONAL, reason=reason)


def _non_retryable(reason: str) -> CommandPolicy:
    return CommandPolicy(kind=CommandPolicyKind.NON_RETRYABLE, reason=reason)


def _query(reason: str) -> CommandPolicy:
    return CommandPolicy(kind=CommandPolicyKind.QUERY, reason=reason)


_MUTATION_RESULT = "응답 유실 뒤 같은 actor가 terminal 결과를 재생해야 하는 mutation"
_DESTRUCTIVE_RESULT = "파괴적 side effect를 응답 유실 뒤 다시 실행하지 않아야 하는 command"

_COMMAND_REGISTRY: Final[dict[OperationKey, CommandPolicy]] = {
    ("POST", "/v1/admin/api-checks/{check_id}"): _query(
        "관리자 연결 점검은 등록된 읽기 전용 질의만 실행한다.",
    ),
    ("POST", "/v1/admin/auth-events"): _domain(
        "admin.auth-event.create",
        "감사 event append 중복을 actor-scoped terminal 결과로 억제",
    ),
    ("POST", "/v1/admin/backups"): _domain(
        "admin.backup.create",
        _DESTRUCTIVE_RESULT,
    ),
    ("DELETE", "/v1/admin/backups/{backup_id}"): _domain(
        "admin.backup.delete",
        _DESTRUCTIVE_RESULT,
    ),
    # ledger 유일성은 라우트 단위다 — claim은 ``(actor, operation,
    # Idempotency-Key)``로 잠기므로 서로 다른 라우트가 이름을 공유하면 한 actor의
    # 같은 키가 **다른 라우트의** terminal 결과로 replay된다. 내부 writer가
    # field override로 통일된 것과 무관하게 이름은 라우트별로 갈라 둔다
    # (admin UI의 idempotency slot 이름도 이 이름을 그대로 쓴다).
    ("POST", "/v1/service/features/{feature_id}/ai-research"): _resource(
        "장소 정본 키의 유일 제약으로 기존 요청을 그대로 반환한다."
    ),
    ("PATCH", "/v1/admin/ai-research/{feature_id}"): _resource(
        "If-Match로 조사 결과의 수동 편집을 보호한다."
    ),
    ("DELETE", "/v1/admin/ai-research/{feature_id}"): _resource(
        "If-Match로 조사 행과 종속 사진 삭제를 보호한다."
    ),
    ("DELETE", "/v1/admin/ai-research/{feature_id}/photos/{photo_id}"): _resource(
        "If-Match로 조사 행에 속한 사진 삭제를 보호한다."
    ),
    ("POST", "/v1/admin/ai-research/{feature_id}/refresh"): _resource(
        "If-Match로 기존 요청의 재조사 상태 전이를 보호한다."
    ),
    ("POST", "/v1/admin/features"): _domain(
        "admin.feature.create.manual-v1",
        _MUTATION_RESULT,
        success_status=201,
        replay_headers=("ETag", "Location"),
        transaction_isolation="read-committed",
    ),
    ("POST", "/v1/service/feature-requests"): _domain(
        "service.feature-request.submit.v1",
        "외부 Feature 요청을 immutable queue receipt로 한 번만 등록",
        success_status=201,
        transaction_isolation="read-committed",
    ),
    ("POST", "/v1/service/feature-reference-reconciliations/{event_id}/acks"): _domain(
        "service.feature-reference-reconciliation.ack.v1",
        "Feature 참조 reconciliation ACK evidence를 한 번만 기록",
        replay_headers=("Idempotency-Replayed",),
        transaction_isolation="read-committed",
    ),
    ("POST", "/v1/admin/feature-reference-reconciliation-subscriptions"): _domain(
        "admin.feature-reference-reconciliation-subscription.provision.v1",
        _MUTATION_RESULT,
        replay_headers=("Idempotency-Replayed",),
        transaction_isolation="read-committed",
    ),
    ("POST", "/v1/admin/manual-provider-dedup-cases/{case_id}/decisions"): _domain(
        "admin.manual-provider-dedup-case.resolve.v1",
        _MUTATION_RESULT,
        transaction_isolation="read-committed",
    ),
    ("POST", "/v1/admin/feature-requests/{request_id}/approve"): _domain(
        "admin.feature-request.approve.v1",
        _MUTATION_RESULT,
        # exact claim winner도 queue terminal result로 보존한다. transport 409을
        # raise하면 outer ledger transaction이 rollback되므로, 승인 결과는 200과
        # data.status(approved/exact_conflict)로 명시한다.
        success_status=200,
        replay_headers=("ETag", "Location"),
        transaction_isolation="read-committed",
    ),
    ("POST", "/v1/admin/feature-requests/{request_id}/reject"): _domain(
        "admin.feature-request.reject.v1",
        _MUTATION_RESULT,
        transaction_isolation="read-committed",
    ),
    ("POST", "/v1/admin/features/{feature_id}/field-overrides"): _domain(
        "admin.feature.override.author",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
    ),
    ("POST", "/v1/admin/features/{feature_id}/field-overrides/revoke"): _domain(
        "admin.feature.override.revoke",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
    ),
    ("POST", "/v1/admin/feature-commands/reconcile"): _specialized(
        "admin.feature.command.reconcile-v1",
        "원래 actor/operation/key 잠금과 원장으로 terminal/pending/부재 중단을 영속 판정한다.",
    ),
    ("PATCH", "/v1/admin/features/{feature_id}"): _domain(
        "admin.feature.patch",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        fingerprint_version=2,
    ),
    ("DELETE", "/v1/admin/features/{feature_id}"): _domain(
        "admin.feature.delete",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
    ),
    ("PATCH", "/v1/admin/features/{feature_id}/state"): _domain(
        "admin.feature.state",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
    ),
    ("POST", "/v1/admin/features/{feature_id}/state/reactivate"): _domain(
        "admin.feature.state.reactivate",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
    ),
    ("POST", "/v1/admin/curated-themes"): _domain(
        "admin.curated-theme.create",
        _MUTATION_RESULT,
        success_status=201,
        replay_headers=("ETag",),
        transaction_isolation="serializable",
    ),
    ("PATCH", "/v1/admin/curated-themes/{theme_id}"): _domain(
        "admin.curated-theme.patch",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    ("DELETE", "/v1/admin/curated-themes/{theme_id}"): _domain(
        "admin.curated-theme.archive",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    ("POST", "/v1/admin/curated-sources"): _domain(
        "admin.curated-source.create",
        _MUTATION_RESULT,
        success_status=201,
        replay_headers=("ETag",),
        transaction_isolation="serializable",
    ),
    ("PATCH", "/v1/admin/curated-sources/{source_id}"): _domain(
        "admin.curated-source.patch",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    ("DELETE", "/v1/admin/curated-sources/{source_id}"): _domain(
        "admin.curated-source.archive",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    ("POST", "/v1/admin/curated-source-rules"): _domain(
        "admin.curated-source-rule.create",
        _MUTATION_RESULT,
        success_status=201,
        replay_headers=("ETag",),
        transaction_isolation="serializable",
    ),
    (
        "PATCH",
        "/v1/admin/curated-source-rules/{rule_id}",
    ): _domain(
        "admin.curated-source-rule.patch",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    (
        "DELETE",
        "/v1/admin/curated-source-rules/{rule_id}",
    ): _domain(
        "admin.curated-source-rule.archive",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    ("POST", "/v1/admin/curations/imports/preview"): _domain(
        "admin.curation-import.preview",
        _DESTRUCTIVE_RESULT,
        success_status=201,
        replay_headers=("ETag",),
        transaction_isolation="serializable",
    ),
    ("POST", "/v1/admin/curations/import-plans/{import_plan_id}/commit"): _domain(
        "admin.curation.import",
        _DESTRUCTIVE_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    ("POST", "/v1/admin/curations"): _domain(
        "admin.curation-collection.create",
        _MUTATION_RESULT,
        success_status=201,
        replay_headers=("ETag",),
        transaction_isolation="serializable",
    ),
    ("PATCH", "/v1/admin/curations/{collection_id}"): _domain(
        "admin.curation-collection.patch",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    ("DELETE", "/v1/admin/curations/{collection_id}"): _domain(
        "admin.curation-collection.archive",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    ("POST", "/v1/admin/curations/{collection_id}/items"): _domain(
        "admin.curation-item.create",
        _MUTATION_RESULT,
        success_status=201,
        replay_headers=("ETag",),
        transaction_isolation="serializable",
    ),
    (
        "POST",
        "/v1/admin/curations/{collection_id}/items/manual-feature",
    ): _domain(
        "admin.curation-item.create.manual-feature-v1",
        "manual Feature와 curation item을 하나의 SERIALIZABLE terminal 결과로 봉인",
        success_status=201,
        replay_headers=("ETag",),
        transaction_isolation="serializable",
    ),
    (
        "PATCH",
        "/v1/admin/curations/{collection_id}/items/{curation_item_id}",
    ): _domain(
        "admin.curation-item.patch",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    (
        "DELETE",
        "/v1/admin/curations/{collection_id}/items/{curation_item_id}",
    ): _domain(
        "admin.curation-item.archive",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    (
        "POST",
        "/v1/admin/theme-feature-candidates/{candidate_id}/promote",
    ): _domain(
        "admin.theme-feature-candidate.promote",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    (
        "POST",
        "/v1/admin/theme-feature-candidates/{candidate_id}/reject",
    ): _domain(
        "admin.theme-feature-candidate.reject",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    (
        "POST",
        "/v1/admin/curations/quarantine/{collection_id}/reclassify",
    ): _domain(
        "admin.curation-quarantine.reclassify",
        _MUTATION_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
        transaction_isolation="serializable",
    ),
    (
        "PATCH",
        "/v1/admin/features/dedup-reviews/{review_id}",
    ): _domain("admin.dedup-review.decide", _MUTATION_RESULT),
    (
        "PATCH",
        "/v1/admin/features/enrichment-reviews/{review_id}",
    ): _domain("admin.enrichment-review.decide", _MUTATION_RESULT),
    ("POST", "/v1/admin/files/rescan"): _domain(
        "admin.managed-file.rescan",
        _MUTATION_RESULT,
    ),
    ("POST", "/v1/admin/files/{file_id}/purge"): _domain(
        "admin.managed-file.purge",
        _DESTRUCTIVE_RESULT,
    ),
    ("PATCH", "/v1/admin/issues/{issue_id}"): _domain(
        "admin.issue.patch",
        _MUTATION_RESULT,
    ),
    ("POST", "/v1/admin/offline-uploads"): _domain(
        "admin.offline-upload.create",
        _DESTRUCTIVE_RESULT,
        success_status=201,
    ),
    ("DELETE", "/v1/admin/offline-uploads/{upload_id}"): _domain(
        "admin.offline-upload.delete",
        _DESTRUCTIVE_RESULT,
    ),
    (
        "POST",
        "/v1/admin/offline-uploads/{upload_id}/validate",
    ): _domain("admin.offline-upload.validate", _DESTRUCTIVE_RESULT),
    (
        "POST",
        "/v1/admin/offline-uploads/{upload_id}/load",
    ): _domain("admin.offline-upload.load", _DESTRUCTIVE_RESULT),
    (
        "POST",
        "/v1/admin/public-api-keys/{public_api_key_id}/revoke",
    ): _domain("admin.public-api-key.revoke", _DESTRUCTIVE_RESULT),
    ("POST", "/v1/admin/public-api-keys"): _non_retryable(
        "key 원문은 최초 응답에서만 노출하며 terminal ledger에 secret을 저장하지 않음"
    ),
    (
        "PUT",
        "/v1/admin/poi-cache-targets/{external_system}/{target_key}",
    ): _resource("복합 자연키 resource replacement와 generation lock이 재시도 경계"),
    (
        "DELETE",
        "/v1/admin/poi-cache-targets/{external_system}/{target_key}",
    ): _resource("If-Match generation precondition이 stale 재시도를 차단"),
    (
        "POST",
        "/v1/admin/cache-target-event-dead-letters/{event_id}/replays",
    ): _domain(
        "admin.cache-target-dead-letter.replay",
        _DESTRUCTIVE_RESULT,
        success_status=202,
        replay_headers=("Location", "Retry-After"),
        fingerprint_headers=("If-Match",),
    ),
    ("POST", "/v1/admin/cache-target-reconciliations"): _domain(
        "admin.cache-target-reconciliation.request",
        _DESTRUCTIVE_RESULT,
        success_status=202,
        replay_headers=("Location", "Retry-After"),
    ),
    ("PUT", "/v1/ops/datasets/refresh-policy"): _resource(
        "provider+dataset resource replacement와 revision precondition이 경계"
    ),
    (
        "POST",
        "/v1/ops/pipeline/executions/import_job/{execution_id}/cancel",
    ): _specialized(
        "pipeline-cancellation.import-job",
        "pipeline cancellation attempt/member/run journal이 terminal 상태를 소유",
    ),
    (
        "POST",
        "/v1/ops/pipeline/executions/update_request/{execution_id}/cancel",
    ): _specialized(
        "pipeline-cancellation.update-request",
        "pipeline cancellation attempt/member/run journal이 terminal 상태를 소유",
    ),
    (
        "PUT",
        "/v1/ops/contract-fixtures/c6c-cancel-probe/{transaction_id}",
    ): _resource("transaction_id가 Map 소유 cancel-probe fixture resource와 멱등 ensure를 식별"),
    (
        "POST",
        "/v1/ops/contract-fixtures/c6c-cancel-probe/{transaction_id}/finalize",
    ): _resource(
        "consumed fixture와 canonical cancellation_id의 단조 finalization 전이가 재시도 경계"
    ),
    ("POST", "/v1/ops/pipeline/requests"): _specialized(
        "feature-update.request",
        "ops.feature_update_request_idempotency가 actor/key/body/result를 소유",
    ),
    (
        "PATCH",
        "/v1/ops/pipeline/schedules/{schedule_name}",
    ): _specialized(
        "dagster-schedule.patch",
        "schedule command request/result/claim event ledger가 외부 Dagster mutation을 소유",
    ),
    (
        "POST",
        "/v1/ops/pipeline/schedules/{schedule_name}/commands",
    ): _specialized(
        "dagster-schedule.command",
        "운영 동작 facade — ops.ops_action(common ActionStore)이 actor/key/body/result를 소유",
    ),
    ("POST", "/v1/ops/actions"): _specialized(
        "ops-action.submit",
        "ops.ops_action(common ActionStore)이 actor/Idempotency-Key/body 지문/result를 소유",
    ),
    ("POST", "/v1/ops/actions/{action_id}/recover"): _specialized(
        "ops-action.recover",
        "unknown 동작만 새 시도 토큰으로 재개 — 같은 ops_action 행이 재실행 경계",
    ),
    ("POST", "/v1/ops/actions/{action_id}/resolve"): _specialized(
        "ops-action.resolve",
        "unknown 동작만 운영자 확정 — 같은 ops_action 행에 resolved_by=operator·해소자·사유가 "
        "한 번만 붙는다(감사 보호 trigger)",
    ),
    (
        "POST",
        "/v1/ops/pipeline/schedules/{schedule_name}/claims/{command_id}/resolve",
    ): _specialized(
        "dagster-schedule.claim-resolve",
        "원 command_id의 active claim과 resolution audit가 재실행 경계",
    ),
    (
        "POST",
        "/v1/ops/pipeline/requests/{request_id}/run-now",
    ): _resource("request generation과 active-run 상태 전이가 중복 실행을 차단"),
    ("POST", "/v1/features/batch"): _query(
        "읽기 batch를 URL 길이와 payload 크기 때문에 POST로 표현"
    ),
    ("POST", "/v1/service/weather/locations/batch"): _query(
        "Valkey weather 상태 읽기 batch(최대 50곳)를 URL 길이 때문에 POST로 표현(ADR-114 W7)"
    ),
    ("POST", "/v1/service/transport/fuel-stations/near-batch"): _query(
        "Valkey transport 묶음 근처 읽기(중심 최대 60곳)를 URL 길이 때문에 POST로 표현(T-READ-04)"
    ),
    ("POST", "/v1/service/transport/highway-incidents/near-batch"): _query(
        "Valkey transport 묶음 근처 읽기(중심 최대 60곳)를 URL 길이 때문에 POST로 표현(T-READ-04)"
    ),
    (
        "PUT",
        "/v1/service/cache-targets/{external_system}/{target_key}",
    ): _specialized(
        "cache-target.source.apply",
        "source event ledger가 Idempotency-Key/body/result를 소유",
    ),
    (
        "DELETE",
        "/v1/service/cache-targets/{external_system}/{target_key}",
    ): _specialized(
        "cache-target.source.delete",
        "source event ledger와 If-Match가 tombstone 재시도 경계를 소유",
    ),
    ("POST", "/v1/service/refresh-requests"): _specialized(
        "cache-target.refresh-request.create",
        "기존 feature update idempotency ledger가 refresh request를 소유",
    ),
    (
        "POST",
        "/v1/service/cache-target-streams/{external_system}/restore-fences",
    ): _domain(
        "service.cache-target-restore-fence.create",
        _DESTRUCTIVE_RESULT,
        success_status=201,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
    ),
    ("POST", "/v1/service/cache-target-reconciliations"): _domain(
        "service.cache-target-reconciliation.begin",
        _DESTRUCTIVE_RESULT,
        success_status=201,
        replay_headers=("ETag", "Location", "Retry-After"),
        fingerprint_headers=("If-Match", "If-None-Match"),
    ),
    (
        "POST",
        "/v1/service/cache-target-reconciliations/{request_id}/seals",
    ): _domain(
        "service.cache-target-reconciliation.seal",
        "sealed fixed snapshot 생성과 running phase 전이를 exact replay",
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
    ),
    ("POST", "/v1/service/cache-target-event-claims"): _specialized(
        "cache-target.event.claim",
        "delivery claim ledger가 lease와 idempotent claim replay를 소유",
    ),
    ("POST", "/v1/service/cache-target-event-acks"): _specialized(
        "cache-target.event.ack",
        "delivery claim ACK state가 contiguous cursor 전진을 소유",
    ),
    ("POST", "/v1/service/cache-target-event-nacks"): _specialized(
        "cache-target.event.nack",
        "delivery state가 retry/dead 전이와 poison block을 소유",
    ),
    (
        "POST",
        "/v1/service/cache-target-event-dead-letters/{event_id}/replays",
    ): _domain(
        "service.cache-target-dead-letter.replay",
        _DESTRUCTIVE_RESULT,
        replay_headers=("ETag",),
        fingerprint_headers=("If-Match",),
    ),
    (
        "POST",
        "/v1/service/cache-target-reconciliations/{request_id}/completions",
    ): _domain(
        "service.cache-target-reconciliation.complete",
        "consumer checksum receipt와 terminal resume 결과를 exact replay",
    ),
    # ADR-109 결정 8(T-GR-04) — geo 릴리스 재지오코딩 계획.
    ("POST", "/v1/ops/geo-releases/detect"): _resource(
        "같은 토큰의 활성 계획 부분 UNIQUE와 advisory 잠금이 재감지를 기존 계획으로 수렴(멱등)"
    ),
    (
        "POST",
        "/v1/ops/geo-releases/{plan_id}/items/{position}/skip",
    ): _resource("대기·실패 항목만 skipped로 전이 — 재시도는 409로 끝나고 상태는 그대로다"),
    ("POST", "/v1/ops/geo-releases/{plan_id}/replan"): _non_retryable(
        "호출마다 plan_seq + 1 새 계획을 만든다 — 재시도는 계획을 하나 더 만든다"
    ),
    ("POST", "/v1/ops/datasets/{provider_dataset_id}/preview"): _query(
        "provider fixture/live preview를 반환하지만 durable mutation은 없음"
    ),
    ("POST", "/v1/ops/pipeline/requests/preview"): _query(
        "feature update scope 계획만 반환하며 durable mutation은 없음"
    ),
}

COMMAND_REGISTRY: Final = MappingProxyType(_COMMAND_REGISTRY)


def command_policy(method: str, path: str) -> CommandPolicy:
    """등록된 write operation 정책을 반환하고 미등록이면 fail-close한다."""

    key = (method.upper(), path)
    try:
        return COMMAND_REGISTRY[key]
    except KeyError as exc:
        raise KeyError(f"unregistered write operation: {key[0]} {key[1]}") from exc
