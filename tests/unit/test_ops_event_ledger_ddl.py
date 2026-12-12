"""475가 얼린 common 원장·저장 DDL이 고정한 common 생성기 출력과 같은지 본다.

migration은 실행 시점의 common 판을 import하지 않는다 — 판올림이 같은 revision의 효과를 바꾸면
새 DB와 운영 DB가 갈라진다. 그래서 생성 결과를 사이드카로 얼리고, 이 시험이 지금 설치된(=pyproject가
고정한) common 생성기와 바이트 비교한다. common 핀을 올려 DDL이 바뀌면 이 시험이 빨개진다 — 그때는
사이드카를 고치지 말고 바뀐 부분을 옮기는 **새 forward migration**을 쓴다.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
from kortravelcommon.ops.events import LedgerConfig, ledger_upgrade_sql
from kortravelcommon.ops.store import store_upgrade_sql

pytestmark = pytest.mark.unit

_MIGRATION = (
    Path(__file__).resolve().parents[2] / "alembic" / "versions" / "475_ops_event_ledger.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_rev475_ops_event_ledger", _MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _config(module: ModuleType) -> LedgerConfig:
    return LedgerConfig(
        namespace_key=module.LEDGER_NAMESPACE_KEY,
        schema="ops",
        runtime_roles=module.LEDGER_RUNTIME_ROLES,
        maintenance_roles=module.LEDGER_MAINTENANCE_ROLES,
    )


def test_frozen_ledger_ddl_matches_pinned_common_generator() -> None:
    module = _load()
    cfg = _config(module)
    expected = tuple(ledger_upgrade_sql(cfg) + store_upgrade_sql(cfg))
    assert module.common_ledger_statements() == expected


def test_ledger_roles_do_not_overlap_and_namespace_is_map_unique() -> None:
    module = _load()
    assert not set(module.LEDGER_RUNTIME_ROLES) & set(module.LEDGER_MAINTENANCE_ROLES)
    # ASCII "KTML". Map의 다른 두 정수 advisory 키(1369104691, 115)와 겹치지 않는다.
    assert module.LEDGER_NAMESPACE_KEY == int.from_bytes(b"KTML", "big")
    assert module.LEDGER_NAMESPACE_KEY != 1369104691


def test_ledger_sequence_is_cache_one() -> None:
    """반드시 CACHE 1 — 더 크면 seq 순서가 commit 순서와 어긋난다(설계 §5.7)."""
    module = _load()
    sequences = [s for s in module.common_ledger_statements() if "CREATE SEQUENCE" in s]
    assert sequences == [
        "CREATE SEQUENCE ops.ops_event_seq AS bigint MINVALUE 1 START 1 CACHE 1 NO CYCLE"
    ]


def test_every_retired_458_topic_has_a_ledger_event_trigger() -> None:
    module = _load()
    topics = {topic for topic, *_ in module.TOPIC_SOURCE_TRIGGERS}
    assert topics == {"provider_sync", "dataset_projection", "dagster_schedules"}
    assert len(module.TOPIC_SOURCE_TRIGGERS) == 7
