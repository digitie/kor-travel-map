"""``PlaceVisitorSupplement`` — 원천 방문 안내를 덮지 않는 보조 안내 목록의 항목(ADR-131·ADR-133).

``PlaceVisitorInfo``(ADR-126)는 장소의 **대표** 원천이 소유한다. 그 옆에 다른 출처의 안내를
**별도 항목**으로 싣는다 — 공개 상세의 ``visitor_info_supplements``. 항목은 ``source``로 갈리는
판별 union이다:

- ``source="wikipedia"`` — :class:`WikipediaVisitorSupplement`. 한국어 위키백과 문서 도입부 평문
  발췌(CC BY-SA 4.0). 저장은 Feature 밖 파생 표(``feature.place_wikipedia_matches.summary``).
- ``source="provider"`` — :class:`ProviderVisitorSupplement`. 대표가 아닌 provider 원천이 보낸
  방문 안내(ADR-133 결정 3 — 공공누리 원천). 저장은 원천별 보조 관측
  (``feature.feature_secondary_source_fields``), 읽기는 ``infra.secondary_visitor_repo``
  (``T-SECONDARY-VISITOR-INFO``).

원칙
----
- 본문은 원문이다(요약·재작성·번역 없음). 위키백과는 상한을 넘으면 자르고 ``truncated_fields``에
  남긴다 — "더 보기"는 원문 링크로 보낸다.
- 위키백과 라이선스는 공공누리(``ContentLicense``, 이미지 전용)와 다른 **텍스트 라이선스**
  :class:`TextContentLicense`다. 소비자는 모르는 ``source``·``license.kind``면 그 항목을 표시하지
  않는다(fail-closed) — 목록 전체가 아니라 그 항목만 버린다.
- CC BY-SA 4.0 의무: 표시할 때 출처 문구(``attribution`` — 변경 표시 "문서 도입부 발췌(평문)" 포함)·
  **보여 준 판** 링크(``revision_url``)·라이선스 링크(``license.url``)를 함께 보인다. 본문을 고쳐
  쓰거나 다른 글과 한 문단으로 섞지 않는다.
- 이미지(Commons)는 담지 않는다(파일마다 라이선스가 달라 후속).
"""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    model_validator,
)

from .visitor_info import DESCRIPTION_MAX, SHORT_TEXT_MAX, PlaceVisitorInfo

__all__ = [
    "CC_BY_SA_4_0_URL",
    "KO_WIKIPEDIA_URL_PATTERN",
    "WIKIPEDIA_EXCERPT_NOTE",
    "PlaceVisitorSupplement",
    "ProviderVisitorSupplement",
    "TextContentLicense",
    "TextLicenseKind",
    "VisitorSupplementTextField",
    "WikipediaVisitorSupplement",
    "cc_by_sa_4_0_license",
    "wikipedia_attribution",
]

CC_BY_SA_4_0_URL: Final = "https://creativecommons.org/licenses/by-sa/4.0/deed.ko"
"""CC BY-SA 4.0 라이선스 원문(한국어 요약) 링크 — 표시할 때 함께 건다."""

KO_WIKIPEDIA_URL_PATTERN: Final = r"^https://ko\.wikipedia\.org/\S+$"
"""위키백과 항목의 문서·판 링크 — 한국어 위키백과 https 호스트만(DB CHECK도 같은 호스트)."""

WIKIPEDIA_EXCERPT_NOTE: Final = "문서 도입부 발췌(평문)"
"""CC BY-SA 변경 표시 — 문서 전체가 아니라 도입부를 평문으로 옮긴 발췌다."""

_Url = Annotated[str, Field(min_length=8, max_length=2048, pattern=r"^https://\S+$")]
_WikipediaUrl = Annotated[
    str, Field(min_length=26, max_length=2048, pattern=KO_WIKIPEDIA_URL_PATTERN)
]
_ShortText = Annotated[str, Field(min_length=1, max_length=SHORT_TEXT_MAX)]

TextLicenseKind = Literal["cc_by_sa_4_0"]
"""텍스트 라이선스 종류. 값이 늘 수 있다 — 소비자는 모르는 값이면 그 항목을 표시하지 않는다."""

VisitorSupplementTextField = Literal["description"]
"""잘림 표시 대상 칸."""


