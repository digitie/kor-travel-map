"""``ops.data_integrity_violations`` repository (ADR-045 T-205c).

정합성 위반/주소 매칭 이슈/미디어 실패 같은 운영 검토 항목을 "이슈 1건 = 1행"으로
저장한다. 배치 집계 테이블인 ``feature_consistency_reports``와 달리, 이 테이블은
admin UI에서 acknowledge/resolve/ignore할 수 있는 큐다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "find_fresh_open_findings",
    "resolve_open_findings_by_key",
    "resolve_primary_features_by_source_record",
    "DataIntegrityViolation",
    "DataIntegrityViolationStateConflict",
    "IntegrityObservationRun",
    "IntegrityObservationReceipt",
    "close_stale_integrity_findings",
    "create_data_integrity_violation",
    "ensure_integrity_observation_run",
    "finalize_integrity_observation_run",
    "get_data_integrity_violation",
    "list_data_integrity_violations",
    "purge_resolved_integrity_findings",
    "set_data_integrity_violation_status",
    "sync_integrity_findings",
]

_SEVERITIES: Final[frozenset[str]] = frozenset(
    {"info", "warning", "error", "critical"}
)
_STATUSES: Final[frozenset[str]] = frozenset(
    {"open", "acknowledged", "resolved", "ignored"}
)
_RESOLVED_STATUSES: Final[frozenset[str]] = frozenset({"resolved", "ignored"})
_MAX_LIST_LIMIT: Final[int] = 500

_RETURN_COLUMNS: Final[str] = (
    "v.issue_id, v.provider_dataset_id, pd.provider, pd.dataset_key, "
    "v.source_record_key, "
    # DTO가 `feature_id: str | None`이다. 맨몸으로 뽑으면 asyncpg가 `uuid.UUID`를
    # 주고 호출부의 문자열 비교가 조용히 어긋난다 — 출력 이름은 그대로 둔다.
    "CAST(v.feature_id AS text) AS feature_id, "
    "v.violation_type, v.severity, v.message, v.payload, v.status, v.detected_at, "
    "v.last_seen_at, v.resolved_at"
)


@dataclass(frozen=True)
class DataIntegrityViolation:
    """``ops.data_integrity_violations`` row."""

    issue_id: str
    provider_dataset_id: int | None
    provider: str | None
    dataset_key: str | None
    source_record_key: str | None
    feature_id: str | None
    violation_type: str
    severity: str
    message: str
    payload: dict[str, Any]
    status: str
    detected_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None


class DataIntegrityViolationStateConflict(ValueError):
    """data integrity issue가 요청한 상태 전이를 허용하지 않을 때 발생."""

    def __init__(
        self,
        *,
        issue_id: str,
        current_status: str,
        target_status: str,
    ) -> None:
        self.issue_id = issue_id
        self.current_status = current_status
        self.target_status = target_status
        super().__init__(
            "data integrity violation "
            f"{issue_id!r}는 {target_status!r} 전이를 허용하지 않음: "
            f"status={current_status!r}"
        )


@dataclass(frozen=True)
class IntegrityObservationRun:
    """provider/dataset scope에서 external run에 배정한 불변 generation."""

    observation_run_id: int
    provider_dataset_id: int
    generation: int
    external_run_id: str
    status: str


@dataclass(frozen=True)
class IntegrityObservationReceipt:
    """authoritative close를 허용하는 source/finding 전량 관측 증명."""

    authoritative_snapshot_complete: bool
    source_observations: int
    findings_observed: int
    findings_unique: int
    findings_upserted: int
    finding_persistence_complete: bool

    def __post_init__(self) -> None:
        counts = (
            self.source_observations,
            self.findings_observed,
            self.findings_unique,
            self.findings_upserted,
        )
        if any(count < 0 for count in counts):
            raise ValueError("observation receipt count는 음수일 수 없다.")
        if self.findings_unique > self.findings_observed:
            raise ValueError("unique finding 수는 observed finding 수를 넘을 수 없다.")
        if self.findings_upserted > self.findings_unique:
            raise ValueError("upserted finding 수는 unique finding 수를 넘을 수 없다.")

    @property
    def permits_stale_close(self) -> bool:
        return (
            self.authoritative_snapshot_complete
            and self.source_observations > 0
            and self.finding_persistence_complete
            and self.findings_upserted == self.findings_unique
        )


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if value else {}


def _row_to_violation(row: Any) -> DataIntegrityViolation:
    return DataIntegrityViolation(
        issue_id=str(row.issue_id),
        provider_dataset_id=(
            int(row.provider_dataset_id) if row.provider_dataset_id is not None else None
        ),
        provider=row.provider,
        dataset_key=row.dataset_key,
        source_record_key=row.source_record_key,
        feature_id=row.feature_id,
        violation_type=str(row.violation_type),
        severity=str(row.severity),
        message=str(row.message),
        payload=_json_dict(row.payload),
        status=str(row.status),
        detected_at=row.detected_at,
        last_seen_at=row.last_seen_at,
        resolved_at=row.resolved_at,
    )


def _validate_violation(
    *,
    violation_type: str,
    severity: str,
    message: str,
) -> None:
    if not violation_type:
        raise ValueError("violation_type must be non-empty")
    if severity not in _SEVERITIES:
        raise ValueError(f"severity must be one of {sorted(_SEVERITIES)}")
    if not message:
        raise ValueError("message must be non-empty")


_INSERT_SQL: Final[str] = """
INSERT INTO ops.data_integrity_violations (
    provider_dataset_id, source_record_key, feature_id, violation_type,
    severity, message, payload
) VALUES (
    :provider_dataset_id, :source_record_key, :feature_id, :violation_type,
    :severity, :message, CAST(:payload AS jsonb)
)
RETURNING issue_id
"""

_GET_SQL: Final[str] = f"""
SELECT {_RETURN_COLUMNS}
FROM ops.data_integrity_violations AS v
LEFT JOIN provider_sync.provider_datasets AS pd
  ON pd.provider_dataset_id = v.provider_dataset_id
