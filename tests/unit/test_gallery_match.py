"""관광사진 ↔ place 매칭 규칙 ``gallery-title-region-v1``(ADR-130 결정 6) — fail-closed 경계."""

from __future__ import annotations

from typing import Any

import pytest

from kortravelmap.core.gallery_match import (
    GALLERY_CANDIDATE_CATEGORY_PREFIXES,
    GALLERY_MATCH_RULE,
    GALLERY_MAX_IMAGES_PER_FEATURE,
    GalleryCandidate,
    GalleryPhoto,
    gallery_candidate_category_patterns,
    image_identity_key,
    match_gallery_photos,
)

pytestmark = pytest.mark.unit


def _photo(
    content_id: str,
    *,
    title: str = "정림사지박물관",
    location: str | None = "충청남도 부여군 부여읍",
    keywords: tuple[str, ...] = ("정림사지박물관", "부여"),
    month: str | None = "201708",
    url: str | None = None,
) -> GalleryPhoto:
    raw: dict[str, Any] = {"galContentId": content_id, "galTitle": title}
    return GalleryPhoto(
        content_id=content_id,
        title=title,
        image_url=url or f"https://tong.visitkorea.or.kr/cms2/website/63/{content_id}.jpg",
        photographer="한국관광공사 김지호",
        photography_month=month,
        photography_location=location,
        keywords=keywords,
        modified_at=None,
        raw=raw,
    )


def _place(
    feature_id: str,
    *,
    road: str | None = "충청남도 부여군 부여읍 정림로 83",
    lon: float | None = 126.9135,
    lat: float | None = 36.2789,
    sido_name: str | None = None,
) -> GalleryCandidate:
    address: dict[str, Any] = {"road": road}
    if sido_name:
        address["sido_name"] = sido_name
    return GalleryCandidate(
        feature_id=feature_id, name="정림사지박물관", address=address, lon=lon, lat=lat
    )


def test_single_candidate_in_the_same_region_matches_with_evidence() -> None:
    photo = _photo("2541463")
    result = match_gallery_photos([photo], ["정림사지박물관"], {0: [_place("f-1")]})
    assert [(m.feature_id, m.photo.content_id, m.position) for m in result.matches] == [
        ("f-1", "2541463", 0)
    ]
    evidence = result.matches[0].evidence
    assert evidence["rule"] == GALLERY_MATCH_RULE
    assert evidence["location_sido"] == "충청남도"
    assert evidence["location_sigungu"] == "부여군"
    assert evidence["candidates_in_region"] == 1
    assert evidence["raw"]["galContentId"] == "2541463"  # 매칭 근거 원문 보존
    assert result.matched_features == 1


def test_short_sido_alias_in_location_matches_the_long_form_address() -> None:
    result = match_gallery_photos(
        [_photo("1", location="충남")], ["정림사지박물관"], {0: [_place("f-1")]}
    )
    assert len(result.matches) == 1


def test_location_without_a_sido_is_not_matched() -> None:
    result = match_gallery_photos(
        [_photo("1", location="박물관 앞마당")], ["정림사지박물관"], {0: [_place("f-1")]}
    )
    assert result.matches == ()
    assert result.skipped == {"no_region": 1}


def test_missing_location_is_not_matched() -> None:
    result = match_gallery_photos(
        [_photo("1", location=None)], ["정림사지박물관"], {0: [_place("f-1")]}
    )
    assert result.skipped == {"no_region": 1}


def test_other_sido_is_a_region_mismatch() -> None:
    result = match_gallery_photos(
        [_photo("1", location="경상북도 경주시")], ["정림사지박물관"], {0: [_place("f-1")]}
    )
    assert result.skipped == {"region_mismatch": 1}


def test_other_sigungu_in_the_same_sido_is_a_region_mismatch() -> None:
    result = match_gallery_photos(
        [_photo("1", location="충청남도 공주시")], ["정림사지박물관"], {0: [_place("f-1")]}
    )
    assert result.skipped == {"region_mismatch": 1}


def test_city_level_location_matches_a_district_address() -> None:
    place = _place("f-1", road="경기도 수원시 팔달구 정조로 825")
    result = match_gallery_photos(
        [_photo("1", location="경기도 수원시")], ["정림사지박물관"], {0: [place]}
    )
    assert len(result.matches) == 1


def test_place_with_conflicting_address_fields_is_not_judged() -> None:
    place = _place("f-1", sido_name="경상북도")  # 도로명은 충남인데 시도 이름은 경북
    result = match_gallery_photos([_photo("1")], ["정림사지박물관"], {0: [place]})
    assert result.skipped == {"region_mismatch": 1}


def test_far_apart_namesakes_are_ambiguous() -> None:
    near = _place("f-1")
    far = _place("f-2", road="충청남도 부여군 규암면 백제문로 455", lon=126.9, lat=36.30)
    result = match_gallery_photos([_photo("1")], ["정림사지박물관"], {0: [near, far]})
    assert result.matches == ()
    assert result.skipped == {"ambiguous": 1}


def test_namesakes_within_300m_are_the_same_place_and_all_get_the_photo() -> None:
    a = _place("f-1")
    b = _place("f-2", lon=126.9140, lat=36.2790)  # ~50 m
    result = match_gallery_photos([_photo("1")], ["정림사지박물관"], {0: [b, a]})
    assert sorted(m.feature_id for m in result.matches) == ["f-1", "f-2"]
    assert result.matched_photos == 1


