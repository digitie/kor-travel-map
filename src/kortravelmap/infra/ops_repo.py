"""``kortravelmap.infra.ops_repo`` — 운영 화면용 read-only 조회.

T-207d ``/ops/*`` 라우터가 쓰는 목록/집계 쿼리다. 기존 ``jobs_repo``는 작업
lifecycle 전이를 책임지고, 이 모듈은 admin UI/운영 API가 필요한 관측용 row를
시간 역순 keyset cursor로 조회한다.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from sqlalchemy import text

from kortravelmap.core.sync_scope import parse_canonical_sync_scope
from kortravelmap.infra.list_sort import ListSort, SortColumn, SortOrder, resolve_list_sort

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "OpsImportJob",
    "OpsImportJobDataset",
    "OpsImportJobEvent",
    "OpsImportJobEventPage",
    "OpsImportJobPage",
    "OpsConsistencyReport",
    "OpsConsistencyReportPage",
    "OpsIntegrityIssue",
    "OpsIntegrityIssuePage",
    "OpsIntegrityIssueCounts",
    "OpsCursorFilterMismatch",
    "get_ops_import_job",
    "list_ops_import_job_events",
    "list_ops_import_jobs",
    "get_latest_consistency_report",
    "list_ops_consistency_reports",
    "list_ops_integrity_issues",
    "get_ops_integrity_issue_counts",
]

_MAX_PAGE_SIZE: Final[int] = 200
_INTEGRITY_ISSUES_CURSOR_KIND: Final[str] = "integrity_issues_last_seen_v2"


class OpsCursorFilterMismatch(ValueError):
    """Cursor가 발급된 filter와 현재 요청 filter가 다르다."""


@dataclass(frozen=True)
class OpsImportJob:
    """``ops.import_jobs`` 운영 목록/상세 row."""

    job_id: str
    kind: str
    load_batch_id: str | None
    parent_job_id: str | None
    update_request_id: str | None
    payload: dict[str, Any]
    status: str
    progress: int
    current_stage: str | None
    source_checksum: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    heartbeat_at: datetime | None
    dagster_run_id: str | None = None
    dataset_memberships: tuple[OpsImportJobDataset, ...] = ()
    trigger_kind: str | None = None
    operation_key: str | None = None
    dagster_run_status: str | None = None


@dataclass(frozen=True)
class OpsImportJobPage:
    """Keyset cursor 기반 import job 목록."""

    items: tuple[OpsImportJob, ...]
    next_cursor: str | None


@dataclass(frozen=True)
class OpsImportJobEvent:
    """``ops.import_job_events`` 운영 event row."""

    event_id: str
    job_id: str
    import_job_dataset_id: str | None
    provider_dataset_id: int | None
    # membership identity의 나머지 두 축. event는 import_job_dataset_id만 들고 있으므로
    # member join으로 되짚는다 — 사본을 event에 두면 T-VN-33이 없앤 그 모양이 된다.
    sync_scope: str | None
    operation_key: str | None
    feature_id: str | None
    stage: str | None
    level: str
    code: str | None
    message: str
    payload: dict[str, Any]
    occurred_at: datetime


@dataclass(frozen=True)
class OpsImportJobDataset:
    """import job에 속한 canonical provider dataset membership."""

    import_job_dataset_id: str
    provider_dataset_id: int
    provider: str
    dataset_key: str
    # membership identity는 triple이다(ADR-088 §결정 2). ``provider``/``dataset_key``는
    # catalog projection일 뿐이므로 셋 중 하나라도 빠지면 member를 되짚을 수 없다.
    sync_scope: str
    operation_key: str


@dataclass(frozen=True)
class OpsImportJobEventPage:
    """Keyset cursor 기반 import job event 목록."""

    items: tuple[OpsImportJobEvent, ...]
    next_cursor: str | None


@dataclass(frozen=True)
class OpsConsistencyReport:
    """``ops.feature_consistency_reports`` 운영 row."""

    report_id: str
    batch_id: str
    started_at: datetime
    finished_at: datetime | None
    severity_max: str
    cases: list[dict[str, Any]]
    summary: dict[str, Any]


@dataclass(frozen=True)
class OpsConsistencyReportPage:
    """Keyset cursor 기반 consistency report 목록."""

    items: tuple[OpsConsistencyReport, ...]
    next_cursor: str | None


@dataclass(frozen=True)
class OpsIntegrityIssue:
    """``ops.data_integrity_violations`` 운영 issue row."""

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


@dataclass(frozen=True)
class OpsIntegrityIssuePage:
    """Keyset cursor 기반 data integrity issue 목록."""

    items: tuple[OpsIntegrityIssue, ...]
    next_cursor: str | None


@dataclass(frozen=True)
class OpsIntegrityIssueCounts:
    """운영 issue 집계."""

    open_total: int
    by_status: dict[str, int]
    by_severity: dict[str, int]
    by_type: dict[str, int]


def _limit(value: int) -> int:
    return max(1, min(int(value), _MAX_PAGE_SIZE))


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if value else {}


def _json_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, str):
        value = json.loads(value)
    if not value:
        return []
    return [dict(item) for item in value if isinstance(item, dict)]


def _encode_cursor(kind: str, *, at: datetime, key: str) -> str:
    raw = json.dumps(
        {"v": 1, "kind": kind, "at": at.isoformat(), "key": key},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None, *, kind: str) -> tuple[datetime | None, str | None]:
    if cursor is None:
        return None, None
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded).decode("utf-8")
        payload = json.loads(decoded)
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid {kind} cursor") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"invalid {kind} cursor")
    if payload.get("v") != 1 or payload.get("kind") != kind:
        raise ValueError(f"invalid {kind} cursor")
    try:
        at = datetime.fromisoformat(str(payload["at"]))
        if at.utcoffset() is None:
            raise ValueError("cursor datetime must include a timezone")
        key = str(UUID(str(payload["key"])))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid {kind} cursor") from exc
    return at, key


def _filter_fingerprint(filters: dict[str, str | None]) -> str:
    canonical = json.dumps(
        filters,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _encode_bound_cursor(
    kind: str,
    *,
    at: datetime,
    key: str,
    filters: dict[str, str | None],
) -> str:
    raw = json.dumps(
        {
            "v": 2,
            "kind": kind,
            "at": at.isoformat(),
            "key": key,
            "filter": _filter_fingerprint(filters),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_bound_cursor(
    cursor: str | None,
    *,
    kind: str,
    filters: dict[str, str | None],
) -> tuple[datetime | None, str | None]:
    if cursor is None:
        return None, None
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded).decode("utf-8")
        payload = json.loads(decoded)
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid {kind} cursor") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"invalid {kind} cursor")
    if payload.get("v") != 2 or payload.get("kind") != kind:
        raise ValueError(f"invalid {kind} cursor")
    if payload.get("filter") != _filter_fingerprint(filters):
        raise OpsCursorFilterMismatch(f"{kind} cursor filter mismatch")
    try:
        at = datetime.fromisoformat(str(payload["at"]))
        if at.utcoffset() is None:
            raise ValueError("cursor datetime must include a timezone")
        key = str(UUID(str(payload["key"])))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid {kind} cursor") from exc
    return at, key


_IMPORT_JOB_COLUMNS: Final[str] = (
    "job.job_id, job.kind, job.load_batch_id, job.parent_job_id, "
    "request.request_id AS update_request_id, job.payload, job.status, job.progress, "
    "job.current_stage, job.source_checksum, job.error_message, job.dagster_run_id, "
    "job.created_at, job.trigger_kind, "
    "job.operation_key, job.dagster_run_status, job.started_at, "
    "job.finished_at, job.heartbeat_at, memberships.dataset_memberships"
)

_IMPORT_JOB_MEMBERSHIPS_SQL: Final[str] = """
LEFT JOIN LATERAL (
    SELECT COALESCE(
        jsonb_agg(
            jsonb_build_object(
                'import_job_dataset_id', member.import_job_dataset_id,
                'provider_dataset_id', provider_dataset.provider_dataset_id,
                'provider', provider_dataset.provider,
                'dataset_key', provider_dataset.dataset_key,
                'sync_scope', member.sync_scope,
                'operation_key', member.operation_key
            ) ORDER BY member.import_job_dataset_id
        ),
        '[]'::jsonb
    ) AS dataset_memberships
    FROM ops.import_job_datasets AS member
    JOIN provider_sync.provider_datasets AS provider_dataset
      ON provider_dataset.provider_dataset_id = member.provider_dataset_id
    WHERE member.job_id = job.job_id
) AS memberships ON true
"""

_LIST_IMPORT_JOBS_SQL: Final[str] = f"""
SELECT {_IMPORT_JOB_COLUMNS}
FROM ops.import_jobs AS job
LEFT JOIN ops.feature_update_requests AS request ON request.job_id = job.job_id
{_IMPORT_JOB_MEMBERSHIPS_SQL}
WHERE (CAST(:status AS text) IS NULL OR job.status = CAST(:status AS text))
  AND job.quarantined_at IS NULL
  AND job.kind <> 'c6c_cancel_probe'
  AND (CAST(:kind AS text) IS NULL OR job.kind = CAST(:kind AS text))
  AND (
    CAST(:load_batch_id AS uuid) IS NULL
    OR job.load_batch_id = CAST(:load_batch_id AS uuid)
  )
  AND (
    CAST(:parent_job_id AS uuid) IS NULL
    OR job.parent_job_id = CAST(:parent_job_id AS uuid)
  )
  AND (
    CAST(:cursor_created_at AS timestamptz) IS NULL
    OR (job.created_at, job.job_id) < (
        CAST(:cursor_created_at AS timestamptz),
        CAST(:cursor_job_id AS uuid)
    )
  )