WHERE v.issue_id = :issue_id
"""

_SET_STATUS_SQL: Final[str] = """
WITH locked AS (
    SELECT issue_id, status
    FROM ops.data_integrity_violations
    WHERE issue_id = :issue_id
    FOR UPDATE
),
updated AS (
    UPDATE ops.data_integrity_violations AS v
    SET status = :status,
        resolved_at = CASE
            WHEN locked.status = :status THEN v.resolved_at
            WHEN :status = ANY(CAST(:resolved_statuses AS text[])) THEN now()
            ELSE NULL
        END,
        payload = CASE
            WHEN CAST(:resolution_payload AS jsonb) = '{}'::jsonb THEN v.payload
            ELSE v.payload || jsonb_build_object(
                'resolution',
                CAST(:resolution_payload AS jsonb)
            )
        END
    FROM locked
    WHERE v.issue_id = locked.issue_id
      AND (
        locked.status = :status
        OR locked.status <> ALL(CAST(:resolved_statuses AS text[]))
      )
    RETURNING v.issue_id
)
SELECT issue_id
FROM updated
"""

_LIST_SQL: Final[str] = f"""
SELECT {_RETURN_COLUMNS}
FROM ops.data_integrity_violations AS v
LEFT JOIN provider_sync.provider_datasets AS pd
  ON pd.provider_dataset_id = v.provider_dataset_id
WHERE (CAST(:status AS text) IS NULL OR v.status = CAST(:status AS text))
  AND (CAST(:severity AS text) IS NULL OR v.severity = CAST(:severity AS text))
  AND (CAST(:violation_type AS text) IS NULL
       OR v.violation_type = CAST(:violation_type AS text))
  AND (CAST(:feature_id AS uuid) IS NULL OR v.feature_id = CAST(:feature_id AS uuid))
  AND (
      CAST(:provider_dataset_id AS bigint) IS NULL
      OR v.provider_dataset_id = CAST(:provider_dataset_id AS bigint)
  )