def test_namesake_without_coordinates_makes_the_spread_unknown() -> None:
    a = _place("f-1")
    b = _place("f-2", lon=None, lat=None)
    result = match_gallery_photos([_photo("1")], ["정림사지박물관"], {0: [a, b]})
    assert result.skipped == {"ambiguous": 1}


@pytest.mark.parametrize("keyword", ["인물", "가족", "커플", " 어린이 "])
def test_person_photos_are_never_used(keyword: str) -> None:
    photo = _photo("1", keywords=("정림사지박물관", keyword))
    result = match_gallery_photos([photo], ["정림사지박물관"], {0: [_place("f-1")]})
    assert result.matches == ()
    assert result.skipped == {"person": 1}


def test_no_candidate_and_no_title_key_are_counted() -> None:
    result = match_gallery_photos([_photo("1"), _photo("2")], [None, "없는곳"], {})
    assert result.skipped == {"no_title": 1, "no_candidate": 1}


def test_per_feature_images_are_capped_newest_first_and_deduplicated_by_url() -> None:
    months = ["201001", "201505", "202001", "201801", "200501", "202301", "201901"]
    photos = [_photo(str(i), month=month) for i, month in enumerate(months)]
    photos.append(_photo("dup", month="202312", url=photos[0].image_url))
    keys = ["정림사지박물관"] * len(photos)
    candidates = {i: [_place("f-1")] for i in range(len(photos))}
    result = match_gallery_photos(photos, keys, candidates)
    assert len(result.matches) == GALLERY_MAX_IMAGES_PER_FEATURE
    assert [m.position for m in result.matches] == list(range(GALLERY_MAX_IMAGES_PER_FEATURE))
    got = [m.photo.photography_month for m in result.matches]
    assert got == sorted(got, reverse=True)
    assert len({m.photo.image_url for m in result.matches}) == len(result.matches)


def test_result_does_not_depend_on_input_order() -> None:
    photos = [_photo("1", month="201901"), _photo("2", month="202001")]
    candidates = {0: [_place("f-1")], 1: [_place("f-1")]}
    forward = match_gallery_photos(photos, ["정림사지박물관"] * 2, candidates)
    backward = match_gallery_photos(list(reversed(photos)), ["정림사지박물관"] * 2, candidates)
    assert [(m.feature_id, m.photo.content_id, m.position) for m in forward.matches] == [
        (m.feature_id, m.photo.content_id, m.position) for m in backward.matches
    ]


def test_title_keys_must_align_with_photos() -> None:
    with pytest.raises(ValueError, match="길이"):
        match_gallery_photos([_photo("1")], [], {})


def test_candidate_categories_are_tourism_and_recreation_forest_only() -> None:
    # 규칙 0: 음식(02)·휴양림 밖 숙박(03)·온천(04)은 후보가 아니다 — DB가 이 패턴으로 거른다.
    assert GALLERY_CANDIDATE_CATEGORY_PREFIXES == ("01", "0303")
    assert gallery_candidate_category_patterns() == ["01%", "0303%"]


@pytest.mark.parametrize(
    ("left", "right"),
    [
        # 같은 CMS id — 갤러리(cms2/website)와 TourAPI 장소 이미지(cms/resource 원본·썸네일)
        (
            "https://tong.visitkorea.or.kr/cms2/website/63/2541463.jpg",
            "http://tong.visitkorea.or.kr/cms/resource/63/2541463_image2_1.jpg",
        ),
        (
            "http://tong.visitkorea.or.kr/cms/resource/63/2541463_image2_1.jpg",
            "http://tong.visitkorea.or.kr/cms/resource/63/2541463_image3_1.jpg",
        ),
        # scheme·호스트 대소문자만 다른 같은 URL
        ("http://Example.org/a/b.jpg", "https://example.org/a/b.jpg"),
    ],
)
def test_image_identity_key_folds_the_same_photo(left: str, right: str) -> None:
    assert image_identity_key(left) == image_identity_key(right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (
            "https://tong.visitkorea.or.kr/cms2/website/63/2541463.jpg",
            "https://tong.visitkorea.or.kr/cms2/website/64/2541464.jpg",
        ),
        # 다른 호스트의 같은 파일 이름은 접지 않는다(CMS id 규칙은 TourAPI CMS에만)
        (
            "https://tong.visitkorea.or.kr/cms2/website/63/2541463.jpg",
            "https://other.example/cms2/website/63/2541463.jpg",
        ),
        ("https://example.org/a.jpg?w=1", "https://example.org/a.jpg?w=2"),
    ],
)
def test_image_identity_key_keeps_different_photos_apart(left: str, right: str) -> None:
    assert image_identity_key(left) != image_identity_key(right)


def test_per_feature_dedup_folds_cms_path_variants_of_one_photo() -> None:
    first = _photo("a", month="202001", url="https://tong.visitkorea.or.kr/cms2/website/63/77.jpg")
    same = _photo(
        "b", month="201901", url="http://tong.visitkorea.or.kr/cms/resource/63/77_image2_1.jpg"
    )
    result = match_gallery_photos(
        [first, same], ["정림사지박물관"] * 2, {0: [_place("f-1")], 1: [_place("f-1")]}
    )
    assert [m.photo.content_id for m in result.matches] == ["a"]  # 최신 촬영월 하나만
