"""일일 쿼터 소진은 재시도로 낫지 않는다 — asset 경계에서 step 재시도를 끈다.

``FEATURE_LOAD_RETRY_POLICY``는 ``max_retries=3``이다. 즉 step 하나가 실패하면
Dagster가 60·120·240초 간격으로 같은 순회를 세 번 더 돌린다. 그 정책은 간헐
5xx·게이트웨이 timeout을 겨냥한 것이고 그 자리에서는 옳다.

**일일 쿼터 소진에서는 옳지 않다.** ``python-kma-api``가 그 성질을 자기 소스에 적어
두었다 — ``resultCode 22``는 일일 요청 한도 초과이고 **한도는 자정에 리셋**되므로
같은 날 재시도는 몇 번을 해도 같은 코드를 받는다(``kma/_http.py``).

**무엇을 아끼는가 — 정확히.** 처음에 이 자리에 "요청이 네 배로 나간다"고 적었다.
**그것이 틀렸다**(적대 리뷰 지적). 쿼터가 소진된 뒤의 재시도는 **첫 격자에서
즉사한다** — 당시 KMA 격자 루프(2026-10-01 ADR-104로 Map에서 제거)는
항상 ``grids[0]``부터 다시 시작하고
(성공 cursor는 루프 완주 뒤에만 전진한다) 그 첫 호출이 곧바로 code 22를 받는다.
그래서 재시도 3회가 사는 것은 순회 3벌이 아니라 **요청 3건**이다. 실제로 아끼는
것은 이것이다:

- 성공할 수 없는 upstream 요청 **3건** (그날 이미 넘긴 한도를 더 넘긴다)
- step backoff **420초**(60+120+240)와 그동안의 **큐 슬롯 점유 3회**
- 실패 attempt 기록 3건 — 사후 판독에서 원인 하나가 넷으로 보이던 것

요청 수가 네 배가 되는 것은 순회 **도중** 나는 *재시도 가능한* 실패(H45가 겨냥한
쪽)이고, 이 모듈은 그쪽을 건드리지 않는다.

**HTTP 429는 여기서 제외한다.** 초·분 단위 throttle은 60초 뒤 재시도가 거의 확실히
성공하는데, 이 저장소 schedule 다수가 **월 1회**다 — 429 한 번에 재시도를 끄면 그
asset은 **한 달** 갱신되지 않는다. provider lib들이 429와 resultCode 22에 같은
``failure_kind="rate_limit"``를 붙이므로(visitkorea·mcst·krforest 실측) 분류
문자열만으로는 둘을 가를 수 없고, 대신 예외가 들고 있는 HTTP 상태를 본다.

**``failure_kind``가 없는 provider가 절반이다.** 그 속성을 예외에 붙이는 lib은
kma·krforest·visitkorea·kasi·khoa·mcst·enckc·krbluelink·knps이고
airkorea·datagokr·krairport·krex·opinet·krheritage·mois·vworld는 붙이지 않는다
(knps는 붙이지만 쿼터 분류는 쓰지 않는다 — network/auth 등만 단다).
그래서 속성 하나에만 걸면 그 provider들에서 **한 번도 발화하지 않는다**(종전에는
가장 좁은 분모인 에어코리아 500/일이 그 예였다 — 2026-10-01 ADR-105로 Map은 에어코리아를
부르지 않는다, ``docs/etl/upstream-quota.md``). 그 구멍을
:data:`QUOTA_EXCEPTION_TYPES`(예외 타입)와 :data:`RESULT_CODE_QUOTA_ATTRIBUTES`(datagokr·
krheritage·mois의 결과 코드 ``22``, 2026-11-24)가 메운다.

**이 기제가 실재한다는 근거.** Dagster 1.13.18 ``_core/execution/plan/utils.py``의
``op_execution_error_boundary``가 그 자리다::

    if retry_policy:
        # if Failure with allow_retries set to false, disregard retry policy and raise
        if isinstance(e, Failure) and not e.allow_retries:
            raise e
        raise RetryRequestedFromPolicy(...)

즉 ``allow_retries=False``가 ``RetryPolicy``를 **이긴다**. 그 위의
``except DagsterError as de: raise de``가 먼저 잡지도 않는다 — ``Failure``의 MRO는
``(Failure, Exception, BaseException, object)``라 ``DagsterError``가 아니다(실측).
그리고 그 경계가 asset 본문을 감싼다: ``plan/compute.py``가 사용자 generator를
``iterate_with_context(lambda: op_execution_error_boundary(...), ...)``로 돌린다.
async asset은 ``gen_from_async_gen``을 한 겹 지나지만 같은 경계 안이다.

따라서 **그냥 ``Failure``를 던지는 것으로는 부족하다.** ``allow_retries``의 기본값은
``True``이므로 그때는 정책이 그대로 세 번 더 돌린다.

run 수준 재시도는 별개 축인데 이 배포에는 없다 — ``docker/dagster.yaml``에
``run_retries`` 블록이 없고 ``run_monitoring.max_resume_run_attempts``는 0이다.

**분류를 문자열에서 되찾지 않는다.** asset 경계는 provider 예외를
``ProviderDatasetRefreshFailure``로 감싸면서 ``failure_kind``를 메시지 문자열로
녹인다. 그러나 그 자리는 ``raise failure from cause``이므로 원 예외가
``__cause__``에 남는다. 여기서는 그 연쇄를 걷는다.
"""