ORDER BY v.last_seen_at DESC, v.issue_id DESC
LIMIT :limit
"""


async def create_data_integrity_violation(
    session: AsyncSession,
    *,
    violation_type: str,
    severity: str,
    message: str,
    provider_dataset_id: int | None = None,
    source_record_key: str | None = None,
    feature_id: str | None = None,
    payload: Mapping[str, Any] | None = None,
) -> DataIntegrityViolation:
    """정합성/운영 이슈 1건을 생성한다. commit은 호출자 책임."""
    _validate_violation(
        violation_type=violation_type,
        severity=severity,
        message=message,
    )
    issue_id = (
        await session.execute(
            text(_INSERT_SQL),
            {
                "provider_dataset_id": provider_dataset_id,
                "source_record_key": source_record_key,
                "feature_id": feature_id,
                "violation_type": violation_type,
                "severity": severity,
                "message": message,
                "payload": json.dumps(
                    dict(payload) if payload else {},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            },
        )
    ).scalar_one()
    created = await get_data_integrity_violation(session, str(issue_id))
    if created is None:
        raise RuntimeError("created data integrity violation could not be read")
    return created


async def get_data_integrity_violation(
    session: AsyncSession,
    issue_id: str,
) -> DataIntegrityViolation | None:
    """violation key로 이슈 1건 조회."""
    row = (
        await session.execute(
            text(_GET_SQL),
            {"issue_id": issue_id},
        )
    ).one_or_none()
    return _row_to_violation(row) if row is not None else None


async def set_data_integrity_violation_status(
    session: AsyncSession,
    issue_id: str,
    *,
    status: str,
    resolution_payload: Mapping[str, Any] | None = None,
) -> DataIntegrityViolation | None:
    """이슈 상태를 변경한다. ``resolved``/``ignored``는 ``resolved_at``을 찍는다."""
    if status not in _STATUSES:
        raise ValueError(f"status must be one of {sorted(_STATUSES)}")
    updated_issue_id = (
        await session.execute(
            text(_SET_STATUS_SQL),
            {
                "issue_id": issue_id,
                "status": status,
                "resolved_statuses": list(_RESOLVED_STATUSES),
                "resolution_payload": json.dumps(
                    dict(resolution_payload) if resolution_payload else {},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            },
        )
    ).scalar_one_or_none()
    if updated_issue_id is not None:
        updated = await get_data_integrity_violation(session, str(updated_issue_id))
        if updated is None:
            raise RuntimeError("updated data integrity violation could not be read")
        return updated
    existing = await get_data_integrity_violation(session, issue_id)
    if existing is None:
        return None
    raise DataIntegrityViolationStateConflict(
        issue_id=existing.issue_id,
        current_status=existing.status,
        target_status=status,
    )


async def list_data_integrity_violations(
    session: AsyncSession,
    *,
    status: str | None = None,
    severity: str | None = None,
    violation_type: str | None = None,
    feature_id: str | None = None,
    provider_dataset_id: int | None = None,
    limit: int = 200,
) -> tuple[DataIntegrityViolation, ...]:
    """운영 이슈 목록 조회."""
    rows = (
        await session.execute(
            text(_LIST_SQL),
            {
                "status": status,
                "severity": severity,
                "violation_type": violation_type,
                "feature_id": feature_id,
                "provider_dataset_id": provider_dataset_id,
                "limit": max(1, min(limit, _MAX_LIST_LIMIT)),
            },
        )
    ).all()
    return tuple(_row_to_violation(row) for row in rows)


#: dedupe key마다 기대하는 ``payload.source_record_key``가 같고, 아직 열려 있으며, 최근에 다시
#: 관측된 finding. ``uq_violations_open_dedupe_key``(열린 finding의 dedupe key unique)를 탄다.
_FRESH_OPEN_FINDINGS_SQL: Final[str] = """
SELECT finding.payload ->> 'dedupe_key' AS dedupe_key
FROM unnest(
        CAST(:dedupe_keys AS text[]),
        CAST(:source_record_keys AS text[])
    ) AS wanted(dedupe_key, source_record_key)
JOIN ops.data_integrity_violations AS finding
  ON (finding.payload ->> 'dedupe_key') = wanted.dedupe_key
 AND finding.payload ? 'dedupe_key'
 AND finding.status IN ('open', 'acknowledged')
WHERE finding.violation_type = :violation_type
  AND finding.payload ->> 'source_record_key' = wanted.source_record_key
  AND finding.last_seen_at >= statement_timestamp() - make_interval(days => :max_age_days)
  AND (
      CAST(:expected_payload AS jsonb) IS NULL
      OR finding.payload @> CAST(:expected_payload AS jsonb)
  )
"""


async def find_fresh_open_findings(
    session: AsyncSession,
    *,
    violation_type: str,
    expected_source_record_keys: Mapping[str, str],
    max_age_days: int,
    expected_payload_fields: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """``dedupe_key → source_record_key`` 중 같은 payload로 최근 열려 있는 finding의 dedupe key.

    ``expected_payload_fields``가 있으면 finding payload가 그 필드·값을 **포함**할 때만 센다
    (ADR-109 결정 4 — MOIS 역지오코딩 불가 표식은 같은 geo 데이터 토큰에서만 믿는다).

    finding이 "이 payload에 대해 이미 관측된 사실"을 기억하는 표식으로 쓰일 때의 조회다
    (ADR-108: MOIS 역지오코딩 불가 행). payload가 바뀌면 ``source_record_key``가 달라져 맞지
    않고, ``max_age_days``보다 오래 다시 관측되지 않았으면 표식으로 보지 않는다 — 호출자가 다시
    확인하게 한다. 읽기 전용이다.
    """
    if not expected_source_record_keys:
        return frozenset()
    if max_age_days <= 0:
        raise ValueError("max_age_days must be positive")
    keys = sorted(expected_source_record_keys)
    rows = (
        await session.execute(
            text(_FRESH_OPEN_FINDINGS_SQL),
            {
                "dedupe_keys": keys,
                "source_record_keys": [expected_source_record_keys[key] for key in keys],
                "violation_type": violation_type,
                "max_age_days": max_age_days,
                "expected_payload": (
                    json.dumps(dict(expected_payload_fields), ensure_ascii=False)
                    if expected_payload_fields
                    else None
                ),
            },
        )
    ).scalars().all()
    return frozenset(str(row) for row in rows)


_OPEN_FINDING_IDS_BY_KEY_SQL: Final[str] = """
SELECT finding.issue_id
FROM ops.data_integrity_violations AS finding
WHERE finding.payload ? 'dedupe_key'
  AND (finding.payload ->> 'dedupe_key') = ANY(CAST(:dedupe_keys AS text[]))
  AND finding.status = 'open'
  AND finding.violation_type = :violation_type
