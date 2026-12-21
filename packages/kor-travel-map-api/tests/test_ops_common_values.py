"""작업 표시 상태와 로그 계약의 앱별 경계를 고정한다."""

import pytest
from kortravelcommon.ops.models import LogLevel, TimelineKind

from kortravelmap.api import ops_parity
from kortravelmap.api.routers import ops_logs


@pytest.mark.parametrize(
    "status",
    ["QUEUED", "NOT_STARTED", "STARTING", "STARTED", "CANCELING", "SUCCESS", "FAILURE", "CANCELED"],
)
def test_work_item_preserves_status(status: str) -> None:
    run = ops_parity._run("run", status)
    assert run is not None
    assert run.model_dump() == {"run_id": "run", "status": status}


@pytest.mark.parametrize("status", ["MANAGED", "NEW", "started", "", None])
def test_work_item_unknown_status_preserves_id(status: str | None) -> None:
    run = ops_parity._run("run", status)
    assert run is not None
    assert run.run_id == "run"
    assert run.status is None
    assert ops_parity._run(None, status) is None


def test_timeline_requires_level_and_keeps_log_source_order() -> None:
    assert ops_logs.TimelineItem.model_fields["level"].annotation == LogLevel
    assert ops_logs.TimelineItem.model_fields["level"].is_required()
    assert ops_logs.TimelineItem.model_fields["kind"].annotation == TimelineKind
    props = ops_logs.OpsLogItem.model_json_schema()["properties"]
    assert props["source"]["enum"] == ["system", "request", "audit", "run"]
