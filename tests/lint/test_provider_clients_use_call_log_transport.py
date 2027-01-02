"""provider 라이브러리 client는 호출 로그 transport를 받고, Map이 그 transport를 닫는다.

provider 라이브러리(python-*-api)는 httpx client를 스스로 만든다. 운영 콘솔 호출 로그
(``ops.ops_call_log``)에 그 호출이 남으려면 생성 지점마다 ``http_transport=``로
:func:`kortravelmap.infra.outbound_http.outbound_provider_transport`의 transport를 넘겨야 한다.
라이브러리는 그 transport를 빌리기만 하고 닫지 않으므로(borrowed) Map이 ``finally``에서
``aclose_outbound_transport``로 닫아야 한다.

단위 시험(``test_provider_call_log.py``)은 실제 라이브러리로 대표 fetcher 몇 개만 돈다. 이 검사는
**모든** 생성 지점을 본다 — 새 fetcher가 ``http_transport=``를 빠뜨리면(호출이 로그에서 사라진다)
또는 닫기를 빠뜨리면(연결 풀이 새어 나간다) 빨갛다:

- 생성 호출(``<lib>.<Client>(...)``·``visitkorea.fetch_durunubi_gpx(...)``)에
  ``http_transport=<이름>``.
- 그 이름은 자기 함수나 바깥 함수에서 ``<이름> = outbound_provider_transport(...)``로 만든다.
- 그 함수의 ``try ... finally:``가 ``await aclose_outbound_transport(<이름>)``을 부른다.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_ROOTS = (
    _REPO / "src",
    _REPO / "packages" / "kor-travel-map-api" / "src",
    _REPO / "packages" / "kor-travel-map-dagster" / "src",
)

#: provider 라이브러리 import 이름 → HTTP를 하는 public 진입점(생성자·모듈 함수).
_ENTRY_POINTS: dict[str, frozenset[str]] = {
    "datagokr": frozenset({"DataGoKrClient"}),
    "enckc": frozenset({"EnckcClient"}),
    "khoa": frozenset({"KhoaClient", "AsyncKhoaClient"}),
    "knps": frozenset({"KnpsClient"}),
    "krheritage": frozenset({"HeritageClient"}),
    "mcst": frozenset(
        {"FileDataClient", "McstClient", "CultureInfoClient", "CultureOpenApiClient"}
    ),
    "mois": frozenset({"LocalDataFileClient", "MoisClient"}),
    "visitkorea": frozenset(
        {"KrTourApiClient", "TourApiHubClient", "fetch_durunubi_gpx", "fetch_spot100_places"}
    ),
}

_FACTORY = "outbound_provider_transport"
_CLOSER = "aclose_outbound_transport"
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)

#: 2026-12-23 기준 생성 지점 수(숲·산 원천을 뺀 뒤 24).
#: 검사가 아무것도 못 보고 초록이 되지 않게 하한으로 둔다.
_MIN_SITES = 24


def _entry_call(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return None
    owner = node.func.value
    if not isinstance(owner, ast.Name) or owner.id not in _ENTRY_POINTS:
        return None
    if node.func.attr not in _ENTRY_POINTS[owner.id]:
        return None
    return f"{owner.id}.{node.func.attr}"


def _assigns_factory(func: ast.AST, name: str) -> bool:
    for node in ast.walk(func):
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == _FACTORY
        ):
            return True
    return False


def _closes_in_finally(func: ast.AST, name: str) -> bool:
    for node in ast.walk(func):
        if not isinstance(node, ast.Try):
            continue
        for stmt in node.finalbody:
            for sub in ast.walk(stmt):
                if (
                    isinstance(sub, ast.Await)
                    and isinstance(sub.value, ast.Call)
                    and isinstance(sub.value.func, ast.Name)
                    and sub.value.func.id == _CLOSER
                    and any(isinstance(a, ast.Name) and a.id == name for a in sub.value.args)
                ):
                    return True
    return False


def _violations(source: str, filename: str) -> tuple[list[str], int]:
    tree = ast.parse(source, filename=filename)
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    problems: list[str] = []
    seen = 0
    for node in ast.walk(tree):
        entry = _entry_call(node)
        if entry is None:
            continue
        seen += 1
        assert isinstance(node, ast.Call)
        where = f"{filename}:{node.lineno} {entry}"
        kw = next((k for k in node.keywords if k.arg == "http_transport"), None)
        if kw is None or not isinstance(kw.value, ast.Name):
            problems.append(f"{where}: http_transport=<outbound_provider_transport 결과>가 없다")
            continue
        name = kw.value.id
        owner: ast.AST | None = parents.get(node)
        while owner is not None and not (
            isinstance(owner, _FUNCS) and _assigns_factory(owner, name)
        ):
            owner = parents.get(owner)
        if owner is None:
            problems.append(f"{where}: {name!r}를 {_FACTORY}(...)로 만들지 않았다")
        elif not _closes_in_finally(owner, name):
            problems.append(f"{where}: finally에서 await {_CLOSER}({name})가 없다")
    return problems, seen


@pytest.mark.unit
def test_every_provider_client_gets_a_closed_call_log_transport() -> None:
    problems: list[str] = []
    seen = 0
    for root in _ROOTS:
        for path in sorted(root.rglob("*.py")):
            found, count = _violations(path.read_text(encoding="utf-8"), str(path))
            problems.extend(found)
            seen += count
    assert not problems, "\n".join(problems)
    assert seen >= _MIN_SITES, f"provider 생성 지점을 {seen}곳만 봤다 — 검사가 낡았다"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("async def f():\n    c = knps.KnpsClient()\n", "http_transport"),
        (
            "async def f():\n    c = knps.KnpsClient(http_transport=t)\n",
            "outbound_provider_transport",
        ),
        (
            "async def f():\n"
            "    t = outbound_provider_transport('knps')\n"
            "    c = knps.KnpsClient(http_transport=t)\n"
            "    try:\n        pass\n    finally:\n        await c.aclose()\n",
            "finally",
        ),
    ],
)
def test_the_check_catches_each_missing_piece(source: str, expected: str) -> None:
    problems, seen = _violations(source, "x.py")
    assert seen == 1
    assert len(problems) == 1
    assert expected in problems[0]


@pytest.mark.unit
def test_the_check_accepts_a_transport_from_the_enclosing_function() -> None:
    source = (
        "async def f():\n"
        "    t = outbound_provider_transport('visitkorea')\n"
        "    async def one(url):\n"
        "        return await visitkorea.fetch_durunubi_gpx(url, http_transport=t)\n"
        "    try:\n        await one('u')\n"
        "    finally:\n        await aclose_outbound_transport(t)\n"
    )
    assert _violations(source, "x.py") == ([], 1)