"""

_RESOLVE_FINDINGS_BY_ID_SQL: Final[str] = """
UPDATE ops.data_integrity_violations AS v
   SET status = 'resolved',
       resolved_at = now(),
       payload = v.payload || jsonb_build_object('resolution', CAST(:resolution AS jsonb))
 WHERE v.issue_id = ANY(CAST(:issue_ids AS uuid[]))
   AND v.status = 'open'
RETURNING v.issue_id
"""


async def resolve_open_findings_by_key(
    session: AsyncSession,
    *,
    violation_type: str,
    dedupe_keys: Sequence[str],
    reason: str,
) -> int:
    """열린(``open``) finding 중 주어진 dedupe key를 ``resolved``로 닫는다. commit은 호출자 책임.

    표식으로 쓰이던 finding의 사실이 더는 참이 아닐 때(ADR-108: 역지오코딩 불가였던 행이 이제
    풀린다) 쓴다. ``acknowledged``는 사람이 인지한 표시라 기계가 닫지 않는다. 먼저 SELECT로
    닫을 행을 고르고 있을 때만 UPDATE한다 — 이 표의 statement 단위 trigger가 ``ops_live``
    revision hot row를 갱신하므로 0행 UPDATE를 chunk마다 쏘지 않는다.
    """
    if not dedupe_keys:
        return 0
    issue_ids = [
        str(issue_id)
        for issue_id in (
            await session.execute(
                text(_OPEN_FINDING_IDS_BY_KEY_SQL),
                {"dedupe_keys": sorted(set(dedupe_keys)), "violation_type": violation_type},
            )
        ).scalars()
    ]
    if not issue_ids:
        return 0
    rows = (
        await session.execute(
            text(_RESOLVE_FINDINGS_BY_ID_SQL),
            {
                "issue_ids": issue_ids,
                "resolution": json.dumps({"reason": reason}, ensure_ascii=False),
            },
        )
    ).scalars().all()
    return len(rows)


async def resolve_primary_features_by_source_record(
    session: AsyncSession, source_record_keys: Sequence[str]
) -> dict[str, str]:
    """``source_record_key`` → 그 원천이 primary로 이어진 Feature UUID.

    분류만 재투영한 행은 변환기가 새 분류로 유도한 legacy 주소가 alias로 등록되지 않아
    주소로는 풀리지 않는다. 그때도 적재된 대상은 원천 연결로 하나로 정해진다.
    primary가 둘 이상이면 고르지 않는다.
    """
    if not source_record_keys:
        return {}
    rows = (
        await session.execute(
            text("""
SELECT record.source_record_key, min(link.feature_id::text) AS feature_id
FROM provider_sync.source_records AS record
JOIN provider_sync.source_links AS link
  ON link.source_entity_key = record.source_entity_key AND link.source_role = 'primary'
WHERE record.source_record_key = ANY(CAST(:keys AS text[]))
GROUP BY record.source_record_key
HAVING count(DISTINCT link.feature_id) = 1
"""),
            {"keys": sorted(set(source_record_keys))},
        )
    ).mappings()
    return {str(row["source_record_key"]): str(row["feature_id"]) for row in rows}


_UPSERT_FINDINGS_BATCH_SQL: Final[str] = """
INSERT INTO ops.data_integrity_violations (
    provider_dataset_id, source_record_key, feature_id, violation_type,
    severity, message, payload, last_seen_at
)
SELECT finding.*, statement_timestamp()
FROM unnest(
        CAST(:provider_dataset_ids AS bigint[]),
        CAST(:source_record_keys AS text[]),
        CAST(:feature_ids AS uuid[]),
        CAST(:violation_types AS text[]),
        CAST(:severities AS text[]),
        CAST(:messages AS text[]),
        CAST(:payloads AS jsonb[])
    ) AS finding(
        provider_dataset_id, source_record_key, feature_id, violation_type,
        severity, message, payload
    )