from __future__ import annotations

from typing import Final

from kortravelmap.providers.kor_travel_transport import (
    TransportExportContractError,
    TransportExportFailure,
)

from dagster import Failure

from .transport_http_metrics import transport_http_metadata
from .upstream_requests import (
    UPSTREAM_REQUESTS_METADATA_KEY,
    observed_upstream_requests,
)
from .upstream_retry import NONRETRYABLE_FAILURE_KINDS

__all__ = [
    "QUOTA_EXCEPTION_TYPES",
    "provider_schema_drift_cause",
    "quota_exhaustion_cause",
    "raise_terminal_if_provider_schema_drift",
    "raise_terminal_if_quota_exhausted",
    "raise_terminal_if_transport_unrecoverable",
]

#: HTTP 상태를 실어 나르는 속성 이름 — provider lib마다 다르다(실측: visitkorea 등은
#: ``status_code``, 일부는 ``http_status``).
_HTTP_STATUS_ATTRIBUTES: Final[tuple[str, ...]] = ("status_code", "http_status")

#: ``failure_kind``를 붙이지 않는 lib의 쿼터 예외 — ``(top-level 모듈, 클래스 이름)``.
#:
#: 모듈까지 함께 보는 이유는 이름이 겹치기 때문이다(krheritage의 ``RateLimitError``는
#: 한 단어짜리 이름이다). 클래스를 직접 import하지 않는 이유는 이 판정이 **실패
#: 경로에서만** 돌기 때문이다 — 여기서 provider 패키지를 import하면 실패 원인 규명이
#: import 오류로 바뀔 수 있다. 실물 lib과의 계약은 contract 테스트가 고정한다.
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

#: data.go.kr 공통 오류 코드 중 **일일 한도 초과**
#: (``LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR``). 같은 코드를 krforest
#: (``_http.py``의 ``code == "22"``)·kma(``resultCode 22``)가 이미 쿼터로 읽는다.
DATA_GO_KR_QUOTA_RESULT_CODES: Final[frozenset[str]] = frozenset({"22"})

#: 같은 오류의 메시지 토큰. 게이트웨이가 ``cmmMsgHeader.returnAuthMsg``에 이 문자열을 싣는다.
_DATA_GO_KR_QUOTA_MESSAGE_TOKEN: Final[str] = "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS"

#: ``failure_kind``를 붙이지 않는 lib이 결과 코드를 싣는 속성 — ``top-level 모듈 → 속성 이름``.
#:
#: 2026-11-24(감사 §1.3 P1) provider 소스로 확인한 사실(핀 SHA 기준):
#:
#: - ``datagokr`` — ``ApiErrorResponse.code``. ``services/openapi.py``·``standard.py``의
#:   ``_raise_for_error``가 header ``resultCode``/``returnReasonCode``를 그대로 싣는다.
#:   HTTP 오류는 ``TransportError.status_code``(429는 아래에서 따로 거른다).
#: - ``krheritage`` — ``ApiErrorResponse.code``. ``services/_payload.py``가
#:   ``cmmMsgHeader.returnReasonCode``(없으면 ``returnAuthMsg``)를 싣는다. 종전 주석의
#:   "krheritage는 쿼터 소진을 알려 주지 않는다"는 ``RateLimitError``만 본 판단이었다 —
#:   data.go.kr 게이트웨이 경로(행사 ``by_month``)는 이 봉투로 22를 준다.
#: - ``mois`` — ``MoisError.result_code``. ``parser.py``의 ``_raise_for_result``가 22를
#:   ``MoisRequestError``로 던진다(인증 20·21·30~33, 서버 04·99와 구분된다).
#:
#: 셋 다 provider를 고치지 않고 판정할 수 있다 — 신호(코드·메시지)는 이미 예외에 있고, 빠져
#: 있던 것은 Map 쪽 분류였다. 모듈을 한정하는 이유는 ``code``가 흔한 속성 이름이라서다.
RESULT_CODE_QUOTA_ATTRIBUTES: Final[dict[str, str]] = {
    "datagokr": "code",
    "krheritage": "code",
    "mois": "result_code",
}