ORDER BY job.created_at DESC, job.job_id DESC
LIMIT :limit
"""

_GET_IMPORT_JOB_SQL: Final[str] = f"""
SELECT {_IMPORT_JOB_COLUMNS}
FROM ops.import_jobs AS job
LEFT JOIN ops.feature_update_requests AS request ON request.job_id = job.job_id
{_IMPORT_JOB_MEMBERSHIPS_SQL}
WHERE job.job_id = CAST(:job_id AS uuid)
  AND job.quarantined_at IS NULL
  AND job.kind <> 'c6c_cancel_probe'
"""

_IMPORT_JOB_EVENT_COLUMNS: Final[str] = (
    "event.event_id, event.job_id, event.import_job_dataset_id, "
    "member.provider_dataset_id, member.sync_scope, member.operation_key, "
    "event.feature_id, event.stage, "
    "event.level, event.code, event.message, event.payload, event.occurred_at"
)

_SCOPED_IMPORT_JOB_EVENT_COLUMNS: Final[str] = (
    "event.event_id, event.job_id, event.import_job_dataset_id, "
    "scope_page.provider_dataset_id, scope_page.sync_scope, "
    "scope_page.operation_key, event.feature_id, "
    "event.stage, event.level, event.code, event.message, event.payload, "
    "event.occurred_at"
)


def _scoped_import_job_events_sql(
    *,
    job_id: str | None,
    level: str | None,
    sync_scope: str | None,
    operation_key: str | None,
    cursor_occurred_at: datetime | None,
) -> str:
    """dataset scope 조회를 membership 축 partial index로 경계 짓는다.

    scope 정본은 ``ops.import_job_datasets``고 event가 갖는 것은
    ``import_job_dataset_id`` 하나뿐이다(T-VN-33). 그래서 event를 곧장
    ``(provider_dataset_id, sync_scope, occurred_at DESC)``로 훑는 index는
    존재할 수 없다 — 그 열들을 event에 사본으로 되돌리는 것이 되기 때문이다.

    남는 경계는 member 하나뿐이다: ``idx_import_job_events_member_time``이
    member 별로 이미 ``occurred_at DESC, event_id DESC``로 정렬돼 있으므로
    member 마다 상위 ``:limit``만 뽑아 합치면 전체 상위 ``:limit``이 된다
    (한 member가 전체 상위 N에 N건 넘게 들어갈 수 없다). 그래서 읽는 양이
    scope의 총 event 수가 아니라 **member 수 × :limit**으로 묶인다.

    keyset만 뽑는 CTE로 만든 이유는 그 안쪽 scan을 index-only로 유지하기
    위해서다. payload/message까지 안쪽에서 읽으면 member 마다 heap을 때려
    member 수에 비례한 random I/O가 그대로 살아난다. ``level`` filter도 같은
    이유로 index INCLUDE 열을 쓴다.
    """
    member_clauses: list[str] = [
        "member.provider_dataset_id = CAST(:provider_dataset_id AS bigint)"
    ]
    if sync_scope is not None:
        member_clauses.append("member.sync_scope = CAST(:sync_scope AS text)")
    if operation_key is not None:
        # membership identity는 triple이다 — scope까지만 좁히면 형제 operation의
        # event가 섞여 나온다. member 축 index가 이 열도 이미 앞쪽에 들고 있다.
        member_clauses.append("member.operation_key = CAST(:operation_key AS text)")
    if job_id is not None:
        # composite FK ``fk_import_job_events_job_member (job_id,
        # import_job_dataset_id)`` 때문에 member의 job_id는 그 member에 달린
        # event의 job_id와 같다. member 쪽에 걸어야 member scan 자체가 좁아진다.
        member_clauses.append("member.job_id = CAST(:job_id AS uuid)")
    event_clauses: list[str] = [
        "event.import_job_dataset_id = scope_member.import_job_dataset_id",
        "event.quarantined_at IS NULL",
    ]
    if level is not None:
        event_clauses.append("event.level = CAST(:level AS text)")
    if cursor_occurred_at is not None:
        event_clauses.append(
            "(event.occurred_at, event.event_id) < "
            "(CAST(:cursor_occurred_at AS timestamptz), "
            "CAST(:cursor_event_id AS uuid))"
        )
    member_sql = "\n      AND ".join(member_clauses)
    event_sql = "\n          AND ".join(event_clauses)
    return f"""
