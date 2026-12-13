"""공통 REST response envelope helper (ADR-048/T-216)."""

from __future__ import annotations

from time import perf_counter
from typing import Literal
from uuid import uuid4

from fastapi import Request
from kortravelcommon.ops.request_id import current_request_id
from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "ClusterMeta",
    "ClusterUnit",
    "FeatureMatchMeta",
    "Meta",
    "PageMeta",
    "ProblemDetail",
    "ProblemDetailError",
    "duration_ms",
    "make_meta",
    "request_id",
]


class PageMeta(BaseModel):
    """Cursor pagination metadata.

    ``next_cursor``는 페이지가 끝났을 때도 ``null``로 항상 직렬화한다.
    """

    model_config = ConfigDict(extra="forbid")

    page_size: int
    next_cursor: str | None = None
    total: int | None = None


ClusterUnit = Literal["sido", "sigungu", "eupmyeondong"]


class ClusterMeta(BaseModel):
    """Map clustering metadata."""

    model_config = ConfigDict(extra="forbid")

    cluster_unit: ClusterUnit = Field(
        description="현재 응답의 행정구역 cluster 단위.",
    )
    drill_down_unit: ClusterUnit | None = Field(
        description=(
            "한 단계 확대 시 요청할 다음 cluster_unit. eupmyeondong 다음은 "
            "개별 feature이므로 null."
        ),
    )


class FeatureMatchMeta(BaseModel):
    """적용한 선택자 echo(ADR-134).

    요청의 ``match``·``exclude``를 **중복 제거하고 코드포인트 순으로 정렬한 원문 그대로**
    담는다. 이 정규화는 계약이다 — 소비자는 보낸 선택자와 집합으로 비교해 다르면 결과를 쓰지
    않는다.
    """

    model_config = ConfigDict(extra="forbid")

    match: list[str] = Field(description="적용한 포함 선택자(중복 제거·코드포인트 순, 원문).")
    exclude: list[str] = Field(description="적용한 제외 선택자(중복 제거·코드포인트 순, 원문).")


class Meta(BaseModel):
    """전 REST 표면에서 공유하는 성공 응답 metadata."""

    model_config = ConfigDict(extra="forbid")

    duration_ms: int
    request_id: str = Field(default="", description="X-Request-ID와 같은 요청 ID.")
    page: PageMeta | None = None
    cluster: ClusterMeta | None = None
    # 값이 없으면 키 자체를 내지 않는다 — 선택자를 안 보낸 요청과 다른 모든 표면의 응답 bytes가
    # 이 필드 도입 전과 같다(다른 None 필드의 직렬화는 바꾸지 않는다).
    feature_match: FeatureMatchMeta | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "적용한 선택자 echo(ADR-134). `match`나 `exclude`를 보낸 요청에서만 있다(현재 "
            "`GET /v1/features/in-bounds`). 그 밖에는 키 자체가 없다."
        ),
    )


class ProblemDetailError(BaseModel):
    """RFC7807 problem 본문 ``errors`` 항목 (필드 단위 오류).

    §1.5 산문 계약은 ``{field, message}``를 정의하지만, 검증 실패(422)는 pydantic
    원본 오류(``loc``/``msg``/``type`` 등)를 그대로 싣는다. 두 형태를 모두 허용하도록
    추가 키를 열어 둔다(``extra='allow'``).
    """

    model_config = ConfigDict(extra="allow")

    field: str | None = Field(default=None, description="오류가 발생한 입력 필드.")
    message: str | None = Field(default=None, description="사람이 읽는 오류 메시지.")


class ProblemDetail(BaseModel):
    """RFC7807 ``application/problem+json`` 에러 본문 (중앙 핸들러 정본, §1.5).

    중앙 예외 핸들러(`app._error_response`)가 모든 4xx/5xx를 이 형식으로 통일한다.
    ``code``·``request_id``는 소비자 파싱 위치 고정용 top-level 확장 멤버다.
    """

    model_config = ConfigDict(extra="allow")

    type: str = Field(
        description="오류 유형 URI. 예: https://kor-travel-map/errors/not-found",
    )
    title: str = Field(description="사람이 읽는 짧은 요약(= detail).")
    status: int = Field(description="HTTP 상태 코드.")
    detail: str = Field(description="이 발생 건에 대한 사람이 읽는 설명.")
    code: str = Field(description="기계 판독용 오류 코드(§4 enum 확장). 예: NOT_FOUND.")
    request_id: str = Field(
        description="요청 상관추적 ID(`X-Request-ID`/`meta.request_id`와 동일).",
    )
    errors: list[ProblemDetailError] = Field(
        default_factory=list,
        description="필드 단위 검증 오류 목록(검증 실패 시 비어 있지 않다).",
    )


def request_id(request: Request) -> str:
    """현재 요청의 요청 ID(common ``RequestIdMiddleware``가 정한 값).

    미들웨어가 ``request.state.request_id``에 둔 값을 쓴다. 미들웨어 없이 조립한 시험 app처럼 값이
    없으면 서버가 새로 발급한다 — 수신 ``X-Request-ID`` header를 여기서 믿지 않는다(설계 §9.1, 믿을
    peer 판정은 미들웨어 한 곳).
    """

    value = getattr(request.state, "request_id", None)
    if isinstance(value, str) and value:
        return value
    value = current_request_id() or str(uuid4())
    request.state.request_id = value
    return value


def duration_ms(started_at: float) -> int:
    """Return elapsed milliseconds from ``perf_counter`` start."""

    return max(0, int((perf_counter() - started_at) * 1000))


def make_meta(
    request: Request | None = None,
    *,
    started_at: float,
    page_size: int | None = None,
    next_cursor: str | None = None,
    total: int | None = None,
    cluster_unit: ClusterUnit | None = None,
    cluster_drill_down_unit: ClusterUnit | None = None,
    feature_match: FeatureMatchMeta | None = None,
) -> Meta:
    """Build common response ``meta``.

    Page metadata is emitted only when ``page_size`` is provided.
    """

    return Meta(
        duration_ms=duration_ms(started_at),
        request_id=(
            request_id(request)
            if request is not None
            else (current_request_id() or "")
        ),
        page=(
            PageMeta(page_size=page_size, next_cursor=next_cursor, total=total)
            if page_size is not None
            else None
        ),
        cluster=ClusterMeta(
            cluster_unit=cluster_unit,
            drill_down_unit=cluster_drill_down_unit,
        )
        if cluster_unit is not None
        else None,
        feature_match=feature_match,
    )
