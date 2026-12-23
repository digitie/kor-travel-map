"""MOIS Phase A LOCALDATA 소스 DB sync 단위 테스트 (T-RV-04b)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from types import ModuleType
from typing import Any, cast

import pytest
from dagster import Failure, RetryRequested, build_op_context
from kortravelmap.providers.mois import (
    MOIS_SOURCE_SYNC_COVERAGE_TAG,
    MOIS_SOURCE_SYNC_FAILED_SLUGS_TAG,
    MOIS_SOURCE_SYNC_FULL_COVERAGE,
    PROMOTED_SERVICE_SLUGS,
)
from kortravelmap.settings import KorTravelMapSettings

from kortravelmap.dagster import mois_source_sync
from kortravelmap.dagster.mois_source_sync import (
    MoisSourceSyncSummary,
    ensure_mois_source_db_fresh,
    mois_localdata_source_sync_op,
    read_mois_source_synced_at,
    sync_mois_source_db,
)
from kortravelmap.dagster.provider_fetchers import ProviderCredentialMissing

pytestmark = pytest.mark.filterwarnings(
    "ignore:Parameter `owners` of initializer `SensorDefinition.__init__`"
    ".*:dagster_shared.utils.warnings.BetaWarning"
)


class _FakeSyncResult:
    def __init__(self, service_slugs: tuple[str, ...]) -> None:
        self.service_slugs = service_slugs
        self.sync_kind = "localdata_full"
        self.scanned_count = 10
        self.upserted_count = 8
        self.open_count = 6
        self.closed_count = 2
        self.unknown_status_count = 0
        self.removed_count = 1


class _FakeFileClient:
    instances: list[_FakeFileClient] = []

    def __init__(self, **_kwargs: Any) -> None:
        self.closed = False
        _FakeFileClient.instances.append(self)

    # 실물 `LocalDataFileClient`의 정리 메서드는 `aclose`뿐이다
    # (`python-mois-api/src/mois/files.py:77`) — 동기 `close`는 없다.
    async def aclose(self) -> None:
        self.closed = True


def _install_fake_mois(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    _FakeFileClient.instances = []
    calls: dict[str, Any] = {"sync_calls": []}

    def _create_sqlite_schema(engine: Any, **_kwargs: Any) -> bool:
        calls["schema_engine"] = engine
        return True

    # 실물 `mois.sync_localdata_source_db`는 코루틴이다
    # (`python-mois-api/src/mois/db.py:688 async def`).
    async def _sync_localdata_source_db(
        session: Any,
        client: Any,
        *,
        service_slugs: Any,
        org_code: str | None = None,
        batch_size: int = 1000,
        sync_kind: str = "localdata_full",
        commit: bool = False,
        max_shrink_ratio: float | None = None,
    ) -> _FakeSyncResult:
        # 실물은 이 session에 **`await session.run_sync(...)`를 부른다**
        # (`python-mois-api/src/mois/db.py:732`). 대역이 session을 받기만 하고
        # 쓰지 않으면 동기 `Session`이 넘어와도 이 스위트는 전부 초록이다 —
        # 2026-09-18 prod에서 바로 그 형상이
        # `AttributeError: 'Session' object has no attribute 'run_sync'`로
        # 죽었는데 여기서는 아무것도 빨개지지 않았다. 대역은 실물이 session에
        # 요구하는 것을 **그대로** 요구해야 한다.
        await session.run_sync(lambda _sync_session: None)
        slugs = tuple(service_slugs)
        call = {
            "session": session,
            "client": client,
            "service_slugs": slugs,
            "org_code": org_code,
            "batch_size": batch_size,
            "commit": commit,
            "sync_kind": sync_kind,
            "max_shrink_ratio": max_shrink_ratio,
        }
        calls["sync"] = call
        calls["sync_calls"].append(call)
        return _FakeSyncResult(slugs)

    module = ModuleType("mois")
    module.__dict__["create_sqlite_schema"] = _create_sqlite_schema
    module.__dict__["sqlite_storage_is_outdated"] = lambda _engine: False
    module.__dict__["LocalDataFileClient"] = _FakeFileClient
    module.__dict__["sync_localdata_source_db"] = _sync_localdata_source_db
    monkeypatch.setitem(sys.modules, "mois", module)
    return calls


def test_sync_raises_when_db_path_unset() -> None:
    settings = KorTravelMapSettings(mois_source_db_path=None)

    with pytest.raises(ProviderCredentialMissing):
        sync_mois_source_db(settings)


def test_full_coverage_version_is_derived_from_current_promoted_slug_set() -> None:
    expected_digest = hashlib.sha256(
        "\n".join(
            (*sorted(PROMOTED_SERVICE_SLUGS), "row-key:service_slug,opn_authority_code,mng_no")
        ).encode("utf-8")
    ).hexdigest()

    assert (f"promoted-national-sha256:{expected_digest}") == MOIS_SOURCE_SYNC_FULL_COVERAGE


def test_sync_uses_promoted_slugs_commits_and_closes(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_fake_mois(monkeypatch)
    db_file = tmp_path / "mois-source.sqlite"
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file))

    summary = sync_mois_source_db(settings)

    assert isinstance(summary, MoisSourceSyncSummary)
    # 기본 service_slugs는 PROMOTED_SERVICE_SLUGS 전체를 정렬해 쓴다.
    expected_slugs = tuple(sorted(PROMOTED_SERVICE_SLUGS))
    assert [call["service_slugs"] for call in calls["sync_calls"]] == [
        (slug,) for slug in expected_slugs
    ]
    assert summary.service_slugs == expected_slugs
    # Phase A는 업종별 commit=True로 영속화해 SQLite WAL을 주기적으로 줄인다.
    assert all(call["commit"] is True for call in calls["sync_calls"])
    assert all(call["org_code"] is None for call in calls["sync_calls"])
    # provider sync 결과 count를 업종별로 합산한다.
    assert summary.scanned_count == 10 * len(expected_slugs)
    assert summary.upserted_count == 8 * len(expected_slugs)
    assert summary.open_count == 6 * len(expected_slugs)
    assert summary.closed_count == 2 * len(expected_slugs)
    assert summary.unknown_status_count == 0
    assert summary.db_path == str(db_file)
    # file client는 finally에서 닫힌다.
    assert len(_FakeFileClient.instances) == 1
    assert _FakeFileClient.instances[0].closed is True


def test_sync_passes_custom_slugs_org_and_batch(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_fake_mois(monkeypatch)
    settings = KorTravelMapSettings(mois_source_db_path=str(tmp_path / "src.sqlite"))

    summary = sync_mois_source_db(
        settings,
        service_slugs=["restaurants", "bars_and_clubs"],
        org_code="6110000",
        batch_size=250,
    )

    # 명시 slug도 정렬해서 전달한다.
    assert [call["service_slugs"] for call in calls["sync_calls"]] == [
        ("bars_and_clubs",),
        ("restaurants",),
    ]
    assert summary.service_slugs == ("bars_and_clubs", "restaurants")
    assert all(call["org_code"] == "6110000" for call in calls["sync_calls"])
    assert all(call["batch_size"] == 250 for call in calls["sync_calls"])


def test_sync_creates_parent_directory(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_mois(monkeypatch)
    nested = tmp_path / "missing" / "dir" / "mois.sqlite"
    settings = KorTravelMapSettings(mois_source_db_path=str(nested))

    sync_mois_source_db(settings)

    assert nested.parent.is_dir()


def test_checkpoint_runs_after_each_slug_and_once_at_end(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#614 회귀 가드: WAL checkpoint가 슬러그별 + 마지막에 호출되는지 구조적으로 단언.

    슬러그당 checkpoint 줄을 지우거나 위치를 옮기면 이 테스트가 깨진다(기존 테스트는
    전부 green으로 남아 회귀가 보이지 않았다)."""
    import kortravelmap.dagster.mois_source_sync as mod

    calls = _install_fake_mois(monkeypatch)
    settings = KorTravelMapSettings(mois_source_db_path=str(tmp_path / "ck.sqlite"))

    # checkpoint 호출 시점의 누적 sync 호출 수를 기록 → sync와 interleave 검증.
    sync_counts_at_checkpoint: list[int] = []

    def _spy(engine: Any) -> None:
        sync_counts_at_checkpoint.append(len(calls["sync_calls"]))

    monkeypatch.setattr(mod, "_checkpoint_sqlite_wal", _spy)

    sync_mois_source_db(settings, service_slugs=["c", "a", "b"])

    # 슬러그 3개 → 슬러그별 3회 + outer finally 1회 = 4회.
    # sync 직후마다 호출되므로 누적 sync 수는 [1, 2, 3, 3](마지막은 전체 완료 후).
    assert sync_counts_at_checkpoint == [1, 2, 3, 3]