WITH scope_member AS (
    SELECT member.import_job_dataset_id, member.provider_dataset_id,
           member.sync_scope, member.operation_key
    FROM ops.import_job_datasets AS member
    WHERE {member_sql}
),
scope_page AS (
    SELECT ranked.event_id, ranked.occurred_at, scope_member.provider_dataset_id,
           scope_member.sync_scope, scope_member.operation_key
    FROM scope_member
    CROSS JOIN LATERAL (
        SELECT event.event_id, event.occurred_at
        FROM ops.import_job_events AS event
        WHERE {event_sql}
        ORDER BY event.occurred_at DESC, event.event_id DESC
        LIMIT :limit
    ) AS ranked
    ORDER BY ranked.occurred_at DESC, ranked.event_id DESC
    LIMIT :limit
)
SELECT {_SCOPED_IMPORT_JOB_EVENT_COLUMNS}
FROM scope_page
JOIN ops.import_job_events AS event ON event.event_id = scope_page.event_id
ORDER BY event.occurred_at DESC, event.event_id DESC
"""


def _list_import_job_events_sql(
    *,
    job_id: str | None,
    level: str | None,
    provider_dataset_id: int | None,
    sync_scope: str | None,
    operation_key: str | None,
    cursor_occurred_at: datetime | None,
    include_direct_children: bool = False,
) -> str:
    """고정 clause만 조합해 각 감사 filter의 B-tree 경로를 보존한다."""
    if provider_dataset_id is not None:
        return _scoped_import_job_events_sql(
            job_id=job_id,
            level=level,
            sync_scope=sync_scope,
            operation_key=operation_key,
            cursor_occurred_at=cursor_occurred_at,
        )
    clauses: list[str] = [
        "event.quarantined_at IS NULL",
    ]
    if job_id is not None:
        if include_direct_children:
            clauses.append(
                "event.job_id IN (SELECT CAST(:job_id AS uuid) UNION ALL "
                "SELECT child.job_id FROM ops.import_jobs AS child "
                "WHERE child.parent_job_id = CAST(:job_id AS uuid) "
                "AND child.kind = 'provider_feature_load' AND child.quarantined_at IS NULL)"
            )
        else:
            clauses.append("event.job_id = CAST(:job_id AS uuid)")
    if level is not None:
        clauses.append("event.level = CAST(:level AS text)")
    if cursor_occurred_at is not None:
        clauses.append(
            "(event.occurred_at, event.event_id) < "
            "(CAST(:cursor_occurred_at AS timestamptz), "
            "CAST(:cursor_event_id AS uuid))"
        )
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return f"""
SELECT {_IMPORT_JOB_EVENT_COLUMNS}
FROM ops.import_job_events AS event
LEFT JOIN ops.import_job_datasets AS member
  ON member.import_job_dataset_id = event.import_job_dataset_id
{where_sql}
ORDER BY event.occurred_at DESC, event.event_id DESC
LIMIT :limit
"""

_CONSISTENCY_COLUMNS: Final[str] = (
    "report_id, batch_id, started_at, finished_at, severity_max, cases, summary"
)

def _consistency_reports_sql(sort: ListSort | None = None) -> str:
    key = f", {sort.key_sql} AS sort_key" if sort else ""
    keyset = (
        sort.keyset_sql
        if sort
        else """(
    CAST(:cursor_started_at AS timestamptz) IS NULL
    OR (started_at, report_id) < (
        CAST(:cursor_started_at AS timestamptz),
        CAST(:cursor_report_id AS uuid)
    )
  )"""
    )
    return f"""
