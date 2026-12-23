"""MOIS LOCALDATA 소스 DB sync (Phase A).

MOIS 인허가 feature 적재는 두 단계다.

- **Phase A** (본 모듈): 행정안전부 LOCALDATA 인허가 파일을 공개 파일 포털
  (``file.localdata.go.kr``)에서 받아 **미리 sync된 SQLite 소스 DB**에 적재한다.
  공개 파일 다운로드라 별도 API key가 필요 없다(provider ``python-mois-api``의
  ``LocalDataFileClient``는 keyless). 네트워크만 있으면 된다.
- **Phase B** (``provider_fetchers.fetch_mois_license_records``): 그 소스 DB를
  **읽기만** 하여 영업중 인허가 record를 feature-load asset에 stream한다.

본 모듈은 Phase A를 ① 단위 테스트 가능한 순수 helper(``sync_mois_source_db``)와
② 운영자가 Dagster UI/API/스케줄로 실행하는 op/job/schedule로 제공한다. provider
패키지(``mois``)는 ADR-044 로컬 체크아웃이며 hard dependency가 아니므로(부재 가능),
``provider_fetchers``와 동일하게 호출 시점에 ``importlib`` + ``cast(Any, ...)``로
lazy resolve한다 — 본 모듈 import만으로 ``mois`` 패키지를 hard-require 하지 않는다.

NOTE: 본 모듈은 ``from __future__ import annotations``를 쓰지 않는다 — Dagster ``@op``는
``context`` 파라미터 타입힌트를 런타임 class 객체로 검증하므로, 문자열화된 annotation
(future import)은 ``DagsterInvalidDefinitionError``를 유발한다(``maintenance.py``와 동일).
"""

import asyncio
import contextlib
import importlib
import json
import logging
import os
import pathlib
import sqlite3
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, Final, cast

from kortravelcommon.backoff import backoff_seconds
from kortravelcommon.dagster_retry import retry_in_op
from kortravelcommon.dagster_runtime import single_process_job
from kortravelcommon.ops.context import bind_call_context
from kortravelmap.infra.outbound_http import (
    MOIS_CALL_TARGET,
    aclose_outbound_transport,
    outbound_provider_transport,
)
from kortravelmap.providers.mois import (
    MOIS_SOURCE_SYNC_COVERAGE_TAG,
    MOIS_SOURCE_SYNC_FAILED_SLUGS_TAG,
    MOIS_SOURCE_SYNC_FULL_COVERAGE,
    PROMOTED_SERVICE_SLUGS,
)
from kortravelmap.settings import KorTravelMapSettings
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from dagster import (
    MAX_RUNTIME_SECONDS_TAG,
    Array,
    Failure,
    Field,
    Float,
    Int,
    Noneable,
    OpExecutionContext,
    String,
    op,
)

from .file_registry_hooks import record_mois_source_download
from .maintenance import MAINTENANCE_RETRY_POLICY
from .provider_fetchers import (
    ProviderCredentialMissing,
    provider_call_retry_budget,
    provider_call_with_retry,
)
from .quota_exhaustion import raise_terminal_if_provider_schema_drift
from .run_priority import run_priority_tags
from .schedule_factory import KST_TIMEZONE, map_schedule
from .upstream_requests import (
    UPSTREAM_REQUESTS_METADATA_KEY,
    counting_upstream_requests,
    note_upstream_request,
    observed_upstream_requests,
)
from .upstream_transient import is_transient_upstream_failure

__all__ = [
    "MOIS_SOURCE_SYNC_CRON",
    "MOIS_SOURCE_SYNC_JOBS",
    "MOIS_SOURCE_SYNC_JOB_TAGS",
    "MOIS_SOURCE_SYNC_SCHEDULES",
    "MoisSourceSyncSlugFailures",
    "MoisSourceSyncSummary",
    "mois_localdata_source_sync_job",
    "mois_localdata_source_sync_op",
    "mois_slug_failure_limit",
    "read_mois_source_synced_at",
    "sync_mois_source_db",
]

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MoisSourceSyncSummary:
    """Phase A sync 결과 요약(provider 결과를 krtour 경계 dataclass로 복사)."""

    db_path: str
    service_slugs: tuple[str, ...]
    sync_kind: str
    scanned_count: int
    upserted_count: int
    open_count: int
    closed_count: int
    unknown_status_count: int
    removed_count: int = 0
    """전국 파일에서 사라져 소스 DB에서 지운 행 수(기관 코드 개편 등)."""
    failed_slugs: tuple[tuple[str, str], ...] = ()
    """실패한 업종 ``(slug, 예외 타입 이름)`` — 허용 한도 안이라 op을 실패시키지 않은 것."""

    def as_metadata(self) -> dict[str, object]:
        """Dagster op output metadata로 노출할 dict."""
        return {
            "failed_slug_count": len(self.failed_slugs),
            "failed_slugs": [f"{slug}:{kind}" for slug, kind in self.failed_slugs],
            "db_path": self.db_path,
            "service_slug_count": len(self.service_slugs),
            "sync_kind": self.sync_kind,
            "scanned_count": self.scanned_count,
            "upserted_count": self.upserted_count,
            "open_count": self.open_count,
            "closed_count": self.closed_count,
            "unknown_status_count": self.unknown_status_count,
            "removed_count": self.removed_count,
        }


