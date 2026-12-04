"""fence 줄에서 시간이 다 된 적재는 받아 둔 입력으로 쓰기만 다시 연다(T-LOAD-LOCK-WAIT 3안).

한 번의 무장 대기(기본 900초)보다 오래 쥐는 적재(등산로 대량 은퇴 run 약 33분, ADR-128) 뒤에서
적재는 55P03으로 끝났고, Dagster retry가 fetch·역지오코딩부터 다시 했다. 이 파일은 다음을 결박한다.

- 표식: 무장한 대기 문장의 55P03만 ``armed_lock_wait_expired``가 된다(다른 SQLSTATE·무장 없는
  잠금은 아니다).
- client: 표식이 선 실패만 예산 안에서 새 transaction으로 다시 연다. 마지막 대기는 남은 예산으로
  줄고, 예산·결합 client·다른 오류·대기 끔에서는 다시 열지 않는다.
- 스트리밍 snapshot: stream은 한 번만 당기고, 다시 연 시도는 spool을 처음부터 다시 읽는다.

실제 PostgreSQL 대기·55P03은 ``tests/integration/test_feature_load_fence_reopen.py``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from kortravelmap.client import AsyncKorTravelMapClient
from kortravelmap.infra.feature_repo import (
    FEATURE_CURATION_WRITE_WAIT_INFO_KEY,
    FeatureLoadResult,
    arm_feature_curation_write_wait,
    lock_feature_curation_write,
)
from kortravelmap.infra.lock_wait import (
    ARMED_LOCK_WAIT_EXPIRED_INFO_KEY,
    armed_lock_wait_expired,
)
from kortravelmap.settings import KorTravelMapSettings


class _Orig(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def _db_error(sqlstate: str) -> DBAPIError:
    return DBAPIError("SELECT 1", {}, _Orig(sqlstate))


class _Result:
    def __init__(self, rows: list[tuple[str, str]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[str, str]]:
        return self._rows


class _LockSession:
    """``pg_settings``·``set_config``에 답하고 fence 문장에서 주어진 오류를 던진다."""

    def __init__(self, lock_error: BaseException | None) -> None:
        self.info: dict[str, Any] = {}
        self._lock_error = lock_error

    async def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        sql = str(statement)
        if "pg_settings" in sql:
            return _Result(
                [
                    ("lock_timeout", "30000"),
                    ("statement_timeout", "600000"),
                    ("client_connection_check_interval", "0"),
                ]
            )
        if "feature-curation-write" in sql and self._lock_error is not None:
            raise self._lock_error
        return _Result([])


# ── 표식 ────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_armed_fence_wait_that_times_out_is_marked() -> None:
    session = _LockSession(_db_error("55P03"))
    arm_feature_curation_write_wait(session, 900_000)  # type: ignore[arg-type]
    with pytest.raises(DBAPIError):
        await lock_feature_curation_write(session)  # type: ignore[arg-type]
    assert armed_lock_wait_expired(session)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_other_sqlstates_on_the_armed_wait_are_not_marked() -> None:
    session = _LockSession(_db_error("57014"))
    arm_feature_curation_write_wait(session, 900_000)  # type: ignore[arg-type]
    with pytest.raises(DBAPIError):
        await lock_feature_curation_write(session)  # type: ignore[arg-type]
    assert not armed_lock_wait_expired(session)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_an_unarmed_fence_timeout_is_not_marked() -> None:
    """무장 없는 writer(API 단건·정리 job)의 55P03은 다시 열기 대상이 아니다."""
    session = _LockSession(_db_error("55P03"))
    with pytest.raises(DBAPIError):
        await lock_feature_curation_write(session)  # type: ignore[arg-type]
    assert not armed_lock_wait_expired(session)  # type: ignore[arg-type]


# ── client의 다시 열기 ───────────────────────────────────────────────────────


class _ClientSession:
    def __init__(self) -> None:
        self.info: dict[str, Any] = {}

    async def __aenter__(self) -> _ClientSession:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield


class _Clock:
    """``monotonic``·``asyncio.sleep``을 함께 움직이는 가짜 시계."""

    def __init__(self) -> None:
        self.now = 1_000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr("kortravelmap.client.monotonic", fake.monotonic)
    monkeypatch.setattr(asyncio, "sleep", fake.sleep)
    # jitter를 1배로 고정해 backoff가 결정적이게 한다.
    monkeypatch.setattr("kortravelmap.client.random.uniform", lambda _lo, hi: hi)
    return fake


def _client(*, wait_seconds: int = 900, total_seconds: int = 3_600) -> AsyncKorTravelMapClient:
    settings = KorTravelMapSettings(
        feature_load_curation_lock_wait_seconds=wait_seconds,
        feature_load_curation_lock_wait_total_seconds=total_seconds,
    )
    instance = AsyncKorTravelMapClient(object(), settings=settings)  # type: ignore[arg-type]
    instance._session_factory = _ClientSession  # type: ignore[assignment]  # noqa: SLF001
    return instance


class _FenceQueue:
    """처음 ``blocked``번은 무장 대기가 55P03으로 끝난 것처럼, 그 뒤는 성공한다."""

    def __init__(self, clock: _Clock, *, blocked: int, sqlstate: str = "55P03") -> None:
        self._clock = clock
        self._blocked = blocked
        self._sqlstate = sqlstate
        self.armed_waits: list[int] = []
        self.attempts = 0

    async def __call__(self, session: Any) -> str:
        self.attempts += 1
        wait_ms = session.info.get(FEATURE_CURATION_WRITE_WAIT_INFO_KEY)
        self.armed_waits.append(wait_ms)
        if self.attempts <= self._blocked:
            # 실제 무장 대기처럼 상한만큼 시간이 흐르고, 표식을 남긴 뒤 55P03.
            self._clock.now += wait_ms / 1000
            if self._sqlstate == "55P03":
                session.info[ARMED_LOCK_WAIT_EXPIRED_INFO_KEY] = True
            raise _db_error(self._sqlstate)
        return "written"


@pytest.mark.asyncio
async def test_a_timed_out_fence_wait_reopens_the_write_within_the_budget(clock: _Clock) -> None:
    client = _client(wait_seconds=900, total_seconds=3_600)
    write = _FenceQueue(clock, blocked=2)
    assert await client._run_feature_load_write(write) == "written"  # noqa: SLF001
    assert write.attempts == 3
    # 첫 두 시도는 단건 대기 상한 그대로, 그 사이 backoff는 5초·10초.
    assert write.armed_waits[:2] == [900_000, 900_000]
    assert clock.sleeps == [5.0, 10.0]
    # 셋째 대기는 남은 예산(3600 − 900 − 5 − 900 − 10 = 1785초)과 단건 상한 중 작은 쪽이다.
    assert write.armed_waits[2] == 900_000


@pytest.mark.asyncio
async def test_the_last_wait_is_cut_to_the_remaining_budget(clock: _Clock) -> None:
    client = _client(wait_seconds=900, total_seconds=1_200)
    write = _FenceQueue(clock, blocked=1)
    assert await client._run_feature_load_write(write) == "written"  # noqa: SLF001
    # 1200 − 900 − 5(backoff) = 295초.
    assert write.armed_waits == [900_000, 295_000]


@pytest.mark.asyncio
async def test_the_budget_runs_out_and_the_timeout_surfaces(clock: _Clock) -> None:
    client = _client(wait_seconds=900, total_seconds=2_000)
    write = _FenceQueue(clock, blocked=99)
    with pytest.raises(DBAPIError):
        await client._run_feature_load_write(write)  # noqa: SLF001
    # 900 → (5) → 900 → (10): 남은 185초 → 셋째 대기 185초 → 예산 끝.
    assert write.armed_waits == [900_000, 900_000, 185_000]
    assert clock.now - 1_000.0 <= 2_000.0


@pytest.mark.asyncio
async def test_a_budget_below_one_wait_keeps_the_old_single_attempt(clock: _Clock) -> None:
    client = _client(wait_seconds=900, total_seconds=0)
    write = _FenceQueue(clock, blocked=1)
    with pytest.raises(DBAPIError):
        await client._run_feature_load_write(write)  # noqa: SLF001
    assert write.attempts == 1
    assert clock.sleeps == []


@pytest.mark.asyncio
async def test_other_errors_are_not_reopened(clock: _Clock) -> None:
    """표식 없는 실패(행 잠금 55P03·statement 취소·제약 위반)는 한 번이다."""
    client = _client()
    write = _FenceQueue(clock, blocked=1, sqlstate="57014")
    with pytest.raises(DBAPIError):
        await client._run_feature_load_write(write)  # noqa: SLF001
    assert write.attempts == 1


@pytest.mark.asyncio
async def test_a_transaction_bound_client_is_not_reopened(clock: _Clock) -> None:
    """큐 경로: rollback이 executor transaction까지 되감으므로 다시 열 수 없다."""
    client = _client()
    client._transaction_bound = True  # noqa: SLF001
    write = _FenceQueue(clock, blocked=1)
    with pytest.raises(DBAPIError):
        await client._run_feature_load_write(write)  # noqa: SLF001
    assert write.attempts == 1


@pytest.mark.asyncio
async def test_a_disabled_wait_is_never_armed_nor_reopened(clock: _Clock) -> None:
    client = _client(wait_seconds=0)
    write = _FenceQueue(clock, blocked=0)
    assert await client._run_feature_load_write(write) == "written"  # noqa: SLF001
    # 0은 무장하지 않는다(pop_armed_lock_wait가 None) — 표식도 설 수 없다.
    assert write.armed_waits == [0]


@pytest.mark.asyncio
async def test_streaming_snapshot_reopen_replays_the_spool_without_pulling_the_stream_again(
    clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client()
    pulls = 0
    fence_attempts = 0
    loaded: list[list[str]] = []

    async def _stream() -> AsyncIterator[Sequence[Any]]:
        nonlocal pulls
        for batch in (["a", "b"], ["c"]):
            pulls += 1
            yield batch

    async def _fake_fence(session: Any) -> None:
        nonlocal fence_attempts
        fence_attempts += 1
        session.info.pop(FEATURE_CURATION_WRITE_WAIT_INFO_KEY, None)
        if fence_attempts == 1:
            session.info[ARMED_LOCK_WAIT_EXPIRED_INFO_KEY] = True
            raise _db_error("55P03")

    async def _fake_load_bundles(session: Any, bundles: Any, *, geo: Any = None) -> Any:
        loaded.append(list(bundles))
        return FeatureLoadResult()

    monkeypatch.setattr("kortravelmap.client.lock_feature_curation_write", _fake_fence)
    monkeypatch.setattr("kortravelmap.client.load_bundles", _fake_load_bundles)
    await client.load_feature_bundle_batches(_stream())  # type: ignore[arg-type]
    assert pulls == 2  # 받기는 한 번
    assert fence_attempts == 2  # 쓰기는 두 번 열렸다
    assert loaded == [["a", "b"], ["c"]]  # 실패한 시도는 쓰기 전에 끝났고, 둘째가 spool 전체를 썼다


@pytest.mark.asyncio
async def test_a_remaining_budget_below_the_engine_timeout_is_not_reopened(clock: _Clock) -> None:
    """무장은 늘리기만 한다 — 엔진 상한(30초)보다 짧은 마지막 대기는 예산을 넘기므로 열지 않는다."""
    client = _client(wait_seconds=900, total_seconds=920)
    write = _FenceQueue(clock, blocked=1)
    with pytest.raises(DBAPIError):
        await client._run_feature_load_write(write)  # noqa: SLF001
    # 920 − 900 − 5(backoff) = 15초 < 30초 바닥.
    assert write.attempts == 1


class _RunLog:
    def __init__(self) -> None:
        self.lines: list[tuple[str, str]] = []

    def info(self, msg: str) -> None:
        self.lines.append(("info", msg))

    def warning(self, msg: str) -> None:
        self.lines.append(("warning", msg))


@pytest.mark.asyncio
async def test_a_run_deadline_clamps_the_budget_and_the_wait(clock: _Clock) -> None:
    """run 상한 − 꼬리 앞에서 fence 줄을 끝낸다 — run monitor의 강제 FAILURE가 아니라 55P03."""
    from kortravelmap.client import FeatureLoadRunScope, feature_load_run_scope

    client = _client(wait_seconds=900, total_seconds=3_600)
    write = _FenceQueue(clock, blocked=99)
    run_log = _RunLog()
    with (
        feature_load_run_scope(FeatureLoadRunScope(deadline=clock.now + 1_000, log=run_log)),
        pytest.raises(DBAPIError),
    ):
        await client._run_feature_load_write(write)  # noqa: SLF001
    # 900 → (5) → 남은 95초 → 둘째 대기 95초 → 예산 끝(1000초).
    assert write.armed_waits == [900_000, 95_000]
    assert clock.now - 1_000.0 <= 1_000.0
    levels = [level for level, _ in run_log.lines]
    assert levels == ["warning", "warning"]  # 다시 열기 1번 + 예산 소진 1번이 run 로그에도 간다
    assert "2번 시도" in run_log.lines[-1][1]


@pytest.mark.asyncio
async def test_a_passed_run_deadline_still_runs_once_with_the_engine_timeout(clock: _Clock) -> None:
    from kortravelmap.client import FeatureLoadRunScope, feature_load_run_scope

    client = _client()
    write = _FenceQueue(clock, blocked=0)
    with feature_load_run_scope(FeatureLoadRunScope(deadline=clock.now - 10)):
        assert await client._run_feature_load_write(write) == "written"  # noqa: SLF001
    assert write.armed_waits == [0]  # 무장하지 않는다 — 엔진 상한 그대로


@pytest.mark.asyncio
async def test_a_successful_reopen_reports_its_attempts_to_the_run_log(clock: _Clock) -> None:
    from kortravelmap.client import FeatureLoadRunScope, feature_load_run_scope

    client = _client()
    write = _FenceQueue(clock, blocked=1)
    run_log = _RunLog()
    with feature_load_run_scope(FeatureLoadRunScope(log=run_log)):
        await client._run_feature_load_write(write)  # noqa: SLF001
    assert [level for level, _ in run_log.lines] == ["warning", "info"]
    assert "2번째 시도" in run_log.lines[-1][1]
    assert "다시 연 횟수 1" in run_log.lines[-1][1]