def test_sync_raises_on_empty_explicit_slugs(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """명시적 빈 slug 목록은 fail-fast(ValueError) — 조용한 no-op 회귀 방지."""
    _install_fake_mois(monkeypatch)
    settings = KorTravelMapSettings(mois_source_db_path=str(tmp_path / "empty.sqlite"))

    with pytest.raises(ValueError, match="at least one slug"):
        sync_mois_source_db(settings, service_slugs=[])


def test_checkpoint_is_noop_for_non_sqlite_engine() -> None:
    """비-sqlite dialect면 connect()도 건드리지 않고 즉시 반환한다(early-return)."""
    from kortravelmap.dagster.mois_source_sync import _checkpoint_sqlite_wal

    class _Dialect:
        name = "postgresql"

    class _Engine:
        dialect = _Dialect()

        def connect(self) -> Any:  # pragma: no cover - 호출되면 실패
            raise AssertionError("non-sqlite engine은 checkpoint에서 connect되면 안 된다")

    # 예외 없이 조용히 반환해야 한다.
    _checkpoint_sqlite_wal(cast("Any", _Engine()))


def test_op_runs_sync_and_emits_metadata(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_fake_mois(monkeypatch)
    db_file = tmp_path / "op-source.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    monkeypatch.setenv("KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH", str(db_file))

    context = build_op_context(config={"service_slugs": [], "org_code": None, "batch_size": 1000})
    run_tags: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setattr(
        context.instance,
        "add_run_tags",
        lambda run_id, tags: run_tags.append((run_id, tags)),
    )
    metadata = mois_localdata_source_sync_op(context)

    assert metadata["open_count"] == 6 * len(PROMOTED_SERVICE_SLUGS)
    assert metadata["upserted_count"] == 8 * len(PROMOTED_SERVICE_SLUGS)
    assert metadata["service_slug_count"] == len(PROMOTED_SERVICE_SLUGS)
    assert metadata["db_path"] == str(db_file)
    assert metadata["coverage"] == MOIS_SOURCE_SYNC_FULL_COVERAGE
    # Phase A는 slug마다 LOCALDATA 파일을 받는다. 이 op은 asset wrapper를 지나지
    # 않으므로 계수기를 스스로 열어야 하는데, 열지 않아도 정적 검사는 초록이다
    # (호출 자리만 본다). **이 단언이 그 경계를 효과로 결박하는 유일한 층이다.**
    assert metadata["upstream_requests_min"] == len(PROMOTED_SERVICE_SLUGS), (
        "Phase A가 slug마다 센 수가 op output metadata에 실리지 않았다 — "
        "계수기를 열지 않으면 `note_upstream_request()`가 조용한 no-op이다"
    )
    assert run_tags == [
        (
            context.run_id,
            {MOIS_SOURCE_SYNC_COVERAGE_TAG: MOIS_SOURCE_SYNC_FULL_COVERAGE},
        )
    ]
    assert all(call["commit"] is True for call in calls["sync_calls"])
    marker = db_file.parent / (db_file.name + ".synced")
    assert marker.exists()
    marker_payload = json.loads(marker.read_text(encoding="utf-8"))
    datetime.fromisoformat(marker_payload["synced_at"])
    assert marker_payload["coverage"] == MOIS_SOURCE_SYNC_FULL_COVERAGE

    settings = KorTravelMapSettings(
        mois_source_db_path=str(db_file),
        mois_source_sync_ttl_hours=24,
    )
    sync_calls = _stub_sync(monkeypatch)
    assert ensure_mois_source_db_fresh(settings) is None
    assert sync_calls["n"] == 0


def test_op_tags_custom_scope_as_partial(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_mois(monkeypatch)
    monkeypatch.setenv(
        "KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH",
        str(tmp_path / "partial.sqlite"),
    )
    db_file = tmp_path / "partial.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    context = build_op_context(
        config={
            "service_slugs": ["restaurants"],
            "org_code": "6110000",
            "batch_size": 1000,
        }
    )
    run_tags: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setattr(
        context.instance,
        "add_run_tags",
        lambda run_id, tags: run_tags.append((run_id, tags)),
    )

    metadata = mois_localdata_source_sync_op(context)

    assert metadata["coverage"] == "partial"
    assert run_tags == [(context.run_id, {MOIS_SOURCE_SYNC_COVERAGE_TAG: "partial"})]
    assert not (db_file.parent / (db_file.name + ".synced")).exists()


def test_op_refuses_to_race_existing_source_sync_lock(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_fake_mois(monkeypatch)
    db_file = tmp_path / "locked.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    (db_file.parent / (db_file.name + ".lock")).write_text("held", encoding="utf-8")
    monkeypatch.setenv("KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH", str(db_file))
    context = build_op_context(config={"service_slugs": [], "org_code": None, "batch_size": 1000})

    # 본문은 lock을 보고 sync 없이 멈춘다.
    body = mois_localdata_source_sync_op.compute_fn.decorated_fn.__wrapped__  # type: ignore[union-attr]
    with pytest.raises(RuntimeError, match="이미 진행 중"):
        body(context)
    # op 경계(retry_in_op)는 종전 RetryPolicy처럼 다시 돈다 — 대기는 op 안에서, 요청은 0초.
    waits: list[float] = []
    monkeypatch.setattr("time.sleep", waits.append)
    with pytest.raises(RetryRequested) as excinfo:
        mois_localdata_source_sync_op(context)
    assert excinfo.value.seconds_to_wait == 0
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    (wait,) = waits
    assert 30 <= wait <= 60

    assert calls["sync_calls"] == []
    assert not (db_file.parent / (db_file.name + ".synced")).exists()


# -- ensure_mois_source_db_fresh: freshness 게이트(#617 리뷰) --------------------

_SQLITE_HEADER = b"SQLite format 3\x00"


def _stub_sync(monkeypatch: pytest.MonkeyPatch, *, creates: Any = None) -> dict[str, int]:
    """``sync_mois_source_db``를 호출 카운터 stub으로 치환한다(게이트만 검증)."""
    calls = {"n": 0}

    def _spy(_settings: Any, **_kwargs: Any) -> MoisSourceSyncSummary:
        calls["n"] += 1
        if creates is not None:
            creates.write_bytes(_SQLITE_HEADER)
        return MoisSourceSyncSummary(
            db_path="x",
            service_slugs=tuple(sorted(_kwargs.get("service_slugs") or PROMOTED_SERVICE_SLUGS)),
            sync_kind="localdata_full",
            scanned_count=0,
            upserted_count=0,
            open_count=0,
            closed_count=0,
            unknown_status_count=0,
        )

    monkeypatch.setattr("kortravelmap.dagster.mois_source_sync.sync_mois_source_db", _spy)
    return calls


def _write_marker(db_file: Any, *, hours_ago: float = 0.0) -> None:
    stamp = datetime.now(UTC) - timedelta(hours=hours_ago)
    (db_file.parent / (db_file.name + ".synced")).write_text(
        json.dumps(
            {
                "synced_at": stamp.isoformat(),
                "coverage": MOIS_SOURCE_SYNC_FULL_COVERAGE,
            }
        ),
        encoding="utf-8",
    )


def test_outdated_source_db_is_dropped_with_its_marker_before_the_download(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """관리번호만으로 구분하던 옛 파일은 지우고 다시 받는다. 중간에 실패해도 쓰지 않는다."""
    db_file = tmp_path / "mois.sqlite"
    leftovers = [db_file.parent / f"mois.sqlite{suffix}" for suffix in ("", "-wal", "-shm")]
    for path in leftovers:
        path.write_bytes(b"")
    _write_marker(db_file, hours_ago=1.0)
    _install_fake_mois(monkeypatch)
    fake = cast(Any, sys.modules["mois"])
    monkeypatch.setattr(fake, "sqlite_storage_is_outdated", lambda _engine: True)
    seen: list[bool] = []

    def _create(_engine: Any) -> bool:
        seen.extend(path.exists() for path in leftovers)
        raise RuntimeError("중간 실패")

    monkeypatch.setattr(fake, "create_sqlite_schema", _create)
    with pytest.raises(RuntimeError, match="중간 실패"):
        sync_mois_source_db(KorTravelMapSettings(mois_source_db_path=str(db_file)))
    assert seen == [False, False, False]
    assert read_mois_source_synced_at(str(db_file)) is None


def test_ensure_fails_while_another_run_builds_the_first_source_db(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """다른 run이 받는 중이면 직전 자료로 진행한다. 쓸 만한 직전 자료가 없으면 실패한다."""
    db_file = tmp_path / "mois.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    (tmp_path / "mois.sqlite.lock").write_text("", encoding="utf-8")
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file), mois_source_sync_ttl_hours=24)
    calls = _stub_sync(monkeypatch)
    with pytest.raises(RuntimeError, match="다른 run이 처음부터 받는 중"):
        ensure_mois_source_db_fresh(settings)

    _write_marker(db_file, hours_ago=48.0)
    assert ensure_mois_source_db_fresh(settings) is None
    assert calls["n"] == 0


def test_ensure_skips_sync_when_db_fresh(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "mois.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    _write_marker(db_file, hours_ago=1.0)
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file), mois_source_sync_ttl_hours=24)
    calls = _stub_sync(monkeypatch)
    assert ensure_mois_source_db_fresh(settings) is None
    assert calls["n"] == 0  # fresh → Phase A sync 생략


def test_ensure_syncs_when_missing_then_skips_within_ttl(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "mois.sqlite"
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file), mois_source_sync_ttl_hours=24)
    calls = _stub_sync(monkeypatch, creates=db_file)
    # 1) DB 없음 → sync 1회 + 마커 기록
    assert ensure_mois_source_db_fresh(settings) is not None
    assert calls["n"] == 1
    assert (db_file.parent / (db_file.name + ".synced")).exists()
    # 2) TTL 이내 재호출 → fresh → 재sync 없음(센서가 매번 큐잉해도 전국 sync 안 함)
    assert ensure_mois_source_db_fresh(settings) is None
    assert calls["n"] == 1


def test_ensure_syncs_when_marker_stale(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "mois.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    _write_marker(db_file, hours_ago=48.0)
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file), mois_source_sync_ttl_hours=24)
    calls = _stub_sync(monkeypatch)
    assert ensure_mois_source_db_fresh(settings) is not None
    assert calls["n"] == 1  # 마커 stale → 재sync