class MoisSourceSyncSlugFailures(Failure):
    """격리한 업종 실패 때문에 Phase A sync를 실패로 끝낸다 — **재시도하지 않는다**.

    세 곳에서 난다. (1) sync 도중 실패가 :func:`mois_slug_failure_limit`에 닿았다(남은 업종은 받지
    않는다). (2) 전용 sync op: 한도 안이라도 업종이 하나라도 실패했다 — 성공 업종은 반영한 뒤 실패해
    run 실패 알림이 울리게 하고, 실패 업종은 run tag(``MOIS_SOURCE_SYNC_FAILED_SLUGS_TAG``)로 운영
    화면 precheck에 보인다. (3) Phase B 직전 freshness 경로(:func:`ensure_mois_source_db_fresh`):
    업종이 **하나라도** 실패했다 — 그 경로의 호출자는 summary를 보지 않으므로, 부분 성공을 조용한
    성공으로 넘기면 같은 업종이 매 run 실패하면서 marker가 없어 매번 전국 sync를 다시 돈다.

    격리하는 실패는 provider 오류(``MoisError`` 계열 — 형식 변경 포함)와 재시도를 다 쓴 일시
    오류뿐이라
    같은 run 안에서 op을 다시 돌려도 결과가 같다 — ``allow_retries=False``로
    ``MAINTENANCE_RETRY_POLICY``의 3회 재실행(업종 수십 개 재다운로드)을 막는다. 그 전에 성공한
    업종은 이미 소스 DB에 commit돼 있다(업종 단위 incremental).
    """

    def __init__(
        self,
        failed: tuple[tuple[str, str], ...],
        attempted: int,
        total: int,
        *,
        reason: str,
        extra_metadata: Mapping[str, str] | None = None,
    ) -> None:
        self.failed_slugs = failed
        detail = ", ".join(f"{slug}({kind})" for slug, kind in failed)
        super().__init__(
            description=(
                f"MOIS Phase A: 업종 {total}개 중 {len(failed)}개 실패(시도 {attempted}개) — "
                f"{reason}: {detail}"
            ),
            metadata={
                "failed_slug_count": len(failed),
                "attempted_slug_count": attempted,
                # 업종:예외 클래스 — 값(메시지)은 싣지 않는다.
                "failed_slugs": ", ".join(f"{slug}:{kind}" for slug, kind in failed),
                **(extra_metadata or {}),
            },
            allow_retries=False,
        )


def _is_isolated_slug_failure(mois: Any, exc: BaseException) -> bool:
    """업종 하나로 가둘 실패인가 — provider 오류와 재시도를 다 쓴 일시 오류만.

    ``MoisError`` 계열(``MoisSchemaDriftError``·``MoisParseError``·``MoisServerError`` 등)은 그 업종
    파일의 문제다. 그 밖(``AttributeError``·``TypeError`` 같은 provider API 불일치, SQLite
    ``OperationalError``·``OSError`` 같은 디스크·환경 오류)은 모든 업종에서 똑같이 실패하므로 첫
    업종에서 그대로 올린다 — 격리하면 같은 원인으로 업종 수십 개를 내려받은 뒤에야 멈춘다.
    """

    mois_error = getattr(mois, "MoisError", None)
    if isinstance(mois_error, type) and isinstance(exc, mois_error):
        return True
    return is_transient_upstream_failure(exc)