ON CONFLICT ((payload ->> 'dedupe_key'))
WHERE status IN ('open', 'acknowledged') AND payload ? 'dedupe_key'
DO UPDATE SET
    source_record_key = CASE
        WHEN EXCLUDED.last_seen_at >= ops.data_integrity_violations.last_seen_at
        THEN EXCLUDED.source_record_key
        ELSE ops.data_integrity_violations.source_record_key
    END,
    feature_id = CASE
        WHEN EXCLUDED.last_seen_at >= ops.data_integrity_violations.last_seen_at
        THEN EXCLUDED.feature_id
        ELSE ops.data_integrity_violations.feature_id
    END,
    message = CASE
        WHEN EXCLUDED.last_seen_at >= ops.data_integrity_violations.last_seen_at
        THEN EXCLUDED.message
        ELSE ops.data_integrity_violations.message
    END,
    severity = CASE
        WHEN EXCLUDED.last_seen_at >= ops.data_integrity_violations.last_seen_at
        THEN EXCLUDED.severity
        ELSE ops.data_integrity_violations.severity
    END,
    last_seen_at = GREATEST(
        ops.data_integrity_violations.last_seen_at,
        EXCLUDED.last_seen_at
    ),
    payload = (
        CASE
            WHEN EXCLUDED.last_seen_at >= ops.data_integrity_violations.last_seen_at
            THEN ops.data_integrity_violations.payload
                || jsonb_strip_nulls(EXCLUDED.payload)
            ELSE ops.data_integrity_violations.payload
        END
    )
        || jsonb_build_object(
            'occurrence_count',
            COALESCE(
                (ops.data_integrity_violations.payload ->> 'occurrence_count')::bigint,
                1
            ) + 1
        )
RETURNING issue_id
"""

_INSERT_OBSERVATION_SCOPE_SQL: Final[str] = """
INSERT INTO ops.integrity_observation_scopes (provider_dataset_id)
VALUES (:provider_dataset_id)
ON CONFLICT (provider_dataset_id) DO NOTHING
"""

_LOCK_OBSERVATION_SCOPE_SQL: Final[str] = """
SELECT integrity_observation_scope_id, latest_generation, latest_authoritative_generation
FROM ops.integrity_observation_scopes
WHERE provider_dataset_id = :provider_dataset_id
FOR UPDATE
"""

_GET_OBSERVATION_RUN_SQL: Final[str] = """
SELECT run.observation_run_id, scope.provider_dataset_id,
       run.generation, run.external_run_id, run.status
FROM ops.integrity_observation_runs AS run
JOIN ops.integrity_observation_scopes AS scope
  ON scope.integrity_observation_scope_id = run.integrity_observation_scope_id
JOIN provider_sync.provider_datasets AS dataset
  ON dataset.provider_dataset_id = scope.provider_dataset_id
WHERE run.integrity_observation_scope_id = :integrity_observation_scope_id
  AND external_run_id = :external_run_id
"""

_GET_OBSERVATION_RUN_FOR_UPDATE_SQL: Final[str] = (
    _GET_OBSERVATION_RUN_SQL + "\nFOR UPDATE"
)

_ALLOCATE_OBSERVATION_GENERATION_SQL: Final[str] = """
UPDATE ops.integrity_observation_scopes
SET latest_generation = latest_generation + 1,
    updated_at = now()