SELECT {_CONSISTENCY_COLUMNS}{key}
FROM ops.feature_consistency_reports
WHERE (
    CAST(:severity_max AS text) IS NULL
    OR severity_max = CAST(:severity_max AS text)
  )
  AND {keyset}
ORDER BY {sort.order_by_sql if sort else "started_at DESC, report_id DESC"}
LIMIT :limit
"""


_LIST_CONSISTENCY_SQL: Final[str] = _consistency_reports_sql()

#: 정렬 칸. 등급은 글자가 아니라 정도 순이다.
_CONSISTENCY_SORTS: Final[dict[str, SortColumn]] = {
    "started_at": SortColumn("started_at", "timestamptz", "desc"),
    "finished_at": SortColumn("finished_at", "timestamptz", "desc"),
    "severity_max": SortColumn(
        "array_position(ARRAY['OK', 'WARN', 'ERROR'], severity_max::text)", "integer", "desc"
    ),
    "case_count": SortColumn(
        "CASE WHEN jsonb_typeof(cases) = 'array' THEN jsonb_array_length(cases) ELSE 0 END",
        "integer",
        "desc",
    ),
}

_LATEST_CONSISTENCY_SQL: Final[str] = f"""
SELECT {_CONSISTENCY_COLUMNS}
FROM ops.feature_consistency_reports
ORDER BY started_at DESC, report_id DESC
LIMIT 1
"""

_ISSUE_COLUMNS: Final[str] = (
    "issue.issue_id, issue.provider_dataset_id, provider_dataset.provider, "
    "provider_dataset.dataset_key, "
    "issue.source_record_key, "
    # DTO가 `feature_id: str | None`이다. 맨몸으로 뽑으면 asyncpg가 `uuid.UUID`를
    # 주고 문자열 비교가 전부 어긋난다 — 출력 이름은 그대로 둔다.
    "CAST(issue.feature_id AS text) AS feature_id, issue.violation_type, "
    "issue.severity, issue.message, issue.payload, issue.status, issue.detected_at, "
    "issue.last_seen_at, issue.resolved_at"
)

def _integrity_issues_sql(sort: ListSort | None = None) -> str:
    key = f", {sort.key_sql} AS sort_key" if sort else ""
    keyset = (
        sort.keyset_sql
        if sort
        else """(
    CAST(:cursor_last_seen_at AS timestamptz) IS NULL
    OR (issue.last_seen_at, issue.issue_id) < (
        CAST(:cursor_last_seen_at AS timestamptz),
        CAST(:cursor_issue_id AS uuid)
    )
  )"""
    )
    return f"""
