"""Sprint 5 CI workflow 구조 회귀 테스트."""

from __future__ import annotations

import re
import tomllib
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
    # 버전 반복은 없다 — 모든 단계가 조건 없이 돈다. required check 이름은 `unit-gate`가 낸다.
    assert unit["name"] == "pytest unit run (main · dagster)"
    assert "strategy" not in unit
    assert all("if" not in step for step in unit["steps"])
    unit_steps = _steps_by_name(unit)
    node_setup = unit_steps["Set up Node 26.15.1"]
    assert node_setup["uses"] == "actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce"
    assert node_setup["with"] == {
        "node-version": "26.15.1",
        "cache": "npm",
        "cache-dependency-path": "package-lock.json",
    }
    assert unit_steps["Install Next env parser for unit tests"]["run"] == (
        "npx --yes npm@12.2.3 ci --workspaces=false --omit=dev "
        "--ignore-scripts --no-audit --no-fund"
    )
    main_test = unit_steps["Run unit + lint tests"]["run"]
    assert "pytest tests/unit tests/lint -q" in main_test
    assert "--cov=src/kortravelmap" in main_test
    assert "--cov-report=xml" in main_test
    assert "--cov-fail-under=0" in main_test

    assert "Run kor-travel-map-api unit tests" not in unit_steps
    api_test = _steps_by_name(jobs["api"])["Run kor-travel-map-api unit tests"]
    assert api_test["env"]["COVERAGE_FILE"] == ".coverage.api"
    assert "pytest packages/kor-travel-map-api/tests/ -q" in api_test["run"]
    assert "--cov=packages/kor-travel-map-api/src/kortravelmap/api" in api_test["run"]
    dagster_test = unit_steps["Run kor-travel-map-dagster unit tests"]
    assert dagster_test["env"]["COVERAGE_FILE"] == ".coverage.dagster"
    assert (
        "--cov=packages/kor-travel-map-dagster/src/kortravelmap/dagster"
        in dagster_test["run"]
    )
    assert "--cov-fail-under=80" in dagster_test["run"]
    # 세 suite 모두 파일 단위로 4 vCPU에 나눈다(2026-12-17). api 시험은 시험마다 app을 새로
    # 조립해 단일 프로세스로 20분을 넘겼다. 파일 단위라 한 파일 안의 순서·module fixture는 같다.
    for test_run in (main_test, api_test["run"], dagster_test["run"]):
        assert "-n auto --dist loadfile" in test_run

    preserve = unit_steps["Preserve unit coverage data"]
    assert preserve["run"] == "mv .coverage coverage-unit"
    upload = unit_steps["Upload unit coverage data"]
    assert upload["with"]["name"] == "coverage-unit-data"
    assert upload["with"]["path"] == "coverage-unit"

    # 통합 시험 실행 job은 unit을 기다리지 않는다 — 범위 판정(`changes`)만 기다린다.
    changes = jobs["changes"]
    assert changes["outputs"]["integration"] == "${{ steps.scope.outputs.integration }}"
    assert _steps_by_name(changes)["통합 시험 범위 판정"]["run"] == (
        "python scripts/ci_integration_scope.py scope"
    )
    integration = jobs["integration"]
    assert integration["name"] == (
        "pytest integration run (PostGIS, ${{ matrix.lane }}, ${{ matrix.shard }}/2)"
    )
    assert integration["needs"] == "changes"
    assert integration["if"] == "needs.changes.outputs.integration == 'true'"
    # lane은 공용 instance digest다(ADR-118). digest의 정본은 `_postgis_image.py`다 —
    # 워크플로가 그 값과 갈리면 CI가 prod major·collation이 아닌 이미지를 시험한다.
    assert integration["strategy"]["fail-fast"] is False
    # lane이 하나일 때만 include가 두 조각 모두에 붙는다. 늘리면 lane × shard를 모두 적어야 한다.
    shards = _shard_count(integration)
    assert integration["strategy"]["matrix"]["include"] == _POSTGIS_LANES
    assert len(_POSTGIS_LANES) == 1
    integration_plan = _steps_by_name(integration)["이 조각의 시험 고르기"]["run"]
    # 파일들이 DB 하나를 이어서 쓴다. 순서를 섞으면 앞 파일이 남긴 행이 다른 시험을 깨뜨린다.
    assert "--suite tests/integration --keep-order " in integration_plan
    assert f"--shard ${{{{ matrix.shard }}}} --shards {shards}" in integration_plan
    assert integration["env"] == {POSTGIS_IMAGE_ENV: "${{ matrix.image }}"}
    integration_steps = _steps_by_name(integration)
    integration_test = integration_steps[
        "Run integration tests (testcontainers PostGIS via Docker)"
    ]["run"]
    assert "pytest tests/integration -q" in integration_test
    assert "--cov=src/kortravelmap" in integration_test
    # 임계는 이 run의 몫(integration만)이 아니라 합산에서 판정한다 — pytest-cov가 pyproject
    # `fail_under`를 integration 몫에 걸지 않게 0으로 끈다.
    assert "--cov-fail-under=0" in integration_test
    assert "--cov-append" not in integration_test
    # 멈춘 시험 하나가 6시간 job 취소까지 흔적 없이 runner를 잡지 않게 — 시험 단위 상한(이름과
    # stack을 찍는 thread 방식)과 job 상한을 함께 둔다(2026-11-21).
    assert "--timeout=600 --timeout-method=thread" in integration_test
    assert 0 < int(integration["timeout-minutes"]) <= 120
    assert integration_steps["Preserve integration coverage data"]["run"] == (
        'mv .coverage "$RUNNER_TEMP/shard-record/coverage-integration"'
    )
    integration_upload = integration_steps["Upload integration shard record"]
    assert integration_upload["with"]["name"] == (
        "shard-integration-${{ matrix.lane }}-${{ matrix.shard }}"
    )
    assert integration_upload["with"]["path"] == "${{ runner.temp }}/shard-record"

    # required check `pytest integration (PostGIS, pg18)`은 판정 job이 낸다. 실행이 통과했거나
    # 범위 판정이 건너뛰라고 했을 때만 통과하고, 실행했다면 unit + integration coverage를
    # 합산해 pyproject `fail_under`를 판정한다.
    gate = jobs["integration-gate"]
    assert gate["name"] == "pytest integration (PostGIS, ${{ matrix.lane }})"
    assert gate["needs"] == ["changes", "unit", "integration"]
    assert gate["if"] == "${{ !cancelled() }}"
    assert [lane["lane"] for lane in gate["strategy"]["matrix"]["include"]] == [
        lane["lane"] for lane in _POSTGIS_LANES
    ]
    gate_steps = _steps_by_name(gate)
    assert gate_steps["Integration run verdict"]["run"] == (
        "python scripts/ci_integration_scope.py verdict "
        '"${{ needs.integration.result }}" "${{ needs.changes.outputs.integration }}"'
    )
    assert "if" not in gate_steps["Integration run verdict"]
    downloads = [
        step["with"].get("name") or step["with"]["pattern"]
        for step in gate["steps"]
        if str(step.get("uses", "")).startswith("actions/download-artifact")
    ]
    assert downloads == [upload["with"]["name"], "shard-integration-${{ matrix.lane }}-*"]
    # 실행했다면 조각의 합 확인을 건너뛸 수 없다.
    union = gate_steps["통합 시험 조각의 합이 전체와 같은지"]
    assert union["if"] == "needs.integration.result == 'success'"
    assert f"verify --records .shards --shards {shards} " in union["run"]
    combine = gate_steps["Combine unit + integration coverage (fail_under)"]
    assert combine["if"] == "needs.integration.result == 'success'"
    assert combine["run"].splitlines() == [
        "python -m coverage combine coverage-unit \\",
        *(
            f"  .shards/shard-integration-${{{{ matrix.lane }}}}-{shard}/coverage-integration"
            + (" \\" if shard < shards else "")
            for shard in range(1, shards + 1)
        ),
        "python -m coverage report --show-missing",
        "python -m coverage xml",
    ]
    assert "fail-under" not in combine["run"]
    combined_upload = gate_steps["Upload combined coverage XML"]
    assert "!cancelled()" in combined_upload["if"]
    # upload-artifact@v4는 같은 이름의 두 번째 업로드를 거부한다 — leg마다 이름이 다르다.
    assert combined_upload["with"]["name"] == "coverage-xml-${{ matrix.lane }}"
    assert combined_upload["with"]["path"] == "coverage.xml"
    assert combined_upload["with"]["if-no-files-found"] == "ignore"
    # 필수 lane은 측정 artifact를 요구하지 않는다. 관측값 파일이 없다고 job을 실패시키면
    # 측정 harness가 required CI로 돌아온다(scoped write 기준선이 그랬다).
    uploads = [
        step
        for job in (integration, gate)
        for step in job["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-artifact")
    ]
    assert len(uploads) == 3
    assert all(step["with"].get("if-no-files-found") != "error" for step in uploads)

    fixture = jobs["fixture-replay"]
    assert fixture["name"] == "pytest fixture replay"
    fixture_run = _steps_by_name(fixture)["Run fixture replay tests"]["run"]
    assert "[ -d tests/fixtures ]" in fixture_run
    assert "pytest tests/fixtures -q --no-cov" in fixture_run