def mois_slug_failure_limit(total: int) -> int:
    """남은 업종을 받지 않고 멈추는 실패 업종 수 — 전체의 **절반 이상**(올림, 최소 1).

    실패 업종이 하나라도 있으면 전용 sync op은 결국 실패한다(성공 업종은 반영한 뒤, 재시도 없이).
    이 한도는 "언제 그만 받을지"만 정한다.

    업종 하나의 원천 형식 변경(``MoisSchemaDriftError``, ``retryable=False``)이나 재시도를 다 쓴
    장애가 나머지 업종의 갱신을 막지 않게 하되, 절반 이상이 실패하면 원천 전체의 문제(포털 장애,
    공통 헤더 변경)로 보고 그 자리에서 멈춘다. 한도에 닿으면 남은 업종은 받지 않는다 — 결과가 이미
    실패로
    정해졌고, 업종 하나가 수 분짜리 다운로드라 같은 원인으로 시간만 쓴다. 업종 1개짜리 run은 그
    하나가 실패하면 실패다. 환경 오류는 이 한도와 무관하게 첫 업종에서 올라간다
    (:func:`_is_isolated_slug_failure`). Phase B 직전 freshness 경로는 한도 없이 하나만 실패해도
    실패다(:func:`ensure_mois_source_db_fresh`).
    """

    return max(1, (total + 1) // 2)


def _checkpoint_sqlite_wal(engine: Engine) -> None:
    """MOIS source SQLite WAL 파일이 컨테이너 임시 공간에 누적되지 않게 줄인다.

    best-effort: checkpoint 실패는 provider sync의 성공/실패 판단을 바꾸지 않는다
    (예외를 삼키되 경고만 남긴다). ``PRAGMA wal_checkpoint(TRUNCATE)``는 동시 reader가
    lock을 잡고 있으면 ``busy=1``을 반환하며 WAL을 truncate하지 못하므로, 반환행
    ``(busy, log, checkpointed)``을 캡처해 ``busy != 0``일 때 경고를 남긴다 — 조용히
    WAL이 잔존(=다시 디스크를 채울 수 있는 상태)하는 것을 관측 가능하게 한다(#614 후속).

    checkpoint는 명시적 ``AUTOCOMMIT`` 연결에서 실행한다 — ``wal_checkpoint`` 발행의
    canonical 패턴이며, ``engine.begin()``(pysqlite deferred-BEGIN으로 현재는 동작)보다
    isolation_level/eager-BEGIN 변경에 견고하다.
    """
    if engine.dialect.name != "sqlite":
        return
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            row = connection.execute(text("PRAGMA wal_checkpoint(TRUNCATE)")).first()
    except Exception as exc:  # noqa: BLE001 — best-effort cleanup, 절대 sync를 깨지 않는다
        _LOGGER.warning("MOIS source WAL checkpoint 실패(무시): %s", exc)
        return
    if row is not None and int(row[0]) != 0:
        _LOGGER.warning(
            "MOIS source WAL checkpoint가 busy로 truncate되지 않음 "
            "(busy=%s log=%s checkpointed=%s) — 동시 reader 가능성, WAL 잔존",
            row[0],
            row[1],
            row[2],
        )


def _discard_outdated_source_db(mois: Any, engine: Engine, db_path: str) -> None:
    """관리번호만으로 행을 구분하던 옛 소스 DB면 marker와 함께 지운다.

    옛 파일은 기관끼리 덮여 행이 이미 빠져 있다. 원천 파일을 다시 받으면 되는 값이라 옮기지 않고
    버린다. marker를 먼저 지워, 다 받기 전에는 적재가 이 DB를 쓰지 못하게 한다.
    """
    if not mois.sqlite_storage_is_outdated(engine):
        return
    engine.dispose()
    _LOGGER.warning(
        "MOIS 소스 DB가 관리번호만으로 행을 구분하던 옛 형식이다 — 지우고 다시 받는다(%s).",
        db_path,
    )
    _sync_marker_path(db_path).unlink(missing_ok=True)
    for suffix in ("-wal", "-shm", ""):
        pathlib.Path(f"{db_path}{suffix}").unlink(missing_ok=True)


def sync_mois_source_db(
    settings: KorTravelMapSettings,
    *,
    service_slugs: Iterable[str] | None = None,
    org_code: str | None = None,
    batch_size: int = 1000,
    max_shrink_ratio: float | None = None,
    dagster_run_id: str | None = None,
) -> MoisSourceSyncSummary:
    """LOCALDATA 인허가 파일을 받아 MOIS 소스 SQLite DB에 적재한다(Phase A).

    ``settings.mois_source_db_path``(env ``KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH``)를 대상
    DB로 쓴다. 미설정 시 ``ProviderCredentialMissing``으로 명확히 실패한다(Phase B
    fetcher와 동일 계약). 파일 부모 디렉터리는 필요 시 생성한다.

    provider ``mois``를 lazy import한 뒤 ``create_sqlite_schema(engine)``로 스키마를
    보장하고, keyless ``LocalDataFileClient``로 업종을 받아 적재한다. ``service_slugs``
    미지정 시 krtour ``PROMOTED_SERVICE_SLUGS``(42 업종) 전체를 정렬해 쓴다. 명시적
    빈 목록을 넘기면 ``ValueError``로 즉시 실패한다(op 경로는 빈 설정을 None→PROMOTED로
    fallback하므로 영향 없음).

    적재는 **업종(슬러그)별로 별도 세션·commit**하고 각 슬러그 후 SQLite WAL을
    ``wal_checkpoint(TRUNCATE)``로 줄인다(#614 — 전체 업종 단일 트랜잭션이 WAL을
    무한히 키워 디스크를 채운 사고 대응). 따라서 시맨틱은 **all-or-nothing이 아니라
    업종 단위 incremental**이다. **업종은 서로 격리된다**: 한 업종이 실패하면(재시도를 다 쓴
    장애, ``MoisSchemaDriftError`` 같은 결정적 오류) 경고를 남기고 그 업종은 직전 sync 행을 둔 채
    다음 업종으로 간다. 실패 업종은 ``summary.failed_slugs``에 실리고 ``service_slugs``에서 빠지므로
    전국 full coverage marker는 쓰이지 않는다. 실패가 :func:`mois_slug_failure_limit`(전체의
    절반 이상)에 닿으면 남은 업종을 받지 않고 :class:`MoisSourceSyncSlugFailures`를 올린다 — 그
    전에 성공한 업종은 이미 영속돼 있다. upsert는 idempotent이고 op는 재시도 정책을 갖는다.
    한 업종에서 읽은 행 수와 저장된 고유 행 수가 다르면(같은 기관 코드·관리번호가 두 번 나옴)
    provider가 ``MoisDuplicateRowError``로 알리고, 그 업종은 실패 업종이 되어 run이 실패로 끝난다.
    전국 파일의 행 수가 직전보다 크게 줄면 잘린 파일로 보고 ``MoisRowCountDropError``로 같은 길을
    간다. 정말 줄어든 것을 확인한 업종만 ``service_slugs``와 ``max_shrink_ratio``로 받아들인다.
    관리번호만으로 행을 구분하던 옛 형식의 DB는 지우고 새로 만든다.

    provider sync 결과 count는 슬러그별로 합산해
    ``MoisSourceSyncSummary``로 반환한다. engine/session/client는 ``finally``에서 정리한다.

    NOTE: 단일 최대 업종(예: ``general_restaurants``)은 provider가 슬러그당 1회만
    commit하므로 그 한 트랜잭션 동안 WAL이 multi-GB까지 커질 수 있다 — provider 측
    batch별 commit이 필요한 별도 후속 과제다(docs/journal.md #614 항목 참조).
    """
    db_path = settings.mois_source_db_path
    if db_path is None:
        raise ProviderCredentialMissing(
            "MOIS Phase A 소스 DB sync에는 대상 SQLite DB 경로가 필요하다. "
            "KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH를 설정하라."
        )

    path = pathlib.Path(db_path)
    parent = path.parent
    if str(parent) and not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)

    slugs = tuple(sorted(service_slugs if service_slugs is not None else PROMOTED_SERVICE_SLUGS))
    if not slugs:
        # 명시적 빈 목록은 fail-fast — provider도 동일 메시지로 거부한다. op 경로는
        # 빈 설정을 None→PROMOTED로 collapse하므로 여기 도달하지 않는다.
        raise ValueError("service_slugs must contain at least one slug")
    if max_shrink_ratio is not None and service_slugs is None:
        raise ValueError("max_shrink_ratio는 업종을 지정했을 때만 쓴다")
    options: dict[str, Any] = {}
    if max_shrink_ratio is not None:
        options["max_shrink_ratio"] = max_shrink_ratio
    if org_code is not None:
        # 기관 하나만 받은 것이 전국을 받은 기록을 덮지 않게 한다(marker 판정의 입력이다).
        options["sync_kind"] = "localdata_org"

    # provider record loader/file client/schema 함수는 ADR-044 로컬 체크아웃이며 hard
    # dependency가 아니므로(부재 가능), provider_fetchers와 동일하게 호출 시점에
    # ``importlib`` + ``cast(Any, ...)``로 lazy resolve한다.
    mois = cast(Any, importlib.import_module("mois"))

    # busy_timeout(초) — 동시 writer 경합 시 즉시 SQLITE_BUSY로 죽지 않고 대기(#617 리뷰).
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"timeout": 30})
    scanned_count = 0
    upserted_count = 0
    open_count = 0
    closed_count = 0
    unknown_status_count = 0
    removed_count = 0
    sync_kind = "localdata_full"
    sync_kinds: set[str] = set()
    synced_slugs: list[str] = []
    failed: list[tuple[str, str]] = []

    async def _sync_all_slugs() -> list[Any]:
        """slug를 **한 client·한 루프**에서 순서대로 돌린다.

        `mois`가 async-only가 되면서(2026-09-15 provider 일괄 개편) 이 경로가 코루틴을
        부르게 됐다. 호출자(`ensure_mois_source_db_fresh` → Dagster op)는 동기이고
        `asyncio.to_thread`가 돌리는 worker thread 위에 있으므로 `asyncio.run()`으로
        브리지한다 — 이 저장소가 이미 여러 자리에서 쓰는 형태다.

        **루프를 slug마다 새로 열지 않는다.** client의 token bucket은 한 이벤트 루프에
        묶여 있어서(`AsyncTokenBucket`이 다른 루프에서 쓰이면 `RuntimeError`), slug마다
        `asyncio.run`을 돌면 버킷이 매번 새 루프를 만나 터지거나 상한이 slug 수만큼
        곱해진다. 하나의 `run()` 안에서 전부 돈다.
        """

        results: list[Any] = []
        provider_transport = outbound_provider_transport(MOIS_CALL_TARGET)
        client = mois.LocalDataFileClient(http_transport=provider_transport)
        # **session도 async여야 한다.** provider가 async-only가 됐을 때 호출만
        # `await`로 바꾸고 session은 동기 `Session`으로 남겨 뒀는데, provider는
        # 그 session에 `await session.run_sync(...)`를 부른다(`mois/db.py:732`).
        # 동기 `Session`에는 그 메서드가 없어서 prod에서 매번
        # `AttributeError: 'Session' object has no attribute 'run_sync'`로
        # 죽었다(2026-09-18 n150 실측, 재시도 3회 소진 후 job 실패).
        #
        # 위 동기 engine은 그대로 둔다 — `create_sqlite_schema`와 WAL checkpoint는
        # 동기 `Engine`을 받는다. 같은 파일을 두 engine이 쓰지만 쓰기는 이 async
        # session만 하고, checkpoint는 session을 닫은 뒤에 돈다.
        # `aiosqlite`는 `mois`가 스스로 선언하는 의존이라(`aiosqlite>=0.20`)
        # 이 경로가 도는 환경에는 반드시 있다 — 이 함수는 `mois` import에
        # 성공한 뒤에만 불린다.
        async_engine = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", connect_args={"timeout": 30}
        )
        # 업종 하나가 재시도 단위다(감사 §4 #15). 42개 업종 중 하나의 5xx·연결 끊김이 op 전체를
        # 실패시키고 `MAINTENANCE_RETRY_POLICY`가 1번 업종부터 다시 받게 하던 것을, 그 업종만
        # 다시 받는 것으로 줄인다. provider는 업종마다 배치 upsert 뒤 한 번 commit하므로 실패한
        # 시도의 미커밋 행은 session close가 버리고, 다시 받은 upsert는 멱등이다.
        budget = provider_call_retry_budget(settings, expected_calls=len(slugs))
        failure_limit = mois_slug_failure_limit(len(slugs))
        try:
            for attempted, slug in enumerate(slugs, start=1):

                async def _sync_slug(slug: str = slug) -> Any:
                    session = AsyncSession(async_engine)
                    try:
                        return await mois.sync_localdata_source_db(
                            session,
                            client,
                            service_slugs=(slug,),
                            org_code=org_code,
                            batch_size=batch_size,
                            commit=True,
                            **options,
                        )
                    finally:
                        await session.close()
                        _checkpoint_sqlite_wal(engine)

                # slug마다 provider가 LOCALDATA 파일을 적어도 1건 내려받는다.
                # 그 안에서 몇 건이 더 나가는지는 provider 내부라 보이지 않으므로
                # 하한으로 1을 센다 - 이름이 `_min`인 이유. 첫 시도는 여기서, 재시도는
                # `count_retries`가 센다.
                note_upstream_request()
                try:
                    results.append(
                        await provider_call_with_retry(
                            _sync_slug,
                            label=f"mois LOCALDATA {slug}",
                            budget=budget,
                            count_retries=True,
                        )
                    )
                except Exception as exc:
                    # 업종 격리: 원천 형식 변경(`MoisSchemaDriftError`)·재시도를 다 쓴 장애 하나가
                    # 남은 업종의 갱신까지 버리게 하지 않는다. 실패한 업종의 소스 DB 행은 직전
                    # sync 그대로다(미커밋 행은 session close가 버린다). 업종 수 요약은 summary
                    # metadata와 아래 한도 예외가 싣는다. 메시지에는 키가 없다(keyless 다운로드).
                    # provider 오류·일시 오류가 아니면(환경·API 불일치) 첫 업종에서 그대로 올린다.
                    if not _is_isolated_slug_failure(mois, exc):
                        raise
                    failed.append((slug, type(exc).__name__))
                    _LOGGER.warning(
                        "MOIS LOCALDATA %s 실패 — 이 업종은 직전 sync 행을 유지한다 (%s: %s)",
                        slug,
                        type(exc).__name__,
                        exc,
                    )
                    if len(failed) >= failure_limit:
                        raise MoisSourceSyncSlugFailures(
                            tuple(failed),
                            attempted,
                            len(slugs),
                            reason=f"한도 {failure_limit}개에 닿아 남은 업종을 받지 않는다",
                        ) from exc
                _touch_sync_lock(db_path)
        finally:
            try:
                await client.aclose()
            finally:
                try:
                    await aclose_outbound_transport(provider_transport)
                finally:
                    await async_engine.dispose()
        return results

    try:
        _discard_outdated_source_db(mois, engine, str(db_path))
        mois.create_sqlite_schema(engine)
        for result in asyncio.run(_sync_all_slugs()):
            synced_slugs.extend(str(item) for item in result.service_slugs)
            sync_kinds.add(str(result.sync_kind))
            scanned_count += int(result.scanned_count)
            upserted_count += int(result.upserted_count)
            open_count += int(result.open_count)
            closed_count += int(result.closed_count)
            unknown_status_count += int(result.unknown_status_count)
            removed_count += int(result.removed_count)
    finally:
        _checkpoint_sqlite_wal(engine)
        engine.dispose()

    # 슬러그별 sync_kind를 distinct하게 모은다 — 현재 provider는 항상 'localdata_full'을
    # 돌려주지만, 향후 분기 시 마지막 슬러그 값으로 조용히 collapse되지 않게 한다.
    if sync_kinds:
        sync_kind = next(iter(sync_kinds)) if len(sync_kinds) == 1 else ",".join(sorted(sync_kinds))

    summary = MoisSourceSyncSummary(
        db_path=str(db_path),
        service_slugs=tuple(synced_slugs),
        sync_kind=sync_kind,
        scanned_count=scanned_count,
        upserted_count=upserted_count,
        open_count=open_count,
        closed_count=closed_count,
        unknown_status_count=unknown_status_count,
        removed_count=removed_count,
        failed_slugs=tuple(failed),
    )
    # 파일 registry hook (H8) — sync 성공 기록. 내부에서 실패 무해화된다.
    record_mois_source_download(
        settings,
        summary_meta={
            "sync_kind": summary.sync_kind,
            "slug_count": len(summary.service_slugs),
            "failed_slug_count": len(summary.failed_slugs),
            "scanned_count": summary.scanned_count,
            "upserted_count": summary.upserted_count,
        },
        dagster_run_id=dagster_run_id,
    )
    return summary