WHERE integrity_observation_scope_id = :integrity_observation_scope_id
RETURNING latest_generation
"""

_INSERT_OBSERVATION_RUN_SQL: Final[str] = """
INSERT INTO ops.integrity_observation_runs (
    integrity_observation_scope_id, generation, external_run_id
) VALUES (
    :integrity_observation_scope_id, :generation, :external_run_id
)
RETURNING observation_run_id
"""

_INSERT_FINDING_OBSERVATIONS_SQL: Final[str] = """
INSERT INTO ops.integrity_finding_observations (
    observation_run_id, dedupe_key
)
SELECT :observation_run_id, observed.dedupe_key
FROM unnest(CAST(:dedupe_keys AS text[])) AS observed(dedupe_key)
ON CONFLICT (observation_run_id, dedupe_key) DO NOTHING
"""


def _observation_run(row: Any) -> IntegrityObservationRun:
    return IntegrityObservationRun(
        observation_run_id=int(row.observation_run_id),
        provider_dataset_id=int(row.provider_dataset_id),
        generation=int(row.generation),
        external_run_id=str(row.external_run_id),
        status=str(row.status),
    )


async def ensure_integrity_observation_run(
    session: AsyncSession,
    *,
    provider_dataset_id: int,
    external_run_id: str,
) -> IntegrityObservationRun:
    """scope row lock 아래에서 external run에 단조 generation을 한 번만 배정한다."""

    if provider_dataset_id <= 0:
        raise ValueError("provider_dataset_id는 observation scope에 필수다.")
    if not external_run_id.strip():
        raise ValueError("external_run_id는 비어 있을 수 없다.")
    await session.execute(
        text(_INSERT_OBSERVATION_SCOPE_SQL),
        {"provider_dataset_id": provider_dataset_id},
    )
    scope = (
        await session.execute(
            text(_LOCK_OBSERVATION_SCOPE_SQL),
            {"provider_dataset_id": provider_dataset_id},
        )
    ).one()
    scope_id = int(scope.integrity_observation_scope_id)
    params = {
        "integrity_observation_scope_id": scope_id,
        "external_run_id": external_run_id,
    }
    existing = (
        await session.execute(text(_GET_OBSERVATION_RUN_SQL), params)
    ).one_or_none()
    if existing is not None:
        return _observation_run(existing)

    generation = int(
        (
            await session.execute(
                text(_ALLOCATE_OBSERVATION_GENERATION_SQL),
                {"integrity_observation_scope_id": scope_id},
            )
        ).scalar_one()
    )
    inserted_id = (
        await session.execute(
            text(_INSERT_OBSERVATION_RUN_SQL),
            {**params, "generation": generation},
        )
    ).scalar_one()
    inserted = (
        await session.execute(
            text(_GET_OBSERVATION_RUN_SQL),
            {"integrity_observation_scope_id": scope_id, "external_run_id": external_run_id},
        )
    ).one_or_none()
    if inserted is None or int(inserted.observation_run_id) != int(inserted_id):
        raise RuntimeError("created integrity observation run could not be read")
    return _observation_run(inserted)



async def sync_integrity_findings(
    session: AsyncSession,
    *,
    provider_dataset_id: int,
    findings: Sequence[Mapping[str, Any]],
    external_run_id: str | None = None,
) -> int:
    """finding 집합을 **단일 statement로** 기록한다 (T-VN-H30A). commit은 호출자 책임.

    반환: upsert한 건수.

    왜 batch인가 — ``ops.data_integrity_violations``에는 statement 단위 트리거
    (``trg_data_integrity_violations_ops_live_revision``)가 걸려 있어 statement마다
    ``ops_live`` revision 단일 행을 갱신한다. finding 하나당 INSERT를 돌리면 그 hot row에
    배타 락을 N번 잡고 트랜잭션 끝까지 쥐게 되어, ``/admin/issues`` 쓰기를 막고 동시 run을
    직렬화하며 admin PATCH와 데드락까지 만든다. 전체를 한 statement로 접으면 트리거는
    1회만 발화한다.

    이 함수는 finding을 닫지 않는다. ``external_run_id``가 있으면 같은 transaction에서
    immutable generation을 확보하고 run별 dedupe-key observation set을 기록한다.
    provider 전체 snapshot이 끝난 뒤 authoritative typed receipt를 가진 호출자가
    ``finalize_integrity_observation_run``으로 scope fence 아래에서 한 번만 sweep한다.
    따라서 배치 경계나 빈 제어-flow sentinel은 absence 증거가 되지 않는다(T-VN-H32R).
    """
    ordered_findings = sorted(
        findings,
        key=lambda finding: str(finding["payload"]["dedupe_key"]),
    )
    for finding in ordered_findings:
        dedupe_key = str(finding["payload"]["dedupe_key"])
        if (
            len(dedupe_key) != 68
            or not dedupe_key.startswith("av2_")
            or any(char not in "0123456789abcdef" for char in dedupe_key[4:])
        ):
            raise ValueError("finding dedupe_key는 av2_<sha256> 형식이어야 한다.")
        # batch 경로에도 같은 검증을 건다. 없으면 잘못된 severity가 DB CHECK까지 가서
        # unnest statement 전체를 실패시키고, 상위의 광범위 except가 삼켜
        # **그 run의 finding 전부**를 잃는다.
        _validate_violation(
            violation_type=str(finding["violation_type"]),
            severity=str(finding["severity"]),
            message=str(finding["message"]),
        )

    observation_run: IntegrityObservationRun | None = None
    if external_run_id is not None:
        observation_run = await ensure_integrity_observation_run(
            session,
            provider_dataset_id=provider_dataset_id,
            external_run_id=external_run_id,
        )

    upserted = 0
    if ordered_findings:
        result = await session.execute(
            text(_UPSERT_FINDINGS_BATCH_SQL),
            {
                "provider_dataset_ids": [provider_dataset_id] * len(ordered_findings),
                "source_record_keys": [
                    f.get("source_record_key") for f in ordered_findings
                ],
                "feature_ids": [f.get("feature_id") for f in ordered_findings],
                "violation_types": [f["violation_type"] for f in ordered_findings],
                "severities": [f["severity"] for f in ordered_findings],
                "messages": [f["message"] for f in ordered_findings],
                "payloads": [
                    json.dumps(f["payload"], ensure_ascii=False)
                    for f in ordered_findings
                ],
            },
        )
        upserted = len(result.scalars().all())
        if observation_run is not None:
            await session.execute(
                text(_INSERT_FINDING_OBSERVATIONS_SQL),
                {
                    "observation_run_id": observation_run.observation_run_id,
                    "dedupe_keys": [
                        str(finding["payload"]["dedupe_key"])
                        for finding in ordered_findings
                    ],
                },
            )

    return upserted


# T-VN-H32R — immutable observation generation 기반 close.
#
# **왜 한 statement인가.** 이 테이블에는 statement 단위 트리거
# ``trg_data_integrity_violations_ops_live_revision``이 걸려 있어 statement마다 ``ops_live``
# revision 단일 행을 갱신한다. finding마다 UPDATE를 돌리면 그 hot row에 배타 락을 N번 잡고
# 트랜잭션 끝까지 쥐게 되어 ``/admin/issues`` 쓰기를 막고 데드락까지 만든다
# (``sync_integrity_findings``가 batch upsert인 이유와 같다).
#
# **술어 하나하나가 기각된 설계를 피한다.**
#
# - ``status = 'open'`` — ``acknowledged``는 사람이 인지한 표시라 **불가침**이다.
#   기계가 닫지 않는다.
# - 현재 run의 immutable observation set에 있는 dedupe key는 닫지 않는다.
# - 더 새 generation의 partial run이 이미 관측한 key도 닫지 않는다. 그 run이 실패해
#   authoritative가 되지 못해도 새 증거를 과거 snapshot이 파괴할 수 없다.
# - scope row ``FOR UPDATE``와 ``latest_authoritative_generation`` fence로 오래된 run이
#   새 authoritative run 뒤에서 sweep하는 것을 막는다.
# - ``provider``/``dataset_key`` — provider 경계를 넘지 않는다.
# - ``payload ->> 'dedupe_key' LIKE 'av2\_%'`` — ``sync_integrity_findings``가 만든 계열만
#   닫는다. 같은 provider/dataset에 다른 subsystem이 남긴 finding(예: curation mislink)을
#   쓸어버리지 않기 위한 경계다.
_CLOSE_STALE_FINDINGS_SQL: Final[str] = r"""
UPDATE ops.data_integrity_violations AS v
   SET status = 'resolved',
       resolved_at = now(),
       payload = v.payload || jsonb_build_object('resolution', CAST(:resolution AS jsonb))
 WHERE v.provider_dataset_id = :provider_dataset_id
   AND v.status = 'open'
   AND v.payload ? 'dedupe_key'
   AND v.payload ->> 'dedupe_key' LIKE 'av2\_%'
   AND NOT EXISTS (
       SELECT 1
       FROM ops.integrity_finding_observations AS current_observation
       WHERE current_observation.observation_run_id = :observation_run_id
         AND current_observation.dedupe_key = v.payload ->> 'dedupe_key'
   )
   AND NOT EXISTS (
       SELECT 1
       FROM ops.integrity_observation_runs AS newer_run
       JOIN ops.integrity_finding_observations AS newer_observation
         ON newer_observation.observation_run_id = newer_run.observation_run_id
       WHERE newer_run.integrity_observation_scope_id = :integrity_observation_scope_id
         AND newer_run.generation > :generation
         AND newer_observation.dedupe_key = v.payload ->> 'dedupe_key'
   )
