"""Admin frontend 의존 보안 경계 회귀 테스트."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "packages" / "kor-travel-map-admin" / "frontend"


def _json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _named_data_variants(source: str) -> set[str]:
    return set(
        re.findall(
            r"\b(data-[a-z][a-z-]*)(?:/[A-Za-z0-9_-]+)?:",
            source,
        )
    )


def _assert_managed_artifact_overrides(
    root: dict[str, Any],
    frontend: dict[str, Any],
    lock: dict[str, Any],
    artifacts: dict[str, Any],
) -> dict[str, str]:
    """허용한 공통 산출물만 direct file/override/모든 lock copy와 일치해야 한다."""
    expected = {
        "source-map-js": "1.2.2",
        "next": root["overrides"]["next"],
        "@redocly/openapi-core": "1.34.22",
    }
    runtime = {"@next/env": frontend["dependencies"]["next"]}
    managed = {
        "lightningcss": "devDependencies",
        "@radix-ui/react-focus-scope": "dependencies",
    }
    for name, section in managed.items():
        if name not in artifacts:
            assert name != "lightningcss", "CSS 정본 누락"
            continue
        artifact = artifacts[name]
        filename = artifact["filename"]
        assert Path(filename).name == filename, "vendor filename 경계 위반"
        local = f"file:vendor/{filename}"
        workspace = FRONTEND.relative_to(ROOT).as_posix()
        root_spec = f"file:{workspace}/vendor/{filename}"
        assert root.get(section, {}).get(name) == root_spec, f"{name}: root direct file 불일치"
        assert frontend.get(section, {}).get(name) == local, f"{name}: frontend direct file 불일치"
        copies = [value for key, value in lock.items() if key.endswith(f"node_modules/{name}")]
        assert copies, f"{name}: lock 설치 누락"
        for installed in copies:
            assert installed["version"] == artifact["version"], f"{name}: lock version 불일치"
            assert installed["integrity"] == artifact["integrity"], f"{name}: lock SRI 불일치"
        expected[name] = f"${name}"
        if section == "dependencies":
            runtime[name] = root_spec
    assert root["overrides"] == expected, "등록되지 않은 override 또는 managed 참조 불일치"
    return runtime


@pytest.mark.unit
def test_frontend_security_versions_and_overrides_are_locked() -> None:
    root_package = _json(ROOT / "package.json")
    frontend_package = _json(FRONTEND / "package.json")
    lock_packages = _json(ROOT / "package-lock.json")["packages"]

    def installed(name: str) -> dict[str, Any]:
        workspace = FRONTEND.relative_to(ROOT).as_posix()
        for key in (f"{workspace}/node_modules/{name}", f"node_modules/{name}"):
            if key in lock_packages:
                return lock_packages[key]
        raise AssertionError(f"설치된 의존성이 없습니다: {name}")

    eslint_config = (FRONTEND / "eslint.config.mjs").read_text(encoding="utf-8")

    expected_engines = {
        "node": "26.13.1",
        "npm": "12.0.1",
    }
    assert root_package["packageManager"] == "npm@12.0.1"
    assert root_package["engines"] == expected_engines
    # 정확 Node의 정본은 루트 .nvmrc다(ADR-124). 선언·CI·이미지가 그 한 값을 따른다.
    assert (ROOT / ".nvmrc").read_text(encoding="utf-8") == expected_engines["node"] + "\n"
    assert frontend_package["engines"] == expected_engines

    # 버전 **숫자**는 매니페스트가 정본이다. 예전에는 이 파일이 `16.2.12` /
    # `0.35.3`을 리터럴로 들고 있었는데, 그러면 보안 권고 하나에 고칠 자리가 넷이
    # 되고(선언 둘, 검사 스크립트, 이 테스트) 하나를 잊으면 무관한 얼굴로 죽는다 —
    # 2026-09-10 maplibre/Next/sharp 권고에서 실제로 그렇게 죽었다.
    #
    # 이 테스트가 지켜야 할 명제는 "핀이 특정 숫자인가"가 아니라 셋이다:
    # 정확한 핀인가(범위 금지) · 선언들이 서로 같은가 · lock이 그것과 같은가.
    # 그 셋은 버전이 움직여도 그대로 성립한다.
    declared_next = frontend_package["dependencies"]["next"]
    declared_sharp = root_package["overrides"]["next"]["sharp"]
    declared_postcss = root_package["overrides"]["next"]["postcss"]
    for label, pinned in (
        ("frontend dependencies.next", declared_next),
        ("overrides.next.sharp", declared_sharp),
        ("overrides.next.postcss", declared_postcss),
    ):
        assert re.fullmatch(r"\d+\.\d+\.\d+", pinned), (
            f"{label}는 범위가 아니라 정확한 핀이어야 한다: {pinned}"
        )
    artifacts = _json(FRONTEND / "common-artifacts.json")["packages"]
    expected_runtime = _assert_managed_artifact_overrides(
        root_package, frontend_package, lock_packages, artifacts
    )
    assert root_package["dependencies"] == expected_runtime
    # 배포 의존성 게이트와 dev 포함 전체 트리 게이트를 둘 다 막는 단계로 둔다.
    # dev 전체 게이트는 `@redocly/openapi-core` 1.x 미패치 동안 `|| true`로 열어 뒀다.
    # 1.34.22 보안 패치를 소비한 뒤로는 열어 둘 이유가 없다(docs/dev-environment.md §10.6).
    # 새 dev advisory가 생기면 CI가 빨개지는 것이 의도다.
    assert root_package["scripts"]["audit:high"] == (
        "npx --yes npm@12.0.1 audit --audit-level=high --omit=dev"
    )
    assert root_package["scripts"]["audit:dev"] == (
        "npx --yes npm@12.0.1 audit --audit-level=high"
    )
    assert not any(
        "|| true" in command
        for name, command in root_package["scripts"].items()
        if name.startswith("audit:")
    )
    # 2026-11-18 한시 예외(docs/dev-environment.md §10.6): CI의 dev 포함 스텝은
    # `audit:dev:known`으로 돈다. 그 예외는 advisory 하나(GHSA-fc5q-39xc-vjpf, picomatch
    # ReDoS, 패치 없음, dev 도구 전용)에만 묶인다. 목록이 늘거나 이 단언을 지우는 것은
    # 같은 절에 원인·범위·다시 조일 조건을 적은 리뷰를 거친다. 패치된 picomatch를
    # 소비하면 스텝을 `audit:dev`로 되돌리고 이 예외 블록 전체를 지운다.
    assert root_package["scripts"]["audit:dev:known"] == (
        "node scripts/audit-dev-known-advisories.mjs"
    )
    assert _known_dev_advisories() == {"GHSA-fc5q-39xc-vjpf"}
    assert root_package["allowScripts"] == {
        "esbuild@0.28.2": True,
        "unrs-resolver@1.12.2": True,
    }
    assert root_package["scripts"]["verify:npm-tree"] == (
        "node scripts/verify-npm-tree.mjs"
    )
    assert root_package["scripts"]["verify:frontend-eslint"] == (
        "node scripts/verify-frontend-eslint-config.mjs"
    )
    assert root_package["scripts"]["verify:next-sharp"] == (
        "node scripts/verify-next-sharp.mjs"
    )
    assert root_package["overrides"]["next"] == {
        "postcss": declared_postcss, "sharp": declared_sharp
    }
    for required in ("@hookform/resolvers", "react-hook-form", "zod", "zustand", "pretendard"):
        assert re.fullmatch(r"\d+\.\d+\.\d+", frontend_package["dependencies"][required])
    assert "@base-ui/react" not in frontend_package["dependencies"]
    assert "--source src" in frontend_package["scripts"]["check:dependencies"]

    assert "shadcn" not in frontend_package["devDependencies"]
    assert "eslint-config-next" not in frontend_package["devDependencies"]
    declared_playwright = frontend_package["devDependencies"]["@playwright/test"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", declared_playwright)
    assert "eslint-plugin-react-x" in frontend_package["devDependencies"]
    assert "eslint-plugin-react-dom" in frontend_package["devDependencies"]
    assert "reactX.configs.recommended" in eslint_config
    assert "reactDom.configs.recommended" in eslint_config
    assert '"import-x/no-anonymous-default-export": "warn"' in eslint_config

    # GHSA-68fv-2mgg-jv7q: postcss·tailwind·magicast가 공유하는 한 벌이 핀과 같아야 한다.
    assert installed("source-map-js")["version"] == (
        root_package["overrides"]["source-map-js"]
    )
    assert installed("next")["version"] == declared_next
    assert installed("@next/env")["version"] == declared_next
    assert installed("next")["dependencies"]["@next/env"] == (
        declared_next
    )
    assert installed("postcss")["version"] == declared_postcss
    assert installed("sharp")["version"] == declared_sharp
    assert installed("@playwright/test")["version"] == declared_playwright
    assert (
        installed("@redocly/openapi-core")["version"]
        == root_package["overrides"]["@redocly/openapi-core"]
    )
    assert lock_packages[""]["engines"] == expected_engines
    assert lock_packages[""]["dependencies"] == expected_runtime
    # lock의 workspace 키는 언제나 POSIX 구분자다. `str(...)`로 만들면 Windows
    # 체크아웃에서만 `packages\...`가 되어 KeyError로 죽는다 — 검사가 옳은데
    # 개발자 기계에서만 빨간 부류다.
    assert lock_packages[FRONTEND.relative_to(ROOT).as_posix()]["engines"] == (
        expected_engines
    )
    for package_name, version in (
        ("esbuild", "0.28.2"),
        ("unrs-resolver", "1.12.2"),
    ):
        package = installed(package_name)
        assert package["version"] == version
        assert package["hasInstallScript"] is True


@pytest.mark.unit
def test_vendor_contracts_are_fail_closed_in_every_npm_docker_context() -> None:
    root_package = _json(ROOT / "package.json")
    sharp_smoke = (ROOT / "scripts" / "verify-next-sharp.mjs").read_text(
        encoding="utf-8"
    )
    npm_tree_verifier = (ROOT / "scripts" / "verify-npm-tree.mjs").read_text(
        encoding="utf-8"
    )
    eslint_verifier = (
        ROOT / "scripts" / "verify-frontend-eslint-config.mjs"
    ).read_text(encoding="utf-8")
    dockerfiles = {
        path.name: path.read_text(encoding="utf-8")
        for path in (
            ROOT / "docker" / "frontend.Dockerfile",
            ROOT / "docker" / "c7-playwright.Dockerfile",
        )
    }
    workflow = (ROOT / ".github" / "workflows" / "frontend.yml").read_text(
        encoding="utf-8"
    )
    npmrc = (ROOT / ".npmrc").read_text(encoding="utf-8").splitlines()

    assert "postinstall" not in root_package["scripts"]
    # ABI 스모크는 **숫자를 박지 않는다.** 기대값을 매니페스트에서 파생해야
    # 보안 권고 하나가 세 자리를 흔들지 않는다. 그래서 여기서 재는 것은 "무슨
    # 숫자인가"가 아니라 "숫자를 박지 않았는가 · 설치된 트리를 실제로 읽는가 ·
    # 최적화를 한 번 돌리는가" 셋이다.
    assert not re.search(r'const\s+expected\w*Version\s*=\s*"\d', sharp_smoke), (
        "verify-next-sharp.mjs가 버전을 리터럴로 다시 박았다 — 기대값은 "
        "매니페스트(frontend dependencies.next · root overrides.next.sharp)에서 "
        "파생해야 한다."
    )
    assert "overrides?.next?.sharp" in sharp_smoke
    assert (
        "packages/kor-travel-map-admin/frontend/package.json" in sharp_smoke
    ), "ABI 스모크가 프론트 매니페스트를 읽지 않는다 — 기대 Next 버전의 출처가 없다"
    assert 'installedVersion("next")' in sharp_smoke
    assert 'require("sharp").versions.sharp' in sharp_smoke
    assert "optimizeImage" in sharp_smoke
    assert 'contentType: "image/webp"' in sharp_smoke
    assert "const expectedProblems = [" not in npm_tree_verifier
    assert "tree.problems ?? []" in npm_tree_verifier
    assert "tree.problems ?? [],\n  []," in npm_tree_verifier
    assert '[npmExecPath, "--version"]' in npm_tree_verifier
    assert "assert.deepEqual(" in npm_tree_verifier
    assert 'severity("react-hooks/rules-of-hooks")' in eslint_verifier
    assert 'severity(`react-x/${duplicateRule}`)' in eslint_verifier
    assert 'severity("react-x/no-missing-key")' in eslint_verifier

    sharp_copy = (
        "COPY scripts/verify-next-sharp.mjs ./scripts/verify-next-sharp.mjs"
    )
    tree_copy = "COPY scripts/verify-npm-tree.mjs ./scripts/verify-npm-tree.mjs"
    npmrc_copy = "COPY .npmrc ./"
    install_token = "npx --yes npm@12.0.1 ci --workspaces"
    tree_token = "npx --yes npm@12.0.1 run verify:npm-tree"
    verify_token = "npx --yes npm@12.0.1 run verify:next-sharp"
    for dockerfile in dockerfiles.values():
        assert npmrc_copy in dockerfile
        assert sharp_copy in dockerfile
        assert tree_copy in dockerfile
        assert install_token in dockerfile
        assert tree_token in dockerfile
        assert verify_token in dockerfile
        assert dockerfile.index(npmrc_copy) < dockerfile.index(install_token)
        assert dockerfile.index(sharp_copy) < dockerfile.index(install_token)
        assert dockerfile.index(tree_copy) < dockerfile.index(install_token)
        assert dockerfile.index(install_token) < dockerfile.index(tree_token)
        assert dockerfile.index(tree_token) < dockerfile.index(verify_token)
    # 공통 guard 도구 규칙(node-dockerfiles, T-417): 생산 이미지의 npm ci는
    # 명시 --engine-strict를 요구하고 미지원 옵션(--include=optional 등)을 거부한다.
    assert (
        "npx --yes npm@12.0.1 ci --workspaces --engine-strict \\\n"
        in dockerfiles["frontend.Dockerfile"]
    )

    assert 'node-version: "26.13.1"' in workflow
    # live e2e 실행 이미지도 engine-strict 설치 전에 같은 정확 Node를 PATH 앞에 둔다.
    c7 = dockerfiles["c7-playwright.Dockerfile"]
    exact_node = re.search(
        r"^FROM (node:26\.13\.1-trixie-slim@sha256:[0-9a-f]{64}) AS exact-node$",
        c7,
        re.MULTILINE,
    )
    assert exact_node is not None
    image = exact_node.group(1)
    frontend = dockerfiles["frontend.Dockerfile"].splitlines()
    for stage in ("deps", "builder"):
        assert f"FROM --platform=$BUILDPLATFORM {image} AS {stage}" in frontend
    assert f"FROM {image} AS runner" in frontend
    mocked = (ROOT / "scripts/ci-mocked-e2e.sh").read_text(encoding="utf-8")
    assert f'readonly NODE_IMAGE="{image}"' in mocked.splitlines()
    copy_node = "COPY --from=exact-node /usr/local/bin/node /usr/local/bin/node"
    assert c7.index(copy_node) < c7.index(install_token)
    assert install_token in workflow
    assert tree_token in workflow
    assert "npx --yes npm@12.0.1 run verify:frontend-eslint" in workflow
    assert verify_token in workflow
    assert npmrc == ["engine-strict=true", "strict-allow-scripts=true"]
    playwright_version = _json(FRONTEND / "package.json")["devDependencies"]["@playwright/test"]
    base = re.search(r"^FROM (\S+)$", dockerfiles["c7-playwright.Dockerfile"], re.MULTILINE)
    assert base is not None
    image = base.group(1)
    assert re.fullmatch(
        rf"mcr\.microsoft\.com/playwright:v{re.escape(playwright_version)}-noble@sha256:[0-9a-f]{{64}}",
        image,
    )
    for helper in (
        "build-c7-playwright-image.sh",
        "run-c7-prod-live-e2e.sh",
        "run-admin-feature-live-acceptance.sh",
    ):
        source = (ROOT / "scripts" / helper).read_text(encoding="utf-8")
        assert f'PLAYWRIGHT_BASE_IMAGE="{image}"' in source


@pytest.mark.unit
def test_frontend_owns_every_named_shadcn_css_token_it_uses() -> None:
    css = (FRONTEND / "src" / "app" / "globals.css").read_text(encoding="utf-8")
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (FRONTEND / "src").rglob("*")
        if path.suffix in {".ts", ".tsx"}
    )

    assert '@import "shadcn/tailwind.css";' not in css
    used_variants = _named_data_variants(source)
    assert _named_data_variants(
        "group-data-open/tabs:block peer-data-busy/form:opacity-50"
    ) == {"data-open", "data-busy"}
    defined_variants = set(
        re.findall(r"@custom-variant\s+(data-[a-z][a-z-]*)\b", css)
    )
    assert used_variants <= defined_variants

    for removed_token in (
        "animate-accordion-down",
        "animate-accordion-up",
        "no-scrollbar",
    ):
        assert removed_token not in source


def _known_dev_advisories() -> set[str]:
    source = (ROOT / "scripts" / "audit-dev-known-advisories.mjs").read_text(
        encoding="utf-8"
    )
    block = re.search(
        r"KNOWN_DEV_ONLY_ADVISORIES = \{(.*?)\n\};", source, re.DOTALL
    )
    assert block is not None, "완화 목록을 찾지 못했다"
    return set(re.findall(r'"(GHSA-[0-9a-z-]+)":', block.group(1)))


def _run_known_dev_gate(tmp_path: Path, report: dict[str, Any]) -> int:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node가 없다")
    target = tmp_path / "audit.json"
    target.write_text(json.dumps(report), encoding="utf-8")
    return subprocess.run(
        [node, str(ROOT / "scripts" / "audit-dev-known-advisories.mjs"), "--input", str(target)],
        check=False,
        capture_output=True,
    ).returncode


def _advisory(ghsa: str, severity: str) -> dict[str, Any]:
    return {"source": 1, "url": f"https://github.com/advisories/{ghsa}", "severity": severity}


@pytest.mark.unit
def test_known_dev_gate_passes_only_the_listed_advisory(tmp_path: Path) -> None:
    known = {
        "vulnerabilities": {
            "picomatch": {"via": [_advisory("GHSA-fc5q-39xc-vjpf", "high")]},
            "vite": {"via": ["picomatch"]},
            "minimatch": {"via": [_advisory("GHSA-g3hv-75wg-m249", "moderate")]},
        }
    }
    assert _run_known_dev_gate(tmp_path, known) == 0
    # 일부러 빨갛게: 목록 밖 high·critical advisory는 지금도 막는다.
    for severity in ("high", "critical"):
        other = copy.deepcopy(known)
        other["vulnerabilities"]["vite"]["via"].append(
            _advisory("GHSA-aaaa-bbbb-cccc", severity)
        )
        assert _run_known_dev_gate(tmp_path, other) == 1
    # 읽을 수 없는 결과(npm 오류)는 통과가 아니다.
    assert _run_known_dev_gate(tmp_path, {"error": {"code": "ENOAUDIT"}}) == 1


def _managed_fixture() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    return (
        _json(ROOT / "package.json"),
        _json(FRONTEND / "package.json"),
        _json(ROOT / "package-lock.json")["packages"],
        _json(FRONTEND / "common-artifacts.json")["packages"],
    )


def test_managed_overrides_reject_unknown_package() -> None:
    root, frontend, lock, artifacts = _managed_fixture()
    root["overrides"]["unapproved"] = "$unapproved"
    with pytest.raises(AssertionError, match="등록되지 않은 override"):
        _assert_managed_artifact_overrides(root, frontend, lock, artifacts)


def test_managed_scope_artifact_requires_explicit_runtime_file_and_sri() -> None:
    root, frontend, lock, artifacts = copy.deepcopy(_managed_fixture())
    name = "@radix-ui/react-focus-scope"
    artifact = {
        "version": "1.3.1+fixture.fix.1",
        "filename": "radix-ui-react-focus-scope-fixture.tgz",
        "integrity": "sha512-fixture-scope",
    }
    artifacts[name] = artifact
    root.setdefault("dependencies", {})[name] = (
        f"file:{FRONTEND.relative_to(ROOT).as_posix()}/vendor/{artifact['filename']}"
    )
    frontend["dependencies"][name] = f"file:vendor/{artifact['filename']}"
    root["overrides"][name] = f"${name}"
    for key in [key for key in lock if key.endswith(f"node_modules/{name}")]:
        del lock[key]
    lock[f"node_modules/{name}"] = {
        "version": artifact["version"], "integrity": artifact["integrity"]
    }
    _assert_managed_artifact_overrides(root, frontend, lock, artifacts)
    lock[f"node_modules/{name}"]["integrity"] = "sha512-wrong"
    with pytest.raises(AssertionError, match="lock SRI"):
        _assert_managed_artifact_overrides(root, frontend, lock, artifacts)
    lock[f"node_modules/{name}"]["integrity"] = artifact["integrity"]
    frontend["dependencies"][name] = "1.3.1"
    with pytest.raises(AssertionError, match="frontend direct file"):
        _assert_managed_artifact_overrides(root, frontend, lock, artifacts)


def test_managed_override_rejects_a_nested_stock_copy() -> None:
    root, frontend, lock, artifacts = _managed_fixture()
    lock["node_modules/fixture/node_modules/lightningcss"] = {
        "version": artifacts["lightningcss"]["version"],
        "integrity": "sha512-stock",
    }
    with pytest.raises(AssertionError, match="lock SRI"):
        _assert_managed_artifact_overrides(root, frontend, lock, artifacts)