_COMMON_REPOSITORY = "digitie/kor-travel-common"


def _shard_count(job: dict[str, Any]) -> int:
    shards = job["strategy"]["matrix"]["shard"]
    assert shards == list(range(1, len(shards) + 1))
    return len(shards)


@pytest.mark.unit
def test_api_tests_are_split_without_losing_tests_or_the_coverage_gate() -> None:
    """API 시험을 나눠도 같은 설치에서 같은 시험을 모두 돌고, 70% 판정은 합산에서 한다."""

    jobs = yaml.safe_load(_read(".github/workflows/ci.yml"))["jobs"]
    api, unit, gate = jobs["api"], jobs["unit"], jobs["unit-gate"]
    shards = _shard_count(api)
    assert api["strategy"]["fail-fast"] is False
    # 조각 job은 무엇도 기다리지 않고, 조건도 없다.
    assert not {"needs", "if"} & set(api)
    assert all("if" not in step for step in api["steps"])

    # 설치가 unit과 갈리면 importorskip 시험이 조용히 빠진다. node는 unit 전용이다.
    def installs(job: dict[str, Any], before: str) -> list[dict[str, Any]]:
        steps = job["steps"]
        stop = [step.get("name") for step in steps].index(before)
        node_only = {"Set up Node 26.15.1", "Install Next env parser for unit tests"}
        return [step for step in steps[:stop] if step.get("name") not in node_only]

    assert installs(api, "common 시험 조각 도구") == installs(unit, "Run unit + lint tests")

    api_steps = _steps_by_name(api)
    plan = api_steps["이 조각의 시험 고르기"]["run"]
    assert "--suite packages/kor-travel-map-api/tests " in plan
    assert f"--shard ${{{{ matrix.shard }}}} --shards {shards}" in plan
    assert api_steps["Upload API shard record"]["with"]["name"] == "shard-api-${{ matrix.shard }}"

    # required check `pytest (Python 3.12)`은 판정 job이 낸다. unit이나 api가 실패·취소·건너뜀이면
    # 첫 단계가 막고, 조각의 합과 coverage는 그다음에 본다.
    assert gate["name"] == "pytest (Python 3.12)"
    assert gate["needs"] == ["unit", "api"]
    assert gate["if"] == "${{ !cancelled() }}"
    assert all("if" not in step for step in gate["steps"])
    gate_steps = _steps_by_name(gate)
    verdict = gate_steps["unit · api 결과 판정"]
    assert verdict["uses"].startswith(f"{_COMMON_REPOSITORY}/.github/actions/gate@")
    assert verdict["with"] == {"needs": "${{ toJSON(needs) }}"}
    verify = gate_steps["API 조각의 합이 전체와 같은지"]["run"]
    assert f"verify --records .shards --shards {shards} " in verify
    combine = gate_steps["Combine API coverage (fail_under 70)"]
    assert combine["env"] == api_steps["Run kor-travel-map-api unit tests"]["env"]
    for shard in range(1, shards + 1):
        assert f".shards/shard-api-{shard}/coverage-api" in combine["run"]
    assert "python -m coverage report --fail-under=70" in combine["run"]
    # 로컬은 나누지 않고 전체를 같은 임계로 돈다.
    local = _read("scripts/verify-all-gates.sh")
    assert re.search(r"pytest packages/kor-travel-map-api/tests/ .*--cov-fail-under=70", local)


