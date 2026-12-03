"""``PlaceVisitorInfo`` — place 방문 안내(이용시간·휴무·주차·요금·이미지·무장애).

원천마다 이름이 다른 방문 안내 필드를 **한 typed 모델**로 모은다(ADR-018 — 자유 dict 금지).
저장 위치는 ``PlaceDetail.facility_info["visitor_info"]``이고, ``PlaceDetail``이 그 키를 이 모델로
검증·정규화한다. 그래서 DB 컬럼·DB 쪽 protocol 함수는 바뀌지 않는다(``facility_info``는 통째
jsonb다) — ADR-126.

원칙
----
- 원천 문장은 **가공하지 않는다**. 태그·공백만 걷은 원문 그대로 둔다(요약·번역·재작성 없음).
- 이미지는 원본 URL만 참조하고 라이선스를 이미지마다 남긴다. 이용 조건을 확인할 수 없는
  이미지는 ``images``에 **담지 않는다**(fail-closed). 공공누리 제3·4유형은 변경 금지라
  ``derivatives_allowed=False``다 — 표시하는 쪽은 크롭·필터·썸네일 재생성을 하지 않는다.
- 예외(ADR-126 개정 2026-11-29, 내부 테스트 단계 한정): 유형을 확인하지 못한
  국가유산 이미지는 설정 ``KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES``가 켜져
  있을 때만 별도 목록 ``unverified_images``에 원천 코드 원값과 함께 담는다.
  ``images``의 불변식(유형 확인)은 그대로다.
- 출처(``attribution``)는 원천 기관명이다. 화면은 이것을 그대로 표시한다.
- **상한을 넘는 원문은 이 모델이 자르고, 자른 자리를 ``truncated_fields``에 남긴다.** 자르는
  곳이 여기 하나라 provider마다 몰래 자르는 일이 없다 — 소비자는 그 목록으로 "더 보기"·원문
  링크를 판단한다(ADR-126 개정 2026-11-29).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Annotated, Any, ClassVar, Final, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    ValidationError,
    model_validator,
)

__all__ = [
    "DESCRIPTION_MAX",
    "SHORT_TEXT_MAX",
    "VISITOR_INFO_KEY",
    "AccessibilityGroup",
    "AccessibilityNote",
    "BeachProfile",
    "ContentLicense",
    "FeeAudience",
    "PlaceFee",
    "PlaceImage",
    "PlaceVisitorInfo",
    "VisitorInfoFreshness",
    "VisitorInfoSection",
    "UnverifiedPlaceImage",
    "VisitorInfoSource",
    "VisitorInfoTextField",
    "kogl_license",
]

VISITOR_INFO_KEY = "visitor_info"
"""``PlaceDetail.facility_info`` 안에서 이 모델이 사는 키."""

DESCRIPTION_MAX: Final = 8000
"""소개문(``description``) 상한(글자)."""
SHORT_TEXT_MAX: Final = 2000
"""그 밖의 원문 한 칸 상한(글자)."""

_Text = Annotated[str, Field(min_length=1, max_length=DESCRIPTION_MAX)]
_ShortText = Annotated[str, Field(min_length=1, max_length=SHORT_TEXT_MAX)]


def _cut_long_text(data: Any, fields: tuple[str, ...], limit: int) -> tuple[Any, list[str]]:
    """``data``(dict 입력)의 ``fields`` 중 ``limit``을 넘는 문자열을 자른다 → (새 입력, 자른 칸).

    모델 인스턴스·dict 아닌 입력은 그대로 둔다(이미 검증됐다).
    """
    if not isinstance(data, Mapping):
        return data, []
    cut = [
        name
        for name in fields
        if isinstance(data.get(name), str) and len(data[name]) > limit
    ]
    if not cut:
        return data, []
    return {**data, **{name: data[name][:limit] for name in cut}}, cut


class _CutsLongText(BaseModel):
    """상한을 넘는 원문을 잘라 받고, 잘랐는지를 비공개로 기억하는 중첩 모델 바탕.

    중첩 모델(이미지 이름·무장애 문구)은 provider가 직접 만든다. 자른 사실은
    부모 :class:`PlaceVisitorInfo`가 읽어 ``truncated_fields``에 그 묶음 이름으로 남긴다.
    """

    _LONG_TEXT_FIELDS: ClassVar[tuple[str, ...]] = ()
    _truncated: bool = PrivateAttr(default=False)

    @model_validator(mode="wrap")
    @classmethod
    def _cut_over_limit(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        data, cut = _cut_long_text(data, cls._LONG_TEXT_FIELDS, SHORT_TEXT_MAX)
        model = handler(data)
        if cut:
            model._truncated = True
        return model

    @property
    def was_truncated(self) -> bool:
        """이 객체를 만들 때 상한을 넘는 원문을 잘랐는가(저장값에서 되읽으면 ``False``)."""
        return self._truncated
_Url = Annotated[str, Field(min_length=8, max_length=2048, pattern=r"^https?://\S+$")]

VisitorInfoSource = Literal[
    "tourapi",
    "krheritage",
    "datagokr_museum",
    "krforest_recreation_forest",
    "mof_beach",
    "tourapi_photo_gallery",
    "gocamping",
]
"""방문 안내를 만든 원천(한 place에 한 원천 — primary provider).