def _http_status(exc: BaseException) -> int | None:
    """예외가 들고 있는 HTTP 상태. 없으면 ``None``."""

    for name in _HTTP_STATUS_ATTRIBUTES:
        value = getattr(exc, name, None)
        if isinstance(value, int):
            return value
    return None


def _declares_quota_identity(exc: BaseException) -> bool:
    """``(모듈, 클래스)`` 선언 집합에 걸리는가 — MRO 전체를 본다."""

    for klass in type(exc).__mro__:
        module = getattr(klass, "__module__", "").split(".", 1)[0]
        if (module, klass.__name__) in QUOTA_EXCEPTION_TYPES:
            return True
    return False


def _declares_quota_result_code(exc: BaseException) -> bool:
    """``failure_kind`` 없는 lib(datagokr·krheritage·mois)의 결과 코드가 일일 한도 초과인가."""

    module = type(exc).__module__.split(".", 1)[0]
    attribute = RESULT_CODE_QUOTA_ATTRIBUTES.get(module)
    if attribute is None:
        return False
    code = getattr(exc, attribute, None)
    if code is not None and str(code).strip() in DATA_GO_KR_QUOTA_RESULT_CODES:
        return True
    return _DATA_GO_KR_QUOTA_MESSAGE_TOKEN in str(exc).upper()


def _is_daily_quota_exhaustion(exc: BaseException) -> bool:
    """이 예외가 **다음 창까지 회복되지 않는** 한도 초과인가.

    HTTP 429는 아니다 — 초·분 단위로 풀리고, 이 저장소 schedule의 다수가 월 1회라
    거기서 재시도를 끄면 한 달을 잃는다.
    """

    if _http_status(exc) == 429:
        return False
    if getattr(exc, "failure_kind", None) in NONRETRYABLE_FAILURE_KINDS:
        return True
    return _declares_quota_identity(exc) or _declares_quota_result_code(exc)


def quota_exhaustion_cause(exc: BaseException) -> BaseException | None:
    """예외 연쇄에서 일일 쿼터 소진을 뜻하는 원 예외를 찾는다.

    ``__cause__``(명시적 ``raise ... from``)를 먼저 보고 없으면
    ``__context__``(암묵 연쇄)를 따라간다. 순환 연쇄에서 멈추도록 방문한 예외를
    기억한다 — 이 함수는 실패 경로에서만 도므로 여기서 무한 루프를 내면 원인 규명
    자체가 불가능해진다.
    """

    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if _is_daily_quota_exhaustion(current):
            return current
        current = current.__cause__ or current.__context__
    return None


def raise_terminal_if_quota_exhausted(exc: BaseException) -> None:
    """일일 쿼터 소진이면 step 재시도를 끈 :class:`dagster.Failure`로 바꿔 던진다.

    아니면 **아무것도 하지 않는다** — 호출자가 원 예외를 그대로 재던져 기존 실패
    분류 경로를 탄다. 간헐 장애와 HTTP 429의 재시도는 그대로 남는다.
    """

    cause = quota_exhaustion_cause(exc)
    if cause is None:
        return
    failure_kind = str(getattr(cause, "failure_kind", "") or "unclassified")
    # 실패한 step은 output을 내지 않으므로 `add_output_metadata`로 실은 분자가
    # 사라진다. 하필 **쿼터 소진이야말로** "얼마나 쓰고 죽었나"를 알아야 하는
    # 실패다. Failure metadata는 output이 아니라 실패 이벤트에 붙으므로 남는다.
    observed = observed_upstream_requests()
    spend: dict[str, str] = (
        {} if observed is None else {UPSTREAM_REQUESTS_METADATA_KEY: str(observed)}
    )
    raise Failure(
        description=(
            f"upstream 일일 쿼터 소진({failure_kind}) — step 재시도를 끈다. "
            "한도는 다음 창(data.go.kr은 자정 KST)에서 리셋되므로 같은 run 안의 "
            "재시도는 성공할 수 없고 요청만 더 쓴다. 다음 schedule이 다시 온다. "
            f"원 예외: {type(cause).__name__}: {cause}"
        ),
        metadata={
            "failure_kind": failure_kind,
            "provider_error": type(cause).__name__,
            "provider_module": type(cause).__module__.split(".", 1)[0],
            "step_retries_suppressed": "true",
            **spend,
        },
        allow_retries=False,
    ) from exc


