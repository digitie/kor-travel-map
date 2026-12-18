"""475가 얼린 common 원장·저장 DDL이 고정한 common 생성기 출력과 같은지 본다.

migration은 실행 시점의 common 판을 import하지 않는다 — 판올림이 같은 revision의 효과를
바꾸면 새 DB와 운영 DB가 갈라진다. 그래서 생성 결과를 사이드카로 얼리고, 이 시험이 지금
설치된(=pyproject가 고정한) common 생성기와 바이트 비교한다. common 핀을 올려 DDL이 바뀌면
이 시험이 빨개진다 — 그때는 사이드카를 고치지 말고 바뀐 부분을 옮기는 **새 forward
migration**을 쓴다(common이 주는 ``store_patch_sql`` 같은 멱등 패치를 그 migration에 얼린다).

예외는 한 번뿐이었다: 475가 어떤 영속 DB에도 적용되기 전(CI·testcontainers만) common py
0.1.0.dev10으로 핀을 올리면서 사이드카를 dev10 생성기 출력으로 다시 얼렸다(475 docstring
"사이드카 판" 절). 475가 배포된 뒤에는 이 예외를 다시 쓰지 않는다.

첫 forward patch는 480(parity 운영자 확정·대상 색인)이다 — 475 사이드카의 저장 표 부분은 그대로
두고 480 사이드카가 그 판의 ``store_patch_sql``을 얼린다.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest
from kortravelcommon.ops.events import LedgerConfig, ledger_upgrade_sql
from kortravelcommon.ops.store import store_patch_sql, store_upgrade_sql

from kortravelmap.infra.runtime_privileges import OPS_ACTION_RUNTIME_UPDATE_COLUMNS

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


_MIGRATION_480 = _MIGRATION.with_name("480_ops_action_resolution.py")

#: 475 사이드카의 저장 표 부분(dev10 ``store_upgrade_sql``)이 담고 있던 문장 수와 바이트 지문.
#: 배포된 뒤라 고치지 않는다 — 판올림의 변화는 480처럼 새 forward migration이 얼린다.
_FROZEN_475_STATEMENTS = 64


def _load_480() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_rev480_ops_action_resolution", _MIGRATION_480)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_frozen_ledger_ddl_matches_pinned_common_generator() -> None:
    """원장 부분은 지금 생성기와 같고, 저장 표 부분은 475 판 그대로 얼어 있다."""
    module = _load()
    cfg = _config(module)
    frozen = module.common_ledger_statements()
    ledger = tuple(ledger_upgrade_sql(cfg))
    assert len(frozen) == _FROZEN_475_STATEMENTS
    assert frozen[: len(ledger)] == ledger


def test_frozen_store_patch_matches_pinned_common_generator() -> None:
    """480이 얼린 ``store_patch_sql``이 고정한 common 생성기 출력과 같다."""
    module = _load_480()
    cfg = LedgerConfig(
        namespace_key=module.LEDGER_NAMESPACE_KEY,
        schema="ops",
        runtime_roles=module.LEDGER_RUNTIME_ROLES,
        maintenance_roles=module.LEDGER_MAINTENANCE_ROLES,
    )
    assert cfg == _config(_load())
    assert module.common_store_patch_statements() == tuple(store_patch_sql(cfg))


def test_475_plus_480_covers_the_current_store_upgrade() -> None:
    """새로 만드는 DB의 ``store_upgrade_sql``과 475+480이 같은 모양에 닿는다(문장 수준).

    지금 생성기의 저장 표 문장 중 475에 없는 것은 480 patch의 문장이거나, 475의
    ``CREATE TABLE ops.ops_action``(+ patch의 ADD COLUMN)으로 맞춰지는 표 정의뿐이다. 실제 PG18
    catalog 동등은 통합 시험이 본다.
    """
    module = _load()
    cfg = _config(module)
    frozen = set(module.common_ledger_statements())
    patch = set(_load_480().common_store_patch_statements())
    missing = [s for s in store_upgrade_sql(cfg) if s not in frozen and s not in patch]
    table = [s for s in missing if s.startswith("CREATE TABLE ops.ops_action (")]
    index = [s for s in missing if "ops_action_target_idx" in s]
    assert len(table) == 1
    assert len(index) == 1
    assert sorted(missing) == sorted(table + index)
    for column in ("resolution_actor", "resolution_reason"):
        assert column in table[0]
        assert any(f"ADD COLUMN IF NOT EXISTS {column} " in s for s in patch)
    assert index[0].replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1) in patch


def test_acl_reconciler_regrants_every_frozen_runtime_ops_action_column() -> None:
    """ACL 조정기는 runtime 표 권한을 전부 거둔 뒤 다시 준다 — 열 목록이 480(마지막 patch)과
    같아야 한다.

    빠지면 api-entrypoint 조정 뒤 runtime이 그 열을 못 고친다(운영자 확정 ``resolution_*``).
    """
    grants = [
        match.group(1)
        for statement in _load_480().common_store_patch_statements()
        if (
            match := re.fullmatch(
                r'GRANT UPDATE \(([a-z_, ]+)\) ON TABLE ops\.ops_action TO "ktm_feature_runtime"',
                statement,
            )
        )
    ]
    assert len(grants) == 1
    assert tuple(grants[0].split(", ")) == OPS_ACTION_RUNTIME_UPDATE_COLUMNS


def test_ledger_roles_do_not_overlap_and_namespace_is_map_unique() -> None:
    module = _load()
    assert not set(module.LEDGER_RUNTIME_ROLES) & set(module.LEDGER_MAINTENANCE_ROLES)
    # ASCII "KTML". Map의 다른 두 정수 advisory 키(1369104691, 115)와 겹치지 않는다.
    assert int.from_bytes(b"KTML", "big") == module.LEDGER_NAMESPACE_KEY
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
