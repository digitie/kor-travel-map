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

import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import httpx

__all__ = [
    "CONCIERGE_CALL_TARGET",
    "DAGSTER_CALL_TARGET",
    "DATAGOKR_CALL_TARGET",
    "GEO_CALL_TARGET",
    "KHOA_CALL_TARGET",
    "KNPS_CALL_TARGET",
    "KRFOREST_CALL_TARGET",
    "KRMOUNT_CALL_TARGET",
    "KRHERITAGE_CALL_TARGET",
    "MCST_CALL_TARGET",
    "MOIS_CALL_TARGET",
    "OperationOf",
    "TRANSPORT_CALL_TARGET",
    "VISITKOREA_CALL_TARGET",
    "WEATHER_CALL_TARGET",
    "TransportWrapper",
    "aclose_outbound_transport",
    "install_outbound_transport_wrapper",
    "outbound_async_client",
    "outbound_provider_transport",
    "graphql_operation",
    "path_operation",
    "provider_path_operation",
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

#: provider 라이브러리(``python-*-api``) 호출 로그 ``target`` — 라이브러리(import 이름) 하나에
#: 하나. 원천 host는 기록의 ``url``(``ops.redaction``으로 query를 가린 뒤)에 남는다.
DATAGOKR_CALL_TARGET: Final[str] = "datagokr"
KHOA_CALL_TARGET: Final[str] = "khoa"
KNPS_CALL_TARGET: Final[str] = "knps"
KRFOREST_CALL_TARGET: Final[str] = "krforest"
KRMOUNT_CALL_TARGET: Final[str] = "krmount"
KRHERITAGE_CALL_TARGET: Final[str] = "krheritage"
MCST_CALL_TARGET: Final[str] = "mcst"
MOIS_CALL_TARGET: Final[str] = "mois"
VISITKOREA_CALL_TARGET: Final[str] = "visitkorea"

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


def _looks_like_provider_identifier(segment: str) -> bool:
    """공공 API 경로용 — 숫자가 섞인 operation 이름(``KorService2``·``searchFestival2``)은 남기고
    기관 코드·파일 번호처럼 숫자가 과반인 조각(``B551011``·``15013111``·``FILE_0000…``)만 가린다."""
    if "%" in segment or not segment.isascii() or segment.isdigit() or _UUID_SEGMENT.match(segment):
        return True
    digits = sum(ch.isdigit() for ch in segment)
    return len(segment) >= 6 and digits * 2 > len(segment)


def provider_path_operation(request: httpx.Request) -> str | None:
    """provider 라이브러리 호출의 operation 이름 — :func:`path_operation`과 같되 식별자 판정이
    공공 API 경로에 맞다(``/B551011/KorService2/searchFestival2`` →
    ``{id}/KorService2/searchFestival2``). query(서비스키 포함)는 보지 않는다."""
    segments = [segment for segment in request.url.path.split("/") if segment]
    if not segments:
        return None
    normalized = "/".join(
        "{id}" if _looks_like_provider_identifier(s) else s for s in segments
    )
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


def outbound_provider_transport(
    target: str,
    *,
    operation_of: OperationOf | None = provider_path_operation,
) -> httpx.AsyncBaseTransport | None:
    """provider 라이브러리 public client의 ``http_transport=``에 넘길 호출 로그 transport.

    provider 라이브러리(python-datagokr·khoa·visitkorea·knps·krforest·krheritage·mois·mcst-api)는
    httpx client를 스스로 만든다. 그 client를 감쌀 수 없으므로 라이브러리가 받는
    ``http_transport``(``httpx.AsyncBaseTransport``)를 감싸 넘긴다 — 라이브러리는 자기 header·
    timeout·redirect 설정을 그대로 쓰고 네트워크 층만 이 transport를 지난다(ADR-006: adapter가
    아니라 public client 생성 인자다).

    - 래퍼가 주입되지 않았으면(CLI·단위 시험) ``None`` — 라이브러리 기본 client 그대로다.
    - 래퍼가 있으면 ``AsyncHTTPTransport(retries=0)``를 감싼다. 라이브러리들의 기본 transport와
      같은 설정이다(visitkorea가 명시하던 ``retries=0``이 httpx 기본값이기도 하다). 재시도는
      라이브러리와 Map 경계(`upstream_retry`)가 진다.
    - **소유권은 호출자(Map)에 있다** — 라이브러리는 주입된 transport를 닫지 않는다(borrowed).
      client를 닫은 뒤 :func:`aclose_outbound_transport`로 닫는다.
    - transport를 주입하면 httpx는 ``HTTP(S)_PROXY`` 환경변수를 보지 않는다. Map 배포는 환경
      proxy를 쓰지 않는다.

    기록의 한계(common ``AsyncCallLogTransport`` 동작):

    - 가림은 query·userinfo만이다(``ops.redaction``). **키를 URL 경로에 싣는 원천**(예: 서울
      열린데이터 ``/<KEY>/json/...``)은 이 transport로 보내지 않는다 — 경로가
      ``url``·``operation``에 그대로 남는다.
      지금 라이브러리 8개는 모두 ``serviceKey``/``ServiceKey`` query로만 싣는다.
    - common dev10은 본문 수신이 끝난 시점에 호출을 기록한다. 본문이 중단되면 불완전으로,
      취소된 요청은 취소로 남긴다.
    """
    wrapper = _wrapper
    if wrapper is None:
        return None
    import httpx

    return wrapper(httpx.AsyncHTTPTransport(retries=0), target, operation_of)


async def aclose_outbound_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """provider transport를 최선 노력으로 닫는다(``None``이면 아무것도 하지 않는다)."""
    if transport is not None:
        try:
            await transport.aclose()
        except Exception:  # noqa: BLE001 — 호출 기록 정리는 provider 결과를 바꾸지 않는다
            logging.getLogger(__name__).warning("provider 호출 기록 transport 종료 실패")