``mof_beach`` — 해양수산부 해수욕장정보(data.go.kr 15058519, ADR-129).

``tourapi_photo_gallery``는 저장값이 아니라 공개 읽기 투영이다 — 원천 방문 안내가 없는 place에
관광사진 갤러리 이미지만 붙일 때 쓴다(ADR-130 결정 8). 원천 안내가 있으면 그 원천 이름이 그대로이고
갤러리 이미지는 이미지마다 ``license.attribution``으로 출처를 단다.
"""

_KOGL_LABEL: dict[int, str] = {
    0: "공공누리 제0유형(조건 없음)",
    1: "공공누리 제1유형(출처표시)",
    2: "공공누리 제2유형(출처표시·상업적 이용금지)",
    3: "공공누리 제3유형(출처표시·변경금지)",
    4: "공공누리 제4유형(출처표시·상업적 이용금지·변경금지)",
}


class ContentLicense(BaseModel):
    """한 이미지의 이용 조건 — 공공누리 유형이 확인된 것만 있다(없으면 이미지를 담지 않는다).

    텍스트 안내는 원천 데이터의 이용허락을 따르므로 license 없이
    ``PlaceVisitorInfo.attribution``만 남긴다.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    attribution: _ShortText = Field(description="출처 표시 문구(원천 기관명).")
    kogl_type: Annotated[int, Field(ge=0, le=4)] = Field(description="공공누리 유형 0~4.")
    label: _ShortText | None = Field(default=None, description="사람이 읽는 이용 조건.")
    derivatives_allowed: bool = Field(
        description="변경(크롭·필터·리사이즈 재생성) 허용 여부. 공공누리 3·4유형은 False."
    )
    commercial_allowed: bool = Field(description="상업적 이용 허용 여부. 공공누리 2·4유형은 False.")

    @model_validator(mode="after")
    def _consistent_with_kogl(self) -> Self:
        if self.derivatives_allowed != (self.kogl_type in (0, 1, 2)):
            raise ValueError("derivatives_allowed가 공공누리 유형과 맞지 않는다")
        if self.commercial_allowed != (self.kogl_type in (0, 1, 3)):
            raise ValueError("commercial_allowed가 공공누리 유형과 맞지 않는다")
        return self


def kogl_license(kogl_type: int, *, attribution: str) -> ContentLicense:
    """공공누리 유형 → :class:`ContentLicense` (허용 여부는 유형에서 결정된다)."""
    return ContentLicense(
        attribution=attribution,
        kogl_type=kogl_type,
        label=_KOGL_LABEL[kogl_type],
        derivatives_allowed=kogl_type in (0, 1, 2),
        commercial_allowed=kogl_type in (0, 1, 3),
    )


