"""475가 얼린 common 원장·저장 DDL이 고정한 common 생성기 출력과 같은지 본다.

migration은 실행 시점의 common 판을 import하지 않는다 — 판올림이 같은 revision의 효과를
바꾸면 새 DB와 운영 DB가 갈라진다. 그래서 생성 결과를 사이드카로 얼리고, 이 시험이 지금
설치된(=pyproject가 고정한) common 생성기와 바이트 비교한다. common 핀을 올려 DDL이 바뀌면
이 시험이 빨개진다 — 그때는 사이드카를 고치지 말고 바뀐 부분을 옮기는 **새 forward
migration**을 쓴다(common이 주는 ``store_patch_sql`` 같은 멱등 패치를 그 migration에 얼린다).

예외는 한 번뿐이었다: 475가 어떤 영속 DB에도 적용되기 전(CI·testcontainers만) common py
0.1.0.dev10으로 핀을 올리면서 사이드카를 dev10 생성기 출력으로 다시 얼렸다(475 docstring
"사이드카 판" 절). 475가 배포된 뒤에는 이 예외를 다시 쓰지 않는다.

common py 1.7.0(운영자 확정)이 그 첫 판올림이다. 475 사이드카는 그대로(sha256 고정) 두고
480이 ``store_patch_sql``을 얼렸다. 아래 시험은 "475 + 480 = 지금 고정한 common 저장 모양"을 본다.
"""

from __future__ import annotations

import hashlib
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

_VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
_MIGRATION = _VERSIONS / "475_ops_event_ledger.py"
_PATCH_MIGRATION = _VERSIONS / "480_ops_action_resolution.py"
#: 475 사이드카는 배포됐으므로 다시 얼리지 않는다 — 바뀌면 새 forward migration을 쓴다.
_FROZEN_475_SHA256 = "29717d055021566b740ed3b5ff6a1c0261ce55bf6fc2ac8224af68e3774f28f6"


def _load(path: Path = _MIGRATION) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"_rev_{path.stem}", path)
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


def test_frozen_475_sidecar_is_unchanged() -> None:
    raw = _MIGRATION.with_name("_475_common_ledger_ddl.sql").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == _FROZEN_475_SHA256


def test_480_sidecar_matches_pinned_common_store_patch() -> None:
    """480은 고정한 common(py 1.7.0)의 ``store_patch_sql``을 475와 같은 설정으로 얼렸다."""
    cfg = _config(_load())
    assert _load(_PATCH_MIGRATION).common_store_patch_statements() == tuple(store_patch_sql(cfg))


def test_475_plus_480_reach_the_pinned_common_store_shape() -> None:
    """지금 common 생성기가 새로 만들 모양 중 475에 없는 문장은 480 패치가 맞춘다.

    원장 DDL은 475 그대로다. 저장 DDL에서 바뀐 문장은 (1) 480에 같은 문장으로 있거나
    (2) ``ops_action`` CREATE TABLE(새 열은 480의 ``ADD COLUMN IF NOT EXISTS``, 새 CHECK는 480의
    ``ADD CONSTRAINT``)이거나 (3) 대상별 색인(480의 ``CREATE INDEX IF NOT EXISTS``)이다.
    실제 PG에서 head 뒤 ``store_patch_sql``이 catalog를 바꾸지 않는지는 통합 시험이 본다.
    """
    module = _load()
    cfg = _config(module)
    frozen = set(module.common_ledger_statements())
    patch = _load(_PATCH_MIGRATION).common_store_patch_statements()
    assert set(ledger_upgrade_sql(cfg)) <= frozen
    added = [
        statement
        for statement in store_upgrade_sql(cfg)
        if statement not in frozen and statement not in patch
    ]
    create_action = next(s for s in added if s.startswith("CREATE TABLE ops.ops_action ("))
    index = next(s for s in added if s.startswith("CREATE INDEX ops_action_target_idx "))
    assert set(added) == {create_action, index}
    assert index.replace("CREATE INDEX ", "CREATE INDEX IF NOT EXISTS ", 1) in patch
    old_create = next(s for s in frozen if s.startswith("CREATE TABLE ops.ops_action ("))
    columns = re.findall(r"^\s+([a-z_]+)\s+\S", create_action, re.MULTILINE)
    for column in columns:
        in_old = re.search(rf"^\s+{column}\s", old_create, re.MULTILINE)
        added_by_patch = any(
            s.startswith(f"ALTER TABLE ops.ops_action ADD COLUMN IF NOT EXISTS {column} ")
            for s in patch
        )
        assert in_old or added_by_patch, column


def test_acl_reconciler_regrants_every_frozen_runtime_ops_action_column() -> None:
    """ACL 조정기는 runtime 표 권한을 전부 거둔 뒤 다시 준다.

    열 목록이 최신 열 권한(480 패치)과 같아야 한다.

    빠지면 api-entrypoint 조정 뒤 runtime이 그 열을 못 고친다(dev10 ``resolve_unknown``의
    ``resolved_*``).
    """
    grants = [
        match.group(1)
        for statement in _load(_PATCH_MIGRATION).common_store_patch_statements()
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