SELECT {_ISSUE_COLUMNS}{key}
FROM ops.data_integrity_violations AS issue
LEFT JOIN provider_sync.provider_datasets AS provider_dataset
  ON provider_dataset.provider_dataset_id = issue.provider_dataset_id
WHERE (CAST(:status AS text) IS NULL OR issue.status = CAST(:status AS text))
  AND (CAST(:severity AS text) IS NULL OR issue.severity = CAST(:severity AS text))
  AND (
    CAST(:violation_type AS text) IS NULL
    OR issue.violation_type = CAST(:violation_type AS text)
  )
  AND (
    CAST(:provider_dataset_id AS bigint) IS NULL
    OR issue.provider_dataset_id = CAST(:provider_dataset_id AS bigint)
  )
  AND (
    CAST(:provider AS text) IS NULL OR provider_dataset.provider = CAST(:provider AS text)
  )
  AND (
    CAST(:dataset_key AS text) IS NULL
    OR provider_dataset.dataset_key = CAST(:dataset_key AS text)
  )
  AND (CAST(:feature_id AS uuid) IS NULL OR issue.feature_id = CAST(:feature_id AS uuid))
  AND (
    CAST(:q_like AS text) IS NULL
    OR issue.message ILIKE CAST(:q_like AS text)
    -- T-VN-39: `uuid ~~* text` 연산자는 없다. 운영자가 정본 키 조각으로 검색하는
    -- 것을 계속 지원하려면 값을 text로 펴야 한다. 이 절은 파스 단계에서 해석되므로
    -- 고치지 않으면 q를 넘기지 않는 호출까지 전부 42883으로 죽는다.
    OR CAST(issue.feature_id AS text) ILIKE CAST(:q_like AS text)
    OR issue.source_record_key ILIKE CAST(:q_like AS text)
  )
  AND (
    CAST(:bbox_min_lon AS double precision) IS NULL
    OR EXISTS (
        SELECT 1
        FROM feature.features AS f
        WHERE f.feature_id = issue.feature_id
          AND f.coord OPERATOR(x_extension.&&) x_extension.ST_MakeEnvelope(
              CAST(:bbox_min_lon AS double precision),
              CAST(:bbox_min_lat AS double precision),
              CAST(:bbox_max_lon AS double precision),
              CAST(:bbox_max_lat AS double precision), 4326)
    )
  )
  AND {keyset}
ORDER BY {sort.order_by_sql if sort else "issue.last_seen_at DESC, issue.issue_id DESC"}
LIMIT :limit
"""


_LIST_ISSUES_SQL: Final[str] = _integrity_issues_sql()

#: 정렬 칸. PinVi가 자기 문제 목록과 합쳐 보이므로 비교 규칙을 바꾸면 두 저장소를 함께 고친다:
#: ``severity``는 정도 순, 글자 칸은 ``COLLATE "C"``다.
_INTEGRITY_ISSUE_SORTS: Final[dict[str, SortColumn]] = {
    "detected_at": SortColumn("issue.detected_at", "timestamptz", "desc"),
    "severity": SortColumn(
        "array_position(ARRAY['info', 'warning', 'error', 'critical'], issue.severity)",
        "integer",
        "desc",
    ),
    "status": SortColumn('issue.status COLLATE "C"', "text", "asc"),
    "violation_type": SortColumn('issue.violation_type COLLATE "C"', "text", "asc"),
}

_ISSUE_COUNTS_SQL: Final[str] = """
WITH base AS (
  SELECT status, severity, violation_type
  FROM ops.data_integrity_violations
)
SELECT
  COALESCE((
    SELECT jsonb_object_agg(status, n)
    FROM (SELECT status, count(*) AS n FROM base GROUP BY status) AS s
  ), '{}'::jsonb) AS by_status,
  COALESCE((
    SELECT jsonb_object_agg(severity, n)
    FROM (
      SELECT severity, count(*) AS n
      FROM base
      WHERE status IN ('open', 'acknowledged')
      GROUP BY severity
    ) AS s
  ), '{}'::jsonb) AS by_severity,
  COALESCE((
    SELECT jsonb_object_agg(violation_type, n)
    FROM (
      SELECT violation_type, count(*) AS n
      FROM base
      WHERE status IN ('open', 'acknowledged')
      GROUP BY violation_type
    ) AS s
  ), '{}'::jsonb) AS by_type,
  (
    SELECT count(*)
    FROM base
    WHERE status IN ('open', 'acknowledged')
  ) AS open_total
