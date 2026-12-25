"""pre-commit hook 설정 회귀 테스트."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_pre_commit_config_registers_sprint5_hooks() -> None:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = config["repos"][0]["hooks"]
    hook_ids = {hook["id"] for hook in hooks}

    assert "kor-travel-map-journal-required" in hook_ids
    assert "kor-travel-map-ruff-format-check" in hook_ids
    assert "kor-travel-map-mypy-strict" in hook_ids
    assert "kor-travel-map-lint-imports" in hook_ids

    journal_hook = next(hook for hook in hooks if hook["id"] == "kor-travel-map-journal-required")
    assert journal_hook["always_run"] is True
    assert journal_hook["pass_filenames"] is False
    # 판정 로직은 common tools/check_journal_update.py가 소유한다(시험도 common에 있다).
    assert journal_hook["entry"] == (
        "python ../kor-travel-common/tools/check_journal_update.py --staged"
    )

    redaction_hook = next(
        hook for hook in hooks if hook["id"] == "kor-travel-map-prod-redaction"
    )
    # CI policy job(kor-travel-common.policy.toml)과 같은 정책 파일·scope를 staged blob에 건다.
    assert redaction_hook["entry"].startswith(
        "python ../kor-travel-common/tools/check_prod_redaction.py "
    )
    for argument in ("--patterns .prod-redaction-patterns", "--scope docs", "--staged"):
        assert argument in redaction_hook["entry"]
    assert redaction_hook["pass_filenames"] is False


@pytest.mark.unit
def test_pre_commit_runner_uses_required_static_gates() -> None:
    runner = (ROOT / "scripts" / "run-precommit-check.sh").read_text(encoding="utf-8")

    assert "ruff format --check" in runner
    assert "mypy --strict -p kortravelmap" in runner
    assert "mypy --strict -p kortravelmap.dagster" in runner
    assert "lint_imports_command" in runner