_SYNC_MARKER_SUFFIX: Final = ".synced"
_SYNC_LOCK_SUFFIX: Final = ".lock"
# 락 파일이 이보다 오래되면(크래시로 방치된 것으로 보고) 회수한다.
_SYNC_LOCK_STALE_SECONDS: Final = 3600.0


def _sync_marker_path(db_path: str) -> pathlib.Path:
    return pathlib.Path(str(db_path) + _SYNC_MARKER_SUFFIX)


def _sync_lock_path(db_path: str) -> pathlib.Path:
    return pathlib.Path(str(db_path) + _SYNC_LOCK_SUFFIX)


def _write_sync_marker(
    db_path: str,
    *,
    synced_at: datetime | None = None,
) -> None:
    """현재 full coverage 성공 시각/버전을 marker에 원자적으로 교체한다."""

    marker = _sync_marker_path(db_path)
    marker.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        dir=marker.parent,
        prefix=f".{marker.name}.",
        suffix=".tmp",
        text=True,
    )
    temporary = pathlib.Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "synced_at": (synced_at or datetime.now(UTC)).isoformat(),
                    "coverage": MOIS_SOURCE_SYNC_FULL_COVERAGE,
                },
                handle,
                ensure_ascii=False,
                sort_keys=True,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, marker)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


