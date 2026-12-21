"""FastAPI DB engine 연결 정책 테스트."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from kortravelmap.api import db as api_db


@pytest.mark.unit
def test_api_engine_disables_postgres_jit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """짧은 API OLTP query에만 JIT를 끄고 engine을 재사용한다."""
    captured: dict[str, object] = {}
    sentinel = object()

    def fake_make_async_engine(dsn: object, **kwargs: object) -> object:
        captured["dsn"] = dsn
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(
        api_db,
        "KorTravelMapSettings",
        lambda: SimpleNamespace(pg_dsn="postgresql://example.invalid/db"),
    )
    monkeypatch.setattr(api_db, "make_async_engine", fake_make_async_engine)
    monkeypatch.setattr(api_db, "_prometheus_metrics", None)
    # cursor 이벤트는 지표 flag와 무관하게 걸린다(T-READ-02) — 가짜 engine에는 걸 곳이 없다.
    monkeypatch.setattr(api_db, "_instrument_engine_if_needed", lambda _engine: None)
    api_db.reset_engine()
    try:
        first = api_db._get_engine()
        second = api_db._get_engine()
    finally:
        api_db.reset_engine()

    assert first is sentinel
    assert second is sentinel
    assert captured["server_settings"] == {"jit": "off"}
    assert captured["poolclass"] is api_db.TimedAsyncQueuePool


@pytest.mark.unit
def test_pool_status_reads_only_the_pair_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def read(name: str, value: str) -> str:
        calls.append(name)
        return value

    monkeypatch.setattr(api_db, "_engine", None)
    assert api_db.pool_status() is None
    pool = SimpleNamespace(checkedout=lambda: read("used", "3"))
    engine = SimpleNamespace(sync_engine=SimpleNamespace(pool=pool))
    monkeypatch.setattr(api_db, "_engine", engine)
    assert api_db.pool_status() is None
    assert calls == []
    pool.size = lambda: read("size", "10")
    pool.checkedin = lambda: read("idle", "2")
    pool.overflow = lambda: read("overflow", "-5")
    assert api_db.pool_status() == (3, -5)
    assert calls == ["used", "overflow"]
    pool.checkedout = lambda: -1
    assert api_db.pool_status() == (-1, -5)
    calls.clear()
    pool.checkedout = lambda: "bad"
    with pytest.raises(ValueError, match="invalid literal"):
        api_db.pool_status()
    assert calls == []


@pytest.mark.unit
@pytest.mark.parametrize("failed", ["used", "overflow"])
def test_pool_status_propagates_first_failure(monkeypatch: pytest.MonkeyPatch, failed: str) -> None:
    calls: list[str] = []
    failure = RuntimeError("pool")

    def read(name: str) -> int:
        calls.append(name)
        if name == failed:
            raise failure
        return 0

    pool = SimpleNamespace(checkedout=lambda: read("used"), overflow=lambda: read("overflow"))
    monkeypatch.setattr(api_db, "_engine", SimpleNamespace(sync_engine=SimpleNamespace(pool=pool)))
    with pytest.raises(RuntimeError, match="^pool$") as raised:
        api_db.pool_status()
    assert raised.value is failure
    assert calls == (["used"] if failed == "used" else ["used", "overflow"])
