"""장소 사진은 승인된 원천과 파일 실물을 모두 확인한다. 외부 서비스 호출 없음."""

from __future__ import annotations

import asyncio
import io
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from kortravelcommon.ai_search import SearchResult
from PIL import Image
from pydantic import SecretStr

from kortravelmap.dto.visitor_info import PlaceImage, kogl_license
from kortravelmap.place_research import research
from kortravelmap.place_research.models import ResearchOutput, ResearchResult
from kortravelmap.place_research.photos import download_photo_batch, download_photos
from kortravelmap.settings import KorTravelMapSettings

pytestmark = pytest.mark.unit
_CMS = "https://tong.visitkorea.or.kr"
_THUMB = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/Palace.jpg/1280px-Palace.jpg"
_LICENSE = "https://creativecommons.org/licenses/by-sa/4.0/"
_PLACE = {
    "name": "경복궁",
    "wikipedia_url": "https://ko.wikipedia.org/wiki/경복궁",
    "latitude": 37.578611,
    "longitude": 126.977222,
}


@pytest.fixture
def settings() -> KorTravelMapSettings:
    return KorTravelMapSettings(
        _env_file=None, wikipedia_enabled=True, wikipedia_request_interval_seconds=0.2
    )


def _image(url: str, kogl: int = 1) -> PlaceImage:
    return PlaceImage(url=url, license=kogl_license(kogl, attribution="한국관광공사 (김지호)"))


def _jpeg(red: int = 0, size: tuple[int, int] = (400, 240)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (red, 50, 90)).save(buf, format="JPEG")
    return buf.getvalue()


async def test_verified_images_are_bounded_deduplicated_and_ready_for_storage(
    settings: KorTravelMapSettings,
) -> None:
    urls = [f"{_CMS}/cms2/website/63/{n}63.jpg" for n in range(1, 9)]
    images = [_image(u) for u in urls]
    images.insert(0, _image("http://tong.visitkorea.or.kr/cms/resource/63/163_image2_1.jpg"))
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.scheme == "https"
        assert request.url.host == "tong.visitkorea.or.kr"
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        calls.append(request.url)
        # 경로만 다른 같은 파일도 한 번만 저장한다.
        data = _jpeg(max(2, len(calls)) * 25)
        return httpx.Response(200, headers={"Content-Type": "image/jpg"}, content=data)

    found = await download_photos(
        dict(_PLACE, images=images), settings, transport=httpx.MockTransport(respond)
    )
    output = ResearchOutput(result=ResearchResult(), photos=found)
    assert len(calls) == 6
    assert len(output.photos) == 5
    assert [p.content for p in output.photos] == [_jpeg(i * 25) for i in range(2, 7)]
    assert output.photos[0].source_url == f"{_CMS}/cms/resource/63/163_image2_1.jpg"
    assert output.photos[0].content_type == "image/jpeg"
    assert "김지호" in (output.photos[0].caption or "")
    assert "공공누리 제1유형" in (output.photos[0].caption or "")


@pytest.mark.parametrize("failure", [None, "503", "timeout"])
async def test_research_reports_incomplete_even_with_five_photos(
    settings: KorTravelMapSettings, monkeypatch: pytest.MonkeyPatch, failure: str | None
) -> None:
    from functools import partial

    urls = [f"{_CMS}/cms2/website/63/{n}63.jpg" for n in range(1, 7)]

    def respond(request: httpx.Request) -> httpx.Response:
        index = urls.index(str(request.url))
        if index == 0 and failure == "503":
            return httpx.Response(503)
        if index == 0 and failure == "timeout":
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=_jpeg(index * 30)
        )

    answer = SearchResult('{"description":"조사 완료"}', None, ())
    monkeypatch.setattr(research, "search", AsyncMock(return_value=answer))
    monkeypatch.setattr(
        research,
        "download_photo_batch",
        partial(download_photo_batch, transport=httpx.MockTransport(respond)),
    )
    output = await research.research_place(
        dict(_PLACE, images=[_image(url) for url in urls]),
        settings.model_copy(update={"place_research_api_key": SecretStr("test-only")}),
    )
    assert [p.source_url for p in output.photos] == (urls[1:] if failure else urls[:5])
    assert output.photos_incomplete is (failure is not None)
    assert "photos_incomplete" not in output.model_dump()


async def test_model_links_unverified_and_restricted_images_are_never_requested(
    settings: KorTravelMapSettings,
) -> None:
    good = f"{_CMS}/cms2/website/63/2541463.jpg"
    images = [_image(good, k) for k in (2, 3, 4)] + [
        _image(good + "?target=abc"),
        _image(good.replace(".kr/", ".kr.example.org/")),
        _image(good.replace(".kr/", ".kr:443/")),
        _image(good.replace(".kr/", ".kr@localhost/")),
        _image(good.replace("/63/", "/%2e%2e/")),
        _image("https://127.0.0.1/cms2/website/63/2541463.jpg"),
    ]
    place = dict(
        _PLACE,
        images=[*images, _image(good).model_dump()],
        unverified_images=[good],
        wikipedia_url="https://ko.wikipedia.org.example.org/wiki/경복궁",
        sources=[good],
        photos=[good],
        homepage_url=good,
    )

    def reject(request: httpx.Request) -> httpx.Response:
        pytest.fail("미승인 주소 요청")

    transport = httpx.MockTransport(reject)
    assert await download_photos(place, settings, transport=transport) == []
    assert await download_photos({"name": "경복궁"}, settings, transport=transport) == []
    disabled = settings.model_copy(update={"wikipedia_enabled": False})
    assert await download_photos(_PLACE, disabled, transport=transport) == []


