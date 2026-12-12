"""``infra.ops_log_repo`` DB 무관 단위 시험 — 저장 전 가림·``log.tail`` 동반·입력 검증·SQL 조립.

실제 SQL은 ``tests/integration/test_ops_telemetry_records.py``가 PostGIS에서 잰다.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from kortravelmap.infra import ops_log_repo as repo


class _Result:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = rows or []

    def all(self) -> list[Any]:
        return self._rows


class _Session:
    def __init__(self, results: list[list[Any]] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._results = list(results or [])

    async def execute(self, statement: object, params: dict[str, Any] | None = None) -> _Result:
        self.calls.append((str(statement), dict(params or {})))
        return _Result(self._results.pop(0) if self._results else [])


@pytest.mark.unit
async def test_record_ops_log_redacts_before_persist_and_emits_log_tail() -> None:
    session = _Session()
    log_id = await repo.record_ops_log(
        session,  # type: ignore[arg-type]
        level="ERROR",
        logger="kortravelmap.feature_operation",
        event="feature_operation.invariant_conflict",
        message="call failed https://up.example/x?serviceKey=SECRET123 Bearer eyJabc.def.ghi",
        detail={"api_key": "k", "nested": {"password": "p", "ok": 1}, "dagster_run_id": "r1"},
        request_id="0190f1c2-7c1a-7d3e-9a4b-2f1c0e5d8a77",
    )
    assert log_id.startswith("l_")
    assert len(log_id) == 34
    (insert_sql, row), (emit_sql, emit) = session.calls
    assert "INSERT INTO ops.ops_log" in insert_sql
    assert "SECRET123" not in row["message"]
    assert "eyJabc" not in row["message"]
    detail = json.loads(row["detail"])
    assert detail["api_key"] == "[REDACTED]"
    assert detail["nested"] == {"password": "[REDACTED]", "ok": 1}
    assert detail["dagster_run_id"] == "r1"
    assert row["level"] == "ERROR"
    assert row["request_id"] == "0190f1c2-7c1a-7d3e-9a4b-2f1c0e5d8a77"
    # 같은 transaction에서 원장 log.tail — 가린 message만 싣는다(설계 §6.2·§10).
    assert "ops.emit_event('log.tail'" in emit_sql
    data = json.loads(emit["data"])
    assert emit["key"] == log_id
    assert data["log_id"] == log_id
    assert data["source"] == "system"
    assert data["message"] == row["message"]
    assert "detail" not in data


@pytest.mark.unit
async def test_record_ops_log_reads_correlation_from_common_contextvars() -> None:
    from kortravelcommon.ops.context import bind_call_context

    session = _Session()
    with bind_call_context(request_id="req-ctx", run_id="run-ctx"):
        await repo.record_ops_log(
            session,  # type: ignore[arg-type]
            level="INFO",
            logger="kortravelmap.pipeline_cancellation",
            event="pipeline.cancellation.finished",
            message="done",
        )
    row = session.calls[0][1]
    assert row["request_id"] == "req-ctx"
    assert row["run_id"] == "run-ctx"


@pytest.mark.unit
async def test_record_ops_log_cuts_message_to_2kib_on_a_character_boundary() -> None:
    session = _Session()
    await repo.record_ops_log(
        session,  # type: ignore[arg-type]
        level="WARNING",
        logger="kortravelmap.x",
        event="x.y",
        message="가" * 2000,
    )
    message = session.calls[0][1]["message"]
    assert len(message.encode("utf-8")) <= 2048
    assert set(message) == {"가"}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("field", "value"),
    [("level", "error"), ("event", "Bad Event"), ("logger", "bad logger name")],
)
async def test_record_ops_log_rejects_bad_shapes(field: str, value: str) -> None:
    kwargs: dict[str, Any] = {
        "level": "ERROR",
        "logger": "kortravelmap.x",
        "event": "x.y",
        "message": "m",
    }
    kwargs[field] = value
    with pytest.raises(ValueError, match=field):
        await repo.record_ops_log(_Session(), **kwargs)  # type: ignore[arg-type]


@pytest.mark.unit
def test_levels_and_like_escaping() -> None:
    assert repo.levels_at_or_above(None) is None
    assert repo.levels_at_or_above("WARNING") == ["WARNING", "ERROR", "CRITICAL"]
    assert repo._like("50%_off\\x") == "%50\\%\\_off\\\\x%"  # noqa: SLF001
    assert repo._like("") is None  # noqa: SLF001


class _Row:
    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)


@pytest.mark.unit
async def test_list_ops_logs_binds_request_id_and_q_over_event_and_logger() -> None:
    at = datetime(2026, 12, 12, tzinfo=UTC)
    row = _Row(
        log_id="l_1",
        level="ERROR",
        at=at,
        logger="kortravelmap.x",
        event="x.y",
        message="m",
        request_id="rid",
        run_id=None,
        actor=None,
        detail={},
    )
    session = _Session([[row, row]])
    rows, has_more = await repo.list_ops_logs(
        session,  # type: ignore[arg-type]
        source="system",
        q="fetch_failed",
        request_id="rid",
        after=(at, "l_9"),
        page_size=1,
    )
    sql, params = session.calls[0]
    assert params["request_id"] == "rid"
    assert params["q_like"] == "%fetch\\_failed%"
    assert "event ILIKE" in sql
    assert "logger ILIKE" in sql
    assert "message ILIKE" in sql
    assert params["after_at"] == at
    assert params["after_key"] == "l_9"
    assert params["limit"] == 2
    assert has_more is True
    assert len(rows) == 1
    assert rows[0].source == "system"


@pytest.mark.unit
async def test_request_and_audit_sources_ignore_run_filter_by_returning_nothing() -> None:
    session = _Session([[], []])
    await repo.list_ops_logs(session, source="request", run_id="r")  # type: ignore[arg-type]
    await repo.list_ops_logs(session, source="audit", run_id="r")  # type: ignore[arg-type]
    for sql, params in session.calls:
        assert "CAST(:run_id AS text) IS NULL" in sql
        assert params["run_id"] == "r"