@pytest.mark.unit
def test_shard_tools_and_gate_use_one_pinned_common_commit() -> None:
    """조각을 정하는 판과 합을 확인하는 판이 다르면 확인이 의미를 잃는다."""

    refs: set[str] = set()
    for job in yaml.safe_load(_read(".github/workflows/ci.yml"))["jobs"].values():
        for step in job.get("steps", []):
            if step.get("with", {}).get("repository") == _COMMON_REPOSITORY:
                refs.add(step["with"]["ref"])
            if str(step.get("uses", "")).startswith(f"{_COMMON_REPOSITORY}/"):
                refs.add(step["uses"].rsplit("@", 1)[1])
    assert len(refs) == 1
    assert re.fullmatch(r"[0-9a-f]{40}", refs.pop())


#: CI·정적 검사·운영 이미지가 함께 쓰는 Python. 올릴 때 이 값과 아래가 읽는 파일을 같이 바꾼다.
_PYTHON = "3.12"


@pytest.mark.unit
def test_every_workflow_and_static_check_uses_the_production_python() -> None:
    """시험·정적 검사가 운영 이미지와 다른 Python에서 돌지 않는다."""

    seen: list[str] = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_id, job in workflow.get("jobs", {}).items():
            for step in job.get("steps", []):
                if str(step.get("uses", "")).startswith("actions/setup-python@"):
                    where = f"{path.name}:{job_id}"
                    seen.append(where)
                    assert step["with"]["python-version"] == _PYTHON, where
    assert set(seen) >= {
        "ci.yml:unit",
        "ci.yml:integration",
        "lint.yml:lint",
        "openapi.yml:openapi-drift",
    }

    for manifest in (
        "pyproject.toml",
        "packages/kor-travel-map-api/pyproject.toml",
        "packages/kor-travel-map-dagster/pyproject.toml",
    ):
        config = tomllib.loads(_read(manifest))
        assert config["project"]["requires-python"] == f">={_PYTHON}", manifest
        assert config["tool"]["ruff"]["target-version"] == f"py{_PYTHON.replace('.', '')}", manifest
        assert config["tool"]["mypy"]["python_version"] == _PYTHON, manifest

    for dockerfile in ("docker/api.Dockerfile", "docker/dagster.Dockerfile"):
        versions = re.findall(r"^FROM python:(\d+\.\d+)[-@.]", _read(dockerfile), re.MULTILINE)
        assert versions, dockerfile
        assert set(versions) == {_PYTHON}, dockerfile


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
            matrix = dict(job.get("strategy", {}).get("matrix", {}))
            # 나눠 돌면 조각의 합을 판정 job이 확인한다(ci.yml). 수동 workflow는 나누지 않는다.
            if where == "ci.yml:integration":
                matrix.pop("shard")
            assert matrix == {"include": _POSTGIS_LANES}, where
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
        "pytest (Python 3.12)",
        "pytest integration (PostGIS, pg18)",
        "pytest fixture replay",
        "openapi-drift",
        "type-check + next build (Node 20)",
        "admin mocked e2e",
    ]:
        assert check_name in runbook

    assert "path filter를 제거" in runbook


