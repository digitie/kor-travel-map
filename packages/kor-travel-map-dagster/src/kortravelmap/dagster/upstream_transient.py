"""provider 호출 하나가 **같은 run 안에서 다시 부르면 지나갈 수 있는** 실패인가 (감사 §4 #15).

:mod:`.upstream_retry`의 기본 판정(``default_upstream_retryable``)은 kma 계열 규약 —
예외의 ``retryable`` 속성 — 하나만 본다. 그런데 Map이 부르는 provider lib의 절반은 그 속성을
붙이지 않는다. 그래서 그 판정 하나로는 KHOA 말고 어디에도 걸 수 없었고, 실제로 적용처가 KHOA
하나뿐이었다(감사 §1.3 P0). 이 모듈은 lib마다 다른 신호를 한 판정으로 모은다.

**재시도하는 것(일시 오류만)**

- HTTP 상태가 실려 있으면 그것이 우선이다 — 408·425·429·500·502·503·504만 일시 오류다.
  404·410(원천이 사라짐)·401·403(키)·400(요청)은 몇 번을 다시 불러도 같다.
- 상태가 없으면 lib의 분류 — ``retryable is True``, ``failure_kind``가 network·server·timeout.
- 그것도 없으면 전송 계층 예외 — ``httpx.TransportError``(연결·timeout·읽기 오류),
  ``TimeoutError``, ``ConnectionError``.
- lib이 분류 속성 없이 던지는 일시 오류는 타입으로 선언한다(:data:`TRANSIENT_EXCEPTION_TYPES`).

**재시도하지 않는 것**

- 일일 쿼터 소진 — 예외 사슬 어디에든 있으면 언제나 거절한다
  (:func:`~.quota_exhaustion.quota_exhaustion_cause`).
  다시 부르면 그날 한도를 더 넘길 뿐이다. HTTP 429(초·분 단위 throttle)는 쿼터가 아니므로
  재시도하되, 상류가 ``Retry-After``를 주면 그것을 존중한다(:func:`upstream_retry_after_seconds`).
- ``retryable is False``, 분류되지 않은 예외(파싱·계약 위반·스냅샷 불완전) — fail-close.

**판정은 공용이다(2026-12-17).** 규칙은 ``kortravelcommon.provider_errors``의
``ProviderErrorPolicy.classify``가 소유하고(원식이 이 모듈이었다), Map이 부르는 lib의 선언은
:mod:`.provider_error_policy`의 ``MAP_POLICY``에 있다. 이 모듈은 기존 이름을 그 판정에 잇는 얇은
위임이다. 원식과 달라진 점 하나 — 일일 한도·형식 변경 탐색이 ``__cause__``·``__context__``를 모두
따르고 ExceptionGroup 하위까지 본다(원식은 ``__cause__ or __context__`` 한 경로). 관련 없는 문맥의
한도 소진이 일시 오류를 끝낼 수 있다 — 드물다.

**왜 원 예외의 ``__cause__``도 보나.** provider lib이 httpx 오류를 자기 예외로 감싸며
``raise ... from exc``로 남기는 경우가 있다. 감싼 쪽에 분류가 없으면 원인을 본다. 반대로
감싼 쪽에 분류가 있으면 그것이 우선이다(lib이 원인을 보고 이미 판단했다).
"""

from __future__ import annotations

from kortravelcommon.provider_errors import (
    TRANSIENT_FAILURE_KINDS,
    TRANSIENT_HTTP_STATUSES,
    Verdict,
    parse_retry_after,
    retry_after,
)

from . import provider_error_policy
from .provider_error_policy import TRANSIENT_EXCEPTION_TYPES, TRANSIENT_RESULT_CODES

__all__ = [
    "TRANSIENT_EXCEPTION_TYPES",
    "TRANSIENT_FAILURE_KINDS",
    "TRANSIENT_HTTP_STATUSES",
    "TRANSIENT_RESULT_CODES",
    "is_transient_upstream_failure",
    "parse_retry_after",
    "upstream_retry_after_seconds",
]


def is_transient_upstream_failure(exc: BaseException) -> bool:
    """provider 호출 실패를 같은 run 안에서 다시 시도해도 되는가(``MAP_POLICY`` 판정).

    정책은 호출 때 모듈에서 찾는다 — 시험이 선언을 더한 정책으로 바꿔 끼울 수 있다.
    """

    return provider_error_policy.MAP_POLICY.classify(exc) is Verdict.TRANSIENT


def upstream_retry_after_seconds(exc: BaseException) -> float | None:
    """상류가 알려 준 대기 시간(초). 없으면 ``None``.

    lib 예외의 ``retry_after``/``retry_after_seconds`` 속성과 응답 header ``Retry-After``(초 또는
    HTTP-date)를 본다. 명시적 원인 연쇄를 따라간다 — lib이 httpx 오류를 감싸며 header를 잃지 않은
    경우가 있다(``kortravelcommon.provider_errors.retry_after``).
    """

    return retry_after(exc)