def _write_marker_if_all_slugs_are_fresh(db_path: str, ttl_hours: float) -> bool:
    """일부 업종만 받은 뒤, 전 업종이 유효 시간 안에 전국 파일을 받았으면 marker를 쓴다.

    전국 sync에서 업종 하나가 실패했을 때 그 업종만 다시 받아 완성하는 길이다. marker 시각은 가장
    먼저 받은 업종의 시각이다. 그보다 새것이라고 하지 않는다.
    """
    try:
        with contextlib.closing(sqlite3.connect(db_path)) as connection:
            succeeded = {
                str(slug): datetime.fromisoformat(str(at))
                for slug, at in connection.execute(
                    "SELECT service_slug, last_success_at FROM mois_batch_sync_log"
                    " WHERE sync_kind = 'localdata_full' AND status = 'success'"
                )
            }
    except (sqlite3.Error, ValueError):
        return False
    if not succeeded.keys() >= PROMOTED_SERVICE_SLUGS:
        return False
    # provider는 한국 시각을 적고, SQLite에는 시간대가 남지 않는다.
    oldest = min(
        at if at.tzinfo is not None else at.replace(tzinfo=timezone(timedelta(hours=9)))
        for slug, at in succeeded.items()
        if slug in PROMOTED_SERVICE_SLUGS
    )
    if datetime.now(UTC) - oldest >= timedelta(hours=ttl_hours):
        return False
    if not _source_db_is_fresh(db_path, ttl_hours):
        _write_sync_marker(db_path, synced_at=oldest)
    return True


