"""공개 판정을 통과한 Map 장소 사진만 내려받는다. 모델 응답은 입력으로 쓰지 않는다."""

from __future__ import annotations

import asyncio
import hashlib
import html
import io
import json
import math
import re
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote, unquote

import httpx
from PIL import Image

from kortravelmap.core.gallery_match import image_identity_key
from kortravelmap.dto.visitor_info import PlaceImage
from kortravelmap.infra.outbound_http import outbound_async_client
from kortravelmap.place_research.models import DownloadedPhoto
from kortravelmap.settings import KorTravelMapSettings

_MAX_BYTES = 5 * 1024 * 1024
_MAX_PHOTOS = 5
_CMS = re.compile(
    r"https?://tong\.visitkorea\.or\.kr/"
    r"(?:cms/resource/[0-9]{2}/[0-9]+_image[0-9]+_[0-9]+|cms2/website/[0-9]{2}/[0-9]+)"
    r"\.(?:jpe?g|png|webp)",
    re.IGNORECASE | re.ASCII,
)
_KOGL = "https://www.kogl.or.kr/info/licenseType1.do"
_Mime = Literal["image/jpeg", "image/png", "image/webp"]
_FORMATS: dict[str, _Mime] = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


@dataclass(frozen=True)
class _Photo:
    url: str
    source: str
    caption: str


def _approved_images(place: Mapping[str, Any]) -> Iterator[_Photo]:
    seen = set()
    for image in place.get("images") or ():
        # 미확인 국가유산 사진이나 모델이 만든 모양만 같은 dict는 받지 않는다.
        if not isinstance(image, PlaceImage) or not _CMS.fullmatch(image.url):
            continue
        license = image.license
        if not (license.commercial_allowed and license.derivatives_allowed):
            continue
        key = image_identity_key(image.url)
        if key in seen:
            continue
        seen.add(key)
        url = "https://" + image.url.split("://", 1)[1]
        label = license.label or f"공공누리 제{license.kogl_type}유형"
        if license.kogl_type == 1:
            label += f" {_KOGL}"
        title = image.caption or place["name"]
        yield _Photo(url, url, f"{title} · {license.attribution} · {label}")


async def _get(
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, str] | None = None,
) -> tuple[bytes, str]:
    # 압축 해제 전에 크기를 알 수 없는 전송 인코딩은 허용하지 않는다.
    limit = _MAX_BYTES if params is None else 512 * 1024
    async with client.stream("GET", url, params=params) as response:
        mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if mime == "image/jpg":  # 관광공사 CMS가 쓰는 표기
            mime = "image/jpeg"
        if (
            response.status_code != 200
            or response.headers.get("content-encoding", "identity").lower() != "identity"
            or int(response.headers.get("content-length", "0")) > limit
            or (mime not in _FORMATS.values() if params is None else mime != "application/json")
        ):
            raise ValueError("허용되지 않은 응답")
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > limit:
                raise ValueError("응답 크기 초과")
            data.extend(chunk)
        return bytes(data), mime


def _decode(data: bytes, mime: str, photo: _Photo) -> DownloadedPhoto:
    # 승인된 원본을 변환하지 않는다. 헤더뿐 아니라 픽셀까지 읽어 잘린 파일도 거른다.
    if mime == "image/jpeg" and not data.endswith(b"\xff\xd9"):
        raise ValueError("JPEG 종료 표식 오류")
    if mime == "image/png":
        with Image.open(io.BytesIO(data), formats=["PNG"]) as png:
            png.verify()
    with Image.open(io.BytesIO(data), formats=list(_FORMATS)) as image:
        kind = _FORMATS[image.format or ""]
        if (
            kind != mime
            or min(image.size) < 160
            or max(image.size) < 320
            or max(image.size) > 8192
            or image.width * image.height > 16_000_000
            or getattr(image, "is_animated", False)
        ):
            raise ValueError("대표 사진으로 사용할 수 없는 이미지")
        image.load()
    return DownloadedPhoto(
        content=data, content_type=kind, caption=photo.caption, source_url=photo.source
    )