class PlaceImage(_CutsLongText):
    """원본 참조 이미지 1장(가공 없음)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    _LONG_TEXT_FIELDS: ClassVar[tuple[str, ...]] = ("caption",)

    url: _Url = Field(description="원본 이미지 URL(원천이 준 그대로).")
    thumbnail_url: _Url | None = Field(
        default=None, description="원천이 준 작은 이미지 URL. Map이 만든 썸네일이 아니다."
    )
    caption: _ShortText | None = Field(
        default=None, description="원천 이미지 이름(없으면 null — 화면이 장소명으로 대체한다)."
    )
    license: ContentLicense


class UnverifiedPlaceImage(_CutsLongText):
    """이용 조건(공공누리 유형)을 **확인하지 못한** 원본 참조 이미지 1장 — 내부 테스트 단계 한정.

    ``PlaceImage``와 따로 둔다. ``PlaceImage.license``는 "유형이 확인됐다"는
    불변식이고, 그 목록을 읽는 소비자는 이 불변식에 기대 그대로 그린다. 유형 미확인
    이미지를 같은 목록에 섞으면 그 불변식이 깨지고, 새 상태를 모르는 소비자가 확인된
    이미지처럼 그릴 수 있다. 따로 두면 모르는 소비자는 필드를 무시해 아무것도 그리지
    않는다(fail-closed). 국가유산청 ``imageNuri`` 코드표가 확인되면 이 목록을 비우고
    ``images``(확인된 ``ContentLicense``)로 옮긴다 — ADR-126 개정(2026-11-29).

    조건을 모르므로 가장 엄격한 쪽(공공누리 제4유형과 같은 변경금지·상업적
    이용금지)으로 다룬다.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    _LONG_TEXT_FIELDS: ClassVar[tuple[str, ...]] = ("caption",)

    url: _Url = Field(
        description="원본 이미지 URL(원천이 준 그대로). Map은 복사·썸네일을 만들지 않는다."
    )
    caption: _ShortText | None = Field(
        default=None, description="원천 이미지 이름(없으면 null — 화면이 장소명으로 대체한다)."
    )
    attribution: _ShortText = Field(
        description="출처 표시 문구(원천 기관명). 화면에 반드시 붙인다."
    )
    source_license_code: Annotated[str, Field(min_length=1, max_length=64)] | None = Field(
        default=None,
        description=(
            "원천이 준 이용 조건 코드 원값(국가유산 ``imageNuri`` — ``A/F``·``B/F``…). "
            "공공누리 유형과의 대응은 확인되지 않았다 — 해석하지 않는다."
        ),
    )
    derivatives_allowed: Literal[False] = Field(
        default=False, description="늘 false — 크롭·필터·재인코딩 없이 원본 비율로만 표시한다."
    )
    commercial_allowed: Literal[False] = Field(
        default=False, description="늘 false — 조건을 모르므로 상업적 이용을 허용하지 않는다."
    )


FeeAudience = Literal["adult", "youth", "child"]


class PlaceFee(BaseModel):
    """구조화된 요금 1건(원천이 숫자로 줄 때만 — 박물관 표준데이터)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    audience: FeeAudience
    amount_krw: Annotated[int, Field(ge=0, le=10_000_000)]


AccessibilityGroup = Literal["physical", "visual", "hearing", "infant_family"]
"""무장애 분류 — 지체(physical)·시각(visual)·청각(hearing)·영유아 가족(infant_family)."""


class AccessibilityNote(_CutsLongText):
    """무장애 안내 1항목(TourAPI ``detailWithTour2`` 한 필드)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    _LONG_TEXT_FIELDS: ClassVar[tuple[str, ...]] = ("label", "text")

    group: AccessibilityGroup
    facility: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z_]+$")]
    label: _ShortText
    text: _ShortText


_Meters = Annotated[float, Field(gt=0, le=100_000)]