class TextContentLicense(BaseModel):
    """보조 안내 본문의 이용 조건(공공누리 아닌 텍스트 라이선스).

    CC BY-SA 4.0은 저작자 표시(``attribution_required``)와 동일조건변경허락(``share_alike``)을
    요구하고, 변경·상업 이용은 허용한다. 값은 ``kind``에서 결정된다 — 서로 어긋나면 거부한다.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: TextLicenseKind = Field(description="라이선스 종류(모르는 값이면 표시하지 않는다).")
    name: _ShortText = Field(description="사람이 읽는 라이선스 이름(예: CC BY-SA 4.0).")
    url: _Url = Field(description="라이선스 원문 링크 — 표시할 때 반드시 함께 건다.")
    attribution_required: bool = Field(description="저작자(출처) 표시 의무.")
    share_alike: bool = Field(description="동일조건변경허락 — 고친 글도 같은 라이선스로만 배포.")
    derivatives_allowed: bool = Field(description="변경 허용(동일조건 아래).")
    commercial_allowed: bool = Field(description="상업적 이용 허용.")

    @model_validator(mode="after")
    def _consistent_with_kind(self) -> Self:
        expected = (True, True, True, True)
        actual = (
            self.attribution_required,
            self.share_alike,
            self.derivatives_allowed,
            self.commercial_allowed,
        )
        if self.kind == "cc_by_sa_4_0" and actual != expected:
            raise ValueError("CC BY-SA 4.0 조건 값이 라이선스 종류와 맞지 않는다")
        return self


def cc_by_sa_4_0_license() -> TextContentLicense:
    """CC BY-SA 4.0 :class:`TextContentLicense`."""
    return TextContentLicense(
        kind="cc_by_sa_4_0",
        name="CC BY-SA 4.0",
        url=CC_BY_SA_4_0_URL,
        attribution_required=True,
        share_alike=True,
        derivatives_allowed=True,
        commercial_allowed=True,
    )


def wikipedia_attribution(title: str) -> str:
    """출처 표시 문구(변경 표시 포함).

    ``위키백과 '<제목>' 문서 도입부 발췌(평문) · CC BY-SA 4.0``.
    """
    return f"위키백과 '{title}' {WIKIPEDIA_EXCERPT_NOTE} · CC BY-SA 4.0"


class WikipediaVisitorSupplement(BaseModel):
    """보조 안내 1건 — 한국어 위키백과 문서 도입부 평문 발췌(원문 그대로)와 출처·라이선스.

    소비자 규칙: 원천 ``visitor_info.description``이 있으면 그것이 소개이고 이 안내는 별도 칸으로만
    보인다(한 문단으로 합치지 않는다). 출처 링크는 **보여 준 판**(``revision_url``)으로 건다.
    모르는 ``license.kind``는 표시하지 않는다.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["wikipedia"] = Field(description="판별자 — 한국어 위키백과.")
    language: Literal["ko"] = Field(default="ko", description="문서 언어.")
    title: _ShortText = Field(description="위키백과 문서 제목.")
    source_url: _WikipediaUrl = Field(description="문서 URL(최신판, ko.wikipedia.org).")
    revision_id: Annotated[int, Field(ge=1)] = Field(description="보여 주는 판의 개정 번호.")
    revision_url: _WikipediaUrl = Field(
        description="보여 주는 판 영구 링크(``?oldid=``) — 출처 링크는 이것으로 건다."
    )
    revision_timestamp: AwareDatetime = Field(
        description=(
            "보여 주는 판의 편집 시각(위키백과 값). Map은 정해진 시간 이상 묵은 판만 싣는다."
        )
    )
    wikidata_id: Annotated[str, Field(pattern=r"^Q[1-9][0-9]{0,11}$")] = Field(
        description="매칭에 쓴 Wikidata 항목 QID."
    )
    attribution: _ShortText = Field(
        description="출처 표시 문구(변경 표시 \"문서 도입부 발췌(평문)\" 포함) — 그대로 표시한다."
    )
    license: TextContentLicense
    description: Annotated[str, Field(min_length=1, max_length=DESCRIPTION_MAX)] = Field(
        description=(
            "문서 도입부 평문 원문(요약·재작성·번역 없음). 길이는 유니코드 코드포인트 수로 센다."
        )
    )
    truncated_fields: list[VisitorSupplementTextField] = Field(
        default_factory=list,
        max_length=1,
        description="상한(8,000자)에서 잘린 칸. 비어 있지 않으면 \"더 보기\"는 원문 링크로.",
    )
    retrieved_at: AwareDatetime = Field(description="Map이 이 판을 받은 시각.")

    @model_validator(mode="wrap")
    @classmethod
    def _cut_description(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        """소개 단락이 상한을 넘으면 자르고 ``truncated_fields``에 남긴다(유일한 자르는 곳)."""
        if isinstance(data, dict):
            description = data.get("description")
            if isinstance(description, str) and len(description) > DESCRIPTION_MAX:
                marked = list(data.get("truncated_fields") or [])
                if "description" not in marked:
                    marked.append("description")
                data = {
                    **data,
                    "description": description[:DESCRIPTION_MAX],
                    "truncated_fields": marked,
                }
        return handler(data)


class ProviderVisitorSupplement(BaseModel):
    """대표가 아닌 provider 원천의 방문 안내 1건(ADR-133 결정 3 — 공공누리 원천).

    한 place에 원천이 여럿이면 대표 원천의 안내만 ``visitor_info``이고, 다른 원천의 안내는 기관·
    출처·라이선스가 달라 한 문서로 합치지 않고 이 항목으로 따로 싣는다. 원천은
    ``visitor_info.source``, 출처 문구는 ``visitor_info.attribution``(그대로 표시), 이미지 이용
    조건은 이미지마다 ``ContentLicense``(공공누리)다. Map은 그 원천이 지금도 primary로 붙어 있고
    철회되지 않았으며 dataset이 활성일 때만 싣는다(``infra.secondary_visitor_repo``).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["provider"] = Field(description="판별자 — 대표가 아닌 provider 원천.")
    visitor_info: PlaceVisitorInfo = Field(
        description="그 원천의 방문 안내(원천 소유 규칙·잘림 표시는 ``visitor_info``와 같다)."
    )


PlaceVisitorSupplement = Annotated[
    WikipediaVisitorSupplement | ProviderVisitorSupplement,
    Field(discriminator="source"),
]
"""``visitor_info_supplements`` 항목 — ``source`` 판별 union(모르는 값은 표시하지 않는다)."""