async def test_stream_limits_redirects_mime_broken_files_and_partial_success(
    settings: KorTravelMapSettings,
) -> None:
    images = [_image(f"{_CMS}/cms2/website/63/{n}63.jpg") for n in range(10)]
    calls = 0

    async def oversized() -> Any:
        for _ in range(6):
            yield b"a" * 1024**2
        pytest.fail("상한을 넘긴 뒤에도 읽음")

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        assert request.url.host == "tong.visitkorea.or.kr"
        calls += 1
        headers = {"Content-Type": "image/jpeg"}
        if calls == 1:
            return httpx.Response(302, headers={"Location": "https://example.org/redirect"})
        if calls == 2:
            return httpx.Response(200, headers=headers, content=_jpeg()[:160])
        if calls == 3:
            return httpx.Response(200, headers={"Content-Type": "image/png"}, content=_jpeg())
        if calls == 4:
            return httpx.Response(200, headers=headers, content=_jpeg(size=(1, 1)))
        if calls == 5:
            return httpx.Response(200, headers=headers, content=oversized())
        if calls == 6:
            return httpx.Response(
                200, headers={**headers, "content-length": "5242881"}, content=_jpeg()
            )
        if calls == 7:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, headers=headers, content=_jpeg())

    result = await download_photos(
        {"name": "박물관", "images": images}, settings, transport=httpx.MockTransport(respond)
    )
    assert calls == 8
    assert len(result) == 1
    assert result[0].source_url == images[7].url


@pytest.mark.parametrize(
    "case",
    [
        "ok",
        "distance",
        "unknown_license",
        "generated",
        "wrong_url",
        "missing_author",
        "restricted",
        "unapproved_host",
        "wrong_file",
        "disambiguation",
        "no_claim",
        "malformed",
    ],
)
async def test_commons_requires_same_place_and_an_attributed_reusable_p18(
    case: str,
    settings: KorTravelMapSettings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_delay(_: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", no_delay)
    hosts = []

    def respond(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        hosts.append(host)
        params = request.url.params
        if host == "ko.wikipedia.org":
            assert params["titles"] == "경복궁"
            props = {"wikibase_item": "Q482485"}
            if case == "disambiguation":
                props["disambiguation"] = ""
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "ns": 0,
                                "title": "경복궁",
                                "pageprops": props,
                                "coordinates": [
                                    {
                                        "lat": 36 if case == "distance" else 37.57861,
                                        "lon": 126.97722,
                                        "globe": "earth",
                                    }
                                ],
                            }
                        ]
                    }
                },
            )
        if host == "www.wikidata.org":
            assert params["entity"] == "Q482485"
            assert params["property"] == "P18"
            claim = {
                "rank": "normal",
                "mainsnak": {
                    "snaktype": "value",
                    "datatype": "commonsMedia",
                    "datavalue": {"value": "Palace.jpg"},
                },
            }
            return httpx.Response(
                200, json={"claims": {"P18": [] if case == "no_claim" else [claim]}}
            )
        if host == "commons.wikimedia.org":
            assert params["titles"] == "File:Palace.jpg"
            if case == "malformed":
                return httpx.Response(200, json={"query": None})
            meta = {
                "Artist": {"value": '<a href="https://example.org">서울 &amp; 사진</a>'},
                "LicenseShortName": {"value": "CC BY-SA 4.0"},
                "LicenseUrl": {"value": _LICENSE},
                "Restrictions": {"value": ""},
            }
            thumb = _THUMB
            if case == "generated":
                meta["Categories"] = {"value": "Seoul|AI-generated images of buildings"}
            if case == "unknown_license":
                meta["LicenseShortName"]["value"] = "CC BY-NC 4.0"
            if case == "wrong_url":
                meta["LicenseUrl"]["value"] = "https://example.org/license"
            if case == "restricted":
                meta["Restrictions"]["value"] = "personality"
            if case == "missing_author":
                del meta["Artist"]
            if case == "unapproved_host":
                thumb = thumb.replace(".org/", ".org.example.com/")
            if case == "wrong_file":
                thumb = thumb.replace("Palace", "Something")
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "ns": 6,
                                "title": "File:Palace.jpg",
                                "imageinfo": [
                                    {
                                        "mime": "image/jpeg",
                                        "thumburl": thumb + "?utm_source=example",
                                        "extmetadata": meta,
                                    }
                                ],
                            }
                        ]
                    }
                },
            )
        assert case == "ok"
        assert str(request.url) == _THUMB
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=_jpeg())

    found = await download_photos(_PLACE, settings, transport=httpx.MockTransport(respond))
    if case != "ok":
        assert found == []
        assert "thumb.wikimedia.org" not in hosts
        return
    (photo,) = found
    assert photo.content == _jpeg()
    assert photo.source_url == "https://commons.wikimedia.org/wiki/File:Palace.jpg"
    assert photo.caption
    assert "서울 & 사진" in photo.caption
    assert _LICENSE in photo.caption
    assert "<a" not in photo.caption
    assert "CC BY-SA 4.0" in photo.caption


async def test_cancellation_propagates(settings: KorTravelMapSettings) -> None:
    async def cancel(request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await download_photos(_PLACE, settings, transport=httpx.MockTransport(cancel))