#: CI unit job에서 provider 라이브러리 핀을 설치하는 단계. replay golden(datagokr·visitkorea)과
#: 실제 provider client로 도는 시험(mcst·seoulgokr)이 이 단계에 기댄다.
_PROVIDER_INSTALL_STEP = (
    "Install pinned provider libraries (replay golden · provider client tests)"
)


@pytest.mark.unit
@pytest.mark.parametrize("dist", ["python-datagokr-api", "python-krmount-api"])
def test_travel_content_providers_installed_before_unit_tests(dist: str) -> None:
    """T-GR-08 replay golden은 provider 실모델이 있어야 돈다 — CI dagster job이 pyproject와 **같은
    핀**으로 설치한다(핀을 올리고 CI를 잊으면 golden이 옛 모델로 돈다)."""
    pin = re.compile(rf"{dist} @ git\+https://github\.com/digitie/{dist}\.git@[0-9a-f]{{40}}")
    name = "Install pinned travel content providers"
    pyproject = pin.findall(_read("pyproject.toml"))
    workflow = yaml.safe_load(_read(".github/workflows/ci.yml"))
    by_name = _steps_by_name(workflow["jobs"]["unit"])
    steps = list(by_name)
    assert len(pyproject) == 1
    assert pin.findall(by_name[name]["run"]) == pyproject
    assert steps.index(name) < steps.index("Run unit + lint tests")
    assert steps.index(name) < steps.index("Run kor-travel-map-dagster unit tests")
    if dist == "python-krmount-api":
        integration = _steps_by_name(workflow["jobs"]["integration"])
        install = "Install pinned mountain provider"
        assert pin.findall(integration[install]["run"]) == pyproject
        assert list(integration).index(install) < list(integration).index(
            "Run integration tests (testcontainers PostGIS via Docker)"
        )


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
    "dist",
    [
        "python-khoa-api",
        "python-krforest-api",
        "python-krheritage-api",
        "python-mois-api",
    ],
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
    assert set(triggers) == {"workflow_call", "workflow_dispatch"}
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


