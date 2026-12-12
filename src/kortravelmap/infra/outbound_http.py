"""``kortravelmap.infra.outbound_http`` — Map이 직접 만드는 아웃바운드 httpx client의 단일 생성
지점.

공용 운영 콘솔의 호출 로그(kor-travel-common ``ops.calllog``, 설계 §9.4)는 client의 transport를
감싸 호출마다 기록 하나(``ops.ops_call_log``)를 남긴다. 이 core 패키지는 common에 의존하지 않으므로
**감싸는 함수를 프로세스가 주입**한다 — API는 앱 수명 시작에, Dagster는 code location 로드 때
:func:`install_outbound_transport_wrapper`를 부른다. 주입 전(CLI·단위 시험)에는 감싸지 않는다.

- ``target``: 호출 로그의 상위 이름(안정 식별자, 예: ``kor-travel-geo``·``dagster``). 타임라인 병합
  (설계 §9.3)은 이 이름으로 다른 kor-travel 앱을 찾는다.
- ``operation_of``: 요청 → operation 이름(예: ``reverse``). 경로의 식별자 조각은
  :func:`path_operation`이 ``{id}``로 바꾼다 — 호출 로그에 자연키·좌표가 섞이지 않게.

transport 수준에서 감싸므로 응답 없이 끝난 호출(timeout·연결 실패)도 기록되고, common
``bounded_request``(response hook을 거절한다)와도 함께 쓸 수 있다. 업무 호출을 느리게 하거나
실패시키지 않는 것은 common 쪽 계약(손실 허용 큐, 제출 실패 무시)이다.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import httpx

__all__ = [
    "CONCIERGE_CALL_TARGET",
    "DAGSTER_CALL_TARGET",
    "GEO_CALL_TARGET",
    "OperationOf",
    "TRANSPORT_CALL_TARGET",
    "WEATHER_CALL_TARGET",
    "TransportWrapper",
    "install_outbound_transport_wrapper",
    "outbound_async_client",
    "graphql_operation",
    "path_operation",
    "wrap_outbound_transport",
]

OperationOf = Callable[["httpx.Request"], "str | None"]
TransportWrapper = Callable[
    ["httpx.AsyncBaseTransport", str, "OperationOf | None"], "httpx.AsyncBaseTransport"
]

#: 호출 로그 ``target`` 이름(안정 식별자). 타임라인 병합 설정(``ops_timeline_peers[].targets``)이
#: 이 이름으로 다른 kor-travel 앱을 찾는다 — 바꾸면 그 설정도 바꾼다.
GEO_CALL_TARGET: Final[str] = "kor-travel-geo"
TRANSPORT_CALL_TARGET: Final[str] = "kor-travel-transport"
WEATHER_CALL_TARGET: Final[str] = "kor-travel-weather"
CONCIERGE_CALL_TARGET: Final[str] = "kor-travel-concierge"
DAGSTER_CALL_TARGET: Final[str] = "dagster"

_wrapper: TransportWrapper | None = None

_UUID_SEGMENT: Final = re.compile(
    r"\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)
_MAX_OPERATION_LENGTH: Final[int] = 120
_GRAPHQL_OPERATION: Final = re.compile(
    r'"query"\s*:\s*"(?:\s|\\[nrt])*(?:query|mutation)(?:\s|\\[nrt])+'
    r"([A-Za-z_][A-Za-z0-9_]{0,99})"
)
_GRAPHQL_BODY_SCAN_BYTES: Final[int] = 4096


def install_outbound_transport_wrapper(wrapper: TransportWrapper | None) -> None:
    """프로세스의 호출 로그 transport 래퍼를 둔다(``None``이면 감싸지 않는다)."""
    global _wrapper
    _wrapper = wrapper


def wrap_outbound_transport(
    transport: httpx.AsyncBaseTransport,
    *,
    target: str,
    operation_of: OperationOf | None = None,
) -> httpx.AsyncBaseTransport:
    """주입된 래퍼가 있으면 ``transport``를 감싼다(시험용 가짜 transport에도 쓴다)."""
    wrapper = _wrapper
    if wrapper is None:
        return transport
    return wrapper(transport, target, operation_of)


def _looks_like_identifier(segment: str) -> bool:
    """자연키·UUID·숫자 id·비ASCII(한글 이름 등, httpx는 path를 디코드해 준다)는 operation에 남기지
    않는다."""
    if (
        "%" in segment
        or not segment.isascii()
        or segment.isdigit()
        or _UUID_SEGMENT.match(segment)
    ):
        return True
    return len(segment) >= 6 and any(ch.isdigit() for ch in segment)


def path_operation(request: httpx.Request) -> str | None:
    """URL 경로를 operation 이름으로 — 식별자처럼 보이는 조각은 ``{id}``로 바꾼다."""
    segments = [segment for segment in request.url.path.split("/") if segment]
    if not segments:
        return None
    normalized = "/".join("{id}" if _looks_like_identifier(s) else s for s in segments)
    return normalized[:_MAX_OPERATION_LENGTH]


def graphql_operation(request: httpx.Request) -> str | None:
    """GraphQL 요청 본문 앞부분의 operation 이름(``query RunsQuery(...)`` → ``RunsQuery``).

    본문 앞 4 KiB만 본다(호출 로그는 본문을 저장하지 않는다 — 이름만 꺼낸다). 이름이 없으면
    ``graphql``.
    """
    try:
        head = request.content[:_GRAPHQL_BODY_SCAN_BYTES].decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001 - stream 본문 등은 읽지 않는다
        return "graphql"
    match = _GRAPHQL_OPERATION.search(head)
    return match.group(1) if match else "graphql"


def outbound_async_client(
    *,
    target: str,
    operation_of: OperationOf | None = path_operation,
    transport: httpx.AsyncBaseTransport | None = None,
    limits: httpx.Limits | None = None,
    **kwargs: Any,
) -> httpx.AsyncClient:
    """호출 로그 transport를 단 ``httpx.AsyncClient``(래퍼가 주입되지 않았으면 그냥 client).

    래퍼가 있으면 ``transport``(없으면 ``limits``를 받은 기본 ``AsyncHTTPTransport``)를 감싼다 —
    httpx는 ``transport``를 받으면 client의 ``limits``를 쓰지 않으므로 transport에 넘긴다. 래퍼가
    없으면 인자를 그대로 ``httpx.AsyncClient``에 넘긴다(CLI·시험의 종전 동작). 나머지 인자는
    ``httpx.AsyncClient``로 간다.
    """
    import httpx

    wrapper = _wrapper
    if wrapper is None:
        if transport is not None:
            kwargs["transport"] = transport
        if limits is not None:
            kwargs["limits"] = limits
        return httpx.AsyncClient(**kwargs)
    inner = transport
    if inner is None:
        inner = (
            httpx.AsyncHTTPTransport(limits=limits)
            if limits is not None
            else httpx.AsyncHTTPTransport()
        )
    return httpx.AsyncClient(transport=wrapper(inner, target, operation_of), **kwargs)
