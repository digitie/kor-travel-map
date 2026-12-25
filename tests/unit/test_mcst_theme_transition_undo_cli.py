"""``ktmctl mcst-theme-transition-undo`` — commit 단위와 멈춤."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any, cast

import pytest

from kortravelmap.cli import mcst_theme_plan as module
from kortravelmap.cli.main import build_parser
from kortravelmap.infra.mcst_theme_transition_undo_repo import (
    UndoBatchResult,
    UndoOutcome,
    UndoStatus,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


class _Session:
    log: list[str] = []

    def __init__(self, _engine: object) -> None: ...

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_exc: object) -> None: ...

    async def commit(self) -> None:
        self.log.append("commit")

    async def rollback(self) -> None:
        self.log.append("rollback")


async def _run(
    monkeypatch: pytest.MonkeyPatch, statuses: dict[str, UndoStatus], **options: Any
) -> tuple[dict[str, Any], list[str]]:
    _Session.log = []

    async def login(_engine: object) -> None: ...

    async def batches(_session: object, *, plan_sha256: str) -> list[str]:
        return list(statuses)

    async def undo(_session: object, *, batch_id: str, feature_ids: object) -> UndoBatchResult:
        _Session.log.append(batch_id)
        return UndoBatchResult(batch_id, (UndoOutcome("f", "attach", statuses[batch_id]),))

    monkeypatch.setattr(module, "AsyncSession", _Session)
    monkeypatch.setattr(module, "_require_transition_login", login)
    monkeypatch.setattr(module, "list_transition_batches", batches)
    monkeypatch.setattr(module, "undo_transition_batch", undo)
    summary = await module.run_mcst_theme_transition_undo(
        cast("AsyncEngine", object()), plan_sha256="a" * 64, **options
    )
    return summary, _Session.log


async def test_execute_commits_each_batch_and_stops_at_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    summary, log = await _run(
        monkeypatch, {"b3": "done", "b2": "error", "b1": "done"}, execute=True
    )
    assert log == ["rollback", "b3", "commit", "b2", "rollback", "rollback"]
    assert (summary["batches_run"], len(summary["errors"])) == (1, 1)


async def test_rehearsal_keeps_one_transaction_and_never_commits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    summary, log = await _run(
        monkeypatch, {"b3": "done", "b2": "changed", "b1": "done"}, execute=False, last_batches=2
    )
    assert log == ["rollback", "b3", "b2", "rollback"]
    assert (summary["mode"], summary["skipped_items"]) == ("rehearsal", 1)


async def test_unknown_plan_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="batch가 없다"):
        await _run(monkeypatch, {}, execute=True)


def test_parser_defaults_to_rehearsal() -> None:
    args = build_parser().parse_args(["mcst-theme-transition-undo", "a" * 64])
    assert (args.execute, args.last_batches, args.feature_id) == (False, None, None)


async def test_pair_file_carries_its_own_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    class _ReadSession(_Session):
        def begin(self) -> _ReadSession:
            return self

        async def execute(self, statement: object) -> None:
            assert "READ ONLY" in str(statement)

    async def pairs(_session: object, *, plan_sha256: str) -> tuple[tuple[str, str], ...]:
        return (("a", "m"), ("b", "m"))

    monkeypatch.setattr(module, "AsyncSession", _ReadSession)
    monkeypatch.setattr(module, "list_transition_pairs", pairs)
    document = await module.run_mcst_theme_transition_pairs(
        cast("AsyncEngine", object()), plan_sha256="a" * 64
    )
    assert document["format"] == "kor-travel-map.feature-merge-pairs.v1"
    assert document["pair_count"] == 2
    assert document["pairs_sha256"] == hashlib.sha256(b"a\tm\nb\tm\n").hexdigest()
    assert document["pairs"][1] == {"old_feature_uuid": "b", "new_feature_uuid": "m"}
