"""Map이 부르는 provider lib의 실패 분류 선언 — ``MAP_POLICY`` 하나가 정본이다.

판정 규칙(HTTP 상태 → ``retryable`` → ``failure_kind`` → 전송 예외 → 선언 결과 코드 → 선언 타입,
일일 한도·형식 변경은 사슬 어디서든 우선)은 ``kortravelcommon.provider_errors``가 소유한다
(2026-12-17 공용화 — 원식이 이 저장소의 ``upstream_transient``·``quota_exhaustion``이었다).
이 모듈은 **Map이 부르는 lib의 목록**만 갖는다 — 공용 ``DEFAULT_POLICY``는 lib 공통 규약(속성)과
전송 계층 예외만 안다.

provider 패키지를 import하지 않고 ``(top-level 모듈, 클래스 이름)``으로 선언하는 이유는 이 판정이
**실패 경로에서만** 돌기 때문이다 — 여기서 provider를 import하면 실패 원인 규명이 import 오류로
바뀔 수 있다. 실물 lib과의 계약은 ``tests/lint/test_quota_exception_contract.py``가 고정한다.

선언을 바꾸면 이 파일의 상수를 고친다 — ``MAP_POLICY``는 그 상수로 만든다.
"""

from __future__ import annotations

from typing import Final

from kortravelcommon.provider_errors import DEFAULT_POLICY, ProviderErrorPolicy

__all__ = [
    "MAP_POLICY",
    "QUOTA_EXCEPTION_TYPES",
    "RESULT_CODE_QUOTA_ATTRIBUTES",
    "TRANSIENT_EXCEPTION_TYPES",
    "TRANSIENT_RESULT_CODES",
]

#: 분류 속성 없이 던지는 lib의 **일시 오류** 타입 — ``(top-level 모듈, 클래스 이름)``.
#:
#: 핀 SHA 소스로 확인했다(2026-11-24).
#:
#: - ``datagokr.TransportError`` — ``status_code`` 없이 오면 ``httpx.TransportError`` 3회
#:   소진이다(``transport.py``, ``from None``이라 원인이 끊긴다). 상태가 실리면 상태 규칙이 먼저다.
#: - ``mois.MoisServerError`` — HTTP 5xx와 결과 코드 04·99. 전송 오류는 httpx 예외가 그대로 온다.
#: - ``mcst.McstNetworkError`` — 연결·timeout.
#: - ``seoulgokr.SeoulHttpError`` — 네트워크 실패를 ``status_code=0``으로 던진다(``transport.py``,
#:   키가 실린 httpx 예외를 남기지 않으려 원인을 끊는다). 0은 오류 상태(>= 400)가 아니라 상태
#:   규칙을 지나치므로 타입으로 선언한다. 404·413 같은 상태가 실리면 상태 규칙이 먼저다.
#:   ``SeoulRateLimitError``(429·5xx)는 상태로, ``SeoulUpstreamError``는 ``retryable``로 판정된다.
TRANSIENT_EXCEPTION_TYPES: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("datagokr", "TransportError"),
        ("mois", "MoisServerError"),
        ("mcst", "McstNetworkError"),
        ("seoulgokr", "SeoulHttpError"),
    }
)

#: 분류 속성 없는 lib이 결과 코드로 알려 주는 **일시** 실패 — ``top-level 모듈 → (속성, 코드들)``.
#:
#: - datagokr ``FILE_METADATA_CHANGED`` — 공개 파일을 받는 도중 포털의 파일 메타데이터가 바뀌었다
#:   (``services/standard_file.py``). 파일을 처음부터 다시 받으면 지나간다 — 재시도 단위가 파일
#:   하나인 :func:`~.provider_fetchers._read_datagokr_standard_file`이 바로 그것을 한다.
TRANSIENT_RESULT_CODES: Final[dict[str, tuple[str, frozenset[str]]]] = {
    "datagokr": ("code", frozenset({"FILE_METADATA_CHANGED"})),
}