@pytest.mark.unit
def test_blocking_workflows_cancel_superseded_pr_runs_but_never_main_pushes() -> None:
    """runner 대기열의 큰 몫은 같은 PR의 대체된 run이었다(2026-12-17).

    PR run은 같은 PR의 새 push가 취소하고, push(main·integration) run은 취소하지 않는다 —
    머지마다 main 판정이 남아야 한다. PR 번호(없으면 ref)로 묶는다. PR에서 도는 workflow는
    ci.yml 하나다. 불리는 workflow에 group을 두면 부른 쪽과 겹쳐 서로 취소할 수 있다.
    """

    groups: set[str] = set()
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        triggers = workflow.get(True) or workflow.get("on") or {}
        if "pull_request" not in triggers:
            assert "push" not in triggers, path.name
            assert "concurrency" not in workflow, path.name
            continue
        concurrency = workflow.get("concurrency")
        assert isinstance(concurrency, dict), path.name
        assert concurrency["cancel-in-progress"] == (
            "${{ github.event_name == 'pull_request' }}"
        ), path.name
        group = concurrency["group"]
        assert "${{ github.event.pull_request.number || github.ref }}" in group, path.name
        groups.add(group)
    assert len(groups) == 1


@pytest.mark.unit
def test_one_gate_waits_for_every_job_and_hides_no_skip() -> None:
    """필수 검사 `gate`가 모든 job을 기다리고, 건너뜀은 범위 판정이 정한 둘만 인정한다."""

    jobs = yaml.safe_load(_read(".github/workflows/ci.yml"))["jobs"]
    gate = jobs["gate"]
    assert not {"name", "strategy"} & set(gate)
    assert set(gate["needs"]) == set(jobs) - {"gate"}
    assert gate["if"] == "${{ !cancelled() }}"
    [step] = gate["steps"]
    assert step["with"]["needs"] == "${{ toJSON(needs) }}"
    skippable = dict(line.split(": ") for line in step["with"]["skippable"].splitlines())
    assert skippable == {"integration": "integration", "mocked-e2e": "e2e"}
    # 실행 조건이 있는 job은 그 둘과, 늘 결과를 내는 판정 job뿐이다.
    conditional = {name for name, job in jobs.items() if "if" in job}
    assert conditional == {
        *skippable,
        "unit-gate",
        "integration-gate",
        "required-names",
        "gate",
    }
    for name, output in skippable.items():
        assert jobs[name]["if"] == f"needs.changes.outputs.{output} == 'true'"

    # PR에서 도는 workflow는 모두 ci.yml이 부른다. 불린 workflow의 조건은 gate에 보이지 않는다.
    called = {job["uses"].rsplit("/", 1)[1] for job in jobs.values() if "uses" in job}
    others = {path.name for path in (ROOT / ".github/workflows").glob("*.yml")}
    assert called == others - {"ci.yml", "postgis-only.yml"}
    for name in called:
        for job_id, job in yaml.safe_load(_read(f".github/workflows/{name}"))["jobs"].items():
            assert "if" not in job, f"{name}:{job_id}"


@pytest.mark.unit
def test_old_required_check_names_report_the_same_verdict_until_the_switch() -> None:
    """저장소 설정이 `gate`로 바뀔 때까지 옛 필수 검사 이름이 사라지면 모든 PR이 막힌다."""

    jobs = yaml.safe_load(_read(".github/workflows/ci.yml"))["jobs"]
    bridge = jobs["required-names"]
    assert bridge["if"] == "${{ !cancelled() }}"
    entries = {row["check"]: row for row in bridge["strategy"]["matrix"]["include"]}
    lane = _POSTGIS_LANES[0]["lane"]
    names = {
        *entries,
        jobs["unit-gate"]["name"],
        jobs["integration-gate"]["name"].replace("${{ matrix.lane }}", lane),
        jobs["fixture-replay"]["name"],
    }
    assert names == {
        "lint",
        "pytest (Python 3.12)",
        "pytest integration (PostGIS, pg18)",
        "pytest fixture replay",
        "openapi-drift",
        "type-check + next build (Node 20)",
        "admin mocked e2e",
    }
    for row in entries.values():
        assert row["job"] in bridge["needs"]
        # 건너뜀을 인정하는 이름은 mocked e2e뿐이다.
        assert row.get("skippable") == ("mocked-e2e: e2e" if row["job"] == "mocked-e2e" else None)


@pytest.mark.unit
def test_push_runs_only_on_main() -> None:
    """다른 branch의 push가 낸 `gate`는 PR에서만 도는 검사 없이 필수 검사를 통과시킨다."""

    for path in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        triggers = workflow.get(True) or workflow.get("on") or {}
        if "push" in triggers:
            assert triggers["push"] == {"branches": ["main"]}, path.name