class BeachProfile(_CutsLongText):
    """해수욕장 안내(해양수산부 해수욕장정보 한 행 — ADR-129). 원문 그대로, 해석하지 않는다.

    원천에 개장기간(개장일·폐장일) 필드는 없다 — 여기에도 없다.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    _LONG_TEXT_FIELDS: ClassVar[tuple[str, ...]] = (
        "characteristics",
        "related_site_name",
        "emergency_contact",
    )

    characteristics: _ShortText | None = Field(
        default=None, description="해변 특징 원문(원천 ``beachKnd`` — 예: \"모래\")."
    )
    width_m: _Meters | None = Field(default=None, description="해변 폭(m, 원천 ``beachWid``).")
    length_m: _Meters | None = Field(
        default=None, description="해변 총연장(m, 원천 ``beachLen``)."
    )
    related_site_name: _ShortText | None = Field(
        default=None, description="관련 사이트 이름 원문(원천 ``linkNm``)."
    )
    related_site_url: _Url | None = Field(
        default=None,
        description=(
            "관련 사이트 URL(원천 ``linkAddr`` 그대로). 해수욕장 홈페이지가 아니라 지자체 관광 "
            "안내 등 원천이 단 연결이다 — ``urls.homepage``로 올리지 않는다."
        ),
    )
    emergency_contact: _ShortText | None = Field(
        default=None,
        description=(
            "해수욕장 비상연락처 원문(원천 ``linkTel`` — 예: \"OO보건지소(033-…)\"). 대표 "
            "전화가 아니라 ``detail.phones``에 넣지 않는다."
        ),
    )

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if all(value is None for _name, value in self):
            raise ValueError("빈 해수욕장 안내는 None으로 둔다")
        return self


VisitorInfoTextField = Literal[
    "description",
    "usage_hours",
    "rest_days",
    "parking",
    "parking_fee",
    "fee_text",
    "discount",
    "reservation",
    "inquiry",
    "transport",
    "facilities",
    "capacity",
    "pet_note",
    "images",
    "unverified_images",
    "accessibility",
    "beach",
]
"""잘림 표시 대상 — 원문 한 칸(이름 그대로) 또는 중첩 묶음(``images``·``unverified_images``·
``accessibility``·``beach`` — 그 안 어느 원문이 잘렸다)."""

_SHORT_TEXT_FIELDS: Final[tuple[str, ...]] = (
    "usage_hours",
    "rest_days",
    "parking",
    "parking_fee",
    "fee_text",
    "discount",
    "reservation",
    "inquiry",
    "transport",
    "facilities",
    "capacity",
    "pet_note",
)
_FIELD_ORDER: Final[tuple[str, ...]] = (
    "description",
    *_SHORT_TEXT_FIELDS,
    "images",
    "unverified_images",
    "accessibility",
    "beach",
)

_RETIRED_PET_FIELD: Final = "pet_policy"
_RETIRED_PET_SECTION: Final = "pet"
"""쓰지 않게 된 TourAPI 반려동물 묶음(``KorPetTourService2/detailPetTour2``) — 소유자 결정
2026-11-30, ADR-126 개정. 그 전에 저장된 ``visitor_info``에 남았을 수 있는 이 키·신선도 항목·잘림
표시는 읽을 때 버린다(``extra="forbid"``라 남겨 두면 방문 안내 전체가 검증에서 떨어진다). 저장값은
원천 소유라 다음 관광지 적재의 재투영이 지운다."""


def _without_retired_pet(data: Mapping[str, Any]) -> dict[str, Any]:
    """옛 반려동물 묶음 흔적(``pet_policy``·``freshness`` ``pet``·잘림 ``pet_policy``)을 뺀다."""
    cleaned = {key: value for key, value in data.items() if key != _RETIRED_PET_FIELD}
    freshness = cleaned.get("freshness")
    if isinstance(freshness, list | tuple):
        cleaned["freshness"] = [
            item
            for item in freshness
            if not (isinstance(item, Mapping) and item.get("section") == _RETIRED_PET_SECTION)
        ]
    stored = cleaned.get("truncated_fields")
    if isinstance(stored, list | tuple):
        cleaned["truncated_fields"] = [name for name in stored if name != _RETIRED_PET_FIELD]
    return cleaned


def _as_model(model_cls: type[_CutsLongText], item: object) -> object:
    """중첩 dict 입력을 먼저 그 모델로 만든다(자른 사실을 읽으려고). 그 밖은 그대로 둔다 —
    모양이 틀리면 부모 검증이 같은 오류를 낸다."""
    if isinstance(item, Mapping):
        try:
            return model_cls.model_validate(item)
        except ValidationError:
            return item
    return item


VisitorInfoSection = Literal["intro", "images", "accessibility"]
"""원천에서 따로 받는 안내 묶음(TourAPI 상세 오퍼레이션).

- ``intro`` — 소개정보(``detailIntro2``): ``usage_hours``·``rest_days``·``parking``·``parking_fee``·
  ``fee_text``·``discount``·``reservation``·``inquiry``·``pet_note``.
- ``images`` — 추가 이미지(``detailImage2``). 대표 이미지(``images[0]``, 목록 값)는 목록과 함께 매
  적재 갱신된다.
- ``accessibility`` — 무장애(``KorWithService2/detailWithTour2``).