RETURNING v.issue_id
"""

_FINALIZE_OBSERVATION_RUN_SQL: Final[str] = """
UPDATE ops.integrity_observation_runs
SET status = :status,
    source_observations = :source_observations,
    findings_observed = :findings_observed,
    findings_unique = :findings_unique,
    findings_upserted = :findings_upserted,
    completed_at = now()
WHERE observation_run_id = :observation_run_id
  AND status = 'collecting'
"""

_ADVANCE_AUTHORITATIVE_GENERATION_SQL: Final[str] = """
UPDATE ops.integrity_observation_scopes
SET latest_authoritative_generation = :generation,
    updated_at = now()
WHERE integrity_observation_scope_id = :integrity_observation_scope_id
"""

# resolved 보존 기간이 지난 행을 **삭제**한다 (T-VN-H32R).
#
# ``acknowledged``는 어떤 경우에도 지우지 않는다 — close 대상도, 삭제 대상도 아니다.
# ``feature_repo.purge_expired_notices``와 같은 retention 문자열 패턴을 쓴다.
_PURGE_RESOLVED_FINDINGS_SQL: Final[str] = """
DELETE FROM ops.data_integrity_violations AS v
 WHERE v.status = 'resolved'
   AND v.resolved_at IS NOT NULL
   -- asyncpg가 파라미터 타입을 interval로 추론하면 str을 거부한다.
   -- feature_repo.purge_expired_notices와 같은 이중 캐스팅을 쓴다.
   AND v.resolved_at < now() - CAST(CAST(:retention AS text) AS interval)
