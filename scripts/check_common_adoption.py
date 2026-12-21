"""Check the Map workspace and constraints against a pinned sibling Common checkout."""

import json
import sys
import tomllib
from datetime import date
from pathlib import Path

common = Path(sys.argv[1]).resolve(strict=True)
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(common / 'tools'))
import check_versions as cv  # noqa: E402

registry = cv.Registry.load(common / 'versions.json')
path = root / 'kor-travel-common.lock.json'
if path.is_symlink():
    raise SystemExit('Manifest must be a regular file')
data = json.loads(path.read_bytes())
expected = [
    ('npm', 'package-lock.json', 'packages/kor-travel-map-admin/frontend'),
    ('requirements', 'docker/constraints-dagster.txt', 'docker'),
]
if data['exceptions'] or data['openapi']['exceptions']:
    raise SystemExit('Review adoption exceptions separately')
if data['repo'] != 'kor-travel-map' or data['app'] != 'packages/kor-travel-map-admin/frontend':
    raise SystemExit('Unexpected consumer')
if [(e['kind'], e['path'], e['scope']) for e in data['lockfiles']] != expected:
    raise SystemExit('Review changes to dependency coverage')
repo, scopes = cv.scopes_from_manifest(path, root=root, strict=True, registry_path=registry.path)
metadata = common / 'packages/py/kor-travel-common/pyproject.toml'
if data['python']['version'] != tomllib.loads(metadata.read_text())['project']['version']:
    raise SystemExit('Common Python version mismatch')

# Only dependency scopes here. Common's limited YAML parser cannot read every CI job.
dependencies = [s for s in scopes if s.kind in ('npm', 'python')]
for scope, (kind, filename, label) in zip(dependencies, expected, strict=True):
    lock = root / filename
    if not lock.is_file() or lock.resolve() != lock or not scope.manifest:
        raise SystemExit('Missing or linked dependency input')
    if kind == 'npm' and scope.manifest != lock.parent / scope.workspace / 'package.json':
        raise SystemExit('Unexpected npm declaration path')
    if kind == 'uv' and scope.manifest != lock.parent / 'pyproject.toml':
        raise SystemExit('Unexpected uv declaration path')
    if kind == 'npm':
        packages = json.loads(lock.read_bytes())['packages']
        if scope.workspace not in packages:
            raise SystemExit('Missing workspace in npm lock')
        runtime = packages[scope.workspace].get('dependencies', {})
        for key in ('ui', 'tokens'):
            if scope.manifest.parent == root / data['app'] or '@kor-travel/' + key in runtime:
                _, entry = cv.npm_entry(packages, scope.workspace, '@kor-travel/' + key)
                if not entry.get('version') or entry['version'] != data[key]['version']:
                    raise SystemExit('Common npm version mismatch')
    checker = cv.Checker(registry, repo, date.today())
    checker.run([scope])
    results = checker.findings
    print(filename, label, cv.summarize(results))
    if not any(f.verdict == 'OK' for f in results):
        raise SystemExit('No verified dependency in scope')
    if any(f.verdict in cv.HARD for f in results):
        print('::warning::Common dependency policy conflict in ' + filename)
    if any(f.verdict in ('FLOATING_REF', 'EXEMPT_EXPIRED') for f in results):
        raise SystemExit('Unapproved dependency reference')
    mode = 'fail' if kind == 'npm' else registry.enforce(repo)
    if cv.exit_code(mode, results):
        raise SystemExit('Dependency policy failed')