#: ``failure_kind``를 붙이지 않는 lib의 쿼터 예외 — ``(top-level 모듈, 클래스 이름)``.
#:
#: 모듈까지 함께 보는 이유는 이름이 겹치기 때문이다(krheritage의 ``RateLimitError``는
#: 한 단어짜리 이름이다).
#:
#: **여기 없는 것과 그 이유:**
#:
#: - ``krheritage.RateLimitError`` — upstream 신호가 아니다. docstring이
#:   "local rate limiting cannot schedule a request"이고 lib 안에서 raise되는 자리가
#:   없다. krheritage의 쿼터 신호는 예외 타입이 아니라 ``ApiErrorResponse.code == "22"``다
#:   (:data:`RESULT_CODE_QUOTA_ATTRIBUTES`). keyless khs.go.kr 경로(본체 detail)는 그 봉투를
#:   주지 않으므로 "4 × ~3,950 = 15,800요청"은 여전히 이 기제로 닫히지 않는다.
#: - ``krairport.KrairportRateLimitError`` — 429와 resultCode를 같은 타입으로 던지며
#:   **어느 쪽인지 알려 주는 속성이 없다**(``_http.py:208``/``:225``). 가를 수단이
#:   없어 넣지 않는다.
#: - ``datagokr`` · ``mois`` · ``krmois`` — 쿼터 전용 예외 자체가 없다(datagokr·mois는 결과
#:   코드로 잡는다 — :data:`RESULT_CODE_QUOTA_ATTRIBUTES`).
#:
#: 2026-10-01 — ``("airkorea", "AirKoreaRateLimitError")``를 뺐다(ADR-105: Map은 에어코리아를
#: 부르지 않는다). 2026-10-02 — ``("krex", "KrexQuotaExceededError")``·
#: ``("opinet", "OpinetRateLimitError")``도 뺐다(ADR-106: 그 데이터는 kor-travel-transport
#: export에서 받고 상류 쿼터는 transport가 진다). 남은 선언이 없어 집합이 비었다 —
#: ``failure_kind`` 경로는 그대로 산다. 새 쿼터 예외는 여기 ``(모듈, 클래스)``로 더한다.
QUOTA_EXCEPTION_TYPES: Final[frozenset[tuple[str, str]]] = frozenset()

#: ``failure_kind``를 붙이지 않는 lib이 결과 코드를 싣는 속성 — ``top-level 모듈 → 속성 이름``.
#: 그 값이 data.go.kr 일일 한도 코드 ``22``이거나 메시지에 한도 토큰이 있으면 쿼터 소진이다.
#:
#: 2026-11-24(감사 §1.3 P1) provider 소스로 확인한 사실(핀 SHA 기준):
#:
#: - ``datagokr`` — ``ApiErrorResponse.code``. ``services/openapi.py``·``standard.py``의
#:   ``_raise_for_error``가 header ``resultCode``/``returnReasonCode``를 그대로 싣는다.
#: - ``krheritage`` — ``ApiErrorResponse.code``. ``services/_payload.py``가
#:   ``cmmMsgHeader.returnReasonCode``(없으면 ``returnAuthMsg``)를 싣는다. data.go.kr 게이트웨이
#:   경로(행사 ``by_month``)는 이 봉투로 22를 준다.
#: - ``mois`` — ``MoisError.result_code``. ``parser.py``의 ``_raise_for_result``가 22를
#:   ``MoisRequestError``로 던진다(인증 20·21·30~33, 서버 04·99와 구분된다).
#:
#: 모듈을 한정하는 이유는 ``code``가 흔한 속성 이름이라서다.
RESULT_CODE_QUOTA_ATTRIBUTES: Final[dict[str, str]] = {
    "datagokr": "code",
    "krheritage": "code",
    "mois": "result_code",
}

MAP_POLICY: Final[ProviderErrorPolicy] = DEFAULT_POLICY.extend(
    transient_types=TRANSIENT_EXCEPTION_TYPES,
    quota_types=QUOTA_EXCEPTION_TYPES,
    transient_result_codes=TRANSIENT_RESULT_CODES,
    quota_result_codes=RESULT_CODE_QUOTA_ATTRIBUTES,
)
"""Map의 provider 실패 판정 정책. 판정은 ``MAP_POLICY.classify(exc)``다."""