"""


def _row_to_import_job(row: Any) -> OpsImportJob:
    dataset_memberships = tuple(
        OpsImportJobDataset(
            import_job_dataset_id=str(item["import_job_dataset_id"]),
            provider_dataset_id=int(item["provider_dataset_id"]),
            provider=str(item["provider"]),
            dataset_key=str(item["dataset_key"]),
            sync_scope=str(item["sync_scope"]),
            operation_key=str(item["operation_key"]),
        )
        for item in _json_list(row.dataset_memberships)
    )
    return OpsImportJob(
        job_id=str(row.job_id),
        kind=str(row.kind),
        load_batch_id=str(row.load_batch_id) if row.load_batch_id else None,
        parent_job_id=str(row.parent_job_id) if row.parent_job_id else None,
        update_request_id=(
            str(row.update_request_id) if row.update_request_id is not None else None
        ),
        payload=_json_dict(row.payload),
        status=str(row.status),
        progress=int(row.progress),
        current_stage=row.current_stage,
        source_checksum=row.source_checksum,
        error_message=row.error_message,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        heartbeat_at=row.heartbeat_at,
        dagster_run_id=row.dagster_run_id,
        dataset_memberships=dataset_memberships,
        trigger_kind=getattr(row, "trigger_kind", None),
        operation_key=getattr(row, "operation_key", None),
        dagster_run_status=getattr(row, "dagster_run_status", None),
    )


def _row_to_import_job_event(row: Any) -> OpsImportJobEvent:
    return OpsImportJobEvent(
        event_id=str(row.event_id),
        job_id=str(row.job_id),
        import_job_dataset_id=(
            str(row.import_job_dataset_id)
            if row.import_job_dataset_id is not None
            else None
        ),
        provider_dataset_id=(
            int(row.provider_dataset_id)
            if row.provider_dataset_id is not None
            else None
        ),
        sync_scope=(str(row.sync_scope) if row.sync_scope is not None else None),
        operation_key=(
            str(row.operation_key) if row.operation_key is not None else None
        ),
        feature_id=row.feature_id,
        stage=row.stage,
        level=str(row.level),
        code=row.code,
        message=str(row.message),
        payload=_json_dict(row.payload),
        occurred_at=row.occurred_at,
    )


def _row_to_consistency(row: Any) -> OpsConsistencyReport:
    return OpsConsistencyReport(
        report_id=str(row.report_id),
        batch_id=str(row.batch_id),
        started_at=row.started_at,
        finished_at=row.finished_at,
        severity_max=str(row.severity_max),
        cases=_json_list(row.cases),
        summary=_json_dict(row.summary),
    )


def _row_to_issue(row: Any) -> OpsIntegrityIssue:
    return OpsIntegrityIssue(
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


async def list_ops_import_jobs(
    session: AsyncSession,
    *,
    status: str | None = None,
    kind: str | None = None,
    load_batch_id: str | None = None,
    parent_job_id: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> OpsImportJobPage:
    """``ops.import_jobs``를 ``created_at DESC, job_id DESC`` cursor로 조회한다."""
    page_size = _limit(limit)
    cursor_created_at, cursor_job_id = _decode_cursor(cursor, kind="import_jobs")
    rows = (
        await session.execute(
            text(_LIST_IMPORT_JOBS_SQL),
            {
                "status": status,
                "kind": kind,
                "load_batch_id": load_batch_id,
                "parent_job_id": parent_job_id,
                "cursor_created_at": cursor_created_at,
                "cursor_job_id": cursor_job_id,
                "limit": page_size + 1,
            },
        )
    ).all()
    items = tuple(_row_to_import_job(row) for row in rows[:page_size])
    next_cursor = (
        _encode_cursor("import_jobs", at=items[-1].created_at, key=items[-1].job_id)
        if len(rows) > page_size and items
        else None
    )
    return OpsImportJobPage(items=items, next_cursor=next_cursor)


async def get_ops_import_job(
    session: AsyncSession,
    job_id: str,
) -> OpsImportJob | None:
    """``ops.import_jobs`` 단건 조회."""
    row = (
        await session.execute(text(_GET_IMPORT_JOB_SQL), {"job_id": job_id})
    ).one_or_none()
    return _row_to_import_job(row) if row is not None else None


async def list_ops_import_job_events(
    session: AsyncSession,
    job_id: str | None = None,
    *,
    level: str | None = None,
    provider_dataset_id: int | None = None,
    sync_scope: str | None = None,
    operation_key: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    include_direct_children: bool = False,
) -> OpsImportJobEventPage:
    """event를 시간 역순으로 조회한다.

    ``sync_scope``는 canonical provider_dataset_id와 함께 준 경우에만 허용한다.
    event identity와 exact-scope partial index에서 cursor/LIMIT 전에 제한한다.
    """
    if provider_dataset_id is not None and provider_dataset_id <= 0:
        raise ValueError("provider_dataset_id must be greater than 0")
    if sync_scope is not None and provider_dataset_id is None:
        raise ValueError("sync_scope event filter requires provider_dataset_id")
    # ``operation_key``도 같은 규칙이다. 없으면 아래 SQL 조립이 그 축을 **조용히
    # 버리고** 전체 이벤트를 돌려준다 — cursor 지문에는 들어 있으므로 호출자는
    # 좁혀진 결과라 믿는다. 축 하나만 fail-open인 것은 규칙이 아니라 누락이다.
    # HTTP 경계(`_canonical_dataset_filter`)가 오늘은 막지만, 이 함수는 호출자가
    # 셋인 공유 내부 API이므로 여기서 닫는다.
    if operation_key is not None and provider_dataset_id is None:
        raise ValueError("operation_key event filter requires provider_dataset_id")
    if sync_scope is not None:
        parse_canonical_sync_scope(sync_scope)
    if include_direct_children and (job_id is None or provider_dataset_id is not None):
        raise ValueError("child event history requires only an exact root job")
    page_size = _limit(limit)
    cursor_filters = {
        "job_id": job_id,
        "level": level,
        "provider_dataset_id": str(provider_dataset_id) if provider_dataset_id else None,
        "sync_scope": sync_scope,
        # cursor는 filter 집합에 묶인다 — operation_key를 빼면 다른 filter로 발급한
        # cursor를 재사용해 페이지가 조용히 어긋난다.
        "operation_key": operation_key,
    }
    if include_direct_children:
        cursor_filters["include_direct_children"] = "true"
    cursor_occurred_at, cursor_event_id = _decode_bound_cursor(
        cursor,
        kind="import_job_events",
        filters=cursor_filters,
    )
    sql = _list_import_job_events_sql(
        job_id=job_id,
        level=level,
        provider_dataset_id=provider_dataset_id,
        sync_scope=sync_scope,
        operation_key=operation_key,
        cursor_occurred_at=cursor_occurred_at,
        include_direct_children=include_direct_children,
    )
    rows = (
        await session.execute(
            text(sql),
            {
                "job_id": job_id,
                "level": level,
                "provider_dataset_id": provider_dataset_id,
                "sync_scope": sync_scope,
                "operation_key": operation_key,
                "cursor_occurred_at": cursor_occurred_at,
                "cursor_event_id": cursor_event_id,
                "limit": page_size + 1,
            },
        )
    ).all()
    items = tuple(_row_to_import_job_event(row) for row in rows[:page_size])
    next_cursor = (
        _encode_bound_cursor(
            "import_job_events",
            at=items[-1].occurred_at,
            key=items[-1].event_id,
            filters=cursor_filters,
        )
        if len(rows) > page_size and items
        else None
    )
    return OpsImportJobEventPage(items=items, next_cursor=next_cursor)


async def list_ops_consistency_reports(
    session: AsyncSession,
    *,
    severity_max: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    sort: str | None = None,
    order: SortOrder | None = None,
) -> OpsConsistencyReportPage:
    """최근 consistency report 목록을 조회한다."""
    page_size = _limit(limit)
    list_sort = resolve_list_sort(
        list_name="consistency_reports_sorted",
        columns=_CONSISTENCY_SORTS,
        id_columns=(("report_id", "uuid"),),
        sort=sort,
        order=order,
        cursor=cursor,
        filters={"severity_max": severity_max},
    )
    if list_sort is not None:
        sorted_rows = (
            await session.execute(
                text(_consistency_reports_sql(list_sort)),
                {"severity_max": severity_max, "limit": page_size + 1, **list_sort.params},
            )
        ).all()
        reports = tuple(_row_to_consistency(row) for row in sorted_rows[:page_size])
        return OpsConsistencyReportPage(
            items=reports,
            next_cursor=list_sort.cursor(
                value=sorted_rows[page_size - 1].sort_key, ids=(reports[-1].report_id,)
            )
            if len(sorted_rows) > page_size
            else None,
        )
    cursor_started_at, cursor_report_id = _decode_cursor(
        cursor, kind="consistency_reports"
    )
    rows = (
        await session.execute(
            text(_LIST_CONSISTENCY_SQL),
            {
                "severity_max": severity_max,
                "cursor_started_at": cursor_started_at,
                "cursor_report_id": cursor_report_id,
                "limit": page_size + 1,
            },
        )
    ).all()
    items = tuple(_row_to_consistency(row) for row in rows[:page_size])
    next_cursor = (
        _encode_cursor(
            "consistency_reports", at=items[-1].started_at, key=items[-1].report_id
        )
        if len(rows) > page_size and items
        else None
    )
    return OpsConsistencyReportPage(items=items, next_cursor=next_cursor)


async def get_latest_consistency_report(
    session: AsyncSession,
) -> OpsConsistencyReport | None:
    """가장 최근 consistency report 1건 조회."""
    row = (await session.execute(text(_LATEST_CONSISTENCY_SQL))).one_or_none()
    return _row_to_consistency(row) if row is not None else None


async def list_ops_integrity_issues(
    session: AsyncSession,
    *,
    status: str | None = "open",
    severity: str | None = None,
    violation_type: str | None = None,
    provider_dataset_id: int | None = None,
    provider: str | None = None,
    dataset_key: str | None = None,
    feature_id: str | None = None,
    q: str | None = None,
    bbox: tuple[float, float, float, float] | None = None,
    limit: int = 50,
    cursor: str | None = None,
    sort: str | None = None,
    order: SortOrder | None = None,
) -> OpsIntegrityIssuePage:
    """``ops.data_integrity_violations`` issue 목록을 조회한다.

    ``q``는 message/feature_id/source_record_key의 부분일치(ILIKE),
    ``bbox``는 연결 feature 좌표가 ``(min_lon, min_lat, max_lon, max_lat)``
    안에 드는 이슈만 남긴다(ADR-012: STORED ``coord`` 4326 GiST ``&&``, feature_id가
    없는 이슈는 제외). 둘 다 ``None``이면 필터하지 않는다.
    """
    if provider_dataset_id is not None and provider_dataset_id <= 0:
        raise ValueError("provider_dataset_id must be greater than 0")
    page_size = _limit(limit)
    bbox_min_lon, bbox_min_lat, bbox_max_lon, bbox_max_lat = (
        bbox if bbox is not None else (None, None, None, None)
    )
    params: dict[str, Any] = {
        "status": status,
        "severity": severity,
        "violation_type": violation_type,
        "provider_dataset_id": provider_dataset_id,
        "provider": provider,
        "dataset_key": dataset_key,
        "feature_id": feature_id,
        "q_like": f"%{q}%" if q else None,
        "bbox_min_lon": bbox_min_lon,
        "bbox_min_lat": bbox_min_lat,
        "bbox_max_lon": bbox_max_lon,
        "bbox_max_lat": bbox_max_lat,
    }
    list_sort = resolve_list_sort(
        list_name="integrity_issues_sorted",
        columns=_INTEGRITY_ISSUE_SORTS,
        id_columns=(("issue.issue_id", "uuid"),),
        sort=sort,
        order=order,
        cursor=cursor,
        filters=params,
    )
    if list_sort is not None:
        sorted_rows = (
            await session.execute(
                text(_integrity_issues_sql(list_sort)),
                {**params, "limit": page_size + 1, **list_sort.params},
            )
        ).all()
        issues = tuple(_row_to_issue(row) for row in sorted_rows[:page_size])
        return OpsIntegrityIssuePage(
            items=issues,
            next_cursor=list_sort.cursor(
                value=sorted_rows[page_size - 1].sort_key, ids=(issues[-1].issue_id,)
            )
            if len(sorted_rows) > page_size
            else None,
        )
    cursor_last_seen_at, cursor_issue_id = _decode_cursor(
        cursor, kind=_INTEGRITY_ISSUES_CURSOR_KIND
    )
    rows = (
        await session.execute(
            text(_LIST_ISSUES_SQL),
            {
                **params,
                "cursor_last_seen_at": cursor_last_seen_at,
                "cursor_issue_id": cursor_issue_id,
                "limit": page_size + 1,
            },
        )
    ).all()
    items = tuple(_row_to_issue(row) for row in rows[:page_size])
    next_cursor = (
        _encode_cursor(
            _INTEGRITY_ISSUES_CURSOR_KIND,
            at=items[-1].last_seen_at,
            key=items[-1].issue_id,
        )
        if len(rows) > page_size and items
        else None
    )
    return OpsIntegrityIssuePage(items=items, next_cursor=next_cursor)


async def get_ops_integrity_issue_counts(
    session: AsyncSession,
) -> OpsIntegrityIssueCounts:
    """열린 운영 issue 집계."""
    row = (await session.execute(text(_ISSUE_COUNTS_SQL))).one()
    by_status = {str(k): int(v) for k, v in _json_dict(row.by_status).items()}
    by_severity = {str(k): int(v) for k, v in _json_dict(row.by_severity).items()}
    by_type = {str(k): int(v) for k, v in _json_dict(row.by_type).items()}
    return OpsIntegrityIssueCounts(
        open_total=int(row.open_total),
        by_status=by_status,
        by_severity=by_severity,
        by_type=by_type,
    )