RETURNING v.issue_id
"""


async def close_stale_integrity_findings(
    session: AsyncSession,
    *,
    provider_dataset_id: int,
    run_id: str,
    receipt: IntegrityObservationReceipt,
) -> int:
    """최신 authoritative generation에서만 stale finding을 닫는다."""

    if provider_dataset_id <= 0:
        raise ValueError("provider_dataset_id는 close 범위에 필수다.")
    if not run_id:
        raise ValueError("run_id는 비어 있을 수 없다 — 빈 값은 큐 전체를 닫는다.")
    if not receipt.permits_stale_close:
        raise ValueError("authoritative observation receipt가 close를 허용하지 않는다.")

    await session.execute(
        text(_INSERT_OBSERVATION_SCOPE_SQL),
        {"provider_dataset_id": provider_dataset_id},
    )
    scope = (
        (
            await session.execute(
                text(_LOCK_OBSERVATION_SCOPE_SQL),
                {"provider_dataset_id": provider_dataset_id},
            )
        )
        .mappings()
        .one()
    )
    row = (
        await session.execute(
            text(_GET_OBSERVATION_RUN_FOR_UPDATE_SQL),
            {
                "integrity_observation_scope_id": int(scope["integrity_observation_scope_id"]),
                "external_run_id": run_id,
            },
        )
    ).one_or_none()
    if row is None:
        raise LookupError("finding observation run이 durable하게 시작되지 않았다.")
    observation_run = _observation_run(row)
    if observation_run.status != "collecting":
        return 0

    latest_authoritative = int(scope["latest_authoritative_generation"])
    status = (
        "superseded"
        if observation_run.generation <= latest_authoritative
        else "authoritative"
    )
    finalize_params = {
        "status": status,
        "source_observations": receipt.source_observations,
        "findings_observed": receipt.findings_observed,
        "findings_unique": receipt.findings_unique,
        "findings_upserted": receipt.findings_upserted,
        "observation_run_id": observation_run.observation_run_id,
    }
    await session.execute(text(_FINALIZE_OBSERVATION_RUN_SQL), finalize_params)
    if status == "superseded":
        return 0

    await session.execute(
        text(_ADVANCE_AUTHORITATIVE_GENERATION_SQL),
        {
            "integrity_observation_scope_id": int(scope["integrity_observation_scope_id"]),
            "generation": observation_run.generation,
        },
    )
    resolution = {
        "closed_by": "observation_generation_sweep",
        "task": "T-VN-H32R",
        "run_id": run_id,
        "generation": observation_run.generation,
        "reason": "이 run이 같은 dedupe_key를 다시 관측하지 않았다",
    }
    result = await session.execute(
        text(_CLOSE_STALE_FINDINGS_SQL),
        {
            "provider_dataset_id": provider_dataset_id,
            "integrity_observation_scope_id": int(scope["integrity_observation_scope_id"]),
            "observation_run_id": observation_run.observation_run_id,
            "generation": observation_run.generation,
            "resolution": json.dumps(resolution, ensure_ascii=False),
        },
    )
    return len(result.fetchall())


async def finalize_integrity_observation_run(
    session: AsyncSession,
    *,
    provider_dataset_id: int,
    external_run_id: str,
    receipt: IntegrityObservationReceipt,
) -> int:
    """명시 이름으로 generation을 authoritative finalize하고 stale을 닫는다."""

    return await close_stale_integrity_findings(
        session,
        provider_dataset_id=provider_dataset_id,
        run_id=external_run_id,
        receipt=receipt,
    )


async def purge_resolved_integrity_findings(
    session: AsyncSession,
    *,
    retention: str = "90 days",
) -> int:
    """보존 기간이 지난 ``resolved`` finding을 삭제한다 (T-VN-H32R). commit은 호출자 책임.

    ``acknowledged``는 사람이 인지한 표시라 **지우지 않는다**. ``open``도 당연히 대상이 아니다.

    기본 90일 — ``feature_repo.purge_expired_notices``(1년)와 같은 패턴이지만 finding은
    notice와 달리 **운영 신호**라 분기 회고에 필요한 만큼만 둔다.

    반환: 삭제한 행 수.
    """
    if not retention.strip():
        raise ValueError("retention은 비어 있을 수 없다.")
    result = await session.execute(
        text(_PURGE_RESOLVED_FINDINGS_SQL), {"retention": retention}
    )
    return len(result.fetchall())
