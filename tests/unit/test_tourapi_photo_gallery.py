"""관광사진 원문 행 파싱·출처 표시·공개 이미지 투영(ADR-130 결정 8).

행 모양은 2026-11-29 n150 실호출(``galleryList1``)과 매뉴얼 v4.2의 필드 목록 그대로다 — 값은 전부
문자열이다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from kortravelmap.dto.visitor_info import PlaceImage, PlaceVisitorInfo, kogl_license
from kortravelmap.providers.tourapi_photo_gallery import (
    gallery_attribution,
    gallery_photo_from_row,
    gallery_photos_from_rows,
    gallery_place_image,
    with_gallery_images,
)

pytestmark = pytest.mark.unit

_ROW = {
    "galContentId": "2541463",
    "galContentTypeId": "17",
    "galTitle": "정림사지박물관",
    "galWebImageUrl": "https://tong.visitkorea.or.kr/cms2/website/63/2541463.jpg",
    "galCreatedtime": "20180403185048",
    "galModifiedtime": "20261119114517",
    "galPhotographyMonth": "201708",
    "galPhotographyLocation": "충청남도 부여군 부여읍",
    "galPhotographer": "한국관광공사 김지호",
    "galSearchKeyword": "정림사지박물관, 충청남도 부여군, 박물관,  ",
}


def test_row_becomes_a_photo_with_parsed_fields() -> None:
    photo = gallery_photo_from_row(_ROW)
    assert photo is not None
    assert photo.content_id == "2541463"
    assert photo.title == "정림사지박물관"
    assert photo.photography_month == "201708"
    assert photo.keywords == ("정림사지박물관", "충청남도 부여군", "박물관")
    kst = timezone(timedelta(hours=9))
    assert photo.modified_at == datetime(2026, 11, 19, 11, 45, 17, tzinfo=kst)
    assert photo.raw == _ROW


@pytest.mark.parametrize(
    "broken",
    [
        {"galContentId": ""},
        {"galTitle": "  "},
        {"galWebImageUrl": None},
        {"galWebImageUrl": "javascript:alert(1)"},
    ],
)
def test_rows_without_id_title_or_http_url_are_dropped(broken: dict[str, object]) -> None:
    assert gallery_photo_from_row({**_ROW, **broken}) is None


def test_bad_month_and_timestamp_become_none() -> None:
    photo = gallery_photo_from_row(
        {**_ROW, "galPhotographyMonth": "2017-08", "galModifiedtime": "20261399999999"}
    )
    assert photo is not None
    assert photo.photography_month is None
    assert photo.modified_at is None


def test_duplicate_gallery_ids_keep_the_first_row() -> None:
    photos = gallery_photos_from_rows([_ROW, {**_ROW, "galTitle": "다른 제목"}, {"x": "y"}])
    assert [photo.title for photo in photos] == ["정림사지박물관"]


@pytest.mark.parametrize(
    ("photographer", "expected"),
    [
        ("한국관광공사 김지호", "한국관광공사 (김지호)"),
        ("라이브스튜디오", "한국관광공사 (라이브스튜디오)"),
        ("한국관광공사", "한국관광공사"),
        (None, "한국관광공사"),
    ],
)
def test_attribution_names_the_photographer(photographer: str | None, expected: str) -> None:
    assert gallery_attribution(photographer) == expected


def test_gallery_image_is_kogl_type_1_reference_only() -> None:
    image = gallery_place_image(
        image_url=_ROW["galWebImageUrl"], title="정림사지박물관", photographer="한국관광공사 김지호"
    )
    assert image.url == _ROW["galWebImageUrl"]
    assert image.thumbnail_url is None  # Map은 썸네일을 만들지 않는다
    assert image.caption == "정림사지박물관"
    assert image.license.kogl_type == 1
    assert image.license.commercial_allowed
    assert image.license.derivatives_allowed
    assert image.license.attribution == "한국관광공사 (김지호)"


def _image(url: str) -> PlaceImage:
    return PlaceImage(url=url, license=kogl_license(1, attribution="한국관광공사"))


def test_gallery_images_follow_source_images_without_duplicates() -> None:
    info = PlaceVisitorInfo(
        source="tourapi", attribution="한국관광공사", images=[_image("https://a/1.jpg")]
    )
    merged = with_gallery_images(info, [_image("https://a/1.jpg"), _image("https://g/2.jpg")])
    assert merged is not None
    assert merged.source == "tourapi"  # 원천 안내의 출처는 그대로
    assert [image.url for image in merged.images] == ["https://a/1.jpg", "https://g/2.jpg"]


def test_place_without_visitor_info_gets_a_gallery_only_info() -> None:
    merged = with_gallery_images(None, [_image("https://g/2.jpg")])
    assert merged is not None
    assert merged.source == "tourapi_photo_gallery"
    assert merged.description is None
    assert [image.url for image in merged.images] == ["https://g/2.jpg"]


def test_no_gallery_images_returns_the_input_unchanged() -> None:
    assert with_gallery_images(None, []) is None
    info = PlaceVisitorInfo(source="tourapi", attribution="한국관광공사", description="소개")
    assert with_gallery_images(info, []) is info


def test_total_images_are_capped_at_thirty() -> None:
    info = PlaceVisitorInfo(
        source="tourapi",
        attribution="한국관광공사",
        images=[_image(f"https://a/{i}.jpg") for i in range(29)],
    )
    merged = with_gallery_images(info, [_image("https://g/1.jpg"), _image("https://g/2.jpg")])
    assert merged is not None
    assert len(merged.images) == 30
    assert merged.images[-1].url == "https://g/1.jpg"


def test_gallery_copy_of_a_source_image_under_another_cms_path_is_dropped() -> None:
    # 같은 사진이 TourAPI 장소 이미지(cms/resource)와 갤러리(cms2/website)로 실린다 —
    # 원천 것이 남는다.
    source = "http://tong.visitkorea.or.kr/cms/resource/63/2541463_image2_1.jpg"
    info = PlaceVisitorInfo(source="tourapi", attribution="한국관광공사", images=[_image(source)])
    merged = with_gallery_images(
        info,
        [
            _image("https://tong.visitkorea.or.kr/cms2/website/63/2541463.jpg"),
            _image("https://tong.visitkorea.or.kr/cms2/website/64/2541464.jpg"),
        ],
    )
    assert merged is not None
    assert [image.url for image in merged.images] == [
        source,
        "https://tong.visitkorea.or.kr/cms2/website/64/2541464.jpg",
    ]