def _commons_photo(page: dict[str, Any], filename: str) -> _Photo:
    """Commons 파일 문서와 같은 이름의 공식 축소본만 허용한다."""
    if page["ns"] != 6 or page["title"] != "File:" + filename:
        raise ValueError("파일 문서 불일치")
    info = page["imageinfo"][0]
    meta = info["extmetadata"]
    if info["mime"] != "image/jpeg" or meta.get("Restrictions", {}).get("value"):
        raise ValueError("사진 형식 또는 이용 조건 미확인")
    categories = meta.get("Categories", {}).get("value", "")
    if re.search(
        r"AI.generated|synthetic images|maps of |diagrams of |logos of |illustrations of ",
        categories,
        re.IGNORECASE,
    ):
        raise ValueError("실제 장소 사진이 아닌 자료")
    label = meta["LicenseShortName"]["value"]
    if label == "KOGL Type 1":
        license_url = _KOGL
    elif match := re.fullmatch(r"CC (BY(?:-SA)?) ([234]\.0|2\.5)", label):
        license_url = f"https://creativecommons.org/licenses/{match[1].lower()}/{match[2]}/"
    else:
        raise ValueError("이용 허락 미확인")
    if meta["LicenseUrl"]["value"].replace("http://", "https://", 1) != license_url:
        raise ValueError("이용 허락 주소 불일치")
    credit = (meta.get("Attribution") or meta["Artist"])["value"]
    author = " ".join(html.unescape(re.sub(r"<[^>]*>", "", credit)).split())
    if not author or "<" in author or ">" in author or author.lower() == "unknown":
        raise ValueError("촬영자 미확인")
    # 응답 URL은 요청에 그대로 넘기지 않는다. 추적 인수도 버린다.
    file = filename.replace(" ", "_")
    if not re.fullmatch(r"[^/\\?#%|<>]+\.[Jj][Pp][Ee]?[Gg]", file) or not file.isprintable():
        raise ValueError("파일명 오류")
    path = unquote(info["thumburl"].partition("?")[0])
    prefix = re.fullmatch(
        r"(https://(?:thumb|upload)\.wikimedia\.org/wikipedia/commons/thumb/"
        r"[0-9a-f]/[0-9a-f]{2}/)" + re.escape(file) + r"/1280px-" + re.escape(file),
        path,
    )
    if not prefix:
        raise ValueError("공식 축소본 경로 불일치")
    escaped = quote(file, safe="")
    return _Photo(
        f"{prefix[1]}{escaped}/1280px-{escaped}",
        f"https://commons.wikimedia.org/wiki/File:{escaped}",
        f"{filename} · {author} · Wikimedia Commons · {label} {license_url} · 공식 축소본",
    )


