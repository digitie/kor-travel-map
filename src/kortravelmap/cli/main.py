"""``kortravelmap.cli.main`` — ``kor-travel-map`` CLI entry-point (ADR-022/039).

Sprint 4 §2.8 CLI. read-only ``status`` + mutate ``import``(MOIS Step A bulk 적재)
명령을 제공한다.

명령
----
- ``ktmctl status`` — 운영 현황 카운트 출력 (read-only, mutex 없음).
- ``ktmctl consistency-report`` — ADR-033 F1~F9 정합성 dry-run Markdown/JSON
  리포트 출력 (read-only 기본, mutex 없음).
- ``ktmctl mois-authority-changes <source-db> [--apply]`` — 행정구역 개편 등으로 기관 코드가 바뀐
  인허가 장소를 찾고, ``--apply``면 장소 번호를 지킨 채 식별값을 옮긴다. ``import mois``도 시작하기
  전에 같은 검사를 거친다.
- ``ktmctl reconcile-abandon <dagster-run-id> --dagster-status <STATUS|missing>`` — reconcile
  sensor가 넘기지 못하는 run을 운영자가 넘긴다(ADR-112 결정 4, ``failure="operator"``). 무엇을
  할지는 DB 상태가 정한다. 같은 run의 ensure·reconcile과는 DB lineage advisory lock이 직렬화하므로
  CLI에서 별도 mutex를 다시 감싸지 않는다(ADR-039).
- ``ktmctl import mois <records-file>`` — provider가 export한 NDJSON snapshot을
  읽어 MOIS 인허가 feature를 적재한다 (Step A bulk). ``run_mois_license_bulk_job``이
  ``import:python-mois-api:<dataset>`` advisory lock으로 단일 워커 직렬화(ADR-039)
  + ``import_jobs`` 추적(ADR-011)을 수행하므로 CLI에서 별도 mutex를 다시 감싸지
  않는다(같은 키). 다른 워커가 적재 중이면 skip(exit 3).

``import``은 ADR-006상 provider 라이브러리를 런타임 import하지 않고, provider가
외부에서 만든 **provider-neutral NDJSON 파일**(``cli.records``)을 record source로
주입받는다. ``--geocoder-url``을 주면 좌표 → bjd_code 보강(kor-travel-geo REST)을 켠다.

engine은 ``KorTravelMapSettings.pg_dsn``에서 만들고 호출 종료 시 dispose한다
(ADR-004 — 호출자 소유). DSN은 ``--dsn`` 또는 ``KOR_TRAVEL_MAP_PG_DSN`` 환경변수.

ADR 참조
--------
- ADR-002 — async-only (CLI는 ``asyncio.run``으로 진입)
- ADR-006 — provider 라이브러리 미import (record source는 NDJSON 주입)
- ADR-011 — ``import_jobs`` 작업 추적
- ADR-054 — CLI 명령 이름 ``ktmctl``
- ADR-039 — CLI mutex (mutate 명령은 advisory lock; status는 read-only)
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from kortravelcommon.pg_errors import original_sqlstate
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from kortravelmap.cli.consistency_report import (
    ConsistencyReportOptions,
    load_file_object_refs,
    render_consistency_report_json,
    render_consistency_report_markdown,
)
from kortravelmap.cli.mutex import dedup_merge_lock_key, try_mutex_lock
from kortravelmap.cli.records import MoisLicenseJsonRecord, iter_mois_license_records
from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.core import DATASET_WIDE_SYNC_SCOPE, kst_now
from kortravelmap.core.exceptions import GeoAuthNotConfiguredError
from kortravelmap.core.iso_datetime import parse_iso_datetime
from kortravelmap.infra.consistency import (
    BACKUP_LAST_SUCCESS_WARN_SECONDS,
    DEDUP_PENDING_WARN_THRESHOLD,
    DEDUP_SCORE_REGRESSION_WARN_POINTS,
    PROVIDER_LAST_SUCCESS_WARN_SECONDS,
)
from kortravelmap.infra.db import make_async_engine
from kortravelmap.infra.merge_repo import MergeError
from kortravelmap.infra.status_repo import dedup_fp_stats
from kortravelmap.mois import DEFAULT_BATCH_SIZE as MOIS_DEFAULT_BATCH_SIZE
from kortravelmap.mois_authority_changes import (
    AuthorityChange,
    AuthorityChanges,
    LicenseRowKey,
    apply_authority_changes,
    find_authority_changes,
    missing_entity_ids,
    read_license_row_keys,
    record_distinct_places,
)
from kortravelmap.providers.mois import (
    AUTHORITY_KEYED_SERVICE_SLUGS,
    PROMOTED_SERVICE_SLUGS,
    license_has_source_identity,
    license_source_entity_id,
)
from kortravelmap.providers.mois import DATASET_KEY_BULK as MOIS_DATASET_KEY_BULK
from kortravelmap.providers.mois import DATASET_KEY_HISTORY as MOIS_DATASET_KEY_HISTORY
from kortravelmap.settings import KorTravelMapSettings

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator, Sequence

    from sqlalchemy.ext.asyncio import AsyncEngine

    from kortravelmap.geocoding import AddressResolver, ReverseGeocoder
    from kortravelmap.infra.merge_repo import MergeOutcome
    from kortravelmap.infra.status_repo import StatusCounts
    from kortravelmap.mois import (
        MoisBulkJobResult,
        MoisClosedJobResult,
        MoisIncrementalJobResult,
    )

__all__ = ["main", "build_parser"]

# mutate 명령이 다른 워커와 충돌(advisory lock 미획득)해 skip된 경우의 exit code —
# 실패(1)와 구분해 운영 스크립트가 재시도/대기 판단에 쓴다.
_EXIT_LOCK_SKIPPED = 3
# 입력 오류(파일 없음 / review_id 없음·이미 검토) — 재시도 무의미.
_EXIT_INVALID = 2


def build_parser() -> argparse.ArgumentParser:
    """``ktmctl`` argparse 파서 구성."""
    parser = argparse.ArgumentParser(
        prog="ktmctl",
        description="kor-travel-map 운영 CLI (지도 feature 적재/조회).",
    )
    parser.add_argument(
        "--dsn",
        default=None,
        help="PostgreSQL async DSN (미지정 시 KOR_TRAVEL_MAP_PG_DSN 환경변수/기본값).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    status_p = sub.add_parser(
        "status", help="운영 현황 카운트 출력 (read-only)."
    )
    status_p.set_defaults(func=_cmd_status)

    consistency_p = sub.add_parser(
        "consistency-report",
        help="ADR-033 F1~F9 정합성 dry-run report 출력 (read-only 기본).",
    )
    consistency_p.add_argument(
        "--batch-id",
        default=None,
        help="리포트 batch_id. 미지정 시 새 UUID 생성.",
    )
    consistency_p.add_argument(
        "--persist",
        action="store_true",
        help="dry-run 대신 ops.feature_consistency_reports에 리포트를 저장한다.",
    )
    consistency_p.add_argument(
        "--format",
        choices=["markdown", "json"],
        default="markdown",
        help="출력 형식. 기본 markdown.",
    )
    consistency_p.add_argument(
        "--output",
        default=None,
        help="출력 파일 경로. 미지정 시 stdout.",
    )
    consistency_p.add_argument(
        "--sample-limit",
        type=int,
        default=20,
        help="케이스별 sample id 최대 개수. 기본 20.",
    )
    consistency_p.add_argument(
        "--dedup-pending-threshold",
        type=int,
        default=DEDUP_PENDING_WARN_THRESHOLD,
        help=f"F4 pending dedup WARN threshold. 기본 {DEDUP_PENDING_WARN_THRESHOLD}.",
    )
    consistency_p.add_argument(
        "--provider-last-success-sla-seconds",
        type=int,
        default=PROVIDER_LAST_SUCCESS_WARN_SECONDS,
        help=(
            "F5 provider last_success 기본 SLA seconds. "
            f"기본 {PROVIDER_LAST_SUCCESS_WARN_SECONDS}."
        ),
    )
    consistency_p.add_argument(
        "--dedup-score-regression-warn-points",
        type=float,
        default=DEDUP_SCORE_REGRESSION_WARN_POINTS,
        help=f"F7 score regression WARN points. 기본 {DEDUP_SCORE_REGRESSION_WARN_POINTS:g}.",
    )
    consistency_p.add_argument(
        "--known-file-objects",
        default=None,
        help=(
            "F8 객체 저장소 snapshot JSON/JSONL 경로. 각 항목은 storage_backend, bucket, "
            "object_key를 가진다."
        ),
    )
    consistency_p.add_argument(
        "--backup-root",
        default=None,
        help=(
            "F9 backup artifact 루트 경로(api settings의 ``backup_root``). 미지정이면 "
            "F9는 아무것도 재지 않고 observed=false로 남는다 — 정상 판정이 아니다."
        ),
    )
    consistency_p.add_argument(
        "--backup-last-success-sla-seconds",
        type=int,
        default=None,
        help=(
            "F9 backup 최신 성공 SLA seconds. 미지정이면 settings의 "
            "``backup_last_success_warn_hours``(env "
            "``KOR_TRAVEL_MAP_BACKUP_LAST_SUCCESS_WARN_HOURS``)를 쓰고, 그것도 없으면 "
            f"{BACKUP_LAST_SUCCESS_WARN_SECONDS}(=48h, 예약 주기 24h의 2배)다. "
            "**설정을 읽는 자리가 여기뿐이다** — 종전에는 이 기본값이 모듈 상수라 "
            "env를 바꿔도 아무 일이 없었다(2026-09-16 적대 리뷰)."
        ),
    )
    consistency_p.add_argument(
        "--fail-on-error",
        action="store_true",
        help="severity_max=ERROR이면 report 출력 후 exit 1.",
    )
    consistency_p.set_defaults(func=_cmd_consistency_report)

    import_p = sub.add_parser(
        "import",
        help="provider snapshot(NDJSON)을 읽어 feature 적재 (mutate, advisory lock).",
    )
    import_sub = import_p.add_subparsers(dest="provider", required=True)
    mois_p = import_sub.add_parser(
        "mois",
        help="MOIS 인허가 Step A bulk 적재 (NDJSON snapshot → import_jobs 추적).",
    )
    mois_p.add_argument(
        "records_file",
        help="MOIS 인허가 NDJSON snapshot 파일(한 줄당 JSON object). cli.records 계약.",
    )
    mois_p.add_argument(
        "--mode",
        choices=["bulk", "incremental", "closed"],
        default="bulk",
        help=(
            "bulk(Step A — 전체 snapshot + 부재분 soft-delete) / "
            "incremental(Step B — 변경분 upsert + cursor 전진, prune 없음) / "
            "closed(Step C — 폐업·취소 record의 대응 feature를 inactive 전환). 기본 bulk."
        ),
    )
    mois_p.add_argument(
        "--dataset-key",
        default=None,
        help=(
            "적재 dataset_key. 미지정 시 모드별 기본 — bulk="
            f"{MOIS_DATASET_KEY_BULK} / incremental={MOIS_DATASET_KEY_HISTORY}."
        ),
    )
    mois_p.add_argument(
        "--cursor",
        default=None,
        help=(
            "incremental 전용(필수) — 이번 적재 후 저장할 cursor 값. "
            "``{\"last_modified_date\": <값>}``로 provider_sync_state에 기록."
        ),
    )
    mois_p.add_argument(
        "--sync-scope",
        default=DATASET_WIDE_SYNC_SCOPE,
        help=(
            "incremental cursor scope (provider_sync_state.sync_scope, 기본 "
            f"{DATASET_WIDE_SYNC_SCOPE})."
        ),
    )
    mois_p.add_argument(
        "--batch-size",
        type=int,
        default=MOIS_DEFAULT_BATCH_SIZE,
        help=f"streaming 배치 크기 (기본 {MOIS_DEFAULT_BATCH_SIZE}).",
    )
    mois_p.add_argument(
        "--geocoder-url",
        default=None,
        help=(
            "kor-travel-geo REST base URL(예: http://127.0.0.1:12501). 주면 좌표 → "
            "bjd_code 역지오코딩 보강을 켠다. 미지정 시 mois legal_dong_code만 사용."
        ),
    )
    mois_p.add_argument(
        "--source-checksum",
        default=None,
        help="snapshot 체크섬(import_jobs.source_checksum 기록용, 선택).",
    )
    mois_p.set_defaults(func=_cmd_import_mois)

    merge_p = sub.add_parser(
        "dedup-merge",
        help=(
            "검토 큐 후보 1쌍을 병합 (mutate, advisory lock; ADR-016). "
            "DSN은 API runtime 로그인이어야 한다 — 0222 merge procedure는 admin executor만 "
            "실행할 수 있어 superuser/migrator DSN은 42501로 거부된다."
        ),
    )
    merge_p.add_argument(
        "review_id",
        help="ops.dedup_review_queue.review_id (UUID). status로 후보 목록 확인.",
    )
    merge_p.add_argument(
        "--merged-by",
        default=None,
        help="병합 수행자(운영자 ID 등). feature_merge_history.merged_by 기록.",
    )
    merge_p.add_argument(
        "--reason",
        default=None,
        help="병합 사유(선택). history.reason + 큐 decision_reason 기록.",
    )
    merge_p.set_defaults(func=_cmd_dedup_merge)

    authority_p = sub.add_parser(
        "mois-authority-changes",
        help=(
            "기관 코드가 바뀐 인허가 장소를 찾는다(read-only). --apply면 장소 번호를 지킨 채 "
            "식별값을 새 기관 코드로 옮긴다."
        ),
    )
    authority_p.add_argument(
        "source_db", help="다 받은 MOIS 소스 SQLite 파일(KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH)."
    )
    authority_p.add_argument(
        "--pair",
        action="append",
        default=[],
        metavar="OLD=NEW",
        help=(
            "자동으로 짝을 정하지 못한 장소를 직접 지정한다(반복 가능). "
            "예: golf_courses::3000000::A1=golf_courses::3010000::A1"
        ),
    )
    authority_p.add_argument(
        "--distinct",
        action="append",
        default=[],
        metavar="OLD=NEW",
        help="서로 다른 업체라고 확인한 짝(반복 가능). --apply와 함께 쓰면 다음부터 묻지 않는다.",
    )
    authority_p.add_argument(
        "--apply",
        action="store_true",
        help=(
            "찾은 것과 --pair로 준 것을 옮기고 --distinct로 준 것을 기록한다. "
            "모든 적재가 멈춘 동안에만 쓴다."
        ),
    )
    authority_p.set_defaults(func=_cmd_mois_authority_changes)

    abandon_p = sub.add_parser(
        "reconcile-abandon",
        help=(
            "reconcile sensor가 넘기지 못하는 Dagster run을 수동으로 닫는다(mutate; ADR-112). "
            "DSN은 Dagster runtime 로그인(provider executor)이어야 한다."
        ),
    )
    abandon_p.add_argument("dagster_run_id", help="닫을 Dagster run id.")
    abandon_p.add_argument(
        "--dagster-status",
        required=True,
        choices=[*_ABANDON_DAGSTER_STATUSES, "missing"],
        help=(
            "Dagster UI에서 확인한 run 상태. run이 storage에 없을 때만 missing — 이 값은 확인하지 "
            "않고 믿으므로, 아직 도는 run에 missing을 주면 그 root가 닫힌다. "
            "도는 run이면 닫지 않는다."
        ),
    )
    abandon_p.add_argument(
        "--finished-at",
        default=None,
        help="Dagster run 종료 시각(ISO 8601, timezone 포함). 모르면 생략.",
    )
    abandon_p.set_defaults(func=_cmd_reconcile_abandon)

    plan_p = sub.add_parser(
        "mcst-theme-plan",
        help=(
            "기존 MCST Feature의 ADR-121 전환 dry-run 계획(read-only). dataset별 "
            "retire/attach/collapse/keep/ambiguous 개수와 표본을 JSON으로 출력한다."
        ),
    )
    plan_p.add_argument(
        "--samples", type=int, default=50, help="dataset×action마다 뽑을 표본 수(기본 50)."
    )
    plan_p.add_argument(
        "--ids-out",
        default=None,
        help="퇴역 예정 Feature를 feature_id<TAB>action<TAB>target 한 줄씩 쓸 파일.",
    )
    plan_p.add_argument(
        "--plan-out",
        default=None,
        help="전환 실행 계획(JSON, plan_sha256 포함)을 쓸 파일 — mcst-theme-transition 입력.",
    )
    plan_p.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="DATASET:ACTION",
        help=(
            "이 dataset의 이 action(attach|collapse|retire)을 전환하지 않는다(반복 가능). "
            "dataset은 dataset_key 또는 slug(_csv 생략 가능). 계획에 기록되고 plan_sha256에 든다."
        ),
    )
    plan_p.add_argument(
        "--exclude-feature-ids",
        default=None,
        metavar="FILE",
        help="전환하지 않을 장소의 feature_id 목록 파일(한 줄에 하나, # 주석).",
    )
    plan_p.set_defaults(func=_cmd_mcst_theme_plan)

    transition_p = sub.add_parser(
        "mcst-theme-transition",
        help=(
            "ADR-121 전환 계획을 batch로 실행한다. 기본은 리허설(batch마다 되감음). "
            "--execute는 되돌릴 수 없다 — --confirm-plan-sha256이 계획과 같아야 한다. "
            "DSN은 API runtime 로그인(ktm_feature_service)이어야 한다."
        ),
    )
    transition_p.add_argument("plan_file", help="mcst-theme-plan --plan-out이 쓴 계획 JSON.")
    transition_p.add_argument("--batch-size", type=int, default=500)
    transition_p.add_argument(
        "--max-batches", type=int, default=None, help="앞에서부터 이 수의 batch만(시험용)."
    )
    transition_p.add_argument(
        "--sample-per-action",
        type=int,
        default=None,
        help="리허설 전용: action마다 앞 N개만 실행하고 되감는다.",
    )
    transition_p.add_argument("--execute", action="store_true", help="commit한다(되돌릴 수 없다).")
    transition_p.add_argument(
        "--confirm-plan-sha256",
        default=None,
        help="--execute일 때 필수. 계획 파일의 plan_sha256과 정확히 같아야 한다.",
    )
    transition_p.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="DATASET:ACTION",
        help=(
            "계획을 뽑을 때 준 --exclude를 그대로 다시 준다(반복). 계획에 기록된 제외와 "
            "정확히 같지 않으면 리허설·실행 모두 거부한다(제외 없는 계획은 생략)."
        ),
    )
    transition_p.set_defaults(func=_cmd_mcst_theme_transition)

    undo_p = sub.add_parser(
        "mcst-theme-transition-undo",
        help=(
            "실행한 ADR-121 전환을 장부로 되돌린다(나중 batch부터). 기본은 리허설(되감음). "
            "전환 뒤 바뀐 Feature는 건너뛴다. DSN은 API runtime 로그인이어야 한다."
        ),
    )
    undo_p.add_argument("plan_sha256", help="되돌릴 전환 계획의 plan_sha256.")
    undo_p.add_argument(
        "--last-batches", type=int, default=None, help="나중에 실행한 것부터 이 수의 batch만."
    )
    undo_p.add_argument(
        "--feature-id",
        action="append",
        default=None,
        metavar="UUID",
        help="퇴역한 이 Feature만 되돌린다(반복 가능).",
    )
    undo_p.add_argument("--execute", action="store_true", help="commit한다.")
    undo_p.set_defaults(func=_cmd_mcst_theme_transition_undo)

    pairs_p = sub.add_parser(
        "mcst-theme-transition-pairs",
        help="실행한 전환의 옛·새 장소 짝을 파일로 쓴다(읽기 전용) — PinVi 참조 옮기기 입력.",
    )
    pairs_p.add_argument("plan_sha256", help="실행한 전환 계획의 plan_sha256.")
    pairs_p.add_argument("--out", required=True, help="짝 파일(JSON)을 쓸 경로.")
    pairs_p.set_defaults(func=_cmd_mcst_theme_transition_pairs)

    return parser


def _format_status(counts: StatusCounts) -> str:
    lines = [
        "features:",
        f"  total={counts.features_total} "
        f"active={counts.features_active} inactive={counts.features_inactive}",
    ]
    if counts.features_by_kind:
        kinds = ", ".join(
            f"{k}={v}" for k, v in sorted(counts.features_by_kind.items())
        )
        lines.append(f"  by_kind: {kinds}")
    if counts.source_records_by_provider:
        provs = ", ".join(
            f"{k}={v}"
            for k, v in sorted(counts.source_records_by_provider.items())
        )
        lines.append(f"source_records by_provider: {provs}")
    if counts.import_jobs_by_status:
        jobs = ", ".join(
            f"{k}={v}" for k, v in sorted(counts.import_jobs_by_status.items())
        )
        lines.append(f"import_jobs by_status: {jobs}")
    if counts.dedup_queue_by_status:
        dq = ", ".join(
            f"{k}={v}" for k, v in sorted(counts.dedup_queue_by_status.items())
        )
        lines.append(f"dedup_review_queue by_status: {dq}")
        fp = dedup_fp_stats(counts.dedup_queue_by_status)
        if fp.resolved and fp.precision is not None and fp.fp_rate is not None:
            lines.append(
                f"dedup FP(운영): resolved={fp.resolved} "
                f"confirmed={fp.confirmed} rejected={fp.rejected} "
                f"precision={fp.precision:.3f} fp_rate={fp.fp_rate:.3f}"
            )
        else:
            lines.append(
                f"dedup FP(운영): 검토 완료 후보 없음 "
                f"(pending={fp.pending}, ignored={fp.ignored})"
            )
    return "\n".join(lines)


def _resolve_dsn(args: argparse.Namespace) -> str:
    if args.dsn:
        return str(args.dsn)
    dsn = KorTravelMapSettings().pg_dsn
    if dsn is None:
        raise ValueError("--dsn or KOR_TRAVEL_MAP_PG_DSN is required")
    return dsn.get_secret_value()


async def _cmd_status(args: argparse.Namespace) -> int:
    engine = make_async_engine(_resolve_dsn(args))
    try:
        async with AsyncKorTravelMapClient(engine) as client:
            counts = await client.status_counts()
        print(_format_status(counts))
    finally:
        await engine.dispose()
    return 0


async def _cmd_consistency_report(args: argparse.Namespace) -> int:
    known_file_objects = None
    known_source = None
    known_count = None
    if args.known_file_objects is not None:
        path = Path(args.known_file_objects)
        if not path.is_file():  # noqa: ASYNC240  # CLI 진입 1회 stat
            print(f"consistency-report: snapshot 파일 없음 — {path}", file=sys.stderr)
            return _EXIT_INVALID
        try:
            known_file_objects = load_file_object_refs(path)
        except ValueError as exc:
            print(f"consistency-report: {exc}", file=sys.stderr)
            return _EXIT_INVALID
        known_source = str(path)
        known_count = len(known_file_objects)

    backup_root = Path(args.backup_root) if args.backup_root is not None else None

    # **설정을 실제로 읽는 자리.** 종전에는 이 인자의 기본값이 모듈 상수라
    # `KOR_TRAVEL_MAP_BACKUP_LAST_SUCCESS_WARN_HOURS`를 바꿔도 아무 일이 없었다 —
    # `.env.example`과 필드 설명이 그 env를 광고하는데 읽는 곳이 하나도 없었다
    # (2026-09-16 적대 리뷰). 명시 인자 > 설정 > 모듈 기본값 순으로 떨어진다.
    backup_sla_seconds = args.backup_last_success_sla_seconds
    if backup_sla_seconds is None:
        backup_sla_seconds = int(
            KorTravelMapSettings().backup_last_success_warn_hours * 3600
        )

    engine = make_async_engine(_resolve_dsn(args))
    try:
        async with AsyncKorTravelMapClient(engine) as client:
            report = await client.run_consistency_report(
                batch_id=args.batch_id,
                persist=bool(args.persist),
                sample_limit=args.sample_limit,
                dedup_pending_threshold=args.dedup_pending_threshold,
                provider_last_success_sla_seconds=args.provider_last_success_sla_seconds,
                dedup_score_regression_warn_points=args.dedup_score_regression_warn_points,
                known_file_objects=known_file_objects,
                backup_root=backup_root,
                backup_last_success_sla_seconds=backup_sla_seconds,
            )
    finally:
        await engine.dispose()

    options = ConsistencyReportOptions(
        generated_at=kst_now(),
        persisted=bool(args.persist),
        sample_limit=args.sample_limit,
        dedup_pending_threshold=args.dedup_pending_threshold,
        provider_last_success_sla_seconds=args.provider_last_success_sla_seconds,
        dedup_score_regression_warn_points=args.dedup_score_regression_warn_points,
        known_file_objects_source=known_source,
        known_file_objects_count=known_count,
        backup_root_source=str(backup_root) if backup_root is not None else None,
        backup_last_success_sla_seconds=backup_sla_seconds,
    )
    output = (
        render_consistency_report_json(report, options=options)
        if args.format == "json"
        else render_consistency_report_markdown(report, options=options)
    )
    if args.output is None:
        print(output, end="")
    else:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(output, encoding="utf-8")  # noqa: ASYNC240  # CLI 1회 출력
        print(f"consistency-report: wrote {output_path}")
    return 1 if args.fail_on_error and report.severity_max == "ERROR" else 0


@asynccontextmanager
async def _geocoders_for(
    base_url: str | None,
) -> AsyncIterator[tuple[ReverseGeocoder | None, AddressResolver | None]]:
    """``--geocoder-url`` → kor-travel-geo geocoder 콜러블들 (없으면 ``None``).

    httpx client 수명은 본 컨텍스트가 소유한다(ADR-002). ``base_url``엔 ``/v2``를
    붙이지 않는다 — ``KorTravelGeoRestClient``가 ``base_path``로 붙인다.
    """
    if base_url is None:
        yield None, None
        return

    from kortravelmap.geocoding import (
        GEO_CALL_TARGET,
        GEO_LOAD_TRANSIENT_ATTEMPTS,
        GeoCallStats,
        KorTravelGeoRestClient,
        fetch_current_dataset,
        geo_http_timeout,
        kor_travel_geo_address_resolver,
        kor_travel_geo_reverse_geocoder,
    )
    from kortravelmap.infra.outbound_http import outbound_async_client

    settings = KorTravelMapSettings()
    async with outbound_async_client(
        target=GEO_CALL_TARGET, base_url=base_url, timeout=geo_http_timeout(settings)
    ) as http:
        stats = GeoCallStats()
        client = KorTravelGeoRestClient(
            http,
            api_key=settings.kor_travel_geo_api_key,
            stats=stats,
            transient_attempts=GEO_LOAD_TRANSIENT_ATTEMPTS,
        )
        # 인증 결선 검증은 생성 시점(require_auth 기본 True)에서 이뤄진다.
        # run-scoped 현재 토큰(ADR-109 결정 2) — asset·큐 runner·offline upload와 같은 팩토리.
        # 적재 경로에 넘기는 것은 T-GR-03이다; 여기서는 어느 geo 데이터셋으로 적재하는지 알린다.
        current_dataset = await fetch_current_dataset(client)
        print(
            "geo dataset: "
            + (
                current_dataset.data_token or f"{current_dataset.version_token} (data_token 없음)"
                if current_dataset is not None
                else "none"
            ),
            file=sys.stderr,
        )
        try:
            yield (
                kor_travel_geo_reverse_geocoder(client),
                kor_travel_geo_address_resolver(client, fallback="api"),
            )
        finally:
            # 실패한 적재에서도 몇 번 물었고 왜 정하지 못했는지 남긴다.
            print(stats.summary(), file=sys.stderr)


def _format_bulk_result(result: MoisBulkJobResult) -> str:
    if not result.acquired:
        return (
            "import: skipped — 다른 워커가 이미 적재 중 (import advisory lock 미획득)."
        )
    assert result.sync is not None  # acquired=True면 항상 채워짐
    load = result.sync.load
    job_id = result.job.job_id if result.job is not None else "?"
    return "\n".join(
        [
            f"import: done (job_id={job_id})",
            f"  features: inserted={load.features_inserted} "
            f"updated={load.features_updated}",
            f"  source_records: inserted={load.source_records_inserted}",
            f"  source_links: inserted={load.source_links_inserted} "
            f"updated={load.source_links_updated}",
            f"  retired (snapshot prune): {result.sync.retired}",
        ]
    )


def _format_incremental_result(result: MoisIncrementalJobResult) -> str:
    if not result.acquired:
        return (
            "import: skipped — 다른 워커가 이미 적재 중 (import advisory lock 미획득)."
        )
    assert result.load is not None
    assert result.sync_state is not None
    load = result.load
    job_id = result.job.job_id if result.job is not None else "?"
    return "\n".join(
        [
            f"import (incremental): done (job_id={job_id})",
            f"  features: inserted={load.features_inserted} "
            f"updated={load.features_updated}",
            f"  source_records: inserted={load.source_records_inserted}",
            f"  cursor: {result.sync_state.cursor}",
        ]
    )


def _format_closed_result(result: MoisClosedJobResult) -> str:
    if not result.acquired:
        return (
            "import: skipped — 다른 워커가 이미 적재 중 (import advisory lock 미획득)."
        )
    assert result.sync_state is not None
    job_id = result.job.job_id if result.job is not None else "?"
    return "\n".join(
        [
            f"import (closed): done (job_id={job_id})",
            f"  retired (lifecycle 전이): {result.retired}",
            f"  cursor: {result.sync_state.cursor}",
        ]
    )


async def _cmd_import_mois(args: argparse.Namespace) -> int:
    records_path = Path(args.records_file)
    if not records_path.is_file():  # noqa: ASYNC240  # 1회 stat — 진입 검증
        print(f"import: records 파일 없음 — {records_path}", file=sys.stderr)
        return _EXIT_INVALID
    incremental = args.mode == "incremental"
    closed = args.mode == "closed"
    if (incremental or closed) and not args.cursor:
        print(
            f"import: --mode {args.mode}은 --cursor 가 필수입니다.", file=sys.stderr
        )
        return _EXIT_INVALID
    dataset_key = args.dataset_key or (
        MOIS_DATASET_KEY_HISTORY if incremental else MOIS_DATASET_KEY_BULK
    )
    engine = make_async_engine(_resolve_dsn(args))
    try:
        records = await _screen_mois_records(
            engine, records_path, mode=args.mode, dataset_key=dataset_key
        )
        if records is None:
            return _EXIT_INVALID
        async with (
            _geocoders_for(args.geocoder_url) as geocoders,
            AsyncKorTravelMapClient(engine) as client,
        ):
            reverse_geocoder, address_resolver = geocoders
            if closed:
                cl = await client.run_mois_license_closed_job(
                    records,
                    new_cursor={"last_modified_date": args.cursor},
                    target_dataset_key=dataset_key,
                    sync_scope=args.sync_scope,
                    source_checksum=args.source_checksum,
                )
                print(_format_closed_result(cl))
                return 0 if cl.acquired else _EXIT_LOCK_SKIPPED
            if incremental:
                inc = await client.run_mois_license_incremental_job(
                    records,
                    fetched_at=datetime.now(UTC),
                    new_cursor={"last_modified_date": args.cursor},
                    dataset_key=dataset_key,
                    sync_scope=args.sync_scope,
                    reverse_geocoder=reverse_geocoder,
                    address_resolver=address_resolver,
                    source_checksum=args.source_checksum,
                    batch_size=args.batch_size,
                )
                print(_format_incremental_result(inc))
                return 0 if inc.acquired else _EXIT_LOCK_SKIPPED
            result = await client.run_mois_license_bulk_job(
                records,
                fetched_at=datetime.now(UTC),
                dataset_key=dataset_key,
                reverse_geocoder=reverse_geocoder,
                address_resolver=address_resolver,
                source_checksum=args.source_checksum,
                batch_size=args.batch_size,
            )
        print(_format_bulk_result(result))
        return 0 if result.acquired else _EXIT_LOCK_SKIPPED
    except GeoAuthNotConfiguredError as exc:
        # T-VN-H21: geo 결선 누락은 재시도해도 무의미한 설정 오류다. traceback(exit 1)
        # 대신 이 CLI의 관용구(stderr + _EXIT_INVALID)로 원인을 그대로 말한다.
        print(f"import: {exc}", file=sys.stderr)
        return _EXIT_INVALID
    finally:
        await engine.dispose()


def _format_merge_outcome(o: MergeOutcome) -> str:
    return "\n".join(
        [
            f"dedup-merge: done (merge_id={o.merge_id})",
            f"  master: {o.master_feature_id}",
            f"  loser:  {o.loser_feature_id} (soft-deleted)",
            f"  source_links: moved={o.source_links_moved} "
            f"dropped={o.source_links_dropped}",
            f"  queue: {'merged' if o.queue_updated else 'unchanged'}",
        ]
    )


async def _cmd_dedup_merge(args: argparse.Namespace) -> int:
    engine = make_async_engine(_resolve_dsn(args))
    try:
        # advisory lock으로 같은 review 병합 중복 실행 차단(ADR-039). lock은 별도
        # connection이 보유하고, 실제 병합은 client가 자체 transaction에서 수행한다.
        # session lock은 연결 하나에 고정된 executor만 받는다(engine에 묶인 session은
        # TypeError — kortravelcommon.pg_advisory).
        async with (
            engine.connect() as lock_connection,
            try_mutex_lock(
                lock_connection, dedup_merge_lock_key(args.review_id)
            ) as acquired,
        ):
            if not acquired:
                print(
                    f"dedup-merge: skipped — 같은 review 병합 진행 중 "
                    f"({args.review_id}).",
                )
                return _EXIT_LOCK_SKIPPED
            async with AsyncKorTravelMapClient(engine) as client:
                try:
                    outcome = await client.merge_dedup_review(
                        args.review_id,
                        merged_by=args.merged_by,
                        reason=args.reason,
                    )
                except MergeError as exc:
                    print(f"dedup-merge: {exc}", file=sys.stderr)
                    return _EXIT_INVALID
            print(_format_merge_outcome(outcome))
            return 0
    finally:
        await engine.dispose()


_ABANDON_DAGSTER_STATUSES = (
    "QUEUED",
    "NOT_STARTED",
    "MANAGED",
    "STARTING",
    "STARTED",
    "CANCELING",
    "SUCCESS",
    "FAILURE",
    "CANCELED",
)


def _authority_pair(raw: str) -> AuthorityChange:
    old_id, separator, new_id = raw.partition("=")
    old_parts, new_parts = old_id.split("::"), new_id.split("::")
    if (
        not separator
        or len(old_parts) != 3
        or len(new_parts) != 3
        or not all((*old_parts, *new_parts))
        or (old_parts[0], old_parts[2]) != (new_parts[0], new_parts[2])
        or old_id == new_id
    ):
        raise ValueError(raw)
    return AuthorityChange(old_id, new_id)


def _print_authority_changes(found: AuthorityChanges) -> None:
    def show(pair: AuthorityChange, *note: str) -> None:
        old, new = (found.places.get(i) for i in (pair.old_entity_id, pair.new_entity_id))
        named = new or old
        name = named.place_name if named else "-"
        addresses = [
            (place.road_address or place.lot_address or "-") if place else "-"
            for place in (old, new)
        ]
        print("\t".join((pair.old_entity_id, pair.new_entity_id, name, *addresses, *note)))

    for change in found.changes:
        show(change)
    for pair in found.ambiguous:
        show(pair, "(직접 정해야 함: --pair, --distinct)")


async def _screen_mois_records(
    engine: AsyncEngine, records_path: Path, *, mode: str, dataset_key: str
) -> Iterator[MoisLicenseJsonRecord] | None:
    """장소를 구분할 수 있는 record만 낸다. 시작하면 안 되는 파일이면 ``None``이다.

    bulk는 파일에 없는 장소를 내리므로, 구분하지 못한 행을 건너뛰면 그 장소까지 내려간다. 그래서
    건너뛰지 않고 시작하지 않는다.
    """
    unidentified = 0
    keys: list[LicenseRowKey] = []
    for record in iter_mois_license_records(records_path):
        if record.service_slug not in PROMOTED_SERVICE_SLUGS:
            continue  # 싣지 않는 업종이다. 적재가 걸러 낸다.
        if not license_has_source_identity(record):
            unidentified += 1
        elif mode != "closed" and record.service_slug in AUTHORITY_KEYED_SERVICE_SLUGS:
            keys.append(LicenseRowKey.from_record(record))
    if unidentified:
        print(f"import: 기관 코드가 빈 행 {unidentified}개는 싣지 않습니다.", file=sys.stderr)
        if mode == "bulk":
            print("import: bulk는 이런 행이 있으면 시작하지 않습니다.", file=sys.stderr)
            return None
    superseded: frozenset[str] = frozenset()
    changed = False
    async with AsyncSession(engine) as session:
        # 증분은 다른 dataset에 싣지만, 이미 있는 장소는 대부분 bulk로 적재됐다.
        for key in {dataset_key, MOIS_DATASET_KEY_BULK}:
            found = await find_authority_changes(session, keys, dataset_key=key)
            _print_authority_changes(found)
            superseded |= found.superseded
            changed = changed or bool(found)
    if changed:
        print(
            "import: 기관 코드가 바뀐 장소가 있어 시작하지 않습니다. "
            "ktmctl mois-authority-changes로 확인하고 옮긴 뒤 다시 돌리세요.",
            file=sys.stderr,
        )
        return None
    return (
        record
        for record in iter_mois_license_records(records_path)
        if record.service_slug not in PROMOTED_SERVICE_SLUGS
        or (
            license_has_source_identity(record)
            and license_source_entity_id(record) not in superseded
        )
    )


async def _cmd_mois_authority_changes(args: argparse.Namespace) -> int:
    try:
        pairs = [_authority_pair(str(raw)) for raw in args.pair]
        distinct = [_authority_pair(str(raw)) for raw in args.distinct]
    except ValueError:
        print(
            "mois-authority-changes: --pair와 --distinct는 같은 업종·관리번호의 "
            "업종::옛기관::번호=업종::새기관::번호여야 합니다.",
            file=sys.stderr,
        )
        return _EXIT_INVALID
    if not await asyncio.to_thread(Path(args.source_db).is_file):
        print("mois-authority-changes: 소스 DB 파일이 없습니다.", file=sys.stderr)
        return _EXIT_INVALID

    rows = list(read_license_row_keys(args.source_db, AUTHORITY_KEYED_SERVICE_SLUGS))
    unknown = {pair.new_entity_id for pair in (*pairs, *distinct)} - {
        row.entity_id for row in rows
    }
    if unknown:
        print(
            f"mois-authority-changes: 원천 파일에 없는 새 식별값입니다: {sorted(unknown)}",
            file=sys.stderr,
        )
        return _EXIT_INVALID
    engine = make_async_engine(_resolve_dsn(args))
    try:
        async with AsyncSession(engine) as session, session.begin():
            not_loaded = await missing_entity_ids(
                session, [pair.old_entity_id for pair in distinct]
            )
            if not_loaded:
                print(
                    f"mois-authority-changes: 적재된 적이 없는 옛 식별값입니다: {not_loaded}",
                    file=sys.stderr,
                )
                return _EXIT_INVALID
            found = await find_authority_changes(session, rows, distinct=distinct)
            paired = {pair.old_entity_id for pair in pairs}
            missing = [place for place in found.missing if place.entity_id not in paired]
            found = AuthorityChanges(
                changes=(
                    *(change for change in found.changes if change.old_entity_id not in paired),
                    *pairs,
                ),
                ambiguous=tuple(p for p in found.ambiguous if p.old_entity_id not in paired),
                places={
                    **{row.entity_id: row for row in rows},
                    **{place.entity_id: place for place in found.missing},
                    **found.places,
                },
            )
            _print_authority_changes(found)
            for place in missing:
                address = place.road_address or place.lot_address or "-"
                print(f"{place.entity_id}\t-\t{place.place_name}\t{address}\t-\t(파일에 없음)")
            moved = 0
            if args.apply:
                await record_distinct_places(session, distinct)
                moved = await apply_authority_changes(session, found.changes)
    finally:
        await engine.dispose()
    print(
        f"기관 코드가 바뀐 장소 {len(found.changes)}곳, 직접 정해야 하는 장소 "
        f"{len({pair.old_entity_id for pair in found.ambiguous})}곳, "
        f"파일에 없는 장소 {len(missing)}곳, 옮긴 장소 {moved}곳",
        file=sys.stderr,
    )
    return 0


async def _cmd_reconcile_abandon(args: argparse.Namespace) -> int:
    finished_at: datetime | None = None
    if args.finished_at is not None:
        try:
            finished_at = parse_iso_datetime(args.finished_at)
        except ValueError:
            print("reconcile-abandon: --finished-at은 ISO 8601이어야 합니다.", file=sys.stderr)
            return _EXIT_INVALID
        if finished_at.tzinfo is None or finished_at.utcoffset() is None:
            print("reconcile-abandon: --finished-at에 timezone이 필요합니다.", file=sys.stderr)
            return _EXIT_INVALID
    status = None if args.dagster_status == "missing" else str(args.dagster_status)
    engine = make_async_engine(_resolve_dsn(args))
    try:
        # 닫기 분기는 provider executor만 실행할 수 있다. 다른 로그인이면 root 없음 분기만 기록되고
        # 닫기는 42501로 죽는다 — 시작 전에 거부한다.
        async with AsyncSession(engine) as probe:
            executor = await probe.scalar(
                text(
                    "SELECT pg_has_role(session_user, 'ktm_curation_provider_executor', 'member')"
                )
            )
        if not executor:
            print(
                "reconcile-abandon: DSN이 provider executor(Dagster runtime 로그인)가 아닙니다.",
                file=sys.stderr,
            )
            return _EXIT_INVALID
        async with AsyncKorTravelMapClient(engine) as client:
            result = await client.abandon_dagster_feature_run(
                dagster_run_id=args.dagster_run_id,
                dagster_status=status,
                engine_finished_at=finished_at,
                failure="operator",
                first_failed_at=None,
            )
    except ValueError as exc:
        print(f"reconcile-abandon: {exc}", file=sys.stderr)
        return _EXIT_INVALID
    except OSError as exc:
        print(f"reconcile-abandon: DB 연결 실패 {type(exc).__name__}", file=sys.stderr)
        return 1
    except DBAPIError as exc:
        # 원문(SQL·DSN 조각)은 싣지 않는다.
        sqlstate = original_sqlstate(exc)
        print(
            f"reconcile-abandon: DB 오류 {type(exc).__name__} sqlstate={sqlstate}",
            file=sys.stderr,
        )
        return 1
    finally:
        await engine.dispose()
    print(
        f"reconcile-abandon: outcome={result.outcome} "
        f"root_job_id={result.root_job_id or '-'}"
    )
    return 0


async def _cmd_mcst_theme_plan(args: argparse.Namespace) -> int:
    import json

    from kortravelmap.cli.mcst_theme_plan import (
        parse_excluded_feature_ids,
        parse_exclusions,
        run_mcst_theme_plan,
    )

    try:
        exclusions = parse_exclusions(args.exclude)
        excluded_feature_ids = (
            parse_excluded_feature_ids(
                Path(args.exclude_feature_ids).read_text(encoding="utf-8")  # noqa: ASYNC240
            )
            if args.exclude_feature_ids
            else frozenset()
        )
    except (OSError, ValueError) as exc:
        print(f"mcst-theme-plan: {exc}", file=sys.stderr)
        return _EXIT_INVALID
    engine = make_async_engine(_resolve_dsn(args))
    try:
        report, retiring, transition = await run_mcst_theme_plan(
            engine,
            samples=max(0, int(args.samples)),
            exclusions=exclusions,
            excluded_feature_ids=excluded_feature_ids,
        )
    except ValueError as exc:
        print(f"mcst-theme-plan: {exc}", file=sys.stderr)
        return _EXIT_INVALID
    finally:
        await engine.dispose()
    if args.plan_out:
        Path(args.plan_out).write_text(  # noqa: ASYNC240  # CLI 종료 직전 1회 쓰기
            json.dumps(transition.as_json(), ensure_ascii=False, indent=1), encoding="utf-8"
        )
    if args.ids_out:
        Path(args.ids_out).write_text(  # noqa: ASYNC240  # CLI 종료 직전 1회 쓰기
            "".join(
                f"{entry.feature_id}\t{entry.action}\t{entry.target_feature_id or ''}\n"
                for entry in retiring
            ),
            encoding="utf-8",
        )
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


async def _cmd_mcst_theme_transition(args: argparse.Namespace) -> int:
    import json

    from kortravelmap.cli.mcst_theme_plan import parse_exclusions, run_mcst_theme_transition
    from kortravelmap.infra.mcst_theme_transition_repo import (
        check_plan_exclusions,
        load_transition_plan,
    )

    try:
        plan = load_transition_plan(
            json.loads(Path(args.plan_file).read_text(encoding="utf-8"))  # noqa: ASYNC240
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"mcst-theme-transition: 계획 파일을 읽지 못했다 — {exc}", file=sys.stderr)
        return _EXIT_INVALID
    try:
        exclusions = parse_exclusions(args.exclude)
        check_plan_exclusions(plan, exclusions)
    except ValueError as exc:
        print(f"mcst-theme-transition: {exc}", file=sys.stderr)
        return _EXIT_INVALID
    if args.execute and args.confirm_plan_sha256 != plan.plan_sha256:
        print(
            "mcst-theme-transition: --execute에는 --confirm-plan-sha256 "
            f"{plan.plan_sha256} 가 필요하다.",
            file=sys.stderr,
        )
        return _EXIT_INVALID
    engine = make_async_engine(_resolve_dsn(args))
    try:
        summary = await run_mcst_theme_transition(
            engine,
            plan=plan,
            batch_size=int(args.batch_size),
            execute=bool(args.execute),
            max_batches=args.max_batches,
            sample_per_action=args.sample_per_action,
            exclusions=exclusions,
        )
    finally:
        await engine.dispose()
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    # 건너뛴 Feature(stale·conflict)도 0이 아닌 종료 — 운영 창(동결 중)에서는 0이어야 한다.
    return 1 if summary["errors"] or summary.get("skipped_items") else 0


async def _cmd_mcst_theme_transition_undo(args: argparse.Namespace) -> int:
    import json
    from uuid import UUID

    from kortravelmap.cli.mcst_theme_plan import run_mcst_theme_transition_undo

    engine = make_async_engine(_resolve_dsn(args))
    try:
        summary = await run_mcst_theme_transition_undo(
            engine,
            plan_sha256=args.plan_sha256,
            execute=bool(args.execute),
            last_batches=args.last_batches,
            feature_ids=(
                None
                if args.feature_id is None
                else tuple(str(UUID(value)) for value in args.feature_id)
            ),
        )
    except ValueError as exc:
        print(f"mcst-theme-transition-undo: {exc}", file=sys.stderr)
        return _EXIT_INVALID
    finally:
        await engine.dispose()
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 1 if summary["errors"] or summary["skipped_items"] else 0


async def _cmd_mcst_theme_transition_pairs(args: argparse.Namespace) -> int:
    import json

    from kortravelmap.cli.mcst_theme_plan import run_mcst_theme_transition_pairs

    engine = make_async_engine(_resolve_dsn(args))
    try:
        document = await run_mcst_theme_transition_pairs(engine, plan_sha256=args.plan_sha256)
    except ValueError as exc:
        print(f"mcst-theme-transition-pairs: {exc}", file=sys.stderr)
        return _EXIT_INVALID
    finally:
        await engine.dispose()
    Path(args.out).write_text(  # noqa: ASYNC240  # CLI 종료 직전 1회 쓰기
        json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(json.dumps({key: document[key] for key in ("pair_count", "pairs_sha256")}, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry-point. 반환값은 process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    exit_code: int = asyncio.run(args.func(args))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