반려동물(``KorPetTourService2/detailPetTour2``) 묶음은 없다 — 그 서비스를 쓰지 않는다(소유자 결정
2026-11-30, ADR-126 개정). 반려동물 동반 여부는 소개정보 한 줄 ``pet_note``뿐이다.
"""


class VisitorInfoFreshness(BaseModel):
    """따로 받는 안내 묶음 하나의 신선도 — 언제 받았고, 그 뒤 원천이 바뀌었는가.

    TourAPI 상세는 오퍼레이션마다 하루 예산 안에서 점진적으로 받는다(ADR-126 §6). 그래서 같은
    장소의 묶음마다 받은 날이 다르고, 원천이 바뀐 뒤 다시 받기 전까지는 옛 값이 보인다. 나이만으로
    값을 지우지 않는다 — 원천 수정 시각이 같으면 원천 값과 같기 때문이다(ADR-126 개정 2026-11-29).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    section: VisitorInfoSection
    fetched_on: date | None = Field(
        default=None,
        description="Map이 원천에서 이 묶음을 받은 날(KST). 2026-11-29 전에 받은 값은 null.",
    )
    source_modified_at: AwareDatetime | None = Field(
        default=None, description="받을 때 원천 목록의 수정 시각(원천이 준 값)."
    )
    outdated: bool = Field(
        default=False,
        description=(
            "받은 뒤 원천 목록의 수정 시각이 바뀌었다 — 다시 받을 때까지(하루 예산 대기) 옛 값이 "
            "보인다. 목록 수정 시각은 어느 필드를 고쳐도 바뀌므로 이 묶음이 실제로 달라졌다는 "
            "뜻은 아니다."
        ),
    )


