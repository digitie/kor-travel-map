"""Geo client를 만드는 모든 함수가 연결 제한을 분리한 팩토리를 쓰는지 검사한다."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_ROOTS = (
    _REPO / "src",
    _REPO / "packages" / "kor-travel-map-api" / "src",
    _REPO / "packages" / "kor-travel-map-dagster" / "src",
)


@dataclass(frozen=True)
class _Rule:
    kind: str
    marker: str  # 이 이름을 호출하는 함수가 생성 지점이다
    factory: str  # 그 함수의 AsyncClient timeout= 값이어야 하는 호출


_RULES = (
    _Rule("geo", "KorTravelGeoRestClient", "geo_http_timeout"),
)


def _call_name(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _violations(source: str, filename: str) -> tuple[list[str], dict[str, int]]:
    """(위반 목록, 규칙별 '본' 생성 지점 수)."""
    tree = ast.parse(source, filename=filename)
    problems: list[str] = []
    seen = {rule.kind: 0 for rule in _RULES}
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        calls = [node for node in ast.walk(func) if isinstance(node, ast.Call)]
        names = {_call_name(call) for call in calls}
        # 호출 로그 단일 생성 지점 ``outbound_async_client(...)``(공용 운영 콘솔 PR3)은 인자를
        # ``httpx.AsyncClient``에 그대로 넘기므로 같은 생성 지점으로 본다.
        clients = [
            call
            for call in calls
            if _call_name(call) in {"AsyncClient", "outbound_async_client"}
        ]
        for rule in _RULES:
            if rule.marker not in names:
                continue
            # 정의 자체(def _transport_connection)는 생성 지점이 아니다.
            if func.name == rule.marker:
                continue
            seen[rule.kind] += 1
            where = f"{filename}:{func.lineno} {func.name}()"
            if not clients:
                problems.append(
                    f"{where}: {rule.kind} client의 httpx.AsyncClient 생성이 이 함수 안에 없다 — "
                    "timeout 출처를 볼 수 없다"
                )
            for client in clients:
                timeout = next((kw.value for kw in client.keywords if kw.arg == "timeout"), None)
                if timeout is None:
                    problems.append(
                        f"{where}:{client.lineno}: timeout= 없음(httpx 기본 5 s) — "
                        f"{rule.factory}(settings)를 쓸 것"
                    )
                elif _call_name(timeout) != rule.factory:
                    problems.append(
                        f"{where}:{client.lineno}: timeout={ast.unparse(timeout)} — "
                        f"connect 분리가 없다. {rule.factory}(settings)를 쓸 것"
                    )
    return problems, seen


def _repo_sources() -> list[Path]:
    return sorted(path for root in _ROOTS for path in root.rglob("*.py"))


def test_geo_clients_use_the_timeout_factory() -> None:
    problems: list[str] = []
    seen = {rule.kind: 0 for rule in _RULES}
    for path in _repo_sources():
        found, counts = _violations(
            path.read_text(encoding="utf-8"), str(path.relative_to(_REPO))
        )
        problems.extend(found)
        for kind, count in counts.items():
            seen[kind] += count
    # 하한은 '본 것'에 건다 — 마커 이름이 바뀌어 아무것도 안 보이면 이 검사는 항진명제다.
    assert seen["geo"] >= 1, "geo 생성 지점(KorTravelGeoRestClient 호출)을 못 봤다"
    assert not problems, "connect timeout 분리 없는 client:\n" + "\n".join(problems)


_GOOD_GEO = """
async def f(settings):
    async with httpx.AsyncClient(base_url=u, timeout=geo_http_timeout(settings)) as http:
        KorTravelGeoRestClient(http, api_key=k)
"""


@pytest.mark.parametrize(
    ("source", "needle"),
    [
        (_GOOD_GEO.replace("geo_http_timeout(settings)", "10.0"), "timeout=10.0"),
        (
            _GOOD_GEO.replace(
                "geo_http_timeout(settings)", "settings.kor_travel_geo_timeout_seconds"
            ),
            "timeout=settings.kor_travel_geo_timeout_seconds",
        ),
        (_GOOD_GEO.replace(", timeout=geo_http_timeout(settings)", ""), "timeout= 없음"),
        (
            _GOOD_GEO.replace("geo_http_timeout", "other_timeout"),
            "geo_http_timeout(settings)를 쓸 것",
        ),
        (
            "async def f(http):\n    KorTravelGeoRestClient(http, api_key=k)\n",
            "AsyncClient 생성이 이 함수 안에 없다",
        ),
    ],
)
def test_checker_goes_red_on_each_unsplit_shape(source: str, needle: str) -> None:
    problems, _ = _violations(source, "sample.py")
    assert any(needle in problem for problem in problems), problems


def test_checker_accepts_the_factory_shapes() -> None:
    problems, seen = _violations(_GOOD_GEO, "sample.py")
    assert problems == []
    assert sum(seen.values()) == 1
