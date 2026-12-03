"""``test_place_visitor_info`` — place 방문 안내 typed 모델(ADR-126).

- ``PlaceVisitorInfo``는 ``PlaceDetail.facility_info["visitor_info"]``에서 검증된다(자유 dict 금지).
- 이미지는 공공누리 유형을 아는 것만 담는다(fail-closed). 3·4유형은 변경 금지다.
- 국가유산 이미지는 ``imageNuri`` 코드표 미확인이라 ``images``에 담지 않는다. 설정을 켰을 때만
  ``unverified_images``(유형 미확인, 내부 테스트 단계 — ADR-126 개정 2026-11-29)에 담는다.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from kortravelmap.dto import (
    AccessibilityNote,
    ContentLicense,
    PlaceDetail,
    PlaceImage,
    PlaceVisitorInfo,
    VisitorInfoFreshness,
    kogl_license,
)
from kortravelmap.providers.krheritage import heritage_items_to_bundles

pytestmark = pytest.mark.unit

KST = timezone(timedelta(hours=9))
_FETCHED = datetime(2026, 11, 27, 4, 0, tzinfo=KST)


# -- DTO ------------------------------------------------------------------


def test_kogl_license_derives_permissions() -> None:
    type1 = kogl_license(1, attribution="한국관광공사")
    type3 = kogl_license(3, attribution="한국관광공사")
    assert (type1.derivatives_allowed, type1.commercial_allowed) == (True, True)
    assert (type3.derivatives_allowed, type3.commercial_allowed) == (False, True)
    assert type3.label == "공공누리 제3유형(출처표시·변경금지)"


def test_license_flags_must_match_kogl_type() -> None:
    with pytest.raises(ValidationError, match="derivatives_allowed"):
        ContentLicense(
            attribution="한국관광공사",
            kogl_type=3,
            derivatives_allowed=True,
            commercial_allowed=True,
        )


def test_image_without_kogl_type_is_rejected() -> None:
    with pytest.raises(ValidationError, match="kogl_type"):
        PlaceImage.model_validate(
            {
                "url": "https://example.org/a.jpg",
                "license": {
                    "attribution": "국가유산청",
                    "derivatives_allowed": False,
                    "commercial_allowed": False,
                },
            }
        )


def test_image_url_must_be_http() -> None:
    with pytest.raises(ValidationError):
        PlaceImage(url="javascript:alert(1)", license=kogl_license(1, attribution="x"))


def test_explicit_none_visitor_info_is_removed() -> None:
    detail = PlaceDetail(feature_id="f", facility_info={"visitor_info": None, "x": 1})
    assert detail.facility_info == {"x": 1}


def test_place_detail_validates_and_normalizes_visitor_info() -> None:
    info = PlaceVisitorInfo(source="tourapi", attribution="한국관광공사", usage_hours="09:00~18:00")
    detail = PlaceDetail(feature_id="f", facility_info={"visitor_info": info, "x": 1})
    assert detail.facility_info == {
        "x": 1,
        "visitor_info": {
            "source": "tourapi",
            "attribution": "한국관광공사",
            "usage_hours": "09:00~18:00",
        },
    }
    # 저장값(dict)을 다시 읽어도 같은 모양이다.
    again = PlaceDetail.model_validate(detail.model_dump(mode="json"))
    assert again.facility_info == detail.facility_info


def test_place_detail_rejects_free_dict_visitor_info() -> None:
    with pytest.raises(ValidationError):
        PlaceDetail(
            feature_id="f",
            facility_info={"visitor_info": {"source": "tourapi", "hours": "x"}},
        )


def test_place_detail_drops_empty_visitor_info() -> None:
    info = PlaceVisitorInfo(source="krheritage", attribution="국가유산청, www.khs.go.kr")
    detail = PlaceDetail(feature_id="f", facility_info={"visitor_info": info})
    assert detail.facility_info == {}


# -- 국가유산 설명문 ----------------------------------------------------------


@dataclass(frozen=True)
class _HeritageKey:
    ccba_kdcd: str = "11"
    ccba_asno: str = "0000010000000"
    ccba_ctcd: str = "11"

    @property
    def natural_key(self) -> str:
        return f"{self.ccba_kdcd}-{self.ccba_asno}-{self.ccba_ctcd}"


@dataclass(frozen=True)
class _Heritage:
    key: _HeritageKey
    name_ko: str = "서울 숭례문"
    category: str | None = "국보"
    region: str | None = "서울"
    sigungu: str | None = "중구"
    longitude: float | None = 126.975312652739
    latitude: float | None = 37.559975221378
    location_text: str | None = "서울 중구 세종대로 40 (남대문로4가)"
    designated_at: str | None = "19621220"
    owner: str | None = "국가유산청 덕수궁관리소"
    image_url: str | None = None
    content: str | None = None


def test_heritage_content_becomes_description_with_khs_attribution() -> None:
    item = _Heritage(_HeritageKey(), content="조선시대 한양도성의 정문으로 남쪽에 있다.")
    bundle = asyncio.run(heritage_items_to_bundles([item], fetched_at=_FETCHED))[0]
    info = bundle.feature.detail.facility_info["visitor_info"]  # type: ignore[union-attr]
    assert info == {
        "source": "krheritage",
        "attribution": "국가유산청, www.khs.go.kr",
        "description": "조선시대 한양도성의 정문으로 남쪽에 있다.",
    }
    assert bundle.source_record.raw_data["content"] == item.content


def test_heritage_description_keeps_literal_angle_brackets_and_paragraphs() -> None:
    # provider가 이미 태그를 걷고 entity를 푼 본문 — 다시 정리하면 책 제목 꺾쇠가 지워진다.
    text = "<삼국유사>에 전한다.\n\n둘째 문단."
    item = _Heritage(_HeritageKey(), content=f"  {text}  ")
    bundle = asyncio.run(heritage_items_to_bundles([item], fetched_at=_FETCHED))[0]
    info = bundle.feature.detail.facility_info["visitor_info"]  # type: ignore[union-attr]
    assert info["description"] == text
    assert "images" not in info  # imageNuri 코드표 미확인 — 이미지는 담지 않는다


def test_heritage_without_content_has_no_visitor_info() -> None:
    bundle = asyncio.run(
        heritage_items_to_bundles([_Heritage(_HeritageKey())], fetched_at=_FETCHED)
    )[0]
    assert "visitor_info" not in bundle.feature.detail.facility_info  # type: ignore[union-attr]
    assert "content" not in bundle.source_record.raw_data  # 옛 payload hash 유지


def test_heritage_long_description_is_marked_truncated() -> None:
    item = _Heritage(_HeritageKey(), content="가" * 9000)
    bundle = asyncio.run(heritage_items_to_bundles([item], fetched_at=_FETCHED))[0]
    info = bundle.feature.detail.facility_info["visitor_info"]  # type: ignore[union-attr]
    assert len(info["description"]) == 8000
    assert info["truncated_fields"] == ["description"]
    # 원천 원문은 raw에 그대로 남는다(잘림은 표시 계약일 뿐).
    assert bundle.source_record.raw_data["content"] == item.content


# -- 잘림 표시(2026-11-29) --------------------------------------------------


def test_model_cuts_over_limit_text_and_marks_fields_in_declared_order() -> None:
    info = PlaceVisitorInfo(
        source="tourapi",
        attribution="한국관광공사",
        accessibility=[
            AccessibilityNote(group="physical", facility="parking", label="주차", text="x" * 2001)
        ],
        images=[
            PlaceImage(
                url="http://tong.visitkorea.or.kr/a.jpg",
                caption="c" * 2001,
                license=kogl_license(1, attribution="한국관광공사"),
            )
        ],
        usage_hours="u" * 2001,
        description="d" * 8001,
    )
    assert info.truncated_fields == ["description", "usage_hours", "images", "accessibility"]
    assert (len(info.description or ""), len(info.usage_hours or "")) == (8000, 2000)
    assert len(info.accessibility[0].text) == 2000


def test_text_at_the_limit_is_not_marked() -> None:
    info = PlaceVisitorInfo(source="tourapi", attribution="한국관광공사", description="d" * 8000)
    assert info.truncated_fields == []


def test_truncated_fields_survive_jsonb_round_trip_and_stay_out_when_empty() -> None:
    long = PlaceVisitorInfo(source="krheritage", attribution="국가유산청", description="d" * 8001)
    stored = PlaceDetail(feature_id="f", facility_info={"visitor_info": long}).facility_info
    assert stored["visitor_info"]["truncated_fields"] == ["description"]
    again = PlaceVisitorInfo.model_validate(stored["visitor_info"])
    assert again.truncated_fields == ["description"]
    # 자른 것이 없으면 저장 모양은 이 기능 전과 같다(exclude_defaults).
    short = PlaceVisitorInfo(source="krheritage", attribution="국가유산청", description="d")
    stored = PlaceDetail(feature_id="f", facility_info={"visitor_info": short}).facility_info
    assert "truncated_fields" not in stored["visitor_info"]
    assert "freshness" not in stored["visitor_info"]


def test_nested_dict_input_is_cut_and_marked() -> None:
    info = PlaceVisitorInfo.model_validate(
        {
            "source": "tourapi",
            "attribution": "한국관광공사",
            "accessibility": [
                {"group": "physical", "facility": "parking", "label": "주차", "text": "t" * 2001}
            ],
        }
    )
    assert info.truncated_fields == ["accessibility"]
    assert len(info.accessibility[0].text) == 2000


def test_unknown_truncated_field_is_rejected() -> None:
    with pytest.raises(ValidationError):
        PlaceVisitorInfo.model_validate(
            {"source": "tourapi", "attribution": "a", "description": "d", "truncated_fields": ["x"]}
        )


def test_marks_alone_are_empty_visitor_info() -> None:
    info = PlaceVisitorInfo.model_validate(
        {
            "source": "tourapi",
            "attribution": "a",
            "freshness": [{"section": "images", "outdated": True}],
        }
    )
    assert info.is_empty()


def test_retired_pet_traces_in_stored_visitor_info_are_dropped_on_read() -> None:
    """반려동물 묶음 제거(소유자 결정 2026-11-30) 전 저장값을 읽어도 방문 안내 전체가 깨지지 않는다.

    ``pet_policy``·``freshness`` ``pet``·잘림 ``pet_policy``만 버리고 나머지는 그대로다
    (``extra=forbid``라 남겨 두면 검증에서 방문 안내 전체가 떨어진다).
    저장값은 다음 재투영이 지운다.
    """
    stored = {
        "source": "tourapi",
        "attribution": "한국관광공사",
        "usage_hours": "상시",
        "pet_note": "가능",
        "pet_policy": {"companion_type": "일부구역 동반가능"},
        "truncated_fields": ["usage_hours", "pet_policy"],
        "freshness": [{"section": "intro"}, {"section": "pet", "outdated": True}],
    }
    info = PlaceVisitorInfo.model_validate(stored)
    assert info.model_dump(mode="json", exclude_defaults=True) == {
        "source": "tourapi",
        "attribution": "한국관광공사",
        "usage_hours": "상시",
        "pet_note": "가능",
        "truncated_fields": ["usage_hours"],
        "freshness": [{"section": "intro"}],
    }
    again = PlaceDetail(feature_id="f", facility_info={"visitor_info": stored}).facility_info
    assert "pet_policy" not in again["visitor_info"]


def test_pet_section_is_not_a_visitor_info_section() -> None:
    with pytest.raises(ValidationError):
        VisitorInfoFreshness(section="pet")  # type: ignore[arg-type]
# -- 국가유산 유형 미확인 이미지 (ADR-126 개정 2026-11-29, 내부 테스트 단계) ------------


@dataclass(frozen=True)
class _HeritageImage:
    """provider ``krheritage.models.HeritageImage``(0.1.2) 모양."""

    sn: int | None
    image_url: str
    image_nuri: str | None = None
    description: str | None = None


_KHS = "http://www.khs.go.kr/unisearch/images/national_treasure/"
_IMAGES = (
    _HeritageImage(1, f"{_KHS}2685609.jpg", "B/F", "봄 숭례문(2015)"),
    _HeritageImage(2, f"{_KHS}2685619.jpg", "B/F", "숭례문(1882)"),
    _HeritageImage(3, f"{_KHS}2685654.jpg", "D/F", "오전의 숭례문 전경"),
)


@dataclass(frozen=True)
class _HeritageWithImages(_Heritage):
    images: tuple[_HeritageImage, ...] = ()


def _info(bundle: object) -> dict[str, object]:
    return bundle.feature.detail.facility_info["visitor_info"]  # type: ignore[attr-defined,no-any-return]


def test_unverified_images_need_the_explicit_switch() -> None:
    """기본(라이브러리 호출)은 fail-closed — 켜지 않으면 이미지 목록이 있어도 담지 않는다."""
    item = _HeritageWithImages(_HeritageKey(), content="본문", images=_IMAGES)
    bundle = asyncio.run(heritage_items_to_bundles([item], fetched_at=_FETCHED))[0]
    assert "unverified_images" not in _info(bundle)
    assert "images" not in _info(bundle)
    # 끈 적재는 raw에도 이미지 키가 없다 — 옛 payload hash 그대로(켜고 끈 상태가 hash에 실린다).
    assert "images" not in bundle.source_record.raw_data
    assert bundle.file_sources == []  # 이미지 목록은 객체 저장소 업로드 경로를 타지 않는다


def test_unverified_images_keep_source_order_code_and_attribution() -> None:
    item = _HeritageWithImages(_HeritageKey(), content="본문", images=_IMAGES)
    bundle = asyncio.run(
        heritage_items_to_bundles([item], fetched_at=_FETCHED, include_unverified_images=True)
    )[0]
    info = _info(bundle)
    assert "images" not in info  # 확인된 공공누리 목록은 여전히 비어 있다
    # 원값은 raw에 응답 문서 순서·provider 필드 이름 그대로 남는다.
    assert [row["image_nuri"] for row in bundle.source_record.raw_data["images"]] == [
        "B/F",
        "B/F",
        "D/F",
    ]
    assert bundle.file_sources == []
    assert info["unverified_images"] == [
        {
            "url": f"{_KHS}2685609.jpg",
            "caption": "봄 숭례문(2015)",
            "attribution": "국가유산청, www.khs.go.kr",
            "source_license_code": "B/F",
        },
        {
            "url": f"{_KHS}2685619.jpg",
            "caption": "숭례문(1882)",
            "attribution": "국가유산청, www.khs.go.kr",
            "source_license_code": "B/F",
        },
        {
            "url": f"{_KHS}2685654.jpg",
            "caption": "오전의 숭례문 전경",
            "attribution": "국가유산청, www.khs.go.kr",
            "source_license_code": "D/F",
        },
    ]
    # 다시 읽으면 늘 변경금지·상업 이용금지(조건 미확인 = 가장 엄격).
    stored = PlaceVisitorInfo.model_validate(info)
    assert all(
        not image.derivatives_allowed and not image.commercial_allowed
        for image in stored.unverified_images
    )


def test_representative_image_goes_first_without_duplicate() -> None:
    item = _HeritageWithImages(
        _HeritageKey(), image_url=f"  {_KHS}2685654.jpg ", images=_IMAGES
    )
    bundle = asyncio.run(
        heritage_items_to_bundles([item], fetched_at=_FETCHED, include_unverified_images=True)
    )[0]
    urls = [image["url"] for image in _info(bundle)["unverified_images"]]  # type: ignore[index,union-attr]
    assert urls == [f"{_KHS}2685654.jpg", f"{_KHS}2685609.jpg", f"{_KHS}2685619.jpg"]
    first = _info(bundle)["unverified_images"][0]  # type: ignore[index]
    assert first["source_license_code"] == "D/F"  # 목록의 같은 URL 행에서 코드·이름을 가져온다


def test_representative_image_alone_is_kept_without_code() -> None:
    item = _HeritageWithImages(_HeritageKey(), image_url=f"{_KHS}x.jpg")
    bundle = asyncio.run(
        heritage_items_to_bundles([item], fetched_at=_FETCHED, include_unverified_images=True)
    )[0]
    assert _info(bundle)["unverified_images"] == [
        {"url": f"{_KHS}x.jpg", "attribution": "국가유산청, www.khs.go.kr"}
    ]
    # 받았는데 빈 목록도 기록한다 — 켤 때 대표 이미지만 있는 장소의 hash가 바뀌어 다시 쓰인다.
    assert bundle.source_record.raw_data["images"] == []


def test_switch_changes_payload_hash_even_without_listed_images() -> None:
    """켜고 끈 상태가 payload hash에 실린다 — 끄면 저장값에서 지워지고, 켜면 대표 이미지만
    있어도 채워진다."""
    item = _HeritageWithImages(_HeritageKey(), image_url=f"{_KHS}x.jpg")
    off = asyncio.run(heritage_items_to_bundles([item], fetched_at=_FETCHED))[0]
    on = asyncio.run(
        heritage_items_to_bundles([item], fetched_at=_FETCHED, include_unverified_images=True)
    )[0]
    assert off.source_record.raw_payload_hash != on.source_record.raw_payload_hash


def test_long_unverified_caption_is_cut_once_and_marked() -> None:
    """이름 상한은 provider가 몰래 자르지 않고 모델이 잘라 ``truncated_fields``에 남긴다."""
    long = _HeritageImage(1, f"{_KHS}a.jpg", "B/F", "가" * 2001)
    item = _HeritageWithImages(_HeritageKey(), images=(long,))
    bundle = asyncio.run(
        heritage_items_to_bundles([item], fetched_at=_FETCHED, include_unverified_images=True)
    )[0]
    info = _info(bundle)
    assert len(info["unverified_images"][0]["caption"]) == 2000  # type: ignore[index]
    assert info["truncated_fields"] == ["unverified_images"]
    assert bundle.source_record.raw_data["images"][0]["description"] == "가" * 2001


def test_malformed_image_url_drops_only_that_image_and_caps_at_thirty() -> None:
    bad = (
        _HeritageImage(1, "javascript:alert(1)"),
        _HeritageImage(2, "http://a b/c.jpg"),
    )
    many = tuple(_HeritageImage(i, f"{_KHS}{i}.jpg") for i in range(40))
    item = _HeritageWithImages(_HeritageKey(), images=bad + many)
    bundle = asyncio.run(
        heritage_items_to_bundles([item], fetched_at=_FETCHED, include_unverified_images=True)
    )[0]
    urls = [image["url"] for image in _info(bundle)["unverified_images"]]  # type: ignore[index,union-attr]
    assert urls == [f"{_KHS}{i}.jpg" for i in range(30)]


def test_unverified_image_model_rejects_permissive_flags() -> None:
    from kortravelmap.dto import UnverifiedPlaceImage

    with pytest.raises(ValidationError):
        UnverifiedPlaceImage.model_validate(
            {"url": f"{_KHS}a.jpg", "attribution": "x", "derivatives_allowed": True}
        )
    with pytest.raises(ValidationError):
        UnverifiedPlaceImage.model_validate({"url": "ftp://x/a.jpg", "attribution": "x"})

# -- 해수욕장 안내(ADR-129) -------------------------------------------------


def test_beach_profile_round_trips_through_place_detail() -> None:
    detail = PlaceDetail(
        feature_id="f",
        place_kind="beach",
        facility_info={
            "visitor_info": {
                "source": "mof_beach",
                "attribution": "해양수산부",
                "beach": {"characteristics": "모래", "width_m": 20.0, "length_m": 1100.0},
            }
        },
    )
    stored = detail.facility_info["visitor_info"]
    assert stored["beach"] == {"characteristics": "모래", "width_m": 20.0, "length_m": 1100.0}
    assert PlaceVisitorInfo.model_validate(stored).beach is not None


def test_beach_profile_rejects_empty_and_nonpositive_and_bad_url() -> None:
    from kortravelmap.dto import BeachProfile

    with pytest.raises(ValidationError):
        BeachProfile()
    with pytest.raises(ValidationError):
        BeachProfile(width_m=0)
    with pytest.raises(ValidationError):
        BeachProfile(related_site_url="없음")


def test_beach_profile_long_text_is_cut_and_marked() -> None:
    info = PlaceVisitorInfo.model_validate(
        {
            "source": "mof_beach",
            "attribution": "해양수산부",
            "beach": {"emergency_contact": "가" * 2500},
        }
    )
    assert info.beach is not None
    assert len(info.beach.emergency_contact or "") == 2000
    assert info.truncated_fields == ["beach"]


def test_source_only_beach_info_is_dropped_from_facility_info() -> None:
    detail = PlaceDetail(
        feature_id="f",
        facility_info={"visitor_info": {"source": "mof_beach", "attribution": "해양수산부"}},
    )
    assert "visitor_info" not in detail.facility_info


def test_beach_profile_only_with_mof_source() -> None:
    with pytest.raises(ValidationError):
        PlaceVisitorInfo.model_validate(
            {"source": "tourapi", "attribution": "한국관광공사", "beach": {"width_m": 10.0}}
        )
