"""운영 콘솔 명명 operation(``KtOps*``)이 설치된 Dagster 스키마에서 유효한지, common 브리지가 읽는
field를 확장 문서가 빠짐없이 고르는지 본다(``test_writer_drain_graphql_schema``와 같은 이유 — 손으로
만든 응답 시험으로는 스키마 어긋남이 보이지 않는다).

``KtOpsLaunchIdempotentRun``은 kor-travel-common 확장 webserver의 mutation이라 표준 스키마에 없다 —
그래서 표준 스키마 검증에서 빼고, 확장이 없을 때의 호환 경로(``KtOpsRunsByTag`` +
``KtOpsLaunchRun``)는 검증한다.
"""

from __future__ import annotations

from typing import Any

import dagster_graphql.schema as dagster_graphql_schema
import graphql
import pytest
from kortravelcommon.ops.dagster_bridge import OPERATIONS as COMMON_OPERATIONS

from kortravelmap.api.ops_dagster import MAP_OPERATIONS

pytestmark = pytest.mark.unit

_EXTENSION_ONLY = frozenset({"KtOpsLaunchIdempotentRun"})


@pytest.fixture(scope="module")
def dagster_schema() -> Any:
    return dagster_graphql_schema.create_schema().graphql_schema


@pytest.mark.parametrize("name", sorted(set(MAP_OPERATIONS) - _EXTENSION_ONLY))
def test_operation_validates_against_dagster_schema(dagster_schema: Any, name: str) -> None:
    document = graphql.parse(MAP_OPERATIONS[name])
    operations = [d for d in document.definitions if isinstance(d, graphql.OperationDefinitionNode)]
    assert [op.name.value for op in operations if op.name] == [name]
    errors = graphql.validate(dagster_schema, document)
    assert [error.message for error in errors] == []


def _field_paths(document: str) -> set[str]:
    """선택된 field 경로 집합(inline fragment는 타입 조건을 지운다)."""
    paths: set[str] = set()

    def walk(selection_set: graphql.SelectionSetNode | None, prefix: str) -> None:
        if selection_set is None:
            return
        for selection in selection_set.selections:
            if isinstance(selection, graphql.FieldNode):
                path = f"{prefix}.{selection.name.value}" if prefix else selection.name.value
                paths.add(path)
                walk(selection.selection_set, path)
            elif isinstance(selection, graphql.InlineFragmentNode):
                walk(selection.selection_set, prefix)

    (operation,) = graphql.parse(document).definitions
    assert isinstance(operation, graphql.OperationDefinitionNode)
    walk(operation.selection_set, "")
    return paths


@pytest.mark.parametrize("name", sorted(COMMON_OPERATIONS))
def test_extended_bridge_documents_keep_every_common_field(name: str) -> None:
    """common 브리지가 읽는 field를 Map 확장 문서가 모두 고른다(같은 operation 이름·변수)."""
    if name == "KtOpsTerminalRun":
        # 공용 실패 저장소를 켠 경우에만 쓰는 별도 조회다. Map은 자체 종료 콜백을 쓴다.
        assert name not in MAP_OPERATIONS
        return
    assert _field_paths(COMMON_OPERATIONS[name]) <= _field_paths(MAP_OPERATIONS[name])
    common_vars = graphql.parse(COMMON_OPERATIONS[name]).definitions[0]
    map_vars = graphql.parse(MAP_OPERATIONS[name]).definitions[0]
    assert isinstance(common_vars, graphql.OperationDefinitionNode)
    assert isinstance(map_vars, graphql.OperationDefinitionNode)
    assert [graphql.print_ast(v) for v in common_vars.variable_definitions] == [
        graphql.print_ast(v) for v in map_vars.variable_definitions
    ]
