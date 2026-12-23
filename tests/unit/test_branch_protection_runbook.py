"""branch protection runbook 회귀 테스트."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_branch_protection_runbook_requires_only_the_gate() -> None:
    runbook = (ROOT / "docs" / "runbooks" / "branch-protection.md").read_text(encoding="utf-8")
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))

    assert "Require a pull request before merging" in runbook
    assert "Do not allow force pushes" in runbook
    assert "필수 검사는 `gate` 하나다" in runbook
    assert "- [ ] required checks: `gate` 하나." in runbook
    # 문서가 정한 이름을 실제로 내는 job이 있고, 다른 job을 모두 모은다.
    gate = workflow["jobs"]["gate"]
    assert gate.get("name", "gate") == "gate"
    assert set(gate["needs"]) == set(workflow["jobs"]) - {"gate"}
    # 예전 이름을 내는 job은 필수 검사를 옮긴 뒤에 지운다.
    if "required-names" in workflow["jobs"]:
        assert "`required-names`" in runbook