def raise_terminal_if_transport_unrecoverable(exc: BaseException) -> None:
    """kor-travel-transport 실패 중 기다려도 풀리지 않는 것이면 step 재시도를 끈다.

    ``FEATURE_LOAD_RETRY_POLICY``는 쿼터 말고는 모든 예외를 다시 돈다. 그런데 404(token·peer 주소·
    버전), 0건, 계약 위반, JSON이 아닌 본문은 60초 뒤에도 같다 — 같은 export를 세 번 더 부를 뿐이다.
    ``retryable=False``인 transport 예외만 :class:`dagster.Failure` ``allow_retries=False``로
    바꾼다. retryable인 transport 예외(code 없는 503, 근거 수집이 현재가 아니라는 code 503,
    경합 503, 근거 불일치)와 그 밖의 예외는 그대로 둔다 — feature 적재는 step
    재시도(60·180·420초)를 쓴다.

    Failure metadata에는 이 경계에서 잰 transport 요청 계측(``transport_http_*``·
    ``transport_server_*``)도 싣는다 — 실패한 step은 output metadata를 남기지 않는다.
    """

    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, TransportExportFailure | TransportExportContractError):
            if current.retryable:
                return
            metadata: dict[str, str | float] = {
                "failure_kind": current.failure_kind,
                "provider_error": type(current).__name__,
                "step_retries_suppressed": "true",
            }
            # 503 problem ``code``·``Retry-After``(transport 2026-11-24 계약). 없으면 싣지 않는다.
            code = getattr(current, "code", None)
            if isinstance(code, str):
                metadata["transport_problem_code"] = code
            retry_after = getattr(current, "retry_after", None)
            if isinstance(retry_after, int | float) and not isinstance(retry_after, bool):
                metadata["transport_retry_after_seconds"] = float(retry_after)
            for key, value in transport_http_metadata().items():
                metadata.setdefault(key, value)
            raise Failure(
                description=(
                    f"kor-travel-transport 실패({current.failure_kind}) — 기다려도 풀리지 "
                    "않으므로 step 재시도를 끈다. "
                    f"원 예외: {type(current).__name__}: {current}"
                ),
                metadata=metadata,
                allow_retries=False,
            ) from current
        # ``__cause__``(명시적 ``raise ... from``)만 따른다. ``__context__``는 처리 중에 난
        # **다른** 실패라 그 원인이 아니다 — 따라가면 무관한 실패가 terminal이 된다.
        current = current.__cause__


def provider_schema_drift_cause(exc: BaseException) -> BaseException | None:
    """예외 사슬(``__cause__``·``__context__``)에서 provider 형식 변경(schema drift) 오류를 찾는다.

    2026-12-03 provider 일괄 drift guard 판정이다. 다음 중 하나면 형식 변경이다.

    - ``result_code == "SCHEMA_DRIFT"`` — visitkorea·mcst.
    - 클래스 이름이 ``…SchemaDriftError``이고 ``retryable``이 ``True``가 아니다 — khoa·knps·
      krforest·krheritage·mois·datagokr. krheritage처럼 ``retryable`` 속성이 아예 없는 lib도
      있어 "``True``가 아님"으로 본다(라이브러리 문서가 모두 "재시도 근거가 아니다"라고 적는다).

    ``__context__``도 따른다(:func:`quota_exhaustion_cause`와 같다) — fetcher가 drift를 잡고 다른
    예외(snapshot 불완전 등)로 바꿔 던져도 원인은 같은 형식 변경이다.
    """

    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if getattr(current, "result_code", None) == "SCHEMA_DRIFT":
            return current
        if type(current).__name__.endswith("SchemaDriftError") and (
            getattr(current, "retryable", None) is not True
        ):
            return current
        current = current.__cause__ or current.__context__
    return None


def raise_terminal_if_provider_schema_drift(exc: BaseException) -> None:
    """provider 원천 형식 변경이면 step 재시도를 끈 :class:`dagster.Failure`로 바꿔 던진다.

    ``FEATURE_LOAD_RETRY_POLICY``(최대 3회)는 쿼터·transport 말고는 모든 예외를 다시 돈다. 형식
    변경은 같은 응답을 다시 받아도 같다 — 재시도는 원천 호출(과 일일 한도)만 세 배로 쓴다. 아니면
    **아무것도 하지 않는다** — 호출자가 원 예외를 그대로 재던진다.
    """

    cause = provider_schema_drift_cause(exc)
    if cause is None:
        return
    observed = observed_upstream_requests()
    spend: dict[str, str] = (
        {} if observed is None else {UPSTREAM_REQUESTS_METADATA_KEY: str(observed)}
    )
    raise Failure(
        description=(
            "provider 원천 형식 변경(schema drift) — 같은 응답을 다시 받아도 같으므로 "
            "step 재시도를 끈다. 라이브러리 alias 표를 원천에 맞추고 핀을 올려야 풀린다. "
            f"원 예외: {type(cause).__name__}: {cause}"
        ),
        metadata={
            "failure_kind": "schema_drift",
            "provider_error": type(cause).__name__,
            "provider_module": type(cause).__module__.split(".", 1)[0],
            "step_retries_suppressed": "true",
            **spend,
        },
        allow_retries=False,
    ) from exc