class PlaceVisitorInfo(BaseModel):
    """place 방문 안내 — 원천 문장 그대로의 typed 묶음.

    소비자 규칙: 모르는 ``source``·``group``·``audience``·``section`` 값과 모르는 필드는 무시한다
    (원천이 늘면 값이 더해진다). 목록 필드는 비어 있으면 생략될 수 있다. 배지는 원문을 해석하지
    말고 ``accessibility``가 비어 있지 않음으로 판단한다(반려동물 배지는 없다 —
    ``pet_note``는 해석하지 않는 원문 한 줄이다).
    ``truncated_fields``에 든 칸은 원문이 상한에서 잘렸다 — "더 보기"는 원천 링크로 보낸다.
    ``unverified_images``는 이용 조건 미확인이라 명시적으로 켠 소비자만 그린다.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: VisitorInfoSource
    attribution: _ShortText = Field(description="출처 표시 문구(원천 기관명).")
    reference_date: date | None = Field(default=None, description="원천 기준일(있을 때).")
    description: _Text | None = Field(
        default=None, description="원천 소개문(국가유산 설명문·박물관 소개 등)."
    )
    usage_hours: _ShortText | None = Field(default=None, description="이용·관람 시간 원문.")
    rest_days: _ShortText | None = Field(default=None, description="휴무·휴관일 원문.")
    parking: _ShortText | None = Field(default=None, description="주차 안내 원문.")
    parking_fee: _ShortText | None = Field(default=None, description="주차 요금 원문.")
    fee_text: _ShortText | None = Field(default=None, description="이용 요금 원문.")
    fees: list[PlaceFee] = Field(default_factory=list, max_length=3)
    discount: _ShortText | None = Field(default=None, description="할인 안내 원문.")
    reservation: _ShortText | None = Field(default=None, description="예약 안내 원문.")
    inquiry: _ShortText | None = Field(default=None, description="문의·안내 원문.")
    transport: _ShortText | None = Field(default=None, description="교통 안내 원문.")
    facilities: _ShortText | None = Field(default=None, description="주요·편의 시설 원문.")
    capacity: _ShortText | None = Field(default=None, description="수용 인원 원문.")
    accommodation_available: bool | None = Field(default=None, description="숙박 가능 여부.")
    pet_note: _ShortText | None = Field(
        default=None, description="반려동물 동반 여부 원문(소개정보 한 줄, 해석하지 않는다)."
    )
    images: list[PlaceImage] = Field(default_factory=list, max_length=30)
    unverified_images: list[UnverifiedPlaceImage] = Field(
        default_factory=list,
        max_length=30,
        description=(
            "이용 조건(공공누리 유형) 미확인 원본 이미지 — 내부 테스트 단계 한정"
            "(ADR-126 개정 2026-11-29). 정식 공개 전 운영 설정 "
            "``KOR_TRAVEL_MAP_ALLOW_UNVERIFIED_HERITAGE_IMAGES=false``로 끈다. "
            "표시하는 소비자는 명시적으로 켜고, 출처(``attribution``)를 붙이고, 변경 없이 "
            "원본 비율로 그린다. 모르는 소비자는 무시한다. 순서는 원천 순서(대표 이미지가 "
            "있으면 맨 앞)다."
        ),
    )
    accessibility: list[AccessibilityNote] = Field(default_factory=list, max_length=40)
    beach: BeachProfile | None = Field(
        default=None,
        description=(
            "해수욕장 안내(해양수산부 해수욕장정보). ``source=mof_beach``일 때만 있다(검증). 원천 "
            "소유 — 운영자 override 대상이 아니다(ADR-126 개정)."
        ),
    )
    truncated_fields: list[VisitorInfoTextField] = Field(
        default_factory=list,
        max_length=len(_FIELD_ORDER),
        description=(
            "원문이 상한(소개문 8,000자·그 밖 2,000자)에서 잘린 칸. 중첩 묶음 이름"
            "(images·unverified_images·accessibility·beach)은 그 안 어느 원문이 잘렸다는 뜻이다. "
            "비어 있으면 "
            "자른 것이 없거나, 2026-11-29 배포 전에 저장된 뒤 원천이 바뀌지 않은 행이다(그 행은 "
            "잘렸어도 표시가 없을 수 있다)."
        ),
    )
    freshness: list[VisitorInfoFreshness] = Field(
        default_factory=list,
        max_length=3,
        description=(
            "따로 받는 묶음(TourAPI 상세)별 받은 날·원천 수정 시각·낡음. 받은 묶음만 있다 — "
            "다른 원천은 비어 있다. 비어 있음 = 받은 적 없음 또는 2026-11-29 배포 전에 받은 뒤 "
            "그 행이 다시 쓰이지 않음(신선함을 뜻하지 않는다)."
        ),
    )

    @model_validator(mode="wrap")
    @classmethod
    def _cut_and_mark(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        """상한을 넘는 원문을 자르고 자른 칸을 ``truncated_fields``에 더한다(유일한 자르는 곳).

        중첩 묶음은 그 모델이 자르고(:class:`_CutsLongText`) 여기서 묶음 이름으로 모은다. 저장값을
        되읽을 때는 저장된 ``truncated_fields``가 그대로 온다.
        """
        if not isinstance(data, Mapping):
            return handler(data)
        data = _without_retired_pet(data)
        data, cut = _cut_long_text(data, ("description",), DESCRIPTION_MAX)
        data, cut_short = _cut_long_text(data, _SHORT_TEXT_FIELDS, SHORT_TEXT_MAX)
        marked: set[str] = {*cut, *cut_short}
        unknown: list[object] = []
        stored = data.get("truncated_fields")
        if isinstance(stored, list | tuple):
            for value in stored:
                if isinstance(value, str) and value in _FIELD_ORDER:
                    marked.add(value)
                else:
                    unknown.append(value)  # 그대로 넘겨 Literal 검증이 거부하게 한다
        elif stored is not None:
            unknown.append(stored)
        nested: dict[str, Any] = {}
        nested_lists: tuple[tuple[str, type[_CutsLongText]], ...] = (
            ("images", PlaceImage),
            ("unverified_images", UnverifiedPlaceImage),
            ("accessibility", AccessibilityNote),
        )
        for name, model_cls in nested_lists:
            items = data.get(name)
            if isinstance(items, list | tuple):
                built = [_as_model(model_cls, item) for item in items]
                nested[name] = built
                if any(isinstance(item, _CutsLongText) and item.was_truncated for item in built):
                    marked.add(name)
        for name, single_cls in (("beach", BeachProfile),):
            single = data.get(name)
            if single is not None:
                nested[name] = single = _as_model(single_cls, single)
                if isinstance(single, _CutsLongText) and single.was_truncated:
                    marked.add(name)
        ordered: list[object] = [name for name in _FIELD_ORDER if name in marked]
        return handler({**data, **nested, "truncated_fields": [*ordered, *unknown]})

    @model_validator(mode="after")
    def _beach_only_from_mof(self) -> Self:
        """``beach`` 묶음은 해양수산부 해수욕장 원천의 것이다(다른 원천이 채우면 출처가 틀린다)."""
        if self.beach is not None and self.source != "mof_beach":
            raise ValueError("beach 묶음은 source='mof_beach'일 때만 둔다")
        return self

    def is_empty(self) -> bool:
        """출처 말고는 아무 안내도 없는가(저장하지 않을 대상). 잘림·신선도 표시는 안내가 아니다."""
        return all(
            value is None or value == []
            for name, value in self
            if name
            not in {"source", "attribution", "reference_date", "truncated_fields", "freshness"}
        )