def read_mois_source_synced_at(db_path: str | None) -> datetime | None:
    """마지막 **전국 full coverage** Phase A sync 시각(marker), 없거나 못 읽으면 ``None``.

    재개형 적재(ADR-108)가 "이 원천 snapshot의 시각"으로 쓴다. 같은 snapshot을 다시
    돌린 run은 이 시각보다 이미 새로 관측된 행을 다시 쓰지 않는다.
    """
    if db_path is None:
        return None
    try:
        payload = json.loads(_sync_marker_path(db_path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        if payload.get("coverage") != MOIS_SOURCE_SYNC_FULL_COVERAGE:
            return None
        synced_at = payload.get("synced_at")
        if not isinstance(synced_at, str):
            return None
        stamp = datetime.fromisoformat(synced_at)
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def _source_db_is_fresh(db_path: str, ttl_hours: float) -> bool:
    """소스 DB가 존재·비어있지 않고, 마지막 sync 마커가 TTL 이내면 True."""
    if ttl_hours <= 0:
        return False
    path = pathlib.Path(db_path)
    try:
        if not path.exists() or path.stat().st_size == 0:
            return False
        marker = _sync_marker_path(db_path)
        if not marker.exists():
            return False
        marker_payload = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(marker_payload, dict):
            return False
        if marker_payload.get("coverage") != MOIS_SOURCE_SYNC_FULL_COVERAGE:
            return False
        synced_at = marker_payload.get("synced_at")
        if not isinstance(synced_at, str):
            return False
        stamp = datetime.fromisoformat(synced_at)
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    age = datetime.now(UTC) - stamp
    return timedelta(0) <= age < timedelta(hours=ttl_hours)


def _acquire_sync_lock(lock: pathlib.Path) -> int | None:
    """O_EXCL 락 획득. 다른 프로세스가 잡고 있으면 None(단, 오래된 락은 회수)."""
    try:
        return os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            if time.time() - lock.stat().st_mtime > _SYNC_LOCK_STALE_SECONDS:
                lock.unlink(missing_ok=True)
                return os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (OSError, FileExistsError):
            return None
        return None


def _touch_sync_lock(db_path: str) -> None:
    """업종 하나를 마칠 때마다 락의 mtime을 새로 한다 — 살아 있는 sync가 회수되지 않게.

    회수 기준(:data:`_SYNC_LOCK_STALE_SECONDS`, 1시간)은 mtime을 본다. 전국 sync는 약 24분이지만
    업종 단위 재시도(감사 §4 #15)가 꼬리를 늘리면 1시간을 넘길 수 있고, 그때 다른 worker가 락을
    회수해 같은 SQLite에 둘이 쓰게 된다(적대 리뷰 2026-11-24). 락이 없으면(op 밖 호출) 아무것도
    하지 않는다.
    """
    lock = _sync_lock_path(db_path)
    with contextlib.suppress(OSError):
        if lock.exists():
            os.utime(lock)


def _release_sync_lock(fd: int, lock: pathlib.Path) -> None:
    with contextlib.suppress(OSError):
        os.close(fd)
    with contextlib.suppress(OSError):
        lock.unlink(missing_ok=True)


def ensure_mois_source_db_fresh(
    settings: KorTravelMapSettings,
    *,
    ttl_hours: float | None = None,
    service_slugs: Iterable[str] | None = None,
    org_code: str | None = None,
    batch_size: int = 1000,
) -> MoisSourceSyncSummary | None:
    """Phase B read 전, 소스 DB가 stale/missing일 때만 Phase A sync를 **1회** 수행한다.

    #617 리뷰 대응: codex #617이 Phase B read마다 ``sync_mois_source_db``(전국 42업종
    full download+upsert)를 무조건 호출해, RUNNING feature-update queue sensor를 통해
    operator가 MOIS refresh를 큐잉할 때마다 전국 sync가 돌아 #614가 세운 STOPPED 봉쇄를
    우회하던 문제를 막는다.

    동작: 소스 DB가 존재·비어있지 않고 마지막 sync 마커가 TTL 이내(default
    ``settings.mois_source_sync_ttl_hours`` = 24h)면 sync를 **생략**하고 ``None``을
    반환한다. 그렇지 않으면 ``<db>.lock``을 잡고(동시 worker run은 1개만 sync) 다시 한 번
    freshness를 확인한 뒤 ``sync_mois_source_db``를 호출하고 ``<db>.synced`` 마커를
    갱신한다. 락을 못 잡으면(다른 run이 sync 중) sync를 생략하고 기존 DB로 진행한다. 단 지금 규칙의
    전국 sync를 마친 적이 없으면(marker 없음) 덜 채워진 DB를 읽게 되므로 실패한다.

    sync가 업종 하나라도 실패하면(격리된 provider·일시 오류) :class:`MoisSourceSyncSlugFailures`로
    실패한다 — 이 경로의 호출자는 summary를 보지 않으므로 부분 성공을 성공으로 넘기지 않는다.
    """
    db_path = settings.mois_source_db_path
    if db_path is None:
        raise ProviderCredentialMissing(
            "MOIS Phase A 소스 DB sync에는 대상 SQLite DB 경로가 필요하다. "
            "KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH를 설정하라."
        )
    ttl = settings.mois_source_sync_ttl_hours if ttl_hours is None else ttl_hours
    if _source_db_is_fresh(db_path, ttl):
        return None

    parent = pathlib.Path(db_path).parent
    if str(parent) and not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)

    lock = _sync_lock_path(db_path)
    fd = _acquire_sync_lock(lock)
    if fd is None:
        if read_mois_source_synced_at(db_path) is None:
            raise RuntimeError(
                "MOIS 소스 DB를 다른 run이 처음부터 받는 중이다 — 끝난 뒤 다시 시도한다."
            )
        _LOGGER.info(
            "MOIS 소스 sync를 다른 run이 진행 중 — 이번 read는 sync를 생략한다(%s).",
            db_path,
        )
        return None
    try:
        if _source_db_is_fresh(db_path, ttl):
            return None
        summary = sync_mois_source_db(
            settings,
            service_slugs=service_slugs,
            org_code=org_code,
            batch_size=batch_size,
        )
        if summary.failed_slugs:
            # 이 경로의 호출자(Phase B resource·feature-update runner)는 summary를 보지 않는다.
            # 부분 성공을 성공으로 넘기면 실패 업종이 매 run 조용히 낡고, marker가 없어 매 run이
            # 전국 sync를 다시 돈다 — 업종 격리는 전용 sync op에서만 허용한다.
            raise MoisSourceSyncSlugFailures(
                summary.failed_slugs,
                len(summary.service_slugs) + len(summary.failed_slugs),
                len(summary.service_slugs) + len(summary.failed_slugs),
                reason="Phase B 직전 sync는 업종 하나의 실패도 허용하지 않는다",
            )
        if summary.service_slugs == tuple(sorted(PROMOTED_SERVICE_SLUGS)) and org_code is None:
            _write_sync_marker(db_path)
        return summary
    finally:
        _release_sync_lock(fd, lock)


MOIS_SOURCE_SYNC_JOB_TAGS: Final[dict[str, str]] = {
    "kor_travel_map.job_scope": "maintenance",
    "kor_travel_map.job_kind": "mois_localdata_source_sync",
    "kor_travel_map.provider": "python-mois-api",
    "kor_travel_map.timezone": KST_TIMEZONE,
}
"""MOIS Phase A source sync Dagster job 공통 tag."""

_MOIS_SOURCE_SYNC_CONFIG_SCHEMA: Final[dict[str, object]] = {
    "service_slugs": Field(
        Array(String),
        default_value=[],
        description=(
            "적재할 LOCALDATA 업종 slug 목록. 빈 목록이면 krtour "
            "PROMOTED_SERVICE_SLUGS(42 업종) 전체를 쓴다."
        ),
    ),
    "org_code": Field(
        Noneable(String),
        default_value=None,
        description="지역 필터 org_code. None이면 전국 파일을 받는다.",
    ),
    "batch_size": Field(
        Int,
        default_value=1000,
        description="소스 DB upsert batch 크기.",
    ),
    "max_shrink_ratio": Field(
        Noneable(Float),
        default_value=None,
        description=(
            "전국 파일이 직전보다 이 비율까지 줄어도 받아들인다(1이면 언제나). 정말 줄어든 것을 "
            "확인한 업종을 service_slugs로 지정했을 때만 쓴다."
        ),
    ),
}


def _tag_failed_slugs(context: OpExecutionContext, failed: tuple[tuple[str, str], ...]) -> None:
    """실패 업종을 run tag로 남긴다 — API precheck가 ``disabled_reason``에 싣는다."""

    value = ",".join(f"{slug}:{kind}" for slug, kind in failed)
    context.instance.add_run_tags(
        context.run_id, {MOIS_SOURCE_SYNC_FAILED_SLUGS_TAG: value[:1000]}
    )


MOIS_SOURCE_SYNC_MAX_RETRIES: Final[int] = MAINTENANCE_RETRY_POLICY.max_retries
"""MOIS Phase A sync op의 재시도 횟수(종전 ``MAINTENANCE_RETRY_POLICY``와 같은 3회)."""


def mois_source_sync_retry_delay(attempt: int) -> float:
    """``attempt``(0부터)번째 재시도 전 대기 초 — 60·120·240초에 equal jitter(절반만 흩뜨림).

    종전 ``RetryPolicy(delay=60, EXPONENTIAL, PLUS_MINUS)``의 60·180·420초 ± 60초 대신
    ``kortravelcommon.backoff.backoff_seconds``를 쓴다(상한 420초).
    """
    return backoff_seconds(
        attempt + 1,
        base_seconds=float(MAINTENANCE_RETRY_POLICY.delay or 60),
        cap_seconds=420.0,
    )


@op(
    # NOTE: job 이름(`mois_localdata_source_sync`)과 달라야 한다 — Dagster job은
    # 동명 graph를 만들므로 op가 같은 이름이면 repository 전체 로드가
    # DagsterInvalidDefinitionError로 실패한다 (#384, T-212e에서 발견).
    name="sync_mois_localdata_source_db",
    config_schema=_MOIS_SOURCE_SYNC_CONFIG_SCHEMA,
)
# in-process executor(run 하나 = 프로세스 하나)에서 재시도 대기가 종료 요청을 막지 않게 대기를 op
# 안에서 한다(kortravelcommon 0.1.0.dev5 ``dagster_retry.retry_in_op``). 재시도 대상은 종전
# ``RetryPolicy``와 같다 — ``Failure``(업종 실패 한도·형식 변경, ``allow_retries=False``)는
# 재시도하지 않고 그 밖의 예외는 다시 돈다.
@retry_in_op(
    should_retry=lambda exc: True,
    max_retries=MOIS_SOURCE_SYNC_MAX_RETRIES,
    delay_seconds=mois_source_sync_retry_delay,
    label="MOIS 소스 DB sync 실패",
)
def mois_localdata_source_sync_op(context: OpExecutionContext) -> dict[str, object]:
    """LOCALDATA 인허가 파일을 받아 MOIS 소스 DB를 갱신한다(Phase A)."""
    settings = KorTravelMapSettings()
    config = cast(Mapping[str, object], context.op_config)

    raw_slugs = config.get("service_slugs") or ()
    service_slugs: tuple[str, ...] | None = (
        tuple(str(slug) for slug in cast("Iterable[object]", raw_slugs)) or None
    )
    org_code_value = config.get("org_code")
    org_code = str(org_code_value) if org_code_value else None
    batch_size = int(cast("int", config.get("batch_size") or 1000))
    max_shrink_ratio = cast("float | None", config.get("max_shrink_ratio"))
    if max_shrink_ratio is not None and service_slugs is None:
        raise Failure(
            description="max_shrink_ratio는 service_slugs로 업종을 지정했을 때만 쓴다.",
            allow_retries=False,
        )

    db_path = settings.mois_source_db_path
    if db_path is None:
        raise ProviderCredentialMissing(
            "MOIS Phase A 소스 DB sync에는 대상 SQLite DB 경로가 필요하다. "
            "KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH를 설정하라."
        )
    parent = pathlib.Path(db_path).parent
    if str(parent) and not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)
    lock = _sync_lock_path(db_path)
    fd = _acquire_sync_lock(lock)
    if fd is None:
        raise RuntimeError("MOIS 소스 DB sync가 이미 진행 중입니다. 기존 run 완료 후 재시도하세요.")
    try:
        # 이 op은 asset이 아니라 plain `@op`이라 asset wrapper의 계수기를 지나지
        # 않는다. Phase A가 전국 LOCALDATA 파일을 slug마다 받으므로 여기서 직접
        # 열지 않으면 `note_upstream_request()`가 전부 no-op이다(3차 적대 리뷰).
        with (
            bind_call_context(run_id=context.run_id, step_key=context.op_def.name),
            counting_upstream_requests(),
        ):
            try:
                summary = sync_mois_source_db(
                    settings,
                    service_slugs=service_slugs,
                    org_code=org_code,
                    batch_size=batch_size,
                    max_shrink_ratio=max_shrink_ratio,
                    dagster_run_id=context.run_id,
                )
            except Exception as exc:
                if isinstance(exc, MoisSourceSyncSlugFailures):
                    # 한도에 닿아 멈춘 경우 — 운영 화면 precheck가 실패 업종과 이유를 보게 한다.
                    _tag_failed_slugs(context, exc.failed_slugs)
                # 형식 변경이 격리 밖에서 올라온 경우도 재시도하지 않는다. 이미 재시도를 끈
                # `Failure`(업종 실패 한도)는 그대로 둔다 — 실패 업종 목록을 잃지 않게.
                if not isinstance(exc, Failure):
                    raise_terminal_if_provider_schema_drift(exc)
                # 실패한 step은 output을 내지 않으므로 여기서 남기지 않으면
                # 소비량이 사라진다.
                #
                # **쿼터 판정은 걸지 않는다.** 4차에서 `raise_terminal_if_quota_exhausted`
                # 를 걸었는데 5차가 그것이 **발화할 수 없는 죽은 코드**임을 잡았다 -
                # `mois` lib은 쿼터 전용 예외도 `failure_kind`도 `status_code`도
                # 갖지 않는다(provider 소스 확인, `quota_exhaustion.QUOTA_EXCEPTION_TYPES`
                # 주석이 같은 사실을 이미 적어 두었다). 걸어 두면 구조 검사가 이 op을
                # "쿼터 판정을 거는 경계"로 세어 **막았다고 보증한다** - 3차가 없앤
                # '이름으로 초록' 패턴의 재발이다. MOIS가 한도를 알려 주게 되기
                # 전까지 이 경로는 `MAINTENANCE_RETRY_POLICY`대로 재시도한다.
                observed = observed_upstream_requests()
                if observed is not None:
                    context.log.warning(
                        "MOIS Phase A가 실패했지만 upstream 요청은 나갔다 (%s=%d)",
                        UPSTREAM_REQUESTS_METADATA_KEY,
                        observed,
                    )
                raise
            observed_requests = observed_upstream_requests()
        if summary.failed_slugs:
            # 성공한 업종은 이미 소스 DB에 commit됐다. 그래도 run을 SUCCESS로 끝내면 실패 알림이
            # 울리지 않고 그 업종이 조용히 낡는다 — 재시도 없이(같은 결과) 실패로 끝낸다.
            _tag_failed_slugs(context, summary.failed_slugs)
            context.instance.add_run_tags(
                context.run_id, {MOIS_SOURCE_SYNC_COVERAGE_TAG: "partial"}
            )
            extra = {"synced_slug_count": str(len(summary.service_slugs))}
            if observed_requests is not None:
                extra[UPSTREAM_REQUESTS_METADATA_KEY] = str(observed_requests)
            raise MoisSourceSyncSlugFailures(
                summary.failed_slugs,
                len(summary.service_slugs) + len(summary.failed_slugs),
                len(summary.service_slugs) + len(summary.failed_slugs),
                reason="성공한 업종은 반영했지만 실패 업종이 있다",
                extra_metadata=extra,
            )
        full_coverage = (
            summary.service_slugs == tuple(sorted(PROMOTED_SERVICE_SLUGS)) and org_code is None
        )
        if full_coverage:
            # Phase-B resource/feature-update runner도 같은 marker를 freshness 정본으로
            # 읽는다. full sync 성공과 marker 교체가 분리되면 바로 전국 sync를 재실행한다.
            _write_sync_marker(summary.db_path)
        elif org_code is None:
            # 앞 run에서 실패한 업종만 다시 받아 전 업종이 채워졌으면 그것도 full coverage다.
            full_coverage = _write_marker_if_all_slugs_are_fresh(
                summary.db_path, settings.mois_source_sync_ttl_hours
            )
    finally:
        _release_sync_lock(fd, lock)
    metadata = summary.as_metadata()
    coverage = MOIS_SOURCE_SYNC_FULL_COVERAGE if full_coverage else "partial"
    # Run SUCCESS만으로는 custom service_slugs/org_code 부분 동기화와
    # PROMOTED 전체·전국 동기화를 구분할 수 없다. 실제 provider 결과를
    # 확인한 op 성공 경로에서만 durable run tag를 남긴다.
    context.instance.add_run_tags(
        context.run_id,
        {MOIS_SOURCE_SYNC_COVERAGE_TAG: coverage},
    )
    metadata["coverage"] = coverage
    if observed_requests is not None:
        metadata[UPSTREAM_REQUESTS_METADATA_KEY] = observed_requests
    context.add_output_metadata(metadata)
    return metadata