def test_ensure_syncs_when_marker_coverage_is_from_old_promoted_set(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "mois.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    marker = db_file.parent / (db_file.name + ".synced")
    marker.write_text(
        json.dumps(
            {
                "synced_at": datetime.now(UTC).isoformat(),
                "coverage": "promoted-national-sha256:old",
            }
        ),
        encoding="utf-8",
    )
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file), mois_source_sync_ttl_hours=24)
    calls = _stub_sync(monkeypatch)

    assert ensure_mois_source_db_fresh(settings) is not None
    assert calls["n"] == 1


def test_ensure_syncs_when_marker_timestamp_is_in_future(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "mois.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    _write_marker(db_file, hours_ago=-1.0)
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file), mois_source_sync_ttl_hours=24)
    calls = _stub_sync(monkeypatch)

    assert ensure_mois_source_db_fresh(settings) is not None
    assert calls["n"] == 1


def test_ensure_partial_sync_does_not_mark_full_coverage_fresh(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "mois.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file), mois_source_sync_ttl_hours=24)
    calls = _stub_sync(monkeypatch)

    assert (
        ensure_mois_source_db_fresh(
            settings,
            service_slugs=["general_restaurants"],
        )
        is not None
    )
    assert calls["n"] == 1
    assert not (db_file.parent / (db_file.name + ".synced")).exists()


# -- 업종 격리: 한 업종의 실패(형식 변경 등)가 나머지를 멈추지 않는다 ------------------


class _MoisError(Exception):
    """``mois.MoisError`` 대역 — 격리 판정은 provider 예외 계열을 ``mois.MoisError``로 본다."""


class _MoisSchemaDriftError(_MoisError):
    """``mois.MoisSchemaDriftError`` 대역 — 결정적 오류(``retryable=False``)라 재시도하지 않는다."""

    retryable = False


def _install_failing_mois(
    monkeypatch: pytest.MonkeyPatch,
    failing: set[str],
    *,
    error: Callable[[str], BaseException] | None = None,
) -> list[str]:
    called: list[str] = []

    async def _sync(session: Any, client: Any, *, service_slugs: Any, **_kw: Any) -> Any:
        await session.run_sync(lambda _s: None)
        slug = tuple(service_slugs)[0]
        called.append(slug)
        if slug in failing:
            if error is not None:
                raise error(slug)
            raise _MoisSchemaDriftError(f"localdata {slug}: 헤더 BPLC_NM 사라짐")
        return _FakeSyncResult((slug,))

    module = ModuleType("mois")
    module.__dict__["MoisError"] = _MoisError
    module.__dict__["create_sqlite_schema"] = lambda engine, **_kw: True
    module.__dict__["sqlite_storage_is_outdated"] = lambda _engine: False
    module.__dict__["LocalDataFileClient"] = _FakeFileClient
    module.__dict__["sync_localdata_source_db"] = _sync
    monkeypatch.setitem(sys.modules, "mois", module)
    return called


def test_failure_limit_is_half_rounded_up() -> None:
    from kortravelmap.dagster.mois_source_sync import mois_slug_failure_limit

    assert mois_slug_failure_limit(1) == 1
    assert mois_slug_failure_limit(2) == 1
    assert mois_slug_failure_limit(3) == 2
    assert mois_slug_failure_limit(42) == 21


def test_one_failing_slug_does_not_abort_the_others(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = _install_failing_mois(monkeypatch, failing={"b"})
    settings = KorTravelMapSettings(mois_source_db_path=str(tmp_path / "iso.sqlite"))

    summary = sync_mois_source_db(settings, service_slugs=["a", "b", "c", "d"])

    # 결정적 오류라 b는 한 번만 부르고(재시도 없음) c·d로 계속 간다.
    assert called == ["a", "b", "c", "d"]
    assert summary.service_slugs == ("a", "c", "d")
    assert summary.failed_slugs == (("b", "_MoisSchemaDriftError"),)
    assert summary.scanned_count == 10 * 3
    metadata = summary.as_metadata()
    assert metadata["failed_slug_count"] == 1
    assert metadata["failed_slugs"] == ["b:_MoisSchemaDriftError"]


def test_failures_reaching_half_raise_and_stop_early(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.dagster.mois_source_sync import MoisSourceSyncSlugFailures

    called = _install_failing_mois(monkeypatch, failing={"a", "b"})
    settings = KorTravelMapSettings(mois_source_db_path=str(tmp_path / "most.sqlite"))

    with pytest.raises(MoisSourceSyncSlugFailures) as caught:
        sync_mois_source_db(settings, service_slugs=["a", "b", "c", "d"])

    # 4개 중 2개(한도) 실패에서 멈춘다 — 결과가 정해졌으니 c·d는 받지 않는다.
    assert called == ["a", "b"]
    assert caught.value.failed_slugs == (
        ("a", "_MoisSchemaDriftError"),
        ("b", "_MoisSchemaDriftError"),
    )
    assert isinstance(caught.value.__cause__, _MoisSchemaDriftError)
    assert _FakeFileClient.instances[-1].closed is True
    # 같은 run에서 다시 돌려도 결과가 같다 — MAINTENANCE_RETRY_POLICY가 3번 다시 받지 않게 한다.
    assert isinstance(caught.value, Failure)
    assert caught.value.allow_retries is False


@pytest.mark.parametrize(
    "error",
    [
        lambda slug: sqlite3.OperationalError("database or disk is full"),
        lambda slug: AttributeError("'LocalDataFileClient' object has no attribute 'x'"),
    ],
    ids=["sqlite-disk-full", "provider-api-mismatch"],
)
def test_environment_error_aborts_on_the_first_slug(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    error: Callable[[str], BaseException],
) -> None:
    from kortravelmap.dagster.mois_source_sync import MoisSourceSyncSlugFailures

    called = _install_failing_mois(monkeypatch, failing={"a", "b", "c", "d"}, error=error)
    settings = KorTravelMapSettings(mois_source_db_path=str(tmp_path / "env.sqlite"))

    with pytest.raises((sqlite3.OperationalError, AttributeError)) as caught:
        sync_mois_source_db(settings, service_slugs=["a", "b", "c", "d"])

    # 환경·API 불일치는 모든 업종에서 똑같이 실패한다 — 격리하지 않고 첫 업종에서 원 예외 그대로.
    assert called == ["a"]
    assert not isinstance(caught.value, MoisSourceSyncSlugFailures)
    assert type(caught.value) in {sqlite3.OperationalError, AttributeError}


def test_ensure_path_raises_on_any_failed_slug_and_writes_no_marker(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.dagster.mois_source_sync import MoisSourceSyncSlugFailures

    failing = sorted(PROMOTED_SERVICE_SLUGS)[0]
    called = _install_failing_mois(monkeypatch, failing={failing})
    db_file = tmp_path / "ensure-partial.sqlite"
    settings = KorTravelMapSettings(mois_source_db_path=str(db_file), mois_source_sync_ttl_hours=24)

    with pytest.raises(MoisSourceSyncSlugFailures) as caught:
        ensure_mois_source_db_fresh(settings)

    # 업종 격리는 전용 op 경로의 것이다. Phase B 직전 경로는 한 업종 실패도 run 실패로 올린다 —
    # 호출자가 summary를 보지 않으므로 조용한 성공이 되면 그 업종이 매 run 낡는다.
    assert len(called) == len(PROMOTED_SERVICE_SLUGS)
    assert caught.value.failed_slugs == ((failing, "_MoisSchemaDriftError"),)
    assert caught.value.allow_retries is False
    assert not (db_file.parent / (db_file.name + ".synced")).exists()
    assert not (db_file.parent / (db_file.name + ".lock")).exists()


def test_op_with_failed_slug_commits_the_rest_then_fails_without_retry(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.dagster.mois_source_sync import MoisSourceSyncSlugFailures

    failing = sorted(PROMOTED_SERVICE_SLUGS)[0]
    called = _install_failing_mois(monkeypatch, failing={failing})
    db_file = tmp_path / "op-partial.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    monkeypatch.setenv("KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH", str(db_file))
    context = build_op_context(config={"service_slugs": [], "org_code": None, "batch_size": 1000})
    run_tags: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setattr(
        context.instance,
        "add_run_tags",
        lambda run_id, tags: run_tags.append((run_id, tags)),
    )

    with pytest.raises(MoisSourceSyncSlugFailures) as caught:
        mois_localdata_source_sync_op(context)

    # 성공 업종은 전부 받았다(업종 격리). 그래도 run은 실패다 — SUCCESS면 알림이 울리지 않는다.
    assert len(called) == len(PROMOTED_SERVICE_SLUGS)
    assert caught.value.allow_retries is False
    assert caught.value.failed_slugs == ((failing, "_MoisSchemaDriftError"),)
    tags = {key: value for _run_id, tag in run_tags for key, value in tag.items()}
    assert tags[MOIS_SOURCE_SYNC_FAILED_SLUGS_TAG] == f"{failing}:_MoisSchemaDriftError"
    assert tags[MOIS_SOURCE_SYNC_COVERAGE_TAG] == "partial"
    # 한 업종이라도 빠지면 전국 full coverage가 아니다 — marker를 쓰지 않는다.
    assert not (db_file.parent / (db_file.name + ".synced")).exists()
    assert not (db_file.parent / (db_file.name + ".lock")).exists()


def test_op_tags_failed_slugs_when_the_threshold_stops_the_sync(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kortravelmap.dagster.mois_source_sync import MoisSourceSyncSlugFailures

    _install_failing_mois(monkeypatch, failing={"a", "b"})
    db_file = tmp_path / "op-stop.sqlite"
    db_file.write_bytes(_SQLITE_HEADER)
    monkeypatch.setenv("KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH", str(db_file))
    context = build_op_context(
        config={"service_slugs": ["a", "b", "c"], "org_code": None, "batch_size": 1000}
    )
    run_tags: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setattr(
        context.instance,
        "add_run_tags",
        lambda run_id, tags: run_tags.append((run_id, tags)),
    )

    with pytest.raises(MoisSourceSyncSlugFailures) as caught:
        mois_localdata_source_sync_op(context)

    assert caught.value.allow_retries is False
    assert run_tags == [
        (
            context.run_id,
            {MOIS_SOURCE_SYNC_FAILED_SLUGS_TAG: "a:_MoisSchemaDriftError,b:_MoisSchemaDriftError"},
        )
    ]


def _write_sync_log(db_file: Any, slugs: Any, *, at: datetime, status: str = "success") -> None:
    """provider가 남기는 업종별 기록. 시각은 시간대 없는 한국 시각이다."""
    with closing(sqlite3.connect(db_file)) as connection, connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS mois_batch_sync_log (service_slug TEXT, sync_kind TEXT,"
            " status TEXT, last_success_at TEXT, PRIMARY KEY (service_slug, sync_kind))"
        )
        connection.executemany(
            "INSERT OR REPLACE INTO mois_batch_sync_log VALUES (?, 'localdata_full', ?, ?)",
            [(slug, status, at.strftime("%Y-%m-%d %H:%M:%S.%f")) for slug in slugs],
        )


@pytest.mark.parametrize(
    ("others", "hours_ago", "completed"),
    [("success", 3, True), ("failed", 3, False), ("success", 30, False)],
)
def test_op_completes_the_full_coverage_by_syncing_only_the_failed_slug(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    others: str,
    hours_ago: int,
    completed: bool,
) -> None:
    calls = _install_fake_mois(monkeypatch)
    db_file = tmp_path / "retry.sqlite"
    monkeypatch.setenv("KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH", str(db_file))
    failed, *rest = sorted(PROMOTED_SERVICE_SLUGS)
    now = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
    first = now - timedelta(hours=hours_ago)
    _write_sync_log(db_file, rest, at=first, status=others)
    _write_sync_log(db_file, [failed], at=now)
    context = build_op_context(
        config={
            "service_slugs": [failed], "org_code": None, "batch_size": 1000, "max_shrink_ratio": 1.0
        }  # fmt: skip
    )
    monkeypatch.setattr(context.instance, "add_run_tags", lambda *_args: None)

    metadata = mois_localdata_source_sync_op(context)

    assert calls["sync"]["max_shrink_ratio"] == 1.0
    synced_at = read_mois_source_synced_at(str(db_file))
    if completed:
        assert metadata["coverage"] == MOIS_SOURCE_SYNC_FULL_COVERAGE
        # 가장 먼저 받은 업종의 시각이다.
        assert synced_at == first.replace(tzinfo=timezone(timedelta(hours=9)))
    else:
        assert metadata["coverage"] == "partial"
        assert synced_at is None


def test_a_shrunk_file_is_accepted_only_for_named_slugs(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_fake_mois(monkeypatch)
    monkeypatch.setenv("KOR_TRAVEL_MAP_MOIS_SOURCE_DB_PATH", str(tmp_path / "shrunk.sqlite"))
    context = build_op_context(config={"max_shrink_ratio": 1.0})
    with pytest.raises(Failure, match="service_slugs"):
        mois_localdata_source_sync_op(context)
    with pytest.raises(ValueError, match="업종을 지정했을 때만"):
        sync_mois_source_db(
            KorTravelMapSettings(mois_source_db_path=str(tmp_path / "shrunk.sqlite")),
            max_shrink_ratio=1.0,
        )
    assert calls["sync_calls"] == []
    # 정기 일정은 설정 없이 돌아 이 값을 쓰지 못한다.
    assert mois_source_sync.MOIS_SOURCE_SYNC_SCHEDULES[0].job_name == "mois_localdata_source_sync"


def test_a_single_authority_sync_does_not_count_as_a_nationwide_one(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_fake_mois(monkeypatch)
    settings = KorTravelMapSettings(mois_source_db_path=str(tmp_path / "org.sqlite"))
    sync_mois_source_db(settings, service_slugs=["golf_courses"], org_code="6110000")
    assert calls["sync"]["sync_kind"] == "localdata_org"
    sync_mois_source_db(settings, service_slugs=["golf_courses"])
    assert calls["sync"]["sync_kind"] == "localdata_full"
