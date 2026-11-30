"""TourAPI 관광사진(``PhotoGalleryService1``) 행 → 갤러리 사진·공개 이미지(ADR-130).

원천은 ``python-visitkorea-api``의 ``TourApiHubClient.call("photo_gallery", "galleryList1", …)``이
돌려주는 원문 행(dict, 값은 문자열)이다 — Map은 public client를 그대로 쓰고 adapter를 두지 않는다
(ADR-006). 필드(매뉴얼 v4.2, 2026-11-29 실호출로 같음): ``galContentId``·
``galContentTypeId``(늘 17)·
``galTitle``·``galWebImageUrl``·``galCreatedtime``·
``galModifiedtime``(``YYYYMMDDHHMMSS``)·
``galPhotographyMonth``(``YYYYMM``)·``galPhotographyLocation``·``galPhotographer``·
``galSearchKeyword``(쉼표 목록).

라이선스: 포털(15101914) 본문이 관광사진을 "공공누리 1유형의 콘텐츠"라고 밝힌다. 응답에는 이미지별
라이선스 필드가 없으므로 **이 서비스 전체에** 제1유형을 적용한다. 출처 표시는
``한국관광공사 (촬영자)``다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Final

from kortravelmap.core.address import normalize_korean_text
from kortravelmap.core.gallery_match import GalleryPhoto, image_identity_key
from kortravelmap.dto.visitor_info import PlaceImage, PlaceVisitorInfo, kogl_license

__all__ = [
    "GALLERY_ATTRIBUTION",
    "GALLERY_KOGL_TYPE",
    "GALLERY_VISITOR_INFO_ATTRIBUTION",
    "gallery_attribution",
    "gallery_photo_from_row",
    "gallery_photos_from_rows",
    "gallery_place_image",
    "with_gallery_images",
]

GALLERY_KOGL_TYPE: Final = 1
"""관광사진 서비스의 공공누리 유형(포털 본문 — 응답에는 이미지별 필드가 없다)."""

GALLERY_ATTRIBUTION: Final = "한국관광공사"
GALLERY_VISITOR_INFO_ATTRIBUTION: Final = "한국관광공사 관광사진 갤러리"
"""place에 원천 방문 안내가 없어 갤러리만으로 안내를 만들 때의 출처."""

_KST: Final = timezone(timedelta(hours=9))
_MONTH: Final = re.compile(r"^[0-9]{6}$")
_STAMP: Final = re.compile(r"^[0-9]{14}$")
_URL: Final = re.compile(r"^https?://\S+$")
_MAX_IMAGES: Final = 30


def _text(row: Mapping[str, Any], key: str) -> str | None:
    value = row.get(key)
    if value is None:
        return None
    return normalize_korean_text(str(value))


def _modified_at(value: str | None) -> datetime | None:
    if value is None or not _STAMP.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=_KST)
    except ValueError:
        return None


def gallery_photo_from_row(row: Mapping[str, Any]) -> GalleryPhoto | None:
    """원문 행 1건 → :class:`GalleryPhoto`. id·제목·http(s) 이미지 URL이 하나라도 없으면 None."""
    content_id = _text(row, "galContentId")
    title = _text(row, "galTitle")
    url = _text(row, "galWebImageUrl")
    if not content_id or not title or not url or not _URL.fullmatch(url):
        return None
    month = _text(row, "galPhotographyMonth")
    parts = (_text(row, "galSearchKeyword") or "").split(",")
    keywords = tuple(
        keyword for keyword in (normalize_korean_text(part) for part in parts) if keyword
    )
    return GalleryPhoto(
        content_id=content_id,
        title=title,
        image_url=url,
        photographer=_text(row, "galPhotographer"),
        photography_month=month if month and _MONTH.fullmatch(month) else None,
        photography_location=_text(row, "galPhotographyLocation"),
        keywords=keywords,
        modified_at=_modified_at(_text(row, "galModifiedtime")),
        raw={str(key): value for key, value in row.items()},
    )


def gallery_photos_from_rows(rows: Iterable[Mapping[str, Any]]) -> list[GalleryPhoto]:
    """원문 행들 → 사진(갤러리 id 중복은 첫 행만, 형식이 깨진 행은 뺀다)."""
    photos: list[GalleryPhoto] = []
    seen: set[str] = set()
    for row in rows:
        photo = gallery_photo_from_row(row)
        if photo is None or photo.content_id in seen:
            continue
        seen.add(photo.content_id)
        photos.append(photo)
    return photos


def gallery_attribution(photographer: str | None) -> str:
    """출처 표시 ``한국관광공사 (촬영자)`` — 촬영자 원문 앞의 "한국관광공사"는 겹쳐 쓰지 않는다."""
    name = normalize_korean_text(photographer)
    if name and name.startswith(GALLERY_ATTRIBUTION):
        name = normalize_korean_text(name[len(GALLERY_ATTRIBUTION) :])
    return f"{GALLERY_ATTRIBUTION} ({name})" if name else GALLERY_ATTRIBUTION


def gallery_place_image(*, image_url: str, title: str, photographer: str | None) -> PlaceImage:
    """저장 행 1개 → 공개 이미지(공공누리 제1유형, 원본 URL 참조만)."""
    return PlaceImage(
        url=image_url,
        caption=title,
        license=kogl_license(GALLERY_KOGL_TYPE, attribution=gallery_attribution(photographer)),
    )


def with_gallery_images(
    info: PlaceVisitorInfo | None, images: Sequence[PlaceImage]
) -> PlaceVisitorInfo | None:
    """원천 방문 안내의 이미지 **뒤에** 갤러리 이미지를 잇는다(ADR-130 결정 8).

    같은 사진은 한 번만(:func:`~kortravelmap.core.gallery_match.image_identity_key` — TourAPI
    CMS의 ``cms/resource``·``cms2/website`` 경로가 달라도 같은 CMS id면 같은 사진, 원천
    이미지가 먼저 남는다), 합계 30장(모델 상한)까지. 원천 안내가 없으면 갤러리 이미지만 담은
    안내를 만든다(``source="tourapi_photo_gallery"``). 갤러리 이미지가 없으면 입력을 그대로
    돌려준다.
    """
    if not images:
        return info
    existing = list(info.images) if info is not None else []
    seen = {image_identity_key(image.url) for image in existing}
    merged = list(existing)
    for image in images:
        if len(merged) >= _MAX_IMAGES:
            break
        identity = image_identity_key(image.url)
        if identity in seen:
            continue
        seen.add(identity)
        merged.append(image)
    if info is None:
        return PlaceVisitorInfo(
            source="tourapi_photo_gallery",
            attribution=GALLERY_VISITOR_INFO_ATTRIBUTION,
            images=merged,
        )
    if len(merged) == len(existing):
        return info
    return info.model_copy(update={"images": merged})