@single_process_job(
    name="mois_localdata_source_sync",
    # 매주. 14일 표본이 성공 1건(8,978초, 6월 1,447초에서 늘었다)뿐이라 전역 상한과 같은 6시간을
    # 명시한다 — 표본이 쌓이면 줄인다.
    # schedule tag는 상수만 싣는다 — 우선순위는 job 정의 tag에만(RunRequest가 같은
    # key를 덮지 않게, Manager docs/dagster-tenant-fairness.md §3).
    tags={
        **MOIS_SOURCE_SYNC_JOB_TAGS,
        MAX_RUNTIME_SECONDS_TAG: "21600",
        **run_priority_tags("mois_localdata_source_sync"),
    },
    description=(
        "LOCALDATA 인허가 파일을 받아 MOIS 소스 SQLite DB(Phase A)를 갱신한다. "
        "Phase B feature-load fetcher가 이 DB를 읽는다."
    ),
)
def mois_localdata_source_sync_job() -> None:
    """운영자가 Dagster UI/API/스케줄에서 실행하는 MOIS Phase A sync job."""
    mois_localdata_source_sync_op()


MOIS_SOURCE_SYNC_CRON: Final[str] = "10 22 * * 0"
"""원천 파일 DB 갱신 코드 기본 cron(주 1회). 큐 우선순위 분류(``run_priority``)도 이 값을 본다."""

MOIS_SOURCE_SYNC_SCHEDULES: Final = [
    map_schedule(
        name="mois_localdata_source_sync_weekly_schedule",
        job=mois_localdata_source_sync_job,
        default_cron=MOIS_SOURCE_SYNC_CRON,
        tags=MOIS_SOURCE_SYNC_JOB_TAGS,
        description=(
            "MOIS LOCALDATA 소스 DB를 주 1회(일 22:10 KST) 갱신한다."
        ),
    )
]
"""MOIS Phase A source sync schedule. 기본 RUNNING(``schedule_defaults``)."""

MOIS_SOURCE_SYNC_JOBS: Final = [mois_localdata_source_sync_job]