async def _representative(
    client: httpx.AsyncClient,
    place: Mapping[str, Any],
    settings: KorTravelMapSettings,
) -> _Photo | None:
    # 공개 연결이 없는 지점은 이름만으로 검색하지 않는다. 주소를 열지 않고 제목만 추출한다.
    link = place.get("wikipedia_url")
    if not settings.wikipedia_enabled or not isinstance(link, str):
        return None
    match = re.fullmatch(r"https://ko\.wikipedia\.org/wiki/([^?#]+)", link)
    if not match:
        return None
    title = unquote(match[1]).replace("_", " ")
    if not title.isprintable() or any(c in title for c in "|:#"):
        return None
    lat, lon = float(place["latitude"]), float(place["longitude"])
    if not (32 <= lat <= 39 and 124 <= lon <= 132):
        return None

    async def query(host: str, **params: str) -> Any:
        start = time.monotonic()
        raw, _ = await _get(
            client,
            f"https://{host}/w/api.php",
            {
                "format": "json",
                "formatversion": "2",
                **params,
            },
        )
        await asyncio.sleep(
            5 if time.monotonic() - start > 1 else settings.wikipedia_request_interval_seconds
        )
        return json.loads(raw)

    doc = await query(
        "ko.wikipedia.org",
        action="query",
        titles=title,
        prop="coordinates|pageprops",
        ppprop="wikibase_item|disambiguation",
    )
    (page,) = doc["query"]["pages"]
    props = page["pageprops"]
    if page["ns"] != 0 or page["title"] != title or "disambiguation" in props:
        return None
    (coord,) = page["coordinates"]
    distance = math.hypot(lat - coord["lat"], (lon - coord["lon"]) * math.cos(math.radians(lat)))
    if coord.get("globe") != "earth" or not math.isfinite(distance) or distance * 111_320 > 500:
        return None
    qid = props["wikibase_item"]
    if not re.fullmatch(r"Q[1-9][0-9]{0,11}", qid):
        return None
    # 문서 삽화·검색 결과 대신 해당 항목의 대표 사진(P18)만 사용한다.
    entity = await query("www.wikidata.org", action="wbgetclaims", entity=qid, property="P18")
    claims = entity["claims"]["P18"]
    for rank in ("preferred", "normal"):
        names = [
            c["mainsnak"]["datavalue"]["value"]
            for c in claims
            if c["rank"] == rank
            and c["mainsnak"]["datatype"] == "commonsMedia"
            and c["mainsnak"]["snaktype"] == "value"
        ]
        if names:
            break
    if not names or "|" in names[0]:
        return None
    images = await query(
        "commons.wikimedia.org",
        action="query",
        titles="File:" + names[0],
        prop="imageinfo",
        iiprop="url|mime|extmetadata",
        iiurlwidth="1280",
    )
    (file_page,) = images["query"]["pages"]
    return _commons_photo(file_page, names[0])


@dataclass(frozen=True, slots=True)
class PhotoBatch:
    photos: list[DownloadedPhoto]
    incomplete: bool


async def download_photos(
    place: Mapping[str, Any],
    settings: KorTravelMapSettings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[DownloadedPhoto]:
    """승인 자료만 시도하고, 한 장도 검증하지 못하면 빈 목록으로 조사 결과를 보존한다."""
    return (await download_photo_batch(place, settings, transport=transport)).photos


async def download_photo_batch(
    place: Mapping[str, Any],
    settings: KorTravelMapSettings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> PhotoBatch:
    """후순위 사진으로 다섯 장을 채워도 앞선 내려받기 실패를 저장 단계에 알린다."""
    incomplete = False
    downloaded: list[DownloadedPhoto] = []
    digests: set[bytes] = set()
    async with outbound_async_client(
        target="place-research-photos",
        operation_of=lambda _: "photo",
        headers={"User-Agent": settings.wikipedia_user_agent, "Accept-Encoding": "identity"},
        timeout=httpx.Timeout(6, connect=3),
        follow_redirects=False,
        trust_env=False,
        transport=transport,
    ) as client:

        async def add(photo: _Photo) -> None:
            nonlocal incomplete
            try:
                data, mime = await _get(client, photo.url)
                digest = hashlib.sha256(data).digest()
                if digest not in digests:
                    result = await asyncio.to_thread(_decode, data, mime, photo)
                    downloaded.append(result)
                    digests.add(digest)
            except (
                httpx.HTTPError,
                OSError,
                ValueError,
                SyntaxError,
                Image.DecompressionBombError,
                Image.DecompressionBombWarning,
            ):
                incomplete = True

        try:
            async with asyncio.timeout(30):
                for index, photo in enumerate(_approved_images(place)):
                    if index >= 8 or len(downloaded) == _MAX_PHOTOS:
                        break
                    await add(photo)
                if not downloaded:
                    fallback = await _representative(client, place, settings)
                    if fallback:
                        await add(fallback)
        except (
            TimeoutError,
            httpx.HTTPError,
            LookupError,
            ValueError,
            TypeError,
            AttributeError,
            OverflowError,
        ):
            # 선택 자료의 장애로 유료 조사를 재실행하지 않는다. 취소는 호출자에게 전파한다.
            incomplete = True
    return PhotoBatch(downloaded, incomplete)
