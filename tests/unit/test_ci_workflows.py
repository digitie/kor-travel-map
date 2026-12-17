"""Sprint 5 CI workflow 구조 회귀 테스트."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.integration._postgis_image import (
    POSTGIS_IMAGE_ENV,
    SHARED_GLIBC_POSTGIS_IMAGE,
)

ROOT = Path(__file__).resolve().parents[2]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _steps_by_name(job: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        step["name"]: step
        for step in job["steps"]
        if isinstance(step, dict) and "name" in step
    }


@pytest.mark.unit
def test_ci_workflow_splits_unit_integration_and_fixture_replay_jobs() -> None:
    workflow = yaml.safe_load(_read(".github/workflows/ci.yml"))
    jobs = workflow["jobs"]

    unit = jobs["unit"]
    assert unit["name"] == "pytest (Python ${{ matrix.python-version }})"
    assert unit["strategy"]["matrix"]["python-version"] == ["3.11", "3.12", "3.13"]
    unit_steps = _steps_by_name(unit)
    node_setup = unit_steps["Set up Node 26.13.1"]
    assert node_setup["uses"] == "actions/setup-node@v4"
    assert node_setup["with"] == {
        "node-version": "26.13.1",
        "cache": "npm",
        "cache-dependency-path": "package-lock.json",
    }
    assert unit_steps["Install Next env parser for unit tests"]["run"] == (
        "npx --yes npm@12.0.1 ci --workspaces=false --omit=dev "
        "--ignore-scripts --no-audit --no-fund"
    )
    main_test = unit_steps["Run unit + lint tests"]["run"]
    assert "pytest tests/unit tests/lint -q" in main_test
    assert "--cov=src/kortravelmap" in main_test
    assert "--cov-report=xml" in main_test
    assert "--cov-fail-under=0" in main_test

    api_test = unit_steps["Run kor-travel-map-api unit tests"]
    assert api_test["env"]["COVERAGE_FILE"] == ".coverage.api"
    assert "--cov=packages/kor-travel-map-api/src/kortravelmap/api" in api_test["run"]
    assert "--cov-fail-under=70" in api_test["run"]
    dagster_test = unit_steps["Run kor-travel-map-dagster unit tests"]
    assert dagster_test["env"]["COVERAGE_FILE"] == ".coverage.dagster"
    assert (
        "--cov=packages/kor-travel-map-dagster/src/kortravelmap/dagster"
        in dagster_test["run"]
    )
    assert "--cov-fail-under=80" in dagster_test["run"]

    preserve = unit_steps["Preserve unit coverage data (latest Python only)"]
    assert preserve["if"] == "matrix.python-version == '3.13'"
    assert preserve["run"] == "mv .coverage coverage-unit"
    upload = unit_steps["Upload unit coverage data (latest Python only)"]
    assert upload["if"] == "matrix.python-version == '3.13'"
    assert upload["with"]["name"] == "coverage-unit-data"
    assert upload["with"]["path"] == "coverage-unit"

    integration = jobs["integration"]
    assert integration["name"] == "pytest integration (PostGIS, ${{ matrix.lane }})"
    assert integration["needs"] == "unit"
    # lane은 공용 instance digest다(ADR-118). digest의 정본은 `_postgis_image.py`다 —
    # 워크플로가 그 값과 갈리면 CI가 prod major·collation이 아닌 이미지를 시험한다.
    assert integration["strategy"]["fail-fast"] is False
    assert integration["strategy"]["matrix"] == {"include": _POSTGIS_LANES}
    assert integration["env"] == {POSTGIS_IMAGE_ENV: "${{ matrix.image }}"}
    integration_steps = _steps_by_name(integration)
    download = integration_steps["Download unit coverage data"]
    assert download["with"]["name"] == upload["with"]["name"]
    assert integration_steps["Restore unit coverage data"]["run"] == (
        "mv coverage-unit .coverage"
    )
    integration_test = integration_steps[
        "Run integration tests (testcontainers PostGIS via Docker)"
    ]["run"]
    assert "pytest tests/integration -q" in integration_test
    assert "--cov=src/kortravelmap" in integration_test
    assert "--cov-append" in integration_test
    assert "--cov-report=xml" in integration_test
    assert "--cov-fail-under=0" not in integration_test
    # 멈춘 시험 하나가 6시간 job 취소까지 흔적 없이 runner를 잡지 않게 — 시험 단위 상한(이름과
    # stack을 찍는 thread 방식)과 job 상한을 함께 둔다(2026-11-21).
    assert "--timeout=600 --timeout-method=thread" in integration_test
    assert 0 < int(integration["timeout-minutes"]) <= 120
    combined_upload = integration_steps["Upload combined coverage XML"]
    assert "!cancelled()" in combined_upload["if"]
    # upload-artifact@v4는 같은 이름의 두 번째 업로드를 거부한다 — leg마다 이름이 다르다.
    assert combined_upload["with"]["name"] == "coverage-xml-${{ matrix.lane }}"
    assert combined_upload["with"]["path"] == "coverage.xml"
    assert combined_upload["with"]["if-no-files-found"] == "ignore"
    # 필수 lane은 측정 artifact를 요구하지 않는다. 관측값 파일이 없다고 job을 실패시키면
    # 측정 harness가 required CI로 돌아온다(scoped write 기준선이 그랬다).
    uploads = [
        step
        for step in integration["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-artifact")
    ]
    assert uploads
    assert all(step["with"].get("if-no-files-found") != "error" for step in uploads)

    fixture = jobs["fixture-replay"]
    assert fixture["name"] == "pytest fixture replay"
    fixture_run = _steps_by_name(fixture)["Run fixture replay tests"]["run"]
    assert "[ -d tests/fixtures ]" in fixture_run
    assert "pytest tests/fixtures -q --no-cov" in fixture_run


#: 통합 suite의 lane(ADR-118). 값의 정본은 `tests/integration/_postgis_image.py`다.
_POSTGIS_LANES = [
    {"lane": "pg18", "image": SHARED_GLIBC_POSTGIS_IMAGE},
]
_INTEGRATION_PYTEST = re.compile(r"\bpytest\b[^\n]*\btests/integration\b")


@pytest.mark.unit
def test_every_workflow_that_runs_integration_covers_every_lane() -> None:
    """`pytest tests/integration`을 도는 **모든** workflow job이 같은 lane을 돈다.

    한 곳만 matrix를 가지면 다른 곳(수동 재확인 workflow 등)은 기본값이나 옛 이미지에서
    돌며 초록이 된다 — prod major가 잡는 catalog·collation·head 오라클·bootstrap 결함을
    보지 못한다.
    """

    seen: list[str] = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_id, job in workflow.get("jobs", {}).items():
            runs = [
                str(step.get("run", ""))
                for step in job.get("steps", [])
                if isinstance(step, dict)
            ]
            if not any(_INTEGRATION_PYTEST.search(run) for run in runs):
                continue
            where = f"{path.name}:{job_id}"
            seen.append(where)
            assert job.get("strategy", {}).get("matrix") == {"include": _POSTGIS_LANES}, where
            assert job.get("strategy", {}).get("fail-fast") is False, where
            assert job.get("env", {}).get(POSTGIS_IMAGE_ENV) == "${{ matrix.image }}", where
    # 검사가 무엇을 봤는지의 하한 — 탐지가 비면 이 검사는 아무것도 증명하지 못한다.
    assert set(seen) >= {"ci.yml:integration", "postgis-only.yml:integration"}


@pytest.mark.unit
def test_openapi_and_frontend_workflows_create_checks_for_every_pr() -> None:
    openapi = _read(".github/workflows/openapi.yml")
    frontend = _read(".github/workflows/frontend.yml")

    assert "paths:" not in openapi
    assert "paths:" not in frontend
    assert "openapi-drift:" in openapi
    assert "name: type-check + next build (Node 20)" in frontend


@pytest.mark.unit
def test_branch_protection_runbook_tracks_t203_required_checks() -> None:
    runbook = _read("docs/runbooks/branch-protection.md")

    for check_name in [
        "lint",
        "pytest (Python 3.11)",
        "pytest (Python 3.12)",
        "pytest (Python 3.13)",
        "pytest integration (PostGIS, pg18)",
        "pytest fixture replay",
        "openapi-drift",
        "type-check + next build (Node 20)",
    ]:
        assert check_name in runbook

    assert "path filter를 제거" in runbook


#: CI unit job에서 provider 라이브러리 핀을 설치하는 단계. replay golden(datagokr·visitkorea)과
#: 실제 provider client로 도는 시험(mcst·seoulgokr)이 이 단계에 기댄다.
_PROVIDER_INSTALL_STEP = (
    "Install pinned provider libraries (replay golden · provider client tests)"
)


@pytest.mark.unit
def test_dagster_job_installs_the_pinned_datagokr_for_the_replay_golden() -> None:
    """T-GR-08 replay golden은 provider 실모델이 있어야 돈다 — CI dagster job이 pyproject와 **같은
    핀**으로 설치한다(핀을 올리고 CI를 잊으면 golden이 옛 모델로 돈다)."""
    pin = re.compile(
        r"python-datagokr-api @ git\+https://github\.com/digitie/python-datagokr-api\.git@[0-9a-f]{40}"
    )
    name = _PROVIDER_INSTALL_STEP
    pyproject = pin.findall(_read("pyproject.toml"))
    workflow = yaml.safe_load(_read(".github/workflows/ci.yml"))
    by_name = _steps_by_name(workflow["jobs"]["unit"])
    steps = list(by_name)
    assert len(pyproject) == 1
    assert pin.findall(by_name[name]["run"]) == pyproject
    assert steps.index("Run unit + lint tests") < steps.index(name)
    assert steps.index(name) < steps.index("Run kor-travel-map-dagster unit tests")


@pytest.mark.unit
def test_dagster_job_installs_the_pinned_visitkorea_for_the_replay_golden() -> None:
    """TourAPI 관광지 replay golden(#1459)도 실모델 ``TourItem``으로 돈다.

    CI dagster job이 설치하는 핀이 pyproject와 같아야 한다."""
    pin = re.compile(
        r"python-visitkorea-api @ git\+https://github\.com/digitie/python-visitkorea-api\.git@[0-9a-f]{40}"
    )
    name = _PROVIDER_INSTALL_STEP
    pyproject = pin.findall(_read("pyproject.toml"))
    workflow = yaml.safe_load(_read(".github/workflows/ci.yml"))
    by_name = _steps_by_name(workflow["jobs"]["unit"])
    assert len(pyproject) == 1
    assert pin.findall(by_name[name]["run"]) == pyproject


@pytest.mark.unit
def test_dagster_job_installs_the_pinned_seoulgokr_for_the_bookstore_fetcher() -> None:
    """서울 책방 fetcher 테스트는 실제 ``seoulgokr`` client를 MockTransport로 돈다.

    설치가 빠지면 그 테스트는 ``importorskip``으로 조용히 건너뛴다 — 그래서 CI가 pyproject와
    **같은 핀**을 dagster 테스트 전에 설치하는지 여기서 고정한다."""
    pin = re.compile(
        r"seoulgokr @ git\+https://github\.com/digitie/python-seoulgokr-api\.git@[0-9a-f]{40}"
    )
    name = _PROVIDER_INSTALL_STEP
    pyproject = pin.findall(_read("pyproject.toml"))
    workflow = yaml.safe_load(_read(".github/workflows/ci.yml"))
    by_name = _steps_by_name(workflow["jobs"]["unit"])
    steps = list(by_name)
    assert len(pyproject) == 1
    assert pin.findall(by_name[name]["run"]) == pyproject
    assert steps.index(name) < steps.index("Run kor-travel-map-dagster unit tests")


@pytest.mark.unit
def test_lint_job_refuses_provider_pins_not_merged_upstream() -> None:
    """PR head SHA 핀이 머지되지 않게 lint job이 머지 여부를 확인한다."""

    workflow = yaml.safe_load(_read(".github/workflows/lint.yml"))
    runs = [step.get("run", "") for step in workflow["jobs"]["lint"]["steps"]]
    assert any("python scripts/check_provider_pins_merged.py" in run for run in runs)


@pytest.mark.unit
@pytest.mark.parametrize(
    "dist", ["python-khoa-api", "python-krforest-api", "python-krheritage-api", "python-mois-api"]
)
def test_dagster_job_installs_the_remaining_provider_pins(dist: str) -> None:
    """prod 이미지는 ``.[providers]`` 전부를 깐다 — CI dagster 시험도 같은 핀의 실제 lib으로 돌아야
    drift guard 같은 lib 행동 변화가 배포 전에 드러난다(핀을 올리고 CI를 잊으면 옛 lib으로 돈다)."""
    pin = re.compile(
        rf"{re.escape(dist)} @ git\+https://github\.com/digitie/{re.escape(dist)}\.git@[0-9a-f]{{40}}"
    )
    pyproject = pin.findall(_read("pyproject.toml"))
    workflow = yaml.safe_load(_read(".github/workflows/ci.yml"))
    by_name = _steps_by_name(workflow["jobs"]["unit"])
    steps = list(by_name)
    assert len(pyproject) == 1
    assert pin.findall(by_name[_PROVIDER_INSTALL_STEP]["run"]) == pyproject
    dagster_tests = steps.index("Run kor-travel-map-dagster unit tests")
    assert steps.index(_PROVIDER_INSTALL_STEP) < dagster_tests


#: common 재사용 workflow로 옮긴 저장소 도구(common `docs/runbooks/repo-tooling.md`).
#: job → (재사용 workflow, 설정 입력 이름, 설정 파일).
_COMMON_TOOLING_JOBS = {
    "fragments": ("fragments-check.yml", "config", "docs/fragments.toml"),
    "task-ledger": ("task-ledger-check.yml", "config", "docs/task-ledger.toml"),
    "alembic": ("alembic-check.yml", "config", "alembic-lint.toml"),
    "redaction": ("redaction-check.yml", "patterns-file", ".prod-redaction-patterns"),
}


@pytest.mark.unit
def test_repo_tooling_runs_through_pinned_common_workflows() -> None:
    """조각·원장·alembic·가림 검사가 같은 불변 common commit의 재사용 workflow로 돈다.

    `uses:@<SHA>`(workflow 정의)와 `common-ref`(검사기 도구)가 갈리면 한 job이 서로 다른 두 판의
    common을 섞어 쓴다. 설정 파일이 없으면 재사용 workflow가 실패하므로 존재도 함께 본다.
    """

    workflow = yaml.safe_load(_read(".github/workflows/common-repo-tooling.yml"))
    triggers = workflow.get("on") or workflow.get(True)
    assert {"push", "pull_request"} <= set(triggers)
    jobs = workflow["jobs"]
    assert set(jobs) == set(_COMMON_TOOLING_JOBS)
    shas: set[str] = set()
    for job_id, (reusable, key, config) in _COMMON_TOOLING_JOBS.items():
        job = jobs[job_id]
        match = re.fullmatch(
            rf"digitie/kor-travel-common/\.github/workflows/{re.escape(reusable)}@([0-9a-f]{{40}})",
            job["uses"],
        )
        assert match is not None, job_id
        assert job["with"]["common-ref"] == match.group(1), job_id
        assert job["with"][key] == config, job_id
        assert (ROOT / config).is_file(), config
        shas.add(match.group(1))
    assert len(shas) == 1, f"common-repo-tooling.yml이 서로 다른 common commit을 섞는다: {shas}"
    # 종전 도구는 docs/만 보았다 — 전체 트리 전환은 기존 위반을 정리한 별도 PR(repo-tooling.md §3).
    assert jobs["redaction"]["with"]["scope"] == "docs"
    assert jobs["alembic"]["with"]["require-path-literals"] is True


@pytest.mark.unit
def test_retired_local_repo_tools_are_not_called_from_workflows() -> None:
    """common으로 옮긴 Map 사본 스크립트를 workflow가 다시 부르지 않는다."""

    retired = (
        "assemble_fragments.py",
        "check_fragment_policy.py",
        "task_ledger_lint.py",
        "check_task_ledger_deletions.py",
        "archive_task_ledger_section.py",
        "check_journal_update.py",
        "check_prod_redaction.py",
    )
    for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        text = path.read_text(encoding="utf-8")
        for name in retired:
            assert f"python scripts/{name}" not in text, f"{path.name}: scripts/{name}"
            assert not (ROOT / "scripts" / name).exists(), name
